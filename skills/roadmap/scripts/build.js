// Roadmap timeline builder for a FigJam board, run in the browser page where the
// Plugin API `figma` global is available. assemble.py prepends:
//   const CONFIG = {...};  const DATA = {...};  const TODAY = 'YYYY-MM-DD';
// It replaces the section named CONFIG.board.section_name (any older section whose
// name starts with that text is removed first) and returns a small summary.
// Every node it makes is named rm-<role> so extract.js can read the board back.

await Promise.all(['Regular','Medium','Semi Bold','Bold','Extra Bold'].map(s => figma.loadFontAsync({family:'Inter', style:s}).catch(()=>{})));
const hex = h => { h = h.replace('#',''); return {r:parseInt(h.slice(0,2),16)/255, g:parseInt(h.slice(2,4),16)/255, b:parseInt(h.slice(4,6),16)/255}; };
const solid = h => [{type:'SOLID', color:hex(h)}];
const F = s => ({family:'Inter', style:s});
const MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const MONTH = ['January','February','March','April','May','June','July','August','September','October','November','December'];
const D = s => { const [y,m,d] = s.split('-').map(Number); return new Date(Date.UTC(y, m-1, d)); };
const addDays = (d, n) => new Date(d.getTime() + n*86400000);
const fmt = d => `${d.getUTCDate()} ${MON[d.getUTCMonth()]}`;
const range = (a, b) => a.getUTCMonth() === b.getUTCMonth() ? `${a.getUTCDate()} to ${fmt(b)}` : `${fmt(a)} to ${fmt(b)}`;

const ST = {
  done: {f:'#7FDB8F', s:'#2E9E4F', l:'Done'},
  progress: {f:'#9CCBFF', s:'#1A6FD9', l:'In progress'},
  testing: {f:'#FFE08A', s:'#C98A00', l:'In testing'},
  planned: {f:'#FFFFFF', s:'#9AA0A6', l:'Planned'},
  hold: {f:'#E3E5E8', s:'#9AA0A6', l:'On hold'},
};
const KIND = {customer:'CUSTOMER', internal:'INTERNAL', both:'CUSTOMER + INTERNAL'};

// ---------- calendar ----------
// The holiday is one column. It sits after the weeks, or, when the weeks carry on
// past it (holiday.start falls inside them), in place of the holiday.weeks calendar
// weeks it covers, e.g. one "21 Dec to 1 Jan" column, then 4 Jan onwards.
const Q0 = D(CONFIG.quarter.start), NW = CONFIG.quarter.weeks, HOLI = CONFIG.quarter.holiday || null;
const NC = NW + (HOLI ? 1 : 0);
const HOLCOL = HOLI ? Math.min(Math.floor(Math.round((D(HOLI.start) - Q0) / 86400000) / 7), NW) : -1;
const HN = HOLI ? (HOLI.weeks || 1) : 0, TRAIL = !!HOLI && HOLCOL === NW;
const T = D(TODAY);
// calendar week (0 = quarter start) to column, and a column back to the calendar week of its Monday
const colOfWeek = wk => !HOLI || wk < HOLCOL ? wk : (TRAIL || wk < HOLCOL + HN) ? HOLCOL : wk - HN + 1;
const weekOfCol = c => !HOLI || c <= HOLCOL ? c : c - 1 + HN;
// fractional column for a date (Mon=0 .. Fri=0.8 within its week); dates in the holiday map onto its column
function colOf(date, centre) {
  const days = Math.round((date - Q0) / 86400000);
  const c = colOfWeek(Math.floor(days / 7)), wd = c === HOLCOL ? 0 : Math.min(((days % 7) + 7) % 7, 4);
  return c + (wd + (centre ? 0.5 : 0)) / 5;
}
const curWeek = colOfWeek(Math.floor(Math.round((T - Q0) / 86400000) / 7));   // column of today

// ---------- canvas ----------
const parent = await figma.getNodeByIdAsync(CONFIG.board.parent_node_id);
const prefix = CONFIG.board.section_name;
let pos = CONFIG.board.position || {x:0, y:0};
for (const c of [...parent.children]) if (c.type === 'SECTION' && c.name.startsWith(prefix)) { pos = {x:c.x, y:c.y}; c.remove(); }
const sec = figma.createSection(); parent.appendChild(sec);
sec.name = `${prefix} (updated ${fmt(T)})`; sec.x = pos.x; sec.y = pos.y; sec.fills = solid('#FFFFFF');

const PAD = 100, LW = 440, CW = 360, GX = PAD + LW, GW = NC * CW;
const colX = c => GX + c * CW;
function box(o) {
  const s = figma.createShapeWithText(); s.shapeType = o.type || 'ROUNDED_RECTANGLE'; sec.appendChild(s);
  s.resize(Math.max(o.w,16), Math.max(o.h,16)); s.x = o.x; s.y = o.y; s.fills = solid(o.fill);
  if (o.stroke) { s.strokes = solid(o.stroke); s.strokeWeight = o.sw || 3; } else s.strokes = [];
  if (o.text) { s.text.fontName = F(o.font || 'Bold'); s.text.characters = o.text; s.text.fontSize = o.size || 28;
    s.text.lineHeight = {unit:'PERCENT', value:115}; s.text.fills = solid(o.color || '#1D1D1F'); s.text.textAlignHorizontal = o.align || 'CENTER'; }
  s.name = o.name || 'rm-deco'; if (o.lock) s.locked = true; return s;
}
function rect(x, y, w, h, fill, op = 1, name = 'rm-line') { const r = figma.createRectangle(); sec.appendChild(r); r.resize(Math.max(w,1), Math.max(h,1)); r.x = x; r.y = y; r.fills = solid(fill); r.opacity = op; r.name = name; r.locked = true; return r; }
function txt(o) { const t = figma.createText(); sec.appendChild(t); t.fontName = F(o.font || 'Regular'); t.characters = o.text; t.fontSize = o.size || 24; t.fills = solid(o.color || '#1D1D1F');
  if (o.w) { t.textAlignHorizontal = o.align || 'CENTER'; t.textAutoResize = 'HEIGHT'; t.resize(o.w, t.height); }
  t.x = o.x; t.y = o.y; t.name = o.name || 'rm-deco'; t.locked = true; return t; }
function pill(kind, x, y, name = 'rm-pill') {
  const t = figma.createText(); sec.appendChild(t); t.fontName = F('Extra Bold'); t.characters = KIND[kind]; t.fontSize = 28; t.letterSpacing = {unit:'PERCENT', value:6};
  const w = t.width + 40, h = 54, r = figma.createRectangle(); sec.appendChild(r); r.resize(w, h); r.cornerRadius = 27; r.x = x; r.y = y;
  if (kind === 'internal') { r.fills = solid('#FFFFFF'); r.strokes = solid('#5F6368'); r.strokeWeight = 2; t.fills = solid('#3C4043'); }
  else { r.fills = solid('#0C223C'); r.strokes = []; t.fills = solid('#FFFFFF'); }
  sec.appendChild(t); t.x = x + 20; t.y = y + (h - t.height) / 2; r.name = name; t.name = name + '-text'; r.locked = true; t.locked = true; return w;
}
const back = [];
let y = PAD;

// title + legend
box({x:PAD, y, w:LW+GW, h:130, fill:'#C2E5FF', text:CONFIG.title, size:64, font:'Extra Bold', color:'#0C223C', lock:true, name:'rm-title'});
y += 156;
let lx = PAD;
for (const k of Object.keys(ST)) { const s = ST[k]; box({x:lx, y, w:64, h:48, fill:s.f, stroke:s.s, sw:3, lock:true}); const t = txt({x:lx+80, y:y+6, text:s.l, size:30, font:'Semi Bold', color:'#3C4043'}); lx += 80 + t.width + 64; }
box({x:lx, y, w:64, h:48, fill:'#FFFFFF', stroke:'#E5484D', sw:6, lock:true}); { const t = txt({x:lx+80, y:y+6, text:'Blocked', size:30, font:'Semi Bold', color:'#3C4043'}); lx += 80 + t.width + 70; }
lx += pill('customer', lx, y-3, 'rm-legend') + 24; pill('internal', lx, y-3, 'rm-legend');
{ const t = txt({x:0, y:y+8, text:`Updated ${fmt(T)} · dates are indicative`, size:28, color:'#80868B'}); t.locked = false; t.x = GX + GW - t.width; t.locked = true; }
y += 110;
const gridTop = y;

// months
const monthOf = c => { const mon = c === HOLCOL ? D(HOLI.start) : addDays(Q0, weekOfCol(c)*7); return addDays(mon, 3).getUTCMonth(); };
for (let c = 0; c < NC;) { const m = monthOf(c); let e = c; while (e + 1 < NC && monthOf(e + 1) === m) e++;
  box({x:colX(c)+3, y, w:(e-c+1)*CW-6, h:96, fill:'#CDF4D3', text:MONTH[m], size:48, font:'Extra Bold', color:'#0C223C', lock:true}); c = e + 1; }
y += 104;
// week headers: date range big, week number small; past faded, current dark
for (let c = 0; c < NC; c++) {
  const hol = c === HOLCOL, cur = c === curWeek, past = c < curWeek && !hol;
  const top = hol ? HOLI.label : range(addDays(Q0, weekOfCol(c)*7), addDays(Q0, weekOfCol(c)*7+4));
  const wn = HOLI && c > HOLCOL ? c : c + 1;   // working weeks, the holiday not counted
  const bot = hol ? 'Holidays' : cur ? `Week ${wn}  ·  this week` : `Week ${wn}`;
  const h = box({x:colX(c)+3, y, w:CW-6, h:130, fill: hol ? '#FFC7C2' : cur ? '#0C223C' : past ? '#E6EEF6' : '#C2E5FF', lock:true, name:'rm-week'});
  const a = txt({x:h.x+4, y:0, w:CW-14, text:top, size:36, font:'Extra Bold', color: cur ? '#FFFFFF' : past ? '#6B7785' : '#0C223C'});
  const b = txt({x:h.x+4, y:0, w:CW-14, text:bot, size:24, font:'Medium', color: cur ? '#FFD1E6' : past ? '#8A94A0' : '#3C4043'});
  const tot = a.height + 4 + b.height; a.locked = b.locked = false; a.y = y + (130 - tot)/2; b.y = a.y + a.height + 4; a.locked = b.locked = true;
}
y += 142;
const bodyTop = y;

// key dates: pink chips, packed into as few rows as fit
const KD = (DATA.key_dates || []).slice().sort((a, b) => a.date.localeCompare(b.date));
const kdRows = []; const kd = [];
for (const k of KD) {
  const x = colX(colOf(D(k.date), true)), label = `${k.label}  ${fmt(D(k.date))}`;
  const probe = figma.createText(); probe.fontName = F('Extra Bold'); probe.characters = label; probe.fontSize = 34; const w = probe.width + 60; probe.remove();
  let r = kdRows.findIndex(end => end + 24 <= x - 30); if (r < 0) { r = kdRows.length; kdRows.push(0); } kdRows[r] = x - 30 + w;
  kd.push({x, w, r, label});
}
const RH = 96, kdH = 40 + Math.max(kdRows.length, 1) * RH;
for (const k of kd) k.node = box({x:k.x-30, y:y+20+k.r*RH, w:k.w, h:80, fill:'#FF4FA3', text:k.label, size:34, font:'Extra Bold', color:'#FFFFFF', lock:true, name:'rm-keydate'});
const kdTop = y; y += kdH;

// lanes
const CH = 150, CHB = 206, G = 18, LP = 32;
const lanes = [];
let mainBottom = null;
for (const L of CONFIG.lanes) {
  if (L.separate && mainBottom === null) {
    mainBottom = y; y += 80;
    rect(GX, y - 44, GW, 3, '#D0D4D9', 1, 'rm-divider');
    if (L.note) txt({x:PAD, y:y-46, text:L.note, size:26, font:'Semi Bold', color:'#80868B'});
  }
  const its = (DATA.items || []).filter(i => i.lane === L.key).map(i => ({...i, c0: colOf(D(i.start), false)}))
    .sort((a, b) => a.c0 - b.c0 || b.weeks - a.weeks);
  const rows = [];
  for (const it of its) { let r = rows.findIndex(R => R.end <= it.c0 + 1e-6); if (r < 0) { r = rows.length; rows.push({end:0, h:0}); }
    rows[r].end = it.c0 + it.weeks; rows[r].h = Math.max(rows[r].h, L.band ? 90 : (it.blocked ? CHB : CH)); it.r = r; }
  const ry = []; let acc = y + LP; rows.forEach((R, i) => { ry[i] = acc; acc += R.h + G; });
  const h = Math.max(acc - G + LP - y, 120);
  lanes.push({L, y, h});
  for (const it of its) {
    const x = colX(it.c0) + 6, w = it.weeks * CW - 12, cy = ry[it.r];
    if (L.band) { box({x, y:cy, w, h:90, fill:L.band_color || L.color, text:it.title.toUpperCase().replace(', ', '  ·  '), size:30, font:'Extra Bold', color:'#3B0A2A', name:'rm-card'}); continue; }
    const s = ST[it.status];
    box({x, y:cy, w, h:CH, fill:s.f, stroke:it.blocked ? '#E5484D' : s.s, sw:it.blocked ? 6 : 3, text:it.title, size:30, font:'Bold', color:it.status === 'hold' ? '#6B6F74' : '#1D1D1F', name:'rm-card'});
    if (it.blocked) box({x:x+10, y:cy+CH-6, w:w-20, h:58, fill:'#E5484D', text:'Blocked: ' + it.blocked, size:22, font:'Bold', color:'#FFFFFF', name:'rm-blocked'});
    if (it.kind && L.pills !== false) pill(it.kind, x + 16, cy - 25);
  }
  y += h;
}
if (mainBottom === null) mainBottom = y;
const bodyBottom = y;

// backgrounds, lane labels, grid, key date lines, today
lanes.forEach(({L, y:ly, h}, i) => {
  back.push(rect(GX, ly, GW, h, i % 2 ? '#FAFAFA' : '#FFFFFF', 1, 'rm-bg'));
  back.push(box({x:PAD, y:ly+6, w:LW-24, h:h-12, fill:L.color, text:L.label, size:40, font:'Extra Bold', color:'#0C223C', lock:true, name:'rm-lane:' + L.key}));
});
back.push(rect(GX, kdTop, GW, kdH, '#FFF0F7', 1, 'rm-bg'));
back.push(box({x:PAD, y:kdTop+6, w:LW-24, h:kdH-12, fill:'#FF4FA3', text:'KEY DATES', size:40, font:'Extra Bold', color:'#FFFFFF', lock:true, name:'rm-lane:keydates'}));
if (HOLI) back.push(rect(colX(HOLCOL), bodyTop, CW, mainBottom - bodyTop, '#FFF0EE', 1, 'rm-bg'));
for (let c = 1; c < NC; c++) back.push(rect(colX(c)-1, bodyTop, 2, mainBottom - bodyTop, '#E3E6EA'));
for (const k of kd) back.push(rect(k.x-3, k.node.y+80, 6, mainBottom - k.node.y - 80, '#FF4FA3', 0.55));
if (curWeek >= 0 && curWeek < NC && curWeek !== HOLCOL) {
  const tx = colX(colOf(T, false)) + 8;
  back.push(rect(tx-4, gridTop-20, 8, mainBottom - gridTop + 20, '#E5484D', 1, 'rm-today'));
  box({x:tx-130, y:gridTop-86, w:260, h:62, fill:'#E5484D', text:`Today  ${fmt(T)}`, size:28, font:'Bold', color:'#FFFFFF', lock:true, name:'rm-today'});
}
for (const b of back.reverse()) sec.insertChild(0, b);
sec.resizeWithoutConstraints(GX + GW + PAD, bodyBottom + PAD);
figma.viewport.scrollAndZoomIntoView([sec]);
({section: sec.id, name: sec.name, w: sec.width, h: sec.height, items: (DATA.items || []).length, key_dates: KD.length})
