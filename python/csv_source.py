"""Bounded CSV table adapter for the read-only scientific data pipeline."""
import csv
import io
import os
import re
from datetime import datetime, timezone
import numpy as np


class Dimension:
    def __init__(self, size): self.size = size
    def __len__(self): return self.size
    def isunlimited(self): return False


class Column:
    def __init__(self, values, dimension, attributes=None):
        self.data = values
        self.dimensions = (dimension,)
        self.shape = values.shape
        self.size = values.size
        self.ndim = 1
        self.dtype = values.dtype
        self.attributes = attributes or {}
    def __getitem__(self, selection): return self.data[selection]
    def ncattrs(self): return list(self.attributes)
    def getncattr(self, name): return self.attributes[name]
    def __getattr__(self, name):
        if name in self.attributes: return self.attributes[name]
        raise AttributeError(name)


class CSVDataset:
    def __init__(self, path):
        if os.path.getsize(path) > 64*1024*1024:
            raise ValueError('CSV は64 MiB以内にしてください。')
        with open(path,'rb') as stream:raw=stream.read()
        try:
            text = raw.decode('utf-8-sig'); encoding = 'UTF-8'
        except UnicodeDecodeError:
            text = raw.decode('cp932'); encoding = 'CP932'
        try: dialect = csv.Sniffer().sniff(text[:65536], delimiters=',;\t')
        except csv.Error: dialect = csv.excel
        reader = csv.reader(io.StringIO(text, newline=''), dialect)
        headers = next(reader, [])
        headers = [h.strip() for h in headers]
        if not headers or any(not h for h in headers) or len(set(headers)) != len(headers):
            raise ValueError('CSV の先頭行には重複・空欄のない列名を指定してください。')
        if len(headers)>256:raise ValueError('CSV は256列以内にしてください。')
        columns = [[] for _ in headers]
        cells = 0
        for line, row in enumerate(reader, 2):
            if not row or not any(value.strip() for value in row): continue
            if len(row) != len(headers):
                raise ValueError(f'CSV {line}行目の列数がヘッダーと一致しません。')
            cells += len(row)
            if cells > 2000000: raise ValueError('CSV は200万セル以内にしてください。')
            for column, value in zip(columns, row): column.append(value)
        if not columns[0]: raise ValueError('CSV にデータ行がありません。')
        self._initialize(headers,columns,encoding,dialect.delimiter)

    def _initialize(self,headers,columns,encoding,delimiter):
        if not columns or not columns[0]:raise ValueError('表にデータ行がありません。')
        dimension = 'row'
        while dimension in headers: dimension = '_'+dimension
        self.dimensions = {dimension: Dimension(len(columns[0]))}
        self.variables = {}
        for name, raw_values in zip(headers, columns):
            mask = np.array([v.strip().lower() in ('', 'na', 'n/a', 'null', 'nan') for v in raw_values])
            strings=np.char.strip(np.asarray(raw_values,dtype=str))
            unsigned=np.char.lstrip(strings,'+-')
            digit=np.char.isdecimal(unsigned)
            attributes = {'long_name': name}
            try:
                if np.any(~mask & digit & np.char.startswith(unsigned,'0') & (np.char.str_len(unsigned)>1)): raise ValueError('preserve leading zero ID')
                integer = bool(np.any(~mask)) and bool(np.all(digit[~mask]))
                values = np.where(mask,'0',strings).astype('i8' if integer else 'f8')
                mask |= ~np.isfinite(values)
            except (ValueError, OverflowError):
                dates = []
                try:
                    for value,m in zip(raw_values,mask):
                        if m: dates.append(0); continue
                        if not re.match(r'^\d{4}-\d{2}-\d{2}',value.strip()): raise ValueError('not ISO date')
                        date = datetime.fromisoformat(value.strip().replace('Z','+00:00'))
                        if date.tzinfo is None: date = date.replace(tzinfo=timezone.utc)
                        dates.append(date.timestamp()/86400)
                    values = np.array(dates,dtype=float)
                    attributes.update(units='days since 1970-01-01 00:00:00',calendar='standard',long_name=name+' (ISO 8601 → UTC)')
                except (ValueError, OverflowError):
                    values = np.array(raw_values,dtype=str)
            self.variables[name] = Column(np.ma.array(values,mask=mask),dimension,attributes)
        self.variables[dimension] = Column(np.ma.array(np.arange(len(columns[0]))),dimension,{'long_name':'CSV row index (0-based)'})
        self.groups = {}
        self.data_model = 'CSV'
        self.attributes = {'encoding':encoding,'delimiter':repr(delimiter),'rows':len(columns[0]),'columns':len(headers),
                           'missing_values':'empty, NA, N/A, NULL, NaN; non-finite numeric values excluded'}
    def ncattrs(self): return list(self.attributes)
    def getncattr(self,name): return self.attributes[name]
    def __enter__(self): return self
    def __exit__(self,*args): return False
