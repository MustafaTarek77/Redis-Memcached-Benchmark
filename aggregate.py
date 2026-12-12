"""Aggregate raw benchmark results: drop repetition 1, average repetitions 2..N.
Writes results/summary_<bench>.csv and prints a compact table."""
import json, os, statistics, sys, csv, collections, math

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "results")


def load(name):
    p = os.path.join(R, f"{name}_raw.jsonl")
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p)]


def agg(rows, keys, metrics):
    groups = collections.OrderedDict()
    for r in rows:
        if r.get("rep", 1) <= 1:
            continue
        groups.setdefault(tuple(r[k] for k in keys), []).append(r)
    out = []
    for g, rs in groups.items():
        row = dict(zip(keys, g))
        row["runs"] = len(rs)
        for m in metrics:
            vals = [r[m] for r in rs if r.get(m) is not None]
            if vals:
                row[m] = statistics.mean(vals)
                row[m + "_sd"] = math.sqrt(sum((x - row[m]) ** 2 for x in vals) / (len(vals) - 1)) if len(vals) > 1 else 0.0
        out.append(row)
    return out


def write(name, rows):
    if not rows:
        return
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(R, f"summary_{name}.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def main():
    ycsb = load("ycsb")
    if ycsb:
        m = ["throughput", "read_avg_us", "read_p99_us", "update_avg_us", "update_p99_us",
             "insert_avg_us", "insert_p99_us", "server_cpu_us_per_op"]
        rows = agg([r for r in ycsb if r["workload"] != "memory"], ["system", "workload", "n"], m)
        write("ycsb", rows)
        mem = [r for r in ycsb if r["workload"] == "memory"]
        with open(os.path.join(R, "summary_ycsb_memory.json"), "w") as f:
            json.dump(mem, f, indent=1)
    tr = load("trace")
    if tr:
        m = ["throughput", "avg_us", "p99_us", "hit_ratio", "server_cpu_us_per_op",
             "get_avg_us", "get_p99_us", "add_avg_us", "add_p99_us", "gets_avg_us",
             "cas_avg_us", "cas_p99_us", "delete_avg_us"]
        write("trace", agg(tr, ["system", "n"], m))
        with open(os.path.join(R, "summary_trace_memory.json"), "w") as f:
            json.dump([{"system": r["system"], "n": r["n"], **r["mem"]} for r in tr if "mem" in r], f, indent=1)
    lb = load("leaderboard")
    if lb:
        m = ["update_avg_us", "update_p99_us", "top10_avg_us", "top10_p99_us", "rank_avg_us", "rank_p99_us"]
        write("leaderboard", agg(lb, ["system", "n"], m))
    du = load("durability")
    if du:
        m = ["throughput", "read_avg_us", "update_avg_us", "update_p99_us", "server_cpu_us_per_op"]
        write("durability", agg(du, ["config"], m))
    mt = load("memtier")
    if mt:
        m = ["ops_sec", "avg_ms", "p99_ms", "gets_avg_ms", "sets_avg_ms", "server_cpu_us_per_op"]
        write("memtier", agg(mt, ["system", "n"], m))
    for f in sorted(os.listdir(R)):
        if f.startswith("summary_") and f.endswith(".csv"):
            print("==", f)
            print(open(os.path.join(R, f)).read())


if __name__ == "__main__":
    main()
