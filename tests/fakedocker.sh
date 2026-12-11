#!/bin/bash
echo "$@" >> "$FAKE_LOG"
if [ -n "$FAKE_FAIL" ] && [[ "$*" == *"$FAKE_FAIL"* ]]; then echo "boom" >&2; exit 1; fi
if [ "$1" = "ps" ]; then printf 'minecraft\tUp 5 minutes\nplayit\tUp 5 minutes\nminecraft-backup\tUp 5 minutes\n'; fi
exit 0
