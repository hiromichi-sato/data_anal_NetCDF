const assert = require('node:assert/strict');
const Module = require('node:module');
const vm = require('node:vm');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const python = process.env.NETCDF_TEST_PYTHON || 'python3';
const fixture='/tmp/netcdf-extension-smoke.nc';
execFileSync(python,['-c',`from netCDF4 import Dataset
import numpy as np
with Dataset('${fixture}','w') as d:
 d.createDimension('y',3)
 d.createDimension('x',4)
 d.createVariable('z','f4',('y','x'))[:] = np.arange(12).reshape(3,4)
`]);
let command, listener, next, provider, disposed, savedCsv, copiedText;
const panel={webview:{html:'',onDidReceiveMessage(cb){listener=cb;},postMessage(m){next(m);}},onDidDispose(cb){disposed=cb;}};
const mock={env:{clipboard:{async writeText(text){copiedText=text;}}},Uri:{file:p=>({fsPath:p})},workspace:{fs:{async writeFile(uri,data){savedCsv=data.toString();}},isTrusted:true,getConfiguration(){return {get(){return python;}};}},commands:{registerCommand(id,cb){command=cb;return {dispose(){}};},async executeCommand(id,uri,view){if(disposed)disposed();assert.equal(id,'vscode.openWith');assert.equal(view,'netcdf.viewer');const doc=provider.openCustomDocument(uri);provider.resolveCustomEditor(doc,panel);doc.dispose();}},window:{async showSaveDialog(){return {fsPath:'/tmp/test-export.csv'};},registerCustomEditorProvider(view,p){assert.equal(view,'netcdf.viewer');provider=p;return {dispose(){}};}},ViewColumn:{One:1}};
const original=Module._load;
Module._load=function(id,...args){return id==='vscode'?mock:original.call(this,id,...args);};
require('../src/extension').activate({extensionPath:path.resolve(__dirname,'..'),subscriptions:[]});
Module._load=original;
const watchdog=setTimeout(()=>{console.error('Bridge test timed out');process.exit(1);},30000);
(async()=>{
 await command({scheme:'file',fsPath:fixture});
 const script=panel.webview.html.match(/<script nonce="[^"]+">([\s\S]*?)<\/script>/)[1];
 new vm.Script(script); // Validate the actual embedded webview JavaScript.
 let response=new Promise(resolve=>{next=resolve;});
 await listener({type:'ready'});
 let result=await response;
 assert.equal(result.type,'ready');assert.equal(result.variables[0].name,'z');
 response=new Promise(resolve=>{next=resolve;});
 await listener({type:'plot',variable:'z',indices:[]});result=await response;
 assert.equal(result.type,'plot');assert.deepEqual(result.shape,[3,4]);assert.ok(result.image);assert.equal(result.performance.cacheHit,false);
 response=new Promise(resolve=>{next=resolve;});await listener({type:'plot',variable:'z',indices:[]});result=await response;assert.equal(result.performance.cacheHit,true);
 response=new Promise(resolve=>{next=resolve;});
 await listener({type:'plot',variable:'missing',indices:[]});result=await response;
 assert.equal(result.type,'error');
 disposed();
 const manifest=require('../package.json');
 assert.equal(manifest.contributes.customEditors[0].priority,'default');
 for(const ext of ['nc','nc4','cdf'])assert.ok(manifest.contributes.customEditors[0].selector.some(s=>s.filenamePattern==='*.'+ext));
 provider.resolveCustomEditor(provider.openCustomDocument({scheme:'file',fsPath:fixture}),panel);
 response=new Promise(resolve=>{next=resolve;});await listener({type:'ready'});result=await response;assert.equal(result.variables[0].name,'z');
 response=new Promise(resolve=>{next=resolve;});
 await listener({type:'plot',variable:'z',indices:[0],options:{mode:'line',axes:[1],lineColor:'#ff0000',lineWidth:2}});
 result=await response;assert.equal(result.mode,'line');assert.deepEqual(result.shape,[4]);
 response=new Promise(resolve=>{next=resolve;});
 await listener({type:'plot',variable:'z',indices:[],options:{interval:2,cmap:'plasma',vmin:0,vmax:12}});
 result=await response;assert.deepEqual(result.levels,[0,2,4,6,8,10,12]);
 response=new Promise(resolve=>{next=resolve;});
 await listener({type:'extract',variables:['z'],filters:[{variable:'z',op:'range',value:'2',max:'4'}]});
 result=await response;assert.equal(result.type,'extract');assert.equal(result.matched,3);
 response=new Promise(resolve=>{next=resolve;});await listener({type:'saveCsv'});result=await response;assert.equal(result.type,'saved');assert.ok(savedCsv.includes('z'));
 response=new Promise(resolve=>{next=resolve;});await listener({type:'copyRaw',text:'netcdf example {}'});result=await response;assert.equal(result.type,'copied');assert.equal(copiedText,'netcdf example {}');
 const fs=require('node:fs');const tableFixture='/tmp/scientific-extension-smoke.csv';fs.writeFileSync(tableFixture,'ID,temperature\nA,10\nB,12\n');
 await command({scheme:'file',fsPath:tableFixture});response=new Promise(resolve=>{next=resolve;});await listener({type:'ready'});result=await response;assert.equal(result.metadata.format,'CSV');
 response=new Promise(resolve=>{next=resolve;});await listener({type:'tablePage',offset:0,edits:[],commands:[]});result=await response;const tableVersion=result.version;assert.equal(result.rows[0][1],'10');
 response=new Promise(resolve=>{next=resolve;});await listener({type:'saveTable',version:tableVersion,edits:[{row:0,column:1,value:'20'}],commands:['double = temperature * 2']});result=await response;assert.equal(result.type,'tableSaved');assert.ok(fs.readFileSync('/tmp/test-export.csv','utf8').includes('40.0'));
 disposed();clearTimeout(watchdog);
 console.log('Extension/Python bridge: metadata, plot, error handling passed.');
})().catch(e=>{clearTimeout(watchdog);console.error(e);process.exitCode=1;});
