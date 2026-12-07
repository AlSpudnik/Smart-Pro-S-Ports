#!/bin/sh
# Source from 64-bit emulator launchers. The TG5050 has a fixed internal panel.
# Cache connector modes for the process lifetime to avoid the stock 1.0.2 probe leak.
TG5050_DRM_FIX=/mnt/SDCARD/System/lib/libdrm_noprobe.so
if [ -r "$TG5050_DRM_FIX" ]; then
    case "${LD_PRELOAD-}" in
        *"$TG5050_DRM_FIX"*) ;;
        *) export LD_PRELOAD="$TG5050_DRM_FIX${LD_PRELOAD:+:$LD_PRELOAD}" ;;
    esac
    export DRM_NOPROBE_INTERVAL=0
    export DRM_NOPROBE_DEBUG=0
fi
unset TG5050_DRM_FIX
