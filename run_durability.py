"""Durability spectrum experiment: what does each durability level cost?
YCSB workload A (50% read / 50% update) on 100K records, REPS runs (first discarded), for:
  memcached            no persistence at all
  redis_none           Redis, no RDB/AOF (main benchmark setting)
  redis_rdb            Redis default snapshotting (save 3600 1 300 100 60 10000)
  redis_aof_everysec   Redis AOF, fsync once per second (the usual production setting)
  redis_aof_always     Redis AOF, fsync before every reply
  pg_async             PostgreSQL, synchronous_commit=off (commits not flushed immediately)
  pg_default           PostgreSQL defaults (fsync every commit)
"""
import argparse, json, os
import servers as S
import run_ycsb as Y

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results", "durability_raw.jsonl")

CONFIGS = {
    "memcached": ("memcached", lambda: S.start_memcached()),
    "redis_none": ("redis", lambda: S.start_redis()),
    "redis_rdb": ("redis", lambda: S.start_redis('--save "3600 1 300 100 60 10000"')),
    "redis_aof_everysec": ("redis", lambda: S.start_redis("--appendonly yes --appendfsync everysec")),
    "redis_aof_always": ("redis", lambda: S.start_redis("--appendonly yes --appendfsync always")),
    "pg_async": ("postgres", lambda: S.start_postgres("-c synchronous_commit=off")),
    "pg_default": ("postgres", lambda: S.start_postgres()),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="+", default=list(CONFIGS))
    ap.add_argument("--n", type=int, default=100000)
    ap.add_argument("--ops", type=int, default=100000)
    ap.add_argument("--reps", type=int, default=6)
    a = ap.parse_args()
    for cfg in a.configs:
        system, start = CONFIGS[cfg]
        S.stop_all(); start()
        if system == "postgres":
            S.ensure_db("ycsb"); S.psql(Y.CREATE_TABLE, db="ycsb")
        Y.flush(system)
        Y.ycsb(system, "load", "workloada", a.n, a.n, 4)
        for rep in range(1, a.reps + 1):
            res = Y.ycsb(system, "run", "workloada", a.n, a.ops, 4)
            row = {"config": cfg, "n": a.n, "rep": rep, **res}
            with open(OUT, "a") as f:
                f.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)
    S.stop_all()


if __name__ == "__main__":
    main()
