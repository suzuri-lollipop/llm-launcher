"""UI からのインストール / モデルダウンロード: シェルを介さずセットアップを完結させる。

背景:
  FreeToken 系の導入は従来ターミナルが入口だった (fork の clone -> .venv -> uv pip install
  -e ".[accel]"、または module/fork/freetoken/setup.sh)。モデルも HF CLI か Python で
  ダウンロードする必要があった。このモジュールは両方を launcher 内の 1 ボタンにする:

    - install  : clone / .venv 作成 / uv pip install を argv リストで direct exec する
                 (shell=True は使わない — 起動コマンドにシェルを挟まないため)。
                 uv は find_uv() が PATH + LLM_LAUNCHER_UV + 既定インストール先から
                 絶対パスで解決する (デスクトップ / systemd 起動で PATH が短くても pip に落ちない)。
                 setup.sh と同じ条件式を here に持つのではなくここで再実装している:
                 動作中の .venv は絶対に消さない、pip の無い .venv は「インストールが
                 本当に必要で uv が無いときだけ」作り直す (setup.sh と同じ順序)。
                 git / uv / pip の子プロセスには HTTP(S)_PROXY 等のプロキシを環境変数から
                 両形 (大小文字) に揃えて引き渡す (install_env)。どのプロキシが効いているか
                 ジョブログ先頭に伏せ字付きで印字する (proxy_log_line)
    - download : huggingface_hub.snapshot_download をスレッドで実行し、tqdm フックで
                 受信箱数を UI に返す。キャッシュは既定の HF_HUB_CACHE に置くので
                 /api/hf-models のスキャンがそのまま拾う (成功後に app.py がキャッシュ失効)

  実行は 1 件ずつ (インストールとダウンロードを同時に走らせても帯域と disk を奪い合う
  だけ)。キャンセルは install がプロセスグループへ SIGTERM (猶予後 SIGKILL)、download
  は transfer ループの cooperative cancel。履歴は data/installs.json に残す。
  (calibrate.CalibrationManager と同じ fire-and-forget + poll の形)
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import venv as venv_mod
from pathlib import Path
from typing import Any, Callable

from .backends import BACKENDS, fork_dir, fork_model_root
from . import maya_setup, strata_setup
from .store import JsonStore, new_id, now

# ログはデータベース (installs.json) に保持する。インストール実行では行が増えるので
# 直近 LOG_TAIL 行だけ残す (calibrate / bench と同じ)。
LOG_TAIL = 400
# \r で同じ行を上書きする進捗出力 (uv / hf のダウンロードバー) を取り込む間隔。
# 大きいと UI の進捗が鈍くなり、小さいとログが膨らむ。
PROGRESS_MIN_INTERVAL = 1.0

# UI からインストールできるバックエンド。
# requirements / cmake / engine_bin を持つ spec は FreeToken 系と打って変わって
# 「pip のパッケージ化が無い + ネイティブビルド込み」の形 (Basalt) に対応する。
# strata / maya は純正 setup.sh / setup.py (maya.sh / maya.py) が対話インストーラなので、
# ① は家系に依存しない機械部分だけを薄い driver で UI に乗せる (同じ手法):
#   strata: .venv + 純正 pip_install(runtime_packages()) (strata_tools.py)。
#           エンジン受信 / ビルド + モデル選択・ダウンロード・strata-<model>.json 生成は
#           ② が純正 setup.py を --yes --no-start で走らせる (start_strata_model)。
#   maya:   .venv + 純正 tools_step = PY_PACKAGES + llama.cpp ソース (maya_tools.py)。
#           エンジンビルド (家系別) + モデル選択・ダウンロード・maya-<model>.json 生成は
#           ② が純正 maya.py を --yes --no-start --download-model で走らせる (start_maya_model)。
# 完了判定は serve.server の実 import + 導入の stamp (check_files)。パッケージのパスや
# エンジンの置き場は純正が知るので、upstream のレイアウト変更 (Strata 0.2.16 の terminal/
# 移行など) は driver の setup_dir 解決 + 純正関数で吸収する。手動の ./setup.sh / ./maya.sh
# も従来どおり使える。
INSTALL_SPECS: dict[str, dict[str, Any]] = {
    "freetoken-fork": {
        "clone": "https://github.com/suzuri-lollipop/FreeToken",
        # refs が UI のブランチ選択に出る一覧、ref が未指定時の既定 (安定版)。
        # clone 済みの clone は選択ブランチへ fetch + checkout で寄せる (branch ステップ)。
        "ref": "suzuri/product",
        "refs": [
            {"ref": "suzuri/develop", "label": "開発版"},
            {"ref": "suzuri/product", "label": "安定版"},
        ],
        # fork 専用タグの目印: セットアップ時にリモートから取得して選択一覧に足す。
        # prefix は公式タグ (v0.2.2 等) との識別のためだけに存在し、表示 (label) は
        # prefix を外した名前 (suzuri-v1.0.1 → v1.0.1)。git へ渡す ref は完全名のまま。
        "tag_prefix": "suzuri-",
        "fork_name": "freetoken",        # module/fork/ 下の実ディレクトリ (大小文字無視)
        "module_path": "module/fork/freetoken",
        "check": "freetoken",
        "extras": "accel",               # flashinfer + sglang-kernel 込み (README 準拠)
    },
    "freetoken": {
        "clone": "https://github.com/FlashML-org/FreeToken",
        "ref": "",                       # 上流の既定ブランチ
        "refs": [],                      # 上流はブランチ選択を出さない
        "fork_name": "",
        "module_path": "module/freetoken",
        "check": "freetoken",
        "extras": "accel",
    },
    # Basalt (Strata 系フォーク / Blackwell 向け MoE エンジン): pip パッケージでは無い
    # (v0.8+ は pyproject.toml があるが [tool.uv] package = false の依存宣言だけ) ので
    # uv sync --locked (uv.lock のピンどおり) で .venv を作り、cmake でネイティブエンジン
    # (bin/basalt) をビルドする。uv が無いときは pyproject の dependencies を pip で直接入れる。
    # v0.7 以前 (requirements.txt のみ) の checkout では従来どおり -r requirements.txt。
    # submodule なので clone 済み (git submodule update --init) なら clone step はスキップされ、
    # .venv → install → cmake → verify だけ走る。
    "basalt": {
        "clone": "https://github.com/jesdga95/basalt",
        "ref": "",
        "refs": [],
        "fork_name": "",
        "module_path": "module/basalt",
        "check": "serve.server",         # submodule を cwd にした実 import (Strata と同じ)
        "extras": "",                    # -e . は使わない (package = false)
        "uv_sync": True,                 # pyproject.toml + uv.lock があれば uv sync --locked --inexact
        "requirements": "requirements.txt",   # v0.7 以前の checkout 用フォールバック
        "cmake": True,                   # cmake configure + build の 2 step を install 後に挟む
        "engine_bin": "bin/basalt",      # ビルド成果物。precheck / verify はこれも要求する
        # インストール完了時に置く雛形 (既にあれば触らない)。手動起動の既定パスでもある
        "config_seed": {
            "file": "basalt_config.json",
            "doc": {
                "version": 2,
                "models": [{"model": "models/Qwen3.8-FN-NVFP4-DQ6_K.basalt",
                            "gpu": "0", "kv": "int8"}],
                "engine": {"resident-experts": True},
                "server": {"host": "0.0.0.0", "port": 8080},
            },
            "note": "モデル pack のダウンロード後に model / gpu / kv を環境に合わせてください",
        },
    },
    # Strata (https://github.com/Niko1221/Strata): Maya と同じ手法 — ① は家系に依存しない
    # 機械部分だけ: clone (submodule 取得済みならスキップ) → .venv → tools step が薄い
    # driver (strata_tools.py) から純正 setup.py の pip_install(runtime_packages()) を呼んで
    # Python パッケージを入れる (stamp .venv/.strata-pip.json 管理は純正そのまま) → verify
    # (serve.server import + stamp 実在)。**エンジンは ① ではやらない** — ② のモデル構成
    # (純正 setup.py --yes --no-start) が engine_step で既製受信 / ローカルビルド / CUDA
    # ホイールを純正どおり行う (Maya の家系別エンジンビルドが ② なのと同じ立場)。
    # requirements.txt のパスやエンジンの置き場は launcher が持たない — 0.2.16 の
    # terminal/ レイアウト移行のような upstream の内部変更は純正側が吸収する。
    # 純正 pip_install は `.venv/bin/python -m pip` を前提にするため .venv は uv ではなく
    # 標準 venv+pip で作る (venv_pip)。0.2.16+ は setup.py / serve / .venv が terminal/
    # 配下 (strata_setup.setup_dir が解決。旧 clone / fork はリポジトリ直下)。
    "strata": {
        "clone": "https://github.com/Niko1221/Strata",
        "ref": "",
        "refs": [],
        "fork_name": "",
        "module_path": "module/strata",
        "check": "serve.server",         # submodule (setup_dir) を cwd にした実 import (検出と同じ)
        "extras": "",
        "requirements": "",              # パッケージは純正 pip step が入れる (requirements パスは純正が知る)
        "venv_pip": True,                # 標準 venv+pip (upstream setup.py が -m pip を使う)
        "tools_step": True,              # strata_tools.py で純正 pip_install(runtime_packages())
        "tools_driver": "strata_tools.py",
        "tools_label": "依存パッケージを導入 (公式セットアップ経由)",
        "check_files": [".venv/.strata-pip.json"],   # 導入の stamp (import だけだと依存未導入でも通る)
    },
    # Project Maya (https://github.com/mw00/project-maya): サブモジュール。純正 maya.sh と
    # 同じ標準 venv+pip で .venv を作り (maya.py / setup.py の pip_install が -m pip を前提)、
    # tools step が薄い driver (maya_tools.py) から純正 tools_step() を呼んで PY_PACKAGES +
    # llama.cpp ソース (pinned commit) を入れる。requirements.txt / pyproject は無い
    # (setup.py はパッケージングでなくインストーラ補助) ので -e . / -r は使わない。
    # エンジン (build/maya / maya-ds4 / maya-mm3 / maya-hy4 / maya-ik2) は家系ごとに異なるため
    # ① ではビルドせず、② のモデル構成 (maya.py --yes --no-start --download-model) が
    # 純正どおりビルドする。
    # precheck / verify は serve.server import + 導入の stamp (.venv/.strata-pip.json) +
    # llama.cpp ソースの実在を要求する (import だけだと依存未導入でも通ってしまう)。
    "maya": {
        "clone": "https://github.com/mw00/project-maya",
        "ref": "",
        "refs": [],
        "fork_name": "",
        "module_path": "module/maya",
        "check": "serve.server",         # submodule を cwd にした実 import (検出と同じ)
        "extras": "",
        "requirements": "",
        "venv_pip": True,                # 標準 venv+pip (maya.sh / 純正 pip_install と同じ)
        "tools_step": True,              # maya_tools.py で純正 tools_step (pip + llama.cpp)
        "tools_driver": "maya_tools.py",
        "tools_label": "依存と llama.cpp ソースを導入",
        "check_files": [".venv/.strata-pip.json",
                        "third_party/llama.cpp/ggml/CMakeLists.txt"],
    },
    # llm-server (https://github.com/suzuri-lollipop/llm-server): Rust Core + C/CUDA Kernels の
    # 単一バイナリサーバー。Python .venv は不要で、cargo build --release -p server [--features cuda]
    # で target/release/llm-server をビルドする (nvcc が見つかれば --features cuda を自動付与)。
    "llm-server": {
        "clone": "https://github.com/suzuri-lollipop/llm-server",
        "ref": "",
        "refs": [],
        "fork_name": "",
        "module_path": "module/llm-server",
        "check": "",
        "extras": "",
        "cargo": True,
        "engine_bin": "target/release/llm-server",
    },
}

_EXTRAS_RE = re.compile(r"^[A-Za-z0-9._-]+(,[A-Za-z0-9._-]+)*$")
_MODULE_RE = re.compile(r"^[a-z_][a-z0-9_.]*$")
_REPO_RE = re.compile(r"^[^/\s][^\s]{0,199}$")
_REVISION_RE = re.compile(r"^[A-Za-z0-9._\-/]{1,100}$")
# ブランチ名の実在性は一覧 (refs) でしかねず、こちらは argv に渡して良い形かの防具
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,99}$")


class InstallError(Exception):
    pass


class ActiveJobError(InstallError):
    """既にほかのジョブが実行中 (app.py は 409 にマップする)。"""


class _Cancelled(Exception):
    pass


def _module_rel(root: Path, spec: dict[str, Any]) -> str:
    """モジュールの相対パスを実在ディレクトリ基準で決める (fork_dir と同じ大小文字規則)。"""
    if spec["fork_name"]:
        return fork_dir(root, spec["fork_name"]) or spec["module_path"]
    return spec["module_path"]


# uv 本体の実在する場所。launcher をデスクトップ / systemd 経由で起動すると PATH が
# 最小限になり、uv が入っていても shutil.which だけだと見つけてもらえない
# (→ 黙って pip + python venv に落ちる)。公式インストーラ / cargo / Homebrew の
# 既定先まで見る。LLM_LAUNCHER_UV で実行ファイルを明示もできる。
_UV_FALLBACK_DIRS = ("~/.local/bin", "~/.cargo/bin", "/usr/local/bin", "/opt/homebrew/bin")


def _uv_candidates() -> list[Path]:
    """PATH 之外に探す uv の候補パス (テストから差し替え可)。"""
    return [Path(d).expanduser() / "uv" for d in _UV_FALLBACK_DIRS]


def pyproject_dependencies(path: Path) -> list[str]:
    """pyproject.toml の [project].dependencies (読めなければ空)。

    Basalt v0.8+ は package = false の依存宣言だけを持つ pyproject なので、uv の無い環境では
    この一覧を pip へ直接渡す (-e . はビルドできない)。
    """
    try:
        import tomllib
        with open(path, "rb") as fh:
            deps = (tomllib.load(fh).get("project") or {}).get("dependencies") or []
    except (OSError, ValueError, ImportError):
        return []
    return [str(d).strip() for d in deps if str(d).strip()]


def uv_sync_label(root: Path, spec: dict[str, Any]) -> str:
    """uv_sync spec (Basalt v0.8+) の install step の表示名。対象外 (旧 checkout 等) は ""。

    start_install の分岐 (pyproject.toml + uv.lock が在るか / uv が在るか) と同じ判定で、
    セットアップタブのプレビューと実行が食い違わないようにする。
    """
    if not spec.get("uv_sync"):
        return ""
    work = root / str(spec.get("module_path") or "")
    if not ((work / "pyproject.toml").is_file() and (work / "uv.lock").is_file()):
        return ""
    return "uv sync --locked" if find_uv() else "pip install (pyproject.toml の dependencies)"


def find_uv() -> str:
    """uv 実行ファイルの絶対パス (見つからなければ "")。返り値は argv[0] にそのまま使う。

    LLM_LAUNCHER_UV の明示指定が最優先 (無効な値は uv 実行時に「コマンドが見つかり
    ません」でジョブログへ出る)。次点で PATH、その次に公式インストーラの既定先。
    """
    cfg = (os.environ.get("LLM_LAUNCHER_UV") or "").strip()
    if cfg:
        return str(Path(cfg).expanduser())
    found = shutil.which("uv")
    if found:
        return found
    for cand in _uv_candidates():
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return ""


# CUDA ツールキット (nvcc) の実在する場所。uv と同じ問題で、systemd / デスクトップ起動の
# launcher には /usr/local/cuda/bin が PATH に無いことが多く、cmake の CUDA コンパイラ
# 検出は PATH 依存 ("No CMAKE_CUDA_COMPILER could be found.")。見つけたパスは
# CMAKE_CUDA_COMPILER として明示的に渡す (PATH を汚さず、どの nvcc を使うかも決まる)。
_CUDA_FALLBACK_DIRS = ("/usr/local/cuda", "/opt/cuda", "/usr/lib/nvidia-cuda-toolkit", "/usr/local/cuda-13.3", "/usr/local/cuda-13.2")


def _nvcc_candidates() -> list[Path]:
    """nvcc を探す候補 (テストから差し替え可)。CUDACXX / CUDA_HOME の明示指定が最優先。"""
    out: list[Path] = []
    cudacxx = (os.environ.get("CUDACXX") or "").strip()
    if cudacxx:
        p = Path(cudacxx).expanduser()
        out.append(p if p.name == "nvcc" else p / "bin" / "nvcc")
    for var in ("CUDA_HOME", "CUDA_PATH"):
        base = (os.environ.get(var) or "").strip()
        if base:
            out.append(Path(base).expanduser() / "bin" / "nvcc")
    found = shutil.which("nvcc")
    if found:
        out.append(Path(found))
    out += [Path(d).expanduser() / "bin" / "nvcc" for d in _CUDA_FALLBACK_DIRS]
    try:
        # /usr/local/cuda-<ver>/bin/nvcc (新しい版を先に)
        for p in sorted(Path("/usr/local").glob("cuda-*/bin/nvcc"), reverse=True):
            out.append(p)
    except OSError:
        pass
    return out


def find_nvcc() -> str:
    """CUDA の nvcc の絶対パス (見つからなければ "")。"""
    for cand in _nvcc_candidates():
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return ""


def _format_cuda_arch(cap: str) -> str:
    """Compute Capability 文字列 ('8.6', '12.0' 等) を nvcc gencode 指定へ変換する。"""
    s = (cap or "").strip()
    if "." not in s:
        return ""
    maj_s, min_s = s.split(".", 1)
    if not (maj_s.isdigit() and min_s.isdigit()):
        return ""
    maj, mn = int(maj_s), int(min_s)
    if maj < 7:
        return ""
    # Hopper (9.0) / Blackwell (10.0, 12.0) は TMA / FP4 命令のため `a` サフィックスを付与
    suffix = "a" if (maj, mn) in ((9, 0), (10, 0), (12, 0)) else ""
    code = f"{maj}{mn}{suffix}"
    return f"compute_{maj}{mn},code=sm_{code}"


def detect_cuda_arches() -> str:
    """ローカル NVIDIA GPU の Compute Capability を nvidia-smi で検出し、
    llm-server の `LK_CUDA_ARCHES` 形式 (セミコロン区切り) で返す。
    検出できない環境では空文字を返し、build.rs の既定フォールバックへ委ねる。"""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return ""
    try:
        res = subprocess.run(
            [smi, "--query-gpu=compute_cap", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except OSError:
        return ""
    if res.returncode != 0:
        return ""
    arches: list[str] = []
    for line in (res.stdout or "").splitlines():
        arch = _format_cuda_arch(line)
        if arch and arch not in arches:
            arches.append(arch)
    return ";".join(arches)


_CARGO_FALLBACK_DIRS = ("~/.cargo/bin", "/usr/local/bin", "/usr/bin")


def _cargo_candidates() -> list[Path]:
    """cargo 実行ファイルの候補パス (テストから差し替え可)。"""
    out: list[Path] = []
    for var in ("LLM_LAUNCHER_CARGO", "CARGO"):
        cfg = (os.environ.get(var) or "").strip()
        if cfg:
            out.append(Path(cfg).expanduser())
    found = shutil.which("cargo")
    if found:
        out.append(Path(found))
    out += [Path(d).expanduser() / "cargo" for d in _CARGO_FALLBACK_DIRS]
    return out


def find_cargo() -> str:
    """Rust の cargo の絶対パス (見つからなければ "")。"""
    for cand in _cargo_candidates():
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return ""


def install_tool() -> str:
    """依存インストールに使うツール表示 (既定は uv pip、uv が本当に無い環境だけ venv の pip)。

    UI の手順名 / プレビューと実際の argv を同じ判定から出す (表示と実行がズレると
    「pip install と書いてあるのに uv が走った」になるため、この 1 箇所だけが正)。
    """
    return "uv" if find_uv() else "pip"


# プロキシ設定は環境変数から取る (HTTP_PROXY / HTTPS_PROXY / ALL_PROXY / NO_PROXY)。
# uv / pip (requests) / git の読み方は大小文字で微妙に違うので、どちらで定義されていても
# 両方の形に揃えて子プロセスへ引き渡す。セットアップでは何が効いているか分からなければ
# 「使えているか分からない」のままなので、ジョブログ先頭に伏せ字付きで印字する。
_PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "no_proxy")


def proxy_from_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """環境変数に在るプロキシ設定を小文字鍵の正規形で返す (空値は除外)。"""
    env = os.environ if environ is None else environ
    out: dict[str, str] = {}
    for key, val in env.items():
        low = key.lower()
        if low in _PROXY_VARS and val and val.strip():
            out.setdefault(low, val.strip())
    return out


def _mask_proxy_val(val: str) -> str:
    """ログに user:password を流さない (認証付きプロキシ URL を伏せ字にする)。"""
    return re.sub(r"://([^/@:]+):([^@/]+)@", r"://\1:****@", val)


def proxy_log_line() -> str:
    prox = proxy_from_env()
    if not prox:
        return ("プロキシ: 環境変数 (HTTP_PROXY / HTTPS_PROXY / ALL_PROXY) は未設定 — "
                "ダイレクト接続になります (~/.bashrc 等に export があれば launcher 起動時に"
                "補完します。変更後は launcher の再起動が必要です)")
    from . import shellenv
    fb = sorted(k for k in prox if k in shellenv.applied_keys())
    src = "環境変数から使用" + (f" ({', '.join(k.upper() for k in fb)} は ~/.bashrc 等から補完)"
                               if fb else "")
    return ("プロキシ: " + src + " — "
            + ", ".join(f"{k.upper()}={_mask_proxy_val(v)}" for k, v in sorted(prox.items())))


def install_env(*, environ: dict[str, str] | None = None,
                extra_bins: list[str] | None = None) -> dict[str, str]:
    """git / uv venv / uv pip / cargo へ渡す環境: 現環境 + プロキシの大文字小文字対 + pip 静穏化。"""
    env = dict(os.environ if environ is None else environ)
    for low, val in proxy_from_env(env).items():
        env[low] = val
        env[low.upper()] = val
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    # nvcc のディレクトリを PATH に足す (BASALT の cmake だけでなく、エンジンビルドが
    # 呼ぶ cicc / ptxas 等も同じ bin にある)。既に PATH にある環境は触らない。
    nvcc = find_nvcc()
    add_dirs = [str(Path(nvcc).parent)] if nvcc else []
    for d in (extra_bins or []):
        if d:
            add_dirs.append(d)
    if add_dirs:
        parts = [p for p in (env.get("PATH") or "").split(os.pathsep) if p]
        for bin_dir in add_dirs:
            if bin_dir not in parts:
                parts.append(bin_dir)
        env["PATH"] = os.pathsep.join(parts)
    return env


# ---- fork 専用タグ (tag_prefix で始まるタグ) の取得とキャッシュ ----
# セットアップ画面の描画 / ポーリングごとに ls-remote を撃たないための TTL キャッシュ。
# キーは clone URL (spec ごとではない — 同じリモートを指す spec は一覧を共有する)。
TAG_TTL = 600.0        # 一覧の鮮度 (秒)。切れたら次の取得時に 1 回だけ取り直す
TAG_TIMEOUT = 15.0     # ls-remote のネットワークタイムアウト (秒)
_TAG_CACHE: dict[str, dict[str, Any]] = {}   # clone URL → {"ts": float, "tags": [完全名]}


def _version_key(name: str) -> tuple:
    """タグ名の自然順キー (v1.0.10 > v1.0.2。数字部分は数値として比較する)。"""
    return tuple((0, int(p)) if p.isdigit() else (1, p.lower())
                 for p in re.split(r"(\d+)", name) if p)


def fetch_tags(url: str, prefix: str, *, timeout: float = TAG_TIMEOUT) -> list[str]:
    """git ls-remote --tags から prefix で始まるタグの完全名を新しい順に返す。

    公式タグ (v0.2.2 等) や nightly は prefix が違うので自然に除外される。
    annotated tag の peeled 行 (^{}) は飛ばす。git が無い / ネットワーク失敗は []
    (選択一覧はブランチだけにフォールバックするだけで致命ではない)。
    名前は _REF_RE で形式検査してから返す (git の argv に入るため)。
    """
    try:
        r = subprocess.run(["git", "ls-remote", "--tags", url],
                           capture_output=True, text=True, timeout=timeout,
                           env=install_env())
    except (OSError, subprocess.SubprocessError):
        return []
    if r.returncode != 0:
        return []
    names: set[str] = set()
    for line in (r.stdout or "").splitlines():
        sha, _, ref = line.partition("\t")
        ref = ref.strip()
        if not sha.strip() or not ref.startswith("refs/tags/") or ref.endswith("^{}"):
            continue
        name = ref[len("refs/tags/"):]
        if name.startswith(prefix) and _REF_RE.match(name) and ".." not in name:
            names.add(name)
    return sorted(names, key=_version_key, reverse=True)


def fork_tags(spec: dict[str, Any], *, force: bool = False) -> list[str]:
    """spec の tag_prefix 付きタグ一覧 (TTL キャッシュ付き・ブロッキング)。

    API / start_install からは asyncio.to_thread 経由で呼ぶこと (ネットワークを
    イベントループで待たない)。取得失敗時は前回の一覧を保持する — 一時的な
    ネットワーク断で選択一覧が消えない。失敗でも ts は更新して打ち直しの連打を防ぐ。
    """
    prefix = str(spec.get("tag_prefix") or "")
    if not prefix:
        return []
    url = str(spec.get("clone") or "")
    ent = _TAG_CACHE.get(url)
    if ent and not force and time.time() - ent["ts"] < TAG_TTL:
        return list(ent["tags"])
    tags = fetch_tags(url, prefix)
    if not tags and ent:
        tags = list(ent["tags"])
    _TAG_CACHE[url] = {"ts": time.time(), "tags": tags}
    return tags


def cached_tags(spec: dict[str, Any]) -> list[str]:
    """ネットワークを叩かずにキャッシュだけ読む (allowed_refs / 一覧描画用)。"""
    if not spec.get("tag_prefix"):
        return []
    ent = _TAG_CACHE.get(str(spec.get("clone") or ""))
    return list(ent["tags"]) if ent else []


def is_tag_ref(spec: dict[str, Any], ref: str) -> bool:
    """この spec にとって ref が fork 専用タグか (ブランチと git 操作を分けるため)。"""
    prefix = str(spec.get("tag_prefix") or "")
    return bool(prefix) and bool(ref) and ref.startswith(prefix)


def allowed_refs(spec: dict[str, Any]) -> list[str]:
    """このバックエンドで選べるブランチ / タグ (UI の選択一覧 = サーバー側の許容一覧)。

    タグは取得済みキャッシュから足す (ネットワークは叩かない — 温めは API 側)。
    """
    refs = [str(r.get("ref") or "").strip() for r in (spec.get("refs") or [])]
    refs = [r for r in refs if r]
    if not refs:
        default = str(spec.get("ref") or "").strip()
        refs = [default] if default else []
    return refs + [t for t in cached_tags(spec) if t not in refs]


def resolve_ref(spec: dict[str, Any], ref: str) -> str:
    """UI が選んだブランチ / タグを既定値込みで決め、一覧に無い名前を弾く。

    名前は git の argv へ入る (先頭 `-` や `..` は引数注入 / パストラバーサルの元) ので、
    形式的な検査に加えて allowed_refs (spec 側のホワイトリスト) を通った名前だけを渡す。
    """
    want = (ref or "").strip() or str(spec.get("ref") or "").strip()
    if not want:
        return ""
    if want not in allowed_refs(spec):
        raise InstallError("このバックエンドでインストールできるブランチ / タグではありません: "
                           f"{want} (一覧: {', '.join(allowed_refs(spec)) or 'なし'})")
    if not _REF_RE.match(want) or ".." in want or "//" in want or want.endswith("/"):
        raise InstallError(f"ブランチ / タグ名が不正です: {want}")
    return want


def clone_exists(root: Path, spec: dict[str, Any]) -> bool:
    """module_path に clone があるか (UI の「clone します / 切替えます」表示と needs_clone の正)。"""
    mod = root / _module_rel(root, spec)
    return mod.is_dir() and any(mod.iterdir())


def current_ref(root: Path, spec: dict[str, Any]) -> str:
    """既存 clone が今どこで checkout されているか (UI の既定選択と切替表示用)。

    ブランチ名を返す。タグを選んで入れた clone は detached HEAD なので、
    そのときは HEAD に一致するタグ名 (git describe --exact-match) を返す。
    git が無い / clone が無い / bare でない等均合しないときは "" (= 不明)。
    セットアップタブの描画ごとに走るため、失敗を投げず短時間で返す。
    """
    if not allowed_refs(spec):
        return ""
    mod = root / _module_rel(root, spec)
    if not (mod / ".git").exists():
        return ""
    try:
        r = subprocess.run(["git", "-C", str(mod), "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True, timeout=5)
        head = (r.stdout or "").strip()
        if r.returncode == 0 and head and head != "HEAD":
            return head
        if r.returncode == 0 and head == "HEAD":
            t = subprocess.run(["git", "-C", str(mod), "describe", "--tags",
                                "--exact-match", "HEAD"],
                               capture_output=True, text=True, timeout=5)
            tag = (t.stdout or "").strip()
            if t.returncode == 0 and tag:
                return tag
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def seed_launch_json(module_dir: Path) -> str | None:
    """fork の setup.sh と同一の起動 JSON テンプレート (Strata 方式の standalone 起動の正)。

    ユーザーが編集した JSON を絶対に壊さないよう、存在しないときだけ書く。
    中身は python -m freetoken.serve_spec と launcher の起動 JSON 主体モードが
    同じ形式 (calibrate_lookup spec) で読む。
    """
    path = module_dir / "freetoken-launch.json"
    if path.exists():
        return None
    doc = {
        "python": str(module_dir / ".venv" / "bin" / "python"),
        "argv": ["-m", "freetoken", "--model-path", "/path/to/model", "--port", "1919"],
        "cwd": str(module_dir),
        "env": {},
        "port": 1919,
        "model_name": "",
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return ("起動 JSON テンプレート freetoken-launch.json を作成しました "
            "(--model-path を編集すれば ./setup.sh と profile の起動 JSON パスが同じ構成で起動します)")


def seed_basalt_config(module_dir: Path, spec: dict[str, Any]) -> str | None:
    """Basalt のインストール完了時に basalt_config.json (v2) の雛形を置く。

    ユーザーが編集した JSON を壊さないよう、存在しないときだけ書く。置き場所は
    upstream の Quick start と同じ module/basalt/basalt_config.json なので、
    `cd module/basalt && bin/basalt serve --config basalt_config.json` がそのまま動く。
    プロファイルから作る設定 JSON (data/launch/basalt-<id>.json) とは別物で、
    こちらは手動起動・最初の 1 枚岩用のテンプレート。
    """
    seed = spec.get("config_seed")
    if not seed:
        return None
    path = module_dir / str(seed["file"])
    if path.exists():
        return None
    try:
        path.write_text(json.dumps(seed["doc"], ensure_ascii=False, indent=2) + "\n", "utf-8")
    except OSError as e:  # noqa: BLE001 — 雛形は補助なのでインストール自体は成功させる
        return f"{seed['file']} を作成できませんでした: {e}"
    note = str(seed.get("note") or "")
    return f"{seed['file']} の雛形を作成しました" + (f" ({note})" if note else "")


def record_launch_json_model(root: Path, spec: dict, model_dir: Path) -> str | None:
    """model_data へ落ちたモデルを起動 JSON の --model-path / model_name だけに記入する
    (setup.sh の --model と同じ後始末)。ユーザーが編集した他の鍵は壊さないし、
    JSON が無いときにテンプレを勝手に増やさない (導入済みモジュールのみ)。"""
    module_dir = root / str(spec.get("module_path", ""))
    path = module_dir / "freetoken-launch.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text("utf-8-sig"))
    except (OSError, json.JSONDecodeError) as e:
        return f"起動 JSON を更新できませんでした (モデル記入スキップ): {e}"
    argv = [str(a) for a in (doc.get("argv") or [])]
    idx = next((i for i, a in enumerate(argv) if a in ("--model-path", "--model")), None)
    if idx is not None and idx + 1 < len(argv):
        argv[idx + 1] = str(model_dir)
    elif idx is not None:
        argv.append(str(model_dir))
    else:
        argv += ["--model-path", str(model_dir)]
    doc["argv"] = argv
    doc["model_name"] = model_dir.name.split("--")[-1]
    try:
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "utf-8")
    except OSError as e:
        return f"起動 JSON を書けませんでした (モデル記入スキップ): {e}"
    return f"起動 JSON の --model-path にモデルを記録しました: {model_dir}"


def _uv_version(uv_path: str) -> str:
    """uv --version を1回だけ取ってくる (ジョブログのヘッダ用。取れなくても続行)。"""
    try:
        r = subprocess.run([uv_path, "--version"], capture_output=True, text=True,
                           timeout=10, env=install_env())
        return (r.stdout or "").strip() or (r.stderr or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


class InstallManager:
    """1 件ずつのインストール / ダウンロード実行 + 履歴。"""

    def __init__(self, root: Path, store: JsonStore, manager: Any = None):
        self.root = root
        self.store = store
        self.manager = manager            # ProcessManager (app が渡す。現状は参照のみ)
        self.jobs: dict[str, dict[str, Any]] = {j["id"]: j for j in store.load()}
        self.active_id: str | None = None
        self._tasks: dict[str, asyncio.Task] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._cancel: set[str] = set()
        self._extra: set[asyncio.Task] = set()
        self.on_job_done: Callable[[dict[str, Any]], None] | None = None

    # ------------------------------------------------------------ 再起動時の回復

    def on_startup(self) -> list[str]:
        """launcher 再起動で running のまま残ったジョブを "lost" にする (calibrate と同じ)。"""
        changed = False
        lost: list[str] = []
        for job in self.jobs.values():
            if job.get("status") in ("queued", "running"):
                job["status"] = "lost"
                job["error"] = ("llm-launcher の再起動でインストール / ダウンロードが中断されました。"
                                "実行済み部分をそのまま続けられます (ボタンを押し直してください)")
                job["finished_at"] = job.get("finished_at") or now()
                self._append_log(job, f"中断: {job['error']}")
                changed = True
                lost.append(job["id"])
        self.active_id = None
        if changed:
            self._save()
        return lost

    # ------------------------------------------------------------ 公開状態

    @staticmethod
    def _public(job: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def list_jobs(self) -> list[dict[str, Any]]:
        return [self._public(j) for j in sorted(self.jobs.values(),
                                                key=lambda x: x.get("started_at") or 0)]

    def get(self, jid: str) -> dict[str, Any] | None:
        job = self.jobs.get(jid)
        return self._public(job) if job else None

    def live_log(self, jid: str, cursor: int = 0) -> dict[str, Any]:
        """ジョブのログを cursor 以降で返す。cursor / start / total はすべて
        「切り詰め込みの絶対行番号」 — 前方が切り詰められた分は job["log_base"] に
        入っているので、窓が動いてもクライアントのカーソルは壊れない。
        クライアントは start + len(lines) を次の cursor に送ればよい。"""
        job = self.jobs.get(jid)
        if not job:
            raise KeyError(jid)
        logs = job.get("logs") or []
        base = int(job.get("log_base") or 0)
        local = min(max(int(cursor or 0) - base, 0), len(logs))
        return {"lines": logs[local:], "start": base + local, "total": base + len(logs)}

    def supports(self, backend_id: str) -> bool:
        return backend_id in INSTALL_SPECS

    # ------------------------------------------------------------ 永続化 / ログ

    def _save(self) -> None:
        self.store._cache = [self.jobs[j] for j in sorted(self.jobs, key=lambda x: self.jobs[x]["started_at"])]
        self.store.save()

    def _append_log(self, job: dict[str, Any], line: str) -> None:
        strip = line.rstrip("\r\n")
        if not strip:
            return
        logs = job.setdefault("logs", [])
        logs.append(strip)
        if len(logs) > LOG_TAIL:
            cut = len(logs) - LOG_TAIL
            del logs[:cut]
            # 切り詰めた行数は絶対オフセットとして覚ます (live_log のカーソルは絶対番号)。
            # これが無いとクライアントのカーソルが窓の位置とずれてログが凍る。
            job["log_base"] = int(job.get("log_base") or 0) + cut
        self._save()

    def _new_job(self, kind: str, actor: dict[str, Any] | None, **fields: Any) -> dict[str, Any]:
        job: dict[str, Any] = {
            "id": new_id("ins"),
            "kind": kind,
            "status": "queued",
            "step": "",
            "error": "",
            "started_at": now(),
            "finished_at": None,
            "started_by": (actor or {}).get("id", "") or "",
            "logs": [],
        }
        job.update(fields)
        self.jobs[job["id"]] = job
        self.active_id = job["id"]
        self._save()
        return job

    def _check_free(self) -> None:
        if self.active_id:
            raise ActiveJobError("別のインストール / ダウンロードが実行中です。完了を待つか中断してください")

    # ------------------------------------------------------------ インストール

    async def start_install(self, backend_id: str, *, extras: str | None = None,
                            clean: bool = False, ref: str = "",
                            actor: dict[str, Any] | None = None) -> dict[str, Any]:
        """clone -> .venv -> uv pip install -e を 1 ボタンで実行する (同時に 1 件だけ)。

        ref (ブランチ / fork 専用タグ) は spec["refs"] + 取得済みタグの一覧内だけ通る。
        未 clone 時はその ref を clone し、clone 済み時は選択 ref へ fetch + checkout する
        step を挟む (タグは detached HEAD になる)。
        インストールコマンドは install_tool() が uv / pip を選ぶ (UI の表示と同じ判定)。
        """
        self._check_free()
        spec = INSTALL_SPECS.get(backend_id)
        if not spec:
            raise InstallError(f"{backend_id} は UI インストールに対応していません")
        extras_str = spec["extras"] if extras is None else (extras or "").strip()
        if extras_str and not _EXTRAS_RE.match(extras_str):
            raise InstallError("extras はカンマ区切りの英数字のみです (例: accel)")
        if spec.get("tag_prefix"):
            # タグのホワイトリストを温めてから検証する (通常は API 描画時のキャッシュが効く)。
            # 一覧に無いタグが指定されたときだけ 1 回取り直す — 直前に push されたタグの可能性がある
            await asyncio.to_thread(fork_tags, spec)
            want = (ref or "").strip()
            if is_tag_ref(spec, want) and want not in cached_tags(spec):
                await asyncio.to_thread(fork_tags, spec, force=True)
        branch = resolve_ref(spec, ref)
        is_cargo = bool(spec.get("cargo"))
        check = spec["check"]
        if not is_cargo and not _MODULE_RE.match(check):
            raise InstallError("内部設定エラー: check が不正です")
        module_rel = _module_rel(self.root, spec)
        # root が相対パスだと argv[0] が subprocess の新 cwd 基準で解決されて 127 になる
        module_dir = (self.root / module_rel).resolve()
        module_dir.parent.mkdir(parents=True, exist_ok=True)
        # Strata 0.2.16+: setup.py / serve / .venv / engine は terminal/ 配下。
        # git 操作 (clone / branch) はリポジトリ直下のまま、venv / 依存 / エンジン /
        # verify は setup_dir を cwd にする (engine_bin / requirements の相対パスは
        # この cwd 基準でそのまま効く)。古い clone / fork は直下 = 従来どおり。
        work_dir = strata_setup.setup_dir(module_dir) if backend_id == "strata" else module_dir
        needs_clone = not clone_exists(self.root, spec)

        if needs_clone and not spec["clone"]:
            raise InstallError(f"{module_rel} がありません")
        engine_bin = str(spec.get("engine_bin") or "")
        steps: list[dict[str, Any]] = []
        if needs_clone:
            argv = ["git", "clone", "--depth", "1"]
            if branch:
                argv += ["--branch", branch]
            argv += [spec["clone"], str(module_dir)]
            steps.append({"name": "clone", "argv": argv, "cwd": str(module_dir.parent)})
        elif branch:
            # clone 済みでも「選んだブランチ」に寄せる (venv / インストールより前に置く)
            steps.append({"name": "branch"})

        if is_cargo:
            cargo_path = find_cargo()
            if not cargo_path:
                raise InstallError("cargo が見つかりません (llm-server のビルドに Rust ツールチェーンが必要です。"
                                   "rustup をインストールし、PATH または ~/.cargo/bin に配置してから実行してください)")
            nvcc = find_nvcc()
            tool = "cargo"
            uv_path = ""
            bin_path = str(module_dir / engine_bin)
            verify_argv = [bin_path, "--help"]
            build_argv = [cargo_path, "build", "--release", "-p", "server"]
            extra_bins = [str(Path(cargo_path).parent)]
            extra_env: dict[str, str] = {}
            if nvcc:
                build_argv += ["--features", "cuda"]
                extra_bins.append(str(Path(nvcc).parent))
                if not (os.environ.get("LK_CUDA_ARCHES") or "").strip():
                    arches = detect_cuda_arches()
                    if arches:
                        extra_env["LK_CUDA_ARCHES"] = arches
            steps.append({"name": "precheck", "argv": verify_argv, "cwd": str(module_dir)})
            build_step: dict[str, Any] = {
                "name": "cargo-build", "argv": build_argv, "cwd": str(module_dir),
                "extra_bins": extra_bins,
            }
            if extra_env:
                build_step["extra_env"] = extra_env
            steps.append(build_step)
            steps.append({"name": "verify", "argv": verify_argv, "cwd": str(module_dir)})
            cuda_path = nvcc
        else:
            # venv_pip spec (Strata) は uv が在っても標準 venv+pip で作る: upstream の pip_install が
            # `.venv/bin/python -m pip` を前提にするため、uv_path を空にして venv 作成・install・
            # 表示 (job["tool"]) をまとめて pip に寄せる (表示と実行が同じ判定から出ることは崩さない)
            venv_pip = bool(spec.get("venv_pip"))
            uv_path = "" if venv_pip else find_uv()
            tool = "uv" if uv_path else "pip"
            venvpy = str(work_dir / ".venv" / "bin" / "python")
            # engine_bin を持つ spec (Basalt) は verify でもネイティブエンジンの実在を要求する。
            # precheck が通らない = 依存 or エンジンのどれかが欠けている、ということで
            # install / cmake が必ず走る (pip の再実行はほぼキャッシュで素通しになる)。
            # check_files (Maya / Strata) は導入の stamp / llama.cpp ソースのような「ファイル実在」
            # 条件。serve.server の import は依存が無くても通る (遅延 import) ので、これが実質の
            # 完了判定。エンジンは Strata / Maya とも ② の純正セットアップが入れる (① では見ない)。
            conds = ([f"_os.access({engine_bin!r}, _os.X_OK)"] if engine_bin else [])
            conds += [f"_os.path.isfile({rel!r})" for rel in (spec.get("check_files") or [])]
            engine_check = ("; import os as _os, sys as _sys;"
                            f" _sys.exit(0 if ({' and '.join(conds)}) else 1)"
                            if conds else "")
            verify_argv = [venvpy, "-c",
                           f"import {check}, sys; print('{check}', getattr({check}, '__version__', '?'),"
                           f" 'py', sys.version.split()[0])" + engine_check]
            steps.append({"name": "venv"})
            steps.append({"name": "precheck", "argv": verify_argv, "cwd": str(work_dir)})
            if spec.get("tools_step"):
                # Maya / Strata: パッケージ導入は純正のインストーラ関数を薄い driver から呼ぶ
                # (Maya = tools_step: PY_PACKAGES + llama.cpp ソース / Strata = pip_install:
                # pinned requirements + textual)。requirements のパスやエンジンの置き場は純正が
                # 知る — launcher は upstream の内部レイアウト (0.2.16 の terminal/ 等) を持たない。
                # エンジンビルド / 受信は ② のモデル構成 (純正 setup) の仕事
                driver = str(spec.get("tools_driver") or "maya_tools.py")
                steps.append({"name": "tools",
                              "argv": [venvpy, str(Path(__file__).parent / driver)],
                              "cwd": str(work_dir)})
            else:
                req = str(spec.get("requirements") or "")
                uv_proj = (bool(spec.get("uv_sync")) and (work_dir / "pyproject.toml").is_file()
                           and (work_dir / "uv.lock").is_file())
                if uv_proj and uv_path:
                    # Basalt v0.8+: pyproject.toml + uv.lock (package = false)。上流の手順どおり
                    # uv sync --locked で .venv を uv.lock のピンへ揃える (--inexact = 利用者が
                    # 足したパッケージは消さない。cmake/python_env.cmake と同じ引数)
                    install_argv = [uv_path, "sync", "--locked", "--inexact"]
                elif uv_proj:
                    # uv が無い: pyproject の dependencies (全て == ピン) を pip で直接入れる
                    # (package = false なので -e . は使えない)
                    deps = pyproject_dependencies(work_dir / "pyproject.toml")
                    if not deps:
                        raise InstallError("pyproject.toml の dependencies を読めませんでした "
                                           "(uv をインストールすると uv sync で入れられます)")
                    install_argv = [venvpy, "-m", "pip", "install", "--progress-bar", "off", *deps]
                else:
                    if req:
                        # 非 packaging リポジトリ (v0.7 以前の Basalt など): requirements.txt 直指定
                        spec_args = ["-r", req]
                    else:
                        spec_args = ["-e", f".[{extras_str}]" if extras_str else "."]
                    if uv_path:
                        # 絶対パスのまま argv[0] に置く — 子プロセスの PATH が短くても解る
                        install_argv = [uv_path, "pip", "install", "--python", venvpy, *spec_args]
                    else:
                        install_argv = [venvpy, "-m", "pip", "install", "--progress-bar", "off", *spec_args]
                steps.append({"name": "install", "argv": install_argv, "cwd": str(work_dir)})
            cuda_path = ""
            if spec.get("cmake"):
                if not shutil.which("cmake"):
                    raise InstallError("cmake が見つかりません (Basalt のエンジンビルドに必要です。"
                                       "CMake 3.24+ をインストールしてから実行してください)")
                # cmake の CUDA コンパイラ検出は PATH 依存で、systemd / デスクトップ起動の
                # launcher には /usr/local/cuda/bin が無いことが多い → 見つけた nvcc を明示する
                nvcc = find_nvcc()
                if not nvcc:
                    raise InstallError("CUDA の nvcc が見つかりません (Basalt のエンジンビルドには "
                                       "CUDA 13 が必要です。CUDA をインストールし、PATH か "
                                       "CUDACXX / CUDA_HOME で場所を指定してください)")
                cuda_path = nvcc
                # -DBASALT_MODELS は必須 (Basalt 0.6.0 の breaking change #731): 無いと configure が
                # "BASALT_MODELS is not set" で止まる。"all" は cmake/models.cmake の
                # BASALT_BUILTIN_MODELS を追うので、後からモデルが増えた build folder も取りこぼさない
                # (リストを書くとそれを覚えたまま後から増えたモデルが抜ける)。release / CI / Docker image は
                # すべて "all" を渡すので、launcher も同じ stance をとる — どの pack でも読める形にする
                # (v0.10 では省略時の既定も all になったが、旧 checkout でも通るよう明示し続ける)。
                # 実行時点では clean で build/ が消えているかもしれないので、計画段階の実在チェック
                # では止めず cmake 側に再構築させる (構成は差分なし、ビルドは no-op で速い)
                cmake_argv = ["cmake", "-S", ".", "-B", "build",
                              "-DCMAKE_BUILD_TYPE=Release",
                              "-DBASALT_MODELS=all",
                              f"-DCMAKE_CUDA_COMPILER={nvcc}"]
                if spec.get("uv_sync"):
                    # v0.8+ の python_env ターゲット (ビルド毎に uv sync、uv が無ければ構成時に
                    # ダウンロード) は切る — .venv は直前の install step が同じ uv.lock で作っている。
                    # 旧 checkout では未使用変数の警告が出るだけ
                    cmake_argv.append("-DBASALT_PYTHON_ENV=OFF")
                # 上流の推奨は Ninja (Unix Makefiles は同じ -j で約 1/3 遅い: docs/building.md)。
                # 既存の build/ は生成器を変えられないので、新規 (または clean) のときだけ指定する
                if shutil.which("ninja") and (clean or not (module_dir / "build" / "CMakeCache.txt").exists()):
                    cmake_argv[1:1] = ["-G", "Ninja"]
                steps.append({"name": "cmake", "argv": cmake_argv, "cwd": str(module_dir)})
                steps.append({"name": "cmake-build",
                              "argv": ["cmake", "--build", "build",
                                       "--parallel", str(os.cpu_count() or 4)],
                              "cwd": str(module_dir)})
            steps.append({"name": "verify", "argv": verify_argv, "cwd": str(work_dir)})

        self._check_free()
        job = self._new_job("install", actor, backend=backend_id,
                            backend_name=BACKENDS.get(backend_id, {}).get("name", backend_id),
                            module_path=module_rel, tool=tool, uv_path=uv_path,
                            extras=extras_str, clean=bool(clean), needs_clone=needs_clone,
                            ref=branch, cuda=cuda_path)
        job["steps"] = [s["name"] for s in steps]
        self._tasks[job["id"]] = asyncio.create_task(self._run_install(job, spec, steps))
        return self._public(job)

    # ------------------------------------------------------------ Strata モデル構成 (②)

    def start_strata_model(self, opts: dict[str, Any],
                           actor: dict[str, Any] | None = None) -> dict[str, Any]:
        """Strata のセットアップ ②: 純正 setup.py を `--yes --no-start` の非対話で
        走らせて、モデルのダウンロード → 準備 → strata-<model>.json 生成までを UI から
        完結させる。

        選定の表もダウンロード (再開対応・SHA-256・MTP ドラフト層) も純正実装そのもので、
        ここは family/model/context/vision を submodule の表ホワイトリストで検証し、
        argv を組み立てるだけ (strata_setup)。setup.py の全質問は --yes で既定確定し、
        マルチ GPU の role も推奨構成がそのまま通る (対話プロンプトには到達しない)。
        .venv とエンジンは ① で導入済みなので、setup.py のその手順は即スキップされる。
        """
        spec = INSTALL_SPECS["strata"]
        self._check_free()
        module_dir = (self.root / spec["module_path"]).resolve()
        work_dir = strata_setup.setup_dir(module_dir)   # 0.2.16+: terminal/
        venvpy = work_dir / ".venv" / "bin" / "python"
        if not (work_dir / "setup.py").is_file() or not venvpy.is_file():
            raise InstallError("Strata の実行環境 (.venv) がまだありません。"
                               "先に ① インストールを実行してください")
        try:
            argv, config_name = strata_setup.build_argv(module_dir, opts or {}, root=self.root)
        except ValueError as e:
            raise InstallError(str(e)) from None
        fam = str((opts or {}).get("family") or "")
        model = str((opts or {}).get("model") or "")
        job = self._new_job("install", actor, backend="strata",
                            backend_name=BACKENDS["strata"]["name"],
                            module_path=spec["module_path"], tool="", uv_path="",
                            extras="", clean=False, needs_clone=False, ref="", cuda="",
                            phase="model", model=f"{fam}/{model}",
                            config_name=config_name)
        job["steps"] = ["model"]
        job["started_ts"] = time.time()   # 完了時の config 新生成判定の基準時刻
        # cwd は setup_dir (0.2.16+ は terminal/ に setup.py が在る)。config の解決も
        # _run_model がこのディレクトリ基準で行う (installed_configs は冪等に解決)
        self._tasks[job["id"]] = asyncio.create_task(
            self._run_model(job, work_dir, [str(venvpy), *argv]))
        return self._public(job)

    def start_maya_model(self, opts: dict[str, Any],
                         actor: dict[str, Any] | None = None) -> dict[str, Any]:
        """Maya のセットアップ ②: 純正 maya.py を `--yes --no-start --plain
        --download-model` の非対話で走らせて、エンジンビルド (家系別・在ればスキップ) →
        モデルのダウンロード → pack → maya-<model>.json 生成までを UI から完結させる。

        選定の表もダウンロード (再開対応・SHA-256) もエンジンビルドも純正実装そのもので、
        ここは family/model/context/vision/gpus を submodule の表ホワイトリストで検証し、
        argv を組み立てるだけ (maya_setup)。maya.py の全質問は --yes で既定確定し、
        モデルダウンロードも --download-model で確認なし (対話プロンプトには到達しない)。
        .venv と PY_PACKAGES / llama.cpp ソースは ① で導入済みなので tools_step は素通りする。
        DeepSeek / MiniMax / Qwen は純正の --yes 既定どおり drafter の速度計測も走る
        (エンジン起動を伴う。ログにそのまま出る)。
        """
        spec = INSTALL_SPECS["maya"]
        self._check_free()
        module_dir = (self.root / spec["module_path"]).resolve()
        venvpy = module_dir / ".venv" / "bin" / "python"
        if not (module_dir / "maya.py").is_file() or not venvpy.is_file():
            raise InstallError("Maya の実行環境 (.venv) がまだありません。"
                               "先に ① インストールを実行してください")
        try:
            argv, config_name = maya_setup.build_argv(module_dir, opts or {}, root=self.root)
        except ValueError as e:
            raise InstallError(str(e)) from None
        fam = str((opts or {}).get("family") or "")
        model = str((opts or {}).get("model") or "")
        job = self._new_job("install", actor, backend="maya",
                            backend_name=BACKENDS["maya"]["name"],
                            module_path=spec["module_path"], tool="", uv_path="",
                            extras="", clean=False, needs_clone=False, ref="", cuda="",
                            phase="model", model=f"{fam}/{model}",
                            config_name=config_name)
        job["steps"] = ["model"]
        job["started_ts"] = time.time()   # 完了時の config 新生成判定の基準時刻
        self._tasks[job["id"]] = asyncio.create_task(
            self._run_model(job, module_dir, [str(venvpy), *argv]))
        return self._public(job)

    async def _run_model(self, job: dict[str, Any], module_dir: Path,
                         argv: list[str]) -> None:
        """単一 step のモデル構成ジョブ (Strata / Maya。ダウンロードは数時間〜なのでログのみ)。"""
        is_maya = job.get("backend") == "maya"
        name = "Maya" if is_maya else "Strata"
        helper = maya_setup if is_maya else strata_setup
        job["status"] = "running"
        self._save()
        self._append_log(job, proxy_log_line())
        self._append_log(job, f"{name} 公式セットアップを --yes (非対話) で実行します — "
                              "モデルのダウンロードは再開対応です (中断しても続きから)")
        if is_maya:
            self._append_log(job, "エンジンビルド (家系別・初回 10-30 分) と pack 作成もこの中で走ります "
                                  "(導入済みならスキップ)")
        try:
            rc, out = await self._run_step(job, {"name": "model", "argv": argv,
                                                 "cwd": str(module_dir),
                                                 "stdin_null": True})
            if job["id"] in self._cancel:
                job["status"] = "cancelled"
                self._append_log(job, f"中断しました — {name} のダウンロードは再開対応なので、"
                                      "もう一度実行すると続きから進みます")
            elif rc != 0:
                tail = [ln.rstrip() for ln in (out or "").splitlines() if ln.strip()][-30:]
                if tail:
                    self._append_log(job, f"----- model 失敗時の出力末尾 (exit {rc}) -----")
                    for ln in tail:
                        self._append_log(job, ln)
                first = next((ln for ln in tail if "error" in ln.lower()),
                             tail[0] if tail else "")
                raise InstallError(f"{name} のモデル設定が失敗しました (exit {rc})"
                                   + (f" — {first[:200]}" if first else ""))
            else:
                cfg = module_dir / str(job.get("config_name") or "")
                if not cfg.is_file():
                    # 純正の命名が変わった環境対応: 実行中に作られた最新の config を拾う
                    started = job.get("started_ts") or 0
                    fresh = [c for c in helper.installed_configs(module_dir)
                             if c["mtime"] >= started - 5.0]
                    cfg = Path(fresh[0]["file"]) if fresh else None
                if cfg is None:
                    if is_maya:
                        # --download-model 付きの maya.py は config を書いてから 0 で返る。
                        # 無い = 途中で止まった (ログ末尾に理由) — 完了扱いにしない
                        raise InstallError("Maya のモデル設定が完了しましたが maya-<model>.json が"
                                           "見つかりません (ログ末尾と module/maya を確認してください)")
                    job["status"] = "done"
                    job["result"] = {"installed": True, "config": ""}
                    self._append_log(job, "完了しましたが strata-<model>.json が"
                                          "見つかりません (ログ末尾と module/strata を確認してください)")
                else:
                    # config の parallel (純正が VRAM 予算で決めた同時数) を UI に返す —
                    # 無い = 既定 1。ウィザード ③ の並列数の既定はここから取る
                    # (全局推奨の 4 を焼くと 24GB で 4 スロット起動失敗する: 2026-11-09)
                    # Strata は top-level の parallel、Maya は args の --parallel
                    par = None
                    try:
                        doc = json.loads(Path(cfg).read_text("utf-8", errors="replace"))
                        pv = doc.get("parallel")
                        if pv is None and is_maya:
                            pv = maya_setup.config_parallel(doc)
                        par = int(pv) if str(pv).isdigit() else None
                    except (OSError, ValueError):
                        pass
                    job["status"] = "done"
                    job["result"] = {"installed": True, "config": str(cfg), "parallel": par}
                    self._append_log(job, f"モデル設定完了: {cfg.name}")
        except InstallError as e:
            job["status"] = "failed"
            job["error"] = str(e)
            self._append_log(job, f"失敗: {e}")
        except Exception as e:  # noqa: BLE001
            job["status"] = "failed"
            job["error"] = f"{type(e).__name__}: {e}"
            self._append_log(job, f"失敗: {job['error']}")
        finally:
            self._finish(job)

    def _venv_ensure(self, job: dict[str, Any], module_dir: Path) -> str:
        """スレッドで走る .venv 確保。setup.sh と同じ規則: 動く venv は絶対に消さない。

        uv が見つかっているなら uv venv (job["uv_path"] は start_install が解決した
        絶対パス。計画と実行で PATH が変わっても同じバイナリを使う)。
        """
        venv_dir = module_dir / ".venv"
        py = venv_dir / "bin" / "python"
        uv = str(job.get("uv_path") or "")
        if py.exists() and not uv:
            # uv が無いのに pip が無い venv (uv が作った / python3-venv 不足の Debian) は
            # インストールを実行できないので、そのときだけ作り替える
            rc = subprocess.run([str(py), "-m", "pip", "--version"],
                                capture_output=True).returncode
            if rc != 0:
                shutil.rmtree(venv_dir, ignore_errors=True)
        if not py.exists():
            if uv:
                rc = subprocess.run([uv, "venv", str(venv_dir)], cwd=str(module_dir),
                                    env=install_env()).returncode
                if rc != 0:
                    raise InstallError("uv venv .venv が失敗しました")
            else:
                try:
                    venv_mod.EnvBuilder(with_pip=True, clear=True, symlinks=True).create(str(venv_dir))
                except Exception as e:  # noqa: BLE001
                    raise InstallError(f".venv を作れませんでした: {e} "
                                       "(Ubuntu/Debian なら sudo apt install python3-venv)")
                return ".venv を作成しました"
            return ".venv を作成しました (uv)"
        return ".venv は既存です"

    async def _switch_branch(self, job: dict[str, Any], module_dir: Path, ref: str) -> bool:
        """clone 済みの clone を選択ブランチ / タグへ fetch + checkout する (切替を起こしたら True)。

        ユーザーの作業ツリーとローカルコミットを壊さないことが先:
        追跡ファイルに未コミット変更があれば切替を失敗にしてお知らせし (未追跡の
        freetoken-launch.json / .venv は邪魔しない)、同じ名前のローカルブランチが
        既にあるときは --ff-only で進む分だけ進める (独自コミットはそのまま)。
        fork 専用タグ (tag_prefix) は refs/tags を fetch して detached HEAD で checkout する
        (タグは不変なのでローカルブランチは作らない / ff もしない)。
        """
        spec = INSTALL_SPECS.get(str(job.get("backend") or "")) or {}
        tag = is_tag_ref(spec, ref)
        git = ["git", "-C", str(module_dir)]
        rc, cur = await self._exec(git + ["rev-parse", "--abbrev-ref", "HEAD"], module_dir)
        if rc != 0:
            raise InstallError(
                f"{module_dir} が git リポジトリではない (または git が使えない) ため、"
                f"{ref} に切り替えられません。ブランチ / タグを選んで入れ直すにはこのフォルダを"
                "削除してからインストールし直してください")
        cur = cur.strip()
        if cur == "HEAD":
            # detached HEAD: タグを選んで入れた clone はここにいる。一致するタグ名で現在地を見る
            rc2, t = await self._exec(git + ["describe", "--tags", "--exact-match", "HEAD"],
                                      module_dir)
            cur = t.strip() if rc2 == 0 else ""
        if cur == ref:
            self._append_log(job, f"{'タグ' if tag else 'ブランチ'}は選択と同じです ({ref})")
            return False
        rc, dirty = await self._exec(git + ["status", "--porcelain", "--untracked-files=no"],
                                     module_dir)
        if rc != 0:
            raise InstallError("git status が実行できません (clone を確認してください)")
        if dirty.strip():
            raise InstallError(
                f"未コミットの変更があるため {cur or 'HEAD'} → {ref} に切り替えられません。"
                "commit / stash するか、git clone し直し (フォルダ削除) でインストールし直してください")
        # shallow clone (--depth 1) は浅いまま追うため、そのときだけ --depth を付ける
        shallow = (module_dir / ".git" / "shallow").exists()
        src = f"+refs/tags/{ref}:refs/tags/{ref}" if tag else \
              f"+refs/heads/{ref}:refs/remotes/origin/{ref}"
        fetch = git + ["fetch"] + (["--depth", "1"] if shallow else []) + ["origin", src]
        rc, _ = await self._run_step(job, {"name": "branch", "argv": fetch,
                                           "cwd": str(module_dir)})
        if job["id"] in self._cancel:
            raise _Cancelled()
        if rc != 0:
            raise InstallError(f"git fetch origin {ref} が失敗しました — ログ末尾を確認してください")
        if tag:
            # タグは detached HEAD で checkout (同名ブランチの DWIM を避けるため ref を明示)
            argv = git + ["checkout", "--detach", f"refs/tags/{ref}"]
            rc, _ = await self._run_step(job, {"name": "branch", "argv": argv,
                                               "cwd": str(module_dir)})
            if job["id"] in self._cancel:
                raise _Cancelled()
            if rc != 0:
                raise InstallError(f"{ref} に checkout できませんでした — ログ末尾を確認してください")
            self._append_log(job, f"バージョンを {cur or 'HEAD'} → {ref} に切り替えました (タグ)")
            return True
        rc, _ = await self._exec(git + ["show-ref", "--verify", "--quiet", f"refs/heads/{ref}"],
                                 module_dir)
        has_local = rc == 0
        argv = (git + ["checkout", ref]) if has_local else \
               (git + ["checkout", "-b", ref, "--track", f"refs/remotes/origin/{ref}"])
        rc, _ = await self._run_step(job, {"name": "branch", "argv": argv, "cwd": str(module_dir)})
        if job["id"] in self._cancel:
            raise _Cancelled()
        if rc != 0:
            raise InstallError(f"{ref} に checkout できませんでした — ログ末尾を確認してください")
        self._append_log(job, f"ブランチを {cur or 'HEAD'} → {ref} に切り替えました")
        if has_local:
            # ローカルに同じ名のブランチがあった: 速い fast-forward だけ origin まで進める
            rc, _ = await self._run_step(job, {"name": "branch", "argv": git + [
                "merge", "--ff-only", f"refs/remotes/origin/{ref}"], "cwd": str(module_dir)})
            if rc != 0:
                self._append_log(job, f"{ref} はローカルに独自コミットがあるため origin の位置へは"
                                      "進めませんでした (現在のコミットで続けます)")
        return True

    async def _run_install(self, job: dict[str, Any], spec: dict[str, Any],
                           steps: list[dict[str, Any]]) -> None:
        job["status"] = "running"
        self._save()
        module_dir = (self.root / job["module_path"]).resolve()
        self._append_log(job, proxy_log_line())
        if job.get("uv_path"):
            ver = await asyncio.to_thread(_uv_version, str(job["uv_path"]))
            self._append_log(job, f"uv: {job['uv_path']} ({ver or '--version 取得できず'})")
        if job.get("cuda"):
            if spec.get("cargo"):
                self._append_log(job, f"CUDA: {job['cuda']} (--features cuda を有効化してビルド)")
            else:
                self._append_log(job, f"CUDA: {job['cuda']} (CMAKE_CUDA_COMPILER として明示)")
        elif spec.get("cargo"):
            self._append_log(job, "CUDA 未検出 — CPU バックエンドのみでビルドします")
        switched = False   # ブランチ切替が起きたら依存を入れ直す (precheck スキップを効かせない)
        is_strata = job.get("backend") == "strata"
        work_dir = strata_setup.setup_dir(module_dir) if is_strata else module_dir
        try:
            # 0.2.16 レイアウト移行: 旧直下 .venv を terminal/ へ移す (純正 setup.sh と
            # 同じ一度きりの移行。パッケージの再取得なしで引き継ぐ)
            if is_strata and work_dir != module_dir \
                    and (module_dir / ".venv").exists() and not (work_dir / ".venv").exists():
                await asyncio.to_thread(shutil.move, str(module_dir / ".venv"),
                                        str(work_dir / ".venv"))
                self._append_log(job, ".venv を terminal/ へ移しました (Strata 0.2.16 レイアウト)")
            if job.get("clean") and (work_dir / ".venv").exists():
                self._append_log(job, "クリーン再インストール: .venv を削除します")
                await asyncio.to_thread(shutil.rmtree, work_dir / ".venv")
            if job.get("clean") and spec.get("cmake") and (module_dir / "build").exists():
                self._append_log(job, "クリーン再インストール: build/ を削除します")
                await asyncio.to_thread(shutil.rmtree, module_dir / "build")
            if job.get("clean") and spec.get("cargo") and (module_dir / "target").exists():
                self._append_log(job, "クリーン再ビルド: target/ を削除します")
                await asyncio.to_thread(shutil.rmtree, module_dir / "target")
            for step in steps:
                if job["id"] in self._cancel:
                    raise _Cancelled()
                name = step["name"]
                if name == "venv":
                    job["step"] = name
                    if is_strata:
                        # 新規 clone はここで初めて terminal/ が現れる → 再解決して
                        # 以降の step (precheck / install / tools / verify) を寄せる
                        wd = strata_setup.setup_dir(module_dir)
                        if wd != work_dir:
                            work_dir = wd
                            venvpy = str(work_dir / ".venv" / "bin" / "python")
                            for s in steps:
                                if s["name"] in ("precheck", "install", "tools", "verify"):
                                    s["cwd"] = str(work_dir)
                                    if s.get("argv"):
                                        s["argv"][0] = venvpy
                    note = await asyncio.to_thread(self._venv_ensure, job, work_dir)
                    self._append_log(job, note)
                    continue
                if name == "branch":
                    job["step"] = name
                    switched = await self._switch_branch(job, module_dir, str(job.get("ref") or ""))
                    continue
                if name == "precheck":
                    # すでに導入済みなら install をスキップ (押し直しで 2 GB を引き直さない)。
                    # ブランチを切った直後は依存セットが変わり得るのでスキップしない
                    rc, _ = await self._exec(step["argv"], Path(step["cwd"]))
                    if rc == 0 and not job.get("clean") and not switched:
                        self._append_log(job, "インストール済みです (変更なし)")
                        if spec.get("check") == "freetoken":
                            # 導入済みでも起動 JSON だけ無い環境 (setup.sh 以前から有る clone) は補う
                            note = seed_launch_json(module_dir)
                            if note:
                                self._append_log(job, note)
                        note = seed_basalt_config(module_dir, spec)
                        if note:
                            self._append_log(job, note)
                        job["status"] = "done"
                        job["result"] = {"already_installed": True}
                        return
                    continue
                rc, out = await self._run_step(job, step)
                if job["id"] in self._cancel:
                    raise _Cancelled()
                if rc != 0:
                    # 失敗した step の出力末尾をここに複写する — UI はログ冒頭を
                    # 見せるため、スクロールしないと原因 (uv の error: 行) が読めない
                    tail = [ln.rstrip() for ln in (out or "").splitlines() if ln.strip()][-30:]
                    if tail:
                        self._append_log(job, f"----- {name} 失敗時の出力末尾 ({rc=}) -----")
                        for ln in tail:
                            self._append_log(job, ln)
                    first = next((ln for ln in tail if "error" in ln.lower()),
                                 tail[0] if tail else "")
                    hint = (" — exit 2 は uv/pip が起動前に死ぬ類 (uv が古い / -e 先が Python プロジェクトで"
                            "ない) で、ネットワーク遮断 (exit 1) とは別です" if rc == 2 else "")
                    msg = f"{name} が失敗しました (exit {rc}){hint}"
                    if first:
                        msg += f" — {first[:200]}"
                    raise InstallError(msg)
            if spec.get("check") == "freetoken":
                note = seed_launch_json(module_dir)
                if note:
                    self._append_log(job, note)
            note = seed_basalt_config(module_dir, spec)
            if note:
                self._append_log(job, note)
            job["status"] = "done"
            job["result"] = {"installed": True}
        except _Cancelled:
            job["status"] = "cancelled"
            self._append_log(job, "キャンセルされました")
        except InstallError as e:
            job["status"] = "failed"
            job["error"] = str(e)
            self._append_log(job, f"失敗: {e}")
        except Exception as e:  # noqa: BLE001
            job["status"] = "failed"
            job["error"] = f"{type(e).__name__}: {e}"
            self._append_log(job, f"失敗: {job['error']}")
        finally:
            self._finish(job)

    # ------------------------------------------------------------ モデルダウンロード

    async def start_download(self, repo_id: str, *, revision: str = "",
                             allow_patterns: list[str] | None = None,
                             local_dir: str = "", backend: str = "",
                             max_kbps: int = 0,
                             actor: dict[str, Any] | None = None) -> dict[str, Any]:
        """HF Hub からモデルをダウンロードする。既定は HF キャッシュ (app が成功後に
        スキャン失効)。backend に model_data 系 (freetoken-fork) を指定すると
        setup.sh と同じ <data>/models/<org>--<name> へ置き、完了後に起動 JSON へ記入する。"""
        self._check_free()
        repo = (repo_id or "").strip()
        if not repo or not _REPO_RE.match(repo) or ".." in repo:
            raise InstallError("repo_id が不正です (例: org/model-name)")
        rev = (revision or "").strip()
        if rev and (not _REVISION_RE.match(rev) or ".." in rev):
            raise InstallError("revision が不正です")
        pats = [p.strip() for p in (allow_patterns or []) if p.strip()]
        for p in pats:
            if len(p) > 100 or ".." in p or p.startswith("-"):
                raise InstallError(f"allow_patterns が不正です: {p}")
        try:
            kb = int(max_kbps or 0)
        except (TypeError, ValueError):
            raise InstallError("max_kbps が不正です")
        if kb < 0 or kb > 10_000_000:
            raise InstallError("max_kbps が不正です (0〜10,000,000 KB/s)")
        spec = BACKENDS.get(backend) or {}
        dest = (local_dir or "").strip()
        if dest:
            p = Path(dest).expanduser()
            p = (self.root / p) if not p.is_absolute() else p
            try:
                resolved = p.resolve()
                root_r = self.root.resolve()
            except OSError:
                raise InstallError("local_dir を解決できません")
            if resolved == root_r or root_r not in resolved.parents:
                raise InstallError("local_dir は launcher の root 内の下位ディレクトリのみ指定できます")
            dest = str(resolved)
        elif spec.get("model_data"):
            # サーバー側解決のパスなので root 制約の外 (FREETOKEN_DATA_DIR 可) でも許す。
            # フォルダ名は setup.sh の sed 's|/|--|g' と同じ規約
            model_root = fork_model_root(self.root, spec)
            dest = str(model_root / repo.replace("/", "--")) if model_root else ""
        # 子プロセス側 (_make_hook 相当) が tqdm_class フックで進捗を出すため、
        # API の提供を先に確認しておくと失敗が早い
        try:
            from huggingface_hub import snapshot_download
            ok_hook = "tqdm_class" in inspect.signature(snapshot_download).parameters
        except Exception as e:  # noqa: BLE001
            raise InstallError(f"huggingface_hub が使えません: {e}")
        if not ok_hook:
            raise InstallError("この huggingface_hub では UI からのダウンロードは使えません")

        # 中断残骸の掃除先 (UI が「削除しますか?」で参照する)。既存ファイルが
        # ある場所への再ダウンロードなら、削除は .incomplete だけに限定する
        pdir = dest or self.hub_model_dir(repo) or ""
        pre = False
        if pdir:
            try:
                pre = Path(pdir).is_dir() and any(Path(pdir).iterdir())
            except OSError:
                pre = False
        job = self._new_job("download", actor, backend=backend if spec.get("model_data") else "",
                            backend_name=str(spec.get("name") or "Hugging Face"),
                            repo_id=repo, revision=rev, allow_patterns=pats, local_dir=dest,
                            max_kbps=kb, partial_dir=pdir, pre_existing=pre,
                            progress={"done": 0, "file_total": 0, "file": "",
                                      "files_done": 0, "speed_bps": 0})
        self._tasks[job["id"]] = asyncio.create_task(self._run_download(job))
        return self._public(job)

    @staticmethod
    def hub_model_dir(repo_id: str) -> str:
        """既定保存先 (HF キャッシュ) でのこの repo のモデルディレクトリ。"""
        if "/" not in repo_id:
            return ""
        try:
            from huggingface_hub import constants as hfc
            base = Path(hfc.HF_HUB_CACHE)
        except Exception:  # noqa: BLE001
            home = Path(os.environ.get("HF_HOME", "~/.cache/huggingface")).expanduser()
            base = Path(os.environ.get("HF_HUB_CACHE") or (home / "hub"))
        return str(base / f"models--{repo_id.replace('/', '--')}")

    async def _run_download(self, job: dict[str, Any]) -> None:
        job["status"] = "running"
        job["step"] = "転送開始"
        if job["id"] in self._cancel:           # キュー待ちで中断された場合
            job["status"] = "cancelled"
            self._append_log(job, "開始前に中断されました")
            self._finish(job)
            return
        where = job["local_dir"] or "(既定の HF キャッシュ)"
        self._append_log(job, proxy_log_line())
        self._append_log(job, f"ダウンロード開始: {job['repo_id']}"
                         + (f" revision={job['revision']}" if job["revision"] else "")
                         + (f" patterns={job['allow_patterns']}" if job["allow_patterns"] else "")
                         + f" 保存先={where}")
        if job.get("max_kbps"):
            cap = (f"{job['max_kbps'] / 1024:.1f} MB/s" if job["max_kbps"] >= 1024
                   else f"{job['max_kbps']} KB/s")
            self._append_log(job, f"速度上限 {cap} を適用"
                                  " (hf_transfer / Xet は無効化してスロットルを通す)")
        self._save()
        # ダウンロードは子プロセスで走らせる: スレッドは殺せないが、プロセスは
        # SIGTERM → 数秒で SIGKILL にエスカレーションすれば必ず止まる
        cfg_path: str | None = None
        tick: asyncio.Task[None] | None = None
        final: tuple[str, str] | None = None
        try:
            cfg = {"repo_id": job["repo_id"], "revision": job["revision"],
                   "allow_patterns": job["allow_patterns"], "local_dir": job["local_dir"],
                   "max_kbps": int(job.get("max_kbps") or 0)}
            env = install_env()
            if cfg["max_kbps"] > 0:
                env["HF_HUB_ENABLE_HF_TRANSFER"] = "0"
                env["HF_HUB_DISABLE_XET"] = "1"
            fd, cfg_path = tempfile.mkstemp(prefix="llm-launcher-dl-", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False)
            tick = asyncio.create_task(self._dl_tick(job))
            try:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, str(Path(__file__).parent / "dlchild.py"), cfg_path,
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, env=env, start_new_session=True)
            except OSError as e:
                raise InstallError(f"ダウンロードプロセスを起動できません: {e}")
            self._procs[job["id"]] = proc
            if job["id"] in self._cancel:
                self._signal_group(proc.pid, signal.SIGKILL)
            assert proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line.strip():
                    continue
                if line.startswith("#@ "):
                    try:
                        ev = json.loads(line[3:])
                    except ValueError:
                        continue
                    et = ev.get("ev")
                    if et == "prog":
                        pr = job["progress"]
                        for k in ("done", "file_total", "files_done"):
                            if isinstance(ev.get(k), int):
                                pr[k] = ev[k]
                        if ev.get("file"):
                            pr["file"] = str(ev["file"])
                    elif et == "done":
                        final = ("done", str(ev.get("path") or ""))
                    elif et == "err":
                        final = ("err", str(ev.get("msg") or "ダウンロードに失敗しました"))
                    continue
                self._append_log(job, line)
            rc = await proc.wait()
            if job["id"] in self._cancel:
                job["status"] = "cancelled"
                self._append_log(job, "中断しました (受信済みの一部ファイルはそのまま残っています)")
            elif final and final[0] == "done":
                pr = job["progress"]
                self._append_log(job, f"完了: {final[1]} ({pr['done'] / 2**30:.2f} GiB,"
                                 f" {pr['files_done']} ファイル)")
                if job.get("backend") and job.get("local_dir"):
                    note = record_launch_json_model(self.root, BACKENDS[job["backend"]],
                                                    Path(job["local_dir"]))
                    if note:
                        self._append_log(job, note)
                job["status"] = "done"
                job["result"] = {"path": final[1], "bytes": pr["done"]}
            elif final and final[0] == "err":
                raise InstallError(final[1])
            else:
                raise InstallError(f"ダウンロードプロセスが終了しました (exit code {rc})")
        except InstallError as e:
            job["status"] = "failed"
            job["error"] = str(e)
            self._append_log(job, f"失敗: {e}")
        except Exception as e:  # noqa: BLE001
            job["status"] = "failed"
            job["error"] = f"{type(e).__name__}: {e}"
            self._append_log(job, f"失敗: {job['error']}")
        finally:
            if tick is not None:
                tick.cancel()
            self._procs.pop(job["id"], None)
            if cfg_path is not None:
                with contextlib.suppress(OSError):
                    os.unlink(cfg_path)
            self._finish(job)

    async def _dl_tick(self, job: dict[str, Any]) -> None:
        """ダウンロード中は 2 秒ごとに進捗を永続化する (byte 単位で書かない)。
        速度は直近 ~16 秒の移動平均。2 秒瞬時値だと Xet のバースト転送で
        「0 に近い値 ↔ 巨大値」を往復して、停滞と区別できなくなるため。"""
        samples: list[tuple[float, int]] = []
        loop = asyncio.get_running_loop()
        with contextlib.suppress(asyncio.CancelledError):
            while True:
                await asyncio.sleep(2.0)
                pr = job["progress"]
                t = loop.time()
                samples.append((t, int(pr["done"])))
                if len(samples) > 8:
                    samples.pop(0)
                t0, d0 = samples[0]
                if t - t0 >= 4.0:
                    pr["speed_bps"] = max(0.0, (pr["done"] - d0) / (t - t0))
                job["step"] = f"受信中 {pr['done'] / 2**20:.1f} MB" + (f" {pr['file']}" if pr["file"] else "")
                self._save()

    # ------------------------------------------------------------ 共通の後始末 / 制御

    def _finish(self, job: dict[str, Any]) -> None:
        job["finished_at"] = now()
        self._tasks.pop(job["id"], None)
        if self.active_id == job["id"]:
            self.active_id = None
        self._cancel.discard(job["id"])
        self._save()
        if self.on_job_done:
            with contextlib.suppress(Exception):
                self.on_job_done(self._public(job))

    def cancel(self, jid: str, *, force: bool = False) -> dict[str, Any]:
        # UI が「実行中」を指しているのに id を持っていないことがある
        # (設定済みモデルを採用した仮ジョブ / ページ遷移直後の古い W.job)。
        # 空 id のまま API を叩くと FastAPI が素の 404 "Not Found" を返し、
        # 「中断ボタンを押しても not found と言われる」原因になる。
        # 意図は明らかなので、その場合は現在実行中のジョブを中断する。
        if not str(jid or "").strip():
            jid = str(self.active_id or "")
        job = self.jobs.get(jid)
        if not job:
            raise KeyError(jid)
        if job["status"] not in ("queued", "running"):
            raise InstallError("このジョブは既に終了しています")
        self._cancel.add(jid)
        proc = self._procs.get(jid)
        if proc is not None and proc.returncode is None:
            pid = proc.pid
            if force:
                self._signal_group(pid, signal.SIGKILL)
                self._append_log(job, "強制停止: プロセスグループを SIGKILL で停止しました")
            else:
                self._signal_group(pid, signal.SIGTERM)
                if job.get("kind") == "download":
                    # ダウンロードは「中断が効かない」対策で猶予を数秒に短縮し、
                    # 消えていなければ必ず SIGKILL にエスカレーションする
                    self._kill_later(jid, pid, grace=float(
                        os.environ.get("LLM_LAUNCHER_DL_KILL_GRACE_S", "5")))
                    self._append_log(job, "中断要求: 転送プロセスを停止します (数秒で強制停止に切替)")
                else:
                    self._kill_later(jid, pid)
        self._save()
        return self._public(job)

    def _kill_later(self, jid: str, pid: int, *, grace: float | None = None) -> None:
        if grace is None:
            grace = float(os.environ.get("LLM_LAUNCHER_INSTALL_KILL_GRACE_S", "60"))

        async def wait_kill() -> None:
            t0 = time.monotonic()
            while time.monotonic() - t0 < grace:
                proc = self._procs.get(jid)
                if proc is None or proc.returncode is not None:
                    return
                await asyncio.sleep(1.0)
            self._signal_group(pid, signal.SIGKILL)

        task = asyncio.create_task(wait_kill())
        self._extra.add(task)                     # 参照を保持 (GC されると task が消える)
        task.add_done_callback(self._extra.discard)

    def delete(self, jid: str) -> None:
        """履歴を削除する (実行中は呼び出し側が確認済みであること)。"""
        self.jobs.pop(jid, None)
        self._save()

    # ---------------------------------------------- 中断残骸 (途中ファイル)

    def _partial_target(self, jid: str) -> tuple[dict[str, Any], Path]:
        """中断したダウンロードの残骸場所を返す。実行中ジョブでは使えない。"""
        job = self.jobs.get(jid)
        if not job:
            raise KeyError(jid)
        if job.get("kind") != "download":
            raise InstallError("ジョブがダウンロードではありません")
        if job.get("status") in ("queued", "running") or self.active_id == jid:
            raise InstallError("実行中のジョブです")
        pdir = str(job.get("partial_dir") or "").strip()
        if not pdir:
            raise InstallError("削除先が特定できません")
        path = Path(pdir)
        home = Path.home()
        if not path.is_absolute() or str(path) in ("/", str(home)) or path.parent == path:
            raise InstallError("削除先が危険なので拒否しました")
        return job, path

    @staticmethod
    def _partial_stat(path: Path) -> dict[str, int]:
        files = total = partials = 0
        try:
            for f in path.rglob("*"):
                try:
                    if not f.is_file():
                        continue
                    files += 1
                    total += f.stat().st_size
                    if f.name.endswith(".incomplete"):
                        partials += 1
                except OSError:
                    continue
        except OSError:
            pass
        return {"files": files, "bytes": total, "partials": partials}

    def partial_info(self, jid: str) -> dict[str, Any]:
        """中断で残った途中ファイルの存在・サイズ (削除確認画面用)。"""
        job, path = self._partial_target(jid)
        out: dict[str, Any] = {"ok": True, "jid": jid, "kind": "download",
                               "status": job.get("status"), "path": str(path),
                               "pre_existing": bool(job.get("pre_existing"))}
        if not path.is_dir():
            return {**out, "exists": False, "files": 0, "bytes": 0, "partials": 0}
        return {**out, "exists": True, **self._partial_stat(path)}

    def partial_delete(self, jid: str) -> dict[str, Any]:
        """途中ファイルを削除する。既存モデルがある場所では .incomplete のみ。"""
        job, path = self._partial_target(jid)
        if not path.is_dir():
            return {"ok": True, "path": str(path), "bytes": 0, "files": 0,
                    "partial_only": False, "note": "存在しません"}
        st = self._partial_stat(path)
        pre = bool(job.get("pre_existing"))
        removed = count = 0
        if pre:
            for f in sorted(path.rglob("*.incomplete"), reverse=True):
                try:
                    if f.is_file():
                        removed += f.stat().st_size
                        f.unlink()
                        count += 1
                except OSError:
                    continue
        else:
            try:
                shutil.rmtree(path)
            except OSError as e:
                raise InstallError(f"削除に失敗しました: {e}") from e
            if path.exists():
                raise InstallError("削除に失敗しました (一部残っています)")
            removed, count = st["bytes"], st["files"]
        self._append_log(job, f"中断残骸を削除しました ({removed / 2**20:.1f} MB / "
                              f"{count} 個{' · 未完のみ' if pre else ''})")
        self._save()
        return {"ok": True, "path": str(path), "bytes": removed, "files": count,
                "partial_only": pre}

    @staticmethod
    def _signal_group(pid: int, sig: signal.Signals) -> None:
        try:
            os.killpg(os.getpgid(pid), sig)
        except (ProcessLookupError, PermissionError):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass

    async def _exec(self, argv: list[str], cwd: Path) -> tuple[int, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=str(cwd), env=install_env(), stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        except FileNotFoundError:
            return 127, ""
        except OSError:
            return 1, ""
        raw, _ = await proc.communicate()
        return proc.returncode or 0, raw.decode("utf-8", "replace")

    async def _run_step(self, job: dict[str, Any], step: dict[str, Any]) -> tuple[int, str]:
        """1 コマンド direct exec (shell を挟まない) で走らせ、ログを逐行取り込む。"""
        job["step"] = step["name"]
        self._append_log(job, f"===== {step['name']} {time.strftime('%F %T')} =====")
        self._append_log(job, shlex.join(step["argv"]))
        env = install_env(extra_bins=step.get("extra_bins"))
        if step.get("extra_env"):
            env.update({str(k): str(v) for k, v in step["extra_env"].items()})
        try:
            proc = await asyncio.create_subprocess_exec(
                *step["argv"], cwd=step["cwd"], env=env,
                stdin=subprocess.DEVNULL if step.get("stdin_null") else None,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        except FileNotFoundError as e:
            self._append_log(job, f"コマンドが見つかりません: {e}")
            return 127, ""
        except OSError as e:
            self._append_log(job, f"起動失敗: {e}")
            return 1, ""
        self._procs[job["id"]] = proc
        out: list[str] = []
        kept = 0
        carry = b""
        prog_next = 0.0
        try:
            assert proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                carry += chunk
                # uv / hf は進捗を \r で同じ行の上書きで出す。readline() だと \n が
                # 来るまで (= ダウンロード完了まで) 固まって見えるので \r でも区切る。
                # \r 区切りの進捗行は PROGRESS_MIN_INTERVAL 秒に 1 行へ間引く。
                while True:
                    i = min((j for j in (carry.find(b"\n"), carry.find(b"\r")) if j >= 0),
                            default=-1)
                    if i < 0:
                        break
                    seg, sep = carry[:i], carry[i:i + 1]
                    carry = carry[i + 1:]
                    text = seg.decode("utf-8", "replace")
                    if sep == b"\n" or time.monotonic() >= prog_next:
                        if sep == b"\r":
                            prog_next = time.monotonic() + PROGRESS_MIN_INTERVAL
                        if text.strip():
                            self._append_log(job, text)
                        if kept < 96 * 1024:
                            out.append(text + "\n")
                            kept += len(text)
            if carry:
                text = carry.decode("utf-8", "replace")
                if text.strip():
                    self._append_log(job, text)
                out.append(text + "\n")
            rc = proc.returncode if proc.returncode is not None else await proc.wait()
        finally:
            self._procs.pop(job["id"], None)
        return rc or 0, "".join(out)
