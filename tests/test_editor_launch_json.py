"""プロファイル編集の「起動 JSON 作成 → JSON 主体モード」切替の回帰テスト。

背景 (2026-11-18 報告): freetoken-fork で起動 JSON 主体から「解除 (全項目
モード)」へ変更した後、再び JSON 主体に戻せない。原因: launchJsonExport /
basaltConfigExport が同一 URL への go() でエディタを開き直そうとするが、
ルーター (syncDialog) は同じ kind+arg のダイアログを開き直さないため、
全項目モードの古い draft (config="") が残る。その状態で「保存」すると
config を空で上書きしてしまい、JSON 紐付けが振り出しに戻る。

修正後は最新プロファイルから draft を組み直す (openEditorDom)。node の
最小スタブで export のフローを実際に走らせ、draft が config 主体へ切り
替わること / その後の保存で config が巻き戻らないことを検証する。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EDITOR_JS = ROOT / "src" / "llm_launcher" / "static" / "js" / "views" / "editor.js"

DRIVER = r"""
const fs = require("fs"), vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

const toasts = [], renders = [], goes = [];
const el = () => ({ style: {}, classList: { add(){}, remove(){}, toggle(){}, contains(){ return false; } },
                    addEventListener(){}, querySelectorAll(){ return []; }, hidden: false });
const sandbox = {
  console, JSON, Object, Array, String, Number, Boolean, Math, Promise, Error,
  setTimeout: () => 0, clearTimeout: () => {},
  document: { addEventListener(){}, querySelectorAll(){ return []; } },
  $: sel => (sel === "#modal" || sel === "#modal-veil") ? el()
            : (sel === "#ed-basalt-json" ? { value: input.jsonText || "", hidden: false } : null),
  toast: m => toasts.push(m),
  can: () => true,
  backendById: bid => input.backend,
  profileById: id => (sandbox.S.state.profiles || []).find(p => p.id === id),
  refresh: async () => {},
  go: (h) => goes.push(h),
  routeUrl: (t, k, a) => `#/${t}/${k}/${a}`,
  S: { tab: "profiles", hf: {}, state: { profiles: [input.profile], backends: [input.backend] },
       editing: JSON.parse(JSON.stringify(input.profile)) },
  /* runInContext のスタブから素名で見えるよう配列をコンテキスト側にも置く */
  toasts, renders, goes,
};
vm.createContext(sandbox);
vm.runInContext(src, sandbox, { filename: "editor.js" });
/* DOM 描画 / 入力収集はスタブ化 (検証対象は export 後の draft 再構築) */
vm.runInContext(`
  renderEditor = () => { renders.push(String((S.editing && S.editing.values || {}).config || "")); };
  collectDraft = () => S.editing;
  schedulePreview = () => {};
`, sandbox);

/* defaultsOn を直接叩く入力 (on 欠落キーの「値あり=送信」規則) は関数返値を出す */
const DIRECT = input.fn === "defaultsOn" || input.fn === "basaltJsonRelease";

const profile = input.profile;
sandbox.api = async (url, opts = {}) => {
  const m = opts.method || "GET";
  if (m === "PUT" && url === `/api/profiles/${profile.id}`) {
    Object.assign(profile, JSON.parse(JSON.stringify(opts.body)));
    return profile;
  }
  if (m === "POST" && url === `/api/profiles/${profile.id}/launch-json`) {
    profile.values.config = input.newConfig;
    return { ok: true, path: input.newConfig };
  }
  if (m === "POST" && url === `/api/profiles/${profile.id}/config-json`) {
    profile.values.config = input.newConfig;
    if (!profile.on) profile.on = {};
    profile.on.config = true;
    return { ok: true, path: "/abs" + input.newConfig };
  }
  if (m === "PUT" && url === `/api/profiles/${profile.id}/config-json`) {
    /* サーバーの values 逆写し (backfill) を模す: max_context / kv を JSON から拾う */
    const cfg = JSON.parse(opts.body.text);
    const m0 = cfg.models[0];
    const synced = ["max_context", "kv"];
    profile.values.max_context = String(m0["max-context"]);
    profile.values.kv = m0["kv"];
    profile.on = { ...(profile.on || {}), max_context: true, kv: true };
    return { ok: true, synced,
             values: { max_context: profile.values.max_context, kv: profile.values.kv },
             on: profile.on };
  }
  if (m === "GET" && url === `/api/profiles/${profile.id}/launch-json`)
    return { ok: true, exists: true, path: profile.values.config, launch: { env: {} } };
  throw new Error("unexpected api: " + m + " " + url);
};

(async () => {
  const out = { toasts, renders, goes };
  if (DIRECT) {
    if (input.fn === "defaultsOn") {
      out.on = sandbox.defaultsOn(input.backend, input.savedValues, input.savedOn);
    } else {
      await sandbox[input.fn]();
      out.draftOn = sandbox.S.editing.on;
    }
  } else {
    await sandbox[input.fn]();
    const body = sandbox.editorBody();
    out.serverConfig = profile.values.config;
    out.draftConfig = sandbox.S.editing.values.config;
    out.saveBodyConfig = body.values.config;
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""

FT_BACKEND = {
    "id": "freetoken-fork", "name": "FreeToken (fork)", "launch_json": True,
    "sections": [{"id": "model", "label": "モデル"}],
    "fields": [
        {"key": "model_path", "flag": "--model-path", "type": "str", "label": "モデル"},
        {"key": "port", "flag": "--port", "type": "str", "label": "ポート"},
        {"key": "api_key", "flag": "--api-key", "type": "str", "label": "APIキー"},
        {"key": "num_tokens", "flag": "--num-tokens", "type": "str", "label": "KVトークン数"},
    ],
}
BASALT_BACKEND = {
    "id": "basalt", "name": "Basalt", "launch_json": False,
    "sections": [{"id": "model", "label": "モデル"}],
    "fields": [
        {"key": "model", "flag": "--model", "type": "str", "label": "モデル"},
        {"key": "config", "flag": "--config", "type": "str", "label": "設定JSON"},
        {"key": "max_context", "flag": "--max-context", "type": "str", "label": "コンテキスト"},
        {"key": "kv", "flag": "--kv", "type": "str", "label": "KV"},
        {"key": "gpu", "flag": "--gpu", "type": "str", "label": "GPU"},
        {"key": "gpu_mode", "flag": "--gpu-mode", "type": "str", "label": "GPU方式"},
        {"key": "ple_io", "type": "str", "label": "PLE I/O"},
        {"key": "port", "flag": "--port", "type": "str", "label": "ポート"},
    ],
}


def _profile(bid: str) -> dict:
    return {"id": "p1", "name": "ft", "backend": bid,
            "values": {"model_path": "/m", "port": "1919", "num_tokens": "524288",
                       "max_running_requests": "1", "config": ""},
            "on": {"model_path": True, "port": True, "num_tokens": True,
                   "max_running_requests": True},
            "env": {}, "extra_args": "", "cwd": "", "command": "",
            "custom_only": False, "note": ""}


def _run(fn: str, backend: dict, new_config: str, **extra) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    payload = {"fn": fn, "backend": backend, "profile": _profile(backend["id"]),
               "newConfig": new_config, **extra}
    out = subprocess.run([node, "-e", DRIVER, str(EDITOR_JS)],
                         input=json.dumps(payload, ensure_ascii=False),
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_launch_json_export_switches_draft_to_json_mode():
    """解除 (config="") の後に JSON を作成したら draft が JSON 主体になる。"""
    r = _run("launchJsonExport", FT_BACKEND, "/mod/fork/freetoken/ft-abc12345.json")
    assert r["serverConfig"] == "/mod/fork/freetoken/ft-abc12345.json"
    assert r["draftConfig"] == "/mod/fork/freetoken/ft-abc12345.json"
    # そのまま「保存」しても config が空へ巻き戻らない (報告された症状の核心)
    assert r["saveBodyConfig"] == "/mod/fork/freetoken/ft-abc12345.json"
    assert any("作成しました" in t for t in r["toasts"])


def test_basalt_config_export_switches_draft_to_json_mode():
    r = _run("basaltConfigExport", BASALT_BACKEND, "data/launch/basalt-p1.json")
    assert r["serverConfig"] == "data/launch/basalt-p1.json"
    assert r["draftConfig"] == "data/launch/basalt-p1.json"
    assert r["saveBodyConfig"] == "data/launch/basalt-p1.json"


def test_export_does_not_rely_on_same_url_go():
    """同一 URL への go() は syncDialog が開き直さない — 再構築は明示的に行う。"""
    r = _run("launchJsonExport", FT_BACKEND, "/mod/ft-x.json")
    assert r["draftConfig"] == "/mod/ft-x.json"   # go() の有無に関わらず切り替わる


def _run_direct(fn: str, backend: dict, **extra) -> dict:
    return _run(fn, backend, "", **extra)


def test_defaults_on_sends_fields_that_have_a_value():
    """on 辞書に無いが値が入った項目は送信対象 (値あり=送信)。バックエンド改版で新設した
    --max-context の既存値が、編集保存 1 回で既定 OFF に落ちる事故の回帰
    (2026-12-07 報告: 編集を保存するとコンテキスト長が 8192 になる)。"""
    saved_values = {"max_context": "262144", "kv": "int8", "gpu": "0", "port": "1919"}
    saved_on = {"model": True, "config": True, "port": True}   # 改版前の on (max_context 等が無い)
    r = _run_direct("defaultsOn", BASALT_BACKEND,
                    savedValues=saved_values, savedOn=saved_on)
    on = r["on"]
    assert on["max_context"] is True and on["kv"] is True and on["gpu"] is True
    # 値の無い項目は従来どおり既定 OFF
    assert on["gpu_mode"] is False and on["ple_io"] is False


def test_defaults_on_respects_explicit_off():
    saved_values = {"max_context": "262144", "gpu_mode": "peer"}
    saved_on = {"max_context": False, "port": True}
    r = _run_direct("defaultsOn", BASALT_BACKEND,
                    savedValues=saved_values, savedOn=saved_on)
    assert r["on"]["max_context"] is False     # 明示 OFF は値があっても尊重
    assert r["on"]["gpu_mode"] is True         # 値あり・on 無しは送信


def test_basalt_json_save_backfills_draft():
    """JSON 編集保存 → サーバーの逆写し (synced) だけ draft へ取り込む — 「保存」で
    フォームの古い値が JSON を上書きしない。"""
    r = _run("basaltJsonSave", BASALT_BACKEND, "data/launch/basalt-p1.json",
             jsonText=json.dumps({"version": 2,
                                  "models": [{"model": "m", "max-context": 131072,
                                              "kv": "k8v4"}]}))
    assert any("追従" in t for t in r["toasts"])
    assert r["renders"]   # 再描画して JSON 主体モードを維持


def test_basalt_json_release_sets_unlink_flag():
    """解除は on.config=false を立てる (--config を外す合図。ファイルは残す)。"""
    r = _run_direct("basaltJsonRelease", BASALT_BACKEND)
    assert r["draftOn"]["config"] is False
    assert r["renders"]
    assert any("解除" in t for t in r["toasts"])
