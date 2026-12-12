"""Start/stop/flush helpers for Redis, Memcached and PostgreSQL used by all benchmarks.

Paths assume the source builds used in the report:
  Redis 8.12.0      -> /opt/redis/bin
  Memcached 1.6.45  -> /opt/memcached/bin
  PostgreSQL 18.7   -> /opt/pg18/bin
Override with env vars REDIS_BIN, MEMCACHED_BIN, PG_BIN if your install differs.
"""
import os, subprocess, time, socket, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
REDIS_BIN = os.environ.get("REDIS_BIN", "/opt/redis/bin")
MEMCACHED_BIN = os.environ.get("MEMCACHED_BIN", "/opt/memcached/bin")
PG_BIN = os.environ.get("PG_BIN", "/opt/pg18/bin")
PG_DATA = os.environ.get("PG_DATA", os.path.join(HERE, "pg-data"))
PG_USER = os.environ.get("PG_USER", "bench")
LOGS = os.path.join(HERE, "logs")
os.makedirs(LOGS, exist_ok=True)


def _wait_port(port, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"port {port} did not open")


def _run(cmd, **kw):
    return subprocess.run(cmd, shell=True, check=True, capture_output=True, text=True, **kw)


# ---------------- Redis ----------------
def start_redis(extra=""):
    stop_redis()
    d = os.path.join(HERE, "redis-data")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    subprocess.Popen(f"{REDIS_BIN}/redis-server {HERE}/conf/redis.conf {extra} "
                     f"> {LOGS}/redis.log 2>&1", shell=True)
    _wait_port(6379)
    time.sleep(0.5)


def stop_redis():
    subprocess.run(f"{REDIS_BIN}/redis-cli -p 6379 shutdown nosave", shell=True,
                   capture_output=True)
    time.sleep(1)


def redis_cli(cmd):
    return _run(f"{REDIS_BIN}/redis-cli -p 6379 {cmd}").stdout.strip()


def redis_memory():
    out = redis_cli("info memory")
    vals = dict(l.split(":", 1) for l in out.splitlines() if ":" in l)
    return {"used_memory": int(vals["used_memory"]),
            "used_memory_rss": int(vals["used_memory_rss"])}


def flush_redis():
    redis_cli("flushall sync")


# ---------------- Memcached ----------------
def start_memcached(mem_mb=5120, threads=4):
    stop_memcached()
    subprocess.Popen(f"{MEMCACHED_BIN}/memcached -u root -l 127.0.0.1 -p 11211 "
                     f"-m {mem_mb} -t {threads} -c 4096 > {LOGS}/memcached.log 2>&1",
                     shell=True)
    _wait_port(11211)
    time.sleep(0.5)


def stop_memcached():
    subprocess.run("pkill -x memcached", shell=True, capture_output=True)
    time.sleep(1)


def _mc_cmd(cmd):
    with socket.create_connection(("127.0.0.1", 11211), timeout=5) as s:
        s.settimeout(5)
        s.sendall((cmd + "\r\n").encode())

        if cmd.strip().lower() == "version":
            return s.makefile("rb").readline().decode()

        buf = b""
        while not (buf.endswith(b"END\r\n") or buf.endswith(b"OK\r\n")):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk

    return buf.decode()


def memcached_memory():
    stats = {}
    for line in _mc_cmd("stats").splitlines():
        p = line.split()
        if len(p) == 3 and p[0] == "STAT":
            stats[p[1]] = p[2]
    slabs = {}
    for line in _mc_cmd("stats slabs").splitlines():
        p = line.split()
        if len(p) == 3 and p[0] == "STAT" and ":" not in p[1]:
            slabs[p[1]] = p[2]
    return {"bytes": int(stats["bytes"]), "total_malloced": int(slabs.get("total_malloced", 0)),
            "curr_items": int(stats["curr_items"])}


def flush_memcached():
    _mc_cmd("flush_all")
    time.sleep(1.1)  # flush_all marks items invalid as of the current second


# ---------------- PostgreSQL ----------------
def init_postgres():
    version_file = os.path.join(PG_DATA, "PG_VERSION")
    check = subprocess.run(
        ["sudo", "-u", "postgres", "test", "-f", version_file]
    )

    if check.returncode != 0:
        os.makedirs(PG_DATA, exist_ok=True)
        subprocess.run(
            ["sudo", "chown", "-R", "postgres:postgres", PG_DATA],
            check=True
        )
        subprocess.run(
            ["sudo", "-u", "postgres", f"{PG_BIN}/initdb",
             "-D", PG_DATA, "-U", PG_USER, "--auth=trust"],
            check=True, capture_output=True, text=True
        )

    with open(os.path.join(HERE, "conf", "postgresql.extra.conf")) as f:
        extra = f.read()

    config_file = os.path.join(PG_DATA, "postgresql.conf")
    current = subprocess.run(
        ["sudo", "-u", "postgres", "cat", config_file],
        check=True, capture_output=True, text=True
    ).stdout

    if "listen_addresses = '127.0.0.1'" not in current:
        subprocess.run(
            ["sudo", "-u", "postgres", "bash", "-c",
             f"cat >> '{config_file}'"],
            input="\\n" + extra,
            text=True, check=True
        )


def start_postgres(extra_opts=""):
    init_postgres()
    stop_postgres()
    subprocess.run(
        ["sudo", "-u", "postgres", f"{PG_BIN}/pg_ctl",
         "-D", PG_DATA, "-l", os.path.join(LOGS, "postgres.log"),
         "-o", extra_opts, "-w", "start"],
        check=True, capture_output=True, text=True
    )
    _wait_port(5432)


def stop_postgres():
    subprocess.run(
        ["sudo", "-u", "postgres", f"{PG_BIN}/pg_ctl",
         "-D", PG_DATA, "-m", "fast", "-w", "stop"],
        capture_output=True, text=True
    )
    time.sleep(1)


def psql(sql, db="postgres"):
    return _run(f"{PG_BIN}/psql -h 127.0.0.1 -U {PG_USER} -d {db} -Atq -c \"{sql}\"").stdout.strip()


def ensure_db(db):
    if psql(f"select 1 from pg_database where datname='{db}'") != "1":
        psql(f"create database {db}")


def stop_all():
    stop_redis(); stop_memcached(); stop_postgres()


# ---------------- server CPU accounting ----------------
_TCK = os.sysconf("SC_CLK_TCK")
_NAMES = {"redis": ("redis-server",), "memcached": ("memcached",), "postgres": ("postgres",)}


def server_cpu_seconds(system):
    """User+system CPU seconds consumed so far by the server's processes.
    For PostgreSQL this is every live postgres process plus the CPU of exited backends
    (reaped by the postmaster, so counted in its cutime/cstime)."""
    names = _NAMES["postgres" if system.startswith("pg") else system]
    total = 0.0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat") as f:
                st = f.read()
        except OSError:
            continue
        comm = st[st.index("(") + 1: st.rindex(")")]
        if comm not in names:
            continue
        f = st[st.rindex(")") + 2:].split()
        utime, stime, cutime, cstime, ppid = int(f[11]), int(f[12]), int(f[13]), int(f[14]), int(f[1])
        total += (utime + stime) / _TCK
        if names == ("postgres",) and comm == "postgres":
            try:  # postmaster = postgres process whose parent is not postgres
                with open(f"/proc/{ppid}/stat") as g:
                    pst = g.read()
                if pst[pst.index("(") + 1: pst.rindex(")")] != "postgres":
                    total += (cutime + cstime) / _TCK
            except OSError:
                pass
    return total
