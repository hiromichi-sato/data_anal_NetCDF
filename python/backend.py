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
    if mode not in ('horizontal', 'line', 'profile'):
        raise ValueError('描画形式が不正です。')
    cmap = options.get('cmap', 'viridis')
    if cmap not in COLORMAPS:
        raise ValueError('配色が不正です。')
    with Dataset(path) as ds:
        var = ds.variables[name]
        count = 1 if mode in ('line', 'profile') else 2
        axes = options.get('axes', list(range(var.ndim-count, var.ndim)))
        if (len(axes) != count or any(type(a) is not int or a < 0 or a >= var.ndim for a in axes)
                or len(set(axes)) != count):
            raise ValueError('異なる有効な描画軸を選択してください。')
        fixed = [i for i in range(var.ndim) if i not in axes]
        indices = fixed_indices(ds, var, axes, indices, options.get('fixedValues', {}))
        if len(indices) != len(fixed) or any(type(i) is not int or i < 0 or i >= var.shape[a] for a, i in zip(fixed, indices)):
            raise ValueError('固定次元のインデックスが範囲外です。')
        limit = 4096 if mode in ('line', 'profile') else MAX_GRID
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
            if mode in ('line', 'profile'):
                color = options.get('lineColor', '#1f77b4')
                width = float(options.get('lineWidth', 1.5))
                if not matplotlib.colors.is_color_like(color) or not np.isfinite(width) or not 0 < width <= 10:
                    raise ValueError('線の色または太さが不正です。')
                if mode == 'profile':
                    ax.plot(data, coords[0], color=color, linewidth=width)
                    ax.set(ylabel=labels[0], xlabel=name+' ('+getattr(var, 'units', '')+')')
                    coord = ds.variables.get(var.dimensions[axes[0]])
                    if coord is not None and getattr(coord, 'positive', '').lower() == 'down':
                        ax.invert_yaxis()
                else:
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
                    'axes': [var.dimensions[a] for a in axes], 'indices': indices}
        finally:
            plt.close(fig)


def extract(path, names, filters):
    """Align numeric variables by dimension name, then apply AND conditions."""
    import csv
    if not isinstance(names, list) or not 1 <= len(names) <= 20 or len(set(names)) != len(names):
        raise ValueError('抽出する変数を1〜20個選択してください。')
    if not isinstance(filters, list) or len(filters) > 10:
        raise ValueError('条件は10個以内にしてください。')
    with Dataset(path) as ds:
        used = names + [f['variable'] for f in filters]
        dims = []
        for name in used:
            var = ds.variables[name]
            if not np.issubdtype(var.dtype, np.number):
                raise ValueError('数値変数のみ抽出できます。')
            for dim in var.dimensions:
                if dim not in dims:
                    dims.append(dim)
        def predicate(data, mask, condition):
            operation = condition.get('op', 'eq')
            low = float(condition['value'])
            tolerance = float(condition.get('tolerance', 0))
            if not np.isfinite([low, tolerance]).all() or tolerance < 0:
                raise ValueError('条件値と許容誤差には有限数、許容誤差には0以上を指定してください。')
            if operation == 'eq':
                if np.issubdtype(data.dtype, np.integer) and tolerance == 0:
                    from decimal import Decimal
                    number = Decimal(str(condition['value']))
                    keep = data == int(number) if number == number.to_integral_value() else np.zeros(data.shape, bool)
                else:
                    keep = np.abs(data.astype(float)-low) <= tolerance
            elif operation == 'range':
                high = float(condition['max'])
                if not np.isfinite(high) or high < low:
                    raise ValueError('範囲の上限は下限以上の有限数にしてください。')
                keep = (data >= low) & (data <= high)
            else:
                raise ValueError('抽出条件が不正です。')
            return keep & ~mask & np.isfinite(data)
        # Filter 1D coordinates first so a small location selection need not load a whole grid.
        selections = {d: slice(None) for d in dims}
        for condition in filters:
            var = ds.variables[condition['variable']]
            if var.ndim != 1:
                continue
            if var.size > 1000000:
                raise ValueError('条件の1次元変数は100万点以内にしてください。')
            dim = var.dimensions[0]
            data = np.ma.asarray(var[:])
            hits = np.flatnonzero(predicate(np.ma.getdata(data), np.ma.getmaskarray(data), condition))
            previous = selections[dim]
            selections[dim] = hits if isinstance(previous, slice) else np.intersect1d(previous, hits)
        shape = tuple(len(ds.dimensions[d]) if isinstance(selections[d], slice) else len(selections[d]) for d in dims)
        size = int(np.prod(shape, dtype=object))
        if size > 500000:
            raise ValueError('1次元条件で絞った後の対象が50万点を超えます。ID・緯度・経度などの条件を追加してください。')
        def aligned(name):
            var = ds.variables[name]
            if size == 0:
                return np.empty(shape), np.ones(shape, dtype=bool)
            data = np.ma.asarray(var[tuple(selections[d] for d in var.dimensions)] if var.ndim else var[...])
            order = sorted(range(var.ndim), key=lambda i: dims.index(var.dimensions[i]))
            data = data.transpose(order)
            layout = [shape[i] if d in var.dimensions else 1 for i,d in enumerate(dims)]
            data = data.reshape(layout)
            return (np.broadcast_to(np.ma.getdata(data), shape),
                    np.broadcast_to(np.ma.getmaskarray(data), shape))
        match = np.ones(shape, dtype=bool)
        for condition in filters:
            data, mask = aligned(condition['variable'])
            match &= predicate(data, mask, condition)
        matched = np.flatnonzero(match)
        chosen = matched[:1000]
        positions = np.unravel_index(chosen, shape) if dims else ()
        columns = [d+' [index]' for d in dims] + names
        rows = [[int(positions[j][i] if isinstance(selections[dims[j]], slice) else selections[dims[j]][positions[j][i]]) for j in range(len(dims))] for i in range(len(chosen))]
        for name in names:
            data, mask = aligned(name)
            values, missing = data.ravel()[chosen], mask.ravel()[chosen]
            for i, (v, m) in enumerate(zip(values, missing)):
                value = None if m or not np.isfinite(v) else scalar(v)
                if isinstance(value, int) and abs(value) > 9007199254740991:
                    value = str(value)
                rows[i].append(value)
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        writer.writerow([("'"+c) if c.startswith(('=', '+', '-', '@', '\t', '\r')) else c for c in columns])
        writer.writerows(rows)
        return {'columns': columns, 'rows': rows, 'matched': int(len(matched)),
                'truncated': len(matched) > 1000, 'csv': out.getvalue()}


def fixed_indices(ds, var, axes, indices, fixed_values):
    fixed = [i for i in range(var.ndim) if i not in axes]
    if len(indices) != len(fixed):
        raise ValueError('固定次元の数が一致しません。')
    result = list(indices)
    for j, a in enumerate(fixed):
        dim = var.dimensions[a]
        if dim not in fixed_values:
            continue
        spec = fixed_values[dim]
        coord = ds.variables.get(dim)
        if coord is None or coord.dimensions != (dim,) or not np.issubdtype(coord.dtype, np.number):
            raise ValueError(dim+' の1次元座標変数がありません。')
        if coord.size > 1000000:
            raise ValueError('座標検索は100万点以内にしてください。')
        value, tolerance = float(spec['value']), float(spec.get('tolerance', 0))
        if not np.isfinite([value, tolerance]).all() or tolerance < 0:
            raise ValueError('座標と許容誤差は有限数、許容誤差は0以上にしてください。')
        data = np.ma.asarray(coord[:], dtype=float)
        hits = np.flatnonzero(np.ma.filled(np.abs(data-value) <= tolerance, False))
        if len(hits) != 1:
            raise ValueError(f'{dim}: 一致する座標が{len(hits)}点あります。値または許容誤差を調整してください。')
        result[j] = int(hits[0])
    return result


def main():
    request = json.load(sys.stdin)
    try:
        if request['action'] == 'inspect':
            result = inspect(request['path'])
        elif request['action'] == 'extract':
            result = extract(request['path'], request['variables'], request.get('filters', []))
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
