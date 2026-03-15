#!/usr/bin/env bash
# Orchestrator daily cron entry point.
# Example crontab: 0 6 * * * /path/to/run-daily.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VAULT_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
LOG_DIR="$VAULT_ROOT/research/sources/_proc/logs"
LOG_FILE="$LOG_DIR/$(date +%Y-%m-%d).log"

# Healthchecks.io UUID (set in environment or replace placeholder)
HC_UUID="${HC_UUID:-YOUR_UUID_HERE}"

# PATH setup — include common tool locations
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"

# Ensure log directory exists
mkdir -p "$LOG_DIR"

# Dead man's switch: ping at START to distinguish "didn't run" from "crashed"
curl -fsS --retry 3 "https://hc-ping.com/$HC_UUID/start" > /dev/null 2>&1 || true

# Run orchestrator
exit_code=0
python3 "$SCRIPT_DIR/orchestrator.py" --time-budget 90 --max-age 30 >> "$LOG_FILE" 2>&1 || exit_code=$?

# Log rotation: delete logs older than 14 days
find "$LOG_DIR" -name "*.log" -mtime +14 -delete 2>/dev/null || true

# Dead man's switch: ping at END with exit code
curl -fsS --retry 3 "https://hc-ping.com/$HC_UUID/$exit_code" > /dev/null 2>&1 || true

exit $exit_code
