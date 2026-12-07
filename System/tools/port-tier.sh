#!/bin/bash
# port-tier.sh - set the TG5050 performance tier for one /mnt/SDCARD/Ports game.
#
# Usage: port-tier.sh <port-folder> [tier]
#   tier 1 = Max     big cluster pinned 2160 MHz, GPU forced 888 MHz,
#                   all 8 cores, fan unlocked (3D ports: GTA, open worlds)
#   tier 2 = Heavy   big 1992-2160 performance, GPU dynamic, 8 cores
#   tier 0 = Dynamic ondemand, stock ceilings, 8 cores (light 2D ports)
# Default tier: 1.
#
# What it does (idempotent, safe to re-run with another tier):
#   1. Reads the port's config.json "launch" (the game script MainUI runs).
#   2. Inserts the /mnt/SDCARD/Apps/PortMaster controlfolder branch into that
#      script if missing (upstream PortMaster scripts only know /roms/ports,
#      which does not exist on TrimUI - without this the port dies with
#      "Missing game files").
#   3. Rewrites <port-folder>/launch.sh as a tier wrapper around the shared
#      supervisor System/tools/tg5050-performance.py.
#   4. Points config.json "launch" at the wrapper.
# Originals are kept as launch.sh.orig / config.json.orig on first run.

set -u
SUP=/mnt/SDCARD/System/tools/tg5050-performance.py
CONF=/mnt/SDCARD/System/tools/port-tier.conf
PORT_DIR=${1:?usage: port-tier.sh <port-folder> [1|2|0]}
TIER=${2:-}
# omitted tier: the persisted default (Port Performance app), else 1
if [ -z "$TIER" ]; then
  TIER=$(sed -n 's/^default_tier=//p' "$CONF" 2>/dev/null | tail -1)
fi
[ -z "$TIER" ] && TIER=1
case $TIER in 1|2|0) ;; *) echo "tier must be 1, 2 or 0" >&2; exit 1;; esac
CFG=$PORT_DIR/config.json
[ -f "$CFG" ] || { echo "missing $CFG" >&2; exit 1; }
[ -x "$SUP" ] || { echo "missing $SUP" >&2; exit 1; }

read_launch() {  # $1 = config.json path; prints the unescaped launch target
  /usr/bin/python3 -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get("launch","").replace("\\ "," "))
except Exception: pass' "$1"
}

GAME_SH=$(read_launch "$CFG")
if [ "$GAME_SH" = "$PORT_DIR/launch.sh" ]; then
  # already wrapped: recover the original target from the first-run backup
  GAME_SH=$(read_launch "$CFG.orig" 2>/dev/null)
  if [ -z "$GAME_SH" ] || [ "$GAME_SH" = "$PORT_DIR/launch.sh" ]; then
    echo "cannot recover original launch target from $CFG.orig" >&2
    exit 1
  fi
fi
[ -n "$GAME_SH" ] || { echo "config.json has no launch entry" >&2; exit 1; }
[ -f "$GAME_SH" ] || { echo "game script not found: $GAME_SH" >&2; exit 1; }

# 1. PortMaster controlfolder patch (only if the stock branch is present)
/usr/bin/python3 - "$GAME_SH" <<'PY'
import sys
path = sys.argv[1]
text = open(path).read()
old = 'if [ -d "/opt/system/Tools/PortMaster/" ]; then'
branch = ('if [ -f "/mnt/SDCARD/Apps/PortMaster/PortMaster/control.txt" ]; then\n'
          '  controlfolder="/mnt/SDCARD/Apps/PortMaster/PortMaster"\n'
          'elif [ -d "/opt/system/Tools/PortMaster/" ]; then')
if '/mnt/SDCARD/Apps/PortMaster' not in text and old in text:
    open(path, 'w').write(text.replace(old, branch, 1))
    print('port-tier: patched PortMaster controlfolder branch')
PY

# 2. one-time backups
[ -f "$CFG.orig" ] || cp "$CFG" "$CFG.orig"
[ -f "$PORT_DIR/launch.sh.orig" ] || cp "$PORT_DIR/launch.sh" "$PORT_DIR/launch.sh.orig"

# 3. the tier wrapper
T1="Max: big pinned 2160 + GPU forced 888 + 8 cores + fan free"
T2="Heavy: big 1992-2160 perf + GPU auto + 8 cores"
T0="Dynamic: ondemand, stock ceilings, 8 cores"
case $TIER in 1) DESC=$T1;; 2) DESC=$T2;; 0) DESC=$T0;; esac
cat > "$PORT_DIR/launch.sh" <<EOF
#!/bin/sh
# TG5050 performance tier $TIER ($DESC)
# Re-run System/tools/port-tier.sh to change the tier.
export TG5050_PERF_MAX=$TIER
exec /usr/bin/python3 $SUP -- /bin/bash "$GAME_SH" "\$@"
EOF
chmod 755 "$PORT_DIR/launch.sh"

# 4. point config.json at the wrapper
/usr/bin/python3 - "$CFG" "$PORT_DIR/launch.sh" <<'PY'
import json, sys
path, new = sys.argv[1], sys.argv[2]
cfg = json.load(open(path))
cfg["launch"] = new
with open(path, "w") as f:
    json.dump(cfg, f, indent=4, ensure_ascii=False)
PY

echo "port-tier: $(basename "$PORT_DIR") -> tier $TIER"
echo "  game script: $GAME_SH"
echo "  wrapper:     $PORT_DIR/launch.sh"
