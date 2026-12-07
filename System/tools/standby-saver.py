#!/usr/bin/python3
"""standby-saver.py - deep standby power saving for the TrimUI Smart Pro (TG5050).

Stock "standby" (screen off) only kills the backlight: MainUI keeps rendering
the menu at ~60 fps - GPU/G2D/DSI pipeline active, DRAM controller pinned at
1200 MHz, PMIC polled ~190x/s, OSD widgets spawning shell chains every second,
LED engine refreshing at ~42 Hz. Measured with the screen off: ~15% system
busy across 3 CPUs, ~2000 timer IRQs/s.

When the backlight goes dark this daemon applies a deep-standby profile:

  * SIGSTOP MainUI + trimui_osdd + musicserver -> render loop, GPU traffic,
    widget process chains and the idle audio-daemon spin stop;
  * LED animation engine disabled (~42 Hz controller refresh -> 0);
  * DRAM controller governor -> simple_ondemand (idles at 150 MHz instead of
    the stock fixed 1200 MHz; scales back up automatically on demand);
  * CPU1 + CPU4 offlined (CPU0 stays) -> fewer ticks, deeper cluster idle.

The POWER key (select() sees it on /dev/input), the screen turning
on, audio starting, MainUI disappearing or battery hitting the low
threshold restores everything within milliseconds. v1.3 (2026-11-13):
only the power key wakes the frozen box - face buttons, D-pad, sticks
and jack events do NOT turn the screen back on in MainUI, so waking on
them just churned: freeze -> thaw -> 3 s -> freeze, every key press,
with CPU offline/online and DRAM governor flips in the loop (observed
22 cycles in 68 s while the user searched for the wake key; the same
churn spanned the whole previous session and ended in a reset). The
power press is detected by parsing the evdev records, so stick jitter
(EV_ABS) and jack plugs stay ignored too.

v1.4 (2026-11-25): thermald is SIGSTOPped while in standby (stock
thermald burns ~8% of CPU0 and one syslog line per second with the
screen off); a 55C guard resumes it if the SoC heats up (charging),
with a 10C hysteresis re-arm; standby-watchdog.sh also resumes it.

While frozen the daemon itself stays cheap: 4 s select timeout and the
/proc scans run only every ~12 s.

Safety:
  * heartbeat /tmp/standby-saver.hb - standby-watchdog.sh restores stock
    state (CPUs, DRAM governor, LED engine, frozen processes) if this
    daemon stalls or dies;
  * everything is reverted on exit (SIGTERM) and when disabled;
  * kill switch: /mnt/SDCARD/System/etc/standby-saver.json {"enabled": false}
Log: disabled (2026-11-27).
"""
import json
import os
import select
import signal
import struct
import sys
import time

BRIGHTNESS = "/sys/class/backlight/backlight0/brightness"
DMC_GOV = "/sys/class/devfreq/3120000.dmcfreq/governor"
CPU_ONLINE = "/sys/devices/system/cpu/cpu%d/online"
LED_ENABLE = "/sys/class/led_anim/enable"
AUDIO_STATE = "/proc/asound/card0/pcm0p/sub0/state"
BATT = "/sys/class/power_supply/axp2202-battery/"
CONFIG = "/mnt/SDCARD/System/etc/standby-saver.json"
HB = "/tmp/standby-saver.hb"
LOG = "/dev/null"
BATT_LOG = "/dev/null"
EVENTS = ["/dev/input/event%d" % i for i in range(5)]
FREEZE_COMMS = ("MainUI", "trimui_osdd", "musicserver")
# v1.4 (2026-11-25, audit D4): thermald is frozen separately while in
# standby - stock thermald polls at ~8% of CPU0 and writes one syslog
# line per second with the screen off. A temperature guard resumes it if
# any SoC zone heats up; the standby watchdog resumes it as safety net.
THERMALD = "thermald"
THERMAL_GUARD_C = 55.0
THERMAL_ZONES = ("/sys/class/thermal/thermal_zone0/temp",
                 "/sys/class/thermal/thermal_zone1/temp",
                 "/sys/class/thermal/thermal_zone2/temp")
OFFLINE_CPUS = (1, 4)
CONFIRM_S = 3.0          # backlight must read 0 this long before we act
ARM_UPTIME_S = 180.0     # late start (not boot): consider ourselves armed
BATT_LOG_EVERY = 600.0
SLOW_CHECK_EVERY = 3     # in standby: heavy checks every N loops (~12 s)
EV_KEY = 0x01
KEY_POWER = 116          # the only key that wakes MainUI's screen
_EV_EVENT = struct.Struct("llHHi")  # struct input_event, aarch64
_EV_LEN = _EV_EVENT.size            # 24 bytes


def _is_power_press(data):
    """True if the raw evdev buffer holds an EV_KEY KEY_POWER press."""
    for off in range(0, len(data) - _EV_LEN + 1, _EV_LEN):
        _sec, _usec, typ, code, val = _EV_EVENT.unpack_from(data, off)
        if typ == EV_KEY and code == KEY_POWER and val >= 1:
            return True
    return False


def w(path, val):
    try:
        with open(path, "w") as f:
            f.write(str(val))
        return True
    except OSError:
        return False


def r(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def battery_log(state):
    try:
        cap = r(BATT + "capacity", "?")
        cc = r(BATT + "charge_counter", "?")
        tte = r(BATT + "time_to_empty_now", "?")
        volt = r(BATT + "voltage_now", "?")
        status = r(BATT + "status", "?")
        line = "%s,%s,%s%%,%s,%s,%s,%s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), state, cap, cc, tte, volt, status)
        os.makedirs(os.path.dirname(BATT_LOG), exist_ok=True)
        with open(BATT_LOG, "a") as f:
            f.write(line)
    except OSError:
        pass


class Saver(object):
    def __init__(self):
        self.state = "AWAKE"
        self.armed = False
        self.stopped = {}          # pid -> True (frozen)
        self.dark_since = 0.0
        self.cfg = {}
        self.fds = []
        self.led_saved = None
        self.thermald_hot = False
        self.load_cfg()
        for p in EVENTS:
            try:
                self.fds.append(os.open(p, os.O_RDONLY | os.O_NONBLOCK))
            except OSError:
                pass
        # Started long after boot (not a boot start)? Treat as armed: the
        # screen has certainly been on already in this session.
        try:
            with open("/proc/uptime") as f:
                if float(f.read().split()[0]) > ARM_UPTIME_S:
                    self.armed = True
        except (OSError, ValueError, IndexError):
            pass

    def load_cfg(self):
        cfg = {"enabled": True, "freeze": True, "dmc_ondemand": True,
               "offline_cpus": True, "led_off": True, "low_battery_pct": 5,
               "freeze_thermald": True}
        try:
            with open(CONFIG) as f:
                user = json.load(f)
            if isinstance(user, dict):
                for k in cfg:
                    if k in user:
                        cfg[k] = user[k]
        except (OSError, ValueError):
            pass
        self.cfg = cfg

    @staticmethod
    def scan_comms():
        """One /proc pass: {comm: [pids]} for the comms we freeze."""
        out = {}
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/comm" % pid) as f:
                    comm = f.read().strip()
                    if comm in FREEZE_COMMS:
                        out.setdefault(comm, []).append(int(pid))
            except OSError:
                continue
        return out

    def audio_active(self):
        return r(AUDIO_STATE, "") == "RUNNING"

    @staticmethod
    def thermald_pids():
        try:
            out = []
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    with open("/proc/%s/comm" % pid) as f:
                        if f.read().strip() == THERMALD:
                            out.append(int(pid))
                except OSError:
                    continue
            return out
        except OSError:
            return []

    @staticmethod
    def max_temp():
        t = 0.0
        for z in THERMAL_ZONES:
            v = r(z)
            if v:
                try:
                    t = max(t, int(v) / 1000.0)
                except ValueError:
                    pass
        return t

    def enter_standby(self, comms):
        log("standby: freezing %s, led off, dmc->ondemand, offlining cpu1,cpu4"
            % "/".join(sorted(k for k in comms if k in FREEZE_COMMS)))
        if self.cfg["freeze"]:
            for comm in FREEZE_COMMS:
                for pid in comms.get(comm, []):
                    try:
                        os.kill(pid, signal.SIGSTOP)
                        self.stopped[pid] = True
                    except OSError:
                        pass
        if self.cfg["led_off"]:
            cur = r(LED_ENABLE)
            if cur == "1":
                self.led_saved = cur
                w(LED_ENABLE, 0)
        if self.cfg["dmc_ondemand"]:
            w(DMC_GOV, "simple_ondemand")
        if self.cfg["offline_cpus"]:
            for c in OFFLINE_CPUS:
                w(CPU_ONLINE % c, 0)
        self.thermald_hot = False
        if self.cfg.get("freeze_thermald", True):
            for pid in self.thermald_pids():
                try:
                    os.kill(pid, signal.SIGSTOP)
                    self.stopped[pid] = True
                    log("standby: thermald frozen (pid %d), guard at %dC"
                        % (pid, THERMAL_GUARD_C))
                except OSError:
                    pass
        self.state = "STANDBY"

    def exit_standby(self, why):
        log("wake (%s): cpus online, dmc->performance, led on, resuming %d process(es)"
            % (why, len(self.stopped)))
        for c in OFFLINE_CPUS:
            w(CPU_ONLINE % c, 1)
        w(DMC_GOV, "performance")
        if self.led_saved is not None:
            w(LED_ENABLE, self.led_saved)
            self.led_saved = None
        for pid in list(self.stopped):
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass
        self.stopped.clear()
        self.state = "AWAKE"
        self.dark_since = 0.0

    def run(self):
        hb_at = 0.0
        cfg_at = 0.0
        batt_at = 0.0
        loops_in_standby = 0
        comms = {}
        mainui = None
        log("standby-saver v1.4 started (fds=%d, cfg=%s)" % (len(self.fds), self.cfg))
        while True:
            try:
                timeout = 4.0 if self.state == "STANDBY" else 1.0
                rdy, _, _ = select.select(self.fds, [], [], timeout)
                power_press = False
                for fd in rdy:
                    try:
                        data = os.read(fd, 65536)
                    except OSError:
                        data = b""
                    if data and not power_press:
                        power_press = _is_power_press(data)
                now = time.time()
                if now - hb_at >= 1.0:
                    try:
                        with open(HB, "w") as f:
                            f.write("%.3f\n" % now)
                    except OSError:
                        pass
                    hb_at = now
                if now - cfg_at >= 10.0:
                    self.load_cfg()
                    cfg_at = now
                if not self.cfg["enabled"] and self.state == "STANDBY":
                    self.exit_standby("disabled-in-config")
                bright = r(BRIGHTNESS, "1")
                if bright != "0":
                    self.armed = True

                if self.state == "AWAKE":
                    if bright == "0" and self.armed:
                        if not self.dark_since:
                            self.dark_since = now
                        elif now - self.dark_since >= CONFIRM_S:
                            comms = self.scan_comms()
                            if comms.get("MainUI") and not self.audio_active():
                                self.enter_standby(comms)
                            else:
                                # game/app running or music playing with the
                                # screen off: keep stock behaviour, retry later
                                self.dark_since = now - CONFIRM_S + 5.0
                    else:
                        self.dark_since = 0.0
                else:  # STANDBY
                    loops_in_standby += 1
                    slow = loops_in_standby % SLOW_CHECK_EVERY == 1
                    wake = None
                    if power_press:
                        wake = "power-key"
                    elif bright != "0":
                        wake = "screen-on"
                    elif slow:
                        comms = self.scan_comms()
                        mainui = comms.get("MainUI")
                        if not mainui:
                            wake = "mainui-gone"
                        elif self.audio_active():
                            wake = "audio"
                        else:
                            cap = r(BATT + "capacity", "100")
                            try:
                                if int(cap) <= int(self.cfg["low_battery_pct"]):
                                    wake = "low-battery"
                            except ValueError:
                                pass
                    if wake:
                        self.exit_standby(wake)
                        loops_in_standby = 0
                    else:
                        if rdy:
                            # Non-power input while frozen (stick jitter, the
                            # phantom burst some drivers emit around CPU
                            # offline/online): stay frozen, but pace the loop
                            # so an event flood cannot spin CPU0.
                            time.sleep(0.2)
                        # maintain the standby profile (cheap every loop)
                        if self.cfg["offline_cpus"]:
                            for c in OFFLINE_CPUS:
                                if r(CPU_ONLINE % c, "1") == "1":
                                    w(CPU_ONLINE % c, 0)
                        if self.cfg["led_off"] and self.led_saved is not None:
                            # LED data writes by running daemons re-arm the
                            # refresh engine even with enable=0; a fresh
                            # enable=0 write resets the controller.
                            w(LED_ENABLE, 0)
                        if slow and self.cfg["freeze"]:
                            for comm in FREEZE_COMMS:
                                for pid in comms.get(comm, []):
                                    if pid not in self.stopped:
                                        try:
                                            os.kill(pid, signal.SIGSTOP)
                                            self.stopped[pid] = True
                                            log("standby: stopped new %s pid %d"
                                                % (comm, pid))
                                        except OSError:
                                            pass
                        if slow and self.cfg.get("freeze_thermald", True):
                            t = self.max_temp()
                            if self.thermald_hot:
                                if t < THERMAL_GUARD_C - 10.0:
                                    self.thermald_hot = False
                                    log("standby: cooled to %.1fC - thermald "
                                        "freeze re-armed" % t)
                            elif t >= THERMAL_GUARD_C:
                                self.thermald_hot = True
                                for pid in self.thermald_pids():
                                    try:
                                        os.kill(pid, signal.SIGCONT)
                                    except OSError:
                                        pass
                                log("standby: temp guard %.1fC >= %dC - "
                                    "thermald resumed" % (t, THERMAL_GUARD_C))
                            else:
                                for pid in self.thermald_pids():
                                    if pid not in self.stopped:
                                        try:
                                            os.kill(pid, signal.SIGSTOP)
                                            self.stopped[pid] = True
                                            log("standby: stopped new "
                                                "thermald pid %d" % pid)
                                        except OSError:
                                            pass
                        if now - batt_at >= BATT_LOG_EVERY:
                            batt_at = now
                            battery_log("standby")
            except Exception as exc:  # never die on a transient error
                try:
                    log("loop error: %r" % (exc,))
                except Exception:
                    pass
                time.sleep(2.0)


def main():
    saver = Saver()

    def on_term(_signum, _frame):
        if saver.state == "STANDBY":
            saver.exit_standby("sigterm")
        sys.exit(0)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    saver.run()


if __name__ == "__main__":
    main()
