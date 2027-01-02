"""Archived D2-21 original source cells, +21/+22. No artificial snowfall values."""
import base64,gzip,json,runpy,tempfile
from pathlib import Path
import numpy as np
HERE=Path(__file__).parent
api=runpy.run_path(str(HERE/'native-point.py'))
fixture=json.loads((HERE/'native-mass-20270101-fixture.json').read_text())
raw=lambda h:{k:np.array(v,dtype='f8').reshape(2,2) for k,v in fixture['raw'][str(h)].items()}
a,b=raw(21),raw(22)
mask,water,solid=api['native_interval_mass'](a,b)
assert mask.all()
assert water.ravel().tolist()==[.0234375,.015625,.0078125,.078125]
assert solid.ravel().tolist()==[0.,.0009765625,.0009765625,.0411376953125]
packed=base64.b64decode(api['encode_native_mass_tile'](mask,water,solid))
assert packed[0]==15
decoded=np.frombuffer(packed[1:],dtype='u1').reshape(8,4).T.copy().view('<f4').reshape(-1,2)
assert np.array_equal(decoded,np.column_stack((water.ravel(),solid.ravel())))
bad={k:v.copy() for k,v in b.items()};bad['snowConTotal'][0,0]=a['snowConTotal'][0,0]-.001
assert not api['native_interval_mass'](a,bad)[0][0,0]
bad['snowConTotal'][0,0]=a['snowConTotal'][0,0]+1.
assert not api['native_interval_mass'](a,bad)[0][0,0]
assert api['native_interval_mass'](a,{'rainTotal':b['rainTotal']}) is None
assert api['native_interval_mass'](a,a) is None
assert api['native_interval_mass'](a,{k:np.full_like(v,np.nan) for k,v in b.items()}) is None
print('PASS archived native trace precipitation / snow-water, exact float32 codec, negative and missing source components excluded')
