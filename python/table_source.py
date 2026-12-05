"""Read Excel sheets and save explicit cell edits without modifying the source by default."""
import csv
import hashlib
import io
import os
import re
import tempfile
import sys
import json
import read_cache
from datetime import date, datetime
from pathlib import Path
from csv_source import CSVDataset


def version(path,refresh=False):
    token=read_cache.token(path);key=('table-hash',token)
    cached=read_cache.get(key)
    if not refresh and cached is not None:return cached
    digest=hashlib.sha256()
    with open(path,'rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    if token!=read_cache.token(path):raise ValueError('読み込み中に元ファイルが変更されました。')
    value=digest.hexdigest();read_cache.put(key,value,len(value))
    return value


def row_bytes(rows):
    return sys.getsizeof(rows)+sum(sys.getsizeof(row)+sum(sys.getsizeof(value) for value in row) for row in rows)


def edited_rows(rows,edits):
    if not isinstance(edits,list) or len(edits)>10000:raise ValueError('編集は10000セル以内にしてください。')
    result=list(rows);copied=set()
    for edit in edits:
        if not isinstance(edit,dict):raise ValueError('編集セルが不正です。')
        index=edit.get('row')
        if type(index) is int and 0<=index<len(rows)-1 and index not in copied:
            result[index+1]=list(rows[index+1]);copied.add(index)
    apply_edits(result,edits)
    return result


def prepared_rows(path,sheet,edits,commands):
    if not edits and not commands:
        rows,info=table_rows(path,sheet);return rows,info,[]
    state=hashlib.sha256(json.dumps([edits,commands],sort_keys=True).encode()).hexdigest()
    token=read_cache.token(path);key=('prepared-rows',token,sheet,state)
    cached=read_cache.get(key)
    if cached is not None:return cached
    rows,info=table_rows(path,sheet)
    from calculations import calculate_rows
    rows,assigned=calculate_rows(edited_rows(rows,edits),commands)
    result=(tuple(tuple(row) for row in rows),info,assigned)
    if token==read_cache.token(path):read_cache.put(key,result,row_bytes(result[0]))
    return result


def workbook_sheet(path,sheet=None):
    from openpyxl import load_workbook
    if os.path.getsize(path)>64*1024*1024:raise ValueError('Excel は64 MiB以内にしてください。')
    book=load_workbook(path,read_only=True,data_only=True)
    try:
        names=book.sheetnames
        if sheet is not None and sheet not in names:raise ValueError('指定のシートがありません。')
        active=sheet or names[0]
        if (book[active].max_column or 0)>256 or (book[active].max_row or 0)>2000001:raise ValueError('シートの範囲は256列・200万行以内にしてください。')
        rows=[];cells=0
        for row in book[active].iter_rows(values_only=True):
            # Styled blank cells must not manufacture millions of data columns.
            values=list(row)
            while values and values[-1] is None:values.pop()
            if len(values)>256:raise ValueError('Excel の列数は256以内にしてください。')
            cells+=len(values)
            if cells>2000000:raise ValueError('シートは200万セル以内にしてください。')
            rows.append(values)
        while rows and not any(v is not None for v in rows[-1]):rows.pop()
        if not rows:raise ValueError('シートにデータがありません。')
        headers=[str(v).strip() if v is not None else '' for v in rows[0]]
        if not headers or any(not h for h in headers) or len(set(headers))!=len(headers):raise ValueError('シートの先頭行には重複・空欄のない列名が必要です。')
        width=len(headers)
        if len(rows)*width>2000000:raise ValueError('シートは200万セル以内にしてください。')
        normalized=[headers]
        for row in rows[1:]:
            if len(row)>width:raise ValueError('ヘッダーより列数の多いデータ行があります。')
            normalized.append([v.isoformat() if isinstance(v,(date,datetime)) else '' if v is None else str(v) for v in row]+['']*(width-len(row)))
        return normalized,names,active
    finally:book.close()


class ExcelDataset(CSVDataset):
    def __init__(self,path,sheet=None):
        rows,names,active=workbook_sheet(path,sheet)
        self._initialize(rows[0],[list(column) for column in zip(*rows[1:])],'Excel XML',',')
        self.data_model='XLSX'
        self.attributes.update(sheet=active,sheets=', '.join(names),formula_values='Cached Excel results; formulas are not recalculated')
        self.sheets=names;self.sheet=active


def _table_rows(path,sheet=None):
    if str(path).lower().endswith('.parquet'):
        from parquet_source import parquet_rows
        return parquet_rows(path)
    if str(path).lower().endswith('.xlsx'):
        rows,names,active=workbook_sheet(path,sheet)
        return rows,{'sheets':names,'sheet':active}
    raw=Path(path).read_bytes()
    if len(raw)>64*1024*1024:raise ValueError('CSV は64 MiB以内にしてください。')
    try:text=raw.decode('utf-8-sig');encoding='utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8'
    except UnicodeDecodeError:text=raw.decode('cp932');encoding='cp932'
    try:dialect=csv.Sniffer().sniff(text[:65536],delimiters=',;\t')
    except csv.Error:dialect=csv.excel
    rows=list(csv.reader(io.StringIO(text,newline=''),dialect))
    if not rows:raise ValueError('CSV が空です。')
    if len(rows[0])>256 or sum(map(len,rows))>2000000:raise ValueError('表は256列・200万セル以内にしてください。')
    if any(len(row)!=len(rows[0]) for row in rows[1:]):raise ValueError('空行や列数の異なる行があります。編集するには行を揃えてください。')
    return rows,{'encoding':encoding,'delimiter':dialect.delimiter}


def table_rows(path,sheet=None):
    token=read_cache.token(path);key=('raw-rows',token,sheet)
    cached=read_cache.get(key)
    if cached is not None:return cached
    rows,info=_table_rows(path,sheet)
    result=(tuple(tuple(row) for row in rows),{**info,'original_width':len(rows[0])})
    if token==read_cache.token(path):read_cache.put(key,result,row_bytes(result[0]))
    return result


def table_page(path,sheet=None,offset=0,edits=None,commands=None):
    if type(offset) is not int or offset<0:raise ValueError('ページ番号が不正です。')
    original_version=version(path)
    rows,info,assigned=prepared_rows(path,sheet,edits or [],commands or [])
    if version(path)!=original_version:raise ValueError('読み込み中に元ファイルが変更されました。再読み込みしてください。')
    original_width=info.get('original_width',len(rows[0]))
    page=rows[offset+1:offset+51]
    return {'headers':list(rows[0]),'rows':[[str(v)[:2000] for v in row] for row in page],
            'truncated':[[len(str(v))>2000 for v in row] for row in page],
            'offset':offset,'total':len(rows)-1,'version':original_version,'computed':assigned,'originalWidth':original_width,**info}


def apply_edits(rows,edits):
    if not isinstance(edits,list) or len(edits)>10000:raise ValueError('編集は10000セル以内にしてください。')
    for edit in edits:
        row,col,value=edit.get('row'),edit.get('column'),edit.get('value')
        if type(row) is not int or not 0<=row<len(rows)-1 or type(col) is not int or not 0<=col<len(rows[0]) or not isinstance(value,str) or len(value)>100000:
            raise ValueError('編集セルが範囲外または不正です。')
        rows[row+1][col]=value


def save_table(path,target,sheet,expected_version,edits,commands=None):
    if version(path,refresh=True)!=expected_version:raise ValueError('元ファイルが変更されています。開き直してから編集してください。')
    suffix=Path(path).suffix.lower()
    destination=Path(target).suffix.lower()
    if suffix not in ('.csv','.xlsx','.parquet') or destination not in (suffix,'.nc'):raise ValueError('元と同じ形式、または NetCDF（.nc）で保存してください。')
    rows,info=table_rows(path,sheet)
    from calculations import calculate_rows
    rows,assigned=calculate_rows(edited_rows(rows,edits),commands or [])
    workbook=None
    descriptor,temporary=tempfile.mkstemp(prefix='.data-explorer-',suffix=destination,dir=str(Path(target).parent))
    os.close(descriptor)
    try:
        if destination=='.nc':
            save_netcdf_table(path,temporary,rows,edits,assigned)
        elif suffix=='.parquet':
            from parquet_source import save_parquet
            save_parquet(path,temporary,rows,edits,assigned)
        elif suffix=='.csv':
            with open(temporary,'w',encoding=info['encoding'],newline='') as stream:csv.writer(stream,delimiter=info['delimiter']).writerows(rows)
        else:
            from openpyxl import load_workbook
            workbook=load_workbook(path,data_only=False)
            worksheet=workbook[info['sheet']]
            for edit in edits:
                value=edit['value'];cell=worksheet.cell(edit['row']+2,edit['column']+1)
                if value=='':cell.value=None
                elif re.fullmatch(r'[+-]?(?:0|[1-9]\d*)(?:\.\d*)?(?:[eE][+-]?\d+)?',value):
                    cell.value=int(value) if re.fullmatch(r'[+-]?\d+',value) else float(value)
                else:
                    cell.value=value;cell.data_type='s' # edits are literal text, never executable formulas
            for name in set(assigned):
                column=rows[0].index(name)+1
                worksheet.cell(1,column).value=name
                for r,row in enumerate(rows[1:],2):
                    value=row[column-1]
                    worksheet.cell(r,column).value=None if value=='' else float(value)
            workbook.save(temporary)
        if version(path,refresh=True)!=expected_version:raise ValueError('保存中に元ファイルが変更されました。再読み込みしてください。')
        os.replace(temporary,target)
        return {'path':target,'changed':len(edits),'computed':assigned}
    finally:
        if workbook is not None:workbook.close()
        if os.path.exists(temporary):os.unlink(temporary)


def derived_table(path,sheet,edits,commands):
    rows,info,assigned=prepared_rows(path,sheet,edits,commands)
    if str(path).lower().endswith('.parquet'):
        from parquet_source import ParquetDataset,updated_parquet
        data=ParquetDataset(path,updated_parquet(path,rows,edits,assigned))
    else:
        data=CSVDataset.__new__(CSVDataset)
        data._initialize(rows[0],[list(column) for column in zip(*rows[1:])],info.get('encoding','Excel XML'),info.get('delimiter',','))
    data.data_model='PARQUET' if str(path).lower().endswith('.parquet') else 'XLSX' if str(path).lower().endswith('.xlsx') else 'CSV'
    data.sheets=info.get('sheets',[]);data.sheet=info.get('sheet')
    data.attributes.update(session='In-memory edits and calculations; source file unchanged',calculated_columns=', '.join(assigned),edited_cells=len(edits))
    return data


def save_netcdf_table(source,target,rows,edits,assigned):
    import numpy as np
    from netCDF4 import Dataset
    if str(source).lower().endswith('.parquet'):
        from parquet_source import ParquetDataset,updated_parquet
        import pyarrow as pa
        from csv_source import Column
        arrow=updated_parquet(source,rows,edits,assigned)
        data=ParquetDataset(source,arrow)
        # Keep original timestamp ticks as well as the interoperable CF time column.
        for field in arrow.schema:
            if pa.types.is_timestamp(field.type):
                name=field.name+'__ticks'
                while name in data.variables:name+='_'
                column=arrow[field.name].combine_chunks()
                ticks=column.cast(pa.int64()).fill_null(0).to_numpy(zero_copy_only=False)
                mask=column.is_null().to_numpy(zero_copy_only=False)
                data.variables[name]=Column(np.ma.array(ticks,mask=mask),next(iter(data.dimensions)),{'units':field.type.unit,'epoch':'1970-01-01T00:00:00Z','timezone':field.type.tz or 'unspecified','source_column':field.name})
                data.variables[field.name].attributes['source_integer_ticks_variable']=name
    else:
        data=CSVDataset.__new__(CSVDataset)
        data._initialize(rows[0],[list(column) for column in zip(*rows[1:])],'table',',')
    write_dataset_netcdf(data,target)


def write_dataset_netcdf(data,target):
    import json
    import numpy as np
    from netCDF4 import Dataset
    def safe_names(names):
        result={};used=set()
        for name in names:
            base=re.sub(r'[^\w]','_',name) or 'value'
            if base[0].isdigit():base='v_'+base
            candidate=base;number=1
            while candidate in used:candidate=base+'_'+str(number);number+=1
            result[name]=candidate;used.add(candidate)
        return result
    dimension_names=safe_names(data.dimensions)
    variable_names=safe_names(data.variables)
    with Dataset(target,'w',format='NETCDF4') as out:
        out.scientific_data_explorer_names=json.dumps({'dimensions':dimension_names,'variables':variable_names},ensure_ascii=False)
        for name,dim in data.dimensions.items():out.createDimension(dimension_names[name],len(dim))
        out.source_format=data.data_model
        out.history='Exported by Scientific Data Explorer'
        for original,var in data.variables.items():
            name=variable_names[original]
            dimensions=tuple(dimension_names[d] for d in var.dimensions)
            array=np.ma.asarray(var[:]);mask=np.ma.getmaskarray(array)
            numeric=np.issubdtype(var.dtype,np.number)
            if numeric:
                dtype=var.dtype
                if np.issubdtype(dtype,np.integer):
                    # An explicit mask avoids sacrificing a valid integer as a fill value.
                    column=out.createVariable(name,dtype,dimensions,zlib=True)
                    column.set_auto_mask(False);column[:]=np.ma.getdata(array)
                    maskname=name+'__valid'
                    while maskname in variable_names.values() or maskname in out.variables:maskname+='_'
                    out.createVariable(maskname,'i1',dimensions,zlib=True)[:]=(~mask).astype('i1')
                    column.validity_variable=maskname
                else:
                    column=out.createVariable(name,dtype,dimensions,fill_value=np.nan,zlib=True)
                    column[:]=array
            elif np.issubdtype(var.dtype,np.bool_):
                column=out.createVariable(name,'i1',dimensions,fill_value=-1,zlib=True)
                column[:]=np.ma.array(np.ma.getdata(array).astype('i1'),mask=mask);column.original_type='boolean'
            else:
                values=np.ma.getdata(array).astype(str)
                sentinel='__MISSING__'
                while np.any(values==sentinel):sentinel+='_'
                column=out.createVariable(name,str,dimensions,fill_value=sentinel)
                column[:]=np.where(mask,sentinel,values).astype(object)
            for attr in var.ncattrs():
                if attr!='_FillValue':
                    value=var.getncattr(attr)
                    if attr=='source_integer_ticks_variable':value=variable_names.get(value,value)
                    column.setncattr(attr,value)
            if original!=name:column.sde_original_name=original


def export_netcdf(source,target):
    import shutil
    if Path(target).suffix.lower() not in ('.nc','.nc4','.cdf'):raise ValueError('NetCDF の保存先は .nc / .nc4 / .cdf にしてください。')
    original_version=version(source,refresh=True)
    descriptor,temporary=tempfile.mkstemp(prefix='.data-explorer-',suffix='.nc',dir=str(Path(target).parent));os.close(descriptor)
    try:
        if str(source).lower().endswith('.npz'):
            from npz_source import NPZDataset
            with NPZDataset(source) as data:write_dataset_netcdf(data,temporary)
        elif str(source).lower().endswith(('.nc','.nc4','.cdf')):
            shutil.copyfile(source,temporary)
        else:raise ValueError('表データは「名前を付けて保存」で NetCDF を選択してください。')
        if version(source,refresh=True)!=original_version:raise ValueError('保存中に元ファイルが変更されました。')
        os.replace(temporary,target)
        return {'path':target}
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
