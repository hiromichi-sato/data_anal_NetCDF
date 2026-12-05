const vscode = require('vscode');
const {spawn} = require('node:child_process');
const path = require('node:path');
const {createPlotRunner} = require('./plot-cache');
const {randomBytes} = require('node:crypto');
function activate(context) {
 context.subscriptions.push(vscode.commands.registerCommand('netcdf.open', async uri => {
  if (!vscode.workspace.isTrusted) return;
  if (!uri) { const files=await vscode.window.showOpenDialog({filters:{'Scientific data':['nc','nc4','cdf','csv','xlsx']}}); if(!files) return; uri=files[0]; }
  if(uri.scheme!=='file') return vscode.window.showErrorMessage('Remote またはローカルのファイルを選択してください。');
  await vscode.commands.executeCommand('vscode.openWith', uri, 'netcdf.viewer');
 }));
 context.subscriptions.push(vscode.window.registerCustomEditorProvider('netcdf.viewer', {
  openCustomDocument(uri) { return { uri, dispose() {} }; },
  resolveCustomEditor(document, panel) {
   render(context, document.uri, panel);
  }
 }, { webviewOptions: { retainContextWhenHidden: true }, supportsMultipleEditorsPerDocument: false }));
}
function render(context, uri, panel) {
  panel.webview.options = { enableScripts: true, localResourceRoots: [] };
  const children=new Set(); let disposed=false; let extraction=null; let currentSheet=null;let sessionEdits=[],sessionCommands=[];
  panel.onDidDispose(()=>{disposed=true;cachedRun.clear();for(const c of children)c.kill();});
  const cachedRun=createPlotRunner(execute);
  function run(request){const payload={edits:sessionEdits,commands:sessionCommands,...request,path:uri.fsPath,sheet:currentSheet};return cachedRun(payload,vscode.workspace.getConfiguration('netcdf').get('pythonPath','python3'));}
  function execute(request) {return new Promise((resolve,reject)=>{
   const c=spawn(vscode.workspace.getConfiguration('netcdf').get('pythonPath','python3'),[path.join(context.extensionPath,'python/backend.py')],{env:{...process.env,MPLBACKEND:'Agg',MPLCONFIGDIR:process.env.TMPDIR || '/tmp'}});
   children.add(c);let out='',err='';const timer=setTimeout(()=>{c.kill();reject(Error('120秒でタイムアウトしました。'));},120000);
   c.stdout.on('data',b=>{out+=b;if(out.length>16*1024*1024){c.kill();reject(Error('出力上限を超えました。'));}});
   c.stderr.on('data',b=>{err=(err+b).slice(-8000);});
   c.on('error',e=>{clearTimeout(timer);children.delete(c);reject(new Error('Python を起動できません: '+vscode.workspace.getConfiguration('netcdf').get('pythonPath','python3')+'。現在の WSL / Remote 環境の Python パスを確認してください。'+e.message));});c.stdin.on('error',()=>{});
   c.on('close',code=>{clearTimeout(timer);children.delete(c);try{const r=JSON.parse(out);if(code || r.error)reject(Error(r.error||err));else resolve(r);}catch{reject(Error(err||'Python と requirements.txt のインストールを確認してください。'));}});
   c.stdin.end(JSON.stringify(request));
  });}
  const nonce=randomBytes(24).toString('hex');
  panel.webview.onDidReceiveMessage(async m=>{
   try {
    if(m.type==='ready'){currentSheet=m.sheet||null;sessionEdits=m.edits||[];sessionCommands=m.commands||[];}
    if(m.type==='saveTable') {
     if(!/\.(csv|xlsx)$/i.test(uri.fsPath))throw Error('手動編集は CSV・XLSX に対応しています。');
     const suffix=path.extname(uri.fsPath),defaultPath=uri.fsPath.slice(0,-suffix.length)+'-edited'+suffix;
     const target=await vscode.window.showSaveDialog({defaultUri:vscode.Uri.file(defaultPath),filters:{'Data file':[suffix.slice(1)]}});
     if(!target){if(!disposed)panel.webview.postMessage({type:'editCancelled'});return;}
     const result=await run({action:'saveTable',target:target.fsPath,version:m.version,edits:m.edits,commands:m.commands});
     if(!disposed)panel.webview.postMessage({type:'tableSaved',...result});
     await vscode.commands.executeCommand('vscode.openWith',target,'netcdf.viewer');
     return;
    }
    if(m.type==='loadSettings'){
     const files=await vscode.window.showOpenDialog({filters:{JSON:['json']},canSelectMany:false});
     if(files?.length){const content=Buffer.from(await vscode.workspace.fs.readFile(files[0])).toString('utf8');JSON.parse(content);if(!disposed)panel.webview.postMessage({type:'settingsLoaded',text:content});}return;
    }
    if(m.type==='saveSettings'){
     if(typeof m.text!=='string'||m.text.length>100000)throw Error('設定 JSON が大きすぎます。');JSON.parse(m.text);
     const target=await vscode.window.showSaveDialog({defaultUri:vscode.Uri.file(uri.fsPath+'.plot.json'),filters:{JSON:['json']}});
     if(target){await vscode.workspace.fs.writeFile(target,Buffer.from(m.text));if(!disposed)panel.webview.postMessage({type:'settingsSaved'});}return;
    }
    if(m.type==='copyRaw'){if(typeof m.text==='string'&&m.text.length<=16*1024*1024){await vscode.env.clipboard.writeText(m.text);if(!disposed)panel.webview.postMessage({type:'copied'});}return;}
    if(m.type==='saveCsv') {
     if(!extraction)throw Error('先に抽出してください。');
     const target=await vscode.window.showSaveDialog({defaultUri:vscode.Uri.file(uri.fsPath+'.csv'),filters:{CSV:['csv']}});
     if(target) { await vscode.workspace.fs.writeFile(target,Buffer.from(extraction,'utf8')); if(!disposed)panel.webview.postMessage({type:'saved'}); }
     return;
    }
    if(!['ready','plot','extract','tablePage'].includes(m.type))return;
    if(m.type==='plot' && (typeof m.variable!=='string'||!Array.isArray(m.indices)||!m.indices.every(Number.isInteger)))throw Error('不正な入力');
    if(m.type==='extract')extraction=null;
    const r=await run(m.type==='ready'?{action:'inspect'}:m.type==='tablePage'?{action:'tablePage',offset:m.offset,edits:m.edits,commands:m.commands}:m.type==='extract'?{action:'extract',variables:m.variables,filters:m.filters,unique:m.unique}:{action:'plot',variable:m.variable,indices:m.indices,options:m.options});
    if(m.type==='extract')extraction=r.csv;if(m.type==='ready')currentSheet=r.metadata?.sheet||null;
    if(!disposed)panel.webview.postMessage({type:m.type,...r});
   }catch(e){if(!disposed)panel.webview.postMessage({type:'error',error:e.message});}
  });
  panel.webview.html=html(nonce);
}
function html(n) {
 const fs = require('node:fs');
 return fs.readFileSync(path.join(__dirname, 'viewer.html'), 'utf8').replaceAll('__NONCE__', n);
}
module.exports={activate,deactivate(){}};
