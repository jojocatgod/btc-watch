/* btc-watch 看盘页 — 纯静态，读取 repo 里的 data/*.json */
'use strict';

const REPO = 'jojocatgod/btc-watch';
const qs = new URLSearchParams(location.search);
const DATA = qs.get('data') || (location.hostname === 'localhost' || location.protocol === 'file:'
  ? '../data/' : `https://raw.githubusercontent.com/${REPO}/main/data/`);
const POLL_MS = 60 * 1000;
const SAT_MAX_H = 54316;
const TONE = { g: ['#56d364', '#12261a', '#23863660'], y: ['#f2cc60', '#2a2112', '#5c4415'], r: ['#ff7b72', '#2d1517', '#f8514966'], n: ['#8b949e', '#161b22', '#30363d'], b: ['#79c0ff', '#0f1d33', '#1f6feb55'] };
const LV_TONE = { '低': 'g', '中': 'y', '高': 'r' };
const LV_RANK = { '低': 0, '中': 1, '高': 2 };

// ---------------------------------------------------------------- utils
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const safeUrl = (u) => (typeof u === 'string' && /^https:\/\//.test(u) ? u : '');
const num = (x, d = 0) => (x == null || isNaN(x) ? '—' : Number(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
const sgn = (x, d = 1, suf = '%') => (x == null || isNaN(x) ? '—' : (x >= 0 ? '+' : '') + Number(x).toFixed(d) + suf);
const pct = (a, b) => (a == null || !b ? null : (a / b - 1) * 100);
const jst = (ts, withDate) => {
  const d = new Date(ts * 1000 + 9 * 3600 * 1000);
  const p = (n) => String(n).padStart(2, '0');
  const hm = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
  return withDate ? `${p(d.getUTCMonth() + 1)}/${p(d.getUTCDate())} ${hm}` : hm;
};
const chip = (tone, text) => { const t = TONE[tone]; return `<span class="chip" style="background:${t[1]};color:${t[0]}"><span class="dot" style="background:${t[0]}"></span>${esc(text)}</span>`; };
const store = {
  get(k, d) { try { const v = localStorage.getItem('bw.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('bw.' + k, JSON.stringify(v)); } catch (e) { /* ignore */ } },
};
async function getJSON(name) {
  const r = await fetch(DATA + name + '?t=' + Math.floor(Date.now() / 60000), { cache: 'no-store' });
  if (!r.ok) throw new Error(name + ' ' + r.status);
  return r.json();
}

// ---------------------------------------------------------------- state
const S = {
  tab: store.get('tab', 'main'),
  set: Object.assign({ sound: false, notify: false, yellow: false, hl: '#141a22', pageSize: 3, auto: true, iv: '1H' }, store.get('settings', {})),
  layers: Object.assign({ zones: true, alerts: true, low: true, vol: true }, store.get('layers', {})),
  web: null, feed: null, chain: null,
  shown: null, usdtShown: 4, oldShown: 6, voicesShown: 6, wShown: 8, wf: '全部', whales: null,
  seen: Object.assign({ report: 0, evt: 0 }, store.get('seen', {})),
  acked: store.get('acked', []),
  newTs: 0, nextPoll: 0, errs: [],
};
S.shown = S.set.pageSize;

// ---------------------------------------------------------------- alerts (sound / notification)
let audioCtx = null;
function beep(level) {
  if (!S.set.sound) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const n = level === '高' ? 3 : 1;
    for (let i = 0; i < n; i++) {
      const o = audioCtx.createOscillator(); const g = audioCtx.createGain();
      o.type = 'sine'; o.frequency.value = level === '高' ? 880 : 660;
      const t0 = audioCtx.currentTime + i * 0.28;
      g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(0.25, t0 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.22);
      o.connect(g).connect(audioCtx.destination); o.start(t0); o.stop(t0 + 0.24);
    }
  } catch (e) { /* ignore */ }
}
function notify(title, body) {
  if (!S.set.notify || !('Notification' in window) || Notification.permission !== 'granted') return;
  try { new Notification(title, { body, tag: 'btc-watch' }); } catch (e) { /* ignore */ }
}
function alertUser(level, title, body) { beep(level); notify(title, body); }

// ---------------------------------------------------------------- derived status
function mainStatus() {
  const r = S.feed && S.feed.reports && S.feed.reports[0];
  if (!r) return ['n', '等待首次分析'];
  return [LV_TONE[r.level] || 'n', { '低': '平稳', '中': '注意', '高': '要行动' }[r.level] || '—'];
}
function usdtStatus() {
  const f = S.web && S.web.flows; if (!f || f.usdt_px == null) return ['n', '无数据'];
  if (f.usdt_px < 0.995) return ['r', '脱锚'];
  if (f.usdt_d1 != null && f.usdt_d1 <= -1.2) return ['r', '大额赎回'];
  if (f.usdt_px < 0.999) return ['y', '轻微偏离'];
  if (S.feed && S.feed.usdt_level === '高') return ['y', '消息面风险'];
  return ['g', '锚定正常'];
}
const verdictOf = (e) => ((S.verified || {})[e.txid] || {}).verdict;
const isSat = (e) => !!e.pat && verdictOf(e) !== '排除';
const satEvents = () => ((S.chain && S.chain.events) || []).filter(isSat);
const unackedSat = () => satEvents().filter((e) => !S.acked.includes(e.txid + ':' + e.prev));
function oldStatus() {
  if (!S.chain) return ['n', '扫描器未就绪'];
  if (unackedSat().length) return ['r', '中本聪异动'];
  const now = Date.now() / 1000;
  const n24 = (S.chain.events || []).filter((e) => e.ts >= now - 86400).length;
  if (n24) return ['y', `24h ${n24} 笔`];
  return ['g', '中本聪静默'];
}

// ---------------------------------------------------------------- header / tabs / banner
function renderHeader() {
  const [tone, text] = mainStatus(); const t = TONE[tone];
  $('statusPill').style.cssText = `background:${t[1]};border:1px solid ${t[2]}`;
  $('statusPill').innerHTML = `<span class="dot" style="background:${t[0]}"></span><span style="color:${t[0]}">${esc(text)}</span>`;
  $('soundDot').style.background = S.set.sound ? '#3fb950' : '#484f58';
  const age = S.web ? (Date.now() / 1000 - S.web.ts) / 60 : 0;
  const upd = S.web ? '数据 ' + jst(S.web.ts) + ' JST' + (age > 20 ? `（已 ${Math.round(age)} 分钟未更新，定时触发可能中断）` : '') : '读取中…';
  $('refreshInfo').style.color = age > 20 ? '#ff7b72' : '';
  const left = Math.max(0, Math.round((S.nextPoll - Date.now()) / 1000));
  $('refreshInfo').textContent = upd + (S.set.auto ? ` · ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} 后刷新` : ' · 自动刷新已关') + (S.errs.length ? ' · ⚠ ' + S.errs.join(',') : '');
}
function renderTabs() {
  const tabs = [['main', '看盘', mainStatus()], ['usdt', 'USDT 危机', usdtStatus()], ['old', '中本聪 / 远古钱包', oldStatus()], ['whale', '大户跟单', ['b', '模拟中']]];
  $('tabs').innerHTML = tabs.map(([id, label, [tone, st]]) =>
    `<button type="button" class="tab ${S.tab === id ? 'on' : ''} ${tone === 'r' ? 'red' : ''}" data-tab="${id}"><span>${label}</span>${chip(tone, st)}</button>`).join('');
  ['main', 'usdt', 'old', 'whale'].forEach((id) => { $('view-' + id).hidden = S.tab !== id; });
  const ua = unackedSat();
  $('satBanner').innerHTML = ua.length ? (() => {
    const e = ua[ua.length - 1];
    return `<div class="banner"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#ff7b72" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l10 18H2z"></path><path d="M12 10v4M12 18h.01"></path></svg>
      <strong>中本聪钱包异动</strong><span>区块 #${num(e.h)} 花费了区块 #${num(e.ph)} 的 ${num(e.btc, 2)} BTC 挖矿奖励（共 ${ua.length} 笔未确认）${(() => { const v = (S.verified || {})[e.txid]; return v ? ` · AI 核实：${v.verdict}${v.verdict === '待定' ? '（每小时复查）' : ''}` : ' · AI 核实中'; })()}</span>
      <span class="grow"></span><button type="button" class="btn" data-go="old">查看详情</button><button type="button" class="btn" data-ack="1">已知晓</button></div>`;
  })() : '';
}

// ---------------------------------------------------------------- main view
function renderPrice() {
  const w = S.web; if (!w) return;
  $('price').textContent = '$' + num(live.price && Date.now() / 1000 - live.ts < 120 ? live.price : w.price, 2);
  $('ch24').textContent = sgn(w.ch24h) + ' 24h';
  $('ch24').style.color = (w.ch24h || 0) >= 0 ? '#3fb950' : '#f85149';
  const zc = { A: ['#0f1d33', '#79c0ff'], B: ['#1d1630', '#d2a8ff'], C: ['#2a1a10', '#ffa657'] };
  $('zoneDist').innerHTML = ['A', 'B', 'C'].map((z) => {
    const [lo, hi] = w.zones[z]; const inz = w.price >= lo && w.price <= hi;
    return `<div class="zd" style="background:${zc[z][0]}"><div class="k" style="color:${zc[z][1]}">${inz ? '已在 ' + z + ' 区' : '距 ' + z + ' 区'}</div><div class="v mono">${inz ? num(lo) + '–' + num(hi) : sgn(pct(w.price, hi))}</div></div>`;
  }).join('');
  const f = w.flows; const rows = [
    ['资金费率 (Deribit 8h)', f.frd == null ? '—' : sgn(f.frd * 100, 4), f.frd == null ? '' : f.frd < 0 ? '#f85149' : '#3fb950'],
    ['未平仓量 24h (Deribit)', sgn(f.oi24h), (f.oi24h || 0) < 0 ? '#f85149' : '#e6edf3'],
    ['DVOL', f.dvol == null ? '—' : num(f.dvol, 1) + (f.dvol24h != null ? `（24h ${sgn(f.dvol - f.dvol24h, 1, '')}）` : ''), f.dvol >= 80 ? '#f2cc60' : '#e6edf3'],
    ['恐慌与贪婪', f.fg == null ? '—' : f.fg + ' ' + ({ 'Extreme Fear': '极度恐慌', Fear: '恐慌', Neutral: '中性', Greed: '贪婪', 'Extreme Greed': '极度贪婪' }[f.fg_label] || f.fg_label || '') + (f.cmc_fg != null ? ` · CMC ${f.cmc_fg}` : ''), f.fg <= 25 ? '#f85149' : '#e6edf3'],
    ['USDT 价格', f.usdt_px == null ? '—' : '$' + Number(f.usdt_px).toFixed(4), f.usdt_px < 0.999 ? '#f2cc60' : '#e6edf3'],
    ['Coinbase 溢价（参考）', sgn(f.cbp, 3), '#8b949e'],
  ];
  $('flows').innerHTML = rows.map(([n, v, c]) => `<div class="flow"><span class="n">${n}</span><span class="v mono" style="color:${c}">${esc(v)}</span></div>`).join('');
  const ev = (w.events24h || []).slice().reverse();
  $('events').innerHTML = ev.length ? ev.slice(0, 12).map((e) => {
    const v = eventVerdict(e);
    const c = v && v.verdict === '排除' ? '#6e7681' : e.c === '🔴' ? '#f85149' : e.c === '🟡' ? '#e3a63a' : '#6e7681';
    const vt = v ? { '排除': ['已排除', 'g'], '待定': ['核实待定', 'y'], '属实': ['核实属实', 'r'] }[v.verdict] : null;
    const vtag = vt ? ` ${chip(vt[1], 'AI ' + vt[0])}` : (e.c === '🔴' && e.issue ? ` ${chip('n', 'AI 核实中…')}` : '');
    const note = v && v.note ? `<div class="small muted" style="margin-top:2px">${esc(v.note)}</div>` : '';
    return `<div class="ev"><span class="t mono">${jst(e.ts)}</span><span class="dot" style="background:${c};margin-top:6px"></span><span${v && v.verdict === '排除' ? ' style="color:#8b949e"' : ''}>${esc(e.text)}${vtag}${note}</span></div>`;
  }).join('') : '<div class="small muted">24 小时内没有触发提醒。</div>';
}
const REGIMES = {
  down: { label: '单边下跌', title: '止跌信号', hint: '看跌势是否衰竭', icon: 'M4 6l7 7 4-4 5 5M20 9v5h-5', tone: 'r' },
  up: { label: '单边上涨', title: '止涨信号', hint: '看涨势是否见顶', icon: 'M4 18l7-7 4 4 5-5M20 15v-5h-5', tone: 'g' },
  range: { label: '区间盘整', title: '突破信号', hint: '看往哪边突破', icon: 'M4 12h16M8 8l-4 4 4 4M16 8l4 4-4 4', tone: 'y' },
};
// verify result for an event: by issue number, by txid, or (older events) by matching the chain record
function eventVerdict(e) {
  const V = S.verified || {};
  if (e.issue && V['#' + e.issue]) return V['#' + e.issue];
  if (e.tx && V[e.tx]) return V[e.tx];
  if (e.code === 'W') {
    const m = ((S.chain && S.chain.events) || []).find((c) => e.text.includes('#' + num(c.ph)) && e.text.includes('#' + num(c.h)));
    if (m && V[m.txid]) return V[m.txid];
  }
  return null;
}
function renderWhales() {
  const ws = (S.web && S.web.whales) || [];
  const price = live.price || (S.web && S.web.price);
  const compact = (w) => {
    const p = w.btc, short = esc(w.addr.slice(0, 6) + '…' + w.addr.slice(-4));
    const link = `<a class="small" href="https://hyperbot.network/trader/${esc(w.addr)}" target="_blank" rel="noopener noreferrer">${short} ↗</a>`;
    if (!p) return `<div class="flow"><span class="n">${esc(w.label)}</span><span class="small muted">无 BTC 仓位</span>${link}</div>`;
    const long = p.szi > 0;
    return `<div class="flow"><span class="n">${esc(w.label)}</span><span class="chip" style="background:${long ? '#12261a' : '#2d1517'};color:${long ? '#56d364' : '#ff7b72'}">${long ? '多' : '空'} ${p.lev || '?'}x</span><span class="v mono">${num(Math.abs(p.szi), 1)}</span><span class="small muted mono">@${num(p.entry)}</span>${link}</div>`;
  };
  const rest = ws.slice(5);
  const restHtml = rest.length ? `<div style="border-top:1px solid var(--line2)"></div>
    <button type="button" class="more" id="whaleMore" style="min-height:36px">${S.whaleAll ? '收起' : `展开其余 ${rest.length} 个大户`}</button>
    ${S.whaleAll ? rest.map(compact).join('') : ''}` : '';
  $('whales').innerHTML = ws.length ? ws.slice(0, 5).map((w) => {
    const p = w.btc;
    const head = `<div style="display:flex;align-items:center;gap:8px"><b style="font-size:13px">${esc(w.label)}</b><a class="small" href="https://hyperbot.network/trader/${esc(w.addr)}" target="_blank" rel="noopener noreferrer">${esc(w.addr.slice(0, 6) + '…' + w.addr.slice(-4))} ↗</a></div>`;
    if (!p) return `<div>${head}<div class="small muted" style="margin-top:4px">目前没有 BTC 持仓${w.others ? `（另有 ${w.others} 个其他币种仓位）` : ''}</div></div>`;
    const long = p.szi > 0, col = long ? '#56d364' : '#ff7b72';
    const dist = p.liq && price ? pct(p.liq, price) : null;
    return `<div style="display:flex;flex-direction:column;gap:6px">${head}
      <div style="display:flex;align-items:baseline;gap:8px"><span class="chip" style="background:${long ? '#12261a' : '#2d1517'};color:${col}">${long ? '做多' : '做空'} ${p.lev || '?'}x</span><span class="mono" style="font-size:18px;font-weight:700">${num(Math.abs(p.szi), 2)} BTC</span><span class="small muted mono">≈ $${num(p.value)}</span></div>
      <div class="grid3">
        <div class="zd" style="background:#161b22"><div class="k muted">入场价</div><div class="v mono" style="font-size:14px">${num(p.entry)}</div></div>
        <div class="zd" style="background:#161b22"><div class="k muted">爆仓价</div><div class="v mono" style="font-size:14px;color:#f2cc60">${p.liq ? num(p.liq) : '—'}</div></div>
        <div class="zd" style="background:#161b22"><div class="k muted">浮动盈亏</div><div class="v mono" style="font-size:14px;color:${p.upnl >= 0 ? '#56d364' : '#ff7b72'}">${p.upnl >= 0 ? '+' : ''}${num(p.upnl)}</div></div>
      </div>
      <div class="small muted">${dist != null ? `爆仓价距现价 ${sgn(dist)}` : ''} · 账户 $${num(w.acct)}</div></div>`;
  }).join('<div style="border-top:1px solid var(--line2)"></div>') + restHtml : '<div class="small muted">还没有数据（下一次采集后出现）。</div>';
  const mb = $('whaleMore');
  if (mb) mb.onclick = () => { S.whaleAll = !S.whaleAll; renderWhales(); };
}
function renderUsg() {
  const us = (S.web && S.web.usg) || [];
  const total = us.reduce((a, x) => a + x.btc, 0);
  const evs = ((S.web && S.web.events24h) || []).filter((e) => e.code === 'G');
  const outflow = evs.some((e) => e.c === '🔴');
  $('usgChip').innerHTML = us.length ? chip(outflow ? 'r' : 'g', outflow ? '24h 有转出' : '24h 无转出') : '';
  $('usg').innerHTML = us.length ? `<div style="display:flex;align-items:baseline;gap:8px;margin-bottom:6px"><span class="mono" style="font-size:20px;font-weight:700">${num(total)} BTC</span><span class="small muted">${us.length} 个已知没收地址</span></div>`
    + us.map((a) => `<div class="flow"><span class="n">${esc(a.label)}</span><span class="v mono">${num(a.btc)}</span><a class="small" href="https://mempool.space/address/${esc(a.addr)}" target="_blank" rel="noopener noreferrer">↗</a></div>`).join('')
    + `<div class="small muted" style="margin-top:6px">地址来自 Arkham 等公开标注，并非全部政府持仓（总持有量估计约 32 万 BTC）。任何一个地址转出都会发 🔴 提醒。</div>`
    : '<div class="small muted">还没有数据（下一次采集后出现）。</div>';
}
function renderSignals() {
  const sig = (S.feed && S.feed.signals) || [];
  const rg = REGIMES[S.feed && S.feed.regime] || null;
  const ok = sig.filter((s) => s.ok).length;
  $('sigTitle').textContent = rg ? rg.title : '趋势信号';
  $('sigCount').textContent = sig.length ? `${ok} / ${sig.length}` : '— / 6';
  $('sigCount').style.color = ok >= 3 ? '#3fb950' : ok ? '#f2cc60' : '#f85149';
  if (rg) {
    const t = TONE[rg.tone];
    $('regime').innerHTML = `<span class="small muted">当前趋势</span><span class="chip" style="background:${t[1]};color:${t[0]};font-weight:700"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${rg.icon}"></path></svg>${rg.label}</span><span class="small muted">${rg.hint}</span>`;
  } else {
    $('regime').innerHTML = '<span class="small muted">等待 AI 判断趋势</span>';
  }
  const rgRange = S.feed && S.feed.regime === 'range' && S.feed.range;
  $('rangeBox').hidden = !rgRange;
  $('rangeBox').innerHTML = rgRange ? `<div class="rb" style="background:#12261a"><div class="k" style="color:#56d364">区间上沿 · 向上突破</div><div class="v mono">${num(S.feed.range.hi)}</div></div><div class="rb" style="background:#2d1517"><div class="k" style="color:#ff7b72">区间下沿 · 向下跌破</div><div class="v mono">${num(S.feed.range.lo)}</div></div>` : '';
  $('signals').innerHTML = sig.length ? sig.map((s) => `<div class="sig"><span class="c ${s.ok ? 'ok' : ''}">${s.ok ? '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#3fb950" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="M5 12l5 5 9-10"></path></svg>' : ''}</span><span style="flex:1 1 auto;color:#c9d1d9">${esc(s.n)}</span><span class="mono small muted">${esc(s.v)}</span></div>`).join('')
    : '<div class="small muted">等待第一份带结构化卡片的 AI 分析。</div>';
  const r = S.feed && S.feed.reports && S.feed.reports[0];
  const nx = r && (r.cells || []).find((c) => c.k === '下一节点');
  $('nextNode').textContent = nx ? `下一节点：${nx.v}${nx.sub ? ' · ' + nx.sub : ''}` : '';
  $('nextNode').hidden = !nx;
}
function oldItems() {
  const evs = (S.chain && S.chain.events) || [];
  return evs.map((e) => {
    const sat = isSat(e); const v = (S.verified || {})[e.txid];
    return { ts: e.ts, t: jst(e.ts, true), lv: sat ? '高' : '中', tag: sat ? (v && v.verdict === '待定' ? '疑似中本聪 · AI 待定，每小时复查' : v && v.verdict === '属实' ? '疑似中本聪 · AI 核实属实' : '疑似中本聪 · AI 核实中') : v && v.verdict === '排除' ? 'AI 已排除中本聪' : e.label.replace(/（.*?）/, ''),
      amt: num(e.btc, e.btc < 100 ? 2 : 0) + ' BTC', text: `区块 #${num(e.ph)}（${e.year} 年）的币于区块 #${num(e.h)} 被花费` + (v && v.note ? `。核实：${v.note}` : ''),
      src: 'mempool.space', url: 'https://mempool.space/tx/' + e.txid, url2: 'https://blockstream.info/tx/' + e.txid };
  }).concat(((S.feed && S.feed.old_news) || []).map((n) => ({ ts: n.ts, t: n.t || (n.ts ? jst(n.ts, true) : ''), lv: n.lv, tag: 'AI 新闻', amt: '', text: n.text, src: n.src, url: n.url })))
    .concat(rssItems('old').map((n) => ({ ts: n.ts, t: n.t, lv: '低', tag: '媒体', amt: '', text: n.text, en: n.en, src: n.src, url: n.url })))
    .sort((a, b) => (b.ts || 0) - (a.ts || 0));
}
function renderOldSide() {
  const all = oldItems(); const items = all.slice(0, S.oldShown);
  const [tone, st] = oldStatus();
  $('oldSideChip').innerHTML = chip(tone, st);
  $('oldSide').innerHTML = items.length ? items.map((n) => {
    const t = TONE[LV_TONE[n.lv] || 'y']; const u = safeUrl(n.url);
    return `<article class="oc"${n.lv === '高' ? ' style="border-color:#f8514966;background:#2d1517"' : ''}>
      <div class="top2"><span class="tm mono">${esc(n.t)}</span><span class="chip" style="background:${t[1]};color:${t[0]}"><span class="dot" style="background:${t[0]}"></span>${esc(n.tag)}</span></div>
      ${n.amt ? `<span class="amt mono">${esc(n.amt)}</span>` : ''}
      <span class="x"${n.en ? ` title="${esc(n.en)}" style="cursor:help"` : ''}>${esc(n.text)}</span>
      <div style="display:flex;gap:12px;flex-wrap:wrap">${u ? `<a class="small" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(n.src || '来源')} ↗</a>` : ''}${safeUrl(n.url2) ? `<a class="small" href="${esc(n.url2)}" target="_blank" rel="noopener noreferrer">备用：blockstream.info ↗</a>` : ''}</div></article>`;
  }).join('') + (all.length > S.oldShown ? `<button type="button" class="more" data-more="old">更早消息（还有 ${all.length - S.oldShown} 条）</button>` : '') : '<div class="small muted">30 天内没有远古币被花费。</div>';
}
const AV_COLORS = ['#79c0ff', '#d2a8ff', '#ffa657', '#56d364', '#f2cc60', '#ff7b72', '#a5d6ff'];
function initials(n) { const w = String(n).replace(/[^A-Za-z\u4e00-\u9fff ]/g, '').trim().split(/\s+/); return /[\u4e00-\u9fff]/.test(w[0] || '') ? w[0].slice(0, 1) : ((w[0] || '?')[0] + (w[1] ? w[1][0] : '')).toUpperCase(); }
function renderVoices() {
  const rss = ((S.web && S.web.voices) || []).map((v) => ({ ts: v.ts, who: v.who[0], tag: v.tag, more: v.who.slice(1), text: v.zh || v.title, en: v.zh ? v.title : '', src: v.src, url: v.link, ai: false }));
  const ai = ((S.feed && S.feed.voices_news) || []).map((n) => ({ ts: n.ts || 0, who: (String(n.text).split(/[:：]/)[0] || '').slice(0, 24), tag: 'AI 解读', more: [], text: n.text, src: n.src, url: n.url, ai: true, lv: n.lv }));
  const all = ai.concat(rss).sort((a, b) => b.ts - a.ts).slice(0, S.voicesShown);
  const total = ai.length + rss.length;
  $('voices').innerHTML = all.length ? all.map((v) => {
    const col = v.ai ? TONE[LV_TONE[v.lv] || 'y'][0] : AV_COLORS[Math.abs([...v.who].reduce((h, c) => h * 31 + c.charCodeAt(0), 7)) % AV_COLORS.length];
    const u = safeUrl(v.url);
    return `<article class="vc"><span class="av" style="background:${col}">${esc(v.ai ? 'AI' : initials(v.who))}</span><div class="body">
      <div class="nm"><b>${esc(v.who)}</b><span class="tg"${v.ai ? ` style="color:${col}"` : ''}>${esc(v.tag)}</span>${v.more.length ? `<span class="small muted">+ ${esc(v.more.join('、'))}</span>` : ''}</div>
      <span class="ttl"${v.en ? ` title="${esc(v.en)}" style="cursor:help"` : ''}>${esc(v.text)}</span>
      <div class="meta"><span class="mono">${v.ts ? jst(v.ts, true) : ''}</span>${u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(v.src || '来源')} ↗</a>` : ''}</div></div></article>`;
  }).join('') + (total > S.voicesShown ? `<button type="button" class="more" data-more="voices">更早（还有 ${total - S.voicesShown} 条）</button>` : '')
    : '<div class="small muted">7 天内没有抓到相关报道。</div>';
}
const CRYPTO_LV = { '无': ['g', '无新消息'], A4: ['y', 'A4 新传言'], A3: ['y', 'A3 值得知道'], A2: ['g', 'A2 利好'], A1: ['r', 'A1 紧急'] };
function renderCrypto() {
  const c = S.feed && S.feed.crypto;
  const lv = c && CRYPTO_LV[c.level];
  $('cryptoChip').innerHTML = lv ? chip(lv[0], lv[1]) : chip('n', '等待分析');
  $('cryptoSum').textContent = c ? c.summary + (c.ts ? `（${jst(c.ts, true)}）` : '') : '每小时 AI 巡检会在这里写 secp256k1 / 量子威胁的最新结论。';
  const items = mergeNews(S.feed && S.feed.crypto_news, rssItems('crypto')).slice(0, 5);
  $('cryptoNews').innerHTML = items.map((n) => {
    const t = TONE[LV_TONE[n.lv] || 'g']; const u = safeUrl(n.url);
    return `<div style="display:flex;flex-direction:column;gap:3px;padding-top:8px;border-top:1px solid var(--line2)">
      <div style="display:flex;align-items:center;gap:8px"><span class="mono small" style="font-weight:700">${esc(n.t || (n.ts ? jst(n.ts, true) : ''))}</span><span class="dot" style="background:${t[0]}"></span><span class="grow"></span>${u ? `<a class="small" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(n.src || '来源')} ↗</a>` : ''}</div>
      <span style="font-size:13px;color:#c9d1d9;line-height:1.5${n.en ? ';cursor:help' : ''}"${n.en ? ` title="${esc(n.en)}"` : ''}>${n.rss ? '<span class="small muted">[媒体] </span>' : '<span class="small" style="color:#f2cc60">[AI] </span>'}${esc(n.text)}</span></div>`;
  }).join('');
}
function cellColor(c) {
  if (/高于|距/.test(c.v)) return '#79c0ff';
  if (c.k === '下一节点') return '#f2cc60';
  return '#e6edf3';
}
function renderFeed() {
  const reps = (S.feed && S.feed.reports) || [];
  const shown = reps.slice(0, S.shown);
  const left = reps.length - shown.length;
  $('feedInfo').textContent = '自动刷新 · 每小时 :33 后拉取' + (reps[0] ? ` · 最新 ${reps[0].date} ${reps[0].time}` : '');
  const sk = S.feed && S.feed.skipped;
  const skipHtml = sk && (!reps[0] || +sk.ts > +reps[0].ts) ? `<div class="small muted" style="padding:8px 12px;border:1px dashed var(--line);border-radius:8px">${esc(sk.time)} · ${esc(sk.reason)}</div>` : '';
  $('feed').innerHTML = skipHtml + (shown.length ? shown.map((m, i) => {
    const tone = LV_TONE[m.level] || 'n';
    return `<article class="rep ${i === 0 ? 'first' : ''}" style="background:${i === 0 ? S.set.hl : '#11161d'}">
      <div class="repHead"><span class="repTime mono">${esc(m.time)}</span><span class="small muted">${esc(m.date)} JST · ${esc(m.kind)}</span>
      ${chip(tone, '重要程度 · ' + (m.level || '—'))}${m.why ? `<span class="small" style="color:${TONE[tone][0]}">${esc(m.why)}</span>` : ''}${m.ts === S.newTs ? '<span class="new">NEW</span>' : ''}
      <span class="grow"></span><span class="small muted">${esc(m.model || '')}</span></div>
      <div class="cells">${(m.cells || []).map((c) => `<div class="cell"><span class="k">${esc(c.k)}</span><span class="v" style="color:${cellColor(c)}">${esc(c.v)}</span><span class="s">${esc(c.sub)}</span></div>`).join('')}</div>
    </article>`;
  }).join('') : '<div class="small muted">还没有分析记录（下一次 :33 的 AI 巡检后出现）。</div>')
    + (reps.length ? `<button type="button" class="more" data-more="feed">${left > 0 ? `更早消息（还有 ${left} 条）` : '已到最早 · 完整报告见 data/reports'}</button>` : '');
}

// ---------------------------------------------------------------- chart
let chart = null, candleSeries = null, volSeries = null, priceLines = [], lastBars = [];
const IVS = { '15m': 900, '1H': 3600, '6H': 21600, '1D': 86400 };
function initChart() {
  if (!window.LightweightCharts) { $('chartMsg').textContent = '图表库加载失败'; return; }
  const el = $('chart');
  chart = LightweightCharts.createChart(el, {
    autoSize: true,
    layout: { background: { color: '#11161d' }, textColor: '#8b949e', fontFamily: 'JetBrains Mono, monospace' },
    grid: { vertLines: { color: '#161b22' }, horzLines: { color: '#161b22' } },
    rightPriceScale: { borderColor: '#21262d' },
    timeScale: { borderColor: '#21262d', timeVisible: true, secondsVisible: false,
      tickMarkFormatter: (t, type) => { const s = jst(t, true); return type < 3 ? s.slice(0, 5) : s.slice(6); } },
    crosshair: { mode: 0 },
    localization: { timeFormatter: (t) => jst(t, true), priceFormatter: (p) => num(p, 2) },
  });
  candleSeries = chart.addCandlestickSeries({
    upColor: '#3fb950', downColor: '#f85149', borderVisible: false, wickUpColor: '#3fb950', wickDownColor: '#f85149',
    priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    // keep the A zone in view while price is within ~30% above it, so the bands are visible
    autoscaleInfoProvider: (orig) => {
      const r = orig(); if (!r || !S.web || !S.layers.zones) return r;
      const [lo, hi] = S.web.zones.A;
      if (S.web.price < hi * 1.3) r.priceRange.minValue = Math.min(r.priceRange.minValue, lo * 0.99);
      return r;
    },
  });
  chart.priceScale('right').applyOptions({ scaleMargins: { top: 0.06, bottom: 0.2 } });
  volSeries = chart.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' }, lastValueVisible: false, priceLineVisible: false });
  chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.86, bottom: 0 } });
  setInterval(drawOverlay, 300);
}
async function loadCandles() {
  if (!chart) return;
  const g = IVS[S.set.iv] || 3600;
  let bars = null;
  try {
    const r = await fetch(`https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=${g}`);
    if (!r.ok) throw new Error(r.status);
    bars = (await r.json()).map((x) => [x[0], x[3], x[2], x[1], x[4], x[5]]);
  } catch (e) {
    if (g === 3600) { try { bars = (await getJSON('candles_1h.json')).bars; } catch (e2) { bars = null; } }
  }
  if (!bars || !bars.length) { $('chartMsg').textContent = 'K 线读取失败，稍后自动重试'; return; }
  $('chartMsg').textContent = '';
  bars.sort((a, b) => a[0] - b[0]);
  lastBars = bars;
  candleSeries.setData(bars.map((b) => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] })));
  volSeries.setData(S.layers.vol ? bars.map((b) => ({ time: b[0], value: b[5], color: b[4] >= b[1] ? '#3fb95066' : '#f8514966' })) : []);
  const lb = bars[bars.length - 1];
  live.bar = { time: lb[0], open: lb[1], high: lb[2], low: lb[3], close: lb[4], vol: lb[5] };
  applyLines();
}
function applyLines() {
  if (!candleSeries || !S.web) return;
  priceLines.forEach((l) => candleSeries.removePriceLine(l)); priceLines = [];
  const add = (price, color, title, style) => priceLines.push(candleSeries.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }));
  if (S.layers.alerts) [38500, 35000, 30000].forEach((p) => add(p, '#8b949e', '限价 ' + num(p), 1));
  if (S.layers.low && S.web.low30) add(S.web.low30.p, '#f2cc60', '30 日低点', 2);
}
function drawOverlay() {
  const ov = $('overlay');
  if (!candleSeries || !S.web || !S.layers.zones) { if (ov.innerHTML) ov.innerHTML = ''; return; }
  const zc = { A: ['rgba(56,139,253,.16)', '#79c0ff'], B: ['rgba(163,113,247,.16)', '#d2a8ff'], C: ['rgba(219,109,40,.16)', '#ffa657'] };
  const w = chart.priceScale('right').width();
  const H = ov.clientHeight;
  let html = '';
  ['A', 'B', 'C'].forEach((z) => {
    const [lo, hi] = S.web.zones[z];
    let y1 = candleSeries.priceToCoordinate(hi), y2 = candleSeries.priceToCoordinate(lo);
    if (y1 == null || y2 == null) return;
    y1 = Math.max(-2, y1); y2 = Math.min(H + 2, y2);
    if (y2 <= 0 || y1 >= H) return;
    html += `<div class="band" style="top:${y1}px;height:${Math.max(0, y2 - y1)}px;right:${w}px;background:${zc[z][0]}"><span style="color:${zc[z][1]}">${z} 区 ${num(lo)}–${num(hi)}</span></div>`;
  });
  if (ov.innerHTML !== html) ov.innerHTML = html;
}
// ---------------------------------------------------------------- live ticks (Coinbase WebSocket)
const live = { ws: null, bar: null, price: null, ts: 0, retry: 0 };
function connectLive() {
  try {
    const ws = new WebSocket('wss://ws-feed.exchange.coinbase.com');
    live.ws = ws;
    ws.onopen = () => { live.retry = 0; ws.send(JSON.stringify({ type: 'subscribe', product_ids: ['BTC-USD'], channels: ['ticker'] })); };
    ws.onmessage = (m) => {
      let d; try { d = JSON.parse(m.data); } catch (e) { return; }
      if (d.type !== 'ticker' || !d.price) return;
      onTick(parseFloat(d.price), d.time ? Date.parse(d.time) / 1000 : Date.now() / 1000, parseFloat(d.last_size || 0));
    };
    ws.onclose = () => { live.ws = null; setTimeout(connectLive, Math.min(30000, 2000 * 2 ** live.retry++)); };
    ws.onerror = () => { try { ws.close(); } catch (e) { /* ignore */ } };
  } catch (e) { setTimeout(connectLive, 30000); }
}
function onTick(price, t, size) {
  live.price = price; live.ts = t;
  if (candleSeries && live.bar) {
    const g = IVS[S.set.iv] || 3600;
    const bucket = Math.floor(t / g) * g;
    if (bucket > live.bar.time) {
      live.bar = { time: bucket, open: live.bar.close, high: price, low: price, close: price, vol: 0 };
    } else if (bucket === live.bar.time) {
      live.bar.high = Math.max(live.bar.high, price); live.bar.low = Math.min(live.bar.low, price); live.bar.close = price;
    }
    live.bar.vol += size;
    candleSeries.update({ time: live.bar.time, open: live.bar.open, high: live.bar.high, low: live.bar.low, close: price });
    if (S.layers.vol) volSeries.update({ time: live.bar.time, value: live.bar.vol, color: price >= live.bar.open ? '#3fb95066' : '#f8514966' });
  }
  const el = $('price');
  if (el && S.tab === 'main') {
    el.textContent = '$' + num(price, 2);
    const ref = S.web && S.web.price && S.web.ch24h != null ? S.web.price / (1 + S.web.ch24h / 100) : null;
    if (ref) { const ch = pct(price, ref); $('ch24').textContent = sgn(ch) + ' 24h'; $('ch24').style.color = ch >= 0 ? '#3fb950' : '#f85149'; }
  }
  const ld = $('liveDot');
  if (ld) { ld.style.background = '#3fb950'; ld.title = '实时 · ' + jst(t); }
}
function renderChartBar() {
  $('ivBtns').innerHTML = Object.keys(IVS).map((k) => `<button type="button" class="${S.set.iv === k ? 'on' : ''}" data-iv="${k}">${k}</button>`).join('');
  const L = [['zones', '区间带'], ['alerts', '限价线'], ['low', '30 日低点'], ['vol', '成交量']];
  $('layerBtns').innerHTML = L.map(([k, n]) => `<button type="button" class="${S.layers[k] ? 'on' : ''}" data-layer="${k}">${n}</button>`).join('');
}

// ---------------------------------------------------------------- USDT view
function renderUsdt() {
  const f = S.web && S.web.flows; if (!f) return;
  const [tone, text] = usdtStatus(); const t = TONE[tone];
  const desc = f.usdt_px == null ? '没有数据' : `USDT $${Number(f.usdt_px).toFixed(4)}；24h 流通量 ${sgn(f.usdt_d1, 2)}，7d ${sgn(f.usdt_d7, 2)}。`;
  $('usdtHero').style.cssText = `background:${t[1]};border-color:${t[2]}`;
  $('usdtHero').innerHTML = `<span class="dot" style="width:10px;height:10px;background:${t[0]}"></span><span class="h" style="color:${t[0]}">${esc(text)}</span><span style="color:#c9d1d9;font-size:13px">${esc(desc)}</span><span class="grow"></span><span class="mono small muted">更新 ${S.web ? jst(S.web.ts) : '—'} JST</span>`;
  const K = (k, v, s, c) => `<div class="kc"><span class="k">${k}</span><span class="v mono" style="color:${c || '#e6edf3'}">${esc(v)}</span><span class="s">${esc(s)}</span></div>`;
  $('usdtCards').innerHTML = [
    K('USDT 价格', f.usdt_px == null ? '—' : Number(f.usdt_px).toFixed(4), '0.999 黄线 · 0.995 红线', f.usdt_px < 0.995 ? '#ff7b72' : f.usdt_px < 0.999 ? '#f2cc60' : '#56d364'),
    K('流通量 24h', sgn(f.usdt_d1, 2), f.usdt_d1_abs == null ? 'DefiLlama' : `${f.usdt_d1_abs >= 0 ? '+' : ''}${num(f.usdt_d1_abs / 1e8, 1)} 亿美元`, (f.usdt_d1 || 0) <= -1.2 ? '#ff7b72' : '#e6edf3'),
    K('流通量 7d', sgn(f.usdt_d7, 2), 'DefiLlama'),
    K('流通市值', f.usdt_mc == null ? '—' : num(f.usdt_mc / 1e9, 1) + 'B', '美元'),
    K('AI 风险判断', (S.feed && S.feed.usdt_level) || '—', '每小时分析给出', TONE[LV_TONE[(S.feed && S.feed.usdt_level)] || 'n'][0]),
  ].join('');
  // mini chart
  const hist = (S.web.usdt_hist || []).filter((x) => x[1]);
  const box = $('usdtChart');
  if (hist.length < 2) { box.innerHTML = '<div class="small muted">数据积累中…</div>'; } else {
    // zoom to the data (always keeping the 0.999 line); the 0.995 line shows only when the price gets near it
    const lo = Math.min(0.9975, ...hist.map((x) => x[1])) - 0.0004, hi = Math.max(1.0003, ...hist.map((x) => x[1])) + 0.0002;
    const show995 = lo <= 0.995;
    const t0 = hist[0][0], t1 = hist[hist.length - 1][0];
    const X = (t) => ((t - t0) / Math.max(1, t1 - t0)) * 1000, Y = (v) => ((hi - v) / (hi - lo)) * 220;
    const pts = hist.map((x) => `${X(x[0]).toFixed(1)},${Y(x[1]).toFixed(1)}`).join(' ');
    box.innerHTML = `<svg viewBox="0 0 1000 220" preserveAspectRatio="none" width="100%" height="100%" role="img" aria-label="USDT 7 天价格">
      <rect x="0" y="${Y(0.999)}" width="1000" height="${Math.max(0, Math.min(220, Y(0.995)) - Y(0.999))}" fill="rgba(227,166,58,.08)"></rect>
      ${show995 ? `<rect x="0" y="${Y(0.995)}" width="1000" height="${220 - Y(0.995)}" fill="rgba(248,81,73,.07)"></rect>` : ''}
      <line x1="0" x2="1000" y1="${Y(0.999)}" y2="${Y(0.999)}" stroke="#e3a63a" stroke-dasharray="6 6" vector-effect="non-scaling-stroke"></line>
      ${show995 ? `<line x1="0" x2="1000" y1="${Y(0.995)}" y2="${Y(0.995)}" stroke="#f85149" stroke-dasharray="6 6" vector-effect="non-scaling-stroke"></line>` : ''}
      <polyline fill="none" stroke="#e6edf3" stroke-width="2" vector-effect="non-scaling-stroke" points="${pts}"></polyline></svg>
      <span class="small" style="position:absolute;right:6px;top:${Y(0.999) - 16}px;color:#f2cc60">0.999</span>
      ${show995 ? `<span class="small" style="position:absolute;right:6px;top:${Y(0.995) - 16}px;color:#ff7b72">0.995</span>` : '<span class="small" style="position:absolute;right:6px;bottom:4px;color:#ff7b72">0.995 红线在图表下方</span>'}
      <span class="small mono" style="position:absolute;left:6px;top:2px;color:#6e7681">${hi.toFixed(4)}</span><span class="small mono" style="position:absolute;left:6px;bottom:4px;color:#6e7681">${lo.toFixed(4)}</span>
      <div class="vline" hidden></div><div class="hdot" hidden></div><div class="tip" hidden></div>`;
    box._hover = { hist, X, Y };
    if (!box._bound) {
      box._bound = true;
      const move = (ev) => {
        const h = box._hover; if (!h) return;
        const r = box.getBoundingClientRect();
        const fx = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)) * 1000;
        let best = h.hist[0];
        for (const p of h.hist) if (Math.abs(h.X(p[0]) - fx) < Math.abs(h.X(best[0]) - fx)) best = p;
        const px = (h.X(best[0]) / 1000) * r.width, py = (h.Y(best[1]) / 220) * r.height;
        const vl = box.querySelector('.vline'), dt = box.querySelector('.hdot'), tp = box.querySelector('.tip');
        vl.hidden = dt.hidden = tp.hidden = false;
        vl.style.left = px + 'px'; dt.style.left = px + 'px'; dt.style.top = py + 'px';
        const c = best[1] < 0.995 ? '#ff7b72' : best[1] < 0.999 ? '#f2cc60' : '#56d364';
        tp.innerHTML = `<div class="mono" style="font-size:14px;font-weight:700;color:${c}">$${best[1].toFixed(4)}</div><div class="muted">${jst(best[0], true)} JST</div>`;
        const tw = tp.offsetWidth;
        tp.style.left = (px + 12 + tw > r.width ? px - 12 - tw : px + 12) + 'px';
        tp.style.top = Math.max(0, Math.min(r.height - 44, py - 22)) + 'px';
      };
      const hide = () => box.querySelectorAll('.vline,.hdot,.tip').forEach((e) => { e.hidden = true; });
      box.addEventListener('pointermove', move);
      box.addEventListener('pointerleave', hide);
    }
  }
  const news = mergeNews(S.feed && S.feed.usdt_news, rssItems('usdt'));
  $('usdtNews').innerHTML = newsHtml(news.slice(0, S.usdtShown), '7 天内没有 USDT / 稳定币相关报道。')
    + (news.length > S.usdtShown ? `<button type="button" class="more" data-more="usdt">更早消息（还有 ${news.length - S.usdtShown} 条）</button>` : '');
}
// RSS headlines collected every 5 minutes (Chinese translation, English original on hover)
function rssItems(topic) {
  return (((S.web && S.web.news) || {})[topic] || []).map((n) => ({ ts: n.ts, t: jst(n.ts, true), lv: '低', text: n.zh || n.title, en: n.zh ? n.title : '', src: n.src, url: n.link, rss: true }));
}
function mergeNews(ai, rss) {
  return (ai || []).map((n) => Object.assign({ ai: true }, n)).concat(rss).sort((a, b) => (b.ts || 0) - (a.ts || 0));
}
function newsHtml(items, empty) {
  if (!items.length) return `<div class="small muted">${empty}</div>`;
  return items.map((n) => {
    const tone = LV_TONE[n.lv] || 'g'; const u = safeUrl(n.url);
    const badge = n.rss ? '<span class="chip" style="background:#161b22;color:#8b949e">媒体</span>' : chip(tone, 'AI · ' + (n.lv || '低'));
    return `<article class="news"><span class="t mono">${esc(n.t || (n.ts ? jst(n.ts, true) : ''))}</span>${badge}<span class="x"${n.en ? ` title="${esc(n.en)}" style="cursor:help"` : ''}>${esc(n.text)}</span>${u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(n.src || '来源')} ↗</a>` : ''}</article>`;
  }).join('');
}

// ---------------------------------------------------------------- old wallets view
function renderOld() {
  const c = S.chain;
  const now = Date.now() / 1000;
  $('scanInfo').innerHTML = c
    ? `<span class="dot" style="background:${now - (c.updated || 0) < 1800 ? '#3fb950' : '#e3a63a'}"></span><span>区块扫描器</span><span class="mono" style="color:#c9d1d9">已扫描至 #${num(c.height)} · ${jst(c.updated || 0, true)} JST</span><span>方法：解析每个新区块，识别 P2PK 花费</span>${(c.gaps || []).length ? `<span style="color:#f2cc60">有 ${c.gaps.length} 段区块因落后被跳过</span>` : ''}`
    : '<span class="dot" style="background:#8b949e"></span><span>扫描器还没有数据（第一次 collect 运行后出现）</span>';
  const evs = (c && c.events) || [];
  const nonSat = evs.filter((e) => !isSat(e));
  const e24 = nonSat.filter((e) => e.ts >= now - 86400);
  const btc24 = e24.reduce((a, e) => a + e.btc, 0), btc30 = nonSat.reduce((a, e) => a + e.btc, 0);
  const big = nonSat.reduce((m, e) => (!m || e.btc > m.btc ? e : m), null);
  const [tone, st] = e24.length ? ['y', `24h ${e24.length} 笔`] : ['g', '24h 无异动'];
  $('oldChip').innerHTML = chip(tone, st);
  const K = (k, v, s, col) => `<div class="kc"><span class="k">${k}</span><span class="v mono" style="color:${col || '#e6edf3'}">${esc(v)}</span><span class="s">${esc(s)}</span></div>`;
  $('oldCards').innerHTML = [
    K('24h 花费笔数', e24.length + ' 笔', 'P2PK 花费', e24.length ? '#f2cc60' : '#56d364'),
    K('24h 苏醒量', num(btc24, 1) + ' BTC', '远古币被移动总量'),
    K('30 天苏醒量', num(btc30, 1) + ' BTC', nonSat.length + ' 笔'),
    K('最大单笔 30d', big ? num(big.btc, 1) + ' BTC' : '—', big ? `${big.year} 年币 · ${jst(big.ts, true)}` : '—', big ? '#f2cc60' : '#e6edf3'),
  ].join('');
  // 24h block bars
  const tip = c ? c.height : 0; const bars = [];
  const maxB = Math.max(50, ...nonSat.map((e) => e.btc));
  for (let h = tip - 143; h <= tip; h++) {
    const hit = evs.filter((e) => e.h === h);
    const sum = hit.reduce((a, e) => a + e.btc, 0);
    const red = hit.some(isSat);
    bars.push(`<span title="#${h}${sum ? ' · ' + num(sum, 2) + ' BTC' : ''}" style="height:${sum ? Math.max(12, Math.min(100, (sum / maxB) * 100)) + '%' : '3px'};background:${sum ? (red ? '#f85149' : '#f2cc60') : '#21262d'}"></span>`);
  }
  $('blockBars').innerHTML = c ? bars.join('') : '';
  // Satoshi
  const sat = satEvents(); const ua = unackedSat();
  const sTone = ua.length ? 'r' : sat.length ? 'y' : 'g';
  $('satChip').innerHTML = chip(sTone, ua.length ? '红色 · 有地址被花费' : sat.length ? '已知晓的异动' : '绿色 · 静默');
  $('satCard').style.borderColor = ua.length ? '#f85149' : '';
  const moved = new Set(sat.map((e) => e.prev)).size;
  $('satMoved').innerHTML = `<span style="color:${TONE[sTone][0]}">${moved}</span><span style="font-size:18px;color:#6e7681"> / 22,000</span>`;
  $('satLeft').textContent = num(1096354 - sat.reduce((a, e) => a + e.btc, 0), 0) + ' BTC';
  const hitCells = new Set(sat.map((e) => Math.min(439, Math.floor((e.ph / SAT_MAX_H) * 440))));
  $('satGrid').innerHTML = Array.from({ length: 440 }, (_, i) => `<span class="${hitCells.has(i) ? 'hit' : ''}"></span>`).join('');
  $('satAlerts').innerHTML = sat.slice().reverse().map((e) => `<div class="alertBox"><span>${jst(e.ts, true)} JST 区块 #${num(e.h)}：区块 #${num(e.ph)} 的挖矿奖励 ${num(e.btc, 2)} BTC 被花费。可能是本人、私钥泄露或密钥被破解，需结合新闻判断。</span><a href="https://mempool.space/tx/${esc(e.txid)}" target="_blank" rel="noopener noreferrer" style="color:#ffa198">查看交易 ↗</a><a href="https://blockstream.info/tx/${esc(e.txid)}" target="_blank" rel="noopener noreferrer" style="color:#ffa198">备用链接 ↗</a></div>`).join('');
}

// ---------------------------------------------------------------- settings
function renderSettings() {
  const tg = (k, l, h) => `<div class="srow"><div class="l"><span>${l}</span><span class="h">${h}</span></div><button type="button" class="tg ${S.set[k] ? 'on' : ''}" data-tg="${k}" aria-label="${l}"><span></span></button></div>`;
  const sg = (k, l, h, vals) => `<div class="srow"><div class="l"><span>${l}</span><span class="h">${h}</span></div><div class="seg" style="background:#0d1117;padding:2px;border-radius:8px">${vals.map((v) => `<button type="button" class="${S.set[k] === v ? 'on' : ''}" data-sg="${k}" data-v="${v}">${v}</button>`).join('')}</div></div>`;
  const soon = (l, h) => `<div class="srow soon"><div class="l"><span>${l}</span><span class="h">${h}</span></div><span class="soonTag">预留</span></div>`;
  const sw = [['默认', '#141a22'], ['蓝', '#0f1d33'], ['紫', '#1d1630'], ['琥珀', '#2a2112']];
  $('settingsBody').innerHTML = `
    <div class="grp"><span class="gt">提醒</span>${tg('sound', '声音提醒', '新消息到达时播放提示音')}${tg('notify', '浏览器通知', '页面在后台也弹出系统通知')}${tg('yellow', '🟡 事件也响铃', '默认与邮件一致：只有 🔴 即时提醒、AI 行动报告、每日简报会响铃')}</div>
    <div class="grp"><span class="gt">消息流</span>
      <div class="srow"><div class="l"><span>最新消息背景</span><span class="h">顶部那条的高亮色</span></div><div style="display:flex;gap:6px">${sw.map(([n, c]) => `<button type="button" class="sw ${S.set.hl === c ? 'on' : ''}" style="background:${c}" data-hl="${c}" aria-label="${n}"></button>`).join('')}</div></div>
      ${sg('pageSize', '默认显示条数', '其余收进「更早消息」', [3, 5, 10])}${tg('auto', '自动刷新', '每分钟检查一次新数据')}</div>
    <div class="grp"><span class="gt">图表</span>${sg('iv', '默认周期', '图表打开时的周期', Object.keys(IVS))}</div>
    <div class="grp"><span class="gt">预留</span>${soon('自定义价格提醒线', '在图上画线并接入提醒')}${soon('浅色主题', '')}${soon('多币种 / ETH', '')}${soon('提醒静音时段', '例如 01:00–07:00 不响铃')}</div>`;
}
function saveSettings() { store.set('settings', S.set); renderSettings(); renderAll(); }


// ---------------------------------------------------------------- whale copy-trading (paper)
const W_TYPE = { '方向性': 'g', '疑似对冲': 'y', '样本不足': 'n' };
const W_ACT = (a) => (a.startsWith('开多') || a === '反手多' ? 'g' : a.startsWith('开空') || a === '反手空' ? 'r' : a === '加仓' ? 'y' : a === '止损' ? 'r' : 'n');
const W_RES = { '跟入': 'b', '持仓中': 'b', '盈利': 'g', '亏损': 'r', '未跟': 'n' };
const tag = (tone, text, title) => { const t = TONE[tone]; return `<span class="tag" style="background:${t[1]};color:${t[0]}"${title ? ` title="${esc(title)}"` : ''}>${esc(text)}</span>`; };
const usd = (x) => (x == null ? '—' : (x < 0 ? '-' : '+') + '$' + (Math.abs(x) >= 1e6 ? (Math.abs(x) / 1e6).toFixed(2) + 'M' : Math.abs(x) >= 1e3 ? (Math.abs(x) / 1e3).toFixed(1) + 'K' : Math.abs(x).toFixed(0)));
function wDays(p) { return p && p.start_ts ? Math.max(1, Math.ceil((Date.now() / 1000 - p.start_ts) / 86400)) : 0; }
function renderWhaleTab() {
  const D = S.whales;
  if (!D) { $('wHero').innerHTML = '<span class="small muted">还没有数据（下一次采集后出现，统计每 5 分钟补 2 个大户，约 50 分钟补齐）。</span>'; return; }
  const P = D.paper || {}, R = D.rules || {}, rows = D.stats || [];
  const days = wDays(P);
  $('wHero').style.cssText = 'background:#0f1d33;border-color:#1f6feb55';
  $('wHero').innerHTML = `<span class="dot" style="background:#388bfd;width:10px;height:10px"></span><span class="h" style="color:#79c0ff">模拟中 · 不动真钱</span>
    <span class="small" style="color:var(--tx2)">观察期第 ${days} / 30 天（${jst(P.start_ts, true)} 起，起点 ${num(P.start_px)}）。先统计大户战绩，再用纸面账户按我们看到的价格跟单。</span><span class="grow"></span><span class="small muted">更新 ${jst(D.updated)}</span>`;
  const elig = rows.filter((r) => r.eligible).length, ready = rows.filter((r) => r.type).length;
  const kc = (k, v, sub, color) => `<div class="kc"><span class="k">${k}</span><span class="v mono" style="color:${color || 'var(--tx)'}">${v}</span><span class="s">${sub}</span></div>`;
  const col = (x) => (x == null ? 'var(--tx)' : x >= 0 ? '#56d364' : '#ff7b72');
  $('wCards').innerHTML = kc('跟踪大户', `${rows.length} 个`, `已统计 ${ready} · 符合跟单条件 ${elig}`)
    + kc('纸面账户', '$' + num(P.equity), `起始 $${num(R.capital)} · 1x 不加杠杆`)
    + kc('跟单收益', sgn(P.ret, 2), '已扣滑点和手续费', col(P.ret))
    + kc('同期持有 BTC', sgn(P.hold_ret, 2), '起点买入不动', col(P.hold_ret))
    + kc('最大回撤', sgn(P.dd, 2), '纸面账户', P.dd <= -5 ? '#ff7b72' : '#f2cc60')
    + kc('模拟成交', `${P.n_trades || 0} 笔`, `胜 ${P.wins || 0} · 负 ${P.losses || 0} · 持仓中 ${(P.open || []).length}`);
  $('wFilter').innerHTML = ['全部', '方向性', '对冲 / 样本不足'].map((l) => `<button type="button" data-wf="${l}" class="${S.wf === l ? 'on' : ''}">${l}</button>`).join('');
  const show = rows.filter((r) => S.wf === '全部' || (S.wf === '方向性' ? r.type === '方向性' : r.type && r.type !== '方向性'));
  const head = '<div class="wRow head"><span>大户</span><span>当前 BTC 仓位</span><span>30 天已实现盈亏</span><span>胜率（平仓次数）</span><span>盈亏比</span><span>平均持仓</span><span>杠杆</span><span>类型</span><span>纸面跟单</span><span>是否跟</span></div>';
  $('wTable').innerHTML = head + (show.length ? show.map((r) => {
    const p = r.pos, long = p && p.szi > 0;
    const posH = p ? `${tag(long ? 'g' : 'r', long ? '多' : '空')} <span class="mono">${num(Math.abs(p.szi), 1)}</span> <span class="small muted mono">@${num(p.entry)}</span>` : '<span class="small muted">无仓位</span>';
    const hold = r.hold_h == null ? '—' : r.hold_h >= 48 ? (r.hold_h / 24).toFixed(1) + ' 天' : r.hold_h.toFixed(1) + ' 小时';
    const pending = !r.type;
    const follow = r.following ? tag('g', '跟单中') : r.eligible ? tag('b', '可跟 · 等信号') : pending ? tag('n', '统计中') : tag('n', '不跟', r.why_not);
    return `<div class="wRow ${r.type && r.type !== '方向性' ? 'dim' : ''}">
      <span style="display:flex;flex-direction:column;gap:2px;min-width:0"><b style="font-size:13px">${esc(r.label)}</b><a class="small mono" href="https://hyperbot.network/trader/${esc(r.addr)}" target="_blank" rel="noopener noreferrer">${esc(r.addr.slice(0, 6) + '…' + r.addr.slice(-4))} ↗</a></span>
      <span>${posH}</span>
      <span class="mono" style="color:${col(r.pnl30)};font-weight:600">${pending ? '…' : usd(r.pnl30)}</span>
      <span class="mono" title="${r.days != null ? '统计期约 ' + (r.days >= 1 ? Math.round(r.days) + ' 天' : Math.round(r.days * 24) + ' 小时') : ''}">${r.win == null ? '—' : r.win + '%'}（${r.n == null ? '…' : r.n}）${r.days != null && r.days < 29 ? `<span class="small muted"> ${r.days >= 1 ? Math.round(r.days) + '天' : Math.max(1, Math.round(r.days * 24)) + '小时'}</span>` : ''}</span>
      <span class="mono" style="color:${r.pf == null ? 'var(--mut)' : r.pf >= 1.5 ? '#56d364' : r.pf >= 1 ? 'var(--tx)' : '#ff7b72'}">${r.pf == null ? '—' : r.pf >= 99 ? '无亏损' : r.pf}</span>
      <span class="mono muted">${hold}</span>
      <span class="mono muted">${p && p.lev ? p.lev + 'x' : '—'}</span>
      <span style="display:flex;flex-direction:column;align-items:flex-start;gap:2px">${r.type ? tag(W_TYPE[r.type], r.type, r.reason) : tag('n', '统计中')}${r.reason ? `<span class="small muted" style="font-size:11px;line-height:1.3">${esc(r.reason)}</span>` : ''}</span>
      <span class="mono" style="color:${r.paper_pnl == null ? 'var(--mut2)' : col(r.paper_pnl)};font-weight:600">${r.paper_pnl == null ? '—' : usd(r.paper_pnl)}</span>
      <span title="${esc(r.why_not || '')}">${follow}</span></div>`;
  }).join('') : '<div class="small muted" style="padding:14px 18px">没有符合筛选的大户。</div>');
  // equity curve
  const cv = P.curve || [];
  $('wLegend').innerHTML = '<span style="color:#f0a35e">━ 跟单</span>　<span style="color:#8b949e">━ 同期持有 BTC</span>　<span style="color:#79c0ff">┅ 定投计划（A 区未触发，空仓）</span>';
  if (cv.length >= 2) {
    const ys = cv.flatMap((c) => [c[1], c[2]]).concat([R.capital]);
    let lo = Math.min(...ys), hi = Math.max(...ys); const pad = (hi - lo) * 0.1 || R.capital * 0.01; lo -= pad; hi += pad;
    const t0 = cv[0][0], t1 = cv[cv.length - 1][0];
    const X = (t) => ((t - t0) / (t1 - t0 || 1)) * 1000, Y = (v) => 200 - ((v - lo) / (hi - lo)) * 200;
    const line = (i) => cv.map((c) => `${X(c[0]).toFixed(1)},${Y(c[i]).toFixed(1)}`).join(' ');
    $('wCurve').innerHTML = `<svg viewBox="0 0 1000 200" preserveAspectRatio="none" width="100%" height="100%" role="img" aria-label="纸面账户净值与同期持有对比" style="position:absolute;inset:0">
      <line x1="0" x2="1000" y1="${Y(R.capital)}" y2="${Y(R.capital)}" stroke="#79c0ff" stroke-dasharray="6 5" vector-effect="non-scaling-stroke"/>
      <polyline fill="none" stroke="#8b949e" stroke-width="2" vector-effect="non-scaling-stroke" points="${line(2)}"/>
      <polyline fill="none" stroke="#f0a35e" stroke-width="2.5" vector-effect="non-scaling-stroke" points="${line(1)}"/></svg>
      <span class="mono small" style="position:absolute;left:8px;top:6px;color:var(--mut2)">${jst(t0, true)} 起 · $${num(R.capital)}</span>
      <span class="mono" style="position:absolute;right:8px;top:6px;font-size:12px;font-weight:700;color:#f0a35e">$${num(P.equity)} · ${sgn(P.ret, 2)}</span>`;
  } else $('wCurve').innerHTML = '<div class="chartMsg">数据积累中（每小时记一个点）</div>';
  const log = P.log || [];
  $('wLog').innerHTML = log.length ? log.slice(0, S.wShown).map((a) => `<div class="wAct ${a.res === '跟入' ? 'hit' : ''}">
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px"><span class="mono" style="font-size:15px;font-weight:700">${jst(a.ts, true)}</span><span style="font-size:13px">${esc(a.who)}</span>${tag(W_ACT(a.act), a.act)}<span class="mono" style="font-size:13px">${esc(a.detail)}</span><span class="grow"></span>${tag(W_RES[a.res] || 'n', a.res)}</div>
      <span class="small muted" style="line-height:1.55">${esc(a.ours)}</span></div>`).join('')
    : '<div class="small muted">还没有大户动作。大户开仓、平仓、反手、加减仓超过 25% 时会出现在这里。</div>';
  $('wMore').dataset.more = 'whale';
  $('wMore').hidden = log.length <= S.wShown;
  $('wMore').textContent = `更早记录（还有 ${Math.max(0, log.length - S.wShown)} 条）`;
  const pc = (x) => (x * 100).toFixed(x < 0.001 ? 3 : 2).replace(/\.?0+$/, '') + '%';
  $('wRules').innerHTML = [
    ['跟谁', `「方向性」且 30 天已实现盈利、盈亏比 ≥ ${R.min_pf} 的大户；疑似对冲和样本不足的只统计`],
    ['进场', '大户开仓、反手，或我们空仓时它加仓 ≥ 25%；在下一次采集（最多晚 5 分钟）按 Coinbase 价成交'],
    ['成本', `滑点 ${pc(R.slippage)} + 手续费 ${pc(R.fee)}，每笔进出都扣`],
    ['仓位', `每个大户 ${Math.round(R.per_whale * 100)}% 资金（$${num(R.capital * R.per_whale)}），1x 不加杠杆，最多同时 ${Math.round(1 / R.per_whale)} 笔`],
    ['离场', `大户平仓或反手就平；单笔亏损 ${Math.round(R.stop * 100)}% 强制止损，止损后等它重新开仓才再跟`],
    ['对比', '同期持有 BTC；定投计划 A 区未触发时视为空仓'],
  ].map(([k, v]) => `<div class="rule"><span class="k">${k}</span><span>${v}</span></div>`).join('');
  $('wGates').innerHTML = [
    ['观察满 30 天', `${days} / 30`, days >= 30],
    ['至少 20 笔模拟成交', `${P.n_trades || 0} / 20`, (P.n_trades || 0) >= 20],
    ['跟单收益跑赢同期持有', P.ret != null ? `${sgn(P.ret, 1)} vs ${sgn(P.hold_ret, 1)}` : '—', P.ret > P.hold_ret],
    ['最大回撤 < 10%', sgn(P.dd, 1), P.dd > -10],
  ].map(([n, v, ok]) => `<div class="sig"><span class="c ${ok ? 'ok' : ''}"></span><span style="flex:1 1 auto">${n}</span><span class="mono small muted">${v}</span></div>`).join('');
}

// ---------------------------------------------------------------- events
document.addEventListener('click', async (ev) => {
  const b = ev.target.closest('button,[data-go]'); if (!b) return;
  const d = b.dataset;
  if (d.tab) { S.tab = d.tab; store.set('tab', S.tab); renderAll(); window.scrollTo({ top: 0 }); if (d.tab === 'main' && chart) chart.timeScale().fitContent(); }
  else if (d.goOld) { S.tab = 'old'; store.set('tab', S.tab); renderAll(); window.scrollTo({ top: 0 }); }
  else if (d.go) { S.tab = d.go; store.set('tab', S.tab); renderAll(); setTimeout(() => $('satCard').scrollIntoView({ behavior: 'smooth' }), 50); }
  else if (d.ack) { unackedSat().forEach((e) => S.acked.push(e.txid + ':' + e.prev)); store.set('acked', S.acked); renderAll(); }
  else if (d.iv) { S.set.iv = d.iv; store.set('settings', S.set); renderChartBar(); loadCandles(); }
  else if (d.layer) { S.layers[d.layer] = !S.layers[d.layer]; store.set('layers', S.layers); renderChartBar(); loadCandles(); drawOverlay(); }
  else if (d.more === 'feed') { S.shown += 2; renderFeed(); }
  else if (d.more === 'usdt') { S.usdtShown += 4; renderUsdt(); }
  else if (d.more === 'old') { S.oldShown += 6; renderOldSide(); }
  else if (d.more === 'voices') { S.voicesShown += 6; renderVoices(); }
  else if (d.more === 'whale') { S.wShown += 10; renderWhaleTab(); }
  else if (d.wf) { S.wf = d.wf; renderWhaleTab(); }
  else if (d.goWhale) { S.tab = 'whale'; store.set('tab', S.tab); renderAll(); window.scrollTo({ top: 0 }); }
  else if (d.tg) {
    S.set[d.tg] = !S.set[d.tg];
    if (d.tg === 'notify' && S.set.notify && 'Notification' in window && Notification.permission === 'default') {
      try { await Notification.requestPermission(); } catch (e) { /* ignore */ }
    }
    if (d.tg === 'sound' && S.set.sound) { beep('中'); }
    saveSettings();
  }
  else if (d.sg) { const v = isNaN(+d.v) ? d.v : +d.v; S.set[d.sg] = v; if (d.sg === 'pageSize') S.shown = v; if (d.sg === 'iv') { renderChartBar(); loadCandles(); } saveSettings(); }
  else if (d.hl) { S.set.hl = d.hl; saveSettings(); }
  else if (b.id === 'btnSettings') { renderSettings(); $('settings').hidden = false; }
  else if (b.id === 'btnClose') { $('settings').hidden = true; }
});
$('settings').addEventListener('click', (e) => { if (e.target.id === 'settings') $('settings').hidden = true; });

// ---------------------------------------------------------------- polling
// Same rule as email: 🔴 instant alerts, plus AI action reports and the daily brief.
// 🟡 events are listed on the page only (optional sound in settings).
function detectNew() {
  const first = !S.seen.report && !S.seen.evt;
  const r = S.feed && S.feed.reports && S.feed.reports[0];
  if (r && r.ts > S.seen.report) {
    if (!first) {
      S.newTs = r.ts;
      if (r.kind === 'action' || r.kind === 'daily') alertUser(r.level || '中', r.title || 'btc-watch AI 报告', (r.cells || []).map((c) => c.k + '：' + c.v).join('  '));
    }
    S.seen.report = r.ts;
  }
  const evs = (S.web && S.web.events24h) || [];
  const fresh = evs.filter((e) => e.ts > S.seen.evt);
  if (fresh.length) {
    if (!first) {
      const red = fresh.filter((e) => e.c === '🔴');
      const yel = fresh.filter((e) => e.c === '🟡');
      red.forEach((e) => alertUser('高', '🔴 BTC 提醒｜' + e.text, jst(e.ts, true) + ' JST'));
      if (!red.length && yel.length && S.set.yellow) alertUser('中', '🟡 ' + yel[yel.length - 1].text, '');
    }
    S.seen.evt = Math.max(...evs.map((e) => e.ts));
  }
  store.set('seen', S.seen);
}

async function poll() {
  S.errs = [];
  const [w, f, c, v, wh] = await Promise.allSettled([getJSON('web.json'), getJSON('feed.json'), getJSON('chain.json'), getJSON('verified.json'), getJSON('whales.json')]);
  if (wh.status === 'fulfilled') S.whales = wh.value;
  if (v.status === 'fulfilled') S.verified = v.value;
  if (w.status === 'fulfilled') S.web = w.value; else S.errs.push('web');
  if (f.status === 'fulfilled') S.feed = f.value; else if (!S.feed) S.feed = { reports: [] };
  if (c.status === 'fulfilled') S.chain = c.value;
  detectNew();
  renderAll();
  applyLines();
  S.nextPoll = Date.now() + POLL_MS;
}
function renderAll() {
  renderHeader(); renderTabs(); renderChartBar();
  if (S.tab === 'main') { renderPrice(); renderSignals(); renderWhales(); renderUsg(); renderCrypto(); renderFeed(); renderVoices(); }
  if (S.tab === 'usdt') renderUsdt();
  if (S.tab === 'old') { renderOld(); renderOldSide(); }
  if (S.tab === 'whale') renderWhaleTab();
}

// ---------------------------------------------------------------- boot
initChart();
renderAll();
poll().then(loadCandles).then(connectLive);
// if the websocket delivers nothing, poll the REST ticker every 5 s instead
setInterval(async () => {
  if (Date.now() / 1000 - live.ts < 15) return;
  try {
    const r = await fetch('https://api.exchange.coinbase.com/products/BTC-USD/ticker', { cache: 'no-store' });
    const d = await r.json();
    if (d && d.price) onTick(parseFloat(d.price), d.time ? Date.parse(d.time) / 1000 : Date.now() / 1000, 0);
  } catch (e) { /* ignore */ }
}, 5000);
// if live ticks stall, fall back to re-reading candles every minute
setInterval(() => { if (Date.now() / 1000 - live.ts > 90) { const ld = $('liveDot'); if (ld) ld.style.background = '#8b949e'; loadCandles(); } }, 60 * 1000);
setInterval(() => { if (S.set.auto && Date.now() >= S.nextPoll) { poll(); } renderHeader(); }, 1000);
setInterval(() => { if (S.set.auto) loadCandles(); }, 5 * 60 * 1000);
