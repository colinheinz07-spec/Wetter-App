"""Scoped regional native ICON-EU source transport regression."""
import contextlib,datetime as dt,hashlib,http.server,runpy,threading,urllib.error
from pathlib import Path
import numpy as np
m=runpy.run_path(str(Path(__file__).with_name('ingest-icon.py')))
Transport=m['RegionalFieldTransport'];raw=b'GRIB'+bytes(range(256))*100+b'7777'
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'; attempts={}
    def do_GET(self):
        n=self.attempts.get(self.path,0);self.attempts[self.path]=n+1
        status=503 if self.path=='/retry' and n==0 else 404 if self.path=='/missing' else 429 if self.path=='/throttle' else 200
        data=raw if status==200 else b''
        self.send_response(status);self.send_header('Content-Length',str(len(data)))
        if status==429:self.send_header('Retry-After','120')
        self.end_headers();self.wfile.write(data)
    def log_message(self,*a):pass
h=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
threading.Thread(target=h.serve_forever,daemon=True).start()
try:
    base=f'http://127.0.0.1:{h.server_port}'
    with Transport() as t:
        got=list(t.pool.map(t.get,[base+'/ok'+str(i) for i in range(8)]))
        assert got==[raw]*8 and len(t.sessions)<=4
        assert t.get(base+'/retry')==raw and Handler.attempts['/retry']==2
        for path,status in [('/missing',404),('/throttle',429)]:
            try:t.get(base+path);raise AssertionError('unexpected HTTP success')
            except urllib.error.HTTPError as e:assert e.code==status
            assert Handler.attempts[path]==1
finally:h.shutdown();h.server_close()
# Replay every configured source path through the unchanged field mapping
# and derived packing. Same inputs; only downloader route changes.
ns=m['_model_data'].__globals__
stamp='2026122712';hours=[0,1,80,81];core_hours=[0,1,81]
cfg=ns['MODELS']['icon-eu'];cfg.update(hours=hours,bounds=(3.8,4.0,46.3,46.5))
class Sampler:
    def metadata(self):return {'type':'unstructured_grid','uuid':'1'*32,'mapping':'nearest-cell-center','maxDistanceKm':10.5}
ns['make_sampler']=lambda *args:Sampler()
ns['listing']=lambda model,stamp,v:{(stamp,h):f'{v}/{h}' for h in hours if h!=80 or v in ('u_10m','v_10m','vmax_10m')}
ns['pressure_listing']=lambda model,stamp,v,levels:{(stamp,h,l):f'{v}/{h}/{l}' for h in core_hours for l in levels}
offers={v:ns['listing']('icon-eu',stamp,v) for v in ns['VARIABLES']}
def sample(sampler,url,stamp,h,variable,interval=None,*,level=None,downloader=None):
    if downloader:assert downloader(url)==url.encode()
    x,y=ns['native_axes']('icon-eu',cfg);a=np.arange(len(x)*len(y),dtype=float).reshape(len(y),len(x))
    return a+.01*len(variable)+h+(level or 0)
ns['sample_field']=sample
def replay(transport=None):
    rows={}
    out=ns['_model_data']('icon-eu',(stamp,offers),native=True,sink=lambda g,h,f,s:rows.update({h:(g,f,s)}),core_hours=core_hours,transport=transport)
    return rows,out['sourceGrid']
class Fake:
    def __init__(self):self.pool=ns['concurrent'].futures.ThreadPoolExecutor(max_workers=4)
    def get(self,url):return url.encode()
fake=Fake()
try:assert replay()==replay(fake)
finally:fake.pool.shutdown()
print('PASS: exact bytes, <=4 worker sessions, bounded 503 retry, permanent404 and long Retry-After stop; all regional field mappings/grid/values exact under identical source replay')
