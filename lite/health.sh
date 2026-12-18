#!/bin/bash
# Only restart an already-active service. Respect manual stops and startup grace.
check_progress() {
    local unit="$1" marker="$2" deadline="$3" since now modified
    systemctl is-active --quiet "$unit" || return 0
    since=$(systemctl show "$unit" -p ActiveEnterTimestampMonotonic)
    since=${since#*=}
    read -r now _ < /proc/uptime
    (( ${now%.*} - since / 1000000 > deadline )) || return 0
    modified=$(stat -c %Y "$marker" 2>/dev/null || echo 0)
    if (( $(date +%s) - modified > deadline )); then
        echo "$unit heartbeat stale, restarting"
        systemctl try-restart "$unit"
    fi
}
check_progress liveasr.service /var/lib/liveasr/status.json 360
check_progress liveasr-asr.service /var/lib/liveasr/asr.heartbeat 180
