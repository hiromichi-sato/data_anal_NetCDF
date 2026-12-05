"""Read Excel sheets and save explicit cell edits without modifying the source by default."""
import csv
import hashlib
import io
import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from csv_source import CSVDataset


def version(path):
    digest=hashlib.sha256()
    with open(path,'rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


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
        stream=io.StringIO(newline='');csv.writer(stream).writerows(rows)
        # Reuse the same typed-column inference without leaking workbook files.
        with tempfile.TemporaryDirectory(prefix='data-explorer-') as directory:
            temporary=Path(directory)/'sheet.csv';temporary.write_text(stream.getvalue(),encoding='utf-8')
            super().__init__(temporary)
        self.data_model='XLSX'
        self.attributes.update(sheet=active,sheets=', '.join(names),formula_values='Cached Excel results; formulas are not recalculated')
        self.sheets=names;self.sheet=active


def table_rows(path,sheet=None):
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


def table_page(path,sheet=None,offset=0,edits=None,commands=None):
    if type(offset) is not int or offset<0:raise ValueError('ページ番号が不正です。')
    original_version=version(path)
    rows,info=table_rows(path,sheet)
    if version(path)!=original_version:raise ValueError('読み込み中に元ファイルが変更されました。再読み込みしてください。')
    original_width=len(rows[0])
    apply_edits(rows,edits or [])
    from calculations import calculate_rows
    rows,assigned=calculate_rows(rows,commands or [])
    data=rows[1:];page=data[offset:offset+50]
    return {'headers':rows[0],'rows':[[str(v)[:2000] for v in row] for row in page],
            'truncated':[[len(str(v))>2000 for v in row] for row in page],
            'offset':offset,'total':len(data),'version':original_version,'computed':assigned,'originalWidth':original_width,**info}


def apply_edits(rows,edits):
    if not isinstance(edits,list) or len(edits)>10000:raise ValueError('編集は10000セル以内にしてください。')
    for edit in edits:
        row,col,value=edit.get('row'),edit.get('column'),edit.get('value')
        if type(row) is not int or not 0<=row<len(rows)-1 or type(col) is not int or not 0<=col<len(rows[0]) or not isinstance(value,str) or len(value)>100000:
            raise ValueError('編集セルが範囲外または不正です。')
        rows[row+1][col]=value


def save_table(path,target,sheet,expected_version,edits,commands=None):
    if version(path)!=expected_version:raise ValueError('元ファイルが変更されています。開き直してから編集してください。')
    suffix=Path(path).suffix.lower()
    if suffix not in ('.csv','.xlsx') or Path(target).suffix.lower()!=suffix:raise ValueError('元ファイルと同じ拡張子で保存してください。')
    rows,info=table_rows(path,sheet)
    apply_edits(rows,edits)
    from calculations import calculate_rows
    rows,assigned=calculate_rows(rows,commands or [])
    workbook=None
    descriptor,temporary=tempfile.mkstemp(prefix='.data-explorer-',suffix=suffix,dir=str(Path(target).parent))
    os.close(descriptor)
    try:
        if suffix=='.csv':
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
        if version(path)!=expected_version:raise ValueError('保存中に元ファイルが変更されました。再読み込みしてください。')
        os.replace(temporary,target)
        return {'path':target,'changed':len(edits),'computed':assigned}
    finally:
        if workbook is not None:workbook.close()
        if os.path.exists(temporary):os.unlink(temporary)


def derived_table(path,sheet,edits,commands):
    rows,info=table_rows(path,sheet)
    apply_edits(rows,edits)
    from calculations import calculate_rows
    rows,assigned=calculate_rows(rows,commands)
    stream=io.StringIO(newline='');csv.writer(stream).writerows(rows)
    with tempfile.TemporaryDirectory(prefix='data-explorer-session-') as directory:
        file=Path(directory)/'session.csv';file.write_text(stream.getvalue(),encoding='utf-8')
        data=CSVDataset(file)
    data.data_model='XLSX' if str(path).lower().endswith('.xlsx') else 'CSV'
    data.sheets=info.get('sheets',[]);data.sheet=info.get('sheet')
    data.attributes.update(session='In-memory edits and calculations; source file unchanged',calculated_columns=', '.join(assigned),edited_cells=len(edits))
    return data
