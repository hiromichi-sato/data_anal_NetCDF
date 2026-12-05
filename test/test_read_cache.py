import os
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np
from netCDF4 import Dataset
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'python'))
import backend,read_cache

class ReadCacheTests(unittest.TestCase):
 def setUp(self):self.directory=tempfile.TemporaryDirectory();read_cache.clear();backend.SOURCE_SHEET=None;backend.SOURCE_EDITS=[];backend.SOURCE_COMMANDS=[]
 def tearDown(self):read_cache.clear();backend.SOURCE_EDITS=[];backend.SOURCE_COMMANDS=[];self.directory.cleanup()
 def test_native_slice_copy_and_file_change(self):
  path=Path(self.directory.name)/'v.nc'
  with Dataset(path,'w') as ds:ds.createDimension('x',4);ds.createVariable('v','f4',('x',))[:]=[1,2,3,4]
  with backend.Dataset(str(path)) as ds:
   first=ds.variables['v'][:2];first[0]=99
   np.testing.assert_equal(ds.variables['v'][:2],[1,2])
  with Dataset(path,'a') as ds:ds.variables['v'][0]=10
  with backend.Dataset(str(path)) as ds:np.testing.assert_equal(ds.variables['v'][:2],[10,2])
 def test_table_reuse_state_and_invalidation(self):
  path=Path(self.directory.name)/'v.csv';path.write_text('v\n1\n2\n')
  self.assertIs(backend.Dataset(str(path)),backend.Dataset(str(path)))
  backend.SOURCE_COMMANDS=['v = v * 2'];self.assertEqual(backend.Dataset(str(path)).variables['v'][0],2)
  backend.SOURCE_COMMANDS=['v = v * 3'];self.assertEqual(backend.Dataset(str(path)).variables['v'][0],3)
  backend.SOURCE_COMMANDS=[];path.write_text('v\n8\n9\n');self.assertEqual(backend.Dataset(str(path)).variables['v'][0],8)
 def test_budget(self):
  from unittest.mock import patch
  with patch.object(read_cache,'LIMIT',16):
   read_cache.put('a',np.zeros(2),16);read_cache.put('b',np.ones(2),16)
   self.assertIsNone(read_cache.get('a'));self.assertIsNotNone(read_cache.get('b'))
   read_cache.put('big',np.zeros(3),24);self.assertIsNone(read_cache.get('big'));self.assertLessEqual(read_cache.used,16)
 def test_pages_reuse_rows_calculations_and_hash(self):
  from unittest.mock import patch
  import table_source
  path=Path(self.directory.name)/'pages.csv';path.write_text('v\n'+''.join(f'{i}\n' for i in range(110)))
  with patch.object(table_source,'_table_rows',wraps=table_source._table_rows) as reader, patch('calculations.calculate_rows',wraps=__import__('calculations').calculate_rows) as calculate, patch.object(table_source.hashlib,'sha256',wraps=table_source.hashlib.sha256) as digest:
   first=table_source.table_page(path);second=table_source.table_page(path,offset=50)
   self.assertEqual(second['rows'][0],['50']);self.assertEqual(reader.call_count,1);self.assertEqual(digest.call_count,1);self.assertEqual(calculate.call_count,0)
   edits=[{'row':0,'column':0,'value':'9'}];commands=['double = v * 2']
   preview=table_source.table_page(path,edits=edits,commands=commands)
   table_source.table_page(path,offset=50,edits=edits,commands=commands)
   self.assertEqual(calculate.call_count,1);self.assertEqual(preview['rows'][0],['9','18.0'])
   self.assertEqual(table_source.table_page(path)['rows'][0],['0'])
   target=path.with_name('saved.csv');table_source.save_table(path,target,None,first['version'],edits)
   self.assertEqual(table_source.table_page(path)['rows'][0],['0'])
   self.assertEqual(table_source.table_page(target)['rows'][0],['9'])
   path.write_text('v\n42\n');self.assertEqual(table_source.table_page(path)['rows'][0],['42'])
   with self.assertRaises(ValueError):table_source.save_table(path,target,None,first['version'],[])
