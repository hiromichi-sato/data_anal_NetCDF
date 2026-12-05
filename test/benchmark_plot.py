"""Compare a saved pre-change backend with the current backend on this machine."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import numpy as np
from netCDF4 import Dataset

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'python'))

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def timed(call,repeats=3):
    values=[]
    for _ in range(repeats):
        start=time.perf_counter();call();values.append(time.perf_counter()-start)
    return statistics.median(values)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--baseline',required=True);args=parser.parse_args()
    before=load('before',Path(args.baseline));after=load('after',ROOT/'python/backend.py')
    rng=np.random.default_rng(42)
    data=np.ma.array(rng.normal(size=(24000,4)),mask=rng.random((24000,4))<.02)
    x=np.arange(24000,dtype=float)
    opts={'group':'width','binWidth':40}
    old=lambda:before.aggregate(data,[x.copy()],None,opts,1)
    new=lambda:after.aggregate(data,[x.copy()],None,opts,1)
    old_result,new_result=old(),new()
    np.testing.assert_allclose(old_result[0],new_result[0],rtol=1e-12,atol=1e-12)
    for k in ('count','std','sem','ci95'):np.testing.assert_allclose(old_result[1][k],new_result[1][k],rtol=1e-12,atol=1e-12)
    a,b=timed(old),timed(new)
    report={'grouping':{'samples':96000,'groups':600,'before_seconds':a,'after_seconds':b,'speedup':a/b,'repeats':3}}
    with tempfile.TemporaryDirectory(prefix='science-benchmark-') as directory:
        path=Path(directory)/'line.nc'
        with Dataset(path,'w') as ds:
            ds.createDimension('x',1000);ds.createVariable('x','f8',('x',))[:]=np.arange(1000)
            ds.createVariable('v','f8',('x',))[:]=np.sin(np.arange(1000)/50)
        request=json.dumps({'action':'plot','path':str(path),'variable':'v','indices':[],'options':{'mode':'line'}})
        environment={**os.environ,'PYTHONPATH':str(ROOT/'python'),'MPLCONFIGDIR':directory}
        def invoke(script):
            result=subprocess.run([sys.executable,str(script)],input=request,text=True,capture_output=True,env=environment,check=True)
            assert json.loads(result.stdout)['image']
        invoke(Path(args.baseline));invoke(ROOT/'python/backend.py')
        a,b=timed(lambda:invoke(Path(args.baseline))),timed(lambda:invoke(ROOT/'python/backend.py'))
        report['line_process']={'samples':1000,'before_seconds':a,'after_seconds':b,'speedup':a/b,'repeats':3,'includes':'Python startup, data reading, PNG render, JSON; no result cache'}
    print(json.dumps(report,indent=2))

if __name__=='__main__':main()
