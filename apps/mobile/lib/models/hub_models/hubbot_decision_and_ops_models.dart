part of '../hub_models.dart';

/// Built-in decision-model catalog used when an older hub does not advertise
/// `decision_providers`.
///
/// Mirrors the broker's canonical 12-provider order (native zero-output-token
/// decision models first, then the local System-1 runtimes, the fast light
/// cloud classifiers including the OpenCode Zen free default, the local
/// OpenCodex gateway and finally the generic OpenAI-compatible options).
const List<HubBotDecisionProviderInfo> kFallbackHubBotDecisionProviders =
    <HubBotDecisionProviderInfo>[
      HubBotDecisionProviderInfo(
        id: 'jev-typesafe',
        label: 'TypeSafe Jev (Direct)',
        category: 'native_decision',
        apiStyle: 'decisions_openrouter',
        defaultBaseUrl: 'https://api.typesafe.ai/v1/systemone',
        defaultModel: 'jev-1.13.0',
        requiresApiKey: true,
        zeroOutputTokens: true,
        description: '출력 토큰 0 · 네이티브 디시전',
      ),
      HubBotDecisionProviderInfo(
        id: 'jev-openrouter',
        label: 'TypeSafe Jev',
        category: 'native_decision',
        apiStyle: 'decisions_openrouter',
        defaultBaseUrl: 'https://openrouter.ai/api/alpha/decisions',
        defaultModel: 'typesafe/jev-1.14',
        requiresApiKey: true,
        zeroOutputTokens: true,
        description: '출력 토큰 0 · 네이티브 디시전',
      ),
      HubBotDecisionProviderInfo(
        id: 'google-decision',
        label: 'Google Gemini Decision 2',
        category: 'native_decision',
        apiStyle: 'decisions_google',
        defaultBaseUrl:
            'https://generativelanguage.googleapis.com/v1beta/decisions',
        defaultModel: 'gemini-decision-2',
        requiresApiKey: true,
        zeroOutputTokens: true,
        description: '출력 토큰 0 · 네이티브 디시전',
      ),
      HubBotDecisionProviderInfo(
        id: 'local-ollaya',
        label: '로컬 Ollaya (System-1)',
        category: 'local_decision',
        apiStyle: 'decisions_openrouter',
        defaultBaseUrl: 'http://127.0.0.1:11435/v1/systemone',
        defaultModel: 'laya:multilingual',
        allowPrivateHttp: true,
        zeroOutputTokens: true,
        description: '로컬 System-1 · 출력 토큰 0 · 승인 후 설치',
      ),
      HubBotDecisionProviderInfo(
        id: 'google-flash-lite',
        label: 'Google Flash-Lite',
        category: 'fast_llm',
        apiStyle: 'openai_json',
        defaultBaseUrl:
            'https://generativelanguage.googleapis.com/v1beta/openai',
        defaultModel: 'gemini-2.5-flash-lite',
        requiresApiKey: true,
        description: '초경량 분류',
      ),
      HubBotDecisionProviderInfo(
        id: 'openai-nano',
        label: 'OpenAI GPT-5 nano',
        category: 'fast_llm',
        apiStyle: 'openai_json',
        defaultBaseUrl: 'https://api.openai.com/v1',
        defaultModel: 'gpt-5-nano',
        requiresApiKey: true,
        description: '초경량 분류',
      ),
      HubBotDecisionProviderInfo(
        id: 'anthropic-haiku',
        label: 'Anthropic Haiku',
        category: 'fast_llm',
        apiStyle: 'anthropic_json',
        defaultBaseUrl: 'https://api.anthropic.com/v1',
        defaultModel: 'claude-haiku-4-5',
        requiresApiKey: true,
        description: '초경량 분류',
      ),
      HubBotDecisionProviderInfo(
        id: 'zai-flash',
        label: 'Z.AI Flash',
        category: 'fast_llm',
        apiStyle: 'openai_json',
        defaultBaseUrl: 'https://api.z.ai/api/paas/v4',
        defaultModel: 'glm-5.3-flash',
        requiresApiKey: true,
        description: '초경량 분류',
      ),
      HubBotDecisionProviderInfo(
        id: 'opencode',
        label: 'OpenCode Zen (무료)',
        category: 'fast_llm',
        apiStyle: 'openai_json',
        defaultBaseUrl: 'https://opencode.ai/zen/v1',
        defaultModel: 'jev-1.13-free',
        description: '무료 기본 디시전 · 키 없이 시작',
      ),
      HubBotDecisionProviderInfo(
        id: 'ocx-proxy',
        label: 'OpenCodex 게이트웨이',
        category: 'local_gateway',
        apiStyle: 'openai_json',
        defaultBaseUrl: 'http://127.0.0.1:8080/v1',
        defaultModel: 'google/gemini-decision-2',
        allowPrivateHttp: true,
        description: '로컬 실행 · 키 불필요',
      ),
      HubBotDecisionProviderInfo(
        id: 'local-ollama',
        label: '로컬 Ollama (/v1/systemone)',
        category: 'local_decision',
        apiStyle: 'decisions_openrouter',
        defaultBaseUrl: 'http://127.0.0.1:11434/v1/systemone',
        defaultModel: 'tev1:0.8b',
        allowPrivateHttp: true,
        zeroOutputTokens: true,
        description: '로컬 System-1 · 출력 토큰 0 · 승인 후 설치',
      ),
      HubBotDecisionProviderInfo(
        id: 'custom-openai',
        label: '직접 입력 (OpenAI 호환)',
        category: 'custom',
        apiStyle: 'openai_json',
        defaultBaseUrl: '',
        defaultModel: '',
        allowPrivateHttp: true,
        description: 'OpenAI 호환 엔드포인트 직접 지정',
      ),
    ];

/// One decision-model provider advertised by the hub (`decision_providers`).
class HubBotDecisionProviderInfo {
  const HubBotDecisionProviderInfo({
    this.id = '',
    this.label = '',
    this.category = '',
    this.apiStyle = '',
    this.defaultBaseUrl = '',
    this.defaultModel = '',
    this.requiresApiKey = false,
    this.allowPrivateHttp = false,
    this.zeroOutputTokens = false,
    this.description = '',
  });

  final String id;
  final String label;
  final String category;
  final String apiStyle;
  final String defaultBaseUrl;
  final String defaultModel;
  final bool requiresApiKey;
  final bool allowPrivateHttp;
  final bool zeroOutputTokens;
  final String description;

  bool get isLocal {
    final normalizedCategory = category.trim().toLowerCase();
    final normalizedId = id.trim().toLowerCase();
    return normalizedCategory == 'local' ||
        normalizedCategory == 'local_decision' ||
        normalizedCategory == 'local_llm' ||
        normalizedId == 'local-ollaya' ||
        normalizedId == 'local-ollama';
  }

  String get displayLabel => label.trim().isNotEmpty ? label.trim() : id;

  /// Short capability note rendered under the provider dropdown.
  String get capabilityNote {
    if (zeroOutputTokens) return '출력 토큰 0 · 네이티브 디시전';
    if (isLocal || id == 'ocx-proxy') return '로컬 실행';
    return '초경량 분류';
  }

  factory HubBotDecisionProviderInfo.fromJson(Map<String, dynamic> json) {
    return HubBotDecisionProviderInfo(
      id: _stringOrNull(json['id']) ?? '',
      label: _stringOrNull(json['label']) ?? '',
      category: _stringOrNull(json['category']) ?? '',
      apiStyle: _stringOrNull(json['api_style']) ?? '',
      defaultBaseUrl: _stringOrNull(json['default_base_url']) ?? '',
      defaultModel: _stringOrNull(json['default_model']) ?? '',
      requiresApiKey: json['requires_api_key'] == true,
      allowPrivateHttp: json['allow_private_http'] == true,
      zeroOutputTokens: json['zero_output_tokens'] == true,
      description: _stringOrNull(json['description']) ?? '',
    );
  }

  /// Parses the envelope `decision_providers` array, falling back to the
  /// built-in catalog so newer mobile builds keep the full 11-provider list on
  /// older hubs that omit the field.
  static List<HubBotDecisionProviderInfo> parseAll(dynamic raw) {
    final out = <HubBotDecisionProviderInfo>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          final parsed = HubBotDecisionProviderInfo.fromJson(
            Map<String, dynamic>.from(item),
          );
          if (parsed.id.trim().isNotEmpty) out.add(parsed);
        } else if (item is String && item.trim().isNotEmpty) {
          out.add(HubBotDecisionProviderInfo(id: item.trim()));
        }
      }
    }
    if (out.isEmpty) return kFallbackHubBotDecisionProviders;
    return List<HubBotDecisionProviderInfo>.unmodifiable(out);
  }
}

/// Privacy-safe decision-model telemetry (`decision_stats`).
///
/// Older hubs omit the envelope field and every counter stays at zero, so the
/// stats banner simply hides.
class HubBotDecisionStats {
  const HubBotDecisionStats({
    this.totalCalls = 0,
    this.fastPathHits = 0,
    this.compressedLlmHits = 0,
    this.shadowCalls = 0,
    this.localSkips = 0,
    this.abstains = 0,
    this.fallbacks = 0,
    this.avgLatencyMs = 0,
    this.estimatedTokensSaved = 0,
  });

  const HubBotDecisionStats.empty() : this();

  final int totalCalls;
  final int fastPathHits;
  final int compressedLlmHits;
  final int shadowCalls;
  final int localSkips;
  final int abstains;
  final int fallbacks;
  final int avgLatencyMs;
  final int estimatedTokensSaved;

  bool get isEmpty => totalCalls <= 0;

  factory HubBotDecisionStats.fromJson(Map<String, dynamic> json) {
    final raw = json['stats'] is Map
        ? Map<String, dynamic>.from(json['stats'] as Map)
        : json;
    return HubBotDecisionStats(
      totalCalls: _intOr(raw['total_calls'], 0),
      fastPathHits: _intOr(raw['fast_path_hits'], 0),
      compressedLlmHits: _intOr(raw['compressed_llm_hits'], 0),
      shadowCalls: _intOr(raw['shadow_calls'], 0),
      localSkips: _intOr(raw['local_skips'], 0),
      abstains: _intOr(raw['abstains'], 0),
      fallbacks: _intOr(raw['fallbacks'], 0),
      avgLatencyMs: _intOr(raw['avg_latency_ms'], 0),
      estimatedTokensSaved: _intOr(raw['estimated_tokens_saved'], 0),
    );
  }

  static HubBotDecisionStats parse(dynamic raw) {
    if (raw is Map) {
      return HubBotDecisionStats.fromJson(Map<String, dynamic>.from(raw));
    }
    return const HubBotDecisionStats.empty();
  }
}

/// Result of `POST /hubbot/decision/test`.
class HubBotDecisionTestResult {
  const HubBotDecisionTestResult({
    this.ok = false,
    this.provider = '',
    this.model = '',
    this.intent = '',
    this.localProb = 0,
    this.confidence = 0,
    this.verdict = '',
    this.latencyMs = 0,
    this.message = '',
  });

  final bool ok;
  final String provider;
  final String model;
  final String intent;
  final double localProb;
  final double confidence;
  final String verdict;
  final int latencyMs;
  final String message;

  factory HubBotDecisionTestResult.fromJson(Map<String, dynamic> json) {
    final raw = json['result'] is Map
        ? Map<String, dynamic>.from(json['result'] as Map)
        : json;
    return HubBotDecisionTestResult(
      ok: raw['ok'] == true,
      provider: _stringOrNull(raw['provider']) ?? '',
      model: _stringOrNull(raw['model']) ?? '',
      intent: _stringOrNull(raw['intent']) ?? '',
      localProb: _doubleOr(raw['local_prob'], 0),
      confidence: _doubleOr(raw['confidence'], 0),
      verdict: _stringOrNull(raw['verdict']) ?? '',
      latencyMs: _intOr(raw['latency_ms'], 0),
      message:
          _stringOrNull(raw['message']) ?? _stringOrNull(raw['error']) ?? '',
    );
  }
}

/// One allowlisted local model that can be pulled into Ollama.
class HubBotLocalDecisionModel {
  const HubBotLocalDecisionModel({
    this.id = '',
    this.label = '',
    this.sizeHint = '',
    this.installed = false,
  });

  final String id;
  final String label;
  final String sizeHint;
  final bool installed;

  String get displayLabel => label.trim().isNotEmpty ? label.trim() : id;

  factory HubBotLocalDecisionModel.fromJson(Map<String, dynamic> json) {
    return HubBotLocalDecisionModel(
      id: _stringOrNull(json['id']) ?? '',
      label: _stringOrNull(json['label']) ?? '',
      sizeHint: _stringOrNull(json['size_hint']) ?? '',
      installed: json['installed'] == true,
    );
  }

  static List<HubBotLocalDecisionModel> parseAll(dynamic raw) {
    final out = <HubBotLocalDecisionModel>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          final parsed = HubBotLocalDecisionModel.fromJson(
            Map<String, dynamic>.from(item),
          );
          if (parsed.id.trim().isNotEmpty) out.add(parsed);
        }
      }
    }
    return List<HubBotLocalDecisionModel>.unmodifiable(out);
  }
}

/// Built-in allowlisted **Ollaya** System-1 decision models
/// (`http://127.0.0.1:11435/v1/systemone`). Mirrors the broker allowlist and
/// labels verbatim.
const List<HubBotLocalDecisionModel> kFallbackHubBotOllayaModels =
    <HubBotLocalDecisionModel>[
      HubBotLocalDecisionModel(
        id: 'laya:multilingual',
        label: 'Laya Multilingual 322M · 한국어/다국어 기본',
        sizeHint: '~680MB',
      ),
      HubBotLocalDecisionModel(
        id: 'decima:agent',
        label: 'Decima Agent 321M · 에이전트 의사결정',
        sizeHint: '~1.3GB',
      ),
      HubBotLocalDecisionModel(
        id: 'largha',
        label: 'Largha 144M · 초경량 CPU',
        sizeHint: '~330MB',
      ),
      HubBotLocalDecisionModel(
        id: 'decima:small',
        label: 'Decima Small 122M · 초경량 다국어',
        sizeHint: '~500MB',
      ),
      HubBotLocalDecisionModel(
        id: 'winnow:e4b',
        label: 'Winnow E4B · 고정확도(GPU/Apple Silicon)',
        sizeHint: '~4.5GB',
      ),
      HubBotLocalDecisionModel(
        id: 'clef',
        label: 'Clef-Flash 9B · Cloudflare(GPU)',
        sizeHint: '~5.8GB',
      ),
    ];

/// Built-in allowlisted **Ollama** `/v1/systemone` decision models. Mirrors the
/// broker allowlist and labels verbatim.
const List<HubBotLocalDecisionModel> kFallbackHubBotOllamaModels =
    <HubBotLocalDecisionModel>[
      HubBotLocalDecisionModel(
        id: 'tev1:0.8b',
        label: 'Tev1 0.8B · 초경량 라우팅',
        sizeHint: '~600MB',
      ),
      HubBotLocalDecisionModel(
        id: 'tev1:4b',
        label: 'Tev1 4B · 균형 라우팅',
        sizeHint: '~2.6GB',
      ),
      HubBotLocalDecisionModel(
        id: 'pplx-decider:flash',
        label: 'Perplexity Decider Flash 4B · 고정확도',
        sizeHint: '~2.6GB',
      ),
      HubBotLocalDecisionModel(
        id: 'd1-omni',
        label: 'Liquid d1-omni 600M · 경량 보정',
        sizeHint: '~500MB',
      ),
      HubBotLocalDecisionModel(
        id: 'nimble',
        label: 'Nimble 9B · Bespoke(GPU)',
        sizeHint: '~5.5GB',
      ),
      HubBotLocalDecisionModel(
        id: 'clef-flash',
        label: 'Clef-Flash 9B · Cloudflare(GPU)',
        sizeHint: '~5.8GB',
      ),
    ];

/// Backward-compatible alias: the default local runtime is Ollama, so callers
/// that still address the catalog without a provider get Ollama's models.
const List<HubBotLocalDecisionModel> kFallbackHubBotLocalDecisionModels =
    kFallbackHubBotOllamaModels;

/// Provider-specific fallback allowlist (`local-ollaya` vs `local-ollama`).
///
/// Unknown providers default to the canonical `local-ollama` runtime so the
/// local card always offers an install target.
List<HubBotLocalDecisionModel> fallbackHubBotLocalDecisionModels(
  String providerId,
) {
  final normalized = providerId.trim().toLowerCase();
  if (normalized == 'local-ollaya' ||
      normalized == 'ollaya' ||
      normalized == 'laya') {
    return kFallbackHubBotOllayaModels;
  }
  return kFallbackHubBotOllamaModels;
}

/// Local decision-runtime probe result
/// (`GET /hubbot/decision/local-status?provider=...`).
class HubBotLocalDecisionStatus {
  const HubBotLocalDecisionStatus({
    this.available = false,
    this.provider = 'local-ollama',
    String runtime = '',
    this.runtimeInstalled = false,
    this.runtimeRunning = false,
    this.installedModels = const <String>[],
    this.recommendedModels = const <HubBotLocalDecisionModel>[],
    this.activeInstallStatus = '',
    this.activeInstallModel = '',
    this.activeInstallMessage = '',
  }) : _runtime = runtime;

  /// `false` when the hub does not implement the route (older hubs) or the
  /// probe could not be performed.
  const HubBotLocalDecisionStatus.unavailable({
    String provider = 'local-ollama',
  }) : this(provider: provider);

  final bool available;

  /// Canonical provider id this probe describes
  /// (`local-ollaya` | `local-ollama`).
  final String provider;

  final String _runtime;

  /// Runtime name (`ollaya` | `ollama`), derived from [provider] when the hub
  /// omits the `runtime` field.
  String get runtime {
    final explicit = _runtime.trim().toLowerCase();
    if (explicit.isNotEmpty) return explicit;
    return provider.trim().toLowerCase() == 'local-ollaya'
        ? 'ollaya'
        : 'ollama';
  }

  final bool runtimeInstalled;
  final bool runtimeRunning;

  /// Backward-compatible alias for hub envelopes that only sent
  /// `ollama_installed`.
  bool get ollamaInstalled => runtimeInstalled;

  /// Backward-compatible alias for hub envelopes that only sent
  /// `ollama_running`.
  bool get ollamaRunning => runtimeRunning;

  final List<String> installedModels;
  final List<HubBotLocalDecisionModel> recommendedModels;
  final String activeInstallStatus;
  final String activeInstallModel;
  final String activeInstallMessage;

  bool get isInstalling =>
      activeInstallStatus.trim().toLowerCase() == 'running' ||
      activeInstallStatus.trim().toLowerCase() == 'pending';

  /// Recommended models, falling back to the provider-specific built-in
  /// allowlist so the local card always offers an install target even on older
  /// hubs. Installed tags (`largha:latest`) are folded into the model list.
  List<HubBotLocalDecisionModel> get models {
    final base = recommendedModels.isNotEmpty
        ? recommendedModels
        : fallbackHubBotLocalDecisionModels(provider);
    if (installedModels.isEmpty) return base;
    return <HubBotLocalDecisionModel>[
      for (final model in base)
        model.installed || _isInstalled(model.id)
            ? HubBotLocalDecisionModel(
                id: model.id,
                label: model.label,
                sizeHint: model.sizeHint,
                installed: true,
              )
            : model,
    ];
  }

  /// Matches `id`, `id:latest` and tags whose `:latest` suffix is stripped.
  bool _isInstalled(String id) {
    final needle = _stripLatest(id.trim().toLowerCase());
    if (needle.isEmpty) return false;
    for (final raw in installedModels) {
      final tag = raw.trim().toLowerCase();
      if (tag.isEmpty) continue;
      if (tag == id.trim().toLowerCase()) return true;
      if (_stripLatest(tag) == needle) return true;
    }
    return false;
  }

  static String _stripLatest(String tag) => tag.endsWith(':latest')
      ? tag.substring(0, tag.length - ':latest'.length)
      : tag;

  factory HubBotLocalDecisionStatus.fromJson(Map<String, dynamic> json) {
    final rawActive = json['active_install'];
    final active = rawActive is Map
        ? Map<String, dynamic>.from(rawActive)
        : const <String, dynamic>{};
    final provider = _stringOrNull(json['provider']) ?? '';
    return HubBotLocalDecisionStatus(
      available: json['ok'] != false,
      provider: provider.trim().isEmpty ? 'local-ollama' : provider.trim(),
      runtime: _stringOrNull(json['runtime']) ?? '',
      runtimeInstalled:
          json['runtime_installed'] == true || json['ollama_installed'] == true,
      runtimeRunning:
          json['runtime_running'] == true || json['ollama_running'] == true,
      installedModels: _stringList(json['installed_models']),
      recommendedModels: HubBotLocalDecisionModel.parseAll(
        json['recommended_models'],
      ),
      activeInstallStatus: _stringOrNull(active['status']) ?? '',
      activeInstallModel: _stringOrNull(active['model']) ?? '',
      activeInstallMessage: _stringOrNull(active['message']) ?? '',
    );
  }
}

/// One operator-facing item inside a [HubBotBriefing].
///
/// Kept as a plain string so older/newer hubs can send either a string or an
/// object with `summary`, `title`, `label` or `detail`.
String _briefingItemLabel(dynamic raw) {
  if (raw == null) return '';
  if (raw is Map) {
    return _stringOrNull(raw['summary']) ??
        _stringOrNull(raw['title']) ??
        _stringOrNull(raw['label']) ??
        _stringOrNull(raw['detail']) ??
        '';
  }
  return _stringOrNull(raw) ?? '';
}

List<String> _briefingItems(dynamic raw) {
  final out = <String>[];
  if (raw is List) {
    for (final item in raw) {
      final label = _briefingItemLabel(item);
      if (label.isNotEmpty) out.add(label);
    }
  } else {
    final label = _briefingItemLabel(raw);
    if (label.isNotEmpty) out.add(label);
  }
  return List<String>.unmodifiable(out);
}

/// One pending human approval surfaced by the HubBot briefing, with enough
/// context (room, peer, age) to deep-link the human straight to the approval
/// card's room.
class HubBotBriefingApproval {
  const HubBotBriefingApproval({
    this.id = 0,
    this.title = '',
    this.peerId = '',
    this.peerName = '',
    this.roomId = '',
    this.ageMinutes = 0,
  });

  final int id;
  final String title;
  final String peerId;
  final String peerName;
  final String roomId;
  final int ageMinutes;

  /// Room this approval lives in: the explicit source room when present, a
  /// `direct:<peerId>` fallback, or `all` as the last resort.
  String get targetRoomId {
    final room = roomId.trim();
    if (room.isNotEmpty) return room;
    final peer = peerId.trim();
    if (peer.isNotEmpty) return 'direct:$peer';
    return 'all';
  }

  factory HubBotBriefingApproval.fromJson(Map<String, dynamic> json) {
    return HubBotBriefingApproval(
      id: _intOr(json['id'], 0),
      title:
          _stringOrNull(json['title']) ??
          _stringOrNull(json['summary']) ??
          _stringOrNull(json['label']) ??
          '',
      peerId: _stringOrNull(json['peer_id']) ?? '',
      peerName:
          _stringOrNull(json['peer_name']) ??
          _stringOrNull(json['requester_alias']) ??
          '',
      roomId:
          _stringOrNull(json['room_id']) ??
          _stringOrNull(json['source_room_id']) ??
          '',
      ageMinutes: _intOr(json['age_minutes'], 0),
    );
  }
}

/// One stalled task the HubBot watchdog is watching on its own.
class HubBotBriefingStalledTask {
  const HubBotBriefingStalledTask({
    this.id = 0,
    this.title = '',
    this.roomId = '',
    this.assigneeNames = const [],
    this.idleMinutes = 0,
  });

  final int id;
  final String title;
  final String roomId;
  final List<String> assigneeNames;
  final int idleMinutes;

  /// Room this task lives in: the explicit room when present, otherwise a
  /// `task:<id>` pseudo-room so the UI can still route somewhere useful.
  String get targetRoomId {
    final room = roomId.trim();
    if (room.isNotEmpty) return room;
    return id > 0 ? 'task:$id' : '';
  }

  factory HubBotBriefingStalledTask.fromJson(Map<String, dynamic> json) {
    return HubBotBriefingStalledTask(
      id: _intOr(json['id'], 0),
      title:
          _stringOrNull(json['title']) ??
          _stringOrNull(json['summary']) ??
          _stringOrNull(json['label']) ??
          '',
      roomId:
          _stringOrNull(json['room_id']) ??
          _stringOrNull(json['source_room_id']) ??
          '',
      assigneeNames: _briefingItems(json['assignee_names']),
      idleMinutes: _intOr(json['idle_minutes'], 0),
    );
  }
}

/// Proactive watchdog briefing (`GET /hubbot/briefing`).
///
/// Older hubs that do not implement the endpoint surface as an empty, safe
/// briefing instead of an error.
class HubBotBriefing {
  const HubBotBriefing({
    this.generatedAt = '',
    this.summary = '',
    this.needsYouCount = 0,
    this.pendingApprovals = const [],
    this.stalledTasks = const [],
    this.degradedBots = const [],
    this.idleBots = const [],
    this.proactiveWatchdog = true,
    this.stallThresholdMinutes = 15,
    this.postedToChat = false,
    this.approvalItems = const [],
    this.stalledTaskItems = const [],
    this.opsWatchCount = 0,
    this.mode = '',
  });

  const HubBotBriefing.empty() : this();

  final String generatedAt;
  final String summary;
  final int needsYouCount;
  final List<String> pendingApprovals;
  final List<String> stalledTasks;
  final List<String> degradedBots;
  final List<String> idleBots;
  final bool proactiveWatchdog;
  final int stallThresholdMinutes;
  final bool postedToChat;

  /// Structured pending approvals (adds to the legacy string list above).
  final List<HubBotBriefingApproval> approvalItems;

  /// Structured stalled tasks the watchdog is watching autonomously.
  final List<HubBotBriefingStalledTask> stalledTaskItems;

  /// How many items HubBot is watching on its own (stalled + degraded).
  final int opsWatchCount;

  /// HubBot operating mode (e.g. `autonomous`); empty on older hubs.
  final String mode;

  bool get needsYou => needsYouCount > 0;

  bool get isEmpty =>
      summary.trim().isEmpty &&
      needsYouCount == 0 &&
      pendingApprovals.isEmpty &&
      stalledTasks.isEmpty &&
      degradedBots.isEmpty &&
      idleBots.isEmpty;

  bool get isAutonomous =>
      mode.trim().toLowerCase() == 'autonomous' || stalledTaskItems.isNotEmpty;

  factory HubBotBriefing.fromJson(Map<String, dynamic> json) {
    final raw = json['briefing'] is Map
        ? Map<String, dynamic>.from(json['briefing'] as Map)
        : json;
    final pending = _briefingItems(raw['pending_approvals']);
    final stalled = _briefingItems(raw['stalled_tasks']);
    final degraded = _briefingItems(raw['degraded_bots']);
    final idle = _briefingItems(raw['idle_bots']);
    final declared = _intOr(raw['needs_you_count'], -1);
    final derived = pending.length + stalled.length + degraded.length;
    final approvals = _parseBriefingApprovals(raw['pending_approvals']);
    final stalledItems = _parseBriefingStalledTasks(raw['stalled_tasks']);
    final opsWatchDeclared = _intOr(raw['ops_watch_count'], -1);
    final opsWatchDerived = stalled.length + degraded.length;
    return HubBotBriefing(
      generatedAt: _stringOrNull(raw['generated_at']) ?? '',
      summary: _stringOrNull(raw['summary']) ?? '',
      needsYouCount: declared >= 0 ? declared : derived,
      pendingApprovals: pending,
      stalledTasks: stalled,
      degradedBots: degraded,
      idleBots: idle,
      proactiveWatchdog: raw['proactive_watchdog'] != false,
      stallThresholdMinutes: _intOr(raw['stall_threshold_minutes'], 15),
      postedToChat: raw['posted_to_chat'] == true,
      approvalItems: approvals,
      stalledTaskItems: stalledItems,
      opsWatchCount: opsWatchDeclared >= 0 ? opsWatchDeclared : opsWatchDerived,
      mode: _stringOrNull(raw['mode']) ?? '',
    );
  }
}

List<HubBotBriefingApproval> _parseBriefingApprovals(dynamic raw) {
  final out = <HubBotBriefingApproval>[];
  if (raw is List) {
    for (final item in raw) {
      if (item is Map) {
        out.add(
          HubBotBriefingApproval.fromJson(Map<String, dynamic>.from(item)),
        );
      }
    }
  }
  return List<HubBotBriefingApproval>.unmodifiable(out);
}

List<HubBotBriefingStalledTask> _parseBriefingStalledTasks(dynamic raw) {
  final out = <HubBotBriefingStalledTask>[];
  if (raw is List) {
    for (final item in raw) {
      if (item is Map) {
        out.add(
          HubBotBriefingStalledTask.fromJson(Map<String, dynamic>.from(item)),
        );
      }
    }
  }
  return List<HubBotBriefingStalledTask>.unmodifiable(out);
}

/// One thing HubBot no longer asks about (`GET /hubbot/rules`).
class HubBotAskRule {
  const HubBotAskRule({
    required this.id,
    required this.words,
    this.kind = '',
    this.botNames = const <String>[],
    this.enabled = true,
    this.usedCount = 0,
  });

  final int id;
  final String words;

  /// The kind of act, as the hub words it.
  final String kind;
  final List<String> botNames;
  final bool enabled;
  final int usedCount;

  static List<HubBotAskRule> parseAll(dynamic raw) => [
    for (final item in raw is List ? raw : const <dynamic>[])
      if (item is Map && _intOr(item['id'], 0) > 0)
        HubBotAskRule(
          id: _intOr(item['id'], 0),
          words: _stringOrNull(item['words']) ?? '',
          kind: _stringOrNull(item['kind']) ?? '',
          botNames: [
            for (final bot in item['bots'] is List ? item['bots'] as List : const <dynamic>[])
              if (bot is Map) _stringOrNull(bot['name']) ?? '',
          ],
          enabled: item['enabled'] == true,
          usedCount: _intOr(item['used_count'], 0),
        ),
  ];
}

/// One shared decision-memory rule (`/hubbot/memories`).
class HubBotMemory {
  const HubBotMemory({
    this.id = 0,
    this.title = '',
    this.content = '',
    this.active = true,
    this.scope = '',
    this.createdAt = '',
    this.updatedAt = '',
  });

  final int id;
  final String title;
  final String content;
  final bool active;
  final String scope;
  final String createdAt;
  final String updatedAt;

  String get label => title.trim().isNotEmpty
      ? title.trim()
      : (content.trim().isNotEmpty ? content.trim() : '규칙 #$id');

  HubBotMemory copyWith({String? title, String? content, bool? active}) {
    return HubBotMemory(
      id: id,
      title: title ?? this.title,
      content: content ?? this.content,
      active: active ?? this.active,
      scope: scope,
      createdAt: createdAt,
      updatedAt: updatedAt,
    );
  }

  factory HubBotMemory.fromJson(Map<String, dynamic> json) {
    return HubBotMemory(
      id: _intOr(json['id'], 0),
      title: _stringOrNull(json['title']) ?? '',
      content:
          _stringOrNull(json['content']) ??
          _stringOrNull(json['rule']) ??
          _stringOrNull(json['text']) ??
          '',
      active: json['active'] != false,
      scope: _stringOrNull(json['scope']) ?? '',
      createdAt: _stringOrNull(json['created_at']) ?? '',
      updatedAt: _stringOrNull(json['updated_at']) ?? '',
    );
  }

  static List<HubBotMemory> parseAll(dynamic raw) {
    final out = <HubBotMemory>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          out.add(HubBotMemory.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return List<HubBotMemory>.unmodifiable(out);
  }
}

/// One step inside a [HubBotMission] plan.
class HubBotMissionStep {
  const HubBotMissionStep({
    this.index = 0,
    this.title = '',
    this.status = 'pending',
    this.detail = '',
  });

  final int index;
  final String title;
  final String status;
  final String detail;

  bool get isDone {
    final s = status.trim().toLowerCase();
    return s == 'done' || s == 'completed' || s == 'complete' || s == 'ok';
  }

  bool get isActive {
    final s = status.trim().toLowerCase();
    return s == 'running' || s == 'active' || s == 'in_progress';
  }

  String get label => title.trim().isNotEmpty
      ? title.trim()
      : (detail.trim().isNotEmpty ? detail.trim() : '단계 ${index + 1}');

  factory HubBotMissionStep.fromJson(Map<String, dynamic> json, int fallback) {
    return HubBotMissionStep(
      index: _intOr(json['index'] ?? json['step'] ?? json['order'], fallback),
      title:
          _stringOrNull(json['title']) ??
          _stringOrNull(json['goal']) ??
          _stringOrNull(json['label']) ??
          '',
      status: _stringOrNull(json['status']) ?? 'pending',
      detail: _stringOrNull(json['detail']) ?? '',
    );
  }

  static List<HubBotMissionStep> parseAll(dynamic raw) {
    final out = <HubBotMissionStep>[];
    if (raw is List) {
      for (var i = 0; i < raw.length; i++) {
        final item = raw[i];
        if (item is Map) {
          out.add(
            HubBotMissionStep.fromJson(Map<String, dynamic>.from(item), i),
          );
        } else if (item is String && item.trim().isNotEmpty) {
          out.add(HubBotMissionStep(index: i, title: item.trim()));
        }
      }
    }
    return List<HubBotMissionStep>.unmodifiable(out);
  }
}

/// One multi-step mission the HubBot plans and runs (`/hubbot/missions`).
class HubBotMission {
  const HubBotMission({
    this.id = 0,
    this.goal = '',
    this.status = 'planned',
    this.summary = '',
    this.steps = const [],
    this.createdAt = '',
    this.updatedAt = '',
  });

  final int id;
  final String goal;
  final String status;
  final String summary;
  final List<HubBotMissionStep> steps;
  final String createdAt;
  final String updatedAt;

  String get label => goal.trim().isNotEmpty
      ? goal.trim()
      : (summary.trim().isNotEmpty ? summary.trim() : '미션 #$id');

  String get normalizedStatus => status.trim().toLowerCase();

  bool get isRunning =>
      normalizedStatus == 'running' || normalizedStatus == 'in_progress';

  bool get isDone =>
      normalizedStatus == 'done' ||
      normalizedStatus == 'completed' ||
      normalizedStatus == 'complete';

  bool get isCancelled =>
      normalizedStatus == 'cancelled' ||
      normalizedStatus == 'canceled' ||
      normalizedStatus == 'failed';

  bool get canLaunch => !isRunning && !isDone && !isCancelled;

  bool get canCancel => !isDone && !isCancelled;

  int get completedSteps => steps.where((s) => s.isDone).length;

  double get progress =>
      steps.isEmpty ? (isDone ? 1 : 0) : completedSteps / steps.length;

  String get statusLabel {
    switch (normalizedStatus) {
      case 'running':
      case 'in_progress':
        return '진행 중';
      case 'done':
      case 'completed':
      case 'complete':
        return '완료';
      case 'cancelled':
      case 'canceled':
        return '취소됨';
      case 'failed':
        return '실패';
      case 'planned':
      case 'pending':
      case 'queued':
        return '계획됨';
      default:
        return status.trim().isEmpty ? '계획됨' : status.trim();
    }
  }

  factory HubBotMission.fromJson(Map<String, dynamic> json) {
    return HubBotMission(
      id: _intOr(json['id'], 0),
      goal: _stringOrNull(json['goal']) ?? _stringOrNull(json['title']) ?? '',
      status: _stringOrNull(json['status']) ?? 'planned',
      summary: _stringOrNull(json['summary']) ?? '',
      steps: HubBotMissionStep.parseAll(
        json['steps'] ?? json['plan'] ?? json['items'],
      ),
      createdAt: _stringOrNull(json['created_at']) ?? '',
      updatedAt: _stringOrNull(json['updated_at']) ?? '',
    );
  }

  static List<HubBotMission> parseAll(dynamic raw) {
    final out = <HubBotMission>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          out.add(HubBotMission.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return List<HubBotMission>.unmodifiable(out);
  }
}

/// Localized short names for weekday integers (Sun = 0 .. Sat = 6).
const _routineDayLabelsKo = <String>['일', '월', '화', '수', '목', '금', '토'];
const _routineDayLabelsEn = <String>[
  'Sun',
  'Mon',
  'Tue',
  'Wed',
  'Thu',
  'Fri',
  'Sat',
];

/// One recorded execution of a [HubBotRoutine].
///
/// Mirrors the shared `hubbot_routine_runs` contract so the mobile card can show
/// "when / what happened / was the user notified" without a second request.
class HubBotRoutineRun {
  const HubBotRoutineRun({
    this.id = 0,
    this.routineId = 0,
    this.trigger = 'schedule',
    this.status = 'ok',
    this.notified = false,
    this.actions = const <String>[],
    this.summary = '',
    this.startedAt = 0,
    this.finishedAt = 0,
  });

  final int id;
  final int routineId;

  /// `'schedule'` for autonomous ticks, `'manual'` for "지금 실행".
  final String trigger;

  /// `'ok' | 'silent' | 'error'`.
  final String status;
  final bool notified;
  final List<String> actions;
  final String summary;
  final int startedAt;
  final int finishedAt;

  String get normalizedStatus => status.trim().toLowerCase();

  bool get isError => normalizedStatus == 'error';

  bool get isSilent => normalizedStatus == 'silent';

  bool get isManual => trigger.trim().toLowerCase() == 'manual';

  bool get hasSummary => summary.trim().isNotEmpty;

  /// `수동 · ok · 알림` style one-liner for the routine card history row.
  String historyLabel(bool isKo) {
    final triggerLabel = isManual
        ? (isKo ? '수동' : 'Manual')
        : (isKo ? '예약' : 'Scheduled');
    final statusLabel = switch (normalizedStatus) {
      'ok' => isKo ? '성공' : 'OK',
      'silent' => isKo ? '조용히 넘김' : 'Silent',
      'error' => isKo ? '오류' : 'Error',
      _ => status.trim().isEmpty ? '-' : status.trim(),
    };
    final notifiedLabel = notified
        ? (isKo ? '알림' : 'notified')
        : (isKo ? '무알림' : 'quiet');
    return '$triggerLabel · $statusLabel · $notifiedLabel';
  }

  factory HubBotRoutineRun.fromJson(Map<String, dynamic> json) {
    return HubBotRoutineRun(
      id: _intOr(json['id'], 0),
      routineId: _intOr(json['routine_id'] ?? json['routineId'], 0),
      trigger: _stringOrNull(json['trigger']) ?? 'schedule',
      status: _stringOrNull(json['status']) ?? 'ok',
      notified: _boolOr(json['notified'], false),
      actions: _routineActions(json['actions'] ?? json['actions_json']),
      summary: _stringOrNull(json['summary']) ?? '',
      startedAt: _intOr(json['started_at'] ?? json['startedAt'], 0),
      finishedAt: _intOr(json['finished_at'] ?? json['finishedAt'], 0),
    );
  }

  static List<HubBotRoutineRun> parseAll(dynamic raw) {
    final out = <HubBotRoutineRun>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          out.add(HubBotRoutineRun.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return List<HubBotRoutineRun>.unmodifiable(out);
  }
}

/// A time-scheduled autonomous HubBot routine (`/hubbot/routines`).
///
/// Built on the shared contract consumed by mobile, web and the broker:
/// `schedule_kind` (`interval` | `daily` | `weekly`), `notify_policy`
/// (`changes_only` | `always` | `on_blocker`) and the pre-approval switch
/// `allow_bot_outreach`.
class HubBotRoutine {
  const HubBotRoutine({
    this.id = 0,
    this.title = '',
    this.prompt = '',
    this.scheduleKind = 'interval',
    this.intervalMinutes = 120,
    this.timeOfDay = '09:00',
    this.daysOfWeek = const <int>[],
    this.timezone = 'Asia/Seoul',
    this.notifyPolicy = 'changes_only',
    this.allowBotOutreach = true,
    this.quietHoursStart = '',
    this.quietHoursEnd = '',
    this.enabled = true,
    this.nextRunAt = 0,
    this.lastRunAt = 0,
    this.lastStatus = 'idle',
    this.lastSummary = '',
    this.runCount = 0,
    this.consecutiveFailures = 0,
    this.createdAt = 0,
    this.updatedAt = 0,
    this.recentRuns = const <HubBotRoutineRun>[],
  });

  final int id;
  final String title;
  final String prompt;
  final String scheduleKind;
  final int intervalMinutes;
  final String timeOfDay;
  final List<int> daysOfWeek;
  final String timezone;
  final String notifyPolicy;
  final bool allowBotOutreach;
  final String quietHoursStart;
  final String quietHoursEnd;
  final bool enabled;

  /// Epoch millis; `0` means "not scheduled" (disabled routine).
  final int nextRunAt;
  final int lastRunAt;
  final String lastStatus;
  final String lastSummary;
  final int runCount;
  final int consecutiveFailures;
  final int createdAt;
  final int updatedAt;
  final List<HubBotRoutineRun> recentRuns;

  String get label => title.trim().isNotEmpty ? title.trim() : '루틴 #$id';

  String get normalizedScheduleKind => scheduleKind.trim().toLowerCase();

  String get normalizedLastStatus => lastStatus.trim().toLowerCase();

  bool get isRunning => normalizedLastStatus == 'running';

  bool get hasError => normalizedLastStatus == 'error';

  bool get isWeekly => normalizedScheduleKind == 'weekly';

  bool get isDaily => normalizedScheduleKind == 'daily';

  bool get isInterval => !isWeekly && !isDaily;

  /// `활성` / `일시정지` / `실행 중` / `오류` badge text.
  String statusLabel(bool isKo) {
    if (isRunning) return isKo ? '실행 중' : 'Running';
    if (!enabled) return isKo ? '일시정지' : 'Paused';
    if (hasError) return isKo ? '오류' : 'Error';
    return isKo ? '활성' : 'Active';
  }

  /// `변경 시만` / `항상` / `막힘 시만` notify-policy label.
  String notifyPolicyLabel(bool isKo) {
    return switch (notifyPolicy.trim().toLowerCase()) {
      'always' => isKo ? '항상' : 'Always',
      'on_blocker' => isKo ? '막힘 시만' : 'On blocker',
      _ => isKo ? '변경 시만' : 'Changes only',
    };
  }

  /// Human schedule line, e.g. `2시간마다` / `Every 2h`,
  /// `매일 09:00` / `Daily 09:00`,
  /// `매주 월·수·금 09:00` / `Weekly Mon·Wed·Fri 09:00`.
  String scheduleLabel(bool isKo) {
    final time = timeOfDay.trim().isEmpty ? '09:00' : timeOfDay.trim();
    if (isWeekly) {
      final days = daysOfWeek.where((d) => d >= 0 && d <= 6).toSet().toList()
        ..sort();
      if (days.isEmpty) {
        return isKo ? '매주 $time' : 'Weekly $time';
      }
      final labels = isKo ? _routineDayLabelsKo : _routineDayLabelsEn;
      final joined = days.map((d) => labels[d]).join('·');
      return isKo ? '매주 $joined $time' : 'Weekly $joined $time';
    }
    if (isDaily) {
      return isKo ? '매일 $time' : 'Daily $time';
    }
    final minutes = intervalMinutes <= 0 ? 120 : intervalMinutes;
    if (minutes % 60 == 0) {
      final hours = minutes ~/ 60;
      return isKo ? '$hours시간마다' : 'Every ${hours}h';
    }
    return isKo ? '$minutes분마다' : 'Every ${minutes}m';
  }

  HubBotRoutine copyWith({
    String? title,
    String? prompt,
    String? scheduleKind,
    int? intervalMinutes,
    String? timeOfDay,
    List<int>? daysOfWeek,
    String? timezone,
    String? notifyPolicy,
    bool? allowBotOutreach,
    String? quietHoursStart,
    String? quietHoursEnd,
    bool? enabled,
    int? nextRunAt,
    int? lastRunAt,
    String? lastStatus,
    String? lastSummary,
    int? runCount,
    int? consecutiveFailures,
    int? updatedAt,
    List<HubBotRoutineRun>? recentRuns,
  }) {
    return HubBotRoutine(
      id: id,
      title: title ?? this.title,
      prompt: prompt ?? this.prompt,
      scheduleKind: scheduleKind ?? this.scheduleKind,
      intervalMinutes: intervalMinutes ?? this.intervalMinutes,
      timeOfDay: timeOfDay ?? this.timeOfDay,
      daysOfWeek: daysOfWeek ?? this.daysOfWeek,
      timezone: timezone ?? this.timezone,
      notifyPolicy: notifyPolicy ?? this.notifyPolicy,
      allowBotOutreach: allowBotOutreach ?? this.allowBotOutreach,
      quietHoursStart: quietHoursStart ?? this.quietHoursStart,
      quietHoursEnd: quietHoursEnd ?? this.quietHoursEnd,
      enabled: enabled ?? this.enabled,
      nextRunAt: nextRunAt ?? this.nextRunAt,
      lastRunAt: lastRunAt ?? this.lastRunAt,
      lastStatus: lastStatus ?? this.lastStatus,
      lastSummary: lastSummary ?? this.lastSummary,
      runCount: runCount ?? this.runCount,
      consecutiveFailures: consecutiveFailures ?? this.consecutiveFailures,
      createdAt: createdAt,
      updatedAt: updatedAt ?? this.updatedAt,
      recentRuns: recentRuns ?? this.recentRuns,
    );
  }

  factory HubBotRoutine.fromJson(Map<String, dynamic> json) {
    final rawDays = json['days_of_week'] ?? json['daysOfWeek'];
    return HubBotRoutine(
      id: _intOr(json['id'], 0),
      title: _stringOrNull(json['title']) ?? '',
      prompt: _stringOrNull(json['prompt']) ?? '',
      scheduleKind: _stringOrNull(json['schedule_kind']) ?? 'interval',
      intervalMinutes: _intOr(json['interval_minutes'], 120),
      timeOfDay: _stringOrNull(json['time_of_day']) ?? '09:00',
      daysOfWeek: _routineDays(rawDays),
      timezone: _stringOrNull(json['timezone']) ?? 'Asia/Seoul',
      notifyPolicy: _stringOrNull(json['notify_policy']) ?? 'changes_only',
      allowBotOutreach: _boolOr(json['allow_bot_outreach'], true),
      quietHoursStart: _stringOrNull(json['quiet_hours_start']) ?? '',
      quietHoursEnd: _stringOrNull(json['quiet_hours_end']) ?? '',
      enabled: _boolOr(json['enabled'], true),
      nextRunAt: _intOr(json['next_run_at'], 0),
      lastRunAt: _intOr(json['last_run_at'], 0),
      lastStatus: _stringOrNull(json['last_status']) ?? 'idle',
      lastSummary: _stringOrNull(json['last_summary']) ?? '',
      runCount: _intOr(json['run_count'], 0),
      consecutiveFailures: _intOr(json['consecutive_failures'], 0),
      createdAt: _intOr(json['created_at'], 0),
      updatedAt: _intOr(json['updated_at'], 0),
      recentRuns: HubBotRoutineRun.parseAll(
        json['recent_runs'] ?? json['runs'],
      ),
    );
  }

  static List<HubBotRoutine> parseAll(dynamic raw) {
    final out = <HubBotRoutine>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          out.add(HubBotRoutine.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return List<HubBotRoutine>.unmodifiable(out);
  }
}

/// Reads a routine `days_of_week` payload (ints, numeric strings or names).
List<int> _routineDays(dynamic raw) {
  final out = <int>{};
  void addValue(dynamic value) {
    if (value == null) return;
    if (value is int) {
      if (value >= 0 && value <= 6) out.add(value);
      return;
    }
    if (value is num) return addValue(value.toInt());
    final text = value.toString().trim().toLowerCase();
    if (text.isEmpty) return;
    final asInt = int.tryParse(text);
    if (asInt != null) return addValue(asInt);
    const names = <String, int>{
      'sun': 0,
      'sunday': 0,
      '일': 0,
      'mon': 1,
      'monday': 1,
      '월': 1,
      'tue': 2,
      'tues': 2,
      'tuesday': 2,
      '화': 2,
      'wed': 3,
      'wednesday': 3,
      '수': 3,
      'thu': 4,
      'thur': 4,
      'thurs': 4,
      'thursday': 4,
      '목': 4,
      'fri': 5,
      'friday': 5,
      '금': 5,
      'sat': 6,
      'saturday': 6,
      '토': 6,
    };
    final resolved = names[text];
    if (resolved != null) out.add(resolved);
  }

  if (raw is List) {
    for (final item in raw) {
      addValue(item);
    }
  } else if (raw is String) {
    for (final part in raw.split(',')) {
      addValue(part);
    }
  } else {
    addValue(raw);
  }
  final sorted = out.toList()..sort();
  return List<int>.unmodifiable(sorted);
}

/// Normalizes routine `actions` (list of names or of action objects).
List<String> _routineActions(dynamic raw) {
  final out = <String>[];
  dynamic source = raw;
  if (raw is String) {
    final text = raw.trim();
    if (text.isEmpty) return const <String>[];
    try {
      source = jsonDecode(text);
    } catch (_) {
      return List<String>.unmodifiable([text]);
    }
  }
  if (source is List) {
    for (final item in source) {
      if (item is Map) {
        final label =
            _stringOrNull(item['action']) ??
            _stringOrNull(item['tool']) ??
            _stringOrNull(item['name']);
        if (label != null) out.add(label);
        continue;
      }
      final text = item?.toString().trim() ?? '';
      if (text.isNotEmpty) out.add(text);
    }
  }
  return List<String>.unmodifiable(out);
}

/// Runtime status returned by `GET /hubbot/runtime`.
///
/// Indicates whether the hub is currently dispatching HubBot turns and
/// background jobs through the Rust `peers-hubbot` sidecar or falling back to
/// the in-process Bun runtime.
class HubBotRuntimeStatus {
  const HubBotRuntimeStatus({
    this.runtime = 'bun',
    this.rustUrl = '',
    this.rustHealthy = false,
    this.activeJobs = 0,
    this.queuedJobs = 0,
    this.runningJobs = 0,
    this.totalJobs = 0,
  });

  final String runtime;
  final String rustUrl;
  final bool rustHealthy;
  final int activeJobs;
  final int queuedJobs;
  final int runningJobs;
  final int totalJobs;

  String get normalizedRuntime => runtime.trim().toLowerCase();

  bool get isRustConfigured =>
      normalizedRuntime == 'rust' || normalizedRuntime == 'rust-rig';

  bool get isRustActive => isRustConfigured && rustHealthy;

  String statusLabel({bool en = false}) {
    if (isRustActive) {
      return en ? 'Rust active' : 'Rust 활성';
    }
    if (isRustConfigured && !rustHealthy) {
      return en ? 'Rust offline (Bun fallback)' : 'Rust 연결 끊김 (Bun 폴백)';
    }
    return en ? 'Bun mode' : 'Bun 모드';
  }

  HubBotRuntimeStatus copyWith({
    String? runtime,
    String? rustUrl,
    bool? rustHealthy,
    int? activeJobs,
    int? queuedJobs,
    int? runningJobs,
    int? totalJobs,
  }) {
    return HubBotRuntimeStatus(
      runtime: runtime ?? this.runtime,
      rustUrl: rustUrl ?? this.rustUrl,
      rustHealthy: rustHealthy ?? this.rustHealthy,
      activeJobs: activeJobs ?? this.activeJobs,
      queuedJobs: queuedJobs ?? this.queuedJobs,
      runningJobs: runningJobs ?? this.runningJobs,
      totalJobs: totalJobs ?? this.totalJobs,
    );
  }

  factory HubBotRuntimeStatus.fromJson(Map<String, dynamic> json) {
    final rawHealth = json['rust_health'] ?? json['rustHealth'];
    final health = rawHealth is Map
        ? Map<String, dynamic>.from(rawHealth)
        : const <String, dynamic>{};
    final queued = _intOr(
      health['queued_jobs'] ??
          health['queuedJobs'] ??
          json['queued_jobs'] ??
          json['queuedJobs'],
      0,
    );
    final running = _intOr(
      health['running_jobs'] ??
          health['runningJobs'] ??
          json['running_jobs'] ??
          json['runningJobs'],
      0,
    );
    final hasExplicitActive =
        health.containsKey('active_jobs') ||
        health.containsKey('activeJobs') ||
        json.containsKey('active_jobs') ||
        json.containsKey('activeJobs');
    final active = hasExplicitActive
        ? _intOr(
            health['active_jobs'] ??
                health['activeJobs'] ??
                json['active_jobs'] ??
                json['activeJobs'],
            queued + running,
          )
        : queued + running;
    final total = _intOr(
      health['total_jobs'] ??
          health['totalJobs'] ??
          json['total_jobs'] ??
          json['totalJobs'],
      active,
    );
    return HubBotRuntimeStatus(
      runtime: _stringOrNull(json['runtime']) ?? 'bun',
      rustUrl: _stringOrNull(json['rust_url'] ?? json['rustUrl']) ?? '',
      rustHealthy: _boolOr(json['rust_healthy'] ?? json['rustHealthy'], false),
      activeJobs: active < 0 ? 0 : active,
      queuedJobs: queued < 0 ? 0 : queued,
      runningJobs: running < 0 ? 0 : running,
      totalJobs: total < 0 ? 0 : total,
    );
  }
}

/// One durable HubBot background work session (`GET /hubbot/jobs`).
///
/// Mirrors the shared SQLite/Rust sidecar contract (`queued | running |
/// completed | failed | cancelled`) with mid-flight steering notes and batch
/// coalescing metadata.
class HubBotJob {
  const HubBotJob({
    this.id = 0,
    this.kind = 'background',
    this.status = 'queued',
    this.title = '',
    this.prompt = '',
    this.roomId = '',
    this.batchId = '',
    this.progressDetail = '',
    this.resultSummary = '',
    this.error = '',
    this.steeringNotes = const <String>[],
    this.createdAt = 0,
    this.startedAt = 0,
    this.finishedAt = 0,
  });

  final int id;

  /// `'background' | 'subagent' | 'detached_turn' | 'routine'`.
  final String kind;

  /// `'queued' | 'running' | 'waiting' | 'completed' | 'failed' | 'cancelled'`.
  final String status;
  final String title;
  final String prompt;
  final String roomId;
  final String batchId;
  final String progressDetail;
  final String resultSummary;
  final String error;
  final List<String> steeringNotes;

  /// Epoch millis (`0` when unset); accepts both ISO-8601 and epoch millis.
  final int createdAt;
  final int startedAt;
  final int finishedAt;

  String get label => labelFor();

  String labelFor({bool en = false}) =>
      title.trim().isNotEmpty ? title.trim() : (en ? 'Job #$id' : '작업 #$id');

  String get normalizedKind => kind.trim().toLowerCase();

  String get normalizedStatus => status.trim().toLowerCase();

  bool get isQueued => normalizedStatus == 'queued';

  bool get isRunning => normalizedStatus == 'running';

  bool get isWaiting => normalizedStatus == 'waiting';

  bool get isActive => isQueued || isRunning || isWaiting;

  bool get isCompleted => normalizedStatus == 'completed';

  bool get isFailed => normalizedStatus == 'failed';

  bool get isCancelled => normalizedStatus == 'cancelled';

  bool get isTerminal => isCompleted || isFailed || isCancelled;

  bool get hasBatch => batchId.trim().isNotEmpty;

  String statusLabel({bool en = false}) {
    return switch (normalizedStatus) {
      'queued' => en ? 'Queued' : '대기 중',
      'running' => en ? 'Running' : '진행 중',
      'waiting' => en ? 'Waiting' : '진행 대기',
      'completed' => en ? 'Completed' : '완료',
      'failed' => en ? 'Failed' : '실패',
      'cancelled' => en ? 'Cancelled' : '취소됨',
      _ => status.trim().isEmpty ? '-' : status.trim(),
    };
  }

  String kindLabel({bool en = false}) {
    return switch (normalizedKind) {
      'subagent' => en ? 'Subagent' : '서브에이전트',
      'detached_turn' => en ? 'Detached turn' : '백그라운드 전환',
      'routine' => en ? 'Routine' : '루틴',
      'background' => en ? 'Background' : '백그라운드',
      _ => kind.trim().isEmpty ? (en ? 'Background' : '백그라운드') : kind.trim(),
    };
  }

  HubBotJob copyWith({
    String? kind,
    String? status,
    String? title,
    String? prompt,
    String? roomId,
    String? batchId,
    String? progressDetail,
    String? resultSummary,
    String? error,
    List<String>? steeringNotes,
    int? createdAt,
    int? startedAt,
    int? finishedAt,
  }) {
    return HubBotJob(
      id: id,
      kind: kind ?? this.kind,
      status: status ?? this.status,
      title: title ?? this.title,
      prompt: prompt ?? this.prompt,
      roomId: roomId ?? this.roomId,
      batchId: batchId ?? this.batchId,
      progressDetail: progressDetail ?? this.progressDetail,
      resultSummary: resultSummary ?? this.resultSummary,
      error: error ?? this.error,
      steeringNotes: steeringNotes ?? this.steeringNotes,
      createdAt: createdAt ?? this.createdAt,
      startedAt: startedAt ?? this.startedAt,
      finishedAt: finishedAt ?? this.finishedAt,
    );
  }

  factory HubBotJob.fromJson(Map<String, dynamic> json) {
    return HubBotJob(
      id: _intOr(json['id'], 0),
      kind: _stringOrNull(json['kind']) ?? 'background',
      status: _stringOrNull(json['status']) ?? 'queued',
      title: _stringOrNull(json['title']) ?? '',
      prompt: _stringOrNull(json['prompt']) ?? '',
      roomId:
          _stringOrNull(
            json['room_id'] ?? json['source_room_id'] ?? json['roomId'],
          ) ??
          '',
      batchId: _stringOrNull(json['batch_id'] ?? json['batchId']) ?? '',
      progressDetail:
          _stringOrNull(json['progress_detail'] ?? json['progressDetail']) ??
          '',
      resultSummary:
          _stringOrNull(json['result_summary'] ?? json['resultSummary']) ?? '',
      error: _stringOrNull(json['error']) ?? '',
      steeringNotes: _parseSteeringNotes(
        json['steering_notes'] ??
            json['steering_notes_json'] ??
            json['steeringNotes'],
      ),
      createdAt: _epochOrNull(json['created_at'] ?? json['createdAt']) ?? 0,
      startedAt: _epochOrNull(json['started_at'] ?? json['startedAt']) ?? 0,
      finishedAt: _epochOrNull(json['finished_at'] ?? json['finishedAt']) ?? 0,
    );
  }

  static List<HubBotJob> parseAll(dynamic raw) {
    final out = <HubBotJob>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          out.add(HubBotJob.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return List<HubBotJob>.unmodifiable(out);
  }
}

/// Response wrapper for `GET /hubbot/jobs` carrying both job rows and the
/// hub's reported runtime string (`'rust'` / `'rust-rig'` / `'bun'`).
class HubBotJobsResult {
  const HubBotJobsResult({
    this.jobs = const <HubBotJob>[],
    this.runtime = 'bun',
    this.cards,
    this.pending = 0,
  });

  final List<HubBotJob> jobs;
  final String runtime;

  /// Rows of `view=card`; `null` when the hub does not know that view.
  final List<HubBotJobCard>? cards;

  /// Watched jobs that run without a card yet.
  final int pending;

  factory HubBotJobsResult.fromJson(Map<String, dynamic> json) {
    final cards = json['cards'];
    return HubBotJobsResult(
      jobs: HubBotJob.parseAll(json['jobs'] ?? json['items']),
      runtime: _stringOrNull(json['runtime']) ?? 'bun',
      cards: cards is List ? HubBotJobCard.parseAll(cards) : null,
      pending: _intOr(json['pending'], 0),
    );
  }
}

/// One step of a job, as shown on its card.
class HubBotJobStep {
  const HubBotJobStep({required this.title, this.status = '', this.detail = ''});

  final String title;
  final String status;
  final String detail;

  bool get isDone => status == 'completed';
}

/// Whether a job still follows what the person asked for.
enum HubBotJobDirection { onRequest, offRequest, backOnTrack, accepted }

/// What a job shows on its card in chat (`GET /hubbot/jobs?view=card`).
class HubBotJobCard {
  const HubBotJobCard({
    required this.id,
    this.status = 'queued',
    this.title = '',
    this.request = '',
    this.requestMessageId = 0,
    this.replyMessageId = 0,
    this.roomId = 'direct:hubbot',
    this.createdAt = 0,
    this.startedAt = 0,
    this.finishedAt = 0,
    this.steps = const <HubBotJobStep>[],
    this.blockedReason = '',
    this.progressDetail = '',
    this.notes = const <String>[],
    this.direction = HubBotJobDirection.onRequest,
    this.directionNote = '',
    this.activity = '',
    this.waitingOn = '',
    this.waitingSeconds = 0,
    this.resultSummary = '',
    this.error = '',
  });

  final int id;
  final String status;
  final String title;
  final String request;

  /// Chat message that asked for the job, or 0 when unknown.
  final int requestMessageId;
  final int replyMessageId;
  final String roomId;

  /// Epoch millis, 0 when unset.
  final int createdAt;
  final int startedAt;
  final int finishedAt;
  final List<HubBotJobStep> steps;
  final String blockedReason;
  final String progressDetail;
  final List<String> notes;
  final HubBotJobDirection direction;
  final String directionNote;
  final String activity;
  final String waitingOn;
  final int waitingSeconds;
  final String resultSummary;
  final String error;

  bool get isQueued => status == 'queued';
  bool get isWaiting => status == 'waiting';
  bool get isActive => isQueued || status == 'running' || isWaiting;
  bool get isCompleted => status == 'completed';
  bool get isFailed => status == 'failed';

  /// The person has something to look at: the job may be off the request.
  bool get isOffRequest => direction == HubBotJobDirection.offRequest;

  /// Same for two reads of a job when nothing on its card changed.
  String get fingerprint => jsonEncode(<Object>[
    id,
    status,
    title,
    request,
    requestMessageId,
    replyMessageId,
    roomId,
    startedAt,
    finishedAt,
    for (final step in steps) ...[step.title, step.status, step.detail],
    blockedReason,
    progressDetail,
    notes,
    direction.name,
    directionNote,
    activity,
    waitingOn,
    waitingSeconds ~/ 60,
    resultSummary,
    error,
  ]);

  /// Index of the step being worked on; the step count when all are done.
  int get currentStep {
    final running = steps.indexWhere(
      (step) => step.status == 'in_progress' || step.status == 'blocked',
    );
    if (running >= 0) return running;
    final next = steps.indexWhere((step) => !step.isDone);
    return next >= 0 ? next : steps.length;
  }

  /// `null` for a row without a usable id.
  static HubBotJobCard? tryParse(dynamic raw) {
    if (raw is! Map) return null;
    final json = Map<String, dynamic>.from(raw);
    final id = _intOr(json['id'], 0);
    if (id <= 0) return null;
    Map<String, dynamic> mapOf(dynamic value) =>
        value is Map ? Map<String, dynamic>.from(value) : const {};
    String textOf(dynamic value) => _stringOrNull(value)?.trim() ?? '';
    final direction = mapOf(json['direction']);
    final live = mapOf(json['live']);
    final waiting = mapOf(live['waiting_on']);
    final steps = json['steps'];
    return HubBotJobCard(
      id: id,
      status: textOf(json['status']).toLowerCase(),
      title: textOf(json['title']),
      request: textOf(json['request']),
      requestMessageId: _intOr(json['request_message_id'], 0),
      replyMessageId: _intOr(json['reply_message_id'], 0),
      roomId: _stringOrNull(json['room_id']) ?? 'direct:hubbot',
      createdAt: _epochOrNull(json['created_at']) ?? 0,
      startedAt: _epochOrNull(json['started_at']) ?? 0,
      finishedAt: _epochOrNull(json['finished_at']) ?? 0,
      steps: <HubBotJobStep>[
        if (steps is List)
          for (final step in steps.map(mapOf))
            if (textOf(step['title']).isNotEmpty)
              HubBotJobStep(
                title: textOf(step['title']),
                status: textOf(step['status']),
                detail: textOf(step['detail']),
              ),
      ],
      blockedReason: textOf(json['blocked_reason']),
      progressDetail: textOf(json['progress_detail']),
      notes: _parseSteeringNotes(json['steering_notes']),
      direction: switch (textOf(direction['state'])) {
        'off_request' => HubBotJobDirection.offRequest,
        'back_on_track' => HubBotJobDirection.backOnTrack,
        'accepted' => HubBotJobDirection.accepted,
        _ => HubBotJobDirection.onRequest,
      },
      directionNote: textOf(direction['note']),
      activity: textOf(live['activity']),
      waitingOn: textOf(waiting['name']),
      waitingSeconds: _intOr(waiting['seconds'], 0),
      resultSummary: textOf(json['result_summary']),
      error: textOf(json['error']),
    );
  }

  static List<HubBotJobCard> parseAll(List<dynamic> raw) =>
      List<HubBotJobCard>.unmodifiable(
        raw.map(tryParse).whereType<HubBotJobCard>(),
      );
}

/// Parses `steering_notes_json` (JSON array string) or a direct list of notes.
List<String> _parseSteeringNotes(dynamic raw) {
  if (raw == null) return const <String>[];
  dynamic source = raw;
  if (raw is String) {
    final text = raw.trim();
    if (text.isEmpty) return const <String>[];
    if (text.startsWith('[') || text.startsWith('{')) {
      try {
        source = jsonDecode(text);
      } catch (_) {
        return const <String>[];
      }
    } else {
      return List<String>.unmodifiable([text]);
    }
  }
  final out = <String>[];
  void addItem(dynamic item) {
    if (item == null) return;
    if (item is Map) {
      final text =
          _stringOrNull(item['message']) ??
          _stringOrNull(item['text']) ??
          _stringOrNull(item['note']);
      if (text != null) out.add(text);
      return;
    }
    final text = item.toString().trim();
    if (text.isNotEmpty) out.add(text);
  }

  if (source is List) {
    for (final item in source) {
      addItem(item);
    }
  } else {
    addItem(source);
  }
  return List<String>.unmodifiable(out);
}
