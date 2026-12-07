
# SPDX-License-Identifier: MIT

# System imports
import contextlib
import datetime
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile

from gettext import gettext as _
from pathlib import Path

# Included imports

from loguru import logger
from utility import cprint, cstrip

# Module imports
from .config import *
from .hardware import *
from .util import *

SPECIAL_GAMELIST_CODE = object()

class PlatformBase():
    WANT_XBOX_FIX = False
    WANT_SWAP_BUTTONS = False

    MOVE_PM_BASH = False
    MOVE_PM_BASH_DIR = None
    ES_NAME = None
    ROMS_REFRESH_TEXT = ""

    XML_ELEMENT_MAP = {
        'path': 'path',
        'name': 'name',
        'image': 'image',
        'desc': 'desc',
        'releasedate': 'releasedate',
        'developer': 'developer',
        'publisher': 'publisher',
        'players': 'players',
        'genre': 'genre',
        }

    XML_ELEMENT_CALLBACK = {
        }

    XML_PATH_FIX = [
        'image',
        ]

    BLANK_GAMELIST_XML = """<?xml version='1.0' encoding='utf-8'?>\n<gameList />\n"""

    def __init__(self, hm):
        self.hm = hm
        self.added_ports = set()
        self.removed_ports = set()

    def loaded(self):
        ...

    def do_move_ports(self):
        ...

    def gamelist_file(self):
        return None

    @contextlib.contextmanager
    def gamelist_backup(self):
        if not hasattr(self, '_GAMELIST_BACKUP'):
            self._GAMELIST_BACKUP = 0

        gamelist_xml = self.gamelist_file()

        if gamelist_xml in (None, SPECIAL_GAMELIST_CODE):
            try:
                yield gamelist_xml

            finally:
                return

        gamelist_xml = self.gamelist_file()
        gamelist_bak = gamelist_xml.with_name(gamelist_xml.name + '.bak')

        broken = False
        if not gamelist_xml.is_file():
            if gamelist_bak.is_file():
                logger.debug(f"Restore {gamelist_bak} to {gamelist_xml}")
                shutil.copy(gamelist_bak, gamelist_xml)

            else:
                broken = True

        elif gamelist_xml.is_file() and gamelist_xml.stat().st_size == 0:
            if gamelist_bak.is_file():
                logger.debug(f"Restore {gamelist_bak} to {gamelist_xml}")
                shutil.copy(gamelist_bak, gamelist_xml)

            else:
                broken = True

        if broken:
            logger.debug(f"Creating empty {gamelist_xml}")
            with open(gamelist_xml, 'w') as fh:
                print(self.BLANK_GAMELIST_XML, file=fh)

        try:
            if self._GAMELIST_BACKUP == 0:
                logger.debug(f"Backing up {gamelist_xml} to {gamelist_bak}")
                shutil.copy(gamelist_xml, gamelist_bak)

            self._GAMELIST_BACKUP += 1

            yield gamelist_xml

        except:
            if self._GAMELIST_BACKUP == 1:
                logger.debug(f"Restoring {gamelist_bak} to {gamelist_xml}")
                shutil.copy(gamelist_bak, gamelist_xml)

            raise

        finally:
            self._GAMELIST_BACKUP -= 1
            return

    def gamelist_add(self, gameinfo_file):
        if not gameinfo_file.is_file():
            return

        FIX_PATH = self.hm.ports_dir != self.hm.scripts_dir

        with self.gamelist_backup() as gamelist_xml:
            if gamelist_xml is None:
                return

            gamelist_tree = ET.parse(gamelist_xml)
            gamelist_root = gamelist_tree.getroot()

            gameinfo_tree = ET.parse(gameinfo_file)
            gameinfo_root = gameinfo_tree.getroot()

            for gameinfo_element in gameinfo_tree.findall('game'):
                path_merge = gameinfo_element.find('path').text

                gamelist_update = gamelist_root.find(f'.//game[path="{path_merge}"]')
                if gamelist_update is None:
                    # Create a new game element
                    gamelist_update = ET.SubElement(gamelist_root, 'game')

                logger.info(f'{path_merge}: ')

                for child in gameinfo_element:
                    # Check if the child element is in the predefined list
                    if child.tag in self.XML_ELEMENT_MAP:
                        gamelist_element = gamelist_update.find(self.XML_ELEMENT_MAP[child.tag])

                        if gamelist_element is None:
                            gamelist_element = ET.SubElement(gamelist_update, self.XML_ELEMENT_MAP[child.tag])

                        if FIX_PATH and child.tag in self.XML_PATH_FIX:
                            new_path = child.text.strip()
                            if new_path.startswith('./'):
                                new_path = new_path[2:]

                            gamelist_element.text = str(self.hm.ports_dir / new_path)

                        else:
                            gamelist_element.text = child.text

                for child in gameinfo_element:
                    if child.tag in self.XML_ELEMENT_CALLBACK:
                        if FIX_PATH and child.tag in self.XML_PATH_FIX:
                            new_path = child.text.strip()
                            if new_path.startswith('./'):
                                new_path = new_path[2:]

                            child.text = str(self.hm.ports_dir / new_path)

                        self.XML_ELEMENT_CALLBACK[child.tag](path_merge, gamelist_update, child)

            if hasattr(ET, 'indent'):
                ET.indent(gamelist_root, space="  ", level=0)

            with open(gamelist_xml, 'w') as fh:
                print("<?xml version='1.0' encoding='utf-8'?>", file=fh)
                print("", file=fh)
                print(ET.tostring(gamelist_root, encoding='unicode'), file=fh)

            self.added_ports.add('GAMELIST UPDATER')

    def ports_changed(self):
        return (len(self.added_ports) > 0 or len(self.removed_ports) > 0)

    def first_run(self):
        """
        Called on first run, this can be used to add custom sources for your platform.
        """
        logger.debug(f"{self.__class__.__name__}: First Run")

    def port_install(self, port_name, port_info, port_files, fix_perm_files):
        """
        Called on after a port is installed, this can be used to check permissions, possibly augment the bash scripts.
        """
        logger.debug(f"{self.__class__.__name__}: Port Install {port_name}")

        if port_name in self.removed_ports:
            self.removed_ports.remove(port_name)
        else:
            self.added_ports.add(port_name)

    def runtime_install(self, runtime_name, runtime_files):
        """
        Called on after a port is installed, this can be used to check permissions, possibly augment the bash scripts.
        """
        logger.debug(f"{self.__class__.__name__}: Runtime Install {runtime_name}")

    def port_uninstall(self, port_name, port_info, port_files):
        """
        Called on after a port is uninstalled, this can be used clean up special files.
        """
        logger.debug(f"{self.__class__.__name__}: Port Uninstall {port_name}")

        if port_name in self.added_ports:
            self.added_ports.remove(port_name)
        else:
            self.removed_ports.add(port_name)

    def portmaster_install(self, bash_files):
        """
        Called on after portmaster is updated, this can be used clean up special files.
        """
        logger.debug(f"{self.__class__.__name__}: PortMaster Install")

    def portmaster_post_install(self):
        """
        Called on after portmaster is updated, on next launch, this can be used clean up special files, fix up boo boos.
        """
        logger.debug(f"{self.__class__.__name__}: PortMaster Post Install")

    def set_gcd_mode(self, mode=None):
        logger.info(f"{self.__class__.__name__}: Set GCD Mode {mode}")

    def get_gcd_modes(self):
        return tuple()

    def get_gcd_mode(self):
        logger.debug(f"{self.__class__.__name__}: Get GCD Mode")
        return None


class PlatformGCD_PortMaster:
    """
    gamecontrollerdb standard / xbox mode
    """

    def loaded(self):
        if self.get_gcd_mode() == 'xbox':
            self.WANT_XBOX_FIX = True

    def set_gcd_mode(self, gcd_mode=None):
        gamecontroller_file = self.hm.tools_dir / "PortMaster" / "gamecontrollerdb.txt"
        mode_files = {
            'standard': self.hm.tools_dir / "PortMaster" / ".Backup" / "donottouch.txt",
            'xbox': self.hm.tools_dir / "PortMaster" / ".Backup" / "donottouch_x.txt",
            }

        logger.info(f"{self.__class__.__name__}: Set GCD Mode: {gcd_mode}")

        if gcd_mode:
            if gcd_mode not in mode_files:
                logger.debug(f"Unknown gcd_mode {gcd_mode}")
                return

            if not mode_files[gcd_mode].is_file():
                logger.debug(f"Unknown gcd_mode {gcd_mode} file.")
                return

            shutil.copy(mode_files[gcd_mode], gamecontroller_file)

            self.hm.cfg_data['gcd-mode'] = gcd_mode
            self.hm.save_config()

        else:
            logger.debug(f"Weird {gcd_mode}")

    def get_gcd_modes(self):
        return ('standard', 'xbox')

    def get_gcd_mode(self):
        gamecontroller_file = self.hm.tools_dir / "PortMaster" / "gamecontrollerdb.txt"

        gcd_mode = self.hm.cfg_data.get('gcd-mode', None)

        if gcd_mode not in self.get_gcd_modes():
            gcd_mode = None

        if gcd_mode is None:
            if gamecontroller_file.is_file():
                if "# Xbox 360 Layout" in gamecontroller_file.read_text():
                    gcd_mode = 'xbox'

            if gcd_mode is None:
                gcd_mode = 'standard'

            self.hm.cfg_data['gcd-mode'] = gcd_mode
            self.hm.save_config()

        logger.debug(f"{self.__class__.__name__}: Get GCD Mode: {gcd_mode}")
        return gcd_mode


class PlatformUOS(PlatformGCD_PortMaster, PlatformBase):
    ES_NAME = os.environ.get("UI_SERVICE","emustation").split()[0].replace(".service", "")

    def gamelist_file(self):
        return self.hm.ports_dir / 'gamelist.xml'


class PlatformJELOS(PlatformBase):
    ES_NAME = 'emustation'

    def gamelist_file(self):
        return self.hm.ports_dir / 'gamelist.xml'

    def first_run(self):
        self.portmaster_install([])

    def portmaster_install(self, bash_files):
        """
        Copy JELOS PortMaster files here.
        """

        ## Copy the JELOS portmaster stuff into the right place.
        JELOS_PM_DIR = Path("/storage/.config/PortMaster")
        PM_DIR = self.hm.tools_dir / "PortMaster"

        if not JELOS_PM_DIR.is_dir():
            shutil.copytree("/usr/config/PortMaster", JELOS_PM_DIR)

        ## Copy the files as per usual.
        shutil.copy(JELOS_PM_DIR / "control.txt", PM_DIR / "control.txt")
        # shutil.copy(JELOS_PM_DIR / "gptokeyb", PM_DIR / "gptokeyb")
        shutil.copy(JELOS_PM_DIR / "gamecontrollerdb.txt", PM_DIR / "gamecontrollerdb.txt")
        shutil.copy(JELOS_PM_DIR / "mapper.txt", PM_DIR / "mapper.txt")

        for oga_control in JELOS_PM_DIR.glob("oga_controls*"):
            shutil.copy(oga_control, PM_DIR / oga_control.name)


class PlatformROCKNIX(PlatformJELOS):
    ES_NAME = 'weston'


class PlatformBatocera(PlatformBase):
    MOVE_PM_BASH = False
    ES_NAME = "batocera-es"

    BATOCERA_CONFIG_FILES = [
        "/userdata/system/knulli.conf",   # Knulli
        "/userdata/system/system.conf",   # REG-Linux, maybe?
        "/userdata/system/batocera.conf", # Batocera, Knulli
        ]
    BATOCERA_CONFIG = None

    def portmaster_install(self, bash_files):
        super().portmaster_install(bash_files)
        """
        Just move PortMaster.sh from `PortMaster/` to `/userdata/roms/ports/`.
        """

        PM_LOCATION   = self.hm.tools_dir   / "PortMaster" / "PortMaster.sh"
        BAD_LOCATION  = self.hm.tools_dir   / "PortMaster.sh"
        GOOD_LOCATION = self.hm.scripts_dir / "PortMaster.sh"

        try:
            if PM_LOCATION.is_file():
                shutil.copy2(PM_LOCATION, GOOD_LOCATION)
                PM_LOCATION.unlink()

            # Delete this file so we don't trigger the `post_install` action below.
            if BAD_LOCATION.is_file():
                BAD_LOCATION.unlink()

        except OSError as e:
            logger.error(f"Error during file operation: {e}")

    def portmaster_post_install(self):
        super().portmaster_post_install()
        """
        Old installs use `MOVE_PM_BASH`, so it will move the PortMaster.sh to `BAD_LOCATION`
        and the above `portmaster_install` code will not have been run, this means that we need to move
        `BAD_LOCATION` to `GOOD_LOCATION`.

        On newer/future updates this won't matter as PortMaster.sh should not be present at `BAD_LOCATION`.
        """
        BAD_LOCATION  = self.hm.tools_dir   / "PortMaster.sh"
        GOOD_LOCATION = self.hm.scripts_dir / "PortMaster.sh"

        try:
            if BAD_LOCATION.is_file():
                shutil.copy2(BAD_LOCATION, GOOD_LOCATION)
                BAD_LOCATION.unlink()
        except OSError as e:
            logger.error(f"Error during file operation: {e}")

    """
    Taken from Mikhailzrick's getInvertButtonsValue
    https://github.com/Mikhailzrick/batocera.linux/blob/43930d59a682953049c90833175c710f8f6fc018/package/batocera/core/batocera-configgen/configgen/configgen/generators/libretro/libretroConfig.py#L24
    """
    # Return value for es invertedbuttons
    def get_invert_buttons_value(self):  
        ES_SETTINGS = Path('/userdata/system/configs/emulationstation/es_settings.cfg')

        if not ES_SETTINGS.is_file():
            return False

        tree = ET.parse(str(ES_SETTINGS))

        root = tree.getroot()
        # Find the InvertButtons element and return value
        elem = root.find(".//bool[@name='InvertButtons']")

        if elem is not None:
            return elem.get('value') == 'true'

        return False  # Return False if not found 

    def batocera_settings_get(self, key, default=None):
        """
        This parses the batocera_settings files.
        """
        if self.BATOCERA_CONFIG is None:
            for config_file in self.BATOCERA_CONFIG_FILES:
                if Path(config_file).is_file():
                    self.BATOCERA_CONFIG = config_file
                    break
            else:
                self.BATOCERA_CONFIG = ""
                logger.error(f"Unable to find a suitable batocera.conf file, returning {default}")
                return default

        if self.BATOCERA_CONFIG == "":
            # Return default every time since none was found.
            return default

        with open(self.BATOCERA_CONFIG, 'r') as fh:
            for line in fh:
                line = line.strip()

                # Blank lines
                if line == '':
                    continue

                # Comments
                if line.startswith('#'):
                    continue

                # I dunno, lets just skip it.
                if '=' not in line:
                    continue

                line_key, line_value = line.split('=', 1)
                if key != line_key.strip():
                    continue

                logger.debug(f"{key}={line_value}")
                return line_value.strip()

        logger.debug(f"{key}={default} (default)")
        return default

    def loaded(self):
        self.WANT_SWAP_BUTTONS = not self.get_invert_buttons_value()
        # if self.WANT_SWAP_BUTTONS:
            # self.WANT_XBOX_FIX = not self.WANT_XBOX_FIX

    def gamelist_file(self):
        return self.hm.ports_dir / 'gamelist.xml'

    def first_run(self):
        self.portmaster_install([])

        REBOOT_FILE = self.hm.tools_dir / ".pugwash-reboot"
        REBOOT_FILE.touch()

    def portmaster_install(self, bash_files):
        """
        Move files into place.
        """
        super().portmaster_install(bash_files)

        TL_DIR = self.hm.tools_dir / "PortMaster"
        BC_DIR = TL_DIR / "batocera"

        # ACTIVATE THE CONTROL
        logger.debug(f'Copy {BC_DIR / "control.txt"} -> {TL_DIR / "control.txt"}')
        shutil.copy(BC_DIR / "control.txt", TL_DIR / "control.txt")

        TASK_SET = TL_DIR / "tasksetter"
        if TASK_SET.is_file():
            TASK_SET.unlink()

        TASK_SET.touch()


class PlatformREGLinux(PlatformBatocera):
    ...


class PlatformKnulli(PlatformBatocera):
    WANT_XBOX_FIX = True

    def loaded(self):
        want_swap = self.batocera_settings_get('ports["PortMaster.sh"].xbox_layout', None)

        if want_swap is None:
            want_swap = self.batocera_settings_get('ports.xbox_layout', None)

        if want_swap is not None:
            self.WANT_XBOX_FIX = False
            self.WANT_SWAP_BUTTONS = want_swap == "0"

        else:
            self.WANT_SWAP_BUTTONS = not self.get_invert_buttons_value()

            if self.WANT_SWAP_BUTTONS:
                self.WANT_XBOX_FIX = not self.WANT_XBOX_FIX

    def portmaster_install(self, bash_files):
        """
        Move files into place.
        """
        super().portmaster_install(bash_files)

        TL_DIR = self.hm.tools_dir / "PortMaster"
        BC_DIR = TL_DIR / "knulli"

        # ACTIVATE THE CONTROL
        logger.debug(f'Copy {BC_DIR / "control.txt"} -> {TL_DIR / "control.txt"}')
        shutil.copy(BC_DIR / "control.txt", TL_DIR / "control.txt")

        TASK_SET = TL_DIR / "tasksetter"
        if TASK_SET.is_file():
            TASK_SET.unlink()

        TASK_SET.touch()


class PlatformArkOS(PlatformGCD_PortMaster, PlatformBase):
    MOVE_PM_BASH = True
    ES_NAME = 'emulationstation'

    def __init__(self, hm):
        super().__init__(hm)

        # Fix a whoopsie :D
        BAD_SCRIPT  = self.hm.ports_dir / "PortMaster.sh"
        GOOD_SCRIPT = self.hm.tools_dir / "PortMaster.sh"

        if not BAD_SCRIPT.is_file():
            return

        if not GOOD_SCRIPT.is_file():
            logger.info(f"MV: {BAD_SCRIPT} -> {GOOD_SCRIPT}")
            shutil.move(BAD_SCRIPT, GOOD_SCRIPT)
            return

        if "pmsplash" not in GOOD_SCRIPT.read_text():
            logger.info(f"MV: {BAD_SCRIPT} -> {GOOD_SCRIPT}")
            shutil.move(BAD_SCRIPT, GOOD_SCRIPT)
            return

        logger.info(f"RM: {BAD_SCRIPT}")
        BAD_SCRIPT.unlink()

    def gamelist_file(self):
        return self.hm.ports_dir / 'gamelist.xml'


class PlatformdArkOS(PlatformArkOS):
    # WOO! :D
    ...


class PlatformAmberELEC(PlatformGCD_PortMaster, PlatformBase):
    MOVE_PM_BASH = True
    ES_NAME = 'emustation'

    def gamelist_file(self):
        return self.hm.ports_dir / 'gamelist.xml'


class PlatformEmuELEC(PlatformGCD_PortMaster, PlatformBase):
    MOVE_PM_BASH = True
    MOVE_PM_BASH_DIR = Path("/emuelec/scripts/")
    ES_NAME = 'emustation'

    def gamelist_file(self):
        return self.hm.scripts_dir / 'gamelist.xml'


class PlatformRetroDECK(PlatformBase):
    MOVE_PM_BASH = False
    ES_NAME = 'show-refresh'
    RD_CONFIG = None
    ROMS_REFRESH_TEXT = _("\n\nIn order to do so:\nMENU -> UTILITIES -> Rescan Rom Directory")

    XML_ELEMENT_MAP = {
        'path': 'path',
        'name': 'name',
        'desc': 'desc',
        'releasedate': 'releasedate',
        'developer': 'developer',
        'publisher': 'publisher',
        'players': 'players',
        'genre': 'genre',
        }

    def __init__(self, hm):
        super().__init__(hm)

        self.XML_ELEMENT_CALLBACK = {
            'image': self.esde_image_copy_majigger,
            }

    def get_rdconfig(self):
        if self.RD_CONFIG is None:
            rdconfig = {}

            rdconfig['rdhome'] = None
            rdconfig['roms_folder'] = None
            rdconfig['ports_folder'] = None

            # XARGON !!!!!!
            rdconfig_file=Path("/var/config/retrodeck/retrodeck.json")
            if not rdconfig_file.is_file():
                rdconfig_file=(Path.home() / ".var/app/net.retrodeck.retrodeck/config/retrodeck/retrodeck.json")

            if rdconfig_file.is_file():
                with open(rdconfig_file, 'r') as fh:
                    rdconfig_data = json_safe_load(fh)

                    if not isinstance(rdconfig_data, dict):
                        logger.error(f"Unable to load the retrodeck.json: {rdconfig_file}.")
                        return None

                    if 'rd_home_path' not in rdconfig_data.get('paths', {}):
                        logger.error(f"Unable to find the rd_home_path value in {rdconfig_file}.")
                        return None

                    rdconfig['rdhome'] = Path(rdconfig_data['paths']['rd_home_path'])

                    if 'roms_path' in rdconfig_data['paths']:
                        rdconfig['roms_folder'] = Path(rdconfig_data['paths']['roms_path'])
                    else:
                        rdconfig['roms_folder'] = rdconfig['rdhome'] / "roms"

                    if 'ports_path' in rdconfig_data['paths']:
                        rdconfig['ports_folder'] = Path(rdconfig_data['paths']['ports_path'])
                    else:
                        rdconfig['ports_folder'] = rdconfig['rdhome'] / "PortMaster"

                self.RD_CONFIG = rdconfig

                logger.info(f"RD_CONFIG: {rdconfig}")

                return self.RD_CONFIG

            rdconfig_file=Path("/var/config/retrodeck/retrodeck.cfg")
            if not rdconfig_file.is_file():
                rdconfig_file=(Path.home() / ".var/app/net.retrodeck.retrodeck/config/retrodeck/retrodeck.cfg")

            with open(rdconfig_file, 'r') as fh:
                for line in fh:
                    line = line.strip()

                    if line.startswith('rdhome='):
                        rdconfig['rdhome'] = Path(line.split('=', 1)[-1])

                    if '_folder=' in line:
                        folder_name, folder_value = line.split('=', 1)
                        rdconfig[folder_name] = Path(folder_value)

            if rdconfig['rdhome'] is None:
                logger.error(f"Unable to find the rdhome variable in {rdconfig_file}.")
                return None

            if rdconfig['roms_folder'] is None:
                rdconfig['roms_folder'] = rdconfig['rdhome'] / "roms"

            if rdconfig['ports_folder'] is None:
                rdconfig['ports_folder'] = rdconfig['rdhome'] / "PortMaster"

            self.RD_CONFIG = rdconfig

            logger.info(f"RD_CONFIG: {rdconfig}")

        return self.RD_CONFIG

    def esde_image_copy_majigger(self, port_script, game_element, image_element):
        rdconfig = self.get_rdconfig()
        if rdconfig is None:
            return None

        IMG_DIR = rdconfig['rdhome'] / 'ES-DE' / 'downloaded_media' / 'portmaster' / 'screenshots'
        # IMG_DIR = rdconfig['rdhome'] / 'downloaded_media' / 'portmaster' / 'miximages'

        IMG_DIR.mkdir(parents=True, exist_ok=True)

        SRC_IMAGE = Path(image_element.text)
        DST_IMAGE = IMG_DIR / (Path(port_script).stem + SRC_IMAGE.suffix)

        logger.info(f"COPY: {SRC_IMAGE} -> {DST_IMAGE}")
        shutil.copy(SRC_IMAGE, DST_IMAGE)

    def gamelist_file(self):
        rdconfig = self.get_rdconfig()
        if rdconfig is None:
            return None

        gamelists_dir = rdconfig['rdhome'] / 'ES-DE' / 'gamelists' / 'portmaster'

        gamelists_dir.mkdir(parents=True, exist_ok=True)

        return gamelists_dir / 'gamelist.xml'

    def first_run(self):
        self.portmaster_install([])

    def portmaster_install(self, bash_files):
        """
        Move files into place.
        """
        super().portmaster_install(bash_files)

        RD_DIR = self.hm.tools_dir / "PortMaster" / "retrodeck"
        PM_DIR = self.hm.tools_dir / "PortMaster"
        SC_DIR = self.hm.scripts_dir

        # ACTIVATE THE RetroDECK CONTROL
        logger.debug(f'Copy {RD_DIR / "control.txt"} -> {PM_DIR / "control.txt"}')
        shutil.copy(RD_DIR / "control.txt", PM_DIR / "control.txt")

        # PEBKAC RD
        logger.debug(f'Move {RD_DIR / "PortMaster.txt"} -> {PM_DIR / "PortMaster.sh"}')
        shutil.copy(RD_DIR / "PortMaster.txt", PM_DIR / "PortMaster.sh")

        logger.debug(f'Move {RD_DIR / "PortMaster.txt"} -> {SC_DIR / "PortMaster.sh"}')
        if (SC_DIR / "PortMaster.sh").is_symlink():
            # XARGONNNNNNNN
            (SC_DIR / "PortMaster.sh").unlink()

        shutil.copy(RD_DIR / "PortMaster.txt", SC_DIR / "PortMaster.sh")

        # Fix perms
        bash_files.append(SC_DIR / "PortMaster.sh")

        TASK_SET = Path(self.hm.tools_dir / "PortMaster" / "tasksetter")
        if TASK_SET.is_file():
            TASK_SET.unlink()

        TASK_SET.touch()


class PlatformmuOS(PlatformBase):
    MOVE_PM_BASH = False
    ES_NAME = "muos"

    XML_ELEMENT_MAP = {
        'image': 'image',
        'desc': 'desc',
        }

    MUOSAPP_PM_MARKER = ".portmaster_was_here.txt"

    def gamelist_file(self):
        return SPECIAL_GAMELIST_CODE

    def gamelist_add(self, gameinfo_file):
        # Xonglebongle: the sound of someone sneezing while trying to pronounce 'jungle' underwater.
        if not gameinfo_file.is_file():
            return

        if not any((
                Path("/opt/graphicsmagick").is_dir(),
                Path("/usr/bin/magick").is_file())):
            return

        INFO_CATALOG = Path("/run/muos/storage/info/catalogue/External - Ports")
        if not INFO_CATALOG.exists():
            INFO_CATALOG = Path("/mnt/mmc/MUOS/info/catalogue/External - Ports")

        INFO_BOX_DIR     = INFO_CATALOG / "box"
        INFO_PREVIEW_DIR = INFO_CATALOG / "preview"
        INFO_TEXT_DIR    = INFO_CATALOG / "text"

        with self.gamelist_backup() as gamelist_xml:
            if gamelist_xml is None:
                return

            gameinfo_tree = ET.parse(gameinfo_file)
            gameinfo_root = gameinfo_tree.getroot()

            for gameinfo_element in gameinfo_tree.findall('game'):
                path_merge = gameinfo_element.find('path').text

                if path_merge.startswith('./'):
                    path_merge = path_merge[2:]

                path_merge = path_merge.rsplit('.', 1)[0]

                for child in gameinfo_element:
                    # Check if the child element is in the predefined list
                    if child.tag not in self.XML_ELEMENT_MAP:
                        continue

                    # logger.warning(f"{child.tag}: {child.text}")

                    if child.tag == 'image':
                        text = child.text

                        if text.startswith('./'):
                            text = text[2:]

                        image_file = self.hm.ports_dir / text
                        if not image_file.is_file():
                            continue

                        target_file = INFO_BOX_DIR / (path_merge + '-pre' + image_file.suffix)
                        logger.debug(f"copying {str(image_file)} to {str(target_file)}")
                        shutil.copy(image_file, target_file)

                        screenshot_file = None
                        if (image_file.parent / 'screenshot.jpg').is_file():
                            screenshot_file = (image_file.parent / 'screenshot.jpg')

                        elif (image_file.parent / 'screenshot.png').is_file():
                            screenshot_file = (image_file.parent / 'screenshot.png')

                        if screenshot_file:
                            target_file = INFO_PREVIEW_DIR / (path_merge + '-pre' + image_file.suffix)
                            logger.debug(f"copying {str(screenshot_file)} to {str(target_file)}")
                            shutil.copy(screenshot_file, target_file)

                    elif child.tag == 'desc':
                        target_file = INFO_TEXT_DIR / (path_merge + '.txt')
                        text = child.text.strip().split('\n', 1)[0].strip()

                        logger.debug(f"creating {str(target_file)}")
                        with open(target_file, 'w') as fh:
                            print(text, file=fh)

            # HAHA THIS IS FUCKED
            self.added_ports.add('GAMELIST UPDATER')

    def first_run(self):
        self.portmaster_install([])

    def port_install(self, port_name, port_info, port_files, fix_perm_files):
        super().port_install(port_name, port_info, port_files, fix_perm_files)

        logger.debug(f"{self.__class__.__name__}: Port Install {port_name}")
        logger.debug(f"--------------------- muOS platform port_install -----------------------------------")

        """
        Install port to application folder if mux_launch.sh exists
        """

        PORT_FOLDER = port_info['files']['port.json'].split('/', 1)[0]

        # Safe default.
        APP_NAME = port_info['name'].rsplit('.', 1)[0]
        for port_file in port_info['files']:
            if port_file.lower().endswith('.sh'):
                # Use the first bash script we find.
                APP_NAME = port_file.rsplit('.', 1)[0]
                break

        MUOSAPP_DIR     = Path("/run/muos/storage/application")
        MUOSAPP_APP_DIR = MUOSAPP_DIR / APP_NAME
        MUX_FILE_PATH   = self.hm.ports_dir / PORT_FOLDER / "mux_launch.txt"

        logger.debug(f"mux app file path being checked: {MUX_FILE_PATH}")
        logger.debug(f"Destination directory: {MUOSAPP_APP_DIR}")
        logger.debug("-" * 20)

        if MUOSAPP_DIR.is_dir() and MUX_FILE_PATH.is_file():
            # File found, proceed with copy operations
            logger.debug(f"Port is an Application: copying launch script to {MUOSAPP_APP_DIR}")
            
            try:
                MUOSAPP_APP_DIR.mkdir(exist_ok=True)
                logger.debug(f"Created destination directory: {MUOSAPP_APP_DIR}")
                shutil.copy2(MUX_FILE_PATH, MUOSAPP_APP_DIR / "mux_launch.sh")
                logger.debug("Copy successful.")

                with (MUOSAPP_APP_DIR / self.MUOSAPP_PM_MARKER).open("w") as fh:
                    fh.write(APP_NAME)

            except OSError as e:
                logger.error(f"Error during file operation: {e}")

        else:
            # mux_launch.sh File not found
            logger.debug(f"port is not an application, no mux_launch.txt")

    def port_uninstall(self, port_name, port_info, port_files):
        super().port_uninstall(port_name, port_info, port_files)

        logger.debug(f"{self.__class__.__name__}: Port Uninstall {port_name}")
        logger.debug(f"--------------------- muOS platform port_uninstall -----------------------------------")

        """
        Remove port application folder if PM_MARKER exists in  `/run/muos/storage/application/{Port Script Name}/`
        """

        PORT_FOLDER = port_info['files']['port.json'].split('/', 1)[0]

        # Safe default.
        APP_NAME = port_info['name'].rsplit('.', 1)[0]
        for port_file in port_info['files']:
            if port_file.lower().endswith('.sh'):
                # Use the first bash script we find.
                APP_NAME = port_file.rsplit('.', 1)[0]
                break

        MUOSAPP_DIR     = Path("/run/muos/storage/application")
        MUOSAPP_APP_DIR = MUOSAPP_DIR / APP_NAME

        logger.debug(f"Destination directory: {MUOSAPP_APP_DIR}")
        logger.debug("-" * 20)

        if MUOSAPP_APP_DIR.is_dir() and (MUOSAPP_APP_DIR / self.MUOSAPP_PM_MARKER).is_file():
            # File found, proceed with copy operations
            logger.debug(f"Port had an Application: removing app directory {MUOSAPP_APP_DIR}")
            
            try:
                shutil.rmtree(MUOSAPP_APP_DIR)

            except OSError as e:
                logger.debug(f"Error during file operation: {e}")

    def portmaster_install(self, bash_files):
        """
        Move files into place.
        """
        super().portmaster_install(bash_files)

        MU_DIR = self.hm.tools_dir / "PortMaster" / "muos"
        PM_DIR = self.hm.tools_dir / "PortMaster"

        # ACTIVATE THE CONTROL
        logger.debug(f'Copy {MU_DIR / "control.txt"} -> {PM_DIR / "control.txt"}')
        shutil.copy(MU_DIR / "control.txt", PM_DIR / "control.txt")

        CONTROL_HACK = Path("/roms/ports/PortMaster/control.txt")
        if not CONTROL_HACK.parent.is_dir():
            CONTROL_HACK.parent.mkdir(parents=True)

        logger.debug(f'Copy {MU_DIR / "control.txt"} -> {CONTROL_HACK}')
        shutil.copy(MU_DIR / "control.txt", CONTROL_HACK)

        # PEBKAC
        logger.debug(f'Move {MU_DIR / "PortMaster.txt"} -> {PM_DIR / "PortMaster.sh"}')
        shutil.copy(MU_DIR / "PortMaster.txt", PM_DIR / "PortMaster.sh")

        bash_files.append(PM_DIR / "PortMaster.sh")

        TASK_SET = Path(self.hm.tools_dir / "PortMaster" / "tasksetter")
        if TASK_SET.is_file():
            TASK_SET.unlink()

        TASK_SET.touch()

class PlatformTrimUI(PlatformBase):
    # TG5050 is Nintendo-layout (bottom = B, right = A): swap A/B and X/Y in the menu only.
    WANT_XBOX_FIX = True
    ES_NAME = "trimui"

    MISPLACED_PORT_DIRS = (
        Path("/mnt/SDCARD/ROMS/PORTS"),
        Path("/mnt/SDCARD/ROMS/Ports"),
        Path("/mnt/SDCARD/ROMS/ports"),
        Path("/mnt/SDCARD/ROMs/PORTS"),
        Path("/mnt/SDCARD/ROMs/Ports"),
        Path("/mnt/SDCARD/ROMs/ports"),
        Path("/mnt/SDCARD/Roms/PORTS"),
        Path("/mnt/SDCARD/Roms/Ports"),
        Path("/mnt/SDCARD/Roms/ports"),
        Path("/mnt/SDCARD/roms/PORTS"),
        Path("/mnt/SDCARD/roms/Ports"),
        Path("/mnt/SDCARD/roms/ports"),
        Path("/mnt/SDCARD/Ports"),
        Path("/mnt/SDCARD/ports"),
        Path("/mnt/SDCARD/userdata/roms/ports"),
        Path("/mnt/union/ROMS/Ports"),
        Path("/mnt/union/ports"),
        Path("/userdata/roms/ports"),
        Path("/roms/ports"),
        )

    XML_ELEMENT_MAP = {
        'image': 'image',
        }

    def loaded(self):
        self.hm.cfg_data.setdefault('trimui-port-mode', 'ports')

        try:
            imported_ports = self._import_misplaced_ports()
            if imported_ports:
                self.hm.load_ports()
            self.do_move_ports()
            if imported_ports:
                (self.hm.tools_dir / "PortMaster" / '.trimui-refresh').touch()
        except Exception:
            logger.exception("Failed to import misplaced TrimUI ports")
            self.hm.callback.message(_("Failed to import misplaced ports. Check the log for details."))
        finally:
            self.hm.callback.progress(None, None, None)

        try:
            self._install_missing_runtimes()
        except Exception:
            logger.exception("Failed to install missing TrimUI runtimes")
            self.hm.callback.message(_("Failed to install missing runtimes. Check the log for details."))
        finally:
            self.hm.callback.progress(None, None, None)

    def first_run(self):
        self.portmaster_install([])

    def portmaster_install(self, bash_files):
        """
        Move files into place.
        """
        super().portmaster_install(bash_files)

        TU_DIR = self.hm.tools_dir / "PortMaster" / "trimui"
        PM_DIR = self.hm.tools_dir / "PortMaster"

        # ACTIVATE THE CONTROL
        logger.debug(f'Copy {TU_DIR / "control.txt"} -> {PM_DIR / "control.txt"}')
        shutil.copy(TU_DIR / "control.txt", PM_DIR / "control.txt")

        CONTROL_HACK = Path("/roms/ports/PortMaster/control.txt")
        if not CONTROL_HACK.parent.is_dir():
            CONTROL_HACK.parent.mkdir(parents=True)

        logger.debug(f'Copy {TU_DIR / "control.txt"} -> {CONTROL_HACK}')
        shutil.copy(TU_DIR / "control.txt", CONTROL_HACK)
        
        RA_HACK = Path("/usr/bin/retroarch")
        if not RA_HACK.parent.is_dir():
            RA_HACK.parent.mkdir(parents=True)

        logger.debug(f'Copy {TU_DIR / "retroarch"} -> {RA_HACK}')
        shutil.copy(TU_DIR / "retroarch", RA_HACK)

        # PEBKAC
        logger.debug(f'Move {TU_DIR / "PortMaster.txt"} -> {self.hm.tools_dir / "launch.sh"}')
        shutil.copy(TU_DIR / "PortMaster.txt", self.hm.tools_dir / "launch.sh")

        bash_files.append(self.hm.tools_dir / "launch.sh")

        TASK_SET = Path(PM_DIR / "tasksetter")
        if TASK_SET.is_file():
            TASK_SET.unlink()

        TASK_SET.touch()

    def port_install(self, port_name, port_info, port_files, fix_perm_files):
        super().port_install(port_name, port_info, port_files, fix_perm_files)

        ## Gets called when a port is installed.
        # logger.debug(f"{port_name}: {port_files}")

        scripts_dir = '/'.join(self.hm.scripts_dir.parts)
        scripts_dir_parts = len(self.hm.scripts_dir.parts)

        for port_file in port_files:
            if not port_file.name.lower().endswith('.sh'):
                continue

            if len(port_file.parts) != (scripts_dir_parts+1):
                logger.debug(f"{len(port_file.parts)} != {(scripts_dir_parts+1)}")
                continue

            if scripts_dir != '/'.join(port_file.parts[:scripts_dir_parts]):
                logger.debug(f"{scripts_dir} != {str(port_file)}")
                continue

            self.add_port_script(port_file)
            # I should add to fix_perm_files, but fucking TrimUI... i doubt it is using ext4. :D

    def port_uninstall(self, port_name, port_info, port_files):
        super().port_uninstall(port_name, port_info, port_files)
        # logger.debug(f"{port_name}: {port_files}")

        for port_file in port_files:
            if port_file.endswith('.sh'):
                self.remove_port_script(self.hm.scripts_dir / port_file)

    def add_port_script(self, port_script):
        ROM_SCRIPT_DIR = Path("/mnt/SDCARD/Roms/PORTS")
        PORT_DIR       = Path("/mnt/SDCARD/Ports")

        port_mode = self.hm.cfg_data.get('trimui-port-mode', 'roms')

        if port_mode == 'roms':
            target_file = ROM_SCRIPT_DIR / (port_script.name)
            if not target_file.exists() or not os.path.samefile(port_script, target_file):
                logger.debug(f"Copying {str(port_script)} to {str(target_file)}")
                shutil.copy(port_script, target_file)
            else:
                logger.debug(f"Skipping copy of {str(port_script)} to {str(target_file)} as they are the same file")

        elif port_mode == 'ports':
            self._write_port_config(PORT_DIR, port_script)

    def _write_port_config(
            self, port_dir, port_script, title=None, description=None,
            image_file=None, background_file=None):
        new_port_dir = port_dir / f"portmaster-{name_cleaner(port_script.stem)}"
        new_port_dir.mkdir(0o755, parents=True, exist_ok=True)

        icon_name = ''
        if image_file is not None and image_file.is_file():
            target_file = new_port_dir / ("icon-pre" + image_file.suffix.lower())
            logger.debug(f"Copying {str(image_file)} to {str(target_file)}")
            shutil.copy2(image_file, target_file)
            if image_file.suffix.lower() in ('.jpg', '.png'):
                icon_name = 'icon.png'
            else:
                icon_name = target_file.name

        background_name = ''
        if background_file is not None and background_file.is_file():
            background_name = self._write_port_background(
                new_port_dir, background_file)

        config = {
            'package': new_port_dir.name.lower(),
            'label': title or port_script.stem,
            'icontop': icon_name,
            'icon': '',
            'background': background_name,
            'themecolor': '61A8DD',
            ## A-PEH ESC-A-PEH
            'launch': str(port_script).replace(' ', '\\ '),
            'description': description or 'A Port',
            }

        config_file = new_port_dir / 'config.json'
        logger.debug(f"Creating {str(config_file)}")
        with config_file.open('w', encoding='utf-8') as fh:
            json.dump(config, fh, ensure_ascii=False, indent=4)
            fh.write('\n')

    def _write_port_background(self, port_dir, background_file):
        image_tool = Path("/mnt/SDCARD/System/bin/gm")
        dimmed_file = port_dir / 'background.png'

        if image_tool.is_file():
            try:
                result = subprocess.run(
                    [
                        str(image_tool), 'convert', str(background_file),
                        '-fill', 'black', '-colorize', '55%',
                        str(dimmed_file),
                        ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=30,
                    )
                if result.returncode == 0 and dimmed_file.is_file():
                    logger.debug(f"Created dimmed background {str(dimmed_file)}")
                    return dimmed_file.name

                logger.warning(
                    f"Unable to dim {background_file}: gm exited with {result.returncode}")
            except Exception as e:
                logger.warning(f"Unable to dim {background_file}: {e}")

        fallback_file = port_dir / ("background" + background_file.suffix.lower())
        try:
            logger.debug(f"Copying {str(background_file)} to {str(fallback_file)}")
            shutil.copy2(background_file, fallback_file)
            return fallback_file.name
        except Exception as e:
            logger.warning(f"Unable to copy background {background_file}: {e}")
            return ''

    def remove_port_script(self, port_script):
        ROM_SCRIPT_DIR = Path("/mnt/SDCARD/Roms/PORTS")
        PORT_DIR       = Path("/mnt/SDCARD/Ports")

        rom_script = (ROM_SCRIPT_DIR / port_script.name)
        if rom_script.is_file():
            logger.info(f"Removing: {str(rom_script)}")
            rom_script.unlink()

        port_dir = (PORT_DIR / f"portmaster-{name_cleaner(port_script.stem)}")
        if port_dir.is_dir():
            logger.info(f"Removing: {str(port_dir)}")
            shutil.rmtree(port_dir)

    def _import_misplaced_ports(self, source_dirs=None):
        target_dir = self.hm.ports_dir
        if source_dirs is None:
            source_dirs = self.MISPLACED_PORT_DIRS
        source_dirs = tuple(Path(source_dir) for source_dir in source_dirs)
        imported_ports = False
        processed_items = set()

        for source_dir in source_dirs:
            if not source_dir.is_dir():
                continue

            try:
                if target_dir.is_dir() and os.path.samefile(source_dir, target_dir):
                    continue
            except OSError:
                pass

            for port_dir in list(source_dir.iterdir()):
                if not port_dir.is_dir() or port_dir.name.startswith('portmaster-'):
                    continue

                port_info_file = port_dir / 'port.json'
                gameinfo_file = port_dir / 'gameinfo.xml'
                if not port_info_file.is_file() and not gameinfo_file.is_file():
                    continue

                bundle_items = self._misplaced_port_items(
                    source_dirs,
                    source_dir,
                    port_dir,
                    port_info_file,
                    gameinfo_file)

                pending_items = []
                for source_item, relative_item in bundle_items:
                    source_key = str(source_item)
                    if source_key in processed_items or not source_item.exists():
                        continue
                    processed_items.add(source_key)
                    pending_items.append((source_item, relative_item))

                if not pending_items:
                    continue

                self.hm.callback.message(
                    _("Importing misplaced port {port_name}.").format(
                        port_name=port_dir.name))

                try:
                    self._copy_misplaced_bundle(
                        pending_items,
                        target_dir,
                        port_dir.name)
                    cleanup_failures = self._remove_imported_sources(pending_items)
                    imported_ports = True
                    if cleanup_failures:
                        self.hm.callback.message(
                            _("Imported {port_name}, but some source files could not be removed.").format(
                                port_name=port_dir.name))
                    else:
                        self.hm.callback.message(
                            _("Finished importing {port_name}.").format(
                                port_name=port_dir.name))
                except Exception as e:
                    logger.exception(f"Failed to import misplaced port {port_dir.name}: {e}")
                    self.hm.callback.message(
                        _("Failed to import {port_name}; source files were kept.").format(
                            port_name=port_dir.name))
                finally:
                    self.hm.callback.progress(None, None, None)

        return imported_ports

    def _copy_misplaced_bundle(self, bundle_items, target_dir, port_name):
        directories = []
        files = []
        planned_files = set()

        for source_item, relative_item in bundle_items:
            target_item = target_dir / relative_item

            if source_item.is_dir():
                directories.append(target_item)
                for child_item in source_item.rglob('*'):
                    child_target = target_item / child_item.relative_to(source_item)
                    if child_item.is_dir():
                        directories.append(child_target)
                    elif child_item.is_file() and str(child_item) not in planned_files:
                        planned_files.add(str(child_item))
                        files.append((child_item, child_target))
            elif source_item.is_file() and str(source_item) not in planned_files:
                planned_files.add(str(source_item))
                files.append((source_item, target_item))

        for target_directory in directories:
            target_directory.mkdir(0o755, parents=True, exist_ok=True)

        total_size = sum(source_file.stat().st_size for source_file, _ in files)
        progress_total = max(total_size, 1)
        copied_size = 0
        self.hm.callback.progress(
            _("Importing {port_name}").format(port_name=port_name),
            copied_size,
            progress_total,
            'data')

        for source_file, target_file in files:
            target_file.parent.mkdir(0o755, parents=True, exist_ok=True)
            self.hm.callback.message(f"- {target_file.relative_to(target_dir)}")

            with source_file.open('rb') as source_fh:
                with target_file.open('wb') as target_fh:
                    for data in iter(lambda: source_fh.read(1024 * 1024), b''):
                        target_fh.write(data)
                        copied_size += len(data)
                        self.hm.callback.progress(
                            _("Importing {port_name}").format(port_name=port_name),
                            copied_size,
                            progress_total,
                            'data')

            try:
                shutil.copystat(source_file, target_file)
            except OSError as e:
                logger.debug(f"Unable to preserve metadata for {target_file}: {e}")

            logger.info(f"Imported misplaced port file: {source_file} -> {target_file}")

        if total_size == 0:
            self.hm.callback.progress(
                _("Importing {port_name}").format(port_name=port_name),
                progress_total,
                progress_total,
                'data')

    def _remove_imported_sources(self, bundle_items):
        failures = []
        for source_item, _ in sorted(
                bundle_items,
                key=lambda item: len(item[0].parts),
                reverse=True):
            try:
                if source_item.is_dir():
                    shutil.rmtree(source_item)
                elif source_item.exists():
                    source_item.unlink()

                logger.info(f"Removed imported source item: {source_item}")
            except Exception as e:
                failures.append(source_item)
                logger.error(f"Unable to remove imported source item {source_item}: {e}")

        return failures

    def _misplaced_port_items(
            self, source_dirs, source_dir, port_dir,
            port_info_file, gameinfo_file):
        bundle_items = {port_dir: port_dir.relative_to(source_dir)}
        declared_items = []

        if port_info_file.is_file():
            try:
                with port_info_file.open('r', encoding='utf-8') as fh:
                    port_info = json.load(fh)
                declared_items.extend(port_info.get('items') or [])
            except (OSError, TypeError, ValueError) as e:
                logger.warning(f"Unable to read {port_info_file}: {e}")

        if gameinfo_file.is_file():
            try:
                gameinfo_tree = ET.parse(gameinfo_file)
                declared_items.extend(
                    element.text for element in gameinfo_tree.findall('game/path')
                    if element.text)
            except (ImportError, ET.ParseError, OSError):
                try:
                    xml_content = gameinfo_file.read_text(encoding='utf-8')
                    declared_items.extend(
                        re.findall(r'<path>(.*?)</path>', xml_content, re.DOTALL))
                except OSError as e:
                    logger.warning(f"Unable to read {gameinfo_file}: {e}")

        for item in declared_items:
            item_path = Path(str(item).strip().rstrip('/\\'))
            if not item_path.parts or item_path.is_absolute() or '..' in item_path.parts:
                logger.warning(f"Skipping unsafe misplaced port path: {item}")
                continue

            if item_path.parts[0] == '.':
                item_path = Path(*item_path.parts[1:])
            if not item_path.parts:
                continue

            search_dirs = (source_dir,) + tuple(
                candidate_dir for candidate_dir in source_dirs
                if candidate_dir != source_dir)
            for candidate_dir in search_dirs:
                source_item = candidate_dir / item_path
                if source_item.exists():
                    bundle_items[source_item] = item_path
                    break

        return sorted(
            bundle_items.items(),
            key=lambda item: (item[0].is_dir(), str(item[0])))

    def _install_missing_runtimes(self):
        runtimes = set()
        port_info_files = list(self.hm.ports_dir.glob('*/port.json'))
        port_info_files.extend(self.hm.ports_dir.glob('*/*.port.json'))

        for port_info_file in port_info_files:
            try:
                with port_info_file.open('r', encoding='utf-8') as fh:
                    port_info = json.load(fh)
            except (OSError, TypeError, ValueError) as e:
                logger.warning(f"Unable to read runtime info from {port_info_file}: {e}")
                continue

            port_attr = port_info.get('attr') or {}
            if not isinstance(port_attr, dict):
                logger.warning(f"Invalid runtime attributes in {port_info_file}")
                continue

            port_runtimes = port_attr.get('runtime') or []
            if isinstance(port_runtimes, str):
                port_runtimes = [port_runtimes]

            for runtime in port_runtimes:
                if not isinstance(runtime, str) or '/' in runtime:
                    logger.warning(f"Skipping invalid runtime in {port_info_file}: {runtime}")
                    continue

                if not runtime.endswith('.squashfs'):
                    runtime += '.squashfs'
                runtimes.add(runtime)

        for runtime in sorted(runtimes):
            runtime_file = self.hm.libs_dir / runtime
            if runtime_file.is_file():
                self.hm.callback.message(
                    _("Runtime already installed: {runtime}.").format(
                        runtime=runtime_nicename(runtime)))
                continue

            if self.hm.config.get('offline', False):
                self.hm.callback.message(
                    _("Skipping missing runtime {runtime}: offline; will retry next time.").format(
                        runtime=runtime_nicename(runtime)))
                continue

            self.hm.callback.message(
                _("Installing missing runtime {runtime}.").format(
                    runtime=runtime_nicename(runtime)))
            result = self.hm.check_runtime(runtime, in_install=True)
            self.hm.callback.progress(None, None, None)

            if result == 0 and runtime_file.is_file():
                self.hm.callback.message(
                    _("Finished installing runtime {runtime}.").format(
                        runtime=runtime_nicename(runtime)))
            else:
                self.hm.callback.message(
                    _("Failed to install runtime {runtime}; will retry next time.").format(
                        runtime=runtime_nicename(runtime)))

    def do_move_ports(self):
        port_mode = self.hm.cfg_data.get('trimui-port-mode', 'roms')

        ROM_IMAGE_DIR  = Path("/mnt/SDCARD/Imgs/PORTS")
        ROM_SCRIPT_DIR = Path("/mnt/SDCARD/Roms/PORTS")
        PORT_DIR       = Path("/mnt/SDCARD/Ports")

        if port_mode == 'roms':
            ## Delete port apps.
            for port_dir in PORT_DIR.glob('portmaster-*'):
                if not port_dir.is_dir():
                    continue

                shutil.rmtree(port_dir)

        elif port_mode == 'ports':
            ## Delete ports scripts.
            for port_file in ROM_SCRIPT_DIR.glob('*.sh'):
                if not port_file.is_file():
                    continue

                port_file.unlink()

        for port_script in self.hm.ports_dir.iterdir():
            # Do scripts
            if not port_script.is_file() or port_script.suffix.lower() != '.sh':
                continue

            self.add_port_script(port_script)

        for port_dir in self.hm.ports_dir.iterdir():
            # Fill it out with gameinfo if available.
            if not port_dir.is_dir():
                continue

            gameinfo_file = port_dir / 'gameinfo.xml'

            if not gameinfo_file.is_file():
                continue

            self.gamelist_add(gameinfo_file)

    def gamelist_file(self):
        return SPECIAL_GAMELIST_CODE

    def _load_port_info(self, gameinfo_file):
        port_info_file = gameinfo_file.parent / 'port.json'
        if not port_info_file.is_file():
            return {}

        try:
            with port_info_file.open('r', encoding='utf-8') as fh:
                port_info = json.load(fh)
            if isinstance(port_info, dict):
                return port_info
        except (OSError, TypeError, ValueError) as e:
            logger.warning(f"Unable to read {port_info_file}: {e}")

        return {}

    def _port_asset(self, gameinfo_file, asset_path):
        if not asset_path:
            return None

        item_path = Path(str(asset_path).strip().rstrip('/\\'))
        if not item_path.parts or item_path.is_absolute() or '..' in item_path.parts:
            logger.warning(f"Skipping unsafe TrimUI asset path: {asset_path}")
            return None

        if item_path.parts[0] == '.':
            item_path = Path(*item_path.parts[1:])
        if not item_path.parts:
            return None

        for base_dir in (self.hm.ports_dir, gameinfo_file.parent):
            asset_file = base_dir / item_path
            if asset_file.is_file():
                return asset_file

        logger.debug(f"Cant find asset file {asset_path}")
        return None

    def gamelist_add(self, gameinfo_file):
        if not gameinfo_file.is_file():
            logger.error(f"gamelist_add: gameinfo_file not found: {gameinfo_file}")
            return

        port_mode = self.hm.cfg_data.get('trimui-port-mode', 'roms')
        logger.info(f"gamelist_add: port_mode={port_mode}, gameinfo={gameinfo_file}")

        ROM_IMAGE_DIR  = Path("/mnt/SDCARD/Imgs/PORTS")
        ROM_SCRIPT_DIR = Path("/mnt/SDCARD/Roms/PORTS")
        PORT_DIR       = Path("/mnt/SDCARD/Ports")

        self.added_ports.add('GAMELIST UPDATER')
        port_info = self._load_port_info(gameinfo_file)
        port_attr = port_info.get('attr') or {}
        if not isinstance(port_attr, dict):
            port_attr = {}
        image_info = port_attr.get('image') or {}
        if not isinstance(image_info, dict):
            image_info = {}

        with self.gamelist_backup() as gamelist_xml:
            if gamelist_xml is None:
                logger.error("gamelist_add: gamelist_backup returned None")
                return

            logger.debug(f"Parsing: {gameinfo_file}")

            try:
                gameinfo_tree = ET.parse(gameinfo_file)
                gameinfo_root = gameinfo_tree.getroot()
                games_list = gameinfo_tree.findall('game')
                logger.info(f"Parsed XML with standard parser. Found {len(games_list)} <game> entries.")
            except (ImportError, ET.ParseError) as e:
                logger.warning(f"Standard XML parser unavailable ({e}). Switching to regex fallback.")
                # Fallback stok TSPS
                import re
                with open(gameinfo_file, 'r', encoding='utf-8') as f:
                    xml_content = f.read()

                game_blocks = re.findall(r'<game>(.*?)</game>', xml_content, re.DOTALL)
                games_list = []
                for block in game_blocks:
                    values = {}
                    for tag in ('path', 'name', 'desc', 'image'):
                        value_match = re.search(
                            rf'<{tag}>(.*?)</{tag}>', block, re.DOTALL)
                        values[tag] = value_match.group(1) if value_match else None

                    # Создаём объект-заглушку, полностью совместимый с ET.Element.find()
                    class _MockGameElement:
                        def __init__(self, element_values):
                            self._values = {
                                key: value.strip() if value else None
                                for key, value in element_values.items()
                                }

                        def find(self, tag):
                            value = self._values.get(tag)
                            if value is None:
                                return None
                            # Возвращаем объект с атрибутом .text, как у ET.Element
                            return type('ETText', (), {'text': value})()

                    games_list.append(_MockGameElement(values))

            for gameinfo_element in games_list:
                port_path = gameinfo_element.find('path')
                if port_path is None or not port_path.text:
                    logger.debug(f"Cant find path tag in {gameinfo_file}")
                    continue
                port_script = port_path.text.strip()

                port_script_file = self.hm.scripts_dir / port_script

                if not port_script_file.is_file():

                    if self.hm.scripts_dir.exists():
                        logger.debug(f"     Contents of scripts_dir: {list(self.hm.scripts_dir.iterdir())[:10]}") 

                    alt_path = Path(port_script)
                    if alt_path.is_absolute() and alt_path.is_file():
                        logger.info(f"Found script at absolute path: {alt_path}")
                        port_script_file = alt_path
                    else:
                        continue

                if port_script.startswith('./'):
                    port_script = port_script[2:]
                    logger.debug(f"  Stripped './' prefix: '{port_script}'")

                port_title = gameinfo_element.find('name')
                if port_title is None:
                    logger.debug(f"Cant find name tag for {port_script}")
                    port_title = port_attr.get('title') or port_script_file.stem
                else:
                    port_title = port_title.text.strip()
                    logger.debug(f"  Port title: '{port_title}'")

                port_description = gameinfo_element.find('desc')
                if port_description is None or not port_description.text:
                    port_description = port_attr.get('desc') or 'A Port'
                else:
                    port_description = port_description.text.strip()

                port_image = gameinfo_element.find('image')
                port_image = port_image.text.strip() if port_image is not None else None

                covers = image_info.get('covers') or []
                if isinstance(covers, str):
                    covers = [covers]
                if not port_image and covers:
                    port_image = covers[0]

                image_file = self._port_asset(gameinfo_file, port_image)
                background_file = self._port_asset(
                    gameinfo_file,
                    image_info.get('screenshot') or image_info.get('thumbnail'))

                logger.debug(f"  Final image_file: {image_file}")
                logger.debug(f"  port_mode: {port_mode}")

                # === Копирование в зависимости от режима ===
                if port_mode == 'roms':
                    
                    if image_file is not None:
                        target_file = ROM_IMAGE_DIR / (port_script_file.stem + "-pre" + image_file.suffix)
                        
                        if not ROM_IMAGE_DIR.exists():
                            logger.warning(f"  ROM_IMAGE_DIR does not exist, attempting to create: {ROM_IMAGE_DIR}")
                            try:
                                ROM_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
                                logger.info(f"   Created directory: {ROM_IMAGE_DIR}")
                            except Exception as e:
                                logger.error(f"   Failed to create ROM_IMAGE_DIR: {e}")
                        
                        try:
                            shutil.copy(image_file, target_file)
                            logger.info(f"   Image copied successfully: {target_file}")
                        except PermissionError as e:
                            logger.error(f"   Permission denied copying image: {e}")
                        except Exception as e:
                            logger.error(f"   Failed to copy image: {type(e).__name__}: {e}")
                    else:
                        logger.warning(f"   Skipping image copy: image_file is None")

                    target_file = ROM_SCRIPT_DIR / (port_script_file.name)
                    logger.debug(f"   Script copy: src={port_script_file}, dst={target_file}")
                    
                    if not ROM_SCRIPT_DIR.exists():
                        try:
                            ROM_SCRIPT_DIR.mkdir(parents=True, exist_ok=True)
                            logger.info(f"   Created directory: {ROM_SCRIPT_DIR}")
                        except Exception as e:
                            logger.error(f"   Failed to create ROM_SCRIPT_DIR: {e}")
                    
                    try:
                        shutil.copy(port_script_file, target_file)
                        logger.info(f"   Script copied successfully: {target_file}")
                    except Exception as e:
                        logger.error(f"   Failed to copy script: {type(e).__name__}: {e}")

                elif port_mode == 'ports':
                    self._write_port_config(
                        PORT_DIR,
                        port_script_file,
                        title=port_title,
                        description=port_description,
                        image_file=image_file,
                        background_file=background_file)


class PlatformMiyoo(PlatformBase):
    WANT_XBOX_FIX = True

    def first_run(self):
        self.portmaster_install([])

    def portmaster_install(self, bash_files):
        """
        Move files into place.
        """
        super().portmaster_install(bash_files)

        MY_DIR = self.hm.tools_dir / "PortMaster" / "miyoo"
        PM_DIR = self.hm.tools_dir / "PortMaster"

        # ACTIVATE THE CONTROL
        logger.debug(f'Copy {MY_DIR / "control.txt"} -> {PM_DIR / "control.txt"}')
        shutil.copy(MY_DIR / "control.txt", PM_DIR / "control.txt")

        # ACTIVATE THE PORTMASTER
        logger.debug(f'Copy {MY_DIR / "PortMaster.txt"} -> {PM_DIR / "PortMaster.sh"}')
        shutil.copy(MY_DIR / "PortMaster.txt", PM_DIR / "PortMaster.sh")

        bash_files.append(PM_DIR / "PortMaster.sh")

        # CONTROL HACK
        CONTROL_HACK = Path("/root/.local/share/PortMaster/control.txt")
        if not CONTROL_HACK.parent.is_dir():
            CONTROL_HACK.parent.mkdir(parents=True)

        logger.debug(f'Copy {MY_DIR / "control.txt"} -> {CONTROL_HACK}')
        shutil.copy(MY_DIR / "control.txt", CONTROL_HACK)


class PlatformTesting(PlatformBase):
    WANT_XBOX_FIX = False
    WANT_SWAP_BUTTONS = False

    def gamelist_file(self):
        return self.hm.scripts_dir / 'gamelist.xml'


HM_PLATFORMS = {
    'arkos':     PlatformArkOS,
    'darkos':    PlatformdArkOS,
    'amberelec': PlatformAmberELEC,
    'emuelec':   PlatformEmuELEC,
    'unofficialos': PlatformUOS,
    'jelos':     PlatformJELOS,
    'rocknix':   PlatformROCKNIX,
    'batocera':  PlatformBatocera,
    'reglinux':  PlatformREGLinux,
    'knulli':    PlatformKnulli,
    'muos':      PlatformmuOS,
    'miyoo':     PlatformMiyoo,
    'trimui':    PlatformTrimUI,
    'retrodeck': PlatformRetroDECK,
    'darwin':    PlatformTesting,
    'default':   PlatformBase,
    # 'default': PlatformAmberELEC,
    }


__all__ = (
    'PlatformBase',
    'HM_PLATFORMS',
    )
