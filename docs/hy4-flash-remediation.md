# Hy4-flash (`llm-launcher` + `module/llm-server`) 性能修繕・最適化計画（完了記録）

作成日: 2026-12-16（最終計測・更新: 2026-12-16）
対象マシン: NVIDIA RTX PRO 4000 Blackwell (24 GB × 2, PHB) + Intel Xeon E5-2699 v4 × 2 (44 物理コア / 247 GiB RAM)
対象モデル: `Hy4-flash-NVFP4.basalt` (148.5 GiB, 42 層 = 12 Sparse + 30 SWA `window=512`, 512 experts / top-16, DFly2 ドラフタ内蔵)

---

## 0. ベースライン・目標・最終実測結果（131K コンテキスト）

| 項目 | 改修前 (`s_6b2202c425c8`, 131K) | Basalt ライン (`s_6b19d68d4be8`) | 目標 | **改修後実測 (131K / FP8 KV / `skip 8`)** | **改修後実測 (131K / FP8 KV / 完全ロスレス)** |
| :--- | :---: | :---: | :---: | :---: | :---: |
| 単体 decode (`T=0.7, top_p=0.95`) | **35〜37 tok/s** | 49〜62 tok/s | **50+ tok/s** | **50.2〜54.0 tok/s** | **46.8 tok/s** |
| 単体 decode (`T=0.0`, コード/反復・SuffixDrafter) | ~35 tok/s | 49〜62 tok/s | **50+ tok/s** | **56.8〜57.9 tok/s** | **45.7 tok/s** |
| 単体 decode (`T=0.0`, マルチターン) | ~35 tok/s | 49〜62 tok/s | **50+ tok/s** | **48.9〜54.0 tok/s** | **45.5 tok/s** |
| 4 並列 (`T=0.7`, 4×128 tok) | — | (単独 prefill 待ちあり) | 高並列維持 | **集計 71.6〜73.6 tok/s** (20〜25/req) | **集計 58.7 tok/s** (15.5〜23.5/req) |
| Prefix キャッシュ再ヒット TTFT (SWA Snapshot) | ~443 ms (全再計算) | — | 高速再利用 | **43〜47 ms** (**~10× 高速化**) | **48〜53 ms** |
| GPU0 空き VRAM（Expert Tier 前） | 6.88 GiB | — | **12+ GiB** | **12.54 GiB (+5.66 GiB 解放)** | **12.54 GiB** |
| GPU0 ローカル / 合計スロット | 1,362 / **7,514** | ~3,813 / ~9,840 | 3,000 前後 / 9,100+ | **2,977 / 9,129** (+1,615 スロット) | **2,977 / 9,129** |
| Expert Tier ヒット率（定常） | ~80% | — | **88%+** | **88.5〜89.4%** (`cpu_us/layer=409 µs`) | **73.4〜74.0%** |
| 確定トークン / ラウンド (`mean_committed`) | 1.67 (`acc=46.8%`) | 2.7〜2.9 | **2.2〜2.8+** | **2.22〜2.38** (コード区間 **2.85**) | **2.05〜2.24** |
| 起動時間（プロファイル事前充填込） | ~26 s | — | ~20–30 s | **20.1 s**（スワップ 0） | **18.6 s**（スワップ 0） |

---

## 1. `llm-launcher` 側の修繕項目（設定・ウィザード・UI・プロファイル）

### [x] 1-1. ウィザードの `llm-server` コンテキスト推奨計算と既定値の修繕
- **対象**: `src/llm_launcher/static/setup.js`
- **実施内容**:
  - `recommend()` で `llm-server` の KV 予算を GPU0 単独 VRAM 基準（エキスパート常駐枠のヘッドルーム確保）へ分離し、KV 圧縮 (`fp8` / `fp16` / `f32`) と SWA リング前提で見積もるよう修繕。
  - ウィザード UI に `kv_cache_dtype` (`auto` / `fp8` / `fp16` / `f32`) の選択と推奨表示を追加。
  - `applyLlmServerDefaults()` で `.basalt` 選択時に `kv_cache_dtype="fp8"` を既定設定。
  - **実測に基づく方針修正（`--stage-engram`）**: 当初は RAM ≥ 128 GiB で `--stage-engram` 自動 ON を計画していたが、247 GiB RAM 実機検証で「78 GiB 匿名 Experts + 59 GiB 匿名 Engram + ~137 GiB ファイルページキャッシュ = 274 GiB > 247 GiB」となり `kswapd` / 6.8 GiB スワップが発生（起動 26s→117s、`cpu_us/layer` 3,446 µs へ悪化）することを確認。`llm-server` 内蔵のバックグラウンド `spawn_engram_warmer()` でファイルページキャッシュ単一保持するのが最速（起動 20s / スワップ 0）であるため、自動 ON の閾値を **`ramGiB >= 384`** に引き上げた。

### [x] 1-2. `llm-server` フィールド定義・ヘルプ・CLI 生成の修繕
- **対象**: `src/llm_launcher/backends.py`, `src/llm_launcher/fields/llm-server.json`, `tests/test_llm_server_backend.py`
- **実施内容**:
  - `gen_fields.py` で `fields/llm-server.json` を再生成（全 36 フラグ：`--kv-cache-dtype`, `--no-decode-pcie-split`, `--no-suffix-draft` を反映）。
  - `backends.py` に新設 3 フラグと `DEFAULT_OFF_KEYS` を登録し、`--route-tail-skip` のヘルプに「Hy4 推奨は `8`（目安 `8..15`）。`4` 以下にすると下位 12/16 が欠落して DFly2 受諾率・品質が落ちる」警告を明記。
  - `tests/test_llm_server_backend.py` に新規オプションと既定値テストを追加し、`pytest` 65/65 全通過を確認。

### [x] 1-3. 既存プロファイル `Hy4-flash-NVFP4` (`p_6b21e9abd287`) の修繕
- **対象**: `data/profiles.json`
- **実施内容**:
  - 既存の破損値 `route_tail_skip: "0.05"` → **`"8"`**、`route_prior: ""` へ是正。
  - `decode_prefill_tokens`: `"4"` → **`"16"`** へ是正。
  - `kv_cache_dtype`: **`"fp8"`** を設定。
  - `stage_engram`: **`false`**（上記 247 GiB RAM スワップ回避の根拠により OFF 維持）。

---

## 2. `module/llm-server` 本体の最適化項目（クリーンルーム実装・全数値ゲート通過）

### [x] 2-1. GPU0 VRAM 圧縮 ＆ エキスパート常駐枠の最大化（**実測: +5.66 GiB 解放、GPU0 2,977 / 計 9,129 スロット**）

#### [x] 2-1a. SWA（Sliding Window Attention）30 層のリング KV バッファ化 ＋ 128-bit プレフィックスハッシュ付テールスナップショット
- **対象**: `crates/engine-core/src/{model.rs,backend.rs}`, `crates/models/src/hy4.rs`, `crates/scheduler/src/lib.rs`, `crates/engines/src/high_throughput.rs`, `crates/backend-cuda/src/lib.rs`, `crates/backend-cuda/kernels/{lk_cuda.h,lk_cuda.cu}`, `crates/verify/src/traced.rs`
- **実施内容**:
  - `CausalLM::layer_sliding_window` / `allocate_swa_kv_cache` / `save_swa_snapshot` / `restore_swa_snapshot` を実装。SWA 30 層は `max_seqs × ring_cap` のみ確保し、30 層 × 131K ブロック確保（~4.2 GiB）を廃止。
  - Radix prefix cache の境界で 128-bit prefix hash に紐づく SWA テールスナップショットを保存・復元し、未保存時は `schedule_with_drafts_and_prefix_validator` で fail-closed にすることで `verify sched` bit-identical (`0.000e0`) を維持しつつ、同一プレフィックス再実行の TTFT を `443〜529 ms → 43〜47 ms` に短縮。
  - `LK_NO_SWA_RING=1` フォールバック対応。単体テスト `mla_attention_swa_ring_matches_paged_and_snapshots` PASS。

#### [x] 2-1b. MLA KV キャッシュの FP8 (E4M3) 化 ＋ 補助 Indexer KV の FP16 化
- **対象**: `crates/server/src/main.rs`, `crates/backend-cuda/src/lib.rs`, `crates/backend-cuda/kernels/{lk_cuda.h,lk_cuda.cu}`
- **実施内容**:
  - `--kv-cache-dtype <auto|fp8|fp16|f32>`（`LK_KV_DTYPE`）を追加。FP8 MLA KV は 1 行 `656 B`（`c_kv`: 512×E4M3 + `k_pe`: 64×FP16 + per-row scale + 16B アラインメント、FP16 1,152 B/行 比 -43.1%）。
  - `lk_kv_write_single_fp8` / `lk_mla_attention_fp8` / `lk_gather_rows_fp8` / `k_dfly_mla_attention_mh16<2>` および FP16 Indexer (`lk_gather_rows_f16` / `lk_hy4_indexer_pool_f16`) を実装。
  - 単体テスト `mla_attention_fp8_matches_cpu`, `hy4_indexer_pool_f16_matches_f32` PASS。

#### [x] 2-1c. `token_embd` のホスト配置 ＋ Router 重み `ffn_gate_inp` の BF16 化
- **対象**: `crates/backend-cuda/src/lib.rs`, `crates/backend-cuda/kernels/{lk_cuda.h,lk_cuda.cu}`
- **実施内容**:
  - `--host-experts` 時に `token_embd` (Q8_0, 376 MiB) をホスト保持（`LK_GPU_EMBD=1` で GPU 常駐に戻せる）。
  - `blk.*.ffn_gate_inp` を BF16 (`CudaWeight::Bf16`) ＋ `lk_cuda_linear_bf16` カーネルで 123 MiB 削減。単体テスト `linear_bf16_matches_f32` PASS。

#### [x] 2-1d. 層別スロット重み付け ＆ 置換ポリシー改善
- **対象**: `crates/backend-cuda/src/lib.rs` (`ExpertTier`)
- **実施内容**:
  - 初期層ほどルーティング分散が大きい特性に合わせ、`.prof` ウォーム時の初期ヒートおよび eviction 保護に層別重みを導入。定常ヒット率 **88.5〜89.4%** を達成。

---

### [x] 2-2. decode / 投機検証時の「CPU ＋ デュアル GPU PCIe ハイブリッド miss 分散」
- **対象**: `crates/backend-cuda/src/lib.rs`, `crates/backend-cuda/kernels/{lk_cuda.h,lk_cuda.cu}`, `crates/server/src/main.rs`
- **実施内容**:
  - `PrefillRingState` を 4 スロット＋専用 `dec_dma_stream` へ拡張し、`lk_local_moe_nvfp4_stream` / `lk_peer_moe_decode_prep` / `lk_peer_moe_nvfp4_stream` で GPU0/GPU1 同時 decode PCIe ストリーミングを実装。
  - 単体テスト `decode_pcie_hybrid_split_matches_local`（デュアル GPU `peer=true`, `m=1,4,8`, `maxdiff=4.768e-7`）PASS。`--no-decode-pcie-split` / `LK_NO_DECODE_PCIE_SPLIT=1` および `LK_DECODE_PCIE_SHARE` フォールバック対応。
  - **実測に基づくキャリブレーション**: 非ピン留め (`--pin-experts` なし) の状態で decode PCIe 分散を発動させると、メインスレッドの `memcpy(3.8 MiB/expert)` が 40 コア AVX2 NUMA プールと DDR4 帯域を競合し、4 並列スループットを `73.6 → 64.8`（`skip 8`）・`58.7 → 36.3`（ロスレス）へ低下させることを A/B 実測で確認。そのため `DecodeSplitTracker::choose_k_pcie` は **ゼロコピー DMA が効く `--pin-experts` 有効時のみ自動発動**するよう最適化（本ホストの既定 `ulimit -l = 8192` では CPU プール専任が最速。`LimitMEMLOCK=infinity` + `--pin-experts` 環境では自動でデュアル PCIe 分散が稼働）。

---

### [x] 2-3. 非 greedy 時の GPU 側サンプリング検証 ＆ `SuffixDrafter`（履歴 n-gram 投機）併用

#### [x] 2-3a. 非 greedy (`temperature > 0`) 時の GPU 側確率的検証 (`verify_stochastic_rows`)
- **対象**: `crates/engine-core/src/backend.rs`, `crates/backend-cuda/src/lib.rs`, `crates/backend-cuda/kernels/{lk_cuda.h,lk_cuda.cu}`, `crates/engines/src/high_throughput.rs`, `crates/verify/src/traced.rs`
- **実施内容**:
  - `k_verify_sample_rows` / `lk_cuda_verify_rows` CUDA カーネルを実装（`temperature`, `top_k`, `top_p`, Gumbel-max フル＋残差ドローを GPU 内で完結、メタデータは 1 回の非同期 pinned アップロード、D2H は 12 B/行へ削減）。
  - `blk_reduce_*` の shared-memory WAR ハザードも検出し末尾 `__syncthreads()` で完全修正、`verify_stochastic_rows_matches_reference` 10 連続決定論 PASS（`LK_HOST_SAMPLE=1` フォールバック対応）。
  - これにより非 greedy (`T=0.7, top_p=0.95`) が greedy を上回る **50.2〜54.0 tok/s** を達成。

#### [x] 2-3b. `SuffixDrafter`（プロンプト＋生成履歴の最長サフィックス一致投機）の High-Throughput 統合
- **対象**: `crates/engines/src/suffix_drafter.rs`（新規）, `crates/engines/src/lib.rs`, `crates/models/src/dfly2.rs`, `crates/engines/src/high_throughput.rs`, `crates/server/src/main.rs`, `crates/verify/tests/speculative.rs`
- **実施内容**:
  - 3-gram 増分ハッシュ連鎖による O(1) `SuffixDrafter`（最大 7 ドラフト / 窓幅 8）を実装し、`DraftPolicy` へ lookup 受諾率バケット (`lookup_ok`/`lookup_n`, `observe_lookup`, `choose_k_with_lookup`) を追加。純 lookup バイパスと DFly2 末尾ハイブリッド延長を自動選択（`--no-suffix-draft` / `LK_NO_SUFFIX_DRAFT=1` 対応）。
  - 回帰テスト `suffix_drafter::tests::finds_longest_and_most_recent_suffix_match` および `verify::speculative::suffix_drafter_hybrid_and_policy_regression` PASS。
  - コード生成ベンチ（TEST3）で **2.85 tok/round（accept 61.1%）・56.8〜57.9 tok/s** を実測。

---

### [x] 2-4. Hy4-flash 向けホスト同期・起動オーバーヘッド削減（マップドドアベル ＋ ゼロバブル非同期 CPU→GPU Join）
- **対象**: `crates/backend-cuda/kernels/{lk_cuda.h,lk_cuda.cu}`, `crates/backend-cuda/src/cpu_pool.rs`, `crates/backend-cuda/src/lib.rs`
- **実施内容**:
  - **Mapped Pinned Route Doorbell** (`k_doorbell_signal`, `lk_cuda_route_doorbell_record/wait`): 毎層のルーター/latent D2H 完了待ちをカーネルモード `cudaEventSynchronize` からマップドピン留め 32-bit ワードの軽量ホストスピンへ置換（`LK_HY4_NO_DOORBELL=1` フォールバック対応）。
  - **ゼロバブル非同期 CPU→GPU MoE Join** (`k_wait_doorbell` `ld.global.acquire.sys.b32` + `__nanosleep(64)`, `lk_cuda_cpu_async_begin/join`, `NumaExpertPool::dispatch_to_doorbell`): 40 コア NUMA CPU ワーカーがマップドピン留め出力へ直接書き込み、最終ワーカーが GPU 側ドアベルを鳴らす設計により、ホストスレッドが `join_into()` でブロックせず即座に次層 `L+1` の attention / router をキュー投入できるようにした（`LK_HY4_NO_ASYNC_JOIN=1` フォールバック対応）。
  - 単体テスト `hy4_doorbell_and_async_cpu_join_match_sync`（6 層連続パイプラインで **ビット完全一致 `maxdiff = 0.0`**）PASS。
  - 実モデル Hy4-flash A/B 実測で `cpu_join` ホスト停止が `234 µs → 14 µs` に激減し、**+3.81 tok/s (+8.1%)** の単独向上を確認（これと既存融合カーネル群で 50+ tok/s 目標を達成したため、動的 MoE ルーティングを跨ぐ高リスクな分割 CUDA Graph キャプチャは不要と判断してスキップ）。

---

## 3. 検証ゲート・完了基準（すべて PASS）

### [x] 3-1. `llm-launcher` テスト
- `.venv/bin/pytest tests/test_llm_server_backend.py tests/test_setup_recommend.py tests/test_setup_profile_flow.py -q`: **65 passed, 0 failed**。
- `AGENTS.md` 厳守確認: ポート 8088 は systemd `llm-launcher.service` のみが稼働し、一時ベンチ用ポート `19199` のプロセス残留なし。

### [x] 3-2. `module/llm-server` 数値検証・CI ゲート
- `PATH=/usr/local/cuda/bin:$PATH bash scripts/ci.sh` — **`ALL GATES PASSED`**:
  - `cargo fmt --all -- --check`: PASS
  - `cargo clippy --workspace --all-targets -- -D warnings`: PASS（警告ゼロ）
  - `cargo test --workspace --release`: 全クレート PASS（`backend-cuda` **39/39 PASS**, `verify::speculative` 4/4, `verify::review_regressions` 4/4, `engines` 1/1 等）
  - `verify sched`: `chunked prefill: max |delta| 0.000e0`, `batched + preempt: max |delta| 0.000e0 / 0.000e0 / 0.000e0`, argmax 不一致 0 — **PASS**
  - `verify cross` (CUDA vs CPU, RTX PRO 4000 Blackwell `sm_120`): `max |delta logit| = 7.629e-6`, `mean |delta| = 1.691e-6`, argmax 不一致 0 — **PASS**
- `PATH=/usr/local/cuda/bin:$PATH cargo build --release -p server --features cuda`: 警告ゼロ・スタブフォールバックゼロで完了。

### [x] 3-3. 実機ベンチマーク比較（Hy4-flash 148.5 GiB パック, 131K コンテキスト）
すべて `--context-len 131072 --kv-blocks 8192 --kv-cache-dtype fp8 --max-seqs 4 --decode-prefill-tokens 16`（使い捨てポート `19199`、プロファイル事前充填 9,129 スロット、スワップ 0）で実測：

| 条件 / テスト | `--route-tail-skip 8` (最終既定バイナリ) | `--route-tail-skip 8` (A/B 再現 run) | `--route-tail-skip 0` (完全ロスレス) |
| :--- | :---: | :---: | :---: |
| 起動時間 | **20.1 s** | 20.1 s | **18.6 s** |
| GPU0 空き / スロット | **12.54 GiB / 9,129** (2,977+6,152) | 12.54 GiB / 9,129 | 12.54 GiB / 9,129 |
| WARMUP (`T=0.0`, 128 tok) | 44.98 tok/s | 44.08 tok/s | 36.31 tok/s |
| TEST1 greedy (`T=0.0`, 256 tok, 初回) | 43.55 tok/s (`ttft=453 ms`) | 41.01 tok/s (`ttft=564 ms`) | 35.47 tok/s (`ttft=464 ms`) |
| TEST2 stochastic (`T=0.7, top_p=0.95`, 256 tok) | **50.15 tok/s** (`ttft=47 ms`) | **53.95 tok/s** (`ttft=44 ms`) | **46.75 tok/s** (`ttft=48 ms`) |
| TEST3 code/suffix (`T=0.0`, 256 tok) | **56.82 tok/s** | **57.91 tok/s** | **45.71 tok/s** |
| TEST4 multi-turn (`T=0.0`, 128 tok) | **53.96 tok/s** | **48.86 tok/s** | **45.51 tok/s** |
| TEST5 4-stream (`T=0.7`, 4×128 = 512 tok) | **71.62 agg tok/s** `[19.8, 24.9, 21.2, 22.1]` | **73.56 agg tok/s** `[22.5, 22.6, 22.6, 24.1]` | **58.74 agg tok/s** `[15.5, 23.5, 18.1, 16.2]` |
| 定常ティアヒット率 | **89.4%** (`cpu_us/layer=409 µs`) | **89.2%** | **74.0%** |

#### 追加 A/B 記録
- **Mapped Doorbell + 非同期 CPU→GPU Join 効果 (`T=0.7`)**: OFF `47.00 tok/s` → ON **`50.81 tok/s`**（**+3.81 tok/s / +8.1%**、`cpu_join` ホスト待ち `234 µs → 14 µs`）。
- **非ピン留め decode PCIe 分散の A/B（`host_pinned=false` 時）**: 4 並列集計が `skip 8`: `64.82 → 73.56 tok/s`、ロスレス: `36.31 → 58.74 tok/s` と CPU 専任が圧倒したため、`--pin-experts` 有効時のみ自動発動へ確定。
- **`--stage-engram` の A/B（247 GiB RAM 環境）**: ON 時は `274 GiB > 247 GiB` で 6.8 GiB スワップ発生（起動 117 s、`cpu_us/layer=3,446 µs`）、OFF 時は内蔵 `engram-warmer` によりスワップ 0・起動 20 s で定常最高速。

---

## 4. 大容量単一 GPU (RTX PRO 6000 96 GB) + 中容量 RAM (128 GB) / 262K コンテキスト & Think 区間の恒久対策 (2026-12-17)

§0〜§3 が対象とした 24 GB × 2 + 247 GiB RAM 環境とは別に、**RTX PRO 6000 Blackwell (96 GB VRAM) × 1 + 128 GB RAM** 構成・262,144 コンテキスト (`--max-seqs 6..8`) での実機ログから、大容量単一 GPU + 中容量 RAM 特有の複合ボトルネックを特定し、既存施策と重複しない恒久対策を `module/llm-server` および `llm-launcher` 双方へ実装した。

### 4-1. 実機ログから判明した複合ボトルネック
1. **匿名エキスパート staging / mmap ウォームによる 128 GB RAM ページキャッシュ追い出し (`18 tok/s` → コールド `7 tok/s`)**:
   - `Hy4-flash-NVFP4.basalt` は `"experts"` `77.84 GiB`（全 `20,992` エキスパート）+ `"engram"` `59.01 GiB` = **`136.85 GiB`** であり、128 GB RAM（実効 ~125 GiB）へ両方を同時に保持できない。
   - 既定の `stage_experts_in_ram()` が 77.84 GiB の匿名 RAM を消費すると Engram テーブルの ~40 GiB がディスクへ追い出され、さらに `--no-stage-experts` 指定時にも `warm_expert_tier_from_profile` 経由の mmap 読み込みが 77.84 GiB のファイルページキャッシュを解放せず、かつ `--no-stage-experts` 時に `spawn_engram_warmer()` がスキップされていた。その結果、Engram 4 層（1 トークン 64 回・6 トークン検証で 384 回の 4 KiB ランダム参照）で NVMe ページフォルトが発生し、1 ラウンド所要時間がウォーム時の **`21.4 ms` (`65〜76 tok/s`, ピーク `111〜172 tok/s`) → コールド `68.7〜75 ms` (`7〜28 tok/s`)** へ低下した。
2. **Think (`<think>`) / 長文生成区間における `DraftPolicy` の `k=1` ロックアウト**:
   - `DraftPolicy` の既定コスト曲線 `PRIOR_SHAPE`（最大 `1.80×`）が CPU オフロード前提だったことに加え、起動直後のコールド Engram 区間（`68〜75 ms/round`）で `w = 3..6` に高コストが記録された後、Engram が温まって `w = 2` だけ `21.4 ms/round` へ短縮されると、`anchor_base_ms()` が古い `w = 3..6` を引きずったまま `can_beat_prefix()` が DFly2 を **`k = 1`（`1.02〜1.50 draft/round`、`mean_committed ≈ 1.80〜1.85`）で恒久打ち切り**し、`w ≥ 3` が二度と再観測されない正帰還ロックアウトが発生していた。
3. **`ExpertTier` 余剰スロット確保・未利用 D2H DMA・`llm-launcher` CLI 不整合**:
   - 96 GB GPU では `ExpertTier` が実エキスパート数 `20,992` (`77.84 GiB`) を超える `22,188〜22,315` スロット (`82.7 GiB`) を確保して ~4.9 GiB VRAM を空費し、`--expert-profile` 省略時の全量ウォームも未実装だった。また全エキスパート GPU0 常駐時でも 41 層すべてで `latent` (`m × 1536 × 4 B`) の不要な PCIe D2H DMA が走っていた。
   - `llm-launcher` 側の `fields/llm-server.json`・`backends.py`・`setup.js` が旧 `--kv-cache-dtype fp8` のまま残り、`llm-server` 現行 CLI (`--kv auto|int8|f16|f32`) と乖離していた。

### [x] 4-2. `module/llm-server` 側の恒久対策
- **対象**: `crates/basalt/{Cargo.toml,src/load.rs}`, `crates/backend-cuda/src/lib.rs`, `crates/models/src/dfly2.rs`, `crates/engines/src/high_throughput.rs`, `crates/server/src/main.rs`
- **実施内容**:
  1. **大容量単一 GPU + 中容量 RAM の自動判定 (`main.rs`, `backend-cuda`)**:
     - 全エキスパート (`77.84 GiB`) + 推定 KV/Indexer プール + `9 GiB` 余白が GPU 空き VRAM に収まる場合（例: RTX PRO 6000 96 GB）かつホスト `MemTotal < experts + engram + 32 GiB`（`< ~169 GiB`、例: 128 GB RAM）では、`--no-stage-experts` 未指定でも `stage_experts_in_ram()` を自動スキップ（`--pin-experts` / `LK_FORCE_STAGE_EXPERTS=1` で明示強制可能）。
     - 併せて `CudaBackend::new` が `>= 88 GiB` VRAM GPU（または `LK_GPU_EMBD=1`）で 376 MiB Q8_0 `token_embd` を自動的に GPU GDDR7 常駐化（`LK_GPU_EMBD=0` / `LK_HOST_EMBD=1` でホスト維持可能）し、`embed` と `dfly_head_two_steps` の PCIe 経由参照を排除。
  2. **`ExpertTier` 上限キャップ (`20,992`) ＋ `.prof` 不要の 100% 自動ウォーム (`backend-cuda`, `basalt`, `main.rs`)**:
     - `init_expert_tier` 内部でロード済み routed expert blob 数（`20,992`、または `LK_EXPERT_SLOTS` 上書き）により自動確保スロット数を上限キャップし、96 GB GPU で ~4.9 GiB の空費 VRAM を解放。
     - `slots >= total_routed_experts` かつ未充填スロットが残る場合（`--expert-profile` 省略時を含む）、`Pack::routed_expert_pairs()` + `warm_expert_tier_pairs()` で起動時に全 20,992 エキスパートを 100% GPU 充填。
  3. **全量 GPU 充填直後の `"experts"` ページキャッシュ 77.84 GiB 解放 ＋ `spawn_engram_warmer()` 遅延起動 (`basalt/load.rs`, `main.rs`)**:
     - `Pack::release_experts_page_cache()` を追加し、mmap 経由で全 20,992 エキスパートの GPU 転送が完了した直後に `"experts"` セクション限定で `madvise(MADV_DONTNEED)`（interior PTE 解除）＋ `posix_fadvise(POSIX_FADV_DONTNEED)` を実行（`"gguf"` / `"dense"` / `"engram"` は一切触らない）。これにより 128 GB ホストの `MemAvailable` を ~115 GiB へ即時回復。
     - `--stage-engram` と `spawn_engram_warmer()` を `stage_experts` 分岐から分離し、`experts_staged == false` 時は上記ページキャッシュ解放の直後にバックグラウンド `engram-warmer` を起動して 59.01 GiB Engram テーブルをスワップ 0 で順次キャッシュ化。
  4. **100% GPU0 ローカル常駐層における 41 層ホスト同期・D2H/H2D の完全排除 (`LK_GPU_MOE_DISPATCH`)**:
     - `ExpertTier` の `layer_local_count` / `grid_epoch` により全エキスパート GPU0 常駐層を O(1) 判定し、レイヤごとの `[n_experts]` デバイスポインタ＆スケール表（41 層合計 492 KiB）を 1 回だけキャッシュ。
     - `LK_GPU_MOE_DISPATCH=1`（既定 ON、`"0"` で無効化）時は 1-CTA デバイスグルーピングカーネル `k_pack_local_moe_groups` + `lk_gpu_local_moe_nvfp4` で `d_both` から直接 GPU0 上に `GroupedMeta` を組み、`route_doorbell_wait`・ホストグルーピング・H2D・`cudaEventSynchronize` を 41 層すべてスキップ（`m > 16` prefill でも不要な `latent` D2H をスキップ）。
  5. **70-SM ハードコード撤廃 & GPU 最適化ノブの `LK_*` 環境変数化 (`lk_cuda.cu`, `backend-cuda`)**:
     - `lk_gemm_q8_0_i8_tc_multi` (`< 280` → `sm_count * LK_TC_SPLITK_MULT`)・`lk_mla_attention_{f16,i8}` (`< 140` → `sm_count * 2` + `LK_MLA_SPLITK_MULT`)・`lk_dfly_mla_attention`（`dfly2.rs` の `split_k_tier` 境界不変を保ちつつ `LK_MLA_SPLITK_MULT` 適用）・`lk_q8_screen2_argmax`（`SCREEN2_BLOCKS=256` → SM 整合 `LK_SCREEN2_BLOCKS`、188 SM では `376` CTAs = 2 フル波）をすべて SM 数自動適応＋環境変数化。
     - `LK_MOE_SPLIT_M`（既定 `2`）で `mc <= 2` 軽グループ (`CAP=2` 高 occupancy) と `mc >= 3` 重グループ (`CAP=4/8`) を分割起動し、1 個のホットエキスパートが 45〜90 個の単一トークンエキスパートを 68-reg `CAP=8` へ引き上げる劣化を解消。`LK_MOE_ROW_MULT`（既定 `4`）で SM 波乗数を調整可能に。
     - `LK_GEMV_ADAPT`（既定 `1`）で 188 SM 上の `n=3072/1536` (`192` CTAs = 51.1% SM 効率) や BF16 ルータ (`128` CTAs) の wave 偏りを自動回避、`LK_Q8_TC_MIN_M`（既定 `7`）で Q8_0 INT8 Tensor Core 切替閾値を調整可能に。すべての真偽値 `LK_*`（`LK_Q8_DP4A`, `LK_DFLY_GRAPH`, `LK_GPU_EMBD`, `LK_DRAFT_GPU_COST` 等）で `"0"` / `"1"` を厳密解釈。
  6. **`DraftPolicy` 全 VRAM 常駐コスト曲線 ＋ コールドウォームアップ後のロックアウト解消 (`models/dfly2.rs`, `main.rs`)**:
     - `PRIOR_SHAPE_GPU_RESIDENT = [1.0, 1.0, 1.04, 1.08, 1.12, 1.16, 1.20, 1.25, 1.30]` を導入（全 20,992 エキスパート GPU 常駐時に自動有効化、`LK_DRAFT_GPU_COST=0|1` で明示上書き可）。
     - `anchor_base_ms()` を直近 24 ラウンド以内の新鮮な窓優先に改め、`observe()` 末尾へ物理ステップ比上限ガードを追加。コールド Engram 学習後に `w=2` が温まっても古い `w ≥ 3` の高コストが引き下げられ、Think / 長文日本語生成でも多トークン投機 (`k = 3..5`) が維持されることを単体テスト 2 本で検証。

### [x] 4-3. `llm-launcher` 側の恒久対策・ワンクリックキャリブレーション統合
- **対象**: `src/llm_launcher/fields/llm-server.json`, `src/llm_launcher/backends.py`, `src/llm_launcher/calibrate.py`, `src/llm_launcher/app.py`, `src/llm_launcher/static/setup.js`, `src/llm_launcher/static/js/views/{calibrate,setup,profiles,launch}.js`, `tests/test_{calibrate,llm_server_backend,setup_recommend,installs_tool}.py`
- **実施内容**:
  - `gen_fields.py --only llm-server` で `fields/llm-server.json` を再生成し、`backends.py`・`setup.js` (`RUNCFG["llm-server"]` / `cfRecommend` / `applyLlmServerDefaults`) を現行 `--kv` (`auto` / `int8` / `f16` / `f32`) へ完全同期（タイト VRAM または `context_len >= 131072` で `int8` を推奨、`.basalt` 既定 `int8`）。
  - `render_argv()` と `setup.js` に後方互換マイグレーションを実装し、旧 `v1.1.10` プロファイルの `kv_cache_dtype: "fp8"` / `"fp16"` を自動的に `--kv int8` / `--kv f16` へ変換（`llm-server` 本体の fail-closed 仕様を維持）。
  - `applyLlmServerDefaults()` で単一大容量 GPU (`vram0 >= 88 GiB`) かつ中容量 RAM (`< 192 GiB`) の Hy4 プロファイルに `no_stage_experts = true` を自動設定。`app.py` の `hy4_profile` 探索パスを `module/basalt/...`・`module/llm-server/refs/basalt/...`・`data/profiles/...` の多重候補へ拡張。
  - **`llm-server` ワンクリック・キャリブレーション追加 (`calibrate.py`, `calibrate.js`, `setup.js`)**: `CAL_BACKENDS` に `"llm-server"` を追加し、`LK_GPU_MOE_DISPATCH` / `LK_MOE_SPLIT_M` / `LK_MOE_ROW_MULT` / `LK_GEMV_ADAPT` / `LK_Q8_TC_MIN_M` / `LK_Q8_DP4A` / `LK_MLA_SPLITK_MULT` / `LK_DFLY_GRAPH` / `LK_SPEC_CONF_THRESH` を座標降下 (+1.5% 採用閾値・並行 2% 悪化ガード・起動ログによる非該当ノブ自動スキップ) で実測し、勝者の `LK_*` 環境変数を `profile["env"]` へ自動書き戻す仕組みを統合（目安 3〜8 分）。
