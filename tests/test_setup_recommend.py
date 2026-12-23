"""セットアップウィザード ③ の「環境適応の推奨」の回帰テスト。

背景 (2026-11-15): 色々な環境で使うため、稼働設定の「推奨」はコードに焼いた
固定値 (128K / fp8 / 4並列 / 32K) ではなく、この PC の GPU VRAM / compute
capability・CPU RAM・選択中のコンテキスト/KV/GPU分割/並列数から計算する。
GPU が検出できない環境では環境ベースの推奨を一切出さない (workload 推奨の
出力 32K / basalt vision dynamic だけ残す)。

見張る対象:
  1. sysinfo の GPU スナップショットが compute_cap を返す (fp8 対応判定の源)。
     古い nvidia-smi / [N/A] では None (不明 = 安全側)。
  2. setup.js の選択肢リストに固定「推奨」タグが焼かれていないこと。
  3. 推奨計算 (hwFromSystem / cfKvBytes / cfRecommend) の振る舞い:
     - KV 予算は VRAM 全量 (LLM 専用前提・一律の重み予約は計算外 — 2026-11-15 方針)
     - Strata はエンジン値が優先 (2026-11-09 の VRAM 拒否失敗の保護は engine 側)
     - 並列数 / コンテキスト / TP / カード選択 / RAM で推奨が動く
     - fp8 は compute capability 8.0+ と確認できたときだけ
     - basalt は KV 共有 (総量 = ctx、並列で割る) の予算則
     - Strata はエンジン値 (config parallel / 純正 rec_context) が優先
     - ctxList (描画済みの選択肢 = 家系ホワイトリスト) が渡されたらその範囲内で推奨
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from llm_launcher import sysinfo

ROOT = Path(__file__).resolve().parents[1]
SETUP_JS = (ROOT / "src" / "llm_launcher" / "static" / "setup.js").read_text("utf-8")

# 純粋関数ブロック (DOM / W 非依存) を node で単体テストする
PURE_RE = re.compile(r"const CF_TOK = .*?環境適応の推奨ここまで \*/", re.S)

NODE_DRIVER = """
{functions}
const items = JSON.parse(require("fs").readFileSync(0, "utf8"));
const out = items.map(it => {
  if (it.kind === "hw") return { name: it.name, hw: hwFromSystem(it.sys) };
  if (it.kind === "kvbytes") return { name: it.name, bytes: cfKvBytes(it.kv, it.model) };
  if (it.kind === "ggufbase") return { name: it.name, base: ggufBase(it.fname) };
  if (it.kind === "gguftext") return { name: it.name, bases: ggufTextBases(it.gguf) };
  if (it.kind === "ftmodel") return { name: it.name, mi: ftModelInfo(it.dlReq, it.job, it.mdList, it.modelPath, it.localList) };
  const hw = it.sys ? hwFromSystem(it.sys) : null;
  const r = cfRecommend(it.backend, hw, it.sel, it.engine, it.ctxList, it.model);
  const rec = {}, why = {};
  for (const k of ["ctx", "kv", "par", "out", "vis", "moe", "ple", "kern", "tp"]) {
    rec[k] = r[k] ? r[k].v : null;
    why[k] = r[k] ? r[k].why : null;
  }
  return { name: it.name, rec, why };
});
console.log(JSON.stringify(out));
"""


def _run(items: list[dict]) -> dict[str, dict]:
    m = PURE_RE.search(SETUP_JS)
    assert m, "推奨計算の純粋関数ブロックが setup.js に無い"
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = NODE_DRIVER.replace("{functions}", m.group(0))
    out = subprocess.run([node, "-e", script], input=json.dumps(items, ensure_ascii=False),
                         capture_output=True, text=True, check=True)
    return {r["name"]: r for r in json.loads(out.stdout)}


def _gpu(vram_gib: float, cc: float | None = 8.9, index: str = "0",
         name: str = "GPU") -> dict:
    return {"index": index, "name": name, "mem_total_mib": vram_gib * 1024,
            "mem_used_mib": 0, "compute_cap": cc}


def _hw(gpus: list[dict], ram_gib: float | None = 128.0) -> dict:
    """/api/system の形 (hwFromSystem への入力)。RAM 無しは host.memory 欠落で表す。"""
    host = {"memory": {"total": int(ram_gib * 2**30)}} if ram_gib is not None else {}
    return {"gpus": gpus, "host": host}


def _sel(ctx="131072", kv="fp8", tp="1", par="4", gpu="auto") -> dict:
    return {"ctx": ctx, "kv": kv, "tp": tp, "par": par, "gpu": gpu}


# ---------------------------------------------------------------- sysinfo (compute_cap)

def test_parse_gpu_csv_reads_compute_cap():
    line = "0, NVIDIA RTX 5090, 3 %, 1024, 32607, 45, 120.5, 575.0, 12.0"
    g = sysinfo._parse_gpu_csv(line)[0]
    assert g["compute_cap"] == 12.0
    assert g["mem_total_mib"] == 32607


def test_parse_gpu_csv_old_nvidia_smi_without_compute_cap():
    # 8 列 (compute_cap 無し) でも壊れない — 不明は None
    line = "0, NVIDIA A100, 0 %, 0, 81920, 30, 60.0, 400.0"
    g = sysinfo._parse_gpu_csv(line)[0]
    assert g["compute_cap"] is None


def test_parse_gpu_csv_na_compute_cap_is_none():
    line = "0, NVIDIA X, 0 %, 0, 8192, 30, 60.0, 400.0, [N/A]"
    assert sysinfo._parse_gpu_csv(line)[0]["compute_cap"] is None


def test_parse_gpu_csv_reads_uuid_for_engine_join():
    # UUID はエンジンが報告する GPU (CUDA ordinal は CUDA_VISIBLE_DEVICES でずれ得る)
    # とこのカードを突き合わせるキー (GPU 欄の VRAM 割り当て表示)。
    line = "0, NVIDIA RTX 5090, 3 %, 1024, 32607, 45, 120.5, 575.0, 12.0, GPU-abc123"
    assert sysinfo._parse_gpu_csv(line)[0]["uuid"] == "GPU-abc123"
    # uuid 列の無い古い nvidia-smi / クエリでも壊れない — 不明は None (index 突き合わせに落とす)
    line8 = "0, NVIDIA A100, 0 %, 0, 81920, 30, 60.0, 400.0"
    assert sysinfo._parse_gpu_csv(line8)[0]["uuid"] is None


def test_system_api_passes_compute_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient

    from llm_launcher import app as app_mod

    async def fake_gpu():
        return {"gpus": [{"index": "0", "name": "X", "mem_total_mib": 24576,
                          "compute_cap": 8.9}], "error": ""}

    monkeypatch.setattr(sysinfo, "gpu_snapshot", fake_gpu)
    (tmp_path / "data").mkdir(parents=True)
    client = TestClient(app_mod.create_app(tmp_path))
    body = client.get("/api/system").json()
    assert body["gpus"][0]["compute_cap"] == 8.9
    assert body["host"]["memory"]["total"] > 0


# ---------------------------------------------------------------- 固定タグの廃止 (構造)

def test_no_static_recommendation_tags_baked_into_options():
    # 選択肢リストに「推奨」を焼かない (環境適応の推奨 cfRecommend が描画時に付ける)
    for baked in ('["131072", "128K", "推奨"]', '["4", "4", "推奨"]',
                  '["fp8", "fp8", "推奨"]', '["32768", "32K", "推奨"]',
                  '["int8", "int8", "推奨"]', '["dynamic", "dynamic", "推奨"]'):
        assert baked not in SETUP_JS, baked
    # 「既定」タグ (エンジン既定の事実) は残してよい
    assert '["8192", "8K", "既定"]' in SETUP_JS


def test_dynamic_recommendation_machinery_present():
    for marker in ("function hwFromSystem(", "function cfKvBytes(", "function cfRecommend(",
                   "function cfApplyRec(", "W.hw", "hwSummary(", "/api/system",
                   " · 推奨", "推奨の根拠"):
        assert marker in SETUP_JS, marker
    # GPU 不明環境では推奨を出さない旨の表示がある
    assert "GPU を検出できませんでした" in SETUP_JS


# ---------------------------------------------------------------- hwFromSystem / cfKvBytes

def test_hw_from_system_shapes_and_filters():
    got = _run([
        {"kind": "hw", "name": "null_gpus", "sys": {"gpus": None, "host": {}}},
        {"kind": "hw", "name": "no_gpus", "sys": {"gpus": [], "host": {}}},
        {"kind": "hw", "name": "zero_vram_filtered",
         "sys": {"gpus": [_gpu(0)], "host": {}}},
        {"kind": "hw", "name": "sorted_desc",
         "sys": {"gpus": [_gpu(8, index="0", name="small"),
                          _gpu(24, index="1", name="big")],
                 "host": {"memory": {"total": 64 * 2**30}}}},
        {"kind": "hw", "name": "cc_unknown_is_zero",
         "sys": {"gpus": [_gpu(24, cc=None)], "host": {}}},
    ])
    assert got["null_gpus"]["hw"] is None
    assert got["no_gpus"]["hw"] is None
    assert got["zero_vram_filtered"]["hw"] is None
    hw = got["sorted_desc"]["hw"]
    assert [g["name"] for g in hw["gpus"]] == ["big", "small"]   # VRAM 降順
    assert hw["ramGiB"] == 64
    assert got["cc_unknown_is_zero"]["hw"]["gpus"][0]["cc"] == 0


def test_kv_bytes_estimates():
    got = _run([{"kind": "kvbytes", "name": k, "kv": k}
                for k in ("fp8", "int8", "fp8_per_token_head", "bf16", "fp16",
                          "auto", "q4_0", "k8v4", "")])
    assert got["fp8"]["bytes"] == 48 * 1024
    assert got["int8"]["bytes"] == 48 * 1024
    assert got["fp8_per_token_head"]["bytes"] == 48 * 1024
    assert got["bf16"]["bytes"] == 96 * 1024
    assert got["fp16"]["bytes"] == 96 * 1024
    assert got["auto"]["bytes"] == 96 * 1024      # 不明は非圧縮 (保守的)
    assert got[""]["bytes"] == 96 * 1024
    assert got["q4_0"]["bytes"] == 24 * 1024
    assert got["k8v4"]["bytes"] == 36 * 1024


# ---------------------------------------------------------------- cfRecommend (環境適応)

def test_budget_is_full_vram_without_blind_reserve():
    """2026-11-15 方針: VRAM は LLM 専用なので全量を KV 予算の上限とする。

    一律の重み予約 (旧: 60%・最低12GiB) は計算外 — 重みの配置と起動時の実空き
    検査はエンジンの仕事。24GB・128K・fp8 (6GiB/slot) なら 4 並列が上限目安。
    """
    got = _run([{"kind": "rec", "name": "r", "backend": "freetoken-fork",
                 "sys": _hw([_gpu(24, cc=12.0)]),
                 "sel": _sel(ctx="131072", kv="fp8", par="4"), "engine": None}])
    assert got["r"]["rec"]["par"] == "4"          # 4 × 6GiB = 24GiB ≤ 24GB 全量
    assert "全量" in got["r"]["why"]["par"]
    assert "予約" not in got["r"]["why"]["par"]


def test_strata_engine_parallel_protects_the_verified_failure():
    """2026-11-09 の起動失敗 (VRAM 起因・実ログ検証済み) の保護はエンジン値側。

    失敗の実体: data/logs/s_6af118541aca.log (09:48:29, --parallel 4 / ctx 131072)
    と module/strata/strata-qwen36-ud-q4_k_xl.log のエンジン事前検査拒否:
    "not enough VRAM for 4 slots at a context of 131072
     (5.56 GiB each, 14.34 GiB free)" → exit 1。
    1 スロット = fp32 KV (45056 B/token) × 131072 + GDN state 0.07 GB = 5.56 GiB
    (上流 setup.py own_path_parallel_slot_gb の式と一致)。同日 32K×4 は成功 (exit 0)。
    全量予算の目安が 4 を出しても、Strata は config の parallel (=1) を優先する。
    """
    got = _run([{"kind": "rec", "name": "r", "backend": "strata",
                 "sys": _hw([_gpu(24, cc=12.0)]),
                 "sel": _sel(ctx="131072", kv="int8", par="4"),
                 "engine": {"parallel": 1, "recContext": 131072}}])
    assert got["r"]["rec"]["par"] == "1"
    assert "config の parallel" in got["r"]["why"]["par"]


def test_parallel_recommendation_scales_with_context():
    items = [{"kind": "rec", "name": c, "backend": "freetoken-fork",
              "sys": _hw([_gpu(24, cc=12.0)]),
              "sel": _sel(ctx=c, kv="fp8", par="1"), "engine": None}
             for c in ("32768", "131072", "262144")]
    got = _run(items)
    assert got["32768"]["rec"]["par"] == "8"      # 1.5GiB/slot × 8 = 12GiB ≤ 24GB
    assert got["131072"]["rec"]["par"] == "4"     # 6GiB/slot × 4 = 24GiB ≤ 24GB
    assert got["262144"]["rec"]["par"] == "2"     # 12GiB/slot × 2 = 24GiB ≤ 24GB


def test_warns_when_even_one_slot_exceeds_vram():
    got = _run([{"kind": "rec", "name": "r", "backend": "sglang",
                 "sys": _hw([_gpu(24, cc=12.0)]),
                 "sel": _sel(ctx="524288", kv="bf16", par="1"), "engine": None}])
    assert got["r"]["rec"]["par"] == "1"          # 48GiB/slot > 24GB
    assert "1スロットでも収まらない" in got["r"]["why"]["par"]


def test_parallel_recommendation_scales_with_vram_and_tp():
    items = [
        {"kind": "rec", "name": "h100", "backend": "sglang",
         "sys": _hw([_gpu(80, cc=9.0)]), "sel": _sel(par="4"), "engine": None},
        {"kind": "rec", "name": "tp1", "backend": "sglang",
         "sys": _hw([_gpu(24), _gpu(24, index="1")]), "sel": _sel(tp="1"), "engine": None},
        {"kind": "rec", "name": "tp2", "backend": "sglang",
         "sys": _hw([_gpu(24), _gpu(24, index="1")]), "sel": _sel(tp="2"), "engine": None},
    ]
    got = _run(items)
    assert got["h100"]["rec"]["par"] == "8"       # 6GiB/slot × 8 = 48GiB ≤ 80GB
    assert got["tp1"]["rec"]["par"] == "4"        # 1 枚 = 24GB 全量
    assert got["tp2"]["rec"]["par"] == "8"        # TP で予算が増えれば推奨も増える


def test_ram_caps_parallel_recommendation():
    got = _run([{"kind": "rec", "name": "r", "backend": "sglang",
                 "sys": _hw([_gpu(96, cc=9.0)], ram_gib=16),
                 "sel": _sel(ctx="32768", par="8"), "engine": None}])
    assert got["r"]["rec"]["par"] == "2"          # RAM 16GB → 4GiB/slot × 2 ≤ 8GB
    assert "RAM 16GB 上限" in got["r"]["why"]["par"]


def test_no_gpu_means_no_hardware_recommendations():
    got = _run([{"kind": "rec", "name": "r", "backend": "freetoken-fork",
                 "sys": None, "sel": _sel(), "engine": None},
                {"kind": "rec", "name": "b", "backend": "basalt",
                 "sys": None, "sel": _sel(), "engine": None}])
    for k in ("ctx", "kv", "par"):
        assert got["r"]["rec"][k] is None
    # workload 推奨 (環境非依存) だけ残る
    assert got["r"]["rec"]["out"] == "32768"
    assert got["b"]["rec"]["vis"] == "dynamic"


def test_fp8_recommendation_requires_compute_capability():
    items = [
        {"kind": "rec", "name": "sglang_turing", "backend": "sglang",
         "sys": _hw([_gpu(24, cc=7.5)]), "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "sglang_ampere", "backend": "sglang",
         "sys": _hw([_gpu(24, cc=8.0)]), "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "fork_turing", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=7.5)]), "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "fork_ampere", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=8.9)]), "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "sglang_cc_unknown", "backend": "sglang",
         "sys": _hw([_gpu(24, cc=None)]), "sel": _sel(), "engine": None},
    ]
    got = _run(items)
    assert got["sglang_turing"]["rec"]["kv"] == "bf16"
    assert got["sglang_ampere"]["rec"]["kv"] == "fp8"
    assert got["fork_turing"]["rec"]["kv"] == "int8"
    assert got["fork_ampere"]["rec"]["kv"] == "fp8"
    assert got["sglang_cc_unknown"]["rec"]["kv"] == "bf16"   # 不明 = 安全側


def test_kv_recommendation_relaxes_on_ample_vram():
    items = [{"kind": "rec", "name": b, "backend": b,
              "sys": _hw([_gpu(96, cc=9.0)]), "sel": _sel(), "engine": None}
             for b in ("sglang", "freetoken-fork", "strata", "basalt")]
    got = _run(items)
    assert got["sglang"]["rec"]["kv"] == "bf16"        # 品質優先
    assert got["freetoken-fork"]["rec"]["kv"] == "auto"  # エンジンにまかせる
    assert got["strata"]["rec"]["kv"] == "fp16"
    assert got["basalt"]["rec"]["kv"] == "fp16"


def test_basalt_kv_is_shared_across_slots():
    """basalt は KV 総量 = ctx (並列で割る) — 並列数を増やも ctx 推奨は変わらない。"""
    items = [{"kind": "rec", "name": f"par{p}", "backend": "basalt",
              "sys": _hw([_gpu(24, cc=12.0)]),
              "sel": _sel(ctx="131072", kv="int8", par=p), "engine": None}
             for p in ("1", "8")]
    got = _run(items)
    assert got["par1"]["rec"]["ctx"] == "524288"  # 24GiB (共有KV) ≤ 24GB 全量
    assert got["par8"]["rec"]["ctx"] == "524288"  # 並列数を増やしても変わらない
    assert got["par8"]["rec"]["par"] == "4"
    assert "共有" in got["par8"]["why"]["par"]


def test_strata_engine_values_override_estimates():
    """Strata はエンジン自身が決めた値 (config parallel / 純正 rec_context) が優先。"""
    got = _run([{"kind": "rec", "name": "r", "backend": "strata",
                 "sys": _hw([_gpu(96, cc=12.0)]),
                 "sel": _sel(ctx="262144", kv="int8", par="8"),
                 "engine": {"parallel": 2, "recContext": 204800}}])
    assert got["r"]["rec"]["par"] == "2"
    assert "config の parallel" in got["r"]["why"]["par"]
    # 200K は ③ の選択肢に無い → 選択肢内の最大 (128K) に丸めて推奨
    assert got["r"]["rec"]["ctx"] == "131072"
    assert "200K" in got["r"]["why"]["ctx"]


def test_strata_without_engine_values_falls_back_to_estimates():
    got = _run([{"kind": "rec", "name": "r", "backend": "strata",
                 "sys": _hw([_gpu(24, cc=12.0)]),
                 "sel": _sel(ctx="131072", kv="int8", par="4"),
                 "engine": {"parallel": None, "recContext": None}}])
    assert got["r"]["rec"]["par"] == "4"          # エンジン値が無ければ全量予算の目安


def test_output_recommendation_never_exceeds_context():
    got = _run([{"kind": "rec", "name": "small", "backend": "freetoken-fork",
                 "sys": _hw([_gpu(24)]), "sel": _sel(ctx="8192"), "engine": None},
                {"kind": "rec", "name": "normal", "backend": "freetoken-fork",
                 "sys": _hw([_gpu(24)]), "sel": _sel(ctx="131072"), "engine": None}])
    assert got["small"]["rec"]["out"] == "8192"
    assert got["normal"]["rec"]["out"] == "32768"


def test_context_options_include_512k_and_1m():
    """③ のコンテキスト長選択肢は 512K / 1M まで持つ (2026-11-15 追加)。
    strata/maya は CF_CTX に含まれたので旧来の concat を持たない (512K 重複禁止)。"""
    assert '["524288", "512K", ""]' in SETUP_JS
    assert '["1048576", "1M", ""]' in SETUP_JS
    assert "CF_CTX.concat" not in SETUP_JS
    # basalt の独自リストにも 512K / 1M が並ぶ
    m = re.search(r'"basalt": \{.*?ctx: \{.*?opts: \[(.*?)\], cur:', SETUP_JS, re.S)
    assert m and "524288" in m.group(1) and "1048576" in m.group(1)


def test_large_vram_recommends_512k_and_1m():
    """VRAM が大きければ 512K / 1M も推奨される (全量予算の上限目安)。"""
    got = _run([
        {"kind": "rec", "name": "1m", "backend": "sglang",
         "sys": _hw([_gpu(96, cc=9.0)]),
         "sel": _sel(ctx="1048576", kv="fp8", par="1"), "engine": None},
        {"kind": "rec", "name": "512k", "backend": "sglang",
         "sys": _hw([_gpu(96, cc=9.0)]),
         "sel": _sel(ctx="524288", kv="fp8", par="4"), "engine": None},
        {"kind": "rec", "name": "small", "backend": "sglang",
         "sys": _hw([_gpu(24, cc=12.0)]),
         "sel": _sel(ctx="1048576", kv="fp8", par="1"), "engine": None},
    ])
    assert got["1m"]["rec"]["ctx"] == "1048576"   # 48GiB/slot ≤ 96GB
    assert got["1m"]["rec"]["par"] == "2"         # 2 × 48GiB = 96GiB
    assert got["512k"]["rec"]["ctx"] == "524288"  # 4並列 × 24GiB = 96GiB
    assert got["512k"]["rec"]["par"] == "4"
    # 24GB では 1M は推奨されない (選択肢には在るがタグは付かない)
    assert got["small"]["rec"]["ctx"] != "1048576"


def test_strata_engine_rec_context_1m_label():
    """純正 rec_context が 1M のときも選択肢内に丸めず、1M ラベルで推奨できる。"""
    got = _run([{"kind": "rec", "name": "r", "backend": "strata",
                 "sys": _hw([_gpu(192, cc=12.0)]),
                 "sel": _sel(ctx="131072", kv="int8", par="1"),
                 "engine": {"parallel": None, "recContext": 1048576}}])
    assert got["r"]["rec"]["ctx"] == "1048576"
    assert "1M" in got["r"]["why"]["ctx"]


def test_recommendation_respects_rendered_ctx_whitelist():
    """描画済みの選択肢 (ctxList = 家系ホワイトリスト) が渡されたらその範囲内で
    推奨する。純正 rec_context (200K / 64K 等) は CF_CTX に無いが家系一覧に在る
    ときはそのまま推奨 — config 無し済みモデルのコンテキストを ③ が聞く経路
    (2026-11-17)。ctxList 無しは従来の CF_CTX 丸めを維持する。"""
    wl = [8192, 32768, 65536, 131072, 204800, 262144]   # own-path (Qwen3.6) 家系
    got = _run([
        {"kind": "rec", "name": "rec200k", "backend": "strata",
         "sys": _hw([_gpu(24, cc=12.0)]),
         "sel": _sel(ctx="131072", kv="int8", par="1"),
         "engine": {"parallel": None, "recContext": 204800}, "ctxList": wl},
        {"kind": "rec", "name": "rec64k", "backend": "strata",
         "sys": _hw([_gpu(24, cc=12.0)]),
         "sel": _sel(ctx="65536", kv="int8", par="1"),
         "engine": {"parallel": None, "recContext": 65536}, "ctxList": wl},
        {"kind": "rec", "name": "cap", "backend": "strata",
         "sys": _hw([_gpu(192, cc=12.0)]),
         "sel": _sel(ctx="131072", kv="int8", par="1"),
         "engine": None, "ctxList": wl},
        {"kind": "rec", "name": "default", "backend": "strata",
         "sys": _hw([_gpu(24, cc=12.0)]),
         "sel": _sel(ctx="131072", kv="int8", par="1"),
         "engine": {"parallel": None, "recContext": 204800}},
    ])
    assert got["rec200k"]["rec"]["ctx"] == "204800"   # 一覧に在る推奨は丸めない
    assert "200K" in got["rec200k"]["why"]["ctx"]
    assert got["rec64k"]["rec"]["ctx"] == "65536"
    assert got["cap"]["rec"]["ctx"] == "262144"       # VRAM が大きくても一覧を超えない
    assert got["default"]["rec"]["ctx"] == "131072"   # ctxList 無しは従来の丸め


def test_strata_basalt_card_selection_changes_budget():
    """カード選択 (GPU の使い方) に応じて予算が変わる: 2 枚共有 > 1 枚。"""
    hw = _hw([_gpu(24, index="0"), _gpu(24, index="1")])
    items = [{"kind": "rec", "name": "one", "backend": "strata", "sys": hw,
              "sel": _sel(kv="int8", par="1", gpu="0"), "engine": None},
             {"kind": "rec", "name": "both", "backend": "strata", "sys": hw,
              "sel": _sel(kv="int8", par="1", gpu="0,1"), "engine": None}]
    got = _run(items)
    assert got["one"]["rec"]["par"] == "4"        # 1 枚 24GB → 6GiB/slot × 4
    assert got["both"]["rec"]["par"] == "8"       # 2 枚 48GB → 6GiB/slot × 8


def test_fork_expert_and_ple_placement_recommendations():
    """fork のエキスパート配置 / PLE 配置の推奨:
    - エキスパートは auto (エンジン判定: 離散 GPU → offload、統合メモリ → fused)
    - PLE は RAM に余裕 (96GiB 以上) があれば pinned、無ければ既定 disk。
      テーブルサイズの目安は model.pleGiB (Qwen3.8-Flash-Next 約48GiB / Qwen4-35B-A3B 約19GiB)
    - VRAM 常駐 (gpu) は自動推奨しない (1 枚あたり約 48GiB の空きが必要な明示選択)
    - GPU 不明環境では環境ベースの推奨なし / fork 以外のバックエンドには出さない"""
    items = [
        {"kind": "rec", "name": "small_ram", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)], ram_gib=64), "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "big_ram", "backend": "freetoken-fork",
         "sys": _hw([_gpu(96, cc=9.0)], ram_gib=128), "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "no_gpu", "backend": "freetoken-fork",
         "sys": None, "sel": _sel(), "engine": None},
        {"kind": "rec", "name": "sglang", "backend": "sglang",
         "sys": _hw([_gpu(24)]), "sel": _sel(), "engine": None},
    ]
    got = _run(items)
    assert got["small_ram"]["rec"]["moe"] == "auto"
    assert got["small_ram"]["rec"]["ple"] == "disk"
    assert got["big_ram"]["rec"]["moe"] == "auto"
    assert got["big_ram"]["rec"]["ple"] == "pinned"
    assert "RAM 128GB" in got["big_ram"]["why"]["ple"]
    assert got["no_gpu"]["rec"]["moe"] is None
    assert got["no_gpu"]["rec"]["ple"] is None
    assert got["sglang"]["rec"]["moe"] is None
    assert got["sglang"]["rec"]["ple"] is None


def test_fork_ple_recommendation_uses_model_table_size():
    """PLE 推奨の why はモデルのテーブルサイズ目安 (model.pleGiB) を使う:
    Qwen4-35B-A3B (約19GiB) と Qwen3.8-Flash-Next (約48GiB) で数字が違う。
    pleGiB が無ければ (家系不明) 従来どおり約48GiB。"""
    qwen4 = {"name": "Qwen4-35B-A3B", "repo": "RadixArk/Qwen4-35B-A3B-NVFP4",
             "ple": True, "pleGiB": 19, "inkling": False, "ernie": False, "known": True}
    flash = {"name": "Qwen3.8-Flash-Next", "repo": "RadixArk/Qwen3.8-Flash-Next-NVFP4",
             "ple": True, "pleGiB": 48, "inkling": False, "ernie": False, "known": True}
    unknown = {"name": "", "repo": "someone/Unknown", "ple": False, "pleGiB": 0,
               "inkling": False, "ernie": False, "known": False}
    items = [
        {"kind": "rec", "name": "qwen4", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)], ram_gib=128), "sel": _sel(), "engine": None, "model": qwen4},
        {"kind": "rec", "name": "flash", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)], ram_gib=128), "sel": _sel(), "engine": None, "model": flash},
        {"kind": "rec", "name": "unknown", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)], ram_gib=128), "sel": _sel(), "engine": None, "model": unknown},
    ]
    got = _run(items)
    assert "約19GiB" in got["qwen4"]["why"]["ple"]
    assert "約48GiB" in got["flash"]["why"]["ple"]
    # 家系不明 (pleGiB 0) は従来どおり約48GiB の目安
    assert "約48GiB" in got["unknown"]["why"]["ple"]


# ---------------------------------------------------------------- GGUF ファイル単位の名前 / 家系判定

def test_gguf_base_extraction():
    """プロファイル名既定 = 選択ファイルの basename (.gguf / 分割サフィックス除去)。
    GGUF repo は全量子化が 1 repo にまとまるため repo 名でなくファイル単位。"""
    got = _run([{"kind": "ggufbase", "name": n, "fname": f} for n, f in [
        ("q8", "Inkling-2-Mini-Q8_0.gguf"),
        ("ud", "Mainline_Support/Inkling-2-Mini-UD-Q8_K_XL.gguf"),
        ("gguf_file", "Mainline_Support/Inkling-2-Mini-UD-Q4_K_M.gguf_file"),
        ("split", "model-Q4_K_M-00001-of-00003.gguf"),
        ("bf16", "model-BF16.gguf"),
        ("none", "model.safetensors"),
        ("empty", ""),
    ]])
    assert got["q8"]["base"] == "Inkling-2-Mini-Q8_0"
    assert got["ud"]["base"] == "Inkling-2-Mini-UD-Q8_K_XL"
    assert got["gguf_file"]["base"] == "Inkling-2-Mini-UD-Q4_K_M"
    assert got["split"]["base"] == "model-Q4_K_M"
    assert got["bf16"]["base"] == "model-BF16"
    assert got["none"]["base"] == ""
    assert got["empty"]["base"] == ""


def test_gguf_text_bases_excludes_drafter_sidecars():
    """済みスナップショット採用時: drafter sidecar (dspark-* / mtp-*) が混在しても
    テキスト本体が一意ならファイル単位で名付けられる (2026-11-24 報告: Inkling の
    dspark-Q8_0 sidecar で量子化が一意判定されず名前が repo 名になっていた)。"""
    got = _run([
        {"kind": "gguftext", "name": "with_dspark", "gguf": [
            {"name": "Mainline_Support/Inkling-2-Mini-UD-Q8_K_XL.gguf"},
            {"name": "dspark-Inkling-2-Mini-Q8_0.gguf"}]},
        {"kind": "gguftext", "name": "split_parts", "gguf": [
            {"name": "model-Q4_K_M-00001-of-00002.gguf"},
            {"name": "model-Q4_K_M-00002-of-00002.gguf"}]},
        {"kind": "gguftext", "name": "two_quants", "gguf": [
            {"name": "model-Q8_0.gguf"}, {"name": "model-Q4_K_M.gguf"}]},
        {"kind": "gguftext", "name": "empty", "gguf": []},
    ])
    assert got["with_dspark"]["bases"] == ["Inkling-2-Mini-UD-Q8_K_XL"]
    assert got["split_parts"]["bases"] == ["model-Q4_K_M"]
    assert got["two_quants"]["bases"] == ["model-Q8_0", "model-Q4_K_M"]
    assert got["empty"]["bases"] == []


def test_ft_model_info_family_detection():
    md = [{"name": "Inkling-2-Mini", "repo_id": "unsloth/Inkling-2-Mini-GGUF"},
          {"name": "Qwen3.8-Flash-Next", "repo_id": "RadixArk/Qwen3.8-Flash-Next-NVFP4"},
          {"name": "Qwen4-35B-A3B", "repo_id": "RadixArk/Qwen4-35B-A3B-NVFP4"},
          {"name": "Qwen4-35B-A3B", "repo_id": "unsloth/Qwen4-35B-A3B-GGUF"},
          {"name": "ERNIE-5.5-Flash-Preview", "repo_id": "baidu/ERNIE-5.5-Flash-Preview"},
          {"name": "ERNIE-5.5-Flash-Preview", "repo_id": "baidu/ERNIE-5.5-Flash-Preview-FP8"}]
    got = _run([
        {"kind": "ftmodel", "name": "inkling", "mdList": md,
         "dlReq": {"repo_id": "unsloth/Inkling-2-Mini-GGUF"}},
        {"kind": "ftmodel", "name": "qwen", "mdList": md,
         "dlReq": {"repo_id": "RadixArk/Qwen3.8-Flash-Next-NVFP4"}},
        {"kind": "ftmodel", "name": "qwen4_nvfp4", "mdList": md,
         "dlReq": {"repo_id": "RadixArk/Qwen4-35B-A3B-NVFP4"}},
        {"kind": "ftmodel", "name": "qwen4_gguf", "mdList": md,
         "dlReq": {"repo_id": "unsloth/Qwen4-35B-A3B-GGUF"}},
        {"kind": "ftmodel", "name": "ernie", "mdList": md,
         "dlReq": {"repo_id": "baidu/ERNIE-5.5-Flash-Preview"}},
        {"kind": "ftmodel", "name": "ernie_fp8", "mdList": md,
         "dlReq": {"repo_id": "baidu/ERNIE-5.5-Flash-Preview-FP8"}},
        {"kind": "ftmodel", "name": "unknown", "mdList": md,
         "dlReq": {"repo_id": "someone/Unknown-Model"}},
        {"kind": "ftmodel", "name": "local", "mdList": md, "dlReq": None, "job": None,
         "modelPath": "/data/snap/abc", "localList": [
             {"repo_id": "unsloth/Inkling-2-Mini-GGUF", "snapshot": "/data/snap/abc"}]},
        {"kind": "ftmodel", "name": "gguf_repo_name", "mdList": [],
         "dlReq": {"repo_id": "org/Qwen3.8-Flash-Next-GGUF"}},
    ])
    assert got["inkling"]["mi"] == {"name": "Inkling-2-Mini", "repo": "unsloth/Inkling-2-Mini-GGUF",
                                    "ple": False, "pleGiB": 0, "inkling": True, "ernie": False, "known": True}
    # Qwen3.8-Flash-Next (qwen4_exp) と Qwen4-35B-A3B (qwen4_moe) は両方 PLE 搭載。
    # テーブルサイズだけ違う (Flash-Next 約48GiB / Qwen4-35B-A3B 約19GiB) → pleGiB で出し分ける
    assert got["qwen"]["mi"]["ple"] is True and got["qwen"]["mi"]["inkling"] is False
    assert got["qwen"]["mi"]["pleGiB"] == 48
    assert got["qwen4_nvfp4"]["mi"]["ple"] is True and got["qwen4_nvfp4"]["mi"]["pleGiB"] == 19
    assert got["qwen4_gguf"]["mi"]["ple"] is True and got["qwen4_gguf"]["mi"]["pleGiB"] == 19
    # ERNIE 5.5 (本家 / -FP8 兄弟) は ernie 家系 (KV bf16 固定・TP1 専用・投機非対応)
    assert got["ernie"]["mi"] == {"name": "ERNIE-5.5-Flash-Preview",
                                  "repo": "baidu/ERNIE-5.5-Flash-Preview",
                                  "ple": False, "pleGiB": 0, "inkling": False, "ernie": True, "known": True}
    assert got["ernie_fp8"]["mi"]["ernie"] is True and got["ernie_fp8"]["mi"]["known"] is True
    # 表に無い repo は known=false (質問を絞らない保守側)。repo 名からの家系判定は効く
    assert got["unknown"]["mi"]["known"] is False
    assert got["unknown"]["mi"]["ple"] is False and got["unknown"]["mi"]["inkling"] is False
    assert got["unknown"]["mi"]["ernie"] is False
    # 済みモデル採用 (job/dlReq 無し) は model_path → スキャン一覧で repo を復元
    assert got["local"]["mi"]["inkling"] is True and got["local"]["mi"]["known"] is True
    assert got["gguf_repo_name"]["mi"]["ple"] is True


def test_inkling_kv_recommends_int8_over_fp8():
    """Inkling-2-Mini は K/V が L2・RMS 正規化済み — int8 (一様量子化) が fp8 より高精度。
    環境非依存のモデル固有推奨 (GPU 不明でも int8)。他家系の fp8 推奨は変わらない。"""
    ink = {"inkling": True, "ple": False, "known": True}
    got = _run([
        {"kind": "rec", "name": "ink_tight", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(), "engine": None, "model": ink},
        {"kind": "rec", "name": "ink_ampble", "backend": "freetoken-fork",
         "sys": _hw([_gpu(96, cc=9.0)]), "sel": _sel(), "engine": None, "model": ink},
        {"kind": "rec", "name": "ink_no_gpu", "backend": "freetoken-fork",
         "sys": None, "sel": _sel(), "engine": None, "model": ink},
        {"kind": "rec", "name": "qwen_tight", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(), "engine": None,
         "model": {"inkling": False, "ple": True, "known": True}},
    ])
    assert got["ink_tight"]["rec"]["kv"] == "int8"
    assert "正規化" in got["ink_tight"]["why"]["kv"]
    assert got["ink_ampble"]["rec"]["kv"] == "int8"
    assert got["ink_no_gpu"]["rec"]["kv"] == "int8"
    assert got["qwen_tight"]["rec"]["kv"] == "fp8"   # 他家系の環境ベース推奨は不変


def test_inkling_kernel_and_multi_gpu_recommendations():
    """Inkling-2-Mini: GGML カーネルは CUDA 推奨 (NVIDIA)。2 枚以上なら複数 GPU 方式は
    TP 推奨 (エキスパート分割で VRAM 節約)。1 枚 / 他家系にはこれらの推奨を出さない。"""
    ink = {"inkling": True, "ple": False, "known": True}
    got = _run([
        {"kind": "rec", "name": "ink_2gpu", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0), _gpu(24, cc=12.0, index="1")]),
         "sel": _sel(), "engine": None, "model": ink},
        {"kind": "rec", "name": "ink_1gpu", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(), "engine": None, "model": ink},
        {"kind": "rec", "name": "qwen_2gpu", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0), _gpu(24, cc=12.0, index="1")]),
         "sel": _sel(), "engine": None, "model": {"inkling": False, "ple": True, "known": True}},
    ])
    assert got["ink_2gpu"]["rec"]["kern"] == "cuda"
    assert got["ink_2gpu"]["rec"]["tp"] == "tp"
    assert "分割" in got["ink_2gpu"]["why"]["tp"]
    assert got["ink_1gpu"]["rec"]["kern"] == "cuda"
    assert got["ink_1gpu"]["rec"]["tp"] is None      # 1 枚では複数 GPU 方式を推奨しない
    assert got["qwen_2gpu"]["rec"]["kern"] is None
    assert got["qwen_2gpu"]["rec"]["tp"] is None


def test_ernie_kv_is_bf16_fixed_and_moe_offload_only():
    """ERNIE 5.5: KV は bf16 固定 (pool が量子化形式を持たない) なので環境によらず
    auto (エンジン既定 = bf16)。エキスパートは offload 専用なので auto ではなく offload 推奨。
    他家系の環境ベース推奨 (fp8 / auto) は変わらない。"""
    er = {"ernie": True, "inkling": False, "ple": False, "known": True}
    got = _run([
        {"kind": "rec", "name": "er_tight", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(), "engine": None, "model": er},
        {"kind": "rec", "name": "er_ample", "backend": "freetoken-fork",
         "sys": _hw([_gpu(96, cc=9.0)]), "sel": _sel(), "engine": None, "model": er},
        {"kind": "rec", "name": "er_no_gpu", "backend": "freetoken-fork",
         "sys": None, "sel": _sel(), "engine": None, "model": er},
        {"kind": "rec", "name": "qwen_tight", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(), "engine": None,
         "model": {"ernie": False, "inkling": False, "ple": True, "known": True}},
    ])
    for nm in ("er_tight", "er_ample", "er_no_gpu"):
        assert got[nm]["rec"]["kv"] == "auto"
        assert "bf16" in got[nm]["why"]["kv"]
    assert got["er_tight"]["rec"]["moe"] == "offload"
    assert "offload" in got["er_tight"]["why"]["moe"]
    assert got["qwen_tight"]["rec"]["kv"] == "fp8"     # 他家系は不変
    assert got["qwen_tight"]["rec"]["moe"] == "auto"


def test_ernie_kv_bytes_use_dsa_slab_cost_model():
    """ERNIE 5.5 の KV 予算は実コスト目安 ≒48KB/token (全履歴 DSA slab 8.4KB +
    HCA window/圧縮/state ring・既定 swa 比 0.2)。汎用 bf16 目安 (96KiB) の半分で、
    24GB カードなら 512K まで収まる推奨になる (汎用目安だと 256K 止まり)。"""
    er = {"ernie": True, "inkling": False, "ple": False, "known": True}
    got = _run([
        {"kind": "kvbytes", "name": "ernie_bf16", "kv": "auto", "model": er},
        {"kind": "kvbytes", "name": "ernie_fp8_sel", "kv": "fp8", "model": er},
        {"kind": "kvbytes", "name": "plain_bf16", "kv": "auto"},
        {"kind": "rec", "name": "er_ctx", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(ctx="131072", kv="auto", par="1"),
         "engine": None, "model": er},
        {"kind": "rec", "name": "plain_ctx", "backend": "freetoken-fork",
         "sys": _hw([_gpu(24, cc=12.0)]), "sel": _sel(ctx="131072", kv="auto", par="1"),
         "engine": None, "model": {"ernie": False, "inkling": False, "ple": True, "known": True}},
    ])
    assert got["ernie_bf16"]["bytes"] == 48 * 1024
    assert got["ernie_fp8_sel"]["bytes"] == 48 * 1024   # KV 形式の選択に関わらず bf16 固定
    assert got["plain_bf16"]["bytes"] == 96 * 1024
    assert got["er_ctx"]["rec"]["ctx"] == "524288"
    assert got["plain_ctx"]["rec"]["ctx"] == "262144"


def test_llm_server_kv_recommendation_uses_int8_for_long_context_or_tight_vram():
    """llm-server は grouped-64 int8 KV を採用 (fp8 は非対応)。
    24GB 級のタイト VRAM、または 96GB でも 128K〜262K 以上の長文では int8 を推奨し、
    96GB + 32K の余裕構成では auto (既定 FP16) を推奨する。"""
    got = _run([
        {"kind": "rec", "name": "pro6000_262k", "backend": "llm-server",
         "sys": _hw([_gpu(96, cc=12.0)], ram_gib=128),
         "sel": _sel(ctx="262144", kv="auto", par="6"), "engine": None},
        {"kind": "rec", "name": "pro6000_32k", "backend": "llm-server",
         "sys": _hw([_gpu(96, cc=12.0)], ram_gib=128),
         "sel": _sel(ctx="32768", kv="auto", par="4"), "engine": None},
        {"kind": "rec", "name": "pro4000_32k", "backend": "llm-server",
         "sys": _hw([_gpu(24, cc=12.0)], ram_gib=247),
         "sel": _sel(ctx="32768", kv="auto", par="4"), "engine": None},
    ])
    assert got["pro6000_262k"]["rec"]["kv"] == "int8"
    assert got["pro6000_32k"]["rec"]["kv"] == "auto"
    assert got["pro4000_32k"]["rec"]["kv"] == "int8"


def test_basalt_nvfp4_and_k8v5_kv_bytes_and_muse_1m_recommendation():
    """nvfp4 / fp4 は 4-bit (24 KiB/tok)、k8v5 は 44 KiB/tok で予算計算する。
    Muse Glimmer 1.5 で nvfp4 を選んだとき、実機 24GB 1 枚 (24467 MiB) では 512K 推奨、
    2 枚 split (48GB) や 32GB カードでは 1M (1048576) が推奨される。"""
    muse = {"family": "museglimmer", "kv": ["fp16", "int8", "fp8", "nvfp4"],
            "ctxMax": 1048576, "pleGiB": 0, "known": True}
    hw2 = _hw([{"index": "0", "name": "RTX PRO 4000", "mem_total_mib": 24467, "compute_cap": "12.0"},
               {"index": "1", "name": "RTX PRO 4000", "mem_total_mib": 24467, "compute_cap": "12.0"}])
    got = _run([
        {"kind": "kvbytes", "name": "nvfp4", "kv": "nvfp4", "model": muse},
        {"kind": "kvbytes", "name": "fp4", "kv": "fp4"},
        {"kind": "kvbytes", "name": "k8v5", "kv": "k8v5"},
        {"kind": "rec", "name": "muse_1gpu", "backend": "basalt", "sys": hw2,
         "sel": _sel(ctx="1048576", kv="nvfp4", par="4", gpu="0"), "engine": None, "model": muse},
        {"kind": "rec", "name": "muse_2gpu", "backend": "basalt", "sys": hw2,
         "sel": _sel(ctx="1048576", kv="nvfp4", par="4", gpu="all"), "engine": None, "model": muse},
        {"kind": "rec", "name": "muse_5090", "backend": "basalt", "sys": _hw([_gpu(32, cc=12.0)]),
         "sel": _sel(ctx="1048576", kv="nvfp4", par="4", gpu="0"), "engine": None, "model": muse},
    ])
    assert got["nvfp4"]["bytes"] == 24 * 1024
    assert got["fp4"]["bytes"] == 24 * 1024
    assert got["k8v5"]["bytes"] == 44 * 1024
    assert got["muse_1gpu"]["rec"]["ctx"] == "524288"
    assert got["muse_2gpu"]["rec"]["ctx"] == "1048576"
    assert got["muse_5090"]["rec"]["ctx"] == "1048576"
