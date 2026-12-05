# Scientific Data Explorer

NetCDF・CSV・Excel を VS Code 内で確認・可視化する拡張機能です。以前の名称は NetCDF Viewer。表示名を変更していますが、拡張機能 ID と `netcdf.pythonPath` は互換性のため維持しているので、既存環境を更新できます。

[インストール用 VSIX（0.6.1）](./scientific-data-explorer-0.6.1.vsix)

![概要画面](docs/ui-overview.png)

## インストール

VSIX を GitHub の **Download raw file** から保存し、VS Code の `Ctrl+Shift+P` → **Extensions: Install from VSIX...** で選択します。更新後は VS Code を再読み込みし、ファイルを開き直してください。

Python 3.10以上が必要です。WSL の場合は WSL のターミナルで実行してください。

```sh
python3 -m venv ~/netcdf-venv
~/netcdf-venv/bin/python -m pip install netCDF4 numpy matplotlib scipy openpyxl
```

設定 **Netcdf: Python Path**（`netcdf.pythonPath`）に、この Python の絶対パスを設定します。WSL / Remote ではリモート側の設定を使います。クラウド専用の `/workspace/...` は自分の PC のパスに置き換えてください。

## 基本の流れ

1. `.nc` / `.nc4` / `.cdf` / `.csv` / `.xlsx` を開くと、自動で専用エディターが起動します。既定を別のエディターにしている場合は「エディターを再度開く」→ **Scientific Data Explorer**。コマンド **Scientific Data Explorer: ファイルを表示** からも選択できます。
2. 左の変数・列エクスプローラーで、名前・単位・説明を検索。概要では型・次元・属性、座標や列の先頭100件を表で確認できます。
3. 「グラフ」では自動設定を使うか、時系列・鉛直プロファイル・水平図のクイック設定を選択。詳細設定は必要なときに開きます。
4. 「抽出・CSV」で出力変数をチェックし、ID・緯度などの条件を指定。結果をCSV保存できます。
5. CSV・Excel は「データ編集・計算」で、元ファイルを書き換えず編集や計算を試せます。

## 描画

- **水平図・鉛直断面**: X・Y 次元を選び、それ以外をインデックス・座標値で固定するか全体平均にします。コンターと **pcolormesh** を選択できます。配色・値域・コンター間隔・等値線も設定可能。
- **緯度経度の水平図**: 緯度・経度の変数を指定して、規則格子・2次元の曲線格子・観測点列に対応。点列には「配置=点列」として点次元を選びます。セル境界のない点列には pcolormesh を使用できません。コンターは三角形分割による補間、一直線や少数の点は色付き点として表示します。
- **折れ線**: X 次元を選びます。CSV・Excel では「横軸の列・座標」で time・latitude などの列を指定できます。
- **鉛直プロファイル**: 水深を縦軸にし、緯度・経度や時刻を固定します。`positive="down"` の座標は下向きを正に表示。
- **ヒストグラム**: 変数全体の有効値を対象に、ビン数・範囲・件数／確率密度・棒の色を設定。次元の固定・平均・抽出条件は適用しません。
- **極座標**: 折れ線ではX=角度・値=半径、格子ではX=角度・Y=半径。度／ラジアンを選択。地図の極投影ではありません。

`temperature(time,depth,lat,lon)` なら、X=lon・Y=latで時刻／水深を固定すると水平図、X=lon・Y=depthで緯度を固定すると断面図、緯度／経度を固定して水深を縦軸にすると地点の鉛直プロファイルになります。座標値の一致には許容誤差を指定でき、一致が0点または複数点のときは理由を表示します。

## 平均・不確かさ

固定次元の「全体平均」でその次元を平均し、「区間平均」でX軸の日・月・年平均や任意の幅の平均を選びます。例: X=timeで月平均、X=latで幅1・起点0なら1度ごとの平均。時間の暦集計には CF の `days since ...` 等の単位が必要です。CSV・Excel の ISO 8601 日付列は UTC の数値時間として読み取り、月平均等に利用できます。

欠損値・NaN・無限大を除く等重みの算術平均です。セル面積や時間間隔による重み付けは行いません。区間平均と次元平均の併用時も生データをまとめて集計します。

折れ線とプロファイルでは、95% CIの帯と、95% CI / SD / SEM のエラーバーを選択可能。SDはddof=1、SEM=SD/√n、95% CIは mean ± t(0.975,n−1)×SEM。独立標本を仮定し、時空間相関の補正はしません。n<2では平均のみ表示します。有効標本数も確認できます。

## CSV・Excel の編集と計算

CSV は先頭行を列名とし、UTF-8（BOM有無）／CP932、カンマ／タブ／セミコロン区切りを検出します。列名は重複・空欄なしで指定してください。空欄・NA・N/A・NULL・NaN は欠損扱いです。先頭0のIDは文字列として保持します。

Excel は `.xlsx` のシートを選択できます。先頭行は列名。数式は既存のキャッシュ値を読み取り、再計算は行いません。`.xls`・マクロ付きファイル・結合セルの表は対象外です。

「データ編集・計算」でセルを編集し、必要なら次のような式を入力します。

```python
temp_c = temperature - 273.15
speed = np.sqrt(u**2 + v**2)
anomaly = temperature - mean(temperature)
flag = where(temperature > 20, 1, 0)
converted = col("温度 C") + 273.15
```

四則演算、比較、指数（−10〜10）、sqrt / abs / log / log10 / exp / sin / cos / minimum / maximum / where / mean / sum / clip / round に対応。`np.` 付きでも使えます。Python風の限定的なベクトル式で、任意のPythonプログラム・import・ファイル操作は実行しません。式は最大20個で、順に適用します。まずセル編集、その後に式を順に適用します。計算対象は数値列です。計算履歴を確認し、最後の式を取り消せます。

- **計算をプレビュー**: 表に結果を表示。元ファイルは変わりません。
- **保存せず使う**: 編集値・計算列を画面内のグラフ・抽出に反映。ファイルには保存しません。
- **名前を付けて保存**: 確認した保存先へ書き出します。既定は `元の名前-edited.csv/.xlsx`。Excel は他のシート・既存数式を残しますが、Excel 固有のすべての高度な機能の保存を保証するものではありません。
- **変更を破棄**: 元ファイルの状態に戻します。

未保存状態はヘッダーで区別します。未保存の編集・式はタブを閉じると失われます。NetCDF の手動編集・計算式は現時点では対象外です。既存のグラフ・平均・抽出は利用できます。

## グラフ設定 JSON

初期値は次の「いい感じにする」です。明示した項目だけ画面の設定より優先します。

```json
{"preset":"auto"}
```

例: 時間を横軸に、緯度・経度を平均した月平均を95%CI付きで表示します。

```json
{
  "preset": "auto",
  "mode": "line",
  "axes": ["time"],
  "meanAxes": ["lat", "lon"],
  "slice": {"depth": 0},
  "group": "month",
  "showCI": true,
  "errorBars": "sem",
  "title": "Monthly mean temperature",
  "lineColor": "#268bd2",
  "figureSize": [9, 5],
  "dpi": 120
}
```

対応項目: alpha, mode, axes, meanAxes, indices, slice, xColumn, fixedValues, geoCoordinates, render, cmap, vmin, vmax, interval, contourLines, lineColor, lineWidth, polar, angleUnit, group, binWidth, binOrigin, showCI, errorBars, histBins, histMin, histMax, histDensity, title, xLabel, yLabel, figureSize, dpi, xlim, ylim, grid。axes / meanAxes は次元名または0始まりの番号。slice は固定次元名→インデックス。変数は画面で選びます。Matplotlib に近い figsize / xlabel / ylabel / linewidth / color / bins / density も別名として使えます。

JSON の読み込み・保存、実行時の設定確認ができます。初期設定へ戻す操作も用意しています。形式や未対応の項目は実行前にエラー表示します。

## 抽出・上限

複数変数はチェックボックスで選択。数値の一致（絶対許容誤差）・範囲（両端含む）、文字列の完全一致を AND 条件で指定できます。列は共通の次元名で整列し、共通しない次元は直積になります。出力したい ID・座標も変数に選択してください。

- 抽出は最大20変数・10条件。1次元条件で絞った後に50万点まで、表とCSVは先頭1000行。総数と省略を表示。
- CSV・XLSX は64 MiB、256列・200万セル以内。編集は1万セル、表は50行ずつ表示。
- 平均・ヒストグラムは200万点まで。通常の格子描画は各軸最大256点、点列5000点、折れ線4096点へ間引き。平均前の間引きはしません。
- メタデータはルートグループ、属性は各2000文字、座標・列プレビューは先頭100件。先頭部分の範囲は全データの範囲を示しません。
- 海岸線、地図投影、日付変更線、メッシュ接続境界、シグマ座標の実水深変換は未対応。

## 開発・検証

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
PATH="$PWD/.venv/bin:$PATH" npm test
PATH="$PWD/.venv/bin:$PATH" npm run test:browser
npm run package
```

F5で Extension Development Host を起動できます。`test:browser` はLinux の `/usr/bin/chromium` を使用し、別の場所なら `CHROMIUM_PATH` を指定。数値計算・保存・元データの保持、VS Code API のモック連携、DOM、実際のChromium→Pythonの描画・編集・計算を検証します。VS Code 自体での手動操作は別途確認が必要です。

[設計方針と参考実装](docs/DESIGN.md)。参考実装のすべての形式・機能を実装しているという意味ではありません。

[小さなサンプル CSV](examples/ocean-observations.csv) を開くと、時系列の月平均・水平図・ヒストグラムや `speed = np.sqrt(u**2 + v**2)` を試せます。

### 色の透明度（alpha）

「配色・線・表示範囲」の **不透明度（alpha）** に0〜1を指定できます（既定1）。0は透明、1は不透明です。コンター・pcolormesh・点・折れ線・プロファイル・エラーバー・ヒストグラムに適用し、軸・文字・グリッドは変更しません。95% CIの帯は `0.2 × alpha` とし、線との見分けやすさを保ちます。

JSONでも `{"preset":"auto","alpha":0.5}` のように指定できます。JSON の値は画面の値より優先します。
