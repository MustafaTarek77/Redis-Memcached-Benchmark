"""Application benchmark 1: replay a real production cache trace (Twitter Twemcache, cluster052,
OSDI'20 open traces, https://github.com/twitter/cache-trace) against

  redis        Redis 8.12 (no persistence)
  memcached    Memcached 1.6.45
  pg           PostgreSQL 18.7, default durable settings (logged table, synchronous_commit=on)
  pg_unlogged  PostgreSQL 18.7 tuned as a cache: UNLOGGED table + synchronous_commit=off

The trace is replayed in its original order, as fast as possible, through one synchronous
client connection (look-aside cache access pattern of one application server).
Before each replay the store is emptied and WARMED with every object that production served
as a hit inside the replayed window (the trace records the value size of each hit), so the
replay reproduces the production cache state (about 97.6% of gets hit in cluster052).
Use --cold to replay from an empty store instead.
Scales: the first 1K, 10K, 100K and 1M requests. Each scale is replayed REPS times on an
empty store; repetition 1 is discarded and 2..REPS are averaged.

Operation mapping (the trace gives key, value size, operation and TTL; values are filled
with bytes of the recorded size because payloads are not published):
  op       Memcached        Redis                                  PostgreSQL
  get      get              GET                                    SELECT v ... WHERE k=$1 AND not expired
  gets     gets (CAS token) GET                                    SELECT v, ver ...
  set      set              SET k v EX ttl                         INSERT ... ON CONFLICT DO UPDATE
  add      add              SET k v NX EX ttl                      INSERT ... ON CONFLICT DO NOTHING
  cas      cas(token)       WATCH k; MULTI; SET k v EX ttl; EXEC   UPDATE ... WHERE k=$1 AND ver=$2
  delete   delete           DEL                                    DELETE
"""
import argparse, json, os, time, statistics
import servers as S

HERE = os.path.dirname(os.path.abspath(__file__))
TRACE = os.environ.get("TRACE", os.path.join(HERE, "data", "cache-trace", "samples",
                                             "2020Mar", "cluster052"))
OUT = os.path.join(HERE, "results", "trace_raw.jsonl")
OUT_COLD = os.path.join(HERE, "results", "trace_cold_raw.jsonl")


def preload_items(reqs):
    """Objects present in production during the window: keys read with a non-zero value size."""
    items, ttl = {}, {}
    for key, vsize, op, t in reqs:
        if op in ("get", "gets") and vsize > 0 and key not in items:
            items[key] = vsize
        if t > 0 and key not in ttl:
            ttl[key] = t
    return [(k, v, ttl.get(k, 0)) for k, v in items.items()]


def load_trace(n):
    reqs = []
    with open(TRACE) as f:
        for line in f:
            p = line.rstrip("\n").split(",")
            if len(p) < 7:
                continue
            reqs.append((p[1], int(p[3]), p[5], int(p[6])))
            if len(reqs) >= n:
                break
    return reqs


# ---------------------------------------------------------------- clients
class RedisClient:
    def __init__(self):
        import redis
        self.r = redis.Redis(host="127.0.0.1", port=6379, protocol=2)

    def flush(self):
        self.r.flushall()

    def preload(self, items):
        for i in range(0, len(items), 1000):
            p = self.r.pipeline(transaction=False)
            for k, v, t in items[i:i + 1000]:
                p.set(k, b"x" * v, ex=t if t > 0 else None)
            p.execute()

    def op(self, key, vsize, op, ttl):
        r = self.r
        ex = ttl if ttl > 0 else None
        if op in ("get", "gets"):
            return r.get(key)
        if op == "set":
            return r.set(key, b"x" * max(vsize, 1), ex=ex)
        if op == "add":
            return r.set(key, b"x" * max(vsize, 1), ex=ex, nx=True)
        if op == "replace":
            return r.set(key, b"x" * max(vsize, 1), ex=ex, xx=True)
        if op == "cas":
            with r.pipeline() as p:
                p.watch(key)
                p.multi()
                p.set(key, b"x" * max(vsize, 1), ex=ex)
                try:
                    return p.execute()
                except Exception:
                    return None
        if op == "delete":
            return r.delete(key)
        if op == "incr":
            return r.incr(key)
        if op == "decr":
            return r.decr(key)
        if op in ("append", "prepend"):
            return r.append(key, b"x" * max(vsize, 1))
        raise ValueError(op)


class MemcachedClient:
    def __init__(self):
        from pymemcache.client.base import Client
        self.c = Client(("127.0.0.1", 11211), no_delay=True, default_noreply=False)
        self.tokens = {}

    def flush(self):
        self.c.flush_all()
        self.tokens.clear()
        time.sleep(1.1)

    def preload(self, items):
        by_ttl = {}
        for k, v, t in items:
            by_ttl.setdefault(t, {})[k] = b"x" * v
        for t, d in by_ttl.items():
            ks = list(d)
            for i in range(0, len(ks), 500):
                self.c.set_many({k: d[k] for k in ks[i:i + 500]}, expire=t, noreply=False)

    def op(self, key, vsize, op, ttl):
        c = self.c
        if op == "get":
            return c.get(key)
        if op == "gets":
            v, tok = c.gets(key)
            if tok is not None:
                self.tokens[key] = tok
            return v
        if op == "set":
            return c.set(key, b"x" * max(vsize, 1), expire=ttl)
        if op == "add":
            return c.add(key, b"x" * max(vsize, 1), expire=ttl)
        if op == "replace":
            return c.replace(key, b"x" * max(vsize, 1), expire=ttl)
        if op == "cas":
            tok = self.tokens.pop(key, None)
            if tok is None:
                _, tok = c.gets(key)
            if tok is None:
                return None
            return c.cas(key, b"x" * max(vsize, 1), tok, expire=ttl)
        if op == "delete":
            return c.delete(key)
        if op == "incr":
            return c.incr(key, 1)
        if op == "decr":
            return c.decr(key, 1)
        if op in ("append", "prepend"):
            return getattr(c, op)(key, b"x" * max(vsize, 1))
        raise ValueError(op)


class PgClient:
    def __init__(self, unlogged):
        import psycopg
        self.cn = psycopg.connect(f"host=127.0.0.1 dbname=trace user={S.PG_USER}",
                                  autocommit=True, prepare_threshold=0)
        self.unlogged = unlogged
        self.versions = {}
        with self.cn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS kv")
            cur.execute(f"CREATE {'UNLOGGED ' if unlogged else ''}TABLE kv ("
                        "k text PRIMARY KEY, v bytea NOT NULL, ver bigint NOT NULL DEFAULT 1, "
                        "exp timestamptz)")
            if unlogged:
                cur.execute("SET synchronous_commit = off")

    def flush(self):
        with self.cn.cursor() as cur:
            cur.execute("TRUNCATE kv")
            cur.execute("CHECKPOINT")
        self.versions.clear()

    def preload(self, items):
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)
        with self.cn.cursor() as cur:
            with cur.copy("COPY kv (k, v, exp) FROM STDIN") as cp:
                for k, v, t in items:
                    cp.write_row((k, b"x" * v, now + datetime.timedelta(seconds=t) if t > 0 else None))
            cur.execute("ANALYZE kv")
            cur.execute("CHECKPOINT")

    def op(self, key, vsize, op, ttl):
        cur = self.cn.cursor()
        exp = f"now() + interval '{ttl} seconds'" if ttl > 0 else "NULL"
        val = b"x" * max(vsize, 1)
        if op == "get":
            cur.execute("SELECT v FROM kv WHERE k=%s AND (exp IS NULL OR exp > now())", (key,))
            return cur.fetchone()
        if op == "gets":
            cur.execute("SELECT v, ver FROM kv WHERE k=%s AND (exp IS NULL OR exp > now())", (key,))
            row = cur.fetchone()
            if row:
                self.versions[key] = row[1]
            return row
        if op == "set":
            cur.execute(f"INSERT INTO kv(k,v,exp) VALUES (%s,%s,{exp}) ON CONFLICT (k) DO UPDATE "
                        "SET v=EXCLUDED.v, exp=EXCLUDED.exp, ver=kv.ver+1", (key, val))
            return True
        if op == "add":
            cur.execute(f"INSERT INTO kv(k,v,exp) VALUES (%s,%s,{exp}) ON CONFLICT (k) DO NOTHING",
                        (key, val))
            return cur.rowcount
        if op == "replace":
            cur.execute(f"UPDATE kv SET v=%s, exp={exp}, ver=ver+1 WHERE k=%s", (val, key))
            return cur.rowcount
        if op == "cas":
            ver = self.versions.pop(key, None)
            if ver is None:
                cur.execute("SELECT ver FROM kv WHERE k=%s", (key,))
                row = cur.fetchone()
                if not row:
                    return None
                ver = row[0]
            cur.execute(f"UPDATE kv SET v=%s, exp={exp}, ver=ver+1 WHERE k=%s AND ver=%s",
                        (val, key, ver))
            return cur.rowcount
        if op == "delete":
            cur.execute("DELETE FROM kv WHERE k=%s", (key,))
            return cur.rowcount
        if op in ("incr", "decr"):
            cur.execute("UPDATE kv SET ver=ver+1 WHERE k=%s", (key,))
            return cur.rowcount
        if op in ("append", "prepend"):
            cur.execute("UPDATE kv SET v = v || %s WHERE k=%s", (val, key))
            return cur.rowcount
        raise ValueError(op)


def replay(client, reqs, system):
    c0 = S.server_cpu_seconds(system)
    lat = {}
    hits = gets = 0
    pc = time.perf_counter_ns
    t0 = pc()
    for key, vsize, op, ttl in reqs:
        a = pc()
        r = client.op(key, vsize, op, ttl)
        b = pc()
        lat.setdefault(op, []).append(b - a)
        if op in ("get", "gets"):
            gets += 1
            hits += r is not None
    total = (pc() - t0) / 1e9
    cpu = S.server_cpu_seconds(system) - c0
    res = {"total_s": total, "throughput": len(reqs) / total,
           "server_cpu_s": cpu, "server_cpu_us_per_op": cpu / len(reqs) * 1e6,
           "hit_ratio": hits / gets if gets else None}
    allv = sorted(v for vs in lat.values() for v in vs)
    res["avg_us"] = sum(allv) / len(allv) / 1000
    res["p99_us"] = allv[int(0.99 * (len(allv) - 1))] / 1000
    for op, vs in lat.items():
        vs.sort()
        res[f"{op}_avg_us"] = sum(vs) / len(vs) / 1000
        res[f"{op}_p99_us"] = vs[int(0.99 * (len(vs) - 1))] / 1000
        res[f"{op}_n"] = len(vs)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["redis", "memcached", "pg", "pg_unlogged"])
    ap.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 100000, 1000000])
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--cold", action="store_true", help="replay from an empty store (no warm-up)")
    a = ap.parse_args()
    reqs_all = load_trace(max(a.scales))
    for system in a.systems:
        S.stop_all()
        if system == "redis":
            S.start_redis(); client = RedisClient()
        elif system == "memcached":
            S.start_memcached(); client = MemcachedClient()
        else:
            S.start_postgres(); S.ensure_db("trace"); client = PgClient(system == "pg_unlogged")
        for n in a.scales:
            reqs = reqs_all[:n]
            items = [] if a.cold else preload_items(reqs)
            for rep in range(1, a.reps + 1):
                client.flush()
                if items:
                    client.preload(items)
                res = replay(client, reqs, system)
                row = {"system": system, "n": n, "rep": rep, "preloaded": len(items),
                       "mode": "cold" if a.cold else "warm", **res}
                if rep == a.reps:
                    if system == "redis":
                        row["mem"] = S.redis_memory()
                    elif system == "memcached":
                        row["mem"] = S.memcached_memory()
                    else:
                        row["mem"] = {"total_bytes": int(S.psql(
                            "select pg_total_relation_size('kv')", db="trace"))}
                with open(OUT_COLD if a.cold else OUT, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(system, n, rep, round(res["throughput"]), "ops/s",
                      round(res["avg_us"], 1), "us avg", round(res["server_cpu_us_per_op"], 1), "us srv-cpu/op", flush=True)
        S.stop_all()


if __name__ == "__main__":
    main()
