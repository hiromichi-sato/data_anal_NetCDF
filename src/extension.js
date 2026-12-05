const vscode = require('vscode');
const {spawn} = require('node:child_process');
const path = require('node:path');
const {randomBytes} = require('node:crypto');
function activate(context) {
 context.subscriptions.push(vscode.commands.registerCommand('netcdf.open', async uri => {
  if (!vscode.workspace.isTrusted) return;
  if (!uri) { const files=await vscode.window.showOpenDialog({filters:{NetCDF:['nc','nc4','cdf']}}); if(!files) return; uri=files[0]; }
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
  const children=new Set(); let disposed=false;
  panel.onDidDispose(()=>{disposed=true;for(const c of children)c.kill();});
  function run(request) {return new Promise((resolve,reject)=>{
   const c=spawn(vscode.workspace.getConfiguration('netcdf').get('pythonPath','python3'),[path.join(context.extensionPath,'python/backend.py')],{env:{...process.env,MPLBACKEND:'Agg',MPLCONFIGDIR:process.env.TMPDIR || '/tmp'}});
   children.add(c);let out='',err='';const timer=setTimeout(()=>{c.kill();reject(Error('120秒でタイムアウトしました。'));},120000);
   c.stdout.on('data',b=>{out+=b;if(out.length>16*1024*1024){c.kill();reject(Error('出力上限を超えました。'));}});
   c.stderr.on('data',b=>{err=(err+b).slice(-8000);});
   c.on('error',e=>{clearTimeout(timer);children.delete(c);reject(e);});c.stdin.on('error',()=>{});
   c.on('close',code=>{clearTimeout(timer);children.delete(c);try{const r=JSON.parse(out);if(code || r.error)reject(Error(r.error||err));else resolve(r);}catch{reject(Error(err||'Python と requirements.txt のインストールを確認してください。'));}});
   c.stdin.end(JSON.stringify({...request,path:uri.fsPath}));
  });}
  const nonce=randomBytes(24).toString('hex');
  panel.webview.onDidReceiveMessage(async m=>{
   try {
    if(m.type!=='ready' && m.type!=='plot')return;
    if(m.type==='plot' && (typeof m.variable!=='string'||!Array.isArray(m.indices)||!m.indices.every(Number.isInteger)))throw Error('不正な入力');
    const r=await run(m.type==='ready'?{action:'inspect'}:{action:'plot',variable:m.variable,indices:m.indices});
    if(!disposed)panel.webview.postMessage({type:m.type,...r});
   }catch(e){if(!disposed)panel.webview.postMessage({type:'error',error:e.message});}
  });
  panel.webview.html=html(nonce);
}
function html(n) {return `<!doctype html><html lang="ja"><head><meta charset="UTF-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'nonce-${n}'; script-src 'nonce-${n}';"><style nonce="${n}">body{font-family:var(--vscode-font-family);padding:20px}select,input,button{font:inherit;padding:6px;margin:4px}input{width:80px}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:500px;overflow:auto;background:var(--vscode-textCodeBlock-background);padding:12px}img{max-width:100%;background:white}#status{white-space:pre-wrap}</style></head><body><h1>NetCDF Viewer</h1><p id="status" role="status">読み込み中…</p><h2>簡易コンター図</h2><label>変数 <select id="variable"></select></label><span id="indices"></span><button id="draw" disabled>描画</button><p>末尾2次元を表示。各軸最大256点に間引き。地図投影は行いません。</p><img id="plot" alt="コンター図" hidden><p id="sampling"></p><details open><summary>ヘッダー・座標値（ncdump -c 相当）</summary><p>ルートグループのみ。座標は各100件、属性は各2000文字まで。ncdump コマンドの出力そのものではありません。</p><pre id="dump"></pre></details><script nonce="${n}">
const api=acquireVsCodeApi(), el=id=>document.getElementById(id);let vars=[];
function select(){el('indices').replaceChildren();const v=vars.find(v=>v.name===el('variable').value);if(!v)return;v.dimensions.slice(0,-2).forEach((d,i)=>{const l=document.createElement('label');l.textContent=d+' ';const x=document.createElement('input');x.type='number';x.min=0;x.max=v.shape[i]-1;x.step=1;x.value=0;x.setAttribute('aria-label',d);l.append(x);el('indices').append(l);});el('plot').hidden=true;el('sampling').textContent='';}
el('variable').onchange=select;
el('draw').onclick=()=>{const inputs=[...el('indices').querySelectorAll('input')];if(!inputs.every(x=>x.value!==''&&x.checkValidity())){el('status').textContent='有効なインデックスを入力してください。';return;}el('draw').disabled=true;el('variable').disabled=true;el('plot').hidden=true;el('status').textContent='描画中…';api.postMessage({type:'plot',variable:el('variable').value,indices:inputs.map(x=>Number(x.value))});};
window.addEventListener('message',({data:d})=>{if(d.type==='ready'){vars=d.variables;el('dump').textContent=d.dump;for(const v of vars){const o=document.createElement('option');o.value=v.name;o.textContent=v.name+' ['+v.shape.join(' × ')+']';el('variable').append(o);}select();el('status').textContent=(vars.length?'変数を選択して描画してください。':'描画可能な変数がありません。')+(d.groups.length?' サブグループは未対応: '+d.groups.join(', '):'');}else if(d.type==='plot'){el('plot').src='data:image/png;base64,'+d.image;el('plot').hidden=false;el('sampling').textContent='サイズ: '+d.shape.join(' × ')+' / 間引き: '+d.strides.join(', ');el('status').textContent='描画しました。';}else{el('status').textContent='エラー: '+d.error;}el('draw').disabled=!vars.length;el('variable').disabled=false;});api.postMessage({type:'ready'});
</script></body></html>`;}
module.exports={activate,deactivate(){}};
