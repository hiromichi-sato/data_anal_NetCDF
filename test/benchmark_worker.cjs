// Usage: NETCDF_TEST_PYTHON=... node test/benchmark_worker.cjs /path/to/0.7.0/backend.py
const {PythonWorker}=require('../src/python-worker');const {spawnSync}=require('node:child_process');const {performance}=require('node:perf_hooks');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const python=process.env.NETCDF_TEST_PYTHON||'python3',baseline=process.argv[2];if(!baseline)throw Error('Supply baseline backend.py');
const directory=fs.mkdtempSync(path.join(os.tmpdir(),'large-read-bench-'));
const create=spawnSync(python,['-c',`import numpy as np
from netCDF4 import Dataset
from pathlib import Path
p=Path(${JSON.stringify(directory)})
rng=np.random.default_rng(42)
np.savetxt(p/'table.csv',rng.normal(size=(30000,12)),fmt='%.6f',delimiter=',',header=','.join('c'+str(i) for i in range(12)),comments='')
with Dataset(p/'large.nc','w') as d:
 d.createDimension('y',1536);d.createDimension('x',2048)
 d.createVariable('v','f4',('y','x'),zlib=True,chunksizes=(128,128))[:]=rng.normal(size=(1536,2048))
`],{encoding:'utf8'});if(create.status)throw Error(create.stderr);
const median=a=>a.sort((a,b)=>a-b)[Math.floor(a.length/2)];
(async()=>{
 const report={comparison:'0.7.0 one-shot process vs 0.8.0 resident worker; median of 3; plot-result cache bypassed; alpha changes each request; first plot is measured after metadata and 1 second of user setup (background renderer warm-up)',cases:[]};
 for(const [file,variable,options] of [['table.csv','c0',{mode:'line'}],['large.nc','v',{mode:'horizontal',render:'pcolormesh'}]]){
  const request={action:'plot',path:path.join(directory,file),variable,indices:[],options};
  const once=()=>{const p=spawnSync(python,[baseline],{input:JSON.stringify(request),encoding:'utf8',env:{...process.env,MPLCONFIGDIR:'/tmp'},maxBuffer:16*1024*1024});if(p.status||!JSON.parse(p.stdout).image)throw Error(p.stderr||p.stdout);};
  once();const old=[];for(let i=0;i<3;i++){const start=performance.now();once();old.push(performance.now()-start);}
  let worker;const firstTimes=[],metadataTimes=[];for(let trial=0;trial<3;trial++){worker=new PythonWorker(path.resolve('python/backend.py'));const opened=performance.now();await worker.run({action:'inspect',path:request.path},python);metadataTimes.push(performance.now()-opened);await new Promise(resolve=>setTimeout(resolve,1000));const start=performance.now();await worker.run(request,python);firstTimes.push(performance.now()-start);if(trial<2)worker.dispose();}const metadataMs=median(metadataTimes),cold=median(firstTimes),current=[];
  try{for(let i=0;i<3;i++){const start=performance.now();const response=await worker.run({...request,options:{...options,alpha:.6+i*.1}},python);if(!response.image)throw Error('Missing image');current.push(performance.now()-start);}}finally{worker.dispose();}
  report.cases.push({file,source_bytes:fs.statSync(request.path).size,previous_ms:median(old),metadata_ms:metadataMs,first_plot_after_metadata_and_1s_setup_ms:cold,first_plot_speedup:median(old)/cold,replot_ms:median(current),replot_speedup:median(old)/median(current)});
 }
 console.log(JSON.stringify(report,null,2));fs.rmSync(directory,{recursive:true});
})().catch(e=>{console.error(e);process.exitCode=1;});
