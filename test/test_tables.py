import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np
from openpyxl import Workbook, load_workbook
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'python'))
import backend
from table_source import table_page,save_table,version,derived_table
from calculations import calculate_rows

class TableTests(unittest.TestCase):
 def setUp(self):
  self.directory=tempfile.TemporaryDirectory();self.path=Path(self.directory.name)/'data.csv'
  self.path.write_text('ID,time,lat,lon,temperature,u,v\nA,2001-01-01,30,140,273.15,3,4\nB,2001-01-15,30,141,275.15,0,2\nC,2001-02-01,31,140,277.15,5,12\nD,2001-02-15,31,141,,8,15\n',encoding='utf-8')
  backend.SOURCE_SHEET=None;backend.SOURCE_EDITS=[];backend.SOURCE_COMMANDS=[]
 def tearDown(self):
  backend.SOURCE_SHEET=None;backend.SOURCE_EDITS=[];backend.SOURCE_COMMANDS=[];self.directory.cleanup()
 def test_csv_analysis(self):
  metadata=backend.inspect(str(self.path))
  self.assertEqual(metadata['metadata']['format'],'CSV')
  self.assertEqual(next(v for v in metadata['extractVariables'] if v['name']=='ID')['numeric'],False)
  r=backend.plot(str(self.path),'temperature',[],{'mode':'line','axes':[0],'xColumn':'time','group':'month','showCI':True})
  self.assertEqual(r['statistics']['count'],[2,1])
  self.assertAlmostEqual(r['values'][0],274.15)
  self.assertTrue(backend.plot(str(self.path),'temperature',[],{'mode':'horizontal','axes':[0],'geoCoordinates':{'latitude':'lat','longitude':'lon'}})['image'])
  r=backend.extract(str(self.path),['ID','temperature'],[{'variable':'ID','value':'B'}])
  self.assertEqual(r['rows'][0][-2:],[ 'B',275.15])
 def test_csv_encoding_and_leading_zero(self):
  self.path.write_bytes('ID;温度\n001;12\n002;13\n'.encode('cp932'))
  info=backend.inspect(str(self.path));self.assertEqual(info['metadata']['attributes'][0]['value'],'CP932')
  self.assertEqual(backend.extract(str(self.path),['ID'],[{'variable':'ID','value':'001'}])['matched'],1)
 def test_edit_preview_and_save(self):
  original=self.path.read_bytes();page=table_page(str(self.path))
  edits=[{'row':0,'column':4,'value':'280'}]
  preview=table_page(str(self.path),edits=edits)
  self.assertEqual(preview['rows'][0][4],'280')
  self.assertEqual(self.path.read_bytes(),original)
  output=self.path.with_name('edited.csv');save_table(str(self.path),str(output),None,page['version'],edits)
  self.assertEqual(list(csv.reader(output.read_text().splitlines()))[1][4],'280')
  self.assertEqual(self.path.read_bytes(),original)
 def test_categorical_boxplot(self):
  self.path.write_text('ID,value\nA,1\nB,3\nA,5\nB,7\nA,NA\n')
  r=backend.plot(str(self.path),'value',[],{'mode':'boxplot','boxGroup':'ID'})
  self.assertEqual(r['boxplot']['labels'],['A','B'])
  self.assertEqual(r['boxplot']['count'],[2,2])
  self.assertEqual(r['boxplot']['quartiles'],[[2,3,4],[4,5,6]])
 def test_csv_two_axis_monthly_means(self):
  r=backend.plot(str(self.path),'temperature',[],{'mode':'line','axes':[0],'xColumn':'time','group':'month','secondaryVariable':'u','secondaryColor':'#ff0000'})
  self.assertEqual(r['secondary']['values'],[1.5,6.5])
  self.assertEqual(r['secondary']['count'],[2,2])
 def test_unique_rows_and_missing_values(self):
  self.path.write_text('ID,value\nB,2\nA,1\nB,2\nA,NA\nA,NA\n')
  r=backend.extract(str(self.path),['ID','value'],[],True)
  self.assertEqual(r['matched'],5);self.assertEqual(r['uniqueCount'],3)
  self.assertEqual([row[-3:] for row in r['rows']],[['B',2,2],['A',1,1],['A',None,2]])
  self.assertIn('出現回数',r['csv'])
  r=backend.extract(str(self.path),['ID'],[],True)
  self.assertEqual([row[-2:] for row in r['rows']],[['B',2],['A',3]])
  r=backend.extract(str(self.path),['ID'],[{'variable':'ID','value':'Z'}],True)
  self.assertEqual(r['uniqueCount'],0);self.assertEqual(r['rows'],[])
 def test_stale_source_rejected(self):
  v=version(self.path);self.path.write_text(self.path.read_text()+'E,2001-03-01,32,142,281,1,2\n')
  with self.assertRaises(ValueError):save_table(str(self.path),str(self.path.with_name('new.csv')),None,v,[{'row':0,'column':0,'value':'Z'}])
 def test_calculation_preview_and_session(self):
  original=self.path.read_bytes();commands=['temp_c = temperature - 273.15','speed = np.sqrt(u**2 + v**2)']
  preview=table_page(str(self.path),commands=commands)
  self.assertEqual(preview['headers'][-2:],['temp_c','speed']);self.assertEqual(preview['rows'][0][-1],'5.0')
  self.assertEqual(self.path.read_bytes(),original)
  backend.SOURCE_COMMANDS=commands
  self.assertIn('speed',[v['name'] for v in backend.inspect(str(self.path))['variables']])
  result=backend.plot(str(self.path),'speed',[],{'mode':'histogram','histBins':4})
  self.assertEqual(result['histogram']['valid'],4)
  self.assertEqual(self.path.read_bytes(),original)
 def test_calculation_save_and_safe_language(self):
  output=self.path.with_name('calculated.csv');save_table(str(self.path),str(output),None,version(self.path),[],['speed = sqrt(u**2 + v**2)'])
  self.assertEqual(list(csv.reader(output.read_text().splitlines()))[1][-1],'5.0')
  for command in ['import os','x = __import__("os")','x = u.__class__','x = 2 ** 100000','x = open("/tmp/no")','x = [1,2,3]']:
   with self.subTest(command=command),self.assertRaises((ValueError,SyntaxError)):calculate_rows([['u'],['1']], [command])
 def test_excel_sheets_and_save(self):
  path=self.path.with_suffix('.xlsx');book=Workbook();sheet=book.active;sheet.title='Ocean';sheet.append(['ID','temperature','u','v']);sheet.append(['A',273,3,4]);sheet.append(['B',275,5,12]);other=book.create_sheet('Other');other.append(['value','formula']);other.append([4,'=A2*2']);book.save(path);book.close()
  info=backend.inspect(str(path));self.assertEqual(info['metadata']['sheets'],['Ocean','Other'])
  backend.SOURCE_SHEET='Other';self.assertEqual(backend.inspect(str(path))['metadata']['sheet'],'Other');backend.SOURCE_SHEET=None
  output=path.with_name('edited.xlsx');save_table(str(path),str(output),'Ocean',version(path),[{'row':0,'column':1,'value':'280'}],['speed = sqrt(u**2 + v**2)'])
  check=load_workbook(output,data_only=False);self.assertEqual(check['Ocean']['B2'].value,280);self.assertEqual(check['Ocean']['E2'].value,5);self.assertEqual(check['Other']['B2'].value,'=A2*2');check.close()
 def test_plot_json_style(self):
  result=backend.plot(str(self.path),'temperature',[],{'mode':'histogram','title':'Custom','xLabel':'Temperature','yLabel':'Count','figureSize':[6,4],'dpi':100,'xlim':[270,290]})
  self.assertTrue(result['image'])
  with self.assertRaises(ValueError):backend.plot(str(self.path),'temperature',[],{'mode':'histogram','figureSize':[10000,10000]})
