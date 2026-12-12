#!/bin/bash
# Builds the exact tool versions used in the report from source (Ubuntu 24.04).
# Redis 8.12.0, Memcached 1.6.45, PostgreSQL 18.7, YCSB 0.17.0 (+ memcached binding), memtier_benchmark.
set -euo pipefail
B=${BUILD_DIR:-$HOME/build}; mkdir -p "$B"; cd "$B"
sudo apt-get install -y build-essential pkg-config libevent-dev autoconf automake libtool bison flex \
  libreadline-dev zlib1g-dev libssl-dev libpostgresql-jdbc-java liblog4j1.2-java openjdk-21-jdk-headless

git clone -q --depth 1 --branch 8.12.0 https://github.com/redis/redis.git redis-8.12.0
(cd redis-8.12.0 && make -j"$(nproc)" BUILD_TLS=no && sudo make PREFIX=/opt/redis install)

git clone -q --depth 1 --branch 1.6.45 https://github.com/memcached/memcached.git memcached-1.6.45
(cd memcached-1.6.45 && ./autogen.sh && ./configure --prefix=/opt/memcached && make -j"$(nproc)" && sudo make install)

git clone -q --depth 1 --branch REL_18_7 https://github.com/postgres/postgres.git postgres-18.7
(cd postgres-18.7 && ./configure --prefix=/opt/pg18 --without-icu && make -j"$(nproc)" && sudo make install)

git clone -q --depth 1 https://github.com/RedisLabs/memtier_benchmark.git
(cd memtier_benchmark && autoreconf -ivf && ./configure --prefix=/opt/memtier && make -j"$(nproc)" && sudo make install)

# YCSB 0.17.0: redis + jdbc bindings from the release, memcached binding compiled from source
for b in redis jdbc; do
  curl -sL -o ycsb-$b.tar.gz https://github.com/brianfrankcooper/YCSB/releases/download/0.17.0/ycsb-$b-binding-0.17.0.tar.gz
  tar xzf ycsb-$b.tar.gz
done
git clone -q --depth 1 --branch 0.17.0 https://github.com/brianfrankcooper/YCSB.git ycsb-src
git clone -q --depth 1 https://github.com/couchbase/spymemcached.git
# spymemcached without its optional log4j/slf4j/spring/metrics integrations
(cd spymemcached && find src/main/java -name '*.java' > all.txt \
  && grep -lE "import (org\.apache\.log4j|org\.slf4j|org\.springframework|com\.codahale)" $(cat all.txt) > excl.txt \
  && echo src/main/java/net/spy/memcached/compat/log/SLF4JLogger.java >> excl.txt \
  && sed -i 's/^import net.spy.memcached.metrics.DefaultMetricCollector;//; s/metrics = new DefaultMetricCollector();/metrics = new NoopMetricCollector();/' src/main/java/net/spy/memcached/DefaultConnectionFactory.java \
  && grep -vxFf excl.txt all.txt > incl.txt && mkdir -p ../spy-classes \
  && javac -nowarn -encoding UTF-8 -d ../spy-classes @incl.txt && (cd ../spy-classes && jar cf ../spymemcached-local.jar .))
R=ycsb-redis-binding-0.17.0/lib; L=/usr/share/java/log4j-1.2.jar
mkdir -p mc-classes && javac -nowarn -d mc-classes \
  -cp "$R/core-0.17.0.jar:$R/HdrHistogram-2.1.4.jar:$R/jackson-core-asl-1.9.4.jar:$R/jackson-mapper-asl-1.9.4.jar:spymemcached-local.jar:$L" \
  ycsb-src/memcached/src/main/java/site/ycsb/db/*.java
(cd mc-classes && jar cf ../memcached-binding-0.17.0-local.jar .)
sudo mkdir -p /opt/ycsb/lib
sudo cp $R/*.jar ycsb-jdbc-binding-0.17.0/lib/*.jar spymemcached-local.jar memcached-binding-0.17.0-local.jar \
  $L /usr/share/java/postgresql.jar /opt/ycsb/lib/
sudo cp -r ycsb-redis-binding-0.17.0/workloads /opt/ycsb/
echo "done"
