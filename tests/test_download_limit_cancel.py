"""モデルダウンロードの 2 つの回帰テスト。

1. 速度制限付きダウンロードが途中で止まる / 失敗する問題
   - huggingface_hub 2.x の集約バー (転送バイト) と再構成バー (ディスク書き込み)
     を二重計数しないこと
   - HTTP リトライ時の負の update (ロールバック) でスロットルの
     「幽霊バイト」が溜まらないこと
   - 制限指定時は 50GB ガードを外し、大型 pack を HTTP 経路で取得できること

2. ダウンロード開始後に「中断」を押すと 404 Not Found と言われる問題
   - UI の仮ジョブ (id 空) からの中断要求が実行中ジョブへフォールバックすること
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

import pytest

from llm_launcher import dlchild, installer
from llm_launcher.store import JsonStore


def _make_bars(state):
    """huggingface_hub 2.x が snapshot_download で作る 2 本のバーを再現する。"""
    from huggingface_hub.utils.tqdm import _create_progress_bar

    hook = dlchild._make_hook(None, state)
    transfer = _create_progress_bar(
        cls=hook, log_level=30,
        name="huggingface_hub.snapshot_download.transfer",
        desc="Downloading bytes", unit="B", total=1000)
    reconstruct = _create_progress_bar(
        cls=hook, log_level=30,
        name="huggingface_hub.snapshot_download",
        desc="Reconstructing (incomplete total...)", unit="B", total=1000)
    return transfer, reconstruct


def test_hook_counts_only_transfer_bytes(capsys):
    """転送 100 バイトに対し再構成バーの 100 を足さない (従来は 200 になって
   スロットルが 2 倍に長く眠り、実速が半分以下 / 停滞に見えていた)。"""
    state = {"done": 0, "file_total": 0, "file": "", "files_done": 0}
    transfer, reconstruct = _make_bars(state)

    reconstruct.update(100)   # ディスクへ書き込まれた分 (転送とは別に数えない)
    transfer.update(100)      # ネットワークで受け取った分
    assert state["done"] == 100
    assert state["file"] == "Downloading bytes"


def test_hook_handles_negative_rollback(capsys):
    """http_get は HTTP リトライ時に update(-resume_size) で進捗を戻す。
    done が負にならず、戻した分だけ減ること。"""
    state = {"done": 0, "file_total": 0, "file": "", "files_done": 0}
    transfer, _ = _make_bars(state)
    transfer.update(300)
    transfer.update(-200)
    assert state["done"] == 100
    transfer.update(-500)
    assert state["done"] == 0


def test_throttle_does_not_accumulate_phantom_bytes():
    """失敗したチャンクの分がバケットに残ると待ち時間が際限なく伸びる。
    consume(-n) でバランスを戻せることを確認する。"""
    th = dlchild._Throttle(1)   # 1 KB/s
    th.consume(4096)
    assert th.received == 4096
    th.consume(-4096)           # リトライでロールバック
    assert th.received == 0


def test_speed_limit_raises_http_size_guard(monkeypatch, tmp_path, capsys):
    """Xet を無効にした分、hf の 50GB ガードが大型 pack を拒否しないようにする。"""
    import huggingface_hub.constants as hfc

    monkeypatch.setattr(hfc, "MAX_HTTP_DOWNLOAD_SIZE", 50 * 1000 ** 3)
    calls = {}

    def fake_snapshot(**kw):
        calls.update(kw)
        return str(tmp_path)

    monkeypatch.setattr(
        sys.modules["huggingface_hub"], "snapshot_download", fake_snapshot, raising=False)
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"repo_id":"org/model","max_kbps":100}', encoding="utf-8")
    assert dlchild.main([str(dlchild.__file__), str(cfg)]) == 0
    assert hfc.MAX_HTTP_DOWNLOAD_SIZE > 50 * 1000 ** 3
    assert "速度制限" in capsys.readouterr().err


def test_cancel_empty_id_cancels_active_job():
    """UI の仮ジョブ (id 空) からの中断要求が実行中ジョブに届くこと。"""
    async def go():
        root = Path(tempfile.mkdtemp())
        mgr = installer.InstallManager(root, JsonStore(root / "installs.json", []))
        job = mgr._new_job("download", None, repo_id="org/model", local_dir="",
                           progress={})
        job["status"] = "running"
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(60)",
            start_new_session=True)
        mgr._procs[job["id"]] = proc
        try:
            out = mgr.cancel("")
            assert out["id"] == job["id"]
            await asyncio.sleep(0.1)
            assert proc.returncode is not None   # 実際にプロセスが止まった
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    asyncio.run(go())


def test_api_cancel_without_id_cancels_active(monkeypatch, tmp_path):
    """GET ではなく POST /api/installs/cancel (id なし) でも 404 にならない。"""
    from fastapi.testclient import TestClient
    from llm_launcher import app as app_mod

    async def fake_start(self, repo_id, **kw):
        job = self._new_job("download", kw.get("actor"), repo_id=repo_id,
                            local_dir="", progress={})
        job["status"] = "running"
        return self._public(job)

    monkeypatch.setattr(installer.InstallManager, "start_download", fake_start)
    client = TestClient(app_mod.create_app(tmp_path))
    with client:
        r = client.post("/api/installs/download", json={"repo_id": "org/model"})
        assert r.status_code == 201
        r = client.post("/api/installs/cancel")
        assert r.status_code == 200
        assert r.json()["id"]
