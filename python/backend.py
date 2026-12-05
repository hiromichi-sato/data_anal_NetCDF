"""Read only, bounded NetCDF inspection and plotting backend. JSON over stdio."""
import base64
import io
import json
import sys
import numpy as np
from netCDF4 import Dataset as NetCDFDataset
from csv_source import CSVDataset
import read_cache
from parquet_source import ParquetDataset
from npz_source import NPZDataset
from table_source import ExcelDataset, table_page, save_table, derived_table, export_netcdf
SOURCE_SHEET = None
SOURCE_EDITS = []
SOURCE_COMMANDS = []


def Dataset(path):
    if (SOURCE_EDITS or SOURCE_COMMANDS) and str(path).lower().endswith(('.csv','.xlsx','.parquet')):
        import hashlib
        variant=hashlib.sha256(json.dumps([SOURCE_EDITS,SOURCE_COMMANDS],sort_keys=True).encode()).hexdigest()
        return read_cache.table(path,SOURCE_SHEET,lambda:derived_table(path,SOURCE_SHEET,SOURCE_EDITS,SOURCE_COMMANDS),variant)
    if str(path).lower().endswith('.npz'):return read_cache.Dataset(NPZDataset(path),path)
    if str(path).lower().endswith('.parquet'):return read_cache.table(path,None,lambda:ParquetDataset(path))
    if str(path).lower().endswith(".xlsx"):return read_cache.table(path,SOURCE_SHEET,lambda:ExcelDataset(path,SOURCE_SHEET))
    return read_cache.table(path,None,lambda:CSVDataset(path)) if str(path).lower().endswith(".csv") else read_cache.Dataset(NetCDFDataset(path),path)

MAX_COORD = 100
MAX_GRID = 256


def scalar(value):
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    return value


def inspect(path):
    with Dataset(path) as ds:
        lines = [('table ' if ds.data_model in ('CSV','XLSX','PARQUET') else 'npz ' if ds.data_model=='NPZ' else 'netcdf ') + path.rsplit('/', 1)[-1] + ' {', 'dimensions:']
        for name, dim in ds.dimensions.items():
            lines.append(f'    {name} = {len(dim)}' + (' // UNLIMITED' if dim.isunlimited() else '') + ' ;')
        lines.append('variables:')
        variables = []
        metadata_variables = []
        for name, var in ds.variables.items():
            lines.append(f'    {var.dtype} {name}({", ".join(var.dimensions)}) ;')
            for attr in var.ncattrs():
                value = str(scalar(var.getncattr(attr)))
                lines.append(f'        {name}:{attr} = {value[:2000]} ;')
            metadata_variables.append({'name': name, 'dtype': str(var.dtype), 'dimensions': list(var.dimensions),
                'shape': list(var.shape), 'units': str(getattr(var, 'units', '')),
                'description': str(getattr(var, 'long_name', getattr(var, 'standard_name', ''))),
                'attributes': [{'name': attr, 'value': str(scalar(var.getncattr(attr)))[:2000],
                                'truncated': len(str(scalar(var.getncattr(attr)))) > 2000} for attr in var.ncattrs()],
                'preview': np.ma.asarray(var[:100]).tolist() if ds.data_model in ('CSV','XLSX','PARQUET') else None,
                'numeric': bool(np.issubdtype(var.dtype,np.number)),
                'plottable': bool(var.ndim >= 1 and np.issubdtype(var.dtype, np.number) and all(var.shape))})
            if var.ndim >= 1 and np.issubdtype(var.dtype, np.number) and all(var.shape):
                variables.append({'name': name, 'dimensions': list(var.dimensions), 'shape': list(var.shape), 'units': str(getattr(var,'units','')), 'standardName': str(getattr(var,'standard_name',''))})
        lines.append('// global attributes:')
        for attr in ds.ncattrs():
            lines.append(f'    :{attr} = {str(scalar(ds.getncattr(attr)))[:2000]} ;')
        lines.append('data:')
        for name, var in ds.variables.items():
            if var.dimensions == (name,):
                values = np.ma.asarray(var[:MAX_COORD]).tolist()
                lines.append(f'    {name} = {values}' + (' ... [first 100]' if var.size > MAX_COORD else '') + ' ;')
        lines.append('}')
        coordinates = {}
        for name, coord in ds.variables.items():
            if coord.dimensions == (name,) and np.issubdtype(coord.dtype, np.number):
                coordinates[name] = {'values': np.ma.asarray(coord[:MAX_COORD]).tolist(),
                                     'units': str(getattr(coord, 'units', '')),
                                     'positive': str(getattr(coord, 'positive', ''))}
        for variable in metadata_variables:
            if variable['preview'] is not None:
                variable['preview']=[str(v) if isinstance(v,int) and abs(v)>9007199254740991 else v for v in variable['preview']]
        for coord in coordinates.values():
            coord['values'] = [None if v is None or not np.isfinite(v) else str(v) if isinstance(v,int) and abs(v)>9007199254740991 else v for v in coord['values']]
        return {'dump': '\n'.join(lines), 'variables': variables, 'groups': list(ds.groups), 'coordinates': coordinates, 'extractVariables': [v for v in metadata_variables if v['shape'] and all(v['shape'])],
                'metadata': {'filename': path.rsplit('/',1)[-1], 'format': ds.data_model, 'sheets': getattr(ds,'sheets',[]), 'sheet': getattr(ds,'sheet',None),
                    'dimensions': [{'name': name, 'size': len(dim), 'unlimited': dim.isunlimited()} for name,dim in ds.dimensions.items()],
                    'variables': metadata_variables,
                    'attributes': [{'name': attr, 'value': str(scalar(ds.getncattr(attr)))[:2000],
                                    'truncated': len(str(scalar(ds.getncattr(attr))))>2000} for attr in ds.ncattrs()]}}


COLORMAPS = ['viridis', 'plasma', 'inferno', 'cividis', 'turbo', 'coolwarm', 'RdBu_r', 'gray']


def finish_statistics(count, mean, variance):
    """Calculate t critical values once per distinct sample count, not once per pixel."""
    count=np.asarray(count)
    mean=np.ma.array(mean,mask=count==0)
    spread=np.ma.array(np.sqrt(np.maximum(variance,0)),mask=count<2)
    sem=spread/np.sqrt(np.maximum(count,1))
    critical=np.zeros(count.shape,dtype=float)
    eligible=count>=2
    if np.any(eligible):
        from scipy.stats import t
        df,inverse=np.unique(count[eligible]-1,return_inverse=True)
        critical[eligible]=t.ppf(.975,df)[inverse]
    return mean,{'count':count,'std':spread,'sem':sem,'ci95':sem*critical}


def grouped_statistics(data, inverse, groups, displayed_ndim):
    """Two-pass grouped reductions; each sample is processed a constant number of times."""
    axis=displayed_ndim-1
    prefix=data.shape[:axis]
    before=int(np.prod(prefix,dtype=int)) if prefix else 1
    after=int(np.prod(data.shape[axis+1:],dtype=int))
    array=np.ma.asarray(data,dtype=float).reshape(before,len(inverse),after)
    labels=np.broadcast_to(np.arange(before)[:,None,None]*groups+inverse[None,:,None],array.shape).ravel()
    raw=np.ma.getdata(array).ravel()
    valid=~np.ma.getmaskarray(array).ravel() & np.isfinite(raw)
    codes,values=labels[valid],raw[valid]
    total=before*groups
    count=np.bincount(codes,minlength=total)
    # Per-group reference avoids cancellation in data with a large offset.
    first=np.full(total,len(values),dtype=np.intp)
    np.minimum.at(first,codes,np.arange(len(values)))
    reference=np.zeros(total)
    populated=count>0
    reference[populated]=values[first[populated]]
    shifted=values-reference[codes]
    center=np.bincount(codes,weights=shifted,minlength=total)/np.maximum(count,1)
    residual=shifted-center[codes]
    variance=np.bincount(codes,weights=residual*residual,minlength=total)/np.maximum(count-1,1)
    shape=prefix+(groups,)
    return finish_statistics(count.reshape(shape),(reference+center).reshape(shape),variance.reshape(shape))


def sample_statistics(samples, axes):
    samples=np.ma.masked_invalid(samples)
    if not axes:
        count=(~np.ma.getmaskarray(samples)).astype(int)
        return finish_statistics(count,samples,np.zeros(samples.shape))
    count=samples.count(axis=axes)
    mean=samples.mean(axis=axes)
    variance=np.ma.filled(samples.var(axis=axes,ddof=1),0)
    return finish_statistics(count,mean,variance)


def aggregate(data, coords, coord_var, options, displayed_ndim):
    """Keep plotted axes, reduce selected sample dimensions and/or group the last plotted axis."""
    grouping = options.get('group', 'none')
    if grouping not in ('none', 'width', 'day', 'month', 'year'):
        raise ValueError('平均方法が不正です。')
    axis = displayed_ndim-1
    x = np.asarray(coords[axis], dtype=float)
    tick_labels = None
    if grouping == 'none':
        mean, stats = sample_statistics(data, tuple(range(displayed_ndim, data.ndim)))
        if coord_var is not None and 'since' in str(getattr(coord_var,'units','')):
            from netCDF4 import num2date
            try:
                dates=num2date(x,coord_var.units,calendar=getattr(coord_var,'calendar','standard'))
                tick_labels=[d.strftime('%Y-%m-%d') for d in dates]
                if len(set(tick_labels))<len(tick_labels):tick_labels=[d.strftime('%Y-%m-%d %H:%M') for d in dates]
            except (ValueError,TypeError,OverflowError):pass
        return mean, stats, coords, tick_labels
    if grouping == 'width':
        width = float(options.get('binWidth', 1))
        origin = float(options.get('binOrigin', 0))
        if not np.isfinite([width, origin]).all() or width <= 0:
            raise ValueError('平均幅は正の有限数、起点は有限数にしてください。')
        keys = np.floor((x-origin)/width)
        if not np.isfinite(keys).all():
            raise ValueError('平均幅が小さすぎます。')
    else:
        from netCDF4 import num2date
        if coord_var is None or 'since' not in str(getattr(coord_var, 'units', '')):
            raise ValueError('日・月・年平均には CF 時間単位（days since ... 等）の1次元座標が必要です。')
        dates = num2date(x, coord_var.units, calendar=getattr(coord_var, 'calendar', 'standard'))
        keys = np.array([(d.year*10000+d.month*100+d.day) if grouping == 'day' else
                         (d.year*100+d.month) if grouping == 'month' else d.year for d in dates])
    unique,first,inverse,frequency = np.unique(keys,return_index=True,return_inverse=True,return_counts=True)
    if len(unique)>4096:
        raise ValueError('平均後の区間数は4096以下にしてください。')
    means,stats=grouped_statistics(data,inverse,len(unique),displayed_ndim)
    coords[axis]=np.bincount(inverse,weights=x,minlength=len(unique))/frequency
    if grouping in ('day','month','year'):
        tick_labels=[f'{dates[i].year:04d}'+(f'-{dates[i].month:02d}' if grouping!='year' else '')+
                     (f'-{dates[i].day:02d}' if grouping=='day' else '') for i in first]
    return means,stats,coords,tick_labels


def geographic_plot(path, name, indices, options):
    """Horizontal maps from regular/curvilinear grids or scattered observations."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.tri as mtri
    with Dataset(path) as ds:
        var = ds.variables[name]
        axes = options.get('axes', list(range(max(0,var.ndim-2),var.ndim)))
        mean_axes = options.get('meanAxes', [])
        if (not 1 <= len(axes) <= 2 or len(set(axes+mean_axes)) != len(axes+mean_axes)
                or any(type(a) is not int or not 0 <= a < var.ndim for a in axes+mean_axes)):
            raise ValueError('描画軸と平均次元が不正です。')
        fixed = [a for a in range(var.ndim) if a not in axes+mean_axes]
        indices = fixed_indices(ds,var,axes+mean_axes,indices,options.get('fixedValues',{}))
        if len(indices)!=len(fixed) or any(type(i) is not int or not 0<=i<var.shape[a] for a,i in zip(fixed,indices)):
            raise ValueError('固定次元のインデックスが範囲外です。')
        selection = [None]*var.ndim
        strides = [1 if mean_axes else max(1,(var.shape[a]+(5000 if len(axes)==1 else 256)-1)//(5000 if len(axes)==1 else 256)) for a in axes]
        for a,i in zip(fixed,indices): selection[a]=i
        for a,stride in zip(axes,strides): selection[a]=slice(None,None,stride)
        for a in mean_axes: selection[a]=slice(None)
        cells=int(np.prod([var.shape[a] if a in mean_axes else len(range(0,var.shape[a],strides[axes.index(a)])) if a in axes else 1 for a in range(var.ndim)],dtype=object))
        if cells>2000000: raise ValueError('平均対象は200万点以内にしてください。')
        remaining=sorted(axes+mean_axes)
        data=np.ma.masked_invalid(np.ma.asarray(var[tuple(selection)],dtype=float)).transpose([remaining.index(a) for a in axes+mean_axes])
        if mean_axes: data=data.mean(axis=tuple(range(len(axes),data.ndim)))
        names=options['geoCoordinates']
        coords=[]
        for key in ('latitude','longitude'):
            c=ds.variables[names[key]]
            if not np.issubdtype(c.dtype,np.number) or not set(c.dimensions).issubset(var.dimensions):
                raise ValueError('緯度・経度は対象変数と次元を共有する数値変数を選択してください。')
            caxes=[var.dimensions.index(d) for d in c.dimensions]
            if any(a in mean_axes for a in caxes):
                raise ValueError('平均次元で変化する座標には対応していません。座標の次元を固定してください。')
            values=np.ma.asarray(c[tuple(selection[a] for a in caxes)] if caxes else c[...],dtype=float)
            kept=[a for a in caxes if a in axes]
            ordering=sorted(range(len(kept)),key=lambda i:axes.index(kept[i]))
            values=values.transpose(ordering)
            layout=[data.shape[i] if a in kept else 1 for i,a in enumerate(axes)]
            coords.append(np.ma.array(np.broadcast_to(np.ma.getdata(values.reshape(layout)),data.shape),mask=np.broadcast_to(np.ma.getmaskarray(values.reshape(layout)),data.shape)))
        lat,lon=coords
        coord_valid=~(np.ma.getmaskarray(lat)|np.ma.getmaskarray(lon)) & np.isfinite(np.ma.getdata(lat)) & np.isfinite(np.ma.getdata(lon))
        valid=coord_valid & ~np.ma.getmaskarray(data) & np.isfinite(np.ma.getdata(data))
        if not valid.any(): raise ValueError('水平図に使える緯度・経度・値がありません。')
        low=float(options.get('vmin') if options.get('vmin') is not None else data[valid].min())
        high=float(options.get('vmax') if options.get('vmax') is not None else data[valid].max())
        if low==high and options.get('vmin') is None and options.get('vmax') is None: low,high=low-0.5,high+0.5
        if not np.isfinite([low,high]).all() or low>=high: raise ValueError('表示範囲が不正です。')
        interval=None if options.get('render')=='pcolormesh' and not options.get('contourLines') else options.get('interval')
        if interval is None: levels=np.linspace(low,high,17)
        else:
            interval=float(interval)
            if not np.isfinite(interval) or interval<=0 or (high-low)/interval>255: raise ValueError('コンター間隔は正数、区間数は255以下にしてください。')
            levels=np.append(np.arange(low,high,interval),high)
        cmap=options.get('cmap','viridis')
        if cmap not in COLORMAPS: raise ValueError('配色が不正です。')
        if options.get('render','contour') not in ('contour','pcolormesh'): raise ValueError('描画方法が不正です。')
        if options.get('polar'): raise ValueError('緯度経度の水平図と極座標は同時に選択できません。')
        fig,ax=plt.subplots(figsize=(8,5),constrained_layout=True)
        geometry='curvilinear/grid'
        try:
            if data.ndim==2 and min(data.shape)>=2 and coord_valid.all():
                contour=ax.pcolormesh(lon,lat,data,shading='auto',cmap=cmap,vmin=low,vmax=high) if options.get('render')=='pcolormesh' else ax.contourf(lon,lat,data,levels=levels,cmap=cmap,extend='both')
                if options.get('contourLines'):ax.contour(lon,lat,data,levels=levels,colors='black',linewidths=0.4)
            else:
                geometry='scattered'
                xy=np.column_stack([np.asarray(lon)[valid],np.asarray(lat)[valid]])
                xy,inverse=np.unique(xy,axis=0,return_inverse=True)
                z=np.bincount(inverse,weights=np.asarray(data)[valid])/np.bincount(inverse)
                if options.get('render')=='pcolormesh':
                    raise ValueError('点列にはセル境界がないため pcolormesh を描けません。コンターまたは格子を選択してください。')
                if len(xy)<3 or np.linalg.matrix_rank(xy-xy[0])<2:
                    geometry='points (no contour)'
                    contour=ax.scatter(xy[:,0],xy[:,1],c=z,cmap=cmap,vmin=low,vmax=high)
                else:
                    tri=mtri.Triangulation(xy[:,0],xy[:,1])
                    contour=ax.tricontourf(tri,z,levels=levels,cmap=cmap,extend='both')
                    if options.get('contourLines'):ax.tricontour(tri,z,levels=levels,colors='black',linewidths=0.4)
            fig.colorbar(contour,ax=ax,label=getattr(var,'units',''))
            ax.set(xlabel=names['longitude'],ylabel=names['latitude'],title=name+(' (mean)' if mean_axes else ''))
            out=io.BytesIO();write_plot(fig,ax,out,options)
            return {'image':base64.b64encode(out.getvalue()).decode(),'shape':list(data.shape),'strides':strides,'mode':'horizontal',
                    'axes':[names['latitude'],names['longitude']],'geometry':geometry,'meanAxes':[var.dimensions[a] for a in mean_axes],
                    'group':'none','levels':levels.tolist(),'indices':indices,'polar':False}
        finally:plt.close(fig)


def validate_alpha(options):
    alpha=options.get('alpha',1.0)
    if type(alpha) not in (int,float) or not np.isfinite(alpha) or not 0<=alpha<=1:
        raise ValueError('alpha（不透明度）は0〜1の有限数にしてください。')
    return alpha


def write_plot(fig, ax, out, options):
    alpha=validate_alpha(options)
    # Preserve the CI band's relative opacity; leave axes, text and grid readable.
    for target in [ax]+[a for a in fig.axes if getattr(a,'_data_explorer_secondary',False)]:
        for artist in [*target.lines,*target.collections,*target.patches]:
            base=artist.get_alpha()
            artist.set_alpha(alpha*(1.0 if base is None else base))
    size=options.get('figureSize',[8,5]);dpi=options.get('dpi',120)
    if not isinstance(size,list) or len(size)!=2 or any(type(x) not in (int,float) or not np.isfinite(x) or not 2<=x<=16 for x in size):raise ValueError('figureSize は2〜16インチの2要素配列にしてください。')
    if type(dpi) not in (int,float) or not np.isfinite(dpi) or not 72<=dpi<=200:raise ValueError('dpi は72〜200にしてください。')
    fig.set_size_inches(size)
    for key,setter in [('title',ax.set_title),('xLabel',ax.set_xlabel),('yLabel',ax.set_ylabel)]:
        if key in options:
            if not isinstance(options[key],str) or len(options[key])>200:raise ValueError(key+' は200文字以内の文字列にしてください。')
            setter(options[key])
    for key,setter in [('xlim',ax.set_xlim),('ylim',ax.set_ylim)]:
        if key in options:
            bounds=options[key]
            if not isinstance(bounds,list) or len(bounds)!=2 or not np.isfinite(bounds).all() or bounds[0]>=bounds[1]:raise ValueError(key+' は小さい順の有限数2要素にしてください。')
            setter(bounds)
    if 'grid' in options:ax.grid(bool(options['grid']),alpha=.25)
    fig.savefig(out,format='png',dpi=dpi,pil_kwargs={'compress_level':1})


def boxplot_plot(path,name,options):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    with Dataset(path) as ds:
        var=ds.variables[name]
        if not np.issubdtype(var.dtype,np.number) or var.size>2000000:
            raise ValueError('箱ひげ図は200万点以内の数値変数を選択してください。')
        data=np.ma.masked_invalid(np.ma.asarray(var[:],dtype=float))
        samples=[];labels=[]
        dimension=options.get('boxDimension','')
        group_name=options.get('boxGroup','')
        if dimension and group_name:raise ValueError('箱の次元とグループ列はどちらか一方を指定してください。')
        if dimension:
            if dimension not in var.dimensions:raise ValueError('箱のグループ次元がありません。')
            axis=var.dimensions.index(dimension)
            if var.shape[axis]>50:raise ValueError('箱のグループ数は50以内にしてください。')
            blocks=np.moveaxis(data,axis,0).reshape(var.shape[axis],-1)
            coord=ds.variables.get(dimension)
            coordinates=coord[:] if coord is not None and coord.dimensions==(dimension,) else np.arange(len(blocks))
            for i,block in enumerate(blocks):
                values=block.compressed()
                if values.size:samples.append(values);labels.append(str(coordinates[i]))
        elif group_name:
            group=ds.variables[group_name]
            if var.ndim!=1 or group.dimensions!=var.dimensions:raise ValueError('グループ列は対象と同じ1次元の列を選択してください。')
            groups=np.ma.asarray(group[:]);valid=~np.ma.getmaskarray(groups)&~np.ma.getmaskarray(data)
            if np.issubdtype(groups.dtype,np.number):valid&=np.isfinite(np.ma.getdata(groups))
            keys=np.ma.getdata(groups)[valid]
            unique,inverse=np.unique(keys,return_inverse=True)
            if len(unique)>50:raise ValueError('箱のグループ数は50以内にしてください。')
            order=np.argsort(inverse,kind='stable')
            boundaries=np.cumsum(np.bincount(inverse))[:-1]
            samples=np.split(np.ma.getdata(data)[valid][order],boundaries)
            labels=[str(key) for key in unique]
        else:
            values=data.compressed()
            if values.size:samples=[values];labels=[name]
        if not samples:raise ValueError('箱ひげ図に使える有効な値がありません。')
        whis=options.get('boxWhis',1.5)
        if type(whis) not in (int,float) or not np.isfinite(whis) or not 0<whis<=10:raise ValueError('ひげの IQR 倍率は0より大きく10以下にしてください。')
        orientation=options.get('boxOrientation','vertical')
        if orientation not in ('vertical','horizontal'):raise ValueError('箱ひげ図の向きが不正です。')
        color=options.get('lineColor','#1f77b4')
        if not matplotlib.colors.is_color_like(color):raise ValueError('色が不正です。')
        fig,ax=plt.subplots(figsize=(8,5),constrained_layout=True)
        try:
            import inspect
            direction={'orientation':orientation} if 'orientation' in inspect.signature(ax.boxplot).parameters else {'vert':orientation=='vertical'}
            ax.boxplot(samples,tick_labels=labels,**direction,whis=whis,showfliers=bool(options.get('boxShowFliers',True)),patch_artist=True,
                       boxprops={'facecolor':color},medianprops={'color':'black','linewidth':1.5})
            value_label=name+(f' ({var.units})' if hasattr(var,'units') else '')
            ax.set(title=name+' distribution',xlabel=(dimension or group_name) if orientation=='vertical' else value_label,
                   ylabel=value_label if orientation=='vertical' else (dimension or group_name))
            if orientation=='vertical':ax.tick_params(axis='x',labelrotation=30 if len(labels)>5 else 0)
            out=io.BytesIO();write_plot(fig,ax,out,options)
            quartiles=[np.percentile(values,[25,50,75]).tolist() for values in samples]
            return {'image':base64.b64encode(out.getvalue()).decode(),'shape':[sum(len(s) for s in samples)],'strides':[1],
                'axes':[name],'mode':'boxplot','boxplot':{'labels':labels,'count':[len(s) for s in samples],'quartiles':quartiles,'whis':whis}}
        finally:plt.close(fig)


def histogram_plot(path, name, options):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    with Dataset(path) as ds:
        var=ds.variables[name]
        if not np.issubdtype(var.dtype,np.number): raise ValueError('ヒストグラムには数値変数を選択してください。')
        if var.size>2000000: raise ValueError('ヒストグラムの対象は200万点以内にしてください。小さい変数・ファイルを選択してください。')
        values=np.ma.masked_invalid(np.ma.asarray(var[:],dtype=float)).compressed()
        if not values.size: raise ValueError('ヒストグラムに使える有効な値がありません。')
        bins=options.get('histBins',30)
        if type(bins) is not int or not 1<=bins<=200: raise ValueError('ビン数は1〜200の整数にしてください。')
        low=float(options['histMin']) if options.get('histMin') is not None else float(values.min())
        high=float(options['histMax']) if options.get('histMax') is not None else float(values.max())
        if low==high and options.get('histMin') is None and options.get('histMax') is None: low,high=low-.5,high+.5
        if not np.isfinite([low,high]).all() or low>=high: raise ValueError('ヒストグラムの最小値は最大値より小さい有限数にしてください。')
        included=values[(values>=low)&(values<=high)]
        if not included.size: raise ValueError('指定した範囲内にデータがありません。')
        color=options.get('lineColor','#1f77b4')
        if not matplotlib.colors.is_color_like(color): raise ValueError('色が不正です。')
        density=bool(options.get('histDensity',False))
        fig,ax=plt.subplots(figsize=(8,5),constrained_layout=True)
        try:
            counts,edges,_=ax.hist(included,bins=bins,range=(low,high),density=density,color=color,edgecolor='white',linewidth=.5)
            ax.set(xlabel=name+(f' ({var.units})' if hasattr(var,'units') else ''),ylabel='Probability density' if density else 'Count',title=name+' distribution')
            ax.grid(axis='y',alpha=.2)
            out=io.BytesIO();write_plot(fig,ax,out,options)
            return {'image':base64.b64encode(out.getvalue()).decode(),'shape':[int(included.size)],'strides':[1],'axes':[name],'mode':'histogram',
                'histogram':{'counts':counts.tolist(),'edges':edges.tolist(),'density':density,'valid':int(values.size),'included':int(included.size)}}
        finally:plt.close(fig)


def plot(path, name, indices, options=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    options = options or {}
    validate_alpha(options)
    if options.get('secondaryVariable') and (options.get('mode','horizontal')!='line' or options.get('polar')):
        raise ValueError('左右2軸は通常の折れ線グラフで選択してください。')
    if options.get('mode') == 'boxplot':
        return boxplot_plot(path,name,options)
    if options.get('mode') == 'histogram':
        return histogram_plot(path,name,options)
    if options.get('mode', 'horizontal') == 'horizontal' and options.get('geoCoordinates'):
        if options.get('group','none') != 'none':
            raise ValueError('緯度経度の水平図では軸の区間平均を選択できません。次元平均は利用できます。')
        return geographic_plot(path,name,indices,options)
    mode = options.get('mode', 'horizontal')
    if mode not in ('horizontal', 'line', 'profile'):
        raise ValueError('描画形式が不正です。')
    cmap = options.get('cmap', 'viridis')
    if cmap not in COLORMAPS:
        raise ValueError('配色が不正です。')
    with Dataset(path) as ds:
        var = ds.variables[name]
        count = 1 if mode in ('line', 'profile') else 2
        axes = options.get('axes', list(range(var.ndim-count, var.ndim)))
        if (len(axes) != count or any(type(a) is not int or a < 0 or a >= var.ndim for a in axes)
                or len(set(axes)) != count):
            raise ValueError('異なる有効な描画軸を選択してください。')
        mean_axes = options.get('meanAxes', [])
        if (not isinstance(mean_axes, list) or any(type(a) is not int or a < 0 or a >= var.ndim or a in axes for a in mean_axes) or len(set(mean_axes)) != len(mean_axes)):
            raise ValueError('平均する次元は描画軸以外から選択してください。')
        averaging = bool(mean_axes) or options.get('group', 'none') != 'none'
        fixed = [i for i in range(var.ndim) if i not in axes+mean_axes]
        indices = fixed_indices(ds, var, axes+mean_axes, indices, options.get('fixedValues', {}))
        if len(indices) != len(fixed) or any(type(i) is not int or i < 0 or i >= var.shape[a] for a, i in zip(fixed, indices)):
            raise ValueError('固定次元のインデックスが範囲外です。')
        limit = 4096 if mode in ('line', 'profile') else MAX_GRID
        strides = [1 if averaging else max(1, (var.shape[a]+limit-1)//limit) for a in axes]
        selection = [None]*var.ndim
        for a, i in zip(fixed, indices):
            selection[a] = i
        for a, stride in zip(axes, strides):
            selection[a] = slice(None, None, stride)
        for a in mean_axes:
            selection[a] = slice(None)
        read_size = int(np.prod([var.shape[a] if a in mean_axes else (var.shape[a]+strides[axes.index(a)]-1)//strides[axes.index(a)] if a in axes else 1 for a in range(var.ndim)], dtype=object))
        if read_size > 2000000:
            raise ValueError('平均処理の対象は200万点以内にしてください。他の次元を固定して対象を減らしてください。')
        data = np.ma.masked_invalid(np.ma.asarray(var[tuple(selection)], dtype=float))
        remaining = sorted(axes+mean_axes)
        data = data.transpose([remaining.index(a) for a in axes+mean_axes])
        if any(n == 0 for n in data.shape) or data.count() == 0:
            raise ValueError('各描画軸に2点以上と有効値が必要です。')
        coords, labels = [], []
        for a, stride in zip(axes, strides):
            dim = var.dimensions[a]
            coord = ds.variables.get(options.get('xColumn', dim) if a == axes[-1] else dim)
            if coord is not None and coord.dimensions == (dim,) and np.issubdtype(coord.dtype, np.number):
                values = np.ma.asarray(coord[::stride])
                if np.ma.is_masked(values) or not np.all(np.isfinite(values)):
                    raise ValueError('座標に欠損値があります。')
                coords.append(values)
                labels.append((options.get('xColumn',dim) if a==axes[-1] else dim) + (f' ({coord.units})' if hasattr(coord, 'units') else ''))
            else:
                coords.append(np.arange(0, var.shape[a], stride))
                labels.append(dim+' (index)')
        axis_coord = ds.variables.get(options.get('xColumn', var.dimensions[axes[-1]]))
        if axis_coord is not None and axis_coord.dimensions != (var.dimensions[axes[-1]],):
            axis_coord = None
        secondary=None
        if options.get('secondaryVariable'):
            second_name=options['secondaryVariable']
            second_var=ds.variables[second_name]
            axis_dims=[var.dimensions[a] for a in axes]
            if not np.issubdtype(second_var.dtype,np.number) or not set(second_var.dimensions).issubset(var.dimensions) or not set(axis_dims).issubset(second_var.dimensions):
                raise ValueError('右軸の変数は左軸と横軸の次元を共有し、追加の次元を持たない数値変数を選択してください。')
            second_selection=tuple(selection[var.dimensions.index(d)] for d in second_var.dimensions)
            second_data=np.ma.masked_invalid(np.ma.asarray(second_var[second_selection],dtype=float))
            second_remaining=[d for d in second_var.dimensions if isinstance(selection[var.dimensions.index(d)],slice)]
            second_order=axis_dims+[var.dimensions[a] for a in mean_axes if var.dimensions[a] in second_remaining]
            second_data=second_data.transpose([second_remaining.index(d) for d in second_order])
            second_data,second_stats,_,_=aggregate(second_data,[c.copy() for c in coords],axis_coord,options,len(axes))
            if not second_data.count():raise ValueError('右軸の変数に有効な値がありません。')
            secondary={'name':second_name,'data':second_data,'stats':second_stats,'units':str(getattr(second_var,'units',''))}
        data, statistics, coords, tick_labels = aggregate(data, coords, axis_coord, options, len(axes))
        if mode == 'horizontal' and min(data.shape) < 2:
            raise ValueError('コンター図には平均後の各軸に2点以上必要です。')
        if data.count() == 0:
            raise ValueError('平均後に有効なデータがありません。')
        polar = bool(options.get('polar', False))
        if polar:
            if mode == 'profile':
                raise ValueError('極座標は折れ線または2次元図で選択してください。')
            angle_unit = options.get('angleUnit', 'degrees')
            if angle_unit not in ('degrees', 'radians'):
                raise ValueError('角度の単位が不正です。')
            coords[-1] = np.deg2rad(coords[-1]) if angle_unit == 'degrees' else coords[-1]
            radial = coords[0] if mode == 'horizontal' else data
            if np.ma.min(radial) < 0:
                raise ValueError('極座標の半径には0以上の値が必要です。')
        error_kind = options.get('errorBars', 'none')
        if error_kind not in ('none', 'std', 'sem', 'ci95'):
            raise ValueError('エラーバーの種類が不正です。')
        levels = None
        if mode == 'horizontal':
            low = float(options.get('vmin') if options.get('vmin') is not None else data.min())
            high = float(options.get('vmax') if options.get('vmax') is not None else data.max())
            if low == high and options.get('vmin') is None and options.get('vmax') is None:
                low, high = low-0.5, high+0.5
            if not np.isfinite([low, high]).all() or low >= high:
                raise ValueError('最小値は最大値より小さい有限数を指定してください。')
            interval = None if options.get('render')=='pcolormesh' and not options.get('contourLines') else options.get('interval')
            if interval is None:
                levels = np.linspace(low, high, 17)
            else:
                interval = float(interval)
                if not np.isfinite(interval) or interval <= 0 or (high-low)/interval > 255:
                    raise ValueError('コンター間隔は正数、区間数は255以下にしてください。')
                levels = np.arange(low, high, interval)
                levels = np.append(levels, high)
        fig, ax = plt.subplots(figsize=(8, 5), constrained_layout=True, subplot_kw={'projection':'polar'} if polar else {})
        try:
            if mode in ('line', 'profile'):
                color = options.get('lineColor', '#1f77b4')
                width = float(options.get('lineWidth', 1.5))
                if not matplotlib.colors.is_color_like(color) or not np.isfinite(width) or not 0 < width <= 10:
                    raise ValueError('線の色または太さが不正です。')
                if mode == 'profile':
                    ax.plot(data, coords[0], color=color, linewidth=width, marker='.' if data.size == 1 else None)
                    if options.get('showCI', False):
                        ax.fill_betweenx(coords[0], data-statistics['ci95'], data+statistics['ci95'], color=color, alpha=0.2, label='95% CI')
                    if error_kind != 'none':
                        ax.errorbar(data, coords[0], xerr=statistics[error_kind], fmt='none', ecolor=color, capsize=3)
                    ax.set(ylabel=labels[0], xlabel=name+' ('+getattr(var, 'units', '')+')')
                    coord = ds.variables.get(var.dimensions[axes[0]])
                    if coord is not None and getattr(coord, 'positive', '').lower() == 'down':
                        ax.invert_yaxis()
                else:
                    ax.plot(coords[0], data, color=color, linewidth=width, marker='.' if data.size == 1 else None)
                    if options.get('showCI', False):
                        ax.fill_between(coords[0], data-statistics['ci95'], data+statistics['ci95'], color=color, alpha=0.2, label='95% CI')
                    if error_kind != 'none':
                        ax.errorbar(coords[0], data, yerr=statistics[error_kind], fmt='none', ecolor=color, capsize=3)
                    ax.set(xlabel=labels[0], ylabel=name+' ('+getattr(var, 'units', '')+')')
                if options.get('showCI', False):
                    ax.legend()
                ax.grid(alpha=0.3)
                if tick_labels and not polar:
                    shown = np.linspace(0, len(tick_labels)-1, min(8,len(tick_labels)), dtype=int)
                    if mode == 'profile':
                        ax.set_yticks(coords[0][shown], [tick_labels[i] for i in shown])
                    else:
                        ax.set_xticks(coords[0][shown], [tick_labels[i] for i in shown], rotation=30, ha='right')
            else:
                if options.get('render','contour') not in ('contour','pcolormesh'):
                    raise ValueError('描画方法が不正です。')
                contour = ax.pcolormesh(coords[1], coords[0], data, shading='auto', cmap=cmap, vmin=low, vmax=high) if options.get('render')=='pcolormesh' else ax.contourf(coords[1], coords[0], data, levels=levels, cmap=cmap, extend='both')
                if options.get('contourLines', False):
                    ax.contour(coords[1], coords[0], data, levels=levels, colors='black', linewidths=0.4)
                fig.colorbar(contour, ax=ax, label=getattr(var, 'units', ''))
                ax.set(xlabel=labels[1], ylabel=labels[0])
                ycoord = ds.variables.get(var.dimensions[axes[0]])
                if ycoord is not None and getattr(ycoord, 'positive', '').lower() == 'down':
                    ax.invert_yaxis()
            if secondary is not None:
                right=ax.twinx();right._data_explorer_secondary=True
                second_color=options.get('secondaryColor','#d95f02')
                if not matplotlib.colors.is_color_like(second_color):raise ValueError('右軸の色が不正です。')
                right.plot(coords[0],secondary['data'],color=second_color,linewidth=width,label=secondary['name'],marker='.' if secondary['data'].size==1 else None)
                if options.get('showCI'):
                    right.fill_between(coords[0],secondary['data']-secondary['stats']['ci95'],secondary['data']+secondary['stats']['ci95'],color=second_color,alpha=.2)
                if error_kind!='none':right.errorbar(coords[0],secondary['data'],yerr=secondary['stats'][error_kind],fmt='none',ecolor=second_color,capsize=3)
                right_label=options.get('secondaryLabel',secondary['name']+(f" ({secondary['units']})" if secondary['units'] else ''))
                if not isinstance(right_label,str) or len(right_label)>200:raise ValueError('右軸のラベルは200文字以内にしてください。')
                right.set_ylabel(right_label,color=second_color);right.tick_params(axis='y',colors=second_color)
                ax.yaxis.label.set_color(color);ax.tick_params(axis='y',colors=color)
                if 'secondaryYlim' in options:
                    bounds=options['secondaryYlim']
                    if not isinstance(bounds,list) or len(bounds)!=2 or not np.isfinite(bounds).all() or bounds[0]>=bounds[1]:raise ValueError('secondaryYlim は小さい順の有限数2要素にしてください。')
                    right.set_ylim(bounds)
                ax.lines[0].set_label(name)
                ax.legend([ax.lines[0],right.lines[0]],[name,secondary['name']],loc='best')
            ax.set_title((name+' / '+secondary['name'] if secondary else name) + (' (mean)' if averaging else '') + (f' {indices}' if indices else ''))
            out = io.BytesIO()
            write_plot(fig,ax,out,options)
            return {'image': base64.b64encode(out.getvalue()).decode(), 'shape': list(data.shape),
                    'strides': strides, 'mode': mode, 'levels': levels.tolist() if levels is not None else None,
                    'axes': [var.dimensions[a] for a in axes], 'indices': indices,
                    'meanAxes': [var.dimensions[a] for a in mean_axes], 'group': options.get('group', 'none'),
                    'polar': polar, 'values': data.tolist() if data.size <= 4096 else None,
                    'statistics': {k: np.ma.asarray(v).tolist() for k,v in statistics.items()} if data.size <= 4096 else None,
                    'secondary': None if secondary is None else {'variable':secondary['name'],'units':secondary['units'],'values':secondary['data'].tolist() if secondary['data'].size<=4096 else None,'count':np.asarray(secondary['stats']['count']).tolist() if secondary['data'].size<=4096 else None},
                    'tickLabels': tick_labels, 'sampleCountRange': [int(np.min(statistics['count'])),int(np.max(statistics['count']))]}
        finally:
            plt.close(fig)


def extract(path, names, filters, unique=False):
    """Align numeric variables by dimension name, then apply AND conditions."""
    import csv
    if type(unique) is not bool:raise ValueError('unique は true / false にしてください。')
    if not isinstance(names, list) or not 1 <= len(names) <= 20 or len(set(names)) != len(names):
        raise ValueError('抽出する変数を1〜20個選択してください。')
    if not isinstance(filters, list) or len(filters) > 10:
        raise ValueError('条件は10個以内にしてください。')
    with Dataset(path) as ds:
        used = names + [f['variable'] for f in filters]
        dims = []
        for name in used:
            var = ds.variables[name]
            if not np.issubdtype(var.dtype, np.number) and np.dtype(var.dtype).kind not in ('U','S','O','b'):
                raise ValueError('数値または文字列変数のみ抽出できます。')
            for dim in var.dimensions:
                if dim not in dims:
                    dims.append(dim)
        def predicate(data, mask, condition):
            operation = condition.get('op', 'eq')
            if np.issubdtype(data.dtype,np.bool_):
                value=str(condition['value']).lower()
                if operation!='eq' or value not in ('true','false','1','0'):raise ValueError('真偽値は true / false の一致条件を指定してください。')
                return (data==(value in ('true','1'))) & ~mask
            if not np.issubdtype(data.dtype,np.number):
                if operation != 'eq' or float(condition.get('tolerance',0)) != 0:
                    raise ValueError('文字列の条件には許容誤差0の一致を指定してください。')
                return (data.astype(str) == str(condition['value'])) & ~mask
            low = float(condition['value'])
            tolerance = float(condition.get('tolerance', 0))
            if not np.isfinite([low, tolerance]).all() or tolerance < 0:
                raise ValueError('条件値と許容誤差には有限数、許容誤差には0以上を指定してください。')
            if operation == 'eq':
                if np.issubdtype(data.dtype, np.integer) and tolerance == 0:
                    from decimal import Decimal
                    number = Decimal(str(condition['value']))
                    keep = data == int(number) if number == number.to_integral_value() else np.zeros(data.shape, bool)
                else:
                    keep = np.abs(data.astype(float)-low) <= tolerance
            elif operation == 'range':
                high = float(condition['max'])
                if not np.isfinite(high) or high < low:
                    raise ValueError('範囲の上限は下限以上の有限数にしてください。')
                keep = (data >= low) & (data <= high)
            else:
                raise ValueError('抽出条件が不正です。')
            return keep & ~mask & np.isfinite(data)
        # Filter 1D coordinates first so a small location selection need not load a whole grid.
        selections = {d: slice(None) for d in dims}
        for condition in filters:
            var = ds.variables[condition['variable']]
            if var.ndim != 1:
                continue
            if var.size > 1000000:
                raise ValueError('条件の1次元変数は100万点以内にしてください。')
            dim = var.dimensions[0]
            data = np.ma.asarray(var[:])
            hits = np.flatnonzero(predicate(np.ma.getdata(data), np.ma.getmaskarray(data), condition))
            previous = selections[dim]
            selections[dim] = hits if isinstance(previous, slice) else np.intersect1d(previous, hits)
        shape = tuple(len(ds.dimensions[d]) if isinstance(selections[d], slice) else len(selections[d]) for d in dims)
        size = int(np.prod(shape, dtype=object))
        if size > 500000:
            raise ValueError('1次元条件で絞った後の対象が50万点を超えます。ID・緯度・経度などの条件を追加してください。')
        def aligned(name):
            var = ds.variables[name]
            if size == 0:
                return np.empty(shape,dtype=var.dtype), np.ones(shape, dtype=bool)
            data = np.ma.asarray(var[tuple(selections[d] for d in var.dimensions)] if var.ndim else var[...])
            order = sorted(range(var.ndim), key=lambda i: dims.index(var.dimensions[i]))
            data = data.transpose(order)
            layout = [shape[i] if d in var.dimensions else 1 for i,d in enumerate(dims)]
            data = data.reshape(layout)
            return (np.broadcast_to(np.ma.getdata(data), shape),
                    np.broadcast_to(np.ma.getmaskarray(data), shape))
        match = np.ones(shape, dtype=bool)
        for condition in filters:
            data, mask = aligned(condition['variable'])
            match &= predicate(data, mask, condition)
        matched = np.flatnonzero(match)
        frequencies=None
        unique_count=None
        if unique:
            codes=[]
            for name in names:
                values,missing=aligned(name)
                values,missing=values.ravel()[matched],missing.ravel()[matched]
                numeric=np.issubdtype(values.dtype,np.number)
                if numeric:missing=missing|~np.isfinite(values)
                normalized=np.where(missing,0 if numeric else '',values)
                _,inverse=np.unique(normalized,return_inverse=True)
                inverse[missing]=-1
                codes.append(inverse)
            _,first,frequencies=np.unique(np.column_stack(codes),axis=0,return_index=True,return_counts=True)
            order=np.argsort(first)
            first,frequencies=first[order],frequencies[order]
            unique_count=len(first)
            chosen=matched[first[:1000]]
        else:
            chosen = matched[:1000]
        positions = np.unravel_index(chosen, shape) if dims else ()
        columns = [d+' [index]' for d in dims] + names
        rows = [[int(positions[j][i] if isinstance(selections[dims[j]], slice) else selections[dims[j]][positions[j][i]]) for j in range(len(dims))] for i in range(len(chosen))]
        for name in names:
            data, mask = aligned(name)
            values, missing = data.ravel()[chosen], mask.ravel()[chosen]
            for i, (v, m) in enumerate(zip(values, missing)):
                value = None if m or (np.issubdtype(data.dtype,np.number) and not np.isfinite(v)) else scalar(v)
                if isinstance(value, int) and abs(value) > 9007199254740991:
                    value = str(value)
                rows[i].append(value)
        if unique:
            columns.append('出現回数 [count]')
            for row,frequency in zip(rows,frequencies[:1000]):row.append(int(frequency))
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        writer.writerow([("'"+c) if c.startswith(('=', '+', '-', '@', '\t', '\r')) else c for c in columns])
        writer.writerows([[("'"+v) if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for v in row] for row in rows])
        return {'columns': columns, 'rows': rows, 'matched': int(len(matched)),
                'unique':unique,'uniqueCount':unique_count,'truncated': (unique_count if unique else len(matched)) > 1000, 'csv': out.getvalue()}


def fixed_indices(ds, var, axes, indices, fixed_values):
    fixed = [i for i in range(var.ndim) if i not in axes]
    if len(indices) != len(fixed):
        raise ValueError('固定次元の数が一致しません。')
    result = list(indices)
    for j, a in enumerate(fixed):
        dim = var.dimensions[a]
        if dim not in fixed_values:
            continue
        spec = fixed_values[dim]
        coord = ds.variables.get(dim)
        if coord is None or coord.dimensions != (dim,) or not np.issubdtype(coord.dtype, np.number):
            raise ValueError(dim+' の1次元座標変数がありません。')
        if coord.size > 1000000:
            raise ValueError('座標検索は100万点以内にしてください。')
        value, tolerance = float(spec['value']), float(spec.get('tolerance', 0))
        if not np.isfinite([value, tolerance]).all() or tolerance < 0:
            raise ValueError('座標と許容誤差は有限数、許容誤差は0以上にしてください。')
        data = np.ma.asarray(coord[:], dtype=float)
        hits = np.flatnonzero(np.ma.filled(np.abs(data-value) <= tolerance, False))
        if len(hits) != 1:
            raise ValueError(f'{dim}: 一致する座標が{len(hits)}点あります。値または許容誤差を調整してください。')
        result[j] = int(hits[0])
    return result


def handle(request):
    global SOURCE_SHEET, SOURCE_EDITS, SOURCE_COMMANDS
    SOURCE_SHEET = request.get('sheet')
    SOURCE_EDITS=request.get('edits',[])
    SOURCE_COMMANDS=request.get('commands',[])
    try:
        if request['action'] == 'exportNetCDF':
            result=export_netcdf(request['path'],request['target'])
        elif request['action'] == 'tablePage':
            result=table_page(request['path'],SOURCE_SHEET,request.get('offset',0),request.get('edits'),request.get('commands'))
        elif request['action'] == 'saveTable':
            result=save_table(request['path'],request['target'],SOURCE_SHEET,request['version'],request.get('edits',[]),request.get('commands'))
        elif request['action'] == 'inspect':
            result = inspect(request['path'])
        elif request['action'] == 'extract':
            result = extract(request['path'], request['variables'], request.get('filters', []), request.get('unique',False))
        elif request['action'] == 'plot':
            result = plot(request['path'], request['variable'], request.get('indices', []), request.get('options'))
        else:
            raise ValueError('Unknown action')
        return result
    except Exception as exc:
        return {'error':str(exc)}


def warm_plotting():
    # Run after metadata has been delivered, without reading the data variable.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    figure=plt.figure(figsize=(1,1))
    try:
        figure.text(.1,.5,'0123456789 Data')
        figure.canvas.draw()
    finally:plt.close(figure)


def main():
    warmed=False
    if '--worker' in sys.argv:
        for line in sys.stdin:
            request={}
            try:
                request=json.loads(line)
                result=handle(request)
            except Exception as exc:result={'error':str(exc)}
            print(json.dumps(result,ensure_ascii=True,default=scalar),flush=True)
            if not warmed and request.get('action')=='inspect' and 'error' not in result:
                try:warm_plotting();warmed=True
                except Exception:pass # A plotting failure is reported by the actual plot request.
    else:
        result=handle(json.load(sys.stdin))
        print(json.dumps(result,ensure_ascii=True,default=scalar))
        if 'error' in result:sys.exit(1)


if __name__ == '__main__':
    main()
