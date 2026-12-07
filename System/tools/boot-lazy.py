#!/usr/bin/python3
"""boot-lazy.py - deferred boot stage for fast boot (TG5050 stock OS).

Everything MainUI does not strictly need during its first seconds is run
here, AFTER the menu is on screen, at low priority:

  1. MainUI ROM-format patch (mainui-format-fix.py). If it actually patched
     the binary (first boot after a firmware update), MainUI is restarted
     once so the patch takes effect. On normal boots it is a no-op.
  2. Hardware fix patches (install-hardware-fixes.py): fan widget +
     heavy-tier cpufreq.
  3. ZRAM swap setup (zram.py start).
  4. ConsolePerf fan-mode restore.
  5. Rumble gate convergence.
  6. runtrimui.sh fast-boot patch (boot-fast.py) so the NEXT boot is fast
     and stays fast after firmware updates.
  7. keymon wifi-alive patch (keymon-wifi-alive.py): makes the standby
     network teardown conditional on /tmp/stay_alive, so the "Wi-Fi Alive"
     OSD toggle can keep SSH/SFTP/downloads alive with the screen off.
     Re-applied after firmware updates; keymon is restarted only when the
     patch is actually applied this boot.
  8. Wi-Fi Alive OSD toggle maintenance (osd-wifialive-widget.py):
     (re)deploys the toggle package and keeps it the LAST entry of the
     OSD widgetlist, so the toggle sits in the bottom-right corner and
     the stock BT/WiFi/LED/Motor block stays at the top. Re-applied
     after firmware updates restore the rootfs.
  9. SD-pack firstboot (System/.defaults/firstboot.py): seeds internal
     (UDISK) settings that only exist on the reference device, deploys the
     USB Storage app package (version-gated; master: SD root usb_storage/)
     and the temperature-widget source. Idempotent; journal:
     /mnt/UDISK/.tg5050-setup/setup.json.

Step 0 launches wifi-boot-guard.sh in the background (it self-times):
if the wifi driver registered after hardwareservice started, the boot-time
wifi enable fails silently; the guard waits for the driver and completes
the bring-up when needed, so wifi connects without touching the switch.
Step 0 also restores /tmp/stay_alive when the Wi-Fi Alive toggle is on
and starts wifi-alive-keeper.sh, which re-asserts that marker whenever
a stock component (trimui_inputd on game exit, musicserver on playback
stop) deletes it while the toggle is on.

Log: disabled (2026-11-27)
"""
import os
import subprocess
import sys
import time

TOOLS = "/mnt/SDCARD/System/tools"
LOG = "/dev/null"
PY = sys.executable or "/usr/bin/python3"


def uptime():
    try:
        return float(open("/proc/uptime").read().split()[0])
    except (OSError, ValueError):
        return 0.0


def log(msg):
    line = "%8.2fs  %s" % (uptime(), msg)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def mainui_pid():
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % pid) as f:
                if f.read().strip() == "MainUI":
                    return int(pid)
        except OSError:
            continue
    return None


def wait_for_mainui(timeout=45.0):
    """Wait until the menu is up (or timeout), then let it settle."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if mainui_pid() is not None:
            time.sleep(1.0)
            return True
        time.sleep(0.25)
    return False


def run(label, argv):
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=120)
        out = (p.stdout or b"").decode("utf-8", "replace").strip()
        log("%s: %.2fs rc=%d %s" % (label, time.monotonic() - t0, p.returncode,
                                    out[:200]))
        return p.returncode, out
    except Exception as e:
        log("%s: FAILED %s" % (label, e))
        return 1, ""


def main():
    try:
        os.nice(5)   # keep the menu snappy while we work
    except OSError:
        pass
    try:
        open(LOG, "w").close()
    except OSError:
        pass
    # 0) WiFi boot guard (background, self-timed): ensures the wifi
    #    bring-up happens even if hardwareservice started before the
    #    driver had registered wlan0 (see wifi-boot-guard.sh).
    try:
        subprocess.Popen(["/bin/sh", TOOLS + "/wifi-boot-guard.sh"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log("wifi boot guard: launched")
    except OSError as e:
        log("wifi boot guard: FAILED %s" % e)

    # 0.1) Wi-Fi Alive toggle: restore the runtime stay-alive flag early so
    #      the very first standby of this session already keeps the network.
    try:
        if os.path.exists("/mnt/UDISK/.tg5050-setup/wifi-alive"):
            if not os.path.exists("/tmp/stay_alive"):
                with open("/tmp/stay_alive", "w") as f:
                    f.write("wifi-alive\n")
            log("wifi-alive: stay_alive restored")
    except OSError as e:
        log("wifi-alive restore: FAILED %s" % e)

    # 0.2) Wi-Fi Alive keeper: re-asserts /tmp/stay_alive every second
    #      while the toggle is on (stock components delete it on game exit
    #      / playback stop - see wifi-alive-keeper.sh).
    try:
        if subprocess.run(["pgrep", "-f", "wifi-alive-keeper.sh"],
                          stdout=subprocess.DEVNULL).returncode != 0:
            subprocess.Popen(["/bin/sh", TOOLS + "/wifi-alive-keeper.sh"],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            log("wifi-alive: keeper started")
    except OSError as e:
        log("wifi-alive keeper: FAILED %s" % e)

    log("lazy boot stage waiting for the menu...")
    if not wait_for_mainui():
        log("MainUI did not appear (update flow?); running tasks anyway")

    # 1) MainUI ROM-format patch. Restart the menu once ONLY if this boot
    #    actually patched the binary (first boot after a firmware update).
    rc, out = run("mainui-format-fix", [PY, TOOLS + "/mainui-format-fix.py"])
    if '"installed"' in out:
        pid = mainui_pid()
        if pid is not None:
            try:
                os.kill(pid, 9)
                log("MainUI restarted to activate the format patch")
            except OSError:
                pass

    # 2) Hardware fix patches (fan widget, heavy-tier cpufreq).
    run("install-hardware-fixes", [PY, TOOLS + "/install-hardware-fixes.py"])

    # 3) ZRAM swap.
    run("zram start", [PY, TOOLS + "/zram.py", "start"])

    # 4) ConsolePerf fan-mode restore.
    run("ConsolePerf fan restore",
        [PY, "/mnt/SDCARD/Apps/ConsolePerf/app.py", "--fan-restore"])

    # 5) Rumble gate.
    run("rumble gate", ["/bin/sh", TOOLS + "/rumble-gate.sh"])

    # 6) Fast-boot patch for the next boot (and after firmware updates).
    run("boot-fast patch", [PY, TOOLS + "/boot-fast.py"])

    # 7) keymon wifi-alive patch (see keymon-wifi-alive.py); no-op once
    #    applied, re-applies after a firmware update restores stock keymon.
    run("keymon wifi-alive patch", [PY, TOOLS + "/keymon-wifi-alive.py"])

    # 8) Wi-Fi Alive OSD toggle: keep the widget deployed and LAST in the
    #    drop-down widgetlist (bottom-right corner; stock toggle order
    #    otherwise untouched). No-op on normal boots.
    run("osd wifialive widget", [PY, TOOLS + "/osd-wifialive-widget.py"])

    # 9) SD-pack firstboot: internal-settings init (see step 9 in the
    #    module docstring). Version-gated, idempotent.
    run("firstboot (sd-pack)", [PY, "/mnt/SDCARD/System/.defaults/firstboot.py"])

    log("lazy boot stage complete")


if __name__ == "__main__":
    main()
