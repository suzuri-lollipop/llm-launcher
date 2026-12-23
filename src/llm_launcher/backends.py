"""バックエンド(vllm / sglang / llama.cpp / FreeToken / Strata / Project Maya)の定義と起動コマンド組み立て。

各バックエンドは通常 `module/` 配下の git submodule だが、
フォーク (freetoken-fork) は `module/fork/` 配下の非追跡 clone を使う
(フォルダの .gitkeep だけを追跡。詳しくは module/fork/README.md)。

設計:
  - 起動引数の **型・choices・既定値** は `fields/<backend>.json` 正表が権威。
    正表は `python -m llm_launcher.gen_fields` で submodule ソースから生成する
    (vLLM の tool/reasoning parser 51/34種、quantization 30種、kv-cache-dtype 等は
    ソース実在値。SGLang は arg_groups/fields AST 抽出 491 flags)。
  - このファイルは UI に出すフラグの選択 + 日本語ラベル/セクション/上書き用の
    choices (動的生成で抽出不能だったもの) だけを管理する。
    正表に無いフラグを参照した場合は埋め込みフォールバックで補完する。
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

FIELDS_DIR = Path(__file__).parent / "fields"

# 派生バックエンド (fork 等) は専用の fields/<id>.json があるまで基底の正表を流用する。
# `python -m llm_launcher.gen_fields` で fork ソースから生成すればそれが優先される。
TABLE_FALLBACK: dict[str, str] = {"freetoken-fork": "freetoken", "strata-fork": "strata"}

# フォーク系バックエンドのクローンディレクトリ名 (module/fork/ 直下)。
# `git clone` は既定でリポジトリ同名のディレクトリを作る (Strata / FreeToken = 大文字始まり)ため、
# 実ディレクトリは大小文字を無視して解決する (fork_dir / backend_for)。
FORK_CLONE_DIRS: dict[str, str] = {"freetoken-fork": "freetoken", "strata-fork": "strata"}


def fork_dir(root: Path, name: str) -> str | None:
    """module/fork/<name> の実在ディレクトリを (大小文字を問わず) 相対パスで返す。無ければ None。"""
    base = root / "module" / "fork"
    if (base / name).is_dir():
        return f"module/fork/{name}"
    try:
        for p in sorted(base.iterdir()):
            if p.is_dir() and p.name.lower() == name.lower():
                return f"module/fork/{p.name}"
    except OSError:
        pass
    return None

_tables: dict[str, dict[str, Any]] = {}


def load_table(backend_id: str) -> dict[str, Any]:
    if backend_id not in _tables:
        bid = backend_id
        p = FIELDS_DIR / f"{bid}.json"
        if not p.exists() and bid in TABLE_FALLBACK:
            bid = TABLE_FALLBACK[bid]
            p = FIELDS_DIR / f"{bid}.json"
        _tables[backend_id] = json.loads(p.read_text("utf-8")) if p.exists() else {}
    return _tables[backend_id]


# llama.cpp は C++ 独自 DSL のため生成器の網羅が弱い部分があり、
# ソース照合済みの補完表を持つ (型・既定値は common/arg.cpp と common.h ベース)。
LLAMA_SUPPLEMENT: dict[str, dict[str, Any]] = {
    "--model": {"type": "str"},
    "--alias": {"type": "str"},
    "--hf-repo": {"type": "str"}, "--hf-file": {"type": "str"}, "--hf-token": {"type": "str"},
    "--chat-template": {"type": "str"},
    "--jinja": {"type": "bool"},
    "--reasoning": {"type": "select", "choices": ["auto", "on", "off"]},
    "--lora": {"type": "str"},
    "--ctx-size": {"type": "int", "default": "4096"},
    "--n-gpu-layers": {"type": "int", "default": "0"},
    "--batch-size": {"type": "int", "default": "2048"},
    "--ubatch-size": {"type": "int", "default": "512"},
    "--parallel": {"type": "int", "default": "1"},
    "--threads": {"type": "int", "default": "0"},
    "--flash-attn": {"type": "select", "choices": ["auto", "on", "off"], "default": "auto"},
    "--load-mode": {"type": "select", "choices": ["auto", "none", "mmap", "mmap+mlock"], "default": "auto"},
    "--cache-type-k": {"type": "select", "choices": ["", "f32", "f16", "bf16", "q8_0", "q4_0", "iq4_nl", "mxfp4"], "default": "f16"},
    "--cache-type-v": {"type": "select", "choices": ["", "f32", "f16", "bf16", "q8_0", "q4_0", "iq4_nl", "mxfp4"], "default": "f16"},
    "--defrag-thold": {"type": "float"},
    "--temp": {"type": "float", "default": "0.80"},
    "--top-k": {"type": "int", "default": "40"},
    "--top-p": {"type": "float", "default": "0.95"},
    "--min-p": {"type": "float", "default": "0.05"},
    "--repeat-penalty": {"type": "float", "default": "1.00"},
    "--presence-penalty": {"type": "float", "default": "0.00"},
    "--frequency-penalty": {"type": "float", "default": "0.00"},
    "--seed": {"type": "int", "default": "-1"},
    "--host": {"type": "str", "default": "127.0.0.1"},
    "--port": {"type": "int", "default": "8080"},
    "--api-key": {"type": "str"},
    "--no-webui": {"type": "bool"},
    "--webui-path": {"type": "str"},
    "--metrics": {"type": "bool"},
    "--slots": {"type": "bool"},
    "--no-cont-batching": {"type": "bool"},
    "--embedding": {"type": "bool"},
    "--timeout-keep-alive": {"type": "int", "default": "5"},
    "--warmup": {"type": "bool"},
    "--spec-type": {"type": "select", "choices": ["", "none", "draft-model", "ngram", "ngram-mod", "cheat-sheet", "dflash", "eagle3"]},
}

# 動的生成 (レジストリ・関数) で正表が空になった分の選択肢補完。
CHOICE_SUPPLEMENT: dict[str, dict[str, list[str]]] = {
    "sglang": {
        "--kv-cache-dtype": ["", "auto", "fp8_e5m2", "fp8_e4m3", "bf16", "bfloat16"],
        "--dtype": ["", "auto", "float16", "bfloat16", "float32"],
        "--schedule-policy": ["", "lpm", "fcfs", "random", "priority"],
        "--sampling-backend": ["", "flashinfer", "pytorch"],
        "--log-level": ["", "critical", "error", "warning", "info", "debug"],
        "--tool-call-parser": ["", "auto", "deepseek", "deepseekv3", "glm", "glm4", "gpt-oss", "kimi_k2",
                               "llama_3_1", "mistral", "phi4", "qwen", "qwen25", "pythonic", "step3", "step3p5"],
        "--reasoning-parser": ["", "deepseek_r1", "deepseek_v3", "glm45", "qwen3", "qwen3_thinking",
                               "qwen3_moe", "kimi_k2", "minimax_m2", "mistral", "step3", "olmo3"],
    },
    "vllm": {
        "--generation-config": ["", "auto", "vllm"],
        "--distributed-executor-backend": ["", "mp", "ray", "uni", "external_launcher"],
        "--uvicorn-log-level": ["", "critical", "error", "warning", "info", "debug", "trace"],
        "--chat-template-content-format": ["", "auto", "string", "openai"],
    },
    "freetoken": {
        "--model-source": ["", "huggingface", "modelscope"],
        # --ple-backend は正表の choices が権威 (fork は gpu を持つため補完で潰さない)
        "--nvfp4-backend": ["", "auto", "marlin", "flashinfer", "triton"],
        "--moe-cache-policy": ["", "lru"],
        # naive = ハイブリッド GDN のリクエスト跨ぎ状態再利用を無効化 (純正 opt-out)。
        # 空 = radix (エンジン既定)。事故時の cold 再計算ガードは fork 側が持つ。
        "--cache-type": ["", "radix", "naive"],
    },
}

# 正表自体がSparseな vllm 数値/文字列系の補完 (arg_utils.py 準拠)
VLLM_SUPPLEMENT: dict[str, dict[str, Any]] = {
    "--model": {"type": "str"}, "--served-model-name": {"type": "str"},
    "--tokenizer": {"type": "str"}, "--revision": {"type": "str"},
    "--chat-template": {"type": "str"}, "--download-dir": {"type": "str"},
    "--api-key": {"type": "str"}, "--root-path": {"type": "str"},
    "--max-model-len": {"type": "int"}, "--seed": {"type": "int"},
    "--block-size": {"type": "int"}, "--max-num-seqs": {"type": "int"},
    "--max-num-batched-tokens": {"type": "int"},
    "--cpu-offload-gb": {"type": "float", "default": "0"},
    "--pipeline-parallel-size": {"type": "int"}, "--data-parallel-size": {"type": "int"},
    "--max-logprobs": {"type": "int", "default": "20"},
    "--max-loras": {"type": "int", "default": "1"}, "--max-lora-rank": {"type": "int"},
    "--host": {"type": "str"},
}

# 抽出時に付くノイズ (help文言の断片・sentinel・空コンテナ) を弾く
_JUNK_DEFAULTS = {"unused", "%s", "n", "()", "[]", "{}", "none",
                  "argparse.suppress", "suppress", "true", "false", "none"}

_alias_index: dict[str, dict[str, str]] = {}


def _resolve_alias(backend_id: str, flag: str) -> str:
    """--tp-size のような alias でも正表の本体エントリを引けるようにする。"""
    idx = _alias_index.get(backend_id)
    if idx is None:
        idx = {}
        for prim, spec in load_table(backend_id).items():
            for a in (spec or {}).get("aliases", []):
                idx.setdefault(a, prim)
        _alias_index[backend_id] = idx
    return idx.get(flag, flag)


def _spec(backend_id: str, flag: str) -> dict[str, Any]:
    """正表→補完表の順で {type,choices,default} を解決する (alias 追従)。"""
    table = load_table(backend_id)
    spec = dict(table.get(flag) or table.get(_resolve_alias(backend_id, flag)) or {})
    if backend_id == "llamacpp":
        spec = {**spec, **{k: v for k, v in LLAMA_SUPPLEMENT.get(flag, {}).items() if v not in (None, [])}}
    sup = (VLLM_SUPPLEMENT if backend_id == "vllm" else {})
    spec = {**sup.get(flag, {}), **{k: v for k, v in spec.items() if v not in (None, [])}} if backend_id == "vllm" else spec
    # 基底バックエンドの補完を先に当て、派生 (fork) 専用の補完があればそれが上書きする
    for ch_key in (TABLE_FALLBACK.get(backend_id, backend_id), backend_id):
        if flag in CHOICE_SUPPLEMENT.get(ch_key, {}):
            spec = {**spec, "choices": CHOICE_SUPPLEMENT[ch_key][flag]}
    d = spec.get("default")
    if isinstance(d, str) and (d.strip().lower() in _JUNK_DEFAULTS or d.strip() in ("()", "[]", "{}")):
        # ただし choices に実在する値は junk ではなく正当な既定値
        if not (isinstance(spec.get("choices"), list) and d in spec["choices"]):
            spec.pop("default")
    if isinstance(d, bool):
        # bool 既定は store_true 意味 → bool 型へ正規化し既定値は空にする
        spec.setdefault("type", "bool")
        spec["default"] = "" if not d else ""
    if spec.get("type") == "bool":
        spec.pop("default", None)
    return spec


# ---------------------------------------------------------------------------
# UI フィールド構築ヘルパ (正表参照型)
# ---------------------------------------------------------------------------


def fld(backend_id: str, flag: str, label: str, *, section: str = "model",
        placeholder: str = "", help: str = "", default: str | None = None,
        ftype: str | None = None, choices: list[str] | None = None,
        default_on: bool = True, required: bool = False) -> dict[str, Any]:
    spec = _spec(backend_id, flag)
    ch = choices if choices is not None else spec.get("choices")
    t = ftype or spec.get("type") or "str"
    if ch and ftype is None and t != "bool":
        t = "select"          # 選択肢が抽出できた項目は select 化
    key = re.sub(r"^--", "", flag).replace("-", "_")
    d = spec.get("default") if default is None else default
    if d is None:
        d = ""
    if t == "bool":
        d = ""
    if t == "select":
        ch = list(ch or [])
        if "" not in ch:
            ch.insert(0, "")
        if d and d not in ch:
            ch.insert(1, d)
    entry: dict[str, Any] = {"key": key, "flag": flag, "type": t, "label": label,
                             "section": section, "placeholder": placeholder,
                             "default": str(d) if d != "" else "", "help": help or spec.get("help", "")[:160],
                             "required": bool(required)}
    # bool 以外の送信 ON/OFF 既定 (auto 決定を上書きしうる項目は False)
    entry["default_on"] = bool(default_on) or bool(required)
    if t == "select":
        entry["options"] = ch
    return entry


# セットアップ画面 (プロファイル編集の起動パラメータ) のセクション表示順。
# FreeToken のセットアップを基準に全バックエンドで統一する (SECTION_ORDER)。
# 以前は「フィールドリストでの初出順」だったため、項目を追加するたびに
# バックエンドごとに順序がずれていた (例: llama.cpp の exec が server の後に出る)。
# sampling は llama.cpp だけのセクションで、tools の後 / logs の前に置く。
SECTION_ORDER: tuple[str, ...] = (
    "model", "parallel", "sched", "cache", "exec", "server", "tools", "sampling", "logs",
)

SECTIONS_JA = {
    "model": "モデル・提供設定",
    "parallel": "並列・分散",
    "sched": "スケジューリング・メモリ",
    "cache": "KVキャッシュ・オフロード",
    "exec": "実行エンジン・最適化",
    "server": "サーバー・API",
    "tools": "ツール呼び出し・推論・LoRA",
    "sampling": "デフォルトサンプリング",
    "logs": "ログ・可観測性",
}


def sections_order(backend: dict[str, Any]) -> list[str]:
    """実際に存在するセクションだけを SECTION_ORDER (FreeToken 基準) の順で返す。
    未知のセクションは初出順で末尾に回す (新しいセクションが失われないように)。"""
    present: list[str] = []
    for f in backend.get("fields", []):
        s = f.get("section", "model")
        if s not in present:
            present.append(s)
    known = [s for s in SECTION_ORDER if s in present]
    return known + [s for s in present if s not in SECTION_ORDER]


# ---------------------------------------------------------------------------
# バックエンド定義
# ---------------------------------------------------------------------------


def build_vllm() -> dict[str, Any]:
    b = "vllm"
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--model", "モデル", placeholder="Qwen/Qwen2.5-7B-Instruct またはローカルパス"),
        F("--served-model-name", "提供モデル名", placeholder="省略時は --model"),
        F("--tokenizer", "トークナイザー (任意)", placeholder="モデルと異なる場合のみ"),
        F("--revision", "リビジョン/ブランチ (任意)"),
        F("--chat-template", "チャットテンプレートファイル (任意)"),
        F("--chat-template-content-format", "テンプレート内容形式", choices=None),
        F("--max-model-len", "最大コンテキスト長", placeholder="空=自動 (モデルの学習長)"),
        F("--dtype", "dtype"),
        F("--quantization", "量子化"),
        F("--load-format", "ウェイト読み込み形式"),
        F("--kv-cache-dtype", "KVキャッシュ量子化", help="fp8 系で KV メモリを削減"),
        F("--download-dir", "ダウンロード先ディレクトリ (任意)"),
        F("--trust-remote-code", "trust-remote-code"),
        F("--seed", "乱数シード", placeholder="空=ランダム"),
        F("--generation-config", "生成設定"),
        F("--tensor-parallel-size", "Tensor 並列数 (TP)", section="parallel"),
        F("--pipeline-parallel-size", "Pipeline 並列数 (PP)", section="parallel", placeholder="1"),
        F("--data-parallel-size", "Data 並列数 (DP)", section="parallel", placeholder="1"),
        F("--enable-expert-parallel", "Expert 並列 (MoE)", section="parallel"),
        F("--distributed-executor-backend", "実行バックエンド", section="parallel", help="空=自動"),
        F("--gpu-memory-utilization", "GPUメモリ使用率", section="sched"),
        F("--cpu-offload-gb", "CPUオフロード (GB)", section="sched", placeholder="0"),
        F("--max-num-batched-tokens", "最大バッチトークン数", section="sched", placeholder="自動"),
        F("--max-num-seqs", "最大同時系列数", section="sched", placeholder="自動"),
        F("--block-size", "KVブロックサイズ", section="sched", placeholder="自動 (16)"),
        F("--enable-prefix-caching", "prefix caching", section="sched"),
        F("--enable-chunked-prefill", "chunked prefill", section="sched", help="v1エンジンでは既定で有効"),
        F("--enforce-eager", "eager モード (CUDA graph 無効)", section="sched"),
        F("--host", "ホスト", section="server", default="0.0.0.0"),
        F("--port", "ポート", section="server"),
        F("--api-key", "API キー", section="server", placeholder="設定すると Bearer 認証"),
        F("--root-path", "ルートパス (任意)", section="server", help="リバースプロキシ配下運用時"),
        F("--uvicorn-log-level", "uvicornログレベル", section="server"),
        F("--disable-uvicorn-access-log", "accessログ無効", section="server"),
        F("--disable-fastapi-docs", "/docs 無効", section="server"),
        F("--allow-credentials", "CORS credentials", section="server"),
        F("--enable-auto-tool-choice", "auto tool choice", section="tools", help="--tool-call-parser と併用必須"),
        F("--tool-call-parser", "ツール呼び出しパーサー", section="tools"),
        F("--reasoning-parser", "思考 (reasoning) パーサー", section="tools"),
        F("--enable-lora", "LoRA有効", section="tools"),
        F("--max-loras", "LoRA最大数", section="tools"),
        F("--max-lora-rank", "LoRA最大ランク", section="tools", placeholder="16"),
        F("--max-logprobs", "最大logprobs", section="tools"),
        F("--disable-log-stats", "統計ログ無効", section="logs"),
    ]
    return _backend_meta(b, fields)


def build_sglang() -> dict[str, Any]:
    b = "sglang"
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--model-path", "モデル", placeholder="Qwen/Qwen2.5-7B-Instruct またはローカルパス"),
        F("--tokenizer-path", "トークナイザーパス (任意)"),
        F("--served-model-name", "提供モデル名 (任意)"),
        F("--chat-template", "チャットテンプレート (任意)"),
        F("--context-length", "最大コンテキスト長", placeholder="空=モデル設定に従う"),
        F("--json-model-override-args", "config.json オーバーライド (JSON)", placeholder='{"max_position_embeddings": 65536}'),
        F("--dtype", "dtype"),
        F("--kv-cache-dtype", "KVキャッシュ量子化"),
        F("--quantization", "量子化"),
        F("--load-format", "ウェイト読み込み形式"),
        F("--download-dir", "ダウンロード先ディレクトリ (任意)"),
        F("--revision", "リビジョン/ブランチ (任意)"),
        F("--trust-remote-code", "trust-remote-code"),
        F("--tp-size", "Tensor 並列数 (TP)", section="parallel"),
        F("--pp-size", "Pipeline 並列数 (PP)", section="parallel", placeholder="1"),
        F("--dp-size", "Data 並列数 (DP)", section="parallel", placeholder="1"),
        F("--ep-size", "Expert 並列数 (EP)", section="parallel", placeholder="1"),
        F("--enable-dp-attention", "DP attention", section="parallel"),
        F("--nnodes", "ノード数", section="parallel", placeholder="1"),
        F("--node-rank", "このノードの rank", section="parallel", placeholder="0"),
        F("--dist-init-addr", "分散初期化先 (host:port)", section="parallel", placeholder="マルチnode時のみ"),
        F("--mem-fraction-static", "静的メモリ比率", section="sched", ftype="float", placeholder="空=自動"),
        F("--max-running-requests", "最大実行中リクエスト", section="sched", placeholder="自動"),
        F("--max-total-tokens", "KV総トークン数", section="sched", placeholder="自動"),
        F("--chunked-prefill-size", "chunked prefillサイズ", section="sched", placeholder="自動"),
        F("--max-prefill-tokens", "最大prefillトークン", section="sched"),
        F("--schedule-policy", "スケジューリング方針", section="sched"),
        F("--page-size", "ページサイズ", section="sched", placeholder="自動"),
        F("--disable-overlap-schedule", "overlapスケジューリング無効", section="sched"),
        F("--enable-mixed-chunk", "mixed chunk", section="sched"),
        F("--watchdog-timeout", "ウォッチドッグ秒", section="sched", placeholder="300"),
        F("--disable-radix-cache", "Radixキャッシュ無効", section="cache"),
        F("--radix-eviction-policy", "Radix追出方針", section="cache"),
        F("--enable-hierarchical-cache", "階層キャッシュ (HiCache)", section="cache"),
        F("--hicache-ratio", "HiCacheホスト比率", section="cache", ftype="float", placeholder="2.0"),
        F("--attention-backend", "Attentionバックエンド", section="exec"),
        F("--sampling-backend", "Samplingバックエンド", section="exec"),
        F("--grammar-backend", "Grammarバックエンド", section="exec"),
        F("--fp8-gemm-runner-backend", "FP8 GEMM バックエンド", section="exec"),
        F("--disable-cuda-graph", "CUDA graph 無効", section="exec"),
        F("--enable-torch-compile", "torch.compile", section="exec"),
        F("--cuda-graph-max-bs-decode", "CUDA graph 最大bs (decode)", section="exec", placeholder="自動"),
        F("--cpu-offload-gb", "CPUオフロード (GB)", section="exec", placeholder="0"),
        F("--base-gpu-id", "開始GPU ID", section="exec"),
        F("--gpu-id-step", "GPU IDステップ", section="exec"),
        F("--random-seed", "乱数シード", section="exec", placeholder="空=ランダム"),
        F("--host", "ホスト", section="server", default="0.0.0.0"),
        F("--port", "ポート", section="server"),
        F("--api-key", "API キー", section="server", placeholder="設定すると Bearer 認証"),
        F("--admin-api-key", "管理者 API キー (任意)", section="server"),
        F("--tokenizer-worker-num", "トークナイザー worker 数", section="server"),
        F("--detokenizer-worker-num", "デトークナイザー worker 数", section="server", placeholder="1"),
        F("--skip-server-warmup", "ウォームアップスキップ", section="server"),
        F("--fastapi-root-path", "ルートパス (リバースプロキシ用)", section="server"),
        F("--tool-call-parser", "ツール呼び出しパーサー", section="tools"),
        F("--reasoning-parser", "思考 (reasoning) パーサー", section="tools"),
        F("--log-level", "ログレベル", section="logs"),
        F("--log-requests", "リクエスト内容をログ", section="logs"),
        F("--log-requests-level", "リクエストログ詳細度", section="logs", placeholder="0-3"),
        F("--decode-log-interval", "decodeログ間隔", section="logs"),
        F("--enable-metrics", "Prometheus /metrics", section="logs"),
        F("--enable-cache-report", "キャッシュレポート", section="logs"),
    ]
    return _backend_meta(b, fields)


def build_llamacpp() -> dict[str, Any]:
    b = "llamacpp"
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--model", "GGUFモデル", placeholder="~/models/xxx-Q4_K_M.gguf"),
        F("--alias", "提供モデル名 (任意)"),
        F("--hf-repo", "HuggingFaceリポジトリ", placeholder="例: ggml-org/models", help="HFから自動ダウンロードする場合のみ"),
        F("--hf-file", "HFファイル", placeholder="例: llama-2-7b.Q4_K_M.gguf"),
        F("--hf-token", "HFトークン (Private用)", placeholder="hf_..."),
        F("--chat-template", "チャットテンプレート (任意)"),
        F("--jinja", "Jinjaテンプレートエンジン"),
        F("--reasoning", "reasoning出力"),
        F("--lora", "LoRAアダプタ (任意)", placeholder=".gguf LoRAパス"),
        F("--mmproj", "画像プロジェクター (mmproj GGUF)", placeholder="例: ~/models/mmproj-BF16.gguf",
          help="画像入力に使うマルチモーダル用プロジェクター。llama.cpp はローカル GGUF の隣を自動探索しないため、"
               "画像を使うなら必ず指定する (--hf-repo からのダウンロード時は自動で取られる)"),
        # common/arg.cpp に実在する multi-GPU ノブ (正表の型が弱い項目はここで明示)
        F("--device", "使用デバイス", section="parallel", ftype="str", placeholder="例: CUDA0,CUDA1 (空=自動)"),
        F("--split-mode", "GPU分割モード", section="parallel", ftype="select",
          choices=["none", "layer", "row", "tensor"],
          help="none=1枚 / layer=層分割 (既定) / row=行分割 / tensor=テンソル分割 (実験的)"),
        F("--tensor-split", "GPU別オフロード比率", section="parallel", placeholder="例: 3,1"),
        F("--main-gpu", "メインGPU (INDEX)", section="parallel", ftype="int"),
        F("--ctx-size", "コンテキスト長", section="sched", help="0=モデルの学習長"),
        F("--n-gpu-layers", "GPUに載せる層数 (ngl)", section="sched", placeholder="-1=全て / 0=CPU"),
        F("--batch-size", "バッチサイズ (b)", section="sched"),
        F("--ubatch-size", "マイクロバッチ (ub)", section="sched"),
        F("--parallel", "並列スロット数 (np)", section="sched"),
        F("--threads", "スレッド数 (t)", section="sched", placeholder="0=自動"),
        F("--flash-attn", "Flash Attention (fa)", section="sched"),
        F("--load-mode", "モデルロード方法", section="sched", help="mmap+mlock = RAM常駐 (mlock 相当)"),
        F("--cache-type-k", "KVキャッシュ型 (K)", section="cache", help="q8_0 等でVRAM削減"),
        F("--cache-type-v", "KVキャッシュ型 (V)", section="cache"),
        F("--defrag-thold", "KV defrag閾値", section="cache", ftype="float", placeholder="有効時 0.1 程度"),
        F("--spec-type", "投機デコード方式", section="exec"),
        F("--host", "ホスト", section="server", default="0.0.0.0"),
        F("--port", "ポート", section="server"),
        F("--api-key", "API キー", section="server", placeholder="設定すると Bearer 認証"),
        F("--no-webui", "WebUI を無効化", section="server"),
        F("--webui-path", "WebUI静的ファイル先 (任意)", section="server"),
        F("--metrics", "/metrics (Prometheus)", section="server"),
        F("--slots", "/slots API (KV状態)", section="server"),
        F("--no-cont-batching", "継続バッチング無効", section="server"),
        F("--embedding", "埋め込みモード (embedding API)", section="server"),
        F("--timeout-keep-alive", "keep-alive秒", section="server"),
        F("--warmup", "起動時ウォームアップ", section="server"),
        F("--temp", "temperature", section="sampling"),
        F("--top-k", "top-k", section="sampling"),
        F("--top-p", "top-p", section="sampling"),
        F("--min-p", "min-p", section="sampling"),
        F("--repeat-penalty", "反復ペナルティ", section="sampling"),
        F("--presence-penalty", "presence ペナルティ", section="sampling"),
        F("--frequency-penalty", "frequency ペナルティ", section="sampling"),
        F("--seed", "乱数シード", section="sampling", placeholder="-1=ランダム"),
    ]
    return _backend_meta(b, fields)


def build_freetoken(bid: str = "freetoken") -> dict[str, Any]:
    b = bid
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--model-path", "モデル", placeholder="deepseek-ai/DeepSeek-V4 など"),
        F("--served-model-name", "提供モデル名 (任意)"),
        F("--model-source", "モデル取得元"),
        F("--dtype", "dtype"),
        F("--max-seq-len-override", "最大コンテキスト長上書き", placeholder="空=モデル設定"),
        F("--max-output-tokens", "最大出力トークン", default="32768",
          placeholder="空=エンジン既定", help="max_tokens 省略時の1応答の生成上限。コード生成向け既定 32K"),
        F("--sampling-defaults", "サンプリング既定"),
        F("--tp-size", "Tensor 並列数 (TP)", section="parallel"),
        F("--gpu", "GPUデバイス指定", section="parallel", placeholder="0 または 0,1 (空=自動)"),
        F("--cuda-graph-max-bs", "CUDA graph 最大bs", section="parallel", placeholder="自動"),
        F("--num-tokenizer", "トークナイザー数", section="parallel", placeholder="自動"),
        F("--disable-pynccl", "PyNCCL 無効", section="parallel"),
        F("--dummy-weight", "ダミーウェイト (動作確認用)", section="parallel"),
        F("--max-running-requests", "最大実行中リクエスト", section="sched", placeholder="自動"),
        F("--memory-ratio", "メモリ使用率", section="sched", ftype="float"),
        F("--max-prefill-length", "最大prefill/extendトークン", section="sched", placeholder="自動",
          help="--max-extend-length でも指定可"),
        F("--page-size", "KVページサイズ", section="sched"),
        F("--num-pages", "KVページ数", section="sched", placeholder="自動"),
        F("--num-tokens", "KVトークン数指定", section="sched", placeholder="自動"),
        F("--kv-reserve-tokens", "KV予約トークン", section="sched", help="--moe-cache-auto 時のKV下限"),
        F("--cache-type", "KVキャッシュ型", section="sched",
          help="radix=プレフィックス再利用 (既定) / naive=再利用なし (純正 opt-out)。ハイブリッド GDN "
               "家系 (Qwen3.8-Flash-Next / Qwen4-35B-A3B) で古い GDN 状態を復元して 1 トークン EOS の"
               "空応答になる事故 (2026-12-12) は fork 側のガードが cold 再計算で救済する "
               "(scheduler._readmit_cold_on_bad_restore)。手動で naive にすれば再利用自体を無効化できる"),
        F("--moe-strategy", "MoE戦略", section="cache",
          help="エキスパートの配置: offload=RAMにピン留めし頻用分をVRAMキャッシュ / fused=全量VRAM常駐 / "
               "auto=エンジンがGPUで判定 (離散GPU→offload、統合メモリGB10→fused)。cpu/hybrid も選択可"),
        F("--expert-load", "エキスパート読込", section="cache"),
        F("--quant-backend", "量子化バックエンド", section="cache", help="moe.nvfp4=... 形式も可"),
        F("--ple-backend", "PLE配置" if bid == "freetoken-fork" else "PLEオフロード", section="cache",
          help="PLE n-gramテーブルの配置 (Qwen3.8-Flash-Next系・約48GiB): disk=必要時にチェックポイントから読む (既定) / "
               "pinned=ピン留めホストRAM / gpu=VRAM常駐" if bid == "freetoken-fork" else
               "PLE n-gramテーブルの配置: disk=必要時にチェックポイントから読む (既定) / pinned=ピン留めホストRAM"),
        F("--nvfp4-backend", "NVFP4バックエンド", section="cache"),
        F("--moe-cache-size", "MoEキャッシュサイズ", section="cache", placeholder="0=自動", help="--moe-cache-rate / --moe-cache-auto と排他"),
        F("--moe-cache-rate", "MoEキャッシュ比率", section="cache", ftype="float", placeholder="例 0.5", help="--moe-cache-size と排他"),
        F("--moe-cache-auto", "MoEキャッシュ自動", section="cache", help="サイズ系の他2項目と排他"),
        F("--moe-cache-policy", "MoEキャッシュ方針", section="cache"),
        F("--moe-cpu-threads", "MoE CPUスレッド数", section="cache", placeholder="0=自動"),
        F("--moe-cpu-layers", "CPU実行MoE層 (任意)", section="cache", placeholder="例: 0,1,2"),
        F("--moe-hybrid-max-fetch", "hybrid最大fetch", section="cache", placeholder="-1=無制限"),
        F("--disable-moe-prefill-overlap", "prefill overlap無効", section="cache"),
        F("--moe-prefill-hit-d2d", "prefillヒットD2D", section="cache"),
        F("--enable-special-token-ckpt", "special token checkpoint", section="cache"),
        F("--attention-backend", "Attentionバックエンド", section="exec"),
        F("--host", "ホスト", section="server", default="0.0.0.0"),
        F("--port", "ポート", section="server"),
        F("--cors-origins", "CORS許可origin", section="server", placeholder="カンマ区切り", default="",
          help="既定は FreeToken クライアント用 origin。Web から叩く場合は * 等を追加"),
        F("--enable-cache-report", "キャッシュレポート", section="server"),
        F("--shell-mode", "シェルモード (対話)", section="server", help="Webサーバーではなく対話シェルで起動する"),
        F("--tool-call-parser", "ツール呼び出しパーサー", section="tools"),
        F("--reasoning-parser", "思考 (reasoning) パーサー", section="tools"),
        F("--decode-log-interval", "decodeログ間隔", section="logs"),
    ]
    if bid == "freetoken-fork":
        # fork ソース (suzuri/develop) の server/args.py に実在する fork 独自の追加項目。
        # 型・choices・既定値は fields/freetoken-fork.json 正表 (gen_fields 生成) から解決される。
        fields += [
            F("--mmproj", "画像プロジェクター (mmproj GGUF)", placeholder="例: ~/.local/share/Freetoken-data/models/…/mmproj-BF16.gguf",
              help="GGUF モデルのマルチモーダル用プロジェクター。省略時はモデルファイルと同じフォルダの *mmproj*.gguf を"
                   "自動探索 (BF16 > F32 > F16)。量子化がサブフォルダ・mmproj がルートの repo"
                   " (Qwen4-35B-A3B 等) では自動探索されないため、Wizard は DL 時に --mmproj を自動設定する"),
            F("--image-max-tokens", "画像最大トークン", placeholder="自動"),
            F("--image-min-tokens", "画像最小トークン", placeholder="自動"),
            F("--kv-cache-dtype", "KVキャッシュ量子化", section="cache",
              help="fp8 (静的スケール) は TP でも KV メモリ半減。per_token_head 系は TP1 + bf16 必須"),
            F("--kv-cache-quant-scale", "KV量子化スケール", section="cache", ftype="float", placeholder="1.0"),
            F("--mm-embed-cache-device", "画像埋め込みキャッシュDEV", section="cache"),
            F("--mm-encoder-weights", "エンコーダ重み配置", section="cache"),
            F("--allowed-local-media-path", "ローカルメディア許可ディレクトリ", section="server",
              help="file:// 画像参照の読み込み許可ディレクトリ"),
            F("--allowed-media-domains", "メディアURL許可domain", section="server",
              placeholder="カンマ区切り", help="クライアント指定の画像URLのホスト許可リスト"),
            F("--prefill-decode-interval", "prefill/decode交互間隔", section="sched", placeholder="0=無効",
              help="連続prefill N回で1ステップ稼働中decodeに譲る。0=従来動作 (サーバー既定値は4)"),
            F("--mamba-host-cache-mb", "GDNスナップショットhost退避MiB", section="cache",
              placeholder="0=無効",
              help="退避対象のGDNスナップショットをピン留めホストRAMに待避する予算(MiB)。"
                   "マルチターン再開時にH2D復元で再prefillを回避 (実測 -85% turn2 TTFT、既定2048)"),
            F("--no-embed-fp8", "埋め込みfp8無効", section="exec", ftype="bool",
              help="入力埋め込みテーブルをbf16のまま保持 (既定はfp8-e4m3化してVRAMをMoEスロットへ回す)"),
            F("--no-decode-fetch-overlap", "デコードfetch overlap無効", section="exec", ftype="bool",
              help="MoEデコードのhit/missフェッチオーバーラップを無効化 (既定ON、無効化で直列化し低速)"),
            F("--speculative-algorithm", "投機デコード", section="exec",
              choices=["mtp", "dflash", "dspark"],
              help="mtp = チェックポイントの MTP ヘッドで先読みしデコードを高速化 (Qwen3.5 / 3.6 / 3.8 系)。"
                   "dflash は別途ドラフト checkpoint (--speculative-draft-model-path) が必要。"
                   "dspark = Inkling-2-Mini 公式の DSpark drafter (checkpoint 同梱の mtp.safetensors、TP1 専用)。空=無効"),
            F("--speculative-draft-model-path", "ドラフトモデルパス", section="exec",
              placeholder="空=チェックポイント同梱",
              help="ドラフト重みの置き場。dflash は必須。mtp / dspark は同梱 drafter の代わりに外部指定も可"),
            # カーネル最適化選択 (fork独自)
            {"key": "kernel_optimization", "flag": "", "type": "select",
             "label": "カーネル最適化", "section": "exec",
             "placeholder": "", "default": "",
             "help": "デコード時のカーネル最適化を選択。fp8_decode_linear: 大きな線形射影をfp8 GEMMで高速化 (+17% TPS)",
             "required": False, "default_on": True,
             "options": ["", "none", "fp8_decode_linear"]},
        ]
        DEFAULT_OFF_KEYS[bid] |= {"image_max_tokens", "image_min_tokens", "kv_cache_dtype",
                                  "kv_cache_quant_scale", "mm_embed_cache_device", "mm_encoder_weights",
                                  "prefill_decode_interval", "speculative_algorithm",
                                  "speculative_draft_model_path"}
    return _backend_meta(b, fields)


def build_strata(bid: str = "strata") -> dict[str, Any]:
    """Strata (https://github.com/Niko1221/Strata) — MoE エキスパートを RAM/SSD に階層化して
    consumer GPU で大型モデルを動かすエンジン + OpenAI/Anthropic 互換サーバー。

    0.2.19+ は Qwen3.8-Flash-Next 系に加えて Hy4-Flash (strata-hy4) /
    Inkling-2-Mini (strata-inkling) の独自エンジン家系をセットアップが提供する
    (.strata ネイティブ重み。起動は同じ serve/server.py が config の arch で振り分け)。

    起動するのはリポジトリ直下の serve/server.py (Python) で、モデル本体の設定
    (GGUF・コンテキスト長・MTP など) は serve 層の CLI ではなく setup.py が生成する
    strata-<model>.json の "args" 配列に入る。よって GUI から出すのはサーバープロセスの
    起動フラグ (--config / --host / --port と並列チューニング系) だけ。

    bid="strata-fork": フォーク (module/fork/strata worktree) 用。並列チューニングのうち
    --batch-mtp / --adapt-async / --adapt-every / --piped-concurrent / --yield-chunks は
    フォークの serve/server.py だけが持つ CLI なので、その 5 つはフォークの表にある時だけ出す
    (本家 main の server.py には無い。config の args/env には本家でも一部がある)。
    """
    b = bid
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--config", "モデル設定 JSON (strata-<model>.json)",
          placeholder="module/strata/strata-qwen3.8-flash-next-q2_0.json",
          help="setup.sh / setup.py が生成する実行設定。モデル・コンテキスト長・MTP などはこの args に入る"),
        F("--engine", "エンジン", default="strata",
          help="strata = 実エンジン / mock = モデル不要の偽エンジン (API 疎通確認用)"),
        F("--tokenizer", "トークナイザーディレクトリ",
          help="空 = config の tokenizer (setup が設定済み。通常は触らない)"),
        F("--gpu", "GPU 指定", section="parallel", placeholder="0 / 0,2 (層分割)",
          help="nvidia-smi の番号。空 = config の gpu"),
        F("--replicas", "データ並列レプリカ数", section="parallel", placeholder="空=1",
          help="gpu リストを N 群に分割し、群ごとにエンジンを起動してリクエストを分散"),
        F("--parallel", "並列バッチスロット数", section="parallel", placeholder="空=config (既定は1リクエストずつ)",
          help="エンジン内のバッチスロットで最大 N リクエストを同時処理 (超過はキュー待ち)。"
               "config の \"parallel\" と同等で、指定時はそれが優先"),
        F("--batch-groups", "バッチグループ数 (直列/パイプライン)", section="parallel",
          placeholder="空=エンジン既定 (layer split ではパイプライン)",
          help="1 = 全スロットを 1 ウィンドウで直列デコード (適応エキスパート tier と Batch MTP が有効)。"
               "auto/N = layer split のステージ毎 N 群でパイプライン (4+ 並列の総スループットは最速だが MTP/tier 無し)。"
               "config の \"batch_groups\" と同等"),
        F("--lazy", "遅延ロード (初回リクエストで起動)", section="sched",
          help="API は未ロードで待ち受け、最初のリクエストでエンジンとビジョンエンコーダを起動"),
        F("--idle-unload", "アイドル自動アンロード秒", section="sched", ftype="float",
          placeholder="空=常駐", help="指定秒リクエストが無いとモデルを降ろして VRAM を空ける"),
        F("--min-free-vram-mib", "ロードに必要な空き VRAM (MiB)", section="sched",
          placeholder="空=常にロード", help="未ロード時にこれ未満なら 503 を返す"),
        F("--host", "ホスト", section="server", default="0.0.0.0",
          help="0.0.0.0 で LAN 公開 (その場合は APIキーを推奨)。127.0.0.1 = この PC のみ"),
        F("--port", "ポート", section="server", default="8080"),
        F("--api-key", "API キー", section="server", placeholder="key1,key2",
          help="/v1/* で Bearer / x-api-key を必須 (--host 0.0.0.0 と併用)。カンマ区切りで複数"),
        F("--open", "起動時にブラウザを開く", section="server"),
        F("--api-monitor", "/api-monitor 有効", section="server",
          help="直近 100 リクエストのプロンプト/回答をメモリ保持"),
        F("--fit-max-tokens", "max_tokens を残り長さに clamp", section="server",
          help="OFF はコンテキスト超過を 400 で拒否 (llama.cpp と同じ既定)"),
        F("--slot-save-path", "スロット保存先ディレクトリ", section="server",
          help="POST /slots/0?action=save|restore (llama-server 互換 API) を有効化"),
        F("--before-load", "再ロード前に実行するコマンド", section="server",
          placeholder="例: 他サーバーのモデルを降ろすスクリプト"),
        F("--mcp-config", "MCP サーバー設定 JSON", section="server",
          help='Claude Desktop 形式 {"mcpServers": {...}}。Web UI のチャットでのみ利用可'),
        F("--script", "mock エンジンの回答", section="server",
          help="--engine mock のときだけ有効。複数回指定可 (GUI は 1 つまで)"),
    ]
    # Fork-only server flags (suzuri/parallel-perf's serve/server.py).  The main Strata server has
    # no such CLI: showing them there sent an unknown option.  The fork's table (generated from its
    # serve/server.py) decides whether they exist, so a fork clone left on main hides them too.
    fork_only = [
        ("--batch-mtp", "Batch MTP ドラフト", dict(section="parallel", default_on=False,
          help="各バッチスロットでも MTP 提案を検証 (config の --mtp と直列ウィンドウが必要)。"
               "1-2 並列主体で有効、CPU エキスパート負荷が高い機種では不利。\"batch_mtp\": true と同等")),
        ("--adapt-async", "適応エキスパート tier の非ブロック化", dict(section="parallel", default_on=False,
          help="適応 VRAM tier のラウンドでウィンドウを止めない (resident RAM / expert arena 構成向け)。"
               "実測: ソロ +5-10%、直列 4 並列 89.3→95.9 tok/s。\"adapt_async\": true と同等")),
        ("--adapt-every", "適応 tier ラウンド間隔 (ウィンドウ数)", dict(section="parallel", default_on=False, placeholder="空=4")),
        ("--piped-concurrent", "プロンプト読み込み中もデコード継続", dict(section="parallel", default_on=False,
          help="パイプライン群で長いプロンプトを別スレッド読み込みし、スロットはデコード継続 "
               "(実測: 読み込み中のストリーム最大停止 39.5s→1.4s、joiner の TTFT は +24% 程度の代償)。"
               "エンジン env STRATA_PIPED_CONCURRENT=1")),
        ("--yield-chunks", "長い読みの譲り合い単位 (チャンク数)", dict(section="parallel", default_on=False, placeholder="空=8",
          help="デコード無しのプロンプト読み込みを N チャンク単位で区切り、短いリクエストの割り込みを許可 "
               "(1 = 毎チャンク: 実測 割り込み TTFT 30s→6.5s、長い読みは +33%)。"
               "エンジン env STRATA_BATCH_YIELD_CHUNKS")),
    ]
    table = load_table(bid)
    if all(flag in table for flag, _label, _kw in fork_only):
        at = next((i for i, f in enumerate(fields) if f["key"] == "lazy"), len(fields))
        fields[at:at] = [F(flag, label, **kw) for flag, label, kw in fork_only]
    return _backend_meta(b, fields)


def build_maya() -> dict[str, Any]:
    """Project Maya (https://github.com/mw00/project-maya) — GLM-5.3-Flash (321B MoE) /
    GLM-5.3 (744B) / DeepSeek-V4.1-Flash / MiniMax-M3.1-Flash / Qwen3.8-Flash-Next /
    Hy4-Flash (Tencent 220B, v1.1.68+) / Inkling-2-Mini (thinkingmachines 26B,
    v1.1.72+・実験的プレビュー) を VRAM/RAM/SSD の階層キャッシュでローカル実行する
    エンジン + OpenAI/Anthropic 互換サーバー + ダッシュボード (Strata 系)。

    起動の入口はリポジトリ直下の maya.py (セットアップ+起動ラッパ)。既定コマンドは
    maya.sh 経由で、module/maya/.venv が無ければ自作し、あればそれを使って起動する。
    セットアップ済みなら対話なしで最新 (または --config で選んだ) maya-<model>.json を起動し、
    サーバー本体は serve/server.py --engine strata --config maya-<model>.json が立つ。
    モデル・コンテキスト長などの本体設定は setup が書く maya-<model>.json の args/env 側に入る
    ため、GUI からは maya.py の起動フラグ (config 選択 / GPU / サーバー) だけを出す。
    """
    b = "maya"
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--config", "モデル設定 JSON (maya-<model>.json)",
          placeholder="空 = 最近使った設定を自動選択",
          help="setup.sh / maya.sh が生成する実行設定。モデル・コンテキスト長などはこの args に入る"),
        F("--gpu", "GPU 指定 (単一カード)", section="parallel", placeholder="0",
          help="nvidia-smi の番号。空 = config の gpu"),
        F("--gpus", "GPU 分割 (層分散 / tensor parallel)", section="parallel", placeholder="0,1 / 0,1,2,3",
          help="この起動だけ対象のカードを変える。空 = config の gpu。GLM / Qwen / MiniMax GGUF は層分散、"
               "DeepSeek / MiniMax EXL3 は --tp、Hy4-Flash は --tp auto (最大の同一 GPU グループで tensor parallel)。"
               "Inkling 2 Mini は最大 2 枚 (Linux。エキスパート分割)",
        ),
        F("--parallel", "同時リクエスト数 (1-8)", section="parallel", placeholder="1",
          help="指定すると config に保存される。1 枚で複数リクエストをまとめてデコードし総スループット向上。"
               "1 リクエスト増えるごとに VRAM のコンテキスト分だけ expert キャッシュが減る。"
               "Qwen / Hy4-Flash は非対応 (1 リクエストずつ回答)。Inkling 2 Mini は CLI 非対応 — "
               "ダッシュボードの Models ページ (Answers at once) で設定します"),
        F("--vram-reserve-mib", "GPU ごとの空き VRAM 確保 (MiB)", section="sched", placeholder="700",
          help="ドライバ・デスクトップ等向けの余白。指定すると config に保存される"),
        F("--calibrate", "起動前にこの PC 向け調整 (~10-15分)", section="sched",
          help="PCIe 共有率と CPU スレッドを実測調整してから起動する (毎回やる必要はない)"),
        F("--backend", "GPU バックエンド", section="exec", choices=["cuda", "hip"],
          help="cuda = NVIDIA / hip = AMD (実験的)。空 = config から自動判定"),
        F("--env", "エンジン設定 KEY=VALUE", section="exec",
          placeholder="STRATA_GLM_RAM_HEADROOM_GB=4",
          help="エンジンへ渡す設定を 1 つ (docs/SETTINGS.md 参照。複数ある場合は追加引数へ)"),
        F("--host", "ホスト", section="server", default="0.0.0.0",
          help="0.0.0.0 で LAN 公開 (その場合は APIキーを推奨)。127.0.0.1 = この PC のみ"),
        F("--port", "ポート", section="server", default="8080"),
        F("--api-key", "API キー", section="server", placeholder="LAN 公開時は必須",
          help="API クライアントとダッシュボードにキーを必須化する"),
    ]
    return _backend_meta(b, fields)


def build_basalt() -> dict[str, Any]:
    """Basalt (https://github.com/jesdga95/basalt) — Strata 系フォークの、NVIDIA Blackwell
    (sm_120) 向けの MoE ローカル推論エンジン (OpenAI/Anthropic 互換 + Web UI)。

    起動の入口は cmake でビルドする bin/basalt の serve サブコマンド。ラッパが
    「リポジトリ直下の .venv があればそれ、無ければ python3」で serve/server.py を
    --engine-bin 付きで起動するため、GUI からは {llama_server} (= バックエンド設定で
    上書き可能な bin/basalt の解決結果) + サーバー起動フラグだけを出す。
    モデル本体の設定 (pack・コンテキスト長・expert 階層) は basalt_config.json の
    "models" / "engine" 側に入るため、正表はサーバー CLI (0.8+ は data/flags.toml の [server] 節。
    serve/config.py build_parser はこの表を読むだけ)。
    """
    b = "basalt"
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--model", "モデルファイル (.basalt)",
          placeholder="module/basalt/models/Qwen3.8-FN-NVFP4-DQ6_K.basalt",
          help="エンジン・トークナイザ・サンプリング・ビジョンはモデルファイルから来る。"
               "pack は huggingface.co/jesdga/Qwen3.8-Flash-Next-Basalt 等から DL"),
        F("--config", "実行設定 JSON (basalt_config.json)",
          placeholder="module/basalt/basalt_config.json",
          help='{"server": {...}, "engine": {...}, "models": [{"model": FILE}]} 形式。'
               "コンテキスト長・expert 階層など本体設定はこの args 側 (コマンドラインが優先)"),
        F("--alias", "API のモデル名 (alias)", help="空 = モデルファイルに保存された名前"),
        F("--vision", "ビジョンエンコーダ (画像入力)", default="dynamic",
          placeholder="dynamic / off / cpu / GPU番号",
          help="dynamic = エンジン内実行 (expert-cache 枠を間借り、常駐 VRAM なし・既定) / off = 画像拒否 / "
               "cpu = 低速だが VRAM 不使用 / GPU番号 = サイドカーをそのカードに常駐。未設定のまま保存すると画像は使えない"),
        F("--tokenizer", "トークナイザーディレクトリ",
          help="空 = リポジトリの pack/full/tokenizer (mock エンジン用。通常は触らない)"),
        F("--media-cache", "画像埋め込みの再利用 (vision dynamic)", default_on=False,
          help="--vision dynamic のとき、エンジンが対応していればメモリ上の画像埋め込みを再利用する"),
        F("--vision-cache-mib", "画像/動画エンコードキャッシュ (MiB)", section="model", default_on=False,
          ftype="int", placeholder="空=1024 (0=無効)",
          help="エンコード済み画像・動画のサーバー側キャッシュ上限 (MiB、v0.11+)。0 で保持無効。設定 JSON の models にはいる"),
        # コンテキスト長 / KV 形式はモデル項目 (basalt_config.json の models[] に入る)。
        # section 省略だと既定の model に暗黙で入るため明示する
        F("--max-context", "コンテキスト長 (トークン)", section="model", placeholder="空=モデル既定 (8192)",
          ftype="int",
          help="プロンプト+生成で 1 スロットが使う長さ。並列 (max-running) はこの長さを分割しない — "
               "KV はプールから各スロットへ必要量だけ配られる。設定 JSON の models に書かれる"),
        F("--kv", "KV キャッシュ形式", section="model", placeholder="空=モデル既定 (fp16)",
          choices=["fp16", "int8", "fp8", "nvfp4", "k8v5", "k8v4"],
          help="系統で受け入れ値が違う (設定 JSON の models に書かれ、不正値は起動を拒否される): "
               "Qwen3.8-Flash-Next / Qwen4-35B = fp16,int8,nvfp4,k8v4,k8v5 / "
               "Qwen3.8-27B・Qwen3.6-35B = fp16,int8,nvfp4,k8v5 / Hy4-flash・Gemma 4 = fp16,fp8 / "
               "DeepSeek-V4.1・ERNIE 5.5 = fp8,fp16 / Inkling-2-Mini・Muse Glimmer 1.5 = fp16,int8,fp8,nvfp4 / "
               "Mistral 5 Nano = fp8,int8 / GLM-5.3-Flash = fp16"),
        F("--temperature", "既定 temperature (サンプリング)", section="model", ftype="float",
          placeholder="空=モデルファイルの既定",
          help="リクエストが temperature を書かないときの既定値 — モデルファイルの metadata より "
               "この値が優先される (serve/config.py の sampling ループ)。0 = greedy。日本語生成で "
               "中国語・韓国語・アラビア文字の混入や JSON パースミスが軽減する (2026-12-08 A/B 実測: "
               "混入率 30%→11%)。設定 JSON の models にはいる"),
        F("--thinking-temperature", "思考時 temperature (thinking)", section="model", ftype="float",
          placeholder="空=temperature と同じ",
          help="思考 (thinking) 中にだけ使う temperature — 最初の回答トークンでパスが切り替わり、"
               "回答は temperature を使う (basalt の thinking_temperature)。高温で思考のループを避け、"
               "回答は低温で言語混入を防ぐ。未設定 / temperature と同値 / thinking オフでは無効。"
               "serve 0.7.1 ではサーバー共有の既定なので設定 JSON の server にはいる"),
        F("--ple-io", "PLE テーブル読み出し (n-gram / Engram)", section="model", default_on=False,
          choices=["ram"],
          help="ram=起動時に表ごと RAM へ取り込み、行取得を RAM 読み速さにする (Hy4-flash は約59GiB 必要)。"
               "direct (エンジン既定) は pack を 4 KiB ランダム読みで行単位に読み、DirectFile の 256 スレッドで"
               "発行するため、256K 級の長プロンプトでは --stall-seconds 既定60秒の stall 停止を招く "
               "(2026-12-12 Qwen4-35B-A3B 実測) — このランチャーは PLE 表を持つ系統では RAM に収まるマシンで ram を"
               "強制し direct を選ばせない。PLE 非搭載の系統はエンジンが起動を拒否する "
               "(Inkling-2-Mini / Gemma 4 / ERNIE 5.5 / Qwen3.8-27B / Qwen3.6 / GLM / Mistral 5 Nano / "
               "Muse Glimmer 1.5)。設定 JSON の engine にはいる"),
        F("--stall-seconds", "無進捗でエンジンを停止する秒", section="sched", default_on=False,
          ftype="int", placeholder="空=既定 (60。0=停止しない)",
          help="1 リクエストの heartbeat (トークン / プロンプトチャンク / verify ウィンドウ) がこの秒止まると"
               "エンジンを止めてサーバーが起動し直す。SSD からエキスパート / PLE 表を読む pack は 1 層が既定の"
               " 60 秒を超えて読めるため、長いプロンプトで止まるなら上げる (上流 docs/configuration の "
               "stall-seconds)。設定 JSON の engine にはいる"),
        F("--gpu", "GPU 指定", section="parallel", placeholder="0 / 0,1 / all",
          help="nvidia-smi の番号。先頭がメイン。all = 全 Blackwell カード。"
               "2 枚以上を指すときは gpu-mode が必須 (auto は v0.7.0 で拒否される)"),
        F("--gpu-mode", "複数 GPU の共有方式", section="parallel", ftype="select",
          choices=["peer", "split", "tensor", "pool"],
          help="2 枚以上を gpu で指すとき必須: peer=メインが全層を実行+他カードが補助 / split=層を分割 / "
               "tensor=全層を 2 枚で並列分割 (Qwen4-35B-A3B / Mistral 5 Nano・v0.11+) / pool=サーバーが GPU ごとに 1 レプリカを起動して"
               "リクエストを振り分ける (v0.10+)。家系ごとの受け入れは docs/models/index.md。1 枚のときは書けない"),
        F("--max-running", "並列スロット数 (1-64)", section="parallel", ftype="int", placeholder="空=1 (上流既定)",
          help="同時実行リクエスト数の上限 (1..64。超過は到着順に待機)。KV は全員で共有プールから配られる — "
               "増やしても総 KV は増えない。1 系列専用の家系 (GLM-5.3-Flash / Mistral 5 Nano) は"
               "エンジンが拒否するため設定 JSON に書かない"),
        # --kv-pool は v0.10 で on|full|N (トークン数) の値フラグになった (旧 on/off の off は廃止)。
        # 旧 off は Hy4-flash / DeepSeek-V4.1-Flash が起動時に拒否したため項目化していなかったが、
        # 現行の値はどれも「プールのまま床を確保する」意味なので全家系で安全。空 = on (上流既定)。
        F("--kv-pool", "KV プールの床 (on / full / N)", section="parallel", placeholder="空=on (伸縮)",
          help="on=会話に合わせて伸縮 (既定) / N (300000・300k・1M)=起動時に N トークン分を確保して床にする / "
               "full=max-running × max-context を起動時に全確保。床が載らないと起動は拒否され、載る最大 N が"
               "表示される。設定 JSON の models に書かれる"),
        F("--pool-spread", "pool モードで負荷優先の振り分け", section="parallel", default_on=False,
          help="gpu-mode pool のとき、セッション ID の無いリクエストを負荷優先 (空きがありプロンプト読み中でない"
               "レプリカ) → 共通プレフィックスの順で振り分ける (既定 OFF)。セッションの親和性は保たれる"),
        F("--lazy", "遅延ロード (初回リクエストで起動)", section="sched", default_on=False,
          help="API は未ロードで待ち受け、最初のリクエストでロード (sidecar ビジョンは降ろす)"),
        F("--idle-unload", "アイドル自動アンロード秒", section="sched", ftype="float",
          placeholder="空=常駐", help="指定秒リクエストが無いとモデルを降ろす。次のリクエストで再ロード"),
        F("--idle-sleep", "アイドル就寝秒 (VRAM 解放)", section="sched", ftype="float",
          placeholder="空=常駐", help="指定秒無リクエストでエンジンの VRAM を解放 (RAM 側は残る)。"
              "次リクエストで数秒で復帰 (Linux)。--idle-unload の代わりに使える"),
        F("--min-free-vram-mib", "ロードに必要な空き VRAM (MiB)", section="sched",
          placeholder="空=常にロード", help="未ロード時にこれ未満なら 503 を返す"),
        F("--host", "ホスト", section="server", default="0.0.0.0",
          help="0.0.0.0 で LAN 公開 (その場合は APIキーを推奨)。127.0.0.1 = この PC のみ"),
        F("--port", "ポート", section="server", default="8080"),
        F("--api-key", "API キー", section="server", placeholder="key (コマンドラインのみ)",
          help="/v1/* で Bearer / x-api-key を必須 (--host 0.0.0.0 と併用)。--config には書けない"),
        F("--open", "起動時にブラウザを開く", section="server", default_on=False,
          help="モデルが ready になった時点でローカルページ ( stats ページ) を開く"),
        F("--fit-max-tokens", "max_tokens を残り長さに clamp", section="server", default_on=False,
          help="OFF はコンテキスト超過を 400 で拒否 (llama.cpp / Strata と同じ既定)"),
        F("--max-payload-mib", "最大リクエストボディ (MiB)", section="server",
          placeholder="空=256", help="超過は 413"),
        F("--allowed-host", "応答する Host 名", section="server", placeholder="例: pc.local (* で検査オフ)",
          help="追記で複数可。空 = localhost 系のみ"),
        F("--cors-origin", "CORS 許可 ORIGIN", section="server", placeholder="例: https://example.com",
          help="この origin の Web ページに /v1/* を使わせる (追記で複数可)"),
        F("--image-url-host", "画像 URL 許可 HOST[:PORT]", section="server",
          placeholder="例: img.example.com", help="他マシンからのリクエストの http(s) 画像 URL をこの host に限定 (追記で複数可)"),
        F("--image-dir", "画像ファイル許可ディレクトリ", section="server",
          placeholder="例: module/basalt/models", help="他マシンからのリクエストにこの配下のファイルを名指しさせる (追記で複数可)"),
        F("--image-remote-only", "自マシンも remote 扱い", section="server", default_on=False,
          help="自マシンのリクエストにも data: URL と許可 host/dir のみ通す (プロキシ併用環境向け)"),
        F("--mock-engine", "mock エンジン (疎通確認)", section="server", default_on=False,
          help="モデル無しでスクリプトどおり回答する偽エンジン。API 疎通・UI 確認用 (--model 不要)"),
        F("--script", "mock エンジンの回答", section="server", placeholder="複数ある場合は追加引数へ",
          help="--mock-engine のときだけ有効。複数指定可 (GUI は 1 つまで)"),
        F("--debug", "リクエスト毎のデバッグログ", section="logs", default_on=False,
          help="1 リクエスト 1 行 + 回答後の生モデルテキストをログに出す"),
        F("--request-lines", "エンジン要求サマリを stdout へ", section="logs", default_on=False,
          help="[server] done 行を stdout に返す (supervisor が stdout だけ見る場合向け)"),
    ]
    return _backend_meta(b, fields)


def build_llm_server() -> dict[str, Any]:
    """llm-server (https://github.com/suzuri-lollipop/llm-server) — Rust Core + C/C++・CUDA・ASM Kernels の
    次世代 LLM 推論エンジン (OpenAI / Anthropic 互換 HTTP API + SSE)。

    GGUF v3 (単一・分割シャード、Dense / MoE / Qwen4) と Basalt `.basalt` v2 パック (Hy4-flash)
    の両方を直接ロードし、デコード優先 chunked prefill・Paged KV + Radix キャッシュ・
    CUDA エキスパートティア + NUMA CPU ティアで継続的バッチング実行する。
    """
    b = "llm-server"
    F = lambda flag, label, **kw: fld(b, flag, label, **kw)  # noqa: E731
    fields = [
        F("--model", "モデル (.gguf / .basalt)",
          placeholder="GGUF (分割は先頭シャード) または .basalt ファイル",
          help="GGUF v3 (Llama / Qwen2・3・4 / DeepSeek-V4.1 / Mistral / MoE 等) または Basalt .basalt v2/v3 パック (Hy4-flash / DeepSeek-V4.1-Flash)"),
        F("--tokenizer", "トークナイザーディレクトリ (任意)",
          placeholder="空 = モデル内蔵トークナイザー",
          help="HF トークナイザーディレクトリ (tokenizer.json)。省略時はモデル内蔵語彙を使用"),
        F("--mmproj", "外部 Vision プロジェクタ (.gguf・任意)",
          placeholder="空 = パック内蔵 vision/mmproj を自動読込",
          help="マルチモーダル画像入力用の外部 mmproj GGUF。省略時は .basalt 内蔵 vision/mmproj を自動使用"),
        F("--chat-template", "チャットテンプレート (Jinja・任意)",
          placeholder="空 = モデル既定"),
        F("--device", "CUDA デバイス番号", section="parallel", placeholder="0"),
        F("--context-len", "最大コンテキスト長", section="sched", placeholder="空 = モデル既定"),
        F("--max-seqs", "最大同時リクエスト数", section="sched", placeholder="空 = 既定 (32)"),
        F("--kv-blocks", "KV ブロック数", section="sched",
          placeholder="空 = 自動 (tokens = blocks × block-size)"),
        F("--block-size", "KV ブロックサイズ", section="sched", placeholder="空 = 既定 (16)"),
        F("--kv", "KV キャッシュ精度", section="cache",
          choices=["auto", "fp4", "fp8", "int8", "f16", "f32"], default="auto",
          help="CUDA: KV キャッシュ格納形式 (auto = DeepSeek41 は fp4・MLA は f16・標準は f32 / "
               "fp4 = DeepSeek-V4.1 ネイティブ MXFP8 窓 + NVFP4 圧縮 KV + MXFP4 インデクサ (920 B/tok, 1M 文脈 ≒ 0.92 GiB) / "
               "fp8 = ネイティブ FP8 E4M3 KV (Hy4/標準向け) / "
               "int8 = grouped-64 対称量子化 / f16 / f32)"),
        F("--max-batched-tokens", "1ステップ総トークン予算", section="sched", placeholder="空 = 既定 (4096)"),
        F("--max-prefill-tokens", "1ステップ prefill 予算", section="sched", placeholder="空 = 既定 (3072)"),
        F("--chunk-cap", "リクエスト単位 chunk 上限", section="sched", placeholder="空 = 既定 (1024)"),
        F("--decode-prefill-tokens", "decode 共存時 prefill 上限", section="sched",
          placeholder="空 = 自動 (--host-experts は 16 / 通常 256) / 0 = 無制限",
          help="既存デコードと同じステップに相乗りさせる prefill トークン上限。"
               "単独 prefill はフルチャンクを維持しつつ、プロンプト投入時のデコード停止区間を除去する"),
        F("--decode-prefill-interval", "decode 共存時 prefill 挿入間隔", section="sched",
          placeholder="空 = 既定 (1 = 毎ステップ)",
          help="decode 共存時に何ステップごとに prefill チャンクを挿入するか。"
               "2 以上にすると間のステップを decode 専用にして DFly2 投機デコードを維持できる"),
        F("--threads", "CPU スレッド数 (Rayon)", section="sched", placeholder="0 = 自動"),
        F("--host-experts", "MoE エキスパートをホスト RAM 配置", section="cache",
          help="CUDA: 大型 MoE (.basalt パック等) のエキスパートと PLE をホスト RAM へ置き、"
               "GPU ホットティア + NUMA CPU / PCIe ストリーミングで実行"),
        F("--expert-profile", "エキスパートプロファイル (.prof)", section="cache",
          placeholder="例: module/basalt/data/profiles/hy4flash-42x512.prof",
          help="Basalt ルーティングプロファイル (.prof) で GPU エキスパートティアを起動時に事前ロード"),
        F("--expert-slots", "GPU 常駐エキスパートスロット数", section="cache",
          placeholder="空 = 空き VRAM から自動決定"),
        F("--vram-reserve-mib", "VRAM 予約空き容量 (MiB)", section="cache", placeholder="1536"),
        F("--ram-reserve-mib", "RAM 予約空き容量 (MiB)", section="cache", placeholder="4096",
          help="排他的 RAM 配置および 3 層 SSD キャッシュ用に残すホスト RAM 予約量 (64GB 環境は 6144 推奨)"),
        F("--record-expert-profile", "ルーティング記録先 (.prof)", section="cache",
          placeholder="例: data/profiles/deepseek41-1214.prof",
          help="稼働中の MoE エキスパートヒット回数を Basalt 互換 .prof へ定期保存"),
        F("--cpu-experts", "非常駐エキスパートを CPU 計算", section="cache",
          help="CUDA: GPU 非常駐エキスパートを NUMA-striped RAM から CPU 計算 (.basalt + --host-experts 時は自動有効)"),
        F("--no-cpu-experts", "CPU エキスパート計算を無効化", section="cache",
          help="CUDA: NUMA CPU ティアを無効化し PCIe ストリーミングで実行"),
        F("--no-decode-pcie-split", "decode 時 CPU+PCIe ハイブリッド分散を無効化", section="cache",
          help="CUDA: decode/verify の非常駐エキスパートを GPU0/GPU1 PCIe ストリーミングへ分散せず CPU のみで実行"),
        F("--no-stage-experts", "エキスパートの RAM コピーを無効化 (mmap)", section="cache",
          help=".basalt パックのエキスパートを匿名 RAM へコピーせず mmap から読む"),
        F("--pin-experts", "エキスパートバッファを page-lock", section="cache",
          help="cudaHostRegister でエキスパートバッファをページロック (起動時 ~30s)"),
        F("--stage-engram", "Engram テーブルを RAM へ事前ロード", section="cache",
          help="59 GiB の Engram テーブルを起動時に匿名 RAM へ配置 (既定 OFF = バックグラウンド温め)"),
        F("--no-warm-engram", "Engram バックグラウンド温めを無効化", section="cache"),
        F("--backend", "計算バックエンド", section="exec", choices=["cuda", "cpu"], default="cuda",
          help="cuda = NVIDIA GPU (CUDA ビルド) / cpu = CPU (AVX2 / 純 Rust FP32 参照)"),
        F("--spec", "投機的デコード最大ドラフト数 (DFly2 / MTP / DSpark)", section="exec",
          placeholder="空 = 自動 (.basalt は既定 5 / Qwen4 MTP は 4) / 0 = 無効"),
        F("--no-suffix-draft", "n-gram SuffixDrafter 併用を無効化", section="exec",
          help="履歴 n-gram サフィックス一致による 0ms バイパスおよび DFly2 の最大窓 8 拡張を無効化"),
        F("--dspark", "外部 DSpark ドラフタ (.gguf・任意)", section="exec",
          placeholder="DeepSeek-V4.1-Flash 用外部 DSpark GGUF パス",
          help="DeepSeek-V4.1-Flash 用 3-stage DSpark 投機的デコードドラフタ (.gguf)"),
        F("--draft-experts", "DSpark ドラフタ常駐エキスパート数/段", section="exec",
          placeholder="空 = 既定 (32 / 128, 約 2.31 GiB VRAM) / 0 = 全 128 常駐",
          help="DeepSeek-V4.1-Flash DSpark の各ステージで GPU 0 VRAM に保持する上位エキスパート数 (32 推奨)"),
        F("--dspark-profile", "DSpark ルーティングプロファイル (.prof・任意)", section="exec",
          placeholder="空 = 内蔵 3x128 ランキング",
          help="DSpark の 3x128 エキスパート保持順位を上書きする Basalt 互換 .prof パス"),
        F("--route-tail-skip", "損失的ルーティング: tail-skip 順位", section="exec",
          placeholder="0 = 無効 / Hy4-flash (top-16) 推奨は 8 (4 以下は非推奨)",
          help="CUDA decode 窓限定: 非常駐エキスパートの順位が R 以下 (0 始まり) ならスキップ。"
               "Hy4-flash (top-16) では 8 が速度・精度バランス良好。4 以下は非常駐エキスパートの 75% 以上を落とし DFly2 採択率が急落するため非推奨"),
        F("--route-prior", "損失的ルーティング: GPU 常駐バイアス", section="exec",
          placeholder="0 = 無効",
          help="CUDA decode 窓限定: GPU 常駐エキスパートの選択スコアに L を加算してヒット率を向上"),
        F("--no-c-kernels", "C/AVX2/ASM カーネル無効 (CPU/ホスト)", section="exec",
          help="C/AVX2/x86_64 ASM ホストカーネル (量子化 GEMV・FP32 4-acc dot・Engram E4M3 先読み LUT・"
               "CPU MoE Phase-2 リダクション) を無効化して純 Rust 参照パスへ切替"),
        F("--f32-weights", "全重みを FP32 展開ロード", section="exec"),
        F("--host", "ホスト", section="server", default="0.0.0.0",
          help="0.0.0.0 で LAN 公開 / 127.0.0.1 = この PC のみ (認証なしのため公開時は注意)"),
        F("--port", "ポート", section="server", default="8080"),
    ]
    return _backend_meta(b, fields)


# モジュール側が自動導出する項目: GUI 既定値で上書きしないよう既定 OFF (チェックで ON にすると送信)
DEFAULT_OFF_KEYS: dict[str, set[str]] = {
    "vllm": {"dtype", "load_format", "kv_cache_dtype", "generation_config",
             "distributed_executor_backend", "seed", "max_model_len", "block_size",
             "max_num_batched_tokens", "max_num_seqs", "max_logprobs", "max_loras",
             "max_lora_rank", "tool_call_parser", "reasoning_parser",
             "chat_template_content_format", "cpu_offload_gb"},
    "sglang": {"dtype", "kv_cache_dtype", "load_format", "quantization",
               "context_length", "json_model_override_args", "tp_size", "pp_size",
               "dp_size", "ep_size", "mem_fraction_static", "max_running_requests",
               "max_total_tokens", "chunked_prefill_size", "max_prefill_tokens",
               "schedule_policy", "page_size", "watchdog_timeout", "radix_eviction_policy",
               "hicache_ratio", "attention_backend", "sampling_backend", "grammar_backend",
               "fp8_gemm_runner_backend", "cuda_graph_max_bs_decode", "cpu_offload_gb",
               "base_gpu_id", "gpu_id_step", "random_seed", "tokenizer_worker_num",
               "detokenizer_worker_num", "log_requests_level", "decode_log_interval",
               "tool_call_parser", "reasoning_parser"},
    "llamacpp": {"ctx_size", "n_gpu_layers", "batch_size", "ubatch_size", "parallel",
                 "threads", "flash_attn", "load_mode", "defrag_thold", "cache_type_k",
                 "cache_type_v", "temp", "top_k", "top_p", "min_p", "repeat_penalty",
                 "presence_penalty", "frequency_penalty", "seed", "timeout_keep_alive",
                 "reasoning", "spec_type", "chat_template", "lora", "alias",
                 "device", "split_mode", "tensor_split", "main_gpu"},
    # max_output_tokens はコード生成向け既定 (32K) を能動的に送るため既定 ON (OFF 集合から除外)
    "freetoken": {"dtype", "model_source", "max_seq_len_override",
                  "sampling_defaults", "tp_size", "cuda_graph_max_bs", "num_tokenizer",
                  "max_running_requests", "memory_ratio", "max_prefill_length", "page_size",
                  "num_pages", "num_tokens", "kv_reserve_tokens", "cache_type",
                  "moe_strategy", "expert_load", "quant_backend", "ple_backend",
                  "nvfp4_backend", "moe_cache_size", "moe_cache_rate", "moe_cache_policy",
                  "moe_cpu_threads", "moe_hybrid_max_fetch", "attention_backend",
                  "decode_log_interval", "tool_call_parser", "reasoning_parser"},
    # Strata: 正解を strata-<model>.json (config) が既に持っている項目は既定 OFF
    "strata": {"tokenizer", "gpu", "replicas", "idle_unload", "min_free_vram_mib",
               "slot_save_path", "before_load", "mcp_config", "script",
               # 本家 main の server.py が持つ並列系。config キーが正解を持つので既定 OFF
               "parallel", "batch_groups"},
    # Project Maya: 同様に maya-<model>.json (config) が正解を持つ項目 / 起動のたびに不要な項目は既定 OFF
    "maya": {"config", "gpu", "gpus", "parallel", "vram_reserve_mib", "calibrate",
             "backend", "env"},
    # Basalt: 正解を basalt_config.json (config) が既に持っている項目 / 空なら上流既定に任せる項目は既定 OFF
    "basalt": {"config", "alias", "gpu", "gpu_mode", "tokenizer", "max_running", "idle_unload",
               "idle_sleep", "min_free_vram_mib", "max_payload_mib", "allowed_host",
               "cors_origin", "image_url_host", "image_dir", "script",
               "max_context", "kv", "ple_io", "kv_pool", "vision_cache_mib"},
    # llm-server: エンジン既定値に任せる任意項目は既定 OFF (--backend は既定 ON で cuda/cpu を明示)
    "llm-server": {"tokenizer", "mmproj", "chat_template", "device", "kv", "kv_blocks", "block_size",
                   "context_len", "max_seqs", "max_batched_tokens", "max_prefill_tokens",
                   "chunk_cap", "decode_prefill_tokens", "decode_prefill_interval",
                   "threads", "expert_slots", "vram_reserve_mib", "ram_reserve_mib",
                   "expert_profile", "record_expert_profile", "dspark",
                   "draft_experts", "dspark_profile",
                   "route_tail_skip", "route_prior", "spec"},
}

# 常に送信する (無効化できない) 項目
REQUIRED_KEYS: dict[str, set[str]] = {
    "vllm": {"model", "host", "port"},
    "sglang": {"model_path", "host", "port"},
    "llamacpp": {"model", "host", "port"},
    "freetoken": {"model_path", "host", "port"},
    "strata": {"config", "engine", "host", "port"},
    "maya": {"host", "port"},
    "basalt": {"host", "port"},
    "llm-server": {"model", "host", "port"},
}

# fork バックエンドは基底 (freetoken) と同じ送信ポリシー (コピーして派生 = 個別追加可)
DEFAULT_OFF_KEYS["freetoken-fork"] = set(DEFAULT_OFF_KEYS["freetoken"])
REQUIRED_KEYS["freetoken-fork"] = set(REQUIRED_KEYS["freetoken"])
# フォークの server.py だけが持つ並列 CLI。フォークの表にある時だけ build_strata が項目を出す
STRATA_FORK_ONLY = {"batch_mtp", "adapt_async", "adapt_every", "piped_concurrent", "yield_chunks"}
DEFAULT_OFF_KEYS["strata-fork"] = set(DEFAULT_OFF_KEYS["strata"]) | STRATA_FORK_ONLY
REQUIRED_KEYS["strata-fork"] = set(REQUIRED_KEYS["strata"])


def _backend_meta(bid: str, fields: list[dict[str, Any]]) -> dict[str, Any]:
    meta = dict(_BACKEND_META[bid])
    off = DEFAULT_OFF_KEYS.get(bid, set())
    req = REQUIRED_KEYS.get(bid, set())
    for f in fields:
        if f["key"] in req:
            f["required"] = True
            f["default_on"] = True
        elif f["type"] != "bool":
            if f["key"] in off:
                f["default_on"] = False
    meta["fields"] = fields
    return meta


_BACKEND_META: dict[str, dict[str, Any]] = {
    "vllm": {
        "id": "vllm", "name": "vLLM",
        "repo": "https://github.com/vllm-project/vllm",
        "module_path": "module/vllm", "kind": "python",
        "desc": "高スループットな OpenAI 互換 API サーバー。",
        "default_command": "{python} -m vllm.entrypoints.cli.main serve",
        "check_module": "vllm", "health_path": "/health",
        "ready_markers": ["Application startup complete", "Uvicorn running"],
        "default_port": "8000",
    },
    "sglang": {
        "id": "sglang", "name": "SGLang",
        "repo": "https://github.com/sgl-project/sglang",
        "module_path": "module/sglang", "kind": "python",
        "desc": "RadixAttention による高速な OpenAI 互換サーバー。",
        "default_command": "{python} -m sglang.launch_server",
        "check_module": "sglang", "health_path": "/health",
        "ready_markers": ["The server is fired up and ready to roll", "Uvicorn running"],
        "default_port": "30000",
    },
    "llamacpp": {
        "id": "llamacpp", "name": "llama.cpp",
        "repo": "https://github.com/ggml-org/llama.cpp",
        "module_path": "module/llama.cpp", "kind": "binary",
        "desc": "GGUF モデル用軽量サーバー (llama-server)。",
        "default_command": "{llama_server}",
        "binaries": ["llama-server"],
        "build_candidates": ["module/llama.cpp/build/bin/llama-server"],
        "health_path": "/health",
        "ready_markers": ["startup complete", "listening"],
        "default_port": "8080",
    },
    "freetoken": {
        "id": "freetoken", "name": "FreeToken",
        "repo": "https://github.com/FlashML-org/FreeToken",
        "module_path": "module/freetoken", "kind": "python",
        "desc": "MoEエキスパートオフロードによる大型モデルのローカル推論 (OpenAI/Anthropic 互換)。",
        "default_command": "{python} -m freetoken",
        "check_module": "freetoken", "health_path": "/health",
        "ready_markers": ["Uvicorn running", "Application startup complete"],
        "default_port": "1919",
        # 起動 JSON 主体モード (Strata 方式): values.config の JSON が argv/env の正になり、
        # キャリブレーションの勝者もそこへ自動記載される (calibrate_lookup spec と同一形式)
        "launch_json": True,
        # セットアップ画面 ② に出す対応モデル一覧の出し元 (clone 内の known-good 表)
        "model_list_doc": "docs/models.md",
    },
    "freetoken-fork": {
        "id": "freetoken-fork", "name": "FreeToken (fork)",
        "repo": "https://github.com/suzuri-lollipop/FreeToken",
        "module_path": "module/fork/freetoken", "kind": "python",
        "desc": "FreeToken フォーク。module/fork/freetoken の clone を直接使用する"
                " (llm-launcher 側ではフォルダのみ追跡、内容は追跡しない)。未 clone / 未 install の"
                " 状態でもセットアップタブ (📦) で clone から pip install までシェル無しで実行できる。",
        "default_command": "{python} -m freetoken",
        "check_module": "freetoken", "health_path": "/health",
        "ready_markers": ["Uvicorn running", "Application startup complete"],
        "default_port": "1919",
        "launch_json": True,
        # モデル置き場は data/Freetoken-data (gitignore 済み。フォルダ名は
        # fork の setup.sh と同じ規約)。UI ダウンロードの保存先候補と、
        # 完了後の起動 JSON への記入に使われる
        "model_data": "Freetoken-data",
        # セットアップ画面 ② に出す対応モデル一覧 (fork docs/models.md の known-good 表)
        "model_list_doc": "docs/models.md",
    },
    "strata": {
        "id": "strata", "name": "Strata",
        "repo": "https://github.com/Niko1221/Strata",
        "module_path": "module/strata", "kind": "python",
        "desc": "MoE エキスパートを RAM/SSD に階層化して consumer GPU で大型モデルを動かすエンジン"
                " (OpenAI/Anthropic 互換)。初回はセットアップタブ (📦) で .venv・依存パッケージを入れ"
                " (Maya と同じく公式の pip step 経由)、エンジンの取得 / ビルド・モデル設定"
                " (選択・ダウンロード・strata-<model>.json 生成) はセットアップ画面 ② が"
                "公式 setup.py を非対話で走らせて完結させる。手動なら module/strata で setup.sh も可。",
        # serve/server.py は __file__ から自リポジトリを解決するので cwd 依存ではない。
        # 0.2.16+ は terminal/serve/server.py (backend_for が実 location に解決する)
        "default_command": "{python} {root}/module/strata/serve/server.py",
        # serve はリポジトリ直下 (0.2.16+ は terminal/) のパッケージ (未 install) →
        # setup_dir を cwd に実 import して判定 (app.detect)
        "check_module": "serve.server", "check_cwd": True, "health_path": "/health",
        "ready_markers": ["ready: http"],
        "default_port": "8080",
    },
    "strata-fork": {
        "id": "strata-fork", "name": "Strata (fork)",
        "repo": "https://github.com/suzuri-lollipop/Strata",
        "module_path": "module/fork/strata", "kind": "python",
        "desc": "Strata フォーク (suzuri-lollipop/Strata) の serve/server.py — 並列チューニング "
                "(--parallel / --batch-groups / --batch-mtp / --adapt-async / --adapt-every / "
                "--piped-concurrent / --yield-chunks と layer split + arena での --adapt-async 対応) を含む。"
                "module/fork/ への clone で有効化 (ディレクトリ名は strata / Strata どちらでも自動認識)。"
                "現在のチェックアウト suzuri/deepseek-v41 に suzuri/parallel-perf の内容を cherry-pick 済みで、"
                "deepseek/ ツールキット (DeepSeek-V4.1 量子化・実行、将来このフォークへ合流予定) と同じ clone に同居。"
                "エンジンバイナリと strata-<model>.json は module/strata のものを --config で共有できる "
                "(config の \"exe\" が絶対パスのため)。"
                "起動時 unrecognized arguments (exit 2) で落ちる = checkout が古い: 並列チューニング commit "
                "(suzuri/parallel-perf 相当) を git am / cherry-pick で適用するかブランチを更新する",
        "default_command": "{python} {root}/module/fork/strata/serve/server.py",
        "check_module": "serve.server", "check_cwd": True, "health_path": "/health",
        "ready_markers": ["ready: http"],
        "default_port": "8080",
    },
    "maya": {
        "id": "maya", "name": "Project Maya",
        "repo": "https://github.com/mw00/project-maya",
        "module_path": "module/maya", "kind": "python",
        "desc": "GLM-5.3-Flash (321B MoE) / GLM-5.3 (744B) / DeepSeek-V4.1-Flash / MiniMax-M3.1-Flash / "
                "Qwen3.8-Flash-Next / Hy4-Flash (Tencent 220B) / Inkling-2-Mini (thinkingmachines 26B・"
                "実験的プレビュー) を VRAM/RAM/SSD 階層キャッシュでローカル実行する"
                "エンジン (OpenAI/Anthropic 互換 + ダッシュボード)。セットアップは WebUI のセットアップタブ / "
                "初回ウィザードで完結 (家系・サイズ・コンテキスト選択 → 純正 maya.py がエンジンビルドと"
                "モデルダウンロードまで実行)。手動なら module/maya で ./maya.sh。",
        # maya.sh が module/maya/.venv を用意 (あれば再利用) して maya.py を exec。
        # セットアップ済みなら対話なしで serve/server.py --engine strata --config maya-<model>.json を起動する
        "default_command": "sh {root}/module/maya/maya.sh",
        # serve はリポジトリ直下のパッケージ (未 install) → submodule を cwd に実 import して判定。
        # 依存 (psutil/PIL/strata_tokenizer) は遅延 import なので GUI .venv でも import は通るが、
        # module/maya/.venv (setup 済み) が最優先で選ばれる
        "check_module": "serve.server", "check_cwd": True, "health_path": "/health",
        "ready_markers": ["ready: http"],
        "default_port": "8080",
    },
    "basalt": {
        "id": "basalt", "name": "Basalt",
        "repo": "https://github.com/jesdga95/basalt",
        "module_path": "module/basalt", "kind": "python",
        "desc": "Strata 系フォークの Blackwell (sm_120) 向け MoE ローカル推論エンジン"
                " (Qwen3.8-Flash-Next / DeepSeek-V4.1-Flash / Qwen4-35B-A3B / Qwen3.8-27B /"
                " Qwen3.6-35B-A3B / Hy4-flash / Inkling-2-Mini / ERNIE-5.5-Flash / Gemma-4 /"
                " GLM-5.3-Flash / Mistral 5 Nano / Muse Glimmer 1.5 等、"
                "OpenAI/Anthropic 互換)。"
                "入口は cmake ビルドした bin/basalt の serve サブコマンドで、ラッパが "
                "module/basalt/.venv (無ければ python3) で serve/server.py を起動する。"
                "初回は セットアップタブ (📦) か module/basalt で "
                "uv sync (Python 依存は pyproject.toml + uv.lock。v0.8+ で requirements.txt は廃止) と "
                "cmake --workflow --preset release (または cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release "
                "&& cmake --build build) を実行する。",
        # bin/basalt serve が --engine-bin 自身を付けて python サーバーを exec する
        "default_command": "{llama_server} serve",
        # serve はリポジトリ直下のパッケージ (未 install) → submodule を cwd にして実 import して判定。
        # 依存 (jinja2 / numpy / psutil …) は uv sync (v0.8+ の pyproject.toml + uv.lock) で入るので setup 前は未検出になる
        "check_module": "serve.server", "check_cwd": True, "health_path": "/health",
        "ready_markers": ["[server] ready"],
        "default_port": "8080",
        "binaries": ["basalt"],
        "build_candidates": ["module/basalt/bin/basalt"],
        # セットアップ ② / 初回ウィザードの「対応モデル一覧」。docs/models/index.md の表は
        # 先頭列が "Packs" でモデル名にならない (parse_supported_models が拾う形ではない) ため、
        # 公式の HF リポジトリを明示する。pack は .basalt ファイル / 量子化違いも同 repo 内。
        # include = 既定で落とすファイル (repo 全体は 1 TB / 57 files なので pack 1 個に絞る)
        "model_list": [
            {"name": "Qwen3.8-Flash-Next (NVFP4-DQ6_K pack)",
             "repo_id": "jesdga/Qwen3.8-Flash-Next-Basalt",
             "include": ["Qwen3.8-FN-NVFP4-DQ6_K.basalt"]},
            {"name": "DeepSeek-V4.1-Flash (UD-IQ1_M pack)",
             "repo_id": "jesdga/DeepSeek-V4.1-Flash-1017-Basalt",
             "include": ["DeepSeek-V4.1-Flash-1017-UD-IQ1_M.basalt"]},
            {"name": "Qwen4-35B-A3B (NVFP4 pack)",
             "repo_id": "jesdga/Qwen4-35B-A3B-Basalt",
             "include": ["Qwen4-35B-A3B-NVFP4.basalt"]},
            {"name": "Qwen3.8-27B (QUASAR-NVFP4 pack)",
             "repo_id": "jesdga/Qwen3.8-27B-Basalt",
             "include": ["Qwen3.8-27B-QUASAR-NVFP4.basalt"]},
            {"name": "Qwen3.6-35B-A3B (NVFP4 pack)",
             "repo_id": "jesdga/Qwen3.6-35B-A3B-Basalt",
             "include": ["Qwen3.6-35B-A3B-NVFP4.basalt"]},
            {"name": "Hy4-flash (NVFP4 pack)",
             "repo_id": "jesdga/Hy4-flash-Basalt",
             "include": ["Hy4-flash-NVFP4.basalt"]},
            {"name": "Inkling-2-Mini (NVFP4-MX8 pack)",
             "repo_id": "jesdga/Inkling-2-Mini-Basalt",
             "include": ["Inkling-2-Mini-NVFP4-MX8.basalt"]},
            {"name": "ERNIE-5.5-Flash-Preview (MXFP4 pack)",
             "repo_id": "florian862-art/ERNIE-5.5-Flash-Preview-Basalt",
             "include": ["ERNIE-5.5-Flash-Preview-MXFP4.basalt"]},
            {"name": "Gemma-4-26B-A4B (NVFP4-F8 pack)",
             "repo_id": "jesdga/Gemma-4-Basalt",
             "include": ["Gemma-4-26B-A4B-it-NVFP4-F8.basalt"]},
            {"name": "Gemma-4-31B (NVFP4-F8 pack)",
             "repo_id": "jesdga/Gemma-4-Basalt",
             "include": ["Gemma-4-31B-it-NVFP4-F8.basalt"]},
            {"name": "Gemma-4-12B (F8 pack)",
             "repo_id": "jesdga/Gemma-4-Basalt",
             "include": ["Gemma-4-12B-it-F8.basalt"]},
            {"name": "Mistral-5-Nano-Preview (MXFP4 pack)",
             "repo_id": "jesdga/Mistral-5-Nano-Basalt",
             "include": ["Mistral-5-Nano-Preview-MXFP4.basalt"]},
            {"name": "Muse-Glimmer-1.5-30B (NVFP4 pack)",
             "repo_id": "jesdga/Muse-Glimmer-1.5-Basalt",
             "include": ["Muse-Glimmer-1.5-30B-NVFP4.basalt"]},
        ],
    },
    "llm-server": {
        "id": "llm-server", "name": "llm-server",
        "repo": "https://github.com/suzuri-lollipop/llm-server",
        "module_path": "module/llm-server", "kind": "binary",
        "desc": "Rust Core + C/C++・CUDA・ASM Kernels の次世代 LLM 推論エンジン (OpenAI / Anthropic 互換 + SSE)。"
                "GGUF v3 (Llama / Qwen2・3・4 / DeepSeek-V4.1-Flash / Mistral / MoE 等、分割シャード対応) と"
                " Basalt .basalt v2 パック (Hy4-flash / DeepSeek-V4.1-Flash v5・v8 STQ / Qwen4-35B-A3B・Qwen3.8-Flash-Next (qwen4exp)) を単一バイナリで実行する。"
                "初回はセットアップタブ (📦) または module/llm-server で "
                "cargo build --release -p server --features cuda を実行する。",
        "default_command": "{llama_server}",
        "binaries": ["llm-server"],
        "build_candidates": ["module/llm-server/target/release/llm-server"],
        "health_path": "/health",
        "ready_markers": ["listening on http://"],
        "default_port": "8080",
        # docs/models.md の表は先頭列が "#" かつ未対応の Safetensors リポジトリも含むため、
        # 実際にロード・推論可能な GGUF / .basalt の公式・検証済みリポジトリを明示する。
        "model_list": [
            {"name": "Qwen4-35B-A3B",
             "repo_id": "unsloth/Qwen4-35B-A3B-GGUF"},
            {"name": "Qwen4-35B-A3B (NVFP4 .basalt・高速パック / 32 GiB)",
             "repo_id": "jesdga/Qwen4-35B-A3B-Basalt",
             "include": ["Qwen4-35B-A3B-NVFP4.basalt"]},
            {"name": "Qwen3.8-Flash-Next (NVFP4 .basalt pack)",
             "repo_id": "jesdga/Qwen3.8-Flash-Next-Basalt",
             "include": ["Qwen3.8-FN-NVFP4-DQ6_K.basalt"]},
            {"name": "Qwen4-35B-A3B (abliterated)",
             "repo_id": "orcarouter/Qwen4-35B-A3B-abliterated-GGUF"},
            {"name": "Qwen4-35B-A3B (abliterated)",
             "repo_id": "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF"},
            {"name": "Hy4-flash (NVFP4 pack)",
             "repo_id": "jesdga/Hy4-flash-Basalt",
             "include": ["Hy4-flash-NVFP4.basalt"]},
            # DeepSeek-V4.1-Flash-1214 (4-author matrix: jesdga / unsloth / Xylolabs / AtomicChat)
            # .basalt リポは 511GB ネイティブ pack の誤 DL を防ぐため実在ファイル名で include を明示する。
            {"name": "DeepSeek-V4.1-Flash-1214 (jesdga UD-IQ1_M .basalt・公式安定 / 242 GiB)",
             "repo_id": "jesdga/DeepSeek-V4.1-Flash-1214-Basalt",
             "include": ["DeepSeek-V4.1-Flash-1214-UD-IQ1_M.basalt"]},
            {"name": "DeepSeek-V4.1-Flash-1214 (unsloth GGUF・定番)",
             "repo_id": "unsloth/DeepSeek-V4.1-Flash-1214-GGUF"},
            {"name": "DeepSeek-V4.1-Flash-1214 (Xylolabs STQ-2.7bpw .basalt・高精度 / 315 GiB)",
             "repo_id": "Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt",
             "include": ["DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt"]},
            {"name": "DeepSeek-V4.1-Flash-1214 (Xylolabs STQ-1.75bpw .basalt・省メモリ高速 / 253 GiB)",
             "repo_id": "Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt",
             "include": ["DeepSeek-V4.1-Flash-1214-STQ-1.75bpw.basalt"]},
            {"name": "DeepSeek-V4.1-Flash-1214 (AtomicChat GGUF・速度精度)",
             "repo_id": "AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF"},
            {"name": "DeepSeek-V4.1-Flash-1214 (AtomicChat GSQ-RCO GGUF・超圧縮高精度)",
             "repo_id": "AtomicChat/DeepSeek-V4.1-Flash-1214-GSQ-RCO-GGUF"},
        ],
    },
}

BACKENDS: dict[str, dict[str, Any]] = {
    "vllm": build_vllm(),
    "sglang": build_sglang(),
    "llamacpp": build_llamacpp(),
    "freetoken": build_freetoken(),
    "freetoken-fork": build_freetoken("freetoken-fork"),
    "strata": build_strata(),
    "strata-fork": build_strata("strata-fork"),
    "maya": build_maya(),
    "basalt": build_basalt(),
    "llm-server": build_llm_server(),
}


def backend_for(root: Path, backend_id: str) -> dict[str, Any]:
    """BACKENDS[backend_id] の fork 版: module_path と default_command を module/fork/ 配下の
    実ディレクトリ名 (clone 既定の Strata / FreeToken 等の大文字表記も含む) に解決して返す。
    フォーク以外、またはディレクトリが既定名と一致する場合は BACKENDS のエントリそのもの。
    Strata 系は 0.2.16+ の terminal/ レイアウトも解決する (serve/server.py の位置)。"""
    b = BACKENDS[backend_id]
    name = FORK_CLONE_DIRS.get(backend_id)
    if name:
        actual = fork_dir(root, name)
        if actual is not None and actual != b.get("module_path"):
            b = dict(b)
            b["module_path"] = actual
            b["default_command"] = b["default_command"].replace(f"module/fork/{name}", actual)
    if backend_id in ("strata", "strata-fork"):
        # 0.2.16: serve は terminal/ 配下。module_path はリポジトリ直下のまま
        # (git / submodule 操作の基準)。起動コマンドだけ実 location に寄せる。
        mod = root / b["module_path"]
        if (mod / "terminal" / "serve" / "server.py").is_file() \
                and "/terminal/serve/server.py" not in b["default_command"]:
            b = dict(b)
            b["default_command"] = b["default_command"].replace(
                "/serve/server.py", "/terminal/serve/server.py")
    return b


# ---------------------------------------------------------------------------
# パス / 解決ヘルパ
# ---------------------------------------------------------------------------


def python_candidates(root: Path, module_path: str | None = None) -> list[tuple[str, str]]:
    """{python} トークンの解決候補 (優先順)。
    1. バックエンド submodule 自身の .venv (module/<name>/.venv — uv sync の既定)
       Strata 0.2.16+ は terminal/.venv が本体 (純正 setup.sh が旧 .venv を移す) → 先に試す
    2. GUI(llm-launcher)の .venv
    3. launcher 自身を実行中の python
    """
    out: list[tuple[str, str]] = []
    if module_path:
        term = root / module_path / "terminal" / ".venv" / "bin" / "python"
        if term.exists():
            out.append((f"module venv ({module_path}/terminal)", str(term)))
        out.append((f"module venv ({module_path})", str(root / module_path / ".venv" / "bin" / "python")))
    out.append(("GUI venv", str(root / ".venv" / "bin" / "python")))
    out.append(("launcher python", sys.executable))
    return out


def default_python(root: Path) -> str:
    """後方互換: GUI .venv か self。"""
    venv = root / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def resolve_binary(root: Path, backend: dict[str, Any], override: str = "") -> str:
    """llama.cpp 等のバイナリパス解決: 明示指定 > submoduleビルド > PATH。"""
    if override:
        return override
    for cand in backend.get("build_candidates", []):
        p = root / cand
        if p.exists():
            return str(p)
    for name in backend.get("binaries", []):
        w = shutil.which(name)
        if w:
            return w
    return ""


def resolve_command_tokens(root: Path, template: str, *, python: str, binary: str,
                           values: dict[str, Any] | None = None) -> str:
    """コマンドテンプレートの {python} {llama_server} {module} {root} と
    プロファイル変数 {model} {port} 等を解決してコマンド文字列化する。"""
    mapping: dict[str, str] = {
        "python": python,
        "llama_server": binary,
        "module": str(root),
        "root": str(root),
    }
    for k, v in (values or {}).items():
        if isinstance(v, bool):
            continue
        sval = str(v).strip()
        if sval and re.fullmatch(r"\w+", str(k)):
            mapping[str(k)] = shlex.quote(sval)
    return re.sub(r"\{(\w+)\}", lambda m: mapping.get(m.group(1), m.group(0)), template)


TRUTHY = {"1", "true", "yes", "on", "はい"}


def fork_model_root(root: Path, backend: dict[str, Any]) -> Path | None:
    """model_data バックエンドのモデル置き場。リポジトリの data/ (gitignore 済み)
    配下の <data>/models (Freetoken-data 等。フォルダ名は fork の setup.sh と同じ規約)。
    FREETOKEN_DATA_DIR 環境変数があればそれが最優先 (setup.sh も読む同じ env)。
    旧置き場 (clone 隣接) からの移行は datadir.migrate_data_layout。"""
    rel = backend.get("model_data")
    if not rel:
        return None
    env = os.environ.get("FREETOKEN_DATA_DIR", "").strip()
    if env:
        return Path(env).expanduser() / "models"
    return root / "data" / str(rel) / "models"


# ---------------------------------------------------------------------------
# 対応モデル一覧 (docs/models.md の known-good 表)
# ---------------------------------------------------------------------------

# セットアップ画面 ② の「対応モデルから選択」ドロップダウンの出し元。
# 表の行 = | 対象モデル | ... [org/name](https://huggingface.co/org/name) ... |。
# Image input の表など HF リンクを持たない行は自然に除外される。
_HF_REPO_IN_DOC = re.compile(r"https?://huggingface\.co/([^)\s|]+)")
_models_doc_cache: dict[str, tuple[int, int, list[dict[str, Any]]]] = {}


def parse_supported_models(text: str) -> list[dict[str, Any]]:
    """docs/models.md の known-good 表を [{name, repo_id}] にする (repo_id は重複排除)。
    見出し / 区切り行 / リンクなし行は読み飛ばす。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|") or "huggingface.co" not in s:
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        name = cells[0].strip().strip("*_`")
        if not name or set(name) <= set("-: "):
            continue  # 見出し / 区切り行
        for m in _HF_REPO_IN_DOC.finditer(s):
            # /tree/..., /resolve/... 等が来ても org/name までが repo id
            repo = "/".join(m.group(1).rstrip("/").split("/")[:2])
            if repo.count("/") != 1 or repo.lower() in seen:
                continue
            seen.add(repo.lower())
            out.append({"name": name, "repo_id": repo})
    return out


def supported_models(root: Path, backend: dict[str, Any]) -> list[dict[str, Any]]:
    """対応モデル一覧: backend の model_list_doc (docs 表) か、静的な model_list から。
    未 clone / 文書なし / 表が空なら model_list に落ちる。
    (mtime, size) でキャッシュするので /api/installs のポーリングでも安価。"""
    static = [dict(m) for m in (backend.get("model_list") or [])]
    rel = str(backend.get("model_list_doc") or "")
    if not rel:
        return static
    path = root / str(backend.get("module_path") or "") / rel
    try:
        st = path.stat()
    except OSError:
        return static
    key = str(path)
    hit = _models_doc_cache.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2] or static
    try:
        parsed = parse_supported_models(path.read_text("utf-8", errors="replace"))
    except OSError:
        return static
    _models_doc_cache[key] = (st.st_mtime_ns, st.st_size, parsed)
    return parsed or static


def launch_json_path(root: Path, profile: dict[str, Any]) -> Path | None:
    """起動 JSON (Strata 方式の起動構成ファイル) のパス。config 主体モードでなければ None。"""
    cfg = str((profile.get("values") or {}).get("config") or "").strip()
    if not cfg:
        return None
    p = Path(cfg)
    return p if p.is_absolute() else root / cfg


def load_launch_json(root: Path, profile: dict[str, Any]) -> dict[str, Any] | None:
    """起動 JSON を読む。形式は fork の calibrate_lookup spec と同一
    ({python, argv, cwd, env, port, model_name}) — lookup 校正にそのまま渡せる。"""
    p = launch_json_path(root, profile)
    if p is None:
        return None
    if not p.is_file():
        raise ValueError(f"起動 JSON が見つかりません: {p}")
    try:
        doc = json.loads(p.read_text("utf-8"))
    except ValueError as e:
        raise ValueError(f"起動 JSON を解析できません ({p.name}): {e}")
    if not isinstance(doc, dict) or not doc.get("argv"):
        raise ValueError(f"起動 JSON に argv がありません: {p}")
    return doc


def replace_arg(argv: list[str], flag: str, value: str) -> list[str]:
    """argv 内の --flag 値を差し替える (無ければ末尾に追加)。"""
    out = list(argv)
    for i, tok in enumerate(out):
        if tok == flag and i + 1 < len(out):
            out[i + 1] = value
            return out
    return out + [flag, value]


def freetoken_yarn_override(values: dict[str, Any], root: Path) -> str | None:
    """1人あたり ctx が checkpoint の trained 長を超えるときの --hf-overrides (YaRN) JSON。

    エンジンの 1 リクエスト上限は rope テーブル (max_seq_len) で、--num-tokens は
    KV プールの総量しか決めない — trained 超え (Flash-Next は 262144) は rope を
    伸ばさないと選んだ長さが効かない (2026-11-18 報告: 512K を選んでも rope が入らない)。
    factor = 1人あたり ctx / trained は Strata 純正 resolve_rope と同じ導出で、
    fork エンジンの model card 1M レシピ (factor 4 / original 262144) と一致する。
    --hf-overrides は config section 以外の値を丸ごと置換するため、checkpoint の
    rope_parameters キー (rope_theta / mrope / partial_rotary_factor) は保ったまま
    yarn キーだけ足す。scaling 済み checkpoint / rope を明示したユーザーの
    hf_overrides / 読めない config は触らない (黙って上書きしない)。
    """
    mp = str(values.get("model_path") or "").strip()
    if not mp:
        return None
    p = Path(mp)
    if not p.is_absolute():
        p = root / p
    try:
        cfg = json.loads((p / "config.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    text = cfg.get("text_config")
    nested = isinstance(text, dict)
    if not nested:
        text = cfg
    try:
        trained = int(text.get("max_position_embeddings") or 0)
    except (TypeError, ValueError):
        return None
    if trained <= 0:
        return None
    rope_key = "rope_parameters" if isinstance(text.get("rope_parameters"), dict) else "rope_scaling"
    rope = text.get(rope_key) or {}
    if not isinstance(rope, dict):
        return None
    rope_type = rope.get("rope_type") or rope.get("type") or "default"
    if rope_type not in ("default", "none"):
        return None    # scaling 済み checkpoint はエンジンの rope テーブルがもう伸びている
    try:
        total = int(float(str(values.get("num_tokens") or 0)))
        par = max(1, int(float(str(values.get("max_running_requests") or 1))))
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    # wizard は 1人あたり × 並列数 を num_tokens に書く。手動の端数は切り上げ。
    ctx = -(-total // par)
    if ctx <= trained:
        return None
    payload: dict[str, Any] = {}
    cur = str(values.get("hf_overrides") or "").strip()
    if cur:
        try:
            payload = json.loads(cur)
        except ValueError:
            return None    # 解析できないユーザー JSON は壊さない
        if not isinstance(payload, dict):
            return None
        scopes = [payload]
        if nested and isinstance(payload.get("text_config"), dict):
            scopes.append(payload["text_config"])
        if any("rope_parameters" in s or "rope_scaling" in s for s in scopes):
            return None    # rope の明示指定はユーザーが正
    new_rope = {k: v for k, v in rope.items() if k != "type"}
    new_rope.update({"rope_type": "yarn", "factor": ctx / trained,
                     "original_max_position_embeddings": trained})
    if nested:
        tc = dict(payload.get("text_config") or {})
        tc[rope_key] = new_rope
        payload["text_config"] = tc
    else:
        payload[rope_key] = new_rope
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Basalt の設定 JSON (basalt_config.json / v2)
# ---------------------------------------------------------------------------

# serve/config.py の分類に合わせる: "server" はサーバー共有の設定だけ、"engine"/モデル項目は
# モデル側の設定 (--parallel / --gpu / --vision など。gpu は MODEL_OPTIONS 所属で、
# models[] か engine に書く。server に書くと拒否される — 純正パーサで実測確認済み)。
# api-key は config に書けない (コマンドラインのみ) ので生成しない。
_BASALT_SERVER_KEYS = frozenset({
    "host", "port", "lazy", "max_payload_mib", "allowed_host", "cors_origin",
    "image_url_host", "image_dir", "image_remote_only", "open", "script",
    "mock_engine", "tokenizer", "debug", "request_lines", "pool_spread",
    # serve 0.7.1 は thinking-temperature を「サーバー共有の既定」として持つ
    # (serve/config.py build_parser)。models[] に置くと
    # 「models[0].thinking-temperature: a server option, set it under "server"」で
    # 起動に失敗する (2026-12-12 実測。0.7.1 の commit 72d43c17c で追加)。
    "thinking_temperature",
})
_BASALT_MODEL_KEYS = frozenset({
    "alias", "gpu", "gpu_mode", "vision", "max_running", "idle_sleep",
    "idle_unload", "min_free_vram_mib", "fit_max_tokens", "max_context", "kv",
    "temperature", "kv_pool", "media_cache", "vision_cache_mib",
})
# 1 系列専用の家系 (docs/models/index.md「Parallel slots: no: one sequence」)。エンジンが
# --max-running を持たず起動を拒否するので、生成 JSON に max-running / kv-pool を書かない。
_BASALT_SINGLE_SEQ_RE = re.compile(r"mistral[-_. ]?5|glm[-_. ]?5", re.I)
# v0.10 の --kv-pool の値 (on / full / トークン数 N: 300000・300k・1M)
_BASALT_KV_POOL_RE = re.compile(r"^(on|full|[1-9][0-9]{0,11}[kKM]?)$")   # serve/config.py KV_POOL_TOKENS
# 純正パーサが "engine" にしか許さないエンジンフラグ (serve/config.py load_config_file:
# サーバー / モデル項目を engine に書く方向和逆方向ともに拒否される。--ple-io /
# --stall-seconds はサーバー CLI に無い純エンジンフラグなので engine に焼く)。
_BASALT_ENGINE_KEYS = frozenset({"ple_io", "stall_seconds"})
_BASALT_INT_KEYS = frozenset({"max_running", "min_free_vram_mib", "max_payload_mib",
                              "max_context", "stall_seconds", "vision_cache_mib"})
_BASALT_FLOAT_KEYS = frozenset({"idle_unload", "idle_sleep", "temperature", "thinking_temperature"})
_BASALT_LIST_KEYS = frozenset({"allowed_host", "cors_origin", "image_url_host", "image_dir"})
_BASALT_PATH_KEYS = frozenset({"model", "tokenizer", "image_dir"})
# 値が空でも JSON に焼き込む既定 (上流既定と意図的に違うものだけ — vision は
# basalt 本体の既定 off でも画像が死にるので dynamic)。max-payload-mib 等の
# 正表由来の既定は上流と同じ値なので書かない。
_BASALT_ADOPT_DEFAULTS = frozenset({"vision"})
# --config があるときに CLI から送らないモデル項目 (JSON の models / engine が正)。
# thinking_temperature は server セクション側の設定なので、JSON が正のときは CLI で重ねない。
_BASALT_CONFIG_DRIVEN_SKIP = (frozenset({"model", "thinking_temperature"})
                              | _BASALT_MODEL_KEYS | _BASALT_ENGINE_KEYS)

# PLE (n-gram / Engram) 表を持つ家系と、表の目安 GiB。3 つの家系だけが表を搭載し、
# エンジンはそれ以外の家系で --ple-io を渡すと起動を拒否する。
# direct (エンジン既定) は 1 token あたり 16 行を 4 KiB ランダム O_DIRECT で読み、
# DirectFile の既定 256 スレッドで発行する — 196K token のプロンプトでは数百万回の
# ランダム読みになり、--stall-seconds 既定 60 秒を超えて watchdog がエンジンを落とす
# (2026-12-12 Qwen4-35B-A3B: layer 1 / 60 s / 256 threads in blk_io_schedule)。
# 表を RAM に載せられる箱では ram を強制し、危険な値を選べないようにする。
_BASALT_PLE_GIB: tuple[tuple[str, int], ...] = (
    ("hy4", 59),           # Hy4-flash
    ("qwen4-35b", 19),     # Qwen4-35B-A3B
    ("qwen3.8-flash", 48), ("qwen3.8-fn", 48), ("qwen4", 48),   # Qwen3.8-Flash-Next
)
_BASALT_PLE_RAM_MARGIN_GIB = 64   # 表 + この余白が無い箱では ram を強制しない (wizard の判定と同じ)


def basalt_ple_table_gib(model: str) -> int:
    """PLE (n-gram) 表を搭載する家系なら目安 GiB、搭載しない / 判定できないなら 0。"""
    s = str(model or "").lower()
    if not s:
        return 0
    for pat, gib in _BASALT_PLE_GIB:
        if pat in s:
            return gib
    return 0


def host_available_gib() -> float | None:
    """MemAvailable (kB) を GiB で返す。読めない環境では None。"""
    try:
        with open("/proc/meminfo", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / (1024.0 * 1024.0)
    except (OSError, ValueError, IndexError):
        return None
    return None


def basalt_ple_forced(model: str) -> bool:
    """そのモデルで `--ple-io ram` を強制するか。

    PLE 表を持つ家系で、かつ表 + 余白が RAM に載る箱のときだけ True。載らない箱では
    強制しない (ram を渡すと起動時に確保できず落ちる) — そちらは direct のままになる。
    """
    gib = basalt_ple_table_gib(model)
    if gib <= 0:
        return False
    avail = host_available_gib()
    return avail is not None and avail >= gib + _BASALT_PLE_RAM_MARGIN_GIB


def _basalt_abs(value: str, root: Path) -> str:
    """config 内のパスは **ファイルの位置** 基準で解決されるため、絶対パスで書く。"""
    p = os.path.expanduser(value.strip())
    if not p:
        return ""
    return p if os.path.isabs(p) else str((root / p).resolve())


def basalt_legacy_values(values: dict[str, Any] | None) -> dict[str, Any]:
    """旧版のキー名 / 値を現行 (v0.10) のものへ寄せる (コピーを返す)。

    並列 = --parallel は v0.7.0 で --max-running になった。古いプロファイル /
    古いウィザード回答の値を黙って捨てず、現行のキーとして読めるようにする
    (ウィザードが書いた parallel="4" が config に届かない事故の対策)。
    --slot-full-context (= 旧 --kv-pool の反転) は変換せず落とす。
    --kv-pool は v0.10 で on|full|N の値フラグになった。旧 on/off 時代の真偽値や off は
    現行パーサが拒否する (off はそもそも Hy4-flash / DeepSeek-V4.1-Flash が起動拒否した:
    2026-12-07 実測) ので、現行の形だけを残して他は落とす。
    """
    out = dict(values or {})
    if "parallel" in out and "max_running" not in out:
        out["max_running"] = out.pop("parallel")
    elif "parallel" in out:
        out.pop("parallel")
    out.pop("slot_full_context", None)
    if "kv_pool" in out:
        kp = out.get("kv_pool")
        sval = str(kp if kp is not None else "").strip()
        # "0" / "1" は旧チェックボックスの保存値 (1 トークンの床という意味の無い値に化けるので落とす)
        if isinstance(kp, bool) or sval in ("0", "1") or not _BASALT_KV_POOL_RE.match(sval):
            out.pop("kv_pool")
        else:
            out["kv_pool"] = sval
    return out


def basalt_single_sequence(model: str) -> bool:
    """1 系列専用の家系 (GLM-5.3-Flash / Mistral 5 Nano) の pack か (ファイル名で判定)。"""
    return bool(_BASALT_SINGLE_SEQ_RE.search(os.path.basename(str(model or ""))))


def _basalt_gpu_card_count(gpu: str) -> int:
    """gpu の指定が指すカード枚数。all / 空は不明 (0 を返す — 呼び出し側で
    「2 枚以上と確定できない」扱いにする)。"""
    g = (gpu or "").strip().lower()
    if not g or g == "all":
        return 0
    return len([x for x in g.split(",") if x.strip()])


def basalt_config_for(profile: dict[str, Any], *, root: Path) -> dict[str, Any]:
    """プロファイルの値から basalt の設定 JSON ({"version":2,"server","engine","models"}) を組む。

    - フォームの ON/OFF (profile["on"]) と空値を尊重する (render_argv と同じ規則)
    - --parallel / --gpu / --vision / --alias などは basalt の分類どおり models 側に入れる
    - api-key は config に書けない (CLI のみ) ので含めない
    - model / tokenizer / image-dir は config ファイル基準の相対解決になるため絶対パス化
    モデル未設定 (mock 用のダミーも無い) は ValueError — 中身の無い JSON を作らない。
    """
    backend = BACKENDS["basalt"]
    values: dict[str, Any] = basalt_legacy_values(profile.get("values"))
    on = profile.get("on")
    if not isinstance(on, dict):
        on = None

    model = str(values.get("model") or "").strip()
    if not model:
        raise ValueError("モデル (.basalt ファイル) が未設定のため設定 JSON を作成できません")

    cfg: dict[str, Any] = {"version": 2, "models": [], "server": {}}

    def enabled(f: dict[str, Any]) -> tuple[bool, Any]:
        """(この項目を JSON に書くか, 書く値)。値が空でもフォーム既定 (vision=dynamic など) を採用する。"""
        key = f["key"]
        if f["type"] == "bool":
            # チェックボックスはエディタが Python の True/False をそのまま保存する
            # (collectDraft の el.checked)。False (明示 OFF) は Basalt の
            # on-off (BooleanOptionalAction) では --no-<name> になるため JSON の false を書く。
            # 現行の bool 項目は --pool-spread (on-off、既定 false なので false は無害) 以外
            # (--lazy / --open / --debug / --request-lines / --image-remote-only /
            # --mock-engine / --fit-max-tokens / --media-cache) が全て switch (store_true)
            # なので false は「フラグなし」に化けて無害。項目を追加するとき、相手が
            # on-off なら false を書く前に拒否されないか確認すること
            # (旧 --kv-pool off はそれで Hy4-flash の起動が止まった)。値が無い (未設定) ときだけ
            # 書かない (上流既定に任せる)。
            if key not in values:
                return (False, None)
            val = values.get(key)
            if isinstance(val, bool):
                return (True, val)
            sval = str(val or "").strip().lower()
            if sval in TRUTHY:
                return (True, True)
            if sval in ("0", "false", "off", "no", "いいえ"):
                return (True, False)
            return (False, None)
        if on is not None and not f.get("required"):
            if not bool(on.get(key, f.get("default_on", True))):
                return (False, "")
        raw = str(values.get(key) or "").strip()
        if not raw and key in _BASALT_ADOPT_DEFAULTS:
            raw = str(f.get("default") or "").strip()
        return (bool(raw), raw)

    entry: dict[str, Any] = {"model": _basalt_abs(model, root)}
    single_seq = basalt_single_sequence(model)
    for f in backend["fields"]:
        key = f["key"]
        if key in ("model", "config", "api_key"):
            continue
        ok, raw = enabled(f)
        if not ok:
            continue
        name = key.replace("_", "-")
        if f["type"] == "bool":
            # raw は enabled() が返した実際の真偽値 (True/False)。BooleanOptionalAction
            # は false で --no-<name>、store_true (--lazy 等) は false でフラグなしになる
            # (option_words config.py:136-139)。現行の bool 項目は全て store_true。
            (cfg["server"] if key in _BASALT_SERVER_KEYS else entry)[name] = raw
            continue
        if key in _BASALT_INT_KEYS:
            try:
                val: Any = int(float(raw))
            except ValueError:
                raise ValueError(f"{f['label']} は整数で入力してください: {raw}") from None
        elif key in _BASALT_FLOAT_KEYS:
            try:
                val = float(raw)
            except ValueError:
                raise ValueError(f"{f['label']} は数値で入力してください: {raw}") from None
        elif key in _BASALT_LIST_KEYS:
            val = [_basalt_abs(raw, root) if key in _BASALT_PATH_KEYS else raw]
        elif key in _BASALT_PATH_KEYS:
            val = _basalt_abs(raw, root)
        else:
            val = raw
        # gpu "auto" は v0.7.0 のエンジン (parse_gpu_spec) が拒否する。番号 / 一覧 / all だけが
        # 有効なので、auto は「未設定 = GPU 0 単独」と同じく JSON に書かない (空 = 既定)。
        if key == "gpu" and raw.lower() == "auto":
            continue
        # gpu-mode は gpu が指すカード枚数で決まる (エンジンは 1 枚 + mode を拒否し、
        # 2 枚以上 + mode 無しも拒否する)。1 枚と確定できるなら mode を書かない。
        # all / 空 (枚数不明) はモードを焼く (2 枚以上の可能性が高い)。
        if key == "gpu_mode" and _basalt_gpu_card_count(str(values.get("gpu") or "")) == 1:
            continue
        # 1 系列専用の家系は --max-running を持たず起動を拒否する (共有 KV プールも無い)
        if key in ("max_running", "kv_pool") and single_seq:
            continue
        if key == "kv_pool" and not _BASALT_KV_POOL_RE.match(raw):
            raise ValueError(f"{f['label']} は on / full / トークン数 (300000・300k・1M) で入力してください: {raw}")
        if key == "kv_pool" and raw == "on":
            continue   # 上流既定と同じなので書かない
        target = (cfg.setdefault("engine", {}) if key in _BASALT_ENGINE_KEYS
                  else cfg["server"] if key in _BASALT_SERVER_KEYS else entry)
        target[name] = val
    cfg["models"].append(entry)
    # PLE 表を持つ家系は ram 固定 (direct を選ばせない)。フォームの ON/OFF・値より優先する —
    # direct のままだと長いプロンプトで stall 停止するため (理由は _BASALT_PLE_GIB のコメント)。
    if basalt_ple_forced(model):
        cfg.setdefault("engine", {})["ple-io"] = "ram"
    if not cfg.get("server"):
        cfg.pop("server", None)
    if not cfg.get("engine"):
        cfg.pop("engine", None)
    return cfg


def _normalize_llm_server_kv(raw: str, *, legacy: bool = False) -> str:
    """llm-server の KV 精度値を正規化する（旧 kv_cache_dtype=fp8 は互換のため int8 へ移行、明示 --kv fp8 はネイティブ FP8 のまま保持）。"""
    low = raw.lower()
    if legacy and low == "fp8":
        return "int8"
    if low == "fp16":
        return "f16"
    if low in ("nvfp4", "mxfp4"):
        return "fp4"
    return raw


def _validate_llm_server_scalar(field: dict[str, Any], sval: str) -> None:
    """llm-server (clap) が受け取れる整数 / 浮動小数か事前検証する。"""
    ftype = field.get("type")
    flag = field.get("flag") or field.get("key") or ""
    label = field.get("label") or flag
    if ftype == "int":
        if not re.fullmatch(r"[+-]?\d+", sval):
            if field.get("key") == "route_tail_skip":
                raise ValueError(
                    f"--route-tail-skip ({label}) は 0 始まりの順位整数 "
                    f"(0=無効、Hy4-flash 推奨は 8) で指定してください (現在値: {sval})。"
                    "スコア加算の小数は --route-prior です"
                )
            raise ValueError(f"{flag} ({label}) は整数で指定してください (現在値: {sval})")
    elif ftype == "float":
        try:
            v = float(sval)
        except ValueError as e:
            raise ValueError(f"{flag} ({label}) は数値で指定してください (現在値: {sval})") from e
        if not math.isfinite(v):
            raise ValueError(f"{flag} ({label}) は数値で指定してください (現在値: {sval})")


def render_argv(backend: dict[str, Any], profile: dict[str, Any], *, python: str,
                binary: str, root: Path) -> list[str]:
    """バックエンド + プロファイルから最終 argv を組み立てる。"""
    values: dict[str, Any] = profile.get("values") or {}
    on = profile.get("on")
    if not isinstance(on, dict):
        on = None
    # 起動 JSON 主体モード (launch_json バックエンド + values.config): エンジン引数は
    # JSON が正で、フォームはユーザー最小パラメータ (port / api_key) の上書きだけ担う
    launch = load_launch_json(root, profile) if backend.get("launch_json") else None
    if launch is not None:
        # JSON が正: python / argv / env すべて JSON を優先する。これにより
        # standalone (python -m freetoken.serve_spec <json>) と起動が一致し、
        # キャリブレーション勝者の env も start 実プロセスへ効くようになる。
        py = str(launch.get("python") or "").strip() or python
        argv = [py, *[str(a) for a in launch["argv"]]]
        for key, flag in (("port", "--port"), ("api_key", "--api-key")):
            v = str(values.get(key) or "").strip()
            if v:
                argv = replace_arg(argv, flag, v)
        # 最大出力トークンは port/api_key と同じ「フォームが上書きするユーザー項目」。
        # 起動 JSON 主体でもセットアップ/プロファイルの値を反映する (送信 OFF か空なら
        # JSON/エンジン既定に譲る)。JSON に無ければ replace_arg が末尾に追加する。
        mot = str(values.get("max_output_tokens") or "").strip()
        if mot and (on is None or bool(on.get("max_output_tokens", True))):
            argv = replace_arg(argv, "--max-output-tokens", mot)
        merged = {str(k): str(v) for k, v in (launch.get("env") or {}).items()}
        merged.update({str(k): str(v) for k, v in (profile.get("env") or {}).items()})
        if merged:
            profile["_resolved_env"] = merged
    else:
        command = (profile.get("command") or "").strip() or backend["default_command"]
        resolved = resolve_command_tokens(root, command, python=python, binary=binary,
                                          values=values)
        if backend.get("binaries") and not binary:
            name = backend["binaries"][0]
            mod = backend.get("module_path", "")
            raise ValueError(f"{name} が見つかりません。バックエンド設定でパスを指定するか、"
                             f"{mod} をビルドしてください")
        if not resolved.strip():
            raise ValueError("起動コマンドが空です")
        argv = shlex.split(resolved)
        # Basalt の設定 JSON (--config) があるときは models / engine 側の値は JSON が正。
        # --model などモデル項目を CLI でも送ると basalt serve ラッパが --model の
        # ファイル実在チェックで止まり、JSON の models と二重指定にもなるため送らない
        cfg_active = (backend.get("id") == "basalt"
                      and bool(str(values.get("config") or "").strip())
                      and (on is None or bool(on.get("config", True))))
        # PLE 表を持つ家系は ram 固定 (direct を選ばせない)。表 + 余白が RAM に載る箱だけ —
        # 載らない箱で ram を渡すと起動時の確保で落ちるため、従来どおりフォームの値に任せる。
        # --config 主体でも CLI のエンジン語が後勝ちになる (serve/config.py parse_settings:
        # command line > config file) ので、JSON の値にも同じ蓋が効く。
        ple_forced = (backend.get("id") == "basalt"
                      and basalt_ple_forced(str(values.get("model") or "")))
        if backend.get("id") == "basalt":
            # 旧キー / 旧形式の値 (parallel、真偽値の kv_pool 等) を現行の形へ (config 生成と同じ規則)
            values = basalt_legacy_values(values)
        bs_single_seq = (backend.get("id") == "basalt"
                         and basalt_single_sequence(str(values.get("model") or "")))
        for field in ([] if profile.get("custom_only") else backend.get("fields", [])):
            key = field["key"]
            if key == "ple_io" and backend.get("id") == "basalt" and ple_forced:
                argv += ["--ple-io", "ram"]
                continue
            if cfg_active and key in _BASALT_CONFIG_DRIVEN_SKIP:
                continue
            if bs_single_seq and key in ("max_running", "kv_pool"):
                continue
            # --ple-io / --stall-seconds は serve の argparse には無いが、serve は未知の
            # CLI 語をそのままエンジンへ渡す (serve/config.py split_engine_extras →
            # engine words)。--config を使わない運用 (編集画面で JSON を解除した状態) でも
            # CLI から届く。黙って捨てると PLE 配置がエンジン既定 (direct = 4 KiB ランダム
            # SSD 読み) に戻り、--ple-inflight 256 本で長プロンプトが SSD 待ちになる —
            # 2026-12-12 の Qwen4-35B-A3B stall (layer 1 / 60 s) はこれで起きた。
            # 2026-12-07 に「unrecognized で exit 2」と記録した挙動は 0.7.1 の serve では
            # 再現せず、`--ple-io ram --stall-seconds 300` は engine words になる (実測・
            # tests/test_basalt_backend.py::test_engine_flags_on_cli_reach_engine_words)。
            # ただし serve は「engine flags need --model」で拒否するので、モデルの無い
            # プロファイル (mock) では従来どおり送らない。
            if (backend.get("id") == "basalt" and not cfg_active
                    and key in _BASALT_ENGINE_KEYS
                    and not str(values.get("model") or "").strip()):
                continue
            # 送信 ON/OFF: on dict が明示されたプロファイルのみ尊重 (無い=旧来動作=値があれば送信)
            if on is not None and field["type"] != "bool" and not field.get("required"):
                if (backend.get("id") == "llm-server" and key == "kv"
                        and key not in on and "kv_cache_dtype" in on):
                    if not bool(on.get("kv_cache_dtype", field.get("default_on", True))):
                        continue
                elif not bool(on.get(key, field.get("default_on", True))):
                    continue
            val = values.get(key)
            from_legacy_kv = False
            if backend.get("id") == "llm-server" and key == "kv" and not str(val or "").strip():
                val = values.get("kv_cache_dtype")
                from_legacy_kv = val is not None
            if val is None:
                continue
            sval = str(val).strip()
            if backend.get("id") == "llm-server" and key == "kv" and sval:
                sval = _normalize_llm_server_kv(sval, legacy=from_legacy_kv)
            if field["type"] == "bool":
                if sval.lower() in TRUTHY:
                    argv.append(field["flag"])
            else:
                if sval and field["flag"]:
                    if backend.get("id") == "llm-server":
                        _validate_llm_server_scalar(field, sval)
                    argv += [field["flag"], sval]
        # FreeToken fork: 1人あたり ctx が trained 超えなら YaRN で rope を伸ばす
        # (--num-tokens は KV 総量だけで、エンジンの 1 リクエスト上限は rope テーブル)。
        # --hf-overrides はフォーム項目に出さずここで導出する (起動 JSON に焼き込まれ、
        # JSON 主体モードでは JSON が正なので上の分岐は触らない)。
        if (backend.get("id") == "freetoken-fork" and not profile.get("custom_only")
                and (on is None or bool(on.get("hf_overrides", True)))):
            ho = freetoken_yarn_override(values, root) or str(values.get("hf_overrides") or "").strip()
            if ho:
                argv = replace_arg(argv, "--hf-overrides", ho)
    extra = (profile.get("extra_args") or "").strip()
    if extra:
        try:
            argv += shlex.split(extra, posix=sys.platform != "win32")
        except ValueError as e:
            raise ValueError(f"追加引数の解析に失敗しました: {e}")

    # カーネル最適化の環境変数を設定
    kernel_opt = str(values.get("kernel_optimization", "")).strip()
    env = profile.get("env") or {}
    if launch is not None:
        # JSON の env が校正済みの正、profile.env はユーザーの一時上書き (LATENCY 等)
        env = {**{str(k): str(v) for k, v in (launch.get("env") or {}).items()}, **env}
    if kernel_opt == "fp8_decode_linear":
        env = {**env, "FREETOKEN_FP8_DECODE_LINEAR": "1"}
    elif kernel_opt == "none":
        env = {k: v for k, v in env.items() if k != "FREETOKEN_FP8_DECODE_LINEAR"}
    # 更新されたenvをprofileに反映 (呼び出し側で使う)
    profile["_resolved_env"] = env

    return argv


def port_from_argv(argv: list[str]) -> int | None:
    """レンダリング済み argv から --port / -p の値を取り出す。"""
    for i, tok in enumerate(argv):
        if tok in ("--port", "-p", "--api-port") and i + 1 < len(argv):
            try:
                return int(argv[i + 1])
            except ValueError:
                return None
        if tok.startswith("--port="):
            try:
                return int(tok.split("=", 1)[1])
            except ValueError:
                return None
    return None


def resolve_port(backend: dict[str, Any], profile: dict[str, Any], argv: list[str]) -> int | None:
    """ポート確定の優先順位: プロファイル values.port > 組み立て済み argv > バックエンド既定。"""
    v = str((profile.get("values") or {}).get("port", "")).strip()
    if v.isdigit():
        return int(v)
    p = port_from_argv(argv)
    if p:
        return p
    d = str(backend.get("default_port", "")).strip()
    return int(d) if d.isdigit() else None


def api_key_from_argv(argv: list[str]) -> str:
    """レンダリング済み argv から --api-key の値を取り出す (Bearer 認証用)。

    --api-key <key> / --api-key=<key> の両形式に対応し、カンマ区切りで複数
    指定されている場合は最初の 1 つを返す。キー無し (未設定) は空文字。
    launcher 内蔵のプレイグラウンド / ベンチマーク / ヘルスプローブが
    Bearer 認証を要求するバックエンドへ中継する際に使う。"""
    for i, tok in enumerate(argv):
        if tok == "--api-key" and i + 1 < len(argv):
            val = argv[i + 1]
        elif tok.startswith("--api-key="):
            val = tok.split("=", 1)[1]
        else:
            continue
        return val.split(",", 1)[0].strip()
    return ""
