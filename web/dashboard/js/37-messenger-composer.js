function renderMentionParagraph(rawText, bubbleEl = null) {
 const str = text(rawText);
 // HubBot report markers render as clickable cards instead of raw bracket syntax.
 if (typeof hbrTryRenderReportMessage === 'function') {
  const reportCardNode = hbrTryRenderReportMessage(str, bubbleEl);
  if (reportCardNode) return reportCardNode;
 }
 const lines = str.split(/\r?\n/);
 const blocks = [];
 let textBuf = [];
 const flushText = () => {
  if (!textBuf.length) return;
  const joined = textBuf.join('\n').replace(/^\n+|\n+$/g,'');
  if (joined) blocks.push({type:'text', content:joined});
  textBuf = [];
 };
 for (let i = 0; i < lines.length; ) {
  const line = lines[i];
  // 1) Fenced code / mermaid / svg block (backtick-length aware for nested fences)
  const openFenceMatch = /^\s*(`{3,})(.*)$/.exec(line);
  if (openFenceMatch) {
   const fenceTicks = openFenceMatch[1].length;
   const fenceRest = openFenceMatch[2];
   const closeFenceRe = new RegExp('^\\s*`{' + fenceTicks + ',}\\s*$');
   const inlineChartMatch = fenceTicks === 3
    ? /^[ \t]*(chart|hubbot-chart)[ \t]+((?:JSON[ \t]*\(|\{).*)$/i.exec(fenceRest)
    : null;
   if (inlineChartMatch) {
    let closeIdx = -1;
    for (let j = i + 1; j < lines.length; j++) {
     if (closeFenceRe.test(lines[j])) { closeIdx = j; break; }
     if (/^\s*`{3,}[ \t]*\S/.test(lines[j])) break;
    }
    if (closeIdx !== -1) {
     const chartContent = [inlineChartMatch[2], ...lines.slice(i + 1, closeIdx)].join('\n').trim();
     if (isCompleteInlineChartBody(chartContent)) {
      flushText();
      blocks.push({type:'chart', content:chartContent});
      i = closeIdx + 1;
      continue;
     }
    }
    // Prose/meta line mentioning ```chart JSON(...) / {...} without a clean closed body stays plain prose.
    textBuf.push(line);
    i++;
    continue;
   }
   flushText();
   const fenceLang = fenceRest.trim().toLowerCase().split(/\s+/)[0] || '';
   const codeLines = [];
   i++;
   while (i < lines.length && !closeFenceRe.test(lines[i])) { codeLines.push(lines[i]); i++; }
   if (i < lines.length) i++;
   const content = codeLines.join('\n');
   const trimmedContent = content.trim();
   if (fenceLang === 'mermaid' || fenceLang === 'diagram') {
    blocks.push({type:'mermaid', content:trimmedContent});
   } else if (fenceLang === 'chart' || fenceLang === 'hubbot-chart') {
    blocks.push({type:'chart', content:trimmedContent});
   } else if (fenceLang === 'svg' || ((fenceLang === '' || fenceLang === 'xml' || fenceLang === 'html') && /^<svg[\s>]/i.test(trimmedContent) && /<\/svg>\s*$/i.test(trimmedContent))) {
    blocks.push({type:'svg', content:trimmedContent});
   } else {
    blocks.push({type:'code', lang: fenceLang || 'code', content});
   }
   continue;
  }
  // 1b) Raw inline <svg ...>...</svg> block without code fence
  if (/^\s*<svg[\s>]/i.test(line)) {
   let endIdx = -1;
   for (let j = i; j < Math.min(lines.length, i + 2000); j++) {
    if (/<\/svg>/i.test(lines[j])) { endIdx = j; break; }
   }
   if (endIdx !== -1) {
    flushText();
    const rawSvg = lines.slice(i, endIdx + 1).join('\n').trim();
    blocks.push({type:'svg', content:rawSvg});
    i = endIdx + 1;
    continue;
   }
  }
  // 2) GFM Markdown table (header + separator row + >=0 body rows)
  if (i + 1 < lines.length) {
   const headCells = splitMdTableRow(line);
   const aligns = headCells && headCells.length >= 2 ? parseMdTableAlign(lines[i + 1]) : null;
   if (aligns && Math.abs(headCells.length - aligns.length) <= 1) {
    flushText();
    const rows = [];
    i += 2;
    while (i < lines.length) {
     const nextLine = lines[i];
     if (!nextLine.trim() || /^\s*```/.test(nextLine) || !nextLine.includes('|')) break;
     const rowCells = splitMdTableRow(nextLine);
     if (!rowCells || rowCells.length < 2) break;
     rows.push(rowCells);
     i++;
    }
    blocks.push({type:'table', headers:headCells, aligns, rows});
    continue;
   }
  }
  textBuf.push(line);
  i++;
 }
 flushText();
 if (!blocks.length) return el('p','kt-text');
 if (blocks.length === 1 && blocks[0].type === 'text') {
  // Gate: single text blocks must still run heading detection so `### Title` never leaks raw hashes.
  const nodes = renderRichTextNodes(blocks[0].content);
  if (!nodes.length) return el('p','kt-text');
  if (nodes.length === 1 && nodes[0].className === 'kt-text') return nodes[0];
  const single = el('div','kt-rich-body');
  single.append(...nodes);
  return single;
 }
 const root = el('div','kt-rich-body');
 let hasRichBlock = false;
 for (const blk of blocks) {
  if (blk.type === 'text') {
   root.append(...renderRichTextNodes(blk.content));
  } else if (blk.type === 'code') {
   hasRichBlock = true;
   const card = el('div', 'kt-code-card');
   const head = el('div', 'kt-code-head');
   head.append(el('span', 'kt-code-lang', blk.lang || 'code'));
   const codeActs = el('div', 'kt-code-acts');
   const expandCodeBtn = el('button', 'kt-code-expand', t('⤢ 확대', '⤢ Inspect'));
   expandCodeBtn.type = 'button';
   expandCodeBtn.dataset.codeExpand = 'code';
   const expandLbl = t('코드 아티팩트 크게 보기', 'Inspect code artifact');
   expandCodeBtn.setAttribute('aria-label', expandLbl);
   expandCodeBtn.title = expandLbl;
   expandCodeBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    if (typeof openCodeArtifactDialog === 'function') {
     openCodeArtifactDialog({ kind: 'code', lang: blk.lang || 'code', source: blk.content, triggerEl: expandCodeBtn });
    }
   });
   const copyCodeBtn = el('button', 'kt-code-copy', t('복사', 'Copy'));
   copyCodeBtn.type = 'button';
   copyCodeBtn.setAttribute('aria-label', t('코드 복사', 'Copy code'));
   copyCodeBtn.title = t('코드 복사', 'Copy code');
   copyCodeBtn.addEventListener('click', ev => { ev.stopPropagation(); copyPlainText(blk.content, copyCodeBtn); });
   codeActs.append(expandCodeBtn, copyCodeBtn);
   const jsonParsed = (/^jsonc?$/i.test(blk.lang || '') && typeof tryParsePrettyJson === 'function') ? tryParsePrettyJson(blk.content) : { ok: false, value: null };
   const pre = el('pre','kt-code-block');
   pre.append(el('code','',blk.content));
   let jsonTreeWrap = null;
   if (jsonParsed.ok && typeof renderPrettyJsonTreeDom === 'function') {
    const jsonToggleBtn = el('button', 'kt-json-toggle', t('JSON 트리', 'JSON Tree'));
    jsonToggleBtn.type = 'button';
    jsonToggleBtn.setAttribute('aria-pressed', 'false');
    jsonToggleBtn.setAttribute('aria-label', t('JSON 트리와 원본 코드 전환', 'Toggle JSON Tree and Raw view'));
    jsonTreeWrap = el('div', 'kt-json-tree');
    jsonTreeWrap.hidden = true;
    jsonToggleBtn.addEventListener('click', ev => {
     ev.stopPropagation();
     const showTree = jsonTreeWrap.hidden;
     if (showTree && !jsonTreeWrap.childNodes.length) {
      jsonTreeWrap.append(renderPrettyJsonTreeDom(jsonParsed.value, 0, JSON_TREE_MAX_DEPTH));
     }
     jsonTreeWrap.hidden = !showTree;
     pre.hidden = showTree;
     jsonToggleBtn.setAttribute('aria-pressed', String(showTree));
     jsonToggleBtn.textContent = showTree ? t('원본 Raw', 'Raw') : t('JSON 트리', 'JSON Tree');
    });
    codeActs.prepend(jsonToggleBtn);
   }
   head.append(codeActs);
   card.append(head, pre);
   if (jsonTreeWrap) card.append(jsonTreeWrap);
   root.append(card);
  } else if (blk.type === 'svg' || blk.type === 'mermaid' || blk.type === 'chart') {
   hasRichBlock = true;
   root.append(buildChatVisualCard(blk.type === 'chart' ? 'chart' : (blk.type === 'svg' ? 'svg' : 'mermaid'), blk.content));
  } else if (blk.type === 'table') {
   hasRichBlock = true;
   const wrap = el('div','kt-table-wrap');
   const colCount = Math.max(blk.headers.length, blk.aligns.length, ...blk.rows.map(r => r.length));
   let curRows = blk.rows.slice();
   let sortCol = -1, sortDir = 'asc';
   const tools = el('div', 'kt-table-tools');
   tools.append(el('span', 'kt-read-chip', t(curRows.length + '행', curRows.length + ' rows')));
   const csvBtn = el('button', 'kt-table-csv-btn', t('📊 CSV 복사', '📊 Copy CSV'));
   csvBtn.type = 'button';
   csvBtn.setAttribute('aria-label', t('표를 CSV 형식으로 복사', 'Copy table as CSV'));
   csvBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    const csv = typeof markdownTableToCsv === 'function' ? markdownTableToCsv(blk.headers, curRows) : '';
    copyPlainText(csv, csvBtn);
   });
   tools.append(csvBtn);
   wrap.append(tools);
   const table = el('table','kt-table');
   const thead = document.createElement('thead');
   const htr = document.createElement('tr');
   const tbody = document.createElement('tbody');
   const renderTableRows = () => {
    tbody.replaceChildren();
    for (const r of curRows) {
     const tr = document.createElement('tr');
     for (let c = 0; c < colCount; c++) {
      const td = document.createElement('td');
      if (blk.aligns[c] && blk.aligns[c] !== 'left') td.style.textAlign = blk.aligns[c];
      appendInlineRich(td, r[c] ?? '');
      tr.append(td);
     }
     tbody.append(tr);
    }
   };
   const thNodes = [];
   for (let c = 0; c < colCount; c++) {
    const th = document.createElement('th');
    th.className = 'is-sortable';
    th.tabIndex = 0;
    th.setAttribute('aria-sort', 'none');
    if (blk.aligns[c] && blk.aligns[c] !== 'left') th.style.textAlign = blk.aligns[c];
    const toggleSort = ev => {
     ev.stopPropagation();
     if (sortCol === c) sortDir = sortDir === 'asc' ? 'desc' : 'asc';
     else { sortCol = c; sortDir = 'asc'; }
     if (typeof sortMarkdownTableRows === 'function') curRows = sortMarkdownTableRows(blk.rows, c, sortDir);
     thNodes.forEach((n, idx) => n.setAttribute('aria-sort', idx === c ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'));
     renderTableRows();
    };
    th.addEventListener('click', toggleSort);
    th.addEventListener('keydown', ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggleSort(ev); } });
    appendInlineRich(th, blk.headers[c] ?? '');
    thNodes.push(th);
    htr.append(th);
   }
   thead.append(htr);
   table.append(thead);
   if (curRows.length) { renderTableRows(); table.append(tbody); }
   wrap.append(table);
   root.append(wrap);
  }
 }
 if (hasRichBlock && bubbleEl) bubbleEl.classList.add('has-table');
 return root;
}
function extractMessageChoices(rawText) {
 const normalized = text(rawText).replace(/\r\n?/g, '\n');
 if (!normalized.trim()) return {bodyText: normalized, choices: []};
 const lines = normalized.split('\n');
 let hdrIdx = -1;
 for (let i = lines.length - 1; i >= 0; i--) {
  if (/^\s*(?:\*\*|__)?\s*\[\s*(?:선택지|choices?|options?)\s*\]\s*(?:\*\*|__)?\s*[:：]?\s*$/i.test(lines[i])) {
   hdrIdx = i;
   break;
  }
 }
 if (hdrIdx < 0) return {bodyText: normalized, choices: []};
 const tail = lines.slice(hdrIdx + 1).map(l => l.trim()).filter(Boolean);
 if (!tail.length || tail.length > 8) return {bodyText: normalized, choices: []};
 const choices = [];
 for (const line of tail) {
  if (/^```/.test(line)) return {bodyText: normalized, choices: []};
  const cleaned = line.replace(/^(?:[-*•·]|(?:\d{1,2}[.)]))\s+/, '').trim();
  if (!cleaned || cleaned.length > 120) return {bodyText: normalized, choices: []};
  if (!choices.includes(cleaned)) choices.push(cleaned);
 }
 if (!choices.length) return {bodyText: normalized, choices: []};
 return {bodyText: lines.slice(0, hdrIdx).join('\n').trimEnd(), choices};
}
// --- HubBot report card parser & renderer (start) ---
const HUBBOT_CARD_STATUS_TOKENS = [
 { tone: 'danger', label: '막힘', pattern: 'blocked|막힘' },
 { tone: 'review', label: '리뷰 중', pattern: 'review|리뷰\\s*중|검토\\s*중' },
 { tone: 'info', label: '진행 중', pattern: 'in_progress|in\\s*progress|진행\\s*중' },
 { tone: 'success', label: '완료', pattern: 'done|completed|완료' },
 { tone: 'neutral', label: '대기 중', pattern: 'queued|todo|pending|대기\\s*중' },
];
const HRC_TONE_LABELS = { info: '진행 중', review: '리뷰 중', neutral: '대기 중', success: '완료', danger: '막힘', warn: '주의' };
const HRC_TONES = ['info', 'review', 'neutral', 'success', 'danger', 'warn'];
const HRC_BOUNDARY = '[\\s·|,;:\\[\\]()\\-—]';
function normalizeHubBotCardTone(value, fallback) {
 const key = text(value).trim().toLowerCase();
 // Accept the mobile/web alias spellings the LLM emits (`warning`, `error`).
 const alias = key === 'warning' ? 'warn' : (key === 'error' ? 'danger' : key);
 return HRC_TONES.includes(alias) ? alias : (fallback || 'neutral');
}
function stripHubBotDecor(value) {
 return text(value)
  .replace(/[\u{1F000}-\u{1FAFF}\u{2190}-\u{21FF}\u{2300}-\u{23FF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu, ' ')
  .replace(/\s+/g, ' ')
  .trim();
}
function hubBotCardCleanRowText(value) {
 return text(value).replace(/^[\s>|·•*_~—–-]+/, '').replace(/[\s|·•*_~—–-]+$/, '').trim();
}
// Leading decorative mark -> (tone, badge) for plain-string `items[]` entries.
const HUBBOT_CARD_STRING_MARKS = [
 { marks: ['\u2705', '\u2714', '\u2713', '\u{1F7E2}'], tone: 'success', badge: '완료' },
 { marks: ['\u{1F6A8}', '\u26D4', '\u{1F534}', '\u{1F6D1}'], tone: 'danger', badge: '막힘' },
 { marks: ['\u26A0', '\u{1F7E1}', '\u{1F536}', '\u2757'], tone: 'warning', badge: '주의' },
 { marks: ['\u23F3', '\u23F1', '\u{1F550}', '\u{1F551}', '\u{1F552}'], tone: 'review', badge: '리뷰 중' },
];
function hubBotCardStringMark(value) {
 const src = text(value).trim();
 if (!src) return null;
 for (const entry of HUBBOT_CARD_STRING_MARKS) {
  for (const mark of entry.marks) if (src.startsWith(mark)) return entry;
 }
 return null;
}
function hubBotCardItemFromString(value) {
 const src = text(value).trim();
 const title = stripHubBotDecor(src);
 if (!title) return null;
 const mark = hubBotCardStringMark(src);
 return {
  id: '',
  title,
  meta: '',
  badge: mark ? mark.badge : '메모',
  tone: mark ? mark.tone : 'neutral',
 };
}
function hubBotCardCalloutFromString(value) {
 let body = stripHubBotDecor(hubBotCardCleanRowText(text(value)));
 if (!body) return null;
 const split = /^([^:：]{1,24})[:：]\s*([\s\S]+)$/.exec(body);
 if (split && /^(?:결론|요약|정리|summary|conclusion|note|참고)$/i.test(hubBotCardCleanRowText(split[1]))) {
  body = hubBotCardCleanRowText(split[2]);
 }
 if (!body) return null;
 return { tone: 'warning', title: '요약', body };
}
function matchHubBotCardStatus(value) {
 const src = text(value);
 for (const token of HUBBOT_CARD_STATUS_TOKENS) {
  const re = new RegExp('(^|' + HRC_BOUNDARY + ')(?:' + token.pattern + ')(?=$|' + HRC_BOUNDARY + ')', 'i');
  const m = re.exec(src);
  if (!m) continue;
  const lead = m[1] ? m[1].length : 0;
  return { index: m.index + lead, length: m[0].length - lead, tone: token.tone, label: token.label };
 }
 return null;
}
function parseHubBotCardTaskLine(line) {
 const m = /^(?:[-*•·]\s*)?#(\d{1,6})\b([\s\S]*)$/.exec(text(line).trim());
 if (!m) return null;
 const rest = m[2];
 const status = matchHubBotCardStatus(rest);
 if (!status) return null;
 const title = hubBotCardCleanRowText(rest.slice(0, status.index));
 const meta = hubBotCardCleanRowText(rest.slice(status.index + status.length));
 return { id: m[1], title: title || ('업무 #' + m[1]), meta, badge: status.label, tone: status.tone };
}
function parseHubBotCardCalloutLine(line) {
 const src = text(line).trim().replace(/^>\s*/, '');
 if (!src) return null;
 const marked = /[\u26A0\uFE0F]/.test(src);
 const keyword = /(문제점|문제\s*점|조정|주의)/.exec(src);
 const cleaned = stripHubBotDecor(src);
 if (!marked && !/^(?:문제점|문제\s*점|조정|주의)/.test(cleaned)) return null;
 const split = /^([^:：]{1,24})[:：]\s*(.+)$/.exec(cleaned);
 const fallbackTitle = keyword ? keyword[1].replace(/\s+/g, ' ') : '주의';
 const title = split ? hubBotCardCleanRowText(split[1]) : fallbackTitle;
 const body = split ? hubBotCardCleanRowText(split[2]) : hubBotCardCleanRowText(cleaned);
 if (!title && !body) return null;
 return { tone: 'warn', title: title || '주의', body };
}
function hubBotCardSubtitle(items) {
 const counts = { info: 0, review: 0, neutral: 0, success: 0, danger: 0 };
 for (const item of items) if (item && counts[item.tone] != null) counts[item.tone] += 1;
 const parts = ['info', 'review', 'neutral', 'success', 'danger']
  .filter(tone => counts[tone] > 0)
  .map(tone => HRC_TONE_LABELS[tone] + ' ' + counts[tone]);
 return '총 ' + items.length + '건' + (parts.length ? ' · ' + parts.join(' · ') : '');
}
function normalizeHubBotCardSpec(value) {
 const src = value && typeof value === 'object' && !Array.isArray(value) ? value : {};
 const items = (Array.isArray(src.items) ? src.items : []).slice(0, 12).map((item, index) => {
  // Real LLM output frequently emits `items: ["✅ ...", "⏳ ..."]`.
  if (typeof item === 'string') return hubBotCardItemFromString(item);
  const row = item && typeof item === 'object' ? item : {};
  return {
   id: text(row.id != null ? row.id : String(index + 1)).trim(),
   title: text(row.title).trim(),
   meta: text(row.meta).trim(),
   badge: text(row.badge).trim(),
   tone: normalizeHubBotCardTone(row.tone, 'neutral'),
  };
 }).filter(Boolean).filter(row => row.title);
 let callout = null;
 if (typeof src.callout === 'string') {
  callout = hubBotCardCalloutFromString(src.callout);
 } else if (src.callout && typeof src.callout === 'object') {
  const title = text(src.callout.title).trim();
  const body = text(src.callout.body).trim();
  if (title || body) callout = { tone: normalizeHubBotCardTone(src.callout.tone, 'warn'), title, body };
 }
 const actions = (Array.isArray(src.actions) ? src.actions : []).slice(0, 2).map((action, index) => {
  const row = action && typeof action === 'object' ? action : {};
  const label = text(row.label).trim() || text(row.prompt).trim();
  return {
   label,
   prompt: text(row.prompt).trim() || label,
   action: text(row.action).trim() || 'send',
   primary: typeof row.primary === 'boolean' ? row.primary : index === 0,
  };
 }).filter(action => action.label || action.prompt);
 const title = text(src.title).trim();
 const subtitle = text(src.subtitle).trim();
 const metrics = (Array.isArray(src.metrics) ? src.metrics : []).map(value => text(value).trim()).filter(Boolean).slice(0, 4);
 if (!title && !subtitle && !items.length && !callout && !actions.length && !metrics.length) return null;
 return { title, subtitle, metrics, items, callout, actions };
}
function hubBotCardFenceCount(value) {
 const hits = text(value).match(/```/g);
 return hits ? hits.length : 0;
}
function sanitizeHubBotCardPayload(value) {
 let body = text(value).replace(/\r\n?/g, '\n').trim();
 // Models sometimes repeat the fence opener or leave a trailing ``` inside.
 for (let guard = 0; guard < 4; guard += 1) {
  const next = body
   .replace(/^```[ \t]*/i, '')
   .replace(/^hubbot-card[ \t]*\n?/i, '')
   .trim();
  if (next === body) break;
  body = next;
 }
 return body.replace(/```[ \t]*$/, '').trim();
}
function extractHubBotCardFence(source) {
 const raw = text(source).replace(/\r\n?/g, '\n');
 const marker = /```[ \t]*hubbot-card[ \t]*\n/i.exec(raw);
 if (!marker) return null;
 const payloadStart = marker.index + marker[0].length;
 const close = raw.indexOf('```', payloadStart);
 const payloadEnd = close < 0 ? raw.length : close;
 let start = marker.index;
 let end = close < 0 ? raw.length : close + 3;
 // Unwrap an extra ``` fence wrapped around the whole hubbot-card block.
 const before = raw.slice(0, start);
 const outerOpen = /```[ \t]*\n[ \t\n]*$/.exec(before);
 if (outerOpen && hubBotCardFenceCount(before.slice(0, outerOpen.index)) % 2 === 0) {
  const outerClose = /^[ \t\n]*```/.exec(raw.slice(end));
  if (outerClose) {
   start = outerOpen.index;
   end += outerClose[0].length;
  }
 }
 return {
  payload: sanitizeHubBotCardPayload(raw.slice(payloadStart, payloadEnd)),
  raw: raw.slice(start, end),
  before: raw.slice(0, start),
  after: raw.slice(end),
 };
}
function extractHubBotCardFencedSpec(source) {
 const fence = extractHubBotCardFence(source);
 if (!fence || !fence.payload) return null;
 let parsed = null;
 try { parsed = JSON.parse(fence.payload); } catch { return null; }
 return normalizeHubBotCardSpec(parsed);
}
function parseHubBotCardFallback(source) {
 const fence = extractHubBotCardFence(source);
 if (!fence) return null;
 if (extractHubBotCardFencedSpec(source)) return null;
 return fence;
}
function autoParseHubBotReportCard(source) {
 const lines = text(source).replace(/\r\n?/g, '\n').split('\n');
 const items = [];
 let title = '';
 let callout = null;
 let inFence = false;
 for (const rawLine of lines) {
  const line = text(rawLine).trim();
  if (/^```/.test(line)) { inFence = !inFence; continue; }
  if (inFence) continue;
  if (!line) continue;
  if (/^\[\s*(?:선택지|choices?|options?)\s*\]\s*[:：]?\s*$/i.test(line)) break;
  const task = parseHubBotCardTaskLine(line);
  if (task) { items.push(task); continue; }
  const warn = parseHubBotCardCalloutLine(line);
  if (warn) { if (!callout) callout = warn; continue; }
  if (!title && !items.length && !callout) {
   const candidate = stripHubBotDecor(line.replace(/^#{1,6}\s+/, '').replace(/^[-*•>]\s*/, ''));
   if (candidate && candidate.length <= 80) title = candidate;
  }
 }
 if (!items.length) return null;
 const choices = extractMessageChoices(source).choices.slice(0, 2);
 const actions = choices.map((choice, index) => ({ label: choice, prompt: choice, action: 'send', primary: index === 0 }));
 return { title: title || '업무 현황', subtitle: hubBotCardSubtitle(items), items, callout, actions };
}
function parseHubBotReportCard(rawText) {
 const normalized = text(rawText).replace(/\r\n?/g, '\n');
 if (!normalized.trim()) return null;
 const fenced = extractHubBotCardFencedSpec(normalized);
 if (fenced) return fenced;
 return autoParseHubBotReportCard(normalized);
}
function createHubBotCardAlertIcon() {
 const ns = 'http://www.w3.org/2000/svg';
 const node = document.createElementNS(ns, 'svg');
 node.setAttribute('class', 'hrc-callout-ico');
 node.setAttribute('viewBox', '0 0 24 24');
 node.setAttribute('fill', 'none');
 node.setAttribute('stroke', 'currentColor');
 node.setAttribute('stroke-width', '1.9');
 node.setAttribute('stroke-linecap', 'round');
 node.setAttribute('stroke-linejoin', 'round');
 node.setAttribute('aria-hidden', 'true');
 node.setAttribute('focusable', 'false');
 const outline = document.createElementNS(ns, 'path');
 outline.setAttribute('d', 'M12 3.6 21.2 20H2.8L12 3.6Z');
 const stem = document.createElementNS(ns, 'path');
 stem.setAttribute('d', 'M12 9.4v4.2');
 const dot = document.createElementNS(ns, 'circle');
 dot.setAttribute('cx', '12');
 dot.setAttribute('cy', '16.8');
 dot.setAttribute('r', '0.95');
 dot.setAttribute('fill', 'currentColor');
 dot.setAttribute('stroke', 'none');
 node.appendChild(outline);
 node.appendChild(stem);
 node.appendChild(dot);
 return node;
}
function renderHubBotReportCard(spec, handlers) {
 const options = handlers && typeof handlers === 'object' ? handlers : {};
 const data = spec && typeof spec === 'object' ? spec : {};
 const card = document.createElement('div');
 card.className = 'hrc-card';
 card.setAttribute('role', 'group');
 const title = text(data.title).trim();
 if (title) {
  const titleNode = el('div', 'hrc-title');
  titleNode.textContent = title;
  card.append(titleNode);
 }
 const subtitle = text(data.subtitle).trim();
 const metrics = (Array.isArray(data.metrics) ? data.metrics : []).map(value => text(value).trim()).filter(Boolean).slice(0, 4);
 if (subtitle || metrics.length) {
  const metaRow = el('div', 'hrc-meta-row');
  if (subtitle) {
   const subtitleNode = el('div', 'hrc-subtitle');
   subtitleNode.textContent = subtitle;
   metaRow.append(subtitleNode);
  }
  for (const metric of metrics) metaRow.append(el('span', 'hrc-metric-chip', metric));
  card.append(metaRow);
 }
 const items = Array.isArray(data.items) ? data.items : [];
 if (items.length) {
  const list = el('div', 'hrc-task-list');
  for (const item of items) {
   const row = el('div', 'hrc-task-row');
   const main = el('div', 'hrc-task-main');
   const id = text(item && item.id).trim().replace(/^#/, '');
   const name = text(item && item.title).trim();
   const labelNode = el('span', 'hrc-task-label');
   labelNode.textContent = [id ? '#' + id : '', name].filter(Boolean).join(' ');
   main.append(labelNode);
   const meta = text(item && item.meta).trim();
   if (meta) {
    const metaNode = el('span', 'hrc-task-meta');
    metaNode.textContent = meta;
    main.append(metaNode);
   }
   row.append(main);
   const tone = normalizeHubBotCardTone(item && item.tone, 'neutral');
   const pill = el('span', 'hrc-status-pill is-' + tone);
   const statusDot = document.createElement('span');
   statusDot.className = 'hrc-status-dot';
   statusDot.setAttribute('aria-hidden', 'true');
   pill.appendChild(statusDot);
   const pillLabel = document.createElement('span');
   pillLabel.className = 'hrc-status-lbl';
   pillLabel.textContent = text(item && item.badge).trim() || HRC_TONE_LABELS[tone] || '';
   pill.appendChild(pillLabel);
   row.append(pill);
   list.append(row);
  }
  card.append(list);
 }
 const callout = data.callout && typeof data.callout === 'object' ? data.callout : null;
 const calloutTitle = callout ? text(callout.title).trim() : '';
 const calloutBody = callout ? text(callout.body).trim() : '';
 if (callout && (calloutTitle || calloutBody)) {
  const tone = normalizeHubBotCardTone(callout.tone, 'warn');
  const box = el('div', 'hrc-callout is-' + tone);
  box.setAttribute('role', 'note');
  const bodyWrap = el('div', 'hrc-callout-body');
  if (calloutTitle) bodyWrap.append(el('div', 'hrc-callout-title', calloutTitle));
  if (calloutBody) bodyWrap.append(el('p', 'hrc-callout-text', calloutBody));
  box.append(createHubBotCardAlertIcon(), bodyWrap);
  card.append(box);
 }
 const actions = (Array.isArray(data.actions) ? data.actions : [])
  .slice(0, 2)
  .filter(action => action && (text(action.label).trim() || text(action.prompt).trim()));
 if (actions.length) {
  const row = el('div', 'hrc-cta-row' + (actions.length === 1 ? ' is-single' : ''));
  actions.forEach((action, index) => {
   const label = text(action.label).trim() || text(action.prompt).trim();
   const primary = typeof action.primary === 'boolean' ? action.primary : index === 0;
   const btn = el('button', 'hrc-btn ' + (primary ? 'hrc-btn-primary' : 'hrc-btn-secondary'), label);
   btn.type = 'button';
   btn.dataset.hrcAction = text(action.action).trim() || 'send';
   btn.addEventListener('click', event => {
    event.stopPropagation();
    const prompt = text(action.prompt).trim() || label;
    if (typeof options.onSend === 'function') options.onSend(prompt, action);
   });
   row.append(btn);
  });
  card.append(row);
 }
 return card;
}
function sendHubBotCardPrompt(promptText) {
 const prompt = text(promptText).trim();
 if (!prompt || typeof $ !== 'function') return;
 const inp = $('ktmInput');
 if (!inp) return;
 inp.value = prompt;
 if (typeof updateKtmTargetSummary === 'function') updateKtmTargetSummary();
 const form = $('ktmForm');
 if (form && typeof form.requestSubmit === 'function') form.requestSubmit();
}
function renderHubBotCardFallbackNote(fence) {
 const payload = text(fence && fence.payload).trim();
 const box = document.createElement('details');
 box.className = 'hrc-raw-fallback';
 const summary = document.createElement('summary');
 summary.className = 'hrc-raw-fallback-summary';
 summary.textContent = typeof t === 'function'
  ? t('구조화 카드 형식 오류 — 원문 보기', 'Malformed structured card — view raw')
  : '구조화 카드 형식 오류 — 원문 보기';
 box.append(summary);
 if (payload) {
  const pre = document.createElement('pre');
  pre.className = 'hrc-raw-fallback-pre';
  pre.textContent = payload;
  box.append(pre);
 }
 return box;
}
// --- HubBot report card parser & renderer (end) ---
function extractYouTubeIds(rawText) {
 const ids = [], re = /https?:\/\/(?:www\.|m\.)?(?:youtube\.com\/(?:watch\?(?:[^\s&#]*&)*v=|shorts\/|embed\/)|youtu\.be\/)([A-Za-z0-9_-]{11})\b/g;
 let m;
 while ((m = re.exec(text(rawText))) !== null && ids.length < 2) {
  if (!ids.includes(m[1])) ids.push(m[1]);
 }
 return ids;
}
function renderYouTubeCards(rawText) {
 const ids = extractYouTubeIds(rawText);
 if (!ids.length) return null;
 const frag = document.createDocumentFragment();
 for (const id of ids) {
  const card = el('button','kt-yt-card'); card.type = 'button'; card.title = t('클릭하여 YouTube 영상 바로 재생','Click to play YouTube video');
  const thumb = document.createElement('img'); thumb.className = 'kt-yt-thumb'; thumb.loading = 'lazy'; thumb.alt = 'YouTube preview';
  thumb.src = 'https://i.ytimg.com/vi/' + id + '/hqdefault.jpg';
  const play = el('span','kt-yt-play',t('▶ YouTube 바로 재생','▶ Play YouTube'));
  card.append(thumb,play);
  card.addEventListener('click',event => {
   event.stopPropagation();
   const iframe = document.createElement('iframe');
   iframe.className = 'kt-yt-frame';
   iframe.src = 'https://www.youtube-nocookie.com/embed/' + id + '?autoplay=1';
   iframe.allow = 'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture';
   iframe.allowFullscreen = true;
   iframe.referrerPolicy = 'strict-origin-when-cross-origin';
   card.replaceWith(iframe);
  });
  frag.append(card);
 }
 return frag;
}
const ogPreviewCache = new Map();
function extractPreviewUrls(rawText) {
 const urls = [], re = /https?:\/\/[^\s<>"]+/g;
 let m;
 while ((m = re.exec(text(rawText))) !== null && urls.length < 2) {
  let url = m[0];
  while (url.length > 8 && /[.,!?;:)\]}'"]$/.test(url)) url = url.slice(0,-1);
  if (/^https?:\/\/(?:www\.|m\.)?(?:youtube\.com\/(?:watch|shorts|embed)|youtu\.be\/)/i.test(url)) continue;
  if (!urls.includes(url)) urls.push(url);
 }
 return urls;
}
function buildOgCardElement(data, fallbackUrl) {
 const a = document.createElement('a');
 a.className = 'kt-og-card';
 a.href = data.url || fallbackUrl;
 a.target = '_blank'; a.rel = 'noopener noreferrer';
 a.addEventListener('click',event => { event.preventDefault(); event.stopPropagation(); openLinkWithSafetyCheck(data.url || fallbackUrl, data.title || data.site_name || data.domain || fallbackUrl); });
 if (data.image) {
  const img = document.createElement('img');
  img.className = 'kt-og-img'; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer';
  img.alt = text(data.title || data.domain || '');
  img.src = data.image;
  img.addEventListener('error',() => img.remove());
  a.append(img);
 }
 const body = el('div','kt-og-body');
 if (data.title) body.append(el('div','kt-og-title',data.title));
 if (data.description) body.append(el('div','kt-og-desc',data.description));
 const site = [data.site_name, data.domain].filter(Boolean).filter((v,i,arr) => arr.indexOf(v) === i).join(' · ');
 if (site) body.append(el('div','kt-og-site',site));
 a.append(body);
 return a;
}
function fetchOgPreviewCached(url) {
 const existing = ogPreviewCache.get(url);
 if (existing) return existing;
 const entry = {status:'loading',data:null};
 ogPreviewCache.set(url, entry);
 api('/api/link-preview?url=' + encodeURIComponent(url)).then(data => {
  if (data && data.ok && (data.title || data.image)) {
   entry.status = 'ready'; entry.data = data;
   renderMessengerIfOpen(); refreshOpenPairPopover();
  } else {
   entry.status = 'none';
  }
 }).catch(() => { entry.status = 'none'; });
 return entry;
}
function renderOgCards(rawText) {
 const urls = extractPreviewUrls(rawText);
 if (!urls.length) return null;
 const frag = document.createDocumentFragment();
 let added = 0;
 for (const url of urls) {
  const entry = fetchOgPreviewCached(url);
  if (entry.status === 'ready' && entry.data) {
   frag.append(buildOgCardElement(entry.data, url));
   added += 1;
  }
 }
 return added ? frag : null;
}
$('mlbClose').addEventListener('click',() => $('mediaLightbox').close());
$('mediaLightbox').addEventListener('click',event => { if (event.target === $('mediaLightbox')) $('mediaLightbox').close(); });
function addKtmFiles(fileList) {
 const incoming = [...(fileList || [])].filter(Boolean);
 if (!incoming.length) return;
 ktmPendingFiles = [...ktmPendingFiles, ...incoming].slice(0, MAX_FILES);
 renderKtmFiles();
 status('ktmStatus','');
}
(() => {
 const main = document.querySelector('.ktm-main'), overlay = $('ktmDropOverlay');
 if (!main || !overlay) return;
 let depth = 0;
 const hasFiles = ev => ev.dataTransfer && [...(ev.dataTransfer.types || [])].includes('Files');
 main.addEventListener('dragenter',ev => { if (!hasFiles(ev) || roomConfig(activeRoomId).type === 'history') return; ev.preventDefault(); depth += 1; overlay.hidden = false; });
 main.addEventListener('dragover',ev => { if (!hasFiles(ev) || roomConfig(activeRoomId).type === 'history') return; ev.preventDefault(); ev.dataTransfer.dropEffect = 'copy'; });
 main.addEventListener('dragleave',ev => { if (!hasFiles(ev)) return; depth = Math.max(0, depth - 1); if (!depth) overlay.hidden = true; });
 main.addEventListener('drop',ev => {
  depth = 0; overlay.hidden = true;
  if (roomConfig(activeRoomId).type === 'history') return;
  if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
   ev.preventDefault();
   addKtmFiles(ev.dataTransfer.files);
   $('ktmInput').focus();
  }
 });
})();
$('ktmInput').addEventListener('paste',event => {
 const items = event.clipboardData && event.clipboardData.items ? [...event.clipboardData.items] : [];
 const pasted = [];
 for (const item of items) {
  if (item.kind !== 'file') continue;
  const f = item.getAsFile();
  if (!f) continue;
  if (!f.name || f.name === 'image.png') {
   const ext = (f.type.split('/')[1] || 'png').replace(/[^a-z0-9]/gi,'') || 'png';
   const stamp = new Date().toTimeString().slice(0,8).replace(/:/g,'');
   try { pasted.push(new File([f], 'pasted-' + stamp + '.' + ext, {type: f.type || 'image/png'})); }
   catch { pasted.push(f); }
  } else pasted.push(f);
 }
 if (pasted.length) { event.preventDefault(); addKtmFiles(pasted); }
});
// Topic/group rooms (grp:/task:) may call the built-in HubBot: the virtual peer
// never lives in peers() or the room member list, so both the @-mention picker
// and the target resolver surface it here (deduped against member entries).
function hubBotMentionPeerForRoom(cfg) {
 if (!cfg || cfg.type !== 'group') return null;
 const id = text(cfg.id);
 if (!id.startsWith('grp:') && !id.startsWith('task:') && cfg.isTaskRoom !== true) return null;
 return typeof peerOrHubBotById === 'function' ? peerOrHubBotById('hubbot') : null;
}
function mentionCandidatesForRoom(cfg, query = '') {
 if (!cfg || (cfg.type !== 'all' && cfg.type !== 'group' && cfg.type !== 'peer_pair')) return [];
 const q = text(query).trim().toLowerCase();
 const list = [];
 if (!q || '전체'.includes(q) || 'all'.includes(q)) {
  list.push({id:'__all__',label:t('전체','all'),sub:t('방 전체 멤버','Everyone in room'),color:'',isAll:true,isOnline:true});
 }
 const members = cfg.members.map(id => peers().find(p => p.id === id)).filter(Boolean);
 const hubBotPeer = hubBotMentionPeerForRoom(cfg);
 const candidates = hubBotPeer && !members.some(p => p.id === 'hubbot') ? [...members, hubBotPeer] : members;
 candidates.sort((a,b) => (online(a) ? 0 : 1) - (online(b) ? 0 : 1) || peerLabel(a).localeCompare(peerLabel(b)));
 for (const peer of candidates) {
  const label = peerLabel(peer), alias = text(peer.alias || peer.id);
  const hubBotKey = peer.id === 'hubbot' ? 'hubbot' : '';
  if (q && !label.toLowerCase().includes(q) && !alias.toLowerCase().includes(q) && !(hubBotKey && hubBotKey.includes(q))) continue;
  list.push({id:peer.id,label,sub:alias !== label ? alias : '',color:colorForEndpoint(peer.id),isAll:false,isOnline:online(peer)});
 }
 return list;
}
function resolveReplyTargetPeerId(replyObj, cfg) {
 const senderId = replyObj ? (replyObj.fromId != null ? replyObj.fromId : replyObj.from_id) : null;
 if (!senderId || isMeSender(senderId)) return null;
 const rawId = text(senderId).trim();
 if (!rawId) return null;
 const activeTargets = cfg && Array.isArray(cfg.sendTargets) ? cfg.sendTargets : [];
 const peer = peers().find(p => p.id === rawId);
 let targetId = rawId;
 if (peer && isHost(peer)) {
  const children = hostChildren(peer.id);
  const inActiveTargets = activeTargets.length
   ? children.find(c => activeTargets.includes(c.id) && !isMuted(c))
   : null;
  if (!inActiveTargets) return null;
  targetId = inActiveTargets.id;
 }
 const targetPeer = peers().find(p => p.id === targetId);
 if (isMuted(targetPeer)) return null;
 if (activeTargets.length && !activeTargets.includes(targetId)) return null;
 return targetId;
}
function resolveEffectiveTargets(textVal, cfg, replyObj = ktmReplyTo) {
 if (!cfg || (cfg.type !== 'all' && cfg.type !== 'group' && cfg.type !== 'peer_pair')) return {targets:cfg ? cfg.sendTargets : [],mentioned:false,replyScoped:false};
 const str = text(textVal);
 const replyPeerId = resolveReplyTargetPeerId(replyObj, cfg);
 if (!str.includes('@')) {
  if (replyPeerId) return {targets:[replyPeerId],mentioned:false,replyScoped:true};
  return {targets:cfg.sendTargets,mentioned:false,replyScoped:false};
 }
 const members = cfg.members.map(id => peers().find(p => p.id === id)).filter(Boolean);
 const hubBotPeer = hubBotMentionPeerForRoom(cfg);
 const mentionPeers = hubBotPeer && !members.some(p => p.id === 'hubbot') ? [...members, hubBotPeer] : members;
 // Build sorted name tokens (longest first so "@OpenBot-Mac-Rep" matches before shorter names).
 const tokens = [];
 for (const peer of mentionPeers) {
  const label = peerLabel(peer).trim(), alias = text(peer.alias || '').trim();
  if (label) tokens.push({key:label.toLowerCase(),id:peer.id});
  if (alias && alias.toLowerCase() !== label.toLowerCase()) tokens.push({key:alias.toLowerCase(),id:peer.id});
  if (peer.id === 'hubbot') tokens.push({key:'hubbot',id:peer.id});
 }
 tokens.sort((a,b) => b.key.length - a.key.length);
 const picked = [];
 let sawAll = false;
 const re = /(?:^|\s)@([^\s@]+)/g;
 let match;
 while ((match = re.exec(str)) !== null) {
  const raw = match[1].replace(/[.,!?:;]+$/,'').toLowerCase();
  if (!raw) continue;
  if (raw === '전체' || raw === 'all') { sawAll = true; continue; }
  const found = tokens.find(t => t.key === raw);
  if (found && !picked.includes(found.id)) picked.push(found.id);
 }
 if (sawAll) return {targets:cfg.sendTargets,mentioned:false,replyScoped:false};
 if (picked.length) return {targets:picked,mentioned:true,replyScoped:false};
 if (replyPeerId) return {targets:[replyPeerId],mentioned:false,replyScoped:true};
 return {targets:cfg.sendTargets,mentioned:false,replyScoped:false};
}
let ktmTargetPopoverTargetIds = [];
function ktmTargetPeerById(id) {
 if (typeof peerOrHubBotById === 'function') return peerOrHubBotById(id);
 return peers().find(p => p.id === id) || null;
}
function ktmTargetStatusInfo(id) {
 const peer = ktmTargetPeerById(id);
 if (!peer) return {label:t('오프라인','Offline'),tone:'offline'};
 if (isMuted(peer)) return {label:t('일시정지','Paused'),tone:'muted'};
 if (online(peer)) return {label:t('온라인','Online'),tone:'online'};
 return {label:t('오프라인','Offline'),tone:'offline'};
}
function currentKtmTargetMoreBtn() {
 const summary = $('ktmTargetSummary');
 return summary && typeof summary.querySelector === 'function' ? summary.querySelector('.ktm-target-more-btn') : null;
}
function closeKtmTargetPopover(restoreFocus = false) {
 const pop = $('ktmTargetPopover');
 const btn = currentKtmTargetMoreBtn();
 if (pop) pop.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus && typeof btn.focus === 'function') btn.focus();
 }
}
function renderKtmTargetPopover(targetIds) {
 const pop = $('ktmTargetPopover');
 if (!pop) return;
 pop.replaceChildren();
 const list = el('div','ktm-target-list');
 list.setAttribute('role','list');
 for (const targetId of targetIds) {
  const info = ktmTargetStatusInfo(targetId);
  const row = el('div','ktm-target-row is-' + info.tone);
  row.setAttribute('role','listitem');
  const dot = el('span','ktm-target-dot');
  dot.setAttribute('aria-hidden','true');
  row.append(
   dot,
   el('span','ktm-target-name',displayName(targetId)),
   el('span','ktm-target-status',info.label),
  );
  list.append(row);
 }
 pop.append(list);
}
function openKtmTargetPopover() {
 const pop = $('ktmTargetPopover');
 const btn = currentKtmTargetMoreBtn();
 if (!pop || !btn || ktmTargetPopoverTargetIds.length <= 1) {
  closeKtmTargetPopover(false);
  return false;
 }
 renderKtmTargetPopover(ktmTargetPopoverTargetIds);
 pop.hidden = false;
 btn.setAttribute('aria-expanded', 'true');
 return true;
}
function toggleKtmTargetPopover() {
 const pop = $('ktmTargetPopover');
 if (pop && !pop.hidden) {
  closeKtmTargetPopover(false);
  return false;
 }
 return openKtmTargetPopover();
}
function syncKtmTargetPopoverTargets(targetIds) {
 ktmTargetPopoverTargetIds = Array.isArray(targetIds) ? targetIds.slice() : [];
 if (ktmTargetPopoverTargetIds.length <= 1) {
  closeKtmTargetPopover(false);
  return;
 }
 const pop = $('ktmTargetPopover');
 if (pop && !pop.hidden) renderKtmTargetPopover(ktmTargetPopoverTargetIds);
 const btn = currentKtmTargetMoreBtn();
 if (btn) btn.setAttribute('aria-expanded', pop && !pop.hidden ? 'true' : 'false');
}
var lastKtmTargetSummaryKey = '';
function updateKtmTargetSummary(cfg = roomConfig(activeRoomId)) {
 if (!cfg) return;
 if (cfg.type === 'history') { closeKtmTargetPopover(false); return; }
 const input = $('ktmInput'), res = resolveEffectiveTargets(input ? input.value : '', cfg);
 const targetIds = Array.isArray(res.targets) ? res.targets.slice() : [];
 const targetNames = targetIds.map(id => displayName(id));
 const targetBar = $('ktmTargetSummary');
 const objectNoteOnly = cfg.type === 'object_thread' && !targetIds.length;
 const isDirectMuted = !objectNoteOnly && !targetNames.length && cfg.type === 'direct' && cfg.members.length === 1 && isMuted(peers().find(p => p.id === cfg.members[0]));
 const nextKey = [cfg.id, cfg.type, Boolean(res.mentioned), Boolean(res.replyScoped), objectNoteOnly, targetIds.join(','), targetNames.join(','), Boolean(isDirectMuted), lang].join('|');
 if (lastKtmTargetSummaryKey === nextKey && targetBar.childNodes && targetBar.childNodes.length > 0) return;
 lastKtmTargetSummaryKey = nextKey;
 targetBar.replaceChildren(document.createTextNode(t('받는 대상: ','To: ')));
 if (res.mentioned) targetBar.append(el('span','ktm-mention-pill',t('@멘션 지정','@mention')));
 else if (res.replyScoped) targetBar.append(el('span','ktm-reply-pill',t('↩ 답글 대상만','↩ Reply target only')));
 if (objectNoteOnly) {
  targetBar.append(el('span','ktm-object-note-pill',t('객체 메모','Object note')));
  targetBar.append(el('strong','',t('봇 깨우기 없음','No bot wake-up')));
 } else if (!targetNames.length) {
  targetBar.append(el('strong','',isDirectMuted ? t('일시정지됨 (재개 후 전송 가능)','Paused (resume to send)') : t('없음 (온라인 봇이 없습니다)','None (no online bots)')));
 }
 else if (targetNames.length === 1) targetBar.append(el('strong','',targetNames[0]));
 else {
  targetBar.append(el('strong','',targetNames[0]));
  const overflowCount = targetNames.length - 1;
  const moreBtn = el('button','ktm-target-more-btn','+' + overflowCount);
  moreBtn.type = 'button';
  moreBtn.setAttribute('aria-expanded','false');
  moreBtn.setAttribute('aria-controls','ktmTargetPopover');
  const moreLabel = t('받는 대상 ' + targetNames.length + '명 전체 보기','Show all ' + targetNames.length + ' recipients');
  moreBtn.setAttribute('aria-label',moreLabel);
  moreBtn.title = moreLabel;
  targetBar.append(moreBtn);
 }
 $('ktmSend').disabled = !targetIds.length && !objectNoteOnly;
 syncKtmTargetPopoverTargets(targetIds);
}
if ($('ktmTargetSummary')) {
 $('ktmTargetSummary').addEventListener('click', event => {
  const target = event && event.target;
  const btn = target && typeof target.closest === 'function' ? target.closest('.ktm-target-more-btn') : null;
  if (!btn || !$('ktmTargetSummary').contains(btn)) return;
  event.preventDefault();
  event.stopPropagation();
  toggleKtmTargetPopover();
 });
}
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
 document.addEventListener('click', event => {
  const pop = $('ktmTargetPopover');
  if (!pop || pop.hidden) return;
  const target = event && event.target;
  const btn = currentKtmTargetMoreBtn();
  if (target && ((typeof pop.contains === 'function' && pop.contains(target)) || (btn && typeof btn.contains === 'function' && btn.contains(target)))) return;
  closeKtmTargetPopover(false);
 });
 document.addEventListener('keydown', event => {
  if (!event || event.key !== 'Escape') return;
  const pop = $('ktmTargetPopover');
  if (!pop || pop.hidden) return;
  event.preventDefault();
  event.stopPropagation();
  closeKtmTargetPopover(true);
 }, true);
}
// --- Group Opinion Summary (1-click bundle & send to one chosen agent) ---
function hideSummaryPanel() {
 const panel = $('ktmSummaryPanel');
 if (panel) panel.hidden = true;
 if ($('ktmSummarizeBtn')) $('ktmSummarizeBtn').setAttribute('aria-expanded', 'false');
}
function collectGroupSummaryItems(cfg, scope = 'latest_round') {
 const allMsgs = messengerMessagePool(cfg ? cfg.id : '');
 const roomIdx = buildRoomIndex(allMsgs);
 const raw = roomRawMessages(cfg, roomIdx);
 const timeline = groupRoomTimeline(raw, cfg, roomIdx.map).filter(it => {
  const body = text(it.text).trim();
  if (!body) return false;
  if (body.startsWith('[그룹 의견 정리 요청') || body.startsWith('[Group opinion summary')) return false;
  return true;
 });
 if (!timeline.length) return [];
 if (scope === 'all_room') return timeline;
 if (scope === 'last_10') return timeline.slice(-10);
 if (scope === 'last_30') return timeline.slice(-30);
 // latest_round: find latest human message that has at least 1 bot reply after it (or latest human message).
 let startIdx = -1;
 for (let i = timeline.length - 1; i >= 0; i--) {
  if (!isMeSender(timeline[i].fromId)) continue;
  const hasBotAfter = timeline.slice(i + 1).some(it => !isMeSender(it.fromId));
  if (hasBotAfter) { startIdx = i; break; }
  if (startIdx < 0) startIdx = i;
 }
 return startIdx >= 0 ? timeline.slice(startIdx) : timeline.slice(-10);
}
function populateSummaryAgents(cfg) {
 const sel = $('ktmSumAgent'); if (!sel) return;
 const prev = sel.value;
 sel.replaceChildren();
 const roomSet = new Set(cfg.members || []);
 const allBots = botPeers();
 const inRoom = allBots.filter(b => roomSet.has(b.id)).sort((a,b) => (online(a) ? 0 : 1) - (online(b) ? 0 : 1));
 const outside = allBots.filter(b => !roomSet.has(b.id) && online(b));
 const addOpts = (parent, list) => {
  for (const b of list) {
   const opt = document.createElement('option');
   opt.value = b.id;
   opt.textContent = (online(b) ? '🟢 ' : '⚪ ') + peerLabel(b);
   parent.append(opt);
  }
 };
 if (inRoom.length) {
  const g1 = document.createElement('optgroup'); g1.label = t('이 방 에이전트','Agents in this room');
  addOpts(g1, inRoom); sel.append(g1);
 }
 if (outside.length) {
  const g2 = document.createElement('optgroup'); g2.label = t('기타 온라인 에이전트','Other online agents');
  addOpts(g2, outside); sel.append(g2);
 }
 if (prev && [...sel.options].some(o => o.value === prev)) sel.value = prev;
}
function refreshSummaryPreview() {
 const cfg = roomConfig(activeRoomId);
 const scope = $('ktmSumScope') ? $('ktmSumScope').value : 'latest_round';
 const items = collectGroupSummaryItems(cfg, scope);
 const preview = $('ktmSumPreview'), sendBtn = $('ktmSumSend'), sel = $('ktmSumAgent');
 if (!preview) return;
 const meCount = items.filter(it => isMeSender(it.fromId)).length;
 const botItems = items.filter(it => !isMeSender(it.fromId));
 const botNames = [...new Set(botItems.map(it => displayName(it.fromId, it.fromAlias)))];
 if (!items.length) {
  preview.textContent = t('정리할 대화 메시지가 아직 없습니다.','No messages to summarize yet.');
 } else if (!botItems.length) {
  preview.textContent = t('포함: 질문 ' + meCount + '건 · 봇 의견 0건 (아직 봇 답변이 없습니다)','Included: ' + meCount + ' question(s), 0 bot replies yet');
 } else {
  preview.textContent = t(
   '포함: 질문 ' + meCount + '건 · 봇 의견 ' + botItems.length + '건 (' + botNames.join(', ') + ')',
   'Included: ' + meCount + ' question(s), ' + botItems.length + ' bot replies (' + botNames.join(', ') + ')'
  );
 }
 if (sendBtn) sendBtn.disabled = !items.length || !(sel && sel.value);
}
function openSummaryPanel() {
 const cfg = roomConfig(activeRoomId);
 if (cfg.type !== 'group' && cfg.type !== 'all') return;
 const panel = $('ktmSummaryPanel'); if (!panel) return;
 populateSummaryAgents(cfg);
 const promptInput = $('ktmSumPrompt');
 if (promptInput && !promptInput.value.trim()) {
  promptInput.value = t(
   '아래 그룹 대화방에 모인 에이전트별 의견을 공통점·차이점·핵심 결론 순으로 한 번에 정리해 줘.',
   'Summarize the opinions gathered in this group room by common points, differences, and key recommendation.'
  );
 }
 refreshSummaryPreview();
 panel.hidden = false;
 if ($('ktmSummarizeBtn')) $('ktmSummarizeBtn').setAttribute('aria-expanded', 'true');
 if (promptInput) promptInput.focus();
}
$('ktmSummarizeBtn').addEventListener('click',() => {
 const panel = $('ktmSummaryPanel');
 if (panel && !panel.hidden) hideSummaryPanel();
 else openSummaryPanel();
});
$('ktmSumCancel').addEventListener('click',hideSummaryPanel);
$('ktmSumScope').addEventListener('change',refreshSummaryPreview);
$('ktmSumAgent').addEventListener('change',refreshSummaryPreview);
$('ktmSumSend').addEventListener('click',async () => {
 const cfg = roomConfig(activeRoomId);
 const agentId = $('ktmSumAgent') ? $('ktmSumAgent').value : '';
 const scope = $('ktmSumScope') ? $('ktmSumScope').value : 'latest_round';
 const instruction = ($('ktmSumPrompt') ? $('ktmSumPrompt').value : '').trim()
  || t('아래 그룹 대화방에 모인 에이전트별 의견을 공통점·차이점·핵심 결론 순으로 한 번에 정리해 줘.','Summarize the group opinions below.');
 const items = collectGroupSummaryItems(cfg, scope);
 if (!agentId || !items.length) return;
 const MAX_TOTAL = 24000, MAX_EACH = 3500;
 const lines = [];
 let used = 0;
 for (const it of items) {
  const who = isMeSender(it.fromId) ? t('나','Me') : displayName(it.fromId, it.fromAlias);
  const stamp = localHourMinute(it.sent_at) || '';
  const body = text(it.text).trim();
  const clipped = body.length > MAX_EACH ? body.slice(0, MAX_EACH) + '…' : body;
  const entry = '[' + who + (stamp ? ' · ' + stamp : '') + ']\n' + clipped;
  if (used + entry.length > MAX_TOTAL && lines.length) {
   lines.push(t('… (이후 메시지 생략)','… (remaining messages truncated)'));
   break;
  }
  lines.push(entry);
  used += entry.length;
 }
 const header = t('[그룹 의견 정리 요청 · ' + cfg.name + ']', '[Group opinion summary · ' + cfg.name + ']');
 const divider = t('--- 모인 의견 (' + items.length + '건) ---', '--- Collected opinions (' + items.length + ') ---');
 const footer = t('--- 끝 ---', '--- End ---');
 const fullText = header + '\n' + instruction + '\n\n' + divider + '\n' + lines.join('\n\n') + '\n' + footer;
 const btn = $('ktmSumSend'); btn.disabled = true; status('ktmStatus','');
 try {
  const me = mePeer();
  const body = {text: fullText, room_id: cfg.id, to_id: agentId};
  if (me) body.from_id = me.id;
  await api('/api/messages', {method:'POST', body:JSON.stringify(body)});
  hideSummaryPanel();
  pulse({from_id: me ? me.id : 'dashboard', to_id: agentId});
  await refresh(); renderMessenger(true);
 } catch (error) {
  status('ktmStatus', error.message);
 } finally {
  btn.disabled = false;
 }
});
if ($('ktmBookmarksBtn')) {
 $('ktmBookmarksBtn').addEventListener('click', () => {
  const pop = $('ktmBookmarksPopover');
  if (!pop) return;
  closeApprovalsPopover(false);
  const willOpen = pop.hidden;
  if (willOpen) renderBookmarksPopover(activeRoomId);
  pop.hidden = !willOpen;
  $('ktmBookmarksBtn').setAttribute('aria-expanded', String(willOpen));
 });
}
if ($('ktmBookmarksPopClose')) $('ktmBookmarksPopClose').addEventListener('click', () => closeBookmarksPopover(true));
if ($('ktmApprovalsPopClose')) $('ktmApprovalsPopClose').addEventListener('click', () => closeApprovalsPopover(true));
if ($('ktmDensityBtn')) {
 $('ktmDensityBtn').addEventListener('click', () => {
  chatDensity = chatDensity === 'compact' ? 'comfortable' : 'compact';
  try { localStorage.setItem('peers_bridge.chatDensity', chatDensity); } catch {}
  syncDensityBtnUi();
  renderMessengerMain(false, true);
  showToast(chatDensity === 'compact' ? t('컴팩트 밀도로 전환됨', 'Switched to Compact density') : t('여유 밀도로 전환됨', 'Switched to Comfortable density'), 'success');
 });
}
if ($('ktmSoundBtn')) {
 $('ktmSoundBtn').addEventListener('click', () => {
  soundAlertEnabled = !soundAlertEnabled;
  try { localStorage.setItem('peers_bridge.soundAlert', soundAlertEnabled ? '1' : '0'); } catch {}
  syncSoundBtnUi();
  if (soundAlertEnabled) playNotificationChime();
  showToast(soundAlertEnabled ? t('🔔 알림음이 켜졌습니다', '🔔 Sound chime enabled') : t('🔇 알림음이 꺼졌습니다', '🔇 Sound chime muted'), 'success');
 });
}
let slashState = { open: false, start: 0, end: 0, items: [], index: 0 };
let ktmComposing = false;
let ktmMdPreviewOpen = false;
function closeSlashMenu() {
 const menu = $('ktmSlashMenu');
 if (!slashState.open && (!menu || menu.hidden)) return;
 slashState = { open: false, start: 0, end: 0, items: [], index: 0 };
 if (menu) { menu.hidden = true; menu.replaceChildren(); }
 const input = $('ktmInput');
 if (input && (input.getAttribute('aria-activedescendant') || '').startsWith('ktm-slash-opt-')) {
  input.removeAttribute('aria-activedescendant');
 }
}
function syncKtmInputHeight() {
 const input = $('ktmInput');
 if (!input || !input.style) return '';
 input.style.height = 'auto';
 if (!input.value) {
  input.style.height = '';
  return '';
 }
 const maxH = (typeof isMobileViewport === 'function' && isMobileViewport()) ? 84 : 120;
 const nextH = Math.min(Math.max(input.scrollHeight || 38, 38), maxH) + 'px';
 input.style.height = nextH;
 return nextH;
}
let ktmHeightRafId = 0;
function scheduleKtmInputHeightSync() {
 if (typeof requestAnimationFrame !== 'function') { syncKtmInputHeight(); return; }
 if (ktmHeightRafId) return;
 ktmHeightRafId = requestAnimationFrame(() => { ktmHeightRafId = 0; syncKtmInputHeight(); });
}
function syncKtmTaskToggleIndicator() {
 const taskBtn = $('ktmTaskToggle'), fmtBtn = $('ktmFmtToggleBtn');
 const active = Boolean(taskBtn && taskBtn.getAttribute('aria-pressed') === 'true');
 if (fmtBtn) {
  if (fmtBtn.classList) fmtBtn.classList.toggle('has-task-active', active);
  const label = active
   ? t('서식·템플릿 도구 (업무 등록 켜짐)', 'Formatting and template tools (task mode on)')
   : t('서식·템플릿 도구', 'Formatting and template tools');
  const tip = active
   ? t('서식·템플릿 도구 (B · 코드 · / · 📌 · 미리보기) (업무 등록 켜짐)', 'Formatting and template tools (B · code · / · 📌 · preview) (task mode on)')
   : t('서식·템플릿 도구 (B · 코드 · / · 📌 · 미리보기)', 'Formatting and template tools (B · code · / · 📌 · preview)');
  fmtBtn.setAttribute('aria-label', label);
  fmtBtn.title = tip;
 }
 return active;
}
function syncKtmComposerMeta(options = {}) {
 const input = $('ktmInput'), counter = $('ktmCharCounter'), previewBox = $('ktmMarkdownPreview'), previewBody = $('ktmMarkdownPreviewBody');
 if (!input) return;
 if (options && options.deferHeight) scheduleKtmInputHeightSync();
 else syncKtmInputHeight();
 const val = input.value || '';
 if (counter) {
  const show = val.length > 200;
  counter.hidden = !show;
  if (show) {
   const lines = val.split(/\r?\n/).length;
   counter.textContent = t(val.length + '자 · ' + lines + '줄', val.length + ' chars · ' + lines + ' lines');
  }
 }
 if (previewBox && previewBody) {
  previewBox.hidden = !ktmMdPreviewOpen;
  if (ktmMdPreviewOpen) {
   previewBody.replaceChildren();
   if (val.trim()) previewBody.append(renderMentionParagraph(val));
   else previewBody.append(el('p', 'form-note', t('미리볼 내용을 입력해 주세요…', 'Type Markdown to preview…')));
  }
 }
}
function setComposerToolbarOpen(open) {
 const isOpen = Boolean(open);
 const tb = $('ktmComposerToolbar');
 const btn = $('ktmFmtToggleBtn');
 if (tb) tb.hidden = !isOpen;
 if (btn) btn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
 if (!isOpen) {
  ktmMdPreviewOpen = false;
  const previewBtn = $('ktmMdPreviewToggle');
  if (previewBtn) previewBtn.setAttribute('aria-pressed', 'false');
  syncKtmComposerMeta();
  if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 }
 return isOpen;
}
function insertSlashTemplate(tpl) {
 const input = $('ktmInput');
 if (!input || !tpl) return;
 const body = tpl.builtin ? (lang === 'en' ? tpl.bodyEn : tpl.bodyKo) : text(tpl.body);
 const val = input.value;
 const before = val.slice(0, slashState.start);
 const after = val.slice(slashState.end);
 input.value = before + body + after;
 const caret = before.length + body.length;
 input.setSelectionRange(caret, caret);
 closeSlashMenu();
 updateKtmTargetSummary();
 syncKtmComposerMeta();
 if (activeRoomId && activeRoomId !== 'history') {
  ktmDraftRoomId = activeRoomId;
  draftStore.set(activeRoomId, input.value);
 }
 input.focus();
}
function renderSlashTemplateDialog() {
 const list = $('slashTplList');
 if (!list) return;
 list.replaceChildren();
 const all = slashTemplatesStore.listAll();
 for (const tpl of all) {
  const row = el('div', 'slash-tpl-row');
  const info = el('div', 'slash-tpl-info');
  const label = tpl.builtin ? t(tpl.labelKo, tpl.labelEn) : tpl.label;
  const body = tpl.builtin ? t(tpl.bodyKo, tpl.bodyEn) : tpl.body;
  const head = el('div', 'group');
  head.append(el('span', 'ktm-slash-cmd', tpl.command), el('strong', '', label));
  if (tpl.builtin) head.append(el('span', 'badge', t('기본', 'Built-in')));
  info.append(head, el('div', 'slash-tpl-body', body));
  row.append(info);
  if (!tpl.builtin) {
   const del = el('button', 'danger', '×');
   del.type = 'button';
   const delLbl = t('템플릿 ' + tpl.command + ' 삭제', 'Delete template ' + tpl.command);
   del.setAttribute('aria-label', delLbl);
   del.title = delLbl;
   del.addEventListener('click', () => {
    slashTemplatesStore.remove(tpl.id);
    renderSlashTemplateDialog();
   });
   row.append(del);
  }
  list.append(row);
 }
}
function openSlashTemplateDialog() {
 closeSlashMenu();
 const dlg = $('slashTemplateDialog');
 if (!dlg) return;
 status('slashTplError', '');
 renderSlashTemplateDialog();
 if (!dlg.open) dlg.showModal();
 if ($('slashTplCmdInput')) $('slashTplCmdInput').focus();
}
function renderSlashMenu() {
 const menu = $('ktmSlashMenu'), input = $('ktmInput');
 if (!menu) return;
 if (!slashState.open) { closeSlashMenu(); return; }
 closeMentionMenu();
 if (typeof closeKtmComposerToolsPopover === 'function') closeKtmComposerToolsPopover(false);
 menu.replaceChildren();
 if (!slashState.items.length) {
  menu.append(el('p', 'form-note', t('일치하는 템플릿이 없습니다.', 'No matching slash templates.')));
 } else {
  slashState.items.forEach((tpl, idx) => {
   const isActive = idx === slashState.index;
   const btn = el('button', 'ktm-slash-item' + (isActive ? ' active' : ''));
   btn.type = 'button';
   btn.id = 'ktm-slash-opt-' + idx;
   btn.setAttribute('role', 'option');
   btn.setAttribute('aria-selected', String(isActive));
   const label = tpl.builtin ? t(tpl.labelKo, tpl.labelEn) : tpl.label;
   const body = tpl.builtin ? t(tpl.bodyKo, tpl.bodyEn) : tpl.body;
   const meta = el('span', 'ktm-slash-meta');
   meta.append(el('span', 'ktm-slash-label', label), el('span', 'ktm-slash-prev', clipText(body, 64)));
   btn.append(el('span', 'ktm-slash-cmd', tpl.command), meta);
   btn.addEventListener('mousedown', ev => { ev.preventDefault(); insertSlashTemplate(tpl); });
   menu.append(btn);
  });
  if (input && slashState.items[slashState.index]) {
   input.setAttribute('aria-activedescendant', 'ktm-slash-opt-' + slashState.index);
  }
 }
 const manageBtn = el('button', 'ktm-slash-manage-btn', t('+ 템플릿 관리', '+ Manage Templates'));
 manageBtn.type = 'button';
 manageBtn.addEventListener('mousedown', ev => { ev.preventDefault(); openSlashTemplateDialog(); });
 menu.append(manageBtn);
 menu.hidden = false;
}
function syncSlashFromInput(forceOpen = false) {
 const input = $('ktmInput');
 if (!input || ktmComposing || roomConfig(activeRoomId).type === 'history') { closeSlashMenu(); return; }
 const pos = input.selectionStart ?? input.value.length;
 const matched = matchSlashTrigger(input.value, pos);
 if (!matched && !forceOpen) { closeSlashMenu(); return; }
 const all = slashTemplatesStore.listAll();
 const items = filterSlashTemplates(all, matched ? matched.query : '', lang);
 const prevIdx = slashState.open ? Math.min(slashState.index, Math.max(0, items.length - 1)) : 0;
 slashState = {
  open: true,
  start: matched ? matched.start : pos,
  end: matched ? matched.end : pos,
  items,
  index: Math.max(0, prevIdx),
 };
 renderSlashMenu();
}
function closeMentionMenu() {
 const menu = $('ktmMentionMenu');
 if (!mentionState.open && (!menu || menu.hidden)) return;
 mentionState = {open:false,start:0,end:0,items:[],index:0};
 if (menu) { menu.hidden = true; menu.replaceChildren(); }
}
function insertMentionItem(item) {
 const input = $('ktmInput'); if (!input || !item) return;
 const val = input.value;
 const replacement = '@' + item.label + ' ';
 input.value = val.slice(0, mentionState.start) + replacement + val.slice(mentionState.end);
 const caret = mentionState.start + replacement.length;
 input.setSelectionRange(caret, caret);
 closeMentionMenu();
 updateKtmTargetSummary();
 syncKtmComposerMeta();
 input.focus();
}
function renderMentionMenu() {
 const menu = $('ktmMentionMenu'); if (!menu) return;
 if (!mentionState.open || !mentionState.items.length) { closeMentionMenu(); return; }
 closeSlashMenu();
 if (typeof closeKtmComposerToolsPopover === 'function') closeKtmComposerToolsPopover(false);
 menu.replaceChildren();
 mentionState.items.forEach((item, idx) => {
  const btn = el('button','ktm-mention-item' + (idx === mentionState.index ? ' active' : '') + (!item.isAll && !item.isOnline ? ' offline' : ''));
  btn.type = 'button'; btn.setAttribute('role','option'); btn.setAttribute('aria-selected',String(idx === mentionState.index));
  const av = el('span','ktm-mention-av',item.isAll ? '📢' : peerInitials(item.label));
  if (item.isAll) { av.style.background = '#fee500'; av.style.color = '#191919'; }
  else if (item.color) { av.style.background = item.color; av.style.color = contrastTextForHex(item.color); }
  btn.append(av,el('span','ktm-mention-name','@' + item.label));
  if (item.sub) btn.append(el('span','ktm-mention-sub',item.sub));
  if (!item.isAll) btn.append(el('span',item.isOnline ? 'badge ok' : 'badge off',item.isOnline ? 'ON' : 'OFF'));
  btn.addEventListener('mousedown',event => { event.preventDefault(); insertMentionItem(item); });
  menu.append(btn);
 });
 menu.hidden = false;
}
function syncMentionFromInput() {
 const input = $('ktmInput'), cfg = roomConfig(activeRoomId);
 updateKtmTargetSummary(cfg);
 if (!input || (cfg.type !== 'all' && cfg.type !== 'group' && cfg.type !== 'peer_pair')) { closeMentionMenu(); return; }
 const pos = input.selectionStart ?? input.value.length;
 const before = input.value.slice(0, pos);
 const match = /(^|\s)(@[^\s@]*)$/.exec(before);
 if (!match) { closeMentionMenu(); return; }
 const token = match[2], query = token.slice(1), start = pos - token.length;
 const items = mentionCandidatesForRoom(cfg, query);
 if (!items.length) { closeMentionMenu(); return; }
 const prevIdx = mentionState.open ? Math.min(mentionState.index, items.length - 1) : 0;
 mentionState = {open:true,start,end:pos,items,index:Math.max(0, prevIdx)};
 renderMentionMenu();
}
$('ktmInput').addEventListener('compositionstart', () => { ktmComposing = true; closeSlashMenu(); });
$('ktmInput').addEventListener('compositionend', () => { ktmComposing = false; syncMentionFromInput(); syncSlashFromInput(false); });
$('ktmInput').addEventListener('input', event => {
 const composing = Boolean(event && event.isComposing) || ktmComposing;
 if (!composing || mentionState.open || lastKtmTargetSummaryKey === '' || String($('ktmInput').value || '').includes('@')) syncMentionFromInput();
 if (!mentionState.open && !composing) syncSlashFromInput(false);
 else if (mentionState.open) closeSlashMenu();
 syncKtmComposerMeta({ deferHeight: true });
 const roomId = activeRoomId;
 if (roomId && roomId !== 'history') {
  ktmDraftRoomId = roomId;
  const presenceChanged = draftStore.set(roomId, $('ktmInput').value);
  if (presenceChanged) renderMessengerSidebar();
 }
});
$('ktmInput').addEventListener('click', () => {
 syncMentionFromInput();
 if (!mentionState.open) syncSlashFromInput(false);
});
$('ktmInput').addEventListener('blur', () => setTimeout(() => { closeMentionMenu(); closeSlashMenu(); }, 130));
$('ktmInput').addEventListener('keydown', event => {
 if (mentionState.open && mentionState.items.length) {
  if (event.key === 'ArrowDown') { event.preventDefault(); mentionState.index = (mentionState.index + 1) % mentionState.items.length; renderMentionMenu(); return; }
  if (event.key === 'ArrowUp') { event.preventDefault(); mentionState.index = (mentionState.index + mentionState.items.length - 1) % mentionState.items.length; renderMentionMenu(); return; }
  if ((event.key === 'Enter' || event.key === 'Tab') && !event.isComposing) { event.preventDefault(); insertMentionItem(mentionState.items[mentionState.index]); return; }
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeMentionMenu(); return; }
 }
 if (slashState.open) {
  if (event.key === 'ArrowDown' && slashState.items.length) { event.preventDefault(); slashState.index = (slashState.index + 1) % slashState.items.length; renderSlashMenu(); return; }
  if (event.key === 'ArrowUp' && slashState.items.length) { event.preventDefault(); slashState.index = (slashState.index + slashState.items.length - 1) % slashState.items.length; renderSlashMenu(); return; }
  if (event.key === 'Enter' && !event.isComposing && slashState.items[slashState.index]) { event.preventDefault(); insertSlashTemplate(slashState.items[slashState.index]); return; }
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeSlashMenu(); return; }
 }
 if (event.key === 'Tab' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing) {
  const ktmBookmarksPopover = $('ktmBookmarksPopover'), ktmApprovalsPopover = $('ktmApprovalsPopover'), ktmThreadDrawer = $('ktmThreadDrawer');
  const input = $('ktmInput');
  const pos = input.selectionStart ?? 0;
  if (!slashState.open && !mentionState.open && !(ktmBookmarksPopover && !ktmBookmarksPopover.hidden) && !(ktmApprovalsPopover && !ktmApprovalsPopover.hidden) && !(ktmThreadDrawer && !ktmThreadDrawer.hidden) && isCaretInsideUnclosedCodeFence(input.value, pos)) {
   event.preventDefault();
   const end = input.selectionEnd ?? pos;
   input.value = input.value.slice(0, pos) + '  ' + input.value.slice(end);
   input.setSelectionRange(pos + 2, pos + 2);
   syncKtmComposerMeta();
   return;
  }
 }
 if (event.key === 'Escape' && ktmReplyTo) { event.preventDefault(); event.stopPropagation(); clearKtmReply(); return; }
 if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('ktmForm').requestSubmit(); }
});
function applyKtmToolbarFormat(kind) {
 const input = $('ktmInput');
 if (!input) return;
 const next = applyComposerFormat(input.value, input.selectionStart ?? input.value.length, input.selectionEnd ?? input.value.length, kind);
 input.value = next.value;
 input.focus();
 input.setSelectionRange(next.selectionStart, next.selectionEnd);
 updateKtmTargetSummary();
 syncKtmComposerMeta();
 if (activeRoomId && activeRoomId !== 'history') {
  ktmDraftRoomId = activeRoomId;
  draftStore.set(activeRoomId, input.value);
 }
}
if ($('ktmFmtBoldBtn')) $('ktmFmtBoldBtn').addEventListener('click', () => applyKtmToolbarFormat('bold'));
if ($('ktmFmtCodeBtn')) $('ktmFmtCodeBtn').addEventListener('click', () => applyKtmToolbarFormat('code'));
if ($('ktmFmtCodeBlockBtn')) $('ktmFmtCodeBlockBtn').addEventListener('click', () => applyKtmToolbarFormat('codeblock'));
if ($('ktmFmtBulletBtn')) $('ktmFmtBulletBtn').addEventListener('click', () => applyKtmToolbarFormat('bullet'));
if ($('ktmSlashTriggerBtn')) {
 $('ktmSlashTriggerBtn').addEventListener('click', () => {
  if (slashState.open) closeSlashMenu();
  else {
   if ($('ktmInput')) $('ktmInput').focus();
   syncSlashFromInput(true);
  }
 });
}
if ($('ktmMdPreviewToggle')) {
 $('ktmMdPreviewToggle').addEventListener('click', () => {
  ktmMdPreviewOpen = !ktmMdPreviewOpen;
  $('ktmMdPreviewToggle').setAttribute('aria-pressed', String(ktmMdPreviewOpen));
  syncKtmComposerMeta();
  if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 });
}
if ($('ktmFmtToggleBtn')) {
 $('ktmFmtToggleBtn').addEventListener('click', () => {
  const tb = $('ktmComposerToolbar');
  setComposerToolbarOpen(Boolean(tb && tb.hidden));
 });
}
if ($('ktmComposerToolbar')) {
 $('ktmComposerToolbar').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('ktmComposerToolbar').hidden) {
   event.preventDefault();
   event.stopPropagation();
   setComposerToolbarOpen(false);
   if ($('ktmFmtToggleBtn') && typeof $('ktmFmtToggleBtn').focus === 'function') {
    $('ktmFmtToggleBtn').focus();
   }
  }
 });
}
if ($('slashTplCloseX')) $('slashTplCloseX').addEventListener('click', () => $('slashTemplateDialog').close());
if ($('slashTplCloseBtn')) $('slashTplCloseBtn').addEventListener('click', () => $('slashTemplateDialog').close());
if ($('slashTplForm')) {
 $('slashTplForm').addEventListener('submit', ev => {
  ev.preventDefault();
  status('slashTplError', '');
  const added = slashTemplatesStore.add($('slashTplCmdInput').value, $('slashTplLabelInput').value, $('slashTplBodyInput').value);
  if (!added) {
   status('slashTplError', t('올바른 /명령어와 내용을 입력해 주세요 (중복 불가).', 'Enter a valid unique /command and prompt body.'));
   return;
  }
  $('slashTplCmdInput').value = '';
  $('slashTplLabelInput').value = '';
  $('slashTplBodyInput').value = '';
  renderSlashTemplateDialog();
  showToast(t('템플릿 ' + added.command + ' 추가됨', 'Added template ' + added.command), 'success');
 });
}
function closeKtmComposerToolsPopover(restoreFocus = false) {
 const pop = $('ktmComposerToolsPopover');
 const btn = $('ktmComposerToolsBtn');
 if (pop) pop.hidden = true;
 if (btn) {
  btn.setAttribute('aria-expanded', 'false');
  if (restoreFocus && typeof btn.focus === 'function') btn.focus();
 }
}
function syncKtmComposerToolsPopover() {
 const taskBtn = $('ktmTaskToggle');
 const previewBtn = $('ktmMdPreviewToggle');
 const autoReadBtn = $('ktmAutoReadBtn');
 const soundBtn = $('ktmSoundBtn');
 const taskOn = Boolean(taskBtn && taskBtn.getAttribute('aria-pressed') === 'true');
 const previewOn = Boolean((typeof ktmMdPreviewOpen !== 'undefined' && ktmMdPreviewOpen) || (previewBtn && previewBtn.getAttribute('aria-pressed') === 'true'));
 const autoReadOn = Boolean((typeof autoReadTtsEnabled !== 'undefined' && autoReadTtsEnabled) || (autoReadBtn && autoReadBtn.getAttribute('aria-pressed') === 'true'));
 const soundOn = Boolean((typeof soundAlertEnabled !== 'undefined' && soundAlertEnabled) || (soundBtn && soundBtn.getAttribute('aria-pressed') === 'true'));
 const setSwitch = (id, on) => {
  const sw = $(id);
  if (sw) sw.setAttribute('aria-checked', String(Boolean(on)));
 };
 setSwitch('ktmToolSwitchTask', taskOn);
 setSwitch('ktmToolSwitchPreview', previewOn);
 setSwitch('ktmToolSwitchAutoRead', autoReadOn);
 setSwitch('ktmToolSwitchSound', soundOn);
 const activeCount = (taskOn ? 1 : 0) + (previewOn ? 1 : 0) + (autoReadOn ? 1 : 0) + (soundOn ? 1 : 0);
 const cntEl = $('ktmToolsActiveCount');
 if (cntEl) cntEl.textContent = t(activeCount + '개 활성', activeCount + ' active');
 const badge = $('ktmComposerToolsBadge');
 if (badge) {
  badge.hidden = activeCount === 0;
  badge.textContent = activeCount > 0 ? String(activeCount) : '';
 }
 const toolsBtn = $('ktmComposerToolsBtn');
 if (toolsBtn && toolsBtn.classList) toolsBtn.classList.toggle('has-active', activeCount > 0);
 return activeCount;
}
function setKtmComposerToolsPopoverOpen(open, restoreFocus = false) {
 const isOpen = Boolean(open);
 const pop = $('ktmComposerToolsPopover');
 const btn = $('ktmComposerToolsBtn');
 if (!isOpen) {
  closeKtmComposerToolsPopover(restoreFocus);
  return false;
 }
 if (typeof closeSlashMenu === 'function') closeSlashMenu();
 if (typeof closeMentionMenu === 'function') closeMentionMenu();
 syncKtmComposerToolsPopover();
 if (pop) pop.hidden = false;
 if (btn) btn.setAttribute('aria-expanded', 'true');
 return true;
}
if ($('ktmComposerToolsBtn')) {
 $('ktmComposerToolsBtn').addEventListener('click', () => {
  const pop = $('ktmComposerToolsPopover');
  setKtmComposerToolsPopoverOpen(Boolean(pop && pop.hidden), false);
 });
}
if ($('ktmComposerToolsPopover')) {
 $('ktmComposerToolsPopover').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('ktmComposerToolsPopover').hidden) {
   event.preventDefault();
   event.stopPropagation();
   closeKtmComposerToolsPopover(true);
  }
 });
}
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
 document.addEventListener('click', event => {
  const pop = $('ktmComposerToolsPopover');
  if (!pop || pop.hidden) return;
  const btn = $('ktmComposerToolsBtn');
  const tgt = event && event.target;
  if (tgt && ((typeof pop.contains === 'function' && pop.contains(tgt)) || (btn && typeof btn.contains === 'function' && btn.contains(tgt)))) return;
  closeKtmComposerToolsPopover(false);
 });
}
if ($('ktmComposerSlashQuickBtn')) {
 $('ktmComposerSlashQuickBtn').addEventListener('click', () => {
  closeKtmComposerToolsPopover(false);
  if (slashState.open) closeSlashMenu();
  else {
   if ($('ktmInput') && typeof $('ktmInput').focus === 'function') $('ktmInput').focus();
   syncSlashFromInput(true);
  }
 });
}
if ($('ktmToolSwitchTask')) {
 $('ktmToolSwitchTask').addEventListener('click', () => {
  const taskBtn = $('ktmTaskToggle');
  if (taskBtn) {
   const next = taskBtn.getAttribute('aria-pressed') !== 'true';
   taskBtn.setAttribute('aria-pressed', String(next));
   if (typeof syncKtmTaskToggleIndicator === 'function') syncKtmTaskToggleIndicator();
  }
  syncKtmComposerToolsPopover();
 });
}
if ($('ktmToolSwitchPreview')) {
 $('ktmToolSwitchPreview').addEventListener('click', () => {
  ktmMdPreviewOpen = !ktmMdPreviewOpen;
  if ($('ktmMdPreviewToggle')) $('ktmMdPreviewToggle').setAttribute('aria-pressed', String(ktmMdPreviewOpen));
  if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
  syncKtmComposerToolsPopover();
 });
}
if ($('ktmToolSwitchAutoRead')) {
 $('ktmToolSwitchAutoRead').addEventListener('click', () => {
  const btn = $('ktmAutoReadBtn');
  if (btn && typeof btn.click === 'function') {
   btn.click();
  } else {
   const next = !(typeof autoReadTtsEnabled !== 'undefined' && autoReadTtsEnabled);
   if (typeof saveAutoReadTtsPref === 'function') saveAutoReadTtsPref(next);
  }
  syncKtmComposerToolsPopover();
 });
}
if ($('ktmToolSwitchSound')) {
 $('ktmToolSwitchSound').addEventListener('click', () => {
  const btn = $('ktmSoundBtn');
  if (btn && typeof btn.click === 'function') {
   btn.click();
  } else if (typeof soundAlertEnabled !== 'undefined') {
   soundAlertEnabled = !soundAlertEnabled;
   if (typeof syncSoundBtnUi === 'function') syncSoundBtnUi();
  }
  syncKtmComposerToolsPopover();
 });
}
async function dispatchOptimisticMessage(entry) {
 if (!entry) return;
 try {
  const attIds = Array.isArray(entry.files) && entry.files.length ? await uploadFiles(entry.files, 'ktmStatus') : [];
  const me = mePeer();
  const body = { text: entry.text, room_id: entry.roomId };
  if (me) body.from_id = me.id;
  if (entry.replyToId != null && Number.isInteger(entry.replyToId)) body.reply_to_id = entry.replyToId;
  if (entry.createTask) body.create_task = true;
  if (attIds.length) body.attachments = attIds;
  if (entry.sendTargets.length === 1) body.to_id = entry.sendTargets[0];
  else if (entry.sendTargets.length > 1) body.to_ids = entry.sendTargets;
  await api('/api/messages', { method: 'POST', body: JSON.stringify(body) });
  optimisticRemove(optimisticMessages, entry.roomId, entry.clientId);
  status('ktmStatus', '');
  if (entry.roomId && roomDeliveryFailState.has(entry.roomId)) {
   const sentTargetPeer = entry.sendTargets.length === 1 ? peers().find(p => p.id === entry.sendTargets[0]) : null;
   if (!sentTargetPeer || !peerDegraded(sentTargetPeer)) roomDeliveryFailState.delete(entry.roomId);
  }
  const fromId = me ? me.id : 'dashboard';
  for (const tid of entry.sendTargets) pulse({ from_id: fromId, to_id: tid });
  await refresh();
  renderMessenger(true);
 } catch (error) {
  const errMsg = error && error.message ? error.message : t('메시지 전송 실패', 'Failed to send message');
  const isOfflineErr = (typeof navigator !== 'undefined' && navigator.onLine === false) || (error instanceof TypeError);
  if (isOfflineErr && typeof offlineOutboxStore !== 'undefined' && offlineOutboxStore && !entry.files.length && entry.text) {
   offlineOutboxStore.enqueue({ id: entry.clientId, roomId: entry.roomId, text: entry.text, sendTargets: entry.sendTargets, replyToId: entry.replyToId, createTask: entry.createTask });
   optimisticRemove(optimisticMessages, entry.roomId, entry.clientId);
   if (typeof renderKtmOutboxBar === 'function') renderKtmOutboxBar();
   showToast(t('📡 오프라인 · 발신 대기열에 저장했습니다', '📡 Offline · queued in outbox'), 'warn');
   renderMessenger(false);
   return;
  }
  optimisticMarkFailed(optimisticMessages, entry.roomId, entry.clientId, errMsg);
  if (entry.roomId) {
   const failTargetId = entry.sendTargets.length === 1 ? entry.sendTargets[0] : '';
   recordRoomDeliveryFailure(entry.roomId, errMsg, failTargetId);
  }
  status('ktmStatus', errMsg);
  renderMessenger(false);
 }
}
function retryOptimisticMessage(roomId, clientId) {
 const updated = optimisticMarkSending(optimisticMessages, roomId, clientId);
 if (!updated) return;
 status('ktmStatus', '');
 renderMessenger(false);
 void dispatchOptimisticMessage(updated);
}
function discardOptimisticMessage(roomId, clientId) {
 if (optimisticRemove(optimisticMessages, roomId, clientId)) {
  status('ktmStatus', '');
  renderMessenger(false);
 }
}
$('ktmForm').addEventListener('submit',async event => {
 event.preventDefault();
 closeMentionMenu();
 closeSlashMenu();
 const cfg = roomConfig(activeRoomId), input = $('ktmInput'), textVal = input.value.trim();
 if (!textVal && !ktmPendingFiles.length) return;
 const resolved = resolveEffectiveTargets(textVal, cfg), sendTargets = resolved.targets;
 const objectNoteOnly = cfg && cfg.type === 'object_thread' && !sendTargets.length;
 if (!sendTargets.length && !objectNoteOnly) { status('ktmStatus',t('전송할 대상 봇이 없습니다.','No target bots available.')); return; }
 status('ktmStatus','');
 const replyToId = ktmReplyTo && Number.isInteger(ktmReplyTo.id) ? ktmReplyTo.id : null;
 const createTask = Boolean($('ktmTaskToggle') && $('ktmTaskToggle').getAttribute('aria-pressed') === 'true');
 const filesSnapshot = ktmPendingFiles.slice();
 const entry = optimisticAdd(optimisticMessages, {
  clientId: 'opt-' + Date.now() + '-' + (++optimisticSeq),
  roomId: cfg.id,
  text: textVal,
  replyToId,
  createTask,
  sendTargets: sendTargets.slice(),
  files: filesSnapshot,
  status: 'sending',
  error: '',
 });
 markActiveRoomReadOnLeave(cfg.id);
 if (typeof latchKtmUnreadScrollLanded === 'function') latchKtmUnreadScrollLanded(cfg.id);
 input.value = '';
 syncKtmComposerMeta();
 draftStore.remove(cfg.id);
 ktmPendingFiles = [];
 renderKtmFiles();
 clearKtmReply();
 if ($('ktmTaskToggle')) $('ktmTaskToggle').setAttribute('aria-pressed','false');
 syncKtmTaskToggleIndicator();
 if (typeof closeKtmComposerToolsPopover === 'function') closeKtmComposerToolsPopover(false);
 if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 updateKtmTargetSummary(cfg);
 renderMessenger(true);
 input.focus();
 void dispatchOptimisticMessage(entry);
});
function refreshTopologyActivityInPlace() {
 const root = $('topology'); if (!root) return;
 let stateChanged = false;
 const byId = new Map(peers().map(p => [p.id, p]));
 for (const node of root.querySelectorAll('g.peer-node[data-peer]')) {
  const peer = byId.get(node.dataset.peer);
  if (!peer) continue;
  const act = peerActivity(peer);
  if ((node.dataset.actState || 'idle') !== act.state) { stateChanged = true; break; }
  if (act.state === 'working' || act.state === 'waiting') {
   const subEl = node.querySelector('text[data-act-sub]');
   if (subEl) subEl.textContent = clipText(act.detail + (act.since ? ' · ' + formatElapsed(act.since) : ''), 20);
  }
 }
 if (stateChanged) renderTopology();
}
setInterval(() => {
 if (!displayed || paused) return;
 const hasActive = peers().some(p => { const s = peerActivity(p).state; return s === 'working' || s === 'waiting'; });
 const hasTypingDom = !!($('ktmLog') && $('ktmLog').querySelector('.kt-typing-row'));
 const hasWorkBar = !!($('ktmWorkBar') && !$('ktmWorkBar').hidden);
 if (hasActive || hasTypingDom || hasWorkBar || Number($('workingCount').textContent) > 0) { updateWorkingLight(); refreshTopologyActivityInPlace(); refreshOpenHostPopover(); renderMessengerIfOpen(); if ($('messengerDialog') && $('messengerDialog').open) renderMessengerWorkBar(roomConfig(activeRoomId)); }
},5000);
