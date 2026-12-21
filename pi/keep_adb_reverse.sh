#!/bin/bash
# Håller "adb reverse" vid liv. När telefonen dras ur och sätts i igen
# försvinner kopplingen – det här skriptet lägger tillbaka den automatiskt.
#
# Kör:  ./keep_adb_reverse.sh      (eller som tjänst vid uppstart)

while true; do
    if adb get-state >/dev/null 2>&1; then
        if ! adb reverse --list 2>/dev/null | grep -q "tcp:8000"; then
            adb reverse tcp:8000 tcp:8000 && echo "$(date +%T) adb reverse aktiv"
        fi
    fi
    sleep 2
done
