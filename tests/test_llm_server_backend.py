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
    assert table["--draft-experts"]["type"] == "int"
    assert table["--dspark-profile"]["type"] == "str"
    assert table["--mmproj"]["type"] == "str"
    assert table["--kv"]["type"] == "str"
    assert table["--kv"]["default"] == "auto"
    assert table["--no-decode-pcie-split"]["type"] == "bool"
    assert table["--no-suffix-draft"]["type"] == "bool"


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
    assert "jesdga/Qwen4-35B-A3B-Basalt" in repos
    assert repos["jesdga/Qwen4-35B-A3B-Basalt"]["include"] == ["Qwen4-35B-A3B-NVFP4.basalt"]
    assert "jesdga/Qwen3.8-Flash-Next-Basalt" in repos
    assert repos["jesdga/Qwen3.8-Flash-Next-Basalt"]["include"] == ["Qwen3.8-FN-NVFP4-DQ6_K.basalt"]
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
    keys = [f["key"] for f in b["fields"]]
    assert len(keys) == len(set(keys)), f"duplicate field keys: {[k for k in keys if keys.count(k) > 1]}"
    assert {f["key"] for f in b["fields"] if f.get("required")} == {"model", "host", "port"}
    off = {f["key"] for f in b["fields"] if f.get("default_on") is False}
    for key in ("tokenizer", "mmproj", "device", "kv_blocks", "kv", "context_len", "max_seqs",
                "decode_prefill_tokens", "decode_prefill_interval",
                "ram_reserve_mib", "record_expert_profile", "dspark",
                "draft_experts", "dspark_profile",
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
            "kv": "int8",
            "route_tail_skip": "8",
            "no_decode_pcie_split": True,
            "no_suffix_draft": True,
            "draft_experts": "32",
            "host": "0.0.0.0",
            "port": "8090",
        },
        "on": {
            "backend": True,
            "expert_profile": True,
            "max_seqs": True,
            "decode_prefill_tokens": True,
            "decode_prefill_interval": True,
            "kv": True,
            "route_tail_skip": True,
            "draft_experts": True,
        },
    }
    argv2 = backends.render_argv(b, p_hy4, python="py", binary=bin_path, root=Path("/r"))
    assert "--host-experts" in argv2
    assert argv2[argv2.index("--expert-profile") + 1] == "module/basalt/data/profiles/hy4flash-42x512.prof"
    assert argv2[argv2.index("--max-seqs") + 1] == "8"
    assert argv2[argv2.index("--decode-prefill-tokens") + 1] == "16"
    assert argv2[argv2.index("--decode-prefill-interval") + 1] == "2"
    assert argv2.count("--kv") == 1
    assert argv2[argv2.index("--kv") + 1] == "int8"
    assert argv2[argv2.index("--route-tail-skip") + 1] == "8"
    assert argv2[argv2.index("--draft-experts") + 1] == "32"
    assert "--no-decode-pcie-split" in argv2
    assert "--no-suffix-draft" in argv2


def test_render_argv_migrates_legacy_kv_cache_dtype():
    b = backends.BACKENDS["llm-server"]
    bin_path = "/r/module/llm-server/target/release/llm-server"
    p_fp8 = {
        "values": {
            "model": "/models/Hy4-flash-NVFP4.basalt",
            "backend": "cuda",
            "kv_cache_dtype": "fp8",
            "host": "0.0.0.0",
            "port": "8080",
        },
        "on": {"backend": True, "kv_cache_dtype": True},
    }
    argv = backends.render_argv(b, p_fp8, python="py", binary=bin_path, root=Path("/r"))
    assert argv.count("--kv") == 1
    assert argv[argv.index("--kv") + 1] == "int8"
    assert "--kv-cache-dtype" not in argv

    p_fp16 = {
        "values": {
            "model": "/models/Hy4-flash-NVFP4.basalt",
            "backend": "cuda",
            "kv_cache_dtype": "fp16",
            "host": "0.0.0.0",
            "port": "8080",
        },
        "on": {"backend": True, "kv_cache_dtype": True},
    }
    argv16 = backends.render_argv(b, p_fp16, python="py", binary=bin_path, root=Path("/r"))
    assert argv16.count("--kv") == 1
    assert argv16[argv16.index("--kv") + 1] == "f16"

    p_off = {
        "values": {
            "model": "/models/Hy4-flash-NVFP4.basalt",
            "backend": "cuda",
            "kv_cache_dtype": "fp8",
            "host": "0.0.0.0",
            "port": "8080",
        },
        "on": {"backend": True, "kv_cache_dtype": False},
    }
    argv_off = backends.render_argv(b, p_off, python="py", binary=bin_path, root=Path("/r"))
    assert "--kv" not in argv_off

    kv_fld = next(f for f in b["fields"] if f["key"] == "kv")
    assert "fp4" in kv_fld["options"]
    assert "fp8" in kv_fld["options"]
    p_fp4 = {
        "values": {
            "model": "/models/DeepSeek-V4.1-Flash-1214-STQ-2.7bpw.basalt",
            "backend": "cuda",
            "kv": "fp4",
            "host": "0.0.0.0",
            "port": "8080",
        },
        "on": {"backend": True, "kv": True},
    }
    argv_fp4 = backends.render_argv(b, p_fp4, python="py", binary=bin_path, root=Path("/r"))
    assert argv_fp4.count("--kv") == 1
    assert argv_fp4[argv_fp4.index("--kv") + 1] == "fp4"

    p_native_fp8 = {
        "values": {
            "model": "/models/Hy4-flash-NVFP4.basalt",
            "backend": "cuda",
            "kv": "fp8",
            "host": "0.0.0.0",
            "port": "8080",
        },
        "on": {"backend": True, "kv": True},
    }
    argv_fp8 = backends.render_argv(b, p_native_fp8, python="py", binary=bin_path, root=Path("/r"))
    assert argv_fp8.count("--kv") == 1
    assert argv_fp8[argv_fp8.index("--kv") + 1] == "fp8"


def test_render_argv_requires_binary():
    b = backends.BACKENDS["llm-server"]
    with pytest.raises(ValueError, match="llm-server が見つかりません"):
        backends.render_argv(b, {"values": {"model": "m.gguf", "host": "0.0.0.0", "port": "8080"}},
                             python="py", binary="", root=Path("/r"))


def test_render_argv_rejects_non_integer_route_tail_skip_and_int_fields():
    b = backends.BACKENDS["llm-server"]
    bin_path = "/r/module/llm-server/target/release/llm-server"
    base = {
        "model": "/models/Hy4-flash-NVFP4.basalt",
        "backend": "cuda",
        "host": "0.0.0.0",
        "port": "1919",
    }

    # --route-tail-skip に小数 0.05 (送信 ON) → --route-prior を案内しつつ拒否
    p_bad_tail = {
        "values": {**base, "route_tail_skip": "0.05"},
        "on": {"backend": True, "route_tail_skip": True},
    }
    with pytest.raises(ValueError) as exc_info:
        backends.render_argv(b, p_bad_tail, python="py", binary=bin_path, root=Path("/r"))
    msg = str(exc_info.value)
    assert "--route-tail-skip" in msg
    assert "--route-prior" in msg
    assert "0.05" in msg

    # その他の int 項目 (--max-seqs) の小数も拒否
    p_bad_seqs = {
        "values": {**base, "max_seqs": "4.5"},
        "on": {"backend": True, "max_seqs": True},
    }
    with pytest.raises(ValueError, match="--max-seqs"):
        backends.render_argv(b, p_bad_seqs, python="py", binary=bin_path, root=Path("/r"))

    # 送信 OFF の --route-tail-skip は値が入っていても無視される
    p_off_tail = {
        "values": {**base, "route_tail_skip": "0.05"},
        "on": {"backend": True, "route_tail_skip": False},
    }
    argv_off = backends.render_argv(b, p_off_tail, python="py", binary=bin_path, root=Path("/r"))
    assert "--route-tail-skip" not in argv_off

    # --route-prior (float) への 0.05 と --route-tail-skip (int) への 8 は通る
    p_ok = {
        "values": {**base, "route_tail_skip": "8", "route_prior": "0.05"},
        "on": {"backend": True, "route_tail_skip": True, "route_prior": True},
    }
    argv_ok = backends.render_argv(b, p_ok, python="py", binary=bin_path, root=Path("/r"))
    assert argv_ok[argv_ok.index("--route-tail-skip") + 1] == "8"
    assert argv_ok[argv_ok.index("--route-prior") + 1] == "0.05"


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


def test_apply_llm_server_defaults_sets_no_stage_experts_for_96gb_128gb():
    import json
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    setup_js = (ROOT / "src/llm_launcher/static/setup.js").read_text("utf-8")
    m = re.search(r"function applyLlmServerDefaults\(vals, on, mp\) \{.*?\n\}", setup_js, re.S)
    assert m, "applyLlmServerDefaults not found in setup.js"
    driver = (
        m.group(0)
        + """
const spec = () => ({ hy4_profile: "module/basalt/data/profiles/hy4flash-42x512.prof" });
global.W = { hw: { gpus: [{ vramGiB: 96 }], ramGiB: 128 } };
const v1 = { context_len: "262144", kv_cache_dtype: "fp8" };
const o1 = { context_len: true, kv_cache_dtype: true };
applyLlmServerDefaults(v1, o1, "/models/Hy4-flash-NVFP4.basalt");

global.W = { hw: { gpus: [{ vramGiB: 24 }, { vramGiB: 24 }], ramGiB: 247 } };
const v2 = { context_len: "131072" };
const o2 = { context_len: true };
applyLlmServerDefaults(v2, o2, "/models/Hy4-flash-NVFP4.basalt");

console.log(JSON.stringify({ v1, o1, v2, o2 }));
"""
    )
    out = subprocess.run([node, "-e", driver], capture_output=True, text=True, check=True)
    res = json.loads(out.stdout)
    assert res["v1"]["kv"] == "int8"
    assert "kv_cache_dtype" not in res["v1"]
    assert res["o1"]["kv"] is True
    assert "kv_cache_dtype" not in res["o1"]
    assert res["v1"]["no_stage_experts"] is True
    assert res["v1"]["expert_profile"] == "module/basalt/data/profiles/hy4flash-42x512.prof"

    assert res["v2"]["kv"] == "int8"
    assert res["v2"].get("no_stage_experts") is None
    assert res["v2"].get("stage_engram") is None


def test_llm_server_calibration_grid_and_profile_env_writeback(tmp_path):
    """module/maya・strata の有無に依存せず llm-server のキャリブレーション契約を検証する。"""
    import asyncio
    import json
    from llm_launcher import calibrate
    from llm_launcher.store import JsonStore

    assert calibrate.CAL_BACKENDS["llm-server"] == "llm-server"
    bin_path = tmp_path / "module" / "llm-server" / "target" / "release" / "llm-server"
    bin_path.parent.mkdir(parents=True)
    bin_path.write_text("#!/bin/sh\nexit 0\n", "utf-8")
    bin_path.chmod(0o755)
    model = tmp_path / "Hy4-flash-NVFP4.basalt"
    model.write_bytes(b"fake")

    prof = {
        "id": "p_ls_unit",
        "name": "hy4",
        "backend": "llm-server",
        "values": {"model": str(model), "max_seqs": "6"},
        "on": {},
        "env": {"USER_VAR": "keep"},
    }
    (tmp_path / "profiles.json").write_text(json.dumps([prof]), "utf-8")
    profs = JsonStore(tmp_path / "profiles.json", [])
    cals = JsonStore(tmp_path / "calibrations.json", [])

    class _Mgr:
        sessions = {}

        def resolve_python(self, _bid):
            return "python3"

        async def stop(self, _sid):
            pass

    mgr = calibrate.CalibrationManager(tmp_path, profs, cals, _Mgr())
    log_path = tmp_path / "data" / "logs" / "full-vram.log"
    log_path.parent.mkdir(parents=True)
    log_path.write_text(
        "INFO expert tier on the GPU slots=20992\n"
        "INFO all routed experts resident in GPU VRAM; full-VRAM speculative draft policy active\n"
        "INFO speculative decoding enabled spec_k=5\n",
        "utf-8",
    )

    async def fake_cell(job, profile, base_env, label, overrides, *, copy=False,
                        par_n=1, par_threshold=None):
        if label == "baseline":
            return {"ok": True, "score": 60.0, "par": 180.0, "log": "data/logs/full-vram.log", "latency": ""}
        if label == "moe_row_mult=6":
            return {"ok": True, "score": 66.0, "par": 185.0, "log": "", "latency": ""}
        if label == "dfly_graph=1":
            return {"ok": True, "score": 69.0, "par": 186.0, "log": "", "latency": ""}
        return {"ok": True, "score": 60.0, "par": 180.0, "log": "", "latency": ""}

    mgr._ls_run_cell = fake_cell

    async def go():
        j = await mgr.start(prof, "llm-server")
        while mgr.jobs[j["id"]]["status"] in ("queued", "running"):
            await asyncio.sleep(0.02)
        return mgr.jobs[j["id"]]

    job = asyncio.run(go())
    assert job["status"] == "done", job.get("error")
    assert job["report"]["improvement_pct"] == 15.0
    saved_env = json.loads((tmp_path / "profiles.json").read_text())[0]["env"]
    assert saved_env["USER_VAR"] == "keep"
    assert saved_env["LK_GPU_MOE_DISPATCH"] == "1"
    assert saved_env["LK_MOE_ROW_MULT"] == "6"
    assert saved_env["LK_DFLY_GRAPH"] == "1"


def test_llm_server_metrics_and_meminfo_frontend_wiring():
    """llm-server が速度グラフ・VRAM/Host RAM 内訳のバックエンド一覧および UI に配線されている。"""
    from llm_launcher import parallel_metrics as pm

    assert "llm-server" in pm.PAR_BACKENDS
    assert "llm-server" in pm.MEMINFO_BACKENDS
    assert "drafter" in pm.MEMINFO_PARTS
    assert "engram" in pm.RAM_PARTS

    static = ROOT / "src" / "llm_launcher" / "static"
    core_js = (static / "js" / "core.js").read_text(encoding="utf-8")
    home_js = (static / "js" / "views" / "home.js").read_text(encoding="utf-8")
    running_js = (static / "js" / "views" / "running.js").read_text(encoding="utf-8")

    assert '"llm-server"' in core_js and "refreshVram" in core_js
    assert '"llm-server"' in home_js and "PAR_SERVERS" in home_js
    assert 'id="home-ram-alloc"' in home_js and "renderHomeRamAlloc" in home_js
    assert '{k:"drafter"' in home_js and "RAM_PARTS" in home_js
    assert "par-dual" in home_js and "プレフィル速度" in home_js
    assert "parChoose(" in running_js and "メトリクス" in running_js


def _write_fake_basalt(path: Path, meta_obj: dict) -> None:
    import json
    import struct

    meta_bytes = json.dumps(meta_obj).encode("utf-8")
    align = 2 * 1024 * 1024
    total = align + ((len(meta_bytes) + align - 1) // align or 1) * align
    buf = bytearray(total)
    buf[0:8] = b"BASALTMF"
    struct.pack_into("<IIQ", buf, 8, 2, 1, total)
    buf[64:68] = b"meta"
    struct.pack_into("<QQ", buf, 64 + 64, align, len(meta_bytes))
    buf[align:align + len(meta_bytes)] = meta_bytes
    path.write_bytes(buf)


def test_basalt_pack_arch_and_llm_server_filter(tmp_path: Path):
    """_basalt_pack_arch reads meta.arch or gguf_kv.general.architecture and filters llm-server packs."""
    qwen4_pack = tmp_path / "Qwen4-35B-A3B-NVFP4.basalt"
    _write_fake_basalt(qwen4_pack, {
        "name": "Qwen4-35B-A3B",
        "gguf_kv": {"general.architecture": "qwen4exp"},
    })
    gemma_pack = tmp_path / "Gemma4-26B-A4B.basalt"
    _write_fake_basalt(gemma_pack, {
        "arch": "gemma4",
        "gguf_kv": {"general.architecture": "gemma4"},
    })

    assert models._basalt_pack_arch(qwen4_pack) == "qwen4exp"
    assert models._basalt_pack_arch(gemma_pack) == "gemma4"
    assert models.llm_server_basalt_ok("jesdga/Qwen4-35B-A3B-Basalt", {"name": qwen4_pack.name, "arch": "qwen4exp"})
    assert not models.llm_server_basalt_ok("jesdga/Gemma4-Basalt", {"name": gemma_pack.name, "arch": "gemma4"})
    assert models.llm_server_basalt_ok("jesdga/Hy4-flash-Basalt", {"name": "Hy4-flash-NVFP4.basalt", "arch": ""})
    assert not models.llm_server_basalt_ok("jesdga/Ernie55-Basalt", {"name": "Ernie55.basalt", "arch": ""})

    # Frontend wiring: setup.js & editor.js filter .basalt packs and auto-fill qwen4 .prof defaults
    static = ROOT / "src" / "llm_launcher" / "static"
    setup_js = (static / "setup.js").read_text(encoding="utf-8")
    editor_js = (static / "js" / "views" / "editor.js").read_text(encoding="utf-8")
    assert "function llmServerBasaltOk(" in setup_js
    assert "qwen4_35b_profile" in setup_js
    assert "qwen38_fn_profile" in setup_js
    assert "llmServerBasaltOk" in editor_js


