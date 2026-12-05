const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const {PythonWorker}=require('../src/python-worker');
(async()=>{
 const directory=await fs.mkdtemp(path.join(os.tmpdir(),'python-worker-')),file=path.join(directory,'source.csv');await fs.writeFile(file,'x,y\n1,4\n2,8\n');
 const worker=new PythonWorker(path.resolve('python/backend.py')),python=process.env.NETCDF_TEST_PYTHON||'python3';
 try{
  const result=await worker.run({action:'inspect',path:file},python);assert.equal(result.metadata.format,'CSV');
  const child=worker.child;
  const plots=await Promise.all([.3,.7].map(alpha=>worker.run({action:'plot',path:file,variable:'y',indices:[],options:{mode:'line',alpha}},python)));
  assert.ok(plots.every(p=>p.image));assert.equal(worker.child,child);
  await assert.rejects(worker.run({action:'bad',path:file},python),/Unknown action/);
  assert.equal((await worker.run({action:'inspect',path:file},python)).metadata.format,'CSV');
  await fs.writeFile(file,'x,y\n1,40\n2,80\n');const changed=await worker.run({action:'extract',path:file,variables:['y'],filters:[]},python);assert.equal(changed.rows[0].at(-1),40);
  worker.stop();assert.equal((await worker.run({action:'inspect',path:file},python)).metadata.format,'CSV');assert.notEqual(worker.child,child);
 }finally{worker.dispose();await fs.rm(directory,{recursive:true});}
 console.log('Persistent worker: reuse, queued plots, recovery, file invalidation, restart and disposal passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
