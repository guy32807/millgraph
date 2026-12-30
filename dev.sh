#!/bin/bash
# For development: the data stores run in Docker, and our own code runs from this folder. Ctrl+C stops our code.
# It starts every part that exists, so it also works while you're still building Millgraph.
set -e
cd "$(dirname "$0")"

for port in 9300 9301 9302 4301; do
  if lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null; then
    echo "Port $port is in use. If the containers are running, stop them first: docker compose down"
    exit 1
  fi
done

docker compose up -d --wait postgres graph
(cd services && uv sync -q && for step in db build actions; do .venv/bin/python -m "millgraph.$step"; done)

pids=""
trap 'kill $pids 2>/dev/null; wait' EXIT
trap 'exit 0' INT TERM

start() { # NAME
  [ -f "services/millgraph/$1.py" ] || return 0
  (cd services && exec .venv/bin/python -m "millgraph.$1") &
  pids="$pids $!"
}

start tools_server
start partner
start worker
if [ -f services/millgraph/api.py ]; then
  (cd services && exec .venv/bin/uvicorn millgraph.api:app --port 9300 --no-access-log --reload --reload-dir millgraph) &
  pids="$pids $!"
fi
if [ -f web/index.html ]; then
  [ -d web/node_modules ] || (cd web && npm install --no-audit --no-fund)
  (cd web && exec node_modules/.bin/vite) &
  pids="$pids $!"
  echo "Open http://localhost:4301 in a few seconds."
fi
echo "Running. Press Ctrl+C to stop. Only the API and the page reload: after changing an agent, start this again."
wait
