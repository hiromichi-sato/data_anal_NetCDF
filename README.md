# NetCDF Viewer

VS Code 内で NetCDF-3 / NetCDF-4 ファイルのヘッダー・座標値と簡易コンター図を表示する拡張機能です。ファイルは読み取り専用で開き、外部サービスへ送信しません。

## インストール用ファイル

[netcdf-viewer-0.1.0.vsix](./netcdf-viewer-0.1.0.vsix) を開き、GitHub の **Download raw file** から保存してください。VS Code で `Ctrl+Shift+P` → **Extensions: Install from VSIX...** を選び、保存したファイルを指定します。

Python の依存関係は次の手順で別途インストールし、`netcdf.pythonPath` を設定してください。

## 準備

Node.js 20 以上、Python 3.10 以上が必要です。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
```

Windows は `.venv\Scripts\python.exe` を使用してください。VS Code 設定 `netcdf.pythonPath` に仮想環境の Python の絶対パスを指定します。このクラウド環境では `/workspace/netcdf-venv/bin/python` が利用できます。Remote SSH / WSL の場合、拡張機能と Python はファイルがある Remote 側にインストールします。

## 使用

1. このフォルダーを VS Code で開き、F5 → **Run NetCDF Viewer**。
2. 開いた Extension Development Host でコマンド **NetCDF: ファイルを表示** を実行し、`.nc` / `.nc4` / `.cdf` を選択。エクスプローラーの右クリックからも表示できます。
3. 変数を選択し、3次元以上の場合は先頭次元の0始まりインデックス（時刻・高度など）を指定して **描画**。

`ncdump -c` 相当の表示は Python で生成します。ncdump の厳密な CDL 出力ではなく、ルートグループの次元・属性・変数・座標値を表示します。座標値は各100件、属性値は各2000文字までです。

コンター図は末尾2次元を使用し、同名の1次元座標があれば軸として使います。欠損値をマスクし、各軸最大256点へ間引きます。座標がなければ配列インデックスを使用します。地図投影・曲線格子・サブグループ選択は未対応です。2×2未満や全欠損のスライスはエラーを表示します。処理は120秒でタイムアウトします。

## テスト・配布

```sh
PATH="$PWD/.venv/bin:$PATH" npm test
npm run package
```

生成された `netcdf-viewer-0.1.0.vsix` を VS Code の「拡張機能: VSIX からのインストール」でインストールできます。Python 依存パッケージは同梱していません。信頼済みワークスペースで実行してください。

検証: バックエンド6テストと、VS Code API をモックした拡張機能→Python のメタデータ取得・描画・エラー応答を確認しています。実際の VS Code GUI 上での操作は未検証です。
