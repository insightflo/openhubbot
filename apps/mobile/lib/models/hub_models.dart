import 'dart:convert';

/// Single source of truth for the mobile app version.
///
/// Can be overridden at build time via `--dart-define=APP_VERSION=x.y.z`;
/// keep [defaultValue] in sync with `version:` in `pubspec.yaml` (the `+N`
/// build number is intentionally omitted here). This is what `GET /api/version`
/// compares against the hub's expected `app_version` to decide
/// `app_update_available`.
const String kAppVersion = String.fromEnvironment(
  'APP_VERSION',
  defaultValue: '0.8.72',
);

/// Distribution channel injected at build time via `--dart-define=DISTRIBUTION=play`.
/// Defaults to `'direct'` (GitHub Release APK).
const String kDistributionChannel = String.fromEnvironment(
  'DISTRIBUTION',
  defaultValue: 'direct',
);

/// True when built for Google Play Store (`--dart-define=DISTRIBUTION=play`).
/// Play Store builds never prompt for or launch external APK downloads.
const bool kIsPlayStoreBuild = kDistributionChannel == 'play';

/// Official Google Play Store listing URL for Play Store app updates.
const String kPlayStoreUrl =
    'https://play.google.com/store/apps/details?id=si.insightflo.peers_bridge_mobile';

/// Public privacy policy URL linked from app settings and Play Console.
const String kPrivacyPolicyUrl =
    'https://github.com/insightflo/peers-bridge/blob/main/docs/PRIVACY_POLICY.md';

enum AuthGateType { none, cloudflareAccess, basicAuth, customProxy }

class HubProfile {
  const HubProfile({
    required this.id,
    required this.name,
    required this.url,
    required this.token,
    this.addedAt,
    this.cfAccessClientId = '',
    this.cfAccessClientSecret = '',
    this.extraHeaders = const {},
  });

  final String id;
  final String name;
  final String url;
  final String token;
  final String? addedAt;
  final String cfAccessClientId;
  final String cfAccessClientSecret;
  final Map<String, String> extraHeaders;

  Map<String, String> get serviceAuthHeaders {
    final map = <String, String>{};
    if (cfAccessClientId.trim().isNotEmpty) {
      map['CF-Access-Client-Id'] = cfAccessClientId.trim();
    }
    if (cfAccessClientSecret.trim().isNotEmpty) {
      map['CF-Access-Client-Secret'] = cfAccessClientSecret.trim();
    }
    for (final entry in extraHeaders.entries) {
      final k = entry.key.trim();
      final v = entry.value.trim();
      if (k.isNotEmpty && v.isNotEmpty) map[k] = v;
    }
    return map;
  }

  bool get hasServiceAuth => serviceAuthHeaders.isNotEmpty;

  HubProfile copyWith({
    String? id,
    String? name,
    String? url,
    String? token,
    String? addedAt,
    String? cfAccessClientId,
    String? cfAccessClientSecret,
    Map<String, String>? extraHeaders,
  }) {
    return HubProfile(
      id: id ?? this.id,
      name: name ?? this.name,
      url: url ?? this.url,
      token: token ?? this.token,
      addedAt: addedAt ?? this.addedAt,
      cfAccessClientId: cfAccessClientId ?? this.cfAccessClientId,
      cfAccessClientSecret: cfAccessClientSecret ?? this.cfAccessClientSecret,
      extraHeaders: extraHeaders ?? this.extraHeaders,
    );
  }

  Map<String, dynamic> toJson() => {
    'id': id,
    'name': name,
    'url': url,
    'token': token,
    'addedAt': addedAt,
    if (cfAccessClientId.isNotEmpty) 'cfAccessClientId': cfAccessClientId,
    if (cfAccessClientSecret.isNotEmpty)
      'cfAccessClientSecret': cfAccessClientSecret,
    if (extraHeaders.isNotEmpty) 'extraHeaders': extraHeaders,
  };

  factory HubProfile.fromJson(Map<String, dynamic> json) {
    final rawHeaders = json['extraHeaders'];
    final parsedHeaders = <String, String>{};
    if (rawHeaders is Map) {
      for (final e in rawHeaders.entries) {
        final k = e.key.toString().trim();
        final v = e.value?.toString().trim() ?? '';
        if (k.isNotEmpty && v.isNotEmpty) parsedHeaders[k] = v;
      }
    }
    return HubProfile(
      id: (json['id'] ?? '').toString(),
      name: (json['name'] ?? 'peers-bridge').toString(),
      url: (json['url'] ?? '').toString(),
      token: (json['token'] ?? '').toString(),
      addedAt: json['addedAt']?.toString(),
      cfAccessClientId: (json['cfAccessClientId'] ?? '').toString(),
      cfAccessClientSecret: (json['cfAccessClientSecret'] ?? '').toString(),
      extraHeaders: parsedHeaders,
    );
  }
}

class HostAgentMeta {
  const HostAgentMeta({
    required this.id,
    this.name = '',
    this.activity = 'idle',
    this.activityDetail = '',
    this.activityUpdatedAt,
  });

  final String id;
  final String name;
  final String activity;
  final String activityDetail;
  final String? activityUpdatedAt;
}

class HostInstalledCli {
  const HostInstalledCli({
    required this.cli,
    this.name = '',
    this.path = '',
    this.version = '',
    this.available = true,
  });

  final String cli;
  final String name;
  final String path;
  final String version;
  final bool available;

  String get displayLabel => name.trim().isNotEmpty ? name.trim() : cli;

  factory HostInstalledCli.fromDynamic(dynamic raw) {
    if (raw is String) {
      final clean = raw.trim();
      return HostInstalledCli(cli: clean, name: clean);
    }
    if (raw is Map) {
      final cli = (raw['cli'] ?? raw['id'] ?? raw['tool'] ?? raw['name'] ?? '')
          .toString()
          .trim();
      final name = (raw['name'] ?? raw['label'] ?? cli).toString().trim();
      final available = raw['installed'] is bool
          ? raw['installed'] as bool
          : (raw['available'] != false && raw['available'] != 0);
      return HostInstalledCli(
        cli: cli,
        name: name,
        path: (raw['path'] ?? raw['binary'] ?? '').toString().trim(),
        version: (raw['version'] ?? '').toString().trim(),
        available: available,
      );
    }
    return const HostInstalledCli(cli: '');
  }
}

class HostManagedCliBot {
  const HostManagedCliBot({
    this.id = '',
    required this.cli,
    required this.alias,
    this.cwd = '',
    this.model = '',
    this.persona = '',
    this.enabled = true,
    this.autoApprove = false,
    this.status = '',
    this.pid,
    this.peerId,
  });

  final String id;
  final String cli;
  final String alias;
  final String cwd;
  final String model;
  final String persona;
  final bool enabled;
  final bool autoApprove;
  final String status;
  final int? pid;
  final String? peerId;

  String get displayName => alias.trim().isNotEmpty ? alias.trim() : cli;

  HostManagedCliBot copyWith({
    String? id,
    String? cli,
    String? alias,
    String? cwd,
    String? model,
    String? persona,
    bool? enabled,
    bool? autoApprove,
    String? status,
    int? pid,
    String? peerId,
  }) {
    return HostManagedCliBot(
      id: id ?? this.id,
      cli: cli ?? this.cli,
      alias: alias ?? this.alias,
      cwd: cwd ?? this.cwd,
      model: model ?? this.model,
      persona: persona ?? this.persona,
      enabled: enabled ?? this.enabled,
      autoApprove: autoApprove ?? this.autoApprove,
      status: status ?? this.status,
      pid: pid ?? this.pid,
      peerId: peerId ?? this.peerId,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    if (id.trim().isNotEmpty) 'agent_id': id.trim(),
    if (id.trim().isNotEmpty) 'id': id.trim(),
    'alias': alias.trim().isNotEmpty ? alias.trim() : cli,
    'name': alias.trim().isNotEmpty ? alias.trim() : cli,
    'cli': cli.trim(),
    'cwd': cwd.trim(),
    if (model.trim().isNotEmpty) 'model': model.trim(),
    if (persona.trim().isNotEmpty) 'persona': persona.trim(),
    'enabled': enabled,
    'auto_approve': autoApprove,
  };

  factory HostManagedCliBot.fromJson(Map<String, dynamic> json) {
    final cli = (json['cli'] ?? json['tool'] ?? json['role'] ?? '')
        .toString()
        .trim();
    final alias = (json['alias'] ?? json['name'] ?? json['display_name'] ?? cli)
        .toString()
        .trim();
    final enabledRaw = json['enabled'];
    final enabled = enabledRaw == null
        ? true
        : (enabledRaw == true || enabledRaw == 1);
    final rawAgentId = (json['agent_id'] ?? '').toString().trim();
    final resolvedId = rawAgentId.isNotEmpty
        ? rawAgentId
        : (json['id'] ?? '').toString().trim();
    return HostManagedCliBot(
      id: resolvedId,
      cli: cli,
      alias: alias,
      cwd: (json['cwd'] ?? '').toString().trim(),
      model: (json['model'] ?? '').toString().trim(),
      persona: (json['persona'] ?? '').toString().trim(),
      enabled: enabled,
      autoApprove: json['auto_approve'] == true || json['auto_approve'] == 1,
      status: (json['status'] ?? '').toString().trim(),
      pid: (json['pid'] as num?)?.toInt(),
      peerId: _stringOrNull(json['peer_id']),
    );
  }
}

class HostCapabilities {
  const HostCapabilities({
    this.installedClis = const [],
    this.managedBots = const [],
  });

  final List<HostInstalledCli> installedClis;
  final List<HostManagedCliBot> managedBots;

  bool get isEmpty => installedClis.isEmpty && managedBots.isEmpty;

  factory HostCapabilities.fromJson(Map<String, dynamic> json) {
    final rawClis = json['installed_clis'];
    final clis = <HostInstalledCli>[];
    if (rawClis is List) {
      for (final item in rawClis) {
        final parsed = HostInstalledCli.fromDynamic(item);
        if (parsed.cli.isNotEmpty) clis.add(parsed);
      }
    }
    final rawBots = json['managed_bots'];
    final bots = <HostManagedCliBot>[];
    if (rawBots is List) {
      for (final item in rawBots) {
        if (item is Map) {
          final parsed = HostManagedCliBot.fromJson(
            Map<String, dynamic>.from(item),
          );
          if (parsed.cli.isNotEmpty || parsed.alias.isNotEmpty) {
            bots.add(parsed);
          }
        }
      }
    }
    return HostCapabilities(
      installedClis: List<HostInstalledCli>.unmodifiable(clis),
      managedBots: List<HostManagedCliBot>.unmodifiable(bots),
    );
  }
}

class PeerInfo {
  const PeerInfo({
    required this.id,
    this.alias,
    this.aliasCustom = false,
    this.displayName,
    this.agentName,
    this.hostAlias,
    this.role,
    this.kind,
    required this.status,
    this.activity = 'idle',
    this.activityDetail = '',
    this.activityUpdatedAt,
    this.summary = '',
    this.hostId,
    this.agentId,
    this.muted = false,
    this.notifyMuted = false,
    this.undeliveredCount = 0,
    this.unansweredCount = 0,
    this.oldestUnansweredAt,
    this.lastSeen,
    this.agentNames = const {},
    this.hostAgents = const {},
    this.clientVersion,
    this.clientAdapter,
    this.serviceAdapter,
    this.serviceProvider,
    this.cloudConnected = false,
    this.updateAvailable = false,
    String? updateMode,
    this.remoteUpdateStatus,
    this.remoteUpdateDetail,
    this.voiceId,
    this.voiceLabel,
    this.voiceProvider,
    this.effectiveVoiceId,
    this.effectiveVoiceLabel,
    this.effectiveVoiceProvider,
    this.hasWakeHook = false,
    this.hostCapabilities,
    this.desiredCliBots = const [],
    this.avatarCharacter = '',
    this.avatarShape = '',
    this.avatarColor = '',
    this.backendStatus,
    this.backendError,
  }) : _updateMode = updateMode;

  final String id;
  final String? alias;
  final bool aliasCustom;
  final String? displayName;
  final String? agentName;
  final String? hostAlias;
  final String? role;
  final String? kind;
  final String status;
  final String activity;
  final String activityDetail;
  final String? activityUpdatedAt;
  final String summary;
  final String? hostId;
  final String? agentId;
  final bool muted;
  final bool notifyMuted;
  final int undeliveredCount;
  final int unansweredCount;
  final String? oldestUnansweredAt;
  final String? lastSeen;
  final Map<String, String> agentNames;
  final Map<String, HostAgentMeta> hostAgents;
  final String? clientVersion;
  final String? clientAdapter;
  final String? serviceAdapter;
  final String? serviceProvider;
  final bool cloudConnected;
  final bool updateAvailable;
  final String? _updateMode;
  final String? remoteUpdateStatus;
  final String? remoteUpdateDetail;
  final String? voiceId;
  final String? voiceLabel;
  final String? voiceProvider;
  final String? effectiveVoiceId;
  final String? effectiveVoiceLabel;
  final String? effectiveVoiceProvider;
  final bool hasWakeHook;
  final HostCapabilities? hostCapabilities;
  final List<HostManagedCliBot> desiredCliBots;
  final String avatarCharacter;
  final String avatarShape;
  final String avatarColor;
  final String? backendStatus;
  final String? backendError;

  static const Set<String> _remoteBridgeAdapters = {
    'openbot_bridge.py',
    'herdr_bridge.py',
    'grokbot_bridge.py',
    'service_bridge.py',
    'cli_bridge.py',
    'peers',
  };

  bool get isOnline => status.toLowerCase() == 'online';
  bool get isHuman => (role ?? '').toLowerCase() == 'human';
  bool get isHost => (kind ?? '').toLowerCase() == 'openbot-host';
  bool get needsMcpSetup {
    if (isHuman || isHost || (kind ?? '').toLowerCase() == 'openbot') {
      return false;
    }
    const hiddenServiceAdapters = {'web', 'api', 'webhook'};
    return !hiddenServiceAdapters.contains(
      (serviceAdapter ?? '').toLowerCase(),
    );
  }

  bool get isWorking => activity.toLowerCase() == 'working';
  bool get isWaiting => activity.toLowerCase() == 'waiting';
  bool get isBackendDegraded =>
      status.toLowerCase() == 'online' &&
      (backendStatus?.trim().toLowerCase() == 'degraded');
  bool get supportsReconnect {
    final k = (kind ?? '').toLowerCase();
    return k == 'openbot-host' ||
        k == 'openbot' ||
        (hostId != null && hostId!.trim().isNotEmpty) ||
        isBackendDegraded;
  }

  String get updateMode {
    final explicit = _updateMode?.trim();
    if (explicit != null && explicit.isNotEmpty) return explicit;
    final k = (kind ?? '').toLowerCase();
    final adapter = (clientAdapter ?? '').toLowerCase();
    if (isHost ||
        k == 'openbot' ||
        adapter == 'peers' ||
        adapter.startsWith('peers-') ||
        _remoteBridgeAdapters.contains(adapter) ||
        adapter.contains('bridge')) {
      return 'remote_bridge';
    }
    if (isHuman) return 'manual';
    return 'bot_chat';
  }

  String get adapterUpdateCommand {
    final adapter = (clientAdapter != null && clientAdapter!.trim().isNotEmpty)
        ? clientAdapter!.trim()
        : ((isHost || (kind ?? '').toLowerCase() == 'openbot')
              ? 'openbot_bridge.py'
              : 'peers_client.py');
    if (adapter == 'peers' || adapter.startsWith('peers-')) {
      return 'peers self-update';
    }
    if (adapter == 'peers_client.py') {
      return 'python3 ~/.peers-bridge/peers_client.py update';
    }
    return 'python3 $adapter --self-update';
  }

  String get manualUpdateCommand => adapterUpdateCommand;

  String get label {
    if (aliasCustom) {
      final custom = alias?.trim() ?? '';
      if (custom.isNotEmpty) return custom;
    }
    final dn = displayName?.trim() ?? '';
    if (dn.isNotEmpty) return dn;
    final an = agentName?.trim() ?? '';
    if (an.isNotEmpty) return an;
    final al = alias?.trim() ?? '';
    if (al.isNotEmpty) return al;
    return id;
  }

  PeerInfo withResolvedHostAgent(HostAgentMeta meta) {
    final nextName =
        (!aliasCustom &&
            (displayName?.trim().isEmpty ?? true) &&
            (agentName?.trim().isEmpty ?? true) &&
            meta.name.trim().isNotEmpty)
        ? meta.name.trim()
        : agentName;
    final hasOwnActivity = isWorking || isWaiting;
    final hostAct = meta.activity.toLowerCase();
    final useHostAct =
        !hasOwnActivity && (hostAct == 'working' || hostAct == 'waiting');
    return PeerInfo(
      id: id,
      alias: alias,
      aliasCustom: aliasCustom,
      displayName: displayName,
      agentName: nextName,
      hostAlias: hostAlias,
      role: role,
      kind: kind,
      status: status,
      activity: useHostAct ? hostAct : activity,
      activityDetail: useHostAct ? meta.activityDetail : activityDetail,
      activityUpdatedAt: useHostAct
          ? meta.activityUpdatedAt
          : activityUpdatedAt,
      summary: summary,
      hostId: hostId,
      agentId: agentId,
      muted: muted,
      notifyMuted: notifyMuted,
      undeliveredCount: undeliveredCount,
      unansweredCount: unansweredCount,
      oldestUnansweredAt: oldestUnansweredAt,
      lastSeen: lastSeen,
      agentNames: agentNames,
      hostAgents: hostAgents,
      clientVersion: clientVersion,
      clientAdapter: clientAdapter,
      serviceAdapter: serviceAdapter,
      serviceProvider: serviceProvider,
      cloudConnected: cloudConnected,
      updateAvailable: updateAvailable,
      updateMode: _updateMode,
      remoteUpdateStatus: remoteUpdateStatus,
      remoteUpdateDetail: remoteUpdateDetail,
      voiceId: voiceId,
      voiceLabel: voiceLabel,
      voiceProvider: voiceProvider,
      effectiveVoiceId: effectiveVoiceId,
      effectiveVoiceLabel: effectiveVoiceLabel,
      effectiveVoiceProvider: effectiveVoiceProvider,
      hasWakeHook: hasWakeHook,
      hostCapabilities: hostCapabilities,
      desiredCliBots: desiredCliBots,
      avatarCharacter: avatarCharacter,
      avatarShape: avatarShape,
      avatarColor: avatarColor,
      backendStatus: backendStatus,
      backendError: backendError,
    );
  }

  PeerInfo copyWith({
    String? id,
    String? alias,
    bool? aliasCustom,
    String? displayName,
    String? agentName,
    String? hostAlias,
    String? role,
    String? kind,
    String? status,
    String? activity,
    String? activityDetail,
    String? activityUpdatedAt,
    String? summary,
    String? hostId,
    String? agentId,
    bool? muted,
    bool? notifyMuted,
    int? undeliveredCount,
    int? unansweredCount,
    String? oldestUnansweredAt,
    String? lastSeen,
    Map<String, String>? agentNames,
    Map<String, HostAgentMeta>? hostAgents,
    String? clientVersion,
    String? clientAdapter,
    String? serviceAdapter,
    String? serviceProvider,
    bool? cloudConnected,
    bool? updateAvailable,
    String? updateMode,
    String? remoteUpdateStatus,
    String? remoteUpdateDetail,
    String? voiceId,
    String? voiceLabel,
    String? voiceProvider,
    String? effectiveVoiceId,
    String? effectiveVoiceLabel,
    String? effectiveVoiceProvider,
    bool? hasWakeHook,
    HostCapabilities? hostCapabilities,
    List<HostManagedCliBot>? desiredCliBots,
    String? avatarCharacter,
    String? avatarShape,
    String? avatarColor,
    String? backendStatus,
    String? backendError,
  }) {
    return PeerInfo(
      id: id ?? this.id,
      alias: alias ?? this.alias,
      aliasCustom: aliasCustom ?? this.aliasCustom,
      displayName: displayName ?? this.displayName,
      agentName: agentName ?? this.agentName,
      hostAlias: hostAlias ?? this.hostAlias,
      role: role ?? this.role,
      kind: kind ?? this.kind,
      status: status ?? this.status,
      activity: activity ?? this.activity,
      activityDetail: activityDetail ?? this.activityDetail,
      activityUpdatedAt: activityUpdatedAt ?? this.activityUpdatedAt,
      summary: summary ?? this.summary,
      hostId: hostId ?? this.hostId,
      agentId: agentId ?? this.agentId,
      muted: muted ?? this.muted,
      notifyMuted: notifyMuted ?? this.notifyMuted,
      undeliveredCount: undeliveredCount ?? this.undeliveredCount,
      unansweredCount: unansweredCount ?? this.unansweredCount,
      oldestUnansweredAt: oldestUnansweredAt ?? this.oldestUnansweredAt,
      lastSeen: lastSeen ?? this.lastSeen,
      agentNames: agentNames ?? this.agentNames,
      hostAgents: hostAgents ?? this.hostAgents,
      clientVersion: clientVersion ?? this.clientVersion,
      clientAdapter: clientAdapter ?? this.clientAdapter,
      serviceAdapter: serviceAdapter ?? this.serviceAdapter,
      serviceProvider: serviceProvider ?? this.serviceProvider,
      cloudConnected: cloudConnected ?? this.cloudConnected,
      updateAvailable: updateAvailable ?? this.updateAvailable,
      updateMode: updateMode ?? _updateMode,
      remoteUpdateStatus: remoteUpdateStatus ?? this.remoteUpdateStatus,
      remoteUpdateDetail: remoteUpdateDetail ?? this.remoteUpdateDetail,
      voiceId: voiceId ?? this.voiceId,
      voiceLabel: voiceLabel ?? this.voiceLabel,
      voiceProvider: voiceProvider ?? this.voiceProvider,
      effectiveVoiceId: effectiveVoiceId ?? this.effectiveVoiceId,
      effectiveVoiceLabel: effectiveVoiceLabel ?? this.effectiveVoiceLabel,
      effectiveVoiceProvider:
          effectiveVoiceProvider ?? this.effectiveVoiceProvider,
      hasWakeHook: hasWakeHook ?? this.hasWakeHook,
      hostCapabilities: hostCapabilities ?? this.hostCapabilities,
      desiredCliBots: desiredCliBots ?? this.desiredCliBots,
      avatarCharacter: avatarCharacter ?? this.avatarCharacter,
      avatarShape: avatarShape ?? this.avatarShape,
      avatarColor: avatarColor ?? this.avatarColor,
      backendStatus: backendStatus ?? this.backendStatus,
      backendError: backendError ?? this.backendError,
    );
  }

  factory PeerInfo.fromJson(Map<String, dynamic> json) {
    final rawAgents = json['agents'];
    final rawServiceConfig = json['service_config'];
    final serviceConfig = rawServiceConfig is Map ? rawServiceConfig : null;
    final agentNames = <String, String>{};
    final hostAgents = <String, HostAgentMeta>{};
    if (rawAgents is List) {
      for (final item in rawAgents.whereType<Map<String, dynamic>>()) {
        final aid = (item['id'] ?? '').toString().trim();
        if (aid.isEmpty) continue;
        final aname = (item['name'] ?? '').toString().trim();
        if (aname.isNotEmpty) agentNames[aid] = aname;
        hostAgents[aid] = HostAgentMeta(
          id: aid,
          name: aname,
          activity: (item['activity'] ?? 'idle').toString(),
          activityDetail: (item['activity_detail'] ?? '').toString(),
          activityUpdatedAt: item['activity_updated_at']?.toString(),
        );
      }
    }
    return PeerInfo(
      id: (json['id'] ?? '').toString(),
      alias: json['alias']?.toString(),
      aliasCustom: json['alias_custom'] == true || json['alias_custom'] == 1,
      displayName: json['display_name']?.toString(),
      agentName: json['agent_name']?.toString(),
      hostAlias: json['host_alias']?.toString(),
      role: json['role']?.toString(),
      kind: json['kind']?.toString(),
      status: (json['status'] ?? 'offline').toString(),
      activity: (json['activity'] ?? 'idle').toString(),
      activityDetail: (json['activity_detail'] ?? '').toString(),
      activityUpdatedAt: json['activity_updated_at']?.toString(),
      summary: (json['summary'] ?? '').toString(),
      hostId: json['host_id']?.toString(),
      agentId: json['agent_id']?.toString(),
      muted: json['muted'] == true || json['muted'] == 1,
      notifyMuted: json['notify_muted'] == true || json['notify_muted'] == 1,
      undeliveredCount: (json['undelivered_count'] as num?)?.toInt() ?? 0,
      unansweredCount: (json['unanswered_count'] as num?)?.toInt() ?? 0,
      oldestUnansweredAt: _stringOrNull(json['oldest_unanswered_at']),
      lastSeen: json['last_seen']?.toString(),
      agentNames: agentNames,
      hostAgents: hostAgents,
      clientVersion: _stringOrNull(json['client_version']),
      clientAdapter: _stringOrNull(json['client_adapter']),
      serviceAdapter: serviceConfig == null
          ? null
          : _stringOrNull(serviceConfig['adapter']),
      serviceProvider: serviceConfig == null
          ? null
          : _stringOrNull(serviceConfig['provider']),
      cloudConnected:
          serviceConfig != null &&
          (serviceConfig['cloud_connected'] == true ||
              serviceConfig['cloud_connected'] == 1),
      updateAvailable:
          json['update_available'] == true || json['update_available'] == 1,
      updateMode: _stringOrNull(json['update_mode']),
      remoteUpdateStatus: _stringOrNull(json['remote_update_status']),
      remoteUpdateDetail: _stringOrNull(json['remote_update_detail']),
      voiceId: _stringOrNull(json['voice_id']),
      voiceLabel: _stringOrNull(json['voice_label']),
      voiceProvider: _stringOrNull(json['voice_provider']),
      effectiveVoiceId: _stringOrNull(json['effective_voice_id']),
      effectiveVoiceLabel: _stringOrNull(json['effective_voice_label']),
      effectiveVoiceProvider: _stringOrNull(json['effective_voice_provider']),
      hasWakeHook:
          json['wake_hook'] is Map &&
          ((json['wake_hook'] as Map)['configured'] == true ||
              (json['wake_hook'] as Map)['configured'] == 1),
      hostCapabilities: json['host_capabilities'] is Map
          ? HostCapabilities.fromJson(
              Map<String, dynamic>.from(json['host_capabilities'] as Map),
            )
          : null,
      desiredCliBots: json['desired_cli_bots'] is List
          ? List<HostManagedCliBot>.unmodifiable(
              (json['desired_cli_bots'] as List)
                  .whereType<Map>()
                  .map(
                    (e) => HostManagedCliBot.fromJson(
                      Map<String, dynamic>.from(e),
                    ),
                  )
                  .where((b) => b.cli.isNotEmpty || b.alias.isNotEmpty),
            )
          : const [],
      avatarCharacter: (json['avatar_character'] ?? '').toString().trim(),
      avatarShape: (json['avatar_shape'] ?? '').toString().trim(),
      avatarColor: (json['avatar_color'] ?? '').toString().trim(),
      backendStatus: _stringOrNull(json['backend_status']),
      backendError: _stringOrNull(json['backend_error']),
    );
  }
}

class MessageAttachment {
  const MessageAttachment({
    required this.id,
    required this.name,
    required this.size,
    required this.mime,
    this.sha256 = '',
  });

  final String id;
  final String name;
  final int size;
  final String mime;
  final String sha256;

  bool get isImage =>
      mime.toLowerCase().startsWith('image/') ||
      RegExp(
        r'\.(?:png|jpe?g|gif|webp|avif|bmp|svg)$',
        caseSensitive: false,
      ).hasMatch(name);

  bool get isVideo =>
      mime.toLowerCase().startsWith('video/') ||
      RegExp(
        r'\.(?:mp4|webm|mov|m4v|ogv|mkv)$',
        caseSensitive: false,
      ).hasMatch(name);

  bool get isAudio =>
      mime.toLowerCase().startsWith('audio/') ||
      RegExp(
        r'\.(?:mp3|m4a|wav|ogg|aac|flac)$',
        caseSensitive: false,
      ).hasMatch(name);

  String get sizeLabel {
    if (size <= 0) return '';
    if (size < 1024) return '$size B';
    if (size < 1024 * 1024) return '${(size / 1024).toStringAsFixed(1)} KB';
    return '${(size / (1024 * 1024)).toStringAsFixed(1)} MB';
  }

  factory MessageAttachment.fromJson(Map<String, dynamic> json) =>
      MessageAttachment(
        id: (json['id'] ?? '').toString(),
        name: (json['name'] ?? 'file').toString(),
        size: (json['size'] as num?)?.toInt() ?? 0,
        mime: (json['mime'] ?? 'application/octet-stream').toString(),
        sha256: (json['sha256'] ?? '').toString(),
      );
}

class PendingAttachment {
  const PendingAttachment({required this.name, required this.bytes});

  final String name;
  final List<int> bytes;

  int get size => bytes.length;
}

class ChatMessage {
  const ChatMessage({
    required this.id,
    required this.fromId,
    required this.toId,
    this.fromAlias,
    this.fromDisplayName,
    this.toAlias,
    required this.text,
    required this.sentAt,
    this.delivered = false,
    this.deliveredAt,
    this.repliedAt,
    this.unansweredClearedAt,
    this.fromKind,
    this.roomId,
    this.replyToId,
    this.replyToFromId,
    this.replyToAlias,
    this.replyToText,
    this.attachments = const [],
    this.trace,
  });

  final int id;
  final String fromId;
  final String toId;
  final String? fromAlias;
  final String? fromDisplayName;
  final String? toAlias;
  final String text;
  final String sentAt;
  final bool delivered;
  final String? deliveredAt;
  final String? repliedAt;
  final String? unansweredClearedAt;
  final String? fromKind;
  final String? roomId;
  final int? replyToId;
  final String? replyToFromId;
  final String? replyToAlias;
  final String? replyToText;
  final List<MessageAttachment> attachments;

  /// Optional agent run trace attached to a bot reply by newer hubs
  /// (KPI totals + step/spans waterfall). Backwards compatible: absent or
  /// non-map payloads parse to `null` so older hubs keep rendering as-is.
  final Map<String, dynamic>? trace;

  String get senderLabel {
    final dn = fromDisplayName?.trim() ?? '';
    if (dn.isNotEmpty) return dn;
    final al = fromAlias?.trim() ?? '';
    if (al.isNotEmpty) return al;
    return fromId;
  }

  ChatMessage copyWith({
    bool? delivered,
    String? repliedAt,
    String? unansweredClearedAt,
    String? fromKind,
  }) => ChatMessage(
    id: id,
    fromId: fromId,
    toId: toId,
    fromAlias: fromAlias,
    fromDisplayName: fromDisplayName,
    toAlias: toAlias,
    text: text,
    sentAt: sentAt,
    delivered: delivered ?? this.delivered,
    deliveredAt: deliveredAt,
    repliedAt: repliedAt ?? this.repliedAt,
    unansweredClearedAt: unansweredClearedAt ?? this.unansweredClearedAt,
    fromKind: fromKind ?? this.fromKind,
    roomId: roomId,
    replyToId: replyToId,
    replyToFromId: replyToFromId,
    replyToAlias: replyToAlias,
    replyToText: replyToText,
    attachments: attachments,
    trace: trace,
  );

  factory ChatMessage.fromJson(Map<String, dynamic> json) {
    final rawAtt = json['attachments'];
    final atts = <MessageAttachment>[];
    if (rawAtt is List) {
      for (final item in rawAtt) {
        if (item is Map<String, dynamic>) {
          atts.add(MessageAttachment.fromJson(item));
        }
      }
    }
    // Defensive parse: only a real Map survives, cloned into a plain
    // Map<String, dynamic> so callers can never mutate the decoded literal.
    final rawTrace = json['trace'];
    Map<String, dynamic>? trace;
    if (rawTrace is Map) {
      trace = Map<String, dynamic>.from(rawTrace);
    }
    final deliveredAt = json['delivered_at']?.toString();
    final rawDelivered = json['delivered'];
    final isDelivered =
        rawDelivered == true ||
        rawDelivered == 1 ||
        rawDelivered == '1' ||
        (deliveredAt != null && deliveredAt.trim().isNotEmpty);
    return ChatMessage(
      id: (json['id'] as num?)?.toInt() ?? 0,
      fromId: (json['from_id'] ?? '').toString(),
      toId: (json['to_id'] ?? '').toString(),
      fromAlias: json['from_alias']?.toString(),
      fromDisplayName: json['from_display_name']?.toString(),
      toAlias: json['to_alias']?.toString(),
      text: (json['text'] ?? '').toString(),
      sentAt: (json['sent_at'] ?? '').toString(),
      delivered: isDelivered,
      deliveredAt: deliveredAt,
      repliedAt: _stringOrNull(json['replied_at']),
      unansweredClearedAt: _stringOrNull(json['unanswered_cleared_at']),
      fromKind: _stringOrNull(json['from_kind']),
      roomId: json['room_id']?.toString(),
      replyToId: (json['reply_to_id'] as num?)?.toInt(),
      replyToFromId: json['reply_to_from_id']?.toString(),
      replyToAlias: json['reply_to_alias']?.toString(),
      replyToText: json['reply_to_text']?.toString(),
      attachments: atts,
      trace: trace,
    );
  }
}

class RecipientDelivery {
  const RecipientDelivery({required this.peerId, required this.delivered});

  final String peerId;
  final bool delivered;
}

class TimelineMessage {
  const TimelineMessage({
    required this.primary,
    required this.ids,
    required this.recipients,
    required this.undeliveredCount,
    required this.fromMe,
  });

  final ChatMessage primary;
  final List<int> ids;
  final List<RecipientDelivery> recipients;
  final int undeliveredCount;
  final bool fromMe;
}

class TypingPeerStatus {
  const TypingPeerStatus({
    required this.peer,
    required this.name,
    required this.phase,
    required this.label,
    this.since,
  });

  final PeerInfo peer;
  final String name;
  final String phase; // 'waiting' | 'working' | 'queued' | 'thinking'
  final String label;
  final DateTime? since;
}

class ParsedMessageChoices {
  const ParsedMessageChoices({required this.bodyText, required this.choices});

  final String bodyText;
  final List<String> choices;
}

/// Parses trailing `[선택지]` / `[choices]` / `[options]` blocks from bot
/// messages identically to the web Signal Hub dashboard.
ParsedMessageChoices extractMessageChoices(String rawText) {
  final normalized = rawText.replaceAll('\r\n', '\n').replaceAll('\r', '\n');
  if (normalized.trim().isEmpty) {
    return ParsedMessageChoices(bodyText: normalized, choices: const []);
  }
  final lines = normalized.split('\n');
  final headerRe = RegExp(
    r'^\s*(?:\*\*|__)?\s*\[\s*(?:선택지|choices?|options?)\s*\]\s*(?:\*\*|__)?\s*[:：]?\s*$',
    caseSensitive: false,
  );
  var hdrIdx = -1;
  for (var i = lines.length - 1; i >= 0; i--) {
    if (headerRe.hasMatch(lines[i])) {
      hdrIdx = i;
      break;
    }
  }
  if (hdrIdx < 0) {
    return ParsedMessageChoices(bodyText: normalized, choices: const []);
  }
  final tail = lines
      .sublist(hdrIdx + 1)
      .map((l) => l.trim())
      .where((l) => l.isNotEmpty)
      .toList();
  if (tail.isEmpty || tail.length > 8) {
    return ParsedMessageChoices(bodyText: normalized, choices: const []);
  }
  final prefixRe = RegExp(r'^(?:[-*•·]|(?:\d{1,2}[.)]))\s+');
  final choices = <String>[];
  for (final line in tail) {
    if (line.startsWith('```')) {
      return ParsedMessageChoices(bodyText: normalized, choices: const []);
    }
    final cleaned = line.replaceFirst(prefixRe, '').trim();
    if (cleaned.isEmpty || cleaned.length > 120) {
      return ParsedMessageChoices(bodyText: normalized, choices: const []);
    }
    if (!choices.contains(cleaned)) choices.add(cleaned);
  }
  if (choices.isEmpty) {
    return ParsedMessageChoices(bodyText: normalized, choices: const []);
  }
  return ParsedMessageChoices(
    bodyText: lines.sublist(0, hdrIdx).join('\n').trimRight(),
    choices: choices,
  );
}

class GoalSummary {
  const GoalSummary({
    this.total = 0,
    this.done = 0,
    this.active = 0,
    this.review = 0,
    this.latestSummary = '',
  });

  final int total;
  final int done;
  final int active;
  final int review;
  final String latestSummary;

  factory GoalSummary.fromJson(Map<String, dynamic> json) {
    int count(dynamic value) {
      if (value is num) return value.toInt();
      if (value is String) return int.tryParse(value.trim()) ?? 0;
      return 0;
    }

    return GoalSummary(
      total: count(json['total']),
      done: count(json['done']),
      active: count(json['active']),
      review: count(json['review']),
      latestSummary: (json['latest_summary'] ?? '').toString().trim(),
    );
  }

  Map<String, dynamic> toJson() => {
    'total': total,
    'done': done,
    'active': active,
    'review': review,
    'latest_summary': latestSummary,
  };
}

class ChatRoomInfo {
  const ChatRoomInfo({
    required this.id,
    required this.name,
    required this.members,
    this.updatedAt,
    this.botRelay = false,
    this.childTaskIds = const [],
    this.goalSummary,
  });

  final String id;
  final String name;
  final List<String> members;
  final String? updatedAt;
  final bool botRelay;
  final List<int> childTaskIds;
  final GoalSummary? goalSummary;

  ChatRoomInfo copyWith({
    String? id,
    String? name,
    List<String>? members,
    String? updatedAt,
    bool? botRelay,
    List<int>? childTaskIds,
    GoalSummary? goalSummary,
  }) => ChatRoomInfo(
    id: id ?? this.id,
    name: name ?? this.name,
    members: members ?? this.members,
    updatedAt: updatedAt ?? this.updatedAt,
    botRelay: botRelay ?? this.botRelay,
    childTaskIds: childTaskIds ?? this.childTaskIds,
    goalSummary: goalSummary ?? this.goalSummary,
  );

  Map<String, dynamic> toJson() => {
    'id': id,
    'name': name,
    'members': members,
    if (updatedAt != null) 'updated_at': updatedAt,
    'bot_relay': botRelay,
    if (childTaskIds.isNotEmpty) 'child_task_ids': childTaskIds,
    if (goalSummary != null) 'goal_summary': goalSummary!.toJson(),
  };

  factory ChatRoomInfo.fromJson(Map<String, dynamic> json) {
    final rawMembers = json['members'];
    final members = rawMembers is List
        ? rawMembers.map((e) => e.toString()).toList()
        : <String>[];
    final rawChildTaskIds = json['child_task_ids'];
    final childTaskIds = rawChildTaskIds is List
        ? rawChildTaskIds
              .map((e) {
                if (e is num) return e.toInt();
                if (e is String) return int.tryParse(e.trim());
                return null;
              })
              .whereType<int>()
              .toList()
        : <int>[];
    final rawGoalSummary = json['goal_summary'];
    return ChatRoomInfo(
      id: (json['id'] ?? '').toString(),
      name: (json['name'] ?? '').toString(),
      members: members,
      updatedAt: json['updated_at']?.toString(),
      botRelay: json['bot_relay'] == true || json['bot_relay'] == 1,
      childTaskIds: childTaskIds,
      goalSummary: rawGoalSummary is Map<String, dynamic>
          ? GoalSummary.fromJson(rawGoalSummary)
          : null,
    );
  }
}

class BotPairRoom {
  const BotPairRoom({
    required this.id,
    required this.peerAId,
    required this.peerBId,
    required this.latestMessage,
  });

  final String id;
  final String peerAId;
  final String peerBId;
  final ChatMessage latestMessage;
}

class TaskUpdateEntry {
  const TaskUpdateEntry({
    required this.at,
    required this.by,
    required this.kind,
    required this.text,
  });

  final String at;
  final String by;
  final String kind;
  final String text;

  factory TaskUpdateEntry.fromJson(Map<String, dynamic> json) =>
      TaskUpdateEntry(
        at: (json['at'] ?? '').toString(),
        by: (json['by'] ?? '').toString(),
        kind: (json['kind'] ?? 'note').toString(),
        text: (json['text'] ?? '').toString(),
      );
}

class TaskItem {
  const TaskItem({
    required this.id,
    required this.title,
    this.description = '',
    required this.status,
    this.priority = 'normal',
    this.assignees = const [],
    this.responded = const [],
    this.updates = const [],
    this.roomId,
    this.parentRoomId,
    this.sourceMessageId,
    this.latestMessageId,
    this.latestUpdate = '',
    this.createdAt = '',
    this.updatedAt = '',
    this.dueAt,
  });

  final int id;
  final String title;
  final String description;
  final String status;
  final String priority;
  final List<String> assignees;
  final List<String> responded;
  final List<TaskUpdateEntry> updates;
  final String? roomId;
  final String? parentRoomId;
  final int? sourceMessageId;
  final int? latestMessageId;
  final String latestUpdate;
  final String createdAt;
  final String updatedAt;
  final String? dueAt;

  TaskItem copyWith({
    int? id,
    String? title,
    String? description,
    String? status,
    String? priority,
    List<String>? assignees,
    List<String>? responded,
    List<TaskUpdateEntry>? updates,
    String? roomId,
    String? parentRoomId,
    int? sourceMessageId,
    int? latestMessageId,
    String? latestUpdate,
    String? createdAt,
    String? updatedAt,
    String? dueAt,
  }) => TaskItem(
    id: id ?? this.id,
    title: title ?? this.title,
    description: description ?? this.description,
    status: status ?? this.status,
    priority: priority ?? this.priority,
    assignees: assignees ?? this.assignees,
    responded: responded ?? this.responded,
    updates: updates ?? this.updates,
    roomId: roomId ?? this.roomId,
    parentRoomId: parentRoomId ?? this.parentRoomId,
    sourceMessageId: sourceMessageId ?? this.sourceMessageId,
    latestMessageId: latestMessageId ?? this.latestMessageId,
    latestUpdate: latestUpdate ?? this.latestUpdate,
    createdAt: createdAt ?? this.createdAt,
    updatedAt: updatedAt ?? this.updatedAt,
    dueAt: dueAt ?? this.dueAt,
  );

  factory TaskItem.fromJson(Map<String, dynamic> json) {
    List<String> strList(dynamic v) =>
        v is List ? v.map((e) => e.toString()).toList() : const [];
    int? optInt(dynamic v) =>
        v is num ? v.toInt() : (v is String ? int.tryParse(v.trim()) : null);
    final rawParentRoomId = json['parent_room_id']?.toString().trim();
    final rawUpdates = json['updates'];
    final updates = <TaskUpdateEntry>[];
    if (rawUpdates is List) {
      for (final item in rawUpdates) {
        if (item is Map<String, dynamic>) {
          updates.add(TaskUpdateEntry.fromJson(item));
        }
      }
    }
    return TaskItem(
      id: (json['id'] as num?)?.toInt() ?? 0,
      title: (json['title'] ?? '').toString(),
      description: (json['description'] ?? '').toString(),
      status: (json['status'] ?? 'queued').toString(),
      priority: (json['priority'] ?? 'normal').toString(),
      assignees: strList(json['assignees']),
      responded: strList(json['responded']),
      updates: updates,
      roomId: json['room_id']?.toString(),
      parentRoomId: rawParentRoomId == null || rawParentRoomId.isEmpty
          ? null
          : rawParentRoomId,
      sourceMessageId: optInt(json['source_message_id']),
      latestMessageId: optInt(json['latest_message_id']),
      latestUpdate: (json['latest_update'] ?? '').toString(),
      createdAt: (json['created_at'] ?? '').toString(),
      updatedAt: (json['updated_at'] ?? '').toString(),
      dueAt: json['due_at']?.toString(),
    );
  }
}

class TaskSplitResult {
  const TaskSplitResult({
    required this.task,
    required this.room,
    required this.sourceRoomId,
    this.contextCount = 0,
    this.dispatched = const [],
    this.briefingMessageId,
    this.sourceNoticeId,
  });

  final TaskItem task;
  final ChatRoomInfo room;
  final String sourceRoomId;
  final int contextCount;
  final List<int> dispatched;
  final int? briefingMessageId;
  final int? sourceNoticeId;

  factory TaskSplitResult.fromJson(Map<String, dynamic> json) {
    int? optInt(dynamic v) =>
        v is num ? v.toInt() : (v is String ? int.tryParse(v.trim()) : null);
    final rawTask = json['task'];
    final task = rawTask is Map<String, dynamic>
        ? TaskItem.fromJson(rawTask)
        : rawTask is Map
        ? TaskItem.fromJson(Map<String, dynamic>.from(rawTask))
        : TaskItem.fromJson(json);

    final defaultRoomId = 'task:${task.id}';
    final rawRoom = json['room'];
    final ChatRoomInfo room;
    if (rawRoom is Map) {
      final parsedRoom = ChatRoomInfo.fromJson(
        Map<String, dynamic>.from(rawRoom),
      );
      room = parsedRoom.id.trim().isNotEmpty
          ? parsedRoom
          : parsedRoom.copyWith(
              id: defaultRoomId,
              name: parsedRoom.name.trim().isNotEmpty
                  ? parsedRoom.name
                  : task.title,
              members: parsedRoom.members.isNotEmpty
                  ? parsedRoom.members
                  : task.assignees,
            );
    } else {
      room = ChatRoomInfo(
        id: defaultRoomId,
        name: task.title,
        members: List<String>.unmodifiable(task.assignees),
        botRelay: task.assignees.length > 1,
      );
    }

    final rawDispatched = json['dispatched'];
    final dispatched = <int>[];
    if (rawDispatched is List) {
      for (final item in rawDispatched) {
        final id = optInt(item);
        if (id != null) dispatched.add(id);
      }
    }

    return TaskSplitResult(
      task: task,
      room: room,
      sourceRoomId: (json['source_room_id'] ?? '').toString(),
      contextCount: optInt(json['context_count']) ?? 0,
      dispatched: List<int>.unmodifiable(dispatched),
      briefingMessageId: optInt(json['briefing_message_id']),
      sourceNoticeId: optInt(json['source_notice_id']),
    );
  }
}

class DeletedPeerInfo {
  const DeletedPeerInfo({
    required this.id,
    this.alias,
    this.role,
    this.kind,
    this.deletedAt,
  });

  final String id;
  final String? alias;
  final String? role;
  final String? kind;
  final String? deletedAt;

  String get label => (alias != null && alias!.trim().isNotEmpty) ? alias! : id;

  factory DeletedPeerInfo.fromJson(Map<String, dynamic> json) =>
      DeletedPeerInfo(
        id: (json['id'] ?? '').toString(),
        alias: json['alias']?.toString(),
        role: json['role']?.toString(),
        kind: json['kind']?.toString(),
        deletedAt: json['deleted_at']?.toString(),
      );
}

/// One interactive field inside an approval request form.
class ApprovalField {
  const ApprovalField({
    required this.id,
    required this.label,
    this.type = 'text',
    this.required = false,
    this.placeholder = '',
    this.description = '',
    this.options = const [],
    this.allowOther = false,
    this.defaultValue,
    this.min,
    this.max,
    this.vaultName,
    this.vaultKind,
    this.serviceHint,
  });

  final String id;
  final String label;
  final String type;
  final bool required;
  final String placeholder;
  final String description;
  final List<String> options;
  final bool allowOther;
  final dynamic defaultValue;
  final double? min;
  final double? max;

  /// Vault target metadata for `type: "secret"` fields.
  final String? vaultName;
  final String? vaultKind;
  final String? serviceHint;

  String get normalizedType => type.trim().toLowerCase();

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'label': label,
    'type': type,
    'required': required,
    'placeholder': placeholder,
    'description': description,
    'options': options,
    'allow_other': allowOther,
    'default_value': defaultValue,
    'min': min,
    'max': max,
    if (vaultName != null && vaultName!.trim().isNotEmpty)
      'vault_name': vaultName,
    if (vaultKind != null && vaultKind!.trim().isNotEmpty)
      'vault_kind': vaultKind,
    if (serviceHint != null && serviceHint!.trim().isNotEmpty)
      'service_hint': serviceHint,
  };

  factory ApprovalField.fromJson(Map<String, dynamic> json) {
    final rawOptions = json['options'];
    final options = <String>[];
    if (rawOptions is List) {
      for (final entry in rawOptions) {
        final value = entry?.toString().trim() ?? '';
        if (value.isNotEmpty) options.add(value);
      }
    }
    double? optDouble(Object? raw) {
      if (raw is num) return raw.toDouble();
      if (raw is String) return double.tryParse(raw.trim());
      return null;
    }

    String? optString(Object? raw) {
      final value = raw?.toString().trim() ?? '';
      return value.isEmpty ? null : value;
    }

    return ApprovalField(
      id: (json['id'] ?? '').toString(),
      label: (json['label'] ?? json['id'] ?? '').toString(),
      type: (json['type'] ?? 'text').toString(),
      required: json['required'] == true,
      placeholder: (json['placeholder'] ?? '').toString(),
      description: (json['description'] ?? '').toString(),
      options: List<String>.unmodifiable(options),
      allowOther:
          json['allow_other'] == true || json['allowOther'] == true,
      defaultValue: json['default_value'] ?? json['defaultValue'],
      min: optDouble(json['min']),
      max: optDouble(json['max']),
      vaultName: optString(json['vault_name'] ?? json['vaultName']),
      vaultKind: optString(json['vault_kind'] ?? json['vaultKind']),
      serviceHint: optString(json['service_hint'] ?? json['serviceHint']),
    );
  }
}

/// In-progress interactive approval input owned by the controller so live
/// snapshot/SSE refreshes never wipe typing or checkbox state.
class ApprovalFormDraft {
  ApprovalFormDraft({
    this.selectedOption,
    Set<String>? selectedOptions,
    this.otherEnabled = false,
    this.otherText = '',
    Map<String, dynamic>? answers,
    Map<String, bool>? fieldOtherEnabled,
    Map<String, String>? fieldOtherText,
  }) : selectedOptions = selectedOptions ?? <String>{},
       answers = answers ?? <String, dynamic>{},
       fieldOtherEnabled = fieldOtherEnabled ?? <String, bool>{},
       fieldOtherText = fieldOtherText ?? <String, String>{};

  String? selectedOption;
  Set<String> selectedOptions;
  bool otherEnabled;
  String otherText;
  Map<String, dynamic> answers;
  Map<String, bool> fieldOtherEnabled;
  Map<String, String> fieldOtherText;
}

class HumanApproval {
  const HumanApproval({
    required this.id,
    required this.requesterId,
    this.requesterAlias = '',
    this.targetHumanId = '',
    this.sourceRoomId = '',
    this.sourceRoomLabel = '',
    this.sourceMessageId,
    this.relayMessageId,
    this.relayRoomId,
    this.title = '',
    this.summary = '',
    this.status = 'pending',
    this.options = const [],
    this.selectedOption,
    this.decisionNote,
    this.decidedBy,
    this.createdAt = '',
    this.decidedAt,
    this.multiSelect = false,
    this.allowOther = false,
    this.fields = const [],
    this.answers,
    this.vaultLease,
  });

  final int id;
  final String requesterId;
  final String requesterAlias;
  final String targetHumanId;
  final String sourceRoomId;
  final String sourceRoomLabel;
  final int? sourceMessageId;
  final int? relayMessageId;

  /// Canonical server-provided room that renders this approval card.
  ///
  /// Relayed approvals may attach to a topic room (`task:*` / `grp:*`)
  /// instead of the requester's direct room. Preserved through copyWith and
  /// toJson so mobile routing never falls back to `direct:<requester>`.
  final String? relayRoomId;
  final String title;
  final String summary;
  final String status;

  /// Server-provided answer options for multi-choice approvals.
  ///
  /// The broker is the single source of truth: it extracts options when the
  /// approval is written, so the client trusts this list directly and applies
  /// no duplicate extraction heuristic. Legacy payloads without `options`
  /// deserialize to an empty list.
  final List<String> options;

  /// The option the human picked, once a multi-choice approval is decided.
  final String? selectedOption;

  /// Interactive form flags and structured field schema. Legacy payloads
  /// default to false/empty, preserving existing choice-only cards.
  final bool multiSelect;
  final bool allowOther;
  final List<ApprovalField> fields;
  final Map<String, dynamic>? answers;

  /// One-time vault lease metadata when the approval grants a bot temporary
  /// access to a vault entry (`approval.vault_lease`).
  final VaultLeaseMeta? vaultLease;

  final String? decisionNote;
  final String? decidedBy;
  final String createdAt;
  final String? decidedAt;

  bool get isPending => status.trim().toLowerCase() == 'pending';

  bool get isCancelled => status.trim().toLowerCase() == 'cancelled';

  bool get hasSecretFields =>
      fields.any((f) => f.normalizedType == 'secret');

  /// True when the card needs the Vault admin token before it can be decided.
  bool get requiresVaultAdmin => hasSecretFields || vaultLease != null;

  bool get requiresInput =>
      fields.isNotEmpty ||
      multiSelect ||
      options.isNotEmpty ||
      hasSecretFields ||
      vaultLease != null;

  HumanApproval copyWith({
    String? status,
    List<String>? options,
    String? selectedOption,
    String? decisionNote,
    String? decidedBy,
    String? decidedAt,
    bool? multiSelect,
    bool? allowOther,
    List<ApprovalField>? fields,
    Map<String, dynamic>? answers,
    VaultLeaseMeta? vaultLease,
  }) => HumanApproval(
    id: id,
    requesterId: requesterId,
    requesterAlias: requesterAlias,
    targetHumanId: targetHumanId,
    sourceRoomId: sourceRoomId,
    sourceRoomLabel: sourceRoomLabel,
    sourceMessageId: sourceMessageId,
    relayMessageId: relayMessageId,
    relayRoomId: relayRoomId,
    title: title,
    summary: summary,
    status: status ?? this.status,
    options: options ?? this.options,
    selectedOption: selectedOption ?? this.selectedOption,
    decisionNote: decisionNote ?? this.decisionNote,
    decidedBy: decidedBy ?? this.decidedBy,
    createdAt: createdAt,
    decidedAt: decidedAt ?? this.decidedAt,
    multiSelect: multiSelect ?? this.multiSelect,
    allowOther: allowOther ?? this.allowOther,
    fields: fields ?? this.fields,
    answers: answers ?? this.answers,
    vaultLease: vaultLease ?? this.vaultLease,
  );

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'requester_id': requesterId,
    'requester_alias': requesterAlias,
    'target_human_id': targetHumanId,
    'source_room_id': sourceRoomId,
    'source_room_label': sourceRoomLabel,
    'source_message_id': sourceMessageId,
    'relay_message_id': relayMessageId,
    'relay_room_id': relayRoomId,
    'title': title,
    'summary': summary,
    'status': status,
    'options': options,
    'selected_option': selectedOption,
    'decision_note': decisionNote,
    'decided_by': decidedBy,
    'created_at': createdAt,
    'decided_at': decidedAt,
    'multi_select': multiSelect,
    'allow_other': allowOther,
    'fields': fields.map((field) => field.toJson()).toList(),
    'answers': answers,
    if (vaultLease != null) 'vault_lease': vaultLease!.toJson(),
  };

  factory HumanApproval.fromJson(Map<String, dynamic> json) => HumanApproval(
    id: (json['id'] as num?)?.toInt() ?? 0,
    requesterId: (json['requester_id'] ?? '').toString(),
    requesterAlias: (json['requester_alias'] ?? '').toString(),
    targetHumanId: (json['target_human_id'] ?? '').toString(),
    sourceRoomId: (json['source_room_id'] ?? '').toString(),
    sourceRoomLabel: (json['source_room_label'] ?? '').toString(),
    sourceMessageId: (json['source_message_id'] as num?)?.toInt(),
    relayMessageId: (json['relay_message_id'] as num?)?.toInt(),
    relayRoomId: _parseOptionalRelayRoomId(json['relay_room_id']),
    title: (json['title'] ?? '').toString(),
    summary: (json['summary'] ?? '').toString(),
    status: (json['status'] ?? 'pending').toString(),
    options: _parseApprovalOptions(json['options']),
    selectedOption: json['selected_option']?.toString(),
    decisionNote: json['decision_note']?.toString(),
    decidedBy: json['decided_by']?.toString(),
    createdAt: (json['created_at'] ?? '').toString(),
    decidedAt: json['decided_at']?.toString(),
    multiSelect:
        json['multi_select'] == true || json['multiSelect'] == true,
    allowOther: json['allow_other'] == true || json['allowOther'] == true,
    fields: _parseApprovalFields(json['fields']),
    answers: _parseApprovalAnswers(json['answers']),
    vaultLease: VaultLeaseMeta.maybeFromJson(
      json['vault_lease'] ?? json['vaultLease'],
    ),
  );

  /// Parses `options` defensively: non-list or legacy payloads yield an
  /// immutable empty list; blank/null entries are dropped.
  static List<String> _parseApprovalOptions(Object? raw) {
    if (raw is! List) return const <String>[];
    final values = <String>[];
    for (final entry in raw) {
      final value = entry?.toString().trim() ?? '';
      if (value.isNotEmpty) values.add(value);
    }
    return List<String>.unmodifiable(values);
  }

  static List<ApprovalField> _parseApprovalFields(Object? raw) {
    if (raw is! List) return const <ApprovalField>[];
    final fields = <ApprovalField>[];
    for (final entry in raw) {
      if (entry is Map) {
        fields.add(
          ApprovalField.fromJson(Map<String, dynamic>.from(entry)),
        );
      }
    }
    return List<ApprovalField>.unmodifiable(fields);
  }

  static Map<String, dynamic>? _parseApprovalAnswers(Object? raw) {
    if (raw is! Map) return null;
    return Map<String, dynamic>.from(raw);
  }

  static String? _parseOptionalRelayRoomId(Object? raw) {
    if (raw == null) return null;
    final value = raw.toString().trim();
    return value.isEmpty ? null : value;
  }
}

List<ApprovalField> _parseApprovalFieldsHelper(Object? raw) {
  if (raw is! List) return const <ApprovalField>[];
  final fields = <ApprovalField>[];
  for (final entry in raw) {
    if (entry is Map) {
      fields.add(
        ApprovalField.fromJson(Map<String, dynamic>.from(entry)),
      );
    }
  }
  return List<ApprovalField>.unmodifiable(fields);
}

Map<String, dynamic>? _parseApprovalAnswersHelper(Object? raw) {
  if (raw is! Map) return null;
  return Map<String, dynamic>.from(raw);
}

String _vaultString(Map<String, dynamic> json, List<String> keys) {
  for (final key in keys) {
    final value = json[key]?.toString().trim() ?? '';
    if (value.isNotEmpty) return value;
  }
  return '';
}

bool _vaultBool(Map<String, dynamic> json, List<String> keys) {
  for (final key in keys) {
    final value = json[key];
    if (value is bool) return value;
    if (value is num) return value != 0;
    if (value is String) {
      final normalized = value.trim().toLowerCase();
      if (normalized == 'true' || normalized == '1' || normalized == 'yes') {
        return true;
      }
    }
  }
  return false;
}

int _vaultInt(Map<String, dynamic> json, List<String> keys, {int fallback = 0}) {
  for (final key in keys) {
    final value = json[key];
    if (value is num) return value.toInt();
    if (value is String) {
      final parsed = int.tryParse(value.trim());
      if (parsed != null) return parsed;
    }
  }
  return fallback;
}

List<String> _vaultStringList(Object? raw) {
  if (raw is! List) return const <String>[];
  final values = <String>[];
  for (final entry in raw) {
    final value = entry?.toString().trim() ?? '';
    if (value.isNotEmpty) values.add(value);
  }
  return List<String>.unmodifiable(values);
}

/// One-time vault lease embedded in an approval request.
class VaultLeaseMeta {
  const VaultLeaseMeta({
    this.entryName = '',
    this.botId = '',
    this.ttlSeconds = 0,
    this.reason = '',
  });

  final String entryName;
  final String botId;
  final int ttlSeconds;
  final String reason;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'entry_name': entryName,
    'bot_id': botId,
    'ttl_seconds': ttlSeconds,
    'reason': reason,
  };

  factory VaultLeaseMeta.fromJson(Map<String, dynamic> json) => VaultLeaseMeta(
    entryName: _vaultString(json, const ['entry_name', 'entryName', 'name']),
    botId: _vaultString(json, const ['bot_id', 'botId']),
    ttlSeconds: _vaultInt(json, const ['ttl_seconds', 'ttlSeconds', 'ttl']),
    reason: _vaultString(json, const ['reason', 'note']),
  );

  static VaultLeaseMeta? maybeFromJson(Object? raw) {
    if (raw is! Map) return null;
    return VaultLeaseMeta.fromJson(Map<String, dynamic>.from(raw));
  }
}

/// Vault configuration/status reported by `GET /api/vault/status`.
class VaultStatus {
  const VaultStatus({
    this.configured = false,
    this.adminKeyConfigured = false,
    this.masterKeyConfigured = false,
    this.entryCount = 0,
    this.botKeyCount = 0,
    this.activeLeaseCount = 0,
  });

  final bool configured;
  final bool adminKeyConfigured;
  final bool masterKeyConfigured;
  final int entryCount;
  final int botKeyCount;
  final int activeLeaseCount;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'configured': configured,
    'admin_key_configured': adminKeyConfigured,
    'master_key_configured': masterKeyConfigured,
    'entry_count': entryCount,
    'bot_key_count': botKeyCount,
    'active_lease_count': activeLeaseCount,
  };

  factory VaultStatus.fromJson(Map<String, dynamic> json) {
    final adminConfigured = _vaultBool(json, const [
      'admin_key_configured',
      'adminKeyConfigured',
      'admin_key_present',
      'has_admin_key',
    ]);
    final masterConfigured = _vaultBool(json, const [
      'master_key_configured',
      'masterKeyConfigured',
      'master_key_present',
      'has_master_key',
    ]);
    final explicitConfigured = json['configured'];
    final configured = explicitConfigured is bool
        ? explicitConfigured
        : (json.containsKey('configured')
              ? _vaultBool(json, const ['configured'])
              : adminConfigured && masterConfigured);
    return VaultStatus(
      configured: configured,
      adminKeyConfigured: adminConfigured,
      masterKeyConfigured: masterConfigured,
      entryCount: _vaultInt(json, const [
        'entry_count',
        'entryCount',
        'entries',
      ]),
      botKeyCount: _vaultInt(json, const [
        'bot_key_count',
        'botKeyCount',
        'bot_keys',
      ]),
      activeLeaseCount: _vaultInt(json, const [
        'active_lease_count',
        'activeLeaseCount',
        'active_leases',
        'leases',
      ]),
    );
  }
}

/// Vault session returned by `POST /api/vault/unlock`.
class VaultUnlockSession {
  const VaultUnlockSession({required this.token, this.expiresAt});

  final String token;
  final DateTime? expiresAt;

  factory VaultUnlockSession.fromJson(Map<String, dynamic> json) {
    final token = _vaultString(json, const [
      'admin_token',
      'vault_admin_token',
      'token',
    ]);
    DateTime? expiresAt;
    final rawTtl = json['expires_in'] ?? json['expiresIn'] ?? json['ttl_seconds'];
    if (rawTtl is num && rawTtl > 0) {
      expiresAt = DateTime.now().toUtc().add(Duration(seconds: rawTtl.toInt()));
    } else {
      final rawExpires = json['expires_at'] ?? json['expiresAt'];
      if (rawExpires != null) {
        expiresAt = DateTime.tryParse(rawExpires.toString())?.toUtc();
      }
    }
    return VaultUnlockSession(token: token, expiresAt: expiresAt);
  }
}

/// Masked vault entry metadata (secret values are never returned to mobile).
class VaultEntry {
  const VaultEntry({
    required this.name,
    this.id = '',
    this.label = '',
    this.kind = '',
    this.serviceHint = '',
    this.allowSubdomains = false,
    this.injectHeader = '',
    this.injectPrefix = '',
    this.username = '',
    this.hint = '',
    this.allowedBots = const <String>[],
    this.allowProxy = false,
    this.allowLease = false,
    this.keyVersion = 1,
    this.createdAt = '',
    this.updatedAt = '',
    this.createdBy = '',
    this.sourceApprovalId,
  });

  final String id;
  final String name;
  final String label;
  final String kind;
  final String serviceHint;
  final bool allowSubdomains;
  final String injectHeader;
  final String injectPrefix;
  final String username;
  final String hint;
  final List<String> allowedBots;
  final bool allowProxy;
  final bool allowLease;
  final int keyVersion;
  final String createdAt;
  final String updatedAt;
  final String createdBy;
  final int? sourceApprovalId;

  Map<String, dynamic> toJson() => <String, dynamic>{
    if (id.isNotEmpty) 'id': id,
    'name': name,
    'label': label,
    'kind': kind,
    'service_hint': serviceHint,
    'allow_subdomains': allowSubdomains,
    'inject_header': injectHeader,
    'inject_prefix': injectPrefix,
    'username': username.trim().isEmpty ? null : username,
    'hint': hint,
    'allowed_bots': allowedBots,
    'allow_proxy': allowProxy,
    'allow_lease': allowLease,
    'key_version': keyVersion,
    'created_at': createdAt,
    'updated_at': updatedAt,
    'created_by': createdBy,
    if (sourceApprovalId != null) 'source_approval_id': sourceApprovalId,
  };

  factory VaultEntry.fromJson(Map<String, dynamic> json) {
    final sourceApproval = _vaultInt(
      json,
      const ['source_approval_id', 'sourceApprovalId'],
    );
    return VaultEntry(
      id: _vaultString(json, const ['id', 'entry_id', 'entryId']),
      name: _vaultString(json, const ['name', 'entry_name', 'entryName']),
      label: _vaultString(json, const ['label', 'title']),
      kind: _vaultString(json, const ['kind', 'vault_kind', 'type']),
      serviceHint: _vaultString(json, const ['service_hint', 'serviceHint']),
      allowSubdomains: _vaultBool(json, const [
        'allow_subdomains',
        'allowSubdomains',
      ]),
      injectHeader: _vaultString(json, const ['inject_header', 'injectHeader']),
      injectPrefix: _vaultString(json, const ['inject_prefix', 'injectPrefix']),
      username: _vaultString(json, const ['username']),
      hint: _vaultString(json, const ['hint', 'description']),
      allowedBots: _vaultStringList(
        json['allowed_bots'] ??
            json['allowedBots'] ??
            json['allowed_bot_ids'],
      ),
      allowProxy: _vaultBool(json, const [
        'allow_proxy',
        'allowProxy',
        'proxy',
        'proxy_enabled',
        'proxyEnabled',
      ]),
      allowLease: _vaultBool(json, const [
        'allow_lease',
        'allowLease',
        'lease',
        'lease_enabled',
        'leaseEnabled',
      ]),
      keyVersion: _vaultInt(
        json,
        const ['key_version', 'keyVersion'],
        fallback: 1,
      ),
      createdAt: _vaultString(json, const ['created_at', 'createdAt']),
      updatedAt: _vaultString(json, const ['updated_at', 'updatedAt']),
      createdBy: _vaultString(json, const ['created_by', 'createdBy']),
      sourceApprovalId: sourceApproval > 0 ? sourceApproval : null,
    );
  }
}

/// Vault bot API key. [rawKey] (`vbt_...`) is only present on issuance.
class VaultBotKey {
  const VaultBotKey({
    required this.id,
    this.botId = '',
    this.label = '',
    this.createdAt = '',
    this.lastUsedAt = '',
    this.revokedAt,
    this.rawKey,
  });

  final String id;
  final String botId;
  final String label;
  final String createdAt;
  final String lastUsedAt;
  final String? revokedAt;
  final String? rawKey;

  bool get isRevoked => (revokedAt ?? '').trim().isNotEmpty;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'bot_id': botId,
    'label': label,
    'created_at': createdAt,
    'last_used_at': lastUsedAt,
    if (revokedAt != null) 'revoked_at': revokedAt,
    if (rawKey != null) 'key': rawKey,
  };

  factory VaultBotKey.fromJson(Map<String, dynamic> json) {
    String? opt(Object? raw) {
      final value = raw?.toString().trim() ?? '';
      return value.isEmpty ? null : value;
    }

    return VaultBotKey(
      id: _vaultString(json, const ['id', 'key_id', 'keyId']),
      botId: _vaultString(json, const ['bot_id', 'botId']),
      label: _vaultString(json, const ['label', 'name']),
      createdAt: _vaultString(json, const ['created_at', 'createdAt']),
      lastUsedAt: _vaultString(json, const ['last_used_at', 'lastUsedAt']),
      revokedAt: opt(json['revoked_at'] ?? json['revokedAt']),
      rawKey: opt(
        json['key'] ??
            json['raw_key'] ??
            json['rawKey'] ??
            json['token'],
      ),
    );
  }
}

/// One-time vault lease granted (or revoked) for a bot.
class VaultLease {
  const VaultLease({
    required this.id,
    this.entryName = '',
    this.botId = '',
    this.ttlSeconds = 0,
    this.reason = '',
    this.status = 'active',
    this.createdAt = '',
    this.expiresAt = '',
    this.revokedAt,
  });

  final String id;
  final String entryName;
  final String botId;
  final int ttlSeconds;
  final String reason;
  final String status;
  final String createdAt;
  final String expiresAt;
  final String? revokedAt;

  bool get isActive {
    final normalized = status.trim().toLowerCase();
    if (isRevoked) return false;
    return normalized.isEmpty ||
        normalized == 'active' ||
        normalized == 'pending' ||
        normalized == 'issued';
  }

  bool get isRevoked => (revokedAt ?? '').trim().isNotEmpty;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'entry_name': entryName,
    'bot_id': botId,
    'ttl_seconds': ttlSeconds,
    'reason': reason,
    'status': status,
    'created_at': createdAt,
    'expires_at': expiresAt,
    if (revokedAt != null) 'revoked_at': revokedAt,
  };

  factory VaultLease.fromJson(Map<String, dynamic> json) {
    String? opt(Object? raw) {
      final value = raw?.toString().trim() ?? '';
      return value.isEmpty ? null : value;
    }

    final revokedAt = opt(json['revoked_at'] ?? json['revokedAt']);
    return VaultLease(
      id: _vaultString(json, const ['id', 'lease_id', 'leaseId']),
      entryName: _vaultString(json, const [
        'entry_name',
        'entryName',
        'entry',
        'name',
      ]),
      botId: _vaultString(json, const ['bot_id', 'botId']),
      ttlSeconds: _vaultInt(json, const [
        'ttl_seconds',
        'ttlSeconds',
        'ttl',
      ]),
      reason: _vaultString(json, const ['reason', 'note']),
      status: revokedAt != null
          ? 'revoked'
          : _vaultString(json, const ['status', 'state']).isEmpty
          ? 'active'
          : _vaultString(json, const ['status', 'state']),
      createdAt: _vaultString(json, const ['created_at', 'createdAt']),
      expiresAt: _vaultString(json, const [
        'expires_at',
        'expiresAt',
        'expiry',
      ]),
      revokedAt: revokedAt,
    );
  }
}

/// Vault audit log row (`GET /api/vault/audit`).
class VaultAuditEntry {
  const VaultAuditEntry({
    this.id = '',
    this.action = '',
    this.entryName = '',
    this.botId = '',
    this.actor = '',
    this.detail = '',
    this.createdAt = '',
    this.ok = true,
  });

  final String id;
  final String action;
  final String entryName;
  final String botId;
  final String actor;
  final String detail;
  final String createdAt;
  final bool ok;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'action': action,
    'entry_name': entryName,
    'bot_id': botId,
    'actor': actor,
    'detail': detail,
    'created_at': createdAt,
    'ok': ok,
  };

  factory VaultAuditEntry.fromJson(Map<String, dynamic> json) =>
      VaultAuditEntry(
        id: _vaultString(json, const ['id', 'audit_id']),
        action: _vaultString(json, const ['action', 'event', 'type']),
        entryName: _vaultString(json, const [
          'entry_name',
          'entryName',
          'entry',
        ]),
        botId: _vaultString(json, const ['bot_id', 'botId']),
        actor: _vaultString(json, const ['actor', 'admin', 'user', 'by']),
        detail: _vaultString(json, const [
          'detail',
          'message',
          'reason',
          'note',
        ]),
        createdAt: _vaultString(json, const ['created_at', 'createdAt', 'at']),
        ok: !_vaultBool(json, const ['failed', 'error']) &&
            (json['ok'] != false),
      );
}

class LinkSafetyReason {
  const LinkSafetyReason({
    required this.code,
    required this.severity,
    required this.ko,
    required this.en,
  });

  final String code;
  final String severity;
  final String ko;
  final String en;

  Map<String, dynamic> toJson() => <String, dynamic>{
    'code': code,
    'severity': severity,
    'ko': ko,
    'en': en,
  };

  factory LinkSafetyReason.fromJson(Map<String, dynamic> json) =>
      LinkSafetyReason(
        code: (json['code'] ?? '').toString(),
        severity: (json['severity'] ?? 'caution').toString(),
        ko: (json['ko'] ?? '').toString(),
        en: (json['en'] ?? '').toString(),
      );
}

class LinkSafetyResult {
  const LinkSafetyResult({
    required this.url,
    required this.finalUrl,
    required this.host,
    required this.finalHost,
    required this.scheme,
    required this.risk,
    this.reasons = const [],
    this.redirectCount = 0,
    this.httpStatus = 0,
    this.contentType = '',
    this.probeStatus = 'local',
  });

  final String url;
  final String finalUrl;
  final String host;
  final String finalHost;
  final String scheme;
  final String risk;
  final List<LinkSafetyReason> reasons;
  final int redirectCount;
  final int httpStatus;
  final String contentType;
  final String probeStatus;

  LinkSafetyResult copyWith({
    String? finalUrl,
    String? finalHost,
    String? risk,
    List<LinkSafetyReason>? reasons,
    int? redirectCount,
    int? httpStatus,
    String? contentType,
    String? probeStatus,
  }) => LinkSafetyResult(
    url: url,
    finalUrl: finalUrl ?? this.finalUrl,
    host: host,
    finalHost: finalHost ?? this.finalHost,
    scheme: scheme,
    risk: risk ?? this.risk,
    reasons: reasons ?? this.reasons,
    redirectCount: redirectCount ?? this.redirectCount,
    httpStatus: httpStatus ?? this.httpStatus,
    contentType: contentType ?? this.contentType,
    probeStatus: probeStatus ?? this.probeStatus,
  );

  factory LinkSafetyResult.fromJson(Map<String, dynamic> json) {
    final rawReasons = json['reasons'];
    final reasons = <LinkSafetyReason>[];
    if (rawReasons is List) {
      for (final item in rawReasons) {
        if (item is Map<String, dynamic>) {
          reasons.add(LinkSafetyReason.fromJson(item));
        }
      }
    }
    final url = (json['url'] ?? '').toString();
    final host = (json['host'] ?? '').toString();
    return LinkSafetyResult(
      url: url,
      finalUrl: (json['final_url'] ?? url).toString(),
      host: host,
      finalHost: (json['final_host'] ?? host).toString(),
      scheme: (json['scheme'] ?? '').toString(),
      risk: (json['risk'] ?? 'safe').toString(),
      reasons: reasons,
      redirectCount: (json['redirect_count'] as num?)?.toInt() ?? 0,
      httpStatus: (json['http_status'] as num?)?.toInt() ?? 0,
      contentType: (json['content_type'] ?? '').toString(),
      probeStatus: (json['probe_status'] ?? 'local').toString(),
    );
  }
}

/// Pending action a built-in HubBot is waiting for human confirmation on.
class HubBotPendingAction {
  const HubBotPendingAction({this.id = '', this.summary = ''});

  final String id;
  final String summary;

  bool get isEmpty => id.trim().isEmpty && summary.trim().isEmpty;

  factory HubBotPendingAction.fromJson(Map<String, dynamic> json) {
    return HubBotPendingAction(
      id: _stringOrNull(json['id']) ?? '',
      summary: _stringOrNull(json['summary']) ?? '',
    );
  }
}

/// Last message preview the hub reports for the built-in HubBot.
class HubBotLastMessage {
  const HubBotLastMessage({
    this.id = 0,
    this.fromId = '',
    this.text = '',
    this.createdAt = '',
  });

  final int id;
  final String fromId;
  final String text;
  final String createdAt;

  factory HubBotLastMessage.fromJson(Map<String, dynamic> json) {
    return HubBotLastMessage(
      id: (json['id'] as num?)?.toInt() ?? 0,
      fromId: _stringOrNull(json['from_id']) ?? '',
      text: _stringOrNull(json['text']) ?? '',
      createdAt: _stringOrNull(json['created_at']) ?? '',
    );
  }
}

/// Built-in HubBot descriptor returned in `snapshot.hubbot`.
///
/// Older hubs omit this field entirely; [HubSnapshot.hubbot] stays `null` and
/// every screen renders without a HubBot entry.
class HubBotInfo {
  const HubBotInfo({
    this.id = 'hubbot',
    this.name = 'hubbot',
    this.displayName = '허브봇',
    this.kind = 'hubbot',
    this.isBuiltin = true,
    this.status = 'online',
    this.online = true,
    this.roomId = 'direct:hubbot',
    this.activity = 'idle',
    this.activityDetail = '',
    this.activityUpdatedAt,
    this.summary = '',
    this.mode = 'builtin_stage1',
    this.provider = '',
    this.authType = 'none',
    this.model = '',
    this.configured = false,
    this.confirmBeforeAction = true,
    this.autoWelcome = true,
    this.avatarId = 'spark',
    this.avatarColor = '',
    this.pendingAction,
    this.lastMessage,
    this.proactiveWatchdog = true,
    this.stallThresholdMinutes = 15,
    this.needsYouCount = 0,
    this.activeMemoriesCount = 0,
    this.runningMissionsCount = 0,
    this.enabledSkills = const <String>[],
    this.lastDreamAt,
    this.pendingEvolutionsCount = 0,
  });

  final String id;
  final String name;
  final String displayName;
  final String kind;
  final bool isBuiltin;
  final String status;
  final bool online;
  final String roomId;
  final String activity;
  final String activityDetail;

  /// Epoch millis of the last activity transition, or `null` on older hubs.
  ///
  /// Backends emit `activity_updated_at` as an epoch-ms int; ISO-8601 strings
  /// from sloppy hubs are still accepted defensively.
  final int? activityUpdatedAt;
  final String summary;
  final String mode;
  final String provider;
  final String authType;
  final String model;
  final bool configured;
  final bool confirmBeforeAction;
  final bool autoWelcome;
  final String avatarId;
  final String avatarColor;
  final HubBotPendingAction? pendingAction;
  final HubBotLastMessage? lastMessage;

  /// Proactive stall/failure watchdog toggle. Older hubs omit it; the
  /// broker-enabled default (`true`) keeps the mobile UI optimistic.
  final bool proactiveWatchdog;

  /// Minutes of inactivity before the watchdog flags a stalled task.
  final int stallThresholdMinutes;

  /// Number of items asking the operator for a decision right now.
  final int needsYouCount;

  /// Number of shared decision-memory rules the hub currently holds.
  final int activeMemoriesCount;

  /// Number of missions the hub is currently running.
  final int runningMissionsCount;

  /// Built-in operating-pack skill ids the hub currently enables.
  ///
  /// Older hubs omit this field; an empty list hides the skill section.
  final List<String> enabledSkills;

  /// Epoch millis (or ISO-8601 string) of the last Dreaming consolidation.
  final int? lastDreamAt;

  /// RRSI self-improvement proposals awaiting an operator decision.
  final int pendingEvolutionsCount;

  bool get needsYou => needsYouCount > 0;

  String get label {
    final value = displayName.trim().isNotEmpty ? displayName.trim() : name;
    return value.trim().isNotEmpty ? value.trim() : '허브봇';
  }

  bool get isAutonomous => mode.trim().toLowerCase() == 'autonomous';

  bool get isWorking => activity.trim().toLowerCase() == 'working';

  bool get hasPendingAction => pendingAction?.isEmpty == false;

  /// Targeted copy used by optimistic working-state transitions.
  HubBotInfo copyWith({
    String? activity,
    String? activityDetail,
    int? activityUpdatedAt,
  }) {
    return HubBotInfo(
      id: id,
      name: name,
      displayName: displayName,
      kind: kind,
      isBuiltin: isBuiltin,
      status: status,
      online: online,
      roomId: roomId,
      activity: activity ?? this.activity,
      activityDetail: activityDetail ?? this.activityDetail,
      activityUpdatedAt: activityUpdatedAt ?? this.activityUpdatedAt,
      summary: summary,
      mode: mode,
      provider: provider,
      authType: authType,
      model: model,
      configured: configured,
      confirmBeforeAction: confirmBeforeAction,
      autoWelcome: autoWelcome,
      avatarId: avatarId,
      avatarColor: avatarColor,
      pendingAction: pendingAction,
      lastMessage: lastMessage,
      proactiveWatchdog: proactiveWatchdog,
      stallThresholdMinutes: stallThresholdMinutes,
      needsYouCount: needsYouCount,
      activeMemoriesCount: activeMemoriesCount,
      runningMissionsCount: runningMissionsCount,
      enabledSkills: enabledSkills,
      lastDreamAt: lastDreamAt,
      pendingEvolutionsCount: pendingEvolutionsCount,
    );
  }

  /// Virtual [PeerInfo] used by rooms/typing surfaces so HubBot participates
  /// in the same live activity pipeline without joining the raw peer list.
  PeerInfo toVirtualPeerInfo() {
    final ms = activityUpdatedAt;
    final iso = ms == null
        ? null
        : DateTime.fromMillisecondsSinceEpoch(
            ms,
            isUtc: true,
          ).toIso8601String();
    return PeerInfo(
      id: 'hubbot',
      kind: 'hubbot',
      displayName: displayName,
      status: 'online',
      activity: activity,
      activityDetail: activityDetail,
      activityUpdatedAt: iso,
      summary: summary,
    );
  }

  factory HubBotInfo.fromJson(Map<String, dynamic> json) {
    final rawPending = json['pending_action'];
    final rawLast = json['last_message'];
    return HubBotInfo(
      id: _stringOrNull(json['id']) ?? 'hubbot',
      name: _stringOrNull(json['name']) ?? 'hubbot',
      displayName: _stringOrNull(json['display_name']) ?? '허브봇',
      kind: _stringOrNull(json['kind']) ?? 'hubbot',
      isBuiltin: json['is_builtin'] != false,
      status: _stringOrNull(json['status']) ?? 'online',
      online: json['online'] != false,
      roomId: _stringOrNull(json['room_id']) ?? 'direct:hubbot',
      activity: _stringOrNull(json['activity']) ?? 'idle',
      activityDetail: _stringOrNull(json['activity_detail']) ?? '',
      activityUpdatedAt: _epochOrNull(json['activity_updated_at']),
      summary: _stringOrNull(json['summary']) ?? '',
      mode: _stringOrNull(json['mode']) ?? 'builtin_stage1',
      provider: _stringOrNull(json['provider']) ?? '',
      authType: _stringOrNull(json['auth_type']) ?? 'none',
      model: _stringOrNull(json['model']) ?? '',
      configured: json['configured'] == true,
      confirmBeforeAction: json['confirm_before_action'] != false,
      autoWelcome: json['auto_welcome'] != false,
      avatarId: _stringOrNull(json['avatar_id']) ?? 'spark',
      avatarColor: _stringOrNull(json['avatar_color']) ?? '',
      pendingAction: rawPending is Map<String, dynamic>
          ? HubBotPendingAction.fromJson(rawPending)
          : null,
      lastMessage: rawLast is Map<String, dynamic>
          ? HubBotLastMessage.fromJson(rawLast)
          : null,
      proactiveWatchdog: json['proactive_watchdog'] != false,
      stallThresholdMinutes: _intOr(json['stall_threshold_minutes'], 15),
      needsYouCount: _intOr(json['needs_you_count'], 0),
      activeMemoriesCount: _intOr(json['active_memories_count'], 0),
      runningMissionsCount: _intOr(json['running_missions_count'], 0),
      enabledSkills: _stringList(json['enabled_skills']),
      lastDreamAt: _epochOrNull(json['last_dream_at']),
      pendingEvolutionsCount: _intOr(json['pending_evolutions_count'], 0),
    );
  }
}

/// One entry of the built-in HubBot 5-skill operating pack.
///
/// Served by `GET /hubbot/skills`; older hubs omit the route entirely and the
/// mobile UI simply hides the skill section.
class HubBotSkill {
  const HubBotSkill({
    this.id = '',
    this.name = '',
    this.category = '',
    this.license = '',
    this.sourceUrl = '',
    this.summary = '',
    this.enabled = false,
  });

  final String id;
  final String name;
  final String category;
  final String license;
  final String sourceUrl;
  final String summary;
  final bool enabled;

  String get label {
    final value = name.trim();
    if (value.isNotEmpty) return value;
    return id.trim().isNotEmpty ? id.trim() : 'skill';
  }

  HubBotSkill copyWith({bool? enabled}) => HubBotSkill(
    id: id,
    name: name,
    category: category,
    license: license,
    sourceUrl: sourceUrl,
    summary: summary,
    enabled: enabled ?? this.enabled,
  );

  factory HubBotSkill.fromJson(Map<String, dynamic> json) {
    return HubBotSkill(
      id: _stringOrNull(json['id']) ?? '',
      name: _stringOrNull(json['name']) ?? '',
      category: _stringOrNull(json['category']) ?? '',
      license: _stringOrNull(json['license']) ?? '',
      sourceUrl:
          _stringOrNull(json['source_url']) ??
          _stringOrNull(json['sourceUrl']) ??
          '',
      summary: _stringOrNull(json['summary']) ?? '',
      enabled: json['enabled'] == true,
    );
  }

  /// Parses `{ skills: [...] }`, applying the optional `enabled_skills`
  /// allow-list when the hub sends it.
  static List<HubBotSkill> parseAll(
    dynamic raw, {
    Iterable<String>? enabledSkills,
  }) {
    final out = <HubBotSkill>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is! Map) continue;
        final skill = HubBotSkill.fromJson(Map<String, dynamic>.from(item));
        if (skill.id.isEmpty) continue;
        out.add(skill);
      }
    }
    final enabled = enabledSkills?.where((s) => s.trim().isNotEmpty).toSet();
    if (enabled == null) return out;
    return [
      for (final skill in out)
        skill.copyWith(enabled: enabled.contains(skill.id)),
    ];
  }
}

/// Result of one Dreaming consolidation run (`POST /hubbot/dream`).
class HubBotDreamResult {
  const HubBotDreamResult({
    this.runId = 0,
    this.dryRun = false,
    this.scannedMessages = 0,
    this.scannedTasks = 0,
    this.scannedApprovals = 0,
    this.scannedMemories = 0,
    this.duplicatesFound = 0,
    this.mergedCount = 0,
    this.contradictionsFound = 0,
    this.staleRules = 0,
    this.patternsExtracted = 0,
    this.summary = '',
    this.lastDreamAt,
  });

  final int runId;
  final bool dryRun;
  final int scannedMessages;
  final int scannedTasks;
  final int scannedApprovals;
  final int scannedMemories;
  final int duplicatesFound;
  final int mergedCount;
  final int contradictionsFound;
  final int staleRules;
  final int patternsExtracted;
  final String summary;
  final int? lastDreamAt;

  /// Compact operator line: scanned / duplicates / contradictions.
  String get statsLabel {
    final scanned =
        scannedMessages + scannedTasks + scannedApprovals + scannedMemories;
    return '스캔 $scanned · 중복 $duplicatesFound · 모순 $contradictionsFound';
  }

  bool get isEmpty =>
      summary.trim().isEmpty &&
      runId == 0 &&
      scannedMessages == 0 &&
      scannedTasks == 0 &&
      scannedApprovals == 0 &&
      scannedMemories == 0;

  factory HubBotDreamResult.fromJson(Map<String, dynamic> json) {
    return HubBotDreamResult(
      runId: _intOr(json['run_id'] ?? json['id'], 0),
      dryRun: json['dry_run'] == true,
      scannedMessages: _intOr(json['scanned_messages'], 0),
      scannedTasks: _intOr(json['scanned_tasks'], 0),
      scannedApprovals: _intOr(json['scanned_approvals'], 0),
      scannedMemories: _intOr(json['scanned_memories'], 0),
      duplicatesFound: _intOr(json['duplicates_found'], 0),
      mergedCount: _intOr(json['merged_count'], 0),
      contradictionsFound: _intOr(json['contradictions_found'], 0),
      staleRules: _intOr(json['stale_rules'], 0),
      patternsExtracted: _intOr(json['patterns_extracted'], 0),
      summary: _stringOrNull(json['summary']) ?? '',
      lastDreamAt: _epochOrNull(json['last_dream_at'] ?? json['created_at']),
    );
  }
}

/// One RRSI self-improvement proposal (`GET /hubbot/evolutions`).
class HubBotEvolution {
  const HubBotEvolution({
    this.id = 0,
    this.component = '',
    this.hypothesis = '',
    this.hypothesisHash = '',
    this.diffSummary = '',
    this.evidence = '',
    this.scoreBefore = 0,
    this.scoreAfter = 0,
    this.status = 'proposed',
    this.criticNote = '',
    this.targetMemoryId,
    this.createdAt = '',
    this.decidedAt = '',
  });

  final int id;
  final String component;
  final String hypothesis;
  final String hypothesisHash;
  final String diffSummary;
  final String evidence;
  final num scoreBefore;
  final num scoreAfter;
  final String status;
  final String criticNote;
  final int? targetMemoryId;
  final String createdAt;
  final String decidedAt;

  String get normalizedStatus => status.trim().toLowerCase();

  bool get isProposed =>
      normalizedStatus.isEmpty || normalizedStatus == 'proposed';

  String get label => hypothesis.trim().isNotEmpty
      ? hypothesis.trim()
      : (diffSummary.trim().isNotEmpty ? diffSummary.trim() : '제안 #$id');

  factory HubBotEvolution.fromJson(Map<String, dynamic> json) {
    final rawTarget = json['target_memory_id'];
    return HubBotEvolution(
      id: _intOr(json['id'], 0),
      component: _stringOrNull(json['component']) ?? '',
      hypothesis: _stringOrNull(json['hypothesis']) ?? '',
      hypothesisHash: _stringOrNull(json['hypothesis_hash']) ?? '',
      diffSummary: _stringOrNull(json['diff_summary']) ?? '',
      evidence: _stringOrNull(json['evidence']) ?? '',
      scoreBefore: (json['score_before'] as num?) ?? 0,
      scoreAfter: (json['score_after'] as num?) ?? 0,
      status: _stringOrNull(json['status']) ?? 'proposed',
      criticNote: _stringOrNull(json['critic_note']) ?? '',
      targetMemoryId: rawTarget == null ? null : _intOr(rawTarget, 0),
      createdAt: _stringOrNull(json['created_at']) ?? '',
      decidedAt: _stringOrNull(json['decided_at']) ?? '',
    );
  }

  static List<HubBotEvolution> parseAll(dynamic raw) {
    final out = <HubBotEvolution>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is! Map) continue;
        out.add(HubBotEvolution.fromJson(Map<String, dynamic>.from(item)));
      }
    }
    return out;
  }
}

/// Provider metadata advertised by `GET /hubbot/config`.
class HubBotProviderSpec {
  const HubBotProviderSpec({
    this.id = '',
    this.label = '',
    this.authType = '',
    this.defaultModel = '',
    this.baseUrl = '',
    this.defaultBaseUrl = '',
    this.savedModel = '',
    this.savedBaseUrl = '',
    this.apiStyle = '',
    this.requiresBaseUrl = false,
    this.connected = false,
    this.connectionStatus = 'disconnected',
    this.connectionHint = '',
    this.connectionReported = false,
  });

  final String id;
  final String label;
  final String authType;
  final String defaultModel;
  final String baseUrl;

  /// Catalog default endpoint (`default_base_url`) reported by newer hubs.
  final String defaultBaseUrl;

  /// Persisted model / endpoint / transport style reported by newer hubs
  /// (`saved_model`, `saved_base_url`, `api_style`). Older hubs omit them.
  final String savedModel;
  final String savedBaseUrl;
  final String apiStyle;
  final bool requiresBaseUrl;

  /// `true` when the hub reports this provider as usable right now
  /// (`connected`).
  final bool connected;

  /// Normalized `connection_status`: `connected` | `installed` |
  /// `disconnected`. Older hubs omit it, so the safe default is
  /// `disconnected`.
  final String connectionStatus;

  /// Masked, display-safe hint (`connection_hint`), for example an API key
  /// hint or a CLI login note. Never a raw secret.
  final String connectionHint;

  /// `true` only when the hub actually sent `connected` or
  /// `connection_status`; older hubs leave it `false` so clients can derive
  /// the status locally instead of trusting the default.
  final bool connectionReported;

  String get displayLabel => label.trim().isNotEmpty ? label.trim() : id;

  factory HubBotProviderSpec.fromJson(Map<String, dynamic> json) {
    final rawStatus = _stringOrNull(json['connection_status'])?.toLowerCase();
    final reported =
        json['connected'] is bool ||
        rawStatus == 'connected' ||
        rawStatus == 'installed' ||
        rawStatus == 'disconnected';
    final status = switch (rawStatus) {
      'connected' || 'installed' || 'disconnected' => rawStatus!,
      _ => json['connected'] == true ? 'connected' : 'disconnected',
    };
    return HubBotProviderSpec(
      id:
          _stringOrNull(json['id']) ??
          _stringOrNull(json['provider']) ??
          _stringOrNull(json['name']) ??
          '',
      label: _stringOrNull(json['label']) ?? _stringOrNull(json['name']) ?? '',
      authType: _stringOrNull(json['auth_type']) ?? '',
      defaultModel: _stringOrNull(json['default_model']) ?? '',
      baseUrl: _stringOrNull(json['base_url']) ?? '',
      defaultBaseUrl: _stringOrNull(json['default_base_url']) ?? '',
      savedModel: _stringOrNull(json['saved_model']) ?? '',
      savedBaseUrl: _stringOrNull(json['saved_base_url']) ?? '',
      apiStyle: _stringOrNull(json['api_style']) ?? '',
      requiresBaseUrl: json['requires_base_url'] == true,
      connected: json['connected'] == true || status == 'connected',
      connectionStatus: status,
      connectionHint: _stringOrNull(json['connection_hint']) ?? '',
      connectionReported: reported,
    );
  }
}

/// Locally detected CLI / subscription login status reported by the hub.
class HubBotCliStatus {
  const HubBotCliStatus({
    this.id = '',
    this.label = '',
    this.installed = false,
    this.authenticated = false,
    this.version = '',
    this.path = '',
    this.detail = '',
  });

  final String id;
  final String label;
  final bool installed;
  final bool authenticated;
  final String version;
  final String path;
  final String detail;

  String get displayLabel => label.trim().isNotEmpty ? label.trim() : id;

  String get statusLabel {
    if (!installed) return '미설치';
    if (authenticated) return '로그인됨';
    return '설치됨';
  }

  factory HubBotCliStatus.fromJson(Map<String, dynamic> json) {
    return HubBotCliStatus(
      id: _stringOrNull(json['id']) ?? '',
      label: _stringOrNull(json['label']) ?? '',
      installed: json['installed'] == true,
      authenticated:
          json['authenticated'] == true ||
          json['logged_in'] == true ||
          json['loggedIn'] == true ||
          json['authorized'] == true,
      version: _stringOrNull(json['version']) ?? '',
      path: _stringOrNull(json['path']) ?? '',
      detail: _stringOrNull(json['detail']) ?? '',
    );
  }

  /// Parses either the canonical broker map shape
  /// (`{"codex": {"installed": true, ...}}`) or a legacy list shape
  /// (`[{"id": "codex", ...}]`).
  static List<HubBotCliStatus> parseAll(dynamic raw) {
    final out = <HubBotCliStatus>[];
    if (raw is Map) {
      for (final entry in raw.entries) {
        final key = entry.key.toString().trim();
        final value = entry.value;
        if (value is Map) {
          final parsed = HubBotCliStatus.fromJson(
            Map<String, dynamic>.from(value),
          );
          out.add(
            parsed.id.trim().isNotEmpty
                ? parsed
                : HubBotCliStatus(
                    id: key,
                    label: parsed.label,
                    installed: parsed.installed,
                    authenticated: parsed.authenticated,
                    version: parsed.version,
                    path: parsed.path,
                    detail: parsed.detail,
                  ),
          );
        } else if (value is bool) {
          out.add(HubBotCliStatus(id: key, installed: value));
        }
      }
      return List<HubBotCliStatus>.unmodifiable(out);
    }
    if (raw is List) {
      for (final item in raw) {
        if (item is Map) {
          final parsed = HubBotCliStatus.fromJson(
            Map<String, dynamic>.from(item),
          );
          if (parsed.id.trim().isNotEmpty) out.add(parsed);
        }
      }
    }
    return List<HubBotCliStatus>.unmodifiable(out);
  }
}

/// In-flight OAuth / device-code authorization flow for HubBot.
class HubBotAuthFlow {
  const HubBotAuthFlow({
    this.flowId = '',
    this.provider = '',
    this.status = '',
    this.method = '',
    this.verificationUrl = '',
    this.userCode = '',
    this.error = '',
    this.expiresAt = '',
    this.message = '',
  });

  final String flowId;
  final String provider;
  final String status;
  final String method;
  final String verificationUrl;
  final String userCode;
  final String error;
  final String expiresAt;
  final String message;

  bool get isPending {
    if (authorized || failed) return false;
    final s = status.trim().toLowerCase();
    return s.isEmpty ||
        s == 'pending' ||
        s == 'waiting' ||
        s == 'awaiting_code' ||
        s == 'in_progress';
  }

  bool get authorized {
    final s = status.trim().toLowerCase();
    return s == 'authorized' ||
        s == 'success' ||
        s == 'complete' ||
        s == 'completed' ||
        s == 'ok' ||
        s == 'connected';
  }

  bool get failed {
    final s = status.trim().toLowerCase();
    return s == 'error' ||
        s == 'failed' ||
        s == 'denied' ||
        s == 'cancelled' ||
        s == 'canceled' ||
        s == 'expired';
  }

  bool get needsCodeInput {
    final m = method.trim().toLowerCase();
    return (m == 'paste_code' ||
            m == 'manual_code' ||
            m == 'code' ||
            m.contains('paste')) &&
        !authorized &&
        !failed;
  }

  HubBotAuthFlow copyWith({String? status, String? error}) => HubBotAuthFlow(
    flowId: flowId,
    provider: provider,
    status: status ?? this.status,
    method: method,
    verificationUrl: verificationUrl,
    userCode: userCode,
    error: error ?? this.error,
    expiresAt: expiresAt,
    message: message,
  );

  factory HubBotAuthFlow.fromJson(Map<String, dynamic> json) {
    final raw = json['flow'] is Map<String, dynamic>
        ? json['flow'] as Map<String, dynamic>
        : json;
    return HubBotAuthFlow(
      flowId: _stringOrNull(raw['flow_id']) ?? _stringOrNull(raw['id']) ?? '',
      provider: _stringOrNull(raw['provider']) ?? '',
      status: _stringOrNull(raw['status']) ?? '',
      method: _stringOrNull(raw['method']) ?? '',
      verificationUrl:
          _stringOrNull(raw['verification_url']) ??
          _stringOrNull(raw['url']) ??
          '',
      userCode:
          _stringOrNull(raw['user_code']) ?? _stringOrNull(raw['code']) ?? '',
      error: _stringOrNull(raw['error']) ?? '',
      expiresAt: _stringOrNull(raw['expires_at']) ?? '',
      message: _stringOrNull(raw['message']) ?? '',
    );
  }
}

/// Full HubBot AI-brain configuration (`GET/PUT /hubbot/config`).
/// One public, portable default operating guideline shipped by the hub.
///
/// Served by `GET /hubbot/config` as additive `default_guidelines`. Older hubs
/// omit it entirely and the settings sheet simply hides the card.
class HubBotDefaultGuideline {
  const HubBotDefaultGuideline({
    this.id = '',
    this.category = '',
    this.title = '',
    this.rule = '',
    this.tags = const <String>[],
  });

  final String id;
  final String category;
  final String title;
  final String rule;
  final List<String> tags;

  String get label {
    final value = title.trim();
    if (value.isNotEmpty) return value;
    return rule.trim().isNotEmpty ? rule.trim() : 'guideline';
  }

  factory HubBotDefaultGuideline.fromJson(Map<String, dynamic> json) {
    return HubBotDefaultGuideline(
      id: _stringOrNull(json['id']) ?? '',
      category: _stringOrNull(json['category']) ?? '',
      title: _stringOrNull(json['title']) ?? '',
      rule:
          _stringOrNull(json['rule']) ??
          _stringOrNull(json['content']) ??
          _stringOrNull(json['text']) ??
          '',
      tags: _stringList(json['tags']),
    );
  }

  static List<HubBotDefaultGuideline> parseAll(dynamic raw) {
    final out = <HubBotDefaultGuideline>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is! Map) continue;
        final guideline = HubBotDefaultGuideline.fromJson(
          Map<String, dynamic>.from(item),
        );
        if (guideline.id.isEmpty &&
            guideline.title.isEmpty &&
            guideline.rule.isEmpty) {
          continue;
        }
        out.add(guideline);
      }
    }
    return List<HubBotDefaultGuideline>.unmodifiable(out);
  }
}

/// Canonical reasoning-effort levels the hub can report, in display order.
const kHubBotReasoningLevels = <String>[
  'auto',
  'off',
  'minimal',
  'low',
  'medium',
  'high',
  'xhigh',
  'max',
];

/// Conservative level set used when an older hub omits
/// `reasoning_capabilities` and neither the provider- nor model-level
/// fallback map matches.
const kFallbackHubBotReasoningLevels = <String>[
  'auto',
  'off',
  'low',
  'medium',
  'high',
];

/// Best-effort client refinement used only when an older hub omits
/// `reasoning_capabilities`. Longest matching model-id prefix wins; anything
/// unmapped keeps [kFallbackHubBotReasoningLevels]. The hub's authoritative
/// `reasoning_capabilities` always replaces this map once advertised.
const kFallbackHubBotReasoningByModelPrefix = <String, List<String>>{
  'gpt-5': ['auto', 'off', 'minimal', 'low', 'medium', 'high', 'xhigh'],
  'o1': ['auto', 'off', 'low', 'medium', 'high'],
  'o3': ['auto', 'off', 'low', 'medium', 'high'],
  'o4': ['auto', 'off', 'low', 'medium', 'high'],
  'glm-5': ['auto', 'off', 'low', 'medium', 'high'],
  'claude-opus-4': ['auto', 'off', 'low', 'high'],
  'claude-sonnet-4': ['auto', 'off', 'low', 'medium', 'high'],
  'gemini-3': ['auto', 'off', 'low', 'medium', 'high'],
  'gemini-2.5': ['auto', 'off', 'low', 'medium', 'high'],
  'deepseek-v4': ['auto', 'off', 'low', 'medium', 'high'],
  'jev-1.14': ['auto', 'off', 'low', 'medium', 'high'],
};

/// Clamps [raw] to a known reasoning-effort level; `auto` is the safe
/// fallback for anything unknown or empty.
String normalizeHubBotReasoningEffort(String? raw) {
  final value = raw?.trim().toLowerCase() ?? '';
  return kHubBotReasoningLevels.contains(value) ? value : 'auto';
}

/// Per-provider slice of `GET /api/hubbot/config` `reasoning_capabilities`.
///
/// Shape (all optional, tolerated missing):
/// `{"supported": [...], "levels": [...], "by_model": {"<model-id>": [...]}}`.
/// Newer hubs send `supported` as a bool and put the provider's accepted
/// levels in `levels`; legacy hubs sent a list in `supported`. Both are
/// tolerated so provider entries stay accurate across hub versions.
class HubBotReasoningProviderCaps {
  const HubBotReasoningProviderCaps({
    this.levels = const <String>[],
    this.supported = const <String>[],
    this.byModel = const <String, List<String>>{},
  });

  final List<String> levels;
  final List<String> supported;
  final Map<String, List<String>> byModel;

  factory HubBotReasoningProviderCaps.fromJson(Map<String, dynamic> json) {
    final byModel = <String, List<String>>{};
    final rawByModel = json['by_model'];
    if (rawByModel is Map) {
      rawByModel.forEach((key, value) {
        final levels = _reasoningLevelList(value);
        if (levels.isNotEmpty && key is String && key.trim().isNotEmpty) {
          byModel[key.trim()] = levels;
        }
      });
    }
    return HubBotReasoningProviderCaps(
      levels: _reasoningLevelList(json['levels']),
      supported: _reasoningLevelList(json['supported']),
      byModel: Map.unmodifiable(byModel),
    );
  }
}

/// `reasoning_capabilities` block of `GET /api/hubbot/config`.
///
/// Shape (all optional, tolerated missing):
/// `{"levels": [...], "supported": [...], "by_provider": {"<id>": {...}}}`.
/// Older hubs omit the whole block; [isEmpty] is true then and clients fall
/// back to [kFallbackHubBotReasoningLevels] plus
/// [kFallbackHubBotReasoningByModelPrefix].
class HubBotReasoningCapabilities {
  const HubBotReasoningCapabilities({
    this.levels = const <String>[],
    this.supported = const <String>[],
    this.byProvider = const <String, HubBotReasoningProviderCaps>{},
  });

  const HubBotReasoningCapabilities.empty() : this();

  /// All levels the hub firmware knows about (display order source of truth).
  final List<String> levels;

  /// Hub-wide default supported set when a provider does not override it.
  final List<String> supported;

  final Map<String, HubBotReasoningProviderCaps> byProvider;

  bool get isEmpty => levels.isEmpty && supported.isEmpty && byProvider.isEmpty;

  factory HubBotReasoningCapabilities.fromJson(Map<String, dynamic> json) {
    final byProvider = <String, HubBotReasoningProviderCaps>{};
    final rawByProvider = json['by_provider'];
    if (rawByProvider is Map) {
      rawByProvider.forEach((key, value) {
        if (key is String && key.trim().isNotEmpty && value is Map) {
          byProvider[key.trim()] = HubBotReasoningProviderCaps.fromJson(
            Map<String, dynamic>.from(value),
          );
        }
      });
    }
    return HubBotReasoningCapabilities(
      levels: _reasoningLevelList(json['levels']),
      supported: _reasoningLevelList(json['supported']),
      byProvider: Map.unmodifiable(byProvider),
    );
  }

  /// Levels the given provider (+ optional model) supports.
  ///
  /// Resolution order: the provider's `by_model[model]` exact match, then the
  /// provider's `levels`, then the provider's legacy `supported` list, then
  /// the hub-wide `supported`, then the client fallback map
  /// ([kFallbackHubBotReasoningByModelPrefix] longest-prefix match, then
  /// [kFallbackHubBotReasoningLevels]). Resolved lists are always intersected
  /// with the FULL canonical [kHubBotReasoningLevels] set - never with this
  /// response's top-level `levels`, which only describes the active primary
  /// model and must not clamp the frontier slot.
  List<String> levelsFor(String providerId, {String model = ''}) {
    List<String>? pick(Iterable<String>? raw) {
      if (raw == null) return null;
      final list = <String>[];
      for (final item in raw) {
        final level = item.trim().toLowerCase();
        if (kHubBotReasoningLevels.contains(level) && !list.contains(level)) {
          list.add(level);
        }
      }
      return list.isEmpty ? null : list;
    }

    List<String>? pickModel(Map<String, List<String>> byModel, String key) {
      if (key.isEmpty) return null;
      final exact = pick(byModel[key]);
      if (exact != null) return exact;
      final lowerKey = key.toLowerCase();
      for (final entry in byModel.entries) {
        if (entry.key.trim().toLowerCase() == lowerKey) {
          final match = pick(entry.value);
          if (match != null) return match;
        }
      }
      return null;
    }

    final modelKey = model.trim();
    final entry = _providerCapsFor(providerId.trim());
    if (entry != null) {
      final resolved =
          pickModel(entry.byModel, modelKey) ??
          pick(entry.levels) ??
          pick(entry.supported) ??
          pick(supported);
      if (resolved != null) return List.unmodifiable(resolved);
    }
    final hubWide = pick(supported);
    if (hubWide != null) return List.unmodifiable(hubWide);
    // Client fallback: longest matching model-id prefix wins.
    final lowerModel = modelKey.toLowerCase();
    String? bestPrefix;
    for (final prefix in kFallbackHubBotReasoningByModelPrefix.keys) {
      if (lowerModel.startsWith(prefix) &&
          (bestPrefix == null || prefix.length > bestPrefix.length)) {
        bestPrefix = prefix;
      }
    }
    final fallback = bestPrefix == null
        ? kFallbackHubBotReasoningLevels
        : kFallbackHubBotReasoningByModelPrefix[bestPrefix]!;
    return List.unmodifiable(pick(fallback) ?? const <String>['auto']);
  }

  /// Looks up a provider capability slice, tolerating case differences and
  /// the client's display-id aliases (`google` <-> `gemini`, `custom-openai`).
  HubBotReasoningProviderCaps? _providerCapsFor(String providerId) {
    if (providerId.isEmpty) return null;
    final direct = byProvider[providerId];
    if (direct != null) return direct;
    final lower = providerId.toLowerCase();
    for (final entry in byProvider.entries) {
      if (entry.key.trim().toLowerCase() == lower) return entry.value;
    }
    const aliases = <String, List<String>>{
      'google': <String>['gemini'],
      'gemini': <String>['google'],
      'custom-openai': <String>['openai-compat', 'custom'],
      'openai-compat': <String>['custom-openai', 'custom'],
      'local-ollama': <String>['ollama'],
      'local-ollaya': <String>['ollama'],
      'ocx-proxy': <String>['codex'],
    };
    for (final alias in aliases[lower] ?? const <String>[]) {
      final match = byProvider[alias];
      if (match != null) return match;
      for (final entry in byProvider.entries) {
        if (entry.key.trim().toLowerCase() == alias) return entry.value;
      }
    }
    return null;
  }
}

List<String> _reasoningLevelList(dynamic raw) {
  if (raw is! List) return const <String>[];
  final out = <String>[];
  for (final item in raw) {
    if (item is String) {
      final value = item.trim().toLowerCase();
      if (kHubBotReasoningLevels.contains(value) && !out.contains(value)) {
        out.add(value);
      }
    }
  }
  return out;
}

/// Result of `POST /hubbot/memories/seed-defaults`.
class HubBotSeedGuidelinesResult {
  const HubBotSeedGuidelinesResult({
    this.createdCount = 0,
    this.skipped = 0,
    this.memories = const <HubBotMemory>[],
  });

  final int createdCount;
  final int skipped;
  final List<HubBotMemory> memories;

  bool get changed => createdCount > 0;

  factory HubBotSeedGuidelinesResult.fromJson(Map<String, dynamic> json) {
    final rawCreated = json['created'];
    final createdCount = _intOr(
      json['created_count'],
      rawCreated is List ? rawCreated.length : 0,
    );
    return HubBotSeedGuidelinesResult(
      createdCount: createdCount,
      skipped: _intOr(json['skipped'], 0),
      memories: HubBotMemory.parseAll(
        json['memories'] ?? json['items'] ?? json['rules'],
      ),
    );
  }
}

/// Maximum number of ordered backup models the hub keeps
/// (`fallback_models`); extra entries are dropped client side too.
const int kHubBotMaxFallbackModels = 6;

/// Reasoning levels the optional frontier (심화) model slot accepts
/// (`frontier_reasoning_effort`); `''` means the provider default. This is the
/// full canonical set, shared with Fast (primary) so Frontier never clamps
/// `xhigh` / `max` / `off` / `minimal` / `auto` away.
const kHubBotFrontierReasoningLevels = kHubBotReasoningLevels;

/// One ordered backup model in the HubBot fallback chain (`fallback_models`).
///
/// The hub never returns raw keys: [hasApiKey] / [apiKeyHint] mirror the
/// masked public fields. [apiKey] and [clearApiKey] are transient,
/// write-only save inputs and are never parsed from a hub response.
class HubBotFallbackEntry {
  const HubBotFallbackEntry({
    this.provider = '',
    this.model = '',
    this.baseUrl = '',
    this.hasApiKey = false,
    this.apiKeyHint = '',
    this.apiKey = '',
    this.clearApiKey = false,
    this.credentialMode,
  });

  final String provider;
  final String model;
  final String baseUrl;
  final bool hasApiKey;
  final String apiKeyHint;

  /// Credential mode reported by the hub (`inherit` | `own` | `none`).
  /// `null` when an older hub omits the field.
  final String? credentialMode;

  /// Write-only replacement key for this entry; empty keeps the stored key.
  final String apiKey;

  /// Asks the hub to wipe this entry's stored key on save.
  final bool clearApiKey;

  /// `false` for the disabled `none` provider or an empty provider id.
  bool get isActive {
    final id = provider.trim();
    return id.isNotEmpty && id != 'none';
  }

  /// `true` when a key is stored on the hub for this entry.
  bool get keySaved => hasApiKey || apiKeyHint.trim().isNotEmpty;

  HubBotFallbackEntry copyWith({
    String? provider,
    String? model,
    String? baseUrl,
    bool? hasApiKey,
    String? apiKeyHint,
    String? apiKey,
    bool? clearApiKey,
    String? credentialMode,
  }) {
    return HubBotFallbackEntry(
      provider: provider ?? this.provider,
      model: model ?? this.model,
      baseUrl: baseUrl ?? this.baseUrl,
      hasApiKey: hasApiKey ?? this.hasApiKey,
      apiKeyHint: apiKeyHint ?? this.apiKeyHint,
      apiKey: apiKey ?? this.apiKey,
      clearApiKey: clearApiKey ?? this.clearApiKey,
      credentialMode: credentialMode ?? this.credentialMode,
    );
  }

  factory HubBotFallbackEntry.fromJson(Map<String, dynamic> json) {
    return HubBotFallbackEntry(
      provider: _stringOrNull(json['provider']) ?? '',
      model: _stringOrNull(json['model']) ?? '',
      baseUrl: _stringOrNull(json['base_url']) ?? '',
      hasApiKey: json['has_api_key'] == true,
      apiKeyHint: _stringOrNull(json['api_key_hint']) ?? '',
      credentialMode: _stringOrNull(json['credential_mode']),
    );
  }

  /// Save payload for one chain entry. Credential fields (`base_url`,
  /// `api_key`, `clear_api_key`) are intentionally omitted: the provider tab
  /// owns the vault credential, and only the credential mode is preserved.
  Map<String, dynamic> toUpdateJson() => <String, dynamic>{
    'provider': provider.trim(),
    'model': model.trim(),
    if (credentialMode != null && credentialMode!.trim().isNotEmpty)
      'credential_mode': credentialMode!.trim(),
  };

  /// Parses a `fallback_models` array defensively: non-map items and
  /// inactive entries are skipped and the list is capped at
  /// [kHubBotMaxFallbackModels].
  static List<HubBotFallbackEntry> parseAll(dynamic raw) {
    if (raw is! List) return const <HubBotFallbackEntry>[];
    final out = <HubBotFallbackEntry>[];
    for (final item in raw) {
      if (item is! Map) continue;
      final entry = HubBotFallbackEntry.fromJson(
        Map<String, dynamic>.from(item),
      );
      if (!entry.isActive) continue;
      out.add(entry);
      if (out.length >= kHubBotMaxFallbackModels) break;
    }
    return List<HubBotFallbackEntry>.unmodifiable(out);
  }
}

class HubBotConfig {
  const HubBotConfig({
    this.configured = false,
    this.mode = 'builtin_stage1',
    this.provider = '',
    this.authType = 'none',
    this.model = '',
    this.baseUrl = '',
    this.apiKeySet = false,
    this.apiKeyHint = '',
    this.oauthTokenSet = false,
    this.oauthTokenHint = '',
    this.oauthRefreshUrl = '',
    this.confirmBeforeAction = true,
    this.autoWelcome = true,
    this.systemPrompt = '',
    this.updateMode = '',
    this.providers = const [],
    this.cliStatus = const [],
    this.authFlow,
    this.updatedAt = '',
    this.proactiveWatchdog = true,
    this.stallThresholdMinutes = 15,
    this.defaultGuidelines = const <HubBotDefaultGuideline>[],
    this.defaultSystemPrompt = '',
    this.decisionMode = 'off',
    this.decisionEnabled = false,
    this.decisionProvider = 'none',
    this.decisionModel = '',
    this.decisionBaseUrl = '',
    this.hasDecisionApiKey = false,
    this.decisionApiKeyHint = '',
    this.decisionConfidenceThreshold = 0.70,
    this.decisionProviders = kFallbackHubBotDecisionProviders,
    this.decisionStats = const HubBotDecisionStats.empty(),
    this.userTimezone = '',
    this.resolvedTimezone = '',
    this.reasoningEffort = 'auto',
    this.reasoningCapabilities = const HubBotReasoningCapabilities(),
    this.fallbackProvider = 'none',
    this.fallbackModel = '',
    this.fallbackBaseUrl = '',
    this.hasFallbackApiKey = false,
    this.fallbackApiKeyHint = '',
    this.fallbackModels = const <HubBotFallbackEntry>[],
    this.frontierProvider = 'none',
    this.frontierModel = '',
    this.frontierBaseUrl = '',
    this.hasFrontierApiKey = false,
    this.frontierApiKeyHint = '',
    this.frontierReasoningEffort = '',
    this.frontierCredentialMode,
    this.fallbackCredentialMode,
    this.decisionCredentialMode,
    this.webSearchProvider = 'firecrawl',
    this.hasFirecrawlApiKey = false,
    this.firecrawlApiKeyHint = '',
    this.hasTavilyApiKey = false,
    this.tavilyApiKeyHint = '',
  });

  const HubBotConfig.empty() : this();

  final bool configured;
  final String mode;
  final String provider;
  final String authType;
  final String model;
  final String baseUrl;
  final bool apiKeySet;
  final String apiKeyHint;
  final bool oauthTokenSet;
  final String oauthTokenHint;
  final String oauthRefreshUrl;
  final bool confirmBeforeAction;
  final bool autoWelcome;
  final String systemPrompt;
  final String updateMode;
  final List<HubBotProviderSpec> providers;
  final List<HubBotCliStatus> cliStatus;
  final HubBotAuthFlow? authFlow;
  final String updatedAt;

  /// Proactive stall/failure watchdog (`proactive_watchdog`). Older hubs omit
  /// it and default to enabled.
  final bool proactiveWatchdog;

  /// Inactivity minutes before the watchdog flags a stalled task
  /// (`stall_threshold_minutes`). Older hubs omit it and default to `15`.
  final int stallThresholdMinutes;

  /// Public, portable operating guidelines the hub ships by default.
  ///
  /// Additive field (`default_guidelines`); older hubs omit it and this stays
  /// empty so the settings sheet hides the card.
  final List<HubBotDefaultGuideline> defaultGuidelines;

  /// Prompt the hub injects for its default operating guidelines
  /// (`default_system_prompt`). Older hubs omit it and this stays empty.
  final String defaultSystemPrompt;

  /// 3-stage decision-model mode (`decision_mode`): `off` | `shadow` | `on`.
  ///
  /// Older hubs omit it; [HubBotConfig.fromJson] then derives it from the
  /// legacy boolean `decision_enabled` and finally defaults to `off`.
  final String decisionMode;

  /// Legacy boolean mirror of [decisionMode] (`decision_mode != 'off'`).
  final bool decisionEnabled;

  /// Configured decision provider id (`decision_provider`), `none` when unset.
  final String decisionProvider;

  /// Configured decision model id (`decision_model`).
  final String decisionModel;

  /// Optional OpenAI-compatible base URL (`decision_base_url`).
  final String decisionBaseUrl;

  /// `true` when the hub holds a stored decision API key; the key itself is
  /// NEVER returned (`has_decision_api_key`).
  final bool hasDecisionApiKey;

  /// Masked decision API key hint (`decision_api_key_hint`).
  final String decisionApiKeyHint;

  /// Code-side verdict threshold (`decision_confidence_threshold`), clamped by
  /// the hub to `0.40`..`0.95`; defaults to `0.70`.
  final double decisionConfidenceThreshold;

  /// Public decision-provider catalog. Falls back to the built-in 9-provider
  /// list when an older hub omits `decision_providers`.
  final List<HubBotDecisionProviderInfo> decisionProviders;

  /// Privacy-safe observed decision telemetry (`decision_stats`).
  final HubBotDecisionStats decisionStats;

  /// User-preferred IANA timezone (`user_timezone`); empty means auto.
  final String userTimezone;

  /// Timezone the hub actually resolved (`resolved_timezone`); empty when
  /// older hubs do not report one.
  final String resolvedTimezone;

  /// Raw reasoning effort for the main model (`reasoning_effort`), preserved
  /// verbatim from the hub response for diagnostics. Normalize with
  /// [normalizedReasoningEffort] before UI or wire use; older hubs omit it and
  /// this then stays `auto`.
  final String reasoningEffort;

  /// Per-provider supported reasoning levels (`reasoning_capabilities`).
  /// Empty when an older hub omits it; UI then falls back to
  /// [kFallbackHubBotReasoningLevels] /
  /// [kFallbackHubBotReasoningByModelPrefix].
  final HubBotReasoningCapabilities reasoningCapabilities;

  /// Fallback LLM provider id (`fallback_provider`) used when the main LLM
  /// call fails. `none` disables the auto switch; older hubs omit the field.
  final String fallbackProvider;

  /// Fallback model id (`fallback_model`); empty when unused or unset.
  final String fallbackModel;

  /// Optional OpenAI-compatible base URL for the fallback model
  /// (`fallback_base_url`); empty means the provider default.
  final String fallbackBaseUrl;

  /// `true` when the hub holds a stored fallback API key; the key itself is
  /// NEVER returned (`has_fallback_api_key`).
  final bool hasFallbackApiKey;

  /// Masked fallback API key hint (`fallback_api_key_hint`).
  final String fallbackApiKeyHint;

  /// Ordered backup model chain (`fallback_models`), tried top to bottom when
  /// the main LLM fails. Older hubs only send the flat `fallback_*` fields;
  /// [HubBotConfig.fromJson] then synthesizes a single entry from them.
  final List<HubBotFallbackEntry> fallbackModels;

  /// Optional frontier (심화) model provider id (`frontier_provider`) that
  /// complex planning / verification turns auto-escalate to while the
  /// decision model is on. `none` disables the slot; older hubs omit it.
  final String frontierProvider;

  /// Frontier model id (`frontier_model`); empty when unused or unset.
  final String frontierModel;

  /// Optional OpenAI-compatible base URL for the frontier model
  /// (`frontier_base_url`); empty means the provider default.
  final String frontierBaseUrl;

  /// `true` when the hub holds a stored frontier API key; the key itself is
  /// NEVER returned (`has_frontier_api_key`).
  final bool hasFrontierApiKey;

  /// Masked frontier API key hint (`frontier_api_key_hint`).
  final String frontierApiKeyHint;

  /// Frontier reasoning effort (`frontier_reasoning_effort`): `''` (provider
  /// default) | `low` | `medium` | `high`.
  final String frontierReasoningEffort;

  /// Optional credential routing mode for the frontier slot
  /// (`frontier_credential_mode`): `inherit` | `own` | `none`. `null` when an
  /// older hub omits the field.
  final String? frontierCredentialMode;

  /// Optional credential routing mode for the fallback slot
  /// (`fallback_credential_mode`): `inherit` | `own` | `none`.
  final String? fallbackCredentialMode;

  /// Optional credential routing mode for the decision slot
  /// (`decision_credential_mode`): `inherit` | `own` | `none`.
  final String? decisionCredentialMode;

  /// Default web search provider (`web_search_provider`): `firecrawl` |
  /// `tavily`. Older hubs omit it and this stays `firecrawl`.
  final String webSearchProvider;

  /// `true` when the hub holds a stored Firecrawl API key; the key itself is
  /// NEVER returned (`has_firecrawl_api_key`).
  final bool hasFirecrawlApiKey;

  /// Masked Firecrawl API key hint (`firecrawl_api_key_hint`).
  final String firecrawlApiKeyHint;

  /// `true` when the hub holds a stored Tavily API key; the key itself is
  /// NEVER returned (`has_tavily_api_key`).
  final bool hasTavilyApiKey;

  /// Masked Tavily API key hint (`tavily_api_key_hint`).
  final String tavilyApiKeyHint;

  /// `true` when a frontier provider is configured (not `none`).
  bool get isFrontierActive {
    final id = frontierProvider.trim();
    return id.isNotEmpty && id != 'none';
  }

  /// Normalized reasoning level, safe against hub garbage (`auto` fallback).
  String get normalizedReasoningEffort =>
      normalizeHubBotReasoningEffort(reasoningEffort);

  /// Additive update fragment for `PUT /api/hubbot/config`: carries the
  /// reasoning-effort fields so both the sheet and tests serialize the exact
  /// wire shape from one place.
  Map<String, dynamic> toUpdateJson() => <String, dynamic>{
    'reasoning_effort': normalizedReasoningEffort,
    if (frontierCredentialMode != null)
      'frontier_credential_mode': frontierCredentialMode,
    if (fallbackCredentialMode != null)
      'fallback_credential_mode': fallbackCredentialMode,
    if (decisionCredentialMode != null)
      'decision_credential_mode': decisionCredentialMode,
  };

  /// Additive update fragment for the fallback LLM fields. Lives next to
  /// [toUpdateJson] as the single wire-shape source for `fallback_provider`,
  /// `fallback_model` and `fallback_base_url` (always sent) plus the
  /// write-only key fields: `fallback_api_key` ships only when [apiKey] is
  /// non-empty and `clear_fallback_api_key` only when [clearApiKey] is true.
  /// [toUpdateJson] keeps its exact reasoning-only map, so the reasoning
  /// wire test stays untouched.
  Map<String, dynamic> toFallbackUpdateJson({
    String? provider,
    String? model,
    String? credentialMode,
  }) {
    final resolvedProvider = (provider ?? fallbackProvider).trim();
    final mode = credentialMode ?? fallbackCredentialMode;
    return <String, dynamic>{
      'fallback_provider': resolvedProvider.isEmpty ? 'none' : resolvedProvider,
      'fallback_model': (model ?? fallbackModel).trim(),
      if (mode != null && mode.trim().isNotEmpty)
        'fallback_credential_mode': mode.trim(),
    };
  }

  /// Additive update fragment for the ordered backup chain: emits the
  /// `fallback_models` array (active entries only, capped at
  /// [kHubBotMaxFallbackModels]) AND mirrors entry `[0]` onto the legacy flat
  /// `fallback_*` keys through [toFallbackUpdateJson], so older hubs keep the
  /// first backup and an empty chain disables the fallback (`none`).
  Map<String, dynamic> toFallbackChainUpdateJson([
    List<HubBotFallbackEntry>? entries,
    String? credentialMode,
  ]) {
    final chain = (entries ?? fallbackModels)
        .where((entry) => entry.isActive)
        .take(kHubBotMaxFallbackModels)
        .toList();
    final first = chain.isEmpty ? null : chain.first;
    return <String, dynamic>{
      'fallback_models': <Map<String, dynamic>>[
        for (final entry in chain) entry.toUpdateJson(),
      ],
      ...toFallbackUpdateJson(
        provider: first?.provider ?? 'none',
        model: first?.model ?? '',
        credentialMode: credentialMode,
      ),
    };
  }

  /// Additive update fragment for the optional frontier (심화) model slot:
  /// the single wire-shape source for `frontier_provider`, `frontier_model`,
  /// `frontier_base_url` and `frontier_reasoning_effort` (always sent) plus
  /// the write-only key fields: `frontier_api_key` ships only when [apiKey]
  /// is non-empty and `clear_frontier_api_key` only when [clearApiKey] is
  /// true. `none` (or empty) resets the whole slot, matching the hub, and a
  /// reasoning effort outside the canonical levels falls back to `''`.
  Map<String, dynamic> toFrontierUpdateJson({
    required String provider,
    required String model,
    String? credentialMode,
    String reasoningEffort = '',
  }) {
    final id = provider.trim();
    final mode = credentialMode ?? frontierCredentialMode;
    final modeEntry = (mode != null && mode.trim().isNotEmpty)
        ? <String, dynamic>{'frontier_credential_mode': mode.trim()}
        : const <String, dynamic>{};
    if (id.isEmpty || id == 'none') {
      return const <String, dynamic>{
        'frontier_provider': 'none',
        'frontier_model': '',
        'frontier_reasoning_effort': '',
      };
    }
    final effort = reasoningEffort.trim().toLowerCase();
    return <String, dynamic>{
      'frontier_provider': id,
      'frontier_model': model.trim(),
      'frontier_reasoning_effort':
          kHubBotFrontierReasoningLevels.contains(effort) ? effort : '',
      ...modeEntry,
    };
  }

  /// Additive update fragment for the web search settings: the single
  /// wire-shape source for `web_search_provider` (always sent, normalized to
  /// `firecrawl` | `tavily`) plus the write-only key fields. A key ships only
  /// when non-empty and a `clear_*_api_key` flag only when requested.
  Map<String, dynamic> toWebSearchUpdateJson({
    String? provider,
    String firecrawlApiKey = '',
    bool clearFirecrawlApiKey = false,
    String tavilyApiKey = '',
    bool clearTavilyApiKey = false,
  }) {
    final firecrawl = firecrawlApiKey.trim();
    final tavily = tavilyApiKey.trim();
    return <String, dynamic>{
      'web_search_provider': normalizeHubBotWebSearchProvider(
        provider ?? webSearchProvider,
      ),
      if (firecrawl.isNotEmpty) 'firecrawl_api_key': firecrawl,
      if (clearFirecrawlApiKey) 'clear_firecrawl_api_key': true,
      if (tavily.isNotEmpty) 'tavily_api_key': tavily,
      if (clearTavilyApiKey) 'clear_tavily_api_key': true,
    };
  }

  /// Additive copy helper: preserves every field and only swaps the two
  /// timezone strings when explicitly provided (`''` resets to auto).
  HubBotConfig copyWith({
    String? userTimezone,
    String? resolvedTimezone,
    String? reasoningEffort,
    HubBotReasoningCapabilities? reasoningCapabilities,
    String? fallbackProvider,
    String? fallbackModel,
    String? fallbackBaseUrl,
    bool? hasFallbackApiKey,
    String? fallbackApiKeyHint,
    List<HubBotFallbackEntry>? fallbackModels,
    String? frontierProvider,
    String? frontierModel,
    String? frontierBaseUrl,
    bool? hasFrontierApiKey,
    String? frontierApiKeyHint,
    String? frontierReasoningEffort,
    String? frontierCredentialMode,
    String? fallbackCredentialMode,
    String? decisionCredentialMode,
    String? webSearchProvider,
    bool? hasFirecrawlApiKey,
    String? firecrawlApiKeyHint,
    bool? hasTavilyApiKey,
    String? tavilyApiKeyHint,
  }) {
    return HubBotConfig(
      configured: configured,
      mode: mode,
      provider: provider,
      authType: authType,
      model: model,
      baseUrl: baseUrl,
      apiKeySet: apiKeySet,
      apiKeyHint: apiKeyHint,
      oauthTokenSet: oauthTokenSet,
      oauthTokenHint: oauthTokenHint,
      oauthRefreshUrl: oauthRefreshUrl,
      confirmBeforeAction: confirmBeforeAction,
      autoWelcome: autoWelcome,
      systemPrompt: systemPrompt,
      updateMode: updateMode,
      providers: providers,
      cliStatus: cliStatus,
      authFlow: authFlow,
      updatedAt: updatedAt,
      proactiveWatchdog: proactiveWatchdog,
      stallThresholdMinutes: stallThresholdMinutes,
      defaultGuidelines: defaultGuidelines,
      defaultSystemPrompt: defaultSystemPrompt,
      decisionMode: decisionMode,
      decisionEnabled: decisionEnabled,
      decisionProvider: decisionProvider,
      decisionModel: decisionModel,
      decisionBaseUrl: decisionBaseUrl,
      hasDecisionApiKey: hasDecisionApiKey,
      decisionApiKeyHint: decisionApiKeyHint,
      decisionConfidenceThreshold: decisionConfidenceThreshold,
      decisionProviders: decisionProviders,
      decisionStats: decisionStats,
      userTimezone: userTimezone ?? this.userTimezone,
      resolvedTimezone: resolvedTimezone ?? this.resolvedTimezone,
      reasoningEffort: reasoningEffort ?? this.reasoningEffort,
      reasoningCapabilities:
          reasoningCapabilities ?? this.reasoningCapabilities,
      fallbackProvider: fallbackProvider ?? this.fallbackProvider,
      fallbackModel: fallbackModel ?? this.fallbackModel,
      fallbackBaseUrl: fallbackBaseUrl ?? this.fallbackBaseUrl,
      hasFallbackApiKey: hasFallbackApiKey ?? this.hasFallbackApiKey,
      fallbackApiKeyHint: fallbackApiKeyHint ?? this.fallbackApiKeyHint,
      fallbackModels: fallbackModels ?? this.fallbackModels,
      frontierProvider: frontierProvider ?? this.frontierProvider,
      frontierModel: frontierModel ?? this.frontierModel,
      frontierBaseUrl: frontierBaseUrl ?? this.frontierBaseUrl,
      hasFrontierApiKey: hasFrontierApiKey ?? this.hasFrontierApiKey,
      frontierApiKeyHint: frontierApiKeyHint ?? this.frontierApiKeyHint,
      frontierReasoningEffort:
          frontierReasoningEffort ?? this.frontierReasoningEffort,
      frontierCredentialMode:
          frontierCredentialMode ?? this.frontierCredentialMode,
      fallbackCredentialMode:
          fallbackCredentialMode ?? this.fallbackCredentialMode,
      decisionCredentialMode:
          decisionCredentialMode ?? this.decisionCredentialMode,
      webSearchProvider: webSearchProvider ?? this.webSearchProvider,
      hasFirecrawlApiKey: hasFirecrawlApiKey ?? this.hasFirecrawlApiKey,
      firecrawlApiKeyHint: firecrawlApiKeyHint ?? this.firecrawlApiKeyHint,
      hasTavilyApiKey: hasTavilyApiKey ?? this.hasTavilyApiKey,
      tavilyApiKeyHint: tavilyApiKeyHint ?? this.tavilyApiKeyHint,
    );
  }

  bool get isAutonomous => mode.trim().toLowerCase() == 'autonomous';

  /// `true` when the 3-stage decision model is enabled (`shadow` or `on`).
  bool get isDecisionActive => decisionMode != 'off';

  /// Additive copy helper used by the offline demo client to advance local
  /// decision telemetry without re-reading config from a hub.
  HubBotConfig copyWithDecision({
    HubBotDecisionStats? decisionStats,
    String? decisionMode,
    String? decisionProvider,
    String? decisionModel,
    String? decisionBaseUrl,
    String? updatedAt,
  }) {
    final nextMode = decisionMode ?? this.decisionMode;
    return HubBotConfig(
      configured: configured,
      mode: mode,
      provider: provider,
      authType: authType,
      model: model,
      baseUrl: baseUrl,
      apiKeySet: apiKeySet,
      apiKeyHint: apiKeyHint,
      oauthTokenSet: oauthTokenSet,
      oauthTokenHint: oauthTokenHint,
      oauthRefreshUrl: oauthRefreshUrl,
      confirmBeforeAction: confirmBeforeAction,
      autoWelcome: autoWelcome,
      systemPrompt: systemPrompt,
      updateMode: updateMode,
      providers: providers,
      cliStatus: cliStatus,
      authFlow: authFlow,
      updatedAt: updatedAt ?? this.updatedAt,
      proactiveWatchdog: proactiveWatchdog,
      stallThresholdMinutes: stallThresholdMinutes,
      defaultGuidelines: defaultGuidelines,
      defaultSystemPrompt: defaultSystemPrompt,
      decisionMode: nextMode,
      decisionEnabled: nextMode != 'off',
      decisionProvider: decisionProvider ?? this.decisionProvider,
      decisionModel: decisionModel ?? this.decisionModel,
      decisionBaseUrl: decisionBaseUrl ?? this.decisionBaseUrl,
      fallbackProvider: fallbackProvider,
      fallbackModel: fallbackModel,
      fallbackBaseUrl: fallbackBaseUrl,
      hasFallbackApiKey: hasFallbackApiKey,
      fallbackApiKeyHint: fallbackApiKeyHint,
      fallbackModels: fallbackModels,
      frontierProvider: frontierProvider,
      frontierModel: frontierModel,
      frontierBaseUrl: frontierBaseUrl,
      hasFrontierApiKey: hasFrontierApiKey,
      frontierApiKeyHint: frontierApiKeyHint,
      frontierReasoningEffort: frontierReasoningEffort,
      frontierCredentialMode: frontierCredentialMode,
      fallbackCredentialMode: fallbackCredentialMode,
      decisionCredentialMode: decisionCredentialMode,
      webSearchProvider: webSearchProvider,
      hasFirecrawlApiKey: hasFirecrawlApiKey,
      firecrawlApiKeyHint: firecrawlApiKeyHint,
      hasTavilyApiKey: hasTavilyApiKey,
      tavilyApiKeyHint: tavilyApiKeyHint,
      hasDecisionApiKey: hasDecisionApiKey,
      decisionApiKeyHint: decisionApiKeyHint,
      decisionConfidenceThreshold: decisionConfidenceThreshold,
      decisionProviders: decisionProviders,
      decisionStats: decisionStats ?? this.decisionStats,
    );
  }

  String get modeLabel => isAutonomous ? 'AI 자율' : '기본 모드';

  factory HubBotConfig.fromJson(Map<String, dynamic> json) {
    final rawConfig = json['config'] ?? json['hubbot'];
    final raw = rawConfig is Map ? Map<String, dynamic>.from(rawConfig) : json;

    // Canonical broker GET /api/hubbot/config puts `providers` at the top
    // level next to `config`; older payloads nested it inside the config.
    final rawProviders = raw['providers'] ?? json['providers'];
    final providers = <HubBotProviderSpec>[];
    if (rawProviders is List) {
      for (final item in rawProviders) {
        if (item is Map) {
          final parsed = HubBotProviderSpec.fromJson(
            Map<String, dynamic>.from(item),
          );
          if (parsed.id.trim().isNotEmpty) providers.add(parsed);
        } else if (item is String && item.trim().isNotEmpty) {
          providers.add(HubBotProviderSpec(id: item.trim()));
        }
      }
    }

    // `subscription_clis` is a map keyed by provider id in the canonical
    // response, but legacy hubs sent a `cli_status` list.
    final rawCli =
        json['subscription_clis'] ??
        raw['subscription_clis'] ??
        raw['cli_status'] ??
        json['cli_status'];
    final cliStatus = HubBotCliStatus.parseAll(rawCli);

    final rawFlow =
        json['active_auth_flow'] ??
        raw['active_auth_flow'] ??
        raw['auth_flow'] ??
        json['auth_flow'] ??
        raw['flow'] ??
        json['flow'];

    final mode = _stringOrNull(raw['mode']) ?? 'builtin_stage1';
    // Additive default-guideline fields may arrive inside the nested `config`
    // envelope or at the top level next to it.
    final defaultGuidelines = HubBotDefaultGuideline.parseAll(
      raw['default_guidelines'] ?? json['default_guidelines'],
    );
    final defaultSystemPrompt =
        _stringOrNull(raw['default_system_prompt']) ??
        _stringOrNull(json['default_system_prompt']) ??
        '';
    final decisionMode = _normalizeDecisionMode(
      raw['decision_mode'] ?? json['decision_mode'],
      legacyEnabled: raw['decision_enabled'] ?? json['decision_enabled'],
    );
    final fallbackProvider =
        _stringOrNull(raw['fallback_provider'] ?? json['fallback_provider']) ??
        'none';
    final fallbackModel =
        _stringOrNull(raw['fallback_model'] ?? json['fallback_model']) ?? '';
    final fallbackBaseUrl =
        _stringOrNull(raw['fallback_base_url'] ?? json['fallback_base_url']) ??
        '';
    final hasFallbackApiKey =
        raw['has_fallback_api_key'] == true ||
        json['has_fallback_api_key'] == true;
    final fallbackApiKeyHint =
        _stringOrNull(
          raw['fallback_api_key_hint'] ?? json['fallback_api_key_hint'],
        ) ??
        '';
    final fallbackCredentialMode = _stringOrNull(
      raw['fallback_credential_mode'] ?? json['fallback_credential_mode'],
    );
    // Newer hubs send the ordered `fallback_models` chain; older hubs only
    // know the flat single-tier fields, which become a 1-entry chain.
    final rawFallbackModels = raw['fallback_models'] ?? json['fallback_models'];
    final legacyFallback = HubBotFallbackEntry(
      provider: fallbackProvider,
      model: fallbackModel,
      baseUrl: fallbackBaseUrl,
      hasApiKey: hasFallbackApiKey,
      apiKeyHint: fallbackApiKeyHint,
    );
    final fallbackModels = rawFallbackModels is List
        ? HubBotFallbackEntry.parseAll(rawFallbackModels)
        : (legacyFallback.isActive
              ? List<HubBotFallbackEntry>.unmodifiable(<HubBotFallbackEntry>[
                  legacyFallback,
                ])
              : const <HubBotFallbackEntry>[]);
    final decisionThreshold = _doubleOr(
      raw['decision_confidence_threshold'] ??
          json['decision_confidence_threshold'],
      0.70,
    ).clamp(0.40, 0.95).toDouble();
    return HubBotConfig(
      configured: raw['configured'] == true || mode == 'autonomous',
      mode: mode,
      provider: _stringOrNull(raw['provider']) ?? '',
      authType: _stringOrNull(raw['auth_type']) ?? 'none',
      model: _stringOrNull(raw['model']) ?? '',
      baseUrl: _stringOrNull(raw['base_url']) ?? '',
      apiKeySet: raw['api_key_set'] == true || raw['has_api_key'] == true,
      apiKeyHint:
          _stringOrNull(raw['api_key_hint']) ??
          _stringOrNull(raw['api_key_masked']) ??
          '',
      oauthTokenSet:
          raw['has_oauth_token'] == true || raw['oauth_token_set'] == true,
      oauthTokenHint:
          _stringOrNull(raw['oauth_token_hint']) ??
          _stringOrNull(raw['oauth_token_masked']) ??
          '',
      oauthRefreshUrl: _stringOrNull(raw['oauth_refresh_url']) ?? '',
      confirmBeforeAction: raw['confirm_before_action'] != false,
      autoWelcome: raw['auto_welcome'] != false,
      systemPrompt:
          _stringOrNull(raw['system_prompt_extra']) ??
          _stringOrNull(raw['system_prompt']) ??
          _stringOrNull(raw['system_instruction']) ??
          '',
      updateMode: _stringOrNull(raw['update_mode']) ?? '',
      providers: List<HubBotProviderSpec>.unmodifiable(providers),
      cliStatus: cliStatus,
      authFlow: rawFlow is Map
          ? HubBotAuthFlow.fromJson(Map<String, dynamic>.from(rawFlow))
          : null,
      updatedAt: _stringOrNull(raw['updated_at']) ?? '',
      proactiveWatchdog:
          raw['proactive_watchdog'] != false &&
          json['proactive_watchdog'] != false,
      stallThresholdMinutes: _intOr(
        raw['stall_threshold_minutes'] ?? json['stall_threshold_minutes'],
        15,
      ).clamp(5, 240),
      defaultGuidelines: defaultGuidelines,
      defaultSystemPrompt: defaultSystemPrompt,
      decisionMode: decisionMode,
      decisionEnabled: decisionMode != 'off',
      decisionProvider:
          _stringOrNull(
            raw['decision_provider'] ?? json['decision_provider'],
          ) ??
          'none',
      decisionModel:
          _stringOrNull(raw['decision_model'] ?? json['decision_model']) ?? '',
      decisionBaseUrl:
          _stringOrNull(
            raw['decision_base_url'] ?? json['decision_base_url'],
          ) ??
          '',
      hasDecisionApiKey:
          raw['has_decision_api_key'] == true ||
          json['has_decision_api_key'] == true,
      decisionApiKeyHint:
          _stringOrNull(
            raw['decision_api_key_hint'] ?? json['decision_api_key_hint'],
          ) ??
          '',
      decisionConfidenceThreshold: decisionThreshold,
      decisionProviders: HubBotDecisionProviderInfo.parseAll(
        json['decision_providers'] ?? raw['decision_providers'],
      ),
      decisionStats: HubBotDecisionStats.parse(
        json['decision_stats'] ?? raw['decision_stats'],
      ),
      userTimezone:
          _stringOrNull(raw['user_timezone']) ??
          _stringOrNull(json['user_timezone']) ??
          '',
      resolvedTimezone:
          _stringOrNull(raw['resolved_timezone']) ??
          _stringOrNull(json['resolved_timezone']) ??
          '',
      // Raw value preserved verbatim (hub garbage stays visible); the
      // `normalizedReasoningEffort` getter applies the safe `auto` fallback.
      reasoningEffort:
          _stringOrNull(raw['reasoning_effort'] ?? json['reasoning_effort']) ??
          'auto',
      reasoningCapabilities: _parseReasoningCapabilities(
        raw['reasoning_capabilities'] ?? json['reasoning_capabilities'],
      ),
      fallbackProvider: fallbackProvider,
      fallbackModel: fallbackModel,
      fallbackBaseUrl: fallbackBaseUrl,
      hasFallbackApiKey: hasFallbackApiKey,
      fallbackApiKeyHint: fallbackApiKeyHint,
      fallbackModels: fallbackModels,
      frontierProvider:
          _stringOrNull(
            raw['frontier_provider'] ?? json['frontier_provider'],
          ) ??
          'none',
      frontierModel:
          _stringOrNull(raw['frontier_model'] ?? json['frontier_model']) ?? '',
      frontierBaseUrl:
          _stringOrNull(
            raw['frontier_base_url'] ?? json['frontier_base_url'],
          ) ??
          '',
      hasFrontierApiKey:
          raw['has_frontier_api_key'] == true ||
          json['has_frontier_api_key'] == true,
      frontierApiKeyHint:
          _stringOrNull(
            raw['frontier_api_key_hint'] ?? json['frontier_api_key_hint'],
          ) ??
          '',
      frontierReasoningEffort:
          _stringOrNull(
            raw['frontier_reasoning_effort'] ??
                json['frontier_reasoning_effort'],
          ) ??
          '',
      frontierCredentialMode: _stringOrNull(
        raw['frontier_credential_mode'] ?? json['frontier_credential_mode'],
      ),
      fallbackCredentialMode: fallbackCredentialMode,
      decisionCredentialMode: _stringOrNull(
        raw['decision_credential_mode'] ?? json['decision_credential_mode'],
      ),
      webSearchProvider: normalizeHubBotWebSearchProvider(
        raw['web_search_provider'] ?? json['web_search_provider'],
      ),
      hasFirecrawlApiKey:
          raw['has_firecrawl_api_key'] == true ||
          json['has_firecrawl_api_key'] == true,
      firecrawlApiKeyHint:
          _stringOrNull(
            raw['firecrawl_api_key_hint'] ?? json['firecrawl_api_key_hint'],
          ) ??
          '',
      hasTavilyApiKey:
          raw['has_tavily_api_key'] == true ||
          json['has_tavily_api_key'] == true,
      tavilyApiKeyHint:
          _stringOrNull(
            raw['tavily_api_key_hint'] ?? json['tavily_api_key_hint'],
          ) ??
          '',
    );
  }
}

/// Web search providers HubBot can use, default first.
const List<String> kHubBotWebSearchProviders = <String>['firecrawl', 'tavily'];

/// Normalizes a web search provider id: `tavily` (case-insensitive) stays,
/// anything else (missing, empty, unknown) falls back to `firecrawl`.
String normalizeHubBotWebSearchProvider(Object? value) =>
    value is String && value.trim().toLowerCase() == 'tavily'
    ? 'tavily'
    : 'firecrawl';

/// Parses the optional `reasoning_capabilities` block defensively; `null`,
/// non-map or empty payloads yield the shared empty instance.
HubBotReasoningCapabilities _parseReasoningCapabilities(dynamic raw) {
  if (raw is! Map) return const HubBotReasoningCapabilities.empty();
  final parsed = HubBotReasoningCapabilities.fromJson(
    Map<String, dynamic>.from(raw),
  );
  return parsed.isEmpty ? const HubBotReasoningCapabilities.empty() : parsed;
}

/// Resolves the 3-stage decision mode defensively.
///
/// Accepts the canonical `decision_mode` string; when it is absent or garbage
/// the legacy boolean `decision_enabled` is used (`true` -> `on`), and an
/// unknown value finally falls back to `off` so older/newer hubs stay safe.
String _normalizeDecisionMode(dynamic raw, {dynamic legacyEnabled}) {
  final value = _stringOrNull(raw)?.toLowerCase();
  if (value == 'off' || value == 'shadow' || value == 'on') return value!;
  if (legacyEnabled == true) return 'on';
  return 'off';
}

/// One selectable model returned by `GET /api/hubbot/models`.
class HubBotProviderModelOption {
  const HubBotProviderModelOption({
    this.id = '',
    this.label = '',
    this.reasoningLevels,
  });

  final String id;
  final String label;

  /// Additive per-model `reasoning_levels` from `GET /hubbot/models`; `null`
  /// when the hub omitted the field (older hubs), so clients fall back to
  /// `reasoning_capabilities` without changing behavior.
  final List<String>? reasoningLevels;

  String get displayLabel => label.trim().isNotEmpty ? label.trim() : id.trim();

  factory HubBotProviderModelOption.fromJson(Map<String, dynamic> json) {
    final id = _stringOrNull(json['id']) ?? _stringOrNull(json['model']) ?? '';
    final label = _stringOrNull(json['label']) ?? _stringOrNull(json['name']);
    List<String>? reasoningLevels;
    final rawLevels = json['reasoning_levels'];
    if (rawLevels is List) {
      final parsed = <String>[];
      for (final item in rawLevels) {
        if (item is String) {
          final level = item.trim().toLowerCase();
          if (kHubBotReasoningLevels.contains(level) &&
              !parsed.contains(level)) {
            parsed.add(level);
          }
        }
      }
      reasoningLevels = List<String>.unmodifiable(parsed);
    }
    return HubBotProviderModelOption(
      id: id.trim(),
      label: (label ?? id).trim(),
      reasoningLevels: reasoningLevels,
    );
  }
}

/// Response for `GET /api/hubbot/models?provider=<id>&slot=<slot>`.
class HubBotProviderModelsResponse {
  const HubBotProviderModelsResponse({
    this.provider = '',
    this.source = '',
    this.models = const <HubBotProviderModelOption>[],
    this.liveError = '',
  });

  const HubBotProviderModelsResponse.catalog({
    this.provider = '',
    this.models = const <HubBotProviderModelOption>[],
    this.liveError = '',
  }) : source = 'catalog';

  final String provider;
  final String source;
  final List<HubBotProviderModelOption> models;
  final String liveError;

  bool get isLive => source.trim().toLowerCase() == 'live';

  factory HubBotProviderModelsResponse.fromJson(
    Map<String, dynamic> json, {
    String provider = '',
  }) {
    final rawModels = json['models'];
    final models = <HubBotProviderModelOption>[];
    if (rawModels is List) {
      for (final item in rawModels) {
        if (item is String && item.trim().isNotEmpty) {
          models.add(HubBotProviderModelOption(id: item.trim(), label: item.trim()));
        } else if (item is Map) {
          final parsed = HubBotProviderModelOption.fromJson(
            Map<String, dynamic>.from(item),
          );
          if (parsed.id.trim().isNotEmpty) models.add(parsed);
        }
      }
    }
    return HubBotProviderModelsResponse(
      provider:
          (_stringOrNull(json['provider']) ?? provider).trim().isEmpty
          ? provider.trim()
          : (_stringOrNull(json['provider']) ?? provider).trim(),
      source: (_stringOrNull(json['source']) ?? '').trim(),
      models: List<HubBotProviderModelOption>.unmodifiable(models),
      liveError: _stringOrNull(json['live_error']) ?? '',
    );
  }
}

/// Result of `POST /hubbot/test`.
class HubBotTestResult {
  const HubBotTestResult({
    this.ok = false,
    this.message = '',
    this.provider = '',
    this.model = '',
    this.latencyMs = 0,
  });

  final bool ok;
  final String message;
  final String provider;
  final String model;
  final int latencyMs;

  factory HubBotTestResult.fromJson(Map<String, dynamic> json) {
    final raw = json['result'] is Map<String, dynamic>
        ? json['result'] as Map<String, dynamic>
        : json;
    return HubBotTestResult(
      ok: raw['ok'] == true || raw['success'] == true,
      message:
          _stringOrNull(raw['message']) ?? _stringOrNull(raw['error']) ?? '',
      provider: _stringOrNull(raw['provider']) ?? '',
      model: _stringOrNull(raw['model']) ?? '',
      latencyMs:
          (raw['latency_ms'] as num?)?.toInt() ??
          (raw['latency'] as num?)?.toInt() ??
          0,
    );
  }
}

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

  /// `'queued' | 'running' | 'completed' | 'failed' | 'cancelled'`.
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

  bool get isActive => isQueued || isRunning;

  bool get isCompleted => normalizedStatus == 'completed';

  bool get isFailed => normalizedStatus == 'failed';

  bool get isCancelled => normalizedStatus == 'cancelled';

  bool get isTerminal => isCompleted || isFailed || isCancelled;

  bool get hasBatch => batchId.trim().isNotEmpty;

  String statusLabel({bool en = false}) {
    return switch (normalizedStatus) {
      'queued' => en ? 'Queued' : '대기 중',
      'running' => en ? 'Running' : '진행 중',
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
  });

  final List<HubBotJob> jobs;
  final String runtime;

  factory HubBotJobsResult.fromJson(Map<String, dynamic> json) {
    return HubBotJobsResult(
      jobs: HubBotJob.parseAll(json['jobs'] ?? json['items']),
      runtime: _stringOrNull(json['runtime']) ?? 'bun',
    );
  }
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

class HubSnapshot {
  const HubSnapshot({
    required this.peers,
    required this.recentMessages,
    required this.rooms,
    required this.tasks,
    required this.taskCounts,
    required this.autoTaskEnabled,
    this.approvals = const [],
    this.pendingApprovalsCount = 0,
    this.hubbot,
    this.schedulesSummary,
    this.eventSeq,
  });

  final List<PeerInfo> peers;
  final List<ChatMessage> recentMessages;
  final List<ChatRoomInfo> rooms;
  final List<TaskItem> tasks;
  final Map<String, int> taskCounts;
  final bool autoTaskEnabled;
  final List<HumanApproval> approvals;
  final int pendingApprovalsCount;

  /// Built-in HubBot descriptor. `null` on older hubs that omit `hubbot`.
  final HubBotInfo? hubbot;

  /// Compact summary of bot schedules from `snapshot.schedules_summary`.
  /// Optional & nullable so older hubs and test fixtures remain compatible.
  final BotSchedulesSummary? schedulesSummary;

  /// Monotonic server event watermark for versioned incremental SSE brokers.
  /// `null` on legacy brokers that do not emit `event_seq`.
  final int? eventSeq;

  factory HubSnapshot.fromJson(Map<String, dynamic> json) {
    final rawPeers = (json['peers'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(PeerInfo.fromJson)
        .toList();
    final hostsById = <String, PeerInfo>{
      for (final p in rawPeers)
        if (p.hostAgents.isNotEmpty) p.id: p,
    };
    final peers = rawPeers.map((p) {
      if (p.hostId != null && p.agentId != null) {
        final meta = hostsById[p.hostId]?.hostAgents[p.agentId];
        if (meta != null) {
          return p.withResolvedHostAgent(meta);
        }
      }
      return p;
    }).toList();
    final recentMessages = (json['recent_messages'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(ChatMessage.fromJson)
        .toList();
    final rooms = (json['rooms'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(ChatRoomInfo.fromJson)
        .toList();
    final tasks = (json['tasks'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(TaskItem.fromJson)
        .toList();
    final rawCounts = json['task_counts'];
    final taskCounts = <String, int>{};
    if (rawCounts is Map) {
      for (final entry in rawCounts.entries) {
        taskCounts[entry.key.toString()] = (entry.value as num?)?.toInt() ?? 0;
      }
    }
    final approvals = (json['approvals'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(HumanApproval.fromJson)
        .toList();
    final pendingFromJson = (json['pending_approvals_count'] as num?)?.toInt();
    final rawHubBot = json['hubbot'];
    final rawSchedulesSummary = json['schedules_summary'];
    return HubSnapshot(
      peers: peers,
      recentMessages: recentMessages,
      rooms: rooms,
      tasks: tasks,
      taskCounts: taskCounts,
      autoTaskEnabled: json['auto_task_enabled'] == true,
      approvals: approvals,
      pendingApprovalsCount:
          pendingFromJson ?? approvals.where((a) => a.isPending).length,
      hubbot: rawHubBot is Map<String, dynamic>
          ? HubBotInfo.fromJson(rawHubBot)
          : null,
      schedulesSummary: rawSchedulesSummary is Map<String, dynamic>
          ? BotSchedulesSummary.fromJson(rawSchedulesSummary)
          : null,
      eventSeq: (json['event_seq'] as num?)?.toInt(),
    );
  }
}

class CeoInboxCounts {
  const CeoInboxCounts({
    required this.decide,
    required this.unblock,
    required this.respond,
    required this.activity,
    required this.totalAction,
  });

  final int decide;
  final int unblock;
  final int respond;
  final int activity;
  final int totalAction;

  factory CeoInboxCounts.fromJson(Map<String, dynamic> json) => CeoInboxCounts(
    decide: _intOr(json['decide'], 0),
    unblock: _intOr(json['unblock'], 0),
    respond: _intOr(json['respond'], 0),
    activity: _intOr(json['activity'], 0),
    totalAction: _intOr(json['total_action'], 0),
  );
}

class CeoInboxDecideItem {
  const CeoInboxDecideItem({
    required this.key,
    required this.id,
    required this.title,
    required this.summary,
    required this.requesterId,
    required this.requesterAlias,
    required this.targetHumanId,
    this.roomId,
    this.sourceRoomId,
    this.sourceMessageId,
    this.relayMessageId,
    this.options = const [],
    this.status = 'pending',
    this.sourceRoomLabel,
    required this.createdAt,
    required this.ageMs,
    this.multiSelect = false,
    this.allowOther = false,
    this.fields = const [],
    this.answers,
    this.vaultLease,
  });

  final String key;
  final int id;
  final String title;
  final String summary;
  final String requesterId;
  final String requesterAlias;
  final String targetHumanId;
  final String? roomId;
  final String? sourceRoomId;
  final int? sourceMessageId;
  final int? relayMessageId;
  final List<String> options;
  final String status;
  final String? sourceRoomLabel;
  final String createdAt;
  final int ageMs;
  final bool multiSelect;
  final bool allowOther;
  final List<ApprovalField> fields;
  final Map<String, dynamic>? answers;
  final VaultLeaseMeta? vaultLease;

  bool get hasSecretFields =>
      fields.any((field) => field.normalizedType == 'secret');

  bool get requiresVaultAdmin => hasSecretFields || vaultLease != null;

  bool get requiresInput =>
      fields.isNotEmpty ||
      multiSelect ||
      options.isNotEmpty ||
      requiresVaultAdmin;

  /// Adapts this inbox row into the shared approval form model.
  HumanApproval toHumanApproval() => HumanApproval(
    id: id,
    requesterId: requesterId,
    requesterAlias: requesterAlias,
    targetHumanId: targetHumanId,
    sourceRoomId: sourceRoomId ?? '',
    sourceRoomLabel: sourceRoomLabel ?? '',
    sourceMessageId: sourceMessageId,
    relayMessageId: relayMessageId,
    title: title,
    summary: summary,
    status: status,
    options: options,
    multiSelect: multiSelect,
    allowOther: allowOther,
    fields: fields,
    answers: answers,
    vaultLease: vaultLease,
    createdAt: createdAt,
  );

  factory CeoInboxDecideItem.fromJson(Map<String, dynamic> json) {
    int? optInt(dynamic value) => value is num
        ? value.toInt()
        : value is String
        ? int.tryParse(value.trim())
        : null;
    final rawOptions = json['options'];
    return CeoInboxDecideItem(
      key: (json['key'] ?? '').toString(),
      id: _intOr(json['id'], 0),
      title: (json['title'] ?? '').toString(),
      summary: (json['summary'] ?? '').toString(),
      requesterId: (json['requester_id'] ?? '').toString(),
      requesterAlias: (json['requester_alias'] ?? '').toString(),
      targetHumanId: (json['target_human_id'] ?? '').toString(),
      roomId: _stringOrNull(json['room_id']),
      sourceRoomId: _stringOrNull(json['source_room_id']),
      sourceMessageId: optInt(json['source_message_id']),
      relayMessageId: optInt(json['relay_message_id']),
      options: rawOptions is List
          ? List<String>.unmodifiable(
              rawOptions
                  .map((e) => e?.toString().trim() ?? '')
                  .where((value) => value.isNotEmpty),
            )
          : const [],
      status: (json['status'] ?? 'pending').toString(),
      sourceRoomLabel: _stringOrNull(json['source_room_label']),
      createdAt: (json['created_at'] ?? '').toString(),
      ageMs: _intOr(json['age_ms'], 0),
      multiSelect:
          json['multi_select'] == true || json['multiSelect'] == true,
      allowOther: json['allow_other'] == true || json['allowOther'] == true,
      fields: _parseApprovalFieldsHelper(json['fields']),
      answers: _parseApprovalAnswersHelper(json['answers']),
      vaultLease: VaultLeaseMeta.maybeFromJson(
        json['vault_lease'] ?? json['vaultLease'],
      ),
    );
  }
}

class CeoInboxUnblockItem {
  const CeoInboxUnblockItem({
    required this.key,
    required this.kind,
    required this.id,
    required this.title,
    required this.ownerId,
    required this.ownerAlias,
    this.roomId,
    required this.reason,
    this.dueAt,
    required this.updatedAt,
  });

  final String key;
  final String kind;
  final int id;
  final String title;
  final String ownerId;
  final String ownerAlias;
  final String? roomId;
  final String reason;
  final String? dueAt;
  final String updatedAt;

  factory CeoInboxUnblockItem.fromJson(Map<String, dynamic> json) =>
      CeoInboxUnblockItem(
        key: (json['key'] ?? '').toString(),
        kind: (json['kind'] ?? 'task').toString(),
        id: _intOr(json['id'], 0),
        title: (json['title'] ?? '').toString(),
        ownerId: (json['owner_id'] ?? '').toString(),
        ownerAlias: (json['owner_alias'] ?? '').toString(),
        roomId: _stringOrNull(json['room_id']),
        reason: (json['reason'] ?? 'review').toString(),
        dueAt: _stringOrNull(json['due_at']),
        updatedAt: (json['updated_at'] ?? '').toString(),
      );
}

class CeoInboxRespondItem {
  const CeoInboxRespondItem({
    required this.key,
    required this.peerId,
    required this.peerAlias,
    required this.roomId,
    required this.count,
    required this.oldestMessageId,
    required this.oldestSentAt,
    required this.preview,
  });

  final String key;
  final String peerId;
  final String peerAlias;
  final String roomId;
  final int count;
  final int oldestMessageId;
  final String oldestSentAt;
  final String preview;

  factory CeoInboxRespondItem.fromJson(Map<String, dynamic> json) =>
      CeoInboxRespondItem(
        key: (json['key'] ?? '').toString(),
        peerId: (json['peer_id'] ?? '').toString(),
        peerAlias: (json['peer_alias'] ?? '').toString(),
        roomId: (json['room_id'] ?? '').toString(),
        count: _intOr(json['count'], 0),
        oldestMessageId: _intOr(json['oldest_message_id'], 0),
        oldestSentAt: (json['oldest_sent_at'] ?? '').toString(),
        preview: (json['preview'] ?? '').toString(),
      );
}

class CeoInboxActivityItem {
  const CeoInboxActivityItem({
    required this.key,
    required this.kind,
    required this.id,
    required this.title,
    required this.status,
    required this.actorId,
    required this.actorAlias,
    this.roomId,
    required this.at,
  });

  final String key;
  final String kind;
  final int id;
  final String title;
  final String status;
  final String actorId;
  final String actorAlias;
  final String? roomId;
  final String at;

  factory CeoInboxActivityItem.fromJson(Map<String, dynamic> json) =>
      CeoInboxActivityItem(
        key: (json['key'] ?? '').toString(),
        kind: (json['kind'] ?? '').toString(),
        id: _intOr(json['id'], 0),
        title: (json['title'] ?? '').toString(),
        status: (json['status'] ?? '').toString(),
        actorId: (json['actor_id'] ?? '').toString(),
        actorAlias: (json['actor_alias'] ?? '').toString(),
        roomId: _stringOrNull(json['room_id']),
        at: (json['at'] ?? '').toString(),
      );
}

class CeoInboxSnapshot {
  const CeoInboxSnapshot({
    required this.ok,
    required this.generatedAt,
    required this.counts,
    this.decide = const [],
    this.unblock = const [],
    this.respond = const [],
    this.activity = const [],
    this.isFallback = false,
  });

  final bool ok;
  final String generatedAt;
  final CeoInboxCounts counts;
  final List<CeoInboxDecideItem> decide;
  final List<CeoInboxUnblockItem> unblock;
  final List<CeoInboxRespondItem> respond;
  final List<CeoInboxActivityItem> activity;

  /// True when synthesized locally because the connected hub does not yet
  /// expose `GET /api/inbox`. Never part of the wire JSON.
  final bool isFallback;

  factory CeoInboxSnapshot.fromJson(Map<String, dynamic> json) {
    List<T> parseList<T>(dynamic raw, T Function(Map<String, dynamic>) parse) {
      if (raw is! List) return const [];
      final out = <T>[];
      for (final item in raw) {
        if (item is Map<String, dynamic>) {
          out.add(parse(item));
        } else if (item is Map) {
          out.add(parse(Map<String, dynamic>.from(item)));
        }
      }
      return List<T>.unmodifiable(out);
    }

    final rawCounts = json['counts'];
    return CeoInboxSnapshot(
      ok: json['ok'] == true,
      generatedAt: (json['generated_at'] ?? '').toString(),
      counts: rawCounts is Map<String, dynamic>
          ? CeoInboxCounts.fromJson(rawCounts)
          : rawCounts is Map
          ? CeoInboxCounts.fromJson(Map<String, dynamic>.from(rawCounts))
          : const CeoInboxCounts(
              decide: 0,
              unblock: 0,
              respond: 0,
              activity: 0,
              totalAction: 0,
            ),
      decide: parseList(json['decide'], CeoInboxDecideItem.fromJson),
      unblock: parseList(json['unblock'], CeoInboxUnblockItem.fromJson),
      respond: parseList(json['respond'], CeoInboxRespondItem.fromJson),
      activity: parseList(json['activity'], CeoInboxActivityItem.fromJson),
    );
  }

  factory CeoInboxSnapshot.fromLocalFallback(
    HubSnapshot snapshot, {
    String? viewerId,
    int limit = 50,
    DateTime? now,
  }) {
    final effectiveNow = (now ?? DateTime.now()).toUtc();
    final boundedLimit = limit < 1 ? 1 : limit;
    final viewer = viewerId?.trim() ?? '';

    bool targetsViewer(String targetHumanId) {
      final target = targetHumanId.trim();
      return viewer.isEmpty || target.isEmpty || target == viewer;
    }

    final pendingApprovals = snapshot.approvals
        .where((approval) => approval.isPending)
        .where((approval) => targetsViewer(approval.targetHumanId))
        .toList();
    final decideAll = pendingApprovals.map((approval) {
      final createdMs = DateTime.tryParse(
        approval.createdAt,
      )?.millisecondsSinceEpoch;
      return CeoInboxDecideItem(
        key: 'decide:${approval.id}',
        id: approval.id,
        title: approval.title,
        summary: approval.summary,
        requesterId: approval.requesterId,
        requesterAlias: approval.requesterAlias,
        targetHumanId: approval.targetHumanId,
        roomId: approval.sourceRoomId.trim().isEmpty
            ? null
            : approval.sourceRoomId,
        sourceRoomId: approval.sourceRoomId.trim().isEmpty
            ? null
            : approval.sourceRoomId,
        sourceMessageId: approval.sourceMessageId,
        relayMessageId: approval.relayMessageId,
        options: List<String>.unmodifiable(approval.options),
        status: approval.status,
        sourceRoomLabel: approval.sourceRoomLabel.trim().isEmpty
            ? null
            : approval.sourceRoomLabel,
        createdAt: approval.createdAt,
        ageMs: createdMs == null
            ? 0
            : effectiveNow.millisecondsSinceEpoch - createdMs,
        multiSelect: approval.multiSelect,
        allowOther: approval.allowOther,
        fields: approval.fields,
        answers: approval.answers,
      );
    }).toList();

    final unblockAll = <CeoInboxUnblockItem>[];
    for (final task in snapshot.tasks) {
      final rawStatus = task.status.trim().toLowerCase();
      final status = recognizedTaskStatusForInbox(rawStatus);
      if (status == null || status == 'done') continue;
      final isReview = status == 'review';
      final dueRaw = task.dueAt?.trim() ?? '';
      final due = dueRaw.isEmpty ? null : DateTime.tryParse(dueRaw);
      final isOverdue =
          (rawStatus == 'queued' || rawStatus == 'in_progress') &&
          due != null &&
          due.isBefore(effectiveNow);
      if (!isReview && !isOverdue) continue;
      final ownerId = task.assignees.isEmpty ? '' : task.assignees.first;
      unblockAll.add(
        CeoInboxUnblockItem(
          key: 'task:${task.id}',
          kind: 'task',
          id: task.id,
          title: task.title,
          ownerId: ownerId,
          ownerAlias: ownerId,
          roomId: task.roomId,
          reason: isReview ? 'review' : 'overdue',
          dueAt: task.dueAt,
          updatedAt: task.updatedAt,
        ),
      );
    }

    final activityAll = <CeoInboxActivityItem>[];
    for (final approval in snapshot.approvals) {
      if (approval.isPending) continue;
      activityAll.add(
        CeoInboxActivityItem(
          key: 'activity:approval:${approval.id}',
          kind: 'approval',
          id: approval.id,
          title: approval.title,
          status: approval.status,
          actorId: approval.decidedBy ?? approval.requesterId,
          actorAlias: approval.decidedBy ?? approval.requesterAlias,
          roomId: approval.sourceRoomId.trim().isEmpty
              ? null
              : approval.sourceRoomId,
          at: approval.decidedAt ?? approval.createdAt,
        ),
      );
    }
    for (final task in snapshot.tasks) {
      if (normalizeTaskStatusForInbox(task.status) != 'done') continue;
      final ownerId = task.assignees.isEmpty ? '' : task.assignees.first;
      activityAll.add(
        CeoInboxActivityItem(
          key: 'activity:task:${task.id}',
          kind: 'task',
          id: task.id,
          title: task.title,
          status: task.status,
          actorId: ownerId,
          actorAlias: ownerId,
          roomId: task.roomId,
          at: task.updatedAt.isNotEmpty ? task.updatedAt : task.createdAt,
        ),
      );
    }
    activityAll.sort((a, b) {
      final aMs = DateTime.tryParse(a.at)?.millisecondsSinceEpoch ?? 0;
      final bMs = DateTime.tryParse(b.at)?.millisecondsSinceEpoch ?? 0;
      final cmp = bMs.compareTo(aMs);
      return cmp != 0 ? cmp : b.id.compareTo(a.id);
    });

    final decide = decideAll.take(boundedLimit).toList(growable: false);
    final unblock = unblockAll.take(boundedLimit).toList(growable: false);
    final activity = activityAll.take(boundedLimit).toList(growable: false);
    final totalAction = decideAll.length + unblockAll.length;
    return CeoInboxSnapshot(
      ok: true,
      generatedAt: effectiveNow.toIso8601String(),
      counts: CeoInboxCounts(
        decide: decideAll.length,
        unblock: unblockAll.length,
        respond: 0,
        activity: activityAll.length,
        totalAction: totalAction,
      ),
      decide: List<CeoInboxDecideItem>.unmodifiable(decide),
      unblock: List<CeoInboxUnblockItem>.unmodifiable(unblock),
      respond: const [],
      activity: List<CeoInboxActivityItem>.unmodifiable(activity),
      isFallback: true,
    );
  }
}

String? recognizedTaskStatusForInbox(String raw) {
  final status = raw.trim().toLowerCase();
  if (status == 'todo' || status.isEmpty) return 'queued';
  if (status == 'queued' ||
      status == 'in_progress' ||
      status == 'review' ||
      status == 'done') {
    return status;
  }
  return null;
}

String normalizeTaskStatusForInbox(String raw) =>
    recognizedTaskStatusForInbox(raw) ?? 'queued';

class MessagePage {
  const MessagePage({
    required this.messages,
    required this.hasMore,
    this.nextBeforeId,
  });

  final List<ChatMessage> messages;
  final bool hasMore;
  final int? nextBeforeId;
}

class SseEvent {
  const SseEvent({required this.event, required this.data, this.id});
  final String event;
  final String data;

  /// Optional WHATWG SSE resume ID. `null` means the frame had no `id:` field;
  /// an empty string means the broker explicitly cleared the resume ID.
  final String? id;

  Map<String, dynamic>? get jsonData {
    try {
      final decoded = jsonDecode(data);
      return decoded is Map<String, dynamic> ? decoded : null;
    } catch (_) {
      return null;
    }
  }
}

/// Latest GitHub release published for the project, as reported by the hub
/// (`GET /api/version` → `latest_release`). All fields are optional because the
/// hub may have no network access to GitHub or the release may be missing.
class ReleaseInfo {
  const ReleaseInfo({
    this.version = '',
    this.tag = '',
    this.htmlUrl,
    this.apkUrl,
    this.publishedAt,
    this.notes,
  });

  final String version;
  final String tag;
  final String? htmlUrl;
  final String? apkUrl;
  final String? publishedAt;
  final String? notes;

  /// Display label: prefers a non-empty `version`, then falls back to `tag`.
  String get label {
    final v = version.trim();
    if (v.isNotEmpty) return v;
    final t = tag.trim();
    if (t.isNotEmpty) return t;
    return '';
  }

  /// Best URL to open for download: APK asset first, release page second.
  String? get downloadUrl {
    final apk = apkUrl?.trim() ?? '';
    if (apk.isNotEmpty) return apk;
    final html = htmlUrl?.trim() ?? '';
    if (html.isNotEmpty) return html;
    return null;
  }

  factory ReleaseInfo.fromJson(Map<String, dynamic> json) => ReleaseInfo(
    version: _stringOrNull(json['version']) ?? '',
    tag: _stringOrNull(json['tag']) ?? '',
    htmlUrl: _stringOrNull(json['html_url']),
    apkUrl: _stringOrNull(json['apk_url']),
    publishedAt: _stringOrNull(json['published_at']),
    notes: _stringOrNull(json['notes']),
  );
}

/// Snapshot of `GET /api/version` on the hub. Mirrors the server contract
/// field-for-field so the UI can reason about app/server update parity.
///
/// Every field tolerates absence or wrong type so an older hub that does not
/// implement the endpoint never crashes the app (it simply reads as
/// "unknown / up to date").
class VersionInfo {
  const VersionInfo({
    this.serverVersion = '',
    this.appVersion = '',
    this.repo = '',
    this.latestRelease,
    this.checkedAt,
    this.checkError,
    this.serverUpdateAvailable = false,
    this.appUpdateAvailable = false,
    this.versionMismatch = false,
    this.updateAvailable = false,
    this.deployMode = '',
    this.selfUpdateEnabled = false,
    this.updateCommand = '',
    this.updating = false,
  });

  final String serverVersion;
  final String appVersion;
  final String repo;
  final ReleaseInfo? latestRelease;
  final String? checkedAt;
  final String? checkError;
  final bool serverUpdateAvailable;
  final bool appUpdateAvailable;
  final bool versionMismatch;
  final bool updateAvailable;
  final String deployMode;
  final bool selfUpdateEnabled;
  final String updateCommand;
  final bool updating;

  factory VersionInfo.fromJson(Map<String, dynamic> json) {
    final rawRelease = json['latest_release'];
    return VersionInfo(
      serverVersion: _stringOrNull(json['server_version']) ?? '',
      appVersion: _stringOrNull(json['app_version']) ?? '',
      repo: _stringOrNull(json['repo']) ?? '',
      latestRelease: rawRelease is Map<String, dynamic>
          ? ReleaseInfo.fromJson(rawRelease)
          : null,
      checkedAt: _stringOrNull(json['checked_at']),
      checkError: _stringOrNull(json['check_error']),
      serverUpdateAvailable: json['server_update_available'] == true,
      appUpdateAvailable: json['app_update_available'] == true,
      versionMismatch: json['version_mismatch'] == true,
      updateAvailable: json['update_available'] == true,
      deployMode: _stringOrNull(json['deploy_mode']) ?? '',
      selfUpdateEnabled: json['self_update_enabled'] == true,
      updateCommand: _stringOrNull(json['update_command']) ?? '',
      updating: json['updating'] == true,
    );
  }
}

/// Result of `POST /api/system/update`. On failure the hub answers with a JSON
/// body shaped `{ok: false, error, message, update_command}` and a 4xx status;
/// we surface that as a normal `ok: false` result instead of throwing so the
/// UI can show the manual command fallback.
class ServerUpdateResult {
  const ServerUpdateResult({
    required this.ok,
    this.status = '',
    this.message = '',
    this.output = '',
    this.updateCommand = '',
    this.error,
  });

  final bool ok;
  final String status;
  final String message;
  final String output;
  final String updateCommand;
  final String? error;

  factory ServerUpdateResult.fromJson(Map<String, dynamic> json, {bool? ok}) =>
      ServerUpdateResult(
        ok: ok ?? json['ok'] == true,
        status: _stringOrNull(json['status']) ?? '',
        message: _stringOrNull(json['message']) ?? '',
        output: _stringOrNull(json['output']) ?? '',
        updateCommand: _stringOrNull(json['update_command']) ?? '',
        error: _stringOrNull(json['error']),
      );
}

/// Result of `POST /api/peers/<id>/update`. Remote-bridge updates report a
/// queued/updating lifecycle, while bot-chat updates may also carry the room
/// and message used to ask the bot.
class PeerUpdateResult {
  const PeerUpdateResult({
    required this.ok,
    this.mode = '',
    this.status = '',
    this.detail,
    this.targetId,
    this.roomId,
    this.messageId,
  });

  final bool ok;
  final String mode;
  final String status;
  final String? detail;
  final String? targetId;
  final String? roomId;
  final int? messageId;

  factory PeerUpdateResult.fromJson(Map<String, dynamic> json, {bool? ok}) {
    final rawMessageId = json['message_id'];
    final messageId = rawMessageId is num
        ? rawMessageId.toInt()
        : int.tryParse((rawMessageId ?? '').toString());
    return PeerUpdateResult(
      ok: ok ?? json['ok'] == true,
      mode: _stringOrNull(json['mode']) ?? '',
      status: _stringOrNull(json['status']) ?? '',
      detail: _stringOrNull(json['detail'] ?? json['message']),
      targetId:
          _stringOrNull(json['target_id']) ?? _stringOrNull(json['peer_id']),
      roomId: _stringOrNull(json['room_id']),
      messageId: messageId,
    );
  }
}

/// Result of `POST /peers/<id>/reconnect` (with `/api/peers/<id>/reconnect`
/// fallback on 404/405). Used for one-tap backend connection probes (`probe`)
/// and bridge process restarts (`restart`).
class PeerReconnectResult {
  const PeerReconnectResult({
    required this.ok,
    this.targetId,
    this.mode = 'probe',
    this.deliveredVia,
    this.error,
  });

  final bool ok;
  final String? targetId;
  final String mode;
  final String? deliveredVia;
  final String? error;

  factory PeerReconnectResult.fromJson(
    Map<String, dynamic> json, {
    bool? ok,
    String? fallbackTargetId,
    String fallbackMode = 'probe',
  }) {
    return PeerReconnectResult(
      ok: ok ?? json['ok'] == true,
      targetId:
          _stringOrNull(json['target_id']) ??
          _stringOrNull(json['peer_id']) ??
          fallbackTargetId,
      mode: _stringOrNull(json['mode']) ?? fallbackMode,
      deliveredVia: _stringOrNull(json['delivered_via']),
      error: _stringOrNull(json['error'] ?? json['message'] ?? json['detail']),
    );
  }
}

const Object _telephonyCopySentinel = Object();

/// Telephony bridge configuration returned by `GET /api/telephony/config`.
///
/// [revealedSecret] is intentionally ephemeral: it is populated only by a
/// save/rotate response or an explicit reveal request and is never expected
/// to be present in ordinary GET responses.
class TelephonyConfig {
  const TelephonyConfig({
    this.enabled = false,
    this.configured = false,
    this.hasSecret = false,
    this.secretMasked = '',
    this.secretSource = '',
    this.webhookUrl = '',
    this.mcpUrl = '',
    this.defaultPeerId = '',
    this.maxPerHour = 60,
    this.allowedNumbers = const <String>[],
    this.mcpAllowedHostsConfigured = false,
    this.deliveriesLastHour = 0,
    this.updatedAt = '',
    this.revealedSecret,
  });

  const TelephonyConfig.empty() : this();

  final bool enabled;
  final bool configured;
  final bool hasSecret;
  final String secretMasked;
  final String secretSource;
  final String webhookUrl;
  final String mcpUrl;
  final String defaultPeerId;
  final int maxPerHour;
  final List<String> allowedNumbers;
  final bool mcpAllowedHostsConfigured;
  final int deliveriesLastHour;
  final String updatedAt;
  final String? revealedSecret;

  TelephonyConfig copyWith({
    bool? enabled,
    bool? configured,
    bool? hasSecret,
    String? secretMasked,
    String? secretSource,
    String? webhookUrl,
    String? mcpUrl,
    String? defaultPeerId,
    int? maxPerHour,
    List<String>? allowedNumbers,
    bool? mcpAllowedHostsConfigured,
    int? deliveriesLastHour,
    String? updatedAt,
    Object? revealedSecret = _telephonyCopySentinel,
  }) {
    return TelephonyConfig(
      enabled: enabled ?? this.enabled,
      configured: configured ?? this.configured,
      hasSecret: hasSecret ?? this.hasSecret,
      secretMasked: secretMasked ?? this.secretMasked,
      secretSource: secretSource ?? this.secretSource,
      webhookUrl: webhookUrl ?? this.webhookUrl,
      mcpUrl: mcpUrl ?? this.mcpUrl,
      defaultPeerId: defaultPeerId ?? this.defaultPeerId,
      maxPerHour: maxPerHour ?? this.maxPerHour,
      allowedNumbers: allowedNumbers ?? this.allowedNumbers,
      mcpAllowedHostsConfigured:
          mcpAllowedHostsConfigured ?? this.mcpAllowedHostsConfigured,
      deliveriesLastHour: deliveriesLastHour ?? this.deliveriesLastHour,
      updatedAt: updatedAt ?? this.updatedAt,
      revealedSecret: identical(revealedSecret, _telephonyCopySentinel)
          ? this.revealedSecret
          : revealedSecret as String?,
    );
  }

  factory TelephonyConfig.fromJson(Map<String, dynamic> json) {
    int parseInt(dynamic raw, int fallback) {
      if (raw is num) return raw.toInt();
      return int.tryParse((raw ?? '').toString()) ?? fallback;
    }

    final rawAllowed = json['allowed_numbers'];
    var allowedNumbers = const <String>[];
    if (rawAllowed is List) {
      allowedNumbers = rawAllowed
          .map((e) => e.toString().trim())
          .where((e) => e.isNotEmpty)
          .toList(growable: false);
    } else if (rawAllowed is String && rawAllowed.trim().isNotEmpty) {
      allowedNumbers = rawAllowed
          .split(RegExp(r'[\s,]+'))
          .map((e) => e.trim())
          .where((e) => e.isNotEmpty)
          .toList(growable: false);
    }

    return TelephonyConfig(
      enabled: json['enabled'] == true,
      configured: json['configured'] == true,
      hasSecret: json['has_secret'] == true,
      secretMasked: _stringOrNull(json['secret_masked']) ?? '',
      secretSource: _stringOrNull(json['secret_source']) ?? '',
      webhookUrl: _stringOrNull(json['webhook_url']) ?? '',
      mcpUrl: _stringOrNull(json['mcp_url']) ?? '',
      defaultPeerId: _stringOrNull(json['default_peer_id']) ?? '',
      maxPerHour: parseInt(json['max_per_hour'], 60),
      allowedNumbers: allowedNumbers,
      mcpAllowedHostsConfigured: json['mcp_allowed_hosts_configured'] == true,
      deliveriesLastHour: parseInt(json['deliveries_last_hour'], 0),
      updatedAt: _stringOrNull(json['updated_at']) ?? '',
      revealedSecret: _stringOrNull(json['webhook_secret']),
    );
  }
}

/// Voice STT & TTS capability returned by `GET /api/voice/config`.
class VoiceSttConfig {
  const VoiceSttConfig({
    this.provider = 'none',
    this.directSttEnabled = false,
    this.directProvider = 'deepgram',
    this.directApiKeySet = false,
    this.directApiKeyHint = '',
    this.directModel = 'nova-3',
    this.ttsProvider = 'device',
    this.ttsEnabled = false,
    this.ttsApiKeySet = false,
    this.ttsApiKeyHint = '',
    this.ttsReusingSttKey = false,
    this.ttsModel = '',
    this.ttsVoice = '',
    this.livekitEnabled = false,
    this.workerOnline = false,
    this.url = '',
    this.model = 'deepgram/nova-3',
    this.language = 'ko',
    this.agentName = 'peers-stt',
    this.apiKeySet = false,
    this.apiSecretSet = false,
    this.apiKeyHint = '',
    this.source = 'none',
    bool? callEnabled,
  }) : _callEnabled = callEnabled;

  final String
  provider; // 'deepgram' | 'elevenlabs' | 'openai' | 'groq' | 'cohere' | 'livekit' | 'none'
  final bool directSttEnabled;
  final String
  directProvider; // 'deepgram' | 'elevenlabs' | 'openai' | 'groq' | 'cohere'
  final bool directApiKeySet;
  final String directApiKeyHint;
  final String directModel;
  final String
  ttsProvider; // 'device' | 'openai' | 'elevenlabs' | 'google' | 'deepgram'
  final bool ttsEnabled;
  final bool ttsApiKeySet;
  final String ttsApiKeyHint;
  final bool ttsReusingSttKey;
  final String ttsModel;
  final String ttsVoice;
  final bool livekitEnabled;

  /// Explicit `call_enabled` flag from the hub, or `null` when the hub did
  /// not send it. Calling then simply follows LiveKit enablement.
  final bool? _callEnabled;
  final bool workerOnline;
  final String url;
  final String model;
  final String language;
  final String agentName;
  final bool apiKeySet;
  final bool apiSecretSet;
  final String apiKeyHint;
  final String source;

  bool get hasCloudStt => directSttEnabled || livekitEnabled;

  /// Whether voice calling is enabled for this hub. Honors an explicit
  /// `call_enabled` flag when the hub sends one and otherwise defaults to
  /// [livekitEnabled], so unconfigured hubs report calling disabled.
  bool get callEnabled => _callEnabled ?? livekitEnabled;

  String get shortLabel {
    final p = provider != 'none'
        ? provider
        : (directSttEnabled
              ? directProvider
              : (livekitEnabled ? 'livekit' : 'none'));
    switch (p) {
      case 'deepgram':
        return 'Nova-3';
      case 'elevenlabs':
        return 'Scribe';
      case 'groq':
        return 'Groq';
      case 'openai':
        return 'Whisper';
      case 'cohere':
        return 'Cohere';
      case 'livekit':
        final m = model.toLowerCase();
        if (m.startsWith('elevenlabs/') || m.startsWith('scribe_')) {
          return 'Scribe';
        }
        return 'Nova-3';
      default:
        return '기본';
    }
  }

  String get ttsShortLabel {
    switch (ttsProvider) {
      case 'openai':
        return 'OpenAI TTS';
      case 'elevenlabs':
        return 'ElevenLabs';
      case 'google':
        return 'Google TTS';
      case 'deepgram':
        return 'Deepgram Aura';
      default:
        return '내장 TTS';
    }
  }

  factory VoiceSttConfig.fromJson(Map<String, dynamic> json) {
    final directEnabled = json['direct_stt_enabled'] == true;
    final lkEnabled = json['livekit_enabled'] == true;
    final rawCallEnabled = json['call_enabled'];
    final directProv = _stringOrNull(json['direct_provider']) ?? 'deepgram';
    final rawProv = _stringOrNull(json['provider']);
    final resolvedProv =
        rawProv ??
        (directEnabled ? directProv : (lkEnabled ? 'livekit' : 'none'));
    return VoiceSttConfig(
      provider: resolvedProv,
      directSttEnabled: directEnabled,
      directProvider: directProv,
      directApiKeySet: json['direct_api_key_set'] == true,
      directApiKeyHint: _stringOrNull(json['direct_api_key_hint']) ?? '',
      directModel: _stringOrNull(json['direct_model']) ?? 'nova-3',
      ttsProvider: _stringOrNull(json['tts_provider']) ?? 'device',
      ttsEnabled: json['tts_enabled'] == true,
      ttsApiKeySet: json['tts_api_key_set'] == true,
      ttsApiKeyHint: _stringOrNull(json['tts_api_key_hint']) ?? '',
      ttsReusingSttKey: json['tts_reusing_stt_key'] == true,
      ttsModel: _stringOrNull(json['tts_model']) ?? '',
      ttsVoice: _stringOrNull(json['tts_voice']) ?? '',
      livekitEnabled: lkEnabled,
      callEnabled: rawCallEnabled is bool ? rawCallEnabled : null,
      workerOnline: json['worker_online'] == true,
      url: _stringOrNull(json['url']) ?? '',
      model: _stringOrNull(json['model']) ?? 'deepgram/nova-3',
      language: _stringOrNull(json['language']) ?? 'ko',
      agentName: _stringOrNull(json['agent_name']) ?? 'peers-stt',
      apiKeySet: json['api_key_set'] == true,
      apiSecretSet: json['api_secret_set'] == true,
      apiKeyHint: _stringOrNull(json['api_key_hint']) ?? '',
      source: _stringOrNull(json['source']) ?? 'none',
    );
  }
}

/// Diagnostic result returned by `POST /api/voice/test`.
class VoiceTestResult {
  const VoiceTestResult({
    required this.ok,
    this.serverAuthOk = false,
    this.workerOnline = false,
    this.provider = '',
    this.latencyMs = 0,
    this.agentName = 'peers-stt',
    this.model = 'deepgram/nova-3',
    this.detail = '',
  });

  final bool ok;
  final bool serverAuthOk;
  final bool workerOnline;
  final String provider;
  final int latencyMs;
  final String agentName;
  final String model;
  final String detail;

  factory VoiceTestResult.fromJson(Map<String, dynamic> json) =>
      VoiceTestResult(
        ok: json['ok'] == true,
        serverAuthOk: json['server_auth_ok'] == true,
        workerOnline: json['worker_online'] == true,
        provider: _stringOrNull(json['provider']) ?? '',
        latencyMs: (json['latency_ms'] as num?)?.toInt() ?? 0,
        agentName: _stringOrNull(json['agent_name']) ?? 'peers-stt',
        model: _stringOrNull(json['model']) ?? 'deepgram/nova-3',
        detail: _stringOrNull(json['detail']) ?? '',
      );
}

/// Short-lived LiveKit JWT token returned by `POST /api/voice/token`.
class LiveKitVoiceToken {
  const LiveKitVoiceToken({
    required this.url,
    required this.token,
    required this.room,
    this.model = 'deepgram/nova-3',
    this.language = 'ko',
  });

  final String url;
  final String token;
  final String room;
  final String model;
  final String language;

  factory LiveKitVoiceToken.fromJson(Map<String, dynamic> json) =>
      LiveKitVoiceToken(
        url: _stringOrNull(json['url']) ?? '',
        token: _stringOrNull(json['token']) ?? '',
        room: _stringOrNull(json['room']) ?? '',
        model: _stringOrNull(json['model']) ?? 'deepgram/nova-3',
        language: _stringOrNull(json['language']) ?? 'ko',
      );
}

/// A selectable TTS / call voice entry from `GET /api/voice/voices`.
class VoiceOption {
  const VoiceOption({
    required this.id,
    required this.name,
    this.labelKo = '',
    this.labelEn = '',
    this.category = 'preset',
    this.gender,
    this.previewUrl,
  });

  final String id;
  final String name;
  final String labelKo;
  final String labelEn;
  final String category;
  final String? gender;
  final String? previewUrl;

  String displayLabel({bool isEnglish = false}) {
    final primary = isEnglish ? labelEn.trim() : labelKo.trim();
    if (primary.isNotEmpty) return primary;
    final secondary = isEnglish ? labelKo.trim() : labelEn.trim();
    if (secondary.isNotEmpty) return secondary;
    return name.trim().isNotEmpty ? name.trim() : id;
  }

  factory VoiceOption.fromJson(Map<String, dynamic> json) => VoiceOption(
    id: _stringOrNull(json['id']) ?? '',
    name: _stringOrNull(json['name']) ?? '',
    labelKo: _stringOrNull(json['label_ko']) ?? '',
    labelEn: _stringOrNull(json['label_en']) ?? '',
    category: _stringOrNull(json['category']) ?? 'preset',
    gender: _stringOrNull(json['gender']),
    previewUrl: _stringOrNull(json['preview_url']),
  );
}

/// Catalog of preset and custom TTS voices returned by `GET /api/voice/voices`.
class VoiceCatalog {
  const VoiceCatalog({
    this.provider = 'device',
    this.ttsEnabled = false,
    this.presets = const [],
    this.customVoices = const [],
    this.libraryError,
  });

  final String provider;
  final bool ttsEnabled;
  final List<VoiceOption> presets;
  final List<VoiceOption> customVoices;
  final String? libraryError;

  List<VoiceOption> get allVoices {
    final seen = <String>{};
    final out = <VoiceOption>[];
    for (final v in [...presets, ...customVoices]) {
      if (v.id.isNotEmpty && seen.add(v.id)) {
        out.add(v);
      }
    }
    return out;
  }

  factory VoiceCatalog.fromJson(Map<String, dynamic> json) {
    List<VoiceOption> parseList(dynamic raw) {
      if (raw is! List) return const [];
      return raw
          .whereType<Map<String, dynamic>>()
          .map(VoiceOption.fromJson)
          .where((v) => v.id.isNotEmpty)
          .toList();
    }

    return VoiceCatalog(
      provider: _stringOrNull(json['provider']) ?? 'device',
      ttsEnabled: json['tts_enabled'] == true,
      presets: parseList(json['presets']),
      customVoices: parseList(json['custom_voices']),
      libraryError: _stringOrNull(json['library_error']),
    );
  }
}

/// Voice call session token returned by `POST /api/voice/call/token`.
class VoiceCallToken {
  const VoiceCallToken({
    this.mode = 'turn',
    this.livekitEnabled = false,
    this.workerOnline = false,
    this.ttsEnabled = false,
    this.url = '',
    this.token = '',
    this.room = '',
    this.identity = '',
    this.peerId = '',
    this.peerLabel = '',
    this.humanId = '',
    this.chatRoomId = '',
    this.voiceId = '',
    this.voiceLabel = '',
    this.voiceProvider = 'device',
    this.language = 'ko',
    this.expiresAt,
  });

  final String mode; // 'livekit' | 'turn'
  final bool livekitEnabled;
  final bool workerOnline;
  final bool ttsEnabled;
  final String url;
  final String token;
  final String room;
  final String identity;
  final String peerId;
  final String peerLabel;
  final String humanId;
  final String chatRoomId;
  final String voiceId;
  final String voiceLabel;
  final String voiceProvider;
  final String language;
  final String? expiresAt;

  bool get isLiveKit =>
      mode == 'livekit' &&
      livekitEnabled &&
      url.trim().isNotEmpty &&
      token.trim().isNotEmpty;

  factory VoiceCallToken.fromJson(Map<String, dynamic> json) => VoiceCallToken(
    mode: _stringOrNull(json['mode']) ?? 'turn',
    livekitEnabled: json['livekit_enabled'] == true,
    workerOnline: json['worker_online'] == true,
    ttsEnabled: json['tts_enabled'] == true,
    url: _stringOrNull(json['url']) ?? '',
    token: _stringOrNull(json['token']) ?? '',
    room: _stringOrNull(json['room']) ?? '',
    identity: _stringOrNull(json['identity']) ?? '',
    peerId: _stringOrNull(json['peer_id']) ?? '',
    peerLabel: _stringOrNull(json['peer_label']) ?? '',
    humanId: _stringOrNull(json['human_id']) ?? '',
    chatRoomId: _stringOrNull(json['chat_room_id']) ?? '',
    voiceId: _stringOrNull(json['voice_id']) ?? '',
    voiceLabel: _stringOrNull(json['voice_label']) ?? '',
    voiceProvider: _stringOrNull(json['voice_provider']) ?? 'device',
    language: _stringOrNull(json['language']) ?? 'ko',
    expiresAt: _stringOrNull(json['expires_at']),
  );
}

/// Reads `value` as a non-empty string, or `null` when it is absent/blank.
///
/// Numeric versions like `2` from a sloppy JSON encoder are stringified rather
/// than dropped, but `null` and `''` both normalize to `null` so nullable
/// fields (e.g. `check_error`) behave as "not set".
String? _stringOrNull(dynamic value) {
  if (value == null) return null;
  final s = value.toString().trim();
  return s.isEmpty ? null : s;
}

/// Defensive string-list parsing for optional string arrays.
List<String> _stringList(dynamic value) {
  if (value is List) {
    final out = <String>[];
    for (final item in value) {
      if (item == null) continue;
      final s = item.toString().trim();
      if (s.isNotEmpty) out.add(s);
    }
    return List<String>.unmodifiable(out);
  }
  if (value is String) {
    final parts = value
        .split(',')
        .map((s) => s.trim())
        .where((s) => s.isNotEmpty)
        .toList();
    return List<String>.unmodifiable(parts);
  }
  return const <String>[];
}

/// Epoch-millis parsing that also accepts ISO-8601 timestamps.
int? _epochOrNull(dynamic value) {
  if (value == null) return null;
  if (value is int) return value;
  if (value is num) return value.toInt();
  if (value is String) {
    final trimmed = value.trim();
    if (trimmed.isEmpty) return null;
    final asInt = int.tryParse(trimmed);
    if (asInt != null) return asInt;
    final parsed = DateTime.tryParse(trimmed);
    if (parsed != null) return parsed.millisecondsSinceEpoch;
  }
  return null;
}

/// Defensive double parsing that never throws on garbage hub payloads.
double _doubleOr(dynamic value, double fallback) {
  if (value is double) return value;
  if (value is num) return value.toDouble();
  if (value is String) {
    final parsed = double.tryParse(value.trim());
    if (parsed != null) return parsed;
  }
  return fallback;
}

/// Defensive bool parsing that never throws on garbage hub payloads.
///
/// SQLite-backed broker fields arrive as `1`/`0`, `'true'`/`'false'` or real
/// booleans depending on the encoder, so all of them normalize here.
bool _boolOr(dynamic value, bool fallback) {
  if (value == null) return fallback;
  if (value is bool) return value;
  if (value is num) return value != 0;
  final text = value.toString().trim().toLowerCase();
  if (text.isEmpty) return fallback;
  if (text == 'true' || text == '1' || text == 'yes' || text == 'on') {
    return true;
  }
  if (text == 'false' || text == '0' || text == 'no' || text == 'off') {
    return false;
  }
  return fallback;
}

/// Defensive int parsing that never throws on garbage hub payloads.
int _intOr(dynamic value, int fallback) {
  if (value is int) return value;
  if (value is num) return value.toInt();
  if (value is String) {
    final parsed = int.tryParse(value.trim());
    if (parsed != null) return parsed;
    final asNum = num.tryParse(value.trim());
    if (asNum != null) return asNum.toInt();
  }
  return fallback;
}

/// Canonical status values for `/api/schedules`.
const List<String> kBotScheduleStatuses = <String>[
  'pending',
  'done',
  'hold',
  'deferred',
];

String normalizeBotScheduleStatus(String? raw, {String fallback = 'pending'}) {
  final v = (raw ?? '').trim().toLowerCase();
  if (kBotScheduleStatuses.contains(v)) return v;
  return fallback;
}

class BotScheduleItem {
  const BotScheduleItem({
    required this.id,
    required this.botId,
    required this.botName,
    this.botStatus = 'offline',
    this.botActivity = 'idle',
    required this.theme,
    required this.title,
    required this.why,
    this.details = '',
    required this.scheduledAt,
    this.endAt = '',
    this.durationMin = 60,
    this.status = 'pending',
    this.deferredFrom,
    this.deferReason = '',
    this.taskId,
    this.roomId,
    this.source = 'hubbot',
    this.createdBy = 'hubbot',
    this.updatedBy = 'hubbot',
    this.createdAt = '',
    this.updatedAt = '',
    this.lastWakeupAt,
    this.wakeupCount = 0,
  });

  final int id;
  final String botId;
  final String botName;
  final String botStatus;
  final String botActivity;
  final String theme;
  final String title;
  final String why;
  final String details;
  final String scheduledAt;
  final String endAt;
  final int durationMin;
  final String status;
  final String? deferredFrom;
  final String deferReason;
  final int? taskId;
  final String? roomId;
  final String source;
  final String createdBy;
  final String updatedBy;
  final String createdAt;
  final String updatedAt;
  final String? lastWakeupAt;
  final int wakeupCount;

  bool get isDeferred => status == 'deferred';

  DateTime? get scheduledAtLocal => DateTime.tryParse(scheduledAt)?.toLocal();

  DateTime? get endAtLocal {
    final parsedEnd = DateTime.tryParse(endAt)?.toLocal();
    if (parsedEnd != null) return parsedEnd;
    final start = scheduledAtLocal;
    if (start == null) return null;
    return start.add(Duration(minutes: durationMin.clamp(15, 1440)));
  }

  DateTime? get deferredFromLocal {
    final raw = deferredFrom;
    if (raw == null || raw.trim().isEmpty) return null;
    return DateTime.tryParse(raw)?.toLocal();
  }

  DateTime? get lastWakeupAtLocal {
    final raw = lastWakeupAt;
    if (raw == null || raw.trim().isEmpty) return null;
    return DateTime.tryParse(raw)?.toLocal();
  }

  BotScheduleItem copyWith({
    int? id,
    String? botId,
    String? botName,
    String? botStatus,
    String? botActivity,
    String? theme,
    String? title,
    String? why,
    String? details,
    String? scheduledAt,
    String? endAt,
    int? durationMin,
    String? status,
    String? deferredFrom,
    bool clearDeferredFrom = false,
    String? deferReason,
    int? taskId,
    bool clearTaskId = false,
    String? roomId,
    bool clearRoomId = false,
    String? source,
    String? createdBy,
    String? updatedBy,
    String? createdAt,
    String? updatedAt,
    String? lastWakeupAt,
    bool clearLastWakeupAt = false,
    int? wakeupCount,
  }) {
    return BotScheduleItem(
      id: id ?? this.id,
      botId: botId ?? this.botId,
      botName: botName ?? this.botName,
      botStatus: botStatus ?? this.botStatus,
      botActivity: botActivity ?? this.botActivity,
      theme: theme ?? this.theme,
      title: title ?? this.title,
      why: why ?? this.why,
      details: details ?? this.details,
      scheduledAt: scheduledAt ?? this.scheduledAt,
      endAt: endAt ?? this.endAt,
      durationMin: durationMin ?? this.durationMin,
      status: status ?? this.status,
      deferredFrom: clearDeferredFrom
          ? null
          : (deferredFrom ?? this.deferredFrom),
      deferReason: deferReason ?? this.deferReason,
      taskId: clearTaskId ? null : (taskId ?? this.taskId),
      roomId: clearRoomId ? null : (roomId ?? this.roomId),
      source: source ?? this.source,
      createdBy: createdBy ?? this.createdBy,
      updatedBy: updatedBy ?? this.updatedBy,
      createdAt: createdAt ?? this.createdAt,
      updatedAt: updatedAt ?? this.updatedAt,
      lastWakeupAt: clearLastWakeupAt
          ? null
          : (lastWakeupAt ?? this.lastWakeupAt),
      wakeupCount: wakeupCount ?? this.wakeupCount,
    );
  }

  factory BotScheduleItem.fromJson(Map<String, dynamic> json) {
    final botId = (json['bot_id'] ?? '').toString().trim();
    final rawBotName = (json['bot_name'] ?? '').toString().trim();
    final scheduledAt = (json['scheduled_at'] ?? '').toString().trim();
    final durationMin = _intOr(json['duration_min'], 60).clamp(15, 1440);
    var endAt = (json['end_at'] ?? '').toString().trim();
    if (endAt.isEmpty && scheduledAt.isNotEmpty) {
      final parsed = DateTime.tryParse(scheduledAt);
      if (parsed != null) {
        endAt = parsed
            .toUtc()
            .add(Duration(minutes: durationMin))
            .toIso8601String();
      }
    }
    final rawDeferredFrom = json['deferred_from']?.toString().trim();
    final rawRoomId = json['room_id']?.toString().trim();
    final rawLastWakeupAt = json['last_wakeup_at']?.toString().trim();
    final rawWakeupCount = _intOr(json['wakeup_count'], 0);
    final wakeupCount = rawWakeupCount < 0 ? 0 : rawWakeupCount;
    final rawTaskId = json['task_id'];
    int? parsedTaskId;
    if (rawTaskId != null) {
      final t = _intOr(rawTaskId, 0);
      if (t > 0) parsedTaskId = t;
    }
    return BotScheduleItem(
      id: _intOr(json['id'], 0),
      botId: botId,
      botName: rawBotName.isNotEmpty ? rawBotName : botId,
      botStatus: (json['bot_status'] ?? 'offline').toString().trim(),
      botActivity: (json['bot_activity'] ?? 'idle').toString().trim(),
      theme: (json['theme'] ?? '').toString().trim(),
      title: (json['title'] ?? '').toString().trim(),
      why: (json['why'] ?? '').toString().trim(),
      details: (json['details'] ?? '').toString(),
      scheduledAt: scheduledAt,
      endAt: endAt,
      durationMin: durationMin,
      status: normalizeBotScheduleStatus(json['status']?.toString()),
      deferredFrom: rawDeferredFrom != null && rawDeferredFrom.isNotEmpty
          ? rawDeferredFrom
          : null,
      deferReason: (json['defer_reason'] ?? '').toString(),
      taskId: parsedTaskId,
      roomId: rawRoomId != null && rawRoomId.isNotEmpty ? rawRoomId : null,
      source: (json['source'] ?? 'hubbot').toString().trim(),
      createdBy: (json['created_by'] ?? 'hubbot').toString().trim(),
      updatedBy: (json['updated_by'] ?? 'hubbot').toString().trim(),
      createdAt: (json['created_at'] ?? '').toString(),
      updatedAt: (json['updated_at'] ?? '').toString(),
      lastWakeupAt: rawLastWakeupAt != null && rawLastWakeupAt.isNotEmpty
          ? rawLastWakeupAt
          : null,
      wakeupCount: wakeupCount,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'bot_id': botId,
    'bot_name': botName,
    'bot_status': botStatus,
    'bot_activity': botActivity,
    'theme': theme,
    'title': title,
    'why': why,
    'details': details,
    'scheduled_at': scheduledAt,
    'end_at': endAt,
    'duration_min': durationMin,
    'status': status,
    'deferred_from': deferredFrom,
    'defer_reason': deferReason,
    'task_id': taskId,
    'room_id': roomId,
    'source': source,
    'created_by': createdBy,
    'updated_by': updatedBy,
    'created_at': createdAt,
    'updated_at': updatedAt,
    'last_wakeup_at': lastWakeupAt,
    'wakeup_count': wakeupCount,
  };
}

class BotScheduleBotLane {
  const BotScheduleBotLane({
    required this.id,
    required this.name,
    this.status = 'offline',
    this.activity = 'idle',
    this.role = 'bot',
    this.hostId,
  });

  final String id;
  final String name;
  final String status;
  final String activity;
  final String role;
  final String? hostId;

  bool get isOnline => status.toLowerCase() == 'online';

  factory BotScheduleBotLane.fromJson(Map<String, dynamic> json) {
    final id = (json['id'] ?? '').toString().trim();
    final rawName = (json['name'] ?? '').toString().trim();
    final rawHostId = json['host_id']?.toString().trim();
    return BotScheduleBotLane(
      id: id,
      name: rawName.isNotEmpty ? rawName : id,
      status: (json['status'] ?? 'offline').toString().trim(),
      activity: (json['activity'] ?? 'idle').toString().trim(),
      role: (json['role'] ?? 'bot').toString().trim(),
      hostId: rawHostId != null && rawHostId.isNotEmpty ? rawHostId : null,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'id': id,
    'name': name,
    'status': status,
    'activity': activity,
    'role': role,
    'host_id': hostId,
  };
}

class BotSchedulesSummary {
  const BotSchedulesSummary({
    this.total = 0,
    this.pending = 0,
    this.done = 0,
    this.hold = 0,
    this.deferred = 0,
    this.updatedAt,
  });

  const BotSchedulesSummary.empty()
    : total = 0,
      pending = 0,
      done = 0,
      hold = 0,
      deferred = 0,
      updatedAt = null;

  final int total;
  final int pending;
  final int done;
  final int hold;
  final int deferred;
  final String? updatedAt;

  int countForStatus(String status) => switch (status) {
    'all' => total,
    'pending' => pending,
    'done' => done,
    'hold' => hold,
    'deferred' => deferred,
    _ => 0,
  };

  factory BotSchedulesSummary.fromJson(Map<String, dynamic> json) {
    final pending = _intOr(json['pending'], 0);
    final done = _intOr(json['done'], 0);
    final hold = _intOr(json['hold'], 0);
    final deferred = _intOr(json['deferred'], 0);
    final total = json.containsKey('total')
        ? _intOr(json['total'], pending + done + hold + deferred)
        : pending + done + hold + deferred;
    final rawUpdated = json['updated_at']?.toString().trim();
    return BotSchedulesSummary(
      total: total,
      pending: pending,
      done: done,
      hold: hold,
      deferred: deferred,
      updatedAt: rawUpdated != null && rawUpdated.isNotEmpty
          ? rawUpdated
          : null,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'total': total,
    'pending': pending,
    'done': done,
    'hold': hold,
    'deferred': deferred,
    'updated_at': updatedAt,
  };
}

class BotSchedulesResponse {
  const BotSchedulesResponse({
    this.ok = true,
    this.timezone = 'Asia/Seoul',
    this.schedules = const <BotScheduleItem>[],
    this.bots = const <BotScheduleBotLane>[],
    this.counts = const BotSchedulesSummary.empty(),
    this.themes = const <String>[],
  });

  final bool ok;
  final String timezone;
  final List<BotScheduleItem> schedules;
  final List<BotScheduleBotLane> bots;
  final BotSchedulesSummary counts;
  final List<String> themes;

  factory BotSchedulesResponse.fromJson(Map<String, dynamic> json) {
    final schedules = (json['schedules'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(BotScheduleItem.fromJson)
        .toList();
    final bots = (json['bots'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(BotScheduleBotLane.fromJson)
        .toList();
    final rawCounts = json['counts'];
    final counts = rawCounts is Map<String, dynamic>
        ? BotSchedulesSummary.fromJson(rawCounts)
        : BotSchedulesSummary(
            total: schedules.length,
            pending: schedules.where((s) => s.status == 'pending').length,
            done: schedules.where((s) => s.status == 'done').length,
            hold: schedules.where((s) => s.status == 'hold').length,
            deferred: schedules.where((s) => s.status == 'deferred').length,
          );
    final themes = (json['themes'] as List? ?? const [])
        .map((e) => e.toString().trim())
        .where((e) => e.isNotEmpty)
        .toList();
    final rawTz = (json['timezone'] ?? 'Asia/Seoul').toString().trim();
    return BotSchedulesResponse(
      ok: _boolOr(json['ok'], true),
      timezone: rawTz.isNotEmpty ? rawTz : 'Asia/Seoul',
      schedules: List<BotScheduleItem>.unmodifiable(schedules),
      bots: List<BotScheduleBotLane>.unmodifiable(bots),
      counts: counts,
      themes: List<String>.unmodifiable(themes),
    );
  }
}

// ---------------------------------------------------------------------------
// HubBot report documents (`/api/hubbot/reports`).
// ---------------------------------------------------------------------------

/// Canonical `hubbot_reports.category` values from the broker schema.
const List<String> kHubBotReportCategories = <String>[
  'briefing',
  'analysis',
  'incident',
  'progress',
  'decision',
  'general',
];

/// Normalizes a raw report category into the canonical set (default
/// `general`), tolerating sloppy encoders and unknown values.
String normalizeHubBotReportCategory(
  dynamic raw, {
  String fallback = 'general',
}) {
  final v = (raw?.toString() ?? '').trim().toLowerCase();
  if (kHubBotReportCategories.contains(v)) return v;
  return fallback;
}

/// Normalizes a raw report status into `published` / `archived`.
String normalizeHubBotReportStatus(
  dynamic raw, {
  String fallback = 'published',
}) {
  final v = (raw?.toString() ?? '').trim().toLowerCase();
  if (v == 'published' || v == 'archived') return v;
  return fallback;
}

/// Inline report link marker `[[report:<id>|<title>]]` embedded in chat text
/// by the broker whenever a new report document is announced in a room.
final RegExp _kReportMarkerRe = RegExp(r'\[\[report:(\d+)\|([^\[\]|]*)\]\]');

/// Parses every `[[report:<id>|<title>]]` marker in [text], deduped by id.
///
/// Titles that would break the marker syntax (containing `|`, `[` or `]`)
/// never match, matching the broker's `safeTitle` escaping on creation.
List<({int id, String title})> parseReportMarkers(String text) {
  if (!text.contains('[[report:')) {
    return const <({int id, String title})>[];
  }
  final out = <({int id, String title})>[];
  final seen = <int>{};
  for (final match in _kReportMarkerRe.allMatches(text)) {
    final id = int.tryParse(match.group(1) ?? '');
    if (id == null || !seen.add(id)) continue;
    out.add((id: id, title: (match.group(2) ?? '').trim()));
  }
  return out;
}

/// Removes `[[report:<id>|<title>]]` markers from chat bubble text.
///
/// Marker-only lines disappear entirely so an announcement bubble reduces to
/// its prose, and inline markers collapse to a single clean space instead of
/// leaving doubled spaces or stray blank lines behind.
String stripReportMarkers(String text) {
  if (!text.contains('[[report:')) return text;
  final kept = <String>[];
  for (final line in text.split('\n')) {
    if (!_kReportMarkerRe.hasMatch(line)) {
      kept.add(line);
      continue;
    }
    final stripped = line
        .replaceAll(_kReportMarkerRe, ' ')
        .replaceAll(RegExp(r' {2,}'), ' ')
        .trim();
    if (stripped.isEmpty) continue;
    kept.add(stripped);
  }
  return kept.join('\n');
}

/// One durable HubBot report document from `GET /api/hubbot/reports`.
///
/// Compact list payloads omit `body_md` (only `body_len` is guaranteed), so
/// screens that need the full document fetch it by [id] via
/// `HubApiClient.fetchHubBotReport`.
class HubBotReport {
  const HubBotReport({
    required this.id,
    this.title = '',
    this.summary = '',
    this.category = 'general',
    this.bodyMd = '',
    this.status = 'published',
    this.roomId = '',
    this.taskId,
    this.botId = 'hubbot',
    this.createdBy = 'hubbot',
    this.createdAt = 0,
    this.updatedAt = 0,
    this.bodyLen = 0,
    this.format = 'markdown',
    this.hasHtml = false,
    this.bodyHtml = '',
    this.htmlViewUrl = '',
  });

  final int id;

  /// Headline (max 240 chars on creation). Always rendered with full wrap in
  /// the viewer, never ellipsized.
  final String title;

  /// Optional executive summary rendered as a callout above the body.
  final String summary;

  /// One of [kHubBotReportCategories].
  final String category;

  /// Full Markdown document body (empty in compact list rows).
  final String bodyMd;

  /// `published` or `archived`.
  final String status;

  /// Origin room (empty when the report is hub-wide).
  final String roomId;

  /// Optional linked task id.
  final int? taskId;

  final String botId;
  final String createdBy;

  /// Epoch millis (accepts ISO-8601 and epoch on decode).
  final int createdAt;
  final int updatedAt;

  /// Server-reported `body_md` length, present even in compact list rows.
  final int bodyLen;

  /// Report body format: 'markdown' (default) or 'html'.
  final String format;

  /// Whether the hub stored a self-contained HTML body for this report.
  final bool hasHtml;

  /// Raw HTML body (empty when the report is markdown-only). Large by
  /// design, so the viewer opens it via [htmlViewUrl] instead of rendering.
  final String bodyHtml;

  /// Hub path or absolute URL for the rendered HTML report view. May be
  /// relative (resolved against the active hub base URL on open).
  final String htmlViewUrl;

  String get normalizedFormat => format.trim().toLowerCase();

  String get normalizedCategory => category.trim().toLowerCase();

  String get normalizedStatus => status.trim().toLowerCase();

  bool get isArchived => normalizedStatus == 'archived';

  bool get hasBody => bodyMd.trim().isNotEmpty;

  String categoryLabel({bool en = false}) => switch (normalizedCategory) {
    'briefing' => en ? 'Briefing' : '브리핑',
    'analysis' => en ? 'Analysis' : '분석',
    'incident' => en ? 'Incident' : '장애',
    'progress' => en ? 'Progress' : '진행',
    'decision' => en ? 'Decision' : '결정',
    'general' => en ? 'General' : '일반',
    _ => en ? 'Report' : '보고서',
  };

  HubBotReport copyWith({
    String? title,
    String? summary,
    String? category,
    String? bodyMd,
    String? status,
    String? roomId,
    int? taskId,
    String? botId,
    String? createdBy,
    int? createdAt,
    int? updatedAt,
    int? bodyLen,
    String? format,
    bool? hasHtml,
    String? bodyHtml,
    String? htmlViewUrl,
  }) {
    return HubBotReport(
      id: id,
      title: title ?? this.title,
      summary: summary ?? this.summary,
      category: category ?? this.category,
      bodyMd: bodyMd ?? this.bodyMd,
      status: status ?? this.status,
      roomId: roomId ?? this.roomId,
      taskId: taskId ?? this.taskId,
      botId: botId ?? this.botId,
      createdBy: createdBy ?? this.createdBy,
      createdAt: createdAt ?? this.createdAt,
      updatedAt: updatedAt ?? this.updatedAt,
      bodyLen: bodyLen ?? this.bodyLen,
      format: format ?? this.format,
      hasHtml: hasHtml ?? this.hasHtml,
      bodyHtml: bodyHtml ?? this.bodyHtml,
      htmlViewUrl: htmlViewUrl ?? this.htmlViewUrl,
    );
  }

  factory HubBotReport.fromJson(Map<String, dynamic> json) {
    final body = _stringOrNull(json['body_md'] ?? json['bodyMd']) ?? '';
    final taskIdRaw = (json['task_id'] ?? json['taskId'])?.toString().trim();
    final taskId = (taskIdRaw == null || taskIdRaw.isEmpty)
        ? null
        : int.tryParse(taskIdRaw);
    return HubBotReport(
      id: _intOr(json['id'], 0),
      title: _stringOrNull(json['title']) ?? '',
      summary: _stringOrNull(json['summary']) ?? '',
      category: normalizeHubBotReportCategory(json['category']),
      bodyMd: body,
      status: normalizeHubBotReportStatus(json['status']),
      roomId: _stringOrNull(json['room_id'] ?? json['roomId']) ?? '',
      taskId: taskId,
      botId: _stringOrNull(json['bot_id'] ?? json['botId']) ?? 'hubbot',
      createdBy:
          _stringOrNull(json['created_by'] ?? json['createdBy']) ?? 'hubbot',
      createdAt: _epochOrNull(json['created_at'] ?? json['createdAt']) ?? 0,
      updatedAt: _epochOrNull(json['updated_at'] ?? json['updatedAt']) ?? 0,
      bodyLen: _intOr(json['body_len'] ?? json['bodyLen'], body.length),
      format: _stringOrNull(json['format'])?.trim().isNotEmpty == true
          ? _stringOrNull(json['format'])!.trim()
          : 'markdown',
      hasHtml: (json['has_html'] ?? json['hasHtml']) == true,
      bodyHtml: _stringOrNull(json['body_html'] ?? json['bodyHtml']) ?? '',
      htmlViewUrl:
          _stringOrNull(json['html_view_url'] ?? json['htmlViewUrl']) ?? '',
    );
  }

  /// Parses the `reports` array of a list response (or a bare array).
  static List<HubBotReport> parseAll(dynamic raw) {
    final source = raw is List ? raw : (raw is Map ? raw['reports'] : null);
    final out = <HubBotReport>[];
    if (source is List) {
      for (final item in source) {
        if (item is Map) {
          out.add(HubBotReport.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return List<HubBotReport>.unmodifiable(out);
  }
}
