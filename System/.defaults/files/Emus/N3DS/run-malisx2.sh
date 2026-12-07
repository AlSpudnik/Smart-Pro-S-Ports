#!/bin/sh
# TG5050 wrapper (MaliSX2 GPU driver mode for Azahar): the bundled glibc 2.36 runtime
# applies to the emulator ONLY. The perf supervisor (device python3, glibc 2.33) runs
# this script with a clean LD_LIBRARY_PATH; we add the runtime and exec RetroArch
# through the matching 2.36 loader. Same structure as Emus/GC/bin/run-dolphin.sh.
# Usage: run-malisx2.sh <ra64.trimui> <retroarch args...>
RT=/mnt/SDCARD/Data/Dolphin/gpu-drivers/runtime-glibc236
# glibc 2.36 shm_open needs /dev/shm to exist (firmware does not create it)
mkdir -p /dev/shm 2>/dev/null
chmod 1777 /dev/shm 2>/dev/null
export LD_LIBRARY_PATH="$RT:$LD_LIBRARY_PATH"
exec "$RT/ld-linux-aarch64.so.1" "$@"
