#!/bin/bash
# Run the complete benchmark suite.
# Stop immediately if any benchmark fails.

set -Eeuo pipefail

cd "$(dirname "$0")"

echo "Starting benchmark suite..."

python3 run_leaderboard.py > logs/leaderboard.out 2>&1
echo "LEADERBOARD_DONE"

python3 run_durability.py > logs/durability.out 2>&1
echo "DURABILITY_DONE"

python3 run_ycsb.py --ops 50000 > logs/ycsb.out 2>&1
echo "YCSB_DONE"

python3 run_memtier.py > logs/memtier.out 2>&1
echo "MEMTIER_DONE"

python3 run_trace.py > logs/trace_warm.out 2>&1
echo "TRACE_WARM_DONE"

python3 aggregate.py > results/summary_all.txt 2>&1
echo "ALL_BENCHMARKS_COMPLETED"
