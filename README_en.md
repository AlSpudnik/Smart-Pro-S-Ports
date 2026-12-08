## TF Card Contents for TrimUI Smart Pro S (Firmware 1.0.2)

This guide is adapted for firmware version 1.0.2 when setting up SD card contents. An `armhf` library base (in development) is also provided for testing 32-bit ported games.

## Formatting the TF Card

Delete all partitions on the memory card. Leave the first 16 MB at the start of the card unallocated, and format the remaining space as FAT32.

## Installation

### Option 1 (Minimal SD Base Package)

Download the minimal SD base package from the official release: https://github.com/trimui/assets_smartpro_s/releases

Extract the `trimui_smartpro_S_tg5050_sd_base...` archive and copy its contents to the memory card.

- **Note:** The base package does not include PortMaster installation by default. You can add it manually from this repository (`Apps/PortMaster`). If needed, also copy the `System` folder or other folders provided in this repository to the root directory of the card.

### Option 2 (Extended SD Card Base)

Download the extended SD card base: https://gitlab.com/mahtabctg/tsps_tg5050_sd/-/tree/main/SD-Card?ref_type=heads

- **Warning:** The `System` folder inside this archive is not compatible with firmware v1.0.2. Use the `System` folder provided in this repository (adapted for v1.0.2)!

Extract the `tsps_tg5050_sd-main-SD-Card` archive and copy its contents to the memory card, excluding the `System`, `usb_storage`, `Icons`, and `Tools` folders.

Download the `System` folder from this repository (adapted for v1.0.2). Inside it, files in `backup` folders are not compatible with v1.0.2 (restoring them into the directory will cause system issues) and are kept only as reference material. You do not need to copy `backup` folders to the TF card at all.

PortMaster is included by default in this setup.

---

## Ports

The `armhf` folder in the root directory was created while testing 32-bit ported games.
- **What already works:** The 32-bit `armhf` runtime starts, loads libraries, and loads audio / sound banks.
- **Where the bottleneck is:** Graphics do not appear on screen due to the lack of a compatible `armhf` video stack or display driver on top of the 64-bit (`aarch64`) system.

The `box86_Jul_13_2024` folder is provided for testing 32-bit ported games. Its contents can be copied into the `box86` folder of a game directory.

---

All ported games (`Ports`) should be placed in `Data/ports` along with their `.sh` launch scripts. The `Ports` folder in the root directory is for menu entry / display files.

## Fixes

- **Button layout in ported (`Ports`) games:**
  - In the provided `Apps/PortMaster`, SDL port button logic was changed so inverted Xbox-style A, B, X, Y buttons are fixed to standard layout.

- **How to switch back to Xbox button layout:**
  Edit the matching line in `Apps/PortMaster/PortMaster/gamecontrollerdb.txt`:
1. Back up `gamecontrollerdb.txt`.
2. In a text editor with search (on PC: Notepad++, VS Code, Sublime, or via `grep` in terminal), find the line starting with `030000005e0400008e02000014010000` that contains `platform:Linux.`.
3. On the matching `platform:Linux.` line, replace `a:b1,b:b0` with `a:b0,b:b1` (and `x:b3,y:b2` with `x:b2,y:b3` if needed), without changing other parameters or other lines in the file.
4. Save the file with LF line endings and restart the port.

  Alternatively, use the ready-made `control.txt` and `gamecontrollerdb.txt` files from `Apps/PortMaster/PortMaster/Xbox_control_backup` and place them into `Apps/PortMaster/PortMaster`.

- **Bonus:**
  - Added fixed `.sh` launch scripts for several games.
