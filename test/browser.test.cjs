const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
const python=process.env.NETCDF_TEST_PYTHON||'python3';
const directory=fs.mkdtempSync(path.join(os.tmpdir(),'netcdf-ui-'));
const fixture=path.join(directory,'ocean_demo.nc');
const create=spawnSync(python,['-c',`import numpy as np
from netCDF4 import Dataset
with Dataset(${JSON.stringify(fixture)},'w') as d:
 d.title='Ocean temperature analysis'; d.institution='Marine Science Laboratory'
 for name,values,units in [('time',[0,31,59,90],'days since 2001-01-01'),('depth',[0,10,50],'m'),('lat',np.linspace(30,40,12),'degrees_north'),('lon',np.linspace(135,145,16),'degrees_east')]:
  d.createDimension(name,len(values)); c=d.createVariable(name,'f8',(name,)); c[:]=values; c.units=units
  if name=='depth': c.positive='down'
 v=d.createVariable('temperature','f4',('time','depth','lat','lon'),fill_value=-999)
 v.long_name='Sea water potential temperature';v.units='degree_Celsius';v.standard_name='sea_water_potential_temperature'
 v[:]=15+np.random.default_rng(42).normal(size=(4,3,12,16))
 d.createVariable('crs','i4').grid_mapping_name='latitude_longitude'
`],{encoding:'utf8'});
assert.equal(create.status,0,create.stderr);
let browser;
(async()=>{
 browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',headless:true,args:['--no-sandbox']});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.exposeFunction('__postMessage',async m=>{
  if(m.type==='copyRaw'){await page.evaluate(()=>window.dispatchEvent(new MessageEvent('message',{data:{type:'copied'}})));return;}
  const action=m.type==='ready'?'inspect':m.type;
  if(!['inspect','plot','extract'].includes(action))return;
  const process=spawnSync(python,['python/backend.py'],{input:JSON.stringify({...m,path:fixture,action}),encoding:'utf8',env:{...global.process.env,MPLCONFIGDIR:directory},maxBuffer:16*1024*1024});
  let result;try{result=JSON.parse(process.stdout);}catch{throw Error(process.stderr);}
  await page.evaluate(d=>window.dispatchEvent(new MessageEvent('message',{data:d})),{type:process.status===0?m.type:'error',...result});
 });
 await page.evaluate(()=>{window.acquireVsCodeApi=()=>({postMessage:m=>window.__postMessage(m)});});
 await page.setContent(fs.readFileSync('src/viewer.html','utf8'));
 await page.waitForFunction(()=>document.querySelector('#fileName').textContent==='ocean_demo.nc');
 assert.equal(await page.locator('.variable-row').count(),6);
 await page.locator('[data-variable="temperature"]').click();
 assert.equal(await page.locator('#detailName').textContent(),'temperature');
 assert.ok((await page.locator('#attributeTable').textContent()).includes('degree_Celsius'));
 await page.screenshot({path:path.join(directory,'overview.png'),fullPage:true});
 await page.evaluate(()=>{const style=document.createElement('style');style.id='lightTest';style.nonce='__NONCE__';style.textContent=':root{--vscode-foreground:#333;--vscode-editor-background:#fff;--vscode-sideBar-background:#f3f3f3;--vscode-descriptionForeground:#616161;--vscode-panel-border:#ddd;--vscode-input-background:#fff;--vscode-input-foreground:#333;--vscode-input-border:#bbb;--vscode-editorGroupHeader-tabsBackground:#ececec;--vscode-statusBar-background:#f3f3f3;--vscode-badge-background:#eee;--vscode-badge-foreground:#444}';document.head.append(style);});
 await page.screenshot({path:path.join(directory,'overview-light.png'),fullPage:true});
 await page.evaluate(()=>document.querySelector('#lightTest').remove());
 await page.locator('#variableSearch').fill('degrees_north');assert.equal(await page.locator('.variable-row').count(),1);await page.locator('#variableSearch').fill('');
 await page.locator('[data-variable="lat"]').click();assert.equal(await page.locator('#coordinateTable tbody tr').count(),12);
 await page.locator('[data-variable="crs"]').click();assert.equal(await page.locator('#plotSelected').isDisabled(),true);
 await page.locator('[data-variable="temperature"]').click();await page.locator('#plotSelected').click();
 assert.equal(await page.locator('#pane-plot').isVisible(),true);
 await page.locator('#presetMap').click();
 await page.locator('#styleSettings').evaluate(e=>e.open=true);await page.locator('#render').selectOption('pcolormesh');await page.locator('#alpha').fill('0.55');
 await page.locator('#form button[type=submit]').click();await page.waitForFunction(()=>!document.querySelector('#plot').hidden,{timeout:30000});
 assert.ok((await page.locator('#plot').getAttribute('src')).startsWith('data:image/png'));assert.equal(JSON.parse(await page.locator('#effectiveJSON').textContent()).alpha,0.55);
 await page.screenshot({path:path.join(directory,'pcolormesh.png'),fullPage:true});
 await page.locator('#mode').selectOption('histogram');
 await page.locator('#histBins').fill('20');await page.locator('#form button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('範囲内'),{timeout:30000});
 await page.screenshot({path:path.join(directory,'histogram.png'),fullPage:true});
 await page.locator('#tab-extract').click();await page.locator('#extractSearch').fill('temperature');await page.locator('#extractChecklist input[value="temperature"]').check();
 assert.equal(await page.locator('#extractVariables option:checked').getAttribute('value'),'temperature');
 await page.locator('#tab-raw').click();await page.locator('#copyRaw').click();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('コピー'));
 for(const width of [1440,900,390]){await page.setViewportSize({width,height:950});for(const tab of ['overview','plot','extract','raw']){await page.locator('#tab-'+tab).click();assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Horizontal overflow at '+width+' '+tab);}}
 await page.screenshot({path:path.join(directory,'mobile.png'),fullPage:true});
 await page.locator('#tab-overview').focus();await page.keyboard.press('ArrowRight');assert.equal(await page.locator('#tab-plot').getAttribute('aria-selected'),'true');
 assert.deepEqual(errors,[]);
 console.log('Chromium UI: metadata, search, coordinates, presets, pcolormesh, histogram, checkboxes, copy, keyboard and 3 viewport sizes passed.');
 console.log('Screenshots: '+directory);
 await browser.close();
})().catch(async e=>{console.error(e);if(browser)await browser.close();process.exitCode=1;});
