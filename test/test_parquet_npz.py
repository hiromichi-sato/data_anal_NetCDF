import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'python'))
import backend,read_cache
from table_source import table_page,save_table,version,export_netcdf

class FormatsTests(unittest.TestCase):
 def setUp(self):
  self.directory=tempfile.TemporaryDirectory();self.root=Path(self.directory.name)
  backend.SOURCE_SHEET=None;backend.SOURCE_COMMANDS=[];backend.SOURCE_EDITS=[];read_cache.clear()
  self.path=self.root/'source.parquet'
  schema=pa.schema([pa.field('ID',pa.string()),pa.field('time',pa.timestamp('ns',tz='UTC')),pa.field('lat',pa.float64()),pa.field('lon',pa.float64()),pa.field('temperature',pa.float64()),pa.field('large',pa.uint64()),pa.field('active',pa.bool_())],metadata={b'project':b'ocean'})
  self.table=pa.Table.from_pydict({'ID':['001','NA',None,'001'],'time':[datetime(2001,1,1,tzinfo=timezone.utc),datetime(2001,1,15,tzinfo=timezone.utc),datetime(2001,2,1,tzinfo=timezone.utc),datetime(2001,2,15,tzinfo=timezone.utc)],'lat':[30.,30.,31.,31.],'lon':[140.,141.,140.,141.],'temperature':[10.,12.,14.,None],'large':[2**63+5,None,2**63+7,2**63+8],'active':[True,False,None,True]},schema=schema)
  pq.write_table(self.table,self.path)
 def tearDown(self):backend.SOURCE_COMMANDS=[];backend.SOURCE_EDITS=[];read_cache.clear();self.directory.cleanup()
 def test_parquet_inspection_and_plots(self):
  info=backend.inspect(str(self.path));self.assertEqual(info['metadata']['format'],'PARQUET')
  self.assertEqual(backend.extract(str(self.path),['ID'],[{'variable':'ID','value':'NA'}])['matched'],1)
  self.assertEqual(backend.extract(str(self.path),['ID'],[{'variable':'active','value':'true'}])['matched'],2)
  r=backend.plot(str(self.path),'temperature',[],{'mode':'line','xColumn':'time','group':'month'})
  self.assertEqual(r['values'],[11,14])
  self.assertTrue(backend.plot(str(self.path),'temperature',[],{'mode':'horizontal','axes':[0],'geoCoordinates':{'latitude':'lat','longitude':'lon'}})['image'])
 def test_parquet_edit_save_preserves_schema(self):
  original=self.path.read_bytes();out=self.root/'edited.parquet'
  save_table(str(self.path),str(out),None,version(self.path),[{'row':0,'column':4,'value':'20'},{'row':1,'column':5,'value':str(2**63+10)}])
  actual=pq.read_table(out);self.assertTrue(actual.schema.equals(self.table.schema,check_metadata=True))
  self.assertEqual(actual['temperature'][0].as_py(),20)
  self.assertEqual(actual['large'][1].as_py(),2**63+10)
  self.assertEqual(actual['time'].to_pylist(),self.table['time'].to_pylist())
  self.assertEqual(original,self.path.read_bytes())
  with self.assertRaises(Exception):save_table(str(self.path),str(out),None,version(self.path),[{'row':0,'column':5,'value':'-1'}])
  self.assertEqual(pq.read_table(out)['large'][1].as_py(),2**63+10)
 def test_parquet_calculation_and_netcdf_export(self):
  backend.SOURCE_COMMANDS=['twice = temperature * 2']
  self.assertIn('twice',[v['name'] for v in backend.inspect(str(self.path))['variables']])
  self.assertEqual(backend.extract(str(self.path),['ID'],[{'variable':'ID','value':'NA'}])['matched'],1)
  out=self.root/'table.nc';save_table(str(self.path),str(out),None,version(self.path),[],['twice = temperature * 2'])
  backend.SOURCE_COMMANDS=[]
  r=backend.extract(str(out),['ID','large','twice'],[])
  self.assertEqual(r['rows'][0][-3:],['001',str(2**63+5),20])
  self.assertEqual(r['rows'][1][-3:-1],['NA',None])
  self.assertIsNone(r['rows'][2][-3])
  raw=backend.extract(str(out),['time__ticks'],[])
  self.assertEqual(raw['rows'][0][-1],str(self.table['time'].cast(pa.int64())[0].as_py()))
 def test_npz_grid_and_save(self):
  path=self.root/'grid.npz';np.savez_compressed(path,lat=np.array([30,31,32]),lon=np.array([140,141,142,143]),time=np.array([0,1]),temperature=np.arange(24).reshape(2,3,4))
  info=backend.inspect(str(path));v=next(v for v in info['variables'] if v['name']=='temperature');self.assertEqual(v['dimensions'],['time','lat','lon'])
  r=backend.plot(str(path),'temperature',[0],{'axes':[1,2],'render':'pcolormesh','geoCoordinates':{'latitude':'lat','longitude':'lon'}});self.assertTrue(r['image'])
  result=backend.extract(str(path),['temperature'],[{'variable':'lat','value':31}]);self.assertEqual(result['matched'],8)
  out=self.root/'grid.nc';export_netcdf(str(path),str(out))
  self.assertEqual(next(v for v in backend.inspect(str(out))['variables'] if v['name']=='temperature')['shape'],[2,3,4])
 def test_npz_points_and_pickle_rejection(self):
  path=self.root/'points.npz';np.savez(path,lat=np.array([30,30,31,31]),lon=np.array([140,141,140,141]),v=np.array([1,2,3,4]))
  r=backend.plot(str(path),'v',[],{'axes':[0],'geoCoordinates':{'latitude':'lat','longitude':'lon'}});self.assertEqual(r['geometry'],'scattered')
  bad=self.root/'unsafe.npz';np.savez(bad,v=np.array([{'value':1}],dtype=object))
  with self.assertRaises(ValueError):backend.inspect(str(bad))
 def test_npz_curvilinear_coordinates(self):
  path=self.root/'curved.npz';lat,lon=np.meshgrid([30.,31.,32.],[140.,141.,142.,143.],indexing='ij')
  np.savez(path,latitude=lat+lon*.001,longitude=lon+lat*.001,temperature=np.arange(12).reshape(3,4))
  r=backend.plot(str(path),'temperature',[],{'axes':[0,1],'geoCoordinates':{'latitude':'latitude','longitude':'longitude'},'render':'pcolormesh'})
  self.assertTrue(r['image'])
 def test_netcdf_export_names_and_scalar(self):
  from netCDF4 import Dataset
  path=self.root/'named.npz';np.savez(path,**{'sea/temp':np.arange(6).reshape(2,3),'scalar':np.array(7)})
  out=self.root/'named.nc';export_netcdf(str(path),str(out))
  with Dataset(out) as data:
   self.assertIn('sea_temp',data.variables)
   self.assertEqual(data.variables['sea_temp'].sde_original_name,'sea/temp')
   self.assertEqual(data.variables['scalar'][...],7)
 def test_nanosecond_timestamps(self):
  values=[978307200000000123,979516800000000456,980985600000000789,982195200000000012]
  table=self.table.set_column(1,self.table.schema.field('time'),pa.array(values,type=pa.timestamp('ns',tz='UTC')))
  pq.write_table(table,self.path)
  self.assertEqual(backend.inspect(str(self.path))['metadata']['format'],'PARQUET')
  page=table_page(str(self.path));self.assertIn('000000123',page['rows'][0][1])
  out=self.root/'exact.parquet'
  save_table(str(self.path),str(out),None,version(self.path),[{'row':1,'column':1,'value':'2001-01-15T00:00:00.000000999Z'}])
  actual=pq.read_table(out)['time'].cast(pa.int64()).to_pylist()
  self.assertEqual(actual[0],values[0]);self.assertEqual(actual[1],979516800000000999)
 def test_netcdf_copy_export(self):
  path=self.root/'grid.npz';np.savez(path,v=np.arange(12).reshape(3,4));first=self.root/'first.nc';export_netcdf(str(path),str(first));copy=self.root/'copy.nc';export_netcdf(str(first),str(copy));self.assertEqual(first.read_bytes(),copy.read_bytes())
