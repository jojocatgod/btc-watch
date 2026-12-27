/* btc-watch 看盘页 · 极光版 — 纯静态，读取 repo 里的 data/*.json */
'use strict';

const REPO = 'jojocatgod/btc-watch';
const qs = new URLSearchParams(location.search);
const DATA = qs.get('data') || (location.hostname === 'localhost' || location.protocol === 'file:'
  ? '../data/' : `https://raw.githubusercontent.com/${REPO}/main/data/`);
const POLL_MS = 60 * 1000;
const ROTATE_DEFAULT = 20;
const SAT_MAX_H = 54316;
const C = { live: '#7CF5D3', fear: '#FF7AA5', red: '#FF7676', yel: '#FFD88A', vio: '#AE94FF', blu: '#8CCBFF', mut: '#BBB4DA', tx: '#F6F3FF' };
const TONE = { g: [C.live, 'rgba(124,245,211,0.13)'], y: [C.yel, 'rgba(255,210,122,0.14)'], r: [C.red, 'rgba(255,107,107,0.18)'], n: [C.mut, 'rgba(255,255,255,0.07)'], b: [C.blu, 'rgba(121,192,255,0.14)'], v: [C.vio, 'rgba(156,124,255,0.16)'], f: [C.fear, 'rgba(255,107,154,0.14)'] };
const LV_TONE = { '低': 'g', '中': 'y', '高': 'r' };
const KIND = { quiet: '每小时', hourly: '每小时', action: '行动报告', daily: '每日简报', review: 'Opus 复核' };

// ---------------------------------------------------------------- utils
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const safeUrl = (u) => (typeof u === 'string' && /^https:\/\//.test(u) ? u : '');
const num = (x, d = 0) => (x == null || isNaN(x) ? '—' : Number(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
const sgn = (x, d = 1, suf = '%') => (x == null || isNaN(x) ? '—' : (x >= 0 ? '+' : '') + Number(x).toFixed(d) + suf);
const pct = (a, b) => (a == null || !b ? null : (a / b - 1) * 100);
const updown = (x) => (x == null ? C.mut : x >= 0 ? C.live : C.fear);
const jst = (ts, withDate) => {
  const d = new Date(ts * 1000 + 9 * 3600 * 1000);
  const p = (n) => String(n).padStart(2, '0');
  const hm = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
  return withDate ? `${p(d.getUTCMonth() + 1)}/${p(d.getUTCDate())} ${hm}` : hm;
};
const chip = (tone, text, title) => { const t = TONE[tone] || TONE.n; return `<span class="chip" style="background:${t[1]};color:${t[0]}"${title ? ` title="${esc(title)}"` : ''}>${esc(text)}</span>`; };
const link = (url, text) => { const u = safeUrl(url); return u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(text || '来源')} ↗</a>` : ''; };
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
  set: Object.assign({ sound: false, notify: false, yellow: false, hl: 'rgba(156,124,255,0.16)', auto: true, iv: '1H', rotate: ROTATE_DEFAULT, depth: '中', priceRef: 'UTC 日开' }, store.get('settings', {})),
  layers: Object.assign({ zones: true, alerts: true, low: true, vol: true }, store.get('layers', {})),
  web: null, feed: null, chain: null, verified: null, whales: null,
   usdtShown: 5, oldShown: 8, wShown: 8, wf: '全部',
  seen: Object.assign({ report: 0, evt: 0 }, store.get('seen', {})),
  acked: store.get('acked', []),
  sigIv: store.get('sigIv', '1H'), sigDir: 'down', strat: null, sigMkt: store.get('sigMkt', 'spot'),
  bt: null, btAt: 0, poolReg: 'all', poolF: { tier: new Set(), tf: new Set(), mkt: new Set(), side: new Set(), strong: false }, poolSel: null, poolOpen: new Set(),
  deckSeen: store.get('deckSeen', null), deckFront: null, deckUnread: [], deckSigs: {},
  newTs: 0, nextPoll: 0, errs: [],
};
if (!/^(rgba|#)/.test(S.set.hl) || S.set.hl === '#141a22') S.set.hl = 'rgba(156,124,255,0.16)';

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
const isSat = (e) => !!e.pat && e.color === '🔴' && !['排除', '结案'].includes(verdictOf(e)); // single Patoshi-like spends are 🟡 since ?v=63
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
const REGIMES = {
  down: { label: '单边下跌', title: '止跌信号', sub: '单边下跌 · 买入只看这 6 个', tone: 'f', note: '亮起 3 个以上，并且价格进入 A 区，才考虑买入。' },
  up: { label: '单边上涨', title: '止涨信号', sub: '单边上涨 · 判断涨势是否见顶', tone: 'g', note: '止涨信号只提示追高风险，不触发卖出；买入决定仍只看止跌信号。' },
  range: { label: '区间盘整', title: '突破信号', sub: '区间盘整 · 看往哪边突破', tone: 'y', note: '向下跌破下沿时切换为单边下跌，开始看止跌信号。' },
};


// ---------------------------------------------------------------- trading signals (summary + tab)
// engine = web.json.engine, computed by signals.py every 5 minutes (no AI). The AI regime in feed.json is shown next to it.
const RG_NAME = { down: '单边下跌', up: '单边上涨', range: '区间盘整' };
const RG_TONE = { down: 'f', up: 'g', range: 'y' };
const eng = () => (S.web && S.web.engine) || null;
function sigInfo() {
  const e = eng(); const fd = S.feed || {};
  const down = (e && e.down) || [], up = (e && e.up) || [];
  const nD = down.filter((x) => x.ok).length, nU = up.filter((x) => x.ok).length;
  const r = e ? e.regime : fd.regime;
  return { e, r, rg: REGIMES[r], name: RG_NAME[r], tone: RG_TONE[r] || 'n', nD, nU, down, up, aiMatch: e && fd.regime ? fd.regime === e.regime : null };
}
function poolStatus() {
  const lv = Object.values((S.web || {}).pool_live || {}); const r = lv.filter((x) => x.ready).length;
  return r ? ['g', `${r} 个就绪`] : ['n', `${((S.bt || {}).pool || []).length || '—'} 个组合`];
}
function sigStatus() {
  const { r, name, nD, nU } = sigInfo();
  if (!r) return ['n', '等待判断'];
  return [nD >= 3 || nU >= 4 ? 'g' : nD || nU ? 'y' : 'n', `↓${nD} ↑${nU}`];
}
function keyLevels() {
  const w = S.web || {}; const fd = S.feed || {}; const e = eng(); const px = live.price || w.price;
  const out = [];
  const add = (p, note, plan) => { if (!p) return; const near = out.find((x) => Math.abs(x.p - p) / p < 0.003); if (near) { if (!near.plan && plan === false && /摆动/.test(near.note)) near.note = note; return; } out.push({ p, note, plan }); };
  if (fd.regime === 'range' && fd.range) { add(fd.range.hi, '盘整区间上沿（AI）', false); add(fd.range.lo, '盘整区间下沿（AI）', false); }
  if (w.low30) add(Math.round(w.low30.p), '30 日低点 · 下方流动性', false);
  ((e && e.levels) || []).forEach((x) => add(x.p, x.note, false));
  (w.levels || []).forEach((l) => { const n = (w.level_notes || {})[String(l)] || ''; if (!/区/.test(n) || /上缘/.test(n)) add(l, n, /区/.test(n)); });
  out.sort((x, y) => y.p - x.p);
  return out.map((x) => Object.assign(x, { k: x.plan ? '计划' : px && x.p > px ? '压力' : '支撑' }));
}
function nearLevels() {
  const px = live.price || (S.web || {}).price; const lv = keyLevels().filter((x) => !x.plan);
  return { up: lv.filter((x) => x.p > px).slice(-2).reverse(), dn: lv.filter((x) => x.p <= px).slice(0, 2) };
}
const sigHistory = () => ((S.feed && S.feed.reports) || []).map((r, i) => {
  const s = r.signals || []; const ok = s.filter((x) => x.ok).length;
  return { i, t: r.time, d: r.date, lv: r.level, sum: (s.length ? `信号 ${ok}/${s.length} · ` : '') + (r.why || (r.cells && r.cells[0] ? r.cells[0].v : '')) };
});
const histRow = (h) => `<button type="button" class="oRow" data-sighist="${h.i}" title="${esc(h.sum)}"><span class="t">${esc(h.t)}</span>${chip(LV_TONE[h.lv] || 'n', h.lv || '—')}<span class="x">${esc(h.sum)}</span><span class="det">详情 ›</span></button>`;
const LV_K = { '压力': 'f', '支撑': 'g', '计划': 'y' };
// 现货 = long only; 合约 = long + short on the perpetual (funding counted in the backtest)
const MKT = { spot: '现货', fut: '合约' };
const sideChip = (s) => (s.side === 'short' ? chip('f', '做空') : chip('g', '做多'));
const stratList = () => ((eng() || {}).strategies || []).filter((s) => (s.mkts || ['spot', 'fut']).includes(S.sigMkt)).slice(0, 6);
const probTxt = (s) => (s.prob != null ? Math.round(s.prob * 100) + '%' : '回测中');
const expTxt = (s) => (s.avg_r != null ? `期望 ${s.avg_r >= 0 ? '+' : ''}${s.avg_r}R` : '');
const condRows = (arr, up) => arr.map((x) => `<div class="sigItem ${x.ok ? 'ok' : ''} ${up ? 'upc' : ''} ${x.ok === null ? 'na' : ''}"><span class="c"></span><span class="n">${esc(x.n)}</span><span class="v">${esc(x.v)}</span></div>`).join('');
function renderSig() {
  const I = sigInfo(); const e = I.e; const fd = S.feed || {};
  const px = live.price || (S.web || {}).price;
  const q = (e && e.quant) || {};
  const quant = e ? [q.adx != null ? 'ADX ' + q.adx : null, q.ema, q.bbw != null ? '布林带宽 ' + q.bbw + '%' : null, e.squeeze ? '布林收窄' : null].filter(Boolean) : [];
  const dir = S.sigDir || 'down';
  $('sigTrend').innerHTML = head('当前趋势', e ? '量化每 5 分钟 · AI 每小时' : '等待引擎数据')
    + `<div class="sigTop">${I.name ? chip(I.tone, I.name) : chip('n', '等待判断')}${quant.map((t) => chip('n', t)).join('')}${I.aiMatch == null ? '' : I.aiMatch ? '<span class="small" style="color:var(--live)">AI ✓ 量化一致</span>' : `<span class="small" style="color:var(--yel)">AI 判断：${esc(RG_NAME[fd.regime] || '—')}</span>`}</div>`
    + (e ? `<div class="mtf">${e.mtf.map((m) => `<div><div class="k">${esc(m.k)}</div><div class="v" style="color:${TONE[RG_TONE[m.r] || 'n'][0]}">${esc(RG_NAME[m.r] || '—')}</div></div>`).join('')}</div>` : '')
    + `<div class="seg dirSeg"><button type="button" class="${dir === 'down' ? 'on' : ''}" data-sigdir="down">↓ 止跌 <b>${I.nD}/6</b></button><button type="button" class="${dir === 'up' ? 'on' : ''}" data-sigdir="up">↑ 反转上攻 <b>${I.nU}/6</b></button></div>`
    + `<div class="vstack" style="gap:6px">${condRows(dir === 'up' ? I.up : I.down, dir === 'up') || '<div class="small muted">等待引擎数据（下一次采集后出现）。</div>'}</div>`
    + `<div class="small muted" style="margin-top:10px;line-height:1.6">${dir === 'up' ? '亮 ≥ 4 个，并且「消息澄清＋站回暴跌前收盘」同时成立 → 🔴 发邮件。' : '亮 ≥ 3 个并进入 A 区 → 考虑买该区「确认后买」那一半。'}</div>`;
  const lv = keyLevels(); let pxDone = false;
  $('sigLevels').innerHTML = head('关键价格节点', '压力在上 · 支撑在下') + lv.map((x) => {
    let pre = '';
    if (!pxDone && px && x.p <= px) { pxDone = true; pre = `<div class="lvRow now"><span class="lvK">现价</span><span class="mono">${num(px)}</span><span class="small muted">实时</span></div>`; }
    return pre + `<div class="lvRow">${chip(LV_K[x.k], x.k)}<span class="mono">${num(x.p)}</span><span class="small muted">${esc(x.note)}</span></div>`;
  }).join('');
  const st = stratList();
  const nMk = ((eng() || {}).n_combos_mkt || {})[S.sigMkt];
  $('sigStrats').innerHTML = head('策略及概率', '按当前盘面从策略池筛选 · 点一下在图上画线')
    + `<div class="seg mktSeg" role="group" aria-label="市场"><button type="button" class="${S.sigMkt === 'spot' ? 'on' : ''}" data-sigmkt="spot">现货 · 只做多</button><button type="button" class="${S.sigMkt === 'fut' ? 'on' : ''}" data-sigmkt="fut">合约 · 多＋空</button></div>`
    + (st.length ? st.map((s) => {
      const on = S.strat === s.id; const col = s.fits ? C.live : C.mut;
      const P = [['确认点 ①', `${num(s.c1.p)} · ${s.c1.t}`, C.yel], ['确认点 ②', `${num(s.c2.p)} · ${s.c2.t}`, C.live], ['建议进场', num(s.entry), C.blu], ['止损', num(s.stop), C.fear], ['止盈', `TP1 ${num(s.tp[0])} · TP2 ${num(s.tp[1])}`, C.live], ['分叉', `${num(s.branch.p)} · ${s.branch.t}`, C.fear]];
      return `<div class="strat ${on ? 'on' : ''}" data-id="${esc(s.id)}"><button type="button" class="stHead" data-strat="${esc(s.id)}" aria-expanded="${on}"><span class="d" style="background:${col};box-shadow:0 0 8px ${col}"></span><span class="grow">${S.sigMkt === 'fut' ? sideChip(s) + ' ' : ''}<b>${esc(S.sigMkt === 'fut' ? s.name.replace('（做空）', '') : s.name)}</b><span class="small muted">　${s.conds ? (s.ready ? '<b style="color:var(--live)">共振已就绪</b>' : `共振 ${s.nok}/${s.conds.length}`) : s.fits ? '适合当前盘面' : '备选'}</span></span><span class="mono" style="color:${s.prob != null ? C.live : C.mut}">${probTxt(s)}</span><span class="small muted">盈亏比 ${s.rr}</span><span class="muted stArrow">▸</span></button>`
        + (`<div class="stWrap"><div class="stIn"><div class="stBody"><div class="small" style="line-height:1.6;margin-bottom:6px">${esc(s.idea)}</div>${s.roles ? `<div class="roles">${s.roles.map((r) => `<div class="role ${r.ok ? 'ok' : r.ok === null ? 'na' : ''}"><span class="rk">${esc(r.role)}</span><span class="c"></span><span>${esc(r.n)}${r.tag ? ` <span class="mtag t${r.tag}">${r.tag}</span>` : ''}</span></div>`).join('')}</div>` : s.conds ? `<div class="conds">${s.conds.map((c) => `<div class="cond ${c.ok ? 'ok' : ''}"><span class="c"></span>${esc(c.n)}</div>`).join('')}</div>` : ''}${s.test ? `<div class="small muted" style="margin-bottom:6px">${s.test.tier === 'candidate' ? '<b style="color:var(--yel)">候选</b>：各时间段都优于随机进场，但统计上还不够确定（t ' + s.test.t + '）。' : '<b style="color:var(--live)">已验证</b>（t ' + s.test.t + '）。'}回测约 6 年、扣成本：训练期 ${s.test.train >= 0 ? '+' : ''}${s.test.train}R · 检验期 ${s.test.test >= 0 ? '+' : ''}${s.test.test}R（${s.test.n_test} 笔）· 共 ${s.test.n_all} 笔 · 每笔比随机进场多 ${s.test.edge}%</div>` : ''}${s.atr_k ? `<div class="small muted" style="margin-bottom:4px">止损按 ATR 分档：进场 K 线长度 → 放 ${s.atr_k} 个 ATR</div>` : ''}${P.map(([k, v, cc]) => `<div class="stRow"><span style="color:${cc}">${k}</span><span>${esc(v)}</span></div>`).join('')}<div class="small muted" style="margin-top:6px">胜率 ${probTxt(s)}${s.n ? ` · 样本 ${s.n}` : ''} · 盈亏比 ${s.rr}${s.avg_r != null ? ' · ' + expTxt(s) : ''}${s.test ? '（当前盘面）' : '（过去 2 年同一盘面回测）'}</div></div></div></div>`) + '</div>';
    }).join('') : '<div class="small muted">当前盘面没有符合条件的策略（盈亏比低于 1 的不显示）。</div>')
    + `<div class="small muted" style="margin-top:8px">${nMk != null ? (nMk ? `${MKT[S.sigMkt]}入选的模块组合 ${nMk} 个` : `${MKT[S.sigMkt]}还没有模块组合通过检验（要求扣成本后各时间段都优于随机进场，且数量多于打乱历史的运气水平）`) : (eng() || {}).n_combos ? `入选的模块组合 ${eng().n_combos} 个（方向／位置／进场／止损／止盈／变盘各选一个；扣成本后各时间段都优于随机进场）` : '还没有模块组合通过检验（要求扣成本后各时间段都优于随机进场，且数量多于打乱历史的运气水平）'}</div>`
    + (() => { const mt = (eng() || {}).module_tags || {}; const rows = Object.entries(mt).filter(([, l]) => l.length); return rows.length ? `<div class="small muted" style="margin-top:8px;line-height:1.7">回测标为「强」的指标：${rows.map(([tf, l]) => `<b>${tf}</b> ${l.map((x) => esc(x.name) + `（+${x.edge}%）`).join('、')}`).join('；')}</div>` : ''; })()
    + ((() => { const hd = ((eng() || {}).hidden || []).filter((n) => S.sigMkt === 'fut' || !n.includes('做空')); return hd.length ? `<div class="small muted" style="margin-top:8px">已隐藏：${esc(hd.join('、'))}（当前盘面回测期望为负）</div>` : ''; })())
    + '<div class="small muted" style="margin-top:8px;line-height:1.6">点位由脚本按实时 K 线计算；胜率和期望来自过去 2 年同一盘面的回测（每周更新），样本不足的显示「回测中」。'
    + (S.sigMkt === 'fut' ? '合约：做空的回测按永续合约的资金费率逐小时计入（做多付、做空收），另扣 0.15% 手续费和滑点；做多的简单策略沿用现货回测。' : '现货：只做多，不涉及资金费率。') + '</div>';
  const hs = sigHistory();
  // same number of rows as the price list next to it (incl. the 现价 row) so both cards line up row by row
  const nRows = lv.length + (px ? 1 : 0);
  $('sigHist').innerHTML = hs.length ? hs.slice(0, Math.max(8, nRows)).map(histRow).join('') : '<div class="small muted">还没有历史判断。</div>';
  $('sigIvs').innerHTML = SIG_IVS.map(([k]) => `<button type="button" class="${S.sigIv === k ? 'on' : ''}" data-sigiv="${k}">${k}</button>`).join('');
  sigChartSync();
}
// ---- the 交易信号 chart: its own timeframe (Coinbase has no 30m / 4H, so those are built from 15m / 1H)
const SIG_IVS = [['15m', 900, 1], ['30m', 900, 2], ['1H', 3600, 1], ['4H', 3600, 4], ['1D', 86400, 1]];
let sigChart = null, sigSeries = null, sigLines = [], sigPaths = [], sigBars = [], sigLoaded = '';
function groupBars(bars, sec) {
  const m = new Map();
  bars.forEach((b) => { const k = b[0] - (b[0] % sec); const o = m.get(k); if (!o) m.set(k, [k, b[1], b[2], b[3], b[4], b[5]]); else { o[2] = Math.max(o[2], b[2]); o[3] = Math.min(o[3], b[3]); o[4] = b[4]; o[5] += b[5]; } });
  return [...m.values()].sort((x, y) => x[0] - y[0]);
}
async function loadSigBars() {
  const [k, g, n] = SIG_IVS.find((x) => x[0] === S.sigIv) || SIG_IVS[2];
  let bars = null;
  try {
    const r = await fetch(`https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=${g}`);
    if (!r.ok) throw new Error(r.status);
    bars = (await r.json()).map((x) => [x[0], x[3], x[2], x[1], x[4], x[5]]).sort((x, y) => x[0] - y[0]);
  } catch (e) { if (g === 3600) { try { bars = (await getJSON('candles_1h.json')).bars; } catch (e2) { bars = null; } } }
  if (!bars || !bars.length) return;
  sigBars = n > 1 ? groupBars(bars, g * n) : bars; sigLoaded = k;
  sigSeries.setData(sigBars.map((b) => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] })));
  sigChart.timeScale().fitContent(); drawStrat();
}
function sigChartSync() {
  if (!window.LightweightCharts || S.tab !== 'sig') return;
  if (!sigChart) {
    sigChart = LightweightCharts.createChart($('sigChart'), {
      autoSize: true,
      layout: { background: { type: 'solid', color: 'rgba(0,0,0,0)' }, textColor: C.mut, fontFamily: 'Outfit, Noto Sans SC, sans-serif' },
      grid: { vertLines: { color: 'rgba(255,255,255,0.04)' }, horzLines: { color: 'rgba(255,255,255,0.06)' } },
      rightPriceScale: { borderColor: 'rgba(255,255,255,0.08)' },
      timeScale: { borderColor: 'rgba(255,255,255,0.08)', timeVisible: true, secondsVisible: false, rightOffset: 14 },
      crosshair: { mode: 0 },
      localization: { timeFormatter: (t) => jst(t, true), priceFormatter: (p) => num(p, 0) },
    });
    sigSeries = sigChart.addCandlestickSeries({ upColor: C.live, downColor: C.fear, borderVisible: false, wickUpColor: C.live, wickDownColor: C.fear });
  }
  if (sigLoaded !== S.sigIv) loadSigBars(); else drawStrat();
}
function sigTick(price, t) {
  if (!sigSeries || !sigBars.length) return;
  const [, g, n] = SIG_IVS.find((x) => x[0] === S.sigIv) || SIG_IVS[2]; const sec = g * n;
  const lb = sigBars[sigBars.length - 1]; const k = Math.floor(t / sec) * sec;
  if (k > lb[0]) sigBars.push([k, lb[4], price, price, price, 0]);
  else { lb[2] = Math.max(lb[2], price); lb[3] = Math.min(lb[3], price); lb[4] = price; }
  const b = sigBars[sigBars.length - 1];
  sigSeries.update({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] });
}
// draw: key levels when nothing is selected; the selected strategy's lines, path and failure branch otherwise
function drawStrat() {
  if (!sigSeries) return;
  sigLines.forEach((l) => sigSeries.removePriceLine(l)); sigLines = [];
  sigPaths.forEach((s) => sigChart.removeSeries(s)); sigPaths = [];
  const line = (p, color, title, style = 2, w = 1) => sigLines.push(sigSeries.createPriceLine({ price: p, color, lineWidth: w, lineStyle: style, axisLabelVisible: true, title }));
  const s = stratList().find((x) => x.id === S.strat);
  if (!s) {
    const lo = Math.min(...sigBars.map((b) => b[3])), hi = Math.max(...sigBars.map((b) => b[2]));
    keyLevels().filter((x) => !x.plan && x.p > lo * 0.97 && x.p < hi * 1.03).forEach((x) => line(x.p, x.k === '压力' ? C.fear : C.live, x.note.split(' · ')[0].split('（')[0], 1));
    return;
  }
  if (s.box) { line(s.box.hi, C.yel, s.box.label + '上沿', 1); line(s.box.lo, C.yel, s.box.label + '下沿', 1); }
  if (s.liq) line(s.liq, C.yel, '流动性', 1);
  line(s.entry, C.blu, '进场', 0, 2); line(s.stop, C.fear, '止损', 0, 2); line(s.tp[0], C.live, '止盈 1', 0); line(s.tp[1], C.live, '止盈 2', 0);
  if (!sigBars.length) return;
  const [, g, n] = SIG_IVS.find((x) => x[0] === S.sigIv) || SIG_IVS[2]; const sec = g * n;
  const t0 = sigBars[sigBars.length - 1][0]; const p0 = sigBars[sigBars.length - 1][4];
  const T = (k) => t0 + k * sec;
  const mk = (color, style) => sigChart.addLineSeries({ color, lineWidth: 2, lineStyle: style, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
  const main = mk(C.live, 2);
  main.setData([{ time: t0, value: p0 }, { time: T(3), value: s.c1.p }, { time: T(6), value: s.c2.p }, { time: T(10), value: s.tp[0] }, { time: T(14), value: s.tp[1] }]);
  const sh = s.side === 'short';
  main.setMarkers([{ time: T(3), position: s.c1.p < p0 ? 'belowBar' : 'aboveBar', color: C.yel, shape: 'circle', text: '① ' + s.c1.t }, { time: T(6), position: sh ? 'belowBar' : 'aboveBar', color: C.live, shape: 'circle', text: '② ' + s.c2.t }]);
  const br = mk(C.fear, 1);
  br.setData([{ time: T(3), value: s.c1.p }, { time: T(8), value: s.branch.p }]);
  br.setMarkers([{ time: T(8), position: sh ? 'aboveBar' : 'belowBar', color: C.fear, shape: 'square', text: '分叉：' + s.branch.t }]);
  sigPaths.push(main, br);
}

// ---------------------------------------------------------------- strategy pool (backtest.json pool + web.json pool_live)
const TIER = { validated: ['已验证', 'g', 3], candidate: ['候选', 'y', 2], observe: ['观察中', 'b', 1], eliminated: ['已淘汰', 'n', 0] };
const REG_TABS = [['all', '全部'], ['up', '单边上涨'], ['down', '单边下跌'], ['range', '区间盘整']];
const MOD_NAME = {
  dir: { none: '不限方向', ema200: '价格在 EMA200 上', vegas: 'EMA12 在 Vegas 隧道上', st: '超级趋势多头', adx: 'ADX ≥ 25 且多方占优' },
  loc: { none: '不限位置', discount: '折价区', vnode: '成交量密集区上方', tunnel: '回到 Vegas 隧道' },
  ent: { macd_div: 'MACD 底背离确认', stoch: '随机 RSI 从 20 下金叉', st_flip: '超级趋势翻多', ema12: '收复 EMA12', sweep: '扫前低后收回' },
  stop: { atr: 'ATR 分档', swing: '近 10 根最低点下方', st: '超级趋势线' },
  exit: { r15: '固定 1.5R', half: '1R 出一半＋移动止损', trail: '跌破 EMA20 才走' },
  filt: { none: '不过滤', adx20: '震荡过滤' },
};
const ROLE_ZH = { dir: '方向', loc: '位置', ent: '进场', stop: '止损', exit: '止盈', filt: '变盘' };
async function loadBacktest() {
  if (S.bt && Date.now() - S.btAt < 3600e3) return;
  try { S.bt = await getJSON('backtest.json'); S.btAt = Date.now(); } catch (e) { S.bt = S.bt || null; }
}
const modCard = (ck, role, k) => (((S.bt || {}).modules || {})[ck] || {})[`${role}:${k}`] || {};
const modTag = (ck, role, k) => modCard(ck, role, k).tag;
// backtest category of a pool member: spot keeps the bare timeframe; contract = "1H|fut-long" / "1H|fut-short"
const catKey = (x) => (x.mkt === 'fut' ? `${x.tf}|fut-${x.side}` : x.tf);
const mName = (x, r) => (x.names && x.names[r]) || (MOD_NAME[r] || {})[x.mods[r]] || x.mods[r];
const modExtra = (x, r) => tagChip(modTag(catKey(x), r, x.mods[r])) + (modCard(catKey(x), r, x.mods[r]).special ? '<span class="mtag tsp">做空专用</span>' : '');
const tagChip = (t) => (t ? `<span class="mtag t${t}">${t}</span>` : '');
function memberScore(x, reg) {
  if (reg === 'all') return x.edge;
  const g = (x.by_regime || {})[reg];
  return g && g.n >= POOL_MIN_N ? g.avg_r : -9 + (g ? g.n / 100 : 0);
}
const POOL_MIN_N = 10; // a member only ranks by a regime's result once it has this many trades there
function poolGroups() {
  const pool = (S.bt && S.bt.pool) || []; const f = S.poolF; const reg = S.poolReg;
  const keep = pool.filter((x) => (!f.tier.size || f.tier.has(x.tier)) && (!f.tf.size || f.tf.has(x.tf))
    && (!f.mkt.size || f.mkt.has(x.mkt || 'spot')) && (!f.side.size || f.side.has(x.side || 'long'))
    && (!f.strong || Object.keys(ROLE_ZH).some((r) => modTag(catKey(x), r, x.mods[r]) === '强')));
  const G = new Map();
  keep.forEach((x) => { if (!G.has(x.group)) G.set(x.group, { key: x.group, name: x.group_name, m: [] }); G.get(x.group).m.push(x); });
  const gs = [...G.values()];
  gs.forEach((g) => {
    g.m.sort((p, q) => TIER[q.tier][2] - TIER[p.tier][2] || memberScore(q, reg) - memberScore(p, reg));
    g.best = g.m[0];
    g.rank = Math.max(...g.m.map((x) => TIER[x.tier][2]));
    const prev = g.m.filter((x) => x.prev_tier).map((x) => TIER[x.prev_tier][2]);
    g.change = !g.m.some((x) => x.prev_tier) ? 'new' : g.rank > Math.max(...prev) ? 'up' : g.rank < Math.max(...prev) ? 'down' : '';
    g.ready = g.m.filter((x) => ((S.web || {}).pool_live || {})[x.key]?.ready).length;
  });
  gs.sort((p, q) => q.rank - p.rank || memberScore(q.best, reg) - memberScore(p.best, reg));
  return gs;
}
function poolMember(x) {
  const lv = ((S.web || {}).pool_live || {})[x.key]; const t = TIER[x.tier]; const on = S.poolSel === x.key;
  const ch = x.prev_tier && x.prev_tier !== x.tier ? (TIER[x.tier][2] > TIER[x.prev_tier][2] ? '<span class="up">↑升级</span>' : '<span class="dn">↓降级</span>') : !x.prev_tier ? '<span class="nw">新</span>' : '';
  const rg = (k) => { const g = (x.by_regime || {})[k]; return g ? `<span class="${g.avg_r >= 0 ? 'pos' : 'neg'}">${g.avg_r >= 0 ? '+' : ''}${g.avg_r}R<small>·${g.n}</small></span>` : '<span class="muted">—</span>'; };
  const rgx = S.poolReg !== 'all' ? (x.by_regime || {})[S.poolReg] : null;
  const thin = S.poolReg !== 'all' && !(rgx && rgx.n >= POOL_MIN_N);
  const neg = S.poolReg !== 'all' && memberScore(x, S.poolReg) < 0;
  return `<button type="button" class="pMem ${on ? 'on' : ''} ${neg ? 'dim' : ''}" data-pmem="${esc(x.key)}">
    <div class="pmTop">${chip('n', x.tf)}${x.mkt === 'fut' ? chip('b', '合约') + sideChip(x) : chip('n', '现货')}${chip(t[1], t[0])}${ch}${thin ? `<span class="thin">样本不足（${rgx ? rgx.n : 0}/${POOL_MIN_N}）</span>` : ''}<span class="grow"></span>${lv ? `<span class="small ${lv.ready ? 'rd' : 'muted'}">${lv.ready ? '共振就绪' : `亮 ${lv.nok}/${lv.nc}`}</span>` : ''}</div>
    <div class="pmMods">${['loc', 'stop', 'exit', 'filt'].map((r) => `<span><i>${ROLE_ZH[r]}</i>${esc(mName(x, r))}${modExtra(x, r)}</span>`).join('')}</div>
    <div class="pmStats"><span>胜率 <b>${Math.round(x.win * 100)}%</b></span><span>样本 <b>${x.n}</b></span><span>每笔比随机 <b class="${x.edge >= 0 ? 'pos' : 'neg'}">${x.edge >= 0 ? '+' : ''}${x.edge}%</b></span><span>平均 <b>${x.avg_r >= 0 ? '+' : ''}${x.avg_r}R</b></span><span>上涨 ${rg('up')}</span><span>下跌 ${rg('down')}</span><span>盘整 ${rg('range')}</span></div>
  </button>`;
}
function renderPool() {
  if (!S.bt) { loadBacktest().then(() => S.tab === 'pool' && renderPool()); $('poolList').innerHTML = '<div class="small muted">读取回测结果…</div>'; }
  const f = S.poolF; const bt = S.bt || {};
  $('poolRegs').innerHTML = REG_TABS.map(([k, l]) => `<button type="button" class="${S.poolReg === k ? 'on' : ''}" data-preg="${k}">${l}</button>`).join('');
  const fchip = (grp, k, l) => `<button type="button" class="fch ${f[grp].has(k) ? 'on' : ''}" data-pf="${grp}" data-pv="${k}">${l}</button>`;
  $('poolFilters').innerHTML = `<div class="frow"><span class="fl">档位</span>${Object.entries(TIER).map(([k, [l]]) => fchip('tier', k, l)).join('')}</div>`
    + `<div class="frow"><span class="fl">市场</span>${fchip('mkt', 'spot', '现货（只做多）')}${fchip('mkt', 'fut', '合约（多＋空）')}<span class="fl" style="margin-left:10px">方向</span>${fchip('side', 'long', '做多')}${fchip('side', 'short', '做空')}</div>`
    + `<div class="frow"><span class="fl">时间级别</span>${['1H', '4H', '1D'].map((k) => fchip('tf', k, k)).join('')}<span class="fl" style="margin-left:10px">指标</span><button type="button" class="fch ${f.strong ? 'on' : ''}" data-pstrong="1">只看含「强」指标</button></div>`;
  const gs = poolGroups();
  $('poolMeta').innerHTML = bt.updated ? `回测 ${esc(bt.updated.replace('T', ' ').replace('Z', ' UTC'))} · 约 6 年历史、扣成本、对照随机进场${bt.funding ? (bt.funding.src === 'deribit' ? ' · 合约计入 Deribit 资金费率' : ' · 合约按 0.01%/8h 资金费率估算') : ''} · ${gs.length} 组 · ${gs.reduce((n, g) => n + g.m.length, 0)} 个组合` : '';
  if (!S.bt) return;
  $('poolList').innerHTML = gs.length ? gs.map((g) => {
    const b = g.best; const open = S.poolOpen.has(g.key); const shown = open ? g.m : g.m.slice(0, 3);
    const mark = g.change === 'up' ? '<span class="up">本周升级</span>' : g.change === 'down' ? '<span class="dn">本周降级</span>' : g.change === 'new' ? '<span class="nw">新进</span>' : '';
    const core = ['dir', 'ent'].map((r) => `<span class="core"><i>${ROLE_ZH[r]}</i>${esc(mName(b, r))}${modExtra(b, r)}</span>`).join('');
    return `<section class="glass pGroup"><div class="pgHead">${b.mkt === 'fut' ? chip('b', '合约') + sideChip(b) : chip('n', '现货')}<b>${esc(g.name)}</b>${chip(TIER[Object.keys(TIER).find((k) => TIER[k][2] === g.rank)][1], '最高 ' + TIER[Object.keys(TIER).find((k) => TIER[k][2] === g.rank)][0])}${mark}<span class="grow"></span>${g.ready ? `<span class="small rd">${g.ready} 个共振就绪</span>` : ''}<span class="small muted">${g.m.length} 个组合</span></div>
      <div class="pgCore">${core}</div>
      <div class="pgList">${shown.map(poolMember).join('')}</div>
      ${g.m.length > 3 ? `<button type="button" class="more" data-pgrp="${esc(g.key)}">${open ? '收起' : `展开其他 ${g.m.length - 3} 个`}</button>` : ''}</section>`;
  }).join('') : '<div class="small muted">没有符合筛选的组合。</div>';
  poolPanel.sync();
}
// a chart panel: own timeframe + drawing of one strategy (used by the pool tab)
function makePanel(elId) {
  const P = { chart: null, series: null, bars: [], tf: '', lines: [], paths: [], s: null };
  P.sync = () => { if (!window.LightweightCharts || S.tab !== 'pool') return;
    if (!P.chart) {
      P.chart = LightweightCharts.createChart($(elId), { autoSize: true, layout: { background: { type: 'solid', color: 'rgba(0,0,0,0)' }, textColor: C.mut, fontFamily: 'Outfit, Noto Sans SC, sans-serif' },
        grid: { vertLines: { color: 'rgba(255,255,255,0.04)' }, horzLines: { color: 'rgba(255,255,255,0.06)' } }, rightPriceScale: { borderColor: 'rgba(255,255,255,0.08)' },
        timeScale: { borderColor: 'rgba(255,255,255,0.08)', timeVisible: true, secondsVisible: false, rightOffset: 14 }, crosshair: { mode: 0 },
        localization: { timeFormatter: (t) => jst(t, true), priceFormatter: (p) => num(p, 0) } });
      P.series = P.chart.addCandlestickSeries({ upColor: C.live, downColor: C.fear, borderVisible: false, wickUpColor: C.live, wickDownColor: C.fear });
    }
    const sel = ((S.bt || {}).pool || []).find((x) => x.key === S.poolSel);
    const tf = sel ? sel.tf : '4H';
    if (P.tf !== tf) P.load(tf); else P.draw();
  };
  P.load = async (tf) => {
    P.tf = tf; const [g, n] = { '1H': [3600, 1], '4H': [3600, 4], '1D': [86400, 1] }[tf];
    let bars = null;
    try { const r = await fetch(`https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=${g}`); if (!r.ok) throw 0; bars = (await r.json()).map((x) => [x[0], x[3], x[2], x[1], x[4], x[5]]).sort((p, q) => p[0] - q[0]); }
    catch (e) { try { bars = (await getJSON('candles_1h.json')).bars; if (g === 86400) bars = groupBars(bars, 86400); } catch (e2) { bars = null; } }
    if (!bars || !bars.length) return;
    P.bars = n > 1 ? groupBars(bars, g * n) : bars;
    P.series.setData(P.bars.map((b) => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] })));
    P.chart.timeScale().fitContent(); P.draw();
  };
  P.draw = () => {
    if (!P.series) return;
    P.lines.forEach((l) => P.series.removePriceLine(l)); P.lines = [];
    P.paths.forEach((x) => P.chart.removeSeries(x)); P.paths = [];
    const lv = ((S.web || {}).pool_live || {})[S.poolSel];
    const sx = ((S.bt || {}).pool || []).find((x) => x.key === S.poolSel) || {};
    $('poolChartTitle').textContent = lv ? `${sx.mkt === 'fut' ? '合约' + (sx.side === 'short' ? '做空' : '做多') : '现货'} · ${sx.group_name} · ${P.tf}` : `点任意组合，在这里画出进场、止损、止盈（${P.tf}）`;
    if (!lv || !P.bars.length) return;
    const line = (p, color, title, style = 2, w = 1) => P.lines.push(P.series.createPriceLine({ price: p, color, lineWidth: w, lineStyle: style, axisLabelVisible: true, title }));
    line(lv.entry, C.blu, '进场', 0, 2); line(lv.stop, C.fear, '止损', 0, 2); line(lv.tp[0], C.live, '止盈 1', 0); line(lv.tp[1], C.live, '止盈 2', 0);
    const sec = { '1H': 3600, '4H': 14400, '1D': 86400 }[P.tf]; const t0 = P.bars[P.bars.length - 1][0]; const p0 = P.bars[P.bars.length - 1][4]; const T = (k) => t0 + k * sec;
    const mk = (color, style) => P.chart.addLineSeries({ color, lineWidth: 2, lineStyle: style, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
    const main = mk(C.live, 2); main.setData([{ time: t0, value: p0 }, { time: T(3), value: lv.c1.p }, { time: T(6), value: lv.c2.p }, { time: T(10), value: lv.tp[0] }, { time: T(14), value: lv.tp[1] }]);
    const sh = lv.side === 'short';
    main.setMarkers([{ time: T(3), position: sh ? 'aboveBar' : 'belowBar', color: C.yel, shape: 'circle', text: '① ' + lv.c1.t }, { time: T(6), position: sh ? 'belowBar' : 'aboveBar', color: C.live, shape: 'circle', text: '② ' + lv.c2.t }]);
    const br = mk(C.fear, 1); br.setData([{ time: T(3), value: lv.c1.p }, { time: T(8), value: lv.branch.p }]);
    br.setMarkers([{ time: T(8), position: sh ? 'aboveBar' : 'belowBar', color: C.fear, shape: 'square', text: '分叉：' + lv.branch.t }]);
    P.paths.push(main, br);
  };
  return P;
}
const poolPanel = makePanel('poolChart');

// ---------------------------------------------------------------- header / tabs / banner
function renderHeader() {
  const [tone, text] = mainStatus(); const t = TONE[tone];
  const word = { g: '绿色', y: '黄色', r: '红色', n: '灰色' }[tone];
  $('statusPill').style.cssText = `background:${t[1]};color:${t[0]}`;
  $('statusPill').innerHTML = `<span class="d"></span>${word} · ${esc(text)}`;
  const age = S.web ? (Date.now() / 1000 - S.web.ts) / 60 : 0;
  const stale = S.web && age > 20;
  const left = Math.max(0, Math.round((S.nextPoll - Date.now()) / 1000));
  const fp = $('freshPill');
  fp.style.cssText = `background:${stale ? TONE.y[1] : TONE.g[1]};color:${stale ? C.yel : C.live}`;
  // data is collected every 5 minutes; count down to the next expected update
  let nextTxt = '';
  if (S.web && !stale) {
    const next = S.web.ts + 300 + 30;
    const rem = Math.round(next - Date.now() / 1000);
    nextTxt = !S.set.auto ? ' · 自动刷新已关' : rem > 0 ? ` · 下次 ${jst(next)} · <span class="mono">${Math.floor(rem / 60)}:${String(rem % 60).padStart(2, '0')}</span>` : ' · 更新中…';
  }
  const ht = healthTone();
  fp.innerHTML = `<span class="d"${ht === 'r' || ht === 'y' ? ` style="background:${TONE[ht][0]}"` : ''}></span>` + (S.web ? (stale ? `数据 ${Math.round(age)} 分钟未更新` : `数据 ${jst(S.web.ts)}`) : '读取中…') + nextTxt + (S.errs.length ? ' · ⚠ ' + esc(S.errs.join(',')) : '');
  fp.title = (ht === 'r' ? '系统状态有异常，点开查看。' : ht === 'y' ? '系统状态有提醒，点开查看。' : '点开查看系统状态。') + '数据每 5 分钟采集一次；页面每分钟检查一次' + (S.set.auto ? `，${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} 后再检查` : '（自动刷新已关）');
  renderCalPill();
  $('soundLabel').textContent = S.set.sound ? '声音开' : '声音关';
  $('btnSound').classList.toggle('off', !S.set.sound);
}
// one-row tab strip: smooth sideways scroll, edge fades + arrows only when it overflows, active tab kept in view
const tabStrip = {
  shown: null,
  html: '',
  at: 0,
  el: () => $('tabs'),
  arrows() {
    const el = this.el(); const w = $('tabsWrap'); if (!el || !w) return;
    const l = el.scrollLeft > 2, r = el.scrollLeft + el.clientWidth < el.scrollWidth - 2;
    w.classList.toggle('fadeL', l); w.classList.toggle('fadeR', r);
    document.querySelector('.tabArrow.l').hidden = !l; document.querySelector('.tabArrow.r').hidden = !r;
  },
  reveal() {
    const el = this.el(); const b = el && el.querySelector('.tab.on'); if (!b) return;
    const r = b.getBoundingClientRect(), er = el.getBoundingClientRect();
    const x = el.scrollLeft + (r.left - er.left) - (el.clientWidth - r.width) / 2;
    el.scrollTo({ left: Math.max(0, x), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  },
  page(dir) { this.at = 0; const el = this.el(); el.scrollBy({ left: dir * Math.max(120, el.clientWidth * 0.7), behavior: 'smooth' }); },
};
(() => {
  const el = $('tabs');
  el.addEventListener('scroll', () => tabStrip.arrows(), { passive: true });
  el.addEventListener('touchstart', () => { tabStrip.at = 0; }, { passive: true }); // the user scrolls by hand: stop auto-revealing
  // a plain mouse wheel scrolls the strip sideways while the pointer is over it
  el.addEventListener('wheel', (e) => {
    if (el.scrollWidth <= el.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
    e.preventDefault(); tabStrip.at = 0; el.scrollBy({ left: e.deltaY, behavior: 'auto' });
  }, { passive: false });
  window.addEventListener('resize', () => tabStrip.arrows());
  // mouse: press and drag sideways like a touch screen, with a short glide after release;
  // a drag (moved > 5 px) swallows the click that follows, so no tab opens by accident
  let drag = null, glide = 0, eatClick = false;
  const canDrag = () => el.classList.toggle('canDrag', el.scrollWidth > el.clientWidth + 2);
  new MutationObserver(canDrag).observe(el, { childList: true }); window.addEventListener('resize', canDrag);
  el.addEventListener('pointerdown', (e) => {
    if (e.pointerType !== 'mouse' || e.button !== 0 || el.scrollWidth <= el.clientWidth) return;
    cancelAnimationFrame(glide); el.style.scrollBehavior = '';
    drag = { x: e.clientX, left: el.scrollLeft, moved: false, v: 0, t: performance.now(), lx: e.clientX, id: e.pointerId };
  });
  el.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.x;
    if (!drag.moved && Math.abs(dx) < 5) return;
    if (!drag.moved) { drag.moved = true; tabStrip.at = 0; el.classList.add('dragging'); el.style.scrollBehavior = 'auto'; el.setPointerCapture(e.pointerId); }
    el.scrollLeft = drag.left - dx;
    const now = performance.now(), dt = now - drag.t;
    if (dt > 0) { drag.v = 0.8 * ((drag.lx - e.clientX) / dt) + 0.2 * drag.v; drag.t = now; drag.lx = e.clientX; }
  });
  const end = (e) => {
    if (!drag || (e && e.pointerId !== drag.id)) return;
    const d = drag; drag = null;
    if (!d.moved) return;
    eatClick = true; setTimeout(() => { eatClick = false; }, 0);
    el.classList.remove('dragging');
    let v = performance.now() - d.t > 80 ? 0 : d.v * 16; // px per frame; a pause before release = no glide
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) v = 0;
    const step = () => { if (Math.abs(v) < 0.5) { el.style.scrollBehavior = ''; return; } el.scrollLeft += v; v *= 0.92; glide = requestAnimationFrame(step); };
    glide = requestAnimationFrame(step);
  };
  el.addEventListener('pointerup', end); el.addEventListener('pointercancel', end);
  el.addEventListener('click', (e) => { if (eatClick) { e.stopPropagation(); e.preventDefault(); eatClick = false; } }, true);
  el.addEventListener('dragstart', (e) => e.preventDefault());
  // the strip's width settles after the header re-renders: keep the just-chosen tab in view meanwhile
  if (window.ResizeObserver) new ResizeObserver(() => { tabStrip.arrows(); if (Date.now() - tabStrip.at < 3000) tabStrip.reveal(); }).observe(el);
})();

// ---------------------------------------------------------------- system health (web.json "health", written by collect)
function healthItems() {
  const h = S.web && S.web.health; if (!h) return null;
  const now = Date.now() / 1000; const ago = (ts) => { if (!ts) return '无记录'; const m = Math.round((now - ts) / 60); return `${jst(ts)}（${m < 90 ? m + ' 分钟' : m < 2880 ? Math.round(m / 60) + ' 小时' : Math.round(m / 1440) + ' 天'}前）`; };
  const items = [];
  const gap = (h.collect || {}).gap_min, errs = (h.collect || {}).errors || [], slow = (h.collect || {}).slow24 || [];
  const dataAge = (now - S.web.ts) / 60;
  items.push(['采集', dataAge > 30 || (gap || 0) >= 30 ? 'r' : errs.length ? 'y' : 'g',
    `每 5 分钟 · 最近 ${jst(S.web.ts)}${slow.length ? ` · 24 小时内 ${slow.length} 次较慢${slow[slow.length - 1].stopped.length ? `（最近一次跳过 ${esc(slow[slow.length - 1].stopped.join(', '))}）` : ''}` : ''}${gap != null ? ` · 上次间隔 ${gap} 分钟` : ''}${errs.length ? ` · 失败来源：${esc(errs.join(', '))}` : ' · 数据源全部正常'}`]);
  const ai = h.ai || {}; const chk = ai.last_check;
  const aiTone = !chk || now - chk > 4 * 3600 ? 'r' : ai.last_ok === false || ai.today_fail ? 'y' : 'g';
  items.push(['AI 分析', aiTone, `最近检查 ${ago(chk)} · 最近调用模型 ${ago(ai.last_ai)}${ai.last_ok === false ? ' · 上次失败' : ''}`]);
  const rate = ai.today_hourly ? Math.round(ai.today_skip / ai.today_hourly * 100) : 0;
  items.push(['今日用量', ai.today_fail ? 'y' : 'g', `每小时检查 ${ai.today_hourly || 0} 次，跳过 ${ai.today_skip || 0} 次（${rate}%）· Sonnet ${ai.today_sonnet || 0} 次 · Opus ${ai.today_opus || 0} 次 · 折算约 $${(ai.today_usd || 0).toFixed(2)}${ai.today_fail ? ` · 失败 ${ai.today_fail} 次` : ''}`]);
  const v = h.verify || {}; const bl = v.backlog || [], pd = v.pending || [];
  items.push(['🔴 核实', bl.length ? 'y' : 'g', `${bl.length ? `等待核实 ${bl.map((n) => '#' + n).join(' ')}` : '没有积压'}${pd.length ? ` · 待定（AI 复查中，7 天无动静自动结案）${pd.map((n) => '#' + n).join(' ')}` : ''} · 最近核实 ${ago(ai.last_verify)}`]);
  const bt = (h.backtest || {}).updated; const btAge = bt ? (now - Date.parse(bt.replace(/T(\d\d:\d\d)Z$/, 'T$1:00Z')) / 1000) / 86400 : null;
  items.push(['回测', btAge == null || btAge > 8 ? 'y' : 'g', bt ? `每周一 03:17 · 最近 ${esc(bt)}` : '尚无结果']);
  const wf = h.workflows || {}; const names = Object.keys(wf);
  if (names.length) {
    const bad = names.filter((n) => wf[n].c && !['success', 'skipped', 'cancelled'].includes(wf[n].c));
    items.push(['GitHub Actions', bad.length ? 'r' : 'g', names.map((n) => `<a href="${esc(wf[n].url || '#')}" target="_blank" rel="noopener noreferrer">${esc(n)}</a> ${wf[n].c === 'success' ? '✓' : wf[n].c === 'cancelled' ? '略过' : '✗ ' + esc(wf[n].c || '')}`).join(' · ')]);
  }
  return items;
}
function healthTone() {
  const it = healthItems(); if (!it) return 'n';
  return it.some((x) => x[1] === 'r') ? 'r' : it.some((x) => x[1] === 'y') ? 'y' : 'g';
}
function healthHtml() {
  const it = healthItems();
  if (!it) return '<div class="small muted" style="padding:8px 0">等下一次采集写入系统状态…</div>';
  return it.map(([k, t, v]) => `<div class="hlRow"><span class="d" style="background:${TONE[t][0]}"></span><span>${k}</span><span class="v">${v}</span></div>`).join('');
}

function renderTabs() {
  const tabs = [['main', '看板', mainStatus()], ['sig', '交易信号', sigStatus()], ['usdt', 'USDT 危机', usdtStatus()], ['old', '中本聪 / 远古钱包', oldStatus()], ['whale', '大户跟单', ['b', '模拟中']], ['pool', '策略池', poolStatus()]];
  const tabHtml = tabs.map(([id, label, [tone, st]]) => {
    const c = TONE[tone][0];
    return `<button type="button" class="tab ${S.tab === id ? 'on' : ''} ${tone === 'r' ? 'red' : ''}" data-tab="${id}" aria-pressed="${S.tab === id}"><span class="d" style="background:${c};box-shadow:0 0 8px ${c}"></span>${label}<span class="st" style="color:${c}">${esc(st)}</span></button>`;
  }).join('');
  // unchanged: keep the DOM so a smooth scroll is not interrupted; changed right after a tab switch: scroll again
  let redo = false;
  if (tabStrip.html !== tabHtml) { tabStrip.html = tabHtml; $('tabs').innerHTML = tabHtml; redo = Date.now() - tabStrip.at < 3000; }
  document.querySelector('.tabHome').classList.toggle('on', S.tab === 'main');
  if (tabStrip.shown !== S.tab) { tabStrip.shown = S.tab; tabStrip.at = Date.now(); tabStrip.reveal(); } else if (redo) tabStrip.reveal();
  tabStrip.arrows();
  ['main', 'sig', 'usdt', 'old', 'whale', 'pool'].forEach((id) => { $('view-' + id).hidden = S.tab !== id; });
  const ua = unackedSat();
  $('aurora').className = 'aurora' + (ua.length ? ' alarm' : '');
  $('satBanner').innerHTML = ua.length ? (() => {
    const e = ua[ua.length - 1]; const v = (S.verified || {})[e.txid];
    return `<div class="banner" role="alert"><span class="ldot on" style="background:${C.red};box-shadow:0 0 10px ${C.red}"></span><b>中本聪钱包异动</b>
      <span class="x">${jst(e.ts)} 区块 #${num(e.h)}：区块 #${num(e.ph)} 的挖矿奖励 ${num(e.btc, 2)} BTC 被花费（共 ${ua.length} 笔未确认）。${v ? `AI 核实：${esc(v.verdict)}${v.verdict === '待定' ? '，7 天无动静自动结案' : ''}` : 'Opus 正在核实，确认前视为未证实。'}</span>
      <span class="grow"></span><button type="button" class="btn" data-go="old">查看详情</button><button type="button" class="btn warn" data-ack="1">已知晓</button></div>`;
  })() : '';
}

// ---------------------------------------------------------------- main: price box
function renderPrice() {
  const w = S.web; if (!w) return;
  setPrice(live.price && Date.now() / 1000 - live.ts < 120 ? live.price : w.price);
  $('changes').innerHTML = [['1h', w.ch1h], ['24h', w.ch24h], ['7d', w.ch7d]].map(([k, v]) => `<div><div class="k">${k}</div><div class="v" style="color:${updown(v)}">${sgn(v)}</div></div>`).join('')
    + (w.low30 ? `<div><div class="k">30 日低</div><div class="v" style="color:${C.yel}">${num(w.low30.p)}</div></div>` : '');
  $('zoneDist').innerHTML = ['A', 'B', 'C'].map((z) => {
    const [lo, hi] = w.zones[z]; const inz = w.price >= lo && w.price <= hi;
    const d = w.price > hi ? pct(hi, w.price) : w.price < lo ? pct(lo, w.price) : null;
    return `<div title="${w.price > hi ? '价格需要再跌这么多才到区间上沿' : ''}"><div class="k">${z} 区 · ${num(lo / 1000)}–${num(hi / 1000)}k</div><div class="v" style="color:${inz ? C.live : z === 'A' ? C.fear : C.mut}">${inz ? '已进入' : (w.price > hi ? '还差 ' : '高于 ') + sgn(d)}</div></div>`;
  }).join('');
  const f = w.flows || {};
  const rg = REGIMES[S.feed && S.feed.regime];
  const sig = (S.feed && S.feed.signals) || [];
  const [ut, us] = usdtStatus(); const [ot] = oldStatus();
  const pills = [];
  if (rg) pills.push(chip(rg.tone, rg.label + (S.feed.regime === 'range' && S.feed.range ? ` ${num(S.feed.range.lo)}–${num(S.feed.range.hi)}` : '')));
  if (sig.length) pills.push(chip('g', `${rg ? rg.title.slice(0, 2) : '趋势'}信号 ${sig.filter((s) => s.ok).length}/${sig.length}`));
  if (f.fg != null) pills.push(chip(f.fg <= 25 ? 'f' : f.fg >= 75 ? 'g' : 'n', `${f.fg <= 25 ? '恐慌' : f.fg >= 75 ? '贪婪' : '情绪'} ${f.fg}`));
  pills.push(chip(ut, 'USDT ' + us));
  pills.push(chip(ot === 'r' ? 'r' : 'g', ot === 'r' ? '中本聪 异动' : '中本聪 静默'));
  $('statusPills').innerHTML = pills.join('');
}
const ref = { utc: null, jst: null };
async function loadDayOpen() {
  try {
    const r = await fetch('https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=3600', { cache: 'no-store' });
    const bars = await r.json();
    const now = Date.now() / 1000;
    const utc0 = Math.floor(now / 86400) * 86400;
    const jst0 = Math.floor((now + 9 * 3600) / 86400) * 86400 - 9 * 3600;
    const at = (t) => { const b = bars.find((x) => x[0] === t); return b ? b[3] : null; };
    ref.utc = at(utc0) ?? ref.utc; ref.jst = at(jst0) ?? ref.jst;
  } catch (e) { /* keep the last values */ }
}
function priceRef() {
  const w = S.web;
  if (S.set.priceRef === '东京 0 点') return [ref.jst, '东京 0 点开盘价'];
  if (S.set.priceRef === '24 小时前') return [w && w.price && w.ch24h != null ? w.price / (1 + w.ch24h / 100) : null, '24 小时前的价格'];
  return [ref.utc, '日开（UTC 0 点 / 东京 9 点）'];
}
function setPrice(p) {
  if (p == null) return;
  const s = num(p, 2); const i = s.lastIndexOf('.');
  const el = $('price');
  el.innerHTML = '$' + esc(s.slice(0, i)) + `<span class="dec">${esc(s.slice(i))}</span>`;
  const [base, label] = priceRef();
  const up = base ? p >= base : null;
  el.style.color = up == null ? '' : up ? C.live : C.fear;
  el.style.textShadow = up == null ? '' : `0 0 30px ${up ? 'rgba(124,245,211,0.35)' : 'rgba(255,107,154,0.35)'}`;
  el.title = base ? `基准：${label} ${num(base, 2)} · ${sgn(pct(p, base), 2)}（可在设置里改）` : '';
}

// ---------------------------------------------------------------- main: AI card + events
function cellColor(c) {
  if (/高于|距/.test(c.v)) return C.live;
  if (c.k === '下一节点') return C.yel;
  return C.tx;
}
function renderAI() {
  const reps = (S.feed && S.feed.reports) || [];
  const r = reps[0];
  const box = $('aiCard');
  if (!r) { box.innerHTML = '<div class="small muted">还没有分析记录（下一次 :33 的 AI 巡检后出现）。</div>'; return; }
  const tone = LV_TONE[r.level] || 'n';
  const op = (r.cells || []).find((c) => c.k === '操作');
  const isNew = r.ts === S.newTs;
  box.style.background = isNew ? S.set.hl : '';
  const sk = S.feed.skipped;
  const older = [];
  if (sk && +sk.ts > +r.ts) older.push({ t: sk.time, skip: true, x: sk.reason });
  reps.slice(1).forEach((m, i) => older.push({ i: i + 1, t: m.time, d: m.date, lv: m.level, x: `${KIND[m.kind] || m.kind || ''} · ${m.why || (m.cells && m.cells[0] ? m.cells[0].v : '')}` }));
  const shown = older.slice(0, 20);
  box.innerHTML = `<div class="aiHead"><span class="aiTime">${esc(r.time)}</span>${chip(tone, r.level || '—')}${isNew ? '<span class="new">NEW</span>' : ''}<span class="grow"></span><span class="small muted">${esc(KIND[r.kind] || r.kind || '')} · ${esc(String(r.model || '').replace('claude-', '').replace(/-\d.*$/, '').replace(/^./, (c) => c.toUpperCase()))}</span></div>
    <div class="aiTitle">${esc(op ? op.v : (r.title || ''))}</div>
    ${r.why ? `<div class="aiWhy"><span style="color:${TONE[tone][0]}">为什么是这个级别：</span>${esc(r.why)}</div>` : ''}
    <div class="cells">${(r.cells || []).map((c) => `<div class="cell"><div class="k">${esc(c.k)}</div><div class="v" style="color:${cellColor(c)}">${esc(c.v)}</div><div class="s">${esc(c.sub)}</div></div>`).join('')}</div>
    <div class="older">
    <div class="fit" data-max="4">${shown.map((o) => `<button type="button" class="oRow fr" ${o.skip ? 'disabled' : `data-hist="${o.i}"`} title="${esc(o.x)}"><span class="t">${esc(o.t)}</span>${o.skip ? '<span class="chip" style="border:1px dashed rgba(255,255,255,0.25);color:var(--mut)">跳过</span>' : chip(LV_TONE[o.lv] || 'n', o.lv || '—')}<span class="x">${esc(o.x)}</span></button>`).join('')}</div>${reps.length > 1 ? `<button type="button" class="more" data-hist="1">全部消息（共 ${reps.length} 条）›</button>` : ''}</div>`;
}
function evHtml(e, idx) {
    const v = eventVerdict(e);
    const c = v && ['排除', '结案'].includes(v.verdict) ? C.mut : e.c === '🔴' ? C.red : e.c === '🟡' ? (e.code === 'H' ? C.vio : e.code === 'CAL' ? C.blu : C.yel) : C.mut;
    const vt = v ? { '排除': ['已排除', 'n'], '结案': ['已结案', 'n'], '待定': ['待定', 'y'], '属实': ['属实', 'r'] }[v.verdict] : null;
    const vtag = vt ? ' ' + chip(vt[1], 'AI ' + vt[0], v.note) : (e.c === '🔴' && e.issue ? ' ' + chip('b', 'AI 核实中') : '');
    const lk = e.tx ? ` <a href="https://mempool.space/tx/${esc(e.tx)}" target="_blank" rel="noopener noreferrer" class="small">交易 ↗</a>` : '';
    return `<div class="ev"><span class="t">${jst(e.ts)}</span><span class="d" style="background:${c};box-shadow:0 0 8px ${c}"></span><span class="et"${v && v.verdict === '排除' ? ' style="color:var(--mut)"' : ''}><span class="clamp" title="${esc(e.text)}">${esc(e.text)}</span>${vtag}${lk}${v && v.note ? `<div class="note">${esc(v.note)}</div>` : ''}</span>${idx != null ? `<button type="button" class="det" data-evd="${idx}">详情 ›</button>` : ''}</div>`;
}
function renderEvents() {
  const ev = ((S.web && S.web.events24h) || []).slice().reverse();
  S.evList = ev;
  $('events').innerHTML = ev.length ? ev.slice(0, 40).map((e, j) => evHtml(e, j).replace('<div class="ev">', '<div class="ev fr">')).join('') : '<div class="small muted">24 小时内没有触发提醒。</div>';
  const mb = $('evMore');
  mb.hidden = ev.length <= 1;
  mb.textContent = `全部提醒（共 ${ev.length} 条）›`;
  mb.dataset.more = 'events';
}

// ---------------------------------------------------------------- main: card deck
const DECK = [['voice', '公开言论'], ['crypto', '密码学'], ['sig', '交易信号'], ['usdt', 'USDT'], ['usg', '政府持仓'], ['flow', '资金流'], ['whale', '大户'], ['old', '远古钱包'], ['macro', '宏观'], ['inst', '机构'], ['miner', '矿工']];
const DKEYS = DECK.map((d) => d[0]);
const ACC = { voice: '#9C7CFF', crypto: '#79C0FF', sig: '#7CF5D3', usdt: '#4FD1C5', usg: '#FFD27A', flow: '#FF6B9A', whale: '#B794FF', old: '#FFB86B', macro: '#FFD27A', inst: '#79C0FF', miner: '#FF6B9A' };
// stacking order: the front card, then the cards after it in tab order
const deckOrder = () => { const i = Math.max(0, DKEYS.indexOf(S.deckFront)); return DKEYS.slice(i).concat(DKEYS.slice(0, i)); };
function rssItems(topic) {
  return (((S.web && S.web.news) || {})[topic] || []).map((n) => ({ ts: n.ts, t: jst(n.ts, true), lv: '低', text: n.zh || n.title, en: n.zh ? n.title : '', src: n.src, url: n.link, rss: true }));
}
function mergeNews(ai, rss) {
  return (ai || []).map((n) => Object.assign({ ai: true }, n)).concat(rss).sort((a, b) => (b.ts || 0) - (a.ts || 0));
}
function newsItem(n) {
  return `<div class="item"><div class="meta"><span class="mono" style="color:var(--tx)">${esc(n.t || (n.ts ? jst(n.ts, true) : ''))}</span>${n.rss ? chip('n', '媒体') : chip('v', 'AI')}<span class="grow"></span>${link(n.url, n.src)}</div><div class="tx"${n.en ? ` title="${esc(n.en)}" style="cursor:help"` : ''}>${esc(n.text)}</div></div>`;
}
// short positions liquidate as price rises (fuel for a squeeze), longs as it falls; bucket by 2,000
// where woken old coins went, from the AI verification notes: only coins sent to an exchange are bearish
function oldDest(evs) {
  if (!evs.length) return '';
  const n = { ex: 0, mig: 0, unk: 0 };
  evs.forEach((e) => { const v = (S.verified || {})[e.txid] || {}; const t = v.note || ''; if (/交易所/.test(t) && !/未进|没有进|不是.*交易所/.test(t)) n.ex += e.btc; else if (/新地址|迁移|换新|保管/.test(t)) n.mig += e.btc; else n.unk += e.btc; });
  const cell = (k, v, c, d) => `<div><div class="k">${k}</div><div class="v" style="color:${c}">${num(v, 0)}</div><div class="small" style="color:${c}">${d}</div></div>`;
  return `<div class="box3">${cell('进交易所', n.ex, n.ex ? C.fear : C.mut, '↓ 卖压')}${cell('转新地址', n.mig, n.mig ? C.live : C.mut, '迁移 · 中性')}${cell('去向未核实', n.unk, C.mut, '等 AI 核实')}</div>`;
}
function liqMap(ws, price) {
  if (!price) return '';
  const B = 2000; const up = new Map(), dn = new Map();
  ws.forEach((x) => { const p = x.btc; if (!p || !p.liq) return; const k = Math.floor(p.liq / B) * B; const m = p.szi < 0 && p.liq > price ? up : p.szi > 0 && p.liq < price ? dn : null; if (m) m.set(k, (m.get(k) || 0) + Math.abs(p.szi)); });
  const rows = [...[...up].sort((a, b) => a[0] - b[0]).slice(0, 3).reverse().map((r) => [r, C.live, '空单']), ...[...dn].sort((a, b) => b[0] - a[0]).slice(0, 2).map((r) => [r, C.fear, '多单'])];
  if (!rows.length) return '';
  const mx = Math.max(...rows.map(([r]) => r[1]));
  return '<div class="cardSub">爆仓价分布（前 20 大户）</div>' + rows.map(([[k, v], c, side]) => `<div class="liqRow"><span class="mono">${num(k)}–${num(k + B)}</span><span class="bar"><span style="width:${Math.max(4, (v / mx) * 100)}%;background:${c};box-shadow:0 0 8px ${c}"></span></span><span class="small" style="color:${c}">${side} ${num(v, 0)}</span></div>`).join('')
    + '<div class="small muted" style="margin:4px 0 8px">价格上方是空单爆仓价：涨到那里会连环平仓推高价格。</div>';
}
const resRow = (n, v) => v == null ? `<div class="row"><span class="n">${n}</span><span class="resTag">预留 · 待接入</span></div>` : row(n, String(v));
const row = (n, v, c) => `<div class="row"><span class="n">${n}</span><span class="v" style="color:${c || C.tx}">${esc(v)}</span></div>`;
const head = (title, sub, extra) => `<div class="cardHead"><b>${title}</b><span class="small muted">${sub || ''}</span><span class="grow"></span>${extra || ''}</div>`;
function ring(v) {
  const circ = 2 * Math.PI * 52; const col = v <= 25 ? C.fear : v >= 75 ? C.live : C.yel;
  const label = v <= 25 ? '极度恐慌' : v <= 45 ? '恐慌' : v < 55 ? '中性' : v < 75 ? '贪婪' : '极度贪婪';
  return `<svg viewBox="0 0 130 130" width="108" height="108" role="img" aria-label="恐慌贪婪指数 ${v}"><circle cx="65" cy="65" r="52" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="10"></circle><circle cx="65" cy="65" r="52" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${(circ * v / 100).toFixed(1)} ${circ.toFixed(1)}" transform="rotate(-90 65 65)" style="filter:drop-shadow(0 0 6px ${col})"></circle><text x="65" y="72" text-anchor="middle" fill="${C.tx}" font-size="34" font-family="Outfit" font-weight="600">${v}</text><text x="65" y="92" text-anchor="middle" fill="${C.mut}" font-size="10">${label}</text></svg>`;
}
function cardHtml(k) {
  const w = S.web || {}; const f = w.flows || {}; const fd = S.feed || {};
  if (k === 'sig') {
    const I = sigInfo(); const { up, dn } = nearLevels(); const top = stratList()[0];
    const lvTxt = (arr, c) => arr.length ? arr.map((x, j) => j ? `<span class="muted">· ${num(x.p)}</span>` : `<b class="mono" style="color:${c}">${num(x.p)}</b>`).join(' ') : '<span class="muted">—</span>';
    return `<div class="cardHead"><b>交易信号</b>${I.name ? chip(I.tone, I.name) : chip('n', '等待判断')}<span class="grow"></span>${I.aiMatch ? '<span class="small" style="color:var(--live)">AI ✓ 量化一致</span>' : ''}</div>`
      + `<div class="box2"><div><div class="k">↓ 止跌</div><div class="v" style="color:${I.nD >= 3 ? C.live : I.nD ? C.yel : C.tx}">${I.e ? I.nD + ' / 6' : '—'}</div></div><div><div class="k">↑ 上攻</div><div class="v" style="color:${I.nU >= 4 ? C.live : I.nU ? C.yel : C.tx}">${I.e ? I.nU + ' / 6' : '—'}</div></div></div>`
      + `<div class="row"><span class="n">优势策略</span><span class="v">${top ? esc(top.name) + ` <span class="muted">${probTxt(top)}</span>` : '<span class="muted">—</span>'}</span></div>`
      + `<div class="row"><span class="n">压力</span><span class="v">${lvTxt(up, C.fear)}</span></div><div class="row"><span class="n">支撑</span><span class="v">${lvTxt(dn, C.live)}</span></div>`
      + '<button type="button" class="more" data-tab="sig">查看详细 ›</button>'
      + '<div class="cardSub">历史</div><div class="fit" data-max="3">' + sigHistory().slice(0, 4).map((h) => histRow(h).replace('class="oRow"', 'class="oRow fr"')).join('') + '</div>';
  }
  if (k === 'flow') {
    const fgl = { 'Extreme Fear': '极度恐慌', Fear: '恐慌', Neutral: '中性', Greed: '贪婪', 'Extreme Greed': '极度贪婪' }[f.fg_label] || f.fg_label || '';
    return head('资金流与情绪', '每 5 分钟')
      + (f.fg != null ? `<div style="display:flex;align-items:center;gap:16px;margin:2px 0 6px">${ring(f.fg)}<div class="small muted" style="line-height:1.8">alternative.me <b style="color:var(--tx)">${f.fg}</b> ${esc(fgl)}${f.cmc_fg != null ? `<br>CoinMarketCap <b style="color:var(--tx)">${f.cmc_fg}</b>` : ''}</div></div>` : '')
      + row('资金费率 · Deribit（8h）', f.frd == null ? '—' : sgn(f.frd * 100, 4), f.frd == null ? C.tx : f.frd < 0 ? C.fear : C.live)
      + row('资金费率 · Hyperliquid（1h）', f.frh == null ? '—' : sgn(f.frh * 100, 4), f.frh == null ? C.tx : f.frh < 0 ? C.fear : C.live)
      + row('未平仓 OI 24h', sgn(f.oi24h), updown(f.oi24h))
      + row('DVOL', f.dvol == null ? '—' : num(f.dvol, 1) + (f.dvol24h != null ? `（24h ${sgn(f.dvol - f.dvol24h, 1, '')}）` : ''), f.dvol >= 80 ? C.yel : C.tx)
      + row('Coinbase 溢价（参考）', sgn(f.cbp, 3), updown(f.cbp))
      + row('USDT 流通量 24h', sgn(f.usdt_d1, 2), updown(f.usdt_d1))
      + resRow('期权偏度 25Δ · Deribit', (w.reserved || {}).skew)
      + (() => { const c = (w.reserved || {}).cme; if (!c) return resRow('CME 对冲基金净头寸 · 每周', null);
        const t = (n) => `${n >= 0 ? '净多' : '净空'} ${num(Math.abs(n))} 张`;
        return row(`CME 对冲基金 · ${c.date.slice(5)}`, `${t(c.net)}（4 周前 ${t(c.net_4w)}）`, Math.abs(c.net) < Math.abs(c.net_4w) ? C.live : C.fear); })()
      + resRow('ETF 净流量', (w.reserved || {}).etf_net) + resRow('交易所净流入 / 流出', (w.reserved || {}).exch_net);
  }
  if (k === 'macro') {
    const nx = calList().find((e) => e.ts > Date.now() / 1000); const m = (w.reserved || {}).macro || {};
    const mr = (n, x, suf, inv) => x ? row(`${n} · ${x.date.slice(5)}`, `${num(x.v, 2)}${suf}（5 日 ${x.ch5 >= 0 ? '+' : ''}${num(x.ch5, 2)}）`, (x.ch5 > 0) !== !!inv ? C.fear : C.live) : resRow(n, null);
    return head('宏观', '日程 · 利率 · 美元')
      + (nx ? `<div class="hl"><b>下个节点</b>　${esc(nx.name)} · ${calDate(nx.ts)}（${untilTxt(nx.ts - Date.now() / 1000)}）</div>` : '<div class="small muted">日程表为空。</div>')
      + mr('美债 10 年殖利率', m.us10y, '%') + mr('美元指数（广义）', m.dxy, '')
      + '<div class="small muted" style="margin-top:8px;line-height:1.6">殖利率和美元走强通常压制 BTC（红），走弱偏利多（绿）。来源：FRED 公开数据。</div>'
      + '<button type="button" class="more" data-more="cal">全部节点 ›</button>';
  }
  if (k === 'inst') {
    const x = (w.reserved || {}).inst;
    if (!x) return head('机构与企业', 'SEC 8-K') + resRow('提及比特币的 8-K（7 天）', null) + resRow('持币公司被迫卖出', null) + '<div class="small muted" style="margin-top:8px;line-height:1.6">SEC 拒绝 GitHub 服务器的请求，暂时没有免费稳定的来源；上市公司买币 / 卖币的消息由每小时 AI 从新闻里解读。</div>';
    return head('机构与企业', 'SEC 8-K · 7 天') + `<div class="big">${num(x.n7d)} <small>份 8-K 提及比特币</small></div>`
      + (x.latest || []).map((l) => `<div class="row"><span class="n">${esc(l.name)}</span><span class="v small muted">${esc((l.date || '').slice(5))}</span></div>`).join('')
      + '<div class="small muted" style="margin-top:8px;line-height:1.6">上市公司重大事项公告里提到比特币的（买币、卖币、融资买币都会出现），点开看是哪种由 AI 每小时解读。来源：SEC EDGAR。</div>';
  }
  if (k === 'miner') {
    const x = (w.reserved || {}).miner;
    if (!x) return head('矿工', 'mempool.space') + resRow('挖矿收益 hashprice', null) + resRow('全网算力 7 日变化', null) + resRow('下次难度调整', null);
    return head('矿工', 'mempool.space') + `<div class="big" style="color:${x.hashprice < 35 ? C.fear : C.tx}">$${num(x.hashprice, 2)} <small>/ PH / 天</small></div>`
      + row('全网算力', `${num(x.hashrate_eh, 1)} EH/s（7 日 ${sgn(x.hashrate_7d)}）`, updown(x.hashrate_7d))
      + row('下次难度调整', `${sgn(x.diff_next, 2)}${x.diff_eta ? ' · ' + jst(x.diff_eta, true).slice(0, 5) : ''}`, updown(-x.diff_next))
      + '<div class="small muted" style="margin-top:8px;line-height:1.6">挖矿收益过低时矿工被迫卖币或关机；算力大跌＝矿工投降，常见于底部附近。</div>';
  }
  if (k === 'whale') {
    const ws = w.whales || []; const price = live.price || w.price;
    const hev = (w.events24h || []).filter((e) => e.code === 'H').slice(-1)[0];
    return head('大户持仓', `Hyperliquid 资金榜 · ${ws.length} 个`, '')
      + liqMap(ws, price)
      + (hev ? `<div class="hl"><b>最新动作</b> · ${jst(hev.ts)} ${esc(hev.text.replace(/^大户[：:]\s*/, ''))}</div>` : '')
      + (ws.length ? '<div class="fit" data-max="5">' + ws.map((x) => {
        const p = x.btc;
        if (!p) return `<div class="wRowS fr"><div class="a"><span class="grow">${esc(x.label)}</span><span class="small muted">无 BTC 仓位</span></div></div>`;
        const long = p.szi > 0; const dist = p.liq && price ? pct(p.liq, price) : null;
        return `<div class="wRowS fr"><div class="a"><span class="grow" style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(x.label)}</span>${chip(long ? 'g' : 'f', (long ? '多 ' : '空 ') + (p.lev || '?') + 'x')}<span class="mono" style="font-size:15px;width:64px;text-align:right">${num(Math.abs(p.szi), 1)}</span><span class="mono small" style="width:70px;text-align:right;color:${updown(p.upnl)}">${usd(p.upnl)}</span></div>
          <div class="b">入场 ${num(p.entry)} · 爆仓 ${p.liq ? num(p.liq) : '—'}${dist != null ? `（${sgn(dist)}）` : ''} · 账户 $${num((x.acct || 0) / 1e6, 1)}M · <a href="https://hyperbot.network/trader/${esc(x.addr)}" target="_blank" rel="noopener noreferrer">${esc(x.addr.slice(0, 6) + '…' + x.addr.slice(-4))} ↗</a></div></div>`;
      }).join('') + '</div><button type="button" class="more fitMore" data-go-whale="1" data-tpl="还有 {n} 个大户 · 打开大户跟单 ›" data-zero="打开大户跟单 ›" data-always="1"></button>' : '<div class="small muted">还没有数据（下一次采集后出现）。</div>');
  }
  if (k === 'voice') {
    const ai = (fd.voices_news || []).slice().sort((a, b) => (b.ts || 0) - (a.ts || 0))[0];
    const rss = (w.voices || []).slice(0, 12);
    return head('公开言论', '中文翻译 · 悬停看英文原文')
      + (ai ? `<div class="hl"><b>AI 解读</b>　${esc(ai.text)} ${link(ai.url, ai.src)}</div>` : '')
      + (rss.length ? '<div class="fit" data-max="4">' + rss.map((v) => `<div class="item fr"><div class="meta"><b style="color:var(--tx)">${esc(v.who[0] || '')}</b>${v.tag ? `<span>${esc(v.tag)}</span>` : ''}<span class="grow"></span><span class="mono">${jst(v.ts, true)}</span></div><div class="tx"${v.zh ? ` title="${esc(v.title)}" style="cursor:help"` : ''}>${esc(v.zh || v.title)}</div>${link(v.link, v.src)}</div>`).join('') + '</div>' : '<div class="small muted">7 天内没有抓到相关报道。</div>');
  }
  if (k === 'usdt') {
    const [ut, us] = usdtStatus();
    const hist = (w.usdt_hist || []).filter((x) => x[1]);
    let spark = '';
    if (hist.length > 1) {
      const lo = Math.min(0.994, ...hist.map((x) => x[1])), hi = Math.max(1.001, ...hist.map((x) => x[1]));
      const t0 = hist[0][0], t1 = hist[hist.length - 1][0];
      const X = (t) => ((t - t0) / Math.max(1, t1 - t0)) * 300, Y = (v) => 66 - ((v - lo) / (hi - lo)) * 62;
      spark = `<svg viewBox="0 0 300 70" width="100%" height="70" preserveAspectRatio="none" role="img" aria-label="USDT 7 天走势"><line x1="0" x2="300" y1="${Y(0.995).toFixed(1)}" y2="${Y(0.995).toFixed(1)}" stroke="${C.fear}" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"></line><polyline fill="none" stroke="${C.live}" stroke-width="2" vector-effect="non-scaling-stroke" points="${hist.map((x) => X(x[0]).toFixed(1) + ',' + Y(x[1]).toFixed(1)).join(' ')}"></polyline></svg><div class="small muted" style="margin-bottom:6px">7 天 · 虚线 0.995 是警戒线</div>`;
    }
    return head('USDT', '锚定与流通量', chip(ut, us))
      + `<div class="big">${f.usdt_px == null ? '—' : '$' + Number(f.usdt_px).toFixed(4)}</div>` + spark
      + row('流通市值', f.usdt_mc == null ? '—' : '$' + num(f.usdt_mc / 1e9, 1) + 'B')
      + row('流通量 24h', sgn(f.usdt_d1, 2), updown(f.usdt_d1))
      + row('流通量 7d', sgn(f.usdt_d7, 2), updown(f.usdt_d7))
      + (() => {
        const news = mergeNews(fd.usdt_news, rssItems('usdt'));
        return `<div class="cardSub">相关消息</div>`
          + (news.length ? '<div class="fit" data-max="4">' + news.slice(0, 12).map((n) => newsItem(n).replace('class="item"', 'class="item fr"')).join('') + '</div>'
            : '<div class="small muted">7 天内没有 USDT / 稳定币相关报道。</div>')
          + '<button type="button" class="more fitMore" data-tab="usdt" data-tpl="还有 {n} 条 · 打开 USDT 页签 ›" data-zero="打开 USDT 页签 ›" data-always="1">打开 USDT 页签 ›</button>';
      })();
  }
  if (k === 'old') {
    const evs = (S.chain && S.chain.events) || []; const now = Date.now() / 1000;
    const e24 = evs.filter((e) => e.ts >= now - 86400); const [ot, os] = oldStatus();
    const sat = satEvents(); const ua = unackedSat();
    const last = evs.slice().sort((a, b) => b.ts - a.ts)[0]; const lv = last && (S.verified || {})[last.txid];
    return head('远古钱包', S.chain ? `链上扫描 #${num(S.chain.height)}` : '', chip(ot, os))
      + oldDest(e24)
      + `<div class="box2" style="margin:8px 0"><div><div class="k">24h 苏醒</div><div class="v" style="color:${e24.length ? C.yel : C.tx}">${num(e24.reduce((a, e) => a + e.btc, 0), 0)} BTC</div></div><div><div class="k">中本聪</div><div class="v" style="color:${ua.length ? C.red : C.live}">${ua.length ? '异动' : sat.length ? '已知晓' : '静默'}</div></div></div>`
      + (last ? `<div class="item"><div class="meta"><span class="mono" style="color:var(--tx)">${jst(last.ts, true)}</span>${chip('y', num(last.btc, last.btc < 100 ? 2 : 0) + ' BTC')}${lv ? chip(['排除', '结案'].includes(lv.verdict) ? 'n' : 'y', 'AI ' + lv.verdict) : ''}<span class="grow"></span><a href="https://mempool.space/tx/${esc(last.txid)}" target="_blank" rel="noopener noreferrer">交易 ↗</a></div><div class="tx">最近一笔：区块 #${num(last.ph)}（${last.year} 年）的币被花费${lv && lv.note ? '。' + esc(lv.note) : ''}</div></div>` : '<div class="small muted">30 天内没有远古币被花费。</div>')
      + '<button type="button" class="more" data-tab="old">打开远古钱包页签 ›</button>';
  }
  if (k === 'usg') {
    const us = w.usg || []; const total = us.reduce((a, x) => a + x.btc, 0);
    const out = (w.events24h || []).some((e) => e.code === 'G' && e.c === '🔴');
    return head('美国政府持仓', `${us.length} 个已知没收地址`, us.length ? chip(out ? 'r' : 'g', out ? '24h 有转出' : '24h 无转出') : '')
      + (us.length ? `<div class="big">${num(total)} <small>BTC</small></div>` + us.map((a) => `<div class="row"><span class="n">${esc(a.label)}</span><span class="v" style="color:${a.btc ? C.tx : C.mut}">${num(a.btc)}</span><a href="https://mempool.space/address/${esc(a.addr)}" target="_blank" rel="noopener noreferrer" aria-label="在 mempool 查看">↗</a></div>`).join('')
        + '<div class="small muted" style="margin-top:8px;line-height:1.6">地址来自 Arkham 等公开标注，不是全部政府持仓。转出 ≥ 1 BTC 立即发邮件；流入 ≥ 100 BTC 记黄色提醒。</div>' : '<div class="small muted">还没有数据。</div>');
  }
  if (k === 'crypto') {
    const c = fd.crypto; const LV = { '无': ['g', '无新消息'], A4: ['y', 'A4 新传言'], A3: ['y', 'A3 值得知道'], A2: ['g', 'A2 利好'], A1: ['r', 'A1 紧急'] }[c && c.level];
    const items = mergeNews(fd.crypto_news, rssItems('crypto')).slice(0, 10);
    return head('密码学资讯', '量子威胁 / secp256k1', LV ? chip(LV[0], LV[1]) : chip('n', '等待分析'))
      + `<div class="hl" style="background:rgba(255,255,255,0.05)"><b>AI 摘要</b>　${esc(c ? c.summary : '每小时 AI 巡检会在这里写最新结论。')}${c && c.ts ? `<span class="small muted">（${jst(c.ts, true)}）</span>` : ''}</div>`
      + '<div class="fit" data-max="4">' + items.map((n) => newsItem(n).replace('<div class="item">', '<div class="item fr">')).join('') + '</div>';
  }
  return '';
}
function deckSig(k) {
  const w = S.web || {}; const fd = S.feed || {};
  const lastTs = (arr) => Math.max(0, ...(arr || []).map((x) => x.ts || 0));
  switch (k) {
    case 'sig': { const e = w.engine || {}; return (e.regime || fd.regime || '') + [...(e.down || []), ...(e.up || [])].map((s) => (s.ok ? 1 : 0)).join('') + ((e.strategies || [])[0] || {}).id; }
    case 'whale': return String(lastTs((w.events24h || []).filter((e) => e.code === 'H')));
    case 'voice': return String(Math.max(lastTs(w.voices), lastTs(fd.voices_news)));
    case 'usdt': return usdtStatus()[1] + lastTs(fd.usdt_news) + '|' + lastTs(rssItems('usdt'));
    case 'old': return String(lastTs(S.chain && S.chain.events));
    case 'usg': return String(Math.round(((w.usg || []).reduce((a, x) => a + x.btc, 0))));
    case 'crypto': return ((fd.crypto || {}).level || '') + lastTs(fd.crypto_news) + '|' + lastTs(rssItems('crypto'));
    default: return '';
  }
}
function updateDeck() {
  if (!S.web) return;
  const keys = DECK.map((d) => d[0]);
  if (!S.deckFront) S.deckFront = DKEYS.includes(store.get('deckFront')) ? store.get('deckFront') : DKEYS[0];
  const sigs = {}; keys.forEach((k) => { sigs[k] = deckSig(k); });
  if (!S.deckSeen) { S.deckSeen = sigs; store.set('deckSeen', sigs); }
  const fresh = keys.filter((k) => k !== 'flow' && sigs[k] && S.deckSeen[k] !== sigs[k] && !S.deckUnread.includes(k));
  S.deckSigs = sigs;
  if (fresh.length) {
    S.deckUnread = S.deckUnread.concat(fresh);
    S.deckFront = fresh[0];
    restartRotation();
  }
}
function markRead(k) {
  S.deckUnread = S.deckUnread.filter((x) => x !== k);
  S.deckSeen = Object.assign({}, S.deckSeen, { [k]: S.deckSigs[k] });
  store.set('deckSeen', S.deckSeen);
}
function renderDeck() {
  if (!S.deckFront) return;
  const order = deckOrder();
  const name = (k) => DECK.find((d) => d[0] === k)[1];
  $('chips').innerHTML = DECK.map(([k]) => {
    const un = S.deckUnread.includes(k);
    return `<button type="button" class="dchip ${order[0] === k ? 'on' : ''} ${un ? 'un' : ''}" data-card="${k}" aria-pressed="${order[0] === k}">${esc(name(k))}${un ? '<span class="pip" aria-label="有更新"></span>' : ''}</button>`;
  }).join('');
  const deck = $('deck');
  if (!deck.children.length) deck.innerHTML = DECK.map(([k]) => `<article class="dcard" data-k="${k}" style="--acc:${ACC[k]}" aria-label="${esc(name(k))}"><div class="bar"></div><div class="body"></div></article>`).join('');
  [...deck.children].forEach((el) => {
    const k = el.dataset.k; const i = order.indexOf(k);
    const body = el.querySelector('.body'); const html = cardHtml(k);
    if (body._html !== html) { body.innerHTML = html; body._html = html; }
    el.classList.toggle('un', S.deckUnread.includes(k));
    el.style.transform = i === 0 ? 'translateY(0) scale(1)' : i <= 2 ? `translateY(${-16 * i}px) scale(${1 - 0.05 * i})` : 'translateY(-40px) scale(0.86)';
    el.style.opacity = i === 0 ? 1 : i === 1 ? 0.55 : i === 2 ? 0.3 : 0;
    el.style.zIndex = 20 - i;
    el.style.pointerEvents = i === 0 ? 'auto' : 'none';
    el.style.filter = i === 0 ? 'none' : 'blur(1px)';
    el.setAttribute('aria-hidden', i === 0 ? 'false' : 'true');
  });
  const n = S.deckUnread.length;
  $('deckInfo').textContent = (n ? `${n} 张有更新，优先轮播` : '全部已读') + (+S.set.rotate ? ` · 每 ${S.set.rotate} 秒切换` : ' · 自动轮播已关');
}
let rotTimer = null;
function restartRotation() {
  clearInterval(rotTimer);
  const sec = +S.set.rotate || 0;
  const pb = $('progBar'); pb.classList.remove('run');
  if (!sec) return;
  rotTimer = setInterval(rotate, sec * 1000);
  pb.style.animationDuration = sec + 's'; void pb.offsetWidth; pb.classList.add('run');
}
function rotate() {
  if (!S.deckFront || document.hidden || S.tab !== 'main') return restartRotation();
  const seen = S.deckFront;
  if (S.deckUnread.includes(seen)) markRead(seen);
  const rest = deckOrder().slice(1);
  S.deckFront = rest.find((k) => S.deckUnread.includes(k)) || rest[0];
  store.set('deckFront', S.deckFront);
  renderDeck(); fitAll(); restartRotation();
}
function bringFront(k) {
  S.deckFront = k; markRead(k); store.set('deckFront', k);
  renderDeck(); fitAll(); restartRotation();
}

// ---------------------------------------------------------------- chart
let chart = null, candleSeries = null, volSeries = null, priceLines = [], lastBars = [];
const IVS = { '15m': 900, '1H': 3600, '6H': 21600, '1D': 86400 };
function initChart() {
  if (!window.LightweightCharts) { $('chartMsg').textContent = '图表库加载失败'; return; }
  chart = LightweightCharts.createChart($('chart'), {
    autoSize: true,
    layout: { background: { type: 'solid', color: 'rgba(0,0,0,0)' }, textColor: C.mut, fontFamily: 'Outfit, Noto Sans SC, sans-serif' },
    grid: { vertLines: { color: 'rgba(255,255,255,0.04)' }, horzLines: { color: 'rgba(255,255,255,0.06)' } },
    rightPriceScale: { borderColor: 'rgba(255,255,255,0.08)' },
    timeScale: { borderColor: 'rgba(255,255,255,0.08)', timeVisible: true, secondsVisible: false,
      tickMarkFormatter: (t, type) => { const s = jst(t, true); return type < 3 ? s.slice(0, 5) : s.slice(6); } },
    crosshair: { mode: 0, vertLine: { color: 'rgba(255,255,255,0.3)', labelBackgroundColor: '#2a1f55' }, horzLine: { color: 'rgba(255,255,255,0.3)', labelBackgroundColor: '#2a1f55' } },
    localization: { timeFormatter: (t) => jst(t, true), priceFormatter: (p) => num(p, 2) },
  });
  candleSeries = chart.addCandlestickSeries({
    upColor: C.live, downColor: C.fear, borderVisible: false, wickUpColor: C.live, wickDownColor: C.fear,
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
  volSeries.setData(S.layers.vol ? bars.map((b) => ({ time: b[0], value: b[5], color: b[4] >= b[1] ? 'rgba(124,245,211,0.25)' : 'rgba(255,107,154,0.25)' })) : []);
  const lb = bars[bars.length - 1];
  live.bar = { time: lb[0], open: lb[1], high: lb[2], low: lb[3], close: lb[4], vol: lb[5] };
  applyLines();
}
function applyLines() {
  if (!candleSeries || !S.web) return;
  priceLines.forEach((l) => candleSeries.removePriceLine(l)); priceLines = [];
  const add = (price, color, title, style) => priceLines.push(candleSeries.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }));
  if (S.layers.alerts) [38500, 35000, 30000].forEach((p) => add(p, C.fear, '限价 ' + num(p), 2));
  if (S.layers.low && S.web.low30) add(S.web.low30.p, C.yel, '30 日低', 1);
}
function drawOverlay() {
  const ov = $('overlay');
  if (!candleSeries || !S.web || !S.layers.zones || S.tab !== 'main') { if (ov.innerHTML && !S.layers.zones) ov.innerHTML = ''; return; }
  const op = { A: 0.16, B: 0.10, C: 0.07 };
  const w = chart.priceScale('right').width();
  const H = ov.clientHeight;
  let html = '';
  ['A', 'B', 'C'].forEach((z) => {
    const [lo, hi] = S.web.zones[z];
    let y1 = candleSeries.priceToCoordinate(hi), y2 = candleSeries.priceToCoordinate(lo);
    if (y1 == null || y2 == null) return;
    y1 = Math.max(-2, y1); y2 = Math.min(H + 2, y2);
    if (y2 <= 0 || y1 >= H) return;
    html += `<div class="band" style="top:${y1}px;height:${Math.max(0, y2 - y1)}px;right:${w}px;background:rgba(255,107,154,${op[z]})"><span style="color:${C.fear}">${z} 区 ${num(lo)}–${num(hi)}</span></div>`;
  });
  if (ov.innerHTML !== html) ov.innerHTML = html;
}
function renderChartBar() {
  $('ivBtns').innerHTML = Object.keys(IVS).map((k) => `<button type="button" class="${S.set.iv === k ? 'on' : ''}" data-iv="${k}">${k}</button>`).join('');
  const L = [['zones', '区间'], ['alerts', '限价线'], ['low', '30 日低'], ['vol', '成交量']];
  $('layerBtns').innerHTML = L.map(([k, n]) => `<button type="button" class="${S.layers[k] ? 'on' : ''}" data-layer="${k}" aria-pressed="${!!S.layers[k]}">${n}</button>`).join('');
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
    if (bucket > live.bar.time) live.bar = { time: bucket, open: live.bar.close, high: price, low: price, close: price, vol: 0 };
    else if (bucket === live.bar.time) { live.bar.high = Math.max(live.bar.high, price); live.bar.low = Math.min(live.bar.low, price); live.bar.close = price; }
    live.bar.vol += size;
    candleSeries.update({ time: live.bar.time, open: live.bar.open, high: live.bar.high, low: live.bar.low, close: price });
    if (S.layers.vol) volSeries.update({ time: live.bar.time, value: live.bar.vol, color: price >= live.bar.open ? 'rgba(124,245,211,0.25)' : 'rgba(255,107,154,0.25)' });
  }
  if (S.tab === 'main') setPrice(price);
  if (S.tab === 'sig') sigTick(price, t);
  if (S.tab === 'pool' && poolPanel.series && poolPanel.bars.length) { const b = poolPanel.bars[poolPanel.bars.length - 1]; b[4] = price; b[2] = Math.max(b[2], price); b[3] = Math.min(b[3], price); poolPanel.series.update({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] }); }
  const ld = $('liveDot'); ld.classList.add('on'); ld.title = '实时 · ' + jst(t);
}

// ---------------------------------------------------------------- USDT view
function renderUsdt() {
  const f = S.web && S.web.flows; if (!f) return;
  const [tone, text] = usdtStatus(); const t = TONE[tone];
  const desc = { g: '价格贴近 1 美元，没有赎回压力。', y: '有轻微偏离或消息面风险，继续观察。', r: '已触发警戒：按计划把暂时用不到的 B、C 区资金换成 USDC 或法币。', n: '' }[tone];
  $('usdtHero').style.cssText = `background:${t[1]};border-color:${t[0]}55`;
  $('usdtHero').innerHTML = `<span class="dot" style="background:${t[0]};box-shadow:0 0 12px ${t[0]}"></span><span class="h" style="color:${t[0]}">${esc(text)}</span><span style="color:var(--tx2);font-size:14px">${esc(desc)}</span><span class="grow"></span><span class="small muted">更新 ${jst(S.web.ts)}</span>`;
  const K = (k, v, s, c) => `<div class="kc"><span class="k">${k}</span><span class="v" style="color:${c || C.tx}">${esc(v)}</span><span class="s">${esc(s)}</span></div>`;
  $('usdtCards').innerHTML = [
    K('USDT 价格', f.usdt_px == null ? '—' : '$' + Number(f.usdt_px).toFixed(4), '低于 0.995 立即发邮件', f.usdt_px < 0.995 ? C.red : f.usdt_px < 0.999 ? C.yel : C.live),
    K('流通量 24h', sgn(f.usdt_d1, 2), f.usdt_d1_abs == null ? '减少超过 1.2% 立即发邮件' : `${f.usdt_d1_abs >= 0 ? '+' : '−'}${num(Math.abs(f.usdt_d1_abs) / 1e8, 1)} 亿美元`, (f.usdt_d1 || 0) <= -1.2 ? C.red : updown(f.usdt_d1)),
    K('流通量 7d', sgn(f.usdt_d7, 2), 'DefiLlama', updown(f.usdt_d7)),
    K('流通市值', f.usdt_mc == null ? '—' : '$' + num(f.usdt_mc / 1e9, 1) + 'B', '美元'),
    K('AI 风险判断', (S.feed && S.feed.usdt_level) || '—', '每小时分析给出', TONE[LV_TONE[S.feed && S.feed.usdt_level] || 'n'][0]),
  ].join('');
  const hist = (S.web.usdt_hist || []).filter((x) => x[1]);
  const box = $('usdtChart');
  if (hist.length < 2) { box.innerHTML = '<div class="chartMsg">数据积累中…</div>'; } else {
    const lo = Math.min(0.9945, ...hist.map((x) => x[1])) - 0.0003, hi = Math.max(1.0005, ...hist.map((x) => x[1])) + 0.0002;
    const t0 = hist[0][0], t1 = hist[hist.length - 1][0];
    const X = (t) => ((t - t0) / Math.max(1, t1 - t0)) * 1000, Y = (v) => ((hi - v) / (hi - lo)) * 220;
    const pts = hist.map((x) => `${X(x[0]).toFixed(1)},${Y(x[1]).toFixed(1)}`).join(' ');
    box.innerHTML = `<svg viewBox="0 0 1000 220" preserveAspectRatio="none" width="100%" height="100%" role="img" aria-label="USDT 7 天价格">
      <defs><linearGradient id="ug" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${C.live}" stop-opacity="0.25"/><stop offset="1" stop-color="${C.live}" stop-opacity="0"/></linearGradient></defs>
      <rect x="0" y="${Y(0.995)}" width="1000" height="${220 - Y(0.995)}" fill="rgba(255,107,107,.07)"></rect>
      <line x1="0" x2="1000" y1="${Y(1)}" y2="${Y(1)}" stroke="rgba(255,255,255,0.12)" vector-effect="non-scaling-stroke"></line>
      <line x1="0" x2="1000" y1="${Y(0.999)}" y2="${Y(0.999)}" stroke="${C.yel}" stroke-dasharray="6 6" stroke-opacity="0.6" vector-effect="non-scaling-stroke"></line>
      <line x1="0" x2="1000" y1="${Y(0.995)}" y2="${Y(0.995)}" stroke="${C.fear}" stroke-dasharray="6 6" vector-effect="non-scaling-stroke"></line>
      <polygon points="0,220 ${pts} 1000,220" fill="url(#ug)"></polygon>
      <polyline fill="none" stroke="${C.live}" stroke-width="2.5" vector-effect="non-scaling-stroke" points="${pts}"></polyline></svg>
      <span class="small" style="position:absolute;right:6px;top:calc(${(Y(0.999) / 220 * 100).toFixed(1)}% - 18px);color:${C.yel}">0.999</span>
      <span class="small" style="position:absolute;right:6px;top:calc(${(Y(0.995) / 220 * 100).toFixed(1)}% - 18px);color:${C.fear}">0.995 警戒线</span>
      <span class="small mono muted" style="position:absolute;left:6px;top:2px">${hi.toFixed(4)}</span><span class="small mono muted" style="position:absolute;left:6px;bottom:4px">${lo.toFixed(4)}</span>
      <div class="vline" hidden></div><div class="hdot" hidden></div><div class="tip" hidden></div>`;
    box._hover = { hist, X, Y };
    if (!box._bound) {
      box._bound = true;
      box.addEventListener('pointermove', (ev) => {
        const h = box._hover; if (!h) return;
        const r = box.getBoundingClientRect();
        const fx = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)) * 1000;
        let best = h.hist[0];
        for (const p of h.hist) if (Math.abs(h.X(p[0]) - fx) < Math.abs(h.X(best[0]) - fx)) best = p;
        const px = (h.X(best[0]) / 1000) * r.width, py = (h.Y(best[1]) / 220) * r.height;
        const vl = box.querySelector('.vline'), dt = box.querySelector('.hdot'), tp = box.querySelector('.tip');
        vl.hidden = dt.hidden = tp.hidden = false;
        vl.style.left = px + 'px'; dt.style.left = px + 'px'; dt.style.top = py + 'px';
        const c = best[1] < 0.995 ? C.red : best[1] < 0.999 ? C.yel : C.live;
        tp.innerHTML = `<div class="mono" style="font-size:16px;color:${c}">$${best[1].toFixed(4)}</div><div class="muted">${jst(best[0], true)}</div>`;
        const tw = tp.offsetWidth;
        tp.style.left = (px + 12 + tw > r.width ? px - 12 - tw : px + 12) + 'px';
        tp.style.top = Math.max(0, Math.min(r.height - 48, py - 24)) + 'px';
      });
      box.addEventListener('pointerleave', () => box.querySelectorAll('.vline,.hdot,.tip').forEach((e) => { e.hidden = true; }));
    }
  }
  const news = mergeNews(S.feed && S.feed.usdt_news, rssItems('usdt'));
  $('usdtNews').innerHTML = (news.length ? news.slice(0, S.usdtShown).map((n) => `<div class="news"><div class="meta"><span class="t">${esc(n.t || (n.ts ? jst(n.ts, true) : ''))}</span>${n.rss ? chip('n', '媒体') : chip('v', 'AI · ' + (n.lv || '低'))}<span class="grow"></span>${link(n.url, n.src)}</div><div class="x"${n.en ? ` title="${esc(n.en)}" style="cursor:help"` : ''}>${esc(n.text)}</div></div>`).join('') : '<div class="small muted">7 天内没有 USDT / 稳定币相关报道。</div>')
    + (news.length > S.usdtShown ? `<button type="button" class="more" data-more="usdt">更早消息（还有 ${news.length - S.usdtShown} 条）</button>` : '');
}

// ---------------------------------------------------------------- old wallets view
function oldItems() {
  const evs = (S.chain && S.chain.events) || [];
  return evs.map((e) => {
    const sat = isSat(e); const v = (S.verified || {})[e.txid];
    return { ts: e.ts, hot: sat, tag: sat ? (v && v.verdict === '待定' ? ['y', '疑似中本聪 · AI 待定'] : v && v.verdict === '属实' ? ['r', '疑似中本聪 · AI 属实'] : ['r', '疑似中本聪 · AI 核实中']) : v ? ['n', 'AI ' + v.verdict] : ['n', e.label.replace(/（.*?）/, '')],
      amt: num(e.btc, e.btc < 100 ? 2 : 0) + ' BTC', text: `区块 #${num(e.ph)}（${e.year} 年）的币于区块 #${num(e.h)} 被花费` + (v && v.note ? `。核实：${v.note}` : ''),
      links: `<a href="https://mempool.space/tx/${esc(e.txid)}" target="_blank" rel="noopener noreferrer">交易 ↗</a> <a href="https://blockstream.info/tx/${esc(e.txid)}" target="_blank" rel="noopener noreferrer" class="small">备用 ↗</a>` };
  }).concat(((S.feed && S.feed.old_news) || []).map((n) => ({ ts: n.ts, tag: ['v', 'AI 新闻'], amt: '', text: n.text, links: link(n.url, n.src) })))
    .sort((a, b) => (b.ts || 0) - (a.ts || 0));
}
function renderOld() {
  const c = S.chain; const now = Date.now() / 1000;
  $('scanInfo').innerHTML = c
    ? `<span class="dot" style="background:${now - (c.updated || 0) < 1800 ? C.live : C.yel};box-shadow:0 0 8px currentColor"></span><span style="color:var(--tx)">区块扫描器</span><span class="mono">已扫描至 #${num(c.height)} · ${jst(c.updated || 0, true)}</span><span>解析每个新区块，识别 P2PK 花费；疑似中本聪的由 Opus 自动核实</span>${(c.gaps || []).length ? `<span style="color:${C.yel}">有 ${c.gaps.length} 段区块因落后被跳过</span>` : ''}`
    : '<span class="dot" style="background:var(--mut)"></span><span>扫描器还没有数据</span>';
  const evs = (c && c.events) || [];
  const nonSat = evs.filter((e) => !isSat(e));
  const e24 = nonSat.filter((e) => e.ts >= now - 86400);
  const btc24 = e24.reduce((a, e) => a + e.btc, 0), btc30 = nonSat.reduce((a, e) => a + e.btc, 0);
  const big = nonSat.reduce((m, e) => (!m || e.btc > m.btc ? e : m), null);
  $('oldChip').innerHTML = e24.length ? chip('y', `24h ${e24.length} 笔`) : chip('g', '24h 无异动');
  const K = (k, v, s, col) => `<div class="kc"><span class="k">${k}</span><span class="v" style="color:${col || C.tx}">${esc(v)}</span><span class="s">${esc(s)}</span></div>`;
  $('oldCards').innerHTML = [
    K('24h 花费', e24.length + ' 笔', 'P2PK 花费', e24.length ? C.yel : C.live),
    K('24h 苏醒', num(btc24, 0) + ' BTC', '远古币被移动'),
    K('30 天苏醒', num(btc30, 0) + ' BTC', nonSat.length + ' 笔'),
    K('最大单笔 30d', big ? num(big.btc, 1) + ' BTC' : '—', big ? `${big.year} 年币 · ${jst(big.ts, true)}` : '—', big ? C.yel : C.tx),
  ].join('');
  const tip = c ? c.height : 0; const bars = [];
  const maxB = Math.max(50, ...nonSat.map((e) => e.btc));
  for (let h = tip - 143; h <= tip; h++) {
    const hit = evs.filter((e) => e.h === h);
    const sum = hit.reduce((a, e) => a + e.btc, 0);
    const red = hit.some(isSat);
    bars.push(`<span title="#${h}${sum ? ' · ' + num(sum, 2) + ' BTC' : ''}" style="height:${sum ? Math.max(12, Math.min(100, (sum / maxB) * 100)) + '%' : '3px'};background:${sum ? (red ? C.red : C.yel) : 'rgba(255,255,255,0.08)'}"></span>`);
  }
  $('blockBars').innerHTML = c ? bars.join('') : '';
  const sat = satEvents(); const ua = unackedSat();
  const sTone = ua.length ? 'r' : sat.length ? 'y' : 'g';
  $('satChip').innerHTML = chip(sTone, ua.length ? '红色 · 有地址被花费' : sat.length ? '已知晓的异动' : '绿色 · 静默');
  $('satCard').classList.toggle('alarm', ua.length > 0);
  const moved = new Set(sat.map((e) => e.prev)).size;
  $('satMoved').innerHTML = `<span style="color:${TONE[sTone][0]}">${moved}</span><span style="font-size:18px;color:var(--mut)"> / 22,000</span>`;
  $('satLeft').textContent = num(1096354 - sat.reduce((a, e) => a + e.btc, 0), 0) + ' BTC';
  const hitCells = new Set(sat.map((e) => Math.min(439, Math.floor((e.ph / SAT_MAX_H) * 440))));
  $('satGrid').innerHTML = Array.from({ length: 440 }, (_, i) => `<span class="${hitCells.has(i) ? 'hit' : ''}"></span>`).join('');
  $('satAlerts').innerHTML = sat.slice().reverse().map((e) => `<div class="alertBox"><span>${jst(e.ts, true)} 区块 #${num(e.h)}：区块 #${num(e.ph)} 的挖矿奖励 ${num(e.btc, 2)} BTC 被花费。可能是本人、私钥泄露或密钥被破解，需结合新闻判断。</span><a href="https://mempool.space/tx/${esc(e.txid)}" target="_blank" rel="noopener noreferrer">查看交易 ↗</a></div>`).join('');
  const all = oldItems(); const items = all.slice(0, S.oldShown);
  const [ot, os] = oldStatus();
  $('oldSideChip').innerHTML = chip(ot, os);
  $('oldSide').innerHTML = items.length ? items.map((n) => `<div class="oc ${n.hot ? 'hot' : ''}"><div class="top2"><span class="tm">${n.ts ? jst(n.ts, true) : ''}</span>${n.amt ? chip('y', n.amt) : ''}${chip(n.tag[0], n.tag[1])}<span class="grow"></span>${n.links}</div><div class="x"${n.en ? ` title="${esc(n.en)}" style="cursor:help"` : ''}>${esc(n.text)}</div></div>`).join('')
    + (all.length > S.oldShown ? `<button type="button" class="more" data-more="old">更早消息（还有 ${all.length - S.oldShown} 条）</button>` : '') : '<div class="small muted">30 天内没有远古币被花费。</div>';
}

// ---------------------------------------------------------------- whale copy-trading (paper)
const W_TYPE = { '方向性': 'g', '疑似对冲': 'y', '样本不足': 'n' };
const W_ACT = (a) => (a.startsWith('开多') || a === '反手多' ? 'g' : a.startsWith('开空') || a === '反手空' ? 'f' : a === '加仓' ? 'y' : a === '止损' ? 'r' : 'n');
const W_RES = { '跟入': 'v', '持仓中': 'b', '盈利': 'g', '亏损': 'r', '未跟': 'n' };
const usd = (x) => (x == null ? '—' : (x < 0 ? '−' : '+') + '$' + (Math.abs(x) >= 1e6 ? (Math.abs(x) / 1e6).toFixed(2) + 'M' : Math.abs(x) >= 1e3 ? (Math.abs(x) / 1e3).toFixed(1) + 'K' : Math.abs(x).toFixed(0)));
function wDays(p) { return p && p.start_ts ? Math.max(1, Math.ceil((Date.now() / 1000 - p.start_ts) / 86400)) : 0; }
function renderWhaleTab() {
  const D = S.whales;
  if (!D) { $('wHero').innerHTML = '<span class="small muted">还没有数据（下一次采集后出现）。</span>'; return; }
  const P = D.paper || {}, R = D.rules || {}, rows = D.stats || [];
  const days = wDays(P);
  $('wHero').style.cssText = `background:${TONE.b[1]};border-color:${C.blu}55`;
  $('wHero').innerHTML = `<span class="dot" style="background:${C.blu};box-shadow:0 0 10px ${C.blu}"></span><span class="h" style="color:${C.blu}">模拟中 · 不动真钱</span>
    <span style="color:var(--tx2);font-size:13px">观察期第 ${days} / 30 天（${jst(P.start_ts, true)} 起，起点 ${num(P.start_px)}）。先统计大户战绩，再用纸面账户按我们看到的价格跟单。</span><span class="grow"></span><span class="small muted">更新 ${jst(D.updated)}</span>`;
  const elig = rows.filter((r) => r.eligible).length, ready = rows.filter((r) => r.type).length;
  const kc = (k, v, sub, color) => `<div class="kc"><span class="k">${k}</span><span class="v" style="color:${color || C.tx}">${v}</span><span class="s">${sub}</span></div>`;
  $('wCards').innerHTML = kc('跟踪大户', `${rows.length} 个`, `已统计 ${ready} · 可跟 ${elig}`)
    + kc('纸面账户', '$' + num(P.equity), `起始 $${num(R.capital)} · 1x 不加杠杆`)
    + kc('跟单收益', sgn(P.ret, 2), '已扣滑点和手续费', updown(P.ret))
    + kc('同期持有 BTC', sgn(P.hold_ret, 2), '起点买入不动', updown(P.hold_ret))
    + kc('最大回撤', sgn(P.dd, 2), '纸面账户', P.dd <= -5 ? C.red : C.yel)
    + kc('模拟成交', `${P.n_trades || 0} 笔`, `胜 ${P.wins || 0} · 负 ${P.losses || 0} · 持仓中 ${(P.open || []).length}`);
  $('wFilter').innerHTML = ['全部', '方向性', '对冲 / 样本不足'].map((l) => `<button type="button" data-wf="${l}" class="${S.wf === l ? 'on' : ''}">${l}</button>`).join('');
  const show = rows.filter((r) => S.wf === '全部' || (S.wf === '方向性' ? r.type === '方向性' : r.type && r.type !== '方向性'));
  const order = { '方向性': 0, '样本不足': 1, '疑似对冲': 2 };
  show.sort((a, b) => (b.eligible ? 1 : 0) - (a.eligible ? 1 : 0) || (order[a.type] ?? 3) - (order[b.type] ?? 3) || (b.pnl30 || 0) - (a.pnl30 || 0));
  const headRow = '<div class="wRow head"><span>大户</span><span>BTC 仓位</span><span title="30 天已实现盈亏">30 天盈亏</span><span title="胜率（平仓次数）">胜率（平仓）</span><span>盈亏比</span><span>平均持仓</span><span>类型</span><span>跟单</span></div>';
  $('wTable').innerHTML = headRow + (show.length ? show.map((r) => {
    const p = r.pos, long = p && p.szi > 0;
    const posH = p ? `<span class="wc"><span class="mono" style="color:${long ? C.live : C.fear}">${long ? '多' : '空'} ${num(Math.abs(p.szi), 1)}</span><span class="small muted mono">@${num(p.entry)}${p.lev ? ` · ${p.lev}x` : ''}</span></span>` : '<span class="small muted">无仓位</span>';
    const hold = r.hold_h == null ? '—' : r.hold_h >= 48 ? (r.hold_h / 24).toFixed(1) + ' 天' : r.hold_h.toFixed(1) + ' 小时';
    const pending = !r.type;
    const follow = r.following ? chip('g', '跟单中' + (r.paper_pnl != null ? ' ' + usd(r.paper_pnl) : '')) : r.paper_pnl != null ? chip('n', '已平 ' + usd(r.paper_pnl)) : r.eligible ? chip('v', '可跟 · 等信号') : pending ? chip('n', '统计中') : chip('n', '不跟', r.why_not);
    return `<div class="wRow ${r.type && r.type !== '方向性' ? 'dim' : ''}">
      <span style="display:flex;flex-direction:column;gap:2px;min-width:0"><b style="font-size:13px;font-weight:500;white-space:nowrap">${esc(r.label)}</b><a class="small mono" href="https://hyperbot.network/trader/${esc(r.addr)}" target="_blank" rel="noopener noreferrer">${esc(r.addr.slice(0, 6) + '…' + r.addr.slice(-4))} ↗</a></span>
      <span>${posH}</span>
      <span class="mono" style="color:${updown(r.pnl30)}">${pending ? '…' : usd(r.pnl30)}</span>
      <span class="mono wc" title="${r.days != null ? '统计期约 ' + (r.days >= 1 ? Math.round(r.days) + ' 天' : Math.round(r.days * 24) + ' 小时') : ''}"><span>${r.win == null ? '—' : r.win + '%'}（${r.n == null ? '…' : r.n}）</span>${r.days != null && r.days < 29 ? `<span class="small muted">统计 ${r.days >= 1 ? Math.round(r.days) + ' 天' : Math.max(1, Math.round(r.days * 24)) + ' 小时'}</span>` : ''}</span>
      <span class="mono" style="color:${r.pf == null ? C.mut : r.pf >= 1.5 ? C.live : r.pf >= 1 ? C.tx : C.fear}">${r.pf == null ? '—' : r.pf >= 99 ? '无亏损' : r.pf}</span>
      <span class="mono muted">${hold}</span>
      <span style="display:flex;flex-direction:column;align-items:flex-start;gap:2px">${r.type ? chip(W_TYPE[r.type], r.type, r.reason) : chip('n', '统计中')}${r.reason ? `<span class="small muted" style="font-size:11px;line-height:1.3">${esc(r.reason)}</span>` : ''}</span>
      <span>${follow}</span></div>`;
  }).join('') : '<div class="small muted" style="padding:14px 20px">没有符合筛选的大户。</div>');
  const cv = P.curve || [];
  $('wLegend').innerHTML = `<span style="color:#f0a35e">━ 跟单</span>　<span style="color:${C.mut}">━ 同期持有 BTC</span>　<span style="color:${C.blu}">┅ 定投计划（A 区未触发，空仓）</span>`;
  if (cv.length >= 2) {
    const ys = cv.flatMap((c) => [c[1], c[2]]).concat([R.capital]);
    let lo = Math.min(...ys), hi = Math.max(...ys); const pad = (hi - lo) * 0.1 || R.capital * 0.01; lo -= pad; hi += pad;
    const t0 = cv[0][0], t1 = cv[cv.length - 1][0];
    const X = (t) => ((t - t0) / (t1 - t0 || 1)) * 1000, Y = (v) => 200 - ((v - lo) / (hi - lo)) * 200;
    const line = (i) => cv.map((c) => `${X(c[0]).toFixed(1)},${Y(c[i]).toFixed(1)}`).join(' ');
    $('wCurve').innerHTML = `<svg viewBox="0 0 1000 200" preserveAspectRatio="none" width="100%" height="100%" role="img" aria-label="纸面账户净值与同期持有对比" style="position:absolute;inset:0">
      <line x1="0" x2="1000" y1="${Y(R.capital)}" y2="${Y(R.capital)}" stroke="${C.blu}" stroke-dasharray="6 5" vector-effect="non-scaling-stroke"/>
      <polyline fill="none" stroke="${C.mut}" stroke-width="2" vector-effect="non-scaling-stroke" points="${line(2)}"/>
      <polyline fill="none" stroke="#f0a35e" stroke-width="2.5" vector-effect="non-scaling-stroke" points="${line(1)}"/></svg>
      <span class="mono small muted" style="position:absolute;left:10px;top:8px">${jst(t0, true)} 起 · $${num(R.capital)}</span>
      <span class="mono" style="position:absolute;right:10px;top:8px;font-size:13px;color:#f0a35e">$${num(P.equity)} · ${sgn(P.ret, 2)}</span>`;
  } else $('wCurve').innerHTML = '<div class="chartMsg">数据积累中（每小时记一个点）</div>';
  // entries from market-making accounts (logged before they were filtered out) are noise
  const log = (P.log || []).filter((a) => !/成交频繁|像做市/.test(a.ours || ''));
  $('wLog').innerHTML = log.length ? log.slice(0, S.wShown).map((a) => `<div class="wAct ${a.res === '跟入' ? 'hit' : ''}">
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px"><span class="mono" style="font-size:15px">${jst(a.ts, true)}</span><span style="font-size:13px">${esc(a.who)}</span>${chip(W_ACT(a.act), a.act)}<span class="mono" style="font-size:13px">${esc(a.detail)}</span><span class="grow"></span>${chip(W_RES[a.res] || 'n', a.res)}</div>
      <span class="small muted" style="line-height:1.55">${esc(a.ours)}</span></div>`).join('')
    : '<div class="small muted">还没有模拟成交。可跟的大户开新仓或反手时会出现第一笔。</div>';
  $('wMore').dataset.more = 'whale';
  $('wMore').hidden = log.length <= S.wShown;
  $('wMore').textContent = `更早记录（还有 ${Math.max(0, log.length - S.wShown)} 条）`;
  const pc = (x) => (x * 100).toFixed(x < 0.001 ? 3 : 2).replace(/\.?0+$/, '') + '%';
  $('wRules').innerHTML = [
    ['跟谁', `方向性、30 天已实现盈利、盈亏比 ≥ ${R.min_pf}；疑似对冲和样本不足的只统计`],
    ['进场', '开仓、反手，或空仓时它加仓 ≥ 25%；下一次采集（最多晚 5 分钟）按 Coinbase 价成交'],
    ['成本', `滑点 ${pc(R.slippage)} + 手续费 ${pc(R.fee)}，每笔进出都扣`],
    ['仓位', `每个大户 $${num(R.capital * R.per_whale)}，1x 不加杠杆，最多同时 ${Math.round(1 / R.per_whale)} 笔`],
    ['离场', `跟随平仓或反手；单笔亏 ${Math.round(R.stop * 100)}% 止损，止损后等它重新开仓才再跟`],
  ].map(([k, v]) => `<div class="rule"><span class="k">${k}</span><span>${v}</span></div>`).join('');
  $('wGates').innerHTML = [
    ['观察满 30 天', `${days} / 30`, days >= 30],
    ['至少 20 笔模拟成交', `${P.n_trades || 0} / 20`, (P.n_trades || 0) >= 20],
    ['跟单收益跑赢同期持有', P.ret != null ? `${sgn(P.ret, 1)} vs ${sgn(P.hold_ret, 1)}` : '—', P.ret > P.hold_ret],
    ['最大回撤 < 10%', sgn(P.dd, 1), P.dd > -10],
  ].map(([n, v, ok]) => `<div class="gate"><span class="c ${ok ? 'ok' : ''}"></span><span class="grow">${n}</span><span class="mono small muted">${v}</span></div>`).join('');
}

// ---------------------------------------------------------------- settings
// history layer: every AI judgement in feed.json, full card each
function repCard(m, i) {
  const tone = LV_TONE[m.level] || 'n'; const op = (m.cells || []).find((c) => c.k === '操作');
  return `<article class="hRep" id="hrep-${i}"><div class="aiHead"><span class="aiTime" style="font-size:30px">${esc(m.time)}</span><span class="small muted">${esc(m.date)}</span>${chip(tone, m.level || '—')}<span class="grow"></span><span class="small muted">${esc(KIND[m.kind] || m.kind || '')} · ${esc(String(m.model || '').replace('claude-', '').replace(/-\d.*$/, ''))}</span></div>
    <div style="font-size:18px;font-weight:700;margin:6px 0 4px">${esc(op ? op.v : m.title || '')}</div>
    ${m.why ? `<div class="aiWhy"><span style="color:${TONE[tone][0]}">为什么是这个级别：</span>${esc(m.why)}</div>` : ''}
    <div class="cells" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-top:8px">${(m.cells || []).map((c) => `<div class="cell"><div class="k">${esc(c.k)}</div><div class="v" style="color:${cellColor(c)}">${esc(c.v)}</div><div class="s">${esc(c.sub)}</div></div>`).join('')}</div></article>`;
}
// ---------------------------------------------------------------- macro calendar (public dates only)
const CAL_KIND = { FOMC: ['美联储', 'v', 'FOMC'], CPI: ['通胀', 'y', 'CPI'], NFP: ['就业', 'b', '非农'], BOJ: ['日银', 'f', '日银'] };
function calList() { return ((S.web && S.web.calendar) || []).slice().sort((a, b) => a.ts - b.ts); }
function untilTxt(sec) {
  if (sec <= 0) return '进行中';
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  return d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : `${m} 分 ${String(Math.floor(sec % 60)).padStart(2, '0')} 秒`;
}
function calDate(ts) {
  const d = new Date((ts + 9 * 3600) * 1000);
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()} 周${'日一二三四五六'[d.getUTCDay()]} ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
}
function renderCalPill() {
  const el = $('calPill'); if (!el) return;
  const now = Date.now() / 1000;
  const n = calList().find((c) => c.ts > now - 3600);
  if (!n) { el.hidden = true; return; }
  el.hidden = false;
  const left = n.ts - now;
  const tone = left <= 3600 ? 'r' : left <= 86400 ? 'y' : 'b';
  el.style.cssText = `background:${TONE[tone][1]};color:${TONE[tone][0]}`;
  const short = (CAL_KIND[n.kind] || [])[2] || n.kind;
  el.innerHTML = `<span class="d"></span>${esc(short)} ${left > 0 ? `还有 <span class="mono">${untilTxt(left)}</span>` : '刚公布 · 注意波动'}`;
  el.title = `下个关键节点：${n.name} · ${calDate(n.ts)} JST · 点击查看全部`;
  el.setAttribute('aria-label', el.title);
}
function openCalendar() {
  const now = Date.now() / 1000;
  const list = calList();
  const rows = list.map((c) => {
    const [kl, kt] = CAL_KIND[c.kind] || [c.kind, 'n'];
    const left = c.ts - now; const past = left <= 0;
    return `<div class="calRow${past ? ' past' : ''}"><div class="calWhen"><b>${calDate(c.ts)}</b><span class="small muted">JST</span></div><div class="calWhat">${chip(kt, kl)} <b>${esc(c.name)}</b>${c.note ? `<div class="small muted">${esc(c.note)}</div>` : ''}</div><div class="calLeft mono">${past ? '已公布' : untilTxt(left)}</div></div>`;
  }).join('');
  openLayer('关键节点', '宏观日程（日本时间）· 提前约 24 小时和 1 小时在提醒栏出现黄色提醒，不发邮件 · Esc 关闭',
    `<div class="hRep">${rows || '<div class="small muted">日程表为空。</div>'}</div><div class="small muted" style="padding:10px 4px">日期来自美联储、BLS、日本银行官网。日程在仓库 config.json 的 calendar 里维护。</div>`);
}
function openLayer(title, sub, html) {
  $('histTitle').textContent = title; $('histSub').textContent = sub;
  $('histBody').innerHTML = html; $('histBody').scrollTop = 0;
  $('hist').hidden = false; document.body.style.overflow = 'hidden';
  $('histClose').focus();
}
function openEvents() {
  const ev = ((S.web && S.web.events24h) || []).slice().reverse();
  S.evList = ev;
  openLayer('近 24 小时提醒', `共 ${ev.length} 条 · 红色立即发邮件，黄色只在页面 · 点「详情」展开 · Esc 关闭`, `<div class="hRep evAll">${ev.map((e, j) => evHtml(e, j)).join('')}</div>`);
}
const EV_KIND = { SIG: '共振就绪', UP: '上涨信号', MISS: '错过提醒', X: '价位穿越', M: '急涨急跌', L: '30 日低点', F: '资金费率', O: '未平仓', V: '波动率 DVOL', U: 'USDT', G: '政府地址', H: '大户', CAL: '宏观日程', S: '远古钱包', P: '中本聪' };
function openEvDetail(j) {
  const e = (S.evList || [])[j]; if (!e) return;
  const v = eventVerdict(e); const fd = S.feed || {}; const { name, nD, nU } = sigInfo();
  const lvl = e.c === '🔴' ? ['r', '红色 · 已发邮件'] : e.c === '🟡' ? ['y', '黄色 · 只在页面'] : ['n', '记录'];
  const snap = [name || null, `止跌 ${nD}/6 · 上攻 ${nU}/6`, (S.web && S.web.flows && S.web.flows.fg != null) ? '恐慌 ' + S.web.flows.fg : null].filter(Boolean);
  openLayer('提醒详情', '全文 · AI 核实 · 当前信号快照 · Esc 关闭',
    `<div class="hRep evDet"><div class="aiHead"><span class="aiTime">${jst(e.ts)}</span><span class="small muted">${jst(e.ts, true).slice(0, 5)} JST</span>${chip(lvl[0], lvl[1])}${chip('n', EV_KIND[e.code] || e.code || '事件')}</div>
    <div class="evDetTx">${esc(e.text)}</div>
    ${v ? `<div class="hl"><b>AI 核实：${esc(v.verdict)}</b>　${esc(v.note || '')}</div>` : e.c === '🔴' ? '<div class="hl"><b>AI 核实中</b>　Opus 正在核实，确认前视为未证实。</div>' : ''}
    ${snap.length ? `<div class="snap"><span class="small muted">当前信号快照</span>${snap.map((x) => chip('n', x)).join('')}</div>` : ''}
    ${e.tx ? `<div>${link('https://mempool.space/tx/' + e.tx, '链上交易')}</div>` : ''}
    <button type="button" class="more" data-more="events">‹ 返回全部提醒</button></div>`);
}
function openHistory(i) {
  const reps = (S.feed && S.feed.reports) || [];
  openLayer('全部 AI 判断', '最新在上 · Esc 关闭', reps.map(repCard).join('') + '<div class="small muted" style="text-align:center;padding:10px">更早的完整报告在仓库的 data/reports 目录</div>');
  const el = $('hrep-' + i);
  if (el) { el.classList.add('focus'); setTimeout(() => el.scrollIntoView({ block: 'center' }), 30); }
}
function closeHistory() { $('hist').hidden = true; document.body.style.overflow = ''; }
function renderSettings() {
  const tg = (k, l, h) => `<div class="srow"><div class="l"><span>${l}</span><span class="h">${h}</span></div><button type="button" class="tg ${S.set[k] ? 'on' : ''}" data-tg="${k}" aria-label="${l}" aria-pressed="${!!S.set[k]}"><span></span></button></div>`;
  const sg = (k, l, h, vals, labels) => `<div class="srow"><div class="l"><span>${l}</span><span class="h">${h}</span></div><div class="seg">${vals.map((v, i) => `<button type="button" class="${String(S.set[k]) === String(v) ? 'on' : ''}" data-sg="${k}" data-v="${v}">${labels ? labels[i] : v}</button>`).join('')}</div></div>`;
  const soon = (l, h) => `<div class="srow soon"><div class="l"><span>${l}</span><span class="h">${h}</span></div><span class="soonTag">预留</span></div>`;
  const sw = [['紫', 'rgba(156,124,255,0.16)'], ['青', 'rgba(124,245,211,0.12)'], ['琥珀', 'rgba(255,210,122,0.12)'], ['玫红', 'rgba(255,107,154,0.14)']];
  const lay = [['zones', '区间'], ['alerts', '限价线'], ['low', '30 日低'], ['vol', '成交量']];
  $('settingsBody').innerHTML = `
    <span class="gt" id="healthTop">系统状态</span><div id="healthBox">${healthHtml()}</div>
    <span class="gt">提醒</span>${tg('sound', '声音提醒', '🔴 提醒和行动 / 每日报告时响铃')}${tg('notify', '浏览器通知', '页面在后台也弹出系统通知')}${tg('yellow', '🟡 事件也响铃', '默认和邮件一致：只有 🔴、行动报告、每日简报响铃')}
    <span class="gt">看盘</span>
    ${sg('priceRef', '价格红绿基准', '高于基准显示绿色，低于显示红色', ['UTC 日开', '东京 0 点', '24 小时前'])}
    ${sg('rotate', '卡片轮播', '有更新的卡片总会跳到最前', [10, 20, 30, 0], ['10 秒', '20 秒', '30 秒', '关'])}
    <div class="srow"><div class="l"><span>最新消息高亮色</span><span class="h">新 AI 判断出现时的底色</span></div><div style="display:flex;gap:8px">${sw.map(([n, c]) => `<button type="button" class="sw ${S.set.hl === c ? 'on' : ''}" style="background:${c}" data-hl="${c}" aria-label="${n}"></button>`).join('')}</div></div>
    ${tg('auto', '自动刷新', '每分钟检查一次新数据')}
    <span class="gt">图表</span>${sg('iv', '默认周期', '图表打开时的周期', Object.keys(IVS))}
    <div class="srow"><div class="l"><span>图层</span><span class="h">也可以在图表右上角直接点</span></div><div class="layerBtns">${lay.map(([k, n]) => `<button type="button" class="${S.layers[k] ? 'on' : ''}" data-layer="${k}" aria-pressed="${!!S.layers[k]}">${n}</button>`).join('')}</div></div>
    <span class="gt">外观</span>${sg('depth', '背景景深', '光晕漂动速度和鼠标拨动的力度；关 = 静止。触屏和「减少动态效果」时自动关闭', ['关', '低', '中', '高'])}
    <span class="gt">预留</span>${soon('自定义价格提醒线', '在图上画线并接入提醒')}${soon('提醒静音时段', '例如 01:00–07:00 不响铃')}
    <div class="srow"><div class="l"><span>恢复默认设置</span><span class="h">只影响本浏览器</span></div><button type="button" class="btn" data-reset="1">恢复</button></div>`;
}
function saveSettings() { store.set('settings', S.set); renderSettings(); renderAll(); }
function toggleSettings(open) {
  const el = $('settings'); const show = open == null ? el.hidden : open;
  if (show) renderSettings();
  el.hidden = !show; $('btnSettings').setAttribute('aria-expanded', String(show));
}

// ---------------------------------------------------------------- events
function goTab(t) { S.tab = t; store.set('tab', t); toggleSettings(false); renderAll(); window.scrollTo({ top: 0 }); if (t === 'main' && chart) { chart.timeScale().fitContent(); restartRotation(); } }
document.addEventListener('click', async (ev) => {
  const b = ev.target.closest('button');
  if (!b) { if (!$('settings').hidden && !ev.target.closest('#settings')) toggleSettings(false); return; }
  const d = b.dataset;
  if (d.tab) goTab(d.tab);
  else if (d.tabscroll) tabStrip.page(+d.tabscroll);
  else if (d.health) { toggleSettings(true); setTimeout(() => $('healthTop') && $('healthTop').scrollIntoView({ block: 'start', behavior: 'smooth' }), 30); }
  else if (d.go) { goTab(d.go); setTimeout(() => $('satCard').scrollIntoView({ behavior: 'smooth' }), 60); }
  else if (d.goWhale) goTab('whale');
  else if (d.ack) { unackedSat().forEach((e) => S.acked.push(e.txid + ':' + e.prev)); store.set('acked', S.acked); renderAll(); }
  else if (d.card) bringFront(d.card);
  else if (d.iv) { S.set.iv = d.iv; store.set('settings', S.set); renderChartBar(); loadCandles(); }
  else if (d.layer) { S.layers[d.layer] = !S.layers[d.layer]; store.set('layers', S.layers); renderChartBar(); loadCandles(); drawOverlay(); if (!$('settings').hidden) renderSettings(); }
  else if (d.hist) openHistory(+d.hist);
  else if (d.sighist) { goTab('sig'); openHistory(+d.sighist); }
  else if (d.evd) openEvDetail(+d.evd);
  else if (d.preg) { S.poolReg = d.preg; renderPool(); }
  else if (d.pf) { const st = S.poolF[d.pf]; st.has(d.pv) ? st.delete(d.pv) : st.add(d.pv); renderPool(); }
  else if (d.pstrong) { S.poolF.strong = !S.poolF.strong; renderPool(); }
  else if (d.pgrp) { S.poolOpen.has(d.pgrp) ? S.poolOpen.delete(d.pgrp) : S.poolOpen.add(d.pgrp); renderPool(); }
  else if (d.pmem) { S.poolSel = S.poolSel === d.pmem ? null : d.pmem; document.querySelectorAll('.pMem').forEach((el) => el.classList.toggle('on', el.dataset.pmem === S.poolSel)); poolPanel.sync();
    if (S.poolSel && matchMedia('(max-width: 1100px)').matches) document.querySelector('.poolChartBox').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' }); }
  else if (d.sigiv) { S.sigIv = d.sigiv; store.set('sigIv', d.sigiv); renderSig(); }
  else if (d.sigdir) { S.sigDir = d.sigdir; renderSig(); }
  else if (d.sigmkt) { S.sigMkt = d.sigmkt; store.set('sigMkt', d.sigmkt); S.strat = null; renderSig(); }
  else if (d.strat) {
    // toggle in place so the CSS height transition runs (re-rendering would jump straight to the end state)
    S.strat = S.strat === d.strat ? null : d.strat;
    document.querySelectorAll('#sigStrats .strat').forEach((el) => { const on = el.dataset.id === S.strat; el.classList.toggle('on', on); el.querySelector('.stHead').setAttribute('aria-expanded', String(on)); });
    drawStrat();
  }
  else if (b.id === 'histClose') closeHistory();
  else if (d.more === 'events') openEvents();
  else if (d.more === 'cal') openCalendar();
  else if (d.more === 'usdt') { S.usdtShown += 5; renderUsdt(); }
  else if (d.more === 'old') { S.oldShown += 8; renderOld(); }
  else if (d.more === 'whale') { S.wShown += 10; renderWhaleTab(); }
  else if (d.wf) { S.wf = d.wf; renderWhaleTab(); }
  else if (d.tg) {
    S.set[d.tg] = !S.set[d.tg];
    if (d.tg === 'notify' && S.set.notify && 'Notification' in window && Notification.permission === 'default') {
      try { await Notification.requestPermission(); } catch (e) { /* ignore */ }
    }
    if (d.tg === 'sound' && S.set.sound) beep('中');
    saveSettings();
  }
  else if (d.sg) {
    const v = isNaN(+d.v) ? d.v : +d.v; S.set[d.sg] = v;
    if (d.sg === 'iv') { renderChartBar(); loadCandles(); }
    if (d.sg === 'rotate') restartRotation();
    if (d.sg === 'depth') parallax.reset();
    saveSettings();
  }
  else if (d.reset) { S.set = { sound: false, notify: false, yellow: false, hl: 'rgba(156,124,255,0.16)', auto: true, iv: '1H', rotate: ROTATE_DEFAULT, depth: '中', priceRef: 'UTC 日开' }; S.layers = { zones: true, alerts: true, low: true, vol: true }; store.set('layers', S.layers); restartRotation(); parallax.reset(); saveSettings(); loadCandles(); }
  else if (d.hl) { S.set.hl = d.hl; saveSettings(); }
  else if (b.id === 'btnSound') { S.set.sound = !S.set.sound; if (S.set.sound) beep('中'); saveSettings(); }
  else if (b.id === 'btnSettings') toggleSettings();
  else if (b.id === 'btnClose') toggleSettings(false);
});
document.addEventListener('keydown', (e) => {
  // Home = back to 看板 (not while typing, not with modifiers, not when a layer is open)
  if (e.key === 'Home' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && !/^(INPUT|TEXTAREA|SELECT)$/.test((e.target.tagName || '')) && $('hist').hidden) { if (S.tab !== 'main') { e.preventDefault(); goTab('main'); } }
});
document.addEventListener('keydown', (e) => { if (e.key !== 'Escape') return; if (!$('hist').hidden) closeHistory(); else if (!$('settings').hidden) toggleSettings(false); });
$('hist').addEventListener('click', (e) => { if (e.target.id === 'hist') closeHistory(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden && S.tab === 'main') restartRotation(); });

// ---------------------------------------------------------------- polling
// Same rule as email: 🔴 instant alerts, plus AI action reports and the daily brief.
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
  loadBacktest();
  detectNew();
  updateDeck();
  renderAll();
  applyLines();
  S.nextPoll = Date.now() + POLL_MS;
}
// show as many whole rows as fit; the rest stay behind the "more" link
function fitBox(box) {
  const rows = [...box.children].filter((c) => c.classList.contains('fr'));
  rows.forEach((r) => { r.hidden = false; });
  if (!box.getClientRects().length) return;
  let hid = 0;
  if (getComputedStyle(box).overflowY !== 'hidden') {
    const max = +box.dataset.max || 5;
    rows.forEach((r, i) => { if (i >= max) { r.hidden = true; hid++; } });
  } else {
    const lim = box.getBoundingClientRect().bottom + 1;
    rows.forEach((r, i) => { if (i > 0 && (hid || r.getBoundingClientRect().bottom > lim)) { r.hidden = true; hid++; } });
  }
  const more = box.parentElement.querySelector('.fitMore');
  if (more) { more.hidden = !hid && !more.dataset.always; more.textContent = more.dataset.tpl.replace('{n}', hid); if (!hid && more.dataset.always) more.textContent = more.dataset.zero || '打开大户跟单 ›'; }
}
function fitAll() { if (S.tab === 'main') document.querySelectorAll('#view-main .fit').forEach(fitBox); }
let fitT = null;
window.addEventListener('resize', () => { clearTimeout(fitT); fitT = setTimeout(fitAll, 120); });
function safe(fn) { try { fn(); } catch (e) { console.error(fn.name, e); } }
function renderAll() {
  safe(renderHeader); safe(renderTabs); safe(renderChartBar);
  if (S.tab === 'main') { safe(renderPrice); safe(renderAI); safe(renderEvents); safe(renderDeck); requestAnimationFrame(() => safe(fitAll)); }
  if (S.tab === 'sig') safe(renderSig);
  if (S.tab === 'pool') safe(renderPool);
  if (S.tab === 'usdt') safe(renderUsdt);
  if (S.tab === 'old') safe(renderOld);
  if (S.tab === 'whale') safe(renderWhaleTab);
}

// ---------------------------------------------------------------- aurora bubbles
// Six soft colour bubbles of mixed sizes floating inside the viewport. They keep drifting on their own,
// bounce off the edges and off each other (elastic, heavier bubbles push lighter ones), and the pointer
// only stirs them: moving the mouse past a bubble nudges it along the direction of the movement.
// No gravity, no attraction. "背景景深" scales drift speed and how hard the pointer stirs.
const DEPTH = { '关': 0, '低': 0.5, '中': 1, '高': 1.7 };
const parallax = (() => {
  const box = $('aurora');
  const rnd = (a, b) => a + Math.random() * (b - a);
  const W = () => innerWidth, H = () => innerHeight, D = () => Math.max(innerWidth, innerHeight);
  const seeds = [[0.14, 0.16], [0.84, 0.82], [0.82, 0.18], [0.2, 0.8], [0.5, 0.5], [0.62, 0.26]]; // violet TL, teal BR, pink TR, blue BL, lilac centre, small yellow
  const sizes = [0.28, 0.24, 0.17, 0.12, 0.08].sort(() => Math.random() - 0.5);       // big … small, shuffled
  sizes[0] = Math.max(sizes[0], 0.2); sizes[1] = Math.max(sizes[1], 0.17);            // keep the violet / teal corners strong
  sizes.push(0.07);                                                                    // the yellow one stays small
  const B = seeds.map(([sx, sy], i) => {
    const el = document.createElement('span'); el.className = 'blob c' + i; box.appendChild(el);
    const k = sizes[i] * rnd(0.85, 1.15);
    const a = rnd(0, 6.28);
    return { el, k, r: k * D(), x: sx * W(), y: sy * H(), vx: Math.cos(a) * rnd(0.25, 0.5), vy: Math.sin(a) * rnd(0.25, 0.5), ph: rnd(0, 6.28), sp: rnd(0.2, 0.5) };
  });
  const hit = (b) => b.r * 0.55;          // the visible core of a blurred bubble
  const m = { x: 0, y: 0, vx: 0, vy: 0, t: 0, on: false };
  const reduced = matchMedia('(prefers-reduced-motion: reduce), (hover: none)').matches;
  let t = 0, last = performance.now(), raf = 0;
  const draw = () => B.forEach((b) => {
    const s = 1 + 0.06 * Math.sin(t * b.sp + b.ph);
    b.el.style.width = b.el.style.height = (b.r * 2).toFixed(0) + 'px';
    b.el.style.transform = `translate3d(${(b.x - b.r).toFixed(1)}px, ${(b.y - b.r).toFixed(1)}px, 0) scale(${s.toFixed(3)})`;
  });
  const step = (now) => {
    const f = DEPTH[S.set.depth] ?? 1;
    const dt = Math.min(3, (now - last) / 16.7); last = now; t += dt / 60;
    if (f > 0) {
      // pointer stir: impulse along the pointer's own movement, strongest close to the bubble
      if (m.on && now - m.t < 120) {
        for (const b of B) {
          const d = Math.hypot(b.x - m.x, b.y - m.y), reach = hit(b) + 220;
          if (d < reach) { const w = (1 - d / reach) * 0.05 * f / Math.sqrt(b.k / 0.15); b.vx += m.vx * w; b.vy += m.vy * w; }
        }
      }
      for (const b of B) {
        b.vx *= 0.996; b.vy *= 0.996;
        const v = Math.hypot(b.vx, b.vy), vmin = 0.22 * f, vmax = 3.5 * f;
        if (v < vmin) { const a = v ? Math.atan2(b.vy, b.vx) : rnd(0, 6.28); b.vx = Math.cos(a) * vmin; b.vy = Math.sin(a) * vmin; }
        if (v > vmax) { b.vx *= vmax / v; b.vy *= vmax / v; }
        b.x += b.vx * dt; b.y += b.vy * dt;
        // walls: reflect the core off the viewport edges
        const c = hit(b) * 0.6;
        if (b.x < c) { b.x = c; b.vx = Math.abs(b.vx); } else if (b.x > W() - c) { b.x = W() - c; b.vx = -Math.abs(b.vx); }
        if (b.y < c) { b.y = c; b.vy = Math.abs(b.vy); } else if (b.y > H() - c) { b.y = H() - c; b.vy = -Math.abs(b.vy); }
      }
      // bubble–bubble: elastic bounce, mass ~ area
      for (let i = 0; i < B.length; i++) for (let j = i + 1; j < B.length; j++) {
        const p = B[i], q = B[j];
        const dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 0.01, min = hit(p) + hit(q);
        if (d >= min) continue;
        const nx = dx / d, ny = dy / d, mp = p.k * p.k, mq = q.k * q.k;
        const push = (min - d); p.x -= nx * push * mq / (mp + mq); p.y -= ny * push * mq / (mp + mq); q.x += nx * push * mp / (mp + mq); q.y += ny * push * mp / (mp + mq);
        const rel = (q.vx - p.vx) * nx + (q.vy - p.vy) * ny;
        if (rel < 0) { const j2 = (2 * rel) / (mp + mq); p.vx += j2 * mq * nx; p.vy += j2 * mq * ny; q.vx -= j2 * mp * nx; q.vy -= j2 * mp * ny; }
      }
    }
    draw();
    raf = f > 0 && !reduced ? requestAnimationFrame(step) : 0;
  };
  draw();
  if (!reduced) {
    addEventListener('pointermove', (e) => {
      const now = performance.now(), dtm = Math.max(8, now - (m.t || now - 16));
      if (m.on) { m.vx = (e.clientX - m.x) / dtm * 16.7; m.vy = (e.clientY - m.y) / dtm * 16.7; }
      m.x = e.clientX; m.y = e.clientY; m.t = now; m.on = true;
    }, { passive: true });
    document.documentElement.addEventListener('pointerleave', () => { m.on = false; });
    addEventListener('resize', () => B.forEach((b) => { b.r = b.k * D(); b.x = Math.min(b.x, W()); b.y = Math.min(b.y, H()); }));
    raf = requestAnimationFrame((n) => { last = n; step(n); });
  }
  return { reset() { if (!raf && !reduced && (DEPTH[S.set.depth] ?? 1) > 0) { last = performance.now(); raf = requestAnimationFrame(step); } } };
})();

// ---------------------------------------------------------------- boot
initChart();
renderAll();
restartRotation();
loadDayOpen();
poll().then(loadCandles).then(connectLive);
setInterval(loadDayOpen, 10 * 60 * 1000);
// if the websocket delivers nothing, poll the REST ticker every 5 s instead
setInterval(async () => {
  if (Date.now() / 1000 - live.ts < 15) return;
  try {
    const r = await fetch('https://api.exchange.coinbase.com/products/BTC-USD/ticker', { cache: 'no-store' });
    const d = await r.json();
    if (d && d.price) onTick(parseFloat(d.price), d.time ? Date.parse(d.time) / 1000 : Date.now() / 1000, 0);
  } catch (e) { /* ignore */ }
}, 5000);
setInterval(() => { if (Date.now() / 1000 - live.ts > 90) { $('liveDot').classList.remove('on'); loadCandles(); } }, 60 * 1000);
setInterval(() => {
  if (S.set.auto && S.web && Date.now() / 1000 > S.web.ts + 330 && S.nextPoll - Date.now() > 15000) S.nextPoll = Date.now() + 15000; // update is due: check every 15 s
  if (S.set.auto && Date.now() >= S.nextPoll) poll();
  renderHeader();
}, 1000);
setInterval(() => { if (S.set.auto) loadCandles(); }, 5 * 60 * 1000);
