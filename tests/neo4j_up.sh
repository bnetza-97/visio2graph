#!/usr/bin/env bash
# Starts a throw-away Neo4j in Docker for tests/test_neo4j.py and prints the settings the tests read.
#   usage: tests/neo4j_up.sh          start (or reuse) the container
#          tests/neo4j_up.sh down     remove it
# Listens on 127.0.0.1 only, on ports that do not collide with a Neo4j you may already run.
set -eu
name="${V2G_NEO4J_CONTAINER:-v2g-neo4j}"
port="${V2G_NEO4J_PORT:-17687}"
pass="${V2G_NEO4J_PASSWORD:-v2g-test-pass}"
image="${V2G_NEO4J_IMAGE:-neo4j:5-community}"

if [ "${1:-}" = "down" ]; then
  docker rm -f "$name" >/dev/null && echo "removed $name"
  exit 0
fi
if [ -z "$(docker ps -q -f "name=^${name}$")" ]; then
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" -p "127.0.0.1:${port}:7687" -e "NEO4J_AUTH=neo4j/${pass}" "$image" >/dev/null
fi
for _ in $(seq 60); do
  docker exec "$name" cypher-shell -u neo4j -p "$pass" "RETURN 1" >/dev/null 2>&1 && break
  sleep 2
done
docker exec "$name" cypher-shell -u neo4j -p "$pass" "RETURN 1" >/dev/null
cat <<EOF
export V2G_NEO4J_URI=bolt://127.0.0.1:${port}
export V2G_NEO4J_PASSWORD=${pass}
export V2G_NEO4J_CONTAINER=${name}
EOF
