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
