#!/usr/bin/env bash
# Runs the same three services as docker-compose.yml (db, platform, simulator) with podman, for machines that have podman but not
# docker compose. Same image, same environment, same volumes, same simulator command. Builds the image, replays the whole data package
# at once, waits for the platform to import all 287 files, checks the API, then tears everything down.
#   scripts/compose_check_podman.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PKG="$(cd ../data_package && pwd)"
POD=blcheck; IMG=brightleaf-check; PORT=${CHECK_PORT:-8190}
cleanup() { podman pod rm -f $POD >/dev/null 2>&1 || true; podman volume rm -f ${POD}_hub ${POD}_uploads >/dev/null 2>&1 || true; }
fail() { echo "--- FAILED: container logs"; for c in platform sim db; do echo "== $c"; podman logs --tail 25 ${POD}_$c 2>&1 || true; done; }
trap 'rc=$?; [ $rc -ne 0 ] && fail; cleanup' EXIT; cleanup
python3 - <<'PY'      # the compose file must define exactly these services
import yaml; c = yaml.safe_load(open("docker-compose.yml")); assert set(c["services"]) == {"db", "platform", "simulator"}, c["services"].keys(); print("docker-compose.yml: services", sorted(c["services"]))
PY
podman build -q -t $IMG . >/dev/null && echo "image built"
podman volume create ${POD}_hub >/dev/null; podman volume create ${POD}_uploads >/dev/null
podman pod create --name $POD -p $PORT:8100 >/dev/null
podman run -d --pod $POD --name ${POD}_db -e POSTGRES_USER=brightleaf -e POSTGRES_PASSWORD=brightleaf -e POSTGRES_DB=brightleaf docker.io/library/postgres:16 >/dev/null
for i in $(seq 40); do podman exec ${POD}_db pg_isready -U brightleaf >/dev/null 2>&1 && break; sleep 1; done
ENVS=(-e DATABASE_URL=postgresql://brightleaf:brightleaf@127.0.0.1:5432/brightleaf -e HUB_OUTBOX=/hub/outbox -e HUB_INBOX=/hub/inbox -e MASTER_DIR=/data/master
      -e BUSINESS_ACCOUNTS_CSV=/data/business_accounts.csv -e INVOICES_DIR=/data/invoices -e UPLOAD_DIR=/uploads -e POLL_SECONDS=1)
podman run -d --pod $POD --name ${POD}_platform "${ENVS[@]}" -v ${POD}_hub:/hub -v ${POD}_uploads:/uploads -v "$PKG":/data:ro $IMG >/dev/null
podman run -d --pod $POD --name ${POD}_sim -v ${POD}_hub:/hub -v "$PKG":/data:ro $IMG python simulator/hub_sim.py run --source /data/outbox \
  --outbox /hub/outbox --inbox /hub/inbox --state /hub/sim_state.json --log /hub/simulator.log --day-seconds 0 >/dev/null
echo "waiting for the platform to import the replayed files..."
for i in $(seq 90); do
  n=$(curl -s -m 3 "127.0.0.1:$PORT/api/imports?limit=1000" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null || echo 0)
  [ "$n" -ge 287 ] && break; sleep 2
done
echo "files imported: $n"; [ "$n" -ge 287 ]
count() { curl -s "127.0.0.1:$PORT/api/transactions?limit=1" | python3 -c "import sys,json; print(json.load(sys.stdin)['total'])"; }
tx=$(count || { echo "transactions endpoint said:"; curl -s "127.0.0.1:$PORT/api/transactions?limit=1" | head -c 600; echo; exit 1; })
echo "transactions: $tx"; [ "$tx" -ge 5000 ]
[ "$(curl -sf 127.0.0.1:$PORT/ | grep -c '<div id="root">')" = 1 ] && echo "web app served"
curl -sf -X POST 127.0.0.1:$PORT/api/ask -H 'content-type: application/json' -d '{"question":"Which staff member had the most voids in October?"}' | python3 -c "import sys,json; r=json.load(sys.stdin); assert r['answered']; print('ask:', r['answer'])"
echo "stop and restart the platform: catch-up"
podman stop ${POD}_platform >/dev/null && podman start ${POD}_platform >/dev/null
for i in $(seq 30); do curl -sf 127.0.0.1:$PORT/api/health >/dev/null && break; sleep 1; done
tx2=$(count)
[ "$tx2" = "$tx" ] && echo "after restart: $tx2 transactions, no duplicates"
echo PASS
