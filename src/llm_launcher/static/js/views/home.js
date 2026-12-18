/* ===================================================================
   view: home — 旧 index.html からの分割ファイル (classic script)
   =================================================================== */
"use strict";
VIEWS.home = `
  <section id="view-home" class="view">
    <h2 class="view-title">ホーム <span class="muted" id="home-clock">--:--:--</span></h2>
    <div id="home-notices"></div>
    <div class="tiles" id="home-tiles"></div>
    <div class="dash-2col" style="margin-top:12px">
      <div class="card">
        <div class="card-h">ホスト</div>
        <div class="kvs" id="home-host"></div>
      </div>
      <div class="card">
        <div class="card-h">リソース使用率</div>
        <div id="home-meters"><span class="muted"><span class="spin"></span> 読み込み中…</span></div>
        <div id="home-ram-alloc"></div>
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-h">GPU</div>
      <div id="home-gpus"></div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-h">プレフィル・デコード速度 <span class="muted" style="font-weight:400;letter-spacing:0;margin-left:4px">全スロット合算 · 直近 60 秒 · 下表: スロット内訳 / 1 日平均アクティブ数</span></div>
      <div class="par-tools">
        <label class="par-lab" for="home-par-select">サーバー</label>
        <select id="home-par-select" class="par-sel" onchange="parChoose(this.value)" aria-label="プレフィル・デコード速度を表示するサーバー"></select>
        <span class="badge" id="home-par-state"><span class="dot"></span>—</span>
        <span class="muted" id="home-par-count"></span>
        <span class="grow"></span>
        <span id="home-par-rate" class="par-rate" aria-live="polite">-</span>
      </div>
      <div id="home-par"><span class="muted"><span class="spin"></span> 読み込み中…</span></div>
      <div id="home-par-daily"></div>
    </div>
    <div class="dash-2col" style="margin-top:12px">
      <div class="card" style="margin:0">
        <div class="card-h">稼働中サーバー <span class="badge" id="home-live-count" style="margin-left:auto"></span></div>
        <div id="home-live"></div>
      </div>
      <div class="card" style="margin:0">
        <div class="card-h">バックエンド状態</div>
        <div id="home-backends"></div>
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-h">最近のセッション <button class="ghost" style="margin-left:auto;min-height:32px;padding:4px 10px;font-size:12px" onclick="switchTab('history')">すべて見る →</button></div>
      <div id="home-recent"></div>
    </div>
  </section>
`;
/* ---------------- dashboard (ホーム) ---------------- */
function fmtClock(){ const d=new Date(); $("#home-clock").textContent =
  d.toLocaleTimeString("ja-JP") + "  " + d.toLocaleDateString("ja-JP",{month:"numeric",day:"numeric","weekday":"short"}); }
function renderHome(){
  if (!S.state) return;
  tickHomeClock();
  renderHomeNotices();
  renderHomeTiles();
  renderHomeHost();
  renderHomeMeters();
  renderHomeRamAlloc();
  renderHomeGpus();
  renderHomeParallel();
  renderHomeLive();
  renderHomeBackends();
  renderHomeRecent();
}
function renderHomeNotices(){
  const el = $("#home-notices"); const notes = [];
  const o = S.sys && S.sys.oom;
  if (o) {
    if (o.level === "warn") notes.push(`<div class="card notice warn">
      <div class="row"><b style="color:var(--warn)"><svg class=ic aria-hidden=true><use href=#i-shield /></svg> OOM 対策が効いていません</b><span class="grow"></span>
      <button class="ghost sm" onclick="switchTab('backends')">OOM 対策設定へ →</button></div>
      <div class="muted mono" style="margin-top:4px;white-space:pre-wrap;word-break:break-all">${esc(o.verdict)}</div></div>`);
    if (o.state === "crit") notes.push(`<div class="card notice err">
      <div class="row"><b style="color:var(--err)"><svg class=ic aria-hidden=true><use href=#i-error /></svg> メモリ逼迫: 空き ${esc(o.available_gb)}GB / 予約 ${esc(o.min_available_gb)}GB</b><span class="grow"></span>
      <span class="muted">スワップ ${fmtGB(o.swap_free)} 空き</span></div>
      <div class="muted" style="margin-top:4px">この状態で起動すると OOM kill される可能性が高いです。重いプロセス (Cline 等) を止めるか、稼働中のサーバーを停止してください。</div></div>`);
    else if (o.state === "warn") notes.push(`<div class="card notice warn">
      <div class="row"><b style="color:var(--warn)"><svg class=ic aria-hidden=true><use href=#i-alert /></svg> メモリが少なくなっています: 空き ${esc(o.available_gb)}GB (予約 ${esc(o.min_available_gb)}GB)</b></div></div>`);
    if (o.oom_kills) notes.push(`<div class="card notice err">
      <div class="row"><b style="color:var(--err)"><svg class=ic aria-hidden=true><use href=#i-error /></svg> cgroup 内で OOM kill が ${esc(o.oom_kills)} 回発生</b><span class="grow"></span>
      <span class="muted mono">${esc(o.self_unit || "unit 不明")}${o.oomd ? " / systemd-oomd 動作中" : ""}</span></div>
      <div class="muted" style="margin-top:4px">セッションの異常終了ログと照合してください。モデル側が犠牲になっているなら保護設定を見直してください。</div></div>`);
  }
  const broken = (S.state.backends||[]).filter(b => !b.detection.installed);
  if (broken.length) notes.push(`<div class="card notice err">
    <div class="row"><b style="color:var(--err)"><svg class=ic aria-hidden=true><use href=#i-alert /></svg> ${broken.length} 個のバックエンドが未検出</b><span class="grow"></span>
    <button class="ghost sm" onclick="switchTab('backends')">設定へ →</button></div>
    <div class="muted" style="margin-top:4px">${broken.map(b=>esc(b.name)).join(", ")} — モジュールの import またはビルド済みバイナリが見つかりません</div></div>`);
  const failed = (S.state.sessions||[]).filter(s => s.status === "failed").slice(0,1);
  for (const s of failed) notes.push(`<div class="card notice err">
    <div class="row"><b style="color:var(--err)"><svg class=ic aria-hidden=true><use href=#i-error /></svg> 異常終了: ${esc(s.profile_name)}</b><span class="grow"></span>
    <span class="muted">${fmtAgo(s.finished_at)}</span>
    <button class="ghost sm" onclick="switchTab('history');openLog('${s.id}')">ログ確認 →</button></div>
    ${s.error?`<div class="muted mono" style="margin-top:4px;color:var(--err);word-break:break-all">${esc(s.error)}</div>`:""}</div>`);
  if (!S.state.profiles.length) notes.push(`<div class="card notice info">
    <div class="row"><b><svg class=ic aria-hidden=true><use href=#i-info /></svg> ようこそ</b><span class="grow"></span>
    <button class="primary sm" onclick="openEditor()">＋ プロファイルを作成</button></div>
    <div class="muted" style="margin-top:4px">まずプロファイルを作成して、起動するサーバーを設定しましょう。</div></div>`);
  setHtml(el, notes.join(""), "home-notices", renderHome);
}
function renderHomeTiles(){
  const live = liveSessions();
  const ready = live.filter(s=>s.ready).length;
  const running = live.filter(s=>["running","starting","stopping"].includes(s.status)).length;
  const installed = (S.state.backends||[]).filter(b=>b.detection.installed).length;
  const totalB = (S.state.backends||[]).length;
  const recentFails = (S.state.sessions||[]).filter(s=>s.status==="failed").length;
  const h = S.sys && S.sys.host;
  const gpuLoad = S.sys && S.sys.gpus && S.sys.gpus.length
    ? Math.round(S.sys.gpus.reduce((a,g)=>a+(g.util||0),0)/S.sys.gpus.length) : null;
  const tiles = [
    {k:"ok", ic:"<svg class=ic aria-hidden=true><use href=#i-monitor /></svg>", v:`${ready}`, s:`稼働中 (起動中を含め ${running})`, t:"稼働中", go:"running"},
    {k:"acc", ic:"<svg class=ic aria-hidden=true><use href=#i-clipboard /></svg>", v:`${S.state.profiles.length}`, s:"プロファイル", t:"起動画面", go:"launch"},
    {k: installed===totalB?"ok":"warn", ic:"<svg class=ic aria-hidden=true><use href=#i-puzzle /></svg>", v:`${installed}/${totalB}`, s:"バックエンド検出", t:"バックエンド", go:"backends"},
    {k: gpuLoad==null?"":(gpuLoad>=90?"err":gpuLoad>=70?"warn":"ok"), ic:"<svg class=ic aria-hidden=true><use href=#i-chip /></svg>", v: gpuLoad==null?"-":gpuLoad+"%", s:"GPU 平均使用率", t:"", go:""},
    {k: recentFails?"err":"", ic:"<svg class=ic aria-hidden=true><use href=#i-error /></svg>", v:`${recentFails}`, s:"異常終了履歴", t:"セッション履歴", go:"history"},
    {k:"", ic:"<svg class=ic aria-hidden=true><use href=#i-clock /></svg>", v: h&&h.uptime?upHuman(h.uptime):"-", s:"ホスト稼働時間", t:"", go:""},
  ];
  setHtml($("#home-tiles"), tiles.map(t=>
    `<button class="tile ${t.k}" ${t.go?`onclick="switchTab('${t.go}')"`:""} title="${esc(t.t||"")}">
      <div class="t-k">${t.ic} ${esc(t.s)}</div><div class="t-v">${esc(String(t.v))}</div>
      ${t.go?`<div class="t-s">${esc(t.t)} へ →</div>`:`<div class="t-s">&nbsp;</div>`}</button>`).join(""),
    "home-tiles", renderHome);
}
function upHuman(sec){ sec=Math.floor(sec); const d=Math.floor(sec/86400),h=Math.floor(sec%86400/3600),m=Math.floor(sec%3600/60);
  return d?`${d}d${h}h`:h?`${h}h${m}m`:`${m}m`; }
function renderHomeHost(){
  const sys = S.state.system; const h = S.sys && S.sys.host;
  const rows = [
    ["ホスト名", esc(sys.hostname)],
    ["LAN IP", `<span class="mono">${esc(sys.ip)}</span> <a class="btn" style="min-height:0;padding:2px 8px;font-size:12px" href="http://${esc(sys.ip)}:${location.port||8036}" target="_blank" rel="noopener">この画面 ↗</a>`],
    ["OS", esc(sys.platform)],
    ["バージョン", `v${esc(sys.version)}`],
    ["プロジェクト", `<span class="mono" style="font-size:11px">${esc(sys.root)}</span>`],
  ];
  if (h){
    rows.push(["CPU", `${h.cpu_count} cores · load <span data-f="load">${(h.load||[]).map(x=>x.toFixed(2)).join(" ")||"-"}</span>`]);
    if (h.uptime!=null) rows.push(["稼働時間", `<span data-f="upt">${upHuman(h.uptime)}</span>`]);
  }
  const el = $("#home-host");
  const html = rows.map(([k,v])=>`<span>${k}</span><span class="v">${v}</span>`).join("");
  /* 構造 (行 + 固定値) が変わらなければ変動値 (load / 稼働時間) だけ in-place で
     書き換える。4 秒ごとに全体を組み直すと「この画面 ↗」リンクのホバーやテキスト
     選択が飛ぶ。固定値 (IP 等) が変わったら普通に setHtml で差し替える。 */
  const tpl = document.createElement("template"); tpl.innerHTML = html;
  const norm = s => s.replace(/(<span data-f="[^"]*">)[\s\S]*?(<\/span>)/g, "$1F$2");
  if (el.childElementCount && norm(el.innerHTML) === norm(tpl.innerHTML)) {
    el.querySelectorAll("[data-f]").forEach(o => {
      const n = tpl.content.querySelector(`[data-f="${o.dataset.f}"]`);
      if (n && o.innerHTML !== n.innerHTML) o.innerHTML = n.innerHTML;
    });
    return;
  }
  setHtml(el, html, "home-host", renderHome);
}
function renderHomeMeters(){
  const el = $("#home-meters"); const s = S.sys;
  if (s === undefined){ setHtml(el, `<span class="muted"><span class="spin"></span> 読み込み中…</span>`, "home-meters", renderHomeMeters); return; }
  if (s === null){ setHtml(el, `<span class="muted" style="color:var(--err)">システム統計を取得できません</span>`, "home-meters", renderHomeMeters); return; }
  const h = s.host||{}; let html = "";
  if (h.memory){
    html += meter("メモリ", h.memory.used, h.memory.total, (u,t)=>`${fmtGB(u)} / ${fmtGB(t)}`);
    if (h.memory.swap_total) html += meter("スワップ", h.memory.swap_used, h.memory.swap_total, (u,t)=>`${fmtGB(u)} / ${fmtGB(t)}`);
  }
  const o = s.oom;
  if (o && o.total){
    // OOM 判定の基準は MemAvailable (キャッシュ差し引き後の実質空き) なので別枠で明示
    const cls = o.state === "crit" ? "err" : o.state === "warn" ? "warn" : "ok";
    html += `<div class="meter"><div class="m-hd"><b>OOM 判定用空き (MemAvailable)</b>
      <span class="r">${fmtGB(o.available)} / 予約 ${fmtGB(o.reserve)}</span></div>
      <div class="mbar"><i class="${cls}" style="width:${Math.min(100, o.used_pct)}%"></i></div></div>`;
  }
  if (h.disk) html += meter("ディスク", h.disk.used, h.disk.total, (u,t)=>`${fmtGB(u)} / ${fmtGB(t)}`);
  if (h.load && h.cpu_count){
    const pct = Math.min(100, h.load[0]/h.cpu_count*100);
    html += `<div class="meter"><div class="m-hd"><b>CPU 負荷</b><span class="r">${h.load[0].toFixed(2)} / ${h.cpu_count} コア</span></div>
      <div class="mbar"><i class="${meterPct(pct)}" style="width:${pct}%"></i></div></div>`;
  }
  const out = html || `<span class="muted">計測項目なし</span>`;
  // 構造が変わらなければ数値だけ in-place → .mbar i の width トランジションが生きたまま
  if (!meterPatch(el, out)) setHtml(el, out, "home-meters", renderHomeMeters);
}
/* ---------------- dashboard: GPU VRAM / Host RAM 割り当て (/v1/meminfo 中継) ----------------
   Maya の GPU マップと同じ「カード / ホスト RAM に何が載っているか」:
   VRAM は 重み / KV / SWA / ドラフタ / MoE / GDN / 予備 / 残余 / 空き(推定) を積み上げ、
   Host RAM は ホスト重み / KV (RAM) / MoE (RAM) / Engram/PLE / プロセス他 / 他プロセス/OS / 空き
   および 3 層 MoE 配置 (VRAM / RAM / SSD) を表示する。 */
const VRAM_PARTS = [
  {k:"weights", label:"重み", c:"#5f6368"},
  {k:"kv", label:"KV", c:"#188038"},
  {k:"swa", label:"SWA", c:"#1a73e8"},
  {k:"drafter", label:"ドラフタ", c:"#00897b"},
  {k:"moe", label:"MoE", c:"#b06000"},
  {k:"mamba", label:"GDN", c:"#8430ce"},
  {k:"overhead", label:"オーバーヘッド", c:"#9aa0a6"},
  {k:"residual", label:"その他", c:"#bdc1c6"},
  {k:"free", label:"空き (推定)", c:"var(--surface-3)"},
];
const RAM_PARTS = [
  {k:"weights", label:"ホスト重み", c:"#5f6368"},
  {k:"kv", label:"KV (RAM)", c:"#188038"},
  {k:"moe", label:"MoE (RAM)", c:"#b06000"},
  {k:"engram", label:"Engram/PLE", c:"#00897b"},
  {k:"overhead", label:"プロセス他", c:"#9aa0a6"},
  {k:"other", label:"他プロセス/OS", c:"#bdc1c6"},
  {k:"free", label:"空き", c:"var(--surface-3)"},
];
function renderHomeRamAlloc(){
  const el = $("#home-ram-alloc");
  if (!el) return;
  const rows = [];
  for (const [sid, doc] of Object.entries(S.vram || {})){
    if (!doc || !doc.host_ram || !doc.host_ram.parts) continue;
    const hr = doc.host_ram;
    const sess = sessionById(sid);
    const label = sess ? sess.profile_name : (doc.model || sid);
    const total = hr.total_bytes || 0;
    const parts = hr.parts || {};
    const segs = RAM_PARTS.map(p => ({...p, b: parts[p.k] || 0})).filter(p => p.b > 0);
    const bar = total > 0
      ? `<div class="mbar" style="display:flex;height:10px;background:var(--line)">${segs.map(p =>
          `<i style="width:${(100*p.b/total).toFixed(2)}%;background:${p.c};border-radius:0;transition:none" title="${p.label} ${fmtGB(p.b)}"></i>`).join("")}</div>`
      : "";
    const chips = segs.map(p =>
      `<span style="display:inline-flex;align-items:center;gap:4px"><i style="width:8px;height:8px;border-radius:2px;background:${p.c};${p.k==="free"?"border:1px solid var(--line);":""}display:inline-block"></i>${p.label} <b>${fmtGB(p.b)}</b></span>`).join("");
    const tiers = hr.tiers;
    let tierLine = "";
    if (tiers && ((tiers.total_experts || 0) > 0 || (tiers.engram_disk_bytes || 0) > 0)) {
      const tbits = [];
      if ((tiers.total_experts || 0) > 0) {
        tbits.push(`MoE 層配置: VRAM ${parInt(tiers.vram_experts)} / RAM ${parInt(tiers.ram_experts)} / SSD ${parInt(tiers.ssd_experts)} (計 ${parInt(tiers.total_experts)})`);
      }
      if (parNum(tiers.hit_rate_pct) != null) tbits.push(`VRAM ヒット率 ${parF1(tiers.hit_rate_pct)}%`);
      if (parNum(tiers.ram_hit_rate_pct) != null) tbits.push(`RAM ヒット率 ${parF1(tiers.ram_hit_rate_pct)}%`);
      if ((tiers.ssd_reads || 0) > 0) tbits.push(`SSD 読込 ${parInt(tiers.ssd_reads)} 回`);
      if ((tiers.engram_disk_bytes || 0) > 0) tbits.push(`Engram/PLE 合計 ${fmtGB(tiers.engram_disk_bytes)}`);
      if (tbits.length) tierLine = `<div class="muted" style="margin-top:4px;font-size:11px">${esc(tbits.join(" · "))}</div>`;
    }
    rows.push(`<div style="margin-top:8px;border-top:1px dashed var(--line);padding-top:6px">
      <div class="m-hd"><b>RAM 割り当て</b><span class="r ellip" style="max-width:62%" title="${esc(label)}">${esc(label)}${hr.rss_bytes ? ` · RSS ${fmtGB(hr.rss_bytes)}` : ""}</span></div>
      ${bar}
      <div class="row muted" style="gap:8px;flex-wrap:wrap;margin-top:5px;font-size:11px">${chips}</div>
      ${tierLine}
    </div>`);
  }
  setHtml(el, rows.join(""), "home-ram-alloc", renderHomeRamAlloc);
}
function vramRowsForGpu(g){
  const out = [];
  for (const [sid, doc] of Object.entries(S.vram || {})){
    if (!doc || !Array.isArray(doc.gpus)) continue;
    for (const row of doc.gpus){
      const hit = (g.uuid && row.uuid) ? g.uuid === row.uuid
        : (row.index != null && String(row.index) === String(g.index));
      if (hit) out.push({sid, doc, row});
    }
  }
  return out;
}
function vramAllocHtml(g){
  const hits = vramRowsForGpu(g);
  if (!hits.length) return "";
  return hits.map(({sid, doc, row}) => {
    const sess = sessionById(sid);
    const label = sess ? sess.profile_name : (doc.model || sid);
    const total = row.total_bytes || 0;
    const parts = row.parts || {};
    const segs = VRAM_PARTS.map(p => ({...p, b: parts[p.k] || 0})).filter(p => p.b > 0);
    const bar = total > 0
      ? `<div class="mbar" style="display:flex;height:10px;background:var(--line)">${segs.map(p =>
          `<i style="width:${(100*p.b/total).toFixed(2)}%;background:${p.c};border-radius:0;transition:none" title="${p.label} ${fmtGB(p.b)}"></i>`).join("")}</div>`
      : "";
    const chips = segs.map(p =>
      `<span style="display:inline-flex;align-items:center;gap:4px"><i style="width:8px;height:8px;border-radius:2px;background:${p.c};${p.k==="free"?"border:1px solid var(--line);":""}display:inline-block"></i>${p.label} <b>${fmtGB(p.b)}</b></span>`).join("");
    return `<div style="margin-top:8px;border-top:1px dashed var(--line);padding-top:6px">
      <div class="m-hd"><b>VRAM 割り当て</b><span class="r ellip" style="max-width:62%" title="${esc(label)}">${esc(label)}</span></div>
      ${bar}
      <div class="row muted" style="gap:8px;flex-wrap:wrap;margin-top:5px;font-size:11px">${chips}</div>
    </div>`;
  }).join("");
}
function gpuCardHtml(g){
  const memPct = g.mem_total_mib? (g.mem_used_mib/g.mem_total_mib*100):0;
  return `<div data-gpu="${esc(g.uuid || g.index)}" style="border:1px solid var(--line);border-radius:var(--r2);padding:10px 12px">
    <div class="row" style="gap:6px"><b style="font-size:13px">GPU ${esc(g.index)}</b>
      <span class="grow ellip muted" style="font-size:11.5px">${esc(g.name)}</span></div>
    <div class="meter" style="margin-top:8px"><div class="m-hd"><b>使用率</b><span class="r">${g.util??0}%</span></div>
      <div class="mbar"><i class="${meterPct(g.util||0)}" style="width:${g.util||0}%"></i></div></div>
    <div class="meter"><div class="m-hd"><b>VRAM</b><span class="r">${Math.round(memPct)}% · ${Math.round((g.mem_used_mib||0)/1024*10)/10}/${Math.round((g.mem_total_mib||0)/1024*10)/10}GB</span></div>
      <div class="mbar"><i class="${meterPct(memPct)}" style="width:${memPct}%"></i></div></div>
    <div class="row muted" style="gap:10px;margin-top:6px;font-size:11.5px">
      <span><svg class=ic aria-hidden=true><use href=#i-thermo /></svg> <span data-f="temp">${g.temp??'-'}°C</span></span>
      <span><svg class=ic aria-hidden=true><use href=#i-bolt /></svg> <span data-f="power">${g.power??'-'}${g.power_limit?'/'+g.power_limit:''}W</span></span>
    </div><div data-vram>${vramAllocHtml(g)}</div></div>`;
}
function renderHomeGpus(){
  const el = $("#home-gpus"); const s = S.sys;
  if (s === undefined){ setHtml(el, `<span class="muted"><span class="spin"></span> GPU 検出中…</span>`, "home-gpus", renderHomeGpus); return; }
  if (s === null || !s.gpus || !s.gpus.length){
    setHtml(el, `<span class="muted">${esc((s&&s.error)||"GPU が見つかりません")}</span>`, "home-gpus", renderHomeGpus); return;
  }
  /* カードの顔ぶれ (UUID / index) が変わらない限り in-place 更新: メーターは幅と
     数値だけ (width トランジション維持)、温度 / 電力はテキストだけ、VRAM 割り当て
     内訳は変わったときだけ setHtml。4 秒ごとの全体組み直しでホバー / 選択 /
     アニメーションが飛ぶのを防ぐ。 */
  const cards = el.querySelectorAll("[data-gpu]");
  if (cards.length === s.gpus.length &&
      [...cards].every((c, i) => c.dataset.gpu === String(s.gpus[i].uuid || s.gpus[i].index))) {
    s.gpus.forEach((g, i) => {
      const tpl = document.createElement("template"); tpl.innerHTML = gpuCardHtml(g);
      const nc = tpl.content.firstElementChild;
      const om = cards[i].querySelectorAll(".meter"), nm = nc.querySelectorAll(".meter");
      om.forEach((m, k) => { if (nm[k]) _meterValues(m, nm[k]); });
      ["temp", "power"].forEach(f => {
        const o = cards[i].querySelector(`[data-f="${f}"]`), n = nc.querySelector(`[data-f="${f}"]`);
        if (o && n && o.textContent !== n.textContent) o.textContent = n.textContent;
      });
      const ov = cards[i].querySelector("[data-vram]"), nv = nc.querySelector("[data-vram]");
      if (ov && nv) setHtml(ov, nv.innerHTML, "gpu-vram-" + cards[i].dataset.gpu, renderHomeGpus);
    });
    return;
  }
  setHtml(el, `<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(220px,1fr))">` +
    s.gpus.map(gpuCardHtml).join("") + `</div>`, "home-gpus", renderHomeGpus);
}
function renderHomeLive(){
  const el = $("#home-live"); const live = liveSessions();
  const c = $("#home-live-count"); c.className = "badge " + (live.some(s=>s.ready)?"ok":"info");
  const ch = `<span class="dot"></span>${live.length}`;
  if (c.innerHTML !== ch) c.innerHTML = ch;
  if (!live.length){ setHtml(el, `<div class="empty" style="padding:16px 12px">稼働中のサーバーはありません。<br>
    <button class="primary" style="margin-top:10px" onclick="switchTab('launch')"><svg class=ic aria-hidden=true><use href=#i-play /></svg> 起動する</button></div>`, "home-live", renderHome); return; }
  const html = live.map(s=>{
    const url = s.port?`http://${esc(S.state.system.ip)}:${s.port}`:"";
    return `<div class="mini" data-row="${s.id}">
      ${statusBadge(s)}
      <span class="chip ${esc(s.backend)}">${esc(s.backend_name)}</span>
      <b class="grow ellip" style="font-size:13.5px">${esc(s.profile_name)}</b>
      <span class="lact">
        ${url?`<a class="btn" style="min-height:0;padding:4px 8px;font-size:12px" href="${url}" target="_blank" rel="noopener" title="OpenAI 互換 API のルートを開く">:${s.port}↗</a>`:""}
        ${s.ready?`<button class="ghost" style="min-height:0;padding:4px 8px;font-size:12px" title="プレイグラウンドでチャット" onclick="openPlayground('${s.id}')"><svg class=ic aria-hidden=true><use href=#i-chat /></svg></button>`:""}
        ${s.ready?`<button class="ghost" style="min-height:0;padding:4px 8px;font-size:12px" title="ベンチマーク" onclick="openBench('${s.profile_id}')"><svg class=ic aria-hidden=true><use href=#i-chart /></svg></button>`:""}
        <span class="muted upt mono" data-sid="${s.id}" data-pfx="稼働 " style="font-size:11.5px"></span>
        <button class="danger" style="min-height:0;padding:4px 10px;font-size:12px" onclick="stopSession('${s.id}')" ${S.busy[s.id]?"disabled":""}>${S.busy[s.id]?'<span class="spin"></span>':'<svg class=ic aria-hidden=true><use href=#i-stop /></svg>'}</button>
      </span>
    </div>`;
  }).join("");
  patchRows(el, html, "home-live", renderHome);   // 状態が変わった行だけ
  patchUptime(el, live);   // 稼働時間は in-place 更新 (毎秒の再構築理由にしない)
}
function renderHomeBackends(){
  const el = $("#home-backends");
  patchRows(el, (S.state.backends||[]).map(b=>{
    const det=b.detection; const live=(S.state.sessions||[]).filter(s=>s.backend===b.id&&isLive(s)).length;
    const cls = det.installed?"ok":"err";
    return `<div class="mini" data-row="${b.id}">
      <span class="chip ${esc(b.id)}">${esc(b.name)}</span>
      <span class="grow ellip muted" style="font-size:11.5px" title="${esc(det.python||det.detail||b.module_path)}">${esc(shortPath(det.python||det.detail||b.module_path))}</span>
      ${live?`<span class="badge info"><span class="dot"></span>稼働 ${live}</span>`:""}
      <span class="badge ${cls}"><span class="dot"></span>${det.installed?"検出":"未検出"}</span>
    </div>`;
  }).join(""), "home-backends", renderHome);   // 検出 / 稼働数が変わった行だけ
}
function renderHomeRecent(){
  const el = $("#home-recent"); const ss = (S.state.sessions||[]).slice(0,6);
  if (!ss.length){ setHtml(el, `<div class="muted" style="padding:8px 2px">まだ起動履歴がありません。</div>`, "home-recent", renderHome); return; }
  patchRows(el, ss.map(s=>`<div class="mini" data-row="${s.id}" style="cursor:pointer" title="このセッションを開く" onclick="gotoSession('${s.id}')">
    ${statusBadge(s)}
    <span class="grow ellip" style="font-size:13px">${esc(s.profile_name)}</span>
    <span class="chip ${esc(s.backend)}">${esc(s.backend_name)}</span>
    <span class="muted" style="font-size:11.5px">${
      isLive(s)?`<span class="upt" data-sid="${s.id}" data-pfx="稼働 "></span>` : (s.finished_at? fmtAgo(s.finished_at)+"に"+(s.status==="failed"?"異常終了":"終了") : "-")
    }</span>
  </div>`).join(""), "home-recent", renderHome);   // 「N 分前」等が変わった行だけ
  patchUptime(el, ss.filter(isLive));   // 稼働時間は in-place (行クリックのホバーを毎秒飛ばさない)
}
let clockInterval = null;
function tickHomeClock(){ fmtClock(); if(!clockInterval) clockInterval=setInterval(fmtClock,1000); }

/* ---------------- dashboard: デコード速度 (live slot graph) ----------------
   basalt の Speed カード: /metrics の history を 60 秒分の折れ線にし、
   --parallel のスロットを 1 本ずつ色 / 太さで重ね、右端に現在値を置く。
   ここではブラウザ側で 1 秒ごとに取得したサンプルを 60 点溜める。
   Strata / Basalt / FreeToken (新エンジン) / llama.cpp (--slots) はスロット毎の
   tok/s を描く。内訳の無い Maya / vLLM / SGLang / FreeToken 旧エンジンは
   全スロット合算だけを描く。 */
const PAR_HIST = 60;
const PAR_STEPS = [10, 20, 30, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500,
                   600, 750, 800, 1000, 1200, 1500, 2000, 2500, 3000, 4000, 5000,
                   6000, 8000, 10000, 12000, 15000, 20000, 25000, 30000];
const PAR_SERVERS = new Set(["strata", "strata-fork", "maya", "basalt",
                             "vllm", "sglang", "llamacpp", "freetoken", "freetoken-fork",
                             "llm-server"]);

function parInit(){
  if (!S.homePar) {
    S.homePar = { sid: "", samples: [], latest: null, error: "",
                  busy: false, timer: null, slotLast: {},
                  daily: { data: null, error: "", busy: false, last: 0, again: false, seq: 0 } };
    setTimeout(parPoll, 0);
    S.homePar.timer = setInterval(parPoll, 1000);
    // 非表示タブの 1 秒タイマーはブラウザに 1 分/回へ絞られる (Chrome/Firefox の
    // timer throttling)。復帰時に間隔の再開を待たず即再取得しないと、生成中なのに
    // 状態バッジが最後に読んだ "待機" のまま取り残される。
    const resync = () => { if (document.visibilityState === "visible") parPoll(true); };
    document.addEventListener("visibilitychange", resync);
    window.addEventListener("pageshow", resync);
  } else if (!S.homePar.timer) {
    S.homePar.timer = setInterval(parPoll, 1000);
  }
  return S.homePar;
}
function parServers(){
  return (S.state.sessions || []).filter(s =>
    s.status === "running" && s.ready && PAR_SERVERS.has(s.backend));
}
function parChoose(sid){
  const p = parInit();
  p.sid = sid;
  p.samples = [];
  p.latest = null;
  p.error = "";
  p.slotLast = {};
  p.daily = { data: null, error: "", busy: false, last: 0, again: false, seq: 0 };
  renderHomeParallel();
  parPoll(true);
  parDailyPoll(true);
}
async function parPoll(force){
  const p = parInit();
  if (S.tab !== "home" || !S.state) return;
  if (p.busy && !force) return;
  const servers = parServers();
  const ids = servers.map(s => s.id);
  if (!p.sid || !ids.includes(p.sid)) {
    p.sid = ids[0] || "";
    p.samples = [];
    p.latest = null;
    p.error = "";
    p.slotLast = {};
  }
  if (!p.sid){
    renderHomeParallel();
    return;
  }
  p.busy = true;
  const sid = p.sid;
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(sid)}/parallel`);
    if (p.sid !== sid) return;             // 選択が切り替わったら古い結果は捨てる
    p.latest = data;
    p.error = "";
    const sample = parSample(data);
    const last = p.samples[p.samples.length - 1];
    // タイマー制限後や切断後 (間隔が空いた時) は、古い点に 1 点足すより
    // サーバー側の 60 秒履歴から描き直す (古い点が現在値のように並ぶのを防ぐ)。
    if (!p.samples.length || !last || sample.t - last.t > 5) p.samples = parHistorySamples(data);
    const tail = p.samples[p.samples.length - 1];
    if (!tail || sample.t > tail.t + 0.2) {
      p.samples.push(sample);
      if (p.samples.length > PAR_HIST) p.samples.splice(0, p.samples.length - PAR_HIST);
    }
  } catch (e) {
    p.error = (e.status === 404 || e.status === 405)
      ? "デコード速度の取得用 API が見つかりません。llm-launcher を再起動すると有効になります。"
      : (e.message || String(e));
  } finally {
    p.busy = false;
  }
  // 1 日窓の平均アクティブ数は変化が緩いので 30 秒毎でよい (選択切替時は即時)。
  if (force || Date.now() / 1000 - p.daily.last >= PAR_DAILY_EVERY) parDailyPoll();
  renderHomeParallel();
}
function parSample(d){
  const live = (d && d.live) || {};
  const slots = Array.isArray(d && d.slots) ? d.slots : [];
  const pre = typeof live.prefill_tok_s === "number" ? live.prefill_tok_s
    : (typeof live.prefill_tok_s_mean === "number" ? live.prefill_tok_s_mean : null);
  return {
    t: typeof d.fetched_at === "number" ? d.fetched_at : Date.now() / 1000,
    total: typeof live.tok_s === "number" ? live.tok_s : null,
    prefill: pre,
    slots: slots.map(s => ({
      slot: typeof s.slot === "number" ? s.slot : null,
      tok_s: typeof s.tok_s === "number" ? s.tok_s : null,
    })),
    active: typeof live.active === "number" ? live.active : null,
  };
}
function parHistorySamples(d){
  const hist = (d && d.history) || {};
  const raw = Array.isArray(hist.tok_s) ? hist.tok_s : [];
  const preH = Array.isArray(hist.prefill_tok_s) ? hist.prefill_tok_s : [];
  const slotH = Array.isArray(hist.slot_tok_s) ? hist.slot_tok_s : [];
  // アクティブ数履歴は launcher がポーリング毎に覚えたもの (tok/s 履歴より
  // 短いことがある)。各系列とも右端 (現在) を揃えて添字を引き直す。
  const actH = Array.isArray(hist.active) ? hist.active : [];
  const n = Math.max(raw.length, preH.length, actH.length,
                     slotH.reduce((m, a) => Math.max(m, (a || []).length), 0));
  if (!n) return [];
  const now = typeof d.fetched_at === "number" ? d.fetched_at : Date.now() / 1000;
  return Array.from({ length: n }, (_, i) => {
    const v = raw.length ? raw[raw.length - n + i] : null;
    const pv = preH.length ? preH[preH.length - n + i] : null;
    const av = actH.length ? actH[actH.length - n + i] : null;
    return {
      t: now - (n - i),
      total: typeof v === "number" && Number.isFinite(v) ? v : null,
      prefill: typeof pv === "number" && Number.isFinite(pv) ? pv : null,
      slots: slotH.map((a, k) => {
        const sv = a && a[a.length - n + i];
        return { slot: k, tok_s: typeof sv === "number" && Number.isFinite(sv) ? sv : null };
      }).filter(x => x.tok_s != null),
      active: typeof av === "number" && Number.isFinite(av) ? av : null,
    };
  });
}
function parNum(v){
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}
function parF1(v){
  const n = parNum(v);
  return n == null ? "-" : n.toLocaleString("ja-JP", {minimumFractionDigits: 1, maximumFractionDigits: 1});
}
function parInt(v){
  const n = parNum(v);
  return n == null ? "-" : Math.round(n).toLocaleString("ja-JP");
}
function parNice(v){
  if (!(v > 0)) return 20;
  return PAR_STEPS.find(s => s >= v * 1.15) || Math.ceil(v * 1.15 / 10000) * 10000;
}
function parPadded(arr){
  const pad = Math.max(0, PAR_HIST - arr.length);
  return Array(pad).fill(null).concat(arr);
}
function parSegments(values, yFn){
  const out = []; let cur = [];
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (!Number.isFinite(v)) { if (cur.length) { out.push(cur); cur = []; } continue; }
    cur.push(`${(i / (PAR_HIST - 1) * 1000).toFixed(1)},${yFn(v).toFixed(1)}`);
  }
  if (cur.length) out.push(cur);
  return out;
}
// basalt の Decode/Prefill ヒーロー: 合算 1 本だけの 60 秒チャート。
// スロット毎の線はこのチャートには重ねず、下の Slot 行で各自のグラフを持つ。
function parChart(agg, max, opts){
  const o = opts || {};
  const stroke = o.color || "var(--acc)";
  const aria = o.aria || "全スロット合算のデコード速度、直近 60 秒";
  const tag = o.label || "全体";
  const W = 1000, H = 200, top = 12, bottom = 10;
  const y = v => H - bottom - Math.min(Math.max(v, 0) / max, 1) * (H - top - bottom);
  let out = "";
  [0, 0.25, 0.5, 0.75, 1].forEach(f => {
    const py = H - bottom - f * (H - top - bottom);
    out += `<line x1="0" y1="${py.toFixed(1)}" x2="${W}" y2="${py.toFixed(1)}" stroke="var(--line)" stroke-width="1" stroke-dasharray="2 5" vector-effect="non-scaling-stroke"/>`;
  });
  parSegments(agg, y).forEach(pts => {
    out += `<polyline points="${pts.join(" ")}" fill="none" stroke="${stroke}" stroke-width="2.1" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`;
  });
  let last = -1;
  for (let i = agg.length - 1; i >= 0; i--) if (Number.isFinite(agg[i])) { last = i; break; }
  let lab = "";
  if (last >= 0) {
    out += `<circle cx="${(last / (PAR_HIST - 1) * W).toFixed(1)}" cy="${y(agg[last]).toFixed(1)}" r="2.4" fill="${stroke}" vector-effect="non-scaling-stroke"/>`;
    lab = `<span class="par-cl" style="top:${(y(agg[last]) / H * 100).toFixed(1)}%;color:${stroke}">${esc(tag)}</span>`;
  }
  return `<div class="par-chart"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(aria)}">${out}</svg>${lab}</div>`;
}
// basalt の slotRows のミニグラフ列: スロット毎の 60 秒スパークライン
function parSpark(values, max){
  const W = 160, H = 30, top = 3, bottom = 3;
  const base = `<line x1="0" y1="${H - bottom}" x2="${W}" y2="${H - bottom}" stroke="var(--line)" stroke-width="1.4" vector-effect="non-scaling-stroke"/>`;
  const y = v => H - bottom - Math.min(Math.max(v, 0) / max, 1) * (H - top - bottom);
  const segs = []; let cur = [];
  for (let i = 0; i < (values || []).length; i++) {
    const v = values[i];
    if (!Number.isFinite(v)) { if (cur.length) { segs.push(cur); cur = []; } continue; }
    cur.push(`${(i / (values.length - 1) * W).toFixed(1)},${y(v).toFixed(1)}`);
  }
  if (cur.length) segs.push(cur);
  const lines = segs.map(pts => `<polyline points="${pts.join(" ")}" fill="none" stroke="var(--acc)" stroke-width="1.4" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${base}${lines}</svg>`;
}
// basalt の slotRows と同じグリッド: Slot N + 状態 / tok/s / Last 60 s (スロット
// 毎の独立グラフ) / Output tok / Context。行は常に全スロット分keepingし、待機行は
// 値を薄くして最後の数字だけ残す (グリッドの形を変えない)。Accept 列は
// Strata の /metrics がスロット毎の下書き数を出さないため無い。
function parSlotNote(latest){
  const live = latest && latest.live || {};
  const active = parNum(live.active);
  return `<div class="par-note">このサーバーはスロット毎の内訳を出していません。${active != null ? "アクティブ " + parInt(active) + " 本・" : ""}全スロット合算のデコード速度だけを描いています。</div>`;
}
/* 行 (head + 各スロット) だけの HTML。容器 (.par-slots) は呼び出し側が持ち、
   patchRows で行単位の選択的更新をする (1 行の選択で他のスロットを止めない)。 */
function parSlotTable(latest, series, p){
  const slots = latest && Array.isArray(latest.slots) ? latest.slots : [];
  const st = {
    idle: ["待機", ""], reading: ["読み込み", "warn"], prefill: ["読み込み", "warn"],
    generating: ["生成中", "ok"], decoding: ["生成中", "ok"],   // basalt/Strata とも decoding を返す
    writing: ["生成中", "ok"], "": ["-", ""],
  };
  const maxCtx = parNum(latest.server && latest.server.max_context);
  const ctxLabel = v => v != null && v > 0 ? (v >= 1000 ? Math.round(v / 1000) + "k" : String(v)) : "?";
  const max = parNice(Math.max(20, ...series.map(a => Math.max(0, ...a.map(v => parNum(v) || 0)))));
  const rows = slots.map((s, k) => {
    const idx = s.slot == null ? k : s.slot;
    const busy = (s.state || "") !== "idle";
    const reading = s.state === "reading" || s.state === "prefill";
    const prompt = s.prompt_tokens != null ? s.prompt_tokens : s.held_tokens;
    const rateVal = (reading && parNum(s.prefill_tok_s) != null) ? s.prefill_tok_s : s.tok_s;
    if (busy) p.slotLast[idx] = { state: s.state, tok_s: rateVal, generated: s.generated, prompt };
    const shown = busy ? { state: s.state, tok_s: rateVal, generated: s.generated, prompt }
                       : (p.slotLast[idx] || { state: "idle", prompt });
    const [label, cls] = (busy ? st[s.state || ""] : st.idle) || [s.state || "-", ""];
    const mut = busy ? "" : " mut";
    const ctx = busy ? prompt : (s.held_tokens != null ? s.held_tokens : shown.prompt);
    const ctxText = (reading && parNum(s.prompt_read) != null && parNum(prompt) != null && s.prompt_read < prompt)
      ? `${parInt(s.prompt_read)}/${parInt(prompt)} / ${ctxLabel(s.n_ctx || maxCtx)}`
      : `${parInt(ctx)} / ${ctxLabel(s.n_ctx || maxCtx)}`;
    const acc = s.accept != null ? s.accept + "%" : "-";
    return `<div class="par-srow" data-row="slot-${idx}" role="row">
      <span class="par-slotid"><span class="nm">Slot ${idx + 1}</span><i class="${cls}">${esc(label)}</i></span>
      <span class="par-num${mut}">${parF1(shown.tok_s)}</span>
      <span class="par-sk">${parSpark(series[k] || [], max)}</span>
      <span class="par-num par-gen${mut}">${parInt(shown.generated)}</span>
      <span class="par-num par-ctx${mut}">${ctxText}</span>
      <span class="par-num par-acc${mut}">${acc}</span>
    </div>`;
  }).join("");
  return `<div class="par-srow par-head" data-row="head" role="row">
      <span>Slot</span><span>tok/s</span><span>Last 60 s</span><span class="par-gen">Output tok</span><span class="par-ctx">Context</span><span class="par-acc">Accept</span>
    </div>${rows}`;
}
function parSlotFoot(latest){
  const slots = latest && Array.isArray(latest.slots) ? latest.slots : [];
  if (!slots.length) return "";
  const busyN = slots.filter(s => (s.state || "") !== "idle").length;
  return `<div class="par-foot">${busyN} / ${slots.length} スロット稼働${parNum(latest.live && latest.live.queued) > 0 ? ` · 待ち ${parInt(latest.live.queued)}` : ""}</div>`;
}
function renderHomeParallel(){
  const el = $("#home-par"), sel = $("#home-par-select"), dailyEl = $("#home-par-daily");
  if (!el || !sel) return;
  const p = parInit();
  const servers = parServers();
  /* 選択肢は setOptions = 顔ぶれが変わらなければ触らない / ドロップダウンを開いて
     いる (フォーカスがある) 間は組み直さない。1 秒ポーリングで選択が飛ぶのを防ぐ。 */
  setOptions(sel, servers.length
    ? servers.map(s => `<option value="${esc(s.id)}">${esc(s.profile_name)} · ${esc(s.backend_name)} :${esc(s.port || "?")}</option>`).join("")
    : `<option value="">— 対応サーバーなし —</option>`, "par-sel", renderHomeParallel);
  const stateEl = $("#home-par-state"), cntEl = $("#home-par-count"), rateEl = $("#home-par-rate");
  if (!servers.length){
    sel.value = "";
    stateEl.className = "badge info";
    const sh = `<span class="dot"></span>未検出`;
    if (stateEl.innerHTML !== sh) stateEl.innerHTML = sh;
    cntEl.textContent = "";
    rateEl.innerHTML = "-";
    setHtml(el, `<div class="par-empty">
      プレフィル・デコード速度 (/metrics / /v1/stats) を公開するサーバーが稼働していません。<br>
      グラフを描くには、起動タブからサーバーを起動してください。<br>
      <span class="muted">スロットごとの内訳に対応: llm-server / Strata / Basalt / FreeToken / llama.cpp (--slots)。SGLang は --enable-metrics、llama.cpp の合算は --metrics が必要です。</span>
    </div>`, "home-par", renderHomeParallel);
    if (dailyEl) setHtml(dailyEl, "", "par-daily", renderHomeParallel);
    return;
  }
  if (!p.sid || !servers.some(s => s.id === p.sid)) {
    p.sid = servers[0].id;
    p.samples = [];
    p.latest = null;
    p.error = "";
  }
  sel.value = p.sid;
  const latest = p.latest;
  const live = latest && latest.live || {};
  const state = live.state || "";
  const stateMap = {
    generating: ["ok", "生成中"], reading: ["warn", "読み込み"], idle: ["", "待機"],
    unloaded: ["", "未ロード"], loading: ["warn", "ロード中"],
  };
  const [stateCls, stateLabel] = stateMap[state] || ["", state || "—"];
  stateEl.className = "badge " + stateCls;
  const sh = `<span class="dot"></span>${esc(stateLabel)}`;
  if (stateEl.innerHTML !== sh) stateEl.innerHTML = sh;
  const parallel = parNum(live.parallel), running = parNum(live.running);
  const bits = [];
  if (parallel != null && parallel > 1) bits.push(`並列 ${parInt(parallel)}`);
  else if (running != null && running > 1) bits.push(`稼働 ${parInt(running)} 本`);
  if (parNum(live.waiting) > 0) bits.push(`待ち ${parInt(live.waiting)}`);
  cntEl.textContent = bits.join(" · ");
  const nowTok = parNum(live.tok_s);
  const nowPre = parNum(live.prefill_tok_s) != null ? parNum(live.prefill_tok_s) : parNum(live.prefill_tok_s_mean);
  const lastPre = parNum(live.last_prefill_tok_s);
  const preVal = (nowPre != null && nowPre > 0) ? nowPre : lastPre;
  const preTag = (nowPre != null && nowPre > 0) ? "プレフィル" : "直近プレフィル";
  const lpTok = parNum(live.last_prefill_tokens), lpCache = parNum(live.last_prefill_cached);
  const cachePct = (lpTok != null && lpTok > 0 && lpCache != null && lpCache > 0)
    ? Math.min(100, Math.round(lpCache / lpTok * 100)) : null;
  const preRateHtml = preVal != null
    ? `<span class="par-act" title="プレフィル処理速度"><span class="par-sub">${preTag}</span> <b style="color:var(--warn)">${parF1(preVal)}</b><span class="par-unit">tok/s</span>${cachePct != null ? `<span class="par-sub">(再利用 ${cachePct}%)</span>` : ""}</span>`
    : "";
  // 1日平均アクティブ数: リセット時刻起点の窓平均 (launcher が 1 分バケットで
  // 蓄積)。瞬間値ではなく 1 日の平均をここに出す。詳細グラフは下の 1 日セクション。
  // ピーク (1 分平均の最大) も平均の隣に添える。
  const daily = p.daily && p.daily.data;
  const dAvg = daily ? parNum(daily.avg) : null;
  const dPeak = daily ? parNum(daily.peak) : null;
  const peakTip = dPeak != null ? ` · ピーク ${parF1(dPeak)} 本 (${parDailyWhen(daily.peak_at)})` : "";
  const actHtml = dAvg != null
    ? `<span class="par-act" title="${parDailyWhen(daily.window_start)} からのアクティブ (処理中) リクエスト本数の平均 · リセット時刻 ${esc(daily.reset_time || "")} · 観測 ${parInt(daily.minutes)} 分${peakTip}${parNum(live.active) != null ? ` · 現在 ${parInt(live.active)} 本` : ""}">1 日平均 <b>${parF1(dAvg)}</b><span class="par-unit">本</span>${dPeak != null ? `・ピーク <b>${parF1(dPeak)}</b><span class="par-unit">本</span>` : ""}</span>`
    : "";
  rateEl.innerHTML = (nowTok != null
    ? `<b>${parF1(nowTok)}</b><span class="par-unit">tok/s</span><span class="par-sub">デコード</span>`
    : `<span class="par-sub">-</span>`) + preRateHtml + actHtml;
  /* 1 日窓 (リセット時刻 input を含む) は別容器: 毎秒のチャート更新は入力欄に触らず、
     入力中 / 未保存編集のある間は組み直さない (setHtml の formDirty / uiBusyIn)。 */
  if (dailyEl) setHtml(dailyEl, parDailySection(p), "par-daily", renderHomeParallel);
  if (!latest && !p.error) {
    setHtml(el, `<span class="muted"><span class="spin"></span> サーバーの /metrics を待っています…</span>`, "home-par", renderHomeParallel);
    return;
  }
  const slots = Array.isArray(latest && latest.slots) ? latest.slots : [];
  const slotSeries = slots.map(meta => parPadded(p.samples.map(x => {
    const found = (x.slots || []).find(item => item.slot === meta.slot);
    return found ? found.tok_s : null;
  })));
  const agg = parPadded(p.samples.map(x => x.total));
  const values = [];
  agg.forEach(v => { if (parNum(v) != null) values.push(v); });
  const max = parNice(Math.max(20, ...values));
  const preAgg = parPadded(p.samples.map(x => x.prefill));
  const preValues = [];
  preAgg.forEach(v => { if (parNum(v) != null) preValues.push(v); });
  const preMax = parNice(Math.max(20, ...preValues, lastPre || 0));
  const hasPrefill = preValues.length > 0 || lastPre != null;
  let decChart;
  let preChart;
  if (p.samples.length < 2) {
    decChart = `<div class="par-chart-empty"><span class="spin"></span> 次の 1 秒サンプルを待っています…</div>`;
    preChart = `<div class="par-chart-empty"><span class="spin"></span> 次の 1 秒サンプルを待っています…</div>`;
  } else {
    decChart = parChart(agg, max, { color: "var(--acc)", aria: "全スロット合算のデコード速度、直近 60 秒", label: "デコード" });
    preChart = hasPrefill
      ? parChart(preAgg, preMax, { color: "var(--warn)", aria: "プレフィル速度、直近 60 秒", label: "プレフィル" })
      : `<div class="par-chart-empty">このバックエンドはプレフィル速度を出力していません</div>`;
  }
  const errNote = p.error ? `<div class="par-note err">${esc(p.error)}</div>` : "";
  const model = latest && latest.server && latest.server.model ? latest.server.model : "";
  const decMeta = `<div class="par-meta">
    <span class="par-chart-title">デコード速度${model ? ` · <span class="muted" style="font-weight:400">${esc(model)}</span>` : ""}</span>
    <span>max ${parInt(max)} tok/s</span>
    <span>${p.samples.length} 点 / ${PAR_HIST} 秒</span>
  </div>`;
  const preMetaSub = preVal != null
    ? `${preTag} ${parF1(preVal)} tok/s${cachePct != null ? ` · 再利用 ${cachePct}%` : ""}`
    : (hasPrefill ? "待機中" : "");
  const preMeta = `<div class="par-meta">
    <span class="par-chart-title">プレフィル速度${preMetaSub ? ` · <span class="muted" style="font-weight:400">${esc(preMetaSub)}</span>` : ""}</span>
    <span>${hasPrefill ? `max ${parInt(preMax)} tok/s` : "-"}</span>
  </div>`;
  /* チャート (毎秒のライブ) とスロット表を別容器に: 表でテキスト選択して読んで
     いる間は表だけ後回しになり、チャートと現在値は動き続ける。 */
  if (!el.querySelector("[data-par-chart]")) el.innerHTML = `<div data-par-chart></div><div data-par-slots></div>`;
  const chEl = el.querySelector("[data-par-chart]"), slEl = el.querySelector("[data-par-slots]");
  const chartHtml = `<div class="dash-2col par-dual">
    <div class="par-chart-wrap">${decMeta}${decChart}
      <div class="par-axis"><span>60 秒前</span><span>30 秒</span><span>現在</span></div>
    </div>
    <div class="par-chart-wrap">${preMeta}${preChart}
      <div class="par-axis"><span>60 秒前</span><span>30 秒</span><span>現在</span></div>
    </div>
  </div>${errNote}`;
  if (chEl._html !== chartHtml) { chEl._html = chartHtml; chEl.innerHTML = chartHtml; }
  /* スロット表は行単位: 1 行を選択して読んでいても、他のスロットの数値は進む */
  if (!slEl.querySelector("[data-par-tbl]")) slEl.innerHTML = `<div data-par-tbl></div><div data-par-foot></div>`;
  const tblEl = slEl.querySelector("[data-par-tbl]");
  if (latest && Array.isArray(latest.slots) && latest.slots.length) {
    if (!tblEl.querySelector(".par-slots")) tblEl.innerHTML = `<div class="par-slots" role="table" aria-label="スロット別の稼働と直近 60 秒"></div>`;
    patchRows(tblEl.querySelector(".par-slots"), parSlotTable(latest, slotSeries, p), "par-slots", renderHomeParallel);
  } else {
    setHtml(tblEl, parSlotNote(latest), "par-slots", renderHomeParallel);
  }
  const ftEl = slEl.querySelector("[data-par-foot]"), ft = parSlotFoot(latest);
  if (ftEl._html !== ft) { ftEl._html = ft; ftEl.innerHTML = ft; }
}

/* ---------------- dashboard: 平均アクティブ数 (1 日窓) ----------------
   リセット時刻 (既定 00:00、変更可) を起点に launcher が 1 分バケットで
   蓄積したアクティブ (処理中) リクエスト本数を描く。破線は窓全体の平均
   (=「1日平均」)。手動リセットは今この時点から新しい窓を開始する。 */
const PAR_DAILY_EVERY = 30;      // 秒。変化が緩いので 1 秒毎には取得しない
function parDailyWhen(ts){
  if (typeof ts !== "number" || !Number.isFinite(ts)) return "-";
  return new Date(ts * 1000).toLocaleString("ja-JP",
    {month:"numeric", day:"numeric", hour:"2-digit", minute:"2-digit"});
}
async function parDailyPoll(force){
  const p = parInit();
  if (!p.sid) return;
  if (p.daily.busy) { if (force) p.daily.again = true; return; }
  if (!force && Date.now() / 1000 - p.daily.last < PAR_DAILY_EVERY) return;
  p.daily.busy = true;
  p.daily.again = false;
  const sid = p.sid;
  const seq = p.daily.seq || 0;
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(sid)}/parallel/daily`);
    if (p.sid !== sid || (p.daily.seq || 0) !== seq) return;             // 選択切替や PUT 後の古い応答は捨てる
    p.daily.data = data;
    p.daily.error = "";
  } catch (e) {
    if (p.sid !== sid || (p.daily.seq || 0) !== seq) return;
    p.daily.error = (e.status === 404 || e.status === 405)
      ? "平均アクティブ数の取得用 API が見つかりません。llm-launcher を再起動すると有効になります。"
      : (e.message || String(e));
  } finally {
    p.daily.busy = false;
    if (p.sid === sid) p.daily.last = Date.now() / 1000;
    if (p.daily.again) { p.daily.again = false; setTimeout(() => parDailyPoll(true), 0); }
  }
  renderHomeParallel();
}
async function parDailyResetTime(v){
  const p = parInit();
  const dailyEl = $("#home-par-daily");
  const inp = $("#home-par-reset-time");
  if (!/^\d{2}:\d{2}$/.test(v || "")) {
    if (inp && inp.dataset.base !== undefined) inp.value = inp.dataset.base;
    return;
  }
  const seq = (p.daily.seq = (p.daily.seq || 0) + 1);
  try {
    await api("/api/parallel/daily/settings", {method: "PUT", body: {reset_time: v}});
    if ((p.daily.seq || 0) === seq && p.daily.data) p.daily.data.reset_time = v;
    toast(`平均アクティブ数のリセット時刻を ${v} にしました`);
    if (dailyEl) stampForm($("#home-par-daily"));   // 保存済み = 今の入力値を基準に (dirty 解除)
  } catch (e) {
    if (inp && inp.dataset.base !== undefined) inp.value = inp.dataset.base;
    toast(e.message || String(e));
  }
  parDailyPoll(true);
}
async function parDailyReset(){
  const p = parInit();
  if (!p.sid) return;
  if (!confirm("1 日の集計をリセットしますか？\nこれまでの集計を破棄し、今から集計し直します。")) return;
  try {
    await api(`/api/sessions/${encodeURIComponent(p.sid)}/parallel/daily/reset`, {method: "POST"});
    toast("1 日の集計をリセットしました");
  } catch (e) { toast(e.message || String(e)); }
  parDailyPoll(true);
}
function parDailyChart(d){
  const W = 1000, H = 160, top = 12, bottom = 10;
  const t0 = d.window_start, t1 = Math.max(d.now, t0 + 60);
  const rows = d.buckets || [];
  const yMax = Math.max(1, Math.ceil(Math.max(1, ...rows.map(r => r[1])) * 1.15));
  const x = t => Math.min(Math.max((t - t0) / (t1 - t0), 0), 1) * W;
  const y = v => H - bottom - Math.min(Math.max(v, 0) / yMax, 1) * (H - top - bottom);
  let out = "";
  [0, 0.25, 0.5, 0.75, 1].forEach(f => {
    const py = H - bottom - f * (H - top - bottom);
    out += `<line x1="0" y1="${py.toFixed(1)}" x2="${W}" y2="${py.toFixed(1)}" stroke="var(--line)" stroke-width="1" stroke-dasharray="2 5" vector-effect="non-scaling-stroke"/>`;
  });
  // 1 分バケット (その分の平均) の折れ線。バケット中央に点を置く。
  const pts = rows.map(r => `${x(r[0] + 30).toFixed(1)},${y(r[1]).toFixed(1)}`);
  if (pts.length) out += `<polyline points="${pts.join(" ")}" fill="none" stroke="var(--acc)" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`;
  // 1日平均 (窓全体の平均) の破線
  const avg = parNum(d.avg);
  let lab = "";
  if (avg != null) {
    const py = y(avg);
    out += `<line x1="0" y1="${py.toFixed(1)}" x2="${W}" y2="${py.toFixed(1)}" stroke="var(--warn)" stroke-width="1.4" stroke-dasharray="6 4" vector-effect="non-scaling-stroke"/>`;
    lab = `<span class="par-cl" style="top:${(py / H * 100).toFixed(1)}%;color:var(--warn)">1 日平均 ${parF1(avg)}</span>`;
  }
  // ピーク (1 分平均の最大) の点 + 数値ラベル (yMax が 15% の余白を持つので
  // ラベルは常に点の上に収まる)。
  const peak = parNum(d.peak);
  if (peak != null && rows.length) {
    const pr = rows.find(r => r[0] === d.peak_at) || rows.reduce((a, b) => (b[1] > a[1] ? b : a));
    const px = x(pr[0] + 30), py = y(pr[1]);
    out += `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="2.6" fill="var(--err)" vector-effect="non-scaling-stroke"/>`;
    const lx = Math.min(Math.max(px / W * 100, 8), 78);   // 右端の平均ラベルと重ねない
    lab += `<span class="par-cl-peak" style="left:${lx.toFixed(1)}%;top:${(py / H * 100).toFixed(1)}%">ピーク ${parF1(peak)}</span>`;
  }
  const hm = ts => new Date(ts * 1000).toLocaleTimeString("ja-JP", {hour:"2-digit", minute:"2-digit"});
  return `<div class="par-chart"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="リセット時刻からのアクティブ数と 1 日平均・ピーク">${out}</svg>${lab}</div>
  <div class="par-axis"><span>${parDailyWhen(t0)}</span><span>${hm((t0 + t1) / 2)}</span><span>${hm(t1)} (現在)</span></div>`;
}
function parDailySection(p){
  const d = p.daily && p.daily.data;
  const rt = d && d.reset_time ? d.reset_time : "00:00";
  const head = `<div class="par-daily-h">
    <b>アクティブ数 ・ 1 日</b>
    <span class="muted">${d ? `開始 ${parDailyWhen(d.window_start)} ・ 観測 ${parInt(d.minutes)} 分${parNum(d.peak) != null ? ` ・ ピーク ${parF1(d.peak)} 本 (${parDailyWhen(d.peak_at)})` : ""} ・ 毎日 ${esc(rt)} にリセット` : "1 分単位で集計中…"}</span>
    <span class="grow"></span>
    <label class="par-lab" for="home-par-reset-time">リセット時刻</label>
    <input type="time" id="home-par-reset-time" class="par-time" value="${esc(rt)}" onchange="parDailyResetTime(this.value)" aria-label="平均アクティブ数のリセット時刻">
    <button class="ghost" style="min-height:28px;padding:4px 10px;font-size:12px" title="これまでの集計を破棄し、今から集計し直します" onclick="parDailyReset()">今すぐリセット</button>
  </div>`;
  let body;
  if (p.daily && p.daily.error) body = `<div class="par-note err">${esc(p.daily.error)}</div>`;
  else if (!d) body = `<div class="par-chart-empty par-daily-empty"><span class="spin"></span> 1 日データを読み込み中…</div>`;
  else if (!(d.buckets || []).length) body = `<div class="par-note">まだアクティブ数のサンプルがありません。サーバー稼働中は launcher が数秒ごとに集計します (1 分単位)。平均は観測できた分の平均です。</div>`;
  else body = parDailyChart(d);
  return `<div class="par-daily">${head}${body}</div>`;
}

