import os
os.environ['MPLCONFIGDIR'] = '/tmp/netcdf-mpl-test'
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np
from netCDF4 import Dataset
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from backend import inspect, plot

class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'sample.nc')
        with Dataset(self.path, 'w') as ds:
            for dim, size in [('time', 2), ('lat', 12), ('lon', 15)]:
                ds.createDimension(dim, size)
                c = ds.createVariable(dim, 'f4', (dim,))
                c[:] = np.arange(size)
            v = ds.createVariable('temperature', 'f4', ('time', 'lat', 'lon'), fill_value=-999)
            v.units = 'K'
            v[:] = np.arange(360).reshape(2,12,15)
            v[0,0,0] = -999
    def tearDown(self):
        self.temp.cleanup()
    def test_metadata_and_coordinates(self):
        result = inspect(self.path)
        self.assertIn('lat = [', result['dump'])
        self.assertEqual(result['variables'][0]['shape'], [2,12,15])
    def test_contour_slice(self):
        import base64
        result = plot(self.path, 'temperature', [1])
        self.assertEqual(result['shape'], [12,15])
        self.assertTrue(base64.b64decode(result['image']).startswith(b'\x89PNG\r\n\x1a\n'))
    def test_invalid_slice(self):
        with self.assertRaises(ValueError):
            plot(self.path, 'temperature', [2])
    def test_netcdf3(self):
        p = str(Path(self.temp.name)/'classic.nc')
        with Dataset(p,'w',format='NETCDF3_CLASSIC') as ds:
            ds.createDimension('x',2)
            ds.createDimension('y',3)
            ds.createVariable('v','f4',('x','y'))[:] = np.arange(6).reshape(2,3)
        self.assertEqual(plot(p,'v',[])['shape'],[2,3])
    def test_empty_data(self):
        with Dataset(self.path,'a') as ds:
            ds.variables['temperature'][:] = -999
        with self.assertRaises(ValueError):
            plot(self.path,'temperature',[0])
    def test_sampling(self):
        p=str(Path(self.temp.name)/'large.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('x',600)
            ds.createDimension('y',700)
            ds.createVariable('v','f4',('x','y'))[:] = np.arange(420000).reshape(600,700)
        r=plot(p,'v',[])
        self.assertTrue(all(n<=256 for n in r['shape']))

if __name__=='__main__':
    unittest.main()
