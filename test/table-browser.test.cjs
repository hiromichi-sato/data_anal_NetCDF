const {chromium}=require('playwright');const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');const {spawnSync}=require('node:child_process');
const python=process.env.NETCDF_TEST_PYTHON||'python3',directory=fs.mkdtempSync(path.join(os.tmpdir(),'science-tables-'));
const csv=path.join(directory,'observations.csv'),excel=path.join(directory,'observations.xlsx'),parquet=path.join(directory,'observations.parquet');
fs.writeFileSync(csv,'ID,time,lat,lon,temperature,u,v\nA,2001-01-01,30,140,273,3,4\nB,2001-01-15,30,141,275,0,2\nC,2001-02-01,31,140,277,5,12\nD,2001-02-15,31,141,279,8,15\n');
const create=spawnSync(python,['-c',`import csv
from openpyxl import Workbook
book=Workbook();book.active.title='Ocean'
with open(${JSON.stringify(csv)}) as f:
 for row in csv.reader(f):book.active.append(row)
import pyarrow.csv as acsv
import pyarrow.parquet as pq
pq.write_table(acsv.read_csv(${JSON.stringify(csv)}),${JSON.stringify(parquet)})
book.create_sheet('Other').append(['value']);book['Other'].append([42]);book.save(${JSON.stringify(excel)})
`],{encoding:'utf8'});assert.equal(create.status,0,create.stderr);
let browser;
(async()=>{
 browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',args:['--no-sandbox'],headless:true});
 for(const source of [csv,excel,parquet]){
  const original=fs.readFileSync(source),page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));let sessionEdits=[],sessionCommands=[],sheet=null;
  await page.exposeFunction('__postMessage',async m=>{
   if(m.type==='ready'){sessionEdits=m.edits||[];sessionCommands=m.commands||[];sheet=m.sheet||null;}
   const action=m.type==='ready'?'inspect':m.type;
   if(!['inspect','plot','extract','tablePage'].includes(action))return;
   const response=spawnSync(python,['python/backend.py'],{input:JSON.stringify({edits:sessionEdits,commands:sessionCommands,...m,path:source,action,sheet}),encoding:'utf8',env:{...process.env,MPLCONFIGDIR:directory},maxBuffer:16*1024*1024});
   const data=JSON.parse(response.stdout);
   if(action==='inspect')sheet=data.metadata?.sheet||null;
   await page.evaluate(data=>window.dispatchEvent(new MessageEvent('message',{data})),{type:response.status===0?m.type:'error',...data});
  });
  await page.evaluate(()=>{window.acquireVsCodeApi=()=>({postMessage:m=>window.__postMessage(m)});});await page.setContent(fs.readFileSync('src/viewer.html','utf8'));
  await page.waitForFunction(()=>document.querySelector('#fileName').textContent.startsWith('observations.'));
  await page.locator('#tab-editor').click();await page.waitForFunction(()=>document.querySelector('#editorTable tbody tr'));
  assert.equal(await page.locator('h1').textContent(),'Scientific Data Explorer');
  await page.locator('#tab-editor').click();
  const input=page.locator('#editorTable input[data-row="0"][data-column="4"]');await input.fill('280');await input.press('Tab');assert.ok((await page.locator('#editCount').textContent()).includes('1 セル'));
  await page.locator('#commandInput').fill('speed = np.sqrt(u**2 + v**2)');await page.locator('#runCommand').click();await page.waitForFunction(()=>document.querySelector('#editCount').textContent.includes('1 式'));
  assert.ok((await page.locator('#editorTable thead').textContent()).includes('speed'));
  assert.equal(await page.locator('#editorTable input[data-row="0"][data-column="7"]').inputValue(),'5.0');
  assert.deepEqual(fs.readFileSync(source),original);
  await page.screenshot({path:path.join(directory,path.extname(source).slice(1)+'-editor.png'),fullPage:true});
  await page.locator('#applySession').click();await page.waitForFunction(()=>[...document.querySelectorAll('.variable-row')].some(x=>x.dataset.variable==='speed'));
  await page.locator('[data-variable="speed"]').dblclick();await page.locator('#mode').selectOption('histogram');
  await page.locator('#graphJSON').evaluate(e=>{e.closest('details').open=true;});await page.locator('#graphJSON').fill('{"preset":"auto","title":"Calculated speed","histBins":4,"lineColor":"#e38d36"}');
  await page.locator('#drawPreview').click();await page.waitForFunction(()=>!document.querySelector('#plot').hidden);
  assert.ok((await page.locator('#status').textContent()).includes('範囲内 4'));
  assert.deepEqual(fs.readFileSync(source),original);
  await page.screenshot({path:path.join(directory,path.extname(source).slice(1)+'-calculated.png'),fullPage:true});
  await page.locator('#tab-editor').click();await page.locator('#discardEdits').click();await page.waitForFunction(()=>![...document.querySelectorAll('.variable-row')].some(x=>x.dataset.variable==='speed'));
  assert.deepEqual(fs.readFileSync(source),original);
  await page.locator('[data-variable="temperature"]').dblclick();await page.locator('#mode').selectOption('line');
  await page.locator('#styleSettings').evaluate(e=>e.open=true);await page.locator('#graphJSON').fill('{"preset":"auto"}');await page.locator('#secondaryVariable').selectOption('u');await page.locator('#drawPreview').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.startsWith('描画しました'));
  assert.equal(JSON.parse(await page.locator('#effectiveJSON').textContent()).secondaryVariable,'u');
  await page.screenshot({path:path.join(directory,path.extname(source).slice(1)+'-two-axes.png'),fullPage:true});
  await page.locator('#mode').selectOption('boxplot');await page.locator('#boxGrouping').selectOption('column:ID');await page.locator('#drawPreview').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('4 箱'));
  await page.screenshot({path:path.join(directory,path.extname(source).slice(1)+'-boxplot.png'),fullPage:true});
  await page.locator('#tab-extract').click();await page.locator('#extractChecklist input[value="lat"]').check();await page.locator('#uniqueRows').check();await page.locator('#extractForm button[type="submit"]').click();await page.waitForFunction(()=>document.querySelector('#extractStatus').textContent.includes('ユニーク 2 件'));
  assert.equal(await page.locator('#results tr').count(),3);
  if(source===excel){await page.locator('#sheetSelect').selectOption('Other');await page.waitForFunction(()=>document.querySelector('#detailName').textContent==='value');assert.equal(await page.locator('#sheetSelect').inputValue(),'Other');}
  assert.deepEqual(errors,[]);await page.close();
 }
 await browser.close();console.log('Chromium CSV/XLSX: editable cells, calculated columns, no-save plotting, JSON overrides, discard and sheet selection passed. Screenshots: '+directory);
})().catch(async e=>{console.error(e);if(browser)await browser.close();process.exitCode=1;});
