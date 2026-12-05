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
    def __init__(self,variable,key,variables=None):self.variable=variable;self.key=key;self.variables=variables
    def __getattr__(self,name):return getattr(self.variable,name)
    def _read(self,selection):
        value=self.variable[selection]
        if 'validity_variable' in self.variable.ncattrs():
            validity=self.variables[self.variable.getncattr('validity_variable')][selection]
            value=np.ma.array(np.ma.getdata(value),mask=np.asarray(validity)==0)
        elif self.variable.dtype is str and '_FillValue' in self.variable.ncattrs():
            value=np.ma.array(value,mask=np.asarray(value)==self.variable.getncattr('_FillValue'))
        return value
    def __getitem__(self,selection):
        parts=selection if isinstance(selection,tuple) else (selection,)
        if not all(isinstance(p,(slice,int,np.integer)) or p is Ellipsis for p in parts):return self._read(selection)
        key=('slice',self.key,tuple(('slice',p.start,p.stop,p.step) if isinstance(p,slice) else 'all' if p is Ellipsis else int(p) for p in parts))
        value=get(key)
        if value is not None:return value.copy()
        value=self._read(selection)
        if isinstance(value,np.ndarray) and value.dtype.kind!='O':put(key,value.copy(),value.nbytes+np.ma.getmaskarray(value).nbytes)
        return value

class Dataset:
    def __init__(self,data,path):
        self.data=data
        key=token(path)
        self.variables={name:Variable(var,(key,name),data.variables) for name,var in data.variables.items()}
    def __getattr__(self,name):return getattr(self.data,name)
    def __enter__(self):return self
    def __exit__(self,*args):return self.data.__exit__(*args)
