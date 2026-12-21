/* ===================================================================
   editor: プロフィール編集ダイアログ — 旧 index.html からの分割ファイル (classic script)
   =================================================================== */
"use strict";
/* ============================================================= editor */
/* バックエンドを選ぶと、そのプロジェクトの起動パラメータ一式が
   既定値入りでフォームに表示される (引数をゼロから書く必要なし)
   各項目の ON/OFF が「フラグ自体を送るか」のスイッチ。OFF の間はモジュール側の
   auto / 生成設定判定に委ねられる (GUI 既定値で上書きしない)。 */
function defaultsFor(b) {
  const v = {};
  (b?.fields || []).forEach(f => {
    if (f.default) v[f.key] = f.default;
    else if (f.type === "bool") v[f.key] = false;
  });
  return v;
}
/* on 辞書を作る。保存済み on が無い (旧プロファイル / 新規) は値の有無から従来動作どおり
   導出する。保存済み on があるのに on 辞書に載っていない項目は、後から項目として加わった
   もの: 値が入っていれば送信する — 値があるのに黙って既定 OFF にすると、バックエンド改版で
   新設した項目 (--parallel → --max-running など) の既存値が編集保存 1 回で消え、
   コンテキスト長がエンジンの既定 8192 に化ける (2026-12-07 報告)。
   _basalt_ready / render_argv の「on に無いが値がある」補完と同じ結論に揃える。 */
function defaultsOn(b, savedValues, savedOn) {
  const on = {};
  (b?.fields || []).forEach(f => {
    if (f.type === "bool") return;
    if (savedOn && f.key in savedOn) on[f.key] = !!savedOn[f.key];
    else on[f.key] = String((savedValues||{})[f.key] ?? "").trim() !== "" || !!f.default_on;
  });
  return on;
}
function openEditor(pid) {                 // 起点: 履歴経由で開く (戻るで閉じられる)
  go(routeUrl(S.tab, "editor", pid || "new"));
}
function openEditorDom(pid) {              // DOM 操作本体。ルーター (syncDialog) から呼ばれる
  if (!can("profiles.edit")) { toast("プロファイルを編集する権限がありません (管理者に依頼してください)"); return; }
  let draft;
  if (pid) {
    const p = profileById(pid); if (!p) return;
    if (p.redacted) { toast("設定値は管理者のみ閲覧できます (管理者に依頼してください)"); return; }
    draft = JSON.parse(JSON.stringify(p));
    if (draft.on === undefined || draft.on === null) {
      draft.on = defaultsOn(backendById(draft.backend), draft.values, null);
    } else {
      draft.on = defaultsOn(backendById(draft.backend), draft.values, draft.on);
    }
  } else {
    const b = backendById("vllm");
    draft = {name:"", backend:"vllm", values: defaultsFor(b), on: defaultsOn(b, {}, {}),
             extra_args:"", env:{},
             cwd:"", command:"", custom_only:false, note:""};
  }
  S.editing = draft;
  $("#modal").style.display = "flex"; $("#modal-veil").style.display = "block";
  renderEditor();
  if (!S.hf) loadHf().then(() => { if (S.editing) refreshHfPickers(); });
}
function closeEditor() {                   // ✕ / Esc / 背景クリック / 保存成功
  if (_openDialog) history.back();         // 履歴条目が消える → applyRoute がダイアログを閉じる
  else closeEditorDom();
}
function closeEditorDom() {
  S.editing = null;
  $("#modal").style.display = "none"; $("#modal-veil").style.display = "none";
}
function setBackend(bid) {
  const d = S.editing; if (!d || d.backend === bid) return;
  const b = backendById(bid); if (!b) return;
  collectDraft();                       // 現在の入力値は env/command 等を保持
  d.backend = bid;
  d.values = defaultsFor(b);            // パラメータはバックエンド既定値から出し直し
  d.on = defaultsOn(b, {}, {});
  schedulePreview();
  renderEditor();
  toast(`${b.name} の起動パラメータを表示しました (既定値入り)`);
}
function inputVal(sel) { const el = $(sel); return el ? el.value : null; }
function collectDraft() {
  const d = S.editing; if (!d) return d;
  const n = inputVal("#ed-name"); if (n !== null) d.name = n;
  const q = inputVal("#ed-note"); if (q !== null) d.note = q;
  const x = inputVal("#ed-extra"); if (x !== null) d.extra_args = x;
  const w = inputVal("#ed-cwd");    if (w !== null) d.cwd = w;
  const m = inputVal("#ed-command"); if (m !== null) d.command = m;
  const o = $("#ed-custom");        if (o) d.custom_only = o.checked;
  const v = $("#ed-simple");        if (v) d.simple_visible = v.checked;
  const e = inputVal("#ed-env");    if (e !== null) d.envText = e;
  const lj = $("#ed-launch-json");  if (lj) d._launchJson = {text: lj.value, open: !lj.hidden};
  const bj = $("#ed-basalt-json");  if (bj) d._basaltJson = {text: bj.value, open: !bj.hidden};
  document.querySelectorAll("[data-fkey]").forEach(el => {
    d.values[el.dataset.fkey] = el.type === "checkbox" ? el.checked : el.value;
  });
  document.querySelectorAll("[data-onkey]").forEach(el => {
    d.on[el.dataset.onkey] = el.checked;
  });
  return d;
}
function parseEnv(text) {
  const env = {};
  (text || "").split("\n").forEach(line => {
    line = line.trim(); if (!line) return;
    const i = line.indexOf("="); if (i < 0) return;
    env[line.slice(0, i).trim()] = line.slice(i + 1).trim();
  });
  return env;
}
const envToText = env => Object.entries(env || {}).map(([k, v]) => `${k}=${v}`).join("\n");

let previewTimer = null;
function schedulePreview() { clearTimeout(previewTimer); previewTimer = setTimeout(showPreview, 400); }
function editorBody() {
  const d = collectDraft();
  const env = d.envText !== undefined ? parseEnv(d.envText) : (d.env || {});
  return {name:d.name, backend:d.backend, values:d.values, on:d.on, extra_args:d.extra_args,
          env, cwd:d.cwd, command:d.command, custom_only:d.custom_only, note:d.note,
          simple_visible:!!d.simple_visible};
}
async function showPreview() {
  const el = $("#ed-preview"); if (!el || !S.editing) return;
  try {
    const r = await api("/api/preview", {method:"POST", body: editorBody()});
    el.innerHTML = r.ok ? esc(r.command) : IC("alert") + " " + esc(r.error);
    el.style.color = r.ok ? "var(--ok)" : "var(--err)";
  } catch (e) { el.innerHTML = IC("alert") + " " + esc(e.message); el.style.color = "var(--err)"; }
}
/* ---- HuggingFace Hub キャッシュからのモデル選択 ------------------------ */
const fmtSize = b => b > (1<<30) ? (b/(1<<30)).toFixed(1)+"GB" : b > (1<<20) ? Math.round(b/(1<<20))+"MB" : b;
async function loadHf(force = false) {
  if (S.hf && !force) return S.hf;
  try { S.hf = await api("/api/hf-models" + (force ? "?refresh=1" : "")); }
  catch { S.hf = {cache_dir:"?", exists:false, models:[]}; }
  return S.hf;
}
function hfPickerHtml(f) {
  const hf = S.hf;
  if (!hf) return `<div class="muted" style="font-size:11.5px;margin-top:4px">HF キャッシュを確認中…</div>`;
  const dirNote = `<div class="muted mono" style="font-size:10.5px;margin-top:3px">${esc(hf.cache_dir)} · <a href="#" onclick="hfReload();return false">再スキャン</a></div>`;
  /* 選択中バックエンドが実際に読み込める形だけに出す:
     basalt = .basalt pack ファイル / llama.cpp = .gguf ファイル (gguf 無ければ DIR 指定)。
     他 (vLLM / SGLang / FreeToken 系) はスナップショット DIR をそのまま渡す */
  const bid = S.editing?.backend;
  const opts = [];
  for (const m of (hf.models || [])) {
    const tag = m.source === "data" ? "[データ] " : "";
    if (bid === "basalt") {
      for (const g of (m.basalt || [])) opts.push({v: `${m.snapshot}/${g.name}`, label: `${tag}${m.repo_id} · ${g.name} (${fmtSize(g.size)})`});
    } else if (bid === "llm-server") {
      for (const g of (m.gguf || [])) opts.push({v: `${m.snapshot}/${g.name}`, label: `${tag}${m.repo_id} · ${g.name}${g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : ""} (${fmtSize(g.size)})`});
      for (const g of (m.basalt || [])) {
        const ok = typeof window.llmServerBasaltOk === "function"
          ? window.llmServerBasaltOk(m, g)
          : (g.arch ? ["hy4flash", "deepseek41", "qwen4exp"].includes(String(g.arch).toLowerCase()) : /(hy4|deepseek[-_.]?v?4\.?1|qwen4|qwen3\.?8)/i.test(`${m.repo_id || ""}/${g.name || ""}`));
        if (ok) opts.push({v: `${m.snapshot}/${g.name}`, label: `${tag}${m.repo_id} · ${g.name} (${fmtSize(g.size)})`});
      }
    } else if (bid === "llamacpp") {
      for (const g of (m.gguf || [])) opts.push({v: `${m.snapshot}/${g.name}`, label: `${tag}${m.repo_id} · ${g.name}${g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : ""} (${fmtSize(g.size)})`});
      if (!(m.gguf || []).length && m.has_weights !== false)
        opts.push({v: m.snapshot, label: `${tag}${m.repo_id} · (GGUF なし・ディレクトリを指定)`});
    } else if ((bid === "freetoken" || bid === "freetoken-fork") && (m.gguf || []).length) {
      /* FreeToken 系も GGUF はファイル指定 (--model-path <file.gguf>)。
         snapshot DIR を渡すと config.json を探して起動が落ちる。
         safetensors 等が併存する repo は DIR 指定も残す */
      for (const g of m.gguf) opts.push({v: `${m.snapshot}/${g.name}`, label: `${tag}${m.repo_id} · ${g.name}${g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : ""} (${fmtSize(g.size)})`});
      if (m.dir_weights) opts.push({v: m.snapshot, label: `${tag}${m.repo_id} · (ディレクトリ指定 / safetensors 等)`});
    } else {
      // 他 (vLLM / SGLang / FreeToken 系) は汎用重みのある DIR だけ。
      // .basalt pack は basalt 専用 (has_weights に含まれない) なのでここには出さない
      if (!m.has_weights) continue;
      opts.push({v: m.snapshot, label: `${tag}${m.repo_id}${m.revision ? " · rev " + m.revision : ""}`});
    }
  }
  const noneNote = bid === "basalt" ? " (.basalt pack 検出なし)"
    : (bid === "llm-server" ? " (.gguf / .basalt 検出なし)"
      : (bid === "llamacpp" ? " (GGUF が見つかりません)" : ""));
  if (!opts.length) return `<div class="muted" style="font-size:11.5px;margin-top:4px">キャッシュ / データフォルダにモデルがありません${noneNote}</div>${dirNote}`;
  return `
    <select style="margin-top:5px" onchange="hfPick('${f.key}', this.value)">
      <option value="">キャッシュ / データフォルダから選択 (${opts.length})</option>
      ${opts.map(o => `<option value="${esc(o.v)}">${esc(o.label)}</option>`).join("")}
    </select>${dirNote}`;
}
function hfPick(key, val) {
  if (!val) return;
  const el = $(`#edv-${key}`);
  if (!el) return;
  el.value = val;
  el.dispatchEvent(new Event("input", {bubbles: true}));
  toast("キャッシュのパスを設定しました");
}
function refreshHfPickers() {
  const sheet = $("#editor-sheet");
  if (!sheet || !S.editing) return;
  sheet.querySelectorAll("[data-hfpick]").forEach(w => {
    w.innerHTML = hfPickerHtml({key: w.dataset.hfpick});
  });
}
async function hfReload() {
  S.hf = null; refreshHfPickers();      // 「確認中…」表示 (入力中の別欄を壊さない)
  await loadHf(true);
  if (S.editing) refreshHfPickers();
}

function renderEditor() {
  const d = S.editing; if (!d) return;
  const b = backendById(d.backend);
  const sheet = $("#editor-sheet");
  const fieldHtml = f => {
    const val = d.values[f.key] ?? "";
    const id = `edv-${f.key}`;
    const help = f.help ? `<div class="muted" style="font-size:11px;margin-top:2px">${esc(f.help)}</div>` : "";
    if (f.type === "bool") return `
      <div><label class="switch"><input type="checkbox" id="${id}" data-fkey="${f.key}" ${val?"checked":""}>
      <span class="track"></span><span class="lab">${esc(f.label)} <span class="muted mono">${esc(f.flag)}</span></span></label>${help}</div>`;
    // 非 bool 項目: <svg class=ic aria-hidden=true><use href=#i-checkbox /></svg>=フラグを送る / OFF=モジュール側 auto 判定に委ねる
    const on = d.on ? d.on[f.key] !== false : !!f.default_on;
    const lock = f.required;
    const toggle = lock
      ? `<span class="onchip must">必須</span>`
      : `<label class="onchip" title="このフラグを指定するか"><input type="checkbox" data-onkey="${f.key}" ${on?"checked":""}><span>指定</span></label>`;
    const wrapCls = on || lock ? "fitem" : "fitem off";
    if (f.type === "select") return `
      <div class="${wrapCls}"><label class="f" for="${id}">${esc(f.label)} <span class="muted mono">${esc(f.flag)}</span>${toggle}</label>
      <select id="${id}" data-fkey="${f.key}" ${on||lock?"":"disabled"}>${(f.options||[]).map(o => `<option ${o===val?"selected":""} value="${esc(o)}">${o===""?"(指定しない)":esc(o)}</option>`).join("")}</select>${help}${!lock?autoNote(f, on):""}</div>`;
    const imode = f.type === "float" ? "decimal" : (f.type === "int" ? "numeric" : "");
    const isModel = f.key === "model" || f.key === "model_path";
    return `
      <div class="${wrapCls}"><label class="f" for="${id}">${esc(f.label)} <span class="muted mono">${esc(f.flag)}</span>${toggle}</label>
      <input type="text" ${imode ? `inputmode="${imode}"` : ""} id="${id}" data-fkey="${f.key}" value="${esc(val)}" placeholder="${esc(f.placeholder||"")}" ${on||lock?"":"disabled"}>${help}${!lock?autoNote(f, on):""}${isModel ? `<div data-hfpick="${f.key}">${hfPickerHtml(f)}</div>` : ""}</div>`;
  };
  const autoNote = (f, hide) => `<div class="muted ed-autonote${hide ? " hidden" : ""}" style="font-size:11px;margin-top:2px;color:var(--warn)">未指定 — ${esc(f.flag)} は ${esc(b?.name||"")} 側の自動判定に任せます</div>`;
  // バックエンドごとにパラメータをセクション別へリスト化 (既定値プリフィル済み)
  const sections = (b?.sections?.length ? b.sections : [{id:"model", label:"モデル"}]);
  const fieldsHtml = sections.map(sec => {
    const fs = (b?.fields || []).filter(f => (f.section || "model") === sec.id);
    if (!fs.length) return "";
    return `<div class="sec-h">${esc(sec.label)} <span class="muted" style="font-weight:400">(${fs.length} 項目)</span></div>` + fs.map(fieldHtml).join("");
  }).join("");
  // 起動 JSON 主体モード (Strata 方式 / FreeToken 系 / Basalt): JSON がエンジン引数の正で、
  // フォームはユーザー最小パラメータだけ。キャリブレーションの勝者も JSON へ自動記載される
  const launchCap = !!b?.launch_json;
  const cfgPath = String(d.values?.config || "").trim();
  /* Basalt は JSON 駆動バックエンド: --config を繋いだら models / engine は JSON が正で
     (CLI にはモデル項目を送らない)、フォーム側で値を直してもエンジンには届かない。
     FreeToken 系と同じ JSON 主体モードで描き、解除も fork と同じ手法で表す —
     解除 = JSON を一切使わない (on.config=false: --config を外し、フォーム項目が
     再び CLI フラグとして飛ぶ。JSON ファイル自体は残る)。2026-12-07 報告:
     「元々 JSON なのに編集で json 化ボタンを出すのは意味がない / JSON 使用中は
     他のパラメータを非表示にせよ」 */
  const basaltCap = b?.id === "basalt";
  const basaltJson = basaltCap && !!cfgPath && !(d.on && d.on.config === false);
  const basaltUnlinked = basaltCap && !!cfgPath && !!(d.on && d.on.config === false);
  const minimalFields = (basaltCap ? ["host", "port"] : ["port", "api_key"])
    .map(k => (b?.fields || []).find(f => f.key === k)).filter(Boolean);
  const lj = d._launchJson || {};
  const bj = d._basaltJson || {};
  const launchBlock = !launchCap ? "" : (cfgPath ? `
    <div class="sec-h">起動 JSON (Strata 方式) <span class="muted" style="font-weight:400">(エンジンパラメータは JSON 主体・キャリブレーション結果は自動で書き込まれます)</span></div>
    <div class="fitem"><label class="f" for="ed-config">起動 JSON パス</label>
      <input type="text" id="ed-config" class="mono" data-fkey="config" value="${esc(cfgPath)}">
      <div class="row" style="gap:8px;margin-top:6px">
        <button type="button" class="ghost" onclick="launchJsonShow(this)">JSON 表示 / 編集</button>
        <button type="button" class="ghost" onclick="launchJsonRelease()">解除 (全項目モードへ戻す)</button>
      </div>
      <textarea id="ed-launch-json" class="mono" ${lj.open ? "" : "hidden"} style="width:100%;min-height:240px;margin-top:6px">${esc(lj.text || "")}</textarea>
      <button type="button" id="ed-launch-save" class="ghost" onclick="launchJsonSave()" ${lj.open ? "" : "hidden"} style="margin-top:6px">JSON を保存</button>
    </div>
    <div class="sec-h">ユーザーパラメータ (最小) <span class="muted" style="font-weight:400">(空 = JSON 側の値を使う)</span></div>
    ${minimalFields.map(fieldHtml).join("")}
    <div class="fitem" id="ed-json-env-wrap" hidden>
      <label class="f">JSON 側の環境変数 <span class="muted" style="font-weight:400">(読み取り専用 — キャリブレーション結果はここへ書き込まれます。上の上書き設定が優先されます)</span></label>
      <pre class="cmdprev mono" id="ed-json-env" style="margin:0;white-space:pre-wrap"></pre>
    </div>
  ` : `
    <div class="row" style="gap:8px;margin:2px 2px 10px">
      <button type="button" class="ghost" onclick="launchJsonExport()"><svg class=ic aria-hidden=true><use href=#i-file /></svg> 現在のパラメータから起動 JSON を作成 (Strata 方式へ切替)</button>
    </div>
  `);
  // Basalt: --config が有るときは JSON が正 — JSON 表示/編集だけ出し、他項目は非表示 (解除で全項目モードへ)
  const basaltBlock = !basaltCap ? "" : (basaltJson ? `
    <div class="sec-h">設定 JSON (basalt_config.json v2) <span class="muted" style="font-weight:400">(モデル / エンジンの設定は JSON の値を使います — CLI には渡しません)</span></div>
    <div class="fitem"><label class="f" for="ed-config">設定 JSON パス</label>
      <input type="text" id="ed-config" class="mono" data-fkey="config" value="${esc(cfgPath)}" readonly>
      <div class="row" style="gap:8px;margin-top:6px">
        <button type="button" class="ghost" onclick="basaltJsonShow()">JSON 表示 / 編集</button>
        <button type="button" class="ghost" onclick="basaltConfigExport()">フォーム値で作り直す</button>
        <button type="button" class="ghost" onclick="basaltJsonRelease()">解除 (JSON を使わない・全項目モードへ)</button>
      </div>
      <textarea id="ed-basalt-json" class="mono" ${bj.open ? "" : "hidden"} style="width:100%;min-height:240px;margin-top:6px">${esc(bj.text || "")}</textarea>
      <button type="button" id="ed-basalt-save" class="ghost" onclick="basaltJsonSave()" ${bj.open ? "" : "hidden"} style="margin-top:6px">JSON を保存 (フォーム値も追従)</button>
    </div>
    <div class="sec-h">接続 (CLI に渡す項目) <span class="muted" style="font-weight:400">(モデル / エンジンの設定は上の JSON の値を使います)</span></div>
    ${minimalFields.map(fieldHtml).join("")}
  ` : `
    <div class="row" style="gap:8px;margin:2px 2px 10px">
      <button type="button" class="ghost" onclick="basaltConfigExport()"><svg class=ic aria-hidden=true><use href=#i-file /></svg> ${basaltUnlinked ? "フォーム値から basalt_config.json を作り直す (JSON 主体へ再接続)" : "現在のパラメータから basalt_config.json を作成"}</button>
    </div>
    ${basaltUnlinked ? `<div class="muted" style="font-size:11px;margin:0 2px 10px">※ 解除中です — ${esc(cfgPath)} は残っていますが使いません (上のフォームの値が CLI フラグとして渡されます)。JSON 主体へ戻すには上のボタンで作り直してください</div>` : `
    <div class="muted" style="font-size:11px;margin:0 2px 10px">※ basalt は設定 JSON 駆動です — 「作成」すると --config が設定され、以降の編集は JSON 主体モード (モデル / エンジンは JSON 編集) になります</div>`}`);
  const paramsHtml = ((launchCap && cfgPath) || basaltJson) ? launchBlock + basaltBlock
                     : launchBlock + basaltBlock + fieldsHtml;
  const legacyExtra = String(d.extra_args || "").trim();
  sheet.innerHTML = `
    <h3>${d.id ? "プロファイル編集" : "新規プロファイル"}</h3>
    <label class="f" for="ed-name">プロファイル名</label>
    <input type="text" id="ed-name" value="${esc(d.name)}" placeholder="例: Qwen2.5-7B / vLLM">
    <label class="f" for="ed-backend">バックエンド</label>
    <select id="ed-backend" onchange="setBackend(this.value)">
      ${(S.state?.backends||[]).map(bb => `<option value="${bb.id}" ${bb.id===d.backend?"selected":""}>${esc(bb.name)}</option>`).join("")}
    </select>
    <div class="muted" style="margin-top:6px">${esc(b?.desc || "")}</div>
    <h2 class="view-title" style="margin:16px 2px 0">起動パラメータ <span class="muted">(${esc(b?.name||"")} 既定値入り・ON の項目だけコマンドに付きます。OFF の項目はモジュール側の自動判定に委ねられるため上書きされません)</span></h2>
    <div class="fgrid" style="margin-top:4px">${paramsHtml}</div>
    ${legacyExtra ? `
    <details class="adv" open>
      <summary>追加引数 (レガシー項目 — 現在の値: ${esc(legacyExtra)})</summary>
      <div class="inner">
        <textarea id="ed-extra" placeholder="多くの項目は上のリストから設定できます">${esc(d.extra_args)}</textarea>
      </div>
    </details>` : ""}
    <label class="f" for="ed-env">環境変数 (1 行に 1 つ KEY=VALUE)${launchCap && cfgPath ? ' <span class="muted" style="font-weight:400">(上書きのみ — キャリブレーション結果は JSON 側の env に書き込まれます)</span>' : ""}</label>
    <textarea id="ed-env" placeholder="CUDA_VISIBLE_DEVICES=0">${esc(d.envText ?? envToText(d.env))}</textarea>
    <details class="adv" ${d.cwd||d.command||d.custom_only?"open":""}>
      <summary>高度な設定 (コマンド上書き / 作業ディレクトリ)</summary>
      <div class="inner">
        <label class="f" for="ed-command">起動コマンド上書き <span class="muted">(空 = 既定: ${esc(b?.command||b?.default_command||"")})</span></label>
        <input type="text" id="ed-command" class="mono" value="${esc(d.command)}" placeholder="${esc(b?.default_command||"")}">
        <label class="f" for="ed-cwd">作業ディレクトリ (空 = プロジェクトルート)</label>
        <input type="text" id="ed-cwd" class="mono" value="${esc(d.cwd)}">
        <label class="switch"><input type="checkbox" id="ed-custom" ${d.custom_only?"checked":""}>
          <span class="track"></span><span class="lab" style="font-size:12.5px">コマンドのみモード (上のパラメータ自動付与を止める)</span></label>
        <div class="muted" style="font-size:11.5px">トークン: {python} {llama_server} {module} {root} と値変数 {model} {port} 等が使えます</div>
      </div>
    </details>
    <label class="f" for="ed-note">メモ</label>
    <input type="text" id="ed-note" value="${esc(d.note)}">
    <label class="switch" style="margin-top:10px"><input type="checkbox" id="ed-simple" ${d.simple_visible?"checked":""}>
      <span class="track"></span><span class="lab" style="font-size:12.5px">簡易画面に表示 (<a href="/simple" target="_blank" rel="noopener">/simple</a> に「開始 / 停止」ボタンを出す。ON にしたプロファイルだけ「ユーザー」ロールのアカウントでも使えます)</span></label>
    <label class="f">起動コマンドのプレビュー</label>
    <pre class="cmdprev" id="ed-preview">…</pre>
    <div class="sheet-actions">
      <button class="grow" onclick="closeEditor()">キャンセル</button>
      <button class="primary grow" id="ed-save-btn" onclick="saveEditor()">保存</button>
    </div>`;
  sheet.querySelectorAll("[data-fkey]").forEach(el => {
    const upd = () => {
      S.editing.values[el.dataset.fkey] = el.type === "checkbox" ? el.checked : el.value;
      schedulePreview();
    };
    el.addEventListener("input", upd);
    el.addEventListener("change", upd);
  });
  sheet.querySelectorAll("[data-onkey]").forEach(el => {
    el.addEventListener("change", () => {
      S.editing.on[el.dataset.onkey] = el.checked;
      const w = el.closest(".fitem");
      if (w) {
        w.classList.toggle("off", !el.checked);
        w.querySelectorAll("[data-fkey]").forEach(i => { i.disabled = !el.checked; });
        const note = w.querySelector(".ed-autonote");
        if (note) note.classList.toggle("hidden", el.checked);
      }
      schedulePreview();
    });
  });
  const ljEl = $("#ed-launch-json");
  if (ljEl) ljEl.addEventListener("input", () => { S.editing._launchJson = {text: ljEl.value, open: !ljEl.hidden}; });
  const bjEl = $("#ed-basalt-json");
  if (bjEl) bjEl.addEventListener("input", () => { S.editing._basaltJson = {text: bjEl.value, open: !bjEl.hidden}; });
  ["ed-extra","ed-env","ed-command","ed-cwd"].forEach(id => {
    const el = $(`#${id}`);
    if (el) el.addEventListener("input", () => { collectDraft(); schedulePreview(); });
  });
  $("#ed-custom").addEventListener("change", () => { collectDraft(); schedulePreview(); });
  $("#ed-simple").addEventListener("change", collectDraft);
  ["ed-name","ed-note"].forEach(id => $(`#${id}`).addEventListener("input", collectDraft));
  schedulePreview();
  loadJsonEnvPanel();
}
async function loadJsonEnvPanel() {
  const d = S.editing;
  const wrap = $("#ed-json-env-wrap"), pre = $("#ed-json-env");
  if (!wrap || !pre || !d?.id) return;
  try {
    const r = await api(`/api/profiles/${d.id}/launch-json`);
    const env = r.exists ? (r.launch?.env || {}) : {};
    const text = envToText(env);
    pre.textContent = text || "(空)";
    wrap.hidden = !r.exists;
  } catch (e) { wrap.hidden = true; }
}
async function launchJsonExport() {
  const d = S.editing;
  if (!d || !d.id) return toast("先にプロファイルを保存してください (新規作成中は JSON を作れません)");
  try {
    collectDraft();
    await api(`/api/profiles/${d.id}`, {method:"PUT", body: editorBody()});   // 現値を保存してから書き出し
    const r = await api(`/api/profiles/${d.id}/launch-json`, {method:"POST"});
    toast("起動 JSON を作成しました");
    await refresh(false);
    /* 同一 URL への go() は syncDialog の same 判定で開き直されず、全項目モードの
       古い draft (config="") が残る — そのまま保存すると config を空で上書きして
       JSON 紐付けが振り出しに戻る (2026-11-18 報告: JSON に戻せない)。
       最新プロファイルから draft を組み直して config 主体モードへ切り替える。 */
    openEditorDom(d.id);
  } catch (e) { toast("作成に失敗しました: " + e.message); }
}
/* Basalt: 現在のフォーム値から basalt_config.json (v2) を作り直して --config に繋ぐ */
async function basaltConfigExport() {
  const d = S.editing;
  if (!d || !d.id) return toast("先にプロファイルを保存してください (新規作成中は JSON を作れません)");
  try {
    collectDraft();
    await api(`/api/profiles/${d.id}`, {method:"PUT", body: editorBody()});   // 現値を保存してから生成
    const r = await api(`/api/profiles/${d.id}/config-json`, {method:"POST"});
    toast("basalt_config.json を作成しました: " + (r.path || ""));
    await refresh(false);
    openEditorDom(d.id);   // 最新プロファイルで開き直す (同一 URL の go() では再構築されない)
  } catch (e) { toast("作成に失敗しました: " + e.message); }
}
/* Basalt JSON 主体モード: 設定 JSON を見て編集する。保存するとサーバーが values へ
   逆写し (解除して全項目モードに戻ったとき、フォームが古い値で起動し直す事故を防ぐ) */
async function basaltJsonShow() {
  const d = S.editing;
  const ta = $("#ed-basalt-json"), sv = $("#ed-basalt-save");
  if (!ta.hidden) { ta.hidden = true; sv.hidden = true; d._basaltJson = {text: ta.value, open: false}; return; }
  try {
    const r = await api(`/api/profiles/${d.id}/config-json`);
    ta.value = r.exists ? JSON.stringify(r.config, null, 2) : "";
    ta.hidden = false; sv.hidden = false;
    d._basaltJson = {text: ta.value, open: true};
  } catch (e) { toast("JSON を読み込めませんでした: " + e.message); }
}
async function basaltJsonSave() {
  const d = S.editing;
  try {
    collectDraft();
    const txt = $("#ed-basalt-json").value;
    const r = await api(`/api/profiles/${d.id}/config-json`,
                        {method:"PUT", body:{text: txt}});
    /* サーバーが JSON から逆写しした項目だけ draft へ取り込む — 「保存」で
       フォームの古い値が JSON を上書きしないため */
    for (const k of (r.synced || [])) d.values[k] = r.values[k];
    d.on = r.on;
    d._basaltJson = {text: txt, open: true};
    toast("設定 JSON を保存しました — 「保存」で確定します (フォーム値も JSON に追従)");
    renderEditor();
    schedulePreview();
  } catch (e) { toast("保存に失敗しました: " + e.message); }
}
/* 解除 = JSON を一切使わない (FreeToken fork と同じ思想): on.config=false で
   --config を外し、フォーム項目が再び CLI フラグとして飛ぶ。ファイルは残る。 */
function basaltJsonRelease() {
  collectDraft();
  S.editing.on = S.editing.on || {};
  S.editing.on.config = false;
  renderEditor();               // 全項目モード表示へ (保存して確定)
  toast("解除しました — 「保存」で確定します (JSON ファイル自体は残ります)");
}
async function launchJsonShow(btn) {
  const d = S.editing;
  const ta = $("#ed-launch-json"), sv = $("#ed-launch-save");
  if (!ta.hidden) { ta.hidden = true; sv.hidden = true; d._launchJson = {text: ta.value, open: false}; return; }
  try {
    const r = await api(`/api/profiles/${d.id}/launch-json`);
    ta.value = r.exists ? JSON.stringify(r.launch, null, 1) : "";
    ta.hidden = false; sv.hidden = false;
    d._launchJson = {text: ta.value, open: true};
  } catch (e) { toast("JSON を読み込めませんでした: " + e.message); }
}
async function launchJsonSave() {
  const d = S.editing;
  try {
    const txt = $("#ed-launch-json").value;
    await api(`/api/profiles/${d.id}/launch-json`,
              {method:"PUT", body:{text: txt}});
    d._launchJson = {text: txt, open: true};
    toast("起動 JSON を保存しました");
    schedulePreview();
    loadJsonEnvPanel();
  } catch (e) { toast("保存に失敗しました: " + e.message); }
}
function launchJsonRelease() {
  collectDraft();
  S.editing.values.config = "";
  renderEditor();               // 全項目モード表示へ (保存して確定)
  toast("解除しました — 「保存」で確定します (JSON ファイル自体は残ります)");
}
async function saveEditor() {
  if (S.busy["ed-save"]) return;
  const body = editorBody();
  if (!body.name.trim()) return toast("プロファイル名を入力してください");
  if (!body.backend) return toast("バックエンドを選択してください");
  if (!body.custom_only) {
    const b = backendById(body.backend);
    for (const f of (b?.fields || [])) {
      if (f.type !== "int" && f.type !== "float") continue;
      const enabled = f.required || (body.on ? body.on[f.key] !== false : !!f.default_on);
      if (!enabled) continue;
      const sv = String(body.values?.[f.key] ?? "").trim();
      if (f.type === "int" && sv !== "" && !/^[+-]?\d+$/.test(sv)) {
        return toast(`${f.flag} (${f.label}) は整数で入力してください (現在値: ${sv})`, 6500);
      }
      if (f.type === "float" && sv !== "" && !Number.isFinite(Number(sv))) {
        return toast(`${f.flag} (${f.label}) は数値で入力してください (現在値: ${sv})`, 6500);
      }
    }
  }
  const btn = $("#ed-save-btn");
  S.busy["ed-save"] = true;
  if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 保存中…'; }
  try {
    if (S.editing.id) await api(`/api/profiles/${S.editing.id}`, {method:"PUT", body});
    else await api("/api/profiles", {method:"POST", body});
    toast("保存しました"); closeEditor(); refresh(false);
  } catch (e) { toast("保存に失敗しました: " + e.message); }
  finally {
    S.busy["ed-save"] = false;
    if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = "保存"; }
  }
}
document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  if (!$("#acct-pop").classList.contains("hidden")) closeAcct();   // 最前面はアカウントの吹き出し
  else if ($("#sidemen").classList.contains("open")) setMenu(false);
  else if ($("#umodal").style.display === "flex") umClose();
  else closeEditor();
});

