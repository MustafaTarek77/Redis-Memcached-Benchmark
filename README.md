# In-Memory Databases with Redis and Memcached: Benchmark Package

A reproducible benchmarking project comparing **Redis, Memcached, and PostgreSQL** across several workloads, dataset sizes, and persistence configurations.

The project evaluates database performance using:

- YCSB workloads A, B, and C.
- Redis and Memcached benchmarking with `memtier_benchmark`.
- Production cache trace replay using Twitter's Cache Trace dataset.
- Leaderboard operations, including updates, ranking, and top-10 queries.
- PostgreSQL and Redis durability configurations.

---

# 1. Project Structure

The project uses the following directory structure:

```text
redis-memcached-project/
│
├── README.md
│
├── setup/
│   └── build_tools.sh
│
├── data/
│   └── cache-trace/
│       ├── LICENSE
│       ├── README.md
│       ├── samples/
│       │   └── 2020Mar/
│       │       ├── cluster001
│       │       ├── cluster002
│       │       └── ...
│       ├── stat/
│       └── storj/
│
├── conf/
│   ├── redis.conf
│   └── postgresql.extra.conf
│
├── logs/
│   ├── leaderboard.out
│   ├── durability.out
│   ├── ycsb.out
│   ├── memtier.out
│   └── trace_warm.out
│
├── results/
│   ├── leaderboard_raw.jsonl
│   ├── durability_raw.jsonl
│   ├── memtier_raw.jsonl
│   ├── ycsb_raw.jsonl
│   ├── trace_raw.jsonl
│   ├── summary_leaderboard.csv
│   ├── summary_durability.csv
│   ├── summary_memtier.csv
│   ├── summary_ycsb.csv
│   ├── summary_trace.csv
│   └── summary_all.txt
│
├── aggregate.py
├── run_all.sh
├── run_durability.py
├── run_leaderboard.py
├── run_memtier.py
├── run_trace.py
├── run_ycsb.py
├── servers.py
│
├── redis-data/
└── pg-data/
```

The `redis-data/` and `pg-data/` directories contain database runtime data. They may be created automatically by the benchmark scripts.

The `data/cache-trace` directory is inside the project. All benchmark scripts and configurations should use this location rather than an external dataset directory.

---

# 2. Benchmark Environment

## Software requirements

| Component | Version |
|---|---|
| Redis Server | 8.12.0 |
| Memcached | 1.6.45 |
| PostgreSQL | 18.7 |
| YCSB | 0.17.0 |
| memtier_benchmark | Source-built version |
| Python | 3.10 or newer |
| Java | 11 or newer |
| Git | Latest available |
| GCC / G++ | Supported compiler toolchain |

The instructions below use Ubuntu/Debian Linux commands.

## Reference hardware environment

The original reference environment was:

- Linux virtual machine.
- 2 vCPUs.
- Intel Xeon processor at approximately 2.1 GHz.
- 8 GB RAM.
- Virtio virtual disk.
- Client and database servers running on the same machine.
- Database connections over localhost.

The actual machine used for an experiment must be recorded separately.

For example, when running under WSL, record the WSL CPU and memory allocation rather than assuming that the reference VM specifications apply.

Results from different CPUs, memory configurations, operating systems, storage devices, and virtualization environments will differ.

---

# 3. Install System Dependencies

Update the package lists:

```bash
sudo apt update
```

Install the required system dependencies if they are not already installed:

```bash
sudo apt install -y \
    build-essential \
    cmake \
    git \
    curl \
    wget \
    pkg-config \
    libssl-dev \
    libevent-dev \
    libpq-dev \
    zlib1g-dev \
    python3 \
    python3-venv \
    python3-pip \
    openjdk-21-jdk
```

Check the installed versions:

```bash
python3 --version
java -version
gcc --version
git --version
```

The benchmark requires a working C/C++ compiler, Python environment, and Java runtime.

---

# 4. Create the Project Directory

Clone or copy the project into your preferred location.

For example:

```bash
mkdir -p ~/redis-memcached-project
cd ~/redis-memcached-project
```

Make sure the project files are in the project root and that the required directories exist.

```bash
mkdir -p setup conf data logs results
```

Do not overwrite existing project files or database directories when setting up an already configured project.

---

# 5. Download the Benchmark Dataset

The project uses Twitter's Cache Trace dataset.

Repository:

https://github.com/twitter/cache-trace

Clone it directly into the project's `data` directory:

```bash
git clone --depth 1 \
    https://github.com/twitter/cache-trace \
    data/cache-trace
```

**Important:** Do not clone the repository again if `data/cache-trace` already exists.

Verify the downloaded dataset:

```bash
ls data/cache-trace/samples/2020Mar/
```

The directory should contain cluster files such as:

```text
cluster001
cluster002
cluster003
...
cluster054
```

The leaderboard benchmark uses:

- cluster011
- cluster052
- cluster044
- cluster036

Verify the required files:

```bash
ls -lh \
    data/cache-trace/samples/2020Mar/cluster011 \
    data/cache-trace/samples/2020Mar/cluster052 \
    data/cache-trace/samples/2020Mar/cluster044 \
    data/cache-trace/samples/2020Mar/cluster036
```

**Important:** The trace dataset is large. Make sure sufficient disk space is available before downloading it.

---

# 6. Install Python Dependencies

Create a virtual environment:

```bash
python3 -m venv .venv
```

Activate it:

```bash
source .venv/bin/activate
```

Upgrade pip:

```bash
python -m pip install --upgrade pip
```

Install the Python libraries:

```bash
pip install redis hiredis pymemcache "psycopg[binary]"
```

Verify the installation:

```bash
python -c "import redis, hiredis, pymemcache, psycopg; print('Python dependencies installed successfully')"
```

Whenever a new terminal is opened, activate the environment again:

```bash
cd ~/redis-memcached-project
source .venv/bin/activate
```

---

# 7. Build the Database and Benchmark Tools

The project provides a build script:

```text
setup/build_tools.sh
```

The expected installation locations are:

| Tool | Installation directory |
|---|---|
| Redis | `/opt/redis/bin` |
| Memcached | `/opt/memcached/bin` |
| PostgreSQL | `/opt/pg18/bin` |
| YCSB | `/opt/ycsb` |
| memtier_benchmark | `/opt/memtier/bin/memtier_benchmark` |

Run the build script:

```bash
cd ~/redis-memcached-project
chmod +x setup/build_tools.sh
bash setup/build_tools.sh
```

The script requires sudo privileges for system installation and writing to `/opt`.

Wait until the build process finishes.

## Verify Redis

```bash
/opt/redis/bin/redis-server --version
```

Expected version:

```text
Redis server v=8.12.0
```

## Verify Memcached

```bash
/opt/memcached/bin/memcached -h | head -1
```

Expected version:

```text
memcached 1.6.45
```

## Verify PostgreSQL

```bash
/opt/pg18/bin/postgres --version
```

Expected version:

```text
postgres (PostgreSQL) 18.7
```

## Verify memtier_benchmark

```bash
/opt/memtier/bin/memtier_benchmark --version
```

## Verify YCSB

Check the YCSB libraries:

```bash
ls -lah /opt/ycsb/lib/
```

Check the workload files:

```bash
ls -lah /opt/ycsb/workloads/
```

The workload directory must contain:

```text
workloada
workloadb
workloadc
```

YCSB requires both its Java libraries and workload configuration files.

If the workload directory is missing, check the build script and its YCSB installation/copy steps before running the benchmarks.

---

# 8. Configure the Databases

The project contains two configuration files:

```text
conf/redis.conf
conf/postgresql.extra.conf
```

## Redis configuration

The Redis configuration includes settings such as:

```conf
port 6379
bind 127.0.0.1
protected-mode yes
daemonize no

# Persistence disabled for the main cache benchmark
save ""
appendonly no

maxmemory 5gb
maxmemory-policy noeviction
io-threads 1
```

The actual configuration file must be checked before running the benchmark.

The Redis working directory must exist and be accessible to the user running Redis.

In the configured project environment, the Redis data directory is:

```text
/home/smart/redis-memcached-project/redis-data
```

The `dir` setting in `conf/redis.conf` must point to the correct project-specific directory.

For another installation, update this path to match the actual project location.

Do not leave machine-specific paths from another environment in the configuration.

The Redis benchmark startup code recreates its disposable benchmark data directory. Do not store important files inside that directory.

## PostgreSQL configuration

The additional PostgreSQL settings are:

```conf
listen_addresses = '127.0.0.1'
port = 5432
shared_buffers = 2GB
max_connections = 100
```

Other PostgreSQL settings remain at their defaults, including:

```conf
fsync = on
synchronous_commit = on
full_page_writes = on
wal_level = replica
```

The benchmark uses PostgreSQL's durability defaults unless a specific experiment changes them.

---

# 9. PostgreSQL System Account and Permissions

The benchmark starts PostgreSQL under the Linux system account `postgres`.

Check whether the account exists:

```bash
id postgres
```

If it does not exist, create it:

```bash
sudo adduser --system --group \
    --home /var/lib/postgresql \
    --no-create-home postgres
```

Create its home directory:

```bash
sudo mkdir -p /var/lib/postgresql
sudo chown postgres:postgres /var/lib/postgresql
```

The PostgreSQL data directory used by the project is:

```text
redis-memcached-project/pg-data/
```

The directory must be owned by the PostgreSQL system account.

The initialization code in `servers.py` handles first-time PostgreSQL initialization and ownership.

If the project is stored inside a private home directory, PostgreSQL may not be able to traverse the parent directory or write its log file.

On systems using POSIX ACLs, configure the required permissions:

```bash
sudo setfacl -m u:postgres:--x "$HOME"

sudo setfacl -m u:postgres:rwx \
    "$HOME/redis-memcached-project/logs"
```

Replace the project path with the actual location if different.

Authorize sudo before starting the benchmark:

```bash
sudo -v
```

Check the permissions:

```bash
getfacl "$HOME"
getfacl "$HOME/redis-memcached-project/logs"
```

Do not run PostgreSQL itself as root.

**Important:** The benchmark scripts manage PostgreSQL initialization, startup, and shutdown. Do not manually delete or reinitialize `pg-data` after the cluster has been created.

---

# 10. Verify the Project Paths

The benchmark scripts and configurations must use the current project structure.

The cache trace dataset is located at:

```text
data/cache-trace/
```

Check the trace paths used by the scripts:

```bash
grep -n -E "cache-trace|TRACE" \
    run_trace.py run_leaderboard.py
```

If a script references an external dataset directory, update it to use the project's internal `data/cache-trace` directory.

A portable Python path can be constructed with:

```python
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
TRACE_DIR = PROJECT_DIR / "data" / "cache-trace"
```

Use the resulting `TRACE_DIR` when constructing trace file paths.

Also verify that the Redis configuration points to an existing directory.

---

# 11. Verify the Benchmark Environment

Before running the full benchmark, verify the installed tools and project dependencies.

Check the Python environment:

```bash
which python3
python3 --version
```

The Python executable should point to the project's `.venv` directory.

Check YCSB workloads:

```bash
ls -l /opt/ycsb/workloads/workload{a,b,c}
```

Check the trace files:

```bash
ls -lh data/cache-trace/samples/2020Mar/cluster011
```

Check that the PostgreSQL port is available:

```bash
ss -ltnp | grep ':5432'
```

If another application or Docker container is using port 5432, resolve the conflict before starting PostgreSQL.

For example, inspect running Docker containers:

```bash
docker ps
```

Stop only the conflicting container if appropriate. Do not delete it unless deletion is specifically intended.

---

# 12. Smoke Testing

Before starting the complete benchmark, perform small validation tests.

These tests confirm that the database servers and benchmark clients work correctly without running the full workload.

## Database server tests

Redis:

```bash
python -c "import servers; servers.start_redis(); print(servers.redis_cli('ping')); servers.stop_redis()"
```

Expected response:

```text
PONG
```

Memcached and PostgreSQL should also be tested using their corresponding functions in `servers.py`.

## YCSB smoke test

Run a small YCSB test:

```bash
python run_ycsb.py \
    --systems redis memcached postgres \
    --scales 1000 \
    --workloads workloada \
    --reps 1 \
    --load-reps 1 \
    --ops 1000 \
    --threads 1
```

This test validates:

- Database startup.
- Database connection.
- YCSB data loading.
- Read operations.
- Update operations.
- Memory measurement.
- Result recording.

A successful test should produce results for all three database systems without Java or database errors.

The smoke-test measurements are not part of the final benchmark and must be removed from the raw results before the actual experiment.

For example, if the results directory was empty before the smoke test:

```bash
rm results/ycsb_raw.jsonl
```

Only remove smoke-test files after confirming that they contain no final benchmark measurements.

---

# 13. Run the Benchmarks

Before starting, make sure:

- All database tools are installed.
- YCSB libraries and workload files exist.
- The cache trace dataset is available.
- Redis and PostgreSQL configuration paths are correct.
- PostgreSQL permissions are configured.
- The Python virtual environment is activated.
- PostgreSQL port 5432 is available.
- Smoke tests have passed.

## Option A: Run all benchmarks

The easiest way to execute the complete benchmark suite is:

```bash
cd ~/redis-memcached-project
source .venv/bin/activate
sudo -v
bash run_all.sh
```

The current `run_all.sh` executes the benchmarks in this order:

| Order | Benchmark | Script |
|---:|---|---|
| 1 | Leaderboard | `run_leaderboard.py` |
| 2 | Durability | `run_durability.py` |
| 3 | YCSB | `run_ycsb.py` |
| 4 | Redis vs Memcached | `run_memtier.py` |
| 5 | Warm production trace | `run_trace.py` |
| 6 | Result aggregation | `aggregate.py` |

The YCSB command in the runner is:

```bash
python3 run_ycsb.py --ops 50000
```

The other benchmark scripts use their configured default parameters.

The full execution may take several hours. The original estimate was approximately 3.5 hours on the reference 2-vCPU / 8-GB machine. Actual execution time depends on the hardware and workload.

### Fail-fast behavior

The current `run_all.sh` uses:

```bash
set -Eeuo pipefail
```

This means that if a benchmark command fails, the script stops instead of continuing to the next benchmark.

Each benchmark's output is redirected to its corresponding log file in `logs/`.

The runner prints completion messages such as:

```text
LEADERBOARD_DONE
DURABILITY_DONE
YCSB_DONE
MEMTIER_DONE
TRACE_WARM_DONE
ALL_BENCHMARKS_COMPLETED
```

The final message indicates that all benchmark commands and aggregation completed successfully.

## Option B: Run individual benchmarks

You can execute each benchmark separately.

Activate the virtual environment:

```bash
source .venv/bin/activate
```

Run the leaderboard benchmark:

```bash
python3 run_leaderboard.py
```

Run the durability benchmark:

```bash
python3 run_durability.py
```

Run YCSB:

```bash
python3 run_ycsb.py --ops 50000
```

Run memtier:

```bash
python3 run_memtier.py
```

Run the warm production trace:

```bash
python3 run_trace.py
```

Run the cold production trace:

```bash
python3 run_trace.py --cold
```

The cold replay is optional and is not included in the default `run_all.sh` execution.

---

# 14. Benchmark Methodology

## YCSB

YCSB 0.17.0 is used to compare Redis, Memcached, and PostgreSQL.

The benchmark uses:

- Synthetic records.
- Zipfian access distribution.
- Workloads A, B, and C.
- Dataset sizes of 1,000, 10,000, 100,000, and 1,000,000 records.
- Six configured load repetitions.
- Six configured run repetitions.
- Four client threads by default.
- A configurable number of operations.

The default full benchmark command is:

```bash
python3 run_ycsb.py --ops 50000
```

The YCSB raw measurements are written to:

```text
results/ycsb_raw.jsonl
```

The first repetition is intended to be treated as a warm-up. Before publishing final averages, verify that `aggregate.py` actually excludes the first repetition.

## memtier_benchmark

This experiment compares Redis and Memcached using the same benchmarking client.

The benchmark uses memtier_benchmark to generate requests and measure throughput and latency.

The results are stored in:

```text
results/memtier_raw.jsonl
```

## Production Cache Trace

The trace benchmark replays real cache request patterns from Twitter's Cache Trace dataset.

The project supports:

- Warm-cache replay.
- Cold-cache replay.

The warm replay is executed by default:

```bash
python3 run_trace.py
```

The cold replay can be executed with:

```bash
python3 run_trace.py --cold
```

The trace results are stored in:

```text
results/trace_raw.jsonl
results/trace_cold_raw.jsonl
```

## Leaderboard

The leaderboard experiment evaluates update operations, ranking, and top-10 queries.

It uses the selected production trace clusters:

```text
cluster011
cluster052
cluster044
cluster036
```

The raw results are stored in:

```text
results/leaderboard_raw.jsonl
```

## Durability

The durability experiment evaluates YCSB Workload A under different persistence configurations.

The configured experiment includes:

- Memcached.
- Redis without persistence.
- Redis RDB.
- Redis AOF with `everysec`.
- Redis AOF with `always`.
- PostgreSQL asynchronous commit.
- PostgreSQL default durability.

It uses a 100,000-record dataset by default.

The raw measurements are stored in:

```text
results/durability_raw.jsonl
```

The durability script is separate from the main YCSB experiment. Its configuration-specific settings should be checked in `run_durability.py` before interpreting the results.

---

# 15. Repetitions and Result Aggregation

The benchmark scripts configure six repetitions for several measurements.

The intended methodology is:

- Repetition 1 is discarded as a warm-up.
- Repetitions 2–6 are used for the final average.
- The aggregation script calculates summary statistics.

However, the exclusion of the first repetition must be verified in the actual aggregation implementation before treating the reported averages as warm-up-adjusted results.

Run aggregation separately if the raw results already exist:

```bash
python3 aggregate.py
```

The script generates summary files in `results/`, including:

```text
summary_leaderboard.csv
summary_durability.csv
summary_memtier.csv
summary_ycsb.csv
summary_trace.csv
summary_all.txt
```

The raw JSONL files should be preserved because they contain the individual measurements.

Do not delete raw measurements before checking the aggregated results.

## Important: Raw result files append data

The benchmark scripts write measurements to JSONL files. Running a benchmark again may append new records to an existing file.

Therefore:

1. Do not rerun a failed benchmark blindly.
2. Inspect the corresponding log.
3. Identify which measurements were completed.
4. Back up the partial results.
5. Decide whether to resume or restart the affected experiment.
6. Avoid mixing measurements from different runs in the same final dataset.

For a completely fresh benchmark campaign, back up the previous results before clearing the output files.

---

# 16. Monitor Benchmark Execution

Open another terminal and navigate to the project directory:

```bash
cd ~/redis-memcached-project
```

Check running processes:

```bash
ps aux | grep -E \
    'redis-server|memcached|postgres|java|memtier' \
    | grep -v grep
```

Monitor the benchmark logs:

```bash
tail -f logs/leaderboard.out
```

Other log files:

```bash
tail -f logs/durability.out
tail -f logs/ycsb.out
tail -f logs/memtier.out
tail -f logs/trace_warm.out
```

Check available memory:

```bash
free -h
```

Check disk space:

```bash
df -h .
```

Check the size of the result files:

```bash
ls -lh results/
```

The benchmark output is redirected to log files, so the main terminal may not display continuous progress.

---

# 17. Verify Benchmark Completion

After running the complete benchmark suite, verify that the final completion message appeared:

```text
ALL_BENCHMARKS_COMPLETED
```

Check the logs:

```bash
ls -lh logs/
```

Check the raw result files:

```bash
ls -lh results/
```

Display the aggregated results:

```bash
cat results/summary_all.txt
```

Inspect the individual logs if necessary:

```bash
tail -100 logs/leaderboard.out
tail -100 logs/durability.out
tail -100 logs/ycsb.out
tail -100 logs/memtier.out
tail -100 logs/trace_warm.out
```

Do not assume that the existence of a CSV file means every benchmark completed successfully.

Check that:

- All benchmark stages completed.
- The raw files contain the expected measurements.
- No benchmark errors appear in the logs.
- Aggregated summaries contain valid values.
- The expected dataset sizes and configurations are represented.

If a benchmark failed, inspect its log and preserve its partial results before deciding how to rerun it.

---

# 18. Important Reproducibility Notes

For meaningful comparisons:

1. Run all databases on the same machine.
2. Use the same client machine and network conditions.
3. Avoid running other heavy applications during the experiments.
4. Keep the database configurations consistent across repetitions.
5. Use the same dataset sizes and operation counts.
6. Preserve raw benchmark output.
7. Apply the warm-up exclusion consistently and verify it in the aggregation code.
8. Record CPU, memory, operating system, and software versions.
9. Do not compare results from different hardware environments as if they were measured under identical conditions.
10. Verify successful completion before using aggregated results in the report.
11. Record any failed or interrupted experiments.
12. Keep the benchmark logs and raw results together.

The reference configuration uses 2 vCPUs and 8 GB RAM. If the benchmark is run on different hardware or under WSL, record the actual environment alongside the results.

---

# 19. Quick Start

After the initial installation and configuration, the following commands are sufficient to execute the complete benchmark suite:

```bash
# Navigate to the project
cd ~/redis-memcached-project

# Activate Python environment
source .venv/bin/activate

# Authorize required sudo operations
sudo -v

# Check the dataset
ls data/cache-trace/samples/2020Mar/

# Check YCSB workloads
ls /opt/ycsb/workloads/

# Check PostgreSQL port
ss -ltnp | grep ':5432'

# Validate the benchmark runner
bash -n run_all.sh

# Run all benchmarks
bash run_all.sh

# Display final results after successful completion
cat results/summary_all.txt
```

**Important:** The quick-start commands assume the initial installation, configuration, permissions, and smoke tests have already been completed.

---

**Project:** In-Memory Databases with Redis and Memcached: Benchmark Package

**Purpose:** Reproducible performance comparison of Redis, Memcached, and PostgreSQL using synthetic workloads and production cache traces.