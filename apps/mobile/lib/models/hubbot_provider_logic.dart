import 'hub_models.dart';

/// Pure provider catalog + connection filtering for the HubBot settings UI.
///
/// Kept free of Flutter imports so widget tests and model tests exercise the
/// exact same rules. Mirrors the web dashboard's provider list contract while
/// staying backward compatible with older hubs that never reported per-provider
/// connection state.

/// Provider ids that are never LLM brain options.
const Set<String> kHubBotNonLlmProviderIds = <String>{
  'websearch',
  'web-search',
  'decision',
  'none',
};

/// Vendor CLI subscription ids (device / paste-code login) that only make
/// sense on the primary slot. Frontier and fallback strictly exclude them.
const Set<String> kHubBotCliSubscriptionIds = <String>{
  'chatgpt-sub',
  'claude-sub',
  'grok-sub',
  'gemini-sub',
};

const Map<String, String> _kCliByProvider = <String, String>{
  'chatgpt-sub': 'codex',
  'claude-sub': 'claude',
  'gemini-sub': 'gemini',
  'grok-sub': 'grok',
};

/// Built-in subscription / gateway providers used when the hub advertises no
/// dynamic catalog (older hubs) and as a label fallback for server entries.
const List<HubBotProviderSpec> kHubBotFallbackAuthProviderSpecs =
    <HubBotProviderSpec>[
      HubBotProviderSpec(
        id: 'chatgpt-sub',
        label: 'ChatGPT 구독',
        authType: 'subscription',
        apiStyle: 'cli',
      ),
      HubBotProviderSpec(
        id: 'claude-sub',
        label: 'Claude 구독',
        authType: 'subscription',
        apiStyle: 'cli',
      ),
      HubBotProviderSpec(
        id: 'gemini-sub',
        label: 'Gemini 구독',
        authType: 'subscription',
        apiStyle: 'cli',
      ),
      HubBotProviderSpec(
        id: 'grok-sub',
        label: 'Grok 구독',
        authType: 'subscription',
        apiStyle: 'cli',
      ),
      HubBotProviderSpec(
        id: 'ocx-proxy',
        label: 'OpenCodex (ocx) 로컬 게이트웨이',
        authType: 'subscription',
        apiStyle: 'gateway',
      ),
      HubBotProviderSpec(
        id: 'oauth-bearer',
        label: 'OAuth 토큰 직접 연결',
        authType: 'subscription',
        apiStyle: 'oauth',
      ),
    ];

/// Rich fallback API-key catalog mirroring the broker's `ocx`-inspired list.
const List<HubBotProviderSpec> kHubBotFallbackApiProviderSpecs =
    <HubBotProviderSpec>[
      HubBotProviderSpec(
        id: 'openai',
        label: 'OpenAI',
        authType: 'api_key',
        baseUrl: 'https://api.openai.com/v1',
        defaultModel: 'gpt-5.2',
      ),
      HubBotProviderSpec(
        id: 'anthropic',
        label: 'Anthropic',
        authType: 'api_key',
        baseUrl: 'https://api.anthropic.com/v1',
        defaultModel: 'claude-sonnet-4.6',
      ),
      HubBotProviderSpec(
        id: 'gemini',
        label: 'Gemini',
        authType: 'api_key',
        baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
        defaultModel: 'gemini-2.5-flash',
      ),
      HubBotProviderSpec(
        id: 'zai',
        label: 'Z.AI · GLM Coding Plan',
        authType: 'api_key',
        baseUrl: 'https://api.z.ai/api/coding/paas/v4',
        defaultModel: 'glm-5.3',
      ),
      HubBotProviderSpec(
        id: 'zhipu-bigmodel',
        label: 'Zhipu BigModel',
        authType: 'api_key',
        baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
        defaultModel: 'glm-4.6',
      ),
      HubBotProviderSpec(
        id: 'xai',
        label: 'xAI Grok',
        authType: 'api_key',
        baseUrl: 'https://api.x.ai/v1',
        defaultModel: 'grok-4',
      ),
      HubBotProviderSpec(
        id: 'deepseek',
        label: 'DeepSeek',
        authType: 'api_key',
        baseUrl: 'https://api.deepseek.com/v1',
        defaultModel: 'deepseek-chat',
      ),
      HubBotProviderSpec(
        id: 'moonshot',
        label: 'Moonshot Kimi',
        authType: 'api_key',
        baseUrl: 'https://api.moonshot.cn/v1',
        defaultModel: 'kimi-k2-0905-preview',
      ),
      HubBotProviderSpec(
        id: 'kimi-coding',
        label: 'Kimi Coding Plan',
        authType: 'api_key',
        baseUrl: 'https://api.kimi.com/coding/v1',
        defaultModel: 'kimi-k2-turbo-preview',
      ),
      HubBotProviderSpec(
        id: 'qwen-cloud',
        label: 'Qwen Cloud',
        authType: 'api_key',
        baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        defaultModel: 'qwen3-coder-plus',
      ),
      HubBotProviderSpec(
        id: 'minimax',
        label: 'MiniMax',
        authType: 'api_key',
        baseUrl: 'https://api.minimax.io/v1',
        defaultModel: 'MiniMax-M2',
      ),
      HubBotProviderSpec(
        id: 'groq',
        label: 'Groq',
        authType: 'api_key',
        baseUrl: 'https://api.groq.com/openai/v1',
        defaultModel: 'llama-3.3-70b-versatile',
      ),
      HubBotProviderSpec(
        id: 'cerebras',
        label: 'Cerebras',
        authType: 'api_key',
        baseUrl: 'https://api.cerebras.ai/v1',
        defaultModel: 'llama-3.3-70b',
      ),
      HubBotProviderSpec(
        id: 'openrouter',
        label: 'OpenRouter',
        authType: 'api_key',
        baseUrl: 'https://openrouter.ai/api/v1',
        defaultModel: 'openai/gpt-4.1-mini',
      ),
      HubBotProviderSpec(
        id: 'opencode',
        label: 'OpenCode Zen (무료)',
        authType: 'api_key',
        baseUrl: 'https://opencode.ai/zen/v1',
        defaultModel: 'deepseek-v4.1-flash-free',
      ),
      HubBotProviderSpec(
        id: 'ollama',
        label: 'Ollama (로컬)',
        authType: 'api_key',
        baseUrl: 'http://127.0.0.1:11434/v1',
        defaultModel: 'llama3.1',
        requiresBaseUrl: true,
      ),
      HubBotProviderSpec(
        id: 'anthropic-compat',
        label: 'Anthropic 호환 (Custom)',
        authType: 'api_key',
        baseUrl: 'https://api.anthropic.com/v1',
        defaultModel: 'claude-sonnet-4.6',
        requiresBaseUrl: true,
      ),
      HubBotProviderSpec(
        id: 'openai-compat',
        label: 'Custom OpenAI 호환',
        authType: 'api_key',
        baseUrl: '',
        defaultModel: '',
        requiresBaseUrl: true,
      ),
    ];

/// Finds a fallback catalog entry by id (including known aliases).
HubBotProviderSpec? hubBotFallbackProvider(String id) {
  final key = hubBotProviderDisplayKey(id);
  if (key.isEmpty) return null;
  for (final spec in <HubBotProviderSpec>[
    ...kHubBotFallbackAuthProviderSpecs,
    ...kHubBotFallbackApiProviderSpecs,
  ]) {
    if (hubBotProviderDisplayKey(spec.id) == key) return spec;
  }
  return null;
}

/// Normalized key used ONLY for display / icon / filtering and dedupe.
/// Saving an unchanged stored provider keeps its original wire string.
String hubBotProviderDisplayKey(String id) {
  final trimmed = id.trim().toLowerCase();
  if (trimmed == 'google') return 'gemini';
  if (trimmed == 'custom-openai') return 'openai-compat';
  return trimmed;
}

/// Maps a UI-only provider id onto the wire id used by `PUT /hubbot/config`.
/// `oauth-direct` is a UI affordance for direct OAuth bearer credentials; the
/// broker stores it as `oauth-bearer`. Stored `oauth-bearer` is NEVER rewritten
/// into `ocx-proxy` here.
String hubBotWireProviderId(String id) {
  final trimmed = id.trim();
  if (trimmed.toLowerCase() == 'oauth-direct') return 'oauth-bearer';
  if (trimmed.toLowerCase() == 'custom-openai') return 'openai-compat';
  return trimmed;
}

/// `true` for vendor CLI subscriptions and any subscription flagged `cli`.
bool hubBotIsCliSubscriptionProvider(HubBotProviderSpec spec) {
  final id = spec.id.trim().toLowerCase();
  if (kHubBotCliSubscriptionIds.contains(id)) return true;
  return spec.authType.trim().toLowerCase() == 'subscription' &&
      spec.apiStyle.trim().toLowerCase() == 'cli';
}

bool _isExcludedLlm(HubBotProviderSpec spec) {
  final id = spec.id.trim().toLowerCase();
  if (kHubBotNonLlmProviderIds.contains(id)) return true;
  final key = hubBotProviderDisplayKey(spec.id);
  return kHubBotNonLlmProviderIds.contains(key);
}

String? _cliIdFor(String providerKey) {
  if (_kCliByProvider.containsKey(providerKey)) {
    return _kCliByProvider[providerKey];
  }
  for (final entry in _kCliByProvider.entries) {
    if (hubBotProviderDisplayKey(entry.key) == providerKey) return entry.value;
  }
  return null;
}

/// Legacy-hub local connection heuristic (Guardrail 10).
///
/// Older hubs omit `connected` / `connection_status` on every provider entry.
/// Rather than hiding the whole catalog, derive a best-effort availability
/// signal from the active provider, an authorized auth flow, detected CLI
/// logins, and API providers (which older hubs could never report). A
/// subscription with no reported CLI status stays available because its own
/// login flow is what makes it usable.
bool hubBotLegacyProviderAvailable(HubBotConfig cfg, HubBotProviderSpec spec) {
  final key = hubBotProviderDisplayKey(spec.id);
  if (key.isEmpty || kHubBotNonLlmProviderIds.contains(key)) return false;
  final active = hubBotProviderDisplayKey(cfg.provider);
  if (active.isNotEmpty && active != 'none' && active == key) return true;
  final flow = cfg.authFlow;
  if (flow != null &&
      flow.authorized &&
      hubBotProviderDisplayKey(flow.provider) == key) {
    return true;
  }
  if (key == 'ocx-proxy' || key == 'oauth-bearer') return true;
  final cliId = _cliIdFor(key);
  if (cliId != null) {
    var reported = false;
    for (final cli in cfg.cliStatus) {
      final id = cli.id.trim().toLowerCase();
      if (id != cliId && id != spec.id.trim().toLowerCase()) continue;
      reported = true;
      if (cli.authenticated) return true;
    }
    // Legacy hubs that report no CLI status for this subscription still offer
    // the provider: the app itself can start its device / paste-code login,
    // so hiding it would leave an older hub with no primary option.
    return !reported;
  }
  // API-key providers were not connection-reported by legacy hubs; keep them
  // available so users can still pick and configure them.
  final auth = spec.authType.trim().toLowerCase();
  return auth == 'api_key' || auth.isEmpty;
}

/// Returns the connected LLM providers offered in a model slot dropdown.
///
/// [forSlot] is `primary`, `frontier`, or `fallback`.
/// - Excludes non-LLM ids (`websearch`, `web-search`, `decision`, `none`).
/// - When ALL entries in `cfg.providers` have `connectionReported == false`
///   (older hub) or no catalog is advertised, falls back to the local
///   connection heuristic instead of hiding every provider.
/// - Otherwise requires `connected == true`.
/// - `frontier` and `fallback` strictly exclude CLI-only subscriptions.
/// - [includeProviderId] (the stored/unknown provider) is always preserved in
///   the returned list, and `google` is mapped to the `gemini` display/filter
///   key while keeping the stored id string intact.
List<HubBotProviderSpec> hubBotConnectedLlmProviders(
  HubBotConfig cfg, {
  required String forSlot,
  String? includeProviderId,
}) {
  final slot = forSlot.trim().toLowerCase();
  final strictSlot = slot == 'frontier' || slot == 'fallback';
  final advertised = cfg.providers;
  final legacy =
      advertised.isEmpty ||
      advertised.every((spec) => !spec.connectionReported);
  final source = advertised.isEmpty
      ? <HubBotProviderSpec>[
          ...kHubBotFallbackAuthProviderSpecs,
          ...kHubBotFallbackApiProviderSpecs,
        ]
      : advertised;

  final out = <HubBotProviderSpec>[];
  final seenKeys = <String>{};
  for (final spec in source) {
    if (spec.id.trim().isEmpty) continue;
    if (_isExcludedLlm(spec)) continue;
    if (strictSlot && hubBotIsCliSubscriptionProvider(spec)) continue;
    final connected = legacy
        ? hubBotLegacyProviderAvailable(cfg, spec)
        : (spec.connected || spec.connectionStatus == 'connected');
    if (!connected) continue;
    final key = hubBotProviderDisplayKey(spec.id);
    if (!seenKeys.add(key)) continue;
    out.add(spec);
  }

  final include = includeProviderId?.trim() ?? '';
  if (include.isNotEmpty && !_isExcludedLlm(HubBotProviderSpec(id: include))) {
    final includeKey = hubBotProviderDisplayKey(include);
    final existingIdx = out.indexWhere((spec) => spec.id.trim() == include);
    if (existingIdx >= 0) {
      // Already offered with the exact stored id.
    } else {
      final aliasIdx = out.indexWhere(
        (spec) => hubBotProviderDisplayKey(spec.id) == includeKey,
      );
      final fallback = hubBotFallbackProvider(include);
      final sourceSpec = advertised.firstWhere(
        (spec) => spec.id.trim() == include,
        orElse: () => HubBotProviderSpec(
          id: include,
          label: fallback?.label ?? include,
          authType: fallback?.authType ?? '',
          defaultModel: fallback?.defaultModel ?? '',
          baseUrl: fallback?.baseUrl ?? '',
          defaultBaseUrl: fallback?.defaultBaseUrl ?? '',
          savedModel: fallback?.savedModel ?? '',
          savedBaseUrl: fallback?.savedBaseUrl ?? '',
          apiStyle: fallback?.apiStyle ?? '',
          requiresBaseUrl: fallback?.requiresBaseUrl ?? false,
          connected: true,
          connectionStatus: 'connected',
        ),
      );
      if (aliasIdx >= 0) {
        // Preserve the stored id string while keeping the server's label and
        // catalog fields; `google` renders/filters as `gemini` everywhere else.
        final alias = out[aliasIdx];
        out[aliasIdx] = HubBotProviderSpec(
          id: include,
          label: alias.label.trim().isNotEmpty ? alias.label : include,
          authType: alias.authType,
          defaultModel: alias.defaultModel,
          baseUrl: alias.baseUrl,
          defaultBaseUrl: alias.defaultBaseUrl,
          savedModel: alias.savedModel,
          savedBaseUrl: alias.savedBaseUrl,
          apiStyle: alias.apiStyle,
          requiresBaseUrl: alias.requiresBaseUrl,
          connected: true,
          connectionStatus: 'connected',
          connectionHint: alias.connectionHint,
          connectionReported: true,
        );
      } else {
        out.add(sourceSpec);
      }
    }
  }
  return List<HubBotProviderSpec>.unmodifiable(out);
}
