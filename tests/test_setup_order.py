"""セットアップ画面の順序統一 (FreeToken 基準) の回帰テスト。

プロファイル編集 (起動パラメータ) のセクション順は以前「フィールドリストでの
初出順」だったため、項目を追加するたびにバックエンドごとに順序がずれていた:
  - llama.cpp の exec (実行エンジン・最適化) が server より後に出ていた
  - sglang の --admin-api-key が section 省略で model セクションに混入していた
  - basalt の --max-context / --kv が section 省略 + parallel の後ろの宣言だった
SECTION_ORDER (FreeToken のセットアップ基準) で全バックエンドを統一する。

セットアップウィザード (/setup) の ③ 稼働設定も同じ基準で揃える:
  - 質問順は ctx → out → kv → moe → ple → kern → tp → par → vis の固定順 (定義側の並びに依存しない)
  - freetoken (upstream) の RUNCFG 欠落で ③④ が丸ごとスキップされ、
    プロファイルが作られない状態を fork と同じ導線に直す
"""
from __future__ import annotations

import re
from pathlib import Path

from llm_launcher.backends import (BACKENDS, SECTIONS_JA, SECTION_ORDER,
                                   load_table, sections_order)
from llm_launcher.installer import INSTALL_SPECS

ROOT = Path(__file__).resolve().parents[1]
WIZARD_JS = (ROOT / "src" / "llm_launcher" / "static" / "setup.js").read_text("utf-8")


def _runcfg_block(bid: str) -> str:
    """RUNCFG の 1 バックエンド分の定義ブロックを取り出す。"""
    m = re.search(r'"%s": \{(.*?)\} \},' % re.escape(bid), WIZARD_JS, re.S)
    assert m, f"RUNCFG に {bid} が無い"
    return m.group(1)


# ---------------------------------------------------------------- セクション順 (編集画面)

def test_freetoken_defines_the_baseline_order():
    assert sections_order(BACKENDS["freetoken"]) == [
        "model", "parallel", "sched", "cache", "exec", "server", "tools", "logs"]
    # fork は基底と同じ並び (追加項目は各セクションの末尾に入る)
    assert sections_order(BACKENDS["freetoken-fork"]) == sections_order(BACKENDS["freetoken"])


def test_every_backend_follows_the_canonical_order():
    """全バックエンドのセクション順は SECTION_ORDER の部分列 ( FreeToken 基準)。
    かつフィールドが持つセクションはすべて表示順に含まれる (取りこぼし無し)。"""
    for bid, b in BACKENDS.items():
        order = sections_order(b)
        present = {f.get("section", "model") for f in b["fields"]}
        assert order == [s for s in SECTION_ORDER if s in present], bid
        assert set(order) == present, bid


def test_llamacpp_exec_before_server():
    order = sections_order(BACKENDS["llamacpp"])
    assert order.index("exec") < order.index("server")


def test_sglang_admin_api_key_is_a_server_field():
    f = next(f for f in BACKENDS["sglang"]["fields"] if f["key"] == "admin_api_key")
    assert f["section"] == "server"


def test_basalt_context_and_kv_are_explicit_model_fields():
    fields = BACKENDS["basalt"]["fields"]
    for key in ("max_context", "kv"):
        f = next(f for f in fields if f["key"] == key)
        assert f["section"] == "model", key
    # 宣言順も表示順と同じ (model ブロックが parallel より前にまとまる)
    keys = [f["key"] for f in fields]
    assert keys.index("max_context") < keys.index("gpu")
    assert keys.index("kv") < keys.index("gpu")


def test_sections_ja_covers_the_canonical_order():
    assert set(SECTIONS_JA) == set(SECTION_ORDER)


# ---------------------------------------------------------------- ウィザード (③ 稼働設定)

def test_wizard_question_order_is_fixed():
    """描画 / 補足 / 保存の 3 ループとも同じ固定順 (FreeToken 基準の
    ctx → out → kv → moe → ple → kern → tp → par → vis)。定義オブジェクトの並び順には依存しない。"""
    assert WIZARD_JS.count('for (const id of ["ctx", "out", "kv", "moe", "ple", "kern", "tp", "par", "vis"])') == 3


def test_wizard_covers_every_installable_backend():
    """UI インストールできるバックエンドは全て ③ 稼働設定の質問セットを持つ。
    欠落すると ③④ がスキップされ、プロファイルも作られない。"""
    for bid in INSTALL_SPECS:
        _runcfg_block(bid)


def test_wizard_asks_gpu_split_where_the_engine_has_it():
    """FreeToken 基準の GPU 分割質問は、エンジンが複数 GPU に対応するバックエンド全てで出す。
    strata は layer split (config の gpu)、basalt はカード選択 (gpu。tensor parallel は
    価格評価のみで未実装 = 質問は TP 数ではなくカード選択)、maya/sglang/vllm は TP。"""
    for bid, key in (("strata", "gpu_split"), ("basalt", "gpu"), ("maya", "tp"),
                     ("sglang", "tp_size"), ("vllm", "tensor_parallel_size")):
        assert f'key: "{key}"' in _runcfg_block(bid), bid
    # strata / basalt の GPU 質問は 2 枚以上のときだけ描画する
    assert 'sec.flag === "gpu" && (W.cfgArgs.gpus || []).length < 2' in WIZARD_JS
    assert 'sec.gpusFrom === "system" && (W.sysGpus || []).length < 2' in WIZARD_JS


def test_llamacpp_editor_exposes_engine_multi_gpu_flags():
    """common/arg.cpp に実在する multi-GPU ノブを編集画面が出すこと
    (2026-11-11 のコード監査: 正表にはあるのに UI に無かった)。"""
    fields = {f["key"]: f for f in BACKENDS["llamacpp"]["fields"]}
    for key in ("device", "split_mode", "tensor_split", "main_gpu"):
        assert key in fields, key
        assert fields[key]["section"] == "parallel"
        assert fields[key]["default_on"] is False   # エンジン既定を上書きしない
    assert fields["split_mode"]["type"] == "select"
    assert "tensor" in fields["split_mode"]["options"]


def test_wizard_freetoken_matches_the_fork_flow():
    up, fork = _runcfg_block("freetoken"), _runcfg_block("freetoken-fork")
    # fork と同じ導線: 起動 JSON 再生成 + モデル解決
    assert "regen: true" in up and "model: true" in up
    # 質問は fork の部分集合で、相対順は同じ (ctx → out → tp → par)
    up_keys = re.findall(r'key: "(\w+)"', up)
    fork_keys = re.findall(r'key: "(\w+)"', fork)
    assert up_keys == [k for k in fork_keys if k in up_keys]
    assert up_keys == ["num_tokens", "max_output_tokens", "tp_size", "max_running_requests"]
    # upstream に実在するフラグだけを聞く (--tp-size は alias なので別名も込みで判定)
    tbl = load_table("freetoken")
    known = set(tbl)
    for spec in tbl.values():
        known.update((spec or {}).get("aliases", []))
    flags = {f["key"]: f["flag"] for f in BACKENDS["freetoken"]["fields"]}
    for k in up_keys:
        flag = flags[k]
        assert flag in known, flag
    # --kv-cache-dtype は fork 独自 (upstream 正表に無い) ので聞かない
    assert "kv_cache_dtype" not in up_keys
    assert "--kv-cache-dtype" not in tbl
    assert "kv_cache_dtype" in fork_keys


def test_wizard_fork_asks_expert_and_ple_placement():
    """fork の ③ はエキスパート配置 (--moe-strategy) と PLE 配置 (--ple-backend) を聞く。
    選択肢はエンジン正表に実在する値だけ (gpu は fork 独自の PLE VRAM 常駐)。
    upstream はこの 2 問を出さない (fork の VRAM 常駐 PLE を持たないため)。"""
    fork = _runcfg_block("freetoken-fork")
    assert 'key: "moe_strategy"' in fork
    assert 'key: "ple_backend"' in fork
    # KV の後 / GPU 分割の前に置く (メモリ配置の質問はひとまとまり)
    assert fork.index('key: "kv_cache_dtype"') < fork.index('key: "moe_strategy"') \
        < fork.index('key: "ple_backend"') < fork.index('key: "tp_size"')
    tbl = load_table("freetoken-fork")
    for const, flag, want in (("CF_MOE_FT", "--moe-strategy", ["auto", "offload", "fused"]),
                              ("CF_PLE_FT", "--ple-backend", ["disk", "pinned", "gpu"])):
        m = re.search(r'const %s = \[(.*?)\];' % const, WIZARD_JS, re.S)
        assert m, f"{const} が無い"
        vals = re.findall(r'\["(\w+)"', m.group(1))
        assert vals == want
        assert set(vals) <= set(tbl[flag]["choices"]), flag
    up = _runcfg_block("freetoken")
    assert 'key: "moe_strategy"' not in up and 'key: "ple_backend"' not in up


def test_wizard_fork_hides_ple_for_non_ple_models_and_names_quant():
    """PLE 非搭載と判明しているモデル (Inkling 等) には PLE 配置を聞かない (表に無い
    不明 repo は保守側に残す)。GGUF はプロファイル名既定を選択ファイル単位にする
    (全量子化が 1 repo にまとまるため。basename から .gguf を除く)。"""
    assert "if (W.ftModel.known && !W.ftModel.ple) delete cfg.ple;" in WIZARD_JS
    assert "W.ftModel = ftModelInfo(W.dlReq, W.job, W.mdList" in WIZARD_JS
    # ファイル単位の命名 (DL 選択 / 済みスナップショット)
    assert "gguf = ggufBase(g.name)" in WIZARD_JS
    assert "allow_patterns: pats, gguf," in WIZARD_JS
    assert 'return String(W.dlReq.gguf || "") || String(W.dlReq.repo_id).split("/").pop();' in WIZARD_JS
    # 済み一覧は GGUF をファイル単位に展開済み (ggufFile 持ち) — 名前は選択ファイル自身から。
    # repo 全体の gguf 一覧を見ると複数量子化で一意判定に失敗する (2026-11-24 報告の実害)
    assert 'const gguf = m.ggufFile ? ggufBase(m.snapshot) : (bs.length === 1 ? bs[0] : "");' in WIZARD_JS
    assert "const bs = ggufTextBases(m.gguf);" in WIZARD_JS
    assert 'gguf: bs.length === 1 ? bs[0] : ""' not in WIZARD_JS
    # drafter sidecar はモデル択に出さない
    assert '.filter(g => !/^(dspark|mtp)-/i.test(String(g.name).split("/").pop()))' in WIZARD_JS


def test_wizard_inkling_asks_gpu_mode_and_kernel():
    """Inkling-2-Mini の ③: 複数 GPU 方式 (1枚 / TP / layer split) と GGML カーネル
    (CUDA / Vulkan) を聞く。方式は --tp-size + FREETOKEN_LAYER_SPLIT、カーネルは
    FREETOKEN_GGML_BACKEND へ導出 (env 書き込み。values ではない)。他家系には出さない。"""
    fork = _runcfg_block("freetoken-fork")
    assert 'key: "ggml_backend"' in fork and 'envKey: "FREETOKEN_GGML_BACKEND"' in fork
    # 複数 GPU 方式の質問定義 (renderConfig の Inkling 出し分け) と導出
    assert 'key: "gpu_mode"' in WIZARD_JS and "inkGpus: true" in WIZARD_JS
    assert '["split", "Layer split (2枚)", ""]' in WIZARD_JS
    assert 'if (el.value === "split") env.FREETOKEN_LAYER_SPLIT = "1";' in WIZARD_JS
    assert 'vals.tp_size = el.value === "1" ? "1" : "2";' in WIZARD_JS
    assert "if (sec.envKey) {" in WIZARD_JS and "env[sec.envKey] = el.value;" in WIZARD_JS
    # 出し分け: Inkling かつ 2 枚以上で GPU 方式 / 1 枚なら GPU 質問なし / 非 Inkling はカーネル質問なし
    assert "if (W.ftModel.inkling) {" in WIZARD_JS
    assert "if ((W.sysGpus || []).length >= 2) {" in WIZARD_JS
    assert "} else delete cfg.tp;" in WIZARD_JS
    assert "} else delete cfg.kern;" in WIZARD_JS
    # 現在値の復元 (tp_size + env が正)
    assert 'curs.kern = (p.env || {}).FREETOKEN_GGML_BACKEND === "vulkan" ? "vulkan" : "cuda";' in WIZARD_JS


def test_wizard_ernie_hides_kv_and_tp_questions():
    """ERNIE 5.5 の ③: KV は bf16 固定 (pool が量子化形式を持たず --kv-cache-dtype は
    起動時に拒否)・TP=1 専用 (MXFP4 エキスパートは offload 専用) なので、KV 形式と
    GPU 分割の質問自体を出さない。ctx には全履歴 DSA slab の予算注意を足す。"""
    assert "if (W.ftModel.ernie) {" in WIZARD_JS
    assert "delete cfg.kv; delete cfg.tp;" in WIZARD_JS
    assert "約8.4KB/token" in WIZARD_JS
    # 家系判定は ftModelInfo (docs/models.md 表 / repo 名) — inkling と同じ導線
    assert "ernie: /ernie/i.test(src)" in WIZARD_JS


def test_wizard_qwen4_family_shows_ple_with_table_size():
    """Qwen4 家系 (Qwen3.8-Flash-Next = qwen4_exp / Qwen4-35B-A3B = qwen4_moe) は
    PLE 搭載なので ③ に PLE 配置の質問を出す。テーブルサイズは model.pleGiB で
    出し分ける (Flash-Next 約48GiB / Qwen4-35B-A3B 約19GiB) — 推奨の why に出る。"""
    # 家系判定は ftModelInfo (docs/models.md 表 / repo 名) — qwen4 / qwen3.8-flash を拾う
    assert "const qwen4 = /qwen4|qwen3\\.8-flash/i.test(src);" in WIZARD_JS
    assert "/qwen4-35b/i.test(src) ? 19 : (qwen4 ? 48 : 0)" in WIZARD_JS
    # PLE 推奨は model.pleGiB の目安を使う (約48GiB 固定ではない)
    assert "const pleNote = model && model.pleGiB ? `約${model.pleGiB}GiB` : \"約48GiB\";" in WIZARD_JS
    # PLE 非搭載と判明しているモデルには PLE 配置を聞かない (既存の出し分けは維持)
    assert "if (W.ftModel.known && !W.ftModel.ple) delete cfg.ple;" in WIZARD_JS


# ---------------------------------------------------------------- ダウンロード択の取得済みガード

def test_wizard_download_list_greys_downloaded_models():
    """ダウンロードするモデルの一覧で取得済みは選択不可 (グレー)。
    済みモデルは「ダウンロード済みのモデルを使う」側で選ぶ — 再ダウンロードの
    誤起動防止 (2026-11-16 報告: 取得済みがダウンロード択で選べてしまった)。"""
    assert "const haveRepo = r => mdLocal.some(x => x.repo_id === r);" in WIZARD_JS
    assert '${got ? " disabled" : ""}' in WIZARD_JS
    assert " — ダウンロード済み" in WIZARD_JS
    # 一覧の先頭が取得済みでも最初の未取得を選ぶ
    assert "const firstAvail = ms.findIndex(m => !haveRepo(m.repo_id));" in WIZARD_JS
    # 開始ボタンはグレー選択を弾く (表パネル / 汎用一覧の両方)
    assert "!!(sizeOpt && sizeOpt.disabled)" in WIZARD_JS
    assert "!!(selOpt && selOpt.disabled)" in WIZARD_JS
    # 表パネル (Strata / Maya) の既存グレーも維持 (Hy4-Flash の fits=false も選択不可)
    assert '${mdStFull(m) || unpub || nofit ? " disabled" : ""}' in WIZARD_JS


def test_wizard_basalt_recommends_ple_ram_and_skips_it_without_a_table():
    """③ の PLE 配置: 表を搭載する家系だけ質問し (持たない家系に --ple-io はエンジンが
    起動を拒否する)、RAM に表分+64GiB の空きが有る環境だけ ram を推奨する
    (2026-12-07 の Hy4-flash stall — Engram 層の 4 KiB ランダム読みが SSD 待ちで
    --stall-seconds 60 s を超えた)。"""
    assert "function bsPleGiB(fam, src)" in WIZARD_JS
    assert "if (fam === \"hy4flash\") return 59;" in WIZARD_JS
    assert "if (fam === \"deepseek41\") return 0;" in WIZARD_JS
    assert "if (fam === \"qwen4exp\") return /qwen4-?35b/i.test(s) ? 19 : 48;" in WIZARD_JS
    assert 'if (cfg.ple && !W.bsModel.pleGiB) delete cfg.ple;' in WIZARD_JS
    assert 'rec.ple = hw.ramGiB >= model.pleGiB + 64' in WIZARD_JS
    assert 'v: "ram"' in WIZARD_JS
    # RAM に載る箱では SSD (direct) を選択肢から外す = ランチャー側の蓋
    # (direct は 4 KiB ランダム読み 256 スレッドで 60 秒 stall の実測 2026-12-12)
    assert "const pleRam = !!(W.hw && W.hw.ramGiB >= W.bsModel.pleGiB + 64);" in WIZARD_JS
    assert 'opts: pleRam ? [["ram", "RAM に取り込む", "推奨"]] : CF_PLE_BS' in WIZARD_JS
    # FreeToken の disk/pinned/gpu (--ple-backend) とは別リスト (basalt は VRAM 常駐なし)
    assert 'const CF_PLE_BS = [["", "SSD から読む (エンジン既定)", "既定"]' in WIZARD_JS

def test_wizard_basalt_filters_kv_and_context_by_family():
    """Basalt の ③: --kv の受け入れ値と --max-context の上限はアーキテクチャ家系ごとに
    違い、エンジンが起動時に不正値を拒否する (Hy4-flash に --kv int8 は "--kv int8: the
    latent caches are fp16 (the default) or fp8"、Qwen3.8-27B の 512K は "beyond the
    model's 262144" で exit 2 — 2026-12-07 実測)。② で選んだモデルから家系を判定して
    選択肢そのものを出し分け、不相応な保存値は推奨へ戻す。"""
    assert "function bsFamily(src)" in WIZARD_JS and "function bsModelInfo(" in WIZARD_JS
    assert 'if (W.backend === "basalt") {' in WIZARD_JS
    assert "W.bsModel = bsModelInfo(W.dlReq, W.job, W.mdList, (p.values || {}).model, mdLocal);" in WIZARD_JS
    # 受け入れ値は clone の docs/models/index.md / adapter の検証と同じ集合
    assert 'hy4flash:   ["fp16", "fp8"]' in WIZARD_JS
    assert 'deepseek41: ["fp8", "fp16"]' in WIZARD_JS
    # v0.10: qwen4exp の q4_0 は廃止 (docs/models/index.md の --kv 行)
    assert 'qwen4exp:   ["fp16", "int8", "nvfp4", "k8v4", "k8v5"]' in WIZARD_JS
    assert 'inkling2:   ["fp16", "fp8", "int8", "nvfp4"]' in WIZARD_JS
    # v0.10 で増えた家系 (Mistral 5 Nano / Muse Glimmer 1.5)
    assert 'mistral5:   ["fp8", "int8"]' in WIZARD_JS
    assert 'museglimmer: ["fp16", "int8", "fp8", "nvfp4"]' in WIZARD_JS
    # 1 系列専用の家系は --max-running を拒否するので並列の質問を出さない
    assert 'const BS_SINGLE_SEQ = new Set(["glm5next", "mistral5"]);' in WIZARD_JS
    assert "if (cfg.par && BS_SINGLE_SEQ.has(W.bsModel.family)) delete cfg.par;" in WIZARD_JS
    # 学習長を超えるコンテキスト選択肢は描画しない (超えは --rope-scaling yarn が要る)
    assert "const BS_CTX_MAX = { qwen35: 262144, gemma4: 262144 };" in WIZARD_JS
    assert "cfg.ctx.opts.filter(o => Number(o[0]) <= cap)" in WIZARD_JS
    # ② で家系を乗り換えた残骸 (Hy4-flash に q4_0 等) は「現在の値」として据え置かない
    assert "if (cfg.kvBase && curs.kv && cfg.kvBase.indexOf(curs.kv) < 0)" in WIZARD_JS
    # 推奨も家系集合からだけ選ぶ (Hy4-flash に int8 を推奨しない)
    assert "const ok = (model && model.kv) || [\"fp16\", \"int8\"];" in WIZARD_JS
    assert 'else if (backend === "basalt")' in WIZARD_JS
    assert 'backend === "strata" || backend === "maya" || backend === "basalt"' not in WIZARD_JS


def test_wizard_basalt_gpu_defaults_to_one_card():
    """セットアップ ③ の GPU 選択肢は単一カードを既定にする (2026-12-07 報告:
    セットアップで作成しても起動できない)。v0.7.0 は gpu "auto" を拒否し、複数カードは
    gpu-mode を必須にする上、家系ごとに受け入れが違う — Qwen4-35B-A3B は all+peer で
    「GPU 1 ... would hold nothing: the main card holds every expert; use gpu 0」 exit 1。
    全カード / 一覧は明示選択だけ。"""
    assert 'cfg.tp.gpusFrom === "system"' in WIZARD_JS
    assert 'const opts = idx.slice(0, 1).map(i => [i, `GPU ${i} のみ`, "既定"]);' in WIZARD_JS
    assert 'opts.push(["all", "全カード (all)", ""]);' in WIZARD_JS
    # 既定 all はもう置かない
    assert '["all", "全カード", "既定"]' not in WIZARD_JS


def test_wizard_basalt_gpu_mode_follows_the_family():
    """gpu-mode の選択肢は ② の家系で出し分ける (範囲外はエンジンが起動を拒否する:
    GLM-5.2B は split 非対応、Qwen4-35B-A3B は peer で 2 枚目が「would hold nothing」)。
    家系不明は従来どおり両方式 (既定が単一カードなので明示選択になる)。"""
    assert "const BS_GPU_MODE = {" in WIZARD_JS
    assert "glm5next:   { peer: 2, split: false }," in WIZARD_JS
    assert "qwen4exp:   { peer: 4, split: 8, tensor: 2 }," in WIZARD_JS
    assert "mistral5:   { peer: 6, split: false, tensor: 2 }," in WIZARD_JS
    assert "museglimmer: { peer: false, split: 8 }," in WIZARD_JS
    assert "const gm = BS_GPU_MODE[W.bsModel.family] || { peer: 8, split: 8 };" in WIZARD_JS
    # 家系判定 (W.bsModel 代入) より後に gpuMode の出し分けがなければならない
    assert WIZARD_JS.index("W.bsModel = bsModelInfo(") < WIZARD_JS.index(
        "const gm = BS_GPU_MODE[W.bsModel.family]")


def test_editor_json_mode_hides_form_and_release_unlinks():
    """編集画面の Basalt JSON 主体モード: --config が繋がっている間はフォーム項目を
    隠し (二重の正を作らない)、解除は on.config=false で --config 自体を外す
    (FreeToken fork の「解除 = JSON を使わない」と同じ作法)。"""
    js = (ROOT / "src/llm_launcher/static/js/views/editor.js").read_text("utf-8")
    assert "basaltJsonRelease" in js and "basaltJsonSave" in js
    assert 'S.editing.on.config = false;' in js
    # JSON 主体のときフォームは接続項目 (host/port) だけにする
    assert 'minimalFields' in js
    assert '"basalt"' in js
