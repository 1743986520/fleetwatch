#!/usr/bin/env bash
# FleetWatch demo: start the mock monitoring API, run the agent unattended
# for 3 poll cycles, demonstrate the kill switch, and print a trace summary.
# Cost: $0. Requirements: Python 3.10+ (standard library only).
set -euo pipefail
cd "$(dirname "$0")"

PORT="${FLEETWATCH_DEMO_PORT:-8765}"
BASE="http://127.0.0.1:${PORT}"
WORKDIR="$(mktemp -d)"
TRACE="${WORKDIR}/trace.jsonl"
OUTBOX="${WORKDIR}/outbox.jsonl"
STOPFILE="${WORKDIR}/STOP"
MOCK_PID=""

cleanup() {
    if [ -n "${MOCK_PID}" ]; then
        kill "${MOCK_PID}" 2>/dev/null || true
    fi
}
trap cleanup EXIT

echo "== FleetWatch demo =="
echo "workdir: ${WORKDIR}"

echo "-- starting mock monitoring API on ${BASE}"
python3 mockserver/mock_server.py --port "${PORT}" >/dev/null 2>&1 &
MOCK_PID=$!

python3 - "${BASE}" <<'PY'
import sys, time, urllib.request

base = sys.argv[1]
for _ in range(50):
    try:
        with urllib.request.urlopen(base + "/api/health", timeout=1) as resp:
            if resp.status == 200:
                sys.exit(0)
    except Exception:
        time.sleep(0.2)
sys.exit("mock server did not become ready")
PY

export FLEETWATCH_API_URL="${BASE}/api/nodes"
export FLEETWATCH_TRACE="${TRACE}"
export FLEETWATCH_OUTBOX="${OUTBOX}"
export FLEETWATCH_STOP_FILE="${STOPFILE}"

echo "-- running the agent unattended for 3 cycles (poll every 1s)"
python3 -m fleetwatch --cycles 3 --poll-seconds 1

echo "-- kill switch: creating ${STOPFILE} and launching the agent again"
touch "${STOPFILE}"
python3 -m fleetwatch --cycles 5 --poll-seconds 1
echo "   (the agent saw the STOP file and exited immediately, before any poll)"

echo "-- restarts recorded by the mock API:"
python3 - "${BASE}" <<'PY'
import json, sys, urllib.request

with urllib.request.urlopen(sys.argv[1] + "/api/restarts", timeout=5) as resp:
    restarts = json.load(resp)["restarts"]
for r in restarts:
    print(f"   restarted service '{r['service']}' on node {r['node']}")
if not restarts:
    print("   (none)")
PY

echo "== Trace summary =="
python3 - "${TRACE}" "${OUTBOX}" <<'PY'
import collections, json, sys

trace = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
outbox = [json.loads(l) for l in open(sys.argv[2], encoding="utf-8")]

kinds = collections.Counter(r["kind"] for r in trace)
decisions = collections.Counter(
    r["action"] for r in trace if r["kind"] == "decide"
)
print(f"trace lines: {len(trace)}  ({', '.join(f'{k}={v}' for k, v in sorted(kinds.items()))})")
print(f"decisions:   {', '.join(f'{k}={v}' for k, v in sorted(decisions.items()))}")
print("escalations (hands off, human paged):")
for o in outbox:
    if o["level"] == "escalate":
        print(f"   - {o['node']}: {o['reason']}")
print("notifications:")
for o in outbox:
    if o["level"] == "notify":
        print(f"   - {o['node']}: {o['reason']}")
PY

echo "full audit trail: ${TRACE}"
echo "human outbox:     ${OUTBOX}"
echo "== demo complete =="
