import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import '../models/hub_models.dart';
import '../models/hubbot_provider_logic.dart';
import '../widgets/link_safety_sheet.dart';
import 'hub_api_client.dart';

part 'demo_hub_client/demo_hub_seed_data.dart';
part 'demo_hub_client/demo_job_cards.dart';

/// Reserved hub identifier for the built-in interactive Demo Mode sandbox.
const String kDemoHubId = '__demo_hub__';

/// Reserved pseudo-URL for the built-in interactive Demo Mode sandbox.
const String kDemoHubUrl = 'demo://peers-bridge';

/// Non-secret placeholder token used exclusively inside the local Demo Mode.
const String kDemoHubToken = 'demo-mode-token';

/// Six public, portable default operating guidelines shipped with Demo Mode.
///
/// Distribution-safe by design: no hostnames, operator names, or private
/// workspace details. Real hubs serve the same shape from
/// `GET /hubbot/config` as additive `default_guidelines`.
const List<HubBotDefaultGuideline> kDemoHubBotDefaultGuidelines =
    <HubBotDefaultGuideline>[
      HubBotDefaultGuideline(
        id: 'confirm-irreversible',
        category: 'safety',
        title: '되돌릴 수 없는 실행은 먼저 확인',
        rule:
            '배포·결제·삭제처럼 되돌리기 어려운 작업은 실행 전에 사람의 '
            '확인을 받고, 확인된 범위 안에서만 진행합니다.',
        tags: <String>['safety', 'approval'],
      ),
      HubBotDefaultGuideline(
        id: 'evidence-before-claim',
        category: 'quality',
        title: '근거 없는 단정 금지',
        rule:
            '확인되지 않은 내용은 추측으로 단정하지 않고, 확인된 근거와 '
            '불확실한 부분을 나누어 안내합니다.',
        tags: <String>['quality', 'evidence'],
      ),
      HubBotDefaultGuideline(
        id: 'concise-korean',
        category: 'communication',
        title: '간결한 안내',
        rule:
            '한 문장에는 핵심 하나만 담고, 단계가 여러 개일 때만 목록으로 '
            '나누어 짧게 설명합니다.',
        tags: <String>['communication', 'clarity'],
      ),
      HubBotDefaultGuideline(
        id: 'least-privilege',
        category: 'security',
        title: '최소 권한 원칙',
        rule:
            '업무에 필요한 최소 범위의 권한만 요청하고, 비밀값·토큰은 '
            '화면이나 대화에 그대로 노출하지 않습니다.',
        tags: <String>['security', 'privacy'],
      ),
      HubBotDefaultGuideline(
        id: 'small-steps-verify',
        category: 'reliability',
        title: '작게 실행하고 바로 검증',
        rule:
            '한 번에 하나씩 작게 실행하고 결과를 확인한 뒤 다음 단계로 '
            '진행하며, 실패하면 원인을 먼저 확인합니다.',
        tags: <String>['reliability', 'verification'],
      ),
      HubBotDefaultGuideline(
        id: 'state-limits',
        category: 'trust',
        title: '모르면 솔직하게 알림',
        rule:
            '지원하지 않는 기능이나 사람의 확인이 필요한 부분은 가능한 대안과 '
            '함께 분명하게 알립니다.',
        tags: <String>['trust', 'transparency'],
      ),
    ];

/// Returns `true` when [profile] refers to the local Demo Mode hub.
bool isDemoHub(HubProfile? profile) =>
    profile != null && (profile.id == kDemoHubId || profile.url == kDemoHubUrl);

/// Builds a [HubProfile] for the interactive local Demo Mode sandbox.
HubProfile createDemoHubProfile({bool korean = true}) => HubProfile(
  id: kDemoHubId,
  name: korean ? '데모 허브 (체험 모드)' : 'Demo Hub (Sandbox)',
  url: kDemoHubUrl,
  token: kDemoHubToken,
  addedAt: '2026-01-01T00:00:00Z',
);

/// Convenience alias for [createDemoHubProfile].
HubProfile createDemoHubConfig({bool korean = true}) =>
    createDemoHubProfile(korean: korean);

const _demoMimeTypes = <String, String>{
  'png': 'image/png',
  'jpg': 'image/jpeg',
  'jpeg': 'image/jpeg',
  'gif': 'image/gif',
  'webp': 'image/webp',
  'svg': 'image/svg+xml',
  'pdf': 'application/pdf',
  'txt': 'text/plain',
  'md': 'text/markdown',
  'csv': 'text/csv',
  'html': 'text/html',
  'htm': 'text/html',
  'json': 'application/json',
  'zip': 'application/zip',
  'mp3': 'audio/mpeg',
  'wav': 'audio/wav',
  'm4a': 'audio/mp4',
  'mp4': 'video/mp4',
  'mov': 'video/quicktime',
  'webm': 'video/webm',
};

String _detectMimeType(String filename) {
  final dot = filename.lastIndexOf('.');
  if (dot < 0 || dot == filename.length - 1) {
    return 'application/octet-stream';
  }
  final ext = filename.substring(dot + 1).toLowerCase();
  return _demoMimeTypes[ext] ?? 'application/octet-stream';
}

/// Self-contained, in-memory [HubApiClient] powering Demo Mode with zero
/// network calls.
///
/// Pre-populates generic OSS peers (`me`, `scout`, `builder`, `reviewer`),
/// direct/group/all rooms, quick-reply choice buttons, a sample text
/// attachment card, and Task Board items across all four statuses
/// (`queued`, `in_progress`, `review`, `done`). All mutations emit live
/// [SseEvent] updates through [connectSse], and sending messages to online
/// demo bots schedules cancelable simulated replies.
class DemoHubApiClient extends HubApiClient {
  DemoHubApiClient({
    this.korean = true,
    this.replyDelay = const Duration(milliseconds: 350),
    this.includeChoiceApproval = false,
    super.httpClient,
  }) : super(baseUrl: 'http://localhost', token: kDemoHubToken) {
    _seedInitialData();
    _seedVaultInitialData();
  }

  /// Controls whether seeded copy and simulated bot replies default to Korean.
  final bool korean;

  /// Delay before online demo bots respond to user messages.
  ///
  /// Keep configurable so unit and widget tests can use short delays and
  /// verify clean timer cancellation on [close].
  final Duration replyDelay;

  /// When true, seeds extra approval fixtures on top of the classic one:
  /// a pending 3-way multi-choice approval relayed into `direct:builder`
  /// and an already-cancelled approval in `direct:reviewer`.
  ///
  /// Off by default so existing demo snapshots (pending counts, message
  /// tails, single-approval tests) stay byte-for-byte stable.
  final bool includeChoiceApproval;

  final StreamController<SseEvent> _streamController =
      StreamController<SseEvent>.broadcast();
  final Set<Timer> _pendingTimers = <Timer>{};

  final List<PeerInfo> _peers = <PeerInfo>[];
  final List<DeletedPeerInfo> _deletedPeers = <DeletedPeerInfo>[];
  final List<ChatRoomInfo> _rooms = <ChatRoomInfo>[];
  final List<ChatMessage> _messages = <ChatMessage>[];
  final List<TaskItem> _tasks = <TaskItem>[];
  final List<BotScheduleItem> _botSchedules = <BotScheduleItem>[];
  final Set<String> _hiddenTaskRoomIds = <String>{};
  bool _autoHideCompletedTaskRooms = false;
  final List<HumanApproval> _approvals = <HumanApproval>[];
  final Map<String, MessageAttachment> _attachmentsById =
      <String, MessageAttachment>{};

  late VoiceSttConfig _voiceConfig;
  late TelephonyConfig _telephonyConfig;
  late HubBotInfo _hubBotInfo;
  late HubBotConfig _hubBotConfig;
  HubBotAuthFlow? _hubBotFlow;

  /// Demo decision-model telemetry, advanced by [testHubBotDecision] so the
  /// settings sheet's stats banner has something to show.
  HubBotDecisionStats _hubBotDecisionStats = const HubBotDecisionStats.empty();
  late HubBotBriefing _hubBotBriefing;
  final List<HubBotMemory> _hubBotMemories = <HubBotMemory>[];
  final List<HubBotMission> _hubBotMissions = <HubBotMission>[];
  final List<HubBotRoutine> _hubBotRoutines = <HubBotRoutine>[];
  final List<HubBotJob> _hubBotJobs = <HubBotJob>[];
  final Set<int> _demoAcceptedJobIds = <int>{};
  final List<HubBotSkill> _hubBotSkills = <HubBotSkill>[];
  final List<HubBotEvolution> _hubBotEvolutions = <HubBotEvolution>[];
  HubBotDreamResult? _lastHubBotDream;
  int _nextEvolutionId = 1;
  int _nextMemoryId = 1;
  int _nextMissionId = 1;
  int _nextRoutineId = 1;
  int _nextRoutineRunId = 1;
  int _nextJobId = 1;
  final String _hubBotRuntimeMode = 'rust';
  final bool _hubBotRustHealthy = true;
  String? _telephonySecret;
  int _telephonySecretSeq = 0;
  int _telephonyTestSeq = 0;
  int _telephonyDeliveriesLastHour = 0;

  // Built-in demo Secret Vault state (masked entries, bot keys, leases, audit).
  bool _vaultConfigured = true;
  String _vaultAdminKeySource = 'db';
  String? _demoDbAdminKey;
  DateTime? _vaultAdminKeyUpdatedAt;
  String? _activeVaultAdminToken;
  final Map<String, VaultEntry> _vaultEntries = <String, VaultEntry>{};
  final List<VaultBotKey> _vaultBotKeys = <VaultBotKey>[];
  final List<VaultLease> _vaultLeases = <VaultLease>[];
  final List<VaultAuditEntry> _vaultAudit = <VaultAuditEntry>[];
  int _nextVaultEntrySeq = 3;
  int _nextVaultBotKeySeq = 1;
  int _nextVaultLeaseSeq = 1;
  int _nextVaultAuditSeq = 1;

  final bool _autoTaskEnabled = false;
  bool _closed = false;

  int _nextMessageId = 1;
  int _nextTaskId = 1;
  int _nextScheduleId = 1;
  int _nextApprovalId = 1;
  int _nextRoomSeq = 1;
  int _nextPeerSeq = 1;
  int _nextAttachmentSeq = 1;

  bool get isClosed => _closed;

  @override
  String get baseUrl => kDemoHubUrl;

  @override
  Map<String, String> get imageHeaders => const {};

  @override
  String attachmentUrl(String attachmentId, {bool inline = true}) {
    final encoded = Uri.encodeComponent(attachmentId);
    return '$kDemoHubUrl/attachments/$encoded${inline ? '?inline=1' : ''}';
  }

  String _t(String ko, String en) => korean ? ko : en;

  String _isoOffset(Duration offset) =>
      DateTime.now().toUtc().add(offset).toIso8601String();

  String _nowIso() => DateTime.now().toUtc().toIso8601String();

  PeerInfo? _peerById(String id) {
    for (final p in _peers) {
      if (p.id == id) return p;
    }
    return null;
  }

  ChatMessage? _messageById(int id) {
    for (final m in _messages) {
      if (m.id == id) return m;
    }
    return null;
  }

  Map<String, int> _computeTaskCounts() {
    final counts = <String, int>{
      'queued': 0,
      'in_progress': 0,
      'review': 0,
      'done': 0,
    };
    for (final t in _tasks) {
      counts[t.status] = (counts[t.status] ?? 0) + 1;
    }
    return counts;
  }

  void _recomputePeerUndeliveredCounts() {
    for (var i = 0; i < _peers.length; i++) {
      final peer = _peers[i];
      final count = _messages
          .where((m) => m.toId == peer.id && !m.delivered)
          .length;
      if (peer.undeliveredCount != count) {
        _peers[i] = _copyPeer(peer, undeliveredCount: count);
      }
    }
  }

  HubSnapshot _buildSnapshot() {
    _recomputePeerUndeliveredCounts();
    return HubSnapshot(
      peers: List<PeerInfo>.unmodifiable(_peers),
      recentMessages: List<ChatMessage>.unmodifiable(_messages),
      rooms: List<ChatRoomInfo>.unmodifiable(_rooms),
      tasks: List<TaskItem>.unmodifiable(_tasks),
      taskCounts: Map<String, int>.unmodifiable(_computeTaskCounts()),
      autoTaskEnabled: _autoTaskEnabled,
      approvals: List<HumanApproval>.unmodifiable(_approvals),
      pendingApprovalsCount: _approvals.where((a) => a.isPending).length,
      hubbot: _hubBotInfo,
      schedulesSummary: _computeBotSchedulesSummary(),
    );
  }

  Map<String, dynamic> _peerToJson(PeerInfo p) => <String, dynamic>{
    'id': p.id,
    'alias': p.alias,
    'alias_custom': p.aliasCustom,
    'display_name': p.displayName,
    'agent_name': p.agentName,
    'host_alias': p.hostAlias,
    'role': p.role,
    'kind': p.kind,
    'status': p.status,
    'activity': p.activity,
    'activity_detail': p.activityDetail,
    'activity_updated_at': p.activityUpdatedAt,
    'summary': p.summary,
    'host_id': p.hostId,
    'agent_id': p.agentId,
    'muted': p.muted,
    'notify_muted': p.notifyMuted,
    'undelivered_count': p.undeliveredCount,
    'last_seen': p.lastSeen,
    'client_version': p.clientVersion,
    'client_adapter': p.clientAdapter,
    'update_available': p.updateAvailable,
    'update_mode': p.updateMode,
    'remote_update_status': p.remoteUpdateStatus,
    'remote_update_detail': p.remoteUpdateDetail,
    'voice_id': p.voiceId,
    'voice_label': p.voiceLabel,
    'voice_provider': p.voiceProvider,
    'effective_voice_id': p.effectiveVoiceId,
    'effective_voice_label': p.effectiveVoiceLabel,
    'effective_voice_provider': p.effectiveVoiceProvider,
    'avatar_character': p.avatarCharacter,
    'avatar_shape': p.avatarShape,
    'avatar_color': p.avatarColor,
  };

  Map<String, dynamic> _attachmentToJson(MessageAttachment a) =>
      <String, dynamic>{
        'id': a.id,
        'name': a.name,
        'size': a.size,
        'mime': a.mime,
        'sha256': a.sha256,
      };

  Map<String, dynamic> _messageToJson(ChatMessage m) => <String, dynamic>{
    'id': m.id,
    'from_id': m.fromId,
    'to_id': m.toId,
    'from_alias': m.fromAlias,
    'from_display_name': m.fromDisplayName,
    'to_alias': m.toAlias,
    'text': m.text,
    'sent_at': m.sentAt,
    'delivered': m.delivered,
    'delivered_at': m.deliveredAt,
    'room_id': m.roomId,
    'reply_to_id': m.replyToId,
    'reply_to_from_id': m.replyToFromId,
    'reply_to_alias': m.replyToAlias,
    'reply_to_text': m.replyToText,
    'attachments': m.attachments.map(_attachmentToJson).toList(),
  };

  Map<String, dynamic> _taskToJson(TaskItem t) => <String, dynamic>{
    'id': t.id,
    'title': t.title,
    'description': t.description,
    'status': t.status,
    'priority': t.priority,
    'assignees': t.assignees,
    'responded': t.responded,
    'updates': t.updates
        .map(
          (u) => <String, dynamic>{
            'at': u.at,
            'by': u.by,
            'kind': u.kind,
            'text': u.text,
          },
        )
        .toList(),
    'room_id': t.roomId,
    'source_message_id': t.sourceMessageId,
    'latest_message_id': t.latestMessageId,
    'latest_update': t.latestUpdate,
    'created_at': t.createdAt,
    'updated_at': t.updatedAt,
    'due_at': t.dueAt,
  };

  Map<String, dynamic> _snapshotToJson() {
    final snap = _buildSnapshot();
    return <String, dynamic>{
      'peers': snap.peers.map(_peerToJson).toList(),
      'recent_messages': snap.recentMessages.map(_messageToJson).toList(),
      'rooms': snap.rooms.map((r) => r.toJson()).toList(),
      'tasks': snap.tasks.map(_taskToJson).toList(),
      'task_counts': snap.taskCounts,
      'auto_task_enabled': snap.autoTaskEnabled,
      'approvals': snap.approvals.map((a) => a.toJson()).toList(),
      'pending_approvals_count': snap.pendingApprovalsCount,
      if (snap.schedulesSummary != null)
        'schedules_summary': snap.schedulesSummary!.toJson(),
      if (snap.hubbot != null)
        'hubbot': <String, dynamic>{
          'id': snap.hubbot!.id,
          'name': snap.hubbot!.name,
          'display_name': snap.hubbot!.displayName,
          'kind': snap.hubbot!.kind,
          'is_builtin': snap.hubbot!.isBuiltin,
          'status': snap.hubbot!.status,
          'online': snap.hubbot!.online,
          'room_id': snap.hubbot!.roomId,
          'activity': snap.hubbot!.activity,
          'activity_detail': snap.hubbot!.activityDetail,
          'summary': snap.hubbot!.summary,
          'mode': snap.hubbot!.mode,
          'provider': snap.hubbot!.provider,
          'auth_type': snap.hubbot!.authType,
          'model': snap.hubbot!.model,
          'configured': snap.hubbot!.configured,
          'confirm_before_action': snap.hubbot!.confirmBeforeAction,
          'auto_welcome': snap.hubbot!.autoWelcome,
          'avatar_id': snap.hubbot!.avatarId,
          'avatar_color': snap.hubbot!.avatarColor,
          'proactive_watchdog': snap.hubbot!.proactiveWatchdog,
          'stall_threshold_minutes': snap.hubbot!.stallThresholdMinutes,
          'needs_you_count': snap.hubbot!.needsYouCount,
          'active_memories_count': snap.hubbot!.activeMemoriesCount,
          'running_missions_count': snap.hubbot!.runningMissionsCount,
          if (snap.hubbot!.lastMessage != null)
            'last_message': <String, dynamic>{
              'id': snap.hubbot!.lastMessage!.id,
              'from_id': snap.hubbot!.lastMessage!.fromId,
              'text': snap.hubbot!.lastMessage!.text,
              'created_at': snap.hubbot!.lastMessage!.createdAt,
            },
        },
    };
  }

  SseEvent _buildSnapshotEvent() =>
      SseEvent(event: 'snapshot', data: jsonEncode(_snapshotToJson()));

  SseEvent _buildMessageEvent(ChatMessage msg) =>
      SseEvent(event: 'message', data: jsonEncode(_messageToJson(msg)));

  void _emitEvent(SseEvent event) {
    if (_closed || _streamController.isClosed) return;
    _streamController.add(event);
  }

  void _emitSnapshot() => _emitEvent(_buildSnapshotEvent());

  PeerInfo _copyPeer(
    PeerInfo p, {
    String? alias,
    bool? aliasCustom,
    String? displayName,
    String? role,
    String? status,
    String? activity,
    String? activityDetail,
    String? activityUpdatedAt,
    String? summary,
    bool? muted,
    bool? notifyMuted,
    int? undeliveredCount,
    String? lastSeen,
    bool? updateAvailable,
    String? updateMode,
    String? remoteUpdateStatus,
    String? remoteUpdateDetail,
    bool updateVoice = false,
    String? voiceId,
    String? voiceLabel,
    String? voiceProvider,
    String? avatarCharacter,
    String? avatarShape,
    String? avatarColor,
  }) {
    final nextVoiceId = updateVoice ? _nonEmptyOrNull(voiceId) : p.voiceId;
    final nextVoiceLabel = updateVoice
        ? _nonEmptyOrNull(voiceLabel)
        : p.voiceLabel;
    final nextVoiceProvider = updateVoice
        ? _nonEmptyOrNull(voiceProvider)
        : p.voiceProvider;
    return PeerInfo(
      id: p.id,
      alias: alias ?? p.alias,
      aliasCustom: aliasCustom ?? p.aliasCustom,
      displayName: displayName ?? p.displayName,
      agentName: p.agentName,
      hostAlias: p.hostAlias,
      role: role ?? p.role,
      kind: p.kind,
      status: status ?? p.status,
      activity: activity ?? p.activity,
      activityDetail: activityDetail ?? p.activityDetail,
      activityUpdatedAt: activityUpdatedAt ?? p.activityUpdatedAt,
      summary: summary ?? p.summary,
      hostId: p.hostId,
      agentId: p.agentId,
      muted: muted ?? p.muted,
      notifyMuted: notifyMuted ?? p.notifyMuted,
      undeliveredCount: undeliveredCount ?? p.undeliveredCount,
      lastSeen: lastSeen ?? p.lastSeen,
      agentNames: p.agentNames,
      hostAgents: p.hostAgents,
      clientVersion: p.clientVersion,
      clientAdapter: p.clientAdapter,
      updateAvailable: updateAvailable ?? p.updateAvailable,
      updateMode: updateMode ?? p.updateMode,
      remoteUpdateStatus: remoteUpdateStatus ?? p.remoteUpdateStatus,
      remoteUpdateDetail: remoteUpdateDetail ?? p.remoteUpdateDetail,
      voiceId: nextVoiceId,
      voiceLabel: nextVoiceLabel,
      voiceProvider: nextVoiceProvider,
      effectiveVoiceId: nextVoiceId,
      effectiveVoiceLabel: nextVoiceLabel,
      effectiveVoiceProvider: nextVoiceProvider,
      avatarCharacter: avatarCharacter ?? p.avatarCharacter,
      avatarShape: avatarShape ?? p.avatarShape,
      avatarColor: avatarColor ?? p.avatarColor,
    );
  }

  TaskItem _copyTask(
    TaskItem t, {
    String? title,
    String? description,
    String? status,
    String? priority,
    List<String>? assignees,
    List<String>? responded,
    List<TaskUpdateEntry>? updates,
    String? roomId,
    int? sourceMessageId,
    int? latestMessageId,
    String? latestUpdate,
    String? updatedAt,
    String? dueAt,
  }) => TaskItem(
    id: t.id,
    title: title ?? t.title,
    description: description ?? t.description,
    status: status ?? t.status,
    priority: priority ?? t.priority,
    assignees: assignees ?? t.assignees,
    responded: responded ?? t.responded,
    updates: updates ?? t.updates,
    roomId: roomId ?? t.roomId,
    sourceMessageId: sourceMessageId ?? t.sourceMessageId,
    latestMessageId: latestMessageId ?? t.latestMessageId,
    latestUpdate: latestUpdate ?? t.latestUpdate,
    createdAt: t.createdAt,
    updatedAt: updatedAt ?? t.updatedAt,
    dueAt: dueAt ?? t.dueAt,
  );

  String? _nonEmptyOrNull(String? value) {
    if (value == null) return null;
    final trimmed = value.trim();
    return trimmed.isEmpty ? null : trimmed;
  }

  /// Health check summary matching the `/health` contract without network I/O.
  Future<Map<String, dynamic>> checkHealth() async => <String, dynamic>{
    'ok': true,
    'status': 'ok',
    'version': kAppVersion,
    'peers': _peers.length,
    'demo': true,
  };

  @override
  Future<ConnectionTestResult> testConnection() async => ConnectionTestResult(
    ok: true,
    message: _t(
      '데모 허브 연결 준비 완료 (피어 ${_peers.length}개)',
      'Demo Hub ready (${_peers.length} peers)',
    ),
    peerCount: _peers.length,
  );

  @override
  Future<HubSnapshot> fetchSnapshot() async => _buildSnapshot();

  @override
  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async {
    final boundedLimit = limit < 1 ? 1 : limit;
    final now = DateTime.now().toUtc();
    final requestedViewer = viewerId?.trim() ?? '';
    PeerInfo? humanPeer;
    for (final peer in _peers) {
      if (peer.isHuman) {
        humanPeer = peer;
        break;
      }
    }
    final viewer = requestedViewer.isNotEmpty
        ? requestedViewer
        : (humanPeer?.id ?? 'me');

    bool targetsViewer(String targetHumanId) {
      final target = targetHumanId.trim();
      return target.isEmpty || target == viewer;
    }

    String aliasFor(String peerId, [String fallback = '']) {
      final peer = _peerById(peerId);
      final alias =
          (peer?.displayName?.trim().isNotEmpty == true
                  ? peer!.displayName!.trim()
                  : peer?.alias?.trim() ?? '')
              .trim();
      if (alias.isNotEmpty) return alias;
      return fallback.trim().isNotEmpty ? fallback.trim() : peerId;
    }

    final pendingApprovals = _approvals
        .where((approval) => approval.isPending)
        .where((approval) => targetsViewer(approval.targetHumanId))
        .toList();
    final decideAll = <CeoInboxDecideItem>[
      for (final approval in pendingApprovals)
        CeoInboxDecideItem(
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
          ageMs: () {
            final created = DateTime.tryParse(approval.createdAt);
            if (created == null) return 0;
            return now.millisecondsSinceEpoch - created.millisecondsSinceEpoch;
          }(),
        ),
    ];

    final unblockAll = <CeoInboxUnblockItem>[];
    for (final task in _tasks) {
      final rawStatus = task.status.trim().toLowerCase();
      final status = recognizedTaskStatusForInbox(rawStatus);
      if (status == null || status == 'done') continue;
      final isReview = status == 'review';
      final dueRaw = task.dueAt?.trim() ?? '';
      final due = dueRaw.isEmpty ? null : DateTime.tryParse(dueRaw);
      final isOverdue =
          (rawStatus == 'queued' || rawStatus == 'in_progress') &&
          due != null &&
          due.isBefore(now);
      if (!isReview && !isOverdue) continue;
      final ownerId = task.assignees.isEmpty ? '' : task.assignees.first;
      unblockAll.add(
        CeoInboxUnblockItem(
          key: 'task:${task.id}',
          kind: 'task',
          id: task.id,
          title: task.title,
          ownerId: ownerId,
          ownerAlias: aliasFor(ownerId),
          roomId: task.roomId,
          reason: isReview ? 'review' : 'overdue',
          dueAt: task.dueAt,
          updatedAt: task.updatedAt,
        ),
      );
    }
    for (final schedule in _botSchedules) {
      final status = normalizeBotScheduleStatus(schedule.status);
      if (status == 'done') continue;
      final endRaw = schedule.endAt.trim().isNotEmpty
          ? schedule.endAt.trim()
          : schedule.scheduledAt.trim();
      final end = endRaw.isEmpty ? null : DateTime.tryParse(endRaw);
      final wakeupMaxReached = schedule.wakeupCount >= 3;
      final overdue = status == 'pending' && end != null && end.isBefore(now);
      if (!wakeupMaxReached && !overdue) continue;
      unblockAll.add(
        CeoInboxUnblockItem(
          key: 'schedule:${schedule.id}',
          kind: 'schedule',
          id: schedule.id,
          title: schedule.title,
          ownerId: schedule.botId,
          ownerAlias: aliasFor(schedule.botId, schedule.botName),
          roomId: schedule.roomId,
          reason: wakeupMaxReached ? 'wakeup_max_reached' : 'overdue',
          dueAt: endRaw.isEmpty ? null : endRaw,
          updatedAt: schedule.updatedAt,
        ),
      );
    }

    final approvalMessageIds = <int>{};
    for (final approval in _approvals) {
      final sourceMessageId = approval.sourceMessageId;
      final relayMessageId = approval.relayMessageId;
      if (sourceMessageId != null) approvalMessageIds.add(sourceMessageId);
      if (relayMessageId != null) approvalMessageIds.add(relayMessageId);
    }
    bool isApprovalMessage(ChatMessage message) {
      if (approvalMessageIds.contains(message.id)) return true;
      final text = message.text.trimLeft();
      return text.startsWith('[승인요청 #') ||
          text.startsWith('[Approval Request #');
    }

    bool isCleared(ChatMessage message) {
      final cleared = message.unansweredClearedAt;
      return cleared != null && cleared.trim().isNotEmpty;
    }

    final latestHumanMessageIdByRoom = <String, int>{};
    for (final message in _messages) {
      final roomId = message.roomId?.trim() ?? '';
      if (roomId.isEmpty) continue;
      if (message.fromId != viewer && message.fromId != 'dashboard') continue;
      final current = latestHumanMessageIdByRoom[roomId] ?? 0;
      if (message.id > current) {
        latestHumanMessageIdByRoom[roomId] = message.id;
      }
    }

    final grouped = <String, List<ChatMessage>>{};
    for (final message in _messages) {
      if (message.toId != viewer) continue;
      if (message.fromId == viewer || message.fromId == 'system') continue;
      final sender = _peerById(message.fromId);
      if (sender != null && sender.isHuman) continue;
      if (isApprovalMessage(message) || isCleared(message)) continue;
      final roomId = message.roomId?.trim().isNotEmpty == true
          ? message.roomId!.trim()
          : 'direct:${message.fromId}';
      final latestHumanId = latestHumanMessageIdByRoom[roomId] ?? 0;
      if (message.id <= latestHumanId) continue;
      final groupKey = '$roomId\n${message.fromId}';
      grouped.putIfAbsent(groupKey, () => <ChatMessage>[]).add(message);
    }

    final respondAll = <CeoInboxRespondItem>[];
    for (final entry in grouped.entries) {
      final messages = entry.value..sort((a, b) => a.id.compareTo(b.id));
      if (messages.isEmpty) continue;
      final first = messages.first;
      final last = messages.last;
      final roomId = first.roomId?.trim().isNotEmpty == true
          ? first.roomId!.trim()
          : '';
      respondAll.add(
        CeoInboxRespondItem(
          key: 'respond:${first.fromId}:${roomId.isEmpty ? 'direct' : roomId}',
          peerId: first.fromId,
          peerAlias: aliasFor(
            first.fromId,
            first.fromAlias ?? first.fromDisplayName ?? '',
          ),
          roomId: roomId,
          count: messages.length,
          oldestMessageId: first.id,
          oldestSentAt: first.sentAt,
          preview: last.text,
        ),
      );
    }
    respondAll.sort((a, b) {
      final aMs =
          DateTime.tryParse(a.oldestSentAt)?.millisecondsSinceEpoch ?? 0;
      final bMs =
          DateTime.tryParse(b.oldestSentAt)?.millisecondsSinceEpoch ?? 0;
      final cmp = aMs.compareTo(bMs);
      return cmp != 0 ? cmp : a.oldestMessageId.compareTo(b.oldestMessageId);
    });

    final activityAll = <CeoInboxActivityItem>[];
    for (final approval in _approvals) {
      if (approval.isPending) continue;
      final actorId = approval.decidedBy?.trim().isNotEmpty == true
          ? approval.decidedBy!.trim()
          : approval.requesterId;
      activityAll.add(
        CeoInboxActivityItem(
          key: 'activity:approval:${approval.id}',
          kind: 'approval',
          id: approval.id,
          title: approval.title,
          status: approval.status,
          actorId: actorId,
          actorAlias: aliasFor(actorId, approval.requesterAlias),
          roomId: approval.sourceRoomId.trim().isEmpty
              ? null
              : approval.sourceRoomId,
          at: approval.decidedAt ?? approval.createdAt,
        ),
      );
    }
    for (final task in _tasks) {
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
          actorAlias: aliasFor(ownerId),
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
    final respond = respondAll.take(boundedLimit).toList(growable: false);
    final activity = activityAll.take(boundedLimit).toList(growable: false);
    return CeoInboxSnapshot(
      ok: true,
      generatedAt: now.toIso8601String(),
      counts: CeoInboxCounts(
        decide: decideAll.length,
        unblock: unblockAll.length,
        respond: respondAll.length,
        activity: activityAll.length,
        totalAction: decideAll.length + unblockAll.length + respondAll.length,
      ),
      decide: List<CeoInboxDecideItem>.unmodifiable(decide),
      unblock: List<CeoInboxUnblockItem>.unmodifiable(unblock),
      respond: List<CeoInboxRespondItem>.unmodifiable(respond),
      activity: List<CeoInboxActivityItem>.unmodifiable(activity),
    );
  }

  @override
  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async {
    final normalized = status.trim().toLowerCase();
    if (normalized.isEmpty || normalized == 'all') {
      return List<HumanApproval>.unmodifiable(_approvals);
    }
    return List<HumanApproval>.unmodifiable(
      _approvals.where((a) {
        final current = a.status.trim().toLowerCase();
        if (normalized == 'pending') return a.isPending;
        return current == normalized;
      }),
    );
  }

  @override
  Future<HumanApproval> decideApproval(
    int approvalId, {
    required String decision,
    String? note,
    String? decidedBy,
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
    String? vaultAdminToken,
    bool secretCapable = false,
  }) async {
    final idx = _approvals.indexWhere((a) => a.id == approvalId);
    if (idx < 0) {
      throw HubApiException('approval_not_found', statusCode: 404);
    }
    final current = _approvals[idx];
    if (!current.isPending) {
      throw HubApiException('approval_already_decided', statusCode: 409);
    }
    final normalized = decision.trim().toLowerCase();
    final nextStatus = switch (normalized) {
      'approve' || 'approved' => 'approved',
      'reject' || 'rejected' => 'rejected',
      'revise' || 'revised' || 'revision_requested' => 'revised',
      _ => '',
    };
    if (nextStatus.isEmpty) {
      throw HubApiException('invalid_decision', statusCode: 400);
    }
    final trimmedNote = note?.trim() ?? '';
    if (nextStatus == 'revised' && trimmedNote.isEmpty) {
      throw HubApiException('revision_note_required', statusCode: 400);
    }
    final trimmedOption = selectedOption?.trim() ?? '';
    final trimmedOptions = selectedOptions
        ?.map((option) => option.trim())
        .where((option) => option.isNotEmpty)
        .toList() ??
        const <String>[];
    final trimmedOther = otherText?.trim() ?? '';
    final chosenLabel = trimmedOption.isNotEmpty
        ? trimmedOption
        : trimmedOptions.isNotEmpty
        ? trimmedOptions.join(', ')
        : trimmedOther;
    // Demo mirrors the broker: secret values submitted through a `type:"secret"`
    // field are never echoed back; they collapse into a vault reference.
    Map<String, dynamic>? sanitizedAnswers = answers;
    if (answers != null && current.hasSecretFields) {
      final next = Map<String, dynamic>.from(answers);
      for (final field in current.fields) {
        if (field.normalizedType != 'secret') continue;
        if (!next.containsKey(field.id)) continue;
        final entryName =
            (field.vaultName ?? '').trim().isNotEmpty
                ? field.vaultName!.trim()
                : (field.vaultKind ?? '').trim().isNotEmpty
                ? field.vaultKind!.trim()
                : field.id;
        final rawRef = next['vault_ref']?.toString().trim() ?? '';
        next['vault_ref'] = rawRef.isNotEmpty
            ? rawRef
            : 'vault://$entryName';
        next['stored'] = true;
        next.remove(field.id);
      }
      sanitizedAnswers = next;
    }
    final updated = current.copyWith(
      status: nextStatus,
      decisionNote: trimmedNote.isNotEmpty
          ? trimmedNote
          : (chosenLabel.isNotEmpty ? chosenLabel : null),
      selectedOption: chosenLabel.isNotEmpty ? chosenLabel : null,
      decidedBy: decidedBy?.trim().isNotEmpty == true
          ? decidedBy!.trim()
          : 'me',
      decidedAt: _nowIso(),
      answers: sanitizedAnswers,
    );
    _approvals[idx] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<VaultStatus> fetchVaultStatus() async {
    final activeLeases = _vaultLeases.where((lease) => lease.isActive).length;
    return VaultStatus(
      configured: _vaultConfigured,
      adminKeyConfigured: _vaultConfigured,
      masterKeyConfigured: _vaultConfigured,
      entryCount: _vaultEntries.length,
      botKeyCount: _vaultBotKeys.where((key) => !key.isRevoked).length,
      activeLeaseCount: activeLeases,
    );
  }

  @override
  Future<VaultAdminKeyStatus?> fetchVaultAdminKeyStatus() async {
    final source = _vaultConfigured ? _vaultAdminKeySource : 'none';
    final isEnv = source == 'env';
    final isDb = source == 'db';
    return VaultAdminKeyStatus(
      configured: _vaultConfigured && (isEnv || isDb),
      source: source,
      minLength: 16,
      maxLength: 512,
      canSetup: source == 'none',
      canChange: isDb,
      masterKeyState: 'ready',
      hubTokenReady: true,
      updatedAt: _vaultAdminKeyUpdatedAt,
      reason: isEnv ? 'env_locked' : null,
    );
  }

  @override
  Future<VaultUnlockSession> setupVaultAdminKey({
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    if (_vaultAdminKeySource == 'env') {
      throw HubApiException(
        'Vault admin key is managed by environment variable',
        statusCode: 409,
        errorCode: 'vault_admin_key_env_locked',
      );
    }
    if (_vaultConfigured && _vaultAdminKeySource == 'db') {
      throw HubApiException(
        'Vault admin key is already configured',
        statusCode: 409,
        errorCode: 'vault_admin_key_already_configured',
      );
    }
    final next = newAdminKey.trim();
    if (next.length < 16) {
      throw HubApiException(
        'Admin key must be at least 16 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_short',
      );
    }
    if (next.length > 512) {
      throw HubApiException(
        'Admin key must be at most 512 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_long',
      );
    }
    if (confirmAdminKey != null && confirmAdminKey.trim() != next) {
      throw HubApiException(
        'confirm_admin_key does not match new_admin_key',
        statusCode: 400,
        errorCode: 'admin_key_mismatch',
      );
    }
    _vaultConfigured = true;
    _vaultAdminKeySource = 'db';
    _demoDbAdminKey = next;
    _vaultAdminKeyUpdatedAt = DateTime.now().toUtc();
    final token = 'vad_demo_${DateTime.now().microsecondsSinceEpoch}';
    _activeVaultAdminToken = token;
    _vaultAuditLog(action: 'admin_key_setup', detail: 'source=db');
    return VaultUnlockSession(
      token: token,
      expiresAt: DateTime.now().toUtc().add(const Duration(minutes: 15)),
    );
  }

  @override
  Future<VaultUnlockSession> changeVaultAdminKey({
    required String currentAdminKey,
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    if (_vaultAdminKeySource == 'env') {
      throw HubApiException(
        'Vault admin key is managed by environment variable',
        statusCode: 409,
        errorCode: 'vault_admin_key_env_locked',
      );
    }
    if (!_vaultConfigured || _vaultAdminKeySource != 'db') {
      throw HubApiException(
        'Vault admin key is not configured',
        statusCode: 409,
        errorCode: 'vault_admin_key_not_configured',
      );
    }
    final current = currentAdminKey.trim();
    final matchesCurrent = _demoDbAdminKey == null
        ? current.length >= 4
        : current == _demoDbAdminKey;
    if (!matchesCurrent) {
      throw HubApiException(
        'Current admin key is invalid',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    final next = newAdminKey.trim();
    if (next.length < 16) {
      throw HubApiException(
        'Admin key must be at least 16 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_short',
      );
    }
    if (next.length > 512) {
      throw HubApiException(
        'Admin key must be at most 512 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_long',
      );
    }
    if (confirmAdminKey != null && confirmAdminKey.trim() != next) {
      throw HubApiException(
        'confirm_admin_key does not match new_admin_key',
        statusCode: 400,
        errorCode: 'admin_key_mismatch',
      );
    }
    if (next == current) {
      throw HubApiException(
        'New admin key must differ from current admin key',
        statusCode: 400,
        errorCode: 'same_as_current',
      );
    }
    _demoDbAdminKey = next;
    _vaultAdminKeyUpdatedAt = DateTime.now().toUtc();
    final token = 'vad_demo_${DateTime.now().microsecondsSinceEpoch}';
    _activeVaultAdminToken = token;
    _vaultAuditLog(action: 'admin_key_change', detail: 'source=db');
    return VaultUnlockSession(
      token: token,
      expiresAt: DateTime.now().toUtc().add(const Duration(minutes: 15)),
    );
  }

  @override
  Future<VaultUnlockSession> unlockVault(String adminKey) async {
    if (!_vaultConfigured) {
      throw HubApiException(
        '비밀값 보관함이 설정되지 않았습니다.',
        statusCode: 400,
      );
    }
    final trimmed = adminKey.trim();
    final valid = _demoDbAdminKey == null
        ? trimmed.length >= 4
        : trimmed == _demoDbAdminKey;
    if (!valid) {
      throw HubApiException(
        'invalid_vault_admin_key',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    final token = 'vad_demo_${DateTime.now().microsecondsSinceEpoch}';
    _activeVaultAdminToken = token;
    _vaultAuditLog(
      action: 'vault_unlocked',
      detail: 'Demo admin session opened',
    );
    return VaultUnlockSession(
      token: token,
      expiresAt: DateTime.now().toUtc().add(const Duration(minutes: 15)),
    );
  }

  @override
  Future<List<VaultEntry>> fetchVaultEntries({
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    return List<VaultEntry>.unmodifiable(_vaultEntries.values);
  }

  @override
  Future<VaultEntry> createVaultEntry({
    required String name,
    required String value,
    String label = '',
    String kind = '',
    String serviceHint = '',
    bool allowSubdomains = false,
    String injectHeader = '',
    String injectPrefix = '',
    String? username,
    List<String> allowedBots = const <String>[],
    bool allowProxy = false,
    bool allowLease = false,
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    final trimmedName = name.trim();
    if (trimmedName.isEmpty) {
      throw HubApiException('entry_name_required', statusCode: 400);
    }
    if (value.isEmpty) {
      throw HubApiException('entry_value_required', statusCode: 400);
    }
    if (_vaultEntries.containsKey(trimmedName)) {
      throw HubApiException('entry_already_exists', statusCode: 409);
    }
    final now = _nowIso();
    final trimmedLabel = label.trim();
    final trimmedKind = kind.trim();
    final entry = VaultEntry(
      id: '${_nextVaultEntrySeq++}',
      name: trimmedName,
      label: trimmedLabel.isEmpty ? trimmedName : trimmedLabel,
      kind: trimmedKind.isEmpty ? 'generic' : trimmedKind,
      serviceHint: serviceHint.trim(),
      allowSubdomains: allowSubdomains,
      injectHeader: injectHeader.trim().isEmpty
          ? 'Authorization'
          : injectHeader.trim(),
      injectPrefix: injectPrefix,
      username: username?.trim() ?? '',
      allowedBots: List<String>.unmodifiable(
        allowedBots.map((e) => e.trim()).where((e) => e.isNotEmpty),
      ),
      allowProxy: allowProxy,
      allowLease: allowLease,
      createdAt: now,
      updatedAt: now,
    );
    _vaultEntries[trimmedName] = entry;
    _vaultAuditLog(action: 'entry_created', entryName: trimmedName);
    return entry;
  }

  @override
  Future<VaultEntry> updateVaultEntry(
    String id, {
    String? value,
    String? label,
    String? kind,
    String? serviceHint,
    bool? allowSubdomains,
    String? injectHeader,
    String? injectPrefix,
    String? username,
    List<String>? allowedBots,
    bool? allowProxy,
    bool? allowLease,
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    String? key;
    for (final entry in _vaultEntries.entries) {
      if (entry.value.id == id) {
        key = entry.key;
        break;
      }
    }
    if (key == null) {
      throw HubApiException('entry_not_found', statusCode: 404);
    }
    final existing = _vaultEntries[key]!;
    final updated = VaultEntry(
      id: existing.id,
      name: existing.name,
      label: label?.trim() ?? existing.label,
      kind: kind?.trim() ?? existing.kind,
      serviceHint: serviceHint?.trim() ?? existing.serviceHint,
      allowSubdomains: allowSubdomains ?? existing.allowSubdomains,
      injectHeader: injectHeader?.trim() ?? existing.injectHeader,
      injectPrefix: injectPrefix ?? existing.injectPrefix,
      username: username?.trim() ?? existing.username,
      hint: existing.hint,
      allowedBots: allowedBots == null
          ? existing.allowedBots
          : List<String>.unmodifiable(
              allowedBots.map((e) => e.trim()).where((e) => e.isNotEmpty),
            ),
      allowProxy: allowProxy ?? existing.allowProxy,
      allowLease: allowLease ?? existing.allowLease,
      keyVersion: existing.keyVersion + 1,
      createdAt: existing.createdAt,
      updatedAt: _nowIso(),
      createdBy: existing.createdBy,
      sourceApprovalId: existing.sourceApprovalId,
    );
    _vaultEntries[key] = updated;
    _vaultAuditLog(
      action: value != null && value.isNotEmpty
          ? 'entry_rotated'
          : 'entry_updated',
      entryName: existing.name,
    );
    return updated;
  }

  @override
  Future<void> deleteVaultEntry(
    String id, {
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    String? key;
    for (final entry in _vaultEntries.entries) {
      if (entry.value.id == id) {
        key = entry.key;
        break;
      }
    }
    if (key == null) {
      throw HubApiException('entry_not_found', statusCode: 404);
    }
    final removed = _vaultEntries.remove(key);
    _vaultAuditLog(action: 'entry_deleted', entryName: removed?.name ?? '');
  }

  @override
  Future<List<VaultBotKey>> fetchVaultBotKeys({
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    return List<VaultBotKey>.unmodifiable(_vaultBotKeys);
  }

  @override
  Future<VaultBotKey> createVaultBotKey({
    String label = '',
    String botId = '',
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    final seq = _nextVaultBotKeySeq++;
    final now = _nowIso();
    final rawKey = 'vbt_demo_${seq.toString().padLeft(6, '0')}_secret';
    final stored = VaultBotKey(
      id: 'bk_$seq',
      botId: botId.trim(),
      label: label.trim().isEmpty ? 'Bot key $seq' : label.trim(),
      createdAt: now,
      lastUsedAt: '',
    );
    _vaultBotKeys.add(stored);
    _vaultAuditLog(
      action: 'bot_key_created',
      botId: stored.botId,
      detail: stored.label,
    );
    return VaultBotKey(
      id: stored.id,
      botId: stored.botId,
      label: stored.label,
      createdAt: stored.createdAt,
      lastUsedAt: stored.lastUsedAt,
      rawKey: rawKey,
    );
  }

  @override
  Future<void> revokeVaultBotKey(
    String keyId, {
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    final idx = _vaultBotKeys.indexWhere((key) => key.id == keyId);
    if (idx < 0) {
      throw HubApiException('bot_key_not_found', statusCode: 404);
    }
    final existing = _vaultBotKeys[idx];
    _vaultBotKeys[idx] = VaultBotKey(
      id: existing.id,
      botId: existing.botId,
      label: existing.label,
      createdAt: existing.createdAt,
      lastUsedAt: existing.lastUsedAt,
      revokedAt: _nowIso(),
    );
    _vaultAuditLog(
      action: 'bot_key_revoked',
      botId: existing.botId,
      detail: existing.label,
    );
  }

  @override
  Future<List<VaultLease>> fetchVaultLeases({
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    return List<VaultLease>.unmodifiable(_vaultLeases);
  }

  @override
  Future<void> revokeVaultLease(
    String leaseId, {
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    final idx = _vaultLeases.indexWhere((lease) => lease.id == leaseId);
    if (idx < 0) {
      throw HubApiException('lease_not_found', statusCode: 404);
    }
    final existing = _vaultLeases[idx];
    if (existing.isRevoked) return;
    _vaultLeases[idx] = VaultLease(
      id: existing.id,
      entryName: existing.entryName,
      botId: existing.botId,
      ttlSeconds: existing.ttlSeconds,
      reason: existing.reason,
      status: 'revoked',
      createdAt: existing.createdAt,
      expiresAt: existing.expiresAt,
      revokedAt: _nowIso(),
    );
    _vaultAuditLog(
      action: 'lease_revoked',
      entryName: existing.entryName,
      botId: existing.botId,
    );
  }

  @override
  Future<List<VaultAuditEntry>> fetchVaultAudit({
    int? limit,
    String? vaultAdminToken,
  }) async {
    _requireDemoVaultToken(vaultAdminToken);
    final items = _vaultAudit.isEmpty
        ? const <VaultAuditEntry>[]
        : _vaultAudit.length > (limit ?? 100)
        ? _vaultAudit.sublist(0, limit ?? 100)
        : _vaultAudit;
    return List<VaultAuditEntry>.unmodifiable(items);
  }

  @override
  Future<LinkSafetyResult> checkLinkSafety(String url, {String? label}) async {
    final local = assessLinkSafetyLocally(url, linkLabel: label);
    return LinkSafetyResult(
      url: local.url,
      finalUrl: local.finalUrl,
      host: local.host,
      finalHost: local.finalHost,
      scheme: local.scheme,
      risk: local.risk,
      reasons: local.reasons,
      redirectCount: local.redirectCount,
      httpStatus: local.httpStatus,
      contentType: local.contentType,
      probeStatus: 'demo_local',
    );
  }

  @override
  Future<VersionInfo> fetchVersionInfo({
    String appVersion = kAppVersion,
    bool refresh = false,
  }) async => VersionInfo(
    serverVersion: kAppVersion,
    appVersion: appVersion,
    repo: 'insightflo/peers-bridge',
    checkedAt: _nowIso(),
    serverUpdateAvailable: false,
    appUpdateAvailable: false,
    versionMismatch: false,
    updateAvailable: false,
    deployMode: 'demo',
    selfUpdateEnabled: false,
  );

  /// Demo mode never queries GitHub Releases over the network.
  Future<VersionInfo?> fetchLatestRelease() async => null;

  @override
  Future<ServerUpdateResult> triggerServerUpdate() async => ServerUpdateResult(
    ok: false,
    status: 'demo',
    error: 'demo_mode',
    message: _t(
      '데모 모드에서는 서버 자가 업데이트를 실행할 수 없습니다.',
      'Server self-update is not available in Demo Mode.',
    ),
  );

  @override
  Future<PeerUpdateResult> triggerPeerUpdate(String peerId) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) {
      return PeerUpdateResult(
        ok: false,
        status: 'failed',
        detail: _t('피어를 찾을 수 없습니다.', 'Peer not found.'),
        targetId: peerId,
      );
    }
    final peer = _peers[idx];
    final mode = peer.updateMode;
    final isBotChat = mode == 'bot_chat';
    final detail = isBotChat
        ? _t(
            '봇에게 업데이트 요청을 보냈습니다. 데모에서는 바로 최신 상태로 표시됩니다.',
            'Update request sent to the bot. Demo Mode marks it up to date immediately.',
          )
        : _t(
            '자동 업데이트가 완료되었습니다. 데모에서는 바로 최신 상태로 표시됩니다.',
            'Automatic update completed. Demo Mode marks it up to date immediately.',
          );
    const status = 'updated';
    _peers[idx] = _copyPeer(
      peer,
      updateAvailable: false,
      updateMode: mode,
      remoteUpdateStatus: status,
      remoteUpdateDetail: detail,
    );
    _emitSnapshot();
    return PeerUpdateResult(
      ok: true,
      mode: mode,
      status: status,
      detail: detail,
      targetId: peerId,
      roomId: isBotChat ? 'direct:$peerId' : null,
    );
  }

  String _effectiveRoomId(ChatMessage m) {
    final rid = m.roomId?.trim() ?? '';
    if (rid.isNotEmpty) return rid;
    if (m.fromId == 'me' || m.fromId == 'dashboard') {
      return 'direct:${m.toId}';
    }
    if (m.toId == 'me' || m.toId == 'dashboard') {
      return 'direct:${m.fromId}';
    }
    final pair = [m.fromId, m.toId]..sort();
    return 'peer:${pair[0]}:${pair[1]}';
  }

  @override
  Future<MessagePage> fetchRoomMessages(
    String roomId, {
    int limit = 50,
    int? beforeId,
  }) async {
    final normalized = roomId.trim();
    var filtered = _messages.where((m) {
      if (normalized == 'history') return true;
      return _effectiveRoomId(m) == normalized;
    }).toList()..sort((a, b) => a.id.compareTo(b.id));

    if (beforeId != null) {
      filtered = filtered.where((m) => m.id < beforeId).toList();
    }

    final safeLimit = limit <= 0 ? 50 : limit;
    final hasMore = filtered.length > safeLimit;
    final page = hasMore
        ? filtered.sublist(filtered.length - safeLimit)
        : filtered;
    final nextBeforeId = hasMore && page.isNotEmpty ? page.first.id : null;

    return MessagePage(
      messages: List<ChatMessage>.unmodifiable(page),
      hasMore: hasMore,
      nextBeforeId: nextBeforeId,
    );
  }

  @override
  Future<MessageAttachment> uploadAttachment({
    required List<int> bytes,
    required String filename,
    String? fromId,
  }) async {
    final cleanName = filename.trim().isEmpty
        ? 'attachment.bin'
        : filename.trim();
    final id = 'demo_att_${_nextAttachmentSeq++}';
    final attachment = MessageAttachment(
      id: id,
      name: cleanName,
      size: bytes.length,
      mime: _detectMimeType(cleanName),
      sha256: 'demo-sha256-$id',
    );
    _attachmentsById[id] = attachment;
    return attachment;
  }

  @override
  Future<void> sendMessage({
    String? fromId,
    String? toId,
    List<String>? toIds,
    required String text,
    String? roomId,
    int? replyToId,
    bool createTask = false,
    List<String>? attachments,
  }) async {
    final senderId = (fromId != null && fromId.trim().isNotEmpty)
        ? fromId.trim()
        : 'me';
    final sender = _peerById(senderId);

    final targets = <String>[];
    if (toIds != null && toIds.isNotEmpty) {
      for (final id in toIds) {
        final trimmed = id.trim();
        if (trimmed.isNotEmpty && !targets.contains(trimmed)) {
          targets.add(trimmed);
        }
      }
    } else if (toId != null && toId.trim().isNotEmpty) {
      targets.add(toId.trim());
    } else if (roomId != null && roomId.startsWith('direct:')) {
      targets.add(roomId.substring(7));
    } else if (roomId == 'all') {
      targets.addAll(
        _peers.where((p) => !p.isHuman && p.isOnline).map((p) => p.id),
      );
    } else if (roomId != null) {
      for (final room in _rooms) {
        if (room.id == roomId) {
          targets.addAll(room.members);
          break;
        }
      }
    }

    if (targets.isEmpty) {
      targets.add('scout');
    }

    final resolvedRoomId = (roomId != null && roomId.trim().isNotEmpty)
        ? roomId.trim()
        : (targets.length == 1 ? 'direct:${targets.first}' : 'all');

    final resolvedAttachments = <MessageAttachment>[];
    if (attachments != null) {
      for (final attId in attachments) {
        final existing = _attachmentsById[attId];
        if (existing != null) {
          resolvedAttachments.add(existing);
        } else if (attId.trim().isNotEmpty) {
          resolvedAttachments.add(
            MessageAttachment(
              id: attId.trim(),
              name: attId.trim(),
              size: 0,
              mime: 'application/octet-stream',
            ),
          );
        }
      }
    }

    final replyTarget = replyToId != null ? _messageById(replyToId) : null;
    final sentAt = _nowIso();
    var hadOfflineTarget = false;
    var hubBotTarget = false;
    final onlineBotTargets = <PeerInfo>[];

    for (final targetId in targets) {
      final isHubBot = targetId == 'hubbot';
      if (isHubBot) hubBotTarget = true;
      final targetPeer = _peerById(targetId);
      final isOnline = targetPeer?.isOnline ?? (isHubBot && _hubBotInfo.online);
      if (!isOnline) {
        hadOfflineTarget = true;
      } else if (targetPeer != null &&
          !targetPeer.isHuman &&
          !targetPeer.muted) {
        onlineBotTargets.add(targetPeer);
      }

      final msg = ChatMessage(
        id: _nextMessageId++,
        fromId: senderId,
        toId: targetId,
        fromAlias: sender?.alias ?? senderId,
        fromDisplayName: sender?.displayName ?? sender?.alias ?? senderId,
        toAlias: targetPeer?.alias ?? (isHubBot ? _hubBotInfo.label : targetId),
        text: text,
        sentAt: sentAt,
        delivered: isOnline,
        deliveredAt: isOnline ? sentAt : null,
        roomId: resolvedRoomId,
        replyToId: replyToId,
        replyToFromId: replyTarget?.fromId,
        replyToAlias: replyTarget?.senderLabel,
        replyToText: replyTarget?.text,
        attachments: List<MessageAttachment>.unmodifiable(resolvedAttachments),
      );
      _messages.add(msg);
      _emitEvent(_buildMessageEvent(msg));
    }

    if (createTask) {
      final summaryTitle = text.trim().isEmpty
          ? _t('첨부파일 확인 요청', 'Attachment review request')
          : (text.trim().length > 48
                ? '${text.trim().substring(0, 48)}…'
                : text.trim());
      final createdAt = _nowIso();
      _tasks.insert(
        0,
        TaskItem(
          id: _nextTaskId++,
          title: summaryTitle,
          description: text.trim(),
          status: onlineBotTargets.isNotEmpty ? 'in_progress' : 'queued',
          priority: 'normal',
          assignees: List<String>.unmodifiable(targets),
          roomId: resolvedRoomId,
          latestUpdate: _t('채팅에서 업무로 등록됨', 'Created from chat message'),
          createdAt: createdAt,
          updatedAt: createdAt,
          updates: [
            TaskUpdateEntry(
              at: createdAt,
              by: sender?.label ?? senderId,
              kind: 'created',
              text: _t('채팅 메시지로 업무 등록', 'Created task from chat'),
            ),
          ],
        ),
      );
      _emitSnapshot();
    } else if (hadOfflineTarget) {
      _emitSnapshot();
    }

    // Schedule simulated replies from online demo bots when the human operator
    // sends a message.
    if (senderId == 'me' || senderId == 'dashboard') {
      if (hubBotTarget && _hubBotInfo.online) {
        _scheduleHubBotReply(
          roomId: resolvedRoomId.isNotEmpty ? resolvedRoomId : 'direct:hubbot',
          userText: text,
          delay: replyDelay == Duration.zero ? Duration.zero : replyDelay,
        );
      }
      for (var i = 0; i < onlineBotTargets.length; i++) {
        final bot = onlineBotTargets[i];
        final stagger = replyDelay == Duration.zero
            ? Duration.zero
            : replyDelay + Duration(milliseconds: i * 180);
        _scheduleBotReply(
          bot: bot,
          roomId: resolvedRoomId,
          userText: text,
          attachmentCount: resolvedAttachments.length,
          delay: stagger,
        );
      }
    }
  }

  void _scheduleHubBotReply({
    required String roomId,
    required String userText,
    required Duration delay,
  }) {
    if (_closed) return;
    late final Timer timer;
    timer = Timer(delay, () {
      _pendingTimers.remove(timer);
      if (_closed) return;
      final sentAt = _nowIso();
      final reply = ChatMessage(
        id: _nextMessageId++,
        fromId: 'hubbot',
        toId: 'me',
        fromAlias: 'hubbot',
        fromDisplayName: _hubBotInfo.label,
        toAlias: _peerById('me')?.alias ?? 'Operator',
        text: _composeHubBotReply(userText),
        sentAt: sentAt,
        delivered: true,
        deliveredAt: sentAt,
        roomId: roomId,
      );
      _messages.add(reply);
      _hubBotInfo = HubBotInfo(
        id: _hubBotInfo.id,
        name: _hubBotInfo.name,
        displayName: _hubBotInfo.displayName,
        kind: _hubBotInfo.kind,
        isBuiltin: _hubBotInfo.isBuiltin,
        status: _hubBotInfo.status,
        online: _hubBotInfo.online,
        roomId: _hubBotInfo.roomId,
        activity: 'idle',
        activityDetail: '',
        summary: _hubBotInfo.summary,
        mode: _hubBotInfo.mode,
        provider: _hubBotInfo.provider,
        authType: _hubBotInfo.authType,
        model: _hubBotInfo.model,
        configured: _hubBotInfo.configured,
        confirmBeforeAction: _hubBotInfo.confirmBeforeAction,
        autoWelcome: _hubBotInfo.autoWelcome,
        avatarId: _hubBotInfo.avatarId,
        avatarColor: _hubBotInfo.avatarColor,
        pendingAction: _hubBotInfo.pendingAction,
        lastMessage: HubBotLastMessage(
          id: reply.id,
          fromId: 'hubbot',
          text: reply.text,
          createdAt: sentAt,
        ),
        enabledSkills: _hubBotInfo.enabledSkills,
        lastDreamAt: _hubBotInfo.lastDreamAt,
        pendingEvolutionsCount: _hubBotInfo.pendingEvolutionsCount,
      );
      _emitEvent(_buildMessageEvent(reply));
      _emitSnapshot();
    });
    _pendingTimers.add(timer);
  }

  String _composeHubBotReply(String userText) {
    final trimmed = userText.trim();
    final lower = trimmed.toLowerCase();
    if (trimmed.contains('설정') ||
        lower.contains('setup') ||
        lower.contains('config')) {
      return _t(
        '⚙️ **허브봇 AI 두뇌 설정**\n'
            '• 구독 인증: ChatGPT / Claude / Grok 구독 토큰 연결\n'
            '• API 키: OpenAI · Anthropic · Gemini · OpenRouter · Ollama\n'
            '• 운영 옵션: 실행 전 확인, 첫 진입 자동 환영\n'
            '채팅 상단의 ⚙️ 아이콘을 눌러 바로 설정할 수 있어요.\n\n'
            '[선택지]\n'
            '- 구독 인증 안내\n'
            '- API 키 설정 안내',
        '⚙️ **HubBot AI Brain Settings**\n'
            '• Subscription auth: ChatGPT / Claude / Grok\n'
            '• API keys: OpenAI · Anthropic · Gemini · OpenRouter · Ollama\n'
            '• Options: confirm before actions, auto welcome\n'
            'Tap the ⚙️ icon in the chat header to configure.\n\n'
            '[choices]\n'
            '- Subscription auth guide\n'
            '- API key setup guide',
      );
    }
    if (trimmed.contains('구독') || lower.contains('subscription')) {
      return _t(
        '🔐 구독 인증은 ChatGPT·Claude·Grok 구독을 그대로 연결합니다. '
            '설정 > 구독 인증에서 시작하고, 표시되는 주소와 코드를 브라우저에 입력해 주세요.\n\n'
            '[선택지]\n- API 키 설정 안내\n- 운영 옵션 안내',
        '🔐 Subscription auth reuses your ChatGPT/Claude/Grok plan. '
            'Open Settings > Subscription, then enter the shown URL and code in your browser.\n\n'
            '[choices]\n- API key setup guide\n- Operating options guide',
      );
    }
    if (trimmed.contains('API') || trimmed.contains('api')) {
      return _t(
        '🔑 API 키 방식은 OpenAI·Anthropic·Gemini·OpenRouter·Ollama를 지원합니다. '
            '설정 > API 키에서 Base URL과 모델을 확인하고 키를 저장해 주세요.\n\n'
            '[선택지]\n- 연결 테스트\n- 운영 옵션 안내',
        '🔑 API-key mode supports OpenAI, Anthropic, Gemini, OpenRouter and Ollama. '
            'In Settings > API Key, confirm the base URL/model and save your key.\n\n'
            '[choices]\n- Connection test\n- Operating options guide',
      );
    }
    return _t(
      '안녕하세요! 허브봇입니다. 봇 연결, 업무 보드, 메시지, AI 두뇌 설정을 도와드릴게요.\n\n'
          '[선택지]\n- 봇 연결 안내\n- 프로젝트 상태 요약\n- 허브봇 설정',
      'Hi, I am HubBot. I can help with bots, the task board, messages, and AI brain settings.\n\n'
          '[choices]\n- Connect a bot\n- Project status summary\n- HubBot settings',
    );
  }

  @override
  Future<HubBotConfig> fetchHubBotConfig() async => _hubBotConfig;

  @override
  Future<HubBotProviderModelsResponse> fetchHubBotProviderModels(
    String provider, {
    String? slot,
    bool refresh = false,
  }) async {
    final normalized = provider.trim();
    final spec = hubBotFallbackProvider(normalized);
    final defaultModel = spec?.defaultModel.trim() ?? '';
    return HubBotProviderModelsResponse.catalog(
      provider: normalized,
      models: defaultModel.isEmpty
          ? const <HubBotProviderModelOption>[]
          : <HubBotProviderModelOption>[
              HubBotProviderModelOption(id: defaultModel, label: defaultModel),
            ],
    );
  }

  @override
  Future<HubBotConfig> saveHubBotProviderCredential(
    String provider, {
    String? apiKey,
    String? baseUrl,
  }) async {
    return _hubBotConfig;
  }

  @override
  Future<HubBotConfig> deleteHubBotProviderCredential(String provider) async {
    return _hubBotConfig;
  }

  @override
  Future<HubBotConfig> saveHubBotConfig(Map<String, dynamic> body) async {
    final mode = (body['mode'] ?? _hubBotConfig.mode).toString().trim().isEmpty
        ? _hubBotConfig.mode
        : body['mode'].toString();
    final provider = (body['provider'] ?? _hubBotConfig.provider).toString();
    final configured = provider.trim().isNotEmpty || body['configured'] == true;
    final userTimezone = (body['user_timezone'] ?? _hubBotConfig.userTimezone)
        .toString()
        .trim();
    _hubBotConfig = HubBotConfig(
      configured: configured,
      mode: mode,
      provider: provider,
      authType: (body['auth_type'] ?? _hubBotConfig.authType).toString(),
      model: (body['model'] ?? _hubBotConfig.model).toString(),
      baseUrl: (body['base_url'] ?? _hubBotConfig.baseUrl).toString(),
      apiKeySet:
          body['api_key']?.toString().trim().isNotEmpty == true ||
          _hubBotConfig.apiKeySet,
      apiKeyHint: _apiKeyHintFor(body['api_key']),
      confirmBeforeAction: body['confirm_before_action'] == null
          ? _hubBotConfig.confirmBeforeAction
          : body['confirm_before_action'] == true,
      autoWelcome: body['auto_welcome'] == null
          ? _hubBotConfig.autoWelcome
          : body['auto_welcome'] == true,
      proactiveWatchdog: body['proactive_watchdog'] == null
          ? _hubBotConfig.proactiveWatchdog
          : body['proactive_watchdog'] == true,
      stallThresholdMinutes:
          (body['stall_threshold_minutes'] as num?)?.toInt() ??
          _hubBotConfig.stallThresholdMinutes,
      systemPrompt: (body['system_prompt'] ?? _hubBotConfig.systemPrompt)
          .toString(),
      defaultGuidelines: _hubBotConfig.defaultGuidelines,
      defaultSystemPrompt: _hubBotConfig.defaultSystemPrompt,
      providers: _hubBotConfig.providers,
      cliStatus: _hubBotConfig.cliStatus,
      authFlow: _hubBotFlow,
      decisionMode: _decisionModeFromBody(body),
      decisionEnabled: _decisionModeFromBody(body) != 'off',
      decisionProvider:
          (body['decision_provider'] ?? _hubBotConfig.decisionProvider)
              .toString()
              .trim(),
      decisionModel: (body['decision_model'] ?? _hubBotConfig.decisionModel)
          .toString()
          .trim(),
      decisionBaseUrl:
          (body['decision_base_url'] ?? _hubBotConfig.decisionBaseUrl)
              .toString()
              .trim(),
      hasDecisionApiKey:
          body['decision_api_key']?.toString().trim().isNotEmpty == true ||
          _hubBotConfig.hasDecisionApiKey,
      decisionApiKeyHint: _decisionApiKeyHintFor(body['decision_api_key']),
      decisionConfidenceThreshold:
          (body['decision_confidence_threshold'] as num?)?.toDouble() ??
          _hubBotConfig.decisionConfidenceThreshold,
      decisionProviders: _hubBotConfig.decisionProviders,
      decisionStats: _hubBotDecisionStats,
      userTimezone: userTimezone,
      resolvedTimezone: userTimezone.isNotEmpty ? userTimezone : 'UTC',
      updatedAt: _nowIso(),
    );
    _hubBotInfo = HubBotInfo(
      id: _hubBotInfo.id,
      name: _hubBotInfo.name,
      displayName: _hubBotInfo.displayName,
      kind: _hubBotInfo.kind,
      isBuiltin: _hubBotInfo.isBuiltin,
      status: _hubBotInfo.status,
      online: _hubBotInfo.online,
      roomId: _hubBotInfo.roomId,
      activity: _hubBotInfo.activity,
      activityDetail: _hubBotInfo.activityDetail,
      summary: _hubBotInfo.summary,
      mode: _hubBotConfig.mode,
      provider: _hubBotConfig.provider,
      authType: _hubBotConfig.authType,
      model: _hubBotConfig.model,
      configured: _hubBotConfig.configured,
      confirmBeforeAction: _hubBotConfig.confirmBeforeAction,
      autoWelcome: _hubBotConfig.autoWelcome,
      avatarId: _hubBotInfo.avatarId,
      avatarColor: _hubBotInfo.avatarColor,
      pendingAction: _hubBotInfo.pendingAction,
      lastMessage: _hubBotInfo.lastMessage,
      proactiveWatchdog: _hubBotConfig.proactiveWatchdog,
      stallThresholdMinutes: _hubBotConfig.stallThresholdMinutes,
      needsYouCount: _hubBotInfo.needsYouCount,
      activeMemoriesCount: _hubBotMemories.length,
      runningMissionsCount: _hubBotMissions.where((m) => m.isRunning).length,
      enabledSkills: _hubBotInfo.enabledSkills,
      lastDreamAt: _hubBotInfo.lastDreamAt,
      pendingEvolutionsCount: _hubBotEvolutions
          .where((e) => e.isProposed)
          .length,
    );
    _emitSnapshot();
    return _hubBotConfig;
  }

  String _apiKeyHintFor(dynamic rawKey) {
    final key = rawKey?.toString().trim() ?? '';
    if (key.isEmpty) return _hubBotConfig.apiKeyHint;
    final tail = key.length <= 4 ? key : key.substring(key.length - 4);
    return '••••$tail';
  }

  String _decisionApiKeyHintFor(dynamic rawKey) {
    final key = rawKey?.toString().trim() ?? '';
    if (key.isEmpty) return _hubBotConfig.decisionApiKeyHint;
    final tail = key.length <= 4 ? key : key.substring(key.length - 4);
    return '••••$tail';
  }

  /// Resolves the 3-stage decision mode from a `PUT /hubbot/config` body,
  /// honouring the legacy `decision_enabled` boolean alias.
  String _decisionModeFromBody(Map<String, dynamic> body) {
    final raw = body['decision_mode']?.toString().trim().toLowerCase();
    if (raw == 'off' || raw == 'shadow' || raw == 'on') return raw!;
    final enabled = body['decision_enabled'];
    if (enabled is bool) return enabled ? 'on' : 'off';
    return _hubBotConfig.decisionMode;
  }

  @override
  Future<HubBotConfig> resetHubBotConfig() async {
    _hubBotConfig = HubBotConfig(
      mode: 'builtin_stage1',
      providers: _hubBotConfig.providers,
      cliStatus: _hubBotConfig.cliStatus,
      decisionProviders: _hubBotConfig.decisionProviders,
    );
    _hubBotDecisionStats = const HubBotDecisionStats.empty();
    _hubBotInfo = HubBotInfo(
      displayName: _hubBotInfo.label,
      summary: _hubBotInfo.summary,
      mode: 'builtin_stage1',
      avatarId: _hubBotInfo.avatarId,
      lastMessage: _hubBotInfo.lastMessage,
      needsYouCount: _hubBotInfo.needsYouCount,
      activeMemoriesCount: _hubBotMemories.length,
      runningMissionsCount: _hubBotMissions.where((m) => m.isRunning).length,
    );
    _hubBotFlow = null;
    _emitSnapshot();
    return _hubBotConfig;
  }

  @override
  Future<HubBotTestResult> testHubBotConnection({
    Map<String, dynamic>? override,
  }) async => HubBotTestResult(
    ok: _hubBotConfig.configured || _hubBotInfo.configured,
    message: _hubBotConfig.configured
        ? _t('연결 테스트 성공', 'Connection test passed')
        : _t(
            '기본 모드에서는 연결 테스트가 필요 없습니다.',
            'Built-in mode needs no connection test.',
          ),
    provider: _hubBotConfig.provider,
    model: _hubBotConfig.model,
    latencyMs: 42,
  );

  @override
  Future<HubBotDecisionTestResult> testHubBotDecision({
    Map<String, dynamic>? override,
  }) async {
    final provider =
        (override?['decision_provider'] ?? _hubBotConfig.decisionProvider)
            .toString()
            .trim();
    final spec = _hubBotConfig.decisionProviders.firstWhere(
      (p) => p.id == provider,
      orElse: () => const HubBotDecisionProviderInfo(id: 'none'),
    );
    final rawModel =
        override?['decision_model'] ??
        (spec.defaultModel.isNotEmpty
            ? spec.defaultModel
            : _hubBotConfig.decisionModel);
    final model = rawModel.toString().trim();
    const latencyMs = 38;
    _hubBotDecisionStats = HubBotDecisionStats(
      totalCalls: _hubBotDecisionStats.totalCalls + 1,
      fastPathHits: _hubBotDecisionStats.fastPathHits + 1,
      compressedLlmHits: _hubBotDecisionStats.compressedLlmHits,
      shadowCalls:
          _hubBotDecisionStats.shadowCalls +
          (_hubBotConfig.decisionMode == 'shadow' ? 1 : 0),
      localSkips: _hubBotDecisionStats.localSkips,
      abstains: _hubBotDecisionStats.abstains,
      fallbacks: _hubBotDecisionStats.fallbacks,
      avgLatencyMs: latencyMs,
      estimatedTokensSaved: _hubBotDecisionStats.estimatedTokensSaved + 940,
    );
    _hubBotConfig = _hubBotConfig.copyWithDecision(
      decisionStats: _hubBotDecisionStats,
      updatedAt: _nowIso(),
    );
    _emitSnapshot();
    return HubBotDecisionTestResult(
      ok: true,
      provider: provider.isEmpty ? 'none' : provider,
      model: model,
      intent: 'find_status',
      localProb: 0.92,
      confidence: 0.88,
      verdict: 'fast_path',
      latencyMs: latencyMs,
      message: _t('디시전 테스트 성공', 'Decision test passed'),
    );
  }

  @override
  Future<HubBotLocalDecisionStatus> fetchHubBotLocalDecisionStatus({
    String provider = 'local-ollama',
  }) async {
    final target = provider.trim().isEmpty ? 'local-ollama' : provider.trim();
    final models = fallbackHubBotLocalDecisionModels(target);
    return HubBotLocalDecisionStatus(
      available: true,
      provider: target,
      runtimeInstalled: true,
      runtimeRunning: true,
      installedModels: <String>[models.first.id],
      recommendedModels: models,
    );
  }

  @override
  Future<HubBotLocalDecisionStatus> installHubBotLocalDecisionModel(
    String model, {
    required bool confirmed,
    String provider = 'local-ollama',
  }) async {
    final target = provider.trim().isEmpty ? 'local-ollama' : provider.trim();
    final clean = model.trim();
    final allowlist = fallbackHubBotLocalDecisionModels(target);
    final allowed = allowlist.any((m) => m.id == clean);
    final installed = <String>[allowlist.first.id];
    if (!confirmed || !allowed) {
      return HubBotLocalDecisionStatus(
        available: true,
        provider: target,
        runtimeInstalled: true,
        runtimeRunning: true,
        installedModels: installed,
        recommendedModels: allowlist,
        activeInstallStatus: confirmed ? 'error' : 'cancelled',
        activeInstallModel: clean,
        activeInstallMessage: confirmed
            ? _t('지원하지 않는 로컬 모델입니다.', 'Unsupported local model.')
            : _t('사용자 승인이 필요합니다.', 'User approval is required.'),
      );
    }
    return HubBotLocalDecisionStatus(
      available: true,
      provider: target,
      runtimeInstalled: true,
      runtimeRunning: true,
      installedModels: <String>[...installed, clean],
      recommendedModels: [
        for (final m in allowlist)
          HubBotLocalDecisionModel(
            id: m.id,
            label: m.label,
            sizeHint: m.sizeHint,
            installed: true,
          ),
      ],
      activeInstallStatus: 'succeeded',
      activeInstallModel: clean,
      activeInstallMessage: _t('설치를 완료했습니다.', 'Install finished.'),
    );
  }

  @override
  Future<HubBotAuthFlow> startHubBotAuth(String provider) async {
    final pasteCode = provider == 'claude-sub';
    _hubBotFlow = HubBotAuthFlow(
      flowId: 'demo-flow-${provider.trim()}',
      provider: provider.trim(),
      status: pasteCode ? 'awaiting_code' : 'pending',
      method: pasteCode ? 'paste_code' : 'device_code',
      verificationUrl: pasteCode
          ? 'https://claude.ai/login'
          : 'https://chatgpt.com/auth/device',
      userCode: pasteCode ? '' : 'HUB-4242',
      expiresAt: _isoOffset(const Duration(minutes: 10)),
    );
    return _hubBotFlow!;
  }

  @override
  Future<HubBotAuthFlow> fetchHubBotAuthStatus({String? flowId}) async {
    final flow =
        _hubBotFlow ??
        HubBotAuthFlow(
          flowId: flowId ?? '',
          provider: 'chatgpt-sub',
          status: 'pending',
          method: 'device_code',
        );
    return flow;
  }

  @override
  Future<HubBotAuthFlow> submitHubBotAuthCode(
    String flowId,
    String code,
  ) async {
    final ok = code.trim().isNotEmpty;
    _hubBotFlow = HubBotAuthFlow(
      flowId: flowId,
      provider: _hubBotFlow?.provider ?? 'claude-sub',
      status: ok ? 'authorized' : 'error',
      method: 'paste_code',
      error: ok ? '' : '코드를 입력해 주세요.',
    );
    return _hubBotFlow!;
  }

  @override
  Future<HubBotAuthFlow> cancelHubBotAuth(String flowId) async {
    _hubBotFlow = HubBotAuthFlow(
      flowId: flowId,
      provider: _hubBotFlow?.provider ?? '',
      status: 'cancelled',
    );
    return _hubBotFlow!;
  }

  @override
  Future<HubBotAuthFlow> signOutHubBotAuth(String provider) async {
    _hubBotFlow = null;
    return HubBotAuthFlow(provider: provider, status: 'signed_out');
  }

  @override
  Future<Map<String, dynamic>> triggerHubBotWelcome() async {
    final already = _messages.any((m) => m.roomId == 'direct:hubbot');
    if (already) return {'ok': true, 'seeded': false};
    final sentAt = _nowIso();
    final msg = ChatMessage(
      id: _nextMessageId++,
      fromId: 'hubbot',
      toId: 'me',
      fromAlias: 'hubbot',
      fromDisplayName: _hubBotInfo.label,
      toAlias: _peerById('me')?.alias ?? 'Operator',
      text: _composeHubBotReply(''),
      sentAt: sentAt,
      delivered: true,
      deliveredAt: sentAt,
      roomId: 'direct:hubbot',
    );
    _messages.add(msg);
    _emitEvent(_buildMessageEvent(msg));
    return {'ok': true, 'seeded': true, 'id': msg.id};
  }

  /// Demo-only hook: toggles HubBot's live working state so widgets/tests can
  /// exercise presence surfaces without a real backend.
  void demoSetHubBotWorking({bool working = true, String? detail}) {
    final detailText = (detail ?? '').trim();
    _hubBotInfo = HubBotInfo(
      id: _hubBotInfo.id,
      name: _hubBotInfo.name,
      displayName: _hubBotInfo.displayName,
      kind: _hubBotInfo.kind,
      isBuiltin: _hubBotInfo.isBuiltin,
      status: _hubBotInfo.status,
      online: _hubBotInfo.online,
      roomId: _hubBotInfo.roomId,
      activity: working ? 'working' : 'idle',
      activityDetail: working
          ? (detailText.isNotEmpty ? detailText : _t('작업 중…', 'Working…'))
          : '',
      activityUpdatedAt: working ? DateTime.now().millisecondsSinceEpoch : null,
      summary: _hubBotInfo.summary,
      mode: _hubBotInfo.mode,
      provider: _hubBotInfo.provider,
      authType: _hubBotInfo.authType,
      model: _hubBotInfo.model,
      configured: _hubBotInfo.configured,
      confirmBeforeAction: _hubBotInfo.confirmBeforeAction,
      autoWelcome: _hubBotInfo.autoWelcome,
      avatarId: _hubBotInfo.avatarId,
      avatarColor: _hubBotInfo.avatarColor,
      pendingAction: _hubBotInfo.pendingAction,
      lastMessage: _hubBotInfo.lastMessage,
      proactiveWatchdog: _hubBotInfo.proactiveWatchdog,
      stallThresholdMinutes: _hubBotInfo.stallThresholdMinutes,
      needsYouCount: _hubBotInfo.needsYouCount,
      activeMemoriesCount: _hubBotInfo.activeMemoriesCount,
      runningMissionsCount: _hubBotInfo.runningMissionsCount,
      enabledSkills: _hubBotInfo.enabledSkills,
      lastDreamAt: _hubBotInfo.lastDreamAt,
      pendingEvolutionsCount: _hubBotInfo.pendingEvolutionsCount,
    );
    _emitSnapshot();
  }

  @override
  Future<HubBotBriefing> fetchHubBotBriefing() async => _hubBotBriefing;

  @override
  Future<HubBotBriefing> triggerHubBotWatchdogScan({
    bool postToChat = true,
    bool force = true,
  }) async {
    _hubBotBriefing = HubBotBriefing(
      generatedAt: _nowIso(),
      summary: _t(
        '점검 완료: 대기 중인 승인 1건, 멈춘 작업 없음.',
        'Scan complete: 1 pending approval, no stalled tasks.',
      ),
      needsYouCount: 1,
      pendingApprovals: _hubBotBriefing.pendingApprovals,
      proactiveWatchdog: _hubBotConfig.proactiveWatchdog,
      stallThresholdMinutes: _hubBotConfig.stallThresholdMinutes,
      postedToChat: postToChat,
    );
    _hubBotInfo = _hubBotInfoWith(needsYouCount: _hubBotBriefing.needsYouCount);
    _emitSnapshot();
    return _hubBotBriefing;
  }

  @override
  Future<List<HubBotMemory>> fetchHubBotMemories() async =>
      List<HubBotMemory>.unmodifiable(_hubBotMemories);

  @override
  Future<HubBotMemory> createHubBotMemory({
    required String title,
    required String content,
    String scope = '',
  }) async {
    final now = _nowIso();
    final memory = HubBotMemory(
      id: _nextMemoryId++,
      title: title.trim(),
      content: content.trim(),
      active: true,
      scope: scope.trim().isEmpty ? 'shared' : scope.trim(),
      createdAt: now,
      updatedAt: now,
    );
    _hubBotMemories.add(memory);
    _hubBotInfo = _hubBotInfoWith(activeMemoriesCount: _hubBotMemories.length);
    _emitSnapshot();
    return memory;
  }

  @override
  Future<HubBotMemory> updateHubBotMemory(
    int id, {
    String? title,
    String? content,
    bool? active,
    String? scope,
  }) async {
    final index = _hubBotMemories.indexWhere((m) => m.id == id);
    if (index < 0) {
      throw HubApiException(_t('규칙을 찾을 수 없습니다.', 'Rule not found.'));
    }
    final updated = HubBotMemory(
      id: id,
      title: title ?? _hubBotMemories[index].title,
      content: content ?? _hubBotMemories[index].content,
      active: active ?? _hubBotMemories[index].active,
      scope: scope ?? _hubBotMemories[index].scope,
      createdAt: _hubBotMemories[index].createdAt,
      updatedAt: _nowIso(),
    );
    _hubBotMemories[index] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<void> deleteHubBotMemory(int id) async {
    _hubBotMemories.removeWhere((m) => m.id == id);
    _hubBotInfo = _hubBotInfoWith(activeMemoriesCount: _hubBotMemories.length);
    _emitSnapshot();
  }

  @override
  Future<HubBotSeedGuidelinesResult?> seedHubBotDefaultGuidelines() async {
    final existingIds = <String>{
      for (final memory in _hubBotMemories) memory.title.trim().toLowerCase(),
    };
    final now = _nowIso();
    final created = <HubBotMemory>[];
    var skipped = 0;
    for (final guideline in kDemoHubBotDefaultGuidelines) {
      final key = guideline.title.trim().toLowerCase();
      if (existingIds.contains(key)) {
        skipped++;
        continue;
      }
      final memory = HubBotMemory(
        id: _nextMemoryId++,
        title: guideline.title.trim(),
        content: guideline.rule.trim(),
        active: true,
        scope: 'shared',
        createdAt: now,
        updatedAt: now,
      );
      _hubBotMemories.add(memory);
      existingIds.add(key);
      created.add(memory);
    }
    if (created.isNotEmpty) {
      _hubBotInfo = _hubBotInfoWith(
        activeMemoriesCount: _hubBotMemories.length,
      );
      _emitSnapshot();
    }
    return HubBotSeedGuidelinesResult(
      createdCount: created.length,
      skipped: skipped,
      memories: List<HubBotMemory>.unmodifiable(_hubBotMemories),
    );
  }

  @override
  Future<List<HubBotMission>> fetchHubBotMissions() async =>
      List<HubBotMission>.unmodifiable(_hubBotMissions);

  @override
  Future<HubBotMission> createHubBotMission(String goal) async {
    final now = _nowIso();
    final mission = HubBotMission(
      id: _nextMissionId++,
      goal: goal.trim(),
      status: 'planned',
      summary: _t('허브봇이 단계별 계획을 세웠습니다.', 'HubBot drafted a step-by-step plan.'),
      steps: [
        HubBotMissionStep(
          index: 0,
          title: _t('현재 상태 확인', 'Check current state'),
        ),
        HubBotMissionStep(index: 1, title: _t('작업 실행', 'Run the work')),
        HubBotMissionStep(index: 2, title: _t('결과 보고', 'Report the result')),
      ],
      createdAt: now,
      updatedAt: now,
    );
    _hubBotMissions.insert(0, mission);
    _emitSnapshot();
    return mission;
  }

  @override
  Future<HubBotMission> launchHubBotMission(int id) async {
    return _setMissionStatus(id, 'running');
  }

  @override
  Future<HubBotMission> cancelHubBotMission(int id) async {
    return _setMissionStatus(id, 'cancelled');
  }

  // ---- HubBot routines (in-memory preview parity with the broker store) ----

  @override
  Future<List<HubBotRoutine>> fetchHubBotRoutines() async =>
      List<HubBotRoutine>.unmodifiable(_hubBotRoutines);

  @override
  Future<HubBotRoutine> createHubBotRoutine(
    Map<String, dynamic> payload,
  ) async {
    final spec = HubBotRoutine.fromJson(payload);
    final now = DateTime.now().toUtc().millisecondsSinceEpoch;
    final routine = HubBotRoutine(
      id: _nextRoutineId++,
      title: spec.title.trim().isEmpty
          ? _t('새 루틴', 'New routine')
          : spec.title.trim(),
      prompt: spec.prompt,
      scheduleKind: spec.scheduleKind,
      intervalMinutes: spec.intervalMinutes,
      timeOfDay: spec.timeOfDay,
      daysOfWeek: spec.daysOfWeek,
      timezone: spec.timezone,
      notifyPolicy: spec.notifyPolicy,
      allowBotOutreach: spec.allowBotOutreach,
      quietHoursStart: spec.quietHoursStart,
      quietHoursEnd: spec.quietHoursEnd,
      enabled: true,
      nextRunAt: _demoNextRunAt(spec, now),
      lastRunAt: 0,
      lastStatus: 'idle',
      lastSummary: '',
      runCount: 0,
      consecutiveFailures: 0,
      createdAt: now,
      updatedAt: now,
    );
    _hubBotRoutines.insert(0, routine);
    _emitSnapshot();
    return routine;
  }

  @override
  Future<HubBotRoutine> updateHubBotRoutine(
    int id,
    Map<String, dynamic> patch,
  ) async {
    final index = _hubBotRoutines.indexWhere((r) => r.id == id);
    if (index < 0) {
      throw HubApiException(_t('루틴을 찾을 수 없습니다.', 'Routine not found.'));
    }
    final current = _hubBotRoutines[index];
    final spec = HubBotRoutine.fromJson(patch);
    final now = DateTime.now().toUtc().millisecondsSinceEpoch;
    final enabled = patch.containsKey('enabled')
        ? spec.enabled
        : current.enabled;
    final scheduleChanged =
        patch.containsKey('schedule_kind') ||
        patch.containsKey('interval_minutes') ||
        patch.containsKey('time_of_day') ||
        patch.containsKey('days_of_week');
    final updated = current.copyWith(
      title: patch.containsKey('title') ? spec.title : null,
      prompt: patch.containsKey('prompt') ? spec.prompt : null,
      scheduleKind: patch.containsKey('schedule_kind')
          ? spec.scheduleKind
          : null,
      intervalMinutes: patch.containsKey('interval_minutes')
          ? spec.intervalMinutes
          : null,
      timeOfDay: patch.containsKey('time_of_day') ? spec.timeOfDay : null,
      daysOfWeek: patch.containsKey('days_of_week') ? spec.daysOfWeek : null,
      timezone: patch.containsKey('timezone') ? spec.timezone : null,
      notifyPolicy: patch.containsKey('notify_policy')
          ? spec.notifyPolicy
          : null,
      allowBotOutreach: patch.containsKey('allow_bot_outreach')
          ? spec.allowBotOutreach
          : null,
      enabled: enabled,
      updatedAt: now,
    );
    final rescheduled = enabled
        ? (scheduleChanged || (patch.containsKey('enabled') && enabled))
              ? updated.copyWith(nextRunAt: _demoNextRunAt(updated, now))
              : updated
        : updated.copyWith(nextRunAt: 0);
    _hubBotRoutines[index] = rescheduled;
    _emitSnapshot();
    return rescheduled;
  }

  @override
  Future<void> deleteHubBotRoutine(int id) async {
    final before = _hubBotRoutines.length;
    _hubBotRoutines.removeWhere((r) => r.id == id);
    if (_hubBotRoutines.length == before) {
      throw HubApiException(_t('루틴을 찾을 수 없습니다.', 'Routine not found.'));
    }
    _emitSnapshot();
  }

  @override
  Future<HubBotRoutine> runHubBotRoutineNow(int id) async {
    final index = _hubBotRoutines.indexWhere((r) => r.id == id);
    if (index < 0) {
      throw HubApiException(_t('루틴을 찾을 수 없습니다.', 'Routine not found.'));
    }
    final current = _hubBotRoutines[index];
    final now = DateTime.now().toUtc().millisecondsSinceEpoch;
    final summary = _t(
      '봇 3대 온라인 · 대기 중인 승인 없음.',
      '3 bots online · no pending approvals.',
    );
    final run = HubBotRoutineRun(
      id: _nextRoutineRunId++,
      routineId: current.id,
      trigger: 'manual',
      status: 'ok',
      notified: true,
      actions: const <String>['get_fleet_status', 'list_pending_approvals'],
      summary: summary,
      startedAt: now,
      finishedAt: now + 800,
    );
    final updated = current.copyWith(
      lastRunAt: now,
      lastStatus: 'ok',
      lastSummary: summary,
      runCount: current.runCount + 1,
      consecutiveFailures: 0,
      nextRunAt: current.enabled ? _demoNextRunAt(current, now) : 0,
      updatedAt: now,
      recentRuns: List<HubBotRoutineRun>.unmodifiable(
        [run, ...current.recentRuns].take(20).toList(),
      ),
    );
    _hubBotRoutines[index] = updated;
    _emitSnapshot();
    return updated;
  }

  /// Next-run estimate for the demo preview (real math lives in the broker).
  int _demoNextRunAt(HubBotRoutine routine, int nowMs) {
    if (!routine.enabled) return 0;
    final minutes = routine.intervalMinutes <= 0
        ? 120
        : routine.intervalMinutes;
    final delta = switch (routine.normalizedScheduleKind) {
      'daily' => const Duration(days: 1),
      'weekly' => const Duration(days: 7),
      _ => Duration(minutes: minutes),
    };
    return nowMs + delta.inMilliseconds;
  }

  // ---- HubBot runtime & background jobs (in-memory demo parity) ----

  @override
  Future<HubBotRuntimeStatus?> fetchHubBotRuntime() async {
    final queued = _hubBotJobs.where((j) => j.isQueued).length;
    final running = _hubBotJobs.where((j) => j.isRunning).length;
    return HubBotRuntimeStatus(
      runtime: _hubBotRuntimeMode,
      rustUrl: 'http://127.0.0.1:7898',
      rustHealthy: _hubBotRuntimeMode == 'rust' && _hubBotRustHealthy,
      activeJobs: queued + running,
      queuedJobs: queued,
      runningJobs: running,
      totalJobs: _hubBotJobs.length,
    );
  }

  @override
  Future<HubBotJobsResult> fetchHubBotJobs({
    String? status,
    int limit = 50,
    bool cards = false,
  }) async {
    if (cards) return HubBotJobsResult(cards: _demoJobCards());
    final cleanStatus = status?.trim().toLowerCase() ?? '';
    final filtered = _hubBotJobs
        .where((j) => cleanStatus.isEmpty || j.normalizedStatus == cleanStatus)
        .take(limit.clamp(1, 500));
    return HubBotJobsResult(
      jobs: List<HubBotJob>.unmodifiable(filtered),
      runtime: _hubBotRuntimeMode == 'rust' ? 'rust-rig' : 'bun',
    );
  }

  @override
  Future<HubBotJob> messageHubBotJob(
    int jobId,
    String message, {
    bool acceptDirection = false,
  }) async {
    final clean = message.trim();
    if (clean.isEmpty) {
      throw HubApiException(
        _t('중간 지시 내용을 입력해 주세요.', 'Steering message must not be empty.'),
        statusCode: 400,
      );
    }
    final index = _demoJobIndex(jobId);
    final current = _hubBotJobs[index];
    if (!current.isActive) {
      throw HubApiException(
        _t('진행 중인 작업에만 중간 지시를 보낼 수 있습니다.', 'Job is not active.'),
        statusCode: 400,
      );
    }
    final updated = current.copyWith(
      steeringNotes: List<String>.unmodifiable([
        ...current.steeringNotes,
        clean,
      ]),
    );
    _hubBotJobs[index] = updated;
    if (acceptDirection) _demoAcceptedJobIds.add(jobId);
    _emitSnapshot();
    return updated;
  }

  @override
  Future<HubBotJob> cancelHubBotJob(int jobId, {String? reason}) async {
    final index = _demoJobIndex(jobId);
    final current = _hubBotJobs[index];
    if (current.isTerminal) {
      return current;
    }
    final cleanReason = reason?.trim() ?? '';
    final updated = current.copyWith(
      status: 'cancelled',
      error: cleanReason.isNotEmpty
          ? cleanReason
          : _t('운영자가 취소함', 'Cancelled by operator'),
      finishedAt: DateTime.now().millisecondsSinceEpoch,
    );
    _hubBotJobs[index] = updated;
    _emitSnapshot();
    return updated;
  }

  Set<String> _completedTaskRoomIds() => <String>{
    for (final task in _tasks)
      if (task.status.toLowerCase() == 'done' ||
          task.status.toLowerCase() == 'completed')
        'task:${task.id}',
  };

  HiddenTaskRoomPrefs _hiddenTaskPrefs() => HiddenTaskRoomPrefs(
    hiddenRoomIds: Set<String>.unmodifiable(_hiddenTaskRoomIds),
    autoHideCompleted: _autoHideCompletedTaskRooms,
  );

  @override
  Future<HiddenTaskRoomPrefs?> fetchHiddenTaskRooms() async =>
      _hiddenTaskPrefs();

  @override
  Future<HiddenTaskRoomPrefs?> saveHiddenTaskRooms({
    Set<String>? hiddenRoomIds,
    bool? autoHideCompleted,
  }) async {
    if (hiddenRoomIds != null) {
      _hiddenTaskRoomIds
        ..clear()
        ..addAll(
          hiddenRoomIds.map((id) => id.trim()).where((id) => id.isNotEmpty),
        );
    }
    if (autoHideCompleted != null) {
      _autoHideCompletedTaskRooms = autoHideCompleted;
    }
    return _hiddenTaskPrefs();
  }

  @override
  Future<HiddenTaskRoomPrefs?> hideAllCompletedTaskRooms() async {
    _hiddenTaskRoomIds.addAll(_completedTaskRoomIds());
    return _hiddenTaskPrefs();
  }

  @override
  Future<List<HubBotSkill>> fetchHubBotSkills() async =>
      List<HubBotSkill>.unmodifiable(_hubBotSkills);

  @override
  Future<List<HubBotSkill>> updateHubBotSkills(
    List<String> enabledSkills,
  ) async {
    final enabled = enabledSkills
        .map((s) => s.trim())
        .where((s) => s.isNotEmpty)
        .toSet();
    for (var i = 0; i < _hubBotSkills.length; i++) {
      _hubBotSkills[i] = _hubBotSkills[i].copyWith(
        enabled: enabled.contains(_hubBotSkills[i].id),
      );
    }
    _hubBotInfo = _hubBotInfoWith(enabledSkills: _enabledSkillIds());
    _emitSnapshot();
    return List<HubBotSkill>.unmodifiable(_hubBotSkills);
  }

  List<String> _enabledSkillIds() => [
    for (final skill in _hubBotSkills)
      if (skill.enabled) skill.id,
  ];

  @override
  Future<HubBotDreamResult?> runHubBotDream({bool dryRun = false}) async {
    final activeMemories = _hubBotMemories.where((m) => m.active).length;
    final duplicateTitles = <String>{};
    var duplicates = 0;
    for (final memory in _hubBotMemories) {
      if (!duplicateTitles.add(memory.label)) duplicates++;
    }
    final merged = dryRun ? 0 : duplicates;
    final now = DateTime.now().toUtc().millisecondsSinceEpoch;
    final result = HubBotDreamResult(
      runId: (_lastHubBotDream?.runId ?? 0) + 1,
      dryRun: dryRun,
      scannedMessages: _messages.length,
      scannedTasks: _tasks.length,
      scannedApprovals: _approvals.length,
      scannedMemories: activeMemories,
      duplicatesFound: duplicates,
      mergedCount: merged,
      contradictionsFound: 0,
      staleRules: 0,
      patternsExtracted: dryRun ? 0 : 1,
      summary: dryRun
          ? _t(
              '미리보기입니다. 실제로 병합하지 않고 중복·모순만 확인했습니다.',
              'Preview only: duplicates and contradictions were checked without merging.',
            )
          : _t(
              '기억 통합 완료: 중복 $merged건 병합, 반복 패턴 1개 추출.',
              'Consolidation done: merged $merged duplicates, extracted 1 pattern.',
            ),
      lastDreamAt: dryRun ? _lastHubBotDream?.lastDreamAt : now,
    );
    _lastHubBotDream = result;
    if (!dryRun) {
      _hubBotInfo = _hubBotInfoWith(lastDreamAt: now);
      _emitSnapshot();
    }
    return result;
  }

  @override
  Future<List<HubBotEvolution>> fetchHubBotEvolutions({int limit = 30}) async {
    final items = _hubBotEvolutions.take(limit).toList();
    return List<HubBotEvolution>.unmodifiable(items);
  }

  @override
  Future<HubBotEvolution?> decideHubBotEvolution(
    int id,
    String decision, {
    String? note,
  }) async {
    final index = _hubBotEvolutions.indexWhere((e) => e.id == id);
    if (index < 0) {
      throw HubApiException(_t('제안을 찾을 수 없습니다.', 'Proposal not found.'));
    }
    final normalized = decision.trim().toLowerCase();
    final status = switch (normalized) {
      'accept' => 'accepted',
      'reject' => 'rejected',
      'prune' => 'pruned',
      _ => normalized,
    };
    final current = _hubBotEvolutions[index];
    final updated = HubBotEvolution(
      id: current.id,
      component: current.component,
      hypothesis: current.hypothesis,
      hypothesisHash: current.hypothesisHash,
      diffSummary: current.diffSummary,
      evidence: current.evidence,
      scoreBefore: current.scoreBefore,
      scoreAfter: current.scoreAfter,
      status: status,
      criticNote: (note != null && note.trim().isNotEmpty)
          ? note.trim()
          : current.criticNote,
      targetMemoryId: current.targetMemoryId,
      createdAt: current.createdAt,
      decidedAt: _nowIso(),
    );
    _hubBotEvolutions[index] = updated;
    _hubBotInfo = _hubBotInfoWith(
      pendingEvolutionsCount: _hubBotEvolutions
          .where((e) => e.isProposed)
          .length,
    );
    _emitSnapshot();
    return updated;
  }

  HubBotMission _setMissionStatus(int id, String status) {
    final index = _hubBotMissions.indexWhere((m) => m.id == id);
    if (index < 0) {
      throw HubApiException(_t('미션을 찾을 수 없습니다.', 'Mission not found.'));
    }
    final current = _hubBotMissions[index];
    _hubBotMissions[index] = HubBotMission(
      id: current.id,
      goal: current.goal,
      status: status,
      summary: current.summary,
      steps: status == 'running'
          ? [
              for (final step in current.steps)
                step.isDone
                    ? step
                    : HubBotMissionStep(
                        index: step.index,
                        title: step.title,
                        status: step.isActive ? 'running' : 'pending',
                        detail: step.detail,
                      ),
            ]
          : current.steps,
      createdAt: current.createdAt,
      updatedAt: _nowIso(),
    );
    _hubBotInfo = _hubBotInfoWith(
      runningMissionsCount: _hubBotMissions.where((m) => m.isRunning).length,
    );
    _emitSnapshot();
    return _hubBotMissions[index];
  }

  HubBotInfo _hubBotInfoWith({
    int? needsYouCount,
    int? activeMemoriesCount,
    int? runningMissionsCount,
    List<String>? enabledSkills,
    int? lastDreamAt,
    int? pendingEvolutionsCount,
  }) {
    return HubBotInfo(
      id: _hubBotInfo.id,
      name: _hubBotInfo.name,
      displayName: _hubBotInfo.displayName,
      kind: _hubBotInfo.kind,
      isBuiltin: _hubBotInfo.isBuiltin,
      status: _hubBotInfo.status,
      online: _hubBotInfo.online,
      roomId: _hubBotInfo.roomId,
      activity: _hubBotInfo.activity,
      activityDetail: _hubBotInfo.activityDetail,
      summary: _hubBotInfo.summary,
      mode: _hubBotInfo.mode,
      provider: _hubBotInfo.provider,
      authType: _hubBotInfo.authType,
      model: _hubBotInfo.model,
      configured: _hubBotInfo.configured,
      confirmBeforeAction: _hubBotInfo.confirmBeforeAction,
      autoWelcome: _hubBotInfo.autoWelcome,
      avatarId: _hubBotInfo.avatarId,
      avatarColor: _hubBotInfo.avatarColor,
      pendingAction: _hubBotInfo.pendingAction,
      lastMessage: _hubBotInfo.lastMessage,
      proactiveWatchdog: _hubBotConfig.proactiveWatchdog,
      stallThresholdMinutes: _hubBotConfig.stallThresholdMinutes,
      needsYouCount: needsYouCount ?? _hubBotInfo.needsYouCount,
      activeMemoriesCount:
          activeMemoriesCount ?? _hubBotInfo.activeMemoriesCount,
      runningMissionsCount:
          runningMissionsCount ?? _hubBotInfo.runningMissionsCount,
      enabledSkills: enabledSkills ?? _hubBotInfo.enabledSkills,
      lastDreamAt: lastDreamAt ?? _hubBotInfo.lastDreamAt,
      pendingEvolutionsCount:
          pendingEvolutionsCount ?? _hubBotInfo.pendingEvolutionsCount,
    );
  }

  void _scheduleBotReply({
    required PeerInfo bot,
    required String roomId,
    required String userText,
    required int attachmentCount,
    required Duration delay,
  }) {
    if (_closed) return;
    late final Timer timer;
    timer = Timer(delay, () {
      _pendingTimers.remove(timer);
      if (_closed) return;
      final latestBot = _peerById(bot.id);
      if (latestBot == null || !latestBot.isOnline || latestBot.muted) return;

      final replyText = _composeBotReply(
        bot: latestBot,
        roomId: roomId,
        userText: userText,
        attachmentCount: attachmentCount,
      );
      final sentAt = _nowIso();
      final reply = ChatMessage(
        id: _nextMessageId++,
        fromId: latestBot.id,
        toId: 'me',
        fromAlias: latestBot.alias ?? latestBot.id,
        fromDisplayName: latestBot.displayName ?? latestBot.label,
        toAlias: _peerById('me')?.alias ?? 'Operator',
        text: replyText,
        sentAt: sentAt,
        delivered: false,
        roomId: roomId,
        // Demo flavor: newer hubs attach a run trace (KPI totals + waterfall
        // spans) to bot replies — mirror that so Demo Mode exercises the
        // message-bubble trace strip and trace waterfall sheet.
        trace: _demoTraceFor(latestBot.label),
      );
      _messages.add(reply);
      _emitEvent(_buildMessageEvent(reply));
    });
    _pendingTimers.add(timer);
  }

  String _composeBotReply({
    required PeerInfo bot,
    required String roomId,
    required String userText,
    required int attachmentCount,
  }) {
    final trimmed = userText.trim();
    final lower = trimmed.toLowerCase();
    final counts = _computeTaskCounts();
    final onlineCount = _peers.where((p) => !p.isHuman && p.isOnline).length;
    final totalBots = _peers.where((p) => !p.isHuman).length;

    // Handle quick-reply choices and common summary queries cleanly.
    if (trimmed.contains('프로젝트 상태 요약') ||
        lower.contains('project status summary')) {
      return _t(
        '📊 **데모 프로젝트 현황 요약**\n'
            '• 온라인 에이전트: $onlineCount / $totalBots대 (Scout, Builder 활성)\n'
            '• 업무 보드: 대기 ${counts['queued']} · 진행중 ${counts['in_progress']} · 확인필요 ${counts['review']} · 완료 ${counts['done']}\n'
            '• 다음 권장 작업: 업무 보드의 **확인필요(Review)** 카드를 검토해 보세요.\n\n'
            '[선택지]\n'
            '- 오늘 할 일 보기\n'
            '- 기능 안내',
        '📊 **Demo Project Status Summary**\n'
            '• Online agents: $onlineCount / $totalBots active\n'
            '• Task Board: ${counts['queued']} queued · ${counts['in_progress']} in progress · ${counts['review']} review · ${counts['done']} done\n'
            '• Next step: check the **Review** item on the Task Board.\n\n'
            '[choices]\n'
            '- Show today\'s tasks\n'
            '- Feature guide',
      );
    }

    if (trimmed.contains('오늘 할 일 보기') ||
        lower.contains("today's tasks") ||
        lower.contains('today tasks')) {
      final activeTasks = _tasks.where((t) => t.status != 'done').take(4);
      final buffer = StringBuffer(
        _t('📋 **진행·대기 중인 업무 목록**\n', '📋 **Active & Queued Tasks**\n'),
      );
      if (activeTasks.isEmpty) {
        buffer.writeln(
          _t('• 모든 업무가 완료되었습니다! 🎉', '• All tasks are complete! 🎉'),
        );
      } else {
        for (final t in activeTasks) {
          buffer.writeln('• [#${t.id}] ${t.title} (${t.status})');
        }
      }
      buffer.write(
        _t(
          '\n[선택지]\n- 프로젝트 상태 요약\n- 기능 안내',
          '\n[choices]\n- Project status summary\n- Feature guide',
        ),
      );
      return buffer.toString();
    }

    if (trimmed.contains('기능 안내') || lower.contains('feature guide')) {
      return _t(
        '✨ **peers-bridge 핵심 기능 안내**\n'
            '1. **채팅 탭**: 1:1 봇 대화, 그룹방(Launch Crew), 전체 대화방(@멘션 지원)\n'
            '2. **업무 보드**: 대기 → 진행중 → 확인필요 → 완료 상태 전환 및 추가 지시\n'
            '3. **봇 탭**: 온라인/오프라인 상태 확인, 오프라인 봇 깨우기(Wake), 새 봇 등록\n'
            '4. **첨부파일 & 선택지**: 파일 첨부 전송 및 버튼형 빠른 응답 지원\n\n'
            '[선택지]\n'
            '- 프로젝트 상태 요약\n'
            '- 오늘 할 일 보기',
        '✨ **peers-bridge Feature Guide**\n'
            '1. **Chats tab**: 1:1 bot chats, Group rooms (Launch Crew), and All Bots broadcast\n'
            '2. **Task Board**: Track tasks across Queued → In Progress → Review → Done\n'
            '3. **Bots tab**: Inspect online/offline agents, wake offline bots, or register new ones\n'
            '4. **Attachments & Quick Replies**: Share files and tap structured choice chips\n\n'
            '[choices]\n'
            '- Project status summary\n'
            '- Show today\'s tasks',
      );
    }

    if (attachmentCount > 0 && trimmed.isEmpty) {
      return _t(
        '첨부파일 $attachmentCount건을 잘 받았습니다. 데모 모드에서 파일 메타데이터를 확인했어요!',
        'Received $attachmentCount attachment(s) and verified metadata in Demo Mode!',
      );
    }

    if (bot.id == 'builder') {
      final snippet = trimmed.length > 60
          ? '${trimmed.substring(0, 60)}…'
          : trimmed;
      if (roomId == 'grp:launch') {
        return _t(
          'Builder 확인했습니다! "$snippet" 기준으로 빌드와 테스트 항목을 바로 점검해 둘게요.',
          'Builder here — noted "$snippet". I will verify the build and test checks right away.',
        );
      }
      return _t(
        '요청하신 "$snippet" 내용을 반영할 준비가 되었습니다. 테스트 통과 여부까지 묶어서 보고드릴게요.',
        'Ready to implement "$snippet". I will bundle test verification with the update.',
      );
    }

    if (bot.id == 'scout') {
      final snippet = trimmed.length > 60
          ? '${trimmed.substring(0, 60)}…'
          : trimmed;
      if (roomId == 'grp:launch') {
        return _t(
          'Scout 정리 완료: "$snippet" 건을 Launch Crew 체크리스트에 반영했습니다.',
          'Scout update: logged "$snippet" on the Launch Crew checklist.',
        );
      }
      return _t(
        '"$snippet" 요청을 확인했어요! 관련 현황을 정리해 두었으며, 필요하면 업무 보드에도 바로 등록할 수 있습니다.',
        'Got "$snippet"! I summarized the context and can also log it as a task on the Board whenever you like.',
      );
    }

    final snippet = trimmed.length > 60
        ? '${trimmed.substring(0, 60)}…'
        : trimmed;
    return _t(
      '${bot.label} 응답: "$snippet" 메시지를 정상적으로 수신했습니다.',
      '${bot.label} reply: received "$snippet" loud and clear.',
    );
  }

  @override
  Future<void> markMessagesRead(List<int> ids) async {
    final targetIds = ids.where((id) => id > 0).toSet();
    if (targetIds.isEmpty) return;
    var changed = false;
    final now = _nowIso();
    for (var i = 0; i < _messages.length; i++) {
      final m = _messages[i];
      if (targetIds.contains(m.id) && !m.delivered) {
        _messages[i] = ChatMessage(
          id: m.id,
          fromId: m.fromId,
          toId: m.toId,
          fromAlias: m.fromAlias,
          fromDisplayName: m.fromDisplayName,
          toAlias: m.toAlias,
          text: m.text,
          sentAt: m.sentAt,
          delivered: true,
          deliveredAt: m.deliveredAt ?? now,
          roomId: m.roomId,
          replyToId: m.replyToId,
          replyToFromId: m.replyToFromId,
          replyToAlias: m.replyToAlias,
          replyToText: m.replyToText,
          attachments: m.attachments,
        );
        changed = true;
      }
    }
    if (changed) {
      _emitSnapshot();
    }
  }

  String _maskTelephonySecret(String secret) {
    if (secret.length <= 4) return '••••';
    return '••••••••${secret.substring(secret.length - 4)}';
  }

  String _generateTelephonySecret() {
    _telephonySecretSeq += 1;
    _telephonySecret = 'demo-010-connect-key-$_telephonySecretSeq';
    return _telephonySecret!;
  }

  TelephonyConfig _buildTelephonyConfig({
    bool? enabled,
    String? defaultPeerId,
    int? maxPerHour,
    List<String>? allowedNumbers,
  }) {
    final cur = _telephonyConfig;
    final secret = _telephonySecret;
    return TelephonyConfig(
      enabled: enabled ?? cur.enabled,
      configured: secret != null,
      hasSecret: secret != null,
      secretMasked: secret == null ? '' : _maskTelephonySecret(secret),
      secretSource: secret == null ? '' : 'demo',
      webhookUrl: 'https://demo.peers-bridge.local/api/webhooks/telephony',
      mcpUrl: 'https://demo.peers-bridge.local/mcp',
      defaultPeerId: defaultPeerId ?? cur.defaultPeerId,
      maxPerHour: maxPerHour ?? cur.maxPerHour,
      allowedNumbers: allowedNumbers ?? cur.allowedNumbers,
      mcpAllowedHostsConfigured: true,
      deliveriesLastHour: _telephonyDeliveriesLastHour,
      updatedAt: _nowIso(),
    );
  }

  @override
  Future<TelephonyConfig> fetchTelephonyConfig() async =>
      _buildTelephonyConfig();

  @override
  Future<TelephonyConfig> saveTelephonyConfig({
    bool? enabled,
    String? defaultPeerId,
    int? maxPerHour,
    List<String>? allowedNumbers,
    bool rotateSecret = false,
  }) async {
    final nextEnabled = enabled ?? _telephonyConfig.enabled;
    var generatedSecret = false;
    if (rotateSecret || (nextEnabled && _telephonySecret == null)) {
      _generateTelephonySecret();
      generatedSecret = true;
    }
    final normalizedLimit = maxPerHour == null
        ? _telephonyConfig.maxPerHour
        : maxPerHour < 1
        ? 1
        : (maxPerHour > 1000 ? 1000 : maxPerHour);
    final normalizedAllowed = allowedNumbers == null
        ? _telephonyConfig.allowedNumbers
        : allowedNumbers
              .map((e) => e.trim())
              .where((e) => e.isNotEmpty)
              .toList(growable: false);
    _telephonyConfig = _buildTelephonyConfig(
      enabled: nextEnabled,
      defaultPeerId: defaultPeerId?.trim() ?? _telephonyConfig.defaultPeerId,
      maxPerHour: normalizedLimit,
      allowedNumbers: normalizedAllowed,
    );
    final saved = _telephonyConfig;
    return generatedSecret
        ? saved.copyWith(revealedSecret: _telephonySecret)
        : saved;
  }

  @override
  Future<TelephonyConfig> clearTelephonyConfig() async {
    _telephonySecret = null;
    _telephonyDeliveriesLastHour = 0;
    _telephonyConfig = TelephonyConfig.empty();
    return _buildTelephonyConfig();
  }

  @override
  Future<String> revealTelephonySecret() async {
    final secret = _telephonySecret;
    if (secret == null || secret.isEmpty) {
      throw HubApiException(
        'telephony secret is not configured',
        statusCode: 404,
      );
    }
    return secret;
  }

  @override
  Future<Map<String, dynamic>> sendTelephonyTestAlert() async {
    if (!_telephonyConfig.enabled || _telephonySecret == null) {
      throw HubApiException('telephony bridge is disabled', statusCode: 409);
    }
    _telephonyTestSeq += 1;
    _telephonyDeliveriesLastHour += 1;
    _telephonyConfig = _buildTelephonyConfig();
    final targetId = _telephonyConfig.defaultPeerId.trim().isNotEmpty
        ? _telephonyConfig.defaultPeerId.trim()
        : 'all';
    final targetLabel = targetId == 'all'
        ? _t('전체 시스템', 'System All')
        : (_peerById(targetId)?.label ?? targetId);
    return <String, dynamic>{
      'ok': true,
      'dry_run': false,
      'message_id': 9000 + _telephonyTestSeq,
      'room_id': targetId == 'all' ? 'all' : 'direct:$targetId',
      'target_id': targetId,
      'summary': _t(
        '010 통화·문자 테스트 요약이 $targetLabel에게 전달되었습니다.',
        'The 010 call/SMS test summary was delivered to $targetLabel.',
      ),
    };
  }

  @override
  Future<VoiceSttConfig> fetchVoiceConfig() async => _voiceConfig;

  @override
  Future<VoiceSttConfig> saveVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = 'deepgram/nova-3',
    String language = 'ko',
  }) async {
    _voiceConfig = VoiceSttConfig(
      provider: provider.trim().isNotEmpty
          ? provider.trim()
          : _voiceConfig.provider,
      directSttEnabled: false,
      directProvider: _voiceConfig.directProvider,
      directModel: directModel.trim().isNotEmpty
          ? directModel.trim()
          : _voiceConfig.directModel,
      ttsProvider: ttsProvider.trim().isNotEmpty
          ? ttsProvider.trim()
          : _voiceConfig.ttsProvider,
      ttsEnabled: false,
      ttsModel: ttsModel.trim().isNotEmpty
          ? ttsModel.trim()
          : _voiceConfig.ttsModel,
      ttsVoice: ttsVoice.trim().isNotEmpty
          ? ttsVoice.trim()
          : _voiceConfig.ttsVoice,
      livekitEnabled: false,
      workerOnline: false,
      model: model.trim().isNotEmpty ? model.trim() : _voiceConfig.model,
      language: language.trim().isNotEmpty
          ? language.trim()
          : _voiceConfig.language,
      source: 'demo',
    );
    return _voiceConfig;
  }

  @override
  Future<VoiceSttConfig> clearVoiceConfig() async {
    _voiceConfig = VoiceSttConfig(
      provider: 'none',
      ttsProvider: 'device',
      ttsEnabled: false,
      language: korean ? 'ko' : 'en',
      source: 'demo',
    );
    return _voiceConfig;
  }

  @override
  Future<VoiceTestResult> testVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = '',
    String language = '',
  }) async => VoiceTestResult(
    ok: true,
    serverAuthOk: true,
    workerOnline: false,
    provider: provider.trim().isNotEmpty ? provider.trim() : 'device',
    latencyMs: 12,
    model: model.trim().isNotEmpty ? model.trim() : _voiceConfig.model,
    detail: _t(
      '데모 모드에서는 기기 내장 음성 인식을 사용합니다.',
      'Demo Mode uses built-in on-device speech recognition.',
    ),
  );

  @override
  Future<VoiceTestResult> testTtsConfig({
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String sttProvider = '',
    String directApiKey = '',
  }) async => VoiceTestResult(
    ok: true,
    serverAuthOk: true,
    provider: ttsProvider.trim().isNotEmpty ? ttsProvider.trim() : 'device',
    latencyMs: 10,
    detail: _t(
      '데모 모드에서는 기기 내장 TTS를 사용합니다.',
      'Demo Mode uses built-in on-device TTS.',
    ),
  );

  @override
  Future<Uint8List> synthesizeSpeechBytes(
    String text, {
    String language = 'ko-KR',
    String? peerId,
    String? voice,
  }) async => Uint8List(0);

  @override
  Future<VoiceCatalog> fetchVoiceCatalog() async => const VoiceCatalog(
    provider: 'device',
    ttsEnabled: false,
    presets: [
      VoiceOption(
        id: 'nova',
        name: 'Nova',
        labelKo: '노바 (선명한 여성)',
        labelEn: 'Nova (Clear Female)',
        category: 'preset',
        gender: 'female',
      ),
      VoiceOption(
        id: 'echo',
        name: 'Echo',
        labelKo: '에코 (차분한 남성)',
        labelEn: 'Echo (Calm Male)',
        category: 'preset',
        gender: 'male',
      ),
      VoiceOption(
        id: 'alloy',
        name: 'Alloy',
        labelKo: '알로이 (균형 잡힌 톤)',
        labelEn: 'Alloy (Balanced)',
        category: 'preset',
        gender: 'neutral',
      ),
      VoiceOption(
        id: 'shimmer',
        name: 'Shimmer',
        labelKo: '쉬머 (따뜻한 여성)',
        labelEn: 'Shimmer (Warm Female)',
        category: 'preset',
        gender: 'female',
      ),
    ],
  );

  /// Alias for [fetchVoiceCatalog].
  Future<VoiceCatalog> fetchVoiceVoices() => fetchVoiceCatalog();

  @override
  Future<VoiceCallToken> requestVoiceCallToken(
    String peerId, {
    String? roomId,
    String? language,
  }) async {
    final normalizedPeerId = peerId.trim();
    if (normalizedPeerId == 'hubbot') {
      // The built-in HubBot only accepts AI-mode voice calls.
      if (!_hubBotInfo.isAutonomous) {
        throw HubApiException(
          _t(
            '허브봇 음성 통화는 AI 자율 모드에서만 사용할 수 있습니다.',
            'HubBot voice calls are available in AI autonomous mode only.',
          ),
          statusCode: 409,
        );
      }
      return VoiceCallToken(
        mode: 'turn',
        livekitEnabled: false,
        workerOnline: false,
        ttsEnabled: false,
        peerId: 'hubbot',
        peerLabel: _hubBotInfo.label,
        humanId: 'me',
        chatRoomId: 'direct:hubbot',
        voiceId: '',
        voiceLabel: '',
        voiceProvider: 'device',
        language: (language != null && language.trim().isNotEmpty)
            ? language.trim()
            : (korean ? 'ko' : 'en'),
      );
    }
    final peer = _peerById(peerId);
    return VoiceCallToken(
      mode: 'turn',
      livekitEnabled: false,
      workerOnline: false,
      ttsEnabled: false,
      peerId: peerId,
      peerLabel: peer?.label ?? peerId,
      humanId: 'me',
      chatRoomId: (roomId != null && roomId.trim().isNotEmpty)
          ? roomId.trim()
          : 'direct:$peerId',
      voiceId: peer?.effectiveVoiceId ?? '',
      voiceLabel: peer?.effectiveVoiceLabel ?? '',
      voiceProvider: 'device',
      language: (language != null && language.trim().isNotEmpty)
          ? language.trim()
          : (korean ? 'ko' : 'en'),
    );
  }

  @override
  Future<String> transcribeAudioBytes(
    Uint8List bytes, {
    String mimeType = 'audio/mp4',
    String language = 'ko',
  }) async => '';

  @override
  Future<LiveKitVoiceToken> fetchLiveKitVoiceToken({
    String language = 'ko',
    String? roomId,
  }) async {
    throw HubApiException(
      _t(
        '데모 모드에서는 클라우드 LiveKit 음성 서버가 비활성화되어 있습니다.',
        'Cloud LiveKit voice streaming is disabled in Demo Mode.',
      ),
      statusCode: 400,
    );
  }

  @override
  Future<ChatRoomInfo> createRoom({
    required String name,
    required List<String> members,
    bool botRelay = false,
  }) async {
    final cleanMembers = members
        .map((m) => m.trim())
        .where((m) => m.isNotEmpty)
        .toSet()
        .toList();
    final room = ChatRoomInfo(
      id: 'grp:demo_${_nextRoomSeq++}',
      name: name.trim(),
      members: List<String>.unmodifiable(cleanMembers),
      updatedAt: _nowIso(),
      botRelay: botRelay,
    );
    _rooms.add(room);
    _emitSnapshot();
    return room;
  }

  @override
  Future<ChatRoomInfo> updateRoom({
    required String roomId,
    String? name,
    List<String>? members,
    bool? botRelay,
  }) async {
    final idx = _rooms.indexWhere((r) => r.id == roomId);
    if (idx < 0) {
      throw HubApiException('Room not found: $roomId', statusCode: 404);
    }
    final current = _rooms[idx];
    final updated = current.copyWith(
      name: name != null ? name.trim() : current.name,
      members: members != null
          ? List<String>.unmodifiable(
              members.map((m) => m.trim()).where((m) => m.isNotEmpty).toSet(),
            )
          : current.members,
      botRelay: botRelay ?? current.botRelay,
      updatedAt: _nowIso(),
    );
    _rooms[idx] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<void> deleteRoom(String roomId) async {
    _rooms.removeWhere((r) => r.id == roomId);
    _messages.removeWhere((m) => _effectiveRoomId(m) == roomId);
    _emitSnapshot();
  }

  @override
  Future<TaskItem> createTask({
    required String title,
    String description = '',
    String status = 'queued',
    String priority = 'normal',
    List<String> assignees = const [],
    bool dispatch = false,
    String? fromId,
    String? roomId,
    int? sourceMessageId,
  }) async {
    final now = _nowIso();
    final author = _peerById(fromId ?? 'me')?.label ?? 'Operator';
    final cleanAssignees = assignees
        .map((a) => a.trim())
        .where((a) => a.isNotEmpty)
        .toSet()
        .toList();
    final trimmedRoomId = roomId?.trim();
    final task = TaskItem(
      id: _nextTaskId++,
      title: title.trim(),
      description: description.trim(),
      status: status.trim().isEmpty ? 'queued' : status.trim(),
      priority: priority.trim().isEmpty ? 'normal' : priority.trim(),
      assignees: List<String>.unmodifiable(cleanAssignees),
      roomId: (trimmedRoomId != null && trimmedRoomId.isNotEmpty)
          ? trimmedRoomId
          : (cleanAssignees.length == 1
                ? 'direct:${cleanAssignees.first}'
                : 'grp:launch'),
      sourceMessageId: sourceMessageId,
      latestMessageId: sourceMessageId,
      latestUpdate: dispatch && cleanAssignees.isNotEmpty
          ? _t('담당 봇에게 지시 전송됨', 'Dispatched to assigned bots')
          : _t('새 업무 등록됨', 'Task created'),
      createdAt: now,
      updatedAt: now,
      updates: [
        TaskUpdateEntry(
          at: now,
          by: author,
          kind: dispatch ? 'dispatched' : 'created',
          text: dispatch && cleanAssignees.isNotEmpty
              ? _t('담당 봇에게 지시 전송됨', 'Dispatched to assigned bots')
              : _t('업무 생성됨', 'Task created'),
        ),
      ],
    );
    _tasks.insert(0, task);
    _emitSnapshot();
    return task;
  }

  @override
  Future<TaskItem> updateTask(
    int taskId, {
    String? status,
    String? title,
    String? description,
    String? priority,
    List<String>? assignees,
    String? latestUpdate,
  }) async {
    final idx = _tasks.indexWhere((t) => t.id == taskId);
    if (idx < 0) {
      throw HubApiException('Task not found: $taskId', statusCode: 404);
    }
    final current = _tasks[idx];
    final now = _nowIso();
    final nextStatus = status?.trim().isNotEmpty == true
        ? status!.trim()
        : current.status;
    final List<String>? nextAssignees = assignees != null
        ? List<String>.unmodifiable(
            assignees
                .map((a) => a.trim())
                .where((a) => a.isNotEmpty)
                .toSet()
                .toList(),
          )
        : null;
    final nextUpdates = List<TaskUpdateEntry>.from(current.updates);
    String nextLatest = current.latestUpdate;
    if (latestUpdate != null && latestUpdate.trim().isNotEmpty) {
      nextLatest = latestUpdate.trim();
      nextUpdates.add(
        TaskUpdateEntry(
          at: now,
          by: 'Operator',
          kind: 'note',
          text: nextLatest,
        ),
      );
    } else if (nextStatus != current.status) {
      nextLatest = _t('상태 변경: $nextStatus', 'Status changed to $nextStatus');
      nextUpdates.add(
        TaskUpdateEntry(
          at: now,
          by: 'Operator',
          kind: 'status',
          text: nextLatest,
        ),
      );
    }
    final updated = _copyTask(
      current,
      title: title != null ? title.trim() : current.title,
      description: description != null
          ? description.trim()
          : current.description,
      status: nextStatus,
      priority: priority != null ? priority.trim() : current.priority,
      assignees: nextAssignees ?? current.assignees,
      latestUpdate: nextLatest,
      updates: List<TaskUpdateEntry>.unmodifiable(nextUpdates),
      updatedAt: now,
    );
    _tasks[idx] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<void> followupTask(
    int taskId, {
    required String text,
    String? fromId,
  }) async {
    final idx = _tasks.indexWhere((t) => t.id == taskId);
    if (idx < 0) {
      throw HubApiException('Task not found: $taskId', statusCode: 404);
    }
    final current = _tasks[idx];
    final activeAssignees = current.assignees.where((id) {
      final p = _peerById(id);
      return p == null || !p.muted;
    }).toList();
    if (activeAssignees.isEmpty) {
      throw HubApiException(
        'No active assignees available for follow-up',
        statusCode: 400,
      );
    }
    final now = _nowIso();
    final author = _peerById(fromId ?? 'me')?.label ?? 'Operator';
    final cleanText = text.trim();
    final nextUpdates = <TaskUpdateEntry>[
      ...current.updates,
      TaskUpdateEntry(at: now, by: author, kind: 'followup', text: cleanText),
    ];
    _tasks[idx] = _copyTask(
      current,
      latestUpdate: cleanText,
      updates: List<TaskUpdateEntry>.unmodifiable(nextUpdates),
      updatedAt: now,
    );
    _emitSnapshot();
  }

  @override
  Future<void> deleteTask(int taskId) async {
    _tasks.removeWhere((t) => t.id == taskId);
    _emitSnapshot();
  }

  List<BotScheduleBotLane> _assignableScheduleBots() {
    final bots = _peers
        .where((p) => !p.isHuman && p.kind != 'openbot-host')
        .map(
          (p) => BotScheduleBotLane(
            id: p.id,
            name: p.label,
            status: p.isOnline ? 'online' : 'offline',
            activity: p.activity,
            role: p.role ?? 'bot',
            hostId: p.hostId,
          ),
        )
        .toList();
    bots.sort((a, b) {
      final onlineDelta = (a.isOnline ? 0 : 1) - (b.isOnline ? 0 : 1);
      if (onlineDelta != 0) return onlineDelta;
      return a.name.toLowerCase().compareTo(b.name.toLowerCase());
    });
    return bots;
  }

  @override
  Future<BotSchedulesResponse> fetchBotSchedules({
    String? from,
    String? to,
    String? botId,
    String? status,
    String? theme,
    String? query,
    int? limit,
  }) async {
    final fromMs = from != null && from.trim().isNotEmpty
        ? DateTime.tryParse(from.trim())?.millisecondsSinceEpoch
        : null;
    final toMs = to != null && to.trim().isNotEmpty
        ? DateTime.tryParse(to.trim())?.millisecondsSinceEpoch
        : null;
    final botNeedle = botId?.trim() ?? '';
    final themeNeedle = theme?.trim().toLowerCase() ?? '';
    final queryNeedle = query?.trim().toLowerCase() ?? '';
    final statusNeedle = status?.trim().toLowerCase() ?? '';

    final sorted = List<BotScheduleItem>.from(_botSchedules)
      ..sort((a, b) {
        final cmp = a.scheduledAt.compareTo(b.scheduledAt);
        return cmp != 0 ? cmp : a.id.compareTo(b.id);
      });

    final baseRows = sorted.where((row) {
      if (botNeedle.isNotEmpty && row.botId != botNeedle) return false;
      if (themeNeedle.isNotEmpty &&
          !row.theme.toLowerCase().contains(themeNeedle)) {
        return false;
      }
      if (queryNeedle.isNotEmpty) {
        final haystack =
            '${row.theme}\n${row.title}\n${row.why}\n${row.details}'
                .toLowerCase();
        if (!haystack.contains(queryNeedle)) return false;
      }
      if (fromMs != null || toMs != null) {
        final start = DateTime.tryParse(row.scheduledAt);
        if (start != null) {
          final startMs = start.millisecondsSinceEpoch;
          final endMs = startMs + row.durationMin * 60000;
          if (fromMs != null && endMs < fromMs) return false;
          if (toMs != null && startMs > toMs) return false;
        }
      }
      return true;
    }).toList();

    var pending = 0;
    var done = 0;
    var hold = 0;
    var deferred = 0;
    for (final row in baseRows) {
      switch (row.status) {
        case 'done':
          done++;
        case 'hold':
          hold++;
        case 'deferred':
          deferred++;
        default:
          pending++;
      }
    }
    final counts = BotSchedulesSummary(
      total: baseRows.length,
      pending: pending,
      done: done,
      hold: hold,
      deferred: deferred,
      updatedAt: _computeBotSchedulesSummary().updatedAt,
    );

    final visible =
        (statusNeedle.isEmpty || statusNeedle == 'all'
                ? baseRows
                : baseRows.where((r) => r.status == statusNeedle).toList())
            .take(limit != null && limit > 0 ? limit : 200)
            .toList();

    final themes =
        baseRows.map((r) => r.theme).where((t) => t.isNotEmpty).toSet().toList()
          ..sort((a, b) => a.toLowerCase().compareTo(b.toLowerCase()));

    return BotSchedulesResponse(
      ok: true,
      timezone: 'Asia/Seoul',
      schedules: List<BotScheduleItem>.unmodifiable(visible),
      bots: List<BotScheduleBotLane>.unmodifiable(_assignableScheduleBots()),
      counts: counts,
      themes: List<String>.unmodifiable(themes),
    );
  }

  /// Builds a Muse-style demo work item (steps + optional trace) so the
  /// Bot Inspector sheet exercises the full step/trace UI in Demo Mode.
  Map<String, dynamic> _demoWorkItem({
    required String id,
    required String kind,
    required String title,
    required String status,
    required String summary,
    required String updatedAt,
    String createdAt = '',
    String roomId = '',
    List<Map<String, dynamic>> steps = const [],
    Map<String, dynamic>? trace,
  }) => <String, dynamic>{
    'id': id,
    'kind': kind,
    'title': title,
    'status': status,
    'summary': summary,
    'room_id': roomId,
    'created_at': createdAt,
    'updated_at': updatedAt,
    'steps': steps,
    'trace': ?trace,
  };

  /// Derives a compact vertical-step checklist for a demo task from its
  /// update history: creation is always done, the latest progress entry is
  /// active while the task is running, and remaining work stays pending.
  List<Map<String, dynamic>> _demoTaskSteps(TaskItem task) {
    final steps = <Map<String, dynamic>>[
      {
        'name': _t('요청 접수', 'Request received'),
        'status': 'done',
        'at': task.createdAt,
      },
    ];
    final progress = task.updates
        .where((u) => u.kind != 'created')
        .toList(growable: false);
    for (var i = 0; i < progress.length; i++) {
      final u = progress[i];
      final isLast = i == progress.length - 1;
      steps.add(<String, dynamic>{
        'name': u.text,
        'status': task.status == 'done'
            ? 'done'
            : (isLast && task.status == 'in_progress' ? 'active' : 'done'),
        'at': u.at,
      });
    }
    steps.add(<String, dynamic>{
      'name': task.status == 'review'
          ? _t('검토 요청 대기', 'Awaiting review')
          : _t('결과 정리 및 보고', 'Wrap up & report'),
      'status': task.status == 'done' ? 'done' : 'pending',
    });
    return steps;
  }

  /// Derives the step checklist for a demo schedule from its status.
  List<Map<String, dynamic>> _demoScheduleSteps(BotScheduleItem s) {
    final done = s.status == 'done';
    return <Map<String, dynamic>>[
      {
        'name': _t('예약 등록', 'Scheduled'),
        'status': 'done',
        'at': s.createdAt,
      },
      {
        'name': s.status == 'hold'
            ? _t('보류 중', 'On hold')
            : s.status == 'deferred'
            ? _t('연기됨', 'Deferred')
            : _t('작업 실행', 'Run work'),
        'status': done
            ? 'done'
            : (s.status == 'pending' ? 'pending' : 'active'),
        'at': s.updatedAt,
      },
      {
        'name': _t('결과 보고', 'Report results'),
        'status': done ? 'done' : 'pending',
        'at': done ? s.updatedAt : null,
      },
    ];
  }

  /// Demo trace payload: KPI totals + proportional waterfall spans.
  Map<String, dynamic> _demoTraceFor(String label) => <String, dynamic>{
    'duration_ms': 8450,
    'cost': 0.0427,
    'tokens': 12840,
    'cached_tokens': 5120,
    'llm_calls': 3,
    'tool_calls': 5,
    'errors': 0,
    'steps': <Map<String, dynamic>>[
      {'name': _t('계획 수립', 'Plan'), 'status': 'done'},
      {'name': _t('자료 수집', 'Gather context'), 'status': 'done'},
      {'name': '$label ${_t('실행', 'run')}', 'status': 'done'},
      {'name': _t('결과 정리', 'Summarize'), 'status': 'done'},
    ],
    'spans': <Map<String, dynamic>>[
      {
        'id': 'span-plan',
        'name': _t('계획 수립', 'Plan'),
        'start_ms': 0,
        'duration_ms': 620,
        'detail': _t('작업 범위와 선행 조건을 정리했습니다.', 'Scoped the task and preconditions.'),
      },
      {
        'id': 'span-context',
        'name': _t('자료 수집', 'Gather context'),
        'start_ms': 620,
        'duration_ms': 2150,
        'detail': _t('대화 맥락과 파일 3건을 읽었습니다.', 'Read conversation context and 3 files.'),
      },
      {
        'id': 'span-llm',
        'name': _t('LLM 추론', 'LLM reasoning'),
        'start_ms': 2770,
        'duration_ms': 4310,
        'detail': _t('3회 호출 · 입력 7.7k / 출력 1.1k 토큰', '3 calls · 7.7k input / 1.1k output tokens'),
      },
      {
        'id': 'span-tools',
        'name': _t('도구 실행', 'Tool calls'),
        'start_ms': 7080,
        'duration_ms': 980,
        'detail': _t('5건 실행 · 전부 성공', '5 calls · all succeeded'),
      },
      {
        'id': 'span-report',
        'name': _t('결과 정리', 'Summarize'),
        'start_ms': 8060,
        'duration_ms': 390,
        'detail': _t('요약 메시지를 작성해 전송했습니다.', 'Composed and sent the summary message.'),
      },
    ],
  };

  @override
  Future<Map<String, dynamic>> fetchBotInspector(String botId) async {
    final id = botId.trim();
    final peer = _peerById(id);
    if (peer == null) {
      throw HubApiException('peer not found: $id', statusCode: 404);
    }

    final now = DateTime.now();
    final todayStart = DateTime(now.year, now.month, now.day);
    final yesterdayStart = todayStart.subtract(const Duration(days: 1));

    DateTime? localDate(String iso) => DateTime.tryParse(iso)?.toLocal();

    final schedules =
        _botSchedules.where((s) => s.botId == id).toList()
          ..sort((a, b) => a.scheduledAt.compareTo(b.scheduledAt));

    final tasks = _tasks.where((t) => t.assignees.contains(id)).toList()
      ..sort((a, b) => b.updatedAt.compareTo(a.updatedAt));

    final today = <Map<String, dynamic>>[];
    final yesterday = <Map<String, dynamic>>[];
    final earlier = <Map<String, dynamic>>[];

    for (final task in tasks) {
      final stamp =
          localDate(task.updatedAt) ??
          localDate(task.createdAt) ??
          now;
      final item = _demoWorkItem(
        id: 'task-${task.id}',
        kind: 'task',
        title: task.title,
        status: task.status,
        summary: task.latestUpdate.trim().isNotEmpty
            ? task.latestUpdate
            : task.description,
        createdAt: task.createdAt,
        updatedAt: task.updatedAt,
        roomId: task.roomId ?? '',
        steps: _demoTaskSteps(task),
        trace: task.status == 'in_progress' ? _demoTraceFor(task.title) : null,
      );
      if (!stamp.isBefore(todayStart)) {
        today.add(item);
      } else if (!stamp.isBefore(yesterdayStart)) {
        yesterday.add(item);
      } else {
        earlier.add(item);
      }
    }

    for (final schedule in schedules) {
      final stamp =
          localDate(schedule.updatedAt) ??
          localDate(schedule.scheduledAt) ??
          now;
      final item = _demoWorkItem(
        id: 'schedule-${schedule.id}',
        kind: 'schedule',
        title: schedule.title,
        status: schedule.status,
        summary: schedule.why,
        createdAt: schedule.createdAt,
        updatedAt: schedule.updatedAt,
        roomId: schedule.roomId ?? '',
        steps: _demoScheduleSteps(schedule),
        trace: schedule.status == 'done' ? _demoTraceFor(schedule.title) : null,
      );
      if (!stamp.isBefore(todayStart)) {
        today.add(item);
      } else if (!stamp.isBefore(yesterdayStart)) {
        yesterday.add(item);
      } else {
        earlier.add(item);
      }
    }

    // Demo flavor: keep the yesterday lane non-empty so the grouped UI
    // always shows the full 오늘/어제/이전 structure in Demo Mode.
    if (yesterday.isEmpty && (today.isNotEmpty || earlier.isNotEmpty)) {
      yesterday.add(
        _demoWorkItem(
          id: 'demo-yesterday-1',
          kind: 'task',
          title: _t('주간 현황 브리핑 초안 작성', 'Draft weekly status briefing'),
          status: 'done',
          summary: _t(
            '회의 전 공유할 주간 요약을 정리해 두었습니다.',
            'Prepared the weekly summary to share before the meeting.',
          ),
          createdAt: _isoOffset(const Duration(days: 1, hours: -6)),
          updatedAt: _isoOffset(const Duration(days: 1, hours: -2)),
          roomId: 'direct:$id',
          steps: <Map<String, dynamic>>[
            {'name': _t('요청 접수', 'Request received'), 'status': 'done'},
            {'name': _t('자료 수집', 'Gather context'), 'status': 'done'},
            {'name': _t('초안 작성', 'Draft write-up'), 'status': 'done'},
            {'name': _t('검토 후 전달', 'Review & deliver'), 'status': 'done'},
          ],
          trace: _demoTraceFor(_t('주간 브리핑', 'Weekly briefing')),
        ),
      );
    }

    final approvals =
        _approvals
            .where((a) => a.requesterId == id)
            .map((a) => a.toJson())
            .toList(growable: false);

    return <String, dynamic>{
      'ok': true,
      'peer': <String, dynamic>{
        'id': peer.id,
        'alias': peer.alias ?? '',
        'display_name': peer.displayName ?? '',
        'role': peer.role ?? '',
        'kind': peer.kind ?? '',
        'status': peer.status,
        'activity': peer.activity,
        'activity_detail': peer.activityDetail,
        'summary': peer.summary,
        'last_seen': peer.lastSeen ?? '',
        'avatar_character': peer.avatarCharacter,
        'avatar_shape': peer.avatarShape,
        'avatar_color': peer.avatarColor,
      },
      'scheduled_count': schedules.length,
      'schedules': <Map<String, dynamic>>[
        for (final s in schedules) s.toJson(),
      ],
      'work_groups': <String, dynamic>{
        'today': today,
        'yesterday': yesterday,
        'earlier': earlier,
      },
      'approvals': approvals,
      'shared_states': <Map<String, dynamic>>[
        {
          'key': 'release_mode',
          'value': _t('카나리 (10%)', 'Canary (10%)'),
          'room_id': 'grp:launch',
          'updated_by': 'builder',
          'updated_at': _isoOffset(const Duration(minutes: -30)),
        },
        {
          'key': _t('대기 중 결정', 'Pending decision'),
          'value': _t('스토어 스크린샷 = 다크 테마', 'Store screenshots = dark theme'),
          'room_id': 'direct:builder',
          'updated_by': 'me',
          'updated_at': _isoOffset(const Duration(minutes: -12)),
        },
      ],
    };
  }

  @override
  Future<BotScheduleItem> createBotSchedule({
    int? id,
    required String botId,
    required String theme,
    required String title,
    required String why,
    required String scheduledAt,
    int durationMin = 60,
    String status = 'pending',
    String details = '',
    String? deferredFrom,
    String deferReason = '',
    int? taskId,
    String? roomId,
    String source = 'human',
    String createdBy = 'human',
    String updatedBy = 'human',
  }) async {
    if (theme.trim().isEmpty || title.trim().isEmpty || why.trim().isEmpty) {
      throw HubApiException(
        'theme, title, and why are required',
        statusCode: 400,
      );
    }
    if (id != null) {
      final existingIdx = _botSchedules.indexWhere((s) => s.id == id);
      if (existingIdx >= 0) {
        return updateBotSchedule(
          id,
          botId: botId,
          theme: theme,
          title: title,
          why: why,
          details: details,
          scheduledAt: scheduledAt,
          durationMin: durationMin,
          status: status,
          deferredFrom: deferredFrom,
          deferReason: deferReason,
          taskId: taskId,
          roomId: roomId,
          updatedBy: updatedBy,
        );
      }
    }
    final cleanBotId = botId.trim();
    final peer = _peerById(cleanBotId);
    final now = _nowIso();
    final cleanDuration = durationMin.clamp(15, 1440);
    final parsedStart = DateTime.tryParse(scheduledAt.trim()) ?? DateTime.now();
    final normStart = parsedStart.toUtc().toIso8601String();
    final normEnd = parsedStart
        .toUtc()
        .add(Duration(minutes: cleanDuration))
        .toIso8601String();
    final item = BotScheduleItem(
      id: _nextScheduleId++,
      botId: cleanBotId,
      botName: peer?.label ?? cleanBotId,
      botStatus: peer?.status ?? 'offline',
      botActivity: peer?.activity ?? 'idle',
      theme: theme.trim(),
      title: title.trim(),
      why: why.trim(),
      details: details.trim(),
      scheduledAt: normStart,
      endAt: normEnd,
      durationMin: cleanDuration,
      status: normalizeBotScheduleStatus(status),
      deferredFrom: deferredFrom?.trim().isNotEmpty == true
          ? deferredFrom!.trim()
          : null,
      deferReason: deferReason.trim(),
      taskId: taskId,
      roomId: roomId?.trim().isNotEmpty == true ? roomId!.trim() : null,
      source: source,
      createdBy: createdBy,
      updatedBy: updatedBy,
      createdAt: now,
      updatedAt: now,
    );
    _botSchedules.add(item);
    _emitSnapshot();
    return item;
  }

  @override
  Future<BotScheduleItem> updateBotSchedule(
    int scheduleId, {
    String? botId,
    String? theme,
    String? title,
    String? why,
    String? details,
    String? scheduledAt,
    int? durationMin,
    String? status,
    String? deferredFrom,
    bool clearDeferredFrom = false,
    String? deferReason,
    int? taskId,
    String? roomId,
    String updatedBy = 'human',
  }) async {
    final idx = _botSchedules.indexWhere((s) => s.id == scheduleId);
    if (idx < 0) {
      throw HubApiException('Schedule not found: $scheduleId', statusCode: 404);
    }
    final existing = _botSchedules[idx];
    final nextBotId = botId != null && botId.trim().isNotEmpty
        ? botId.trim()
        : existing.botId;
    final peer = _peerById(nextBotId);
    final nextDuration = (durationMin ?? existing.durationMin).clamp(15, 1440);
    final nextStatus = status != null
        ? normalizeBotScheduleStatus(status, fallback: existing.status)
        : existing.status;
    final nextScheduledAt = scheduledAt != null && scheduledAt.trim().isNotEmpty
        ? (DateTime.tryParse(scheduledAt.trim())?.toUtc().toIso8601String() ??
              scheduledAt.trim())
        : existing.scheduledAt;
    final parsedStart = DateTime.tryParse(nextScheduledAt);
    final nextEndAt = parsedStart != null
        ? parsedStart
              .toUtc()
              .add(Duration(minutes: nextDuration))
              .toIso8601String()
        : existing.endAt;

    String? nextDeferredFrom = clearDeferredFrom
        ? null
        : (deferredFrom ?? existing.deferredFrom);
    if (!clearDeferredFrom &&
        deferredFrom == null &&
        nextStatus == 'deferred' &&
        scheduledAt != null &&
        nextScheduledAt != existing.scheduledAt) {
      nextDeferredFrom = existing.scheduledAt;
    }

    final updated = existing.copyWith(
      botId: nextBotId,
      botName: peer?.label ?? nextBotId,
      botStatus: peer?.status ?? existing.botStatus,
      botActivity: peer?.activity ?? existing.botActivity,
      theme: theme != null ? theme.trim() : existing.theme,
      title: title != null ? title.trim() : existing.title,
      why: why != null ? why.trim() : existing.why,
      details: details != null ? details.trim() : existing.details,
      scheduledAt: nextScheduledAt,
      endAt: nextEndAt,
      durationMin: nextDuration,
      status: nextStatus,
      deferredFrom: nextDeferredFrom,
      clearDeferredFrom: clearDeferredFrom,
      deferReason: deferReason != null
          ? deferReason.trim()
          : existing.deferReason,
      taskId: taskId ?? existing.taskId,
      roomId: roomId != null
          ? (roomId.trim().isEmpty ? null : roomId.trim())
          : existing.roomId,
      clearRoomId: roomId != null && roomId.trim().isEmpty,
      updatedBy: updatedBy,
      updatedAt: _nowIso(),
    );
    _botSchedules[idx] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<void> deleteBotSchedule(int scheduleId) async {
    final before = _botSchedules.length;
    _botSchedules.removeWhere((s) => s.id == scheduleId);
    if (_botSchedules.length == before) {
      throw HubApiException('Schedule not found: $scheduleId', statusCode: 404);
    }
    _emitSnapshot();
  }

  @override
  Future<ChatRoomInfo?> ensureTaskTopicRoom(int taskId) async {
    final idx = _tasks.indexWhere((t) => t.id == taskId);
    if (idx < 0) return null;
    final task = _tasks[idx];
    final topicRoomId = 'task:$taskId';
    final existingIdx = _rooms.indexWhere((r) => r.id == topicRoomId);
    final members = task.assignees.isNotEmpty
        ? List<String>.unmodifiable(task.assignees)
        : List<String>.unmodifiable(
            _peers.where((p) => !p.isHuman && p.isOnline).map((p) => p.id),
          );
    final roomName = task.title.trim().isNotEmpty
        ? task.title.trim()
        : _t('업무 #$taskId', 'Task #$taskId');
    final now = _nowIso();
    final ChatRoomInfo room;
    if (existingIdx >= 0) {
      final cur = _rooms[existingIdx];
      room = cur.copyWith(
        name: cur.name.trim().isNotEmpty ? cur.name : roomName,
        members: cur.members.isNotEmpty ? cur.members : members,
        updatedAt: now,
      );
      _rooms[existingIdx] = room;
    } else {
      room = ChatRoomInfo(
        id: topicRoomId,
        name: roomName,
        members: members,
        updatedAt: now,
        botRelay: members.length > 1,
      );
      _rooms.add(room);
    }
    if (task.roomId != topicRoomId) {
      _tasks[idx] = _copyTask(task, roomId: topicRoomId, updatedAt: now);
    }
    _emitSnapshot();
    return room;
  }

  @override
  Future<TaskSplitResult> splitRoomToTask({
    required String sourceRoomId,
    String? title,
    List<String>? assignees,
    String priority = 'normal',
    String contextMode = 'recent',
    int recentCount = 10,
    int? anchorMessageId,
    List<int>? messageIds,
    bool notifyBots = true,
    bool postSourceNotice = true,
    String? fromId,
  }) async {
    final cleanSource = sourceRoomId.trim();
    if (cleanSource.isEmpty || cleanSource == 'history') {
      throw HubApiException(
        'Cannot split empty or history room',
        statusCode: 400,
      );
    }

    final resolvedAssignees = <String>[];
    if (assignees != null) {
      for (final raw in assignees) {
        final id = raw.trim();
        if (id.isEmpty || id == 'me' || id == 'human' || id == 'dashboard') {
          continue;
        }
        // Issue #216: hubbot is a valid sole assignee for a split topic room
        // (mirrors the broker rule), so it is never filtered out here.
        final isHubBot = id == 'hubbot';
        final peer = _peerById(id);
        if (!isHubBot && peer != null && peer.isHuman) continue;
        if (!resolvedAssignees.contains(id)) resolvedAssignees.add(id);
      }
    }
    if (resolvedAssignees.isEmpty) {
      if (cleanSource.startsWith('direct:')) {
        final pid = cleanSource.substring(7).trim();
        final isHubBot = pid == 'hubbot';
        final peer = _peerById(pid);
        if (pid.isNotEmpty &&
            (isHubBot || peer == null || !peer.isHuman)) {
          resolvedAssignees.add(pid);
        }
      } else if (cleanSource.startsWith('grp:') ||
          cleanSource.startsWith('task:')) {
        for (final room in _rooms) {
          if (room.id == cleanSource) {
            for (final m in room.members) {
              final id = m.trim();
              final peer = _peerById(id);
              if (id.isNotEmpty &&
                  id != 'me' &&
                  id != 'human' &&
                  id != 'dashboard' &&
                  (peer == null || !peer.isHuman) &&
                  !resolvedAssignees.contains(id)) {
                resolvedAssignees.add(id);
              }
            }
            break;
          }
        }
      } else if (cleanSource.startsWith('peer:')) {
        final rest = cleanSource.substring(5);
        final sep = rest.indexOf(':');
        if (sep > 0 && sep < rest.length - 1) {
          for (final id in [
            rest.substring(0, sep).trim(),
            rest.substring(sep + 1).trim(),
          ]) {
            if (id.isNotEmpty && !resolvedAssignees.contains(id)) {
              resolvedAssignees.add(id);
            }
          }
        }
      } else if (cleanSource == 'all') {
        for (final p in _peers) {
          if (!p.isHuman && p.isOnline && !resolvedAssignees.contains(p.id)) {
            resolvedAssignees.add(p.id);
          }
        }
      }
    }
    if (resolvedAssignees.isEmpty) {
      throw HubApiException(
        'Assign at least one bot before splitting to a topic room',
        statusCode: 400,
      );
    }

    final roomMessages =
        _messages
            .where(
              (m) =>
                  _effectiveRoomId(m) == cleanSource &&
                  m.text.trim().isNotEmpty,
            )
            .toList()
          ..sort((a, b) => a.id.compareTo(b.id));

    final mode = contextMode.trim().isEmpty ? 'recent' : contextMode.trim();
    List<ChatMessage> contextMessages;
    switch (mode) {
      case 'none':
        contextMessages = const [];
      case 'from_message':
        if (anchorMessageId == null || anchorMessageId <= 0) {
          throw HubApiException(
            'anchor_message_id is required for from_message mode',
            statusCode: 400,
          );
        }
        final anchorIdx = roomMessages.indexWhere(
          (m) => m.id == anchorMessageId,
        );
        if (anchorIdx < 0) {
          throw HubApiException(
            'Anchor message not found in source room',
            statusCode: 404,
          );
        }
        contextMessages = roomMessages.sublist(anchorIdx).take(30).toList();
      case 'selected':
        final wanted = (messageIds ?? const <int>[])
            .where((id) => id > 0)
            .toSet();
        contextMessages = roomMessages
            .where((m) => wanted.contains(m.id))
            .take(30)
            .toList();
        if (contextMessages.isEmpty) {
          throw HubApiException(
            'No selected messages found in source room',
            statusCode: 400,
          );
        }
      case 'recent':
        final clamped = recentCount.clamp(0, 30);
        if (clamped == 0) {
          contextMessages = const [];
        } else if (roomMessages.length <= clamped) {
          contextMessages = roomMessages;
        } else {
          contextMessages = roomMessages.sublist(roomMessages.length - clamped);
        }
      default:
        throw HubApiException('Invalid context_mode: $mode', statusCode: 400);
    }

    String deriveTitle() {
      final explicit = title?.trim() ?? '';
      if (explicit.isNotEmpty) {
        return explicit.length <= 80
            ? explicit
            : explicit.substring(0, 80).trimRight();
      }
      if (contextMessages.isNotEmpty) {
        for (final line in contextMessages.first.text.split(RegExp(r'\r?\n'))) {
          final cleaned = line.trim();
          if (cleaned.isNotEmpty) {
            return cleaned.length <= 80
                ? cleaned
                : cleaned.substring(0, 80).trimRight();
          }
        }
      }
      return _t('주제 분리 업무', 'Split Topic Task');
    }

    final resolvedTitle = deriveTitle();
    final now = _nowIso();
    final senderId = (fromId != null && fromId.trim().isNotEmpty)
        ? fromId.trim()
        : 'me';
    final senderPeer = _peerById(senderId);
    final authorLabel = senderPeer?.label ?? 'Operator';

    final contextLines = <String>[];
    for (final cm in contextMessages) {
      final senderLabel = _peerById(cm.fromId)?.label ?? cm.senderLabel;
      final singleLine = cm.text.trim().replaceAll(RegExp(r'\s+'), ' ');
      final clipped = singleLine.length <= 240
          ? singleLine
          : '${singleLine.substring(0, 240)}…';
      contextLines.add('$senderLabel: $clipped');
    }

    final rawDesc = contextLines.join('\n');
    final description = rawDesc.length <= 2000
        ? rawDesc
        : rawDesc.substring(0, 2000);

    final taskId = _nextTaskId++;
    final topicRoomId = 'task:$taskId';
    final cleanPriority =
        (priority == 'low' || priority == 'high' || priority == 'normal')
        ? priority
        : 'normal';

    final briefingBuf = StringBuffer()
      ..writeln('[대화에서 분리된 업무 #$taskId] $resolvedTitle')
      ..write(
        contextLines.isEmpty
            ? '원본 방: $cleanSource · 맥락 없음'
            : '원본 방: $cleanSource · 맥락 ${contextLines.length}건',
      );
    if (contextLines.isNotEmpty) {
      briefingBuf
        ..writeln()
        ..write(contextLines.join('\n'));
    }
    var briefingText = briefingBuf.toString();
    if (briefingText.length > 4000) {
      briefingText = briefingText.substring(0, 4000);
    }

    final dispatched = <int>[];
    int? briefingMessageId;
    final activeAssignees = resolvedAssignees.where((id) {
      final p = _peerById(id);
      return p == null || !p.muted;
    }).toList();

    if (notifyBots && activeAssignees.isNotEmpty) {
      for (final targetId in activeAssignees) {
        final isHubBot = targetId == 'hubbot';
        final targetPeer = _peerById(targetId);
        final targetOnline = isHubBot
            ? _hubBotInfo.online
            : (targetPeer?.isOnline ?? true);
        final msg = ChatMessage(
          id: _nextMessageId++,
          fromId: senderId,
          toId: targetId,
          fromAlias: senderPeer?.alias ?? authorLabel,
          fromDisplayName: senderPeer?.displayName ?? authorLabel,
          toAlias: targetPeer?.alias ??
              (isHubBot ? _hubBotInfo.label : targetId),
          text: briefingText,
          sentAt: now,
          delivered: targetOnline,
          deliveredAt: targetOnline ? now : null,
          roomId: topicRoomId,
        );
        _messages.add(msg);
        dispatched.add(msg.id);
        briefingMessageId ??= msg.id;
        _emitEvent(_buildMessageEvent(msg));
      }
    } else {
      final targetId = resolvedAssignees.first;
      final targetPeer = _peerById(targetId);
      final msg = ChatMessage(
        id: _nextMessageId++,
        fromId: senderId,
        toId: targetId,
        fromAlias: senderPeer?.alias ?? authorLabel,
        fromDisplayName: senderPeer?.displayName ?? authorLabel,
        toAlias: targetPeer?.alias ?? targetId,
        text: briefingText,
        sentAt: now,
        delivered: true,
        deliveredAt: now,
        repliedAt: now,
        unansweredClearedAt: now,
        roomId: topicRoomId,
      );
      _messages.add(msg);
      briefingMessageId = msg.id;
      _emitEvent(_buildMessageEvent(msg));
    }

    int? sourceNoticeId;
    if (postSourceNotice) {
      final noticeToId = cleanSource.startsWith('direct:')
          ? cleanSource.substring(7).trim()
          : resolvedAssignees.first;
      final noticeTarget = _peerById(noticeToId);
      final noticeText =
          '📌 업무 #$taskId "$resolvedTitle" 전용 주제방(task:$taskId)으로 대화를 분리했습니다.';
      final noticeMsg = ChatMessage(
        id: _nextMessageId++,
        fromId: senderId,
        toId: noticeToId,
        fromAlias: senderPeer?.alias ?? authorLabel,
        fromDisplayName: senderPeer?.displayName ?? authorLabel,
        toAlias: noticeTarget?.alias ?? noticeToId,
        text: noticeText,
        sentAt: now,
        delivered: true,
        deliveredAt: now,
        repliedAt: now,
        unansweredClearedAt: now,
        roomId: cleanSource,
      );
      _messages.add(noticeMsg);
      sourceNoticeId = noticeMsg.id;
      _emitEvent(_buildMessageEvent(noticeMsg));
    }

    final task = TaskItem(
      id: taskId,
      title: resolvedTitle,
      description: description,
      status: 'in_progress',
      priority: cleanPriority,
      assignees: List<String>.unmodifiable(resolvedAssignees),
      roomId: topicRoomId,
      sourceMessageId:
          anchorMessageId ??
          (contextMessages.isNotEmpty ? contextMessages.first.id : null),
      latestMessageId: briefingMessageId,
      latestUpdate: _t('대화에서 전용 주제방으로 분리됨', 'Split from chat into topic room'),
      createdAt: now,
      updatedAt: now,
      updates: [
        TaskUpdateEntry(
          at: now,
          by: authorLabel,
          kind: 'created',
          text: _t('대화에서 전용 주제방으로 분리됨', 'Split from chat into topic room'),
        ),
      ],
    );
    _tasks.insert(0, task);

    final room = ChatRoomInfo(
      id: topicRoomId,
      name: '📋 #$taskId $resolvedTitle',
      members: List<String>.unmodifiable(resolvedAssignees),
      updatedAt: now,
      botRelay: resolvedAssignees.length > 1,
    );
    _rooms.removeWhere((r) => r.id == topicRoomId);
    _rooms.add(room);

    _emitSnapshot();

    return TaskSplitResult(
      task: task,
      room: room,
      sourceRoomId: cleanSource,
      contextCount: contextMessages.length,
      dispatched: List<int>.unmodifiable(dispatched),
      briefingMessageId: briefingMessageId,
      sourceNoticeId: sourceNoticeId,
    );
  }

  @override
  Future<PeerInfo> createPeer({
    required String alias,
    String role = 'mcp',
    String kind = 'service',
    String summary = '',
    Map<String, dynamic>? serviceConfig,
    String? hostId,
    String? agentId,
  }) async {
    final cleanAlias = alias.trim().isEmpty
        ? 'Bot $_nextPeerSeq'
        : alias.trim();
    final slug = cleanAlias
        .toLowerCase()
        .replaceAll(RegExp(r'[^a-z0-9]+'), '-')
        .replaceAll(RegExp(r'^-+|-+$'), '');
    final id = slug.isNotEmpty && _peerById(slug) == null
        ? slug
        : 'demo_bot_${_nextPeerSeq++}';
    final cleanHostId = (hostId ?? '').trim();
    final cleanAgentId = (agentId ?? '').trim();
    final peer = PeerInfo(
      id: id,
      alias: cleanAlias,
      displayName: cleanAlias,
      role: role.trim().isEmpty ? 'mcp' : role.trim(),
      kind: kind.trim().isEmpty ? 'service' : kind.trim(),
      status: 'online',
      activity: 'idle',
      summary: summary.trim(),
      lastSeen: _nowIso(),
      clientVersion: kAppVersion,
      clientAdapter: 'peers_client.py',
      hostId: cleanHostId.isNotEmpty ? cleanHostId : null,
      agentId: cleanAgentId.isNotEmpty ? cleanAgentId : null,
    );
    _peers.add(peer);
    _emitSnapshot();
    return peer;
  }

  /// Convenience alias for [createPeer].
  Future<PeerInfo> registerPeer({
    required String alias,
    String role = 'mcp',
    String kind = 'service',
    String summary = '',
    Map<String, dynamic>? serviceConfig,
    String? hostId,
    String? agentId,
  }) => createPeer(
    alias: alias,
    role: role,
    kind: kind,
    summary: summary,
    serviceConfig: serviceConfig,
    hostId: hostId,
    agentId: agentId,
  );

  @override
  Future<void> setPeerMuted(String peerId, bool muted) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) return;
    _peers[idx] = _copyPeer(_peers[idx], muted: muted);
    _emitSnapshot();
  }

  @override
  Future<PeerInfo?> setPeerNotifyMuted(String peerId, bool notifyMuted) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) return null;
    final updated = _copyPeer(_peers[idx], notifyMuted: notifyMuted);
    _peers[idx] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<bool> cancelPendingMessage(int messageId) async {
    final beforeLen = _messages.length;
    _messages.removeWhere((m) => m.id == messageId);
    if (_messages.length != beforeLen) {
      _emitSnapshot();
    }
    return true;
  }

  @override
  Future<bool> interruptPeer(String peerId, {String? roomId}) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx >= 0) {
      final p = _peers[idx];
      if (p.isWorking || p.isWaiting) {
        _peers[idx] = _copyPeer(
          p,
          activity: 'idle',
          activityDetail: '',
          activityUpdatedAt: _nowIso(),
        );
        _emitSnapshot();
      }
    }
    return true;
  }

  @override
  Future<Map<String, dynamic>> wakePeer(String peerId) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) {
      throw HubApiException('Peer not found: $peerId', statusCode: 404);
    }
    final now = _nowIso();
    final target = _peers[idx];
    final wasOffline = !target.isOnline;
    _peers[idx] = _copyPeer(target, status: 'online', lastSeen: now);

    // Deliver any queued messages addressed to the newly awakened peer.
    for (var i = 0; i < _messages.length; i++) {
      final m = _messages[i];
      if (m.toId == peerId && !m.delivered) {
        _messages[i] = ChatMessage(
          id: m.id,
          fromId: m.fromId,
          toId: m.toId,
          fromAlias: m.fromAlias,
          fromDisplayName: m.fromDisplayName,
          toAlias: m.toAlias,
          text: m.text,
          sentAt: m.sentAt,
          delivered: true,
          deliveredAt: now,
          roomId: m.roomId,
          replyToId: m.replyToId,
          replyToFromId: m.replyToFromId,
          replyToAlias: m.replyToAlias,
          replyToText: m.replyToText,
          attachments: m.attachments,
        );
      }
    }

    _emitSnapshot();
    return <String, dynamic>{
      'ok': true,
      'peer_id': peerId,
      'detail': wasOffline
          ? _t(
              '${target.label} 봇이 온라인 상태로 전환되었습니다.',
              '${target.label} is now online.',
            )
          : _t(
              '${target.label} 봇에게 깨우기 신호를 보냈습니다.',
              'Wake signal sent to ${target.label}.',
            ),
    };
  }

  @override
  Future<PeerInfo> updatePeer(
    String peerId, {
    String? alias,
    String? summary,
    String? role,
    String? voiceId,
    String? voiceLabel,
    String? voiceProvider,
    bool updateVoice = false,
  }) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) {
      throw HubApiException('Peer not found: $peerId', statusCode: 404);
    }
    final current = _peers[idx];
    final cleanAlias = alias?.trim();
    final shouldApplyVoice =
        updateVoice ||
        voiceId != null ||
        voiceLabel != null ||
        voiceProvider != null;
    final updated = _copyPeer(
      current,
      alias: (cleanAlias != null && cleanAlias.isNotEmpty)
          ? cleanAlias
          : current.alias,
      aliasCustom: (cleanAlias != null && cleanAlias.isNotEmpty)
          ? true
          : current.aliasCustom,
      displayName: (cleanAlias != null && cleanAlias.isNotEmpty)
          ? cleanAlias
          : current.displayName,
      summary: summary != null ? summary.trim() : current.summary,
      role: (role != null && role.trim().isNotEmpty)
          ? role.trim()
          : current.role,
      updateVoice: shouldApplyVoice,
      voiceId: updateVoice ? voiceId : (voiceId ?? current.voiceId),
      voiceLabel: updateVoice ? voiceLabel : (voiceLabel ?? current.voiceLabel),
      voiceProvider: updateVoice
          ? voiceProvider
          : (voiceProvider ?? current.voiceProvider),
    );
    _peers[idx] = updated;
    _emitSnapshot();
    return updated;
  }

  @override
  Future<Map<String, dynamic>> updatePeerAvatar(
    String peerId, {
    required String character,
    required String shape,
    required String color,
  }) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) {
      throw HubApiException('Peer not found: $peerId', statusCode: 404);
    }
    final cleanChar = character.trim().toLowerCase();
    final cleanShape = shape.trim().toLowerCase();
    final cleanColor = color.trim().toLowerCase();
    _peers[idx] = _copyPeer(
      _peers[idx],
      avatarCharacter: cleanChar,
      avatarShape: cleanShape,
      avatarColor: cleanColor,
    );
    _emitSnapshot();
    return <String, dynamic>{
      'ok': true,
      'id': peerId,
      'avatar_character': cleanChar,
      'avatar_shape': cleanShape,
      'avatar_color': cleanColor,
    };
  }

  @override
  Future<void> deletePeer(String peerId, {bool force = true}) async {
    final idx = _peers.indexWhere((p) => p.id == peerId);
    if (idx < 0) return;
    final removed = _peers.removeAt(idx);
    _deletedPeers.removeWhere((d) => d.id == peerId);
    _deletedPeers.insert(
      0,
      DeletedPeerInfo(
        id: removed.id,
        alias: removed.alias ?? removed.label,
        role: removed.role,
        kind: removed.kind,
        deletedAt: _nowIso(),
      ),
    );
    for (var i = 0; i < _rooms.length; i++) {
      final room = _rooms[i];
      if (room.members.contains(peerId)) {
        _rooms[i] = room.copyWith(
          members: room.members.where((m) => m != peerId).toList(),
        );
      }
    }
    _emitSnapshot();
  }

  @override
  Future<List<DeletedPeerInfo>> fetchDeletedPeers() async =>
      List<DeletedPeerInfo>.unmodifiable(_deletedPeers);

  @override
  Future<void> restoreDeletedPeer(String peerId) async {
    final idx = _deletedPeers.indexWhere((d) => d.id == peerId);
    if (idx < 0) return;
    final deleted = _deletedPeers.removeAt(idx);
    if (_peerById(peerId) == null) {
      _peers.add(
        PeerInfo(
          id: deleted.id,
          alias: deleted.alias ?? deleted.id,
          displayName: deleted.alias ?? deleted.id,
          role: deleted.role ?? 'mcp',
          kind: deleted.kind ?? 'service',
          status: 'online',
          lastSeen: _nowIso(),
          clientVersion: kAppVersion,
          clientAdapter: 'peers_client.py',
        ),
      );
    }
    _emitSnapshot();
  }

  @override
  Future<Map<String, dynamic>> updateHostCliBots(
    String hostId,
    List<Map<String, dynamic>> bots,
  ) async {
    final idx = _peers.indexWhere((p) => p.id == hostId);
    final parsedBots = bots
        .map((b) => HostManagedCliBot.fromJson(Map<String, dynamic>.from(b)))
        .where((b) => b.cli.isNotEmpty || b.alias.isNotEmpty)
        .toList(growable: false);
    if (idx >= 0) {
      final host = _peers[idx];
      final caps = host.hostCapabilities ?? const HostCapabilities();
      final updatedManaged = parsedBots
          .map((b) => b.copyWith(status: b.enabled ? 'running' : 'stopped'))
          .toList(growable: false);
      _peers[idx] = host.copyWith(
        desiredCliBots: List<HostManagedCliBot>.unmodifiable(parsedBots),
        hostCapabilities: HostCapabilities(
          installedClis: caps.installedClis,
          managedBots: List<HostManagedCliBot>.unmodifiable(updatedManaged),
        ),
      );
      _emitSnapshot();
    }
    return <String, dynamic>{
      'ok': true,
      'host_id': hostId,
      'desired_cli_bots': bots,
    };
  }

  /// Emits an initial `snapshot` event followed by all live `message` and
  /// `snapshot` events until [close] is called.
  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    return Stream<SseEvent>.multi((controller) {
      if (_closed) {
        controller.close();
        return;
      }
      controller.add(_buildSnapshotEvent());
      final sub = _streamController.stream.listen(
        controller.add,
        onError: controller.addError,
        onDone: controller.close,
      );
      controller.onCancel = () => sub.cancel();
    });
  }

  /// Convenience alias for [connectSse].
  Stream<SseEvent> connectStream() => connectSse();

  @override
  void close() {
    if (_closed) return;
    _closed = true;
    for (final timer in _pendingTimers) {
      timer.cancel();
    }
    _pendingTimers.clear();
    if (!_streamController.isClosed) {
      _streamController.close();
    }
    super.close();
  }
}
