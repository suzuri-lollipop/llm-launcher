"""ハイブリッド GDN 家系の --cache-type はランチャーが強制しない (選択はユーザー)。

背景 (2026-12-12 実測): FreeToken fork + Qwen3.8-Flash-Next + 262144 コンテキストを
DeepSeek Harness から使うと、cached 36K-57K トークンの継続リクエストでエンジンが
1 トークン (EOS) だけ出して stop し、空応答 (EMPTY_RESPONSE) になった。リトライも
同じキャッシュ状態を引くため連続失敗。原因はリクエスト跨ぎ GDN スナップショット
再利用 (HybridRadixCache) が古い状態を復元すること。修正は fork 側
(scheduler._readmit_cold_on_bad_restore: 先頭トークン EOS の prefix hit は cold 再計算)
に入れたので、ランチャーは --cache-type を強制上書きしない (naive は手動の opt-out)。
このテストは「ランチャーが勝手に cache_type を書き換えない」ことを固定する。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_launcher import backends

ROOT = Path(__file__).resolve().parents[1]
FLASH = "/m/RadixArk--Qwen3.8-Flash-Next-NVFP4"
QWEN4 = "/m/RadixArk--Qwen4-35B-A3B-NVFP4"


def _profile(values: dict, on: dict | None = None, extra: str = "") -> dict:
    return {"command": "", "values": values, "on": on, "extra_args": extra}


def _cache_type(argv: list[str]) -> str | None:
    return argv[argv.index("--cache-type") + 1] if "--cache-type" in argv else None


@pytest.mark.parametrize("bid", ["freetoken", "freetoken-fork"])
@pytest.mark.parametrize("model", [FLASH, QWEN4])
@pytest.mark.parametrize("choice", ["radix", "naive"])
def test_choice_passes_through_unforced(bid: str, model: str, choice: str):
    b = backends.BACKENDS[bid]
    vals = {"model_path": model, "host": "0.0.0.0", "port": "1919", "cache_type": choice}
    on = {"model_path": True, "host": True, "port": True, "cache_type": True}
    argv = backends.render_argv(b, _profile(vals, on), python="py", binary="", root=ROOT)
    assert _cache_type(argv) == choice
    assert argv.count("--cache-type") == 1


@pytest.mark.parametrize("bid", ["freetoken", "freetoken-fork"])
def test_unset_stays_unset(bid: str):
    b = backends.BACKENDS[bid]
    vals = {"model_path": FLASH, "host": "0.0.0.0", "port": "1919"}
    on = {"model_path": True, "host": True, "port": True}
    argv = backends.render_argv(b, _profile(vals, on), python="py", binary="", root=ROOT)
    assert _cache_type(argv) is None


def test_launch_json_mode_not_rewritten(tmp_path: Path):
    """起動 JSON 主体 (argv が正) でも --cache-type を書き換えない。"""
    b = backends.BACKENDS["freetoken-fork"]
    p = tmp_path / "launch.json"
    p.write_text(json.dumps({"python": "py", "argv": [
        "-m", "freetoken", "--model-path", FLASH, "--num-tokens", "262144",
        "--cache-type", "radix", "--host", "0.0.0.0", "--port", "1919"],
        "cwd": str(tmp_path), "env": {}, "port": 1919}), "utf-8")
    prof = _profile({"config": str(p), "host": "0.0.0.0", "port": "1919"},
                    {"config": True, "host": True, "port": True})
    argv = backends.render_argv(b, prof, python="py", binary="", root=ROOT)
    assert _cache_type(argv) == "radix"
    assert argv.count("--cache-type") == 1


def test_naive_is_a_selectable_choice():
    f = next(f for f in backends.BACKENDS["freetoken-fork"]["fields"] if f["key"] == "cache_type")
    assert "naive" in (f.get("options") or [])
