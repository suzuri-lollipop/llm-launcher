/* ===================================================================
   view: launch — 旧 index.html からの分割ファイル (classic script)
   =================================================================== */
"use strict";
VIEWS.launch = `
  <section id="view-launch" class="view hidden">
    <div id="running-strip"></div>
    <h2 class="view-title">起動するサーバーを選ぶ</h2>
    <div class="filters" id="launch-filters"></div>
    <div class="grid c2" id="launch-grid"></div>
  </section>
`;
function renderLaunch() {
  const strip = $("#running-strip");
  const live = liveSessions();
  setHtml(strip, live.length ? `<div class="card notice ok">
    <div class="row"><b style="font-size:14px"><svg class=ic aria-hidden=true><use href=#i-play /></svg> 稼働中: ${live.length} 台</b><span class="grow"></span>
    <button class="ghost" onclick="switchTab('running')">「稼働中」タブへ →</button></div>
    <div class="row" style="margin-top:8px">${live.map(s => `
      <span class="badge ${s.ready?"ok":"warn"}" style="cursor:pointer" onclick="switchTab('running')">
      <span class="dot"></span>${esc(s.profile_name)} · ${esc(s.backend_name)} · :${s.port||"-"}</span>`).join("")}
    </div></div>` : "", "launch-strip", renderLaunch);
  const bks = S.state.backends;
  const f = $("#launch-filters");
  /* フィルタは顔ぶれ (id + 名前) が変わらない限り選択クラスだけ in-place で切り替える。
     クリックのたびに組み直すとフォーカス / ホバーが飛ぶ。setHtml は中身が変わらな
     い限り触らず、操作中の箱は後回しにする。 */
  const chips = [{id:"all",name:"すべて"}, ...bks];
  patchChips(f, chips, S.filter, chips.map(b =>
    `<button class="fchip ${S.filter===b.id?"on":""}" onclick="S.filter='${b.id}';userRender(renderLaunch)">${esc(b.name)}</button>`).join(""),
    "launch-filters", renderLaunch);
  const g = $("#launch-grid");
  const ps = S.state.profiles.filter(p => S.filter === "all" || p.backend === S.filter);
  if (!ps.length) {
    setHtml(g, `<div class="empty" style="grid-column:1/-1">
      起動プロファイルがありません。<br><br>
      <button class="primary" onclick="openEditor()">＋ プロファイルを作成</button></div>`, "launch-grid", renderLaunch);
    return;
  }
  const html = ps.map(p => {
    const b = backendById(p.backend), s = liveOf(p.id);
    const vals = p.values || {};
    const model = vals.model || "";
    return `<div class="card" data-row="${p.id}">
      <div class="row">
        <span class="chip ${esc(p.backend)}">${esc(b ? b.name : p.backend)}</span>
        <b class="grow ellip" style="font-size:15.5px">${esc(p.name)}</b>
        ${statusBadge(s)}
      </div>
      <div class="kvs" style="margin-top:10px">
        <span>モデル</span><span class="v ellip" title="${esc(model)}">${esc(model || "-")}</span>
        <span>ポート</span><span class="v mono">${esc(vals.port || b?.default_port || "-")}</span>
        ${p.note ? `<span>メモ</span><span class="v">${esc(p.note)}</span>` : ""}
      </div>
      ${s ? `<div class="muted" style="margin-top:8px">${s.status==="running"||s.status==="starting"?`<span class="upt" data-sid="${s.id}" data-pfx="稼働 "></span>`:"稼働 -"} · PID ${s.pid}${s.ready?' · <a href="http://'+esc(S.state.system.ip)+':'+s.port+'" target="_blank" rel="noopener">API ↗</a>':''}</div>` : ""}
      <div class="row" style="margin-top:12px">
        ${s
          ? `<button class="danger" onclick="stopSession('${s.id}')" ${S.busy[s.id]?"disabled":""}>${S.busy[s.id]?'<span class="spin"></span>':'<svg class=ic aria-hidden=true><use href=#i-stop /></svg>'} 停止</button>
             <button onclick="switchTab('running');openLog('${s.id}')">ログ</button>
             ${s.ready?`<button onclick="openPlayground('${s.id}')"><svg class=ic aria-hidden=true><use href=#i-chat /></svg> Play</button>`:""}
             ${s.ready?`<button class="need-bench" onclick="openBench('${p.id}')"><svg class=ic aria-hidden=true><use href=#i-chart /></svg> Bench</button>`:""}`
          : `<button class="primary" onclick="startProfile('${p.id}')" ${S.busy[p.id]?"disabled":""}>${S.busy[p.id]?'<span class="spin"></span>':'<svg class=ic aria-hidden=true><use href=#i-play /></svg> 起動'}</button>
             <button class="need-bench" onclick="openBench('${p.id}')"><svg class=ic aria-hidden=true><use href=#i-chart /></svg> Bench</button>`}
        ${calSupports(p.backend) ? `<button class="need-cal" title="この PC 向けのキャリブレーションをワンクリック実行 (Maya / Strata / FreeToken / llm-server)" onclick="calProfileQuick('${p.id}')"><svg class=ic aria-hidden=true><use href=#i-target /></svg> キャリブレーション</button>` : ""}
        <span class="grow"></span>
        <button class="ghost need-edit" onclick="openEditor('${p.id}')">編集</button>
      </div>
    </div>`;
  }).join("");
  // 行単位: 状態 / 内容が変わったプロファイルのカードだけ組み直す
  patchRows(g, html, "launch-grid", renderLaunch);
  patchUptime(g, live);   // 稼働時間は in-place 更新 (毎秒の再構築理由にしない)
}

