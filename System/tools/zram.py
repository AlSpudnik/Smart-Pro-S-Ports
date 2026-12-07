#!/usr/bin/env python3
"""Demand-allocated compressed swap; the existing UDISK swap remains fallback."""
from pathlib import Path
import fcntl,hashlib,json,os,re,subprocess,sys
SD=Path('/mnt/SDCARD');SYS=Path('/sys');PROC=Path('/proc');TMP=Path('/tmp')
ORDER=[('lzo_compress','lzo_compress'),('lzo','lzo'),('lzo-rle','lzo_rle'),('zsmalloc','zsmalloc'),('zram','zram')]

def command(*args):
 p=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=90)
 if p.returncode:raise RuntimeError((p.stderr or p.stdout).strip()[:200] or 'Operation failed: '+args[0])
 return p.stdout

def atomic(path,data):
 import tempfile
 fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
 try:
  with os.fdopen(fd,'w') as f:f.write(json.dumps(data));f.flush();os.fsync(f.fileno());os.fchmod(f.fileno(),0o600)
  os.replace(name,path)
 finally:
  if os.path.exists(name):os.unlink(name)

def config():
 data=json.loads((SD/'System/etc/zram.json').read_text())
 if type(data.get('enabled')) is not bool:raise RuntimeError('Invalid ZRAM enabled setting')
 for key,low,high in [('size_mb',128,512),('priority',1,32767),('swappiness',0,200)]:
  if type(data.get(key)) is not int or not low<=data[key]<=high:raise RuntimeError('Invalid ZRAM '+key)
 if data.get('compressor') not in ['lzo-rle','lzo','lz4']:raise RuntimeError('Invalid ZRAM compressor')
 return data

def swaps():
 rows=[]
 for line in (PROC/'swaps').read_text().splitlines()[1:]:
  p=line.split()
  if len(p)>=5:rows.append({'path':p[0],'size_kb':int(p[2]),'used_kb':int(p[3]),'priority':int(p[4])})
 return rows

def status():
 active=next((r for r in swaps() if r['path']=='/dev/zram0'),None);mm=[]
 try:mm=list(map(int,(SYS/'block/zram0/mm_stat').read_text().split()))
 except (OSError,ValueError):pass
 return {'enabled':bool(active),'size_mb':round((active or {}).get('size_kb',0)/1024,1),'used_mb':round((active or {}).get('used_kb',0)/1024,1),'ram_mb':round(mm[2]/1048576,2) if len(mm)>2 else 0,'priority':(active or {}).get('priority'),'swappiness':int((PROC/'sys/vm/swappiness').read_text()),'disk_swap':next((r for r in swaps() if r['path']=='/mnt/UDISK/swapfile'),None)}

def loaded():return {line.split()[0] for line in (PROC/'modules').read_text().splitlines()}

def verify_modules(folder):
 if os.uname().machine!='aarch64':raise RuntimeError('ZRAM modules require ARM64')
 rows=json.loads((folder/'manifest.json').read_text());index={r['module']:r for r in rows}
 expected=os.uname().release+' SMP preempt mod_unload aarch64'
 for filename,name in ORDER:
  p=folder/(filename+'.ko');data=p.read_bytes();row=index[filename]
  if hashlib.sha256(data).hexdigest()!=row['sha256']:raise RuntimeError('ZRAM module checksum failed: '+filename)
  magic=re.search(rb'vermagic=([^\0]+)',data)
  if not magic or magic[1].decode()!=expected:raise RuntimeError('ZRAM module kernel version mismatch')


def start():
 cfg=config()
 if not cfg['enabled']:return status()
 active=next((r for r in swaps() if r['path']=='/dev/zram0'),None)
 if active:
  if abs(active['size_kb']/1024-cfg['size_mb'])>1 or active['priority']!=cfg['priority']:raise RuntimeError('Existing ZRAM configuration kept; close games before changing it.')
  (PROC/'sys/vm/swappiness').write_text(str(cfg['swappiness'])+'\n');return status()
 folder=SD/'System/lib/zram'/os.uname().release
 verify_modules(folder)
 state_path=TMP/'tg5050-zram-state.json';state={'previous_swappiness':int((PROC/'sys/vm/swappiness').read_text()),'loaded':[]}
 # An existing device's previous state belongs to another manager; leave it intact.
 device=SYS/'block/zram0'
 if device.exists() and int((device/'disksize').read_text())!=0:raise RuntimeError('Existing inactive ZRAM device kept unchanged')
 try:
  names=loaded()
  for filename,name in ORDER:
   if name not in names:
    command('insmod',str(folder/(filename+'.ko')));state['loaded'].append(name)
  device=SYS/'block/zram0'
  algorithms=(device/'comp_algorithm').read_text().replace('[','').replace(']','').split()
  if cfg['compressor'] not in algorithms:raise RuntimeError('Requested ZRAM compressor is unavailable')
  (device/'comp_algorithm').write_text(cfg['compressor']+'\n')
  # No physical reservation, prefill or artificial RAM limit that could reject
  # incompressible pages before the logical device fills and disk fallback is used.
  if (device/'mem_limit').exists():(device/'mem_limit').write_text('0\n')
  (device/'disksize').write_text(str(cfg['size_mb']*1048576)+'\n')
  command('mkswap','/dev/zram0');command('swapon','-p',str(cfg['priority']),'/dev/zram0')
  (PROC/'sys/vm/swappiness').write_text(str(cfg['swappiness'])+'\n')
  atomic(state_path,state);return status()
 except BaseException:
  active=any(r['path']=='/dev/zram0' for r in swaps())
  if active:
   # Preserve recovery information rather than turning off an in-use device unsafely.
   atomic(state_path,state)
  else:
   if device.exists():
    try:(device/'reset').write_text('1\n')
    except OSError:pass
   for name in reversed(state['loaded']):
    try:command('rmmod',name)
    except RuntimeError:pass
  raise

def stop():
 state_path=TMP/'tg5050-zram-state.json'
 if not state_path.exists():
  if any(r['path']=='/dev/zram0' for r in swaps()):raise RuntimeError('ZRAM belongs to another manager; left active')
  return status()
 state=json.loads(state_path.read_text());active=next((r for r in swaps() if r['path']=='/dev/zram0'),None)
 if active:
  mem={line.split(':')[0]:int(line.split()[1]) for line in (PROC/'meminfo').read_text().splitlines() if ':' in line and line.split()[1].isdigit()}
  if mem.get('MemAvailable',0)<active['used_kb']+65536:raise RuntimeError('Close games before disabling ZRAM; not enough free RAM to unpack it safely.')
  command('swapoff','/dev/zram0')
 device=SYS/'block/zram0'
 if device.exists():(device/'reset').write_text('1\n')
 (PROC/'sys/vm/swappiness').write_text(str(state['previous_swappiness'])+'\n')
 for name in reversed(state['loaded']):command('rmmod',name)
 state_path.unlink(missing_ok=True);return status()

def set_enabled(enabled):
 if type(enabled) is not bool:raise RuntimeError('Invalid ZRAM toggle')
 cfg=config();path=SD/'System/etc/zram.json'
 if not enabled:
  # Refuse unsafe swapoff before changing the saved boot policy.
  result=stop()
  try:atomic(path,dict(cfg,enabled=False))
  except Exception:
   if cfg['enabled']:start()
   raise
  return result
 atomic(path,dict(cfg,enabled=True))
 try:return start()
 except Exception:
  atomic(path,cfg)
  raise

def main():
 action=sys.argv[1] if len(sys.argv)>1 else 'status'
 if action=='status':print(json.dumps(status()));return
 if action not in ['start','stop','enable','disable']:raise RuntimeError('Use start, stop, enable, disable or status')
 with open(TMP/'tg5050-zram.lock','w') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);print(json.dumps(set_enabled(action=='enable') if action in ['enable','disable'] else (start() if action=='start' else stop())))
if __name__=='__main__':
 try:main()
 except Exception as e:print('ZRAM: '+str(e),file=sys.stderr);raise SystemExit(1)
