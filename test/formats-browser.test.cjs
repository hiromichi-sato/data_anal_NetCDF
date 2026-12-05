const {chromium}=require('playwright'),{PythonWorker}=require('../src/python-worker');const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),{spawnSync}=require('node:child_process');
const python=process.env.NETCDF_TEST_PYTHON||'python3',directory=fs.mkdtempSync(path.join(os.tmpdir(),'science-new-formats-'));
const parquet=path.join(directory,'data.parquet'),npz=path.join(directory,'grid.npz');
const create=spawnSync(python,['-c',`import numpy as np
import pyarrow as pa,pyarrow.parquet as pq
pq.write_table(pa.table({'ID':['A','B','A','B'],'lat':[30.,30.,31.,31.],'lon':[140.,141.,140.,141.],'value':[10.,12.,14.,16.]}),${JSON.stringify(parquet)})
np.savez_compressed(${JSON.stringify(npz)},lat=np.array([30.,31.,32.]),lon=np.array([140.,141.,142.,143.]),value=np.arange(12).reshape(3,4))
`],{encoding:'utf8'});assert.equal(create.status,0,create.stderr);
let browser;
(async()=>{
 browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',args:['--no-sandbox'],headless:true});
 for(const source of [parquet,npz]){
  const original=fs.readFileSync(source),worker=new PythonWorker(path.resolve('python/backend.py')),page=await browser.newPage({viewport:{width:1440,height:1000}});let edits=[],commands=[],exported;
  await page.exposeFunction('__postMessage',async m=>{
   if(m.type==='ready'){edits=m.edits||[];commands=m.commands||[];}
   const request={edits,commands,...m,path:source,action:m.type==='ready'?'inspect':m.type};let responseType=m.type;
   if(m.type==='saveTable'||m.type==='exportNetCDF'){request.target=source+'.nc';exported=request.target;responseType=m.type==='saveTable'?'tableSaved':'dataExported';}
   if(!['inspect','plot','tablePage','saveTable','exportNetCDF','extract'].includes(request.action))return;
   try{const result=await worker.run(request,python);await page.evaluate(data=>window.dispatchEvent(new MessageEvent('message',{data})),{type:responseType,...result});}
   catch(e){await page.evaluate(error=>window.dispatchEvent(new MessageEvent('message',{data:{type:'error',error}})),e.message);}
  });
  await page.evaluate(()=>{window.acquireVsCodeApi=()=>({postMessage:m=>window.__postMessage(m)});});await page.setContent(fs.readFileSync('src/viewer.html','utf8'));await page.waitForFunction(()=>document.querySelector('#fileName').textContent!=='ファイルを読み込み中');
  if(source===parquet){
   await page.locator('#tab-editor').click();await page.waitForFunction(()=>document.querySelector('#editorTable tbody tr'));await page.locator('#editorTable input[data-row="0"][data-column="3"]').fill('22');await page.locator('#editorTable input[data-row="0"][data-column="3"]').press('Tab');
   await page.locator('#commandInput').fill('twice = value * 2');await page.locator('#runCommand').click();await page.waitForFunction(()=>document.querySelector('#editCount').textContent.includes('1 式'));
   await page.locator('#applySession').click();await page.waitForFunction(()=>[...document.querySelectorAll('.variable-row')].some(r=>r.dataset.variable==='twice'));await page.locator('#saveTable').click();await page.waitForFunction(()=>document.querySelector('#editStatus').textContent.includes('保存しました')||document.querySelector('#editCount').textContent==='0 セル / 0 式');
  }else{
   assert.equal(await page.locator('#tab-editor').isVisible(),false);await page.locator('[data-variable="value"]').dblclick();await page.locator('#styleSettings').evaluate(e=>e.open=true);await page.locator('#render').selectOption('pcolormesh');await page.locator('#drawPreview').click();await page.waitForFunction(()=>!document.querySelector('#plot').hidden);await page.locator('#exportNetCDF').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('保存しました'));
  }
  assert.ok(exported&&fs.existsSync(exported));assert.deepEqual(fs.readFileSync(source),original);
  const inspection=await worker.run({action:'inspect',path:exported},python);assert.ok(inspection.variables.some(v=>v.name===(source===parquet?'twice':'value')));
  await page.screenshot({path:path.join(directory,path.extname(source).slice(1)+'.png'),fullPage:true});worker.dispose();await page.close();
 }
 await browser.close();console.log('Parquet/NPZ Chromium: edit, calculate, no-save use, pcolormesh and NetCDF exports passed. Screenshots: '+directory);
})().catch(async e=>{console.error(e);if(browser)await browser.close();process.exitCode=1;});
