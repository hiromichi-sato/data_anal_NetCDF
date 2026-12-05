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
            if var.ndim >= 1 and np.issubdtype(var.dtype, np.number) and all(var.shape):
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
        coordinates = {}
        for name, coord in ds.variables.items():
            if coord.dimensions == (name,) and np.issubdtype(coord.dtype, np.number):
                coordinates[name] = {'values': np.ma.asarray(coord[:MAX_COORD]).tolist(),
                                     'units': str(getattr(coord, 'units', '')),
                                     'positive': str(getattr(coord, 'positive', ''))}
        return {'dump': '\n'.join(lines), 'variables': variables, 'groups': list(ds.groups), 'coordinates': coordinates}


COLORMAPS = ['viridis', 'plasma', 'inferno', 'cividis', 'turbo', 'coolwarm', 'RdBu_r', 'gray']


def plot(path, name, indices, options=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    options = options or {}
    mode = options.get('mode', 'horizontal')
    if mode not in ('horizontal', 'line'):
        raise ValueError('描画形式が不正です。')
    cmap = options.get('cmap', 'viridis')
    if cmap not in COLORMAPS:
        raise ValueError('配色が不正です。')
    with Dataset(path) as ds:
        var = ds.variables[name]
        count = 1 if mode == 'line' else 2
        axes = options.get('axes', list(range(var.ndim-count, var.ndim)))
        if (len(axes) != count or any(type(a) is not int or a < 0 or a >= var.ndim for a in axes)
                or len(set(axes)) != count):
            raise ValueError('異なる有効な描画軸を選択してください。')
        fixed = [i for i in range(var.ndim) if i not in axes]
        if len(indices) != len(fixed) or any(type(i) is not int or i < 0 or i >= var.shape[a] for a, i in zip(fixed, indices)):
            raise ValueError('固定次元のインデックスが範囲外です。')
        limit = 4096 if mode == 'line' else MAX_GRID
        strides = [max(1, (var.shape[a]+limit-1)//limit) for a in axes]
        selection = [None]*var.ndim
        for a, i in zip(fixed, indices):
            selection[a] = i
        for a, stride in zip(axes, strides):
            selection[a] = slice(None, None, stride)
        data = np.ma.masked_invalid(np.ma.asarray(var[tuple(selection)], dtype=float))
        remaining = sorted(axes)
        data = data.transpose([remaining.index(a) for a in axes])
        if min(data.shape) < 2 or data.count() == 0:
            raise ValueError('各描画軸に2点以上と有効値が必要です。')
        coords, labels = [], []
        for a, stride in zip(axes, strides):
            dim = var.dimensions[a]
            coord = ds.variables.get(dim)
            if coord is not None and coord.dimensions == (dim,) and np.issubdtype(coord.dtype, np.number):
                values = np.ma.asarray(coord[::stride])
                if np.ma.is_masked(values) or not np.all(np.isfinite(values)):
                    raise ValueError('座標に欠損値があります。')
                coords.append(values)
                labels.append(dim + (f' ({coord.units})' if hasattr(coord, 'units') else ''))
            else:
                coords.append(np.arange(0, var.shape[a], stride))
                labels.append(dim+' (index)')
        levels = None
        if mode == 'horizontal':
            low = float(options.get('vmin') if options.get('vmin') is not None else data.min())
            high = float(options.get('vmax') if options.get('vmax') is not None else data.max())
            if low == high and options.get('vmin') is None and options.get('vmax') is None:
                low, high = low-0.5, high+0.5
            if not np.isfinite([low, high]).all() or low >= high:
                raise ValueError('最小値は最大値より小さい有限数を指定してください。')
            interval = options.get('interval')
            if interval is None:
                levels = np.linspace(low, high, 17)
            else:
                interval = float(interval)
                if not np.isfinite(interval) or interval <= 0 or (high-low)/interval > 255:
                    raise ValueError('コンター間隔は正数、区間数は255以下にしてください。')
                levels = np.arange(low, high, interval)
                levels = np.append(levels, high)
        fig, ax = plt.subplots(figsize=(8, 5), constrained_layout=True)
        try:
            if mode == 'line':
                color = options.get('lineColor', '#1f77b4')
                width = float(options.get('lineWidth', 1.5))
                if not matplotlib.colors.is_color_like(color) or not np.isfinite(width) or not 0 < width <= 10:
                    raise ValueError('線の色または太さが不正です。')
                ax.plot(coords[0], data, color=color, linewidth=width)
                ax.set(xlabel=labels[0], ylabel=name+' ('+getattr(var, 'units', '')+')')
                ax.grid(alpha=0.3)
            else:
                contour = ax.contourf(coords[1], coords[0], data, levels=levels, cmap=cmap, extend='both')
                if options.get('contourLines', False):
                    ax.contour(coords[1], coords[0], data, levels=levels, colors='black', linewidths=0.4)
                fig.colorbar(contour, ax=ax, label=getattr(var, 'units', ''))
                ax.set(xlabel=labels[1], ylabel=labels[0])
                ycoord = ds.variables.get(var.dimensions[axes[0]])
                if ycoord is not None and getattr(ycoord, 'positive', '').lower() == 'down':
                    ax.invert_yaxis()
            ax.set_title(name + (f' {indices}' if indices else ''))
            out = io.BytesIO()
            fig.savefig(out, format='png', dpi=120)
            return {'image': base64.b64encode(out.getvalue()).decode(), 'shape': list(data.shape),
                    'strides': strides, 'mode': mode, 'levels': levels.tolist() if levels is not None else None,
                    'axes': [var.dimensions[a] for a in axes]}
        finally:
            plt.close(fig)


def main():
    request = json.load(sys.stdin)
    try:
        if request['action'] == 'inspect':
            result = inspect(request['path'])
        elif request['action'] == 'plot':
            result = plot(request['path'], request['variable'], request.get('indices', []), request.get('options'))
        else:
            raise ValueError('Unknown action')
        print(json.dumps(result, ensure_ascii=True, default=scalar))
    except Exception as exc:
        print(json.dumps({'error': str(exc)}))
        sys.exit(1)


if __name__ == '__main__':
    main()
