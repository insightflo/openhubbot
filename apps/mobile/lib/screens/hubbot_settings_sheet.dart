import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../models/hubbot_provider_logic.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/hubbot_provider_icon.dart';
import 'hubbot_ops_sheet.dart';
import 'hubbot_settings/model_picker_field.dart';

part 'hubbot_settings/providers_tab.dart';
part 'hubbot_settings/provider_detail_view.dart';
part 'hubbot_settings/models_tab.dart';
part 'hubbot_settings/options_tab.dart';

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

  /// Hard lifetime cap for one auth polling flow (~10 minutes at 2s).
  static const int maxAuthPollAttempts = 300;

  /// Pure cap predicate shared by the timer and focused unit tests.
  static bool hasReachedAuthPollCap(int attempts) =>
      attempts >= maxAuthPollAttempts;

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
  late final TextEditingController _detailModelCtrl;
  late final TextEditingController _providerSearchCtrl;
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
  late final TextEditingController _frontierModelCtrl;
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

  /// `null`: the hub does not know this setting, so it is not shown.
  bool? _worksAlone;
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

  /// Optional 심화 모델 (frontier) provider id; `none` disables the slot.
  String _frontierProvider = 'none';

  /// Frontier reasoning effort: one of [kHubBotReasoningLevels], resolved
  /// against the same model-aware levels as the primary slot (default `high`).
  String _frontierReasoningEffort = 'high';

  /// Models fetched by the models-tab pickers, keyed by slot then provider.
  /// Carries additive per-model `reasoning_levels` so both Fast and Frontier
  /// render identical model-aware chips without duplicating fetches.
  final Map<String, Map<String, List<HubBotProviderModelOption>>>
  _fetchedModelsBySlot =
      <String, Map<String, List<HubBotProviderModelOption>>>{};

  /// Set when the user asks to wipe the saved frontier API key.

  /// Default web search provider: `firecrawl` (default) | `tavily`.
  String _webSearchProvider = 'firecrawl';

  /// Set when the user asks to wipe the saved Firecrawl / Tavily API key.
  bool _clearFirecrawlKey = false;
  bool _clearTavilyKey = false;

  /// Guardrail 3: saving stays disabled until the initial `/api/hubbot/config`
  /// load has succeeded, so blank/default state can never overwrite server
  /// configuration.
  bool _configLoaded = false;

  /// Guardrail 9: dirty tracking split per scope so saving one tab/detail never
  /// lets `_applyConfig` clobber unsaved edits in another scope.
  bool _modelsDirty = false;

  /// Tracks explicit edits to the primary provider/model only. Kept separate
  /// from [_modelsDirty] so saving fallback/frontier/reasoning never re-sends
  /// primary `provider` / `model` and silently overwrites what another tab
  /// just applied.
  bool _primaryModelDirty = false;
  bool _opsDirty = false;
  final Set<String> _dirtyScopes = <String>{};

  /// Providers whose vault credential was saved in this sheet session.
  final Set<String> _savedCredentialProviders = <String>{};

  /// Active top-level tab: `providers` | `models` | `ops`.
  String _tab = 'models';

  /// Drill-down target inside the 제공자 tab (`null` = master list).
  String? _detailProviderId;

  /// Provider whose controllers are currently loaded in the detail draft.
  String? _detailDraftProviderId;

  /// Guardrail 2: frontier base URL ships only after an explicit edit/clear.

  /// Provider whose login / credential panel is open in the 제공자 card.
  String? _expandedProvider;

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

  String? _feedback;
  bool _feedbackIsError = false;

  Timer? _pollTimer;
  int _pollAttempts = 0;
  String? _pollFlowId;
  HubBotAuthFlow? _flow;
  String _authProvider = 'chatgpt-sub';

  List<HubBotProviderSpec> _providers = const [];
  List<HubBotCliStatus> _cliStatus = const [];

  HubController get _controller => widget.controller;

  bool get _busy =>
      _saving || _testing || _resetting || _startingAuth || _polling;

  /// Allows part-file extensions to trigger a rebuild.
  void _setSheetState(VoidCallback fn) => setState(fn);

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
    _detailModelCtrl = TextEditingController();
    _providerSearchCtrl = TextEditingController();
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
    _frontierModelCtrl = TextEditingController();
    _firecrawlApiKeyCtrl = TextEditingController();
    _tavilyApiKeyCtrl = TextEditingController();
    _telegramTokenCtrl = TextEditingController();
    _telegramChatIdsCtrl = TextEditingController();
    _applyConfig(_controller.hubBotConfig);
    _flow = _controller.hubBotAuthFlow;
    // A login that is still waiting reopens inside its provider detail view.
    if (_flow?.isPending == true) {
      _tab = 'providers';
      _detailProviderId = _flowProviderId;
      _expandedProvider = _flowProviderId;
    }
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
    _detailModelCtrl.dispose();
    _providerSearchCtrl.dispose();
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
    _frontierModelCtrl.dispose();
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
  bool _isCliSubscription(String id) {
    final normalized = _normalizeProviderId(id).toLowerCase();
    if (kHubBotCliSubscriptionIds.contains(normalized)) return true;
    for (final spec in _providers) {
      if (hubBotProviderDisplayKey(spec.id) ==
          hubBotProviderDisplayKey(normalized)) {
        return hubBotIsCliSubscriptionProvider(spec);
      }
    }
    return false;
  }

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
    if (_savedCredentialProviders.contains(id)) {
      return (status: 'connected', hint: s.t('키 저장됨', 'Key saved'));
    }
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

  /// `true` when THIS provider has a saved credential (active or vaulted).
  /// Never inferred from another primary provider's key: a global
  /// `has_api_key` on the 주 모델 must not mark every API-key provider saved.
  bool _providerKeySaved(String id, AppStrings s) {
    if (_savedCredentialProviders.contains(id)) return true;
    for (final spec in _providers) {
      if (_normalizeProviderId(spec.id) != id) continue;
      if (spec.connectionHint.trim().isNotEmpty) return true;
      if (_isApiKeyProvider(id) && spec.connectionStatus == 'connected') {
        return true;
      }
    }
    final cfg = _controller.hubBotConfig;
    if (_normalizeProviderId(cfg.provider) == id && cfg.apiKeySet) {
      return true;
    }
    return _connectionOf(id, s).status == 'connected';
  }

  /// Masked hint for THIS provider's saved key, safe to show.
  String _providerKeyHint(String id) {
    for (final spec in _providers) {
      if (_normalizeProviderId(spec.id) == id &&
          spec.connectionHint.trim().isNotEmpty) {
        return spec.connectionHint.trim();
      }
    }
    final cfg = _controller.hubBotConfig;
    final hint = cfg.apiKeyHint.trim();
    if (hint.isNotEmpty &&
        _normalizeProviderId(cfg.provider) == id &&
        cfg.apiKeySet) {
      return hint;
    }
    return '';
  }

  /// Decision providers that reuse the provider tab's vault credential.
  static const Map<String, String> _kDecisionVaultProvider = <String, String>{
    'openai-nano': 'openai',
    'anthropic-haiku': 'anthropic',
    'google-flash-lite': 'gemini',
    'zai-flash': 'zai',
    'local-ollama': 'ollama',
    'custom-openai': 'openai-compat',
  };

  String? _decisionVaultProviderFor(String id) =>
      _kDecisionVaultProvider[id.trim()];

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
    final options = _slotProviderOptions('primary', include: _primaryProvider);
    if (!options.any((option) => option.id == id)) return;
    setState(() {
      final changed = _primaryProvider != id;
      _primaryProvider = id;
      _modelsDirty = true;
      if (changed) _primaryModelDirty = true;
      if (!changed) return;
      if (_expandedProvider != null && _expandedProvider != id) {
        _expandedProvider = null;
      }
      if (id == 'ocx-proxy') {
        _applyOcxProxyDefaults(force: true);
      } else if (_isApiKeyProvider(id)) {
        final spec = _apiProviderSpec(id);
        _modelCtrl.text = spec.defaultModel;
      } else if (id != 'oauth-bearer') {
        _modelCtrl.text = _serverDefaultModel(id);
      }
    });
  }

  /// Opens (or closes) a provider's login / credential panel right under its
  /// row and scrolls it into view. Picking another provider also makes it
  /// the 주 모델 candidate, and a CLI subscription that is not connected yet
  /// starts its login flow at once, so the device / paste code appears in
  /// the visible panel instead of somewhere below the fold.
  /// Switches to the 제공자 tab from the 모델 설정 summary.
  void _goToProvidersTab() {
    setState(() {
      _tab = 'providers';
      _detailProviderId = null;
      _detailDraftProviderId = null;
      _expandedProvider = null;
    });
  }

  /// Connected LLM providers for a model slot (Guardrail: connected-only,
  /// non-LLM ids excluded, CLI-only excluded in frontier/fallback, stored id
  /// preserved, google display-mapped to gemini while keeping stored value).
  List<({String id, String label})> _slotProviderOptions(
    String slot, {
    String? include,
  }) {
    final specs = hubBotConnectedLlmProviders(
      _controller.hubBotConfig,
      forSlot: slot,
      includeProviderId: include,
    );
    return [
      for (final spec in specs)
        (id: spec.id, label: spec.displayLabel),
    ];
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
    final detailId = _tab == 'providers' ? _detailProviderId : null;
    var llmApplied = false;
    setState(() {
      if (detailId != null) {
        // Provider drill-down: only touch the visible detail draft. The
        // Models-tab controllers and decision fields stay untouched.
        final normalized = _normalizeProviderId(detailId);
        if (normalized == 'decision') {
          if (decision &&
              _decisionProviderOptions.any(
                (spec) => spec.id == _kOpenCodeProviderId,
              )) {
            _decisionProvider = _kOpenCodeProviderId;
            final spec = _decisionProviderSpec(_kOpenCodeProviderId);
            _decisionModelCtrl.text = spec.defaultModel;
            _decisionBaseUrlCtrl.text = spec.defaultBaseUrl;
            _markDetailDirty('decision');
          }
        } else if (normalized == _kOpenCodeProviderId && llm) {
          final spec = _apiProviderSpec(_kOpenCodeProviderId);
          _baseUrlCtrl.text = spec.baseUrl;
          _detailModelCtrl.text = spec.defaultModel;
          _markDetailDirty(normalized);
          llmApplied = true;
        }
        return;
      }
      // Models tab: apply only the fields `_saveModels` persists.
      if (llm &&
          _apiProviderOptions.any(
            (spec) => spec.id == _kOpenCodeProviderId,
          )) {
        final spec = _apiProviderSpec(_kOpenCodeProviderId);
        final changed =
            _primaryProvider != _kOpenCodeProviderId ||
            _modelCtrl.text.trim() != spec.defaultModel;
        _primaryProvider = _kOpenCodeProviderId;
        _modelsDirty = true;
        if (changed) _primaryModelDirty = true;
        _expandedProvider = _kOpenCodeProviderId;
        _modelCtrl.text = spec.defaultModel;
        llmApplied = true;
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
      _markDetailDirty('decision');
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
    if (_decisionVaultProviderFor(_effectiveDecisionProvider()) == null) {
      final baseUrl = _decisionBaseUrlCtrl.text.trim();
      if (baseUrl.isNotEmpty) override['decision_base_url'] = baseUrl;
      final key = _decisionApiKeyCtrl.text.trim();
      if (key.isNotEmpty) override['decision_api_key'] = key;
    }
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

  void _clearAllDirty() {
    _modelsDirty = false;
    _primaryModelDirty = false;
    _opsDirty = false;
    _dirtyScopes.clear();
  }

  void _markModelsDirty() {
    _modelsDirty = true;
  }

  void _markOpsDirty() {
    _opsDirty = true;
  }

  void _markDetailDirty(String id) {
    if (id.trim().isEmpty) return;
    _dirtyScopes.add('providerDetail:${id.trim()}');
  }

  /// Applies server config to every scope that is NOT dirty. A saved scope's
  /// dirty flag is cleared by its caller first, so only that scope refreshes
  /// while unsaved edits in the other tabs/detail drafts survive.
  void _applyConfig(HubBotConfig cfg, {bool force = false}) {
    _providers = cfg.providers;
    _cliStatus = cfg.cliStatus;
    _decisionProviders = cfg.decisionProviders.isEmpty
        ? kFallbackHubBotDecisionProviders
        : cfg.decisionProviders;
    _decisionStats = cfg.decisionStats;

    final providerId = _normalizeProviderId(cfg.provider);
    final authOptions = _authProviderOptions;
    if (providerId.isNotEmpty &&
        authOptions.any(
          (p) =>
              hubBotProviderDisplayKey(p.id) ==
              hubBotProviderDisplayKey(providerId),
        )) {
      _authProvider = providerId;
    }

    final opsDirty = !force && _opsDirty;
    final decisionDirty =
        !force && _dirtyScopes.contains('providerDetail:decision');
    final webDirty =
        !force && _dirtyScopes.contains('providerDetail:web-search');
    final modelsDirty = !force && _modelsDirty;
    final primaryDirty = !force && _primaryModelDirty;
    final draftId = _detailDraftProviderId;
    final draftDirty =
        draftId != null && _dirtyScopes.contains('providerDetail:$draftId');

    if (!opsDirty) {
      _confirmBeforeAction = cfg.confirmBeforeAction;
      _worksAlone = cfg.worksAlone;
      _autoWelcome = cfg.autoWelcome;
      _proactiveWatchdog = cfg.proactiveWatchdog;
      _stallThresholdCtrl.text = '${cfg.stallThresholdMinutes}';
      _userTimezoneCtrl.text = cfg.userTimezone;
      _systemPromptCtrl.text = cfg.systemPrompt;
    }
    if (!decisionDirty) {
      _decisionMode = cfg.decisionMode.trim().isEmpty
          ? 'off'
          : cfg.decisionMode;
      _decisionProvider = cfg.decisionProvider.trim().isEmpty
          ? 'none'
          : cfg.decisionProvider.trim();
      _decisionConfidenceThreshold = cfg.decisionConfidenceThreshold;
      _decisionModelCtrl.text = cfg.decisionModel;
      _decisionBaseUrlCtrl.text = cfg.decisionBaseUrl;
      _decisionApiKeyCtrl.clear();
    }
    if (!webDirty) {
      _webSearchProvider = normalizeHubBotWebSearchProvider(
        cfg.webSearchProvider,
      );
      _firecrawlApiKeyCtrl.clear();
      _tavilyApiKeyCtrl.clear();
      _clearFirecrawlKey = false;
      _clearTavilyKey = false;
    }
    if (!modelsDirty) {
      _reasoningEffort = cfg.normalizedReasoningEffort;
      _fallbackEntries = List<HubBotFallbackEntry>.of(cfg.fallbackModels);
      _resetFallbackEditor();
      _frontierProvider = cfg.isFrontierActive
          ? cfg.frontierProvider.trim()
          : 'none';
      _frontierModelCtrl.text = cfg.frontierModel;
      _frontierReasoningEffort = _normalizedFrontierEffort(
        cfg.frontierReasoningEffort,
      );
    }
    // Primary provider/model hydration is independent from the other Models-tab
    // fields: a provider-detail save or reload always refreshes it unless the
    // user has an explicit unsaved primary edit.
    if (!primaryDirty) {
      final stored = cfg.provider.trim();
      if (stored.isNotEmpty && stored.toLowerCase() != 'none') {
        // Guardrail 4: never overwrite a stored/unknown provider id with the
        // first API provider. `google` stays `google`; only display/filter
        // maps it to `gemini`.
        _primaryProvider = _normalizeProviderId(stored);
      } else if (_primaryProvider.trim().isEmpty ||
          _primaryProvider == 'none') {
        final apiOptions = _apiProviderOptions;
        _primaryProvider = apiOptions.isEmpty ? 'openai' : apiOptions.first.id;
      }
      _modelCtrl.text = cfg.model;
    }

    if (draftId != null && !draftDirty) {
      _fillProviderDetailControllers(draftId, cfg);
    } else if (!draftDirty && _detailProviderId == null) {
      _baseUrlCtrl.text = cfg.baseUrl;
      _apiKeyCtrl.clear();
      _oauthTokenCtrl.clear();
      _gatewayTokenCtrl.clear();
      _oauthRefreshUrlCtrl.text = cfg.oauthRefreshUrl;
      _detailModelCtrl.text = cfg.model;
    }

    if (force) _clearAllDirty();
  }

  Future<void> _refreshConfig() async {
    final client = _controller.client;
    if (client == null) {
      if (mounted) setState(() => _configLoaded = false);
      return;
    }
    bool loaded;
    try {
      // Only a successful config fetch may unlock saving. Auxiliary status or
      // auth checks must never make the sheet look loadable.
      loaded = await _controller.refreshHubBotConfig();
    } catch (_) {
      loaded = false;
    }
    if (!loaded) {
      if (mounted) setState(() => _configLoaded = false);
      return;
    }
    if (!mounted) return;
    setState(() {
      _configLoaded = true;
      _applyConfig(_controller.hubBotConfig);
      _flow = _controller.hubBotAuthFlow ?? _flow;
      if (_tab == 'providers' && _detailProviderId != null) {
        _detailDraftProviderId = _detailProviderId;
      }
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
      _pollAttempts = 0;
      _pollFlowId = null;
      return;
    }
    if (_pollTimer != null) return;
    if (_pollFlowId != flow.flowId) {
      _pollFlowId = flow.flowId;
      _pollAttempts = 0;
    }
    _pollTimer = Timer.periodic(_pollInterval, (_) => _onPollTimerTick());
  }

  void _onPollTimerTick() {
    if (_polling) return;
    if (HubBotSettingsSheet.hasReachedAuthPollCap(_pollAttempts)) {
      _stopPollingForTimeout();
      return;
    }
    _pollAttempts++;
    _pollAuth();
  }

  void _stopPollingForTimeout() {
    _pollTimer?.cancel();
    _pollTimer = null;
    if (!mounted) return;
    _setFeedback(
      AppStrings.of(context, _controller).t(
        '인증 확인 시간이 초과되었습니다. 다시 시도해 주세요.',
        'Authorization timed out. Please try again.',
      ),
      isError: true,
    );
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
      _pollAttempts = 0;
      _pollFlowId = flow.flowId;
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
      } else if (HubBotSettingsSheet.hasReachedAuthPollCap(_pollAttempts)) {
        _stopPollingForTimeout();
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
      _pollAttempts = 0;
      _pollFlowId = null;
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
    return parsed.clamp(5, 240);
  }

  /// Provider-detail test override: probes exactly the unsaved values shown in
  /// the active drill-down view (provider, model, endpoint, key/token).
  Map<String, dynamic> _buildTestOverrideForProvider(String id) {
    final normalized = _normalizeProviderId(id);
    final wire = hubBotWireProviderId(normalized);
    final override = <String, dynamic>{'provider': wire};
    final model = _detailModelCtrl.text.trim();
    if (model.isNotEmpty) override['model'] = model;
    if (_isCliSubscription(normalized)) return override;
    final baseUrl = _baseUrlCtrl.text.trim();
    if (baseUrl.isNotEmpty) override['base_url'] = baseUrl;
    if (wire == 'oauth-bearer' || wire == 'ocx-proxy') {
      final token =
          (wire == 'ocx-proxy' ? _gatewayTokenCtrl : _oauthTokenCtrl).text
              .trim();
      if (token.isNotEmpty) override['oauth_token'] = token;
    } else {
      final key = _apiKeyCtrl.text.trim();
      if (key.isNotEmpty) override['api_key'] = key;
    }
    return override;
  }

  /// LLM provider-detail body for `PUT /hubbot/config`: shaped by provider
  /// kind (API key, OAuth bearer token, local OpenCodex gateway, or a vendor
  /// CLI login). Saving a provider detail activates/updates the primary brain.
  Map<String, dynamic> _providerDetailUpdateBody(String id) {
    final normalized = _normalizeProviderId(id);
    if (normalized == 'ocx-proxy') _applyOcxProxyDefaults();
    final wire = hubBotWireProviderId(normalized);
    final body = <String, dynamic>{
      'mode': 'autonomous',
      'provider': wire,
      'auth_type': _isApiKeyProvider(normalized) ? 'api_key' : 'subscription',
      'model': _detailModelCtrl.text.trim(),
    };
    if (_isCliSubscription(normalized)) return body;
    if (wire == 'ocx-proxy') {
      final base = _baseUrlCtrl.text.trim();
      body['base_url'] = base.isEmpty ? _kOcxProxyDefaultBaseUrl : base;
      final token = _gatewayTokenCtrl.text.trim();
      if (token.isNotEmpty) body['oauth_token'] = token;
      return body;
    }
    body['base_url'] = _baseUrlCtrl.text.trim();
    if (wire == 'oauth-bearer') {
      body['oauth_refresh_url'] = _oauthRefreshUrlCtrl.text.trim();
      final token = _oauthTokenCtrl.text.trim();
      if (token.isNotEmpty) body['oauth_token'] = token;
    } else {
      final key = _apiKeyCtrl.text.trim();
      if (key.isNotEmpty) body['api_key'] = key;
    }
    return body;
  }

  Future<void> _saveProviderDetail(String id) async {
    final s = AppStrings.of(context, _controller);
    final scope = 'providerDetail:$id';
    Map<String, dynamic> body;
    if (id == 'web-search') {
      // Guardrail 6: web search detail NEVER sends `provider`.
      body = _webSearchUpdateBody();
    } else if (id == 'decision') {
      // Guardrail 6: decision detail NEVER sends `provider`.
      body = _decisionUpdateBody();
    } else {
      // Guardrail 7: only the provider detail guards blank custom endpoint /
      // model; the 모델 설정 tab never enforces this.
      final normalized = _normalizeProviderId(id);
      if (normalized == 'openai-compat' &&
          (_baseUrlCtrl.text.trim().isEmpty ||
              _detailModelCtrl.text.trim().isEmpty)) {
        _setFeedback(
          s.t(
            'Custom OpenAI 호환은 Base URL과 모델을 모두 입력해야 저장할 수 있습니다.',
            'Custom OpenAI compatible needs both a Base URL and a model.',
          ),
          isError: true,
        );
        return;
      }
      body = _providerDetailUpdateBody(id);
    }
    setState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final cfg = await _controller.saveHubBotConfig(body);
      if (!mounted) return;
      setState(() {
        _dirtyScopes.remove(scope);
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

  /// Guardrail 8: `'models'` save sends ONLY provider, model,
  /// reasoning_effort, frontier and fallback fields. Primary base_url,
  /// api_key, auth_type, decision, web search and ops fields are omitted.
  Future<void> _saveModels() async {
    final s = AppStrings.of(context, _controller);
    if (!_commitFallbackEditor()) return;
    setState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final cfg = _controller.hubBotConfig;
      final body = <String, dynamic>{
        'reasoning_effort': _reasoningEffortForSave,
        ..._frontierUpdateBody(),
      };
      if (_primaryModelDirty) {
        body['provider'] = hubBotWireProviderId(_primaryProvider);
        body['model'] = _modelCtrl.text.trim();
      }
      final firstActive = _fallbackEntries.any((entry) => entry.isActive)
          ? _fallbackEntries.firstWhere((entry) => entry.isActive)
          : null;
      final previousFirst = cfg.fallbackModels.isNotEmpty
          ? cfg.fallbackModels.first.provider.trim()
          : cfg.fallbackProvider.trim();
      final normalizedPrevious = previousFirst.isEmpty
          ? 'none'
          : previousFirst;
      final firstChanged =
          (firstActive?.provider.trim() ?? 'none') != normalizedPrevious;
      body.addAll(
        cfg.toFallbackChainUpdateJson(
          _fallbackEntries,
          firstChanged ? 'inherit' : cfg.fallbackCredentialMode,
        ),
      );
      final savedCfg = await _controller.saveHubBotConfig(body);
      if (!mounted) return;
      setState(() {
        _modelsDirty = false;
        _primaryModelDirty = false;
        _applyConfig(savedCfg);
      });
      _setFeedback(s.t('허브봇 설정을 저장했습니다.', 'HubBot settings saved.'));
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  /// Dedicated `'ops'` save intent: ONLY ops/timezone/system-prompt fields.
  Future<void> _saveOps() async {
    final s = AppStrings.of(context, _controller);
    setState(() {
      _saving = true;
      _feedback = null;
    });
    try {
      final body = <String, dynamic>{
        'confirm_before_action': _confirmBeforeAction,
        if (_worksAlone != null)
          'action_autonomy': _worksAlone! ? 'operator' : 'ask_each',
        'auto_welcome': _autoWelcome,
        'proactive_watchdog': _proactiveWatchdog,
        'stall_threshold_minutes': _stallThresholdMinutes(),
        'user_timezone': _userTimezoneCtrl.text.trim(),
        'system_prompt_extra': _systemPromptCtrl.text.trim(),
      };
      final cfg = await _controller.saveHubBotConfig(body);
      if (!mounted) return;
      setState(() {
        _opsDirty = false;
        _applyConfig(cfg);
      });
      _setFeedback(
        s.t('운영 설정을 저장했습니다.', 'Operating settings saved.'),
      );
    } catch (e) {
      if (!mounted) return;
      _setFeedback(e.toString(), isError: true);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _save() async {
    if (!_configLoaded) {
      _setFeedback(
        AppStrings.of(context, _controller).t(
          '설정을 불러온 뒤 저장할 수 있습니다.',
          'Wait for settings to finish loading before saving.',
        ),
        isError: true,
      );
      return;
    }
    if (_tab == 'providers') {
      final id = _detailProviderId;
      if (id == null) return;
      await _saveProviderDetail(id);
      return;
    }
    if (_tab == 'ops') {
      await _saveOps();
      return;
    }
    await _saveModels();
  }

  Future<void> _testProviderDetail(String id) async {
    final s = AppStrings.of(context, _controller);
    if (id == 'decision') {
      await _testDecision();
      return;
    }
    if (id == 'web-search') {
      _setFeedback(
        s.t(
          '웹 검색은 저장 후 허브봇이 자동으로 확인합니다.',
          'Web search is verified by HubBot after saving.',
        ),
      );
      return;
    }
    setState(() {
      _testing = true;
      _feedback = null;
    });
    try {
      final result = await _controller.testHubBotConnection(
        override: _buildTestOverrideForProvider(id),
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
    if (!_configLoaded) {
      _setFeedback(
        AppStrings.of(context, _controller).t(
          '설정을 불러온 뒤 초기화할 수 있습니다.',
          'Wait for settings to finish loading before resetting.',
        ),
        isError: true,
      );
      return;
    }
    final s = AppStrings.of(context, _controller);
    final approved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        key: const ValueKey('hubbot-reset-confirm-dialog'),
        title: Text(s.t('허브봇 설정 초기화', 'Reset HubBot settings')),
        content: Text(
          s.t(
            '저장된 제공자·모델·운영 설정을 모두 기본 모드(무키)로 되돌립니다. 계속할까요?',
            'This resets saved providers, models and operating settings to the built-in keyless mode. Continue?',
          ),
        ),
        actions: [
          TextButton(
            key: const ValueKey('hubbot-reset-cancel'),
            onPressed: () => Navigator.of(dialogContext).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('hubbot-reset-confirm'),
            onPressed: () => Navigator.of(dialogContext).pop(true),
            child: Text(s.t('초기화', 'Reset')),
          ),
        ],
      ),
    );
    if (approved != true) return;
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
        _detailProviderId = null;
        _detailDraftProviderId = null;
        _applyConfig(cfg, force: true);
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
    final inDetail = _tab == 'providers' && _detailProviderId != null;

    return AppSheetSafeArea(
      child: PopScope(
        // Guardrail 12: system back inside a provider detail returns to the
        // 제공자 master list instead of closing the whole sheet.
        canPop: !inDetail,
        onPopInvokedWithResult: (didPop, result) {
          if (didPop) return;
          if (_tab == 'providers' && _detailProviderId != null) {
            setState(() => _detailProviderId = null);
          }
        },
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(context).height * 0.92,
          ),
          child: LayoutBuilder(
            builder: (context, constraints) {
              final isCompact = constraints.maxHeight < 360;
              final body = _buildUnifiedBody(context, s, cs, isDark);
              final footer = _buildFooterSection(s, cs);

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
                      _buildTabBar(s, cs, isDark),
                      const SizedBox(height: 10),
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
                    _buildTabBar(s, cs, isDark),
                    const SizedBox(height: 10),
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
          onPressed: () => Navigator.of(context).pop(),
          icon: const Icon(Icons.close_rounded, size: 20),
        ),
      ],
    );
  }

  /// Clean 3-tab bar: 제공자 / 모델 설정 / 운영 동작.
  ///
  /// The 운영 동작 tab also carries `hubbot-options-toggle` on its inner
  /// InkWell so older tests and deep links that tap the options toggle land on
  /// the dedicated ops tab.
  Widget _buildTabBar(AppStrings s, ColorScheme cs, bool isDark) {
    final accent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    Widget tab({
      required String id,
      required String label,
      required bool selected,
      required VoidCallback onTap,
      Key? innerKey,
    }) {
      final ink = InkWell(
        key: innerKey,
        borderRadius: BorderRadius.circular(AppRadius.pill),
        onTap: _busy ? null : onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Center(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 8),
              child: Text(
                label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: selected ? FontWeight.w700 : FontWeight.w600,
                  color: selected
                      ? accent
                      : cs.onSurface.withValues(alpha: 0.66),
                ),
              ),
            ),
          ),
        ),
      );
      return Expanded(
        child: KeyedSubtree(
          key: ValueKey('hubbot-settings-tab-$id'),
          child: Container(
            margin: const EdgeInsets.symmetric(horizontal: 2),
            decoration: BoxDecoration(
              color: selected
                  ? AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12)
                  : cs.onSurface.withValues(alpha: 0.04),
              borderRadius: BorderRadius.circular(AppRadius.pill),
              border: Border.all(
                color: selected
                    ? (isDark ? AppColors.teal : AppColors.lightTeal)
                    : cs.onSurface.withValues(alpha: 0.10),
                width: selected ? 1.2 : 0.8,
              ),
            ),
            child: ink,
          ),
        ),
      );
    }

    return Container(
      key: const ValueKey('hubbot-settings-tabbar'),
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.03),
        borderRadius: BorderRadius.circular(AppRadius.pill),
        border: Border.all(
          color: cs.onSurface.withValues(alpha: 0.08),
          width: 0.8,
        ),
      ),
      child: Row(
        children: [
          tab(
            id: 'providers',
            label: s.t('제공자', 'Providers'),
            selected: _tab == 'providers',
            onTap: () => setState(() {
              _tab = 'providers';
              _detailProviderId = null;
            }),
          ),
          tab(
            id: 'models',
            label: s.t('모델 설정', 'Models'),
            selected: _tab == 'models',
            onTap: () => setState(() {
              _tab = 'models';
              _detailProviderId = null;
            }),
          ),
          tab(
            id: 'ops',
            label: s.t('운영 동작', 'Ops'),
            selected: _tab == 'ops',
            innerKey: const ValueKey('hubbot-options-toggle'),
            onTap: () => setState(() {
              _tab = 'ops';
              _detailProviderId = null;
            }),
          ),
        ],
      ),
    );
  }

  /// Per-tab footer. Guardrail 11: the 제공자 master list has NO bottom footer
  /// buttons; reset exists only on 운영 동작 behind an explicit confirmation.
  List<Widget> _buildFooterSection(AppStrings s, ColorScheme cs) {
    final actions = <Widget>[];
    final inDetail = _tab == 'providers' && _detailProviderId != null;
    if (_tab == 'providers') {
      if (inDetail) {
        final id = _detailProviderId!;
        final isLlmDetail = id != 'web-search' && id != 'decision';
        final saveDisabled = _busy || !_configLoaded;
        actions.add(
          OutlinedButton.icon(
            key: const ValueKey('hubbot-test-btn'),
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(48, 48),
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: _busy || !_configLoaded
                ? null
                : () => _testProviderDetail(id),
            icon: const Icon(Icons.network_check_rounded, size: 17),
            label: Text(s.t('연결 테스트', 'Test')),
          ),
        );
        actions.add(
          FilledButton.icon(
            key: const ValueKey('hubbot-save-btn'),
            style: FilledButton.styleFrom(
              minimumSize: const Size(48, 48),
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: saveDisabled ? null : _save,
            icon: const Icon(Icons.save_outlined, size: 17),
            label: Text(
              isLlmDetail
                  ? s.t('저장 · 기본 모델로 적용', 'Save · apply as primary')
                  : s.t('저장', 'Save'),
            ),
          ),
        );
      }
    } else if (_tab == 'models') {
      actions.add(
        FilledButton.icon(
          key: const ValueKey('hubbot-save-btn'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy || !_configLoaded ? null : _save,
          icon: const Icon(Icons.save_outlined, size: 17),
          label: Text(s.t('저장', 'Save')),
        ),
      );
    } else {
      actions.add(
        OutlinedButton.icon(
          key: const ValueKey('hubbot-reset-btn'),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy || !_configLoaded ? null : _reset,
          icon: const Icon(Icons.restart_alt_rounded, size: 17),
          label: Text(s.t('초기화', 'Reset')),
        ),
      );
      actions.add(
        FilledButton.icon(
          key: const ValueKey('hubbot-save-btn'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: _busy || !_configLoaded ? null : _save,
          icon: const Icon(Icons.save_outlined, size: 17),
          label: Text(s.t('저장', 'Save')),
        ),
      );
    }
    final hasFeedback = _feedback != null && _feedback!.trim().isNotEmpty;
    if (actions.isEmpty && !hasFeedback) return const <Widget>[];
    return <Widget>[
      if (actions.isNotEmpty) ...[
        const Divider(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: actions,
        ),
      ],
      if (hasFeedback) ...[
        const SizedBox(height: 6),
        _buildFeedback(
          Theme.of(context).brightness == Brightness.dark,
        ),
      ],
    ];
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

  /// One scroll body per active tab (or provider drill-down).
  Widget _buildUnifiedBody(
    BuildContext context,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final Widget child;
    if (_tab == 'providers') {
      final detailId = _detailProviderId;
      child = detailId != null
          ? _buildProviderDetailView(detailId, s, cs, isDark)
          : _buildProvidersTab(s, cs, isDark);
    } else if (_tab == 'ops') {
      child = _buildOptionsPane(context, s, cs);
    } else {
      child = Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _buildPrimaryCard(s, cs, isDark),
          const SizedBox(height: 12),
          _buildFrontierCard(s, cs, isDark),
          const SizedBox(height: 12),
          _buildFallbackCard(s, cs, context),
        ],
      );
    }
    return KeyedSubtree(
      key: const ValueKey('hubbot-settings-body'),
      child: child,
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
}
