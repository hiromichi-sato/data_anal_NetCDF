"""Bounded process-local read cache, invalidated by file identity and metadata."""
from collections import OrderedDict
import os
import numpy as np

LIMIT=64*1024*1024
entries=OrderedDict()
used=0

def clear():
    global used
    entries.clear();used=0

def token(path):
    s=os.stat(path)
    return (os.path.realpath(path),s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def get(key):
    if key not in entries:return None
    value,size=entries.pop(key);entries[key]=(value,size)
    return value

def put(key,value,size):
    global used
    if size>LIMIT:return
    if key in entries:used-=entries.pop(key)[1]
    entries[key]=(value,size);used+=size
    while used>LIMIT or len(entries)>64:
        _,(_,size)=entries.popitem(last=False);used-=size

def table(path,sheet,loader,variant=None):
    key=('table',token(path),sheet,variant)
    data=get(key)
    if data is not None:return data
    data=loader()
    size=sum(v.data.nbytes+np.ma.getmaskarray(v.data).nbytes for v in data.variables.values())
    if key[1]==token(path):put(key,data,size)
    return data

class Variable:
    def __init__(self,variable,key):self.variable=variable;self.key=key
    def __getattr__(self,name):return getattr(self.variable,name)
    def __getitem__(self,selection):
        parts=selection if isinstance(selection,tuple) else (selection,)
        if not all(isinstance(p,(slice,int,np.integer)) or p is Ellipsis for p in parts):return self.variable[selection]
        key=('slice',self.key,tuple(('slice',p.start,p.stop,p.step) if isinstance(p,slice) else 'all' if p is Ellipsis else int(p) for p in parts))
        value=get(key)
        if value is not None:return value.copy()
        value=self.variable[selection]
        if isinstance(value,np.ndarray) and value.dtype.kind!='O':put(key,value.copy(),value.nbytes+np.ma.getmaskarray(value).nbytes)
        return value

class Dataset:
    def __init__(self,data,path):
        self.data=data
        key=token(path)
        self.variables={name:Variable(var,(key,name)) for name,var in data.variables.items()}
    def __getattr__(self,name):return getattr(self.data,name)
    def __enter__(self):return self
    def __exit__(self,*args):return self.data.__exit__(*args)
