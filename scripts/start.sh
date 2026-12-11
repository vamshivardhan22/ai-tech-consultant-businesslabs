#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ ! -f "$ROOT/.env" ]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "Created .env from .env.example (set ANTHROPIC_API_KEY in .env for live Claude calls)."
fi

set -a
source "$ROOT/.env"
set +a

cleanup() {
  kill "${P1:-}" "${P2:-}" "${P3:-}" "${P4:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

(cd "$ROOT/task1-knowledge-brain" && python -m uvicorn app.main:app --host 0.0.0.0 --port 8001) & P1=$!
(cd "$ROOT/task2-inbox-agent" && npm run dev) & P2=$!
(cd "$ROOT/task3-meeting-to-scope" && python -m uvicorn app.main:app --host 0.0.0.0 --port 8003) & P3=$!
(cd "$ROOT/web-console" && npm run dev) & P4=$!

echo "All services running:"
echo "  Web Console: http://localhost:3000"
echo "  Task 1 API:  http://localhost:8001/docs"
echo "  Task 2 API:  http://localhost:8002/health"
echo "  Task 3 API:  http://localhost:8003/docs"
wait
