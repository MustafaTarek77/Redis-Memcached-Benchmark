"""Benchmark 1b: memtier_benchmark (Redis Ltd's open-source load generator), Redis vs Memcached
with the SAME C client, to remove client-library differences from the comparison.
For each scale N (1K..1M keys of 1 KB): pre-populate all N keys, then run a cache-like mix
(1 SET : 10 GET, uniformly random keys) for 10 s with 2 threads x 25 connections.
Each run is repeated REPS times; the first is discarded."""
import argparse, json, os, subprocess, tempfile
import servers as S

HERE = os.path.dirname(os.path.abspath(__file__))
MEMTIER = os.environ.get("MEMTIER", "/opt/memtier/bin/memtier_benchmark")
OUT = os.path.join(HERE, "results", "memtier_raw.jsonl")


def memtier(proto, port, args):
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        path = f.name
    cmd = [MEMTIER, "-s", "127.0.0.1", "-p", str(port), "--protocol", proto, "--hide-histogram",
           "--json-out-file", path] + args
    c0 = S.server_cpu_seconds("redis" if proto == "redis" else "memcached")
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    cpu = S.server_cpu_seconds("redis" if proto == "redis" else "memcached") - c0
    d = json.load(open(path))
    os.unlink(path)
    tot = d["ALL STATS"]["Totals"]
    res = {"ops_sec": tot["Ops/sec"], "avg_ms": tot["Average Latency"],
           "p99_ms": tot.get("Percentile Latencies", {}).get("p99.00", None),
           "server_cpu_s": cpu}
    for op in ("Gets", "Sets"):
        st = d["ALL STATS"].get(op, {})
        if st:
            res[f"{op.lower()}_avg_ms"] = st.get("Average Latency")
            res[f"{op.lower()}_p99_ms"] = st.get("Percentile Latencies", {}).get("p99.00")
            res[f"{op.lower()}_count"] = st.get("Count")
    if "Count" in tot:
        res["count"] = tot["Count"]
        res["server_cpu_us_per_op"] = cpu / tot["Count"] * 1e6
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--systems", nargs="+", default=["redis", "memcached"])
    ap.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 100000, 1000000])
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--seconds", type=int, default=10)
    a = ap.parse_args()
    for system in a.systems:
        S.stop_all()
        if system == "redis":
            S.start_redis(); proto, port = "redis", 6379
        else:
            S.start_memcached(); proto, port = "memcache_text", 11211
        for n in a.scales:
            (S.flush_redis if system == "redis" else S.flush_memcached)()
            memtier(proto, port, ["-t", "1", "-c", "1", "--ratio", "1:0", "--key-pattern", "P:P",
                                  "--key-minimum", "1", "--key-maximum", str(n), "-n", "allkeys",
                                  "-d", "1024"])
            for rep in range(1, a.reps + 1):
                res = memtier(proto, port, ["-t", "2", "-c", "25", "--ratio", "1:10",
                                            "--key-pattern", "R:R", "--key-minimum", "1",
                                            "--key-maximum", str(n), "--test-time", str(a.seconds),
                                            "-d", "1024", "--distinct-client-seed"])
                row = {"system": system, "n": n, "rep": rep, **res}
                with open(OUT, "a") as f:
                    f.write(json.dumps(row) + "\n")
                print(json.dumps(row), flush=True)
        S.stop_all()


if __name__ == "__main__":
    main()
