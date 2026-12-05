"""Lazy numeric NPZ adapter. Dimension inference is reported explicitly."""
import zipfile
import numpy as np
from csv_source import Dimension,Column

class Array:
    def __init__(self,archive,name,shape,dtype,dimensions):
        self.archive=archive;self.name=name;self.shape=shape;self.dtype=dtype;self.dimensions=tuple(dimensions);self.ndim=len(shape);self.size=int(np.prod(shape,dtype=object))
    def ncattrs(self):return ['dimension_inference']
    def getncattr(self,name):return 'Inferred from coordinate names and matching lengths; otherwise array-specific axes'
    def __getitem__(self,selection):
        data=self.archive[self.name]
        if data.ndim==0:return data[()]
        if not isinstance(selection,tuple):selection=(selection,)
        if Ellipsis is not selection and any(p is Ellipsis for p in selection):return data[selection]
        parts=selection+(slice(None),)*(data.ndim-len(selection))
        simple=tuple(slice(None) if isinstance(p,np.ndarray) else p for p in parts)
        result=data[simple]
        target_axis=0
        for p in parts:
            if isinstance(p,np.ndarray):result=np.take(result,p,axis=target_axis)
            if not isinstance(p,(int,np.integer)):target_axis+=1
        return result

class NPZDataset:
    def __init__(self,path):
        metadata={}
        with zipfile.ZipFile(path) as file:
            if sum(info.file_size for info in file.infolist())>256*1024*1024:raise ValueError('NPZ の展開後サイズは256 MiB以内にしてください。')
            for info in file.infolist():
                if not info.filename.endswith('.npy'):continue
                with file.open(info) as stream:
                    version=np.lib.format.read_magic(stream)
                    if version==(1,0):shape,_,dtype=np.lib.format.read_array_header_1_0(stream)
                    elif version==(2,0):shape,_,dtype=np.lib.format.read_array_header_2_0(stream)
                    else:raise ValueError('NPY ヘッダーバージョンが未対応です: '+str(version))
                if dtype.names or np.issubdtype(dtype,np.complexfloating):raise ValueError('構造体・複素数配列は未対応です。通常の数値配列に分けてください。')
                if dtype.hasobject:raise ValueError('object 配列を含む NPZ は読み込めません。pickle を必要としない数値・文字列配列を使用してください。')
                name=info.filename[:-4]
                if name in metadata:raise ValueError('NPZ に重複した配列名があります。')
                metadata[name]=(shape,dtype)
        self.archive=np.load(path,allow_pickle=False)
        self.dimensions={};self.variables={}
        coordinate_names={'time','date','depth','level','lev','z','lat','latitude','lon','longitude','x','y','station','obs','row'}
        coordinates={name:shape[0] for name,(shape,_) in metadata.items() if len(shape)==1 and name.lower() in coordinate_names}
        latitude=next((c for c in coordinates if c.lower() in ('lat','latitude')),None)
        longitude=next((c for c in coordinates if c.lower() in ('lon','longitude')),None)
        points=coordinates[latitude] if latitude and longitude and coordinates[latitude]==coordinates[longitude] and all(len(shape)<=1 for shape,_ in metadata.values()) else None
        if points is not None:self.dimensions['obs']=Dimension(points)
        for name,length in coordinates.items():self.dimensions[name]=Dimension(length)
        lat2=next((shape for name,(shape,_) in metadata.items() if name.lower() in ('lat','latitude') and len(shape)==2),None)
        lon2=next((shape for name,(shape,_) in metadata.items() if name.lower() in ('lon','longitude') and len(shape)==2),None)
        grid_shape=lat2 if lat2==lon2 else None
        grid_dims=[]
        if grid_shape:
            for label,length in zip(('y','x'),grid_shape):
                dim=label if label not in self.dimensions or len(self.dimensions[label])==length else '_npz_'+label
                self.dimensions[dim]=Dimension(length);grid_dims.append(dim)
        for name,(shape,dtype) in metadata.items():
            dims=[]
            for axis,length in enumerate(shape):
                preferred=('lon','longitude','x') if axis==len(shape)-1 and len(shape)>=2 else ('lat','latitude','y') if axis==len(shape)-2 and len(shape)>=2 else ('time','date') if axis==0 else ('depth','level','lev','z')
                candidates=[c for c,n in coordinates.items() if n==length and c not in dims]
                ranked=[c for c in candidates if c.lower() in preferred]
                dim=grid_dims[axis-(len(shape)-2)] if grid_shape and len(shape)>=2 and shape[-2:]==grid_shape and axis>=len(shape)-2 else 'obs' if points is not None and len(shape)==1 and length==points else name if len(shape)==1 and name in coordinates else ranked[0] if len(ranked)==1 else candidates[0] if len(candidates)==1 else f'{name}_axis{axis}'
                if dim not in self.dimensions:self.dimensions[dim]=Dimension(length)
                dims.append(dim)
            self.variables[name]=Array(self.archive,name,shape,dtype,dims)
        if points is not None and 'obs' not in self.variables:self.variables['obs']=Column(np.ma.array(np.arange(points)),'obs')
        self.groups={};self.data_model='NPZ'
        self.attributes={'reader':'NumPy NPZ (allow_pickle=False)','dimensions':'Inferred; verify the chosen axes when coordinate lengths are ambiguous'}
    def ncattrs(self):return list(self.attributes)
    def getncattr(self,name):return self.attributes[name]
    def __enter__(self):return self
    def __exit__(self,*args):self.archive.close();return False
