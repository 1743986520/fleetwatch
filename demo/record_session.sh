#!/usr/bin/env bash
# The terminal session filmed for the demo video: one full unattended
# FleetWatch run (via demo.sh), followed by a compact view of the audit
# trail that the run left behind. Everything shown is real output.
set -euo pipefail
cd "$(dirname "$0")/.."

echo '$ ./demo.sh'
OUT="$(./demo.sh)"
printf '%s\n' "${OUT}"
WD="$(printf '%s\n' "${OUT}" | sed -n 's/^workdir: //p')"

echo
echo '$ # the audit trail this run left behind (decisions + actions):'
python3 - "${WD}/trace.jsonl" <<'PY'
import json, sys

for line in open(sys.argv[1], encoding="utf-8"):
    r = json.loads(line)
    if r["kind"] == "decide":
        print(f"  decide  {r['node']:<15} {r['action'].upper():<9} {r['reason']}")
    elif r["kind"] == "act" and r.get("action") == "restart":
        print(f"  act     {r['node']:<15} RESTARTED {r.get('service', '')}  ok={r.get('ok')}")
    elif r["kind"] == "stop":
        print(f"  stop    {r.get('reason', '')}")
PY

echo
echo '$ # every decision above was made unattended — no human at the keyboard.'
