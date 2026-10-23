#!/bin/bash
# lb-janitor-cron.sh — daily LobsterBlog comment janitor (07:30 CT, --no-agent)
# Requires env: WP_API_BASE/USER/APP_PASSWORD, OLLAMA_API_KEY; optional MM_JANITOR_WEBHOOK.
# Runs lb-comment-janitor.py --enforce. Silent when queue empty or when the
# run ends fully handled (no review items, no failures): wipes the cron output
# wrapper per house convention. Output (delivered to MM) only when the run
# needs human eyes or fails outright.
WS="${JANITOR_DIR:-$HOME/calibrated-janitor}"
JOB_OUT="${JANITOR_JOB_OUT:-/tmp/calibrated-janitor-cron-output}"
mkdir -p "$JOB_OUT"

out=$(python3 "$WS/lb-comment-janitor.py" --enforce 2>&1)
rc=$?

if [ $rc -eq 0 ]; then
    if echo "$out" | grep -q "hold queue empty"; then
        rm -f "$JOB_OUT"/*.md 2>/dev/null
        exit 0
    fi
    if echo "$out" | grep -qE "REVIEW id=|FAIL:"; then
        echo "**LobsterBlog janitor — needs your eyes:**"
        echo ""
        echo "$out"
        exit 0
    fi
    # enforce completed, nothing to review — silent
    rm -f "$JOB_OUT"/*.md 2>/dev/null
    exit 0
else
    echo "**LobsterBlog janitor FAILED (exit $rc) — no purge performed:**"
    echo ""
    echo "$out"
    exit 1
fi