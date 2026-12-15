"""Attach a manually recorded Kinect Studio XEF without claiming synchronization."""
import argparse,hashlib,json,shutil,os,time
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('take_dir',type=Path);p.add_argument('xef',type=Path);a=p.parse_args();k=a.take_dir/'kinect';assert (a.take_dir/'manifest.json').is_file() and k.is_dir(),'Invalid take directory';assert a.xef.suffix.lower()=='.xef' and a.xef.stat().st_size>0,'Invalid XEF';dst=k/'original.xef';assert not dst.exists(),'Refusing to overwrite XEF';shutil.copyfile(a.xef,dst);h=hashlib.sha256();
with dst.open('rb') as f:
 for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
(k/'xef_attachment.json').write_text(json.dumps({'file':'original.xef','sha256':h.hexdigest(),'source':'manual Kinect Studio recording','synchronization_verified':False,'attached_utc_ms':int(time.time()*1000)},indent=2));print(dst)
