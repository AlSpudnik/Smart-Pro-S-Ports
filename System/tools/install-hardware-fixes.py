"""Idempotent vendor-file patches, re-applied at every boot.

1. Fan widget: patch the existing stepper without changing the saved
   fan mode (same as previous versions).
2. Heavy-tier cpufreq.sh: the vendor heavy profile pins the little
   cluster at its 1416 MHz ceiling (ondemand with min=max). The
   emulator work sits on the big cluster, so the little pin is pure
   waste. Re-write little min_freq to 408000 (dynamic floor), keep
   everything else the vendor shipped.
"""
from pathlib import Path
import os
import tempfile

EMU_DIRS = ['DC', 'N64', 'PPSSPP', 'SS', 'NDS',
            'MAME', 'NAOMI', 'THREEDO', 'N3DS']


def atomic(path, data, mode):
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def patch_fan_widget(widget=Path('/usr/trimui/osd/widgets/stepper_fan_level/set.sh'),
                     backup=Path('/mnt/UDISK/.tg5050-setup/backups/fan-widget-original.sh')):
    if not widget.is_file():
        return False
    old = widget.read_bytes()
    text = old.decode()
    # Preserve all existing levels; only the maximum step reaches the full driver range.
    text = text.replace('COOLING_LEVELS=(0 20 22 24 26 28 30)', 'COOLING_LEVELS=(0 20 22 24 26 28 31)')
    marker = 'function set_fan_level() {'
    fix = '/bin/sh /mnt/SDCARD/System/tools/fan-cap.sh --once >/dev/null 2>&1'
    if marker in text and fix not in text:
        text = text.replace(marker, marker + '\n    ' + fix, 1)
    new = text.encode()
    if new == old:
        return False
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        atomic(backup, old, 0o600)
    atomic(widget, new, widget.stat().st_mode & 0o777)
    return True


def patch_heavy_cpufreq(emu_root=Path('/mnt/SDCARD/Emus')):
    """For every heavy-tier EMU: little min 1416000 -> 408000.

    Only rewrites the little-cluster block when it finds the vendor's
    pinned pattern (governor ondemand + min 1416000 + max 1416000);
    anything else is left untouched. Returns list of changed dirs.
    """
    changed = []
    for emu in EMU_DIRS:
        script = emu_root / emu / 'cpufreq.sh'
        if not script.is_file():
            continue
        text = script.read_text()
        new = text.replace(
            'echo ondemand > /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor\n'
            'echo 1416000 > /sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq\n'
            'echo 1416000 > /sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq',
            'echo ondemand > /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor\n'
            'echo 408000 > /sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq\n'
            'echo 1416000 > /sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq')
        if new != text:
            script.write_text(new)
            changed.append(emu)
    return changed


if __name__ == '__main__':
    patch_fan_widget()
    patch_heavy_cpufreq()
