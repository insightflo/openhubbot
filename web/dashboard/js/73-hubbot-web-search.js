// --- HubBot Web Search settings card (W2 web UI): Firecrawl / Tavily ---
// Sync + payload helpers for the #hubbotWebSearchSection card at the end of
// the Key (API 키) panel in the HubBot settings dialog. The card is static
// markup in markup/10-dialogs-core.html; this module only reads and writes
// form values (value/checked/textContent), never raw HTML string injection,
// and reuses the shared key-status helpers from 70-hubbot-drawer.js.
// Contract (PUT /api/hubbot/config): web_search_provider is always sent and
// normalizes to firecrawl | tavily; firecrawl_api_key / tavily_api_key are
// only sent when a new key was typed; clear_* flags are only sent when the
// matching delete checkbox is checked. GET replies expose
// has_firecrawl_api_key / firecrawl_api_key_hint (and the tavily pair), so
// saved keys are shown masked and never round-tripped to the client.
function hubBotWebSearchKeySaved(src, flagKey, hintKey) {
 return hubBotKeySavedFlag(src[flagKey]) || Boolean(text(src[hintKey]).trim());
}
function hubBotWebSearchProvider(value) {
 return text(value).trim().toLowerCase() === 'tavily' ? 'tavily' : 'firecrawl';
}
function syncHubBotWebSearchUi(cfg) {
 const src = hubBotPlainObject(cfg) || {};
 const providerSel = $('hubbotWebSearchProvider');
 if (providerSel) providerSel.value = hubBotWebSearchProvider(src.web_search_provider);
 if ($('hubbotFirecrawlApiKey')) $('hubbotFirecrawlApiKey').value = '';
 if ($('hubbotFirecrawlApiKeyClear')) $('hubbotFirecrawlApiKeyClear').checked = false;
 if ($('hubbotTavilyApiKey')) $('hubbotTavilyApiKey').value = '';
 if ($('hubbotTavilyApiKeyClear')) $('hubbotTavilyApiKeyClear').checked = false;
 const firecrawlHint = $('hubbotFirecrawlApiKeyHint');
 if (firecrawlHint) firecrawlHint.textContent = hubBotKeyStatusText(hubBotWebSearchKeySaved(src, 'has_firecrawl_api_key', 'firecrawl_api_key_hint'), src.firecrawl_api_key_hint);
 const tavilyHint = $('hubbotTavilyApiKeyHint');
 if (tavilyHint) tavilyHint.textContent = hubBotKeyStatusText(hubBotWebSearchKeySaved(src, 'has_tavily_api_key', 'tavily_api_key_hint'), src.tavily_api_key_hint);
}
function collectHubBotWebSearchFormValues() {
 return {
  provider: $('hubbotWebSearchProvider') ? $('hubbotWebSearchProvider').value : 'firecrawl',
  firecrawlApiKey: $('hubbotFirecrawlApiKey') ? $('hubbotFirecrawlApiKey').value : '',
  clearFirecrawlApiKey: Boolean($('hubbotFirecrawlApiKeyClear') && $('hubbotFirecrawlApiKeyClear').checked),
  tavilyApiKey: $('hubbotTavilyApiKey') ? $('hubbotTavilyApiKey').value : '',
  clearTavilyApiKey: Boolean($('hubbotTavilyApiKeyClear') && $('hubbotTavilyApiKeyClear').checked),
 };
}
function buildHubBotWebSearchPayload(values) {
 const v = hubBotPlainObject(values) || collectHubBotWebSearchFormValues();
 const payload = { web_search_provider: hubBotWebSearchProvider(v.provider) };
 const firecrawlKey = text(v.firecrawlApiKey).trim();
 if (firecrawlKey) payload.firecrawl_api_key = firecrawlKey;
 if (v.clearFirecrawlApiKey === true) payload.clear_firecrawl_api_key = true;
 const tavilyKey = text(v.tavilyApiKey).trim();
 if (tavilyKey) payload.tavily_api_key = tavilyKey;
 if (v.clearTavilyApiKey === true) payload.clear_tavily_api_key = true;
 return payload;
}
