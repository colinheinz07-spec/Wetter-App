"""Invoke the compact IFS/AIFS importer using bounded validated transports."""
from pathlib import Path
import runpy

if __name__=='__main__':
    transport=runpy.run_path(str(Path(__file__).with_name('ecmwf-transport.py')))
    transport['load_ingester']()['main']()
