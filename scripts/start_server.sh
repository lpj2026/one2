#!/bin/bash
# Run on ECS: /opt/replenishment/scripts/start_server.sh
set -e
cd /opt/replenishment
export UVICORN_RELOAD=0
pkill -f 'python3 app.py' 2>/dev/null || true
sleep 2
nohup python3 app.py >> app.log 2>&1 </dev/null &
disown
sleep 8
if ! pgrep -f 'python3 app.py' >/dev/null; then
  echo "start failed"
  tail -30 app.log
  exit 1
fi
pgrep -af 'python3 app.py' | head -1
code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/ || echo 000)
echo "http:${code}"
test "$code" = "200"
