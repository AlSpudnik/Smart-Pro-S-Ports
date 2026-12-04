#!/bin/bash
PORTNAME="The Simpsons: Hit & Run"
XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}

if [ -d "/mnt/SDCARD/Data/ports/PortMaster/" ]; then
  controlfolder="/mnt/SDCARD/Data/ports/PortMaster"
elif [ -d "/mnt/SDCARD/Apps/PortMaster/PortMaster/" ]; then
  controlfolder="/mnt/SDCARD/Apps/PortMaster/PortMaster"
elif [ -d "/opt/system/Tools/PortMaster/" ]; then
  controlfolder="/opt/system/Tools/PortMaster"
elif [ -d "/opt/tools/PortMaster/" ]; then
  controlfolder="/opt/tools/PortMaster"
elif [ -d "$XDG_DATA_HOME/PortMaster/" ]; then
  controlfolder="$XDG_DATA_HOME/PortMaster"
else
  controlfolder="/mnt/SDCARD/Data/ports/PortMaster"
fi

source $controlfolder/control.txt
get_controls
CUR_TTY=/dev/tty0
$ESUDO chmod 666 $CUR_TTY
GAMEDIR="/$directory/ports/hitandrun"
if [[ ! -d "$GAMEDIR/scripts" ]]; then
  echo "Game files are missing! Please copy the original game files (art, scripts, sound, etc.) into the $GAMEDIR directory." > $CUR_TTY
  sleep 5
  $ESUDO systemctl restart oga_events &
  printf "\033c" >> $CUR_TTY
  exit 1
fi
cd "$GAMEDIR"
$ESUDO chmod 666 /dev/uinput
export SDL_GAMECONTROLLERCONFIG="$sdl_controllerconfig"
export LD_LIBRARY_PATH="$GAMEDIR/libs":$LD_LIBRARY_PATH
echo "performance" > /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor

$GPTOKEYB "hitandrun" -k &

./hitandrun 2>&1 | tee log.txt

$ESUDO kill -9 $(pidof gptokeyb) 2>/dev/null || true
# Вбити гру
$ESUDO killall -9 hitandrun
$ESUDO systemctl restart oga_events &
printf "\033c" >> $CUR_TTY
