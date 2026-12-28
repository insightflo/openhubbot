import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart' show clampDouble;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:livekit_client/livekit_client.dart' as lk;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../models/working_state.dart';
import '../services/attachment_image_cache.dart';
import '../services/hub_api_client.dart';
import '../services/media_viewer_service.dart';
import '../services/voice_service.dart';
import '../state/hub_controller.dart';
import '../state/job_cards_feed.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/approval_form_widget.dart';
import '../widgets/chat_visual_blocks.dart';
import '../widgets/bot_avatar.dart';
import '../widgets/bot_voice_picker_sheet.dart';
import '../widgets/hub_auth_sheet.dart';
import '../widgets/hubbot_report_card.dart';
import '../widgets/job_card.dart';
import '../widgets/kubai_icon.dart';
import '../widgets/kubai_menu.dart';
import '../widgets/link_safety_sheet.dart';
import '../widgets/rich_message_body.dart';
import '../widgets/typing_dots.dart';
import '../widgets/voice_settings_sheet.dart';
import 'board_tab.dart';
import 'chat_room/quick_tools_needs_you.dart';
import 'hubbot_ops_sheet.dart';
import 'hubbot_report_viewer_screen.dart';
import 'hubbot_settings_sheet.dart';
import 'job_progress_sheet.dart';
import 'voice_call_screen.dart';
part 'chat_room/chat_room_helpers.dart';
part 'chat_room/chat_room_sheets.dart';
part 'chat_room/chat_room_rich_cards.dart';
part 'chat_room/chat_room_prefs_and_tools.dart';
part 'chat_room/chat_room_attachments_and_send.dart';
part 'chat_room/chat_room_banners_and_chrome.dart';
part 'chat_room/chat_room_inspector_sheet.dart';
part 'chat_room/chat_room_job_cards.dart';
part 'chat_room/chat_room_timeline.dart';

typedef PendingAttachmentPicker = Future<List<PendingAttachment>> Function();
typedef AttachmentLauncher = Future<bool> Function(Uri uri);

/// Soft, shared conversational geometry for every chat bubble variant
/// (regular, optimistic pending, typing indicator).
const Radius _kBubbleRadius = Radius.circular(AppRadius.bubble);
const Radius _kBubbleTailRadius = Radius.circular(AppRadius.bubbleTail);

/// Composer field keeps a fixed 18dp rounded-rectangle corner radius. A
/// stadium (`AppRadius.pill`, 999) inflated the whole input into a huge
/// capsule once the draft grew to 3-5 lines (#214, CEO screenshot #8622);
/// 18dp rounds only the corners so single-line and multiline inputs keep the
/// same crisp geometry.
const double _kComposerFieldRadius = 18;

class ChatRoomScreen extends StatefulWidget {
  const ChatRoomScreen({
    super.key,
    required this.controller,
    required this.roomId,
    this.attachmentPicker,
    this.attachmentLauncher,
    this.voiceService,
    this.mediaViewerService,
    this.onOpenBoard,
    this.initialHighlightMessageId,
    this.initialApprovalId,
  });

  final HubController controller;
  final String roomId;
  final PendingAttachmentPicker? attachmentPicker;
  final AttachmentLauncher? attachmentLauncher;
  final VoiceService? voiceService;
  final MediaViewerService? mediaViewerService;
  final VoidCallback? onOpenBoard;

  /// Message ID to scroll to once the room's messages are loaded — used by
  /// cross-room deep links (e.g. HubBot approval rows) so the pushed room
  /// lands directly on the approval card.
  final int? initialHighlightMessageId;

  /// Pending approval to focus immediately on room open. Resolves the relay
  /// message when reachable; otherwise opens the focused approval sheet so
  /// the user never lands on a plain room without seeing the pending approval.
  final int? initialApprovalId;

  /// Formats loaded room messages chronologically as a clean Markdown transcript:
  /// `# <Room Title>\n\n**Sender** (HH:MM):\n<text>\n`
  static String formatRoomTranscriptMarkdown({
    required String roomTitle,
    required List<ChatMessage> messages,
    String Function(ChatMessage message)? senderLabelResolver,
    String emptyBodyPlaceholder = '(empty)',
    bool useLocalTime = true,
  }) {
    final cleanTitle = roomTitle.trim().isEmpty ? 'Chat' : roomTitle.trim();
    final buf = StringBuffer('# $cleanTitle\n');
    if (messages.isEmpty) {
      return buf.toString();
    }
    final indexed = <({int index, DateTime? parsedAt, ChatMessage message})>[
      for (var i = 0; i < messages.length; i++)
        (
          index: i,
          parsedAt: DateTime.tryParse(messages[i].sentAt),
          message: messages[i],
        ),
    ];
    indexed.sort((a, b) {
      if (a.parsedAt != null && b.parsedAt != null) {
        final cmp = a.parsedAt!.compareTo(b.parsedAt!);
        if (cmp != 0) return cmp;
      }
      final idCmp = a.message.id.compareTo(b.message.id);
      if (idCmp != 0) return idCmp;
      return a.index.compareTo(b.index);
    });

    final timeFmt = DateFormat('HH:mm');
    for (final entry in indexed) {
      final m = entry.message;
      final rawSender = senderLabelResolver?.call(m) ?? m.senderLabel;
      final sender = rawSender.trim().isNotEmpty
          ? rawSender.trim()
          : (m.fromId.trim().isNotEmpty ? m.fromId.trim() : 'Unknown');
      final timeLabel = entry.parsedAt != null
          ? timeFmt.format(
              useLocalTime
                  ? entry.parsedAt!.toLocal()
                  : entry.parsedAt!.toUtc(),
            )
          : '--:--';
      final textPart = m.text.trim();
      final attLines = m.attachments
          .map((a) => '📎 ${a.name.trim().isNotEmpty ? a.name.trim() : a.id}')
          .toList();
      final String body;
      if (textPart.isNotEmpty && attLines.isNotEmpty) {
        body = '$textPart\n${attLines.join('\n')}';
      } else if (textPart.isNotEmpty) {
        body = textPart;
      } else if (attLines.isNotEmpty) {
        body = attLines.join('\n');
      } else {
        body = emptyBodyPlaceholder;
      }
      buf.write('\n**$sender** ($timeLabel):\n$body\n');
    }
    return buf.toString();
  }

  @override
  State<ChatRoomScreen> createState() => _ChatRoomScreenState();
}

enum _OptimisticSendStatus { sending, failed }

class _OptimisticMessage {
  _OptimisticMessage({
    required this.localId,
    required this.text,
    required this.createdAt,
    required this.replyToId,
    this.replyToSenderId,
    required this.createTask,
    required this.mentionPeerIds,
    required this.includeOfflineInAll,
  });

  final String localId;
  final String text;
  final DateTime createdAt;
  final int? replyToId;
  final String? replyToSenderId;
  final bool createTask;
  final List<String>? mentionPeerIds;
  final bool includeOfflineInAll;
  _OptimisticSendStatus status = _OptimisticSendStatus.sending;
  String? errorText;
}

enum _ChatDensity { comfortable, compact }

class _SlashMacro {
  const _SlashMacro({
    required this.id,
    required this.command,
    required this.prompt,
    this.altCommand,
    this.altPrompt,
    this.isBuiltIn = false,
  });

  final String id;
  final String command;
  final String prompt;
  final String? altCommand;
  final String? altPrompt;
  final bool isBuiltIn;

  String displayCommand(AppStrings s) =>
      isBuiltIn && s.isEnglish && altCommand != null
      ? '/$altCommand'
      : '/$command';

  String displayPrompt(AppStrings s) =>
      isBuiltIn && s.isEnglish && altPrompt != null ? altPrompt! : prompt;

  bool matchesQuery(String rawQuery) {
    final q = rawQuery.trim().toLowerCase();
    if (q.isEmpty) return true;
    if (command.toLowerCase().contains(q)) return true;
    if (altCommand != null && altCommand!.toLowerCase().contains(q)) {
      return true;
    }
    if (prompt.toLowerCase().contains(q)) return true;
    if (altPrompt != null && altPrompt!.toLowerCase().contains(q)) {
      return true;
    }
    return false;
  }

  Map<String, dynamic> toJson() => {
    'id': id,
    'command': command,
    'prompt': prompt,
  };

  static _SlashMacro? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final cmd = (raw['command']?.toString() ?? '')
        .trim()
        .replaceFirst(RegExp(r'^/+'), '');
    final prompt = (raw['prompt']?.toString() ?? '').trim();
    if (cmd.isEmpty || prompt.isEmpty) return null;
    final id = (raw['id']?.toString() ?? '').trim();
    return _SlashMacro(
      id: id.isNotEmpty ? id : 'custom_${cmd.hashCode}',
      command: cmd,
      prompt: prompt,
    );
  }
}

/// Library-private constants and helpers shared by `_ChatRoomScreenState`
/// and its part-file extensions; kept top-level so every extension in this
/// library resolves them without class-name qualification.
const int _maxAttachments = 5;
const String _slashMacrosStorageKey = 'peers_bridge.slashMacros';
const String _chatDensityStorageKey = 'peers_bridge.chatDensity';
final RegExp _slashTriggerRe = RegExp(
  r'(?:^|\n)(?:@\S+\s+)*(\/[^\s/]*)$',
);
const List<_SlashMacro> _builtInSlashMacros = [
  _SlashMacro(
    id: 'builtin_summary',
    command: '요약',
    altCommand: 'summary',
    prompt: '핵심 내용 3줄로 요약해 줘.',
    altPrompt: 'Summarize the key points in 3 bullets.',
    isBuiltIn: true,
  ),
  _SlashMacro(
    id: 'builtin_status',
    command: '진행상황',
    altCommand: 'status',
    prompt: '현재 진행 상황과 남은 작업 알려줘.',
    altPrompt: 'Share current status and next steps.',
    isBuiltIn: true,
  ),
  _SlashMacro(
    id: 'builtin_approve',
    command: '승인요청',
    altCommand: 'approve',
    prompt: '진행 전 확인이 필요한 사항 정리해 줘.',
    altPrompt: 'List decisions needing approval before proceeding.',
    isBuiltIn: true,
  ),
  _SlashMacro(
    id: 'builtin_bug',
    command: '버그체크',
    altCommand: 'bug',
    prompt: '원인, 재현 경로, 수정 방안을 정리해 줘.',
    altPrompt: 'Summarize root cause, repro steps, and fix.',
    isBuiltIn: true,
  ),
];

// Rounds 6-10 UX state: auto-collapse >1200 chars, local reactions,
// TTS mini-player rate, room load error, Zen focus mode, windowing, haptics.
const int _kAutoCollapseCharLimit = 1200;
const List<String> _kQuickReactionEmojis = ['✅', '👀', '🔥', '❓'];
const String _ttsRateStorageKey = 'peers_bridge.ttsRate';
const List<double> _kTtsRates = [1.0, 1.25, 1.5, 2.0];
const String _chatZenModeStorageKey = 'peers_bridge.chatZenMode';
const String _hapticsEnabledStorageKey = 'peers_bridge.hapticsEnabled';
const int _kDefaultChatWindowSize = 120;
const int _kChatWindowStep = 120;

_ChatDensity _parseChatDensity(String value) =>
    value == 'compact' ? _ChatDensity.compact : _ChatDensity.comfortable;

String _chatDensityValue(_ChatDensity density) =>
    density == _ChatDensity.compact ? 'compact' : 'comfortable';

String _formatTtsRate(double rate) {
  if ((rate - rate.roundToDouble()).abs() < 0.001) {
    return '${rate.toStringAsFixed(1)}x';
  }
  final s = rate.toStringAsFixed(2);
  return s.endsWith('0') ? '${s.substring(0, s.length - 1)}x' : '${s}x';
}

const Set<String> _textPreviewExtensions = {
  'txt',
  'md',
  'markdown',
  'log',
  'csv',
  'tsv',
  'json',
  'yaml',
  'yml',
  'toml',
  'ini',
  'conf',
  'cfg',
  'env',
  'key',
  'pem',
  'pub',
  'xml',
  'sql',
  'sh',
  'bash',
  'zsh',
  'py',
  'js',
  'mjs',
  'cjs',
  'ts',
  'tsx',
  'jsx',
  'dart',
  'kt',
  'kts',
  'java',
  'go',
  'rs',
  'c',
  'cc',
  'cpp',
  'h',
  'hpp',
  'css',
  'scss',
  'properties',
  'gitignore',
  'dockerfile',
};

final RegExp _kSplitTopicNoticeRegex = RegExp(r'\(task:(\d+)\)');

const int _kCollapseCharLimit = 420;
const int _kCollapseLineLimit = 12;
const int _kPreviewCharLimit = 360;
const int _kPreviewLineLimit = 10;

class _ChatRoomScreenState extends State<ChatRoomScreen> {
  final _textCtrl = TextEditingController();
  final _textFocus = FocusNode();
  final _scrollCtrl = ScrollController();
  final _searchCtrl = TextEditingController();
  final _searchFocusNode = FocusNode();
  final _jobCards = JobCardsFeed();

  bool _sending = false;
  bool _interrupting = false;
  final Set<int> _cancellingMsgIds = {};
  bool _createTask = false;
  ChatMessage? _replyTo;
  final Set<String> _mentionIds = {};
  final List<PendingAttachment> _pendingAttachments = [];
  final Map<String, FileDownloadResult> _downloadedFiles = {};
  final Set<int> _consumedChoiceMsgIds = {};
  final Set<int> _submittingApprovalIds = {};
  StreamSubscription<VoiceEvent>? _voiceSub;
  lk.Room? _lkSttRoom;
  lk.EventsListener<lk.RoomEvent>? _lkSttListener;
  bool _voiceActive = false;
  bool _voiceTranscribing = false;
  String _voiceActiveEngine = '';
  String _voiceStatus = '';
  String _voiceBaseText = '';
  int? _speakingMsgId;
  int _ttsPlaySeq = 0;
  Completer<void>? _ttsSegmentDone;
  final Map<String, Uint8List> _ttsChunkCache = {};
  bool _showScrollToBottom = false;
  bool _initialScrollDone = false;
  int _pendingNewCount = 0;
  // SSE snap-back guard: true while the user's finger (or its ballistic
  // fling) is actively driving the message list, so `_scrollToBottom` never
  // yanks the viewport out from under an in-progress drag.
  bool _isUserDragging = false;
  // In-flight guard for the top-edge auto load-older so repeated scroll
  // notifications cannot fire duplicate `loadOlderRoomMessages` calls.
  bool _autoLoadingOlder = false;
  int _lastSeenLatestMsgId = 0;
  bool _allIncludeOffline = false;
  int _mentionStart = -1;
  int _mentionEnd = -1;
  String _mentionQuery = '';

  // Round-1 UX state: per-room draft persistence, unread divider watermark,
  // in-room search, jump-to-message highlight, and optimistic outbound overlay.
  Timer? _draftSaveTimer;
  bool _userTypedBeforeDraftLoad = false;
  bool _suppressDraftListener = false;
  String _lastPersistedDraft = '';
  int? _firstUnreadMsgId;
  bool _pendingInitialUnreadCapture = false;
  bool _searchOpen = false;

  // Header-diet bell popover (`🔔 알림 및 빠른 도구`).
  bool _quickToolsOpen = false;
  final GlobalKey<PopupMenuButtonState<String>> _roomMenuKey =
      GlobalKey<PopupMenuButtonState<String>>();
  String _searchQuery = '';
  int _searchMatchIndex = 0;
  final Map<int, GlobalKey> _messageItemKeys = {};
  final GlobalKey _timelineViewportKey = GlobalKey();
  // Sticky top date pill state. Only the day key / label / visibility change
  // triggers a rebuild; per-pixel scrolling never calls setState.
  String _stickyDateKey = '';
  String _stickyDateIso = '';
  String _stickyDateLabel = '';
  bool _stickyDateVisible = false;
  bool _stickyDateSyncScheduled = false;
  double _stickySlotShift = 0;
  late final ScrollPhysics _timelinePhysics = _StickySlotScrollPhysics(() {
    final shift = _stickySlotShift;
    _stickySlotShift = 0;
    return shift;
  });
  List<TimelineMessage> _stickyTimeline = const [];
  TimelineMessage? _stickyTopItem;
  int _jumpGeneration = 0;
  int? _pendingJumpMessageId;

  /// One-shot guard for [ChatRoomScreen.initialHighlightMessageId] jumps.
  bool _didInitialHighlightJump = false;

  /// One-shot guard for [ChatRoomScreen.initialApprovalId] focus handling.
  bool _didInitialApprovalFocus = false;
  bool _approvalFocusInProgress = false;
  int? _highlightedMessageId;
  Timer? _highlightTimer;
  String? _didAutoJumpUnansweredForRoom;
  String? _didAutoJumpUnreadForRoom;
  // True after the room opened at the unread divider: SSE auto-follow stays
  // off (even when less than the FAB threshold sits below) until the user
  // scrolls to the bottom, taps the FAB, or sends a message.
  bool _landedAtUnreadDivider = false;
  int _roomOpenGeneration = 0;
  int _unansweredJumpIndex = 0;
  bool _hasFocusedUnanswered = false;
  final List<_OptimisticMessage> _optimisticMessages = [];
  int _optimisticSeq = 0;

  // Round-2 UX state: slash prompt macros, per-room starred bookmarks, and density.
  int _slashStart = -1;
  int _slashEnd = -1;
  String _slashQuery = '';
  bool _slashManualOpen = false;
  List<_SlashMacro> _customSlashMacros = const [];
  Set<int> _starredMsgIds = {};
  String _loadedStarredStorageKey = '';
  int _starredLoadSeq = 0;
  _ChatDensity _chatDensity = _ChatDensity.comfortable;

  // Round-3 UX state: multi-select message batch mode.
  bool _isSelectionMode = false;
  final Set<int> _selectedMsgIds = {};

  // Task-room 1-tap `완료 확인` confirmation in flight.
  bool _taskConfirmBusy = false;

  // Round-5 UX state: per-room goal / pinned note banner.
  String _roomGoal = '';
  String _loadedRoomGoalStorageKey = '';
  int _roomGoalLoadSeq = 0;
  bool _roomGoalExpanded = false;
  bool _roomGoalDismissed = false;

  final Set<int> _expandedLongMsgIds = {};

  /// Muse-style trace strip: message ids whose compact trace summary is
  /// expanded above the bubble (toggled via `msg-trace-toggle-*`).
  final Set<int> _expandedTraceMsgIds = <int>{};
  Map<int, List<String>> _msgReactions = {};
  String _loadedReactionsStorageKey = '';
  int _reactionsLoadSeq = 0;
  double _ttsRate = 1.0;
  String? _roomLoadError;
  bool _zenMode = false;
  int _chatWindowLimit = _kDefaultChatWindowSize;
  bool _hapticsEnabled = true;

  VoiceService get _voice => widget.voiceService ?? VoiceService.instance;

  String get _draftStorageKey =>
      'peers_bridge.draft.${widget.controller.activeHub?.id ?? 'default'}.${widget.roomId}';

  String get _starredStorageKey =>
      'peers_bridge.starred.${widget.controller.activeHub?.id ?? 'default'}.${widget.roomId}';

  String get _roomGoalStorageKey =>
      'peers_bridge.roomGoal.${widget.controller.activeHub?.id ?? 'default'}.${widget.roomId}';

  String get _reactionsStorageKey =>
      'peers_bridge.msgReactions.${widget.controller.activeHub?.id ?? 'default'}.${widget.roomId}';

  List<_SlashMacro> get _allSlashMacros => [
    ..._builtInSlashMacros,
    ..._customSlashMacros,
  ];

  /// Bridges the `@protected` `setState` for the part-file extensions on
  /// this state: extensions sit outside the `State` subclass hierarchy, so
  /// they mutate UI state through this method instead of `setState` directly.
  void _mutate(VoidCallback fn) => setState(fn);

  /// Quick-tools `지금 점검`: triggers the watchdog scan directly (HubBot
  /// posts its report into chat) and tells the user what to expect.
  Future<void> _triggerLiveHubBotScan(AppStrings s) async {
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      await widget.controller.triggerHubBotWatchdogScan();
    } catch (_) {
      // Older hubs without the endpoint: fall back to opening the ops sheet.
      if (!mounted) return;
      await showHubBotOpsSheet(
        context,
        widget.controller,
        onOpenRoom: _openRoomFromHubBotOps,
      );
      return;
    }
    if (!mounted) return;
    messenger?.showSnackBar(
      SnackBar(
        content: Text(
          s.t(
            '허브봇에게 실시간 점검·보고를 요청했습니다. 잠시 후 대화방에 보고가 올라옵니다.',
            'Requested a live HubBot inspection report in chat.',
          ),
        ),
      ),
    );
  }

  /// Deep-link entry from HubBot ops-sheet rows. Resolves the canonical
  /// approval room (`resolveApprovalRoomId`: cached relay room, then
  /// `relayRoomId`, then `sourceRoomId`, then requester direct fallback),
  /// then either focuses the pending approval inside this room or pushes the
  /// target room with approval focus already wired.
  void _openRoomFromHubBotOps(String roomId, {int? approvalId}) {
    final matched = _approvalById(approvalId);
    final requestedRoom = roomId.trim();
    final String targetRoomId;
    if (matched != null) {
      final resolved = widget.controller.resolveApprovalRoomId(matched);
      targetRoomId = resolved.isNotEmpty ? resolved : requestedRoom;
    } else if (requestedRoom.isNotEmpty) {
      targetRoomId = requestedRoom;
    } else {
      targetRoomId = 'all';
    }
    if (targetRoomId.isEmpty) return;
    final jumpMessageId = matched != null
        ? widget.controller.resolveApprovalJumpMessageId(matched)
        : null;
    if (targetRoomId == widget.roomId) {
      if (matched != null) {
        unawaited(
          _focusApprovalInRoom(matched, preferredMessageId: jumpMessageId),
        );
      } else if (jumpMessageId != null) {
        _jumpToMessageIdInRoom(jumpMessageId);
      }
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ChatRoomScreen(
          controller: widget.controller,
          roomId: targetRoomId,
          initialHighlightMessageId: jumpMessageId,
          initialApprovalId: approvalId,
        ),
      ),
    );
  }

  HumanApproval? _approvalById(int? approvalId) {
    if (approvalId == null) return null;
    for (final approval in widget.controller.approvals) {
      if (approval.id == approvalId) return approval;
    }
    return null;
  }

  bool _timelineContainsMessage(String roomId, int messageId) {
    for (final item in widget.controller.timelineForRoom(roomId)) {
      if (item.primary.id == messageId || item.ids.contains(messageId)) {
        return true;
      }
    }
    return false;
  }

  int? _findLoadedApprovalMessageId(String roomId, int approvalId) {
    for (final message in widget.controller.messagesForRoom(roomId)) {
      if (_approvalForMessage(message)?.id == approvalId) {
        return message.id;
      }
    }
    return null;
  }

  int? _resolveApprovalTargetMessageId(
    String roomId,
    HumanApproval approval, {
    int? preferredMessageId,
  }) {
    if (preferredMessageId != null &&
        preferredMessageId > 0 &&
        _timelineContainsMessage(roomId, preferredMessageId)) {
      return preferredMessageId;
    }
    final relayId = approval.relayMessageId;
    if (relayId != null &&
        relayId > 0 &&
        _timelineContainsMessage(roomId, relayId)) {
      return relayId;
    }
    return _findLoadedApprovalMessageId(roomId, approval.id);
  }

  void _scheduleJumpToMessageInRoom(
    int messageId, {
    required String roomId,
    required int openGen,
  }) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted ||
          widget.roomId != roomId ||
          openGen != _roomOpenGeneration) {
        return;
      }
      _jumpToMessageIdInRoom(messageId);
    });
  }

  /// Initial focus for [ChatRoomScreen.initialApprovalId] (and legacy
  /// [ChatRoomScreen.initialHighlightMessageId] when no approval is given).
  bool _tryInitialApprovalFocus(String targetRoomId, int openGen) {
    final approvalId = widget.initialApprovalId;
    if (approvalId == null) {
      return _tryInitialHighlightJump(targetRoomId, openGen);
    }
    if (_didInitialApprovalFocus) return false;
    final approval = _approvalById(approvalId);
    final preferredId = widget.initialHighlightMessageId;
    int? targetId;
    if (approval != null) {
      targetId = _resolveApprovalTargetMessageId(
        targetRoomId,
        approval,
        preferredMessageId: preferredId,
      );
    } else if (preferredId != null &&
        preferredId > 0 &&
        _timelineContainsMessage(targetRoomId, preferredId)) {
      targetId = preferredId;
    } else {
      targetId = _findLoadedApprovalMessageId(targetRoomId, approvalId);
    }
    _didInitialApprovalFocus = true;
    _didInitialHighlightJump = true;
    _initialScrollDone = true;
    setState(() {});
    if (targetId != null) {
      _scheduleJumpToMessageInRoom(
        targetId,
        roomId: targetRoomId,
        openGen: openGen,
      );
      return true;
    }
    unawaited(
      _paginateAndFocusApproval(
        approvalId,
        preferredMessageId: preferredId,
        roomId: targetRoomId,
        openGen: openGen,
      ),
    );
    return true;
  }

  Future<void> _paginateAndFocusApproval(
    int approvalId, {
    int? preferredMessageId,
    required String roomId,
    required int openGen,
  }) async {
    var pages = 0;
    int? targetId;
    while (mounted &&
        widget.roomId == roomId &&
        openGen == _roomOpenGeneration &&
        pages < 3 &&
        widget.controller.hasMoreForRoom(roomId)) {
      final before = widget.controller.timelineForRoom(roomId).length;
      await widget.controller.loadOlderRoomMessages(roomId);
      if (!mounted ||
          widget.roomId != roomId ||
          openGen != _roomOpenGeneration) {
        return;
      }
      pages++;
      final approval = _approvalById(approvalId);
      if (approval != null) {
        targetId = _resolveApprovalTargetMessageId(
          roomId,
          approval,
          preferredMessageId: preferredMessageId,
        );
      } else if (preferredMessageId != null &&
          preferredMessageId > 0 &&
          _timelineContainsMessage(roomId, preferredMessageId)) {
        targetId = preferredMessageId;
      } else {
        targetId = _findLoadedApprovalMessageId(roomId, approvalId);
      }
      if (targetId != null) break;
      final after = widget.controller.timelineForRoom(roomId).length;
      if (after <= before) break;
    }
    if (!mounted ||
        widget.roomId != roomId ||
        openGen != _roomOpenGeneration) {
      return;
    }
    if (targetId != null) {
      _initialScrollDone = true;
      setState(() {});
      _scheduleJumpToMessageInRoom(
        targetId,
        roomId: roomId,
        openGen: openGen,
      );
      return;
    }
    // The eager bottom scroll is suppressed for approval opens, so rest at the
    // newest message when there is no target to focus.
    _scrollToBottom(animate: false, settlePasses: 4);
    final approval = _approvalById(approvalId);
    if (approval != null && approval.isPending) {
      await _showFocusedApprovalSheet(approval.id);
    }
  }

  /// Jump/highlight a pending approval inside the currently open room, paging
  /// back up to 3 older messages pages before falling back to the focused
  /// approval sheet.
  Future<void> _focusApprovalInRoom(
    HumanApproval approval, {
    int? preferredMessageId,
  }) async {
    if (_approvalFocusInProgress) return;
    final roomId = widget.roomId;
    final openGen = _roomOpenGeneration;
    _approvalFocusInProgress = true;
    try {
      var targetId = _resolveApprovalTargetMessageId(
        roomId,
        approval,
        preferredMessageId: preferredMessageId,
      );
      if (targetId != null) {
        _initialScrollDone = true;
        _scheduleJumpToMessageInRoom(
          targetId,
          roomId: roomId,
          openGen: openGen,
        );
        return;
      }
      var pages = 0;
      while (mounted &&
          widget.roomId == roomId &&
          openGen == _roomOpenGeneration &&
          pages < 3 &&
          widget.controller.hasMoreForRoom(roomId)) {
        final before = widget.controller.timelineForRoom(roomId).length;
        await widget.controller.loadOlderRoomMessages(roomId);
        if (!mounted ||
            widget.roomId != roomId ||
            openGen != _roomOpenGeneration) {
          return;
        }
        pages++;
        final fresh = _approvalById(approval.id) ?? approval;
        targetId = _resolveApprovalTargetMessageId(
          roomId,
          fresh,
          preferredMessageId: preferredMessageId,
        );
        if (targetId != null) {
          _initialScrollDone = true;
          setState(() {});
          _scheduleJumpToMessageInRoom(
            targetId,
            roomId: roomId,
            openGen: openGen,
          );
          return;
        }
        final after = widget.controller.timelineForRoom(roomId).length;
        if (after <= before) break;
      }
      if (!mounted ||
          widget.roomId != roomId ||
          openGen != _roomOpenGeneration) {
        return;
      }
      final fresh = _approvalById(approval.id) ?? approval;
      if (fresh.isPending) {
        await _showFocusedApprovalSheet(fresh.id);
      }
    } finally {
      _approvalFocusInProgress = false;
    }
  }

  Future<void> _showFocusedApprovalSheet(int approvalId) async {
    if (!mounted) return;
    await showAppModalBottomSheet<void>(
      context: context,
      builder: (sheetCtx) => AnimatedBuilder(
        animation: widget.controller,
        builder: (ctx, _) {
          final approval = _approvalById(approvalId);
          final s = AppStrings.of(ctx, widget.controller);
          final isDark = Theme.of(ctx).brightness == Brightness.dark;
          if (approval == null) {
            return Container(
              key: ValueKey('focused-approval-sheet-$approvalId'),
              padding: const EdgeInsets.fromLTRB(18, 16, 18, 24),
              child: Text(
                s.t('승인 요청을 찾을 수 없습니다.', 'Approval request not found.'),
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                ),
              ),
            );
          }
          return Container(
            key: ValueKey('focused-approval-sheet-${approval.id}'),
            constraints: BoxConstraints(
              maxHeight: MediaQuery.sizeOf(ctx).height * 0.74,
            ),
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Icon(
                      Icons.verified_user_outlined,
                      size: 18,
                      color: isDark
                          ? AppColors.docAmber
                          : AppColors.amberLightText,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        s.t(
                          '승인 요청 #${approval.id}',
                          'Approval request #${approval.id}',
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                    ),
                    IconButton(
                      key: ValueKey(
                        'focused-approval-sheet-close-${approval.id}',
                      ),
                      tooltip: s.t('닫기', 'Close'),
                      icon: const Icon(Icons.close_rounded),
                      onPressed: () => Navigator.of(ctx).pop(),
                    ),
                  ],
                ),
                Flexible(
                  child: SingleChildScrollView(
                    child: _buildApprovalCard(s, approval, isDark),
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  /// One-shot jump for [ChatRoomScreen.initialHighlightMessageId]: fires as
  /// soon as the room's timeline actually contains the target message.
  bool _tryInitialHighlightJump(String targetRoomId, int openGen) {
    final highlightId = widget.initialHighlightMessageId;
    if (highlightId == null || _didInitialHighlightJump) return false;
    final timeline = widget.controller.timelineForRoom(targetRoomId);
    final hasTarget = timeline.any(
      (item) => item.primary.id == highlightId || item.ids.contains(highlightId),
    );
    if (!hasTarget) return false;
    _didInitialHighlightJump = true;
    _initialScrollDone = true;
    setState(() {});
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted ||
          widget.roomId != targetRoomId ||
          openGen != _roomOpenGeneration) {
        return;
      }
      _jumpToMessageIdInRoom(highlightId);
    });
    return true;
  }

  /// Opens the room at the "여기까지 읽었습니다" divider instead of the bottom.
  void _landAtUnreadDivider(int unreadId, String targetRoomId, int openGen) {
    _didAutoJumpUnreadForRoom = '$targetRoomId#$openGen';
    _initialScrollDone = true;
    _landedAtUnreadDivider = true;
    setState(() {});
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted ||
          widget.roomId != targetRoomId ||
          openGen != _roomOpenGeneration) {
        return;
      }
      if (_timelineContainsMessage(targetRoomId, unreadId)) {
        _jumpToMessageIdInRoom(
          unreadId,
          alignment: 0.06,
          highlight: false,
          onLanded: _settleUnreadLanding,
        );
        return;
      }
      // Older than the loaded page: stay on the oldest loaded unread message.
      // jumpTo also drops an offset carried over from the previous room.
      if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
      _settleUnreadLanding();
    });
  }

  /// Shows the scroll-to-bottom button when content remains below the landing
  /// spot. A landing that already rests at the bottom keeps auto-follow on.
  void _settleUnreadLanding() {
    if (!mounted || !_landedAtUnreadDivider || !_scrollCtrl.hasClients) return;
    final pos = _scrollCtrl.position;
    final hasMoreBelow = pos.maxScrollExtent - pos.pixels > 8;
    if (!hasMoreBelow) _landedAtUnreadDivider = false;
    if (hasMoreBelow != _showScrollToBottom) {
      setState(() => _showScrollToBottom = hasMoreBelow);
    }
  }

  void _jumpToMessageIdInRoom(
    int messageId, {
    double alignment = 0.35,
    bool highlight = true,
    VoidCallback? onLanded,
  }) {
    final fullTimeline = widget.controller.timelineForRoom(widget.roomId);
    if (fullTimeline.isEmpty) return;
    final visibleTimeline = sliceChatWindow<TimelineMessage>(
      fullTimeline,
      _chatWindowLimit,
    );
    final loading = widget.controller.isLoadingRoom(widget.roomId);
    final hiddenOlder = fullTimeline.length - visibleTimeline.length;
    final showLoadOlder =
        !loading &&
        (hiddenOlder > 0 || widget.controller.hasMoreForRoom(widget.roomId));
    final leadingOffset = (loading ? 1 : 0) + (showLoadOlder ? 1 : 0);
    final totalItems =
        leadingOffset + visibleTimeline.length + _optimisticMessages.length;
    _jumpToMessageId(
      messageId,
      fullTimeline,
      leadingOffset: leadingOffset,
      totalItems: totalItems,
      alignment: alignment,
      highlight: highlight,
      onLanded: onLanded,
    );
  }

  void _openAndLoadRoom(String targetRoomId) {
    final openGen = _roomOpenGeneration;
    _pendingJumpMessageId ??= widget.controller.takePendingJumpMessageId(
      targetRoomId,
    );
    Future<void>.microtask(() {
      if (!mounted ||
          widget.roomId != targetRoomId ||
          openGen != _roomOpenGeneration) {
        return;
      }
      final prevError = widget.controller.lastError;
      _roomLoadError = null;
      widget.controller.setOpenRoom(targetRoomId);
      widget.controller.loadRoomInitial(targetRoomId).then((_) {
        if (!mounted ||
            widget.roomId != targetRoomId ||
            openGen != _roomOpenGeneration) {
          return;
        }
        final msgs = widget.controller.messagesForRoom(targetRoomId);
        final nextError = widget.controller.lastError;
        if (msgs.isEmpty &&
            nextError != null &&
            (nextError != prevError ||
                widget.controller.connectionState ==
                    HubConnectionState.error)) {
          _roomLoadError = nextError;
        } else if (msgs.isNotEmpty) {
          _roomLoadError = null;
        }
        _captureInitialUnreadIfPending(targetRoomId, msgs);
        _pendingInitialUnreadCapture = false;
        if (msgs.isNotEmpty) {
          _lastSeenLatestMsgId = msgs.last.id;
        }
        if (_tryInitialApprovalFocus(targetRoomId, openGen)) return;
        final jumpId =
            _pendingJumpMessageId ??
            widget.controller.takePendingJumpMessageId(targetRoomId);
        _pendingJumpMessageId = null;
        final timeline = widget.controller.timelineForRoom(targetRoomId);
        final hasJumpTarget =
            jumpId != null &&
            timeline.any(
              (item) => item.primary.id == jumpId || item.ids.contains(jumpId),
            );
        if (hasJumpTarget) {
          _didAutoJumpUnansweredForRoom = '$targetRoomId#$openGen';
          _initialScrollDone = true;
          setState(() {});
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (!mounted ||
                widget.roomId != targetRoomId ||
                openGen != _roomOpenGeneration) {
              return;
            }
            _jumpToMessageIdInRoom(jumpId);
          });
          return;
        }
        final autoJumpKey = '$targetRoomId#$openGen';
        final unansweredIds = widget.controller.unansweredMessageIdsForRoom(
          targetRoomId,
        );
        if (jumpId == null &&
            _didAutoJumpUnansweredForRoom != autoJumpKey &&
            unansweredIds.isNotEmpty) {
          final targetUnansweredId = unansweredIds.first;
          final hasUnansweredTarget = timeline.any(
            (item) =>
                item.primary.id == targetUnansweredId ||
                item.ids.contains(targetUnansweredId),
          );
          if (hasUnansweredTarget) {
            _didAutoJumpUnansweredForRoom = autoJumpKey;
            _unansweredJumpIndex = 0;
            _hasFocusedUnanswered = true;
            _initialScrollDone = true;
            setState(() {});
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (!mounted ||
                  widget.roomId != targetRoomId ||
                  openGen != _roomOpenGeneration) {
                return;
              }
              _jumpToMessageIdInRoom(targetUnansweredId);
            });
            return;
          }
        }
        final firstUnreadId = _firstUnreadMsgId;
        if (firstUnreadId != null && _didAutoJumpUnreadForRoom != autoJumpKey) {
          _landAtUnreadDivider(firstUnreadId, targetRoomId, openGen);
          return;
        }
        setState(() {});
        _scrollToBottom(animate: false, settlePasses: 4, markInitialDone: true);
      });
    });
  }

  @override
  void initState() {
    super.initState();
    _roomOpenGeneration = 1;
    widget.controller.addListener(_onStateChanged);
    _chatDensity = _parseChatDensity(widget.controller.chatDensity);
    _scrollCtrl.addListener(_onScroll);
    _textCtrl.addListener(_onComposerTextChanged);
    _voiceSub = _voice.events.listen(_onVoiceEvent);
    final cachedMsgs = widget.controller.messagesForRoom(widget.roomId);
    if (widget.roomId == 'direct:hubbot' && cachedMsgs.isEmpty) {
      // Seed the HubBot welcome/onboarding choices exactly once so a fresh
      // direct:hubbot room is never an empty dead-end.
      unawaited(widget.controller.ensureHubBotWelcome());
    }
    // Snapshot exact unread incoming watermark BEFORE setOpenRoom clears it.
    _snapshotInitialUnreadWatermark(widget.roomId);
    unawaited(_restoreDraft());
    unawaited(_loadSlashMacros());
    unawaited(_loadChatDensity());
    unawaited(_loadStarredMessages());
    unawaited(_loadRoomGoal());
    unawaited(_loadMessageReactions());
    unawaited(_loadTtsRate());
    unawaited(_loadZenMode());
    unawaited(_loadHapticsPreference());
    _pendingJumpMessageId = widget.controller.takePendingJumpMessageId(
      widget.roomId,
    );
    if (cachedMsgs.isNotEmpty) {
      _lastSeenLatestMsgId = cachedMsgs.last.id;
      if (widget.initialApprovalId == null &&
          _pendingJumpMessageId == null &&
          _firstUnreadMsgId == null &&
          widget.controller
              .unansweredMessageIdsForRoom(widget.roomId)
              .isEmpty) {
        _scrollToBottom(animate: false, settlePasses: 4);
      }
    }
    _openAndLoadRoom(widget.roomId);
  }

  void _onComposerTextChanged() {
    if (_suppressDraftListener) return;
    _userTypedBeforeDraftLoad = true;
    _scheduleDraftSave();
  }

  Future<void> _restoreDraft() async {
    final targetRoomId = widget.roomId;
    final key = _draftStorageKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString(key) ?? '';
      if (!mounted || widget.roomId != targetRoomId || saved.isEmpty) return;
      if (_userTypedBeforeDraftLoad || _textCtrl.text.isNotEmpty) return;
      _lastPersistedDraft = saved;
      _suppressDraftListener = true;
      _textCtrl.value = TextEditingValue(
        text: saved,
        selection: TextSelection.collapsed(offset: saved.length),
      );
      _suppressDraftListener = false;
      setState(() {});
    } catch (_) {
      _suppressDraftListener = false;
    }
  }

  void _scheduleDraftSave() {
    _draftSaveTimer?.cancel();
    final draftText = _textCtrl.text;
    _draftSaveTimer = Timer(const Duration(milliseconds: 250), () {
      unawaited(_persistDraftNow(draftText));
    });
  }

  Future<void> _persistDraftNow(String value, {String? storageKey}) async {
    final key = storageKey ?? _draftStorageKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      if (value.trim().isEmpty) {
        if (_lastPersistedDraft.isNotEmpty || prefs.containsKey(key)) {
          await prefs.remove(key);
        }
        if (storageKey == null) _lastPersistedDraft = '';
      } else {
        await prefs.setString(key, value);
        if (storageKey == null) _lastPersistedDraft = value;
      }
    } catch (_) {}
  }

  void _clearDraftImmediately() {
    _draftSaveTimer?.cancel();
    _draftSaveTimer = null;
    _lastPersistedDraft = '';
    unawaited(_persistDraftNow(''));
  }

  GlobalKey _keyForMessage(int msgId) {
    return _messageItemKeys.putIfAbsent(msgId, () => GlobalKey());
  }

  List<int> _computeSearchMatches(List<TimelineMessage> timeline) {
    final q = _searchQuery.trim().toLowerCase();
    if (q.isEmpty) return const [];
    final out = <int>[];
    for (var i = 0; i < timeline.length; i++) {
      final m = timeline[i].primary;
      if (m.text.toLowerCase().contains(q) ||
          widget.controller.senderLabelFor(m).toLowerCase().contains(q)) {
        out.add(i);
      }
    }
    return out;
  }

  void _toggleSearch() {
    setState(() {
      _searchOpen = !_searchOpen;
      if (!_searchOpen) {
        _searchCtrl.clear();
        _searchQuery = '';
        _searchMatchIndex = 0;
      }
    });
    if (_searchOpen) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _searchFocusNode.requestFocus();
      });
    }
  }

  void _closeSearch() {
    if (!_searchOpen) return;
    _searchFocusNode.unfocus();
    setState(() {
      _searchOpen = false;
      _searchCtrl.clear();
      _searchQuery = '';
      _searchMatchIndex = 0;
    });
  }

  void _stepSearchMatch(
    int delta,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) {
    final matches = _computeSearchMatches(timeline);
    if (matches.isEmpty) return;
    final nextIdx =
        ((_searchMatchIndex + delta) % matches.length + matches.length) %
        matches.length;
    setState(() => _searchMatchIndex = nextIdx);
    final targetMsgId = timeline[matches[nextIdx]].primary.id;
    _jumpToMessageId(
      targetMsgId,
      timeline,
      leadingOffset: leadingOffset,
      totalItems: totalItems,
    );
  }

  void _jumpToMessageId(
    int messageId,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
    double alignment = 0.35,
    bool highlight = true,
    VoidCallback? onLanded,
  }) {
    final fullTimeline = widget.controller.timelineForRoom(widget.roomId);
    final lookupTimeline = fullTimeline.isNotEmpty ? fullTimeline : timeline;
    var fullIdx = -1;
    for (var i = 0; i < lookupTimeline.length; i++) {
      if (lookupTimeline[i].primary.id == messageId ||
          lookupTimeline[i].ids.contains(messageId)) {
        fullIdx = i;
        break;
      }
    }
    if (fullIdx < 0) return;
    final targetItem = lookupTimeline[fullIdx];
    final primaryId = targetItem.primary.id;
    final gen = ++_jumpGeneration;
    if (highlight) _highlightTimer?.cancel();

    // R10 #102: Auto-expand collapsed long message (>1200 chars) and expand
    // the visible chat window if target sits outside the latest N items.
    final needsLongExpand =
        targetItem.primary.text.trim().length > _kAutoCollapseCharLimit &&
        !_expandedLongMsgIds.contains(primaryId);
    final itemsFromEnd = lookupTimeline.length - fullIdx;
    final needsWindowExpand = itemsFromEnd > _chatWindowLimit;
    final nextWindowLimit = needsWindowExpand
        ? math.max(_chatWindowLimit, itemsFromEnd + 10)
        : _chatWindowLimit;

    setState(() {
      if (highlight) _highlightedMessageId = primaryId;
      if (needsLongExpand) {
        _expandedLongMsgIds.add(primaryId);
      }
      if (needsWindowExpand) {
        _chatWindowLimit = nextWindowLimit;
      }
    });
    if (highlight) {
      _highlightTimer = Timer(const Duration(milliseconds: 1200), () {
        if (mounted && _highlightedMessageId == primaryId) {
          setState(() => _highlightedMessageId = null);
        }
      });
    }

    void reveal(BuildContext target, Duration duration) {
      unawaited(
        Scrollable.ensureVisible(
          target,
          duration: duration,
          curve: Curves.easeOutCubic,
          alignment: alignment,
        ).then((_) {
          if (mounted && gen == _jumpGeneration) onLanded?.call();
        }),
      );
    }

    void startSeek() {
      if (!mounted || gen != _jumpGeneration) return;
      final effectiveTimeline = sliceChatWindow<TimelineMessage>(
        lookupTimeline,
        _chatWindowLimit,
      );
      var targetTimelineIdx = -1;
      for (var i = 0; i < effectiveTimeline.length; i++) {
        if (effectiveTimeline[i].primary.id == primaryId ||
            effectiveTimeline[i].ids.contains(messageId)) {
          targetTimelineIdx = i;
          break;
        }
      }
      if (targetTimelineIdx < 0) return;

      final ctx = _messageItemKeys[primaryId]?.currentContext;
      if (ctx != null) {
        reveal(ctx, const Duration(milliseconds: 240));
        return;
      }

      // Offscreen lazy ListView.builder fallback: bounded iterative binary/step
      // seek across post-frame callbacks so variable-height lists converge cleanly.
      if (!_scrollCtrl.hasClients) return;
      if (_scrollCtrl.position.maxScrollExtent <= 0) return;

      final loading = widget.controller.isLoadingRoom(widget.roomId);
      final hiddenOlder = lookupTimeline.length - effectiveTimeline.length;
      final showLoadOlder =
          !loading &&
          (hiddenOlder > 0 || widget.controller.hasMoreForRoom(widget.roomId));
      final effectiveLeadingOffset =
          (loading ? 1 : 0) + (showLoadOlder ? 1 : 0);
      final effectiveTotalItems = math.max(
        totalItems,
        effectiveLeadingOffset +
            effectiveTimeline.length +
            _optimisticMessages.length,
      );

      const maxIterations = 12;
      var lowPx = 0.0;
      var highPx = _scrollCtrl.position.maxScrollExtent;

      void seekStep(int step) {
        if (!mounted || gen != _jumpGeneration || !_scrollCtrl.hasClients) {
          return;
        }
        final mountedCtx = _messageItemKeys[primaryId]?.currentContext;
        if (mountedCtx != null) {
          reveal(mountedCtx, const Duration(milliseconds: 180));
          return;
        }
        if (step >= maxIterations) return;

        final pos = _scrollCtrl.position;
        final currentOffset = pos.pixels;
        final maxExtent = pos.maxScrollExtent;
        final viewport = pos.viewportDimension;
        if (maxExtent <= 0) return;

        lowPx = lowPx.clamp(0.0, maxExtent);
        highPx = highPx.clamp(0.0, maxExtent);

        final vpObj = pos.context.notificationContext?.findRenderObject();
        final vpBox = vpObj is RenderBox && vpObj.hasSize ? vpObj : null;

        var visibleMinIdx = -1;
        var visibleMaxIdx = -1;
        var mountedCount = 0;
        var mountedHeightSum = 0.0;
        for (var i = 0; i < effectiveTimeline.length; i++) {
          final itemCtx =
              _messageItemKeys[effectiveTimeline[i].primary.id]?.currentContext;
          if (itemCtx == null) continue;
          final ro = itemCtx.findRenderObject();
          if (ro is! RenderBox || !ro.hasSize || ro.size.height <= 0) continue;
          var keptAliveOffscreen = false;
          RenderObject? cursor = ro;
          while (cursor != null && cursor != vpBox) {
            final pd = cursor.parentData;
            if (pd is SliverMultiBoxAdaptorParentData) {
              keptAliveOffscreen = pd.keptAlive;
              break;
            }
            cursor = cursor.parent;
          }
          if (keptAliveOffscreen) continue;
          if (vpBox != null) {
            final top = ro.localToGlobal(Offset.zero, ancestor: vpBox).dy;
            final bottom = top + ro.size.height;
            if (bottom < -viewport || top > vpBox.size.height + viewport) {
              continue;
            }
          }
          if (visibleMinIdx == -1) visibleMinIdx = i;
          visibleMaxIdx = i;
          mountedHeightSum += ro.size.height;
          mountedCount++;
        }

        final avgItemHeight = mountedCount > 0
            ? (mountedHeightSum / mountedCount)
            : (viewport > 0 ? viewport / 6.0 : 80.0);

        double nextOffset;
        if (visibleMinIdx == -1) {
          final listIdx = effectiveLeadingOffset + targetTimelineIdx;
          final denom = (effectiveTotalItems - 1).clamp(1, 1000000);
          nextOffset = ((listIdx / denom) * maxExtent).clamp(0.0, maxExtent);
        } else if (targetTimelineIdx < visibleMinIdx) {
          highPx = math.min(highPx, currentOffset);
          if (highPx <= lowPx + 1.0) {
            lowPx = 0.0;
          }
          final itemsAway = visibleMinIdx - targetTimelineIdx;
          if (step == 0 && visibleMinIdx > 0) {
            nextOffset = ((targetTimelineIdx / visibleMinIdx) * currentOffset)
                .clamp(lowPx, highPx);
          } else if (itemsAway <= math.max(mountedCount, 4)) {
            final stepPx = math.max(viewport * 0.7, itemsAway * avgItemHeight);
            nextOffset = (currentOffset - stepPx).clamp(lowPx, highPx);
          } else if (highPx - lowPx < viewport * 0.5) {
            lowPx = 0.0;
            final stepPx = math.max(viewport * 0.85, itemsAway * avgItemHeight);
            nextOffset = (currentOffset - stepPx).clamp(0.0, maxExtent);
          } else {
            nextOffset = (lowPx + highPx) / 2.0;
          }
          if ((nextOffset - currentOffset).abs() < 1.0) {
            lowPx = 0.0;
            final stepPx = math.max(viewport * 0.85, avgItemHeight);
            nextOffset = (currentOffset - stepPx).clamp(0.0, maxExtent);
          }
        } else if (targetTimelineIdx > visibleMaxIdx) {
          lowPx = math.max(lowPx, currentOffset);
          if (lowPx >= highPx - 1.0) {
            highPx = maxExtent;
          }
          final itemsAway = targetTimelineIdx - visibleMaxIdx;
          if (step == 0 && visibleMaxIdx < effectiveTimeline.length - 1) {
            final frac =
                (targetTimelineIdx - visibleMaxIdx) /
                (effectiveTimeline.length - 1 - visibleMaxIdx);
            nextOffset = (currentOffset + frac * (maxExtent - currentOffset))
                .clamp(lowPx, highPx);
          } else if (itemsAway <= math.max(mountedCount, 4)) {
            final stepPx = math.max(viewport * 0.7, itemsAway * avgItemHeight);
            nextOffset = (currentOffset + stepPx).clamp(lowPx, highPx);
          } else if (highPx - lowPx < viewport * 0.5) {
            highPx = maxExtent;
            final stepPx = math.max(viewport * 0.85, itemsAway * avgItemHeight);
            nextOffset = (currentOffset + stepPx).clamp(0.0, maxExtent);
          } else {
            nextOffset = (lowPx + highPx) / 2.0;
          }
          if ((nextOffset - currentOffset).abs() < 1.0) {
            highPx = maxExtent;
            final stepPx = math.max(viewport * 0.85, avgItemHeight);
            nextOffset = (currentOffset + stepPx).clamp(0.0, maxExtent);
          }
        } else {
          return;
        }

        if ((nextOffset - currentOffset).abs() < 0.5) return;
        _scrollCtrl.jumpTo(nextOffset);
        WidgetsBinding.instance.addPostFrameCallback((_) => seekStep(step + 1));
      }

      seekStep(0);
    }

    if (needsWindowExpand || needsLongExpand) {
      WidgetsBinding.instance.addPostFrameCallback((_) => startSeek());
    } else {
      startSeek();
    }
  }

  Future<void> _retryConnection() async {
    if (widget.controller.activeHub != null) {
      await widget.controller.connectActiveHub();
      if (mounted) {
        await widget.controller.loadRoomInitial(widget.roomId);
      }
    } else {
      await widget.controller.refresh();
    }
  }

  @override
  void didUpdateWidget(covariant ChatRoomScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller.removeListener(_onStateChanged);
      if (oldWidget.controller.currentlyOpenRoomId == oldWidget.roomId) {
        Future<void>.microtask(() {
          if (oldWidget.controller.currentlyOpenRoomId == oldWidget.roomId) {
            oldWidget.controller.setOpenRoom(null);
          }
        });
      }
      widget.controller.addListener(_onStateChanged);
      _chatDensity = _parseChatDensity(widget.controller.chatDensity);
    }
    if (oldWidget.roomId != widget.roomId ||
        oldWidget.controller != widget.controller) {
      _draftSaveTimer?.cancel();
      _draftSaveTimer = null;
      final oldKey =
          'peers_bridge.draft.${oldWidget.controller.activeHub?.id ?? 'default'}.${oldWidget.roomId}';
      unawaited(_persistDraftNow(_textCtrl.text, storageKey: oldKey));
      _suppressDraftListener = true;
      _textCtrl.clear();
      _suppressDraftListener = false;
      _userTypedBeforeDraftLoad = false;
      _lastPersistedDraft = '';
      _optimisticMessages.clear();
      _replyTo = null;
      _mentionIds.clear();
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
      _starredMsgIds = {};
      _roomGoal = '';
      _roomGoalExpanded = false;
      _roomGoalDismissed = false;
      _loadedRoomGoalStorageKey = '';
      _roomGoalLoadSeq++;
      _expandedLongMsgIds.clear();
      _msgReactions = {};
      _loadedReactionsStorageKey = '';
      _reactionsLoadSeq++;
      _roomLoadError = null;
      _chatWindowLimit = _kDefaultChatWindowSize;
      _isSelectionMode = false;
      _selectedMsgIds.clear();
      _searchOpen = false;
      _searchCtrl.clear();
      _searchQuery = '';
      _searchMatchIndex = 0;
      _highlightTimer?.cancel();
      _highlightTimer = null;
      _highlightedMessageId = null;
      _jumpGeneration++;
      _roomOpenGeneration++;
      _didAutoJumpUnansweredForRoom = null;
      _didAutoJumpUnreadForRoom = null;
      _landedAtUnreadDivider = false;
      _unansweredJumpIndex = 0;
      _hasFocusedUnanswered = false;
      _didInitialApprovalFocus = false;
      _didInitialHighlightJump = false;
      _approvalFocusInProgress = false;
      _messageItemKeys.clear();
      _stickyDateKey = '';
      _stickyDateIso = '';
      _stickyDateLabel = '';
      _stickyDateVisible = false;
      _stickySlotShift = 0;
      _stickyTopItem = null;
      _showScrollToBottom = false;
      _pendingNewCount = 0;
      _initialScrollDone = false;
      _lastSeenLatestMsgId = 0;

      // Snapshot new room's unread watermark BEFORE setOpenRoom clears it.
      _snapshotInitialUnreadWatermark(widget.roomId);
      unawaited(_restoreDraft());
      unawaited(_loadStarredMessages());
      unawaited(_loadRoomGoal());
      unawaited(_loadMessageReactions());
      unawaited(_loadHapticsPreference());
      _pendingJumpMessageId = widget.controller.takePendingJumpMessageId(
        widget.roomId,
      );
      final cachedMsgs = widget.controller.messagesForRoom(widget.roomId);
      if (cachedMsgs.isNotEmpty) {
        _lastSeenLatestMsgId = cachedMsgs.last.id;
        if (widget.initialApprovalId == null &&
            _pendingJumpMessageId == null &&
            _firstUnreadMsgId == null &&
            widget.controller
                .unansweredMessageIdsForRoom(widget.roomId)
                .isEmpty) {
          _scrollToBottom(animate: false, settlePasses: 4);
        }
      }
      _openAndLoadRoom(widget.roomId);
    } else {
      final jumpId = widget.controller.takePendingJumpMessageId(widget.roomId);
      if (jumpId != null) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted) return;
          _jumpToMessageIdInRoom(jumpId);
        });
      }
    }
  }

  @override
  void dispose() {
    _jumpGeneration++;
    _draftSaveTimer?.cancel();
    _draftSaveTimer = null;
    _highlightTimer?.cancel();
    _highlightTimer = null;
    _textCtrl.removeListener(_onComposerTextChanged);
    final finalDraft = _textCtrl.text;
    if (finalDraft != _lastPersistedDraft) {
      unawaited(_persistDraftNow(finalDraft));
    }
    _ttsPlaySeq++;
    if (_ttsSegmentDone != null && !_ttsSegmentDone!.isCompleted) {
      _ttsSegmentDone!.complete();
    }
    _ttsSegmentDone = null;
    _voiceSub?.cancel();
    unawaited(_cleanupLiveKitStt());
    if (_voiceActive || _voiceTranscribing) unawaited(_voice.stopStt());
    if (_speakingMsgId != null) unawaited(_voice.stopSpeak());
    widget.controller.removeListener(_onStateChanged);
    widget.controller.setOpenRoom(null);
    _scrollCtrl.removeListener(_onScroll);
    _searchFocusNode.dispose();
    _jobCards.dispose();
    _searchCtrl.dispose();
    _scrollCtrl.dispose();
    _textFocus.dispose();
    _textCtrl.dispose();
    super.dispose();
  }

  void _onVoiceEvent(VoiceEvent ev) {
    if (!mounted) return;
    switch (ev.kind) {
      case VoiceEventKind.state:
        if (ev.state == 'tts_done') {
          final segDone = _ttsSegmentDone;
          if (segDone != null && !segDone.isCompleted) {
            segDone.complete();
            break;
          }
          setState(() => _speakingMsgId = null);
          break;
        }
        if (ev.state == 'processing') {
          final s = AppStrings.of(context, widget.controller);
          setState(() {
            _voiceActive = false;
            _voiceTranscribing = true;
            _voiceStatus = ev.message.isNotEmpty
                ? ev.message
                : s.t('음성 변환 중…', 'Transcribing…');
          });
          break;
        }
        if (ev.state == 'idle') {
          setState(() {
            _voiceActive = false;
            _voiceTranscribing = false;
            _voiceActiveEngine = '';
            _voiceStatus = '';
          });
          break;
        }
        setState(() {
          _voiceActive = true;
          _voiceTranscribing = false;
          if (ev.message.isNotEmpty) {
            _voiceStatus = ev.message;
          }
        });
        break;
      case VoiceEventKind.transcript:
        final seg = ev.text.trim();
        if (seg.isEmpty) return;
        final prefix = _voiceBaseText.trimRight();
        final combined = prefix.isEmpty ? seg : '$prefix $seg';
        _textCtrl.value = TextEditingValue(
          text: combined,
          selection: TextSelection.collapsed(offset: combined.length),
        );
        if (ev.isFinal) {
          _voiceBaseText = combined;
          if (ev.engine == 'local' && _voiceTranscribing) {
            setState(() {
              _voiceTranscribing = false;
              if (!_voiceActive) _voiceStatus = '';
            });
          }
        }
        _syncComposerAutocompletes();
        break;
      case VoiceEventKind.error:
        setState(() {
          _voiceActive = false;
          _voiceTranscribing = false;
          _voiceActiveEngine = '';
          _voiceStatus = '';
        });
        if (ev.message.isNotEmpty) {
          final isPermError =
              ev.message.contains('권한') ||
              ev.message.toLowerCase().contains('permission');
          final s = AppStrings.of(context, widget.controller);
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              persist: false,
              content: Text(ev.message),
              action: isPermError
                  ? SnackBarAction(
                      label: s.t('권한 설정', 'Settings'),
                      onPressed: () =>
                          widget.controller.openAppDetailsSettings(),
                    )
                  : null,
            ),
          );
        }
        break;
    }
  }

  Future<void> _stopVoiceInput() async {
    final activeEng = _voiceActiveEngine;
    _voiceActiveEngine = '';
    if (activeEng == 'local') {
      final s = AppStrings.of(context, widget.controller);
      setState(() {
        _voiceActive = false;
        _voiceTranscribing = true;
        _voiceStatus = s.t('음성 변환 중…', 'Transcribing…');
      });
      final ok = await _voice.stopLocalStt();
      if (!ok && mounted) {
        setState(() {
          _voiceTranscribing = false;
          _voiceStatus = '';
        });
      }
      return;
    }
    if (activeEng == 'cloud') {
      final s = AppStrings.of(context, widget.controller);
      setState(() {
        _voiceActive = false;
        _voiceTranscribing = true;
        _voiceStatus = s.t(
          '⏳ 음성 변환 중 (${widget.controller.voiceConfig.shortLabel})…',
          '⏳ Transcribing (${widget.controller.voiceConfig.shortLabel})…',
        );
      });
      try {
        final path = await _voice.stopAudioRecording();
        if (path != null && path.isNotEmpty) {
          final file = File(path);
          if (file.existsSync()) {
            final bytes = file.readAsBytesSync();
            try {
              file.deleteSync();
            } catch (_) {}
            if (bytes.length >= 64) {
              final transcript = await widget.controller.transcribeAudioBytes(
                bytes,
                mimeType: 'audio/mp4',
                language: widget.controller.voiceConfig.language,
              );
              if (mounted) {
                if (transcript.isNotEmpty) {
                  final prefix = _voiceBaseText;
                  final sep = prefix.isNotEmpty && !prefix.endsWith(' ')
                      ? ' '
                      : '';
                  final combined = '$prefix$sep$transcript';
                  _voiceBaseText = combined;
                  _textCtrl.value = TextEditingValue(
                    text: combined,
                    selection: TextSelection.collapsed(offset: combined.length),
                  );
                } else {
                  ScaffoldMessenger.of(context).showSnackBar(
                    SnackBar(
                      content: Text(
                        s.t(
                          '음성이 인식되지 않았습니다. 다시 말씀해 주세요.',
                          'No speech detected. Please try again.',
                        ),
                      ),
                    ),
                  );
                }
              }
            }
          }
        }
      } catch (e) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(s.t('음성 변환 실패: $e', 'Transcription failed: $e')),
            ),
          );
        }
      } finally {
        if (mounted) {
          setState(() {
            _voiceTranscribing = false;
            _voiceStatus = '';
          });
        }
      }
      return;
    }

    if (_lkSttRoom != null || _voiceActiveEngine == 'livekit') {
      _voiceActiveEngine = '';
      setState(() {
        _voiceActive = false;
        _voiceStatus = '';
      });
      await _cleanupLiveKitStt();
      await _voice.stopStt();
      return;
    }

    setState(() {
      _voiceActive = false;
      _voiceStatus = '';
    });
    await _voice.stopStt();
  }

  Future<void> _cleanupLiveKitStt() async {
    final listener = _lkSttListener;
    final room = _lkSttRoom;
    _lkSttListener = null;
    _lkSttRoom = null;
    try {
      await listener?.dispose();
    } catch (_) {}
    if (room != null) {
      try {
        await room.localParticipant?.setMicrophoneEnabled(false);
      } catch (_) {}
      try {
        await room.disconnect();
      } catch (_) {}
      try {
        await room.dispose();
      } catch (_) {}
    }
  }

  Future<bool> _startNativeDartLiveKitStt(
    LiveKitVoiceToken tok,
    AppStrings s,
  ) async {
    await _cleanupLiveKitStt();
    try {
      final room = lk.Room(
        roomOptions: const lk.RoomOptions(
          defaultAudioCaptureOptions: lk.AudioCaptureOptions(
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          ),
        ),
      );
      final listener = room.createListener();
      _lkSttRoom = room;
      _lkSttListener = listener;

      listener.on<lk.DataReceivedEvent>((event) {
        if (!mounted || !_voiceActive || _voiceActiveEngine != 'livekit') {
          return;
        }
        if (event.topic != 'stt.transcript') return;
        try {
          final decoded = jsonDecode(
            utf8.decode(event.data, allowMalformed: true),
          );
          if (decoded is! Map<String, dynamic>) return;
          final type = (decoded['type'] ?? '').toString();
          if (type == 'ready') {
            setState(() {
              _voiceStatus = s.t(
                '듣는 중 · LiveKit Nova-3 (말한 뒤 완료 클릭)',
                'Listening · LiveKit Nova-3 (tap Done)',
              );
            });
            return;
          }
          final spoken = (decoded['text'] ?? '').toString().trim();
          if (spoken.isEmpty) return;
          final isFinal = decoded['is_final'] == true || type == 'final';
          final prefix = _voiceBaseText;
          final sep = prefix.isNotEmpty && !prefix.endsWith(' ') ? ' ' : '';
          final combined = '$prefix$sep$spoken';
          if (isFinal) {
            _voiceBaseText = combined;
          }
          _textCtrl.value = TextEditingValue(
            text: combined,
            selection: TextSelection.collapsed(offset: combined.length),
          );
        } catch (_) {}
      });

      listener.on<lk.RoomDisconnectedEvent>((_) {
        if (!mounted || _voiceActiveEngine != 'livekit') return;
        _voiceActiveEngine = '';
        setState(() {
          _voiceActive = false;
          _voiceStatus = '';
        });
      });

      await room.connect(tok.url, tok.token);
      if (!mounted || !_voiceActive) {
        await _cleanupLiveKitStt();
        return false;
      }
      await room.localParticipant?.setMicrophoneEnabled(true);
      if (!mounted || !_voiceActive) {
        await _cleanupLiveKitStt();
        return false;
      }
      setState(() {
        _voiceStatus = s.t(
          '듣는 중 · LiveKit Nova-3 (말한 뒤 완료 클릭)',
          'Listening · LiveKit Nova-3 (tap Done)',
        );
      });
      return true;
    } catch (_) {
      await _cleanupLiveKitStt();
      return false;
    }
  }

  Future<void> _startCloudAudioRecording(AppStrings s) async {
    _voiceActiveEngine = 'cloud';
    setState(() {
      _voiceActive = true;
      _voiceStatus = s.t(
        '녹음 중 · ${widget.controller.voiceConfig.shortLabel} (말한 뒤 완료 클릭)',
        'Recording · ${widget.controller.voiceConfig.shortLabel} (tap Done)',
      );
    });
    final ok = await _voice.startAudioRecording();
    if (!ok && mounted) {
      _voiceActiveEngine = '';
      setState(() {
        _voiceActive = false;
        _voiceStatus = '';
      });
    }
  }

  Future<void> _toggleVoiceInput() async {
    if (_voiceTranscribing) return;
    if (_voiceActive) {
      await _stopVoiceInput();
      return;
    }
    final s = AppStrings.of(context, widget.controller);
    if (!_voice.isSupported) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '현재 기기에서는 음성 입력을 지원하지 않습니다.',
              'Voice input is not supported on this device.',
            ),
          ),
        ),
      );
      return;
    }
    if (widget.controller.effectiveVoiceEngine != 'local' &&
        !widget.controller.voiceConfig.hasCloudStt &&
        widget.controller.client != null) {
      try {
        await widget.controller.refreshVoiceConfig();
      } catch (_) {}
      if (!mounted) return;
    }
    _voiceBaseText = _textCtrl.text.trimRight();
    final engine = widget.controller.effectiveVoiceEngine;
    if (engine == 'local') {
      _voiceActiveEngine = 'local';
      setState(() {
        _voiceActive = true;
        _voiceTranscribing = false;
        _voiceStatus = s.t(
          '듣는 중 · 로컬 AI (말한 뒤 완료 클릭)',
          'Listening · Local AI (tap Done)',
        );
      });
      final cfgLang = widget.controller.voiceConfig.language.trim();
      final localLang = cfgLang.contains('-')
          ? cfgLang
          : (cfgLang == 'en' || (cfgLang != 'ko' && s.languageCode == 'en')
                ? 'en-US'
                : 'ko-KR');
      final ok = await _voice.startLocalStt(language: localLang);
      if (!ok && mounted) {
        _voiceActiveEngine = 'device';
        setState(() {
          _voiceStatus = s.t('마이크 준비 중…', 'Preparing microphone…');
        });
        final devOk = await _voice.startDeviceStt(language: s.languageCode);
        if (!devOk && mounted) {
          _voiceActiveEngine = '';
          setState(() {
            _voiceActive = false;
            _voiceStatus = '';
          });
        }
      }
      return;
    }
    if (engine == 'cloud') {
      await _startCloudAudioRecording(s);
      return;
    }
    if (engine == 'livekit') {
      _voiceActiveEngine = 'livekit';
      setState(() {
        _voiceActive = true;
        _voiceStatus = s.t(
          'LiveKit Nova-3 연결 중…',
          'Connecting LiveKit Nova-3…',
        );
      });
      try {
        final tok = await widget.controller.requestLiveKitVoiceToken(
          language: widget.controller.voiceConfig.language,
          roomId: widget.roomId,
        );
        if (!mounted || !_voiceActive) return;
        // Try platform channel first (preserves test hooks), then real Dart
        // LiveKit WebRTC client (livekit_client) for native Android streaming.
        var ok = await _voice.startLiveKitStt(url: tok.url, token: tok.token);
        if (!ok && mounted && _voiceActive) {
          ok = await _startNativeDartLiveKitStt(tok, s);
        }
        if (!ok && mounted) {
          if (widget.controller.voiceConfig.directSttEnabled) {
            await _startCloudAudioRecording(s);
            return;
          }
          _voiceActiveEngine = 'device';
          setState(() {
            _voiceStatus = s.t('마이크 준비 중…', 'Preparing microphone…');
          });
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(
                s.t(
                  'LiveKit STT 연결에 실패해 기기 기본 음성 입력으로 전환합니다.',
                  'LiveKit STT unavailable — switching to device STT.',
                ),
              ),
            ),
          );
          final devOk = await _voice.startDeviceStt(language: s.languageCode);
          if (!devOk && mounted) {
            _voiceActiveEngine = '';
            setState(() {
              _voiceActive = false;
              _voiceStatus = '';
            });
          }
        }
      } catch (e) {
        if (!mounted) return;
        if (widget.controller.voiceConfig.directSttEnabled) {
          await _startCloudAudioRecording(s);
          return;
        }
        _voiceActiveEngine = '';
        setState(() {
          _voiceActive = false;
          _voiceStatus = '';
        });
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              s.t('LiveKit 음성 연결 실패: $e', 'LiveKit voice failed: $e'),
            ),
          ),
        );
      }
      return;
    }
    _voiceActiveEngine = 'device';
    setState(() {
      _voiceActive = true;
      _voiceStatus = s.t('마이크 준비 중…', 'Preparing microphone…');
    });
    final ok = await _voice.startDeviceStt(language: s.languageCode);
    if (!ok && mounted) {
      _voiceActiveEngine = '';
      setState(() {
        _voiceActive = false;
        _voiceStatus = '';
      });
    }
  }

  Future<void> _switchVoiceEngine() async {
    final hasCloud = widget.controller.voiceConfig.hasCloudStt;
    final hasLocal = widget.controller.isLocalSttReady;
    if (!hasCloud && !hasLocal) {
      await showVoiceSettingsSheet(context, widget.controller);
      return;
    }
    final cur = widget.controller.effectiveVoiceEngine;
    final next = cur == 'device' ? (hasCloud ? 'auto' : 'local') : 'device';
    final wasActive = _voiceActive;
    if (wasActive) await _stopVoiceInput();
    await widget.controller.setVoiceEnginePref(next);
    if (wasActive && mounted) {
      await _toggleVoiceInput();
    }
  }

  Future<Uint8List> _fetchTtsChunkCached(
    String chunkText, {
    required String language,
    required String peerId,
  }) async {
    final prov = widget.controller.voiceConfig.ttsProvider;
    final key = '$prov|$peerId|$language|$chunkText';
    final cached = _ttsChunkCache.remove(key);
    if (cached != null) {
      _ttsChunkCache[key] = cached;
      return cached;
    }
    final bytes = await widget.controller.synthesizeSpeechBytes(
      chunkText,
      language: language,
      peerId: peerId,
    );
    _ttsChunkCache[key] = bytes;
    if (_ttsChunkCache.length > 40) {
      _ttsChunkCache.remove(_ttsChunkCache.keys.first);
    }
    return bytes;
  }

  void _cancelActiveTtsSequence() {
    _ttsPlaySeq++;
    final segDone = _ttsSegmentDone;
    _ttsSegmentDone = null;
    if (segDone != null && !segDone.isCompleted) {
      segDone.complete();
    }
  }

  Future<void> _toggleSpeakMessage(ChatMessage m) async {
    if (_speakingMsgId == m.id) {
      _cancelActiveTtsSequence();
      await _voice.stopSpeak();
      if (mounted) setState(() => _speakingMsgId = null);
      return;
    }
    _cancelActiveTtsSequence();
    final seq = ++_ttsPlaySeq;
    if (widget.controller.voiceConfig.ttsEnabled &&
        widget.controller.voiceConfig.ttsProvider != 'device') {
      final chunks = splitChatTextForTts(m.text);
      if (chunks.isEmpty) return;
      if (mounted) setState(() => _speakingMsgId = m.id);
      try {
        final hasKorean = RegExp(r'[가-힣]').hasMatch(m.text);
        final ttsLang = hasKorean ? 'ko-KR' : 'en-US';
        var curFuture = _fetchTtsChunkCached(
          chunks.first,
          language: ttsLang,
          peerId: m.fromId,
        );
        for (var i = 0; i < chunks.length; i++) {
          final bytes = await curFuture;
          if (!mounted || seq != _ttsPlaySeq || _speakingMsgId != m.id) return;

          // Prefetch the next sentence immediately while current chunk plays.
          Future<({Uint8List? bytes, Object? err})>? nextFuture;
          if (i + 1 < chunks.length) {
            nextFuture =
                _fetchTtsChunkCached(
                      chunks[i + 1],
                      language: ttsLang,
                      peerId: m.fromId,
                    )
                    .then<({Uint8List? bytes, Object? err})>(
                      (b) => (bytes: b, err: null),
                    )
                    .catchError((Object e) => (bytes: null, err: e));
          }

          final tmpFile = File(
            '${Directory.systemTemp.path}/peers_tts_${DateTime.now().millisecondsSinceEpoch}_$i.mp3',
          );
          tmpFile.writeAsBytesSync(bytes);
          final isLast = i == chunks.length - 1;
          Completer<void>? segDone;
          if (!isLast) {
            segDone = Completer<void>();
            _ttsSegmentDone = segDone;
          } else {
            _ttsSegmentDone = null;
          }
          final played = await _voice.playAudioFile(tmpFile.path);
          if (!played) {
            _ttsSegmentDone = null;
            if (i == 0) {
              break; // Fall back to device TTS below.
            }
            if (mounted && seq == _ttsPlaySeq) {
              setState(() => _speakingMsgId = null);
            }
            return;
          }
          if (isLast) return;
          await segDone!.future;
          if (!mounted || seq != _ttsPlaySeq || _speakingMsgId != m.id) return;
          if (nextFuture != null) {
            final prefetched = await nextFuture;
            if (!mounted || seq != _ttsPlaySeq || _speakingMsgId != m.id) {
              return;
            }
            if (prefetched.err != null) throw prefetched.err!;
            curFuture = Future.value(prefetched.bytes!);
          }
        }
      } catch (e) {
        _ttsSegmentDone = null;
        if (!mounted || seq != _ttsPlaySeq) return;
        final s = AppStrings.of(context, widget.controller);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '클라우드 TTS 실패 (내장 TTS로 전환): $e',
                'Cloud TTS failed (using device TTS): $e',
              ),
            ),
          ),
        );
      }
      if (!mounted || seq != _ttsPlaySeq || _speakingMsgId != m.id) return;
    }
    final ok = await _voice.speak(m.text);
    if (mounted && seq == _ttsPlaySeq) {
      setState(() => _speakingMsgId = ok ? m.id : null);
      if (!ok) {
        final s = AppStrings.of(context, widget.controller);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '현재 기기에서 음성 읽기를 지원하지 않습니다.',
                'Text-to-speech is not supported on this device.',
              ),
            ),
          ),
        );
      }
    }
  }

  void _onStateChanged() {
    if (!mounted) return;
    final controllerDensity = _parseChatDensity(widget.controller.chatDensity);
    if (controllerDensity != _chatDensity) {
      setState(() => _chatDensity = controllerDensity);
    }
    if (_starredStorageKey != _loadedStarredStorageKey) {
      _starredMsgIds = {};
      unawaited(_loadStarredMessages());
    }
    if (_roomGoalStorageKey != _loadedRoomGoalStorageKey) {
      _roomGoal = '';
      _roomGoalExpanded = false;
      _roomGoalDismissed = false;
      unawaited(_loadRoomGoal());
    }
    if (_reactionsStorageKey != _loadedReactionsStorageKey) {
      _msgReactions = {};
      unawaited(_loadMessageReactions());
    }
    final msgs = widget.controller.messagesForRoom(widget.roomId);
    if (msgs.isNotEmpty && _roomLoadError != null) {
      _roomLoadError = null;
    }
    if (widget.controller.unansweredMessageIdsForRoom(widget.roomId).isEmpty) {
      _unansweredJumpIndex = 0;
      _hasFocusedUnanswered = false;
    }
    _captureInitialUnreadIfPending(widget.roomId, msgs);
    final latestId = msgs.isNotEmpty ? msgs.last.id : 0;
    if (latestId > _lastSeenLatestMsgId) {
      if (_lastSeenLatestMsgId > 0) {
        final newMsgs = msgs.where((m) => m.id > _lastSeenLatestMsgId).toList();
        if (_showScrollToBottom ||
            _isUserDragging ||
            _landedAtUnreadDivider) {
          // User is reading older messages (or actively dragging): keep the
          // new messages pending on the scroll-to-bottom badge instead of
          // snapping the viewport back down on every SSE tick.
          _pendingNewCount += newMsgs.isNotEmpty ? newMsgs.length : 1;
          _showScrollToBottom = true;
        } else if (_pendingJumpMessageId == null &&
            (_initialScrollDone || _firstUnreadMsgId == null)) {
          // While an unread room is still loading, leave the viewport for
          // the divider landing.
          _scrollToBottom();
        }
        if (widget.controller.autoReadTts) {
          final incomingBotMsgs = newMsgs.where(
            (m) =>
                !widget.controller.isMySender(m.fromId) &&
                m.text.trim().isNotEmpty,
          );
          if (incomingBotMsgs.isNotEmpty) {
            unawaited(_toggleSpeakMessage(incomingBotMsgs.last));
          }
        }
      }
      _lastSeenLatestMsgId = latestId;
    }
    setState(() {});
  }

  /// Notification listener for the message list: tracks whether the user is
  /// actively dragging (or flinging) the list so SSE-driven
  /// [_scrollToBottom] calls never interrupt the gesture.
  ///
  /// Only depth-0 notifications (the message list itself, not scrollables
  /// nested inside message bubbles) are considered.
  bool _handleChatListScrollNotification(ScrollNotification notification) {
    if (notification.depth != 0) return false;
    if (notification is ScrollStartNotification) {
      if (notification.dragDetails != null) _isUserDragging = true;
    } else if (notification is UserScrollNotification) {
      _isUserDragging = notification.direction != ScrollDirection.idle;
    } else if (notification is ScrollEndNotification) {
      _isUserDragging = false;
      _scheduleStickyDateSync();
    }
    return false;
  }

  void _onScroll() {
    if (!_scrollCtrl.hasClients) return;
    _scheduleStickyDateSync();
    final pos = _scrollCtrl.position;
    if (_initialScrollDone && !_autoLoadingOlder && pos.pixels <= 80) {
      final totalLoaded = widget.controller.timelineForRoom(widget.roomId).length;
      if (totalLoaded <= _chatWindowLimit) {
        unawaited(
          _autoLoadOlderFromTop(
            prevMaxExtent: pos.maxScrollExtent,
            prevPixels: pos.pixels,
          ),
        );
      }
    }
    final distFromBottom = pos.maxScrollExtent - pos.pixels;
    // Extent-aware threshold: short lists (maxScrollExtent below 140) would
    // never trip the old fixed 140px gate, so the scroll-to-bottom affordance
    // stayed hidden while SSE ticks kept snapping the viewport back down.
    // Only a user gesture releases the unread landing; the programmatic seek
    // passing near the bottom must not.
    if (_landedAtUnreadDivider && _isUserDragging && distFromBottom <= 24) {
      _landedAtUnreadDivider = false;
    }
    final awayThreshold = _landedAtUnreadDivider
        ? 8.0
        : pos.maxScrollExtent > 200
        ? 140.0
        : math.max(24.0, pos.maxScrollExtent * 0.25);
    final shouldShow = distFromBottom > awayThreshold;
    if (shouldShow != _showScrollToBottom) {
      setState(() {
        _showScrollToBottom = shouldShow;
        if (!shouldShow) _pendingNewCount = 0;
      });
    } else if (!shouldShow && _pendingNewCount > 0) {
      setState(() => _pendingNewCount = 0);
    }
  }

  /// Auto load-older from the top edge with an in-flight guard and scroll
  /// anchoring: after prepended messages rebuild the list, the offset is
  /// shifted by the exact extent growth so the message the user was reading
  /// stays on screen instead of jumping to older content.
  Future<void> _autoLoadOlderFromTop({
    required double prevMaxExtent,
    required double prevPixels,
  }) async {
    if (_autoLoadingOlder) return;
    _autoLoadingOlder = true;
    try {
      final prevCount = widget.controller.timelineForRoom(widget.roomId).length;
      await widget.controller.loadOlderRoomMessages(widget.roomId);
      if (!mounted) return;
      final added =
          widget.controller.timelineForRoom(widget.roomId).length - prevCount;
      if (added <= 0) return;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || !_scrollCtrl.hasClients) return;
        final pos = _scrollCtrl.position;
        final delta = pos.maxScrollExtent - prevMaxExtent;
        if (delta > 0) {
          final anchored = (prevPixels + delta).clamp(
            0.0,
            pos.maxScrollExtent,
          );
          if ((anchored - pos.pixels).abs() > 0.5) {
            _scrollCtrl.jumpTo(anchored);
          }
        }
      });
    } finally {
      _autoLoadingOlder = false;
    }
  }

  void _scrollToBottom({
    bool animate = true,
    int settlePasses = 1,
    bool markInitialDone = false,
  }) {
    if (_isUserDragging) {
      // The user is actively driving the list: never interrupt the drag with
      // a jump or animation. New messages stay pending on the badge instead.
      if (markInitialDone) _initialScrollDone = true;
      return;
    }
    _landedAtUnreadDivider = false;
    if (_showScrollToBottom || _pendingNewCount > 0) {
      setState(() {
        _showScrollToBottom = false;
        _pendingNewCount = 0;
      });
    }
    void runPass(int remaining) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || !_scrollCtrl.hasClients) {
          if (markInitialDone) _initialScrollDone = true;
          return;
        }
        final target = _scrollCtrl.position.maxScrollExtent;
        if (animate && remaining <= 1) {
          _scrollCtrl
              .animateTo(
                target,
                duration: const Duration(milliseconds: 220),
                curve: Curves.easeOutCubic,
              )
              .then<void>((_) {
                // A lazy ListView only grows maxScrollExtent as trailing
                // items are laid out, so the animation above can land short
                // of the true bottom when the extent estimate was stale
                // (messages queued behind the badge sit beyond the trailing
                // cache until the viewport approaches them). Correct the
                // residue once. A user grab cancels the animation and
                // completes this future first, so never yank a list that is
                // being driven again.
                if (!mounted || !_scrollCtrl.hasClients) return;
                final pos = _scrollCtrl.position;
                final busy =
                    _isUserDragging || pos.isScrollingNotifier.value;
                if (!busy && pos.maxScrollExtent - pos.pixels > 1.0) {
                  _scrollCtrl.jumpTo(pos.maxScrollExtent);
                }
              });
          if (markInitialDone) _initialScrollDone = true;
          return;
        }
        final needsJump = (_scrollCtrl.offset - target).abs() > 1.0;
        if (needsJump) {
          _scrollCtrl.jumpTo(target);
        }
        if (remaining > 1 && needsJump) {
          runPass(remaining - 1);
        } else if (markInitialDone) {
          _initialScrollDone = true;
        }
      });
    }

    runPass(settlePasses < 1 ? 1 : settlePasses);
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    // H2: modern phones (360-480dp) use the compact AppBar; tablets/desktops
    // (>= 600dp, incl. Flutter's default 800x600 test viewport) keep the full
    // AppBar with every action button untouched.
    final isNarrow = MediaQuery.sizeOf(context).width < 600;
    // Voice-t2 LiveKit call gate: call actions stay disabled while the hub
    // has no LiveKit call server configured (no silent turn fallback).
    final voiceCallEnabled = widget.controller.isVoiceCallEnabled;
    final mutedTextAlpha = isDark ? 0.78 : 0.74;
    final rawMessages = widget.controller.messagesForRoom(widget.roomId);
    final fullTimeline = widget.controller.timelineForRoom(widget.roomId);
    final timeline = sliceChatWindow<TimelineMessage>(
      fullTimeline,
      _chatWindowLimit,
    );
    _watchJobs(timeline);
    final hiddenOlderCount = fullTimeline.length - timeline.length;
    final hasServerMore = widget.controller.hasMoreForRoom(widget.roomId);
    final repliesByParentId = _buildRepliesByParentId(fullTimeline);
    final selectedItems = _isSelectionMode
        ? fullTimeline
              .where((item) => _selectedMsgIds.contains(item.primary.id))
              .toList()
        : const <TimelineMessage>[];
    final typingPeers = widget.controller.typingPeersForRoom(widget.roomId);
    final pendingOutgoing = widget.controller.pendingOutgoingMessagesForRoom(
      widget.roomId,
    );
    final unansweredIds = widget.controller.unansweredMessageIdsForRoom(
      widget.roomId,
    );
    final pendingRoomApprovals = widget.controller.pendingApprovalsForRoom(
      widget.roomId,
    );
    final loading = widget.controller.isLoadingRoom(widget.roomId);
    final members = widget.controller.roomMembers(widget.roomId);
    final msgById = <int, ChatMessage>{for (final m in rawMessages) m.id: m};
    final canSend =
        !_sending &&
        (_textCtrl.text.trim().isNotEmpty || _pendingAttachments.isNotEmpty);

    final memberCount = widget.controller.roomMemberCount(widget.roomId);
    final isDirect = widget.roomId.startsWith('direct:');
    final isBotPair = widget.roomId.startsWith('peer:');
    final isHistory = widget.roomId == 'history';
    final isAll = widget.roomId == 'all';
    final isGroup = widget.roomId.startsWith('grp:');
    final isTaskTopic = widget.roomId.startsWith('task:');
    final taskTopic = isTaskTopic
        ? widget.controller.taskForRoom(widget.roomId)
        : null;
    final taskStatus = taskTopic?.status.trim().toLowerCase() ?? '';
    final isTaskDone = taskStatus == 'done' || taskStatus == 'completed';
    final taskStatusLabel = switch (taskStatus) {
      'review' => s.t('확인 대기', 'Review'),
      'in_progress' => s.t('진행 중', 'In progress'),
      'queued' => s.t('대기', 'Queued'),
      'done' || 'completed' => s.t('완료', 'Done'),
      'blocked' => s.t('보류', 'Blocked'),
      _ => '',
    };
    final rawRoomTitle = widget.controller.roomTitle(widget.roomId);
    // The assignment glyph in the AppBar already marks task topic rooms, so the
    // duplicated `📋` prefix is stripped from the title.
    final strippedRoomTitle = isTaskTopic
        ? rawRoomTitle.replaceFirst(RegExp(r'^📋\s*'), '').trim()
        : rawRoomTitle;
    final appBarTitle = strippedRoomTitle.isEmpty
        ? rawRoomTitle
        : strippedRoomTitle;
    final isHubBot = widget.roomId == 'direct:hubbot';
    final hubbot = isHubBot
        ? widget.controller.hubbot?.inRoom('direct:hubbot')
        : null;
    final isMulti = isGroup || isTaskTopic || isAll;
    final roomInfo = (isGroup || isTaskTopic)
        ? widget.controller.roomById(widget.roomId)
        : null;
    final isBotRelayGroup = roomInfo?.botRelay == true;
    final directPeer = isDirect
        ? widget.controller.peerById(widget.roomId.substring(7))
        : null;
    // Track M2: HubBot is a virtual peer, so the notify-mute bell resolves a
    // fallback PeerInfo from the controller's HubBot state so the control never
    // disappears on `direct:hubbot` (other AppBar actions keep using directPeer).
    final notifyPeer = isHubBot
        ? (directPeer ?? widget.controller.virtualHubBotPeer())
        : directPeer;
    // Topic/group rooms surface the virtual HubBot as an extra mentionable
    // member (`@허브봇` / `@hubbot`) without adding it to the raw peer list,
    // so member counts and summarize targets keep using [members].
    final topicHubBot = (isGroup || isTaskTopic)
        ? widget.controller.virtualHubBotPeer()
        : null;
    // Dedupe by id: HubBot-member `grp:` rooms already list it in [members].
    final mentionMembers = <PeerInfo>[
      ...members,
      if (topicHubBot != null && !members.any((p) => p.id == topicHubBot.id))
        topicHubBot,
    ];
    final mentionCandidates = _buildMentionCandidates(s, mentionMembers);
    final showSlashPopup =
        !isHistory &&
        mentionCandidates.isEmpty &&
        (_slashStart >= 0 || _slashManualOpen);
    final slashCandidates = showSlashPopup
        ? _filteredSlashMacros()
        : const <_SlashMacro>[];

    final String subtitleText;
    final Color subtitleColor;
    if (isHistory) {
      subtitleText = s.t(
        '모든 대화방 통합 기록 (읽기 전용)',
        'Unified feed across all rooms (read-only)',
      );
      subtitleColor = cs.onSurface.withValues(alpha: mutedTextAlpha);
    } else if (isBotPair) {
      subtitleText = s.t('봇끼리 대화', 'Bot-to-Bot Chat');
      subtitleColor = isDark ? AppColors.violet : const Color(0xFF5B21B6);
    } else if (isTaskTopic) {
      final onlineMembers = members.where((p) => p.isOnline && !p.muted).length;
      final busyMembers = members
          .where((p) => p.isOnline && (p.isWorking || p.isWaiting))
          .length;
      final taskIdNum = HubController.parseTaskRoomId(widget.roomId);
      final topicTag = taskIdNum != null
          ? s.t('업무 주제방 #$taskIdNum', 'Task topic #$taskIdNum')
          : s.t('업무 주제방', 'Task topic');
      final statusPart = members.isEmpty
          ? ''
          : busyMembers > 0
          ? ' · ${s.t('온라인 $onlineMembers명 · 활동중 $busyMembers명', '$onlineMembers online · $busyMembers active')}'
          : ' · ${s.t('담당 봇 ${members.length}명 (온라인 $onlineMembers)', '${members.length} assigned ($onlineMembers online)')}';
      final statusSuffix = taskStatusLabel.isEmpty
          ? ''
          : ' · $taskStatusLabel';
      subtitleText = '$topicTag$statusSuffix$statusPart';
      subtitleColor = busyMembers > 0
          ? (isDark ? AppColors.cyan : const Color(0xFF075985))
          : (isDark ? AppColors.amber : const Color(0xFFB45309));
    } else if (isAll) {
      final activeCount = widget.controller.workingBots.length;
      subtitleText = activeCount > 0
          ? s.t(
              '온라인 봇 ${widget.controller.onlineBots.length}명 · 작업중 $activeCount명',
              '${widget.controller.onlineBots.length} online · $activeCount working',
            )
          : s.t(
              '온라인 봇 ${widget.controller.onlineBots.length}명',
              '${widget.controller.onlineBots.length} online bot(s)',
            );
      subtitleColor = activeCount > 0
          ? (isDark ? AppColors.cyan : const Color(0xFF075985))
          : cs.onSurface.withValues(alpha: mutedTextAlpha);
    } else if (isHubBot) {
      final modeLabel = hubbot?.isAutonomous == true
          ? s.t('AI 자율', 'AI Autonomous')
          : s.t('기본 운영 모드', 'Built-in mode');
      final model = hubbot?.model.trim() ?? '';
      final base = hubbot != null && hubbot.isAutonomous && model.isNotEmpty
          ? '$modeLabel · $model'
          : modeLabel;
      if (hubbot?.isWorking == true) {
        final detail = hubbot!.activityDetail.trim();
        subtitleText = detail.isNotEmpty
            ? (detail.contains('작업 중') || detail.contains('Working')
                  ? detail
                  : s.t('작업 중 · $detail', 'Working · $detail'))
            : s.t('작업 중…', 'Working…');
        subtitleColor = isDark ? AppColors.cyan : const Color(0xFF075985);
      } else {
        subtitleText = base;
        subtitleColor = hubbot?.isAutonomous == true
            ? (isDark ? AppColors.teal : const Color(0xFF0F766E))
            : cs.onSurface.withValues(alpha: mutedTextAlpha);
      }
    } else if (isDirect && directPeer == null) {
      // Issue #208: proactive notices from senders that never registered a
      // peers row (external system threads, e.g. `teamd-hub`) open
      // `direct:<id>` rooms from the CEO inbox. Render those as read-only
      // notice threads instead of falling through to the group branch's
      // `온라인 0 / 0명` counter, which can never be non-zero.
      subtitleText = s.t(
        '외부 알림 · 미등록 발신자 (답장 불가)',
        'External notice · unregistered sender (no reply)',
      );
      subtitleColor = isDark ? AppColors.amber : const Color(0xFF92400E);
    } else if (directPeer != null) {
      if (directPeer.muted) {
        subtitleText = s.t('⏸ 일시정지됨', '⏸ Paused');
        subtitleColor = isDark ? AppColors.rose : const Color(0xFFBE123C);
      } else if (directPeer.isBackendDegraded) {
        subtitleText = s.t('API 끊김', 'API Degraded');
        subtitleColor = isDark ? AppColors.amber : const Color(0xFF92400E);
      } else if (typingPeers.any((t) => t.phase == 'working')) {
        subtitleText = s.t('작업 중', 'Working');
        subtitleColor = isDark ? AppColors.cyan : const Color(0xFF075985);
      } else if (directPeer.isOnline) {
        subtitleText = s.t('● 온라인', '● Online');
        subtitleColor = isDark
            ? AppColors.livePillText
            : const Color(0xFF065F46);
      } else {
        subtitleText = s.t('○ 오프라인 · 메시지 큐 대기', '○ Offline · Queued');
        subtitleColor = cs.onSurface.withValues(alpha: mutedTextAlpha);
      }
    } else {
      final onlineMembers = members.where((p) => p.isOnline && !p.muted).length;
      final busyMembers = members
          .where((p) => p.isOnline && (p.isWorking || p.isWaiting))
          .length;
      final botRelayPrefix = isBotRelayGroup
          ? s.t('봇 단톡 · ', 'Bot Group · ')
          : '';
      subtitleText = busyMembers > 0
          ? '$botRelayPrefix${s.t('온라인 $onlineMembers명 · 활동중 $busyMembers명', '$onlineMembers online · $busyMembers active')}'
          : '$botRelayPrefix${s.t('온라인 $onlineMembers / ${members.length}명', '$onlineMembers / ${members.length} online')}';
      subtitleColor = busyMembers > 0
          ? (isDark ? AppColors.cyan : const Color(0xFF075985))
          : (isBotRelayGroup
                ? (isDark ? AppColors.violet : const Color(0xFF5B21B6))
                : cs.onSurface.withValues(alpha: mutedTextAlpha));
    }

    final liveWorkItems = _collectLiveWorkItems(widget.controller, members);
    final hasInterruptibleBot =
        !isHistory &&
        (liveWorkItems.any((item) => !item.isSubAgent) ||
            typingPeers.isNotEmpty);
    // Avoid duplicating typing/working indicators in the chat list when the
    // top AppBar is already showing active work.
    final liveWorkKeys = <String>{for (final item in liveWorkItems) item.key};
    final liveWorkNames = <String>{for (final item in liveWorkItems) item.name};
    final filteredTyping = liveWorkItems.isNotEmpty
        ? typingPeers
              .where(
                (t) =>
                    !liveWorkKeys.contains('peer:${t.peer.id}') &&
                    !liveWorkNames.contains(t.name),
              )
              .toList()
        : typingPeers;
    final visibleTyping = filteredTyping.take(4).toList();
    final extraTypingCount = filteredTyping.length - visibleTyping.length;
    final hasTimelineOrTyping =
        timeline.isNotEmpty ||
        _optimisticMessages.isNotEmpty ||
        visibleTyping.isNotEmpty;

    final showLoadOlderBtn =
        !loading && (hiddenOlderCount > 0 || hasServerMore);
    final leadingOffset = (loading ? 1 : 0) + (showLoadOlderBtn ? 1 : 0);
    final totalListItems =
        leadingOffset +
        timeline.length +
        _optimisticMessages.length +
        visibleTyping.length +
        (extraTypingCount > 0 ? 1 : 0);
    _stickyTimeline = timeline;
    if (hasTimelineOrTyping) _scheduleStickyDateSync();

    final searchMatches = _searchOpen
        ? _computeSearchMatches(fullTimeline)
        : const <int>[];
    final activeSearchIdx = searchMatches.isEmpty
        ? 0
        : _searchMatchIndex.clamp(0, searchMatches.length - 1);
    final activeSearchMsgId = searchMatches.isNotEmpty
        ? fullTimeline[searchMatches[activeSearchIdx]].primary.id
        : null;
    final showReauthBanner =
        widget.controller.needsReauth &&
        widget.controller.activeHub != null &&
        !widget.controller.isDemoMode;
    final connState = widget.controller.connectionState;
    final showConnectionBanner =
        !showReauthBanner && connState != HubConnectionState.live;
    const showOverflowMenu = true;
    final compactActionConstraints = isNarrow
        ? const BoxConstraints(minWidth: 36, minHeight: 36)
        : null;

    // Muse-style Bot Inspector trigger: tapping the bot's title block (NOT
    // the avatar — `BotAvatarWidget.onTap` stays owned by the avatar picker)
    // opens the inspector sheet.
    final canOpenBotInspector = directPeer != null && !directPeer.isHuman;

    return PopScope(
      canPop: !_isSelectionMode,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop && _isSelectionMode) {
          _exitSelectionMode();
        }
      },
      child: Scaffold(
      backgroundColor: isDark ? AppColors.chatBgDark : AppColors.chatBgLight,
      appBar: _isSelectionMode
          ? _buildSelectionAppBar(
              s: s,
              isDark: isDark,
              timeline: fullTimeline,
              selectedItems: selectedItems,
            )
          : AppBar(
        backgroundColor: isDark
            ? AppColors.chatHeaderDark
            : AppColors.chatHeaderLight,
        // H2: reclaim title width on phones — tighten the leading back-button
        // slot (56 -> 44) and the leading/title gap (16 -> 4). Wide viewports
        // keep the Material defaults (null).
        leadingWidth: isNarrow ? 44 : null,
        titleSpacing: isNarrow ? 4 : null,
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(0.6),
          child: Container(
            height: 0.6,
            color: isDark
                ? Colors.white.withValues(alpha: 0.08)
                : Colors.black.withValues(alpha: 0.08),
          ),
        ),
        title: Row(
          children: [
            if (isHubBot) ...[
              BotAvatarWidget(
                key: const ValueKey('chat-appbar-hubbot-avatar'),
                peerId: 'hubbot',
                characterOverride: hubbotCharacterOverride(hubbot?.avatarId),
                colorOverride: hubbotColorOverride(hubbot?.avatarColor),
                // H2: 28dp avatar on phones so the title keeps more room.
                size: isNarrow ? 28 : 32,
                isOffline: hubbot?.online == false,
                slimeState: resolveBotSlimeState(
                  status: hubbot?.online == false
                      ? 'offline'
                      : (hubbot?.status ?? 'online'),
                  activity: hubbot?.activity,
                  isBusy: hubbot?.isWorking ?? false,
                ),
                animate: false,
                semanticLabel: s.t('허브봇 아바타', 'HubBot avatar'),
              ),
              const SizedBox(width: 8),
            ],
            if (!isHubBot && directPeer != null && !directPeer.isHuman) ...[
              BotAvatarWidget(
                key: ValueKey('chat-appbar-bot-avatar-${directPeer.id}'),
                peer: directPeer,
                // H2: 28dp avatar on phones so the title keeps more room.
                size: isNarrow ? 28 : 32,
                isOffline: !directPeer.isOnline,
                slimeState: resolveBotSlimeState(
                  status: directPeer.status,
                  activity: directPeer.activity,
                  isBusy: directPeer.isWorking,
                ),
                semanticLabel: s.t(
                  '${directPeer.label} 아바타 꾸미기',
                  'Customize ${directPeer.label} avatar',
                ),
                onTap: () => unawaited(
                  showBotAvatarPickerSheet(
                    context,
                    widget.controller,
                    directPeer,
                  ),
                ),
              ),
              const SizedBox(width: 4),
            ],
            Expanded(
              child: Semantics(
                button: canOpenBotInspector,
                label: canOpenBotInspector
                    ? s.t(
                        '${directPeer.label} 작업·예약 패널 열기',
                        'Open ${directPeer.label} Bot Inspector',
                      )
                    : null,
                child: InkWell(
                  // H2: 360px guardrail — the InkWell adds ZERO horizontal
                  // padding so `chat-appbar-room-title` keeps its full
                  // Expanded width (>=135dp on 360px phones), while
                  // ConstrainedBox(minHeight: 48) upgrades the whole title
                  // block into a >=48dp tall strict tap target.
                  key: canOpenBotInspector
                      ? const ValueKey('chat-appbar-bot-inspector-trigger')
                      : null,
                  onTap: canOpenBotInspector
                      ? () => unawaited(
                          _openBotInspectorSheet(directPeer.id),
                        )
                      : null,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(minHeight: 48),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                  Row(
                    children: [
                      // H2: the green status dot is redundant on phones — the
                      // subtitle right below already shows online/offline state.
                      if (directPeer != null && !isNarrow) ...[
                        Container(
                          width: 9,
                          height: 9,
                          margin: const EdgeInsets.only(right: 7),
                          decoration: BoxDecoration(
                            color: directPeer.muted
                                ? AppColors.rose
                                : directPeer.isOnline
                                ? AppColors.emerald
                                : Colors.transparent,
                            shape: BoxShape.circle,
                            border: !directPeer.isOnline && !directPeer.muted
                                ? Border.all(
                                    color: AppColors.darkMuted,
                                    width: 1.8,
                                  )
                                : null,
                            boxShadow: directPeer.isOnline && !directPeer.muted
                                ? [
                                    BoxShadow(
                                      color: AppColors.emerald.withValues(
                                        alpha: 0.55,
                                      ),
                                      blurRadius: 5,
                                    ),
                                  ]
                                : const [],
                          ),
                        ),
                      ] else if (isHubBot && hubbot?.online != false) ...[
                        // Subtle green `● Online` status dot for HubBot.
                        Container(
                          key: const ValueKey('chat-hubbot-online-dot'),
                          width: 8,
                          height: 8,
                          margin: const EdgeInsets.only(right: 6),
                          decoration: BoxDecoration(
                            color: AppColors.emerald,
                            shape: BoxShape.circle,
                            boxShadow: [
                              BoxShadow(
                                color: AppColors.emerald.withValues(alpha: 0.5),
                                blurRadius: 5,
                              ),
                            ],
                          ),
                        ),
                      ],
                      if (isTaskTopic) ...[
                        Icon(
                          Icons.assignment_outlined,
                          size: 17,
                          color: isDark
                              ? AppColors.amber
                              : const Color(0xFFB45309),
                        ),
                        const SizedBox(width: 6),
                      ],
                      Flexible(
                        child: Text(
                          isHubBot ? s.t('허브봇', 'HubBot') : appBarTitle,
                          key: const ValueKey('chat-appbar-room-title'),
                          maxLines: 1,
                          softWrap: false,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: isNarrow ? 15 : 16,
                            fontWeight: FontWeight.w700,
                            letterSpacing: -0.2,
                            color: directPeer != null && !directPeer.isOnline
                                ? cs.onSurface.withValues(alpha: mutedTextAlpha)
                                : null,
                          ),
                        ),
                      ),
                      // H2: memberCount is omitted on phones — the subtitle
                      // right below already shows online/total member counts.
                      if (!isNarrow && isMulti && memberCount > 0) ...[
                        const SizedBox(width: 6),
                        Text(
                          '$memberCount',
                          style: TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            color: cs.onSurface.withValues(
                              alpha: mutedTextAlpha,
                            ),
                          ),
                        ),
                      ],
                    ],
                  ),
                  if (directPeer != null &&
                      !directPeer.muted &&
                      directPeer.isBackendDegraded)
                    Row(
                      key: const ValueKey('chat-header-degraded-subtitle'),
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        KubaiDuoIcon(
                          KubaiIconName.warning,
                          size: 12,
                          color: subtitleColor,
                        ),
                        const SizedBox(width: 4),
                        Flexible(
                          child: Text(
                            subtitleText,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w600,
                              color: subtitleColor,
                            ),
                          ),
                        ),
                        if (isHubBot && hubbot?.isAutonomous == true)
                          _buildHubVoiceCallLink(
                            context,
                            s: s,
                            color: subtitleColor,
                            hubbot: hubbot!,
                            enabled: voiceCallEnabled,
                          ),
                      ],
                    )
                  else if (isHubBot)
                    Row(
                      children: [
                        Flexible(
                          child: InkWell(
                            key: (liveWorkItems.isNotEmpty ||
                                    hasInterruptibleBot)
                                ? const ValueKey(
                                    'chat-appbar-work-status-trigger',
                                  )
                                : null,
                            borderRadius: BorderRadius.circular(6),
                            onTap: (liveWorkItems.isNotEmpty ||
                                    hasInterruptibleBot)
                                ? () => unawaited(
                                    showModalBottomSheet<void>(
                                      context: context,
                                      isScrollControlled: true,
                                      backgroundColor: Colors.transparent,
                                      builder: (_) => _LiveWorkDetailSheet(
                                        controller: widget.controller,
                                        roomId: widget.roomId,
                                        interrupting: _interrupting,
                                        hasInterruptible: hasInterruptibleBot,
                                        onInterrupt: () =>
                                            _interruptWorkingBots(s),
                                      ),
                                    ),
                                  )
                                : null,
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                if (hubbot?.isWorking == true ||
                                    liveWorkItems.isNotEmpty) ...[
                                  SizedBox(
                                    width: 10,
                                    height: 10,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 1.7,
                                      valueColor: AlwaysStoppedAnimation<Color>(
                                        liveWorkItems.any((i) => i.isWaiting)
                                            ? AppColors.amber
                                            : (isDark
                                                  ? AppColors.teal
                                                  : AppColors.lightTeal),
                                      ),
                                    ),
                                  ),
                                  const SizedBox(width: 5),
                                ],
                                Flexible(
                                  child: Text(
                                    hubbot?.isWorking == true
                                        ? subtitleText
                                        : s.t('업무 대화', 'Work chat'),
                                    key: hubbot?.isWorking == true
                                        ? const ValueKey(
                                            'chat-hubbot-working-pill',
                                          )
                                        : null,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w500,
                                      color: subtitleColor,
                                    ),
                                  ),
                                ),
                                if (liveWorkItems.length > 1) ...[
                                  const SizedBox(width: 4),
                                  Container(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 4,
                                      vertical: 0.5,
                                    ),
                                    decoration: BoxDecoration(
                                      color: (isDark
                                              ? AppColors.teal
                                              : AppColors.lightTeal)
                                          .withValues(alpha: 0.16),
                                      borderRadius: BorderRadius.circular(999),
                                    ),
                                    child: Text(
                                      '+${liveWorkItems.length - 1}',
                                      style: TextStyle(
                                        fontSize: 9.5,
                                        fontWeight: FontWeight.w800,
                                        color: isDark
                                            ? AppColors.teal
                                            : AppColors.lightTeal,
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ),
                        if (hubbot?.isAutonomous == true)
                          _buildHubVoiceCallLink(
                            context,
                            s: s,
                            color: subtitleColor,
                            hubbot: hubbot!,
                            enabled: voiceCallEnabled,
                          ),
                      ],
                    )
                  else if (isBotPair || isBotRelayGroup)
                    // Bot pair / bot relay rooms lead their subtitle with the
                    // HubBot character icon (18dp) instead of the robot emoji.
                    InkWell(
                      key: (liveWorkItems.isNotEmpty || hasInterruptibleBot)
                          ? const ValueKey('chat-appbar-work-status-trigger')
                          : null,
                      borderRadius: BorderRadius.circular(6),
                      onTap: (liveWorkItems.isNotEmpty || hasInterruptibleBot)
                          ? () => unawaited(
                              showModalBottomSheet<void>(
                                context: context,
                                isScrollControlled: true,
                                backgroundColor: Colors.transparent,
                                builder: (_) => _LiveWorkDetailSheet(
                                  controller: widget.controller,
                                  roomId: widget.roomId,
                                  interrupting: _interrupting,
                                  hasInterruptible: hasInterruptibleBot,
                                  onInterrupt: () => _interruptWorkingBots(s),
                                ),
                              ),
                            )
                          : null,
                      child: Row(
                        key: const ValueKey('chat-appbar-room-subtitle-row'),
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          if (liveWorkItems.isNotEmpty) ...[
                            SizedBox(
                              width: 10,
                              height: 10,
                              child: CircularProgressIndicator(
                                strokeWidth: 1.7,
                                valueColor: AlwaysStoppedAnimation<Color>(
                                  liveWorkItems.any((i) => i.isWaiting)
                                      ? AppColors.amber
                                      : (isDark
                                            ? AppColors.teal
                                            : AppColors.lightTeal),
                                ),
                              ),
                            ),
                            const SizedBox(width: 5),
                          ] else ...[
                            const BotAvatarWidget(
                              key: ValueKey('chat-appbar-hubbot-inline-icon'),
                              peerId: 'hubbot',
                              size: 18,
                              animate: false,
                            ),
                            const SizedBox(width: 5),
                          ],
                          Flexible(
                            child: Text(
                              subtitleText,
                              key: const ValueKey('chat-appbar-room-subtitle'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w500,
                                color: subtitleColor,
                              ),
                            ),
                          ),
                          if (liveWorkItems.length > 1) ...[
                            const SizedBox(width: 4),
                            Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 4,
                                vertical: 0.5,
                              ),
                              decoration: BoxDecoration(
                                color: (isDark
                                        ? AppColors.teal
                                        : AppColors.lightTeal)
                                    .withValues(alpha: 0.16),
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                '+${liveWorkItems.length - 1}',
                                style: TextStyle(
                                  fontSize: 9.5,
                                  fontWeight: FontWeight.w800,
                                  color: isDark
                                      ? AppColors.teal
                                      : AppColors.lightTeal,
                                ),
                              ),
                            ),
                          ],
                        ],
                      ),
                    )
                  else if (liveWorkItems.isNotEmpty || hasInterruptibleBot)
                    InkWell(
                      key: const ValueKey('chat-appbar-work-status-trigger'),
                      borderRadius: BorderRadius.circular(6),
                      onTap: () => unawaited(
                        showModalBottomSheet<void>(
                          context: context,
                          isScrollControlled: true,
                          backgroundColor: Colors.transparent,
                          builder: (_) => _LiveWorkDetailSheet(
                            controller: widget.controller,
                            roomId: widget.roomId,
                            interrupting: _interrupting,
                            hasInterruptible: hasInterruptibleBot,
                            onInterrupt: () => _interruptWorkingBots(s),
                          ),
                        ),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          SizedBox(
                            width: 10,
                            height: 10,
                            child: CircularProgressIndicator(
                              strokeWidth: 1.7,
                              valueColor: AlwaysStoppedAnimation<Color>(
                                liveWorkItems.any((i) => i.isWaiting)
                                    ? AppColors.amber
                                    : (isDark
                                          ? AppColors.teal
                                          : AppColors.lightTeal),
                              ),
                            ),
                          ),
                          const SizedBox(width: 5),
                          Flexible(
                            child: Text(
                              subtitleText,
                              key: const ValueKey('chat-appbar-room-subtitle'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w500,
                                color: subtitleColor,
                              ),
                            ),
                          ),
                          if (liveWorkItems.length > 1) ...[
                            const SizedBox(width: 4),
                            Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 4,
                                vertical: 0.5,
                              ),
                              decoration: BoxDecoration(
                                color: (isDark
                                        ? AppColors.teal
                                        : AppColors.lightTeal)
                                    .withValues(alpha: 0.16),
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                '+${liveWorkItems.length - 1}',
                                style: TextStyle(
                                  fontSize: 9.5,
                                  fontWeight: FontWeight.w800,
                                  color: isDark
                                      ? AppColors.teal
                                      : AppColors.lightTeal,
                                ),
                              ),
                            ),
                          ],
                        ],
                      ),
                    )
                  else
                    Text(
                      subtitleText,
                      key: const ValueKey('chat-appbar-room-subtitle'),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w500,
                        color: subtitleColor,
                      ),
                    ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
        actions: [
          if (isTaskTopic && !isTaskDone)
            IconButton(
              key: const ValueKey('room-appbar-complete-task'),
              visualDensity: VisualDensity.compact,
              constraints: compactActionConstraints,
              padding: isNarrow ? const EdgeInsets.all(6) : null,
              tooltip: s.t('업무 완료', 'Complete task'),
              onPressed: _taskConfirmBusy
                  ? null
                  : () {
                      // `taskForRoom` can be null mid-refresh on a task room,
                      // so the id falls back to the parsed `task:<id>`.
                      final taskId = taskTopic?.id ??
                          HubController.parseTaskRoomId(widget.roomId);
                      if (taskId != null) {
                        unawaited(
                          _toggleTaskRoomCompletion(
                            taskId,
                            markDone: true,
                            s: s,
                          ),
                        );
                      }
                    },
              icon: _taskConfirmBusy
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.check_circle_outline, size: 22),
            ),
          // Header diet: HubBot keeps ONLY 🔍 + ⋮ in the tray. Ops, settings,
          // voice call, TTS, refresh and Zen live in the single overflow menu.
          Semantics(
            button: true,
            label: _searchOpen
                ? s.t('검색 닫기', 'Close search')
                : s.t('대화 검색', 'Search messages'),
            child: IconButton(
              key: const Key('chat-search-toggle'),
              visualDensity: VisualDensity.compact,
              constraints: compactActionConstraints,
              padding: isNarrow ? const EdgeInsets.all(6) : null,
              tooltip: _searchOpen
                  ? s.t('검색 닫기', 'Close search')
                  : s.t('대화 검색', 'Search messages'),
              icon: Icon(
                _searchOpen ? Icons.search_off_rounded : Icons.search_rounded,
                size: 20,
                color: _searchOpen
                    ? (isDark ? AppColors.teal : const Color(0xFF0A534D))
                    : null,
              ),
              onPressed: () {
                if (_zenMode) {
                  unawaited(_setZenMode(false));
                }
                _toggleSearch();
              },
            ),
          ),
          // Header diet: the `🔔` bell opens the floating `알림 및 빠른 도구`
          // popover (needs-you alerts + 8 quick tools).
          if (isHubBot)
            Semantics(
              button: true,
              toggled: _quickToolsOpen,
              label: s.t('알림 및 빠른 도구', 'Alerts & quick tools'),
              child: IconButton(
                key: const ValueKey('chat-quick-tools-bell-btn'),
                visualDensity: VisualDensity.compact,
                constraints: compactActionConstraints,
                padding: isNarrow ? const EdgeInsets.all(6) : null,
                tooltip: s.t('알림 및 빠른 도구', 'Alerts & quick tools'),
                icon: Stack(
                  clipBehavior: Clip.none,
                  children: [
                    const KubaiDuoIcon(
                      KubaiIconName.bell,
                      size: 20,
                      compatIcon: Icons.notifications_none_rounded,
                    ),
                    if ((hubbot?.needsYouCount ?? 0) > 0)
                      Positioned(
                        right: 0,
                        top: 0,
                        child: Container(
                          key: const ValueKey('chat-quick-tools-bell-badge'),
                          width: 7,
                          height: 7,
                          decoration: const BoxDecoration(
                            color: AppColors.docBlue,
                            shape: BoxShape.circle,
                          ),
                        ),
                      ),
                  ],
                ),
                onPressed: _toggleQuickTools,
              ),
            ),
          // Dedicated HubBot reports browser (briefing / analysis / incident
          // documents). Subtle icon-only action; matches the 🔍 / 🔔 tray
          // density so the 360dp AppBar never overflows.
          if (isHubBot)
            Semantics(
              button: true,
              label: s.t('보고서', 'Reports'),
              child: IconButton(
                key: const Key('chat-hubbot-reports-btn'),
                visualDensity: VisualDensity.compact,
                constraints: compactActionConstraints,
                padding: isNarrow ? const EdgeInsets.all(6) : null,
                tooltip: s.t('보고서', 'Reports'),
                icon: const Icon(Icons.article_outlined, size: 20),
                onPressed: () {
                  unawaited(
                    showHubBotReportsListSheet(context, widget.controller),
                  );
                },
              ),
            ),
          // H2: phones (<600dp) hide the standalone Zen button from the AppBar
          // and expose the identical toggle via the `⋯` overflow menu
          // (`chat-zen-mode-menu-item`, shared `_toggleZenMode()` handler),
          // keeping Zen reachable in one tap while reclaiming 48dp of title.
          if (!isHubBot && !isNarrow)
            Semantics(
              button: true,
              toggled: _zenMode,
              label: _zenMode
                  ? s.t('집중 모드 해제', 'Exit Zen focus mode')
                  : s.t('집중 모드', 'Zen focus mode'),
              child: IconButton(
                key: const ValueKey('chat-zen-mode-btn'),
              constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
              style: IconButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              tooltip: _zenMode
                  ? s.t('집중 모드 해제', 'Exit Zen focus mode')
                  : s.t('집중 모드', 'Zen focus mode'),
              icon: Icon(
                _zenMode
                    ? Icons.fullscreen_exit_rounded
                    : Icons.self_improvement_rounded,
                size: 20,
                color: _zenMode
                    ? (isDark ? AppColors.teal : const Color(0xFF0A534D))
                    : (isDark ? AppColors.darkSoft : AppColors.lightText),
              ),
              onPressed: () => unawaited(_toggleZenMode()),
            ),
          ),
          if (!isNarrow && notifyPeer != null && !notifyPeer.isHuman)
            IconButton(
              key: const ValueKey('chat-notify-mute-btn'),
              visualDensity: VisualDensity.compact,
              tooltip: notifyPeer.notifyMuted
                  ? s.t('알림 켜기', 'Unmute alerts')
                  : s.t('알림 끄기', 'Mute alerts'),
              icon: KubaiDuoIcon(
                notifyPeer.notifyMuted
                    ? KubaiIconName.bellOff
                    : KubaiIconName.bell,
                size: 20,
                active: notifyPeer.notifyMuted,
                color: notifyPeer.notifyMuted
                    ? (isDark ? AppColors.amber : const Color(0xFFB45309))
                    : null,
                compatIcon: notifyPeer.notifyMuted
                    ? Icons.notifications_off_outlined
                    : Icons.notifications_outlined,
              ),
              onPressed: () => _toggleNotifyMute(s, notifyPeer),
            ),
          // Muse-style Bot Inspector: wide viewports keep a dedicated 48dp
          // icon button; phones (<600dp) intentionally route through the
          // tappable title block + `⋯` menu instead (zero AppBar tap debt).
          if (!isHubBot && !isNarrow && canOpenBotInspector)
            IconButton(
              key: const ValueKey('chat-bot-inspector-btn'),
              constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
              style: IconButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              tooltip: s.t('작업·예약 패널', 'Bot Inspector'),
              icon: const Icon(Icons.assignment_outlined, size: 20),
              onPressed: () =>
                  unawaited(_openBotInspectorSheet(directPeer.id)),
            ),
          if (!isHubBot && directPeer != null)
            IconButton(
              key: const ValueKey('chat-voice-call-btn'),
              visualDensity: isNarrow ? VisualDensity.compact : null,
              constraints: compactActionConstraints,
              padding: isNarrow ? const EdgeInsets.all(6) : null,
              tooltip: voiceCallEnabled
                  ? s.t('음성 통화', 'Voice Call')
                  : s.t(
                      'LiveKit 설정 필요 (통화 비활성화)',
                      'LiveKit setup required (calls disabled)',
                    ),
              icon: KubaiDuoIcon(
                KubaiIconName.phone,
                size: 20,
                color: voiceCallEnabled
                    ? null
                    : cs.onSurface.withValues(alpha: 0.38),
              ),
              onPressed: voiceCallEnabled
                  ? () {
                      Navigator.of(context).push(
                        MaterialPageRoute<void>(
                          builder: (_) => VoiceCallScreen(
                            controller: widget.controller,
                            peer: directPeer,
                            roomId: widget.roomId,
                            voiceService: widget.voiceService,
                          ),
                        ),
                      );
                    }
                  : null,
            ),
          if (!isHubBot && !isNarrow && !isHistory)
            IconButton(
              key: const ValueKey('chat-auto-read-tts-btn'),
              tooltip: widget.controller.autoReadTts
                  ? s.t('자동 읽기 켜짐 (탭하여 끄기)', 'Auto-Read ON (tap to disable)')
                  : s.t('새 봇 답장 자동 읽기', 'Auto-Read new bot replies'),
              icon: KubaiDuoIcon(
                KubaiIconName.sound,
                size: 20,
                active: widget.controller.autoReadTts,
                color: widget.controller.autoReadTts
                    ? (isDark ? AppColors.teal : AppColors.lightTeal)
                    : null,
              ),
              onPressed: () => _toggleAutoReadTts(s),
            ),
          if (!isHubBot && !isNarrow && isMulti)
            IconButton(
              key: const ValueKey('chat-summarize-btn'),
              tooltip: s.t('의견 정리', 'Summarize'),
              icon: const KubaiDuoIcon(KubaiIconName.list, size: 20),
              onPressed: () => _showSummarizeSheet(s, members, fullTimeline),
            ),
          if (!isHubBot && !isNarrow)
            IconButton(
              tooltip: s.t('새로고침', 'Refresh'),
              icon: const KubaiDuoIcon(KubaiIconName.refresh, size: 20),
              onPressed: () => widget.controller.loadRoomInitial(widget.roomId),
            ),
          if (showOverflowMenu)
            PopupMenuButton<String>(
              key: _roomMenuKey,
              // H2: tighten the `⋯` button on phones to match the compact
              // search/voice action buttons (36dp slot).
              padding: isNarrow
                  ? const EdgeInsets.symmetric(horizontal: 4)
                  : const EdgeInsets.all(8),
              constraints: isNarrow ? compactActionConstraints : null,
              style: isNarrow
                  ? IconButton.styleFrom(
                      minimumSize: const Size(36, 36),
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    )
                  : null,
              icon: SizedBox(
                key: const ValueKey('chat-room-menu-btn'),
                width: 24,
                height: 24,
                child: const KubaiDuoIcon(KubaiIconName.more, size: 20),
              ),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(AppRadius.md),
                side: BorderSide(
                  color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
                  width: 0.9,
                ),
              ),
              elevation: 6,
              tooltip: isGroup
                  ? s.t('방 설정', 'Room options')
                  : directPeer != null
                  ? s.t('봇 도구', 'Bot tools')
                  : s.t('더보기', 'More options'),
              onSelected: (value) {
                switch (value) {
                  case 'starred':
                    unawaited(
                      _openStarredMessagesSheet(
                        s,
                        fullTimeline,
                        leadingOffset: leadingOffset,
                        totalItems: totalListItems,
                      ),
                    );
                  case 'gallery':
                    unawaited(
                      _openRoomGallerySheet(
                        s,
                        fullTimeline,
                        leadingOffset: leadingOffset,
                        totalItems: totalListItems,
                      ),
                    );
                  case 'split_topic':
                    unawaited(_showSplitTopicRoomSheet(context));
                  case 'complete_task':
                    final completeId = taskTopic?.id ??
                        HubController.parseTaskRoomId(widget.roomId);
                    if (completeId != null) {
                      unawaited(
                        _toggleTaskRoomCompletion(
                          completeId,
                          markDone: true,
                          s: s,
                        ),
                      );
                    }
                  case 'reopen_task':
                    final reopenId = taskTopic?.id ??
                        HubController.parseTaskRoomId(widget.roomId);
                    if (reopenId != null) {
                      unawaited(
                        _toggleTaskRoomCompletion(
                          reopenId,
                          markDone: false,
                          s: s,
                        ),
                      );
                    }
                  case 'toggle_hide_task':
                    unawaited(_toggleHiddenTaskRoom(s));
                  case 'room_goal':
                    unawaited(_showRoomGoalDialog(s));
                  case 'copy_transcript':
                    unawaited(_copyRoomTranscript(s, fullTimeline));
                  case 'toggle_density':
                    unawaited(_toggleChatDensity());
                  case 'notify_mute':
                    if (notifyPeer != null) {
                      unawaited(_toggleNotifyMute(s, notifyPeer));
                    }
                  case 'auto_read_tts':
                    unawaited(_toggleAutoReadTts(s));
                  case 'hubbot_settings':
                    unawaited(
                      showHubBotSettingsSheet(context, widget.controller),
                    );
                  case 'hubbot_ops':
                    unawaited(showHubBotOpsSheet(context, widget.controller, onOpenRoom: _openRoomFromHubBotOps));
                  case 'voice_call':
                    if (!voiceCallEnabled) return;
                    final peer = hubbot?.toVirtualPeerInfo();
                    if (peer != null) {
                      unawaited(
                        Navigator.of(context).push(
                          MaterialPageRoute<void>(
                            builder: (_) => VoiceCallScreen(
                              controller: widget.controller,
                              peer: peer,
                              roomId: widget.roomId,
                              voiceService: widget.voiceService,
                            ),
                          ),
                        ),
                      );
                    }
                  case 'zen_mode':
                    unawaited(_toggleZenMode());
                  case 'summarize':
                    _showSummarizeSheet(s, members, fullTimeline);
                  case 'refresh':
                    unawaited(widget.controller.loadRoomInitial(widget.roomId));
                  case 'rename':
                    _showRenameRoomDialog(s);
                  case 'members':
                    _showEditMembersSheet(s);
                  case 'delete':
                    _confirmDeleteRoom(s);
                  case 'voice':
                    if (directPeer != null) {
                      unawaited(
                        showBotVoicePickerSheet(
                          context,
                          widget.controller,
                          directPeer,
                          voiceService: _voice,
                        ),
                      );
                    }
                  case 'avatar':
                    if (directPeer != null && !directPeer.isHuman) {
                      unawaited(
                        showBotAvatarPickerSheet(
                          context,
                          widget.controller,
                          directPeer,
                        ),
                      );
                    }
                  case 'bot_inspector':
                    if (directPeer != null && !directPeer.isHuman) {
                      unawaited(_openBotInspectorSheet(directPeer.id));
                    }
                  case 'mute':
                    if (directPeer != null) {
                      widget.controller.togglePeerMute(directPeer);
                    }
                  case 'invite':
                    if (directPeer != null) {
                      _showInviteToGroupSheet(s, directPeer);
                    }
                  case 'wake':
                    if (directPeer != null) {
                      _wakePeer(s, directPeer);
                    }
                }
              },
              itemBuilder: (_) {
                final items = <PopupMenuEntry<String>>[];
                final isCompact = _chatDensity == _ChatDensity.compact;
                final galleryCount = _extractRoomGalleryItems(
                  fullTimeline,
                  s,
                ).length;
                final accentColor = isDark
                    ? AppColors.teal
                    : AppColors.chatUnreadLight;
                final amberColor = isDark
                    ? AppColors.amber
                    : AppColors.amberLightText;
                if (isHubBot) {
                  // Header diet: every HubBot tool lives in this one menu.
                  items.addAll([
                    PopupMenuItem(
                      key: const ValueKey('chat-hubbot-settings-btn'),
                      value: 'hubbot_settings',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.tune,
                        color: accentColor,
                        label: s.t('허브봇 설정', 'HubBot settings'),
                      ),
                    ),
                    PopupMenuItem(
                      key: const ValueKey('chat-hubbot-ops-btn'),
                      value: 'hubbot_ops',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.board,
                        color: accentColor,
                        active: (hubbot?.needsYouCount ?? 0) > 0,
                        label: s.t(
                          '운영 보드 · 규칙/미션',
                          'Ops board · rules/missions',
                        ),
                      ),
                    ),
                    // Track M2: HubBot room keeps the alert toggle in the `⋯`
                    // menu on every viewport, just like regular bot rooms.
                    if (notifyPeer != null && !notifyPeer.isHuman)
                      PopupMenuItem(
                        key: const ValueKey('chat-notify-mute-menu-item'),
                        value: 'notify_mute',
                        child: KubaiPopupMenuRow(
                          icon: notifyPeer.notifyMuted
                              ? KubaiIconName.bell
                              : KubaiIconName.bellOff,
                          color: notifyPeer.notifyMuted
                              ? accentColor
                              : amberColor,
                          label: notifyPeer.notifyMuted
                              ? s.t('알림 켜기', 'Unmute alerts')
                              : s.t('알림 끄기', 'Mute alerts'),
                        ),
                      ),
                    if (hubbot != null && hubbot.isAutonomous)
                      PopupMenuItem(
                        key: const ValueKey('chat-voice-call-btn'),
                        value: 'voice_call',
                        enabled: voiceCallEnabled,
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.phone,
                          color: voiceCallEnabled
                              ? accentColor
                              : (isDark
                                    ? AppColors.darkMuted
                                    : AppColors.slateLightText),
                          label: s.t(
                            '음성 통화 (AI 자율)',
                            'Voice call (AI autonomous)',
                          ),
                        ),
                      ),
                    PopupMenuItem(
                      key: const ValueKey('chat-auto-read-tts-btn'),
                      value: 'auto_read_tts',
                      child: KubaiPopupMenuRow(
                        icon: widget.controller.autoReadTts
                            ? KubaiIconName.soundOff
                            : KubaiIconName.sound,
                        color: accentColor,
                        active: widget.controller.autoReadTts,
                        label: widget.controller.autoReadTts
                            ? s.t('음성 읽기 끄기', 'Disable read-aloud')
                            : s.t('음성 읽기 (TTS)', 'Read aloud (TTS)'),
                      ),
                    ),
                    PopupMenuItem(
                      key: const ValueKey('chat-zen-mode-menu-item'),
                      value: 'zen_mode',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.eye,
                        color: accentColor,
                        active: _zenMode,
                        label: _zenMode
                            ? s.t('집중 모드 해제', 'Exit Zen focus mode')
                            : s.t('집중 모드', 'Zen focus mode'),
                      ),
                    ),
                    PopupMenuItem(
                      key: const ValueKey('chat-refresh-menu-item'),
                      value: 'refresh',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.refresh,
                        color: accentColor,
                        label: s.t('새로고침', 'Refresh'),
                      ),
                    ),
                    const PopupMenuDivider(),
                  ]);
                }
                items.add(
                  PopupMenuItem(
                    key: const ValueKey('chat-menu-starred'),
                    value: 'starred',
                    child: KubaiPopupMenuRow(
                      icon: KubaiIconName.star,
                      color: amberColor,
                      active: _starredMsgIds.isNotEmpty,
                      label: s.t('저장된 메시지', 'Saved Messages'),
                      trailing: _starredMsgIds.isNotEmpty
                          ? Container(
                              key: const ValueKey('chat-menu-starred-badge'),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 2,
                              ),
                              decoration: BoxDecoration(
                                color: amberColor,
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                '${_starredMsgIds.length}',
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w800,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                  color: isDark
                                      ? AppColors.darkBg
                                      : Colors.white,
                                ),
                              ),
                            )
                          : null,
                    ),
                  ),
                );
                items.add(
                  PopupMenuItem(
                    key: const ValueKey('chat-room-gallery-action'),
                    value: 'gallery',
                    child: KubaiPopupMenuRow(
                      icon: KubaiIconName.folder,
                      color: accentColor,
                      active: galleryCount > 0,
                      label: s.t('미디어 · 파일 · 링크', 'Media, Files & Links'),
                      trailing: galleryCount > 0
                          ? Container(
                              key: const ValueKey('chat-room-gallery-badge'),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 2,
                              ),
                              decoration: BoxDecoration(
                                color: accentColor,
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                '$galleryCount',
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w800,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                  color: isDark
                                      ? AppColors.darkBg
                                      : Colors.white,
                                ),
                              ),
                            )
                          : null,
                    ),
                  ),
                );
                if (!isTaskTopic && !isHistory) {
                  items.add(
                    PopupMenuItem(
                      key: const ValueKey('chat-menu-split-topic'),
                      value: 'split_topic',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.board,
                        color: accentColor,
                        label: s.t('업무 주제로 분리', 'Split to Topic Room'),
                      ),
                    ),
                  );
                }
                if (isTaskTopic) {
                  if (!isTaskDone) {
                    items.add(
                      PopupMenuItem(
                        key: const ValueKey('room-menu-complete-task'),
                        value: 'complete_task',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.check,
                          color: accentColor,
                          compatIcon: Icons.check_circle_outline,
                          label: s.t('업무 완료', 'Complete task'),
                        ),
                      ),
                    );
                  } else {
                    items.add(
                      PopupMenuItem(
                        key: const ValueKey('room-menu-reopen-task'),
                        value: 'reopen_task',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.refresh,
                          color: accentColor,
                          compatIcon: Icons.replay_outlined,
                          label: s.t('업무 다시 열기', 'Reopen task'),
                        ),
                      ),
                    );
                  }
                }
                if (isTaskTopic &&
                    widget.controller.isCompletedTaskRoom(widget.roomId)) {
                  final hidden = widget.controller.isTaskRoomHidden(
                    widget.roomId,
                  );
                  items.add(
                    PopupMenuItem(
                      key: const ValueKey('room-menu-toggle-hide-task'),
                      value: 'toggle_hide_task',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.eye,
                        color: accentColor,
                        active: hidden,
                        label: hidden
                            ? s.t('목록에 다시 보이기', 'Show in list again')
                            : s.t('목록에서 숨기기', 'Hide from list'),
                      ),
                    ),
                  );
                }
                items.add(
                  PopupMenuItem(
                    key: const ValueKey('chat-room-goal-action'),
                    value: 'room_goal',
                    child: KubaiPopupMenuRow(
                      icon: KubaiIconName.pin,
                      color: accentColor,
                      label: s.t('방 목표 / 고정 메모', 'Room Goal'),
                    ),
                  ),
                );
                items.add(
                  PopupMenuItem(
                    key: const ValueKey('chat-copy-transcript-action'),
                    value: 'copy_transcript',
                    child: KubaiPopupMenuRow(
                      icon: KubaiIconName.export,
                      color: accentColor,
                      label: s.t('대화록 복사 (Markdown)', 'Copy Transcript'),
                    ),
                  ),
                );
                items.add(
                  PopupMenuItem(
                    key: const ValueKey('chat-menu-density'),
                    value: 'toggle_density',
                    child: KubaiPopupMenuRow(
                      icon: KubaiIconName.list,
                      color: accentColor,
                      active: isCompact,
                      label: isCompact
                          ? s.t('보통 보기', 'Comfortable')
                          : s.t('촘촘히 보기', 'Compact'),
                    ),
                  ),
                );
                if (isNarrow || isGroup || directPeer != null) {
                  items.add(const PopupMenuDivider());
                }
                if (isNarrow && !isHubBot) {
                  // H2: phones (<600dp) hide the standalone Zen AppBar button,
                  // so the identical toggle (same `zen_mode` value → same
                  // `_toggleZenMode()` handler) must also live here for
                  // non-HubBot rooms.
                  items.add(
                    PopupMenuItem(
                      key: const ValueKey('chat-zen-mode-menu-item'),
                      value: 'zen_mode',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.eye,
                        color: accentColor,
                        active: _zenMode,
                        label: _zenMode
                            ? s.t('집중 모드 해제', 'Exit Zen focus mode')
                            : s.t('집중 모드', 'Zen focus mode'),
                      ),
                    ),
                  );
                  // `!isHubBot` keeps this generic row from duplicating the
                  // HubBot menu entry above when a hub exposes a real peer row.
                  if (!isHubBot && directPeer != null && !directPeer.isHuman) {
                    items.add(
                      PopupMenuItem(
                        value: 'notify_mute',
                        child: KubaiPopupMenuRow(
                          icon: directPeer.notifyMuted
                              ? KubaiIconName.bell
                              : KubaiIconName.bellOff,
                          color: directPeer.notifyMuted
                              ? accentColor
                              : amberColor,
                          label: directPeer.notifyMuted
                              ? s.t('알림 켜기', 'Unmute alerts')
                              : s.t('알림 끄기', 'Mute alerts'),
                        ),
                      ),
                    );
                  }
                  if (!isHistory) {
                    items.add(
                      PopupMenuItem(
                        value: 'auto_read_tts',
                        child: KubaiPopupMenuRow(
                          icon: widget.controller.autoReadTts
                              ? KubaiIconName.soundOff
                              : KubaiIconName.sound,
                          color: accentColor,
                          active: widget.controller.autoReadTts,
                          label: widget.controller.autoReadTts
                              ? s.t('자동 읽기 끄기', 'Disable Auto-Read')
                              : s.t('자동 읽기 켜기', 'Enable Auto-Read'),
                        ),
                      ),
                    );
                  }
                  if (isMulti) {
                    items.add(
                      PopupMenuItem(
                        value: 'summarize',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.list,
                          color: accentColor,
                          label: s.t('의견 정리', 'Summarize'),
                        ),
                      ),
                    );
                  }
                  items.add(
                    PopupMenuItem(
                      value: 'refresh',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.refresh,
                        color: accentColor,
                        label: s.t('새로고침', 'Refresh'),
                      ),
                    ),
                  );
                  if (isGroup || directPeer != null) {
                    items.add(const PopupMenuDivider());
                  }
                }
                if (isGroup) {
                  items.addAll([
                    PopupMenuItem(
                      value: 'rename',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.edit,
                        color: accentColor,
                        // Preserve KO string asserted in chat_web_parity_test.dart
                        label: s.t('✏️ 방 이름 변경', 'Rename room'),
                      ),
                    ),
                    PopupMenuItem(
                      value: 'members',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.people,
                        color: accentColor,
                        label: s.t('멤버 편집', 'Edit members'),
                      ),
                    ),
                    PopupMenuItem(
                      value: 'delete',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.trash,
                        destructive: true,
                        // Preserve KO string asserted in chat_web_parity_test.dart
                        label: s.t('🗑️ 방 삭제', 'Delete room'),
                      ),
                    ),
                  ]);
                } else if (directPeer != null) {
                  final curVoice =
                      (directPeer.voiceLabel?.trim().isNotEmpty == true
                          ? directPeer.voiceLabel!.trim()
                          : directPeer.effectiveVoiceLabel?.trim()) ??
                      '';
                  items.addAll([
                    PopupMenuItem(
                      key: const ValueKey('chat-room-bot-voice-item'),
                      value: 'voice',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.mic,
                        color: accentColor,
                        label: curVoice.isNotEmpty
                            ? s.t(
                                '봇 목소리 설정 ($curVoice)',
                                'Bot Voice ($curVoice)',
                              )
                            : s.t('봇 목소리 설정', 'Bot Voice'),
                      ),
                    ),
                    if (!directPeer.isHuman)
                      PopupMenuItem(
                        key: const ValueKey('chat-room-bot-avatar-item'),
                        value: 'avatar',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.palette,
                          color: accentColor,
                          label: s.t('아바타 꾸미기', 'Customize Avatar'),
                        ),
                      ),
                    if (!directPeer.isHuman)
                      PopupMenuItem(
                        key: const ValueKey('chat-room-bot-inspector-item'),
                        value: 'bot_inspector',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.board,
                          color: accentColor,
                          label: s.t(
                            '작업·예약 패널 (Bot Inspector)',
                            'Bot Inspector',
                          ),
                        ),
                      ),
                    PopupMenuItem(
                      value: 'mute',
                      child: KubaiPopupMenuRow(
                        icon: directPeer.muted
                            ? KubaiIconName.play
                            : KubaiIconName.pause,
                        color: directPeer.muted ? accentColor : amberColor,
                        label: directPeer.muted
                            ? s.t('일시정지 해제', 'Resume bot')
                            : s.t('봇 일시정지', 'Pause bot'),
                      ),
                    ),
                    PopupMenuItem(
                      value: 'invite',
                      child: KubaiPopupMenuRow(
                        icon: KubaiIconName.people,
                        color: accentColor,
                        label: s.t('+ 그룹 초대', '+ Invite to Group'),
                      ),
                    ),
                    if (!directPeer.isOnline && directPeer.hasWakeHook)
                      PopupMenuItem(
                        value: 'wake',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.zap,
                          color: amberColor,
                          // Preserve KO string asserted in chat_web_parity_test.dart
                          label: s.t('⚡ 봇 깨우기', 'Wake bot'),
                        ),
                      ),
                  ]);
                }
                return items;
              },
            ),
        ],
      ),
      body: Stack(
        children: [
          Column(
        children: [
          if (showReauthBanner)
            Container(
              key: const ValueKey('chat-auth-expired-banner'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              color: isDark
                  ? AppColors.amber.withValues(alpha: 0.18)
                  : const Color(0xFFFFFBEB),
              child: Row(
                children: [
                  Icon(
                    Icons.lock_clock_outlined,
                    size: 16,
                    color: isDark
                        ? AppColors.amber
                        : const Color(0xFFB45309),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      s.t(
                        '허브 인증이 만료되었습니다. 다시 로그인하면 바로 전송됩니다.',
                        'Hub authentication expired. Sign in again to send.',
                      ),
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: isDark
                            ? AppColors.darkText
                            : const Color(0xFF92400E),
                      ),
                    ),
                  ),
                  TextButton(
                    key: const ValueKey('chat-auth-relogin-btn'),
                    style: TextButton.styleFrom(
                      foregroundColor: isDark
                          ? AppColors.amber
                          : const Color(0xFFB45309),
                      visualDensity: VisualDensity.compact,
                      padding: const EdgeInsets.symmetric(horizontal: 10),
                    ),
                    onPressed: () => _openReauthFromChat(
                      widget.controller.activeHub!,
                      widget.controller.lastAuthGate,
                    ),
                    child: Text(s.t('다시 로그인', 'Sign In')),
                  ),
                ],
              ),
            ),
          if (showConnectionBanner)
            _buildConnectionBanner(
              context,
              s: s,
              isDark: isDark,
              connState: connState,
            ),
          if (directPeer != null && directPeer.isBackendDegraded)
            _buildDegradedBanner(
              context,
              s: s,
              isDark: isDark,
              peer: directPeer,
            ),
          if (isHubBot && (hubbot?.needsYouCount ?? 0) > 0)
            _buildHubBotNeedsYouBanner(
              context,
              s: s,
              isDark: isDark,
              count: hubbot!.needsYouCount,
            ),
          if (!_zenMode && pendingRoomApprovals.isNotEmpty)
            _buildPendingApprovalsBar(
              context,
              s: s,
              isDark: isDark,
              approvals: pendingRoomApprovals,
            ),
          if (_zenMode)
            _buildZenIndicatorBar(context, s: s, isDark: isDark),
          if (unansweredIds.isNotEmpty && !_isSelectionMode)
            _buildUnansweredJumpBar(
              context,
              s: s,
              isDark: isDark,
              unansweredIds: unansweredIds,
            ),
          if (!_zenMode && _roomGoal.isNotEmpty && !_roomGoalDismissed)
            _buildRoomGoalBanner(context, s: s, isDark: isDark),
          if (!_zenMode && _searchOpen)
            _buildSearchBar(
              context,
              s: s,
              isDark: isDark,
              cs: cs,
              timeline: fullTimeline,
              searchMatches: searchMatches,
              activeSearchIdx: activeSearchIdx,
              leadingOffset: leadingOffset,
              totalListItems: totalListItems,
            ),
          if (loading && timeline.isEmpty)
            const LinearProgressIndicator(minHeight: 2),
          // 1:1 muted banner
          if (directPeer != null && directPeer.muted)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
              decoration: BoxDecoration(
                color: AppColors.rose.withValues(alpha: isDark ? 0.14 : 0.10),
                border: Border(
                  bottom: BorderSide(
                    color: AppColors.rose.withValues(alpha: 0.35),
                  ),
                ),
              ),
              child: Row(
                children: [
                  const Icon(
                    Icons.pause_circle_outline,
                    size: 16,
                    color: AppColors.rose,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      s.t(
                        '${directPeer.label} 일시정지 상태 — 송수신 차단됨',
                        '${directPeer.label} is paused — messaging blocked',
                      ),
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: AppColors.rose,
                      ),
                    ),
                  ),
                  TextButton(
                    style: TextButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                      minimumSize: const Size(0, 28),
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    ),
                    onPressed: () =>
                        widget.controller.togglePeerMute(directPeer),
                    child: Text(
                      s.t('재개', 'Resume'),
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          // Group / All-room live member status strip (tap chip to @mention)
          if (isMulti && mentionMembers.isNotEmpty)
            Container(
              height: (34 * MediaQuery.textScalerOf(context).scale(1.0)).clamp(
                34.0,
                48.0,
              ),
              decoration: BoxDecoration(
                color: isDark
                    ? AppColors.darkChrome.withValues(alpha: 0.85)
                    : AppColors.lightCard,
                border: Border(
                  bottom: BorderSide(
                    color: isDark
                        ? AppColors.darkBorderSubtle
                        : AppColors.lightBorder,
                    width: 0.6,
                  ),
                ),
              ),
              child: ListView.separated(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 4,
                ),
                itemCount: mentionMembers.length + (isAll ? 1 : 0),
                separatorBuilder: (_, _) => const SizedBox(width: 6),
                itemBuilder: (context, rawIdx) {
                  if (isAll && rawIdx == 0) {
                    return InkWell(
                      key: const ValueKey('all-scope-toggle'),
                      borderRadius: BorderRadius.circular(999),
                      onTap: () => setState(
                        () => _allIncludeOffline = !_allIncludeOffline,
                      ),
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 9,
                          vertical: 4,
                        ),
                        decoration: BoxDecoration(
                          color: _allIncludeOffline
                              ? AppColors.amber.withValues(alpha: 0.16)
                              : AppColors.teal.withValues(alpha: 0.14),
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(
                            color: _allIncludeOffline
                                ? (isDark
                                      ? AppColors.amber
                                      : const Color(0xFFB45309))
                                : AppColors.teal.withValues(alpha: 0.6),
                          ),
                        ),
                        child: Text(
                          _allIncludeOffline
                              ? s.t('대상: 전체', 'Scope: All')
                              : s.t('대상: 온라인만', 'Scope: Online'),
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w700,
                            color: _allIncludeOffline
                                ? (isDark
                                      ? AppColors.amber
                                      : const Color(0xFFB45309))
                                : (isDark
                                      ? AppColors.teal
                                      : const Color(0xFF0D5C55)),
                          ),
                        ),
                      ),
                    );
                  }
                  final idx = isAll ? rawIdx - 1 : rawIdx;
                  final bot = mentionMembers[idx];
                  final selected = _mentionIds.contains(bot.id);
                  final dotColor = bot.muted
                      ? AppColors.rose
                      : bot.isWaiting
                      ? AppColors.amber
                      : bot.isWorking
                      ? AppColors.cyan
                      : bot.isOnline
                      ? AppColors.emerald
                      : AppColors.darkMuted;
                  final statusSuffix = bot.muted
                      ? s.t(' · 일시정지', ' · Paused')
                      : bot.isWaiting
                      ? s.t(' · 승인대기', ' · Waiting')
                      : bot.isWorking
                      ? s.t(' · 작업중', ' · Working')
                      : '';
                  return InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: () {
                      setState(() {
                        if (selected) {
                          _mentionIds.remove(bot.id);
                        } else {
                          _mentionIds.add(bot.id);
                        }
                      });
                    },
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 9,
                        vertical: 4,
                      ),
                      decoration: BoxDecoration(
                        color: selected
                            ? (isDark
                                  ? AppColors.primaryBg
                                  : AppColors.lightTeal.withValues(alpha: 0.14))
                            : (isDark
                                  ? AppColors.darkCard
                                  : const Color(0xFFF1F5F9)),
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(
                          color: selected
                              ? AppColors.teal
                              : (isDark
                                    ? AppColors.darkBorder
                                    : AppColors.lightBorder),
                        ),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Container(
                            width: 7,
                            height: 7,
                            decoration: BoxDecoration(
                              color: dotColor,
                              shape: BoxShape.circle,
                            ),
                          ),
                          const SizedBox(width: 5),
                          Text(
                            '${selected ? '@' : ''}${bot.label}$statusSuffix',
                            style: TextStyle(
                              fontSize: 11.5,
                              fontWeight: selected
                                  ? FontWeight.w700
                                  : FontWeight.w500,
                              color: selected
                                  ? (isDark
                                        ? AppColors.primaryText
                                        : const Color(0xFF0D5C55))
                                  : (!bot.isOnline || bot.muted)
                                  ? cs.onSurface.withValues(
                                      alpha: mutedTextAlpha,
                                    )
                                  : cs.onSurface.withValues(alpha: 0.88),
                            ),
                          ),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
          if (hasTimelineOrTyping &&
              _stickyDateVisible &&
              _stickyDateLabel.isNotEmpty)
            _buildStickyDateSlot(
              context,
              s: s,
              isDark: isDark,
              timeline: timeline,
              leadingOffset: leadingOffset,
              totalListItems: totalListItems,
            ),
          Expanded(
            child: !hasTimelineOrTyping
                ? (loading
                      ? _ChatSkeletonList(
                          key: const ValueKey('chat-skeleton-list'),
                          isDark: isDark,
                          semanticLabel: s.t(
                            '대화를 불러오는 중…',
                            'Loading messages…',
                          ),
                        )
                      : _roomLoadError != null
                      ? _buildRoomErrorCard(context, s: s, isDark: isDark)
                      : Center(
                          child: Text(
                            s.t(
                              '아직 대화가 없습니다.\n아래에서 봇에게 첫 메시지를 보내보세요!',
                              'No messages yet.\nSend your first message below!',
                            ),
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              color: cs.onSurface.withValues(
                                alpha: mutedTextAlpha,
                              ),
                            ),
                          ),
                        ))
                : Stack(
                    children: [
                      NotificationListener<ScrollNotification>(
                        onNotification: _handleChatListScrollNotification,
                        child: ListView.builder(
                          key: _timelineViewportKey,
                          controller: _scrollCtrl,
                          physics: _timelinePhysics,
                          keyboardDismissBehavior:
                              ScrollViewKeyboardDismissBehavior.onDrag,
                          padding: const EdgeInsets.fromLTRB(12, 10, 12, 16),
                          itemCount: totalListItems,
                          itemBuilder: (context, idx) {
                            var cursor = idx;
                            if (loading) {
                              if (cursor == 0) {
                                return const Padding(
                                  padding: EdgeInsets.symmetric(vertical: 10),
                                  child: Center(
                                    child: SizedBox(
                                      width: 18,
                                      height: 18,
                                      child: CircularProgressIndicator(
                                        strokeWidth: 2,
                                      ),
                                    ),
                                  ),
                                );
                              }
                              cursor -= 1;
                            }
                            if (showLoadOlderBtn) {
                              if (cursor == 0) {
                                final loadLabel = hiddenOlderCount > 0
                                    ? s.t(
                                        '이전 메시지 더 보기 ($hiddenOlderCount개 숨김)',
                                        'Load older messages ($hiddenOlderCount hidden)',
                                      )
                                    : s.t('이전 메시지 불러오기', 'Load older messages');
                                final btnBg = isDark
                                    ? AppColors.darkCard
                                    : AppColors.lightCard;
                                final btnFg = isDark
                                    ? AppColors.teal
                                    : const Color(0xFF0A534D);
                                final btnBorder = isDark
                                    ? AppColors.darkBorder
                                    : AppColors.lightBorder;
                                return Padding(
                                  padding: const EdgeInsets.only(bottom: 10),
                                  child: Center(
                                    child: Semantics(
                                      button: true,
                                      label: loadLabel,
                                      child: Tooltip(
                                        message: loadLabel,
                                        child: OutlinedButton.icon(
                                          key: const ValueKey(
                                            'chat-load-older-btn',
                                          ),
                                          style: OutlinedButton.styleFrom(
                                            backgroundColor: btnBg,
                                            foregroundColor: btnFg,
                                            side: BorderSide(color: btnBorder),
                                            minimumSize: const Size(48, 48),
                                            visualDensity: VisualDensity.standard,
                                            tapTargetSize:
                                                MaterialTapTargetSize.padded,
                                            padding: const EdgeInsets.symmetric(
                                              horizontal: 14,
                                              vertical: 10,
                                            ),
                                          ),
                                          onPressed: () => unawaited(
                                            _expandChatWindowOrLoadOlder(
                                              hiddenOlderCount: hiddenOlderCount,
                                              hasServerMore: hasServerMore,
                                            ),
                                          ),
                                          icon: Icon(
                                            Icons.history_rounded,
                                            size: 17,
                                            color: btnFg,
                                          ),
                                          label: Text(
                                            loadLabel,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: TextStyle(
                                              fontSize: 12.5,
                                              fontWeight: FontWeight.w700,
                                              color: btnFg,
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                );
                              }
                              cursor -= 1;
                            }

                            if (cursor < timeline.length) {
                              return _withJobCards(
                                s,
                                timeline,
                                cursor,
                                _buildTimelineItem(
                                  context,
                                  s: s,
                                  timeline: timeline,
                                  index: cursor,
                                  msgById: msgById,
                                  repliesByParentId: repliesByParentId,
                                  isDark: isDark,
                                  isGroup: isGroup || isTaskTopic,
                                  leadingOffset: leadingOffset,
                                  totalListItems: totalListItems,
                                  activeSearchMsgId: activeSearchMsgId,
                                ),
                              );
                            }
                            cursor -= timeline.length;

                            if (cursor < _optimisticMessages.length) {
                              return _buildOptimisticBubble(
                                context,
                                s: s,
                                opt: _optimisticMessages[cursor],
                                isDark: isDark,
                              );
                            }
                            cursor -= _optimisticMessages.length;

                            if (cursor < visibleTyping.length) {
                              return _TypingIndicatorRow(
                                key: ValueKey(
                                  'typing-${visibleTyping[cursor].peer.id}',
                                ),
                                s: s,
                                status: visibleTyping[cursor],
                                monogram: _monogram(visibleTyping[cursor].name),
                              );
                            }

                            return _MoreTypingPill(
                              s: s,
                              count: extraTypingCount,
                            );
                          },
                        ),
                      ),
                      Positioned(
                        right: 14,
                        bottom: 14,
                        child: IgnorePointer(
                          ignoring: !_showScrollToBottom,
                          child: AnimatedOpacity(
                            opacity: _showScrollToBottom ? 1.0 : 0.0,
                            duration: const Duration(milliseconds: 160),
                            child: AnimatedScale(
                              scale: _showScrollToBottom ? 1.0 : 0.85,
                              duration: const Duration(milliseconds: 160),
                              child: Stack(
                                clipBehavior: Clip.none,
                                children: [
                                  Semantics(
                                    button: true,
                                    label: _pendingNewCount > 0
                                        ? s.t(
                                            '새 메시지 $_pendingNewCount개 · 맨 아래로 이동',
                                            '$_pendingNewCount new messages · Scroll to bottom',
                                          )
                                        : s.t('맨 아래로 이동', 'Scroll to bottom'),
                                    child: Tooltip(
                                      message: s.t(
                                        '맨 아래로 이동',
                                        'Scroll to bottom',
                                      ),
                                      child: Material(
                                        color: isDark
                                            ? AppColors.darkCard
                                            : Colors.white,
                                        elevation: 4,
                                        shadowColor: Colors.black.withValues(
                                          alpha: isDark ? 0.55 : 0.22,
                                        ),
                                        shape: CircleBorder(
                                          side: BorderSide(
                                            color: isDark
                                                ? AppColors.teal.withValues(
                                                    alpha: 0.45,
                                                  )
                                                : AppColors.lightBorder,
                                          ),
                                        ),
                                        child: InkWell(
                                          key: const ValueKey(
                                            'chat-scroll-to-bottom-btn',
                                          ),
                                          customBorder: const CircleBorder(),
                                          onTap: () =>
                                              _scrollToBottom(animate: true),
                                          child: SizedBox(
                                            width: 42,
                                            height: 42,
                                            child: Icon(
                                              Icons.keyboard_arrow_down_rounded,
                                              size: 26,
                                              color: isDark
                                                  ? AppColors.teal
                                                  : AppColors.chatUnreadLight,
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                  if (_pendingNewCount > 0)
                                    Positioned(
                                      top: -6,
                                      right: -4,
                                      child: Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 6,
                                          vertical: 1.5,
                                        ),
                                        decoration: BoxDecoration(
                                          color: AppColors.teal,
                                          borderRadius: BorderRadius.circular(
                                            999,
                                          ),
                                          border: Border.all(
                                            color: isDark
                                                ? AppColors.darkBg
                                                : Colors.white,
                                            width: 1.5,
                                          ),
                                        ),
                                        child: Text(
                                          _pendingNewCount > 99
                                              ? '99+'
                                              : '$_pendingNewCount',
                                          style: const TextStyle(
                                            fontSize: 10,
                                            fontWeight: FontWeight.w800,
                                            color: Color(0xFF042F2E),
                                          ),
                                        ),
                                      ),
                                    ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
          ),
          if (_speakingMsgId != null)
            _buildTtsMiniPlayer(
              context,
              s: s,
              isDark: isDark,
              msgById: msgById,
            ),
          if (_voiceActive || _voiceTranscribing)
            Container(
              decoration: BoxDecoration(
                color: isDark ? AppColors.darkCard : cs.surface,
                border: Border(
                  top: BorderSide(
                    color: _voiceTranscribing
                        ? (isDark ? AppColors.teal : AppColors.lightTeal)
                            .withValues(alpha: 0.45)
                        : AppColors.rose.withValues(alpha: 0.45),
                  ),
                ),
              ),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
              child: Row(
                children: [
                  if (_voiceTranscribing)
                    SizedBox(
                      width: 12,
                      height: 12,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: isDark ? AppColors.teal : AppColors.lightTeal,
                      ),
                    )
                  else
                    Container(
                      width: 8,
                      height: 8,
                      decoration: const BoxDecoration(
                        color: AppColors.rose,
                        shape: BoxShape.circle,
                      ),
                    ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      _voiceStatus.isNotEmpty
                          ? _voiceStatus
                          : (_voiceTranscribing
                                ? s.t('음성 변환 중…', 'Transcribing…')
                                : s.t(
                                    '듣는 중… (입력창 확인 후 전송)',
                                    'Listening… (review and send)',
                                  )),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                  const SizedBox(width: 6),
                  InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: _switchVoiceEngine,
                    child: Container(
                      key: const Key('chat-voice-engine-badge'),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 8,
                        vertical: 3,
                      ),
                      decoration: BoxDecoration(
                        color:
                            widget.controller.effectiveVoiceEngine != 'device'
                            ? AppColors.primaryBg
                            : (isDark
                                  ? AppColors.darkChrome
                                  : const Color(0xFFE2E8F0)),
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(
                          color:
                              widget.controller.effectiveVoiceEngine != 'device'
                              ? AppColors.primaryBorder
                              : AppColors.darkBorder,
                        ),
                      ),
                      child: Text(
                        widget.controller.effectiveVoiceEngine == 'local'
                            ? s.t('로컬 AI', 'Local AI')
                            : (widget.controller.effectiveVoiceEngine !=
                                      'device'
                                  ? widget.controller.voiceConfig.shortLabel
                                  : s.t('기본', 'Device')),
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color:
                              widget.controller.effectiveVoiceEngine != 'device'
                              ? AppColors.primaryText
                              : cs.onSurface.withValues(alpha: 0.8),
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 4),
                  IconButton(
                    tooltip: s.t('음성 설정', 'Voice Settings'),
                    visualDensity: VisualDensity.compact,
                    padding: EdgeInsets.zero,
                    constraints: const BoxConstraints(
                      minWidth: 28,
                      minHeight: 28,
                    ),
                    icon: const Icon(Icons.tune_rounded, size: 17),
                    onPressed: () =>
                        showVoiceSettingsSheet(context, widget.controller),
                  ),
                  const SizedBox(width: 4),
                  TextButton(
                    style: TextButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                      minimumSize: const Size(0, 26),
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    ),
                    onPressed: _voiceTranscribing ? null : _stopVoiceInput,
                    child: Text(
                      s.t('완료', 'Done'),
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          if (_isSelectionMode)
            _buildMultiSelectBar(
              s: s,
              isDark: isDark,
              selectedItems: selectedItems,
            )
          else if (isHistory)
            SafeArea(
              top: false,
              child: Container(
                key: const ValueKey('history-readonly-footer'),
                width: double.infinity,
                padding: const EdgeInsets.symmetric(
                  horizontal: 14,
                  vertical: 10,
                ),
                decoration: BoxDecoration(
                  color: isDark ? AppColors.darkChrome : AppColors.lightCard,
                  border: Border(
                    top: BorderSide(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                    ),
                  ),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        s.t('전체 대화기록 (읽기 전용)', 'All History (read-only)'),
                        style: TextStyle(
                          fontSize: 12.5,
                          color: cs.onSurface.withValues(alpha: 0.7),
                        ),
                      ),
                    ),
                    FilledButton.tonal(
                      key: const ValueKey('history-open-all-btn'),
                      onPressed: () {
                        _textFocus.unfocus();
                        Navigator.of(context).pushReplacement(
                          MaterialPageRoute(
                            builder: (_) => ChatRoomScreen(
                              controller: widget.controller,
                              roomId: 'all',
                            ),
                          ),
                        );
                      },
                      child: Text(
                        s.t('📢 전체 대화방으로', '📢 Open All Room'),
                        style: const TextStyle(fontSize: 12),
                      ),
                    ),
                  ],
                ),
              ),
            )
          else ...[
            if (pendingOutgoing.isNotEmpty)
              _buildPendingQueueBar(
                context,
                s: s,
                isDark: isDark,
                cs: cs,
                isMulti: isMulti,
                pendingOutgoing: pendingOutgoing,
              ),
            if (mentionCandidates.isNotEmpty)
              TextFieldTapRegion(
                child: Container(
                  key: const ValueKey('chat-mention-menu'),
                constraints: const BoxConstraints(maxHeight: 168),
                decoration: BoxDecoration(
                  color: isDark ? AppColors.darkCard : cs.surface,
                  border: Border(
                    top: BorderSide(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                    ),
                  ),
                ),
                child: ListView.separated(
                  shrinkWrap: true,
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  itemCount: mentionCandidates.length,
                  separatorBuilder: (_, _) => const Divider(height: 1),
                  itemBuilder: (ctx, i) {
                    final cand = mentionCandidates[i];
                    return ListTile(
                      dense: true,
                      visualDensity: VisualDensity.compact,
                      leading: CircleAvatar(
                        radius: 13,
                        backgroundColor: cand.isAll
                            ? AppColors.amber.withValues(alpha: 0.22)
                            : AppColors.avatarColorFor(
                                cand.peer?.id ?? cand.label,
                              ).withValues(alpha: 0.22),
                        child: Text(
                          cand.isAll ? '📢' : _monogram(cand.label),
                          style: const TextStyle(
                            fontSize: 10.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      title: Text(
                        '@${cand.label}',
                        style: const TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      trailing: Text(
                        cand.subtitle,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: cand.isAll
                              ? AppColors.amber
                              : (cand.peer?.isOnline == true
                                    ? AppColors.emerald
                                    : AppColors.darkMuted),
                        ),
                      ),
                      onTap: () => _insertMention(cand),
                    );
                  },
                ),
              ),
              ),
            if (showSlashPopup)
              TextFieldTapRegion(
                child: Container(
                  key: const ValueKey('chat-slash-menu'),
                constraints: const BoxConstraints(maxHeight: 240),
                decoration: BoxDecoration(
                  color: isDark ? AppColors.darkCard : AppColors.lightCard,
                  border: Border(
                    top: BorderSide(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                    ),
                  ),
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Padding(
                      padding: const EdgeInsets.fromLTRB(12, 2, 4, 2),
                      child: Row(
                        children: [
                          Expanded(
                            child: Text(
                              s.t('빠른 매크로', 'Quick Macros'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: isDark
                                    ? AppColors.darkSoft
                                    : AppColors.slateLightText,
                              ),
                            ),
                          ),
                          Semantics(
                            button: true,
                            toggled: _createTask,
                            label: s.t(
                              '업무 현황판에 자동 등록',
                              'Auto-create task on board',
                            ),
                            child: TextButton(
                              key: const Key('chat-slash-task-toggle'),
                              style: TextButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                visualDensity: VisualDensity.standard,
                                tapTargetSize: MaterialTapTargetSize.padded,
                                backgroundColor: _createTask
                                    ? AppColors.amber.withValues(
                                        alpha: isDark ? 0.18 : 0.14,
                                      )
                                    : null,
                                foregroundColor: _createTask
                                    ? AppColors.amberTextFor(
                                        Theme.of(context).brightness,
                                      )
                                    : (isDark
                                          ? AppColors.darkSoft
                                          : AppColors.slateLightText),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                ),
                              ),
                              onPressed: () =>
                                  setState(() => _createTask = !_createTask),
                              child: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(
                                    _createTask
                                        ? Icons.push_pin
                                        : Icons.push_pin_outlined,
                                    size: 15,
                                  ),
                                  const SizedBox(width: 4),
                                  Text(
                                    s.t('업무', 'Task'),
                                    style: const TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                          Semantics(
                            button: true,
                            label: s.t('매크로 관리', 'Manage Macros'),
                            child: TextButton(
                              key: const Key('chat-slash-manage-btn'),
                              style: TextButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                visualDensity: VisualDensity.standard,
                                tapTargetSize: MaterialTapTargetSize.padded,
                                foregroundColor: isDark
                                    ? AppColors.teal
                                    : AppColors.chatUnreadLight,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                ),
                              ),
                              onPressed: _openManageSlashMacrosSheet,
                              child: Text(
                                s.t('매크로 관리', 'Manage Macros'),
                                style: const TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                    const Divider(height: 1),
                    if (slashCandidates.isEmpty)
                      Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 8,
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                s.t(
                                  '일치하는 매크로가 없습니다.',
                                  'No matching macros found.',
                                ),
                                style: TextStyle(
                                  fontSize: 12.5,
                                  color: isDark
                                      ? AppColors.darkSoft
                                      : AppColors.slateLightText,
                                ),
                              ),
                            ),
                            TextButton(
                              style: TextButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                visualDensity: VisualDensity.standard,
                                foregroundColor: isDark
                                    ? AppColors.teal
                                    : AppColors.chatUnreadLight,
                              ),
                              onPressed: _openManageSlashMacrosSheet,
                              child: Text(s.t('새 매크로', 'New Macro')),
                            ),
                          ],
                        ),
                      )
                    else
                      Flexible(
                        child: ListView.separated(
                          shrinkWrap: true,
                          padding: const EdgeInsets.symmetric(vertical: 2),
                          itemCount: slashCandidates.length,
                          separatorBuilder: (_, _) => const Divider(height: 1),
                          itemBuilder: (ctx, i) {
                            final macro = slashCandidates[i];
                            final cmdLabel = macro.displayCommand(s);
                            final promptPreview = macro.displayPrompt(s);
                            return Semantics(
                              button: true,
                              label: '$cmdLabel $promptPreview',
                              child: InkWell(
                                key: ValueKey('slash-macro-${macro.id}'),
                                onTap: () => _insertSlashMacro(macro, s),
                                child: ConstrainedBox(
                                  constraints: const BoxConstraints(
                                    minHeight: 48,
                                  ),
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 12,
                                      vertical: 8,
                                    ),
                                    child: Row(
                                      children: [
                                        Text(
                                          cmdLabel,
                                          style: TextStyle(
                                            fontSize: 13,
                                            fontWeight: FontWeight.w700,
                                            color: isDark
                                                ? AppColors.teal
                                                : AppColors.chatUnreadLight,
                                          ),
                                        ),
                                        const SizedBox(width: 10),
                                        Expanded(
                                          child: Text(
                                            promptPreview,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: TextStyle(
                                              fontSize: 12.5,
                                              color: isDark
                                                  ? AppColors.darkSoft
                                                  : AppColors.slateLightText,
                                            ),
                                          ),
                                        ),
                                        if (!macro.isBuiltIn) ...[
                                          const SizedBox(width: 6),
                                          Container(
                                            padding: const EdgeInsets.symmetric(
                                              horizontal: 6,
                                              vertical: 2,
                                            ),
                                            decoration: BoxDecoration(
                                              color: isDark
                                                  ? AppColors.darkBg
                                                  : const Color(0xFFFFFBEB),
                                              borderRadius:
                                                  BorderRadius.circular(6),
                                              border: Border.all(
                                                color:
                                                    (isDark
                                                            ? AppColors.amber
                                                            : AppColors
                                                                  .amberLightText)
                                                        .withValues(
                                                          alpha: 0.45,
                                                        ),
                                              ),
                                            ),
                                            child: Text(
                                              s.t('사용자', 'Custom'),
                                              style: TextStyle(
                                                fontSize: 10.5,
                                                fontWeight: FontWeight.w700,
                                                color: isDark
                                                    ? AppColors.amber
                                                    : AppColors.amberLightText,
                                              ),
                                            ),
                                          ),
                                        ],
                                      ],
                                    ),
                                  ),
                                ),
                              ),
                            );
                          },
                        ),
                      ),
                  ],
                ),
              ),
              ),
            if (_replyTo != null)
              Builder(
                builder: (context) {
                  final replyTo = _replyTo!;
                  return TextFieldTapRegion(
                    child: ValueListenableBuilder<TextEditingValue>(
                      valueListenable: _textCtrl,
                      builder: (context, textVal, _) {
                        final replyPool = isAll
                            ? (_allIncludeOffline
                                  ? widget.controller.botPeers
                                  : widget.controller.onlineBots)
                            : members;
                        final autoTargetId = isMulti
                            ? widget.controller.resolveGroupReplyTarget(
                                widget.roomId,
                                replyToId: replyTo.id,
                                replyToSenderId: replyTo.fromId,
                                text: textVal.text,
                                mentionPeerIds: _mentionIds.toList(),
                                pool: replyPool,
                              )
                            : null;
                        final autoTargetLabel = autoTargetId != null
                            ? widget.controller.peerLabelById(autoTargetId)
                            : null;
                        return Container(
                          decoration: BoxDecoration(
                            color: isDark ? AppColors.darkCard : cs.surface,
                            border: Border(
                              top: BorderSide(
                                color: isDark
                                    ? AppColors.darkBorderSubtle
                                    : AppColors.lightBorder,
                              ),
                            ),
                          ),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 6,
                          ),
                          child: Row(
                            children: [
                              const Icon(
                                Icons.reply,
                                size: 16,
                                color: AppColors.teal,
                              ),
                              const SizedBox(width: 8),
                              Expanded(
                                child: Column(
                                  mainAxisSize: MainAxisSize.min,
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      '${widget.controller.senderLabelFor(replyTo)}: ${replyTo.text}',
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(fontSize: 12),
                                    ),
                                    if (autoTargetLabel != null) ...[
                                      const SizedBox(height: 1),
                                      Text(
                                        s.t(
                                          '→ $autoTargetLabel에게만 답장',
                                          '→ Replying to $autoTargetLabel',
                                        ),
                                        key: const Key(
                                          'chat-reply-auto-target',
                                        ),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 11,
                                          fontWeight: FontWeight.w600,
                                          color: isDark
                                              ? AppColors.chatUnreadDark
                                              : AppColors.chatUnreadLight,
                                        ),
                                      ),
                                    ],
                                  ],
                                ),
                              ),
                              IconButton(
                                visualDensity: VisualDensity.compact,
                                icon: const Icon(Icons.close, size: 16),
                                onPressed: () =>
                                    setState(() => _replyTo = null),
                              ),
                            ],
                          ),
                        );
                      },
                    ),
                  );
                },
              ),
            TextFieldTapRegion(
              child: SafeArea(
                top: false,
                child: Container(
                  // Floating pill composer (Concept 1/2): detached rounded
                  // surface with ambient shadow instead of a flat bottom bar.
                  key: const ValueKey('chat-composer-pill'),
                  margin: const EdgeInsets.fromLTRB(12, 6, 12, 10),
                  padding: const EdgeInsets.fromLTRB(8, 7, 8, 7),
                  decoration: BoxDecoration(
                    color: isDark ? AppColors.darkCard : Colors.white,
                    borderRadius: BorderRadius.circular(AppRadius.sheet),
                    border: Border.all(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                      width: 1,
                    ),
                    boxShadow: [
                      BoxShadow(
                        color: Colors.black.withValues(
                          alpha: isDark ? 0.28 : 0.08,
                        ),
                        blurRadius: 12,
                        offset: const Offset(0, 3),
                      ),
                    ],
                  ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    if (_pendingAttachments.isNotEmpty)
                      SizedBox(
                        height: 42,
                        child: SingleChildScrollView(
                          scrollDirection: Axis.horizontal,
                          padding: const EdgeInsets.only(bottom: 6),
                          child: Row(
                            children: [
                              for (
                                var index = 0;
                                index < _pendingAttachments.length;
                                index++
                              )
                                Padding(
                                  padding: const EdgeInsets.only(right: 6),
                                  child: InputChip(
                                    visualDensity: VisualDensity.compact,
                                    avatar: const Icon(
                                      Icons.insert_drive_file_outlined,
                                      size: 16,
                                    ),
                                    label: ConstrainedBox(
                                      constraints: const BoxConstraints(
                                        maxWidth: 150,
                                      ),
                                      child: Text(
                                        _pendingAttachments[index].name,
                                        overflow: TextOverflow.ellipsis,
                                      ),
                                    ),
                                    deleteIcon: const Icon(
                                      Icons.close,
                                      size: 16,
                                    ),
                                    onDeleted: _sending
                                        ? null
                                        : () => setState(
                                            () => _pendingAttachments.removeAt(
                                              index,
                                            ),
                                          ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        Semantics(
                          button: true,
                          label: s.t('사진·파일 첨부', 'Attach files'),
                          child: IconButton(
                            key: const Key('chat-attach-btn'),
                            tooltip: s.t('사진·파일 첨부', 'Attach files'),
                            visualDensity: VisualDensity.compact,
                            padding: const EdgeInsets.all(6),
                            constraints: const BoxConstraints(
                              minWidth: 40,
                              minHeight: 40,
                            ),
                            onPressed: _sending ? null : _addAttachments,
                            icon: Icon(
                              Icons.add_rounded,
                              size: 24,
                              color: cs.onSurface.withValues(alpha: 0.66),
                            ),
                          ),
                        ),
                        Expanded(
                          child: TextField(
                            controller: _textCtrl,
                            focusNode: _textFocus,
                            onTapOutside: (_) => _textFocus.unfocus(),
                            minLines: 1,
                            maxLines: 4,
                            textInputAction: TextInputAction.send,
                            onChanged: (_) => _syncComposerAutocompletes(),
                            onSubmitted: (_) => _send(),
                            decoration: InputDecoration(
                              hintText: _createTask
                                  ? s.t(
                                      '📌 업무로 보낼 지시 입력…',
                                      '📌 Enter task instruction…',
                                    )
                                  : _mentionIds.isNotEmpty
                                  ? s.t(
                                      '${_mentionIds.map(widget.controller.peerLabelById).join(', ')}에게 전송…',
                                      'Send to ${_mentionIds.map(widget.controller.peerLabelById).join(', ')}…',
                                    )
                                  : isTaskTopic
                                  ? s.t(
                                      '주제 대화방에 메시지 입력…',
                                      'Message task topic…',
                                    )
                                  : isBotPair
                                  ? s.t(
                                      '두 봇에게 개입/메시지 보내기…',
                                      'Message both bots…',
                                    )
                                  : s.t('메시지 입력…', 'Type a message…'),
                              hintMaxLines: 1,
                              isDense: true,
                              filled: true,
                              fillColor: isDark
                                  ? AppColors.darkPanel
                                  : AppColors.chatBgLight,
                              prefixIcon: _createTask
                                  ? Semantics(
                                      button: true,
                                      label: s.t(
                                        '업무 등록 모드 켜짐 — 탭하여 해제',
                                        'Task mode on — tap to turn off',
                                      ),
                                      child: Tooltip(
                                        message: s.t(
                                          '업무 등록 모드 켜짐 — 탭하여 해제',
                                          'Task mode on — tap to turn off',
                                        ),
                                        child: Material(
                                          type: MaterialType.transparency,
                                          child: InkWell(
                                            key: const Key(
                                              'chat-task-mode-prefix-btn',
                                            ),
                                            borderRadius:
                                                const BorderRadius.horizontal(
                                                  left: Radius.circular(
                                                    _kComposerFieldRadius,
                                                  ),
                                                ),
                                            onTap: () => setState(
                                              () => _createTask = false,
                                            ),
                                            child: ConstrainedBox(
                                              constraints:
                                                  const BoxConstraints(
                                                    minWidth: 32,
                                                    minHeight: 40,
                                                  ),
                                              child: Padding(
                                                padding: const EdgeInsets.only(
                                                  left: 6,
                                                  right: 2,
                                                ),
                                                child: Icon(
                                                  Icons.push_pin,
                                                  size: 16,
                                                  color: AppColors.amberTextFor(
                                                    Theme.of(
                                                      context,
                                                    ).brightness,
                                                  ),
                                                ),
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                    )
                                  : Semantics(
                                      button: true,
                                      label: s.t(
                                        '빠른 매크로 (/)',
                                        'Quick macros (/)',
                                      ),
                                      child: IconButton(
                                        key: const Key('chat-slash-btn'),
                                        tooltip: s.t(
                                          '빠른 매크로 (/)',
                                          'Quick macros (/)',
                                        ),
                                        visualDensity: VisualDensity.compact,
                                        constraints: const BoxConstraints(
                                          minWidth: 48,
                                          minHeight: 48,
                                        ),
                                        style: IconButton.styleFrom(
                                          minimumSize: const Size(48, 48),
                                          padding: EdgeInsets.zero,
                                          tapTargetSize:
                                              MaterialTapTargetSize.padded,
                                        ),
                                        onPressed: _sending
                                            ? null
                                            : _toggleSlashMenu,
                                        icon: Text(
                                          '/',
                                          style: TextStyle(
                                            fontSize: 15,
                                            fontWeight: FontWeight.w800,
                                            height: 1.0,
                                            color: showSlashPopup
                                                ? AppColors.docBlue
                                                : cs.onSurface.withValues(
                                                    alpha: 0.42,
                                                  ),
                                          ),
                                        ),
                                      ),
                                    ),
                              prefixIconConstraints: _createTask
                                  ? const BoxConstraints(
                                      minWidth: 28,
                                      minHeight: 28,
                                    )
                                  : const BoxConstraints(
                                      minWidth: 48,
                                      minHeight: 48,
                                    ),
                              suffixIcon: IconButton(
                                key: const ValueKey('voice-mic-btn'),
                                tooltip: s.t(
                                  '음성 입력 (입력창 확인 후 전송)',
                                  'Voice input (review before sending)',
                                ),
                                visualDensity: VisualDensity.compact,
                                constraints: const BoxConstraints(
                                  minWidth: 48,
                                  minHeight: 48,
                                ),
                                onPressed: _sending ? null : _toggleVoiceInput,
                                icon: Container(
                                  width: 30,
                                  height: 30,
                                  decoration: BoxDecoration(
                                    shape: BoxShape.circle,
                                    border: Border.all(
                                      color: _voiceActive
                                          ? AppColors.rose
                                          : (isDark
                                                ? AppColors.darkBorder
                                                : AppColors.lightBorder),
                                      width: 1,
                                    ),
                                  ),
                                  alignment: Alignment.center,
                                  child: Icon(
                                    _voiceActive
                                        ? Icons.stop_circle_rounded
                                        : Icons.mic_none_rounded,
                                    size: 18,
                                    color: _voiceActive
                                        ? AppColors.rose
                                        : (isDark
                                              ? AppColors.teal
                                              : AppColors.lightTeal),
                                  ),
                                ),
                              ),
                              border: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(
                                  _kComposerFieldRadius,
                                ),
                                borderSide: BorderSide(
                                  color: isDark
                                      ? Colors.white.withValues(alpha: 0.08)
                                      : Colors.black.withValues(alpha: 0.07),
                                ),
                              ),
                              enabledBorder: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(
                                  _kComposerFieldRadius,
                                ),
                                borderSide: BorderSide(
                                  color: isDark
                                      ? Colors.white.withValues(alpha: 0.08)
                                      : Colors.black.withValues(alpha: 0.07),
                                ),
                              ),
                              focusedBorder: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(
                                  _kComposerFieldRadius,
                                ),
                                borderSide: BorderSide(
                                  color: isDark
                                      ? AppColors.teal
                                      : AppColors.lightTeal,
                                  width: 1.3,
                                ),
                              ),
                              contentPadding: const EdgeInsets.fromLTRB(
                                12,
                                9,
                                4,
                                9,
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Builder(
                          builder: (context) {
                            // Prominent teal-mint circular send action.
                            // Light: dark teal ink on lightTeal keeps WCAG AA
                            // (white on #0D9488 is only 3.7:1). Dark: near-
                            // black ink on teal (#2DD4BF) is ~9:1.
                            final sendBg = isDark
                                ? AppColors.teal
                                : AppColors.lightTeal;
                            final sendFg = isDark
                                ? const Color(0xFF062320)
                                : Colors.white;
                            return Semantics(
                              button: true,
                              enabled: canSend,
                              label: s.t('메시지 전송', 'Send message'),
                              child: Tooltip(
                                message: s.t('메시지 전송', 'Send message'),
                                child: FilledButton(
                                  key: const ValueKey('chat-send-btn'),
                                  onPressed: canSend ? _send : null,
                                  style: FilledButton.styleFrom(
                                    backgroundColor: sendBg,
                                    foregroundColor: sendFg,
                                    disabledBackgroundColor: _sending
                                        ? sendBg
                                        : (isDark
                                              ? const Color(0xFF243044)
                                              : const Color(0xFFEDE8DF)),
                                    disabledForegroundColor: _sending
                                        ? sendFg
                                        : (isDark
                                              ? AppColors.darkMuted
                                              : const Color(0xFF9AA8BC)),
                                    shape: const CircleBorder(),
                                    padding: const EdgeInsets.all(12),
                                    minimumSize: const Size(44, 44),
                                  ),
                                  child: _sending
                                      ? SizedBox(
                                          width: 16,
                                          height: 16,
                                          child: CircularProgressIndicator(
                                            strokeWidth: 2,
                                            color: sendFg,
                                            valueColor:
                                                AlwaysStoppedAnimation<Color>(
                                                  sendFg,
                                                ),
                                          ),
                                        )
                                      : Icon(
                                          Icons.arrow_upward_rounded,
                                          size: 20,
                                          color: canSend ? sendFg : null,
                                        ),
                                ),
                              ),
                            );
                          },
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
            ),
          ],
          ],
          ),
          if (_quickToolsOpen) ...[
            // Outside-tap barrier behind the floating popover.
            Positioned.fill(
              child: Semantics(
                button: true,
                label: s.t(
                  '알림 및 빠른 도구 닫기',
                  'Close alerts and quick tools',
                ),
                child: GestureDetector(
                  key: const ValueKey('chat-quick-tools-barrier'),
                  behavior: HitTestBehavior.opaque,
                  onTap: _closeQuickTools,
                ),
              ),
            ),
            Positioned(
              top: 6,
              left: 12,
              right: 12,
              bottom: 6,
              child: Align(
                alignment: Alignment.topRight,
                child: _buildQuickToolsPopover(
                  context,
                  s: s,
                  isDark: isDark,
                  needsYou: hubbot?.needsYouCount ?? 0,
                  voicePeer: isHubBot
                      ? hubbot?.toVirtualPeerInfo()
                      : directPeer,
                ),
              ),
            ),
          ],
        ],
      ),
    ),
    );
  }
}

