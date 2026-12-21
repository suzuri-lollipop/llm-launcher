<div align="center">
  <img src="assets/logo.svg" alt="LLM Launcher." width="460">
</div>

vLLM / SGLang / llama.cpp / FreeToken / Strata / Project Maya / Basalt / llm-server を **サブモジュールとして `module/` 配下に登録** し、
Web UI から **起動プロファイル管理・ワンタップ起動・ログ確認・停止** まで行える管理アプリです。
スマホ (同一 LAN) からもブラウザで操作できます。

## 構成

```
llm-launcher/
├── module/               # バックエンド群 (git submodule)
│   ├── vllm/             # https://github.com/vllm-project/vllm
│   ├── sglang/           # https://github.com/sgl-project/sglang
│   ├── llama.cpp/        # https://github.com/ggml-org/llama.cpp
│   ├── freetoken/        # https://github.com/FlashML-org/FreeToken
│   ├── strata/           # https://github.com/Niko1221/Strata
│   ├── maya/             # https://github.com/mw00/project-maya
│   ├── basalt/           # https://github.com/jesdga95/basalt
│   └── llm-server/       # https://github.com/suzuri-lollipop/llm-server
├── module/fork/          # フォーク専用クローン置き場 (フォルダのみ追跡・内容は追跡外)
│   └── freetoken/        # 例: https://github.com/suzuri-lollipop/FreeToken を clone
├── src/llm_launcher/     # 管理アプリ本体 (FastAPI + 静的 SPA)
│   ├── app.py            # REST API
│   ├── process.py        # プロセス起動/監視/停止 (ログ・health probe・detached 引き継ぎ)
│   ├── backends.py       # バックエンド定義・引数テンプレート
│   ├── bench.py          # 組み込みベンチマークランナー (並列度別スループット/TTFT/遅延分布)
│   ├── coding.py         # コーディングベンチマーク (pi ハーネス・bwrap サンドボックス・2実装ビューアー・外部APIターゲット)
│   ├── coding_eval.py    # コーディングベンチの AI 評価 (2実行の定量診断・judge 呼び出し・履歴)
│   ├── calibrate.py      # Maya / Strata / FreeToken のワンクリック・キャリブレーション (1件ずつ・GPU独占・ライブログ)
│   ├── sysinfo.py        # ホーム画面用ホスト/GPU統計 (/proc・nvidia-smi)
│   └── static/index.html # Web UI (PC / スマホ両対応)
└── data/                 # 実行データ (gitignore 済み): プロファイル / 起動履歴 / ベンチ履歴 / キャリブレーション履歴 / ログ
    ├── launch/           #   プロファイル起動 JSON + 同名 .sh / basalt・strata・maya 専用 config
    ├── coding/           #   コーディングベンチ: defaults/ (スキル・AGENTS.md・プロンプト) + runs/<id>/ (workspace・pi ログ)
    ├── Freetoken-data/   #   FreeToken (fork) のモデル (models/<org>--<name>)。
    │                     #   hf 2.x の内部 (.locks / blobs / CACHEDIR.TAG) と、
    │                     #   エンジンが checkpoint の隣へ置くエキスパート bank
    │                     #   (<org>--<name>-ftw-banks[-tp{size}r{rank}]) も在此。
    │                     #   モデル管理では bank を元モデルの併記として扱い、
    │                     #   .locks / blobs / 目印はモデルとして出さない
    ├── Maya-data/        #   Project Maya のモデル (models/<org>/<quant>/)
    ├── Strata-data/      #   Strata / Strata (fork) のモデル (models・packs)
    └── hf/               #   HF_HOME (hub キャッシュ = hf/hub)
```

**実行データは `data/` に集約** (gitignore の `/data/` で丸ごと追跡外): モデル重み・
プロファイル起動 JSON / `.sh`・HF キャッシュ・各種履歴はすべてここに置きます。
エンジン本体のコード / `.venv` / `build` は `module/` 配下のまま (内部に絶対パスが
焼き付いており移すと壊れるため)。旧置き場 (clone 隣接の `Freetoken-data` /
`Maya-data` / `Strata-data`、`module/fork/freetoken` 内の起動 JSON・sh、
`~/.cache/huggingface`) は **起動時に `datadir.migrate_data_layout` が自動で
`data/` へ移し、プロファイル / config / `.sh` の参照パスも書き換えます**
(同一ファイルシステムなら rename で瞬時・冪等)。`HF_HOME` / `HF_HUB_CACHE` /
`FREETOKEN_DATA_DIR` を明示設定している場合はその置き場が優先されます。
プロファイルを削除すると、そのプロファイルの起動 JSON と同名 `.sh` も
一組で削除されます (data/launch/ の生成物だけ。手書き JSON や、まだ他の
プロファイルが参照している共有 config は触りません)。

## セットアップ

一発スクリプト: `./setup.sh` (uv sync + submodule 取得 + **systemd システムサービス登録 + 起動 + OOM 保護 (kill 対策) ヘルパー導入** が既定 — `sudo scripts/oom-protect-install.sh --systemd` が一括実行し、パスワードはこの段階だけで聞く。Linger / ユーザーマネージャー不要で OS 起動時から自動起動、OOMScoreAdjust=-1000 が実際に効き、既存のユーザーサービスは無効化して二重起動を防ぐ。`--no-oom` で sudo 不要のユーザーサービス、`--no-service` で OOM ヘルパーのみ。**`--ref [product|develop|latest|REF]` でランチャー本体を安定版 (`suzuri/product`) / 開発版 (`suzuri/develop`) / 最新タグ / 任意の ref に切替えてからセットアップ** (フラグ無しでも端末実行なら対話選択。既定は現在のまま。追跡ファイルに未コミットの変更があると切替を拒否し、ローカル独自コミットは壊さない)。uv 自動導入 / `--fork-freetoken [REF]` / `--fork-strata [REF]` / `--gen-fields` / `--start` 等のオプションは `./setup.sh --help` 参照)。手動手順は以下。

```bash
# 1. 依存インストール + サブモジュール取得 (clone した直後)
uv sync
git submodule update --init --depth 1

# 1b. (フォークを使う場合) module/fork/ 配下に clone
#    ※ module/fork/ はフォルダのみ追跡。配下のリポジトリは追跡外 (submodule 化もしない)
git clone --branch suzuri/product https://github.com/suzuri-lollipop/FreeToken module/fork/freetoken
#    (安定版 suzuri/product / 開発版 suzuri/develop / fork 専用タグ suzuri-v1.0.1 等。
#     WebUI のセットアップタブでも選べます — タグは表示上 suzuri- が外れた v1.0.1 で出ます)

# 2. 管理アプリを起動 (既定で 0.0.0.0:8036 で待ち受け / 認証 ON)
uv run llm-launcher
```

起動時に表示される `http://<LAN-IP>:8036` にスマホ / PC のブラウザからアクセスしてください。
**初めてのアクセス時は管理者アカウント作成画面**が出るので、ユーザー名とパスワード (8 文字以上) を登録するとそのままログインします (→ [認証・ユーザー管理](#認証ユーザー管理))。

- `--host` / `--port` オプション、または `LLM_LAUNCHER_HOST` / `LLM_LAUNCHER_PORT` 環境変数で変更可能
- 認証を切って従来どおり誰でもアクセスできる状態で起動する場合: `uv run llm-launcher --no-auth` (または `LLM_LAUNCHER_AUTH=0`) ※ LAN 内・開発用
- 常駐させたい場合は systemctl に登録できます (sudo 不要): `scripts/systemd-install.sh` → [systemctl に登録](#systemctl-に登録-常駐運用)
- (任意・推奨) 同じ PC で重い CLI 等を動かす場合は OOM 対策ヘルパーを入れておくと、モデルが OOM killer の一番の犠牲者になりにくくなります: `sudo scripts/oom-protect-install.sh` → [OOM 対策](#oom-対策-重い-cli-と同居させる環境向け)
- バックエンド自体のインストールは各自の環境に依存します:
  - **FreeToken / FreeToken (fork)**: WebUI の **セットアップタブ (📦)** でシェルを介さずインストールできます。バックエンドとバージョン (fork は 安定版 `suzuri/product` / 開発版 `suzuri/develop` に加え、**fork 専用タグ `suzuri-*` をセットアップ時にリモートから取得して選択可能** — 表示は公式タグと識別するための prefix `suzuri-` を外した `v1.0.1` 等。タグの checkout は detached HEAD) を選んで「📦 インストール実行」を押すと clone (既存 clone なら選択ブランチ / タグへ checkout) → `.venv` 作成 → `uv pip install -e ".[accel]"` → import 確認までをランチャーが実行します (手順の全ログと進捗、中断ボタンつき。**既定は `uv pip install` / `uv venv`** (`uv` は PATH 之外に `LLM_LAUNCHER_UV` 明示指定や公式インストーラの既定先 `~/.local/bin` 等からも解決し、絶対パスで実行。本当に `uv` が無い環境だけ venv の `python -m pip` に落ちます)。`git` / `uv` / `pip` には `HTTP(S)_PROXY` / `ALL_PROXY` / `NO_PROXY` を環境変数からそのまま引き継ぎ、ジョブログ先頭に (伏せ字の) 使用中プロキシを印字。画面の手順名は実際に走るコマンドを表示)。手動派は clone 内で `./setup.sh` (Strata 同様の一発セットアップ。`--no-start` で install のみ) でも従来の `uv sync` でも可。**Inkling-2-Mini 対応**: fork の `docs/models.md` known-good 表 (② の対応モデル一覧の出し元) に thinkingmachines/Inkling-2-Mini (NVFP4 experts + 公式 DSpark drafter `mtp.safetensors` 同梱) と unsloth/Inkling-2-Mini-GGUF (Mainline_Support) が並び、プロファイル項目の `--speculative-algorithm dspark` で推測的デコードを有効化できます (TP1 専用。drafter は checkpoint 同梱または `--speculative-draft-model-path`)。コンテキストは NoPE のため YaRN 不要・上限 1M (下記コンテキスト長の節)。**ERNIE-5.5-Flash-Preview 対応**: 同じ known-good 表に baidu/ERNIE-5.5-Flash-Preview (block-fp8 dense + MXFP4 experts・280B total / 14B active) と `-FP8` 兄弟 (fp8 experts) が並び、② の対応モデル一覧 / モデル管理の対応モデル表から選べます。エキスパートは **offload 専用・TP=1 専用**、KV は **bf16 固定** (HCA 128-token window + 圧縮 KV と 6 MLA-DSA 層の全履歴 latent/index slab。`--kv-cache-dtype` の量子化は起動時に拒否) なので、③ は KV 形式 / GPU 分割の質問を出さずエキスパート配置に offload を推奨します。DSA slab は約 8.4KB/token (1M ≒ slab だけで 8.4GiB) で長コンテキストは `--num-tokens` の予算取りが必要 (推奨は HCA tier 込み約 48KB/token で計算)。YaRN (factor 16 / original 65536) は checkpoint 同梱・上限 1M。**投機デコードは非対応** (同梱 DSpark ヘッド `model.mtp.*` は未 served・config 時に拒否) — キャリブレーション single は none / lookup のみの自動選定です。オプションの FlashIndexer ヘッドルーティング (速度パス) は `--hf-overrides '{"enable_flashindexer": true}'` で有効化 (ゲートは checkpoint の `flashindexer/` サブフォルダに同梱)。**Qwen4-35B-A3B 対応** (`model_type qwen4_moe`): 同じ known-good 表に Qwen/Qwen4-35B-A3B (本家) / RadixArk/Qwen4-35B-A3B-NVFP4 (NVFP4 experts) / unsloth/Qwen4-35B-A3B-GGUF が並び、② の対応モデル一覧 / モデル管理の対応モデル表から選べます。Qwen3.8-Flash-Next と同じデコーダ (40 層 = 30 GatedDeltaNet + 10 QSA・hidden 2048・256 NVFP4 experts top-8・layer 2 に 19 GiB の PLE n-gram テーブル) なので、PLE 配置 (`--ple-backend` disk / pinned)、MTP ドラフト (`--speculative-algorithm mtp`、checkpoint 同梱の `mtp.*` 層)、sharded dense / NVFP4 expert banks がそのまま使え、`--tp-size 2+` と `--kv-cache-dtype fp8`/`int8` も無変更で適用されます。24 GB カードではエキスパートに `--moe-strategy offload` + `--moe-cache-auto` が必要 (この組み合わせで画像・ツール呼び・長コンテキストが KV 予算の範囲で動きます)。**コンテキスト上限は checkpoint の 1,048,576** (Flash-Next の 262144 と違い trained が 1M なので、1人あたり 1M まで YaRN 不要 — それを超える選択でだけ launcher が YaRN を足します)。GGUF は 2 ファイル (part 1 = 重み / part 2 = PLE テーブル) で、part 1 を `--model` に渡し part 2 を隣に置きます (画像は repo の `mmproj-*.gguf`、`mtp-*.gguf` sidecar は llama.cpp の nextn block なのでこのリーダーは取らない — GGUF ターゲットの drafter は Strata 形式 pack のみ)。**ハイブリッド GDN 家系 (Qwen3.8-Flash-Next / Qwen4-35B-A3B) の空応答事故は fork 側ガードが救済** — リクエスト跨ぎの GDN スナップショット再利用 (HybridRadixCache) が古い状態を復元して 1 トークン EOS の空応答 (EMPTY_RESPONSE) になる実測があった (2026-12-12、DSH 会话・cached 36K-57K トークンで連続失敗・リトライも同一状態を引く。同じペイロードもキャッシュ状態が変わると通る)。fork の `scheduler._readmit_cold_on_bad_restore` が「prefix hit なのに先頭 トークンが EOS」の degenerate 終了を検出してそのリクエストを cold 再計算するため、ランチャーは `--cache-type` を強制上書きしない (radix 既定のままプレフィックスキャッシュが効く)。手動の opt-out として `--cache-type naive` (再利用自体を無効化・毎ステップ全プロンプト再プレフィル) は編集画面から選択可能
  - **vLLM / SGLang / FreeToken**: 各 `module/<name>` 内で `uv sync` (または `uv pip install -e .`) して作られる **`module/<name>/.venv` を自動検出**して使います。解決順は `明示設定 > module/<name>/.venv > GUI(llm-launcher)の .venv > launcher 自身`。検出時は各候補で実際の import を試し、成功した python を起動に使用します (バックエンド画面の「検出詳細」に試行結果を表示)
  - llama.cpp: `module/llama.cpp` をビルドすると `build/bin/llama-server` を自動検出。PATH 上の `llama-server` も対象。ビルド前でもバックエンド画面でパスを直接指定できます
  - **Strata**: サーバー本体は `module/strata/serve/server.py` (Python)。初回は WebUI の **セットアップタブ (📦)** でシェルを介さず `.venv` + 依存 (`requirements.txt`) + **公式の既製エンジン (`engine/strata`)** まで入れられます (submodule 取得済みなら clone スキップ。`.venv` は setup.sh と同じ標準 venv+pip で作成 — 純正 setup.py の pip_install が `.venv` の `-m pip` を前提にするため、uv が在ってもこのバックエンドだけ pip で組む。エンジンは `engine` step が **純正 setup.py の `get_prebuilt()` 経路**で公式リリース zip を受信 — SHA-256 検証と署名フィードのフォールバックは upstream 実装そのもので、コピーはしない。エンジンが読む NVIDIA CUDA ホイールも純正 `pip_cuda_libs()`。既製に無いアーキ / 古い GPU / AMD では理由を出して失敗し、コンパイルはしない。**`./setup.sh` でこの PC ビルド済みのエンジン (engine/BUILD.json の `source: "local"`) は archs が合えばそのまま満足とみなす** — 純正は既製受信で local ビルドを置き換えない設計なので、受信失敗と誤読しない)。純正 setup.sh / setup.py はモデル・サイズ・コンテキストの対話質問からモデル DL (~70-190 GB) まで一体のインストーラですが、`--family / --model / --context / --vision` の明示フラグ + `--yes` で完全非対話になるため、**モデル設定までセットアップ画面 (初回ウィザード ②) でシェルを介さず完結します** — 家系 (Qwen3.8-Flash-Next / Swift / Coder / Unsloth / Gyro / NVFP4 / Qwen3.6 / Hy4-Flash / Inkling-2-Mini / Qwen4-35B-A3B / Ling-3.2-Air)・サイズ・コンテキスト長を選ぶと、ダウンロード→準備→`strata-<model>.json` 生成が純正 setup.py のジョブとして走り (ダウンロードは再開対応。中断して再実行すれば続きから)、できた JSON はそのままプロファイルの `--config` に自動で繋がります。ジョブは ③④ の設定後に開始 (設定先行フロー) — 「GPU の使い方」の回答は `--gpus` でセットアップ自体に渡ります。一覧は submodule の純正 setup.py の表を読みに出すので、upstream の更新で選択肢も増えます (単一の源は常に submodule)。ダウンロード済みのモデル (重み実在をサーバーが config 参照で検証) はサイズ一覧がグレーになり、**「ダウンロード済みのモデルを使う」にモデル名で並ぶ — JSON 名は UI に出ない**。コンテキスト長は純正の推奨 (own_path_context / ram_ctx) を既定にし、Qwen3.6-35B-A3B は trained 長の 262144 上限 (DeepSeek-V4.1-Flash は 0.2.13+ で提供終了 — retired。既存 config は起動を拒否される)。「GPU の使い方」(2 枚以上で単一カード / layer split 共有) は **③ の稼働設定**で聞きます (FreeToken の GPU 分割質問と同じ位置。純正 setup.sh が聞く「複数枚使うか」の UI 版。Qwen3.6 は純正が単一 GPU 宣言のため分割不可)。**0.2.19+ の Hy4-Flash (strata-hy4) / Inkling-2-Mini (strata-inkling) は `.strata` ネイティブ重みの独自エンジン家系** — Hy4-Flash はコンテキスト 8K–128K (既定 128K。全 build 共有の Engram shard 67.6 GB を SSD から読む。`.strata` ビルドは CUDA 2〜4 枚の expert parallel / layer-split が純正 `_multi_gpu_cards` + `hy4_fit.should_layer_split` で使える — 0.2.28+ の launcher は家系既定 `multi_gpu=True`。GGUF ビルドは 1 枚だけなので build 別 `multi_gpu=False`)、Inkling-2-Mini は 1M まで (既定 128K・1..64 スロット)。**0.2.20 / エンジン 0.1.66 で VRAM 配置が再設計**され、大きいコンテキストはグローバル KV キャッシュを mapped pinned host RAM へ退避して動かします (Host KV Offload。RAM 容量が導線 — エンジンは足りない分を自動で退避 / 縮小。`--vram-experts-gb` の尊重、ワークスペース予約 768MiB+DSpark 256MiB、`inkling_fit` の 4-tier 契約「32K–128K では OOM しない」)。0.2.19 にあった複数 GPU セットアップの upstream バグ (`install_inkling2` がカード番号リストをカード辞書として `AttributeError`) は修正済み (`_multi_gpu_cards`) で、**CUDA 2〜4 枚の expert parallel / layer-split が純正どおり使えます** (launcher の単一 GPU 回避・VRAM 別コンテキスト上限は撤去。2026-11-23 実測の OOM はエンジン 0.1.65 の挙動によるもの — ② の再実行でエンジン 0.1.66 が受信されます)。0.2.20+ は **Unsloth GGUF ビルド (UD-Q8_K_XL〜UD-IQ1_S の 10 種)** も同じ家系表に乗り、DSpark drafter GGUF (`dspark-Inkling-2-Mini-Q8_0.gguf`) を同伴します。**ただしエンジン 0.1.66 の GGUF + DSpark は upstream バグ** (GGUF ローダーの変換名 `layers.N.*` に `dspark.` プレフィックスが無く、CUDA ランタイムの検索 `dspark.layers.N.*` と不一致 → `missing tensor` で exit 2。ネイティブ SQ ビルドの埋め込み DSparkは正常) のため、**launcher は GGUF ビルドを `--drafter off` (drafter なし) でセットアップ・起動します** (② に警告表示。DSpark を使う場合はネイティブ SQ ビルドを選択。upstream 修正後に解除)。KV は並列数に比例するので ③ で並列数を上げるときはコンテキストと RAM に注意してください。この 2 家系はエンジンが起動ごとに速度とメモリ配置を自動で決めるため**キャリブレーション不要** (⑤ はジョブを起こす前に理由付きで断る)。**0.2.27+ は Qwen4-35B-A3B (strata_control/qwen4_family) / Ling-3.2-Air (ling32_family) も独自エンジン家系として純正メニューに出るが、0.2.28+ の launcher ② は Hy4-Flash GGUF ビルド (hy4_gguf) とともにこの 4 家系を列挙する** — Qwen4-35B-A3B は `.strata` ビルド (Compact / Balanced / Ultra) + Unsloth GGUF 6 quant (UD-Q4_K_XL〜UD-Q8_K_XL)、コンテキスト `.strata` は 524288 止まり・GGUF は 1M まで (`qwen4_fit.contexts_for`)、Ling-3.2-Air は SQ-96 の 1 build (88.7 GB・コンテキスト 256K 止まり)。両家系とも install が `multi` を読まない (1 枚構成) ので `multi_gpu=False`。hy4_gguf の GGUF ビルド (Q4_K_M_MTP_Q8_0 / -Prune25) は `hy4_gguf.download_gb` (165.9 / 142.5 GB)・1 枚だけ・コンテキスト 16K 挟み 8K–128K。② の一覧は submodule の `*_FAMILIES` 表 + `*_offered()` ゲート (ソース設定済みかローカルファイル有) を読むので、upstream が家系表を増やせば launcher の `_DUMP_SNIPPET` も列挙対象に足す (`backend-model-support` スキール §7c)。`--kv` は Flash-Next 系の設定なので own-path / Hy4-Flash / Inkling-2-Mini では編集不可 (③ は質問自体を出さない)。Hy4-Flash は 1 リクエストずつなので並列数の質問も出さない。③ の稼働設定は **FreeToken 基準と同じ質問・同じ順序 (コンテキスト長 → KV キャッシュ形式 → GPU の使い方 → 並列数)** で出します — コンテキスト / KV は config の `args` (`--max-context` / `--kv`) へ、GPU の使い方は config の `gpu` / `layer_split` へ `config-args` で書き戻し (純正 setup.py も config を直接書き換えるのと同じ作法)、並列数は serve CLI のフラグ。並列数の既定は作られた config の `parallel` (無い=1、エンジンが弾く値を焼かない)、保存時は `--engine strata` を自動で埋めます (serve/server.py の既定は mock)。手動派は `cd module/strata && ./setup.sh` も従来どおり可。検出は `module/strata` を cwd にして `serve.server` を**実 import** して行うため、setup 前 (依存の jinja2 が無い) は未検出になります。モデル・コンテキスト長などの本体設定は CLI ではなく `strata-<model>.json` の `args` に入るため、GUI からは `--config` でその JSON を指すだけで起動できます
   - **Strata 並列推論チューニング** (2026-10 追加、**Strata (fork) の `suzuri/parallel-perf` ブランチ限定**): `strata-<model>.json` に `"parallel": N` (同時リクエスト数 = バッチスロット) のほか、`"batch_groups"` (`1` = 全スロットを 1 ウィンドウで直列デコード。`"auto"`/`N` = layer split のステージ毎のパイプライン群)、`"batch_mtp": true` (各スロットで MTP ドラフト検証)、`"adapt_async": true` (適応 VRAM エキスパート tier のラウンドを非ブロック化。layer split + arena 構成対応はローカルエンジンパッチ E1 による)、`"adapt_every": N` (tier ラウンド間隔) を書けます。`args` に同等オプションが既にある場合はそちらが優先されます。**本家 main の `serve/server.py` が受け付けるのは `--parallel` / `--batch-groups` だけで、`batch_mtp` / `adapt_async` / `adapt_every` / `--piped-concurrent` / `--yield-chunks` はフォークの server.py にしかありません** (ランチャーもこれらの編集項目を Strata (fork) にだけ表示します。本家で同等のことをする場合は config の `env` / `args` に直接書く。Strata (fork) の clone がそのブランチに無い時は `python -m llm_launcher.gen_fields --only strata-fork` で正表を作り直してください)。**実測による使い分け** (2x RTX PRO 4000 Blackwell + Qwen3.8-Flash-Next NVFP4、詳細は `.scratch/strata-par/RESULTS.md` と `module/strata/docs/BATCHING.md`): **4-8 人の並列運用 → pipelined 既定 + env `"STRATA_PIPED_CONCURRENT": "1"`** (8並列 125.1 tok/s 総 / 直列比 +37%、巨大プロンプト読み込み中のストリーム停止 39.5s→1.2s。現行の `strata-nvfp4-nvfp4-nvidia.json` / `strata-nvidia-fp4-local.json` はこれ、`"parallel": 8`)。**1-2 人主体のエージェント運用 → 直列系** (`strata-nvfp4-nvfp4-nvidia-serial.json`: `"batch_groups": 1` + `"batch_mtp"` + `"adapt_async"` + env `STRATA_BATCH_YIELD_CHUNKS=1`。ソロ +5-10%・2並列 +6%・長い読み込み中の短い質問 TTFT 30s→6.5s。4並列以上では pipelined に負ける)。プロファイルを複製して `--config` を差し替えると切り替えできます。`STRATA_ADMIT_SHORT_FIRST=2048` (短いプロンプト優先 admission) は**サーバー側 env** なので、使う場合はプロファイルの env に設定してください (config の "env" はエンジンにしか届きません)
    - **プレフィル中の上書き割り込み (give-way) 改善** (2026-10-19 追加): サーバー (`serve/server.py`) の BYIELD 送信と `STRATA_ADMIT_SHORT_FIRST` の並び順が、待機リクエストの**プロンプト長そのものではなく「実際に読むトークン数」(キャッシュ分を差し引いた長)** で判定するようになりました。効果: (1) 会話の次ターン (履歴を空きスロットが保持 = admission はコピー+数トークン) は、長いコールド読み込みの**全期間待たされず次のチャンク境界で割り込む** (実測: 31.6K トークンのフォローアップが 44K コールド読み込みの後ろで TTFT **30.1s→6.3s**、読み込み側のコスト +3.4s。`.scratch/strata-par/cached_followup_bench.py`)。(2) 生成途中で STOP されたソロ→スロット昇格リクエストは「最短」として扱われ、最優先で再開。(3) スロットに履歴が無いフォローアップ (前ターンがソロ実行 = エンジン側キャッシュも次の読み込みに上書き済み) は元々コールドなので従来通り待つ (ゼロサムな並べ替えをしない)。さらに主 config (nvfp4 / fp4-local) の env に **`STRATA_PIPED_READ_PIECE=8192` + `STRATA_PIPED_DECODE_MAX_MS=400`** を追加: `STRATA_PIPED_CONCURRENT` が効かない**画像付きプロンプト**の読み込み (通常経路 = 全スロット停止) を 1 チャンク大の piece に刻み、間に 400ms のデコードバジェットを挟むことで、ストリーム停止が読み込み全体 (プロンプト長に比例、15.2s〜無制限) から **1 piece ≈ 6.5s 以下に有界化** (実測: 17K+画像で最悪ギャップ 15.2s→6.5s、joiner TTFT は 15.7s→18.9s のコスト。テキストのみの読み込みは concurrent 経路が優先されるため無影響 = cold64k 回帰なし)。`.scratch/strata-par/image_join_bench.py` / `RESULTS.md` と `module/strata/docs/BATCHING.md` に詳細
  - **Project Maya**: 入口は `module/maya/maya.sh` → `maya.py` (セットアップ+起動ラッパ。GLM-5.3-Flash / GLM-5.3 (744B) / DeepSeek-V4.1-Flash-1017 / MiniMax-M3.1-Flash / Qwen3.8-Flash-Next / Hy4-Flash (Tencent 220B、v1.1.68+) / Inkling-2-Mini (thinkingmachines 26B、v1.1.72+・実験的プレビュー) を VRAM/RAM/SSD 階層キャッシュでローカル実行する Strata 系エンジン)。**セットアップは WebUI のセットアップタブ (📦) / 初回ウィザードでシェルを介さず完結します** (Strata と同じ立場): ① インストールは機械部分だけ — submodule 取得済みなら clone スキップ → `.venv` 作成 (maya.sh と同じ標準 venv+pip。純正 pip_install が `-m pip` を前提にするため uv が在っても pip で組む) → `tools` step が薄い driver (`maya_tools.py`) から**純正 `tools_step()`** を呼んで PY_PACKAGES + llama.cpp ソース (pinned commit) を導入 → `serve.server` import + 導入 stamp (`.venv/.strata-pip.json`) / llama.cpp 実在の確認。**エンジンビルドは家系別 (`build/maya` / `maya-ds4` / `maya-mm3` / `maya-hy4` / `maya-ik2`) なので ① ではやらず、② のモデル構成の中で純正どおり走る** (初回 10-30 分・導入済みならスキップ)。② は家系 (GLM-5.3-Flash / GLM-5.3 (744B) / DeepSeek / MiniMax / Qwen / Hy4-Flash / Inkling-2-Mini)・サイズ (量子化)・コンテキスト長を選ぶと純正 maya.py を `--yes --no-start --plain --download-model` の完全非対話で走らせるジョブを `POST /api/installs/maya-model` で実行し (ダウンロードは再開対応・SHA-256 検証。中断 → 再実行で続きから)、エンジンビルド → モデル DL (~70-500GB) → pack → `maya-<model>.json` 生成までこの画面のまま走りきる。**ジョブは ③④ の設定後に開始** (設定先行フロー) — GPU の使い方 / 並列数の回答も `--gpus` / `--parallel` でセットアップに渡り、エンジンビルドも選択カードで走る (他カードを空けておける。DS4 / MM3 の推奨コンテキストは並列数込みの純正公式で計算)。一覧は submodule の純正 maya.py の表 (MODELS + G53_MODELS / DS4_QUANTS / MM3_QUANTS / QWEN_QUANTS / HY4_QUANTS / ik2_entry + ik2_fit) を読みに出すので upstream の更新で選択肢も増える (単一の源は常に submodule。推奨コンテキストも純正の式そのもの)。**コンテキスト一覧はモデル別**: Hy4-Flash は `hy4_fit` / `hy4_q4_contexts` (この PC の VRAM/RAM に収まる分だけ。KV streaming で RAM に載る長コンテキストも含む。収まらないサイズは「この PC の VRAM では起動できません」で選択不可)、GLM-5.3 (744B) は `g53_contexts` (KV streaming 無しで VRAM に収まる分)。DeepSeek は v1.1.66+ の量子化別 config 名 (`ds4_config_path`: 既存 `maya-ds4.json` の量子化はそれ、2 つ目以降は `maya-deepseek-maya-s.json` 等の own 名 — 並列インストールで一方が Models ページから消えない)。ダウンロード済みモデルはグレー + 名前一覧から再取得なしで選択可 (重み実在をサーバーが config 参照で検証。JSON 名は出さない。Hy4-Flash の n-gram テーブル 63.4 GB は全サイズ共有 — 別サイズのフォルダに在れば取得済み扱い)。**drafter (DSpark / MTP / DFly2) の速度計測は ② では行わない** (`--drafting off`) — GPU 独占の計測は ⑤ のキャリブレーションに集約する (メモリガード / OOM 保護 / 排他制御が効くのはあちら。⑤ をスキップすると drafter なしで起動し、後から 🎯 で計測できる)。Hy4-Flash は `--drafting off` でも MTP ブロック / DFly2 のファイル自体は VRAM に収まるなら download され pack に入る (⑤ の A/B 計測が速い方を config に書く)。MiniMax だけ純正仕様どおり短い prefill 計測 (数分・エンジン起動 1 回) がセットアップに含まれる。できた JSON はそのままプロファイルの `--config` に自動で繋がり、③ の稼働設定は**家系別**に出す — GLM / Qwen / MiniMax GGUF は コンテキスト + KV 形式 (`--kv`) + GPU の使い方 (config の `gpu` = layer split。GLM-5.3 (744B) は KV が INT8 latent 固定なので `--kv` 編集不可)、DeepSeek / MiniMax EXL3 は コンテキスト + TP 数 (`--tp`、カード枚数から min(2, N) を導出)、Hy4-Flash は コンテキスト + GPU の使い方 (選択カード全部の `--tp N` を導出 — tensor parallel、エキスパートが VRAM に収まらない分は CPU レーン併用。KV はエンジン固有で編集させない)。並列数の既定は config の args の `--parallel` (無い=1。Qwen / Hy4-Flash / Inkling-2-Mini は 1 リクエストずつなので質問自体を出さない)。⑤ のキャリブレーションは `--calibrate` (CPU レーン / TP) に加えて drafter 付き config には `--speed-calibration` (DSpark / MTP のあり/なし比較) を別 step で逐次実行する (GLM ~10-15 分 / DS4 ~35-70 分)。**Hy4-Flash は `--calibrate` が no-op** (エンジンが起動ごとにこの PC へ CPU レーン / expert プールを合わせる) なので calibrate step は積まず、MTP ブロックと DFly2 の両方が pack に入る 1 GPU 構成は A/B 計測 (`speed_calibration_hy4`)、2-bit サイズ (Maya-XS / -S) は CPU レーンの 4-bit コピー計測 (`q4x_calibration`) だけを ⑤ で行う (数分〜。Tencent Q4_K_M は計測対象なし)。**Inkling-2-Mini (ik2、v1.1.72+・実験的プレビュー)** — NVIDIA V100 / RTX 20 以降の 8 GB+ カード (Linux / Windows。**v1.1.74 で Windows + NVIDIA 対応・NVIDIA 2 枚まで** (Linux のみ。エキスパート分割: 大きいカードが密重みとキャッシュ、2 枚目が残りのエキスパート。launcher は `max_gpus=2` で 3 枚以上を拒否)。VRAM に全エキスパートが収まらないカードは offload パス = 使用頻度の高いエキスパートの VRAM tier + 残りの pinned RAM。AMD は RDNA 3 / 3.5 / 4 の 24 GB+・Linux・1 枚)。コンテキストは `ik2_fit.CONTEXTS` (**v1.1.74 で trained 1M まで**。VRAM に収まらないキャッシュは KV streaming で RAM に置く)、推奨は全エキスパートが VRAM に収まる最大 (`recommended_context`・262144 止まり)。drafter は純正既定 `--drafting auto` のままセットアップで取得し、**計測はエンジンが初回起動時に 1 回だけ行う** (~1 分・最初の回答の前。セットアップ中の GPU 独占計測では無いので ② の `--drafting off` 方針の例外) — ⑤ の `--speed-calibration` は計測記録 (`data/ik2-drafting.txt`) を消して次回起動時の再計測を促す。`--calibrate` は no-op (調整対象なし) なので calibrate step は積まない。`--parallel` はセットアップ / 起動 CLI 非対応のまま (純正 `check_parallel`。v1.1.74 のエンジン同時回答数はダッシュボード Models ページの「Answers at once」が config に書く — launcher の ③ は並列数の質問を出さない)。KV は `IK2_KV` env (エンジン固有) で `--kv` 編集不可。手動派は `cd module/maya && ./maya.sh` も従来どおり可 (対話的・初回のみ)。セットアップ済みなら GUI からの起動は対話なしで最新 (または `--config` で選んだ) `maya-<model>.json` を立てます。検出は `module/maya` を cwd にして `serve.server` を実 import (依存は遅延 import なので GUI .venv でも通るが、setup 済みなら `module/maya/.venv` が最優先で選ばれる)。モデル・コンテキスト長などの本体設定は `maya-<model>.json` の `args` / `env` に入るため、GUI からは起動フラグ (config 選択 / GPU / サーバー) だけを出す
  - **Basalt** (Strata 系フォーク / Blackwell sm_120 向け MoE エンジン・Qwen3.8-Flash-Next / DeepSeek-V4.1-Flash / Qwen4-35B-A3B / Qwen3.8-27B / Qwen3.6-35B-A3B / Hy4-flash / Inkling-2-Mini / ERNIE-5.5-Flash / Gemma-4 / GLM-5.3-Flash / Mistral 5 Nano / Muse Glimmer 1.5 等): WebUI の **セットアップタブ (📦)** でシェルを介さずインストールできます (submodule 取得済みの環境なら clone はスキップ)。`.venv` 作成 → `uv sync --locked --inexact` (Basalt v0.8+ は Python 依存が `pyproject.toml` + `uv.lock` に移り `requirements.txt` は廃止。uv が無い環境では `pyproject.toml` の dependencies を pip で直接入れる / 0.7 以前の checkout は従来どおり `-r requirements.txt`) → **cmake でネイティブエンジンビルド** (`build/` 構成 + `--parallel` ビルド → `bin/basalt`。新規 `build/` は ninja があれば `-G Ninja`、上流の `python_env` ターゲットは install step と二重になるので `-DBASALT_PYTHON_ENV=OFF`) → `serve.server` の import + `bin/basalt` 実在の確認までをランチャーが実行します (FreeToken 系と同じログ・進捗・中断つき。**CMake 3.24+ / GCC 13+ / CUDA 13 が必要**で、欠けている場合はその理由がジョブログに出ます。nvcc が PATH に無い環境 (systemd / デスクトップ起動の launcher 等) でも `/usr/local/cuda*` や `CUDACXX` / `CUDA_HOME` から解決して `-DCMAKE_CUDA_COMPILER=` で cmake に明示するため、`.bashrc` の CUDA PATH 設定に依存しません)。起動入口はビルド済み `bin/basalt serve` (ラッパが `module/basalt/.venv` を選んで `serve/server.py` を `--engine-bin` 付きで exec するため、Python 側は setup 不要な Strata と違い `.venv` が検出条件)。モデル・コンテキスト長などの本体設定は `basalt_config.json` の `models` / `engine` に入るため、GUI からは `--model` / `--config` とサーバー起動フラグ (--host / --port / --api-key / --gpu / --max-running など) だけを出す。**`--kv-pool` は v0.10 で `on|full|N` (N = トークン数: 300000・300k・1M) の値フラグになった**ため編集画面の項目に出す (既定送信 OFF・空 = 上流既定の on)。旧 on/off 時代の off は Hy4-flash / DeepSeek-V4.1-Flash が起動時に拒否し 1 スロットでも全モデルが拒否していたため (2026-12-07 実測)、旧プロファイルに残った真偽値 / `0`・`1` / off は生成 JSON に書かず黙って落とす。1 系列専用の家系 (GLM-5.3-Flash / Mistral 5 Nano) は `--max-running` を持たずエンジンが拒否するので、`max-running` / `kv-pool` は生成 JSON にも CLI にも出さない。`--gpu-mode` は v0.10 の `pool` (サーバーが GPU ごとに 1 レプリカを起動して振り分け、`--pool-spread` で負荷優先) も選べる。手書きの `basalt_config.json` を `--config` で指す運用は従来どおり可能 (生成物を指さない config はランチャーが触らない)。pack は huggingface.co/jesdga (+ ERNIE は florian862-art) の各モデル別リポジトリをセットアップタブ ② と初回ウィザードの対応モデル一覧から取得可 (一覧から選ぶと既定 pack 1 ファイルだけを `allow_patterns` で落とす — Qwen の repo は全 57 files / 約 1 TB あるため。別 pack を使うときは ② の「ファイル絞り込み」にファイル名を入れる)。GLM-5.3-Flash は公開 pack が無く `tools/convert/convert.py` で GGUF / チェックポイントから変換するため一覧外 (repo id 手入力 + ファイル絞り込みで選ぶ)。`.basalt` pack は HF キャッシュスキャンで重量物として認識され (`/api/hf-models` の `basalt` 一覧)、ウィザードの「ダウンロード済みのモデルを使う」や編集画面の HF ピッカーから pack ファイルを直接選べます (一覧は選択中バックエンドが読める形だけを表示: basalt=.basalt / llama.cpp=gguf / 他=重量物 DIR)。ウィザードはダウンロード結果 (スナップショット DIR) を既定 pack ファイルへ自動解決します。**ビジョン (画像入力) は生成 JSON に `vision: dynamic` を既定で焼く** (basalt 本体の既定は off で、そのままだと画像リクエストは「started without image input」エラーになる)。ウィザードの稼働設定と プロファイルのビジョン欄で off / cpu / GPU番号に変更可。なお他マシン (スマホ等) からのリクエストは既定で data: URL のみ通るため、URL やファイル名で渡すときは `--image-url-host` / `--image-dir` で許可して使う。手動派は `module/basalt` で `cmake --workflow --preset release` (v0.8+: CMake 3.30+ / Ninja。`bin/` 一式と `.venv` (uv sync) をまとめて作る) または `uv sync && cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=all && cmake --build build` (`-DBASALT_MODELS` は 0.6〜0.7 では必須 — Basalt 0.6.0 の breaking change #731 で、無いと configure が `BASALT_MODELS is not set` と出して止まる。v0.10 では省略時も all。`all` は後から増えたモデルも追う。特定の家系だけ建てるなら `qwen4exp;hy4flash` のような id のセミコロン一覧)。セットアップ完了時には `module/basalt/basalt_config.json` (v2) の雛形も既存が無ければ作成します。**Basalt は設定 JSON 駆動 (JSON 主体モード)** — `--config` が生成 JSON (`data/launch/basalt-<id>.json`) に繋がっている間、編集画面は他のパラメータ項目を隠して **JSON の表示・編集だけ**を出します (二重の正を作らないため。「接続」に残るのは host / port のみ — `--config` でも CLI が運ぶ)。JSON を直接「保存」するとサーバーがそれをディスクへ書き、**models / engine の値をフォームの values へ逆写し**します (解除した瞬間に古いフォーム値で起動し直す事故を防ぐ。2026-12-07 報告: JSON を直しても編集保存で元に戻る → 手編集の印 (`config_manual`) を置いてフォーム値の自動再生成だけ止める。以降の「保存」でも JSON は壊れない)。フォーム値からの作り直しは「フォーム値で作り直す」で明示したときだけ (保存のたびに黙って作り直す運用はやめました)。**「解除 (JSON を使わない・全項目モードへ)」** は FreeToken fork と同じ作法で `on.config=false` が `--config` 自体を外し、全項目が再び CLI フラグとして飛ぶようになります (JSON ファイル自体は残り、「フォーム値から basalt_config.json を作り直す」で再接続)。`--config` があるときは models / engine は JSON が正として `--model` / `--gpu` / `--max-running` / `--max-context` / `--kv` などのモデル項目を argv に送りません (basalt は `--config` と CLI のエンジン指定を併用できないため)。`--config` が無い運用 (解除後 / 未作成) でも `--ple-io` / `--stall-seconds` は CLI から送ります — serve は未知の CLI 語をそのままエンジンへ渡すため (`serve/config.py` の `split_engine_extras` → engine words)、純エンジンフラグも `--config` 無しで届きます (0.7.1 実測)。2026-12-07 の「unrecognized で exit 2」は再現せず、これを送らない実装のまま PLE 配置がエンジン既定の `direct` に戻り、Qwen4-35B-A3B の 196K プロンプトが layer 1 (PLE 層) で 60 秒 stall した実測があります (2026-12-12: 4 KiB ランダム読み 256 スレッドが state D)。モデルの無い mock プロファイルには送りません (serve が `engine flags need --model` で拒否するため)。初回ウィザードの稼働設定ステップでも **コンテキスト長 / KV キャッシュ形式 / 並列スロット数 (1-64, `--max-running`)** を選べます (KV 形式の選択肢は ② で選んだモデルの家系が受け付けるものだけに出し分けます — `--kv` の受け入れ値は家系ごとに違い、Hy4-flash / Gemma-4 = fp16 / fp8、DeepSeek-V4.1 / ERNIE-5.5 = fp8 / fp16、Qwen3.8-Flash-Next / Qwen4-35B-A3B = fp16 / int8 / q4_0 / nvfp4 / k8v4 / k8v5、Qwen3.8-27B / Qwen3.6-35B-A3B = fp16 / int8 / nvfp4 / k8v5、Inkling-2-Mini = fp16 / fp8 / int8 / nvfp4 で、不正値はエンジンが起動を拒否します。コンテキスト長も同じ理由で学習長 (Qwen3.8-27B / Qwen3.6-35B-A3B / Gemma-4 は 262144) を超える選択肢を出しません) (2 枚以上の GPU を指すときは **複数 GPU の共有方式 (`--gpu-mode`: peer / split)** も聞きます。1 枚のときは書きません — エンジンは 1 枚 + gpu-mode を拒否するため。**既定は単一カード (GPU 0)** で、全カード / カード一覧は明示選択です — v0.7.0 は `gpu: auto` を拒否し、Qwen4-35B-A3B のように全層をメインカードが持つ家系は peer 2 枚で「GPU 1 ... would hold nothing: the main card holds every expert; use gpu 0」と exit 1 になるため (2026-12-07 報告: セットアップで作成しても起動できない)。gpu-mode の選択肢も家系別に出し分けます — `BS_GPU_MODE` 表が受け入れを保持し (GLM-5.2B は split 非対応、Qwen4-35B-A3B peer は 4 枚まで etc)、範囲外はエンジンが起動を拒否します)。**長プロンプトの stall 対策として PLE 配置 (`--ple-io`: ram のみ) と無進捗停止秒 (`--stall-seconds`) を編集でき、③ は PLE 表を搭載する家系だけ質問します** — 既定の `--ple-io direct` は pack を 4 KiB ランダム読みで行単位に読むため、長プロンプトの PLE / Engram 層で SSD 待ちが重なって既定 60 秒の stall 停止 (`no progress for 60 s ... --stall-seconds`) を招く実測がある (2026-12-07、Hy4-flash 278K prompt・expert homes `file 0` の層 1 / 11 / 21 で各 60 s 停止、disk は NVMe で 4K ランダム 5.7 万 IOPS 出ていてもPLE層で 256 スレッドが state D)。③ は RAM に表分 + 64 GiB の空きが有る環境だけ `ram` (Hy4-flash 約59GiB / Qwen3.8-Flash-Next 約48GiB / Qwen4-35B-A3B 約19GiB を起動時に確保し、expert 階層がその分縮む) を推奨し、表を持たない家系 (Inkling-2-Mini / Gemma 4 / ERNIE 5.5 / Qwen3.8-27B / Qwen3.6 / GLM — `--ple-io` を parse しない) には質問自体を出さない (渡すとエンジンが起動を拒否する)。**`--ple-io direct` はランチャーが選ばせません** — 表 + 64GiB の余白が RAM に載る PC では PLE 表を持つ家系(Hy4-flash 59GiB / Qwen3.8-Flash-Next 48GiB / Qwen4-35B-A3B 19GiB) に `ram` を強制し、ウィザードの選択肢からも SSD を外します (direct は 4 KiB ランダム O_DIRECT を DirectFile 既定 256 スレッドで発行し、196K プロンプトで 60 秒 stall してエンジンが落ちた実測 — 2026-12-12 Qwen4-35B-A3B)。設定 JSON 主体でも CLI の `--ple-io ram` が後勝ちで効きます。載らない PC では従来どおり direct のままです。両項目とも生成 JSON の `engine` に焼く (サーバー CLI に無い純エンジンフラグのため `models` / `server` だと純正パーサが拒否する)。DeepSeek-V4.1-Flash は `--ple-io` を受け付けるが表サイズの出典が無く、③ では聞かない (編集画面で設定可)。**Basalt はキャリブレーション非対応**です (ウィザードの調整ステップは自動でスキップし、ダッシュボードの 🎯 にも出ません)

  - **llm-server** (Rust Core + C/CUDA Kernels の次世代 LLM 推論エンジン / OpenAI・Anthropic 互換 + SSE): WebUI の **セットアップタブ (📦)** でシェルを介さず `cargo build --release -p server` (`nvcc` が見つかれば自動で `--features cuda` 付き) によるビルドから動作確認まで実行できます (Python `.venv` 不要)。GGUF v3 (Llama / Qwen2・3・4 / Mistral / MoE 等、分割シャード対応) と Basalt `.basalt` v2 パック (Hy4-flash) の両方を単一バイナリ (`module/llm-server/target/release/llm-server`) で起動でき、セットアップウィザード / モデル管理タブから公式・検証済みリポジトリ (`unsloth/Qwen4-35B-A3B-GGUF` 等や `jesdga/Hy4-flash-Basalt`) のダウンロード、プロファイル作成 (`.basalt` 選択時は `--host-experts` と存在すれば `--expert-profile` を自動付与)、サーバー起動まで一貫して操作できます。手動ビルドは `cd module/llm-server && cargo build --release -p server --features cuda`。**DeepSeek-V4.1-Flash-1214 対応計画** (公式・定番の安定 = `jesdga` `.basalt` / `unsloth` GGUF、速度・精度 = `Xylolabs` `.basalt` / `AtomicChat` GGUF の 4 作者体制および段階的実装ロードマップ) は [docs/deepseek-v4.1-flash-1214.md](docs/deepseek-v4.1-flash-1214.md) を参照してください

```bash
cd module/llama.cpp && cmake -B build -DGGML_CUDA=ON && cmake --build build -j
cd module/strata && ./setup.sh          # 手動版のモデル設定 + strata-<model>.json (対話的)。.venv + 依存 + エンジンは 📦 タブ、モデル設定はセットアップ画面 ② でも完結
cd module/maya && ./maya.sh             # 手動版の一体セットアップ (対話的・初回のみ)。.venv + 依存 + llama.cpp は 📦 タブ、エンジンビルド + モデル設定はセットアップ画面 ② でも完結
cd module/basalt && uv sync \
  && cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBASALT_MODELS=all && cmake --build build   # .venv (pyproject.toml + uv.lock、v0.8+ で requirements.txt 廃止) + bin/basalt (セットアップタブでも可。cmake --workflow --preset release でも同じ)。-DBASALT_MODELS は all か model id のセミコロン一覧 (qwen4exp;hy4flash など)。nvcc が PATH に無い環境は -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc を足す
```

## systemctl に登録 (常駐運用)

`uv run llm-launcher` を**ユーザーサービス**として登録できます (sudo 不要)。

```bash
scripts/systemd-install.sh              # インストール + 自動起動登録 + 起動
scripts/systemd-install.sh --port 8100  # 待ち受けホスト / ポートを変える場合
scripts/systemd-install.sh --uninstall  # 停止 + 登録解除 + ユニット削除
```

- 管理コマンド: `systemctl --user status llm-launcher` / `{start,stop,restart}`、ログ: `journalctl --user -u llm-launcher -f`
- OS 起動時 (ログイン前) に立ち上げるには Linger が必要です。未設定なら `sudo loginctl enable-linger $USER` を一度だけ実行
- ユーザーマネージャーの PATH に `~/.local/bin` は含まれないため、ユニットには uv の絶対パス (`~/.local/bin/uv`) を埋め込みます
- **プロキシは `~/.bashrc` から自動で引き継ぎます** — systemd サービスは (.bashrc を読まないため) インストール時に `scripts/proxy-env-from-bashrc.sh` で `export HTTP(S)_PROXY` / `ALL_PROXY` / `NO_PROXY` を抽出し、`~/.config/llm-launcher/env` (EnvironmentFile) に書き出してユニットに接続する。セットアップタブの `git` / `uv` / `pip` / HF ダウンロードがログインシェルと同じプロキシで走り、ジョブログ先頭に使用中プロキシ (伏せ字付き) が印字される。`.bashrc` を変えたらインストーラ再実行 (または env ファイル直接編集 → restart)。`$VAR` 展開入りの値は EnvironmentFile では展開されないため警告してスキップされます。**さらに launcher 起動時にも、プロセス環境にプロキシが無い場合は `~/.profile` / `~/.bash_profile` / `~/.bashrc` の export 行から補完します** (後のファイルが勝つ。明示 env / EnvironmentFile が常に優先)。古いユニット (抽出機能より前にインストール) / インストーラ再実行なしの restart / `.bashrc` の後からの変更でも、アップデート時のモジュールインストールがダイレクト接続に落ちません (2026-11-18 修正)。補完したキーは起動ログの `shell env:` 行とジョブログのプロキシ行に出所付きで表示されます
- **モデル置き場も同じくシェル設定から補完します** — `FREETOKEN_DATA_DIR` (FreeToken fork の `Freetoken-data`) / `HF_HOME` / `HF_HUB_CACHE` がプロセス環境に無いとき、起動時に `~/.bashrc` 等から補完します。いずれも未設定なら launcher は `data/` 配下 (`data/Freetoken-data` / `data/hf`) を既定の置き場として使います。端末でこれらを export して `setup.sh` / HF CLI でモデルを置いたのに、サービス運用の launcher が既定の置き場をスキャンして「モデルがあるのにダウンロード済みモデルが見つからない」になる問題への対処です (2026-11-18 修正)。ウィザードの済みモデル一覧が空のときは **探索先 (HF キャッシュ / データフォルダ) を画面に表示**するので、置き場のズレに気づけます。`.bashrc` を変えたら launcher を再起動してください
- **HF キャッシュのスキャンは「重みのある snapshot」を選びます** — 稼働中プロファイルが `.cache` からロードできているのに済みモデル一覧に出ない問題 (2026-11-18 報告) への対処。従来は `refs/main` (または mtime 最新) の snapshot だけを見ていたため、その snapshot が空 / config だけだと重みのある別 rev が無視されていました。今は全 snapshot を評価して重みのあるものを選び (`refs/main` が重みありならそれを優先)、重みが 1 階層下のサブフォルダにある場合 (GGUF / シャードディレクトリ) も検出し、hf 2.x の共有 blob (symlink) も辿ります。さらに **プロファイルが実際に参照しているキャッシュ配下のモデルは、`models--*` / `snapshots` 規約から外れた置き場 (local_dir 配置等) でも一覧に出します** (`/api/hf-models` の保険エントリ。起動 JSON の `--model-path` 参照も解決)
- **`systemctl --user` で restart / stop しても稼働中のバックエンドサーバーは巻き添えになりません** (ユニットは `KillMode=process`。本体再起動後は生存サーバーを「引き継ぎ」として再検出)。サーバーごと停止するには先に UI から停止してください
- `uv run` は起動時に `.venv` を `uv.lock` と同期するため、`git pull` 後の restart で依存更新も反映されます
- OOM 対策モード 1 (sudoers ヘルパー) はこのサービスからも有効です (起動ログに `oom-guard:` が出ます)。モード 2 (`sudo scripts/oom-protect-install.sh --systemd`) はシステム側に**同名**の別ユニット (`/etc/systemd/system/llm-launcher.service`, venv python 実行・ポート 8088) を作るため、併用すると二重起動になります。切り替えるときは `systemctl --user disable --now llm-launcher` してから

## 使い方 (Web UI)

| タブ | できること |
| --- | --- |
| 🏠 ホーム | **現在の状況を確認できるダッシュボード (既定タブ)**。異常終了 / 未検出バックエンドの警告、タイル状サマリー (稼働サーバー / プロファイル数 / バックエンド検出 / GPU平均使用率 / 異常終了履歴 / ホスト稼働時間)、ホスト情報、リソース使用率バー (メモリ / スワップ / ディスク / CPU負荷 + **`llm-server` 稼働時の Host RAM 割り当て内訳と 3 層 MoE 配置 (VRAM / RAM / SSD)・ヒット率**)、GPU別メーター (使用率・VRAM・温度・消費電力 + **FreeToken / `llm-server` 稼働時の GPU 別 VRAM 割り当て積み上げバー (`重み` / `KV` / `SWA` / `ドラフタ` / `MoE` / `GDN` / `オーバーヘッド` / `その他` / `空き`、2 GPU Compute Peer 対応)**)、**プレフィル・デコード速度グラフ (全バックエンド対応: 稼働中サーバーの直近 60 秒のデコード速度とプレフィル速度の 2 軸グラフを 1 秒毎に描画。`llm-server` / Strata / Basalt / FreeToken / llama.cpp (`--slots`) はスロット毎の内訳テーブル付き。vLLM / SGLang (`--enable-metrics`) / FreeToken 旧エンジンは合算のみ)**、**平均アクティブ数 (1 日窓: リセット時刻 (既定 00:00、変更可) 起点のアクティブ本数を 1 分バケットでグラフ化し、窓平均を破線、ピーク (1 分平均の最大) を点と数値で表示。今すぐリセットボタンあり。launcher が背景で収集するのでダッシュボードを閉じていても蓄積され、再起動を跨ぐ)**、稼働中サーバーのクイック停止、バックエンド状態、最近のセッション (行タップで該当セッションのタブへ移動)。`/api/system` を 4 秒間隔で自動更新。**自動更新は必要なオブジェクトにだけ適用 (2026-11-24)**: ポーリングは構造シグネチャ (`stateSig`: uptime 等の毎秒動く値を除外) が変わったときだけ構造更新を配り、変わらなければ時間駆動のライブ欄 (`tickLive`: 稼働時間 / タブバッジ) だけを進める。一覧は行単位 (`patchRows` + `data-row`) で変わった行だけ組み直し、1 台の状態変化が他のカードのホバー / 選択 / ログスクロールを巻き込まない。実行中ジョブのカードも完了後はキャッシュで書き換えをスキップ (ライブは実行中だけ)。さらに「中身が変わらなければ DOM を触らない / 入力フォーカス・IME 変換・マウス押下・テキスト選択・有限アニメーション進行中の箱は組み直しを後回し / 未保存のフォーム編集はサーバー値で巻き戻さない」が全画面共通のガード (`core.js` の `setHtml` / `setOptions` / `formDirty` / `uiBusyIn`、回帰テスト `tests/test_render_guards.py` / `tests/test_bench_scroll_keep.py`)。**ホールド中もライブ欄は止まらない**: 実行中カード (コーディング / ベンチ / キャリブ / セットアップ) は骨格が同じなら `data-f` フック (経過 / カウンタ / メーター / 段チップ) だけ in-place で進め、全体組み直しは骨格変更時だけ。一覧のホールドは操作中の「行だけ」に限定し、他の行は更新続行。ホームのチャートはスロット表と別容器、OOM カードも判定文 / メーターを tick。カード内を選択して読んでいる最中に経過 0s のまま凍結する事故 (2026-11-24 報告) の修正。メーター / GPU など構造が変わらない数値は in-place 更新で width トランジションを生かし、リセット時刻 input は 1 秒毎のチャート更新と別容器。開いているドロップダウンは閉じるまで選択肢を組み直さない |
| 🚀 起動 | 起動サーバーの選択画面。プロファイルカードをタップでスタート / 停止。バックエンド別フィルタ、稼働中サマリー付き |
| 🖥️ 稼働中 | **起動中のサーバーだけを扱う操作画面**。ステータス (稼働中 / 起動中 = API 応答待ち / 停止中)、PID・稼働時間・API URL・OOM 保護状態、停止 / 再起動、ライブログ表示 (追従・自動スクロール)、プレイグラウンド / ベンチへの導線。終了した起動は表示されません。Strata 系は停止時にエンジンの子プロセスがピン留め arena (数十 GiB) を解放し切るまで「停止中」のまま待ち (上限 `LLM_LAUNCHER_STOP_DRAIN_S`、既定 240s)、解放中のエンジンが残る間の再起動はメモリガードが拒否します (OS 過コミット凍結の防止)。サイドバーに起動中の件数バッジを表示 |
| 🕘 セッション履歴 | **終了した起動 (履歴) を探す画面**。行一覧で開始→終了時刻・稼働時間・終了コード・PID・バックエンドを表示し、検索 (プロファイル / バックエンド) と状態フィルタ (すべて / 異常終了 / 終了 / 切断記録、件数付き) で絞り込み。行タップでログ展開 (追従・DL・コピー)、`▶ 再実行` で元プロファイルを起動、削除が可能。件数は上限なく `さらに表示` で30件ずつ展開でき、サイドバーに異常終了件数のバッジを表示 |
| 🧪 プレイグラウンド | **起動中のサーバーと直接チャットできる Playground**。サーバー / モデル選択 (`/v1/models`)、システムプロンプト、temperature / top_p / max_tokens、SSE ストリーム描画 (思考内容 = reasoning の折りたたみ表示、所要時間 / first token 遅延 (TTFT) / **生成速度 tok/s をストリーミング中にリアルタイム表示** / トークン数 (prompt→completion) の統計)、Enter 送信 / Shift+Enter 改行 / Stop ボタンで中断、会話はブラウザ (localStorage・サーバー毎) に自動保存。コードフェンスのシンタックス風表示とコピーボタン付き。稼働中サーバーのカード / ホーム / 稼働中画面の 🧪 ボタンからも入室可 |
| 📊 ベンチマーク | **作成済みプロファイルのサーバーを直接計測する組み込みベンチ**。**「コーディングベンチ」タブはこのタブに統合済み** — 画面上部の「速度ベンチ / コーディングベンチ」モード切替で行き来します (旧 `#/coding` URL は自動で転送。モード選択は記憶)。対象プロファイルを選択 (未起動なら自動起動、完了後の自動停止も可) し、**ページ内 3 タブに機能を分離** — 「実行」= 条件設定と開始・ライブ表示 / 「履歴・管理」= 結果の一覧と再実行・JSON 保存・削除・一括クリア / 「結果・比較」= 実行を選んでの詳細表示と複数件のグラフ比較 (タブ選択は記憶)。並列度リスト (例 `1,8,32`) を各 1 ステージとして逐次実行。リクエスト数 / prompt 語数 / max_tokens / temperature / エンドポイント (chat・completions) / stream / warmup を設定でき、**デコード長プリセット (最短 = max_tokens 8 / カスタム / 最長 = 8192 + min_tokens 8192 + EOS 無視)** で「短いデコード」「長いデコード」を切り替えられます (`min_tokens` / `ignore_eos` を解釈しないサーバーでは 400 になることがあるため、その場合はカスタムで `min_tokens=0` に)。**ベンチプロファイル** (起動プロファイル + 送信方式 + 並列度 + デコード長などの設定一式) に名前を付けて **保存 / 更新 / 削除** でき、次回は選択するだけで同じ条件を再現できます (サーバー側 `data/bench_profiles.json`)。プロンプトはリクエスト毎に重複しないランダム文章で prefix cache を抑制。ステージごとに **decode tok/s (主指標・太字)・出力 tok/s・合計 tok/s・req/s・TTFT (avg/p99)・遅延分布 (p50/p99)** を算出し、実行中のライブ行・段チップ・履歴 peak・比較の既定値は **decode tok/s** (最初の完了リクエスト以降、確定値の平均へ収束。完了 0 件のうちは「出力 … (decode は最初の完了から)」と正直に表示)。各ステージ中は **1 秒刻みの経時記録** (その秒に生成されたトークン/s 合算 = ストリーム到着を即时計測 / 累積 tok/s / インフライト数) を積み、実行中は折れ線チャートでライブ表示、完了後は履歴に残します (多すぎるポイントは自動間引き、保存量にも上限)。さらにリクエスト単位の **フェーズ・タイムライン (送信 → 待ち → デコード → 確定)** を記録し、実行中はリクエストごとのスイムレーン (ガント風 SVG) でライブ表示 — 行の重なりが同時実走、行ホバーで内訳。結果詳細 (結果・比較タブ) でも段ごとに見られる。**各リクエストのデコード出力 (実際に生成されたテキスト) も結果から確認でき**、行をクリックで展開 / コピー可能。長い出力は先頭 + 末尾を保存 (中略・全文字数は記録) し、**finish_reason を「自然停止 (EOS/stop)」/「長さ上限 (max_tokens)」のバッジで明示** — 「デコードが長い = 出力が止まらない不具合か?」を結果だけで判断できます (EOS 無視 ON の実行が長さ上限で終わるのは想定どおり。実行フォームにも EOS 無視 ON の注意書きが出ます)。「待ち」の意味はサーバーの情報量で自動で精密化する: **strata 系サーバー (JSON の `/metrics` を公開) では段完了後に自動突合して、実測の待ち枠を 送信(青) / キュー待ち(紫 = 他の生成に押されて待った時間) / プレフィル(琥珀 = サーバー報告の prompt_ms) に分割表示**、内訳を公開しないサーバーでは「待ち = 送信→最初のトークン (キュー積み込み+プレフィル+配送込み)」と明記した琥珀一枚で正直に表示する。履歴は `data/bench.json` に最大 50 件保存され、結果テーブル展開 / 設定の再読込 / JSON エクスポート / 削除 / **履歴の一括クリア** / 中断が可能。**結果・比較タブで最大 6 件を選択して比較でき**、並列度 × 指標 (decode tok/s (既定)・出力 tok/s・req/s・TTFT・遅延 p99・最大停止…) の比較表 (基準実行との Δ 付き) と、**並列度特性カーブ (decode 優先) / 経時カーブの重ね描きチャート / フェーズ比較バー (送信・キュー待ち・プレフィル・デコードの平均秒を共通スケールで積み上げ、実行間の待ち時間の内訳比較が可能)** (SVG、追加依存なし) を見られます。送信方式は **インタリーブ (stagger)** に切り替え可能 — 各本が独立ストリームとして「前の本がデコード中に」固定間隔 (gap_s 秒) で次のプロンプトを送り込み、パラレル推論の干渉 (後着の最初のトークン待ち = 他のプレフィルに押された分込み / 走行中のデコードの停止) を直接計測する。停止区間はスイムレーンに赤で重畳され、フェーズ比較バーではデコード待ちを赤セグメントとして切り出し、実行間比較できる (デコードの緑 + 停止の赤 = 丸ごとのデコード秒)。結果テーブルは補助列 (req/s・合計 tok/s・遅延 p50) を折りたため、先頭列固定の横スクロールで読みやすい。JS/CSS は `Cache-Control: no-cache` + ETag 再検証で配信するので、更新後は通常リロードだけで確実に新 UI になる。トークン数は API の `usage` 優先、非対応サーバーは文字数推定 (結果テーブルに注記)。同時実走は 1 件 (GPU 計測の互干渉防止)。追加依存なしの標準ライブラリのみで動作 |
| ✏️ コーディングベンチ (ベンチマークタブ内) | **pi ハーネス ([earendil-works/pi](https://github.com/earendil-works/pi)) にプロファイルのサーバーでバックエンド / フロントエンドを作らせる agentic コーディングベンチ** (ベンチマークタブの「コーディングベンチ」モード)。① モデルを起動するプロファイルを選択 (未起動なら自動起動・完了後停止も可)、② スキル群フォルダを選択、③ AGENTS.md を選択、④ バックエンド / フロントエンド作成プロンプトを入力 — **②③④ はデフォルトを自動生成** (`data/coding/defaults/` にスキル 3 種・AGENTS.md・プロンプト。無いときだけ生成し編集は上書きしない)。「既定に戻す」でいつでも復帰。**pi はサンドボックス内で実行** (bubblewrap / Docker を自動選択。書き込みは実行ディレクトリ `data/coding/runs/<id>/` のみ・スキルフォルダは読み取り専用・本物の HOME や認証情報には触れない・launcher 終了で道連れ。ネットワークは 127.0.0.1 のモデルサーバーへ届くよう共有)。pi 未導入なら画面の「pi をインストール」ボタンで `npm install -g --ignore-scripts @earendil-works/pi-coding-agent` を実行 (Node.js 22.19+ が必要)。実行は **backend プロンプト → frontend プロンプトの 2 フェーズ** (同じ pi セッションを継続するのでフロントはバックエンドの API を把握した状態で作る)。進捗はライブ表示 (フェーズチップ・ターン数・ツール呼び出し数・トークン数・経過時間・pi の最新発言・ライブログ)。**生成中の本文 / 思考・ツール引数・成否は SSE で逐次配信**され (1 トークン単位で追記描画、切断時は自動再接続。非対応環境は 2.5 秒ポーリングにフォールバック)、**実行中カードと履歴の「出力」はハーネス GUI 風のタイムライン** (ユーザー依頼 → アシスタントの思考 / 本文 → ツールカード (引数 + 実行結果 + 成否 + 所要秒) → 再試行) で表示します。**履歴の「出力」ボタンからモデルが実際に出力したトークン内容 (text / thinking / ツール引数) を閲覧**でき (backend / frontend 切替・コピー・実行中は自動更新)、pi には **DeepSeek Harness 風のファイルツール** (行番号付き read / リテラル置換 edit / write / grep / glob + bash) を持たせています。**履歴タブから 2 件選んで「ビューアー」で 1 画面に 2 つの実装を並べて確認**できる — 各ペインで生成アプリを「起動」するとサンドボックス内で `backend/server.py` を実行 (PORT 環境変数でポート渡し) し、iframe は launcher 同一オリジン中継 (`/api/coding/runs/<id>/proxy/…`) なので **LAN のスマホからもそのまま見える**。バックエンドが無い実装は `frontend/` を静的配信。ファイル一覧 → コード表示の切り替え、A/B 入替、プレビュー再読込付き。履歴は `data/coding.json` (最大 50 件) + 実装ファイルは `data/coding/runs/`。再実行 (設定をフォームに読み込み)・削除 (実装ファイルも削除)・一括クリア・中断 (プロセスグループごと停止)。同時実走は 1 件で **ベンチマーク / キャリブレーションと相互排他** (同じ GPU)。**対象は「外部 API (OpenAI 互換)」も選択可** — Base URL + API キー + モデル名でクラウド等の API で実行 (キーはマスク保存・実行後破棄、GPU ロック不要)。**「AI評価」タブ** では完了済み 2 実行のメトリクス + 実装ファイルを judge モデル (ローカル / 外部 API) に渡して **6 軸 0-100 スコア・欠陥・総合判定** の定量診断を得て、履歴として保存・閲覧できます。権限キーは `bench` と同じ。詳細は [コーディングベンチ](#コーディングベンチ-pi-ハーネス) |
| 🎯 キャリブレーション | **Maya / Strata の「この PC 向け調整」を 1 ボタンで実行**。起動画面の各カード・プロファイル画面・稼働中画面の `🎯 キャリブ` ボタンからも直行できます。Maya は `maya.sh --calibrate --no-start --config <maya-<model>.json>` → drafter 付き config (DS4 / MM3 / Qwen / GLM の DFlash2 / Hy4-Flash の MTP vs DFly2 A/B + 2-bit サイズの q4x コピー計測) には `--speed-calibration --no-start` を別 step で逐次実行 (純正は `--calibrate --no-start` が `--speed-calibration` より先に return 0 するため。**Hy4-Flash は `--calibrate` が no-op — 記録を書かないので calibrate step 自体を積まない**。**Inkling-2-Mini も `--calibrate` は no-op** で、`--drafting auto` の config だけ `--speed-calibration` (計測記録を消して次回起動時のエンジン再計測を促す — 成功の証拠はログの「measured again at the next start」で、config には記録を書かない) を 1 step 実行する。**Strata の Hy4-Flash / Inkling-2-Mini (0.2.19+) は調整不要の家系** (純正 tune が「needs no tuning」で拒否 — エンジンが起動ごとに速度とメモリ配置を自動で決める) なので、⑤ はジョブを起こす前に理由付きで断る。**drafter の速度計測はセットアップ ② では行わず (--drafting off)、GPU 独占の計測は全てこの ⑤ に集約** — メモリガード / OOM 保護が効く。⑤ をスキップすると drafter なしで起動)。ダッシュボードを起動せず実測し、結果を config へ書き戻す (GLM 10-15 分 / DeepSeek 系は TP・CPU スレッド + drafter 計測で 35-70 分 / Hy4-Flash はエンジン調整が不要 (起動ごとに自動) で drafter A/B・q4x 計測の数分〜)、Strata は保存 profile の作成 → `engine calibrate --measure --exclusive` → `--review-result` → `--apply-result` (measure 15-30 分 + backup / smoke test 付き適用) を逐次実行します。**FreeToken (fork): `--speculative-algorithm` が `mtp` / `none` なら** MTP ゲートの CLI キャリブレータが無いため、launcher 内でエンジンを実際に再起動しながら MTP ゲート 8 パラメータ (`FREETOKEN_MTP_MIN_P` / `MIN_ACCEPTANCE` / `REJECT_STREAK` / `SKIP_STEPS` / `RESYNC_LAG` / `COLD_START` / `ACCEPT_WINDOW` / `RESUME_AFTER`) — **`mtp` プロファイルでは chain 2 キー (`FREETOKEN_MTP_LOOKUP_CHAIN` / `CHAIN_K`、コピ型プローブを 1 本追加して測定) も** — 座標降下 1 パス (基準 + 候補 ≈ 15-18 セル / 40-60 分) で greedy プローブ実測し、+2% 超の改善だけ採用して勝者を **profile の env (起動 JSON 主体モードでは JSON の env) へ書き戻します** (次起動から有効 / `restart_after` なら即再起動)。tp・コンテキスト長などのユーザビリティ項目は対象外。**dspark (Inkling-2-Mini) のプロファイルは MTP ゲート env の調整対象が無いため、current は基準のみ実測 (起動確認 + 速度 + machine-fit)、auto は DSpark vs none の比較**になります。**ERNIE-5.5-Flash-Preview は投機デコード自体が非対応** (同梱 DSpark ヘッドは未 served・config 時に拒否。`model_type: ernie5_5_moe` で判定) **なので auto は投機 sweep (フェーズ A) をスキップし、none / lookup の比較になります** (投機フラグは立てません)。**`--speculative=lookup` のプロファイルは fork 同梱の `python -m freetoken.calibrate_lookup` を CLI 実行するフロー (Strata と同じ形) に接続**し、`FREETOKEN_LOOKUP_MAX_DRAFT / MIN_MATCH / MIN_CONTEXT / MIN_ACCEPTANCE` を実測します (コピ型プロンプト + コントロール、並行上限の判定込み / full モードで 1〜2 時間)。lookup が基準比 MIN_GAIN を超え、かつ並行上限でも素の batch 推論に勝ったときだけ 4 キーを profile env に書き戻し、負けたときは書き戻さず `applied:false` + note で正直に残ります (レポート JSON と起動スクリプトは `data/calibrations/` に残る)。**起動 JSON 主体モード (Strata 方式)**: FreeToken 系プロファイルの編集画面で「現在のパラメータから起動 JSON を作成」を押すと、`data/launch/` (gitignore 済み) に起動 JSON (`{python, argv, cwd, env, port, model_name}` = fork の calibrate_lookup spec と同一形式) と同名の起動 `.sh` が一組で保存され (freetoken-fork は「モデル名-uuid8」、他は `freetoken-<id>.json`。プロファイル削除時に一組で削除)、起動構成の正になり、フォームはユーザー最小パラメータ (port / api_key / env 上書き) だけが残ります。以降のキャリブレーション書き戻し (MTP/chain・lookup の勝者 env、machine-fit の `--moe-ram-budget`) は**すべてこの JSON に自動記載**され、lookup 校正は JSON 自体を `--config` としてツールに渡します (校正対象 = 起動構成 = 同一ファイル)。JSON は編集画面で表示/編集可 (`GET`/`PUT /api/profiles/{id}/launch-json`)、「解除」で全項目モードへ戻ります。解除後に「現在のパラメータから起動 JSON を作成」で再び JSON 主体へ戻せます — 作成後はエディタを最新プロファイルから組み直して即座に JSON 主体モードへ切り替えます (同一 URL への遷移ではダイアログが開き直されず、古い全項目 draft の保存で config が空へ巻き戻る問題の修正。2026-11-18)。**両経路共通の machine-fit preflight**: 基準セル (sweep) / 各腕 (lookup) のエンジン起動ログに `MoE disk tier: banks X GiB exceed ...` (RAM 逼迫で disk 層発動 = プリフィル overlap 喪失と起動ぶれの原因) を検出した時だけ、単調パラメ `--moe-ram-budget` を **MemTotal − 40 GiB** で profile values (起動 JSON モードでは JSON の argv) に固定します (sweep 対象でなく計算設定 — 余白が足りない箱では auto のまま何もしない)。**FreeToken の校正対象は UI で選べます (🎯 タブとセットアップウィザード ⑤ の同じ問い): single = 「全部測りの 1 本」(auto・既定) / multi = 並列推論 (全並列数の合算 tok/s 優先)** (fork 同梱 `python -m freetoken.calibrate_multi` を CLI 実行 — none / mixed / piped / piped+short-first を**プロファイルの全 `--max-running-requests` で 2 つのレジームプローブ** (decode-only: 全スロット一斉起動の固定回答 / short-interleave: 1024 トークン prompt・回答が 5 秒時間差で到着 = launcher ベンチの形) で実測し、**合算 tok/s の平均が最も高い腕を選択** (基準比 +3% 以上の利得が必要。stall は目的関数ではなく悪化ガード: 16k aggressor 割り込み時の最長トークン間停滞が 0.1s 超悪化したら不採用、各プローブは基準の 95% 下限。staggered wall の tok/s はレポートのみで選択に使わない — aggressor 支配で victim 3 本上限のためプロファイルのバッチを測らない)。spec (mtp/dflash、Inkling-2-Mini は dspark = checkpoint の model_type で自動判定) / MoE (offload/hybrid) も同じスコアで比較し、勝者の並行ノブ一式 (不要なら明示的 0) + spec/MoE フラグを起動構成へ書き戻す ~15-25 分 (spec はツールのスクリプト契約どおり既存フラグを剥がしてから勝者を追記 — 「none が最善」の結論は古い投機フラグを消す)。API で `mode:"current"` を明示した場合だけ現行モードのみの速いデバッグパス): フェーズ A = mtp sweep (`--speculative mtp` 強制・chain 2 キー込み・この時点では適用なし。**Inkling-2-Mini は MTP ヘッドが無いので代わりに dspark (公式 DSpark drafter) を実測** — env 調整ノブは無いため基準のみ。判定はプロファイルの現在の投機値または checkpoint の `model_type: inkling2_loop`。**ERNIE 5.5 はフェーズ A 自体をスキップ** — `ernie5_5_moe` は投機デコードを config 時に拒否するため、起動失敗を待たずに none / lookup 比較へ進む) → フェーズ B = lookup CLI → 決勝トーナメント = none / mtp* (Inkling は dspark*・ERNIE は none / lookup* のみ) / lookup* / lookup-mb* を**共通プローブ** (単流コピ込み + n 並行 = `--max-running-requests`、レーンは時間差到着で prefill/decode 混在を再現) で実測し、**勝者の `--speculative` と env ファミリーを起動構成へまとめて自動記載** (起動 JSON の argv/env、レガシーでは values+env)。判定 = 単流スコア最優、ただし並行上限で 2% 超負ける構成は並行最優へ差し替え (fork ツールの MAX_PARALLEL_LOSS と同哲学)。ツールが sweep しない `FREETOKEN_LOOKUP_MAX_BATCH` (既定 2 = 並行 4 でも 2 本しか draft できない上限) も lookup-mb セルで A/B します。フェーズ A/B の失敗はジョブを落とさずその構成を除外 (MTP ヘッド無しモデルでも完走)。**フェーズ D (マイクロ調整)**: 勝者構成に対し、品質中立の内部ノブ **19 種 24 値**を座標降下で A/B — 転送/all-reduce 系 (`SHM_AR_MAX_KIB` / `DUAL_STREAM_DECODE` / `FETCH_OVERLAP_MIN_ROWS` / `DUAL_GATHER_BPB` / `OVERLAP_GATHER_BPB` / `H2D_BLOCKS_PER_BANK` / `TP_BANK_STAGGER`)、prefill ペーシング/ステージング系 (`PREFILL_DEBT_S` / `ADAPTIVE_CHUNK_TARGET_S` / `PREFILL_STAGING_ROWS` / `PREFILL_AUTO_PROMOTE`)、CPU 実行系 (`CPU_MOE_SPIN` / `LOCKED_FETCH_THREADS`)、hybrid バックエンド系 (`HYBRID_MIN_BS` / `HYBRID_OVERLAP` / `HYBRID_FETCH` / `PREFILL_FETCH_FRACTION`)、モデル固有ヘッド配線 (`MTP_WIRING`、mtp 勝者のときのみ)。**この機材で no-op のノブも意図的に含めます** (様々な PC で 1 回だけ校正するため。no-op セルは差が出ず不採用になるだけ)。採用は単流 +2% 超かつ並行を 2% 超悪化させないものだけ (基準は勝者セル自身のスコアなので追加の基準起動なし)。所要 ~3-4 時間。**マシンレベルのお勧め (校正ジョブの外)**: fork 内蔵の機械帯域プロファイル `ft bench bw --model <snapshot>` は複数 auto ノブ (hybrid fetch split / locked fetch / PCIe gather) の正なので、大きなマージやハード変更の後 (プロファイルは `~/.cache/freetoken/benchbw/<gpu-uuid>.json` に GPU 単位で保存) は再実行して最新化してください。**校正に意図的に含めない項目** (理由付き — いずれも機材依存でなく普遍的な理由): `FREETOKEN_MTP_SAMPLING` / `SAMPLED_GRAPH` (greedy プローブではサンプリング経路を測れない)、`MTP_MAX_STASH_TOKENS` (容量系: draftable 範囲が変わるため超長プロンプトプローブが必要)、`FREETOKEN_FP8_DECODE_LINEAR` / `W8A16_*` / `--moe-skip-minw` (品質トレードオフ — tok/s だけの sweep は必ずこれらを選んでしまうためユーザー判断に留める)、安全マージン系 (`VRAM_START_MARGIN_GIB` / `MOE_HEADROOM_RESERVE_GIB` / `PIN_PROBE_MARGIN_GB` 等 — sweep すると OOM 方向に寄る)、`prefill_decode_interval` / `--moe-prefill-hit-d2d` (argv のフォーム項目。env 側のプリフィルペーシングはフェーズ D でカバー)、KV サイズ/量子化・同時並列数・コンテキスト長・tp (ユーザー固定パラメータ)。計測中は fork 側の レイテンシ・プローク (`FREETOKEN_LATENCY=1`, 5 秒ごと) を自動で有効化し、最後の `[latency]` 内訳を レポートに抄録します (profile には書きません)。実行前に**同じプロファイルのサーバーを停止して GPU を独占** (停止中は `LLM_LAUNCHER_STOP_DRAIN_S` の解放完了を待つ)、実行は**同時 1 件**、`⏹ 中断` はプロセスグループごと SIGTERM (猶予 `LLM_LAUNCHER_CAL_KILL_GRACE_S` 既定240秒の後 SIGKILL)。**Strata は測定の前に読み取り専用の `--plan` 事前検査**を走らせ、コンポーネント欠損 (例: 視覚エンコーダ `vision/mmproj` が無い) を 15-30 分の浪費の前に理由付きで止めます。**Maya は「エンジンが起動できなかった」場合でも終了コード 0 のまま** (警告を出して config を書き換えない) なので、ランチャーは `installer.calibration` の書き込みを確認して失敗を失敗と記録します (drafter 速度計測も同じ癖なので `installer.speed_calibration` / `mtp_calibration` / Hy4-Flash の `q4x_calibration` (result: on/off/n/a) の計測記録を確認。skipped / failed 記録は成功とみなさない)。進行はライブ表示 (ステップ別チップ + ログ末尾 + 調整値テーブル)、履歴は `data/calibrations.json` (ステータス / 理由 / 調整値 / 適用記録、削除可)、レポート JSON は `data/calibrations/` に保存。**実行は launcher のプロセス内の fire-and-forget ジョブ**なので、launcher が OOM kill / 再起動されると子プロセスも死に、`status` はファイル上 "running" のまま残ります。これを放置すると UI が永遠に「実行中」を表示し、完了 / 失敗の判断も `⏹ 中断` もできなくなるため、**起動時に `CalibrationManager.on_startup()` が復旧** (running / queued → `lost` + 理由 + `finished_at`、中断直前までのログ末尾は保持 — bench の `on_startup()` と同じ)。開始前に**メモリガード**が働き (DS4 は `--mmap-experts off` が 81 GB を RAM へコピーするため 81 + 9 + 余裕 20 = **110 GB** を RAM + swap で判定 — 不足なら理由付きで拒否)、実行中の子プロセスツリーへ **`oom_score_adj` を 20 秒ごとに再適用** します。**なお `systemd-oomd` はこの値を無視して cgroup 単位で選ぶ**ので、ユニット側の `ManagedOOMPreference=avoid` + `MemoryHigh=88%` も必要です (詳細は [OOM 対策](#oom-対策-重い-cli-と同居させる環境向け))。履歴の各ジョブには **`🧾 ログ` ボタン**があり、終了・失敗・中断 (lost) したジョブのログ末尾をその場で読めます (実行中ジョブの live tail は 2.5 秒ポーリングで積み、完了後のログは cursor 0 から取り直す)。権限キー `calibrate` (既定 OFF = 管理者のみ。ユーザー管理画面のロール権限でメンテナーに開示) |
| 📋 プロファイル | **プロファイル管理画面**。一覧に検索 (名前/モデル/バックエンド/メモ)、並び替え (更新/名前/バックエンド/使用回数)、バックエンド別フィルタ (件数表示)。カードで有効パラメータ数・使用履歴 (起動回数/最終利用/異常終了数) を確認でき、起動/編集/複製/削除/JSON エクスポートを実行。**「ウィザード作成」ボタン** (「＋ 新規」の隣) で、インストール / モデルダウンロードが済みの環境向けのガイド付きフロー — プロファイル作成 + キャリブレーションのみウィザード (`/setup?flow=profile`) — を実行できます (下記「[プロファイル作成 + キャリブレーションのみ](#プロファイル作成--キャリブレーションのみ-プロファイルウィザード)」参照)。**一括選択モード**でのまとめて削除/エクスポート、**JSON インポート** (他マシンへの移行・バックアップ) も可。編集画面はプルダウンでバックエンドを選ぶと起動パラメータが全項目リスト化・既定値入りで表示され、☑ で各フラグの送出 ON/OFF を制御 (vLLM 44項目 / SGLang 62項目 / llama.cpp 40項目 / FreeToken 45項目 / FreeToken (fork) 60項目 / Strata 20項目 / Strata (fork) 25項目 / Project Maya 11項目 / Basalt 29項目。fork は投機的デコード `--speculative-algorithm` (mtp / dflash / dspark = Inkling-2-Mini 公式 DSpark drafter) やカーネル最適化、Strata 並列チューニング (セットアップ節の「Strata 並列推論チューニング」参照) など fork 独自項目を含む。**フォーク系バックエンドは `module/fork/` に clone が無い環境では UI に表示されません**。clone ディレクトリ名は大小文字を無視して認識します (git clone 既定の `module/fork/Strata` でも可)。**Basalt は保存時 (モデル設定済みなら自動) と編集画面の「フォーム値で作り直す」ボタンで `data/launch/basalt-<id>.json` (v2) を生成して `--config` に繋ぎます** (config があるときは models / engine は JSON が正で、`--model` / `--gpu` / `--max-running` などモデル項目は argv に送りません。**JSON が繋がっている間は編集画面は JSON 主体モード — 他のパラメータ項目は隠れ、JSON の表示 / 保存と「解除」だけを出します。** 編集保存はフォーム値の自動再生成を止める手編集の印になり、JSON を直接編集して保存するとフォームの values へ逆写しされます。解除 (`on.config=false`) は `--config` を外して全項目 CLI モードへ戻る — FreeToken fork と同じ「解除 = JSON を使わない」)。旧 DeepSeek-V4.1 3-bit (fork) バックエンドは削除済み — deepseek/ ツールキットは Strata フォークへ合流予定で、CLI からは引き続き利用可) |
| 📦 セットアップ | **① インストール → ② モデル選択 → ③ 稼働設定 → ④ 接続設定 → ダウンロード / セットアップ実行 → ⑤ キャリブレーション (任意) をシェルを介さずにこの画面だけで完結させるタブ** (ジョブは fire-and-forget + ポーリングで追跡、実行中はメニューにバッジ)。インストール / モデルダウンロードが済みなら **「プロファイル作成 + キャリブレーションのみ」** リンクから、設定と調整だけを行うウィザードモード (`/setup?flow=profile`、`profiles.edit` 権限で利用可) にも進めます (下記「プロファイル作成 + キャリブレーションのみ」参照)。**設定先行フロー (全バックエンド共通)**: 質問 (モデル / 稼働設定 / 接続設定) をまとめて終えてから DL / セットアップジョブを開始します — 長い待ち時間の後に戻ってさらに質問に答える必要がありません。GPU の使い方 / 並列数の回答はジョブ自体に渡り、エンジンビルドも選択カードで走ります (Maya の並列数は config の `--parallel` としてセットアップ時に確定。Qwen / Hy4-Flash / Inkling-2-Mini は `--parallel` 非対応なので質問自体を出さない。**drafter の速度計測はセットアップでは行わず ⑤ に集約** — セットアップ中の予期しない GPU 独占計測をなくし、計測は全てガードの効く ⑤ で明示的に実行します)。③ の config 書き戻し (KV / TP / GPU) はジョブ完了で config ができた時に自動適用し、プロファイルへのモデル / config 紐付けも完了時に行います。「ダウンロード済みのモデルを使う」(待ち時間なし) と、変更前に開始された実行中ジョブの再開は、従来どおり完了後に ③ を聞く経路を通ります。<br>**インストール**: UI 対応バックエンド (FreeToken / FreeToken (fork) / **Basalt** / **Strata** / **Project Maya**) と **インストールするブランチ / タグ** (FreeToken (fork) は `安定版 (suzuri/product)` / `開発版 (suzuri/develop)` に加え、**fork 専用タグ `suzuri-*` をセットアップ時に `git ls-remote --tags` で取得して一覧に足す** — 既定は安定版 = API の `installable.refs`。タグの表示は公式タグとの識別のためだけの prefix `suzuri-` を外した名前 (`suzuri-v1.0.1` → `v1.0.1`、`kind: "tag"`) で、git へ渡す ref は完全名のまま。一覧は TTL キャッシュ (10 分) し、ウィザードの「一覧を更新」(`GET /api/installs?refresh=1`) で即時取り直し。既存 clone があるときは選択ブランチ / タグへ `git fetch` + `checkout` で寄せる — タグは `refs/tags` を fetch して detached HEAD で checkout (表示上の既定は実際の clone 位置 `current_ref` に合わせ、detached HEAD は `git describe --exact-match` でタグ名を解決)。切替は追跡ファイルに未コミットの変更があると失敗してお知らせし、ローカル独自コミットは壊さない (fast-forward できるときだけ進める)) を選び「📦 インストール実行」→ clone / ブランチ切替 → .venv 作成 → `uv pip install` → import 確認を順に実行 (**既定は `uv venv` + `uv pip install`**、`uv` は PATH の他 `LLM_LAUNCHER_UV` と既定インストール先 (`~/.local/bin` 等) からも見つけて絶対パスで実行するため、デスクトップ / systemd 起動でも pip フォールバックに落ちない。本当に `uv` の無い環境だけ venv の `python -m pip`。`git` / `uv` / `pip` / HF ダウンロードには `HTTP(S)_PROXY` / `ALL_PROXY` / `NO_PROXY` を環境変数から引き継ぎ (大文字小文字の両形に正規化)、ジョブログ先頭に使用中のプロキシを伏せ字付きで印字するので「プロキシが効いているか分からない」で終わらない。画面の手順名は API の `installs.tool` が示す実際のツールを表示)。クローン済みで import が通るならインストールステップをスキップ (プレチェック。ブランチを切り替えた直後は依存が変わり得るのでスキップしない)、「クリーン再インストール」で `.venv` から作り直し。手順のログは実行中ライブ表示、履歴は「🧾 ログ」で再取得可、⏹ 中断でプロセスグループごと停止。<br>**モデルダウンロード**: **GGUF リポジトリは量子化を選んで取得します** — repo を選ぶと HF のファイル一覧から量子化 (+ mmproj 1 つ) を選択する欄が出し、選択ファイルだけを `allow_patterns` で落とします (GGUF repo は safetensors 配布と違い全量子化入りで巨大。配信者ごとのレイアウト差 — ルート直下 / サブフォルダ / `.gguf_file` 命名 / 分割 — は分類で吸収し、`.gguf_file` には `.gguf` symlink を準備、mmproj はテキストの隣へ配置)。Hugging Face の repo id (revision / ファイル名絞り込みは省略可) を入れて「⬇️ ダウンロード」→ 保存先 select で既定の HF キャッシュ (`HF_HUB_CACHE` > `HF_HOME` > `~/.cache/huggingface/hub`) か、データフォルダを持つバックエンド (FreeToken (fork) なら `data/Freetoken-data/models/<org>--<name>`、`FREETOKEN_DATA_DIR` 対応。完了後そのバックエンドの `freetoken-launch.json` の `--model-path` / `model_name` だけを更新) を選び `snapshot_download`。進行中のファイル・転送量・速度・ファイル完了数を表示し、完了したら対応モデル一覧を自動再スキャン (データフォルダ由来は 📦 表示)。<br>**キャリブレーション (③)**: 🎯 キャリブレーションと同じ選択・同じ実行コア (`POST /api/calibrations`) を使うカード。Maya / Strata / FreeToken 系プロファイルを選んで「🎯 キャリブレーション実行」→ 実行中は対象プロファイルのサーバーを止めて GPU を独占 (Maya GLM ~10-15分 / DS4 ~35-70分 (drafter 計測込み) / Hy4-Flash は drafter A/B・q4x 計測で数分〜 (--calibrate は no-op) / Strata ~15-30分 / FreeToken auto ~3-4時間)、「調整後にサーバーを起動し直す」で完了後に自動起動。①/② と同じ枠にライブログと中断ボタンが出ます。対象プロファイルが無いときは作成導線 (📋 プロファイルへ) を出すだけで勝手に作らない。① の「完了後にキャリブレーション」をオンにするとインストール成功後に同一バックエンドのプロファイルを自動で計走します (該当 0 件 / 複数のときは走らせず理由をお知らせ)。履歴は インストール / モデルDL / キャリブレーション を時系列で 1 本に束ね、行からログと削除、キャリブレーション行は 🎯 タブのレポートへ飛べます。計走の権限 key は `calibrate` (権限が無いユーザーには ③ を表示しない)。インストール / ダウンロードとキャリブレーションは**合わせて同時 1 ジョブ** (GPU と venv を奪い合わないため)<br>履歴は `data/installs.json` / `data/calibrations.json` (削除可)、再起動で中断したジョブは lost 表示。サブプロセスはすべて argv 直起動 (shell 経由しない)。インストールの権限 key は `install` (既定は管理者のみ。ユーザー画面のロール権限でメンテナーに開示可)。バックエンドカードにも「📦 インストール / 再インストール」ボタン (このタブへ飛ぶ)<br>**Project Maya は対象** (Strata と同じく機械部分だけ UI 化: submodule 取得済みなら clone をスキップして .venv 作成 (maya.sh / 純正 pip_install が `-m pip` を前提にするため標準 venv+pip。UI の手順名も `pip install` 表示) → `tools` step が薄い driver (`maya_tools.py`) から**純正 `tools_step()`** を呼んで PY_PACKAGES + llama.cpp ソース (pinned commit) を導入 → `serve.server` import + 導入 stamp / llama.cpp 実在の確認までをそのまま走る。**エンジンビルドは家系別 (`build/maya` / `maya-ds4` / `maya-mm3` / `maya-hy4` / `maya-ik2`) なので ① では行わず**、モデル設定 (家系・量子化・コンテキスト選択 → エンジンビルド → ダウンロード → pack → `maya-<model>.json` 生成) は**セットアップ画面 (初回ウィザード ②) が担う** — 純正 maya.py を `--yes --no-start --plain --download-model` の完全非対話で走らせるジョブを `POST /api/installs/maya-model` で実行し (ダウンロードは再開対応。中断 → 再実行で続きから。**drafter 速度計測は行わない** — `--drafting off` で ⑤ に集約。MiniMax だけ純正の短い prefill 計測 (数分) が含まれる)、完了後の `maya-<model>.json` をそのままウィザードがプロファイルの `--config` に接続する (並列数の既定は config の args の `--parallel`。③ の質問は家系別: GLM / Qwen / MiniMax GGUF = コンテキスト + KV + GPU の使い方 (layer split。GLM-5.3 (744B) は KV 固定で --kv 編集不可) / DeepSeek / MiniMax EXL3 = コンテキスト + TP (min(2, 枚数) 導出) / Hy4-Flash = コンテキスト + GPU の使い方 (--tp N 導出・KV はエンジン固有) / Inkling-2-Mini = コンテキスト + GPU の使い方 (最大 2 枚・KV / TP はエンジン固有))。ダウンロード済みモデルはグレー + 名前一覧から再取得なしで選択可 (重み実在をサーバーが検証。JSON 名は出さない)。手動の `./maya.sh` も従来どおり使える)。**Strata は対象** (**Maya と同じ手法**で機械部分だけ UI 化: submodule 取得済みなら clone をスキップして .venv 作成 (純正 setup.py が `-m pip` を前提にするため、このバックエンドだけ uv が在っても標準 venv+pip。UI の手順名も `pip install` 表示になる) → `tools` step が薄い driver (`strata_tools.py`) から**純正 `pip_install(runtime_packages())`** を呼んで pinned requirements + textual を導入 (stamp `.venv/.strata-pip.json` 管理は純正そのまま) → `serve.server` import + stamp 実在の確認までをそのまま走る。**エンジンは ① ではやらない** — ② のモデル構成の中で純正 `engine_step` が既製受信 / ローカルビルド / CUDA ホイールを純正どおり行う (Maya の家系別エンジンビルドが ② なのと同じ立場。requirements のパスやエンジンの置き場は launcher が持たず、upstream の内部変更に追従する)。モデル設定 (選択 → エンジン → ダウンロード → `strata-<model>.json` 生成) は**セットアップ画面 (初回ウィザード ②) が担う** — 家系・サイズ・コンテキスト長を選ぶと純正 setup.py を `--yes --no-start` の非対話で走らせるジョブを `POST /api/installs/strata-model` で実行し (ダウンロードは再開対応。中断 → 再実行で続きから)、完了後の `strata-<model>.json` をそのままウィザードがプロファイルの `--config` に接続する (並列数の既定は config の parallel、`--engine strata` も自動で焼く)。ダウンロード済みモデルはグレー + 名前一覧から再取得なしで選択可 (重み実在をサーバーが検証。JSON 名は出さない)。**Strata 0.2.16 の terminal/ レイアウトに対応** (2026-11-19): upstream が setup.py / strata.py / serve / requirements.txt / .venv / engine / config JSON をリポジトリ直下から `terminal/` へ移したため、launcher は `strata_setup.setup_dir` で実 location を解決する (表読み出し・② の cwd・検出・起動コマンド・キャリブレーション・正表生成がすべて terminal/ に寄る。旧 clone / fork の直下レイアウトもそのまま動く)。インストールジョブは旧直下 `.venv` を `terminal/` へ一度きり移し (純正 setup.sh と同じ)、起動時に config JSON (installer config / プロファイル専用コピー) 内の旧絶対パス (exe / args / vision / log) とプロファイルの `values.config` を新 location へ自動移行する (旧パスが消えて新パスが在るものだけ・冪等)。手動の `./setup.sh` も従来どおり使える。**Basalt は対象** (submodule 取得済みなら clone をスキップして .venv 作成 → `uv sync --locked` (v0.8+。uv が無ければ pyproject の dependencies を pip / 0.7 以前は `pip install -r requirements.txt`) → `cmake` 設定+ビルド → `serve.server` import と `bin/basalt` 実在の確認までをそのまま走る。CMake 3.24+ / CUDA 13 が必要なため、coarse な失敗はジョブログにそのまま出る。完了時は `module/basalt/basalt_config.json` の雛形も既存が無ければ作る) |
| 🗂️ モデル管理 | **対応しているすべてのバックエンド (vLLM / SGLang / llama.cpp / FreeToken 系 / Strata 系 / Maya / Basalt) のモデルを一覧 / ダウンロード / 削除する管理画面**。HF Hub キャッシュ (`data/hf/hub` の `models--org--name`)、バックエンドのデータフォルダ (FreeToken (fork) の `data/Freetoken-data/models`)、Strata の `data/Strata-data/models・packs`、Maya の `data/Maya-data/models` を 1 つの棚卸しに束ねます (`GET /api/models`、15 秒キャッシュ + 再スキャンボタン、開いている間は 1 分ごとに静かに再取得)。**Maya は pack (量子化) 単位で棚卸しします** — 重みは `models/<org>/<quant>/` に置かれるため、org 丸ごとの巨大エントリにはせず、pack メタデータ (`<quant>/maya-ds4/` 等) の二重エントリや drafter / vision の構成要素をモデルとして出すこともありません。**起動 config JSON (`strata-<model>.json` / `maya-<model>.json`) は棚卸しに含めません** — プロファイル側の設定なので管理はプロファイル管理の責務です (モデル管理では重みの削除ガードの参照解決に読むだけ)。各エントリに **サイズ / 場所 / 対応バックエンドのタグ / 参照プロファイル / 稼働中バッジ** を表示します (形式 (GGUF / safetensors 等) と全バックエンドの chip は家系カード見出しのタグと重複するため廃止 — 2026-12-05 報告)。**バックエンドのタグは「読める形式」ではなく「モデル対応」を示します** — 各エントリのタグは、その repo が各バックエンドの対応モデル表 (clone 内 docs/models.md の known-good 表 / 静的 model_list) に**掲載されている**ときのみ付き、掲載が無いバックエンド (catalog を持たない vLLM / SGLang / llama.cpp 等) やどの表にも載っていない repo は「対応表未掲載」と出します (2026-12-05 指摘: safetensors / GGUF を読めることと、そのエンジンがモデルのアーキテクチャを実際に積んでいることは別。例 — Qwen4-35B-A3B は model_type qwen4_moe で vLLM / SGLang / llama.cpp / 公式 FreeToken の registry には qwen4exp しか無く、known-good 表にも無いので、読める形式から対応と誤表示しない)。形式情報はエントリの `formats` に残ります。バックエンド / 置き場フィルタ、名前 / repo id / パス検索、サイズ / 新しい / 名前順ソート付き。**バックエンド別 対応モデル表** (clone 内 docs/models.md の known-good 表 / 静的表) には「取得済み」バッジが付き、未取得モデルはその場でダウンロードフォームへ直行 (Strata / Maya はセットアップウィザードへの導線)。**ダウンロード**はセットアップと同じジョブ基盤 (`POST /api/installs/download`) で進捗表示 / 中断 / 速度上限 / ファイル絞り込みが使え、保存先はバックエンドに従います (model_data 系 → データフォルダ、他 → HF キャッシュ)。**一覧は 3 階層 (家系 → バックエンド → 量子化) で表示します** — 既定は家系 (モデル名) を大枠とし、家系カード見出しにその家系が対応するバックエンドのタグ (FreeToken (fork) / Strata 等) を並べ、その中に配置行 (量子化: UD-Q4_K_XL / UD-Q4_K_M / NVFP4 / BF16 等) を並べます。置き場 (フォルダ) 名やバックエンドごとの小カード見出しは出さず (タグで十分)、量子化のラベルは **実際の量子化形式** で「本体」 such は出さない — 1 repo に全量子化が入る GGUF (unsloth 等) は量子化形式ごとに分割して並べ、量子化なしの素の重みは dtype (BF16 / FP16) を表示します。作者 / org は枠内の「詳細」に回します。**並びの親レベルは画面上の「親:」セレクタで変更できます** (モデル名 / バックエンド / 量子化 — 選択は localStorage に保存)。 — 同じモデルが `data/Freetoken-data` / `data/Strata-data` / `data/Maya-data` / HF キャッシュごとに別カードへ分かれていたのを 1 モデルにまとめます。Qwen4-35B-A3B の 家系フォルダ (`models/qwen4-35b-a3b`) と量子化ごとの pack (`packs/qwen4-35b-a3b-<quant>`) は 1 エントリにまとめ、共通ファイル (PLE テーブル / mmproj / expert-profile / mtp-rt) は「全量子化共通」として併記します。**削除** (`DELETE /api/models`) は棚卸し ID からのみ解決し、サーバー側ガード付き: 稼働中サーバーが参照 → 409、参照プロファイルあり → `force` 無しでは 409 (UI は参照一覧を見せて確認)、ダウンロード中の保存先 → 409、置き場ルート配下以外は削除不可。HF キャッシュは repo ディレクトリ全体を消し、**さらに共有 blob (`data/hf/hub/blobs/<xx>/<hash>`) のうちどの snapshot からも参照されなくなった実体も削除する**ので容量が確実に解放されます (HF 2.x は snapshots → repo 内 blobs → 共有 blobs の symlink 列で、repo を消すだけだと共有 blob の実体が残る — 2026-12-07 実測で 201 GiB が孤立し、その中に 122.6 GiB の `.basalt` pack が 1 個ありました。残っている他 repo が指す blob / プロファイルが直接指す blob / ダウンロード途中の `.incomplete` は残します)。同じ掃除はモデル管理画面の「孤立 blob を掃除」ボタンから、モデルを消さずに実行できます (ダウンロード中はスキップ)Qwen4-35B-A3B の家系削除は pack・共通ファイルも一緒に消えます。権限キーは `install` (インストール / モデルDL と同じ。既定は管理者のみ) |
| 👥 ユーザー | **管理者のみ表示できるユーザー管理画面**。ロール権限カード (メンテナーに開示する機能の ON/OFF、簡易画面に表示するプロファイルの一覧と連絡先メッセージ) を筆頭に、ユーザー一覧 (ロール / 有効状態 / 最終ログイン)、新規作成・編集・有効化 / 無効化・削除、パスワードリセット、API キーの発行 / 再生成 / 失効 (平文は発行時の 1 回だけ表示)。認証を無効化して起動している場合は利用不可の案内を表示 |
| ⚙️ バックエンド | 各 submodule の状態 (取得済み / インストール検出)、起動コマンドテンプレートや python / バイナリパスの上書き設定、再検出。UI インストール対応バックエンドにはセットアップタブへ飛ぶ「📦 インストール / 再インストール」ボタンを表示 |
| 👤 簡易画面 `/simple` | **ロール `user` のユーザー向けの別ページ** (`http://<host>:8036/simple`)。開始・停止だけを押せます。詳細は [簡易画面](#簡易画面-simple) |

### セットアップウィザードの環境適応の推奨

初回ウィザード (`/setup`) ③ 稼働設定の「推奨」タグは、コードに焼いた固定値ではなく **この PC の GPU VRAM / compute capability・CPU RAM と、選択中のコンテキスト長 / KV 形式 / GPU 分割 / 並列推論数** から計算する目安です (`/api/system` の検出結果。画面に検出スペックと各推奨の根拠 = KV 予算などの内訳を表示し、選択を変えると即座に再計算します)。

- **GPU を検出できない環境 (非 NVIDIA 等) では環境ベースの推奨を一切表示しません**。残るのは環境非依存の workload 推奨 (最大出力 32K = コード生成既定 / Basalt ビジョン `dynamic`) だけです。
- KV 予算は**選択中カードの VRAM 全量を上限**とします (VRAM は LLM 専用前提。一律の重み予約は計算外 — 重みの配置と起動時の実空き検査はエンジンの仕事)。1 スロットあたり KV は MoE モデル基準の目安 (bf16 ≒ 96 KiB/token) で、推奨はあくまで上限目安です。実際の最適値はキャリブレーション (⑤) が実測します。
- 並列推論数の推奨は「1 スロットあたり KV × 本数 ≤ KV 予算」で決まり、RAM 上限 (ホストバッファ目安) でも絞ります。Basalt は KV を全員で共有する (総量 = コンテキスト長) ため並列数では予算が増えません。
- fp8 KV は compute capability 8.0 (Ampere) 以上と確認できたときだけ推奨。VRAM に余裕 (48 GB 以上) があれば品質優先の形式 (bf16 / fp16 / auto) を推奨します。
- **Strata はエンジン自身が決めた値を優先** — config の `parallel` (VRAM 予算判定) と純正公式の `rec_context` (この PC の VRAM/RAM から計算) が launcher の目安より上位です。並列数の既定も config の `parallel` (無い = 1) で、固定の「4 推奨」は焼きません (2026-11-09、24 GB で 128K×4 並列がエンジンの VRAM 事前検査に拒否され exit 1 になった回帰。実ログ検証済み)。
- **FreeToken (fork) はエキスパート配置 / PLE 配置を聞きます** (③、KV 形式の後): **エキスパート配置** (`--moe-strategy`) は auto (既定・エンジン判定: 離散 GPU → offload、統合メモリ GB10 → VRAM 常駐) / offload (エキスパートを RAM にピン留めし、よく使う分を VRAM キャッシュに置いて必要時に取得/計算) / VRAM常駐 (`fused`、全エキスパートを VRAM に読み込み) の 3 択。**PLE 配置** (`--ple-backend`) は disk (既定・約 48GiB の n-gram テーブルを必要時にチェックポイントから読む) / RAM (`pinned`、ピン留め RAM へ一括ロード) / VRAM (`gpu`、VRAM 常駐 — fork 独自・GPU 1 枚あたり約 48GiB の VRAM を消費) の 3 択です。推奨はエキスパート = auto、PLE = disk (RAM 96GiB 以上なら pinned)。VRAM 常駐は 1 枚あたり約 48GiB の空きが必要なため自動推奨しません (明示選択)。**質問はモデル家系で出し分けます** (docs/models.md 表が正): PLE 配置は PLE 搭載の Qwen3.8-Flash-Next 系だけで聞き、Inkling-2-Mini など非搭載が判明しているモデルには出しません (表に無い手入力 repo は保守側に質問を残す)。**Inkling-2-Mini の KV は int8 を推奨**します — K/V が L2・RMS 正規化済みで値域が揃うため、一様量子化の int8 (per-token-head) が fp8 (仮数 3bit) より高精度 (環境非依存のモデル固有推奨)。**ERNIE-5.5-Flash-Preview は KV 形式 / GPU 分割の質問自体を出しません** — KV は bf16 固定 (HCA window + 全履歴 DSA slab の pool は量子化形式を持たず `--kv-cache-dtype` は起動時に拒否)・TP=1 専用 (MXFP4 エキスパートは offload 専用) で、エキスパート配置は offload を推奨します。ctx のヒントには DSA slab の予算注意 (約 8.4KB/token・1M ≒ slab だけで 8.4GiB) を表示します。**Inkling-2-Mini は複数 GPU の方式 (1枚 / TP 2枚 / layer split 2枚) と GGML カーネル (CUDA / Vulkan) も③で選びます**: TP はエキスパートをカード間で分割 (VRAM 節約)、layer split は重みを両カードに複製して計算を分担 (`--tp-size 2` + env `FREETOKEN_LAYER_SPLIT=1`、tp2 専用)。カーネルは env `FREETOKEN_GGML_BACKEND` (vulkan はデコード CUDA graph 無効・memory_ratio 0.8 クランプをエンジンが自動適用。NVIDIA では CUDA 推奨)。2 枚検出時のみ GPU 方式を聞き、DSpark drafter は TP1 専用である旨をヒントに表示。回答は起動 JSON の argv / env に焼かれます。回答は起動 JSON の再生成で argv (`--moe-strategy` / `--ple-backend`) に焼かれます。プロファイル編集画面も同じ選択肢を出します (`cpu` / `hybrid` は編集画面だけの advanced ノブ)。**GGUF のプロファイル名既定は選択ファイル単位**です (全量子化が 1 repo にまとまるため。basename から `.gguf` を除く — 例: `Inkling-2-Mini-UD-Q8_K_XL`。分割 GGUF は分割サフィックスも除く。済みスナップショット採用時はテキスト本体が一意のときのみで、`dspark-*` / `mtp-*` drafter sidecar は除外)。
- **FreeToken (fork) のコンテキスト長は 1人あたり**で、起動 JSON には `--num-tokens` = 1人あたり × 並列数 (KV 総量) を書きます。エンジンの 1 リクエスト上限は rope テーブル (`max_seq_len`) なので、**1人あたりが checkpoint の学習済みコンテキスト (`max_position_embeddings`、Flash-Next は 262144) を超える選択では YaRN rope scaling (`--hf-overrides` の `rope_parameters`、factor = 1人あたり / 学習長) を自動で設定します** — Strata 純正 `resolve_rope` と同じ導出で、fork エンジンの model card 1M レシピ (factor 4 / original 262144) と一致。checkpoint の rope キー (`rope_theta` / `mrope_section` / `partial_rotary_factor`) は保ったまま yarn キーだけ足し、scaling 済み checkpoint / rope を明示した `hf_overrides` / 読めない config は触りません (2026-11-18、512K を選んでも `--num-tokens` しか書かれず rope が伸びなかった報告の修正。`--num-tokens` は KV プール総量だけでコンテキスト上限には効かない)。**Inkling-2-Mini は NoPE** (位置情報は学習済み相対位置バイアスが運ぶ。rope 無し) で config に `max_position_embeddings` が無いため YaRN は適用されません — コンテキスト上限は checkpoint の 1M (`model_max_length`) がそのまま効きます。**ERNIE-5.5-Flash-Preview は YaRN を同梱** (factor 16 / original 65536・`max_position_embeddings` = 1M) — scaling 済み checkpoint なのでランチャーは rope を足さず、上限 1M がそのまま効きます。KV 予算の推奨は ERNIE の実コスト目安 (全履歴 DSA slab 約 8.4KB/token + HCA window / 圧縮 / state ring・既定 swa 比 0.2 で合計約 48KB/token) で計算します。

**モデル表の読み出し耐性**: ② のモデル表 (Strata / Maya) は submodule から subprocess で読み出します。高負荷 (キャリブレーション等) で timeout することがありますが、失敗を長くキャッシュせず短いバックオフで再試行し、その間は直近の成功表 (10 分以内) を返すため、ウィザード / ダウンロード検証は止まりません。読み出し失敗時は「読み出せませんでした (PC が高負荷の可能性) — 再試行してください」と正直に表示します (2026-11-16: 失敗の 60 秒キャッシュで 256G ダウンロードが開始できなくなった回帰の修正)。

### プロファイル作成 + キャリブレーションのみ (プロファイルウィザード)

インストール / モデルダウンロードが済みの環境で、**起動プロファイルの作成とこの PC 向けの調整 (キャリブレーション) だけ**を行うウィザードモードです (`/setup?flow=profile`)。新しいダウンロード / インストール / エンジンビルドは一切行いません。設定違いのプロファイルを増やしたいとき (コンテキスト長 / 並列数 / GPU 分割違いなど) の導線です。

- **入口**: プロファイル管理タブの **「ウィザード作成」** ボタン (主入口。「＋ 新規」= 全項目フォームの隣) と、セットアップタブのカード / 通常ウィザード歓迎画面の「プロファイル作成 + キャリブレーションのみ」リンク (副入口)。
- **流れ**: バックエンド選択 (**インストール済みのみ**選択可) → ダウンロード済みモデルから選ぶ → 稼働設定 (コンテキスト長 / 最大出力 / KV / エキスパート配置 / PLE配置 (fork) / GPU 分割 / 並列数。上記の環境適応の推奨つき) → 接続設定 (ホスト / ポート / APIキー) → 調整 (任意) → 完了。稼働設定 / 接続設定 / 調整は通常ウィザードと同じ画面・同じ保存 / 計測コア (③④⑤) を使います。FreeToken 系の調整は 🎯 タブと同じ校正対象の問い (single / multi) を出します。
- **モデル**: Strata / Maya の済みモデル一覧は**重みがディスクに揃っているか**で判定します (config JSON の有無 / quant_key では判定しません — 共有 config が別の量子化を指すと重みが在るモデルが消えるため)。config が無い量子化を選ぶと純正セットアップが config だけ作成します (再ダウンロードなし)。この経路のコンテキスト長は稼働設定で選びます (既定 = 純正の推奨。家系別の選択肢一覧から。回答はセットアップジョブに渡り、rope scaling / KV 予約も選んだ長さに対して計算されます)。他バックエンドは HF キャッシュ / データフォルダのダウンロード済みモデルから選び (Basalt は既定 pack を解決)、モデルはプロファイル作成時に紐付きます。**config が紐付いていない Strata / Maya プロファイルは起動 / 再起動を拒否します** (純正 maya.sh が --config 無しで「直近に使った config」を黙って拾う事故の防止)。
- **Maya の GPU 分割**: GPU の使い方 (カード選択) は全家系で聞き、DS4 / MM3-EXL3 の `--tp` は選んだカード枚数から導出します (純正 maya.py と同じ `min(2, 枚数)`。調整が実測で詰めます)。`--tp` だけ指定して config の `gpu` を放置すると「tp=1 なのに 2 枚 layer split」で起動 / 計測されるため、カード選択と `--tp` は常に一緒に書き戻します。**Hy4-Flash (v1.1.68+) は選択カード全部の `--tp N` を導出**します (tensor parallel。エキスパートが VRAM に収まらない分は CPU レーンで計算)。`--tp auto` を書かない理由: 2 枚での auto 既定は layer split ですが、その GPU 間活性コピー (`cudaMemcpyPeerAsync` の P2P DMA) が **Blackwell + PCIe PHB 環境でデータを壊す**ためです (2026-11-21 実測: RTX PRO 4000 Blackwell ×2 + Xeon E5-2699 v4 で、単一 GPU と `--tp 2` は正常出力、layer split は乱码。TP の all-reduce は host pinned memory 経由なので正しい)。`--tp auto` / `--tp N` の明示指定 (カード数以下) も受け付けます (auto は layer split を選ぶので、この環境では手動でも避けてください)。**Inkling-2-Mini (v1.1.74+) は NVIDIA 最大 2 枚**です (Linux のみ。エキスパート分割 — 大きいカードが密重みとキャッシュ、2 枚目が残りのエキスパート。純正 unsupported が 3 枚以上を拒否するため launcher も `max_gpus=2` で拒否。1 枚で全エキスパートが収まるなら 1 枚の方が速い、が純正の推奨)。
- **プロファイル専用 config (Strata / Maya)**: installer の共有 config (`maya-ds4.json` / `strata-*.json`) をそのまま参照すると、編集 / キャリブレーションの書き戻しが他プロファイルへ漏れます。Basalt / freetoken-fork と同じ規律で、**「モデル名-uuid8」の専用コピー** (`data/launch/<backend>-<slug>-<uuid8>.json`、エンジンログも専用名) へ自動で張り替えます (新規 / 更新 / 複製 / インポート時。既存プロファイルは起動時に移行)。config-args / キャリブレーションは専用コピーだけに書き込み、installer 本体は触りません。
- **権限**: `profiles.edit` (プロファイル編集) があれば使えます — セットアップタブの `install` 権限は不要です。調整の実行には `calibrate` 権限が必要で、無い場合は調整をスキップして完了し、ダッシュボードの「キャリブレーション」から後で実行できます。選択肢は読み取り専用の `GET /api/profiles/setup-options` (`profiles.edit`) から読み、`/api/installs` (`install` 権限) には依存しません。
- **ジョブ**: このモードが開始するジョブは**キャリブレーション**と、ダウンロード済みモデルに config が無い場合の**純正セットアップの config 作成ジョブ (ダウンロードなし)** だけです。インストール / DL ジョブが実行中は調整を開始できません (完了を待って案内)。実行中のキャリブレーションがある状態でページを開き直すと、進捗画面に復帰します。

### プロファイル作成画面の流れ

1. バックエンドのプルダウンを選択 (vLLM / SGLang / llama.cpp / FreeToken / Strata / Project Maya / Basalt / llm-server)
2. 選んだ瞬間に、そのバックエンドの全起動パラメータがセクション別に並ぶ
   (モデル・提供設定 / 並列・分散 / スケジューリング・メモリ / 実行エンジン / サーバー・API / ツール呼び出し・LoRA / サンプリング / ログ)
3. 各項目には実プロダクトの**推奨値がプリフィル**され、さらに **☑「送信」チェックボックス**で各フラグを出す/出さないを切り替えられます。
   OFF にした項目はコマンドに一切含まれず、**モジュール側の自動判定 (モデルの学習済みコンテキスト長、dtype auto、生成設定など) を上書きしません**。
   特に自動導出されうる項目 (`--ctx-size` / `--max-model-len` / `--kv-cache-dtype` / `--mem-fraction-static` / attention バックエンド等) は既定 OFF+提案値表示、`--host`/`--port`/モデルなど必須項目は「必須」表示で常時 ON です
4. **モデル欄には HF Hub キャッシュとバックエンド データフォルダのプルダウンが付く**: `data/hf/hub` (または `HF_HUB_CACHE` / `HF_HOME`) と、データフォルダを持つバックエンドのモデル置き場 (fork なら `data/Freetoken-data/models`) をスキャンし、ダウンロード済みのモデルをパス直書きなしで選択できます (📦 はデータフォルダ由来。llama.cpp なら snapshot 内の .gguf ファイルまで選択可。「再スキャン」で更新)
5. プレビューで最終コマンドを確認しながら編集。ON かつ空欄でない項目だけが `--flag 値` として付きます

### コマンド組み立ての仕組み

最終 argv = コマンドテンプレート (プロファイル上書き > バックエンド設定 > 既定)
+ リスト項目 (フォーム値) から生成した `--flag 群` (+ 古いプロファイルに残った追加引数)

- 各フラグの **型・選択肢・既定値は `src/llm_launcher/fields/<backend>.json` 正表が権威**で、これは `python -m llm_launcher.gen_fields --root .` で submodule の実ソース (vllm の tool_parsers/reasoning レジストリ・config dataclass の Literal、sglang の arg_groups/fields AST、freetoken の argparse、llama.cpp の common/arg.cpp、strata の serve/server.py の argparse、Project Maya の maya.py の argparse、Basalt の serve/config.py の build_parser) から生成されます。**submodule を `git submodule update` したら再生成してください**。`--only freetoken-fork` (や `--only basalt`) を付けると 1 バックエンド分だけ再生成できます (指定したジェネレータだけが走る — `--depth 1` の浅い checkout で他の submodule が欠けていても落ちない) (fork 版正表は `module/fork/freetoken` のソースから生成。未 clone 時は基底 FreeToken 表を流用。strata 表は `module/strata` が未クローンのとき skip、maya 表は `module/maya` が未クローンのとき skip、basalt 表は `module/basalt` が未クローンのとき skip)。Strata はサーバー起動フラグ (--config / --engine / --host / --port など) のみが CLI にあり、モデル・コンテキスト長などの本体設定は `strata-<model>.json` の `args` 側に入るため正表には含めません。Project Maya も同様に、モデル本体設定は `maya-<model>.json` の `args` / `env` 側に入り、正表には起動ラッパ maya.py のフラグ (セットアップ系も含む。GUI に出すのは起動系のみ) が入ります。Basalt も同系の構成で、本体設定は `basalt_config.json` の `models` / `engine` 側に入り、正表は serve/config.py build_parser のサーバー CLI (--model / --config / --parallel / --vision など。`basalt serve` ラッパ専用の --engine-bin は除外、sampling 系は build_parser のループ定義から gen_basalt が補完) です
- 生成器が追いきれない箇所 (llama.cpp の一部、sglang の動的 choices 等) は `backends.py` の補完表にソース照合済み値を持っています。CLI に無い GUI 独自項目 (例: FreeToken (fork) の「カーネル最適化」= 環境変数マッピング) は、正表に `--` 始まり以外の key (例: `kernel_optimization`) で記録しておけば再生成後も自動で引き継がれます
- テンプレート内トークン: `{python}` `{llama_server}` `{module}` `{root}`、および `{model}` `{port}` などプロファイル変数
- 「追加引数」textarea は廃止しました。既存プロファイルに値が入っていた場合のみ、編集画面の「レガシー項目」として自動表示され保持されます
- 「コマンドのみモード」(高度な設定): ON にするとリスト項目のフラグ自動付与を止めます (カスタム起動の最終手段)
- 旧 v2 (1プロファイルに複数バックエンド) の `data/profiles.json` は、起動時に**バックエンドごとの別プロファイルへ自動分離**されます

## コーディングベンチ (pi ハーネス)

**ベンチマークタブ内の「コーディングベンチ」モード** (旧独立タブは統合済み。
画面上部の「速度ベンチ / コーディングベンチ」切替で移動。旧 `#/coding` URL は
自動でベンチマークタブへ転送されます) は、スループット計測ではなく
**「モデルに実際にアプリを作らせて出来を比べる」** agentic ベンチマークです。
ハーネスは [pi (earendil-works/pi)](https://github.com/earendil-works/pi) を使い、
**サンドボックス (bubblewrap / Docker 自動選択) 内**で実行します。

### 実行の流れ

1. **プロファイル選択** — モデルを起動する起動プロファイルを選びます (未起動なら
   自動起動、完了後に自動停止も可。スループットベンチと同じ仕組み)。
   **「対象」で「外部 API (OpenAI 互換)」を選ぶとローカルサーバー不要** —
   Base URL / API キー / モデル名でクラウド等の API を対象にできます
   (詳細は [外部 API ターゲット](#外部-api-ターゲット-クラウド等で実行))。
   **モデル名は稼働中サーバーの `/v1/models` から自動取得**して一覧に表示します
   (未起動時は「開始時に自動解決」。再取得ボタンあり)。
   **thinking はモデルで設定できるものだけ表示**します — 稼働中サーバーが
   `/v1/models` で effort 語彙を公開していればその段階をファミリーを問わずそのまま
   出します (`off` + 語彙。Inkling-2 の minimal / low / medium / high / xhigh / max、
   Qwen3.8-Flash-Next の low / medium / xhigh 等。語彙はサーバーがチェックポイントの
   テンプレートを probe した結果)。無ければプロファイルの
   `--reasoning-parser` / `--reasoning` 設定とモデル名 (Qwen3 / DeepSeek-R1 / V3 /
   GLM-4 / Inkling / gpt-oss 系) から判定した `off / on` を出します (非思考モデルは
   `off` のみ)。配線は 3 系統: "none" 含む effort 語彙モデル (Inkling-2) は pi の
   `thinkingLevelMap.off = "none"` で `reasoning_effort` を配線、effort 語彙を持つ
   Qwen (Qwen3.8-Flash-Next) は `thinkingFormat: chat-template` の
   `chat_template_kwargs` で `enable_thinking` と `reasoning_effort` の両方を配線
   (off は `enable_thinking=false` かつ `reasoning_effort` を omit)、語彙の無い
   Qwen3 系は `thinkingFormat: qwen-chat-template` で `enable_thinking` を確実に
   配線します (いずれも `off` でテンプレート既定の thinking ON を切る)。
2. **スキル群フォルダ選択** — `SKILL.md` を再帰的に列挙して `pi --skill` で渡します。
   デフォルトは `data/coding/defaults/skills/` (初回に自動生成):
   - `python-stdlib-backend` — 標準ライブラリだけの REST API + 静的配信の型
   - `vanilla-frontend` — フレームワーク無しの HTML/CSS/JS の型
   - `self-check` — 完了前の自己検証チェックリスト
3. **AGENTS.md 選択** — 選んだファイルを workspace の `AGENTS.md` にコピーし、
   pi が起動時に読み込みます。デフォルトは `data/coding/defaults/AGENTS.md`
   (レイアウト / 相対 URL / ネット禁止などのワークスペースルール + **エージェントの
   作業ルーティン**「読む→計画→小さく実装→都度確認→異常系まで自己検証→修正→片付け→報告」)。
4. **プロンプト入力** — バックエンド作成 / フロントエンド作成の 2 つ。
   デフォルトは `data/coding/defaults/prompts.json` (**プロジェクト & タスク管理 API** —
   検索/ページング/ソート・集計・楽観的ロック (version/409)・cascade 削除・バリデーションを
   含む高難度タスク + vanilla フロントエンド)。**2 フェーズは同じ pi セッションを継続**
   するので、フロントエンドはバックエンドの API を把握した状態で作られます。
5. **実行** — `pi --mode json` の JSONL イベントをパースしてライブ進捗
   (ターン / ツール呼び出し / トークン / 最新発言 / ログ) を表示。
   フェーズごとにタイムアウト (既定 1800 秒) と中断 (プロセスグループごと停止) があります。
   **生成中の本文 / 思考・ツール引数 (断片)・ツール成否は SSE (`GET /api/coding/runs/<id>/stream`)
   で逐次配信**します — ポーリングを待たずに 1 トークン単位で追記描画され、切断時は
   EventSource が自動再接続します (SSE が使えない環境では従来の 2.5 秒ポーリングに
   フォールバック)。**プロンプトは argv に直接載せず `home/prompt.txt` を `@file` 参照で
   渡します** — argv にタスク本文があると、エージェントが打った `pkill -f 'backend/server.py'`
   等の名前パターン kill が自分自身のコマンドライン (プロンプトを含む) にマッチして
   自滅 (exit 143) するためです (既定 AGENTS.md / スキルにも **PID 指定 kill** を明記)。
   **pi が SIGKILL (137 / -9) で落ちたときは OOM かどうかを区別**します — Docker 実行は
   終了前の `State.OOMKilled`、bwrap / ホスト実行は cgroup `memory.events` の `oom_kill`
   増分で判定し、「メモリ不足 (OOM kill)」か「外部からの強制終了 (OOM ではない)」かを
   正直に表示します (判定用に Docker は `--rm` を付けず、OOM フラグ取得後に明示削除)。

デフォルト資材は **無いときだけ生成** されるので、ファイルを直接編集して
自分用のスキル / ルール / プロンプトに育てられます (UI の「既定に戻す」は
デフォルト値をフォームに戻すだけで、ファイルは上書きしません)。
スキルフォルダ / AGENTS.md は任意のパスを指定できます (存在検証あり)。

### ツール (DeepSeek Harness 風)

pi には launcher 既定の拡張 (`data/coding/defaults/extensions/dsh-tools.ts`、
無いときは自動生成・編集は上書きしない) を `-e` で渡し、**DeepSeek Harness と
同じ意味論のファイルツール**を持たせます。pi 組み込みの同名ツールは拡張版で
置き換わり、`--tools read,bash,edit,write,grep,glob` で有効化されます:

| ツール | 意味論 |
|---|---|
| `read` | 行番号付きで返す。`offset` (1 始まり) / `limit` (既定・上限 2000 行)。1 行 2000 文字・出力 50KB で打ち切り、続きは `offset` で。cat / sed / head / tail は使わない |
| `edit` | リテラル置換 (`old_string` → `new_string`)。`replace_all=false` (既定) のとき `old_string` はファイル内にちょうど 1 回だけ存在すること。ファイルミューテーションキューで直列化 |
| `write` | 全文書き込み (親ディレクトリ自動作成) |
| `grep` | 正規表現でファイル内容を検索。ファイルごとにグルーピング + 行番号。`include` は単一 glob (`*.py` / `*.{ts,tsx}`)。250 件上限 |
| `glob` | パターン (`**/*.ts` 等) でファイルを探索。更新時刻順 (新しい順) に最大 100 件 |
| `bash` | pi 組み込みのまま (自己検証のサーバー起動・curl 確認に必要) |

拡張の `typebox` / `pi-coding-agent` import は pi のローダが本体側へ alias するため、
サンドボックスに追加の node_modules は不要です (拡張ファイル自体は ro で bind)。
拡張ファイルを削除すると pi 組み込みツール (`read,bash,edit,write,grep,find,ls`)
にフォールバックします。

### 出力タイムライン (モデルが出力した内容)

実行中カードと履歴の **「出力」** パネルは、**ハーネス GUI (Claude Code / Codex /
DSH 等) と同じ形式のタイムライン** を表示します:

- 並びは **ユーザー依頼 (タスクプロンプト) → アシスタント (思考 = 折りたたみ / 本文)
  → ツールカード (引数 + 実行結果 + 成否 + 所要秒) → 再試行 (auto retry)** の時系列。
- ツールカードは `bash` の command / `read`・`edit` のファイルパス等を brief に見出しを
  出し、成功は緑・エラーは赤のドット + 結果本文 (エラーは末尾まで) を出します。
- 実行中は **生成途中の部分メッセージ** (思考 / 本文 / ツール引数の断片) と
  **実行中ツール** (スピナー + 経過秒) が同じ枠へ追記されていきます (SSE 配信)。
- バックエンド / フロントエンドのフェーズ切替、アシスタント応答単位のトークン数 /
  stopReason / 時刻、思考の折りたたみ、一括コピー付き。
- **実行中の実行は自動更新** (SSE、非対応時のみポーリング)。完了後も履歴からいつでも
  見られます。
- 1 項目あたりの上限 (本文 / 思考 48KB・ツール引数 32KB・結果は冒頭 12KB + 末尾 2KB) を
  超えた分は丸め、全文の文字数 / 行数を残します。全体が 4MB を超えたら古い項目から
  省略し、最新側を表示して省略件数を注記します。

旧来の **アシスタント出力全文** (text / thinking / ツール呼び出し引数を `message_end`
から取り出したもの) も同じ API
(`GET /api/coding/runs/<id>/transcript?phase=backend|frontend`) の `messages` として
従来どおり返します (後方互換)。

### サンドボックス

pi と生成アプリのプレビューはサンドボックス内で実行します。バックエンドは 2 つあり、
**動く方が自動選択**されます (画面の状態チップに `サンドボックス: bwrap/docker` と表示):

1. **bubblewrap (`bwrap`)** — 軽量。ただし Ubuntu 26.04 等のように非特権 user namespace が
   制限されている環境ではバイナリがあっても動かないため、実際に namespace を作れるか
   起動時にプローブして判定します。
2. **Docker** — bwrap が使えない環境向け (pi 公式もコンテナ化を推奨)。
   既定イメージは **`llm-launcher/coding-sandbox:1`** (`python:3.12-slim` に
   curl / git / procps を足した標準的な Linux 環境。`./scripts/coding-sandbox-build.sh`
   でビルド)。未ビルドなら `python:3.12-slim` へフォールバック (python3 は在る)。
   実行ディレクトリを rw ボリューム、スキルフォルダ / pi 実行環境を ro ボリュームで渡し、
   `--network host` で 127.0.0.1 のモデルサーバー / プレビューポートへ届くようにします。
   **pi の mount はパッケージ単体 + node バイナリのファイル mount** です
   (`/usr/local` ごと bind するとイメージの `/usr/local/bin/python3` が上書きされて
   「サンドボックスに Python が無い」になるため。2026-11-24 のベンチで両モデルとも
   python3 を見つけられず、検証が迂回した実害)。コンテナ内では pi をパッケージ内の
   解決済み実パスで実行します (ESM 相対 import がパッケージ構造を要求するため)。
   `--user` で launcher と同じ uid、`--init` でシグナル転送、コンテナ名は `llmcb-` 接頭辞
   (中断時は `docker rm -f`、launcher 再起動時は残骸を一掃)。
   イメージは settings.json の `coding.sandbox_image` で変更可 (明示指定はフォールバックしない)。
   **注意**: docker daemon が `/tmp` を共有しない構成 (systemd `PrivateTmp` 等) では
   `/tmp` 配下のデータディレクトリを bind できません。launcher のデータは通常
   ホーム配下 (`data/`) なので問題になりません。

どちらのバックエンドでも共通の隔離:

- **書き込みできるのは実行ディレクトリ `data/coding/runs/<id>/` だけ**
  (workspace / pi-home / sessions / home / logs は全部この中)。
  スキルフォルダと AGENTS.md は読み取り専用。
- `HOME` は実行ディレクトリ内を指し、本物の `~/.pi` / `~/.ssh` 等には触れません。
  pi の設定 (`PI_CODING_AGENT_DIR`) も実行専用の `pi-home/` で、
  `models.json` が launcher の起動したサーバーを OpenAI 互換プロバイダとして指します。
- bwrap は PID / UTS / cgroup 名前空間を分離、`--die-with-parent` で launcher 終了時に道連れ。
  `PI_OFFLINE=1` / `PI_TELEMETRY=0` で pi の自動ネットアクセス (カタログ更新等) も停止。
- **ネットワークは共有**します (127.0.0.1 のモデルサーバーへ届くため)。
  ファイルアクセスの隔離が主目的です。
- どちらも使えない環境では開始時に理由付きで拒否。
  やむを得ない場合のみサンドボックス OFF でも実行できます (隔離なし)。

pi 本体は `pi` (PATH) → `~/.local/bin/pi/pi` (pi.dev インストーラの配置) →
npm グローバルの順に解決。未導入なら画面の **「pi をインストール」** が
`npm install -g --ignore-scripts @earendil-works/pi-coding-agent` を実行します
(Node.js 22.19+ が必要)。`settings.json` の `coding.pi_command` で明示指定も可。

### ビューアー (2 実装を 1 画面で比較)

**履歴タブで実行を選んで「見て比較」** を押すとビューアーが開き、選んだ実装の
プレビューが自動起動します。ビューアーは A / B の 2 スロットで:

- 各ペインの **「起動」** が生成アプリをサンドボックス内で実行します
  (`backend/server.py` 等のエントリを自動検出。`PORT` 環境変数でポートを渡す)。
  バックエンドが無い実装は `frontend/` を launcher が静的配信。
- iframe は **launcher 同一オリジン中継** (`/api/coding/runs/<id>/proxy/…` /
  `…/static/…`) なので、LAN のスマホからでもそのまま表示できます。
  デフォルトプロンプトは「URL はすべて相対パス」を要求するため、アプリの
  `fetch("api/tasks")` 等がそのまま中継プレフィックス配下に解決されます。
- **プレビュー / ファイル** の切り替え: ファイル一覧からコードをその場で読めます。
  A/B 入替・再読込・停止も各ペインで操作できます。
- 上部に両実装の統計 (プロファイル / モデル / ツール数 / 出力トークン / 所要 / ファイル数)。

生成アプリはサーバー側ではサンドボックス内で動きますが、**ブラウザ上では
launcher と同一オリジン**で動く点には注意してください (信頼できる実装の比較用)。

### 外部 API ターゲット (クラウド等で実行)

実行タブの **「対象」** で「起動プロファイル (ローカル)」の代わりに
**「外部 API (OpenAI 互換)」** を選ぶと、ローカルサーバーの代わりに
クラウド等の OpenAI 互換 API でベンチを実行できます:

- **Base URL**・**API キー**・**モデル**・表示ラベル・コンテキスト長を指定。
  Base URL は**エンドポイントを丸ごと貼っても可** (`https://api.openai.com/v1/chat/completions`
  → `https://api.openai.com` に自動で畳む。`/v1` / `/models` も同様)。
- **モデルは自動取得して選択**: URL / キーの入力確定で `/v1/models` を自動 probe
  (debounce・再取得ボタン・「接続テスト」) し、**セレクトボックス**に一覧を入れて先頭を
  自動選択します。一覧に無いモデルを提供する API 向けに「一覧に無いモデルを手入力」も選べます。
- **コンテキスト長は 4 段階で解決** (API が返さない値は根拠を明示して補う):
  ① `/v1/models` のメタデータ (`context_length` / `max_model_len` / `context_window` 等)
  ② `/v1/models/{id}` の詳細 (OpenRouter / LiteLLM 等。一覧のみの API には投げない)
  ③ **公開カタログ [models.dev](https://models.dev)** (24h キャッシュ。プロバイダを
     base URL から判定してその実測値を優先、無ければ最頻値。`qwen4-max-preview` のような
     プレビュー版 / 日付スナップショットは基底モデル名に落として引く)。
     画面には「(models.dev カタログ …)」と根拠を表示
  ④ どれも無ければ「未取得 — 実際の値を入力すると保存されます」
  **実際の値を一度入力すればそのモデルの確定値として `settings.json` に保存**され、
  次回から自動適用されます。以前の手書き推定表は値が誤りやすかったため廃止し、
  正確なカタログ源に置き換えました (例: qwen3.8-max / glm-5.3 / deepseek-v4.1-flash は
  いずれも 1,000,000 で、旧推定表の 131072 / 128000 は誤りだった)。
- **thinking は「実測」で確定できます**: サーバーが effort 語彙
  (`supported_reasoning_efforts`) を公開すればその段階を表示 (ローカルと同じ根拠)。
  **DashScope / Token Plan / OpenAI など `/v1/models` が id しか返さない API は
  公開情報からは判定できない**ため、**「パラメータを実測」ボタン**を用意しました —
  不正な `reasoning_effort` を 1 回送り、検証する API が返すエラー本文の許容値一覧
  (例: `must be one of low, medium, xhigh`) から語彙を確定します。一覧を返さない
  API は候補を 1 つずつ送って 200/4xx で判定 (最大 7 リクエスト)。**不正値でも 200 を
  返す API は「語彙を検証しない」と正直に表示**します (見かけ上の語彙を作らない)。
  実測結果は `settings.json` の `coding.external_models` に保存され、次回から自動適用。
  配線は語彙があるサーバーにはローカルと同じ語彙配線 (off を `enable_thinking=false` /
  `reasoning_effort="none"` で確実に切る)、語彙の無い API には OpenAI 標準
  `reasoning_effort` のみ (`chat_template_kwargs` は送らない。プロバイダが対応しない
  段階はエラーになります)。
- **API キーの扱い**: 履歴 (`data/coding.json`) にはマスク (先頭 4 文字 + 末尾 2 文字)
  だけ保存し、実キーは実行中メモリのみ。pi に渡す `pi-home/models.json` には
  実行中だけ実キーを書き (0600)、**完了 / 失敗 / 中断後に自動で消去**します。
  再実行時はキーの再入力が必要です。ブラウザの localStorage にも保存しません。
- 外部実行は GPU を使わないため **実走排他ロックを取りません**
  (ローカルのベンチ / キャリブレーションと共存可能。ただしコーディングベンチ
  自体の同時実走は 1 件)。`auto_start` / `stop_after` は無効です。
- API からは `POST /api/coding/runs` に `profile_id` の代わりに
  `external: {base_url, api_key?, model?, name?, context_window?}` を渡します
  (両方指定 / 両方省略は 422)。

### AI 評価 (2 実行の定量診断)

**「AI評価」タブ** で完了済みの 2 実行を選ぶと、定量メトリクス比較に加えて
**judge モデルによる実装内容の診断** を実行できます:

- 選択はビューアーと共有 (A/B ドロップダウン・入替)。選ぶと即座に
  メトリクス比較表 (実装時間 / ターン / トークン / ツールミス等) が出ます。
- **judge モデル** は「起動プロファイル (ローカル・要起動)」または「外部 API」を選択。
  **外部 API でも実行タブと同じ自動取得** (URL / キー入力で `/v1/models` を probe →
  モデルをセレクトから選択、一覧に無ければ手入力) が使えます。thinking 段階も指定可能です。
- 「AI で定量評価」を押すと、両実行の **メトリクス + 要件プロンプト + 実装ファイル内容**
  (1 実行あたり最大 160K 文字・大きいファイル優先で切り詰め) を judge に渡し、
  **6 軸 (要件充足 / 正確性・堅牢性 / コード品質 / フロントエンド品質 / 自己検証 / 効率)
  の 0-100 スコア・根拠・欠陥リスト (severity / ファイル / 内容)・長所・総合判定
  (A/B/tie + 確信度)・所見** を構造化 JSON で得ます。
- 結果はスコアバー比較表 + 欠陥リスト + judge 生出力で表示。評価自体も履歴
  (`data/coding_evals.json`・最大 60 件) に保存され、後から閲覧・削除できます。
- ローカル judge は GPU 実走排他ロックをベンチと共有 (外部 judge は不要)。
  judge の応答が JSON でない / トークン上限で打ち切られた場合は失敗として記録。
- API: `POST /api/coding/evals` `{run_a, run_b, judge: {profile_id | external}, thinking?, timeout?}` /
  `GET /api/coding/evals` / `GET・DELETE /api/coding/evals/{id}`。

### 履歴・API

履歴は `data/coding.json` (最大 50 件)、実装ファイルと pi ログは
`data/coding/runs/<id>/` に残ります。再実行 (設定をフォームに読み込み)・
削除 (実装ファイルも削除)・一括クリア・中断が可能。launcher 再起動で
中断したジョブは `lost` に回復します (ベンチ / キャリブレーションと同じ)。
同時実走は 1 件で、スループットベンチ / キャリブレーションと相互排他です
(**外部 API ターゲットの実行は GPU を使わないため排他ロックの対象外**)。
AI 評価の履歴は `data/coding_evals.json` (最大 60 件) です。

**メトリクス比較**: 各実行はフェーズ別に **実装時間 / ターン数 / ツール呼び出し数 /
ツールミス数 (pi の引数検証エラー等・エラー率) / 生成・入力トークン数 /
平均思考 (生成) 時間 per ターン (アシスタント応答の生成開始〜完了) / 平均ターン時間
(ツール実行込み) / 平均 TTFT / 平均デコード速度 (tok/s) / 生成ファイル数** を記録します。
履歴タブの「比較」チェックで最大 6 件を選ぶと **実行を列にした比較表** が出て、
時間・ミスは少ない方 / デコード速度は速い方を緑で強調します (先頭選択が基準)。
ビューアーでも A/B 両方を選ぶと同じ比較表がペーンの上に表示されます。
ツールを正しく使えずファイルが生成されなかった実行 / 出力トークン上限で打ち切られた
ターンは警告バナーで明示されるので、「速いが作れない」と「遅いが作れる」を
数字と成果物の両方で比べられます。

API は `/api/coding/*` (権限キー `bench`): `assets` (デフォルト資材) /
`status` (pi・サンドボックス状態) / `pi/install` / `runs` (一覧・開始) /
`runs/{id}` (詳細・cancel・削除) / `runs/{id}/files` / `runs/{id}/file?path=` /
`runs/{id}/log?phase=` / `runs/{id}/transcript?phase=` (出力タイムライン) /
`runs/{id}/stream` (SSE ライブ配信) / `runs/{id}/preview` (起動・停止) /
`runs/{id}/proxy/{path}` (中継) / `runs/{id}/static/{path}` (静的配信) /
`external-check` (外部 API 接続テスト) / `evals` (AI 評価の一覧・開始) /
`evals/{id}` (詳細・削除)。

## 簡易画面 `/simple`

`http://<host>:8036/simple` は **ロール `user` のユーザー専用** (ログインするとその画面しか開けない) のページです。管理画面 (`/`) 側でロールを `user` にしたアカウントは、ログイン成功時に自動的に `/simple` へリダイレクトされます。

- 表示されるのは **プロファイル編集の「簡易画面に表示」(`simple_visible`) を ON にしたものだけ** (オプトイン)。一覧のカードは「▶ 起動する / ■ 停止する」の 1 ボタン + 小さな状態バッジ (稼働中 / 起動中 / 停止中) だけ。**カードをタップ (または「▶ 起動する」) すると全画面の大きな表示に切り替わり、他のカードも一覧もすべて隠れます** (音楽プレイヤー風: 中央に `稼働中` / `停止中` の大文字 + 稼働中だけ跳ねるイコライザ、下に「■ 停止する / ▶ 起動する」と「← 一覧に戻る」だけ)。開いたサーバーはセッション中そのまま、**1 台だけ稼働中のときは読み込み時に自動で全画面へ**展開します («← 一覧に戻る» で解除)。設定値・ログ・ホスト情報・API キーは一切渡しません
- **ログイン / ログアウト / セッション切れは管理画面と同じ `/` のログイン画面**を使います (`/simple` 側に別の認証フォームは置きません)。ログアウトやセッション切れでは `/` へ戻り、理由 (「ログアウトしました」等) を 1 回表示します。ロール `user` なので `/` でログインし直すと再び `/simple` へ戻ります
- **異常は全画面警告**になりますが、対象は **そのユーザーが自分で起こした (`/simple` の「▶ 起動する」/ 管理画面の起動・再起動) 現在のインスタンス**が `failed` (起動失敗) / `lost` (通信不能) になったときだけです。ベンチマークの自動起動や他のユーザー (管理者) の起動、起動者情報を知らない以前の履歴では警告せず、**そのサーバーが今まさに稼働中なら、過去の異常終了を警告しに行くこともありません** (自分の起動分だけなので「もう一度起動する」が正しい案内になります)。警告中は画面いっぱいの赤い警告 + 警告音 (30 秒ごとに再通知) + **管理者が設定した連絡先メッセージ** (例: とまらないときは 内線 1234 へ) を表示、「今は様子を見るだけ」で 90 秒だけ閉じます
- **メモリ逼迫 (`/api/oom` の state=crit) だけは例外**で、サーバーの起動者に関係なくマシン全体の異常として常に警告します
- 5 秒間隔の自動更新 (中身が変わらなければ書き換えない = イコライザ / 登場アニメーションが毎周期最初に戻らない・押下中のボタンは組み直さない。2026-11-24)。API は `GET /api/simple` / `POST /api/simple/start` / `POST /api/simple/stop` の 3 本だけで、`simple_visible` OFF のプロファイルは start/stop しても `404`
- **縦が足りない環境でもスクロール不要**: 全画面表示 (プレイヤー / 警告) は円盤・状態文字・ボタン高・余白をビューポート高さに連動 (`clamp` + `dvh`) させて自動で縮めるので、横画面スマホ (例: 640×360) でも「■ 停止する / ← 一覧に戻る」まで 1 画面に収まります。一覧側も高さ 560px 以下ではカードとボタンが詰まります (デスクトップ / 縦長スマホの見た目は従来どおり)


## 認証・ユーザー管理

既定で認証が **ON** です。`/api/*` はログイン前だと `401 {"detail":"ログインが必要です","code":"unauthorized"}` を返し、トップ画面 (ログイン / 管理者作成フォーム) だけが開けます。

- **初回セットアップ**: ユーザーが 0 人のとき、最初の 1 人だけ `POST /api/auth/setup` で管理者を作成できます (作成 = 自動ログイン)。以降の setup は `403`。表示名は未指定ならユーザー名になり、画面右上アバターの頭文字に使われます (表示名の変更は ユーザー管理画面から)。CI 等で先回りして作りたい場合は `LLM_LAUNCHER_ADMIN_USER` / `LLM_LAUNCHER_ADMIN_PASSWORD` を設定して起動 (ユーザーが存在する場合は無視され、上書きもしません)
- **画面右上のアカウントチップ**: ヘッダにはアバター 1 個だけを出し、クリックで開く吹き出しに 表示名 / `@ユーザー名` / ロールバッジ / ホスト名 / IP / ログアウト (管理者は「ユーザー管理」へのリンク) をまとめます。アバターの色はロール (管理者=紫 / メンテナー=青 / ユーザー=緑)。閉じるのはアバターの再クリック・外側クリック・`Esc`・タブ切り替え。認証 OFF (`--no-auth`) では人型アイコンになり、ログアウト行の代わりにその旨の注記を出します
- **セッション**: ログイン成功時に `llm_session` Cookie (ランダム 32 バイトのトークン、`HttpOnly` / `SameSite=Lax` / `Path=/`、HTTPS アクセス時は `Secure`) を発行。既定の有効期限は 12 時間、ログイン画面の「ログイン状態を保持する」で 30 日。セッションは `data/sessions.json` に保存するのでサーバー再起動後も維持されます。ログアウト / パスワード変更 / アカウント無効化 / 削除で失効
- **パスワード**: PBKDF2-HMAC-SHA256 (200,000 反復) + 16 バイトソルト。`data/users.json` には `pbkdf2_sha256$反復回数$ソルト$ハッシュ` の形で保存し、平文は一切書きません。比較は `hmac.compare_digest`、ログイン失敗が 5 回続くと 30 秒ロック (429)、失敗時はユーザー名の存在を匂わせるメッセージを出しません
- **ロール** (3 段階):
  - `admin` (管理者): 全機能 + ユーザー管理 + ロール権限の設定
  - `maintainer` (メンテナー): 起動 / 停止 / 再起動、`/api/state` 閲覧は常に可。それ以外は管理者が ON/OFF を切り替える機能キーで、既定は **ON** = ダッシュボード / 起動ログ / セッション履歴 / プレイグラウンド / 設定値の閲覧、**OFF** = ベンチマーク / キャリブレーション / インストール / モデルDL / モデル管理 / プロファイル編集 / バックエンド設定 / OOM 対策の設定 / ユーザー管理。変更は `GET/PUT /api/roles/maintainer` (ユーザー管理画面のロール権限カード)
  - `user` (ユーザー): **`/simple` 画面だけ**。通常 API は 403 (`/api/simple*` と自分のパスワード変更のみ可)。ログイン時に `/simple` へリダイレクト
  - 最後の管理者が自分自身を削除 / 無効化 / 降格するのは 409 で拒否。ロール権限は `data/settings.json` の `roles` / `simple` に保存し、`GET /api/roles` で一覧できます
- **権限の効き方**: サーバー側は `request.state.perms` で API を絞り、`dashboard` OFF ならホスト詳細を、`config.read` OFF なら設定値・コマンド・ログパスをレスポンスから落します。Web UI は `GET /api/auth/status` が返す `role` / `perms` / `simple_only` でタブとボタンを隠すので、**見えないもの＝叩っても 403** が揃います
- **API キー** (任意): 各ユーザーに 1 本。`Authorization: Bearer llm_<40桁の16進>` を送ると Cookie なしで API を叩けます。ロール制限はそのまま適用。平文は保存せず SHA-256 ハッシュのみ記録、**発行 / 再生成したときだけ 1 回表示**されます。再生成ですぐに旧キーが無効化、失効 (DELETE) も可能
- **認証を切る**: `uv run llm-launcher --no-auth` または `LLM_LAUNCHER_AUTH=0`。全 API が認証なしで使えます (開発・単機検証用)。この状態ではユーザー管理 API は `400` を返し、Web UI のユーザータブは案内表示になります

保存先 (いずれも `data/` 配下、`0600` で作成。`data/` は `.gitignore` 済み):

| ファイル | 内容 |
| --- | --- |
| `data/users.json` | ユーザー (パスワードハッシュ / API キーの SHA-256 ハッシュ / ロール / 有効フラグ) |
| `data/sessions.json` | ログインセッション (セッショントークン・有効期限・ユーザー ID) |

## API (スクリプト等からも操作可能)

- `GET /api/auth/status` — 認証設定とログイン状態 `{auth_enabled, needs_setup, authenticated, is_admin, user, role, perms, simple_only}` (認証 API 自体は常に認証不要)。`perms` は capability 名の真偽値、`simple_only` はロール `user` (通常 API が全部 403) のとき true
- `POST /api/auth/setup` `{username, password}` — 初回のみ管理者作成 (201 + 自動ログイン)
- `POST /api/auth/login` `{username, password, remember?}` / `POST /api/auth/logout` — ログイン / ログアウト (ロール `user` は管理画面側が `simple_only` を見て `/simple` へリダイレクト。`/simple` 側のログイン / ログアウト / セッション切れはこの `/` のログイン画面を使う)
- `POST /api/auth/password` `{current_password, password}` — 自分のパスワード変更 (全セッション失効 + `relogin: true` を返す)
- `GET/POST/PUT/DELETE /api/users[/{id}]` — ユーザー管理 (管理者のみ)。POST `{username, password, display_name?, role?, enabled?}` (`role` = `admin | maintainer | user`)、PUT は部分更新、`POST /api/users/{id}/password` `{password}` でリセット、`POST /api/users/{id}/apikey` で発行 / 再生成 (平文は 1 回のみ返す)、`DELETE /api/users/{id}/apikey` で失効
- `GET /api/roles` — (管理者) capability 一覧と現在のロール設定 `{caps, roles, simple, simple_profiles}`
- `GET/PUT /api/roles/maintainer` — (管理者) メンテナーの開示機能。PUT `{perms: {<cap>: bool}}` (管理者自身とユーザーロールの権限は変更不可)
- `PUT /api/roles/simple` — (管理者) 簡易画面に出す連絡先メッセージ。PUT `{contact}`
- `GET /api/simple` — (ロール user) 表示対象プロファイルの状態と警告 `{hostname, contact, server_time, servers:[{profile_id, profile_name, sid, state, ready, since}], alerts:[{id, kind, sid, profile_id, profile_name, detail, at}]}`。`state` = `running | starting | stopping | stopped`、`kind` = `failed | lost | memory`。サーバー起因の `alerts` は **そのユーザーが自分で起こした (`/api/simple/start` / 管理画面の起動・再起動) 現在のインスタンス** (failed / lost) だけを対象に出します (ベンチマークの自動起動や他人の起動、過去の履歴、いま稼働中のインスタンスは対象外)。`memory` は起動者に依存しないライブ判定なので常に出ます
- `POST /api/simple/start` `{profile_id}` / `POST /api/simple/stop` `{session_id}` — (ロール user) 表示対象だけの起動 / 停止 (それ以外は 404)

- `GET /api/state` — 全体状態 (バックエンド / プロファイル / セッション)
- `GET /api/system` — ホスト / GPU スナップショット (ホーム画面用)。`/proc` と `nvidia-smi` を追加依存なしで読取。返り値 `{host:{cpu_count,load,uptime,memory,disk,...}, gpus:[{index,name,util,mem_used_mib,mem_total_mib,temp,power,power_limit}], error}`。非 NVIDIA 環境では `gpus:null`。GPU は 4 秒 TTL + single-flight キャッシュ
- `GET/POST/PUT/DELETE /api/profiles[/{id}]` — プロファイル CRUD。ボディは `{name, backend, values, on, extra_args, env, cwd, command, custom_only, note}`。`on` は各フラグの送信 ON/OFF (`{field_key: bool}`、**省略 = 旧来動作: 値があれば送信**)。旧 configs ボディは平坦化して互換受理
- `GET /api/profiles/setup-options` — プロファイル作成 + キャリブレーションのみウィザード (`/setup?flow=profile`) の読み取り専用選択肢 `{installable, installed:{bid:bool}, strata:{表+configs+venv_ready}, maya:{同}, cache_dir, busy}`。`installable` は `/api/installs` と同じ選択表、`strata` / `maya` は `/api/installs/{strata,maya}-model` と同じ中身 (表の単一の源は submodule)。ジョブ履歴 / ログは含まない。権限キー `profiles.edit` (`install` 不要)
- `POST /api/sessions` `{profile_id, force?}` — 起動 (バックエンドはプロファイルに従う。ポート衝突は 409、`force` で回避可)。空きメモリが予約値を大きく下回ると **メモリガードが 409 で起動を拒否** (同じく `force: true` で強制起動)。起動したユーザーと経路を `started_by` / `started_by_name` / `started_via` (`ui` = 管理画面、`simple` = 簡易画面、`bench` = ベンチマークの自動起動、`coding` = コーディングベンチの自動起動) としてセッションに記録し、簡易画面の警告判定に使う
- `POST /api/sessions/{id}/stop` / `restart` (`{force?}`)、`GET /api/sessions/{id}/log?cursor=` — 停止 / 再起動 / ログ (再起動時もメモリガードが働くため `{force:true}` を送れます)
- `GET /api/sessions/{id}/parallel` — ホームのプレフィル・デコード速度グラフ用中継。稼働中サーバーのメトリクスを launcher 同一オリジンで取得し `{server, live, history, slots}` に正規化して返す (ブラウザ直叩きの CORS / API キー問題を回避)。取得元はバックエンド別: `llm-server` / Strata / Strata (fork) / Maya / Basalt / FreeToken (新エンジン) = JSON `/metrics` (+ `llm-server` / Basalt / FreeToken は `/slots`)、vLLM / SGLang = Prometheus `/metrics` (counter 差分 / gauge。SGLang は `--enable-metrics` 必須)、llama.cpp = `/slots` + Prometheus `/metrics` (`--slots` / `--metrics`。スロット別 tok/s は `n_decoded` の差分)、FreeToken 旧エンジン = `/v1/stats` (`throughput.decode_tps` / `prefill_tps`)。`history.tok_s` / `history.prefill_tok_s` は直近 60 秒履歴、`history.active` はアクティブ数 (処理中リクエスト本数) のポーリング毎履歴。この中継は平均アクティブ数 (1 日窓) の蓄積も 1 点進める。権限キー `dashboard`
- `GET /api/sessions/{id}/meminfo` — ホームの GPU VRAM / Host RAM 割り当て内訳グラフ用中継。FreeToken / FreeToken (fork) / `llm-server` の `/v1/meminfo` を正規化し、GPU 単位の `gpus[].parts` (`weights`, `kv`, `swa`, `drafter`, `moe`, `mamba`, `overhead`, `residual`, `free`) および `llm-server` の `host_ram` (`parts`: `weights`, `kv`, `moe`, `engram`, `overhead`, `other`, `free` と 3 層 MoE 配置 `tiers`) を返す。権限キー `dashboard`
- `GET /api/sessions/{id}/parallel/daily` — **平均アクティブ数 (1 日窓)**。リセット時刻 (既定 00:00、ローカル) 起点の `{window_start, avg, peak, peak_at, minutes, samples, buckets:[[分頭UNIX秒, その分の平均, サンプル数],...], reset_time, now}`。`peak` / `peak_at` は 1 分平均の最大とその分頭時刻 (同値は最早)。launcher が背景で数秒毎にサンプリングして 1 分バケットに蓄積 (ダッシュボードを閉じていても収集)。平均は観測できた分の平均の平均 (停止中の分は含めない)。**プロファイル鍵 + `data/parallel_daily.json` 永続化**なのでサーバー再起動 / launcher 再起動を跨ぐ。権限キー `dashboard`
- `POST /api/sessions/{id}/parallel/daily/reset` — 1 日窓の手動リセット (今この時点から新しい窓を開始。次の自動リセットは次のリセット時刻)。返り値は GET と同じ形。権限キー `dashboard`
- `GET/PUT /api/parallel/daily/settings` — 平均アクティブ数のリセット時刻 `{reset_time:"HH:MM"}` (00:00–23:59、ローカル)。毎日その時刻に窓が自動で進む。権限キー `dashboard`
- `GET /api/oom` — OOM 対策の状態スナップショット `{enabled, score_adj, min_available_gb, guard_mode, reapply, swift_stop, can_lower, helper, self_applied, self_via, self_error, self_score, self_unit, oomd, oom_kills, state, available, reserve, used_pct, verdict, level, install_hint}` (`level` = `ok|warn|off`、`state` = `ok|warn|crit`)
- `POST /api/oom` `{設定の一括/部分更新}` — 保存してその場で再適用 (launcher 自身 + 起動中セッションのツリー)。未指定キーは現状維持、範囲外はクリップ。返り値は `GET /api/oom` と同じ形
- `GET /api/backends/{id}` ... バックエンド設定・再検出
- `GET /api/hf-models[?refresh=1]` — HF Hub キャッシュスキャン結果 (`{cache_dir, exists, models:[{repo_id, snapshot, revision, has_weights, gguf:[{name,size}], basalt:[{name,size}]}]}`)
- `GET /api/models[?refresh=1]` — **全バックエンド横断のモデル棚卸し** (モデル管理タブ)。HF キャッシュ / model_data / Strata-data / Maya-data の重みを束ねた `{models:[{id, kind:"repo"|"dir", source:"cache"|"data"|"strata-data"|"maya-data", name, repo_id, path, size_bytes, mtime, formats, delta:{kind,format,source_model}|null, banks:[{name,path,size_bytes,tp}], backends:[対応モデル表 (docs/models.md / 静的 model_list) に掲載されたバックエンド], used_by:[{id,name,backend}], running, affected_configs, note}], backends:[{id, name, cloned, wizard, supported:[{name, repo_id, include?, downloaded, entry_id}], note}], dirs:[{path, label, source, exists}], disks, cache_dir}`。`dirs` の `source` はモデル一覧の置き場フィルタ (UI の「すべての置き場」チップ) と突き合わせるキーで、チップは `label` (実在のフォルダ名 `Freetoken-data` / `Strata-data` / `Maya-data` 等) を出す (2026-12-06 報告: 「データフォルダ」一般是称でなく実在名)。起動 config JSON (strata-*.json / maya-*.json) はプロファイル側なのでエントリにしない (削除ガードの参照解決にだけ読む)。FreeToken (fork) のエキスパート bank sidecar (`<org>--<name>-ftw-banks*`) は独立エントリにせず元モデルの `banks` に併記 (容量も実体込み・削除は元エントリと一緒に)。hf 2.x の内部 (`.locks` / `blobs` / `CACHEDIR.TAG`) はモデルとして出さない。Qwen4-35B-A3B の置き場 (strata_control/qwen4_family.py の規約: `models/<family>` が家系フォルダ = 共通ファイル + 量子化ごとの shard1 / trunk view、`packs/<family>-<quant>` が量子化ごとの pack) は家系 1 エントリにまとめ、pack は `strata_packs` として併記、共通ファイル (PLE テーブル / mmproj / expert-profile / mtp-rt) は `shared` として区分 (容量は家系込み・削除は家系の `paths` に pack を足して一緒に消える)。**LoRA / デルタパック** (Qwen4-35B-A3B-Loop のようにベースモデルの一部分だけを変える 0.1 GB 級の重み) は safetensors の `__metadata__` (r_lora / r_mix / `*_loop_*`) を読んで `delta` として立て、UI は量子化形式 (BF16 等) でなく「LoRA デルタ」/「Loop デルタ」と表示する (2026-12-06 報告: BF16 ラベルが誤解を招いた)。権限キー `install`
- `DELETE /api/models` `{id, force?}` — 棚卸しエントリの削除。**稼働中サーバーが参照 → 409 / 参照プロファイルあり (force 無し) → 409 / ダウンロード中の保存先 → 409 / 未知 ID → 404**。パスは直接受け取らず棚卸しから解決し、置き場ルート (HF キャッシュ / 各データフォルダ) 配下だけ削除する (config JSON は削除対象外)。返り値 `{ok, freed_bytes, deleted}`。権限キー `install`
- `GET /api/playground/{session_id}/models` — そのセッションの OpenAI 互換 API (`/v1/models`) への透過プロキシ (プレイグラウンド用。ブラウザからの CORS を回避)
- `POST /api/playground/{session_id}/chat` — `/v1/chat/completions` への透過プロキシ。ボディ `{messages, model?, stream?, temperature?, top_p?, max_tokens?}`。`stream:true` (既定) は SSE をそのままストリーム返却。このとき launcher は `stream_options:{include_usage:true}` を付与し、ストリームの最終チャンクに usage (トークン数) を含めさせてプレイグラウンドの生成速度 (tok/s) 統計を正確に表示する。`stream` フラグを無視するサーバーへのフォールバックあり (SSE→JSON 集約 / JSON→SSE 組替)
- `GET /api/calibrations` — キャリブレーション履歴 `{jobs:[...], active:id|null, supported:["freetoken","freetoken-fork","maya","strata","strata-fork"]}`。`POST /api/calibrations` `{profile_id, restart_after?}` で開始 (Maya / Strata / FreeToken。同時 1 件なので実行中は 409、同一プロファイルの稼働サーバーは停止して GPU を独占。`restart_after` は完了後にサーバーを起動し直す)、`GET /api/calibrations/{id}` (ステータス `queued|running|done|failed|cancelled|lost` / `step` / `steps` / `error` / `report`)、`GET /api/calibrations/{id}/log?cursor=` (ライブログ末尾)、`POST /api/calibrations/{id}/cancel`、`DELETE /api/calibrations/{id}`。権限キー `calibrate` (既定 OFF)。`report` は Strata なら `{settings, before_args, after_args, application_record, applied}`、Maya なら `{tuned, backend}`、FreeToken なら `{tuned, backend, applied, settings, improvement_pct, latency}`
- `GET /api/bench-profiles` — 保存済みベンチプロファイル `{profiles:[{id,name,params,created_at,updated_at}]}`。`POST /api/bench-profiles` `{name, params}` で作成、`PUT /api/bench-profiles/{id}` で更新、`DELETE /api/bench-profiles/{id}` で削除。`params` は `POST /api/benchmarks` と同じ設定 (起動 `profile_id` を含む)。権限キー `bench`
- `GET /api/benchmarks` — ベンチ履歴一覧 `{runs:[...], active:id|null, exclusive_owner:""|"bench:<profile>"|"calibration"}`。`POST /api/benchmarks` `{profile_id, model?, endpoint?, stream?, mode?("loop"|"stagger"; stagger=前の本がデコード中に次のプロンプトを送るインタリーブ。1 段=本数に正規化), gap_s?(stagger の送信間隔秒 0.1〜60・既定 2), concurrency:[..], num_prompts, input_len, output_len, temperature?, warmup, request_timeout, ready_timeout, auto_start, stop_after}` で実行開始 (未起動プロファイルは auto_start で自動起動。同時 1 件で、**実行中のキャリブレーションとは相互に排他** — 同じ GPU を掴むため 409)、`GET /api/benchmarks/{id}` (進捗 `progress` とステージ結果 `stages` 付き)、`POST /api/benchmarks/{id}/cancel`、`DELETE /api/benchmarks/{id}`、そして **`DELETE /api/benchmarks` (履歴の一括クリア)** — 実行中 / 待機中の 1 件は残して完了系だけを消し、`{ok:true, removed:N}` を返します。ステージ結果は `{concurrency, mode("loop"|"stagger"), gap_s(stagger のみ), ok, fail, aborted, rps, out_tps, total_tps, ttft:{avg,p50,p90,p99,...}, latency:{...}, decode_tps:{...}, errors:[...], series:[{t,done,ok,fail,tok,inf,win,agg,avg,dec}], series_decimated:bool}`。**`series` は計測中の 1 秒刻み経時記録** (`t`=ステージ開始からの秒、**`agg`=直前窓の生成 tok/s 合算 — SSE の content 到着を即时計数 (est_tokens) した合計の窓差分で、「その 1 秒に実際に生成されたトークン」そのもの。リクエスト完了を待たずに値が載る**、`win`=完了確定トークンの窓差分 (旧定義・互換のため継続記録)、`avg`=累積 tok/s、`inf`=インフライト数、`dec`=その時点までの decode tok/s 完了分平均・未完了なら null) で、実行中は `progress.series` としてライブに読めます。チャートは `agg` 優先で描画し、`agg` を持たない更新前の古い履歴のみ `win/inf` (リクエスト当たり) にフォールバック。ステージ結果には他に **`reqs:[{s,a,d,e,n,g?,st?,tx?,tx2?,txn?,fr?}] (g=停止区間の [開始,終了] 組・st=その本 の停止合計秒)` (リクエスト単位のフェーズ列: s=送信 a=最初のトークン d=最後のトークン e=確定 n=チャンク実測トークン数、段開始からの秒。非ストリームは a=null。256 件超は等間隔間引きで `reqs_truncated:true`)** を持ち、実行中は `progress.reqs` (e=null の行 = まだ走行中) としてライブ表示 (スイムレーン) できます。**各行にはデコード出力 (実際に生成されたテキスト) も記録されます: `tx`=生成テキスト (長い場合は先頭半分) / `tx2`=末尾半分 (先頭 + 末尾に切り詰めた時のみ) / `txn`=切り詰め前の全文字数 / `fr`=finish_reason (`stop`=モデルが自然終了 / `length`=max_tokens で打ち切り)。「出力が止まらない不具合か」を結果だけで判断できるよう、自然停止か長さ上限かを明示します (EOS 無視 ON の実行が `length` で終わるのは想定どおり)。保存量は 1 本あたり最大 4000 文字・段あたり概算 24 万文字に自動抑制 (リクエスト数が多い段は 1 本あたりの上限が縮む)。中断で打ち切られたリクエストも途中までの生成が残ります。記録機能の追加前の古い履歴には `tx` が無く、UI はその旨を注記します。段完了時にサーバーが JSON `/metrics` (strata 系: `requests[].time` / `prompt_ms` / `first_engine_token_s`) を公開していれば、各行に **`arr` (サーバー到着) / `q` (キュー待ち秒 = サーバー側TTFT − prompt_ms) / `p` (プレフィル秒)** が付与され (送信時刻 + `usage.prompt_tokens` の貪欲突合)、`phase_metrics:"strata"` となる (非対応サーバーは `null` で、待ち区間は分割されない)。ライブ行の decode 主指標は `progress` の `dec_sum` / `dec_n` (確定値と同じリクエスト毎算術平均の分子・分母) から算出。上限 (既定 180 点) を超えると等間隔のまま間引き、`series_decimated:true` を残します。**中断は実行中のストリームも即座に打ち切ります** (打ち切ったリクエストは ok/fail のどちらにも数えず `aborted:true`)。`total_tps` は全応答に `usage.prompt_tokens` があるときだけ算出 (`null` = 入力トークン未取得)。非ストリーム (`stream:false`) では TTFT / decode tok/s / 最大停止は測れません
- `GET /api/coding/assets` — コーディングベンチのデフォルト資材 `{skills_dir, agents_path, extension_path, backend_prompt, frontend_prompt, skills:[{name,description,dir}]}` (無いときは生成して返す)
- `GET /api/coding/status` — `{pi:{available,command,version,package,install}, sandbox:{bwrap,hint}, active, exclusive_owner}`。`POST /api/coding/pi/install` で pi の npm インストールジョブを開始
- `GET /api/coding/runs` — コーディングベンチ履歴 `{runs:[...], active, exclusive_owner}`。`POST /api/coding/runs` `{profile_id, name?, model?, skills_dir?, agents_path?, backend_prompt?, frontend_prompt?, thinking?, phase_timeout?, ready_timeout?, auto_start?, stop_after?, sandbox?}` で開始 (空の資材指定はデフォルトで補完。pi 未導入 / bwrap 未導入 (sandbox ON) / 実走排他衝突は 409)。**`profile_id` の代わりに `external: {base_url, api_key?, model?, name?, context_window?}` で外部 OpenAI 互換 API を対象にできる** (両方指定 / 両方省略は 422。外部実行は実走排他ロック不要・auto_start/stop_after 無効・API キーはマスク保存 + 実行後破棄)。`GET /api/coding/runs/{id}` / `POST …/cancel` / `DELETE …/{id}` (実装ファイルも削除) / `DELETE /api/coding/runs` (完了分の一括クリア)
- `POST /api/coding/external-check` `{base_url, api_key?, model?}` — 外部 API の接続テスト (`/v1/models` を叩き `{ok, models, model_cards, error, status, warning?}` を返す。`model_cards` は `context_length` / `context_source` (`api`/`guess`/`saved`) / `supported_reasoning_efforts` を含む。キーは保存しない)
- `POST /api/coding/external-capabilities` `{base_url, api_key?, model}` — **reasoning_effort の語彙を実測** (`{efforts, validated, unknown, requests, note}`。不正値 1 回で確定する API は 1 リクエスト。結果は自動保存され次回から適用)
- `POST /api/coding/external-model` `{base_url, model, context_length}` — コンテキスト長の確定値を保存 (次回の接続テストで `context_source: "saved"` として適用)
- `GET /api/coding/evals` — AI 評価履歴。`POST /api/coding/evals` `{run_a, run_b, judge: {profile_id | external:{base_url, api_key?, model?}}, thinking?, timeout?}` で 2 実行の定量診断を開始 (完了済み実行のみ・同一実行は不可。ローカル judge は要起動 + 実走排他ロック共有、外部 judge はロック不要)。`GET /api/coding/evals/{id}` / `DELETE /api/coding/evals/{id}` (実行中は削除不可)
- `GET /api/coding/runs/{id}/files` — workspace のファイル一覧 `{files:[{path,size}]}`。`GET …/file?path=` でテキスト取得 (512KB 上限・トラバーサル拒否)。`GET …/log?phase=backend|frontend|preview` で pi ログ末尾。`GET …/transcript?phase=backend|frontend` でモデル出力履歴 `{messages:[{i,ts,text,thinking,tools:[{name,args}],tokens_in,tokens_out,stop_reason,error}], total, truncated, missing}` (生 JSONL の message_end から抽出。本文 4MB 上限)
- `POST /api/coding/runs/{id}/preview` `{command?}` — 生成アプリのプレビュー起動 (エントリ自動検出 → サンドボックス内で `PORT` 付き実行。バックエンド無しは `frontend/` 静的配信)。`DELETE …/preview` で停止。`GET/POST/… …/proxy/{path}` が起動中アプリへ透過中継 (iframe を同一オリジンに保つ)、`GET …/static/{path}` が静的配信。権限キーはすべて `bench`
- `PUT /api/backends/{id}`、`POST /api/backends/{id}/detect` — バックエンド設定・再検出
- OpenAPI ドキュメント: `GET /api/docs`

## OOM 対策 (重い CLI と同居させる環境向け)

モデルインスタンスは RSS が最大のことが多く、空きが数 GB を切った瞬間にカーネルの OOM killer の一番の犠牲者になります。llm-launcher は次の多重で守ります (設定は `data/settings.json` の `oom`、UI は「バックエンド設定 → 🛡 OOM 対策」)。

- **起動前メモリガード** — `MemAvailable` が予約 (`min_available_gb`、既定 8 GB) を大きく下回ると起動を拒否 (`guard_mode: "block"` が既定)。`"warn"` は警告のみ、`"off"` は無効。拒否時は API が 409 を返し、`force: true` で強制起動できます
- **oom_score_adj の引き下げ** — 既定 -700 を起動ツリー (モデル本体 + 後から湧く scheduler / worker) と launcher 自身に適用し、kill 順を後回しにします
- **定期再適用** — バックエンドが起動後に増やした subprocess へも数分おきに再適用します (`reapply`)
- **逼迫時の safety stop** — `swift_stop: true` にすると、critical な逼迫で launcher 側が最も新しく起動したセッションを安全停止します (カーネルに kill されるより軽い障害で復旧できます)
- **OOM kill の推定** — SIGKILL / exit 137 と cgroup `memory.events` の `oom_kill` 増分から「OOM kill の可能性」をセッションカードとログに表示します
- **キャリブレーションも保護対象** — Maya / Strata のキャリブレーションはエンジンを子プロセスとして起動し、DS4 の `--mmap-experts off` は VRAM に載らない専門家 (実測 81 GB、エンジンログの `11724 routed experts on the CPU lane (81.0 GB...)`) をエンジン自身の重み (9 GB) と一緒に RAM へまるごとコピーします。launcher は **開始前に DS4 なら 110 GB (81 + 9 + 余裕 20) を要求** (RAM + swap で判定。不足なら `409` で理由付き拒否 — 40 分走らせてから kill される前に止める。RAM だけで足りない場合は swap へ退避する旨を注記)、**実行中の子プロセスツリーへ oom_score_adj を 20 秒ごとに再適用** します (Maya は実行中に engine を子として増やすため 1 回では足りない)。実測では 2026-10-25 03:22 (88.3 GB ピーク) と 06:58 (117.4 GB ピーク、`SwapFree` 127 GB) に launcher の cgroup がメモリ圧迫 65.8% > 50% を 20 秒超え、**systemd-oomd が launcher を kill** (`Failed with result 'oom-kill'`) → ジョブは "lost" に回復。**ただし oomd は `oom_score_adj` を見ず cgroup 単位で選ぶ**ので、これだけでは足りない — ユニット側で `ManagedOOMPreference=avoid` (kill 候補から除外) + `MemoryHigh=88%` (kill ではなく throttle) を入れる (user で有効なことを実機確認済み; `scripts/systemd-install.sh` が生成)

**権限についての現実**: `oom_score_adj` を**下げる**には `CAP_SYS_RESOURCE` が必要です。一般ユーザーでは EACCES で弾かれるため、UI と `GET /api/oom` は「権限不足」を隠さず表示し、以下の導入を案内します。

```bash
sudo scripts/oom-protect-install.sh              # 1) 専用 sudo ヘルパー (推奨・launcher 再起動のみで有効)
sudo scripts/oom-protect-install.sh --systemd    # 2) システムサービス化 (OOMScoreAdjust=-1000 + MemoryHigh)
sudo scripts/oom-protect-install.sh --swap 32G   # 3) スワップが無い環境だけで実メモリの受け皿を追加
sudo scripts/oom-protect-install.sh --uninstall  # 削除
```

- 1) は `/usr/local/lib/llm-launcher/oom-protect` にヘルパーを置き、sudoers で「**引数なしのそのパスだけ**」を NOPASSWD で許可します。stdin で `pid` と `score` の 2 行だけを受け取り、`/proc/<pid>/oom_score_adj` をその PID と子孫にのみ書き込みます (親方向 — sshd やユーザーセッション — には書きません)。`--user` で対象ユーザーを指定できます
- 2) はユニットに `MemoryHigh` (実メモリの 85%) / `MemoryMax` (92%) を書くため、超過分は kill ではなく throttle され、同居するプロセスごと巻き添えになりにくくなります。またサービスは .bashrc を読まないため、対象ユーザーの `.bashrc` から `export HTTP(S)_PROXY` / `ALL_PROXY` / `NO_PROXY` を抽出して `/etc/llm-launcher/env` (EnvironmentFile、`root:<ユーザー> 0640`) に書き出し `EnvironmentFile=-` で接続します — 変更時はこのインストーラ再実行か env ファイル直接編集 → `sudo systemctl restart llm-launcher`。ユーザーセッション (`systemd-run --user`) では `OOMScoreAdjust` が無視されるので、必ず**システム**側に入れてください
- 適用状況はセッションカード (🛡 保護中 / 未適用とその理由 / 逼迫 / OOM 推定) とホームの通知に表示され、セッションログには `[oom]` 行として記録されます


## 動作仕様メモ

- バックエンドは `start_new_session` でプロセスグループ化して起動。停止はグループへ SIGTERM → 15 秒後に SIGKILL
- llm-launcher 本体を再起動しても生存中のサーバーは「引き継ぎ (detached)」として検出し、停止・ログ閲覧を継続できます
- `--port` / `-p` / `{port}` からポートを自動解釈し、`GET /health` を 3 秒間隔でプローブ → 緑の「稼働中」バッジ
- 実行データはすべて `data/` 配下 (gitignore 済み)。このディレクトリを消せば初期状態に戻ります

## ライセンス

llm-launcher 本体は **MIT License** ([LICENSE](LICENSE)) です。

`module/` 配下のサブモジュールは本リポジトリの一部ではなく、各自の upstream ライセンスに従います
(vLLM: Apache-2.0 / SGLang: MIT / llama.cpp: MIT / FreeToken: 各リポジトリ参照 / Strata: MIT / Project Maya: MIT)。
本アプリはこれらをサブプロセスとして起動するだけでコードをリンクしないため、ライセンス上の制約は及びません。
