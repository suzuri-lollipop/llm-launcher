"""Basalt バックエンド (module/basalt) とセットアップタブ統合の回帰テスト。

Basalt は Strata 系フォークの Blackwell 向け MoE エンジンで、
  1. サーバー CLI の正表は data/flags.toml の [server] 節 (v0.8+。0.7 以前は serve/config.py の
     build_parser) から生成 (--engine-bin はラッパ専用なので落とす)
  2. 起動入口はビルド済み bin/basalt の serve サブコマンド ({llama_server} トークン)。
     バイナリ未解決なら render_argv が「basalt が見つかりません」で止まる
  3. セットアップタブ (📦) のインストールは FreeToken 系と違い
     clone (submodule 取得済みならスキップ) → .venv → uv sync --locked (v0.8+: pyproject.toml +
     uv.lock。uv が無ければ pip で dependencies / 0.7 以前は -r requirements.txt)
     → cmake configure + build → verify (import serve.server + bin/basalt 実在)
  4. 設定 JSON: プロファイル作成時に basalt_config.json (v2) が data/launch/ に生成され、
     セットアップ完了時には module/basalt/basalt_config.json の雛形が置かれる
の順で走る。module/basalt が未クローンの環境ではテーブル系テストを skip する。
"""
import asyncio
import json
from pathlib import Path

import pytest

from llm_launcher import backends
from llm_launcher.installer import INSTALL_SPECS, InstallManager
from llm_launcher.store import JsonStore

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PY = ROOT / "module" / "basalt" / "serve" / "config.py"
SPEC = INSTALL_SPECS["basalt"]

pytestmark_table = pytest.mark.skipif(not CONFIG_PY.exists(), reason="module/basalt が未クローン")


# ------------------------------------------------------------------ 正表

@pytestmark_table
def test_table_is_generated_from_serve_config_argparse():
    table = backends.load_table("basalt")
    assert table["--port"]["type"] == "int"
    assert table["--lazy"]["type"] == "bool"
    assert table["--idle-unload"]["type"] == "float"
    # --engine-bin は `basalt serve` ラッパが付ける内部フラグ = GUI に出さない
    assert "--engine-bin" not in table
    # ループ生成の sampling 系は gen_basalt が静的タプルから補う
    assert table["--temperature"]["type"] == "float"
    assert table["--thinking-temperature"]["type"] == "float"
    assert table["--seed"]["type"] == "int"
    # サーバー CLI に無いエンジン本体フラグは出さない (本体設定は basalt_config.json 側)
    assert "--max-context" not in table
    # v0.10: --kv-pool は on|full|N の値フラグ、pool モードの --pool-spread は on-off
    if (ROOT / "module" / "basalt" / "data" / "flags.toml").exists():
        assert table["--kv-pool"]["type"] == "str" and table["--kv-pool"]["default"] == "on"
        assert table["--pool-spread"]["type"] == "bool"
        assert table["--reasoning-effort"]["choices"][0] == "none"
        # v0.11: --vision-cache-mib / --listen-fd / --log-colors
        assert table["--vision-cache-mib"]["type"] == "int" and table["--vision-cache-mib"]["default"] == 1024
        assert table["--listen-fd"]["type"] == "int"
        assert table["--log-colors"]["choices"] == ["auto", "on", "off"]


# ------------------------------------------------------------------ バックエンド定義

def test_basalt_meta_uses_wrapper_binary():
    b = backends.BACKENDS["basalt"]
    assert b["module_path"] == "module/basalt"
    # 入口はビルド済み bin/basalt (ラッパが .venv を選んで serve/server.py を exec する)
    assert b["default_command"] == "{llama_server} serve"
    assert "basalt" in b["binaries"]
    assert "module/basalt/bin/basalt" in b["build_candidates"]
    # 検出は Strata と同じ submodule を cwd にした実 import
    assert b["check_module"] == "serve.server" and b["check_cwd"] is True


def test_required_and_default_off_fields():
    b = backends.BACKENDS["basalt"]
    assert {f["key"] for f in b["fields"] if f.get("required")} == {"host", "port"}
    off = {f["key"] for f in b["fields"] if f.get("default_on") is False}
    # config / GPU / 並列 / アイドル系は basalt_config.json が正解なので既定送信しない
    for key in ("config", "gpu", "gpu_mode", "max_running", "idle_unload", "idle_sleep"):
        assert key in off
    # bool の割り増しフラグも既定 OFF (毎起動で付け替える類ではない)
    for key in ("lazy", "mock_engine", "debug"):
        assert key in off
    # --kv-pool (v0.10: on|full|N) は項目化したが既定送信しない (空 = 上流既定 on)
    assert "kv_pool" in off


def test_render_argv_builds_serve_command():
    b = backends.BACKENDS["basalt"]
    # --model 直接指定のモード (config なし)
    profile = {"values": {"model": "models/Q.basalt", "host": "0.0.0.0",
                          "port": "8090", "api_key": "k1"},
               "on": {"gpu": False, "parallel": False}}
    argv = backends.render_argv(b, profile, python="py",
                                binary="/r/module/basalt/bin/basalt", root=Path("/r"))
    assert argv[:3] == ["/r/module/basalt/bin/basalt", "serve", "--model"]
    assert argv[3] == "models/Q.basalt"
    assert argv[argv.index("--port") + 1] == "8090"
    assert "--gpu" not in argv


def test_render_argv_requires_engine_binary():
    b = backends.BACKENDS["basalt"]
    with pytest.raises(ValueError, match="basalt が見つかりません"):
        backends.render_argv(b, {"values": {"host": "0.0.0.0", "port": "8080"}},
                             python="py", binary="", root=Path("/r"))


def test_render_argv_sends_temperature_flag_without_config():
    """--config が無い運用では sampling 既定も CLI フラグで送る (--temperature 0.1)。"""
    b = backends.BACKENDS["basalt"]
    profile = {"values": {"model": "models/Q.basalt", "host": "0.0.0.0",
                          "port": "8090", "temperature": "0.1",
                          "thinking_temperature": "1.0"},
               "on": None}
    argv = backends.render_argv(b, profile, python="py",
                                binary="/r/module/basalt/bin/basalt", root=Path("/r"))
    assert argv[argv.index("--temperature") + 1] == "0.1"
    assert argv[argv.index("--thinking-temperature") + 1] == "1.0"


def test_render_argv_omits_temperature_when_config_active():
    """--config が有効なときは models[] が正 → CLI に送らない (二重指定防止)。"""
    b = backends.BACKENDS["basalt"]
    profile = {"values": {"model": "models/Q.basalt", "host": "0.0.0.0", "port": "8090",
                          "config": "/r/data/launch/basalt-x.json", "temperature": "0.1",
                          "thinking_temperature": "1.0"},
               "on": {"config": True}}
    argv = backends.render_argv(b, profile, python="py",
                                binary="/r/module/basalt/bin/basalt", root=Path("/r"))
    assert "--temperature" not in argv
    assert "--thinking-temperature" not in argv


# ------------------------------------------------------------------ セットアップタブ

def _manager(root: Path) -> InstallManager:
    (root / "data").mkdir(parents=True, exist_ok=True)
    return InstallManager(root, JsonStore(root / "data" / "installs.json", []))


def _plan(monkeypatch, root: Path) -> dict:
    """start_install の計画だけ取る (_run_install を殺して subprocess も cmake も走らせない)。"""
    got: dict[str, object] = {}

    async def fake(self, job, spec, steps):  # noqa: ANN001
        got["job"] = dict(job)
        got["steps"] = [dict(s) for s in steps]

    monkeypatch.setattr(InstallManager, "_run_install", fake)
    monkeypatch.setattr("llm_launcher.installer.shutil.which",
                        lambda name: f"/usr/bin/{name}" if name == "cmake" else None)
    # systemd / デスクトップ起動では PATH に無い nvcc を、インストーラが明示解決する
    monkeypatch.setattr("llm_launcher.installer.find_nvcc",
                        lambda: "/usr/local/cuda/bin/nvcc")
    mgr = _manager(root)

    async def go() -> None:
        await mgr.start_install("basalt")
        await asyncio.sleep(0)

    asyncio.run(go())
    return got


def test_plan_for_existing_submodule_skips_clone(monkeypatch, tmp_path: Path):
    mod = tmp_path / "module" / "basalt"
    mod.mkdir(parents=True)
    (mod / "README.md").write_text("clone content", encoding="utf-8")   # clone 済み = 中身あり
    got = _plan(monkeypatch, tmp_path)
    steps = got["steps"]
    names = [s["name"] for s in steps]
    assert names == ["venv", "precheck", "install", "cmake", "cmake-build", "verify"]
    install = next(s for s in steps if s["name"] == "install")
    # pyproject の無いリポジトリ: -e . ではなく requirements.txt を直接入れる
    assert install["argv"][-2:] == ["-r", "requirements.txt"]
    assert "-e" not in install["argv"]
    # cmake は submodule 内を指す (cwd 基準の相対 argv)
    conf = next(s for s in steps if s["name"] == "cmake")
    # -DBASALT_PYTHON_ENV=OFF: v0.8+ の python_env (ビルド毎の uv sync) は install step と二重になる
    assert conf["argv"] == ["cmake", "-S", ".", "-B", "build",
                            "-DCMAKE_BUILD_TYPE=Release",
                            "-DBASALT_MODELS=all",
                            "-DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc",
                            "-DBASALT_PYTHON_ENV=OFF"]
    # -DBASALT_MODELS は必須 (Basalt 0.6.0 #731): 欠けていると configure が "BASALT_MODELS is
    # not set" で止まる。"all" はBASALT_BUILTIN_MODELS を追うので後から増えたモデルも取りこぼさない
    assert "-DBASALT_MODELS=all" in conf["argv"]
    assert conf["cwd"].endswith("module/basalt")
    # precheck / verify は import だけでなくエンジン実在も要求する
    for s in steps:
        if s["name"] in ("precheck", "verify"):
            assert "bin/basalt" in s["argv"][2]


def _write_uv_project(mod: Path) -> None:
    """Basalt v0.8+ の形: pyproject.toml (package = false) + uv.lock、requirements.txt なし。"""
    mod.mkdir(parents=True, exist_ok=True)
    (mod / "README.md").write_text("clone content", encoding="utf-8")
    (mod / "pyproject.toml").write_text(
        '[project]\nname = "basalt"\nversion = "0"\nrequires-python = ">=3.12, <3.15"\n'
        'dependencies = [\n    "numpy==2.5.3",\n    "jinja2==3.1.6",   # comment\n]\n'
        '[tool.uv]\npackage = false\n', encoding="utf-8")
    (mod / "uv.lock").write_text("version = 1\n", encoding="utf-8")


def test_plan_v08_uses_uv_sync(monkeypatch, tmp_path: Path):
    """v0.8+ (requirements.txt 廃止・pyproject.toml + uv.lock): uv があれば uv sync --locked。"""
    _write_uv_project(tmp_path / "module" / "basalt")
    monkeypatch.setattr("llm_launcher.installer.find_uv", lambda: "/opt/uv/bin/uv")
    got = _plan(monkeypatch, tmp_path)
    install = next(s for s in got["steps"] if s["name"] == "install")
    assert install["argv"] == ["/opt/uv/bin/uv", "sync", "--locked", "--inexact"]
    assert install["cwd"].endswith("module/basalt")
    conf = next(s for s in got["steps"] if s["name"] == "cmake")
    assert "-DBASALT_PYTHON_ENV=OFF" in conf["argv"]
    from llm_launcher.installer import uv_sync_label
    assert uv_sync_label(tmp_path, SPEC) == "uv sync --locked"


def test_plan_v08_without_uv_installs_pyproject_deps_with_pip(monkeypatch, tmp_path: Path):
    """uv が無いときは package = false で -e . が使えないので dependencies を pip に直接渡す。"""
    _write_uv_project(tmp_path / "module" / "basalt")
    monkeypatch.setattr("llm_launcher.installer.find_uv", lambda: "")
    got = _plan(monkeypatch, tmp_path)
    install = next(s for s in got["steps"] if s["name"] == "install")
    assert install["argv"][1:4] == ["-m", "pip", "install"]
    assert install["argv"][-2:] == ["numpy==2.5.3", "jinja2==3.1.6"]
    assert "-e" not in install["argv"] and "-r" not in install["argv"]


def test_plan_uses_ninja_for_fresh_build_dir(monkeypatch, tmp_path: Path):
    """Ninja が在れば新規 build/ は -G Ninja (上流推奨)。既存 build/ は生成器を変えない。"""
    mod = tmp_path / "module" / "basalt"
    _write_uv_project(mod)
    monkeypatch.setattr("llm_launcher.installer.find_uv", lambda: "/opt/uv/bin/uv")

    def which(name):  # noqa: ANN001
        return f"/usr/bin/{name}" if name in ("cmake", "ninja") else None

    monkeypatch.setattr("llm_launcher.installer.find_nvcc", lambda: "/usr/local/cuda/bin/nvcc")

    async def fake(self, job, spec, steps):  # noqa: ANN001
        fake.steps = steps
    monkeypatch.setattr(InstallManager, "_run_install", fake)
    monkeypatch.setattr("llm_launcher.installer.shutil.which", which)
    mgr = _manager(tmp_path)
    asyncio.run(mgr.start_install("basalt"))
    conf = next(s for s in fake.steps if s["name"] == "cmake")["argv"]
    assert conf[:3] == ["cmake", "-G", "Ninja"]
    # 既存 build/ (CMakeCache.txt あり) は -G を付けない
    (mod / "build").mkdir()
    (mod / "build" / "CMakeCache.txt").write_text("", encoding="utf-8")
    mgr2 = InstallManager(tmp_path, JsonStore(tmp_path / "data" / "installs2.json", []))
    asyncio.run(mgr2.start_install("basalt"))
    conf2 = next(s for s in fake.steps if s["name"] == "cmake")["argv"]
    assert "-G" not in conf2


def test_plan_without_clone_starts_with_git_clone(monkeypatch, tmp_path: Path):
    got = _plan(monkeypatch, tmp_path)
    steps = got["steps"]
    assert steps[0]["name"] == "clone"
    assert steps[0]["argv"][:3] == ["git", "clone", "--depth"]
    assert steps[0]["argv"][-2:] == [SPEC["clone"],
                                     str((tmp_path / "module" / "basalt").resolve())]


def test_plan_without_cmake_is_refused(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("llm_launcher.installer.shutil.which", lambda name: None)
    got: dict = {}

    async def fake(self, job, spec, steps):  # noqa: ANN001
        got["steps"] = steps

    monkeypatch.setattr(InstallManager, "_run_install", fake)
    mgr = _manager(tmp_path)

    async def go() -> None:
        await mgr.start_install("basalt")

    from llm_launcher.installer import InstallError
    with pytest.raises(InstallError, match="cmake"):
        asyncio.run(go())


def test_plan_without_cuda_is_refused(monkeypatch, tmp_path: Path):
    """nvcc が無い環境では cmake に進む前に CUDA 13 が要ると明示して止める。"""
    monkeypatch.setattr("llm_launcher.installer.shutil.which",
                        lambda name: f"/usr/bin/{name}" if name == "cmake" else None)
    monkeypatch.setattr("llm_launcher.installer.find_nvcc", lambda: "")
    mgr = _manager(tmp_path)

    async def go() -> None:
        await mgr.start_install("basalt")

    from llm_launcher.installer import InstallError
    with pytest.raises(InstallError, match="nvcc"):
        asyncio.run(go())


def test_install_env_adds_cuda_bin_to_path(monkeypatch):
    """launcher の PATH に CUDA bin が無くても、解決した nvcc のディレクトリを足す。"""
    from llm_launcher.installer import install_env
    monkeypatch.setattr("llm_launcher.installer.find_nvcc", lambda: "/opt/cuda/bin/nvcc")
    env = install_env(environ={"PATH": "/usr/bin:/bin"})
    assert env["PATH"].split(":") == ["/usr/bin", "/bin", "/opt/cuda/bin"]


# ------------------------------------------------------------ 設定 JSON (basalt_config.json)

def _profile(**values) -> dict:
    return {"id": "p_test", "backend": "basalt", "values": values, "on": None}


def test_config_json_maps_each_section():
    prof = _profile(model="models/Q.basalt", host="0.0.0.0", port="8080", gpu="0,1",
                    gpu_mode="peer", max_running="4", vision="dynamic",
                    alias="qwen", lazy="on", max_payload_mib="64", idle_sleep="600",
                    temperature="0.1", thinking_temperature="1.0", api_key="secret")
    cfg = backends.basalt_config_for(prof, root=Path("/r"))
    assert cfg["version"] == 2
    entry = cfg["models"][0]
    # パスは config ファイル基準の相対解決になるため絶対化する
    assert entry["model"] == "/r/models/Q.basalt"
    # --gpu / --gpu-mode / --max-running / --vision / --alias は basalt の分類どおりモデル側
    # (gpu は MODEL_OPTIONS 所属。server に書くと純正パーサが拒否する)
    assert entry["gpu"] == "0,1"
    assert entry["gpu-mode"] == "peer"
    assert entry["max-running"] == 4
    assert entry["vision"] == "dynamic"
    assert entry["alias"] == "qwen"
    assert entry["idle-sleep"] == 600.0
    # --temperature も MODEL_OPTIONS 所属 = models[] に入る (float として)
    assert entry["temperature"] == 0.1
    # --thinking-temperature は serve 0.7.1 でサーバー共有の既定 (models[] に置くと
    # 「models[0].thinking-temperature: a server option」で起動失敗する)
    assert "thinking-temperature" not in entry
    # host / port / --lazy / --max-payload-mib / --thinking-temperature はサーバー共有の設定
    assert cfg["server"] == {"thinking-temperature": 1.0, "host": "0.0.0.0", "port": "8080",
                             "lazy": True, "max-payload-mib": 64}
    # api-key は config に書けない (CLI のみ)
    assert "api-key" not in json.dumps(cfg)


BASALT_VENV_PY = ROOT / "module" / "basalt" / ".venv" / "bin" / "python"


@pytest.mark.skipif(not BASALT_VENV_PY.exists(), reason="basalt の .venv が無い (純正パーサで検証できない)")
def test_generated_config_passes_basalt_own_parser(tmp_path: Path):
    """生成 basalt_config.json とインストール雛形が純正 serve/config.py のローダを通ること。
    分類の取り違え (gpu を server へ書く等) を純正パーサが弾くことを相互検証で固定する
    (2026-11-11 のコード監査で追加。gpu は models[] / engine が正)。"""
    import subprocess

    def load(doc: dict) -> subprocess.CompletedProcess:
        p = tmp_path / "basalt_config.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        code = ("import sys; sys.path.insert(0, sys.argv[1]);"
                "from serve.config import build_parser, load_config_file;"
                "load_config_file(sys.argv[2], build_parser()); print('ok')")
        return subprocess.run([str(BASALT_VENV_PY), "-c", code,
                               str(ROOT / "module" / "basalt"), str(p)],
                              capture_output=True, text=True, timeout=60)

    prof = _profile(model="models/Q.basalt", gpu="0,1", host="0.0.0.0", port="8080",
                    max_running="4", kv="int8", max_context="32768", gpu_mode="peer",
                    temperature="0.1", vision_cache_mib="2048")
    cfg = backends.basalt_config_for(prof, root=tmp_path)
    assert cfg["models"][0]["vision-cache-mib"] == 2048
    r = load(cfg)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr
    # Muse Glimmer 1.5: 1M context + nvfp4 KV + 2GPU split
    muse = _profile(model="models/Muse-Glimmer-1.5-30B-NVFP4.basalt", gpu="all",
                    gpu_mode="split", host="0.0.0.0", port="8080", max_running="4",
                    kv="nvfp4", max_context="1048576", vision="dynamic")
    muse_cfg = backends.basalt_config_for(muse, root=tmp_path)
    assert muse_cfg["models"][0]["max-context"] == 1048576
    assert muse_cfg["models"][0]["kv"] == "nvfp4"
    assert muse_cfg["models"][0]["gpu-mode"] == "split"
    r_muse = load(muse_cfg)
    assert r_muse.returncode == 0 and "ok" in r_muse.stdout, r_muse.stderr
    seed = INSTALL_SPECS["basalt"]["config_seed"]["doc"]
    r = load(seed)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr
    # 取り違え形式 (gpu が server 側) は純正パーサが拒否する = 分類が正しい証拠
    bad = json.loads(json.dumps(cfg))
    bad["server"]["gpu"] = bad["models"][0].pop("gpu")
    r = load(bad)
    assert r.returncode != 0 and "model setting" in r.stderr


@pytest.mark.skipif(not BASALT_VENV_PY.exists(), reason="basalt の .venv が無い (純正パーサで検証できない)")
def test_generated_config_never_carries_kv_pool_words(tmp_path: Path):
    """生成 JSON を純正パーサに通し、モデル引数へ --kv-pool / --no-kv-pool が一切出ないことを
    確認する。純正パーサは "kv-pool": false を --no-kv-pool に変換する
    (serve/config.py:139 の BooleanOptionalAction) が、その形は Hy4-flash /
    DeepSeek-V4.1-Flash が起動時に拒否し、1 スロットでも拒否される (arguments.cpp:274)。
    編集画面が保存した false が混ざった古いプロファイルでも生成物が無垢であることを
    実パーサで検証する (2026-12-07 の起動失敗)。"""
    import subprocess

    code = ("import sys; sys.path.insert(0, sys.argv[1]);"
            "from serve.config import build_parser, load_config_file;"
            "cf = load_config_file(sys.argv[2], build_parser());"
            "print(' '.join(w for m in cf.models"
            "                     for w in list(m.argv) + list(m.shared_words) + list(m.own_words)))")
    prof = _profile(model="models/Hy4.basalt", host="0.0.0.0", port="1919", gpu="all",
                    gpu_mode="peer", max_running="1", kv="fp8", max_context="524288",
                    vision="dynamic", kv_pool=False, slot_full_context="1")
    p = tmp_path / "basalt_config.json"
    p.write_text(json.dumps(backends.basalt_config_for(prof, root=tmp_path)), encoding="utf-8")
    r = subprocess.run([str(BASALT_VENV_PY), "-c", code,
                        str(ROOT / "module" / "basalt"), str(p)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "--kv-pool" not in r.stdout, r.stdout


    assert r.returncode == 0, r.stderr
    assert "--kv-pool" not in r.stdout, r.stdout


# ------------------------------------------------------------------ PLE 配置 (--ple-io)

def test_config_json_writes_ple_io_into_engine_section():
    """--ple-io / --stall-seconds は純エンジンフラグなので生成 JSON の engine にはいる。
    models[] だと純正パーサが "a server option" で拒否し、server だと "not a server
    option (engine flags go under \"engine\")" で拒否される (serve/config.py
    load_config_file)。Hy4-flash の長プロンプト stall 対策 (2026-12-07 実測) で
    ウィザードが ram を推奨するため、焼き込み先を固定する。"""
    prof = _profile(model="models/H.basalt", host="0.0.0.0", port="1919",
                    gpu="all", gpu_mode="peer", kv="fp8", max_context="524288",
                    vision="dynamic")
    prof["on"] = {"ple_io": True, "stall_seconds": True}
    prof["values"]["ple_io"] = "ram"
    prof["values"]["stall_seconds"] = "300"
    cfg = backends.basalt_config_for(prof, root=Path("/r"))
    assert cfg["engine"] == {"ple-io": "ram", "stall-seconds": 300}
    entry = cfg["models"][0]
    assert "ple-io" not in entry and "stall-seconds" not in entry
    # 未設定なら engine キープ自体を作らない (上流既定に任せる)
    prof2 = _profile(model="models/H.basalt", host="0.0.0.0", port="1919")
    assert "engine" not in backends.basalt_config_for(prof2, root=Path("/r"))
    # 既定 OFF: 値が入っていても on 指定がなければ書かない (編集画面の既定送信を強いない)
    prof3 = _profile(model="models/H.basalt", host="0.0.0.0", port="1919", ple_io="ram")
    prof3["on"] = {"model": True}
    assert "engine" not in backends.basalt_config_for(prof3, root=Path("/r"))


@pytest.mark.skipif(not BASALT_VENV_PY.exists(), reason="basalt の .venv が無い (純正パーサで検証できない)")
def test_generated_ple_io_reaches_engine_words(tmp_path: Path):
    """生成 JSON の engine.ple-io / engine.stall-seconds が純正パーサを経てエンジン引数へ
    届くこと (engine_flags_of の検査も通る)。Hy4-flash は --ple-io ram を受け付ける家系。"""
    import subprocess

    code = ("import sys; sys.path.insert(0, sys.argv[1]);"
            "from serve.config import build_parser, load_config_file;"
            "cf = load_config_file(sys.argv[2], build_parser());"
            "print(' '.join(w for m in cf.models"
            "               for w in list(m.shared_words) + list(m.own_words)))")
    prof = _profile(model="models/H.basalt", host="0.0.0.0", port="1919", kv="fp8",
                    gpu="all", gpu_mode="peer", vision="dynamic")
    prof["on"] = {"ple_io": True}
    prof["values"]["ple_io"] = "ram"
    p = tmp_path / "basalt_config.json"
    p.write_text(json.dumps(backends.basalt_config_for(prof, root=tmp_path)), encoding="utf-8")
    r = subprocess.run([str(BASALT_VENV_PY), "-c", code,
                        str(ROOT / "module" / "basalt"), str(p)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "--ple-io ram" in r.stdout, r.stdout


# ------------------------------------------------------------------ PLE を direct にさせない

def test_basalt_ple_table_gib_knows_only_the_packs_with_a_table():
    assert backends.basalt_ple_table_gib("/x/Hy4-flash-NVFP4.basalt") == 59
    assert backends.basalt_ple_table_gib("/x/Qwen4-35B-A3B-NVFP4.basalt") == 19
    assert backends.basalt_ple_table_gib("/x/Qwen3.8-FN-NVFP4-DQ6_K.basalt") == 48
    assert backends.basalt_ple_table_gib("/x/Qwen3.8-Flash-Next-Basalt/...") == 48
    # 表を持たない家系 / 空 / 不明
    assert backends.basalt_ple_table_gib("/x/Inkling-2-Mini.gguf") == 0
    assert backends.basalt_ple_table_gib("") == 0
    assert backends.basalt_ple_table_gib("/x/GLM-5.3-Flash.basalt") == 0


def test_ple_family_is_forced_to_ram(monkeypatch):
    """PLE 表を持つ家系は、表 + 64GiB が RAM に載る箱で --ple-io ram を強制する。

    direct は 4 KiB ランダム O_DIRECT を DirectFile 既定 256 スレッドで発行し、
    196K token のプロンプトで --stall-seconds 既定 60 秒を超えてエンジンが落ちた
    (2026-12-12 Qwen4-35B-A3B: layer 1 / 256 threads in blk_io_schedule)。
    危険な値を選べないよう、フォームの値 / ON-OFF より強制を優先する。
    """
    monkeypatch.setattr(backends, "host_available_gib", lambda: 220.0)
    b = backends.BACKENDS["basalt"]
    for model in ("/x/Hy4-flash-NVFP4.basalt",
                  "/x/Qwen4-35B-A3B-NVFP4.basalt",
                  "/x/Qwen3.8-FN-NVFP4-DQ6_K.basalt"):
        prof = {"values": {"model": model, "port": "1919", "ple_io": ""},
                "on": {"model": True, "port": True, "ple_io": False}}
        argv = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
        assert argv[argv.index("--ple-io") + 1] == "ram", model
    # 明示 direct でも ram に上書きする (蓋)
    prof = {"values": {"model": "/x/Qwen4-35B-A3B-NVFP4.basalt", "port": "1919", "ple_io": "direct"},
            "on": {"model": True, "port": True, "ple_io": True}}
    argv = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
    assert argv[argv.index("--ple-io") + 1] == "ram"
    # PLE 表を持たない家系には送らない (エンジンが --ple-io を拒否する)
    prof = {"values": {"model": "/x/Inkling-2-Mini-UD-Q8_K_XL.gguf", "port": "1919", "ple_io": ""},
            "on": {"model": True, "port": True}}
    argv = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--ple-io" not in argv
    # --config 主体でも CLI の後勝ちで同じ蓋をかける (JSON が direct でも動かさない)
    prof = {"values": {"model": "/x/Qwen4-35B-A3B-NVFP4.basalt", "config": "data/launch/basalt-x.json",
                       "port": "1919"},
            "on": {"config": True, "model": True, "port": True, "ple_io": False}}
    argv = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--config" in argv
    assert argv[argv.index("--ple-io") + 1] == "ram"


def test_ple_forced_only_when_the_table_fits_ram(monkeypatch):
    """表 + 64GiB が載らない箱では強制しない (ram は起動時の確保で落ちる)。"""
    b = backends.BACKENDS["basalt"]
    monkeypatch.setattr(backends, "host_available_gib", lambda: 100.0)   # 19+64 は載る / 59+64 は載らない
    q = {"values": {"model": "/x/Qwen4-35B-A3B-NVFP4.basalt", "port": "1919"},
         "on": {"model": True, "port": True}}
    argv = backends.render_argv(b, q, python="py", binary="/bin/basalt", root=Path("/r"))
    assert argv[argv.index("--ple-io") + 1] == "ram"
    h = {"values": {"model": "/x/Hy4-flash-NVFP4.basalt", "port": "1919"},
         "on": {"model": True, "port": True}}
    argv = backends.render_argv(b, h, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--ple-io" not in argv
    # RAM が読めない環境でも強制しない (保守側)
    monkeypatch.setattr(backends, "host_available_gib", lambda: None)
    argv = backends.render_argv(b, q, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--ple-io" not in argv


def test_config_json_forces_ple_ram(monkeypatch):
    """設定 JSON 主体でも同じ蓋: engine に ple-io=ram を焼く (フォーム値より優先)。"""
    monkeypatch.setattr(backends, "host_available_gib", lambda: 220.0)
    prof = _profile(model="models/Hy4-flash.basalt", host="0.0.0.0", port="1919")
    prof["on"] = {"model": True}
    assert backends.basalt_config_for(prof, root=Path("/r"))["engine"] == {"ple-io": "ram"}
    # 明示 direct でも ram に上書き
    prof["values"]["ple_io"] = "direct"
    prof["on"] = {"model": True, "ple_io": True}
    assert backends.basalt_config_for(prof, root=Path("/r"))["engine"] == {"ple-io": "ram"}
    # 表を持たない家系には強制して書かない (値が空なら engine 自体を作らない)
    prof = _profile(model="models/Inkling.gguf", host="0.0.0.0", port="1919")
    prof["on"] = {"model": True}
    assert "engine" not in backends.basalt_config_for(prof, root=Path("/r"))


@pytest.mark.skipif(not BASALT_VENV_PY.exists(), reason="basalt の .venv が無い (純正パーサで検証できない)")
def test_generated_json_with_thinking_temperature_loads(tmp_path: Path):
    """thinking-temperature は serve 0.7.1 でサーバー共有の既定 — models[] に置くと
    「a server option」で起動できない。生成 JSON が純正ローダを通ることを固定する
    (2026-12-12 実測: 旧実装は models[0] に書いて exit 2)。"""
    import subprocess

    code = ("import sys; sys.path.insert(0, sys.argv[1]);"
            "from serve.config import build_parser, load_config_file;"
            "cf = load_config_file(sys.argv[2], build_parser());"
            "print('SERVER', ' '.join(cf.server_argv));"
            "print('MODELS', ' '.join(w for m in cf.models for w in m.argv))")
    prof = _profile(model="models/Q.basalt", host="0.0.0.0", port="1919",
                    temperature="0.1", thinking_temperature="1.0")
    prof["on"] = {"model": True, "temperature": True, "thinking_temperature": True}
    p = tmp_path / "basalt_config.json"
    p.write_text(json.dumps(backends.basalt_config_for(prof, root=tmp_path)), encoding="utf-8")
    r = subprocess.run([str(BASALT_VENV_PY), "-c", code, str(ROOT / "module" / "basalt"), str(p)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "--thinking-temperature 1.0" in r.stdout, r.stdout
    models_line = next(l for l in r.stdout.splitlines() if l.startswith("MODELS"))
    assert "thinking-temperature" not in models_line, models_line
    assert "--temperature 0.1" in models_line, models_line


def test_config_json_honours_off_fields_and_requires_model():
    prof = _profile(model="models/Q.basalt", gpu="0", host="0.0.0.0", port="8080")
    prof["on"] = {"gpu": False}
    cfg = backends.basalt_config_for(prof, root=Path("/r"))
    assert "gpu" not in cfg["models"][0]
    with pytest.raises(ValueError, match="モデル"):
        backends.basalt_config_for(_profile(host="0.0.0.0", port="8080"), root=Path("/r"))


def test_legacy_parallel_key_maps_to_max_running():
    """v0.6 以前の parallel キーを v0.7.0 の max-running へ寄せる。
    古いプロファイル (ウィザードが parallel="4" を書いた) の値が黙って消えない。
    slot_full_context (--kv-pool の反転) は現行で項目化していないので落とす。"""
    prof = _profile(model="m.basalt", parallel="4", slot_full_context="1")
    entry = backends.basalt_config_for(prof, root=Path("/r"))["models"][0]
    assert entry["max-running"] == 4
    assert "kv-pool" not in entry           # 古い全長固定指定は上流既定 ON に戻す
    # max_running が先に在れば parallel は無視 (二重書き込みしない)
    prof2 = _profile(model="m.basalt", parallel="4", max_running="8")
    entry2 = backends.basalt_config_for(prof2, root=Path("/r"))["models"][0]
    assert entry2["max-running"] == 8


def test_kv_pool_is_never_written_to_generated_config():
    """旧 --kv-pool off はHy4-flash / DeepSeek-V4.1-Flash が起動時に拒否し、1 スロットでも
    拒否された (2026-12-07 実測)。v0.10 で --kv-pool は on|full|N の値フラグになり off は廃止。
    旧形式 (真偽値・"0"/"1"・off) が残ったプロファイルからは絶対に書かず、既定の on も書かない。"""
    for stale in (False, True, "0", "1", "on", "off", "", "true"):
        prof = {"values": {"model": "m.basalt", "kv_pool": stale}, "on": None}
        assert "kv-pool" not in backends.basalt_config_for(prof, root=Path("/r"))["models"][0]


def test_kv_pool_v010_values_are_written():
    """v0.10 の --kv-pool の値 (full / トークン数 N) は models[] に書く。不正値は保存時に止める。"""
    for good in ("full", "300k", "1M", "300000"):
        prof = {"values": {"model": "m.basalt", "kv_pool": good}, "on": None}
        assert backends.basalt_config_for(prof, root=Path("/r"))["models"][0]["kv-pool"] == good
    # 1 系列専用の家系 (Mistral 5 Nano / GLM-5.3-Flash) は --max-running も KV プールも持たない
    prof = {"values": {"model": "models/Mistral-5-Nano-Preview-MXFP4.basalt", "kv_pool": "full",
                       "max_running": "4"}, "on": None}
    entry = backends.basalt_config_for(prof, root=Path("/r"))["models"][0]
    assert "kv-pool" not in entry and "max-running" not in entry
    argv = backends.render_argv(backends.BACKENDS["basalt"], prof, python="py",
                                binary="/x/bin/basalt", root=Path("/r"))
    assert "--max-running" not in argv and "--kv-pool" not in argv


def test_gpu_auto_is_dropped_from_config():
    """gpu "auto" は v0.7.0 エンジン (parse_gpu_spec) が拒否する。JSON に書かない
    (空 = GPU 0 単独と同じ)。"""
    prof = _profile(model="m.basalt", gpu="auto")
    entry = backends.basalt_config_for(prof, root=Path("/r"))["models"][0]
    assert "gpu" not in entry


def test_gpu_mode_dropped_when_gpu_names_one_card():
    """gpu が 1 枚を指すとき gpu-mode を書かない (エンジンは 1 枚 + mode を拒否)。
    all / 空 (枚数不明) は 2 枚以上の可能性が高いのでモードを焼く。"""
    one = backends.basalt_config_for(
        _profile(model="m.basalt", gpu="0", gpu_mode="peer"), root=Path("/r"))["models"][0]
    assert "gpu-mode" not in one
    two = backends.basalt_config_for(
        _profile(model="m.basalt", gpu="0,1", gpu_mode="peer"), root=Path("/r"))["models"][0]
    assert two["gpu-mode"] == "peer"
    all_ = backends.basalt_config_for(
        _profile(model="m.basalt", gpu="all", gpu_mode="peer"), root=Path("/r"))["models"][0]
    assert all_["gpu-mode"] == "peer"


def test_wizard_save_with_gpu_mode_survives_partial_on(tmp_path: Path):
    """ウィザード保存 → 部分的な on → POST config-json で値が消えない (回帰)。
    gpu=all + gpu-mode=peer + max-running=4 が全部 models[] へ入ること。"""
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "host": "0.0.0.0", "port": "8090",
                   "max_context": "262144", "kv": "int8",
                   "gpu": "all", "gpu_mode": "peer", "max_running": "4"}}).json()
    path = Path(prof["values"]["config"])
    entry = json.loads(path.read_text())["models"][0]
    assert entry["max-context"] == 262144 and entry["kv"] == "int8"
    assert entry["gpu"] == "all" and entry["gpu-mode"] == "peer"
    assert entry["max-running"] == 4
    # 部分的な on (config/host/port/model/vision だけ) を送っても値は残る
    prof["on"] = {"config": True, "host": True, "port": True, "model": True, "vision": True}
    assert client.put(f"/api/profiles/{prof['id']}", json=prof).status_code == 200
    assert client.post(f"/api/profiles/{prof['id']}/config-json").status_code == 201
    entry = json.loads(path.read_text())["models"][0]
    assert entry["max-context"] == 262144 and entry["kv"] == "int8"
    assert entry["gpu"] == "all" and entry["gpu-mode"] == "peer"
    assert entry["max-running"] == 4


def test_api_creates_config_json_with_the_profile(tmp_path: Path):
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    r = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "models/Q.basalt", "gpu": "0",
                   "host": "127.0.0.1", "port": "8091"}})
    assert r.status_code == 201, r.text
    prof = r.json()
    cfg_path = Path(prof["values"]["config"])
    assert prof["on"]["config"] is True and cfg_path.is_file()
    assert cfg_path.parent == tmp_path / "data" / "launch"
    doc = json.loads(cfg_path.read_text("utf-8"))
    assert doc["models"][0]["model"].endswith("models/Q.basalt")
    assert doc["models"][0]["gpu"] == "0"

    got = client.get(f"/api/profiles/{prof['id']}/config-json").json()
    assert got["exists"] is True and got["config"]["version"] == 2

    # 値を変えて再作成 → ファイルが追従する
    prof["values"]["port"] = "8092"
    assert client.put(f"/api/profiles/{prof['id']}", json=prof).status_code == 200
    assert client.post(f"/api/profiles/{prof['id']}/config-json").status_code == 201
    doc = json.loads(cfg_path.read_text("utf-8"))
    assert doc["server"]["port"] == "8092"


def test_api_refuses_config_json_without_model(tmp_path: Path):
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    prof = client.post("/api/profiles", json={
        "name": "mock", "backend": "basalt", "values": {"port": "8090"}}).json()
    assert not prof["values"].get("config")          # 自動生成はされない
    r = client.post(f"/api/profiles/{prof['id']}/config-json")
    assert r.status_code == 400 and "モデル" in r.json()["detail"]


def test_install_seeds_basalt_config_template(tmp_path: Path):
    from llm_launcher.installer import seed_basalt_config

    mod = tmp_path / "basalt"
    mod.mkdir()
    note = seed_basalt_config(mod, INSTALL_SPECS["basalt"])
    assert note and "basalt_config.json" in note
    doc = json.loads((mod / "basalt_config.json").read_text("utf-8"))
    assert doc["version"] == 2 and doc["models"][0]["model"].endswith(".basalt")
    # ユーザーが編集した既存ファイルは上書きしない
    (mod / "basalt_config.json").write_text('{"version": 2, "models": [{"model": "x"}]}')
    assert seed_basalt_config(mod, INSTALL_SPECS["basalt"]) is None
    assert json.loads((mod / "basalt_config.json").read_text())["models"][0]["model"] == "x"


def test_config_mode_drops_model_entry_flags():
    """--config があるときは models / engine は JSON が正 (--model などを二重に送らない)。"""
    b = backends.BACKENDS["basalt"]
    profile = {"values": {"model": "models/Q.basalt", "config": "/c.json", "gpu": "0,1",
                          "parallel": "4", "host": "127.0.0.1", "port": "8090"},
               "on": None}
    argv = backends.render_argv(b, profile, python="py", binary="/bin/basalt", root=Path("/r"))
    assert ["--config", "/c.json"] == argv[argv.index("--config"):argv.index("--config") + 2]
    for flag in ("--model", "--gpu", "--parallel"):
        assert flag not in argv
    assert argv[argv.index("--port") + 1] == "8090"


def test_supported_model_list_for_setup_wizard():
    """セットアップ ② / 初回ウィザードの対応モデル一覧 (docs 表は使わず公式 repo を明示)。"""
    models = backends.supported_models(ROOT, backends.BACKENDS["basalt"])
    repos = [m["repo_id"] for m in models]
    assert repos[:3] == [
        "jesdga/Qwen3.8-Flash-Next-Basalt",
        "jesdga/DeepSeek-V4.1-Flash-1017-Basalt",
        "jesdga/Qwen4-35B-A3B-Basalt"]
    # Basalt 本体が 0.4〜0.6 で追加したモデルも一覧に出る (GLM-5.3-Flash は公開 pack が無く
    # convert 経由なので一覧外 = 手入力 / ファイル絞り込みで選ぶ)
    assert "jesdga/Qwen3.8-27B-Basalt" in repos
    assert "jesdga/Qwen3.6-35B-A3B-Basalt" in repos
    assert "jesdga/Hy4-flash-Basalt" in repos
    assert "jesdga/Inkling-2-Mini-Basalt" in repos
    assert "florian862-art/ERNIE-5.5-Flash-Preview-Basalt" in repos
    assert repos.count("jesdga/Gemma-4-Basalt") == 3   # 26B A4B / 31B / 12B
    assert all(m["name"] for m in models)
    # repo 全体 (Qwen は 1 TB / 57 files) を落とさないよう既定 pack を include で指定する
    assert models[0]["include"] == ["Qwen3.8-FN-NVFP4-DQ6_K.basalt"]
    assert models[1]["include"] == ["DeepSeek-V4.1-Flash-1017-UD-IQ1_M.basalt"]
    by_repo = {}
    for m in models:
        by_repo.setdefault(m["repo_id"], []).extend(m["include"])
    assert by_repo["jesdga/Qwen4-35B-A3B-Basalt"] == ["Qwen4-35B-A3B-NVFP4.basalt"]
    assert by_repo["jesdga/Qwen3.8-27B-Basalt"] == ["Qwen3.8-27B-QUASAR-NVFP4.basalt"]
    assert by_repo["jesdga/Qwen3.6-35B-A3B-Basalt"] == ["Qwen3.6-35B-A3B-NVFP4.basalt"]
    assert by_repo["jesdga/Hy4-flash-Basalt"] == ["Hy4-flash-NVFP4.basalt"]
    assert by_repo["jesdga/Inkling-2-Mini-Basalt"] == ["Inkling-2-Mini-NVFP4-MX8.basalt"]
    assert by_repo["florian862-art/ERNIE-5.5-Flash-Preview-Basalt"] == [
        "ERNIE-5.5-Flash-Preview-MXFP4.basalt"]
    assert by_repo["jesdga/Gemma-4-Basalt"] == [
        "Gemma-4-26B-A4B-it-NVFP4-F8.basalt",
        "Gemma-4-31B-it-NVFP4-F8.basalt",
        "Gemma-4-12B-it-F8.basalt"]


def test_context_and_kv_flow_into_config_not_argv():
    """コンテキスト長 / KV 形式はエンジン設定なので JSON の models[] に書く。"""
    b = backends.BACKENDS["basalt"]
    assert {"max_context", "kv"} <= {f["key"] for f in b["fields"]}
    prof = {"values": {"model": "m.basalt", "max_context": "32768", "kv": "int8",
                       "max_running": "2", "gpu": "0", "gpu_mode": "peer",
                       "host": "127.0.0.1", "port": "8080"}, "on": None}
    entry = backends.basalt_config_for(prof, root=Path("/r"))["models"][0]
    assert entry["max-context"] == 32768
    assert entry["kv"] == "int8"
    assert entry["max-running"] == 2
    # config モードでは CLI にモデル項目を送らない (engine flags need --model で落ちるため)
    prof["values"]["config"] = "/c.json"
    argv = backends.render_argv(b, prof, python="p", binary="/bin/basalt", root=Path("/r"))
    for flag in ("--model", "--max-context", "--kv", "--max-running", "--gpu",
                 "--gpu-mode", "--vision"):
        assert flag not in argv


def test_profile_update_regenerates_generated_config(tmp_path: Path):
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "host": "127.0.0.1", "port": "8090",
                   "max_running": "1"}}).json()
    path = Path(prof["values"]["config"])
    assert json.loads(path.read_text())["models"][0]["max-running"] == 1
    # 保存するだけで JSON が追従する (ボタンを押し直さなくてよい)
    prof["values"].update({"max_context": "32768", "kv": "int8", "max_running": "4"})
    assert client.put(f"/api/profiles/{prof['id']}", json=prof).status_code == 200
    entry = json.loads(path.read_text())["models"][0]
    assert entry["max-context"] == 32768 and entry["kv"] == "int8" and entry["max-running"] == 4


def test_calibration_is_not_offered_for_basalt(tmp_path: Path):
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod
    from llm_launcher.calibrate import CAL_BACKENDS

    assert "basalt" not in CAL_BACKENDS
    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt", "values": {"model": "m.basalt"}}).json()
    r = client.post("/api/calibrations", json={"profile_id": prof["id"]})
    assert r.status_code == 400 and "キャリブレーション" in r.json()["detail"]


def test_duplicated_profile_gets_its_own_config(tmp_path: Path):
    """複製 (POST で values ごとコピー) しても生成 JSON は共有しない。"""
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    src = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "max_context": "32768", "max_running": "2",
                   "host": "127.0.0.1", "port": "8090"}}).json()
    dup = client.post("/api/profiles", json={**src, "name": src["name"] + " のコピー"}).json()
    assert dup["id"] != src["id"]
    assert dup["values"]["config"] != src["values"]["config"]
    assert Path(dup["values"]["config"]).is_file()
    # 片方の変更がもう片方の JSON へ漏れない
    dup["values"]["max_running"] = "8"
    assert client.put(f"/api/profiles/{dup['id']}", json=dup).status_code == 200
    assert json.loads(Path(src["values"]["config"]).read_text())["models"][0]["max-running"] == 2
    assert json.loads(Path(dup["values"]["config"]).read_text())["models"][0]["max-running"] == 8


# ------------------------------------------------------------ 見落とし修正の回帰

def test_basalt_is_strata_family_for_stop_drain():
    """basalt もエンジン子プロセス (basalt --serve) が arena をピン留めする。
    stop の解放待ち / start のメモリガード (STRATA_ENGINE_BACKENDS) に含まれること。"""
    from llm_launcher import process

    assert "basalt" in process.STRATA_ENGINE_BACKENDS
    assert "basalt" in process._STRATA_ENGINE_EXES


def test_hf_cache_scan_recognizes_basalt_packs(tmp_path: Path):
    """.basalt pack はファイル一覧 (basalt) に出すこと。これが無いと basalt の
    「ダウンロード済みのモデルを使う」や編集画面の HF ピッカーから消える。
    一方 has_weights (汎用重み) には含めない — 含めると FreeToken 等
    他バックエンドの一覧に basalt pack が漏れてしまう (2026-11-11 報告)。"""
    from llm_launcher.app import scan_hf_cache

    repo = tmp_path / "models--jesdga--Qwen3.8-Flash-Next-Basalt"
    snap = repo / "snapshots" / "abc123"
    snap.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("abc123")
    (snap / "Qwen3.8-FN-NVFP4-DQ6_K.basalt").write_bytes(b"x" * ((1 << 20) + 1))
    (snap / "README.md").write_text("docs")
    m = next(x for x in scan_hf_cache(tmp_path)["models"]
             if x["repo_id"] == "jesdga/Qwen3.8-Flash-Next-Basalt")
    assert m["has_weights"] is False
    assert [f["name"] for f in m["basalt"]] == ["Qwen3.8-FN-NVFP4-DQ6_K.basalt"]
    # 汎用重みが同居する repo は従来どおり has_weights (DIR 指定で他バックエンドも使える)
    (snap / "model.safetensors").write_bytes(b"x" * ((1 << 20) + 1))
    m2 = next(x for x in scan_hf_cache(tmp_path)["models"]
              if x["repo_id"] == "jesdga/Qwen3.8-Flash-Next-Basalt")
    assert m2["has_weights"] is True


@pytestmark_table
def test_gen_fields_only_basalt_is_lazy():
    """--only basalt は basalt ジェネレータだけ走る (浅い checkout の vllm 等で落ちない)。"""
    from llm_launcher.gen_fields import build

    tables = build(ROOT, {"basalt"})
    assert set(tables) == {"basalt"} and tables["basalt"]["--port"]["type"] == "int"


def test_profile_delete_removes_generated_config(tmp_path: Path):
    """削除したプロファイルの生成 JSON が data/launch に残らないこと。"""
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "host": "127.0.0.1", "port": "8090"}}).json()
    path = Path(prof["values"]["config"])
    assert path.is_file()
    assert client.delete(f"/api/profiles/{prof['id']}").status_code == 200
    assert not path.exists()


def test_generated_config_defaults_vision_dynamic():
    """basalt 本体の既定は vision=off (= 画像拒否) なので、生成 JSON は dynamic を焼く。
    ユーザーが明示的に off / cpu を選んだときはそれを尊重する。"""
    base = {"model": "m.basalt", "host": "0.0.0.0", "port": "1919"}
    entry = backends.basalt_config_for({"values": base, "on": None}, root=Path("/r"))["models"][0]
    assert entry["vision"] == "dynamic"
    entry = backends.basalt_config_for({"values": {**base, "vision": "off"}, "on": None},
                                       root=Path("/r"))["models"][0]
    assert entry["vision"] == "off"
    entry = backends.basalt_config_for({"values": {**base, "vision": "1"}, "on": None},
                                       root=Path("/r"))["models"][0]
    assert entry["vision"] == "1"


# ------------------------------------------------- JSON 主体モード (2026-12-07 報告)
# 「編集でパラメーターを json 化しても意味がない / JSON を直すと保存で元に戻る /
#  保存するとコンテキスト長が 8192 になる / セットアップで作成しても起動できない」


def _client(tmp_path: Path):
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    return TestClient(app_mod.create_app(tmp_path))


def test_put_config_json_backfills_and_survives_later_save(tmp_path: Path):
    """JSON を直接保存 → values へ逆写し → その後のフォーム「保存」で手編集が戻らない。"""
    client = _client(tmp_path)
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "host": "0.0.0.0", "port": "1919",
                   "max_context": "32768", "kv": "int8"}}).json()
    doc = {"version": 2, "models": [{"model": "m.basalt", "max-context": 131072,
                                     "kv": "k8v4", "ple-io": "ram"}]}
    r = client.put(f"/api/profiles/{prof['id']}/config-json",
                   json={"text": json.dumps(doc)})
    assert r.status_code == 200, r.text
    body = r.json()
    # JSON 側の値が values へ逆写しされ、on も ON 扱いになる (フォームが古い値で起動し直す事故を防ぐ)
    assert body["synced"] and "max_context" in body["synced"] and "kv" in body["synced"]
    assert body["values"]["max_context"] == "131072" and body["values"]["kv"] == "k8v4"
    assert body["on"]["max_context"] is True and body["on"]["config"] is True
    # values.config は生成物へ繋がり、host/port はフォーム値のまま (JSON の 0.0.0.0 で上書きしない)
    saved = client.get("/api/profiles").json()
    p = next(x for x in saved if x["id"] == prof["id"])
    assert p["values"]["config"] == str(tmp_path / "data/launch" / f"basalt-{prof['id']}.json")
    assert p["values"]["host"] == "0.0.0.0" and p["values"]["port"] == "1919"
    # 手編集の印: この後フォームを保存しても自動再生成されず、JSON の 131072 が残る
    p["values"]["max_context"] = "8192"
    assert client.put(f"/api/profiles/{p['id']}", json=p).status_code == 200
    assert json.loads(Path(p["values"]["config"]).read_text())["models"][0]["max-context"] == 131072
    # 明示的な「フォーム値で作り直す」では再生成される (印が落ちる)
    assert client.post(f"/api/profiles/{p['id']}/config-json").status_code == 201
    assert json.loads(Path(p["values"]["config"]).read_text())["models"][0]["max-context"] == 8192


def test_put_config_json_rejects_bad_doc(tmp_path: Path):
    client = _client(tmp_path)
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "port": "1919"}}).json()
    url = f"/api/profiles/{prof['id']}/config-json"
    assert client.put(url, json={"text": "{"}).status_code == 400
    assert client.put(url, json={"text": '{"version": 1, "models": []}'}).status_code == 400
    assert client.put(url, json={"text": '{"version": 2, "models": [{}]}'}).status_code == 400
    assert client.put(url, json={}).status_code == 400


def test_get_config_json_follows_linked_file(tmp_path: Path):
    """values.config が指すファイルを読む — 手書き JSON (data/launch 外) でも表示が実体に追従する。"""
    client = _client(tmp_path)
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "port": "1919"}}).json()
    mine = tmp_path / "hand.json"
    mine.write_text(json.dumps({"version": 2, "models": [{"model": "m.basalt"}]}))
    p = client.get("/api/profiles").json()
    p = next(x for x in p if x["id"] == prof["id"])
    p["values"]["config"] = str(mine)
    client.put(f"/api/profiles/{prof['id']}", json=p)
    r = client.get(f"/api/profiles/{prof['id']}/config-json").json()
    assert r["exists"] is True and r["path"] == str(mine)
    assert r["config"]["models"][0]["model"] == "m.basalt"


def test_unlinked_basalt_profile_sends_engine_keys_on_the_cli():
    """on.config=false (解除) は --config を外して CLI フラグ主体に戻す。

    --ple-io / --stall-seconds は serve の argparse には無いが、serve は未知の CLI 語を
    そのままエンジンへ渡す (serve/config.py split_engine_extras)。ここで黙って捨てると
    PLE 配置がエンジン既定 (direct) に戻り、長プロンプトが SSD 待ちで stall する
    (2026-12-12 Qwen4-35B-A3B: layer 1 / 60 s / 256 threads in blk_io_schedule)。
    """
    b = backends.BACKENDS["basalt"]
    prof = {"values": {"model": "m.basalt", "port": "8090", "max_context": "32768",
                       "kv": "int8", "ple_io": "ram", "stall_seconds": "120",
                       "config": "data/launch/basalt-p.json"},
            "on": {"config": False, "port": True, "model": True, "max_context": True,
                   "kv": True, "ple_io": True, "stall_seconds": True}}
    argv = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--config" not in argv
    assert "--max-context" in argv and "--kv" in argv
    # 値がそのまま 1 語ずつ続く (serve は --flag VALUE の形でエンジンへ渡す)
    assert argv[argv.index("--ple-io") + 1] == "ram"
    assert argv[argv.index("--stall-seconds") + 1] == "120"
    # on で OFF のものは送らない (既定の送信 ON/OFF は従来どおり)
    prof["on"]["ple_io"] = False
    argv_off = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--ple-io" not in argv_off and "--stall-seconds" in argv_off
    # モデルの無い mock プロファイルには送らない (serve: "engine flags need --model")
    prof["on"]["ple_io"] = True
    prof["values"]["model"] = ""
    argv_mock = backends.render_argv(b, prof, python="py", binary="/bin/basalt", root=Path("/r"))
    assert "--ple-io" not in argv_mock and "--stall-seconds" not in argv_mock


@pytest.mark.skipif(not BASALT_VENV_PY.exists(), reason="basalt の .venv が無い (純正パーサで検証できない)")
def test_engine_flags_on_cli_reach_engine_words():
    """--config 無しでも --ple-io / --stall-seconds が serve 経由でエンジン引数になる。

    serve/config.py の parse_settings は未知の CLI 語を split_engine_extras で
    engine words にする (2026-12-12 実測: cli_words → ['--ple-io','ram',...])。
    """
    import subprocess

    code = ("import sys; sys.path.insert(0, sys.argv[1]);"
            "from serve.config import build_parser, parse_settings;"
            "a, argv, fw, cw = parse_settings(build_parser(), sys.argv[2:]);"
            "print(' '.join(cw))")
    r = subprocess.run([str(BASALT_VENV_PY), "-c", code, str(ROOT / "module" / "basalt"),
                        "--model", "m.basalt", "--ple-io", "ram", "--stall-seconds", "120"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "--ple-io ram --stall-seconds 120" in r.stdout, r.stdout


def test_partial_on_keeps_context_on_profile_save(tmp_path: Path):
    """on 辞書に無いが値が入った項目は送信対象として生成する — on 欠落で
    max-context が抜け、エンジン既定 8192 に化ける事故の回帰 (2026-12-07 報告:
    編集を保存するとコンテキスト長が 8192 になってしまう)。"""
    client = _client(tmp_path)
    prof = client.post("/api/profiles", json={
        "name": "B", "backend": "basalt",
        "values": {"model": "m.basalt", "port": "1919", "max_context": "131072"}}).json()
    path = Path(prof["values"]["config"])
    assert json.loads(path.read_text())["models"][0]["max-context"] == 131072
    # on を送っても max_context を載せない (改版前の on 辞書相当) で保存し直す
    prof["on"] = {"model": True, "config": True, "port": True}
    prof["values"]["max_context"] = "262144"
    assert client.put(f"/api/profiles/{prof['id']}", json=prof).status_code == 200
    assert json.loads(path.read_text())["models"][0]["max-context"] == 262144


def test_host_available_gib_is_gib_not_kib():
    """MemAvailable は kB。1024 倍の取り違え (kB を GiB として返す) を検出する —
    過大評価すると RAM の足りない箱でも ram を強制してしまう。"""
    v = backends.host_available_gib()
    if v is None:
        pytest.skip("MemAvailable が読めない環境")
    assert 0 < v < 100_000
