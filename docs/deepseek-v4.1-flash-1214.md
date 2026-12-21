# DeepSeek-V4.1-Flash-1214 対応計画（`llm-server` + `llm-launcher`）

作成日: 2026-12-16
対象ブランチ: `deepseek_v4_flash_setup`
対象モデル: [`deepseek-ai/DeepSeek-V4.1-Flash-1214`](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214)（MIT ライセンス、総パラメータ 763B = 552B MoE バックボーン + 196.6B Engram 条件付き記憶、アクティブ 8B prefill / 16B decode、40 層、384 routed experts top-6 + 1 shared、1M コンテキスト、DSpark 3 段ドラフタ、マルチモーダル対応）

---

## 1. 配布元・量子化の選定方針

信頼性・継続メンテナンス性・検証データ（SHA-256 / KL Divergence / Top-1 計測）の有無を重視し、一過性の個人配布は採用せず、実績のある **4 作者（2 軸 × 2 形式）** を公式対応ターゲットとする。

| 軸 | `.basalt` パック | `.gguf` (単一 / 分割) | 役割 |
| :--- | :--- | :--- | :--- |
| **公式・定番・安定** | **[jesdga](https://huggingface.co/jesdga/DeepSeek-V4.1-Flash-1214-Basalt)** | **[unsloth](https://huggingface.co/unsloth/DeepSeek-V4.1-Flash-1214-GGUF)** | 形式互換・動作安定・`llama.cpp` オラクル検証の基準 |
| **速度・精度重視** | **[Xylolabs](https://huggingface.co/Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt)** | **[AtomicChat](https://huggingface.co/AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF)** (+ [GSQ-RCO](https://huggingface.co/AtomicChat/DeepSeek-V4.1-Flash-1214-GSQ-RCO-GGUF)) | 高精度・高圧縮（STQ-Trellis / AD / GSQ-RCO）と実用速度の主軸 |
| **数値参照元（原盤）** | — | — | [`deepseek-ai/DeepSeek-V4.1-Flash-1214`](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214)（Native MXFP4 + FP8 Engram, 475.2 GiB） |
| **独自オリジナル量子化** | 任意（将来枠） | 任意（将来枠） | 既存 4 作者対応と検証基盤が揃った後、気が向いたタイミングで着手 |

---

## 2. 想定ハードウェア環境とメモリ収容予算

DeepSeek-V4.1-Flash-1214 はファイルサイズのうち **103〜189 GiB が Engram テーブル**（`per_layer_token_embd.weight`）で占められる。Engram はトークンごとに数行だけハッシュ参照する構造のため NVMe 側へ逃がし、**Engram を除いたアクティブ重み（Dense trunk + Routed Experts + DSpark）** に対して各環境の VRAM + RAM 予算を評価する。

| 環境 ID | 構成 | GPU アーチ | 実効 VRAM (内エキスパート枠) | 実効 RAM | スピル 0 上限 (適性帯) | 特徴・設計上の要件 |
| :--- | :--- | :-: | --: | --: | --: | :--- |
| **Env A**<br>*(現行機)* | **2× RTX PRO 4000 Blackwell (48 GB)** + **RAM 256 GB (247 GiB)** + Xeon E5-2699 v4 ×2 | `sm_120` ×2 (PHB) | ~44–45 GiB<br>(**~28–31 GiB**) | ~225–230 GiB | **~250–260 GiB**<br>(適 150–205) | 2GPU compute peer + 2 NUMA `MPOL_BIND`。ディスク空き ~563 GiB（Hy4-flash とは切替運用） |
| **Env B** | **1× RTX PRO 6000 Blackwell (96 GB)** + **RAM 128 GB** | `sm_120` ×1 | ~90–92 GiB<br>(**~76–78 GiB**) | ~110–116 GiB | **~190–198 GiB**<br>(適 125–185) | **単一 96 GB GPU でエキスパートの 42〜62% が VRAM 常駐**（peer オーバーヘッド無しで超高速）。排他配置（VRAM ホームは RAM に重複配置しない）が必須 |
| **Env C** | **1× RTX PRO 6000 Blackwell (96 GB)** + **RAM 64 GB** | `sm_120` ×1 | ~90–92 GiB<br>(**~76–78 GiB**) | ~52–56 GiB | **~135–145 GiB**<br>(適 110–135) | **VRAM > RAM の逆転構成**。127–139 GiB 帯なら **55〜68% が VRAM 常駐し SSD スピル 0 で爆速動作**。排他配置と `--ram-reserve-mib` 保護が必須 |
| **Env D** | **1× RTX 3090 (24 GB)** + **RAM 64 GB** | **Ampere `sm_86`** ×1 | ~22 GiB<br>(**~8–10 GiB**) | ~52–56 GiB | **~74–78 GiB**<br>*(※スピル 0 不可)* | **① 3 階層オフロード（VRAM → RAM キャッシュ → NVMe SSD コールド）必須**（最小 1-bit でも 36〜52 GiB が SSD へ溢れる）。**② `sm_86` マルチアーチビルド**。**③ `--spec 0` 既定**で 24 GB VRAM を節約 |

### 環境別おすすめクイック表（4 作者から最適解を選択）

| 環境 | `.basalt` 定番 (`jesdga`) | `.basalt` 速度・精度 (`Xylolabs`) | `.gguf` 定番 (`unsloth`) | `.gguf` 速度・精度 (`AtomicChat`) |
| :--- | :--- | :--- | :--- | :--- |
| **Env A**<br>*(48G + 256G)* | `UD-IQ1_M.basalt` (~139G, 軽量高速) | **`STQ-2.7bpw.basalt`** (188.8G, **◎本命**) | **`UD-Q2_K_XL`** (185.9G, **◎本命**) / `UD-IQ3_XXS` (217.4G) | **`AD-Q2_K`** (200.3G, **◎Phase 1本命**) / `AD-Q3_K` (246.5G, 限界精度) |
| **Env B**<br>*(96G + 128G)* | `UD-IQ1_M.basalt` (~139G, 超高速) | **`STQ-2.7bpw.basalt`** (188.8G, **◎ジャスト**) / `STQ-1.75bpw` (127.1G, 爆速) | **`UD-Q2_K_XL`** (185.9G, **◎本命**) / `UD-IQ2_XXS` (154.0G, 快適) | **`AD-IQ2_XS`** (183.3G, **◎本命**) / `GSQ-RCO Q2_K-Fast` (179.8G) / `IQ2_XS` (169.1G) |
| **Env C**<br>*(96G + 64G)* | **`UD-IQ1_M.basalt`** (~139G, ギリ収容) | **`STQ-1.75bpw.basalt`** (127.1G, **◎本命・60%超VRAM常駐**) | **`UD-IQ1_M`** (130.2G, **◎本命**) / `UD-IQ1_S` (114.0G, 余裕) | **`GSQ-RCO IQ2_XXS`** (128.9G, **◎Code 90.3%**) / `GSQ-RCO IQ1_M` (112.6G, 余裕) |
| **Env D**<br>*(24G + 64G, 3090)* | `UD-IQ1_M.basalt` (~139G, SSD 3階層) | **`STQ-1.75bpw.basalt`** (127.1G, SSD 3階層・最良精度) | **`UD-IQ1_S`** (114.0G, SSD 3階層・最小) / `UD-IQ1_M` (130.2G) | **`GSQ-RCO IQ1_M`** (112.6G, SSD 3階層・最軽) / `GSQ-RCO IQ2_XXS` (128.9G) |

---

## 3. 各作者の対応モデル・精度別マトリクス

すべての容量は GiB（1024 進）基準。環境適合記号: **◎** 余裕あり常駐 / **○** 収容可 / **△** 上限ギリギリ / **SSD** 3 階層オフロード前提 / **✕** 対象外。

### 3.1 `jesdga`（公式・定番 `.basalt`）

リポジトリ: [`jesdga/DeepSeek-V4.1-Flash-1214-Basalt`](https://huggingface.co/jesdga/DeepSeek-V4.1-Flash-1214-Basalt)（トークナイザ・Engram・1214 DSpark・BF16 vision 同梱）

| パック | ディスク | アクティブ | Engram (NVMe) | 量子化構成 | 精度 / 速度目安 | Env A | Env B | Env C | Env D | 位置づけ |
| :--- | --: | --: | --: | :--- | :--- | :-: | :-: | :-: | :-: | :--- |
| **`DeepSeek-V4.1-Flash-1214-UD-IQ1_M.basalt`** | 242.1 GiB | **~139 GiB** | ~103 GiB (`IQ4_NL`) | Unsloth `UD-IQ1_M` 由来 (`IQ1_S`/`IQ2_XXS`/`IQ2_XS`/`IQ2_S`) + `Q8_0`/`Q6_K` dense | KLD ~0.28 / Top-1 ~83.9%<br>*(2GPU+121G RAM: 92–243 tok/s)* | **◎** | **◎** | **△** | **SSD** | 公式 `.basalt` 基準。Env A/B で最速、Env C でギリ収容 |
| `DeepSeek-V4.1-Flash-1214-01.basalt` + `-02.basalt` | 475.7 GiB<br>(269.0 + 206.7) | ~285 GiB | 188.8 GiB (`MXFP8`) | Native `MXFP4` experts + `MXFP8` proj/Engram + `BF16` embd/head（2 分割、Basalt 0.8.0+） | 原盤無劣化相当 | **✕** | **✕** | **✕** | **✕** | 512 GB 級マシン・フォーマット参照用（Phase 4） |

### 3.2 `unsloth`（公式・定番 `.gguf`）

リポジトリ: [`unsloth/DeepSeek-V4.1-Flash-1214-GGUF`](https://huggingface.co/unsloth/DeepSeek-V4.1-Flash-1214-GGUF)（付属: `dspark-DeepSeek-V4.1-Flash-1214-Q8_0.gguf` 7.43 GiB、`mmproj-BF16.gguf` 0.91 GiB、`engram/` 差し替え用テーブル群）

| 量子化フォルダ | シャード | ディスク | アクティブ | Engram (最終シャード) | 主なエキスパート量子化 | Env A | Env B | Env C | Env D | 位置づけ |
| :--- | :-: | --: | --: | --: | :--- | :-: | :-: | :-: | :-: | :--- |
| **`UD-IQ1_S`** | 5 | 217.0 GiB | **114.0 GiB** | 103.0 GiB (`IQ4_NL`) | `IQ1_S` / `IQ2_XXS` | **◎** | **◎** | **◎** | **SSD** | Unsloth 最小。Env C 余裕枠・Env D (3090) の SSD 最小スピル候補 |
| **`UD-IQ1_M`** | 5 | 233.2 GiB | **130.2 GiB** | 103.0 GiB (`IQ4_NL`) | `IQ1_S` / `IQ2_XXS` / `IQ2_XS` / `IQ2_S` | **◎** | **◎** | **○** | **SSD** | `jesdga UD-IQ1_M.basalt` の元 GGUF。オラクル照合ペア & Env C 本命 |
| **`UD-IQ2_XXS`** | 6 | 279.8 GiB | **154.0 GiB** | 125.9 GiB (`Q5_K`) | `IQ2_XXS` / `IQ2_XS` / `IQ2_S` | **◎** | **◎** | **SSD** | **SSD** | Env A/B の速度・余裕重視定番 |
| **`UD-Q2_K_XL`** | 7 | 311.8 GiB | **185.9 GiB** | 125.9 GiB (`Q5_K`) | `IQ2_XXS`〜`IQ3_S` + `MXFP4` | **◎** | **○** | **SSD** | **✕** | Env A/B の Unsloth 定番スイートスポット（1017: KLD 0.15 / Top-1 88.4%） |
| **`UD-IQ3_XXS`** | 7 | 367.6 GiB | **217.4 GiB** | 150.2 GiB (`Q6_K`) | `IQ3_XXS` / `IQ3_S` / `MXFP4` | **○** | **SSD** | **✕** | **✕** | Env A での Unsloth 実用上限帯 |
| `UD-IQ3_S` | 8 | 394.5 GiB | 244.3 GiB | 150.2 GiB (`Q6_K`) | `IQ3_S` / `MXFP4` | **△** | **✕** | **✕** | **✕** | Env A 限界枠（DSpark・多並列併用はシビア） |
| `UD-Q3_K_XL` / `UD-Q4_K_XL` / `Q8_0` / `BF16` | 8–9 | 457–651 GiB | 280+ GiB | 150–366 GiB | `Q3_K`〜`BF16` | **✕** | **✕** | **✕** | **✕** | 512 GB 級マシン・参照検証専用 |

### 3.3 `Xylolabs`（速度・精度 `.basalt`）

リポジトリ: [`Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt`](https://huggingface.co/Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt)（Basalt v8 `STQ-Trellis / PAIR1`、`Q8_0` trunk/head/DSpark、`Q6_K` embd、`Q5_K` Engram、`BF16` vision 同梱）

| パック | ディスク | アクティブ (Loaded) | Engram (NVMe) | 量子化構成 | 1214 実測精度 (2×H200 vs 公式) | Env A | Env B | Env C | Env D | 位置づけ |
| :--- | --: | --: | --: | :--- | :--- | :-: | :-: | :-: | :-: | :--- |
| **`DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt`** | 314.7 GiB | **188.8 GiB** | ~126 GiB (`Q5_K`) | `PAIR1` routed experts (171.54 GiB, avg 2.70 bpw) + `Q8_0` trunk/head/DSpark | **Mean KL 0.0748** / **Chat KL 0.0536** / **Mean Top-1 90.30%** / **40/40** | **◎** | **○** | **SSD** | **✕** | **Env A / Env B の `.basalt` 最高精度本命** |
| **`DeepSeek-V4.1-Flash-1214-STQ-1.75bpw.basalt`** | 253.0 GiB | **127.1 GiB** | ~126 GiB (`Q5_K`) | `PAIR1` routed experts (109.89 GiB, avg 1.73 bpw) + `Q8_0` trunk/head/DSpark | Mean KL 0.2068 / Chat KL 0.1623 / Mean Top-1 83.25% / **40/40** | **◎** | **◎** | **◎** | **SSD** | **Env C の最有力本命（60%超 VRAM 常駐）** 兼 Env D の高精度 SSD 3 階層候補 |

> **差別化ポイント**: 本家 Basalt `v0.8.0` は `STQ` v8 パックで `split` / `peer` の両モードに対応した一方、`Xylolabs STQ-2.7bpw.basalt` 内蔵 DSpark の `blk.0.hc_attn_fn.weight` が `Q8_0` のため既定起動（DSpark 有効）は `not the expected fp32 tensor` で失敗する（`--spec 0` 必須）。また標準ビルドは Blackwell (`sm_120`) 中心だが、`llm-server` は `be.linear` 経由で `Q8_0` mHC をそのまま扱う DSpark ローダと自前カーネルにより、**Env A での 2GPU compute peer + DSpark** および **Env D (`sm_86` RTX 3090)** の両方へ展開できる。

### 3.4 `AtomicChat`（速度・精度 `.gguf`）

リポジトリ:
- AD シリーズ: [`AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF`](https://huggingface.co/AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF)（付属: `DeepSeek-V4.1-Flash-1214-DSpark.gguf` 7.92 GiB、`mmproj-DeepSeek-V4.1-Flash-1214-BF16.gguf` 0.91 GiB）
- GSQ-RCO シリーズ: [`AtomicChat/DeepSeek-V4.1-Flash-1214-GSQ-RCO-GGUF`](https://huggingface.co/AtomicChat/DeepSeek-V4.1-Flash-1214-GSQ-RCO-GGUF)（軽量高速帯）

| シリーズ / 量子化 | シャード | ディスク | アクティブ | Engram (NVMe) | 量子化構成 (Experts) | 1214 実測精度 (`metrics.json`) | Env A | Env B | Env C | Env D | 位置づけ |
| :--- | :-: | --: | --: | --: | :--- | :--- | :-: | :-: | :-: | :-: | :--- |
| **AD / `AD-Q2_K`** | 8 | 303.3 GiB | **200.3 GiB** | 103.0 GiB (`Q4_K`) | `Q2_K`(72) + `Q3_K`(36) + **`MXFP4`(12)** | **Text 91.04%** (KL 0.078) / **Code 94.07%** (KL 0.052) | **◎** | **△/SSD** | **✕** | **✕** | **`IQ*` 不使用**。Env A での Phase 1 本命 |
| **AD / `AD-Q3_K`** | 9 | 349.5 GiB | **246.5 GiB** | 103.0 GiB (`Q4_K`) | `Q3_K`(72) + **`MXFP4`(48)** | **Text 95.09%** (KL 0.024) / **Code 96.82%** (KL 0.018) | **△** | **✕** | **✕** | **✕** | **`IQ*` 不使用**。Env A 物理上限の最高精度枠 |
| **AD / `AD-IQ2_XS`** | 8 | 286.3 GiB | **183.3 GiB** | 103.0 GiB (`Q4_K`) | `IQ2_XS`(72) + `Q3_K`(48) | **Text 90.20%** (KL 0.094) / **Code 93.78%** (KL 0.060) | **◎** | **○** | **SSD** | **✕** | Env B の 90% 超 AD 本命 |
| **AD / `AD-IQ1_M`** | 7 | 243.5 GiB | **140.5 GiB** | 103.0 GiB (`Q4_K`) | `IQ1_M`(72) + `IQ2_XS`(36) + `Q3_K`(12) | Text 84.67% (KL 0.230) / Code 90.44% (KL 0.146) | **◎** | **◎** | **△** | **SSD** | 軽量 AD 基準 |
| **GSQ-RCO / `Q2_K-Fast`** | 7 | 282.8 GiB | **179.8 GiB** | 103.0 GiB (`IQ4_NL`) | GSQ-RCO 最適化配分 | Text 89.61% (KL 0.101) / **Code 93.34%** (KL 0.069) | **◎** | **○** | **SSD** | **✕** | Env A/B の高速・高精度候補 |
| **GSQ-RCO / `IQ2_XS`** | 7 | 272.1 GiB | **169.1 GiB** | 103.0 GiB (`IQ4_NL`) | GSQ-RCO 最適化配分 | Text 88.98% (KL 0.115) / **Code 93.37%** (KL 0.073) | **◎** | **◎** | **SSD** | **✕** | Env B のコーディング高速候補 |
| **GSQ-RCO / `IQ2_XXS`** | 7 | 231.9 GiB | **128.9 GiB** | 103.0 GiB (`IQ4_NL`) | `IQ1_M` / `IQ2_XXS` / `IQ2_XS` | Text 85.20% (KL 0.213) / **Code 90.26%** (KL 0.140) | **◎** | **◎** | **○** | **SSD** | **Env C 本命**（129 GiB でコード 90% 超）※`IQ2_XXS-Engram-Q3_K` ならディスク 207.6 GiB |
| **GSQ-RCO / `IQ1_M`** | 7 | 215.6 GiB | **112.6 GiB** | 103.0 GiB (`IQ4_NL`) | `IQ1_S` / `IQ1_M` / `IQ2_XXS` | Text 81.96% (KL 0.308) / Code 88.66% (KL 0.194) | **◎** | **◎** | **◎** | **SSD** | **4 作者中最軽量（112.6 GiB）**。Env C 余裕枠 & **Env D (3090) の SSD 最小スピル本命** |
| AD / `AD-MXFP4` | 10 | 403.3 GiB | ~277 GiB | ~126 GiB (`Q5_K`) | `MXFP4`(120) / `Q8_0` trunk | Text 97.82% / Code 98.45% | **✕** | **✕** | **✕** | **✕** | 512 GB 級・参照用 |

---

## 4. `llm-server` 段階的実装ロードマップ

現在の `llm-server`（`module/llm-server`）は `Q2_K`〜`Q8_0` / `NVFP4` / `E4M3` と Hy4-flash（`.basalt` v2 + 2GPU compute peer + NUMA RAM staging）を実装済み。また `lk_cuda.cu` の `e2m1`・`L2 prefetch` にはすでに `__CUDA_ARCH__ >= 1200` / `>= 900` ガードが入っている。4 作者・4 環境すべてを無理なく支えるため、以下の 4 フェーズで進める。

### Phase 1: `deepseek41` コア実装 + `MXFP4` + 排他ティア配置 + `sm_86` 互換 → `AtomicChat` (`AD-Q2_K` / `AD-Q3_K`)

最小の量子化追加コスト（**`MXFP4` 1 種類のみ**）で実モデル稼働と `llama.cpp` オラクル等価性ゲート（`verify check`）を突破し、同時に Env B/C/D の基盤となるメモリ配置・マルチアーチを最初から正しく設計する。

1. **量子化 (`MXFP4`)**: `engine-core::QuantType::Mxfp4` 追加 → `gguf/src/dequant.rs`（E2M1 32 要素 + E8M0 スケール、`dequant_oracle` で ggml と bit 照合）→ `kernels-c`（AVX2 Q8_0 活性量子化 GEMV/MoE）→ `backend-cuda`（Blackwell `cvt.rn.f16x2.e2m1x2` + Ampere `sm_86` ソフトウェアフォールバック維持）。
2. **アーキテクチャ (`deepseek41`)**:
   - `DeepSeek41Config`（40 層、hidden 5120、384 experts top-6 + 1 shared、clamped SwiGLU、sqrt-softplus + bias ルータ）。
   - 非対称 CED / 圧縮 MLA（128-token ローカル window + 層 20 圧縮器 + 2 段 top-512 インデクサ + 圧縮 FP8/FP4 KV キャッシュ: ~920 B/tok、CUDA 側は FP16 展開→`mma.sync` で `sm_86` / `sm_120` 共通動作）。
   - 2 層 Engram（層 1・層 14、`Q4_K`/`Q5_K`/`Q6_K` 等の行単位逆量子化）。
   - GGUF 分割ローダで `deepseek_v41` / `deepseek4` メタデータと `dspark-*.gguf` サイドカー読み込み（`--spec 0` 切替対応）。
3. **排他 VRAM/RAM ホーム配置（Env B / Env C 必須要件）**:
   - 現行 Hy4-flash の「全エキスパートを RAM へコピーしてから VRAM にも複製する」方式では、Env C（RAM 64 GB + VRAM 96 GB）で 127 GiB のエキスパートを RAM に展開しようとして即 OOM する。
   - **VRAM ホーム（排他常駐）＋ RAM ホーム（残り分のみ配置）＋ `--ram-reserve-mib`** による排他配置を最初から導入する。
4. **マルチアーチビルド (`sm_86` + `sm_120a`)**:
   - `crates/backend-cuda/build.rs` の既定または自動検出で `sm_86`（RTX 3090）と `sm_120a`（Blackwell）の両方をビルド可能にし、新規カーネルもすべて `sm_86` コンパイル＆ `verify cross` 通過をゲート化。
5. **検証ゲート**:
   - 合成 `deepseek41` GGUF で `verify check` / `verify sched` / `verify cross` 通過。
   - 実モデル **`AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF` (`AD-Q2_K`)** で Env A 稼働＋オラクル検証通過（続けて `AD-Q3_K` 互換確認）。

### Phase 2: `IQ*` 量子化 + `.basalt` `deepseek41` + 3 階層 SSD オフロード → `jesdga` / `unsloth` / `AtomicChat GSQ-RCO`（全 4 環境稼働）

公式・定番の `.basalt` / `.gguf` と、Env B・C・D（RTX 3090 + 64 GB RAM）での実用動作を達成する。

1. **量子化 (`IQ*`)**: `IQ1_S`, `IQ1_M`, `IQ2_XXS`, `IQ2_XS`, `IQ2_S`, `IQ3_XXS`, `IQ3_S`, `IQ4_NL` を `QuantType` → `gguf::dequant`（ggml bit 照合）→ `kernels-c` (AVX2) → `backend-cuda`（`sm_86` / `sm_120` 共通）で実装。
2. **`.basalt` コンテナ拡張 (`crates/basalt`)**:
   - `deepseek41` パックの `meta` / `dense.index` / `experts.layout`（IQ 混在） / `engram` / `dspark` 読み込み。
   - 単一 96 GB GPU（Env B/C）、2GPU compute peer（Env A）、単一 24 GB GPU（Env D）すべてへ自動最適化配置。
3. **3 階層 MoE オフロード（Env D 必須要件）**:
   - `VRAM ホットティア → RAM ウォームキャッシュ（LRU / ヒート置換）→ NVMe SSD コールドティア` を実装。
   - RAM 枠に入りきらないエキスパートはモデルファイル（`.basalt` / `.gguf`）上に残し、ミス時に専用非同期 I/O レーンで RAM ティアへ読み込んで CPU 計算→頻出エキスパートを VRAM 昇格させる。
   - Env D 向けに `--route-prior` / `--route-tail-skip`（SSD ミス率の大幅削減）と `--spec 0`（24 GB VRAM 節約）を連携。
4. **検証ターゲット**:
   - Env A/B: **`jesdga UD-IQ1_M.basalt`** ⇄ **`unsloth UD-IQ1_M`** 相互一致、**`unsloth UD-Q2_K_XL`** / `UD-IQ2_XXS` / `UD-IQ3_XXS`、**`AtomicChat AD-IQ2_XS`** / `GSQ-RCO Q2_K-Fast` / `IQ2_XS`。
   - Env C: **`unsloth UD-IQ1_M` / `UD-IQ1_S`**、**`AtomicChat GSQ-RCO IQ2_XXS` / `IQ1_M`**、**`jesdga UD-IQ1_M.basalt`**（SSD スピル 0 確認）。
   - Env D (`sm_86`): **`AtomicChat GSQ-RCO IQ1_M`** (112.6 GiB) / **`unsloth UD-IQ1_S`** (114.0 GiB) の 3 階層オフロード動作・速度検証。

### Phase 3: Basalt v8 `STQ-Trellis (PAIR1)` 対応 → `Xylolabs` `.basalt` (`STQ-2.7bpw` / `STQ-1.75bpw`)

Env A・B・C・D の全環境で最高クラスの精度/サイズ比を達成する。

1. **コンテナ (`experts.layout` v8)**: エキスパート単位の可変ビット幅テーブル（1.50〜4.00 bpw、`PAIR1` 16×16 タイル）読み込み。
2. **カーネル (`PAIR1` + Hadamard-128)**:
   - CPU 側: 符号付き 15-bit (`q15`) Hadamard-128 回転活性 + 整数ペア復号（AVX2、CPU FP32 参照一致）。
   - CUDA 側: Hadamard-128 + `fp16x2` コードブック復号 + FP32 累積（decode）および FP16 タイル GEMM（prefill、`sm_86` / `sm_120` 両対応）。
   - **2GPU `compute peer` + 3 階層オフロード両対応**: 可変ストライドを GPU0 / GPU1 / RAM / SSD ティア間で透過的に扱う。
3. **検証ターゲット**:
   - Env A / Env B: **`Xylolabs STQ-2.7bpw.basalt`** (188.8 GiB, Mean KL 0.0748)。
   - Env C / Env D: **`Xylolabs STQ-1.75bpw.basalt`** (127.1 GiB, Env C で 60% 超 VRAM 常駐、Env D で 3 階層動作)。

### Phase 4: 将来拡張（優先度低・任意）

- **`jesdga` Native MXFP4 2 分割パック**（`-01.basalt` + `-02.basalt` のマルチパート読み込み + `MXFP8` 逆量子化・Engram 対応）。
- **公式 Safetensors 直読み**（[`deepseek-ai/DeepSeek-V4.1-Flash-1214`](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214)）。
- **独自オリジナル量子化**（1〜4 作者の対応と検証基盤が完了した後、気が向いたタイミングで検討）。

---

## 5. 実機運用上の設計注意点（全環境共通 + 本 PC の過去教訓）

1. **Engram の NVMe ストール防止（重要）**
   - Env A では以前 Basalt の `--ple-io direct`（4 KiB ランダム `O_DIRECT` × 256 スレッド）で長プロンプト時に 60 秒ストール（state D）が発生した実測がある（Hy4-flash 278K / Qwen4 196K）。
   - 全環境とも Engram（103〜150 GiB）は RAM へ全常駐させず、**① バッファ付き I/O / `mmap` で余剰 RAM を自然に OS ページキャッシュとして活かす**、**② プレフィルチャンク内の重複行を統合（dedup）してファイルオフセット順にソート読み出しし、同時 I/O スレッド数に上限を設ける**、の 2 点でストールを防ぐ。
   - Env C / Env D のように RAM 64 GB の環境では、Engram の `mmap` ページキャッシュが RAM エキスパートティアを圧迫しないよう、エキスパートティアに `mlock` / `MADV_WILLNEED`、Engram のページイン済み領域には適宜 `MADV_DONTNEED` によるキャッシュ上限管理を行う。
2. **1214 専用エキスパートプロファイル（`.prof`）の自前採取**
   - 個人配布の `.prof` は採用しない。Basalt 同梱の `deepseek41-40x384.prof` は旧 `1017` 計測で 1214 とはルーティング分布がズレるため、**`llm-server` 側に実推論のルーティング統計を `.prof` へ書き出す機能（またはプロファイル採取サブコマンド）**を設け、1214 実測プロファイルを自前生成して使用する（Env C の 96 GB 単GPU や Env D の 24 GB GPU では VRAM ヒット率に直結するため効果が特に大きい）。
3. **KV キャッシュ精度**
   - DeepSeek-V4.1-Flash の 1M コンテキストを 24 GB〜96 GB GPU の全環境で活かすため、最初から圧縮 FP8/FP4 KV（約 920 B/tok、1M でも約 0.97 GiB）パスを前提に設計する。

---

## 6. `llm-launcher` 側の連携予定項目

各 Phase で `llm-server` が実モデルを通過したタイミングで、ランチャー側（`src/llm_launcher/`）を以下の方針で追従させる。

- `src/llm_launcher/backends.py`: `build_llm_server()` の `model_list` に検証済みリポジトリ（`AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF`、`AtomicChat/DeepSeek-V4.1-Flash-1214-GSQ-RCO-GGUF`、`jesdga/DeepSeek-V4.1-Flash-1214-Basalt`、`unsloth/DeepSeek-V4.1-Flash-1214-GGUF`、`Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt`）を順次追加（`.basalt` は既定パックを `include` 指定し、不要な 511 GB 分割パックの誤取得を防ぐ）。
- `src/llm_launcher/installer.py`: `llm-server` の CUDA ビルド時にローカル GPU の Compute Capability（`sm_86` / `sm_120a` 等）を自動検出して `LK_CUDA_ARCHES` に渡す（RTX 3090 環境でそのままビルド可能にする）。
- `src/llm_launcher/static/setup.js`: `deepseek41` 家系判定と環境別推奨設定（VRAM + RAM 容量に応じたモデル・量子化ガイダンス、Env D での `--spec 0` / SSD 3 階層案内、自前 `.prof`・DSpark サイドカー・コンテキスト推奨値の自動付与）。
- `tests/test_llm_server_backend.py`: モデル一覧・既定フラグ・環境別推奨計算・シャード / `.basalt` 解決の単体テスト追加。

---

## 7. 実装・数値検証結果（2026-12-16 時点）

Phase 1〜3 および `llm-launcher` 連携の全コンポーネントを `deepseek_v4_flash_setup` ブランチ上に実装し、以下の検証ゲートをすべて通過しました（実測値）。

| 検証ゲート | 対象 | 実測結果 |
| :-- | :-- | :-- |
| 量子化逆量子化オラクル (`dequant_oracle`) | 全 23 型 (`MXFP4`, `IQ4_NL`, `IQ3_S/XXS`, `IQ2_S/XS/XXS`, `IQ1_S/M`, `Q5_K`, `Q6_K` 等) vs `refs/oracle/ggml_dequant` | 全 23 型 **`max rel 0e0`** (PASS) |
| CUDA 量子化パリティ (`cuda_mxfp4_and_iq_quant_match_cpu`) | 11 型 (`MXFP4`, `IQ4_NL`, `Q5_K`, `Q6_K`, `IQ1`–`IQ3`) の GPU 逆量子化・decode GEMV (`m=1,3`)・FP16 TC GEMM (`m=20`) | 全型 PASS (`dequant < 1e-5`, `m=1,3 < 1e-4`, `m=20 < 5e-3`) |
| `deepseek41` vs `llama.cpp` オラクル (`deepseek41_matches_llama_cpp`) | 6 層合成モデル（mHC 20-iter Sinkhorn-Knopp / Single-KV MQA + De-RoPE / YaRN / 2 段 candidate block インデクサ / Engram blocked-latch / `sqrt(softplus)` MoE） | F32: `2tok` **2.623e-6**, `24tok` **1.907e-6** (`argmax_mm=0`) / Q8_0・MXFP4: 全ステップ **`argmax_mm=0`** (PASS) |
| スケジューラ不変性 + CUDA ⇄ CPU (`deepseek41_scheduler_and_cuda_parity`) | chunked prefill (`cap=5`) + 2 系列バッチ、F32 / MXFP4 | sched: **`0.000e0`** (bit-identical) / CUDA vs CPU: F32 **1.187e-3**, MXFP4 **4.335e-3** (`argmax_mm=0`) |
| 排他的 VRAM/RAM 配置 + 3 階層 SSD オフロード + `.prof` (`deepseek41_three_tier_offload_and_prof_parity`) | MXFP4 36 エキスパートを 6 VRAM スロット + 6 RAM スロット + SSD 退避（50 SSD reads / 50 evictions）で実行 | 3-tier vs full GPU: **`0.000e0`** (bit-identical) / vs CPU: **4.335e-3** (`argmax_mm=0`) |
| `.basalt` v8 `STQ-Trellis PAIR1` + `MXFP8` Engram (`deepseek41_basalt_v8_stq_pair1_and_mxfp8_engram_end_to_end`) | v2 `.basalt` コンテナ + `experts.layout` v8 可変ビット幅 (`192..=212`) + `MXFP8` (type 43) Engram + `dspark/gguf` セクション、3 階層 CUDA vs AVX2 `q15` CPU | CUDA vs CPU: **1.331e-4** (mean **2.749e-5**, `argmax_mm=0`) / 単体 CUDA `PAIR1` decode: **6.23e-7**, TC prefill: **1.21e-3** |
| Clean-Room `DSpark` (`dflash`) + 0-VRAM `SuffixDrafter` (`deepseek41_dspark_and_suffix_speculative_parity`) | 3 段 mHC ブロック投機ドラフタ（`Q8_0` mHC ネイティブ対応）＋ `RadixCache` SWA+DSpark スナップショット復元＋スタンドアロン `SuffixDrafter` | CPU vs CUDA `propose_dspark`: **5/5 トークン一致** (`max_conf_diff = 2.682e-7`) / `spec_k=5` vs `spec_k=0` chunked prefill + RadixCache 復元: **bit-exact** (`hits=16, drafted=52`) / `SuffixDrafter`: **bit-exact** (PASS) |
| ワイド `k` CUDA デコード GEMV 回帰 (`gemv_wide_k_m1_matches`) | `Q8_0` (`k=20480, n=24` = `dspark.blk.*.hc_*_fn` / `k=15360, n=64`) `m=1,2` および `F32` (`k=15360, n=1088`) `m=1` の 48 KiB 動的共有メモリ上限フォールバック | 全形状 0-smem パスへ安全フォールバックし参照一致 (PASS) |
| マルチアーキ CUDA リリースビルド | `LK_CUDA_ARCHES="compute_86,code=sm_86;compute_120a,code=sm_120a"` で `server` + `verify` | **`sm_86` (RTX 3090) & `sm_120a` (Blackwell) 両対応ビルド成功** |
| CI ゲート (`scripts/ci.sh`) + `llm-launcher` pytest | `cargo fmt --check`, `cargo clippy -D warnings` (CPU/CUDA), `cargo test --workspace --release` (`backend-cuda` 59/59 PASS), `verify sched/check/cross`, `pytest tests/test_llm_server_backend.py` (13/13) | **ALL GATES PASSED** |

### 起動コマンド例（Env A〜D）

```bash
# Env A / Env B / Env C (.basalt v8 STQ または jesdga .basalt — 排他的 VRAM/RAM + 自前 .prof 記録)
./target/release/llm-server \
  --model /path/to/DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt \
  --backend cuda --host-experts \
  --ram-reserve-mib 4096 \
  --record-expert-profile data/profiles/deepseek41-1214.prof \
  --port 8080

# Env C / Env D (GGUF — unsloth / AtomicChat、RAM 64 GB + RTX 3090 24 GB 向け 3 階層 SSD オフロード)
./target/release/llm-server \
  --model /path/to/DeepSeek-V4.1-Flash-1214-UD-IQ2_XXS-00001-of-NNNNN.gguf \
  --backend cuda --host-experts \
  --ram-reserve-mib 6144 --spec 0 \
  --expert-profile data/profiles/deepseek41-1214.prof \
  --port 8080
```

---

## 8. 実機ベンチマーク記録（1M / Native FP4-FP8 KV コンテキスト）

計測環境 **Env A**: 2× NVIDIA RTX PRO 4000 Blackwell (24 GB VRAM × 2, `sm_120`, CUDA 13.2) + Dual Xeon E5-2699 v4 (44 cores / 88 threads, 2 NUMA) + RAM 256 GB (247 GiB)。  
対象パック: `Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt` — `DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt` (314.7 GiB, STQ-Trellis v8 `PAIR1`, `Q8_0` trunk/DSpark, `Q6_K` head, `Q5_K` Engram)。  
計測スクリプト: `bench_dsv41.py all`（単独 4 ケース `temperature=0.0` + 並列 `c=2` staggered / `c=4` `temperature=0.6`, 共有システムプロンプト ~350 tok）。

### 8.1 Basalt `v0.8.0` (`e9411f12b`) ベースライン（1M / `--kv fp8` / `--gpu 0,1 --gpu-mode split`）

- **既定起動（DSpark 有効）の挙動**:
  - レイヤ分割 `0..19` (CUDA0) / `20..39 + head + drafter` (CUDA1)、1M `--kv fp8` (`0.97 GiB`) の計画までは通過した直後、内蔵 `dspark/gguf` のロードで以下エラーにより終了（exit code 1）:
    `basalt: error: dspark: blk.0.hc_attn_fn.weight is not the expected fp32 tensor`
  - 原因: `Xylolabs STQ-2.7bpw.basalt` の `dspark/gguf` セクションでは `blk.{0,1,2}.hc_{attn,ffn}_fn.weight` (`[20480, 24]`) が `Q8_0` 量子化で格納されているため、F32 を要求する上流 Basalt `v0.8.0` の DSpark ローダと非互換。
- **`--spec 0` 起動構成（ベースライン計測条件）**:
  - コマンド: `bin/basalt serve DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt --alias deepseek41 --host 127.0.0.1 --port 18080 --gpu 0,1 --gpu-mode split --max-context 1048576 --kv fp8 --spec 0 --max-running 4 --stall-seconds 300 --health-loading 503`
  - 起動時間: **91.7 s**（`loaded 179.4 GiB 95.2s`、dense `7.86 GiB`、`1M --kv fp8` 理論上限 `0.97 GiB`）
  - 配置・メモリ:
    - GPU0: `23,354 MiB` 使用（レイヤ `0..19`、VRAM エキスパートティア `17.88 GiB` = `1,580` スロット = 平均 `79/384` per layer、21%）
    - GPU1: `23,391 MiB` 使用（レイヤ `20..39 + head`、VRAM エキスパートティア `17.65 GiB` = `1,560` スロット = 平均 `78/384` per layer、20%）
    - 合計 VRAM エキスパート: **`3,140` スロット (`35.53 GiB`)**（可変バイト幅パッキング）、RAM エキスパート: `171.6 GiB` (`384/384` 全常駐、file spill `0`)、CPU プール `43 workers`
    - 実行後 `basalt` プロセス: `VmRSS = 181.98 GB` / **`VmSwap = 0 kB`**

| ベンチマーク項目 | prompt / comp | TTFT | Prefill tok/s | Decode tok/s | Total / Wall | 備考 (`hit` / `pcie`) |
| :--- | --: | --: | --: | --: | --: | :--- |
| `math_warm` (greedy) | 43 / 24 | 3.19 s | 13.5 | **20.41** | 4.32 s | `hit=83.2%`, `pcie=6.6%` (`391`) |
| `japanese_256` (greedy) | 88 / 256 | 2.22 s | 39.6 | **26.66** | 11.79 s | `hit=90.2%`, `pcie=3.0%` |
| `python_256` (greedy) | 62 / 256 | 2.44 s | 25.4 | **24.15** | 13.00 s | `hit=88.1%`, `pcie=3.9%` |
| `long_prefill` (greedy) | 3,735 / 128 | 6.86 s | **544.5** | **21.62** | 12.73 s | `hit=87.2%`, `pcie=4.4%` (`StqPeerPrefill`) |
| `parallel_c2_staggered` (`temp=0.6`) | 377–382 / 256 | 5.56 / 10.98 s | — | avg **14.23** / agg **13.98** | 18.31 s | `hit=84.8–84.9%`, `pcie=5.5%` (steady `28 tok/s`) |
| `parallel_c4` (`temp=0.6`) | 377–382 / 512 | 5.68–17.29 s | — | avg **9.74** / agg **18.66** | 27.44 s | `hit=83.2–83.6%`, `pcie=6.2–6.3%` (steady `38 tok/s`, r1 は `376c` プレフィックス再利用) |

### 8.2 `llm-server` 1M / `--kv fp4` 参照ベースライン（DSpark 導入前、`--spec 0`）

- 起動条件: `--backend cuda --host-experts --kv fp4 --context-len 1048576 --kv-blocks 65536 --max-seqs 4 --ram-reserve-mib 4096 --expert-profile deepseek41-1214.prof`
- 起動時間: **63 s**、KV 確保後の GPU0 空き VRAM `13.90 GiB`
- 配置・メモリ: GPU0 `762` スロット + Peer GPU1 `1,497` スロット = 合計 **`2,259` スロット (`34.22 GiB`)**（固定 max-blob `15.51 MiB` 割当）、RAM エキスパート `15,360` (`171.55 GiB`)、`ssd_cold_experts = 0`、`ssd_reads = 0`、`VmSwap = 0 kB`
- 実測速度（DSpark 導入前）: 単独デコード **4.05 tok/s**（TTFT `2.47 s`、`tier hit rate 46.1% → 61.4%`）

### 8.3 `llm-server` 1M / `--kv fp4` + Clean-Room `DSpark` (`--draft-experts 32`) + `SuffixDrafter`

- **起動構成**:
  - コマンド: `./module/llm-server/target/release/llm-server --model DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt --backend cuda --host-experts --kv fp4 --context-len 1048576 --kv-blocks 65536 --max-seqs 4 --decode-prefill-tokens 16 --decode-prefill-interval 2 --ram-reserve-mib 4096 --draft-experts 32 --expert-profile deepseek41-1214.prof --host 127.0.0.1 --port 18080`
  - 起動時間: **65.7 s**（内蔵 `dspark/gguf` 474 テンソル / **`2.316 GiB`** を `0.43 s` でロード；上流 Basalt `v0.8.0` が `Q8_0` mHC で起動失敗する同パック上でネイティブ稼働）
  - 配置・メモリ:
    - 1M `--kv fp4` + DSpark 確保後の GPU0 空き VRAM: `11.43 GiB`
    - 合計 VRAM エキスパート: GPU0 `599` スロット + Peer GPU1 `1,497` スロット = **`2,096` スロット (`31.75 GiB`)**（固定 max-blob `15.51 MiB` 割当）
    - RAM エキスパート: `15,360` (`171.55 GiB`)、`ssd_cold_experts = 0`、`ssd_reads = 0`
    - 実行後使用量: GPU0 `22,550 MiB` / GPU1 `23,973 MiB`、`llm-server` プロセス `VmRSS = 183.63 GiB` (`192,554,060 kB`) / **`VmSwap = 0 kB`**、`schedule failed = 0`

| ベンチマーク項目 | prompt / comp | TTFT | Prefill tok/s | Decode tok/s | Total / Wall | DSpark 採択・備考（区間 / 累計） |
| :--- | --: | --: | --: | --: | --: | :--- |
| `math_warm` (greedy) | 43 / 24 | 4.15 s | 10.4 | **4.38** | 9.40 s | `391`、req `accept=56.0%` / `mean_committed=2.40` |
| `japanese_256` (greedy) | 88 / 256 | 2.79 s | 31.5 | **4.87** | 55.18 s | req `accept=61.1%` / `1.84`（累計 `60.5%`）、`tier_hit=64.3%` |
| `python_256` (greedy) | 62 / 256 | 6.40 s | 9.7 | **5.68** | 51.34 s | req **`accept=86.5%` / `4.47`**（累計 `73.9%` / `2.60`、**+40%** vs `--spec 0`） |
| `long_prefill` (greedy) | 3,735 / 128 | 60.40 s | **61.8** | **4.18** | 90.76 s | req `accept=53.7%` / `2.65`（累計 `68.9%` / `2.61`） |
| `parallel_c2_staggered` (`temp=0.6`) | 377–382 / 256 | 7.93 / 11.55 s | — | avg **2.33** / agg **3.85** | 66.49 s | batch `accept=38.5%` / `2.40`（累計 `56.9%` / `2.55`） |
| `parallel_c4` (`temp=0.6`) | 377–382 / 512 | 1.07–14.71 s | — | avg **1.61** / agg **5.56** | 92.04 s | batch `accept=42.3%` / `2.20`（累計 `51.1%` / `2.41`）、`r0` は RadixCache+DSpark 復元で `TTFT=1.07s` |

### 8.4 3 構成比較サマリと次段の高速化ボトルネック

| 比較項目 | Basalt `v0.8.0` (`1M/fp8`, `--spec 0`) | `llm-server` (`1M/fp4`, `--spec 0`) | `llm-server` (`1M/fp4` + Clean-Room `DSpark` 32 exp + `SuffixDrafter`) |
| :--- | :--- | :--- | :--- |
| 起動時間 | 91.7 s | **63.0 s** | **65.7 s**（DSpark ロード `0.43 s`） |
| `STQ-2.7bpw` 内蔵 DSpark (`Q8_0` mHC) | 起動不可 (`fp32` 要求エラー) | 無効 (`--spec 0`) | **ネイティブ稼働 (`2.316 GiB`, 採択率 `51–86.5%`)** |
| GPU エキスパート配置 (`tier_hit_rate`) | **`3,140` スロット** 可変パッキング (`83.2–90.2%`) | `2,259` スロット 固定 max-blob (`46.1–61.4%`) | `2,096` スロット 固定 max-blob (`45.7–64.3%`) |
| 単独デコード (`math` / `jp` / `python`) | **20.41 / 26.66 / 24.15 tok/s** | 4.05 tok/s (参照) | **4.38 / 4.87 / 5.68 tok/s**（最大 **+40%** 改善） |
| 長文プレフィル (`3,735 tok`) | **544.5 tok/s** (TTFT `6.86 s`) | — | 61.8 tok/s (TTFT `60.40 s`) / decode `4.18 tok/s` |
| 並列 `C=2` / `C=4` (aggregate) | **13.98 / 18.66 tok/s** (steady `28 / 38`) | — | 3.85 / 5.56 tok/s (`RadixCache` プレフィックス再利用確認) |
| メモリ健全性 (`VmSwap` / `ssd_reads`) | `0 kB` / `0` | `0 kB` / `0` | **`0 kB` / `0`** |

**実測ログから確定した次段（優先度 2〜4）の主要ボトルネック**:
1. **可変サイズ STQ スロットパッキング（最優先）**: `llm-server` は全エキスパートを最大サイズ `15.51 MiB` の均一スロットで確保しているため `2,096` スロット（`tier_hit_rate = 45.7–64.3%`）に留まる。Basalt 同等の可変サイズパッキングを導入すると `~3,100` スロット（`83–90%` ヒット）へ拡大し、PCIe ミス転送量を約 1/3〜1/4 に圧縮できる。
2. **CPU + PCIe ハイブリッド MoE デコード有効化（`cpu_pairs = 0` 解消）**: 計測ログ上で全エキスパートミスが PCIe 経由 GPU 実行（`cpu_pairs = 0`, `pcie_dec_exp = 71,680`）となっており、Dual Xeon 44 コアの AVX2 `PAIR1` CPU 実行と PCIe 転送を並列分割するハイブリッドパスを STQ に適用すれば、単独・並列双方のデコード帯域を大幅に底上げできる。
3. **Peer GPU 並列プレフィル（`StqPeerPrefill` 相当）**: `long_prefill` の `61.8 tok/s` vs Basalt `544.5 tok/s` の差は、Peer GPU1 常駐エキスパートの分散プレフィル計算およびバッチ TC GEMM 化の有無に起因するため、2GPU 分散プレフィル経路の導入が長文 TTFT 短縮に最も効く。
