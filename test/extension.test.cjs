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
let command, listener, next;
const panel={webview:{html:'',onDidReceiveMessage(cb){listener=cb;},postMessage(m){next(m);}},onDidDispose(){}};
const mock={workspace:{isTrusted:true,getConfiguration(){return {get(){return python;}};}},commands:{registerCommand(id,cb){command=cb;return {dispose(){}};}},window:{createWebviewPanel(){return panel;}},ViewColumn:{One:1}};
const original=Module._load;
Module._load=function(id,...args){return id==='vscode'?mock:original.call(this,id,...args);};
require('../src/extension').activate({extensionPath:path.resolve(__dirname,'..'),subscriptions:[]});
Module._load=original;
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
 assert.equal(result.type,'plot');assert.deepEqual(result.shape,[3,4]);assert.ok(result.image);
 response=new Promise(resolve=>{next=resolve;});
 await listener({type:'plot',variable:'missing',indices:[]});result=await response;
 assert.equal(result.type,'error');
 console.log('Extension/Python bridge: metadata, plot, error handling passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
