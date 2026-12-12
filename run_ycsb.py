"""YCSB 0.17.0 standard benchmark: Redis vs Memcached vs PostgreSQL.

For every system and every scale (1K, 10K, 100K, 1M records):
  * LOAD phase (inserts) repeated REPS times, flushing the store in between.
  * RUN phase for core workloads A (50/50 read/update), B (95/5) and C (100% read),
    each repeated REPS times on the loaded data.
The first repetition of every measurement is discarded (cold caches, JIT, connection
set-up) and the remaining REPS-1 are averaged, as required by the project brief.

Usage:  python3 run_ycsb.py --systems redis memcached postgres --scales 1000 10000 100000 1000000
Results: results/ycsb_raw.jsonl (one line per run)
"""
import argparse, json, os, re, subprocess, time
import servers as S

HERE = os.path.dirname(os.path.abspath(__file__))
YCSB_HOME = os.environ.get("YCSB_HOME", "/opt/ycsb")
CP = f"{YCSB_HOME}/lib/*"
OUT = os.path.join(HERE, "results", "ycsb_raw.jsonl")

DB_CLASS = {
    "redis": "site.ycsb.db.RedisClient",
    "memcached": "site.ycsb.db.MemcachedClient",
    "postgres": "site.ycsb.db.JdbcDBClient",
}
DB_PROPS = {
    "redis": ["redis.host=127.0.0.1", "redis.port=6379"],
    "memcached": ["memcached.hosts=127.0.0.1:11211"],
    "postgres": ["db.driver=org.postgresql.Driver",
                 "db.url=jdbc:postgresql://127.0.0.1:5432/ycsb",
                 f"db.user={S.PG_USER}", "db.passwd="],
}
CREATE_TABLE = ("CREATE TABLE IF NOT EXISTS usertable (YCSB_KEY VARCHAR(255) PRIMARY KEY, "
                + ", ".join(f"FIELD{i} TEXT" for i in range(10)) + ")")


def parse(out):
    res = {}
    for line in out.splitlines():
        m = re.match(r"\[(\w[\w-]*)\], ([^,]+), ([\d.eE+-]+|NaN)", line)
        if not m:
            continue
        sec, metric, val = m.group(1), m.group(2).strip(), m.group(3)
        try:
            v = float(val)
        except ValueError:
            continue
        if sec == "OVERALL" and metric.startswith("Throughput"):
            res["throughput"] = v
        elif sec == "OVERALL" and metric.startswith("RunTime"):
            res["runtime_ms"] = v
        elif sec in ("READ", "UPDATE", "INSERT"):
            key = {"AverageLatency(us)": "avg_us", "99thPercentileLatency(us)": "p99_us",
                   "95thPercentileLatency(us)": "p95_us", "Operations": "ops"}.get(metric)
            if key:
                res[f"{sec.lower()}_{key}"] = v
        elif sec.endswith("-FAILED") and metric == "Operations":
            res[f"{sec.lower()}"] = v
    return res


def ycsb(system, phase, workload, n, ops, threads):
    cmd = ["java", "-Xmx2g", "-cp", CP, "site.ycsb.Client",
           "-load" if phase == "load" else "-t",
           "-db", DB_CLASS[system], "-P", f"{YCSB_HOME}/workloads/{workload}",
           "-threads", str(threads),
           "-p", f"recordcount={n}", "-p", f"operationcount={ops}",
           "-p", "measurementtype=hdrhistogram"]
    for p in DB_PROPS[system]:
        cmd += ["-p", p]
    c0 = S.server_cpu_seconds(system)
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True)
    wall = time.time() - t0
    cpu = S.server_cpu_seconds(system) - c0
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-2000:])
    res = parse(r.stdout)
    res["wall_s"] = wall
    res["server_cpu_s"] = cpu
    res["server_cpu_us_per_op"] = cpu / ops * 1e6
    return res


def flush(system):
    if system == "redis":
        S.flush_redis()
    elif system == "memcached":
        S.flush_memcached()
    else:
        S.psql("TRUNCATE usertable", db="ycsb")
        S.psql("CHECKPOINT", db="ycsb")


def memory(system):
    if system == "redis":
        return S.redis_memory()
    if system == "memcached":
        return S.memcached_memory()
    return {"table_bytes": int(S.psql("select pg_table_size('usertable')", db="ycsb")),
            "total_bytes": int(S.psql("select pg_total_relation_size('usertable')", db="ycsb"))}


def start(system):
    S.stop_all()
    if system == "redis":
        S.start_redis()
    elif system == "memcached":
        S.start_memcached()
    else:
        S.start_postgres()
        S.ensure_db("ycsb")
        S.psql(CREATE_TABLE, db="ycsb")


def record(row):
    with open(OUT, "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["redis", "memcached", "postgres"])
    ap.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 100000, 1000000])
    ap.add_argument("--workloads", nargs="+", default=["workloada", "workloadb", "workloadc"])
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--load-reps", type=int, default=6)
    ap.add_argument("--ops", type=int, default=100000)
    ap.add_argument("--threads", type=int, default=4)
    a = ap.parse_args()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    for system in a.systems:
        start(system)
        for n in a.scales:
            for rep in range(1, a.load_reps + 1):
                flush(system)
                res = ycsb(system, "load", "workloada", n, n, a.threads)
                record({"system": system, "n": n, "workload": "load", "rep": rep, **res})
            if system == "postgres":
                S.psql("VACUUM ANALYZE usertable", db="ycsb")
            record({"system": system, "n": n, "workload": "memory", "rep": 0, **memory(system)})
            for w in a.workloads:
                for rep in range(1, a.reps + 1):
                    res = ycsb(system, "run", w, n, a.ops, a.threads)
                    record({"system": system, "n": n, "workload": w, "rep": rep, **res})
        S.stop_all()


if __name__ == "__main__":
    main()
