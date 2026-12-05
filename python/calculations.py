"""Small Python-style array expression language. No Python eval, imports or arbitrary calls."""
import ast
import operator
import re
import numpy as np

OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Mod:operator.mod}
COMPARE={ast.Eq:operator.eq,ast.NotEq:operator.ne,ast.Lt:operator.lt,ast.LtE:operator.le,ast.Gt:operator.gt,ast.GtE:operator.ge}
FUNCTIONS={'sqrt':np.sqrt,'abs':np.abs,'log':np.log,'log10':np.log10,'exp':np.exp,'sin':np.sin,'cos':np.cos,'minimum':np.minimum,'maximum':np.maximum,'where':np.where,'mean':np.nanmean,'sum':np.nansum,'clip':np.clip,'round':np.round}


def calculate_rows(rows,commands):
    if not isinstance(commands,list) or len(commands)>20:raise ValueError('計算式は20個以内にしてください。')
    if not commands:return rows,[]
    result=[list(row) for row in rows];headers=result[0];size=len(result)-1
    environment={}
    def column(name):
        if name in environment:return environment[name]
        if name not in headers:raise ValueError('列がありません: '+str(name))
        index=headers.index(name)
        try:value=np.array([np.nan if str(row[index]).strip().lower() in ('','na','n/a','null','nan') else float(row[index]) for row in result[1:]])
        except ValueError:raise ValueError('計算には数値の列を指定してください: '+name)
        environment[name]=value
        return value
    def expression(node):
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):
            if not np.isfinite(node.value) or abs(node.value)>1e100:raise ValueError('定数が大きすぎます。')
            return node.value
        if isinstance(node,ast.Name):
            return {'pi':np.pi,'e':np.e}.get(node.id) if node.id in ('pi','e') else column(node.id)
        if isinstance(node,ast.BinOp):
            if isinstance(node.op,ast.Pow):
                exponent=expression(node.right)
                if not np.isscalar(exponent) or not -10<=exponent<=10:raise ValueError('指数は-10〜10の定数にしてください。')
                return np.power(expression(node.left),exponent)
            if type(node.op) not in OPS:raise ValueError('この演算子は使えません。')
            return OPS[type(node.op)](expression(node.left),expression(node.right))
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
            return expression(node.operand)*(1 if isinstance(node.op,ast.UAdd) else -1)
        if isinstance(node,ast.Compare) and len(node.ops)==1 and type(node.ops[0]) in COMPARE:
            return COMPARE[type(node.ops[0])](expression(node.left),expression(node.comparators[0]))
        if isinstance(node,ast.Call) and not node.keywords:
            name=node.func.id if isinstance(node.func,ast.Name) else node.func.attr if isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name) and node.func.value.id=='np' else None
            if name=='col' and len(node.args)==1 and isinstance(node.args[0],ast.Constant) and isinstance(node.args[0].value,str):return column(node.args[0].value)
            if name in FUNCTIONS:return FUNCTIONS[name](*[expression(arg) for arg in node.args])
        raise ValueError('この式は使えません。四則演算・比較・対応する数値関数を使用してください。')
    assigned=[]
    for command in commands:
        if not isinstance(command,str) or len(command)>1000:raise ValueError('式は1000文字以内にしてください。')
        tree=ast.parse(command,mode='exec')
        if sum(1 for _ in ast.walk(tree))>100:raise ValueError('式が複雑すぎます。')
        if len(tree.body)!=1 or not isinstance(tree.body[0],ast.Assign) or len(tree.body[0].targets)!=1 or not isinstance(tree.body[0].targets[0],ast.Name):raise ValueError('new_column = expression の形式にしてください。')
        name=tree.body[0].targets[0].id
        if not re.fullmatch(r'[^\W\d]\w*',name) or name in FUNCTIONS or name in ('np','pi','e','col'):raise ValueError('出力列名が不正または予約済みです。')
        with np.errstate(all='ignore'):values=np.asarray(expression(tree.body[0].value))
        if values.ndim==0:values=np.full(size,values.item())
        if values.shape!=(size,):raise ValueError('計算結果の行数が一致しません。')
        environment[name]=values
        if name not in headers:
            if len(headers)>=256:raise ValueError('列数は256以内にしてください。')
            headers.append(name)
            for row in result[1:]:row.append('')
        index=headers.index(name)
        for row,value in zip(result[1:],values):row[index]='' if not np.isfinite(value) else str(float(value))
        assigned.append(name)
    return result,assigned
