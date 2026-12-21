/* ===================================================================
   view: setup — 旧 index.html からの分割ファイル (classic script)
   =================================================================== */
"use strict";
VIEWS.setup = `
  <section id="view-setup" class="view hidden">
    <h2 class="view-title">セットアップ</h2>
    <div class="card" style="text-align:center;padding:36px 16px">
      <div style="line-height:1;color:var(--sub)"><svg class=ic style="width:44px;height:44px" aria-hidden=true><use href=#i-box /></svg></div>
      <p class="muted" style="margin:12px 0 4px">1 画面 1 質問のウィザードで<br>
        <b>インストール → モデルのダウンロード → 調整</b> を順番に実行できます。</p>
      <button class="primary" style="max-width:300px;margin:14px auto 0" onclick="location.href='/setup'">セットアップを開始する</button>
      <p style="margin:12px 0 0"><button class="ghost" style="min-height:34px;font-size:12.5px" onclick="location.href='/setup?flow=profile'"><svg class=ic aria-hidden=true><use href=#i-clipboard /></svg> プロファイル作成 + キャリブレーションのみ</button></p>
      <p class="muted" style="margin-top:6px;font-size:12px">インストール / モデルダウンロードが済みの環境向け — ダウンロード済みモデルから選んで設定と調整だけを行います</p>
      <p class="muted" id="ins-run-note" style="margin-top:12px;font-size:12px"></p>
    </div>
  </section>
`;
/* ============================================================= セットアップ (① インストール / ② モデルDL / ③ キャリブレーション) */
/* シェルを介さない導線: /api/installs を叩くだけ。calibrate と同じ fire-and-forget + poll。
   install は clone / venv / uv pip、download は HF キャッシュへの転送で progress に進捗が載る。
   ③ の計走は /api/calibrations のまま (calTimer が全体で見張っているのでここでは描画だけ)。 */
const INS_ST = {queued: ["info", "待機"], running: ["warn", "実行中"], done: ["ok", "完了"],
                failed: ["err", "失敗"], cancelled: ["", "中断"], lost: ["err", "中断 (launcher 再起動)"]};
const INS_STEPS = {clone: "clone", branch: "ブランチ切替", venv: "venv 作成", precheck: "確認",
                   install: "uv pip install", cmake: "cmake 設定", "cmake-build": "cmake ビルド",
                   "cargo-build": "cargo ビルド",
                   tools: "依存導入 (公式)",
                   model: "モデル準備", verify: "import 確認"};
/* install ステップの実体は uv があれば uv pip、無い環境だけ venv の pip。
   手順名はサーバーが返す tool (実行する argv と同じ判定) で出す。
   tools (純正パッケージ導入) は spec の tools_label — Maya と Strata で中身が違う。 */
const insToolLabel = tool => tool === "pip" ? "pip install" : "uv pip install";
const insStepName = (name, job) => {
  if (name === "install") return insToolLabel((job || {}).tool);
  if (name === "tools") {
    const sp = ((S.ins || {}).installable || []).find(x => x.id === (job || {}).backend);
    return (sp && sp.tools_label) || INS_STEPS.tools;
  }
  if (name === "verify" && (job || {}).tool === "cargo") return "バイナリ確認";
  return INS_STEPS[name] || name;
};
/* セットアップ画面で走るジョブ = インストール / DL とキャリブレーションの両方 */
const calUiOn = () => can("calibrate");
const calBusy = () => calUiOn() && !!(S.cal && (S.cal.active || S.cal.busy));
const insBusy = () => !!(S.ins && (S.ins.active || S.ins.busy));
function insInit() {
  if (S.ins) return;                        // 何度呼ばれても状態を失わない (jobs / logs)
  S.ins = { jobs: [], active: null, installable: [], cacheDir: "", busy: false,
            _ia: "", _ih: "", refPick: {}, tool: "uv", calAfter: null, scPick: "",
            logs: {}, logCursor: {}, open: "", notified: {} };
}
async function insPoll(force) {
  insInit();
  try {
    const j = await api("/api/installs");
    S.ins.jobs = j.jobs || []; S.ins.active = j.active;
    S.ins.installable = j.installable || []; S.ins.cacheDir = j.cache_dir || "";
    S.ins.tool = j.tool || "uv";
    const act = S.ins.jobs.find(r => r.id === S.ins.active);
    if (act) {
      await insPollLog(act.id);
      // 完了時の後処理は 1 回だけ: DL はモデル一覧を再スキャン、install は検出を再取得
      if (!S.ins.notified[act.id]) {
        if (act.kind === "download" && act.status === "done") {
          S.ins.notified[act.id] = 1; loadHf(true);
          if (S.mm && S.mm.data) mmRefresh(true);   // モデル管理タブの棚卸しも最新化
          toast("モデルのダウンロードが完了しました");
        } else if (act.kind === "install" && act.status === "done") {
          S.ins.notified[act.id] = 1; await refresh(false);
          await insAfterInstall(act);       // 「インストール後に計走」の約束をここで果たす
        }
      }
    }
    insBadge();
    if (S.tab === "setup" || force) renderSetup();
  } catch { /* ignore */ }
}
async function insPollLog(jid) {
  const cur = S.ins.logCursor[jid] || 0;
  try {
    let r = await api(`/api/installs/${jid}/log?cursor=${cur}`);
    if ((r.total || 0) < cur) r = await api(`/api/installs/${jid}/log?cursor=0`);  // cursor/total は絶対行番号。total が減る = リセットのみ
    const lines = r.lines || [];
    if (r.start === cur && lines.length)
      S.ins.logs[jid] = ((S.ins.logs[jid] || "") + (S.ins.logs[jid] ? "\n" : "") + lines.join("\n")).slice(-40000);
    else if (r.start > cur)   // 古い行がログ窓 (LOG_TAIL) から切り詰められた
      S.ins.logs[jid] = ((S.ins.logs[jid] ? S.ins.logs[jid] + "\n" : "") + `(古いログ ${r.start - cur} 行は省略しました)\n` + lines.join("\n")).slice(-40000);
    else if (r.start === 0) S.ins.logs[jid] = lines.join("\n");
    S.ins.logCursor[jid] = r.start + lines.length;
  } catch { /* ignore */ }
}
function insBadge() {
  const nb = $("#nb-ins"); if (!nb) return;
  const on = !!S.ins.active || calBusy();   // ③ の計走もこの画面のジョブ (メニューのバッジ)
  nb.classList.toggle("hidden", !on);
  nb.classList.toggle("run", on);
  nb.innerHTML = on ? IC("play") : "";
}
async function insStart() {
  insInit();
  const bid = $("#ins-backend").value;
  if (!bid) { toast("インストールするバックエンドを選んでください"); return; }
  if (S.ins.active) { toast("別のセットアップジョブが実行中です"); return; }
  if (calBusy()) return toast("キャリブレーション実行中は開始できません (GPU 独占 / 同時に 1 件)");
  const nm = insName(bid), sp = insSpec(bid), ref = insRef(bid);
  const tl = sp && sp.cargo ? "cargo build --release -p server"
    : (sp && sp.tools_step ? "公式セットアップスクリプト (pip + llama.cpp ソース)"
                           : insToolLabel((sp && sp.tool) || S.ins.tool));
  const what = sp && sp.cargo ? `clone / ${tl}`
    : (!ref ? `clone / .venv 作成 / ${tl}`
      : (!sp || !sp.cloned ? `${ref} を clone → .venv 作成 → ${tl}`
        : (sp.current_ref === ref ? `既存 clone (${ref}) のまま .venv 作成 / ${tl}`
          : `ブランチを ${sp.current_ref || "?"} → ${ref} に切り替えて .venv 作成 / ${tl}`)));
  const calloc = calUiOn() && $("#ins-cal").checked === true && !!sp && calSupports(sp.id);
  if (!confirm(`${nm} をインストールしますか？\n${what} を実行します (初回は数 GB をダウンロード)`
    + (calloc ? "\n\n完了後、このバックエンドのプロファイルがあればキャリブレーションを自動で続けます"
                 + " (GPU を占有、Maya GLM 約 10〜15 分 / DS4 約 35〜70 分 / Strata 約 15〜30 分 / FreeToken 約 3〜4 時間)" : ""))) return;
  S.ins.busy = true; renderSetup();
  try {
    const job = await api("/api/installs", {method: "POST", body: {backend: bid, clean: $("#ins-clean").checked === true,
                                                       ref}});
    S.ins.calAfter = calloc ? {id: job && job.id, backend: bid} : null;
    toast(calloc ? "インストールを開始しました (完了後にキャリブレーションを自動実行)" : "インストールを開始しました");
  } catch (e) {
    toast("インストールの開始に失敗しました: " + e.message);
  } finally {
    S.ins.busy = false; insPoll(true);
  }
}
function dlPickModel() {                 // 対応モデル一覧 → repo id に反映 (保存先が model_data 系なら従う)
  const v = inputVal("#dl-model"); if (!v) return;
  $("#dl-repo").value = v;
  // 一覧エントリの include (例: basalt の pack 1 個) をファイル絞り込みへ入れる
  const ent = (S.ins.installable || []).flatMap(e => e.supported_models || []).find(m => m.repo_id === v);
  if (ent && ent.include && ent.include.length) $("#dl-patterns").value = ent.include.join(", ");
  const sp = insSpec($("#ins-backend").value);
  if (sp && sp.model_data && inputVal("#dl-dest") !== sp.id) {
    const dd = $("#dl-dest");
    if ([...dd.options].some(o => o.value === sp.id)) dd.value = sp.id;
    renderSetup();
  }
}
async function dlStart() {
  insInit();
  const repo = (inputVal("#dl-repo") || "").trim();
  if (!repo) { toast("リポジトリ ID を入力してください"); return; }
  if (S.ins.active) { toast("別のセットアップジョブが実行中です"); return; }
  if (calBusy()) return toast("キャリブレーション実行中は開始できません (同時に 1 件)");
  const body = {repo_id: repo, revision: (inputVal("#dl-rev") || "").trim(),
                backend: inputVal("#dl-dest") || "",
                allow_patterns: (inputVal("#dl-patterns") || "").split(",").map(s => s.trim()).filter(Boolean)};
  await act("dl-start", async () => {
    try {
      await api("/api/installs/download", {method: "POST", body});
      toast("ダウンロードを開始しました");
    } catch (e) { toast("ダウンロードの開始に失敗しました: " + e.message); }
  }, { after: () => insPoll(true) });
}
async function insCancel(id) {
  // 呼び出し側の id が空 / 古い場合、実行中ジョブへフォールバックする。
  // 空のまま /api/installs//cancel を叩くと FastAPI の 404 "Not Found" が
  // 返り、中断ボタンが効かないように見える (ダウンロード開始直後に報告あり)。
  id = String(id || "");
  if (!id) id = String((S.ins || {}).active || "");
  if (!id) {
    const live = ((S.ins || {}).jobs || []).find(r =>
      r.kind === "download" && (r.status === "running" || r.status === "queued"));
    id = String((live || {}).id || "");
  }
  if (!id) { toast("中断できるジョブが見つかりません。画面を更新してください"); return; }
  if (!confirm(`セットアップジョブを中断しますか？\nインストール中の ${insToolLabel((S.ins || {}).tool)} / ダウンロードが中止されます`)) return;
  await act("ins-cancel:" + id, async () => {
    try { await api(`/api/${insEp(id)}/${encodeURIComponent(id)}/cancel`, {method: "POST"}); toast("中断を要求しました"); }
    catch (e) { toast("中断の要求に失敗しました: " + e.message); }
  }, { after: () => insPoll(true) });
}
async function insDelete(id) {
  const ep = insEp(id);
  if (!confirm(ep === "calibrations"
    ? "このキャリブレーション履歴を削除しますか？\nレポートも一緒に削除されます"
    : "このセットアップ履歴を削除しますか？")) return;
  try {
    await api(`/api/${ep}/${id}`, {method: "DELETE"}); toast("削除しました");
    if (ep === "calibrations") { delete S.ins.logs[id]; await calPoll(true); }
    insPoll(true);
  }
  catch (e) { toast("削除に失敗しました: " + e.message); }
}
async function insToggle(id) {
  S.ins.open = S.ins.open === id ? "" : id;
  if (S.ins.open === id && !S.ins.logs[id]) {          // 履歴のログは開いた時に 1 回だけ取得
    S.ins.logs[id] = "読み込み中…";
    userRender(renderSetup);
    try {
      const r = await api(`/api/${insEp(id)}/${id}/log?cursor=0`);
      S.ins.logs[id] = (r.lines || []).join("\n");
    } catch { S.ins.logs[id] = "(ログ取得失敗)"; }
  }
  userRender(renderSetup);
}
/* セットアップは /setup のステップ式ウィザード (static/setup.html) へ画面遷移する。
   バックエンド id を渡すとその項目が预选択された状態で開く。 */
function setupTab(bid) {
  location.href = "/setup" + (bid ? "?backend=" + encodeURIComponent(bid) : "");
}
const insBytes = n => { n = n || 0;
  return n >= 2**30 ? (n / 2**30).toFixed(2) + " GiB"
       : n >= 2**20 ? (n / 2**20).toFixed(1) + " MB" : Math.round(n / 2**10) + " KiB"; };
function insStatusBadge(r) {
  const [cls, label] = INS_ST[r.status] || ["", r.status];
  return `<span class="badge ${cls}"><span class="dot"></span>${label}</span>`;
}
function insStepChips(job) {
  const steps = job.steps || [];
  const idx = steps.indexOf(job.step);
  return steps.map((name, i) => {
    const cur = job.step === name && job.status === "running";
    const cls = cur ? "warn" : (idx > i || job.status === "done" ? "ok" : "");
    return `<span class="badge ${cls}"><span class="dot"></span>${esc(insStepName(name, job))}</span>`;
  }).join(" ");
}
function insProg(run) {                                 // download の進捗 (累計 bytes / 現ファイル %)
  const pr = run.progress || {};
  if (!pr.done && !pr.file) return "";
  const pct = pr.file_total ? Math.min(100, 100 * pr.done / pr.file_total) : 0;
  return `<div class="row" style="gap:8px;margin-top:6px;flex-wrap:wrap">
    <span class="mono" style="font-size:12px">計 ${insBytes(pr.done)} · 現ファイル ${pr.file_total ? insBytes(pr.done) + " / " + insBytes(pr.file_total) : "-"}
     · ${insBytes(pr.speed_bps)}/s · ${pr.files_done || 0} ファイル完了${pr.file ? " · " + esc(String(pr.file).slice(0, 48)) : ""}</span>
    ${pct ? `<div style="flex:1;min-width:120px;height:8px;background:var(--line);border-radius:4px;overflow:hidden"><div style="height:100%;width:${pct.toFixed(1)}%;background:var(--acc)"></div></div>` : ""}
  </div>`;
}
const insSpec = bid => (S.ins.installable || []).find(e => e.id === bid) || null;
/* fork は未 clone 時 /api/state に出ないので、表示名は installable 側から引く */
const insName = bid => (insSpec(bid) || {}).name || (backendById(bid) || {}).name || bid;
/* 選択中のブランチ (refs を持つバックエンドだけ)。未選択なら spec の既定 */
const insRef = bid => {
  const sp = insSpec(bid); if (!sp) return "";
  const refs = sp.refs || []; if (!refs.length) return "";
  const pick = S.ins.refPick[bid];
  if (refs.some(r => r.ref === pick)) return pick;
  if (refs.some(r => r.ref === sp.current_ref)) return sp.current_ref;
  return refs.some(r => r.ref === sp.ref) ? sp.ref : refs[0].ref;
};
function insPickBackend() { renderSetup(); }
function insPickRef() { S.ins.refPick[$("#ins-backend").value] = $("#ins-ref").value; renderSetup(); }
const insKind = r => r.kind === "download" ? "download"
  : (r.kind === "install" ? "install" : "calibrate");
const insTitle = r => insKind(r) === "calibrate"
  ? `<svg class=ic aria-hidden=true><use href=#i-target /></svg> ${esc(r.profile_name || r.profile_id)} <span class="muted mono" style="font-size:12px">${esc(r.backend_name || r.backend)}</span>`
  : insKind(r) === "download" ? `<svg class=ic aria-hidden=true><use href=#i-download /></svg> ${esc(r.repo_id)}`
  : `<svg class=ic aria-hidden=true><use href=#i-box /></svg> ${esc(insName(r.backend))}`
    + (r.phase === "model"
        ? ` <span class="muted" style="font-size:12px">モデル準備${r.model ? ": " + esc(r.model) : ""}</span>` : "")
    + (r.ref ? ` <span class="muted mono" style="font-size:12px">${esc(r.ref)}</span>` : "");
/* ---- セットアップ③: <svg class=ic aria-hidden=true><use href=#i-target /></svg> タブと同じ選択・同じ実行コア (calRun) を使う薄い UI ---- */
const scProfiles = () => calUiOn() ? (((S.state || {}).profiles || []).filter(p => calSupports(p.backend))) : [];
function scPick() {
  if (!S.cal) calInit();
  S.ins.scPick = $("#sc-profile").value;
  calWrite({profile: S.ins.scPick, restart: $("#sc-restart").checked});
  renderSetup();
}
function scStart() {
  insInit();
  if (insBusy()) return toast("インストール / ダウンロード実行中は開始できません (同時に 1 件)");
  const pid = $("#sc-profile").value;
  if (!pid) return toast("キャリブレーションするプロファイルを選択してください");
  S.ins.scPick = pid;
  calRun(pid, $("#sc-restart").checked);
}
/* インストール成功後の自動計走。① のスイッチで同意した分だけ走る。
   対象が 0 件 / 複数なら走らせず、その理由をその場で伝える
   (プロファイルやモデルパスを勝手に作らない = ③ で選ばせる)。 */
async function insAfterInstall(job) {
  const pend = S.ins.calAfter;
  if (!pend || pend.id !== job.id) return;
  S.ins.calAfter = null;
  const bid = pend.backend;
  if (!calUiOn() || !calSupports(bid)) return;
  if (calBusy()) return toast("キャリブレーションがすでに実行中のため、自動実行はスキップしました", 8000);
  const cands = scProfiles().filter(p => p.backend === bid);
  if (!cands.length)
    return toast(`${insName(bid)} のプロファイルが無いのでキャリブレーションはスキップしました`
                 + " — プロファイルを作成してから ③ で実行してください", 11000);
  if (cands.length > 1) {
    S.ins.scPick = cands[0].id; renderSetup();
    return toast(`対象プロファイルが ${cands.length} 件あります — セットアップ③ で選んで実行してください`, 11000);
  }
  const p = cands[0];
  S.ins.scPick = p.id;
  if (await calRun(p.id, calSaved().restart === true, {auto: true}))
    toast(`インストール完了 → ${p.name} のキャリブレーションを自動開始しました`, 9000);
  renderSetup();
}
function renderSetupCal(busy) {
  const card = $("#sc-card");
  if (!card) return;
  if (!calUiOn()) { card.classList.add("hidden"); return; }   // 計走権限が無いユーザーには ③ を出さない
  card.classList.remove("hidden");
  if (!S.cal) calInit();
  const sel = $("#sc-profile"), ps = scProfiles();
  /* setOptions = 顔ぶれが変わらなければ触らない / ドロップダウンを開いている間は
     組み直さない。記憶していた選択 (scPick) を pick で渡して復元する。 */
  const keep = S.ins.scPick || sel.value || calSaved().profile || "";
  const want = ps.some(p => p.id === keep) ? keep
    : (ps.find(p => p.backend === $("#ins-backend").value) || ps[0] || {}).id || "";
  if (setOptions(sel, ps.length
      ? ps.map(p => `<option value="${p.id}">${esc(p.name)} · ${esc(backendById(p.backend)?.name || p.backend)}</option>`).join("")
      : `<option value="">対象プロファイルがありません (Maya / Strata / FreeToken / llm-server)</option>`,
      "sc-profile", renderSetup, want) && want) {
    S.ins.scPick = want;
  }
  const p = ps.find(x => x.id === sel.value) || null;
  const calOn = !!S.cal.active;
  $("#sc-start").disabled = busy || S.cal.busy || calOn || !p;
  $("#sc-restart").disabled = busy || calOn;
  $("#sc-note").textContent = S.cal.busy ? "開始中…"
    : (calOn ? "キャリブレーション実行中です (同時に 1 件)"
      : (busy ? "インストール / ダウンロード実行中…" : ""));
  const sess = p ? liveOf(p.id) : null;
  setHtml($("#sc-state"), !ps.length
    ? `キャリブレーション対応のプロファイルがまだありません。`
      + `インストール → <b>プロファイル作成</b> → モデルダウンロード の順に揃うとキャリブレーションが使えるようになります`
      + ` <button class="ghost" style="min-height:26px;padding:2px 9px;font-size:12px" onclick="switchTab('profiles')"><svg class=ic aria-hidden=true><use href=#i-clipboard /></svg> プロファイルへ</button>`
    : (!p ? "対象プロファイルがありません"
      : (sess ? `このプロファイルのサーバーは稼働中 (:${sess.port || "-"}) — 実行中に停止して GPU を独占します`
        : ($("#sc-restart").checked ? "未起動 → 調整後に自動起動します"
                                    : "未起動 → 調整のみ実行します (完了後は起動タブから開始)"))
        + (busy ? " / 他のジョブが終わり次第実行できます" : "")), "sc-state", renderSetup);
  $("#sc-preview").textContent = calPreview(p);
}
function renderSetup() {
  insInit();
  const sel = $("#ins-backend");
  if (!sel) {                                   // セットアップは /setup ウィザードへ移行済み。
    const n = $("#ins-run-note");               // 旧フォームが無い場合は「実行中」の案内だけ出す。
    if (n) n.textContent = (S.ins.active || calBusy())
      ? "いまジョブが実行中です — 進捗は /setup のセットアップ画面で確認できます" : "";
    return;
  }
  const specs = S.ins.installable || [];
  // 各 select は setOptions = 変更なしなら触らない / 開いている間は組み直さない
  setOptions(sel, specs.length
    ? specs.map(e => `<option value="${esc(e.id)}">${esc(e.name)} · ${esc(e.module_path)}</option>`).join("")
    : `<option value="">この画面からインストールできるバックエンドがありません</option>`, "ins-backend", renderSetup);
  const sp = insSpec(sel.value);
  // ブランチ選択: refs を持つバックエンドだけ出す (選択はバックエンドごとに記憶)
  const rs = $("#ins-ref");
  const refs = (sp && sp.refs) || [];
  setOptions(rs, refs.map(r => `<option value="${esc(r.ref)}">${esc(r.label)} (${esc(r.ref)})</option>`).join(""),
    "ins-ref", renderSetup, insRef(sel.value));
  rs.style.display = refs.length ? "" : "none";
  const ref = insRef(sel.value);
  $("#ins-hfdir").textContent = S.ins.cacheDir || "(HF キャッシュ)";
  // 保存先: HF キャッシュ既定 + model_data を持つバックエンド (fork なら Freetoken-data)
  const dd = $("#dl-dest");
  const dOpts = [{v: "", l: "HF キャッシュ"}].concat(
    specs.filter(e => e.model_data).map(e => ({v: e.id, l: `${e.name} のデータフォルダ`})));
  setOptions(dd, dOpts.map(o => `<option value="${esc(o.v)}">${esc(o.l)}</option>`).join(""), "dl-dest", renderSetup);
  const dSp = insSpec(dd.value);
  // 対応モデルドロップダウン: 保存先 (なければ ①) のバックエンドが docs/models.md の
  // known-good 表を持つときだけ出す。選ぶと repo id に入り、model_data 系なら保存先も従う
  const ms = $("#dl-model");
  const mListOwner = (dSp && dSp.supported_models && dSp.supported_models.length) ? dSp : sp;
  const mlist = (mListOwner && mListOwner.supported_models) || [];
  setOptions(ms, `<option value="">対応モデルから選択 (${mlist.length})</option>`
    + mlist.map(m => `<optgroup label="${esc(m.name)}">`
                 + `<option value="${esc(m.repo_id)}">${esc(m.repo_id)}</option></optgroup>`).join(""),
    "dl-model", renderSetup);
  ms.hidden = !mlist.length;
  const calLock = calBusy(), insLock = !!S.ins.active;
  $("#ins-tool").textContent = insToolLabel(S.ins.tool);
  $("#dl-note").textContent = calLock ? "キャリブレーション実行中のため開始できません"
    : (insLock ? "実行中のジョブがあります"
      : (dSp ? `保存先: ${dSp.model_data}/<org>--<name> (完了後、このバックエンドの起動 JSON にも書き込みます)` : ""));
  $("#ins-start").disabled = S.ins.busy || insLock || calLock || !specs.length;
  $("#dl-start").disabled = insLock || calLock;
  $("#ins-note").textContent = S.ins.busy ? "開始中…"
    : (insLock ? "セットアップ実行中です (同時に 1 件)" : (calLock ? "キャリブレーション実行中です (同時に 1 件)" : ""));
  // ① の「インストール後にキャリブレーション」は、選んだバックエンドが計走対象のときだけ出す
  const canCal = calUiOn() && !!sp && calSupports(sp.id);
  $("#ins-calloc").style.display = canCal ? "" : "none";
  if (!canCal) $("#ins-cal").checked = false;
  $("#ins-branch").textContent = !sp ? "" : (!refs.length ? "" :
    (!sp.cloned ? `未取得 — ${ref} を clone します`
      : (sp.current_ref === ref ? `既存 clone は ${ref} 済み — ブランチは変えません`
        : (sp.current_ref ? `既存 clone は ${sp.current_ref} — ${ref} へ切り替えます (未コミットの変更があれば失敗)`
          : `既存 clone のブランチが判別できないため ${ref} への切替を試みます`))));
  const tl = insToolLabel((sp && sp.tool) || S.ins.tool);
  /* 手順の末尾: requirements 系 (pyproject の無い Basalt など) は -r + cmake ビルド、
     tools_step 系 (Maya = 純正 tools_step: pip + llama.cpp ソース / Strata = 純正
     pip_install) は純正のパッケージ導入 → import + stamp 確認。エンジンビルド / 受信は
     どちらも ② のモデル構成の中。packaging 系は従来どおり -e ".[extras]" */
  const tail = sp && sp.cargo
    ? "cargo build --release -p server (--features cuda) → バイナリ確認"
    : (sp.tools_step
      ? `${sp.tools_label || "純正 tools_step"} → import + 導入確認`
      : (sp.install_label || sp.requirements
        ? (sp.install_label || `${tl} -r ${sp.requirements}`)
          + (sp.cmake ? " → cmake configure + build (bin) → import + エンジン確認" : "")
        : `${tl} -e ".[${sp.extras}]"`));
  const mid = sp && sp.cargo ? "" : ".venv 作成 → ";
  $("#ins-preview").textContent = !sp ? "" : (!sp.cloned
    ? `git clone --depth 1 ${ref ? "-b " + ref + " " : ""}${sp.repo} ${sp.module_path} → ${mid}${tail}`
    : (sp.current_ref === ref
        ? `既存 clone (${ref || "既定"}) → ${mid}${tail}`
        : `git fetch + checkout ${ref} → ${mid}${tail}`));
  const busy = insLock || S.ins.busy;
  renderSetupCal(busy);
  const active = (S.ins.jobs || []).find(r => r.id === S.ins.active) || null;
  renderInsActive(active);
  renderInsHistory(active);
}
/* 上の実行中カード: インストール / DL と キャリブレーション を1つの枠に並べる
   (同時に走る組み合わせは作れないが、どちらが走っていてもここに出るので画面が迷子にならない) */
function renderInsActive(run) {
  const el = $("#ins-active");
  if (!el) return;
  const c = S.cal || {};
  const cal = calUiOn() ? (c.jobs || []).find(r => r.id === c.active) : null;
  const html = (run ? insActiveCard(run) : "") + (cal ? calActiveCardSetup(cal) : "");
  // 中身が変わらなければ組み直さない (ログ末尾が変わったときだけ位置を復元すればいい)
  if (html === S.ins._ia && el.childElementCount) return;
  // ホールド中もライブ数値 (経過 / 段チップ) だけは in-place で進める
  if (el.childElementCount && (uiScrolling() || uiBusyIn(el))) patchFields(el, html);
  const curRun = () => (S.ins.jobs || []).find(r => r.id === S.ins.active) || null;
  // スクロール中は組み直しを後回し (表やログ欄を掴んだままにできる)
  if (uiScrolling() && el.childElementCount) { deferRender("ins-act", () => renderInsActive(curRun())); return; }
  // ログを選択して読んでいる間 / アニメーション中も後回し
  if (!_userIntent && uiBusyIn(el) && el.childElementCount) { deferRender("ins-act", () => renderInsActive(curRun())); return; }
  S.ins._ia = html;
  const _ls = logScrollSnap(el);
  el.innerHTML = html;
  logScrollBack(el, _ls);
}
function insActiveCard(run) {
  const secs = (run.finished_at ? run.finished_at : Date.now() / 1000) - (run.started_at || Date.now() / 1000);
  const tail = (S.ins.logs[run.id] || "").split("\n").filter(Boolean).slice(-30).join("\n");
  const live = run.status === "running" || run.status === "queued";
  return `<div class="card notice info">
    <div class="row">
      ${insStatusBadge(run)}
      <b class="grow ellip" style="font-size:15px">${insTitle(run)}${run.kind === "install" && run.clean ? ` <span class="muted" style="font-size:12px">(クリーン)</span>` : ""}</b>
      ${live ? `<button class="danger" style="min-height:34px;font-size:12.5px" onclick="insCancel('${run.id}')" ${S.busy["ins-cancel:"+run.id]?"disabled":""}>${S.busy["ins-cancel:"+run.id]?'<span class="spin"></span> 中断中…':'<svg class=ic aria-hidden=true><use href=#i-stop /></svg> 中断'}</button>`
             : `<button class="ghost" style="min-height:34px;font-size:12.5px" onclick="insPoll(true)"><svg class=ic aria-hidden=true><use href=#i-refresh /></svg> 更新</button>`}
    </div>
    ${run.kind === "install" ? `<div class="row" data-f="chips" style="gap:6px;margin-top:8px;flex-wrap:wrap">${insStepChips(run)}</div>`
    : run.kind === "download" ? insProg(run) : ""}
    <div class="row" style="gap:8px;margin-top:8px">
      <span class="muted mono" data-f="elapsed">${fmtUp(secs)}</span>
      ${run.error ? `<span style="color:var(--err);font-size:12px">${esc(String(run.error).slice(0, 200))}</span>` : ""}
    </div>
    <div class="logwrap"><pre class="logbox" data-logkey="k:${esc(run.id)}" style="max-height:260px">${esc(tail || "(ログ待ち…)")}</pre></div>
  </div>`;
}
function calActiveCardSetup(run) {
  const secs = (run.finished_at ? run.finished_at : Date.now() / 1000) - (run.started_at || Date.now() / 1000);
  const tail = ((S.cal || {}).logs[run.id] || "").split("\n").filter(Boolean).slice(-30).join("\n");
  const live = run.status === "running" || run.status === "queued";
  return `<div class="card notice info">
    <div class="row">
      ${insStatusBadge(run)}
      <b class="grow ellip" style="font-size:15px">${insTitle(run)} <span class="muted" style="font-size:12px">③ キャリブレーション</span></b>
      ${live ? `<button class="danger" style="min-height:34px;font-size:12.5px" onclick="calCancel('${run.id}')" ${S.busy["cal-cancel:"+run.id]?"disabled":""}>${S.busy["cal-cancel:"+run.id]?'<span class="spin"></span> 中断中…':'<svg class=ic aria-hidden=true><use href=#i-stop /></svg> 中断'}</button>`
             : `<button class="ghost" style="min-height:34px;font-size:12.5px" onclick="calPoll(true)"><svg class=ic aria-hidden=true><use href=#i-refresh /></svg> 更新</button>`}
    </div>
    <div class="row" data-f="chips" style="gap:6px;margin-top:8px;flex-wrap:wrap">${calStepChips(run)}</div>
    <div class="row" style="gap:8px;margin-top:8px">
      <span class="muted mono" data-f="elapsed">${fmtUp(secs)}</span>
      ${run.error ? `<span style="color:var(--err);font-size:12px">${esc(String(run.error).slice(0, 200))}</span>` : ""}
    </div>
    <div class="logwrap"><pre class="logbox" data-logkey="k:${esc(run.id)}" style="max-height:260px">${esc(tail || "(ログ待ち…)")}</pre></div>
  </div>`;
}
/* 履歴は 3 種 (インストール / モデルDL / キャリブレーション) を開始時刻順で1本に束ねる。
   id が ins… / cal… で分かれるので、ログ取得と削除は接頭辞で API を選ぶ。 */
const insEp = id => String(id || "").indexOf("cal") === 0 ? "calibrations" : "installs";
const INS_KIND_LABEL = {install: "インストール", download: "モデルのダウンロード", calibrate: "キャリブレーション"};
function insMerged() {
  const rows = (S.ins.jobs || []).map(r => Object.assign({_k: insKind(r)}, r));
  if (calUiOn()) ((S.cal || {}).jobs || []).forEach(r => rows.push(Object.assign({_k: "calibrate"}, r)));
  return rows.sort((a, b) => (b.started_at || 0) - (a.started_at || 0));
}
function renderInsHistory(active) {
  const el = $("#ins-history");
  const busy = {};
  if (active) busy[active.id] = 1;
  if (calUiOn() && S.cal && S.cal.active) busy[S.cal.active] = 1;
  const runs = insMerged().filter(r => !busy[r.id]);
  if (!runs.length) {
    const empty = `<div class="empty" style="margin-top:12px">セットアップ履歴はまだありません。</div>`;
    if (S.ins._ih !== empty) { S.ins._ih = empty; el.innerHTML = empty; }   // 空欄も毎回は書き直さない
    return;
  }
  const curAct = () => (S.ins.jobs || []).find(r => r.id === S.ins.active) || null;
  // スクロール中は組み直しを後回し (ログ欄・表を掴んだままにできる)
  if (uiScrolling() && el.childElementCount) { deferRender("ins-hist", () => renderInsHistory(curAct())); return; }
  if (!_userIntent && uiBusyIn(el) && el.childElementCount) { deferRender("ins-hist", () => renderInsHistory(curAct())); return; }
  const head = `<h2 class="view-title" style="margin-top:18px">履歴 (${runs.length})</h2>`;
  const rowsHtml = runs.map(r => {
    const open = S.ins.open === r.id;
    const tail = (S.ins.logs[r.id] || "").split("\n").filter(Boolean).slice(-120).join("\n");
    const detail = r._k === "download"
      ? esc(r.repo_id) + (r.revision ? " @ " + esc(r.revision) : "") + (r.progress ? " · 計 " + insBytes(r.progress.done) : "")
      : r._k === "calibrate"
        ? esc((r.steps || []).map(calStepLabel).join(" → ")) + (r.mode ? ` · ${esc(r.mode)}` : "")
        : esc((r.steps || []).map(s => insStepName(s, r)).join(" → "));
    return `<div class="card" data-row="${esc(r.id)}">
      <div class="row">
        ${insStatusBadge(r)}
        <b class="grow ellip" style="font-size:14.5px;cursor:pointer" onclick="insToggle('${r.id}')">${insTitle(r)}</b>
        <span class="muted" style="font-size:12px">${INS_KIND_LABEL[r._k]}</span>
      </div>
      <div class="muted" style="margin-top:5px;font-size:12px">
        ${detail}
        ${r.error ? ` · <span style="color:var(--err)">${esc(String(r.error).slice(0, 120))}</span>` : ""}
        · ${r.finished_at ? fmtAgo(r.finished_at) : "-"}</div>
      <div class="row" style="margin-top:8px">
        <button onclick="insToggle('${r.id}')">${open ? "<svg class=ic aria-hidden=true><use href=#i-chev_up /></svg> 閉じる" : "<svg class=ic aria-hidden=true><use href=#i-terminal /></svg> ログ"}</button>
        ${r._k === "calibrate" ? `<button class="ghost" onclick="openCalibration('${esc(r.profile_id)}')"><svg class=ic aria-hidden=true><use href=#i-target /></svg> レポート</button>` : ""}
        <span class="grow"></span>
        <button class="ghost danger" onclick="insDelete('${r.id}')">削除</button>
      </div>
      ${open ? `<div class="logwrap" style="padding:0"><pre class="logbox" data-logkey="k:${esc(r.id)}" style="max-height:320px;margin-top:6px">${esc(tail || "(ログ無し)")}</pre></div>` : ""}
    </div>`;
  }).join("");
  const html = head + rowsHtml;
  // 中身が変わらなければ組み直さない (開いたログ欄の高さが飛ぶのもこれで消える)
  if (html === S.ins._ih && el.childElementCount) return;
  S.ins._ih = html;
  const _ls = logScrollSnap(el);                // 組み直したときだけ位置・開閉を復元
  // 見出しと行を分離: 変わった行だけ組み直す (patchRows が行のログ位置も復元)
  if (!el.querySelector("[data-rows]")) el.innerHTML = `<div data-head></div><div data-rows></div>`;
  const redoHist = () => { S.ins._ih = ""; renderInsHistory(curAct()); };
  setHtml(el.querySelector("[data-head]"), head, "ins-hist-head", redoHist);
  patchRows(el.querySelector("[data-rows]"), rowsHtml, "ins-hist", redoHist);
  logScrollBack(el, _ls);
}

