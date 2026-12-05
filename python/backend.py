"""Read only, bounded NetCDF inspection and plotting backend. JSON over stdio."""
import base64
import io
import json
import sys
import numpy as np
from netCDF4 import Dataset

MAX_COORD = 100
MAX_GRID = 256


def scalar(value):
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    return value


def inspect(path):
    with Dataset(path) as ds:
        lines = ['netcdf ' + path.rsplit('/', 1)[-1] + ' {', 'dimensions:']
        for name, dim in ds.dimensions.items():
            lines.append(f'    {name} = {len(dim)}' + (' // UNLIMITED' if dim.isunlimited() else '') + ' ;')
        lines.append('variables:')
        variables = []
        for name, var in ds.variables.items():
            lines.append(f'    {var.dtype} {name}({", ".join(var.dimensions)}) ;')
            for attr in var.ncattrs():
                value = str(scalar(var.getncattr(attr)))
                lines.append(f'        {name}:{attr} = {value[:2000]} ;')
            if var.ndim >= 2 and np.issubdtype(var.dtype, np.number) and all(var.shape):
                variables.append({'name': name, 'dimensions': list(var.dimensions), 'shape': list(var.shape)})
        lines.append('// global attributes:')
        for attr in ds.ncattrs():
            lines.append(f'    :{attr} = {str(scalar(ds.getncattr(attr)))[:2000]} ;')
        lines.append('data:')
        for name, var in ds.variables.items():
            if var.dimensions == (name,):
                values = np.ma.asarray(var[:MAX_COORD]).tolist()
                lines.append(f'    {name} = {values}' + (' ... [first 100]' if var.size > MAX_COORD else '') + ' ;')
        lines.append('}')
        return {'dump': '\n'.join(lines), 'variables': variables, 'groups': list(ds.groups)}


def plot(path, name, indices):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    with Dataset(path) as ds:
        var = ds.variables[name]
        if var.ndim < 2 or len(indices) != var.ndim - 2:
            raise ValueError('先頭次元のインデックス数が一致しません。')
        indices = [int(i) for i in indices]
        if any(i < 0 or i >= size for i, size in zip(indices, var.shape[:-2])):
            raise ValueError('インデックスが範囲外です。')
        strides = [max(1, (n + MAX_GRID - 1) // MAX_GRID) for n in var.shape[-2:]]
        selection = tuple(indices) + tuple(slice(None, None, s) for s in strides)
        data = np.ma.masked_invalid(np.ma.asarray(var[selection], dtype=float))
        if min(data.shape) < 2 or data.count() == 0:
            raise ValueError('描画には有効値を含む 2×2 以上のデータが必要です。')
        fig, ax = plt.subplots(figsize=(8, 5), constrained_layout=True)
        coords = []
        labels = []
        for dim, size, stride in zip(var.dimensions[-2:], var.shape[-2:], strides):
            coord = ds.variables.get(dim)
            if coord is not None and coord.dimensions == (dim,) and np.issubdtype(coord.dtype, np.number):
                values = np.ma.asarray(coord[::stride])
                if np.ma.is_masked(values) or not np.all(np.isfinite(values)):
                    raise ValueError('座標に欠損値があります。')
                coords.append(values)
                labels.append(dim + (f' ({coord.units})' if hasattr(coord, 'units') else ''))
            else:
                coords.append(np.arange(0, size, stride))
                labels.append(dim + ' (index)')
        contour = ax.contourf(coords[1], coords[0], data, levels=16, cmap='viridis')
        fig.colorbar(contour, ax=ax, label=getattr(var, 'units', ''))
        ax.set(xlabel=labels[1], ylabel=labels[0], title=name + (f' {indices}' if indices else ''))
        out = io.BytesIO()
        fig.savefig(out, format='png', dpi=120)
        plt.close(fig)
        return {'image': base64.b64encode(out.getvalue()).decode(), 'shape': list(data.shape), 'strides': strides}


def main():
    request = json.load(sys.stdin)
    try:
        if request['action'] == 'inspect':
            result = inspect(request['path'])
        elif request['action'] == 'plot':
            result = plot(request['path'], request['variable'], request.get('indices', []))
        else:
            raise ValueError('Unknown action')
        print(json.dumps(result, ensure_ascii=True, default=scalar))
    except Exception as exc:
        print(json.dumps({'error': str(exc)}))
        sys.exit(1)


if __name__ == '__main__':
    main()
