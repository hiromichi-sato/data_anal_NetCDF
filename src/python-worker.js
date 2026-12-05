const {spawn}=require('node:child_process');
class PythonWorker {
 constructor(script){this.script=script;this.child=null;this.python=null;this.queue=Promise.resolve();this.idle=null;this.pending=null;this.disposed=false;}
 run(request,python){const task=this.queue.then(()=>this.send(request,python));this.queue=task.catch(()=>{});return task;}
 stop(){clearTimeout(this.idle);const child=this.child;this.child=null;if(child)child.kill();}
 dispose(){this.disposed=true;if(this.pending)this.pending.reject(Error('処理を終了しました。'));this.stop();}
 send(request,python){
  if(this.disposed)return Promise.reject(Error('画面は閉じられています。'));
  clearTimeout(this.idle);
  if(this.child&&this.python!==python)this.stop();
  if(!this.child){
   this.python=python;let buffer='',stderr='';
   const child=spawn(python,[this.script,'--worker'],{env:{...process.env,MPLBACKEND:'Agg',MPLCONFIGDIR:process.env.TMPDIR||'/tmp'}});this.child=child;
   const fail=error=>{if(this.child!==child)return;this.child=null;if(this.pending){const pending=this.pending;this.pending=null;pending.reject(error);}child.kill();};
   child.stdout.on('data',chunk=>{if(this.child!==child)return;buffer+=chunk;if(buffer.length>16*1024*1024){fail(Error('出力が16 MiBを超えました。'));return;}let end;while((end=buffer.indexOf('\n'))>=0){const line=buffer.slice(0,end);buffer=buffer.slice(end+1);if(!this.pending)continue;const pending=this.pending;this.pending=null;try{const result=JSON.parse(line);if(result.error)pending.reject(Error(result.error));else pending.resolve(result);}catch{pending.reject(Error('Python 応答が不正です。'+stderr));}}});
   child.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-8000);});
   child.on('error',error=>fail(Error('Python を起動できません: '+python+' '+error.message)));
   child.on('close',()=>fail(Error(stderr||'Python が終了しました。次の操作で再起動します。')));
   child.stdin.on('error',error=>fail(error));
  }
  return new Promise((resolve,reject)=>{
   const timer=setTimeout(()=>{this.pending=null;this.stop();reject(Error('120秒でタイムアウトしました。'));},120000);
   const finish=callback=>value=>{clearTimeout(timer);this.idle=setTimeout(()=>this.stop(),60000);this.idle.unref();callback(value);};
   this.pending={resolve:finish(resolve),reject:finish(reject)};
   this.child.stdin.write(JSON.stringify(request)+'\n');
  });
 }
}
module.exports={PythonWorker};
