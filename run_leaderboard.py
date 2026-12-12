"""Application benchmark 2 (add-on): a real-time "trending items" leaderboard.

Data: the same public Twitter production cache traces. Every request to an object counts as
one view; the leaderboard ranks objects by views. Clusters 011, 052, 044 and 036 are
concatenated (4M real requests, about 1.1M distinct objects) so the board can reach 1M members.

For each scale N (1K, 10K, 100K, 1M members) the board is loaded with the first N distinct
objects and their real view counts, then a fixed request mix is replayed REPS times
(first discarded):
  * 5,000 score updates ("one more view"), taken in trace order
  * 500 top-10 queries
  * 500 "what is the rank of object X" queries (Memcached: 5, see below)

Implementations
  Redis      sorted set: ZINCRBY / ZREVRANGE 0 9 WITHSCORES / ZREVRANK  (skip list, O(log N))
  PostgreSQL table lb(member PK, score) + B-tree index on score:
             UPDATE ... score+1 / ORDER BY score DESC LIMIT 10 / SELECT count(*) WHERE score > x
  Memcached  no ordered structure on the server: INCR per member + a client-maintained top-100
             blob updated with gets/cas; an arbitrary rank needs every counter fetched to the
             client (get_many over all N keys), so only 5 rank queries are run per repetition.
"""
import argparse, collections, json, os, time
import servers as S

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.environ.get("SAMPLES", os.path.join(HERE, "data", "cache-trace", "samples", "2020Mar"))
CLUSTERS = ["cluster011", "cluster052", "cluster044", "cluster036"]
OUT = os.path.join(HERE, "results", "leaderboard_raw.jsonl")
N_UPD, N_TOP, N_RANK, N_RANK_MC, TOPK = 5000, 500, 500, 5, 100


def build_stream():
    stream, counts, order = [], collections.Counter(), {}
    for c in CLUSTERS:
        with open(os.path.join(SAMPLES, c)) as f:
            for line in f:
                p = line.split(",", 2)
                if len(p) < 2:
                    continue
                k = p[1]
                stream.append(k)
                counts[k] += 1
                if k not in order:
                    order[k] = len(order)
    members = sorted(order, key=order.get)
    return stream, counts, members


def workload(stream, members_set, members, n):
    upd = []
    for k in stream:
        if k in members_set:
            upd.append(k)
            if len(upd) == N_UPD:
                break
    while len(upd) < N_UPD:
        upd += upd[: N_UPD - len(upd)]
    step = max(1, n // N_RANK)
    ranks = [members[(i * step) % n] for i in range(N_RANK)]
    return upd, ranks


class RedisLB:
    name = "redis"
    def __init__(self):
        import redis
        S.start_redis(); self.r = redis.Redis(host="127.0.0.1", port=6379)
    def load(self, members, counts):
        self.r.delete("lb")
        for i in range(0, len(members), 10000):
            self.r.zadd("lb", {m: counts[m] for m in members[i:i + 10000]})
    def update(self, m):
        return self.r.zincrby("lb", 1, m)
    def top10(self):
        return self.r.zrevrange("lb", 0, 9, withscores=True)
    def rank(self, m):
        return self.r.zrevrank("lb", m)
    def mem(self):
        return S.redis_memory()


class PgLB:
    name = "postgres"
    def __init__(self):
        import psycopg
        S.start_postgres(); S.ensure_db("lb")
        self.cn = psycopg.connect(f"host=127.0.0.1 dbname=lb user={S.PG_USER}", autocommit=True)
    def load(self, members, counts):
        with self.cn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS lb")
            cur.execute("CREATE TABLE lb (member text PRIMARY KEY, score bigint NOT NULL)")
            with cur.copy("COPY lb (member, score) FROM STDIN") as cp:
                for m in members:
                    cp.write_row((m, counts[m]))
            cur.execute("CREATE INDEX lb_score ON lb (score DESC)")
            cur.execute("VACUUM ANALYZE lb")
    def update(self, m):
        self.cn.execute("UPDATE lb SET score = score + 1 WHERE member = %s", (m,))
    def top10(self):
        return self.cn.execute("SELECT member, score FROM lb ORDER BY score DESC LIMIT 10").fetchall()
    def rank(self, m):
        return self.cn.execute("SELECT count(*) FROM lb WHERE score > "
                               "(SELECT score FROM lb WHERE member = %s)", (m,)).fetchone()[0]
    def mem(self):
        return {"total_bytes": int(S.psql("select pg_total_relation_size('lb')", db="lb"))}


class MemcachedLB:
    name = "memcached"
    def __init__(self):
        from pymemcache.client.base import Client
        S.start_memcached(); self.c = Client(("127.0.0.1", 11211), no_delay=True)
        self.members = []
    def load(self, members, counts):
        self.c.flush_all(); time.sleep(1.1)
        self.members = members  # Memcached cannot list its keys: the app must keep the member list
        for i in range(0, len(members), 1000):
            self.c.set_many({m: str(counts[m]).encode() for m in members[i:i + 1000]}, noreply=False)
        top = sorted(members, key=lambda m: -counts[m])[:TOPK]
        self.c.set("lb:top", json.dumps([[m, counts[m]] for m in top]).encode())
    def update(self, m):
        s = self.c.incr(m, 1)
        for _ in range(10):  # optimistic retry loop on the top-K blob
            blob, tok = self.c.gets("lb:top")
            top = json.loads(blob)
            if len(top) >= TOPK and s <= top[-1][1] and all(x[0] != m for x in top):
                return s
            top = [x for x in top if x[0] != m] + [[m, s]]
            top.sort(key=lambda x: -x[1])
            if self.c.cas("lb:top", json.dumps(top[:TOPK]).encode(), tok):
                return s
        return s
    def top10(self):
        return json.loads(self.c.get("lb:top"))[:10]
    def rank(self, m):
        mine = int(self.c.get(m))
        higher = 0
        for i in range(0, len(self.members), 10000):
            vals = self.c.get_many(self.members[i:i + 10000])
            higher += sum(1 for v in vals.values() if int(v) > mine)
        return higher
    def mem(self):
        return S.memcached_memory()


def run_once(lb, upd, ranks, n_rank):
    pc = time.perf_counter_ns
    lat = {"update": [], "top10": [], "rank": []}
    every_top = N_UPD // N_TOP
    every_rank = N_UPD // n_rank
    ri = 0
    for i, m in enumerate(upd):
        a = pc(); lb.update(m); lat["update"].append(pc() - a)
        if i % every_top == 0:
            a = pc(); lb.top10(); lat["top10"].append(pc() - a)
        if i % every_rank == 0:
            a = pc(); lb.rank(ranks[ri % len(ranks)]); lat["rank"].append(pc() - a); ri += 1
    res = {}
    for k, vs in lat.items():
        vs.sort()
        res[f"{k}_avg_us"] = sum(vs) / len(vs) / 1000
        res[f"{k}_p99_us"] = vs[int(0.99 * (len(vs) - 1))] / 1000
        res[f"{k}_n"] = len(vs)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["redis", "postgres", "memcached"])
    ap.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 100000, 1000000])
    ap.add_argument("--reps", type=int, default=6)
    a = ap.parse_args()
    stream, counts, members_all = build_stream()
    print("stream", len(stream), "distinct", len(members_all), flush=True)
    for system in a.systems:
        S.stop_all()
        lb = {"redis": RedisLB, "postgres": PgLB, "memcached": MemcachedLB}[system]()
        for n in a.scales:
            members = members_all[:n]
            upd, ranks = workload(stream, set(members), members, n)
            t0 = time.time(); lb.load(members, counts); load_s = time.time() - t0
            n_rank = N_RANK_MC if system == "memcached" else N_RANK
            for rep in range(1, a.reps + 1):
                res = run_once(lb, upd, ranks, n_rank)
                row = {"system": system, "n": n, "rep": rep, "load_s": load_s, **res}
                if rep == a.reps:
                    row["mem"] = lb.mem()
                with open(OUT, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(system, n, rep, {k: round(v, 1) for k, v in res.items() if k.endswith("avg_us")}, flush=True)
        S.stop_all()


if __name__ == "__main__":
    main()
