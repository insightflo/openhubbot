import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';

/// Opens the built-in HubBot AI-brain settings as a modal bottom sheet.
Future<void> showHubBotSettingsSheet(
  BuildContext context,
  HubController controller,
) async {
  try {
    await controller.refreshHubBotConfig();
  } catch (_) {}
  if (!context.mounted) return;
  await showAppModalBottomSheet<void>(
    context: context,
    builder: (_) => HubBotSettingsSheet(controller: controller),
  );
}

/// Unified single-scroll HubBot settings: 주 모델 (provider, model,
/// reasoning effort), ordered 백업 모델, 제공자 split into 연결됨 / 연결 안 됨
/// with inline login / credential panels, and a collapsible 운영 옵션 card.
///
/// Renders cleanly at `360x640` with `1.3x` text scaling and owns (and always
/// cancels) its auth polling [Timer] plus all text controllers in [dispose].
class HubBotSettingsSheet extends StatefulWidget {
  const HubBotSettingsSheet({super.key, required this.controller});

  final HubController controller;

  @override
  State<HubBotSettingsSheet> createState() => _HubBotSettingsSheetState();
}

/// Built-in subscription / gateway providers used when the hub advertises no
/// dynamic catalog (older hubs) and as a label fallback for server entries.
const _kFallbackAuthProviders = <({String id, String label})>[
  (id: 'chatgpt-sub', label: 'ChatGPT 구독'),
  (id: 'claude-sub', label: 'Claude 구독'),
  (id: 'gemini-sub', label: 'Gemini 구독'),
  (id: 'grok-sub', label: 'Grok 구독'),
  (id: 'ocx-proxy', label: 'OpenCodex (ocx) 로컬 게이트웨이'),
  (id: 'oauth-bearer', label: 'OAuth 토큰 직접 연결'),
];

/// Rich fallback API-key catalog mirroring the broker's `ocx`-inspired list.
/// Used only when the hub does not advertise its own `providers` array.
const _kFallbackApiProviders = <HubBotProviderSpec>[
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

const _kOcxProxyDefaultBaseUrl = 'http://127.0.0.1:8080/v1';
const _kOcxProxyDefaultModel = 'glm-zcode/glm-5.3';

/// OpenCode Zen free-tier provider id and the signup / sign-in surface the
/// guidance card links out to. Free defaults: LLM `deepseek-v4.1-flash-free`,
/// decision `jev-1.13-free` (both work without an API key).
const _kOpenCodeProviderId = 'opencode';
const _kOpenCodeAuthUrl = 'https://opencode.ai/auth';

/// Timezone preset chips under the user timezone field. `자동` maps to an
/// empty (auto) value; every other entry is used verbatim as the IANA name.
const List<String> _kTimezonePresets = <String>[
  '자동',
  'Asia/Seoul',
  'Asia/Tokyo',
  'America/New_York',
  'America/Los_Angeles',
  'Europe/London',
  'UTC',
];

String _normalizeProviderId(String id) {
  final trimmed = id.trim();
  // `custom-openai` is an alias for the dedicated `openai-compat` provider;
  // it no longer collapses into Ollama.
  return trimmed.toLowerCase() == 'custom-openai' ? 'openai-compat' : trimmed;
}

/// Backup model provider presets offered by the inline backup editor
/// (`fallback_models[i].provider`), mirroring the web dashboard chips.
/// OpenCode is the free default with a keyless preset, `custom` means a
/// hand-entered OpenAI compatible endpoint.
typedef _HubBotFallbackProvider = ({
  String id,
  String labelKo,
  String labelEn,
  String model,
  String baseUrl,
  bool needsKey,
});

const List<_HubBotFallbackProvider> _kFallbackProviders = <
  _HubBotFallbackProvider
>[
  (
    id: 'opencode',
    labelKo: 'OpenCode (무료)',
    labelEn: 'OpenCode (free)',
    model: 'deepseek-v4.1-flash-free',
    baseUrl: 'https://opencode.ai/zen/v1',
    needsKey: false,
  ),
  (
    id: 'anthropic',
    labelKo: 'Anthropic',
    labelEn: 'Anthropic',
    model: 'claude-sonnet-4-5',
    baseUrl: 'https://api.anthropic.com',
    needsKey: true,
  ),
  (
    id: 'openai',
    labelKo: 'OpenAI',
    labelEn: 'OpenAI',
    model: 'gpt-4o-mini',
    baseUrl: 'https://api.openai.com/v1',
    needsKey: true,
  ),
  (
    id: 'google',
    labelKo: 'Google',
    labelEn: 'Google',
    model: 'gemini-2.5-flash',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
    needsKey: true,
  ),
  (
    id: 'custom',
    labelKo: '직접 입력',
    labelEn: 'Custom',
    model: '',
    baseUrl: '',
    needsKey: true,
  ),
];

HubBotProviderSpec? _fallbackApiProvider(String id) {
  for (final spec in _kFallbackApiProviders) {
    if (spec.id == id) return spec;
  }
  return null;
}

class _HubBotSettingsSheetState extends State<HubBotSettingsSheet> {
  static const _pollInterval = Duration(seconds: 2);

  late final TextEditingController _baseUrlCtrl;
  late final TextEditingController _modelCtrl;
  late final TextEditingController _apiKeyCtrl;
  late final TextEditingController _oauthTokenCtrl;
  late final TextEditingController _oauthRefreshUrlCtrl;
  late final TextEditingController _gatewayTokenCtrl;
  late final TextEditingController _systemPromptCtrl;
  late final TextEditingController _codeCtrl;
  late final TextEditingController _stallThresholdCtrl;
  late final TextEditingController _userTimezoneCtrl;
  late final TextEditingController _decisionModelCtrl;
  late final TextEditingController _decisionBaseUrlCtrl;
  late final TextEditingController _decisionApiKeyCtrl;
  late final TextEditingController _fallbackModelCtrl;
  late final TextEditingController _fallbackBaseUrlCtrl;
  late final TextEditingController _fallbackApiKeyCtrl;
  late final TextEditingController _frontierModelCtrl;
  late final TextEditingController _frontierBaseUrlCtrl;
  late final TextEditingController _frontierApiKeyCtrl;
  late final TextEditingController _firecrawlApiKeyCtrl;
  late final TextEditingController _tavilyApiKeyCtrl;
  late final TextEditingController _telegramTokenCtrl;
  late final TextEditingController _telegramChatIdsCtrl;

  /// Telegram integration card state. `_telegramSupported` is false until
  /// `GET /hubbot/telegram/config` answers (null on older hubs keeps the
  /// 운영 옵션 card unchanged, matching the guidelines-card contract).
  bool _telegramSupported = false;
  bool _telegramEnabled = false;
  bool _telegramSaving = false;
  bool _telegramTesting = false;
  String _telegramTokenHint = '';
  String _telegramLastSeenChatId = '';
  String _telegramBotUsername = '';
  String? _telegramFeedback;
  bool _telegramFeedbackIsError = false;

  /// 주 모델 provider id: any subscription / gateway or API-key provider.
  String _primaryProvider = 'openai';
  bool _confirmBeforeAction = true;
  bool _autoWelcome = true;
  bool _proactiveWatchdog = true;

  /// 3-stage decision model mode: `off` | `shadow` | `on`.
  String _decisionMode = 'off';

  /// Reasoning effort for the main model (`reasoning_effort`): one of
  /// [kHubBotReasoningLevels]. Chips render only the levels the current
  /// provider + model supports; unsupported picks snap to `auto` on save.
  String _reasoningEffort = 'auto';
  String _decisionProvider = 'none';

  /// Ordered backup model chain (`fallback_models`) edited in the 백업 모델
  /// card; reset from the hub config on every sync.
  List<HubBotFallbackEntry> _fallbackEntries = const <HubBotFallbackEntry>[];

  /// Inline backup editor target: `null` closed, `-1` adding a new entry,
  /// otherwise the index being edited.
  int? _fallbackEditorIndex;

  /// Provider picked in the inline backup editor.
  String _fallbackEditorProvider = _kOpenCodeProviderId;

  /// Set when the user asks to wipe the edited entry's stored key.
  bool _fallbackEditorClearKey = false;

  /// Optional 심화 모델 (frontier) provider id; `none` disables the slot.
  String _frontierProvider = 'none';

  /// Frontier reasoning effort: `low` | `medium` | `high` (default `high`).
  String _frontierReasoningEffort = 'high';

  /// Set when the user asks to wipe the saved frontier API key.
  bool _frontierClearKey = false;

  /// Default web search provider: `firecrawl` (default) | `tavily`.
  String _webSearchProvider = 'firecrawl';

  /// Set when the user asks to wipe the saved Firecrawl / Tavily API key.
  bool _clearFirecrawlKey = false;
  bool _clearTavilyKey = false;

  /// `true` once the user touched the 주 모델 provider or its credentials, so
  /// saving re-sends the primary provider block. Untouched saves only update
  /// the operational fields, exactly like the old 운영 옵션 tab did.
  bool _primaryDirty = false;

  /// Provider whose login / credential panel is open in the 제공자 card.
  String? _expandedProvider;

  /// The 운영 옵션 card starts collapsed so the sheet stays scannable.
  bool _optionsExpanded = false;

  /// Anchors used to scroll the open provider panel and the backup editor
  /// fully into view the moment they open.
  final GlobalKey _providerPanelKey = GlobalKey(
    debugLabel: 'hubbot-provider-panel',
  );
  final GlobalKey _fallbackEditorKey = GlobalKey(
    debugLabel: 'hubbot-fallback-editor',
  );

  double _decisionConfidenceThreshold = 0.70;
  List<HubBotDecisionProviderInfo> _decisionProviders =
      kFallbackHubBotDecisionProviders;
  HubBotDecisionStats _decisionStats = const HubBotDecisionStats.empty();
  HubBotLocalDecisionStatus _localStatus =
      const HubBotLocalDecisionStatus.unavailable();

  /// Provider id the current [_localStatus] probe belongs to (`local-ollaya` or
  /// `local-ollama`); guards against rendering a stale runtime card.
  String _localStatusProvider = 'local-ollama';

  /// Providers already probed in this sheet session; prevents a rebuild loop
  /// when an older hub answers `unavailable`.
  final Set<String> _localStatusTried = <String>{};

  bool _saving = false;
  bool _testing = false;
  bool _resetting = false;
  bool _startingAuth = false;
  bool _polling = false;
  bool _testingDecision = false;
  bool _loadingLocal = false;
  bool _installingLocal = false;
  String _installingModelId = '';

  /// Set when the user types into any text field so background config
  /// refreshes never overwrite their in-progress input.
  bool _userEditedFields = false;

  String? _feedback;
  bool _feedbackIsError = false;

  Timer? _pollTimer;
  HubBotAuthFlow? _flow;
  String _authProvider = 'chatgpt-sub';

  List<HubBotProviderSpec> _providers = const [];
  List<HubBotCliStatus> _cliStatus = const [];

  HubController get _controller => widget.controller;

  bool get _busy =>
      _saving || _testing || _resetting || _startingAuth || _polling;

  /// Timezone preset chip that matches the current field value (trimmed).
  ///
  /// An empty field matches `자동`; any other exact IANA match highlights that
  /// chip. Free-form values (e.g. `Europe/Paris`) highlight nothing, and
  /// [_kTimezonePresets] stays the single source of truth for both the getter
  /// and the chip row.
  String get _selectedTimezonePreset {
    final value = _userTimezoneCtrl.text.trim();
    for (final preset in _kTimezonePresets) {
      if (preset == '자동') {
        if (value.isEmpty) return preset;
        continue;
      }
      if (value == preset) return preset;
    }
    return '';
  }

  @override
  void initState() {
    super.initState();
    _baseUrlCtrl = TextEditingController();
    _modelCtrl = TextEditingController();
    _apiKeyCtrl = TextEditingController();
    _oauthTokenCtrl = TextEditingController();
    _oauthRefreshUrlCtrl = TextEditingController();
    _gatewayTokenCtrl = TextEditingController();
    _systemPromptCtrl = TextEditingController();
    _codeCtrl = TextEditingController();
    _stallThresholdCtrl = TextEditingController();
    _userTimezoneCtrl = TextEditingController();
    _decisionModelCtrl = TextEditingController();
    _decisionBaseUrlCtrl = TextEditingController();
    _decisionApiKeyCtrl = TextEditingController();
    _fallbackModelCtrl = TextEditingController();
    _fallbackBaseUrlCtrl = TextEditingController();
    _fallbackApiKeyCtrl = TextEditingController();
    _frontierModelCtrl = TextEditingController();
    _frontierBaseUrlCtrl = TextEditingController();
    _frontierApiKeyCtrl = TextEditingController();
    _firecrawlApiKeyCtrl = TextEditingController();
    _tavilyApiKeyCtrl = TextEditingController();
    _telegramTokenCtrl = TextEditingController();
    _telegramChatIdsCtrl = TextEditingController();
    _applyConfig(_controller.hubBotConfig);
    _flow = _controller.hubBotAuthFlow;
    // A login that is still waiting reopens inside its provider panel.
    if (_flow?.isPending == true) _expandedProvider = _flowProviderId;
    unawaited(_refreshConfig());
    unawaited(_loadTelegramConfig());
    unawaited(_loadSkills());
    _scheduleLocalStatusLoad(_decisionProvider);
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _pollTimer = null;
    _baseUrlCtrl.dispose();
    _modelCtrl.dispose();
    _apiKeyCtrl.dispose();
    _oauthTokenCtrl.dispose();
    _oauthRefreshUrlCtrl.dispose();
    _gatewayTokenCtrl.dispose();
    _systemPromptCtrl.dispose();
    _codeCtrl.dispose();
    _stallThresholdCtrl.dispose();
    _userTimezoneCtrl.dispose();
    _decisionModelCtrl.dispose();
    _decisionBaseUrlCtrl.dispose();
    _decisionApiKeyCtrl.dispose();
    _fallbackModelCtrl.dispose();
    _fallbackBaseUrlCtrl.dispose();
    _fallbackApiKeyCtrl.dispose();
    _frontierModelCtrl.dispose();
    _frontierBaseUrlCtrl.dispose();
    _frontierApiKeyCtrl.dispose();
    _firecrawlApiKeyCtrl.dispose();
    _tavilyApiKeyCtrl.dispose();
    _telegramTokenCtrl.dispose();
    _telegramChatIdsCtrl.dispose();
    super.dispose();
  }

  /// API-key providers for the current render pass.
  ///
  /// The server catalog wins whenever it advertises at least one API-key
  /// provider; otherwise the rich built-in fallback catalog is used so older
  /// hubs still expose the full OpenCodex-style provider list.
  List<HubBotProviderSpec> get _apiProviderOptions {
    final fromServer = <String, HubBotProviderSpec>{};
    for (final raw in _providers) {
      final id = _normalizeProviderId(raw.id);
      if (id.isEmpty || raw.authType != 'api_key') continue;
      final fallback = _fallbackApiProvider(id);
      // Keyed by id so legacy aliases that normalize to the same provider (for
      // example `openai-compat` + `ollama`) can never duplicate a menu value.
      fromServer[id] = HubBotProviderSpec(
        id: id,
        label: raw.label.trim().isNotEmpty
            ? raw.label.trim()
            : (fallback?.label ?? id),
        authType: 'api_key',
        baseUrl: raw.baseUrl.trim().isNotEmpty
            ? raw.baseUrl.trim()
            : (fallback?.baseUrl ?? ''),
        defaultModel: raw.defaultModel.trim().isNotEmpty
            ? raw.defaultModel.trim()
            : (fallback?.defaultModel ?? ''),
        requiresBaseUrl:
            raw.requiresBaseUrl || (fallback?.requiresBaseUrl ?? false),
      );
    }
    if (fromServer.isNotEmpty) {
      return List<HubBotProviderSpec>.unmodifiable(fromServer.values);
    }
    return _kFallbackApiProviders;
  }

  /// Subscription / OAuth / local-gateway providers for the current pass.
  List<({String id, String label})> get _authProviderOptions {
    final options = <String, String>{
      for (final provider in _kFallbackAuthProviders)
        provider.id: provider.label,
    };
    for (final raw in _providers) {
      final id = _normalizeProviderId(raw.id);
      if (id.isEmpty || raw.authType == 'api_key') continue;
      if (raw.authType.trim().isEmpty && _fallbackApiProvider(id) != null) {
        continue;
      }
      final label = raw.label.trim();
      options[id] = label.isNotEmpty ? label : (options[id] ?? id);
    }
    return [
      for (final entry in options.entries)
        (id: entry.key, label: entry.value),
    ];
  }

  HubBotProviderSpec _apiProviderSpec(String id) {
    for (final spec in _apiProviderOptions) {
      if (spec.id == id) return spec;
    }
    return _fallbackApiProvider(id) ?? HubBotProviderSpec(id: id);
  }

  /// Every provider the 주 모델 dropdown and the 제공자 card offer:
  /// subscription / gateway providers first, then API-key providers, keyed
  /// by id so a provider can never appear twice.
  List<({String id, String label})> get _primaryProviderOptions {
    final out = <String, ({String id, String label})>{
      for (final provider in _authProviderOptions) provider.id: provider,
    };
    for (final spec in _apiProviderOptions) {
      out.putIfAbsent(spec.id, () => (id: spec.id, label: spec.displayLabel));
    }
    return out.values.toList(growable: false);
  }

  bool _isApiKeyProvider(String id) =>
      _apiProviderOptions.any((spec) => spec.id == id);

  /// Vendor CLI subscriptions (ChatGPT, Claude, Gemini, Grok, ...) that log
  /// in through a device / paste-code flow instead of inline credentials.
  bool _isCliSubscription(String id) =>
      id != 'ocx-proxy' && id != 'oauth-bearer' && !_isApiKeyProvider(id);

  /// Keeps [_primaryProvider] inside the exactly-rendered dropdown items so
  /// [DropdownButtonFormField] never asserts on a missing value.
  String _safePrimaryProvider(List<({String id, String label})> options) {
    if (options.isEmpty) return 'openai';
    if (options.any((option) => option.id == _primaryProvider)) {
      return _primaryProvider;
    }
    return options.first.id;
  }

  /// Default model the hub advertises for [id] (empty when unknown).
  String _serverDefaultModel(String id) {
    for (final spec in _providers) {
      if (_normalizeProviderId(spec.id) == id) return spec.defaultModel.trim();
    }
    return '';
  }

  /// Subscription provider id to the detected CLI id (`subscription_clis`).
  static const Map<String, String> _kCliByProvider = <String, String>{
    'chatgpt-sub': 'codex',
    'claude-sub': 'claude',
    'gemini-sub': 'gemini',
    'grok-sub': 'grok',
  };

  /// Connection status of one provider: `connected` | `installed` |
  /// `disconnected` plus a masked hint. Hubs that report
  /// `connection_status` win; older hubs are derived locally from an
  /// authorized login flow, the saved primary provider, detected CLIs and
  /// the saved backup chain. Never returns a raw secret.
  ({String status, String hint}) _connectionOf(String id, AppStrings s) {
    for (final spec in _providers) {
      if (_normalizeProviderId(spec.id) == id && spec.connectionReported) {
        return (status: spec.connectionStatus, hint: spec.connectionHint);
      }
    }
    final cfg = _controller.hubBotConfig;
    final flow = _flow;
    if (flow != null &&
        flow.authorized &&
        _normalizeProviderId(flow.provider) == id) {
      return (status: 'connected', hint: s.t('로그인됨', 'Signed in'));
    }
    if (cfg.isAutonomous && _normalizeProviderId(cfg.provider) == id) {
      final apiHint = cfg.apiKeyHint.trim();
      final tokenHint = cfg.oauthTokenHint.trim();
      return (
        status: 'connected',
        hint: apiHint.isNotEmpty
            ? apiHint
            : (tokenHint.isNotEmpty ? tokenHint : s.t('주 모델', 'Primary')),
      );
    }
    final cliId = _kCliByProvider[id];
    if (cliId != null) {
      for (final cli in _cliStatus) {
        if (cli.id != cliId && cli.id != id) continue;
        if (cli.authenticated) {
          return (status: 'connected', hint: s.t('CLI 로그인됨', 'CLI signed in'));
        }
        if (cli.installed) {
          return (
            status: 'installed',
            hint: s.t('CLI 설치됨 · 로그인 필요', 'CLI installed · sign-in needed'),
          );
        }
      }
    }
    for (final entry in cfg.fallbackModels) {
      if (entry.provider.trim() != id || !entry.keySaved) continue;
      final hint = entry.apiKeyHint.trim();
      return (
        status: 'connected',
        hint: hint.isNotEmpty ? hint : s.t('백업 키 저장됨', 'Backup key saved'),
      );
    }
    return (status: 'disconnected', hint: '');
  }

  /// Provider row that hosts the auth flow card: the flow's own provider when
  /// it is listed, otherwise the provider whose login was started last.
  String get _flowProviderId {
    final id = _normalizeProviderId(_flow?.provider ?? '');
    if (id.isNotEmpty && _primaryProviderOptions.any((o) => o.id == id)) {
      return id;
    }
    return _authProvider;
  }

  /// Switches the 주 모델 provider and pre-fills that provider's default
  /// model (plus base URL for API-key and gateway providers). Nothing is
  /// persisted until 저장; [_primaryDirty] makes the save re-send the block.
  void _selectPrimaryProvider(String id) {
    if (!_primaryProviderOptions.any((option) => option.id == id)) return;
    setState(() {
      final changed = _primaryProvider != id;
      _primaryProvider = id;
      _primaryDirty = true;
      _userEditedFields = true;
      if (!changed) return;
      // A panel opened for another provider would now edit the wrong
      // credentials, so it closes; 연결하기 reopens the right one.
      if (_expandedProvider != null && _expandedProvider != id) {
        _expandedProvider = null;
      }
      if (_isApiKeyProvider(id)) {
        final spec = _apiProviderSpec(id);
        _baseUrlCtrl.text = spec.baseUrl;
        _modelCtrl.text = spec.defaultModel;
      } else if (id == 'ocx-proxy') {
        _applyOcxProxyDefaults(force: true);
      } else if (id != 'oauth-bearer') {
        _baseUrlCtrl.clear();
        _modelCtrl.text = _serverDefaultModel(id);
      }
    });
  }

  /// Opens (or closes) a provider's login / credential panel right under its
  /// row and scrolls it into view. Picking another provider also makes it
  /// the 주 모델 candidate, and a CLI subscription that is not connected yet
  /// starts its login flow at once, so the device / paste code appears in
  /// the visible panel instead of somewhere below the fold.
  void _onProviderRowTap(String id) {
    if (_expandedProvider == id) {
      setState(() => _expandedProvider = null);
      return;
    }
    if (id != _primaryProvider) _selectPrimaryProvider(id);
    setState(() => _expandedProvider = id);
    _revealAfterFrame(_providerPanelKey);
    final s = AppStrings.of(context, _controller);
    final flowRunning = _flow?.isPending == true && _flowProviderId == id;
    if (_isCliSubscription(id) &&
        !flowRunning &&
        !_busy &&
        _connectionOf(id, s).status != 'connected') {
      unawaited(_startAuth(id));
    }
  }

  /// Typing into any 주 모델 credential field protects the input from
  /// background refreshes and re-sends the primary block on save.
  void _markPrimaryEdited() {
    _userEditedFields = true;
    _primaryDirty = true;
  }

  /// Scrolls [key]'s widget to the top of the sheet viewport after the next
  /// frame. Instant (no animation), so nothing exceeds the 150ms budget.
  void _revealAfterFrame(GlobalKey key) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final target = key.currentContext;
      if (!mounted || target == null) return;
      Scrollable.ensureVisible(target);
    });
  }

  void _applyOcxProxyDefaults({bool force = false}) {
    if (force || _baseUrlCtrl.text.trim().isEmpty) {
      _baseUrlCtrl.text = _kOcxProxyDefaultBaseUrl;
    }
    if (force || _modelCtrl.text.trim().isEmpty) {
      _modelCtrl.text = _kOcxProxyDefaultModel;
    }
  }

  /// The hub still runs the keyless Stage 1 brain: no provider, model or base
  /// URL has been saved yet, so the OpenCode free-start guide is relevant.
  bool get _llmUnconfigured {
    final cfg = _controller.hubBotConfig;
    return !cfg.configured && cfg.provider.trim().isEmpty;
  }

  /// The fast decision model is off or no provider is picked yet.
  bool get _decisionUnconfigured =>
      _decisionMode == 'off' ||
      _decisionProvider.trim().isEmpty ||
      _decisionProvider == 'none';

  /// OpenCode guidance shows in the 주 모델 card (or the OpenCode provider
  /// panel) while OpenCode is selected or the LLM / decision model is not
  /// configured yet.
  bool get _showOpenCodeGuide =>
      _primaryProvider == _kOpenCodeProviderId ||
      _decisionProvider == _kOpenCodeProviderId ||
      _llmUnconfigured ||
      _decisionUnconfigured;

  /// Compact OpenCode row shown inside the decision card (운영 옵션).
  bool get _showOpenCodeDecisionGuide =>
      _decisionProvider == _kOpenCodeProviderId || _decisionUnconfigured;

  /// One-click apply for the OpenCode free defaults: selects the provider
  /// (when the catalog offers it) and fills the LLM
  /// `deepseek-v4.1-flash-free` and / or decision `jev-1.13-free` fields.
  /// The 주 모델 guide applies both and opens the OpenCode panel in view; the
  /// decision card row only fills the decision model. Saving is still
  /// explicit via the footer 저장 button.
  void _applyOpenCodeDefaults({bool llm = true, bool decision = true}) {
    final s = AppStrings.of(context, _controller);
    final llmApplied =
        llm && _apiProviderOptions.any((spec) => spec.id == _kOpenCodeProviderId);
    setState(() {
      if (llmApplied) {
        _primaryProvider = _kOpenCodeProviderId;
        _primaryDirty = true;
        _userEditedFields = true;
        _expandedProvider = _kOpenCodeProviderId;
        final spec = _apiProviderSpec(_kOpenCodeProviderId);
        _baseUrlCtrl.text = spec.baseUrl;
        _modelCtrl.text = spec.defaultModel;
      }
      if (decision &&
          _decisionProviderOptions
          .any((spec) => spec.id == _kOpenCodeProviderId)) {
        _decisionProvider = _kOpenCodeProviderId;
        final spec = _decisionProviderSpec(_kOpenCodeProviderId);
        _decisionModelCtrl.text = spec.defaultModel;
        _decisionBaseUrlCtrl.text = spec.defaultBaseUrl;
      }
    });
    if (llmApplied) _revealAfterFrame(_providerPanelKey);
    _setFeedback(
      s.t(
        'OpenCode 무료 기본값을 채웠습니다. 확인 후 저장해 주세요.',
        'Filled the OpenCode free defaults. Review them and save.',
      ),
    );
  }

  /// Decision-provider catalog for the current render pass (never empty).
  List<HubBotDecisionProviderInfo> get _decisionProviderOptions {
    final out = <String, HubBotDecisionProviderInfo>{};
    for (final spec in _decisionProviders) {
      final id = spec.id.trim();
      if (id.isEmpty || id == 'none') continue;
      out[id] = spec;
    }
    if (out.isEmpty) {
      for (final spec in kFallbackHubBotDecisionProviders) {
        out[spec.id] = spec;
      }
    }
    return List<HubBotDecisionProviderInfo>.unmodifiable(out.values);
  }

  /// Keeps the decision provider inside the exactly-rendered dropdown items so
  /// [DropdownButtonFormField] never asserts on a missing value.
  String _safeDecisionProvider(List<HubBotDecisionProviderInfo> options) {
    if (options.isEmpty) return 'jev-openrouter';
    if (options.any((spec) => spec.id == _decisionProvider)) {
      return _decisionProvider;
    }
    return options.first.id;
  }

  HubBotDecisionProviderInfo _decisionProviderSpec(String id) {
    for (final spec in _decisionProviderOptions) {
      if (spec.id == id) return spec;
    }
    return HubBotDecisionProviderInfo(id: id);
  }

  /// Provider id persisted on save: `none` while the mode is off, otherwise the
  /// currently rendered dropdown value.
  String _effectiveDecisionProvider() {
    if (_decisionMode == 'off') return _decisionProvider;
    return _safeDecisionProvider(_decisionProviderOptions);
  }

  void _onDecisionProviderChanged(String value) {
    if (!_decisionProviderOptions.any((spec) => spec.id == value)) return;
    final spec = _decisionProviderSpec(value);
    setState(() {
      _decisionProvider = value;
      _decisionModelCtrl.text = spec.defaultModel;
      _decisionBaseUrlCtrl.text = spec.defaultBaseUrl;
    });
    // Both local System-1 runtimes (`local-ollaya`, `local-ollama`) expose the
    // approval-gated install card, so refresh the probe for whichever was picked.
    if (_isLocalDecisionProvider(value)) {
      _scheduleLocalStatusLoad(value, force: true);
    }
  }

  /// `local-ollaya` and `local-ollama` are the approval-gated System-1 runtimes.
  bool _isLocalDecisionProvider(String id) =>
      id == 'local-ollaya' || id == 'local-ollama';

  String _resolveLocalProvider(String provider) {
    final explicit = provider.trim();
    if (explicit.isNotEmpty) return explicit;
    final selected = _decisionProvider.trim();
    return _isLocalDecisionProvider(selected) ? selected : 'local-ollama';
  }

  /// Defers a provider-scoped local status probe to the next frame so it can be
  /// requested straight from `build` without a `setState()`-during-build.
  void _scheduleLocalStatusLoad(String providerId, {bool force = false}) {
    if (!_isLocalDecisionProvider(providerId)) return;
    if (force) _localStatusTried.remove(providerId);
    if (_localStatusTried.contains(providerId)) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (_localStatusTried.contains(providerId)) return;
      unawaited(_loadLocalStatus(provider: providerId));
    });
  }

  /// Probes the local System-1 runtime; older hubs fail closed to `unavailable`.
  Future<void> _loadLocalStatus({String provider = ''}) async {
    final target = _resolveLocalProvider(provider);
    if (_loadingLocal) return;
    _localStatusTried.add(target);
    setState(() => _loadingLocal = true);
    try {
      final status = await _controller.fetchHubBotLocalDecisionStatus(
        provider: target,
      );
      if (!mounted) return;
      setState(() {
        _localStatus = status;
        _localStatusProvider = target;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _localStatus = HubBotLocalDecisionStatus.unavailable(provider: target);
        _localStatusProvider = target;
      });
    } finally {
      if (mounted) setState(() => _loadingLocal = false);
    }
  }

  Map<String, dynamic> _buildDecisionTestOverride() {
    final override = <String, dynamic>{
      'decision_provider': _effectiveDecisionProvider(),
      'decision_confidence_threshold': _decisionConfidenceThreshold,
    };
    final model = _decisionModelCtrl.text.trim();
    if (model.isNotEmpty) override['decision_model'] = model;
    final baseUrl = _decisionBaseUrlCtrl.text.trim();
    if (baseUrl.isNotEmpty) override['decision_base_url'] = baseUrl;
    final key = _decisionApiKeyCtrl.text.trim();
    if (key.isNotEmpty) override['decision_api_key'] = key;
    return override;
  }

  Future<void> _testDecision() async {
    final s = AppStrings.of(context, _controller);
    setState(() {
      _testingDecision = true;
      _feedback = null;
    });
    try {
      final result = await _controller.testHubBotDecision(
        override: _buildDecisionTestOverride(),
      );
      if (!mounted) return;
      final parts = <String>[
        if (result.provider.trim().isNotEmpty) result.provider.trim(),
        if (result.intent.trim().isNotEmpty) result.intent.trim(),
        if (result.verdict.trim().isNotEmpty) result.verdict.trim(),
        if (result.latencyMs > 0) '${result.latencyMs}ms',
      ];
      final detail = parts.isEmpty ? '' : ' · ${parts.join(' · ')}';
      _setFeedback(
        result.ok
            ? '${result.message.trim().isEmpty ? s.t('디시전 테스트 성공', 'Decision test passed') : result.message}$detail'
            : (result.message.trim().isEmpty
                  ? s.t('디시전 테스트에 실패했습니다.', 'Decision test failed.')
                  : result.message),
        isError: !result.ok,
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _testingDecision = false);
    }
  }

  /// Mandatory explicit approval gate before any local System-1 model install.
  ///
  /// Applies to BOTH `local-ollaya` and `local-ollama`; cancelling sends zero
  /// install requests, confirming sends exactly one with `confirmed: true`.
  Future<void> _confirmInstallLocalModel(
    HubBotLocalDecisionModel model,
    String providerId,
  ) async {
    if (!mounted) return;
    final s = AppStrings.of(context, _controller);
    final runtimeName = providerId == 'local-ollaya' ? 'Ollaya' : 'Ollama';
    final size = model.sizeHint.trim().isEmpty
        ? s.t('약 1.4GB', 'about 1.4GB')
        : model.sizeHint.trim();
    final approved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        key: const ValueKey('hubbot-decision-install-confirm-dialog'),
        title: Text(s.t('로컬 모델 설치', 'Install local model')),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '${model.displayLabel} (${model.id})',
              style: const TextStyle(
                fontSize: 14,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 6),
            Text(
              s.t('다운로드 용량: $size', 'Download size: $size'),
              style: const TextStyle(fontSize: 12.5),
            ),
            const SizedBox(height: 8),
            Text(
              s.t(
                '허브 서버($runtimeName)에 이 모델을 내려받아 설치합니다. 계속할까요?',
                'This model will be downloaded and installed on the hub server ($runtimeName). Continue?',
              ),
              style: const TextStyle(fontSize: 12, height: 1.35),
            ),
          ],
        ),
        actions: [
          TextButton(
            key: const ValueKey('hubbot-decision-install-cancel'),
            onPressed: () => Navigator.of(dialogContext).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('hubbot-decision-install-confirm'),
            onPressed: () => Navigator.of(dialogContext).pop(true),
            child: Text(s.t('설치', 'Install')),
          ),
        ],
      ),
    );
    if (approved != true) return;
    await _installLocalModel(model, providerId);
  }

  Future<void> _installLocalModel(
    HubBotLocalDecisionModel model,
    String providerId,
  ) async {
    final s = AppStrings.of(context, _controller);
    setState(() {
      _installingLocal = true;
      _installingModelId = model.id;
    });
    try {
      final status = await _controller.installHubBotLocalDecisionModel(
        model.id,
        confirmed: true,
        provider: providerId,
      );
      if (!mounted) return;
      setState(() {
        _localStatus = status;
        _localStatusProvider = providerId;
        _localStatusTried.add(providerId);
      });
      final message = status.activeInstallMessage.trim();
      _setFeedback(
        message.isNotEmpty
            ? message
            : s.t('${model.id} 설치를 시작했습니다.', 'Started installing ${model.id}.'),
        isError:
            status.activeInstallStatus.trim().toLowerCase() == 'error',
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) {
        setState(() {
          _installingLocal = false;
          _installingModelId = '';
        });
      }
    }
  }

  void _applyConfig(HubBotConfig cfg) {
    _providers = cfg.providers;
    _cliStatus = cfg.cliStatus;
    _confirmBeforeAction = cfg.confirmBeforeAction;
    _autoWelcome = cfg.autoWelcome;
    _proactiveWatchdog = cfg.proactiveWatchdog;
    // Decision-model fields are always mirrored so telemetry and the mode
    // selector stay live even while the user is typing elsewhere.
    _decisionMode = cfg.decisionMode.trim().isEmpty ? 'off' : cfg.decisionMode;
    _reasoningEffort = cfg.normalizedReasoningEffort;
    _decisionProvider = cfg.decisionProvider.trim().isEmpty
        ? 'none'
        : cfg.decisionProvider.trim();
    _decisionConfidenceThreshold = cfg.decisionConfidenceThreshold;
    _decisionProviders = cfg.decisionProviders.isEmpty
        ? kFallbackHubBotDecisionProviders
        : cfg.decisionProviders;
    _decisionStats = cfg.decisionStats;
    final providerId = _normalizeProviderId(cfg.provider);
    final authOptions = _authProviderOptions;
    if (authOptions.any((p) => p.id == providerId)) {
      _authProvider = providerId;
    }
    if (_userEditedFields) return;
    // The 주 모델 provider follows the hub only while the user is not
    // editing, so a background refresh never flips a pending pick.
    final apiOptions = _apiProviderOptions;
    _primaryProvider = _primaryProviderOptions.any((p) => p.id == providerId)
        ? providerId
        : (apiOptions.isEmpty ? 'openai' : apiOptions.first.id);
    _primaryDirty = false;
    _stallThresholdCtrl.text = '${cfg.stallThresholdMinutes}';
    _userTimezoneCtrl.text = cfg.userTimezone;
    _baseUrlCtrl.text = cfg.baseUrl;
    _modelCtrl.text = cfg.model;
    if (providerId == 'ocx-proxy') _applyOcxProxyDefaults();
    _systemPromptCtrl.text = cfg.systemPrompt;
    _apiKeyCtrl.clear();
    _oauthTokenCtrl.clear();
    _gatewayTokenCtrl.clear();
    _oauthRefreshUrlCtrl.text = cfg.oauthRefreshUrl;
    _decisionModelCtrl.text = cfg.decisionModel;
    _decisionBaseUrlCtrl.text = cfg.decisionBaseUrl;
    _decisionApiKeyCtrl.clear();
    _fallbackEntries = List<HubBotFallbackEntry>.of(cfg.fallbackModels);
    _resetFallbackEditor();
    _frontierProvider = cfg.isFrontierActive
        ? cfg.frontierProvider.trim()
        : 'none';
    _frontierModelCtrl.text = cfg.frontierModel;
    _frontierBaseUrlCtrl.text = cfg.frontierBaseUrl;
    _frontierApiKeyCtrl.clear();
    _frontierClearKey = false;
    _frontierReasoningEffort = _normalizedFrontierEffort(
      cfg.frontierReasoningEffort,
    );
    _webSearchProvider = normalizeHubBotWebSearchProvider(
      cfg.webSearchProvider,
    );
    _firecrawlApiKeyCtrl.clear();
    _tavilyApiKeyCtrl.clear();
    _clearFirecrawlKey = false;
    _clearTavilyKey = false;
  }

  Future<void> _refreshConfig() async {
    try {
      await _controller.refreshHubBotConfig();
    } catch (_) {}
    if (!mounted) return;
    setState(() {
      _applyConfig(_controller.hubBotConfig);
      _flow = _controller.hubBotAuthFlow ?? _flow;
    });
    _syncPolling();
  }

  /// Loads the optional built-in skill pack; older hubs return an empty list.
  Future<void> _loadSkills() async {
    try {
      await _controller.loadHubBotSkills();
    } catch (_) {}
    if (!mounted) return;
    setState(() {});
  }

  /// Loads the Telegram bot connection config; hubs without the route keep
  /// the 운영 옵션 card unchanged by leaving `_telegramSupported` false.
  Future<void> _loadTelegramConfig() async {
    final client = _controller.client;
    if (client == null) return;
    Map<String, dynamic>? data;
    try {
      data = await client.fetchHubBotTelegramConfig();
    } catch (_) {
      data = null;
    }
    if (!mounted) return;
    setState(() {
      _telegramSupported = data != null;
      if (data != null) _applyTelegramConfig(data);
    });
  }

  /// Mirrors a Telegram config response into the card fields. The raw token
  /// is never echoed: only the masked `token_hint` placeholder survives.
  void _applyTelegramConfig(Map<String, dynamic> data) {
    _telegramEnabled = data['enabled'] == true;
    _telegramTokenHint = '${data['token_hint'] ?? ''}'.trim();
    _telegramBotUsername = '${data['bot_username'] ?? ''}'.trim();
    _telegramLastSeenChatId = '${data['last_seen_chat_id'] ?? ''}'.trim();
    final rawIds = data['allowed_chat_ids'];
    _telegramChatIdsCtrl.text = rawIds is List
        ? rawIds.map((item) => '$item'.trim()).where((item) => item.isNotEmpty).join(', ')
        : '$rawIds'.trim();
    _telegramTokenCtrl.clear();
  }

  /// Probes the (possibly unsaved) bot token and surfaces `@bot_username`.
  Future<void> _testTelegram() async {
    final client = _controller.client;
    if (client == null || _telegramTesting) return;
    final s = AppStrings.of(context, _controller);
    setState(() {
      _telegramTesting = true;
      _telegramFeedback = null;
    });
    try {
      final res = await client.testHubBotTelegramConnection(
        botToken: _telegramTokenCtrl.text,
      );
      if (!mounted) return;
      final username = '${res['bot_username'] ?? ''}'.trim();
      final ok = res['ok'] == true || username.isNotEmpty;
      setState(() {
        if (ok && username.isNotEmpty) {
          _telegramBotUsername =
              username.startsWith('@') ? username : '@$username';
          _telegramFeedback = s.t(
            '연결 성공: $_telegramBotUsername',
            'Connection OK: $_telegramBotUsername',
          );
          _telegramFeedbackIsError = false;
        } else {
          final message = '${res['message'] ?? ''}'.trim();
          _telegramFeedback = message.isNotEmpty
              ? message
              : s.t('연결 테스트에 실패했습니다.', 'Connection test failed.');
          _telegramFeedbackIsError = true;
        }
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _telegramFeedback = e.toString();
        _telegramFeedbackIsError = true;
      });
    } finally {
      if (mounted) setState(() => _telegramTesting = false);
    }
  }

  /// Saves `bot_token` (only when typed), `allowed_chat_ids` and `enabled`.
  Future<void> _saveTelegram() async {
    final client = _controller.client;
    if (client == null || _telegramSaving) return;
    final s = AppStrings.of(context, _controller);
    setState(() {
      _telegramSaving = true;
      _telegramFeedback = null;
    });
    try {
      final body = <String, dynamic>{
        'enabled': _telegramEnabled,
        'allowed_chat_ids': _telegramChatIdsCtrl.text.trim(),
      };
      final token = _telegramTokenCtrl.text.trim();
      if (token.isNotEmpty) body['bot_token'] = token;
      final res = await client.saveHubBotTelegramConfig(body);
      if (!mounted) return;
      if (res.isNotEmpty) {
        _applyTelegramConfig(res);
      } else {
        await _loadTelegramConfig();
        if (!mounted) return;
      }
      setState(() {
        _telegramFeedback = s.t(
          '텔레그램 설정을 저장했습니다.',
          'Telegram settings saved.',
        );
        _telegramFeedbackIsError = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _telegramFeedback = e.toString();
        _telegramFeedbackIsError = true;
      });
    } finally {
      if (mounted) setState(() => _telegramSaving = false);
    }
  }

  /// Quick-add chip: appends the hub-reported `last_seen_chat_id` to the
  /// allow list without duplicating an entry that is already present.
  void _allowLastSeenTelegramChat() {
    final lastSeen = _telegramLastSeenChatId;
    if (lastSeen.isEmpty) return;
    final parts = _telegramChatIdsCtrl.text
        .split(',')
        .map((part) => part.trim())
        .where((part) => part.isNotEmpty)
        .toList();
    if (parts.contains(lastSeen)) return;
    setState(() => _telegramChatIdsCtrl.text = '${parts.join(', ')}, $lastSeen');
  }

  Future<void> _toggleSkill(HubBotSkill skill, bool enabled) async {
    try {
      await _controller.toggleHubBotSkill(skill.id, enabled);
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
      return;
    }
    if (!mounted) return;
    setState(() {});
  }

  void _setFeedback(String message, {bool isError = false}) {
    if (!mounted) return;
    setState(() {
      _feedback = message;
      _feedbackIsError = isError;
    });
  }

  Future<void> _copy(String value, String label) async {
    final s = AppStrings.of(context, _controller);
    if (value.trim().isEmpty) return;
    await Clipboard.setData(ClipboardData(text: value.trim()));
    _setFeedback(s.t('$label을(를) 복사했습니다.', 'Copied $label.'));
  }

  Future<void> _openUrl(String url) async {
    final s = AppStrings.of(context, _controller);
    if (url.trim().isEmpty) return;
    final ok = await launchUrl(
      Uri.parse(url.trim()),
      mode: LaunchMode.externalApplication,
    );
    if (!ok) {
      _setFeedback(
        s.t('브라우저를 열 수 없습니다. 주소를 복사해 주세요.', 'Could not open browser. Copy the URL instead.'),
        isError: true,
      );
    }
  }

  void _syncPolling() {
    final flow = _flow;
    if (flow == null || !flow.isPending) {
      _pollTimer?.cancel();
      _pollTimer = null;
      return;
    }
    if (_pollTimer != null) return;
    _pollTimer = Timer.periodic(_pollInterval, (_) => _pollAuth());
  }

  Future<void> _startAuth(String provider) async {
    final s = AppStrings.of(context, _controller);
    setState(() {
      _startingAuth = true;
      _authProvider = provider;
      _feedback = null;
    });
    try {
      final flow = await _controller.startHubBotAuth(provider);
      if (!mounted) return;
      setState(() {
        _flow = flow;
        _expandedProvider = _flowProviderId;
      });
      // Keep the device / paste code inside the visible viewport.
      _revealAfterFrame(_providerPanelKey);
      final label = _authProviderOptions
          .firstWhere(
            (p) => p.id == provider,
            orElse: () => (id: provider, label: provider),
          )
          .label;
      _setFeedback(s.t('$label 인증을 시작했습니다.', 'Started $label authorization.'));
      _syncPolling();
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _startingAuth = false);
    }
  }

  Future<void> _pollAuth() async {
    final flow = _flow;
    if (flow == null || flow.flowId.trim().isEmpty || _polling) return;
    _polling = true;
    try {
      final next = await _controller.fetchHubBotAuthStatus(
        flowId: flow.flowId,
      );
      if (!mounted) return;
      setState(() => _flow = next);
      if (next.authorized) {
        _pollTimer?.cancel();
        _pollTimer = null;
        setState(() {
          _userEditedFields = false;
          _applyConfig(_controller.hubBotConfig);
        });
        _setFeedback(
          AppStrings.of(context, _controller).t(
            '인증이 완료되었습니다. AI 자율 모드로 전환되었습니다.',
            'Authorization complete. Switched to autonomous AI mode.',
          ),
        );
      } else if (next.failed) {
        _pollTimer?.cancel();
        _pollTimer = null;
        _setFeedback(
          next.error.trim().isNotEmpty
              ? next.error
              : AppStrings.of(context, _controller).t(
                  '인증에 실패했습니다.',
                  'Authorization failed.',
                ),
          isError: true,
        );
      }
    } catch (_) {
      // Transient polling failures are expected (network hiccup, hub restart);
      // keep the flow alive and try again on the next tick.
    } finally {
      _polling = false;
    }
  }

  Future<void> _submitCode() async {
    final s = AppStrings.of(context, _controller);
    final flow = _flow;
    final code = _codeCtrl.text.trim();
    if (flow == null || flow.flowId.trim().isEmpty) return;
    if (code.isEmpty) {
      _setFeedback(s.t('인증 코드를 입력해 주세요.', 'Enter the authorization code.'));
      return;
    }
    setState(() => _polling = true);
    try {
      final next = await _controller.submitHubBotAuthCode(flow.flowId, code);
      if (!mounted) return;
      setState(() => _flow = next);
      if (next.authorized) {
        _pollTimer?.cancel();
        _pollTimer = null;
        setState(() {
          _userEditedFields = false;
          _applyConfig(_controller.hubBotConfig);
        });
        _setFeedback(s.t('인증 코드가 확인되었습니다.', 'Authorization code accepted.'));
      } else {
        _setFeedback(
          next.error.trim().isNotEmpty
              ? next.error
              : s.t('아직 인증이 완료되지 않았습니다.', 'Authorization is not complete yet.'),
          isError: !next.authorized,
        );
      }
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _polling = false);
    }
  }

  Future<void> _cancelAuth() async {
    final s = AppStrings.of(context, _controller);
    final flow = _flow;
    if (flow == null || flow.flowId.trim().isEmpty) return;
    try {
      final next = await _controller.cancelHubBotAuth(flow.flowId);
      if (!mounted) return;
      _pollTimer?.cancel();
      _pollTimer = null;
      setState(() => _flow = next);
      _setFeedback(s.t('인증을 취소했습니다.', 'Authorization cancelled.'));
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    }
  }

  Future<void> _signOut() async {
    final s = AppStrings.of(context, _controller);
    final provider = _flow?.provider.trim().isNotEmpty == true
        ? _flow!.provider.trim()
        : _authProvider;
    try {
      await _controller.signOutHubBotAuth(provider);
      if (!mounted) return;
      _pollTimer?.cancel();
      _pollTimer = null;
      setState(() {
        _flow = null;
        _userEditedFields = false;
        _applyConfig(_controller.hubBotConfig);
      });
      _setFeedback(s.t('로그아웃했습니다.', 'Signed out.'));
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    }
  }

  int _stallThresholdMinutes() {
    final parsed = int.tryParse(_stallThresholdCtrl.text.trim());
    if (parsed == null) return 15;
    return parsed.clamp(1, 1440);
  }

  /// Unsaved 주 모델 values forwarded to `POST /hubbot/test`.
  ///
  /// The broker accepts `overrideConfig` (`provider`, `base_url`, `model`,
  /// `api_key`, `oauth_token`), so 연결 테스트 probes exactly what the user just
  /// picked or typed instead of the persisted server config. An untouched
  /// primary model sends `{}` so the hub tests its saved config; older hubs
  /// ignore the extra payload, and the body always stays a valid JSON object.
  Map<String, dynamic> _buildTestOverride() {
    if (!_primaryDirty) return const <String, dynamic>{};
    final provider = _primaryProvider;
    final override = <String, dynamic>{'provider': provider};
    final model = _modelCtrl.text.trim();
    if (model.isNotEmpty) override['model'] = model;
    if (_isCliSubscription(provider)) return override;
    final baseUrl = _baseUrlCtrl.text.trim();
    if (baseUrl.isNotEmpty) override['base_url'] = baseUrl;
    if (provider == 'oauth-bearer' || provider == 'ocx-proxy') {
      final token =
          (provider == 'ocx-proxy' ? _gatewayTokenCtrl : _oauthTokenCtrl).text
              .trim();
      if (token.isNotEmpty) override['oauth_token'] = token;
    } else {
      final key = _apiKeyCtrl.text.trim();
      if (key.isNotEmpty) override['api_key'] = key;
    }
    return override;
  }

  /// 주 모델 fragment for `PUT /hubbot/config`, shaped by provider kind: API
  /// key, OAuth bearer token, local OpenCodex gateway, or a vendor CLI
  /// subscription (provider + model only; the CLI login holds the auth).
  Map<String, dynamic> _primaryUpdateBody() {
    final provider = _primaryProvider;
    if (provider == 'ocx-proxy') _applyOcxProxyDefaults();
    final body = <String, dynamic>{
      'mode': 'autonomous',
      'provider': provider,
      'auth_type': _isApiKeyProvider(provider) ? 'api_key' : 'subscription',
      'model': _modelCtrl.text.trim(),
    };
    if (_isCliSubscription(provider)) return body;
    body['base_url'] = _baseUrlCtrl.text.trim();
    if (provider == 'oauth-bearer') {
      body['oauth_refresh_url'] = _oauthRefreshUrlCtrl.text.trim();
      final token = _oauthTokenCtrl.text.trim();
      if (token.isNotEmpty) body['oauth_token'] = token;
    } else if (provider == 'ocx-proxy') {
      final token = _gatewayTokenCtrl.text.trim();
      if (token.isNotEmpty) body['oauth_token'] = token;
    } else {
      final key = _apiKeyCtrl.text.trim();
      if (key.isNotEmpty) body['api_key'] = key;
    }
    return body;
  }

  Future<void> _save() async {
    final s = AppStrings.of(context, _controller);
    // An open backup editor is applied first; an invalid entry blocks saving.
    if (!_commitFallbackEditor()) return;
    setState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final body = <String, dynamic>{
        'confirm_before_action': _confirmBeforeAction,
        'auto_welcome': _autoWelcome,
        'proactive_watchdog': _proactiveWatchdog,
        'stall_threshold_minutes': _stallThresholdMinutes(),
        'user_timezone': _userTimezoneCtrl.text.trim(),
        'system_prompt_extra': _systemPromptCtrl.text.trim(),
        // Reasoning effort for the main model. Older hubs ignore the additive
        // field; an unsupported pick snaps back to the safe `auto` fallback.
        'reasoning_effort': _reasoningEffortForSave,
        // Optional 2-tier decision model (`off` | `shadow` | `on`). Older hubs
        // ignore the additive fields and simply keep decision_mode `off`.
        'decision_mode': _decisionMode,
        'decision_enabled': _decisionMode != 'off',
        'decision_provider': _effectiveDecisionProvider(),
        'decision_model': _decisionModelCtrl.text.trim(),
        'decision_base_url': _decisionBaseUrlCtrl.text.trim(),
        'decision_confidence_threshold': _decisionConfidenceThreshold,
      };
      final decisionKey = _decisionApiKeyCtrl.text.trim();
      if (decisionKey.isNotEmpty) body['decision_api_key'] = decisionKey;
      // Ordered backup chain plus the legacy flat mirror of entry [0]. The
      // wire shape comes from the model layer so tests and the sheet share it.
      body.addAll(
        _controller.hubBotConfig.toFallbackChainUpdateJson(_fallbackEntries),
      );
      // Optional 심화 모델 slot; `none` resets it on the hub.
      body.addAll(_frontierUpdateBody());
      // Web search provider plus write-only Firecrawl / Tavily key fields.
      body.addAll(_webSearchUpdateBody());
      if (_primaryDirty) body.addAll(_primaryUpdateBody());
      final cfg = await _controller.saveHubBotConfig(body);
      if (!mounted) return;
      setState(() {
        _userEditedFields = false;
        _applyConfig(cfg);
      });
      _setFeedback(s.t('허브봇 설정을 저장했습니다.', 'HubBot settings saved.'));
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _test() async {
    final s = AppStrings.of(context, _controller);
    setState(() {
      _testing = true;
      _feedback = null;
    });
    try {
      final result = await _controller.testHubBotConnection(
        override: _buildTestOverride(),
      );
      if (!mounted) return;
      final latency = result.latencyMs > 0 ? ' (${result.latencyMs}ms)' : '';
      _setFeedback(
        result.ok
            ? '${result.message.trim().isEmpty ? s.t('연결 테스트 성공', 'Connection test passed') : result.message}$latency'
            : (result.message.trim().isEmpty
                  ? s.t('연결 테스트에 실패했습니다.', 'Connection test failed.')
                  : result.message),
        isError: !result.ok,
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _testing = false);
    }
  }

  Future<void> _reset() async {
    final s = AppStrings.of(context, _controller);
    setState(() {
      _resetting = true;
      _feedback = null;
    });
    try {
      final cfg = await _controller.resetHubBotConfig();
      if (!mounted) return;
      _pollTimer?.cancel();
      _pollTimer = null;
      setState(() {
        _flow = null;
        _expandedProvider = null;
        _userEditedFields = false;
        _applyConfig(cfg);
      });
      _setFeedback(
        s.t('기본 모드(무키)로 초기화했습니다.', 'Reset to built-in keyless mode.'),
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _resetting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final s = AppStrings.of(context, _controller);
    final cs = Theme.of(context).colorScheme;

    return AppSheetSafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * 0.92,
        ),
        child: LayoutBuilder(
          builder: (context, constraints) {
            final isCompact = constraints.maxHeight < 360;
            final body = _buildUnifiedBody(context, s, cs, isDark);
            final footer = <Widget>[
              const Divider(height: 14),
              _buildFooterActions(s),
              if (_feedback != null && _feedback!.trim().isNotEmpty) ...[
                const SizedBox(height: 6),
                _buildFeedback(isDark),
              ],
            ];

            // Compact / landscape / split-screen: the whole sheet scrolls so
            // TextFields never collapse to 0px above the soft keyboard.
            if (isCompact) {
              return SingleChildScrollView(
                key: const ValueKey('hubbot-settings-scroll'),
                keyboardDismissBehavior:
                    ScrollViewKeyboardDismissBehavior.onDrag,
                padding: const EdgeInsets.fromLTRB(18, 14, 18, 12),
                child: Column(
                  key: const ValueKey('hubbot-settings-sheet'),
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _buildHeader(s, cs),
                    const SizedBox(height: 8),
                    body,
                    ...footer,
                  ],
                ),
              );
            }

            return Padding(
              padding: const EdgeInsets.fromLTRB(18, 14, 18, 12),
              child: Column(
                key: const ValueKey('hubbot-settings-sheet'),
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _buildHeader(s, cs),
                  const SizedBox(height: 8),
                  Flexible(
                    child: SingleChildScrollView(
                      key: const ValueKey('hubbot-settings-scroll'),
                      keyboardDismissBehavior:
                          ScrollViewKeyboardDismissBehavior.onDrag,
                      padding: const EdgeInsets.only(bottom: 8),
                      child: body,
                    ),
                  ),
                  ...footer,
                ],
              ),
            );
          },
        ),
      ),
    );
  }

  Widget _buildHeader(AppStrings s, ColorScheme cs) {
    return Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                s.t('허브봇 AI 두뇌 설정', 'HubBot AI Brain Settings'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                  letterSpacing: -0.2,
                ),
              ),
              const SizedBox(height: 2),
              Text(
                _controller.hubBotConfig.isAutonomous
                    ? s.t('현재 연결됨 · 저장하면 즉시 반영됩니다', 'Connected · changes apply on save')
                    : s.t('기본 모드(무키)로 동작 중입니다', 'Running in built-in keyless mode'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  color: cs.onSurface.withValues(alpha: 0.66),
                ),
              ),
            ],
          ),
        ),
        IconButton(
          key: const ValueKey('hubbot-settings-close-btn'),
          tooltip: s.t('닫기', 'Close'),
          constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
          onPressed: () => Navigator.of(context).maybePop(),
          icon: const Icon(Icons.close_rounded, size: 20),
        ),
      ],
    );
  }

  Widget _buildFooterActions(AppStrings s) {
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        OutlinedButton.icon(
          key: const ValueKey('hubbot-test-btn'),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy ? null : _test,
          icon: const Icon(Icons.network_check_rounded, size: 17),
          label: Text(s.t('연결 테스트', 'Test')),
        ),
        OutlinedButton.icon(
          key: const ValueKey('hubbot-reset-btn'),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy ? null : _reset,
          icon: const Icon(Icons.restart_alt_rounded, size: 17),
          label: Text(s.t('초기화', 'Reset')),
        ),
        FilledButton.icon(
          key: const ValueKey('hubbot-save-btn'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy ? null : _save,
          icon: const Icon(Icons.save_outlined, size: 17),
          label: Text(s.t('저장', 'Save')),
        ),
      ],
    );
  }

  Widget _buildFeedback(bool isDark) {
    return Semantics(
      liveRegion: true,
      child: Text(
        _feedback!,
        key: const ValueKey('hubbot-feedback'),
        maxLines: 3,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 12,
          fontWeight: FontWeight.w600,
          color: _feedbackIsError
              ? (isDark ? AppColors.rose : AppColors.roseLightText)
              : (isDark
                    ? AppColors.primaryText
                    : AppColors.emeraldLightText),
        ),
      ),
    );
  }

  /// The whole sheet in one scannable scroll: 주 모델, 백업 모델, 제공자
  /// (연결됨 / 연결 안 됨) and the collapsible 운영 옵션 card.
  Widget _buildUnifiedBody(
    BuildContext context,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    return Column(
      key: const ValueKey('hubbot-settings-body'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildPrimaryCard(s, cs, isDark),
        const SizedBox(height: 12),
        _buildFrontierCard(s, cs, isDark),
        const SizedBox(height: 12),
        _buildFallbackCard(s, cs, context),
        const SizedBox(height: 12),
        _buildProvidersCard(s, cs, isDark),
        const SizedBox(height: 12),
        _buildOptionsCard(context, s, cs),
      ],
    );
  }

  /// Shared surface for the four section cards: flat, hairline border, no
  /// gradient or glow, concentric radius around AppRadius.md content.
  BoxDecoration _cardDecoration(ColorScheme cs) => BoxDecoration(
    color: cs.surfaceContainerLowest,
    // Concentric: wraps AppRadius.md inputs/chips at a 12dp inset.
    borderRadius: BorderRadius.circular(
      AppRadius.concentric(AppRadius.md, padding: 12),
    ),
    border: Border.all(
      color: cs.onSurface.withValues(alpha: 0.10),
      width: 0.8,
    ),
  );

  /// Card heading with an optional tabular-figure trailing counter.
  Widget _cardTitle(
    String title,
    ColorScheme cs, {
    String? trailing,
    Key? trailingKey,
  }) {
    return Row(
      children: [
        Expanded(
          child: Text(
            title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
        ),
        if (trailing != null) ...[
          const SizedBox(width: 8),
          Text(
            trailing,
            key: trailingKey,
            style: TextStyle(
              fontSize: 11.5,
              fontWeight: FontWeight.w600,
              color: cs.onSurface.withValues(alpha: 0.66),
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ],
    );
  }

  TextStyle _noteStyle(ColorScheme cs) => TextStyle(
    fontSize: 11,
    height: 1.35,
    color: cs.onSurface.withValues(alpha: 0.68),
  );

  /// Section 1, 주 모델 (두뇌): provider (subscription AND API-key providers in
  /// one dropdown), model and reasoning effort, editable without hunting
  /// through tabs. A one-line status tells whether the picked provider is
  /// connected and opens its panel in the 제공자 card when it is not.
  Widget _buildPrimaryCard(AppStrings s, ColorScheme cs, bool isDark) {
    final options = _primaryProviderOptions;
    final selected = _safePrimaryProvider(options);
    final connection = _connectionOf(selected, s);
    final connected = connection.status == 'connected';
    final statusColor = connected
        ? (isDark ? AppColors.primaryText : AppColors.lightTeal)
        : AppColors.amberTextFor(isDark ? Brightness.dark : Brightness.light);
    final statusText = connected
        ? (connection.hint.isEmpty
              ? s.t('연결됨', 'Connected')
              : s.t('연결됨 · ${connection.hint}', 'Connected · ${connection.hint}'))
        : (connection.status == 'installed'
              ? s.t('설치됨 · 로그인이 필요합니다', 'Installed · sign-in needed')
              : s.t('연결 안 됨 · 제공자에서 연결하세요', 'Not connected · connect it below'));
    final modelHint = _isApiKeyProvider(selected)
        ? _apiProviderSpec(selected).defaultModel
        : (selected == 'ocx-proxy'
              ? _kOcxProxyDefaultModel
              : _serverDefaultModel(selected));
    return Container(
      key: const ValueKey('hubbot-primary-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(s.t('주 모델', 'Primary model'), cs, trailing: s.t('두뇌', 'Brain')),
          const SizedBox(height: 2),
          Text(
            s.t(
              '구독 또는 API 키 제공자를 고르고 모델과 추론 수준을 정합니다.',
              'Pick a subscription or API-key provider, then the model and reasoning effort.',
            ),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 10),
          // Rebuilt per selection so the field always shows the provider a
          // provider-row tap or the OpenCode preset just picked.
          KeyedSubtree(
            key: ValueKey('hubbot-primary-provider-$selected'),
            child: DropdownButtonFormField<String>(
              key: const ValueKey('hubbot-api-provider-dropdown'),
              initialValue: selected,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: s.t('제공자', 'Provider'),
                isDense: true,
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem<String>(
                    value: option.id,
                    child: Text(option.label, overflow: TextOverflow.ellipsis),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) {
                      if (value == null) return;
                      _selectPrimaryProvider(value);
                    },
            ),
          ),
          const SizedBox(height: 2),
          Row(
            key: const ValueKey('hubbot-primary-connection'),
            children: [
              Expanded(
                child: Text(
                  statusText,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                    height: 1.35,
                    color: statusColor,
                  ),
                ),
              ),
              if (_expandedProvider != selected)
                TextButton(
                  key: const ValueKey('hubbot-primary-connect-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy ? null : () => _onProviderRowTap(selected),
                  child: Text(
                    connected ? s.t('관리', 'Manage') : s.t('연결하기', 'Connect'),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 4),
          TextField(
            key: const ValueKey('hubbot-model-field'),
            controller: _modelCtrl,
            enabled: !_busy,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            onChanged: (_) {
              _userEditedFields = true;
              _primaryDirty = true;
            },
            decoration: InputDecoration(
              labelText: s.t('모델', 'Model'),
              hintText: modelHint.trim().isEmpty ? 'gpt-5.2' : modelHint,
              isDense: true,
            ),
          ),
          const SizedBox(height: 12),
          _buildReasoningSection(s, cs, isDark),
          if (_showOpenCodeGuide &&
              _expandedProvider != _kOpenCodeProviderId) ...[
            const SizedBox(height: 10),
            _buildOpenCodeGuideCard(s, cs),
          ],
        ],
      ),
    );
  }

  /// Snaps a hub frontier effort to `low` | `medium` | `high`; empty or
  /// unknown values default to `high`, the tier this slot exists for.
  static String _normalizedFrontierEffort(String raw) {
    final value = raw.trim().toLowerCase();
    return kHubBotFrontierReasoningLevels.contains(value) ? value : 'high';
  }

  /// `true` when the hub holds a key for the frontier provider still picked.
  /// The hub wipes the key when the provider changes, so a new pick never
  /// claims the old key.
  bool get _frontierKeySaved {
    final cfg = _controller.hubBotConfig;
    return cfg.hasFrontierApiKey &&
        cfg.frontierProvider.trim() == _frontierProvider;
  }

  /// Frontier slot fragment of the save body. CLI subscriptions sign in
  /// through their own login, so they never send a base URL or key.
  Map<String, dynamic> _frontierUpdateBody() {
    final provider = _frontierProvider;
    final usesKey = _isApiKeyProvider(provider);
    return _controller.hubBotConfig.toFrontierUpdateJson(
      provider: provider,
      model: _frontierModelCtrl.text,
      baseUrl: usesKey ? _frontierBaseUrlCtrl.text : '',
      apiKey: usesKey ? _frontierApiKeyCtrl.text : '',
      clearApiKey: usesKey && _frontierKeySaved && _frontierClearKey,
      reasoningEffort: _frontierReasoningEffort,
    );
  }

  void _selectFrontierProvider(String id) {
    if (id == _frontierProvider) return;
    final cfg = _controller.hubBotConfig;
    setState(() {
      _frontierProvider = id;
      _userEditedFields = true;
      _frontierClearKey = false;
      _frontierApiKeyCtrl.clear();
      // Returning to the saved provider restores its saved values; any other
      // pick starts blank and shows the provider defaults as hints.
      final saved = cfg.frontierProvider.trim() == id;
      _frontierModelCtrl.text = saved ? cfg.frontierModel : '';
      _frontierBaseUrlCtrl.text = saved ? cfg.frontierBaseUrl : '';
    });
  }

  /// Section 1.5, 심화 모델 (자동 승격): an optional frontier model that
  /// complex planning / verification turns escalate to while the decision
  /// model is on. `사용 안 함` keeps the card to one dropdown.
  Widget _buildFrontierCard(AppStrings s, ColorScheme cs, bool isDark) {
    final options = <({String id, String label})>[
      (id: 'none', label: s.t('사용 안 함', 'Off')),
      ..._primaryProviderOptions,
    ];
    // A provider saved from another client that this catalog lacks still
    // renders, so the dropdown never asserts on a missing value.
    if (!options.any((option) => option.id == _frontierProvider)) {
      options.add((id: _frontierProvider, label: _frontierProvider));
    }
    final selected = _frontierProvider;
    final active = selected != 'none';
    final providerLabel = options
        .firstWhere((option) => option.id == selected)
        .label;
    final model = _frontierModelCtrl.text.trim();
    final badgeText = active
        ? (model.isEmpty ? providerLabel : '$providerLabel · $model')
        : s.t('비활성', 'Off');
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final usesKey = active && _isApiKeyProvider(selected);
    final spec = usesKey ? _apiProviderSpec(selected) : null;
    final modelHint = spec != null
        ? spec.defaultModel
        : (selected == 'ocx-proxy'
              ? _kOcxProxyDefaultModel
              : _serverDefaultModel(selected));
    final keySaved = usesKey && _frontierKeySaved;
    final keyHint = _controller.hubBotConfig.frontierApiKeyHint.trim();
    return Container(
      key: const ValueKey('hubbot-frontier-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                s.t('심화 모델 (자동 승격)', 'Frontier Model (Auto-Escalate)'),
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  height: 1.25,
                ),
              ),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 220),
                child: Container(
                  key: const ValueKey('hubbot-frontier-badge'),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: active
                        ? AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12)
                        : null,
                    borderRadius: BorderRadius.circular(AppRadius.pill),
                    border: Border.all(
                      color: active
                          ? accent
                          : cs.onSurface.withValues(alpha: 0.14),
                      width: 0.8,
                    ),
                  ),
                  child: Text(
                    badgeText,
                    key: const ValueKey('hubbot-frontier-badge-text'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      color: active
                          ? labelAccent
                          : cs.onSurface.withValues(alpha: 0.70),
                    ),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              '평소 대화는 주 모델이 답합니다. 판단 모델이 켜져 있으면 복잡한 계획·검증은 이 모델로 자동 승격되고 방마다 5분간 유지됩니다.',
              'Everyday chat stays on the primary model. With the Decision Model on, complex planning and verification escalate here and stay for 5 minutes per room.',
            ),
            key: const ValueKey('hubbot-frontier-helper'),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 10),
          KeyedSubtree(
            key: ValueKey('hubbot-frontier-provider-$selected'),
            child: DropdownButtonFormField<String>(
              key: const ValueKey('hubbot-frontier-provider-dropdown'),
              initialValue: selected,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: s.t('심화 모델 제공자', 'Frontier provider'),
                isDense: true,
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem<String>(
                    value: option.id,
                    child: Text(option.label, overflow: TextOverflow.ellipsis),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) {
                      if (value == null) return;
                      _selectFrontierProvider(value);
                    },
            ),
          ),
          if (active) ...[
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('hubbot-frontier-model-field'),
              controller: _frontierModelCtrl,
              enabled: !_busy,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              onChanged: (_) => setState(() => _userEditedFields = true),
              decoration: InputDecoration(
                labelText: s.t('모델', 'Model'),
                hintText: modelHint.trim().isEmpty
                    ? s.t('모델 이름 입력', 'Enter a model name')
                    : modelHint,
                isDense: true,
              ),
            ),
            const SizedBox(height: 10),
            Text(
              s.t('추론 수준', 'Reasoning effort'),
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                letterSpacing: -0.1,
                color: cs.onSurface.withValues(alpha: 0.78),
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              key: const ValueKey('hubbot-frontier-reasoning-selector'),
              spacing: 6,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                for (final level in kHubBotFrontierReasoningLevels)
                  ChoiceChip(
                    key: ValueKey('hubbot-frontier-reasoning-chip-$level'),
                    label: Text(
                      _reasoningLevelLabel(level, s),
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: _frontierReasoningEffort == level
                            ? FontWeight.w700
                            : FontWeight.w600,
                        color: _frontierReasoningEffort == level
                            ? labelAccent
                            : null,
                      ),
                    ),
                    selected: _frontierReasoningEffort == level,
                    selectedColor: AppColors.teal.withValues(
                      alpha: isDark ? 0.18 : 0.12,
                    ),
                    side: BorderSide(
                      color: _frontierReasoningEffort == level
                          ? accent
                          : cs.onSurface.withValues(alpha: 0.14),
                      width: _frontierReasoningEffort == level ? 1.2 : 0.8,
                    ),
                    showCheckmark: false,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    onSelected: _busy
                        ? null
                        : (_) => setState(
                            () => _frontierReasoningEffort = level,
                          ),
                  ),
              ],
            ),
          ],
          if (usesKey) ...[
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('hubbot-frontier-base-url-field'),
              controller: _frontierBaseUrlCtrl,
              enabled: !_busy,
              keyboardType: TextInputType.url,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              onChanged: (_) => _userEditedFields = true,
              decoration: InputDecoration(
                labelText: s.t('Base URL (선택)', 'Base URL (optional)'),
                hintText: spec!.baseUrl.trim().isEmpty
                    ? 'https://api.openai.com/v1'
                    : spec.baseUrl,
                isDense: true,
              ),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('hubbot-frontier-api-key-field'),
              controller: _frontierApiKeyCtrl,
              enabled: !_busy,
              obscureText: true,
              autocorrect: false,
              enableSuggestions: false,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              onChanged: (_) => _userEditedFields = true,
              decoration: InputDecoration(
                labelText: s.t('API Key (선택)', 'API key (optional)'),
                hintText: keySaved
                    ? (keyHint.isNotEmpty
                          ? s.t('저장됨: $keyHint', 'Saved: $keyHint')
                          : s.t(
                              '비우면 기존 키 유지',
                              'Leave empty to keep the key',
                            ))
                    : s.t('새 API 키 입력', 'Enter a new API key'),
                isDense: true,
              ),
            ),
            if (keySaved) ...[
              const SizedBox(height: 6),
              _buildKeyStatusRow(
                key: const ValueKey('hubbot-frontier-api-key-status'),
                s: s,
                isDark: isDark,
                saved: true,
                hint: keyHint,
              ),
              CheckboxListTile(
                key: const ValueKey('hubbot-frontier-api-key-clear'),
                contentPadding: EdgeInsets.zero,
                dense: true,
                visualDensity: VisualDensity.compact,
                controlAffinity: ListTileControlAffinity.leading,
                title: Text(
                  s.t('저장된 심화 모델 API 키 삭제', 'Delete the saved frontier API key'),
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                value: _frontierClearKey,
                onChanged: _busy
                    ? null
                    : (value) =>
                          setState(() => _frontierClearKey = value == true),
              ),
            ],
          ],
        ],
      ),
    );
  }

  /// Section 3, 제공자: every provider on one page, split into 연결됨 and
  /// 연결 안 됨. Tapping a row opens its login / credential panel right
  /// below it and scrolls it into view.
  Widget _buildProvidersCard(AppStrings s, ColorScheme cs, bool isDark) {
    final connectedRows = <({String id, String label, String status, String hint})>[];
    final otherRows = <({String id, String label, String status, String hint})>[];
    final options = _primaryProviderOptions;
    for (final option in options) {
      final connection = _connectionOf(option.id, s);
      final row = (
        id: option.id,
        label: option.label,
        status: connection.status,
        hint: connection.hint,
      );
      (connection.status == 'connected' ? connectedRows : otherRows).add(row);
    }
    final flow = _flow;
    // A flow whose provider is not listed still renders, at the top.
    final orphanFlow =
        flow != null && !options.any((option) => option.id == _flowProviderId);
    return Container(
      key: const ValueKey('hubbot-providers-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(s.t('제공자', 'Providers'), cs),
          const SizedBox(height: 2),
          Text(
            s.t(
              '제공자를 누르면 바로 아래에서 로그인하거나 키를 입력합니다.',
              'Tap a provider to sign in or enter its key right below it.',
            ),
            style: _noteStyle(cs),
          ),
          if (orphanFlow) ...[
            const SizedBox(height: 10),
            _buildAuthFlowCard(flow, s, cs, isDark),
          ],
          const SizedBox(height: 10),
          Column(
            key: const ValueKey('hubbot-providers-connected'),
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _providerGroupLabel(s.t('연결됨', 'Connected'), connectedRows.length, cs),
              if (connectedRows.isEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    s.t('아직 연결된 제공자가 없습니다.', 'No provider is connected yet.'),
                    style: _noteStyle(cs),
                  ),
                ),
              for (final row in connectedRows)
                _buildProviderRow(row, s, cs, isDark),
            ],
          ),
          const SizedBox(height: 12),
          Column(
            key: const ValueKey('hubbot-providers-disconnected'),
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _providerGroupLabel(s.t('연결 안 됨', 'Not connected'), otherRows.length, cs),
              for (final row in otherRows) _buildProviderRow(row, s, cs, isDark),
            ],
          ),
        ],
      ),
    );
  }

  Widget _providerGroupLabel(String label, int count, ColorScheme cs) {
    final style = TextStyle(
      fontSize: 12,
      fontWeight: FontWeight.w700,
      letterSpacing: -0.1,
      color: cs.onSurface.withValues(alpha: 0.78),
    );
    return Row(
      children: [
        Text(label, style: style),
        const SizedBox(width: 6),
        Text(
          '$count',
          style: style.copyWith(
            color: cs.onSurface.withValues(alpha: 0.62),
            fontFeatures: const [FontFeature.tabularFigures()],
          ),
        ),
      ],
    );
  }

  /// One provider row: name, masked hint and a `연결됨 >` / `설치됨 >` /
  /// `연결 안 됨 >` status. The open row carries [_providerPanelKey] so it can
  /// be scrolled fully into view together with its panel.
  Widget _buildProviderRow(
    ({String id, String label, String status, String hint}) row,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final expanded = _expandedProvider == row.id;
    final connected = row.status == 'connected';
    final statusLabel = switch (row.status) {
      'connected' => s.t('연결됨', 'Connected'),
      'installed' => s.t('설치됨', 'Installed'),
      _ => s.t('연결 안 됨', 'Not connected'),
    };
    final statusColor = connected
        ? (isDark ? AppColors.primaryText : AppColors.lightTeal)
        : cs.onSurface.withValues(alpha: 0.66);
    return Container(
      key: expanded ? _providerPanelKey : null,
      margin: const EdgeInsets.only(top: 6),
      decoration: BoxDecoration(
        color: expanded ? cs.onSurface.withValues(alpha: 0.04) : null,
        // Concentric: wraps the AppRadius.sm inputs at a 10dp inset.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.sm, padding: 10),
        ),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: expanded ? 0.16 : 0.10),
          width: 0.8,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Semantics(
            button: true,
            expanded: expanded,
            child: InkWell(
              key: ValueKey('hubbot-provider-row-${row.id}'),
              borderRadius: BorderRadius.circular(
                AppRadius.concentric(AppRadius.sm, padding: 10),
              ),
              onTap: _busy ? null : () => _onProviderRowTap(row.id),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 48),
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              row.label,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                                height: 1.25,
                              ),
                            ),
                            if (row.hint.isNotEmpty)
                              Text(
                                row.hint,
                                key: ValueKey('hubbot-provider-hint-${row.id}'),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 11,
                                  color: cs.onSurface.withValues(alpha: 0.62),
                                ),
                              ),
                          ],
                        ),
                      ),
                      const SizedBox(width: 8),
                      Text(
                        statusLabel,
                        key: ValueKey('hubbot-provider-status-${row.id}'),
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: statusColor,
                        ),
                      ),
                      Icon(
                        expanded
                            ? Icons.expand_less_rounded
                            : Icons.chevron_right_rounded,
                        size: 18,
                        color: statusColor,
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
          if (expanded)
            Padding(
              padding: const EdgeInsets.fromLTRB(10, 0, 10, 10),
              child: _buildProviderPanel(row.id, s, cs, isDark),
            ),
        ],
      ),
    );
  }

  /// Inline login / credential panel for [id]: a CLI subscription login
  /// (device or paste code), the local OpenCodex gateway, a direct OAuth
  /// token, or an API key + base URL.
  Widget _buildProviderPanel(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final savedProvider = _normalizeProviderId(_controller.hubBotConfig.provider);
    final cli = _isCliSubscription(id);
    final Widget panel;
    if (id == 'ocx-proxy') {
      panel = _buildOcxProxyForm(s, cs);
    } else if (id == 'oauth-bearer') {
      panel = _buildOauthBearerForm(s, cs);
    } else if (cli) {
      panel = _buildCliLoginPanel(id, s, cs, isDark);
    } else {
      panel = _buildApiKeyPanel(id, s, cs, isDark);
    }
    return Column(
      key: ValueKey('hubbot-provider-panel-$id'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (savedProvider != id) ...[
          Text(
            cli
                ? s.t(
                    '로그인을 마치면 이 제공자가 주 모델로 전환됩니다.',
                    'Finishing sign-in makes this provider the primary model.',
                  )
                : s.t(
                    '저장하면 이 제공자가 주 모델로 연결됩니다.',
                    'Saving makes this provider the primary model.',
                  ),
            key: const ValueKey('hubbot-provider-primary-note'),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 8),
        ],
        panel,
      ],
    );
  }

  /// CLI subscription login: status copy, a login / re-login button, and the
  /// device / paste-code flow card once this provider's login is running.
  Widget _buildCliLoginPanel(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final connected = _connectionOf(id, s).status == 'connected';
    final flow = _flow;
    final showFlow = flow != null && _flowProviderId == id;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          connected
              ? s.t(
                  '구독 로그인이 연결되어 있습니다. 다시 로그인하면 계정을 바꿀 수 있습니다.',
                  'The subscription is signed in. Sign in again to switch accounts.',
                )
              : s.t(
                  '구독 계정으로 로그인하면 API 키 없이 사용할 수 있습니다.',
                  'Sign in with your subscription to use it without an API key.',
                ),
          style: _noteStyle(cs),
        ),
        const SizedBox(height: 8),
        FilledButton.tonalIcon(
          key: ValueKey('hubbot-provider-login-$id'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy ? null : () => _startAuth(id),
          icon: const Icon(Icons.login_rounded, size: 17),
          label: Text(
            connected ? s.t('다시 로그인', 'Sign in again') : s.t('로그인 시작', 'Start sign-in'),
          ),
        ),
        if (showFlow) ...[
          const SizedBox(height: 10),
          _buildAuthFlowCard(flow, s, cs, isDark),
        ],
      ],
    );
  }

  /// API-key provider panel: base URL + write-only API key with the saved /
  /// not-saved status, plus the OpenCode free-start guide for OpenCode.
  Widget _buildApiKeyPanel(
    String id,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final cfg = _controller.hubBotConfig;
    // The hub keeps one primary key and only replaces it when a new key is
    // typed, so the saved status reflects exactly what the next save keeps.
    final apiKeyHint = cfg.apiKeyHint.trim();
    final hasApiKey = cfg.apiKeySet || apiKeyHint.isNotEmpty;
    final spec = _apiProviderSpec(id);
    return Column(
      key: const ValueKey('hubbot-api-key-panel'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (id == _kOpenCodeProviderId) ...[
          _buildOpenCodeGuideCard(s, cs),
          const SizedBox(height: 10),
        ],
        TextField(
          key: const ValueKey('hubbot-base-url-field'),
          controller: _baseUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) {
            _userEditedFields = true;
            _primaryDirty = true;
          },
          decoration: InputDecoration(
            labelText: spec.requiresBaseUrl
                ? 'Base URL'
                : s.t('Base URL (선택)', 'Base URL (optional)'),
            hintText: spec.baseUrl.trim().isEmpty
                ? 'https://api.openai.com/v1'
                : spec.baseUrl,
            isDense: true,
          ),
        ),
        const SizedBox(height: 10),
        TextField(
          key: const ValueKey('hubbot-api-key-field'),
          controller: _apiKeyCtrl,
          enabled: !_busy,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) {
            _userEditedFields = true;
            _primaryDirty = true;
          },
          decoration: InputDecoration(
            labelText: s.t('API 키', 'API key'),
            // "비우면 기존 키 유지" is only truthful when a key is actually saved.
            hintText: hasApiKey
                ? (apiKeyHint.isNotEmpty
                      ? s.t('저장됨: $apiKeyHint', 'Saved: $apiKeyHint')
                      : s.t('비우면 기존 키 유지', 'Leave empty to keep the key'))
                : s.t('새 API 키 입력', 'Enter a new API key'),
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        _buildKeyStatusRow(
          key: const ValueKey('hubbot-api-key-status'),
          s: s,
          isDark: isDark,
          saved: hasApiKey,
          hint: apiKeyHint,
        ),
      ],
    );
  }

  /// Local OpenCodex gateway panel (base URL + optional bearer token). The
  /// model lives in the 주 모델 card.
  Widget _buildOcxProxyForm(AppStrings s, ColorScheme cs) {
    return Column(
      key: const ValueKey('hubbot-ocx-proxy-form'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t(
            '로컬 OpenCodex 게이트웨이 주소를 지정합니다. 구독 인증은 게이트웨이가 대신 처리합니다.',
            'Point HubBot at your local OpenCodex gateway; it handles subscription auth.',
          ),
          style: TextStyle(
            fontSize: 11.5,
            height: 1.35,
            color: cs.onSurface.withValues(alpha: 0.72),
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-ocx-proxy-base-url-field'),
          controller: _baseUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markPrimaryEdited(),
          decoration: InputDecoration(
            labelText: s.t('게이트웨이 Base URL', 'Gateway base URL'),
            hintText: _kOcxProxyDefaultBaseUrl,
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-ocx-proxy-token-field'),
          controller: _gatewayTokenCtrl,
          enabled: !_busy,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markPrimaryEdited(),
          decoration: InputDecoration(
            labelText: s.t('Bearer 토큰 (선택)', 'Bearer token (optional)'),
            hintText: 'ocx-...',
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '토큰을 비워 저장하면 게이트웨이의 기존 인증을 그대로 사용합니다.',
            'Leave the token empty to reuse the gateway\'s existing auth.',
          ),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: 0.62),
          ),
        ),
      ],
    );
  }

  /// Direct OAuth token panel (token, refresh URL, base URL). The model lives
  /// in the 주 모델 card.
  Widget _buildOauthBearerForm(AppStrings s, ColorScheme cs) {
    return Column(
      key: const ValueKey('hubbot-oauth-bearer-form'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t(
            'OAuth 액세스 토큰과 갱신 주소를 직접 저장합니다.',
            'Store an OAuth access token and refresh URL directly.',
          ),
          style: TextStyle(
            fontSize: 11.5,
            height: 1.35,
            color: cs.onSurface.withValues(alpha: 0.72),
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-oauth-token-field'),
          controller: _oauthTokenCtrl,
          enabled: !_busy,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markPrimaryEdited(),
          decoration: InputDecoration(
            labelText: s.t('OAuth 액세스 토큰', 'OAuth access token'),
            hintText: _controller.hubBotConfig.oauthTokenHint
                    .trim()
                    .isNotEmpty
                ? s.t(
                    '저장됨: ${_controller.hubBotConfig.oauthTokenHint}',
                    'Saved: ${_controller.hubBotConfig.oauthTokenHint}',
                  )
                : 'ya29...',
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-oauth-refresh-url-field'),
          controller: _oauthRefreshUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markPrimaryEdited(),
          decoration: InputDecoration(
            labelText: s.t(
              'OAuth 갱신 주소 (선택)',
              'OAuth refresh URL (optional)',
            ),
            hintText: 'https://oauth2.googleapis.com/token',
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: const ValueKey('hubbot-oauth-base-url-field'),
          controller: _baseUrlCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _markPrimaryEdited(),
          decoration: InputDecoration(
            labelText: s.t('Base URL (선택)', 'Base URL (optional)'),
            hintText: 'https://api.openai.com/v1',
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '토큰을 비워 저장하면 기존 토큰을 유지합니다.',
            'Leave the token empty to keep the existing token.',
          ),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: 0.62),
          ),
        ),
      ],
    );
  }

  /// Device-code / paste-code login card: status chips, the verification URL
  /// and user code with open / copy actions, the paste-code field, and the
  /// cancel / sign-out actions.
  Widget _buildAuthFlowCard(
    HubBotAuthFlow flow,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    return Container(
      key: const ValueKey('hubbot-auth-flow-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: isDark ? 0.12 : 0.08),
        // Concentric: wraps AppRadius.md buttons/pills at 12dp inset.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 12),
        ),
        border: Border.all(color: accent.withValues(alpha: 0.34)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              _statusChip(
                flow.authorized
                    ? s.t('인증 완료', 'Authorized')
                    : flow.failed
                    ? s.t('인증 실패', 'Failed')
                    : s.t('인증 대기', 'Waiting'),
                flow.authorized
                    ? AppColors.emerald
                    : flow.failed
                    ? AppColors.rose
                    : AppColors.amber,
              ),
              if (flow.provider.trim().isNotEmpty)
                _statusChip(flow.provider, AppColors.violet),
            ],
          ),
          if (flow.verificationUrl.trim().isNotEmpty) ...[
            const SizedBox(height: 10),
            Text(
              s.t('아래 주소를 브라우저에서 여세요', 'Open this URL in your browser'),
              style: const TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 3),
            SelectableText(
              flow.verificationUrl,
              key: const ValueKey('hubbot-auth-url'),
              style: TextStyle(
                fontSize: 12,
                color: isDark
                    ? AppColors.primaryText
                    : AppColors.chatUnreadLight,
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-open-auth-url-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: () => _openUrl(flow.verificationUrl),
                  icon: const Icon(Icons.open_in_new_rounded, size: 16),
                  label: Text(s.t('주소 열기', 'Open URL')),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-copy-auth-url-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: () => _copy(
                    flow.verificationUrl,
                    s.t('인증 주소', 'authorization URL'),
                  ),
                  icon: const Icon(Icons.copy_rounded, size: 16),
                  label: Text(s.t('주소 복사', 'Copy URL')),
                ),
              ],
            ),
          ],
          if (flow.userCode.trim().isNotEmpty) ...[
            const SizedBox(height: 10),
            Text(
              s.t('일회용 코드', 'One-time code'),
              style: const TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 3),
            Row(
              children: [
                Expanded(
                  child: SelectableText(
                    flow.userCode,
                    key: const ValueKey('hubbot-auth-user-code'),
                    style: const TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.w800,
                      letterSpacing: 1.4,
                    ),
                  ),
                ),
                IconButton(
                  key: const ValueKey('hubbot-copy-user-code-btn'),
                  tooltip: s.t('코드 복사', 'Copy code'),
                  constraints: const BoxConstraints(
                    minWidth: 48,
                    minHeight: 48,
                  ),
                  onPressed: () => _copy(
                    flow.userCode,
                    s.t('일회용 코드', 'one-time code'),
                  ),
                  icon: const Icon(Icons.copy_rounded, size: 18),
                ),
              ],
            ),
          ],
          if (flow.needsCodeInput && !flow.authorized) ...[
            const SizedBox(height: 10),
            TextField(
              key: const ValueKey('hubbot-auth-code-field'),
              controller: _codeCtrl,
              enabled: !_busy,
              textInputAction: TextInputAction.done,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              onSubmitted: (_) => _submitCode(),
              decoration: InputDecoration(
                labelText: s.t('인증 코드 붙여넣기', 'Paste authorization code'),
                hintText: s.t('브라우저에 표시된 코드', 'Code shown in browser'),
                isDense: true,
              ),
            ),
            const SizedBox(height: 8),
            FilledButton.icon(
              key: const ValueKey('hubbot-submit-code-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _polling ? null : _submitCode,
              icon: const Icon(Icons.check_rounded, size: 17),
              label: Text(s.t('코드 확인', 'Submit code')),
            ),
          ],
          if (flow.error.trim().isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(
              flow.error,
              style: TextStyle(
                fontSize: 11.5,
                color: isDark
                    ? AppColors.rose
                    : AppColors.roseLightText,
              ),
            ),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              TextButton.icon(
                key: const ValueKey('hubbot-cancel-auth-btn'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : _cancelAuth,
                icon: const Icon(Icons.close_rounded, size: 16),
                label: Text(s.t('인증 취소', 'Cancel')),
              ),
              TextButton.icon(
                key: const ValueKey('hubbot-signout-btn'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : _signOut,
                icon: const Icon(Icons.logout_rounded, size: 16),
                label: Text(s.t('로그아웃', 'Sign out')),
              ),
            ],
          ),
        ],
      ),
    );
  }

  /// OpenCode 가입 / 로그인 연계 안내 카드: explains the free defaults
  /// (`deepseek-v4.1-flash-free` LLM, `jev-1.13-free` decision) and links out
  /// to https://opencode.ai/auth for signup / login + API key linking.
  Widget _buildOpenCodeGuideCard(AppStrings s, ColorScheme cs) {
    return Container(
      key: const ValueKey('hubbot-opencode-guide-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        // Concentric: wraps AppRadius.md inputs/controls at a 12dp inset.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 12),
        ),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.10),
          width: 0.8,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            s.t('OpenCode Zen (무료)', 'OpenCode Zen (free)'),
            key: const ValueKey('hubbot-opencode-guide-title'),
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              'OpenCode에 가입·로그인한 뒤 API 키를 붙여넣어 연결하거나, 키 없이 무료 기본 모델로 바로 시작할 수 있습니다. 무료 기본값: LLM deepseek-v4.1-flash-free · 빠른 판단 jev-1.13-free.',
              'Sign up or sign in to OpenCode and paste an API key, or start right away with the free models. Free defaults: LLM deepseek-v4.1-flash-free · decision jev-1.13-free.',
            ),
            key: const ValueKey('hubbot-opencode-guide-note'),
            style: TextStyle(
              fontSize: 11.5,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.72),
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            key: const ValueKey('hubbot-opencode-guide-actions'),
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              OutlinedButton.icon(
                key: const ValueKey('hubbot-opencode-auth-btn'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy
                    ? null
                    : () => _openUrl(_kOpenCodeAuthUrl),
                icon: const Icon(Icons.open_in_new_rounded, size: 17),
                label: Text(
                  s.t('OpenCode 가입 / 로그인 열기', 'Open OpenCode sign up / sign in'),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              FilledButton.icon(
                key: const ValueKey('hubbot-opencode-apply-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : _applyOpenCodeDefaults,
                icon: const Icon(Icons.bolt_rounded, size: 17),
                label: Text(s.t('무료 기본값 사용', 'Use free defaults')),
              ),
            ],
          ),
        ],
      ),
    );
  }

  /// Compact OpenCode row inside the decision card: free `jev-1.13-free`
  /// decision default, signup link and the same 1-click apply.
  Widget _buildOpenCodeDecisionRow(AppStrings s, ColorScheme cs) {
    return Container(
      key: const ValueKey('hubbot-opencode-decision-row'),
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.04),
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.sm, padding: 10),
        ),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.12)),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            s.t(
              'OpenCode 무료 디시전 jev-1.13-free · 키 없이 바로 시작, 가입 후 API 키 연결 가능.',
              'OpenCode free decision jev-1.13-free · start keyless, or link an API key after signing up.',
            ),
            key: const ValueKey('hubbot-opencode-decision-note'),
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
          OutlinedButton.icon(
            key: const ValueKey('hubbot-opencode-decision-auth-btn'),
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(48, 48),
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: _busy
                ? null
                : () => _openUrl(_kOpenCodeAuthUrl),
            icon: const Icon(Icons.open_in_new_rounded, size: 17),
            label: Text(
              s.t('가입 / 로그인', 'Sign up / sign in'),
              overflow: TextOverflow.ellipsis,
            ),
          ),
          FilledButton.tonalIcon(
            key: const ValueKey('hubbot-opencode-decision-apply-btn'),
            style: FilledButton.styleFrom(
              minimumSize: const Size(48, 48),
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: _busy
                ? null
                : () => _applyOpenCodeDefaults(llm: false),
            icon: const Icon(Icons.bolt_rounded, size: 17),
            label: Text(
              s.t('무료 기본값 사용', 'Use free defaults'),
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
    );
  }

  /// Section 4, 운영 옵션: a compact card that starts collapsed and expands
  /// in place to the operational toggles and integrations.
  Widget _buildOptionsCard(BuildContext context, AppStrings s, ColorScheme cs) {
    final radius = BorderRadius.circular(
      AppRadius.concentric(AppRadius.md, padding: 12),
    );
    return Container(
      key: const ValueKey('hubbot-options-card'),
      width: double.infinity,
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Semantics(
            button: true,
            expanded: _optionsExpanded,
            child: InkWell(
              key: const ValueKey('hubbot-options-toggle'),
              borderRadius: radius,
              onTap: () => setState(() => _optionsExpanded = !_optionsExpanded),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 48),
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              s.t('운영 옵션', 'Options'),
                              style: const TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w700,
                                height: 1.25,
                              ),
                            ),
                            Text(
                              s.t('세부 동작과 연동 설정', 'Behavior and integrations'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: _noteStyle(cs),
                            ),
                          ],
                        ),
                      ),
                      Icon(
                        _optionsExpanded
                            ? Icons.expand_less_rounded
                            : Icons.expand_more_rounded,
                        size: 20,
                        color: cs.onSurface.withValues(alpha: 0.72),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
          if (_optionsExpanded)
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
              child: _buildOptionsPane(context, s, cs),
            ),
        ],
      ),
    );
  }

  Widget _buildOptionsPane(
    BuildContext context,
    AppStrings s,
    ColorScheme cs,
  ) {
    final skills = _controller.hubBotSkills;
    final defaultGuidelines = _controller.hubBotConfig.defaultGuidelines;
    final resolvedTimezone = _controller.hubBotConfig.resolvedTimezone;
    return Column(
      key: const ValueKey('hubbot-pane-options'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (skills.isNotEmpty) ...[
          _sectionTitle(s.t('기본 탑재 스킬', 'Built-in skills'), cs),
          const SizedBox(height: 2),
          Text(
            s.t(
              '허브봇이 따르는 운영 규율을 켜고 끕니다.',
              'Toggle the operating disciplines HubBot follows.',
            ),
            style: TextStyle(
              fontSize: 11,
              color: cs.onSurface.withValues(alpha: 0.62),
            ),
          ),
          const SizedBox(height: 2),
          for (final skill in skills)
            SwitchListTile(
              key: ValueKey('hubbot-skill-${skill.id}-switch'),
              contentPadding: EdgeInsets.zero,
              dense: true,
              visualDensity: VisualDensity.compact,
              title: Text(
                skill.label,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                ),
              ),
              subtitle: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const SizedBox(height: 2),
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      if (skill.license.trim().isNotEmpty)
                        _statusChip(
                          skill.license.trim(),
                          AppColors.violet,
                        ),
                      if (skill.category.trim().isNotEmpty)
                        _statusChip(
                          skill.category.trim(),
                          AppColors.emerald,
                        ),
                    ],
                  ),
                  if (skill.summary.trim().isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(
                      skill.summary.trim(),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11.5, height: 1.3),
                    ),
                  ],
                ],
              ),
              value: skill.enabled,
              onChanged: _busy
                  ? null
                  : (value) => _toggleSkill(skill, value),
            ),
          const Divider(height: 18),
        ],
        _buildDecisionCard(s, cs, context),
        if (_telegramSupported) ...[
          const SizedBox(height: 12),
          _buildTelegramCard(s, cs, Theme.of(context).brightness == Brightness.dark),
        ],
        const SizedBox(height: 12),
        _buildWebSearchCard(
          s,
          cs,
          Theme.of(context).brightness == Brightness.dark,
        ),
        const SizedBox(height: 12),
        SwitchListTile(
          key: const ValueKey('hubbot-confirm-before-action-switch'),
          contentPadding: EdgeInsets.zero,
          title: Text(
            s.t('실행 전 확인 받기', 'Confirm before actions'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          subtitle: Text(
            s.t(
              '봇·업무·설정을 바꾸기 전에 먼저 확인을 요청합니다.',
              'Ask for confirmation before changing bots, tasks or settings.',
            ),
            style: const TextStyle(fontSize: 11.5),
          ),
          value: _confirmBeforeAction,
          onChanged: _busy
              ? null
              : (value) => setState(() => _confirmBeforeAction = value),
        ),
        SwitchListTile(
          key: const ValueKey('hubbot-auto-welcome-switch'),
          contentPadding: EdgeInsets.zero,
          title: Text(
            s.t('첫 진입 자동 환영', 'Auto welcome on first open'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          subtitle: Text(
            s.t(
              '허브봇 방을 처음 열 때 선택지 안내를 자동으로 보여줍니다.',
              'Show onboarding choices automatically when the HubBot room opens.',
            ),
            style: const TextStyle(fontSize: 11.5),
          ),
          value: _autoWelcome,
          onChanged: _busy
              ? null
              : (value) => setState(() => _autoWelcome = value),
        ),
        const SizedBox(height: 8),
        SwitchListTile(
          key: const ValueKey('hubbot-proactive-watchdog-switch'),
          contentPadding: EdgeInsets.zero,
          title: Text(
            s.t('능동 멈춤·장애 감지', 'Proactive stall & failure watchdog'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
          ),
          subtitle: Text(
            s.t(
              '작업이 멈추거나 봇이 저하되면 허브봇이 먼저 점검합니다.',
              'HubBot checks in when tasks stall or bots degrade.',
            ),
            style: const TextStyle(fontSize: 11.5),
          ),
          value: _proactiveWatchdog,
          onChanged: _busy
              ? null
              : (value) => setState(() => _proactiveWatchdog = value),
        ),
        TextField(
          key: const ValueKey('hubbot-stall-threshold-field'),
          controller: _stallThresholdCtrl,
          enabled: !_busy,
          keyboardType: TextInputType.number,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _userEditedFields = true,
          decoration: InputDecoration(
            labelText: s.t('멈춤 감지 기준 (분)', 'Stall threshold (minutes)'),
            hintText: '15',
            helperText: s.t(
              '이 시간 동안 움직임이 없으면 멈춤으로 봅니다.',
              'Flag a task as stalled after this much inactivity.',
            ),
            isDense: true,
          ),
        ),
        // 16px breathing room so the stall-threshold helperText can never
        // collide with this field's floating label at 360dp / 1.3x text scale.
        const SizedBox(height: 16),
        TextField(
          key: const Key('hubbot-user-timezone-field'),
          controller: _userTimezoneCtrl,
          enabled: !_busy,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => setState(() => _userEditedFields = true),
          decoration: InputDecoration(
            labelText: s.t('사용자 시간대 (IANA Timezone)', 'User timezone (IANA)'),
            hintText: s.t(
              '자동 (${resolvedTimezone.isNotEmpty ? resolvedTimezone : '허브 기본'})',
              'Auto (${resolvedTimezone.isNotEmpty ? resolvedTimezone : 'hub default'})',
            ),
            helperText: s.t(
              '비워두면 허브/기기 기본 시간대를 사용합니다 (예: Asia/Seoul, America/New_York, UTC)',
              'Leave empty to use the hub/device default (e.g. Asia/Seoul, America/New_York, UTC)',
            ),
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            for (final preset in _kTimezonePresets)
              ChoiceChip(
                key: ValueKey('hubbot-tz-preset-$preset'),
                label: Text(preset, style: const TextStyle(fontSize: 11.5)),
                selected: _selectedTimezonePreset == preset,
                visualDensity: VisualDensity.standard,
                materialTapTargetSize: MaterialTapTargetSize.padded,
                onSelected: _busy
                    ? null
                    : (_) {
                        setState(() {
                          _userTimezoneCtrl.text = preset == '자동' ? '' : preset;
                          _userEditedFields = true;
                        });
                      },
              ),
          ],
        ),
        const SizedBox(height: 8),
        if (defaultGuidelines.isNotEmpty) ...[
          _buildDefaultGuidelinesCard(defaultGuidelines, s, cs, context),
          const SizedBox(height: 10),
        ],
        TextField(
          key: const ValueKey('hubbot-system-prompt-field'),
          controller: _systemPromptCtrl,
          enabled: !_busy,
          minLines: 3,
          maxLines: 6,
          scrollPadding: const EdgeInsets.only(bottom: 72),
          onChanged: (_) => _userEditedFields = true,
          decoration: InputDecoration(
            labelText: s.t('사용자 지정 시스템 지시', 'Custom system instruction'),
            hintText: s.t(
              '허브봇이 항상 따를 말투·규칙을 적어 주세요.',
              'Describe tone and rules HubBot should always follow.',
            ),
            alignLabelWithHint: true,
            isDense: true,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '저장 후 새 메시지부터 바로 적용됩니다.',
            'Applies to new messages right after saving.',
          ),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: 0.62),
          ),
        ),
      ],
    );
  }

  /// Web search fragment of the save body. A clear flag only ships while the
  /// hub actually holds that key.
  Map<String, dynamic> _webSearchUpdateBody() {
    final cfg = _controller.hubBotConfig;
    return cfg.toWebSearchUpdateJson(
      provider: _webSearchProvider,
      firecrawlApiKey: _firecrawlApiKeyCtrl.text,
      clearFirecrawlApiKey: cfg.hasFirecrawlApiKey && _clearFirecrawlKey,
      tavilyApiKey: _tavilyApiKeyCtrl.text,
      clearTavilyApiKey: cfg.hasTavilyApiKey && _clearTavilyKey,
    );
  }

  /// Compact "웹 검색 (Firecrawl / Tavily)" card inside the 운영 옵션 pane:
  /// default provider chips, one obscured key field per provider with the
  /// masked saved hint and a clear toggle, plus a one-line failover caption.
  Widget _buildWebSearchCard(AppStrings s, ColorScheme cs, bool isDark) {
    final cfg = _controller.hubBotConfig;
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    return Container(
      key: const ValueKey('hubbot-web-search-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(s.t('웹 검색 (Firecrawl / Tavily)', 'Web Search (Firecrawl / Tavily)'), cs),
          const SizedBox(height: 2),
          Text(
            s.t(
              '두 키를 모두 등록하면 기본 검색 실패 시 자동으로 다른 검색으로 전환됩니다.',
              'With both keys saved, a failed default search switches to the other one automatically.',
            ),
            key: const ValueKey('hubbot-web-search-helper'),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 10),
          Wrap(
            key: const ValueKey('hubbot-web-search-provider-selector'),
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              for (final provider in kHubBotWebSearchProviders)
                ChoiceChip(
                  key: ValueKey('hubbot-web-search-provider-chip-$provider'),
                  label: Text(
                    provider == 'tavily'
                        ? 'Tavily'
                        : s.t('Firecrawl (기본)', 'Firecrawl (default)'),
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: _webSearchProvider == provider
                          ? FontWeight.w700
                          : FontWeight.w600,
                      color: _webSearchProvider == provider
                          ? labelAccent
                          : null,
                    ),
                  ),
                  selected: _webSearchProvider == provider,
                  selectedColor: AppColors.teal.withValues(
                    alpha: isDark ? 0.18 : 0.12,
                  ),
                  side: BorderSide(
                    color: _webSearchProvider == provider
                        ? accent
                        : cs.onSurface.withValues(alpha: 0.14),
                    width: _webSearchProvider == provider ? 1.2 : 0.8,
                  ),
                  showCheckmark: false,
                  materialTapTargetSize: MaterialTapTargetSize.padded,
                  onSelected: _busy
                      ? null
                      : (_) => setState(() {
                          _webSearchProvider = provider;
                          _userEditedFields = true;
                        }),
                ),
            ],
          ),
          const SizedBox(height: 8),
          ..._buildWebSearchKeyFields(
            s: s,
            isDark: isDark,
            id: 'firecrawl',
            label: 'Firecrawl API Key',
            controller: _firecrawlApiKeyCtrl,
            saved: cfg.hasFirecrawlApiKey,
            hint: cfg.firecrawlApiKeyHint.trim(),
            clear: _clearFirecrawlKey,
            onClear: (value) => setState(() => _clearFirecrawlKey = value),
          ),
          const SizedBox(height: 8),
          ..._buildWebSearchKeyFields(
            s: s,
            isDark: isDark,
            id: 'tavily',
            label: 'Tavily API Key',
            controller: _tavilyApiKeyCtrl,
            saved: cfg.hasTavilyApiKey,
            hint: cfg.tavilyApiKeyHint.trim(),
            clear: _clearTavilyKey,
            onClear: (value) => setState(() => _clearTavilyKey = value),
          ),
        ],
      ),
    );
  }

  /// One obscured key field plus, when the hub holds that key, the masked
  /// status row and a `저장된 키 삭제` toggle.
  List<Widget> _buildWebSearchKeyFields({
    required AppStrings s,
    required bool isDark,
    required String id,
    required String label,
    required TextEditingController controller,
    required bool saved,
    required String hint,
    required bool clear,
    required ValueChanged<bool> onClear,
  }) {
    return [
      TextField(
        key: ValueKey('hubbot-web-search-$id-key-field'),
        controller: controller,
        enabled: !_busy,
        obscureText: true,
        autocorrect: false,
        enableSuggestions: false,
        scrollPadding: const EdgeInsets.only(bottom: 72),
        onChanged: (_) => _userEditedFields = true,
        decoration: InputDecoration(
          labelText: label,
          hintText: saved
              ? (hint.isNotEmpty
                    ? s.t('저장됨: $hint', 'Saved: $hint')
                    : s.t('비우면 기존 키 유지', 'Leave empty to keep the key'))
              : s.t('새 API 키 입력', 'Enter a new API key'),
          isDense: true,
        ),
      ),
      if (saved) ...[
        const SizedBox(height: 6),
        _buildKeyStatusRow(
          key: ValueKey('hubbot-web-search-$id-key-status'),
          s: s,
          isDark: isDark,
          saved: true,
          hint: hint,
        ),
        CheckboxListTile(
          key: ValueKey('hubbot-web-search-$id-key-clear'),
          contentPadding: EdgeInsets.zero,
          dense: true,
          visualDensity: VisualDensity.compact,
          controlAffinity: ListTileControlAffinity.leading,
          title: Text(
            s.t('저장된 키 삭제', 'Delete the saved key'),
            style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
          ),
          value: clear,
          onChanged: _busy ? null : (value) => onClear(value == true),
        ),
      ],
    ];
  }

  /// Compact "Telegram 봇 연동" card inside the 운영 옵션 pane.
  ///
  /// Status badge (연결됨 (@username) / 미설정), enable switch, a 3-step
  /// @BotFather hint, password-obscured token field, allowed chat IDs field
  /// with a quick-add chip when the hub reports `last_seen_chat_id`, plus
  /// 연결 테스트 and 저장 buttons. Hidden on hubs without the
  /// `/hubbot/telegram/*` routes so older hubs keep the card unchanged.
  /// Everything wraps or ellipsizes so the card never overflows at
  /// 360x640 with 1.3x text scaling in both themes.
  Widget _buildTelegramCard(AppStrings s, ColorScheme cs, bool isDark) {
    final connected = _telegramEnabled &&
        (_telegramTokenHint.isNotEmpty || _telegramBotUsername.isNotEmpty);
    final badgeLabel = connected
        ? (_telegramBotUsername.isNotEmpty
              ? s.t('연결됨 ($_telegramBotUsername)', 'Connected ($_telegramBotUsername)')
              : s.t('연결됨', 'Connected'))
        : s.t('미설정', 'Not set');
    final badgeColor = connected
        ? (isDark ? AppColors.emerald : AppColors.emeraldLightText)
        : AppColors.amberTextFor(isDark ? Brightness.dark : Brightness.light);
    final busy = _telegramSaving || _telegramTesting;
    return Container(
      key: const ValueKey('hubbot-telegram-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 12),
        ),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.10),
          width: 0.8,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  s.t('Telegram 봇 연동', 'Telegram bot integration'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              _statusChip(badgeLabel, badgeColor),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            s.t(
              '허브봇 브리핑과 주의 알림을 텔레그램으로도 받습니다.',
              'Receive HubBot briefings and alerts on Telegram too.',
            ),
            style: TextStyle(
              fontSize: 11.5,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.66),
            ),
          ),
          const SizedBox(height: 8),
          Text(
            s.t(
              '@BotFather 3단계: 1) /newbot 으로 봇 생성 후 토큰 복사 '
              '2) 토큰 붙여넣고 저장 '
              '3) 봇에게 메시지를 보낸 뒤 감지된 채팅 ID 허용',
              '@BotFather 3 steps: 1) create a bot with /newbot and copy the '
              'token 2) paste and save it 3) message the bot, then allow the '
              'detected chat ID',
            ),
            key: const ValueKey('hubbot-telegram-guide'),
            style: TextStyle(
              fontSize: 11,
              height: 1.4,
              color: cs.onSurface.withValues(alpha: 0.60),
            ),
          ),
          SwitchListTile(
            key: const ValueKey('hubbot-telegram-enable-switch'),
            contentPadding: EdgeInsets.zero,
            dense: true,
            visualDensity: VisualDensity.compact,
            title: Text(
              s.t('텔레그램 알림 사용', 'Enable Telegram alerts'),
              style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
            ),
            subtitle: Text(
              s.t(
                '끄면 연결은 유지하고 알림 전송만 멈춥니다.',
                'Keeps the connection but stops notifications.',
              ),
              style: const TextStyle(fontSize: 11.5),
            ),
            value: _telegramEnabled,
            onChanged: busy
                ? null
                : (value) => setState(() => _telegramEnabled = value),
          ),
          TextField(
            key: const ValueKey('hubbot-telegram-token-field'),
            controller: _telegramTokenCtrl,
            enabled: !busy,
            obscureText: true,
            autocorrect: false,
            enableSuggestions: false,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            decoration: InputDecoration(
              labelText: s.t('봇 토큰 (Bot Token)', 'Bot token'),
              hintText: _telegramTokenHint.isNotEmpty
                  ? s.t(
                      '저장됨 ($_telegramTokenHint) · 새 토큰 입력 시 교체',
                      'Saved ($_telegramTokenHint) · enter a new token to replace',
                    )
                  : '123456:ABC-DEF',
              helperText: s.t(
                '저장된 토큰은 다시 표시되지 않습니다.',
                'The saved token is never shown again.',
              ),
              isDense: true,
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            key: const ValueKey('hubbot-telegram-chat-ids-field'),
            controller: _telegramChatIdsCtrl,
            enabled: !busy,
            autocorrect: false,
            enableSuggestions: false,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            decoration: InputDecoration(
              labelText: s.t('허용 채팅 ID', 'Allowed chat IDs'),
              hintText: s.t('예: 123456789, 987654321', 'e.g. 123456789, 987654321'),
              helperText: s.t(
                '쉼표로 여러 채팅 ID를 구분합니다.',
                'Separate multiple chat IDs with commas.',
              ),
              isDense: true,
            ),
          ),
          if (_telegramLastSeenChatId.isNotEmpty) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                ActionChip(
                  key: const ValueKey('hubbot-telegram-allow-last-chip'),
                  label: Text(
                    s.t(
                      '최근 감지된 채팅 허용 ($_telegramLastSeenChatId)',
                      'Allow last detected chat ($_telegramLastSeenChatId)',
                    ),
                    style: const TextStyle(fontSize: 11.5),
                  ),
                  onPressed: busy ? null : _allowLastSeenTelegramChat,
                ),
              ],
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              OutlinedButton.icon(
                key: const ValueKey('hubbot-telegram-test-btn'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: busy ? null : _testTelegram,
                icon: _telegramTesting
                    ? const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.send_rounded, size: 17),
                label: Text(s.t('연결 테스트', 'Test connection')),
              ),
              FilledButton.icon(
                key: const ValueKey('hubbot-telegram-save-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: busy ? null : _saveTelegram,
                icon: const Icon(Icons.save_rounded, size: 17),
                label: Text(s.t('저장', 'Save')),
              ),
            ],
          ),
          if (_telegramFeedback != null &&
              _telegramFeedback!.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              _telegramFeedback!,
              key: const ValueKey('hubbot-telegram-feedback'),
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: _telegramFeedbackIsError
                    ? (isDark ? AppColors.rose : AppColors.roseLightText)
                    : (isDark
                          ? AppColors.primaryText
                          : AppColors.emeraldLightText),
              ),
            ),
          ],
        ],
      ),
    );
  }

  /// Reasoning levels the currently selected main LLM provider + model
  /// support, resolved from the hub's `reasoning_capabilities`. Older hubs
  /// omit the block; the model layer then falls back to the clean client map
  /// ([kFallbackHubBotReasoningLevels] + model-prefix refinements).
  List<String> get _supportedReasoningLevels =>
      _controller.hubBotConfig.reasoningCapabilities.levelsFor(
        _primaryProvider,
        model: _modelCtrl.text.trim(),
      );

  /// Selected level as it is safe to persist: an unsupported pick snaps to
  /// the `auto` fallback instead of shipping a value the model rejects.
  String get _reasoningEffortForSave {
    final levels = _supportedReasoningLevels;
    return levels.contains(_reasoningEffort) ? _reasoningEffort : 'auto';
  }

  String _reasoningLevelLabel(String level, AppStrings s) => switch (level) {
    'auto' => s.t('자동', 'Auto'),
    'off' => s.t('끄기', 'Off'),
    'minimal' => s.t('최소', 'Minimal'),
    'low' => s.t('낮음', 'Low'),
    'medium' => s.t('보통', 'Medium'),
    'high' => s.t('높음', 'High'),
    'xhigh' => s.t('최고', 'Highest'),
    'max' => s.t('최대', 'Max'),
    _ => level,
  };

  /// 추론 수준 row inside the 주 모델 card.
  ///
  /// Renders a [Wrap] of [ChoiceChip]s for ONLY the levels the current
  /// provider + model supports, teal selected styling, 48dp tap targets, and
  /// a crisp one-line note when the stored level is unsupported. Everything
  /// wraps so the row never overflows at `360x640` with `1.3x` text scale.
  Widget _buildReasoningSection(AppStrings s, ColorScheme cs, bool isDark) {
    final levels = _supportedReasoningLevels;
    // Brand accent for the chip border/fill; the selected LABEL uses a
    // tone that meets WCAG AA >= 4.5:1 on the teal-tinted chip background
    // in both themes (bright mint ink on dark, deep teal on light).
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final selectedSupported = levels.contains(_reasoningEffort);
    return Column(
      key: const ValueKey('hubbot-reasoning-card'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t('추론 수준', 'Reasoning effort'),
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w700,
            letterSpacing: -0.1,
            color: cs.onSurface.withValues(alpha: 0.78),
          ),
        ),
        const SizedBox(height: 2),
        Text(
          s.t(
            '현재 모델이 지원하는 수준만 표시됩니다.',
            'Only levels the current model supports are shown.',
          ),
          style: _noteStyle(cs),
        ),
        const SizedBox(height: 6),
        Wrap(
          key: const ValueKey('hubbot-reasoning-level-selector'),
          spacing: 6,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            for (final level in levels)
              ChoiceChip(
                key: ValueKey('hubbot-reasoning-chip-$level'),
                label: Text(
                  _reasoningLevelLabel(level, s),
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: _reasoningEffort == level
                        ? FontWeight.w700
                        : FontWeight.w600,
                    color: _reasoningEffort == level ? labelAccent : null,
                  ),
                ),
                selected: _reasoningEffort == level,
                selectedColor: isDark
                    ? AppColors.teal.withValues(alpha: 0.18)
                    : AppColors.teal.withValues(alpha: 0.12),
                side: BorderSide(
                  color: _reasoningEffort == level
                      ? accent
                      : cs.onSurface.withValues(alpha: 0.14),
                  width: _reasoningEffort == level ? 1.2 : 0.8,
                ),
                showCheckmark: false,
                // 48dp accessible tap target, matching the sibling chip
                // rows (standard density keeps the full 48dp height).
                materialTapTargetSize: MaterialTapTargetSize.padded,
                onSelected: _busy
                    ? null
                    : (_) => setState(() => _reasoningEffort = level),
              ),
          ],
        ),
        if (!selectedSupported) ...[
          const SizedBox(height: 6),
          Text(
            key: const ValueKey('hubbot-reasoning-note'),
            s.t(
              '이 모델은 선택한 수준을 지원하지 않습니다. 저장 시 자동으로 조정됩니다.',
              'This model does not support the selected level. It snaps to Auto on save.',
            ),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
        ],
      ],
    );
  }

  /// Compact "빠른 판단(디시전) 모델 (선택)" card inside the 운영 옵션 pane.
  ///
  /// Zero-chrome: the 3-stage mode selector always shows, the provider form only
  /// reveals when the mode is `shadow`/`on`, and observed telemetry appears only
  /// once the hub reports calls. Everything uses [Wrap]/`isExpanded` so the card
  /// never overflows at `360x640` with `1.3x` text scaling.
  Widget _buildDecisionCard(
    AppStrings s,
    ColorScheme cs,
    BuildContext context,
  ) {
    final options = _decisionProviderOptions;
    final providerId = _safeDecisionProvider(options);
    final spec = _decisionProviderSpec(providerId);
    final decisionKeyHint = _controller.hubBotConfig.decisionApiKeyHint.trim();
    final hasDecisionKey =
        _controller.hubBotConfig.hasDecisionApiKey ||
        decisionKeyHint.isNotEmpty;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final modeHint = switch (_decisionMode) {
      'shadow' => s.t(
        '관찰: 응답 변경 없이 속도·절감만 측정',
        'Shadow: measure latency and savings without changing replies',
      ),
      'on' => s.t(
        '적용: 빠른 분류로 즉시 응답·토큰 절약',
        'On: fast classification for instant replies and token savings',
      ),
      _ => s.t(
        '끄기: 허브봇은 지금처럼 기본 응답만 사용합니다.',
        'Off: HubBot keeps using the standard reply path only.',
      ),
    };
    return Container(
      key: const ValueKey('hubbot-decision-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        // Concentric: wraps AppRadius.md inputs/controls at a 12dp inset.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 12),
        ),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.10),
          width: 0.8,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            s.t(
              '빠른 판단(디시전) 모델 (선택)',
              'Fast decision model (optional)',
            ),
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            modeHint,
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            key: const ValueKey('hubbot-decision-mode-selector'),
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              for (final mode in <({String id, String label})>[
                (id: 'off', label: s.t('끄기', 'Off')),
                (id: 'shadow', label: s.t('관찰', 'Shadow')),
                (id: 'on', label: s.t('적용', 'On')),
              ])
                ChoiceChip(
                  key: ValueKey('hubbot-decision-mode-${mode.id}'),
                  label: Text(mode.label),
                  selected: _decisionMode == mode.id,
                  visualDensity: VisualDensity.compact,
                  materialTapTargetSize: MaterialTapTargetSize.padded,
                  onSelected: _busy
                      ? null
                      : (_) => setState(() => _decisionMode = mode.id),
                ),
            ],
          ),
          if (!_decisionStats.isEmpty) ...[
            const SizedBox(height: 8),
            _buildDecisionStatsBanner(s, cs),
          ],
          if (_showOpenCodeDecisionGuide) ...[
            const SizedBox(height: 8),
            _buildOpenCodeDecisionRow(s, cs),
          ],
          if (_decisionMode != 'off') ...[
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              key: const ValueKey('hubbot-decision-provider-dropdown'),
              initialValue: providerId,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: s.t('빠른 판단 모델', 'Decision model provider'),
                isDense: true,
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem<String>(
                    value: option.id,
                    child: Text(
                      option.displayLabel,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) {
                      if (value == null) return;
                      _onDecisionProviderChanged(value);
                    },
            ),
            const SizedBox(height: 4),
            Text(
              spec.capabilityNote,
              key: const ValueKey('hubbot-decision-provider-note'),
              style: TextStyle(
                fontSize: 11,
                color: cs.onSurface.withValues(alpha: 0.62),
              ),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('hubbot-decision-model-field'),
              controller: _decisionModelCtrl,
              enabled: !_busy,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              onChanged: (_) => _userEditedFields = true,
              decoration: InputDecoration(
                labelText: s.t('모델', 'Model'),
                hintText: spec.defaultModel.trim().isEmpty
                    ? 'typesafe/jev-1.14'
                    : spec.defaultModel,
                isDense: true,
              ),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('hubbot-decision-base-url-field'),
              controller: _decisionBaseUrlCtrl,
              enabled: !_busy,
              keyboardType: TextInputType.url,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              onChanged: (_) => _userEditedFields = true,
              decoration: InputDecoration(
                labelText: s.t('Base URL (선택)', 'Base URL (optional)'),
                hintText: spec.defaultBaseUrl.trim().isEmpty
                    ? 'https://api.openai.com/v1'
                    : spec.defaultBaseUrl,
                isDense: true,
              ),
            ),
            if (spec.requiresApiKey) ...[
              const SizedBox(height: 8),
              TextField(
                key: const ValueKey('hubbot-decision-api-key-field'),
                controller: _decisionApiKeyCtrl,
                enabled: !_busy,
                obscureText: true,
                autocorrect: false,
                enableSuggestions: false,
                scrollPadding: const EdgeInsets.only(bottom: 72),
                onChanged: (_) => _userEditedFields = true,
                decoration: InputDecoration(
                  labelText: s.t('디시전 API 키', 'Decision API key'),
                  // "비우면 기존 키 유지" is only truthful when a key is saved.
                  hintText: hasDecisionKey
                      ? (decisionKeyHint.isNotEmpty
                            ? s.t(
                                '저장됨: $decisionKeyHint',
                                'Saved: $decisionKeyHint',
                              )
                            : s.t('비우면 기존 키 유지', 'Leave empty to keep the key'))
                      : s.t('새 API 키 입력', 'Enter a new API key'),
                  isDense: true,
                ),
              ),
              const SizedBox(height: 6),
              _buildKeyStatusRow(
                key: const ValueKey('hubbot-decision-api-key-status'),
                s: s,
                isDark: isDark,
                saved: hasDecisionKey,
                hint: decisionKeyHint,
              ),
            ],
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-decision-test-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy || _testingDecision ? null : _testDecision,
                  icon: const Icon(Icons.bolt_rounded, size: 17),
                  label: Text(s.t('디시전 테스트', 'Test decision')),
                ),
              ],
            ),
            if (_isLocalDecisionProvider(providerId)) ...[
              const SizedBox(height: 10),
              _buildLocalDecisionCard(s, cs, providerId),
            ],
          ],
        ],
      ),
    );
  }

  /// Section 2, 백업 모델 (`자동 · N`): the ordered `fallback_models` chain.
  ///
  /// Each row shows its 1-based index, model and provider plus Material
  /// [IconButton]s (with tooltips) to move it up / down or delete it. 백업
  /// 모델 추가 (and the OpenCode free quick add) opens a compact inline
  /// editor. Everything wraps or ellipsizes so the card never overflows at
  /// `360x640` with `1.3x` text scale.
  Widget _buildFallbackCard(
    AppStrings s,
    ColorScheme cs,
    BuildContext context,
  ) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final entries = _fallbackEntries;
    final canAdd = entries.length < kHubBotMaxFallbackModels;
    final hasOpenCode = entries.any(
      (entry) => entry.provider.trim() == _kOpenCodeProviderId,
    );
    return Container(
      key: const ValueKey('hubbot-fallback-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(
            s.t('백업 모델', 'Backup models'),
            cs,
            trailing: s.t('자동 · ${entries.length}', 'Auto · ${entries.length}'),
            trailingKey: const ValueKey('hubbot-fallback-count'),
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              '주 모델이 실패하면 1번부터 차례로 자동 전환합니다.',
              'When the primary model fails, HubBot tries these in order from 1.',
            ),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 4),
          if (entries.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                s.t(
                  '백업 모델이 없습니다. 추가하면 장애 때도 답을 이어 갑니다.',
                  'No backup model yet. Add one to keep replying during outages.',
                ),
                key: const ValueKey('hubbot-fallback-empty'),
                style: _noteStyle(cs),
              ),
            ),
          for (var i = 0; i < entries.length; i++)
            _buildFallbackRow(i, entries[i], s, cs, isDark),
          if (_fallbackEditorIndex != null) ...[
            const SizedBox(height: 8),
            _buildFallbackEditor(s, cs, isDark),
          ] else if (canAdd) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-fallback-add-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy ? null : () => _openFallbackEditor(-1),
                  icon: const Icon(Icons.add_rounded, size: 17),
                  label: Text(s.t('백업 모델 추가', 'Add backup model')),
                ),
                if (!hasOpenCode)
                  TextButton.icon(
                    key: const ValueKey('hubbot-fallback-add-opencode'),
                    style: TextButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: _busy ? null : _addOpenCodeBackup,
                    icon: const Icon(Icons.bolt_rounded, size: 17),
                    label: Text(s.t('OpenCode 무료', 'OpenCode free')),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  /// One ordered backup row: tabular index badge, tappable model / provider
  /// summary (opens the editor) and move up / move down / delete buttons.
  Widget _buildFallbackRow(
    int index,
    HubBotFallbackEntry entry,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final accent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final preset = _fallbackProviderSpec(entry.provider);
    final model = entry.model.trim();
    final detail = <String>[
      s.t(preset.labelKo, preset.labelEn),
      if (entry.apiKey.trim().isNotEmpty)
        s.t('새 키 입력됨', 'new key')
      else if (entry.keySaved && !entry.clearApiKey)
        s.t('키 저장됨', 'key saved'),
    ].join(' · ');
    return Padding(
      key: ValueKey('hubbot-fallback-row-$index'),
      padding: const EdgeInsets.only(top: 4),
      child: Row(
        children: [
          Container(
            width: 24,
            height: 24,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12),
              shape: BoxShape.circle,
            ),
            child: Text(
              '${index + 1}',
              key: ValueKey('hubbot-fallback-index-$index'),
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: accent,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: InkWell(
              key: ValueKey('hubbot-fallback-edit-$index'),
              borderRadius: BorderRadius.circular(AppRadius.sm),
              onTap: _busy ? null : () => _openFallbackEditor(index),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 48),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      model.isEmpty ? s.t('기본 모델', 'Default model') : model,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        height: 1.25,
                      ),
                    ),
                    Text(
                      detail,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11,
                        color: cs.onSurface.withValues(alpha: 0.62),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          _fallbackIconButton(
            key: ValueKey('hubbot-fallback-up-$index'),
            tooltip: s.t('위로 이동', 'Move up'),
            icon: Icons.arrow_upward_rounded,
            onPressed: index == 0 ? null : () => _moveFallback(index, -1),
          ),
          _fallbackIconButton(
            key: ValueKey('hubbot-fallback-down-$index'),
            tooltip: s.t('아래로 이동', 'Move down'),
            icon: Icons.arrow_downward_rounded,
            onPressed: index == _fallbackEntries.length - 1
                ? null
                : () => _moveFallback(index, 1),
          ),
          _fallbackIconButton(
            key: ValueKey('hubbot-fallback-delete-$index'),
            tooltip: s.t('삭제', 'Delete'),
            icon: Icons.delete_outline_rounded,
            onPressed: () => _removeFallback(index),
          ),
        ],
      ),
    );
  }

  /// Compact icon-only action; the tooltip doubles as the Semantics label.
  Widget _fallbackIconButton({
    required Key key,
    required String tooltip,
    required IconData icon,
    required VoidCallback? onPressed,
  }) {
    return IconButton(
      key: key,
      tooltip: tooltip,
      constraints: const BoxConstraints(minWidth: 44, minHeight: 48),
      padding: EdgeInsets.zero,
      iconSize: 20,
      onPressed: _busy ? null : onPressed,
      icon: Icon(icon),
    );
  }

  /// Inline add / edit form for one backup entry: provider chips, model,
  /// optional base URL and (for keyed providers) a write-only API key with
  /// the saved / not-saved badge and a clear option once a key is stored.
  Widget _buildFallbackEditor(AppStrings s, ColorScheme cs, bool isDark) {
    final index = _fallbackEditorIndex ?? -1;
    final previous = index >= 0 && index < _fallbackEntries.length
        ? _fallbackEntries[index]
        : null;
    // Same pair as the reasoning chips: bright mint chip border on dark,
    // deep teal on light; the selected LABEL keeps a >= 4.5:1 ink on the
    // teal tinted chip background in both themes.
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final preset = _fallbackProviderSpec(_fallbackEditorProvider);
    final chips = <_HubBotFallbackProvider>[
      ..._kFallbackProviders,
      if (!_kFallbackProviders.any((entry) => entry.id == preset.id)) preset,
    ];
    // A stored key only belongs to the provider it was saved for.
    final keySaved =
        previous != null &&
        previous.provider.trim() == preset.id &&
        previous.keySaved;
    final keyHint = keySaved ? previous.apiKeyHint.trim() : '';
    return Container(
      key: _fallbackEditorKey,
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.04),
        // Concentric: wraps AppRadius.sm inputs/chips at a 10dp inset.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.sm, padding: 10),
        ),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.12)),
      ),
      child: Column(
        key: const ValueKey('hubbot-fallback-editor'),
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            previous == null
                ? s.t('새 백업 모델', 'New backup model')
                : s.t('백업 모델 ${index + 1} 편집', 'Edit backup model ${index + 1}'),
            style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 8),
          Wrap(
            key: const ValueKey('hubbot-fallback-provider-selector'),
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
            for (final entry in chips)
              ChoiceChip(
                key: ValueKey('hubbot-fallback-chip-${entry.id}'),
                label: Text(
                  s.t(entry.labelKo, entry.labelEn),
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: _fallbackEditorProvider == entry.id
                        ? FontWeight.w700
                        : FontWeight.w600,
                    color: _fallbackEditorProvider == entry.id ? labelAccent : null,
                  ),
                ),
                selected: _fallbackEditorProvider == entry.id,
                selectedColor: isDark
                    ? AppColors.teal.withValues(alpha: 0.18)
                    : AppColors.teal.withValues(alpha: 0.12),
                side: BorderSide(
                  color: _fallbackEditorProvider == entry.id
                      ? accent
                      : cs.onSurface.withValues(alpha: 0.14),
                  width: _fallbackEditorProvider == entry.id ? 1.2 : 0.8,
                ),
                showCheckmark: false,
                // 48dp accessible tap target, matching the sibling chip
                // rows (standard density keeps the full 48dp height).
                materialTapTargetSize: MaterialTapTargetSize.padded,
                onSelected: _busy
                    ? null
                    : (_) => _selectFallbackProvider(entry),
              ),
            ],
          ),
          const SizedBox(height: 8),
          TextField(
            key: const ValueKey('hubbot-fallback-model-input'),
            controller: _fallbackModelCtrl,
            enabled: !_busy,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            decoration: InputDecoration(
              labelText: s.t('모델', 'Model'),
              hintText: preset.model.trim().isEmpty
                  ? s.t('모델 이름 입력', 'Enter a model name')
                  : preset.model,
              isDense: true,
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            key: const ValueKey('hubbot-fallback-base-url-input'),
            controller: _fallbackBaseUrlCtrl,
            enabled: !_busy,
            keyboardType: TextInputType.url,
            scrollPadding: const EdgeInsets.only(bottom: 72),
            decoration: InputDecoration(
              labelText: s.t('Base URL (선택)', 'Base URL (optional)'),
              hintText: preset.baseUrl.trim().isEmpty
                  ? 'https://api.openai.com/v1'
                  : preset.baseUrl,
              isDense: true,
            ),
          ),
          if (preset.needsKey) ...[
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('hubbot-fallback-api-key-input'),
              controller: _fallbackApiKeyCtrl,
              enabled: !_busy,
              obscureText: true,
              autocorrect: false,
              enableSuggestions: false,
              scrollPadding: const EdgeInsets.only(bottom: 72),
              decoration: InputDecoration(
                labelText: s.t('API Key (선택)', 'API key (optional)'),
                // "비우면 기존 키 유지" is only truthful when a key is saved.
                hintText: keySaved
                    ? (keyHint.isNotEmpty
                          ? s.t('저장됨: $keyHint', 'Saved: $keyHint')
                          : s.t(
                              '비우면 기존 키 유지',
                              'Leave empty to keep the key',
                            ))
                    : s.t('새 API 키 입력', 'Enter a new API key'),
                isDense: true,
              ),
            ),
            const SizedBox(height: 6),
            _buildKeyStatusRow(
              key: const ValueKey('hubbot-fallback-api-key-status'),
              s: s,
              isDark: isDark,
              saved: keySaved,
              hint: keyHint,
            ),
            if (keySaved)
              CheckboxListTile(
                key: const ValueKey('hubbot-fallback-api-key-clear'),
                contentPadding: EdgeInsets.zero,
                dense: true,
                visualDensity: VisualDensity.compact,
                controlAffinity: ListTileControlAffinity.leading,
                title: Text(
                  s.t('저장된 백업 API 키 삭제', 'Delete the saved backup API key'),
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                value: _fallbackEditorClearKey,
                onChanged: _busy
                    ? null
                    : (value) =>
                          setState(() => _fallbackEditorClearKey = value == true),
              ),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.end,
            children: [
              TextButton(
                key: const ValueKey('hubbot-fallback-editor-cancel'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : () => setState(_resetFallbackEditor),
                child: Text(s.t('취소', 'Cancel')),
              ),
              FilledButton(
                key: const ValueKey('hubbot-fallback-editor-apply'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : () => _commitFallbackEditor(),
                child: Text(
                  previous == null ? s.t('추가', 'Add') : s.t('적용', 'Apply'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  /// Preset for a backup provider id. Ids outside [_kFallbackProviders] (for
  /// example a chain saved from the web dashboard) borrow the API catalog
  /// label and defaults, so they still render and edit cleanly.
  _HubBotFallbackProvider _fallbackProviderSpec(String id) {
    final wanted = id.trim();
    for (final entry in _kFallbackProviders) {
      if (entry.id == wanted) return entry;
    }
    final api = _apiProviderSpec(wanted);
    return (
      id: wanted,
      labelKo: api.displayLabel,
      labelEn: api.displayLabel,
      model: api.defaultModel,
      baseUrl: api.baseUrl,
      needsKey: true,
    );
  }

  /// Opens the inline editor: `-1` adds a new entry (OpenCode preset),
  /// otherwise edits the entry at [index]. The editor scrolls into view.
  void _openFallbackEditor(int index) {
    final editing = index >= 0 && index < _fallbackEntries.length
        ? _fallbackEntries[index]
        : null;
    final provider = editing?.provider.trim() ?? _kOpenCodeProviderId;
    final preset = _fallbackProviderSpec(provider);
    setState(() {
      _fallbackEditorIndex = editing == null ? -1 : index;
      _fallbackEditorProvider = provider;
      _fallbackEditorClearKey = editing?.clearApiKey ?? false;
      _fallbackModelCtrl.text = editing?.model ?? preset.model;
      _fallbackBaseUrlCtrl.text = editing?.baseUrl ?? preset.baseUrl;
      _fallbackApiKeyCtrl.text = editing?.apiKey ?? '';
    });
    _revealAfterFrame(_fallbackEditorKey);
  }

  /// Closes the editor and clears its fields. Plain mutation: callers wrap it
  /// in `setState` (or run it inside [_applyConfig]).
  void _resetFallbackEditor() {
    _fallbackEditorIndex = null;
    _fallbackEditorProvider = _kOpenCodeProviderId;
    _fallbackEditorClearKey = false;
    _fallbackModelCtrl.clear();
    _fallbackBaseUrlCtrl.clear();
    _fallbackApiKeyCtrl.clear();
  }

  /// Applies a provider chip pick in the editor and swaps in that provider's
  /// default model / base URL, since the previous values belonged to another
  /// provider.
  void _selectFallbackProvider(_HubBotFallbackProvider entry) {
    if (_fallbackEditorProvider == entry.id) return;
    setState(() {
      _fallbackEditorProvider = entry.id;
      _fallbackModelCtrl.text = entry.model;
      _fallbackBaseUrlCtrl.text = entry.baseUrl;
      _fallbackApiKeyCtrl.clear();
      _fallbackEditorClearKey = false;
    });
  }

  /// Applies the open editor to the chain (no-op `true` when closed). A
  /// blank model falls back to the provider preset; with neither the hub
  /// would drop the entry, so the editor stays open with a hint and this
  /// returns `false`.
  bool _commitFallbackEditor() {
    final index = _fallbackEditorIndex;
    if (index == null) return true;
    final s = AppStrings.of(context, _controller);
    final preset = _fallbackProviderSpec(_fallbackEditorProvider);
    final typedModel = _fallbackModelCtrl.text.trim();
    final model = typedModel.isEmpty ? preset.model.trim() : typedModel;
    if (model.isEmpty) {
      _setFeedback(
        s.t('백업 모델 이름을 입력해 주세요.', 'Enter a backup model name.'),
        isError: true,
      );
      return false;
    }
    final previous = index >= 0 && index < _fallbackEntries.length
        ? _fallbackEntries[index]
        : null;
    final sameProvider =
        previous != null && previous.provider.trim() == preset.id;
    final entry = HubBotFallbackEntry(
      provider: preset.id,
      model: model,
      baseUrl: _fallbackBaseUrlCtrl.text.trim(),
      // A stored key never follows an entry onto another provider.
      hasApiKey: sameProvider && previous.hasApiKey,
      apiKeyHint: sameProvider ? previous.apiKeyHint : '',
      apiKey: preset.needsKey ? _fallbackApiKeyCtrl.text.trim() : '',
      clearApiKey: sameProvider && _fallbackEditorClearKey,
    );
    setState(() {
      final next = List<HubBotFallbackEntry>.of(_fallbackEntries);
      if (previous == null) {
        next.add(entry);
      } else {
        next[index] = entry;
      }
      _fallbackEntries = next;
      _userEditedFields = true;
      _resetFallbackEditor();
    });
    return true;
  }

  void _moveFallback(int index, int delta) {
    final target = index + delta;
    if (target < 0 || target >= _fallbackEntries.length) return;
    setState(() {
      final next = List<HubBotFallbackEntry>.of(_fallbackEntries);
      next.insert(target, next.removeAt(index));
      _fallbackEntries = next;
      _userEditedFields = true;
      _resetFallbackEditor();
    });
  }

  void _removeFallback(int index) {
    if (index < 0 || index >= _fallbackEntries.length) return;
    setState(() {
      _fallbackEntries = List<HubBotFallbackEntry>.of(_fallbackEntries)
        ..removeAt(index);
      _userEditedFields = true;
      _resetFallbackEditor();
    });
  }

  /// Quick add: appends the keyless OpenCode free preset to the chain.
  void _addOpenCodeBackup() {
    if (_fallbackEntries.length >= kHubBotMaxFallbackModels) return;
    final preset = _fallbackProviderSpec(_kOpenCodeProviderId);
    setState(() {
      _fallbackEntries = <HubBotFallbackEntry>[
        ..._fallbackEntries,
        HubBotFallbackEntry(
          provider: preset.id,
          model: preset.model,
          baseUrl: preset.baseUrl,
        ),
      ];
      _userEditedFields = true;
    });
  }

  /// Compact observed-stats banner (`decision_stats`).
  Widget _buildDecisionStatsBanner(AppStrings s, ColorScheme cs) {
    final stats = _decisionStats;
    return Container(
      key: const ValueKey('hubbot-decision-stats-banner'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.04),
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.10)),
      ),
      child: Wrap(
        spacing: 6,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          _statusChip(
            s.t('호출 ${stats.totalCalls}', 'Calls ${stats.totalCalls}'),
            AppColors.violet,
          ),
          _statusChip(
            s.t(
              '즉시 응답 ${stats.fastPathHits}',
              'Fast-path ${stats.fastPathHits}',
            ),
            AppColors.emerald,
          ),
          if (stats.avgLatencyMs > 0)
            _statusChip(
              s.t(
                '평균 ${stats.avgLatencyMs}ms',
                'Avg ${stats.avgLatencyMs}ms',
              ),
              AppColors.teal,
            ),
          if (stats.estimatedTokensSaved > 0)
            _statusChip(
              s.t(
                '절감 토큰 ~${stats.estimatedTokensSaved}',
                '~${stats.estimatedTokensSaved} tokens saved',
              ),
              AppColors.amber,
            ),
        ],
      ),
    );
  }

  /// Local System-1 model card (`local-ollaya` / `local-ollama`) with the
  /// mandatory approval-gated install flow.
  Widget _buildLocalDecisionCard(
    AppStrings s,
    ColorScheme cs,
    String providerId,
  ) {
    _scheduleLocalStatusLoad(providerId);
    final runtimeName = providerId == 'local-ollaya' ? 'Ollaya' : 'Ollama';
    final status = _localStatus;
    // A probe result only applies to the provider it was requested for.
    final matches = status.available && _localStatusProvider == providerId;
    final models = matches
        ? status.models
        : fallbackHubBotLocalDecisionModels(providerId);
    final installed = matches ? status.installedModels : const <String>[];
    final statusLabel = !matches
        ? (_loadingLocal
              ? s.t('$runtimeName 확인 중…', 'Checking $runtimeName…')
              : s.t('$runtimeName 확인 필요', '$runtimeName not checked'))
        : status.runtimeRunning
        ? s.t('$runtimeName 실행 중', '$runtimeName running')
        : status.runtimeInstalled
        ? s.t(
            '$runtimeName 설치됨 · 실행 안 됨',
            '$runtimeName installed · not running',
          )
        : s.t('$runtimeName 미설치 · 확인 필요', '$runtimeName not detected');
    return Container(
      key: const ValueKey('hubbot-decision-local-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.03),
        // Concentric: outer = inner (AppRadius.md install action) + padding + border.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.md, padding: 10),
        ),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.10)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            s.t('로컬 $runtimeName 모델', 'Local $runtimeName models'),
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            statusLabel,
            key: const ValueKey('hubbot-decision-local-status'),
            style: TextStyle(
              fontSize: 11,
              height: 1.3,
              color: cs.onSurface.withValues(alpha: 0.64),
            ),
          ),
          if (_loadingLocal) ...[
            const SizedBox(height: 6),
            const LinearProgressIndicator(minHeight: 2),
          ],
          const SizedBox(height: 4),
          for (final model in models)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          model.displayLabel,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        Text(
                          model.sizeHint.trim().isEmpty
                              ? model.id
                              : '${model.id} · ${model.sizeHint}',
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 10.5,
                            height: 1.3,
                            color: cs.onSurface.withValues(alpha: 0.6),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 6),
                  if (model.installed || installed.contains(model.id))
                    _statusChip(s.t('설치됨', 'Installed'), AppColors.emerald)
                  else
                    TextButton(
                      key: ValueKey('hubbot-decision-install-${model.id}'),
                      style: TextButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: _busy || _installingLocal
                          ? null
                          : () => _confirmInstallLocalModel(model, providerId),
                      child: _installingLocal && _installingModelId == model.id
                          ? const SizedBox(
                              width: 14,
                              height: 14,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : Text(s.t('설치', 'Install')),
                    ),
                ],
              ),
            ),
          if (status.activeInstallMessage.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              status.activeInstallMessage.trim(),
              key: const ValueKey('hubbot-decision-local-install-message'),
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 10.5,
                height: 1.3,
                color: cs.onSurface.withValues(alpha: 0.64),
              ),
            ),
          ],
        ],
      ),
    );
  }

  /// Compact, collapsible card listing the hub's public default guidelines.
  ///
  /// Shown only when `GET /hubbot/config` advertises `default_guidelines` so
  /// older hubs keep the 운영 옵션 card unchanged.
  Widget _buildDefaultGuidelinesCard(
    List<HubBotDefaultGuideline> guidelines,
    AppStrings s,
    ColorScheme cs,
    BuildContext context,
  ) {
    return Container(
      key: const ValueKey('hubbot-default-guidelines-card'),
      width: double.infinity,
      decoration: BoxDecoration(
        color: cs.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(AppRadius.card),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.10),
          width: 0.8,
        ),
      ),
      child: Theme(
        data: Theme.of(context).copyWith(
          dividerColor: Colors.transparent,
        ),
        child: ExpansionTile(
          key: const ValueKey('hubbot-default-guidelines-tile'),
          tilePadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
          childrenPadding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
          visualDensity: VisualDensity.compact,
          shape: const Border(),
          collapsedShape: const Border(),
          title: Text(
            s.t(
              '기본 탑재 운영 지침 (공용 · ${guidelines.length}개)',
              'Built-in guidelines (shared · ${guidelines.length})',
            ),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              height: 1.25,
            ),
          ),
          subtitle: Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text(
              s.t(
                '허브가 기본으로 따르는 공용 규칙입니다.',
                'Shared rules the hub follows by default.',
              ),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11,
                height: 1.3,
                color: cs.onSurface.withValues(alpha: 0.62),
              ),
            ),
          ),
          children: [
            for (final guideline in guidelines)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      guideline.label,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        height: 1.3,
                      ),
                    ),
                    if (guideline.rule.trim().isNotEmpty &&
                        guideline.rule.trim() != guideline.label) ...[
                      const SizedBox(height: 2),
                      Text(
                        guideline.rule.trim(),
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11,
                          height: 1.35,
                          color: cs.onSurface.withValues(alpha: 0.72),
                        ),
                      ),
                    ],
                    if (guideline.category.trim().isNotEmpty ||
                        guideline.tags.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        children: [
                          if (guideline.category.trim().isNotEmpty)
                            _statusChip(
                              guideline.category.trim(),
                              AppColors.emerald,
                            ),
                          for (final tag in guideline.tags.take(3))
                            _statusChip(tag, AppColors.violet),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _sectionTitle(String text, ColorScheme cs) {
    return Text(
      text,
      style: TextStyle(
        fontSize: 12,
        fontWeight: FontWeight.w700,
        letterSpacing: -0.1,
        color: cs.onSurface.withValues(alpha: 0.78),
      ),
    );
  }

  /// Crisp saved/unsaved status row shown under an API key field so users
  /// always know whether a key is stored on the hub. "저장됨" is emerald,
  /// "미저장" is amber (AA in both themes via the AppColors text variants).
  Widget _buildKeyStatusRow({
    required Key key,
    required AppStrings s,
    required bool isDark,
    required bool saved,
    required String hint,
  }) {
    final color = saved
        ? (isDark ? AppColors.emerald : AppColors.emeraldLightText)
        : AppColors.amberTextFor(isDark ? Brightness.dark : Brightness.light);
    final label = saved
        ? (hint.trim().isEmpty
              ? s.t('키 저장됨 · 새 키 입력 시 교체', 'Key saved · enter a new key to replace')
              : s.t(
                  '키 저장됨 (${hint.trim()}) · 새 키 입력 시 교체',
                  'Key saved (${hint.trim()}) · enter a new key to replace',
                ))
        : s.t('키 미저장 · API 키를 입력하세요', 'Key not saved · enter an API key');
    return Text(
      key: key,
      label,
      style: TextStyle(
        fontSize: 11,
        fontWeight: FontWeight.w600,
        height: 1.35,
        color: color,
      ),
    );
  }

  Widget _statusChip(String label, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(AppRadius.pill),
        border: Border.all(color: color.withValues(alpha: 0.36)),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }
}
