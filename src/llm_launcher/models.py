"""全バックエンド横断のモデル管理 (棚卸し / 削除)。

対応バックエンド (vLLM / SGLang / llama.cpp / FreeToken 系 / Strata 系 / Maya / Basalt)
のモデル置き場はそれぞれ違う:

  * data/hf/hub (models--org--name)           … vLLM / SGLang / llama.cpp / FreeToken / Basalt
  * data/Freetoken-data/models/<org>--<name>  … FreeToken (fork) (model_data)
  * data/Strata-data/models・packs            … Strata / Strata (fork) (純正 setup.py の置き場)
  * data/Maya-data/models                     … Project Maya

いずれもリポジトリの data/ (gitignore 済み) 配下。旧置き場 (clone 隣接の
*-data / 既定 HF キャッシュ) からの移行は datadir.migrate_data_layout。

このモジュールはそれらを 1 つの棚卸し (inventory) に束ね、各エントリに
「どのバックエンドが読める形か」「どのプロファイルが参照しているか」「稼働中か」
「削除して安全か」を付ける。削除はエントリ ID からのみ解決し (任意パスは受けない)、
稼働中サーバー / 参照プロファイル / ダウンロード中ジョブのガードを通す。

起動 config JSON (strata-<model>.json / maya-<model>.json) は棚卸しの対象外 —
あれはプロファイル側の設定で、管理はプロファイル管理の責務。ここでは重みの
削除ガード (「この重みを参照している config / プロファイル」) の解決のために
読むだけ (エントリとしては出さない = モデル管理でプロファイルを管理しない)。

スキャナ (scan_hf_cache / scan_data_models / hf_hub_cache_dir) は元 app.py にあったが、
モデル管理の単一の源としてここへ移した。app.py は再エクスポートするので
`from llm_launcher.app import scan_hf_cache` の既存互換は変わらない。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
from pathlib import Path
from typing import Any

from .backends import BACKENDS, backend_for, fork_model_root, supported_models
from . import strata_setup

# 重みファイルと見なす拡張子 (scan_hf_cache / scan_data_models 共通の基準)。
# .basalt は Basalt 専用 pack なので「汎用重み」には数えない (他バックエンドは読めない)。
# .strata は Strata ネイティブの重み (0.2.19+ の Hy4-Flash / Inkling-2-Mini: build /
# Engram / Vision shard)。Strata-data/models 直下の家系フォルダをモデル単位にする。
_WEIGHT_SUFFIXES = (".safetensors", ".bin", ".pt", ".gguf", ".strata")
# FreeToken (fork) エンジンがエキスパート bank を repack して checkpoint の隣へ
# 置く sidecar (<model>-ftw-banks / -ftw-banks-tp{size}r{rank}。freetoken engine.py
# の _disk_banks_dir)。実体は .ftw + freetoken_weight.json で、モデルの派生物なので
# 独立した「モデル」として並べない (2026-12-05 報告: 32-64 GB の bank が 57 GB の
# モデルとして一覧に混入していた)。元モデルの bank として 1 本に合流させ、容量と
# 削除は元エントリから解決する。
_BANK_SUFFIXES = (".ftw",)
_BANK_INDEX = "freetoken_weight.json"
_BANK_DIR_RE = re.compile(r"-ftw-banks(-tp\d+r\d+)?$")
_BANK_TP_SUFFIX_RE = re.compile(r"-tp\d+r\d+$")
_BANK_SOURCE_KEY = "source_model_path"   # freetoken_weight.json が覚える元 checkpoint
_BANK_TP_KEY = "tp"                      # [rank, size] (TP>1 は rank 毎の別スライス)
_WEIGHT_MIN = 1 << 20
# FreeToken (fork) のモデル置き場に在る「モデルではない」フォルダ (huggingface_hub
# 2.x の内部)。
#   .locks  … download ロック (<models>/.locks/<repo>/<sha>.lock)
#   blobs   … 共有 blob ストア (<models>/blobs/<2桁>/<sha>[.lock|.refs])
#   CACHEDIR.TAG … キャッシュの目印ファイル
# これらは 1 つのモデルとして扱わない (2026-12-05 報告: モデル管理に .locks と
# blobs が「データフォルダ」のモデルとして並んでいた)。
_HF_INTERNAL_NAMES = frozenset({".locks", "blobs"})
_CACHEDIR_TAG = "CACHEDIR.TAG"
# サイズ計算の_walk_上限 (巨大なデータフォルダで API が固まらないための保険)
_SIZE_MAX_FILES = 20000
# GGUF の分割ファイル (llama.cpp 形式: name-00001-of-0000N.gguf)。1 量子化 = 1 グループ
_GGUF_SPLIT_RE = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$")
# ディレクトリ正体の重み (GGUF ファイル選択と併せて DIR 指定も出す判定)
_DIR_WEIGHT_SUFFIXES = (".safetensors", ".bin", ".pt")
# llm-server が直接ロードできる .basalt パックのアーキテクチャ一覧
LLM_SERVER_BASALT_ARCHS = frozenset({"hy4flash", "deepseek41", "qwen4exp"})
_LLM_SERVER_BASALT_NAME_RE = re.compile(r"(hy4|deepseek[-_.]?v?4\.?1|qwen4|qwen3\.?8)", re.I)
_BASALT_ARCH_RE = re.compile(rb'"arch"\s*:\s*"([A-Za-z0-9_.-]+)"')
_BASALT_GGUF_ARCH_RE = re.compile(rb'"general\.architecture"\s*:\s*"([A-Za-z0-9_.-]+)"')
_BASALT_ARCH_CACHE: dict[tuple[str, int, int], str] = {}


def _basalt_pack_arch(path: Path) -> str:
    """Read `.basalt` v2 (`BASALTMF`) meta arch (`meta.arch` or `gguf_kv['general.architecture']`).

    Results are cached by `(path, mtime_ns, size)`. Returns `""` for non-BASALTMF or
    unreadable files so synthetic unit-test placeholders remain safe.
    """
    try:
        st = path.stat()
    except OSError:
        return ""
    key = (str(path), st.st_mtime_ns, st.st_size)
    cached = _BASALT_ARCH_CACHE.get(key)
    if cached is not None:
        return cached
    arch = ""
    try:
        with open(path, "rb") as f:
            hdr = f.read(64)
            if len(hdr) < 24 or hdr[:8] != b"BASALTMF":
                _BASALT_ARCH_CACHE[key] = ""
                return ""
            ver, nsec, _total = struct.unpack("<IIQ", hdr[8:24])
            if ver != 2 or nsec == 0 or nsec > 1024:
                _BASALT_ARCH_CACHE[key] = ""
                return ""
            meta_off = meta_sz = 0
            for _ in range(nsec):
                ent = f.read(128)
                if len(ent) < 128:
                    break
                name = ent[:64].split(b"\0", 1)[0].decode("utf-8", "ignore")
                if name == "meta":
                    meta_off, meta_sz = struct.unpack("<QQ", ent[64:80])
                    break
            if meta_sz > 0 and meta_sz <= (64 << 20):
                f.seek(meta_off)
                raw = f.read(meta_sz)
                if meta_sz <= (1 << 20):
                    meta = json.loads(raw)
                    if isinstance(meta, dict):
                        val = meta.get("arch") or (
                            (meta.get("gguf_kv") or {}).get("general.architecture")
                            if isinstance(meta.get("gguf_kv"), dict) else ""
                        )
                        arch = str(val or "").strip().lower()
                else:
                    m = _BASALT_ARCH_RE.search(raw[:4096]) or _BASALT_GGUF_ARCH_RE.search(raw)
                    if m:
                        arch = m.group(1).decode("ascii", "ignore").strip().lower()
                    else:
                        meta = json.loads(raw)
                        if isinstance(meta, dict):
                            val = meta.get("arch") or (
                                (meta.get("gguf_kv") or {}).get("general.architecture")
                                if isinstance(meta.get("gguf_kv"), dict) else ""
                            )
                            arch = str(val or "").strip().lower()
    except (OSError, ValueError, struct.error):
        arch = ""
    if len(_BASALT_ARCH_CACHE) > 2048:
        _BASALT_ARCH_CACHE.clear()
    _BASALT_ARCH_CACHE[key] = arch
    return arch


def llm_server_basalt_ok(repo_id: str, pack: dict[str, Any]) -> bool:
    """Return True if a scanned `.basalt` pack is supported by `llm-server`."""
    arch = str(pack.get("arch") or "").strip().lower()
    if arch:
        return arch in LLM_SERVER_BASALT_ARCHS
    return bool(_LLM_SERVER_BASALT_NAME_RE.search(f"{repo_id}/{pack.get('name') or ''}"))


def gguf_sidecar_kind(path: str) -> str | None:
    """GGUF パスの「テキストモデルではない」種類: mmproj (ビジョン射影) /
    mtp (ドラフト sidecar、unsloth の MTP/ 等)。テキスト量子化の選択に出さない。"""
    base = os.path.basename(path).lower()
    if not base.endswith((".gguf", ".gguf_file")):
        return None
    if "mmproj" in base:
        return "mmproj"
    if base.startswith("mtp-") or "/mtp/" in path.lower():
        return "mtp"
    return None


def group_gguf_splits(gguf: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """スキャン済み GGUF 一覧 ({name, size}) の分割ファイルを 1 量子化にまとめる。
    name は先頭パーツ (エンジンは先頭を渡せば兄弟を読む)、size は合算、parts は個数。
    paths は分割実ファイルのリスト (snapshot からの相対 — 量子化単位の削除で消す対象)。
    分割でないファイルは paths = [name] (1 ファイル) で同じ形に揃える。"""
    groups: dict[str, dict[str, Any]] = {}
    for g in gguf:
        m = _GGUF_SPLIT_RE.match(g["name"])
        key = m.group(1) if m else g["name"]
        e = groups.get(key)
        if e is None:
            groups[key] = {"name": g["name"], "size": g["size"], "parts": 1,
                           "_first": g["name"], "paths": [g["name"]]}
        else:
            e["size"] += g["size"]
            e["parts"] += 1
            e["paths"].append(g["name"])
            if g["name"] < e["_first"]:
                e["_first"] = g["name"]
    out = []
    for e in groups.values():
        e["paths"].sort()
        out.append({"name": e["_first"], "size": e["size"], "parts": e["parts"],
                    "paths": e["paths"]})
    out.sort(key=lambda g: g["name"])
    return out


def classify_gguf_files(files: list[dict[str, Any]]) -> dict[str, Any]:
    """HF リポジトリのファイル一覧 ({path, size}) を GGUF 選択構造へ。
    配信者ごとにレイアウトが違う (ルート直下 / サブフォルダ / .gguf_file 命名)
    のでパス全体で判定する。テキスト量子化は分割をまとめて groups に、
    mmproj は companions に。ダウンロードは選択パスだけ (allow_patterns)。"""
    groups: dict[str, dict[str, Any]] = {}
    mmproj: list[dict[str, Any]] = []
    for f in files:
        path = str(f.get("path") or "")
        size = int(f.get("size") or 0)
        kind = gguf_sidecar_kind(path)
        if kind == "mmproj":
            mmproj.append({"path": path, "size": size})
            continue
        if kind is not None or not path.lower().endswith((".gguf", ".gguf_file")):
            continue
        m = _GGUF_SPLIT_RE.match(path)
        key = m.group(1) if m else path
        e = groups.get(key)
        if e is None:
            # 表示名はエンジンが読む .gguf 形 (.gguf_file は DL 後に symlink 準備)
            first = path[:-len(".gguf_file")] + ".gguf" if path.endswith(".gguf_file") else path
            groups[key] = {"name": first, "paths": [path], "size": size, "parts": 1}
        else:
            e["paths"].append(path)
            e["size"] += size
            e["parts"] += 1
    out = []
    for e in groups.values():
        e["paths"].sort()
        out.append(e)
    out.sort(key=lambda g: g["name"])

    def _mmproj_rank(f: dict[str, Any]) -> tuple:
        # エンジンの _TYPE_RANK (BF16 > F32 > F16) に合わせる。DL は先頭 1 つで十分
        base = os.path.basename(f["path"]).lower()
        t = 0 if "bf16" in base else 1 if "f32" in base else 2 if "f16" in base else 3
        return (t, f["path"].count("/"), f["path"])

    mmproj.sort(key=_mmproj_rank)
    return {"groups": out, "mmproj": mmproj}


class ModelError(Exception):
    """モデル管理 API のエラー (status は HTTP ステータスにそのまま使う)。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# スキャナ (app.py から移設。既存のキー形は保ち、size_bytes / mtime を足した)
# ---------------------------------------------------------------------------


def hf_hub_cache_dir() -> Path:
    """huggingface_hub の既定キャッシュパス解決 (HF_HUB_CACHE > HF_HOME > ~/.cache)。"""
    env = os.environ.get("HF_HUB_CACHE")
    if env:
        return Path(env).expanduser()
    home = os.environ.get("HF_HOME")
    base = Path(home).expanduser() if home else Path.home() / ".cache" / "huggingface"
    return base / "hub"


def dir_size(path: Path, max_files: int = _SIZE_MAX_FILES, *, local_only: bool = False) -> int:
    """ディレクトリ以下のファイルサイズ合計 (モデルの論理サイズ)。

    symlink は実体を辿るが、解決先が同じファイルは 1 回だけ数える — HF キャッシュは
    snapshots/ が blobs/ へのリンクなので、素朴に足すと二重計上になる。Xet 形式の
    共有 blob (repo 外へのリンク) も論理サイズには含まれる (ユーザーの「モデルの大きさ」)。
    local_only=True はリンクを数えない = そのディレクトリを削除したときに実際に
    解放されるバイト数 (共有 blob は HF キャッシュ側が管理するので含めない)。
    数え切れなければそこまでの合計 (概算で十分 — 削除前の確認表示用)。"""
    total = 0
    n = 0
    seen: set[Path] = set()
    try:
        for f in path.rglob("*"):
            if n >= max_files:
                break
            try:
                if not f.is_file():
                    continue
                if f.is_symlink():
                    if local_only:
                        continue
                    rp = f.resolve()
                    if rp in seen:
                        continue
                    seen.add(rp)
                    total += rp.stat().st_size
                else:
                    rp = f.resolve()
                    if rp in seen:
                        continue
                    seen.add(rp)
                    total += f.stat().st_size
                n += 1
            except OSError:
                continue
    except OSError:
        pass
    return total


def _dir_weights(d: Path, max_files: int = 400) -> tuple[bool, list[dict[str, Any]]]:
    """ディレクトリ直下の重みファイル (汎用重みの有無 + GGUF 一覧)。
    棚卸しの「モデル単位」判定と has_weights の実計算に使う。
    FreeToken (fork) の bank sidecar (.ftw) も重みとして数える。"""
    has_weights = False
    gguf: list[dict[str, Any]] = []
    try:
        for f in sorted(d.iterdir()):
            if not f.is_file():
                continue
            size = f.stat().st_size
            suf = f.suffix.lower()
            if suf in _WEIGHT_SUFFIXES or suf in _BANK_SUFFIXES:
                if size > _WEIGHT_MIN:
                    has_weights = True
            if suf == ".gguf":
                gguf.append({"name": f.name, "size": size})
            if len(gguf) >= max_files:
                break
    except OSError:
        pass
    return has_weights, gguf


def _prepare_gguf_file(f: Path) -> Path:
    """unsloth の Mainline_Support はテキスト GGUF を .gguf_file と名付ける。
    エンジンは .gguf を読む (fork docs: rename) ので、隣に .gguf symlink を用意
    (冪等・blob は触らない)。テキストがサブフォルダにある場合はルートの mmproj
    もそのフォルダへ symlink する (エンジンはテキストの隣で mmproj を探す)。"""
    alias = f.with_suffix(".gguf")
    try:
        if not alias.exists():
            alias.symlink_to(f.name)
        for mp in sorted(f.parent.parent.glob("*mmproj*.gguf")):
            link = f.parent / mp.name
            if not link.exists():
                link.symlink_to(os.path.relpath(mp, f.parent))
    except OSError:
        pass
    return alias


def _weights_in(d: Path, max_files: int = 400) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]], bool]:
    """モデルディレクトリの重み判定 (汎用重み + GGUF + Basalt pack + DIR 正体重み)。

    2 階層下まで見る (GGUF のサブフォルダは配信者ごとに違う: unsloth の
    Mainline_Support はルートに mmproj だけを置きテキストをサブフォルダに置く)。
    名前は d からの相対 (ネスト時は "sub/file" — ウィザードの pack パス結合
    snapshot + "/" + name がそのまま効く)。
    has_weights は「汎用重み」の有無 — .basalt は Basalt 専用 pack で他バック
    エンドは読めないため含めない (含めると FreeToken 等の「ダウンロード済み
    モデル」に basalt pack が漏れる)。mmproj / mtp sidecar はテキストモデル
    ではないため重みにも GGUF 一覧にも数えない。dir_weights は safetensors 等
    の DIR 正体重み (GGUF ファイル選択と併せて DIR 指定も出す判定)。
    hf 2.x の共有 blob (snapshots が hub/blobs への symlink) は is_file/stat が
    実体を辿るのでそのまま判定できる。"""
    has_weights = False
    dir_weights = False
    gguf: list[dict[str, Any]] = []
    basalt: list[dict[str, Any]] = []

    def scan_dir(sd: Path, prefix: str) -> None:
        nonlocal has_weights, dir_weights
        try:
            entries = sorted(sd.iterdir())
        except OSError:
            return
        for f in entries:
            try:
                if not f.is_file():
                    continue
                size = f.stat().st_size
            except OSError:
                continue
            if gguf_sidecar_kind(f.name) is not None:
                continue
            suf = f.suffix.lower()
            if suf == ".gguf_file":
                f = _prepare_gguf_file(f)
                suf = ".gguf"
            if size <= _WEIGHT_MIN:
                continue
            if suf in _WEIGHT_SUFFIXES:
                has_weights = True
            elif suf in _BANK_SUFFIXES:
                has_weights = True
            if suf in _DIR_WEIGHT_SUFFIXES:
                dir_weights = True
            if suf == ".gguf":
                gguf.append({"name": prefix + f.name, "size": size})
            if suf == ".basalt":
                basalt.append({"name": prefix + f.name, "size": size, "arch": _basalt_pack_arch(f)})
            if len(gguf) + len(basalt) >= max_files:
                return

    def walk(sd: Path, prefix: str, depth: int) -> None:
        scan_dir(sd, prefix)
        if depth >= 2 or len(gguf) + len(basalt) >= max_files:
            return
        try:
            subs = sorted(c for c in sd.iterdir() if c.is_dir() and not c.name.startswith("."))
        except OSError:
            return
        for c in subs[:64]:
            walk(c, prefix + c.name + "/", depth + 1)

    walk(d, "", 0)
    return has_weights, gguf, basalt, dir_weights


def _safetensors_metadata(p: Path) -> dict[str, str]:
    """safetensors の JSON ヘッダから __metadata__ を読む (無ければ {})。
    先頭の 8 バイト = ヘッダ長 (LE u64) の後に JSON が続く形式だけを読む
    (重み実体は読まない)。壊れた / 読めないファイルは空 dict。"""
    try:
        with open(p, "rb") as f:
            n = struct.unpack("<Q", f.read(8))[0]
            if n <= 0 or n > (1 << 24):
                return {}
            hdr = json.loads(f.read(n))
    except (OSError, ValueError, struct.error):
        return {}
    if not isinstance(hdr, dict):
        return {}
    md = hdr.get("__metadata__")
    return md if isinstance(md, dict) else {}


# LoRA / デルタの目印 (safetensors __metadata__ のキー)。r_lora / r_mix が
# 在れば LoRA 系デルタ、format が *_loop_* なら Strata の dual-coda loop 系。
_DELTA_META_KEYS = ("r_lora", "r_mix", "lora_alpha", "format")


def _detect_delta(d: Path) -> dict[str, Any] | None:
    """モデルディレクトリが LoRA / デルタパックかを safetensors メタデータで判定する。

    Qwen4-35B-A3B-Loop (0.1 GB) のように、ベースモデルの一部分だけを変える
    デルタ (metadata: format=strata_dual_coda_loop_v1 / r_lora / r_mix) が
    「BF16」などの量子化形式ラベルを付けて表示されていた (2026-12-06 報告)。
    判定できるのは safetensors の __metadata__ だけなので、重み 1 ファイルの
    ヘッダを読む (実体は読まない)。LoRA の目印が 1 つでも在れば delta dict、
    無ければ None (通常モデル)。"""
    try:
        files = sorted(f for f in d.iterdir()
                       if f.is_file() and f.suffix.lower() == ".safetensors")
    except OSError:
        return None
    if not files:
        return None
    md: dict[str, str] = {}
    for f in files[:2]:                    # 先頭 2 ファイルのメタデータだけ見る
        md.update(_safetensors_metadata(f))
    if not md:
        return None
    if any(k in md for k in ("r_lora", "r_mix", "lora_alpha")):
        kind = "lora"
    elif "loop" in str(md.get("format", "")).lower():
        kind = "loop"
    else:
        return None
    return {"kind": kind, "format": str(md.get("format") or ""),
            "source_model": str(md.get("source_model") or "")}


# Maya のモデル置き場で「モデルではない」構成要素ディレクトリ (drafter / vision エンコーダ)。
# これらは pack の付属物で、単独のモデルとして棚卸しに出さない (純正 maya.py の置き場規約)。
_MAYA_COMPONENT_DIRS = {"dspark", "vision", "mmproj"}

# Qwen4-35B-A3B (strata_control/qwen4_family.py) の置き場規約:
#   models/<FAMILY>/            … 家系フォルダ (qwen4_folder() = <models>/<FAMILY>)
#       shard1 (量子化ごと) / shard2 = PLE テーブル (全量子化共通) /
#       mmproj (全量子化共通) / trunk40 (量子化ごとの trunk view) /
#       expert-profile-40x256.bin (共通) / mtp-rt/ (共通のドラファ runtime)
#   packs/<FAMILY>-<quant>/     … 量子化ごとの pack (iq_pack 出力: dense.bin 等)
# family フォルダと pack は「同じモデルの別側面」なので、棚卸しでは家系 1 エントリに
# まとめ、pack は strata_packs として併記する (2026-12-05 報告: qwen4-35b-a3b と
# qwen4-35b-a3b-ud-q4_k_xl が別モデルに分かれていた)。共通ファイル (PLE / mmproj /
# expert-profile / mtp-rt) は家系エントリの shared として区分し、家系の削除と一緒に消える。
_QWEN4_FAMILY = "qwen4-35b-a3b"
_QWEN4_SHARED_FILES = frozenset({
    "mmproj-bf16.gguf",                       # vision エンコーダ (全量子化共通)
    "expert-profile-40x256.bin",              # expert profile (共通)
})
_QWEN4_SHARED_DIRS = frozenset({"mtp-rt", "mtp-bf16"})   # ドラファ runtime / 作業フォルダ
# shard2 (PLE テーブル) は全量子化で同じファイル名 (gguf_files() の shard2 が共通)。
_QWEN4_PLE_RE = re.compile(r"-00002-of-\d+\.gguf$", re.I)


def _qwen4_shared_kind(name: str) -> str | None:
    """家系フォルダ内のファイルが「全量子化共通」なら種類名、さもなくば None。
    (PLE shard2 / mmproj / expert-profile / mtp-rt は量子化によらず共通)"""
    low = name.lower()
    if _QWEN4_PLE_RE.search(low):
        return "ple"
    if low in _QWEN4_SHARED_FILES:
        return "shared"
    if low in _QWEN4_SHARED_DIRS:
        return "shared"
    return None


def _merge_qwen4_family(models: list[dict[str, Any]], sdd: Path | None) -> None:
    """Qwen4-35B-A3B の家系エントリ (models/<family>) と量子化ごとの pack
    (packs/<family>-<quant>) を 1 エントリにまとめ、共通ファイルを shared として区分する。

    家系フォルダが在らない (pack だけ残る等) 場合は何もしない — pack はそのまま
    独立エントリとして残す (消せる形で見せる方が安全)。合流した pack は家系の
    strata_packs として併記し、削除対象 (paths) にも足すので家系の削除と一緒に消える。
    共通ファイル (PLE / mmproj / expert-profile / mtp-rt) は家系エントリの shared に
    載せ、容量は家系の size_bytes に含めたまま (実体は家系フォルダ内) なので
    フォルダごと消え、shared の削除は家系の削除に従属する。"""
    if sdd is None:
        return
    fam_dir = (sdd / "models" / _QWEN4_FAMILY).resolve()
    if not fam_dir.is_dir():
        return
    fam = next((m for m in models if m.get("source") == "strata-data"
                and Path(str(m.get("path") or "")).resolve() == fam_dir), None)
    if fam is None:
        return
    # 家系フォルダ内の共通ファイルを shared に区分 (PLE / mmproj / expert-profile / mtp-rt)。
    # 容量は fam の size_bytes に既含 (dir_size がフォルダ全体を数える) ので、
    # ここでは「どのファイルが共通か」のラベルだけ付ける。
    shared: list[dict[str, Any]] = []
    try:
        for f in sorted(fam_dir.iterdir()):
            kind = _qwen4_shared_kind(f.name)
            if kind is None:
                continue
            try:
                size = f.stat().st_size if f.is_file() else dir_size(f)
            except OSError:
                size = 0
            shared.append({"name": f.name, "kind": kind, "size_bytes": size,
                           "path": str(f)})
    except OSError:
        pass
    if shared:
        fam["shared"] = shared
    # 家系エントリの「量子化単位で削除」リストから共通ファイル / 派生ファイルを除く。
    # mmproj (vision) / trunk40 (trunk view) / shard2 (PLE) は量子化そのものではなく、
    # 消すと家系が壊れる (mmproj / expert-profile / mtp-rt は共通、trunk40 / shard2 は
    # shard1 から作り直すべき派生物)。shared に載せた分はここからも外す。
    shared_names = {s["name"].lower() for s in shared}
    def _is_shared_or_derived(g: dict[str, Any]) -> bool:
        n = str(g.get("name") or "")
        if n.lower() in shared_names or _qwen4_shared_kind(n):
            return True
        if re.match(r"^trunk\d+", n, re.I):     # trunk40.gguf 等の trunk view (派生)
            return True
        return False
    fam["gguf"] = [g for g in (fam.get("gguf") or []) if not _is_shared_or_derived(g)]
    # packs/<family>-<quant> を家系エントリへ合流させる。
    packs_dir = (sdd / "packs").resolve()
    if packs_dir.is_dir():
        prefix = _QWEN4_FAMILY + "-"
        for m in list(models):
            if m.get("source") != "strata-data":
                continue
            p = Path(str(m.get("path") or ""))
            if p.parent != packs_dir or not p.name.startswith(prefix):
                continue
            # pack は家系の strata_packs として併記し、独立エントリから外す。
            # 削除は家系エントリから (paths に pack を足す) — 家系の削除と一緒に消える。
            fam.setdefault("strata_packs", []).append({
                "name": p.name, "path": str(p), "size_bytes": m.get("size_bytes") or 0,
                "gguf": m.get("gguf") or [], "mtime": m.get("mtime") or 0,
            })
            fam["paths"] = list(fam.get("paths") or []) + [str(p)]
            fam["size_bytes"] = int(fam.get("size_bytes") or 0) + int(m.get("size_bytes") or 0)
            # pack の参照 config / 稼働中も家系側へ寄せる (削除ガードのため)
            for cfg in m.get("affected_configs") or []:
                if cfg not in (fam.get("affected_configs") or []):
                    fam.setdefault("affected_configs", []).append(cfg)
            if m.get("running"):
                fam["running"] = True
            for u in m.get("used_by") or []:
                if u not in (fam.get("used_by") or []):
                    fam.setdefault("used_by", []).append(u)
            models.remove(m)


def scan_pack_dirs(droot: Path, *, skip_names: frozenset[str] = frozenset(),
                   max_depth: int = 4) -> list[dict[str, Any]]:
    """データフォルダを「モデル単位」のディレクトリまで辿って一覧化する。

    モデル単位 = 直下に重みファイル (gguf / safetensors 等) を持つディレクトリ。
    一度モデル単位を見つけたらその中は辿らない (Maya の pack メタデータ
    <quant>/maya-ds4/ や Strata の pack/ を二重エントリにしない)。
    Maya は models/<org>/<quant>/ に重みが置かれるため、org 直下 (重み無し) は
    潜って quant 単位で出す — org 丸ごとの巨大エントリにしない。
    skip_names (drafter / vision 等の構成要素) はモデルとして出さない。"""
    out: list[dict[str, Any]] = []
    if not droot.is_dir():
        return out

    def walk(d: Path, depth: int) -> None:
        try:
            children = sorted(d.iterdir())
        except OSError:
            return
        has_weights, gguf = _dir_weights(d)
        if has_weights and d != droot:
            try:
                mtime = d.stat().st_mtime
            except OSError:
                mtime = 0
            out.append({"path": str(d), "name": str(d.relative_to(droot)),
                        "has_weights": True, "gguf": group_gguf_splits(gguf),
                        "size_bytes": dir_size(d), "mtime": mtime})
            return                      # モデル単位の中 (pack メタデータ等) は辿らない
        if depth >= max_depth:
            return
        for c in children:
            if c.is_dir() and c.name.lower() not in skip_names:
                walk(c, depth + 1)

    walk(droot, 0)
    out.sort(key=lambda m: m["mtime"], reverse=True)
    return out


def _bank_meta(sidecar: Path) -> dict[str, Any]:
    """bank sidecar (<model>-ftw-banks[-tp{size}r{rank}]) の freetoken_weight.json を読む。
    元 checkpoint (source_model_path) / TP ([rank, size]) / 記憶容量 (total_bytes) だけ —
    読めなければ空 dict。"""
    idx = sidecar / _BANK_INDEX
    try:
        doc = json.loads(idx.read_text("utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    out: dict[str, Any] = {}
    src = doc.get(_BANK_SOURCE_KEY)
    if isinstance(src, str) and src.strip():
        out["source"] = src.strip()
    tp = doc.get(_BANK_TP_KEY)
    if isinstance(tp, list) and len(tp) == 2 and all(isinstance(v, int) for v in tp):
        out["tp"] = [int(tp[0]), int(tp[1])]
    tot = doc.get("total_bytes")
    if isinstance(tot, int) and tot > 0:
        out["total_bytes"] = tot
    return out


def _bank_source_dir(sidecar: Path, meta: dict[str, Any]) -> str:
    """sidecar が元にする checkpoint のパス。

    freetoken_weight.json の source_model_path を最優先 (エンジンが実際に読んだ
    パス = フォルダ名が <>--<> で無かったり FREETOKEN_BANKS_DIR で別置きでも
    正しい)。読めなければフォルダ名の命名規則 (<model>-ftw-banks[-tp{size}r{rank}]、
    freetoken engine.py の _disk_banks_dir) を逆算する。"""
    src = str((meta or {}).get("source") or "").strip()
    if src:
        return src
    return ""


def _bank_dir_name(name: str) -> str:
    """sidecar のフォルダ名から元モデルのフォルダ名を逆算する (無ければ "")。"""
    base = _BANK_TP_SUFFIX_RE.sub("", name)
    return _BANK_DIR_RE.sub("", base) if _BANK_DIR_RE.search(base) else ""


def scan_data_models(models_root: Path, max_files: int = 400) -> list[dict[str, Any]]:
    """setup.sh / UI が <data>/models/<org>--<name> へ置いたモデルを一覧化する。
    scan_hf_cache と同じ形のレコード (snapshot はフォルダそのもの)。
    HF キャッシュ形式 (models--org--name、hf download CLI 等が置く) が混在して
    いたら snapshots を同じ規則で解決する (重みは snapshots/<rev>/ の下)。

    置き場には hf 2.x の内部 (.locks / blobs / CACHEDIR.TAG) と、エンジンが
    checkpoint の隣へ置く bank sidecar (<model>-ftw-banks*) も並ぶ。どちらも
    モデルではないため、独立したエントリにはしない (2026-12-05 報告: .locks と
    blobs が「モデル」として一覧に並び、bank sidecar が 32-64 GB のモデルに
    混入していた)。sidecar は元モデルの bank として 1 本に合流させ、容量は
    実体 (bank) を含めて数える。"""
    out: list[dict[str, Any]] = []
    if not models_root.is_dir():
        return out
    banks: list[dict[str, Any]] = []
    root_s = str(models_root)
    for d in models_root.iterdir():
        if not d.is_dir():
            continue
        name = d.name
        if name.startswith("models--"):
            m = _hf_repo_entry(d, max_files)
            if m is not None:
                out.append({**m, "source": "data", "banks": []})
            continue
        if name in _HF_INTERNAL_NAMES or name == _CACHEDIR_TAG:
            continue                                   # hf の内部 / 目印はモデルではない
        if _bank_dir_name(name):
            banks.append(_bank_entry(d, name, models_root, max_files))
            continue
        has_weights, gguf, basalt, dir_weights = _weights_in(d, max_files)
        try:
            mtime = d.stat().st_mtime
        except OSError:
            continue
        rec = {"repo_id": d.name.replace("--", "/", 1), "snapshot": str(d),
               "revision": "", "has_weights": has_weights,
               "gguf": group_gguf_splits(gguf), "dir_weights": dir_weights,
               "basalt": basalt, "source": "data", "mtime": mtime,
               "size_bytes": dir_size(d), "banks": []}
        delta = _detect_delta(d)
        if delta:
            rec["delta"] = delta
        out.append(rec)
    # sidecar を元モデルの「bank 付き」エントリへ合流させる。元が在らない sidecar
    # (手前のモデルを消した後 etc) は単独エントリとして残す — bank だけ残って
    # 容量が見えなくなるより、消せる形で見せる方が安全。
    hosts = {str(m["snapshot"]): m for m in out}
    for b in banks:
        src = str(b.get("source_of") or "")
        host = hosts.get(src)
        if host is not None:
            host["banks"].append(b)
            host["size_bytes"] = int(host["size_bytes"]) + int(b["size_bytes"])
            continue
        # 置き場の外 (FREETOKEN_BANKS_DIR 等) を指す sidecar は、フォルダ名の
        # 逆算先が同じ置き場ならそちらへ寄せる
        guess = str(models_root / _bank_dir_name(str(b.get("name") or "")))
        host = hosts.get(guess)
        if host is not None:
            host["banks"].append(b)
            host["size_bytes"] = int(host["size_bytes"]) + int(b["size_bytes"])
            continue
        # 元モデルが置き場に無い (消した / 別置き) sidecar は単独エントリとして残す。
        # repo_id は元 checkpoint のフォルダ名 (パスそのものでなく basename) から
        # 決める — 置き場外を指していても <org>--<name> の形を崩さない。
        orphan_name = (Path(src).name if src
                       else _bank_dir_name(str(b.get("name") or "")))
        out.append({"repo_id": orphan_name.replace("--", "/", 1),
                    "snapshot": str(b["path"]), "revision": "",
                    "has_weights": bool(b["has_weights"]), "gguf": b["gguf"],
                    "dir_weights": bool(b["dir_weights"]), "basalt": b["basalt"],
                    "source": "data", "mtime": b["mtime"],
                    "size_bytes": b["size_bytes"], "banks": [],
                    "bank_of": src or root_s})
    out.sort(key=lambda m: m["mtime"], reverse=True)
    return out


def _bank_entry(d: Path, name: str, models_root: Path,
                max_files: int) -> dict[str, Any]:
    """bank sidecar 1 フォルダのメタデータ (scan_data_models が host エントリへ
    合流させる。単独で一覧には出さない)。"""
    meta = _bank_meta(d)
    src = _bank_source_dir(d, meta) or str(models_root / _bank_dir_name(name))
    has_weights, gguf, basalt, dir_weights = _weights_in(d, max_files)
    try:
        mtime = d.stat().st_mtime
    except OSError:
        mtime = 0
    return {"path": str(d), "name": name, "source_of": src, "mtime": mtime,
            "size_bytes": dir_size(d), "has_weights": has_weights,
            "gguf": group_gguf_splits(gguf), "dir_weights": dir_weights,
            "basalt": basalt, "tp": meta.get("tp") or [],
            "total_bytes": meta.get("total_bytes") or 0}


def _hf_repo_entry(d: Path, max_files: int = 400) -> dict[str, Any] | None:
    """HF キャッシュの models--org--name ディレクトリ 1 件 -> モデルレコード。
    snapshots が無ければ None。scan_hf_cache と scan_data_models (データフォルダに
    HF キャッシュ形式が混在するケース) の共通解決。"""
    repo_id = d.name[len("models--"):].replace("--", "/", 1)
    snaps_dir = d / "snapshots"
    if not snaps_dir.is_dir():
        return None
    refs: dict[str, str] = {}
    refs_dir = d / "refs"
    if refs_dir.is_dir():
        for rf in refs_dir.rglob("*"):        # refs/pr/1 のような入れ子ブランチにも対応
            try:
                if rf.is_file():
                    refs[str(rf.relative_to(refs_dir))] = rf.read_text().strip()
            except OSError:
                continue
    snaps = [s for s in snaps_dir.iterdir() if s.is_dir()]
    if not snaps:
        return None
    def snap_mtime(s: Path) -> float:
        try:
            return s.stat().st_mtime
        except OSError:
            return 0
    snaps.sort(key=snap_mtime, reverse=True)
    wanted = refs.get("main") or refs.get("master")
    preferred = next((s for s in snaps if wanted and s.name.startswith(wanted)), None)
    # 全 snapshot を評価して「重みのあるもの」を選ぶ。refs/main が空 /
    # config だけの snapshot を指していても、別 rev に重みがあればそちらを
    # 出す — プロファイルが旧 rev の snapshot で稼働中なのに一覧に出ない
    # (2026-11-18 報告) を防ぐ。重みがどこにも無ければ従来どおり
    # refs/main 優先 / mtime 最新 (config だけの repo も一覧には残す)。
    evaluated = [(s, *_weights_in(s, max_files)) for s in snaps]
    with_weights = [t for t in evaluated if t[1] or t[2] or t[3]]
    if with_weights:
        chosen, has_weights, gguf, basalt, dir_weights = next(
            (t for t in with_weights if preferred is not None and t[0] == preferred),
            with_weights[0])
    else:
        chosen = preferred or snaps[0]
        has_weights, gguf, basalt, dir_weights = next(t[1:] for t in evaluated if t[0] == chosen)
    revision = next((k for k, v in refs.items() if chosen.name.startswith(v)), None) or chosen.name[:10] or "main"
    rec = {
        "repo_id": repo_id,
        "snapshot": str(chosen),
        "revision": revision,
        "has_weights": has_weights,
        "gguf": group_gguf_splits(gguf),
        "dir_weights": dir_weights,
        "basalt": basalt,
        "size_bytes": dir_size(d),
        "mtime": snap_mtime(chosen),
        "banks": [],
    }
    delta = _detect_delta(chosen)
    if delta:
        rec["delta"] = delta
    return rec


def scan_hf_cache(base: Path | None = None, max_files: int = 400) -> dict[str, Any]:
    """HF Hub キャッシュの models--org--name からモデル一覧を構築する。"""
    base = base or hf_hub_cache_dir()
    result: dict[str, Any] = {"cache_dir": str(base), "exists": base.is_dir(), "models": []}
    if not base.is_dir():
        return result
    entries: list[tuple[float, dict[str, Any]]] = []
    for d in base.iterdir():
        if not d.is_dir() or not d.name.startswith("models--"):
            continue
        m = _hf_repo_entry(d, max_files)
        if m is not None:
            entries.append((m["mtime"], m))
    entries.sort(key=lambda t: t[0], reverse=True)
    result["models"] = [m for _, m in entries]
    return result


def profile_cache_misses(root: Path, profiles: list[dict[str, Any]],
                         cache_base: Path, known: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """プロファイルが HF キャッシュ配下を参照しているのにスキャンが拾わなかった
    モデルの保険エントリ (一覧 API 専用)。

    「稼働中プロファイルが .cache からロードできているのに、プロファイル作成 /
    セットアップのダウンロード済み一覧に出ない」(2026-11-18 報告) への最終防衛線。
    scan_hf_cache は models--* / snapshots 規約を見るが、local_dir 配置等で
    規約から外れた置き場でも、プロファイルが実際に使える重みディレクトリなら
    一覧に出す。重みが実在するディレクトリだけを対象にする (空参照は出さない)。
    削除単位の解決は棚卸し (build_inventory) の責務なのでここには含めない。"""
    base = cache_base.resolve()
    known_paths = {str(m.get("snapshot") or "") for m in known}
    known_repos = {str(m.get("repo_id") or "") for m in known}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in profiles:
        for ref in profile_model_refs(root, p):
            rp = Path(ref).expanduser()
            if rp.is_file():
                rp = rp.parent
            try:
                rel = rp.resolve().relative_to(base)
            except (ValueError, OSError):
                continue
            if not rp.is_dir() or str(rp) in known_paths or str(rp) in seen:
                continue
            has_weights, gguf, basalt, dir_weights = _weights_in(rp)
            if not (has_weights or gguf or basalt):
                continue
            parts = rel.parts
            if not parts:
                continue
            if parts[0].startswith("models--"):
                repo_id = parts[0][len("models--"):].replace("--", "/", 1)
            else:
                repo_id = "/".join(parts[:2]) if len(parts) >= 2 else parts[0]
            if repo_id in known_repos:
                continue        # 同 repo が既に一覧にあればそれで足りる
            seen.add(str(rp))
            try:
                mtime = rp.stat().st_mtime
            except OSError:
                mtime = 0
            out.append({"repo_id": repo_id, "snapshot": str(rp), "revision": "",
                        "has_weights": has_weights, "gguf": group_gguf_splits(gguf),
                        "dir_weights": dir_weights, "basalt": basalt,
                        "source": "cache", "mtime": mtime, "size_bytes": dir_size(rp)})
    out.sort(key=lambda m: m["mtime"], reverse=True)
    return out


# ---------------------------------------------------------------------------
# モデル置き場の解決
# ---------------------------------------------------------------------------


def strata_data_dir(root: Path) -> Path | None:
    """Strata のデータフォルダ (純正 setup.py の load_settings と同じ解決)。
    表の読み出し (strata_setup.load_options) は 60s キャッシュ済み subprocess なので
    棚卸しのたびに叩いても安い。未 clone / 失敗時は data/Strata-data (launcher の
    置き場) を先に見て、旧 module 隣接の残骸もフォールバックで拾う。"""
    mod = root / "module/strata"
    try:
        opts = strata_setup.load_options(mod)
        dd = str((opts.get("pc") or {}).get("data_dir") or "").strip()
        if dd:
            return Path(dd)
    except Exception:  # noqa: BLE001 — 表が読めなくても棚卸し全体は止めない
        pass
    for cand in (root / "data/Strata-data", mod.parent / "Strata-data",
                 root / "module/Strata-data"):
        if cand.is_dir():
            return cand
    return None


def maya_data_dir(root: Path) -> Path:
    """Maya のデータフォルダ (launcher の置き場 = data/Maya-data。
    maya.py へは --models-dir で渡す。旧 clone 隣接からの移行は datadir)。"""
    return root / "data" / "Maya-data"


def model_data_roots(root: Path) -> list[tuple[str, Path]]:
    """model_data を持つバックエンドの (backend_id, models ルート) 一覧。"""
    out: list[tuple[str, Path]] = []
    for bid, b in BACKENDS.items():
        if not b.get("model_data"):
            continue
        mr = fork_model_root(root, backend_for(root, bid))
        if mr is not None:
            out.append((bid, mr))
    return out


def _config_refs(module_dir: Path, prefix: str) -> list[dict[str, Any]]:
    """strata-<model>.json / maya-<model>.json の重み参照だけを読む。
    config JSON はプロファイル側の設定なので棚卸しエントリにはしない —
    重み削除ガードの「この重みを参照している config」突合 (affected_configs) 用。"""
    out: list[dict[str, Any]] = []
    if not module_dir.is_dir():
        return out
    if prefix == "strata":
        files = [Path(c["file"]) for c in strata_setup.installed_configs(module_dir)]
    else:
        files = []
        for p in sorted(module_dir.glob(f"{prefix}-*.json")):
            try:
                data = json.loads(p.read_text("utf-8", errors="replace"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or ("exe" not in data and "args" not in data):
                continue
            files.append(p)
    for p in files:
        out.append({"path": str(p),
                    "weight_paths": [str(w) for w in config_weight_paths(p)]})
    return out


def config_weight_paths(cfg_file: Path) -> list[Path]:
    """config JSON が参照する重みパス (weights_status と同じ参照パターン)。
    削除ガードの「この重みを参照している config / プロファイル」突合に使う。"""
    try:
        data = json.loads(cfg_file.read_text("utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    args = data.get("args") or []
    refs: list[Path] = []

    def add(p: Path) -> None:
        if p not in refs:       # vision.model が --native と同じファイルを指すことがある
            refs.append(p)

    for i, a in enumerate(args[:-1]):
        if str(a) in ("--native", "--model", "--gguf", "-m", "--pack"):
            add(Path(str(args[i + 1])))
    v = data.get("vision") or {}
    if isinstance(v, dict):
        for k in ("model", "mmproj"):
            if v.get(k):
                add(Path(str(v[k])))
    if data.get("tokenizer"):
        add(Path(str(data["tokenizer"])))
    return refs


# ---------------------------------------------------------------------------
# プロファイルのモデル参照
# ---------------------------------------------------------------------------


def _launch_json_refs(path: Path) -> list[str]:
    """起動 JSON (freetoken 系: {python, argv, ...}) のモデル参照。"""
    try:
        doc = json.loads(path.read_text("utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict):
        return []
    argv = [str(a) for a in (doc.get("argv") or [])]
    out: list[str] = []
    for i, a in enumerate(argv[:-1]):
        if a in ("--model-path", "--model", "--gguf", "-m"):
            out.append(argv[i + 1])
    return out


def _config_json_refs(path: Path) -> list[str]:
    """エンジン config JSON のモデル参照。strata / maya 形 (args) と
    basalt 形 (models[].model) の両方を読む。"""
    try:
        doc = json.loads(path.read_text("utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict):
        return []
    out: list[str] = []
    args = doc.get("args")
    if isinstance(args, list):
        for i, a in enumerate(args[:-1]):
            if str(a) in ("--native", "--model", "--gguf", "-m", "--pack"):
                out.append(str(args[i + 1]))
        v = doc.get("vision") or {}
        if isinstance(v, dict):
            out += [str(v[k]) for k in ("model", "mmproj") if v.get(k)]
        if doc.get("tokenizer"):
            out.append(str(doc["tokenizer"]))
    models = doc.get("models")
    if isinstance(models, list):
        for m in models:
            if isinstance(m, dict):
                out += [str(m[k]) for k in ("model", "tokenizer") if m.get(k)]
    return out


def profile_model_refs(root: Path, profile: dict[str, Any]) -> set[str]:
    """プロファイルが参照するモデルパスの集合 (絶対パス文字列)。
    values.model / model_path 直書き + 起動 JSON / config JSON 経由の参照。"""
    values = profile.get("values") or {}
    out: set[str] = set()

    def add(v: Any) -> None:
        s = str(v or "").strip()
        if not s:
            return
        p = Path(s).expanduser()
        out.add(str(p if p.is_absolute() else (root / p)))

    for k in ("model", "model_path"):
        add(values.get(k))
    cfg = str(values.get("config") or "").strip()
    if cfg:
        p = Path(cfg).expanduser()
        cp = p if p.is_absolute() else root / p
        out.add(str(cp))
        bid = str(profile.get("backend") or "")
        if bid in ("freetoken", "freetoken-fork"):
            for r in _launch_json_refs(cp):
                add(r)
        else:
            for r in _config_json_refs(cp):
                add(r)
    return out


def _path_matches(ref: str, entry_path: str) -> bool:
    """参照 ref がエントリ (ファイル/ディレクトリ) を指すか。
    完全一致 / ref がエントリ配下 / エントリが ref 配下 (ディレクトリ指定) のいずれか。"""
    if ref == entry_path:
        return True
    return ref.startswith(entry_path.rstrip("/") + "/") or entry_path.startswith(ref.rstrip("/") + "/")


# ---------------------------------------------------------------------------
# 棚卸し
# ---------------------------------------------------------------------------


def _repo_backends(m: dict[str, Any], catalogs: dict[str, list[dict[str, Any]]]) -> list[str]:
    """repo エントリが「対応している」バックエンド = 各バックエンドの対応モデル表
    (clone 内 docs/models.md / 静的 model_list) に repo id が掲載されているもの。

    「読める形式」と「モデル対応」は別 (2026-12-05 指摘): .gguf / safetensors を
    読めるだけでは、そのエンジンがモデルのアーキテクチャを実際に積んでいるとは
    言えない (例: Qwen4-35B-A3B は model_type qwen4_moe で、vLLM / SGLang /
    llama.cpp の registry には qwen4exp しか無く、公式 FreeToken の known-good 表
    にも無い)。よって here では形式から導かない — カタログ掲載が唯一の根拠。
    形式情報は formats (GGUF / safetensors 等) に残す。"""
    repo = str(m.get("repo_id") or "").lower()
    bids: list[str] = []
    for bid, entries in catalogs.items():
        if any(str(e.get("repo_id") or "").lower() == repo for e in entries):
            bids.append(bid)
    return [b for b in BACKENDS if b in bids]   # BACKENDS の順で安定に


def _annotate_gguf_refs(gguf: list[dict[str, Any]], snap: str,
                        prefs: list[tuple[dict[str, Any], set[str]]]) -> None:
    """GGUF 量子化グループに「その量子化を参照しているプロファイル」を付记する。

    1 repo に全量子化が入る GGUF (unsloth 等) で、プロファイルが参照するのは
    「その量子化のファイル」だけ。repo 丸ごとで照合すると全量子化のカードに参照
    プロファイルが出てしまう (2026-12-06 報告)。各グループの実ファイルパス
    (snap からの相対) を解決し、参照がそのグループに収まるプロファイルだけを
    g["used_by"] として立てる。量子化が 1 つに絞れない (パス不明) 場合は付记しない。"""
    snap_p = Path(snap)
    for g in gguf:
        gp = [str(p) for p in (g.get("paths") or []) if str(p)]
        if not gp:
            continue
        abs_paths = [str(snap_p / rel) for rel in gp]
        out: list[dict[str, Any]] = []
        for p, refs in prefs:
            if any(_path_matches(r, ep) for r in refs for ep in abs_paths):
                out.append({"id": p.get("id"), "name": p.get("name") or "",
                            "backend": p.get("backend") or ""})
        g["used_by"] = out


def _fmt_list(m: dict[str, Any]) -> list[str]:
    fmt: list[str] = []
    if m.get("gguf"):
        fmt.append("GGUF")
    if m.get("basalt"):
        fmt.append("Basalt pack")
    if m.get("has_weights"):
        fmt.append("safetensors 等")
    if m.get("banks"):
        fmt.append("FTW expert banks")
    return fmt


def build_inventory(root: Path, profiles: list[dict[str, Any]],
                    sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """全バックエンドのモデル棚卸し。models (エントリ) / backends (対応モデル表) /
    dirs (置き場) / disks (空き容量) を返す。"""
    root = root.resolve()
    catalogs: dict[str, list[dict[str, Any]]] = {
        bid: supported_models(root, backend_for(root, bid)) for bid in BACKENDS
    }
    # プロファイル参照と稼働中セッション (削除ガードと used_by の材料)
    prefs = [(p, profile_model_refs(root, p)) for p in profiles]
    live = [s for s in sessions if s.get("status") in ("running", "starting", "stopping")]

    def used_by(paths: list[str]) -> list[dict[str, Any]]:
        out = []
        for p, refs in prefs:
            if any(_path_matches(r, ep) for r in refs for ep in paths):
                out.append({"id": p.get("id"), "name": p.get("name") or "",
                            "backend": p.get("backend") or ""})
        return out

    def running(ub: list[dict[str, Any]], paths: list[str]) -> bool:
        ids = {u["id"] for u in ub}
        for s in live:
            if s.get("profile_id") in ids:
                return True
            for tok in (s.get("argv") or []):
                t = str(tok)
                if any(_path_matches(t, ep) for ep in paths):
                    return True
        return False

    models: list[dict[str, Any]] = []

    def add_repo(m: dict[str, Any], source: str, owner: str = "") -> None:
        snap = str(m.get("snapshot") or "")
        # bank sidecar (<model>-ftw-banks*) は元モデルの派生物なので独立した
        # エントリにせず、このエントリの banks として併記する (削除もここから)。
        banks = [b for b in (m.get("banks") or []) if isinstance(b, dict)]
        bank_paths = [str(b.get("path") or "") for b in banks if b.get("path")]
        ub = used_by([snap, *bank_paths])
        # 量子化ごとにサブフォルダが分かれる GGUF repo (unsloth 等) では、各量子化
        # グループに「その量子化を参照しているプロファイル」を付记する (2026-12-06
        # 報告)。UI は量子化カードで g.used_by を使い、repo 全体の used_by は
        # 削除ガード (エントリ全体を参照プロファイルが掴んでいないか) に残す。
        gguf_groups = [g for g in (m.get("gguf") or []) if isinstance(g, dict)]
        if gguf_groups:
            _annotate_gguf_refs(gguf_groups, snap, prefs)
        # HF キャッシュは repo ディレクトリ全体 (models--org--name) を削除単位にする。
        # snapshot だけ消すと実体の blobs が残って容量が解放されないため。
        # bank は checkpoint の隣 (別フォルダ) なので、モデルと一緒に消す対象に足す。
        del_paths = ([str(Path(snap).parent.parent)] if source == "cache"
                     else [snap, *bank_paths])
        models.append({
            "id": f"{source}:{m['repo_id']}" if source == "cache" else f"data:{snap}",
            "kind": "repo", "source": source, "owner": owner,
            "name": str(m.get("repo_id") or ""), "repo_id": str(m.get("repo_id") or ""),
            "path": snap, "paths": del_paths,
            "revision": str(m.get("revision") or ""),
            "size_bytes": int(m.get("size_bytes") or 0), "mtime": m.get("mtime") or 0,
            "has_weights": bool(m.get("has_weights")),
            "gguf": m.get("gguf") or [], "basalt": m.get("basalt") or [],
            "formats": _fmt_list(m),
            "delta": m.get("delta") or None,
            "banks": banks,
            "backends": _repo_backends(m, catalogs),
            "used_by": ub, "running": running(ub, [snap, *bank_paths]),
            "note": "",
        })

    # 1) HF キャッシュ
    cache = scan_hf_cache()
    for m in cache["models"]:
        add_repo(m, "cache")
    # 2) model_data (FreeToken fork の Freetoken-data 等)
    data_roots = model_data_roots(root)
    for bid, mr in data_roots:
        for m in scan_data_models(mr):
            add_repo(m, "data", owner=bid)

    # 3) Strata / Maya の起動 config JSON はエントリにしない (プロファイル側の設定 =
    #    プロファイル管理の責務)。重みの削除ガード (affected_configs) のためだけ読む。
    cfg_groups: list[tuple[str, Path]] = []
    st_mods = [root / "module/strata"]
    for cand in (root / "module/fork/strata", root / "module/fork/Strata"):
        if cand.is_dir():
            st_mods.append(cand)
            break
    for mod in st_mods:
        cfg_groups.append(("strata", mod))
    cfg_groups.append(("maya", root / "module/maya"))

    cfg_refs: list[dict[str, Any]] = []
    for prefix, mod in cfg_groups:
        cfg_refs += _config_refs(mod, prefix)

    # 4) データフォルダ直下の重み (config が無いものも見えるように)。
    #    モデル単位まで潜る: Maya は models/<org>/<quant>/ に重みが在るため
    #    org 丸ごとではなく quant / pack 単位で出す (2026-11-16: org 直下だけを
    #    見て 284GB の巨大エントリ 1 件になり、ダウンロードしたモデルが
    #    正しく表示できていなかった)。drafter / vision の構成要素はモデルに出さない。
    dir_groups: list[tuple[str, Path, list[str], str]] = []
    sdd = strata_data_dir(root)
    if sdd is not None:
        for sub in ("models", "packs"):
            dir_groups.append(("strata-data", sdd / sub, ["strata", "strata-fork"], sub))
    mdd = maya_data_dir(root)
    dir_groups.append(("maya-data", mdd / "models", ["maya"], "models"))
    for source, droot, bids, _sub in dir_groups:
        # symlink 経由の module でも参照パス (絶対実パス) と突合できるよう実体化する
        droot = droot.resolve()
        if not droot.is_dir():
            continue
        skip = frozenset(_MAYA_COMPONENT_DIRS) if source == "maya-data" else frozenset()
        for pk in scan_pack_dirs(droot, skip_names=skip):
            p = pk["path"]
            ub = used_by([p])
            affected = [Path(c["path"]).name for c in cfg_refs
                        if any(_path_matches(wp, p) for wp in c["weight_paths"])]
            models.append({
                "id": f"{source}:{p}", "kind": "dir", "source": source, "owner": "",
                "name": pk["name"], "repo_id": "", "path": p, "paths": [p],
                "revision": "", "size_bytes": pk["size_bytes"], "mtime": pk["mtime"],
                "has_weights": pk["has_weights"], "gguf": pk["gguf"], "basalt": [],
                "formats": ["Strata pack" if source == "strata-data" else "Maya pack"],
                "backends": list(bids),
                "used_by": ub, "running": running(ub, [p]),
                "affected_configs": affected,
                "note": ("参照している設定 JSON: " + ", ".join(affected)) if affected else "",
            })

    # 4b) Qwen4-35B-A3B の家系フォルダと量子化ごとの pack を 1 エントリにまとめる。
    #     setup.py の置き場 (qwen4_folder / gguf_pack_name) では models/<family> が
    #     家系 (共通ファイル + 量子化ごとの shard1 / trunk view)、packs/<family>-<quant>
    #     が量子化ごとの pack。同じモデルの別側面なので家系エントリへ合流させ、
    #     共通ファイル (PLE / mmproj / expert-profile / mtp-rt) は shared として区分する。
    _merge_qwen4_family(models, sdd)

    models.sort(key=lambda m: (-(m.get("mtime") or 0), m["name"]))

    # バックエンド別の対応モデル表 (ダウンロード済み判定付き)。
    # repo エントリに加え Strata-data の dir エントリも repo_id 換算で突合する
    # (名前 <org>--<name> は HF の <org>/<name> と同じモデル。重みがデータフォルダに
    #  在っても HF キャッシュに無いだけで「未取得」扱っていた 2026-11-16 の不具合)。
    by_repo: dict[str, dict[str, Any]] = {}
    for m in models:
        if m["kind"] == "repo":
            by_repo.setdefault(m["repo_id"].lower(), m)
        elif m["kind"] == "dir" and m["source"] == "strata-data" and m["has_weights"]:
            by_repo.setdefault(m["name"].replace("--", "/", 1).lower(), m)
    backends: list[dict[str, Any]] = []
    for bid, b in BACKENDS.items():
        bb = backend_for(root, bid)
        entries = []
        for sm in catalogs[bid]:
            repo = str(sm.get("repo_id") or "")
            local = by_repo.get(repo.lower())
            ok = False
            if local is not None:
                if bid == "basalt":
                    ok = bool(local.get("basalt"))
                elif bid == "llamacpp":
                    ok = bool(local.get("gguf")) or bool(local.get("has_weights"))
                elif bid == "llm-server":
                    ok = bool(local.get("gguf")) or any(
                        llm_server_basalt_ok(str(local.get("repo_id") or repo), p)
                        for p in (local.get("basalt") or [])
                    )
                else:
                    ok = bool(local.get("has_weights")) or bool(local.get("gguf"))
            entries.append({**sm, "downloaded": ok,
                            "entry_id": local["id"] if local is not None and ok else ""})
        mod = root / str(bb.get("module_path") or "")
        note = ""
        if bid in ("strata", "strata-fork"):
            note = "モデルの選択・ダウンロードはセットアップウィザード (②) が担います"
        elif bid == "maya":
            note = "モデルの選択・ダウンロードはセットアップウィザード (②) が担います (純正 maya.py を非対話実行)"
        elif not entries:
            note = "対応モデル一覧はありません — repo id を直接指定してダウンロードできます"
        backends.append({
            "id": bid, "name": b["name"], "module_path": bb.get("module_path") or "",
            "cloned": mod.is_dir(),
            "wizard": bid in ("strata", "strata-fork", "maya"),
            "supported": entries, "note": note,
        })

    # 置き場とディスク空き。source はモデル一覧の置き場フィルタ (UI の
    # 「すべての置き場」チップ) と突き合わせるためのキー。label は実在の
    # フォルダ名 (Freetoken-data 等) を出す — 一般是称の「データフォルダ」は
    # 置き場を特定できない (2026-12-06 報告)。data は <data>/<backend>-data/models
    # なので実体は 1 つ上の <backend>-data フォルダ。
    dirs: list[dict[str, Any]] = [{"path": cache["cache_dir"], "label": "HF キャッシュ",
                                   "source": "cache", "exists": bool(cache["exists"])}]
    for bid, mr in data_roots:
        dirs.append({"path": str(mr), "label": mr.parent.name,
                     "source": "data", "exists": mr.is_dir()})
    if sdd is not None:
        dirs.append({"path": str(sdd), "label": sdd.name,
                     "source": "strata-data", "exists": sdd.is_dir()})
    dirs.append({"path": str(mdd), "label": mdd.name,
                 "source": "maya-data", "exists": mdd.is_dir()})
    disks: list[dict[str, Any]] = []
    seen_dev: set[int] = set()
    for d in dirs:
        p = Path(d["path"])
        probe = p if p.exists() else p.parent
        try:
            st = probe.stat()
            if st.st_dev in seen_dev:
                continue
            seen_dev.add(st.st_dev)
            du = shutil.disk_usage(str(probe))
            disks.append({"path": str(probe), "free": du.free, "total": du.total})
        except OSError:
            continue

    return {"models": models, "backends": backends, "dirs": dirs, "disks": disks,
            "cache_dir": cache["cache_dir"]}


# ---------------------------------------------------------------------------
# 削除
# ---------------------------------------------------------------------------


def allowed_delete_roots(root: Path) -> list[Path]:
    """削除を許す置き場のルート (これより上は絶対に消さない)。
    重みの置き場だけ — config JSON (module/strata・module/maya 直下) は
    プロファイル側なのでモデル管理からの削除対象にしない。"""
    out = [hf_hub_cache_dir().resolve()]
    for _bid, mr in model_data_roots(root):
        out.append(mr.resolve())
    sdd = strata_data_dir(root)
    if sdd is not None:
        out.append(sdd.resolve())
    out.append(maya_data_dir(root).resolve())
    return out


# GGUF repo は全量子化が 1 repo に入る (safetensors 配布と違う) ので、棚卸し
# エントリは repo / ディレクトリ単位。量子化単位の削除はエントリの gguf 一覧から
# 選択グループの実ファイルを解決して消す (split は兄弟、unsloth は .gguf_file)。


def _gguf_variants(s: str) -> set[str]:
    """GGUF パスの .gguf / .gguf_file 表記ゆれ (unsloth の symlink エイリアス対策)。"""
    s = str(s or "").strip().lstrip("/")
    out = {s}
    if s.endswith(".gguf"):
        out.add(s[:-len(".gguf")] + ".gguf_file")
    elif s.endswith(".gguf_file"):
        out.add(s[:-len(".gguf_file")] + ".gguf")
    return out


def gguf_delete_targets(ent: dict[str, Any], file_name: str) -> list[Path]:
    """棚卸しエントリ + GGUF ファイル名 → 量子化単位の削除対象パス (未解決)。

    選択グループの実ファイルをエントリの場所 (snapshot / モデルディレクトリ)
    からの相対で解決する。split は兄弟の全実ファイル、unsloth の .gguf_file と
    .gguf symlink エイリアスもまとめて対象にする。未知のファイル名は ModelError。
    置き場ルート外は拒否しない (delete_entry の allowed_delete_roots に任せる)。"""
    want = str(file_name or "").strip().lstrip("/")
    if not want:
        raise ModelError(400, "削除する GGUF ファイルを指定してください")
    snap = str(ent.get("path") or "")
    if not snap:
        raise ModelError(404, "エントリの場所を解決できません (再スキャンしてください)")
    want_variants = _gguf_variants(want)
    for g in ent.get("gguf") or []:
        name = str(g.get("name") or "")
        paths = [str(p) for p in (g.get("paths") or []) if str(p)] or [name]
        group_names = {name, *paths}
        if not any(v in group_names for v in want_variants):
            continue
        out: list[Path] = []
        seen: set[Path] = set()
        for p in paths:
            rp = Path(snap) / p
            if rp not in seen:
                seen.add(rp)
                out.append(rp)
            # unsloth: .gguf symlink と実体 .gguf_file は pair で消す
            if rp.suffix == ".gguf":
                sib = rp.with_suffix(".gguf_file")
                if sib not in seen and sib.is_file():
                    seen.add(sib)
                    out.append(sib)
            elif rp.suffix == ".gguf_file":
                sib = rp.with_suffix(".gguf")
                if sib not in seen and (sib.is_symlink() or sib.is_file()):
                    seen.add(sib)
                    out.append(sib)
        return out
    raise ModelError(404, f"その GGUF ファイルはこのエントリに見つかりません: {want}")


def _prune_cache_blobs(repo_dir: Path) -> int:
    """HF キャッシュ repo の参照なし blob を消して解放バイト数を返す。
    snapshots の symlink が指さない blob (= 量子化単位削除で孤立した実体) を
    消す。残り snapshot が指す blob は触らない。"""
    blobs = repo_dir / "blobs"
    if not blobs.is_dir():
        return 0
    keep: set[Path] = set()
    snaps = repo_dir / "snapshots"
    if snaps.is_dir():
        try:
            for f in snaps.rglob("*"):
                try:
                    if f.is_symlink():
                        keep.add(f.resolve())
                except OSError:
                    continue
        except OSError:
            pass
    freed = 0
    try:
        for f in sorted(blobs.iterdir()):
            try:
                if not f.is_file():
                    continue
                if f.resolve() in keep:
                    continue
                if f.is_symlink():
                    # HF 2.x の repo 内 blob は共有 blob への symlink。リンクを外しても
                    # 容量は解放されないので freed には数えない。ただし残しておくと
                    # _prune_shared_cache_blobs が「まだ参照がある」と誤判定するため
                    # 参照切れたリンクは外す (実体削除は共有 blob 側が行う)。
                    f.unlink()
                    continue
                freed += f.stat().st_size
                f.unlink()
            except OSError:
                continue
    except OSError:
        pass
    return freed


def _prune_shared_cache_blobs(hub_dir: Path, extra_refs: object = ()) -> int:
    """HF 2.x の共有 blob (`hub/blobs/<xx>/<hash>`) のうち、どの snapshot からも
    参照されなくなった実体を消して解放バイト数を返す。

    models--*/snapshots のファイルは repo 内 blobs/<hash> への symlink、その blob は
    共有 blob への symlink なので、**repo ディレクトリごと消すと snapshots 側の
    symlink が消えても共有 blob の実体は残る** (2026-12-07 実測: 201 GiB が孤立し、
    その中に 122.6 GiB の .basalt pack が 1 個)。ここでは hub 配下の全 symlink を
    解決して referenced 集合を作り、それ以外の共有 blob だけを削除する。

    - 残っている他 repo の snapshot が指す blob は残す (共有 blob は共通)
    - プロファイルが直接指すパス (起動 JSON の blob 直参照等) も残す
    - ダウンロード途中の `.incomplete` は残す (ハッシュ確定前の一時ファイル)
    - symlink の解決先が共有 blob ディレクトリ外なら何も消さない
    """
    blobs = hub_dir / "blobs"
    if not blobs.is_dir():
        return 0
    try:
        root = blobs.resolve()
    except OSError:
        return 0
    keep: set[Path] = set()

    def remember(p: Path) -> None:
        try:
            rp = p.resolve()
            if rp.is_relative_to(root):
                keep.add(rp)
        except (OSError, RuntimeError):
            pass

    # 全 snapshot / repo 内 blobs の symlink (datasets--* も含む hub 全体)
    for dirpath, dirnames, filenames in os.walk(hub_dir, followlinks=False):
        for name in list(dirnames) + filenames:
            p = Path(dirpath) / name
            if p.is_symlink():
                remember(p)
    for ref in (extra_refs or ()):          # プロファイル等からの直参照も守る
        p = Path(str(ref)).expanduser()
        if p.exists() or p.is_symlink():
            remember(p)
    freed = 0
    for dirpath, _dirnames, filenames in os.walk(blobs, followlinks=False):
        for name in filenames:
            if name.endswith(".incomplete"):
                continue
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            try:
                if p.resolve() in keep:
                    continue
                freed += p.stat().st_size
                p.unlink()
            except OSError:
                continue
    return freed


def prune_orphan_hf_blobs(root: Path, profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """HF キャッシュの共有 blob のうち参照切れだけを掃除する (モデル削除とは独立)。
    モデル管理画面の「孤立 blob を掃除」から呼ぶ。他 repo / プロファイル直参照 /
    ダウンロード途中 (.incomplete) は残す。"""
    hub = hf_hub_cache_dir().resolve()
    if not (hub / "blobs").is_dir():
        return {"ok": True, "freed_bytes": 0, "cache_dir": str(hub)}
    refs: set[str] = set()
    for prof in profiles:
        try:
            refs.update(profile_model_refs(root, prof))
        except (OSError, ValueError):
            continue
    return {"ok": True, "freed_bytes": _prune_shared_cache_blobs(hub, refs),
            "cache_dir": str(hub)}


def delete_entry(root: Path, entry_id: str, *, force: bool,
                 profiles: list[dict[str, Any]], sessions: list[dict[str, Any]],
                 busy_dirs: list[str] | None = None,
                 file: str = "") -> dict[str, Any]:
    """棚卸しエントリを ID で解決して削除する。

    file (GGUF 量子化) を渡すとエントリ全体ではなくその量子化のファイルだけ消す
    (GGUF repo は全量子化が 1 repo に入るため)。HF キャッシュでは孤立した blob も
    掃除して実際に容量を解放する。

    ガード: 稼働中サーバーが参照 → 409 / プロファイルが参照 (force 無し) → 409 /
    ダウンロード中の保存先 → 409 / 置き場ルートより上 or 未知 ID → 拒否。
    """
    inv = build_inventory(root, profiles, sessions)
    ent = next((m for m in inv["models"] if m["id"] == entry_id), None)
    if ent is None:
        raise ModelError(404, "モデルエントリが見つかりません (再スキャンしてください)")
    # file が指定されたら量子化単位、空ならエントリ全体。空白だけの file は
    # 「指定したが中身がない」= 不正入力 (400)。エントリ全体削除と取り違えない。
    file_raw = str(file or "")
    file = file_raw.strip()
    if file:
        targets = gguf_delete_targets(ent, file)
    elif file_raw and not file:
        raise ModelError(400, "削除する GGUF ファイルを指定してください")
    else:
        targets = [Path(str(p)) for p in ent.get("paths") or []]
    if ent.get("running"):
        raise ModelError(409, "稼働中のサーバーが参照しているため削除できません。"
                              "サーバーを停止してから削除してください")
    if ent.get("used_by") and not force:
        names = ", ".join(u["name"] or u["id"] for u in ent["used_by"])
        raise ModelError(409, f"プロファイルが参照しています: {names}。"
                              "削除すると起動できなくなります — 続行するには force が必要です")
    paths = [str(p) for p in targets]
    for bd in busy_dirs or []:
        if bd and any(_path_matches(str(bd), p) or _path_matches(p, str(bd)) for p in paths):
            raise ModelError(409, "ダウンロードが進行中のフォルダは削除できません")
    allowed = allowed_delete_roots(root)
    for p in paths:
        rp = Path(p).resolve()
        if rp in allowed or not any(a in rp.parents for a in allowed):
            raise ModelError(400, f"削除できないパスです: {p}")
    freed = 0
    deleted: list[str] = []
    cache_repo_dir: Path | None = None
    if ent.get("source") == "cache" and ent.get("paths"):
        # HF 2.x: models--org--name の親が hub (共有 blobs/ を持つ置き場ルート)
        cache_repo_dir = Path(str(ent["paths"][0])).resolve()
    for p in targets:
        rp = Path(p).resolve()
        try:
            if p.is_symlink():
                # HF キャッシュ snapshot / unsloth の .gguf alias: リンクだけ外す
                # (実体 blob / .gguf_file は上で対象に含む or 後で prune する)
                p.unlink()
                deleted.append(str(p))
            elif rp.is_dir():
                # 実際に解放されるのはローカル実体だけ (Xet 共有 blob は repo 外)
                freed += dir_size(rp, local_only=True)
                shutil.rmtree(rp)
                deleted.append(str(rp))
            elif rp.is_file():
                freed += rp.stat().st_size
                rp.unlink()
                deleted.append(str(rp))
            else:
                continue    # 既に無い (再スキャンまでの間に消えた) はスキップ
        except OSError as e:
            raise ModelError(500, f"削除に失敗しました: {p} ({e})")
    # HF キャッシュの量子化単位削除: repo 内の孤立 blob を掃除して容量を解放する
    # (ent["paths"] は repo ディレクトリ models--org--name そのもの)
    if file and cache_repo_dir is not None:
        try:
            freed += _prune_cache_blobs(cache_repo_dir)
        except OSError:
            pass
    # HF 2.x の共有 blob は repo 外 (hub/blobs/<xx>/<hash>) に実体がある。
    # repo 全体を消しても symlink が消えるだけなので実体を掃除する — モデルを消した
    # のに容量が減らない原因 (2026-12-07 実測 201 GiB 孤立)。他 repo / プロファイル
    # が参照している blob は残す。ダウンロード途中 (.incomplete) も触らない。
    pruned = 0
    if cache_repo_dir is not None and not (busy_dirs or []):
        # ダウンロード同時実行中は共有 blob がまだ snapshot にリンクされていない
        # 瞬間があるので、孤立判定を走らせない (モデル管理の削除ガードと同じ意図)
        refs: set[str] = set()
        for prof in profiles:
            try:
                refs.update(profile_model_refs(root, prof))
            except (OSError, ValueError):
                continue
        try:
            pruned = _prune_shared_cache_blobs(cache_repo_dir.parent, refs)
        except OSError:
            pass
        freed += pruned
    return {"ok": True, "freed_bytes": freed, "pruned_bytes": pruned,
            "deleted": deleted, "note": ent.get("note") or ""}
