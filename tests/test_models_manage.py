"""全バックエンド横断のモデル管理 (/api/models) のテスト。

棚卸し (HF キャッシュ / model_data / Strata-data / Maya-data) が 1 つに束ねられること、
各エントリの「読めるバックエンド / 参照プロファイル / 稼働中」判定、そして削除ガード
(稼働中 409 / 参照あり force / 置き場ルート外拒否) を検証する。
起動 config JSON (strata-*.json / maya-*.json) はプロファイル側の設定なので
棚卸しエントリにしない (削除ガードの参照解決にだけ使う)。
ネットワークは使わない (HF キャッシュは tmp へ向ける)。
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from llm_launcher import models as mm
from llm_launcher import rbac
from llm_launcher.app import scan_data_models, scan_hf_cache  # 再エクスポート互換

from test_auth_users import Client, auth_on, fast_kdf, make_app, setup_admin  # noqa: F401
from test_roles import add_user, inject_session, login


@pytest.fixture(autouse=True)
def _isolated_stores(monkeypatch, tmp_path):
    """実機の HF キャッシュ / Freetoken-data を見ない (棚卸しは tmp だけで完結)。"""
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.delenv("FREETOKEN_DATA_DIR", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    yield


def _hf_repo(base: Path, repo: str, files: dict[str, int]) -> Path:
    snap = base / f"models--{repo.replace('/', '--')}" / "snapshots" / "abc123"
    snap.mkdir(parents=True)
    for fname, size in files.items():
        (snap / fname).write_bytes(b"x" * size)
    return snap


def _data_model(root: Path, name: str, files: dict[str, int]) -> Path:
    d = root / "data" / "Freetoken-data" / "models" / name
    d.mkdir(parents=True)
    for fname, size in files.items():
        (d / fname).write_bytes(b"x" * size)
    return d


def _strata_config(root: Path, name: str, pack: Path, model_name: str = "") -> Path:
    mod = root / "module" / "strata"
    mod.mkdir(parents=True, exist_ok=True)
    p = mod / f"strata-{name}.json"
    p.write_text(json.dumps({
        "exe": "/bin/true", "args": ["--pack", str(pack)],
        "model_name": model_name or name, "parallel": 4}), "utf-8")
    return p


# ------------------------------------------------------------------ スキャナ互換


def test_scanners_still_exported_from_app_and_carry_size(tmp_path):
    snap = _hf_repo(tmp_path / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    m = scan_hf_cache(tmp_path / "hub")["models"][0]
    assert m["repo_id"] == "org/Mini" and m["has_weights"]
    assert m["size_bytes"] >= 2 << 20 and m["mtime"] > 0
    data = _data_model(tmp_path, "org--Data", {"model.safetensors": 2 << 20})
    d = scan_data_models(data.parent)[0]
    assert d["size_bytes"] >= 2 << 20 and d["source"] == "data"
    assert snap.is_dir()


# ------------------------------------------------------------------ 棚卸し


def test_inventory_covers_all_storage_kinds(tmp_path):
    root = tmp_path
    _hf_repo(root / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    _hf_repo(root / "hub", "org/GGUF", {"m.gguf": 2 << 20})
    _hf_repo(root / "hub", "jesdga/Qwen3.8-Flash-Next-Basalt",
             {"Qwen3.8-FN-NVFP4-DQ6_K.basalt": 2 << 20})
    _data_model(root, "org--Data", {"model.safetensors": 2 << 20})
    pack = root / "data" / "Strata-data" / "packs" / "testpack"
    pack.mkdir(parents=True)
    (pack / "w.gguf").write_bytes(b"x" * (2 << 20))
    cfg = _strata_config(root, "test", pack, model_name="test-model")
    maya_weights = root / "data" / "Maya-data" / "models" / "ds4"
    maya_weights.mkdir(parents=True)
    (maya_weights / "w.safetensors").write_bytes(b"x" * (2 << 20))
    maya_mod = root / "module" / "maya"
    maya_mod.mkdir(parents=True, exist_ok=True)
    (maya_mod / "maya-ds4.json").write_text(json.dumps({
        "exe": "/bin/true", "args": ["--model", str(maya_weights / "w.safetensors")],
        "model_name": "ds4"}), "utf-8")

    inv = mm.build_inventory(root, [], [])
    by_id = {m["id"]: m for m in inv["models"]}

    # 「読める形式」と「モデル対応」は別。backends は各バックエンドの対応モデル表
    # (docs/models.md / 静的 model_list) への掲載が唯一の根拠で、形式からは導かない。
    # このテストの tmp 置き場にはどのバックエンドの catalog も在らないので、repo
    # エントリの backends は空 (vLLM / SGLang / llama.cpp / Strata / Maya は catalog
    # を持たない)。formats (GGUF / safetensors 等) は形式情報として残る。
    mini = by_id["cache:org/Mini"]
    assert mini["kind"] == "repo" and mini["size_bytes"] >= 2 << 20
    assert mini["backends"] == []
    assert "safetensors 等" in mini["formats"]

    gguf = by_id["cache:org/GGUF"]
    assert gguf["backends"] == []
    assert "GGUF" in gguf["formats"]

    bas = by_id["cache:jesdga/Qwen3.8-Flash-Next-Basalt"]
    assert bas["backends"] == ["basalt", "llm-server"] and not bas["has_weights"]

    data = next(m for m in inv["models"] if m["source"] == "data")
    assert data["repo_id"] == "org/Data" and data["owner"] == "freetoken-fork"

    scfg = by_id.get(f"cfg:{cfg}")
    assert scfg is None                        # config JSON はプロファイル側 = 棚卸しに出ない
    assert not any(m["kind"] == "config" for m in inv["models"])
    assert not any(m["source"] in ("strata", "maya") for m in inv["models"])

    spack = by_id[f"strata-data:{pack}"]
    assert spack["affected_configs"] == ["strata-test.json"]

    assert f"cfg:{maya_mod / 'maya-ds4.json'}" not in by_id
    assert f"maya-data:{maya_weights}" in by_id

    # 対応モデル表: basalt の静的 model_list は取得済み判定が立つ
    bas_cat = next(b for b in inv["backends"] if b["id"] == "basalt")
    ent = next(s for s in bas_cat["supported"]
               if s["repo_id"] == "jesdga/Qwen3.8-Flash-Next-Basalt")
    assert ent["downloaded"] is True and ent["entry_id"] == bas["id"]
    # 全 10 バックエンドが並ぶ (vLLM / SGLang / llama.cpp / FreeToken系 / Strata系 / Maya / Basalt / llm-server)
    assert len(inv["backends"]) == 10
    assert {b["id"] for b in inv["backends"]} == {
        "vllm", "sglang", "llamacpp", "freetoken", "freetoken-fork",
        "strata", "strata-fork", "maya", "basalt", "llm-server"}


def test_inventory_used_by_and_running(tmp_path):
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    prof = {"id": "p1", "name": "Mini サーバー", "backend": "vllm",
            "values": {"model": str(snap)}}
    inv = mm.build_inventory(root, [prof], [])
    m = inv["models"][0]
    assert m["used_by"] == [{"id": "p1", "name": "Mini サーバー", "backend": "vllm"}]
    assert m["running"] is False
    sess = {"id": "s1", "profile_id": "p1", "status": "running", "argv": []}
    inv = mm.build_inventory(root, [prof], [sess])
    assert inv["models"][0]["running"] is True


def test_inventory_used_by_scoped_to_referenced_quant(tmp_path):
    """量子化サブフォルダ別 GGUF repo (unsloth 等) の参照は量子化単位 (2026-12-06 報告)。

    1 repo に全量子化 (UD-Q4_K_M / UD-Q8_K_XL) が入っていても、プロファイルが
    参照するのは「その量子化のファイル」だけ。UI は量子化カードで各 GGUF グループの
    g.used_by を使うため、参照プロファイルをそのグループにだけ付记する
    (repo 全体の used_by は削除ガード用に repo 単位で残る)。"""
    root = tmp_path
    snap = root / "hub" / "models--unsloth--Mini-GGUF" / "snapshots" / "abc123"
    snap.mkdir(parents=True)
    for rel, size in {
        "UD-Q4_K_M/Mini-UD-Q4_K_M-00001-of-00002.gguf": 2 << 20,
        "UD-Q4_K_M/Mini-UD-Q4_K_M-00002-of-00002.gguf": 3 << 20,
        "UD-Q8_K_XL/Mini-UD-Q8_K_XL-00001-of-00002.gguf": 4 << 20,
        "UD-Q8_K_XL/Mini-UD-Q8_K_XL-00002-of-00002.gguf": 5 << 20}.items():
        d = snap / rel.split("/")[0]
        d.mkdir(exist_ok=True)
        (d / rel.split("/")[1]).write_bytes(b"x" * size)
    # 参照は UD-Q8_K_XL の 1 ファイルだけ (split 兄弟はエントリが兄弟をたどる)
    prof = {"id": "p1", "name": "Q8 サーバー", "backend": "freetoken-fork",
            "values": {"model": str(snap / "UD-Q8_K_XL" / "Mini-UD-Q8_K_XL-00001-of-00002.gguf")}}
    inv = mm.build_inventory(root, [prof], [])
    m = next(x for x in inv["models"] if x["repo_id"] == "unsloth/Mini-GGUF")
    # 参照プロファイルは UD-Q8_K_XL グループにだけ付记される
    by_name = {g["name"]: g for g in m["gguf"]}
    q8 = next(g for n, g in by_name.items() if "Q8_K_XL" in n)
    q4 = next(g for n, g in by_name.items() if "Q4_K_M" in n)
    assert [u["id"] for u in q8["used_by"]] == ["p1"]
    assert q4["used_by"] == []
    # repo 全体の used_by は削除ガード用に repo 単位で残る (snap 配下を参照)
    assert [u["id"] for u in m["used_by"]] == ["p1"]
    assert m["running"] is False
    # 参照プロファイルが実際に起動していれば、repo 削除ガード (running) は効く
    sess = {"id": "s1", "profile_id": "p1", "status": "running", "argv": []}
    inv2 = mm.build_inventory(root, [prof], [sess])
    m2 = next(x for x in inv2["models"] if x["repo_id"] == "unsloth/Mini-GGUF")
    assert m2["running"] is True


def test_inventory_detects_lora_delta(tmp_path):
    """LoRA / デルタパックは量子化形式 (BF16) でなくデルタとして表示する (2026-12-06 報告)。

    Qwen4-35B-A3B-Loop (0.1 GB) のようにベースモデルの一部分だけを変えるデルタは
    safetensors の __metadata__ (r_lora / r_mix / *_loop_*) で判定し、エントリの
    delta として出す。UI はこれを「LoRA デルタ」/「Loop デルタ」として表示する。"""
    root = tmp_path
    d = _data_model(root, "org--Mini-Loop", {"w.safetensors": 2 << 20})
    # 実物と同じ形の safetensors ヘッダ (8 バイト LE u64 + JSON) を書く
    import struct
    hdr = json.dumps({"__metadata__": {"format": "strata_dual_coda_loop_v1",
                                       "r_lora": "128", "r_mix": "56",
                                       "source_model": "org/Mini"}}).encode()
    (d / "w.safetensors").write_bytes(struct.pack("<Q", len(hdr)) + hdr + b"\x00" * 16)
    inv = mm.build_inventory(root, [], [])
    m = next(x for x in inv["models"] if x["repo_id"] == "org/Mini-Loop")
    assert m["delta"] == {"kind": "lora", "format": "strata_dual_coda_loop_v1",
                          "source_model": "org/Mini"}
    # 通常の重みのみ (メタデータ無し) は delta None
    d2 = _data_model(root, "org--Plain", {"w.safetensors": 2 << 20})
    inv2 = mm.build_inventory(root, [], [])
    m2 = next(x for x in inv2["models"] if x["repo_id"] == "org/Plain")
    assert m2["delta"] is None


def test_inventory_used_by_via_launch_json_and_config(tmp_path):
    root = tmp_path
    data = _data_model(root, "org--Data", {"model.safetensors": 2 << 20})
    # freetoken 系: 起動 JSON の --model-path 経由
    launch = root / "data" / "launch" / "ft.json"
    launch.parent.mkdir(parents=True)
    launch.write_text(json.dumps({"argv": ["-m", "freetoken", "--model-path", str(data)]}), "utf-8")
    prof = {"id": "p1", "name": "FT", "backend": "freetoken-fork",
            "values": {"config": str(launch)}}
    # strata: config JSON の --pack 経由
    pack = root / "data" / "Strata-data" / "packs" / "pk"
    pack.mkdir(parents=True)
    (pack / "w.gguf").write_bytes(b"x" * (2 << 20))
    cfg = _strata_config(root, "pk", pack)
    prof2 = {"id": "p2", "name": "ST", "backend": "strata", "values": {"config": str(cfg)}}
    inv = mm.build_inventory(root, [prof, prof2], [])
    by_id = {m["id"]: m for m in inv["models"]}
    assert [u["id"] for u in by_id[f"data:{data}"]["used_by"]] == ["p1"]
    # config JSON 自体はエントリにならないが、config 経由の参照は重み側に立つ
    assert f"cfg:{cfg}" not in by_id
    assert [u["id"] for u in by_id[f"strata-data:{pack}"]["used_by"]] == ["p2"]


def test_inventory_catalog_downloaded_from_docs_table(tmp_path):
    root = tmp_path
    docs = root / "module" / "fork" / "freetoken" / "docs"
    docs.mkdir(parents=True)
    (docs / "models.md").write_text(
        "| モデル | リンク |\n| --- | --- |\n"
        "| Mini | [org/Mini](https://huggingface.co/org/Mini) |\n", "utf-8")
    _data_model(root, "org--Mini", {"model.safetensors": 2 << 20})
    inv = mm.build_inventory(root, [], [])
    ft = next(b for b in inv["backends"] if b["id"] == "freetoken-fork")
    ent = next(s for s in ft["supported"] if s["repo_id"] == "org/Mini")
    assert ent["downloaded"] is True
    # 掲載 repo は形に関係なくそのバックエンドの互換リストに入る
    m = next(x for x in inv["models"] if x["repo_id"] == "org/Mini")
    assert "freetoken-fork" in m["backends"]


def test_backends_are_catalog_membership_not_format(tmp_path):
    """「読める形式」と「モデル対応」は別 (2026-12-05 指摘)。

    Qwen4-35B-A3B は model_type qwen4_moe で、vLLM / SGLang / llama.cpp の
    registry には qwen4exp しか無く、公式 FreeToken の known-good 表にも無い —
    つまり safetensors を読めるからといって vLLM / SGLang / 公式 FreeToken が
    「対応する」わけではない。backends は各バックエンドの対応モデル表 (clone 内
    docs/models.md / 静的 model_list) への掲載が唯一の根拠で、形式からは導かない。
    """
    root = tmp_path
    # freetoken-fork の known-good 表にだけ Qwen4-35B-A3B を掲載する
    docs = root / "module" / "fork" / "freetoken" / "docs"
    docs.mkdir(parents=True)
    (docs / "models.md").write_text(
        "| Model | HF checkpoints |\n| --- | --- |\n"
        "| Qwen4-35B-A3B | [Qwen/Qwen4-35B-A3B]"
        "(https://huggingface.co/Qwen/Qwen4-35B-A3B) |\n", "utf-8")
    # HF キャッシュには qwen4_moe の safetensors repo を置く (vLLM 等が「読める」形)
    snap = _hf_repo(root / "hub", "Qwen/Qwen4-35B-A3B", {"model.safetensors": 2 << 20})
    (snap / "config.json").write_text(json.dumps(
        {"model_type": "qwen4_moe",
         "architectures": ["Qwen4MoeForConditionalGeneration"]}), "utf-8")
    inv = mm.build_inventory(root, [], [])
    m = next(x for x in inv["models"] if x["repo_id"] == "Qwen/Qwen4-35B-A3B")
    # 掲載されている freetoken-fork だけ立つ。読める形式の vLLM / SGLang / 公式
    # FreeToken / llama.cpp / Strata は catalog に無いので立たない (formats は残る)。
    assert m["backends"] == ["freetoken-fork"]
    assert "safetensors 等" in m["formats"]


def test_inventory_ernie_siblings_and_flashindexer_subfolder(tmp_path):
    """ERNIE-5.5-Flash-Preview: known-good 表の 1 行に本家と -FP8 兄弟が並ぶ。
    Freetoken-data へダウンロードした本家は棚卸し + 対応モデル表の取得済みになり、
    未取得の -FP8 は別の DL 対象として残る。checkpoint 同梱の flashindexer/
    サブフォルダ (FlashIndexer ゲート) はモデル単位を分割しない。"""
    root = tmp_path
    docs = root / "module" / "fork" / "freetoken" / "docs"
    docs.mkdir(parents=True)
    (docs / "models.md").write_text(
        "| Model | HF checkpoints |\n|---|---|\n"
        "| ERNIE-5.5-Flash-Preview | [baidu/ERNIE-5.5-Flash-Preview]"
        "(https://huggingface.co/baidu/ERNIE-5.5-Flash-Preview) "
        "([-FP8](https://huggingface.co/baidu/ERNIE-5.5-Flash-Preview-FP8)) |\n", "utf-8")
    d = _data_model(root, "baidu--ERNIE-5.5-Flash-Preview",
                    {"model.safetensors": 2 << 20, "config.json": 512})
    (d / "flashindexer").mkdir()
    (d / "flashindexer" / "gates.safetensors").write_bytes(b"x" * (2 << 20))
    inv = mm.build_inventory(root, [], [])
    ents = [m for m in inv["models"] if m["repo_id"].startswith("baidu/ERNIE")]
    assert len(ents) == 1                       # flashindexer/ は別モデルにならない
    ent = ents[0]
    assert ent["repo_id"] == "baidu/ERNIE-5.5-Flash-Preview"
    assert ent["source"] == "data" and ent["owner"] == "freetoken-fork"
    assert ent["has_weights"] and "freetoken-fork" in ent["backends"]
    ft = next(b for b in inv["backends"] if b["id"] == "freetoken-fork")
    rows = {s["repo_id"]: s for s in ft["supported"]}
    assert rows["baidu/ERNIE-5.5-Flash-Preview"]["downloaded"] is True
    assert rows["baidu/ERNIE-5.5-Flash-Preview"]["entry_id"] == ent["id"]
    assert rows["baidu/ERNIE-5.5-Flash-Preview-FP8"]["downloaded"] is False


# ------------------------------------------------------------------ 削除ガード


def test_delete_unknown_id_is_404(tmp_path):
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(tmp_path, "cache:../../etc/passwd", force=True,
                        profiles=[], sessions=[])
    assert e.value.status == 404


def test_delete_cache_repo_frees_space(tmp_path):
    root = tmp_path
    _hf_repo(root / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    repo_dir = root / "hub" / "models--org--Mini"
    out = mm.delete_entry(root, "cache:org/Mini", force=False, profiles=[], sessions=[])
    assert out["ok"] and out["freed_bytes"] >= 2 << 20
    assert not repo_dir.exists()
    assert (root / "hub").is_dir()          # 置き場ルート自体は消えない


def test_delete_profile_guard_and_force(tmp_path):
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    prof = {"id": "p1", "name": "P", "backend": "vllm", "values": {"model": str(snap)}}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, "cache:org/Mini", force=False, profiles=[prof], sessions=[])
    assert e.value.status == 409 and "force" in e.value.message
    out = mm.delete_entry(root, "cache:org/Mini", force=True, profiles=[prof], sessions=[])
    assert out["ok"] and not snap.exists()


def test_delete_running_guard_beats_force(tmp_path):
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    prof = {"id": "p1", "name": "P", "backend": "vllm", "values": {"model": str(snap)}}
    sess = {"id": "s1", "profile_id": "p1", "status": "running", "argv": []}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, "cache:org/Mini", force=True, profiles=[prof], sessions=[sess])
    assert e.value.status == 409 and snap.exists()
    # argv が直接モデルパスを指す場合も同じ (プロファイル参照が無くても)
    sess2 = {"id": "s2", "profile_id": "other", "status": "running",
             "argv": ["python", "-m", "vllm", str(snap)]}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, "cache:org/Mini", force=True, profiles=[], sessions=[sess2])
    assert e.value.status == 409


def test_delete_busy_download_dir_is_409(tmp_path):
    root = tmp_path
    _hf_repo(root / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    busy = str(root / "hub" / "models--org--Mini")
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, "cache:org/Mini", force=True, profiles=[], sessions=[],
                        busy_dirs=[busy])
    assert e.value.status == 409


def test_config_json_is_not_managed_by_models_api(tmp_path):
    """config JSON はプロファイル側の設定: 棚卸しに出ず、モデル API からも削除できない。
    重みの削除ガードは config 経由のプロファイル参照を引き続き守る。"""
    root = tmp_path
    pack = root / "data" / "Strata-data" / "packs" / "pk"
    pack.mkdir(parents=True)
    (pack / "w.gguf").write_bytes(b"x" * (2 << 20))
    cfg = _strata_config(root, "pk", pack)
    inv = mm.build_inventory(root, [], [])
    assert f"cfg:{cfg}" not in {m["id"] for m in inv["models"]}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, f"cfg:{cfg}", force=True, profiles=[], sessions=[])
    assert e.value.status == 404 and cfg.exists()
    # 重みディレクトリの削除は参照 config のプロファイルを守る
    prof = {"id": "p2", "name": "ST", "backend": "strata", "values": {"config": str(cfg)}}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, f"strata-data:{pack}", force=False, profiles=[prof], sessions=[])
    assert e.value.status == 409
    out = mm.delete_entry(root, f"strata-data:{pack}", force=True, profiles=[prof], sessions=[])
    assert out["ok"] and not pack.exists()
    assert cfg.exists()                        # config はプロファイル管理側のまま残る


def test_delete_never_touches_storage_roots(tmp_path):
    # 置き場ルートそのものを指す細工は棚卸しに現れない (エントリは必ずその配下)
    roots = mm.allowed_delete_roots(tmp_path)
    assert (tmp_path / "hub").resolve() in roots
    assert (tmp_path / "data" / "Maya-data").resolve() in roots
    # config JSON の置き場 (module 直下) は削除を許さない = プロファイル側
    assert (tmp_path / "module" / "strata").resolve() not in roots
    assert (tmp_path / "module" / "maya").resolve() not in roots
    for r in roots:
        assert r != tmp_path.resolve()      # root 自体は許可ルートに含まれない


# ------------------------------------------------- GGUF 量子化単位の削除


def test_delete_single_quant_keeps_other_quants(tmp_path):
    """GGUF repo は全量子化が 1 repo に入るため、量子化単位で消せる。
    選択した量子化だけ消え、他量子化とエントリ自体は残る。"""
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {"M-Q4.gguf": 4 << 20, "M-Q8.gguf": 8 << 20})
    ent = next(m for m in mm.build_inventory(root, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    out = mm.delete_entry(root, ent["id"], force=False, profiles=[], sessions=[],
                          file="M-Q4.gguf")
    assert out["ok"] and out["freed_bytes"] >= 4 << 20
    assert not (snap / "M-Q4.gguf").exists()
    assert (snap / "M-Q8.gguf").exists()
    # エントリは残り、gguf 一覧からも消えている
    inv = mm.build_inventory(root, [], [])
    ent2 = next(m for m in inv["models"] if m["repo_id"] == "org/Mini")
    assert [g["name"] for g in ent2["gguf"]] == ["M-Q8.gguf"]


def test_delete_single_quant_removes_split_siblings(tmp_path):
    """分割 GGUF は選択ファイルの兄弟 (全パーツ) をまとめて消す。"""
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {
        "Q4-00001-of-00002.gguf": 2 << 20, "Q4-00002-of-00002.gguf": 3 << 20,
        "Q8.gguf": 8 << 20})
    ent = next(m for m in mm.build_inventory(root, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    out = mm.delete_entry(root, ent["id"], force=False, profiles=[], sessions=[],
                          file="Q4-00001-of-00002.gguf")
    assert out["ok"] and out["freed_bytes"] >= 5 << 20
    assert not (snap / "Q4-00001-of-00002.gguf").exists()
    assert not (snap / "Q4-00002-of-00002.gguf").exists()   # 兄弟も消える
    assert (snap / "Q8.gguf").exists()


def test_delete_single_quant_unknown_file_is_404(tmp_path):
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {"M-Q4.gguf": 4 << 20})
    ent = next(m for m in mm.build_inventory(root, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, ent["id"], force=False, profiles=[], sessions=[],
                        file="NOPE.gguf")
    assert e.value.status == 404
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, ent["id"], force=False, profiles=[], sessions=[], file="  ")
    assert e.value.status == 400
    assert (snap / "M-Q4.gguf").exists()


def test_delete_single_quant_hf_cache_prunes_blob(tmp_path):
    """HF キャッシュ (snapshots = blobs への symlink) の量子化削除では
    孤立した blob も掃除して実際に容量を解放する。残り snapshot の blob は残す。"""
    root = tmp_path
    repo = root / "hub" / "models--org--Mini"
    (repo / "blobs").mkdir(parents=True)
    (repo / "snapshots" / "abc123").mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("abc123")
    b4 = repo / "blobs" / "aaaabbbb"
    b8 = repo / "blobs" / "ccccdddd"
    b4.write_bytes(b"x" * (4 << 20))
    b8.write_bytes(b"x" * (8 << 20))
    snap = repo / "snapshots" / "abc123"
    (snap / "M-Q4.gguf").symlink_to(b4)
    (snap / "M-Q8.gguf").symlink_to(b8)
    ent = next(m for m in mm.build_inventory(root, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    out = mm.delete_entry(root, ent["id"], force=False, profiles=[], sessions=[],
                          file="M-Q4.gguf")
    assert out["ok"] and out["freed_bytes"] >= 4 << 20
    assert not b4.exists()                                   # 孤立 blob は消える
    assert (snap / "M-Q8.gguf").exists() and b8.exists()     # 残り量子化は無傷
    assert not (snap / "M-Q4.gguf").exists()                 # symlink も外れる


def _shared_blob_repo(hub: Path, repo: str, files: dict[str, Path]) -> None:
    """HF 2.x の symlink 列を作る: snapshots/<rev>/file → repo/blobs/<hash> →
    hub/blobs/<xx>/<hash> (実体)。共有 blob は repo 外。"""
    rd = hub / f"models--{repo.replace('/', '--')}"
    (rd / "blobs").mkdir(parents=True)
    snap = rd / "snapshots" / "abc123"
    snap.mkdir(parents=True)
    for fname, blob in files.items():
        local = rd / "blobs" / blob.name
        if not local.exists():
            local.symlink_to(os.path.relpath(blob, local.parent))
        (snap / fname).symlink_to(os.path.relpath(local, snap))


def _shared_blob(hub: Path, tag: str, size: int) -> Path:
    d = hub / "blobs" / tag[:2]
    d.mkdir(parents=True, exist_ok=True)
    p = d / tag
    p.write_bytes(b"x" * size)
    return p


def test_delete_hf_repo_removes_shared_blobs_but_keeps_others(tmp_path):
    """モデルを消したのに容量が減らない問題: HF 2.x の共有 blob 実体は repo 外。
    repo 全体削除で snapshot の symlink が消えても実体は残るので、参照切れだけ
    掃除する。他 repo が同じ blob を共有していれば残す (2026-12-07 実測 201GiB)。"""
    hub = tmp_path / "hub"
    shared = _shared_blob(hub, "aa" + "1" * 62, 4 << 20)
    other_blob = _shared_blob(hub, "bb" + "2" * 62, 8 << 20)
    orphan = _shared_blob(hub, "cc" + "3" * 62, 16 << 20)
    _shared_blob_repo(hub, "org/Mini", {"M.bin": shared})
    _shared_blob_repo(hub, "org/Other", {"M.bin": other_blob})
    ent = next(m for m in mm.build_inventory(tmp_path, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    out = mm.delete_entry(tmp_path, ent["id"], force=False, profiles=[], sessions=[])
    assert out["ok"] and out["freed_bytes"] >= 4 << 20
    assert not shared.exists()                 # 消した repo の実体は解放される
    assert other_blob.exists()                 # 他 repo が共有する blob は残す
    # 既存の孤立 blob (消したモデルの残骸等) も同じ削除の一部として掃除される
    assert out["pruned_bytes"] >= 16 << 20
    assert not orphan.exists()
    # 残った repo のモデルは無傷 (symlink も実体も)
    assert (hub / "models--org--Other" / "snapshots" / "abc123" / "M.bin").is_symlink()


def test_delete_single_quant_shared_blob_frees_real_file_once(tmp_path):
    """HF 2.x の量子化単位削除でも共有 blob 実体が消える (repo 内 blob は symlink
    なのでリンクを外すだけでは容量が減らなかった)。freed は実体の 1 回分だけ。"""
    hub = tmp_path / "hub"
    q4 = _shared_blob(hub, "aa" + "8" * 62, 4 << 20)
    q8 = _shared_blob(hub, "bb" + "9" * 62, 8 << 20)
    _shared_blob_repo(hub, "org/Mini", {"M-Q4.gguf": q4, "M-Q8.gguf": q8})
    ent = next(m for m in mm.build_inventory(tmp_path, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    out = mm.delete_entry(tmp_path, ent["id"], force=False, profiles=[], sessions=[],
                          file="M-Q4.gguf")
    assert out["ok"] and not q4.exists() and q8.exists()
    assert 4 << 20 <= out["freed_bytes"] < 6 << 20   # 二重計上しない


def test_prune_orphans_keeps_shared_and_incomplete_blobs(tmp_path):
    """孤立 blob の一括掃除: 残っている snapshot が指す blob / プロファイル直参照 /
    ダウンロード途中の .incomplete は消さない。"""
    hub = tmp_path / "hub"
    live = _shared_blob(hub, "aa" + "4" * 62, 2 << 20)
    prof_blob = _shared_blob(hub, "bb" + "5" * 62, 3 << 20)
    orphan = _shared_blob(hub, "cc" + "6" * 62, 5 << 20)
    incomplete = hub / "blobs" / "dd" / ("dd" + "7" * 62 + ".incomplete")
    incomplete.parent.mkdir(parents=True, exist_ok=True)
    incomplete.write_bytes(b"x" * (6 << 20))
    _shared_blob_repo(hub, "org/Mini", {"M.bin": live})
    prof = {"id": "p1", "name": "P", "backend": "basalt",
            "values": {"model": str(orphan)}}   # 孤立に見えるがプロファイル直参照
    # 直参照で守るのは prof_blob に変える (orphan は消えることを確認するため)
    prof["values"]["model"] = str(prof_blob)
    out = mm.prune_orphan_hf_blobs(tmp_path, [prof])
    assert out["freed_bytes"] >= 5 << 20
    assert live.exists() and prof_blob.exists() and incomplete.exists()
    assert not orphan.exists()


def test_delete_single_quant_unsloth_gguf_file_alias(tmp_path, monkeypatch):
    """unsloth 形式 (.gguf_file 実体 + .gguf symlink) は両方まとめて消す。"""
    monkeypatch.setenv("FREETOKEN_DATA_DIR", str(tmp_path / "data" / "Freetoken-data"))
    root = tmp_path
    d = root / "data" / "Freetoken-data" / "models" / "org--GGUF"
    d.mkdir(parents=True)
    (d / "M-Q6.gguf_file").write_bytes(b"x" * (6 << 20))
    (d / "M-Q4.gguf").write_bytes(b"x" * (4 << 20))
    ent = next(m for m in mm.build_inventory(root, [], [])["models"]
               if m["repo_id"] == "org/GGUF")
    out = mm.delete_entry(root, ent["id"], force=False, profiles=[], sessions=[],
                          file="M-Q6.gguf")     # 一覧は .gguf 形 (symlink 準備済み)
    assert out["ok"]
    assert not (d / "M-Q6.gguf_file").exists()
    assert not (d / "M-Q6.gguf").exists()      # symlink も消える
    assert (d / "M-Q4.gguf").exists()


def test_delete_single_quant_guards_apply(tmp_path):
    """量子化削除でも稼働中 409 / 参照あり force ガードは効く。"""
    root = tmp_path
    snap = _hf_repo(root / "hub", "org/Mini", {"M-Q4.gguf": 4 << 20, "M-Q8.gguf": 8 << 20})
    ent = next(m for m in mm.build_inventory(root, [], [])["models"]
               if m["repo_id"] == "org/Mini")
    prof = {"id": "p1", "name": "P", "backend": "vllm", "values": {"model": str(snap)}}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, ent["id"], force=False, profiles=[prof], sessions=[],
                        file="M-Q4.gguf")
    assert e.value.status == 409 and "force" in e.value.message
    sess = {"id": "s1", "profile_id": "p1", "status": "running", "argv": []}
    with pytest.raises(mm.ModelError) as e:
        mm.delete_entry(root, ent["id"], force=True, profiles=[prof], sessions=[sess],
                        file="M-Q4.gguf")
    assert e.value.status == 409
    assert (snap / "M-Q4.gguf").exists()


# ------------------------------------------------------------------ API / 権限


def test_api_models_inventory_and_delete(tmp_path):
    app = make_app(tmp_path)
    _hf_repo(tmp_path / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    c = Client(app)

    async def go() -> None:
        st, inv = await c.get("/api/models")
        assert st == 200
        m = next(x for x in inv["models"] if x["repo_id"] == "org/Mini")
        # backends は catalog 掲載でのみ立つ (tmp 置き場は catalog 無し = 空)。
        # エントリ存在と容量が見えればよいので formats / size を見る。
        assert m["size_bytes"] > 0 and m["formats"]
        # 参照プロファイル付き → force 無しは 409、force ありで削除
        st, p = await c.post("/api/profiles", {"name": "Mini", "backend": "vllm",
                                               "values": {"model": m["path"]}})
        assert st == 201
        st, r = await c.request("DELETE", "/api/models", {"id": m["id"]})
        assert st == 409 and "force" in r["detail"]
        st, r = await c.request("DELETE", "/api/models", {"id": m["id"], "force": True})
        assert st == 200 and r["ok"] and r["freed_bytes"] > 0
        st, inv = await c.get("/api/models")
        assert not any(x["repo_id"] == "org/Mini" for x in inv["models"])
        st, r = await c.request("DELETE", "/api/models", {"id": m["id"]})
        assert st == 404
    asyncio.run(go())


def test_api_models_delete_single_quant(tmp_path):
    """DELETE /api/models に file を渡すと GGUF 量子化単位で削除できる。"""
    app = make_app(tmp_path)
    snap = _hf_repo(tmp_path / "hub", "org/Mini",
                    {"M-Q4.gguf": 4 << 20, "M-Q8.gguf": 8 << 20})
    c = Client(app)

    async def go() -> None:
        st, inv = await c.get("/api/models")
        m = next(x for x in inv["models"] if x["repo_id"] == "org/Mini")
        assert [g["name"] for g in m["gguf"]] == ["M-Q4.gguf", "M-Q8.gguf"]
        # 未知の file は 404
        st, r = await c.request("DELETE", "/api/models",
                                {"id": m["id"], "file": "NOPE.gguf"})
        assert st == 404
        # 量子化単位で削除 → Q4 だけ消える
        st, r = await c.request("DELETE", "/api/models",
                                {"id": m["id"], "file": "M-Q4.gguf"})
        assert st == 200 and r["ok"] and r["freed_bytes"] >= 4 << 20
        assert not (snap / "M-Q4.gguf").exists()
        assert (snap / "M-Q8.gguf").exists()
        st, inv = await c.get("/api/models")
        m2 = next(x for x in inv["models"] if x["repo_id"] == "org/Mini")
        assert [g["name"] for g in m2["gguf"]] == ["M-Q8.gguf"]
    asyncio.run(go())


def test_api_models_running_session_blocks_delete(tmp_path):
    app = make_app(tmp_path)
    snap = _hf_repo(tmp_path / "hub", "org/Mini", {"model.safetensors": 2 << 20})
    c = Client(app)

    async def go() -> None:
        st, p = await c.post("/api/profiles", {"name": "Mini", "backend": "vllm",
                                               "values": {"model": str(snap)}})
        assert st == 201
        inject_session(app, p, "s1", "running")
        st, inv = await c.get("/api/models")
        m = next(x for x in inv["models"] if x["repo_id"] == "org/Mini")
        assert m["running"] is True
        st, r = await c.request("DELETE", "/api/models", {"id": m["id"], "force": True})
        assert st == 409 and snap.exists()
    asyncio.run(go())


def test_api_models_requires_install_cap(tmp_path, auth_on, fast_kdf):
    app = make_app(tmp_path)
    admin = Client(app)

    async def go() -> None:
        await setup_admin(admin)
        await add_user(admin, "hana", "maintainer")
        hana = await login(app, "hana")
        st, r = await hana.get("/api/models")
        assert st == 403 and r["code"] == "forbidden"
        st, r = await hana.request("DELETE", "/api/models", {"id": "cache:x"})
        assert st == 403
        st, r = await hana.request("POST", "/api/models/prune-orphans", {})
        assert st == 403
        st, _ = await admin.get("/api/models")
        assert st == 200
        # install を開示するとメンテナーも使える
        st, _ = await admin.put("/api/roles/maintainer", {"perms": {"install": True}})
        assert st == 200
        st, _ = await hana.get("/api/models")
        assert st == 200
    asyncio.run(go())


def test_rbac_maps_models_to_install():
    assert rbac.required_cap("GET", "/api/models") == "install"
    assert rbac.required_cap("DELETE", "/api/models") == "install"
    assert rbac.required_cap("POST", "/api/models/prune-orphans") == "install"
    # モデル管理の DL フォームが GGUF 量子化選択に使うファイル一覧 API は
    # install または profiles.edit のどちらを持つロールでも通る
    cap = rbac.required_cap("GET", "/api/hf-repo-files")
    assert cap == "install|profiles.edit"
    assert rbac.can("maintainer", cap, {"install": True, "profiles.edit": False})
    assert rbac.can("maintainer", cap, {"install": False, "profiles.edit": True})
    assert not rbac.can("maintainer", cap, {"install": False, "profiles.edit": False})


# ------------------------------------------------------------------ UI 配線


def _frontend_src() -> str:
    base = Path(__file__).resolve().parents[1] / "src" / "llm_launcher" / "static"
    parts = [(base / "index.html").read_text(encoding="utf-8")]
    parts += [p.read_text(encoding="utf-8") for p in sorted((base / "js").rglob("*.js"))]
    return "\n".join(parts)


def test_frontend_models_tab_wiring():
    src = _frontend_src()
    assert 'data-tab="models" id="mi-models"' in src
    assert '<script src="/static/js/views/models.js"></script>' in src
    assert '"users","playground","bench","coding","calibrate","setup","models"]' in src
    assert 'models: "install"' in src                       # TAB_CAP
    assert '["#mi-models", "install"]' in src               # メニュー開示
    assert 'if (S.tab === "models") renderModels();' in src


def test_frontend_models_escapes_and_confirms():
    src = _frontend_src()
    # モデル名 / パスは esc を通す (エンジン / repo 由来の文字列)。
    # タイトルは量子化ラベル (家系名を剥がす) だが、title 属性にはフル名を残す。
    assert 'title="${esc(m.name)}">${esc(qLabel)}</b>' in src
    assert 'title="${esc(m.path)}">${esc(shortPath(m.path))}' in src
    # 削除は確認ダイアログ + 参照プロファイルには force
    assert "const force = (m.used_by || []).length > 0;" in src
    assert 'body: {id, force}' in src
    assert "if (m.running) return toast(" in src


def test_frontend_models_gguf_quant_picker():
    """DL フォームに GGUF 量子化選択 (ファイル一覧 fetch → 量子化 → allow_patterns)。
    削除側も量子化単位 (mmDeleteFile → body に file)。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    # DL 前の量子化選択: repo 入力でファイル一覧を引き、選択パスだけ allow_patterns
    assert 'id="mm-dl-gguf"' in js
    assert "mmFetchRepoFiles" in js
    assert 'api(`/api/hf-repo-files?repo_id=${encodeURIComponent(repo)}`)' in js
    assert "mmRepoFiles.groups[parseInt" in js
    assert "pats = [...g.paths];" in js
    # 削除側: 量子化単位 (file) とエントリ全体の 2 経路
    assert "async function mmDeleteFile(id, file)" in js
    assert "body: {id, force, file}" in js
    assert "量子化単位で削除" in js


def test_download_form_catalog_greys_downloaded():
    """モデル管理のダウンロードフォームのモデル選択も取得済みは選択不可
    (GGUF をファイルで読むバックエンド = freetoken 系 / llama.cpp は例外 —
    test_download_form_gguf_repo_stays_selectable 参照)。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    assert "mmGgufSelectable(bid, s)" in js
    assert "(取得済み — 下のモデル一覧から利用できます)" in js


def test_download_form_gguf_repo_stays_selectable():
    """GGUF repo は 1 repo に全量子化が入るため「取得済み」でも選べる。
    一部量子化しか未取得でも repo 全体が取得済み扱いになり、他の量子化を
    選べない (量子化選択ダイアログが出ない) 事故への対策 (2026-12-05 報告:
    Qwen4-35B-A3B GGUF の量子化一覧が出ない)。判定は repo 単位 — GGUF を
    ファイルで読むバックエンドの取得済み GGUF repo だけ対象で、safetensors のみの
    NVFP4 等は従来どおり取得済み = 選択不可。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    # GGUF repo 判定 (entry_id のエントリに gguf があるか) と選択可否ヘルパ
    assert "const mmGgufRepo = (bid, s) =>" in js
    assert "const mmGgufSelectable = (bid, s) => mmGgufRepo(bid, s) || !(s && s.downloaded);" in js
    # dropdown: 選択不可は取得済みの非 GGUF のみ (GGUF repo は disabled を付けない)
    assert "const sel = mmGgufSelectable(bid, s);" in js
    assert '${sel ? "" : " disabled"}' in js
    # 取得済み GGUF は「追加の量子化 / 再開も可」と案内
    assert "(取得済み — 追加の量子化 / 再開も可)" in js
    # 一覧カードも取得済み GGUF に「追加 DL」ボタンを残す
    assert "追加 DL" in js


def test_download_form_catalog_label_distinguishes_quantizations():
    """1 つの家系名 (name) に量子化違いの別 repo が並ぶため、dropdown は
    バックエンド → モデル名 → 量子化の 3 階層 (家系を optgroup、量子化ラベルを
    option に添える) にする (2026-12-06 報告: 47 件の平坦な一覧が gちゃごちゃ)。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    # モデル名 (家系) → 量子化の 2 階層セレクト + repo id 直接入力
    assert "function mmDlGroupModels(supported)" in js
    assert "const mmDlFamily = s =>" in js
    assert "const mmDlQuantLabel = s =>" in js
    assert 'id="mm-dl-model"' in js
    assert 'id="mm-dl-quant"' in js
    assert "function mmDlModelPick()" in js
    assert "function mmDlQuantPick()" in js


def test_frontend_models_bank_sidecar_merged():
    """bank sidecar (<model>-ftw-banks*) は独立エントリにせず、元モデルのカードに
    併記し・削除確認でも明示する (2026-12-05 報告の二重表示 / 誤削除対策)。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    assert "const banks = (m.banks || []).map(b =>" in js
    assert "エキスパート bank (FTW)" in js
    assert "${affected}${note}${bankNote}${sharedNote}${packsNote}${quantDel}${detail}" in js
    # 削除確認ダイアログでも bank が一緒に消えることを告げる
    assert "も一緒に削除されます" in js


def test_frontend_models_grouped_by_family():
    """同じモデルが置き場 / 形式ごとに別カードへ分かれていたため、モデル名 (家系) を
    1 つの大枠とし、その中に配置 (safetensors / GGUF / Strata pack / 置き場違い) を
    並べる (2026-12-05 報告)。グループ化と家系キーの正規化を検証する。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    # 家系キーの正規化 (org / 量子化 / 形式サフィックスを剥がす)
    assert "const MM_FAMILY_SUFFIX_RE =" in js
    assert "const mmBaseName = e =>" in js
    assert "const mmFamilyKey = e => mmBaseName(e).toLowerCase();" in js
    # 家系ごとにグループ化し、1 家系 = 1 カード (大枠) + 配置行
    assert "function mmGroups(models)" in js
    assert "function mmGroupCard(entries)" in js
    assert "function mmEntryRow(m)" in js
    # 一覧は家系カードを描画する (mmCard は廃止)
    assert "groups.map(mmGroupCard)" in js
    assert "list.map(mmCard)" not in js
    # 家系カードは容量合計と配置数を出す
    assert "配置" in js
    # フィルタの数えも家系単位
    assert "const famCnt = pred => mmGroups(ms.filter(pred)).length;" in js


def test_frontend_models_nested_hierarchy():
    """3 階層 (家系 → バックエンド → 量子化) の並びと、親レベル選択 (ソートでどれを
    親にするか) を検証する (2026-12-05 報告: qwen4-35b-a3b → バックエンド名 →
    量子化名。モデル名は宣言済みなのでバックエンド / 量子化のタイトルには出さない。
    作者は枠内の詳細へ)。"""
    import llm_launcher

    js = (Path(llm_launcher.__file__).parent / "static" / "js" / "views" / "models.js").read_text("utf-8")
    # 3 レベルのキー生成 (家系 / バックエンド / 量子化)
    assert "const mmBackendKey = e =>" in js
    assert "const mmQuantKey = e =>" in js
    assert "const mmAuthor = e =>" in js
    # バックエンドは置き場 (フォルダ) 名ではなく対応バックエンドのタグ
    # (2026-12-05 報告: 「データフォルダ」は正しくなくタグに置き換え)
    assert "const mmPrimaryBackend = e =>" in js
    assert "const MM_BACKEND_PREF =" in js
    assert "const mmBackendLabel = e =>" in js
    # 親レベル選択 (S.mm.parent) と localStorage 永続化
    assert "const MM_PARENT_LEVELS =" in js
    assert "const mmLoadParent =" in js
    assert "const mmSaveParent =" in js
    assert "id=\"mm-parent\"" in js
    assert "S.mm.parent=this.value;mmSaveParent();renderModels()" in js
    # 親レベルごとのグループ化 (mmTree) と小カード (mmSubCards)
    assert "function mmTree(models)" in js
    assert "function mmSubCards(entries, childLevel)" in js
    assert "const groups = mmTree(list);" in js
    # 作者 / repo id はタイトルでなく枠内の詳細へ
    assert "詳細 (作者 / リポジトリ ID / 名前)" in js
    assert "作者 / org" in js
    # 量子化タイトルは量子化形式 (GGUF でなく UD-Q4_K_XL / NVFP4 / BF16 等)
    assert "const mmQuantFormat = e =>" in js
    assert "const mmQuantLabel = e => mmQuantFormat(e);" in js
    # LoRA / デルタパックは量子化形式 (BF16) でなくデルタとして表示 (2026-12-06 報告)
    assert "e.delta" in js
    assert "LoRA デルタ" in js
    assert "Loop デルタ" in js
    # 1 repo に全量子化が入る GGUF エントリは量子化形式ごとに分割
    assert "function mmSplitQuants(models)" in js
    assert "const MM_QUANT_SPLIT_RE =" in js
    # 量子化カードの参照プロファイルは各 GGUF グループの g.used_by を使う
    # (2026-12-06 報告: repo 全体の used_by をそのまま使うと全量子化に出る)
    assert "g.used_by" in js
    assert "_quantParts: gs" in js
    # 置き場フィルタのチップはサーバーの dirs (source キー付き) から実在の
    # 置き場名 (Freetoken-data 等) を出す (2026-12-06 報告: 「データフォルダ」
    # 一般是称でなく実在名)
    assert "const dirLabel = s =>" in js
    assert "x.source === s" in js


def test_inventory_merges_ftw_bank_sidecar(tmp_path):
    """FreeToken (fork) の置き場で .locks / blobs / CACHEDIR.TAG が「モデル」として
    出ず、bank sidecar は元モデルの banks に合流して容量も実体込みで数える。"""
    root = tmp_path
    mr = root / "data" / "Freetoken-data" / "models"
    model = _data_model(root, "org--Mini", {"model.safetensors": 2 << 20})
    # hf 2.x の内部 (.locks / blobs) と目印
    (mr / ".locks" / "org--Mini").mkdir(parents=True)
    (mr / ".locks" / "org--Mini" / "abc.lock").write_bytes(b"")
    (mr / "blobs" / "ab").mkdir(parents=True)
    (mr / "blobs" / "ab" / "deadbeef").write_bytes(b"x" * (2 << 20))
    (mr / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc59", "utf-8")
    # エンjin の bank sidecar (TP1)
    bank = mr / "org--Mini-ftw-banks"
    bank.mkdir()
    (bank / "freetoken-00000.ftw").write_bytes(b"y" * (3 << 20))
    (bank / "freetoken_weight.json").write_text(json.dumps({
        "format": "freetoken_weight", "source_model_path": str(model),
        "total_bytes": 3 << 20, "tp": [0, 1]}), "utf-8")

    inv = mm.build_inventory(root, [], [])
    data = [m for m in inv["models"] if m["source"] == "data"]
    # .locks / blobs / CACHEDIR.TAG はモデルに出ない
    assert not any("locks" in m["path"] or "blobs" in m["path"]
                   or "CACHEDIR" in m["path"] for m in data)
    mini = next(m for m in data if m["repo_id"] == "org/Mini")
    assert mini["name"] == "org/Mini"
    # bank は独立エントリでなく元モデルの banks に合流、容量は実体込み
    assert len(mini["banks"]) == 1
    assert mini["banks"][0]["name"] == "org--Mini-ftw-banks"
    assert mini["banks"][0]["tp"] == [0, 1]
    assert mini["size_bytes"] >= (2 << 20) + (3 << 20)
    assert "FTW expert banks" in mini["formats"]
    # 削除対象に bank のパスも含まれる
    assert str(bank) in mini["paths"]
    # 一覧に bank 名が「モデル」として混入しない
    assert not any("ftw-banks" in m["repo_id"] for m in data)


def test_inventory_merges_qwen4_family_and_pack(tmp_path):
    """Qwen4-35B-A3B の置き場 (strata_control/qwen4_family.py の規約):
    models/<family> が家系フォルダ (共通ファイル + 量子化ごとの shard1 / trunk view)、
    packs/<family>-<quant> が量子化ごとの pack。同じモデルの別側面なので家系 1 エントリに
    まとめ、pack は strata_packs として併記、共通ファイル (PLE / mmproj / expert-profile /
    mtp-rt) は shared として区分し、家系の削除と一緒に消える (2026-12-05 報告:
    qwen4-35b-a3b と qwen4-35b-a3b-ud-q4_k_xl が別モデルに分かれていた)。"""
    root = tmp_path
    fam = root / "data" / "Strata-data" / "models" / "qwen4-35b-a3b"
    fam.mkdir(parents=True)
    # 家系フォルダ: shard1 (量子化ごと) / shard2 = PLE (共通) / mmproj (共通) /
    # trunk40 (量子化ごと) / expert-profile (共通) / mtp-rt (共通)
    (fam / "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf").write_bytes(b"x" * (2 << 20))
    (fam / "Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf").write_bytes(b"x" * (2 << 20))
    (fam / "mmproj-BF16.gguf").write_bytes(b"x" * (2 << 20))
    (fam / "trunk40.gguf").write_bytes(b"x" * (2 << 20))
    (fam / "expert-profile-40x256.bin").write_bytes(b"x" * (2 << 20))
    mtp = fam / "mtp-rt"
    mtp.mkdir()
    (mtp / "dense.bin").write_bytes(b"x" * (2 << 20))
    # 量子化ごとの pack
    pack = root / "data" / "Strata-data" / "packs" / "qwen4-35b-a3b-ud-q4_k_xl"
    pack.mkdir(parents=True)
    (pack / "dense.bin").write_bytes(b"x" * (2 << 20))

    inv = mm.build_inventory(root, [], [])
    strata = [m for m in inv["models"] if m["source"] == "strata-data"]
    # 家系 1 エントリにまとまり、pack は独立エントリとして出ない
    assert len(strata) == 1
    ent = strata[0]
    assert ent["name"] == "qwen4-35b-a3b"
    # pack は strata_packs として併記、削除対象 (paths) にも含まれる
    assert len(ent["strata_packs"]) == 1
    assert ent["strata_packs"][0]["name"] == "qwen4-35b-a3b-ud-q4_k_xl"
    assert str(pack) in ent["paths"]
    # 共通ファイルは shared として区分 (PLE / mmproj / expert-profile / mtp-rt)
    kinds = {s["name"]: s["kind"] for s in ent["shared"]}
    assert kinds["Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf"] == "ple"
    assert kinds["mmproj-BF16.gguf"] == "shared"
    assert kinds["expert-profile-40x256.bin"] == "shared"
    assert kinds["mtp-rt"] == "shared"
    # 容量は家系 + pack 込み
    assert ent["size_bytes"] >= 6 * (2 << 20)
    # 「量子化単位で削除」リストには共通ファイル / trunk view を出さない
    # (mmproj / trunk40 / shard2 を量子化として消せるのは誤削除の元)
    gguf_names = [g["name"] for g in ent["gguf"]]
    assert gguf_names == ["Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"]
