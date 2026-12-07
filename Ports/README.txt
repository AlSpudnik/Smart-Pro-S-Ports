PORTS (PortMaster) - SHORT TUTORIAL
===================================

This SD setup supports PortMaster games (native game ports like GTA, Doom,
Mortal Kombat, Half-Life, Stardew Valley, and many more).

Where to install things
-----------------------
1. Game files (the port itself):
       /Ports/<game-name>/           e.g. /Ports/PortMaster Doom/
   Put each port in its own folder at the ROOT of the SD card, inside /Ports.

2. Game data / save data:
       /Data/ports/<game-name>/
   PortMaster stores game data and saves here automatically.

IMPORTANT
---------
- Do NOT put ports or port data inside the /Roms directory.
  /Roms is only for ROM-based systems (FDS, SFC, PS2, etc.).
  Ports placed in /Roms will not show up or launch correctly.

How to install
--------------
1. Open the PortMaster app on the console (Apps section).
2. Browse the store, pick a game and install it - it goes to /Ports.
3. Launch the game from the PORTS section of the main menu.
   (If it does not appear, run Tools/refresh-menu.sh or reboot.)

Backing up
----------
Your port saves live in /Data/ports - copy that folder to keep your progress.
