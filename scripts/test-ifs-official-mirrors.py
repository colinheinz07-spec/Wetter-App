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

# The 12Z actual official 0.25 degree +0 GCS index (2026-12-27):
# 41920 bytes SHA256 8175e88376f91ef10ae8e3e540cbb24abd36178684ee128372f3f8d46b9787c4.
# The unique 2t row's range returned 206, 315322 bytes SHA256
# 75050f3a00ddfddbdb6a581e2f943419421e2b3bfaa100603dd56bf3fff47c27.
# GRIB2 sections confirmed 12Z/lead0, temperature at 2m, 0.25 degree.
transport=runpy.run_path(str(root/'ecmwf-transport.py'))
import json
Recovery=transport['TemperatureRangeRecovery']
check_index=transport['temperature_index_entry']
check_grib=transport['validate_temperature_grib']
get_once=transport['get_mirror_once']
r=dt.datetime(2026,12,27,12,tzinfo=dt.timezone.utc)
suffix='20261227/12z/ifs/0p25/oper/20261227120000-0h-oper-fc'
base='https://data.ecmwf.int/forecasts/'+suffix
g=gcs+suffix
a=aws+suffix
actual={'domain':'g','date':'20261227','time':'1200','expver':'0001','class':'od','type':'fc',
        'stream':'oper','step':'0','levtype':'sfc','param':'2t','_offset':897299,'_length':315322}
assert check_index([actual],r,0)==actual
# Different synthetic ranges at origin vs alternate demonstrate no copied offsets.
blob=b'GRIB'+b'\0\0\0\2'+(24).to_bytes(8,'big')+b'test7777'
original={**actual,'_base':base,'_offset':3,'_length':len(blob)}
alternative={**actual,'_offset':22,'_length':len(blob)}
spec=('temp2',1,-273.15)
class Decoder:
 def __init__(self, changes=None):
  self.values=dict(shortName='2t',typeOfLevel='heightAboveGround',units='K',gridType='regular_ll',
                   paramId=167,level=2,dataDate=20261227,dataTime=1200,startStep=0,endStep=0,
                   iDirectionIncrementInDegrees=.25,jDirectionIncrementInDegrees=.25)
  self.values.update(changes or {});self.released=0
 def codes_new_from_message(self, body):assert body==blob;return 1
 def codes_get(self,gid,key):return self.values[key]
 codes_get_long=codes_get;codes_get_double=codes_get
 def codes_release(self,gid):self.released+=1

def error(code, retry=None):
 headers=Message()
 if retry:headers['Retry-After']=retry
 return urllib.error.HTTPError(g,code,'',headers,None)
def scenario(rows=None, initial=None, alt_error=None, decoder=None, source=None):
 calls=[];dec=decoder or Decoder();rows=[alternative] if rows is None else rows
 def fetch(url,*args):
  calls.append((url,*args))
  if alt_error:raise alt_error
  if url.endswith('.index'):return ('\n'.join(json.dumps(x) for x in rows)+'\n').encode()
  return blob
 def ordinary(row,spec,run,hour,*,blob=None):
  calls.append(('sample',row['_base'],row['_offset'],blob is not None))
  return 'temp2','validated output'
 def original_fetch(url,offset,length):
  calls.append(('range',url,offset,length))
  raise initial or http.client.RemoteDisconnected('remote disconnect')
 chosen=source or original; recovery=Recovery(fetch)
 return lambda:recovery.sample(ordinary,chosen,spec,r,0,base,dec,original_fetch=original_fetch),calls,dec,recovery
def rejected(fn):
 try:fn()
 except Exception as e:return e
 raise AssertionError('unexpected success')

f,c,d,rec=scenario();assert f()==('temp2','validated output')
assert c==[('range',base+'.grib2',3,len(blob)),(g+'.index',),(g+'.grib2',22,len(blob)),('sample',g,22,True)]
assert d.released==1 and rec.attempts==1
f,c,d,rec=scenario(source={**original,'_base':g});assert f()[0]=='temp2' and c[1:3]==[(a+'.index',),(a+'.grib2',22,len(blob))]
for changes in [dict(date='20261226'),dict(time='0600'),dict(step='6'),dict(type='cf'),dict(stream='enfo'),dict(param='2d'),dict(levtype='pl'),dict(levelist='850'),dict(_offset=-1),dict(_length=0),dict(_length=3*1024*1024)]:
 f,c,d,rec=scenario(rows=[{**alternative,**changes}]);rejected(f);assert len(c)==2
for rows in [[alternative,alternative],[alternative,{**alternative,'param':'2d','_offset':23}]]:
 f,c,d,rec=scenario(rows=rows);rejected(f);assert len(c)==2
for changes in [dict(shortName='2d'),dict(paramId=168),dict(level=10),dict(units='C'),dict(dataDate=20261226),dict(dataTime=600),dict(endStep=6),dict(startStep=6),dict(iDirectionIncrementInDegrees=.1),dict(jDirectionIncrementInDegrees=.5)]:
 f,c,d,rec=scenario(decoder=Decoder(changes));rejected(f);assert len(c)==3 and d.released==1
for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
 f,c,d,rec=scenario(initial=fault);rejected(f);assert len(c)==1 and rec.attempts==0
for fault in [TimeoutError('timeout'),http.client.IncompleteRead(b'',10),ConnectionResetError('reset'),urllib.error.URLError(TimeoutError('timeout'))]:
 f,c,d,rec=scenario(initial=fault);assert f()[0]=='temp2'
for fault in [error(401),error(403),error(429),error(503,'30')]:
 f,c,d,rec=scenario(alt_error=fault);rejected(f);rejected(f);assert rec.attempts==1 and len(c)==3
f,c,d,rec=scenario()
for q in range(4):assert f()[0]=='temp2'
rejected(f);assert rec.attempts==4 and len(c)==17
for corrupt in [b'',blob[:-1],blob[:8]+(100).to_bytes(8,'big')+blob[16:]]:
 rejected(lambda:check_grib(corrupt,r,0,Decoder()))

# The bounded one-request alternate transport refuses complete-file responses,
# wrong offsets/total length, truncated or too-long body and redirect retries.
class Response:
 def __init__(self,status,cr,body):self.status=status;self.headers={'Content-Range':cr};self.body=body
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def read(self,n):return self.body[:n]
def fake_once(status,cr,body,offset=22,length=len(blob)):
 seen=[]
 def op(req,timeout):
  seen.append((req.full_url,dict(req.header_items()),timeout))
  return Response(status,cr,body)
 fn=lambda:get_once(g+'.grib2',offset,length,open_url=op)
 return fn,seen
f,c=fake_once(206,'bytes 22-45/90',blob);assert f()==blob and len(c)==1 and c[0][1]['Range']=='bytes=22-45'
for status,cr,body in [(200,'bytes 22-45/90',blob),(206,'bytes 3-26/90',blob),(206,'bytes 22-45/45',blob),(206,'bytes 22-45/*',blob),(206,'bytes 22-45/90',blob[:-1]),(206,'bytes 22-45/90',blob+b'x'),(302,'',blob)]:
 f,c=fake_once(status,cr,body);rejected(f);assert len(c)==1
f,c=fake_once(200,'',b'x'*128001,None,None);rejected(f);assert len(c)==1
recovery=Recovery(lambda *args: (_ for _ in ()).throw(AssertionError('unexpected alternate request')))
def good_range(url,offset,length):return blob
def bad_decode(*args,**kwargs):raise TimeoutError('decoder timeout must not trigger recovery')
assert isinstance(rejected(lambda:recovery.sample(bad_decode,original,spec,r,0,base,Decoder(),original_fetch=good_range)),TimeoutError)
assert recovery.attempts==0
assert recovery.sample(lambda *args,**kwargs:kwargs['blob'],original,spec,r,0,base,Decoder(),original_fetch=good_range)==blob
assert transport['NoMirrorRedirect']().redirect_request(None,None,None,None,None,None) is None
print('PASS bounded independent 2t range recovery, exact metadata/GRIB identity and request/attempt/provider block guards')

# Exact source 2026-12-30 06 UTC +6h, 0.25° eastward 10m wind.
# Primary and GCS index SHA256 1a17a8343bcb77a05b1e41292ac41ede21912e5f12cd0d154e459f2eda57e0fc.
# 191 contiguous ranges, u10 20505489+732324, exact primary/GCS GRIB SHA
# 2a43ea18c385c356eb4015c46fb201e64ae66666c7102b0e9f502e88725651a6.
wr=dt.datetime(2026,12,30,6,tzinfo=dt.timezone.utc);wh=6
wsuffix='20261230/06z/ifs/0p25/oper/20261230060000-6h-oper-fc'
wb='https://data.ecmwf.int/forecasts/'+wsuffix;wg=gcs+wsuffix
wspec=('u10',1,0)
wrow=dict(domain='g',date='20261230',time='0600',expver='0001',type='fc',stream='oper',step='6',levtype='sfc',param='10u',_offset=0,_length=len(blob))
wrow['class']='od'
wlabels=dict(shortName='10u',paramId=165,level=10,units='m s**-1',dataDate=20261230,dataTime=600,startStep=6,endStep=6)
def wscenario(rows=None,initial=None,alt_error=None,changes=None,source=None,success=False):
 calls=[];dec=Decoder({**wlabels,**(changes or {})});source=source or {**wrow,'_base':wb};rows=[wrow] if rows is None else rows
 def fetch(url,*args):
  calls.append((url,*args))
  if alt_error:raise alt_error
  if url.endswith('.index'):return ('\n'.join(json.dumps(x) for x in rows)+'\n').encode()
  return blob
 def ordinary(row,spec,run,hour,*,blob=None):
  calls.append(('sample',row['_base'],spec[0],blob is not None));return spec[0],blob
 def original_fetch(url,offset,length):
  calls.append(('range',url,offset,length))
  if success:return blob
  raise initial or http.client.RemoteDisconnected('Remote end closed connection without response')
 rec=Recovery(fetch)
 return lambda:rec.sample(ordinary,source,wspec,wr,wh,wb,dec,original_fetch=original_fetch),calls,dec,rec
f,c,d,rec=wscenario();assert f()==('u10',blob);assert c==[('range',wb+'.grib2',0,len(blob)),(wg+'.index',),(wg+'.grib2',0,len(blob)),('sample',wg,'u10',True)]
assert rec.wind_attempts==1 and rec.attempts==0 and d.released==1;rejected(f);assert rec.wind_attempts==1 and len(c)==5
f,c,d,rec=wscenario(success=True);assert f()==('u10',blob) and len(c)==2 and rec.wind_attempts==0 and d.released==0
for mod in [dict(date='20261229'),dict(time='1200'),dict(step='3'),dict(levtype='pl'),dict(param='10v'),dict(_offset=5),dict(_length=len(blob)+1),dict(domain='r'),dict(expver='0002')]:
 f,c,d,rec=wscenario(rows=[{**wrow,**mod}]);rejected(f);assert len(c)==2 and rec.wind_attempts==1
for rows in [[wrow,wrow],[wrow,{**wrow,'param':'2d','_offset':len(blob)-1}],[wrow,{**wrow,'param':'2d','_offset':len(blob)+1}]]:
 f,c,d,rec=wscenario(rows=rows);rejected(f);assert len(c)==2
for mod in [dict(shortName='10v'),dict(paramId=166),dict(level=2),dict(units='km h**-1'),dict(dataDate=20261229),dict(dataTime=1200),dict(startStep=3),dict(endStep=3),dict(iDirectionIncrementInDegrees=.1),dict(jDirectionIncrementInDegrees=.1)]:
 f,c,d,rec=wscenario(changes=mod);rejected(f);assert len(c)==3 and d.released==1
for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
 f,c,d,rec=wscenario(initial=fault);rejected(f);assert len(c)==1 and rec.wind_attempts==0
for fault in [error(401),error(403),error(429),error(503,'30')]:
 f,c,d,rec=wscenario(alt_error=fault);rejected(f);rejected(f);assert len(c)==3 and rec.wind_attempts==1 and rec.blocked
f,c,d,rec=wscenario(source={**wrow,'_base':wb.replace('/0p25/','/0p1/')});assert f()==('u10',None) and len(c)==1 and rec.wind_attempts==0
for field in ('gust',):
 rec=Recovery(lambda *_:(_ for _ in ()).throw(AssertionError('unexpected alternate request')))
 assert rec.sample(lambda row,spec,*args:spec[0],{**wrow,'_base':wb},(field,1,0),wr,wh,wb,Decoder(wlabels),original_fetch=lambda *_:(_ for _ in ()).throw(AssertionError('unexpected intercept')))==field
 assert rec.wind_attempts==rec.attempts==0
rec=Recovery(lambda *_:(_ for _ in ()).throw(AssertionError('unexpected alternate request')))
assert isinstance(rejected(lambda:rec.sample(lambda *args,**kwargs:(_ for _ in ()).throw(TimeoutError('decoder timeout')), {**wrow,'_base':wb},wspec,wr,wh,wb,Decoder(wlabels),original_fetch=lambda *_:blob)),TimeoutError)
assert rec.wind_attempts==rec.attempts==0
print('PASS bounded independent u10 recovery, exact contiguous alternate index and GRIB height/units/run/grid, one recovery per importer, unaffected fields/0.1°, no provider-block bypass.')

# 30 Dec 12 UTC IFS compact +24/+30 total cloud: exact source range
# independently retrieved after the observed remote disconnects. +24: 17251847+469579,
# +30: 19830371+466579. Actual primary/GCS GRIB SHA256 respectively
# 628f20ef5716416bbc8b2e62228517077dbac3b1a28ee46f0124aff1f4126774
# 31e2cbd4e20f7cba7c8cf131d82cddc8fb9db9c00485c971f7f5b262b08dcf71.
# Network-free transport controls use an explicitly synthetic framed message.
cr=dt.datetime(2026,12,30,12,tzinfo=dt.timezone.utc);ch=24
csuffix='20261230/12z/ifs/0p25/oper/20261230120000-24h-oper-fc'
cb='https://data.ecmwf.int/forecasts/'+csuffix;cg=gcs+csuffix
cspec=('cloud',100,0)
crow=dict(domain='g',date='20261230',time='1200',expver='0001',type='fc',stream='oper',step='24',levtype='sfc',param='tcc',_offset=0,_length=len(blob));crow['class']='od'
clabels=dict(shortName='tcc',paramId=164,typeOfLevel='entireAtmosphere',level=0,units='(0 - 1)',dataDate=20261230,dataTime=1200,startStep=24,endStep=24)
def cscenario(rows=None,initial=None,alt_error=None,changes=None,source=None,success=False):
 calls=[];dec=Decoder({**clabels,**(changes or {})});source=source or {**crow,'_base':cb};rows=[crow] if rows is None else rows
 def fetch(url,*args):
  calls.append((url,*args))
  if alt_error:raise alt_error
  if url.endswith('.index'):return ('\n'.join(json.dumps(x) for x in rows)+'\n').encode()
  return blob
 def ordinary(row,spec,run,hour,*,blob=None):
  calls.append(('sample',row['_base'],spec[0],blob is not None));return spec[0],blob
 def original_fetch(url,offset,length):
  calls.append(('range',url,offset,length))
  if success:return blob
  raise initial or http.client.RemoteDisconnected('Remote end closed connection without response')
 rec=Recovery(fetch)
 return lambda:rec.cloud_sample(ordinary,source,cspec,cr,ch,cb,dec,original_fetch=original_fetch),calls,dec,rec
f,c,d,rec=cscenario();assert f()==('cloud',blob);assert c==[('range',cb+'.grib2',0,len(blob)),(cg+'.index',),(cg+'.grib2',0,len(blob)),('sample',cg,'cloud',True)]
assert f()==('cloud',blob);assert rec.cloud_attempts==2 and rec.attempts==rec.wind_attempts==0 and d.released==2;rejected(f);assert rec.cloud_attempts==2 and len(c)==9
f,c,d,rec=cscenario(success=True);assert f()==('cloud',blob) and len(c)==2 and rec.cloud_attempts==0
for mod in [dict(date='20261229'),dict(time='0600'),dict(step='30'),dict(levtype='pl'),dict(param='lcc'),dict(_offset=5),dict(_length=len(blob)+1),dict(domain='r'),dict(expver='0002')]:
 f,c,d,rec=cscenario(rows=[{**crow,**mod}]);rejected(f);assert len(c)==2
for rows in [[crow,crow],[crow,{**crow,'param':'2d','_offset':len(blob)-1}],[crow,{**crow,'param':'2d','_offset':len(blob)+1}]]:
 f,c,d,rec=cscenario(rows=rows);rejected(f);assert len(c)==2
for mod in [dict(shortName='lcc'),dict(paramId=166),dict(typeOfLevel='heightAboveGround'),dict(level=2),dict(units='%'),dict(dataDate=20261229),dict(dataTime=600),dict(startStep=30),dict(endStep=30),dict(iDirectionIncrementInDegrees=.1),dict(jDirectionIncrementInDegrees=.1)]:
 f,c,d,rec=cscenario(changes=mod);rejected(f);assert len(c)==3 and d.released==1
for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
 f,c,d,rec=cscenario(initial=fault);rejected(f);assert len(c)==1 and rec.cloud_attempts==0
for fault in [error(401),error(403),error(429),error(503,'30')]:
 f,c,d,rec=cscenario(alt_error=fault);rejected(f);rejected(f);assert len(c)==3 and rec.cloud_attempts==1 and rec.blocked
f,c,d,rec=cscenario(source={**crow,'_base':cb.replace('/0p25/','/0p1/')});assert f()==('cloud',None) and len(c)==1 and rec.cloud_attempts==0
rec=Recovery(lambda *_:(_ for _ in ()).throw(AssertionError('unexpected alternate request')))
assert isinstance(rejected(lambda:rec.cloud_sample(lambda *args,**kwargs:(_ for _ in ()).throw(TimeoutError('decoder timeout')), {**crow,'_base':cb},cspec,cr,ch,cb,Decoder(clabels),original_fetch=lambda *_:blob)),TimeoutError)
assert rec.cloud_attempts==0
print('PASS bounded independent total-cloud recovery (2 per compact IFS importer), exact index/range/GRIB identity, unaffected native/AI and no provider-block bypass.')

# 31 Dec 06 UTC short +6: both original and alternate complete index hashes
# edbe6d1eaf3bd1233d0380a59a62453dd28936ede964c456d7e588773b35b114.
# Actual 2d 24811339+330663, sd 25142002+104097, exact primary/GCS GRIB bytes.
# Controlled synthetic failures check the bounded alternate route, not a weather forecast.
sr=dt.datetime(2026,12,31,6,tzinfo=dt.timezone.utc);sh=6
sb='https://data.ecmwf.int/forecasts/20261231/06z/ifs/0p25/oper/20261231060000-6h-oper-fc';sg=gcs+sb.split('/forecasts/')[1]
srows=[];sfields=[('dew','2d',168,'heightAboveGround',2,'K',-273.15,1),('snowWater','sd',141,'surface',0,'m of water equivalent',0,1000)]
for i,(key,param,pid,lt,lev,unit,shift,factor) in enumerate(sfields):
 row=dict(domain='g',date='20261231',time='0600',expver='0001',type='fc',stream='oper',step='6',levtype='sfc',param=param,_offset=i*len(blob),_length=len(blob));row['class']='od';srows.append(row)
for i,(key,param,pid,lt,lev,unit,shift,factor) in enumerate(sfields):
 sspec=(key,factor,shift);srow=srows[i]
 labels=dict(shortName=param,paramId=pid,typeOfLevel=lt,level=lev,units=unit,dataDate=20261231,dataTime=600,startStep=6,endStep=6,Ni=1440,Nj=721)
 def sscenario(rows=None,initial=None,alt_error=None,changes=None,source=None,success=False):
  calls=[];dec=Decoder({**labels,**(changes or {})});source=source or {**srow,'_base':sb};rows=srows if rows is None else rows
  def fetch(url,*args):
   calls.append((url,*args))
   if alt_error:raise alt_error
   if url.endswith('.index'):return ('\n'.join(json.dumps(x) for x in rows)+'\n').encode()
   return blob
  def ordinary(row,spec,run,hour,*,blob=None):
   calls.append(('sample',row['_base'],spec[0],blob is not None));return spec[0],blob
  def original_fetch(url,offset,length):
   calls.append(('range',url,offset,length))
   if success:return blob
   raise initial or http.client.RemoteDisconnected('Remote end closed connection without response')
  rec=Recovery(fetch)
  return lambda:rec.short_water_sample(ordinary,source,sspec,sr,sh,sb,dec,original_fetch=original_fetch),calls,dec,rec
 f,c,d,rec=sscenario();assert f()==(key,blob);assert c==[('range',sb+'.grib2',i*len(blob),len(blob)),(sg+'.index',),(sg+'.grib2',i*len(blob),len(blob)),('sample',sg,key,True)]
 rejected(f);assert rec.short_water_attempts=={key} and len(c)==5 and d.released==1
 f,c,d,rec=sscenario(success=True);assert f()==(key,blob) and len(c)==2 and not rec.short_water_attempts
 for mod in [dict(date='20261230'),dict(time='1200'),dict(step='3'),dict(levtype='pl'),dict(param='tp'),dict(_offset=5),dict(_length=len(blob)+1),dict(domain='r'),dict(expver='0002')]:
  rows=[{**x,**mod} if j==i else x for j,x in enumerate(srows)]
  f,c,d,rec=sscenario(rows=rows);rejected(f);assert len(c)==2
 for rows in [srows+[srow],srows+[{**srow,'param':'tcc','_offset':len(blob)-1}],srows+[{**srow,'param':'tcc','_offset':len(blob)*2+1}]]:
  f,c,d,rec=sscenario(rows=rows);rejected(f);assert len(c)==2
 for mod in [dict(shortName='tp'),dict(paramId=166),dict(typeOfLevel='isobaricInhPa'),dict(level=850),dict(units='%'),dict(dataDate=20261230),dict(dataTime=1200),dict(startStep=3),dict(endStep=3),dict(iDirectionIncrementInDegrees=.1),dict(jDirectionIncrementInDegrees=.1),dict(Ni=3600),dict(Nj=1801)]:
  f,c,d,rec=sscenario(changes=mod);rejected(f);assert len(c)==3 and d.released==1
 for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
  f,c,d,rec=sscenario(initial=fault);rejected(f);assert len(c)==1 and not rec.short_water_attempts
 for fault in [error(401),error(403),error(429),error(503,'30')]:
  f,c,d,rec=sscenario(alt_error=fault);rejected(f);rejected(f);assert len(c)==3 and rec.short_water_attempts=={key} and rec.blocked
 f,c,d,rec=sscenario(source={**srow,'_base':sb.replace('/0p25/','/0p1/')});assert f()==(key,None) and len(c)==1 and not rec.short_water_attempts
 rec=Recovery(lambda *_:(_ for _ in ()).throw(AssertionError('unexpected alternate request')))
 assert isinstance(rejected(lambda:rec.short_water_sample(lambda *args,**kwargs:(_ for _ in ()).throw(TimeoutError('decoder timeout')), {**srow,'_base':sb},sspec,sr,sh,sb,Decoder(labels),original_fetch=lambda *_:blob)),TimeoutError)
 assert not rec.short_water_attempts
print('PASS bounded IFS-short dew/snow water recovery, identity, exact range, no 0.1/AI bypass, no alternate on HTTP/decoder failures.')

# 2026-12-31 IFS 12Z fallback: actual GCS original index/GRIB identity:
# +0 MSL index SHA4af24d1462d6dc55c5cabd6543a50390528858bb5979982472f84d225680a869
# offset 8749898 length 516748, total 97823688, paramId 151, meanSea, Pa.
# +66 10v index SHA7c6ecba8ae31abff7a641283d88c3dd430ac0c262bb2837b638658d2747f7bc0
# offset 21106881 length 729700, total 100004083, paramId 166, 10m, m/s.
# These controlled synthetic bytes test transport, not real weather values.
core_run=dt.datetime(2026,12,31,12,tzinfo=dt.timezone.utc)
for spec,param,pid,lt,lev,unit,lead in [
    (('slp',.01,0),'msl',151,'meanSea',0,'Pa',0),
    (('v10',1,0),'10v',166,'heightAboveGround',10,'m s**-1',66),
]:
 cbase=f'https://data.ecmwf.int/forecasts/20261231/12z/ifs/0p25/oper/20261231120000-{lead}h-oper-fc'
 calt=gcs+cbase.split('/forecasts/')[1]
 row=dict(domain='g',date='20261231',time='1200',expver='0001',type='fc',stream='oper',step=str(lead),levtype='sfc',param=param,_offset=0,_length=len(blob));row['class']='od'
 tail={**row,'param':'2t','_offset':len(blob),'_length':10}
 labels=dict(shortName=param,paramId=pid,typeOfLevel=lt,level=lev,units=unit,dataDate=20261231,dataTime=1200,startStep=lead,endStep=lead,Ni=1440,Nj=721)
 def core_scenario(rows=None,initial=None,alt_error=None,changes=None,success=False,source=None):
  calls=[];dec=Decoder({**labels,**(changes or {})});source=source or {**row,'_base':cbase};rows=[row,tail] if rows is None else rows
  def fetch(url,*args,**kwargs):
   calls.append((url,*args,kwargs))
   if alt_error:raise alt_error
   if url.endswith('.index'):return ('\n'.join(json.dumps(x) for x in rows)+'\n').encode()
   return blob
  def ordinary(row,spec,run,hour,*,blob=None):calls.append(('sample',row['_base'],spec[0]));return blob
  def original_fetch(url,offset,length):
   calls.append(('range',url,offset,length))
   if success:return blob
   raise initial or http.client.RemoteDisconnected('Remote end closed connection without response')
  rec=Recovery(fetch)
  return lambda:rec.sample(ordinary,source,spec,core_run,lead,cbase,dec,original_fetch=original_fetch),calls,dec,rec
 f,c,d,rec=core_scenario();assert f()==blob and c[2]==(calt+'.grib2',0,len(blob),{'expected_total':len(blob)+10})
 assert d.released==1 and rec.core_attempts=={param};rejected(f);assert len(c)==5
 f,c,d,rec=core_scenario(success=True);assert f()==blob and len(c)==2 and not rec.core_attempts
 for mod in [dict(param='10u'),dict(step='3'),dict(time='0600'),dict(levtype='pl'),dict(domain='r'),dict(_offset=1),dict(_length=len(blob)+1)]:
  f,c,d,rec=core_scenario(rows=[{**row,**mod},tail]);rejected(f);assert len(c)==2
 for mod in [dict(paramId=165),dict(level=2),dict(units='K'),dict(startStep=3),dict(Ni=3600),dict(jDirectionIncrementInDegrees=.1)]:
  f,c,d,rec=core_scenario(changes=mod);rejected(f);assert len(c)==3 and d.released==1
 for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
  f,c,d,rec=core_scenario(initial=fault);rejected(f);assert len(c)==1 and not rec.core_attempts
 for fault in [error(401),error(403),error(429),error(503,'30')]:
  f,c,d,rec=core_scenario(alt_error=fault);rejected(f);rejected(f);assert len(c)==3 and rec.blocked
 f,c,d,rec=core_scenario(source={**row,'_base':cbase.replace('/0p25/','/0p1/')});assert f() is None and len(c)==1 and not rec.core_attempts
 # In particular no content-range with a different total than the full index.
 def open_wrong_total(req,timeout):return Response(206,f'bytes 0-{len(blob)-1}/{len(blob)+11}',blob)
 rejected(lambda:get_once(calt+'.grib2',0,len(blob),open_url=open_wrong_total,expected_total=len(blob)+10))
print('PASS bounded v10/MSL recovery, exact core identity, total index size, separate budgets, unchanged native and explicit provider refusal.')

# Actual 2027-01-01 00 UTC +12h native IFS v10: index SHA c12600c8...,
# offset 77824287, length 3572592, total 97207672, both ranges byte-identical
# SHA 7f6a16f5...; this offline test injects the recorded transport failure.
nr=dt.datetime(2027,1,1,0,tzinfo=dt.timezone.utc);nh=12
nb='https://data.ecmwf.int/forecasts/20270101/00z/ifs/0p25/oper/20270101000000-12h-oper-fc'
native_base=nb.replace('/0p25/','/0p1/')+'-sfc';nalt=gcs+native_base.split('/forecasts/')[1];naws=aws+native_base.split('/forecasts/')[1]
nrow=dict(domain='g',date='20270101',time='0000',expver='0001',type='fc',stream='oper',step='12',levtype='sfc',param='10v',_offset=0,_length=len(blob));nrow['class']='od'
ntail={**nrow,'param':'2t','_offset':len(blob),'_length':10}
labels=dict(shortName='10v',paramId=166,typeOfLevel='heightAboveGround',level=10,units='m s**-1',dataDate=20270101,dataTime=0,startStep=12,endStep=12,Ni=3600,Nj=1801,iDirectionIncrementInDegrees=.1,jDirectionIncrementInDegrees=.1)
nspec=('v10',1,0)
def native_scenario(rows=None,initial=None,alt_error=None,changes=None,success=False,source=None,ordinary_error=None):
 calls=[];dec=Decoder({**labels,**(changes or {})});source=source or {**nrow,'_base':native_base};rows=[nrow,ntail] if rows is None else rows
 def fetch(url,*args,**kwargs):
  calls.append((url,*args,kwargs))
  if alt_error:raise alt_error
  if url.endswith('.index'):return ('\n'.join(json.dumps(x) for x in rows)+'\n').encode()
  return blob
 def ordinary(row,spec,run,hour,*,blob=None):
  calls.append(('sample',row['_base'],spec[0],blob is not None))
  if ordinary_error:raise ordinary_error
  return blob
 def original_fetch(url,offset,length):
  calls.append(('range',url,offset,length))
  if success:return blob
  raise initial or http.client.RemoteDisconnected('Remote end closed connection without response')
 rec=Recovery(fetch)
 return lambda:rec.native_v10_sample(ordinary,source,nspec,nr,nh,nb,dec,original_fetch=original_fetch),calls,dec,rec
f,c,d,rec=native_scenario();assert f()==blob and c[2]==(nalt+'.grib2',0,len(blob),{'expected_total':len(blob)+10,'max_bytes':8*1024*1024})
assert d.released==1 and rec.native_v10_attempted;rejected(f);assert len(c)==5
f,c,d,rec=native_scenario(success=True);assert f()==blob and len(c)==2 and not rec.native_v10_attempted
f,c,d,rec=native_scenario(source={**nrow,'_base':nalt});assert f()==blob and c[1][0]==naws+'.index'
for mod in [dict(param='10u'),dict(step='3'),dict(time='1200'),dict(levtype='pl'),dict(domain='r'),dict(_offset=1),dict(_length=len(blob)+1),dict(_length=9*1024*1024),dict(date='20261231'),dict(expver='0002')]:
 f,c,d,rec=native_scenario(rows=[{**nrow,**mod},ntail]);rejected(f);assert len(c)==2
for rows in [[nrow,nrow], [nrow,{**ntail,'_offset':len(blob)+1}], [nrow,{**ntail,'_offset':1}]]:
 f,c,d,rec=native_scenario(rows=rows);rejected(f);assert len(c)==2
for mod in [dict(paramId=165),dict(level=2),dict(units='K'),dict(startStep=3),dict(endStep=6),dict(Ni=1440),dict(Nj=721),dict(jDirectionIncrementInDegrees=.25),dict(shortName='10u'),dict(dataDate=20261231)]:
 f,c,d,rec=native_scenario(changes=mod);rejected(f);assert len(c)==3 and d.released==1
for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
 f,c,d,rec=native_scenario(initial=fault);rejected(f);assert len(c)==1 and not rec.native_v10_attempted
for fault in [error(401),error(403),error(429),error(503,'30')]:
 f,c,d,rec=native_scenario(alt_error=fault);rejected(f);rejected(f);assert len(c)==3 and rec.blocked
for source in ['https://example.invalid/evil',nb,native_base.replace('-sfc','-pl'),native_base.replace('12h','6h')]:
 f,c,d,rec=native_scenario(source={**nrow,'_base':source});assert f() is None and len(c)==1 and not rec.native_v10_attempted
f,c,d,rec=native_scenario(success=True,ordinary_error=TimeoutError('decoder timeout'));rejected(f);assert len(c)==2 and not rec.native_v10_attempted
# max bytes is only relaxed on this bounded, independently validated field.
assert transport['wind_index_entry']([{**nrow,'_length':3572592}],nr,nh,param='10v',max_bytes=transport['MAX_NATIVE_V10_BYTES'])['_length']==3572592
rejected(lambda:transport['wind_index_entry']([{**nrow,'_length':3572592}],nr,nh,param='10v'))
print('PASS bounded native .1 v10 recovery, one exact SFC range, correct provider and model identity, no explicit refusal bypass, unchanged other recovery')

# Actual 2027-01-02 00Z failures (tp +12, tcc +12, 2d +18):
# primary/GCS complete independent indexes and exact original GRIB ranges
# matched. These tests exercise the recovery mechanism with controlled faults.
# Real-source replay additionally compares decoded fields to original GRIBs.
mr=dt.datetime(2027,1,2,0,tzinfo=dt.timezone.utc)
for mspec,(param,pid,lt,lev,unit,step_type) in transport['MAIN_025_FIELDS'].items():
 mh=18 if param=='2d' else 12
 mb=f'https://data.ecmwf.int/forecasts/20270102/00z/ifs/0p25/oper/20270102000000-{mh}h-oper-fc';mg=gcs+mb.split('/forecasts/')[1]
 mrow=dict(domain='g',date='20270102',time='0000',expver='0001',type='fc',stream='oper',step=str(mh),levtype='sfc',param=param,_offset=len(blob),_length=len(blob));mrow['class']='od'
 mrows=[{**mrow,'param':'proof-other','_offset':0},mrow,{**mrow,'param':'proof-after','_offset':2*len(blob)}]
 labels=dict(shortName=param,paramId=pid,typeOfLevel=lt,level=lev,units=unit,dataDate=20270102,dataTime=0,startStep=0 if step_type=='accum' else mh,endStep=mh,stepType=step_type,Ni=1440,Nj=721,numberOfDataPoints=1038240)
 def scenario(rows=None,initial=None,alt_error=None,changes=None,source=None,success=False):
  calls=[];dec=Decoder({**labels,**(changes or {})});source=source or {**mrow,'_base':mb};rows=mrows if rows is None else rows
  def fetch(url,*args,**kw):
   calls.append((url,args,kw))
   if alt_error:raise alt_error
   if url.endswith('.index'):return (chr(10).join(json.dumps(x) for x in rows)+chr(10)).encode()
   return blob
  def ordinary(row,spec,run,hour,*,blob=None):
   calls.append(('sample',row['_base'],spec[0],blob is not None));return spec[0],blob
  def original_fetch(url,offset,length):
   calls.append(('range',url,offset,length))
   if success:return blob
   raise initial or http.client.RemoteDisconnected('actual range failure class')
  rec=Recovery(fetch)
  return lambda:rec.main_025_sample(ordinary,source,mspec,mr,mh,mb,dec,original_fetch=original_fetch),calls,dec,rec
 f,c,d,rec=scenario();assert f()==(mspec[0],blob)
 assert c==[('range',mb+'.grib2',len(blob),len(blob)),(mg+'.index',(),{}),(mg+'.grib2',(len(blob),len(blob)),{'expected_total':3*len(blob)}),('sample',mg,mspec[0],True)]
 if param=='tcc':assert f()==(mspec[0],blob)
 rejected(f);assert d.released==(2 if param=='tcc' else 1)
 f,c,d,rec=scenario(success=True);assert f()==(mspec[0],blob) and len(c)==2 and not rec.main_025_attempts and rec.cloud_attempts==0
 for mod in [dict(date='20270101'),dict(time='1200'),dict(step='3'),dict(levtype='pl'),dict(param='z'),dict(_offset=5),dict(_length=len(blob)+1),dict(domain='r'),dict(expver='0002')]:
  f,c,d,rec=scenario(rows=[{**x,**mod} if x==mrow else x for x in mrows]);rejected(f);assert len(c)==2
 for rows in [mrows+[mrow],mrows[:-1]+[{**mrows[-1],'_offset':2*len(blob)-1}],mrows[:-1]+[{**mrows[-1],'_offset':2*len(blob)+1}]]:
  f,c,d,rec=scenario(rows=rows);rejected(f);assert len(c)==2
 for mod in [dict(shortName='z'),dict(paramId=166),dict(typeOfLevel='isobaricInhPa'),dict(level=850),dict(units='%'),dict(dataDate=20270101),dict(dataTime=1200),dict(startStep=3),dict(endStep=3),dict(stepType='avg'),dict(iDirectionIncrementInDegrees=.1),dict(jDirectionIncrementInDegrees=.1),dict(Ni=3600),dict(Nj=1801),dict(numberOfDataPoints=1)]:
  f,c,d,rec=scenario(changes=mod);rejected(f);assert len(c)==3 and d.released==1
 for fault in [error(401),error(403),error(429),error(503,'60'),ValueError('bad decoder'),urllib.error.URLError('DNS'),OSError('local failure')]:
  f,c,d,rec=scenario(initial=fault);rejected(f);assert len(c)==1 and not rec.main_025_attempts and rec.cloud_attempts==0
 for fault in [error(401),error(403),error(429),error(503,'30')]:
  f,c,d,rec=scenario(alt_error=fault);rejected(f);rejected(f);assert len(c)==3 and rec.blocked
 f,c,d,rec=scenario(source={**mrow,'_base':mb.replace('/0p25/','/0p1/')});assert f()==(mspec[0],None) and len(c)==1 and not rec.main_025_attempts
 rec=Recovery(lambda *_:(_ for _ in ()).throw(AssertionError('unexpected alternate request')))
 assert isinstance(rejected(lambda:rec.main_025_sample(lambda *args,**kwargs:(_ for _ in ()).throw(TimeoutError('decoder timeout')), {**mrow,'_base':mb},mspec,mr,mh,mb,Decoder(labels),original_fetch=lambda *_:blob)),TimeoutError)
 assert not rec.main_025_attempts and rec.cloud_attempts==0
print('PASS main IFS .25 dew/tcc/tp recovery exact source identity, cumulative precipitation interval, strict total bytes, bounded retries, no explicit refusal bypass.')

# Exercise the actual load_ingester routing without any network or decoder
# dependencies. A native .1 or AI field must never use main .25 recovery.
routes=[]
class Routes:
 def __getattr__(self,key):
  return lambda ordinary,row,spec,run,hour,*_:(routes.append(key),key)[1]
loader=transport['load_ingester'];g=loader.__globals__
old_recovery=g['TemperatureRangeRecovery'];old_run_path=g['runpy'].run_path
namespace=dict(PRODUCT='ifs',NATIVE_STEP=None,ec=None)
exec('def get(*args):pass\ndef index(*args):pass\ndef sample(*args):return "ordinary"\ndef file_base(*args):return "base"',namespace)
fake_api={k:namespace[k] for k in ('get','index','sample','file_base')}
try:
 g['TemperatureRangeRecovery']=Routes;g['runpy'].run_path=lambda *_:fake_api
 api=loader()
 for prod in ('ifs','aifs','aifs-ens-control'):
  namespace['PRODUCT']=prod
  for cycle in (0,6,12,18):
   r=dt.datetime(2027,1,2,cycle,tzinfo=dt.timezone.utc)
   for spacing in (None,.25,.1):
    namespace['NATIVE_STEP']=spacing
    for spec in (('cloud',100,0),('rainTotal',1000,0),('dew',1,-273.15),('snowWater',1000,0),('v10',1,0),('u10',1,0),('temp2',1,-273.15)):
     got=api['sample']({},spec,r,12);key=spec[0];exp='ordinary' if prod!='ifs' else 'sample'
     if prod=='ifs':
      if spacing==.1 and cycle in (0,12) and key=='v10':exp='native_v10_sample'
      elif spacing in (None,.25) and cycle in (6,18) and key in ('dew','snowWater'):exp='short_water_sample'
      elif spacing in (None,.25) and cycle in (0,12) and key in ('dew','rainTotal','cloud'):exp='main_025_sample'
      elif spacing is None and key=='cloud':exp='cloud_sample'
     assert got==exp,(prod,spacing,cycle,spec,got,exp)
finally:
 g['TemperatureRangeRecovery']=old_recovery;g['runpy'].run_path=old_run_path
print('PASS 252 routing cases, main/short/compact/native/AI separation')
