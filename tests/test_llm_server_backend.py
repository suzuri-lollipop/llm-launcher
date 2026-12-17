"""llm-server バックエンド (module/llm-server) とセットアップ統合の回帰テスト。

llm-server は Rust Core + C/CUDA Kernels の推論エンジン (OpenAI / Anthropic 互換) で、
  1. CLI の正表は crates/server/src/main.rs の struct Args (clap) から生成
  2. 起動入口は cargo build で作る target/release/llm-server ({llama_server} トークン)。
     バイナリ未解決なら render_argv が「llm-server が見つかりません」で止まる
  3. セットアップタブ (📦) のインストールは Python .venv を使わず
     clone (submodule 取得済みならスキップ) → precheck → cargo build --release -p server
     [--features cuda] → verify (バイナリ --help) の順で走る
  4. モデルは GGUF v3 (分割シャード含む) と .basalt v2 パックの両方をロード可能
"""
import asyncio
from pathlib import Path

import pytest

from llm_launcher import backends, gen_fields, installer, models
from llm_launcher.app import create_app
from llm_launcher.installer import INSTALL_SPECS, InstallError, InstallManager
from llm_launcher.store import JsonStore

ROOT = Path(__file__).resolve().parents[1]
MAIN_RS = ROOT / "module" / "llm-server" / "crates" / "server" / "src" / "main.rs"
SPEC = INSTALL_SPECS["llm-server"]

pytestmark_sub = pytest.mark.skipif(not MAIN_RS.exists(), reason="module/llm-server が未クローン")


# ------------------------------------------------------------------ 正表

@pytestmark_sub
def test_table_matches_clap_args_in_submodule():
    generated = gen_fields.gen_llm_server(ROOT)
    table = backends.load_table("llm-server")
    assert generated == table
    assert table["--model"]["type"] == "str"
    assert table["--backend"]["type"] == "str"
    assert table["--backend"]["default"] == "cpu"
    assert table["--port"]["type"] == "int"
    assert table["--port"]["default"] == 8080
    assert table["--host-experts"]["type"] == "bool"
    assert table["--route-prior"]["type"] == "float"
    assert table["--route-tail-skip"]["type"] == "int"
    assert table["--expert-profile"]["type"] == "str"
    assert table["--spec"]["type"] == "int"
    assert table["--decode-prefill-tokens"]["type"] == "int"
    assert table["--decode-prefill-interval"]["type"] == "int"
    assert table["--ram-reserve-mib"]["type"] == "int"
    assert table["--ram-reserve-mib"]["default"] == 4096
    assert table["--record-expert-profile"]["type"] == "str"
    assert table["--dspark"]["type"] == "str"


# ------------------------------------------------------------------ バックエンド定義

def test_llm_server_meta_and_model_list():
    b = backends.BACKENDS["llm-server"]
    assert b["id"] == "llm-server"
    assert b["kind"] == "binary"
    assert b["module_path"] == "module/llm-server"
    assert b["default_command"] == "{llama_server}"
    assert b["binaries"] == ["llm-server"]
    assert "module/llm-server/target/release/llm-server" in b["build_candidates"]
    assert b["health_path"] == "/health"
    assert "listening on http://" in b["ready_markers"]

    supported = backends.supported_models(ROOT, b)
    repos = {m["repo_id"]: m for m in supported}
    assert "unsloth/Qwen4-35B-A3B-GGUF" in repos
    assert "jesdga/Hy4-flash-Basalt" in repos
    assert repos["jesdga/Hy4-flash-Basalt"]["include"] == ["Hy4-flash-NVFP4.basalt"]
    # DeepSeek-V4.1-Flash-1214 4-author matrix (jesdga / unsloth / Xylolabs / AtomicChat)
    assert "jesdga/DeepSeek-V4.1-Flash-1214-Basalt" in repos
    assert "unsloth/DeepSeek-V4.1-Flash-1214-GGUF" in repos
    assert "Xylolabs/DeepSeek-V4.1-Flash-1214-Basalt" in repos
    assert "AtomicChat/DeepSeek-V4.1-Flash-1214-GGUF" in repos
    assert "AtomicChat/DeepSeek-V4.1-Flash-1214-GSQ-RCO-GGUF" in repos
    # Every .basalt entry carries an explicit include list so huge native packs aren't accidentally fetched
    for m in supported:
        if m["repo_id"].endswith("-Basalt"):
            assert m.get("include"), f"{m['repo_id']} missing explicit include filter"


def test_required_and_default_off_fields():
    b = backends.BACKENDS["llm-server"]
    assert {f["key"] for f in b["fields"] if f.get("required")} == {"model", "host", "port"}
    off = {f["key"] for f in b["fields"] if f.get("default_on") is False}
    for key in ("tokenizer", "device", "kv_blocks", "context_len", "max_seqs",
                "decode_prefill_tokens", "decode_prefill_interval",
                "ram_reserve_mib", "record_expert_profile", "dspark",
                "expert_profile", "route_tail_skip", "route_prior", "spec"):
        assert key in off
    # --backend は既定 ON (cuda / cpu を明示)
    backend_fld = next(f for f in b["fields"] if f["key"] == "backend")
    assert backend_fld["default_on"] is True
    assert set(backend_fld["options"]) >= {"", "cuda", "cpu"}


def test_render_argv_gguf_and_basalt_profiles():
    b = backends.BACKENDS["llm-server"]
    bin_path = "/r/module/llm-server/target/release/llm-server"

    # GGUF プロファイル
    p_gguf = {
        "values": {
            "model": "/models/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf",
            "backend": "cuda",
            "context_len": "8192",
            "host": "0.0.0.0",
            "port": "8080",
        },
        "on": {"backend": True, "context_len": True, "max_seqs": False},
    }
    argv = backends.render_argv(b, p_gguf, python="py", binary=bin_path, root=Path("/r"))
    assert argv[0] == bin_path
    assert argv[argv.index("--model") + 1] == "/models/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf"
    assert argv[argv.index("--backend") + 1] == "cuda"
    assert argv[argv.index("--context-len") + 1] == "8192"
    assert argv[argv.index("--port") + 1] == "8080"
    assert "--max-seqs" not in argv

    # Hy4-flash (.basalt) プロファイル
    p_hy4 = {
        "values": {
            "model": "/models/Hy4-flash-NVFP4.basalt",
            "backend": "cuda",
            "host_experts": True,
            "expert_profile": "module/basalt/data/profiles/hy4flash-42x512.prof",
            "max_seqs": "8",
            "decode_prefill_tokens": "16",
            "decode_prefill_interval": "2",
            "route_tail_skip": "8",
            "host": "0.0.0.0",
            "port": "8090",
        },
        "on": {
            "backend": True,
            "expert_profile": True,
            "max_seqs": True,
            "decode_prefill_tokens": True,
            "decode_prefill_interval": True,
            "route_tail_skip": True,
        },
    }
    argv2 = backends.render_argv(b, p_hy4, python="py", binary=bin_path, root=Path("/r"))
    assert "--host-experts" in argv2
    assert argv2[argv2.index("--expert-profile") + 1] == "module/basalt/data/profiles/hy4flash-42x512.prof"
    assert argv2[argv2.index("--max-seqs") + 1] == "8"
    assert argv2[argv2.index("--decode-prefill-tokens") + 1] == "16"
    assert argv2[argv2.index("--decode-prefill-interval") + 1] == "2"
    assert argv2[argv2.index("--route-tail-skip") + 1] == "8"


def test_render_argv_requires_binary():
    b = backends.BACKENDS["llm-server"]
    with pytest.raises(ValueError, match="llm-server が見つかりません"):
        backends.render_argv(b, {"values": {"model": "m.gguf", "host": "0.0.0.0", "port": "8080"}},
                             python="py", binary="", root=Path("/r"))


# ------------------------------------------------------------------ インストーラ (cargo)

def test_install_spec_cargo_plan_with_and_without_cuda(tmp_path, monkeypatch):
    mod = tmp_path / "module" / "llm-server"
    mod.mkdir(parents=True)
    (mod / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")

    # テスト用の疑似 cargo
    fake_cargo = tmp_path / "cargo"
    fake_cargo.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_cargo.chmod(0o755)
    fake_nvcc = tmp_path / "nvcc"
    fake_nvcc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_nvcc.chmod(0o755)

    captured: list[list[dict]] = []

    async def fake_run(self, job, spec, steps):
        captured.append(steps)
        job["status"] = "done"
        self._finish(job)

    monkeypatch.setattr(InstallManager, "_run_install", fake_run)
    monkeypatch.setattr(installer, "find_cargo", lambda: str(fake_cargo))

    # 1) CUDA 有り -> --features cuda 付き (+ 検出 GPU の LK_CUDA_ARCHES 伝播)
    monkeypatch.setattr(installer, "find_nvcc", lambda: str(fake_nvcc))
    monkeypatch.setattr(installer, "detect_cuda_arches", lambda: "compute_86,code=sm_86")
    monkeypatch.delenv("LK_CUDA_ARCHES", raising=False)
    mgr = InstallManager(tmp_path, JsonStore(tmp_path / "installs.json", []))
    job = asyncio.run(mgr.start_install("llm-server"))
    assert job["tool"] == "cargo"
    assert job["steps"] == ["precheck", "cargo-build", "verify"]
    build_step = next(s for s in captured[-1] if s["name"] == "cargo-build")
    assert "--features" in build_step["argv"] and "cuda" in build_step["argv"]
    assert build_step["extra_env"]["LK_CUDA_ARCHES"] == "compute_86,code=sm_86"
    assert installer._format_cuda_arch("8.6") == "compute_86,code=sm_86"
    assert installer._format_cuda_arch("12.0") == "compute_120,code=sm_120a"

    # 2) CUDA 無し -> CPU のみ
    monkeypatch.setattr(installer, "find_nvcc", lambda: "")
    job2 = asyncio.run(mgr.start_install("llm-server"))
    assert job2["steps"] == ["precheck", "cargo-build", "verify"]
    build_step2 = next(s for s in captured[-1] if s["name"] == "cargo-build")
    assert "--features" not in build_step2["argv"]

    # 3) cargo 未検出 -> InstallError
    monkeypatch.setattr(installer, "find_cargo", lambda: "")
    with pytest.raises(InstallError, match="cargo が見つかりません"):
        asyncio.run(mgr.start_install("llm-server"))


# ------------------------------------------------------------------ モデル管理 & API

def test_model_inventory_recognizes_gguf_and_basalt_for_llm_server(tmp_path, monkeypatch):
    fake_cache = {
        "cache_dir": str(tmp_path / "hub"),
        "exists": True,
        "models": [
            {
                "repo_id": "unsloth/Qwen4-35B-A3B-GGUF",
                "snapshot": str(tmp_path / "hub" / "qwen4"),
                "revision": "main",
                "size_bytes": 1000,
                "mtime": 10,
                "has_weights": True,
                "gguf": [{"name": "Q8_0/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf",
                          "paths": ["Q8_0/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf"],
                          "size": 1000, "parts": 2}],
                "basalt": [],
            },
            {
                "repo_id": "jesdga/Hy4-flash-Basalt",
                "snapshot": str(tmp_path / "hub" / "hy4"),
                "revision": "main",
                "size_bytes": 2000,
                "mtime": 20,
                "has_weights": False,
                "gguf": [],
                "basalt": [{"name": "Hy4-flash-NVFP4.basalt", "size": 2000}],
            },
        ],
    }
    monkeypatch.setattr(models, "scan_hf_cache", lambda: fake_cache)
    inv = models.build_inventory(tmp_path, [], [])
    by_repo = {m["repo_id"]: m for m in inv["models"]}
    assert "llm-server" in by_repo["unsloth/Qwen4-35B-A3B-GGUF"]["backends"]
    assert "llm-server" in by_repo["jesdga/Hy4-flash-Basalt"]["backends"]

    be = next(b for b in inv["backends"] if b["id"] == "llm-server")
    sup = {s["repo_id"]: s for s in be["supported"]}
    assert sup["unsloth/Qwen4-35B-A3B-GGUF"]["downloaded"] is True
    assert sup["jesdga/Hy4-flash-Basalt"]["downloaded"] is True


def test_app_detects_binary_and_previews_profile(tmp_path):
    bin_file = tmp_path / "module" / "llm-server" / "target" / "release" / "llm-server"
    bin_file.parent.mkdir(parents=True)
    bin_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    bin_file.chmod(0o755)
    app = create_app(tmp_path)
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        r = c.get("/api/state")
        assert r.status_code == 200
        be = next(b for b in r.json()["backends"] if b["id"] == "llm-server")
        assert be["detection"]["installed"] is True
        assert be["installable"] is True

        r2 = c.get("/api/installs")
        assert r2.status_code == 200
        ins = next(x for x in r2.json()["installable"] if x["id"] == "llm-server")
        assert ins["cargo"] is True
        assert ins["tool"] == "cargo"
        assert any(m["repo_id"] == "unsloth/Qwen4-35B-A3B-GGUF" for m in ins["supported_models"])

        prof_body = {
            "name": "llm-server-test",
            "backend": "llm-server",
            "values": {
                "model": "/tmp/test.gguf",
                "backend": "cuda",
                "host": "127.0.0.1",
                "port": "18080",
            },
            "on": {"backend": True},
        }
        r3 = c.post("/api/profiles", json=prof_body)
        assert r3.status_code == 201
        r4 = c.post("/api/preview", json=prof_body)
        assert r4.status_code == 200 and r4.json()["ok"] is True
        assert str(bin_file) in r4.json()["argv"]
        assert "--backend" in r4.json()["argv"]


def test_frontend_wires_llm_server():
    setup_js = (ROOT / "src/llm_launcher/static/setup.js").read_text("utf-8")
    editor_js = (ROOT / "src/llm_launcher/static/js/views/editor.js").read_text("utf-8")
    models_js = (ROOT / "src/llm_launcher/static/js/views/models.js").read_text("utf-8")
    app_css = (ROOT / "src/llm_launcher/static/css/app.css").read_text("utf-8")

    assert '"llm-server": { regen: false, model: "model"' in setup_js
    assert '["262144", "256K", ""]' in setup_js.split('"llm-server": { regen: false', 1)[1].split("};", 1)[0]
    assert '["524288", "512K", ""]' in setup_js.split('"llm-server": { regen: false', 1)[1].split("};", 1)[0]
    assert '["1048576", "1M", ""]' in setup_js.split('"llm-server": { regen: false', 1)[1].split("};", 1)[0]
    assert "vals.kv_blocks = String(Math.ceil(ctxN / bs));" in setup_js
    assert '"cargo-build"' in setup_js
    assert "applyLlmServerDefaults" in setup_js
    assert 'vals.decode_prefill_tokens = "16";' in setup_js
    assert 'bid === "llm-server"' in editor_js
    assert '"llm-server"' in models_js
    assert ".chip.llm-server" in app_css
