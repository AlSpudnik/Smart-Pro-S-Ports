#!/usr/bin/python3
# rumble-gate.py - makes the MainUI quick-settings "Rumble" toggle GLOBAL.
#
# The home-button dropdown writes `rumblelevel` to /mnt/UDISK/system.json,
# but on its own only keymon (menu feedback) honors it. This gate applies
# it to game rumble with ONE mechanism: an EV_FF/FF_GAIN write (0 or full)
# on the gamepad's own input device ("TRIMUI Player1" - the device games
# send rumble effects to; the patched kernel forwards it to the motor).
# Nothing in any emulator's config is ever touched: every emulator's own
# rumble setting (global or per-game) stays exactly as the user set it.
#
# Runs at boot (System/starts -> boot-lazy.py) and at every game launch
# (first line of each Emus/<sys>/launch.sh, via rumble-gate.sh). There is
# no background process; a toggle is applied at the next launch/boot.
#
# Known limitation (accepted): the gain is only (re)applied when this
# runs. A game launched while OFF keeps the motor muted until the next
# launch, so switching Rumble ON mid-game does not take effect.
#
# History (2026-11-14): the first version muted by unbinding the
# pwm-vibrator device AND by rewriting enable_device_vibration /
# input_rumble_gain / PCSX / Flycast keys to "off". Those config edits
# were the real cause of "OFF at launch can't be turned on": each core
# reads its own rumble setting once at startup, and a core that read
# "disabled" never attempts a rumble call again. Removed along with the
# journal, the unbind, and the live watcher daemon.
#
# /tmp/rumble-gate.state lets rumble-gate.sh skip python when the level
# is unchanged. Always exits 0: the gate must never block a launch.
import json
import os
import re
import struct
from pathlib import Path

SYSJSON = Path('/mnt/UDISK/system.json')
STATE = Path('/tmp/rumble-gate.state')
DRIVER_DIR = '/sys/bus/platform/drivers/pwm-vibrator'
DEV = 'soc@3000000:pwm_vibrator'
GAMEPAD_NAME = 'TRIMUI Player1'
PROC_DEVICES = Path('/proc/bus/input/devices')
EV_FF = 0x15
FF_GAIN = 0x60
GAIN_ON = 0xFFFF   # full pass-through; each emulator's own rumble-gain
                    # setting (if any) still scales intensity on top


def rumble_level():
    try:
        v = json.loads(SYSJSON.read_text()).get('rumblelevel')
        return int(v or 0)
    except Exception:
        return 4


def vibrator_bound():
    return os.path.exists(os.path.join(DRIVER_DIR, DEV))


def vibrator_bind():
    """Self-heal: the vibrator driver should always be bound."""
    if vibrator_bound():
        return True
    try:
        with open(os.path.join(DRIVER_DIR, 'bind'), 'w') as f:
            f.write(DEV + '\n')
        return vibrator_bound()
    except OSError:
        return False


def find_gamepad_event():
    """Resolve the gamepad's /dev/input/eventN by name (the number is
    not guaranteed across boots)."""
    try:
        text = PROC_DEVICES.read_text()
    except Exception:
        return None
    for block in text.split('\n\n'):
        if 'Name="%s"' % GAMEPAD_NAME in block:
            m = re.search(r'Handlers=.*event(\d+)', block)
            if m:
                return '/dev/input/event' + m.group(1)
    return None


def set_gain(value):
    dev = find_gamepad_event()
    if not dev:
        return False
    try:
        # struct input_event (64-bit): 2x long + 2x u16 + s32
        event = struct.pack('qqHHi', 0, 0, EV_FF, FF_GAIN, int(value))
        fd = os.open(dev, os.O_WRONLY)
        try:
            os.write(fd, event)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def main():
    level = rumble_level()
    vibrator_bind()
    ok = set_gain(0 if level == 0 else GAIN_ON)
    try:
        if ok:
            STATE.write_text(str(level))
        else:
            STATE.unlink()
    except OSError:
        pass


if __name__ == '__main__':
    try:
        main()
    except Exception:
        pass  # the gate must never break a launch
