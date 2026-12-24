// --- Stage 4 PR-1b: add-bot preset registry (single lookup for every add-bot path) ---
// Pure data lookup, no DOM. Labels and descriptions are NOT retyped here: they
// are read from ONBOARDING_BOT_TEMPLATES and GS_QUICK_PRESETS (05-pure-helpers-b)
// so each preset label has exactly one source. This module only adds the
// routing metadata openRegisterModal(kind, preset) needs.
// Edit note: a new preset belongs in one of those two lists; add routing below
// only when it is a quick chip without a matching template.
const BOT_ADD_QUICK_ROUTES = Object.freeze({
 'coding-cli': Object.freeze({ kind: 'peer', servicePreset: '', category: 'cli' }),
 webhook: Object.freeze({ kind: 'service', servicePreset: 'webhook', category: 'cloud' }),
});

function listBotAddPresets() {
 const templates = typeof ONBOARDING_BOT_TEMPLATES !== 'undefined' ? ONBOARDING_BOT_TEMPLATES : [];
 const quick = typeof GS_QUICK_PRESETS !== 'undefined' ? GS_QUICK_PRESETS : [];
 const out = templates.map(tpl => Object.freeze({
  id: tpl.id,
  labelKo: tpl.nameKo,
  labelEn: tpl.nameEn,
  kind: tpl.registerKind,
  servicePreset: tpl.registerKind === 'service' ? tpl.presetKey : '',
  category: tpl.category,
  descKo: tpl.descKo,
  descEn: tpl.descEn,
 }));
 for (const chip of quick) {
  const route = BOT_ADD_QUICK_ROUTES[chip.id];
  if (!route || out.some(item => item.id === chip.id)) continue;
  out.push(Object.freeze({
   id: chip.id,
   labelKo: chip.labelKo,
   labelEn: chip.labelEn,
   kind: route.kind,
   servicePreset: route.servicePreset,
   category: route.category,
   descKo: chip.promptKo,
   descEn: chip.promptEn,
  }));
 }
 return out;
}

function botAddPreset(id) {
 const key = String(id || '');
 return listBotAddPresets().find(item => item.id === key) || null;
}
