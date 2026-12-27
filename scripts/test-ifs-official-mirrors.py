import ast,datetime as dt,http.client,runpy,urllib.error
from pathlib import Path
from email.message import Message
root=Path(__file__).parent
p=root/'ingest-native-maps.py';tree=ast.parse(p.read_text());selected={'IFSCyclePending','ecmwf_native_index_source'}
module=ast.Module(body=[n for n in tree.body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in selected],type_ignores=[])
ns=dict(urllib=urllib,http=http);exec(compile(module,str(p),'exec'),ns);native=ns['ecmwf_native_index_source'];pending=ns['IFSCyclePending'];combined=runpy.run_path(str(root/'ecmwf-transport.py'))['combined_ifs_index']
primary='https://data.ecmwf.int/forecasts/20261227/00z/ifs/0p25/oper/20261227000000-360h-oper-fc';gcs='https://storage.googleapis.com/ecmwf-open-data/';aws='https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/'
body=b'{"param":"tp","_offset":123,"_length":456}\n'
def reader(states):
 calls=[]
 def get(url):
  calls.append(url);i=len(calls)-1;x=states[i]
  if x==200:return body
  if x=='timeout':raise TimeoutError('timed out')
  headers=Message()
  if isinstance(x,tuple):x,hold=x;headers['Retry-After']=hold
  raise urllib.error.HTTPError(url,x,'',headers,None)
 return get,calls
def fail(fn,states,expected):
 get,calls=reader(states)
 try:fn(get,primary)
 except Exception as e:assert isinstance(e,expected),(type(e),expected);return e,calls
 raise AssertionError('unexpected success')
for fn in [native,combined]:
 get,calls=reader([404,200]);v=fn(get,primary);assert len(calls)==2 and calls[1].startswith(gcs)
 if fn is native:assert v==(calls[1].removesuffix('.index'),body)
 else:assert v[0]['_base']==calls[1].removesuffix('.index') and v[0]['_offset']==123
 get,calls=reader(['timeout',404,200]);v=fn(get,primary);assert len(calls)==3 and calls[-1].startswith(aws)
 for code in [401,403,429,(503,'60'),(404,'20')]:
  e,calls=fail(fn,[code],urllib.error.HTTPError);assert len(calls)==1
 e,calls=fail(fn,[404,404,404],urllib.error.HTTPError);assert e.code==404 and len(calls)==3
 e,calls=fail(fn,['timeout',404,503],pending if fn is native else urllib.error.HTTPError);assert len(calls)==3
 if fn is combined:assert e.code==503
print('PASS primary 404/transient mirrors, exact range-base origin, high transport exhaustion reaches existing checked 0.25 fallback; no 401/403/429 or Retry-After bypass')
