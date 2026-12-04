# module/fork — フォーク専用クローン置き場

この配下の各フォルダは **フォークリポジトリのクローン専用** です。
llm-launcher 本体の git が追跡するのは **この `module/fork/` フォルダまで**
(目印の `.gitkeep` とこの README だけ) で、配下に clone した
フォークリポジトリ自体は一切追跡しません。submodule 化もしないため、
clone 後は自由にブランチ切替・コミット・push ができます。

## freetoken (suzuri-lollipop/FreeToken)

**シェルを介さない方法**: llm-launcher を起動して WebUI の **セットアップタブ (📦)** で
「FreeToken (fork)」を選び、ブランチ (**安定版 `suzuri/product`** / **開発版 `suzuri/develop`**、
既定は安定版) を選んで 📦 インストール実行を押すだけです。
clone (`--depth 1 --branch <選んだブランチ>`) → `.venv` 作成 → `uv pip install -e ".[accel]"` →
import 確認までランチャーが実行し、ログ・進捗・中断ボタンはこの画面に出ます
(バックエンドカードの「📦 インストール」ボタンからも飛べます)。

**すでに clone 済みのとき**は、選んだブランチが現在のブランチと違えば
`git fetch origin <branch>` → `git checkout` を install より前に実行します (venv / インストールは
そのあと)。安全弁として、追跡ファイルに未コミットの変更があるときは切替を失敗にしてお知らせし、
同じ名前のローカルブランチが既にあるときは `merge --ff-only` で進む分だけ進めます
(ローカルの独自コミットは壊しません)。ブランチを変えずに入れ直すだけなら、
現在のブランチ (画面に出る `current_ref`) を選べば clone は触られません。

**インストールの続き (② モデルダウンロード / ③ キャリブレーション)**: 同じセットアップ画面で
repo id を入れるダウンロードは `module/fork/Freetoken-data/models/<org>--<name>` に置き、完了後に
`freetoken-launch.json` の `--model-path` / `model_name` を自動で指し替えます。さらに下の
「③ キャリブレーション」カードでこのフォークのプロファイルを選んで計走まで続けます
(`auto` 選定は ~3-4 時間、実行中は対象サーバーを停止して GPU を独占)。① の
「完了後にキャリブレーション」をオンにすると、インストール成功後に同じバックエンドの
プロファイルがあれば自動で続けます (該当 0 件 / 複数のときは走らせずにお知らせ)。
プロファイルが未作成のときは作成案内だけを出すので、まず 📋 プロファイルでモデルパスを指定してください。

シェルでやる場合は llm-launcher のルートディレクトリで:

```bash
git clone --branch suzuri/product https://github.com/suzuri-lollipop/FreeToken module/fork/freetoken
# (開発版を使うなら --branch suzuri/develop)
cd module/fork/freetoken && ./setup.sh          # .venv 作成 + install + serve 起動 (Strata 同様)
# ./setup.sh --no-start なら install のみ。uv があれば uv pip、無ければ venv の pip を使う
```

**起動 JSON (Strata の `strata-<model>.json` 方式)**: setup.sh と UI インストールが
クローン先に `freetoken-launch.json` のテンプレート (`{python, argv, cwd, env, port}`、
既存ファイルは絶対に上書きしない) を作成します。`--model-path` を編集すれば

- **ランチャー不经由の standalone**: `./setup.sh` (引数なし) がこの JSON を正に起動
  (`python -m freetoken.serve_spec freetoken-launch.json` と同内容)
- **ランチャー起動**: プロファイル編集の「起動 JSON パス」にこのパスを入れると、
  エンジン引数・python・env の正がこの JSON になる (キャリブレーション勝者の env も
  ここ経由で起動実プロセスへ効く)。フォームはポートと API キーの上書きだけ担う

どちらの経路も同じインタープリタ・同じ env・同じ argv で起動します。

**Strata 方式の一発起動 (setup 完結)**: `./setup.sh --model <repo id>` が
Hugging Face から `module/fork/Freetoken-data/models/<org>--<name>` へ
resume 対応でダウンロードし (Strata-data / Maya-data と同じ「フォルダ隣接」方式、
`--data-dir` / `FREETOKEN_DATA_DIR` で変更可)、実パスを `freetoken-launch.json` に
書き込み、`run-<model>.sh` 相当の **`run.sh`** を clone 先に生成します。
以降は `./run.sh` だけで standalone 起動できます (`--model <ローカルフォルダ>` なら
ダウンロードせず JSON にパスを記入するだけ)。JSON を読ませず引数を直接 engine へ
渡す起動 (`./setup.sh --port 8080 ...`) も従来どおり使えます。

WebUI のセットアップタブ (モデルダウンロード) でも同じ置き場を選べます: 保存先で
「FreeToken (fork) のデータフォルダ」を選ぶと `module/fork/Freetoken-data/models/<org>--<name>`
へ落とし (setup.sh と同一規則・同一 env)、完了後 `freetoken-launch.json` の
`--model-path` / `model_name` だけを更新し、モデル欄のプルダウン (📦 表示) にも出ます。

**Inkling-2-Mini**: fork の `docs/models.md` known-good 表に
`thinkingmachines/Inkling-2-Mini` (NVFP4 experts・公式 DSpark drafter `mtp.safetensors` 同梱) と
`unsloth/Inkling-2-Mini-GGUF` (Mainline_Support の `inkling2_loop` GGUF + `inkling2v` mmproj) が
並び、セットアップ ② の対応モデル一覧から選べます。推測的デコードはプロファイル項目の
`--speculative-algorithm dspark` (TP1 専用。drafter は checkpoint 同梱か
`--speculative-draft-model-path`)。コンテキストは NoPE (rope 無し) なので YaRN は不要で、
上限は checkpoint の 1M。キャリブレーションは single (auto) が DSpark vs none を自動選定、
multi が並行 / MoE ノブ + DSpark 腕を校正します (MTP ゲート env の調整対象はありません)。

**ERNIE-5.5-Flash-Preview**: fork の `docs/models.md` known-good 表に
`baidu/ERNIE-5.5-Flash-Preview` (block-fp8 dense + MXFP4 experts・280B total / 14B active) と
`-FP8` 兄弟 (fp8 experts・同じ reader) が並び、セットアップ ② の対応モデル一覧から選べます。
エキスパートは **offload 専用・TP=1 専用** (`--moe-strategy offload`。VRAM 常駐の fused は
非対応)。KV は bf16 固定 (37 HCA 層の 128-token window + 圧縮 KV と、6 MLA-DSA 層の
全履歴 latent/index slab) で `--kv-cache-dtype` の量子化は非対応 — ③ の稼働設定は
KV 形式 / GPU 分割の質問を出さず、エキスパート配置は offload を推奨します。DSA slab は
約 8.4KB/token (1M ≒ slab だけで 8.4GiB) なので長コンテキストは `--num-tokens` の
予算取りが必要 (ウィザードの推奨は HCA tier 込みの約 48KB/token で計算)。YaRN
(factor 16 / original 65536) は checkpoint 同梱で上限 1M がそのまま効きます
(ランチャーは rope を足しません)。**投機デコードは非対応** (同梱 DSpark ヘッド
`model.mtp.*` は未 served・config 時に拒否) — キャリブレーション single (auto) は
投機 sweep をスキップして none / lookup を自動選定します。オプションの FlashIndexer
ヘッドルーティング (64 indexer heads の top-8 でスコアする速度パス) は
`--hf-overrides '{"enable_flashindexer": true}'` で有効化できます (ゲートは
checkpoint の `flashindexer/` サブフォルダに同梱。既定は全ヘッドでスコア)。

**Qwen4-35B-A3B** (`model_type qwen4_moe`): fork の `docs/models.md` known-good 表に
`Qwen/Qwen4-35B-A3B` (本家) / `RadixArk/Qwen4-35B-A3B-NVFP4` (NVFP4 experts) /
`unsloth/Qwen4-35B-A3B-GGUF` が並び、セットアップ ② の対応モデル一覧から選べます。
Qwen3.8-Flash-Next と同じデコーダ (40 層 = 30 GatedDeltaNet + 10 QSA・hidden 2048・
256 NVFP4 experts top-8・layer 2 に 19 GiB の PLE n-gram テーブル) なので、PLE 配置
(`--ple-backend` disk / pinned)、MTP ドラフト (`--speculative-algorithm mtp`、checkpoint
同梱の `mtp.*` 層)、sharded dense / NVFP4 expert banks がそのまま使え、`--tp-size 2+` と
`--kv-cache-dtype fp8`/`int8` も無変更で適用されます。24 GB カードではエキスパートに
`--moe-strategy offload` + `--moe-cache-auto` が必要 (この組み合わせで画像・ツール呼び・
長コンテキストが KV 予算の範囲で動きます)。**コンテキスト上限は checkpoint の 1,048,576**
(Flash-Next の 262144 と違い trained が 1M なので、1人あたり 1M まで YaRN 不要 —
それを超える選択でだけランチャーが YaRN を足します)。GGUF は 2 ファイル (part 1 = 重み /
part 2 = PLE テーブル) で、part 1 を `--model` に渡し part 2 を隣に置きます (画像は repo の
`mmproj-*.gguf`、`mtp-*.gguf` sidecar は llama.cpp の nextn block なのでこのリーダーは
取らない — GGUF ターゲットの drafter は Strata 形式 pack のみ)。

**GGUF は量子化を選んでダウンロード** (ウィザード ②): GGUF リポジトリは
safetensors 配布と違い全量子化が 1 repo に入る (数十〜百 GB 級) ので、repo を
選ぶと HF のファイル一覧から量子化を選択する欄が出ます (サイズ・分割ファイル
数つき)。選択した量子化 (+ mmproj 1 つ) だけを `allow_patterns` で取得します。
レイアウトは配信者ごとに違います (bartowski 系はルート直下、unsloth は
Mainline_Support サブフォルダ + `.gguf_file` 命名、分割 `-00001-of-0000N`) が、
分類はランチャー側で吸収します。

**GGUF の選択はファイル単位** (ウィザード ② / プロファイル編集の HF ピッカー):
エンジンの `--model-path` は `.gguf` ファイル正体で、snapshot DIR を渡すと
config.json を探して起動が落ちます。unsloth の `.gguf_file` にはランチャーが
`.gguf` symlink を用意 (冪等・blob は不変更) し、ルートの mmproj もテキストの
隣へ symlink します (エンジンはテキストの隣で mmproj を探す = 画像入力も有効)。
mmproj が複数ある場合はエンジンの型優先 (BF16 > F32 > F16) で 1 つ取得。
24GB カードには Inkling-2-Mini の Q4_K_XL (16.4GiB) が収まります。
なお unsloth のルート直下 UD 量子化 (arch `inkling2`、独自ループレイアウト) は
fork では served されません — Mainline_Support のファイルを選んでください。

WebUI のバックエンド一覧には **FreeToken (fork)** として表示され、
upstream submodule の `module/freetoken` (FreeToken) とは別々に起動できます。
python のパスはバックエンド設定から明示指定も可能です
(未指定時は `module/fork/freetoken/.venv` → GUI `.venv` → launcher の順に自動検出)。

起動引数の正表 (`src/llm_launcher/fields/freetoken-fork.json`) は
fork を更新した後 `python -m llm_launcher.gen_fields` で再生成できます。

## strata (suzuri-lollipop/Strata)

llm-launcher のルートディレクトリで:

```bash
git clone https://github.com/suzuri-lollipop/Strata module/fork/strata
# (clone 先を指定しないと git は既定でリポジトリ名の module/fork/Strata を作りますが、
#  ランチャーは大小文字を無視して認識するのでどちらでも動きます)
ln -s ../../strata/.venv module/fork/strata/.venv   # 検出/起動用 python (module/strata の setup 済み venv を共有)
```

WebUI のバックエンド一覧に **Strata (fork)** として表示されます (clone が無い環境では非表示)。
現在の `suzuri/deepseek-v41` ブランチには並列チューニング (`suzuri/parallel-perf` の内容:
`--parallel / --batch-groups / --batch-mtp / --adapt-async / --adapt-every / --piped-concurrent /
--yield-chunks` と layer split + arena での `--adapt-async` 対応) が cherry-pick 済みで、
`deepseek/` ツールキット (DeepSeek-V4.1 の量子化・階層ストリーミング実行、将来このフォークへ合流予定)
と同じ clone に同居します。専用バックエンドだった **DeepSeek-V4.1 3-bit (fork) はランチャーから削除済み**
(ツールキット自体は `deepseek/README.md` のとおり CLI で使えます)。

エンジンバイナリと `strata-<model>.json` は module/strata のものを `--config` で共有できます
(config の "exe" が絶対パスのため)。fork 専用エンジンが必要なときはこの clone で ./setup.sh を実行。

起動引数の正表 (`src/llm_launcher/fields/strata-fork.json`) は fork を更新した後
`python -m llm_launcher.gen_fields --only strata-fork` で再生成できます。
