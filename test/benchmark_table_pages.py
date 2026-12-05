import json,subprocess,tempfile,time,statistics,sys
from pathlib import Path
if len(sys.argv)!=2:raise SystemExit('Usage: python test/benchmark_table_pages.py BASELINE_PYTHON_DIRECTORY')
result={'operation':'50-row table paging, resident JSONL worker; first page excluded','rows':30000,'columns':12,'repetitions':7,'python':sys.version.split()[0],'results':{}}
with tempfile.TemporaryDirectory() as directory:
 path=Path(directory)/'data.csv'
 with path.open('w') as f:
  f.write(','.join('c'+str(j) for j in range(12))+'\n')
  for i in range(30000):f.write(','.join(str(i+j) for j in range(12))+'\n')
 for label,script in [('0.9.0',str(Path(sys.argv[1])/'backend.py')),('current',str(Path(__file__).resolve().parents[1]/'python'/'backend.py'))]:
  process=subprocess.Popen([sys.executable,script,'--worker'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
  def call(offset,commands):
   start=time.perf_counter();process.stdin.write(json.dumps({'action':'tablePage','path':str(path),'offset':offset,'commands':commands})+'\n');process.stdin.flush();response=json.loads(process.stdout.readline());assert 'error' not in response,response;return time.perf_counter()-start
  stats={}
  for name,commands in [('plain',[]),('with_calculation',['double = c0 * 2'])]:
   call(0,commands)
   times=[call(i*50,commands) for i in range(1,8)]
   stats[name]={'median_seconds':round(statistics.median(times),6),'samples_seconds':[round(t,6) for t in times]}
  result['results'][label]=stats;process.terminate();process.wait()
print(json.dumps(result,indent=2))
