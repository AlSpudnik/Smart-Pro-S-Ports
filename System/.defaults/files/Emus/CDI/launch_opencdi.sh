#!/bin/sh
# normalize-rom-path: MainUI passes ".../Emus/X/../../Roms/X/./game"; RetroArch then looks for the folder override "..cfg" instead of "X.cfg" (bezels/overlays and per-system settings were silently skipped)
if [ -n "$1" ] && [ -f "$1" ]; then _nd=$(cd "$(dirname "$1")" 2>/dev/null && pwd) && [ -n "$_nd" ] && set -- "$_nd/$(basename "$1")"; fi
EMSET_LAUNCH_CONTEXT="${EMSET_LAUNCH_CONTEXT:-$0}"; export EMSET_LAUNCH_CONTEXT; [ -x /mnt/SDCARD/Apps/EmuSettings/hook.sh ] && /mnt/SDCARD/Apps/EmuSettings/hook.sh "CDI" "OpenCDI" "$EMSET_LAUNCH_CONTEXT" "$@" >/dev/null 2>&1 # emuset-hook
[ -x /mnt/SDCARD/System/tools/rumble-gate.sh ] && /mnt/SDCARD/System/tools/rumble-gate.sh >/dev/null 2>&1 # rumble-gate: makes the dropdown Rumble toggle global
[ ! -r /mnt/SDCARD/System/tools/vulkan-env.sh ] || . /mnt/SDCARD/System/tools/vulkan-env.sh
# Stock Trimui launcher: the menu supplies the selected game's path.
# OpenCDI v0.4.2 (https://github.com/sigsantilio/opencdi) - default CD-i core.
EMU_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
RA_DIR=$(CDPATH= cd -- "$EMU_DIR/../../RetroArch" && pwd) || exit 1
ROM="$*"
exec > /dev/null 2>&1
printf 'CD-i game (OpenCDI): %s\n' "$ROM"
if [ ! -f "$ROM" ]; then
    echo "Game file not found. Put CHD or ISO games in Roms/CDI."
    exit 1
fi
export LD_LIBRARY_PATH=/usr/trimui/lib:/usr/lib:/lib
"$EMU_DIR/cpuswitch.sh"   # bring the big core online first, ...
"$EMU_DIR/cpufreq.sh"     # ...then its min/max frequencies can be pinned
cd "$RA_DIR" || exit 1
HOME="$RA_DIR" "$RA_DIR/ra64.trimui" -c "$RA_DIR/retroarch.cfg" -L "$RA_DIR/.retroarch/cores/opencdi_libretro.so" "$ROM"
result=$?
printf 'RetroArch exit status: %s\n' "$result"
exit "$result"
