"""FastAPI アプリケーション: 管理 REST API と Web UI の配信。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import platform
import re
import shlex
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import __version__
from .auth import (COOKIE_NAME, REMEMBER_TTL, TOKEN_TTL, AuthError, AuthManager)
from .backends import (SECTIONS_JA, BACKENDS, FORK_CLONE_DIRS, api_key_from_argv,
                       backend_for, basalt_config_for, basalt_legacy_values,
                       fork_dir, fork_model_root,
                       launch_json_path, port_from_argv, python_candidates, replace_arg,
                       resolve_port, sections_order, supported_models)
from .process import VIA_SIMPLE, VIA_UI, ProcessManager, port_in_use
from .store import JsonStore, new_id, now
from .bench import MAX_STAGES, BenchError, BenchManager, BenchProfileError, BenchProfiles
from .calibrate import CAL_BACKENDS, CalibrateError, CalibrationManager
from .coding import (CodingAssets, CodingError, CodingManager, PiTool,
                     PROXY_BODY_MAX, apply_saved_meta, external_capabilities,
                     external_probe, guess_type, model_efforts,
                     model_ids, normalize_external_base, safe_join,
                     sandbox_info, thinking_capability)
from .coding_eval import CodingEvalManager
from .installer import (INSTALL_SPECS, ActiveJobError, InstallError, InstallManager,
                        cached_tags, clone_exists, current_ref, fork_tags, install_tool,
                        uv_sync_label)
from .models import (ModelError, build_inventory, classify_gguf_files, delete_entry,
                     hf_hub_cache_dir, profile_cache_misses, prune_orphan_hf_blobs,
                     scan_data_models, scan_hf_cache)
from . import datadir
from . import maya_setup
from . import oom
from . import parallel_metrics as pm
from . import daily_active as da
from . import strata_setup
from . import rbac
from . import sysinfo
from .oom import MemoryGuardError

STATIC_DIR = Path(__file__).parent / "static"

DETECT_TTL = 20.0

# --------------------------------------------------------------- 認証の既定値
# /api/* は原則ログイン必須。公開するのは認証系 4 エンドポイントだけ。
# (GET / と /static はログイン画面そのものなので無認証で配信する)
AUTH_PUBLIC_PATHS = {"/api/auth/status", "/api/auth/login",
                     "/api/auth/logout", "/api/auth/setup"}
AUTH_OFF_VALUES = ("0", "off", "false", "no", "disable", "disabled")


def auth_enabled_from_env() -> bool:
    """LLM_LAUNCHER_AUTH=0 (または `--no-auth`) で認証を無効化できる開発用スイッチ。"""
    return (os.environ.get("LLM_LAUNCHER_AUTH") or "1").strip().lower() not in AUTH_OFF_VALUES


def _auth_http(e: AuthError) -> HTTPException:
    return HTTPException(e.status, e.message)


def _request_token(request: Request) -> str:
    """Authorization: Bearer (API キー / トークン) → Cookie の順に認証情報を取り出す。"""
    h = request.headers.get("authorization") or ""
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.cookies.get(COOKIE_NAME, "")


def _is_https(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _set_session_cookie(resp: JSONResponse, token: str, remember: bool,
                        request: Request) -> None:
    """セッション Cookie。HttpOnly + SameSite=Lax (CSRF 抑止) / https 時は Secure。"""
    resp.set_cookie(COOKIE_NAME, token,
                    max_age=REMEMBER_TTL if remember else TOKEN_TTL,
                    path="/", httponly=True, samesite="lax", secure=_is_https(request))


class ProfileBody(BaseModel):
    """1プロファイル = 1バックエンド。バックエンドは編集フォームのプルダウンで選ぶ。"""
    name: str = Field(min_length=1, max_length=80)
    backend: str = ""
    values: dict[str, Any] = {}
    # 各フラグの送信 ON/OFF (None = 旧来動作: 値があれば送信)
    on: dict[str, bool] | None = None
    extra_args: str = ""
    env: dict[str, str] = {}
    cwd: str = ""
    command: str = ""
    custom_only: bool = False
    note: str = ""
    # ロール user の簡易画面 (/simple) に出すか (オプトイン)
    simple_visible: bool = False
    # 旧 v2 (configs) 形式の互換受け: default_backend か最初の1件を展開する
    configs: dict[str, Any] = {}
    default_backend: str = ""

    @model_validator(mode="before")
    @classmethod
    def _compat_v2(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("backend") and data.get("configs"):
            cfgs = data["configs"]
            if cfgs:
                bid = data.get("default_backend") if data.get("default_backend") in cfgs else next(iter(cfgs))
                c = cfgs[bid] or {}
                data = {**data, "backend": bid,
                        "values": c.get("values") or {}, "extra_args": c.get("extra_args") or "",
                        "env": c.get("env") or {}, "cwd": c.get("cwd") or "",
                        "command": c.get("command") or "", "custom_only": bool(c.get("custom_only"))}
        return data


class StartBody(BaseModel):
    force: bool = False


class SessionStartBody(StartBody):
    profile_id: str


class BackendBody(BaseModel):
    command: str | None = None
    python: str | None = None
    command_binary: str | None = None
    reset: bool = False


class BenchBody(BaseModel):
    """組み込みベンチマーク設定。profile_id のサーバー (未起動なら自動起動可) へ
    OpenAI 互換 API で負荷をかけ、並列度リストの各値を 1 ステージとして計測する。"""
    profile_id: str = Field(min_length=1)
    model: str = ""
    endpoint: str = "chat"            # chat | completions
    stream: bool = True               # ON で TTFT も計測
    mode: str = "loop"                # loop=クローズドループ / stagger=デコード中に定間隔で次の送信
    gap_s: float = Field(default=2.0, ge=0.1, le=60.0)   # stagger の送信間隔秒
    concurrency: list[int] = Field(default_factory=lambda: [1, 8])
    num_prompts: int = Field(default=24, ge=1, le=10000)
    input_len: int = Field(default=128, ge=8, le=16384)    # プロンプト語数(≈語=token)
    output_len: int = Field(default=128, ge=1, le=32768)   # max_tokens
    # Decode-length controls: min_tokens forces at least that many tokens (vLLM / llama.cpp take it),
    # ignore_eos keeps going past the first stop token.  0 / false sends neither.
    min_tokens: int = Field(default=0, ge=0, le=32768)
    ignore_eos: bool = False
    temperature: float | None = Field(default=0.0, ge=0.0, le=2.0)
    warmup: int = Field(default=1, ge=0, le=16)
    request_timeout: int = Field(default=180, ge=10, le=3600)
    ready_timeout: int = Field(default=600, ge=10, le=3600)
    auto_start: bool = True
    stop_after: bool = False

    @model_validator(mode="before")
    @classmethod
    def _compat_int_concurrency(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("concurrency"), int):
            data = {**data, "concurrency": [data["concurrency"]]}
        return data

    @model_validator(mode="after")
    def _normalize(self) -> "BenchBody":
        if self.endpoint not in ("chat", "completions"):
            raise ValueError("endpoint は chat または completions を指定してください")
        if self.mode not in ("loop", "stagger"):
            raise ValueError("mode は loop または stagger を指定してください")
        if self.min_tokens > self.output_len:
            raise ValueError("min_tokens は max_tokens 以下にしてください "
                             f"(min_tokens={self.min_tokens} > max_tokens={self.output_len})")
        if self.mode == "stagger":
            # インタリーブは「先行するストリームがデコード中に次のプロンプトを届ける」
            # 干渉計測。1 段 = num_prompts 本の同時ストリーム (並列度リストは使わず
            # 間隔は gap_s)。本数は GPU でも現実的な範囲に抑える
            self.num_prompts = max(2, min(self.num_prompts, 32))
            self.concurrency = [self.num_prompts]
            return self
        # 段数上限は MAX_STAGES。以前はソート後の先頭 8 件で切っていたため
        # 「1..32」を 10 段指定すると大きい並列度 (9..32) が静かに消えていた。
        # 上限を超えたら、最小と最大を必ず含めた等間隔に間引く (グラフの両端を保つ)。
        conc = sorted({max(1, min(256, int(c))) for c in self.concurrency})
        if not conc:
            conc = [8]
        elif len(conc) > MAX_STAGES:
            n = len(conc)
            pick = sorted({conc[round(i * (n - 1) / (MAX_STAGES - 1))] for i in range(MAX_STAGES)})
            conc = pick
        self.concurrency = conc
        # 同時実行数よりリクエスト数が少ないと待ち時間の無いワーカーが出る
        # (計測値そのものは壊れないが、条件として明らかに意図と違う)
        if self.num_prompts < max(self.concurrency):
            raise ValueError("num_prompts は並列度の最大値以上にしてください "
                             f"(num_prompts={self.num_prompts} < concurrency max={max(self.concurrency)})")
        return self

    def to_params(self) -> dict[str, Any]:
        d = self.model_dump()
        d.pop("profile_id")
        d["model"] = self.model.strip()
        return d


class BenchProfileBody(BaseModel):
    """保存するベンチマークプロファイル (名前 + BenchBody の params)。"""
    name: str = Field(min_length=1, max_length=80)
    params: dict[str, Any]


class ExternalTarget(BaseModel):
    """外部 OpenAI 互換 API (クラウド等) をベンチ対象にするための接続情報。
    api_key は履歴にマスク保存され、実行中だけメモリで保持される。"""
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=200)
    name: str = Field(default="", max_length=120)      # 表示ラベル (空 = モデル名 / URL)
    context_window: int = Field(default=128000, ge=1024, le=2_000_000)


class CodingBody(BaseModel):
    """コーディングベンチマーク設定。pi ハーネスに profile_id のサーバーで
    バックエンド / フロントエンドを順番に作らせる (サンドボックス内で実行)。
    profile_id の代わりに external (外部 OpenAI 互換 API) も指定できる。

    空文字の資材 (skills_dir / agents_path / 各プロンプト) は data/coding/defaults/
    の既定値で補完する。"""
    profile_id: str = ""
    external: ExternalTarget | None = None
    name: str = Field(default="", max_length=120)
    model: str = ""                       # 空 = /v1/models の先頭 id を自動使用
    skills_dir: str = ""                  # 空 = デフォルトのスキル群フォルダ
    agents_path: str = ""                 # 空 = デフォルトの AGENTS.md
    backend_prompt: str = ""              # 空 = デフォルトプロンプト
    frontend_prompt: str = ""
    thinking: str = "off"                 # off | minimal | low | medium | high | xhigh | max
    phase_timeout: int = Field(default=1800, ge=30, le=14400)   # pi 1 フェーズの上限秒
    ready_timeout: int = Field(default=600, ge=10, le=3600)
    auto_start: bool = True
    stop_after: bool = False
    sandbox: bool = True                  # bubblewrap サンドボックス (既定 ON)

    @model_validator(mode="after")
    def _normalize(self) -> "CodingBody":
        if bool(self.profile_id.strip()) == bool(self.external):
            raise ValueError("profile_id か external のどちらか一方を指定してください")
        if self.thinking not in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("thinking は off / minimal / low / medium / high / xhigh / max です")
        if len(self.backend_prompt) > 32000 or len(self.frontend_prompt) > 32000:
            raise ValueError("プロンプトは 32000 文字までです")
        return self


class CodingPreviewBody(BaseModel):
    """プレビュー起動の上書きコマンド (空 = 自動検出したエントリを python3 で実行)。"""
    command: str = Field(default="", max_length=500)


class CodingEvalJudge(BaseModel):
    """AI 評価の judge: 稼働中プロファイルか外部 API のどちらか。"""
    profile_id: str = ""
    external: ExternalTarget | None = None

    @model_validator(mode="after")
    def _one(self) -> "CodingEvalJudge":
        if bool(self.profile_id.strip()) == bool(self.external):
            raise ValueError("judge は profile_id か external のどちらか一方です")
        return self


class CodingEvalBody(BaseModel):
    """AI 評価リクエスト: 2 つの完了済み実行を judge モデルで定量診断する。"""
    run_a: str = Field(min_length=1)
    run_b: str = Field(min_length=1)
    judge: CodingEvalJudge
    thinking: str = "off"
    timeout: int = Field(default=900, ge=30, le=3600)


class CalibrateBody(BaseModel):
    """ワンクリック・キャリブレーション。profile_id のプロファイルを対象に、
    Maya / Strata / FreeToken の「この PC 向け調整」を 1 ボタンで実行する
    (バックエンドはプロファイルから決まる)。"""
    profile_id: str = Field(min_length=1)
    # 調整後にサーバーを起動し直す (adjust 前の停止の代わり。既定 OFF)
    restart_after: bool = False
    # FreeToken の測定範囲: 未指定 (既定) なら FreeToken は "auto" = 全部測りの 1 発
    # (投機モード自動選定 + 全ノブ micro A/B、~3-4 時間)、他バックエンドは "current"。
    # "current" 明示は FreeToken の現行モードだけの速いパス (デバッグ用)
    mode: str | None = None


class InstallBody(BaseModel):
    """UI インストール (シェル不要): clone -> .venv -> pip install を実行する。"""
    backend: str = Field(min_length=1)
    # .venv を消して作り直す (依存の更新が反映されない時の強制再インストール)
    clean: bool = False
    # 追加 extras (未指定ならバックエンド既定の "accel"、"" でコア依存のみ)
    extras: str | None = None
    # clone / 切替先のブランチ (未指定ならバックエンド既定)。spec の refs 一覧内の名前だけ通る
    ref: str = ""


class StrataModelBody(BaseModel):
    """Strata ②: 純正 setup.py を非対話 (--yes / --no-start) で走らせる選択。
    family / model / context は submodule が単一の源の一覧 (strata_setup) で検証される。"""
    family: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=64)
    context: int = 131072
    vision: str = ""      # "" = 渡さない (非対応パック), でなければ yes|no|gpu|cpu
    gpus: str = ""        # "" / "auto" = 純正既定, "0"|"1" = 単一カード, "0,1"|"all" = layer split


class MayaModelBody(BaseModel):
    """Maya ②: 純正 maya.py を非対話 (--yes / --no-start / --plain / --download-model) で
    走らせる選択。family / model / context は submodule が単一の源の一覧 (maya_setup) で
    検証される。エンジンビルド (家系別) もこのジョブの中で純正どおり走る。
    設定先行フローでは ③ の回答 (GPU / 並列数) もここに載る: gpus はエンジンビルド /
    速度計測の対象カードを、parallel は config の --parallel (DS4 / MM3 の推奨
    コンテキスト計算にも効く) をセットアップ時点で決める。"""
    family: str = Field(min_length=1, max_length=64)     # glm|deepseek|minimax|qwen|hy4|ik2
    model: str = Field(min_length=1, max_length=128)     # 家系別の quant キー (表のキーそのもの)
    context: int = 32768
    vision: str = ""      # "" = 純正既定 (ON), "off" = --no-vision (対応モデルだけ)
    gpus: str = ""        # "" / "auto" = 純正既定 (usable 全部), "0" = 単一, "0,1"|"all" = 分割 (ik2 は単一のみ)
    parallel: int | None = Field(default=None, ge=1, le=8)   # Qwen / Hy4-Flash / Inkling 2 Mini は非対応 (build_argv が拒否)


class ModelDownloadBody(BaseModel):
    """Hugging Face Hub からのモデルダウンロード。backend に model_data 系を指定すると
    そのバックエンドのデータフォルダ (freetoken-fork なら Freetoken-data) へ落ちる。"""
    repo_id: str = Field(min_length=1)
    revision: str = ""
    allow_patterns: list[str] = Field(default_factory=list)
    # 既定 (空) は HF キャッシュ。指定は launcher の root 内の下位ディレクトリのみ
    local_dir: str = ""
    # 保存先の別形式: バックエンド ID。local_dir よりはたらき、モデル名サブフォルダが付く
    backend: str = ""
    # 下り速度の上限 (KB/s)。0 = 無制限。子プロセス内でトークンバケット適用
    max_kbps: int = 0


class ModelDeleteBody(BaseModel):
    """モデル管理: 棚卸しエントリ (GET /api/models の id) の削除。
    パスは直接受け取らない — 常に棚卸しから解決し、置き場ルート配下だけ消す。"""
    id: str = Field(min_length=1, max_length=1024)
    # プロファイルが参照していても削除する (UI は参照一覧を見せて確認後に送る)
    force: bool = False
    # GGUF 量子化 (エントリの gguf 一覧の name / 実ファイル)。空 = エントリ全体。
    # GGUF repo は全量子化が 1 repo に入るため量子化単位の削除に使う
    file: str = ""


class PlaygroundChatBody(BaseModel):
    """プレイグラウンドのチャット要求。起動中セッションの OpenAI 互換 API へ透過転送する。"""
    messages: list[dict[str, Any]] = Field(min_length=1)
    model: str = ""
    stream: bool = True
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    max_tokens: int | None = Field(default=None, ge=1)
    # None = サーバー既定 (Qwen3 系は思考 ON)。False で本文前の思考を省略できる
    enable_thinking: bool | None = None
    # effort 段階を公開するモデル (Inkling-2) 向け。"none" が off 歯車
    reasoning_effort: str | None = None

    @field_validator("reasoning_effort")
    @classmethod
    def _effort_name(cls, v: str | None) -> str | None:
        if v is not None and v not in ("none", "off", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("reasoning_effort は none / minimal / low / medium / high / xhigh / max です")
        return v


# --------------------------------------------------------------- 認証のボディ

class LoginBody(BaseModel):
    """ログイン。remember=True でセッション有効期限を 30 日に延ばす。"""
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=300)
    remember: bool = False


class SetupBody(BaseModel):
    """初回セットアップ (ユーザーが 1 人もいないときだけ受理される初期管理者作成)。"""
    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=8, max_length=256)
    display_name: str = ""


class UserCreateBody(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=8, max_length=256)
    display_name: str = ""
    role: str = "user"
    enabled: bool = True


class UserUpdateBody(BaseModel):
    """部分更新 (未指定のキーは現状維持)。password は指定時のみ張り替え = 既存セッション失効。"""
    username: str | None = None
    display_name: str | None = None
    role: str | None = None
    enabled: bool | None = None
    password: str | None = None


class UserPasswordBody(BaseModel):
    password: str = Field(min_length=8, max_length=256)


class OwnPasswordBody(BaseModel):
    """自分のパスワード変更 (成功すると全セッションが失効し再ログインが必要になる)。"""
    current_password: str = Field(min_length=1, max_length=300)
    password: str = Field(min_length=8, max_length=256)


class MaintainerPermsBody(BaseModel):
    """メンテナーに開示する機能 (管理者のみ変更可)。未指定のキーは既定値に戻る。"""
    perms: dict[str, bool] = {}


class SimpleSettingsBody(BaseModel):
    """簡易画面の設定 (異常時に大きく出す連絡先メッセージ)。"""
    contact: str = ""


class DailySettingsBody(BaseModel):
    """平均アクティブ数 (1 日窓) のリセット時刻 (ローカル HH:MM)。"""
    reset_time: str = ""


class SimpleStartBody(BaseModel):
    profile_id: str = Field(min_length=1, max_length=64)


class SimpleStopBody(BaseModel):
    """session_id / profile_id のどちらかで停止 (簡易画面はプロファイル名しか知らない)。"""
    session_id: str = ""
    profile_id: str = ""


def sse_aggregate(raw: str) -> dict[str, Any]:
    """stream=false を無視して SSE を返すサーバー向けに、SSE 本文を
    OpenAI 非ストリーム応答と同等の JSON に集約する。"""
    parts: list[str] = []
    reasons: list[str] = []
    usage: dict[str, Any] = {}
    model = ""
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            evt = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(evt, dict):
            continue
        if isinstance(evt.get("usage"), dict):
            usage = evt["usage"]
        if evt.get("model"):
            model = str(evt["model"])
        ch = (evt.get("choices") or [{}])[0] if evt.get("choices") else {}
        delta = ch.get("delta") if isinstance(ch.get("delta"), dict) else {}
        if isinstance(delta.get("content"), str):
            parts.append(delta["content"])
        rsn = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(rsn, str):
            reasons.append(rsn)
    msg: dict[str, Any] = {"role": "assistant", "content": "".join(parts)}
    if reasons:
        msg["reasoning_content"] = "".join(reasons)
    out: dict[str, Any] = {"model": model,
                           "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}
    if usage:
        out["usage"] = usage
    return out


def json_as_sse(obj: dict[str, Any]) -> bytes:
    """逆ケース (stream=true を無視して JSON を返すサーバー) 向けに、
    非ストリーム応答を delta 形式の SSE 1 チャンク + [DONE] に変換する。"""
    ch = (obj.get("choices") or [{}])[0] if obj.get("choices") else {}
    msg = ch.get("message") if isinstance(ch.get("message"), dict) else {}
    delta: dict[str, Any] = {}
    if msg.get("content") or ch.get("text"):
        delta["content"] = msg.get("content") or ch.get("text")
    rsn = msg.get("reasoning_content") or msg.get("reasoning")
    if rsn:
        delta["reasoning_content"] = rsn
    chunk = {"model": obj.get("model", ""), "choices": [{"index": 0, "delta": delta}]}
    if isinstance(obj.get("usage"), dict):
        chunk["usage"] = obj["usage"]
    return (f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n").encode("utf-8")


# hf_hub_cache_dir / scan_data_models / scan_hf_cache は models.py へ移設
# (全バックエンド横断のモデル管理の単一の源)。上の import で再エクスポートしており、
# `from llm_launcher.app import scan_hf_cache` の既存互換は変わらない。


def lan_ip() -> str:
    try:
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


def migrate_profiles(store: JsonStore) -> None:
    """v2 プロファイル (configs マルチバックエンド) を 1プロファイル=1バックエンド へ分離する。

    複数 configs を持つプロファイルはバックエンドごとに分裂し、2件目以降には
    `[バックエンド名]` を接尾辞として付ける。v1/現行形式はそのままとする。"""
    from .store import new_id as _new_id
    lst = store.load()
    out: list[dict[str, Any]] = []
    changed = False
    for p in lst:
        if isinstance(p, dict) and "configs" in p:
            changed = True
            cfgs = [(bid, c) for bid, c in (p.get("configs") or {}).items() if bid in BACKENDS]
            for i, (bid, c) in enumerate(cfgs):
                c = c or {}
                name = p.get("name", "")
                if len(cfgs) > 1:
                    name = f"{name} [{BACKENDS[bid]['name']}]"
                out.append({
                    "id": p["id"] if i == 0 else _new_id("p"),
                    "name": name, "backend": bid,
                    "values": c.get("values") or {},
                    "extra_args": c.get("extra_args") or "",
                    "env": c.get("env") or {},
                    "cwd": c.get("cwd") or "",
                    "command": c.get("command") or "",
                    "custom_only": bool(c.get("custom_only")),
                    "note": p.get("note", ""),
                    "created_at": p.get("created_at"), "updated_at": now(),
                })
        else:
            out.append(p)
    if changed:
        store._cache = out
        store.save()


def create_app(root: Path) -> FastAPI:
    data_dir = root / "data"
    profiles_store = JsonStore(data_dir / "profiles.json", [])
    settings_store = JsonStore(data_dir / "settings.json", {"backends": {}})
    runs_store = JsonStore(data_dir / "runs.json", [])
    bench_store = JsonStore(data_dir / "bench.json", [])
    users_store = JsonStore(data_dir / "users.json", [])
    sessions_store = JsonStore(data_dir / "sessions.json", [])
    daily_active_store = da.DailyActiveStore(data_dir / "parallel_daily.json")
    manager = ProcessManager(root, runs_store, profiles_store, settings_store)
    bench = BenchManager(bench_store, profiles_store, manager)
    bench_profiles = BenchProfiles(JsonStore(data_dir / "bench_profiles.json", []))
    calibrations_store = JsonStore(data_dir / "calibrations.json", [])
    calibrate = CalibrationManager(root, profiles_store, calibrations_store, manager)
    # 同じ GPU を使う実走 (ベンチ / キャリブレーション) を 1 本に制限する。
    # キャリブレーションは同じプロファイルのサーバーを止めてエンジンを起動するので、
    # ベンチと重なると双方の結果が壊れる (ロックは bench 側が持つ)。
    calibrate.attach_exclusive(bench.exclusive)
    # コーディングベンチマーク (pi ハーネスでバックエンド / フロントエンドを作らせる)
    coding_assets = CodingAssets(root)
    coding_pi = PiTool(settings_store, data_dir / "coding" / "pi-install.log")
    coding = CodingManager(root, JsonStore(data_dir / "coding.json", []),
                           profiles_store, manager, coding_assets, coding_pi)
    coding.attach_exclusive(bench.exclusive)
    coding_eval = CodingEvalManager(JsonStore(data_dir / "coding_evals.json", []),
                                    coding, manager)
    coding_eval.attach_exclusive(bench.exclusive)
    installs_store = JsonStore(data_dir / "installs.json", [])
    installs = InstallManager(root, installs_store, manager)
    auth = AuthManager(users_store, sessions_store)
    auth_enabled = auth_enabled_from_env()
    if auth_enabled:
        # LLM_LAUNCHER_ADMIN_USER / LLM_LAUNCHER_ADMIN_PASSWORD があれば初期管理者にする
        # (無ければ UI の初回セットアップ画面で作る)
        auth.bootstrap_from_env()

    detect_cache: dict[str, tuple[float, dict[str, Any]]] = {}
    detect_inflight: dict[str, asyncio.Task[dict[str, Any]]] = {}

    async def _detect_impl(backend_id: str) -> dict[str, Any]:
        b = backend_for(root, backend_id)
        module_dir = root / b["module_path"]
        info: dict[str, Any] = {
            "module_exists": module_dir.is_dir() and any(module_dir.iterdir()) if module_dir.exists() else False,
            "installed": False,
            "detail": "",
        }
        if b["kind"] == "python":
            # 候補 (module/.venv → GUI .venv → launcher) の順に実 import を試し、
            # 実際に使える python を解決して次回起動から使う
            override = (manager._backend_setting(backend_id).get("python") or "").strip()
            cands = ([("明示設定", override)] if override else []) + \
                python_candidates(root, b.get("module_path"))
            chosen = None
            tried: list[str] = []
            # check_cwd (Strata 用): serve のようなリポジトリ直下パッケージは、submodule を cwd にして
            # 実 import しないと判定できない。find_spec だと GUI .venv でもパス検索だけで成功し、
            # 依存 (numpy/jinja2/...) を持つ module/<name>/.venv を選ばないため実 import にする。
            # Strata 0.2.16+ は serve が terminal/ 配下 → setup_dir を cwd にする。
            check_dir = (strata_setup.setup_dir(module_dir)
                         if backend_id in ("strata", "strata-fork") else module_dir)
            snippet = ("import importlib,sys;importlib.import_module(sys.argv[1])"
                       if b.get("check_cwd") else
                       "import importlib.util,sys;"
                       "sys.exit(0 if importlib.util.find_spec(sys.argv[1]) else 1)")
            for label, py in cands:
                if not Path(py).exists():
                    continue
                tried.append(f"{label}: {py}")
                proc: asyncio.subprocess.Process | None = None
                try:
                    proc = await asyncio.wait_for(
                        asyncio.create_subprocess_exec(
                            py, "-c", snippet, b["check_module"],
                            cwd=str(check_dir) if b.get("check_cwd") else None,
                            stdout=asyncio.subprocess.DEVNULL,
                            stderr=asyncio.subprocess.DEVNULL,
                        ),
                        timeout=5,
                    )
                    rc = await asyncio.wait_for(proc.wait(), timeout=20)
                except Exception as e:  # noqa: BLE001
                    if proc is not None and proc.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            proc.kill()
                        with contextlib.suppress(Exception):
                            await proc.wait()
                    tried[-1] += f" (検出失敗: {e})"
                    continue
                if rc == 0:
                    chosen = py
                    break
            if chosen:
                info["installed"] = True
                info["python"] = chosen
                manager.set_resolved_python(backend_id, chosen)
                info["detail"] = f"python: {chosen}"
            else:
                py = manager.resolve_python(backend_id)
                info["python"] = py
                info["installed"] = False
                info["detail"] = f"未検出 ({b['check_module']} import 不可)。試行: {' | '.join(tried) or '利用可能な python なし'}"
        else:
            binary = manager.resolve_binary(backend_id)
            bin_name = (b.get("binaries") or ["バイナリ"])[0]
            info["installed"] = bool(binary)
            info["detail"] = binary or f"{bin_name} 未検出 (ビルド or バックエンド設定でパス指定)"
        detect_cache[backend_id] = (time.monotonic(), info)
        return info

    def _start_detect(backend_id: str) -> asyncio.Task[dict[str, Any]]:
        task = detect_inflight.get(backend_id)
        if task is not None and not task.done():
            return task

        async def _run() -> dict[str, Any]:
            try:
                return await _detect_impl(backend_id)
            finally:
                if detect_inflight.get(backend_id) is t:
                    detect_inflight.pop(backend_id, None)

        t = asyncio.create_task(_run())
        detect_inflight[backend_id] = t
        return t

    async def detect(backend_id: str, force: bool = False) -> dict[str, Any]:
        if force:
            return await _detect_impl(backend_id)
        ts_cached = detect_cache.get(backend_id)
        if ts_cached:
            if time.monotonic() - ts_cached[0] < DETECT_TTL:
                return ts_cached[1]
            # 期限切れキャッシュは即時返し、裏で 1 本だけ更新 (stale-while-revalidate)
            _start_detect(backend_id)
            return ts_cached[1]
        return await asyncio.shield(_start_detect(backend_id))

    def backend_public(bid: str, det: dict[str, Any]) -> dict[str, Any]:
        b = backend_for(root, bid)
        st = manager._backend_setting(bid)
        return {
            "id": bid,
            "name": b["name"],
            "repo": b["repo"],
            "module_path": b["module_path"],
            "kind": b["kind"],
            "desc": b["desc"],
            "default_command": b["default_command"],
            "command": manager.base_command(bid),
            "python_override": st.get("python", ""),
            "binary_override": st.get("command_binary", ""),
            "fields": b["fields"],
            "sections": [{"id": s, "label": SECTIONS_JA.get(s, s)} for s in sections_order(b)],
            "default_port": b.get("default_port", ""),
            "launch_json": bool(b.get("launch_json")),
            # ダウンロード保存先候補 (セットアップタブ)。無いバックエンドは空文字
            "model_data": str(fork_model_root(root, b)) if b.get("model_data") else "",
            # UI インストール対応 (installer.INSTALL_SPECS): ボタン表示の判定に使う
            "installable": bid in INSTALL_SPECS,
            "detection": det,
        }

    app = FastAPI(title="llm-launcher", version=__version__, docs_url="/api/docs")
    app.state.manager = manager
    app.state.root = root
    app.state.auth = auth
    app.state.auth_enabled = auth_enabled
    app.state.coding = coding
    app.state.detect = detect
    app.state._detect_cache = detect_cache

    @app.on_event("startup")
    async def _startup() -> None:
        migrate_profiles(profiles_store)
        # Strata 0.2.16 レイアウト移行 (setup.py / serve / engine / config が terminal/ へ):
        # 専用コピー / installer config 内の旧絶対パスとプロファイルの values.config を
        # 新 location へ書き換える (旧パスが消えて新パスが在るものだけ。起動毎に冪等)。
        try:
            n_cfg = n_prof = 0
            for mod in (root / "module/strata", root / "module/fork/strata",
                        root / "module/fork/Strata"):
                if mod.is_dir():
                    c, p = strata_setup.migrate_terminal_layout(root, mod, profiles_store.load())
                    n_cfg += c
                    n_prof += p
            if n_prof:
                profiles_store.save()
            if n_cfg or n_prof:
                print(f"strata: 0.2.16 レイアウト移行 — config {n_cfg} 件 / "
                      f"プロファイル {n_prof} 件のパスを terminal/ へ書き換えました")
        except Exception as e:  # noqa: BLE001 — 移行失敗で起動を止めない (ログに正直に)
            print(f"strata: レイアウト移行に失敗 (起動は続行): {type(e).__name__}: {e}",
                  file=sys.stderr)
        # 実行データ置き場の data/ 一本化: 旧 *-data / module 内の起動 JSON・sh /
        # 既定 HF キャッシュを data/ へ移し、参照パスを書き換える (同一 fs なら
        # rename で瞬時。起動毎に冪等 — 中断された移行の続きも吸収する)。
        try:
            st = datadir.migrate_data_layout(root, profiles_store.load())
            if st["profiles"]:
                profiles_store.save()
            if any(st.values()):
                print(f"data レイアウト移行: ディレクトリ {st['dirs']} / 起動 JSON・sh {st['pairs']} 組 / "
                      f"参照書き換え {st['files']} ファイル / プロファイル {st['profiles']} 件 → data/")
        except Exception as e:  # noqa: BLE001 — 移行失敗で起動を止めない (ログに正直に)
            print(f"data レイアウト移行に失敗 (起動は続行): {type(e).__name__}: {e}",
                  file=sys.stderr)
        # 共有 installer config の専用コピー移行 (上のレイアウト移行の後に実行)
        try:
            mig = _migrate_personal_configs()
            if mig:
                print(f"config: Strata / Maya の {mig} プロファイルを専用 config コピー (data/launch) へ移行しました")
        except Exception as e:  # noqa: BLE001
            print(f"config: 専用コピー移行に失敗 (起動は続行): {type(e).__name__}: {e}",
                  file=sys.stderr)
        bench.on_startup()
        # コーディングベンチのデフォルト資材 (スキル / AGENTS.md / プロンプト) を保証し、
        # 再起動で死んだ実行中ジョブを lost に回復する
        coding_assets.ensure_defaults()
        lost_cb = coding.on_startup()
        if lost_cb:
            print(f"coding bench recovery: {len(lost_cb)} 件の中断ジョブを lost にしました "
                  f"({', '.join(lost_cb[:4])})", file=sys.stderr)
        lost_ev = coding_eval.on_startup()
        if lost_ev:
            print(f"coding eval recovery: {len(lost_ev)} 件の中断評価を failed にしました",
                  file=sys.stderr)
        # キャリブレーションは 10-40 分の fire-and-forget ジョブ。launcher が OOM kill / restart されると
        # task は死ぬがファイル上の status は "running" のまま残るので、起動時に "lost" へ回復する。
        lost = calibrate.on_startup()
        if lost:
            print(f"calibration recovery: {len(lost)} 件の中断ジョブを lost にしました "
                  f"({', '.join(lost[:4])})", file=sys.stderr)
        # インストール / モデルダウンロードも fire-and-forget (installs.json を参照)
        lost_i = installs.on_startup()
        if lost_i:
            print(f"install recovery: {len(lost_i)} 件の中断ジョブを lost にしました "
                  f"({', '.join(lost_i[:4])})", file=sys.stderr)
        await manager.start_tick()
        # 平均アクティブ数 (1 日窓) の背景サンプリング。ダッシュボードの開閉に
        # 依存せず数秒毎に蓄積し、30 秒間隔でファイルへ落とす。
        daily_active_store.load()
        app.state.daily_task = asyncio.create_task(_daily_loop())

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        t = getattr(app.state, "daily_task", None)
        if t is not None:
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t
        for t in list(detect_inflight.values()):
            t.cancel()
        daily_active_store.save()
        await bench.shutdown()
        await coding.shutdown()
        await manager.shutdown(kill=False)

    # ---------------------------------------------------------------- auth
    # /api/* は原則ログイン必須。ブラウザは HttpOnly Cookie、スクリプト等は
    # ユーザー毎の API キー (Authorization: Bearer) で通す。
    # 必要権限は rbac.required_cap(method, path) が決め、未知の /api/* は管理者のみ
    # (deny by default)。認証を無効化した場合 (LLM_LAUNCHER_AUTH=0 / --no-auth) は
    # ミドルウェア自体が素通しになる。

    def current_user(request: Request) -> dict[str, Any] | None:
        return auth.authenticate_token(_request_token(request))

    def require_user(request: Request) -> dict[str, Any]:
        if not auth_enabled:
            raise HTTPException(400, "認証は無効です (LLM_LAUNCHER_AUTH=0 / --no-auth)")
        u = current_user(request)
        if not u:
            raise HTTPException(401, "ログインが必要です")
        return u

    def perms_for(user: dict[str, Any] | None) -> dict[str, bool]:
        """ユーザーの実効機能権限 (admin = 全 ON / user = 全 OFF / 認証オフ = 全 ON)。"""
        role = (user or {}).get("role") or (None if auth_enabled else rbac.ROLE_ADMIN)
        if role == rbac.ROLE_ADMIN:
            return {k: True for k in rbac.CAP_KEYS}
        if role == rbac.ROLE_MAINTAINER:
            return rbac.maintainer_perms(settings_store.load())
        return {k: False for k in rbac.CAP_KEYS}

    def forbidden(user: dict[str, Any], need: str | None) -> JSONResponse:
        """403 の理由を組み立てる (UI のトーストにそのまま出す)。

        ロール順に判定するので、ロール user は /api/users のような管理者専用でも
        「簡易画面だけを使ってください」という案内になる (相手が触れる機能は全部そう)。
        """
        role = (user or {}).get("role") or rbac.ROLE_USER
        if role == rbac.ROLE_USER:
            msg = "この機能は利用できません。簡易画面 (/simple) の開始・停止だけをご利用ください"
        elif need == rbac.ADMIN_ONLY or need is None:
            msg = "この API は管理者のみ利用できます"
        else:
            labels = [rbac.CAP_BY_KEY.get(c, {}).get("label", c) for c in (need or "").split("|") if c]
            msg = ("この機能は管理者が開示を OFF にしています ("
                   + " / ".join(labels) + ")")
        return JSONResponse({"detail": msg, "code": "forbidden"}, status_code=403)

    @app.middleware("http")
    async def auth_guard(request: Request, call_next):
        path = request.url.path
        if not auth_enabled or not path.startswith("/api/") or path in AUTH_PUBLIC_PATHS:
            return await call_next(request)
        user = current_user(request)
        if not user:
            return JSONResponse({"detail": "ログインが必要です", "code": "unauthorized"},
                                status_code=401)
        role = user.get("role") or rbac.ROLE_USER
        need = rbac.required_cap(request.method, path)
        allowed = role == rbac.ROLE_ADMIN or need == rbac.ALL
        if not allowed and role == rbac.ROLE_MAINTAINER:
            allowed = need == rbac.CORE or (
                need is not None and need not in (rbac.ADMIN_ONLY, rbac.ALL)
                and rbac.can(role, need, rbac.maintainer_perms(settings_store.load())))
        if not allowed:
            return forbidden(user, need)
        request.state.user = user
        request.state.perms = perms_for(user)
        return await call_next(request)

    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        """ログイン画面の初期化用。needs_setup=True なら管理者作成フォームを出す。

        role / perms / simple_only を返すので、Web UI は表示するタブとボタンを決める
        (perms のキーは rbac.CAPS と一致。メンテナーだけ管理者の設定が反映される)。
        """
        user = current_user(request) if auth_enabled else None
        role = (user or {}).get("role") or (None if auth_enabled else rbac.ROLE_ADMIN)
        return {
            "auth_enabled": auth_enabled,
            "needs_setup": bool(auth_enabled and not auth.has_users()),
            "authenticated": True if not auth_enabled else bool(user),
            "is_admin": (user.get("role") == rbac.ROLE_ADMIN) if user else (not auth_enabled),
            "role": role,
            "role_label": rbac.ROLE_LABELS.get(role or "", ""),
            "simple_only": bool(auth_enabled and role == rbac.ROLE_USER),
            "perms": perms_for(user) if (user or not auth_enabled) else {},
            "user": auth.public(user),
        }

    @app.post("/api/auth/login")
    async def auth_login(body: LoginBody, request: Request) -> JSONResponse:
        ip = request.client.host if request.client else "?"
        try:
            user = auth.authenticate(body.username, body.password, key=ip)
        except AuthError as e:
            raise _auth_http(e)
        token = auth.issue(user["id"], remember=body.remember,
                           agent=request.headers.get("user-agent", ""))
        resp = JSONResponse({"ok": True, "user": auth.public(user),
                             "expires_in": REMEMBER_TTL if body.remember else TOKEN_TTL})
        _set_session_cookie(resp, token, body.remember, request)
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request) -> JSONResponse:
        token = _request_token(request)
        if token:
            auth.revoke(token)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE_NAME, path="/")
        return resp

    @app.post("/api/auth/setup", status_code=201)
    async def auth_setup(body: SetupBody, request: Request) -> JSONResponse:
        """初期管理者の作成。ユーザーが 1 人もいないときだけ成功する。"""
        if not auth_enabled:
            raise HTTPException(400, "認証は無効です (LLM_LAUNCHER_AUTH=0 / --no-auth)")
        try:
            user = auth.create_first_admin(body.username, body.password, body.display_name)
        except AuthError as e:
            raise _auth_http(e)
        token = auth.issue(user["id"], agent=request.headers.get("user-agent", ""))
        resp = JSONResponse({"ok": True, "user": user}, status_code=201)
        _set_session_cookie(resp, token, False, request)
        return resp

    @app.post("/api/auth/password")
    async def auth_password(body: OwnPasswordBody, request: Request) -> dict[str, Any]:
        """自分のパスワード変更。成功で全セッションが失効するため再ログインが必要。"""
        user = require_user(request)
        try:
            auth.change_own_password(user["id"], body.current_password, body.password)
        except AuthError as e:
            raise _auth_http(e)
        return {"ok": True, "relogin": True,
                "note": "パスワードを変更しました。再ログインしてください"}

    # --------------------------------------------------------------- users
    # 管理者のみ (上のミドルウェアが /api/users* を role == "admin" に限定する)。

    @app.get("/api/users")
    async def list_users() -> dict[str, Any]:
        if not auth_enabled:
            raise HTTPException(400, "認証が無効なためユーザー管理は利用できません "
                                     "(LLM_LAUNCHER_AUTH=0 / --no-auth)")
        return {"users": auth.list_users()}

    @app.post("/api/users", status_code=201)
    async def create_user(body: UserCreateBody) -> dict[str, Any]:
        try:
            return auth.create_user(body.username, body.password, body.display_name,
                                    body.role, body.enabled)
        except AuthError as e:
            raise _auth_http(e)

    @app.put("/api/users/{uid}")
    async def update_user(uid: str, body: UserUpdateBody, request: Request) -> dict[str, Any]:
        actor = getattr(request.state, "user", None) or {}
        try:
            return auth.update_user(uid, body.model_dump(exclude_unset=True),
                                    actor_id=actor.get("id"))
        except AuthError as e:
            raise _auth_http(e)

    @app.delete("/api/users/{uid}")
    async def delete_user(uid: str, request: Request) -> dict[str, Any]:
        actor = getattr(request.state, "user", None) or {}
        try:
            auth.delete_user(uid, actor_id=actor.get("id"))
        except AuthError as e:
            raise _auth_http(e)
        return {"ok": True}

    @app.post("/api/users/{uid}/password")
    async def set_user_password(uid: str, body: UserPasswordBody) -> dict[str, Any]:
        try:
            auth.set_password(uid, body.password)
        except AuthError as e:
            raise _auth_http(e)
        return {"ok": True, "note": "パスワードを変更しました (このユーザーのセッションは失効)"}

    @app.post("/api/users/{uid}/apikey")
    async def rotate_user_apikey(uid: str) -> dict[str, Any]:
        try:
            key = auth.rotate_api_key(uid)
        except AuthError as e:
            raise _auth_http(e)
        return {"ok": True, "api_key": key,
                "note": "平文はこの 1 回だけ返ります。"
                        "curl -H 'Authorization: Bearer <key>' で使えます"}

    @app.delete("/api/users/{uid}/apikey")
    async def revoke_user_apikey(uid: str) -> dict[str, Any]:
        try:
            auth.revoke_api_key(uid)
        except AuthError as e:
            raise _auth_http(e)
        return {"ok": True}

    # ----------------------------------------------------------- ロール権限
    # 管理者のみ (auth_guard が /api/roles* を ADMIN_ONLY として弾く)。
    # メンテナーに「見せる情報 / 実行できる機能」の ON/OFF をここで保存する。

    @app.get("/api/roles")
    async def get_roles() -> dict[str, Any]:
        st = settings_store.load() or {}
        return {
            "caps": [dict(c) for c in rbac.CAPS],
            "roles": [{"id": r, "label": rbac.ROLE_LABELS[r]} for r in rbac.ROLES],
            "maintainer": rbac.maintainer_perms(st),
            "simple": rbac.merged_simple(st),
            "simple_profiles": [{"id": p.get("id"), "name": p.get("name", "")}
                                for p in profiles_store.load() if p.get(rbac.SIMPLE_FIELD)],
        }

    @app.put("/api/roles/maintainer")
    async def put_maintainer_perms(body: MaintainerPermsBody) -> dict[str, Any]:
        perms = rbac.merged_perms(body.perms)

        def _mut(settings: dict) -> dict:
            settings["roles"] = {**(settings.get("roles") or {}), "maintainer": perms}
            return settings

        await asyncio.to_thread(settings_store.mutate, _mut)
        return {"maintainer": perms}

    @app.put("/api/roles/simple")
    async def put_simple_settings(body: SimpleSettingsBody) -> dict[str, Any]:
        contact = str(body.contact or "").strip()
        if len(contact) > rbac.SIMPLE_CONTACT_MAX:
            raise HTTPException(400, f"連絡先メッセージは {rbac.SIMPLE_CONTACT_MAX} 文字以内で入力してください")

        def _mut(settings: dict) -> dict:
            settings["simple"] = {**(settings.get("simple") or {}), "contact": contact}
            return settings

        await asyncio.to_thread(settings_store.mutate, _mut)
        return {"simple": {"contact": contact}}

    # -------------------------------------------------------------- system

    @app.get("/api/system")
    async def get_system() -> dict[str, Any]:
        host = await asyncio.to_thread(sysinfo.host_snapshot, str(root))
        gpu = await sysinfo.gpu_snapshot()
        return {"host": host, "oom": await asyncio.to_thread(manager.oom_status), **gpu}

    # ----------------------------------------------------------------- oom

    @app.get("/api/oom")
    async def get_oom() -> dict[str, Any]:
        """OOM 対策の状態: 設定 / 適用状況 / メモリ逼迫 / kill 痕跡。"""
        return await asyncio.to_thread(manager.oom_status)

    @app.post("/api/oom")
    async def post_oom(body: dict[str, Any]) -> dict[str, Any]:
        cfg = oom.merged_settings({**(settings_store.load() or {}).get("oom", {}),
                                   **(body or {})})

        def _mut(settings: dict) -> dict:
            settings["oom"] = cfg
            return settings

        await asyncio.to_thread(settings_store.mutate, _mut)
        # 保存した設定をその場で再適用 (自分自身 + 起動中セッションのツリー)
        return await asyncio.to_thread(manager.apply_oom_settings, cfg)

    # ------------------------------------------------------------- state

    @app.get("/api/state")
    async def get_state(request: Request) -> dict[str, Any]:
        # フォーク系バックエンドは module/fork/ に clone が無い (未インストール) 場合、UI に出さない
        visible = [bid for bid in BACKENDS
                   if bid not in FORK_CLONE_DIRS or fork_dir(root, FORK_CLONE_DIRS[bid])]
        dets = await asyncio.gather(*[detect(bid) for bid in visible])
        backends = [backend_public(bid, det) for bid, det in zip(visible, dets)]
        system = {
            "hostname": socket.gethostname(),
            "ip": lan_ip(),
            "root": str(root),
            "platform": platform.platform(),
            "version": __version__,
            "server_time": now(),
        }
        profiles: list[dict[str, Any]] = profiles_store.load()
        sessions = manager.public_sessions()
        perms = getattr(request.state, "perms", None)
        if perms is not None:                      # 認証 ON のときだけロールで絞る
            if not perms.get("dashboard", True):   # ホスト詳細を開示しない
                system = {k: system[k] for k in ("hostname", "version", "server_time")}
            if not perms.get("config.read", True):  # 設定値・コマンドを開示しない
                profiles = [rbac.redact_profile(p) for p in profiles]
                for s in sessions:
                    for k in ("argv", "cwd", "log"):
                        s[k] = ""
        return {
            "system": system,
            "backends": backends,
            "profiles": profiles,
            "sessions": sessions,
        }

    # ----------------------------------------------------------- profiles

    def validate_profile(body: ProfileBody) -> dict[str, Any]:
        if body.backend not in BACKENDS:
            raise HTTPException(400, "バックエンドを選択してください")
        env = {}
        for k, v in (body.env or {}).items():
            k = str(k).strip()
            if k and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                raise HTTPException(400, f"環境変数名が無効です: {k}")
            if k:
                env[k] = str(v)
        togg = {f["key"] for f in BACKENDS[body.backend]["fields"] if f["type"] != "bool"}
        on = None if body.on is None else {str(k): bool(v) for k, v in body.on.items() if k in togg}
        return {
            "name": body.name.strip(),
            "backend": body.backend,
            "values": {k: v for k, v in (body.values or {}).items()},
            "on": on,
            "extra_args": body.extra_args or "",
            "env": env,
            "cwd": body.cwd or "",
            "command": body.command or "",
            "custom_only": bool(body.custom_only),
            "note": body.note or "",
            rbac.SIMPLE_FIELD: bool(body.simple_visible),
        }

    @app.get("/api/profiles")
    async def list_profiles(request: Request) -> Any:
        profs = profiles_store.load()
        perms = getattr(request.state, "perms", None)
        if perms is not None and not perms.get("config.read", True):
            return [rbac.redact_profile(p) for p in profs]
        return profs

    # --------------------------------------------- Strata / Maya のプロファイル専用 config
    # インストーラが作った共有 config (module/strata/strata-*.json / module/maya/maya-*.json)
    # をプロファイルがそのまま参照すると、片方の編集 / キャリブレーションがもう片方へ
    # 漏れる (Basalt / freetoken-fork が専用 JSON で解いているのと同じ問題)。
    # 参照を「モデル名-uuid8」の専用コピー (data/launch、Basalt と同じ置き場) へ張り替える。

    def _installer_config_dirs() -> list[Path]:
        dirs = [root / "module/strata", root / "module/maya"]
        for cand in (root / "module/fork/strata", root / "module/fork/Strata"):
            if cand.is_dir():
                dirs.append(cand)
                break
        return dirs

    def _personalize_config(prof: dict[str, Any], *, is_new: bool = False,
                            old_config: str = "") -> bool:
        """Strata / Maya の共有 installer config 参照を専用コピーへ張り替える。
        コピーを作ったら True。エンジンログ (config の log) も専用名にして共有しない。
        is_new (新規 / 複製 / インポート) では他プロファイルの専用コピーを引き継いだ
        場合もこの ID 専用へ作り直す (Basalt の複製と同じ規律)。"""
        bid = str(prof.get("backend") or "")
        if bid not in ("maya", "strata", "strata-fork"):
            return False
        v = prof.setdefault("values", {})
        raw = str(v.get("config") or "").strip()
        if not raw:
            return False
        p = Path(raw).expanduser()
        cp = (p if p.is_absolute() else root / p).resolve()
        launch_dir = (root / "data" / "launch").resolve()
        installer = any(d.resolve() in cp.parents for d in _installer_config_dirs())
        inherited = (is_new and launch_dir in cp.parents and cp.name.startswith(f"{bid}-"))
        if not installer and not inherited:
            return False                    # 既に専用コピー / ユーザー指定パスは触らない
        if not cp.is_file():
            return False
        try:
            doc = json.loads(cp.read_text("utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(doc, dict):
            return False
        # 更新時は既存の専用コピーを再利用 (ウィザード再実行で uuid が増殖しない)
        reuse = Path(old_config) if old_config else None
        if reuse is not None and not reuse.is_absolute():
            reuse = root / reuse
        if (reuse is not None and reuse.resolve().parent == launch_dir
                and reuse.name.startswith(f"{bid}-") and reuse.is_file()):
            dest = reuse
        else:
            label = str(doc.get("model_name") or cp.stem)
            slug = re.sub(r"[^A-Za-z0-9._-]+", "-",
                          label.replace("\\", "/").rstrip("/").split("/")[-1]).strip("-.")[:48]
            dest = launch_dir / f"{bid}-{slug or bid}-{uuid.uuid4().hex[:8]}.json"
        if isinstance(doc.get("log"), str) and doc["log"]:
            doc["log"] = str(cp.parent / f"{dest.stem}.log")
        # どの installer config から作ったか (ウィザードのエンジン値 lookup が
        # 専用コピー名でも純正表の config を引けるようにする backlink)
        if installer:
            doc["source_config"] = cp.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "utf-8")
        tmp.replace(dest)
        v["config"] = str(dest)
        return True

    @app.post("/api/profiles", status_code=201)
    async def create_profile(body: ProfileBody) -> dict[str, Any]:
        data = validate_profile(body)
        data["id"] = new_id("p")
        data["created_at"] = now()
        data["updated_at"] = now()
        # Strata / Maya: 共有 installer config / 他プロファイルの専用コピーは
        # このプロファイル専用の「モデル名-uuid8」コピーへ張り替える
        _personalize_config(data, is_new=True)
        # Basalt はモデルが入っていれば保存と同時に設定 JSON も作る (フォームの値をそのまま
        # 反映した v2 config)。モデル未設定 (mock 用途) は作らず、後から作成ボタンで補える。
        # 複製 / インポートで他プロファイルの生成 JSON を引き継いだ場合も、この ID 専用の
        # パスへ作り直す (共有すると片方の変更がもう片方へ漏れる) — 手編集の印も落として
        # 再生成対象に戻す。
        if data.get("backend") == "basalt":
            data.get("values", {}).pop("config_manual", None)
        if data.get("backend") == "basalt" and _basalt_should_seed(data):
            try:
                _path, rel, _cfg = _basalt_config_write(_basalt_ready(data))
            except ValueError:
                rel = ""
            if rel:
                data.setdefault("values", {})["config"] = rel
                if not isinstance(data.get("on"), dict):
                    data["on"] = {}
                data["on"]["config"] = True
        profiles_store.mutate(lambda lst: lst.append(data))
        return data

    @app.put("/api/profiles/{profile_id}")
    async def update_profile(profile_id: str, body: ProfileBody) -> dict[str, Any]:
        data = validate_profile(body)

        def _upd(lst: list) -> dict:
            for i, p in enumerate(lst):
                if p["id"] == profile_id:
                    merged = {**p, **data, "updated_at": now()}
                    # Strata / Maya: 共有 installer config を掴んだら専用コピーへ
                    _personalize_config(merged, old_config=str((p.get("values") or {}).get("config") or ""))
                    # Basalt: 生成済みの設定 JSON を使っているプロファイルは、保存のたびに
                    # フォーム値 (コンテキスト長 / KV / 並列 / GPU …) を JSON へ反映する。
                    # 手書き JSON (別パス) や config を明示 OFF にしたプロファイルは触らない。
                    if merged.get("backend") == "basalt" and _basalt_config_owned(merged):
                        try:
                            _p, rel, _c = _basalt_config_write(_basalt_ready(merged))
                        except ValueError:
                            rel = ""
                        if rel:
                            merged.setdefault("values", {})["config"] = rel
                            if not isinstance(merged.get("on"), dict):
                                merged["on"] = {}
                            merged["on"]["config"] = True
                    lst[i] = merged
                    return merged
            raise HTTPException(404, "プロファイルが見つかりません")
        return profiles_store.mutate(_upd)

    @app.delete("/api/profiles/{profile_id}")
    async def delete_profile(profile_id: str) -> dict[str, Any]:
        running = [s for s in manager.sessions.values()
                   if s["profile_id"] == profile_id and s["status"] in ("running", "starting", "stopping")]
        if running:
            raise HTTPException(409, "このプロファイルで起動中のサーバーがあります")

        def _del(lst: list) -> bool:
            before = len(lst)
            gone = [p for p in lst if p["id"] == profile_id]
            lst[:] = [p for p in lst if p["id"] != profile_id]
            # 生成した設定 JSON / 起動 JSON は孤立ファイルとして残さない。
            # 起動 JSON は同名の .sh と一組で削除する (data/launch/ の生成物だけ。
            # ユーザーの手書き JSON には触らない)。まだ他のプロファイルが参照して
            # いる共有 config は削除しない (残るプロファイルの起動を壊さない)。
            launch = datadir.launch_dir(root).resolve()
            still_referenced: set[Path] = set()
            for p in lst:
                raw = str((p.get("values") or {}).get("config") or "").strip()
                if raw:
                    rp = Path(raw).expanduser()
                    try:
                        still_referenced.add((rp if rp.is_absolute() else root / rp).resolve())
                    except OSError:
                        pass
            for p in gone:
                bid = p.get("backend")
                if bid == "basalt":
                    # data/launch/basalt-<id>.json のみ
                    with contextlib.suppress(OSError):
                        _basalt_config_path(profile_id).unlink(missing_ok=True)
                    continue
                cp = Path(str((p.get("values") or {}).get("config") or ""))
                if not cp.is_absolute():
                    cp = root / cp
                if cp.resolve().parent != launch or cp.resolve() in still_referenced:
                    continue
                sh = cp.with_suffix(".sh")
                if bid in ("maya", "strata", "strata-fork"):
                    # プロファイル専用 config (data/launch/<backend>-<slug>-<uuid8>.json)
                    if cp.name.startswith(f"{bid}-"):
                        with contextlib.suppress(OSError):
                            cp.unlink(missing_ok=True)
                        if datadir.sh_owned(sh):
                            with contextlib.suppress(OSError):
                                sh.unlink(missing_ok=True)
                elif bid in ("freetoken", "freetoken-fork"):
                    # 起動 JSON + 同名 .sh の一組。生成物だけ削除する
                    # (.sh の生成目印 か freetoken-<id>.json の固定名で判定)
                    if datadir.sh_owned(sh) or cp.name == f"freetoken-{profile_id}.json":
                        with contextlib.suppress(OSError):
                            cp.unlink(missing_ok=True)
                            sh.unlink(missing_ok=True)
            return len(lst) < before
        if not profiles_store.mutate(_del):
            raise HTTPException(404, "プロファイルが見つかりません")
        return {"ok": True}

    # --------------------------------------------- FreeToken 起動 JSON (Strata 方式)
    # JSON を起動構成の正とし、プロファイルはユーザー最小パラメータ (port / api_key /
    # env 上書き) だけを持つ。キャリブレーションの勝者 env と machine-fit の
    # --moe-ram-budget はこの JSON へ自動記載される (calibrate._ft_launch_update)。

    def _launch_profile(profile_id: str) -> dict[str, Any]:
        prof = next((p for p in profiles_store.load() if p.get("id") == profile_id), None)
        if prof is None:
            raise HTTPException(404, "プロファイルが見つかりません")
        bid = prof.get("backend") or ""
        b = backend_for(root, bid) if bid in BACKENDS else None
        if not b or not b.get("launch_json"):
            raise HTTPException(400, "このバックエンドは起動 JSON に対応していません")
        return prof

    def _launch_new_path(prof: dict[str, Any], b: dict[str, Any],
                         profile_id: str) -> Path:
        """起動 JSON の保存先。data/launch/ (gitignore 済み) へ「モデル名-uuid」の
        一意なベース名で置く (同名の .sh と一組)。すでに data/launch/ 配下に
        あれば再生成でも同じ名前を使い続ける。freetoken-fork は以前
        module/fork/freetoken に置いていたが data/launch/ へ移した
        (既存分は datadir.migrate_data_layout が移行)。他バックエンドは
        values.config か data/launch/freetoken-<id>.json。"""
        v = prof.get("values") or {}
        cur = launch_json_path(root, prof)
        launch = datadir.launch_dir(root).resolve()
        if cur is not None and launch in cur.resolve().parents:
            return cur
        if prof.get("backend") == "freetoken-fork":
            label = str(v.get("served_model_name") or prof.get("name")
                        or Path(str(v.get("model_path") or "")).name or "freetoken")
            slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label.replace("\\", "/")
                          .rstrip("/").split("/")[-1]).strip("-.")[:48]
            return launch / f"{slug or 'freetoken'}-{uuid.uuid4().hex[:8]}.json"
        return cur if cur is not None else root / "data" / "launch" / f"freetoken-{profile_id}.json"

    def _launch_sh_text(path: Path, doc: dict[str, Any]) -> str:
        """起動 JSON と同名・同梱の起動シェルスクリプト本文 (Strata の run-*.sh 相当)。"""
        py = str(doc.get("python") or sys.executable)
        cwd = str(doc.get("cwd") or path.parent)
        head = ("#!/bin/sh\n"
                f"# llm-launcher 起動スクリプト — 起動の正は同名の起動 JSON です\n"
                f"# config: {path}\n")
        if (Path(cwd) / "python" / "freetoken" / "serve_spec.py").is_file():
            # JSON を正として起動 (llm-launcher の起動と完全一致, --port 等も上書き可)
            return (head
                    + "# 使い方: ./" + path.stem + ".sh [--port N] [--api-key KEY] [--dry-run]\n"
                    + f'cd "{cwd}"\n'
                    + f'exec "{py}" -m freetoken.serve_spec "{path}" "$@"\n')
        args = " ".join(shlex.quote(str(a)) for a in (doc.get("argv") or []))
        return head + f'cd "{cwd}"\n' + f'exec "{py}" {args} "$@"\n'

    def _launch_write_pair(path: Path, doc: dict[str, Any]) -> Path:
        """起動 JSON と同名 .sh を原子的に書き出す。返り値は .sh のパス。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", "utf-8")
        tmp.replace(path)
        sh = path.with_suffix(".sh")
        sh.write_text(_launch_sh_text(path, doc), "utf-8")
        sh.chmod(0o755)
        return sh

    @app.get("/api/profiles/{profile_id}/launch-json")
    async def get_launch_json(profile_id: str) -> dict[str, Any]:
        prof = _launch_profile(profile_id)
        path = launch_json_path(root, prof)
        if path is None or not path.is_file():
            return {"ok": True, "exists": False, "path": str(path) if path else ""}
        try:
            doc = json.loads(path.read_text("utf-8"))
        except ValueError as e:
            raise HTTPException(400, f"起動 JSON を解析できません: {e}")
        return {"ok": True, "exists": True, "path": str(path), "launch": doc}

    @app.put("/api/profiles/{profile_id}/launch-json")
    async def put_launch_json(profile_id: str, body: dict[str, Any]) -> dict[str, Any]:
        prof = _launch_profile(profile_id)
        path = launch_json_path(root, prof)
        if path is None:
            path = root / "data" / "launch" / f"freetoken-{profile_id}.json"
        try:
            doc = json.loads(str(body.get("text") or ""))
        except ValueError as e:
            raise HTTPException(400, f"JSON として解析できません: {e}")
        if not isinstance(doc, dict) or not doc.get("argv"):
            raise HTTPException(400, "起動 JSON には argv (空でないリスト) が必要です")
        sh = _launch_write_pair(path, doc)
        return {"ok": True, "path": str(path), "sh": str(sh)}

    @app.post("/api/profiles/{profile_id}/launch-json")
    async def export_launch_json(profile_id: str) -> dict[str, Any]:
        """全項目モードの現値を argv/env へレンダリングして起動 JSON に書き出し、
        プロファイルを config 主体モードへ切り替える (values.config = JSON パス)。
        data/launch/ (gitignore 済み) へ「モデル名-uuid」同名の .json / .sh
        一組として保存する (freetoken-fork も同じ置き場)。"""
        prof = _launch_profile(profile_id)
        # モデルなしの起動JSONは argparse エラーで起動不能になるため生成しない
        # (セットアップ画面の守卫と二重の防御。2026-10-30 の起動失敗の実例)。
        v0 = prof.get("values") or {}
        if not str(v0.get("model_path") or v0.get("model") or "").strip():
            raise HTTPException(400, "モデルが未設定のため起動 JSON を生成できません。"
                                     "先にモデルをダウンロード / 選択してください")
        rendered = dict(prof)
        rendered["values"] = {k: v for k, v in (prof.get("values") or {}).items()
                              if k != "config"}
        b = backend_for(root, prof["backend"])
        try:
            argv = manager.build_argv(rendered)
        except ValueError as e:
            raise HTTPException(400, str(e))
        launch = {
            "python": argv[0],
            "argv": argv[1:],
            "cwd": str(root / b["module_path"]),
            "env": {str(k): str(v) for k, v in
                    (rendered.get("_resolved_env") or rendered.get("env") or {}).items()},
            "port": port_from_argv(argv) or int(b.get("default_port") or 0),
            "model_name": str((prof.get("values") or {}).get("served_model_name")
                              or prof.get("name") or ""),
        }
        # data/launch/ へ モデル名+uuid 一組 (json/sh) で保存
        path = _launch_new_path(prof, b, profile_id)
        sh = _launch_write_pair(path, launch)

        def _set(lst: list) -> bool:
            for p in lst:
                if p.get("id") == profile_id:
                    p.setdefault("values", {})["config"] = str(path)
                    return True
            return False
        profiles_store.mutate(_set)
        return {"ok": True, "path": str(path), "sh": str(sh), "launch": launch}

    # ------------------------------------------------- Basalt の設定 JSON (v2)
    def _basalt_config_profile(profile_id: str) -> dict[str, Any]:
        prof = manager.find_profile(profile_id)
        if not prof:
            raise HTTPException(404, "プロファイルが見つかりません")
        if prof.get("backend") != "basalt":
            raise HTTPException(400, "このバックエンドは basalt の設定 JSON に対応していません")
        return prof

    def _basalt_config_path(profile_id: str) -> Path:
        return root / "data" / "launch" / f"basalt-{profile_id}.json"

    def _basalt_ready(prof: dict[str, Any]) -> dict[str, Any]:
        """生成用のコピー: on に載っていない (= 呼び出し側が部分的な on を送った) 項目でも、
        値が入っていれば有効として扱う (render_argv の旧来動作と同じ)。明示 OFF は尊重する。

        values は v0.6 以前のキー名 (parallel など) を現行キーへ寄せるため
        basalt_legacy_values を通す — on の補完と basalt_config_for が同じキーを見る。
        """
        out = dict(prof)
        vals = basalt_legacy_values(out.get("values"))
        out["values"] = vals
        on = out.get("on")
        if isinstance(on, dict):
            on = dict(on)
            for f in BACKENDS["basalt"]["fields"]:
                k = f["key"]
                if k not in on and str(vals.get(k) or "").strip():
                    on[k] = True
            out["on"] = on
        return out

    def _basalt_generated_path(value: str) -> bool:
        """data/launch/basalt-*.json (このランチャーが生成した設定 JSON) を指すか。"""
        if not value:
            return False
        p = Path(os.path.expanduser(str(value)))
        if not p.is_absolute():
            p = root / p
        return (p.parent == root / "data" / "launch"
                and p.name.startswith("basalt-") and p.suffix == ".json")

    def _basalt_config_owned(prof: dict[str, Any]) -> bool:
        """このランチャーが管理してよい設定 JSON か (未設定 or data/launch の生成物)。

        手書き JSON を指しているプロファイルや、config を明示 OFF にしたものは触らない
        (保存のたびに上書きしてユーザーの編集を壊さないため)。config_manual は
        「編集画面で JSON を直接保存した」印 — フォーム値の自動再生成だけは止まり、
        JSON 主体モード (on.config=true) と編集画面の表示はそのまま続く。
        """
        v = prof.get("values") or {}
        cur = str(v.get("config") or "").strip()
        if cur and str(v.get("config_manual") or "").strip():
            return False
        on = prof.get("on")
        if isinstance(on, dict) and on.get("config") is False:
            return False
        return (not cur) or _basalt_generated_path(cur)

    def _basalt_should_seed(prof: dict[str, Any]) -> bool:
        """作成時に設定 JSON を作り直すか (未設定 / 生成物を引き継いだ複製・インポート)。"""
        return _basalt_config_owned(prof)

    def _basalt_config_write(prof: dict[str, Any]) -> tuple[Path, str, dict[str, Any]]:
        """プロファイルの値から basalt_config.json (v2) を data/launch/ に書き、絶対パスを返す。

        返すパスはそのままプロファイルの --config 値にする (launcher の cwd に依存しない)。
        ValueError は「モデル未設定 / 数値の書式誤り」などで、API 側は 400 に変換する。
        """
        cfg = basalt_config_for(prof, root=root)
        path = _basalt_config_path(str(prof["id"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path, str(path), cfg

    @app.get("/api/profiles/{profile_id}/config-json")
    async def get_config_json(profile_id: str) -> dict[str, Any]:
        prof = _basalt_config_profile(profile_id)
        # values.config が指すファイルを読む (data/launch 生成物以外 = 手書き JSON でも
        # 表示が実体に追従する)。未設定ならこの ID 専用の生成予定パス。
        cur = str((prof.get("values") or {}).get("config") or "").strip()
        path = Path(os.path.expanduser(cur)) if cur else _basalt_config_path(profile_id)
        if not path.is_absolute():
            path = root / path
        if not path.is_file():
            return {"ok": True, "exists": False, "path": str(path), "current": cur}
        try:
            doc = json.loads(path.read_text("utf-8"))
        except ValueError as e:
            raise HTTPException(400, f"設定 JSON を解析できません: {e}")
        return {"ok": True, "exists": True, "path": str(path), "config": doc,
                "current": str((prof.get("values") or {}).get("config") or "")}

    @app.post("/api/profiles/{profile_id}/config-json", status_code=201)
    async def create_config_json(profile_id: str) -> dict[str, Any]:
        """現在のフォーム値から basalt の設定 JSON を作り直し、プロファイルの --config に繋ぐ。"""
        prof = _basalt_config_profile(profile_id)
        try:
            # 呼び出し側 (ウィザード保存後の再生成) が部分的な on を送っても、値が入った
            # 項目は生成に含める (_basalt_ready と同じ補完)。明示 OFF は尊重する。
            path, rel, cfg = _basalt_config_write(_basalt_ready(prof))
        except ValueError as e:
            raise HTTPException(400, str(e))

        def _set(lst: list) -> bool:
            for p in lst:
                if p.get("id") == profile_id:
                    p.setdefault("values", {})["config"] = rel
                    # 明示的な作り直しなので手編集の印を落とす (以後の保存は再生成対象)
                    p["values"].pop("config_manual", None)
                    if not isinstance(p.get("on"), dict):
                        p["on"] = {}
                    p["on"]["config"] = True
                    p["updated_at"] = now()
                    return True
            return False
        profiles_store.mutate(_set)
        return {"ok": True, "path": str(path), "config": cfg}

    def _basalt_backfill(prof: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
        """編集保存した設定 JSON の models[0] / server / engine をフォーム項目へ逆写しする。

        basalt は --config 下で JSON が正 (CLI にモデル項目を送らない) なので、JSON 側が
        フォームの値と食い違っても起動には現れない。編集ダイアログは JSON 主体モードでは
        非 JSON 項目を描画しないが、解除 (全項目モード) した瞬間に古いフォーム値が正に
        なってコンテキスト長が化ける — JSON を保存した時点でフォームを JSON に追従させる。
        server の host / port と model はフォームの値を維持する (接続情報とモデルはフォーム側
        が正で、host は 0.0.0.0 / 空の往復で空にならないよう保つ。JSON に無い項目は on を
        立てない — 後からフォームで ON にできる)。
        """
        vals = dict(prof.get("values") or {})
        on = prof.get("on")
        on = dict(on) if isinstance(on, dict) else {}
        touched: list[str] = []
        models = cfg.get("models")
        m = models[0] if isinstance(models, list) and models and isinstance(models[0], dict) else {}
        srv = cfg.get("server") if isinstance(cfg.get("server"), dict) else {}
        eng = cfg.get("engine") if isinstance(cfg.get("engine"), dict) else {}
        fields = {f["key"]: f for f in BACKENDS["basalt"]["fields"]}
        for name, val in {**srv, **eng, **m}.items():
            key = name.replace("-", "_")
            f = fields.get(key)
            # host / port は --config でも CLI が運ぶ (CLI が JSON より優先) = フォームが正。
            # model / config / api_key もフォーム側が正なので JSON 側では上書きしない。
            if f is None or key in ("model", "config", "api_key", "host", "port") or val is None:
                continue
            if f["type"] == "bool":
                vals[key] = bool(val)
            else:
                vals[key] = str(val)
            on[key] = True
            touched.append(key)
        for key in ("host", "port"):
            if str(vals.get(key) or "").strip():
                on[key] = True
        if str(vals.get("model") or "").strip():
            on["model"] = True
        return {"values": vals, "on": on, "synced": touched}

    @app.put("/api/profiles/{profile_id}/config-json")
    async def put_config_json(profile_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """編集した basalt 設定 JSON を保存し、--config に繋ぎ、values へ逆写しする。

        作成 (POST) と違いフォームからの再生成ではないため、values に config_manual の印を
        置いて update_profile の自動再生成だけ止める (on.config は true のまま = JSON 主体
        モードは続く) — 「保存のたびにフォーム値で作り直し」はユーザーの手編集を黙って
        捨てる (2026-12-07 報告: JSON を直しても編集保存で元に戻る)。
        """
        prof = _basalt_config_profile(profile_id)
        raw = body.get("text")
        if isinstance(raw, str):
            try:
                doc = json.loads(raw)
            except ValueError as e:
                raise HTTPException(400, f"JSON として解析できません: {e}")
        elif isinstance(raw, dict):
            doc = raw
        else:
            raise HTTPException(400, "text (JSON 文字列) を指定してください")
        if not isinstance(doc, dict) or doc.get("version") != 2:
            raise HTTPException(400, "basalt 設定 JSON は version: 2 のオブジェクトではありません")
        models = doc.get("models")
        if not isinstance(models, list) or not models or not isinstance(models[0], dict) \
                or not str(models[0].get("model") or "").strip():
            raise HTTPException(400, "models[0].model (モデルのパス) を指定してください")
        path = _basalt_config_path(profile_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rel = str(path)
        back = _basalt_backfill(prof, doc)

        def _set(lst: list) -> dict:
            for i, p in enumerate(lst):
                if p.get("id") != profile_id:
                    continue
                p.setdefault("values", {})["config"] = rel
                # 手編集の印: 以後の「保存」でフォーム値の自動再生成を受け付けない
                # (JSON 主体モード自体は on.config=true のまま続く)
                p["values"]["config_manual"] = "1"
                if not isinstance(p.get("on"), dict):
                    p["on"] = {}
                p["on"]["config"] = True
                p["values"].update(back["values"])
                p["on"].update(back["on"])
                p["updated_at"] = now()
                return p
            raise HTTPException(404, "プロファイルが見つかりません")
        prof = profiles_store.mutate(_set)
        return {"ok": True, "path": str(path), "config": doc, "synced": back["synced"],
                "values": prof["values"], "on": prof["on"]}

    # ------------------------------------- Strata / Maya の config args (ウィザード ③)
    # エンジン本体のノブ (コンテキスト長 / KV 形式 / TP) は strata-<model>.json /
    # maya-<model>.json の "args" に入る。ウィザード ③ は FreeToken 基準と同じ質問を
    # バックエンド共通で出し、その回答をここへ書き戻す (純正 setup.py も args の
    # --max-context / --kv を直接書き換えるのと同じ作法)。
    _CONFIG_ARGS_BACKENDS = {"strata", "strata-fork", "maya"}
    _CONFIG_ARG_FLAGS = {"--max-context", "--kv", "--tp"}

    def _config_args_path(prof: dict[str, Any]) -> Path:
        if (prof.get("backend") or "") not in _CONFIG_ARGS_BACKENDS:
            raise HTTPException(400, "このバックエンドは config args 編集に対応していません")
        p = launch_json_path(root, prof)      # values.config の解決 (root 相対も絶対も)
        if p is None:
            raise HTTPException(400, "プロファイルに設定 JSON (--config) がありません")
        p = p.resolve()
        mod = (root / "module").resolve()
        launch = (root / "data" / "launch").resolve()
        bid = str(prof.get("backend") or "")
        in_mod = mod in p.parents and (p.name.startswith("strata-") or p.name.startswith("maya-"))
        # プロファイル専用コピー (data/launch/<backend>-<slug>-<uuid8>.json) も編集可
        personal = launch in p.parents and p.name.startswith(f"{bid}-")
        if p.suffix != ".json" or not (in_mod or personal):
            raise HTTPException(400, "module/ 配下の strata-*.json / maya-*.json か専用 config コピーだけ編集できます")
        return p

    def _config_args_doc(p: Path) -> dict[str, Any]:
        try:
            doc = json.loads(p.read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise HTTPException(400, f"設定 JSON を解析できません ({p.name}): {e}")
        if not isinstance(doc.get("args"), list):
            raise HTTPException(400, f"設定 JSON に args がありません: {p.name}")
        return doc

    @staticmethod
    def _config_args_map(doc: dict[str, Any]) -> dict[str, str]:
        args = doc["args"]
        return {str(a): str(args[i + 1]) for i, a in enumerate(args[:-1])
                if str(a) in _CONFIG_ARG_FLAGS}

    def _config_gpu_info(prof: dict[str, Any], doc: dict[str, Any]) -> tuple[str, list[int], bool]:
        """Strata の GPU 選択状況 (③ の「GPU の使い方」質問用)。
        現在値 ("auto" / "0" / "0,1")、usable カード、家系の multi_gpu 可否。
        純正 offer_together と同じく config の gpu / gpus_asked / layer_split が正。"""
        g = doc.get("gpu")
        cur = ",".join(str(x) for x in g) if isinstance(g, list) else (str(g) if g is not None else "auto")
        bid = prof.get("backend") or "strata"
        opts = strata_setup.load_options(root / backend_for(root, bid)["module_path"])
        usable = [int(x["index"]) for x in ((opts.get("pc") or {}).get("gpus") or []) if x.get("usable")]
        multi = True
        # 専用コピー (data/launch/strata-<slug>-<uuid8>.json) は source_config で
        # 元の installer config 名を引く (家系の multi_gpu 判定が名前一致のため)
        name = str(doc.get("source_config")
                   or Path(str((prof.get("values") or {}).get("config") or "")).name)
        for f in (opts.get("families") or {}).values():
            for m, md in (f.get("models") or {}).items():
                if name == f"strata-{(str(f.get('tag') or '') + m).lower()}.json":
                    m_ok = (md.get("multi_gpu") if isinstance(md, dict) and "multi_gpu" in md
                            else f.get("multi_gpu", True))
                    multi = m_ok is not False
        return cur, usable, multi

    def _strata_config_family(prof: dict[str, Any], doc: dict[str, Any]) -> str | None:
        """Strata の config の家系 (load_options の表の arch が単一の源)。
        Flash-Next 系は arch を持たないので None。0.2.19+ の独自エンジン家系
        (hy4-flash / inkling-2-mini) と own-path (qwen36) は arch で判定する。"""
        bid = prof.get("backend") or "strata"
        opts = strata_setup.load_options(root / backend_for(root, bid)["module_path"])
        return strata_setup.config_family(doc, opts.get("families") or {})

    def _maya_config_family(doc: dict[str, Any]) -> str:
        """maya-<model>.json の家系 (maya_quants.family_of と同じ見立て):
        installer.family → exe 名 → args の順で判定する (maya_setup と単一の実装)。"""
        return maya_setup.config_family(doc)

    def _maya_config_info(doc: dict[str, Any]) -> dict[str, Any]:
        """Maya の家系別編集可否 (③ の質問出し分け用)。エンジン実装が単一の源:
        GLM / Qwen (maya エンジン) は --kv を持ち --tp は無い (複数 GPU は config の
        gpu = layer split)。DeepSeek / MiniMax EXL3 (maya-ds4 / maya-mm3) は --tp を持ち
        --kv は無い (KV はエンジン固有)。MiniMax の GGUF は layer split (gpu)。
        Hy4-Flash (maya-hy4) は --tp auto|N を持つ。tp_auto は「選択カード全部で
        tensor parallel を構成する --tp N を導出」の意味 (DS4 の min(2, N) ではない)。
        auto を書かない理由: 2 枚での auto 既定は layer split だが、その GPU 間活性コピー
        (cudaMemcpyPeerAsync の P2P DMA) が Blackwell + PCIe PHB 環境でデータを壊す
        (2026-11-21 実測: 単一 GPU / --tp 2 は正常、layer split は乱码)。TP の all-reduce は
        host pinned memory 経由 (16 host threads) なのでこの環境でも正しい。
        KV はエンジン固有 (--kv auto/q8)。
        GLM-5.3 (744B, glm-dsa) は家系 glm だが KV が INT8 latent 固定なので --kv 編集不可。
        Inkling-2-Mini (ik2, maya-ik2) は --kv / --tp が無い (KV は IK2_KV env・
        エンジン固有。2 GPU はエキスパート分割で --tp ではない)。v1.1.74+ は
        NVIDIA 2 枚まで (gpu_max=2。Linux のみ)・Windows + NVIDIA 対応。"""
        fam = _maya_config_family(doc)
        inst = doc.get("installer") or {}
        tp_ok = fam in ("deepseek", "hy4") or \
            (fam == "minimax" and (inst.get("mm3_quant") or "exl3") == "exl3")
        kv_ok = fam in ("glm", "qwen") and not maya_setup.config_is_g53(doc)
        g = doc.get("gpu")
        cur = ",".join(str(x) for x in g) if isinstance(g, list) else (str(g) if g is not None else "auto")
        opts = maya_setup.load_options(root / "module" / "maya")
        usable = [int(x["index"]) for x in ((opts.get("pc") or {}).get("gpus") or []) if x.get("usable")]
        return {"family": fam, "kv_ok": kv_ok, "tp_ok": tp_ok, "tp_auto": fam == "hy4",
                "gpu": cur, "gpus": usable, "gpu_multi": True,
                **({"gpu_max": 2} if fam == "ik2" else {})}

    def _config_gpu_count(doc: dict[str, Any], usable: list[int]) -> int:
        """config の gpu が指すカード数。未設定 = CUDA_VISIBLE_DEVICES を絞らない =
        全 usable が見える (純正 child_env / gpu_list と同じ見立て)。"""
        g = doc.get("gpu")
        if isinstance(g, list):
            return len(g) or len(usable) or 1
        if g is None or str(g).strip() == "":
            return len(usable) or 1
        return len([x for x in str(g).split(",") if x.strip()]) or 1

    def _require_launch_config(profile: dict[str, Any]) -> None:
        """config 主体のバックエンド (Strata / Maya) は config 無しでは起動させない。
        純正 maya.sh は --config 無しだと「直近に使った config」を黙って拾うため、
        別モデル / 別 GPU 設定で起動する事故になる (2026-11-16 実害: config 未紐付けの
        プロファイルが maya-ds4.json (gpu 2 枚) で起動した)。custom_only は独自コマンドなので対象外。"""
        bid = profile.get("backend") or ""
        if bid in ("maya", "strata", "strata-fork") and not profile.get("custom_only") \
                and not str((profile.get("values") or {}).get("config") or "").strip():
            raise HTTPException(400, "このプロファイルには起動 config (strata-<model>.json / maya-<model>.json) が"
                                     "紐付いていません。セットアップウィザードでモデル設定を実行するか、"
                                     "プロファイル編集で config を指定してください")

    @app.get("/api/profiles/{profile_id}/config-args")
    async def get_config_args(profile_id: str) -> dict[str, Any]:
        """③ のプリフィル用: config の編集可能ノブの現在値を返す。
        Strata 系は GPU の使い方 (gpu / gpus / gpu_multi) も併せて返す。"""
        prof = manager.find_profile(profile_id)
        if not prof:
            raise HTTPException(404, "プロファイルが見つかりません")
        p = _config_args_path(prof)
        doc = _config_args_doc(p)
        out: dict[str, Any] = {"ok": True, "path": str(p), "args": _config_args_map(doc)}
        out["source_config"] = str(doc.get("source_config") or "")
        if (prof.get("backend") or "") in ("strata", "strata-fork"):
            cur, usable, multi = _config_gpu_info(prof, doc)
            out.update(gpu=cur, gpus=usable, gpu_multi=multi)
            # 家系 (arch 判定) と --kv 編集可否: --kv は Flash-Next 系のエンジン設定。
            # own-path (Qwen3.6) / Hy4-Flash / Inkling-2-Mini はエンジン固有で持たない
            fid = _strata_config_family(prof, doc)
            out.update(family=fid, kv_ok=fid is None)
        elif (prof.get("backend") or "") == "maya":
            # 家系別に編集できるノブが違う (GLM/Qwen: --kv + gpu / DS4/MM3-EXL3: --tp)
            out.update(_maya_config_info(doc))
        return out

    @app.post("/api/profiles/{profile_id}/config-args")
    async def update_config_args(profile_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """③ の保存: ホワイトリストのノブだけ書き戻す。
        args 系 (--max-context / --kv / --tp) は args と args_written へ、
        gpu は config 直下 (Strata: gpu / layer_split / gpus_asked、Maya: gpu)。
        Maya は全家系で gpu (カード選択) を編集できる。DS4 / MM3-EXL3 は --tp も
        持つが、純正 maya.py と同じく選んだカード枚数から導出する (min(2, 枚数)) —
        --tp だけ書いて gpu を放置すると「tp=1 なのに 2 枚 layer split」になる
        (2026-11-16 実害: gpu:[0,1] + --tp 1 で 2 枚起動 / 2 枚計測)。"""
        prof = manager.find_profile(profile_id)
        if not prof:
            raise HTTPException(404, "プロファイルが見つかりません")
        p = _config_args_path(prof)
        updates = body.get("updates")
        if not isinstance(updates, dict) or not updates:
            raise HTTPException(400, "updates (flag -> 値) が必要です")
        updates = dict(updates)
        is_strata = (prof.get("backend") or "") in ("strata", "strata-fork")
        is_maya = (prof.get("backend") or "") == "maya"
        doc = _config_args_doc(p)
        # Maya の家系別ノブ: GLM / Qwen = --kv + gpu、DS4 / MM3-EXL3 = gpu + --tp (導出)
        maya_info = _maya_config_info(doc) if is_maya else None
        gpu_val = updates.pop("gpu", None)
        if gpu_val is not None and not is_strata and not is_maya:
            raise HTTPException(400, "このバックエンドは gpu 編集に対応していません")
        clean: dict[str, str] = {}
        for flag, val in updates.items():
            sval = str(val).strip()
            if flag not in _CONFIG_ARG_FLAGS:
                raise HTTPException(400, f"編集できないフラグです: {flag}")
            if flag == "--max-context":
                if not sval.isdigit() or not 4096 <= int(sval) <= 4_194_304:
                    raise HTTPException(400, f"コンテキスト長が範囲外です: {sval}")
            elif flag == "--kv":
                if sval not in ("int8", "q4_0", "k8v4", "fp16"):
                    raise HTTPException(400, f"KV 形式が不正です: {sval}")
                if is_maya and not maya_info["kv_ok"]:
                    raise HTTPException(400, "このモデルは KV 形式の変更に対応していません (エンジン固有の形式です)")
                if is_strata and _strata_config_family(prof, doc) is not None:
                    # own-path (Qwen3.6) / Hy4-Flash / Inkling-2-Mini: --kv は
                    # Flash-Next 系の設定 (純正 setup も「Flash-Next settings」と warn)
                    raise HTTPException(400, "このモデルは KV 形式の変更に対応していません (エンジン固有の形式です)")
            elif flag == "--tp":
                # Hy4-Flash の --tp は auto|N (auto = 最大の同一 GPU グループで tensor
                # parallel、純正エンジン既定)。他は 1-16 の数値
                if is_maya and maya_info.get("tp_auto") and sval == "auto":
                    pass
                elif not sval.isdigit() or not 1 <= int(sval) <= 16:
                    raise HTTPException(400, f"TP 数が範囲外です: {sval}")
                if is_maya and not maya_info["tp_ok"]:
                    raise HTTPException(400, "このモデルは GPU 分割を GPU の使い方 (layer split) で設定します")
            clean[flag] = sval
        changed = False
        if gpu_val is not None and str(gpu_val).strip() != "auto":
            gv = str(gpu_val).strip()
            parts = [x.strip() for x in gv.split(",") if x.strip()]
            if not parts or not all(x.isdigit() for x in parts):
                raise HTTPException(400, f"GPU 指定が不正です: {gv}")
            sel = [int(x) for x in parts]
            if is_maya:
                usable, multi = maya_info["gpus"], maya_info["gpu_multi"]
            else:
                _, usable, multi = _config_gpu_info(prof, doc)
            if len(set(sel)) != len(sel) or any(i not in usable for i in sel):
                raise HTTPException(400, f"GPU 指定が検出外の GPU を指しています: {gv} (使える GPU: {usable})")
            if len(sel) >= 2 and not multi:
                raise HTTPException(400, "この系統は現在単一 GPU 専用です")
            gpu_max = maya_info.get("gpu_max") if is_maya else None
            if gpu_max and len(sel) > gpu_max:
                raise HTTPException(400, f"この系統が使えるのは最大 {gpu_max} 枚です")
            if len(sel) == 1:
                doc["gpu"] = sel[0]
                doc.pop("layer_split", None)
            else:
                doc["gpu"] = sel
                if is_strata:
                    doc["layer_split"] = doc.get("layer_split") or "auto"
            if is_strata:
                doc["gpus_asked"] = True      # 人が選んだ = 起動時に純正が再び聞かない
            if is_maya and maya_info["tp_ok"] and "--tp" not in updates:
                # 純正 maya.py と同じ: --tp は選んだカード枚数から導出 (min(2, 枚数))。
                # カード選択と矛盾する --tp を残さない (tp=1 + gpu 2 枚 = 2 枚 layer split)。
                # Hy4-Flash は選択カード全部の --tp N (tensor parallel)。auto を書くと
                # 2 枚で layer split になり、その P2P 活性コピーが Blackwell + PCIe PHB で
                # データを壊す (2026-11-21 実測)。TP は host 経由 sum で正しい
                tp = str(len(sel)) if maya_info.get("tp_auto") else str(min(2, len(sel)))
                doc["args"] = replace_arg(doc["args"], "--tp", tp)
                if isinstance(doc.get("args_written"), list):
                    doc["args_written"] = replace_arg(doc["args_written"], "--tp", tp)
            changed = True
        for flag, sval in clean.items():
            if flag == "--tp" and is_maya and sval.isdigit():
                # gpu 書き戻し後のカード数に対して検証する (このループは gpu ブロックの後)。
                # gpu 未設定 = CUDA_VISIBLE_DEVICES を絞らない = 全 usable が見える。
                # auto (Hy4-Flash) はエンジンがカード数から選ぶので検証しない
                cards = _config_gpu_count(doc, maya_info["gpus"])
                if int(sval) > cards:
                    raise HTTPException(400, f"TP 数がカード数を超えています: --tp {sval} (使える GPU: {cards} 枚)")
            doc["args"] = replace_arg(doc["args"], flag, sval)
            if isinstance(doc.get("args_written"), list):
                doc["args_written"] = replace_arg(doc["args_written"], flag, sval)
            changed = True
        if changed:
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            tmp.replace(p)
        out: dict[str, Any] = {"ok": True, "path": str(p), "args": _config_args_map(doc)}
        if is_strata:
            cur, usable, multi = _config_gpu_info(prof, doc)
            out.update(gpu=cur, gpus=usable, gpu_multi=multi)
        elif is_maya:
            out.update(_maya_config_info(doc))
        return out

    @app.get("/api/profiles/setup-options")
    async def profile_setup_options() -> dict[str, Any]:
        """プロファイル作成 + キャリブレーション ウィザード (/setup?flow=profile) の
        読み取り専用選択肢。インストール画面と同じ選択表だが profiles.edit だけで
        使える (install 権限不要)。ジョブ履歴 / ログは含まない — バックエンドの
        インストール検出・Strata / Maya のモデル表 + 設定済み config・セットアップ
        ジョブの実行中かどうかだけを返す。静的パスは {profile_id} 系より前に登録する
        こと (FastAPI は登録順マッチ)。"""
        await _warm_install_tags()
        specs = _installable_public()
        dets = await asyncio.gather(*[detect(s["id"]) for s in specs])
        installed = {s["id"]: bool(d.get("installed")) for s, d in zip(specs, dets)}

        async def _table(bid: str, setup_mod: Any) -> dict[str, Any]:
            # /api/installs/{strata,maya}-model と同じ中身 (表の単一の源は submodule)。
            # 未 clone / 読み出し失敗は load_options 側が available:false で返す
            mod = root / INSTALL_SPECS[bid]["module_path"]
            out = dict(await asyncio.to_thread(setup_mod.load_options, mod))
            out["configs"] = await asyncio.to_thread(setup_mod.installed_configs, mod)
            venv_base = strata_setup.setup_dir(mod) if bid == "strata" else mod
            out["venv_ready"] = (venv_base / ".venv" / "bin" / "python").is_file()
            return out

        return {"installable": specs, "installed": installed,
                "strata": await _table("strata", strata_setup),
                "maya": await _table("maya", maya_setup),
                "cache_dir": str(hf_hub_cache_dir()),
                "busy": installs.active_id is not None}

    @app.post("/api/preview")
    async def preview_command(body: ProfileBody) -> dict[str, Any]:
        data = validate_profile(body)
        data["id"] = "preview"
        try:
            argv = manager.build_argv(data)
            return {"ok": True, "backend": data["backend"], "argv": argv,
                    "command": " ".join(shlex.quote(a) for a in argv)}
        except ValueError as e:
            return {"ok": False, "error": str(e)}

    # ----------------------------------------------------------- sessions

    starting_profiles: set[str] = set()

    @app.post("/api/sessions", status_code=201)
    async def start_session(body: SessionStartBody, request: Request) -> dict[str, Any]:
        profile = manager.find_profile(body.profile_id)
        if not profile:
            raise HTTPException(404, "プロファイルが見つかりません")
        bid = profile.get("backend")
        if bid not in BACKENDS:
            raise HTTPException(400, "このプロファイルにバックエンドが設定されていません")
        _require_launch_config(profile)
        if body.profile_id in starting_profiles:
            raise HTTPException(409, "このプロファイルは現在起動処理中です")
        already = [s for s in manager.sessions.values()
                   if s["profile_id"] == body.profile_id
                   and s["status"] in ("running", "starting", "stopping")]
        if already:
            raise HTTPException(409, f"このプロファイルは起動済みです (セッション {already[0]['id']})")
        try:
            argv = manager.build_argv(profile)
            port = resolve_port(BACKENDS[bid], profile, argv)
        except ValueError as e:            # llama-server 未ビルド / python 未設定など
            raise HTTPException(400, str(e))
        if port and port_in_use(port) and not body.force:
            dup = [s for s in manager.sessions.values()
                   if s.get("port") == port and s["status"] in ("running", "starting")]
            who = f"起動中のサーバー ({dup[0]['profile_name']} / {dup[0]['backend_name']})" if dup else "他プロセス"
            raise HTTPException(409, f"ポート {port} は {who} が使用中です。"
                                     "問題なければ強制起動 (force) してください。")
        starting_profiles.add(body.profile_id)
        try:
            session = await manager.start(profile, force=bool(body.force),
                                          actor=current_user(request), via=VIA_UI)
        except MemoryGuardError as e:
            # メモリガードによる拒否 (UI は force 再試行で起動できる)
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except RuntimeError as e:
            raise HTTPException(400, str(e))
        finally:
            starting_profiles.discard(body.profile_id)
        return manager.session_public(session["id"])

    @app.post("/api/sessions/{sid}/stop")
    async def stop_session(sid: str) -> dict[str, Any]:
        if sid not in manager.sessions:
            raise HTTPException(404, "セッションが見つかりません")
        await manager.stop(sid)
        return manager.session_public(sid)

    @app.post("/api/sessions/{sid}/restart", status_code=201)
    async def restart_session(sid: str, request: Request,
                              body: StartBody = StartBody()) -> dict[str, Any]:
        old = manager.sessions.get(sid)
        if not old:
            raise HTTPException(404, "セッションが見つかりません")
        profile = manager.find_profile(old["profile_id"])
        if not profile:
            raise HTTPException(400, "元のプロファイルが削除されています")
        _require_launch_config(profile)   # 停止する前に検査 (config 無しで止めだけしない)
        await manager.stop(sid)
        try:
            # 停止後にメモリガードへ掛かることがあるので force は同じ形で引き継ぐ
            session = await manager.start(profile, force=bool(body.force),
                                          actor=current_user(request), via=VIA_UI)
        except MemoryGuardError as e:
            raise HTTPException(409, str(e))
        except (ValueError, RuntimeError) as e:
            raise HTTPException(400, str(e))
        return manager.session_public(session["id"])

    @app.delete("/api/sessions/{sid}")
    async def delete_session(sid: str) -> dict[str, Any]:
        s = manager.sessions.get(sid)
        if not s:
            raise HTTPException(404, "セッションが見つかりません")
        if s["status"] in ("running", "starting", "stopping"):
            raise HTTPException(409, "稼働中のセッションです。停止してから削除してください")
        manager.sessions.pop(sid)
        with contextlib.suppress(OSError):
            (root / s["log"]).unlink()
        manager._persist()
        return {"ok": True}

    @app.get("/api/sessions/{sid}/log")
    async def session_log(sid: str, cursor: int = 0) -> dict[str, Any]:
        try:
            return manager.read_log(sid, cursor)
        except KeyError:
            raise HTTPException(404, "セッションが見つかりません")

    # デコード速度グラフの差分計算状態 (vLLM / SGLang / llama.cpp / FreeToken 用)。
    # Strata 系 JSON /metrics は tok/s 履歴をサーバー自身が持つが、アクティブ数の
    # 履歴はサーバー側に出ないので全バックエンド共通で launcher 側が覚える。
    par_trackers: dict[str, pm.RateTracker] = {}

    def _par_model_info(tracker: pm.RateTracker, get: Any, kind: str) -> dict[str, Any]:
        """モデル名 / 最大コンテキストを /v1/models (vLLM/SGLang) か /props
        (llama.cpp) から初回だけ取る (毎秒のポーリングで叩かない)。"""
        if tracker.model_info is not None:
            return tracker.model_info
        info: dict[str, Any] = {"model": "", "max_context": None}
        try:
            doc = json.loads(get("/v1/models" if kind == "models" else "/props")
                             .decode("utf-8", "replace"))
            if not isinstance(doc, dict):
                doc = {}
            if kind == "models":
                data = doc.get("data")
                card = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
                info["model"] = card.get("id") or ""
                ctx = card.get("max_model_len")
                info["max_context"] = ctx if isinstance(ctx, int) and ctx > 0 else None
            else:
                path = doc.get("model_path") or ""
                info["model"] = doc.get("model_alias") or (
                    path.rsplit("/", 1)[-1] if path and path != "none" else "")
                settings = doc.get("default_generation_settings")
                n_ctx = settings.get("n_ctx") if isinstance(settings, dict) else None
                info["max_context"] = n_ctx if isinstance(n_ctx, int) and n_ctx > 0 else None
        except Exception:                                      # noqa: BLE001 — モデル名は補助情報
            pass
        tracker.model_info = info
        return info

    async def _parallel_other(sid: str, s: dict[str, Any], backend: str,
                              port: int, headers: dict[str, str]) -> dict[str, Any]:
        """Strata 系以外 (Prometheus /metrics ・ /v1/stats ・ /slots) の中継。"""
        tracker = par_trackers.get(sid)
        if tracker is None:
            tracker = par_trackers[sid] = pm.RateTracker()

        def _get(path: str) -> bytes:
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
            with urllib.request.urlopen(req, timeout=2.0) as r:
                return r.read()

        hint = {"sglang": " (SGLang は --enable-metrics が必要です)",
                "llamacpp": " (llama-server は --metrics / --slots が必要です)"}.get(backend, "")
        now = time.monotonic()
        if backend in ("freetoken", "freetoken-fork"):
            try:
                stats = json.loads((await asyncio.to_thread(_get, "/v1/stats"))
                                   .decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                raise HTTPException(e.code, f"サーバーの /v1/stats が HTTP {e.code} を返しました")
            except (urllib.error.URLError, OSError) as e:
                raise HTTPException(502, f"サーバーの /v1/stats を読み取れません: {e}")
            except ValueError as e:
                raise HTTPException(502, f"サーバーの /v1/stats を JSON として読み取れません: {e}")
            if not isinstance(stats, dict):
                raise HTTPException(502, "サーバーの /v1/stats が JSON オブジェクトではありません")
            frag = pm.normalize_freetoken(stats)
        elif backend in ("vllm", "sglang"):
            try:
                text = (await asyncio.to_thread(_get, "/metrics")).decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                raise HTTPException(e.code, f"サーバーの /metrics が HTTP {e.code} を返しました{hint}")
            except (urllib.error.URLError, OSError) as e:
                raise HTTPException(502, f"サーバーの /metrics に接続できません: {e}")
            sums, labels = pm.parse_prometheus(text)
            if not sums:
                raise HTTPException(502, f"サーバーの /metrics に Prometheus メトリクスがありません{hint}")
            norm = pm.normalize_vllm if backend == "vllm" else pm.normalize_sglang
            frag = norm(sums, labels, tracker, now)
            info = await asyncio.to_thread(_par_model_info, tracker, _get, "models")
            if not frag["server"]["model"]:
                frag["server"]["model"] = info.get("model") or ""
            frag["server"]["max_context"] = info.get("max_context")
        else:                                                   # llamacpp
            slot_rows: list[Any] = []
            try:
                rows = json.loads((await asyncio.to_thread(_get, "/slots"))
                                  .decode("utf-8", "replace"))
                slot_rows = rows if isinstance(rows, list) else []
            except Exception:                                   # noqa: BLE001 — --slots なしは 501。合算だけで描く
                pass
            sums: dict[str, float] = {}
            try:
                sums, _ = pm.parse_prometheus(
                    (await asyncio.to_thread(_get, "/metrics")).decode("utf-8", "replace"))
            except Exception:                                   # noqa: BLE001 — --metrics なしは 501。スロット差分で代用
                pass
            if not slot_rows and not sums:
                raise HTTPException(502, f"サーバーの /slots も /metrics も読み取れません{hint}")
            frag = pm.normalize_llamacpp(slot_rows, sums, tracker, now)
            info = await asyncio.to_thread(_par_model_info, tracker, _get, "props")
            frag["server"]["model"] = info.get("model") or ""
            frag["server"]["max_context"] = info.get("max_context")
        tracker.push_history(frag["live"]["tok_s"])
        tracker.push_prefill(frag["live"].get("prefill_tok_s_mean"))
        tracker.push_active(frag["live"]["active"])
        frag["live"]["prefill_tok_s"] = frag["live"].get("prefill_tok_s_mean")
        frag["live"]["last_prefill_tok_s"] = tracker.last_prefill_tok_s
        return {
            "sid": sid,
            "backend": backend,
            "backend_name": s.get("backend_name"),
            "fetched_at": time.time(),
            "server": frag["server"],
            "live": frag["live"],
            "history": {"tok_s": list(tracker.history),
                        "prefill_tok_s": list(tracker.prefill_history),
                        "slot_tok_s": [],
                        "active": list(tracker.active_history)},
            "slots": frag["slots"],
        }

    async def _parallel_doc(sid: str) -> dict[str, Any]:
        """ダッシュボードのデコード速度グラフ用: 稼働中サーバーの /metrics を中継する。

        Strata / Maya / Basalt 系は JSON /metrics、vLLM / SGLang / llama.cpp は
        Prometheus /metrics (+ llama.cpp は /slots)。FreeToken 系は新しいエンジンが
        basalt 形の JSON /metrics (+ /slots 行) を出すので同じ経路に合流し、live の
        無い旧エンジンは /v1/stats の合算にフォールバックする。
        ブラウザから直接叩くと CORS や API キーで失敗するため、起動中のポートへ
        launcher 同一オリジンでプロキシし、グラフに必要な値だけを正規化して返す。
        平均アクティブ数の背景サンプリングもこの正規化を再利用する。
        """
        s = manager.sessions.get(sid)
        if not s:
            raise HTTPException(404, "セッションが見つかりません")
        if not s.get("ready"):
            raise HTTPException(503, "サーバーは起動中です")
        port = s.get("port")
        if not port:
            raise HTTPException(400, "このセッションはポートを解決できていません")
        backend = s.get("backend")
        if backend not in pm.PAR_BACKENDS:
            raise HTTPException(400, "このバックエンドはデコード速度グラフに対応していません")
        key = api_key_from_argv(s.get("argv") or [])
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        # アクティブ数履歴は全バックエンド共通で launcher が覚える (サーバー側の
        # 60 秒履歴は tok/s だけ)。終了済みセッションの tracker はここで掃除する。
        for k in list(par_trackers):
            if k not in manager.sessions:
                del par_trackers[k]
        tracker = par_trackers.get(sid)
        if tracker is None:
            tracker = par_trackers[sid] = pm.RateTracker()

        def _fetch() -> dict[str, Any]:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/metrics", headers=headers)
            with urllib.request.urlopen(req, timeout=2.0) as r:
                return json.loads(r.read().decode("utf-8", "replace"))

        async def _metrics_doc(*, optional: bool) -> dict[str, Any] | None:
            """optional=True は FreeToken の形式確認: 読めなければ None (フォールバック側が
            本当のエラーを出す)。Strata 系は従来どおり失敗をそのまま 502 で返す。"""
            try:
                data = await asyncio.to_thread(_fetch)
            except urllib.error.HTTPError as e:
                if optional:
                    return None
                raise HTTPException(e.code, f"サーバーの /metrics が HTTP {e.code} を返しました")
            except urllib.error.URLError as e:
                if optional:
                    return None
                raise HTTPException(502, f"サーバーの /metrics に接続できません: {e.reason}")
            except OSError as e:
                if optional:
                    return None
                raise HTTPException(502, f"サーバーの /metrics を読み取れません: {e}")
            except ValueError as e:
                if optional:
                    return None
                raise HTTPException(502, f"サーバーの /metrics を JSON として読み取れません: {e}")
            except Exception as e:                                  # noqa: BLE001 — 内訳は補助情報なので常に 502
                if optional:
                    return None
                raise HTTPException(502, f"サーバーの /metrics を読み取れません: {e}")
            if not isinstance(data, dict):
                if optional:
                    return None
                raise HTTPException(502, "サーバーの /metrics が JSON オブジェクトではありません")
            return data

        if backend in ("freetoken", "freetoken-fork"):
            data = await _metrics_doc(optional=True)
            if data is None or not isinstance(data.get("live"), dict):
                return await _parallel_other(sid, s, backend, port, headers)
        elif backend == "llm-server":
            data = await _metrics_doc(optional=False)
            if not isinstance(data.get("live"), dict):
                raise HTTPException(
                    502,
                    "llm-server の /metrics にライブ統計がありません。セットアップタブまたは cargo build --release -p server で再ビルドしてください",
                )
        elif backend in ("strata", "strata-fork", "maya", "basalt"):
            data = await _metrics_doc(optional=False)
        else:
            return await _parallel_other(sid, s, backend, port, headers)

        live = data.get("live") if isinstance(data, dict) else None
        live = live if isinstance(live, dict) else {}
        slots: list[dict[str, Any]] = []
        slot_total = queue_depth = None
        raw_slots = live.get("slots")
        if isinstance(raw_slots, dict):
            # basalt 形式 (/metrics の live.slots が {total, active, queue_depth}):
            # 行の詳細は GET /slots の slot_table。リクエストは (1 本でも) ここで
            # スロットに割り当て済みなので、そのまま行になる。
            slot_total = raw_slots.get("total") if isinstance(raw_slots.get("total"), (int, float)) else None
            queue_depth = raw_slots.get("queue_depth")

            def _fetch_slots() -> list[Any]:
                req = urllib.request.Request(f"http://127.0.0.1:{port}/slots", headers=headers)
                with urllib.request.urlopen(req, timeout=2.0) as r:
                    rows = json.loads(r.read().decode("utf-8", "replace"))
                return rows if isinstance(rows, list) else []

            try:
                slot_rows = await asyncio.to_thread(_fetch_slots)
            except Exception:                                     # noqa: BLE001 — 行が無ければ履歴だけで描く
                slot_rows = []
            for i, row in enumerate(slot_rows):
                if not isinstance(row, dict):
                    continue
                busy = bool(row.get("is_processing"))
                tok = row.get("tok_s")
                offered, accepted = row.get("drafts_offered"), row.get("drafts_accepted")
                accept = (round(accepted / offered * 100)
                          if isinstance(offered, (int, float)) and offered > 20
                          and isinstance(accepted, (int, float)) else None)
                pre_slot = row.get("prefill_tok_s")
                reused = row.get("reused")
                slots.append({
                    "slot": row["id"] if isinstance(row.get("id"), int) else i,
                    "state": (row.get("state") or "decoding") if busy else "idle",
                    "tok_s": tok if isinstance(tok, (int, float)) else 0.0,
                    "prefill_tok_s": pre_slot if isinstance(pre_slot, (int, float)) and not isinstance(pre_slot, bool) else None,
                    "prompt_tokens": row.get("prompt_tokens"),
                    "prompt_read": row.get("prefill_done"),
                    "reused": reused if isinstance(reused, (int, float)) and not isinstance(reused, bool) else None,
                    "generated": row.get("generated"),
                    "elapsed_s": None,
                    "held_tokens": row.get("ctx_used"),
                    "n_ctx": row.get("n_ctx"),
                    "accept": accept,
                })
        elif isinstance(raw_slots, list):
            # Strata の slots_view (list 形式)
            for i, item in enumerate(raw_slots):
                if not isinstance(item, dict):
                    continue
                slot = item.get("slot", item.get("id", i))
                tok = item.get("tok_s")
                slots.append({
                    "slot": int(slot) if isinstance(slot, int) else i,
                    "state": item.get("state") or "idle",
                    # basalt の slot_table と同じく待機行も 0.0 (グラフが途切れない)
                    "tok_s": tok if isinstance(tok, (int, float)) else 0.0,
                    "prefill_tok_s": None,
                    "prompt_tokens": item.get("prompt_tokens"),
                    "prompt_read": item.get("prompt_read"),
                    "reused": None,
                    "generated": item.get("generated"),
                    "elapsed_s": item.get("elapsed_s"),
                    "held_tokens": item.get("held_tokens"),
                    "n_ctx": None,
                    "accept": None,
                })
        # basalt の slot_table 意味づけ: 稼働中のリクエストは (1 本でも) スロット行を
        # 使う。Strata のエンジンは単独経路では batch スロットを占有しないので、
        # サービス側で最初の空きスロットに割り当てる (basalt がそうやっている)。
        outside = live.get("outside_slots")
        state_now = live.get("state") or ""
        if (slots and isinstance(outside, (int, float)) and outside == 1
                and state_now in ("reading", "generating", "decoding", "writing")):
            taken = {s["slot"] for s in slots if s["state"] != "idle"}
            free = next((i for i in range(len(slots)) if i not in taken), None)
            if free is not None:
                row = slots[free]
                reading = state_now == "reading"
                tok_now = live.get("tok_s")
                row["state"] = "reading" if reading else "generating"
                row["tok_s"] = tok_now if not reading and isinstance(tok_now, (int, float)) else 0.0
                row["generated"] = live.get("generated")
                row["prompt_tokens"] = live.get("prompt_tokens")
                row["elapsed_s"] = live.get("elapsed_s")
        engine = data.get("engine") if isinstance(data.get("engine"), dict) else {}
        history = data.get("history") if isinstance(data.get("history"), dict) else {}

        def _tail60(seq: Any) -> list[Any]:
            if not isinstance(seq, list):
                return []
            return [v if isinstance(v, (int, float)) else None for v in seq[-60:]]

        history_tok = _tail60(history.get("tok_s"))
        slot_hist = history.get("slot_tok_s")
        slot_hist = [_tail60(a) for a in slot_hist if isinstance(a, list)] if isinstance(slot_hist, list) else []
        pre_now_raw = live.get("prefill_tok_s")
        pre_mean_raw = live.get("prefill_tok_s_mean")
        pre_now = (pre_now_raw if isinstance(pre_now_raw, (int, float)) and not isinstance(pre_now_raw, bool)
                   else (pre_mean_raw if isinstance(pre_mean_raw, (int, float)) and not isinstance(pre_mean_raw, bool) else None))
        last_pre_raw = live.get("last_prefill_tok_s")
        last_pre = last_pre_raw if isinstance(last_pre_raw, (int, float)) and not isinstance(last_pre_raw, bool) else None
        tracker.push_prefill(pre_now)
        if last_pre is not None and last_pre > 0:
            tracker.last_prefill_tok_s = float(last_pre)
        raw_hist_pre = (history.get("prefill_tok_s") if isinstance(history.get("prefill_tok_s"), list)
                        else history.get("prefill_tok_s_mean"))
        history_prefill = (_tail60(raw_hist_pre) if isinstance(raw_hist_pre, list)
                           else list(tracker.prefill_history))
        parallel = live.get("parallel")
        if not isinstance(parallel, (int, float)):
            parallel = slot_total
        if not isinstance(parallel, (int, float)):
            parallel = live.get("active")
        if not isinstance(parallel, (int, float)):
            parallel = len(slots) if slots else None
        running = live.get("running")
        if not isinstance(running, (int, float)):
            running = live.get("active")
        if not isinstance(running, (int, float)) and isinstance(raw_slots, dict):
            running = raw_slots.get("active")
        queued = live.get("queued")
        if not isinstance(queued, (int, float)):
            queued = queue_depth
        # アクティブ数: Strata 系は live.active、basalt 形は live.slots.active に
        # あるので running と同じフォールバックで解決する (行が引けていれば稼働
        # スロット数で代用)。平均アクティブ数の窓平均用にポーリング毎に覚える。
        active = live.get("active")
        if not isinstance(active, (int, float)):
            active = running
        if not isinstance(active, (int, float)) and slots:
            active = sum(1 for sl in slots if sl["state"] != "idle")
        tracker.push_active(active if isinstance(active, (int, float)) else None)
        fetched_at = data.get("time") if isinstance(data, dict) else None
        if not isinstance(fetched_at, (int, float)):
            fetched_at = time.time()
        return {
            "sid": sid,
            "backend": s.get("backend"),
            "backend_name": s.get("backend_name"),
            "fetched_at": fetched_at,
            "server": {
                "model": engine.get("model_label") or engine.get("model") or "",
                "max_context": engine.get("max_context"),
            },
            "live": {
                "state": live.get("state") or "",
                "tok_s": live.get("tok_s"),
                "tok_s_mean": live.get("tok_s_mean"),
                "prefill_tok_s": pre_now,
                "prefill_tok_s_mean": pre_mean_raw if isinstance(pre_mean_raw, (int, float)) and not isinstance(pre_mean_raw, bool) else pre_now,
                "last_prefill_tok_s": last_pre if last_pre is not None else tracker.last_prefill_tok_s,
                "last_prefill_tokens": live.get("last_prefill_tokens"),
                "last_prefill_cached": live.get("last_prefill_cached"),
                "parallel": parallel,
                "running": running,
                "active": active,
                "writing": live.get("writing"),
                "waiting": live.get("waiting"),
                "admitting": live.get("admitting"),
                "outside_slots": live.get("outside_slots"),
                "queued": queued,
            },
            "history": {"tok_s": history_tok, "prefill_tok_s": history_prefill,
                        "slot_tok_s": slot_hist,
                        "active": list(tracker.active_history)},
            "slots": slots,
        }

    def _daily_reset_time() -> str:
        """平均アクティブ数 (1 日窓) のリセット時刻 (settings.json、既定 00:00)。"""
        raw = (settings_store.load() or {}).get("parallel_daily")
        rt = raw.get("reset_time") if isinstance(raw, dict) else None
        return rt if da.valid_reset_time(rt) else da.DEFAULT_RESET_TIME

    def _daily_feed(sid: str, doc: dict[str, Any]) -> None:
        """中継で取れたアクティブ数を 1 日窓の蓄積へ渡す (ポーリング毎)。"""
        a = (doc.get("live") or {}).get("active")
        if isinstance(a, (int, float)) and not isinstance(a, bool):
            s = manager.sessions.get(sid) or {}
            daily_active_store.add(s.get("profile_id") or "", time.time(), a,
                                   _daily_reset_time())

    @app.get("/api/sessions/{sid}/parallel")
    async def session_parallel(sid: str) -> dict[str, Any]:
        """デコード速度グラフの中継。ついでに平均アクティブ数の蓄積も 1 点進める。"""
        doc = await _parallel_doc(sid)
        _daily_feed(sid, doc)
        return doc

    async def _daily_sample_once() -> None:
        """平均アクティブ数の背景サンプリング: ダッシュボードを閉じていても
        稼働中サーバーを数秒毎にポーリングし、1 分バケットへ蓄積する。"""
        rt = _daily_reset_time()
        ts = time.time()
        for s in list(manager.sessions.values()):
            if s.get("status") != "running" or not s.get("ready"):
                continue
            if s.get("backend") not in pm.PAR_BACKENDS:
                continue
            try:
                doc = await _parallel_doc(s["id"])
            except Exception:                                   # noqa: BLE001 — 個別失敗でループを止めない
                continue
            a = (doc.get("live") or {}).get("active")
            if isinstance(a, (int, float)) and not isinstance(a, bool):
                daily_active_store.add(s.get("profile_id") or "", ts, a, rt)

    async def _daily_loop() -> None:
        while True:
            try:
                await _daily_sample_once()
                daily_active_store.prune(p.get("id") for p in profiles_store.load())
                daily_active_store.save_if_dirty()
            except Exception:                                   # noqa: BLE001 — 蓄積は補助情報
                pass
            await asyncio.sleep(5.0)

    def _daily_session(sid: str) -> dict[str, Any]:
        s = manager.sessions.get(sid)
        if not s:
            raise HTTPException(404, "セッションが見つかりません")
        if s.get("backend") not in pm.PAR_BACKENDS:
            raise HTTPException(400, "このバックエンドはデコード速度グラフに対応していません")
        return s

    @app.get("/api/sessions/{sid}/parallel/daily")
    async def session_parallel_daily(sid: str) -> dict[str, Any]:
        """平均アクティブ数 (1 日窓): リセット時刻起点の 1 分バケットと窓平均。

        窓はプロファイル鍵 (サーバー再起動を跨ぐ)。平均は観測できた分の平均の
        平均で、サンプルの無い分 (停止中) は含めない。"""
        s = _daily_session(sid)
        rt = _daily_reset_time()
        now_ts = time.time()
        snap = daily_active_store.snapshot(s.get("profile_id") or "", now_ts, rt)
        return {"sid": sid, "profile_id": s.get("profile_id"),
                "reset_time": rt, "now": now_ts, **snap}

    @app.post("/api/sessions/{sid}/parallel/daily/reset")
    async def session_parallel_daily_reset(sid: str) -> dict[str, Any]:
        """1 日窓の手動リセット: 今この時点から新しい窓を開始する。"""
        s = _daily_session(sid)
        now_ts = time.time()
        daily_active_store.reset(s.get("profile_id") or "", now_ts)
        rt = _daily_reset_time()
        snap = daily_active_store.snapshot(s.get("profile_id") or "", now_ts, rt)
        return {"sid": sid, "profile_id": s.get("profile_id"),
                "reset_time": rt, "now": now_ts, **snap}

    @app.get("/api/parallel/daily/settings")
    async def get_daily_settings() -> dict[str, Any]:
        return {"reset_time": _daily_reset_time()}

    @app.put("/api/parallel/daily/settings")
    async def put_daily_settings(body: DailySettingsBody) -> dict[str, Any]:
        """リセット時刻 (HH:MM) の保存。窓の進め直しは次の取得 / 蓄積時に行う。"""
        rt = (body.reset_time or "").strip()
        if not da.valid_reset_time(rt):
            raise HTTPException(400, "リセット時刻は HH:MM 形式 (00:00–23:59) で指定してください")

        def _mut(settings: dict) -> dict:
            settings["parallel_daily"] = {**(settings.get("parallel_daily") or {}),
                                          "reset_time": rt}
            return settings

        await asyncio.to_thread(settings_store.mutate, _mut)
        daily_active_store.save()
        return {"reset_time": rt}

    @app.get("/api/sessions/{sid}/meminfo")
    async def session_meminfo(sid: str) -> dict[str, Any]:
        """ダッシュボードの GPU 欄用: FreeToken エンジンの VRAM 割り当て内訳を中継する。

        Maya の GPU マップと同じ「カードに何が載っているか」(重み / KV / SWA / MoE / GDN /
        予備 / 残余 / 空き) を GPU ごとに描くための正規化済み行を返す。エンジンの
        /v1/meminfo は TP ランク合算のビューなので、ここで GPU 単位の parts に分解する。
        nvidia-smi のカードとの突き合わせはフロントが UUID (fallback: index) で行う。
        """
        s = manager.sessions.get(sid)
        if not s:
            raise HTTPException(404, "セッションが見つかりません")
        if not s.get("ready"):
            raise HTTPException(503, "サーバーは起動中です")
        port = s.get("port")
        if not port:
            raise HTTPException(400, "このセッションはポートを解決できていません")
        backend = s.get("backend")
        if backend not in pm.MEMINFO_BACKENDS:
            raise HTTPException(400, "このバックエンドは VRAM 割り当てレポートに対応していません")
        key = api_key_from_argv(s.get("argv") or [])
        headers = {"Authorization": f"Bearer {key}"} if key else {}

        def _fetch() -> dict[str, Any]:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/meminfo", headers=headers)
            with urllib.request.urlopen(req, timeout=2.0) as r:
                return json.loads(r.read().decode("utf-8", "replace"))

        try:
            data = await asyncio.to_thread(_fetch)
        except urllib.error.HTTPError as e:
            raise HTTPException(e.code, f"サーバーの /v1/meminfo が HTTP {e.code} を返しました")
        except (urllib.error.URLError, OSError) as e:
            raise HTTPException(502, f"サーバーの /v1/meminfo を読み取れません: {e}")
        except ValueError as e:
            raise HTTPException(502, f"サーバーの /v1/meminfo を JSON として読み取れません: {e}")
        if not isinstance(data, dict):
            raise HTTPException(502, "サーバーの /v1/meminfo が JSON オブジェクトではありません")
        return {
            "sid": sid,
            "backend": backend,
            "backend_name": s.get("backend_name"),
            "fetched_at": time.time(),
            **pm.normalize_meminfo(data),
        }

    # ----------------------------------------------------------- backends

    @app.put("/api/backends/{bid}")
    async def update_backend(bid: str, body: BackendBody) -> dict[str, Any]:
        if bid not in BACKENDS:
            raise HTTPException(404, "バックエンドが見つかりません")

        def _mut(settings: dict) -> dict:
            backends = settings.setdefault("backends", {})
            entry = backends.setdefault(bid, {})
            if body.reset:
                backends[bid] = {}
            else:
                for attr in ("command", "python", "command_binary"):
                    v = getattr(body, attr)
                    if v is not None:
                        entry[attr] = v.strip()
            return dict(entry)
        st = settings_store.mutate(_mut)
        detect_cache.pop(bid, None)
        det = await detect(bid, force=True)
        return {"ok": True, "settings": st, "detection": det}

    @app.post("/api/backends/{bid}/detect")
    async def redetect_backend(bid: str) -> dict[str, Any]:
        if bid not in BACKENDS:
            raise HTTPException(404, "バックエンドが見つかりません")
        return await detect(bid, force=True)

    # ------------------------------------------------------- huggingface hub

    hf_cache_state: dict[str, Any] = {"ts": 0.0, "data": None}

    @app.get("/api/hf-models")
    async def hf_models(refresh: int = 0) -> dict[str, Any]:
        if refresh or hf_cache_state["data"] is None or time.monotonic() - hf_cache_state["ts"] > 15:
            def _scan() -> dict[str, Any]:
                data = scan_hf_cache()
                data["models"] = [{**m, "source": "cache"} for m in data["models"]]
                dirs = [fork_model_root(root, b) for b in BACKENDS.values() if b.get("model_data")]
                for mr in dirs:
                    if mr is not None:
                        data["models"] += scan_data_models(mr)
                # プロファイルが実際にロードしているキャッシュ配下のモデルは、
                # スキャン規約から外れた置き場でも一覧に出す (取りこぼし保険)
                data["models"] += profile_cache_misses(
                    root, profiles_store.load(), Path(data["cache_dir"]), data["models"])
                data["model_dirs"] = [str(mr) for mr in dirs if mr is not None and mr.is_dir()]
                return data
            hf_cache_state["data"] = await asyncio.to_thread(_scan)
            hf_cache_state["ts"] = time.monotonic()
        return hf_cache_state["data"]

    # GGUF リポジトリは全量子化が 1 repo に入る (safetensors 配布と違う) ので、
    # DL 前にファイル一覧を見せて量子化を選ばせる。レイアウトは配信者ごとに
    # 違う (ルート直下 / サブフォルダ / .gguf_file / 分割) — 分類は models 側。
    _repo_files_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @app.get("/api/hf-repo-files")
    async def hf_repo_files(repo_id: str = "") -> dict[str, Any]:
        repo = (repo_id or "").strip()
        if not repo or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise HTTPException(400, "repo_id が不正です (例: org/model-name)")
        now = time.monotonic()
        hit = _repo_files_cache.get(repo)
        if hit and now - hit[0] < 600:
            return hit[1]

        def _fetch() -> list[dict[str, Any]]:
            from huggingface_hub import HfApi
            info = HfApi().model_info(repo, files_metadata=True)
            return [{"path": s.rfilename, "size": int(s.size or 0)}
                    for s in (info.siblings or [])]

        try:
            files = await asyncio.to_thread(_fetch)
        except Exception as e:  # noqa: BLE001 — 一覧失敗は DL 全体 (repo 丸ごと) にフォールバック
            return {"ok": False, "repo_id": repo, "error": str(e)[:200],
                    "groups": [], "mmproj": [], "files": []}
        out = {"ok": True, "repo_id": repo, "files": files, **classify_gguf_files(files)}
        _repo_files_cache[repo] = (now, out)
        return out

    # ------------------------------------------------------- モデル管理 (全バックエンド横断)
    # HF キャッシュ / model_data / Strata-data / Maya-data を 1 つの棚卸しに束ね、
    # 対応モデル表 (ダウンロード済み判定付き) と削除ガードを載せる。権限は install
    # (インストール / モデルDL と同じ — rbac.required_cap 参照)。

    models_cache_state: dict[str, Any] = {"ts": 0.0, "data": None}

    def _models_busy_dirs() -> list[str]:
        """ダウンロード中ジョブの保存先 (削除ガード用)。"""
        out: list[str] = []
        job = installs.get(installs.active_id) if installs.active_id else None
        if job and job.get("kind") == "download" and job.get("status") in ("queued", "running"):
            for k in ("local_dir", "partial_dir"):
                if job.get(k):
                    out.append(str(job[k]))
            if not out and job.get("repo_id"):
                out.append(installs.hub_model_dir(str(job["repo_id"])))
        return out

    @app.get("/api/models")
    async def models_inventory(refresh: int = 0) -> dict[str, Any]:
        if (refresh or models_cache_state["data"] is None
                or time.monotonic() - models_cache_state["ts"] > 15):
            def _scan() -> dict[str, Any]:
                return build_inventory(root, profiles_store.load(), list(manager.sessions.values()))
            models_cache_state["data"] = await asyncio.to_thread(_scan)
            models_cache_state["ts"] = time.monotonic()
        return models_cache_state["data"]

    @app.post("/api/models/prune-orphans")
    async def models_prune_orphans() -> dict[str, Any]:
        """HF キャッシュの共有 blob のうち、どの snapshot からも参照されない
        残骸を掃除する (モデルを消したときの実体残り / 中断された DL の後始末)。
        権限はモデル削除と同じ install。ダウンロード中は走らせない。"""
        if _models_busy_dirs():
            return {"ok": True, "freed_bytes": 0,
                    "note": "ダウンロード中のため孤立 blob の掃除はスキップしました"}
        out = await asyncio.to_thread(prune_orphan_hf_blobs, root, profiles_store.load())
        models_cache_state["data"] = None
        hf_cache_state["data"] = None
        return out

    @app.delete("/api/models")
    async def models_delete(body: ModelDeleteBody) -> dict[str, Any]:
        try:
            out = await asyncio.to_thread(
                delete_entry, root, body.id, force=body.force, file=body.file,
                profiles=profiles_store.load(), sessions=list(manager.sessions.values()),
                busy_dirs=_models_busy_dirs())
        except ModelError as e:
            raise HTTPException(e.status, e.message)
        models_cache_state["data"] = None     # 次回取得は再スキャン
        hf_cache_state["data"] = None         # 編集画面の HF ピッカーも同じモデルを見る
        return out

    # ---------------------------------------------------------- playground
    # 起動中セッション (OpenAI 互換 API) への透過プロキシ。ブラウザから直接だと
    # vLLM 等は CORS ヘッダを返さずブラウザから直叩きできないため、
    # launcher 同一オリジン経由で中継する (127.0.0.1 のセッションポートへ)。

    def playground_base(sid: str) -> tuple[str, dict[str, str]]:
        """(base URL, 認証ヘッダ) を返す。バックエンドに --api-key が付いている場合、
        launcher 経由のリクエストにも Bearer を付けないと 401 になる。"""
        s = manager.sessions.get(sid)
        if not s:
            raise HTTPException(404, "セッションが見つかりません")
        port = s.get("port")
        if not port:
            raise HTTPException(400, "このセッションはポートを解決できていません (プロファイルの port を確認してください)")
        key = api_key_from_argv(s.get("argv") or [])
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return f"http://127.0.0.1:{port}", headers

    def playground_open(req: urllib.request.Request):
        """接続確立までを同期実行。失敗は HTTPException に変換する。"""
        try:
            return urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError as e:
            with contextlib.suppress(OSError):
                raise HTTPException(e.code, f"バックエンドエラー (HTTP {e.code}): "
                                            f"{e.read().decode('utf-8', 'replace')[:500]}")
            raise HTTPException(e.code, f"バックエンドエラー (HTTP {e.code})")
        except OSError as e:
            raise HTTPException(502, f"サーバーに接続できません (サーバーが起動しているか確認してください): {e}")

    @app.get("/api/playground/{sid}/models")
    async def playground_models(sid: str) -> dict[str, Any]:
        base, auth = playground_base(sid)

        def _get() -> dict[str, Any]:
            req = urllib.request.Request(f"{base}/v1/models", headers=auth)
            with urllib.request.urlopen(req, timeout=8) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        try:
            return await asyncio.to_thread(_get)
        except HTTPException:
            raise
        except urllib.error.HTTPError as e:
            raise HTTPException(e.code, f"モデル一覧の取得に失敗しました (HTTP {e.code})")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"サーバーに接続できません (サーバーが起動しているか確認してください): {e}")

    @app.post("/api/playground/{sid}/chat")
    async def playground_chat(sid: str, body: PlaygroundChatBody) -> Any:
        base, auth = playground_base(sid)
        payload: dict[str, Any] = {"messages": body.messages, "stream": body.stream}
        if body.stream:
            # OpenAI 標準の stream_options を付与し、ストリームの最終チャンクに
            # usage (トークン数) を含めさせる。プレイグラウンドの生成速度 (tok/s)
            # 統計が正確なトークン数で描画されるようになる。
            payload["stream_options"] = {"include_usage": True}
        if body.model:
            payload["model"] = body.model
        for key in ("temperature", "top_p", "max_tokens"):
            v = getattr(body, key)
            if v is not None:
                payload[key] = v
        if body.enable_thinking is not None or body.reasoning_effort:
            # 思考 ON のモデルは本文より先に reasoning が流れる。テンプレート引数を
            # 転送しないとプレイグラウンドから思考を切れず、開始が遅く見える。
            # enable_thinking は Qwen 系、reasoning_effort は effort 段階を持つ
            # モデル (Inkling-2: off = "none") が読むので、両方をそのまま転送する
            ctk: dict[str, Any] = {}
            if body.enable_thinking is not None:
                ctk["enable_thinking"] = body.enable_thinking
            if body.reasoning_effort:
                ctk["reasoning_effort"] = body.reasoning_effort
            payload["chat_template_kwargs"] = ctk
        req = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Accept": "text/event-stream" if body.stream else "application/json",
                     **auth},
            method="POST",
        )
        if not body.stream:
            def _once() -> dict[str, Any]:
                resp = playground_open(req)
                with resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    raw = resp.read().decode("utf-8", "replace")
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    if "text/event-stream" in ctype:
                        # stream=false を無視して SSE を返すサーバーのフォールバック
                        return sse_aggregate(raw)
                    raise HTTPException(502, "バックエンド応答を解析できません (JSON ではありません)")
            return await asyncio.to_thread(_once)

        resp = await asyncio.to_thread(playground_open, req)
        if "text/event-stream" not in (resp.headers.get("Content-Type") or "").lower():
            # stream=true を無視して JSON を返すサーバーは SSE に組み替えて中継する
            def _wrap() -> bytes:
                with resp:
                    raw = resp.read().decode("utf-8", "replace")
                try:
                    return json_as_sse(json.loads(raw))
                except json.JSONDecodeError:
                    raise HTTPException(502, "バックエンド応答を解析できません (SSE でも JSON でもありません)")
            data = await asyncio.to_thread(_wrap)
            return StreamingResponse(iter([data]), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache",
                                              "X-Accel-Buffering": "no"})
        read = getattr(resp, "read1", None) or resp.read

        def _chunks():
            with resp:
                while True:
                    data = read(65536)
                    if not data:
                        break
                    yield data
        return StreamingResponse(_chunks(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---------------------------------------------------------- benchmarks
    # プロファイル指定のサーバー (OpenAI 互換 API) へ launcher 内蔵の負荷ランナーで
    # 計測する。server 起動 (未起動時・自動) → health 待ち → 並列度ステージ実行。
    # 進行状況は /api/benchmarks の live progress として/ref に返す。

    @app.get("/api/benchmarks")
    async def list_benchmarks() -> dict[str, Any]:
        return {"runs": bench.list_runs(), "active": bench.active_id,
                "exclusive_owner": bench.exclusive_owner}

    @app.post("/api/benchmarks", status_code=201)
    async def start_benchmark(body: BenchBody) -> dict[str, Any]:
        profile = manager.find_profile(body.profile_id)
        if not profile:
            raise HTTPException(404, "プロファイルが見つかりません")
        bid = profile.get("backend")
        if bid not in BACKENDS:
            raise HTTPException(400, "このプロファイルにバックエンドが設定されていません")
        if body.auto_start:
            _require_launch_config(profile)
        if not body.auto_start and not any(
                s["profile_id"] == body.profile_id and s["status"] in ("running", "starting")
                for s in manager.sessions.values()):
            raise HTTPException(409, "プロファイルが起動していません。"
                                     "「起動」タブで起動するか、「未起動ならサーバーを自動起動」を ON にしてください")
        if body.num_prompts < max(body.concurrency):
            # ステージ数よりリクエストが少ないと計測条件として意味が薄く、UI からも
            # 黙って通ってしまうため、開始前に 422 で理由を返す
            raise HTTPException(422, f"ステージあたりのリクエスト数 ({body.num_prompts}) は並列度の最大値 "
                                     f"({max(body.concurrency)}) 以上にしてください")
        try:
            run = await bench.start(profile, body.to_params(), BACKENDS[bid]["name"])
        except BenchError as e:
            raise HTTPException(409, str(e))
        return run

    @app.get("/api/benchmarks/{rid}")
    async def get_benchmark(rid: str) -> dict[str, Any]:
        run = bench.get(rid)
        if not run:
            raise HTTPException(404, "ベンチマークが見つかりません")
        return run

    @app.post("/api/benchmarks/{rid}/cancel")
    async def cancel_benchmark(rid: str) -> dict[str, Any]:
        try:
            bench.cancel(rid)
        except KeyError:
            raise HTTPException(404, "ベンチマークが見つかりません")
        except BenchError as e:
            raise HTTPException(409, str(e))
        return bench.get(rid) or {"ok": True}

    @app.delete("/api/benchmarks")
    async def clear_benchmarks() -> dict[str, Any]:
        # 履歴の一括消去。実行中 / 待機中の run は触らず、完了分だけ消す。
        return {"ok": True, "removed": bench.clear_all()}

    @app.delete("/api/benchmarks/{rid}")
    async def delete_benchmark(rid: str) -> dict[str, Any]:
        try:
            bench.delete(rid)
        except KeyError:
            raise HTTPException(404, "ベンチマークが見つかりません")
        except BenchError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    # ---------------------------------------------------------- benchmark profiles
    # Named, reusable groups of benchmark settings (target launch profile, stages, decode length).
    # They are separate from the launch profiles: the launch profile says WHAT server to start, the
    # benchmark profile says HOW to measure it.

    def _bench_body(raw: Any) -> dict[str, Any]:
        try:
            return BenchBody(**raw).model_dump()
        except ValidationError as e:
            msgs = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                             for err in e.errors()[:4])
            raise HTTPException(400, f"ベンチ設定が不正です: {msgs}")

    @app.get("/api/bench-profiles")
    async def list_bench_profiles() -> dict[str, Any]:
        return {"profiles": bench_profiles.list()}

    @app.post("/api/bench-profiles", status_code=201)
    async def create_bench_profile(body: BenchProfileBody) -> dict[str, Any]:
        params = _bench_body(body.params)
        try:
            return bench_profiles.create(body.name, params)
        except BenchProfileError as e:
            raise HTTPException(409, str(e))

    @app.put("/api/bench-profiles/{pid}")
    async def update_bench_profile(pid: str, body: BenchProfileBody) -> dict[str, Any]:
        params = _bench_body(body.params)
        try:
            return bench_profiles.update(pid, body.name, params)
        except KeyError:
            raise HTTPException(404, "ベンチプロファイルが見つかりません")
        except BenchProfileError as e:
            raise HTTPException(409, str(e))

    @app.delete("/api/bench-profiles/{pid}")
    async def delete_bench_profile(pid: str) -> dict[str, Any]:
        if not bench_profiles.delete(pid):
            raise HTTPException(404, "ベンチプロファイルが見つかりません")
        return {"ok": True}

    # ---------------------------------------------------------- coding benchmark
    # pi ハーネス (https://github.com/earendil-works/pi) にプロファイルのサーバーで
    # バックエンド / フロントエンドを作らせるコーディングベンチマーク。
    # 実行はサンドボックス (bubblewrap) 内。履歴から 2 件選んでプレビューを
    # 並べるビューアー用のファイル参照 / プレビュー起動 / 中継もここに出す。

    def _coding_params(body: CodingBody) -> dict[str, Any]:
        """空の資材指定をデフォルト値で補完し、パスの存在を検証する。"""
        d = coding_assets.defaults_info()
        skills_dir = body.skills_dir.strip() or d["skills_dir"]
        agents_path = body.agents_path.strip() or d["agents_path"]
        if not Path(skills_dir).is_dir():
            raise HTTPException(422, f"スキルフォルダが見つかりません: {skills_dir}")
        if not Path(agents_path).is_file():
            raise HTTPException(422, f"AGENTS.md が見つかりません: {agents_path}")
        return {
            "model": body.model.strip(),
            "name": body.name.strip(),
            "skills_dir": skills_dir,
            "agents_path": agents_path,
            "backend_prompt": body.backend_prompt.strip() or d["backend_prompt"],
            "frontend_prompt": body.frontend_prompt.strip() or d["frontend_prompt"],
            "thinking": body.thinking,
            "phase_timeout": body.phase_timeout,
            "ready_timeout": body.ready_timeout,
            "auto_start": body.auto_start,
            "stop_after": body.stop_after,
            "sandbox": body.sandbox,
        }

    def _external_saved(base: str, model: str) -> dict[str, Any]:
        saved = (settings_store.load().get("coding") or {}).get("external_models") or {}
        return dict(saved.get(f"{base}|{model}") or {})

    def _save_external_meta(base: str, model: str, *, efforts: list[str] | None = None,
                            context_length: int | None = None, off_value: str | None = None,
                            source: str = "") -> None:
        """外部 API の確定値 (語彙 / コンテキスト長) を settings.json に保存する。
        /v1/models が公開しない API でも次回から自動適用できるようにする。"""
        key = f"{base}|{model}"

        def _mut(cfg: dict[str, Any]) -> None:
            coding_cfg = cfg.setdefault("coding", {})
            table = coding_cfg.setdefault("external_models", {})
            cur = dict(table.get(key) or {})
            if efforts is not None:
                cur["efforts"] = list(efforts)
                cur["source"] = source
            if off_value:
                cur["off_value"] = off_value
            if context_length:
                cur["context_length"] = context_length
            cur["updated_at"] = now()
            table[key] = cur
        settings_store.mutate(_mut)

    @app.get("/api/coding/assets")
    async def coding_assets_info() -> dict[str, Any]:
        """デフォルト資材 (スキル群 / AGENTS.md / プロンプト) の参照。"""
        return coding_assets.defaults_info()

    @app.get("/api/coding/status")
    async def coding_status() -> dict[str, Any]:
        return {"pi": await coding_pi.info(), "sandbox": sandbox_info(settings_store.load()),
                "active": coding.active_id, "exclusive_owner": coding.exclusive_owner}

    @app.get("/api/coding/model-options")
    async def coding_model_options(profile_id: str) -> dict[str, Any]:
        """プロファイルに対するモデル名自動取得 + thinking 選択肢。

        モデル名は稼働中サーバーの /v1/models から取得 (未起動なら空 = 開始時に解決)。
        thinking はプロファイルの reasoning-parser / reasoning 設定とモデル名から
        「設定できるものだけ」返す (非思考モデルは off のみ)。"""
        profile = manager.find_profile(profile_id)
        if not profile:
            raise HTTPException(404, "プロファイルが見つかりません")
        live = next((s for s in manager.sessions.values()
                     if s["profile_id"] == profile_id and s["status"] in ("running", "starting")),
                    None)
        models: list[str] = []
        efforts: list[str] = []
        default_effort: str | None = None
        if live and live.get("port"):
            key = api_key_from_argv(live.get("argv") or [])
            auth = {"Authorization": f"Bearer {key}"} if key else {}
            base = f"http://127.0.0.1:{live['port']}"
            models = await asyncio.to_thread(model_ids, base, auth)
            efforts, default_effort = await asyncio.to_thread(model_efforts, base, auth)
        try:
            argv = manager.build_argv(profile)
        except Exception:  # noqa: BLE001 — 描画失敗時はモデル名だけで判定
            argv = []
        cap = thinking_capability(argv, models[0] if models else "", efforts, default_effort)
        return {"models": models, "model": models[0] if models else "",
                "live": bool(live), "thinking": cap}

    @app.post("/api/coding/pi/install")
    async def coding_pi_install() -> dict[str, Any]:
        try:
            return coding_pi.start_install()
        except CodingError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/coding/runs")
    async def list_coding_runs() -> dict[str, Any]:
        runs = coding.list_runs()
        for r in runs:
            live = coding.preview_info(r["id"])
            if live:
                r["preview"] = live
        return {"runs": runs, "active": coding.active_id,
                "exclusive_owner": coding.exclusive_owner}

    @app.post("/api/coding/runs", status_code=201)
    async def start_coding_run(body: CodingBody) -> dict[str, Any]:
        params = _coding_params(body)
        if body.external:
            base = normalize_external_base(body.external.base_url)
            if not base.startswith(("http://", "https://")):
                raise HTTPException(422, "外部 API の base_url は http(s):// で始めてください")
            params["external"] = {
                "base_url": base, "api_key": body.external.api_key.strip(),
                "model": body.external.model.strip(), "name": body.external.name.strip(),
                "context_window": body.external.context_window,
            }
            params["auto_start"] = False
            params["stop_after"] = False
            try:
                return await coding.start(None, params, "外部 API")
            except CodingError as e:
                raise HTTPException(409, str(e))
        profile = manager.find_profile(body.profile_id)
        if not profile:
            raise HTTPException(404, "プロファイルが見つかりません")
        bid = profile.get("backend")
        if bid not in BACKENDS:
            raise HTTPException(400, "このプロファイルにバックエンドが設定されていません")
        if body.auto_start:
            _require_launch_config(profile)
        if not body.auto_start and not any(
                s["profile_id"] == body.profile_id and s["status"] in ("running", "starting")
                for s in manager.sessions.values()):
            raise HTTPException(409, "プロファイルが起動していません。"
                                     "「起動」タブで起動するか、「未起動ならサーバーを自動起動」を ON にしてください")
        try:
            return await coding.start(profile, params, BACKENDS[bid]["name"])
        except CodingError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/coding/external-check")
    async def coding_external_check(body: ExternalTarget) -> dict[str, Any]:
        """外部 API への接続テスト (/v1/models を叩く)。キーはログ・履歴に残さない。

        /v1/models が何も公開しない API でも、一度「実測」または手動確定した値
        (coding.external_models) があれば card に重ねて返す。"""
        base = normalize_external_base(body.base_url)
        if not base.startswith(("http://", "https://")):
            raise HTTPException(422, "base_url は http(s):// で始めてください")
        key = body.api_key.strip()
        auth = {"Authorization": f"Bearer {key}"} if key else {}
        probe = await asyncio.to_thread(external_probe, base, auth, 20.0)
        if probe["ok"]:
            saved = (settings_store.load().get("coding") or {}).get("external_models") or {}
            apply_saved_meta(probe["model_cards"], saved, base)
        if probe["ok"] and body.model.strip() and body.model.strip() not in probe["models"]:
            probe["warning"] = (f"モデル {body.model.strip()} は /v1/models の一覧にありません"
                                " (一覧に無いモデルを提供する API もあります)")
        return probe

    @app.post("/api/coding/external-capabilities")
    async def coding_external_capabilities(body: ExternalTarget) -> dict[str, Any]:
        """実リクエストで reasoning_effort の語彙を実測する (数リクエスト消費)。
        不正値を 1 回送って許容値一覧が返る API なら 1 リクエストで確定する。"""
        base = normalize_external_base(body.base_url)
        if not base.startswith(("http://", "https://")):
            raise HTTPException(422, "base_url は http(s):// で始めてください")
        model = body.model.strip()
        if not model:
            raise HTTPException(422, "実測にはモデル名が必要です")
        key = body.api_key.strip()
        auth = {"Authorization": f"Bearer {key}"} if key else {}
        res = await asyncio.to_thread(external_capabilities, base, auth, model, 60.0)
        if res.get("validated") and not res.get("unknown"):
            _save_external_meta(base, model, efforts=res["efforts"],
                                off_value=res.get("off_value"), source=res.get("note", ""))
        return {**res, "base_url": base, "model": model}

    @app.post("/api/coding/external-model")
    async def coding_external_model(body: dict[str, Any]) -> dict[str, Any]:
        """手動確定値を保存 (コンテキスト長など)。次回の接続テストで自動適用する。"""
        base = normalize_external_base(str(body.get("base_url") or ""))
        model = str(body.get("model") or "").strip()
        if not base.startswith(("http://", "https://")) or not model:
            raise HTTPException(422, "base_url と model が必要です")
        ctx = body.get("context_length")
        ctx = int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None
        _save_external_meta(base, model, context_length=ctx)
        return {"ok": True, "saved": _external_saved(base, model)}

    # ------------------------------------------------------- AI 評価 (2 実行の定量診断)

    @app.get("/api/coding/evals")
    async def list_coding_evals() -> dict[str, Any]:
        return {"evals": coding_eval.list_evals()}

    @app.post("/api/coding/evals", status_code=201)
    async def start_coding_eval(body: CodingEvalBody) -> dict[str, Any]:
        try:
            return await coding_eval.start(body.model_dump())
        except CodingError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/coding/evals/{eid}")
    async def get_coding_eval(eid: str) -> dict[str, Any]:
        ev = coding_eval.get(eid)
        if not ev:
            raise HTTPException(404, "評価が見つかりません")
        return ev

    @app.delete("/api/coding/evals/{eid}")
    async def delete_coding_eval(eid: str) -> dict[str, Any]:
        try:
            coding_eval.delete(eid)
        except KeyError:
            raise HTTPException(404, "評価が見つかりません")
        except CodingError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.get("/api/coding/runs/{rid}")
    async def get_coding_run(rid: str) -> dict[str, Any]:
        run = coding.get(rid)
        if not run:
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        live = coding.preview_info(rid)
        if live:
            run["preview"] = live
        return run

    @app.post("/api/coding/runs/{rid}/cancel")
    async def cancel_coding_run(rid: str) -> dict[str, Any]:
        try:
            coding.cancel(rid)
        except KeyError:
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        except CodingError as e:
            raise HTTPException(409, str(e))
        return coding.get(rid) or {"ok": True}

    @app.delete("/api/coding/runs")
    async def clear_coding_runs() -> dict[str, Any]:
        return {"ok": True, "removed": coding.clear_all()}

    @app.delete("/api/coding/runs/{rid}")
    async def delete_coding_run(rid: str) -> dict[str, Any]:
        try:
            coding.delete(rid)
        except KeyError:
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        except CodingError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.get("/api/coding/runs/{rid}/files")
    async def coding_files(rid: str) -> dict[str, Any]:
        if not coding.get(rid):
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        try:
            return {"files": coding.files(rid)}
        except CodingError as e:
            raise HTTPException(404, str(e))

    @app.get("/api/coding/runs/{rid}/file")
    async def coding_file(rid: str, path: str = "") -> dict[str, Any]:
        if not coding.get(rid):
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        try:
            return coding.read_file(rid, path)
        except CodingError as e:
            raise HTTPException(404, str(e))

    @app.get("/api/coding/runs/{rid}/log")
    async def coding_log(rid: str, phase: str = "backend") -> dict[str, Any]:
        if not coding.get(rid):
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        try:
            return coding.log_tail(rid, phase)
        except CodingError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/coding/runs/{rid}/transcript")
    async def coding_transcript(rid: str, phase: str = "backend") -> dict[str, Any]:
        """モデルが出力したトークン内容 (text / thinking / ツール引数) の履歴。"""
        if not coding.get(rid):
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        try:
            return await asyncio.to_thread(coding.transcript, rid, phase)
        except CodingError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/coding/runs/{rid}/stream")
    async def coding_stream(rid: str) -> Any:
        """実装状況のライブ配信 (SSE)。接続時にスナップショット (hello) を送り、
        以降はトークン delta (120ms 合流) / ツール成否 / フェーズ / 進捗を逐次流す。
        ブラウザは EventSource で接続 (Cookie 認証)。切断時は自動再接続される。"""
        if not coding.get(rid):
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        q, hello = coding.stream_subscribe(rid)

        async def _events():
            try:
                yield f"data: {json.dumps(hello, ensure_ascii=False)}\n\n"
                while True:
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"      # プロキシ / ブラウザの切断防止
                        continue
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                    if msg.get("t") == "status" and msg.get("status") in (
                            "completed", "failed", "cancelled", "lost"):
                        break
            finally:
                coding.stream_unsubscribe(rid, q)

        return StreamingResponse(_events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------ preview / viewer

    @app.post("/api/coding/runs/{rid}/preview")
    async def coding_preview_start(rid: str, body: CodingPreviewBody | None = None) -> dict[str, Any]:
        try:
            return await coding.preview_start(rid, (body.command if body else "").strip())
        except KeyError:
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        except CodingError as e:
            raise HTTPException(409, str(e))

    @app.delete("/api/coding/runs/{rid}/preview")
    async def coding_preview_stop(rid: str) -> dict[str, Any]:
        if not coding.get(rid):
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        await coding.preview_stop(rid)
        return {"ok": True}

    def _coding_static_root(rid: str) -> Path:
        """静的配信のルート: frontend/ があればそこ、無ければ workspace 直下。"""
        ws = coding.run_dir(rid) / "workspace"
        if (ws / "frontend" / "index.html").is_file():
            return ws / "frontend"
        return ws

    @app.get("/api/coding/runs/{rid}/static/{path:path}")
    async def coding_static(rid: str, path: str) -> Any:
        """frontend/ の静的配信 (バックエンドが無い実装のプレビュー用)。"""
        run = coding.get(rid)
        if not run:
            raise HTTPException(404, "コーディングベンチマークが見つかりません")
        root = _coding_static_root(rid)
        try:
            p = safe_join(root, path or "index.html")
        except CodingError as e:
            raise HTTPException(403, str(e))
        if p.is_dir():
            p = p / "index.html"
        if not p.is_file():
            raise HTTPException(404, "ファイルが見つかりません: " + path)
        return FileResponse(p, media_type=guess_type(p.name),
                            headers={"Cache-Control": "no-cache"})

    @app.api_route("/api/coding/runs/{rid}/proxy/{path:path}",
                   methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def coding_proxy(rid: str, path: str, request: Request) -> Any:
        """起動中プレビューアプリ (127.0.0.1:<port>) への透過中継。

        iframe を launcher 同一オリジンに保つことで LAN のスマホからも見え、
        生成アプリの相対 URL (fetch("api/tasks") 等) がそのままこのプレフィックス
        配下に解決される。"""
        info = coding.preview_info(rid)
        if not info:
            raise HTTPException(409, "プレビューが起動していません。ビューアーで「起動」を押してください")
        port = info["port"]
        qs = request.url.query
        url = f"http://127.0.0.1:{port}/{path}" + (f"?{qs}" if qs else "")
        body = await request.body()
        headers = {}
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        if request.headers.get("accept"):
            headers["Accept"] = request.headers["accept"]

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        _no_redirect_opener = urllib.request.build_opener(_NoRedirect)

        def _fetch() -> tuple[int, dict[str, str], bytes]:
            req = urllib.request.Request(url, data=body if body else None,
                                         headers=headers, method=request.method)
            try:
                resp = _no_redirect_opener.open(req, timeout=60)
            except urllib.error.HTTPError as e:
                resp = e
            except OSError as e:
                raise HTTPException(502, f"プレビューアプリに接続できません: {e}")
            with resp:
                raw = resp.read(PROXY_BODY_MAX + 1)
                if len(raw) > PROXY_BODY_MAX:
                    raise HTTPException(502, "プレビュー応答が大きすぎます (32MB 超)")
                out_headers = {}
                ctype = resp.headers.get("Content-Type")
                if ctype:
                    out_headers["Content-Type"] = ctype
                loc = resp.headers.get("Location")
                if loc and loc.startswith("/") and not loc.startswith("//"):
                    # アプリの絶対パスリダイレクトをプロキシ配下へ付け替える
                    out_headers["Location"] = f"/api/coding/runs/{rid}/proxy{loc}"
                return resp.status, out_headers, raw
        status, out_headers, raw = await asyncio.to_thread(_fetch)
        return Response(content=raw, status_code=status, headers=out_headers,
                        media_type=out_headers.get("Content-Type"))

    # ------------------------------------------------------------- 簡易画面
    # ロール user が使える唯一の API 群。プロファイル名と起動 / 停止だけを
    # 扱い、設定値・ログ・ホスト詳細は返さない。異常の判定はサーバー側で行い、
    # alerts を受け取った簡易画面 (/simple) が画面いっぱいの警告を出す。
    # 警告を出すのは **そのユーザーが自分で起こした (簡易画面の起動ボタン /
    # 管理画面の起動・再起動) 現在のインスタンスだけ**。履歴全体を参照すると
    # 「今は稼働中なのに過去の異常終了で警告」や、他人の起動・ベンチの自動起動・
    # 導入前の古い履歴で警告してしまい、誰がどうすればいいのかわからない表示に
    # なる (自分の起動分だけなら「もう一度起動する」が正しい案内になる)。

    def simple_profiles() -> list[dict[str, Any]]:
        """簡易画面に出すプロファイル (simple_visible = ON のものだけ)。"""
        return [p for p in profiles_store.load() if p.get(rbac.SIMPLE_FIELD)]

    def simple_payload(owner: str | None = None,
                       mem: dict[str, Any] | None = None) -> dict[str, Any]:
        """簡易画面用のデータ。owner = ログイン中のユーザー ID (認証オフなら None)。"""
        profs = simple_profiles()
        live: dict[str, dict[str, Any]] = {}
        latest: dict[str, dict[str, Any]] = {}
        for s in manager.sessions.values():                 # プロファイル別の現在 / 最新起動
            pid = s.get("profile_id")
            cur = latest.get(pid)
            if not cur or (s.get("started_at") or 0) >= (cur.get("started_at") or 0):
                latest[pid] = s
            if s.get("status") in ("running", "starting", "stopping"):
                cur = live.get(pid)
                if not cur or (s.get("started_at") or 0) >= (cur.get("started_at") or 0):
                    live[pid] = s
        servers, current = [], []
        for p in sorted(profs, key=lambda x: str(x.get("name") or "")):
            s = live.get(p["id"]) or latest.get(p["id"])    # 稼働中を現在インスタンスとして優先
            st = (s or {}).get("status") or "stopped"
            state = st if st in ("running", "starting", "stopping") else "stopped"
            servers.append({
                "profile_id": p["id"],
                "profile_name": p.get("name", ""),
                "sid": s.get("id") if state != "stopped" else None,
                "state": state,
                "ready": bool((s or {}).get("ready")),
                "since": (s or {}).get("started_at"),
            })
            if s:
                current.append(s)
        alerts, _ = rbac.simple_alerts(current, mem, owner=owner)
        return {
            "hostname": socket.gethostname(),
            "contact": rbac.merged_simple(settings_store.load())["contact"],
            "servers": servers,
            "alerts": alerts,
            "server_time": now(),
        }

    @app.get("/api/simple")
    async def get_simple(request: Request) -> dict[str, Any]:
        st = await asyncio.to_thread(manager.oom_status)
        mem = None
        if st.get("state") == "crit":
            mem = {"state": "crit",
                   "note": f"空きメモリ {st.get('available_gb', '?')}GB (危険域)",
                   "checked_at": now()}
        # 認証オフ (ロール user が存在しない開発モード) は via 判定のみ。認証オンで
        # ユーザーが解決できないときは空 ID (= 何も警告しない) で閉じる。
        owner = (current_user(request) or {}).get("id", "") if auth_enabled else None
        return simple_payload(owner, mem)

    @app.post("/api/simple/start")
    async def post_simple_start(body: SimpleStartBody, request: Request) -> dict[str, Any]:
        profile = manager.find_profile(body.profile_id)
        if not profile or not profile.get(rbac.SIMPLE_FIELD):
            raise HTTPException(404, "このサーバーは簡易画面から起動できません。管理者に問い合わせてください")
        if profile.get("backend") not in BACKENDS:
            raise HTTPException(400, "このサーバーの設定は未完成です。管理者に問い合わせてください")
        _require_launch_config(profile)
        live = [s for s in manager.sessions.values()
                if s["profile_id"] == profile["id"]
                and s["status"] in ("running", "starting", "stopping")]
        if live:                                   # 連打しても「起動済み」を返すだけ
            return manager.session_public(live[0]["id"])
        try:
            session = await manager.start(profile, force=False,
                                          actor=current_user(request), via=VIA_SIMPLE)
        except MemoryGuardError:
            raise HTTPException(409, "メモリが不足しているため起動できませんでした。"
                                     "少し待ってからもう一度押すか、管理者に問い合わせてください")
        except (RuntimeError, ValueError):
            # バックエンド未導入 / 設定不備など (ロール user に技術詳細は出さない)
            raise HTTPException(400, "起動できませんでした。時間をおいても同じ場合は"
                                     "管理者に問い合わせてください")
        return manager.session_public(session["id"])

    @app.post("/api/simple/stop")
    async def post_simple_stop(body: SimpleStopBody) -> dict[str, Any]:
        sid = body.session_id
        if not sid and body.profile_id:
            live = [s for s in manager.sessions.values()
                    if s["profile_id"] == body.profile_id
                    and s["status"] in ("running", "starting", "stopping")]
            sid = live[0]["id"] if live else ""
        s = manager.sessions.get(sid) if sid else None
        if not s:
            raise HTTPException(404, "停止する対象が見つかりません")
        prof = manager.find_profile(s["profile_id"])
        if not prof or not prof.get(rbac.SIMPLE_FIELD):
            raise HTTPException(403, "このサーバーは簡易画面から停止できません")
        await manager.stop(sid)
        return manager.session_public(sid)

    # ------------------------------------------------------- キャリブレーション
    # Maya / Strata / FreeToken の「この PC 向け調整」を 1 ボタンで実行する。エンジン起動と
    # 設定書き換えを伴うため、同じプロファイルのサーバーを止めて GPU を独占して
    # 実行する (10-40 分の長時間ジョブ = ベンチマークと同じ live ジョブ方式)。
    # FreeToken だけ CLI が無く、launcher 内でエンジン再起動 + greedy 計測を繰り返す
    # (calibrate._run_freetoken)。結果 (調整値・適用記録) は data/calibrations.json に履歴として残す。

    @app.get("/api/calibrations")
    async def list_calibrations() -> dict[str, Any]:
        """履歴 + 実行中ジョブ。supported: キャリブレーションを持つバックエンド id 一覧。"""
        return {"jobs": calibrate.list_jobs(), "active": calibrate.active_id,
                "supported": sorted(CAL_BACKENDS)}

    @app.get("/api/calibrations/{jid}")
    async def get_calibration(jid: str) -> dict[str, Any]:
        job = calibrate.get(jid)
        if not job:
            raise HTTPException(404, "キャリブレーションが見つかりません")
        return job

    @app.get("/api/calibrations/{jid}/log")
    async def calibration_log(jid: str, cursor: int = 0) -> dict[str, Any]:
        try:
            return calibrate.live_log(jid, cursor)
        except KeyError:
            raise HTTPException(404, "キャリブレーションが見つかりません")

    @app.post("/api/calibrations", status_code=201)
    async def start_calibration(body: CalibrateBody, request: Request) -> dict[str, Any]:
        profile = manager.find_profile(body.profile_id)
        if not profile:
            raise HTTPException(404, "プロファイルが見つかりません")
        bid = profile.get("backend")
        if bid not in BACKENDS:
            raise HTTPException(400, "このプロファイルにバックエンドが設定されていません")
        if bid not in CAL_BACKENDS:
            raise HTTPException(400, f"{BACKENDS[bid]['name']} はキャリブレーションに対応していません"
                                     " (Maya / Strata / FreeToken / llm-server のプロファイルで実行できます)")
        mode = (body.mode or "").strip().lower()
        if mode not in ("", "current", "auto", "single", "multi"):
            raise HTTPException(400, "mode は current / auto / single / multi のいずれかです")
        is_ft = CAL_BACKENDS[bid] == "freetoken"
        if mode in ("auto", "multi", "single") and not is_ft:
            raise HTTPException(400, f"{mode} は FreeToken 系プロファイル専用です")
        # FreeToken の既定は「全部測りの 1 発」(校正は 1 回だけ行う運用想定のため)。
        # single = 単一ストリーム側 (投機モード自動選定) / multi = 並列推論
        # (プロファイルの全並列数で測った合算 tok/s 優先の腕比較)。
        cal_mode = ({"single": "auto"}.get(mode) or mode) or ("auto" if is_ft else "current")
        try:
            job = await calibrate.start(profile, bid, restart_after=body.restart_after,
                                        actor=current_user(request), cal_mode=cal_mode)
        except CalibrateError as e:
            raise HTTPException(409, str(e))
        return job

    @app.post("/api/calibrations/{jid}/cancel")
    async def cancel_calibration(jid: str) -> dict[str, Any]:
        try:
            calibrate.cancel(jid)
        except KeyError:
            raise HTTPException(404, "キャリブレーションが見つかりません")
        except CalibrateError as e:
            raise HTTPException(409, str(e))
        return calibrate.get(jid) or {"ok": True}

    @app.delete("/api/calibrations/{jid}")
    async def delete_calibration(jid: str) -> dict[str, Any]:
        if calibrate.get(jid) is None:
            raise HTTPException(404, "キャリブレーションが見つかりません")
        if calibrate.active_id == jid:
            raise HTTPException(409, "実行中のキャリブレーションは削除できません。中断してから削除してください")
        calibrate.delete(jid)
        return {"ok": True}

    # ------------------------------------------- インストール / モデルダウンロード

    # シェルを介さないセットアップ: clone -> .venv -> pip install と HF ダウンロードを
    # UI のボタン一発で実行する (installer.InstallManager)。calibrate と同じ
    # fire-and-forget + ポーリングで、履歴は data/installs.json に残す。
    def _inst_done(job: dict[str, Any]) -> None:
        # 完了時にキャッシュだけ失効させると、次回表示で新しいモデル / インストールが映る
        if job["kind"] == "download" and job["status"] == "done":
            hf_cache_state["data"] = None
            models_cache_state["data"] = None
        elif job["kind"] == "install" and job["status"] == "done" and job.get("backend"):
            detect_cache.pop(job["backend"], None)

    installs.on_job_done = _inst_done

    async def _warm_install_tags(force: bool = False) -> None:
        # fork 専用タグ (tag_prefix) はリモートから取得して選択一覧に足す。TTL キャッシュが
        # 温まっていれば即時。ネットワークはイベントループの外で待つ (取得失敗は一覧が
        # ブランチだけになるだけで致命ではない — fork_tags が前回の一覧を保持する)
        for spec in INSTALL_SPECS.values():
            if spec.get("tag_prefix"):
                await asyncio.to_thread(fork_tags, spec, force=force)

    def _refs_public(spec: dict[str, Any]) -> list[dict[str, Any]]:
        # ブランチ (spec の固定一覧) + 取得済みの fork 専用タグ。タグの表示 (label) は
        # prefix なし (suzuri-v1.0.1 → v1.0.1) — prefix は公式タグとの識別のためだけ。
        # ref は git に渡す完全名のまま。kind=tag を UI の表示分けに使う。
        out = [{"ref": str(r["ref"]), "label": str(r.get("label") or r["ref"])}
               for r in (spec.get("refs") or [])]
        prefix = str(spec.get("tag_prefix") or "")
        out += [{"ref": t, "label": t[len(prefix):], "kind": "tag"}
                for t in cached_tags(spec)]
        return out

    def _installable_public() -> list[dict[str, Any]]:
        # clone 前は /api/state に出ない fork でもセットアップタブで選べるよう、表示情報をここで返す
        # refs = ブランチ / タグ選択の一覧、current_ref = 既存 clone が今いるブランチ / タグ
        # (UI の既定選択に使う)
        return [{"id": bid, "name": BACKENDS[bid]["name"], "repo": spec["clone"],
                 "ref": spec.get("ref", ""),
                 "refs": _refs_public(spec),
                 "tag_prefix": spec.get("tag_prefix", ""),
                 "current_ref": current_ref(root, spec), "cloned": clone_exists(root, spec),
                 "module_path": spec["module_path"], "extras": spec["extras"],
                 # requirements 系 (pyproject の無いリポジトリ) / cmake ビルド有無は
                 # セットアップタブのプレビュー文言組み立てに使う (Basalt 対応)。
                 # tools_step = 純正のパッケージ導入 step を薄い driver から呼ぶ
                 # (Maya: tools_step = pip + llama.cpp ソース / Strata: pip_install)。
                 # エンジンビルド / 受信はどちらも ② のモデル構成の中。tools_label は
                 # UI の手順名 (ジョブ実体と揃える)。
                 # tool = このバックエンドで実際に走る install ツール表示: venv_pip spec
                 # (Strata / Maya) は uv が在っても pip を使うので、UI の手順名をジョブ実体と揃える
                 "requirements": spec.get("requirements", ""),
                 # Basalt v0.8+: pyproject.toml + uv.lock → uv sync (uv が無ければ pip で dependencies)。
                 # 空なら従来の requirements / -e 表示
                 "install_label": uv_sync_label(root, spec),
                 "cmake": bool(spec.get("cmake")),
                 "cargo": bool(spec.get("cargo")),
                 "hy4_profile": (next(
                     (rel for rel in (
                         "module/basalt/data/profiles/hy4flash-42x512.prof",
                         "module/llm-server/refs/basalt/data/profiles/hy4flash-42x512.prof",
                         "data/profiles/hy4flash-42x512.prof",
                     ) if (root / rel).is_file()),
                     "",
                 ) if bid == "llm-server" else ""),
                 "qwen4_35b_profile": (next(
                     (rel for rel in (
                         "module/basalt/data/profiles/qwen4exp-40x256.prof",
                         "module/llm-server/refs/basalt/data/profiles/qwen4exp-40x256.prof",
                         "data/profiles/qwen4exp-40x256.prof",
                     ) if (root / rel).is_file()),
                     "",
                 ) if bid == "llm-server" else ""),
                 "qwen38_fn_profile": (next(
                     (rel for rel in (
                         "module/basalt/data/profiles/qwen4exp-48x512.prof",
                         "module/llm-server/refs/basalt/data/profiles/qwen4exp-48x512.prof",
                         "data/profiles/qwen4exp-48x512.prof",
                     ) if (root / rel).is_file()),
                     "",
                 ) if bid == "llm-server" else ""),
                 "tools_step": bool(spec.get("tools_step")),
                 "tools_label": spec.get("tools_label", ""),
                 "tool": ("cargo" if spec.get("cargo")
                          else ("pip" if spec.get("venv_pip") else install_tool())),
                 "model_data": (str(fork_model_root(root, BACKENDS[bid]))
                                if BACKENDS[bid].get("model_data") else ""),
                 # 対応モデル一覧: clone 内の docs/models.md (model_list_doc) を読んだ既知の正常構成。
                 # 未 clone / 文書なしは空 []. 保存先がそのバックエンドのとき ② の候補に出す
                 "supported_models": supported_models(root, backend_for(root, bid))}
                for bid, spec in INSTALL_SPECS.items() if bid in BACKENDS]

    @app.get("/api/installs")
    async def list_installs(refresh: bool = False) -> dict[str, Any]:
        """履歴 + 実行中ジョブ + UI インストール可能なバックエンド。

        tool = 実際に走るインストールコマンド (uv があれば uv pip、無ければ venv の pip)。
        UI の手順名はこの値で書き、表示と実行のズレを防ぐ。
        refresh=1 で fork 専用タグの一覧を TTL キャッシュを無視して取り直す
        (セットアップ画面の「一覧を更新」ボタン用)。
        """
        await _warm_install_tags(force=refresh)
        return {"jobs": installs.list_jobs(), "active": installs.active_id,
                "installable": _installable_public(), "cache_dir": str(hf_hub_cache_dir()),
                "tool": install_tool()}

    @app.get("/api/installs/strata-model")
    async def strata_model_options() -> dict[str, Any]:
        """Strata ② の選択肢: 純正 setup.py の表 (family/model/context/PC の RAM・ディスク)
        と、すでに設定済みの strata-<model>.json。表の単一の源は submodule (strata_setup)。
        静的パスは {jid} より前に登録すること (FastAPI は登録順マッチ)。"""
        mod = root / INSTALL_SPECS["strata"]["module_path"]
        # 表の読み出しは subprocess (初回 ~1s) — イベントループを止めない
        out = dict(await asyncio.to_thread(strata_setup.load_options, mod))
        out["configs"] = await asyncio.to_thread(strata_setup.installed_configs, mod)
        # 0.2.16+ は .venv が terminal/ 配下 (setup_dir が解決)
        out["venv_ready"] = (strata_setup.setup_dir(mod) / ".venv" / "bin" / "python").is_file()
        return out

    @app.post("/api/installs/strata-model", status_code=201)
    async def strata_model_start(body: StrataModelBody, request: Request) -> dict[str, Any]:
        """Strata のモデル構成 (純正 setup.py を --yes --no-start で非対話実行)。
        インストールと同じ install 権限・同じ履歴 / 中断 / ログのジョブ。"""
        try:
            # build_argv の表読み出し (初回のみ subprocess ~1s) をループ外で温めておく
            await asyncio.to_thread(strata_setup.load_options,
                                    root / INSTALL_SPECS["strata"]["module_path"])
            return installs.start_strata_model(body.model_dump(),
                                               actor=current_user(request))
        except ActiveJobError as e:
            raise HTTPException(409, str(e))
        except InstallError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/installs/maya-model")
    async def maya_model_options() -> dict[str, Any]:
        """Maya ② の選択肢: 純正 maya.py の表 (家系別 model/context/PC の RAM・ディスク・
        エンジン実在) と、すでに設定済みの maya-<model>.json。表の単一の源は submodule
        (maya_setup)。静的パスは {jid} より前に登録すること (FastAPI は登録順マッチ)。"""
        mod = root / INSTALL_SPECS["maya"]["module_path"]
        # 表の読み出しは subprocess (初回 ~1s) — イベントループを止めない
        out = dict(await asyncio.to_thread(maya_setup.load_options, mod))
        out["configs"] = await asyncio.to_thread(maya_setup.installed_configs, mod)
        out["venv_ready"] = (mod / ".venv" / "bin" / "python").is_file()
        return out

    @app.post("/api/installs/maya-model", status_code=201)
    async def maya_model_start(body: MayaModelBody, request: Request) -> dict[str, Any]:
        """Maya のモデル構成 (純正 maya.py を --yes --no-start --download-model で非対話実行)。
        インストールと同じ install 権限・同じ履歴 / 中断 / ログのジョブ。"""
        try:
            # build_argv の表読み出し (初回のみ subprocess ~1s) をループ外で温めておく
            await asyncio.to_thread(maya_setup.load_options,
                                    root / INSTALL_SPECS["maya"]["module_path"])
            return installs.start_maya_model(body.model_dump(),
                                             actor=current_user(request))
        except ActiveJobError as e:
            raise HTTPException(409, str(e))
        except InstallError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/installs/{jid}")
    async def get_install(jid: str) -> dict[str, Any]:
        job = installs.get(jid)
        if not job:
            raise HTTPException(404, "ジョブが見つかりません")
        return job

    @app.get("/api/installs/{jid}/log")
    async def install_log(jid: str, cursor: int = 0) -> dict[str, Any]:
        try:
            return installs.live_log(jid, cursor)
        except KeyError:
            raise HTTPException(404, "ジョブが見つかりません")

    @app.post("/api/installs", status_code=201)
    async def start_install(body: InstallBody, request: Request) -> dict[str, Any]:
        try:
            job = await installs.start_install(body.backend, clean=body.clean,
                                               extras=body.extras, ref=body.ref,
                                               actor=current_user(request))
        except ActiveJobError as e:
            raise HTTPException(409, str(e))
        except InstallError as e:
            raise HTTPException(400, str(e))
        return job

    @app.post("/api/installs/download", status_code=201)
    async def start_download(body: ModelDownloadBody, request: Request) -> dict[str, Any]:
        try:
            job = await installs.start_download(body.repo_id, revision=body.revision,
                                                allow_patterns=body.allow_patterns,
                                                local_dir=body.local_dir,
                                                backend=body.backend,
                                                max_kbps=body.max_kbps,
                                                actor=current_user(request))
        except ActiveJobError as e:
            raise HTTPException(409, str(e))
        except InstallError as e:
            raise HTTPException(400, str(e))
        return job

    @app.post("/api/installs/{jid}/cancel")
    async def cancel_install(jid: str, force: bool = False) -> dict[str, Any]:
        """中断要求。force=true は猶予なしの SIGKILL (ダウンロードの「止まらない」対策)。

        jid が空 (UI の仮ジョブ等) のときは installer 側で実行中ジョブへ
        フォールバックする。ジョブが見つからない場合は理由が分かる日本語を
        返し、FastAPI の素の 404 "Not Found" を出さない。
        """
        try:
            installs.cancel(jid, force=force)
        except KeyError:
            if not str(jid or "").strip() and not installs.active_id:
                raise HTTPException(409, "中断できるダウンロード / インストールがありません")
            raise HTTPException(404, "ジョブが見つかりません")
        except InstallError as e:
            raise HTTPException(409, str(e))
        jid = str(jid or "").strip() or str(installs.active_id or "")
        return installs.get(jid) or {"ok": True}

    @app.post("/api/installs/cancel")
    async def cancel_active_install(force: bool = False) -> dict[str, Any]:
        """id 指定なし = 実行中のジョブを中断 (UI の仮ジョブからの救済経路)。"""
        return await cancel_install("", force=force)

    @app.get("/api/installs/{jid}/partial")
    async def install_partial(jid: str) -> dict[str, Any]:
        """中断したダウンロードが残した (はずの) ディレクトリの情報。"""
        try:
            return installs.partial_info(jid)
        except KeyError:
            raise HTTPException(404, "ジョブが見つかりません")
        except InstallError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/installs/{jid}/partial")
    async def install_partial_delete(jid: str) -> dict[str, Any]:
        """中断残骸の削除。既存モデルへの再ダウンロードだった場合は
        未完 (.incomplete) ファイルのみ削除する。"""
        try:
            return installs.partial_delete(jid)
        except KeyError:
            raise HTTPException(404, "ジョブが見つかりません")
        except InstallError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/installs/{jid}")
    async def delete_install(jid: str) -> dict[str, Any]:
        if installs.get(jid) is None:
            raise HTTPException(404, "ジョブが見つかりません")
        if installs.active_id == jid:
            raise HTTPException(409, "実行中のジョブは削除できません。中断してから削除してください")
        installs.delete(jid)
        return {"ok": True}

    # -------------------------------------------------------------- static

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/simple")
    async def simple_page() -> FileResponse:
        """ロール user 向けの開始 / 停止だけの簡易画面 (機械に詳しくない人向け)。"""
        return FileResponse(STATIC_DIR / "simple.html")

    @app.get("/setup")
    async def setup_page() -> FileResponse:
        """ステップ式のセットアップ ウィザード (Google ログイン画面風)。

        index.html のセットアップタブから /setup として遷移してくる専用ページ。
        1 画面 1 質問で インストール → モデル DL → 調整 だけを扱い、既存の
        /api/installs と /api/calibrations を叩く (ページ自体は無認証で配信し、
        認証は API 側の 401 / setup.js の案内で処理する)。
        """
        return FileResponse(STATIC_DIR / "setup.html")

    class NoCacheStatic(StaticFiles):
        """静的ファイルへ常に Cache-Control: no-cache を付す。JS/CSS は URL に
        バージョン query が無いため、既定 (ヒューリスティックキャッシュ) だと
        デプロイ後もブラウザが古い UI を保持して「反映されない」事故になる。
        no-cache は毎回再検証するだけで、中身が変わらなければ 304 で安い。"""

        async def get_response(self, path: str, scope):  # type: ignore[override]
            resp = await super().get_response(path, scope)
            resp.headers["Cache-Control"] = "no-cache"
            return resp

    app.mount("/static", NoCacheStatic(directory=STATIC_DIR), name="static")

    # -------------------------------------------------------------- migration
    # 既存プロファイルの共有 installer config 参照を専用コピーへ移行する。
    # 同じ maya-ds4.json / strata-*.json を複数プロファイルが共有すると、
    # 編集 / キャリブレーションの書き戻しが他プロファイルへ漏れる
    # (2026-11-16: maya の 2 プロファイルが maya-ds4.json を共有していた)。
    def _migrate_personal_configs() -> int:
        n = 0

        def _mut(lst: list) -> list:
            nonlocal n
            for p in lst:
                if _personalize_config(p):
                    n += 1
            return lst

        profiles_store.mutate(_mut)
        return n

    _mig = _migrate_personal_configs()
    if _mig:
        print(f"config: Strata / Maya の {_mig} プロファイルを専用 config コピー (data/launch) へ移行しました")

    return app
