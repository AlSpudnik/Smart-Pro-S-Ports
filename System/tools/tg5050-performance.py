#!/usr/bin/python3
"""tg5050-performance.py v4.4 - shared game performance supervisor.

v4.4 (2026-11-25): launch robustness - game cores are onlined BEFORE any
clock write (cpufreq-dt rejects every scaling_* write of a fully-offline
cluster with EINVAL; a missed standby-saver wake leaves the big cluster
fully offline and the whole profile was silently skipped - the "settings
not applying" reports), and min/max are now written in the order the
kernel accepts: ceiling first when the new floor exceeds the inherited
ceiling (menu max 1200 -> Heavy big_min 1992), floor first when the new
ceiling undercuts the inherited floor.

Usage:
  tg5050-performance.py [--] <emulator command...>
  tg5050-performance.py --restore-stale

Wraps one emulator launch: clears reclaimable caches, applies the
performance profile, runs the emulator on the big CPU cluster, forwards
termination signals and returns the emulator exit code.

Profiles, selected by TG5050_PERF_MAX in the environment:
  1  Max (GC, PS2, WII): big cluster pinned at 2160 MHz through the
     performance governor (top of the vendor OPP table); GPU forced to
     its 888 MHz ceiling through the vendor gpu_ctl switch; little
     cluster left dynamic (ondemand 408-1416) - the emulator is
     affinity-pinned to big, so pinning little would be pure waste.
     All eight cores online.
  2  Heavy (DC, N64, PSP, SS, NDS, MAME, NAOMI, 3DO, N3DS): big
     cluster performance governor with a 1992 MHz floor (vendor
     "2GHz (performance)" recipe), GPU left dynamic (simple_ondemand
     150-888, exactly as factory stock), little cluster dynamic.
     All eight cores online.
  custom  Per-console profile written by the ConsolePerf app: every
     clock, core-count and GPU setting of the tier profiles becomes
     editable per console.  TG5050_PERF_CONF must name the console's
     perf.json (Emus/<SYS>/perf.json); its fields - little_gov/min/max,
     big_gov/min/max, little_cores, big_cores, gpu dynamic|cap|force,
     gpu_cap - are validated against the cpufreq/devfreq tables before
     anything is written, and core on/off follows little_cores/big_cores
     (same rules as the vendor cpuswitch.sh).  If perf.json is missing
     or unreadable, the launch falls back to the Dynamic profile below,
     so a broken file can never brick a launch.
  other  Dynamic fallback (unused): ondemand governor with the stock
     launch ceilings (the vendor per-emulator cpufreq.sh recipe).

All profiles online all eight cores; premainui.sh offlines the spares
again at menu restart. The exit side writes nothing:
/usr/trimui/bin/premainui.sh re-asserts the complete menu state
(governors, ceilings, force registers, cpu topology, gpu_ctl) before
MainUI restarts, exactly as at boot. The GPU devfreq min_freq file is
never written - that write was the root cause of the game-exit kernel
lockups found on 2026-10-29.

The fan's user range is re-opened at every launch: MainUI re-locks
user_max_state at each menu restart, which would otherwise cap thermald's
automatic control at ~85% during the game. premainui.sh re-opens it
again at menu restart (patched by System/starts/hardware-fixes.sh).

Debug logging is off by default; set TG5050_DEBUG=1 to enable it.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

SYS = Path('/sys')
CPUFREQ = SYS / 'devices/system/cpu/cpufreq'
GPU_CTL = SYS / 'class/gpu_ctl/force_max_freq'
DEBUG_LOG = Path(os.environ.get('TG5050_BLACKBOX', '/root/tg5050/debug.log'))
DEBUG = os.environ.get('TG5050_DEBUG') == '1'

BIG_SPARE_CPUS = (5, 6, 7)        # onlined for games, offlined at menu
ALL_SPARE_CPUS = (2, 3, 5, 6, 7)  # full octa-core topology for games
EMULATOR_AFFINITY = {4, 5, 6, 7}  # big cluster

# Processes that count as "a game is running" (stale-repair guard).
GAME_PATTERNS = ('ra64.trimui', 'ppsspp', 'flycast', 'dolphin', 'openbor',
                 'azahar', 'armsx2', 'aethersx2', 'mupen', 'pcsx', 'play',
                 'run.py', 'cmd_to_run', 'tg5050-performance')


def dbg(msg):
    """Append one debug record. Inert unless TG5050_DEBUG=1."""
    if not DEBUG:
        return
    try:
        DEBUG_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(DEBUG_LOG, 'ab', buffering=0) as f:
            f.write(('%.3f %d %s\n' % (time.time(), os.getpid(), msg)).encode())
            os.fsync(f.fileno())
    except Exception:
        pass


def cpu_online(n):
    return SYS / ('devices/system/cpu/cpu%d/online' % n)


def read_sysfs(path, default=None):
    try:
        return path.read_text().strip()
    except OSError:
        return default


def write_sysfs(path, value):
    """One sysfs write; same-value writes are skipped."""
    if not path.exists():
        return
    try:
        if read_sysfs(path) == str(value):
            return
        dbg('W %s <- %s' % (path, value))
        path.write_text(str(value) + '\n')
    except OSError as exc:
        dbg('W-ERR %s %s' % (path, exc))


def policies():
    return sorted(CPUFREQ.glob('policy*'))


def game_running():
    """True while any emulator or launcher process is alive."""
    try:
        out = subprocess.run(['ps', 'w'], capture_output=True, timeout=5).stdout
        low = out.decode('utf-8', 'replace').lower()
        return any(p in low for p in GAME_PATTERNS)
    except Exception:
        return True  # unknown: assume a game runs, never repair into it


def unlock_fan_cap():
    """Re-open the fan's user range so thermald's automatic control can
    reach the fan's true top speed under game load. MainUI re-locks
    user_max_state at every menu restart; a negative value already means
    unrestricted and is left alone."""
    try:
        top = None
        for cd in (SYS / 'class/thermal').glob('cooling_device*'):
            if read_sysfs(cd / 'type') == 'pwm-fan':
                top = read_sysfs(cd / 'max_state')
                break
        if not top or not top.isdigit():
            return
        for cap in SYS.glob('devices/platform/soc@*/soc@*:pwm_fan'
                            '/hwmon/hwmon*/user_max_state'):
            cur = read_sysfs(cap, '0')
            if cur.lstrip('-').isdigit() and int(cur) < 0:
                continue
            write_sysfs(cap, top)
    except Exception:
        pass


def _policy_freqs(p):
    out = []
    for tok in (read_sysfs(p / 'scaling_available_frequencies', '')
                or '').split():
        try:
            out.append(int(tok))
        except ValueError:
            pass
    return sorted(out) if out else None


def _clamp_freq(value, steps, default):
    """Snap value to the policy's OPP table (same rule as cpuswitch)."""
    if not isinstance(value, int) or value <= 0:
        return default
    if steps and value not in steps:
        below = [s for s in steps if s <= value]
        return below[-1] if below else steps[0]
    return value


def _valid_governor(value, default):
    govs = (read_sysfs(SYS / 'devices/system/cpu/cpufreq/policy4/'
                       'scaling_available_governors', '') or '').split()
    if not govs or value in govs:
        return value
    return default


def _write_min_max(p, mn, mx):
    """Order-safe scaling_min/max writes for one policy.

    The cpufreq core rejects a floor above the current ceiling and a
    ceiling below the current floor with EINVAL, so a profile that lifts
    the floor above the inherited ceiling must raise the ceiling first,
    and one that lowers the ceiling below the inherited floor must lower
    the floor first (v4.4).
    """
    cur_max = read_sysfs(p / 'scaling_max_freq')
    try:
        cmx = int(cur_max)
    except (TypeError, ValueError):
        cmx = None
    if cmx is not None and mn > cmx:
        write_sysfs(p / 'scaling_max_freq', mx)
        write_sysfs(p / 'scaling_min_freq', mn)
    else:
        write_sysfs(p / 'scaling_min_freq', mn)
        write_sysfs(p / 'scaling_max_freq', mx)


def load_custom_profile(path):
    """Read + validate a ConsolePerf perf.json.

    Returns a fully-populated settings dict, or None when the file is
    missing/unreadable/empty - the caller then falls back to the stock
    Dynamic profile so a broken file never blocks a launch.
    """
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        dbg('CUSTOM-CONF unreadable %s' % path)
        return None
    if not isinstance(data, dict):
        return None
    little = _policy_freqs(CPUFREQ / 'policy0') or [408000, 1416000]
    big = _policy_freqs(CPUFREQ / 'policy4') or [408000, 2160000]
    try:
        cfg = {
            'little_gov': _valid_governor(
                str(data.get('little_gov') or 'ondemand'), 'ondemand'),
            'little_min': _clamp_freq(data.get('little_min'), little,
                                      little[0]),
            'little_max': _clamp_freq(data.get('little_max'), little,
                                      little[-1]),
            'big_gov': _valid_governor(
                str(data.get('big_gov') or 'ondemand'), 'ondemand'),
            'big_min': _clamp_freq(data.get('big_min'), big, big[0]),
            'big_max': _clamp_freq(data.get('big_max'), big, big[-1]),
            'little_cores': min(4, max(1, int(data.get('little_cores', 4)))),
            'big_cores': min(4, max(0, int(data.get('big_cores', 4)))),
            'gpu': data.get('gpu') if data.get('gpu') in
            ('dynamic', 'cap', 'force') else 'dynamic',
            'gpu_cap': data.get('gpu_cap'),
        }
    except (TypeError, ValueError, KeyError):
        dbg('CUSTOM-CONF invalid fields')
        return None
    if cfg['little_min'] > cfg['little_max']:
        cfg['little_min'] = little[0]
    if cfg['big_min'] > cfg['big_max']:
        cfg['big_min'] = big[0]
    return cfg


def apply_custom(conf_path):
    """Apply one console's perf.json. Returns True when it was applied."""
    cfg = load_custom_profile(conf_path)
    if cfg is None:
        return False
    dbg('CUSTOM %s %s' % (conf_path, cfg))
    # v4.4: online the game cores before touching the clocks - see the
    # apply_profile note.  The topology is corrected right after the
    # writes (little_cores/big_cores below).
    for n in ALL_SPARE_CPUS:
        write_sysfs(cpu_online(n), 1)
    for p in policies():
        related = set()
        for tok in (read_sysfs(p / 'related_cpus', '') or '').split():
            try:
                related.add(int(tok))
            except ValueError:
                pass
        is_big = 4 in related
        gov = cfg['big_gov'] if is_big else cfg['little_gov']
        mn = cfg['big_min'] if is_big else cfg['little_min']
        mx = cfg['big_max'] if is_big else cfg['little_max']
        write_sysfs(p / 'scaling_governor', gov)
        _write_min_max(p, mn, mx)
    # Core topology: cpu0 is the boot core (no online file); CPU1-3 and
    # CPU4-7 follow little_cores / big_cores, exactly as cpuswitch.sh.
    for c in (1, 2, 3):
        write_sysfs(cpu_online(c), 1 if c < cfg['little_cores'] else 0)
    for c in (4, 5, 6, 7):
        write_sysfs(cpu_online(c), 1 if c - 4 < cfg['big_cores'] else 0)
    # GPU: force via the vendor switch, cap via the devfreq ceiling only.
    # The devfreq min_freq file is never written (game-exit lockups).
    if cfg['gpu'] == 'force':
        write_sysfs(GPU_CTL, 1)
    else:
        write_sysfs(GPU_CTL, 0)
        if cfg['gpu'] == 'cap' and isinstance(cfg['gpu_cap'], int) \
                and cfg['gpu_cap'] > 0:
            write_sysfs(_gpu_devfreq() / 'max_freq', cfg['gpu_cap'])
    return True


def _gpu_devfreq():
    df = SYS / 'class/devfreq'
    if df.is_dir():
        for d in sorted(df.iterdir()):
            if 'gpu' in d.name.lower():
                return d
    return GPU_DEVFREQ_FALLBACK


GPU_DEVFREQ_FALLBACK = SYS / 'class/devfreq/1800000.gpu'


def apply_profile(perf_max):
    """Apply the game profile through vendor interfaces only.

    perf_max: '1' -> Max, '2' -> Heavy, anything else -> dynamic fallback.
    Environment mode 'custom' + TG5050_PERF_CONF applies the ConsolePerf
    per-console profile instead; unreadable configs fall back dynamic.
    """
    mode = (os.environ.get('TG5050_PERF_MAX') or '0').strip()
    if mode == 'custom':
        conf = (os.environ.get('TG5050_PERF_CONF') or '').strip()
        if conf and apply_custom(conf):
            return
        dbg('CUSTOM fallback to dynamic (conf=%r)' % conf)
        mode = '0'
    # v4.4: cores first, clocks second.  With the big cluster fully
    # offline cpufreq-dt rejects every policy4 scaling_* write with
    # EINVAL, so the whole tier was silently skipped; onlining the
    # spares first makes the profile apply in every launch state.
    for n in ALL_SPARE_CPUS:
        write_sysfs(cpu_online(n), 1)
    for p in policies():
        related = set()
        for tok in (read_sysfs(p / 'related_cpus', '') or '').split():
            try:
                related.add(int(tok))
            except ValueError:
                pass
        top = read_sysfs(p / 'cpuinfo_max_freq')
        if top is None:
            continue
        try:
            top = int(top)
        except ValueError:
            continue
        is_big = 4 in related
        floor = 1008000 if is_big else 408000  # stock launch floors
        if mode == '1':      # Max: big pinned at top, little dynamic
            if is_big:
                write_sysfs(p / 'scaling_governor', 'performance')
                _write_min_max(p, top, top)
            else:
                write_sysfs(p / 'scaling_governor', 'ondemand')
                _write_min_max(p, floor, top)
        elif mode == '2':    # Heavy: big perf with 1992 floor, little dynamic
            if is_big:
                write_sysfs(p / 'scaling_governor', 'performance')
                _write_min_max(p, 1992000, top)
            else:
                write_sysfs(p / 'scaling_governor', 'ondemand')
                _write_min_max(p, floor, top)
        else:                # dynamic fallback: ondemand, stock ceilings
            write_sysfs(p / 'scaling_governor', 'ondemand')
            _write_min_max(p, floor, top)
    write_sysfs(GPU_CTL, 1 if mode == '1' else 0)


def restore_profile():
    """Write nothing: premainui.sh owns the complete exit state."""
    dbg('RESTORE no-writes (premainui.sh owns the exit state)')


def restore_stale():
    """Reset ancient leftovers to stock zeros, only when no game runs."""
    if game_running():
        dbg('STALE-SKIP game running')
        return
    dirty = []
    for p in policies():
        for name in ('force_min_freq', 'force_max_freq'):
            node = p / name
            if read_sysfs(node, '0') != '0':
                write_sysfs(node, 0)
                dirty.append(str(node))
    if read_sysfs(GPU_CTL, '0') != '0':
        write_sysfs(GPU_CTL, 0)
        dirty.append(str(GPU_CTL))
    dbg('STALE-REPAIR %s' % (','.join(dirty) if dirty else 'clean'))


def cleanup_memory():
    """Release clean filesystem caches before launch."""
    try:
        os.sync()
        Path('/proc/sys/vm/drop_caches').write_text('3\n')
    except OSError:
        pass


def big_cluster_affinity():
    """Preexec hook: pin the emulator to the big CPU cluster."""
    try:
        allowed = os.sched_getaffinity(0) & EMULATOR_AFFINITY
        if allowed:
            os.sched_setaffinity(0, allowed)
    except OSError:
        pass


def supervise(argv):
    """Run one emulator under the performance profile; return its exit code."""
    restore_stale()
    cleanup_memory()
    unlock_fan_cap()
    apply_profile(os.environ.get('TG5050_PERF_MAX') == '1')

    child = None
    pending = []

    def stop(signum, _frame):
        pending.append(signum)
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signum)
            except ProcessLookupError:
                pass

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)

    try:
        child = subprocess.Popen(argv, start_new_session=True,
                                  preexec_fn=big_cluster_affinity)
        if pending:
            os.killpg(child.pid, pending[0])
        code = child.wait()
        return code if code >= 0 else 128 - code
    finally:
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
        restore_profile()


def main(argv):
    if argv[:1] == ['--restore-stale']:
        restore_stale()
        return 0
    if argv[:1] == ['--']:
        argv = argv[1:]
    if not argv:
        print('Missing emulator command.', file=sys.stderr)
        return 2
    return supervise(argv)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
