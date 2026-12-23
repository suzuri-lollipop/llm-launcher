/* ============================================================
   セットアップ ウィザード (Google ログイン画面風の 1 画面 1 質問)
   index.html のセットアップタブから /setup として遷移してくる専用ページ。
   API は既存のものだけを叩く: /api/installs (clone/venv/pip・HF DL) と
   /api/calibrations (調整)。画面遷移は .step.active の付け替え + CSS の
   slide-in アニメ。ジョブは fire-and-forget + 2 秒ポーリング (index と同じ)。
   ============================================================ */
"use strict";

const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

/* ---------------------------------------------------------------- インフォメーションマーク
   長い説明はタイトル / ラベルの隣の SVG ⓘ に畳む (絵文字は使わない)。
   クリックでポップオーバーを開き、外側クリック / Escape / 画面遷移で閉じる。
   data-info の本文はテキストとして差し込むので HTML は解釈されない。 */
const INFO_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9.2"/><path d="M12 11.2v5"/><circle cx="12" cy="7.8" r="1" fill="currentColor" stroke="none"/></svg>';
const infoBtn = (text, id = "") =>
  `<button type="button" class="info"${id ? ` id="${id}"` : ""} data-info="${esc(text)}" aria-label="くわしい説明" aria-expanded="false">${INFO_SVG}</button>`;
const infoPop = document.createElement("div");
infoPop.className = "info-pop hidden";
infoPop.setAttribute("role", "tooltip");
document.body.appendChild(infoPop);
let infoAnchor = null;
function closeInfo() {
  infoPop.classList.add("hidden");
  if (infoAnchor) { infoAnchor.setAttribute("aria-expanded", "false"); infoAnchor = null; }
}
function openInfo(btn) {
  const text = btn.dataset.info || "";
  if (!text) return;
  if (infoAnchor === btn && !infoPop.classList.contains("hidden")) { closeInfo(); return; }
  closeInfo();
  infoPop.textContent = text;
  infoPop.classList.remove("hidden");
  infoAnchor = btn;
  btn.setAttribute("aria-expanded", "true");
  const r = btn.getBoundingClientRect();
  const pw = Math.min(320, window.innerWidth - 16);
  infoPop.style.maxWidth = pw + "px";
  const ph = infoPop.offsetHeight;
  const left = Math.min(Math.max(8, r.left + r.width / 2 - pw / 2), window.innerWidth - pw - 8);
  let top = r.bottom + 8;
  if (top + ph > window.innerHeight - 8) top = Math.max(8, r.top - ph - 8);
  infoPop.style.left = left + "px";
  infoPop.style.top = top + "px";
}
/* info ボタンの本文を差し替える (空ならマーク自体を隠す)。開いたままなら追従 */
function setInfo(sel, text) {
  const b = typeof sel === "string" ? $(sel) : sel;
  if (!b) return;
  b.dataset.info = text || "";
  b.classList.toggle("hidden", !text);
  if (!b.innerHTML.trim()) b.innerHTML = INFO_SVG;
  if (infoAnchor === b) {
    if (text) infoPop.textContent = text; else closeInfo();
  }
}
document.addEventListener("click", e => {
  const btn = e.target.closest(".info");
  if (btn) { e.preventDefault(); openInfo(btn); return; }
  if (!infoPop.contains(e.target)) closeInfo();
});
document.addEventListener("keydown", e => { if (e.key === "Escape") closeInfo(); });
window.addEventListener("scroll", closeInfo, true);
window.addEventListener("resize", closeInfo);
/* 静的 HTML の空ボタンにも SVG を入れる (ウィザードは JS 必須なので起動時に一括) */
$$(".info").forEach(b => { if (!b.innerHTML.trim()) b.innerHTML = INFO_SVG; });

/* ---------------------------------------------------------------- API */
async function api(path, opts = {}) {
  const r = await fetch(path, {
    method: opts.method || "GET",
    credentials: "same-origin",
    headers: opts.body ? { "content-type": "application/json" } : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let j = null;
  try { j = await r.json(); } catch { /* 非 JSON は本文なしで扱う */ }
  if (!r.ok) {
    const e = new Error((j && (j.detail || j.message)) || `HTTP ${r.status}`);
    e.status = r.status;
    throw e;
  }
  return j;
}

/* ---------------------------------------------------------------- 状態 */
const INS_STEPS = { clone: "リポジトリを取得", branch: "ブランチ切替", venv: "実行環境を作成",
                    precheck: "インストール内容を確認", cmake: "エンジンを設定",
                    "cmake-build": "エンジンをビルド",
                    "cargo-build": "Rust / CUDA エンジンをビルド (cargo)",
                    tools: "依存パッケージを導入 (公式セットアップ経由)",
                    model: "モデルを準備", verify: "動作確認" };
const CAL_STEPS = { prepare: "調整の準備", auto: "最適構成を自動で探す", lookup: "lookup 方式を計測",
                    sweep: "実際に測る", create: "プロファイルを更新", adjust: "調整を反映",
                    calibrate: "キャリブレーション", speed: "drafter 速度計測",
                    "calibrate-lookup": "lookup sweep", "calibrate-multi": "multi キャリブレーション",
                    "phase-mtp": "MTP 実測", "phase-dspark": "DSpark 実測",
                    "phase-lookup": "lookup 実測", tournament: "決勝",
                    restart: "サーバーを起動し直す" };
const STEP_NAMES = { queued: "待機しています", running: "", done: "完了", failed: "失敗",
                     cancelled: "中断しました", lost: "中断 (launcher 再起動)" };
const bytes = n => { n = n || 0;
  return n >= 2**30 ? (n / 2**30).toFixed(2) + " GiB"
       : n >= 2**20 ? (n / 2**20).toFixed(1) + " MB" : Math.round(n / 1024) + " KiB"; };

const W = {
  me: null, installs: { jobs: [], installable: [], tool: "uv", cacheDir: "" },
  /* flow=profile: プロファイル作成 + キャリブレーションだけのモード。
     インストール / モデルDL は行わず、ダウンロード済みモデルから選んで
     ③ 稼働設定 → ④ 接続設定 → ⑤ 調整 だけを通す (権限は profiles.edit + calibrate)。 */
  flow: new URLSearchParams(location.search).get("flow") === "profile" ? "profile" : "full",
  options: null,          // profile モードの /api/profiles/setup-options 応答
  installedMap: {},       // profile モード: バックエンド別インストール検出
  busyInstall: false,     // profile モード: セットアップジョブ実行中 (調整は開始できない)
  backend: "", ref: "", clean: false,
  kind: "", job: null, timer: null, logCursor: 0, logText: "",
  ema: null, tLast: 0, dLast: 0, growT: 0,
  cancelAt: 0,            // 中断要求を出した時刻 (強制停止ボタンの表示判定)
  cleanupShown: false,    // 中断残骸の削除画面は 1 ジョブ 1 回だけ出す
  cfgSkip: true, calProfile: null,
  cfgProfId: null, cfgProfNew: false, backends: null,
  /* 設定先行フロー (全バックエンド共通): ② モデル選択 → ③ 稼働設定 → ④ 接続設定 →
     DL / セットアップジョブ開始 → ⑤ 調整。preJob=true は「ジョブより先に設定を
     集めている」状態。② の選択は dlReq / tableReq に控え、ジョブ開始は ④ の後
     (startModelJob)。③ の config 書き戻し値は pendingUpdates に溜め、ジョブ完了で
     config ができた時に適用する (bindSetupResult / bindDownloadResult)。
     旧フロー (ジョブ完了後に ③: 実行中ジョブの再開 / 済みモデルの即時採用) は
     preJob=false のまま従来の経路を通る。 */
  preJob: false, modelSkipped: false,
  dlReq: null, tableReq: null,
  /* 設定先行フローでコンテキストを ② で選んでいない (config 無し済みモデルの採用)
     とき true — ③ でコンテキスト長を聞き、回答を tableReq.context に反映して
     セットアップジョブへ渡す (② の面板を選んだ経路は false = 二重に聞かない) */
  tableCtxPick: false,
  pendingUpdates: null, setupGpus: "", setupParallel: 0,
  cfgRendered: null,      // ③ が実際に描画した質問セット (家系別の削除・差し替え込み)
  summary: [],
};
const spec = id => (W.installs.installable || []).find(e => e.id === (id ?? W.backend)) || null;
const specName = id => (spec(id) || {}).name || id || "";
/* ref の表示名: fork 専用タグ (kind=tag) は suzuri- prefix を隠した label (v1.0.1 等) を使う。
   prefix は公式タグとの識別のためだけに存在する (git に渡す ref は完全名のまま)。
   ブランチは従来どおり ref 名そのものを表示する。 */
const refLabel = (sp, ref) => {
  const r = ((sp || {}).refs || []).find(x => x.ref === ref);
  return r && r.kind === "tag" ? r.label : (ref || "");
};
const isTagRef = (bid, ref) => {
  const p = (spec(bid) || {}).tag_prefix;
  return !!p && !!ref && String(ref).startsWith(p);
};
const profileFlow = () => W.flow === "profile";
const calKicker = () => profileFlow() ? "ステップ 4 / 4 — 調整" : "ステップ 5 / 5 — 調整";
/* profile モードの画面 chrome: ステップ番号 / 完了画面の文言 (インストール / DL 画面は出ない) */
function applyProfileChrome() {
  document.title = "プロファイル作成 — LLM Launcher";
  $("#be-kicker").textContent = "ステップ 1 / 4 — バックエンドとモデル";
  $("#md-kicker").textContent = "ステップ 1 / 4 — バックエンドとモデル";
  $("#cf-kicker").textContent = "ステップ 2 / 4 — 稼働設定";
  $("#nt-kicker").textContent = "ステップ 3 / 4 — 接続設定";
  $("#ca-kicker").textContent = "ステップ 4 / 4 — 調整";
  $("#dn-title").textContent = "プロファイルの作成と調整が完了しました";
  $("#dn-sub").textContent = "ダッシュボードの起動タブからプロファイルを起動できます。";
  setInfo("#dn-info", "調整結果はプロファイル / 起動 JSON に書き戻し済みです。");
  $("#dn-profiles").classList.remove("hidden");
  const ls = $("#login-sub");
  if (ls) ls.innerHTML = "プロファイル作成には <b>プロファイル編集権限</b> を持つアカウントが必要です。";
}
/* install ステップの実体は uv があれば uv pip、無い環境だけ venv の pip。venv_pip の
   バックエンド (Strata) は uv が在っても pip を使うので、spec / ジョブが返す tool を優先する
   (UI の手順名は実際に走る argv と同じ判定から出す)。 */
const toolLabelFor = t => (t || W.installs.tool) === "pip" ? "pip install" : "uv pip install";
const toolLabel = sp => toolLabelFor((sp || spec() || {}).tool);
const stepLabel = (name, kind) => kind === "install"
  ? (name === "install" ? toolLabelFor((W.job || {}).tool)
     : name === "tools" ? ((spec() || {}).tools_label || INS_STEPS.tools)
     : name === "branch" && isTagRef((W.job || {}).backend, (W.job || {}).ref)
       ? "バージョン切替" : (INS_STEPS[name] || name))
  : (CAL_STEPS[name] || name);

/* ---------------------------------------------------------------- 画面遷移 */
let curStep = "";
function go(id, back = false) {
  closeInfo();
  if (curStep === id) return;
  if (curStep) { const prevEl = $("#" + curStep);
                 if (prevEl) prevEl.classList.remove("active", "back"); }
  curStep = id;
  const el = $("#" + id);
  el.classList.toggle("back", !!back);
  el.classList.add("active");
  window.scrollTo({ top: 0 });
  if (id !== "s-progress" && id !== "s-download") stopPoll();
}
document.addEventListener("click", e => {
  const t = e.target.closest("[data-go],[data-back]");
  if (!t) return;
  if (t.dataset.go) {
    const dest = t.dataset.go;
    go(dest);
    if (dest === "s-model") renderModel();       // 画面に入った時に選択肢を組み立てる
    else if (dest === "s-config") renderConfig();
    else if (dest === "s-net") renderNet();
    else if (dest === "s-cal") renderCal();
  }
  else if (t.hasAttribute("data-back")) goBack();
});
/* 「もどる」は論理的な前ステップへ (ラン中画面からは戻れない) */
const BACK = { "s-backend": "s-welcome", "s-branch": "s-backend", "s-review": "s-backend",
               "s-model": "s-installed", "s-config": "s-model", "s-net": "s-config",
               "s-cal": "s-net", "s-installed": "s-backend", "s-cleanup": "s-model" };
/* profile モードの「もどる」: インストール / DL 画面が無いので backend → model → 設定 の鎖 */
const BACK_PROFILE = { "s-backend": "s-welcome-profile", "s-model": "s-backend",
                       "s-config": "s-model", "s-net": "s-config", "s-cal": "s-net" };
function goBack() {
  if (profileFlow()) {
    if (curStep === "s-cal" && W.cfgSkip !== false) { go("s-model", true); renderModel(); return; }
    const dest = BACK_PROFILE[curStep] || "s-welcome-profile";
    go(dest, true);
    if (dest === "s-backend") renderBackends();
    else if (dest === "s-model") renderModel();
    else if (dest === "s-config") renderConfig();
    else if (dest === "s-net") renderNet();
    return;
  }
  if (curStep === "s-branch") { go("s-backend", true); return; }
  if (curStep === "s-review") { go(spec() && (spec().refs || []).length > 1 ? "s-branch" : "s-backend", true); return; }
  if (curStep === "s-cal" && W.cfgSkip !== false) { go("s-model", true); renderModel(); return; }
  go(BACK[curStep] || "s-welcome", true);
  if (curStep === "s-model") renderModel();
  else if (curStep === "s-config") renderConfig();
  else if (curStep === "s-net") renderNet();
}

/* ---------------------------------------------------------------- 起動 */
async function boot() {
  try {
    W.me = await api("/api/auth/status");
  } catch { go("s-login"); return; }
  if (W.me.auth_enabled && !W.me.authenticated) { go("s-login"); return; }
  const admin = W.me.role === "admin" || (!W.me.auth_enabled);
  if (profileFlow()) {
    // プロファイル作成 + 調整のみ: install 権限は不要 (profiles.edit。調整は ⑤ で calibrate を見る)
    if (!admin && !(W.me.perms || {})["profiles.edit"]) {
      $("#perm-sub").textContent = "プロファイル作成にはプロファイル編集権限のあるアカウントが必要です。"
        + "調整には別途キャリブレーション権限が必要です。";
      go("s-perm"); return;
    }
    applyProfileChrome();
  } else if (!admin && !(W.me.perms || {}).install) { go("s-perm"); return; }
  let inst = null;
  try {
    if (profileFlow()) {
      // 読み取り専用の選択肢 (profiles.edit)。/api/installs (install 権限) は叩かない
      const pair = await Promise.all([api("/api/profiles/setup-options").catch(() => null),
                                      api("/api/calibrations").catch(() => null)]);
      inst = pair[0];
      W.activeCal = pair[1] && pair[1].active;
      if (inst) {
        W.options = inst;
        W.installedMap = inst.installed || {};
        W.busyInstall = !!inst.busy;
        W.installs = { jobs: [], installable: inst.installable || [], tool: "uv", cacheDir: inst.cache_dir || "" };
      }
    } else {
      const pair = await Promise.all([api("/api/installs").catch(() => null),
                                      api("/api/calibrations").catch(() => null)]);
      inst = pair[0];
      W.activeInstalls = pair[0] && pair[0].active;
      W.activeCal = pair[1] && pair[1].active;
    }
  } catch { /* 下で inst を見て判定 */ }
  if (!inst) { go(W.me.auth_enabled ? "s-login" : (profileFlow() ? "s-welcome-profile" : "s-welcome")); return; }
  if (!profileFlow())
    W.installs = { jobs: inst.jobs || [], installable: inst.installable || [], tool: inst.tool || "uv", cacheDir: inst.cache_dir || "" };
  const pre = new URLSearchParams(location.search).get("backend");
  if (pre && spec(pre)) W.backend = pre;

  /* 実行中のジョブがあればその画面へ素直に戻る (リロード対策)。cal は長時間走るので必須。
     profile モードはインストール / DL ジョブを引き継がない (このフローのジョブは調整だけ) */
  const live = r => r && (r.status === "running" || r.status === "queued");
  const act = profileFlow() ? null : W.installs.jobs.find(r => r.id === W.activeInstalls);
  if (live(act)) {
    W.kind = act.kind === "download" ? "download" : "install";
    W.job = act; W.backend = act.backend || W.backend;
    // 再開したジョブは旧フロー (完了後に ③ 稼働設定) で最後まで通す
    W.preJob = false; W.modelSkipped = false;
    if (W.kind === "download") { renderDownload(); go("s-download"); }
    else {
      if (act.phase === "model")
        setProgChrome("ステップ 2 / 5 — モデル", `${specName(act.backend)} がモデルを準備しています`);
      renderProgress(); go("s-progress");
    }
    startPoll();
    return;
  }
  if (W.activeCal) {
    try {
      const cal = await api("/api/calibrations/" + W.activeCal);
      if (live(cal)) {
        W.kind = "cal"; W.job = cal;
        setProgChrome(calKicker(), "この PC 向けに調整しています…");
        renderProgress(); go("s-progress"); startPoll();
        return;
      }
    } catch { /* 取得失敗時は通常の導入導線へ */ }
  }
  renderBackends();
  if (pre && spec(pre)) go("s-backend"); else go(profileFlow() ? "s-welcome-profile" : "s-welcome");
}

/* ---------------------------------------------------------------- 1: バックエンド選択 */
function renderBackends() {
  const list = $("#be-list");
  const specs = W.installs.installable || [];
  if (!specs.length) {
    list.innerHTML = `<p class="hint">UI からインストールできるバックエンドがありません。<br>管理者に連絡するか、ターミナルでセットアップしてください。</p>`;
    $("#be-note").textContent = "";
    $("#be-next").disabled = true;
    return;
  }
  if (profileFlow()) {
    /* プロファイル作成 + 調整のみ: インストール済みのバックエンドだけ選べる
       (このフローはインストール / ダウンロードを一切行わない) */
    if (!spec(W.backend) || !W.installedMap[W.backend])
      W.backend = (specs.find(s => W.installedMap[s.id]) || {}).id || "";
    list.innerHTML = specs.map(s => {
      const ok = !!W.installedMap[s.id];
      return `
      <label class="opt${s.id === W.backend ? " sel" : ""}"${ok ? "" : ' style="opacity:.45"'}>
        <input type="radio" name="be" value="${esc(s.id)}"${s.id === W.backend ? " checked" : ""}${ok ? "" : " disabled"}>
        <span class="txt"><span class="t1">${esc(s.name)}</span>
          <span class="t2">${esc(s.module_path)}</span></span>
        <span class="tag${ok ? "" : " no"}">${ok ? "インストール済み" : "未インストール"}</span>
      </label>`;
    }).join("");
    list.querySelectorAll("input").forEach(r => r.addEventListener("change", () => {
      W.backend = r.value;
      list.querySelectorAll(".opt").forEach(o => o.classList.toggle("sel", o.contains(r) && r.checked));
      renderBackends_next();
    }));
    $("#be-note").textContent = W.backend ? ""
      : "インストール済みのバックエンドが見つかりません。先に通常のセットアップでインストールしてください。";
    renderBackends_next();
    return;
  }
  if (!spec(W.backend)) W.backend = (specs.find(s => !s.cloned) || specs[0]).id;
  list.innerHTML = specs.map(s => `
    <label class="opt${s.id === W.backend ? " sel" : ""}">
      <input type="radio" name="be" value="${esc(s.id)}"${s.id === W.backend ? " checked" : ""}>
      <span class="txt"><span class="t1">${esc(s.name)}</span>
        <span class="t2">${esc(s.module_path)}</span></span>
      <span class="tag${s.cloned ? "" : " no"}">${s.cloned ? "取得済み" : "未インストール"}</span>
    </label>`).join("");
  list.querySelectorAll("input").forEach(r => r.addEventListener("change", () => {
    W.backend = r.value;
    list.querySelectorAll(".opt").forEach(o => o.classList.toggle("sel", o.contains(r) && r.checked));
    renderBackends_next();
  }));
  const sp = spec();
  $("#be-note").textContent = sp && sp.cloned && sp.current_ref
    ? `現在のバージョン: ${refLabel(sp, sp.current_ref)}` : "";
  renderBackends_next();
}
function renderBackends_next() {
  $("#be-next").disabled = !spec() || (profileFlow() && !W.installedMap[W.backend]);
  $("#be-next").dataset.go = "";
}
$("#be-next").addEventListener("click", () => {
  const sp = spec(); if (!sp) return;
  // profile モードはインストール / ブランチ選択なし — すぐモデル選択 (済みモデルのみ) へ
  if (profileFlow()) { renderModel(); go("s-model"); return; }
  const refs = sp.refs || [];
  W.ref = pickRef(sp);
  if (refs.length > 1) { renderBranches(); go("s-branch"); }
  else renderReview();
});

/* ---------------------------------------------------------------- 1b: ブランチ */
function pickRef(sp) {
  const refs = sp.refs || [];
  if (!refs.length) return sp.ref || "";
  if (refs.some(r => r.ref === sp.current_ref)) return sp.current_ref;
  if (refs.some(r => r.ref === sp.ref)) return sp.ref;
  return refs[0].ref;
}
function renderBranches() {
  const sp = spec(); const refs = (sp.refs || []);
  $("#br-sub").innerHTML = `<b>${esc(sp.name)}</b> をどのバージョンで導入するか選んでください。`;
  const branches = refs.filter(r => r.kind !== "tag");
  const tags = refs.filter(r => r.kind === "tag");
  const list = $("#br-list");
  /* ブランチはラジオ一覧。タグはプルダウン (#br-tags) に分離 — タグが増えても画面が伸びない */
  list.innerHTML = branches.map(r => `
    <label class="opt${r.ref === W.ref ? " sel" : ""}">
      <input type="radio" name="br" value="${esc(r.ref)}"${r.ref === W.ref ? " checked" : ""}>
      <span class="txt"><span class="t1">${esc(r.label)}</span>
        <span class="t2 mono">${esc(r.ref)}</span></span>
      ${r.ref === sp.current_ref ? `<span class="tag">設定済み</span>` : ""}
    </label>`).join("");
  /* タグ行 = ラジオ + プルダウン。プルダウンの表示は prefix なしの label (v1.0.1 等。
     suzuri- は公式タグとの識別のためだけに付いており画面には出さない)、value は git に渡す
     完全名。新しい順 (API の並び)。タグ-radio 未選択 (ブランチ選択中) は灰色 + 操作不可 */
  const sel = $("#br-tags"), tagRow = $("#br-tag-row"), tagRadio = $("#br-tag-radio");
  sel.innerHTML = `<option value="" disabled>タグを選択</option>`
    + tags.map(r => `<option value="${esc(r.ref)}">${esc(r.label)}</option>`).join("");
  const syncTagSel = () => {
    const on = tags.some(r => r.ref === W.ref);
    tagRadio.checked = on;
    tagRow.classList.toggle("sel", on);
    tagRow.classList.toggle("off", !on);
    sel.disabled = !on;              // 非選択中はプルダウンを開けない (ラジオで切替)
    if (on) sel.value = W.ref;       // off の間は最後の選択を灰色で保持
  };
  syncTagSel();
  list.querySelectorAll("input").forEach(r => r.addEventListener("change", () => {
    W.ref = r.value;
    list.querySelectorAll(".opt").forEach(o => o.classList.toggle("sel", o.contains(r) && r.checked));
    syncTagSel();                    // ブランチ選択 = タグ行は灰色 + 操作不可
  }));
  tagRadio.onchange = () => {        // 要素は描画間で残るので addEventListener だと重複する
    if (!tagRadio.checked || !tags.length) return;
    // まだタグを選んでいなければ新しい順の先頭 (最新) を選ぶ
    if (!tags.some(r => r.ref === sel.value)) sel.value = tags[0].ref;
    W.ref = sel.value;
    list.querySelectorAll("input").forEach(i => { i.checked = false; });
    list.querySelectorAll(".opt").forEach(o => o.classList.remove("sel"));
    syncTagSel();
  };
  sel.onchange = () => {
    if (!sel.value || sel.disabled) return;
    W.ref = sel.value;
    syncTagSel();
  };
  tagRow.classList.toggle("hidden", !tags.length);
  $("#br-tag-set").classList.toggle("hidden", !tags.some(r => r.ref === sp.current_ref));
  /* タグ一覧はリモート取得 (TTL キャッシュ)。新しいタグをすぐ選びたいときの手動更新 */
  $("#br-refresh-row").classList.toggle("hidden", !sp.tag_prefix);
  $$("button[data-go='s-review']").forEach(b => b.onclick = () => renderReview());
}
$("#br-refresh").addEventListener("click", async () => {
  const b = $("#br-refresh");
  b.disabled = true; b.textContent = "更新中…";
  try {
    const inst = await api("/api/installs?refresh=1");
    W.installs = { jobs: inst.jobs || [], installable: inst.installable || [],
                   tool: inst.tool || "uv", cacheDir: inst.cache_dir || "" };
    const sp = spec();
    if (sp && !(sp.refs || []).some(r => r.ref === W.ref)) W.ref = pickRef(sp);
    renderBranches();
  } catch (e) { alert("一覧を更新できませんでした: " + e.message); }
  finally { b.disabled = false; b.textContent = "一覧を更新"; }
});

/* ---------------------------------------------------------------- 1c: 確認 */
function renderReview() {
  const sp = spec(); if (!sp) { go("s-welcome"); return; }
  $("#rv-title").textContent = `${sp.name} をインストール`;
  const doing = !sp.cloned ? `新しいバージョン ${refLabel(sp, W.ref || sp.ref) || "既定"} を取得`
    : (sp.current_ref && sp.current_ref !== W.ref && W.ref ? `バージョンを ${refLabel(sp, sp.current_ref)} → ${refLabel(sp, W.ref)} に変更` : "取得済みのまま進める");
  const rows = [
    ["ソフトウェア", `${esc(sp.name)} <span class="mono">${esc(sp.module_path)}</span>`],
    ["バージョン", W.ref ? esc(refLabel(sp, W.ref)) : "既定"],
    ["実行内容", sp.cargo
      ? "1. リポジトリを取得<br>2. Rust / CUDA エンジンをビルド (cargo)<br>3. バイナリ動作確認"
      : (`1. リポジトリを取得<br>2. 実行環境を作成<br>`
        + (sp.tools_step ? `3. ${sp.tools_label || "依存パッケージを導入 (公式セットアップ経由)"}` : "3. 依存パッケージを導入")
        + (sp.cmake ? "<br>4. ネイティブエンジンをビルド" : ""))],
    ["この後の予定", doing],
  ];
  if (sp.tools_step) rows.push(["エンジンビルド",
    `② のモデル設定で系統別に実行 ${infoBtn("初回は 10〜30 分かかります。導入済みならスキップされます。")}`]);
  $("#rv-rows").innerHTML = rows.map(([k, v]) =>
    `<div class="row-item"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
  $("#rv-preview").textContent = sp.cargo
    ? "git clone → cargo build --release -p server (--features cuda)"
    : (`git clone → .venv → `
      + (sp.tools_step ? (sp.tools_label || "公式セットアップ経由で依存パッケージを導入")
         : (sp.install_label || (sp.requirements ? `${toolLabel(sp)} -r ${sp.requirements}` : `${toolLabel(sp)} -e ".[${sp.extras || "accel"}]"`)))
      + (sp.cmake ? " → cmake configure + build" : ""));
  $("#rv-start").disabled = false;
  $("#rv-start").textContent = "インストール";
  go("s-review");
}
$("#rv-start").addEventListener("click", async () => {
  const sp = spec(); if (!sp) return;
  const btn = $("#rv-start");
  btn.disabled = true; btn.textContent = "開始中…";
  try {
    const job = await api("/api/installs", { method: "POST",
      body: { backend: sp.id, clean: $("#rv-clean").checked === true, ref: W.ref || "" } });
    W.kind = "install"; W.job = job;
    W.logCursor = 0; W.logText = "";
    renderProgress(); go("s-progress"); startPoll();
  } catch (e) {
    alert("開始できませんでした: " + e.message);
    btn.disabled = false; btn.textContent = "インストール";
  }
});

/* ---------------------------------------------------------------- 進捗 (install / cal 兼用) */
function setProgChrome(kicker, title, logOn = true) {
  $("#pg-kicker").textContent = kicker;
  $("#pg-title").textContent = title;
  $("#pg-logbox").style.display = logOn ? "" : "none";
}
function renderProgress() {
  const r = W.job || {};
  const steps = r.steps || [];
  const idx = steps.indexOf(r.step);
  const stepsHtml = steps.map((name, i) => {
    const cur = r.step === name && (r.status === "running" || r.status === "queued");
    const done = (idx >= 0 && idx > i) || r.status === "done";
    const bad = r.status === "failed" && r.step === name;
    const cls = cur && !bad ? "now" : done ? "ok" : bad ? "bad" : "wait";
    return `<li class="${cls}"><span class="ic">${cur && !bad ? '<span class="spin"></span>' : ""}</span>${esc(stepLabel(name, W.kind))}</li>`;
  }).join("");
  const psEl = $("#pg-steps");
  if (psEl._html !== stepsHtml) { psEl._html = stepsHtml; psEl.innerHTML = stepsHtml; }   // 変更なしの組み直しは選択を壊す
  $("#pg-cancel").style.display = (r.status === "running" || r.status === "queued") ? "" : "none";
  const pgTxt = W.logText || "(ログ待ち…)";
  if ($("#pg-log").textContent !== pgTxt) $("#pg-log").textContent = pgTxt;
  const err = $("#pg-err");
  err.classList.toggle("hidden", !r.error);
  if (r.error) err.textContent = r.error;
  $("#pg-title").textContent = W.kind === "install"
    ? (r.phase === "model"
        ? (r.status === "done" ? "モデルの準備が完了しました"
           : r.status === "running" ? `${specName(r.backend) || "Strata"} がモデルを準備しています`
           : (STEP_NAMES[r.status] || "準備中"))
        : (r.status === "done" ? "インストールが完了しました" : STEP_NAMES[r.status] && r.status !== "running" ? STEP_NAMES[r.status] : "インストール中…"))
    : $("#pg-title").textContent;
}
async function pullLog(ep) {
  if (!W.job) return;
  try {
    const r = await api(`/${ep}/${W.job.id}/log?cursor=${W.logCursor}`);
    const lines = r.lines || [];
    if (r.start < W.logCursor || r.start === 0) W.logText = lines.join("\n");
    else if (lines.length) W.logText = (W.logText ? W.logText + "\n" : "") + lines.join("\n");
    W.logCursor = (r.start || 0) + lines.length;
    if (curStep === "s-progress" || curStep === "s-download") {
      const el = curStep === "s-download" ? $("#dl-log") : $("#pg-log");
      const txt = W.logText || "(ログ待ち…)";
      if (el.textContent !== txt) el.textContent = txt;   // 変化なしの書き込みでログの選択を解除しない
    }
  } catch { /* ログは取れなくても進捗に影響しない */ }
}
async function pollTick() {
  if (!W.job) return;
  const ep = W.kind === "cal" ? "api/calibrations" : "api/installs";
  try {
    const r = await api(`/${ep}/${W.job.id}`);
    W.job = r;
  } catch { return; }
  if (W.kind === "download") { await pullLog("api/installs"); renderDownload(); }
  else {
    renderProgress();
    await pullLog(W.kind === "cal" ? "api/calibrations" : "api/installs");
  }
  const st = W.job.status;
  if (st === "done" || st === "failed" || st === "cancelled" || st === "lost") {
    stopPoll();
    await finishJob();
  }
}
/* インストール完了後の追い書き — 長い案内は完了タイトルの ⓘ に畳む */
const INSTALL_NOTES = {
  strata: "系統・サイズ・コンテキスト長を選ぶと、Strata 本体のセットアップ手順により、ダウンロードと"
    + "起動設定の作成までこの画面で最後まで実行します。ターミナルでの作業は不要です。",
  maya: "系統は GLM-5.3-Flash / GLM-5.3 (744B) / DeepSeek / MiniMax / Qwen / Hy4-Flash から選びます。"
    + "Maya 本体のセットアップ手順により、エンジンビルド・ダウンロード・起動設定の作成までこの画面で最後まで実行します。ターミナルでの作業は不要です。",
};
async function finishJob() {
  const r = W.job || {};
  if (W.kind === "install") {
    if (r.phase === "model") {
      // Strata / Maya ② のモデル構成ジョブ: 設定先行フローではプロファイルへの
      // config 紐付け + ③ の回答適用をして調整 (⑤) へ。旧フロー (実行中ジョブの
      // 再開 / 済みモデルの即時採用) は従来どおり稼働設定 (③) へ直行する
      if (r.status === "done") {
        W.summary.push({ ok: true, t: `${specName(r.backend) || "Strata"} のモデル設定が完了しました` });
        if (W.preJob && W.cfgProfId) {
          await bindSetupResult(r);
          renderCal(); go("s-cal"); return;
        }
        renderConfig(); go("s-config"); return;
      }
      renderProgress();
      offerRetry("モデル選びからやり直す");
      return;
    }
    if (r.status === "done") {
      W.summary.push({ ok: true, t: `${specName(r.backend)} をインストールしました` });
      $("#ok-title").textContent = `${specName(r.backend)} のインストールが完了しました`;
      $("#ok-sub").textContent = INSTALL_NOTES[r.backend] ? "次はモデルの設定です。" : "次はモデルのダウンロードです。";
      setInfo("#ok-info", INSTALL_NOTES[r.backend] || "");
      go("s-installed");
    } else {
      renderProgress();
      offerRetry("やり直す");   // 失敗 / 中断は確認画面へ戻して再実行できるようにする
    }
  } else if (W.kind === "download") {
    renderDownload();
    if (r.status === "done") {
      W.summary.push({ ok: true, t: `モデル ${r.repo_id} を取得しました` });
      $("#dl-title").textContent = "ダウンロードが完了しました";
      $("#dl-bar").style.width = "100%";
      $("#dl-note").textContent = bytes((r.progress || {}).done) + " を保存しました";
      $("#dl-cancel").style.display = "none";
      // 設定先行フロー: モデルをプロファイルに紐付けて調整 (⑤) へ自動で進む。
      // 旧フローは「次へ」ボタンで稼働設定 (③) へ
      if (W.preJob && W.cfgProfId) {
        await bindDownloadResult(r);
        renderCal(); go("s-cal"); return;
      }
      $("#dl-next").classList.remove("hidden");
    } else if (r.status === "cancelled") {
      $("#dl-title").textContent = "中断しました";
      $("#dl-retry").hidden = false;
      /* 中断後はダウンロード途中のモデルを削除するか選ぶ画面へ (1 ジョブ 1 回) */
      if (!W.cleanupShown) { W.cleanupShown = true; renderCleanup(); go("s-cleanup"); }
    } else {
      $("#dl-err").textContent = r.error || "ダウンロードに失敗しました";
      $("#dl-err").classList.remove("hidden");
      $("#dl-title").textContent = "ダウンロードに失敗しました";
      $("#dl-retry").hidden = false;
    }
  } else if (W.kind === "cal") {
    if (r.status === "done") { W.summary.push({ ok: true, t: "調整が完了しました" }); renderDone(); go("s-done"); }
    else { renderProgress(); offerRetry("完了画面へ進む"); }
  }
}
/* 失敗 / 中断時に次へボタンを出して行き先を選ぶ (中断→再実行、調整失敗→そのまま完了) */
function offerRetry(label) {
  const b = $("#pg-next");
  b.textContent = label;
  b.classList.remove("hidden");
  b.onclick = () => {
    b.classList.add("hidden");
    if (W.kind === "cal") { W.summary.push({ ok: false, t: "調整は完了しませんでした — 後で実行できます" }); renderDone(); go("s-done"); }
    else if ((W.job || {}).phase === "model") { renderModel(); go("s-model"); }
    else { renderReview(); }
  };
}
$("#pg-cancel").addEventListener("click", async () => {
  if (!W.job) return;
  // 仮ジョブ (id 空) のときに /api/installs//cancel を叩くと 404 "Not Found"
  // になって中断できない。実行中ジョブを解決してから送る。
  const id = W.kind === "cal" ? (W.job.id || "") : (dlCancelId() || W.job.id || "");
  if (!id) { alert("中断できるジョブが見つかりません。画面を更新してください。"); return; }
  if (!confirm("実行中のジョブを中断しますか?")) return;
  try {
    await api(`/${W.kind === "cal" ? "api/calibrations" : "api/installs"}/${encodeURIComponent(id)}/cancel`, { method: "POST" });
  } catch (e) { alert("中断できませんでした: " + e.message); }
});
$("#dl-retry").addEventListener("click", () => { renderModel(); go("s-model"); });
$("#dl-next").addEventListener("click", () => { renderConfig(); go("s-config"); });

/* ---------------------------------------------------------------- 2: モデル
   2択のプルダウン: 「ダウンロードする」= supported_models 表から / 「済みのを使う」
   = /api/hf-models (HF キャッシュ + 各バックエンドのモデルフォルダ) から選ぶ。
   repo id 直接入力は「その他」の details に格納し、既定の導線にはしない。 */
let mdLocal = [];                                   // /api/hf-models のダウンロード済み一覧
const mdMode = () => ($$("#md-modes input").find(i => i.checked) || {}).value || "dl";
/* ---- GGUF 量子化の選択 (DL 前) --------------------------------------------
   GGUF repo は全量子化が 1 repo に入る (safetensors 配布と違う) ので、ファイル
   一覧を HF から取って量子化を選ばせ、選択パスだけ allow_patterns で落とす。
   レイアウト (ルート / サブフォルダ / .gguf_file / 分割) の分類はサーバー側。 */
let mdRepoFiles = null;                             // 直近 fetch の {repo_id, groups, mmproj}
let mdRepoTok = 0;
let mdRepoTimer = null;
const fmtSize = b => b > (1 << 30) ? (b / (1 << 30)).toFixed(1) + "GB" : b > (1 << 20) ? Math.round(b / (1 << 20)) + "MB" : Math.round(b / 1024) + "KB";
function mdGgufHide() {
  mdRepoFiles = null;
  $("#md-gguf-field").classList.add("hidden");
  $("#md-gguf-mmproj-row").classList.add("hidden");
  $("#md-gguf-note").classList.add("hidden");
}
async function mdFetchRepoFiles(repo) {
  const tok = ++mdRepoTok;
  mdGgufHide();
  if (!repo || mdMode() !== "dl" || W.backend === "basalt"
      || W.backend === "strata" || W.backend === "maya") return;
  const note = $("#md-gguf-note");
  note.textContent = "HF のファイル一覧を取得中…";
  note.classList.remove("hidden");
  try {
    const d = await api(`/api/hf-repo-files?repo_id=${encodeURIComponent(repo)}`);
    if (tok !== mdRepoTok) return;                  // 入力連打の古い応答は捨てる
    if (d.ok && (d.groups || []).length) {
      mdRepoFiles = d;
      $("#md-gguf").innerHTML = d.groups.map((g, i) =>
        `<option value="${i}">${esc(g.name)} — ${fmtSize(g.size)}${g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : ""}</option>`).join("");
      $("#md-gguf-field").classList.remove("hidden");
      const showMm = W.backend !== "llm-server" && !!(d.mmproj || []).length;
      $("#md-gguf-mmproj-row").classList.toggle("hidden", !showMm);
      $("#md-gguf-mmproj").checked = showMm;
      if (showMm)
        $("#md-gguf-mmproj-row .lab").textContent = `mmproj も取得 (${d.mmproj[0].path} — 画像入力)`;
      note.textContent = "GGUF リポジトリ: 選択した量子化だけ取得します (リポジトリ全体にはすべての量子化が含まれ、非常に大きいため)。";
    } else if (d.ok) {
      note.classList.add("hidden");                 // GGUF でない repo = 従来どおり全体
    } else {
      note.textContent = `ファイル一覧を取得できませんでした (${d.error || "不明"}) — repo 全体を取得します。`;
    }
  } catch (e) {
    if (tok !== mdRepoTok) return;
    note.textContent = `ファイル一覧を取得できませんでした (${e.message}) — repo 全体を取得します。`;
  }
}
function mdRepoChanged() {
  clearTimeout(mdRepoTimer);
  const repo = $("#md-repo").value.trim() || $("#md-sel").value;
  mdRepoTimer = setTimeout(() => mdFetchRepoFiles(repo), 350);
}
/* ---- Strata / Maya: 純正セットアップを --yes (非対話) で走らせる選択面板 --------
   面板 (家系/サイズ/コンテキスト/ビジョン) は共通。表の単一の源は submodule で、
   Strata は strata_setup / Maya は maya_setup が読み出す (mdT() が現在バックエンドの表)。 */
/* 行は [見出し, 1 行補足, ⓘ の長い説明]。長い説明は選択肢の ⓘ に畳む */
const MD_LABELS = {
  other: [["モデルをダウンロードする", "対応モデルの一覧から選んで取得します",
           "Hugging Face からモデルをダウンロードします。取得済みのモデルはグレー表示になり、「ダウンロード済みのモデルを使う」から選べます。"],
          ["ダウンロード済みのモデルを使う", "この PC にあるモデルを再取得なしで選びます",
           "HF キャッシュと各バックエンドのモデルフォルダから、この PC にあるモデルだけを表示します。"]],
  strata: [["モデルをダウンロードする", "系統・サイズ・コンテキスト長を選びます",
            "Strata 本体のセットアップ手順により、ダウンロードと起動設定の作成までこの画面で完了します。ターミナルでの作業は不要です。中断しても続きから再開できます。"],
           ["ダウンロード済みのモデルを使う", "この PC に重みがあるモデルから選びます",
            "再取得はありません。コンテキスト長は稼働設定で選びます。起動設定が無い場合は、公式セットアップが設定だけ作成します。"]],
  maya: [["モデルをダウンロードする", "系統・サイズ・コンテキスト長を選びます",
          "Maya 本体のセットアップ手順により、エンジンビルド・ダウンロード・起動設定の作成までこの画面で完了します。ターミナルでの作業は不要です。中断しても続きから再開できます。"],
         ["ダウンロード済みのモデルを使う", "この PC に重みがあるモデルから選びます",
          "再取得はありません。コンテキスト長は稼働設定で選びます。起動設定が無い場合は、公式セットアップが設定だけ作成します。"]],
};
const mdTableBackend = () => W.backend === "maya" || W.backend === "strata";
function setMdModeLabels(backend) {
  const L = MD_LABELS[backend] || MD_LABELS.other;
  $("#md-dl-mode-t1").textContent = L[0][0]; $("#md-dl-mode-t2").textContent = L[0][1];
  $("#md-local-mode-t1").textContent = L[1][0]; $("#md-local-mode-t2").textContent = L[1][1];
  setInfo("#md-dl-info", L[0][2]); setInfo("#md-local-info", L[1][2]);
  // Strata / Maya はモデル設定なしでは起動設定 (values.config) が作れないので「あとでする」を隠す。
  // profile モードはモデル選択が必須 (調整にモデルが要る) ので常に隠す
  $("#md-later").classList.toggle("hidden", profileFlow() || backend === "strata" || backend === "maya");
}
async function loadStrata() {
  // profile モードは setup-options が読んだ表を使う (/api/installs/* は install 権限)。
  // W.mdStrata にも入れる — mdT() / mdAdoptLocalTable がここを参照するため
  // (入れないと済みモデル選択が無反応で先に進めない。2026-11-16 実害)
  if (profileFlow()) {
    W.mdStrata = (W.options && W.options.strata)
      || { available: false, families: {}, contexts: [], configs: [], venv_ready: false };
    return W.mdStrata;
  }
  if (W.mdStrata) return W.mdStrata;
  try { W.mdStrata = await api("/api/installs/strata-model"); }
  catch { W.mdStrata = { available: false, families: {}, contexts: [], configs: [], venv_ready: false }; }
  return W.mdStrata;
}
async function loadMaya() {
  if (profileFlow()) {
    W.mdMaya = (W.options && W.options.maya)
      || { available: false, families: {}, configs: [], venv_ready: false };
    return W.mdMaya;
  }
  if (W.mdMaya) return W.mdMaya;
  try { W.mdMaya = await api("/api/installs/maya-model"); }
  catch { W.mdMaya = { available: false, families: {}, configs: [], venv_ready: false }; }
  return W.mdMaya;
}
/* 現在バックエンドの表 (Strata / Maya の面板は同じ描画関数を使う) */
const mdT = () => (W.backend === "maya" ? W.mdMaya : W.mdStrata) || {};
function mdStModels() {
  return ((mdT().families || {})[W.mdStFam] || {}).models || {};
}
function mdStFull(m) {
  const h = (mdStModels()[m] || {}).have || {};
  return !!(h.files && h.found >= h.files);
}
function mdStFillSizes() {
  const st = mdT();
  const ms = mdStModels();
  const isMaya = W.backend === "maya";
  const ram = (st.pc || {}).ram_gb || 0;
  const ids = Object.keys(ms);
  // 推奨: Strata = この PC の RAM に収まる最大サイズ (無ければ最小)。
  // Maya = 純正の選び方そのまま (表の rec: GLM は 24GB 以下で Maya-S24、DS4 は公開済み
  // Maya quant 優先、MM3 は VRAM+RAM に収まるもの、Qwen は Q5_K_M)
  let rec;
  if (isMaya) {
    rec = ((st.families || {})[W.mdStFam] || {}).rec || ids[0] || "";
  } else {
    const fit = ids.filter(m => !(Number(ms[m].ram_gb) > ram))
                   .sort((a, b) => (ms[b].ram_gb || 0) - (ms[a].ram_gb || 0));
    rec = fit[0] || ids[0] || "";
  }
  // ダウンロード択の一覧は「まだ無いモデル」から選ぶ — 済み / 未公開 / この PC に
  // 収まらない (Hy4-Flash の hy4_fit: fits=false) ものはグレー表示 (選択不可)
  const avail = m => !mdStFull(m) && ms[m].published !== false && ms[m].fits !== false;
  if (!ids.includes(W.mdStModel) || !avail(W.mdStModel)) {
    W.mdStModel = (rec && avail(rec) ? rec : "") || ids.find(avail) || rec || "";
  }
  $("#md-size").innerHTML = ids.map(m => {
    const d = ms[m] || {}; const bits = [];
    if (isMaya) {
      if (d.memory_gb) bits.push(`VRAM+RAM 約${Math.round(d.memory_gb)} GB`);
    } else if (d.ram_gb) {
      bits.push(`RAM ${d.ram_gb} GB${ram && d.ram_gb > ram ? " ※この PC " + ram + " GB" : ""}`);
    }
    if (!mdStFull(m) && d.download_gb) bits.push(`DL ${isMaya ? Math.round(d.download_gb) : d.download_gb} GB`);
    const unpub = d.published === false;
    const nofit = d.fits === false;
    const notes = [];
    if (mdStFull(m)) notes.push("ダウンロード済み" + (((d.have || {}).gb) ? " " + d.have.gb + " GB" : ""));
    if (unpub) notes.push("未公開");
    if (nofit) notes.push("この PC の VRAM では起動できません");
    notes.push(...bits);
    if (m === rec && avail(m)) notes.push("推奨");
    const label = (d.label || m) + (notes.length ? " — " + notes.join(" · ") : "");
    return `<option value="${esc(m)}"${m === W.mdStModel ? " selected" : ""}${mdStFull(m) || unpub || nofit ? " disabled" : ""}>`
      + `${esc(label)}</option>`;
  }).join("") || '<option value="">サイズ一覧が空です</option>';
  // vision は対応パックだけ選択を出して既定 ON。非対応は送信しない
  const d = ms[W.mdStModel] || {};
  $("#md-vision-opt").style.display = d.vision ? "" : "none";
  $("#md-vision-opt").classList.toggle("sel", $("#md-vision").checked);
  mdStHint();
}
function mdStRecCtx() {
  const d = mdStModels()[W.mdStModel] || {};
  return Number(d.rec_context) || (W.backend === "maya" ? 32768 : 131072);
}
/* GPU の使い方 (複数枚共有) は ③ 稼働設定の GPU 分割質問 (FreeToken 基準の tp 位置) で聞く。
   ② はモデル構成 (家系/サイズ/コンテキスト/ビジョン) だけを担当する。 */
function mdStFillCtx() {
  const st = mdT();
  const fam = (st.families || {})[W.mdStFam] || {};
  const d = mdStModels()[W.mdStModel] || {};
  const maxc = Number(fam.max_context) || 524288;
  // コンテキスト一覧はモデル別 (Maya: Hy4-Flash = hy4_fit / GLM-5.3 (744B) =
  // g53_contexts の「この PC に収まる分」) が在ればそれ、無ければ家系が持つ
  // (Maya: GLM・DS4・MM3 1M / Qwen 256K、Strata: Flash-Next・DS4.1 1M / Qwen3.6 256K
  // が上限。owner 方針: 対応する全てで 1M まで)
  const src = (d.contexts || []).length ? d.contexts
            : ((fam.contexts || []).length ? fam.contexts : (st.contexts || []));
  const cs = (src.length ? src : [8192, 32768, 65536, 131072, 204800, 262144])
    .filter(c => c <= maxc);
  // 既定は純正の推奨 (own_path_context / ram_ctx / recommended_context 系)。家族・サイズを変えたら推奨へ戻る
  const rec = mdStRecCtx();
  if (!cs.includes(W.mdStCtx) || W.mdStCtxRec !== rec)
    W.mdStCtx = cs.includes(rec) ? rec : (cs.includes(131072) ? 131072 : cs[0]);
  W.mdStCtxRec = rec;
  $("#md-ctx").innerHTML = cs.map(c => `<option value="${c}"${c === W.mdStCtx ? " selected" : ""}>`
    + `${CF_TOK(c)}${c === rec ? " · 推奨" : ""}</option>`).join("");
  mdStHint();   // 推奨と選択の差はヒントに出す (サイズ変更後は ctx が後から変わるためここで再計算)
}
function mdStHint() {
  const st = mdT();
  const d = mdStModels()[W.mdStModel] || {};
  const fam = (st.families || {})[W.mdStFam] || {};
  const isMaya = W.backend === "maya";
  const name = isMaya ? "Maya" : "Strata";
  const pc = st.pc || {};
  /* 説明はサイズ欄の ⓘ へ。画面に残すのは対処が要る警告だけ */
  const info = []; const warn = [];
  if (!st.available) warn.push(`${name} のモデル一覧を読み出せませんでした。PC が高負荷の可能性があります。少し待ってからもう一度お試しください`);
  else if (!st.venv_ready) warn.push(`${name} の実行環境がまだありません。前に戻って ① インストールを実行してください`);
  if (d.about) info.push(d.about);
  const h = d.have || {};
  if (h.files && h.found >= h.files) {
    info.push("重みはこの PC にあります。公式セットアップが重みファイルを検証してダウンロードを省略し、起動設定の作成だけを行うため短時間で終わります");
  } else if (h.found) {
    info.push(`重みが一部のみ存在します (${h.found}/${h.files})。不足分をダウンロードします`);
  } else if (d.download_gb) {
    info.push(`ダウンロード ${isMaya ? Math.round(d.download_gb) : d.download_gb} GB`);
  }
  if (isMaya) {
    if (d.memory_gb) info.push(`VRAM+RAM 約${Math.round(d.memory_gb)} GB で全体を保持します。足りない分は SSD から読みます`);
    if (d.published === false) info.push("この量子化はまだ公開されていません。公開まで選べません");
    if (d.fits === false) warn.push(d.fit_error || "この PC の VRAM では起動できません (より小さいサイズを選んでください)");
    if (d.gated) {
      warn.push("アクセス制限付き (gated) リポジトリです。Hugging Face のトークンが必要です");
      info.push("トークンは HF_TOKEN 環境変数か hf auth login で設定できます");
    }
    if (st.available && fam.engine_ready === false)
      info.push("エンジンはこの設定の中でこの PC 向けにコンパイルします。初回は 10〜30 分かかります");
    if (st.available && W.mdStFam === "ik2")
      info.push("Inkling 2 Mini は実験的プレビュー (NVIDIA: Linux / Windows。Linux は 2 枚まで) です。ドラフターはセットアップで取得し、エンジンが初回起動時に 1 回だけ計測 (~1 分・最初の回答の前) して使うか決めます。⑤ の調整は計測記録を消して再計測を促します。コンテキストは 1M まで (VRAM に収まらないキャッシュは KV streaming で RAM に置きます)");
    else if (st.available && W.mdStFam === "hy4")
      info.push("MTP ブロック / DFly2 drafter の速度計測 (どちらが速いかの A/B) はセットアップでは行わず、⑤ の調整に集約します。ファイル自体は VRAM に収まる場合はダウンロードされます。スキップすると drafter なしで起動します");
    else if (st.available && W.mdStFam !== "glm")
      info.push("DSpark / MTP drafter の速度計測はセットアップでは行わず、⑤ の調整に集約します。スキップすると drafter なしで起動します");
    if (st.available && W.mdStFam === "minimax")
      info.push("MiniMax は公式仕様どおり、短い prefill 計測だけセットアップに含まれます。数分・エンジン起動 1 回です");
    if (W.mdStFam === "hy4" && (d.streamed_contexts || []).includes(Number(W.mdStCtx)))
      info.push("このコンテキストは KV streaming で動かします: attention キャッシュの古い行は RAM に置き (公式 hy4_fit の計算)、VRAM には最新分だけを残します。回答は同じで、長文の読み書きが数%遅くなります");
    if (W.mdStFam === "ik2" && d.layout === "offload")
      info.push("この VRAM では offload パスで動きます: よく使うエキスパートを VRAM に置き、残りは RAM にピン留めして必要時に取得/計算します (公式 ik2_fit の計算)。全エキスパートが VRAM に収まるより遅くなります");
    if (W.mdStFam === "ik2" && d.kv_streamed)
      info.push("このコンテキストは KV streaming で動かします: キャッシュの一部を RAM に置き、トークンごとにバス越しに読みます (公式 ik2_fit の計算)。回答は同じで、深い会話ほど遅くなります");
    if (d.experimental)
      warn.push("実験的プレビューです: 一部の GPU (Linux・単一 GPU) でのみ動作確認されています。動かない場合は上流 (開発元) へ報告してください");
    if (d.g53)
      info.push("GLM-5.3 (744B) はテキスト専用です (画像入力なし)。KV キャッシュはエンジン固有の形式で、コンテキスト一覧はこの PC の VRAM に収まる分だけを表示します");
  } else if (d.ram_gb) {
    info.push(`RAM ${d.ram_gb} GB 推奨`);
  }
  if (!isMaya && W.mdStFam === "inkling-2-mini") {
    info.push("大きいコンテキストはグローバル KV キャッシュを RAM に退避して動かします (Host KV Offload・エンジン 0.1.66+)。RAM 容量が上限になります (エンジンは足りない分を自動で退避 / 縮小)。KV は並列数に比例するので、③ で並列数を上げるときはコンテキストと RAM に注意してください");
    info.push("複数 GPU は CUDA 2〜4 枚の expert parallel / layer-split に対応します (0.2.20+。公式セットアップがカードの組み合わせから方式を選びます)");
    if (d.drafter_off_reason)
      warn.push("GGUF ビルド: エンジン 0.1.66 の上流のバグ (DSpark テンソル名不一致) のため drafter なしで起動します (デコードは遅くなります)。DSpark を使う場合はネイティブ SQ ビルド (SQ-20 / SQ-15 / SQ-10) を選んでください");
  }
  if (pc.disk_free_gb) info.push(`モデル保存先 ${pc.data_dir || (isMaya ? "Maya-data" : "Strata-data")} の空き ${pc.disk_free_gb} GB`);
  /* 純正の対話と同じ立場: 推奨より大きいコンテキストは「注記して従う」。
     24GB クラスで 512K はエンジン起動時の KV 確保に失敗しうる (2026-11-09 実測) */
  const rec = mdStRecCtx();
  if (W.mdStCtx > rec) {
    warn.push(`コンテキスト ${CF_TOK(W.mdStCtx)} はこの PC 向け推奨 ${CF_TOK(rec)} より大きい値です。起動時に VRAM/RAM 不足で失敗することがあります`);
  }
  /* own-path 家系 (Qwen3.6) は純正が単一 GPU 宣言 — 2 枚在っても分割できない */
  const cards = ((st.pc || {}).gpus || []).filter(g => g.usable);
  if (cards.length >= 2 && (d.multi_gpu === false || (d.multi_gpu === undefined && fam.multi_gpu === false)))
    warn.push("このモデルは現在単一 GPU 専用です");
  setInfo("#md-size-info", info.join("\n"));
  const hint = $("#md-strata-hint");
  hint.textContent = warn.join(" ・ ");
  hint.classList.toggle("hidden", !warn.length);
}
function mdSync() {
  const mode = mdMode();
  $$("#md-modes .opt").forEach(o => {
    const i = o.querySelector("input"); o.classList.toggle("sel", i.checked); });
  if (mdTableBackend()) {
    /* 2 択は他バックエンドと同じ形: ダウンロード択 (済みのサイズはグレー) /
       ダウンロード済みのモデルを使う (モデル名で並べ、JSON は一切見せない) */
    const isMaya = W.backend === "maya";
    $("#md-adv").hidden = true;
    $("#md-repo").value = "";                        // repo id 直接入力は純正セットアップでは意味が無い
    ["#md-dl-field", "#md-local-field", "#md-speed-field"].forEach(s => $(s).classList.add("hidden"));
    $("#md-strata").classList.toggle("hidden", mode !== "dl");
    $("#md-strata-exist-field").classList.toggle("hidden", mode !== "local");
    const btn = $("#md-start");
    const st = mdT();
    if (mode === "dl") {
      btn.textContent = "次へ";
      const sizeOpt = $("#md-size").selectedOptions[0];
      btn.disabled = !st.available || !st.venv_ready || !W.mdStFam || !W.mdStModel
        || !!(sizeOpt && sizeOpt.disabled);   // 取得済み (グレー) の選択では開始しない
      $("#md-dest").textContent = "";        // 手順の長い案内はダウンロード択の ⓘ に畳んである
    } else {
      btn.textContent = "このモデルで続ける";
      btn.disabled = !$("#md-strata-exist").value;
      const sel = (st.downloaded || []).find(x => x.key === $("#md-strata-exist").value);
      $("#md-dest").textContent = sel
        ? `${sel.label} — ${sel.gb || "?"} GB · 再取得なし`
        : "";
    }
    return;
  }
  setMdModeLabels(W.backend);
  $$("#md-modes .opt").forEach(o => {
    if ((o.querySelector("input") || {}).value === "local") o.style.display = "";
  });
  const adv = $("#md-adv");
  adv.hidden = mode !== "dl";
  if (mode !== "dl") { $("#md-repo").value = ""; mdGgufHide(); }   // 直接入力 / GGUF 選択は DL 時のみ
  $("#md-strata").classList.add("hidden");
  $("#md-strata-exist-field").classList.add("hidden");
  $("#md-dl-field").classList.toggle("hidden", mode !== "dl");
  $("#md-local-field").classList.toggle("hidden", mode !== "local");
  $("#md-speed-field").classList.toggle("hidden", mode !== "dl");
  const btn = $("#md-start");
  if (mode === "dl") {
    btn.textContent = "次へ";
    const repo = $("#md-repo").value.trim();
    const selOpt = $("#md-sel").selectedOptions[0];
    // repo id 手入力は明示 intent なので許可。一覧選択は取得済み (グレー) を弾く
    btn.disabled = repo ? false : (!$("#md-sel").value || !!(selOpt && selOpt.disabled));
    const sp = spec();
    $("#md-dest").textContent = sp && sp.model_data
      ? `保存先: ${sp.name} のモデルフォルダ`
      : `保存先: HF キャッシュ${W.installs.cacheDir ? " " + W.installs.cacheDir : ""}`;
  } else {
    btn.textContent = "このモデルを使う";
    btn.disabled = !$("#md-local").value;
    const m = mdLocal.find(x => x.snapshot === $("#md-local").value);
    $("#md-dest").textContent = m ? `場所: ${m.snapshot}` : "";
  }
}
/* profile モード: ダウンロード択は出さない — 「ダウンロード済みのモデルを使う」に固定 */
function mdForceLocal() {
  if (!profileFlow()) return;
  const localR = $$("#md-modes input").find(i => i.value === "local");
  if (localR) localR.checked = true;
  $("#md-modes").classList.add("hidden");
  $("#md-later").classList.add("hidden");   // モデル無し完了はこのフローの目的外 (調整にモデルが要る)
}
/* 済みモデル一覧が空のとき「どこを探したか」を出す (純粋関数)。
   サービスと端末で FREETOKEN_DATA_DIR / HF_HOME が違うと置き場がズレて
   「モデルがあるのに見つからない」になる (2026-11-18 報告) — 探索先が
   見えればズレに気づける。launcher は起動時に ~/.bashrc 等からこれらを
   補完するが、変更後は再起動が要る。 */
function mdDirsNote(hm) {
  const dirs = [];
  if (hm && hm.cache_dir) dirs.push(String(hm.cache_dir));
  for (const d of (hm && hm.model_dirs) || [])
    if (d && !dirs.includes(String(d))) dirs.push(String(d));
  return dirs.length ? "探索先: " + dirs.join(" ・ ") : "";
}
async function renderModel() {
  mdForceLocal();
  if (W.backend === "strata") { await renderModelStrata(); return; }
  if (W.backend === "maya") { await renderModelMaya(); return; }
  setMdModeLabels(W.backend);
  const sp = spec();
  const ms = (sp && sp.supported_models) || [];
  W.mdList = ms;                                    // クリック時に include (取得ファイル) を引く
  let hm = null;
  try {
    hm = await api("/api/hf-models");
    /* 選択中バックエンドが読める形のモデルだけに出す
       (basalt = .basalt pack / llama.cpp = gguf / 他は汎用重みディレクトリ)。
       has_weights は .basalt を含まない (API 側で basalt 専用 pack と分離済み) なので、
       basalt pack だけが中身の repo は FreeToken 等の一覧には出ない */
    const shape = W.backend === "basalt" ? "basalt"
      : (W.backend === "llamacpp" ? "gguf"
        : (W.backend === "llm-server" ? "gguf+basalt" : ""));
    mdLocal = (hm.models || []).filter(m => m.repo_id && (
      shape === "basalt" ? (m.basalt || []).length
      : shape === "gguf" ? ((m.gguf || []).length || m.has_weights)
      : shape === "gguf+basalt" ? ((m.gguf || []).length || (m.basalt || []).length)
      : m.has_weights));
  } catch { mdLocal = []; }
  /* GGUF / .basalt をファイルで読むバックエンド (FreeToken 系 / llama.cpp / llm-server) はファイル単位に展開:
     repo DIR をそのまま --model-path / --model に渡すと起動が落ちる。
     量子化が複数あればユーザーが選ぶ (value は snapshot パス = 一意) */
  if (W.backend === "freetoken" || W.backend === "freetoken-fork"
      || W.backend === "llamacpp" || W.backend === "llm-server")
    mdLocal = mdLocal.flatMap(m => {
      /* drafter sidecar (dspark-* / mtp-*) は単体では起動できない companions なので
         モデル択に出さない (本文量子化の選択と混同するため) */
      const files = (m.gguf || [])
        .filter(g => !/^(dspark|mtp)-/i.test(String(g.name).split("/").pop()))
        .map(g => ({ ...m, snapshot: `${m.snapshot}/${g.name}`,
          ggufFile: g.name + (g.parts > 1 ? ` (分割 ${g.parts} ファイル)` : "") }));
      const packs = W.backend === "llm-server"
        ? (m.basalt || []).filter(g => llmServerBasaltOk(m, g)).map(g => ({ ...m, snapshot: `${m.snapshot}/${g.name}`, basaltFile: g.name }))
        : [];
      if (W.backend === "llm-server") return [...files, ...packs];
      // safetensors 等 DIR 正体の重みもあれば DIR 指定を残す (NVFP4 + GGUF 併存 repo)
      const dirOk = m.dir_weights || (!(m.gguf || []).length && m.has_weights);
      return dirOk ? [...files, m] : (files.length ? files : [m]);
    });
  /* ダウンロード択の一覧: 取得済みは選択不可 (グレー) — 済みモデルは
     「ダウンロード済みのモデルを使う」側で選ぶ (再ダウンロードの誤起動防止) */
  const haveRepo = r => mdLocal.some(x => x.repo_id === r);
  const firstAvail = ms.findIndex(m => !haveRepo(m.repo_id));
  $("#md-sel").innerHTML = ms.length
    ? ms.map((m, i) => {
        const got = haveRepo(m.repo_id);
        return `<option value="${esc(m.repo_id)}"${i === (firstAvail >= 0 ? firstAvail : 0) ? " selected" : ""}${got ? " disabled" : ""}>`
          + `${esc(m.repo_id)}${m.name ? " — " + esc(m.name) : ""}${got ? " — ダウンロード済み" : ""}</option>`;
      }).join("")
    : '<option value="">このバックエンドに対応モデル一覧がありません</option>';
  $("#md-local").innerHTML = mdLocal.length
    ? mdLocal.map((m, i) => `<option value="${esc(m.snapshot)}"${i === 0 ? " selected" : ""}>`
        + `${esc(m.repo_id)}`
        + (m.ggufFile ? ` · ${esc(m.ggufFile)}` : "")
        + (m.basaltFile ? ` · ${esc(m.basaltFile)}` : "")
        + (W.backend === "basalt" && (m.basalt || []).length ? ` · ${esc(m.basalt[0].name)}` : "")
        + `${m.source === "data" && !m.ggufFile ? " — 導入済みモデルフォルダ" : ""}</option>`).join("")
    : '<option value="">このバックエンドで使えるダウンロード済みモデルが見つかりません</option>';
  /* 済みモデルが 0 件ならその選択を不可にしてダウンロード択に寄せる
     (profile モードはダウンロード択が無いので切り替えない — 開始ボタンだけ無効) */
  const localR = $$("#md-modes input").find(i => i.value === "local");
  localR.disabled = !mdLocal.length;
  $$("#md-modes .opt").forEach(o => { if (o.contains(localR)) o.style.opacity = mdLocal.length ? "" : ".45"; });
  if (localR.disabled && mdMode() === "local" && !profileFlow()) {
    $$("#md-modes input").find(i => i.value === "dl").checked = true;
  }
  $("#md-err").classList.add("hidden");
  $("#md-sub").textContent = profileFlow()
    ? "この PC にダウンロード済みのモデルから選んでください。新しいダウンロードは行いません。"
    : (ms.length
      ? "ダウンロードするか、この PC にあるモデルを使うかを選んでください。"
      : "対応モデル一覧がありません。repo id を直接入力するか、ダウンロード済みのモデルを使ってください。");
  const dirsNote = mdLocal.length ? "" : mdDirsNote(hm);
  setInfo("#md-info", (profileFlow()
    ? "この PC にあるモデルだけを表示します。新しいダウンロードは行いません。"
    : "モデルをダウンロードするか、この PC にあるモデルを使うかを選べます。ダウンロード済みのモデルは再取得しません。")
    + (dirsNote ? "\n" + dirsNote : ""));
  mdSync();
  mdFetchRepoFiles($("#md-repo").value.trim() || $("#md-sel").value);
  if (profileFlow() && !mdLocal.length)
    $("#md-dest").textContent = "ダウンロード済みのモデルが見つかりません。先に通常のセットアップでモデルをダウンロードしてください。"
      + (dirsNote ? " " + dirsNote : "");
}
$$("#md-modes input").forEach(i => i.addEventListener("change", mdSync));
$("#md-sel").addEventListener("change", () => { mdSync(); mdRepoChanged(); });
$("#md-local").addEventListener("change", mdSync);
$("#md-repo").addEventListener("input", () => { mdSync(); mdRepoChanged(); });
$("#md-gguf").addEventListener("change", mdSync);
/* Strata 面板の選択変更 */
$("#md-family").addEventListener("change", () => {
  W.mdStFam = $("#md-family").value; W.mdStModel = ""; mdStFillSizes(); mdStFillCtx(); mdSync(); });
$("#md-size").addEventListener("change", () => { W.mdStModel = $("#md-size").value; mdStFillSizes(); mdStFillCtx(); mdSync(); });
$("#md-ctx").addEventListener("change", () => { W.mdStCtx = parseInt($("#md-ctx").value, 10); mdStHint(); mdSync(); });
$("#md-vision").addEventListener("change", () => {
  $("#md-vision-opt").classList.toggle("sel", $("#md-vision").checked); mdSync(); });
$("#md-strata-exist").addEventListener("change", mdSync);
async function renderModelStrata() { await renderModelTable("strata"); }
async function renderModelMaya() { await renderModelTable("maya"); }
/* Strata / Maya 共通の ② 描画: 家系 → サイズ (量子化) → コンテキスト → ビョン。
   表の単一の源は submodule (API 経由)。JSON 名は内部だけで UI にはモデル名を出す。 */
async function renderModelTable(backend) {
  mdForceLocal();
  setMdModeLabels(backend);
  $("#md-vision-t2").textContent = backend === "maya"
    ? "この PC に合う画像の処理方式を Maya が自動で選びます"
    : "この PC に合う画像の処理方式を Strata が自動で選びます";
  setInfo("#md-vision-info", backend === "maya"
    ? "ON のままなら Maya がこの PC に合う画像の処理方式を選びます。エンジン内蔵か別エンコーダかは自動で決まります。オフにすると画像リクエストは使えません"
    : "ON のままなら Strata がこの PC に合う画像の処理方式を選びます。VRAM に応じて GPU/CPU エンコーダを使い分けます。オフにすると画像リクエストは使えません");
  // 再入時は表も設定済み一覧も最新の取り直し (サーバー側に 60s キャッシュ)
  if (backend === "maya") W.mdMaya = null; else W.mdStrata = null;
  const st = await (backend === "maya" ? loadMaya() : loadStrata());
  const isMaya = backend === "maya";
  const fams = st.families || {};
  const famIds = Object.keys(fams).filter(f => Object.keys((fams[f] || {}).models || {}).length);
  const defFam = isMaya ? "glm" : "qwen";
  if (!famIds.includes(W.mdStFam)) W.mdStFam = famIds.includes(defFam) ? defFam : (famIds[0] || "");
  $("#md-family").innerHTML = famIds.map(f => `<option value="${esc(f)}"${f === W.mdStFam ? " selected" : ""}>`
    + `${esc(fams[f].title || f)}</option>`).join("")
    || `<option value="">${isMaya ? "Maya" : "Strata"} のモデル一覧が読めません</option>`;
  mdStFillSizes(); mdStFillCtx();
  /* ダウンロード済み一覧: 表から作る (モデル名 + サイズ + GB)。JSON 名は内部では
     使うが UI には出さない — 「そのモデルが在る」だけがユーザーの情報。
     有無は「重みがディスクに揃っているか」(表の have) で決める — config JSON の
     有無 / quant_key で決めない (共有 config の quant_key が最後の設定を指すと
     他の量子化の重みが在っても一覧から消える。2026-11-16 実害)。
     config が無い量子化は選択後に純正セットアップが config だけ作る (DL なし) */
  const dl = [];
  for (const fid of famIds) {
    const f = fams[fid];
    for (const [m, d] of Object.entries(f.models || {})) {
      if (mdStFullIn(f, m)) dl.push({ key: fid + "/" + m, fam: fid, model: m,
                                      label: (d.label || m),
                                      gb: (d.have || {}).gb });
    }
  }
  st.downloaded = dl;
  /* 選択肢は「量子化キー + 実サイズ」を先頭に — 家族名が長く先頭を占めると
     末尾だけ違うモデル (Mix-128G / Mix-256G) が見分けられない (2026-11-16 報告) */
  $("#md-strata-exist").innerHTML = dl.map((x, i) => `<option value="${esc(x.key)}"${i === 0 ? " selected" : ""}>`
    + `${esc(x.model + " · " + (x.gb || "?") + " GB — " + x.label)}</option>`).join("")
    || (profileFlow()
      ? '<option value="">ダウンロード済みのモデルがありません — 先に通常のセットアップでダウンロードしてください</option>'
      : '<option value="">ダウンロード済みのモデルがありません</option>');
  const localR = $$("#md-modes input").find(i => i.value === "local");
  localR.disabled = !dl.length;
  $$("#md-modes .opt").forEach(o => { if (o.contains(localR)) o.style.opacity = dl.length ? "" : ".45"; });
  if (localR.disabled && mdMode() === "local" && !profileFlow()) {
    $$("#md-modes input").find(i => i.value === "dl").checked = true;
  }
  $("#md-err").classList.add("hidden");
  $("#md-sub").textContent = profileFlow()
    ? "この PC にダウンロード済みのモデルから選んでください。"
    : "系統・サイズ・コンテキスト長を選んでください。";
  setInfo("#md-info", profileFlow()
    ? "重み検証済みのモデルから選びます。コンテキスト長は次の稼働設定で選びます。起動設定が無い場合は公式セットアップが設定だけ作成します。再ダウンロードはありません。"
    : (isMaya
      ? "系統は GLM-5.3-Flash / GLM-5.3 (744B) / DeepSeek / MiniMax / Qwen / Hy4-Flash から選びます。Maya 本体のセットアップ手順がこのまま走り、エンジンビルド・ダウンロード・起動設定の作成まで完了します。ダウンロード済みのモデルは「ダウンロード済みのモデルを使う」から再取得なしで選べます。"
      : "Strata 本体のセットアップ手順がこのまま走り、ダウンロードから起動設定の作成まで完了します。ダウンロード済みのモデルは「ダウンロード済みのモデルを使う」から再取得なしで選べます。"));
  mdSync();
}
function mdStFullIn(f, m) {
  const h = ((f || {}).models || {})[m] || {};
  const hv = h.have || {};
  return !!(hv.files && hv.found >= hv.files);
}
/* 純正命名作法の config 名: Strata = strata-<tag+model>.json / Maya = 表の config
   (maya-<quant>.json / maya-ds4.json / maya-mm3.json / maya-cyber-frost.json ...) */
function mdCfgKey(f, m) {
  return W.backend === "maya"
    ? String(((f.models || {})[m] || {}).config || `maya-${m.toLowerCase()}.json`)
    : "strata-" + String((f.tag || "") + m).toLowerCase() + ".json";
}
/* 設定先行フローの ② 確定: 選択を W に控えて ③ へ。ジョブの POST は ④ の後
   (startModelJob) — DL / セットアップの前に設定をまとめて終える */
function mdCaptureTable() {
  const st = mdT();
  if (!st.available || !st.venv_ready || !W.mdStFam || !W.mdStModel) return false;
  /* vision ON = フラグを渡さない = 純正のマシン既定。OFF = 明示の "no" (Strata) /
     "off" (Maya --no-vision)。Strata own-path 系は VRAM が 24GB 未満なら CPU
     エンコーダ、以上で GPU エンコーダ (2026-11-09: 24.4GB 未満のこの PCで
     --vision gpu を送るのは推奨外) */
  const off = W.backend === "maya" ? "off" : "no";
  const vision = ($("#md-vision-opt").style.display === "none") ? ""
               : ($("#md-vision").checked ? "" : off);
  W.tableReq = { family: W.mdStFam, model: W.mdStModel,
                 context: parseInt($("#md-ctx").value, 10) || (W.backend === "maya" ? 32768 : 131072),
                 vision };
  W.tableCtxPick = false;   // コンテキストは ② の面板で選択済み — ③ では聞かない
  W.dlReq = null;
  return true;
}
function mdEnterSettings() {
  W.preJob = true; W.modelSkipped = false;
  W.pendingUpdates = null; W.setupGpus = ""; W.setupParallel = 0;
  renderConfig(); go("s-config");
}
/* Strata / Maya の「ダウンロード済みのモデルを使う」: config が在って重み ok なら
   即時採用 (ジョブなし = 待ち時間なしなので従来の ③ 順序)。重みが在るのに config が
   無い (削除/別経路) ときは純正セットアップジョブで検証・config 作成だけ走らせる
   (ダウンロードは起きない) — こちらは設定先行フローに乗せる */
async function mdAdoptLocalTable() {
  const st = mdT();
  const x = (st.downloaded || []).find(v => v.key === $("#md-strata-exist").value);
  if (!x) return;
  const f = (st.families || {})[x.fam] || {};
  const key = mdCfgKey(f, x.model);
  /* Maya の DS4 / MM3 は量子化が違っても config 名を共有する — installer 記録の
     量子化キー (quant_key) でも突き合わせ、別量子化の config を掴まない */
  const c = (st.configs || []).find(y => y.name === key && (y.weights || {}).ok === true
    && (!y.quant_key || y.quant_key === x.model));
  if (c) {
    W.kind = "install";
    W.job = { id: "", kind: "install", phase: "model", status: "done", backend: W.backend,
              repo_id: "", config_name: c.name, model: x.fam + "/" + x.model,
              result: { config: c.file, parallel: c.parallel || null } };
    W.preJob = false; W.modelSkipped = false;
    W.tableCtxPick = false;   // 既存 config の値を ③ がプリフィルする (ジョブなし)
    W.cfgProfId = null; W.cfgProfNew = false;
    W.summary.push({ ok: true, t: `ダウンロード済みの ${x.label} を使用します` });
    renderConfig(); go("s-config");
    return;
  }
  /* config が無い (削除 / 別経路 / 共有 config の quant_key が別の量子化) ときは
     純正セットアップジョブで検証・config 作成だけ走らせる (重みが在るので
     ダウンロードは起きない)。profile モードも同じ — 一覧は重み基準なので
     「config が無い = 選べない」にはしない (2026-11-16 実害の修正)。
     コンテキストはこの経路ではまだ選んでいない — 推奨を既定として ③ で聞く
     (tableCtxPick)。profile モードは ② が済みモデル一覧だけなので、ここで
     聞かないとコンテキスト長を選ぶ画面がどこにも無くなる (2026-11-17 報告) */
  const d = (f.models || {})[x.model] || {};
  W.tableReq = { family: x.fam, model: x.model,
                 context: d.rec_context || (W.backend === "maya" ? 32768 : 131072), vision: "" };
  W.tableCtxPick = true;
  W.dlReq = null;
  mdEnterSettings();
}
$("#md-start").addEventListener("click", async () => {
  $("#md-err").classList.add("hidden");
  if (mdMode() === "local") {
    if (mdTableBackend()) { await mdAdoptLocalTable(); return; }
    /* 済みモデルは「完了済みのダウンロードジョブ」に化かして後続 (稼働設定の
       プロファイル名 / model_path 解決) をそのまま通す。待ち時間が無いので
       設定は従来どおりジョブ後 (③) に聞く */
    const m = mdLocal.find(x => x.snapshot === $("#md-local").value);
    if (!m) return;
    /* GGUF はファイル単位に展開済み (ggufFile 持ち = snapshot がファイルパス)。
       名前は選択ファイルそのものから。DIR 正体 (safetensors 等) はテキスト本体が
       一意のときのみファイル単位にする (dspark-* / mtp-* sidecar は除外) */
    const bs = ggufTextBases(m.gguf);
    const gguf = m.ggufFile ? ggufBase(m.snapshot) : (bs.length === 1 ? bs[0] : "");
    const modelLabel = gguf || (m.basaltFile ? String(m.basaltFile).replace(/\.basalt$/i, "") : "");
    W.kind = "download";
    W.job = { id: "", kind: "download", status: "done", backend: W.backend,
              repo_id: m.repo_id, gguf: modelLabel,
              result: { path: m.snapshot }, local_dir: m.snapshot };
    W.preJob = false; W.modelSkipped = false;
    W.cfgProfId = null; W.cfgProfNew = false;
    W.summary.push({ ok: true, t: `ダウンロード済みのモデル ${m.repo_id} を使用します` });
    renderConfig(); go("s-config");
    return;
  }
  /* ダウンロード択: 設定 (③④) を先に集めてからジョブを開始する */
  if (mdTableBackend()) {
    if (!mdCaptureTable()) return;
  } else {
    const repo = $("#md-repo").value.trim() || $("#md-sel").value;
    if (!repo) return;
    /* 一覧から選んだモデルは既定ファイル (pack 1 個) だけ取得する。repo 全体 (1 TB) を
       落とさないための allow_patterns。repo id を手入力したときは指定なし = 全体。
       GGUF repo は選択した量子化 (+ mmproj) だけ — 全量子化入りで巨大なので */
    const entry = (W.mdList || []).find(m => m.repo_id === repo) || null;
    let pats = (entry && entry.include) || [];
    let gguf = "";
    if (mdRepoFiles && mdRepoFiles.repo_id === repo && (mdRepoFiles.groups || []).length) {
      const g = mdRepoFiles.groups[parseInt($("#md-gguf").value, 10) || 0];
      pats = [...g.paths];
      gguf = ggufBase(g.name);            // プロファイル名既定 = 選択ファイル単位
      if ($("#md-gguf-mmproj").checked && (mdRepoFiles.mmproj || []).length)
        pats.push(mdRepoFiles.mmproj[0].path);   // 優先順 (BF16 > F32 > F16) の先頭 1 つ
    }
    const sp = spec();
    W.dlReq = { repo_id: repo, revision: "", backend: (sp && sp.model_data) ? sp.id : "",
                allow_patterns: pats, gguf,
                max_kbps: parseInt($("#md-speed").value, 10) || 0 };
    W.tableReq = null;
    W.tableCtxPick = false;
  }
  mdEnterSettings();
});
/* 「あとでする」: モデルなしで設定だけ完了する (プロファイルのモデルは後で編集) */
$("#md-later").addEventListener("click", () => {
  W.modelSkipped = true; W.preJob = true;
  W.dlReq = null; W.tableReq = null;
  W.tableCtxPick = false;
  W.pendingUpdates = null; W.setupGpus = ""; W.setupParallel = 0;
});
function renderDownload() {
  const r = W.job || {};
  const pr = r.progress || {};
  const t = Date.now() / 1000;
  const done = pr.done || 0;
  /* 速度はポーリング差分からクライアント側で移動平均 (サーバーの瞬時値はバースト転送で乱高下する) */
  if (W.tLast && t - W.tLast > 0.5) {
    if (done >= W.dLast) {
      const v = (done - W.dLast) / (t - W.tLast);
      W.ema = W.ema == null ? v : W.ema * 0.55 + v * 0.45;
    } else {
      W.ema = null;  // ジョブ再実行でカウンタが戻ったら買い直し
    }
  }
  if (done > W.dLast) W.growT = t;
  W.tLast = t; W.dLast = done;
  const running = r.status === "running" || r.status === "queued";
  const bad = r.status === "failed" || r.status === "cancelled" || r.status === "lost";
  $("#dl-title").textContent = r.status === "done" ? "ダウンロードが完了しました"
    : (running || !STEP_NAMES[r.status]) ? "ダウンロード中…" : STEP_NAMES[r.status];
  $("#dl-sub").textContent = r.repo_id || "";
  const pct = pr.file_total ? Math.min(100, 100 * done / pr.file_total) : 0;
  $("#dl-bar").style.width = pct.toFixed(1) + "%";
  let note = `ダウンロード済み ${bytes(done)}${pr.file_total ? ` / 全体 ${bytes(pr.file_total)}` : ""}`;
  if (running && W.ema != null && W.ema > 0) {
    note += ` · ${bytes(W.ema)}/s`;
    if (pr.file_total > done && W.ema > 4096) {
      const eta = (pr.file_total - done) / W.ema;
      note += ` · 残り約 ${eta >= 60 ? Math.ceil(eta / 60) + " 分" : Math.max(1, Math.round(eta)) + " 秒"}`;
    }
  }
  const f = pr.file || "";
  if (f && f !== "Downloading bytes" && !/^(Reconstructing|Downloading bucket)/.test(f)) note += ` · ${f}`;
  $("#dl-note").textContent = note;
  /* 停滞検知: 3分以上バイトが増えていない場合は正直に警告する */
  const err = $("#dl-err");
  if (running && W.growT && t - W.growT > 180) {
    err.textContent = "3 分以上ダウンロードが進んでいません。接続が停滞している可能性があります。"
      + "「中断」してからもう一度ダウンロードすると、続きから再開できます。";
    err.classList.remove("hidden");
  } else if (!bad) err.classList.add("hidden");
  const dlTxt = W.logText || "(ログ待ち…)";
  if ($("#dl-log").textContent !== dlTxt) $("#dl-log").textContent = dlTxt;   // 選択中のログを毎ポーリング書き換えない
  const canceling = running && !!W.cancelAt;
  const cbtn = $("#dl-cancel");
  cbtn.style.display = running ? "" : "none";
  cbtn.disabled = canceling;
  cbtn.textContent = canceling ? "停止中…" : "中断";
  /* 中断要求から 8 秒経っても process が死なない場合は強制停止 (SIGKILL) を出せるようにする */
  const force = canceling && (Date.now() - W.cancelAt > 8000);
  $("#dl-force").classList.toggle("hidden", !force);
  $("#dl-retry").hidden = !bad;
  $("#dl-next").classList.toggle("hidden", r.status !== "done");
}
/* 中断するジョブ ID を解決する。W.job は「ダウンロード済みモデルを採用した」
   仮ジョブ (id が空) のことがあり、そのまま URL にすると /api/installs//cancel
   になり FastAPI の素の 404 "Not Found" が返って「中断できない」に見える。
   実行中ジョブはダッシュボード側の S.ins にも載っているのでそこから拾う。 */
function dlCancelId() {
  const id = (W.job || {}).id;
  if (id) return String(id);
  const jobs = (window.S && S.ins && S.ins.jobs) || [];
  const live = jobs.find(r => r.kind === "download" && (r.status === "running" || r.status === "queued"));
  return (live && live.id) || (window.S && S.ins && S.ins.active) || "";
}
$("#dl-cancel").addEventListener("click", async () => {
  if (!W.job || W.cancelAt) return;
  const id = dlCancelId();
  if (!id) { alert("中断できるダウンロードが見つかりません。画面を更新してください。"); return; }
  if (!confirm("ダウンロードを中断しますか？\n転送プロセスを停止し、途中のファイルを削除するかどうかの確認に進みます。")) return;
  try {
    await api(`/api/installs/${encodeURIComponent(id)}/cancel`, { method: "POST" });
    W.job.id = id;                    // 次以降のポーリング / 強制停止で同じ ID を使う
    W.cancelAt = Date.now();
  } catch (e) { alert("中断できませんでした: " + e.message); }
});
$("#dl-force").addEventListener("click", async () => {
  if (!W.job) return;
  const id = dlCancelId();
  if (!id) { alert("中断できるダウンロードが見つかりません。画面を更新してください。"); return; }
  if (!confirm("ダウンロードが停止しません。強制停止しますか？\n転送中のデータは途中で止まります。破損ファイルは次の削除画面で削除できます。")) return;
  $("#dl-force").disabled = true;
  $("#dl-force").textContent = "強制停止中…";
  try { await api(`/api/installs/${encodeURIComponent(id)}/cancel?force=true`, { method: "POST" }); }
  catch (e) { alert("強制停止できませんでした: " + e.message); }
  $("#dl-force").disabled = false;
  $("#dl-force").textContent = "強制停止";
});

/* ------------------------------------------------- 2b: 中断残骸の掃除
   ダウンロードを中断すると、受信途中のファイルが保存先に残る。
   GET /api/installs/{id}/partial で存在・サイズを見て、DELETE で削除する。
   既存モデルへの上書きダウンロードだった場合は .incomplete のOnly削除。 */
let clInfo = null;
async function renderCleanup() {
  const id = (W.job || {}).id || "";
  clInfo = null;
  $("#cl-err").classList.add("hidden");
  $("#cl-box").classList.add("hidden");
  $("#cl-none").classList.add("hidden");
  $("#cl-del").disabled = false; $("#cl-del").textContent = "削除する";
  $("#cl-keep").disabled = false; $("#cl-keep").textContent = "残す";
  $("#cl-sub").textContent = "中断でダウンロード途中のデータが保存先に残っています。"
    + "同じモデルを再ダウンロードする場合は、削除しておくとディスク容量を節約できます。";
  const delBtn = $("#cl-del");
  delBtn.onclick = clDelete;
  $("#cl-keep").onclick = () => { renderModel(); go("s-model"); };
  if (!id) { $("#cl-none").classList.remove("hidden"); return; }
  try {
    clInfo = await api(`/api/installs/${id}/partial`);
  } catch { clInfo = null; }
  if (!clInfo || !clInfo.exists || !clInfo.bytes) {
    $("#cl-none").textContent = "削除対象は見つかりませんでした。そのままで問題ありません。";
    $("#cl-none").classList.remove("hidden");
    $("#cl-del").classList.add("hidden");
    $("#cl-keep").textContent = "モデル選びに戻る";
    return;
  }
  $("#cl-del").classList.remove("hidden");
  $("#cl-box").innerHTML =
      `<div class="row-item"><span class="k">場所</span>`
    + `<span class="v"><span class="mono">${esc(clInfo.path)}</span></span></div>`
    + `<div class="row-item"><span class="k">サイズ</span>`
    + `<span class="v">${bytes(clInfo.bytes)} — ${clInfo.files} ファイル${clInfo.partials ? ` · 未完 ${clInfo.partials} 件` : ""}</span></div>`
    + (clInfo.pre_existing ? `<div class="row-item"><span class="k">注意</span>`
        + `<span class="v">既存のモデルがある場所です。削除されるのは未完のファイルだけです。</span></div>` : "");
  $("#cl-box").classList.remove("hidden");
}
async function clDelete() {
  const id = (W.job || {}).id || "";
  if (!id || !clInfo || !clInfo.exists) { renderModel(); go("s-model"); return; }
  if (!confirm("ダウンロード途中のファイルを削除しますか?\nこの操作は取り消せません。")) return;
  const b = $("#cl-del");
  b.disabled = true; b.textContent = "削除中…";
  try {
    const r = await api(`/api/installs/${id}/partial`, { method: "DELETE" });
    $("#cl-sub").textContent = (r.partial_only ? "未完のファイルのみ削除しました。"
      : (r.bytes ? bytes(r.bytes) : "0 B") + " を削除しました。") + "モデル選びに戻ります。";
    $("#cl-box").classList.add("hidden");
    $("#cl-del").classList.add("hidden");
    $("#cl-keep").textContent = "モデル選びに戻る";
    $("#cl-keep").disabled = false;
  } catch (e) {
    $("#cl-err").textContent = "削除できませんでした: " + e.message;
    $("#cl-err").classList.remove("hidden");
    b.disabled = false; b.textContent = "削除する";
  }
}

/* ------------------------------------------------- 3b: 稼働設定 (調整の前) */
/* キャリブレーションは コンテキスト長 / KV形式 / 並列数 を前提に計測するため、
   調整の前にこの 3 値をプロファイルへ保存する。起動 JSON 主体のバックエンド
   (regen) は保存後に再生成しないと調整が古い argv で走る。 */
/* 選択肢は「数値と単位」だけを書き、説明文は入力欄に埋め込まない
   (見出し下の 1 行 sec.hint に集約する)。行は [値, 表示, 既定タグ] の 3 つ組。
   「推奨」は固定値を焼かない — この PC の GPU/RAM と選択中の並列数などから
   cfRecommend() が描画時に計算してタグを付ける (検出できない環境では出さない)。 */
const CF_TOK = v => { const n = Math.round(Number(v));
  if (!Number.isFinite(n)) return String(v);
  if (n >= 1048576 && n % 1048576 === 0) return `${Math.round(n / 1048576)}M`;
  return (n >= 1024 && n % 1024 === 0) ? `${Math.round(n / 1024)}K` : n.toLocaleString(); };
const CF_NUM = v => { const n = parseInt(v, 10); return Number.isFinite(n) ? String(n) : String(v); };
const CF_CTX = [["32768", "32K", ""], ["131072", "128K", ""], ["262144", "256K", ""],
                ["524288", "512K", ""], ["1048576", "1M", ""]];
const CF_KV = [["fp8", "fp8", ""], ["bf16", "bf16", ""], ["auto", "auto", ""]];
/* FreeToken (fork) の --kv-cache-dtype: fp8 (静的スケール) / int8 (per-token-head、Strata 相当)
   はどちらも TP 可。auto / fp8_per_token_head (TP1 + bf16 専用)。bf16 は無い。 */
const CF_KV_FT = [["fp8", "fp8", ""], ["int8", "int8", ""], ["auto", "auto", ""],
                  ["fp8_per_token_head", "fp8/head", ""]];
/* FreeToken (fork) のエキスパート配置 (--moe-strategy): offload = RAM オフロード +
   GPU スロットキャッシュ / fused = 全量 VRAM 常駐 / auto = エンジンが GPU で判定。
   cpu / hybrid は上級ノブなのでウィザードには出さない (プロファイル編集で選択可)。 */
const CF_MOE_FT = [["auto", "auto", "既定"], ["offload", "offload", ""], ["fused", "VRAM常駐", ""]];
/* PLE 配置 (--ple-backend): disk = 必要時にチェックポイントから読む (エンジン既定) /
   pinned = ピン留めホスト RAM に一括ロード / gpu = VRAM 常駐 (fork 独自)。 */
const CF_PLE_FT = [["disk", "disk", "既定"], ["pinned", "RAM", ""], ["gpu", "VRAM", ""]];
/* basalt の PLE 配置 (--ple-io): direct = pack を 4 KiB ランダム読みで行単位に読む
   (エンジン既定・RAM 不要) / ram = 起動時に表ごと RAM へ取り込み行取得を RAM 読み速さにする。
   FreeToken の --ple-backend (disk/pinned/gpu) とは別フラグで、VRAM 常駐は無い。
   "" = 上流既定に任せる (JSON に書かない)。 */
const CF_PLE_BS = [["", "SSD から読む (エンジン既定)", "既定"], ["ram", "RAM に取り込む", "推奨"]];
const CF_PAR = [["1", "1", ""], ["2", "2", ""], ["4", "4", ""], ["8", "8", ""]];
/* basalt v0.7.0 の --max-running は 1..64 (RUNNING_MAX)。CF_PAR (1-8) は他バックエンド
   共有なので触らず、basalt の par 質問だけこちらの 1-64 を使う。 */
const CF_PAR64 = [["1", "1", ""], ["2", "2", ""], ["4", "4", ""], ["8", "8", ""],
                  ["16", "16", ""], ["32", "32", ""], ["64", "64", ""]];
const CF_TP = [["1", "1", ""], ["2", "2", ""], ["4", "4", ""], ["8", "8", ""]];
/* 最大出力トークン (max_tokens 省略時の生成上限)。コード生成は1応答が長くなりやすいので
   32K を推奨 (エンジン既定と同じ。ファイル丸ごとの生成にも十分で、KV予約的にも並列を落とさない)。
   これは環境に依存しない workload 推奨 — cfRecommend() が選択 ctx を超えない範囲で適用する。 */
const CF_OUT = [["8192", "8K", ""], ["16384", "16K", ""], ["32768", "32K", ""],
                ["65536", "64K", ""], ["131072", "128K", ""]];
/* 質問の固定順 (FreeToken 基準)。描画/補足/保存の 3 ループはリテラルのまま、
   推奨計算などの追加ループはこちらを使う。 */
const CF_ORDER = ["ctx","out","kv","moe","ple","kern","tp","par","vis"];

/* ---------------------------------------------------------------- 環境適応の推奨 (純粋関数)
   色々な環境で使うため、「推奨」はコードに焼いた固定値ではなく、この PC の
   GPU VRAM / compute capability・CPU RAM・選択中のコンテキスト/KV/GPU分割/並列数
   から計算する目安。GPU が検出できない環境 (非 NVIDIA 等) では環境ベースの推奨を一切出さない。
   以下の 3 関数は DOM / W に依存しない純粋関数 (node で単体テストできる)。 */

/* /api/system スナップショット → 推奨の入力。GPU が無ければ null (= 環境ベースの推奨なし)。
   VRAM 降順に並べる (TP の「先頭 n 枚」が大きいカード側になるように)。 */
function hwFromSystem(sys) {
  const gpus = (((sys || {}).gpus) || [])
    .filter(g => Number(g.mem_total_mib) > 0)
    .map(g => ({ index: String(g.index), name: String(g.name || "GPU"),
                 vramGiB: Number(g.mem_total_mib) / 1024,
                 cc: Number(g.compute_cap) > 0 ? Number(g.compute_cap) : 0 }))
    .sort((a, b) => b.vramGiB - a.vramGiB);
  if (!gpus.length) return null;
  const total = ((((sys || {}).host) || {}).memory || {}).total;
  return { gpus, ramGiB: Number(total) > 0 ? Number(total) / 2 ** 30 : null };
}

/* KV 1 トークンあたりのバイト数の保守的な目安。基準は Qwen3-30B-A3B クラス MoE
   (48 layers × 4 KV heads × 128 dim × 2 (K+V) = 96 KiB/token bf16、fp8/int8 は半減)。
   dense な小型モデルには過大見積もり = 推奨は常に安全側に倒れる (実測は調整⑤の仕事)。
   model は ftModelInfo の結果 (家系が判明しているときの実コスト目安)。 */
function cfKvBytes(kv, model) {
  /* ERNIE 5.5: KV は bf16 固定。全履歴 DSA latent/index slab が 6 層 × (576+128) × 2B
     ≒ 8.4 KB/token、これに HCA の window / 圧縮 KV / compress-state ring (既定 swa 比 0.2)
     が乗って合計 ≒ 48 KB/token (エンジン cost model ernie55_cache_per_page 相当)。 */
  if (model && model.ernie) return 48 * 1024;
  const k = String(kv || "").toLowerCase();
  if (k === "fp8" || k === "int8" || k === "fp8_per_token_head") return 48 * 1024;
  if (k === "q4_0" || k === "nvfp4" || k === "fp4") return 24 * 1024;
  if (k === "k8v4") return 36 * 1024;
  if (k === "k8v5") return 44 * 1024;
  return 96 * 1024;   // bf16 / fp16 / auto / 不明 = 非圧縮 (保守的)
}

/* GGUF ファイルパス → プロファイル名既定 (basename から .gguf / .gguf_file と
   分割サフィックス (-00001-of-0000N) を除く)。GGUF repo は全量子化が 1 repo に
   まとまるので、名前は repo 単位でなくファイル単位にする。非 GGUF は ""。 */
function ggufBase(fname) {
  const s = String(fname || "");
  if (!/\.gguf(_file)?$/i.test(s)) return "";
  return s.split("/").pop().replace(/\.gguf(_file)?$/i, "").replace(/-\d{5}-of-\d{5}$/, "");
}

/* GGUF 一覧 → テキスト本体の basename 候補 (dedup)。drafter sidecar (dspark-* / mtp-*)
   はテキスト量子化ではないので除外。済みスナップショットのファイル単位命名に使う。 */
function ggufTextBases(ggufList) {
  return [...new Set((ggufList || [])
    .filter(f => !/^(dspark|mtp)-/i.test(String(f.name).split("/").pop()))
    .map(f => ggufBase(f.name)).filter(Boolean))];
}

/* freetoken-fork の選択モデル家系 (docs/models.md 表 = mdList が正)。
   PLE は Qwen4 家系 (Qwen3.8-Flash-Next = qwen4_exp・Qwen4-35B-A3B = qwen4_moe) が搭載 —
   ただしテーブルサイズが違う (Flash-Next 約48GiB / Qwen4-35B-A3B 約19GiB) ので pleGiB で出力量を変える。
   Inkling-2-Mini は K/V が L2・RMS 正規化済みで int8 KV が fp8 より高精度 /
   ERNIE-5.5 は KV が bf16 固定・TP1 専用・投機デコード非対応。
   known=false (表に無い手入力 repo 等) のときは質問を絞らない (保守側 — PLE 搭載かも知れない)。 */
function ftModelInfo(dlReq, job, mdList, modelPath, localList) {
  let repo = String((dlReq || {}).repo_id || (job || {}).repo_id || "");
  if (!repo && modelPath) {
    const hit = (localList || []).find(m => m.snapshot && String(modelPath).startsWith(String(m.snapshot)));
    if (hit) repo = String(hit.repo_id || "");
  }
  const ent = (mdList || []).find(m => m.repo_id === repo);
  const name = ent ? String(ent.name) : "";
  const src = name || repo;
  const qwen4 = /qwen4|qwen3\.8-flash/i.test(src);
  // PLE テーブルの目安 (GiB): Qwen3.8-Flash-Next (47.7) / Qwen4-35B-A3B (19)。
  // 判定出来なければ 0 (推奨の why に出さない — 家系不明の保守側)。
  const pleGiB = /qwen4-35b/i.test(src) ? 19 : (qwen4 ? 48 : 0);
  return { name, repo, ple: qwen4, pleGiB,
           inkling: /inkling/i.test(src), ernie: /ernie/i.test(src), known: !!ent };
}

/* basalt: 選択モデルのアーキテクチャ家系 (docs/models/index.md の表が正)。
   --kv の受け入れ値と --max-context の上限は家系ごとに違い、エンジン起動時に不正値を
   拒否する — Hy4-flash で --kv int8 は "--kv int8: the latent caches are fp16 (the
   default) or fp8" で exit 2、Qwen3.8-27B の 512K は "beyond the model's 262144" で
   同じく落ちる (2026-12-07 実測)。③ の選択肢を出し分けるために家系を判定する。 */
const BS_KV = {
  qwen4exp:   ["fp16", "int8", "nvfp4", "k8v4", "k8v5"],   /* q4_0 は v0.10 で廃止 */
  qwen35:     ["fp16", "int8", "nvfp4", "k8v5"],
  qwen35moe:  ["fp16", "int8", "nvfp4", "k8v5"],   /* Qwen3.6-35B-A3B (同じ検証経路) */
  deepseek41: ["fp8", "fp16"],
  hy4flash:   ["fp16", "fp8"],
  inkling2:   ["fp16", "fp8", "int8", "nvfp4"],
  gemma4:     ["fp16", "fp8"],
  ernie55:    ["fp8", "fp16"],
  glm5next:   ["fp16"],
  mistral5:   ["fp8", "int8"],                   /* Mistral 5 Nano (fp8 が既定) */
  museglimmer: ["fp16", "int8", "fp8", "nvfp4"],  /* Muse Glimmer 1.5 */
};
/* 1 系列専用 (docs/models/index.md 「Parallel slots: no: one sequence」)。エンジンが
   --max-running を持たず起動を拒否するので並列の質問を出さない (生成 JSON も書かない) */
const BS_SINGLE_SEQ = new Set(["glm5next", "mistral5"]);
/* trained 長 (これを超えると --rope-scaling yarn が要る = エンジンが拒否) */
const BS_CTX_MAX = { qwen35: 262144, gemma4: 262144 };
/* 家系ごとの gpu-mode 受け入れと最大枚数 (module/basalt docs/models/<家系>.md と
   起動時検査が正 — 範囲外はエンジンが起動を拒否する)。peer = メインが全層を保持し
   他カードが補助、split = 層を分割。メインが全エキスパートを持つ家系 (Qwen4-35B-A3B
   など) は peer で 2 枚目が「would hold nothing」として落ちる (2026-12-07 実測:
   ウィザード既定の all+peer で Qwen4-35B-A3B が exit 1)。出典の無い家系 (glm52b) と
   家系不明は表に出さない = 単一カードのみ勧め、複数枚は明示選択に任せる。 */
const BS_GPU_MODE = {   /* v0.11 docs/models/index.md / adapter gpu_modes() */
  qwen4exp:   { peer: 4, split: 8, tensor: 2 },
  deepseek41: { peer: 5, split: false },
  hy4flash:   { peer: 4, split: false },
  qwen35:     { peer: 2, split: 8 },
  inkling2:   { peer: 2, split: 2 },
  ernie55:    { peer: 6, split: false },
  glm5next:   { peer: 2, split: false },
  mistral5:   { peer: 6, split: false, tensor: 2 },
  museglimmer: { peer: false, split: 8 },
};
/* PLE (Engram / n-gram) テーブルの目安 GiB — --ple-io ram が確保する RAM 量として推奨に出す。
   表を持たない家系は質問自体を出さない (持たない家系に --ple-io を渡すとエンジンが
   起動を拒否する — --kv の受け入れ値と同じ出し分け。--ple-io を parse するのは
   qwen4exp / hy4flash / deepseek41 のアダプタだけ)。
   載せるのはサイズを docs が示す家系だけ (Hy4-flash の Engram は pack 内に 63.4 GB
   = 約59 GiB、Qwen3.8-Flash-Next の n-gram 表は約48 GiB、Qwen4-35B-A3B の IQ4_NL 表は
   約19 GiB — 同一アーキ (qwen4exp) で表の大きさが違うので名前で分ける)。
   DeepSeek-V4.1-Flash も --ple-io を受け付けるが表の大きさを示す出典が無いため
   ③ では聞かない (編集画面の PLE フィールドで設定可)。 */
function bsPleGiB(fam, src) {
  const s = String(src || "");
  if (fam === "hy4flash") return 59;
  if (fam === "deepseek41") return 0;      // 対応するがサイズの出典なし → 聞かない
  if (fam === "qwen4exp") return /qwen4-?35b/i.test(s) ? 19 : 48;
  return 0;
}
function bsFamily(src) {
  const s = String(src || "");
  if (/qwen3[.-]?(8|6)/i.test(s))                       /* 27B = qwen35 / 3.6-35B = qwen35moe */
    return /flash/i.test(s) ? "qwen4exp" : (/27b/i.test(s) ? "qwen35" : "qwen35moe");
  if (/qwen4/i.test(s)) return "qwen4exp";
  if (/deepseek/i.test(s)) return "deepseek41";
  if (/hy4/i.test(s)) return "hy4flash";
  if (/inkling/i.test(s)) return "inkling2";
  if (/gemma/i.test(s)) return "gemma4";
  if (/ernie/i.test(s)) return "ernie55";
  if (/glm/i.test(s)) return "glm5next";
  if (/mistral/i.test(s)) return "mistral5";
  if (/muse|glimmer/i.test(s)) return "museglimmer";
  return "";
}
function bsModelInfo(dlReq, job, mdList, modelPath, localList) {
  let repo = String((dlReq || {}).repo_id || (job || {}).repo_id || "");
  if (!repo && modelPath) {
    const hit = (localList || []).find(m => m.snapshot && String(modelPath).startsWith(String(m.snapshot)));
    if (hit) repo = String(hit.repo_id || "");
  }
  const ent = (mdList || []).find(m => m.repo_id === repo);
  const src = (ent ? String(ent.name) : "") || repo;
  const fam = bsFamily(src);
  const pleGiB = bsPleGiB(fam, src);
  return { repo, name: ent ? String(ent.name) : "", family: fam,
           kv: BS_KV[fam] || null, ctxMax: BS_CTX_MAX[fam] || 1048576,
           pleGiB, known: !!ent };
}

/* backend + 環境 + 現在の選択 + Strata / Maya エンジン値 → 質問ごとの推奨 {v, why}。
   sel = {ctx, kv, tp, par, gpu} (ctx は freetoken では 1 人あたり)、
   engine = {parallel, recContext} (strata / maya の config 由来。無ければ null)。
   ctxList = 実際に描画するコンテキスト選択肢 (数値の昇順配列。省略時は CF_CTX
   相当 — 家系ホワイトリストを描く経路ではその範囲内で推奨する)。
   model = ftModelInfo の結果 (freetoken-fork の家系別推奨。無ければ null)。
   予算則 (2026-11-15 方針): VRAM は LLM 専用なので、選択中カードの VRAM 全量を
   KV 予算の上限とする (一律の重み予約は計算外 — 重みの配置と起動時の実空き検査は
   エンジンの仕事。Strata は config の parallel / rec_context が常に優先)。
   推奨は上限目安であり、最適値はキャリブレーション (⑤) が実測する。 */
function cfRecommend(backend, hw, sel, engine, ctxList, model) {
  sel = sel || {};
  const rec = { ctx: null, kv: null, par: null, out: null, vis: null, moe: null, ple: null, kern: null, tp: null };
  const ctxN = Number(sel.ctx) > 0 ? Number(sel.ctx) : 131072;
  /* out: コード生成既定 32K (workload 推奨・環境非依存)。選択 ctx は超えない。 */
  const outOpts = [8192, 16384, 32768, 65536, 131072];
  const outFit = outOpts.filter(n => n <= ctxN);
  rec.out = { v: String(outFit.includes(32768) ? 32768 : (outFit[outFit.length - 1] || 8192)),
              why: "コード生成向け既定 — エンジン既定と同じ" };
  /* Inkling-2-Mini の KV: K/V が L2・RMS 正規化済み (値域が揃う) なので、一様量子化の
     int8 (per-token-head) が fp8 (仮数 3bit) より高精度。モデル固有の事実なので
     環境非依存の推奨 (out と同じ立場)。 */
  if (backend === "freetoken-fork" && model && model.inkling)
    rec.kv = { v: "int8", why: "Inkling-2-Mini の K/V は L2・RMS 正規化済み — 一様量子化の int8 が fp8 (仮数3bit) より高精度" };
  /* ERNIE 5.5 の KV は bf16 固定 (HCA window + 全履歴 DSA slab の pool は bf16 しか
     持たない — --kv-cache-dtype の量子化形式は起動時に拒否される)。モデル固有の事実。 */
  if (backend === "freetoken-fork" && model && model.ernie)
    rec.kv = { v: "auto", why: "ERNIE 5.5 の KV は bf16 固定 (HCA window + 全履歴 DSA slab) — KV 量子化 (--kv-cache-dtype) は非対応" };
  if (backend === "basalt")
    rec.vis = { v: "dynamic", why: "エンジンが必要時に読む — 常駐VRAMなし" };
  /* basalt PLE 配置 (--ple-io): 表を SSD から 4 KiB ランダム読みすると、長いプロンプトの
     PLE 層で disk 待ちが重なり stall 停止 (--stall-seconds 既定 60 秒) を招く実測あり
     (Hy4-flash 278K prompt、layer 1 / 11 / 21 で 60 s 停止)。RAM に表分の空きが有れば
     ram を推奨 (表は Hy4-flash 約59GiB / Flash-Next 約48GiB。エンジンが表の分を先に
     確保し expert 階層を縮めるので、空きが足りない箱では推奨しない)。 */
  if (backend === "basalt" && model && model.pleGiB && hw && hw.ramGiB) {
    rec.ple = hw.ramGiB >= model.pleGiB + 64
      ? { v: "ram", why: `PLE テーブル 約${model.pleGiB}GiB を RAM に取り込みます — 行読みが RAM 速度になり、長プロンプトの disk 待ち stall を避けられます (この PC の RAM ${Math.round(hw.ramGiB)}GiB)` }
      : { v: "", why: `RAM ${Math.round(hw.ramGiB)}GiB では表 約${model.pleGiB}GiB を取り込めません — SSD 読みのまま据えます (長いプロンプトで stall するときは --stall-seconds を上げてください)` };
  }
  if (!hw) return rec;   // GPU 不明 → 環境ベースの推奨は出さない (workload 推奨だけ)

  /* 使うカードの VRAM 合計: strata/basalt/maya はカード選択に従う。
     他は TP 数 n 枚分 (既定 1、大きいカード順)。同一構成想定で n × 最小 VRAM。 */
  let cards = hw.gpus;
  if (backend === "strata" || backend === "basalt" || backend === "maya") {
    const g = String(sel.gpu ?? "all").trim();
    /* basalt v0.7.0 は gpu "auto" を拒否する (空 = GPU 0 単独 / all = 全カード)。
       all (既定) は全カード、番号一覧は選ばれたカード、空は GPU 0 単独。 */
    if (g && g !== "all") {
      const idx = g.split(",").map(s => s.trim());
      const picked = hw.gpus.filter(x => idx.includes(x.index));
      if (picked.length) cards = picked;
    } else if (g === "" && backend === "basalt") {
      cards = hw.gpus.slice(0, 1);   // 空 = GPU 0 単独
    }
  } else {
    const n = Math.max(1, Math.min(Number(sel.tp) || 1, hw.gpus.length));
    const per = Math.min(...hw.gpus.slice(0, n).map(x => x.vramGiB));
    cards = hw.gpus.slice(0, n).map(x => ({ ...x, vramGiB: per }));
  }
  const vram = cards.reduce((s, x) => s + x.vramGiB, 0);
  /* fp8 対応判定は compute capability の最小値。4GiB 未満の表示用カードは
     計算に使わない前提で除外して判定する (全部小さければ全体で判定)。 */
  const big = cards.filter(x => x.vramGiB >= 4);
  const ccMin = Math.min(...(big.length ? big : cards).map(x => x.cc));
  /* VRAM は LLM 専用前提で全量を予算の上限とする (2026-11-15 方針: 一律の重み予約は
     計算外。重みの配置と起動時の実空き検査はエンジン側 — Strata はエンジン値が優先)。
     ただし llm-server は GPU0 の KV プールと常駐エキスパートティアが同じ VRAM を分け合うため、
     GPU0 空きの目安 (約 25%・最低 4GB) を KV 予算上限にして 512K/1M によるティア枯渇を防ぐ。 */
  const budget = backend === "llm-server" ? Math.max(4, vram * 0.25) : vram;
  const kvB = cfKvBytes(sel.kv, model);
  const parNow = Number(sel.par) > 0 ? Number(sel.par) : 1;
  /* RAM 上限: 1 スロットあたりホスト側バッファ 4GiB 目安、RAM の半分まで。 */
  const ramCap = hw.ramGiB ? ([1, 2, 4, 8].filter(p => p * 4 <= hw.ramGiB * 0.5).pop() || 1) : 8;
  const vramTxt = `VRAM ${Math.round(vram)}GB`;
  const budgetTxt = backend === "llm-server"
    ? `KV予算 約${Math.floor(budget)}GB — ${vramTxt} (GPU0 常駐エキスパートティア余力を確保)`
    : `KV予算 約${Math.floor(budget)}GB — ${vramTxt} 全量・LLM 専用前提。重み配置はエンジン任せ`;

  /* ctx / par: basalt は KV を全員で共有 (総量 = ctx、並列で割る)。
     それ以外は 1 スロットあたり ctx × 並列数 が総 KV。 */
  const shared = backend === "basalt" || backend === "llm-server";
  /* 選択肢は CF_CTX (32K〜1M) と揃える。basalt / llm-server は 8K (既定) も持つ。
     呼び出し側が描画済みの選択肢 (家系ホワイトリスト等) を渡したらその中で推奨する
     — 一覧に無い値を推奨タグしても選べない / ジョブが拒否するため */
  const ctxOpts = (ctxList && ctxList.length)
    ? ctxList.map(Number).filter(n => Number.isFinite(n) && n > 0).sort((a, b) => a - b)
    : [32768, 131072, 262144, 524288, 1048576];
  if (shared && !(ctxList && ctxList.length)) ctxOpts.unshift(8192);
  const ctxFit = ctxOpts.filter(c => (shared ? 1 : parNow) * c * kvB / 2 ** 30 <= budget);
  const ctxV = ctxFit.length ? ctxFit[ctxFit.length - 1] : ctxOpts[0];
  rec.ctx = { v: String(ctxV),
    why: ctxFit.length
      ? `${budgetTxt} ÷ ${shared ? "共有KV" : parNow + "並列"} → ${CF_TOK(ctxV)} が収まる`
      : `${budgetTxt} — 最小でも収まらない見込み。コンテキスト短縮 / GPU分割増 / KV圧縮を検討` };
  const slot = ctxN * kvB / 2 ** 30;
  /* basalt は 1〜64 (max-running)。他は 1〜8。 */
  const parPool = shared ? [1, 2, 4, 8, 16, 32, 64] : [1, 2, 4, 8];
  const parFit = parPool.filter(p => (shared ? 1 : p) * slot <= budget);
  let parV = parFit.length ? parFit[parFit.length - 1] : 1;
  let parWhy = shared
    ? `${budgetTxt}。KV はすべてのリクエストで共有します — 並列数を増やしても総量は増えません (1〜64 から選べます)`
    : `${budgetTxt} ÷ 1 スロット約 ${slot.toFixed(1)} GB — ${CF_TOK(ctxN)} × ${sel.kv || "bf16"}`;
  if (shared) parV = vram >= 16 ? 4 : vram >= 8 ? 2 : 1;
  if (!shared && slot > budget) parWhy += " — 1スロットでも収まらない見込み";
  if (parV > ramCap) { parV = ramCap; parWhy += ` / RAM ${Math.round(hw.ramGiB)}GB 上限`; }
  rec.par = { v: String(parV), why: parWhy + " — 上限目安" };

  /* KV 形式: VRAM に余裕が無い (<48GB) なら圧縮、余裕があれば品質優先 / エンジン既定。
     fp8 は compute capability 8.0 (Ampere) 以上と確認できたときだけ推奨する。 */
  const tight = vram < 48;
  if (backend === "sglang" || backend === "vllm")
    rec.kv = tight && ccMin >= 8
      ? { v: "fp8", why: `${vramTxt} はタイト + fp8 対応 GPU → メモリ半減` }
      : { v: "bf16", why: tight ? "GPU の fp8 対応が不明 → 安全な形式" : `${vramTxt} に余裕 → 品質優先` };
  else if (backend === "freetoken-fork" && !(model && (model.inkling || model.ernie)))
    rec.kv = tight && ccMin >= 8
      ? { v: "fp8", why: `${vramTxt} はタイト + fp8 対応 GPU → メモリ半減` }
      : tight && ccMin >= 7.5
        ? { v: "int8", why: `${vramTxt} はタイト → メモリ半減 — int8` }
        : { v: "auto", why: `${vramTxt} に余裕 → エンジンに任せる` };
  else if (backend === "strata" || backend === "maya")
    rec.kv = tight ? { v: "int8", why: `${vramTxt} はタイト → メモリ半減` }
           : { v: "fp16", why: `${vramTxt} に余裕 → 品質優先` };
  else if (backend === "llm-server") {
    const isDsv41 = !!(model && /deepseek[-_.]?v?4(?:\.1)?|deepseek41/i.test(String(model.id || model.name || model.repo_id || "")));
    rec.kv = isDsv41
      ? { v: "fp4", why: `DeepSeek-V4.1 ネイティブ FP4/FP8 KV (MXFP8 窓 + NVFP4 圧縮 KV + MXFP4 インデクサ、920 B/tok → 1M ≒ 0.92 GiB)` }
      : (tight || ctxN >= 131072)
        ? { v: "int8", why: `${vramTxt} / ${CF_TOK(ctxN)} — grouped-64 int8 KV (262K ≒ 2.2GiB) と SWA リング KV で圧縮し GPU エキスパート常駐枠を最大化` }
        : { v: "auto", why: `エンジン既定 (FP16 KV + SWA リング KV)` };
  }
  else if (backend === "basalt")
    /* 家系が受け付ける形式のみから選ぶ (不正値はエンジンが起動を拒否する)。
       タイトなら圧縮形式を先頭に探す — Hy4-flash / Gemma 4 は fp8 が圧縮の受け口で
       int8 は無いため、int8 優先で探すと選べない値を推奨してしまう。 */
    rec.kv = (() => {
      const ok = (model && model.kv) || ["fp16", "int8"];
      const comp = ok.find(x => x !== "fp16") || ok[0];
      return tight
        ? { v: comp, why: `${vramTxt} はタイト → ${comp} で圧縮 (このモデルの選択肢: ${ok.join(" / ")})` }
        : { v: "fp16", why: `${vramTxt} に余裕 → 品質優先 (このモデルの選択肢: ${ok.join(" / ")})` };
    })();

  /* エキスパート配置 / PLE 配置 (freetoken fork): エキスパートは auto = エンジン判定
     (離散 GPU → offload、統合メモリ → fused) に任せるのを推奨。PLE テーブルの目安は
     model.pleGiB (Qwen3.8-Flash-Next 約48GiB / Qwen4-35B-A3B 約19GiB・判定出来れば) —
     RAM に余裕 (96GiB 以上) があれば pinned で取得を速く、無ければ既定の disk。
     VRAM 常駐は 1 枚あたり約 48GiB の空きが必要なので自動推奨しない (明示選択に任せる)。 */
  if (backend === "freetoken-fork") {
    /* ERNIE 5.5 の MXFP4 エキスパートは offload 専用 (RAM ピン留め + VRAM キャッシュ。
       fused は非対応・TP=1 専用) — auto に任せず offload を推奨する。 */
    rec.moe = model && model.ernie
      ? { v: "offload", why: "ERNIE 5.5 のエキスパートは offload 専用 (RAMピン留め+VRAMキャッシュ) — VRAM常駐 (fused) は非対応・TP1専用" }
      : { v: "auto", why: "エンジン判定に任せる — 離散GPU→offload (RAM+VRAMキャッシュ)、統合メモリ (GB10)→VRAM常駐" };
    const pleNote = model && model.pleGiB ? `約${model.pleGiB}GiB` : "約48GiB";
    rec.ple = (hw.ramGiB || 0) >= 96
      ? { v: "pinned", why: `RAM ${Math.round(hw.ramGiB)}GB に余裕 — ${pleNote}のテーブルをRAMへ一括ロードして取得を高速化` }
      : { v: "disk", why: `エンジン既定 — ${pleNote}のテーブルを必要時にチェックポイントから読み、RAM/VRAMを節約` };
  }

  /* Inkling-2-Mini: GGML カーネル (CUDA 既定 / Vulkan) と複数 GPU 方式 (TP / layer split)。
     TP はエキスパートを分割 (VRAM 節約)。layer split は重みを両カードに複製して計算を分担
     (tp2 専用・FREETOKEN_LAYER_SPLIT=1)。DSpark drafter は TP1 専用。 */
  if (backend === "freetoken-fork" && model && model.inkling) {
    rec.kern = { v: "cuda", why: "NVIDIA GPU → CUDA カーネル (高速・デコード CUDA graph 有効)" };
    if (hw.gpus.length >= 2)
      rec.tp = { v: "tp", why: "2枚: TP はエキスパートをカード間で分割 (VRAM 節約)。layer split は重みを両カードに複製して計算を分担" };
  }

  /* Strata / Maya: エンジン自身が決めた値 (config の parallel / 純正公式の rec_context) が
     あれば、こちらの目安より優先する (純正の VRAM/RAM 計算が単一の源)。 */
  if ((backend === "strata" || backend === "maya") && engine) {
    const nm = backend === "maya" ? "Maya" : "Strata";
    if (Number(engine.parallel) > 0)
      rec.par = { v: String(engine.parallel),
                  why: nm + (backend === "maya" ? " config の --parallel — 前回の設定"
                             : " エンジンの VRAM 予算判定 — config の parallel") };
    if (Number(engine.recContext) > 0) {
      const fit = ctxOpts.filter(c => c <= Number(engine.recContext));
      rec.ctx = { v: String(fit.length ? fit[fit.length - 1] : ctxOpts[0]),
                  why: `${nm} 公式の計算による推奨 ${CF_TOK(engine.recContext)} — この PC の VRAM/RAM 基準` };
    }
  }
  return rec;
}
/* ---------------------------------------------------------------- 環境適応の推奨ここまで */
/* perUser 項目 (FreeToken の一人あたり設定): 画面は 1 人あたりで聞き、JSON へは
   合計 = 1人あたり × 並列数 を書く。--num-tokens は全員で共有する KV 総量なので、
   1人256K・4並列なら 1M を書かないと 1 人あたり 64K しか残らない。 */
function cfParNow() {
  const el = document.querySelector("#cf-par");
  const n = parseInt(el && el.value, 10);
  return Number.isFinite(n) && n > 0 ? n : 1;
}
/* 保存値 (curs) と並列数から推奨計算用の選択を作る。perUser の ctx は合計で
   保存されているので 1人あたりへ戻す。tp スロットは strata/basalt ではカード選択。 */
function cfSelFrom(curs, par) {
  const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
  const sel = { par, ctx: "", kv: "", tp: "", gpu: "" };
  for (const id of CF_ORDER) {
    const sec = cfg[id]; if (!sec) continue;
    let val = String(curs[id] || "");
    if (sec.perUser && val) {
      const n = Math.round(Number(val) / par);
      if (Number.isFinite(n) && n > 0) val = String(n);
    }
    if (id === "ctx") sel.ctx = val;
    else if (id === "kv") sel.kv = val;
    else if (id === "tp") {
      /* Inkling の GPU 方式 (1/tp/split) は予算計算用に枚数 (1/2) へ直す */
      const t = sec.inkGpus ? (val === "tp" || val === "split" ? "2" : val) : val;
      sel.tp = t; sel.gpu = t;
    }
  }
  return sel;
}
/* フォームの現在の選択を読む (描画後の推奨再計算用) */
function cfSelNow() {
  const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
  const sel = { par: cfParNow(), ctx: "", kv: "", tp: "", gpu: "" };
  for (const id of CF_ORDER) {
    const el = document.querySelector(`#cf-${id}`);
    if (!el) continue;
    if (id === "ctx") sel.ctx = el.value;
    else if (id === "kv") sel.kv = el.value;
    else if (id === "tp") {
      const sec = cfg[id] || {};
      const t = sec.inkGpus ? (el.value === "tp" || el.value === "split" ? "2" : el.value) : el.value;
      sel.tp = t; sel.gpu = t;
    }
  }
  return sel;
}
/* ③ が実際に描画する ctx 選択肢 (家系別の出し分け込み)。推奨はこの範囲内で
   計算する — 家系ホワイトリストを描く経路 (tableCtxPick) で一覧外の値を
   推奨しないため。ctx を聞かない場合は null (= cfRecommend の既定リスト) */
function cfCtxList() {
  const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
  return cfg.ctx ? cfg.ctx.opts.map(o => Number(o[0])) : null;
}
/* 各選択肢の「 · 推奨」タグを現在の環境 + 選択に合わせて付け替える。
   ユーザーの選択自体は動かさない (タグと根拠の表示だけ)。 */
function cfApplyRec() {
  const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
  const recs = cfRecommend(W.backend, W.hw, cfSelNow(), W.cfgEngine, cfCtxList(), (W.backend === "basalt" ? W.bsModel : W.ftModel));
  for (const id of CF_ORDER) {
    const el = document.querySelector(`#cf-${id}`);
    if (!el || !cfg[id]) continue;
    const r = recs[id];
    for (const opt of el.options) {
      if (opt.dataset.raw === "1") continue;   // 「現在の値」の逃避行は触らない
      const isRec = !!(r && opt.value === r.v);
      opt.textContent = (opt.dataset.base || opt.textContent)
        + (opt.dataset.tag ? ` · ${opt.dataset.tag}` : "")
        + (isRec ? " · 推奨" : "");
    }
  }
  return recs;
}
/* 検出したハードウェアの要約 (cf-sub の根拠表示用): 同名カードは枚数でまとめる */
function hwSummary(hw) {
  const by = {};
  hw.gpus.forEach(g => { (by[g.name] = by[g.name] || { n: 0, vram: g.vramGiB }).n++; });
  const gpuTxt = Object.entries(by)
    .map(([n, x]) => `${n}${x.n > 1 ? " ×" + x.n : ""} — VRAM ${Math.round(x.vram)}GB`).join(" / ");
  return gpuTxt + (hw.ramGiB ? ` · RAM ${Math.round(hw.ramGiB)}GB` : "");
}
/* 長い補足 (説明 + 推奨の根拠) はラベルの ⓘ へ畳む。画面に残すのは
   perUser の「1人あたり × 並列 = 合計KV」の生きた 1 行だけ */
function cfSyncHints() {
  const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
  const recs = cfApplyRec();
  for (const id of ["ctx", "out", "kv", "moe", "ple", "kern", "tp", "par", "vis"]) {
    const sec = cfg[id]; const hint = document.querySelector(`#cf-${id}-hint`);
    if (!sec || !hint) continue;
    let info = sec.hint || "";
    let line = "";
    if (sec.perUser) {
      const el = document.querySelector(`#cf-${id}`);
      const n = parseInt(el ? el.value : "", 10);
      if (Number.isFinite(n) && n > 0) {
        const par = cfParNow();
        const per = el.selectedOptions[0] && el.selectedOptions[0].dataset.raw === "1"
          ? Math.round(n / par) : n;
        line = `1 ユーザーあたり ${CF_TOK(per)} × ${par} 並列 = KV 合計 ${CF_TOK(per * par)}`;
      }
    }
    const r = recs[id];
    if (r && r.why) info += (info ? "\n" : "") + "推奨の根拠: " + r.why;
    setInfo(`#cf-${id}-info`, info);
    hint.textContent = line;
    hint.classList.toggle("hidden", !line);
  }
  /* basalt の gpu-mode 補足 (カード選択の直後に出す質問) */
  const gmSec = (cfg.tp || {}).gpuMode;
  const gmHint = document.querySelector("#cf-gpumode-hint");
  if (gmSec && gmHint) {
    setInfo("#cf-gpumode-info", gmSec.hint || "");
    gmHint.textContent = "";
    gmHint.classList.add("hidden");
  }
}
/* 稼働設定 (③) の質問セット。画面の質問順は全バックエンド共通で
   ctx → out → kv → moe → ple → kern → tp → par → vis の固定順 (FreeToken のセットアップが基準)。
   バックエンド追加時は実在するフラグの項目だけを入れる (順序は定義側に依存しない)。 */
const RUNCFG = {
  "freetoken-fork": { regen: true, model: true,
    ctx: { key: "num_tokens", label: "1 ユーザーあたりのコンテキスト長", short: "1 ユーザーあたり", perUser: true,
           hint: "長いほど VRAM を消費します。調整はこの長さ前提の KV キャッシュで行います。モデルの学習長を超える選択では YaRN (rope scaling) を自動設定します", opts: CF_CTX, cur: CF_TOK },
    out: { key: "max_output_tokens", label: "最大出力トークン", short: "出力",
           hint: "1 回の応答で生成する上限。コード生成向けに 32K を推奨。大きくすると 1 リクエストあたりの KV 予約が増えます",
           opts: CF_OUT, cur: CF_TOK },
    kv: { key: "kv_cache_dtype", label: "KV キャッシュ形式",
          hint: "会話履歴の格納精度です。fp8 と int8 はメモリ半減で TP も可。fp8/head は TP1+bf16 専用です",
          opts: CF_KV_FT, cur: v => v },
    moe: { key: "moe_strategy", label: "エキスパート配置", short: "エキスパート",
           hint: "MoE モデルのエキスパートの置き場所です。offload = RAM にピン留めし、よく使う分を VRAM キャッシュに置いて必要時に取得/計算 (VRAM 節約) / VRAM 常駐 = 全エキスパートを VRAM に読み込み (最速・十分な VRAM が必要) / auto = エンジンが判定 (離散 GPU → offload、統合メモリ GB10 → VRAM 常駐)。MoE モデルでのみ効果があります",
           opts: CF_MOE_FT, cur: v => v },
    ple: { key: "ple_backend", label: "PLE 配置", short: "PLE",
           hint: "PLE n-gram テーブルの置き場所です (PLE 搭載モデルのみ — Qwen3.8-Flash-Next 約 48 GiB / Qwen4-35B-A3B 約 19 GiB)。disk = 必要時にチェックポイントから読む (既定・RAM/VRAM 節約) / RAM = ピン留め RAM に一括ロード (取得が速い) / VRAM = VRAM に常駐 (最速・GPU 1 枚あたり約 48 GiB の VRAM を消費)。PLE 非搭載モデルでは無視されます",
           opts: CF_PLE_FT, cur: v => v },
    kern: { key: "ggml_backend", label: "GGML カーネル", short: "カーネル", envKey: "FREETOKEN_GGML_BACKEND",
            hint: "GGUF 量子化重みの計算カーネルです (Inkling-2-Mini 向け)。CUDA = 既定・高速 (デコード CUDA graph 有効) / Vulkan = 非 NVIDIA GPU 向け等。NVIDIA ではデコード CUDA graph が無効になり CUDA より低速です (エンジンが memory_ratio を 0.8 に自動調整)。env FREETOKEN_GGML_BACKEND に書き込みます",
            opts: [["cuda", "CUDA", "既定"], ["vulkan", "Vulkan", ""]], cur: v => v },
    tp: { key: "tp_size", label: "GPU 分割数", short: "GPU 分割",
          hint: "モデルを何枚の GPU に分割するか。VRAM が足りない場合は増やします", opts: CF_TP, cur: CF_NUM },
    par: { key: "max_running_requests", label: "並列数 (同時リクエスト数)",
           hint: "同時に処理するリクエスト数。調整はこの本数で実測します", opts: CF_PAR, cur: CF_NUM } },
  /* freetoken (upstream) も fork と同じ導線 (稼働設定 → 接続設定 → 調整) に揃える。
     欠落していると ③④ が丸ごとスキップされ、プロファイルも作られない。
     ctx/tp/par は upstream にも実在 (--num-tokens / --tp-size / --max-running-requests)。
     kv は upstream に --kv-cache-dtype が無いため聞かない。 */
  "freetoken": { regen: true, model: true,
    ctx: { key: "num_tokens", label: "1 ユーザーあたりのコンテキスト長", short: "1 ユーザーあたり", perUser: true,
           hint: "長いほど VRAM を消費します。調整はこの長さ前提の KV キャッシュで行います", opts: CF_CTX, cur: CF_TOK },
    out: { key: "max_output_tokens", label: "最大出力トークン", short: "出力",
           hint: "1 回の応答で生成する上限。コード生成向けに 32K を推奨。大きくすると 1 リクエストあたりの KV 予約が増えます",
           opts: CF_OUT, cur: CF_TOK },
    tp: { key: "tp_size", label: "GPU 分割数", short: "GPU 分割",
          hint: "モデルを何枚の GPU に分割するか。VRAM が足りない場合は増やします", opts: CF_TP, cur: CF_NUM },
    par: { key: "max_running_requests", label: "並列数 (同時リクエスト数)",
           hint: "同時に処理するリクエスト数。調整はこの本数で実測します", opts: CF_PAR, cur: CF_NUM } },
  "sglang": { regen: false,
    ctx: { key: "context_length", label: "コンテキスト長",
           hint: "長いほど VRAM を消費します", opts: CF_CTX, cur: CF_TOK },
    kv: { key: "kv_cache_dtype", label: "KV キャッシュ形式",
          hint: "fp8 はメモリ半減、bf16 は品質優先", opts: CF_KV, cur: v => v },
    tp: { key: "tp_size", label: "GPU 分割数", short: "GPU 分割",
          hint: "モデルを何枚の GPU に分割するか。VRAM が足りない場合は増やします", opts: CF_TP, cur: CF_NUM },
    par: { key: "max_running_requests", label: "並列数 (同時リクエスト数)",
           hint: "同時に処理するリクエスト数", opts: CF_PAR, cur: CF_NUM } },
  "vllm": { regen: false,
    ctx: { key: "max_model_len", label: "コンテキスト長",
           hint: "長いほど VRAM を消費します", opts: CF_CTX, cur: CF_TOK },
    kv: { key: "kv_cache_dtype", label: "KV キャッシュ形式",
          hint: "fp8 はメモリ半減、bf16 は品質優先", opts: CF_KV, cur: v => v },
    tp: { key: "tensor_parallel_size", label: "GPU 分割数", short: "GPU 分割",
          hint: "モデルを何枚の GPU に分割するか。VRAM が足りない場合は増やします", opts: CF_TP, cur: CF_NUM },
    par: { key: "max_num_seqs", label: "並列数 (同時リクエスト数)",
           hint: "同時に処理するリクエスト数", opts: CF_PAR, cur: CF_NUM } },
  /* strata: values.config は ② のモデル構成 (純正 setup.py) が作った strata-<model>.json。
     コンテキスト長 / KV 形式は config の args に入るが、FreeToken 基準と同じ質問を
     ③ で出し、保存時に config-args で書き戻す (並列数だけは serve CLI のフラグ)。 */
  "strata": { regen: "config-args", model: "config",
    ctx: { key: "max_context", flag: "--max-context", config: true, label: "コンテキスト長",
           hint: "長いほど VRAM を消費します。調整はこの長さ前提の KV キャッシュで行います",
           opts: CF_CTX, cur: CF_TOK },
    kv: { key: "kv", flag: "--kv", config: true, label: "KV キャッシュ形式",
          hint: "会話履歴の格納精度です。int8 はメモリ半減、fp16 は品質優先",
          opts: [["int8", "int8", ""], ["fp16", "fp16", ""],
                 ["q4_0", "q4_0", ""], ["k8v4", "k8v4", ""]], cur: v => v },
    /* 純正 setup.sh が聞く「複数枚使うか」を FreeToken 基準の GPU 分割 (tp) 位置で聞く。
       選択肢は検出カードから描画時に組み立てる ( usable 2 枚未満なら質問自体を出さない )。
       書き戻し先は config の gpu / layer_split (args ではない) */
    /* key は gpu_split (--gpu フィールドの key "gpu" と衝突させない。CLI の --gpu は
       単一カード専用で "0,1" を送ると起動が壊れる。config が正なので値は記録のみ) */
    tp: { key: "gpu_split", flag: "gpu", config: true, label: "GPU の使い方", short: "GPU",
          hint: "2 枚以上なら layer split でモデルを分け、約 2 倍のエキスパートを保持できます。任せる = エンジン推奨の構成",
          opts: [], cur: v => v },
    par: { key: "parallel", label: "並列数 (同時リクエスト数)",
           hint: "同時に処理するリクエスト数。調整はこの本数で実測します", opts: CF_PAR, cur: CF_NUM } },
  /* maya: strata 系。コンテキスト / KV / TP は maya-<model>.json の args、並列数は maya.py CLI。
     質問は家系別に出し分ける (renderConfig が config-args の family / kv_ok / tp_ok を見て
     kv を削除 / tp を GPU の使い方 (config の gpu = layer split) に差し替える):
     GLM / Qwen / MiniMax GGUF = ctx + kv + GPU / DeepSeek / MiniMax EXL3 = ctx + tp */
  "maya": { regen: "config-args", model: "config",
    ctx: { key: "max_context", flag: "--max-context", config: true, label: "コンテキスト長",
           hint: "長いほど VRAM を消費します。調整はこの長さ前提の KV キャッシュで行います",
           opts: CF_CTX, cur: CF_TOK },
    kv: { key: "kv", flag: "--kv", config: true, label: "KV キャッシュ形式",
          hint: "会話履歴の格納精度です。int8 はメモリ半減、fp16 は品質優先",
          opts: [["int8", "int8", ""], ["fp16", "fp16", ""]], cur: v => v },
    tp: { key: "tp", flag: "--tp", config: true, label: "GPU 分割数", short: "GPU 分割",
          hint: "モデルを何枚の GPU に分割するか。VRAM が足りない場合は増やします", opts: CF_TP, cur: CF_NUM },
    par: { key: "parallel", label: "並列数 (同時リクエスト数)",
           hint: "同時に処理するリクエスト数。調整はこの本数で実測します", opts: CF_PAR, cur: CF_NUM } },
  /* basalt: コンテキスト / KV / 並列は設定 JSON が正。保存で自動再生成する。
     調整 (キャリブレーション) は無いので s-cal は自動でスキップされる。
     複数 GPU は gpu のカード選択 (engine が expert tier / layer split を自動選択。
     tensor parallel は価格評価のみで engine 未実装 = checkout / upstream とも同じ)。
     FreeToken 基準の GPU 分割質問と同じ位置で gpu を聞く */
  "basalt": { regen: "config-json", model: "model",
    ctx: { key: "max_context", label: "コンテキスト長",
           hint: "プロンプト+生成で 1 スロットが使う長さです。並列 (max-running) はこの長さを分割しません — KV はプールから各スロットへ必要量だけ割り当てられます",
           opts: [["8192", "8K", "既定"], ["32768", "32K", ""],
                  ["131072", "128K", ""], ["262144", "256K", ""],
                  ["524288", "512K", ""], ["1048576", "1M", ""]], cur: CF_TOK },
    kv: { key: "kv", label: "KV キャッシュ形式",
          hint: "fp16 = 品質優先 / int8 = VRAM 半減 / nvfp4・k8v4 = さらに圧縮。このモデルが受け付ける形式だけ出します (他系統の形式はエンジンが起動を拒否します)",
          opts: [["fp16", "fp16", "既定"], ["int8", "int8", ""],
                 ["nvfp4", "nvfp4", ""], ["k8v4", "k8v4", ""]], cur: v => v },
    tp: { key: "gpu", label: "GPU の使い方", short: "GPU", gpusFrom: "system",
          hint: "番号はそのカードだけを使います。先頭がメインです。2 枚以上を指定するときは gpu-mode (複数 GPU の共有方式) が必須です (v0.7.0 では auto を指定すると起動できません)",
          opts: [], cur: v => v,
          gpuMode: { key: "gpu_mode", label: "複数 GPU の共有方式",
                     hint: "2 枚以上の GPU を使うときの共有方式です。peer = メインが全層を実行 + 他カードが補助 / split = 層を分割。tensor は現行モデル未実装 (Qwen4 は peer≤4 / split≤8)",
                     opts: [["peer", "peer — メイン+補助", ""], ["split", "split — 層を分割", ""]] },
          },
    par: { key: "max_running", label: "並列数 (1-64)",
           hint: "同時実行リクエスト数の上限です。1〜64 から選びます (超過は到着順に待機)。KV は共有プールから割り当てられます — 並列数を増やしても総 KV は増えません",
           opts: CF_PAR64, cur: CF_NUM },
    /* basalt の PLE 配置 (--ple-io)。家系で搭載が違う (Hy4-flash 約59GiB /
       Qwen3.8-Flash-Next 約48GiB / Qwen4-35B 約19GiB) ので、② の選択から
       搭載家系とサイズを判定して出す (bsPleGiB。非搭載家系は質問自体出さない —
       エンジンが起動を拒否する)。 */
    ple: { key: "ple_io", label: "PLE テーブル読み出し", short: "PLE",
           hint: "PLE n-gram テーブルの読み出し方です。SSD から行単位に読むのが既定で RAM を使いません。長いプロンプトではこの表の行読みが SSD 待ちになって stall 停止 (no progress でエンジン停止) を招くことがあるため、RAM に余裕があれば RAM 取り込みを推奨します",
           opts: CF_PLE_BS, cur: v => v },
    vis: { key: "vision", label: "画像入力",
           hint: "dynamic はエンジン内で読みます。常駐 VRAM は使いません。off にすると画像リクエストはエラーになります",
           opts: [["dynamic", "dynamic", ""], ["off", "off", ""], ["cpu", "cpu", ""]], cur: v => v } },
  /* llm-server: Rust Core + C/CUDA エンジン。GGUF / .basalt を --model で直接指定。
     コンテキスト長 (--context-len)、最大同時系列数 (--max-seqs)、KV 精度 (--kv) を設定する。 */
  "llm-server": { regen: false, model: "model",
    ctx: { key: "context_len", label: "最大コンテキスト長",
           hint: "1 リクエストの最大コンテキスト長です (8K〜1M)。KV は GPU0 上で常駐エキスパートティアと VRAM を共有します (Hy4 は SWA リング KV + int8 圧縮で 262K でも約 2.2 GiB)",
           opts: [["8192", "8K", "既定"], ["32768", "32K", ""],
                  ["131072", "128K", ""], ["262144", "256K", ""],
                  ["524288", "512K", ""], ["1048576", "1M", ""]], cur: CF_TOK },
    kv:  { key: "kv", label: "KV キャッシュ形式",
           hint: "KV キャッシュの格納精度です。DeepSeek-V4.1 はネイティブ fp4 (MXFP8 窓 + NVFP4 圧縮 KV, 920 B/tok) で 1M 文脈も約 0.92 GiB、Hy4 等は int8 (grouped-64) で 262K 約 2.2 GiB に圧縮します",
           opts: [["auto", "auto", "既定"], ["fp4", "fp4", "DeepSeek V4.1 ネイティブ"],
                  ["int8", "int8", "省 VRAM"], ["f16", "f16", ""], ["f32", "f32", "検証用"]], cur: v => v || "auto" },
    par: { key: "max_seqs", label: "並列数 (同時リクエスト数)",
           hint: "継続的バッチングで同時に処理するリクエスト数の上限です (Hy4-flash は 4〜8 目安)",
           opts: [["1", "1", ""], ["2", "2", ""], ["4", "4", ""],
                  ["8", "8", ""], ["16", "16", ""], ["32", "32", ""]], cur: CF_NUM } },
};
/* 設定先行フローのプロファイル名既定: ② の選択から (config 名 / repo 名)。
   ジョブの成果物がまだ無いので、予測される config 名を使う */
function preJobName() {
  if (W.tableReq) {
    const f = (mdT().families || {})[W.tableReq.family] || {};
    return mdCfgKey(f, W.tableReq.model)
      .replace(/^strata-/, "").replace(/^maya-/, "").replace(/\.json$/, "");
  }
  if (W.dlReq) {
    return String(W.dlReq.gguf || "") || String(W.dlReq.repo_id).split("/").pop();
  }
  return specName(W.backend);
}
async function renderConfig() {
  W.cfgSkip = true;
  // 浅いコピーで受ける: Maya の家系別出し分け (kv / tp の削除・差し替え) が
  // RUNCFG の共有定義を壊さないように (再描画・他バックエンドで再利用する)
  const cfg = RUNCFG[W.backend] ? { ...RUNCFG[W.backend] } : null;
  /* 推奨用のハードウェアスナップショット (/api/system、ページにつき 1 回)。
     basalt の GPU 選択肢も同じ源を使う。取得失敗 / GPU 無し → 環境ベースの推奨は出さない。 */
  if (W.sysInfo === undefined) {
    try { W.sysInfo = await api("/api/system"); } catch { W.sysInfo = null; }
  }
  W.sysGpus = ((W.sysInfo || {}).gpus) || [];
  W.hw = hwFromSystem(W.sysInfo);
  let p = null;
  try {
    const j = W.job;
    const profs = await api("/api/profiles");
    if (W.cfgProfId) {
      // 戻る/次への往復では、このセットアップで作ったプロファイルを再利用
      // (バックエンドが変わっていたら掴み直さない — ① まで戻って選び直した場合)
      p = (profs || []).find(x => x.id === W.cfgProfId && x.backend === W.backend) || null;
    }
    if (!p && cfg) {
      // セットアップのたびに専用プロファイルを新規作成する。
      // 既存 (前回のセットアップで作ったものを含む) を再利用すると、その
      // プロファイルの設定 (コンテキスト長 / 並列など) と JSON を上書きして
      // しまい、設定違いのプロファイルを増やせなくなる。
      const nm = (j && j.config_name) ? String(j.config_name).replace(/^strata-/, "").replace(/^maya-/, "").replace(/\.json$/, "")
                 : (j && j.repo_id) ? (String(j.gguf || "") || String(j.repo_id).split("/").pop())
                 : W.preJob ? preJobName()
                 : specName(W.backend);
      // config 主体 (strata/maya) は ② の成果物 (config JSON) を作成時から結びつける。
      // ③ のプリフィル (config-args) と保存時の書き戻しがこのパスを基準にする。
      // 設定先行フロー (preJob) では config はまだ無い — ジョブ完了時に紐付ける
      const initVals = {};
      const jcfg = String(((j || {}).result || {}).config || "").trim();
      if (cfg.model === "config" && jcfg) initVals.config = jcfg;
      /* FreeToken (fork): キャッシュレポート (usage の cached_tokens /
         cache_read_input_tokens) は既定で有効にする。ウィザードが作るプロファイルは
         起動 JSON 主体になるため、作成時に値を入れておかないと --enable-cache-report
         が JSON に焼き込まれず、エンジン既定 (OFF) のままになる。bool は値が真なら
         送信される (render_argv / TRUTHY)。既存プロファイルの再利用時は触らない。 */
      if (W.backend === "freetoken-fork") initVals.enable_cache_report = "on";
      p = await api("/api/profiles", { method: "POST",
        body: { name: nm, backend: W.backend, values: initVals, simple_visible: true,
                note: profileFlow() ? "プロファイルウィザードで作成" : "初回セットアップで作成" } });
      W.cfgProfNew = true;
    }
    if (p) W.cfgProfId = p.id;
  } catch { /* 取得失敗は調整画面へスキップ */ }
  if (!cfg || !p) { renderCal(); go("s-cal"); return; }
  W.cfgSkip = false;
  W.calProfile = p;
  const v = p.values || {};
  // config に入る質問 (strata/maya の ctx/kv/tp) は config から現在値をプリフィル。
  // 設定先行フローでは config がまだ無いので、② の表 (家系・検出 GPU) から組み立てる
  W.cfgArgs = {};
  if (W.preJob && mdTableBackend() && W.tableReq) {
    const st = mdT();
    const fam = (st.families || {})[W.tableReq.family] || {};
    const md = (fam.models || {})[W.tableReq.model] || {};
    const isMaya = W.backend === "maya";
    const usable = ((st.pc || {}).gpus || []).filter(g => g.usable).map(g => g.index);
    /* Maya の家系別ノブ (サーバーの _maya_config_info と同じ見立て):
       GLM / Qwen = --kv (GLM-5.3 (744B) は KV 固定なので対象外)、
       DeepSeek / MiniMax EXL3 / Hy4-Flash = --tp。Hy4 の --tp は auto 導出 (tp_auto)。
       Strata の家系別ノブ: --kv は Flash-Next 系だけ (arch を持つ家系 =
       own-path Qwen3.6 / Hy4-Flash / Inkling-2-Mini はエンジン固有の KV) */
    W.cfgArgs = { gpus: usable,
                  gpu_multi: (md.multi_gpu !== undefined ? md.multi_gpu : fam.multi_gpu) !== false,
                  gpu_max: fam.max_gpus || undefined,
                  family: isMaya ? W.tableReq.family : (fam.arch ? W.tableReq.family : undefined),
                  kv_ok: isMaya ? ((W.tableReq.family === "glm" && !md.g53)
                                   || W.tableReq.family === "qwen") : !fam.arch,
                  tp_ok: isMaya && (W.tableReq.family === "deepseek" || W.tableReq.family === "hy4"
                                    || (W.tableReq.family === "minimax" && W.tableReq.model === "exl3")),
                  tp_auto: isMaya && W.tableReq.family === "hy4" };
    // コンテキスト未選択 (済みモデル採用) は ② が控えた推奨を現在値としてプリフィル
    if (W.tableCtxPick) W.cfgArgs["--max-context"] = String(W.tableReq.context || "");
  } else if (Object.values(cfg).some(s => s && s.config)) {
    try {
      const r = (await api(`/api/profiles/${p.id}/config-args`)) || {};
      W.cfgArgs = { ...(r.args || {}), gpu: r.gpu, gpus: r.gpus, gpu_multi: r.gpu_multi,
                    gpu_max: r.gpu_max,
                    family: r.family, kv_ok: r.kv_ok, tp_ok: r.tp_ok, tp_auto: r.tp_auto,
                    source_config: r.source_config || "" };
    } catch { /* 読めなければ未設定扱い (推奨プリチェック) */ }
  }
  /* Maya: 家系別の質問出し分け (エンジン実装が単一の源)。
     GLM / Qwen / MiniMax GGUF = --kv + GPU の使い方 (config の gpu = layer split。--tp は無い)。
     DeepSeek / MiniMax EXL3 = GPU の使い方 + --tp (導出)。--kv は無い (KV はエンジン固有)。
     Hy4-Flash = GPU の使い方 + --tp auto (エンジンが最大の同一 GPU グループで tensor
     parallel。3 枚以上は CPU レーン併用)。KV はエンジン固有 (--kv auto/q8) で編集させない。
     Qwen / Hy4-Flash / Inkling-2-Mini は --parallel 非対応 (1 リクエストずつ) —
     並列数の質問自体を出さない (2 以上を保存すると起動が check_parallel で失敗するため)。 */
  if (W.backend === "maya" && W.cfgArgs.family) {
    if (W.cfgArgs.kv_ok === false) delete cfg.kv;
    if (W.cfgArgs.family === "qwen" || W.cfgArgs.family === "hy4" || W.cfgArgs.family === "ik2") delete cfg.par;
    /* GPU の使い方は全家系で聞く (純正 choose_gpus と同じ立場)。DS4 / MM3-EXL3 は
       カード選択から --tp を純正同款 min(2, 枚数) で導出する — --tp だけ聞いて
       config の gpu を放置すると「tp=1 なのに 2 枚 layer split」で起動 / 計測される
       (2026-11-16 実害: gpu:[0,1] + --tp 1)。Hy4-Flash は auto を導出 (枚数を焼くと
       最大の同一 GPU グループを狭めてしまう)。保存は cf-go の tpFromGpus が担う */
    cfg.tp = { key: "gpu_split", flag: "gpu", config: true, label: "GPU の使い方", short: "GPU",
               hint: W.cfgArgs.tp_auto
                 ? "使うカードを選びます。選んだ全カードで Tensor Parallel を構成します (--tp N。エキスパートが VRAM に収まらない分は CPU レーンで計算)。layer split (--tp auto) は Blackwell + PCIe 環境で GPU 間コピーがデータを壊すため使いません"
                 : (W.cfgArgs.tp_ok
                   ? "使うカードを選びます。Tensor Parallel は枚数から自動で決まります。公式仕様と同じく最大 2 です。最終的な値はキャリブレーションで実測して決めます"
                   : "2 枚以上なら layer split でモデルを分け、より多くのエキスパートを VRAM/RAM に保持できます"),
               opts: [], cur: v => v, tpFromGpus: W.cfgArgs.tp_ok === true,
               tpAuto: W.cfgArgs.tp_auto === true };
    if (W.cfgArgs.family === "ik2")
      cfg.tp.hint = "最大 2 枚まで (Linux のみ。エキスパート分割: 大きいカードが密重みとキャッシュを持ち、2 枚目が残りのエキスパートを持ちます。1 枚で全エキスパートが収まるなら 1 枚の方が速いです)";
  }
  /* Strata の家系別質問出し分け (サーバーの _strata_config_family と同じ見立て):
     --kv は Flash-Next 系だけ (own-path Qwen3.6 / Hy4-Flash / Inkling-2-Mini は
     エンジン固有 — 純正 setup も「Flash-Next settings」と warn する)。
     Hy4-Flash は --parallel 非対応 (strata-hy4 は 1 リクエストずつ)。
     Inkling-2-Mini は 1..64 スロット対応 (CF_PAR の 1-8 はその有効部分集合) */
  if (W.backend === "strata" && W.cfgArgs.family) {
    if (W.cfgArgs.kv_ok === false) delete cfg.kv;
    if (W.cfgArgs.family === "hy4-flash") delete cfg.par;
  }
  /* 設定先行フロー: コンテキスト長を ② の面板で選んだ経路はセットアップが
     config に書くので ③ で二重に聞かない。済みモデル採用 (config 無し) は
     ② で選んでいないので ③ で聞く (tableCtxPick — profile モードは ② が
     済みモデル一覧だけでコンテキスト選択が無いため、ここで聞かないと
     選ぶ画面がどこにも無くなる) */
  if (W.preJob && mdTableBackend() && !W.tableCtxPick) delete cfg.ctx;
  let ctxCs = null;   // ③ で ctx を聞く経路の家系ホワイトリスト (保存値の検証用)
  if (W.preJob && mdTableBackend() && W.tableCtxPick && cfg.ctx && W.tableReq) {
    /* 選択肢は ② の面板と同じホワイトリスト (モデル別 contexts = Hy4-Flash /
       GLM-5.3 (744B)、無ければ家系 contexts / max_context)。
       一覧外の値はセットアップジョブ (build_argv) が拒否するので出さない。
       既定 = 純正の推奨 (rec_context — ② が tableReq に控えた値) */
    const st = mdT();
    const fam = (st.families || {})[W.tableReq.family] || {};
    const md = (fam.models || {})[W.tableReq.model] || {};
    const maxc = Number(fam.max_context) || 524288;
    const src = (md.contexts || []).length ? md.contexts
              : ((fam.contexts || []).length ? fam.contexts : (st.contexts || []));
    const cs = (src.length ? src : [8192, 32768, 65536, 131072, 204800, 262144])
      .filter(c => Number(c) <= maxc);
    if (cs.length) {
      cfg.ctx = { ...cfg.ctx, opts: cs.map(c => [String(c), CF_TOK(c), ""]) };
      ctxCs = cs.map(Number);
    }
  }
  // GPU の使い方 (strata / maya の layer split 系) は純正と同じく usable 2 枚以上のときだけ質問する。
  // 選択肢は検出カードから組み立てる (単一カード / 全カード layer split / まかせる)
  if (cfg.tp && cfg.tp.flag === "gpu") {
    const cards = W.cfgArgs.gpus || [];
    const opts = [["auto", "任せる", ""]];
    cards.forEach(i => opts.push([String(i), `GPU ${i} のみ`, ""]));
    if (cards.length >= 2 && W.cfgArgs.gpu_multi !== false
        && !(W.cfgArgs.gpu_max && cards.length > W.cfgArgs.gpu_max))
      opts.push([cards.join(","), `全カード共有 ${cards.join(",")} — ${cfg.tp.tpAuto ? "tensor parallel" : "layer split"}`, ""]);
    cfg.tp = { ...cfg.tp, opts };
  }
  // basalt の GPU の使い方: 選択肢は /api/system の検出結果から (2 枚以上のときだけ質問)
  if (cfg.tp && cfg.tp.gpusFrom === "system") {
    const idx = W.sysGpus.map(g => String(g.index));
    /* v0.7.0 は gpu "auto" を拒否する (parse_gpu_spec は番号 / 一覧 / all だけ)。
       既定は 1 枚 (GPU 0) — 複数カードはエンジンが gpu-mode を必須にし、家系ごとに
       受け入れる方式 / 枚数が違う (Qwen4-35B-A3B は peer で 2 枚目が落ちるなど)。
       既定を all+peer にすると 2 枚環境の Qwen4-35B-A3B がそのまま exit 1 になった
       (2026-12-07 報告: セットアップで作成しても起動できない) ので、単一カードを
       先頭 (既定) に置き、全カード / 一覧は明示選択にする。 */
    const opts = idx.slice(0, 1).map(i => [i, `GPU ${i} のみ`, "既定"]);
    idx.slice(1).forEach(i => opts.push([i, `GPU ${i} のみ`, ""]));
    opts.push(["all", "全カード (all)", ""]);
    if (idx.length >= 2) opts.push([idx.join(","), `${idx.join(",")} — 先頭がメイン`, ""]);
    cfg.tp = { ...cfg.tp, opts };
  }
  /* Strata / Maya のエンジン値: config の parallel (Strata: VRAM 予算判定 / Maya: args の
     --parallel) と純正公式の rec_context。config 名から家系/モデルを復元するので、
     ページリロード後でも同じ推奨が出る。 */
  W.cfgEngine = null;
  if (W.backend === "strata" || W.backend === "maya") {
    const isMaya = W.backend === "maya";
    const st = await (isMaya ? loadMaya() : loadStrata());
    if (W.preJob && W.tableReq) {
      // config はまだ無い: ② で選んだモデルの純正推奨コンテキストだけ使う
      // (並列数はユーザーがここで決める — セットアップジョブに渡す)
      const f = (st.families || {})[W.tableReq.family] || {};
      const d = (f.models || {})[W.tableReq.model] || {};
      W.cfgEngine = { parallel: null, recContext: Number(d.rec_context) || null };
    } else {
      // 専用コピー (data/launch/<backend>-<slug>-<uuid8>.json) は source_config で
      // 元の installer config 名を引く (純正表の parallel / rec_context 突合用)
      const cfgName = String(W.cfgArgs.source_config || String(v.config || "").split("/").pop());
      const c = (st.configs || []).find(x => x.name === cfgName);
      let recCtx = null;
      for (const f of Object.values(st.families || {})) {
        for (const [m, d] of Object.entries(f.models || {})) {
          const key = isMaya ? String(d.config || "")
                             : "strata-" + String((f.tag || "") + m).toLowerCase() + ".json";
          if (cfgName && cfgName === key) recCtx = Number(d.rec_context) || null;
        }
      }
      const jp = (W.job || {}).result || {};
      W.cfgEngine = { parallel: Number((c || {}).parallel) || Number(jp.parallel) || null,
                      recContext: recCtx };
    }
  }
  /* freetoken-fork: 家系別の質問出し分けと推奨 (docs/models.md 表が正)。
     PLE 非搭載と判明しているモデル (Inkling 等) には PLE 配置を聞かない。
     表に無い不明 repo は質問を残す (保守側 — PLE 搭載かも知れない)。 */
  if (W.backend === "freetoken-fork") {
    W.ftModel = ftModelInfo(W.dlReq, W.job, W.mdList, (p.values || {}).model_path, mdLocal);
    if (W.ftModel.known && !W.ftModel.ple) delete cfg.ple;
    if (W.ftModel.inkling) {
      /* Inkling: GGML カーネル質問 + 複数 GPU 方式 (2 枚以上で TP / layer split。
         1 枚しか検出できなければ GPU 質問は出さない — Inkling は最大 2 枚) */
      if ((W.sysGpus || []).length >= 2) {
        cfg.tp = { key: "gpu_mode", label: "複数GPUの方式", short: "GPU", inkGpus: true,
          hint: "2枚の使い方です。TP=エキスパートをカード間で分割 (VRAM節約・層ごとにallreduce) / layer split=各カードが半数の層を計算 (重みは両カードに複製・境界で活性を受け渡し、FREETOKEN_LAYER_SPLIT=1)。どちらも --tp-size 2 です。DSpark drafter は1枚専用",
          opts: [["1", "1枚", ""], ["tp", "TP (2枚)", ""], ["split", "Layer split (2枚)", ""]], cur: v => v };
      } else delete cfg.tp;
    } else delete cfg.kern;
    if (W.ftModel.ernie) {
      /* ERNIE 5.5: KV は bf16 固定 (pool が量子化形式を持たない — --kv-cache-dtype は
         起動時に拒否)・TP=1 専用 (MXFP4 エキスパートは offload 専用)。両質問とも出さない。
         ctx には全履歴 DSA slab の予算注意を足す (fork docs/models.md の Notes)。 */
      delete cfg.kv; delete cfg.tp;
      if (cfg.ctx) cfg.ctx = { ...cfg.ctx,
        hint: cfg.ctx.hint + "。ERNIE 5.5: DSA 層の全履歴 slab が約8.4KB/token (1M ≒ slab だけで 8.4GiB) — 長コンテキストは KV 総量 (--num-tokens) の予算取りが必要です" };
    }
  }
  /* basalt: 家系ごとに --kv の受け入れ値と --max-context の上限が違う (エンジンは起動時に
     不正値を拒否して「no model passed its checks」で落ちる)。② で選んだモデルから家系を
     判定し、選択肢そのものを出し分ける — 選べるのに起動しない選択肢を残さない。 */
  if (W.backend === "basalt") {
    W.bsModel = bsModelInfo(W.dlReq, W.job, W.mdList, (p.values || {}).model, mdLocal);
    const kvOk = W.bsModel.kv;
    /* 1 系列専用の家系 (GLM-5.3-Flash / Mistral 5 Nano) は --max-running を拒否する */
    if (cfg.par && BS_SINGLE_SEQ.has(W.bsModel.family)) delete cfg.par;
    /* PLE 表を持たない家系 (Inkling / Gemma / ERNIE / Qwen3.8-27B / Qwen3.6 / GLM) と、
       搭載だが表サイズの出典が無い家系 (DeepSeek-V4.1) は質問を出さない — 前者に
       --ple-io を渡すとエンジンが起動を拒否する。家系不明 (手入力 repo) も聞かない。 */
    if (cfg.ple && !W.bsModel.pleGiB) delete cfg.ple;
    else if (cfg.ple) {
      /* 表 + 64GiB 余白が RAM に載る PC では ram を強制し、SSD (direct) を選ばせない —
         direct は 4 KiB ランダム読みを 256 スレッドで発行し、長いプロンプトで
         --stall-seconds 60 秒に掛かって stall 停止する実測がある (2026-12-12 Qwen4-35B-A3B)。
         載らない PC では ram を渡すと起動時に確保できず落ちるので、従来どおり両方出す。 */
      const pleRam = !!(W.hw && W.hw.ramGiB >= W.bsModel.pleGiB + 64);
      cfg.ple = { ...cfg.ple,
        opts: pleRam ? [["ram", "RAM に取り込む", "推奨"]] : CF_PLE_BS,
        hint: `PLE n-gram テーブル (このモデル約${W.bsModel.pleGiB}GiB) の読み出し方です。`
            + (pleRam
              ? "この PC は表を RAM に載せられるため RAM 取り込みに固定します (SSD からの 4 KiB ランダム読みは"
                + "長いプロンプトで 60 秒 stall 停止を招くため選択できません)"
              : "RAM に表分の空きが無いため、SSD から行単位に読む既定のままでも構いません"
                + " (長いプロンプトで stall するときは --stall-seconds を上げてください)") };
    }
    if (cfg.kv && kvOk) {
      /* ② で家系を乗り換えたときに残った不相応な保存値 (Hy4-flash に q4_0 等) は
         「現在の値」として据え置かず、推奨へ戻す (エンジンが起動を拒否する値) */
      cfg.kvBase = kvOk;
      cfg.kv = { ...cfg.kv,
        hint: `このモデル (${W.bsModel.family}) が受け付ける KV 形式: ${kvOk.join(" / ")} — `
            + "fp16 = 品質優先 / 圧縮形式 = VRAM 節約。他系統の形式はエンジンが起動を拒否します",
        opts: kvOk.map((x, i) => [x, x, i === 0 ? "既定" : ""]) };
    }
    if (cfg.ctx) {
      const cap = W.bsModel.ctxMax || 1048576;
      const fit = cfg.ctx.opts.filter(o => Number(o[0]) <= cap);
      if (fit.length && fit.length !== cfg.ctx.opts.length) {
        cfg.ctx = { ...cfg.ctx, opts: fit,
          hint: cfg.ctx.hint + ` — このモデルの学習長は ${CF_TOK(String(cap))} まで (超える長さは --rope-scaling yarn が要り、エンジンが拒否します)` };
      }
      if (W.bsModel.family === "museglimmer") {
        cfg.ctx = { ...cfg.ctx,
          hint: cfg.ctx.hint + " — Muse Glimmer 1.5 は 24GB 級 1 枚だと 1M が VRAM に収まらない場合があるため、1M を使うときは 2 枚 split を推奨します" };
      }
    }
    /* 家系が受け入れる gpu-mode だけ出す (範囲外はエンジンが起動を拒否する —
       GLM-5.2B は split 拒否、Qwen4-35B-A3B は peer で 2 枚目が「would hold
       nothing」で exit 1 になる実測 2026-12-07)。家系不明 (qwen35moe / gemma4 /
       手入力 repo) は従来どおり両方式出す — 既定は単一カードなので間違って
       選んでも明示選択になる。 */
    if (cfg.tp && cfg.tp.gpuMode) {
      const gm = BS_GPU_MODE[W.bsModel.family] || { peer: 8, split: 8 };
      const gopts = [];
      if (gm.peer) gopts.push(["peer", `peer — メイン+補助 (最大${gm.peer}枚)`, ""]);
      if (gm.split) gopts.push(["split", `split — 層を分割 (最大${gm.split}枚)`, ""]);
      if (gm.tensor) gopts.push(["tensor", `tensor — 全層を並列分割 (最大${gm.tensor}枚)`, ""]);
      cfg.tp = { ...cfg.tp,
                 gpuMode: { ...cfg.tp.gpuMode, opts: gopts,
                   hint: "2 枚以上の GPU を使うときの共有方式です (1 枚では使いません — エンジンが拒否)。"
                       + "peer=メインが全層を実行+他カードが補助 / split=層を分割 / tensor=全層を 2 枚で並列分割。"
                       + `このモデル (${W.bsModel.family || "系統不明"}) の受け入れ: ${gopts.map(o => o[0]).join(" / ")}` } };
    }
  }
  /* 実際に描画する質問セットを記録する: 保存 (cf-go) / 推奨タグ / 補足は
     この出し分け込みの定義を使う (RUNCFG の静的定義だと Maya GLM で
     「GPU の使い方」の選択を --tp として書いてしまう) */
  W.cfgRendered = cfg;
  /* 検出環境の要約は ⓘ の根拠として見せる。GPU が読めない環境では「推奨なし」を正直に出す */
  const hwLine = W.hw
    ? `この PC: ${hwSummary(W.hw)}\n推奨はこのスペックと選択中の並列数からの上限目安です。VRAM は LLM 専用前提です。最終的な値はキャリブレーションで実測して決めます`
    : "GPU を検出できませんでした。環境ベースの推奨は表示しません。環境に合わせて選んでください。キャリブレーションで実測できます";
  setInfo("#cf-info", "キャリブレーションはこの設定で計測します。後からダッシュボードでも変更できます。\n" + hwLine);
  $("#cf-sub").innerHTML = (W.cfgProfNew ? "新しい起動プロファイル <b>" : "プロファイル <b>")
    + esc(p.name) + "</b> に保存します。"
    + (W.preJob ? "この後、接続設定 → ダウンロード / セットアップの順に進みます。" : "");
  const nmEl = $("#cf-name");
  if (nmEl && document.activeElement !== nmEl) nmEl.value = p.name || "";
  const parts = [];
  /* 現在値 (保存値優先) を先に集める — 推奨計算とプリフィルが同じ源を使う */
  const curs = {};
  for (const id of CF_ORDER) {
    const sec = cfg[id]; if (!sec) continue;
    curs[id] = String(v[sec.key] ?? "")
      || (sec.config ? String(W.cfgArgs[sec.flag] || "") : "");
    if (W.backend === "llm-server" && id === "kv" && !curs[id] && v.kv_cache_dtype) {
      const legacy = String(v.kv_cache_dtype).trim().toLowerCase();
      curs[id] = legacy === "fp8" ? "int8" : (legacy === "fp16" ? "f16" : String(v.kv_cache_dtype).trim());
    }
  }
  /* Inkling の GPU 方式 / カーネルは values でなく tp_size + env が正 — 現在値を復元 */
  if (cfg.tp && cfg.tp.inkGpus) {
    const t = String(v.tp_size || "");
    curs.tp = t === "2" ? (((p.env || {}).FREETOKEN_LAYER_SPLIT === "1") ? "split" : "tp")
              : (t === "1" ? "1" : "");
  }
  if (cfg.kern) curs.kern = (p.env || {}).FREETOKEN_GGML_BACKEND === "vulkan" ? "vulkan" : "cuda";
  /* 家系ホワイトリスト外の保存値 (③ 保存後に ② で家系を乗り換えた等) は
     セットアップジョブへ送れない — ② が控えた推奨へ戻してプリフィルする */
  if (ctxCs && curs.ctx && !ctxCs.includes(Number(curs.ctx)))
    curs.ctx = String((W.tableReq || {}).context || "");
  // perUser 項目は保存値 (合計) を並列数で割って 1 人あたりとして見せる。
  // 並列数の初期値は保存値、無ければ環境ベースの推奨 (フォーム描画前なので DOM を使わない)
  const parInit = (() => {
    if (!cfg.par) return 1;
    const s = parseInt(curs.par, 10);
    if (Number.isFinite(s) && s > 0) return s;
    /* strata / maya: 並列数の既定は作られた config の parallel (Strata: エンジンが VRAM
       予算で決めた値 / Maya: args の --parallel)。config に無い = 純正既定の 1。
       全局推奨の 4 を焼くと 24GB で 4 スロット起動失敗 (qwen36 131072 = 5.56 GiB/スロット、
       2026-11-09 実測) */
    if (W.backend === "strata" || W.backend === "maya") {
      const jp = (W.job || {}).result || {};
      return Number((W.cfgEngine || {}).parallel) || Number(jp.parallel) || 1;
    }
    const r0 = cfRecommend(W.backend, W.hw, cfSelFrom(curs, 1), W.cfgEngine, cfCtxList(), (W.backend === "basalt" ? W.bsModel : W.ftModel));
    return parseInt((r0.par || {}).v, 10) || parseInt((cfg.par.opts[0] || ["1"])[0], 10) || 1;
  })();
  const recs = cfRecommend(W.backend, W.hw, cfSelFrom(curs, parInit), W.cfgEngine, cfCtxList(), (W.backend === "basalt" ? W.bsModel : W.ftModel));
  /* basalt: 保存値がこの家系の --kv 受け入れ値に無い (② で Hy4-flash 等に乗り換えた) ときは
     推奨へ戻す。「現在の値」として残すとそのまま起動され、エンジンが拒否する */
  if (cfg.kvBase && curs.kv && cfg.kvBase.indexOf(curs.kv) < 0)
    curs.kv = String((recs.kv || {}).v || cfg.kvBase[0]);
  for (const id of ["ctx", "out", "kv", "moe", "ple", "kern", "tp", "par", "vis"]) {
    const sec = cfg[id]; if (!sec) continue;
    if (sec.flag === "gpu" && (W.cfgArgs.gpus || []).length < 2) continue;  // 純正同じく2枚以上でだけ聞く
    if (sec.gpusFrom === "system" && (W.sysGpus || []).length < 2) continue;
    const stored = curs[id];
    const perNum = sec.perUser ? Math.round(Number(stored) / parInit) : NaN;
    let cur = (sec.perUser && stored && Number.isFinite(perNum)) ? String(perNum) : stored;
    // 並列数は未保存なら parInit (strata はエンジン値) を現在の値として見せる
    if (id === "par" && cur === "") cur = String(parInit);
    // 未設定の項目は環境ベースの推奨をプリチェック (推奨が無ければ先頭。
    // GPU 不明の KV はエンジンにまかせる auto)。何も選まずに保存して値が
    // 空になる状態を防ぐ
    const recV = (recs[id] || {}).v || "";
    const def = cur === "" ? ((sec.opts.some(o => o[0] === recV) ? recV : "")
                              || (id === "kv" && !W.hw && sec.opts.some(o => o[0] === "auto") ? "auto" : "")
                              || (sec.opts[0] || [""])[0]) : null;
    // 選択肢が 2つ以上の設定はプルダウンにまとめる (画面を縦に伸ばさない)。
    // 表示は数値と単位だけにし、data-t1 にサマリーへ使う短い名称を持たせる。
    // data-base / data-tag は cfApplyRec が「 · 推奨」タグを付け替えるための土台
    let rows = sec.opts.map(o => {
      const sel = cur ? cur === o[0] : o[0] === def;
      return `<option value="${esc(o[0])}"${sel ? " selected" : ""}`
        + ` data-t1="${esc(o[1])}" data-base="${esc(o[1])}" data-tag="${esc(o[2] || "")}">${esc(o[1])}`
        + (o[2] ? ` · ${esc(o[2])}` : "") + "</option>";
    }).join("");
    if (cur && !sec.opts.some(o => o[0] === cur)) {
      // 選択肢に無い既存値 (手動設定や、合計でしか書かれない値) はそのまま維持。
      // data-raw は「JSON の値を据え置く」意味なので保存時に並列数を掛けない。
      // 並列数は未保存でも parInit (エンジン値など) を現在の値として据え置く
      const kept = stored || cur;
      const t = esc(sec.cur ? sec.cur(sec.perUser ? cur : kept)
                            : (sec.perUser ? CF_TOK(cur) : kept));
      rows = `<option value="${esc(kept)}" selected data-t1="${t}"`
        + (sec.perUser ? ' data-raw="1"' : "") + `>${t} · 現在の値</option>` + rows;
    }
    // 見出しはフローティングラベルが兼ねる。長い説明はラベルの ⓘ に畳み、
    // group 内は「選択 (+ perUser の生きた 1 行)」だけにする
    parts.push(`<div class="cf-group">`
      + `<div class="field sel-fixed"><select id="cf-${id}" data-name="${esc(id)}">${rows}</select>`
      + `<label for="cf-${id}">${esc(sec.label)} ${infoBtn(sec.hint || "", `cf-${id}-info`)}</label></div>`
      + `<div class="cf-hint" id="cf-${id}-hint"></div></div>`);
    /* basalt: 2 枚以上の GPU を指すなら gpu-mode が必須 (エンジンは gpu-mode 無しで
       複数カードを拒否する)。カード選択の直後に共有方式を聞く。
       1 枚のカードを選ぶと gpu-mode はエンジンが拒否するため、保存時に書かない。 */
    if (sec.gpuMode && (W.sysGpus || []).length >= 2) {
      const gm = sec.gpuMode;
      const gcur = String(v[gm.key] ?? "");
      const gdef = gcur === "" ? ((gm.opts[0] || [""])[0]) : null;
      const grows = gm.opts.map(o => {
        const sel = gcur ? gcur === o[0] : o[0] === gdef;
        return `<option value="${esc(o[0])}"${sel ? " selected" : ""}`
          + ` data-t1="${esc(o[1])}" data-base="${esc(o[1])}" data-tag="${esc(o[2] || "")}">${esc(o[1])}`
          + (o[2] ? ` · ${esc(o[2])}` : "") + "</option>";
      }).join("");
      parts.push(`<div class="cf-group">`
        + `<div class="field sel-fixed"><select id="cf-gpumode" data-name="gpumode">${grows}</select>`
        + `<label for="cf-gpumode">${esc(gm.label)} ${infoBtn(gm.hint || "", `cf-gpumode-info`)}</label></div>`
        + `<div class="cf-hint" id="cf-gpumode-hint"></div></div>`);
    }
  }
  $("#cf-groups").innerHTML = parts.join("");
  cfSyncHints();
  $("#cf-err").classList.add("hidden");
}
$("#cf-groups").addEventListener("change", e => {
  const inp = e.target.closest("input");
  if (inp && inp.type === "radio") {
    document.querySelectorAll(`#cf-groups input[name="${inp.name}"]`).forEach(i =>
      i.closest(".opt").classList.toggle("sel", i.checked));
  }
  cfSyncHints();   // 選択変更 → 1人あたり/KV合計の補足と「 · 推奨」タグ・根拠も追従させる
});
// PUT はドキュメント全体を置き換えるため、保存のたびにサーバーの最新を再取得して
// 土台にする。古い W.calProfile のまま PUT すると、前の保存で書き込まれた
// model_path / config (起動JSON) が黙って消える (2026-10-30 の起動失敗の実害)。
async function refreshProf(p) {
  try {
    const profs = await api("/api/profiles");
    const cur = (profs || []).find(x => x.id === p.id);
    if (cur) { W.calProfile = cur; return cur; }
  } catch { /* 取れなければ手元のオブジェクトで保存を続ける */ }
  return p;
}
$("#cf-go").addEventListener("click", async () => {
  const p0 = W.calProfile;
  if (!p0) { renderCal(); go("s-cal"); return; }
  const p = await refreshProf(p0);
  const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
  const err = $("#cf-err");
  err.classList.add("hidden");
  const vals = { ...(p.values || {}) };
  const on = p.on ? { ...p.on } : null;
  const env = { ...(p.env || {}) };
  const chosen = [];
  const updates = {};   // config args への書き戻し (strata/maya の ctx/kv/tp)
  const par = cfParNow();   // 一人あたり項目が合計を書き込むときに使う並列数 (フォームの選択)
  for (const id of ["ctx", "out", "kv", "moe", "ple", "kern", "tp", "par", "vis"]) {
    const sec = cfg[id]; if (!sec) continue;
    const el = document.querySelector(`#cf-groups select#cf-${id}`);
    if (!el || !el.value) continue;
    const opt = el.selectedOptions[0];
    const raw = !!(opt && opt.dataset.raw === "1");
    /* env 書き込み質問 (GGML カーネル): values でなくプロファイル env へ */
    if (sec.envKey) {
      env[sec.envKey] = el.value;
      chosen.push((sec.short || sec.label.split(" ")[0]) + " "
        + ((opt && opt.dataset.t1) || el.value));
      continue;
    }
    /* Inkling 複数 GPU 方式: --tp-size と FREETOKEN_LAYER_SPLIT を導出 */
    if (sec.inkGpus) {
      vals.tp_size = el.value === "1" ? "1" : "2";
      if (on) on.tp_size = true;
      if (el.value === "split") env.FREETOKEN_LAYER_SPLIT = "1";
      else delete env.FREETOKEN_LAYER_SPLIT;
      chosen.push((sec.short || sec.label.split(" ")[0]) + " "
        + ((opt && opt.dataset.t1) || el.value));
      continue;
    }
    // perUser (一人当たり設定) は JSON へ 合計 = 1人あたり × 並列数 を書く
    // (--num-tokens は全員で共有する KV 総量で、そのままだと 1 人あたりは並列数分で割れる)。
    // data-raw = 「現在の値をそのまま維持」を選ぶので掛けない
    const per = sec.perUser ? parseInt(el.value, 10) : NaN;
    vals[sec.key] = (sec.perUser && !raw && Number.isFinite(per)) ? String(per * par) : el.value;
    if (on) on[sec.key] = true;
    if (sec.config && sec.flag) updates[sec.flag] = vals[sec.key];
    /* basalt: 2 枚以上の GPU を指したら gpu-mode を必ず書く (エンジンは gpu-mode 無しで
       複数カードを拒否する)。1 枚のカードを選んだときは gpu-mode を書かない
       (エンジンが「1 枚 + mode」を拒否するため)。 */
    if (sec.gpuMode && (W.sysGpus || []).length >= 2) {
      const gsel = String(vals[sec.key] || "").trim();
      const ncards = gsel === "all" ? (W.sysGpus || []).length
                 : (gsel ? gsel.split(",").filter(x => x.trim() !== "").length : 0);
      const gmEl = document.querySelector("#cf-groups select#cf-gpumode");
      const gmv = gmEl ? gmEl.value : "";
      if (gmv && ncards >= 2) {
        vals[sec.gpuMode.key] = gmv;
        if (on) on[sec.gpuMode.key] = true;
        chosen.push(sec.gpuMode.label.split(" ")[0] + " " + gmv);
      } else {
        // 1 枚 (または未選択) なら gpu-mode を残さない (エンジンが 1 枚+mode を拒否)
        delete vals[sec.gpuMode.key];
        if (on) delete on[sec.gpuMode.key];
      }
    }
    /* Maya DS4 / MM3-EXL3: --tp は GPU 選択から導出 (純正 maya.py と同じ min(2, 枚数))。
       auto = 現状のカード構成 (config の gpu、無ければ全 usable) を維持する。
       Hy4-Flash (tpAuto): 選択カード全部の --tp N (tensor parallel) を書く。auto を書くと
       2 枚で layer split になり、その GPU 間 P2P 活性コピーが Blackwell + PCIe PHB 環境で
       データを壊す (2026-11-21 実測: layer split 乱码 / --tp 2 正常。TP は host 経由 sum) */
    if (sec.tpFromGpus) {
      const g = String(vals[sec.key] || "auto").trim();
      const cur = String(W.cfgArgs.gpu || "auto").trim();
      const base = g !== "auto" ? g : (cur !== "auto" ? cur : (W.cfgArgs.gpus || []).join(","));
      const n = Math.max(1, base.split(",").filter(x => x.trim() !== "").length);
      vals.tp = sec.tpAuto ? String(n) : String(Math.min(2, n));
      if (on) on.tp = true;
      updates["--tp"] = vals.tp;
    }
    chosen.push((sec.short || sec.label.split(" ")[0]) + " "
      + ((opt && opt.dataset.t1) || el.value)
      + (sec.perUser && !raw ? `×${par}並列` : ""));
  }
  // モデル未決定のプロファイルは今回ダウンロードしたモデルを指す。ページ
  // リロードで W.job を失ってもインストール履歴 (jobs) から復元する。新規
  // プロファイルでモデルなしを保存すると --model-path 無しで起動不能になる
  // ため、解決できなければ保存せず前に戻す (2026-10-30 の実害の再発防止)。
  const modelKey = cfg.model === true ? "model_path" : (cfg.model || "model_path");
  /* Strata は kind=install / phase=model の「モデル構成」ジョブが result.config で
     strata-<model>.json へのパスを返す (他バックエンドは kind=download の result.path) */
  const okJob = x => x.status === "done" && x.backend === W.backend
    && (x.kind === "download" || (x.kind === "install" && x.phase === "model"));
  const pickMp = x => String((x.result && (x.result.config || x.result.path)) || x.local_dir || "");
  /* 設定先行フロー: モデル / config はジョブ完了時に紐付ける (bindSetupResult /
     bindDownloadResult)。③ の回答は pendingUpdates に溜めておき、ここでガードしない。
     「あとでする」(modelSkipped) はモデルなし完了を許す (後でプロファイル編集) */
  if (W.preJob) {
    W.pendingUpdates = updates;
    /* コンテキスト (済みモデル採用で ③ が聞いた経路): 回答をセットアップジョブへ
       渡す — ジョブ後の書き戻しだけだと、純正 setup が推奨値に対して計算した
       rope scaling / KV 予約などがズレた config になる */
    if (W.tableCtxPick && W.tableReq && vals.max_context)
      W.tableReq.context = parseInt(vals.max_context, 10) || W.tableReq.context;
    W.setupGpus = String(vals.gpu_split || "");        // layer split 回答 → セットアップの --gpus
    W.setupParallel = parseInt(vals.parallel, 10) || 0; // Maya → セットアップの --parallel
  }
  if (!W.preJob && cfg.model && !String((p.values || {})[modelKey] || "").trim()) {
    let mp = "";
    const j = W.job;
    if (j && okJob(j)) mp = pickMp(j);
    if (!mp) {
      try {
        const ins = await api("/api/installs");
        const done = ((ins && ins.jobs) || []).filter(okJob);
        const dj = done[done.length - 1];
        if (dj) mp = pickMp(dj);
      } catch { /* 履歴が取れなければ空のまま */ }
    }
    mp = await resolveBasaltPack(mp, (W.job || {}).repo_id);
    mp = (await resolveGgufFile(mp, (W.job || {}).allow_patterns)).path;
    if (mp) {
      vals[modelKey] = mp;
      if (on) on[modelKey] = true;
      chosen.push("モデル " + mp.split("/").pop());
    } else if (W.cfgProfNew) {
      err.textContent = "モデルがまだ決まっていません。前に戻ってモデルをダウンロードしてください";
      err.classList.remove("hidden");
      return;
    }
  }
  /* Strata: serve/server.py の --engine 既定は mock (スクリプト付きテストエンジン)。
     ウィザードが作るプロファイルは常に実エンジンを意味するので、未設定ならここで
     埋める — 埋めないと「起動するとモックが来る」(2026-11-09 報告) */
  if (W.backend === "strata" && !String(vals.engine || "").trim()) {
    vals.engine = "strata";
    if (on) on.engine = true;
  }
  if (W.backend === "llm-server") {
    applyLlmServerDefaults(vals, on, String(vals.model || ""));
  }
  // プロファイル名 (既定はモデル名で既に入力済み。空なら元の name を維持)
  const nmEl = $("#cf-name");
  const newName = (nmEl && nmEl.value.trim()) || p.name;
  const body = { name: newName, backend: p.backend, values: vals, on,
    extra_args: p.extra_args || "", env, cwd: p.cwd || "", command: p.command || "",
    custom_only: !!p.custom_only, note: p.note || "", simple_visible: !!p.simple_visible };
  const btn = $("#cf-go");
  btn.disabled = true;
  try {
    await api(`/api/profiles/${p.id}`, { method: "PUT", body });
    if (W.preJob) {
      // 設定先行フロー: config / 起動 JSON の再生成・書き戻しはモデルができた
      // ジョブ完了後 (bindSetupResult / bindDownloadResult) に行う
    } else if (cfg.regen === "config-args") {
      // strata/maya: エンジン本体のノブは config の args が正。保存後に書き戻す
      // (起動もキャリブレーションもこの config を読む)
      if (Object.keys(updates).length)
        await api(`/api/profiles/${p.id}/config-args`, { method: "POST", body: { updates } });
    } else if (cfg.regen) {
      // 調整と起動は JSON を正として読むため、保存後は必ず再生成する
      // (basalt は basalt_config.json、それ以外は従来の起動 JSON)
      await api(`/api/profiles/${p.id}/${cfg.regen === "config-json" ? "config-json" : "launch-json"}`,
                { method: "POST" });
    }
    p.name = newName;
    await refreshProf(p); // config (起動JSON) 込みの最新を次のステップへ渡す
    W.summary.push({ ok: true, t: "稼働設定を保存しました — " + chosen.join(" · ") });
    renderNet(); go("s-net");
  } catch (e) {
    err.textContent = "保存に失敗しました: " + e.message;
    err.classList.remove("hidden");
  } finally { btn.disabled = false; }
});

/* ---------------------------------------------------------------- 3: 接続設定 */
async function renderNet() {
  const p = W.calProfile;
  if (!p) { renderCal(); go("s-cal"); return; }
  const v = p.values || {};
  const hs = $("#nt-host"), ps = $("#nt-port"), ks = $("#nt-key");
  let dPort = "";
  if (!String(v.port || "").trim()) {
    try {
      if (!W.backends) {
        const st = await api("/api/state");
        W.backends = (st && st.backends) || [];
      }
      const b = (W.backends || []).find(x => x.id === W.backend);
      dPort = (b && b.default_port) ? String(b.default_port) : "";
    } catch { /* 既定ポートが取れなければ空欄 */ }
  }
  if (document.activeElement !== hs) hs.value = String(v.host || "0.0.0.0");
  if (document.activeElement !== ps) ps.value = String(v.port || dPort || "");
  if (document.activeElement !== ks) ks.value = String(v.api_key || "");
  /* 設定先行フローでは ④ が最後の質問 — 保存したら DL / セットアップを開始する
     («あとでする» でモデルなしのときは開始せず調整へ) */
  const willJob = W.preJob && !W.modelSkipped;
  $("#nt-go").textContent = willJob
    ? (W.tableReq ? "保存してセットアップを開始" : "保存してダウンロードを開始")
    : "保存して次へ";
  $("#nt-sub").textContent = "プロファイル「" + p.name + "」に保存します。"
    + (willJob ? " この後、モデルのダウンロード / セットアップを開始します。" : "");
  setInfo("#nt-info", "サーバーの待ち受け先と API キーです。後からダッシュボードでも変更できます。"
    + (willJob ? "\nダウンロード / セットアップは完了まで時間がかかります。" : ""));
  $("#nt-err").classList.add("hidden");
}
$("#nt-go").addEventListener("click", async () => {
  const p0 = W.calProfile;
  if (!p0) { renderCal(); go("s-cal"); return; }
  const p = await refreshProf(p0); // 稼働設定で入った値+config を消さないため最新を土台に
  const err = $("#nt-err");
  err.classList.add("hidden");
  const host = $("#nt-host").value.trim();
  const port = $("#nt-port").value.trim();
  const key = $("#nt-key").value.trim();
  if (port && (!/^\d+$/.test(port) || +port < 1 || +port > 65535)) {
    err.textContent = "ポート番号は 1〜65535 の数値で入力してください";
    err.classList.remove("hidden"); return;
  }
  const vals = { ...(p.values || {}) };
  const on = p.on ? { ...p.on } : null;
  const chosen = [];
  if (host) { vals.host = host; if (on) on.host = true; chosen.push("host " + host); }
  if (port) { vals.port = port; if (on) on.port = true; chosen.push("port " + port); }
  if (key) { vals.api_key = key; if (on) on.api_key = true; chosen.push("API キー: 設定済み"); }
  if (!key && !String((p.values || {}).api_key || "").trim()) chosen.push("API キーなし (認証なし)");
  const body = { name: p.name, backend: p.backend, values: vals, on,
    extra_args: p.extra_args || "", env: p.env || {}, cwd: p.cwd || "", command: p.command || "",
    custom_only: !!p.custom_only, note: p.note || "", simple_visible: !!p.simple_visible };
  const btn = $("#nt-go");
  btn.disabled = true;
  try {
    await api(`/api/profiles/${p.id}`, { method: "PUT", body });
    const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
    // config-args (strata/maya) の host/port/key は CLI 上書きなので config 再生成は不要。
    // 設定先行フローの再生成はモデル紐付け後 (bindDownloadResult) に行う
    if (!W.preJob && cfg.regen && cfg.regen !== "config-args") {
      await api(`/api/profiles/${p.id}/${cfg.regen === "config-json" ? "config-json" : "launch-json"}`,
                { method: "POST" });
    }
    await refreshProf(p); // 再生成後の config 込み最新を後続ステップへ
    W.summary.push({ ok: true, t: "接続設定を保存しました — " + chosen.join(" · ") });
    if (W.preJob) { await startModelJob(); return; }
    renderCal(); go("s-cal");
  } catch (e) {
    err.textContent = "保存に失敗しました: " + e.message;
    err.classList.remove("hidden");
  } finally { btn.disabled = false; }
});
$("#nt-skip").addEventListener("click", async () => {
  if (W.preJob) { await startModelJob(); return; }
  renderCal(); go("s-cal");
});

/* ---------------------------------------------------------------- 2 実行: 設定の後のジョブ開始
   設定先行フローの终点: ② の選択 (dlReq / tableReq) + ③ の GPU / 並列数回答で
   DL / 純正セットアップジョブを開始する。GPU 指定はセットアップ自体に渡るので、
   エンジンビルド / 速度計測も選択カードで走る (他カードを空けておける)。 */
async function startModelJob() {
  if (!W.preJob || W.modelSkipped) { renderCal(); go("s-cal"); return; }
  // 開始済み (「もどる」で戻ってきた等): 二重 POST せず進捗 / 調整へ。
  // 対象はモデルジョブ (② の DL / モデル構成) だけ — ① インストールジョブ (done) を
  // 「モデルジョブ完了」と誤認してダウンロードをスキップしない (2026-11-16 実害:
  // 256G を選んでも POST されず調整画面へ飛んでいた)
  const mj = (W.job && W.job.id && (W.kind === "download" || W.job.phase === "model")) ? W.job : null;
  if (mj) {
    if (mj.status === "running" || mj.status === "queued") {
      if (W.kind === "download") { renderDownload(); go("s-download"); }
      else { renderProgress(); go("s-progress"); }
      startPoll(); return;
    }
    if (mj.status === "done") { renderCal(); go("s-cal"); return; }
  }
  const err = $("#nt-err");
  err.classList.add("hidden");
  try {
    let job;
    if (W.tableReq) {
      const isMaya = W.backend === "maya";
      const ep = isMaya ? "/api/installs/maya-model" : "/api/installs/strata-model";
      const body = { ...W.tableReq };
      const g = String(W.setupGpus || "").trim();
      if (g && g !== "auto") body.gpus = g;          // layer split 回答 (GLM / Qwen / MM3 GGUF / Strata)
      // Maya の並列数はセットアップに渡す (config の --parallel になり、DS4 / MM3 の
      // 推奨コンテキスト計算にも使われる)。Qwen / Hy4-Flash / Inkling 2 Mini は
      // --parallel 非対応なので送らない
      if (isMaya && W.setupParallel > 0 && W.tableReq.family !== "qwen"
          && W.tableReq.family !== "hy4" && W.tableReq.family !== "ik2")
        body.parallel = W.setupParallel;
      job = await api(ep, { method: "POST", body });
      W.kind = "install";
    } else if (W.dlReq) {
      job = await api("/api/installs/download", { method: "POST", body: W.dlReq });
      W.kind = "download";
    } else { renderCal(); go("s-cal"); return; }
    W.job = job;
    W.logCursor = 0; W.logText = "";
    W.cancelAt = 0; W.cleanupShown = false;
    if (W.kind === "download") {
      renderDownload(); go("s-download");
    } else {
      setProgChrome("ステップ 2 / 5 — モデル", `${specName(W.backend)} がモデルを準備しています`);
      renderProgress(); go("s-progress");
    }
    startPoll();
  } catch (e) {
    // 開始失敗は接続設定画面に留まってやり直せる (設定は保存済み)
    err.textContent = "開始できませんでした: " + e.message;
    err.classList.remove("hidden");
  }
}

/* ---------------------------------------------------------------- ジョブ完了後の紐付け
   設定先行フロー: ③④ で作ったプロファイルに、ジョブの成果物 (config / モデル) を
   紐付け、③ で溜めた config 書き戻し (pendingUpdates) を適用する。 */
const profBody = (p, vals, on, name) => ({
  name: name || p.name, backend: p.backend, values: vals, on,
  extra_args: p.extra_args || "", env: p.env || {}, cwd: p.cwd || "", command: p.command || "",
  custom_only: !!p.custom_only, note: p.note || "", simple_visible: !!p.simple_visible });

/* llm-server: CUDA が使える環境では --backend cuda を既定にし、選択した --context-len に
   合わせて --kv-blocks (未指定時) を自動設定する。.basalt パック (Hy4-flash 等) は CUDA 実行に
   必須の --host-experts と (存在すれば) ルーティングプロファイル --expert-profile も自動でセットする。 */
function llmServerBasaltOk(m, g) {
  const arch = String((g && g.arch) || "").trim().toLowerCase();
  if (arch) return ["hy4flash", "deepseek41", "qwen4exp"].includes(arch);
  return /(hy4|deepseek[-_.]?v?4\.?1|qwen4|qwen3\.?8)/i.test(`${(m && m.repo_id) || ""}/${(g && g.name) || ""}`);
}
window.llmServerBasaltOk = llmServerBasaltOk;

function applyLlmServerDefaults(vals, on, mp) {
  if (!String(vals.backend || "").trim()) {
    vals.backend = (W.hw && W.hw.gpus && W.hw.gpus.length) ? "cuda" : "cpu";
    if (on) on.backend = true;
  }
  const ctxN = parseInt(String(vals.context_len || ""), 10);
  if (Number.isFinite(ctxN) && ctxN > 0 && !String(vals.kv_blocks || "").trim()) {
    const bs = parseInt(String(vals.block_size || ""), 10) || 16;
    vals.kv_blocks = String(Math.ceil(ctxN / bs));
    if (on) on.kv_blocks = true;
  }
  const isBasalt = !!(mp && /\.basalt$/i.test(mp));
  const isDeepSeek41 = !!(mp && /deepseek[-_.]?v?4(?:\.1)?|deepseek41/i.test(mp));
  if (isBasalt || isDeepSeek41) {
    if (!vals.host_experts) vals.host_experts = true;
    const legacyKv = String(vals.kv_cache_dtype || "").trim().toLowerCase();
    if (!String(vals.kv || "").trim()) {
      vals.kv = legacyKv === "fp16" ? "f16"
        : (legacyKv === "f32" || legacyKv === "auto" || legacyKv === "f16" || legacyKv === "fp4"
          ? legacyKv
          : (isDeepSeek41 ? "fp4" : "int8"));
      if (on) on.kv = true;
    }
    if ("kv_cache_dtype" in vals) delete vals.kv_cache_dtype;
    if (on && "kv_cache_dtype" in on) delete on.kv_cache_dtype;
    if (!String(vals.decode_prefill_tokens || "").trim()) {
      vals.decode_prefill_tokens = "16";
      if (on) on.decode_prefill_tokens = true;
    }
    if (isBasalt && /hy4/i.test(mp)) {
      if (!String(vals.expert_profile || "").trim()) {
        const prof = (spec("llm-server") || {}).hy4_profile || "";
        if (prof) {
          vals.expert_profile = prof;
          if (on) on.expert_profile = true;
        }
      }
      const vram0 = Number((((W.hw || {}).gpus || [])[0] || {}).vramGiB) || 0;
      const ramGiB = Number((W.hw || {}).ramGiB) || 0;
      // 単一大容量 GPU (VRAM ≥ 88 GiB、例: RTX PRO 6000 96 GB) かつ中容量 RAM (< 192 GiB、例: 128 GB):
      // 全 20,992 エキスパート (77.84 GiB) が GPU VRAM に 100% 常駐するため、匿名 RAM への 78 GiB 複製
      // (stage_experts_in_ram) を省き 59 GiB Engram ページキャッシュ用の RAM を温存する
      if (vram0 >= 88 && ramGiB > 0 && ramGiB < 192 && !vals.pin_experts) {
        vals.no_stage_experts = true;
      }
      // 384 GiB 以上 RAM がある環境でのみ --stage-engram を自動有効化
      // (256 GiB 級では 78 GiB experts + 59 GiB anon + ページキャッシュが競合するため既定のバックグラウンド温めが最速)
      if (ramGiB >= 384 && !vals.stage_engram) {
        vals.stage_engram = true;
      }
    }
    if (isBasalt && /qwen4[-_.]?35b/i.test(mp)) {
      if (!String(vals.expert_profile || "").trim()) {
        const prof = (spec("llm-server") || {}).qwen4_35b_profile || "";
        if (prof) {
          vals.expert_profile = prof;
          if (on) on.expert_profile = true;
        }
      }
    } else if (isBasalt && /qwen3\.?8/i.test(mp)) {
      if (!String(vals.expert_profile || "").trim()) {
        const prof = (spec("llm-server") || {}).qwen38_fn_profile || "";
        if (prof) {
          vals.expert_profile = prof;
          if (on) on.expert_profile = true;
        }
      }
    }
    if (isDeepSeek41) {
      const gpus = (W.hw && W.hw.gpus) || [];
      const totalVramGiB = gpus.reduce(
        (s, g) => s + (Number(g.vramGiB) || (Number(g.memory_total_mib || g.vram_mib || 0) / 1024) || 0),
        0,
      );
      const ramGiB = Number((W.hw && (W.hw.ramGiB || W.hw.ram_gb || W.hw.mem_total_gb)) || 0)
        || (Number((W.hw && W.hw.ram_mib) || 0) / 1024);
      // 64 GB RAM 帯 (Env C / Env D) は 6 GiB、128-256 GB RAM 帯は Engram ページキャッシュ保護のため 16 GiB を予約
      if (!String(vals.ram_reserve_mib || "").trim()) {
        vals.ram_reserve_mib = (ramGiB > 0 && ramGiB <= 80)
          ? "6144"
          : ((ramGiB > 80 && ramGiB <= 288) ? "16384" : "4096");
        if (on) on.ram_reserve_mib = true;
      }
      // 24 GB 単 GPU (RTX 3090 等 = Env D) はドラフタの VRAM 占有を避け --spec 0 を推奨
      if (totalVramGiB > 0 && totalVramGiB <= 28 && !String(vals.spec || "").trim()) {
        vals.spec = "0";
        if (on) on.spec = true;
      }
      // context_len 未指定時は 1M context vs 1024 blocks 不整合を防ぐため実用上限と kv_blocks を自動付与
      if (!String(vals.context_len || "").trim()) {
        const defaultCtx = (totalVramGiB > 0 && totalVramGiB <= 28) ? 32768 : 65536;
        const bs = parseInt(String(vals.block_size || ""), 10) || 16;
        vals.context_len = String(defaultCtx);
        if (on) on.context_len = true;
        if (!String(vals.kv_blocks || "").trim()) {
          vals.kv_blocks = String(Math.ceil(defaultCtx / bs));
          if (on) on.kv_blocks = true;
        }
      }
    }
  }
}

/* basalt / llm-server: HF ダウンロードの result.path はスナップショット DIR。--model は .basalt
   ファイル正体なので、一覧の include (既定 pack) かキャッシュスキャンでファイルへ
   解決する (解決できなければ DIR のまま = 後続の GGUF 解決か起動時の正直なエラー) */
async function resolveBasaltPack(mp, repoId) {
  if (!mp || (W.backend !== "basalt" && W.backend !== "llm-server") || /\.(basalt|gguf)$/i.test(mp)) return mp;
  const ent = (W.mdList || []).find(m => m.repo_id === String(repoId || ""));
  const want = (ent && ent.include && ent.include[0]) || "";
  let files = [];
  try {
    const hm = await api("/api/hf-models?refresh=1");   // 取得直後でキャッシュが古い可能性
    const snap = (hm.models || []).find(m => m.snapshot === mp);
    files = ((snap && snap.basalt) || []).map(f => f.name);
  } catch { /* スキャン失敗は include で */ }
  const fname = files.includes(want) ? want : (files[0] || (/\.basalt$/i.test(want) ? want : ""));
  return fname ? mp.replace(/\/+$/, "") + "/" + fname : mp;
}

async function bindSetupResult(r) {
  /* Strata / Maya: ② セットアップジョブの config → プロファイルの --config。
     ③ の回答 (kv / tp / gpu) は config ができたここで書き戻す */
  try {
    const p = await refreshProf(W.calProfile || { id: W.cfgProfId });
    const vals = { ...(p.values || {}) };
    const on = p.on ? { ...p.on } : null;
    const cfgPath = String((r.result || {}).config || "").trim();
    if (cfgPath) { vals.config = cfgPath; if (on) on.config = true; }
    if (W.backend === "strata" && !String(vals.engine || "").trim()) {
      vals.engine = "strata"; if (on) on.engine = true;
    }
    await api(`/api/profiles/${p.id}`, { method: "PUT", body: profBody(p, vals, on) });
    const updates = W.pendingUpdates || {};
    if (Object.keys(updates).length)
      await api(`/api/profiles/${p.id}/config-args`, { method: "POST", body: { updates } });
    W.pendingUpdates = null;
    await refreshProf(p);
    W.summary.push({ ok: true, t: "モデル設定をプロファイルに紐付け、稼働設定を反映しました" });
  } catch (e) {
    W.summary.push({ ok: false, t: "モデル設定の紐付けに失敗しました: " + e.message + " — プロファイル編集から設定できます" });
  }
}

/* freetoken 系 / llama.cpp: GGUF repo の DL 成果物 (snapshot DIR) はファイルへ解決。
   DL ジョブが選んだファイル (allow_patterns) を最優先、無ければ一覧の先頭。
   DIR のまま渡すとエンジンが config.json を探して起動が落ちる */
async function resolveGgufFile(mp, patterns) {
  if (!mp || /\.(gguf|basalt)$/i.test(mp)) return { path: mp, many: false };
  if (!(W.backend === "freetoken" || W.backend === "freetoken-fork"
        || W.backend === "llamacpp" || W.backend === "llm-server"))
    return { path: mp, many: false };
  let files = [];
  try {
    const hm = await api("/api/hf-models?refresh=1");   // 取得直後でキャッシュが古い可能性
    const snap = (hm.models || []).find(m => m.snapshot === mp);
    files = ((snap && snap.gguf) || []).map(f => f.name);
  } catch { return { path: mp, many: false }; }
  if (!files.length) return { path: mp, many: false };
  const base = mp.replace(/\/+$/, "");
  // 選択 DL のパス (.gguf_file はスキャナが .gguf symlink を準備した後の名前で照合)
  const wanted = (patterns || [])
    .filter(p => /\.gguf(_file)?$/i.test(p) && !/mmproj/i.test(p))
    .map(p => p.replace(/\.gguf_file$/i, ".gguf"));
  const hit = wanted.find(w => files.includes(w));
  if (hit) return { path: base + "/" + hit, many: false };
  return { path: base + "/" + files[0], many: files.length > 1 };
}

async function bindDownloadResult(r) {
  /* 他バックエンド: DL の成果物 → プロファイルの model_path + 起動 JSON 再生成 */
  try {
    const p = await refreshProf(W.calProfile || { id: W.cfgProfId });
    const vals = { ...(p.values || {}) };
    const on = p.on ? { ...p.on } : null;
    const cfg = W.cfgRendered || RUNCFG[W.backend] || {};
    const modelKey = cfg.model === true ? "model_path" : (cfg.model || "model_path");
    let mp = String((r.result || {}).path || r.local_dir || "");
    mp = await resolveBasaltPack(mp, r.repo_id);
    const gg = await resolveGgufFile(mp, r.allow_patterns);
    mp = gg.path;
    if (mp) { vals[modelKey] = mp; if (on) on[modelKey] = true; }
    if (W.backend === "llm-server") applyLlmServerDefaults(vals, on, mp);
    await api(`/api/profiles/${p.id}`, { method: "PUT", body: profBody(p, vals, on) });
    if (cfg.regen && cfg.regen !== "config-args") {
      await api(`/api/profiles/${p.id}/${cfg.regen === "config-json" ? "config-json" : "launch-json"}`,
                { method: "POST" });
    }
    await refreshProf(p);
    W.summary.push({ ok: true, t: "モデルをプロファイルに紐付けました" + (mp ? " — " + mp.split("/").pop() : "") });
    if (gg.many)
      W.summary.push({ ok: true, t: "GGUF が複数あります — 先頭のファイルを設定しました。プロファイル編集のモデル選択欄で選択し直せます" });
  } catch (e) {
    W.summary.push({ ok: false, t: "モデルの紐付けに失敗しました: " + e.message + " — プロファイル編集から設定できます" });
  }
}

/* ---------------------------------------------------------------- 3: 調整 */
function calPick(profs) {
  const mine = W.calProfile && profs.find(x => x.id === W.calProfile.id);
  if (mine) return mine;
  return profs.slice().sort((a, b) => Number(b.updated_at || 0) - Number(a.updated_at || 0))[0] || null;
}
async function renderCal() {
  const runOpt = $$("#ca-list input").find(i => i.value === "run");
  const canCal = W.me && (W.me.role === "admin" || !W.me.auth_enabled || (W.me.perms || {}).calibrate);
  let ok = false;
  try {
    const [c, st] = await Promise.all([api("/api/calibrations").catch(() => null),
                                       api("/api/state").catch(() => null)]);
    const supported = (c && c.supported) || [];
    // このバックエンドに調整が無い (basalt 等) とき、他バックエンドのプロファイルを
    // 巻き込んで実行しないよう対象をこのバックエンドに限定する。
    // calOff は API が応答したときだけ判定する (403 / 取得失敗を「非対応」と誤読しない)
    const calOff = !!c && !supported.includes(W.backend);
    const calRunning = !!(c && c.active);
    const profs = ((st && st.profiles) || []).filter(p => supported.includes(p.backend)
      && p.backend === W.backend);
    ok = canCal && !calOff && !calRunning && !W.busyInstall && profs.length > 0;
    W.calProfiles = profs;
    /* ⑤ の対象は ③ で作り/編集したプロファイル (W.calProfile)。re-load で
       W.calProfile を失ったときは「最近更新した自バックエンドのプロファイル」に
       倒す — 一覧先頭 (最古) を選んで他人のプロファイルを触る事故防止
       (2026-11-09: 旧プロファイル p_6acf49a3ad87 を掴んで config 整合チェックに弾かれた) */
    W.calPick = calPick(profs);
    if (canCal && calOff) {   // 調整が無いバックエンド (basalt 等) は調整画面を出さずに完了へ
      W.summary.push({ ok: true, t: "このバックエンドはキャリブレーション非対応のため、調整はスキップしました" });
      renderDone(); go("s-done"); return;
    }
    $("#ca-time").textContent = (profs.find(p => (p.backend || "").includes("freetoken"))
      ? "FreeToken は目安 3〜4 時間かかります"
      : W.backend === "llm-server" ? "llm-server: 目安 3〜8 分 (GPU カーネル・投機デコード環境変数の実測)"
      : W.backend === "maya" ? "Maya: GLM 約 10〜15 分 / DeepSeek 約 35〜70 分 / Hy4-Flash は drafter A/B で数分〜"
      : "目安 10〜30 分");
    /* Maya: drafter の速度計測もここに含まれる (セットアップでは計測しない)。
       スキップすると drafter なしで起動する — 正直に予告する (ⓘ に畳む) */
    const cn = String(((W.calPick || {}).values || {}).config || "").split("/").pop();
    let caInfo = "調整はキャリブレーションとも呼ばれ、この PC 向けの性能調整です。実行中は GPU を独占します。"
      + "\nスキップしてもダッシュボードの「キャリブレーション」からいつでも実行できます。";
    if (W.backend === "maya" && /^maya-(ds4|deepseek|mm3|minimax|cyber-frost|qwen)/.test(cn))
      caInfo += "\nDSpark / MTP drafter の速度計測もここで行います。スキップすると drafter なしで起動します。後からダッシュボードのキャリブレーションで実行できます。";
    if (W.backend === "maya" && /^maya-hy4/.test(cn))
      caInfo += "\nHy4-Flash: MTP ブロックと DFly2 drafter のどちらが速いかの A/B 計測 (両方が pack に入る構成) と、2-bit サイズの CPU レーン 4-bit コピー計測をここで行います。スキップすると drafter なしで起動します。エンジン本体の調整は不要です (起動ごとにこの PC へ合わせます)。";
    if (W.backend === "maya" && /^maya-inkling/.test(cn))
      caInfo += "\nInkling 2 Mini: エンジン本体の調整は不要です (起動ごとにこの PC へ合わせます)。drafting が auto のときはここで計測記録を消し、次回起動時にエンジンが再計測します (~1 分・最初の回答の前)。";
    if (W.backend === "strata" && /^strata-(hy4-flash|inkling-2-mini)/.test(cn))
      caInfo += "\nこのモデルは調整不要です (エンジンが起動ごとに速度とメモリ配置をこの PC へ自動で合わせます)。スキップしてください。";
    if (W.backend === "llm-server")
      caInfo += "\nllm-server: この GPU の SM 数・VRAM 常駐状態に合わせて CUDA カーネル分割や投機デコードの環境変数 (LK_*) を実測比較し、プロファイルの env に自動設定します。";
    if (calIsFt() && ftIsInkling((W.calPick || {}).values, (W.calPick || {}).name))
      caInfo += "\nInkling-2-Mini: MTP ヘッドは無いため、single は DSpark (公式 drafter) vs none の自動選定になります (DSpark は TP1 専用)。multi は並列実行・MoE 関連の設定をキャリブレーションします。";
    if (calIsFt() && ftIsErnie((W.calPick || {}).values, (W.calPick || {}).name))
      caInfo += "\nERNIE 5.5: 投機デコードは非対応です (同梱の DSpark ヘッドは提供されていません — 起動時に拒否されます)。single は none / lookup のみの自動選定になります。multi は並列実行・MoE 関連の設定をキャリブレーションします。";
    setInfo("#ca-info", caInfo);
    /* FreeToken 系: 校正対象 (single / multi) の説明 — ダッシュボードの
       「キャリブレーション」タブと同じ問いをウィザードでも出す (2026-11-17 報告:
       セットアップの調整にシングル / マルチの問いが無かった) */
    if (calIsFt()) setInfo("#ca-mode-info",
      "single: MTP / lookup を単一ストリームで実測 (自動選定) し、勝者の --speculative と env を起動構成へ書き戻します。\n"
      + "multi: none / mixed / piped / piped+short-first の 4 候補をプロファイルの全並列数 (decode / 短時間差到着の 2 プローブ) で実測し、合算 tok/s が最も高い構成を選びます (stall が悪化する構成は除外)。選ばれた並列関連の設定一式 (不要な項目は 0) を起動構成へ書き戻します。\n"
      + "キャリブレーションの対象はダッシュボードの「キャリブレーション」から実行するときにも選べます。");
    if (!canCal) $("#ca-sub").textContent = "調整はキャリブレーション権限のあるアカウントで実行できます。ダッシュボードの「キャリブレーション」から後で実行できます。";
    else if (calRunning) $("#ca-sub").textContent = "別のキャリブレーションが実行中です。完了後に開始できます。";
    else if (W.busyInstall) $("#ca-sub").textContent = "セットアップジョブが実行中です。完了後に調整を開始できます。";
    else if (!c) $("#ca-sub").textContent = "キャリブレーション情報を取得できませんでした。ダッシュボードの「キャリブレーション」から後で実行できます。";
    else if (!profs.length) $("#ca-sub").textContent = "調整対象のプロファイルがまだありません。プロファイルを作成してから、ダッシュボードの「キャリブレーション」で実行してください。";
    else {
      $("#ca-sub").textContent = "この PC 向けの性能調整です。実行中は GPU を独占します。"
        + "対象: " + (W.calPick ? W.calPick.name : "未選択");
    }
  } catch { ok = false; }
  runOpt.disabled = !ok;
  $$("#ca-list .opt").forEach(o => { if (o.contains(runOpt)) o.style.opacity = ok ? "" : ".45"; });
  if (!ok) $$("#ca-list input").find(i => i.value === "skip").checked = true;
  syncCalSel();
}
/* FreeToken 系 (本家 / fork) の校正対象: single (auto) / multi。
   ダッシュボードの「キャリブレーション」タブの #cal-mode と同じ値を送る */
const calIsFt = () => W.backend === "freetoken" || W.backend === "freetoken-fork";
/* Inkling-2-Mini 判定 (表示の出し分け用): 投機現在値が dspark、またはモデル参照に
   inkling を含む (起動 JSON 主体モードでは config のファイル名がモデル名由来)。
   校正の実判定はサーバー側 (calibrate._ft_phase_a_spec) が起動 JSON / config.json で行う */
const ftIsInkling = (v, name) => {
  v = v || {};
  return String(v.speculative_algorithm || "") === "dspark"
    || /inkling/i.test(`${v.model_path || ""} ${v.config || ""} ${v.served_model_name || ""} ${name || ""}`);
};
/* ERNIE-5.5 判定 (表示の出し分け用): モデル参照に ernie を含む。投機デコード自体が
   非対応 (同梱 DSpark ヘッドは未 served) なので投機値による判定は無い。
   校正の実判定はサーバー側 (calibrate._ft_phase_a_spec) が config.json の model_type で行う */
const ftIsErnie = (v, name) => {
  v = v || {};
  return /ernie/i.test(`${v.model_path || ""} ${v.config || ""} ${v.served_model_name || ""} ${name || ""}`);
};
/* 選択中の校正対象に合わせて所要時間目安 (ca-time) と 1 行補足を出し分ける。
   single = 全部測りの 1 発 (3〜4 時間) / multi = 4 腕 × エンジン再起動 (15〜25 分) */
function syncCalTime() {
  if (!calIsFt()) return;   // 他バックエンドの ca-time は renderCal が設定する
  const multi = $("#ca-mode").value === "multi";
  const ik = ftIsInkling((W.calPick || {}).values, (W.calPick || {}).name);
  const er = ftIsErnie((W.calPick || {}).values, (W.calPick || {}).name);
  $("#ca-time").textContent = multi
    ? "multi は目安 15〜25 分かかります (4 候補 × エンジン再起動)"
    : "FreeToken は目安 3〜4 時間かかります (全項目を一括で計測)";
  $("#ca-mode-hint").textContent = multi
    ? "none / mixed / piped / piped+short-first を全並列数の 2 プローブで実測し、合算 tok/s 優先で選定 (stall が悪化する構成は除外) して選ばれた並列関連の設定一式を書き戻します"
    : er ? "ERNIE 5.5 は投機デコード非対応 — none / lookup から自動選定し、勝者の env を書き戻します (投機フラグは立てません)"
    : ik ? "none / DSpark (Inkling-2-Mini 公式 drafter) から自動選定し、勝者の --speculative-algorithm と env を書き戻します"
    : "none / MTP / lookup から自動選定し、勝者の --speculative と env を書き戻します";
}
function syncCalSel() {
  $$("#ca-list .opt").forEach(o => {
    const i = o.querySelector("input"); o.classList.toggle("sel", i.checked);
  });
  const run = $$("#ca-list input").find(i => i.checked)?.value === "run";
  $("#ca-go").textContent = run ? "調整を開始" : "設定を完了する";
  /* 校正対象の問いは FreeToken 系で「今すぐ実行する」を選んだときだけ出す */
  $("#ca-mode-group").classList.toggle("hidden", !(calIsFt() && run));
  syncCalTime();
}
$$("#ca-list input").forEach(i => i.addEventListener("change", syncCalSel));
$("#ca-mode").addEventListener("change", syncCalTime);
$("#ca-go").addEventListener("click", async () => {
  const run = $$("#ca-list input").find(i => i.checked)?.value === "run";
  if (!run) {
    W.summary.push({ ok: true, t: "調整は実行しませんでした — ダッシュボードからいつでも実行できます" });
    renderDone(); go("s-done"); return;
  }
  const profs = W.calProfiles || [];
  /* 対象は renderCal が決めた W.calPick (③ で作ったプロファイル優先)。
     profs[0] = 一覧の最古プロファイルで、Strata 側保存との config 整合チェックに
     弾かれるか別設定を調整してしまう (2026-11-09 の事故) */
  const p = W.calPick || calPick(profs) || profs[0];
  if (!p) { W.summary.push({ ok: false, t: "調整対象のプロファイルがなく、スキップしました" }); renderDone(); go("s-done"); return; }
  try {
    /* FreeToken 系は校正対象 (single=auto / multi) を送る — ダッシュボードの
       「キャリブレーション」と同じ問い。他バックエンドは mode を送らない
       (auto / single / multi は FreeToken 系専用で API が拒否する) */
    const body = { profile_id: p.id, restart_after: false };
    if (calIsFt()) body.mode = $("#ca-mode").value;
    const job = await api("/api/calibrations", { method: "POST", body });
    W.kind = "cal"; W.job = job; W.logCursor = 0; W.logText = "";
    setProgChrome(calKicker(), "この PC 向けに調整しています…");
    $("#pg-next").classList.add("hidden");
    renderProgress(); go("s-progress"); startPoll();
  } catch (e) {
    alert("調整を開始できませんでした: " + e.message);
    renderDone(); go("s-done");
  }
});

/* ---------------------------------------------------------------- 完了 */
function renderDone() {
  $("#dn-sum").innerHTML = (W.summary.length ? W.summary : [{ ok: true, t: "変更はありません" }])
    .map(s => `<li${s.ok ? "" : ' class="skip"'}><span class="ic">${s.ok ? "✓" : "–"}</span>${esc(s.t)}</li>`).join("");
}

/* ---------------------------------------------------------------- ポーリング */
function startPoll() { stopPoll(); W.timer = setInterval(pollTick, 2000); pollTick(); }
function stopPoll() { if (W.timer) { clearInterval(W.timer); W.timer = null; } }

boot();
