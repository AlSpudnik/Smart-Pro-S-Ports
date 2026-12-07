#!/bin/sh
# Unlock the fan's user range so thermald's automatic control can reach the
# fan's true 100%. Stock firmware locks the range, so the fan stalls around
# 85% even when the device runs hot.
#
# One-shot only: called at every boot (System/starts/hardware-fixes.sh) and on
# fan-level changes (fan widget). Thermald keeps full automatic control within
# the unlocked range and never re-locks it.
SYS=${TG5050_SYSFS_ROOT:-/sys}

release_cap() {
    for cooling in "$SYS"/class/thermal/cooling_device*; do
        [ -r "$cooling/type" ] && [ -r "$cooling/max_state" ] || continue
        IFS= read -r kind < "$cooling/type"
        [ "$kind" = pwm-fan ] || continue
        IFS= read -r max < "$cooling/max_state"
        case "$max" in ''|*[!0-9]*) return 1 ;; esac
        [ "$max" -gt 0 ] && [ "$max" -le 255 ] || return 1
        for cap in "$SYS"/devices/platform/soc@*/soc@*:pwm_fan/hwmon/hwmon*/user_max_state; do
            [ -r "$cap" ] && [ -w "$cap" ] || continue
            IFS= read -r current < "$cap"
            # A negative limit already means unrestricted on some firmware.
            case "$current" in -*) continue ;; esac
            [ "$current" = "$max" ] || printf '%s\n' "$max" > "$cap" || return 1
        done
        return 0
    done
    return 1
}

[ "${1:---once}" = --once ] && release_cap
exit 0
