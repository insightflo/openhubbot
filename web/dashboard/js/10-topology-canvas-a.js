function mePeer() { return peers().find(isHuman) || null; }
function botPeers() { return orderedPeers().filter(p => !isHost(p) && !isHuman(p)); }
function peerLabel(peer) {
 if (!peer) return '';
 if (isHuman(peer)) return t('나', 'Me');
 if (peer.alias_custom && text(peer.alias).trim()) return text(peer.alias).trim();
 if (isAgent(peer)) {
  const host = peers().find(p => p.id === peer.host_id);
  const agent = host && Array.isArray(host.agents) ? host.agents.find(a => a && a.id === peer.agent_id) : null;
  const label = text(agent && agent.name).trim();
  if (label) return label;
 }
 return text(peer.alias || peer.id);
}
function displayName(peerId, fallbackAlias) {
 if (text(peerId) === 'hubbot') {
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  if (hb) return hb.display_name;
 }
 const peer = peerId ? peers().find(p => p.id === peerId) : null;
 return peer ? peerLabel(peer) : text(fallbackAlias || peerId || 'Unknown');
}
const PEER_PALETTE = ['#2dd4bf','#f59e0b','#a78bfa','#f472b6','#60a5fa','#fbbf24','#34d399','#fb923c','#c084fc','#38bdf8','#f87171','#facc15'];
const PEER_PALETTE_LIGHT = ['#0d9488','#d97706','#7c3aed','#db2777','#2563eb','#b45309','#059669','#ea580c','#9333ea','#0284c7','#dc2626','#a16207'];
const THEME_REVEAL_DURATION_MS = 850, THEME_REVEAL_EASING = 'cubic-bezier(.16,1,.3,1)';
let theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
function themedColor(color) {
 if (theme !== 'light') return color;
 const index = PEER_PALETTE.indexOf(color);
 return index >= 0 ? PEER_PALETTE_LIGHT[index] : color;
}
function loadColors() {
 try {
  const parsed = JSON.parse(localStorage.getItem('peers_bridge.colors') || '{}'), out = Object.create(null);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return out;
  for (const [id, color] of Object.entries(parsed)) if (PEER_PALETTE.includes(color)) out[id] = color;
  return out;
 } catch { return Object.create(null); }
}
function saveColors() {
 try { localStorage.setItem('peers_bridge.colors',JSON.stringify(peerColors)); } catch { status('globalError','Browser storage is unavailable. Peer colours will last only for this page session.'); }
}
function nextPeerColor() {
 const used = new Set(Object.values(peerColors));
 for (const color of PEER_PALETTE) if (!used.has(color)) return color;
 return PEER_PALETTE[Object.keys(peerColors).length % PEER_PALETTE.length];
}
function ensurePeerColors() {
 const ordered = orderedPeers(), valid = new Set(ordered.map(peer => peer.id));
 let changed = false;
 if (Object.keys(peerColors).length > 40) {
  // Retired ids are pruned only above the retention cap so returning peers usually keep their colour.
  for (const id of Object.keys(peerColors)) if (!valid.has(id)) { delete peerColors[id]; changed = true; }
 }
 for (const peer of ordered) if (!PEER_PALETTE.includes(peerColors[peer.id])) { peerColors[peer.id] = nextPeerColor(); changed = true; }
 if (changed) saveColors();
}
function peerColor(peer) {
 const id = peer && peer.id;
 return id && PEER_PALETTE.includes(peerColors[id]) ? themedColor(peerColors[id]) : '';
}
function colorForPeerId(peerId) { return peerColor(peers().find(peer => peer.id === peerId)); }
function paintColor(peer) { return peerColor(peer) || themedColor(PEER_PALETTE[0]); }
function colorForEndpoint(peerId) { return colorForPeerId(peerId) || themedColor(PEER_PALETTE[0]); }
function clipText(value, max) {
 const clean = text(value).replace(/\s+/g,' ').trim(), limit = num(max) || 24;
 return clean.length > limit ? clean.slice(0,Math.max(1,limit - 1)) + '…' : clean;
}
function flowPreview(value) {
 return text(value).replace(/[\x00-\x1f\x7f]+/g,' ').replace(/\s+/g,' ').trim().slice(0,60);
}
function flowNames(message) {
 const from = message && message.from_id ? displayName(message.from_id,message.from_alias) : 'hub';
 const to = message && message.to_id ? displayName(message.to_id,message.to_alias) : 'hub';
 return {from,to,label:from + ' → ' + to};
}
function appendPeerName(parent, peerId, fallback) {
 const node = el('span','',displayName(peerId,fallback)), color = colorForPeerId(peerId);
 if (color) node.setAttribute('style','color:' + color);
 parent.append(node);
}
function appendRouteNames(parent, fromId, fromFallback, toId, toFallback) {
 appendPeerName(parent,fromId,fromFallback);
 parent.append(document.createTextNode(' → '));
 appendPeerName(parent,toId,toFallback);
}
function flowArc(from,to) {
 const cx = num(from.center || to.center), cy = cx, fx = num(from.x), fy = num(from.y), tx = num(to.x), ty = num(to.y);
 const mx = (fx + tx) / 2, my = (fy + ty) / 2, qx = mx + (cx - mx) * .25, qy = my + (cy - my) * .25;
 const point = t => { const u = 1 - t; return {x:u * u * fx + 2 * u * t * qx + t * t * tx,y:u * u * fy + 2 * u * t * qy + t * t * ty}; };
 const inside = (p,cx2,cy2) => Math.abs(p.x - cx2) <= 86 && Math.abs(p.y - cy2) <= 38;
 function crossing(insideTest, reverse) {
  const steps = 96;
  if (!reverse) {
   for (let index = 1; index <= steps; index++) {
    const t = index / steps;
    if (!insideTest(point(t))) {
     let insideT = (index - 1) / steps, outsideT = t;
     for (let round = 0; round < 8; round++) { const mid = (insideT + outsideT) / 2; if (insideTest(point(mid))) insideT = mid; else outsideT = mid; }
     return outsideT;
    }
   }
   return null;
  }
  for (let index = steps - 1; index >= 0; index--) {
   const t = index / steps;
   if (!insideTest(point(t))) {
    let outsideT = t, insideT = (index + 1) / steps;
    for (let round = 0; round < 8; round++) { const mid = (outsideT + insideT) / 2; if (insideTest(point(mid))) insideT = mid; else outsideT = mid; }
    return outsideT;
   }
  }
  return null;
 }
 let sx, sy, ex, ey;
 const tStart = crossing(p => inside(p,fx,fy),false), tEnd = crossing(p => inside(p,tx,ty),true);
 if (tStart == null || tEnd == null || tStart >= tEnd) {
  // Overlapping cards can leave no outside segment; the old fixed trim keeps a visible fallback arc.
  const trim = 48, sl = Math.hypot(qx - fx,qy - fy) || 1, elen = Math.hypot(qx - tx,qy - ty) || 1;
  sx = fx + (qx - fx) / sl * trim; sy = fy + (qy - fy) / sl * trim; ex = tx + (qx - tx) / elen * trim; ey = ty + (qy - ty) / elen * trim;
 } else {
  const start = point(tStart), end = point(tEnd); sx = start.x; sy = start.y; ex = end.x; ey = end.y;
 }
 const amx = (sx + 2 * qx + ex) / 4, amy = (sy + 2 * qy + ey) / 4;
 let rx = amx - cx, ry = amy - cy, distance = Math.hypot(rx,ry);
 if (distance < 1) {
  const dx = tx - fx, dy = ty - fy, length = Math.hypot(dx,dy) || 1;
  rx = -dy / length; ry = dx / length; distance = 1;
 }
 const labelDistance = Math.max(distance + 18,112), lx = cx + rx / distance * labelDistance, ly = cy + ry / distance * labelDistance;
 return {d:'M ' + sx + ' ' + sy + ' Q ' + qx + ' ' + qy + ' ' + ex + ' ' + ey,sx,sy,ex,ey,qx,qy,lx,ly};
}
function gradientPaintModel(prefix, serial, arc, fromColor, toColor) {
 // Each end of a line shows the OTHER side's colour: the sender sees the receiver's colour at its own card, the receiver sees the sender's colour at its card (arrowhead included).
 return {gradientId:prefix + '-grad-' + serial,arrowId:prefix + '-arrow-' + serial,x1:arc.sx,y1:arc.sy,x2:arc.ex,y2:arc.ey,stops:[toColor,fromColor],arrowColor:fromColor};
}
function appendGradientPaint(container, model) {
 const gradient = svg('linearGradient',{id:model.gradientId,gradientUnits:'userSpaceOnUse',x1:model.x1,y1:model.y1,x2:model.x2,y2:model.y2});
 gradient.append(svg('stop',{offset:'0%',style:'stop-color:' + model.stops[0]}),svg('stop',{offset:'100%',style:'stop-color:' + model.stops[1]}));
 const marker = svg('marker',{id:model.arrowId,viewBox:'0 0 10 10',refX:8,refY:5,markerWidth:6,markerHeight:6,orient:'auto'});
 marker.append(svg('path',{d:'M 0 0 L 10 5 L 0 10 z',style:'fill:' + model.arrowColor}));
 container.append(gradient,marker);
}
function linkAge(lastSentAt, now) {
 const stamp = Date.parse(lastSentAt);
 return Number.isFinite(stamp) ? Math.max(0, now - stamp) : Infinity;
}
function pairLinkClass(age) { return age < 120000 ? 'fresh' : age < 900000 ? 'recent' : 'old'; }
function pairLinkWidth(count) { return 2.2 + Math.min(num(count),20) / 8; }
function localHourMinute(value) {
 const stamp = Date.parse(value);
 if (!Number.isFinite(stamp)) return '';
 const date = new Date(stamp);
 return String(date.getHours()).padStart(2,'0') + ':' + String(date.getMinutes()).padStart(2,'0');
}
function topologyEdgeGroups(edges) {
 const grouped = new Map();
 for (const raw of Array.isArray(edges) ? edges : []) {
  if (!raw || typeof raw !== 'object') continue;
  const rawFrom = text(raw.from_id), rawTo = text(raw.to_id), from = linkEndpointId(rawFrom), to = linkEndpointId(rawTo);
  if (!from || !to || from === to) continue;
  const key = from + '\u0000' + to, stamp = Date.parse(raw.last_sent_at), stampMs = Number.isFinite(stamp) ? stamp : 0;
  if (!grouped.has(key)) grouped.set(key,{...raw,from_id:from,to_id:to,count:0,undelivered:0,stamp:-1,raw_from_id:rawFrom,raw_to_id:rawTo,raw_from_alias:raw.from_alias,raw_to_alias:raw.to_alias});
  const group = grouped.get(key);
  group.count = num(group.count) + num(raw.count); group.undelivered = num(group.undelivered) + num(raw.undelivered);
  if (stampMs >= group.stamp) { group.stamp = stampMs; group.last_sent_at = text(raw.last_sent_at); group.raw_from_id = rawFrom; group.raw_to_id = rawTo; group.raw_from_alias = raw.from_alias; group.raw_to_alias = raw.to_alias; }
 }
 return [...grouped.values()];
}
function buildPairLinkModels(edges, paths, now, nameFor, relativeTime) {
 const usable = [];
 for (const edge of topologyEdgeGroups(edges)) {
  const from = paths.get(text(edge.from_id)), to = paths.get(text(edge.to_id));
  if (!from || !to) continue;
  usable.push({edge,from,to,stamp:num(edge.stamp)});
 }
 // The 12-link cap keeps dense peer-to-peer traffic readable instead of covering the canvas in arcs.
 usable.sort((a,b) => b.stamp - a.stamp);
 return usable.slice(0,12).map(item => {
  const edge = item.edge, age = linkAge(edge.last_sent_at,now), count = num(edge.count), queued = num(edge.undelivered);
  const endpointName = (rawId,fallback,mappedId) => {
   const raw = text(rawId), mapped = text(mappedId), rawPeer = peers().find(peer => peer.id === raw);
   return raw && mapped && raw !== mapped && rawPeer && isHost(rawPeer) ? nameFor(raw,fallback) + ' (via ' + nameFor(mapped) + ')' : nameFor(raw,fallback);
  };
  const fromLabel = endpointName(edge.raw_from_id || edge.from_id,edge.raw_from_alias || edge.from_alias,edge.from_id), toLabel = endpointName(edge.raw_to_id || edge.to_id,edge.raw_to_alias || edge.to_alias,edge.to_id);
  let badge = null;
  if (queued > 0) badge = {kind:'queued',label:Math.min(queued,999) + ' queued'};
  else if (age < 900000) { const clock = localHourMinute(edge.last_sent_at); if (clock) badge = {kind:'time',label:'last ' + clock}; }
  return {edge,arc:flowArc(item.from,item.to),className:'pair-link ' + pairLinkClass(age),width:pairLinkWidth(count),title:fromLabel + ' → ' + toLabel + ' · ' + count + ' messages · last ' + relativeTime(edge.last_sent_at),badge};
 });
}
function linkBadgePosition(arc, center) {
 const dx = arc.lx - center, dy = arc.ly - center, length = Math.hypot(dx,dy) || 1;
 return {x:arc.ex + dx / length * 14,y:arc.ey + dy / length * 14};
}
function cleanBubbleText(value) { return text(value).replace(/[\x00-\x1f\x7f]+/g,' ').replace(/\s+/g,' ').trim(); }
function bubbleUnits(char) { return /[\u1100-\u11ff\u3130-\u318f\u2e80-\u2eff\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]/u.test(char) ? 2 : 1; }
function trimToUnits(value, max) {
 let out = '', units = 0;
 for (const char of text(value)) { const width = bubbleUnits(char); if (units + width > max) break; units += width; out += char; }
 return out;
}
function wrapBubbleText(value) {
 const clean = cleanBubbleText(value), chars = [...clean], lines = [];
 let line = '', units = 0, index = 0;
 while (index < chars.length && lines.length < 3) {
  const char = chars[index], width = bubbleUnits(char);
  if (!line && char === ' ') { index++; continue; }
  if (units + width > 28 && line) { lines.push(line.trimEnd()); line = ''; units = 0; continue; }
  line += char; units += width; index++;
 }
 if (line && lines.length < 3) lines.push(line.trimEnd());
 const truncated = index < chars.length;
 if (truncated) { while (lines.length < 3) lines.push(''); lines[2] = trimToUnits(lines[2],27).trimEnd() + '…'; }
 return {lines,truncated,clean};
}
function bubbleHeight(lineCount) { return 18 + 14 * lineCount; }
function bubbleOpacity(age) { return Math.min(1,Math.max(0,(BUBBLE_LIFETIME - age) / BUBBLE_FADE)) * .96; }
function layoutBubbles(items, paths, center, size, now) {
 const counts = new Map(), offsets = new Map(), laid = [];
 for (const bubble of Array.isArray(items) ? items : []) {
  if (!bubble || now - num(bubble.at) >= BUBBLE_LIFETIME) continue;
  const fromAnchor = linkEndpointId(bubble.from_id), toAnchor = linkEndpointId(bubble.to_id);
  const anchor = paths.has(fromAnchor) ? fromAnchor : paths.has(toAnchor) ? toAnchor : '';
  if (!anchor) continue;
  const slot = counts.get(anchor) || 0;
  if (slot >= 3) continue;
  counts.set(anchor,slot + 1);
  const wrap = wrapBubbleText(bubble.text), width = 190, totalLines = 1 + wrap.lines.length, height = bubbleHeight(totalLines);
  laid.push({bubble,anchor,slot,wrap,width,height,opacity:bubbleOpacity(now - num(bubble.at))});
  if (laid.length >= 12) break;
 }
 for (const item of laid) {
  const point = paths.get(item.anchor), dx = num(point.x) - center, dy = num(point.y) - center, length = Math.hypot(dx,dy) || 1, ux = dx / length, uy = dy / length;
  const offset = offsets.get(item.anchor) || 0;
  offsets.set(item.anchor,offset + item.height + 10);
  let x, y;
  if (Math.abs(ux) >= .6) { x = ux >= 0 ? point.x + 95 : point.x - 95 - item.width; y = point.y - item.height / 2; }
  else { x = point.x - item.width / 2; y = uy >= 0 ? point.y + 47 : point.y - 47 - item.height; }
  x += ux * offset; y += uy * offset;
  item.x = Math.min(Math.max(6,x),size - item.width - 6);
  item.y = Math.min(Math.max(6,y),size - item.height - 6);
 }
 return laid;
}
const agentCount = peer => Array.isArray(peer.agents) ? peer.agents.length : 0;
function hosts() { return peers().filter(isHost); }
function orderedPeers() {
 const children = new Map(), rest = [];
 for (const peer of peers()) { if (isAgent(peer) && peer.host_id && peers().some(p => p.id === peer.host_id)) { if (!children.has(peer.host_id)) children.set(peer.host_id, []); children.get(peer.host_id).push(peer); } else rest.push(peer); }
 rest.sort((a,b) => (Date.parse(a.registered_at)||0) - (Date.parse(b.registered_at)||0) || text(a.id).localeCompare(text(b.id)));
 const out = [];
 for (const peer of rest) { out.push(peer); if (isHost(peer) && children.has(peer.id)) { out.push(...children.get(peer.id).sort((a,b) => text(a.alias).localeCompare(text(b.alias)))); children.delete(peer.id); } }
 for (const orphaned of children.values()) out.push(...orphaned);
 return out;
}
function hostChildren(hostId) {
 return peers().filter(peer => isAgent(peer) && peer.host_id === hostId).sort((a,b) => ((online(a) ? 0 : 1) - (online(b) ? 0 : 1)) || ((Date.parse(a.registered_at)||0) - (Date.parse(b.registered_at)||0)) || text(a.id).localeCompare(text(b.id)));
}
function linkEndpointId(peerId) {
 const id = text(peerId), peer = peers().find(candidate => candidate.id === id);
 if (!peer || !isHost(peer)) return id;
 const representative = hostChildren(id)[0];
 return representative ? representative.id : id;
}
const MAX_FILES = 5, DEFAULT_MAX_FILE_BYTES = 100 * 1024 * 1024;
function attachmentMaxBytes() {
 const raw = displayed && displayed.hub && displayed.hub.attachment_max_bytes;
 return Number.isFinite(Number(raw)) && Number(raw) > 0 ? Number(raw) : DEFAULT_MAX_FILE_BYTES;
}
// <a>, <img>, <video>, and <audio> downloads authenticate with the HttpOnly ohb_sse cookie (see syncStreamSession), never a URL token.
function attachmentUrl(id, inline = false) {
 const params = [];
 if (inline) params.push('inline=1');
 return API_BASE + '/attachments/' + encodeURIComponent(text(id)) + (params.length ? '?' + params.join('&') : '');
}
function fileSize(size) { const n = num(size); return n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
function openImageLightbox(url, name, downloadUrl) {
 const dlg = $('mediaLightbox'); if (!dlg) return;
 dlg.classList.remove('html-mode');
 $('mlbTitle').textContent = text(name || t('이미지', 'Image'));
 const img = $('mlbImg'), frame = $('mlbFrame');
 frame.hidden = true; frame.removeAttribute('srcdoc');
 img.hidden = false; img.src = url; img.alt = text(name || '');
 const dl = $('mlbDownload'); dl.href = downloadUrl || url; dl.download = text(name || 'image');
 if (!dlg.open) dlg.showModal();
}
async function openHtmlLightbox(downloadUrl, name) {
 const dlg = $('mediaLightbox'); if (!dlg) return;
 dlg.classList.add('html-mode');
 $('mlbTitle').textContent = text(name || t('HTML 문서', 'HTML Document')) + t(' (샌드박스 미리보기)', ' (Sandboxed preview)');
 const img = $('mlbImg'), frame = $('mlbFrame');
 img.hidden = true; img.removeAttribute('src');
 frame.hidden = false; frame.srcdoc = '<p style="font:13px sans-serif;padding:24px;color:#475569">' + t('HTML 불러오는 중…', 'Loading HTML…') + '</p>';
 const dl = $('mlbDownload'); dl.href = downloadUrl; dl.download = text(name || 'document.html');
 if (!dlg.open) dlg.showModal();
 try {
  const headers = token ? {Authorization:'Bearer ' + token} : {};
  const resp = await fetch(downloadUrl, {headers, credentials:'same-origin'});
  if (!resp.ok) throw new Error('HTTP ' + resp.status);
  frame.srcdoc = await resp.text();
 } catch (error) {
  frame.srcdoc = '<p style="font:13px sans-serif;padding:24px;color:#be123c">' + t('미리보기 로드 실패 — 상단 다운로드 버튼을 이용해 열어주세요.', 'Preview failed to load — use the Download button above.') + '</p>';
 }
}
function attachmentList(message, rich = false) {
 const items = Array.isArray(message.attachments) ? message.attachments.filter(a => a && typeof a.id === 'string') : []; if (!items.length) return null;
 if (!rich) {
  const wrap = el('div','attachments');
  for (const item of items) {
   const link = document.createElement('a'); link.className = 'attachment'; link.href = attachmentUrl(item.id); link.title = text(item.mime || '') + ' · download';
   if (typeof item.mime === 'string' && item.mime.startsWith('image/')) { const img = document.createElement('img'); img.loading = 'lazy'; img.alt = text(item.name); img.src = attachmentUrl(item.id,true); link.append(img); }
   link.append(document.createTextNode(text(item.name) + ' · ' + fileSize(item.size))); wrap.append(link);
  }
  return wrap;
 }
 const stack = el('div','kt-media-stack' + (!text(message.text).trim() ? ' no-text' : ''));
 const filePills = [];
 for (const item of items) {
  const mime = text(item.mime || '').toLowerCase(), inlineHref = attachmentUrl(item.id,true), dlHref = attachmentUrl(item.id,false), label = text(item.name || 'file');
  const isImg = mime.startsWith('image/') || /\.(?:png|jpe?g|gif|webp|avif|bmp|svg)$/i.test(label);
  const isVid = mime.startsWith('video/') || /\.(?:mp4|webm|mov|m4v|ogv)$/i.test(label);
  const isAud = mime.startsWith('audio/') || /\.(?:mp3|m4a|wav|ogg|aac|flac)$/i.test(label);
  if (isImg) {
   const box = el('div');
   const btn = el('button','kt-media-img-btn'); btn.type = 'button'; btn.title = t('클릭하여 원본 확대', 'Click to expand image');
   const img = document.createElement('img'); img.className = 'kt-media-img'; img.loading = 'lazy'; img.alt = label; img.src = inlineHref;
   btn.append(img);
   btn.addEventListener('click',event => { event.stopPropagation(); openImageLightbox(inlineHref,label,dlHref); });
   const cap = document.createElement('a'); cap.className = 'kt-media-cap'; cap.href = dlHref; cap.download = label; cap.textContent = '🖼 ' + label + ' · ' + fileSize(item.size);
   cap.addEventListener('click',event => event.stopPropagation());
   box.append(btn,cap); stack.append(box);
  } else if (isVid) {
   const box = el('div');
   const video = document.createElement('video'); video.className = 'kt-media-video'; video.controls = true; video.playsInline = true; video.preload = 'metadata'; video.src = inlineHref + '#t=0.001';
   video.addEventListener('click',event => event.stopPropagation());
   const cap = document.createElement('a'); cap.className = 'kt-media-cap'; cap.href = dlHref; cap.download = label; cap.textContent = '🎬 ' + label + ' · ' + fileSize(item.size) + t(' (다운로드)', ' (Download)');
   cap.addEventListener('click',event => event.stopPropagation());
   box.append(video,cap); stack.append(box);
  } else if (isAud) {
   const box = el('div');
   const audio = document.createElement('audio'); audio.className = 'kt-media-audio'; audio.controls = true; audio.preload = 'metadata'; audio.src = inlineHref;
   audio.addEventListener('click',event => event.stopPropagation());
   const cap = document.createElement('a'); cap.className = 'kt-media-cap'; cap.href = dlHref; cap.download = label; cap.textContent = '🎵 ' + label + ' · ' + fileSize(item.size);
   cap.addEventListener('click',event => event.stopPropagation());
   box.append(audio,cap); stack.append(box);
  } else if (mime === 'text/html' || /\.html?$/i.test(label)) {
   const row = el('div','kt-html-row');
   const link = document.createElement('a'); link.className = 'attachment'; link.href = dlHref; link.download = label; link.title = t('HTML 파일 다운로드', 'Download HTML file');
   link.textContent = '🌐 ' + label + ' · ' + fileSize(item.size);
   link.addEventListener('click',event => event.stopPropagation());
   const previewBtn = el('button','kt-html-preview-btn',t('👁 바로 보기', '👁 Preview'));
   previewBtn.type = 'button'; previewBtn.title = t('샌드박스 창에서 바로 열기', 'Open in sandboxed preview');
   previewBtn.addEventListener('click',event => { event.stopPropagation(); openHtmlLightbox(dlHref, label); });
   row.append(link,previewBtn);
   stack.append(row);
  } else {
   const isTextPreviewable = (mime.startsWith('text/') && mime !== 'text/html') ||
    mime === 'application/json' || mime === 'application/xml' || mime === 'application/javascript' || mime === 'application/x-yaml' ||
    /\.(?:txt|md|markdown|log|csv|tsv|json|ya?ml|toml|ini|conf|cfg|env|key|pem|pub|xml|sql|sh|bash|zsh|py|mjs|cjs|jsx?|tsx?|dart|kts?|java|go|rs|cc?|cpp|hpp|h|css|scss|properties)$/i.test(label);
   if (isTextPreviewable) {
    const row = el('div','kt-html-row');
    const previewBtn = el('button','attachment', '📄 ' + label + ' · ' + fileSize(item.size));
    previewBtn.type = 'button';
    previewBtn.title = t('앱 안에서 바로 보기 · 복사', 'Preview & copy in-app');
    previewBtn.addEventListener('click', event => {
     event.stopPropagation();
     void openTextFilePreview(inlineHref, dlHref, label, mime, item.size);
    });
    row.append(previewBtn);
    stack.append(row);
   } else {
    const link = document.createElement('a'); link.className = 'attachment'; link.href = dlHref; link.download = label; link.title = mime + ' · download';
    link.textContent = '📄 ' + label + ' · ' + fileSize(item.size);
    link.addEventListener('click',event => event.stopPropagation());
    filePills.push(link);
   }
  }
 }
 if (filePills.length) { const pills = el('div','attachments'); pills.append(...filePills); stack.append(pills); }
 return stack;
}
// Uploads run sequentially so progress can be reported per file; limits are enforced before any request.
async function uploadFiles(fileList, statusId) {
 const files = [...fileList], maxBytes = attachmentMaxBytes();
 if (files.length > MAX_FILES) throw new Error('Up to ' + MAX_FILES + ' files per message (' + files.length + ' selected).');
 const oversized = files.filter(file => file.size > maxBytes); if (oversized.length) throw new Error('File exceeds ' + fileSize(maxBytes) + ': ' + oversized.map(file => text(file.name)).join(', '));
 const ids = [];
 for (const [index, file] of files.entries()) { status(statusId, 'Uploading ' + (index + 1) + '/' + files.length + ' · ' + text(file.name), 'progress'); const data = new FormData(); data.append('file', file); const result = await api('/api/attachments', {method: 'POST', body: data}); ids.push(result.id); }
 return ids;
}
// The hub token lives in memory only; the HttpOnly session cookie carries sign-in across reloads.
// LEGACY_TOKEN_STORAGE_KEY is read once to migrate older installs, never written.
const LEGACY_TOKEN_STORAGE_KEY = 'peers_bridge.token';
let token = ''; let hubAuthRequired = true; let hubSessionAuthenticated = false; let hubSessionVia = '';
function clearLegacyTokenStorage() { try { localStorage.removeItem(LEGACY_TOKEN_STORAGE_KEY); } catch {} }
let pairLinks = 'on', messageBubbles = 'on';
try {
 pairLinks = localStorage.getItem('peers_bridge.pairLinks') === 'off' ? 'off' : 'on';
 messageBubbles = localStorage.getItem('peers_bridge.bubbles') === 'off' ? 'off' : 'on';
} catch { pairLinks = 'on'; messageBubbles = 'on'; }
function savePreference(key, value) { try { localStorage.setItem(key,value); } catch { status('globalError','Browser storage is unavailable. This preference will last only for this page session.'); } }
function finiteNumber(value) { return Number.isFinite(Number(value)) ? Number(value) : 0; }
function clampValue(value,min,max) { return Math.min(Math.max(value,min),max); }
function inspectorWidthBounds(windowWidth) { return {min:280,max:Math.min(windowWidth * .6,760)}; }
function clampInspectorWidth(value,windowWidth) { const bounds = inspectorWidthBounds(windowWidth), max = Math.max(bounds.min,bounds.max); return clampValue(value,bounds.min,max); }
// The whole conversation between the two peers, both directions, newest first.
function pairMessagesFor(messages,fromId,toId) {
 const a = linkEndpointId(fromId), b = linkEndpointId(toId);
 return (Array.isArray(messages) ? messages : []).filter(message => {
  if (!message) return false;
  const mf = linkEndpointId(message.from_id), mt = linkEndpointId(message.to_id);
  return (mf === a && mt === b) || (mf === b && mt === a);
 }).slice().sort((x,y) => (Date.parse(y.sent_at)||0) - (Date.parse(x.sent_at)||0));
}
function clampPopoverPosition(x,y,width,height,boundsWidth,boundsHeight,offset = 16) {
 const maxX = Math.max(8,boundsWidth - width - 8), maxY = Math.max(8,boundsHeight - height - 8);
 return {x:Math.min(Math.max(8,x + offset),maxX),y:Math.min(Math.max(8,y + offset),maxY)};
}
function loadLayout() {
 try {
  const parsed = JSON.parse(localStorage.getItem('peers_bridge.layout') || '{}'), out = Object.create(null);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return out;
  for (const [id, offset] of Object.entries(parsed)) if (offset && typeof offset === 'object') out[id] = {dx:finiteNumber(offset.dx),dy:finiteNumber(offset.dy)};
  return out;
 } catch { return Object.create(null); }
}
function saveLayout() {
 try {
  if (Object.keys(layout).length) localStorage.setItem('peers_bridge.layout',JSON.stringify(layout));
  else localStorage.removeItem('peers_bridge.layout');
 } catch { status('globalError','Browser storage is unavailable. This layout will last only for this page session.'); }
}
function pruneLayout(validIds) {
 let changed = false;
 for (const id of Object.keys(layout)) if (!validIds.has(id)) { delete layout[id]; changed = true; }
 if (changed) saveLayout();
}
function topologyAspect() {
 const root = $('topology');
 if (!root) return 1.5;
 const rect = root.getBoundingClientRect();
 return rect.width > 40 && rect.height > 40 ? rect.width / rect.height : 1.5;
}
function computeContentBounds(points, center) {
 let minX = center - 108, maxX = center + 108, minY = center - 108, maxY = center + 108;
 for (const point of points) {
  minX = Math.min(minX, point.x - 102); maxX = Math.max(maxX, point.x + 102);
  minY = Math.min(minY, point.y - 54); maxY = Math.max(maxY, point.y + 54);
 }
 return {minX, minY, maxX, maxY};
}
function fitCameraForBounds(bounds, fallbackSize) {
 if (!bounds) return {x:0, y:0, w:fallbackSize, h:fallbackSize};
 const pad = 34;
 const cw = Math.max(420, (bounds.maxX - bounds.minX) + pad * 2);
 const ch = Math.max(300, (bounds.maxY - bounds.minY) + pad * 2);
 const cx = (bounds.minX + bounds.maxX) / 2, cy = (bounds.minY + bounds.maxY) / 2;
 const aspect = topologyAspect();
 let w, h;
 if (cw / ch >= aspect) { w = cw; h = cw / aspect; }
 else { h = ch; w = ch * aspect; }
 return {x: cx - w / 2, y: cy - h / 2, w, h};
}
function fitCamera(size) { return fitCameraForBounds(topologyBounds, size); }
function cameraForRender(cam, isAtFit, size) {
 const fitted = fitCamera(size);
 fitRefWidth = fitted.w;
 if (isAtFit) return fitted;
 const curW = finiteNumber(cam.w) || fitted.w, curH = finiteNumber(cam.h) || (curW / topologyAspect());
 const clampedW = clampValue(curW, fitted.w / 4, fitted.w * 2.2), ratio = clampedW / curW;
 return {x:cam.x, y:cam.y, w:clampedW, h:curH * ratio};
}
function zoomAt(cam, worldPoint, factor, refW) {
 const base = finiteNumber(refW) || fitRefWidth || topologySize || 1000;
 const current = finiteNumber(cam.w) || base, currentH = finiteNumber(cam.h) || (current / topologyAspect());
 const width = clampValue(current / (finiteNumber(factor) || 1), base / 4, base * 2.2), ratio = width / current;
 return {x:worldPoint.x - (worldPoint.x - finiteNumber(cam.x)) * ratio, y:worldPoint.y - (worldPoint.y - finiteNumber(cam.y)) * ratio, w:width, h:currentH * ratio};
}
function applyCamera() {
 const root = $('topology'), ref = fitRefWidth || topologySize || camera.w, h = camera.h || camera.w;
 root.setAttribute('viewBox',camera.x + ' ' + camera.y + ' ' + camera.w + ' ' + h);
 root.classList.toggle('zoomed-out',camera.w > ref / .72);
 const level = $('zoomLevel'); if (level) level.textContent = Math.round(ref / camera.w * 100) + '%';
}
function setCamera(next, manual = false) {
 const w = finiteNumber(next.w) || fitRefWidth || topologySize || 1;
 const h = finiteNumber(next.h) || finiteNumber(camera.h) || (w / topologyAspect());
 camera = {x:finiteNumber(next.x),y:finiteNumber(next.y),w,h};
 if (manual) atFit = false;
 applyCamera();
}
function fitTopology() { atFit = true; camera = fitCamera(topologySize || camera.w); fitRefWidth = camera.w; applyCamera(); }
function zoomStep(factor) { const ref = fitRefWidth || topologySize || camera.w, h = camera.h || camera.w; setCamera(zoomAt(camera,{x:camera.x + camera.w / 2,y:camera.y + h / 2},factor,ref),true); }
function clientToWorld(clientX, clientY) {
 const root = $('topology');
 try { const matrix = root.getScreenCTM && root.getScreenCTM(); if (matrix) return new DOMPoint(clientX,clientY).matrixTransform(matrix.inverse()); } catch { }
 const h = camera.h || camera.w;
 const rect = root.getBoundingClientRect(), scale = Math.min(rect.width / camera.w,rect.height / h) || 1;
 const offsetX = (rect.width - camera.w * scale) / 2, offsetY = (rect.height - h * scale) / 2;
 return {x:camera.x + (clientX - rect.left - offsetX) / scale,y:camera.y + (clientY - rect.top - offsetY) / scale};
}
function screenDeltaToWorld(deltaX, deltaY) { const start = clientToWorld(0,0), end = clientToWorld(deltaX,deltaY); return {x:end.x - start.x,y:end.y - start.y}; }
function clampAwayFromCenter(x, y, center, minDistance) {
 const dx = x - center, dy = y - center, distance = Math.hypot(dx,dy);
 if (distance >= minDistance) return {x,y};
 if (!distance) return {x:center + minDistance,y:center};
 return {x:center + dx / distance * minDistance,y:center + dy / distance * minDistance};
}
function positionWithLayout(autoX, autoY, offset, center, minDistance) {
 return clampAwayFromCenter(autoX + (offset ? finiteNumber(offset.dx) : 0),autoY + (offset ? finiteNumber(offset.dy) : 0),center,minDistance);
}
function wirePath(x, y, center) {
 const dx = x - center, dy = y - center;
 return routing === 'bezier' ? 'M '+x+' '+y+' C '+(x-dx*.2)+' '+(y-dy*.6)+' '+(center+dx*.3)+' '+(center+dy*.15)+' '+center+' '+center : 'M '+x+' '+y+' L '+x+' '+(center + dy*.25)+' Q '+x+' '+center+' '+(x-dx*.25)+' '+center+' L '+center+' '+center;
}
function clearPathEmphasis() {
 const root = $('topology'); if (!root) return;
 for (const path of root.querySelectorAll('.wire,.pair-link')) path.classList.remove('hovered','related','dimmed');
}
function emphasizePath(visible) {
 const root = $('topology'); if (!root) return;
 for (const path of root.querySelectorAll('.wire,.pair-link')) {
  path.classList.remove('hovered','related','dimmed');
  path.classList.add(path === visible ? 'hovered' : 'dimmed');
 }
}
function highlightPeerLinks(peerId) {
 const root = $('topology'); if (!root) return;
 for (const path of root.querySelectorAll('.wire,.pair-link')) {
  const related = path.dataset.peer === peerId || path.dataset.from === peerId || path.dataset.to === peerId;
  path.classList.remove('hovered'); path.classList.toggle('related',related); path.classList.toggle('dimmed',!related);
 }
}
function addInteractivePath(layer, attrs, title) {
 const visible = svg('path',{...attrs,'pointer-events':'none'});
 const hit = svg('path',{d:attrs.d,class:'hit-path',stroke:'transparent','stroke-width':'18','pointer-events':'stroke','vector-effect':'non-scaling-stroke'});
 for (const key of ['data-from','data-to','data-peer']) if (attrs[key] != null) hit.setAttribute(key,attrs[key]);
 hit.append(svg('title',{},title));
 hit.addEventListener('pointerenter',() => emphasizePath(visible));
 hit.addEventListener('pointerleave',clearPathEmphasis);
 hit.addEventListener('click',event => {
  const peerId = hit.getAttribute('data-peer');
  if (peerId) { selectPeer(peerId); return; }
  const from = hit.getAttribute('data-from'), to = hit.getAttribute('data-to');
  if (from && to) openPairPopover(from,to,event.clientX,event.clientY);
 });
 layer.append(hit,visible);
 return {visible,hit};
}
function scheduleCameraPan(next) {
 cameraDragNext = next;
 if (cameraDragFrame) return;
 cameraDragFrame = requestAnimationFrame(() => { cameraDragFrame = 0; const pending = cameraDragNext; cameraDragNext = null; if (pending) setCamera(pending,true); });
}
function flushCameraPan() {
 if (!cameraDragFrame) return;
 cancelAnimationFrame(cameraDragFrame); cameraDragFrame = 0;
 const pending = cameraDragNext; cameraDragNext = null;
 if (pending) setCamera(pending,true);
}
function schedulePeerGeometry() {
 if (dragFrame) return;
 dragFrame = requestAnimationFrame(() => { dragFrame = 0; renderTopology(); });
}
function startTopologyPinch() {
 const pts = Array.from(activeTouchPointers.values());
 if (pts.length < 2) return;
 flushCameraPan();
 if (dragFrame) { cancelAnimationFrame(dragFrame); dragFrame = 0; }
 cameraDrag = null;
 nodeDrag = null;
 const [a, b] = pts;
 const midX = (a.x + b.x) / 2, midY = (a.y + b.y) / 2;
 pinchState = {
  startDist: Math.max(10, Math.hypot(b.x - a.x, b.y - a.y)),
  startMidX: midX,
  startMidY: midY,
  startWorldMid: clientToWorld(midX, midY),
  startCam: {...camera},
 };
 $('topology').classList.add('panning');
 suppressClick = {id:'*',until:Date.now() + 450};
}
function topologyPointerDown(event) {
 if (event.pointerType !== 'touch' && event.button !== 0) return;
 if (event.pointerType === 'touch') {
  activeTouchPointers.set(event.pointerId, {x:event.clientX,y:event.clientY});
  if (activeTouchPointers.size >= 2) {
   startTopologyPinch();
   event.preventDefault();
   return;
  }
 }
 const card = event.target.closest('.peer-node');
 if (card && card.dataset.peer) {
  const point = paths.get(card.dataset.peer); if (!point) return;
  const world = clientToWorld(event.clientX,event.clientY);
  nodeDrag = {pointerId:event.pointerId,peerId:card.dataset.peer,startClientX:event.clientX,startClientY:event.clientY,active:false,grabDx:point.x - world.x,grabDy:point.y - world.y,lastX:point.x,lastY:point.y};
  return;
 }
 if (event.target.closest('.hit-path') || event.target.closest('.message-bubble')) return;
 cameraDrag = {pointerId:event.pointerId,startClientX:event.clientX,startClientY:event.clientY,camera:{...camera}};
 $('topology').classList.add('panning');
}
function topologyPointerMove(event) {
 if (event.pointerType === 'touch' && activeTouchPointers.has(event.pointerId)) {
  activeTouchPointers.set(event.pointerId, {x:event.clientX,y:event.clientY});
  if (pinchState && activeTouchPointers.size >= 2) {
   const [a, b] = Array.from(activeTouchPointers.values());
   const dist = Math.max(10, Math.hypot(b.x - a.x, b.y - a.y));
   const midX = (a.x + b.x) / 2, midY = (a.y + b.y) / 2;
   const factor = dist / pinchState.startDist;
   const zoomed = zoomAt(pinchState.startCam, pinchState.startWorldMid, factor, fitRefWidth || topologySize);
   const rect = $('topology').getBoundingClientRect();
   const scale = Math.min(rect.width / zoomed.w, rect.height / (zoomed.h || zoomed.w)) || 1;
   const dxWorld = (midX - pinchState.startMidX) / scale;
   const dyWorld = (midY - pinchState.startMidY) / scale;
   scheduleCameraPan({x:zoomed.x - dxWorld,y:zoomed.y - dyWorld,w:zoomed.w,h:zoomed.h});
   suppressClick = {id:'*',until:Date.now() + 450};
   event.preventDefault();
   return;
  }
 }
 let handled = false;
 if (cameraDrag && event.pointerId === cameraDrag.pointerId) {
  const delta = screenDeltaToWorld(event.clientX - cameraDrag.startClientX,event.clientY - cameraDrag.startClientY);
  scheduleCameraPan({x:cameraDrag.camera.x - delta.x,y:cameraDrag.camera.y - delta.y,w:cameraDrag.camera.w,h:cameraDrag.camera.h}); handled = true;
 }
 if (nodeDrag && event.pointerId === nodeDrag.pointerId) {
  const moved = Math.hypot(event.clientX - nodeDrag.startClientX,event.clientY - nodeDrag.startClientY);
  if (nodeDrag.active || moved > 4) {
   const point = clientToWorld(event.clientX,event.clientY), current = paths.get(nodeDrag.peerId);
   if (!current) { nodeDrag = null; return; }
   if (!nodeDrag.active) { nodeDrag.active = true; atFit = false; }
   const center = topologySize / 2, position = clampAwayFromCenter(point.x + nodeDrag.grabDx,point.y + nodeDrag.grabDy,center,Math.max(topologyRadius * .5,180)), auto = autoPositions.get(nodeDrag.peerId);
   if (auto) {
    const deltaX = position.x - finiteNumber(nodeDrag.lastX), deltaY = position.y - finiteNumber(nodeDrag.lastY), peer = peers().find(candidate => candidate.id === nodeDrag.peerId);
    layout[nodeDrag.peerId] = {dx:position.x - auto.x,dy:position.y - auto.y};
    if (peer && isHost(peer) && (deltaX || deltaY)) {
     for (const child of peers()) if (isAgent(child) && child.host_id === peer.id) {
      const offset = layout[child.id] || {dx:0,dy:0};
      layout[child.id] = {dx:finiteNumber(offset.dx) + deltaX,dy:finiteNumber(offset.dy) + deltaY};
     }
    }
    nodeDrag.lastX = position.x; nodeDrag.lastY = position.y;
    schedulePeerGeometry(); handled = true;
   }
  }
 }
 if (handled) event.preventDefault();
}
function topologyPointerEnd(event) {
 if (activeTouchPointers.has(event.pointerId)) {
  activeTouchPointers.delete(event.pointerId);
  if (pinchState) {
   if (activeTouchPointers.size >= 2) {
    startTopologyPinch();
   } else {
    flushCameraPan();
    pinchState = null;
    suppressClick = {id:'*',until:Date.now() + 350};
    if (activeTouchPointers.size === 1) {
     const [[remId, rem]] = Array.from(activeTouchPointers.entries());
     cameraDrag = {pointerId:remId,startClientX:rem.x,startClientY:rem.y,camera:{...camera}};
    } else {
     $('topology').classList.remove('panning');
    }
   }
   return;
  }
 }
 if (cameraDrag && event.pointerId === cameraDrag.pointerId) { flushCameraPan(); cameraDrag = null; $('topology').classList.remove('panning'); }
 if (nodeDrag && event.pointerId === nodeDrag.pointerId) {
  const active = nodeDrag.active, peerId = nodeDrag.peerId;
  if (dragFrame) { cancelAnimationFrame(dragFrame); dragFrame = 0; }
  if (active) { renderTopology(); saveLayout(); suppressClick = {id:peerId,until:Date.now() + 350}; }
  nodeDrag = null;
 }
}
let latest = null, displayed = null, source = null, generation = 0, paused = false, live = false, bootstrapInFlight = false;
const deltaSync = {
 mode: 'legacy',
 epoch: '',
 lastAppliedSeq: -1,
 streamSeq: -1,
 resetBarrier: null,
 resyncing: false,
 mutationEffects: new Map(),
};
function noteDeltaMutationEffect(mutationId, seq) {
 const key = text(mutationId).trim();
 if (!key) return true;
 if (deltaSync.mutationEffects.has(key)) return false;
 deltaSync.mutationEffects.set(key, Number(seq) || 0);
 if (deltaSync.mutationEffects.size > 300) {
  const oldest = deltaSync.mutationEffects.keys().next().value;
  deltaSync.mutationEffects.delete(oldest);
 }
 return true;
}
let selected = '', filter = 'all', routing = 'bezier', motion = 'packet', tab = 'peers';
let paths = new Map(), autoPositions = new Map(), wireNodes = new Map(), signalNodes = new Map(), signalLayer = null, flowLayer = null, linkLayer = null, linkPaintLayer = null, bubbleLayer = null, topologySize = 0, topologyRadius = 0, topologyBounds = null, fitRefWidth = 0, deferredPulses = [], deferredLiveEffects = [], probing = false;
let liveFlows = [], flowTimer = null, flowSeq = 0, bubbles = [], bubbleSeq = 0;
let camera = {x:0,y:0,w:1000,h:650}, atFit = true, layout = loadLayout(), cameraDrag = null, nodeDrag = null, dragFrame = 0, cameraDragFrame = 0, cameraDragNext = null, suppressClick = {id:'',until:0}, activeTouchPointers = new Map(), pinchState = null;
let peerColors = loadColors();
const FLOW_LIFETIME = 12000, BUBBLE_LIFETIME = 60000, BUBBLE_FADE = 15000;
const peers = () => displayed ? displayed.peers : [];
function isPeerWorking(peer) {
 const act = typeof peerActivity === 'function' ? peerActivity(peer).state : '';
 return act === 'working' || act === 'waiting';
}
function filtered() { return orderedPeers().filter(peer => filter === 'all' || (filter === 'online' && online(peer)) || (filter === 'working' && isPeerWorking(peer)) || (filter === 'offline' && !online(peer)) || (filter === 'managed' && managed(peer))); }
// Dedicated Topology-only composer. `peers()` never grows a synthetic HubBot entry: the
// managed built-in node exists solely inside the live topology canvas.
function topologyPeers() {
 const visible = filtered();
 if (filter === 'offline') return visible;
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 if (!hb) return visible;
 if (filter === 'working' && hb.activity !== 'working') return visible;
 if (visible.some(peer => isHubBot(peer))) return visible;
 const topologyHubBotPeer = { ...hubBotPeer(hb), managed: true };
 return topologyHubBotPeer ? [...visible, topologyHubBotPeer] : visible;
}
function normalize(data) {
 if (!data || typeof data !== 'object' || !Array.isArray(data.peers)) throw new Error('Invalid broker snapshot');
 const normalizedApprovals = Array.isArray(data.approvals) ? data.approvals : [];
 return {
  ...data,
  peers: data.peers.filter(p => p && typeof p.id === 'string'),
  deleted_peers: Array.isArray(data.deleted_peers) ? data.deleted_peers.filter(p => p && typeof p.id === 'string') : [],
  rooms: Array.isArray(data.rooms) ? data.rooms.filter(r => r && typeof r.id === 'string' && Array.isArray(r.members)).map(r => ({id:text(r.id),name:text(r.name),members:r.members.map(text).filter(Boolean),bot_relay:Boolean(r.bot_relay),color:typeof normalizeTopicColorId === 'function' ? normalizeTopicColorId(r.color) : null})) : null,
  topic_colors: data.topic_colors && typeof data.topic_colors === 'object' && !Array.isArray(data.topic_colors) ? Object.fromEntries(Object.entries(data.topic_colors).filter(([k, v]) => typeof k === 'string' && (typeof normalizeTopicColorId === 'function' ? normalizeTopicColorId(v) : false))) : {},
  tasks: Array.isArray(data.tasks) ? data.tasks.filter(x => x && typeof x === 'object') : [],
  task_counts: data.task_counts && typeof data.task_counts === 'object' ? data.task_counts : null,
  auto_task_enabled: data.auto_task_enabled === true,
  recent_messages: Array.isArray(data.recent_messages) ? data.recent_messages.filter(m => m && typeof m === 'object') : [],
  topology_edges: Array.isArray(data.topology_edges) ? data.topology_edges.filter(e => e && typeof e === 'object') : [],
  approvals: Array.isArray(data.approvals) ? data.approvals : [],
  pending_approvals_count: data.pending_approvals_count != null && Number.isFinite(Number(data.pending_approvals_count)) ? Number(data.pending_approvals_count) : normalizedApprovals.filter(a => a && a.status === 'pending').length,
 };
}
function approvalForMessage(item) {
 if (!item || !displayed || !Array.isArray(displayed.approvals)) return null;
 const body = text(item.text);
 const requestMatch = /\[승인요청 #(\d+)\]/.exec(body);
 const requestId = requestMatch ? Number(requestMatch[1]) : null;
 return displayed.approvals.find(a => {
  if (!a || typeof a !== 'object') return false;
  const directRelayMatch = item.id != null && a.relay_message_id != null && Number(a.relay_message_id) === Number(item.id);
  const groupedRelayMatch = Array.isArray(item.ids) && item.ids.some(id => a.relay_message_id != null && Number(a.relay_message_id) === Number(id));
  const requestMatchById = requestId != null && Number(a.id) === requestId;
  return directRelayMatch || groupedRelayMatch || requestMatchById;
 }) || null;
}
function approvalStatusInfo(status, replacedBy = null) {
 const key = text(status).toLowerCase();
 if (replacedBy != null) return {key, label:t('🔁 #' + replacedBy + '에 합쳐짐','🔁 Merged into #' + replacedBy)};
 if (key === 'approved') return {key, label:t('✅ 승인됨','✅ Approved')};
 if (key === 'rejected') return {key, label:t('❌ 거절됨','❌ Rejected')};
 if (key === 'revised') return {key, label:t('💬 수정 지시','💬 Revision Requested')};
 if (key === 'cancelled') return {key, label:t('🚫 취소됨','🚫 Cancelled')};
 return {key:'pending', label:t('⏳ 승인 대기','⏳ Pending Approval')};
}
let soundAlertEnabled = false;
try { soundAlertEnabled = localStorage.getItem('peers_bridge.soundAlert') === '1'; } catch {}
let lastKnownPendingApprovalIds = null;
function playNotificationChime() {
 if (!soundAlertEnabled) return;
 if (typeof quietHoursCfg !== 'undefined' && isWithinQuietHours(new Date(), quietHoursCfg)) return;
 try {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return;
  const ctx = new Ctx();
  const now = ctx.currentTime;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = 'sine';
  osc.frequency.setValueAtTime(660, now);
  osc.frequency.setValueAtTime(880, now + 0.06);
  gain.gain.setValueAtTime(0.001, now);
  gain.gain.exponentialRampToValueAtTime(0.08, now + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.001, now + 0.16);
  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(now);
  osc.stop(now + 0.17);
  setTimeout(() => { try { ctx.close(); } catch {} }, 250);
 } catch {}
}
function setKtmBtnLabel(btn, label) {
 if (!btn) return;
 const lbl = btn.querySelector('.ktm-btn-lbl');
 if (lbl) lbl.textContent = label;
 else btn.textContent = label;
}
function setKtmBtnIconSwap(btn, showOn) {
 if (!btn) return;
 const onIco = btn.querySelector('.ktm-ico-on');
 const offIco = btn.querySelector('.ktm-ico-off');
 if (onIco) onIco.hidden = !showOn;
 if (offIco) offIco.hidden = Boolean(showOn);
}
function syncSoundBtnUi() {
 const btn = $('ktmSoundBtn');
 if (!btn) return;
 setKtmBtnIconSwap(btn, soundAlertEnabled);
 btn.setAttribute('aria-pressed', String(soundAlertEnabled));
 const lbl = soundAlertEnabled ? t('알림음 끄기', 'Mute sound chime') : t('알림음 켜기', 'Enable sound chime');
 btn.setAttribute('aria-label', lbl);
 btn.title = lbl;
 if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
}
function closeApprovalsPopover(restoreFocus = false) {
 const pop = $('ktmApprovalsPopover');
 if (pop) pop.hidden = true;
 const allBtn = $('ktmApprovalsAllBtn');
 if (allBtn) {
  allBtn.setAttribute('aria-expanded', 'false');
  if (restoreFocus) allBtn.focus();
 }
}
function renderApprovalsPopover() {
 const pop = $('ktmApprovalsPopover'), body = $('ktmApprovalsPopList');
 if (!pop || !body) return;
 const pending = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 body.replaceChildren();
 if (!pending.length) {
  body.append(el('p', 'empty', t('대기 중인 승인 요청이 없습니다.', 'No pending approvals.')));
  return;
 }
 for (const ap of pending) {
  const item = el('div', 'ktm-ap-pop-item');
  const reqId = text(ap.requester_id || ap.requester_peer_id || ap.from_id || '');
  const reqAlias = reqId ? displayName(reqId, ap.requester_alias) : text(ap.requester_alias || ap.requester_name || '');
  const head = el('div', 'kt-approval-head');
  head.append(el('span', 'kt-approval-id', '#' + text(ap.id)), el('strong', 'kt-approval-title', (reqAlias ? reqAlias + ' · ' : '') + text(ap.title || ap.summary || t('승인 요청', 'Approval request'))));
  item.append(head);
  if (text(ap.summary).trim() && text(ap.summary).trim() !== text(ap.title).trim()) {
   item.append(el('div', 'kt-approval-summary', clipText(ap.summary, 140)));
  }
  const needsInput = typeof approvalRequiresInput === 'function' && approvalRequiresInput(ap);
  const acts = el('div', 'kt-approval-actions');
  const approveBtn = el('button', 'ktm-approval-quick-approve', t('✅ 승인', '✅ Approve'));
  const rejectBtn = el('button', 'ktm-approval-quick-reject', t('❌ 거절', '❌ Reject'));
  const reviseToggle = el('button', '', t('💬 수정', '💬 Revise'));
  const cancelBtn = el('button', 'kt-approval-cancel', t('취소', 'Cancel'));
  const openBtn = el('button', '', needsInput ? t('입력하기', 'Fill in') : t('열기', 'Open'));
  for (const b of [approveBtn, rejectBtn, reviseToggle, cancelBtn, openBtn]) b.type = 'button';
  approveBtn.hidden = needsInput;
  approveBtn.addEventListener('click', ev => { ev.stopPropagation(); void submitApprovalDecision(ap, 'approved', '', item); });
  rejectBtn.addEventListener('click', ev => { ev.stopPropagation(); void submitApprovalDecision(ap, 'rejected', '', item); });
  cancelBtn.addEventListener('click', ev => { ev.stopPropagation(); void submitApprovalCancel(ap, item); });
  openBtn.disabled = false;
  openBtn.addEventListener('click', ev => {
   ev.stopPropagation();
   closeApprovalsPopover(false);
   if (needsInput && typeof focusApprovalFullCard === 'function') { focusApprovalFullCard(ap); return; }
   void openObjectThread('approval', ap.id);
  });
  const noteRow = el('div', 'kt-approval-note-editor');
  noteRow.hidden = true;
  const noteInput = document.createElement('input');
  noteInput.type = 'text';
  noteInput.className = 'kt-approval-note-input';
  noteInput.maxLength = 500;
  noteInput.placeholder = t('수정 지시 내용 (필수)…', 'Revision note (required)…');
  noteInput.setAttribute('aria-label', t('수정 지시 내용', 'Revision instructions'));
  const noteSend = el('button', 'primary kt-approval-note-send', t('전송', 'Send'));
  noteSend.type = 'button';
  const sendRevise = () => {
   const note = noteInput.value.trim();
   if (!note) {
    status('ktmStatus', t('수정 지시 내용을 입력해 주세요.', 'Enter revision instructions.'));
    noteInput.focus();
    return;
   }
   void submitApprovalDecision(ap, 'revised', note, item);
  };
  reviseToggle.addEventListener('click', ev => {
   ev.stopPropagation();
   noteRow.hidden = !noteRow.hidden;
   if (!noteRow.hidden) noteInput.focus();
  });
  noteSend.addEventListener('click', ev => { ev.stopPropagation(); sendRevise(); });
  noteInput.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); ev.stopPropagation(); sendRevise(); } });
  noteRow.append(noteInput, noteSend);
  acts.append(approveBtn, rejectBtn, reviseToggle, cancelBtn, openBtn);
  item.append(acts, noteRow);
  body.append(item);
 }
}
function renderKtmApprovalBanner() {
 // Keep the in-chat approval sheet in step with every approval refresh.
 if (typeof syncInChatApprovalForm === 'function') syncInChatApprovalForm();
 const banner = $('ktmApprovalBanner');
 if (!banner) return;
 const pending = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 banner.replaceChildren();
 if (!pending.length) {
  banner.hidden = true;
  closeApprovalsPopover(false);
  return;
 }
 const first = pending[0];
 const needsInput = typeof approvalRequiresInput === 'function' && approvalRequiresInput(first);
 const requesterId = text(first.requester_id || first.requester_peer_id || first.from_id || '');
 const requesterAlias = requesterId ? displayName(requesterId, first.requester_alias) : text(first.requester_alias || first.requester_name || '');
 const title = clipText(text(first.title || first.summary || t('승인 요청','Approval request')), 48);
 const label = el('span','ktm-approval-banner-label','🔔 ' + t('승인 대기','Pending approvals') + ' (' + pending.length + ')');
 const summary = el('span','ktm-approval-banner-text',(requesterAlias ? requesterAlias + ' · ' : '') + title);
 summary.title = text(first.title || first.summary || '');
 const quickActs = el('div', 'ktm-approval-quick-acts');
 const approveBtn = el('button', 'ktm-approval-quick-approve', t('승인', 'Approve'));
 approveBtn.type = 'button';
 approveBtn.hidden = needsInput;
 approveBtn.addEventListener('click', event => {
  event.stopPropagation();
  void submitApprovalDecision(first, 'approved', '', banner);
 });
 const rejectBtn = el('button', 'ktm-approval-quick-reject', t('거절', 'Reject'));
 rejectBtn.type = 'button';
 rejectBtn.addEventListener('click', event => {
  event.stopPropagation();
  void submitApprovalDecision(first, 'rejected', '', banner);
 });
 const canonicalRoomId = resolveCanonicalApprovalRoomId(first);
 const openBtn = el('button','ktm-approval-open',needsInput ? t('입력하기','Fill in') : t('열기','Open'));
 openBtn.type = 'button';
 openBtn.disabled = !canonicalRoomId && !needsInput;
 openBtn.addEventListener('click',event => {
  event.stopPropagation();
  if (needsInput && typeof focusApprovalFullCard === 'function') { focusApprovalFullCard(first); return; }
  if (canonicalRoomId) openMessengerRoom(canonicalRoomId);
 });
 quickActs.append(approveBtn, rejectBtn, openBtn);
 if (pending.length > 1) {
  const allBtn = el('button', 'ktm-approval-all-btn', t('전체 보기 (' + pending.length + ')', 'View All (' + pending.length + ')'));
  allBtn.type = 'button';
  allBtn.id = 'ktmApprovalsAllBtn';
  allBtn.setAttribute('aria-controls', 'ktmApprovalsPopover');
  allBtn.setAttribute('aria-expanded', String($('ktmApprovalsPopover') ? !$('ktmApprovalsPopover').hidden : false));
  allBtn.addEventListener('click', event => {
   event.stopPropagation();
   const pop = $('ktmApprovalsPopover');
   if (!pop) return;
   if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(false);
   const willOpen = pop.hidden;
   if (willOpen) renderApprovalsPopover();
   pop.hidden = !willOpen;
   allBtn.setAttribute('aria-expanded', String(willOpen));
  });
  quickActs.append(allBtn);
 }
 banner.append(label, summary, quickActs);
 banner.hidden = false;
 if ($('ktmApprovalsPopover') && !$('ktmApprovalsPopover').hidden) renderApprovalsPopover();
}
async function submitApprovalDecision(ap, decision, note = '', card = null, selectedOption = null, extraPayload = undefined) {
 if (!ap || ap.id == null) return;
 const buttons = card ? [...card.querySelectorAll('button')] : [];
 const inputs = card ? [...card.querySelectorAll('.kt-approval-note-input')] : [];
 for (const btn of buttons) btn.disabled = true;
 for (const inp of inputs) inp.disabled = true;
 const decidingSecret =
  (typeof approvalRequiresVaultAdmin === 'function' && approvalRequiresVaultAdmin(ap)) ||
  (Array.isArray(ap.fields) && ap.fields.some(field => field && text(field.type).trim().toLowerCase() === 'secret')) ||
  Boolean(ap.vault_lease);
 let vaultAdminToken = null;
 if (decidingSecret) {
  try {
   vaultAdminToken = typeof ensureVaultAdminUnlocked === 'function' ? await ensureVaultAdminUnlocked() : null;
  } catch (error) {
   status('ktmStatus', error && error.message ? error.message : String(error));
   vaultAdminToken = null;
  }
  if (!vaultAdminToken) {
   for (const btn of buttons) btn.disabled = false;
   for (const inp of inputs) inp.disabled = false;
   return;
  }
 }
 try {
  if (decision === 'revised') {
   const revisedOptions = { method: 'POST', body: JSON.stringify({ decision: 'revised', note, decided_by: (mePeer() && mePeer().id) || 'dashboard' }) };
   if (decidingSecret && vaultAdminToken) revisedOptions.headers = { 'X-Vault-Admin-Token': vaultAdminToken };
   await api('/api/approvals/' + ap.id + '/decide', revisedOptions);
  } else {
   const body = { decision, decided_by: (mePeer() && mePeer().id) || 'dashboard' };
   if (decidingSecret) body.secret_capable = true;
   if (selectedOption) body.selected_option = selectedOption;
   let extra = extraPayload && typeof extraPayload === 'object' ? extraPayload : null;
   if (extraPayload === undefined && typeof approvalDecisionPayload === 'function') extra = approvalDecisionPayload(ap, card, selectedOption);
   if (extra && typeof extra === 'object') {
    if (Array.isArray(extra.selected_options)) body.selected_options = extra.selected_options.map(value => text(value)).filter(Boolean);
    if (typeof extra.other_text === 'string' && extra.other_text.trim()) body.other_text = extra.other_text.trim();
    if (extra.answers && typeof extra.answers === 'object' && !Array.isArray(extra.answers)) body.answers = extra.answers;
   }
   const requestOptions = { method: 'POST', body: JSON.stringify(body) };
   if (decidingSecret && vaultAdminToken) requestOptions.headers = { 'X-Vault-Admin-Token': vaultAdminToken };
   await api('/api/approvals/' + ap.id + '/decide', requestOptions);
  }
 } catch (error) {
  if (error && error.status === 409) {
   if (typeof clearCeoInboxFocusApproval === 'function') clearCeoInboxFocusApproval(ap.id);
   if (typeof clearApprovalFormDraft === 'function') clearApprovalFormDraft(ap.id);
   try { await refresh(); } catch {}
   if (typeof finishInChatApprovalForm === 'function') finishInChatApprovalForm(ap.id);
   if (typeof finishReviewDecisionApproval === 'function') finishReviewDecisionApproval(ap.id);
   try { await refreshCeoInbox(); } catch {}
   return;
  }
  status('ktmStatus', error && error.message ? error.message : String(error));
  for (const btn of buttons) btn.disabled = false;
  for (const inp of inputs) inp.disabled = false;
  return;
 }
 if (typeof clearCeoInboxFocusApproval === 'function') clearCeoInboxFocusApproval(ap.id);
 if (typeof clearApprovalSecretInputs === 'function') clearApprovalSecretInputs(card || (typeof document !== 'undefined' ? document : null));
 if (typeof clearApprovalFormDraft === 'function') clearApprovalFormDraft(ap.id);
 try { await refresh(); } catch (error) { status('ktmStatus', error && error.message ? error.message : String(error)); }
 if (typeof finishInChatApprovalForm === 'function') finishInChatApprovalForm(ap.id);
 if (typeof finishReviewDecisionApproval === 'function') finishReviewDecisionApproval(ap.id);
 try { await refreshCeoInbox(); } catch {}
 if (typeof flushApprovalFormDeferredRefreshes === 'function') flushApprovalFormDeferredRefreshes();
}
async function submitApprovalCancel(ap, card = null) {
 if (!ap || ap.id == null) return;
 const buttons = card ? [...card.querySelectorAll('button')] : [];
 const inputs = card ? [...card.querySelectorAll('.kt-approval-note-input')] : [];
 for (const btn of buttons) btn.disabled = true;
 for (const inp of inputs) inp.disabled = true;
 try {
  await api('/api/approvals/' + ap.id + '/cancel', {
   method: 'POST',
   body: JSON.stringify({ decided_by: (mePeer() && mePeer().id) || 'dashboard' }),
  });
  if (typeof clearCeoInboxFocusApproval === 'function') clearCeoInboxFocusApproval(ap.id);
  if (typeof clearApprovalFormDraft === 'function') clearApprovalFormDraft(ap.id);
 } catch (error) {
  if (error && error.status === 409) {
   if (typeof clearCeoInboxFocusApproval === 'function') clearCeoInboxFocusApproval(ap.id);
   try { await refresh(); } catch {}
   if (typeof finishInChatApprovalForm === 'function') finishInChatApprovalForm(ap.id);
   if (typeof finishReviewDecisionApproval === 'function') finishReviewDecisionApproval(ap.id);
   try { await refreshCeoInbox(); } catch {}
   return;
  }
  status('ktmStatus', error && error.message ? error.message : String(error));
  for (const btn of buttons) btn.disabled = false;
  for (const inp of inputs) inp.disabled = false;
  return;
 }
 try { await refresh(); } catch (error) { status('ktmStatus', error && error.message ? error.message : String(error)); }
 if (typeof finishInChatApprovalForm === 'function') finishInChatApprovalForm(ap.id);
 if (typeof finishReviewDecisionApproval === 'function') finishReviewDecisionApproval(ap.id);
 try { await refreshCeoInbox(); } catch {}
 if (typeof flushApprovalFormDeferredRefreshes === 'function') flushApprovalFormDeferredRefreshes();
}
function renderApprovalCard(ap, surfaceKey = '') {
 if (!ap || typeof ap !== 'object') return null;
 const info = approvalStatusInfo(ap.status, ap.replaced_by);
 const card = el('div','kt-approval-card is-' + info.key);
 card.dataset.approvalId = text(ap.id);
 const head = el('div','kt-approval-head');
 head.append(el('span','kt-approval-pill is-' + info.key,info.label),el('span','kt-approval-id','#' + text(ap.id)));
 if (text(ap.source_room_id).startsWith('peer:')) head.append(el('span','kt-approval-source',t('🤖 봇 대화방에서 자동 전달됨','🤖 Auto-forwarded from bot chat')));
 const threadBtn = el('button','kt-approval-thread-btn object-thread-btn',t('스레드 열기','Open Thread'));
 threadBtn.type = 'button';
 threadBtn.dataset.objectThreadOpen = 'approval';
 threadBtn.setAttribute('aria-label', t('승인 #' + text(ap.id) + ' 스레드 열기', 'Open approval #' + text(ap.id) + ' thread'));
 threadBtn.addEventListener('click', event => {
  event.preventDefault();
  event.stopPropagation();
  void openObjectThread('approval', ap.id);
 });
 head.append(threadBtn);
 const body = el('div','kt-approval-body');
 if (text(ap.title).trim()) body.append(el('strong','kt-approval-title',ap.title));
 if (text(ap.summary).trim()) body.append(el('div','kt-approval-summary',ap.summary));
 card.append(head,body);
 if (typeof renderApprovalVaultLeaseBanner === 'function') renderApprovalVaultLeaseBanner(ap, card);
 if (info.key === 'pending') {
  if (typeof approvalCardNeedsDelegatedForm === 'function' && typeof renderDelegatedApprovalCardForm === 'function' && approvalCardNeedsDelegatedForm(ap)) {
   renderDelegatedApprovalCardForm(ap, card, surfaceKey);
   return card;
  }
  const options = (Array.isArray(ap.options) ? ap.options : []).map(opt => text(opt).trim()).filter(Boolean);
  const noteWrap = el('div','kt-approval-note-editor');
  noteWrap.hidden = true;
  const noteInput = document.createElement('input');
  noteInput.className = 'kt-approval-note-input';
  noteInput.type = 'text';
  noteInput.maxLength = 500;
  noteInput.placeholder = t('수정 지시 내용을 입력…','Describe the requested revision…');
  noteInput.setAttribute('aria-label', t('수정 지시 내용', 'Revision instructions'));
  const noteSend = el('button','kt-approval-note-send',t('지시 보내기','Send instructions'));
  noteSend.type = 'button';
  const submitRevision = () => {
   const note = noteInput.value.trim();
   if (!note) {
    status('ktmStatus',t('수정 지시 내용을 입력해 주세요.','Enter revision instructions.'));
    noteInput.focus();
    return;
   }
   void submitApprovalDecision(ap,'revised',note,card);
  };
  noteSend.addEventListener('click',event => { event.stopPropagation(); submitRevision(); });
  noteInput.addEventListener('click',event => event.stopPropagation());
  noteInput.addEventListener('keydown',event => {
   if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); submitRevision(); }
  });
  noteWrap.append(noteInput,noteSend);
  if (options.length >= 2) {
   // Multi-choice card: one dedicated button per option (clicking one approves
   // with that `selected_option`), plus the classic reject/revise/cancel row below.
   const optionWrap = el('div','kt-approval-options');
   optionWrap.setAttribute('role','group');
   optionWrap.setAttribute('aria-label',t('선택지 중 하나를 골라 승인','Pick one option to approve'));
   for (const opt of options) {
    const optionBtn = el('button','kt-approval-option-btn',opt);
    optionBtn.type = 'button';
    optionBtn.title = t('이 선택지로 승인','Approve with this option');
    optionBtn.setAttribute('aria-label',t('승인: ','Approve: ') + opt);
    optionBtn.addEventListener('click',event => { event.stopPropagation(); void submitApprovalDecision(ap,'approved','',card,opt); });
    optionWrap.append(optionBtn);
   }
   const actions = el('div','kt-approval-actions');
   const rejectBtn = el('button','kt-approval-reject',t('❌ 거절','❌ Reject'));
   const reviseBtn = el('button','kt-approval-revise',t('💬 수정 지시','💬 Revise'));
   const cancelBtn = el('button','kt-approval-cancel',t('취소','Cancel'));
   for (const btn of [rejectBtn,reviseBtn,cancelBtn]) btn.type = 'button';
   rejectBtn.addEventListener('click',event => { event.stopPropagation(); void submitApprovalDecision(ap,'rejected','',card); });
   cancelBtn.addEventListener('click',event => { event.stopPropagation(); void submitApprovalCancel(ap,card); });
   reviseBtn.addEventListener('click',event => {
    event.stopPropagation();
    noteWrap.hidden = !noteWrap.hidden;
    if (!noteWrap.hidden) noteInput.focus();
   });
   actions.append(rejectBtn,reviseBtn,cancelBtn);
   card.append(optionWrap,actions,noteWrap);
  } else {
   const actions = el('div','kt-approval-actions');
   const approveBtn = el('button','kt-approval-approve',t('✅ 승인','✅ Approve'));
   const rejectBtn = el('button','kt-approval-reject',t('❌ 거절','❌ Reject'));
   const reviseBtn = el('button','kt-approval-revise',t('💬 수정 지시','💬 Revise'));
   const cancelBtn = el('button','kt-approval-cancel',t('취소','Cancel'));
   for (const btn of [approveBtn,rejectBtn,reviseBtn,cancelBtn]) btn.type = 'button';
   approveBtn.addEventListener('click',event => { event.stopPropagation(); void submitApprovalDecision(ap,'approved','',card); });
   rejectBtn.addEventListener('click',event => { event.stopPropagation(); void submitApprovalDecision(ap,'rejected','',card); });
   cancelBtn.addEventListener('click',event => { event.stopPropagation(); void submitApprovalCancel(ap,card); });
   reviseBtn.addEventListener('click',event => {
    event.stopPropagation();
    noteWrap.hidden = !noteWrap.hidden;
    if (!noteWrap.hidden) noteInput.focus();
   });
   actions.append(approveBtn,rejectBtn,reviseBtn,cancelBtn);
   card.append(actions,noteWrap);
  }
 } else {
  if (typeof clearApprovalFormDraft === 'function') clearApprovalFormDraft(ap.id);
  const delegatedSummary = typeof renderApprovalAnswersSummary === 'function' ? renderApprovalAnswersSummary(ap, card) : false;
  if (delegatedSummary) return card;
  const chosen = text(ap.selected_option).trim();
  const resolutionNote = text(ap.decision_note).trim();
  if (chosen) {
   card.append(el('div','kt-approval-resolution','✅ ' + t('선택','Choice') + ': ' + chosen));
   const extra = resolutionNote.startsWith(chosen)
    ? resolutionNote.slice(chosen.length).replace(/^\s*[—-]+\s*/, '').trim()
    : resolutionNote;
   if (extra) card.append(el('div','kt-approval-resolution','💬 ' + extra));
  } else if (resolutionNote) {
   card.append(el('div','kt-approval-resolution','💬 ' + resolutionNote));
  }
 }
 return card;
}
let tokenDialogRequired = false, tokenFlowSeq = 0;
let tokenFlowState = { active: false, candidate: '', clearMode: false, phase: 'idle', peerCount: 0, errorCode: '', errorHttp: 0, errorDetail: '', showCfReauth: false };
const tokenProbeMeta = { attempts: 0, lastSuccessAt: null };
let savedTokenClearInterval = 0, savedTokenClearRemaining = 0;
function resetTokenInputReveal() {
 setTokenInputVisibility($('tokenInput'), $('tokenInputRevealBtn'), false, lang);
}
function clearSavedTokenCountdown(resetLabel = true) {
 if (savedTokenClearInterval) {
  clearInterval(savedTokenClearInterval);
  savedTokenClearInterval = 0;
 }
 savedTokenClearRemaining = 0;
 const btn = $('copySavedToken');
 if (resetLabel && btn) {
  btn.classList.remove('copied');
  btn.textContent = t('📋 현재 토큰 복사', '📋 Copy Current Token');
 }
}
function setConnection(connected, label) { const changed = live !== connected; live = connected; if (changed && displayed) render(); $('sseDot').classList.toggle('off', !connected); $('sseDot').setAttribute('aria-label', connected ? 'Stream connected' : 'Stream disconnected'); $('connection').textContent = label || (connected ? 'LIVE STREAM' : 'RECONNECTING'); const ring = document.getElementById('hubRing'); if (ring) ring.classList.toggle('live', live); if ($('tokenDialog') && $('tokenDialog').open && !tokenFlowState.active) renderTokenDialogMeta(); if (typeof updateNetDiagStrip === 'function') updateNetDiagStrip({ connected, label: $('connection').textContent }); }
function syncSavedTokenTools() {
 const curTok = effectiveMcpToken();
 const cookieSession = hubSessionAuthenticated && hubAuthRequired;
 if ($('savedTokenTools')) $('savedTokenTools').hidden = tokenFlowState.active || (!curTok && !cookieSession && !live);
 const expiring = cookieSession && hubSessionVia === 'cookie' && sessionExpiresInSec !== null ? sessionExpiryLabel(sessionExpiresInSec) : '';
 if ($('savedTokenState')) $('savedTokenState').textContent = expiring ? t(expiring + ' 다시 로그인 필요', 'Sign in again in ' + expiring) : token ? t('이 탭에서만 보관', 'Held in this tab') : (cookieSession && !curTok ? t('로그인 세션 연결됨', 'Sign-in session active') : t('허브 인증됨', 'Hub Ready'));
 if ($('installCopyHubToken')) $('installCopyHubToken').hidden = !curTok && !live;
 if (typeof syncMobilePairUi === 'function') syncMobilePairUi();
}
function renderTokenFlow() {
 const s = tokenFlowState;
 if ($('tokenStep1')) $('tokenStep1').className = 'token-step is-ok';
 if ($('tokenStep1Num')) $('tokenStep1Num').textContent = '✓';
 if ($('tokenStep1Title')) setKubBtnLabel('tokenStep1Title', t('1단계 · 인증 정보 확인', 'Step 1 · Auth Check'));
 if ($('tokenStep1Sub')) $('tokenStep1Sub').textContent = (s.clearMode || !s.candidate)
  ? t('토큰 없이 로컬 무인증 연결 확인 준비 완료', 'Ready to verify local unauthenticated hub')
  : t('토큰 준비 완료', 'Auth credentials ready');
 const step2 = $('tokenStep2'), step2Num = $('tokenStep2Num'), step2Title = $('tokenStep2Title'), step2Sub = $('tokenStep2Sub');
 const cfWrap = $('tokenFlowCfWrap'), cfLink = $('tokenFlowReauthLink');
 if (s.phase === 'testing') {
  if (step2) step2.className = 'token-step is-active';
  if (step2Num) step2Num.textContent = '2';
  if (step2Title) { setKubSlotIcon(step2Title, 'plug', 'sm'); setKubBtnLabel(step2Title, t('2단계 · 허브 연결 테스트', 'Step 2 · Hub Connection Test')); }
  if (step2Sub) step2Sub.textContent = t('허브 응답 확인 중…', 'Checking hub response…');
  if (cfWrap) cfWrap.hidden = true;
 } else if (s.phase === 'ok') {
  if (step2) step2.className = 'token-step is-ok';
  if (step2Num) step2Num.textContent = '✓';
  if (step2Title) { setKubSlotIcon(step2Title, 'check', 'sm'); setKubBtnLabel(step2Title, t('2단계 · 허브 연결 테스트', 'Step 2 · Hub Connection Test')); }
  if (step2Sub) step2Sub.textContent = t('허브 연결 성공 (봇 ' + s.peerCount + '개)', 'Connected (' + s.peerCount + ' bots)');
  if (cfWrap) cfWrap.hidden = true;
 } else if (s.phase === 'error') {
  if (step2) step2.className = 'token-step is-err';
  if (step2Num) step2Num.textContent = '!';
  if (step2Title) { setKubSlotIcon(step2Title, 'alert', 'sm'); setKubBtnLabel(step2Title, t('2단계 · 연결 실패', 'Step 2 · Connection failed')); }
  let reason = '';
  if (s.errorCode === 'need_token') {
   reason = t('이 허브는 토큰 인증이 필요합니다. 입력 화면으로 돌아가 유효한 토큰을 입력하세요.', 'This hub requires a hub token. Go back and enter a valid token.');
  } else if (s.errorCode === 'cf') {
   reason = t('토큰이 일치하지 않거나 Cloudflare 인증이 필요합니다. 아래 링크로 다시 인증한 뒤 재시도하세요.', 'Token mismatch or Cloudflare authentication is required. Re-authenticate via the link below and retry.');
  } else if (s.errorCode === 'auth') {
   reason = t('토큰이 일치하지 않거나 Cloudflare 인증이 필요합니다' + (s.errorHttp ? ' (HTTP ' + s.errorHttp + ')' : ''), 'Token mismatch or Cloudflare authentication is required' + (s.errorHttp ? ' (HTTP ' + s.errorHttp + ')' : ''));
  } else if (s.errorCode === 'network') {
   reason = t('허브에 연결하지 못했습니다. 네트워크 상태 또는 Cloudflare 인증을 확인하세요.', 'Could not reach the hub. Check your network connection or Cloudflare authentication.');
  } else if (s.errorCode === 'invalid_json') {
   reason = t('허브가 올바른 JSON 응답을 반환하지 않았습니다. Cloudflare 인증이 필요할 수 있습니다.', 'Hub returned a non-JSON response. Cloudflare authentication may be required.');
  } else {
   reason = t('연결 테스트 실패' + (s.errorHttp ? ' (HTTP ' + s.errorHttp + ')' : '') + (s.errorDetail ? ' · ' + s.errorDetail : ''), 'Connection test failed' + (s.errorHttp ? ' (HTTP ' + s.errorHttp + ')' : '') + (s.errorDetail ? ' · ' + s.errorDetail : ''));
  }
  if (step2Sub) step2Sub.textContent = reason;
  if (cfLink) setKubBtnLabel(cfLink, t('페이지 새로고침 · Cloudflare 다시 인증', 'Reload · Re-authenticate with Cloudflare'));
  if (cfWrap) cfWrap.hidden = !s.showCfReauth;
 }
 const step2Meta = $('tokenStep2DiagMeta');
 if (step2Meta) {
  const showMeta = tokenProbeMeta.attempts > 0 || Boolean(tokenProbeMeta.lastSuccessAt);
  step2Meta.hidden = !showMeta;
  if (showMeta) step2Meta.textContent = formatTokenProbeMeta(tokenProbeMeta, lang);
 }
 const step3 = $('tokenStep3'), step3Num = $('tokenStep3Num'), step3Title = $('tokenStep3Title'), step3Sub = $('tokenStep3Sub');
 if (s.phase === 'ok') {
  if (step3) { step3.hidden = false; step3.className = 'token-step is-ready'; }
  if (step3Num) step3Num.textContent = '3';
  if (step3Title) setKubBtnLabel(step3Title, t('3단계 · 이 허브에 연결하시겠습니까?', 'Step 3 · Connect to this hub?'));
  if (step3Sub) step3Sub.textContent = (s.clearMode || !s.candidate)
   ? t('로그인 정보를 비우고 로컬 허브에 바로 연결합니다.', 'Clear the sign-in and connect to this local hub now.')
   : t('검증된 토큰으로 로그인 세션을 만들고 허브에 연결합니다. 토큰은 저장하지 않습니다.', 'Start a sign-in session with the verified token and connect. The token is not stored.');
 } else if (s.phase === 'testing') {
  if (step3) { step3.hidden = false; step3.className = 'token-step is-pending'; }
  if (step3Num) step3Num.textContent = '3';
  if (step3Title) setKubBtnLabel(step3Title, t('3단계 · 이 허브에 연결하시겠습니까?', 'Step 3 · Connect to this hub?'));
  if (step3Sub) step3Sub.textContent = t('2단계 연결 테스트 완료 후 활성화됩니다.', 'Unlocks once Step 2 succeeds.');
 } else {
  if (step3) step3.hidden = true;
 }
 if ($('tokenFlowConfirmBtn')) {
  $('tokenFlowConfirmBtn').hidden = s.phase !== 'ok';
  $('tokenFlowConfirmBtn').disabled = s.phase !== 'ok';
  setKubBtnLabel('tokenFlowConfirmBtn', t('지금 연결하기', 'Connect Now'));
 }
 const isErrPhase = s.phase === 'error';
 if ($('tokenFlowStep2')) $('tokenFlowStep2').hidden = !isErrPhase;
 if ($('tokenFlowRetryBtn')) {
  $('tokenFlowRetryBtn').hidden = !isErrPhase;
  $('tokenFlowRetryBtn').disabled = s.phase === 'testing';
  setKubBtnLabel('tokenFlowRetryBtn', t('다시 테스트', 'Test Again'));
 }
 if ($('tokenCopyErrorBtn')) {
  $('tokenCopyErrorBtn').hidden = !isErrPhase;
  $('tokenCopyErrorBtn').textContent = t('오류 정보 복사', 'Copy Error Details');
  $('tokenCopyErrorBtn').setAttribute('aria-label', t('오류 상태 및 진단 정보 복사', 'Copy sanitized error details'));
 }
 if ($('tokenCopyDoctorBtn')) {
  $('tokenCopyDoctorBtn').hidden = !isErrPhase;
  $('tokenCopyDoctorBtn').textContent = t('peers doctor 복사', 'Copy peers doctor');
  $('tokenCopyDoctorBtn').setAttribute('aria-label', t('peers doctor 진단 명령 복사', 'Copy peers doctor command'));
 }
 if ($('tokenFlowBackBtn')) {
  setKubBtnLabel('tokenFlowBackBtn', t('입력 화면으로 돌아가기', 'Back to input'));
 }
}
// Where to look for the token. The hub never sends the value itself to this page.
function renderTokenWhereHint() {
 if (!$('tokenWhere')) return;
 setTextIfChanged($('tokenWhereTitle'), t('토큰을 모르겠나요?', "Don't know your token?"));
 setTextIfChanged($('tokenWhereIntro'), t('허브를 처음 켤 때 정한 값입니다. 허브를 켠 컴퓨터에서 확인하세요.', 'It was set when the hub was first started. Look on the computer that runs the hub.'));
 setTextIfChanged($('tokenWhereFile'), t('이 파일의 CLAUDE_PEERS_HUB_TOKEN 값', 'CLAUDE_PEERS_HUB_TOKEN in this file'));
 setTextIfChanged($('tokenWhereDocker'), t('Docker로 켰다면 이 명령 (compose는 아래 줄)', 'If the hub runs in Docker, this command (second line for compose)'));
 setTextIfChanged($('tokenWhereCloud'), t('클라우드에 올렸다면 그 서비스의 환경 변수 CLAUDE_PEERS_HUB_TOKEN', 'If the hub runs in the cloud, the CLAUDE_PEERS_HUB_TOKEN environment variable of that service'));
}
function renderTokenDialogMeta() {
 const inFlow = tokenFlowState.active;
 const connBanner = $('tokenConnBanner');
 if (connBanner) {
  if ($('tokenConnBannerText')) {
   setKubBtnLabel('tokenConnBannerText', t('현재 허브에 정상 연결되어 있습니다 (다시 연결할 필요 없음)', 'Already connected to this hub (no reconnect needed)'));
  }
  const connMeta = $('tokenConnBannerMeta');
  if (connMeta) {
   const hasMeta = tokenProbeMeta.attempts > 0 || Boolean(tokenProbeMeta.lastSuccessAt);
   connMeta.hidden = !hasMeta;
   if (hasMeta) connMeta.textContent = formatTokenProbeMeta(tokenProbeMeta, lang);
  }
  if ($('tokenSwitchHubBtn')) {
   $('tokenSwitchHubBtn').textContent = t(I18N['onboarding.token.switch_hub'].ko, I18N['onboarding.token.switch_hub'].en);
   $('tokenSwitchHubBtn').setAttribute('aria-label', t('다른 허브로 전환하거나 새 토큰 입력', 'Switch hub or enter a new token'));
  }
  connBanner.hidden = inFlow || tokenDialogRequired || !live;
 }
 const desc = $('tokenDescription');
 if (desc) {
  desc.classList.toggle('auth-required', tokenDialogRequired && !inFlow);
  if (inFlow) {
   desc.textContent = t('단계별로 허브 연결을 확인합니다. 테스트가 통과하면 마지막 단계에서 연결을 확정할 수 있습니다.', 'Verifying hub connection step by step. Confirm in the final step once the test succeeds.');
  } else if (tokenDialogRequired) {
   desc.textContent = t('🔐 허브 인증이 필요합니다. 유효한 허브 토큰을 입력하면 연결 테스트 후 바로 연결합니다.', '🔐 Hub authentication required. Enter a valid hub token to verify and connect.');
  } else if (live) {
   desc.textContent = t('허브 주소·토큰을 복사해 모바일 앱에 연결하거나, 필요할 때만 새 토큰으로 변경할 수 있습니다.', 'Copy the hub URL or token for the mobile app, or enter a new token only if you want to switch.');
  } else {
   desc.textContent = t(I18N['onboarding.token.description'].ko, I18N['onboarding.token.description'].en);
  }
 }
 renderTokenWhereHint();
 if ($('closeToken')) $('closeToken').hidden = tokenDialogRequired;
 syncSavedTokenTools();
 if ($('tokenForm')) $('tokenForm').hidden = inFlow;
 if ($('tokenFooterActions')) $('tokenFooterActions').hidden = inFlow;
 if ($('tokenFlowPanel')) $('tokenFlowPanel').hidden = !inFlow;
 if (inFlow) renderTokenFlow();
}
async function runTokenProbe(candidate, clearMode = false) {
 const seq = ++tokenFlowSeq;
 tokenProbeMeta.attempts += 1;
 tokenFlowState = { active: true, candidate, clearMode: !!clearMode, phase: 'testing', peerCount: 0, errorCode: '', errorHttp: 0, errorDetail: '', showCfReauth: false };
 status('tokenError', '');
 renderTokenDialogMeta();
 const isRemoteOrigin = location.hostname !== 'localhost' && location.hostname !== '127.0.0.1' && location.hostname !== '::1';
 try {
  const headers = candidate ? { Authorization: 'Bearer ' + candidate } : {};
  const resp = await fetch(API_BASE + '/snapshot', { credentials: 'same-origin', cache: 'no-store', headers });
  if (seq !== tokenFlowSeq) return;
  const finalUrl = text(resp.url || '');
  const ctype = text(resp.headers.get('content-type') || '').toLowerCase();
  if (/cloudflareaccess\.com|\/cdn-cgi\/access/i.test(finalUrl) || resp.type === 'opaqueredirect') {
   tokenFlowState.phase = 'error'; tokenFlowState.errorCode = 'cf'; tokenFlowState.showCfReauth = true;
   renderTokenDialogMeta(); return;
  }
  const raw = await resp.text();
  if (seq !== tokenFlowSeq) return;
  const bodyLooksHtml = /^\s*<(?:!doctype|html)\b/i.test(raw) || /cloudflare\s*access|cdn-cgi\/access/i.test(raw);
  let parsed = null;
  try { parsed = raw ? JSON.parse(raw) : null; } catch { parsed = null; }
  if (resp.ok && parsed && typeof parsed === 'object' && Array.isArray(parsed.peers)) {
   tokenFlowState.phase = 'ok';
   tokenFlowState.peerCount = parsed.peers.length;
   tokenProbeMeta.lastSuccessAt = new Date().toISOString();
   renderTokenDialogMeta();
   if ($('tokenFlowConfirmBtn') && !$('tokenFlowConfirmBtn').hidden) $('tokenFlowConfirmBtn').focus();
   return;
  }
  if (bodyLooksHtml) {
   tokenFlowState.phase = 'error'; tokenFlowState.errorCode = 'cf'; tokenFlowState.errorHttp = resp.status; tokenFlowState.showCfReauth = true;
   renderTokenDialogMeta(); return;
  }
  if (resp.status === 401 || resp.status === 403) {
   tokenFlowState.phase = 'error'; tokenFlowState.errorHttp = resp.status;
   tokenFlowState.errorCode = (clearMode || !candidate) ? 'need_token' : 'auth';
   tokenFlowState.showCfReauth = resp.status === 403 || (isRemoteOrigin && !clearMode);
   renderTokenDialogMeta(); return;
  }
  if (resp.ok && !ctype.includes('json')) {
   tokenFlowState.phase = 'error'; tokenFlowState.errorCode = 'invalid_json'; tokenFlowState.errorHttp = resp.status; tokenFlowState.showCfReauth = isRemoteOrigin;
   renderTokenDialogMeta(); return;
  }
  tokenFlowState.phase = 'error'; tokenFlowState.errorCode = 'http'; tokenFlowState.errorHttp = resp.status;
  tokenFlowState.errorDetail = text((parsed && (parsed.message || parsed.error)) || '');
  tokenFlowState.showCfReauth = isRemoteOrigin && resp.status >= 400;
  renderTokenDialogMeta();
 } catch {
  if (seq !== tokenFlowSeq) return;
  tokenFlowState.phase = 'error'; tokenFlowState.errorCode = 'network'; tokenFlowState.showCfReauth = isRemoteOrigin;
  renderTokenDialogMeta();
 }
}
function openToken(required = false) {
 const dlg = $('tokenDialog');
 if (dlg.open && required) {
  tokenDialogRequired = true;
  if (!tokenFlowState.active) renderTokenDialogMeta();
  return;
 }
 tokenDialogRequired = !!required;
 tokenFlowSeq++;
 tokenFlowState = { active: false, candidate: '', clearMode: false, phase: 'idle', peerCount: 0, errorCode: '', errorHttp: 0, errorDetail: '', showCfReauth: false };
 $('tokenInput').value = '';
 resetTokenInputReveal();
 status('tokenError', '');
 if (!required) ensureMcpTokenLoaded();
 renderTokenDialogMeta();
 if (!dlg.open) dlg.showModal();
 if (!required && live && $('copySavedToken') && !$('savedTokenTools').hidden) $('copySavedToken').focus();
 else $('tokenInput').focus();
}
class ApiError extends Error { constructor(code, body) { const detail = body.message || (body.error === 'alias_conflict' && body.alias ? 'Alias already in use: ' + text(body.alias) : body.error) || 'Request failed'; super('HTTP ' + code + ' · ' + text(detail)); this.status = code; this.code = body.error; this.current = body && body.current !== undefined ? body.current : null; this.current_version = body && body.current_version !== undefined ? body.current_version : null; this.mutation_id = body && body.mutation_id !== undefined ? body.mutation_id : null; } }
const API_BASE = location.pathname.startsWith('/dashboard') ? '/dashboard/api' : (location.pathname.startsWith('/board') ? '/board/api' : '/api');
async function api(path, options = {}, epoch = generation) {
 const requestToken = token;
 const target = path.startsWith('/api/') ? API_BASE + path.slice(4) : path;
 const _netT0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
 const response = await fetch(target, {...options, credentials: 'same-origin', cache: 'no-store', headers: {...(requestToken ? {Authorization: 'Bearer ' + requestToken} : {}), ...(options.body && typeof options.body === 'string' ? {'Content-Type': 'application/json'} : {}), ...options.headers}});
 if (typeof recordNetSample === 'function') recordNetSample(Math.round(((typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now()) - _netT0));
 if (epoch !== generation) throw new Error('Connection changed. Please retry.');
 let body = {}; try { body = await response.json(); } catch { if (response.ok) throw new Error('The hub returned an invalid JSON response.'); }
 if (!response.ok) { if (response.status === 401) { hubSessionAuthenticated = false; hubSessionVia = ''; if (source) source.close(); source = null; setConnection(false, 'TOKEN REQUIRED'); openToken(true); } throw new ApiError(response.status, body || {}); }
 return body;
}
function syncRecentMessagesIntoRoomCache(recent) {
 if (!Array.isArray(recent) || !recent.length || !roomHistoryCache.size) return;
 const byId = new Map();
 for (const m of recent) {
  if (m && m.id != null) byId.set(m.id, m);
 }
 if (!byId.size) return;
 for (const [k, list] of roomHistoryCache.entries()) {
  if (!Array.isArray(list) || !list.length) continue;
  let changed = false;
  const next = list.map(m => {
   if (!m || m.id == null) return m;
   const fresh = byId.get(m.id);
   if (!fresh) return m;
   if (Boolean(m.delivered) !== Boolean(fresh.delivered) || m.text !== fresh.text || m.replied_at !== fresh.replied_at || m.unanswered_cleared_at !== fresh.unanswered_cleared_at) {
    changed = true;
    return {...m, ...fresh};
   }
   return m;
  });
  if (changed) roomHistoryCache.set(k, next);
 }
}
function accept(data, meta = {}) {
 const normalizedInput = normalize(data);
 const seqRaw = data && typeof data === 'object' ? Number(data.event_seq) : NaN;
 const epochRaw = data && typeof data === 'object' ? text(data.stream_epoch).trim() : '';
 const hasDeltaMeta = Number.isSafeInteger(seqRaw) && seqRaw >= 0 && Boolean(epochRaw);
 if (typeof deltaSync !== 'undefined' && deltaSync.mode === 'delta' && hasDeltaMeta) {
  if (epochRaw !== deltaSync.epoch) {
   if (meta.authoritativeReset !== true) return false;
  } else if (seqRaw < deltaSync.lastAppliedSeq) {
   return false;
  }
 }
 latest = normalizedInput;
 clearRecoveredRoomDeliveryFailures(latest.peers);
 const pendingIds = new Set((latest.approvals || []).filter(a => a && a.status === 'pending').map(a => String(a.id)));
 if (lastKnownPendingApprovalIds !== null) {
  let hasNewPending = false;
  for (const id of pendingIds) { if (!lastKnownPendingApprovalIds.has(id)) { hasNewPending = true; break; } }
  if (hasNewPending && shouldPlaySoundChime(soundAlertEnabled, true, false, false)) playNotificationChime();
 }
 lastKnownPendingApprovalIds = pendingIds;
 syncRecentMessagesIntoRoomCache(latest.recent_messages);
 if (Array.isArray(latest.rooms)) syncServerRooms(latest.rooms);
 if (Array.isArray(latest.hidden_group_room_ids) || archivedGroupRoomIds.size) syncArchivedGroupRoomsFromPayload(latest);
 if (typeof ensureHiddenTaskRoomPrefsLoaded === 'function') ensureHiddenTaskRoomPrefsLoaded();
 if (!paused) { displayed = latest; render(); }
 if (hasDeltaMeta && typeof deltaSync !== 'undefined' && (deltaSync.mode === 'delta' || meta.activateDelta === true)) {
  deltaSync.epoch = epochRaw;
  deltaSync.lastAppliedSeq = seqRaw;
  if (deltaSync.streamSeq < seqRaw) deltaSync.streamSeq = seqRaw;
 }
 return true;
}
async function refresh(epoch = generation) { const snapshot = await api('/api/snapshot', {}, epoch); if (epoch === generation) accept(snapshot); }
const ROOM_PAGE_SIZE = 50, ROOM_PREVIEW_SIZE = 10;
const roomHistoryCache = new Map(), roomHistoryMeta = new Map(), roomHistoryInFlight = new Map();
const localClearedUnansweredIds = new Set();
function resetRoomHistoryCache() {
 roomHistoryCache.clear();
 roomHistoryMeta.clear();
 roomHistoryInFlight.clear();
 localClearedUnansweredIds.clear();
}
function recordLiveMessageInRoomCache(message) {
 if (!message || typeof message !== 'object') return;
 const explicit = text(message.room_id).trim();
 const normExplicit = explicit.startsWith('peer:') ? (() => {
  const parts = explicit.slice(5).split(':').map(s => s.trim()).filter(Boolean);
  return parts.length === 2 ? ('peer:' + parts.sort().join(':')) : explicit;
 })() : explicit;
 const keys = [];
 if (normExplicit && roomHistoryCache.has(normExplicit)) keys.push(normExplicit);
 else if (!normExplicit) {
  const f = linkEndpointId(message.from_id), t = linkEndpointId(message.to_id);
  if (f && t && !isMeSender(f) && !isMeSender(t)) {
   const pr = 'peer:' + [f, t].sort().join(':');
   if (roomHistoryCache.has(pr)) keys.push(pr);
  }
 }
 if (roomHistoryCache.has('history')) keys.push('history');
 for (const k of keys) {
  const prev = roomHistoryCache.get(k) || [];
  if (message.id == null || !prev.some(m => m.id === message.id)) {
   roomHistoryCache.set(k, [message, ...prev]);
  }
 }
}
/** A card that was answered comes again with the same id and other text. It is no new message: no chime, no bubble. */
function replaceUpdatedMessage(message) {
 const swap = list => Array.isArray(list) && list.some(m => m && m.id === message.id)
  ? list.map(m => m && m.id === message.id ? {...m, ...message} : m)
  : list;
 for (const [key, list] of roomHistoryCache) roomHistoryCache.set(key, swap(list));
 if (!displayed) return;
 displayed = {...displayed, recent_messages: swap(displayed.recent_messages)};
 renderSelectedMessages();
 refreshOpenPairPopover();
 renderMessengerIfOpen();
}
function handleLiveMessage(message, options = {}) {
 if (!message || typeof message !== 'object') return;
 if (message.updated === true) { replaceUpdatedMessage(message); return; }
 const replayed = options.replayed === true;
 const mutationKey = text(options.mutationId).trim();
 const liveEffects = !replayed && (!mutationKey || noteDeltaMutationEffect(mutationKey, Number(options.seq) || 0));
 if (paused) {
  if (liveEffects) deferredLiveEffects = [...deferredLiveEffects.slice(-49), message];
  return;
 }
 if (liveEffects) {
  flowBetween(message);
  recordBubble(message);
  pulse(message);
 }
 recordLiveMessageInRoomCache(message);
 if (!isMeSender(message.from_id) && isDeliveryFailureText(message.text)) {
  const explicitRoom = text(message.room_id).trim();
  const failRoom = explicitRoom || (message.from_id ? ('direct:' + message.from_id) : '');
  const failPeerId = text(message.from_id).trim();
  if (failRoom) recordRoomDeliveryFailure(failRoom, text(message.text).trim(), failPeerId);
 }
 if (displayed) {
  const messages = Array.isArray(displayed.recent_messages) ? displayed.recent_messages : [];
  if (message.id == null || !messages.some(m => m && m.id === message.id)) displayed = {...displayed, recent_messages: [message, ...messages].slice(0,100)};
  renderFlow();
  renderSelectedMessages();
  refreshOpenPairPopover();
  renderMessengerIfOpen();
  updateUnreadBadge();
 }
 if (!liveEffects) return;
 const fromPeer = peers().find(p => p.id === message.from_id);
 if (shouldPlaySoundChime(soundAlertEnabled, true, isMeSender(message.from_id), isNotifyMuted(fromPeer))) playNotificationChime();
 handleVoiceCallIncomingMessage(message);
}
function messengerMessagePool(roomId = '') {
 const recent = displayed ? displayed.recent_messages : [];
 if (roomId) {
  const cached = roomHistoryCache.get(roomId);
  const meta = roomHistoryMeta.get(roomId);
  if (cached && meta && meta.fullLoaded) {
   const boundedRecent = meta.hasMore && meta.oldestId != null
    ? recent.filter(m => m && (m.id == null || num(m.id) >= meta.oldestId))
    : recent;
   return mergeMessagesById(boundedRecent, cached);
  }
  return cached && cached.length ? mergeMessagesById(recent, cached) : recent;
 }
 if (!roomHistoryCache.size) return recent;
 return mergeMessagesById(recent, ...roomHistoryCache.values());
}
function roomHistoryUrl(roomId, limit, beforeId = null) {
 const params = new URLSearchParams();
 if (roomId && roomId !== 'history') params.set('room_id', roomId);
 params.set('limit', String(limit));
 if (beforeId != null && beforeId > 0) params.set('before_id', String(beforeId));
 return '/api/messages?' + params.toString();
}
function ensureRoomHistory(roomId, {force = false, previewOnly = false} = {}) {
 if (!roomId) return;
 const meta = roomHistoryMeta.get(roomId);
 if (!force) {
  if (previewOnly && (meta || roomHistoryInFlight.has(roomId + ':preview') || roomHistoryInFlight.has(roomId + ':full'))) return;
  if (!previewOnly && ((meta && meta.fullLoaded) || roomHistoryInFlight.has(roomId + ':full'))) return;
 }
 const epoch = generation;
 const limit = previewOnly ? ROOM_PREVIEW_SIZE : ROOM_PAGE_SIZE;
 const flightKey = roomId + (previewOnly ? ':preview' : ':full');
 const p = api(roomHistoryUrl(roomId, limit), {}, epoch).then(res => {
  if (epoch !== generation) return;
  const msgs = Array.isArray(res && res.messages) ? res.messages : [];
  const prevMeta = roomHistoryMeta.get(roomId);
  if (previewOnly && prevMeta && prevMeta.fullLoaded) return;
  const merged = previewOnly ? msgs : mergeMessagesById(msgs, roomHistoryCache.get(roomId) || []);
  roomHistoryCache.set(roomId, merged);
  const oldestId = res && res.next_before_id != null
   ? num(res.next_before_id)
   : (msgs.length ? Math.min(...msgs.map(m => num(m.id)).filter(n => n > 0)) : null);
  roomHistoryMeta.set(roomId, {
   hasMore: Boolean(res && res.has_more),
   oldestId: Number.isFinite(oldestId) && oldestId > 0 ? oldestId : null,
   loadingMore: false,
   fullLoaded: !previewOnly,
   pagesLoaded: previewOnly ? 0 : 1,
  });
  const dlg = $('messengerDialog');
  if (dlg && dlg.open) {
   if (!previewOnly && roomId === activeRoomId) {
    advanceAutoReadBaselineFromMessages(roomId, merged);
    const keepUnansweredFocus = typeof ktmUnansweredJumpState !== 'undefined' && ktmUnansweredJumpState && ktmUnansweredJumpState.roomId === roomId && ktmUnansweredJumpState.index >= 0 && typeof ktmUnansweredAutoJumpedNonce !== 'undefined' && typeof ktmRoomOpenNonce !== 'undefined' && ktmUnansweredAutoJumpedNonce === ktmRoomOpenNonce;
    const keepUnreadLanding = typeof isKtmUnreadScrollLanded === 'function' && isKtmUnreadScrollLanded(roomId);
    if (keepUnansweredFocus || keepUnreadLanding) { renderMessengerSidebar(); renderMessengerMain(false, true); }
    else renderMessenger(true);
   } else renderMessengerSidebar();
  }
 }).catch(() => {}).finally(() => {
  if (roomHistoryInFlight.get(flightKey) === p) roomHistoryInFlight.delete(flightKey);
 });
 roomHistoryInFlight.set(flightKey, p);
}
function loadOlderRoomHistory(roomId) {
 if (!roomId || !displayed) return;
 const meta = roomHistoryMeta.get(roomId);
 if (!meta || !meta.fullLoaded || !meta.hasMore || meta.loadingMore || !meta.oldestId) return;
 const epoch = generation;
 meta.loadingMore = true;
 const dlg = $('messengerDialog');
 if (dlg && dlg.open && roomId === activeRoomId) renderMessengerMain(false, true);
 api(roomHistoryUrl(roomId, ROOM_PAGE_SIZE, meta.oldestId), {}, epoch).then(res => {
  if (epoch !== generation) return;
  const older = Array.isArray(res && res.messages) ? res.messages : [];
  const cur = roomHistoryCache.get(roomId) || [];
  roomHistoryCache.set(roomId, mergeMessagesById(cur, older));
  const nextBefore = res && res.next_before_id != null ? num(res.next_before_id) : null;
  meta.hasMore = Boolean(res && res.has_more) && older.length > 0;
  meta.oldestId = nextBefore && nextBefore > 0 ? nextBefore : meta.oldestId;
  meta.loadingMore = false;
  meta.pagesLoaded = (meta.pagesLoaded || 1) + 1;
  const openDlg = $('messengerDialog');
  if (openDlg && openDlg.open && roomId === activeRoomId) renderMessengerMain(false, true);
 }).catch(() => {
  if (epoch !== generation) return;
  meta.loadingMore = false;
  const openDlg = $('messengerDialog');
  if (openDlg && openDlg.open && roomId === activeRoomId) renderMessengerMain(false, true);
 });
}
// EventSource and media tags cannot send Authorization, so trade the Bearer token for a
// short-lived HttpOnly cookie that the hub accepts only on GET streams and attachment downloads.
// API_BASE is always a same-origin path, so the browser attaches the cookie automatically.
const STREAM_SESSION_REFRESH_MS = 30 * 60 * 1000;
// Timers freeze while a laptop sleeps, so the 30 min refresh can miss the cookie expiry.
// Treat a cookie older than this as stale on wake and re-mint it before the stream reconnects.
const STREAM_SESSION_STALE_MS = 25 * 60 * 1000;
let streamSessionTimer = 0;
// The hub cookie stops sliding at its absolute cap, so warn once per exp before it signs the user out.
const SESSION_EXPIRY_WARN_SEC = 3 * 86400;
let sessionExpiryWarnedExp = 0; let sessionExpiresInSec = null;
function sessionExpiryLabel(seconds) {
 const days = Math.floor(seconds / 86400);
 return days < 1 ? t('1일 이내', '<1d') : t(days + '일 후', days + 'd');
}
// body is a GET /api/auth/session reply; null means the session was replaced or ended.
function trackSessionExpiry(body) {
 const left = body && body.authenticated && body.auth_required && body.via === 'cookie' && Number.isFinite(body.expires_in) ? body.expires_in : 0;
 if (!(left > 0 && left <= SESSION_EXPIRY_WARN_SEC)) { sessionExpiresInSec = null; sessionExpiryWarnedExp = 0; return; }
 sessionExpiresInSec = left;
 const exp = Number(body.exp) || -1;
 if (sessionExpiryWarnedExp === exp) return;
 sessionExpiryWarnedExp = exp;
 const label = sessionExpiryLabel(left);
 showToast(t('로그인 세션이 곧 만료됩니다 (' + label + '). 연결 설정에서 다시 로그인하세요.', 'Sign-in session expires soon (' + label + '). Sign in again in Hub Connection.'), 'warn');
}
// One-time move of a token stored by an older dashboard into the HttpOnly cookie. The key is
// dropped only once the hub has judged it (2xx, 401, 403); a network or server error keeps it.
let legacyMigration = null;
function readLegacyToken() { try { return localStorage.getItem(LEGACY_TOKEN_STORAGE_KEY) || ''; } catch { return ''; } }
function migrateLegacyToken(legacy) {
 if (legacyMigration) return legacyMigration;
 const run = (async () => {
  try {
   const res = await fetch(API_BASE + '/auth/session', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { Authorization: 'Bearer ' + legacy, 'Content-Type': 'application/json' }, body: '{}' });
   if (res.ok || res.status === 401 || res.status === 403) clearLegacyTokenStorage();
  } catch (_) { /* Retried on the next bootstrap. */ }
 })();
 legacyMigration = run;
 run.finally(() => { if (legacyMigration === run) legacyMigration = null; });
 return run;
}
// Explicit logout only. Waits for any mint in flight so it cannot re-set the cookie afterwards.
// Resolves false when the hub could not be told to expire the cookie.
async function clearStreamSession() {
 const pending = [streamSession.inflight, legacyMigration, streamSession.clearInflight];
 const clearSeq = ++streamSession.seq;
 const forget = () => {
  streamSession.inflight = null; streamSession.inflightToken = '';
  streamSession.token = ''; streamSession.mintedAt = 0;
  hubSessionAuthenticated = false; hubSessionVia = '';
  trackSessionExpiry(null);
 };
 forget();
 const run = (async () => {
  await Promise.allSettled(pending);
  try {
   const res = await fetch(API_BASE + '/auth/session', { method: 'DELETE', credentials: 'same-origin', cache: 'no-store' });
   return res.ok;
  } catch (_) { return false; } finally { if (streamSession.seq === clearSeq) forget(); }
 })();
 streamSession.clearInflight = run;
 run.finally(() => { if (streamSession.clearInflight === run) streamSession.clearInflight = null; });
 return run;
}
// mintedAt/token describe the last session the hub accepted; inflight dedupes concurrent calls;
// revoked is set when the hub rejects the token or cookie, which stops auto-recovery.
// seq is bumped on login and logout so a late response cannot overwrite the newer state.
const streamSession = { token: '', mintedAt: 0, inflight: null, inflightToken: '', clearInflight: null, revoked: false, seq: 0 };
// With a token in memory: mint the cookie with Bearer. Without one: only probe the cookie
// (never DELETE, or a reload would sign the user out).
// Resolves 'ok' | 'fresh' | 'unauthorized' | 'error'. Non-forced calls skip the POST
// when the same token minted a cookie recently; force always re-mints (sleep-wake recovery).
function syncStreamSession(options) {
 const force = Boolean(options && options.force);
 const held = token;
 const seq = streamSession.seq;
 const current = () => seq === streamSession.seq && held === token;
 if (!streamSessionTimer) streamSessionTimer = setInterval(() => { if (token || (hubSessionAuthenticated && hubAuthRequired)) void syncStreamSession({ force: true }); }, STREAM_SESSION_REFRESH_MS);
 if (streamSession.inflight && streamSession.inflightToken === held) return streamSession.inflight;
 if (!force && held && held === streamSession.token && Date.now() - streamSession.mintedAt < STREAM_SESSION_STALE_MS) return Promise.resolve('fresh');
 // The hub applies cookies in response order, so send only after older cookie writes have landed.
 const earlier = [streamSession.clearInflight, legacyMigration, streamSession.inflight].filter(Boolean);
 const run = (async () => {
  try {
   if (earlier.length) { await Promise.allSettled(earlier); if (!current()) return 'error'; }
   if (!held) {
    const probe = await fetch(API_BASE + '/auth/session', { method: 'GET', credentials: 'same-origin', cache: 'no-store' });
    if (!probe.ok) return 'error';
    const body = await probe.json();
    if (current()) {
     const signedIn = Boolean(body.authenticated);
     hubAuthRequired = Boolean(body.auth_required);
     hubSessionAuthenticated = signedIn;
     hubSessionVia = signedIn ? (body.via || '') : '';
     streamSession.token = ''; streamSession.mintedAt = signedIn ? Date.now() : 0; streamSession.revoked = !signedIn;
     trackSessionExpiry(body);
     if (typeof syncSavedTokenTools === 'function') syncSavedTokenTools();
    }
    return body.authenticated ? 'ok' : 'unauthorized';
   }
   const res = await fetch(API_BASE + '/auth/session', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { Authorization: 'Bearer ' + held, 'Content-Type': 'application/json' }, body: '{}' });
   if (res.status === 401 || res.status === 403) {
    if (current()) { streamSession.revoked = true; streamSession.token = ''; streamSession.mintedAt = 0; hubSessionAuthenticated = false; hubSessionVia = ''; trackSessionExpiry(null); }
    return 'unauthorized';
   }
   if (!res.ok) return 'error';
   if (current()) { streamSession.token = held; streamSession.mintedAt = Date.now(); streamSession.revoked = false; hubSessionAuthenticated = true; hubSessionVia = 'cookie'; trackSessionExpiry(null); }
   return 'ok';
  } catch (_) { return 'error'; /* Snapshot refresh reports connectivity errors. */ }
 })();
 streamSession.inflight = run; streamSession.inflightToken = held;
 run.finally(() => { if (streamSession.inflight === run) { streamSession.inflight = null; streamSession.inflightToken = ''; } });
 return run;
}
// A CLOSED EventSource means the browser gave up (an expired ohb_sse cookie after a long sleep
// returns 401, which EventSource never retries). Re-mint the cookie and bootstrap again, but
// rate-limited: first try right away, then 10s, 20s, 40s, capped at 60s. onopen resets the
// backoff; a rejected POST or an unauthenticated probe stops recovery until a new token or
// bootstrap succeeds, so a revoked token can never cause a reconnect storm.
const STREAM_RECOVERY_MIN_MS = 10 * 1000;
const STREAM_RECOVERY_MAX_MS = 60 * 1000;
const streamRecovery = { attempts: 0, nextAt: 0, timer: 0 };
function resetStreamRecovery() {
 streamRecovery.attempts = 0; streamRecovery.nextAt = 0;
 if (streamRecovery.timer) { clearTimeout(streamRecovery.timer); streamRecovery.timer = 0; }
}
function recoverClosedStream(stream) {
 if (!stream || stream.readyState !== EventSource.CLOSED) return false;
 if (!(token || (hubSessionAuthenticated && hubAuthRequired)) || streamSession.revoked || streamRecovery.timer) return false;
 const delay = Math.max(0, streamRecovery.nextAt - Date.now());
 streamRecovery.timer = setTimeout(async () => {
  streamRecovery.timer = 0;
  streamRecovery.nextAt = Date.now() + Math.min(STREAM_RECOVERY_MAX_MS, STREAM_RECOVERY_MIN_MS * 2 ** streamRecovery.attempts);
  streamRecovery.attempts += 1;
  const result = await syncStreamSession({ force: true });
  if (result === 'unauthorized') { setConnection(false, 'TOKEN REQUIRED'); if (!token) openToken(true); return; }
  if (source && source.readyState !== EventSource.CLOSED) return;
  if (!bootstrapInFlight) bootstrap();
 }, delay);
 return true;
}
// Runs before the generic reconnectIfNeeded listener, so the in-flight mint is shared with the
// bootstrap it triggers and the new EventSource already carries a fresh cookie.
let pageHiddenAt = 0;
document.addEventListener('visibilitychange', () => {
 if (document.visibilityState !== 'visible') { pageHiddenAt = Date.now(); return; }
 const hiddenFor = pageHiddenAt ? Date.now() - pageHiddenAt : 0;
 pageHiddenAt = 0;
 if (!(token || (hubSessionAuthenticated && hubAuthRequired)) || streamSession.revoked) return;
 if (hiddenFor > STREAM_SESSION_STALE_MS || Date.now() - streamSession.mintedAt > STREAM_SESSION_STALE_MS) void syncStreamSession({ force: true });
});
function bootstrap() {
 const epoch = ++generation;
 bootstrapInFlight = true;
 resetRoomHistoryCache();
 deltaSync.mode = 'legacy';
 deltaSync.epoch = '';
 deltaSync.lastAppliedSeq = -1;
 deltaSync.streamSeq = -1;
 deltaSync.resetBarrier = null;
 deltaSync.resyncing = false;
 if (source) source.close(); source = null; setConnection(false, 'CONNECTING');
 const legacy = token ? '' : readLegacyToken();
 const session = legacy ? migrateLegacyToken(legacy).then(() => syncStreamSession()) : syncStreamSession();
 session.then(result => {
  if (epoch !== generation) return;
  if (result === 'unauthorized') {
   if (source) source.close(); source = null;
   setConnection(false, 'TOKEN REQUIRED'); status('globalError', ''); openToken(true);
   return;
  }
  return refresh(epoch).then(() => { if (epoch !== generation) return; status('globalError', ''); connect(epoch); maybeAutoOpenOnboarding(); if (typeof scheduleCeoInboxRefresh === 'function') scheduleCeoInboxRefresh(0); if (typeof scheduleSharedStatesRefresh === 'function') scheduleSharedStatesRefresh(0); });
 }).catch(error => { if (epoch !== generation) return; setConnection(false, error.status === 401 ? 'TOKEN REQUIRED' : 'UNAVAILABLE'); status('globalError', error.message); }).finally(() => { if (epoch === generation) bootstrapInFlight = false; });
}
function connectLegacy(epoch) {
 deltaSync.mode = 'legacy';
 const stream = new EventSource(API_BASE + '/stream'); source = stream;
 let hasOpenedStream = false;
 let wasDisconnected = false;
 stream.onopen = () => { if (epoch !== generation || source !== stream) return; resetStreamRecovery(); setConnection(true); status('globalError', ''); const initialOpen = !hasOpenedStream; hasOpenedStream = true; if (initialOpen) return; if (!wasDisconnected) return; wasDisconnected = false; refresh(epoch).catch(error => { if (epoch === generation) status('globalError', error.message); }); };
 stream.addEventListener('snapshot', event => { if (epoch !== generation || source !== stream) return; try { accept(JSON.parse(event.data)); scheduleCeoInboxRefresh(); scheduleSharedStatesRefresh(); status('globalError', ''); } catch { status('globalError', 'Could not read a broker snapshot. Waiting for the next update.'); } });
 stream.addEventListener('shared_states_updated', () => { if (epoch === generation && source === stream) scheduleSharedStatesRefresh(); });
 stream.addEventListener('message', event => {
  if (epoch !== generation || source !== stream) return;
  try {
   const message = JSON.parse(event.data);
   handleLiveMessage(message);
  } catch { status('globalError', 'Could not read a live message event.'); }
 });
 stream.addEventListener('message_deleted', event => {
  if (epoch !== generation || source !== stream) return;
  try {
   const payload = JSON.parse(event.data); if (!payload || typeof payload !== 'object') return;
   const idNum = Number(payload.id);
   if (!Number.isFinite(idNum) || idNum <= 0) return;
   purgeMessageIdFromLocalState(idNum);
   renderFlow(); renderSelectedMessages(); renderMessengerIfOpen(); updateUnreadBadge();
  } catch { status('globalError', 'Could not read a message deletion event.'); }
 });
 stream.addEventListener('message_delivered', event => {
  if (epoch !== generation || source !== stream) return;
  try {
   const payload = JSON.parse(event.data); if (!payload || typeof payload !== 'object') return;
   const ids = Array.isArray(payload.ids) ? payload.ids.map(Number).filter(n => Number.isFinite(n) && n > 0) : [];
   if (!ids.length) return;
   for (const idNum of ids) settleMessageDeliveredInLocalState(idNum);
   renderFlow(); renderSelectedMessages(); renderMessengerIfOpen(); updateUnreadBadge();
  } catch { status('globalError', 'Could not read a message delivery event.'); }
 });
 stream.onerror = async () => { if (epoch !== generation || source !== stream) return; wasDisconnected = true; setConnection(false); if (recoverClosedStream(stream)) return; if (probing) return; probing = true; try { await refresh(epoch); } catch (error) { if (epoch === generation) status('globalError', error.message); } finally { probing = false; } };
}

function deltaStreamUrl(baseSeq, epochValue) {
 const params = new URLSearchParams();
 params.set('mode', 'delta');
 params.set('last_event_id', String(Math.max(0, Number(baseSeq) || 0)));
 params.set('epoch', epochValue);
 return API_BASE + '/stream?' + params.toString();
}
function deltaSeqFromEvent(event, payload) {
 const raw = event && event.lastEventId != null && event.lastEventId !== '' ? Number(event.lastEventId) : Number(payload && payload.event_seq);
 return Number.isSafeInteger(raw) && raw >= 0 ? raw : NaN;
}
function mergeDeltaTaskIntoSnapshot(task) {
 if (!task || task.id == null || !displayed) return;
 const id = Number(task.id);
 if (!Number.isInteger(id) || id <= 0) return;
 const rows = Array.isArray(displayed.tasks) ? displayed.tasks : [];
 const idx = rows.findIndex(row => Number(row && row.id) === id);
 if (idx >= 0) rows[idx] = {...rows[idx], ...task};
 else if (rows.length < 120) rows.unshift(task);
 displayed = {...displayed, tasks: rows};
 if (latest) {
  const baseRows = Array.isArray(latest.tasks) ? latest.tasks : [];
  const lidx = baseRows.findIndex(row => Number(row && row.id) === id);
  if (lidx >= 0) baseRows[lidx] = {...baseRows[lidx], ...task};
  latest = {...latest, tasks: baseRows};
 }
 renderBoardIfOpen();
 renderTaskInspectorIfOpen();
}
function applyDeltaScheduleRow(payload) {
 const schedule = payload && payload.schedule && typeof payload.schedule === 'object' ? payload.schedule : null;
 if (!schedule || schedule.id == null) return;
 try {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  if (st && Array.isArray(st.schedules)) {
   const idKey = String(schedule.id);
   const idx = st.schedules.findIndex(row => String(row && row.id) === idKey);
   if (idx >= 0) st.schedules[idx] = {...st.schedules[idx], ...schedule};
   else {
    const win = typeof scheduleQueryWindow === 'function' ? scheduleQueryWindow(st.timezone) : null;
    const ms = Date.parse(schedule.scheduled_at);
    if (!win || (Number.isFinite(ms) && ms >= Date.parse(win.from) && ms < Date.parse(win.to))) st.schedules.push(schedule);
   }
   if (typeof compareScheduleDisplayRows === 'function') st.schedules.sort(compareScheduleDisplayRows);
  }
  if (st && Array.isArray(st.upcomingSchedules)) {
   const idKey = String(schedule.id);
   const uIdx = st.upcomingSchedules.findIndex(row => String(row && row.id) === idKey);
   if (uIdx >= 0) st.upcomingSchedules[uIdx] = {...st.upcomingSchedules[uIdx], ...schedule};
  }
  if (typeof requestScheduleWindowReload === 'function') requestScheduleWindowReload('delta-schedule');
 } catch {}
}
function removeDeltaScheduleRow(payload) {
 const id = payload && payload.id != null ? String(payload.id) : '';
 if (!id) return;
 try {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  if (st && Array.isArray(st.schedules)) st.schedules = st.schedules.filter(row => String(row && row.id) !== id);
  if (st && Array.isArray(st.upcomingSchedules)) st.upcomingSchedules = st.upcomingSchedules.filter(row => String(row && row.id) !== id);
  if (typeof requestScheduleWindowReload === 'function') requestScheduleWindowReload('delta-schedule-delete');
 } catch {}
}
function applyDeltaRecord(name, payload, seq) {
 if (name === 'task') mergeDeltaTaskIntoSnapshot(payload && payload.task);
 else if (name === 'task_deleted' && displayed) {
  const id = Number(payload && payload.id);
  if (Number.isInteger(id) && id > 0) {
   displayed = {...displayed, tasks: (Array.isArray(displayed.tasks) ? displayed.tasks : []).filter(row => Number(row && row.id) !== id)};
   renderBoardIfOpen();
  }
 } else if (name === 'schedule') applyDeltaScheduleRow(payload);
 else if (name === 'schedule_deleted') removeDeltaScheduleRow(payload);
 else if (name === 'message') {
  const message = payload && typeof payload === 'object' && payload.message ? payload.message : payload;
  handleLiveMessage(message, {
   replayed: Boolean(payload && payload.replayed),
   mutationId: payload && payload.mutation_id,
   seq,
  });
 } else if (name === 'message_deleted') {
  const idNum = Number(payload && payload.id);
  if (Number.isInteger(idNum) && idNum > 0) {
   purgeMessageIdFromLocalState(idNum);
   renderFlow(); renderSelectedMessages(); renderMessengerIfOpen(); updateUnreadBadge();
  }
 } else if (name === 'message_delivered') {
  const ids = Array.isArray(payload && payload.ids) ? payload.ids.map(Number).filter(n => Number.isFinite(n) && n > 0) : [];
  for (const idNum of ids) settleMessageDeliveredInLocalState(idNum);
  renderFlow(); renderSelectedMessages(); renderMessengerIfOpen(); updateUnreadBadge();
 }
 if (['task','task_deleted','schedule','schedule_deleted','message','message_deleted'].includes(name)) scheduleCeoInboxRefresh();
}
function drainDeltaResetQueue(barrier) {
 if (!barrier || deltaSync.resetBarrier !== barrier) return;
 for (const item of barrier.queue) {
  if (item.seq <= deltaSync.lastAppliedSeq) continue;
  if (item.seq !== deltaSync.lastAppliedSeq + 1) throw new Error('delta reset queue gap');
  applyDeltaRecord(item.type, item.payload, item.seq);
  deltaSync.lastAppliedSeq = item.seq;
 }
 deltaSync.resetBarrier = null;
}
async function refreshDeltaAfterReset(epoch, barrier) {
 try {
  const snap = await api('/api/snapshot', {}, epoch);
  if (epoch !== generation || deltaSync.resetBarrier !== barrier) return;
  if (!accept(snap)) throw new Error('delta reset refresh rejected');
  drainDeltaResetQueue(barrier);
 } catch (error) {
  if (epoch === generation && deltaSync.resetBarrier === barrier) {
   void resyncDeltaStream(epoch, error && error.message ? error.message : 'delta reset refresh failed');
  }
 }
}
async function resyncDeltaStream(epoch, reason) {
 if (epoch !== generation || deltaSync.resyncing) return;
 deltaSync.resyncing = true;
 try {
  if (source) { try { source.close(); } catch {} source = null; }
  const snap = await api('/api/snapshot', {}, epoch);
  if (epoch !== generation) return;
  const seq = Number(snap && snap.event_seq);
  const snapEpoch = text(snap && snap.stream_epoch).trim();
  if (!Number.isSafeInteger(seq) || seq < 0 || !snapEpoch) {
   accept(snap);
   if (typeof requestScheduleWindowReload === 'function') requestScheduleWindowReload('delta-resync');
   connectLegacy(epoch);
   return;
  }
  deltaSync.mode = 'delta';
  accept(snap, { authoritativeReset: true, activateDelta: true });
  if (typeof requestScheduleWindowReload === 'function') requestScheduleWindowReload('delta-resync');
  connectDelta(epoch, seq, snapEpoch);
 } catch (error) {
  if (epoch === generation) status('globalError', error && error.message ? error.message : String(error));
 } finally {
  if (epoch === generation) deltaSync.resyncing = false;
 }
}
function connectDelta(epoch, baseSeq, baseEpoch) {
 deltaSync.mode = 'delta';
 deltaSync.epoch = baseEpoch;
 deltaSync.lastAppliedSeq = Math.max(0, Number(baseSeq) || 0);
 deltaSync.streamSeq = deltaSync.lastAppliedSeq;
 deltaSync.resetBarrier = null;
 const stream = new EventSource(deltaStreamUrl(baseSeq, baseEpoch));
 source = stream;
 stream.onopen = () => { if (epoch !== generation || source !== stream) return; resetStreamRecovery(); setConnection(true); status('globalError', ''); };
 stream.onerror = () => { if (epoch !== generation || source !== stream) return; setConnection(false); recoverClosedStream(stream); };
 const handleOrderedEvent = event => {
  if (epoch !== generation || source !== stream) return;
  let payload = null;
  try {
   payload = JSON.parse(event.data);
   const seq = deltaSeqFromEvent(event, payload);
   if (!Number.isSafeInteger(seq)) throw new Error('delta event missing sequence');
   const eventEpoch = text(payload && payload.stream_epoch).trim() || deltaSync.epoch;
   if (eventEpoch !== deltaSync.epoch) throw new Error('delta epoch mismatch');
   if (seq <= deltaSync.streamSeq) return;
   if (event.type === 'snapshot') {
    if (!accept(payload, { authoritativeReset: true })) throw new Error('delta snapshot rejected');
    deltaSync.streamSeq = seq;
    deltaSync.resetBarrier = null;
   } else {
    if (seq !== deltaSync.streamSeq + 1) throw new Error('delta sequence gap');
    deltaSync.streamSeq = seq;
    if (event.type === 'reset') {
     deltaSync.lastAppliedSeq = seq;
     scheduleCeoInboxRefresh();
     scheduleSharedStatesRefresh();
     const barrier = { queue: [] };
     deltaSync.resetBarrier = barrier;
     void refreshDeltaAfterReset(epoch, barrier);
    } else if (deltaSync.resetBarrier) {
     deltaSync.resetBarrier.queue.push({ type: event.type, payload, seq });
    } else {
     applyDeltaRecord(event.type, payload, seq);
     deltaSync.lastAppliedSeq = seq;
    }
   }
   status('globalError', '');
  } catch (err) {
   void resyncDeltaStream(epoch, err && err.message ? err.message : 'delta resync');
  }
 };
 for (const name of ['snapshot','reset','task','task_deleted','schedule','schedule_deleted','message','message_deleted','message_delivered']) {
  stream.addEventListener(name, handleOrderedEvent);
 }
 stream.addEventListener('snapshot', () => { if (epoch === generation && source === stream) { scheduleCeoInboxRefresh(); scheduleSharedStatesRefresh(); } });
 stream.addEventListener('shared_states_updated', event => {
  if (epoch !== generation || source !== stream) return;
  let payload = null;
  try { payload = JSON.parse(event.data || '{}'); } catch (_) {}
  const seq = deltaSeqFromEvent(event, payload);
  const eventEpoch = payload && payload.stream_epoch ? String(payload.stream_epoch) : '';
  if (Number.isSafeInteger(seq)) {
   if (eventEpoch && deltaSync.epoch && eventEpoch !== deltaSync.epoch) { void resyncDeltaStream(epoch, 'shared_states_epoch_mismatch'); return; }
   if (seq > deltaSync.streamSeq + 1) { void resyncDeltaStream(epoch, 'shared_states_seq_gap'); return; }
   if (seq === deltaSync.streamSeq + 1) {
    deltaSync.streamSeq = seq;
    if (deltaSync.resetBarrier) deltaSync.resetBarrier.queue.push({ type: 'shared_states_updated', payload, seq });
    else deltaSync.lastAppliedSeq = seq;
   }
  }
  scheduleSharedStatesRefresh();
 });
}
function connect(epoch) {
 const bootSeq = latest ? Number(latest.event_seq) : NaN;
 const bootEpoch = latest ? text(latest.stream_epoch).trim() : '';
 if (Number.isSafeInteger(bootSeq) && bootSeq >= 0 && bootEpoch) {
  deltaSync.lastAppliedSeq = bootSeq;
  connectDelta(epoch, bootSeq, bootEpoch);
  return;
 }
 connectLegacy(epoch);
}

