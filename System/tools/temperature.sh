#!/bin/sh
# Hottest CPU-zone temperature for the OSD temperature widget.
# cpul = little cluster, cpub = big cluster; shows the hotter of the two.
SYS=${TG5050_SYSFS_ROOT:-/sys}
hot=
for z in "$SYS"/class/thermal/thermal_zone*; do
    [ -r "$z/type" ] && [ -r "$z/temp" ] || continue
    kind=$(cat "$z/type")
    case "$kind" in cpul_thermal_zone|cpub_thermal_zone) ;; *) continue ;; esac
    t=$(cat "$z/temp")
    case "$t" in ''|*[!0-9]*) continue ;; esac
    t=$((t / 1000))
    if [ -z "$hot" ] || [ "$t" -gt "$hot" ]; then hot=$t; fi
done
[ -n "$hot" ] || exit 1
echo "${hot} C"
