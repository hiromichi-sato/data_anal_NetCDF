import os
os.environ['MPLCONFIGDIR'] = '/tmp/netcdf-mpl-test'
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np
from netCDF4 import Dataset
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from backend import inspect, plot, extract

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
        self.assertEqual(next(v for v in result['variables'] if v['name']=='temperature')['shape'], [2,12,15])
    def test_contour_slice(self):
        import base64
        result = plot(self.path, 'temperature', [1])
        self.assertEqual(result['shape'], [12,15])
        self.assertTrue(base64.b64decode(result['image']).startswith(b'\x89PNG\r\n\x1a\n'))
    def test_line_arbitrary_axis(self):
        result = plot(self.path, 'temperature', [2,3], {'mode':'line', 'axes':[0], 'lineColor':'#ff0000', 'lineWidth':2})
        self.assertEqual(result['shape'], [2])
        self.assertEqual(result['axes'], ['time'])
        self.assertIsNone(result['levels'])
    def test_one_dimensional_variable(self):
        self.assertIn('time', [v['name'] for v in inspect(self.path)['variables']])
        self.assertEqual(plot(self.path, 'lat', [], {'mode':'line'})['shape'], [12])
    def test_swapped_horizontal_axes(self):
        r = plot(self.path, 'temperature', [0], {'axes':[2,1], 'interval':50, 'vmin':0, 'vmax':200, 'cmap':'coolwarm', 'contourLines':True})
        self.assertEqual(r['shape'], [15,12])
        self.assertEqual(r['levels'], [0,50,100,150,200])
    def test_invalid_plot_options(self):
        for options in [{'interval':0}, {'interval':-1}, {'interval':0.0001}, {'vmin':5,'vmax':2}, {'cmap':'invalid'}, {'axes':[1,1]}, {'mode':'invalid'}, {'interval':float('nan')}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                plot(self.path,'temperature',[0],options)
        with self.assertRaises(ValueError):
            plot(self.path,'temperature',[0,0],{'mode':'line','lineWidth':0})
    def test_depth_four_dimensions(self):
        p = str(Path(self.temp.name)/'ocean.nc')
        with Dataset(p,'w') as ds:
            for name, n in [('time',2),('depth',4),('lat',5),('lon',6)]:
                ds.createDimension(name,n)
                c=ds.createVariable(name,'f4',(name,))
                c[:] = np.arange(n)*10
                if name=='depth':
                    c.units='m'
                    c.positive='down'
            ds.createVariable('salt','f4',('time','depth','lat','lon'))[:] = np.arange(240).reshape(2,4,5,6)
        self.assertEqual(inspect(p)['coordinates']['depth']['values'],[0,10,20,30])
        self.assertEqual(plot(p,'salt',[1,2],{'axes':[2,3]})['shape'],[5,6])
        self.assertEqual(plot(p,'salt',[0,1],{'axes':[1,3]})['axes'],['depth','lon'])
        self.assertEqual(plot(p,'salt',[0,2,3],{'mode':'line','axes':[1]})['shape'],[4])
    def test_coordinate_matched_profile(self):
        r=plot(self.path,'temperature',[0,0],{'mode':'profile','axes':[1],
               'fixedValues':{'time':{'value':1},'lon':{'value':3}}})
        self.assertEqual(r['shape'],[12])
        self.assertEqual(r['indices'],[1,3])
        for value, tolerance in [(3.5,0),(3.5,0.6)]:
            with self.assertRaises(ValueError):
                plot(self.path,'temperature',[0,0],{'mode':'profile','axes':[1],
                     'fixedValues':{'lon':{'value':value,'tolerance':tolerance}}})
    def test_multiple_variable_extraction(self):
        r=extract(self.path,['lat','lon','temperature'],[
             {'variable':'lat','op':'eq','value':'2'},
             {'variable':'lon','op':'range','value':'3','max':'4'}])
        self.assertEqual(r['matched'],4)
        self.assertEqual(r['columns'][-3:],['lat','lon','temperature'])
        self.assertEqual([row[-3:-1] for row in r['rows']],[[2.0,3.0],[2.0,3.0],[2.0,4.0],[2.0,4.0]])
        self.assertIn('temperature',r['csv'])
    def test_observation_id_and_latitude(self):
        p=str(Path(self.temp.name)/'obs.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('obs',4)
            ds.createVariable('ID','i8',('obs',))[:]=[10,20,20,30]
            ds.createVariable('latitude','f8',('obs',))[:]=[30,35.0001,36,40]
            ds.createVariable('salt','f4',('obs',))[:]=[31,32,33,34]
        r=extract(p,['ID','latitude','salt'],[
            {'variable':'ID','value':'20'},
            {'variable':'latitude','value':'35','tolerance':'0.001'}])
        self.assertEqual(r['matched'],1)
        self.assertEqual(r['rows'][0][-1],32)
        self.assertEqual(extract(p,['salt'],[{'variable':'ID','value':'99'}])['rows'],[])
    def test_extraction_limit_and_invalid(self):
        p=str(Path(self.temp.name)/'many.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('obs',1200)
            ds.createVariable('ID','i4',('obs',))[:]=np.arange(1200)
        r=extract(p,['ID'],[])
        self.assertTrue(r['truncated'])
        self.assertEqual(r['matched'],1200)
        self.assertEqual(len(r['rows']),1000)
        for filters in [[{'variable':'ID','value':'nan'}],[{'variable':'ID','value':2,'tolerance':-1}],[{'variable':'ID','op':'range','value':3,'max':1}]]:
            with self.assertRaises(ValueError):
                extract(p,['ID'],filters)
    def test_filter_large_grid_before_loading(self):
        p=str(Path(self.temp.name)/'grid.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('lat',800)
            ds.createDimension('lon',800)
            ds.createVariable('lat','i4',('lat',))[:]=np.arange(800)
            ds.createVariable('value','f4',('lat','lon'))[:] = 5
        r=extract(p,['lat','value'],[{'variable':'lat','value':'10'}])
        self.assertEqual(r['matched'],800)
        self.assertEqual(r['rows'][0][0],10)
        with self.assertRaises(ValueError):
            extract(p,['value'],[])
    def test_preserve_large_integer_id(self):
        p=str(Path(self.temp.name)/'ids.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('obs',2)
            ds.createVariable('ID','i8',('obs',))[:]=[9007199254740993,9007199254740994]
        r=extract(p,['ID'],[{'variable':'ID','value':'9007199254740993'}])
        self.assertEqual(r['matched'],1)
        self.assertEqual(r['rows'][0][-1],'9007199254740993')
    def test_dimension_mean_statistics(self):
        r=plot(self.path,'temperature',[],{'mode':'line','axes':[0],'meanAxes':[1,2],'showCI':True,'errorBars':'sem'})
        raw=np.ma.array(np.arange(360).reshape(2,12,15),mask=False)
        raw.mask[0,0,0]=True
        np.testing.assert_allclose(r['values'],raw.mean(axis=(1,2)))
        self.assertEqual(r['statistics']['count'],[179,180])
        from scipy.stats import t
        expected=raw[0].std(ddof=1)/np.sqrt(179)*t.ppf(.975,178)
        self.assertAlmostEqual(r['statistics']['ci95'][0],expected)
    def test_coordinate_bin_mean(self):
        r=plot(self.path,'lat',[],{'mode':'line','group':'width','binWidth':2,'showCI':True,'errorBars':'std'})
        np.testing.assert_allclose(r['values'],[.5,2.5,4.5,6.5,8.5,10.5])
        self.assertEqual(r['statistics']['count'],[2]*6)
        self.assertAlmostEqual(r['statistics']['std'][0],np.sqrt(.5))
        r=plot(self.path,'lat',[],{'mode':'line','group':'width','binWidth':100})
        self.assertEqual(r['shape'],[1])
        self.assertEqual(r['values'],[5.5])
    def test_calendar_month_mean(self):
        p=str(Path(self.temp.name)/'time.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('time',4)
            c=ds.createVariable('time','f8',('time',))
            c.units='days since 2001-01-01';c.calendar='360_day';c[:]=[0,15,30,45]
            ds.createVariable('v','f4',('time',))[:]=[2,4,6,8]
        r=plot(p,'v',[],{'mode':'line','group':'month','showCI':True,'errorBars':'ci95'})
        self.assertEqual(r['values'],[3,7])
        self.assertEqual(r['tickLabels'],['2001-01','2001-02'])
        self.assertEqual(r['statistics']['count'],[2,2])
        with self.assertRaises(ValueError):
            plot(self.path,'lat',[],{'mode':'line','group':'month'})
    def test_singleton_uncertainty(self):
        r=plot(self.path,'lat',[],{'mode':'line','showCI':True,'errorBars':'ci95'})
        self.assertEqual(r['statistics']['count'],[1]*12)
        self.assertTrue(all(v is None for v in r['statistics']['ci95']))
    def test_polar(self):
        r=plot(self.path,'lat',[],{'mode':'line','polar':True,'angleUnit':'degrees','group':'width','binWidth':2,'showCI':True,'errorBars':'sem'})
        self.assertTrue(r['polar'])
        r=plot(self.path,'temperature',[1],{'polar':True})
        self.assertTrue(r['polar'])
    def test_horizontal_coordinate_layouts(self):
        for layout in ['regular','curvilinear','points']:
            with self.subTest(layout=layout):
                p=str(Path(self.temp.name)/(layout+'.nc'))
                with Dataset(p,'w') as ds:
                    if layout=='points':
                        ds.createDimension('station',5)
                        dims=('station',);shape=(5,)
                        lat=ds.createVariable('latitude','f4',dims);lon=ds.createVariable('longitude','f4',dims)
                        lat[:]=[30,30,31,31,30.5];lon[:]=[140,141,140,141,140.5]
                    else:
                        ds.createDimension('j',3);ds.createDimension('i',4)
                        dims=('j','i');shape=(3,4)
                        if layout=='regular':
                            ds.createVariable('latitude','f4',('j',))[:]=[30,31,32]
                            ds.createVariable('longitude','f4',('i',))[:]=[140,141,142,143]
                        else:
                            yy,xx=np.meshgrid(np.arange(3),np.arange(4),indexing='ij')
                            ds.createVariable('latitude','f4',dims)[:]=30+yy+xx*.1
                            ds.createVariable('longitude','f4',dims)[:]=140+xx+yy*.1
                    ds.createVariable('v','f4',dims)[:]=np.arange(np.prod(shape)).reshape(shape)
                r=plot(p,'v',[],{'mode':'horizontal','axes':list(range(len(shape))),'geoCoordinates':{'latitude':'latitude','longitude':'longitude'}})
                self.assertEqual(r['geometry'],'scattered' if layout=='points' else 'curvilinear/grid')
                self.assertTrue(r['image'])
    def test_invalid_mean_options(self):
        for opts in [{'meanAxes':[0],'axes':[0],'mode':'line'},{'group':'width','binWidth':0,'mode':'line','axes':[0]}, {'group':'bad','mode':'line','axes':[0]}]:
            with self.subTest(opts=opts),self.assertRaises(ValueError):
                plot(self.path,'temperature',[0,0],opts)
    def test_time_dependent_scattered_horizontal(self):
        p=str(Path(self.temp.name)/'stations.nc')
        with Dataset(p,'w') as ds:
            ds.createDimension('time',2);ds.createDimension('obs',4)
            ds.createVariable('lat','f4',('obs',))[:]=[30,30,31,31]
            ds.createVariable('lon','f4',('obs',))[:]=[140,141,140,141]
            ds.createVariable('v','f4',('time','obs'))[:]=[[1,2,3,4],[3,4,5,6]]
        r=plot(p,'v',[],{'mode':'horizontal','axes':[1],'meanAxes':[0],'geoCoordinates':{'latitude':'lat','longitude':'lon'}})
        self.assertEqual(r['geometry'],'scattered')
        self.assertEqual(r['meanAxes'],['time'])
        with Dataset(p,'a') as ds:ds.variables['lat'][:]=[30]*4
        r=plot(p,'v',[0],{'mode':'horizontal','axes':[1],'geoCoordinates':{'latitude':'lat','longitude':'lon'}})
        self.assertEqual(r['geometry'],'points (no contour)')
    def test_structured_metadata(self):
        with Dataset(self.path,'a') as ds:
            ds.title='Ocean test'
            ds.variables['temperature'].long_name='Water temperature'
            ds.createVariable('crs','i4').grid_mapping_name='latitude_longitude'
        r=inspect(self.path)['metadata']
        self.assertEqual(r['format'],'NETCDF4')
        self.assertEqual(r['dimensions'][0]['size'],2)
        temp=next(v for v in r['variables'] if v['name']=='temperature')
        self.assertEqual(temp['description'],'Water temperature')
        self.assertEqual(temp['units'],'K')
        self.assertTrue(temp['plottable'])
        self.assertFalse(next(v for v in r['variables'] if v['name']=='crs')['plottable'])
        self.assertEqual(r['attributes'][0]['value'],'Ocean test')
    def test_pcolormesh(self):
        self.assertTrue(plot(self.path,'temperature',[0],{'render':'pcolormesh'})['image'])
        self.assertTrue(plot(self.path,'temperature',[0],{'render':'pcolormesh','geoCoordinates':{'latitude':'lat','longitude':'lon'}})['image'])
    def test_histogram(self):
        r=plot(self.path,'temperature',[],{'mode':'histogram','histBins':12})
        self.assertEqual(r['histogram']['valid'],359)
        self.assertEqual(sum(r['histogram']['counts']),359)
        self.assertEqual(len(r['histogram']['edges']),13)
        r=plot(self.path,'lat',[],{'mode':'histogram','histBins':3,'histMin':2,'histMax':7,'histDensity':True})
        self.assertEqual(r['histogram']['included'],6)
        self.assertAlmostEqual(float(np.dot(r['histogram']['counts'],np.diff(r['histogram']['edges']))),1)
        with self.assertRaises(ValueError):plot(self.path,'lat',[],{'mode':'histogram','histBins':0})
        with self.assertRaises(ValueError):plot(self.path,'lat',[],{'mode':'histogram','histMin':99,'histMax':100})
    def test_alpha_all_plot_types(self):
        from unittest.mock import patch
        import backend
        original=backend.write_plot
        seen=[]
        def capture(fig,ax,out,options):
            original(fig,ax,out,options)
            seen.append([a.get_alpha() for a in [*ax.lines,*ax.collections,*ax.patches]])
        cases=[('temperature',[0],{}),('temperature',[0],{'render':'pcolormesh'}),
               ('temperature',[0],{'geoCoordinates':{'latitude':'lat','longitude':'lon'}}),
               ('lat',[],{'mode':'line'}),('lat',[],{'mode':'profile'}),('lat',[],{'mode':'histogram'})]
        with patch('backend.write_plot',side_effect=capture):
            for name,indices,options in cases:
                result=plot(self.path,name,indices,{**options,'alpha':.35})
                self.assertTrue(result['image'])
                self.assertTrue(seen[-1])
                self.assertTrue(all(abs(a-.35)<1e-10 for a in seen[-1]))
            plot(self.path,'lat',[],{'mode':'line','group':'width','binWidth':2,'showCI':True,'errorBars':'sem','alpha':.5})
            self.assertTrue(any(abs(a-.1)<1e-10 for a in seen[-1]))
        for invalid in [-.1,1.1,float('nan'),float('inf'),True,'0.5',None]:
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                plot(self.path,'lat',[],{'mode':'line','alpha':invalid})
        for valid in [0,1]:
            self.assertTrue(plot(self.path,'lat',[],{'mode':'histogram','alpha':valid})['image'])
    def test_boxplot(self):
        r=plot(self.path,'temperature',[],{'mode':'boxplot','alpha':.5})
        self.assertEqual(r['boxplot']['count'],[359])
        np.testing.assert_allclose(r['boxplot']['quartiles'][0],np.percentile(np.arange(1,360),[25,50,75]))
        r=plot(self.path,'temperature',[],{'mode':'boxplot','boxDimension':'time','boxOrientation':'horizontal','boxShowFliers':False})
        self.assertEqual(r['boxplot']['count'],[179,180])
        with self.assertRaises(ValueError):plot(self.path,'temperature',[],{'mode':'boxplot','boxWhis':0})
    def test_vector_grouped_statistics(self):
        from backend import aggregate
        rng=np.random.default_rng(7)
        for offset in [0,1e12]:
            data=np.ma.array(offset+rng.normal(size=(3,40,5)),mask=rng.random((3,40,5))<.2)
            data[:,0:10,:]=np.ma.masked
            x=np.arange(40)[::-1].astype(float)
            actual=aggregate(data,[np.arange(3),x],None,{'group':'width','binWidth':10},2)
            for group in range(4):
                selected=data[:,(x>=group*10)&(x<(group+1)*10),:]
                np.testing.assert_array_equal(actual[1]['count'][:,group],selected.count(axis=(1,2)))
                np.testing.assert_allclose(actual[0][:,group].filled(np.nan),selected.mean(axis=(1,2)).filled(np.nan),rtol=1e-14,atol=1e-3 if offset else 1e-12,equal_nan=True)
                np.testing.assert_allclose(actual[1]['std'][:,group].filled(np.nan),selected.std(axis=(1,2),ddof=1).filled(np.nan),rtol=1e-6 if offset else 1e-12,atol=1e-6 if offset else 1e-12,equal_nan=True)
    def test_two_y_axes(self):
        from unittest.mock import patch
        import backend
        with Dataset(self.path,'a') as ds:
            ds.createVariable('pressure','f4',('time',))[:]=[1000,1010]
            ds.variables['pressure'].units='hPa'
        original=backend.write_plot
        def capture(fig,ax,out,opts):
            original(fig,ax,out,opts)
            self.assertEqual(len(fig.axes),2)
            self.assertIn('hPa',fig.axes[1].get_ylabel())
            self.assertAlmostEqual(fig.axes[1].lines[0].get_alpha(),.4)
        with patch('backend.write_plot',side_effect=capture):
            r=plot(self.path,'temperature',[],{'mode':'line','axes':[0],'meanAxes':[1,2],'secondaryVariable':'pressure','secondaryColor':'#ff0000','alpha':.4,'showCI':True,'errorBars':'sem'})
        self.assertEqual(r['secondary']['values'],[1000,1010])
        self.assertEqual(r['secondary']['count'],[1,1])
        with self.assertRaises(ValueError):plot(self.path,'lat',[],{'mode':'line','secondaryVariable':'pressure'})
        with self.assertRaises(ValueError):plot(self.path,'lat',[],{'mode':'line','secondaryVariable':'lat','polar':True})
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
