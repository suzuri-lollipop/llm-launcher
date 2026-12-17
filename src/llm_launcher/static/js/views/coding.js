/* ===================================================================
   view: coding — コーディングベンチマーク (pi ハーネスで実装を作って比較)
   ベンチマークタブ内の coding モードとして差し込まれる (旧独立タブは統合済み)
   =================================================================== */
"use strict";
VIEWS.coding = `
  <div id="view-coding">
    <h2 class="view-title">コーディングベンチ <span class="muted">pi ハーネスにプロファイルのサーバーでバックエンド / フロントエンドを作らせ、実装を並べて比較</span></h2>
    <div class="bm-tabs" role="tablist">
      <button class="bm-tab" id="cbt-run" role="tab" aria-selected="false" onclick="cbSetTab('run')"><svg class=ic aria-hidden=true><use href=#i-play /></svg> 実行<span class="run-dot hidden" id="cbt-run-dot" title="コーディングベンチ実行中"></span></button>
      <button class="bm-tab" id="cbt-history" role="tab" aria-selected="false" onclick="cbSetTab('history')"><svg class=ic aria-hidden=true><use href=#i-history /></svg> 履歴 <span class="n" id="cbt-hn">0</span></button>
      <button class="bm-tab" id="cbt-viewer" role="tab" aria-selected="false" onclick="cbSetTab('viewer')"><svg class=ic aria-hidden=true><use href=#i-layers /></svg> ビューアー</button>
      <button class="bm-tab" id="cbt-eval" role="tab" aria-selected="false" onclick="cbSetTab('eval')"><svg class=ic aria-hidden=true><use href=#i-chart /></svg> AI 評価</button>
    </div>
    <div id="cbt-p-run">
    <div id="cb-active"></div>
    <div class="card">
      <div class="row" style="gap:8px;align-items:center">
        <label class="f" for="cb-target" style="margin:0">対象</label>
        <select id="cb-target" style="min-width:220px" onchange="cbTargetChange()">
          <option value="profile">起動プロファイル (ローカル)</option>
          <option value="external">外部 API (OpenAI 互換)</option>
        </select>
        <span class="muted" id="cb-target-note" style="font-size:11px"></span>
      </div>
      <div id="cb-target-profile">
      <div class="row" style="gap:8px;margin-top:8px">
        <select id="cb-profile" class="grow" style="min-width:180px" onchange="cbPersist();cbLoadModelOptions()"></select>
        <span class="badge" id="cb-prof-state"><span class="dot"></span>-</span>
      </div>
      </div>
      <div id="cb-target-external" class="hidden">
        <div style="margin-top:8px">
          <label class="f" for="cb-ext-base">Base URL <span class="muted">(OpenAI 互換。例: https://api.openai.com/v1 — /v1 は省略可)</span></label>
          <input type="text" id="cb-ext-base" class="mono" placeholder="https://api.openai.com/v1" style="width:100%">
        </div>
        <div class="row" style="gap:8px;margin-top:8px;flex-wrap:wrap">
          <div class="grow" style="min-width:200px"><label class="f" for="cb-ext-key">API キー <span class="muted">(履歴にはマスク保存・実行後は破棄)</span></label>
            <input type="password" id="cb-ext-key" class="mono" autocomplete="off" placeholder="sk-..." style="width:100%"></div>
          <div class="grow" style="min-width:220px"><label class="f" for="cb-ext-model-sel">モデル <span class="muted">(接続後に自動取得)</span></label>
            <div class="row" style="gap:4px">
              <select id="cb-ext-model-sel" class="mono grow" style="min-width:150px" onchange="cbModelPicked('cb-ext')"></select>
              <button class="ghost" onclick="cbProbeExt('cb-ext',true)" title="モデル一覧を再取得" style="min-height:36px;padding:4px 8px">${IC("refresh")}</button>
            </div>
            <input type="text" id="cb-ext-model" class="mono hidden" placeholder="モデル名を入力" style="width:100%;margin-top:4px">
          </div>
        </div>
        <div class="row" style="gap:8px;margin-top:8px;flex-wrap:wrap">
          <div class="grow" style="min-width:160px"><label class="f" for="cb-ext-name">表示ラベル <span class="muted">(空 = 自動)</span></label>
            <input type="text" id="cb-ext-name" maxlength="120" placeholder="例: GPT-5.2 クラウド" style="width:100%"></div>
          <div><label class="f" for="cb-ext-ctx">コンテキスト長 <span class="muted" id="cb-ext-ctx-note">(既定値)</span></label>
            <input type="number" id="cb-ext-ctx" min="1024" max="2000000" value="128000" style="width:110px"></div>
          <button class="ghost" onclick="cbProbeExt('cb-ext',true)" style="align-self:flex-end;min-height:36px">${IC("refresh")} 接続テスト</button>
          <button class="ghost" onclick="cbMeasureCapabilities('cb-ext')" style="align-self:flex-end;min-height:36px" title="実リクエストで reasoning_effort の対応値を実測します (数リクエスト消費)">${IC("monitor")} パラメータを実測</button>
          <span class="badge" id="cb-ext-check" style="align-self:flex-end"><span class="dot"></span>未確認</span>
        </div>
        <div class="muted" id="cb-ext-error" style="font-size:11px;color:var(--err);margin-top:4px"></div>
      </div>
      <div class="row" style="gap:8px;margin-top:8px;flex-wrap:wrap">
        <span class="badge" id="cb-pi-state"><span class="dot"></span>pi 確認中…</span>
        <button class="ghost need-bench hidden" id="cb-pi-install" onclick="cbInstallPi()" style="min-height:32px;padding:4px 10px"><svg class=ic aria-hidden=true><use href=#i-download /></svg> pi をインストール</button>
        <span class="badge" id="cb-sandbox-state"><span class="dot"></span>サンドボックス確認中…</span>
        <span class="muted" id="cb-env-note" style="font-size:11px"></span>
      </div>
      <div class="muted" style="margin-top:6px">ハーネス: <a href="https://github.com/earendil-works/pi" target="_blank" rel="noopener">pi (earendil-works/pi)</a> をサンドボックス (bubblewrap / Docker 自動選択) 内で実行します。ファイルアクセスは実行ディレクトリとスキルフォルダに制限されます。</div>
      <div style="margin-top:10px">
        <label class="f" for="cb-skills">スキル群フォルダ <span class="muted">(SKILL.md を再帰的に読み込み)</span></label>
        <div class="row" style="gap:6px">
          <input type="text" id="cb-skills" class="mono grow" placeholder="(既定)" style="min-width:200px">
          <button class="ghost" onclick="cbResetField('skills')" style="min-height:36px">既定に戻す</button>
        </div>
        <div class="muted" id="cb-skills-note" style="font-size:11px;margin-top:2px"></div>
      </div>
      <div style="margin-top:8px">
        <label class="f" for="cb-agents">AGENTS.md <span class="muted">(ワークスペースにコピーされ pi が読み込む)</span></label>
        <div class="row" style="gap:6px">
          <input type="text" id="cb-agents" class="mono grow" placeholder="(既定)" style="min-width:200px">
          <button class="ghost" onclick="cbResetField('agents')" style="min-height:36px">既定に戻す</button>
        </div>
      </div>
      <div style="margin-top:8px">
        <label class="f" for="cb-backend">バックエンド作成プロンプト <span class="muted">(フェーズ 1)</span></label>
        <textarea id="cb-backend" class="cb-prompt mono" rows="7" placeholder="(既定)"></textarea>
        <div class="row" style="gap:6px;margin-top:2px"><button class="ghost" onclick="cbResetField('backend')" style="min-height:32px;padding:4px 10px">既定に戻す</button><span class="muted" id="cb-backend-n" style="font-size:11px"></span></div>
      </div>
      <div style="margin-top:8px">
        <label class="f" for="cb-frontend">フロントエンド作成プロンプト <span class="muted">(フェーズ 2・同じセッションを継続)</span></label>
        <textarea id="cb-frontend" class="cb-prompt mono" rows="7" placeholder="(既定)"></textarea>
        <div class="row" style="gap:6px;margin-top:2px"><button class="ghost" onclick="cbResetField('frontend')" style="min-height:32px;padding:4px 10px">既定に戻す</button><span class="muted" id="cb-frontend-n" style="font-size:11px"></span></div>
      </div>
      <div class="row" style="gap:12px;flex-wrap:wrap;margin-top:10px">
        <div id="cb-model-wrap"><label class="f" for="cb-model">モデル名 <span class="muted">(稼働中サーバーから自動取得)</span></label>
          <div class="row" style="gap:4px">
            <select id="cb-model" class="mono" style="width:230px"><option value="">(開始時に自動解決)</option></select>
            <button class="ghost" onclick="cbLoadModelOptions(true)" title="モデル一覧を再取得" style="min-height:36px;padding:4px 8px">${IC("refresh")}</button>
          </div>
        </div>
        <div><label class="f" for="cb-thinking">thinking <span class="muted">(モデルで設定できるもののみ)</span></label>
          <select id="cb-thinking" style="width:110px"><option value="off">off</option></select>
          <div class="muted" id="cb-think-note" style="font-size:10.5px;max-width:220px"></div>
        </div>
        <div><label class="f" for="cb-ptimeout">1 フェーズ上限 (秒)</label><input type="number" id="cb-ptimeout" min="30" max="14400" value="1800" style="width:100px"></div>
        <div class="grow" style="min-width:160px"><label class="f" for="cb-name">ラベル <span class="muted">(空 = 自動)</span></label><input type="text" id="cb-name" maxlength="120" placeholder="例: Qwen3-30B タスク管理" style="width:100%"></div>
      </div>
      <div class="row" style="gap:18px;flex-wrap:wrap;margin-top:8px">
        <span id="cb-local-opts" style="display:contents">
        <label class="switch"><input type="checkbox" id="cb-autostart" checked><span class="track"></span><span class="lab" style="font-size:12.5px">未起動ならサーバーを自動起動</span></label>
        <label class="switch"><input type="checkbox" id="cb-stopafter"><span class="track"></span><span class="lab" style="font-size:12.5px">完了後、自動起動したサーバーを停止</span></label>
        </span>
        <label class="switch"><input type="checkbox" id="cb-sandbox" checked><span class="track"></span><span class="lab" style="font-size:12.5px">サンドボックス内で実行</span></label>
      </div>
      <div class="row" style="margin-top:10px">
        <button class="primary need-bench" id="cb-start" onclick="cbStart()"><svg class=ic aria-hidden=true><use href=#i-play /></svg> コーディングベンチ開始</button>
        <span class="grow"></span>
        <span class="muted" id="cb-note"></span>
      </div>
    </div>
    </div>
    <div id="cbt-p-history" class="hidden"><div id="cb-history"></div></div>
    <div id="cbt-p-viewer" class="hidden"><div id="cb-viewer"></div></div>
    <div id="cbt-p-eval" class="hidden"><div id="cb-eval"></div></div>
  </div>
`;
/* ============================================================= coding bench */
/* pi ハーネス (https://github.com/earendil-works/pi) にプロファイルのサーバーで
   バックエンド → フロントエンドの順に実装を作らせる。実行はバックエンド
   (POST /api/coding/runs) がサンドボックス内で走らせ、2.5 秒ポーリングで進捗を描画。
   ビューアーは履歴から 2 件選んでプレビュー (生成アプリの起動 + 中継) を並べる。 */
const CB_KEY = "llm-launcher.coding-bench.v1";
const CB_TABS = ["run", "history", "viewer", "eval"];
const CB_INPUTS = ["cb-profile", "cb-skills", "cb-agents", "cb-backend", "cb-frontend",
                   "cb-model", "cb-thinking", "cb-ptimeout", "cb-autostart",
                   "cb-stopafter", "cb-sandbox", "cb-name",
                   "cb-target", "cb-ext-base", "cb-ext-model", "cb-ext-name", "cb-ext-ctx"];
/* 外部 API の thinking 段階 (OpenAI 標準の reasoning_effort 配線。サーバー側
   テンプレートが未知なので chat_template_kwargs は送らない。xhigh/max は
   対応プロバイダのみ通るため UI は標準 5 段階 + off まで) */
const CB_EXT_LEVELS = ["off", "minimal", "low", "medium", "high"];
const CB_PHASES = {queued: "待機", launching: "サーバー起動", waiting: "起動待ち (ヘルスチェック)",
                   backend: "バックエンド作成", frontend: "フロントエンド作成",
                   scanning: "ファイルを確認", done: "完了"};

function cbInit() {
  let d = {};
  try { d = JSON.parse(localStorage.getItem(CB_KEY) || "{}") || {}; } catch { d = {}; }
  S.coding = { runs: [], active: null, assets: null, status: null, busy: false,
               tab: CB_TABS.includes(d.tab) ? d.tab : "run",
               selA: d.selA || "", selB: d.selB || "",
               cmp: Array.isArray(d.cmp) ? d.cmp : [],
               modeA: "preview", modeB: "preview",
               filesA: null, filesB: null, codeA: null, codeB: null,
               logOpen: false, logPhase: "backend", logText: "",
               live: {rid: "", phase: "backend", data: null, loading: false, error: "",
                      es: null, streamOk: false},
               tx: {rid: "", phase: "backend", data: null, loading: false, error: ""},
               _act: "", _hist: "", _eval: "", _psigA: "", _psigB: "", _codeRev: 0, _fv: {},
               evals: [], evalBusy: false, evalOpen: "", extCards: [], judgeCards: [], judgeEfforts: [], _measured: {},
               judgeKind: d.judgeKind || "profile", judgePid: d.judgePid || "",
               judgeExtBase: d.judgeExtBase || "", judgeExtModel: d.judgeExtModel || "",
               _judgeExtKey: "",
               judgeThinking: d.judgeThinking || "off" };
  const set = (id, v) => { const el = $(id); if (el && v != null && v !== "") {
    if (el.type === "checkbox") el.checked = !!v; else el.value = v; } };
  set("#cb-profile", d.profile); set("#cb-skills", d.skills); set("#cb-agents", d.agents);
  set("#cb-backend", d.backend); set("#cb-frontend", d.frontend);
  set("#cb-model", d.model); set("#cb-thinking", d.thinking);
  set("#cb-ptimeout", d.ptimeout);
  set("#cb-name", d.name);
  set("#cb-target", d.target); set("#cb-ext-base", d.extBase);
  if (d.extModel) cbRestoreModel("cb-ext", d.extModel);
  set("#cb-ext-name", d.extName); set("#cb-ext-ctx", d.extCtx);
  // 選択肢は非同期ロード前に復元値を覚えておく (cbLoadModelOptions が適用)。
  // effort 段階 (minimal/low/.../max) もそのまま保持し、語彙に無ければ先頭に落とす
  S.coding._restored = {profile: d.profile || "", model: d.model || "",
                        thinking: d.thinking || "off"};
  if (d.autostart === false) $("#cb-autostart").checked = false;
  if (d.stopafter === true) $("#cb-stopafter").checked = true;
  if (d.sandbox === false) $("#cb-sandbox").checked = false;
  CB_INPUTS.forEach(id => { const el = $(`#${id}`); if (el) el.addEventListener("change", cbPersist); });
  // 外部 API: URL / キー変更でモデル一覧を自動取得、モデル変更でコンテキスト/thinking を再適用
  ["cb-ext-base", "cb-ext-key"].forEach(id => {
    const el = $(`#${id}`); if (el) el.addEventListener("change", () => cbProbeSchedule("cb-ext"));
  });
  const extModel = $("#cb-ext-model");
  if (extModel) extModel.addEventListener("change", () => cbApplyModelCard("cb-ext"));
  // コンテキスト長を手で直したらこのモデルの確定値として保存 (次回から自動適用)
  const ctxEl = $("#cb-ext-ctx");
  if (ctxEl) ctxEl.addEventListener("change", () => cbSaveContext("cb-ext"));
  ["cb-backend", "cb-frontend"].forEach(id => {
    const el = $(`#${id}`); if (el) el.addEventListener("input", cbPromptCount);
  });
  cbPromptCount();
  cbLoadAssets();
  cbTargetChange();   // 対象 (プロファイル / 外部 API) の表示切替 + thinking 選択肢
}
function cbPersist() {
  if (!S.coding) return;
  const v = id => $(id) ? $(id).value : "";
  const rst = S.coding._restored || {};
  const vSel = (id, key) => {
    const el = $(id);
    if (!el) return rst[key] || "";
    if (el.options.length <= 1 && (!el.value || (key === "thinking" && el.value === "off")) && rst[key]) return rst[key];
    return el.value;
  };
  try {
    localStorage.setItem(CB_KEY, JSON.stringify({
      profile: vSel("#cb-profile", "profile"), skills: v("#cb-skills"), agents: v("#cb-agents"),
      backend: v("#cb-backend"), frontend: v("#cb-frontend"),
      model: vSel("#cb-model", "model"), thinking: vSel("#cb-thinking", "thinking"), ptimeout: v("#cb-ptimeout"),
      name: v("#cb-name"),
      autostart: $("#cb-autostart").checked, stopafter: $("#cb-stopafter").checked,
      sandbox: $("#cb-sandbox").checked,
      tab: S.coding.tab, selA: S.coding.selA, selB: S.coding.selB,
      cmp: S.coding.cmp,
      target: v("#cb-target"), extBase: v("#cb-ext-base"),
      extModel: cbModelValue("cb-ext"),
      extName: v("#cb-ext-name"), extCtx: v("#cb-ext-ctx"),   // API キーは保存しない
      judgeKind: S.coding.judgeKind, judgePid: S.coding.judgePid,
      judgeExtBase: S.coding.judgeExtBase, judgeExtModel: S.coding.judgeExtModel,
      judgeThinking: S.coding.judgeThinking,
    }));
  } catch { /* ignore */ }
}
/* 対象切替 (起動プロファイル / 外部 API): フォームと thinking 選択肢を差し替える */
function cbTargetChange() {
  const ext = $("#cb-target").value === "external";
  $("#cb-target-profile").classList.toggle("hidden", ext);
  $("#cb-target-external").classList.toggle("hidden", !ext);
  $("#cb-model-wrap").classList.toggle("hidden", ext);
  $("#cb-local-opts").style.display = ext ? "none" : "contents";
  $("#cb-target-note").textContent = ext
    ? "クラウド等の OpenAI 互換 API で実行します (GPU 占有なし・ローカルベンチと共存可)" : "";
  if (ext) {
    cbApplyModelCard("cb-ext");
    if ($("#cb-ext-base").value.trim()) cbProbeExt("cb-ext", false);
  } else {
    cbLoadModelOptions();
  }
  cbPersist();
}
/* 外部 API の自動取得: /v1/models からモデル一覧・コンテキスト長・effort 語彙。
   実行タブ (prefix 'cb-ext') と AI 評価の judge ('cb-ev') で同じ仕組みを使う。
   Base URL / キー変更で debounce 実行、モデル変更でカードを再適用する。 */
let _extProbeTimer = 0;
function cbProbeSchedule(prefix) {
  clearTimeout(_extProbeTimer);
  _extProbeTimer = setTimeout(() => cbProbeExt(prefix, false), 700);
}
async function cbProbeExt(prefix, announce) {
  const base = $((`#${prefix}-base`)).value.trim();
  const badge = $(`#${prefix}-check`);
  const errEl = $(`#${prefix}-error`);
  if (errEl) errEl.textContent = "";
  if (prefix === "cb-ev") { S.coding.judgeExtBase = base; cbPersist(); }
  if (!base) { if (announce) toast("Base URL を入力してください"); return; }
  if (badge) { badge.className = "badge warn"; badge.innerHTML = '<span class="dot"></span>確認中…'; }
  try {
    const r = await api("/api/coding/external-check", {method: "POST", body: {
      base_url: base, api_key: $(`#${prefix}-key`).value,
      model: ($(`#${prefix}-model`) || {}).value || "",
    }});
    if (r.ok) {
      if (prefix === "cb-ev") S.coding.judgeCards = r.model_cards || [];
      else S.coding.extCards = r.model_cards || [];
      cbFillModelSelect(prefix, r.models || []);
      if (badge) {
        badge.className = "badge ok";
        badge.innerHTML = `<span class="dot"></span>OK (${r.models.length} モデル)`;
        badge.title = (r.models || []).slice(0, 30).join("\n");
      }
      cbApplyModelCard(prefix);
      if (announce) toast(r.warning ? `接続 OK。${r.warning}`
        : `接続 OK: モデル ${r.models.length} 件を取得しました`);
      /* 語彙を公開しない API (DashScope / Token Plan 等) は接続が成功したら自動で
         実測を 1 回走らせる。多くの API は不正値 1 回のエラーで語彙を返すので
         追加コストはほぼ無く、ユーザーがボタンを押さなくても xhigh 等が反映される。 */
      {
        const card = ((prefix === "cb-ev" ? S.coding.judgeCards : S.coding.extCards) || [])
          .find(c => c.id === cbModelValue(prefix));
        const hasVocab = card && card.supported_reasoning_efforts
          && card.supported_reasoning_efforts.length;
        if (!hasVocab && cbModelValue(prefix)) cbMeasureCapabilities(prefix, true);
      }
    } else {
      if (badge) { badge.className = "badge err"; badge.innerHTML = '<span class="dot"></span>失敗'; }
      if (errEl) errEl.textContent = `接続に失敗しました: ${r.error || "不明なエラー"}`;
      cbFillModelSelect(prefix, []);          // 一覧が取れない API は手入力へ
      if (announce) toast("接続に失敗しました: " + (r.error || "不明"));
    }
  } catch (e) {
    if (badge) { badge.className = "badge err"; badge.innerHTML = '<span class="dot"></span>失敗'; }
    if (errEl) errEl.textContent = `接続テストに失敗しました: ${e.message}`;
    cbFillModelSelect(prefix, []);
    if (announce) toast("接続テストに失敗しました: " + e.message);
  }
}
/* 取得したモデル一覧を select に反映。空 (取得失敗) なら手入力欄を出す。
   現在の選択を保ち、一覧に無ければ「手入力」へ落とす。 */
function cbFillModelSelect(prefix, models) {
  const sel = $(`#${prefix}-model-sel`), text = $(`#${prefix}-model`);
  if (!sel) return;
  const cur = (text && text.value.trim()) || (sel.value && sel.value !== "__manual__" ? sel.value : "");
  const opts = models.map(m => `<option value="${esc(m)}">${esc(m)}</option>`);
  sel.innerHTML = (models.length ? opts.join("") : `<option value="">(一覧を取得できません)</option>`)
    + `<option value="__manual__">(一覧に無いモデルを手入力)</option>`;
  if (models.includes(cur)) sel.value = cur;
  else if (cur) sel.value = "__manual__";
  else sel.value = models.length ? models[0] : "__manual__";
  cbSyncManual(prefix);
  // judge は画面再描画時に template から作り直すため、選択を状態にも反映しておく
  if (prefix === "cb-ev") { S.coding.judgeExtModel = cbModelValue(prefix); cbPersist(); }
}
function cbModelPicked(prefix) {
  cbSyncManual(prefix);
  if (prefix === "cb-ev") S.coding.judgeExtModel = cbModelValue("cb-ev");
  cbApplyModelCard(prefix);
  cbPersist();
  // モデルを切り替えたら、そのモデルの語彙が未確定なら自動で 1 回実測する
  // (同じ base|model はキャッシュして再実測しない)。ユーザーがボタンを押さなくても
  // 選んだモデルの xhigh 等がそのまま反映される。
  const base = $(`#${prefix}-base`) ? $(`#${prefix}-base`).value.trim() : "";
  const model = cbModelValue(prefix);
  const cards = (prefix === "cb-ev" ? S.coding.judgeCards : S.coding.extCards) || [];
  const card = cards.find(c => c.id === model);
  const hasVocab = card && card.supported_reasoning_efforts && card.supported_reasoning_efforts.length;
  S.coding._measured = S.coding._measured || {};
  const mkey = base + "|" + model;
  if (base && model && !hasVocab && !S.coding._measured[mkey]) {
    S.coding._measured[mkey] = true;
    cbMeasureCapabilities(prefix, true);
  }
}
/* select の選択を入力欄へ同期 (手入力モードなら入力欄を表示) */
function cbSyncManual(prefix) {
  const sel = $(`#${prefix}-model-sel`), text = $(`#${prefix}-model`);
  if (!sel || !text) return;
  if (sel.value === "__manual__") {
    text.classList.remove("hidden");
    if (!text.value.trim() && document.activeElement === sel) text.focus();
  } else {
    text.classList.add("hidden");
    text.value = sel.value;
  }
}
/* 実測: reasoning_effort の語彙を実リクエストで確かめる。
   不正値を 1 回送って許容値一覧が返る API は 1 リクエストで済む。
   /v1/models が語彙を公開しないクラウド API (DashScope 等) はこれが唯一の手段。 */
async function cbMeasureCapabilities(prefix, auto) {
  const base = $(`#${prefix}-base`).value.trim();
  const model = cbModelValue(prefix);
  const badge = $(`#${prefix}-check`);
  const errEl = $(`#${prefix}-error`);
  if (!base) { toast("Base URL を入力してください"); return; }
  if (!model) { toast("モデルを選択 (または入力) してください"); return; }
  S.coding._measured = S.coding._measured || {};
  S.coding._measured[base + "|" + model] = true;
  if (errEl) errEl.textContent = "";
  if (badge) { badge.className = "badge warn"; badge.innerHTML = '<span class="dot"></span>実測中…'; }
  try {
    const r = await api("/api/coding/external-capabilities", {method: "POST", body: {
      base_url: base, api_key: $(`#${prefix}-key`).value, model,
    }});
    if (badge) {
      badge.className = r.validated ? "badge ok" : "badge warn";
      badge.innerHTML = `<span class="dot"></span>${r.validated ? `実測 ${r.efforts.length} 段階` : "判定不能"}`;
    }
    if (!r.validated) {
      if (errEl && !auto) errEl.textContent = r.note || "対応する reasoning_effort の値を判定できませんでした";
      if (!auto) toast("対応する reasoning_effort の値を判定できませんでした: " + (r.note || ""));
      return;
    }
    // 結果をカードへ反映 (実行タブは語彙ドロップダウン、judge は judge 用ドロップダウン)
    const levels = ["off"].concat((r.efforts || []).filter(e => e !== "none"));
    if (prefix === "cb-ev") {
      S.coding.judgeEfforts = r.efforts || [];
      cbApplyJudgeLevels();
    } else {
      const tsel = $("#cb-thinking");
      const want = tsel.value;
      tsel.innerHTML = levels.map(l => `<option value="${l}">${l}</option>`).join("");
      tsel.value = levels.includes(want) ? want : levels[0];
      tsel.disabled = levels.length <= 1;
      $("#cb-think-note").textContent = `根拠: 実測 (${r.note || "実リクエストで確認"}・${r.requests} 回)`;
      const card = (S.coding.extCards || []).find(c => c.id === cbModelValue("cb-ext"));
      if (card) { card.supported_reasoning_efforts = r.efforts; card.efforts_source = "measured"; }
    }
    cbPersist();
    if (!auto) toast(`reasoning_effort の対応値を実測しました: ${r.efforts.length ? r.efforts.join(" / ") : "なし"}`);
  } catch (e) {
    if (badge) { badge.className = "badge err"; badge.innerHTML = '<span class="dot"></span>失敗'; }
    if (errEl) errEl.textContent = `実測に失敗しました: ${e.message}`;
    toast("実測に失敗しました: " + e.message);
  }
}
/* judge の thinking は語彙が実測できたときだけその段階を出す (既定は標準段階) */
function cbApplyJudgeLevels() {
  const tsel = $("#cb-ev-thinking");
  if (!tsel) return;
  const efforts = S.coding.judgeEfforts || [];
  const levels = efforts.length ? ["off"].concat(efforts.filter(e => e !== "none"))
                                : ["off", "minimal", "low", "medium", "high"];
  const want = tsel.value;
  tsel.innerHTML = levels.map(l => `<option value="${l}">${l}</option>`).join("");
  tsel.value = levels.includes(want) ? want : levels[0];
}
/* 手動で直したコンテキスト長をこのモデルの確定値として保存する */
async function cbSaveContext(prefix) {
  const base = $(`#${prefix}-base`).value.trim();
  const model = cbModelValue(prefix);
  const ctx = +$("#cb-ext-ctx").value;
  if (!base || !model || !ctx) return;
  try {
    await api("/api/coding/external-model", {method: "POST", body: {
      base_url: base, model, context_length: ctx}});
    $("#cb-ext-ctx-note").textContent = "(保存しました・次回から自動適用)";
  } catch { /* 保存失敗は致命的ではない (手入力値はそのまま使われる) */ }
}

/* 保存値の復元: 一覧未取得でも手入力モードで値を保持する */
function cbRestoreModel(prefix, value) {
  const sel = $(`#${prefix}-model-sel`), text = $(`#${prefix}-model`);
  if (!value) return;
  if (text) text.value = value;
  if (sel) sel.value = "__manual__";
  cbSyncManual(prefix);
}
function cbModelValue(prefix) {
  const sel = $(`#${prefix}-model-sel`), text = $(`#${prefix}-model`);
  if (sel && sel.value && sel.value !== "__manual__") return sel.value;
  return text ? text.value.trim() : "";
}
/* 選択中モデルのカードからコンテキスト長と thinking 段階を自動適用。
   語彙を公開するサーバー (FreeToken 等) はその段階、無い API は OpenAI 標準段階。 */
function cbApplyModelCard(prefix) {
  // judge は thinking を自前の欄で持つので、実行タブの語彙を書き換えない
  if (prefix === "cb-ev") return;
  const model = cbModelValue(prefix);
  const cards = S.coding.extCards || [];
  const card = cards.find(c => c.id === model);
  {
    if (!$("#cb-target") || $("#cb-target").value !== "external") return;
    const ctxEl = $("#cb-ext-ctx"), ctxNote = $("#cb-ext-ctx-note");
    if (card && card.context_length) {
      ctxEl.value = card.context_length;
      const src = card.context_source;
      ctxNote.textContent = src === "catalog" ? `(${card.context_note || "カタログ"})`
        : src === "guess" ? `(推定: ${card.context_note || "既知値"})`
        : src === "saved" ? "(このモデルの保存値)"
        : src === "api" ? "(/v1/models から自動取得)"
        : "(値の根拠不明)";
    } else {
      ctxNote.textContent = "(未取得 — 実際の値を入力すると保存されます)";
    }
  }
  const tsel = $("#cb-thinking");
  const efforts = card && card.supported_reasoning_efforts;
  let levels, note;
  if (efforts && efforts.length) {
    levels = ["off"].concat(efforts.filter(e => e !== "none"));
    note = card.efforts_source === "measured" ? "根拠: 実測 (実リクエストで確認)"
      : card.efforts_source === "saved" ? `根拠: 保存済みの実測値${card.efforts_note ? " (" + card.efforts_note + ")" : ""}`
      : "根拠: サーバーの effort 語彙 (/v1/models)";
  } else {
    levels = CB_EXT_LEVELS;
    note = "OpenAI 標準段階 (サーバーが語彙を公開しないため自動判定不可。非対応段階はエラーになります)";
  }
  const want = tsel.value;
  tsel.innerHTML = levels.map(l => `<option value="${l}">${l}</option>`).join("");
  tsel.value = levels.includes(want) ? want : levels[0];
  tsel.disabled = levels.length <= 1;
  $("#cb-think-note").textContent = note;
  cbPersist();
}
function cbPromptCount() {
  const b = $("#cb-backend"), f = $("#cb-frontend");
  if (b && $("#cb-backend-n")) $("#cb-backend-n").textContent = `${b.value.length} 文字`;
  if (f && $("#cb-frontend-n")) $("#cb-frontend-n").textContent = `${f.value.length} 文字`;
}
async function cbLoadAssets() {
  try {
    S.coding.assets = await api("/api/coding/assets");
    S.coding.status = await api("/api/coding/status");
  } catch { return; }
  const a = S.coding.assets;
  // 未入力の資材欄だけ既定値で埋める (ユーザーの編集は上書きしない)
  const fill = (id, v) => { const el = $(id); if (el && !el.value) el.value = v; };
  fill("#cb-skills", a.skills_dir); fill("#cb-agents", a.agents_path);
  fill("#cb-backend", a.backend_prompt); fill("#cb-frontend", a.frontend_prompt);
  cbPromptCount(); cbPersist();
  if (codingVisible()) renderCoding();
}
function cbResetField(kind) {
  const a = S.coding && S.coding.assets;
  if (!a) { toast("既定のプロンプトとスキルを読み込み中です"); return; }
  const map = {skills: ["#cb-skills", a.skills_dir], agents: ["#cb-agents", a.agents_path],
               backend: ["#cb-backend", a.backend_prompt], frontend: ["#cb-frontend", a.frontend_prompt]};
  const [id, v] = map[kind];
  $(id).value = v;
  cbPromptCount(); cbPersist();
}
/* モデル名自動取得 + thinking 選択肢 (モデルで設定できるものだけ) */
async function cbLoadModelOptions(refresh) {
  const d = S.coding;
  if ($("#cb-target") && $("#cb-target").value === "external") return;   // 外部 API は固定段階
  const pid = $("#cb-profile").value;
  d._optsPid = pid;
  const msel = $("#cb-model"), tsel = $("#cb-thinking");
  if (!pid) {
    msel.innerHTML = `<option value="">(開始時に自動解決)</option>`;
    tsel.innerHTML = `<option value="off">off</option>`;
    $("#cb-think-note").textContent = "";
    return;
  }
  const wantModel = msel.value || (d._restored && d._restored.model) || "";
  let wantThink = (tsel.options.length <= 1 && d._restored && d._restored.thinking) || tsel.value || "off";
  let o;
  try { o = await api(`/api/coding/model-options?profile_id=${encodeURIComponent(pid)}`); }
  catch (e) { if (refresh) toast("モデル情報の取得に失敗しました: " + e.message); return; }
  d.modelOpts = o;
  // モデル一覧: 取得できたら先頭を自動選択。未起動なら「開始時に自動解決」
  if (o.models && o.models.length) {
    msel.innerHTML = o.models.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    msel.value = o.models.includes(wantModel) ? wantModel : o.models[0];
  } else {
    msel.innerHTML = `<option value="">(開始時に自動解決)</option>`;
  }
  // thinking: 非思考モデルは off のみ / 思考モデルは off+on / effort 語彙があれば off+段階
  const levels = (o.thinking && o.thinking.levels) || ["off"];
  // 旧保存値 "on"/"high" は high があれば high、無ければサーバー既定段階へ読み替える
  // (Qwen3.8 の語彙は xhigh/medium/low で high が無く、放置すると off に落ちる)
  if (["on", "high"].includes(wantThink) && !levels.includes(wantThink) && levels.length > 1) {
    const cap0 = o.thinking || {};
    wantThink = levels.includes("high") ? "high"
      : (cap0.default && levels.includes(cap0.default)) ? cap0.default : levels[1];
  }
  tsel.innerHTML = levels.map(l => `<option value="${l}">${l}</option>`).join("");
  tsel.value = levels.includes(wantThink) ? wantThink : levels[0];
  tsel.disabled = levels.length <= 1;
  if (d._restored) { d._restored.model = ""; d._restored.thinking = ""; }
  const cap = o.thinking || {};
  $("#cb-think-note").textContent = cap.capable
    ? `根拠: ${cap.source}${cap.qwen ? " (enable_thinking 配線)" : ""}`
    : "このモデルは thinking 非対応 (off のみ)";
  if (refresh) toast(o.models && o.models.length
    ? `モデル ${o.models.length} 件を取得しました` : "サーバー未起動のためモデル名は開始時に解決します");
  cbPersist();
}
function cbSetTab(t) {
  if (!CB_TABS.includes(t)) return;
  S.coding.tab = t; cbPersist(); renderCoding();
  if (t === "eval") {
    api("/api/coding/evals").then(r => {
      S.coding.evals = r.evals || []; renderCodingEval();
    }).catch(() => {});
  }
}
async function cbPoll(force) {
  if (!S.coding) return;
  try {
    const d = await api("/api/coding/runs");
    S.coding.runs = d.runs || []; S.coding.active = d.active || null;
    if (codingVisible()) S.coding.status = await api("/api/coding/status");
    if (codingVisible() && (S.coding.tab === "eval" || S.coding.evals.some(e => e.status === "running"))) {
      const ev = await api("/api/coding/evals");
      S.coding.evals = ev.evals || [];
    }
  } catch { return; }
  bmBadge();   // 統合タブのバッジ (速度ベンチ / コーディングベンチ共通)
  // 実行中カードのハーネス表示: SSE でリアルタイム配信 (delta は追記描画)。
  // SSE が使えないときだけ 2.5 秒ポーリングにフォールバック。
  if (S.coding.active && codingVisible() && S.coding.tab === "run") {
    cbStreamEnsure();
    if (!S.coding.live.streamOk) await cbFetchLive();
  }
  try { if (codingVisible() || force) renderCoding(); }
  catch (e) { console.error("coding render error:", e); }
  // 開いている出力履歴が実行中の実行なら自動更新 (ライブ閲覧)。
  // SSE ミラーを共有できるなら取り直さない (二重取得防止)。
  const tx = S.coding.tx, lv = S.coding.live;
  if (tx.rid && !tx.loading &&
      S.coding.runs.some(r => r.id === tx.rid && ["queued", "running"].includes(r.status)) &&
      !(lv.streamOk && tx.rid === S.coding.active && tx.phase === lv.phase)) {
    cbFetchTranscript();
  }
}
async function cbInstallPi() {
  try {
    await api("/api/coding/pi/install", {method: "POST"});
    toast("pi のインストールを開始しました (npm install -g)");
  } catch (e) { toast("インストールの開始に失敗しました: " + e.message); }
  cbPoll(true);
}
async function cbStart() {
  const d = S.coding;
  const ext = $("#cb-target").value === "external";
  if (ext) {
    if (!$("#cb-ext-base").value.trim()) { toast("外部 API の Base URL を入力してください"); return; }
  } else if (!$("#cb-profile").value) { toast("プロファイルを選択してください"); return; }
  d.busy = true; renderCoding(); cbPersist();
  try {
    const body = {
      name: $("#cb-name").value,
      skills_dir: $("#cb-skills").value,
      agents_path: $("#cb-agents").value,
      backend_prompt: $("#cb-backend").value,
      frontend_prompt: $("#cb-frontend").value,
      thinking: $("#cb-thinking").value === "on" ? "high" : $("#cb-thinking").value,
      phase_timeout: +$("#cb-ptimeout").value || 1800,
      sandbox: $("#cb-sandbox").checked,
    };
    if (ext) {
      body.external = {
        base_url: $("#cb-ext-base").value.trim(),
        api_key: $("#cb-ext-key").value,
        model: cbModelValue("cb-ext"),
        name: $("#cb-ext-name").value.trim(),
        context_window: +$("#cb-ext-ctx").value || 128000,
      };
    } else {
      body.profile_id = $("#cb-profile").value;
      body.model = $("#cb-model").value;
      body.auto_start = $("#cb-autostart").checked;
      body.stop_after = $("#cb-stopafter").checked;
    }
    const run = await api("/api/coding/runs", {method: "POST", body});
    toast(`コーディングベンチを開始しました: ${run.name}`);
    d.logOpen = false;
    await cbPoll(true);
  } catch (e) { toast("開始に失敗しました: " + e.message); }
  finally { d.busy = false; renderCoding(); }
}
async function cbCancel(id) {
  await act("cb-cancel:" + id, async () => {
    try { await api(`/api/coding/runs/${id}/cancel`, {method: "POST"}); toast("中断を要求しました"); }
    catch (e) { toast("中断の要求に失敗しました: " + e.message); }
  }, { after: () => cbPoll(true) });
}
async function cbDelete(id) {
  if (!confirm("この実行履歴と生成ファイルを削除しますか？")) return;
  try { await api(`/api/coding/runs/${id}`, {method: "DELETE"}); toast("削除しました"); }
  catch (e) { toast("削除に失敗しました: " + e.message); }
  if (S.coding.selA === id) S.coding.selA = "";
  if (S.coding.selB === id) S.coding.selB = "";
  if (S.coding.tx.rid === id) S.coding.tx = {rid: "", phase: S.coding.tx.phase, data: null, loading: false, error: ""};
  cbPoll(true);
}
async function cbClearAll() {
  if (!confirm("完了済みのコーディングベンチ履歴をすべて削除しますか？ (生成ファイルも削除されます)")) return;
  try { const r = await api("/api/coding/runs", {method: "DELETE"}); toast(`${r.removed} 件削除しました`); }
  catch (e) { toast("削除に失敗しました: " + e.message); }
  S.coding.tx = {rid: "", phase: S.coding.tx.phase, data: null, loading: false, error: ""};
  cbPoll(true);
}
function cbRerun(id) {
  const r = S.coding.runs.find(x => x.id === id);
  if (!r) return;
  const p = r.params || {};
  const set = (fid, v) => { const el = $(fid); if (el && v != null) el.value = v; };
  set("#cb-skills", p.skills_dir); set("#cb-agents", p.agents_path);
  set("#cb-backend", p.backend_prompt); set("#cb-frontend", p.frontend_prompt);
  set("#cb-ptimeout", p.phase_timeout || 1800);
  $("#cb-sandbox").checked = p.sandbox !== false;
  if (r.external) {
    $("#cb-target").value = "external";
    set("#cb-ext-base", r.external.base_url);
    const msel = $("#cb-ext-model-sel");
    if (msel) {
      const has = Array.from(msel.options).some(o => o.value === (r.external.model || ""));
      msel.value = has ? r.external.model : "__manual__";
    }
    set("#cb-ext-model", r.external.model);
    cbSyncManual("cb-ext");
    set("#cb-ext-name", r.external.name); set("#cb-ext-ctx", p.external && p.external.context_window);
    $("#cb-ext-key").value = "";   // キーは履歴に残らないので再入力
    cbTargetChange();
    toast("外部 API 設定を読み込みました (API キーは再入力してください)");
  } else {
    $("#cb-target").value = "profile";
    cbTargetChange();
    set("#cb-profile", r.profile_id);
    $("#cb-autostart").checked = p.auto_start !== false;
    $("#cb-stopafter").checked = !!p.stop_after;
    // モデル / thinking は選択肢ロード後に適用 (effort 段階はそのまま復元)
    S.coding._restored = {profile: r.profile_id, model: p.model || "",
                          thinking: p.thinking || "off"};
    cbLoadModelOptions();
    toast("実行フォームに読み込みました");
  }
  cbPromptCount(); cbSetTab("run"); cbPersist();
}
/* 履歴から選んでビューアーで起動 (「履歴で選択して起動」の入口) */
async function cbViewRun(id) {
  const d = S.coding;
  if (!d.selA || d.selA === id) d.selA = id;
  else if (!d.selB || d.selB === id) d.selB = id;
  else d.selB = id;
  d.codeA = d.codeB = null;
  cbSetTab("viewer"); cbPersist();
  const side = d.selA === id ? "A" : "B";
  const r = d.runs.find(x => x.id === id);
  if (r && !r.preview && !["queued", "running"].includes(r.status)) {
    try { await api(`/api/coding/runs/${id}/preview`, {method: "POST"}); }
    catch (e) { toast("プレビューの起動に失敗しました: " + e.message); }
  }
  cbPoll(true);
}
function cbBadge(st) {
  const map = {completed: ["ok", "完了"], running: ["warn", "実行中"], queued: ["info", "待機"],
               failed: ["err", "失敗"], cancelled: ["", "中断"], lost: ["purple", "中断 (launcher 再起動)"]};
  const [cls, label] = map[st] || ["", st || "-"];
  return `<span class="badge ${cls}"><span class="dot"></span>${label}</span>`;
}
/* ------------------------------------------------------------- metrics 比較 */
/* フェーズ統計を実行単位の指標に集計 (古い履歴に無いフィールドは null) */
function cbAgg(r) {
  const phs = [r.phases && r.phases.backend, r.phases && r.phases.frontend].filter(Boolean);
  const sum = k => phs.reduce((a, p) => a + (p[k] || 0), 0);
  const calls = sum("tool_calls"), errs = sum("tool_errors");
  const tout = sum("tokens_out"), genSum = sum("gen_secs_sum"), genN = sum("gen_n");
  const ttftSum = sum("ttft_sum"), ttftN = sum("ttft_n");
  const turnSum = sum("turn_secs_sum"), turnN = sum("turn_n");
  return {
    secs: r.started_at != null && r.finished_at != null ? r.finished_at - r.started_at : null,
    bsecs: r.phases && r.phases.backend ? r.phases.backend.secs : null,
    fsecs: r.phases && r.phases.frontend ? r.phases.frontend.secs : null,
    turns: sum("turns"), calls, errs, errRate: calls ? errs / calls : null,
    tout, tin: sum("tokens_in"),
    genAvg: genN ? genSum / genN : null,
    turnAvg: turnN ? turnSum / turnN : null,
    ttftAvg: ttftN ? ttftSum / ttftN : null,
    tps: genSum > 0 ? tout / genSum : null,
    files: r.files ? r.files.count : 0, bytes: r.files ? r.files.bytes : 0,
  };
}
const CB_METRICS = [
  {k: "secs", label: "実装時間", fmt: v => fmtUp(v), better: "low"},
  {k: "bsecs", label: "うちバックエンド", fmt: v => fmtUp(v), better: "low"},
  {k: "fsecs", label: "うちフロントエンド", fmt: v => fmtUp(v), better: "low"},
  {k: "turns", label: "ターン数", fmt: v => v, better: null},
  {k: "calls", label: "ツール呼び出し", fmt: v => v, better: null},
  {k: "errs", label: "ツールエラー (率)", fmt: (v, a) => `${v} (${a.errRate != null ? Math.round(a.errRate * 100) : 0}%)`, better: "low"},
  {k: "tout", label: "生成トークン", fmt: v => v, better: null},
  {k: "tin", label: "入力トークン", fmt: v => v, better: null},
  {k: "genAvg", label: "平均思考 (生成) 時間/ターン", fmt: v => v != null ? v.toFixed(2) + "s" : "-", better: "low"},
  {k: "turnAvg", label: "平均ターン時間 (ツール込み)", fmt: v => v != null ? v.toFixed(2) + "s" : "-", better: "low"},
  {k: "ttftAvg", label: "平均 TTFT", fmt: v => v != null ? v.toFixed(2) + "s" : "-", better: "low"},
  {k: "tps", label: "平均デコード速度", fmt: v => v != null ? v.toFixed(1) + " tok/s" : "-", better: "high"},
  {k: "files", label: "生成ファイル数", fmt: v => v, better: null},
];
/* 実行を列にした比較表。better=low/high の行は最良値を緑で強調 (2 件以上で差があるとき) */
function cbMetricsTable(runs, key) {
  const aggs = runs.map(cbAgg);
  const head = `<tr><th class="cb-metric">指標</th>${runs.map((r, i) =>
    `<th title="${esc(r.profile_name)} / ${esc(r.model || "")}">${esc(r.name)}${i === 0 ? ' <span class="muted">(基準)</span>' : ""}<div class="muted" style="font-weight:400">${esc(r.model || r.profile_name)}</div></th>`).join("")}</tr>`;
  const rows = CB_METRICS.map(m => {
    const vals = aggs.map(a => a[m.k]);
    let best = -1;
    if (m.better && runs.length >= 2) {
      const nn = vals.map((v, i) => [v, i]).filter(([v]) => v != null);
      if (nn.length >= 2 && new Set(nn.map(([v]) => v)).size >= 2) {
        nn.sort((a, b) => m.better === "low" ? a[0] - b[0] : b[0] - a[0]);
        best = nn[0][1];
      }
    }
    return `<tr><td class="cb-metric">${m.label}</td>${vals.map((v, i) =>
      `<td class="${i === best ? "cb-best" : ""}">${v == null ? "-" : m.fmt(v, aggs[i])}</td>`).join("")}</tr>`;
  }).join("");
  return `<div class="bm-wrap" data-scrollkey="${esc(key)}"><table class="cb-table"><thead>${head}</thead><tbody>${rows}</tbody></table></div>`;
}
function cbCmpToggle(id) {
  const d = S.coding;
  const i = d.cmp.indexOf(id);
  if (i >= 0) d.cmp.splice(i, 1);
  else { d.cmp.push(id); if (d.cmp.length > 6) d.cmp.shift(); }
  cbPersist();
  cbCmpSync();                  // チェック状態を即座に in-place 反映 (上限で押し出された行も)
  renderCodingHistory(true);    // 比較表もフォーカス中に後回しせず即時反映
}
function cbCmpClear() { S.coding.cmp = []; cbPersist(); cbCmpSync(); renderCodingHistory(true); }
/* チェックボックスの DOM 状態を S.cmp に合わせる。ポーリング描画は「フォーカス中の
   入力は巻き込まない」ガードで後回しになるため、クリック直後はここで即時に同期する
   (dataset.base も引き直して formDirty の「未保存編集」誤認を防ぐ)。 */
function cbCmpSync() {
  const rowsEl = $("#cb-history [data-rows]");
  if (!rowsEl) return;
  rowsEl.querySelectorAll("[data-row]").forEach(row => {
    const cb = row.querySelector(".cb-cmp input");
    if (!cb) return;
    cb.checked = S.coding.cmp.includes(row.dataset.row);
    cb.dataset.base = cb.checked ? "1" : "0";
  });
}
/* ------------------------------------------------------------- 出力履歴 (transcript) */
/* モデルが実際に出力したトークン内容 (text / thinking / ツール引数) を履歴から見る。
   pi の生 JSONL (message_end) をバックエンドが解析して返す。実行中の実行は
   ポーリングごとに自動更新 (ライブ閲覧)。 */
async function cbToggleTranscript(id) {
  const d = S.coding;
  if (d.tx.rid === id) {
    d.tx = {rid: "", phase: d.tx.phase, data: null, loading: false, error: ""};
    renderCodingHistory(true);
    return;
  }
  d.tx = {rid: id, phase: d.tx.phase || "backend", data: null, loading: true, error: ""};
  renderCodingHistory(true);
  await cbFetchTranscript();
  renderCodingHistory(true);   // 取得完了もユーザー操作由来: フォーカス中に後回ししない
}
function cbTxPhase(phase) {
  const d = S.coding;
  if (!d.tx.rid || d.tx.phase === phase) return;
  d.tx.phase = phase; d.tx.data = null; d.tx.loading = true; d.tx.error = "";
  renderCodingHistory(true);
  cbFetchTranscript().then(() => renderCodingHistory(true));
}
async function cbFetchTranscript() {
  const d = S.coding;
  const rid = d.tx.rid;
  if (!rid) return;
  if (!d.tx.data) d.tx.loading = true;
  try {
    const r = await api(`/api/coding/runs/${rid}/transcript?phase=${d.tx.phase}`);
    if (d.tx.rid !== rid) return;          // 取得中に別の実行へ切り替わった
    d.tx.data = r; d.tx.error = "";
  } catch (e) { if (d.tx.rid === rid) d.tx.error = e.message; }
  if (d.tx.rid === rid) d.tx.loading = false;
  renderCodingHistory();
}
async function cbTxCopy() {
  const tx = S.coding.tx;
  if (!tx.data || (!(tx.data.items || []).length && !tx.data.messages.length))
    return toast("コピーする出力がありません");
  const toolTxt = t => `[tool] ${t.name} ${JSON.stringify(t.args ?? {})}`
    + (t.result ? `\n[result${t.is_error ? " ERROR" : ""}]\n${t.result}` : "");
  let txt;
  if ((tx.data.items || []).length) {
    // 見えているタイムラインそのまま (ツール実行結果も含める)
    txt = tx.data.items.map(it => {
      if (it.kind === "user") return "--- タスク ---\n" + (it.text || "");
      if (it.kind === "retry") return `[再試行 ${it.attempt} 回目] ${it.error || ""}`;
      if (it.kind === "tool") return toolTxt(it.tool || {});
      const parts = [];
      if (it.thinking) parts.push("[thinking]\n" + it.thinking);
      if (it.text) parts.push(it.text);
      for (const t of it.tools || []) parts.push(toolTxt(t));
      return "--- アシスタント ---\n" + parts.join("\n\n");
    }).join("\n\n");
  } else {
    txt = tx.data.messages.map(m => {
      const parts = [];
      if (m.thinking) parts.push("[thinking]\n" + m.thinking);
      if (m.text) parts.push(m.text);
      for (const t of m.tools || []) parts.push(`[tool] ${t.name} ${JSON.stringify(t.args ?? {})}`);
      return `--- #${m.i} ---\n` + parts.join("\n\n");
    }).join("\n\n");
  }
  try { await navigator.clipboard.writeText(txt); toast(`実装セッションをコピーしました (${txt.length.toLocaleString()} 文字)`); }
  catch { toast("クリップボードにコピーできませんでした。手動で選択してコピーしてください"); }
}
function cbTranscriptPanel(r) {
  const tx = S.coding.tx;
  const tabs = [["backend", "バックエンド"], ["frontend", "フロントエンド"]].map(([ph, lab]) =>
    `<button class="bm-tab cb-tx-tab ${tx.phase === ph ? "on" : ""}" onclick="cbTxPhase('${ph}')">${lab}</button>`).join("");
  let body;
  if (tx.loading && !tx.data) body = `<div class="muted" style="padding:10px">読み込み中…</div>`;
  else if (tx.error) body = `<div class="muted" style="padding:10px;color:var(--err)">取得失敗: ${esc(tx.error)}</div>`;
  else if (!tx.data || tx.data.missing) body = `<div class="muted" style="padding:10px">このフェーズの出力記録はまだありません (実行前か、記録の無い古い実行です)。</div>`;
  else if (!(tx.data.items || []).length && !tx.data.messages.length)
    body = `<div class="muted" style="padding:10px">アシスタント出力はまだありません。</div>`;
  else {
    // ハーネス GUI 形式 (実行中カードと共用)。実行中の実行はライブ footer 付き。
    // SSE ミラーが使えるならそれを描く (REST 取り直しを待たない)
    const lv = S.coding.live;
    const data = (lv.streamOk && tx.rid === S.coding.active && tx.phase === lv.phase && lv.data)
      ? lv.data : tx.data;
    const isLive = ["queued", "running"].includes(r.status);
    body = `<div class="cb-sess flat">${cbSessionBody(data, r, tx.phase, `tx:${r.id}:${tx.phase}`, isLive)}</div>`;
  }
  return `<div class="cb-tx">
    <div class="row" style="gap:8px;flex-wrap:wrap;align-items:center">
      <b style="font-size:12.5px">${IC("article")} 実装セッション</b>
      <div class="bm-tabs cb-tx-tabs">${tabs}</div>
      <span class="grow"></span>
      <button class="ghost" onclick="cbTxCopy()" style="min-height:30px;padding:3px 9px;font-size:11.5px">${IC("clipboard")} コピー</button>
      <button class="ghost" onclick="cbToggleTranscript('${r.id}')" style="min-height:30px;padding:3px 9px;font-size:11.5px">${IC("chev_up")} 閉じる</button>
    </div>
    <div class="cb-tx-body" data-logkey="tx:${r.id}:${tx.phase}">${body}</div>
  </div>`;
}
/* ------------------------------------------------------------- ハーネス GUI 表示 */
/* pi の出力タイムライン (transcript API の items / live) を Claude Code / Codex /
   DSH のセッション画面と同じ形式で描く: タスク → アシスタントの思考 (折りたたみ) /
   本文 → ツールカード (名前 + 要約 + 成否 + 引数 / 実行結果) → 生成中ライブ表示。
   実行中カード (cbRenderLiveSession) と履歴の出力パネル (cbTranscriptPanel) で共用。 */
function cbToolIcon(name) {
  const map = {bash: "bolt", read: "file", write: "save", edit: "edit",
               grep: "search", glob: "search", find: "search", ls: "file"};
  return IC(map[name] || "wrench");
}
function cbToolBrief(t) {
  if (t.brief) return t.brief;
  const a = t.args;
  if (!a || typeof a !== "object" || a._truncated) return "";
  return String(a.command || a.file_path || a.path || a.pattern || "");
}
/* ツールカードの引数部: bash=コマンド / write=本文 / edit=差分風 / 他=JSON。
   引数生成中 (streaming) は未確定の生 JSON 断片をそのまま見せる。 */
function cbToolArgsHtml(t) {
  if (t.status === "streaming" && t.args_raw)
    return `<div class="cb-tool-lab">引数 <span class="muted">(生成中)</span></div>
      <pre class="mono cb-tool-streamargs">${esc(t.args_raw)}</pre>`;
  const a = t.args;
  if (a == null) return "";
  if (a._truncated)
    return `<div class="cb-tool-lab">引数 <span class="muted">(大きいため冒頭のみ・全 ${(a.size || 0).toLocaleString()} 文字)</span></div>
      <pre class="mono">${esc(a.preview || "")}</pre>`;
  const path = a.file_path || a.path || "";
  if (t.name === "bash" && a.command != null)
    return `<div class="cb-tool-lab">コマンド</div><pre class="mono">${esc(a.command)}</pre>`;
  if (t.name === "write" && a.content != null)
    return `<div class="cb-tool-lab">書き込み <span class="mono">${esc(path)}</span> <span class="muted">(${String(a.content).split("\n").length} 行)</span></div>
      <pre class="mono">${esc(a.content)}</pre>`;
  if (t.name === "edit" && (a.old_string != null || a.new_string != null)) {
    const diff = (s, p) => String(s).split("\n").map(l => p + " " + l).join("\n");
    return `<div class="cb-tool-lab">編集 <span class="mono">${esc(path)}</span>${a.replace_all ? " <span class=\"muted\">(全置換)</span>" : ""}</div>`
      + (a.old_string != null ? `<pre class="mono cb-tool-old">${esc(diff(a.old_string, "-"))}</pre>` : "")
      + (a.new_string != null ? `<pre class="mono cb-tool-new">${esc(diff(a.new_string, "+"))}</pre>` : "");
  }
  return `<div class="cb-tool-lab">引数</div><pre class="mono">${esc(JSON.stringify(a, null, 2))}</pre>`;
}
function cbToolOutHtml(t) {
  if (!t.result && ["queued", "streaming", "running"].includes(t.status))
    return `<div class="cb-tool-run muted"><span class="spin"></span> ${
      t.status === "running" ? "実行中…" : t.status === "streaming" ? "引数を生成中…" : "実行待ち…"}</div>`;
  if (t.result == null || t.result === "")
    return t.status === "done" ? `<div class="muted" style="font-size:11px">(出力なし)</div>` : "";
  const cut = (t.result_size || 0) > t.result.length;
  return `<div class="cb-tool-out ${t.is_error ? "err" : ""}">
    <div class="cb-tool-lab">結果 <span class="muted">${(t.result_size || 0).toLocaleString()} 文字 / ${(t.result_lines || 0).toLocaleString()} 行${cut ? "・省略あり" : ""}</span></div>
    <pre class="mono">${esc(t.result)}</pre></div>`;
}
/* ツール 1 件 = 折りたたみカード。閉じていても 1 行目 (peek) で結果がわかる */
function cbToolCard(t, key) {
  if (!t) return "";
  const st = t.status || "done";
  const icon = st === "running" || st === "streaming" ? `<span class="spin"></span>`
    : st === "error" ? `<span class="cb-tool-x">✕</span>`
    : st === "done" ? `<span class="cb-tool-ok">✓</span>` : `<span class="cb-tool-q">…</span>`;
  let stlab;
  if (st === "running") {
    const el = t.started_at ? Math.max(0, Math.floor(Date.now() / 1000 - t.started_at)) : null;
    stlab = `実行中${el != null ? ` ${el}s` : ""}`;
  } else if (st === "streaming") stlab = "引数生成中";
  else if (st === "queued") stlab = "待機";
  else if (st === "error") stlab = "エラー";
  else stlab = t.secs != null ? `${t.secs}s` : "完了";
  const peek = String(t.result || "").split("\n").find(l => l.trim()) || "";
  return `<details class="cb-tool ${st}" data-detailkey="${key}">
    <summary>
      <span class="cb-tool-ic">${cbToolIcon(t.name)}</span>
      <b class="cb-tool-name mono">${esc(t.name || "?")}</b>
      <span class="cb-tool-brief mono">${esc(cbToolBrief(t))}</span>
      <span class="cb-tool-st">${icon} ${stlab}</span>
      ${peek ? `<span class="cb-tool-peek mono">${esc(peek.slice(0, 160))}</span>` : ""}
    </summary>
    <div class="cb-tool-body">${cbToolArgsHtml(t)}${cbToolOutHtml(t)}</div>
  </details>`;
}
function cbUserHtml(it, key) {
  const text = it.text || "";
  if (text.length <= 160)
    return `<div class="cb-s-user"><div class="cb-s-who">${IC("send")} タスク</div>
      <div class="cb-s-taskbody mono">${esc(text)}</div></div>`;
  const first = text.split("\n")[0].slice(0, 100);
  return `<div class="cb-s-user">
    <div class="cb-s-who">${IC("send")} タスク <span class="cb-s-meta">${text.length.toLocaleString()} 文字</span></div>
    <details class="cb-s-task" data-detailkey="${key}:task">
      <summary><span class="mono ellip">${esc(first)}</span> <span class="muted">… 全文を見る</span></summary>
      <pre class="cb-s-taskbody mono">${esc(text)}</pre>
    </details></div>`;
}
function cbAssistantHtml(it, key, idx) {
  const ts = it.ts ? new Date(it.ts).toLocaleTimeString("ja-JP", {hour: "2-digit", minute: "2-digit", second: "2-digit"}) : "";
  const think = it.thinking ? `<details class="cb-s-think" data-detailkey="${key}:th${idx}">
      <summary>${IC("sparkle")} 思考 <span class="muted">(${it.thinking.length.toLocaleString()} 文字)</span></summary>
      <div class="cb-s-thinkbody">${esc(it.thinking)}</div></details>` : "";
  const text = it.text ? `<div class="cb-s-text">${pgMd(it.text)}</div>` : "";
  const tools = (it.tools || []).map((t, j) => cbToolCard(t, `${key}:t${idx}_${j}`)).join("");
  const err = it.error ? `<div class="cb-s-err">${IC("alert")} ${esc(it.error)}</div>` : "";
  return `<div class="cb-s-msg">
    <div class="cb-s-who">${IC("sparkle")} アシスタント <span class="cb-s-meta">出力 ${(it.tokens_out || 0).toLocaleString()} tok${ts ? ` · ${ts}` : ""}</span></div>
    ${think}${text}${tools}${err}</div>`;
}
/* 生成途中の部分メッセージ (ライブ)。delta 追記時はこの枠だけ差し替える。 */
function cbPartialHtml(pm, key) {
  const think = pm.thinking ? `<details class="cb-s-think" open data-detailkey="${key}:lth">
      <summary>${IC("sparkle")} 思考中… <span class="muted">(${pm.thinking.length.toLocaleString()} 文字)</span></summary>
      <div class="cb-s-thinkbody">${esc(pm.thinking.length > 4000 ? "…" + pm.thinking.slice(-4000) : pm.thinking)}</div></details>` : "";
  let src = pm.text || "";
  if ((src.match(/```/g) || []).length % 2) src += "\n```";   // 配信中の未閉フェンス対策
  const text = src ? `<div class="cb-s-text cb-cursor">${pgMd(src)}</div>` : "";
  const tools = (pm.tools || []).map((t, j) => cbToolCard(t, `${key}:lt${j}`)).join("");
  return `<div class="cb-s-who">${IC("sparkle")} アシスタント <span class="cb-s-meta">生成中…</span></div>
    ${think}${text}${tools}`;
}
/* 部分メッセージの枠 (ライブは専用容器に入れて delta 追記だけにする) */
function cbPartialBlock(pm, key) {
  return `<div class="cb-s-msg">${cbPartialHtml(pm, key)}</div>`;
}
/* タイムライン本体 (確定 items)。footer / 部分メッセージは容器を分離してあり、
   ライブ側は「変わった容器だけ」書き換える (全面再描画 = 体感リフレッシュ防止)。
   withPartial=false はライブ用 (部分メッセージは専用容器が描く)。 */
function cbSessionTimeline(data, phase, key, live, withPartial = true) {
  const items = data.items || [];
  let html = "";
  if (data.dropped)
    html += `<div class="cb-s-note">${IC("info")} 出力が大きいため古い ${data.dropped} 件を省略し、最新側を表示しています。</div>`;
  let ai = 0;
  items.forEach((it, i) => {
    if (it.kind === "user") html += cbUserHtml(it, key);
    else if (it.kind === "assistant") html += cbAssistantHtml(it, key, ai++);
    else if (it.kind === "tool") html += cbToolCard(it.tool, `${key}:x${i}`);
    else if (it.kind === "retry")
      html += `<div class="cb-s-retry">${IC("alert")} 再試行 (${esc(it.attempt)} 回目): ${esc(it.error)}</div>`;
  });
  const lv = data.live || {};
  if (withPartial && live && lv.generating && lv.partial)
    html += cbPartialBlock(lv.partial, key);
  if (!items.length && !(live && lv.generating))
    html += `<div class="cb-s-empty muted">${live ? "まもなく出力が始まります…" : "アシスタント出力はまだありません。"}</div>`;
  return html;
}
function cbSessionFoot(data, run) {
  const lv = data.live || {};
  const pm = lv.partial;
  const p = (run && run.progress) || {};
  const act = (lv.running_tools || []).length ? `${lv.running_tools.join(" / ")} を実行中`
    : lv.generating ? (pm && pm.text ? "応答を生成中"
        : pm && (pm.tools || []).length ? "ツール呼び出しを生成中" : "思考中")
    : "次の応答を待機中";
  return `<div class="cb-s-live"><span class="cb-s-pulse"></span> <span class="cb-s-act">${esc(act)}</span>
    <span class="muted">経過 ${fmtUp(p.elapsed || 0)} ・ ターン ${p.turns || 0}</span></div>`;
}
/* 履歴パネル用 (枠ごと描画)。ライブカードは cbRenderLiveSession が分離描画。 */
function cbSessionBody(data, run, phase, key, live) {
  return cbSessionTimeline(data, phase, key, live) + (live && run ? cbSessionFoot(data, run) : "");
}
/* 実行中カードのセッション枠。骨格 (items / foot) は一度だけ作り、以降は
   items = タイムライン変化時のみ setHtml / foot = 数値だけ in-place。
   スクロール位置・details 開閉は logScrollSnap/Back で保持する。 */
function cbRenderLiveSession(run) {
  const el = $("#cb-live-session");
  if (!el || !run) return;
  const lv = S.coding.live;
  const ph = ["backend", "frontend"].includes(run.progress.phase) ? run.progress.phase : lv.phase;
  if (!el.firstElementChild || el._phase !== ph || el._rid !== run.id) {
    el.innerHTML = `<div class="cb-sess" data-logkey="cb-live-sess"><div data-live="items"></div><div data-live="partial"></div><div data-live="foot"></div></div>`;
    el._phase = ph; el._rid = run.id; el._forceBottom = true;
  }
  const itemsEl = el.querySelector('[data-live="items"]');
  const partialEl = el.querySelector('[data-live="partial"]');
  const footEl = el.querySelector('[data-live="foot"]');
  const hasData = lv.rid === run.id && lv.phase === ph && lv.data;
  const key = `live:${run.id}:${ph}`;
  const html = hasData
    ? cbSessionTimeline(lv.data, ph, key, true, false)
    : `<div class="cb-s-empty muted">${lv.rid === run.id && lv.error ? "取得失敗: " + esc(lv.error)
      : lv.loading ? "出力を読み込み中…" : "まもなく出力が始まります…"}</div>`;
  const snap = logScrollSnap(el);
  setHtml(itemsEl, html, "cb-live-items",
    () => cbRenderLiveSession(S.coding.runs.find(r => r.id === run.id) || run));
  // 部分メッセージは専用容器: delta 追記 (cbLivePartial) と同じ节点を共有
  const phtml = (hasData && lv.data.live && lv.data.live.generating && lv.data.live.partial)
    ? cbPartialBlock(lv.data.live.partial, key) : "";
  cbPartialScrollSnap(partialEl);
  setHtml(partialEl, phtml, "cb-live-partial", () => cbLivePartial());
  cbPartialScrollBack(partialEl);
  logScrollBack(el, snap);
  const foot = hasData ? cbSessionFoot(lv.data, run) : "";
  if (footEl._html !== foot) { footEl.innerHTML = foot; footEl._html = foot; }
  if (el._forceBottom) {
    const sc = el.querySelector(".cb-sess");
    if (sc) sc.scrollTop = sc.scrollHeight;   // フェーズ切替 / 新実行は末尾から
    el._forceBottom = false;
  }
}
/* 末尾追従: 直前まで末尾にいたときだけ新着へスクロール (読み返し中は動かさない) */
function cbLiveFollow() {
  const sc = $("#cb-live-session .cb-sess");
  if (sc && sc.scrollHeight - sc.scrollTop - sc.clientHeight < 120) sc.scrollTop = sc.scrollHeight;
}
/* 部分メッセージ内のスクロール枠 (思考 / 生成中引数) の末尾追従。
   書き換わらないラッパー节点に状態を持たせる: 初出は既定で追従 / 末尾滞在中は追従 /
   上へスクロールしたら位置保持。innerHTML 差し替えでスクロールが先頭に戻るのを防ぐ
   (data-logkey の初出オーバーフロー非追従問題を避けるため専用処理)。 */
const CB_PARTIAL_SCROLL = [["think", ".cb-s-thinkbody"], ["args", ".cb-tool-streamargs"]];
function cbPartialScrollSnap(node) {
  if (!node) return;
  node._pscroll = node._pscroll || {};
  for (const [key, sel] of CB_PARTIAL_SCROLL) {
    const el = node.querySelector(sel);
    if (!el) { node._pscroll[key] = undefined; continue; }   // 枠無し → 次回初出は追従
    node._pscroll[key] = {stick: el.scrollHeight - el.scrollTop - el.clientHeight < 60,
                          top: el.scrollTop};
  }
}
function cbPartialScrollBack(node) {
  if (!node || !node._pscroll) return;
  for (const [key, sel] of CB_PARTIAL_SCROLL) {
    const el = node.querySelector(sel);
    if (!el) continue;
    const s = node._pscroll[key];
    el.scrollTop = (s && s.stick === false) ? (s.top || 0) : el.scrollHeight;
  }
}
/* delta 追記: 部分メッセージ枠だけ 120ms スロットルで差し替え (全面再描画しない) */
let _cbPartialTimer = 0;
function cbLivePartial() {
  if (_cbPartialTimer) return;
  _cbPartialTimer = setTimeout(() => {
    _cbPartialTimer = 0;
    const run = S.coding.runs.find(r => r.id === S.coding.active);
    const lv = S.coding.live;
    if (!run || !lv.data || !lv.data.live || !lv.data.live.partial) return;
    const node = $('#cb-live-session [data-live="partial"]');
    if (!node) { cbRenderLiveSession(run); cbLiveFollow(); return; }
    cbPartialScrollSnap(node);
    const wrote = setHtml(node, cbPartialBlock(lv.data.live.partial, `live:${run.id}:${lv.phase}`),
      "cb-live-partial", () => cbLivePartial());
    if (wrote) { cbPartialScrollBack(node); cbLiveFollow(); }
  }, 120);
}
/* カウンタ (ターン / ツール / tokens / 経過) は data-f フックで in-place 更新 */
function cbLiveCounters(run) {
  const el = $("#cb-active");
  if (el && el.childElementCount) patchFields(el, cbActiveCard(run));
}
/* ツール状態をミラー (items / partial) へ反映。running_tools も増減する。 */
function cbLiveTool(tool, t) {
  const data = S.coding.live.data;
  if (!data || !tool) return;
  const live = data.live = data.live || {generating: false, partial: null, running_tools: []};
  let entry = null;
  if (live.partial) entry = (live.partial.tools || []).find(x => x.id === tool.id);
  if (!entry) for (const it of data.items || []) {
    if (it.kind === "assistant") entry = (it.tools || []).find(x => x.id === tool.id);
    else if (it.kind === "tool" && it.tool && it.tool.id === tool.id) entry = it.tool;
    if (entry) break;
  }
  if (!entry) {
    if (t === "tool_start" || t === "tool_end") { data.items.push({kind: "tool", tool}); entry = tool; }
    else return;
  } else Object.assign(entry, tool);
  const rt = live.running_tools || (live.running_tools = []);
  const name = entry.name || tool.name || "?";
  if (entry.status === "running") { if (!rt.includes(name)) rt.push(name); }
  else { const i = rt.indexOf(name); if (i >= 0) rt.splice(i, 1); }
}
/* SSE イベント → ミラー更新 + 必要最小限の DOM 更新。
   delta = 部分枠だけ / 離散イベント = タイムライン再描画 (スクロール・開閉は保持)。 */
function cbLiveEvent(msg) {
  const d = S.coding, lv = d.live;
  const run = d.runs.find(r => r.id === d.active);
  if (!run || lv.rid !== run.id) return;
  const t = msg.t;
  if (t === "hello") {
    lv.streamOk = true; lv.loading = false; lv.error = "";
    if (["backend", "frontend"].includes(msg.phase)) {
      lv.phase = msg.phase;
      lv.data = msg.data || {items: [], live: {generating: false, partial: null, running_tools: []}, dropped: 0};
    }
    if (msg.progress) Object.assign(run.progress, msg.progress);
    cbRenderLiveSession(run); cbLiveFollow();
    return;
  }
  if (t === "resync") { cbFetchLive().then(() => { cbRenderLiveSession(run); cbLiveFollow(); }); return; }
  if (t === "status") {
    run.status = msg.status;
    if (msg.error) run.error = msg.error;
    if (msg.warning) run.warning = msg.warning;
    if (["completed", "failed", "cancelled", "lost"].includes(msg.status)) {
      cbStreamClose(); d.active = null;
    }
    renderCoding();
    return;
  }
  if (t === "phase") {
    if (msg.progress) Object.assign(run.progress, msg.progress);
    else run.progress.phase = msg.phase;
    if (["backend", "frontend"].includes(msg.phase)) {
      lv.phase = msg.phase;
      lv.data = msg.data || {items: [], live: {generating: false, partial: null, running_tools: []}, dropped: 0};
      lv.loading = false;
      cbRenderLiveSession(run); cbLiveFollow();
    } else { lv.data = null; renderCoding(); }
    return;
  }
  if (t === "progress") {
    Object.assign(run.progress, msg.progress || {});
    cbLiveCounters(run); cbRenderLiveSession(run);
    return;
  }
  if (!lv.data || (msg.phase && msg.phase !== lv.phase)) return;
  const data = lv.data;
  const live = data.live = data.live || {generating: false, partial: null, running_tools: []};
  if (t === "delta") {
    if (!live.partial) { live.generating = true; live.partial = {thinking: "", text: "", tools: []}; }
    const pm = live.partial;
    if (msg.thinking) pm.thinking = (pm.thinking + msg.thinking).slice(0, 49152);
    if (msg.text) pm.text = (pm.text + msg.text).slice(0, 49152);
    cbLivePartial();
    return;
  }
  if (t === "tc_delta") {
    // 生成中のツール引数断片を該当ツールへ追記
    const pm = live.partial;
    if (pm && msg.tools) for (const [id, frag] of Object.entries(msg.tools)) {
      const entry = (pm.tools || []).find(x => x.id === id);
      if (entry) entry.args_raw = ((entry.args_raw || "") + frag).slice(0, 32768);
    }
    cbLivePartial();
    return;
  }
  if (t === "msg_start") {
    live.generating = true;
    live.partial = live.partial || {thinking: "", text: "", tools: []};
  } else if (t === "tc_start") {
    if (!live.partial) { live.generating = true; live.partial = {thinking: "", text: "", tools: []}; }
    if (!live.partial.tools.some(x => x.id === msg.id))
      live.partial.tools.push({id: msg.id, name: msg.name, args: null, status: "streaming"});
  } else if (t === "tc_end" || t === "tool_start" || t === "tool_end" || t === "tool_partial") {
    cbLiveTool(msg.tool, t);
  } else if (t === "msg_end") {
    data.items.push(msg.item);
    live.generating = false; live.partial = null;
  } else if (t === "retry") {
    data.items.push(msg.item);
  } else return;
  cbRenderLiveSession(run); cbLiveFollow();
}
/* EventSource 管理: 実行中かつ実行タブ表示中だけ接続。SSE が使えない環境
   (プロキシ切断等) では cbFetchLive の 2.5 秒ポーリングにフォールバックする。 */
function cbStreamEnsure() {
  const d = S.coding;
  const run = d.runs.find(r => r.id === d.active);
  const want = run && codingVisible() && d.tab === "run" && ["queued", "running"].includes(run.status);
  if (!want) { cbStreamClose(); return; }
  if (d.live.es && d.live.rid === run.id) return;
  cbStreamClose();
  d.live.rid = run.id; d.live.data = null; d.live.loading = true; d.live.error = "";
  if (typeof EventSource === "undefined") return;
  let es;
  try { es = new EventSource(`/api/coding/runs/${encodeURIComponent(run.id)}/stream`); }
  catch { return; }
  d.live.es = es;
  es.onmessage = e => { let m; try { m = JSON.parse(e.data); } catch { return; } cbLiveEvent(m); };
  es.onerror = () => {
    // 自動再接続は EventSource に任せる。完全に閉じたらポーリングへ fallback
    if (es.readyState === EventSource.CLOSED && d.live.es === es) {
      d.live.es = null; d.live.streamOk = false;
    }
  };
}
function cbStreamClose() {
  const d = S.coding;
  if (d.live.es) { d.live.es.close(); d.live.es = null; }
  d.live.streamOk = false;
}
/* フォールバック / resync 用: REST でタイムラインを取り直す */
async function cbFetchLive() {
  const d = S.coding;
  const run = d.runs.find(r => r.id === d.active);
  if (!run) {
    if (d.live.rid) { d.live.rid = ""; d.live.data = null; d.live.loading = false; d.live.error = ""; }
    return;
  }
  const ph = run.progress && run.progress.phase;
  if (!["backend", "frontend"].includes(ph)) return;
  if (d.live.rid !== run.id || d.live.phase !== ph) {
    d.live.rid = run.id; d.live.phase = ph; d.live.data = null; d.live.error = "";
  }
  if (d.live.loading) return;
  d.live.loading = true;
  const rid = run.id;
  try {
    const r = await api(`/api/coding/runs/${rid}/transcript?phase=${ph}`);
    if (d.live.rid === rid && d.live.phase === ph) { d.live.data = r; d.live.error = ""; }
  } catch (e) { if (d.live.rid === rid && d.live.phase === ph) d.live.error = e.message; }
  d.live.loading = false;
}
/* ------------------------------------------------------------- live card */
async function cbToggleLog() {
  S.coding.logOpen = !S.coding.logOpen;
  if (S.coding.logOpen) await cbFetchLog();
  renderCoding();
}
async function cbFetchLog() {
  const d = S.coding;
  const run = d.runs.find(r => r.id === d.active);
  const phase = run && ["backend", "frontend"].includes(run.progress.phase)
    ? run.progress.phase : d.logPhase;
  d.logPhase = phase;
  try {
    const r = await api(`/api/coding/runs/${d.active}/log?phase=${phase}`);
    d.logText = (r.log || "") + (r.stderr ? "\n--- stderr ---\n" + r.stderr : "");
  } catch { d.logText = "(ログ取得失敗)"; }
}
function renderCodingActive(run) {
  const el = $("#cb-active");
  if (!el) return;
  if (!run) {
    /* 完了で active が null になったらカードを消す。setHtml のキャッシュは使わない:
       ライブカードは innerHTML 直書きでキャッシュと同期していないため、setHtml("") が
       「変更なし」と誤認して完了済みカードが残る (手動更新まで実行タブに残る事故)。 */
    const redo = () => renderCodingActive(S.coding.runs.find(r => r.id === S.coding.active) || null);
    if (el.childElementCount && (uiScrolling() || uiBusyIn(el))) { deferRender("cb-act", redo); return; }
    if (el.childElementCount) { el.innerHTML = ""; S.coding._act = ""; }
    return;
  }
  // セッション枠はカード骨格と独立: キャッシュ一致 / in-place 更新でも毎ポーリング進める
  cbRenderLiveSession(run);
  const html = cbActiveCard(run);
  // ライブ更新は実行中だけ。完了済みカードは内容が変わらない限り組み直さない
  if (html === S.coding._act && el.childElementCount) return;
  /* 骨格が変わらなければライブ欄 (経過 / カウンタ / フェーズ / 状態) だけ in-place。
     カード内でテキスト選択していてもライブ更新は止まらない (選択中のノードは
     書き換えないので選択も解除されない)。全体組み直しは骨格変更時だけ。 */
  if (el.childElementCount && cbActivePatch(el, run, html)) { S.coding._act = html; return; }
  // 骨格変更 (実行切替 / ログ開閉 / 警告の出現 / フェーズ枠の切替): 操作中なら後回し
  if (el.childElementCount && (uiScrolling() || uiBusyIn(el))) { deferRender("cb-act", () => renderCodingActive(S.coding.runs.find(r => r.id === S.coding.active) || null)); return; }
  S.coding._act = html;
  el._struct = cbActiveStruct(run);
  el.innerHTML = html;
  cbRenderLiveSession(run);   // 骨格組み直しの後はセッション枠を埋め直す
}
/* 骨格シグネチャ: 要素の有無 / 固定文字列を変えるフィールドだけ。これが同じなら
   残りは数値のみ = data-f フックで in-place 書き換えできる。 */
function cbActiveStruct(run) {
  const p = run.progress || {};
  return JSON.stringify([run.id, run.status, run.warning || "", S.coding.logOpen,
    !!p.tool_errors, p.gen_avg != null, !!p.last_tool, !!S.busy["cb-cancel:" + run.id],
    ["backend", "frontend"].includes(p.phase),
    run.model || "", run.profile_name, !!(run.params && run.params.sandbox === false)]);
}
function cbActivePatch(el, run, html) {
  if (el._struct !== cbActiveStruct(run)) return false;
  patchFields(el, html);
  return true;
}
/* 実行中カードの HTML (完了後は固定 = キャッシュで書き換えスキップ) */
function cbActiveCard(run) {
  const p = run.progress || {};
  const steps = ["launching", "waiting", "backend", "frontend", "scanning"];
  const idx = steps.indexOf(p.phase);
  const stepHtml = steps.map((s, i) => {
    const cls = i < idx ? "ok" : i === idx ? "warn" : "";
    return `<span class="badge ${cls}"><span class="dot"></span>${CB_PHASES[s] || s}</span>`;
  }).join(`<span class="muted">→</span>`);
  return `
  <div class="card cb-live">
    <div class="row">
      <b class="grow ellip">${esc(run.name)}</b>
      <span data-f="badge">${cbBadge(run.status)}</span>
      <button class="danger" onclick="cbCancel('${run.id}')" style="min-height:34px;padding:5px 12px" ${S.busy["cb-cancel:"+run.id]?"disabled":""}>${S.busy["cb-cancel:"+run.id]?'<span class="spin"></span> 中断中…':`${IC("stop")} 中断`}</button>
    </div>
    <div class="row" data-f="steps" style="gap:6px;margin-top:8px">${stepHtml}</div>
    <div class="row" style="gap:14px;margin-top:8px;flex-wrap:wrap">
      <span class="muted">ターン <b data-f="turns">${p.turns || 0}</b></span>
      <span class="muted">ツール <b data-f="tools">${p.tool_calls || 0}</b></span>
      ${p.tool_errors ? `<span class="muted" style="color:var(--err)">ツールエラー <b data-f="errors">${p.tool_errors}</b></span>` : ""}
      <span class="muted">tokens <b data-f="tokens">${(p.tokens_in || 0) + (p.tokens_out || 0)}</b> <span data-f="tokio">(in ${p.tokens_in || 0} / out ${p.tokens_out || 0})</span></span>
      <span class="muted">経過 <b data-f="elapsed">${fmtUp(p.elapsed || 0)}</b></span>
      ${p.gen_avg != null ? `<span class="muted">平均思考 <b data-f="genavg">${p.gen_avg}s</b>/ターン</span>` : ""}
      ${p.last_tool ? `<span class="badge info" data-f="lasttool">${IC("wrench")} ${esc(p.last_tool)}</span>` : ""}
    </div>
    ${run.warning ? `<div class="cb-warn">${IC("alert")} ${esc(run.warning)}</div>` : ""}
    ${["backend", "frontend"].includes(p.phase)
      ? `<div id="cb-live-session"></div>`
      : `<div class="cb-sess-wait muted">${IC("hourglass")} ${esc(CB_PHASES[p.phase] || p.phase || "待機")}…</div>`}
    <div class="row" style="margin-top:8px">
      <button class="ghost" onclick="cbToggleLog()" style="min-height:32px;padding:4px 10px">${IC("article")} ${S.coding.logOpen ? "pi ログを隠す" : "pi ログを見る"}</button>
      <span class="muted" style="font-size:11px">${esc(run.profile_name)} / ${esc(run.model || "(モデル解決中)")} / ${run.params && run.params.sandbox === false ? "サンドボックス OFF" : "サンドボックス内"}</span>
    </div>
    ${S.coding.logOpen ? `<pre class="cb-log mono">${esc(S.coding.logText || "(まだログがありません)")}</pre>` : ""}
  </div>`;
}
/* ------------------------------------------------------------- history */
function renderCodingHistory(force) {
  const el = $("#cb-history");
  if (!el) return;
  const runs = S.coding.runs;
  $("#cbt-hn").textContent = runs.length;
  if (uiScrolling() && el.childElementCount) { deferRender("cb-hist", renderCodingHistory); return; }
  // 選択 / チェックボックス操作中 / アニメーション中は組み直しを後回し。
  // force = ユーザーのチェック操作由来: フォーカス中でも即時に組み直す
  if (!force && uiBusyIn(el) && el.childElementCount) { deferRender("cb-hist", renderCodingHistory); return; }
  if (!runs.length) {
    const empty = `<div class="card muted">まだ実行履歴がありません。実行タブからコーディングベンチを開始してください。</div>`;
    if (S.coding._hist !== empty) { S.coding._hist = empty; el.innerHTML = empty; }   // 空欄も毎回は書き直さない
    return;
  }
  const rows = runs.map(r => {
    const secs = r.started_at != null && r.finished_at != null ? r.finished_at - r.started_at : null;
    const ph = r.phases || {};
    const tools = (ph.backend ? ph.backend.tool_calls : 0) + (ph.frontend ? ph.frontend.tool_calls : 0);
    const terr = (ph.backend ? ph.backend.tool_errors || 0 : 0) + (ph.frontend ? ph.frontend.tool_errors || 0 : 0);
    const toks = (ph.backend ? ph.backend.tokens_out : 0) + (ph.frontend ? ph.frontend.tokens_out : 0);
    const a = cbAgg(r);
    const viewable = !["queued", "running"].includes(r.status);
    const checked = S.coding.cmp.includes(r.id);
    return `
    <div class="card cb-hrow" data-row="${esc(r.id)}">
      <div class="row">
        <label class="cb-cmp" title="比較表に追加 (最大 6 件)"><input type="checkbox" ${checked ? "checked" : ""} onchange="cbCmpToggle('${r.id}')"><span>比較</span></label>
        <b class="grow ellip">${esc(r.name)}</b>
        ${cbBadge(r.status)}
        ${r.preview ? `<span class="badge ok"><span class="dot"></span>プレビュー中</span>` : ""}
      </div>
      <div class="muted" style="margin-top:4px">${esc(r.profile_name)} [${esc(r.backend_name || r.backend)}] / ${esc(r.model || "-")} / ${fmtDT(r.created_at)}</div>
      <div class="row" style="gap:12px;margin-top:4px;flex-wrap:wrap">
        <span class="muted">ファイル <b>${r.files ? r.files.count : 0}</b></span>
        <span class="muted">ツール <b>${tools}</b></span>
        ${terr ? `<span class="muted" style="color:var(--err)">ツールエラー <b>${terr}</b></span>` : ""}
        <span class="muted">出力トークン <b>${toks}</b></span>
        <span class="muted">所要時間 <b>${secs != null ? fmtUp(secs) : "-"}</b></span>
        ${a.genAvg != null ? `<span class="muted">平均思考 <b>${a.genAvg.toFixed(2)}s</b>/ターン</span>` : ""}
        ${a.tps != null ? `<span class="muted">デコード <b>${a.tps.toFixed(1)}</b> tok/s</span>` : ""}
        ${r.error ? `<span class="muted" style="color:var(--err)">${esc(r.error.slice(0, 120))}</span>` : ""}
      </div>
      ${r.warning ? `<div class="cb-warn">${IC("alert")} ${esc(r.warning)}</div>` : ""}
      <div class="row" style="gap:6px;margin-top:8px">
        <button class="primary" ${viewable ? "" : "disabled"} onclick="cbViewRun('${r.id}')" style="min-height:34px;padding:5px 12px">${IC("layers")} ビューアーで比較</button>
        <button class="ghost" onclick="cbToggleTranscript('${r.id}')" style="min-height:34px;padding:5px 12px">${IC("article")} 出力${S.coding.tx.rid === r.id ? " ▴" : ""}</button>
        <button class="ghost" onclick="cbRerun('${r.id}')" style="min-height:34px;padding:5px 12px">${IC("refresh")} 再実行</button>
        <button class="ghost" onclick="cbDelete('${r.id}')" style="min-height:34px;padding:5px 12px;color:var(--err)">${IC("trash")} 削除</button>
      </div>
      ${S.coding.tx.rid === r.id ? cbTranscriptPanel(r) : ""}
    </div>`;
  }).join("");
  const cmpRuns = S.coding.cmp.map(id => runs.find(r => r.id === id)).filter(Boolean);
  const cmpPanel = cmpRuns.length >= 2 ? `
    <div class="card">
      <div class="row" style="margin-bottom:6px">
        <b class="grow">${IC("chart")} メトリクス比較 (${cmpRuns.length} 件・先頭が基準)</b>
        <button class="ghost" onclick="cbCmpClear()" style="min-height:32px;padding:4px 10px">クリア</button>
      </div>
      ${cbMetricsTable(cmpRuns, "cbm:hist")}
      <div class="muted" style="font-size:11px;margin-top:6px">緑 = その行の最良値 (時間・エラーは少ない方、デコード速度は速い方)。ツールエラー = pi の引数検証エラー等。平均思考時間 = アシスタント応答の生成開始〜完了の平均。</div>
    </div>` : "";
  const head = `
    <div class="row" style="margin-bottom:8px">
      <span class="muted grow">${runs.length} 件 (新しい順) ・「比較」チェックで最大 6 件までメトリクス比較表</span>
      <button class="ghost" onclick="cbClearAll()" style="color:var(--err)">${IC("trash")} 完了分を一括削除</button>
    </div>`;
  const html = head + cmpPanel + rows;
  // 中身が変わらなければ組み直さない (2.5 秒ごとの選択解除・チェック飛びを防ぐ)
  if (html === S.coding._hist && el.childElementCount) return;
  S.coding._hist = html;
  // 見出し / 比較表 / 行を分離: 変わった行だけ組み直す (patchRows)
  if (!el.querySelector("[data-rows]")) el.innerHTML = `<div data-head></div><div data-cmp></div><div data-rows></div>`;
  const redoHist = () => { S.coding._hist = ""; renderCodingHistory(); };
  setHtml(el.querySelector("[data-head]"), head, "cb-hist-head", redoHist);
  setHtml(el.querySelector("[data-cmp]"), cmpPanel, "cb-hist-cmp", redoHist);
  patchRows(el.querySelector("[data-rows]"), rows, "cb-hist", redoHist);
}
/* ------------------------------------------------------------- viewer (2 実装並列) */
function cbSel(side, rid) {
  const d = S.coding;
  d["sel" + side] = rid;
  d["code" + side] = null;
  cbPersist(); renderCodingViewer();
}
function cbSwap() {
  const d = S.coding;
  [d.selA, d.selB] = [d.selB, d.selA];
  [d.modeA, d.modeB] = [d.modeB, d.modeA];
  [d.codeA, d.codeB] = [d.codeB, d.codeA];
  const a = $("#cb-selA"), b = $("#cb-selB");
  if (a) a.value = d.selA;
  if (b) b.value = d.selB;
  cbPersist(); renderCodingViewer();
}
function cbMode(side, m) {
  const d = S.coding;
  d["mode" + side] = m;
  d["code" + side] = null;
  userRender(renderCodingViewer);
  if (m === "files") cbEnsureFiles(side);
}
async function cbEnsureFiles(side) {
  const d = S.coding;
  const rid = d["sel" + side];
  if (!rid || (d["files" + side] && d._fv[side] === rid)) return;
  try {
    const r = await api(`/api/coding/runs/${rid}/files`);
    d["files" + side] = r.files || [];
    d._fv[side] = rid;
  } catch (e) { toast("ファイル一覧の取得に失敗しました: " + e.message); d["files" + side] = []; }
  renderCodingViewer();
}
async function cbPickFile(side, path) {
  const d = S.coding;
  const rid = d["sel" + side];
  try {
    d["code" + side] = await api(`/api/coding/runs/${rid}/file?path=${encodeURIComponent(path)}`);
    d._codeRev++;
  } catch (e) { toast("ファイルの取得に失敗しました: " + e.message); }
  renderCodingViewer();
}
function cbCloseCode(side) {
  S.coding["code" + side] = null;
  renderCodingViewer();
}
async function cbPreviewStart(side) {
  const rid = S.coding["sel" + side];
  if (!rid) return;
  try { await api(`/api/coding/runs/${rid}/preview`, {method: "POST"}); }
  catch (e) { toast("プレビューの起動に失敗しました: " + e.message); }
  cbPoll(true);
}
async function cbPreviewStop(side) {
  const rid = S.coding["sel" + side];
  if (!rid) return;
  try { await api(`/api/coding/runs/${rid}/preview`, {method: "DELETE"}); }
  catch (e) { toast("プレビューの停止に失敗しました: " + e.message); }
  cbPoll(true);
}
function cbReload(side) {
  const f = $(`#cb-frame${side}`);
  if (!f) return;
  try { f.contentWindow.location.reload(); }
  catch { f.src = f.src; }
}
function cbViewerOptions(selected) {
  const runs = S.coding.runs.filter(r => !["queued", "running"].includes(r.status));
  return `<option value="">(実行を選択)</option>` + runs.map(r =>
    `<option value="${r.id}" ${r.id === selected ? "selected" : ""}>${esc(r.name)} — ${esc(r.profile_name)} (${fmtDT(r.created_at)})</option>`).join("");
}
function cbPane(side) {
  const d = S.coding;
  const rid = d["sel" + side];
  const run = d.runs.find(r => r.id === rid);
  const mode = d["mode" + side];
  if (!run) {
    return `<div class="cb-pane-hd"><b>実装 ${side}</b></div>
      <div class="cb-ph muted">上のドロップダウンから実行履歴を選択してください。<br>履歴タブの「ビューアーで比較」からも選べます。</div>`;
  }
  const pv = run.preview;
  const running = pv && (pv.mode === "static" || pv.port);
  const ph = run.phases || {};
  const tools = (ph.backend ? ph.backend.tool_calls : 0) + (ph.frontend ? ph.frontend.tool_calls : 0);
  const secs = run.started_at != null && run.finished_at != null ? run.finished_at - run.started_at : null;
  const stats = `<div class="muted cb-stats">${esc(run.profile_name)} / ${esc(run.model || "-")} ・
    ツール ${tools} ・ 出力トークン ${(ph.backend ? ph.backend.tokens_out : 0) + (ph.frontend ? ph.frontend.tokens_out : 0)} ・
    ${secs != null ? fmtUp(secs) : "-"} ・ ファイル ${run.files ? run.files.count : 0}</div>`;
  let toolbar = `<div class="cb-toolbar">`;
  if (mode === "preview") {
    toolbar += running
      ? `<button onclick="cbPreviewStop('${side}')" style="min-height:32px;padding:4px 10px;color:var(--err)">${IC("stop")} 停止</button>
         <button onclick="cbReload('${side}')" style="min-height:32px;padding:4px 10px">${IC("refresh")} 再読み込み</button>
         <span class="badge ok"><span class="dot"></span>${pv.mode === "static" ? "静的配信中" : "ポート " + pv.port}</span>`
      : `<button class="primary" onclick="cbPreviewStart('${side}')" style="min-height:32px;padding:4px 10px">${IC("play")} 起動</button>
         <span class="muted" style="font-size:11px">生成アプリをサンドボックス内で起動して表示</span>`;
  } else {
    toolbar += `<button onclick="cbMode('${side}','preview')" style="min-height:32px;padding:4px 10px">${IC("monitor")} プレビューへ</button>`;
    if (d["code" + side]) toolbar += `<button onclick="cbCloseCode('${side}')" style="min-height:32px;padding:4px 10px">${IC("chev_up")} 一覧へ</button>`;
  }
  toolbar += `<span class="grow"></span>
    <select onchange="cbMode('${side}', this.value)" style="min-height:32px;padding:2px 8px">
      <option value="preview" ${mode === "preview" ? "selected" : ""}>プレビュー</option>
      <option value="files" ${mode === "files" ? "selected" : ""}>ファイル</option>
    </select></div>`;
  let body;
  if (mode === "preview") {
    if (running) {
      const src = pv.mode === "static"
        ? `/api/coding/runs/${rid}/static/`
        : `/api/coding/runs/${rid}/proxy/`;
      body = `<iframe id="cb-frame${side}" class="cb-frame" src="${src}" title="実装 ${side} のプレビュー"
        sandbox="allow-scripts allow-forms allow-same-origin allow-popups allow-modals"></iframe>`;
    } else {
      body = `<div class="cb-ph muted">プレビューは停止中です。<br>「起動」を押すと生成アプリ (backend/server.py 等) を実行します。<br>
        バックエンドが無い実装は frontend/ を静的配信します。</div>`;
    }
  } else {
    const code = d["code" + side];
    if (code) {
      body = `<div class="cb-code-hd mono ellip">${esc(code.path)} ${code.truncated ? '<span class="badge warn">先頭 512KB のみ</span>' : ""}</div>
        <pre class="cb-code mono">${esc(code.text)}</pre>`;
    } else {
      const files = d["files" + side];
      body = files == null
        ? `<div class="cb-ph muted">読み込み中…</div>`
        : files.length === 0
          ? `<div class="cb-ph muted">ファイルがありません</div>`
          : `<div class="cb-files">` + files.map(f =>
              `<button class="cb-file mono" onclick="cbPickFile('${side}', '${esc(f.path)}')">${IC("file")} ${esc(f.path)} <span class="muted">${f.size} B</span></button>`).join("") + `</div>`;
    }
  }
  return `
    <div class="cb-pane-hd"><b class="grow ellip">${esc(run.name)}</b> ${cbBadge(run.status)}</div>
    ${stats}${toolbar}<div class="cb-body">${body}</div>`;
}
function renderCodingViewer() {
  const el = $("#cb-viewer");
  if (!el) return;
  const d = S.coding;
  const viewable = d.runs.filter(r => !["queued", "running"].includes(r.status));
  if (!viewable.length) {
    setHtml(el, `<div class="card muted">まだ比較できる実行がありません。実行タブでコーディングベンチを完了させてください。</div>`, "cb-viewer", renderCodingViewer);
    return;
  }
  // 骨格 (選択行 + 2 ペイン) は一度だけ作る。ペインごとに差分描画するので、
  // A を変更しても B の iframe は読み直されない (ポーリングでも壊れない)。
  if (!$("#cb-selA") || !$("#cb-paneA")) {
    el.innerHTML = `
    <div class="row cb-selrow">
      <div class="grow"><label class="f">実装 A</label><select id="cb-selA" onchange="cbSel('A', this.value)"></select></div>
      <button class="ghost" onclick="cbSwap()" title="A/B 入れ替え" style="align-self:flex-end">${IC("refresh")} 入れ替え</button>
      <div class="grow"><label class="f">実装 B</label><select id="cb-selB" onchange="cbSel('B', this.value)"></select></div>
    </div>
    <div id="cb-vtable"></div>
    <div class="cb-grid"><div class="cb-pane" id="cb-paneA"></div><div class="cb-pane" id="cb-paneB"></div></div>
    <div class="muted" style="margin-top:8px;font-size:11.5px">プレビューは launcher 経由で中継されるため LAN のスマホからも表示できます。生成アプリはサンドボックス内で起動しますが、ブラウザ上では launcher と同一オリジンで動く点に注意してください。</div>`;
  }
  // 選択肢は開いている (フォーカスがある) 間組み直さない = 選択が飛ばない
  setOptions($("#cb-selA"), cbViewerOptions(d.selA), "cb-selA", renderCodingViewer);
  setOptions($("#cb-selB"), cbViewerOptions(d.selB), "cb-selB", renderCodingViewer);
  // A/B 両方選択中はメトリクス比較表をペーンの上に出す (iframe には触らない)
  const vt = $("#cb-vtable");
  if (vt) {
    const ra = d.runs.find(r => r.id === d.selA), rb = d.runs.find(r => r.id === d.selB);
    const sig = (ra ? ra.id + ":" + (ra.finished_at || 0) : "") + "|" + (rb ? rb.id + ":" + (rb.finished_at || 0) : "");
    if (vt._sig !== sig) {
      vt._sig = sig;
      vt.innerHTML = ra && rb ? `<div class="card" style="padding:10px 12px">${cbMetricsTable([ra, rb], "cbm:viewer")}</div>` : "";
    }
  }
  ["A", "B"].forEach(side => {
    const rid = d["sel" + side];
    const run = d.runs.find(r => r.id === rid);
    const pv = run && run.preview ? (run.preview.mode + ":" + (run.preview.port || "")) : "";
    const code = d["code" + side];
    const files = d["files" + side];
    const sig = JSON.stringify([rid, d["mode" + side], pv, run ? run.status : "",
      code ? code.path : "", d._codeRev, d._fv[side], files ? files.length : -1]);
    if (sig !== d["_psig" + side]) {
      const paneEl = $("#cb-pane" + side);
      // プレビュー iframe を操作中 / コードを選択中はペインの組み直しを後回し
      if (!_userIntent && uiBusyIn(paneEl) && paneEl.childElementCount) { deferRender("cb-pane" + side, renderCodingViewer); return; }
      d["_psig" + side] = sig;
      paneEl.innerHTML = cbPane(side);
    }
  });
  if (d.modeA === "files") cbEnsureFiles("A");
  if (d.modeB === "files") cbEnsureFiles("B");
}
/* ------------------------------------------------------------- AI 評価 (2 実行の定量診断) */
/* 完了済み 2 実行のメトリクス + 実装ファイルを judge モデル (稼働中プロファイル /
   外部 API) に渡し、軸別スコア・欠陥・総合判定を JSON で得る。ビューアーと同じ
   A/B 選択 (selA/selB) を使う。評価自体も履歴として保存・閲覧できる。 */
const CB_AXES = [
  {k: "requirements", label: "要件充足"},
  {k: "correctness", label: "正確性・堅牢性"},
  {k: "code_quality", label: "コード品質"},
  {k: "frontend", label: "フロントエンド品質"},
  {k: "verification", label: "自己検証"},
  {k: "efficiency", label: "効率"},
];
function cbEvalSel(side, rid) {
  S.coding["sel" + side] = rid;
  cbPersist();
  const ev = $("#cb-eval"); if (ev) stampForm(ev);
  userRender(renderCodingEval);
}
function cbEvalSwap() {
  const d = S.coding;
  [d.selA, d.selB] = [d.selB, d.selA];
  cbPersist();
  const ev = $("#cb-eval"); if (ev) stampForm(ev);
  userRender(renderCodingEval);
}
function cbEvalBaseChange(v) {
  S.coding.judgeExtBase = v;
  cbPersist();
  cbProbeSchedule("cb-ev");
}
function cbEvalKeyChange(v) {
  S.coding._judgeExtKey = v;
  cbProbeSchedule("cb-ev");
}
function cbEvalJudgeSync() {
  const d = S.coding;
  d.judgeKind = $("#cb-ev-kind").value;
  d.judgePid = $("#cb-ev-pid") ? $("#cb-ev-pid").value : d.judgePid;
  // 外部フォームが画面に無いとき (種別切替直後) は保存値を触らない —
  // 空文字で上書きすると次に開いたとき URL/モデルが消える
  if ($("#cb-ev-base")) d.judgeExtBase = $("#cb-ev-base").value;
  if ($("#cb-ev-key")) d._judgeExtKey = $("#cb-ev-key").value;
  if ($("#cb-ev-model-sel")) d.judgeExtModel = cbModelValue("cb-ev");
  d.judgeThinking = $("#cb-ev-thinking").value;
  cbPersist();
  const ev = $("#cb-eval"); if (ev) stampForm(ev);
  userRender(renderCodingEval);
  // 外部 judge を開いたら (URL が入っていれば) モデル一覧を自動取得
  if (d.judgeKind === "external" && $("#cb-ev-base") && $("#cb-ev-base").value.trim()) {
    cbProbeSchedule("cb-ev");
  }
}
async function cbEvalStart() {
  const d = S.coding;
  if (!d.selA || !d.selB || d.selA === d.selB) { toast("異なる 2 つの実行を選択してください"); return; }
  const judge = {};
  if (d.judgeKind === "external") {
    const base = ($("#cb-ev-base") ? $("#cb-ev-base").value : d.judgeExtBase).trim();
    const apiKey = $("#cb-ev-key") ? $("#cb-ev-key").value : (d._judgeExtKey || "");
    d.judgeExtBase = base;
    d._judgeExtKey = apiKey;
    d.judgeExtModel = cbModelValue("cb-ev");
    cbPersist();
    if (!base) { toast("評価モデル (judge) の Base URL を入力してください"); return; }
    judge.external = {base_url: base, api_key: apiKey,
                      model: d.judgeExtModel};
  } else {
    if (!d.judgePid) { toast("評価モデル (judge) のプロファイルを選択してください"); return; }
    judge.profile_id = d.judgePid;
  }
  d.evalBusy = true;
  const evEl = $("#cb-eval"); if (evEl) stampForm(evEl);
  userRender(renderCodingEval);
  try {
    await api("/api/coding/evals", {method: "POST", body: {
      run_a: d.selA, run_b: d.selB, judge, thinking: d.judgeThinking}});
    toast("AI 評価を開始しました (完了まで数分かかります)");
    await cbPoll(true);
  } catch (e) { toast("評価の開始に失敗しました: " + e.message); }
  finally { d.evalBusy = false; userRender(renderCodingEval); }
}
async function cbEvalDelete(id) {
  if (!confirm("この評価履歴を削除しますか？")) return;
  try { await api(`/api/coding/evals/${id}`, {method: "DELETE"}); toast("削除しました"); }
  catch (e) { toast("削除に失敗しました: " + e.message); }
  cbPoll(true);
}
function cbEvalToggle(id) {
  S.coding.evalOpen = S.coding.evalOpen === id ? "" : id;
  const ev = $("#cb-eval"); if (ev) stampForm(ev);
  userRender(renderCodingEval);
}
function cbEvalBar(v, side, best) {
  return `<div class="cb-ev-bar ${best === side ? "cb-best" : ""}">
    <div class="cb-ev-fill ${side}" style="width:${Math.max(0, Math.min(100, v))}%"></div>
    <span class="cb-ev-num">${v}</span></div>`;
}
function cbEvalCard(ev) {
  const d = S.coding;
  const open = d.evalOpen === ev.id;
  const res = ev.result;
  const winner = res && res.verdict ? res.verdict.winner : "";
  const wBadge = winner === "A" ? `<span class="badge ok"><span class="dot"></span>A 勝ち</span>`
    : winner === "B" ? `<span class="badge ok"><span class="dot"></span>B 勝ち</span>`
    : winner === "tie" ? `<span class="badge info"><span class="dot"></span>引き分け</span>` : "";
  const stBadge = ev.status === "running" ? `<span class="badge warn"><span class="dot"></span>評価中…</span>`
    : ev.status === "failed" ? `<span class="badge err"><span class="dot"></span>失敗</span>`
    : `<span class="badge ok"><span class="dot"></span>完了</span>`;
  let body = "";
  if (ev.status === "failed") body = `<div class="cb-warn">${IC("alert")} ${esc(ev.error || "不明なエラー")}</div>`;
  if (res && open) {
    const scoreRows = CB_AXES.map(ax => {
      const s = res.scores[ax.k] || {a: 0, b: 0, reason: ""};
      const best = s.a === s.b ? "" : (s.a > s.b ? "a" : "b");
      return `<tr><td class="cb-metric">${ax.label}</td>
        <td>${cbEvalBar(s.a, "a", best)}</td><td>${cbEvalBar(s.b, "b", best)}</td>
        <td class="muted" style="font-size:11.5px">${esc(s.reason || "")}</td></tr>`;
    }).join("");
    const totalA = CB_AXES.reduce((t, ax) => t + ((res.scores[ax.k] || {}).a || 0), 0);
    const totalB = CB_AXES.reduce((t, ax) => t + ((res.scores[ax.k] || {}).b || 0), 0);
    const defects = side => (res.defects[side] || []).map(df =>
      `<div class="cb-ev-defect"><span class="badge ${df.severity === "high" ? "err" : df.severity === "medium" ? "warn" : ""}">${esc(df.severity)}</span>
       <span class="mono">${esc(df.file || "-")}</span> — ${esc(df.detail)}</div>`).join("")
      || `<div class="muted">欠陥の指摘なし</div>`;
    const highlights = side => (res.highlights[side] || []).map(h => `<li>${esc(h)}</li>`).join("");
    body = `
    <div class="bm-wrap" data-scrollkey="ev:${esc(ev.id)}:scores"><table class="cb-table cb-ev-table">
      <thead><tr><th class="cb-metric">評価軸 (0-100)</th><th>A: ${esc(ev.run_a.name)}</th><th>B: ${esc(ev.run_b.name)}</th><th>根拠</th></tr></thead>
      <tbody>${scoreRows}
      <tr><td class="cb-metric"><b>合計 (参考)</b></td><td><b>${totalA}</b> / 600</td><td><b>${totalB}</b> / 600</td><td></td></tr></tbody>
    </table></div>
    ${res.verdict ? `<div class="cb-ev-verdict">${wBadge} <span class="muted">確信度 ${res.verdict.confidence}%</span> — ${esc(res.verdict.reason || "")}</div>` : ""}
    ${res.summary ? `<div class="cb-ev-summary">${esc(res.summary)}</div>` : ""}
    <div class="cb-grid" style="margin-top:8px">
      <div><b style="font-size:12px">A の欠陥</b>${defects("a")}
        ${highlights("a") ? `<b style="font-size:12px">A の長所</b><ul class="cb-ev-hl">${highlights("a")}</ul>` : ""}</div>
      <div><b style="font-size:12px">B の欠陥</b>${defects("b")}
        ${highlights("b") ? `<b style="font-size:12px">B の長所</b><ul class="cb-ev-hl">${highlights("b")}</ul>` : ""}</div>
    </div>
    <details class="adv" data-detailkey="ev:${ev.id}:raw"><summary class="muted">judge 生出力 (JSON)</summary>
      <div class="inner"><pre class="cb-code mono">${esc(ev.raw || "")}</pre></div></details>`;
  } else if (res && !open) {
    const totalA = CB_AXES.reduce((t, ax) => t + ((res.scores[ax.k] || {}).a || 0), 0);
    const totalB = CB_AXES.reduce((t, ax) => t + ((res.scores[ax.k] || {}).b || 0), 0);
    body = `<div class="muted" style="margin-top:4px">合計スコア A <b>${totalA}</b> / B <b>${totalB}</b> (600 満点) ・クリックで軸別スコア・欠陥・判定を表示</div>`;
  }
  const mats = ev.materials
    ? `<span class="muted">評価対象: A ${ev.materials.a.files} ファイル / B ${ev.materials.b.files} ファイル${ev.materials.a.truncated || ev.materials.b.truncated ? " (切り詰めあり)" : ""}</span>` : "";
  return `
  <div class="card cb-hrow" data-row="${esc(ev.id)}">
    <div class="row" style="cursor:pointer" onclick="cbEvalToggle('${ev.id}')">
      <b class="grow ellip">${esc(ev.run_a.name)} ⇔ ${esc(ev.run_b.name)}</b>
      ${wBadge}${stBadge}
    </div>
    <div class="muted" style="margin-top:4px">judge: ${esc(ev.judge.name)}${ev.judge.model ? " / " + esc(ev.judge.model) : ""}
      [${ev.judge.kind === "external" ? "外部 API" : "プロファイル"}] ・ thinking ${esc(ev.thinking)} ・ ${fmtDT(ev.created_at)}
      ${ev.secs != null ? " ・ " + fmtUp(ev.secs) : ""}</div>
    <div class="row" style="gap:10px;margin-top:2px">${mats}</div>
    ${body}
    <div class="row" style="gap:6px;margin-top:8px">
      <button class="ghost" onclick="cbEvalToggle('${ev.id}')" style="min-height:32px;padding:4px 10px">${IC("article")} ${open ? "閉じる" : "詳細"}</button>
      <button class="ghost" onclick="cbEvalDelete('${ev.id}')" style="min-height:32px;padding:4px 10px;color:var(--err)">${IC("trash")} 削除</button>
    </div>
  </div>`;
}
function renderCodingEval() {
  const el = $("#cb-eval");
  if (!el) return;
  const d = S.coding;
  if (!_userIntent && uiBusyIn(el) && el.childElementCount) { deferRender("cb-eval", renderCodingEval); return; }
  const ra = d.runs.find(r => r.id === d.selA), rb = d.runs.find(r => r.id === d.selB);
  const opts = cbViewerOptions(d.selA);
  const profs = S.state ? (S.state.profiles || []) : [];
  const judgeModels = (S.coding.judgeCards || []).map(c => c.id);
  const judgeManual = !judgeModels.includes(d.judgeExtModel || "");
  const judgeModelOpts = (judgeModels.length
      ? judgeModels.map(m => `<option value="${esc(m)}" ${m === d.judgeExtModel ? "selected" : ""}>${esc(m)}</option>`).join("")
      : `<option value="">(接続すると自動取得します)</option>`)
    + `<option value="__manual__" ${judgeManual ? "selected" : ""}>(一覧に無いモデルを手入力)</option>`;
  const judgeForm = d.judgeKind === "external" ? `
    <div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px">
      <div class="grow" style="min-width:200px"><label class="f">Base URL</label>
        <input type="text" id="cb-ev-base" class="mono" value="${esc(d.judgeExtBase)}" placeholder="https://api.openai.com/v1"
          oninput="S.coding.judgeExtBase=this.value" onchange="cbEvalBaseChange(this.value)" style="width:100%"></div>
      <div class="grow" style="min-width:160px"><label class="f">API キー</label>
        <input type="password" id="cb-ev-key" class="mono" value="${esc(d._judgeExtKey || "")}" autocomplete="off" placeholder="sk-..."
          oninput="S.coding._judgeExtKey=this.value" onchange="cbEvalKeyChange(this.value)" style="width:100%"></div>
      <div class="grow" style="min-width:200px"><label class="f">モデル <span class="muted">(接続後に自動取得)</span></label>
        <div class="row" style="gap:4px">
          <select id="cb-ev-model-sel" class="mono grow" style="min-width:130px" onchange="cbModelPicked('cb-ev')">
            ${judgeModelOpts}
          </select>
          <button class="ghost" onclick="cbProbeExt('cb-ev',true)" title="モデル一覧を再取得" style="min-height:34px;padding:3px 8px">${IC("refresh")}</button>
          <button class="ghost" onclick="cbMeasureCapabilities('cb-ev')" title="reasoning_effort の対応値を実測" style="min-height:34px;padding:3px 8px">${IC("monitor")}</button>
          <span class="badge ${(S.coding.judgeCards || []).length ? "ok" : ""}" id="cb-ev-check"><span class="dot"></span>${(S.coding.judgeCards || []).length ? `OK (${S.coding.judgeCards.length} モデル)` : "未確認"}</span>
        </div>
        <input type="text" id="cb-ev-model" class="mono ${judgeManual ? "" : "hidden"}" value="${esc(d.judgeExtModel || "")}" placeholder="モデル名を入力" oninput="S.coding.judgeExtModel=this.value;cbPersist()" onchange="cbApplyModelCard('cb-ev')" style="width:100%;margin-top:4px">
      </div>
    </div>
    <div class="muted" id="cb-ev-error" style="font-size:11px;color:var(--err);margin-top:4px"></div>` : `
    <div class="row" style="gap:8px;margin-top:6px">
      <select id="cb-ev-pid" class="grow" onchange="cbEvalJudgeSync()">
        <option value="">(評価モデル (judge) のプロファイルを選択 — 起動済みのもの)</option>
        ${profs.map(p => `<option value="${p.id}" ${p.id === d.judgePid ? "selected" : ""}>${esc(p.name)} ${liveOf(p.id) ? "● 起動中" : ""}</option>`).join("")}
      </select>
    </div>`;
  const html = `
  <div class="card">
    <div class="row cb-selrow">
      <div class="grow"><label class="f">実装 A</label><select id="cb-ev-selA" onchange="cbEvalSel('A', this.value)">${opts}</select></div>
      <button class="ghost" onclick="cbEvalSwap()" title="A/B 入れ替え" style="align-self:flex-end">${IC("refresh")} 入れ替え</button>
      <div class="grow"><label class="f">実装 B</label><select id="cb-ev-selB" onchange="cbEvalSel('B', this.value)">${cbViewerOptions(d.selB)}</select></div>
    </div>
    ${ra && rb ? `<div style="margin-top:8px">${cbMetricsTable([ra, rb], "cbm:eval")}</div>
      <div class="muted" style="font-size:11px;margin-top:4px">上の定量メトリクスに加え、実装ファイルの内容を AI が診断します (要件充足・正確性・品質・検証・効率を 0-100 で採点)。</div>`
      : `<div class="muted" style="margin-top:6px">完了済みの実行を 2 つ選ぶと、定量メトリクス比較と AI 診断の準備ができます。ビューアーと同じ選択が共有されます。</div>`}
    <div style="margin-top:10px;border-top:1px solid var(--line);padding-top:8px">
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <label class="f" style="margin:0">評価モデル (judge)</label>
        <select id="cb-ev-kind" onchange="cbEvalJudgeSync()">
          <option value="profile" ${d.judgeKind !== "external" ? "selected" : ""}>起動プロファイル (ローカル)</option>
          <option value="external" ${d.judgeKind === "external" ? "selected" : ""}>外部 API</option>
        </select>
        <label class="f" style="margin:0">thinking</label>
        <select id="cb-ev-thinking" onchange="cbEvalJudgeSync()">
          ${(d.judgeEfforts && d.judgeEfforts.length
              ? ["off"].concat(d.judgeEfforts.filter(e => e !== "none"))
              : ["off", "minimal", "low", "medium", "high"]).map(l =>
            `<option value="${l}" ${d.judgeThinking === l ? "selected" : ""}>${l}</option>`).join("")}
        </select>
        <span class="muted" style="font-size:11px">評価モデル (judge) の対応段階に従います (非対応値はエラーまたはサーバー側で丸め)</span>
      </div>
      ${judgeForm}
      <div class="row" style="margin-top:8px">
        <button class="primary" id="cb-ev-start" onclick="cbEvalStart()" ${d.evalBusy || !ra || !rb || d.selA === d.selB ? "disabled" : ""}>
          <svg class=ic aria-hidden=true><use href=#i-chart /></svg> AI で定量評価</button>
        <span class="muted" style="font-size:11px">実装内容は 1 実行あたり最大 160K 文字まで評価モデル (judge) に渡されます。ローカル評価モデルは GPU 占有を共有します。</span>
      </div>
    </div>
  </div>
  <div class="row" style="margin:10px 0 6px"><b class="grow">${IC("article")} 評価履歴 (${d.evals.length})</b></div>
  ${d.evals.length ? d.evals.map(cbEvalCard).join("") : `<div class="card muted">まだ AI 評価がありません。2 つの実行を選んで「AI で定量評価」を押してください。</div>`}`;
  if (html === d._eval && el.childElementCount) return;
  if (setHtml(el, html, "cb-eval", renderCodingEval)) d._eval = html;
}
/* ------------------------------------------------------------- dispatch */
function renderCoding() {
  const d = S.coding;
  if (!d) return;
  CB_TABS.forEach(t => {
    const b = $(`#cbt-${t}`), p = $(`#cbt-p-${t}`);
    if (b) { b.classList.toggle("on", d.tab === t); b.setAttribute("aria-selected", d.tab === t ? "true" : "false"); }
    if (p) p.classList.toggle("hidden", d.tab !== t);
  });
  $("#cbt-run-dot").classList.toggle("hidden", !d.active);
  /* プロファイル選択肢 (起動タブと同じく S.state.profiles から): setOptions =
     顔ぶれが変わらなければ触らない / ドロップダウンを開いている間は組み直さない。
     2.5 秒ポーリングのたびに選択肢を作り直して選択が飛ぶのを防ぐ。 */
  const sel = $("#cb-profile");
  const profs = S.state ? (S.state.profiles || []) : [];
  setOptions(sel, `<option value="">(プロファイルを選択)</option>` + profs.map(p =>
    `<option value="${p.id}">${esc(p.name)} [${esc((backendById(p.backend) || {}).name || p.backend)}]</option>`).join(""),
    "cb-profile", renderCoding, sel.value || (d._restored && d._restored.profile) || "");
  // 保存プロファイルの復元 / 変更があったらモデル名・thinking 選択肢を取得
  if (sel.value && d._optsPid !== sel.value) cbLoadModelOptions();
  const live = sel.value ? liveOf(sel.value) : null;
  const pb = statusBadge(live).replace('class="badge', 'id="cb-prof-state" class="badge');
  if ($("#cb-prof-state")._badge !== pb) {
    $("#cb-prof-state").outerHTML = pb;
    $("#cb-prof-state")._badge = pb;
  }
  // pi / サンドボックスの状態チップ
  const st = d.status;
  if (st) {
    const pi = st.pi || {};
    const installing = pi.install && pi.install.status === "running";
    const piEl = $("#cb-pi-state");
    piEl.className = "badge " + (pi.available ? "ok" : installing ? "warn" : "err");
    piEl.innerHTML = `<span class="dot"></span>` + (pi.available
      ? `pi ${esc(pi.version || "")}` : installing ? "pi インストール中…" : "pi 未インストール");
    if (pi.install && pi.install.status === "failed") piEl.title = pi.install.log || "";
    $("#cb-pi-install").classList.toggle("hidden", pi.available || installing);
    const sb = st.sandbox || {};
    const sbEl = $("#cb-sandbox-state");
    sbEl.className = "badge " + (sb.backend ? "ok" : "warn");
    sbEl.innerHTML = `<span class="dot"></span>` + (sb.backend
      ? `サンドボックス: ${esc(sb.backend)}` : "サンドボックス利用不可");
    if (sb.hint) sbEl.title = sb.hint;
    $("#cb-env-note").textContent = st.exclusive_owner ? `GPU 使用中: ${st.exclusive_owner}` : "";
  }
  const a = d.assets;
  $("#cb-skills-note").textContent = a && a.skills
    ? `既定のスキル: ${a.skills.map(s => s.name).join(" / ")}` : "";
  $("#cb-start").disabled = d.busy || !!d.active;
  $("#cb-note").textContent = d.active ? "実行中は開始できません (同時に実行できるのは 1 件)" : "";
  renderCodingActive(d.runs.find(r => r.id === d.active) || null);
  renderCodingHistory();
  renderCodingViewer();
  renderCodingEval();
  if (d.logOpen && d.active) cbFetchLog().then(() => {
    const pre = $(".cb-log");
    const txt = d.logText || "(まだログがありません)";
    if (pre && pre.textContent !== txt) pre.textContent = txt;   // 変化なしの書き込みは選択を壊す
  });
}