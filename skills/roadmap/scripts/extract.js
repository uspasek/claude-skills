// Read the roadmap section on the board back into DATA ({key_dates, items}).
// assemble.py --extract prepends `const CONFIG = {...};`. The board is the source of
// truth: anyone may have moved, recoloured, retitled or copied a card by hand, so this
// reads positions, fills and text rather than trusting the last data file.
const parent = await figma.getNodeByIdAsync(CONFIG.board.parent_node_id);
const sec = parent.children.find(c => c.type === 'SECTION' && c.name.startsWith(CONFIG.board.section_name));
if (!sec) throw new Error('No section starting with ' + CONFIG.board.section_name);
const MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const D = s => { const [y,m,d] = s.split('-').map(Number); return new Date(Date.UTC(y, m-1, d)); };
const iso = d => d.toISOString().slice(0, 10);
const Q0 = D(CONFIG.quarter.start), NW = CONFIG.quarter.weeks, HOLI = CONFIG.quarter.holiday || null, NC = NW + (HOLI ? 1 : 0);
const HOLCOL = HOLI ? Math.min(Math.floor(Math.round((D(HOLI.start) - Q0) / 86400000) / 7), NW) : -1, HN = HOLI ? (HOLI.weeks || 1) : 0;
const ST = {done:'#7FDB8F', progress:'#9CCBFF', testing:'#FFE08A', planned:'#FFFFFF', hold:'#E3E5E8'};
const rgb = h => [1,3,5].map(i => parseInt(h.slice(i, i+2), 16) / 255);
const near = c => Object.entries(ST).map(([k, h]) => [k, rgb(h).reduce((s, v, i) => s + (v - [c.r, c.g, c.b][i]) ** 2, 0)]).sort((a, b) => a[1] - b[1])[0][0];
const kids = sec.children;
const weeks = kids.filter(n => n.name === 'rm-week').sort((a, b) => a.x - b.x);
const GX = weeks[0].x - 3, CW = 360;
const dateAt = x => { const col = (x - GX) / CW, wk = Math.floor(col + 1e-6), wd = Math.max(0, Math.min(4, Math.round((col - wk) * 5)));
  if (HOLI && (wk === HOLCOL || wk >= NC)) return HOLI.start;
  const cw = HOLI && wk > HOLCOL ? wk - 1 + HN : wk;   // columns after the holiday skip its calendar weeks
  return iso(new Date(Q0.getTime() + (cw * 7 + wd) * 86400000)); };
const lanes = kids.filter(n => n.name.startsWith('rm-lane:') && n.name !== 'rm-lane:keydates').map(n => ({key: n.name.slice(8), y0: n.y - 6, y1: n.y + n.height + 6}));
const laneOf = y => (lanes.find(l => y >= l.y0 && y < l.y1) || {}).key;
const txt = n => n.type === 'TEXT' ? n.characters : n.text.characters;
const blocks = kids.filter(n => n.name === 'rm-blocked');
const pills = kids.filter(n => n.name === 'rm-pill-text');
const KINDS = {'CUSTOMER':'customer', 'INTERNAL':'internal', 'CUSTOMER + INTERNAL':'both'};
const items = [];
for (const n of kids) {
  if (n.type !== 'SHAPE_WITH_TEXT' || n.locked || n.name === 'rm-blocked' || n.name === 'rm-keydate' || n.height < 80) continue;
  const lane = laneOf(n.y + n.height / 2); if (!lane) continue;
  const L = CONFIG.lanes.find(l => l.key === lane) || {};
  let title = txt(n).trim(); if (!title) continue;
  const it = {lane, title, start: dateAt(n.x - 6), weeks: Math.round((n.width + 12) / CW * 20) / 20};
  if (L.band) { it.title = title.replace(/\s+·\s+/g, ', ').toLowerCase().replace(/^./, c => c.toUpperCase()); it.status = 'progress'; items.push(it); continue; }
  it.status = near(n.fills[0].color);
  const b = blocks.find(b => Math.abs(b.x - (n.x + 10)) < 30 && Math.abs(b.y - (n.y + n.height - 6)) < 30);
  if (b) it.blocked = txt(b).replace(/^Blocked:\s*/, '');
  const p = pills.find(p => Math.abs(p.x - (n.x + 36)) < 40 && Math.abs(p.y - (n.y - 25)) < 40);
  if (p) it.kind = KINDS[p.characters];
  items.push(it);
}
const key_dates = kids.filter(n => n.name === 'rm-keydate').map(n => {
  const t = txt(n), m = t.match(/^(.*?)\s{2,}(\d{1,2}) (\w{3})$/);
  if (!m) return {date: dateAt(n.x + 30), label: t};
  const mi = MON.indexOf(m[3]); let yr = Q0.getUTCFullYear(); if (mi < Q0.getUTCMonth() - 1) yr++;
  return {date: iso(new Date(Date.UTC(yr, mi, +m[2]))), label: m[1]};
}).sort((a, b) => a.date.localeCompare(b.date));
items.sort((a, b) => CONFIG.lanes.findIndex(l => l.key === a.lane) - CONFIG.lanes.findIndex(l => l.key === b.lane) || a.start.localeCompare(b.start));
JSON.stringify({section: sec.name, key_dates, items})
