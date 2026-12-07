"""Initialize absent TG5050 internal settings from an extracted SD package."""
from pathlib import Path
import json,os,sys,shutil,time,subprocess,tempfile,stat,fcntl
SD=Path('/mnt/SDCARD');UDISK=Path('/mnt/UDISK');HERE=SD/'System/.defaults'
def atomic_write(target,data,mode=0o600):
 target.parent.mkdir(parents=True,exist_ok=True)
 fd,name=tempfile.mkstemp(prefix='.'+target.name+'.',dir=target.parent)
 try:
  with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno());os.fchmod(f.fileno(),mode)
  os.replace(name,target)
 finally:
  if os.path.exists(name):os.unlink(name)

def atomic_copy(source,target,mode=None):
 atomic_write(target,source.read_bytes(),stat.S_IMODE(source.stat().st_mode) if mode is None else mode)

def install_temperature_widget():
 source=SD/'System/tools/temperature-widget.sh'
 widget=Path('/usr/trimui/osd/widgets/static_temperature')
 if not source.is_file() or not widget.is_dir():return
 target=widget/'refresh.sh'
 if target.exists() and target.read_bytes()==source.read_bytes():return
 backup=UDISK/'.tg5050-setup/backups/temperature-refresh.sh'
 if target.exists() and not backup.exists():atomic_copy(target,backup,0o600)
 atomic_copy(source,target,0o755)
 config=widget/'config.json'
 try:
  data=json.loads(config.read_text());data['label']='CPU temperature'
  atomic_write(config,(json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode(),0o644)
 except (FileNotFoundError,ValueError):pass

def seed_files():
 seeds=HERE/'internal'
 for p in seeds.rglob('*') if seeds.exists() else []:
  if p.is_file():
   target=UDISK/p.relative_to(seeds)
   if not target.exists():atomic_copy(p,target)
 for key in ['GameScraper','GameFinder','GameFinder/scraper_support']:
  app=SD/'Apps'/key;default=app/'.defaults/settings.json';target=app/'.data/settings.json'
  if default.exists() and not target.exists():atomic_copy(default,target,0o600)
 return True

def initialize_swap():
 # New devices get the reference preset; existing swap is never resized on boot.
 if not os.path.ismount(UDISK):return 'waiting-for-udisk'
 sys.path.insert(0,str(SD/'Apps/DeviceTools'))
 from manager import SwapManager
 m=SwapManager();m.data.mkdir(parents=True,exist_ok=True)
 if not m.path.exists():
  if shutil.disk_usage(UDISK).free<640*1048576:return 'insufficient-space'
  m.resize(512)
  m.toggle(True)
  return 'created-512mb-enabled'
 policy=m.data/'enabled'
 if not policy.exists():policy.write_text('1\n' if m.status()['enabled'] else '0\n')
 return 'existing-swap-preserved'

def main():
 if not os.path.ismount(UDISK):return
 journal=HERE/'.restore-journal'
 if journal.exists():
  sys.path.insert(0,str(SD/'Apps/DeviceTools'))
  from defaults import recover
  with open('/tmp/tg5050-defaults.lock','w') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX);recover(journal)
 seed_files()
 install_temperature_widget()
 record=UDISK/'.tg5050-setup/setup.json';record.parent.mkdir(parents=True,exist_ok=True)
 try:state=json.loads(record.read_text())
 except (FileNotFoundError,ValueError):state={}
 if not isinstance(state,dict):state={}
 # USB helper belongs to stock firmware. Apply once per package version.
 usb=SD/'usb_storage';target=Path('/usr/trimui/apps/usb_storage')
 if (usb/'sd_usb.py').exists() and target.parent.exists() and state.get('usb_package_version')!='2026-11-12':
  target.mkdir(parents=True,exist_ok=True)
  for p in usb.iterdir():
   if p.is_file() and not p.name.startswith('.'):atomic_copy(p,target/p.name)
  for name in ['launch.sh','usb_storage']:os.chmod(target/name,0o755)
  state['usb_package_version']='2026-11-12'
 if state.get('theme_initialized') is not True:
  theme=str(SD/'Themes/Basic - Black & Red')+'/'
  helper=Path('/usr/trimui/bin/systemval')
  if helper.exists():subprocess.run([str(helper),'theme',theme],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
  settings=UDISK/'system.json'
  try:menu=json.loads(settings.read_text())
  except (FileNotFoundError,ValueError):menu={}
  menu['theme']=theme;atomic_write(settings,(json.dumps(menu,indent=2)+'\n').encode(),0o644)
  state['theme_initialized']=True
 if state.get('swap_setup') not in ['created-512mb-enabled','existing-swap-preserved']:
  try:state['swap_setup']=initialize_swap()
  except Exception as e:state['swap_setup']='not-initialized';state['swap_setup_error']=type(e).__name__
 state['package_version']='2026-11-12';state['reference_swap_mb']=512
 atomic_write(record,(json.dumps(state,indent=2)+'\n').encode(),0o600);os.sync()
if __name__=='__main__':main()
