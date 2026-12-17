/* ===================================================================
   view: models — 全バックエンド横断のモデル管理 (一覧 / ダウンロード / 削除)
   HF キャッシュ / model_data / Strata-data / Maya-data を 1 つの棚卸しに束ねる。
   起動 config JSON (strata-*.json / maya-*.json) はプロファイル側の設定なので
   棚卸しに出さない (管理はプロファイル管理の責務)。
   /api/models のフロントエンド。DL は /api/installs/download (セットアップと同じ
   ジョブ基盤)、削除は DELETE /api/models (サーバー側ガード + 確認ダイアログ)。
   =================================================================== */
"use strict";
VIEWS.models = `
  <section id="view-models" class="view hidden">
    <div class="row" style="margin-bottom:10px">
      <h2 class="view-title" style="margin:0">モデル管理 <span class="muted">全バックエンドのモデルを一覧 / ダウンロード / 削除</span></h2>
      <div class="grow"></div>
      <button class="ghost" onclick="mmRefresh(true)"><svg class=ic aria-hidden=true><use href=#i-refresh /></svg> 再スキャン</button>
      <button class="ghost" onclick="mmPruneOrphans()" title="どのモデルからも参照されなくなった HF キャッシュの blob 実体を削除します">未使用の blob を削除</button>
      <button class="primary" onclick="mmToggleDl()"><svg class=ic aria-hidden=true><use href=#i-download /></svg> モデルをダウンロード</button>
    </div>
    <div class="muted" id="mm-summary" style="font-size:12.5px;margin-bottom:10px"></div>

    <details class="adv hidden" id="mm-dl" data-detailkey="mm-dl">
      <summary><svg class=ic aria-hidden=true><use href=#i-download /></svg>&nbsp;モデルをダウンロード (Hugging Face)</summary>
      <div class="inner">
        <div class="fitem"><label class="f" for="mm-dl-backend">バックエンド (対応モデル一覧と保存先)</label>
          <select id="mm-dl-backend" onchange="mmDlSync()"></select>
          <div class="muted" id="mm-dl-dest" style="font-size:11.5px;margin-top:3px"></div>
        </div>
        <div class="fitem" id="mm-dl-model-wrap"><label class="f" for="mm-dl-model">モデル名から選択</label>
          <select id="mm-dl-model" onchange="mmDlModelPick()"></select>
        </div>
        <div class="fitem hidden" id="mm-dl-quant-wrap"><label class="f" for="mm-dl-quant">量子化種別</label>
          <select id="mm-dl-quant" onchange="mmDlQuantPick()"></select>
          <div class="muted" id="mm-dl-quant-note" style="font-size:11.5px;margin-top:3px"></div>
        </div>
        <div class="fitem"><label class="f" for="mm-dl-repo">リポジトリ ID (直接入力も可)</label>
          <input type="text" id="mm-dl-repo" class="mono" placeholder="org/model-name" oninput="mmDlRepoInput()">
        </div>
        <div class="fitem hidden" id="mm-dl-gguf-wrap"><label class="f" for="mm-dl-gguf">GGUF 取得ファイル</label>
          <select id="mm-dl-gguf"></select></div>
        <label class="switch hidden" id="mm-dl-gguf-mmproj-row" style="margin-top:2px"><input type="checkbox" id="mm-dl-gguf-mmproj" checked><span class="track"></span><span class="lab" style="font-size:12.5px">mmproj (画像入力) も取得</span></label>
        <p class="hint hidden" id="mm-dl-gguf-note" style="font-size:12px;margin:4px 0 0"></p>
        <div class="row" style="gap:10px;flex-wrap:wrap">
          <div class="fitem grow" style="min-width:140px"><label class="f" for="mm-dl-rev">リビジョン (省略可)</label>
            <input type="text" id="mm-dl-rev" class="mono" placeholder="main"></div>
          <div class="fitem grow" style="min-width:140px"><label class="f" for="mm-dl-kbps">速度上限 KB/s (0 = 無制限)</label>
            <input type="number" id="mm-dl-kbps" min="0" value="0"></div>
        </div>
        <div class="fitem"><label class="f" for="mm-dl-patterns">ファイル絞り込み (カンマ区切り・省略可)</label>
          <input type="text" id="mm-dl-patterns" class="mono" placeholder="例: *.gguf (特定の pack だけ取得する場合など)">
        </div>
        <div class="row" style="margin-top:10px">
          <span class="muted" id="mm-dl-note" style="font-size:12px"></span>
          <span class="grow"></span>
          <button class="primary" id="mm-dl-start" onclick="mmDlStart()"><svg class=ic aria-hidden=true><use href=#i-download /></svg> ダウンロード開始</button>
        </div>
        <div class="muted hidden" id="mm-dl-wizard" style="margin-top:10px;font-size:12.5px"></div>
      </div>
    </details>

    <div id="mm-active"></div>

    <div class="row" style="margin:12px 0 10px;gap:8px">
      <input type="text" id="mm-q" class="grow" style="min-width:140px" placeholder="モデル名 / リポジトリ ID / パスで絞り込み" oninput="S.mm.q=this.value;renderModels()">
      <select id="mm-parent" style="width:auto" title="グループ化の基準" onchange="S.mm.parent=this.value;mmSaveParent();renderModels()">
        <option value="family">グループ: モデル名</option>
        <option value="backend">グループ: バックエンド</option>
        <option value="quant">グループ: 量子化</option>
      </select>
      <select id="mm-sort" style="width:auto" onchange="S.mm.sort=this.value;renderModels()">
        <option value="mtime">新しい順</option>
        <option value="size">サイズ順</option>
        <option value="name">名前順</option>
      </select>
    </div>
    <div class="filters" id="mm-filters"></div>
    <div class="filters" id="mm-sources"></div>
    <div id="mm-list"></div>

    <h2 class="view-title" style="margin-top:18px">バックエンド別 対応モデル <span class="muted">各バックエンドが対応するモデルと取得状況</span></h2>
    <div id="mm-catalog"></div>
  </section>
`;

/* ---------------- 状態 ---------------- */
// 棚卸しは重みだけ (起動 config JSON = プロファイル側はプロファイル管理で扱う)
const MM_SRC = {
  cache: ["info", "HF キャッシュ"], data: ["purple", "データフォルダ"],
  "strata-data": ["", "Strata-data"], "maya-data": ["", "Maya-data"],
};
function mmInit() {
  if (S.mm) return;
  S.mm = {data: null, loading: false, ts: 0, q: "", backend: "all", source: "all",
          sort: "mtime", parent: mmLoadParent(), dlOpen: false, dlBackend: "", _sig: "", _catSig: "", _actSig: "", _dlFams: []};
  // details の手動開閉を状態へ反映 (renderModels が開閉を強制しないように)
  const d = $("#mm-dl");
  if (d && !d._mmWired) {
    d._mmWired = true;
    d.addEventListener("toggle", () => { S.mm.dlOpen = d.open; });
  }
}
async function mmRefresh(force = false) {
  mmInit();
  if (S.mm.loading) {
    if (force) S.mm._pendingForce = true;
    return;
  }
  if (!force && S.mm.data && Date.now() - S.mm.ts < 60000) return;
  S.mm.loading = true;
  try {
    S.mm.data = await api("/api/models" + (force ? "?refresh=1" : ""));
    S.mm.ts = Date.now();
  } catch (e) {
    if (force) toast("モデル一覧の取得に失敗しました: " + e.message);
  } finally {
    S.mm.loading = false;
    if (S.tab === "models") renderModels();
    if (S.mm._pendingForce) {
      S.mm._pendingForce = false;
      setTimeout(() => mmRefresh(true), 0);
    }
  }
}

/* HF キャッシュの孤立 blob を掃除する。モデル一覧から消しても共有 blob の実体が
   残ることがある (HF 2.x は snapshots → repo blobs → hub/blobs の symlink 列)。
   残っているモデルが参照する blob はサーバー側で守られる。 */
async function mmPruneOrphans() {
  if (!confirm("どのモデルからも参照されていない Hugging Face キャッシュの blob を削除します。\n残っているモデルが使う実体は残ります。続けますか？")) return;
  try {
    const r = await api("/api/models/prune-orphans", {method: "POST", body: {}});
    toast(`未使用の blob を削除しました: ${mmGB(r.freed_bytes || 0)} を解放`);
    S.mm.ts = 0; S.hf = null;
    mmRefresh(true);
  } catch (e) { toast("未使用の blob の削除に失敗しました: " + e.message); }
}

/* ---------------- 描画 ---------------- */
const mmModels = () => (S.mm && S.mm.data && S.mm.data.models) || [];
const mmBackends = () => (S.mm && S.mm.data && S.mm.data.backends) || [];
const mmName = bid => (mmBackends().find(b => b.id === bid) || {}).name
  || (backendById(bid) || {}).name || bid;
const mmGB = b => b == null ? "-" : (b / 2**30 >= 10 ? Math.round(b / 2**30) + " GB" : (b / 2**30).toFixed(1) + " GB");

/* モデル名を「家系」に正規化する: org 部と量子化 / 形式サフィックスを剥がして
   小文字化する。unsloth/Qwen4-35B-A3B-GGUF / RadixArk/Qwen4-35B-A3B-NVFP4 /
   qwen4-35b-a3b-ud-q4_k_xl はすべて qwen4-35b-a3b になる。
   (2026-12-05 報告: 同じモデルが置き場 / 形式ごとに別カードへ分かれていた) */
const MM_FAMILY_SUFFIX_RE = /-(?:gguf|nvfp4|fp8|bf16|mtp|loop|instruct|it|basalt|ud-(?:q|iq)\d+[a-z0-9_]*|(?:q|iq)\d+[a-z0-9_]*)$/i;
const mmBaseName = e => {
  let s = String((e && (e.repo_id || e.name)) || "").trim();
  if (s.includes("/")) s = s.split("/").pop();
  let prev;
  do { prev = s; s = s.replace(MM_FAMILY_SUFFIX_RE, ""); } while (s && s !== prev);
  return s || String((e && e.name) || "");
};
const mmFamilyKey = e => mmBaseName(e).toLowerCase();

/* 3 階層の並び (家系 → バックエンド → 量子化) のキー生成。
   家系 = モデル名 (qwen4-35b-a3b)。バックエンド = そのモデルを読めるエンジン
   (FreeToken (fork) / Strata / vLLM 等 — 置き場 / フォルダ名ではなくタグ)。
   量子化 = UD-Q4_K_XL / NVFP4 / BF16 等。
   「親にするレベル」でどのキーを大枠にするかを選ぶ (S.mm.parent)。
   2026-12-05 報告: 「データフォルダ」いう置き場名は正しくなく、対応バックエンドの
   タグに置き換える。 */
/* エントリの「主バックエンド」タグ: owner (所有バックエンド) があればそれ、無ければ
   対応バックエンドから優先順で 1 つ選ぶ (置き場名ではなくタグを使う)。
   優先: freetoken-fork > strata > strata-fork > freetoken > llamacpp > vllm >
   sglang > maya > basalt (所有者が無い HF キャッシュ等は先頭の互換エンジンに
   寄せる — 全部並べると分裂するため代表 1 つ)。Strata-data は純正 strata を先。 */
const MM_BACKEND_PREF = ["freetoken-fork", "strata", "strata-fork", "freetoken",
  "llamacpp", "llm-server", "vllm", "sglang", "maya", "basalt"];
const mmPrimaryBackend = e => {
  const owner = String(e.owner || "").trim();
  if (owner) return owner;
  const bs = e.backends || [];
  for (const id of MM_BACKEND_PREF) if (bs.includes(id)) return id;
  return bs[0] || "";
};
const mmBackendKey = e => mmPrimaryBackend(e) || "その他";
const mmBackendLabel = e => mmName(mmPrimaryBackend(e)) || mmBackendKey(e);
/* 量子化形式の判定 (2026-12-05 報告: 「本体」は不正確。GGUF も量子化形式があるの
   で GGUF ではなく量子化形式で分ける。量子化がないモデルは BF16 / FP16)。
   優先: Strata pack 名 (qwen4-35b-a3b-ud-q4_k_xl → UD-Q4_K_XL) > GGUF ファイル名
   (UD-Q4_K_M 等) > 名前 suffix (NVFP4 等) > 素の重み (BF16 / FP16 等)。 */
const MM_QUANT_RE = /\b((?:ud-)?(?:q|iq)\d+[a-z0-9_]*|nvfp4|fp8|fp16|bf16|f16|q[2-8](?:_k_[a-z0-9]+)?)\b/i;
const MM_QUANT_ORDER = ["ud-q4_k_xl", "ud-q4_k_m", "ud-q8_k_xl", "ud-iq4_xs", "ud-iq3_xxs",
  "nvfp4", "fp8", "bf16", "fp16", "f16"];
const mmQuantFormat = e => {
  /* 分割済み仮想エントリは _quant をそのまま使う */
  if (e._quant) return e._quant;
  /* 0) LoRA / デルタパック (Qwen4-35B-A3B-Loop 等): 量子化形式ではなく
     ベースモデルの一部分だけを変えるデルタ (2026-12-06 報告: BF16 ラベルが
     誤解を招いた)。safetensors メタデータ (r_lora / r_mix / *_loop_*) を
     サーバー側が e.delta として付けている。 */
  if (e.delta) {
    const k = String(e.delta.kind || "").toLowerCase();
    return k === "loop" ? "Loop デルタ" : "LoRA デルタ";
  }
  /* 1) Strata pack 名から (一番具体的な量子化: qwen4-35b-a3b-ud-q4_k_xl → UD-Q4_K_XL) */
  for (const p of (e.strata_packs || [])) {
    const m = String(p.name || "").match(MM_QUANT_RE);
    if (m) return m[1].toUpperCase();
  }
  /* 2) GGUF ファイル名から (unsloth repo: UD-Q4_K_M/Qwen4-...-UD-Q4_K_M-...gguf) */
  for (const g of (e.gguf || [])) {
    const m = String(g.name || "").match(MM_QUANT_RE);
    if (m) return m[1].toUpperCase();
  }
  /* 2b) Basalt pack ファイル名から (Qwen4-35B-A3B-NVFP4.basalt → NVFP4)。
      .basalt は Basalt 専用 pack で e.basalt に入り、e.name には repo 名
      (jesdga/Qwen4-35B-A3B-Basalt) しか載らないため、ここで pack 名から
      量子化を取る (2026-12-06 報告: NVFP4 pack が BF16 と表示された)。 */
  for (const b of (e.basalt || [])) {
    const m = String(b.name || "").match(MM_QUANT_RE);
    if (m) return m[1].toUpperCase();
  }
  /* 3) エントリ名の suffix (RadixArk--Qwen4-35B-A3B-NVFP4 → NVFP4) */
  let s = String(e.name || "").trim();
  if (s.includes("/")) s = s.split("/").pop();
  const m = s.match(MM_QUANT_RE);
  if (m) return m[1].toUpperCase();
  /* 4) 素の重み (config / shard の dtype): BF16 / FP16。未判定でも「本体」より正確。 */
  const fmt = (e.formats || []).join(" ");
  if (/bf16/i.test(fmt)) return "BF16";
  if (/fp16|f16/i.test(fmt)) return "FP16";
  return "BF16";   // 既定: 量子化なしの素の重みは BF16 (Qwen4 / Flash-Next 等は BF16)
};
/* 後方互換: 量子化のグループ化キー (表示は mmQuantFormat)。 */
const mmQuantKey = e => mmQuantFormat(e);
/* 表示用の量子化ラベル: 量子化形式 (UD-Q4_K_XL / NVFP4 / BF16 等)。 */
const mmQuantLabel = e => mmQuantFormat(e);
/* 作者 / org: repo_id の org 部 (unsloth / RadixArk 等)。タイトルには出さず、
   枠内の詳細 (details) に回す (2026-12-05 報告: 作者はタイトル不要)。 */
const mmAuthor = e => {
  const r = String(e.repo_id || "");
  return r.includes("/") ? r.split("/")[0] : "";
};

function mmFiltered() {
  const q = (S.mm.q || "").toLowerCase().trim();
  let out = mmModels().filter(m => {
    if (S.mm.backend !== "all" && !(m.backends || []).includes(S.mm.backend)) return false;
    if (S.mm.source !== "all" && m.source !== S.mm.source) return false;
    if (!q) return true;
    return [m.name, m.repo_id, m.path, ...(m.backends || []).map(mmName)]
      .join(" ").toLowerCase().includes(q);
  });
  const key = S.mm.sort || "mtime";
  out.sort((a, b) => key === "size" ? (b.size_bytes || 0) - (a.size_bytes || 0)
    : key === "name" ? String(a.name).localeCompare(String(b.name), "ja")
    : (b.mtime || 0) - (a.mtime || 0));
  return out;
}

function mmSummaryHtml() {
  const d = S.mm.data;
  if (!d) return S.mm.loading ? "モデルをスキャン中…" : "";
  const ms = d.models || [];
  const total = ms.reduce((s, m) => s + (m.size_bytes || 0), 0);
  const disks = (d.disks || []).map(x => `空き ${mmGB(x.free)}`).join(" / ");
  return `${mmGroups(ms).length} モデル / ${ms.length} か所 (計 ${mmGB(total)})`
    + (disks ? ` · ディスク ${disks}` : "")
    + ` · 保存先: ${(d.dirs || []).filter(x => x.exists).map(x => x.label).join(" / ")}`;
}

/* ---------------- 家系グループ ----------------
   同じモデルが置き場 (Freetoken-data / Strata-data / Maya-data / HF キャッシュ) や
   形式 (GGUF / safetensors / Strata pack) ごとに別カードへ分かれていたため、
   モデル名 (家系) を 1 つの大枠とし、その中に配置 (variant) を並べる (2026-12-05 報告)。
   削除 / パスコピー / 量子化削除は従来どおり配置 (エントリ) 単位。 */

/* 配置 1 件 (叶子エントリ) の行。カード全体は mmGroupCard が包む。
   タイトルには量子化名 (家系名を剥がした物) だけ出し、作者 / org は枠内の詳細
   (details) に回す — 「モデル名は宣言しているので不要」(2026-12-05 報告)。 */
function mmEntryRow(m) {
  /* タグは置き場 (フォルダ) 名ではなく主バックエンド (2026-12-05 報告)。 */
  const primary = mmPrimaryBackend(m);
  const used = (m.used_by || []).map(u =>
    `<span class="badge warn" title="このモデルを参照しているプロファイル">${esc(u.name || u.id)}</span>`).join(" ");
  const note = m.note ? `<div class="muted" style="font-size:11.5px;margin-top:5px">${esc(m.note)}</div>` : "";
  const affected = (m.affected_configs || []).length
    ? `<div class="muted" style="font-size:11.5px;margin-top:3px">参照している設定 JSON: ${esc(m.affected_configs.join(", "))}</div>` : "";
  /* 作者 / org とフル repo id はタイトルではなく枠内の詳細へ (展開で確認できる)。 */
  const author = mmAuthor(m);
  const detailRows = [
    author ? `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
        <span class="muted" style="font-size:11px;flex:none">作者 / 組織</span>
        <span class="grow ellip mono" style="font-size:11.5px">${esc(author)}</span></div>` : "",
    m.repo_id ? `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
        <span class="muted" style="font-size:11px;flex:none">リポジトリ ID</span>
        <span class="grow ellip mono" style="font-size:11.5px" title="${esc(m.repo_id)}">${esc(m.repo_id)}</span></div>` : "",
    `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
        <span class="muted" style="font-size:11px;flex:none">名前</span>
        <span class="grow ellip mono" style="font-size:11.5px" title="${esc(m.name)}">${esc(m.name)}</span></div>`,
    /* LoRA / デルタパックはベースモデルの一部分だけを変える重み (dtype は BF16)。
       元モデル (source_model) と形式を詳細へ併記する (2026-12-06 報告)。 */
    m.delta ? `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
        <span class="muted" style="font-size:11px;flex:none">デルタ</span>
        <span class="grow ellip mono" style="font-size:11.5px" title="${esc(m.delta.format || "")}">${esc(m.delta.source_model || m.delta.format || "")}</span></div>` : "",
  ].filter(Boolean).join("");
  const detail = `<details class="adv" data-detailkey="mm-d-${esc(m.id)}" style="margin-top:6px">
      <summary style="font-size:11.5px">詳細 (作者 / リポジトリ ID / 名前)</summary>
      <div class="inner" style="margin-top:4px">${detailRows}</div>
    </details>`;
  /* FreeToken (fork) のエキスパート bank sidecar (<model>-ftw-banks*) は元モデルの
     派生物なので、独立した「モデル」ではなくこのエントリの併記として出す。
     削除はエントリ全体 (bank も一緒に消える) を確認ダイアログで明示する。 */
  const banks = (m.banks || []).map(b => {
    const tp = (b.tp && b.tp.length === 2) ? ` (TP ${b.tp[1]}・rank ${b.tp[0]})` : "";
    return `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
        <span class="grow ellip mono" style="font-size:11.5px" title="${esc(b.path)}">bank: ${esc(b.name)}${esc(tp)}</span>
        <span class="mono muted" style="font-size:11px;flex:none">${mmGB(b.size_bytes)}</span>
      </div>`;
  }).join("");
  const bankNote = banks ? `<div class="muted" style="font-size:11.5px;margin-top:5px">エキスパート bank (FTW) ${(m.banks || []).length} 本 — モデルと一緒に削除されます</div>${banks}` : "";
  /* Qwen4-35B-A3B の家系エントリ: 量子化によらず共通のファイル (PLE テーブル /
     mmproj / expert-profile / mtp-rt) と、量子化ごとの Strata pack を併記する。
     どちらも家系フォルダ / 削除対象に属するので、家系の削除と一緒に消える。 */
  const sharedNote = (m.shared || []).length
    ? `<div class="muted" style="font-size:11.5px;margin-top:5px">全量子化共通のファイル ${m.shared.length} 件 — モデルと一緒に削除されます</div>`
      + (m.shared || []).map(s => `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
          <span class="badge">${esc(s.kind === "ple" ? "PLE" : "共通")}</span>
          <span class="grow ellip mono" style="font-size:11.5px" title="${esc(s.path)}">${esc(s.name)}</span>
          <span class="mono muted" style="font-size:11px;flex:none">${mmGB(s.size_bytes)}</span>
        </div>`).join("")
    : "";
  const packsNote = (m.strata_packs || []).length
    ? `<div class="muted" style="font-size:11.5px;margin-top:5px">Strata pack ${m.strata_packs.length} 個 — モデルと一緒に削除されます</div>`
      + (m.strata_packs || []).map(p => `<div class="row" style="gap:8px;padding:3px 0;border-top:1px solid var(--line)">
          <span class="badge">pack</span>
          <span class="grow ellip mono" style="font-size:11.5px" title="${esc(p.path)}">${esc(p.name)}</span>
          <span class="mono muted" style="font-size:11px;flex:none">${mmGB(p.size_bytes)}</span>
        </div>`).join("")
    : "";
  /* GGUF repo は 1 repo に全量子化が入るため、量子化単位で削除できる。
     1 量子化しか無い (repo 全体 = エントリ削除と同じ) ときは出さない。 */
  const gg = (m.gguf || []).filter(g => !/^(dspark|mtp)-/i.test(String(g.name).split("/").pop()));
  const quantDel = gg.length > 1 && !m.running ? `<details class="adv" data-detailkey="mm-q-${esc(m.id)}" style="margin-top:8px">
      <summary style="font-size:12px">量子化単位で削除 (${gg.length})</summary>
      <div class="inner" style="margin-top:6px">${gg.map(g => `<div class="row" style="gap:8px;padding:4px 0;border-top:1px solid var(--line)">
          <span class="grow ellip mono" style="font-size:12px" title="${esc(g.name)}">${esc(g.name)}${g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : ""}</span>
          <span class="mono muted" style="font-size:11.5px;flex:none">${fmtSize(g.size)}</span>
          <button class="ghost danger" style="min-height:28px;font-size:11.5px" data-id="${esc(m.id)}" data-file="${esc(g.name)}" onclick="mmDeleteFile(this.dataset.id,this.dataset.file)" ${S.busy["mm-delf:"+m.id+":"+g.name]?"disabled":""}>${S.busy["mm-delf:"+m.id+":"+g.name]?'<span class="spin"></span> 削除中…':`${IC("trash")} この量子化を削除`}</button>
        </div>`).join("")}</div>
    </details>` : "";
  const qLabel = mmQuantLabel(m);
  /* 対応モデル表 (catalog) に掲載されているバックエンドのタグ。掲載が無い
     エントリ (vLLM / SGLang / llama.cpp 等 catalog を持たないバックエンドや、
     どの known-good 表にも載っていない repo) は空タグではなく「未掲載」を
     明示する — 「読める形式」≠「モデル対応」の区別を UI でも示す。 */
  const beChip = primary
    ? `<span class="chip ${esc(primary)}">${esc(mmName(primary))}</span>`
    : `<span class="chip" style="background:var(--bg2);color:var(--sub);border:1px solid var(--line)">対応表未掲載</span>`;
  return `<div class="card" style="margin-top:10px">
    <div class="row">
      ${beChip}
      <b class="grow ellip" style="font-size:14px" title="${esc(m.name)}">${esc(qLabel)}</b>
      ${m.running ? `<span class="badge ok"><span class="dot"></span>稼働中</span>` : ""}
      <span class="mono" style="font-size:13px;flex:none">${mmGB(m.size_bytes)}</span>
    </div>
    <div class="muted mono ellip" style="font-size:11.5px;margin-top:4px" title="${esc(m.path)}">${esc(shortPath(m.path))}</div>
    ${used ? `<div class="row" style="gap:6px;margin-top:7px;flex-wrap:wrap">${used}</div>` : ""}
    ${affected}${note}${bankNote}${sharedNote}${packsNote}${quantDel}${detail}
    <div class="row" style="margin-top:9px">
      <button class="ghost" style="min-height:32px;font-size:12px" onclick="mmCopyPath('${esc(m.id)}')">${IC("clipboard")} パスをコピー</button>
      <span class="grow"></span>
      <button class="ghost danger" style="min-height:32px;font-size:12px" onclick="mmDelete('${esc(m.id)}')" ${S.busy["mm-del:"+m.id]?"disabled":""}>${S.busy["mm-del:"+m.id]?'<span class="spin"></span> 削除中…':`${IC("trash")} 削除`}</button>
    </div>
  </div>`;
}

/* 大枠カード (親レベル)。ヘッダに親レベルのラベル / 合計容量 / 配置数、中に
   次のレベルごとの小カード (mmSubCard) を並べる。叶子は mmEntryRow。
   親レベル (S.mm.parent) で家系 / バックエンド / 量子化のどれ到大枠にするか変える。 */
function mmGroupCard(entries) {
  const label = mmParentLabel(entries[0]);
  const total = entries.reduce((s, m) => s + (m.size_bytes || 0), 0);
  const running = entries.some(m => m.running);
  /* ヘッダのタグ: 置き場 (フォルダ) 名ではなく、この家系エントリが対応する
     バックエンドのタグ (主バックエンドの重複を除く) を並べる (2026-12-05 報告)。 */
  const beTags = [...new Set(entries.map(mmPrimaryBackend).filter(Boolean))];
  const beBadges = beTags.map(id =>
    `<span class="chip ${esc(id)}">${esc(mmName(id))}</span>`).join(" ");
  /* 子レベルのラベル (家系の下はバックエンド、バックエンドの下は量子化)。 */
  const childLevel = (S.mm && S.mm.parent) === "family" ? "backend"
    : (S.mm && S.mm.parent) === "backend" ? "quant" : null;
  const body = childLevel ? mmSubCards(entries, childLevel) : entries.map(mmEntryRow).join("");
  return `<div class="card">
    <div class="row">
      <b class="grow ellip" style="font-size:16px" title="${esc(label)}">${esc(label)}</b>
      ${running ? `<span class="badge ok"><span class="dot"></span>稼働中</span>` : ""}
      <span class="muted" style="font-size:12px;flex:none">${entries.length} か所</span>
      <span class="mono" style="font-size:13px;flex:none">${mmGB(total)}</span>
    </div>
    <div class="row" style="gap:6px;margin-top:6px;flex-wrap:wrap">${beBadges}</div>
    ${body}
  </div>`;
}

/* 大枠カードの中に「次のレベル」ごとの小カードを並べる。
   childLevel = "backend" (家系の下) / "quant" (バックエンドの下)。
   レベルが同じエントリを 1 つの小カードにまとめ、その中に叶子 (mmEntryRow) を
   並べる。childLevel が null のとき (量子化が親) は叶子を直接並べる。 */
function mmSubCards(entries, childLevel) {
  const keyOf = childLevel === "backend" ? mmBackendKey : mmQuantKey;
  const labelOf = childLevel === "backend" ? mmBackendLabel : mmQuantLabel;
  const order = [];
  const byKey = {};
  for (const m of mmSplitQuants(entries)) {
    const k = keyOf(m) || "(その他)";
    if (!byKey[k]) { byKey[k] = []; order.push(k); }
    byKey[k].push(m);
  }
  /* バックエンド的小カードは見出しを廃止する (2026-12-05 報告: 各エントリ行に
     バックエンドのタグ chip が付くので、見出しの「FreeToken (fork) / Strata」は
     重複)。行をバックエンド順に並べるだけで十分。量子化レベルは見出しを残す。 */
  if (childLevel === "backend") {
    return order.map(k => byKey[k].map(mmEntryRow).join("")).join("");
  }
  return order.map(k => {
    const sub = byKey[k];
    const total = sub.reduce((s, m) => s + (m.size_bytes || 0), 0);
    const running = sub.some(m => m.running);
    return `<div class="card" style="margin-top:10px;background:var(--card2,rgba(255,255,255,.03))">
      <div class="row">
        <b class="grow ellip" style="font-size:14px" title="${esc(k)}">${esc(labelOf(sub[0]) || k)}</b>
        ${running ? `<span class="badge ok"><span class="dot"></span>稼働中</span>` : ""}
        <span class="muted" style="font-size:11.5px;flex:none">${sub.length} 件</span>
        <span class="mono" style="font-size:12px;flex:none">${mmGB(total)}</span>
      </div>
      ${sub.map(mmEntryRow).join("")}
    </div>`;
  }).join("");
}

/* 家系ごとにグループ化 (並び順は mmFiltered の並びを維持)。
   後方互換: 1 家系 = 1 配列 (mmGroups は従来どおり家系単位)。 */
function mmGroups(models) {
  const order = [];
  const byKey = {};
  for (const m of models || []) {
    const k = mmFamilyKey(m);
    if (!byKey[k]) { byKey[k] = []; order.push(k); }
    byKey[k].push(m);
  }
  return order.map(k => byKey[k]);
}

/* 親レベル (大枠) の選択肢。S.mm.parent でどれを大枠にするか選ぶ。
   既定は家系 (モデル名)。バックエンド / 量子化を親にすると、同じバックエンド /
   量子化名之下に別モデルをまとめられる (2026-12-05 報告: 並びの親を変えたい)。 */
const MM_PARENT_LEVELS = [
  {id: "family", name: "モデル名 (家系)"},
  {id: "backend", name: "バックエンド (置き場)"},
  {id: "quant", name: "量子化"},
];
const MM_PARENT_KEY = "llm-launcher:mm-parent";
const mmLoadParent = () => {
  try {
    const v = localStorage.getItem(MM_PARENT_KEY);
    return MM_PARENT_LEVELS.some(l => l.id === v) ? v : "family";
  } catch { return "family"; }
};
const mmSaveParent = () => {
  try { localStorage.setItem(MM_PARENT_KEY, (S.mm && S.mm.parent) || "family"); } catch { /* 無視 */ }
};
const mmParentKey = e => {
  const lv = (S.mm && S.mm.parent) || "family";
  return lv === "backend" ? mmBackendKey(e)
    : lv === "quant" ? mmQuantKey(e) || mmFamilyKey(e)
    : mmFamilyKey(e);
};
const mmParentLabel = e => {
  const lv = (S.mm && S.mm.parent) || "family";
  return lv === "backend" ? mmBackendLabel(e)
    : lv === "quant" ? mmQuantLabel(e)
    : mmBaseName(e);
};

/* 親レベルごとにグループ化 (並び順は mmFiltered の並びを維持)。
   mmGroups の汎用版 — 大枠のキーを mmParentKey で選ぶ。 */
function mmTree(models) {
  const order = [];
  const byKey = {};
  for (const m of mmSplitQuants(models || [])) {
    const k = mmParentKey(m);
    if (!byKey[k]) { byKey[k] = []; order.push(k); }
    byKey[k].push(m);
  }
  return order.map(k => byKey[k]);
}

/* 1 repo に全量子化が入る GGUF エントリ (unsloth/Qwen4-35B-A3B-GGUF 等) を
   量子化形式ごとの仮想エントリに分割する (2026-12-05 報告: GGUF も量子化形式で
   分ける)。各量子化の gguf サブセットだけを持ち、_quant で形式を保持。分割が
   要らないエントリ (量子化 1 つ / 非 GGUF) はそのまま通す。削除は元エントリ
   (mmDeleteFile は id + ファイル名) なので、仮想エントリは _srcId で元を指す。 */
const MM_QUANT_SPLIT_RE = /\b((?:ud-)?(?:q|iq)\d+[a-z0-9_]*|nvfp4|fp8|fp16|bf16|f16)\b/i;
function mmSplitQuants(models) {
  const out = [];
  for (const m of models) {
    const gg = m.gguf || [];
    /* 量子化ごとにグループ化 (gguf ファイル名 → 量子化形式) */
    const byQ = {};
    let any = false;
    for (const g of gg) {
      const mt = String(g.name || "").match(MM_QUANT_SPLIT_RE);
      const q = mt ? mt[1].toUpperCase() : "";
      if (!q) continue;
      any = true;
      (byQ[q] = byQ[q] || []).push(g);
    }
    if (!any || Object.keys(byQ).length <= 1) { out.push(m); continue; }
    /* サーバー側が各 GGUF グループに g.used_by を付记済みか (付记が無い古い
       レスポンスでは repo 全体の used_by にフォールバックする)。 */
    const annotated = gg.some(g => Array.isArray(g.used_by));
    for (const [q, gs] of Object.entries(byQ)) {
      /* 参照プロファイルは「この量子化を参照しているもの」だけ使う (2026-12-06 報告)。
         repo 全体の used_by をそのまま使うと全量子化のカードに参照プロファイルが
         出てしまう。付记が無い場合だけ repo 全体に落とす。 */
      const used = [...new Set(gs.flatMap(g => (g.used_by || []).map(u => u.id)))];
      out.push(Object.assign({}, m, {
        _quant: q, _quantParts: gs, _srcId: m.id,
        gguf: gs,
        used_by: annotated
          ? m.used_by.filter(u => used.includes(u.id))
          : m.used_by,
        size_bytes: gs.reduce((s, g) => s + (g.size || 0), 0),
      }));
    }
  }
  return out;
}

function mmCatalogHtml() {
  return mmBackends().map(b => {
    const n = b.supported.length, dl = b.supported.filter(s => s.downloaded).length;
    const rows = b.supported.map(s => {
        /* GGUF repo (freetoken 系 / llama.cpp) は「取得済み」でも DL ボタンを残す —
           1 repo に全量子化が入り、別量子化の追加 / 途中再開に必要。 */
        const canDl = !b.wizard && mmGgufSelectable(b.id, s);
        return `<div class="row" style="gap:8px;padding:7px 0;border-top:1px solid var(--line);flex-wrap:wrap">
        <span class="grow ellip" style="min-width:160px;font-size:13px">${esc(s.name || s.repo_id)}</span>
        <span class="muted mono ellip" style="font-size:11.5px;max-width:340px" title="${esc(s.repo_id)}">${esc(s.repo_id)}</span>
        ${s.downloaded ? `<span class="badge ok">取得済み</span>` : ""}
        ${canDl ? `<button class="ghost" style="min-height:30px;font-size:12px" onclick="mmDlFor('${esc(b.id)}','${esc(s.repo_id)}')">${IC("download")} ${s.downloaded ? "追加ダウンロード" : "ダウンロード"}</button>` : ""}
      </div>`;
      }).join("");
    const wizardBtn = b.wizard
      ? `<button class="ghost" style="min-height:32px;font-size:12px" onclick="setupTab('${esc(b.id)}')">${IC("box")} セットアップウィザードを開く</button>` : "";
    const body = b.wizard
      ? `<div class="muted" style="font-size:12.5px;padding:8px 0">${esc(b.note)}</div>${wizardBtn}`
      : (n ? rows : `<div class="muted" style="font-size:12.5px;padding:8px 0">${esc(b.note)}</div>`
        + `<button class="ghost" style="min-height:32px;font-size:12px" onclick="mmDlFor('${esc(b.id)}','')">${IC("download")} リポジトリ ID を指定してダウンロード</button>`);
    return `<details class="adv" data-detailkey="mm-cat-${esc(b.id)}" style="margin-top:8px">
      <summary><span class="chip ${esc(b.id)}">${esc(b.name)}</span>&nbsp;
        ${b.wizard ? "ウィザードでモデル設定" : `対応 ${n} 件 · 取得済み ${dl} 件`}
        ${b.cloned ? "" : `&nbsp;<span class="badge warn">未取得</span>`}</summary>
      <div class="inner">${body}</div>
    </details>`;
  }).join("");
}

function renderModels() {
  mmInit();
  if (!S.mm.data && !S.mm.loading) mmRefresh();
  else if (S.mm.data && Date.now() - S.mm.ts > 60000) mmRefresh();   // 開いている間は 1 分ごとに静かに再取得
  $("#mm-summary").textContent = mmSummaryHtml();
  // ダウンロードフォームのバックエンド選択肢 (棚卸し or installable から)
  const dlSel = $("#mm-dl-backend");
  const bids = mmBackends().length ? mmBackends().map(b => b.id)
    : (S.ins && S.ins.installable || []).map(e => e.id);
  const bSig = bids.join("|");
  if (dlSel.dataset.sig !== bSig) {
    const bHtml = bids.map(id => `<option value="${esc(id)}">${esc(mmName(id))}</option>`).join("");
    if (setOptions(dlSel, bHtml, "mm-dl-backend", renderModels, S.mm.dlBackend || undefined)) {
      dlSel.dataset.sig = bSig;
      if (S.mm.dlBackend && bids.includes(S.mm.dlBackend)) dlSel.value = S.mm.dlBackend;
      else S.mm.dlBackend = dlSel.value;
      mmDlSync();
    }
  }
  $("#mm-dl").classList.toggle("hidden", !S.mm.dlOpen);
  if (S.mm.dlOpen) mmDlNote();   // ジョブ実行中は開始ボタンを止め続ける
  // 実行中ダウンロード (セットアップと同じジョブ基盤のカードをそのまま使う)
  const act = (S.ins && S.ins.jobs || []).find(r => r.kind === "download"
    && (r.status === "running" || r.status === "queued"));
  const actHtml = act ? insActiveCard(act) : "";
  if (actHtml !== S.mm._actSig) {
    const el = $("#mm-active");
    // 操作中 (ログの選択 / スクロール / アニメーション) は組み直しを後回し (他セクションは止めない)
    if (!_userIntent && uiBusyIn(el) && el.childElementCount) { deferRender("mm-act", renderModels); }
    else {
      S.mm._actSig = actHtml;
      const _ls = logScrollSnap(el);
      el.innerHTML = actHtml;
      logScrollBack(el, _ls);
    }
  }
  // フィルタ (バックエンド / 置き場): 顔ぶれが変わらなければ選択クラスだけ in-place
  // 数えは家系 (大枠) 単位 — 同じモデルの配置が何枚あっても 1 model として数える
  const ms = mmModels();
  const famCnt = pred => mmGroups(ms.filter(pred)).length;
  const cnt = bid => famCnt(m => (m.backends || []).includes(bid));
  const fchips = [{id: "all", name: "すべて", n: famCnt(() => true)},
    ...mmBackends().map(b => ({id: b.id, name: b.name, n: cnt(b.id)}))];
  patchChips($("#mm-filters"), fchips, S.mm.backend, fchips.map(f =>
    `<button class="fchip ${S.mm.backend === f.id ? "on" : ""}" onclick="S.mm.backend='${f.id}';userRender(renderModels)">${esc(f.name)} <span class="muted" style="color:inherit">${f.n}</span></button>`).join(""),
    "mm-filters", renderModels);
  const srcs = [...new Set(ms.map(m => m.source))];
  /* 置き場ラベルはサーバーの dirs (source キー付き) から引く — 「データフォルダ」
     一般是称でなく Freetoken-data 等の実在の置き場名を出す (2026-12-06 報告)。 */
  const dirLabel = s => {
    const d = ((S.mm.data && S.mm.data.dirs) || []).find(x => x.source === s);
    return d ? d.label : (MM_SRC[s] || ["", s])[1];
  };
  const schips = [{id: "all", name: "すべての保存先"},
    ...srcs.map(s => ({id: s, name: dirLabel(s)}))];
  patchChips($("#mm-sources"), schips, S.mm.source, schips.map(f =>
    `<button class="fchip ${S.mm.source === f.id ? "on" : ""}" onclick="S.mm.source='${esc(f.id)}';userRender(renderModels)">${esc(f.name)}</button>`).join(""),
    "mm-sources", renderModels);
  // 一覧 (中身が変わらなければ組み直さない): 親レベル (S.mm.parent) ごとに 1 カード、
  // 中に次のレベルごとの小カード → 叶子 (mmEntryRow) を並べる
  const list = mmFiltered();
  const groups = mmTree(list);
  const parentSel = $("#mm-parent");
  if (parentSel && parentSel.value !== (S.mm.parent || "family")) parentSel.value = S.mm.parent || "family";
  const html = !S.mm.data ? `<div class="empty">${S.mm.loading ? "スキャン中…" : "モデル一覧を取得できませんでした"}</div>`
    : (!groups.length ? `<div class="empty">${ms.length ? "条件に合うモデルがありません。" :
        "モデルがまだありません。<br><br>「モデルをダウンロード」から取得するか、セットアップウィザードでバックエンドごとのモデル設定を実行してください。"}</div>`
      : groups.map(mmGroupCard).join(""));
  const busySig = Object.keys(S.busy).filter(k => S.busy[k] && k.startsWith("mm-")).sort().join(",");
  const sig = (S.mm.parent || "family") + ":" + html.length + ":" + busySig + ":" + groups.map(g => g.map(m => m.id + m.size_bytes + m.running + (m.used_by || []).length).join(",")).join("|");
  const listEl = $("#mm-list");
  if (sig !== S.mm._sig) {
    // 選択して読んでいる / 操作中は一覧の組み直しを後回し (sig は進めない = 取りこぼさない)
    if (!_userIntent && uiBusyIn(listEl) && listEl.childElementCount) { deferRender("mm-list", renderModels); }
    else {
      S.mm._sig = sig;
      // 量子化削除 details の開閉をポーリング再描画でも保つ (data-detailkey)
      const _ls = logScrollSnap(listEl);
      listEl.innerHTML = html;
      logScrollBack(listEl, _ls);
    }
  }
  // 対応モデル表
  const cat = mmCatalogHtml();
  if (cat !== S.mm._catSig) {
    const el = $("#mm-catalog");
    if (!_userIntent && uiBusyIn(el) && el.childElementCount) { deferRender("mm-cat", renderModels); }
    else {
      S.mm._catSig = cat;
      const _ls = logScrollSnap(el);
      el.innerHTML = cat;
      logScrollBack(el, _ls);
    }
  }
}

/* ---------------- ダウンロードフォーム ---------------- */
function mmToggleDl() {
  mmInit();
  S.mm.dlOpen = !S.mm.dlOpen;
  $("#mm-dl").open = S.mm.dlOpen;
  renderModels();
}
const mmDlSpec = bid => {
  const b = mmBackends().find(x => x.id === bid);
  const ins = (S.ins && S.ins.installable || []).find(e => e.id === bid);
  return {backend: b || null, ins: ins || null};
};
/* モデル名 (家系) を repo_id から復元する。unsloth/Qwen4-35B-A3B-GGUF /
   RadixArk/Qwen4-35B-A3B-NVFP4 → Qwen4-35B-A3B。docs 表の name が家系名
   (「Qwen4-35B-A3B」「Qwen3.6 / Qwen3.5 MoE」) なので、それと突き合わせる。
   大文字小文字を正規化して Gemma-4-26B-A4B / gemma-4-26B-A4B を同じ家系にする。 */
const mmDlFamily = s => {
  let r = String((s && s.repo_id) || "").trim();
  if (r.includes("/")) r = r.split("/").pop();
  let prev;
  do { prev = r; r = r.replace(MM_FAMILY_SUFFIX_RE, ""); } while (r && r !== prev);
  return (r || String((s && s.name) || "")).toLowerCase();
};
/* 量子化種別のラベル: repo_id のサフィックス (GGUF / NVFP4 / FP8 等)。
   家系名と違うときだけ出す (同一なら「本体」)。 */
const mmDlQuantLabel = s => {
  const r = String((s && s.repo_id) || "").trim();
  const base = r.includes("/") ? r.split("/").pop() : r;
  const m = base.match(MM_QUANT_RE);
  const q = m ? m[1].toUpperCase() : "";
  return q && q.toLowerCase() !== mmDlFamily(s) ? q : "";
};
/* バックエンドの対応モデルを「モデル名 (家系) → 量子化」へ階層化する。
   1 階層の平坦な一覧 (47 件) は gちゃごちゃなので、家系ごとにまとめて
   量子化違いをサブ選択にする (2026-12-06 報告)。家系キーは docs 表の
   name 列 (用户在める「Qwen4-35B-A3B」等の表示名) を優先し、name が
   repo_id と同じ (表が repo_id しか出さない) ときだけ repo_id 由来に
   フォールバックする。 */
function mmDlGroupModels(supported) {
  const fams = [];
  const byFam = {};
  for (const s of supported) {
    const name = String((s && s.name) || "").trim();
    const repo = String((s && s.repo_id) || "").trim();
    const fam = (name && name !== repo) ? "n:" + name.toLowerCase() : "r:" + mmDlFamily(s);
    if (!byFam[fam]) {
      byFam[fam] = {fam, name: name || repo, items: []};
      fams.push(byFam[fam]);
    }
    byFam[fam].items.push(s);
  }
  return fams;
}
function mmDlSync() {
  const bid = $("#mm-dl-backend").value;
  S.mm.dlBackend = bid;
  const {backend, ins} = mmDlSpec(bid);
  const wizard = !!(backend && backend.wizard);
  const supported = (backend && backend.supported) || (ins && ins.supported_models) || [];
  const modelSel = $("#mm-dl-model");
  const prevBid = modelSel.dataset.bid || "";
  const prevFams = S.mm._dlFams || [];
  const prevIdx = parseInt(modelSel.value, 10);
  const prevFam = prevBid === bid && Number.isFinite(prevIdx) && prevFams[prevIdx] ? prevFams[prevIdx].fam : "";
  const sig = bid + "|" + supported.map(s => s.repo_id).join(",");
  let modelChanged = prevBid !== bid;
  if (modelSel.dataset.sig !== sig) {
    modelSel.dataset.sig = sig;
    modelSel.dataset.bid = bid;
    /* バックエンド → モデル名 → 量子化の 3 階層。モデル名 (家系) を 1 階層目に、
       量子化違い (repo_id) を 2 階層目 (mmDlQuantPick) に分ける。 */
    const fams = mmDlGroupModels(supported);
    modelSel.innerHTML = `<option value="">モデル名から選択 (${fams.length})</option>`
      + fams.map((f, i) => `<option value="${i}">${esc(f.name)}</option>`).join("");
    S.mm._dlFams = fams;
    const restoredIdx = prevFam ? fams.findIndex(f => f.fam === prevFam) : -1;
    if (restoredIdx >= 0) {
      modelSel.value = String(restoredIdx);
      modelChanged = false;
    } else {
      modelChanged = true;
    }
  }
  const fams = S.mm._dlFams || [];
  $("#mm-dl-model-wrap").style.display = supported.length && !wizard ? "" : "none";
  ["#mm-dl-repo", "#mm-dl-rev", "#mm-dl-patterns", "#mm-dl-kbps"].forEach(s => { const el = $(s); if (el) el.disabled = wizard; });
  // 量子化階層はモデル変更時・未選択時だけ隠す (同バックエンド再スキャン時は選択を保持)
  if (wizard || !supported.length || modelChanged || !modelSel.value) mmDlQuantHide();
  $("#mm-dl-start").style.display = wizard ? "none" : "";
  const wiz = $("#mm-dl-wizard");
  wiz.classList.toggle("hidden", !wizard);
  if (wizard) {
    wiz.innerHTML = `${esc((backend && backend.note) || "このバックエンドのモデル設定はセットアップウィザードが担います")} `
      + `<button class="ghost" style="min-height:30px;font-size:12px" onclick="setupTab('${esc(bid)}')">${IC("box")} ウィザードを開く</button>`;
  }
  const modelData = ins && ins.model_data;
  $("#mm-dl-dest").textContent = wizard ? ""
    : (modelData ? `保存先: ${modelData}/<org>--<name> (完了後、このバックエンドの起動 JSON にも書き込みます)`
      : `保存先: HF キャッシュ (${(S.ins && S.ins.cacheDir) || "既定"})`);
  mmDlNote();
}
/* モデル名 (家系) 選択 → 量子化種別 (repo_id) の一覧を出す。 */
function mmDlModelPick() {
  const bid = $("#mm-dl-backend").value;
  const {backend, ins} = mmDlSpec(bid);
  const wizard = !!(backend && backend.wizard);
  const fams = S.mm._dlFams || [];
  const idx = parseInt($("#mm-dl-model").value, 10);
  const fam = fams[idx];
  if (!fam || wizard) { mmDlQuantHide(); return; }
  const qsel = $("#mm-dl-quant");
  qsel.innerHTML = `<option value="">量子化種別を選択 (${fam.items.length})</option>`
    + fam.items.map((s, i) => {
        const q = mmDlQuantLabel(s);
        const label = q ? `${s.repo_id} — ${q}` : s.repo_id;
        /* GGUF repo (freetoken 系 / llama.cpp) は「取得済み」でも選べる —
           1 repo に全量子化が入り、別量子化の追加 DL / 途中再開に必要。 */
        const sel = mmGgufSelectable(bid, s);
        const tail = s.downloaded
          ? (sel ? " (取得済み — 追加の量子化 / 再開も可)" : " (取得済み — 下のモデル一覧から利用できます)")
          : "";
        return `<option value="${i}"${sel ? "" : " disabled"}>${esc(label)}${esc(tail)}</option>`;
      }).join("");
  $("#mm-dl-quant-wrap").classList.remove("hidden");
  $("#mm-dl-quant-note").textContent = "";
  mmDlQuantPick();
}
/* 量子化種別 (repo_id) 選択 → repo id へ反映し、GGUF は取得ファイル選択へ。 */
function mmDlQuantPick() {
  const bid = $("#mm-dl-backend").value;
  const fams = S.mm._dlFams || [];
  const fam = fams[parseInt($("#mm-dl-model").value, 10)];
  if (!fam) return;
  const qi = parseInt($("#mm-dl-quant").value, 10);
  const s = fam.items[qi];
  if (!s) return;
  $("#mm-dl-repo").value = s.repo_id;
  const {backend, ins} = mmDlSpec(bid);
  const supported = (backend && backend.supported) || (ins && ins.supported_models) || [];
  const ent = supported.find(x => x.repo_id === s.repo_id);
  $("#mm-dl-patterns").value = ent && ent.include && ent.include.length ? ent.include.join(", ") : "";
  // GGUF repo は取得ファイル (量子化) 選択へ (repo 一覧取得は debounce が拾う)
  if (mmGgufBackend(bid)) mmDlRepoInput();
  else mmGgufHide();
  mmDlNote();
}
function mmDlQuantHide() {
  const w = $("#mm-dl-quant-wrap");
  if (w) w.classList.add("hidden");
  const n = $("#mm-dl-quant-note");
  if (n) n.textContent = "";
}
function mmDlNote() {
  const lock = (S.ins && S.ins.active) || (typeof calBusy === "function" && calBusy()) || !!S.busy["mm-dl"];
  $("#mm-dl-start").disabled = !!lock;
  $("#mm-dl-note").textContent = S.busy["mm-dl"] ? "開始中…"
    : (lock ? "別のセットアップ / キャリブレーションジョブが実行中です (同時に 1 件)" : "");
}
function mmDlFor(bid, repo) {
  mmInit();
  S.mm.dlOpen = true;
  $("#mm-dl").open = true;
  S.mm.dlBackend = bid;
  renderModels();
  const sel = $("#mm-dl-backend");
  if ([...sel.options].some(o => o.value === bid)) sel.value = bid;
  mmDlSync();
  if (repo) {
    const fams = S.mm._dlFams || [];
    const fi = fams.findIndex(f => f.items.some(s => s.repo_id === repo));
    if (fi >= 0) {
      $("#mm-dl-model").value = String(fi);
      mmDlModelPick();
      const fam = fams[fi];
      const qi = fam.items.findIndex(s => s.repo_id === repo);
      if (qi >= 0) { $("#mm-dl-quant").value = String(qi); mmDlQuantPick(); }
    }
  }
  $("#mm-dl").scrollIntoView({behavior: "smooth", block: "start"});
}
async function mmDlStart() {
  mmInit();
  const repo = ($("#mm-dl-repo").value || "").trim();
  if (!repo) return toast("リポジトリ ID を入力してください");
  if (S.ins && S.ins.active) return toast("別のセットアップジョブが実行中です");
  if (typeof calBusy === "function" && calBusy()) return toast("キャリブレーション実行中は開始できません (同時に 1 件)");
  const bid = $("#mm-dl-backend").value;
  const {ins} = mmDlSpec(bid);
  let pats = ($("#mm-dl-patterns").value || "").split(",").map(s => s.trim()).filter(Boolean);
  /* GGUF repo は選択した量子化 (+ mmproj) だけ取得する。repo 全体 (全量子化入り)
     を落とさないための allow_patterns — セットアップウィザードと同じ経路。 */
  if (mmRepoFiles && mmRepoFiles.repo_id === repo && (mmRepoFiles.groups || []).length) {
    const g = mmRepoFiles.groups[parseInt($("#mm-dl-gguf").value, 10) || 0];
    if (g) {
      pats = [...g.paths];
      const mmbox = $("#mm-dl-gguf-mmproj");
      if (mmbox && mmbox.checked && (mmRepoFiles.mmproj || []).length)
        pats.push(mmRepoFiles.mmproj[0].path);   // 優先順 (BF16 > F32 > F16) の先頭 1 つ
    }
  }
  const body = {repo_id: repo, revision: ($("#mm-dl-rev").value || "").trim(),
                backend: ins && ins.model_data ? bid : "",
                allow_patterns: pats,
                max_kbps: parseInt($("#mm-dl-kbps").value || "0", 10) || 0};
  await act("mm-dl", async () => {
    try {
      await api("/api/installs/download", {method: "POST", body});
      toast("ダウンロードを開始しました");
    } catch (e) { toast("ダウンロードの開始に失敗しました: " + e.message); }
  }, { after: async () => { await insPoll(true); userRender(renderModels); } });
}

/* ---------------- GGUF 量子化の選択 (DL 前) --------------------------------
   GGUF repo は全量子化が 1 repo に入る (safetensors 配布と違う) ので、repo を
   選んだら HF のファイル一覧 (/api/hf-repo-files) から量子化を選ばせ、選択した
   グループのパスだけ allow_patterns で落とす。レイアウト (ルート / サブフォルダ /
   .gguf_file / 分割) の分類はサーバー側 (セットアップウィザードと同じ源)。 */
let mmRepoFiles = null;                 // 直近 fetch の {repo_id, groups, mmproj}
let mmRepoTok = 0;                      // 入力連打の古い応答を捨てるトークン
let mmRepoTimer = null;

function mmGgufHide() {
  mmRepoFiles = null;
  const f = $("#mm-dl-gguf-wrap"), r = $("#mm-dl-gguf-mmproj-row"), n = $("#mm-dl-gguf-note");
  if (f) f.classList.add("hidden");
  if (r) r.classList.add("hidden");
  if (n) n.classList.add("hidden");
}

/* バックエンドが GGUF をファイルで読む形 (FreeToken 系 / llama.cpp) は量子化選択を
   出す。strata / maya はウィザード側が担うのでここでは出さない。 */
const mmGgufBackend = bid => ["freetoken", "freetoken-fork", "llamacpp", "llm-server"].includes(bid);

/* GGUF repo は 1 repo に全量子化が入るため「取得済み」でも再選択できる (別量子化を
   後から落とす / 途中DLの再開)。選択不可にしない — 一部量子化しか未取得でも repo
   全体が「取得済み」扱いになり、他の量子化を選べなくなる (2026-12-05 報告)。
   判定は repo 単位: GGUF をファイルで読むバックエンド (freetoken 系 / llama.cpp) の
   うち、取得済みエントリに GGUF が 1 つでもある repo (= GGUF 配布) だけ対象。
   safetensors のみの NVFP4 等は従来どおり取得済み = 選択不可。 */
const mmGgufRepo = (bid, s) => {
  if (!mmGgufBackend(bid) || !s || !s.downloaded) return false;
  const ent = s.entry_id ? mmModels().find(m => m.id === s.entry_id) : null;
  return !!(ent && (ent.gguf || []).length);
};
/* 選択可 = GGUF repo (取得済みでも再選択可) または未取得。取得済みの非 GGUF のみ不可。 */
const mmGgufSelectable = (bid, s) => mmGgufRepo(bid, s) || !(s && s.downloaded);

async function mmFetchRepoFiles(repo) {
  const tok = ++mmRepoTok;
  mmGgufHide();
  const note = $("#mm-dl-gguf-note");
  if (!repo) return;
  note.textContent = "HF のファイル一覧を取得中…";
  note.classList.remove("hidden");
  try {
    const d = await api(`/api/hf-repo-files?repo_id=${encodeURIComponent(repo)}`);
    if (tok !== mmRepoTok) return;                  // 入力連打の古い応答は捨てる
    if (d.ok && (d.groups || []).length) {
      mmRepoFiles = d;
      $("#mm-dl-gguf").innerHTML = d.groups.map((g, i) =>
        `<option value="${i}">${esc(g.name)} — ${fmtSize(g.size)}${g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : ""}</option>`).join("");
      $("#mm-dl-gguf-wrap").classList.remove("hidden");
      const hasMm = !!(d.mmproj || []).length;
      $("#mm-dl-gguf-mmproj-row").classList.toggle("hidden", !hasMm);
      if (hasMm)
        $("#mm-dl-gguf-mmproj-row .lab").textContent = `mmproj も取得 (${d.mmproj[0].path} — 画像入力)`;
      note.textContent = "GGUF リポジトリ: 選択した量子化だけ取得します (リポジトリ全体にはすべての量子化が含まれ、非常に大きいため)。";
    } else if (d.ok) {
      note.classList.add("hidden");                 // GGUF でない repo = 従来どおり全体
    } else {
      note.textContent = `ファイル一覧を取得できませんでした (${d.error || "不明"}) — repo 全体を取得します。`;
    }
  } catch (e) {
    if (tok !== mmRepoTok) return;
    note.textContent = `ファイル一覧を取得できませんでした (${e.message}) — repo 全体を取得します。`;
  }
}

/* repo 入力 (oninput / 対応モデル選択) からの追従。Debounce して連打を捨てる。 */
function mmDlRepoInput() {
  clearTimeout(mmRepoTimer);
  mmRepoTimer = setTimeout(() => mmFetchRepoFiles(($("#mm-dl-repo").value || "").trim()), 350);
}

/* ---------------- 削除 / パスコピー ---------------- */
function mmCopyPath(id) {
  const m = mmModels().find(x => x.id === id);
  if (!m) return;
  const done = () => toast("パスをコピーしました");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(m.path).then(done).catch(() => mmCopyFallback(m.path, done));
  } else mmCopyFallback(m.path, done);
}
function mmCopyFallback(text, done) {
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.top = "-9999px";
  document.body.appendChild(ta); ta.focus(); ta.select();
  let ok = false; try { ok = document.execCommand("copy"); } catch {}
  ta.remove();
  ok ? done() : toast("コピーできませんでした。パスを手動で選択してください");
}
async function mmDelete(id) {
  const m = mmModels().find(x => x.id === id);
  if (!m) return toast("エントリが見つかりません。再スキャンしてください");
  if (m.running) return toast("稼働中のサーバーが参照しています。停止してから削除してください");
  const lines = [`「${m.name}」を削除しますか？`, `場所: ${m.path}`, `サイズ: ${mmGB(m.size_bytes)}`];
  if ((m.gguf || []).length > 1)
    lines.push(`このリポジトリには ${m.gguf.length} 種類の量子化が含まれています — 削除すると全量子化 (${m.gguf.map(g => mmQuantFormat({gguf: [g]})).join(", ")}) が一緒に消えます`);
  if ((m.banks || []).length)
    lines.push(`エキスパート bank (FTW) ${m.banks.length} 本 (${m.banks.map(b => b.name).join(", ")}) も一緒に削除されます — 起動時に repack し直します`);
  if ((m.shared || []).length)
    lines.push(`全量子化共通のファイル ${m.shared.length} 件 (${m.shared.map(s => s.name).join(", ")}) も一緒に削除されます — 再セットアップで作り直します`);
  if ((m.strata_packs || []).length)
    lines.push(`Strata pack ${m.strata_packs.length} 個 (${m.strata_packs.map(p => p.name).join(", ")}) も一緒に削除されます — 再セットアップで作り直します`);
  if ((m.affected_configs || []).length) lines.push(`この重みを参照している設定 JSON: ${m.affected_configs.join(", ")} (起動できなくなります)`);
  const force = (m.used_by || []).length > 0;
  if (force) lines.push(`⚠ 次のプロファイルが参照しています: ${m.used_by.map(u => u.name || u.id).join(", ")} — 削除すると起動できなくなります`);
  if (!confirm(lines.join("\n"))) return;
  await act("mm-del:" + id, async () => {
    try {
      const r = await api("/api/models", {method: "DELETE", body: {id, force}});
      toast(`削除しました (${mmGB(r.freed_bytes)} 解放)`);
      S.hf = null;                    // 編集画面の HF ピッカーも再スキャンさせる
    } catch (e) {
      if (e.status === 409) toast("削除できません: " + e.message, 8000);
      else toast("削除に失敗しました: " + e.message);
    }
  }, { after: () => mmRefresh(true) });
}

/* GGUF 量子化単位の削除 (mmCard の「量子化単位で削除」から)。エントリ全体は
   残し、選択した量子化のファイルだけ消す。GGUF repo は全量子化が 1 repo に入る
   ため、repo 単位エントリでも容量を部分的に解放できる。 */
async function mmDeleteFile(id, file) {
  const m = mmModels().find(x => x.id === id);
  if (!m) return toast("エントリが見つかりません。再スキャンしてください");
  if (m.running) return toast("稼働中のサーバーが参照しています。停止してから削除してください");
  const g = (m.gguf || []).find(x => x.name === file);
  const lines = [`「${file}」(量子化) を削除しますか？`, `場所: ${m.path}`,
    `サイズ: ${g ? fmtSize(g.size) : "-"}`];
  const force = (m.used_by || []).length > 0;
  if (force) lines.push(`⚠ 次のプロファイルが参照しています: ${m.used_by.map(u => u.name || u.id).join(", ")} — 参照している量子化を消すと起動できなくなります`);
  if (!confirm(lines.join("\n"))) return;
  await act("mm-delf:" + id + ":" + file, async () => {
    try {
      const r = await api("/api/models", {method: "DELETE", body: {id, force, file}});
      toast(`削除しました (${mmGB(r.freed_bytes)} 解放)`);
      S.hf = null;                    // 編集画面の HF ピッカーも再スキャンさせる
    } catch (e) {
      if (e.status === 409) toast("削除できません: " + e.message, 8000);
      else toast("削除に失敗しました: " + e.message);
    }
  }, { after: () => mmRefresh(true) });
}
