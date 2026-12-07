#!/bin/sh
# Open global settings in the installed PPSSPP, without booting a game.
exec > /dev/null 2>&1
exec /mnt/SDCARD/Emus/PPSSPP/launch.sh --gamesettings
