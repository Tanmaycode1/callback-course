#!/bin/bash
# Goal 3 addendum: appended to the Goal 3 log.
cd "$(dirname "$0")" || exit 1
export LOG="$PWD/run-logs/goal3-approval.md" HERE="$PWD"
. ../restart/lib.sh
SRV="--server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token"; export SRV
killtree() { for p in $(pgrep -P "$1") "$1"; do kill -9 "$p"; done; }
start_srv() { ( cd g3/case-server || exit 1; omega serve --host 127.0.0.1 --port 18952 --token-file .omega/serve/token --create-token-file --no-studio >> ../case-server.log 2>&1 & echo $! > ../case-server.pid )
  for i in $(seq 1 30); do curl -s http://127.0.0.1:18952/health | grep -q '"status":"ok"' && break; sleep 1; done
  echo "case-server pid $(cat g3/case-server.pid) health: $(curl -s http://127.0.0.1:18952/health) at $(date -u +%H:%M:%SZ)"; }
note '## Addendum (run afterwards by `goal3b-run.sh`)'
note '### A8. The three `omega runs get <short id>` calls above failed with HTTP 404: the server wants the full run id. Same store, server started again, full ids'
r 'start_srv'
r 'omega runs list $SRV'
r 'for id in $(omega runs list $SRV --json | python3 -c "import sys,json; d=json.load(sys.stdin); [print(r[\"id\"]) for r in (d.get(\"runs\",d) if isinstance(d,dict) else d)]"); do omega runs get $id $SRV | cut -c1-420; echo; done'
r 'killtree $(cat g3/case-server.pid); sleep 1; kill -0 $(cat g3/case-server.pid) 2>/dev/null || echo "case-server is dead"; lsof -nP -iTCP:18952 -sTCP:LISTEN; echo "[no listener on 18952 if nothing is shown above]"'
note '### B6. B5 again on a fresh waiting run, passing `--spec` to `omega workflow approve`'
r 'omega workflow run case-offer-gate.byref.workflow.json --spec decision-recorder.agent.json --input-json "$(cat inputs/offer-event.json)" --run-store g3/wf-byref2.sqlite 2>&1 | grep -E "^Run:|^Status" '
r 'omega workflow approve $(omega workflow approvals --run-store g3/wf-byref2.sqlite | awk "/^- /{print \$2; exit}") --approval offer-decision --spec decision-recorder.agent.json --run-store g3/wf-byref2.sqlite 2>&1 | grep -v -E "Warning|trace-warnings" | head -8 | cut -c1-300'
r 'omega workflow list --run-store g3/wf-byref2.sqlite; omega workflow approvals --run-store g3/wf-byref2.sqlite'
