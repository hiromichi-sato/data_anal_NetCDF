const assert=require('node:assert/strict');const fs=require('node:fs/promises');const os=require('node:os');const path=require('node:path');
const {createPlotRunner}=require('../src/plot-cache');
(async()=>{
 const directory=await fs.mkdtemp(path.join(os.tmpdir(),'plot-cache-'));const file=path.join(directory,'input.csv');await fs.writeFile(file,'value\n1\n');
 let executed=0;const execute=async request=>{executed++;if(request.fail)throw Error('expected');return {image:'png'+executed};};
 const run=createPlotRunner(execute,{maxEntries:2,maxBytes:1000});const base={action:'plot',path:file,options:{alpha:.5},commands:[],edits:[]};
 const first=await run(base,'python');assert.equal(first.performance.cacheHit,false);
 const second=await run(base,'python');assert.equal(second.performance.cacheHit,true);assert.equal(first.image,second.image);assert.equal(executed,1);
 await run({...base,options:{alpha:.8}},'python');await run({...base,commands:['x = 1']},'python');
 assert.equal((await run(base,'python')).performance.cacheHit,false); // LRU eviction.
 assert.equal((await run(base,'other-python')).performance.cacheHit,false);
 await fs.writeFile(file,'value\n2\n');assert.equal((await run(base,'python')).performance.cacheHit,false);
 for(let i=0;i<2;i++)await assert.rejects(run({...base,fail:true},'python'),/expected/);
 const before=executed;await run({action:'saveTable',path:file},'python');await run({action:'saveTable',path:file},'python');assert.equal(executed,before+2);
 run.clear();assert.equal((await run(base,'python')).performance.cacheHit,false);
 const small=createPlotRunner(execute,{maxBytes:1});assert.equal((await small(base,'python')).performance.cacheHit,false);assert.equal((await small(base,'python')).performance.cacheHit,false);
 await fs.rm(directory,{recursive:true});console.log('Plot cache: hits, file/state/interpreter invalidation, LRU, errors, writes and size budget passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
