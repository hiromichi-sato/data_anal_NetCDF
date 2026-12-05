"""Typed Arrow-backed Parquet tables; no CSV intermediate conversion."""
from datetime import date,datetime
from decimal import Decimal
import os
import numpy as np
from csv_source import CSVDataset,Column,Dimension


def read_arrow(path):
    import pyarrow.parquet as pq
    import pyarrow as pa
    if os.path.getsize(path)>256*1024*1024:raise ValueError('Parquet は256 MiB以内にしてください。')
    file=pq.ParquetFile(path)
    try:
        metadata=file.metadata
        if len(file.schema_arrow)>256 or metadata.num_rows*len(file.schema_arrow)>2000000:raise ValueError('Parquet は256列・200万セル以内にしてください。')
        if sum(metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups))>256*1024*1024:raise ValueError('Parquet の展開後データは256 MiB以内にしてください。')
        names=file.schema_arrow.names
        if not names or len(set(names))!=len(names) or any(not name for name in names):raise ValueError('Parquet の列名は重複・空欄なしで指定してください。')
        for field in file.schema_arrow:
            kind=field.type.value_type if pa.types.is_dictionary(field.type) else field.type
            if not (pa.types.is_integer(kind) or pa.types.is_floating(kind) or pa.types.is_boolean(kind) or pa.types.is_string(kind) or pa.types.is_large_string(kind) or pa.types.is_timestamp(kind) or pa.types.is_date(kind) or pa.types.is_decimal(kind) or pa.types.is_null(kind)):
                raise ValueError('Parquet の列 '+field.name+' は未対応の型です: '+str(field.type)+'。リスト・構造体・バイナリ列は対象外です。')
        return file.read(use_threads=True)
    finally:file.close()


class ParquetDataset(CSVDataset):
    def __init__(self,path,table=None):
        import pyarrow as pa
        table=read_arrow(path) if table is None else table
        dimension='row'
        while dimension in table.column_names:dimension='_'+dimension
        self.dimensions={dimension:Dimension(table.num_rows)};self.variables={}
        for field in table.schema:
            column=table.column(field.name).combine_chunks()
            if pa.types.is_dictionary(column.type):column=column.cast(column.type.value_type)
            kind=column.type;mask=column.is_null().to_numpy(zero_copy_only=False)
            attributes={'long_name':field.name,'arrow_type':str(field.type)}
            for key,value in (field.metadata or {}).items():
                if key.decode('utf8',errors='replace') in ('units','standard_name','long_name','positive','calendar'):attributes[key.decode()]=value.decode('utf8',errors='replace')
            if pa.types.is_timestamp(kind) or pa.types.is_date(kind):
                timestamp=column.cast(pa.timestamp('us'),safe=False).fill_null(pa.scalar(0,pa.timestamp('us')))
                values=timestamp.to_numpy(zero_copy_only=False).astype('int64').astype(float)/86400000000
                attributes.update(units='days since 1970-01-01 00:00:00',calendar='proleptic_gregorian')
            elif pa.types.is_integer(kind) or pa.types.is_floating(kind):
                values=column.fill_null(0).to_numpy(zero_copy_only=False)
                mask=mask|~np.isfinite(values)
            elif pa.types.is_boolean(kind):values=column.fill_null(False).to_numpy(zero_copy_only=False)
            elif pa.types.is_decimal(kind):values=np.array([0 if value is None else float(value) for value in column.to_pylist()]);mask=mask|~np.isfinite(values)
            else:values=np.array(['' if value is None else value for value in column.to_pylist()],dtype=str)
            self.variables[field.name]=Column(np.ma.array(values,mask=mask),dimension,attributes)
        self.variables[dimension]=Column(np.ma.array(np.arange(table.num_rows)),dimension,{'long_name':'Parquet row index (0-based)'})
        self.groups={};self.data_model='PARQUET'
        self.attributes={'rows':table.num_rows,'columns':table.num_columns,'reader':'Apache Arrow / Parquet C++',
                         'schema':str(table.schema),'missing_values':'Arrow nulls and non-finite numeric values'}


def parquet_rows(path):
    table=read_arrow(path)
    def text(value):return '' if value is None else value.isoformat() if isinstance(value,(datetime,date)) else str(value)
    import pyarrow as pa
    columns=[column.cast(pa.string()).to_pylist() if pa.types.is_timestamp(column.type) else column.to_pylist() for column in table.columns]
    return [table.column_names]+[[text(v) for v in row] for row in zip(*columns)],{'format':'PARQUET'}


def updated_parquet(source,rows,edits,assigned):
    import pyarrow as pa
    import pyarrow.parquet as pq
    original=read_arrow(source)
    changed={original.column_names[edit['column']] for edit in edits}|set(assigned)
    table=original
    for name in changed:
        index=rows[0].index(name)
        if name in assigned:
            array=pa.array([None if row[index]=='' else float(row[index]) for row in rows[1:]],type=pa.float64())
            field=pa.field(name,pa.float64())
        else:
            field=original.schema.field(name);kind=field.type
            scalar_kind=kind.value_type if pa.types.is_dictionary(kind) else kind
            import pyarrow.compute as pc
            if pa.types.is_null(scalar_kind):
                scalar_kind=pa.string();field=pa.field(name,scalar_kind,metadata=field.metadata)
            patches={edit['row']:edit['value'] for edit in edits if edit['column']==index}
            positions=sorted(patches)
            replacement=pa.array([None if patches[i]=='' else patches[i] for i in positions],type=pa.string()).cast(scalar_kind,safe=True)
            mask=np.zeros(original.num_rows,dtype=bool);mask[positions]=True
            array=pc.replace_with_mask(original.column(name).combine_chunks().cast(scalar_kind),pa.array(mask),replacement)
            if pa.types.is_dictionary(kind):array=array.dictionary_encode().cast(kind)
        if name in table.column_names:table=table.set_column(table.column_names.index(name),field,array)
        else:table=table.append_column(field,array)
    return table

def save_parquet(source,target,rows,edits,assigned):
    import pyarrow.parquet as pq
    pq.write_table(updated_parquet(source,rows,edits,assigned),target,compression='snappy')
