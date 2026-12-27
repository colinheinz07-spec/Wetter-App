"""RUC hail transport recovery; no extra provider requests in tests."""
import importlib.util
import pathlib
from unittest.mock import patch
import http.client
from urllib.error import URLError, HTTPError
import numpy as np
p=pathlib.Path(__file__).with_name('ingest-ruc-hail.py')
spec=importlib.util.spec_from_file_location('hail',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Response:
    def __init__(self,data):self.data=data
    def __enter__(self):return self
    def __exit__(self,*_):return False
    def read(self):return self.data

for error in (http.client.RemoteDisconnected('closed'),ConnectionResetError(),TimeoutError(),URLError(TimeoutError()),http.client.IncompleteRead(b'incomplete',3)):
    m._RETRY_REMAINING=4
    with patch.object(m,'urlopen',side_effect=[error,Response(b'original')]) as opener,patch.object(m.time,'sleep') as sleep:
        assert m.get('https://example.invalid/field')==b'original'
        assert opener.call_count==2 and all(c.args[0].full_url=='https://example.invalid/field' for c in opener.call_args_list)
        sleep.assert_called_once_with(3)
    assert m._RETRY_REMAINING==3
for code in (403,404,429,503):
    m._RETRY_REMAINING=4
    error=HTTPError('https://example.invalid/field',code,'source response',{'Retry-After':'60'},None)
    with patch.object(m,'urlopen',side_effect=error) as opener,patch.object(m.time,'sleep') as sleep:
        try:m.get('https://example.invalid/field');raise AssertionError('HTTP accepted')
        except HTTPError:pass
        assert opener.call_count==1 and sleep.call_count==0 and m._RETRY_REMAINING==4
m._RETRY_REMAINING=4
with patch.object(m,'urlopen',side_effect=http.client.RemoteDisconnected()) as opener,patch.object(m.time,'sleep') as sleep:
    try:m.get('https://example.invalid/field');raise AssertionError('persistent failure accepted')
    except http.client.RemoteDisconnected:pass
    assert opener.call_count==2 and sleep.call_count==1
m._RETRY_REMAINING=0
with patch.object(m,'urlopen',side_effect=http.client.RemoteDisconnected()) as opener,patch.object(m.time,'sleep') as sleep:
    try:m.get('https://example.invalid/field');raise AssertionError('exhausted budget accepted')
    except http.client.RemoteDisconnected:pass
    assert opener.call_count==1 and sleep.call_count==0
# Existing source completeness and conversions stay independent of transport.
now=m.dt.datetime(2026,12,27,5,tzinfo=m.dt.timezone.utc)
picked=m.choose_run(now,source=lambda _:['2026-12-27T04:00','2026-12-27T03:00'],download=lambda u:(' '.join(m.filename(h) for h in (range(27) if '04%3A00' in u else range(28)))).encode())
assert picked=='2026-12-27T03:00'
assert np.allclose(m.hail_cm(np.array([0.,.03,.15]),np.array([0,1,2]),np.array([True,True,False]))[:2],[0.,3.])
assert np.isnan(m.hail_cm(np.array([0.,.03,.15]),np.array([2]),np.array([False]))[0])
print('PASS exact bounded RUC-hail transport retry, HTTP response respected, persistent failure propagated, full-run completeness and units preserved')
