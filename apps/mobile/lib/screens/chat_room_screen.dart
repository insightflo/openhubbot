import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:livekit_client/livekit_client.dart' as lk;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../services/hub_api_client.dart';
import '../services/media_viewer_service.dart';
import '../services/voice_service.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/chat_visual_blocks.dart';
import '../widgets/bot_avatar.dart';
import '../widgets/bot_voice_picker_sheet.dart';
import '../widgets/hub_auth_sheet.dart';
import '../widgets/hubbot_report_card.dart';
import '../widgets/kubai_icon.dart';
import '../widgets/kubai_menu.dart';
import '../widgets/link_safety_sheet.dart';
import '../widgets/rich_message_body.dart';
import '../widgets/typing_dots.dart';
import '../widgets/voice_settings_sheet.dart';
import 'board_tab.dart';
import 'hubbot_ops_sheet.dart';
import 'hubbot_settings_sheet.dart';
import 'voice_call_screen.dart';
part 'chat_room/chat_room_helpers.dart';
part 'chat_room/chat_room_sheets.dart';
part 'chat_room/chat_room_rich_cards.dart';

typedef PendingAttachmentPicker = Future<List<PendingAttachment>> Function();
typedef AttachmentLauncher = Future<bool> Function(Uri uri);

/// Soft, shared conversational geometry for every chat bubble variant
/// (regular, optimistic pending, typing indicator).
const Radius _kBubbleRadius = Radius.circular(AppRadius.bubble);
const Radius _kBubbleTailRadius = Radius.circular(AppRadius.bubbleTail);

/// Composer field is a stadium: `AppRadius.pill` keeps the sent/received pill
/// and the text input on the same geometry.
const double _kComposerFieldRadius = AppRadius.pill;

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

class _ChatRoomScreenState extends State<ChatRoomScreen> {
  final _textCtrl = TextEditingController();
  final _textFocus = FocusNode();
  final _scrollCtrl = ScrollController();
  final _searchCtrl = TextEditingController();
  final _searchFocusNode = FocusNode();

  static const int _maxAttachments = 5;
  static const String _slashMacrosStorageKey = 'peers_bridge.slashMacros';
  static const String _chatDensityStorageKey = 'peers_bridge.chatDensity';
  static final RegExp _slashTriggerRe = RegExp(
    r'(?:^|\n)(?:@\S+\s+)*(\/[^\s/]*)$',
  );
  static const List<_SlashMacro> _builtInSlashMacros = [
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
  int _jumpGeneration = 0;
  int? _pendingJumpMessageId;

  /// One-shot guard for [ChatRoomScreen.initialHighlightMessageId] jumps.
  bool _didInitialHighlightJump = false;
  int? _highlightedMessageId;
  Timer? _highlightTimer;
  String? _didAutoJumpUnansweredForRoom;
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

  // Rounds 6-10 UX state: auto-collapse >1200 chars, local reactions,
  // TTS mini-player rate, room load error, Zen focus mode, windowing, haptics.
  static const int _kAutoCollapseCharLimit = 1200;
  static const List<String> _kQuickReactionEmojis = ['✅', '👀', '🔥', '❓'];
  static const String _ttsRateStorageKey = 'peers_bridge.ttsRate';
  static const List<double> _kTtsRates = [1.0, 1.25, 1.5, 2.0];
  static const String _chatZenModeStorageKey = 'peers_bridge.chatZenMode';
  static const String _hapticsEnabledStorageKey = 'peers_bridge.hapticsEnabled';
  static const int _kDefaultChatWindowSize = 120;
  static const int _kChatWindowStep = 120;

  final Set<int> _expandedLongMsgIds = {};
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

  bool _isTimelineItemStarred(TimelineMessage item) {
    return _starredMsgIds.contains(item.primary.id) ||
        item.ids.any(_starredMsgIds.contains);
  }

  Future<void> _loadSlashMacros() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_slashMacrosStorageKey);
      if (raw == null || raw.trim().isEmpty) return;
      final decoded = jsonDecode(raw);
      if (decoded is! List) return;
      final loaded = <_SlashMacro>[];
      for (final entry in decoded) {
        final macro = _SlashMacro.fromJson(entry);
        if (macro != null) loaded.add(macro);
      }
      if (!mounted) return;
      setState(() => _customSlashMacros = loaded);
    } catch (_) {}
  }

  Future<void> _saveCustomSlashMacros(List<_SlashMacro> next) async {
    if (mounted) {
      setState(() => _customSlashMacros = List<_SlashMacro>.unmodifiable(next));
    }
    try {
      final prefs = await SharedPreferences.getInstance();
      if (next.isEmpty) {
        await prefs.remove(_slashMacrosStorageKey);
      } else {
        await prefs.setString(
          _slashMacrosStorageKey,
          jsonEncode(next.map((m) => m.toJson()).toList()),
        );
      }
    } catch (_) {}
  }

  static _ChatDensity _parseChatDensity(String value) =>
      value == 'compact' ? _ChatDensity.compact : _ChatDensity.comfortable;

  static String _chatDensityValue(_ChatDensity density) =>
      density == _ChatDensity.compact ? 'compact' : 'comfortable';

  Future<void> _loadChatDensity() async {
    final initialControllerDensity = widget.controller.chatDensity;
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString(_chatDensityStorageKey);
      if (!mounted || saved == null) return;
      if (widget.controller.chatDensity != initialControllerDensity) return;
      final next = _parseChatDensity(saved);
      if (next != _chatDensity) {
        setState(() => _chatDensity = next);
      }
      final nextValue = _chatDensityValue(next);
      if (widget.controller.chatDensity != nextValue) {
        await widget.controller.setChatDensity(nextValue);
      }
    } catch (_) {}
  }

  Future<void> _toggleChatDensity() async {
    final next = _chatDensity == _ChatDensity.compact
        ? _ChatDensity.comfortable
        : _ChatDensity.compact;
    setState(() => _chatDensity = next);
    try {
      await widget.controller.setChatDensity(_chatDensityValue(next));
    } catch (_) {}
  }

  Future<void> _loadStarredMessages() async {
    final targetKey = _starredStorageKey;
    final seq = ++_starredLoadSeq;
    _loadedStarredStorageKey = targetKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getStringList(targetKey) ?? const <String>[];
      final parsed = <int>{};
      for (final item in raw) {
        final id = int.tryParse(item);
        if (id != null) parsed.add(id);
      }
      if (!mounted ||
          seq != _starredLoadSeq ||
          _starredStorageKey != targetKey) {
        return;
      }
      setState(() => _starredMsgIds = parsed);
    } catch (_) {}
  }

  Future<void> _persistStarredMsgIds(Set<int> next, String targetKey) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (next.isEmpty) {
        await prefs.remove(targetKey);
      } else {
        final sorted = next.toList()..sort();
        await prefs.setStringList(
          targetKey,
          sorted.map((id) => id.toString()).toList(),
        );
      }
    } catch (_) {}
  }

  Future<void> _toggleStarMessageItem(TimelineMessage item) async {
    final targetKey = _starredStorageKey;
    final next = Set<int>.from(_starredMsgIds);
    final currentlyStarred = _isTimelineItemStarred(item);
    if (currentlyStarred) {
      next.remove(item.primary.id);
      for (final id in item.ids) {
        next.remove(id);
      }
    } else {
      next.add(item.primary.id);
    }
    setState(() => _starredMsgIds = next);
    await _persistStarredMsgIds(next, targetKey);
  }

  Future<void> _loadRoomGoal() async {
    final targetKey = _roomGoalStorageKey;
    final seq = ++_roomGoalLoadSeq;
    _loadedRoomGoalStorageKey = targetKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = (prefs.getString(targetKey) ?? '').trim();
      if (!mounted ||
          seq != _roomGoalLoadSeq ||
          _roomGoalStorageKey != targetKey) {
        return;
      }
      setState(() {
        _roomGoal = saved;
        if (saved.isEmpty) {
          _roomGoalExpanded = false;
          _roomGoalDismissed = false;
        }
      });
    } catch (_) {}
  }

  Future<void> _saveRoomGoal(String rawGoal, AppStrings s) async {
    final targetKey = _roomGoalStorageKey;
    final trimmed = rawGoal.trim();
    _roomGoalLoadSeq++;
    _loadedRoomGoalStorageKey = targetKey;
    if (mounted) {
      setState(() {
        _roomGoal = trimmed;
        _roomGoalDismissed = false;
        if (trimmed.isEmpty) {
          _roomGoalExpanded = false;
        }
      });
    }
    try {
      final prefs = await SharedPreferences.getInstance();
      if (trimmed.isEmpty) {
        await prefs.remove(targetKey);
      } else {
        await prefs.setString(targetKey, trimmed);
      }
    } catch (_) {}
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            trimmed.isEmpty
                ? s.t('방 목표를 삭제했습니다.', 'Room goal cleared.')
                : s.t('방 목표를 저장했습니다.', 'Room goal saved.'),
          ),
        ),
      );
  }

  Future<void> _showRoomGoalDialog(AppStrings s) async {
    final result = await showDialog<String>(
      context: context,
      builder: (_) => _RoomGoalDialog(
        initialGoal: _roomGoal,
        title: s.t('방 목표 / 고정 메모', 'Room Goal'),
        labelText: s.t('방 목표 또는 고정 메모', 'Room goal or pinned note'),
        hintText: s.t(
          '이 방의 핵심 목표나 참고 메모를 입력하세요…',
          'Enter the key goal or pinned note for this room…',
        ),
        cancelLabel: s.t('취소', 'Cancel'),
        clearLabel: s.t('삭제', 'Clear'),
        saveLabel: s.t('저장', 'Save'),
      ),
    );
    if (result == null || !mounted) return;
    await _saveRoomGoal(result, s);
  }

  void _toggleRoomGoalExpanded() {
    setState(() => _roomGoalExpanded = !_roomGoalExpanded);
  }

  void _dismissRoomGoalBanner() {
    setState(() {
      _roomGoalDismissed = true;
      _roomGoalExpanded = false;
    });
  }

  void _cycleUnansweredJump(List<int> unansweredIds) {
    if (unansweredIds.isEmpty) return;
    final int nextIdx;
    if (!_hasFocusedUnanswered) {
      nextIdx = 0;
    } else {
      nextIdx = (_unansweredJumpIndex + 1) % unansweredIds.length;
    }
    setState(() {
      _unansweredJumpIndex = nextIdx;
      _hasFocusedUnanswered = true;
    });
    _jumpToMessageIdInRoom(unansweredIds[nextIdx]);
  }

  Future<void> _handleClearUnanswered(
    BuildContext context,
    AppStrings s,
  ) async {
    if (widget.controller.isClearingUnansweredForRoom(widget.roomId)) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      final cleared = await widget.controller.clearUnansweredForRoom(
        widget.roomId,
      );
      if (!mounted) return;
      setState(() {
        _unansweredJumpIndex = 0;
        _hasFocusedUnanswered = false;
      });
      messenger
        ?..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 3),
            content: Text(
              s.t(
                '봇 답장 대기 ${cleared > 0 ? '$cleared건 ' : ''}표시를 해제했습니다.',
                cleared > 0
                    ? 'Cleared $cleared awaiting-bot alert(s).'
                    : 'Cleared awaiting-bot alerts.',
              ),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      final detail = e is HubApiException ? e.message : e.toString();
      messenger
        ?..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 4),
            content: Text(
              s.t(
                '답장 대기 해제에 실패했습니다. 다시 시도해 주세요. ($detail)',
                'Failed to clear awaiting-bot alerts. Please retry. ($detail)',
              ),
            ),
            action: SnackBarAction(
              label: s.t('다시 시도', 'Retry'),
              onPressed: () {
                if (!mounted) return;
                unawaited(_handleClearUnanswered(context, s));
              },
            ),
          ),
        );
    }
  }

  Widget _buildUnansweredJumpBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required List<int> unansweredIds,
  }) {
    final total = unansweredIds.length;
    final currentPos = (_unansweredJumpIndex.clamp(0, total - 1)) + 1;
    final bgColor = isDark ? const Color(0xFF2B2110) : const Color(0xFFFFFBEB);
    final borderColor = isDark
        ? const Color(0xFF785116)
        : const Color(0xFFFDE68A);
    final fgColor = isDark
        ? const Color(0xFFFDE68A)
        : const Color(0xFF92400E);
    final iconColor = isDark
        ? const Color(0xFFFBBF24)
        : const Color(0xFF92400E);
    final label = s.t(
      '⏳ 봇 답장 대기 $total건 · 이동 ($currentPos/$total)',
      '⏳ Awaiting bot ($total) · Jump ($currentPos/$total)',
    );
    final tooltip = s.t(
      '탭하여 다음 답장 대기 메시지로 이동 ($currentPos/$total)',
      'Tap to jump to next awaiting-bot message ($currentPos/$total)',
    );
    final clearLabel = s.t('해제', 'Clear');
    final clearTooltip = s.t(
      '봇 답장 대기 $total건 영구 해제',
      'Permanently clear $total awaiting-bot alert(s)',
    );

    return Material(
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        child: Row(
          children: [
            Expanded(
              child: Semantics(
                button: true,
                label: label,
                hint: tooltip,
                child: Tooltip(
                  message: tooltip,
                  child: InkWell(
                    key: const Key('chat-unanswered-jump-chip'),
                    onTap: () => _cycleUnansweredJump(unansweredIds),
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 48),
                      child: Padding(
                        padding: const EdgeInsets.only(
                          left: 12,
                          right: 8,
                          top: 10,
                          bottom: 10,
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                label,
                                key: const Key('chat-unanswered-jump-label'),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                  color: fgColor,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                ),
                              ),
                            ),
                            const SizedBox(width: 4),
                            Icon(
                              Icons.unfold_more_rounded,
                              size: 18,
                              color: iconColor,
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
            Container(width: 1, height: 24, color: borderColor),
            Semantics(
              button: true,
              label: clearTooltip,
              child: Tooltip(
                message: clearTooltip,
                child: InkWell(
                  key: const ValueKey('chat-unanswered-clear-btn'),
                  onTap: () => _handleClearUnanswered(context, s),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 10,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          KubaiDuoIcon(
                            KubaiIconName.check,
                            size: 15,
                            color: fgColor,
                          ),
                          const SizedBox(width: 4),
                          Text(
                            clearLabel,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w700,
                              color: fgColor,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildRoomGoalBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
  }) {
    final bgColor = isDark ? AppColors.primaryBg : const Color(0xFFF0FDFA);
    final borderColor = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF99F6E4);
    final accentColor = isDark
        ? AppColors.primaryText
        : AppColors.chatUnreadLight;
    final bodyColor = isDark ? AppColors.darkText : AppColors.lightText;
    final actionColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final toggleTooltip = _roomGoalExpanded
        ? s.t('방 목표 접기', 'Collapse room goal')
        : s.t('방 목표 펼치기', 'Expand room goal');
    final editLabel = s.t('방 목표 편집', 'Edit room goal');
    final dismissLabel = s.t('방 목표 배너 숨기기', 'Dismiss room goal banner');

    return Material(
      key: const ValueKey('chat-room-goal-banner'),
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Semantics(
                button: true,
                label: '${s.t('방 목표', 'Room Goal')}: $_roomGoal',
                hint: toggleTooltip,
                child: Tooltip(
                  message: toggleTooltip,
                  child: InkWell(
                    key: const ValueKey('chat-room-goal-toggle'),
                    onTap: _toggleRoomGoalExpanded,
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 48),
                      child: Padding(
                        padding: const EdgeInsets.fromLTRB(12, 8, 4, 8),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          mainAxisAlignment: MainAxisAlignment.center,
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(
                                  Icons.push_pin_rounded,
                                  size: 14,
                                  color: accentColor,
                                ),
                                const SizedBox(width: 4),
                                Flexible(
                                  child: Text(
                                    s.t('방 목표', 'Room Goal'),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11.5,
                                      fontWeight: FontWeight.w700,
                                      color: accentColor,
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 2),
                                Icon(
                                  _roomGoalExpanded
                                      ? Icons.expand_less_rounded
                                      : Icons.expand_more_rounded,
                                  size: 16,
                                  color: accentColor,
                                ),
                              ],
                            ),
                            const SizedBox(height: 2),
                            if (_roomGoalExpanded)
                              ConstrainedBox(
                                constraints: const BoxConstraints(
                                  maxHeight: 160,
                                ),
                                child: SingleChildScrollView(
                                  child: Text(
                                    _roomGoal,
                                    key: const ValueKey('chat-room-goal-text'),
                                    style: TextStyle(
                                      fontSize: 13,
                                      height: 1.4,
                                      fontWeight: FontWeight.w500,
                                      color: bodyColor,
                                    ),
                                  ),
                                ),
                              )
                            else
                              Text(
                                _roomGoal,
                                key: const ValueKey('chat-room-goal-text'),
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 13,
                                  height: 1.35,
                                  fontWeight: FontWeight.w500,
                                  color: bodyColor,
                                ),
                              ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
            Semantics(
              button: true,
              label: editLabel,
              child: IconButton(
                key: const ValueKey('chat-room-goal-edit-btn'),
                tooltip: editLabel,
                visualDensity: VisualDensity.standard,
                constraints: const BoxConstraints(
                  minWidth: 48,
                  minHeight: 48,
                ),
                style: IconButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                icon: Icon(
                  Icons.edit_outlined,
                  size: 18,
                  color: actionColor,
                ),
                onPressed: () => unawaited(_showRoomGoalDialog(s)),
              ),
            ),
            Semantics(
              button: true,
              label: dismissLabel,
              child: IconButton(
                key: const ValueKey('chat-room-goal-dismiss-btn'),
                tooltip: dismissLabel,
                visualDensity: VisualDensity.standard,
                constraints: const BoxConstraints(
                  minWidth: 48,
                  minHeight: 48,
                ),
                style: IconButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                icon: Icon(
                  Icons.close_rounded,
                  size: 18,
                  color: actionColor,
                ),
                onPressed: _dismissRoomGoalBanner,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _loadHapticsPreference() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final enabled = prefs.getBool(_hapticsEnabledStorageKey) ?? true;
      if (!mounted) return;
      _hapticsEnabled = enabled;
    } catch (_) {}
  }

  void _triggerLightHaptic() {
    if (!_hapticsEnabled) return;
    try {
      unawaited(HapticFeedback.lightImpact());
    } catch (_) {}
  }

  Future<void> _loadMessageReactions() async {
    final targetKey = _reactionsStorageKey;
    final seq = ++_reactionsLoadSeq;
    _loadedReactionsStorageKey = targetKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(targetKey);
      final parsed = <int, List<String>>{};
      if (raw != null && raw.trim().isNotEmpty) {
        final decoded = jsonDecode(raw);
        if (decoded is Map) {
          for (final entry in decoded.entries) {
            final msgId = int.tryParse(entry.key.toString());
            if (msgId == null || entry.value is! List) continue;
            final emojis = <String>[];
            for (final item in (entry.value as List)) {
              final emoji = item.toString();
              if (_kQuickReactionEmojis.contains(emoji) &&
                  !emojis.contains(emoji)) {
                emojis.add(emoji);
              }
            }
            if (emojis.isNotEmpty) {
              parsed[msgId] = emojis;
            }
          }
        }
      }
      if (!mounted ||
          seq != _reactionsLoadSeq ||
          _reactionsStorageKey != targetKey) {
        return;
      }
      setState(() => _msgReactions = parsed);
    } catch (_) {}
  }

  Future<void> _persistMessageReactions(
    Map<int, List<String>> next,
    String targetKey,
  ) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (next.isEmpty) {
        await prefs.remove(targetKey);
      } else {
        final payload = <String, List<String>>{
          for (final e in next.entries)
            if (e.value.isNotEmpty) e.key.toString(): e.value,
        };
        if (payload.isEmpty) {
          await prefs.remove(targetKey);
        } else {
          await prefs.setString(targetKey, jsonEncode(payload));
        }
      }
    } catch (_) {}
  }

  List<String> _reactionsForMessage(int msgId) =>
      _msgReactions[msgId] ?? const <String>[];

  Future<void> _toggleMessageReaction(int msgId, String emoji) async {
    if (!_kQuickReactionEmojis.contains(emoji)) return;
    _triggerLightHaptic();
    final targetKey = _reactionsStorageKey;
    final next = <int, List<String>>{
      for (final e in _msgReactions.entries) e.key: List<String>.from(e.value),
    };
    final current = next[msgId] ?? <String>[];
    if (current.contains(emoji)) {
      current.remove(emoji);
      if (current.isEmpty) {
        next.remove(msgId);
      } else {
        next[msgId] = current;
      }
    } else {
      current.add(emoji);
      next[msgId] = current;
    }
    setState(() => _msgReactions = next);
    await _persistMessageReactions(next, targetKey);
  }

  void _toggleLongMessageExpanded(int msgId) {
    _triggerLightHaptic();
    setState(() {
      if (_expandedLongMsgIds.contains(msgId)) {
        _expandedLongMsgIds.remove(msgId);
      } else {
        _expandedLongMsgIds.add(msgId);
      }
    });
  }

  Future<void> _loadTtsRate() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getDouble(_ttsRateStorageKey);
      if (!mounted || saved == null) return;
      final matched = _kTtsRates.firstWhere(
        (r) => (r - saved).abs() < 0.01,
        orElse: () => 1.0,
      );
      if (matched != _ttsRate) {
        setState(() => _ttsRate = matched);
      }
    } catch (_) {}
  }

  static String _formatTtsRate(double rate) {
    if ((rate - rate.roundToDouble()).abs() < 0.001) {
      return '${rate.toStringAsFixed(1)}x';
    }
    final s = rate.toStringAsFixed(2);
    return s.endsWith('0') ? '${s.substring(0, s.length - 1)}x' : '${s}x';
  }

  Future<void> _cycleTtsRate() async {
    _triggerLightHaptic();
    final curIdx = _kTtsRates.indexWhere((r) => (r - _ttsRate).abs() < 0.01);
    final nextRate = _kTtsRates[(curIdx + 1) % _kTtsRates.length];
    setState(() => _ttsRate = nextRate);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setDouble(_ttsRateStorageKey, nextRate);
    } catch (_) {}
  }

  Future<void> _stopActiveTts() async {
    _triggerLightHaptic();
    _cancelActiveTtsSequence();
    await _voice.stopSpeak();
    if (mounted) {
      setState(() => _speakingMsgId = null);
    }
  }

  Widget _buildTtsMiniPlayer(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required Map<int, ChatMessage> msgById,
  }) {
    final speakingId = _speakingMsgId;
    if (speakingId == null) return const SizedBox.shrink();
    final speakingMsg = msgById[speakingId];
    final sender = speakingMsg != null
        ? widget.controller.senderLabelFor(speakingMsg)
        : s.t('메시지', 'Message');
    final bgColor = isDark ? AppColors.darkCard : const Color(0xFFF0FDFA);
    final borderColor = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF99F6E4);
    final accentColor = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final stopColor = isDark ? AppColors.rose : AppColors.roseLightText;
    final rateLabel = _formatTtsRate(_ttsRate);
    final rateTooltip = s.t(
      '읽기 속도 변경 (현재 $rateLabel)',
      'Cycle playback speed (current $rateLabel)',
    );
    final stopTooltip = s.t('음성 읽기 중지', 'Stop reading aloud');

    return Material(
      key: const ValueKey('chat-tts-mini-player'),
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: borderColor, width: 1)),
        ),
        padding: const EdgeInsets.only(left: 12, right: 4),
        child: Row(
          children: [
            Icon(Icons.graphic_eq_rounded, size: 18, color: accentColor),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                s.t('읽는 중 · $sender', 'Speaking · $sender'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: textColor,
                ),
              ),
            ),
            Semantics(
              button: true,
              label: rateTooltip,
              child: Tooltip(
                message: rateTooltip,
                child: TextButton(
                  key: const ValueKey('chat-tts-speed-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    tapTargetSize: MaterialTapTargetSize.padded,
                    foregroundColor: accentColor,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: () => unawaited(_cycleTtsRate()),
                  child: Text(
                    rateLabel,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w800,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: accentColor,
                    ),
                  ),
                ),
              ),
            ),
            Semantics(
              button: true,
              label: stopTooltip,
              child: IconButton(
                key: const ValueKey('chat-tts-stop-btn'),
                tooltip: stopTooltip,
                visualDensity: VisualDensity.standard,
                constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                style: IconButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                icon: Icon(
                  Icons.stop_circle_rounded,
                  size: 22,
                  color: stopColor,
                ),
                onPressed: () => unawaited(_stopActiveTts()),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _loadZenMode() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final enabled = prefs.getBool(_chatZenModeStorageKey) ?? false;
      if (!mounted || enabled == _zenMode) return;
      setState(() => _zenMode = enabled);
    } catch (_) {}
  }

  Future<void> _setZenMode(bool enabled) async {
    _triggerLightHaptic();
    setState(() => _zenMode = enabled);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(_chatZenModeStorageKey, enabled);
    } catch (_) {}
  }

  Future<void> _toggleZenMode() => _setZenMode(!_zenMode);

  Widget _buildZenIndicatorBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
  }) {
    final bgColor = isDark ? AppColors.primaryBg : const Color(0xFFF0FDFA);
    final borderColor = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF99F6E4);
    final accentColor = isDark
        ? AppColors.primaryText
        : AppColors.chatUnreadLight;
    final exitLabel = s.t('집중 모드 종료 · Exit Zen', 'Exit Zen');

    return Material(
      key: const ValueKey('chat-zen-indicator'),
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        padding: const EdgeInsets.only(left: 12, right: 4),
        child: Row(
          children: [
            Icon(
              Icons.self_improvement_rounded,
              size: 16,
              color: accentColor,
            ),
            const SizedBox(width: 6),
            Expanded(
              child: Text(
                s.t('집중 모드 활성화됨', 'Zen Focus Mode'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: accentColor,
                ),
              ),
            ),
            Semantics(
              button: true,
              label: exitLabel,
              child: Tooltip(
                message: exitLabel,
                child: TextButton.icon(
                  key: const ValueKey('chat-zen-exit-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    tapTargetSize: MaterialTapTargetSize.padded,
                    foregroundColor: accentColor,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: () => unawaited(_setZenMode(false)),
                  icon: Icon(
                    Icons.fullscreen_exit_rounded,
                    size: 16,
                    color: accentColor,
                  ),
                  label: Text(
                    s.t('Exit Zen', 'Exit Zen'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w800,
                      color: accentColor,
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _retryRoomLoad() async {
    if (!mounted) return;
    _triggerLightHaptic();
    final targetRoomId = widget.roomId;
    setState(() => _roomLoadError = null);
    if (widget.controller.connectionState != HubConnectionState.live &&
        widget.controller.activeHub != null) {
      await widget.controller.connectActiveHub();
    }
    if (!mounted || widget.roomId != targetRoomId) return;
    await widget.controller.loadRoomInitial(targetRoomId);
    if (!mounted || widget.roomId != targetRoomId) return;
    final msgs = widget.controller.messagesForRoom(targetRoomId);
    setState(() {
      _roomLoadError = msgs.isEmpty ? widget.controller.lastError : null;
    });
    if (msgs.isNotEmpty) {
      _lastSeenLatestMsgId = msgs.last.id;
      _scrollToBottom(animate: false, settlePasses: 4, markInitialDone: true);
    }
  }

  Widget _buildRoomErrorCard(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
  }) {
    final cardBg = isDark ? AppColors.darkCard : AppColors.lightCard;
    final borderColor = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final titleColor = isDark ? AppColors.darkText : AppColors.lightText;
    final bodyColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final iconColor = isDark ? AppColors.rose : AppColors.roseLightText;
    final retryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final retryFg = isDark ? AppColors.darkBg : Colors.white;
    final retryLabel = s.t('다시 시도', 'Retry');
    final errMsg = (_roomLoadError ?? '').trim();

    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Semantics(
            liveRegion: true,
            label: s.t('대화 불러오기 실패', 'Failed to load messages'),
            child: Container(
              key: const ValueKey('chat-error-card'),
              width: double.infinity,
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                color: cardBg,
                borderRadius: BorderRadius.circular(AppRadius.lg),
                border: Border.all(color: borderColor, width: 1),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.cloud_off_rounded, size: 32, color: iconColor),
                  const SizedBox(height: 10),
                  Text(
                    s.t('대화를 불러오지 못했습니다', 'Couldn\'t load messages'),
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                      color: titleColor,
                    ),
                  ),
                  if (errMsg.isNotEmpty) ...[
                    const SizedBox(height: 6),
                    Text(
                      errMsg,
                      textAlign: TextAlign.center,
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12.5,
                        height: 1.4,
                        color: bodyColor,
                      ),
                    ),
                  ],
                  const SizedBox(height: 14),
                  Semantics(
                    button: true,
                    label: retryLabel,
                    child: Tooltip(
                      message: retryLabel,
                      child: FilledButton.icon(
                        key: const ValueKey('chat-error-retry-btn'),
                        style: FilledButton.styleFrom(
                          backgroundColor: retryBg,
                          foregroundColor: retryFg,
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 18,
                            vertical: 12,
                          ),
                        ),
                        onPressed: () => unawaited(_retryRoomLoad()),
                        icon: Icon(
                          Icons.refresh_rounded,
                          size: 18,
                          color: retryFg,
                        ),
                        label: Text(
                          retryLabel,
                          style: TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w700,
                            color: retryFg,
                          ),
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
    );
  }

  Future<void> _expandChatWindowOrLoadOlder({
    required int hiddenOlderCount,
    required bool hasServerMore,
  }) async {
    _triggerLightHaptic();
    final hasClients = _scrollCtrl.hasClients;
    final prevMaxExtent = hasClients ? _scrollCtrl.position.maxScrollExtent : 0.0;
    final prevPixels = hasClients ? _scrollCtrl.position.pixels : 0.0;

    if (hiddenOlderCount > 0) {
      setState(() {
        _chatWindowLimit += _kChatWindowStep;
      });
      if (hasClients) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !_scrollCtrl.hasClients) return;
          final pos = _scrollCtrl.position;
          final delta = pos.maxScrollExtent - prevMaxExtent;
          if (delta > 0) {
            final anchored = (prevPixels + delta).clamp(0.0, pos.maxScrollExtent);
            _scrollCtrl.jumpTo(anchored);
          }
        });
      }
      return;
    }

    if (hasServerMore) {
      await widget.controller.loadOlderRoomMessages(widget.roomId);
      if (!mounted) return;
      final totalLen = widget.controller.timelineForRoom(widget.roomId).length;
      if (totalLen > _chatWindowLimit) {
        setState(() {
          _chatWindowLimit = totalLen;
        });
      }
      if (hasClients) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !_scrollCtrl.hasClients) return;
          final pos = _scrollCtrl.position;
          final delta = pos.maxScrollExtent - prevMaxExtent;
          if (delta > 0) {
            final anchored = (prevPixels + delta).clamp(0.0, pos.maxScrollExtent);
            _scrollCtrl.jumpTo(anchored);
          }
        });
      }
    }
  }

  Future<void> _copyRoomTranscript(
    AppStrings s,
    List<TimelineMessage> timeline,
  ) async {
    final loadedMessages = [for (final item in timeline) item.primary];
    if (loadedMessages.isEmpty) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t('복사할 대화 내용이 없습니다.', 'No messages to copy.'),
            ),
          ),
        );
      return;
    }
    final roomTitle = widget.controller.roomTitle(widget.roomId);
    final markdown = ChatRoomScreen.formatRoomTranscriptMarkdown(
      roomTitle: roomTitle,
      messages: loadedMessages,
      senderLabelResolver: (m) => widget.controller.isMySender(m.fromId)
          ? s.t('나', 'Me')
          : widget.controller.senderLabelFor(m),
      emptyBodyPlaceholder: s.t('(내용 없음)', '(empty)'),
    );
    await Clipboard.setData(ClipboardData(text: markdown));
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t(
              '대화록(Markdown)을 복사했습니다 (${loadedMessages.length}개 메시지).',
              'Copied room transcript (${loadedMessages.length} messages).',
            ),
          ),
        ),
      );
  }

  Map<int, List<ChatMessage>> _buildRepliesByParentId(
    List<TimelineMessage> timeline,
  ) {
    final idToParentPrimaryId = <int, int>{};
    for (final item in timeline) {
      final pid = item.primary.id;
      idToParentPrimaryId[pid] = pid;
      for (final id in item.ids) {
        idToParentPrimaryId[id] = pid;
      }
    }
    final map = <int, List<ChatMessage>>{};
    for (final item in timeline) {
      final replyToId = item.primary.replyToId;
      if (replyToId == null) continue;
      final parentPrimaryId = idToParentPrimaryId[replyToId];
      if (parentPrimaryId == null || parentPrimaryId == item.primary.id) {
        continue;
      }
      map.putIfAbsent(parentPrimaryId, () => <ChatMessage>[]).add(item.primary);
    }
    return map;
  }

  List<_ChatDateEntry> _buildDateEntries(
    List<TimelineMessage> timeline,
    AppStrings s,
  ) {
    final entriesByKey = <String, _ChatDateEntry>{};
    final orderedKeys = <String>[];
    for (final item in timeline) {
      final m = item.primary;
      final key = _dateKey(m.sentAt);
      if (key.isEmpty) continue;
      final existing = entriesByKey[key];
      if (existing == null) {
        orderedKeys.add(key);
        entriesByKey[key] = _ChatDateEntry(
          dateKey: key,
          label: _formatDateBadge(m.sentAt, s),
          firstMessageId: m.id,
          messageCount: 1,
        );
      } else {
        entriesByKey[key] = _ChatDateEntry(
          dateKey: existing.dateKey,
          label: existing.label,
          firstMessageId: existing.firstMessageId,
          messageCount: existing.messageCount + 1,
        );
      }
    }
    return [
      for (var i = orderedKeys.length - 1; i >= 0; i--)
        entriesByKey[orderedKeys[i]]!,
    ];
  }

  Future<void> _openReplyThreadSheet({
    required ChatMessage rootMsg,
    required List<ChatMessage> replies,
    required List<TimelineMessage> timeline,
    required int leadingOffset,
    required int totalItems,
  }) async {
    final isHistory = widget.roomId == 'history';
    final result = await showModalBottomSheet<_ReplyThreadAction>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _ReplyThreadSheet(
        controller: widget.controller,
        rootMessage: rootMsg,
        replies: replies,
        allowReply: !isHistory,
      ),
    );
    if (result == null || !mounted) return;
    if (result.replyToRoot) {
      setState(() => _replyTo = rootMsg);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _textFocus.canRequestFocus) {
          _textFocus.requestFocus();
        }
      });
      return;
    }
    if (result.jumpMessageId != null) {
      _jumpToMessageId(
        result.jumpMessageId!,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
    }
  }

  Future<void> _openJumpToDateSheet(
    AppStrings s,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) async {
    final entries = _buildDateEntries(timeline, s);
    if (entries.isEmpty) return;
    final targetMsgId = await showModalBottomSheet<int>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _JumpToDateSheet(
        controller: widget.controller,
        entries: entries,
      ),
    );
    if (targetMsgId != null && mounted) {
      _jumpToMessageId(
        targetMsgId,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
    }
  }

  void _enterSelectionMode(int initialMsgId) {
    ScaffoldMessenger.of(context).hideCurrentSnackBar();
    setState(() {
      _isSelectionMode = true;
      _selectedMsgIds
        ..clear()
        ..add(initialMsgId);
      _slashManualOpen = false;
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
    });
  }

  void _exitSelectionMode() {
    if (!_isSelectionMode && _selectedMsgIds.isEmpty) return;
    setState(() {
      _isSelectionMode = false;
      _selectedMsgIds.clear();
    });
  }

  void _toggleMessageSelection(int msgId) {
    setState(() {
      if (_selectedMsgIds.contains(msgId)) {
        _selectedMsgIds.remove(msgId);
      } else {
        _selectedMsgIds.add(msgId);
      }
    });
  }

  void _toggleSelectAll(List<TimelineMessage> timeline) {
    final allIds = <int>{for (final item in timeline) item.primary.id};
    setState(() {
      if (allIds.isNotEmpty && _selectedMsgIds.containsAll(allIds)) {
        _selectedMsgIds.clear();
      } else {
        _selectedMsgIds
          ..clear()
          ..addAll(allIds);
      }
    });
  }

  String _formatTranscriptLine(TimelineMessage item, AppStrings s) {
    final m = item.primary;
    final sender = item.fromMe
        ? s.t('나', 'Me')
        : widget.controller.senderLabelFor(m);
    final body = m.text.trim().isNotEmpty
        ? m.text.trim()
        : (m.attachments.isNotEmpty
              ? '📎 ${m.attachments.first.name}'
              : s.t('(내용 없음)', '(empty)'));
    return '[$sender] $body';
  }

  Future<void> _batchCopySelected(
    AppStrings s,
    List<TimelineMessage> selectedItems,
  ) async {
    if (selectedItems.isEmpty) return;
    final combined = selectedItems
        .map((item) => _formatTranscriptLine(item, s))
        .join('\n');
    await Clipboard.setData(ClipboardData(text: combined));
    if (!mounted) return;
    _exitSelectionMode();
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t(
              '${selectedItems.length}개 메시지를 복사했습니다.',
              'Copied ${selectedItems.length} messages.',
            ),
          ),
        ),
      );
  }

  Future<void> _batchToggleStarSelected(
    AppStrings s,
    List<TimelineMessage> selectedItems,
  ) async {
    if (selectedItems.isEmpty) return;
    final targetKey = _starredStorageKey;
    final allStarred = selectedItems.every(_isTimelineItemStarred);
    final next = Set<int>.from(_starredMsgIds);
    if (allStarred) {
      for (final item in selectedItems) {
        next.remove(item.primary.id);
        for (final id in item.ids) {
          next.remove(id);
        }
      }
    } else {
      for (final item in selectedItems) {
        next.add(item.primary.id);
      }
    }
    setState(() {
      _starredMsgIds = next;
      _isSelectionMode = false;
      _selectedMsgIds.clear();
    });
    await _persistStarredMsgIds(next, targetKey);
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            allStarred
                ? s.t(
                    '${selectedItems.length}개 메시지 즐겨찾기를 해제했습니다.',
                    'Unstarred ${selectedItems.length} messages.',
                  )
                : s.t(
                    '${selectedItems.length}개 메시지를 즐겨찾기했습니다.',
                    'Starred ${selectedItems.length} messages.',
                  ),
          ),
        ),
      );
  }

  Future<void> _batchCreateTaskFromSelected(
    AppStrings s,
    List<TimelineMessage> selectedItems,
  ) async {
    if (selectedItems.isEmpty) return;
    final firstMsg = selectedItems.first.primary;
    final initialTitle = _extractMessageTaskTitle(firstMsg.text, s);
    final initialDesc = selectedItems
        .map((item) => _formatTranscriptLine(item, s))
        .join('\n');
    _exitSelectionMode();
    await _openCreateTaskSheet(
      s: s,
      initialTitle: initialTitle,
      initialDescription: initialDesc,
      roomId: widget.roomId == 'history' ? null : widget.roomId,
      sourceMessageId: firstMsg.id > 0 ? firstMsg.id : null,
    );
  }

  Future<void> _openStarredMessagesSheet(
    AppStrings s,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) async {
    final starredItems = timeline
        .where(_isTimelineItemStarred)
        .toList()
        .reversed
        .toList();
    final selectedId = await showModalBottomSheet<int>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _StarredMessagesSheet(
        controller: widget.controller,
        items: starredItems,
        onUnstar: _toggleStarMessageItem,
      ),
    );
    if (selectedId != null && mounted) {
      _jumpToMessageId(
        selectedId,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
    }
  }

  List<_RoomGalleryItem> _extractRoomGalleryItems(
    List<TimelineMessage> timeline,
    AppStrings s,
  ) {
    final items = <_RoomGalleryItem>[];
    final seenAttKeys = <String>{};
    final seenLinkKeys = <String>{};
    for (var i = timeline.length - 1; i >= 0; i--) {
      final entry = timeline[i];
      final m = entry.primary;
      final sender = entry.fromMe
          ? s.t('나', 'Me')
          : widget.controller.senderLabelFor(m);
      for (var aIdx = 0; aIdx < m.attachments.length; aIdx++) {
        final att = m.attachments[aIdx];
        final dedupeId = att.id.trim().isNotEmpty ? att.id.trim() : att.name;
        final attKey = '${m.id}|$dedupeId';
        if (!seenAttKeys.add(attKey)) continue;
        final kind = att.isImage
            ? _RoomGalleryKind.image
            : _RoomGalleryKind.file;
        final typeLabel = att.isImage
            ? s.t('이미지', 'Image')
            : att.isVideo
            ? s.t('동영상', 'Video')
            : att.isAudio
            ? s.t('오디오', 'Audio')
            : s.t('파일', 'File');
        final subtitle = att.sizeLabel.isNotEmpty
            ? '$typeLabel · ${att.sizeLabel}'
            : typeLabel;
        items.add(
          _RoomGalleryItem(
            keyId: 'att-${m.id}-$aIdx',
            kind: kind,
            messageId: m.id,
            sender: sender,
            sentAt: m.sentAt,
            title: att.name.trim().isNotEmpty ? att.name.trim() : typeLabel,
            subtitle: subtitle,
            attachment: att,
          ),
        );
      }

      if (m.text.trim().isNotEmpty) {
        final extractedLinks = _extractSafeGalleryLinks(m.text);
        for (var lIdx = 0; lIdx < extractedLinks.length; lIdx++) {
          final link = extractedLinks[lIdx];
          final linkKey = '${m.id}|${link.url}';
          if (!seenLinkKeys.add(linkKey)) continue;
          final uri = Uri.tryParse(link.url);
          final hostLabel =
              (uri != null && uri.host.isNotEmpty) ? uri.host : link.url;
          items.add(
            _RoomGalleryItem(
              keyId: 'link-${m.id}-$lIdx',
              kind: _RoomGalleryKind.link,
              messageId: m.id,
              sender: sender,
              sentAt: m.sentAt,
              title: link.label != null && link.label!.trim().isNotEmpty
                  ? link.label!.trim()
                  : hostLabel,
              subtitle: link.url,
              url: link.url,
            ),
          );
        }
      }
    }
    return items;
  }

  Future<void> _openRoomGallerySheet(
    AppStrings s,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) async {
    final galleryItems = _extractRoomGalleryItems(timeline, s);
    final action = await showModalBottomSheet<_RoomGalleryAction>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _RoomGallerySheet(
        controller: widget.controller,
        items: galleryItems,
      ),
    );
    if (action == null || !mounted) return;
    if (action.jumpMessageId != null) {
      _jumpToMessageId(
        action.jumpMessageId!,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
      return;
    }
    if (action.attachment != null) {
      unawaited(_openAttachment(action.attachment!));
    }
  }

  void _openCodeArtifactSheet({
    required String code,
    required String language,
  }) {
    unawaited(
      showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        showDragHandle: true,
        builder: (_) => _CodeArtifactSheet(
          controller: widget.controller,
          code: code,
          language: language,
        ),
      ),
    );
  }

  void _openMarkdownReaderSheet({
    required String sender,
    required String timeLabel,
    required String text,
  }) {
    unawaited(
      showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        showDragHandle: true,
        builder: (_) => _MarkdownReaderSheet(
          controller: widget.controller,
          sender: sender,
          timeLabel: timeLabel,
          text: text,
          onOpenLink: (url, label) => _openMarkdownLink(url, label: label),
          onExpandCode: (code, language) =>
              _openCodeArtifactSheet(code: code, language: language),
        ),
      ),
    );
  }

  Future<void> _openManageSlashMacrosSheet() async {
    setState(() {
      _slashManualOpen = false;
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
    });
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _ManageSlashMacrosSheet(
        controller: widget.controller,
        builtInMacros: _builtInSlashMacros,
        initialCustomMacros: _customSlashMacros,
        onChanged: _saveCustomSlashMacros,
      ),
    );
  }

  void _snapshotInitialUnreadWatermark(String roomId) {
    _firstUnreadMsgId = null;
    _pendingInitialUnreadCapture = false;
    if (roomId.startsWith('peer:') || roomId == 'history') return;
    final cachedMsgs = widget.controller.messagesForRoom(roomId);
    if (cachedMsgs.isEmpty) {
      // Room wasn't pre-cached in snapshot; capture earliest unread incoming
      // message when loadRoomInitial populates messages before read-ack settles.
      _pendingInitialUnreadCapture = true;
      return;
    }
    final preOpenUnread = widget.controller.unreadCountForRoom(roomId);
    if (preOpenUnread <= 0) return;
    final myId = widget.controller.mePeer?.id;
    final unreadIncoming = cachedMsgs.where((m) {
      if (m.fromId == myId || m.fromId == 'dashboard') return false;
      if (widget.controller.isMySender(m.fromId)) return false;
      if (widget.controller.isBotToBotMessage(
        m,
        classifiedRoomId: roomId,
      )) {
        return false;
      }
      if (!widget.controller.isMySender(m.toId)) return false;
      if (m.delivered) return false;
      return true;
    }).toList();
    if (unreadIncoming.isNotEmpty) {
      final firstUnreadIdx = (unreadIncoming.length - preOpenUnread).clamp(
        0,
        unreadIncoming.length - 1,
      );
      _firstUnreadMsgId = unreadIncoming[firstUnreadIdx].id;
    }
  }

  void _captureInitialUnreadIfPending(String roomId, List<ChatMessage> msgs) {
    if (!_pendingInitialUnreadCapture || msgs.isEmpty) return;
    _pendingInitialUnreadCapture = false;
    if (_firstUnreadMsgId != null) return;
    if (roomId.startsWith('peer:') || roomId == 'history') return;
    final myId = widget.controller.mePeer?.id;
    for (final m in msgs) {
      if (m.fromId == myId || m.fromId == 'dashboard') continue;
      if (widget.controller.isMySender(m.fromId)) continue;
      if (widget.controller.isBotToBotMessage(
        m,
        classifiedRoomId: roomId,
      )) {
        continue;
      }
      if (!widget.controller.isMySender(m.toId)) continue;
      if (m.delivered) continue;
      _firstUnreadMsgId = m.id;
      break;
    }
  }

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

  /// Deep-link entry from HubBot ops-sheet rows. Resolves the authoritative
  /// room for [approvalId] — a matched `HumanApproval.sourceRoomId` ALWAYS
  /// wins over the briefing's `direct:<peerId>` fallback — then either jumps
  /// inside this room or pushes the target room scrolled to the approval's
  /// `relayMessageId`.
  void _openRoomFromHubBotOps(String roomId, {int? approvalId}) {
    HumanApproval? matched;
    if (approvalId != null) {
      for (final a in widget.controller.approvals) {
        if (a.id == approvalId) {
          matched = a;
          break;
        }
      }
    }
    final matchedRoom = matched?.sourceRoomId.trim() ?? '';
    final requestedRoom = roomId.trim();
    final String targetRoomId;
    if (matchedRoom.isNotEmpty) {
      targetRoomId = matchedRoom;
    } else if (requestedRoom.isNotEmpty) {
      targetRoomId = requestedRoom;
    } else {
      final requester = matched?.requesterId.trim() ?? '';
      targetRoomId = requester.isNotEmpty ? 'direct:$requester' : 'all';
    }
    if (targetRoomId.isEmpty) return;
    if (targetRoomId == widget.roomId) {
      final relayId = matched?.relayMessageId;
      if (relayId != null) _jumpToMessageIdInRoom(relayId);
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ChatRoomScreen(
          controller: widget.controller,
          roomId: targetRoomId,
          initialHighlightMessageId: matched?.relayMessageId,
        ),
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

  void _jumpToMessageIdInRoom(int messageId) {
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
        if (_tryInitialHighlightJump(targetRoomId, openGen)) return;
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
      if (_pendingJumpMessageId == null &&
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
    _highlightTimer?.cancel();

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
      _highlightedMessageId = primaryId;
      if (needsLongExpand) {
        _expandedLongMsgIds.add(primaryId);
      }
      if (needsWindowExpand) {
        _chatWindowLimit = nextWindowLimit;
      }
    });
    _highlightTimer = Timer(const Duration(milliseconds: 1200), () {
      if (mounted && _highlightedMessageId == primaryId) {
        setState(() => _highlightedMessageId = null);
      }
    });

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
        unawaited(
          Scrollable.ensureVisible(
            ctx,
            duration: const Duration(milliseconds: 240),
            curve: Curves.easeOutCubic,
            alignment: 0.35,
          ),
        );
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
          unawaited(
            Scrollable.ensureVisible(
              mountedCtx,
              duration: const Duration(milliseconds: 180),
              curve: Curves.easeOutCubic,
              alignment: 0.35,
            ),
          );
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
      _unansweredJumpIndex = 0;
      _hasFocusedUnanswered = false;
      _messageItemKeys.clear();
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
        if (_pendingJumpMessageId == null &&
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
        if (_showScrollToBottom) {
          _pendingNewCount += newMsgs.isNotEmpty ? newMsgs.length : 1;
        } else if (_pendingJumpMessageId == null) {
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

  void _onScroll() {
    if (!_scrollCtrl.hasClients) return;
    final pos = _scrollCtrl.position;
    if (_initialScrollDone && pos.pixels <= 80) {
      final totalLoaded = widget.controller.timelineForRoom(widget.roomId).length;
      if (totalLoaded <= _chatWindowLimit) {
        widget.controller.loadOlderRoomMessages(widget.roomId);
      }
    }
    final distFromBottom = pos.maxScrollExtent - pos.pixels;
    final shouldShow = distFromBottom > 140;
    if (shouldShow != _showScrollToBottom) {
      setState(() {
        _showScrollToBottom = shouldShow;
        if (!shouldShow) _pendingNewCount = 0;
      });
    } else if (!shouldShow && _pendingNewCount > 0) {
      setState(() => _pendingNewCount = 0);
    }
  }

  void _scrollToBottom({
    bool animate = true,
    int settlePasses = 1,
    bool markInitialDone = false,
  }) {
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
          _scrollCtrl.animateTo(
            target,
            duration: const Duration(milliseconds: 220),
            curve: Curves.easeOutCubic,
          );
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

  Future<List<PendingAttachment>> _defaultPickAttachments() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.any,
      allowMultiple: true,
      withData: true,
    );
    if (result == null) return const [];
    return [
      for (final file in result.files)
        if (file.bytes != null && file.bytes!.isNotEmpty)
          PendingAttachment(name: file.name, bytes: file.bytes!),
    ];
  }

  Future<void> _addAttachments() async {
    if (_sending) return;
    final s = AppStrings.of(context, widget.controller);
    if (_pendingAttachments.length >= _maxAttachments) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '첨부파일은 최대 5개까지 선택할 수 있습니다.',
              'You can select up to 5 attachments.',
            ),
          ),
        ),
      );
      return;
    }

    List<PendingAttachment> picked;
    try {
      picked = await (widget.attachmentPicker ?? _defaultPickAttachments)();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(s.t('파일을 열 수 없습니다: $e', 'Could not open file: $e')),
        ),
      );
      return;
    }
    if (!mounted) return;

    final usable = picked.where((item) => item.bytes.isNotEmpty).toList();
    if (usable.isEmpty) return;
    final remaining = _maxAttachments - _pendingAttachments.length;
    final accepted = usable.take(remaining).toList();
    setState(() => _pendingAttachments.addAll(accepted));
    if (usable.length > accepted.length) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '첨부파일은 최대 5개까지 선택할 수 있습니다.',
              'You can select up to 5 attachments.',
            ),
          ),
        ),
      );
    }
  }

  MediaViewerService get _mediaViewer =>
      widget.mediaViewerService ?? MediaViewerService.instance;

  static const Set<String> _textPreviewExtensions = {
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

  bool _isTextPreviewableFile(String filename, String mime) {
    final cleanMime = mime.split(';').first.trim().toLowerCase();
    if (cleanMime.startsWith('text/') && cleanMime != 'text/html') {
      return true;
    }
    if (cleanMime == 'application/json' ||
        cleanMime == 'application/xml' ||
        cleanMime == 'application/javascript' ||
        cleanMime == 'application/x-yaml') {
      return true;
    }
    final dot = filename.lastIndexOf('.');
    if (dot >= 0 && dot + 1 < filename.length) {
      final ext = filename.substring(dot + 1).trim().toLowerCase();
      if (_textPreviewExtensions.contains(ext)) return true;
    }
    return false;
  }

  Future<void> _showDownloadedTextSheet({
    required String filename,
    required String uri,
    required String mimeType,
    required String text,
    required bool truncated,
  }) async {
    if (!mounted) return;
    final s = AppStrings.of(context, widget.controller);
    var copied = false;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) {
        final theme = Theme.of(ctx);
        final maxH = MediaQuery.of(ctx).size.height * 0.82;
        return StatefulBuilder(
          builder: (ctx, setSheetState) {
            return SizedBox(
              height: maxH,
              child: AppSheetSafeArea(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Padding(
                      padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
                    child: Row(
                      children: [
                        const Icon(Icons.description_outlined, size: 20),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                filename,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontWeight: FontWeight.w600,
                                  fontSize: 14,
                                ),
                              ),
                              Text(
                                s.t('Downloads에 저장됨', 'Saved to Downloads'),
                                style: TextStyle(
                                  fontSize: 11,
                                  color: theme.colorScheme.onSurfaceVariant,
                                ),
                              ),
                            ],
                          ),
                        ),
                        TextButton.icon(
                          onPressed: () async {
                            await Clipboard.setData(ClipboardData(text: text));
                            setSheetState(() => copied = true);
                          },
                          icon: Icon(
                            copied ? Icons.check : Icons.copy,
                            size: 16,
                          ),
                          label: Text(
                            copied ? s.t('복사됨', 'Copied') : s.t('복사', 'Copy'),
                          ),
                        ),
                        IconButton(
                          tooltip: s.t('외부 앱으로 열기', 'Open in external app'),
                          icon: const Icon(Icons.open_in_new, size: 19),
                          onPressed: () async {
                            final opened = await _mediaViewer
                                .openDownloadedFile(
                                  uri: uri,
                                  mimeType: mimeType,
                                  filename: filename,
                                );
                            if (!opened && ctx.mounted) {
                              ScaffoldMessenger.of(ctx).showSnackBar(
                                SnackBar(
                                  content: Text(
                                    s.t(
                                      '이 파일을 열 수 있는 외부 앱이 없습니다.',
                                      'No external app available to open this file.',
                                    ),
                                  ),
                                ),
                              );
                            }
                          },
                        ),
                        IconButton(
                          tooltip: s.t('닫기', 'Close'),
                          icon: const Icon(Icons.close, size: 20),
                          onPressed: () => Navigator.of(ctx).pop(),
                        ),
                      ],
                    ),
                  ),
                  const Divider(height: 1),
                  if (truncated)
                    Container(
                      color: theme.colorScheme.secondaryContainer.withValues(
                        alpha: 0.45,
                      ),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 16,
                        vertical: 6,
                      ),
                      child: Text(
                        s.t(
                          '파일이 커서 앞부분만 미리 표시합니다. 전체 내용은 Downloads 폴더나 외부 앱에서 확인하세요.',
                          'Large file truncated for preview. Open externally or check Downloads for full content.',
                        ),
                        style: const TextStyle(fontSize: 11),
                      ),
                    ),
                  Expanded(
                    child: SingleChildScrollView(
                      padding: const EdgeInsets.all(16),
                      child: SelectableText(
                        text,
                        style: const TextStyle(
                          fontFamily: 'monospace',
                          fontSize: 13,
                          height: 1.45,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              ),
            );
          },
        );
      },
    );
  }

  /// Opens an already-downloaded file. Returns `'in_app'` if opened in the
  /// in-app text viewer, `'external'` if launched in an external Android app,
  /// or `null` if no viewer could open it.
  Future<String?> _openSavedAttachment(
    FileDownloadResult saved,
    MessageAttachment att, {
    bool forceExternal = false,
  }) async {
    if (saved.uri.isEmpty) return null;
    final savedName = saved.filename.isNotEmpty ? saved.filename : att.name;
    final savedMime = saved.mimeType.isNotEmpty ? saved.mimeType : att.mime;

    if (!forceExternal && _isTextPreviewableFile(savedName, savedMime)) {
      final preview = await _mediaViewer.readDownloadedText(uri: saved.uri);
      if (preview.ok && mounted) {
        unawaited(
          _showDownloadedTextSheet(
            filename: savedName,
            uri: saved.uri,
            mimeType: savedMime,
            text: preview.text,
            truncated: preview.truncated,
          ),
        );
        return 'in_app';
      }
    }

    final opened = await _mediaViewer.openDownloadedFile(
      uri: saved.uri,
      mimeType: savedMime,
      filename: savedName,
    );
    if (opened) return 'external';

    // Last-chance fallback: if the file wasn't recognized by extension/MIME
    // (e.g. a plain-text file with no extension) and no external app handles it,
    // check whether it is readable UTF-8 text and preview it in-app.
    if (!forceExternal) {
      final preview = await _mediaViewer.readDownloadedText(uri: saved.uri);
      if (preview.ok && mounted) {
        unawaited(
          _showDownloadedTextSheet(
            filename: savedName,
            uri: saved.uri,
            mimeType: savedMime,
            text: preview.text,
            truncated: preview.truncated,
          ),
        );
        return 'in_app';
      }
    }
    return null;
  }

  Future<void> _openAttachment(MessageAttachment att, {String? kind}) async {
    final inlineUrl = widget.controller.client?.attachmentUrl(
      att.id,
      inline: true,
    );
    final downloadUrl = widget.controller.client?.attachmentUrl(
      att.id,
      inline: false,
    );
    if (downloadUrl == null) return;

    final resolvedKind =
        kind ??
        (att.isVideo
            ? 'video'
            : att.isAudio
            ? 'audio'
            : att.isImage
            ? 'image'
            : 'file');

    // On Android (when no custom test launcher is injected), download regular
    // files directly via native authenticated HTTP into Android Downloads and
    // open them right away, and open videos/audio/images/HTML inside the
    // authenticated MediaViewerActivity so Cloudflare Access cookies, Bearer
    // tokens, and User-Agent headers work.
    final hub = widget.controller.activeHub;
    final cookie = hub?.extraHeaders['Cookie'] ?? '';
    final userAgent = hub?.extraHeaders['User-Agent'] ?? '';
    final authToken = hub?.token ?? '';
    final cfId = hub?.cfAccessClientId ?? '';
    final cfSecret = hub?.cfAccessClientSecret ?? '';
    final isHtmlDoc =
        att.mime.toLowerCase() == 'text/html' ||
        att.name.toLowerCase().endsWith('.html') ||
        att.name.toLowerCase().endsWith('.htm');

    if (widget.attachmentLauncher == null && _mediaViewer.isSupported) {
      if (resolvedKind == 'file' && !isHtmlDoc) {
        final s = AppStrings.of(context, widget.controller);
        final messenger = ScaffoldMessenger.of(context);

        final cached = _downloadedFiles[att.id];
        if (cached != null && cached.uri.isNotEmpty) {
          final cachedMode = await _openSavedAttachment(cached, att);
          if (cachedMode != null) return;
          _downloadedFiles.remove(att.id);
        }

        messenger
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 2),
              content: Text(
                s.t('다운로드 중: ${att.name}…', 'Downloading: ${att.name}…'),
              ),
            ),
          );
        final res = await _mediaViewer.downloadFile(
          url: downloadUrl,
          filename: att.name,
          mimeType: att.mime,
          cookie: cookie,
          authToken: authToken,
          userAgent: userAgent,
          cfClientId: cfId,
          cfClientSecret: cfSecret,
        );
        if (!mounted) return;
        messenger.hideCurrentSnackBar();
        if (res.ok) {
          if (res.uri.isNotEmpty) {
            setState(() => _downloadedFiles[att.id] = res);
          }
          final savedName = res.filename.isNotEmpty ? res.filename : att.name;
          final openedMode = res.uri.isNotEmpty
              ? await _openSavedAttachment(res, att)
              : null;
          if (!mounted) return;
          if (openedMode == 'in_app') {
            return;
          }
          messenger.showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 5),
              persist: false,
              content: Text(
                openedMode == 'external'
                    ? s.t(
                        '다운로드 완료 (Downloads): $savedName',
                        'Downloaded to Downloads: $savedName',
                      )
                    : s.t(
                        'Downloads에 저장됨 ($savedName) · 열 수 있는 앱이 없습니다',
                        'Saved to Downloads ($savedName) · No app to open this file',
                      ),
              ),
              action: res.uri.isNotEmpty
                  ? SnackBarAction(
                      label: s.t('열기', 'Open'),
                      onPressed: () {
                        unawaited(
                          _openSavedAttachment(res, att, forceExternal: true),
                        );
                      },
                    )
                  : null,
            ),
          );
          return;
        }
        if (res.error != 'missing_plugin' &&
            res.error != 'unsupported_platform') {
          messenger.showSnackBar(
            SnackBar(
              content: Text(
                s.t(
                  '다운로드 실패: ${res.error.isNotEmpty ? res.error : att.name}',
                  'Download failed: ${res.error.isNotEmpty ? res.error : att.name}',
                ),
              ),
            ),
          );
          return;
        }
      } else {
        final openedInApp = await _mediaViewer.openMedia(
          url: inlineUrl ?? downloadUrl,
          downloadUrl: downloadUrl,
          title: att.name,
          kind: resolvedKind,
          cookie: cookie,
          authToken: authToken,
          userAgent: userAgent,
          cfClientId: cfId,
          cfClientSecret: cfSecret,
        );
        if (openedInApp) return;
      }
    }

    final launcher =
        widget.attachmentLauncher ??
        (uri) => launchUrl(uri, mode: LaunchMode.externalApplication);
    var opened = false;
    try {
      opened = await launcher(Uri.parse(downloadUrl));
    } catch (_) {}
    if (!mounted || opened) return;
    final s = AppStrings.of(context, widget.controller);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          s.t(
            '첨부파일을 열 수 없습니다: ${att.name}',
            'Could not open attachment: ${att.name}',
          ),
        ),
      ),
    );
  }

  Future<void> _send({
    String? overrideText,
    int? overrideReplyToId,
    String? overrideReplyToSenderId,
  }) async {
    if (_voiceActive) {
      await _stopVoiceInput();
    }
    final text = (overrideText ?? _textCtrl.text).trim();
    final attachments = overrideText != null
        ? const <PendingAttachment>[]
        : List<PendingAttachment>.unmodifiable(_pendingAttachments);
    if (text.isEmpty && attachments.isEmpty) return;

    final effectiveReplyToId = overrideReplyToId ?? _replyTo?.id;
    final effectiveReplyToSenderId = overrideReplyToId != null
        ? overrideReplyToSenderId
        : _replyTo?.fromId;

    // Attachment uploads keep pending chips in the composer on failure so the
    // user can retry upload directly; text-only messages use optimistic overlay.
    if (attachments.isEmpty) {
      final opt = _OptimisticMessage(
        localId: 'opt-${++_optimisticSeq}',
        text: text,
        createdAt: DateTime.now(),
        replyToId: effectiveReplyToId,
        replyToSenderId: effectiveReplyToSenderId,
        createTask: overrideText != null ? false : _createTask,
        mentionPeerIds: _mentionIds.isEmpty ? null : _mentionIds.toList(),
        includeOfflineInAll: _allIncludeOffline,
      );
      if (overrideText == null) {
        _suppressDraftListener = true;
        _textCtrl.clear();
        _suppressDraftListener = false;
        _clearDraftImmediately();
      }
      setState(() {
        _firstUnreadMsgId = null;
        if (overrideText == null) {
          _replyTo = null;
          _createTask = false;
          _mentionIds.clear();
          _mentionStart = -1;
          _mentionEnd = -1;
          _mentionQuery = '';
          _slashStart = -1;
          _slashEnd = -1;
          _slashQuery = '';
          _slashManualOpen = false;
        }
        _optimisticMessages.add(opt);
      });
      _scrollToBottom();
      await _dispatchOptimisticMessage(opt);
      return;
    }

    if (_sending) return;
    setState(() {
      _sending = true;
      _firstUnreadMsgId = null;
    });
    try {
      await widget.controller.sendRoomMessage(
        roomId: widget.roomId,
        text: text,
        replyToId: effectiveReplyToId,
        replyToSenderId: effectiveReplyToSenderId,
        createTask: overrideText != null ? false : _createTask,
        mentionPeerIds: _mentionIds.isEmpty ? null : _mentionIds.toList(),
        attachments: attachments,
        includeOfflineInAll: _allIncludeOffline,
      );
      if (overrideText == null) {
        _suppressDraftListener = true;
        _textCtrl.clear();
        _suppressDraftListener = false;
        _clearDraftImmediately();
        setState(() {
          _replyTo = null;
          _createTask = false;
          _mentionIds.clear();
          _pendingAttachments.clear();
          _mentionStart = -1;
          _mentionEnd = -1;
          _mentionQuery = '';
          _slashStart = -1;
          _slashEnd = -1;
          _slashQuery = '';
          _slashManualOpen = false;
        });
      }
      _scrollToBottom();
    } catch (e) {
      if (!mounted) return;
      _handleSendError(e, showGenericSnackBar: true);
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  Future<void> _dispatchOptimisticMessage(_OptimisticMessage opt) async {
    try {
      await widget.controller.sendRoomMessage(
        roomId: widget.roomId,
        text: opt.text,
        replyToId: opt.replyToId,
        replyToSenderId: opt.replyToSenderId,
        createTask: opt.createTask,
        mentionPeerIds: opt.mentionPeerIds,
        includeOfflineInAll: opt.includeOfflineInAll,
      );
      if (!mounted) return;
      setState(() {
        _optimisticMessages.removeWhere((e) => e.localId == opt.localId);
      });
      _scrollToBottom();
    } catch (e) {
      if (!mounted) return;
      final isAuthErr = _handleSendError(e, showGenericSnackBar: false);
      setState(() {
        opt.status = _OptimisticSendStatus.failed;
        opt.errorText = isAuthErr
            ? null
            : (e is HubApiException ? e.message : e.toString());
      });
    }
  }

  Future<void> _retryOptimisticMessage(_OptimisticMessage opt) async {
    if (opt.status == _OptimisticSendStatus.sending) return;
    setState(() {
      opt.status = _OptimisticSendStatus.sending;
      opt.errorText = null;
    });
    await _dispatchOptimisticMessage(opt);
  }

  void _discardOptimisticMessage(_OptimisticMessage opt) {
    setState(() {
      _optimisticMessages.removeWhere((e) => e.localId == opt.localId);
    });
  }

  bool _handleSendError(Object e, {required bool showGenericSnackBar}) {
    final s = AppStrings.of(context, widget.controller);
    final isAuthErr =
        e is HubApiException &&
        (e.authGate != AuthGateType.none ||
            e.statusCode == 401 ||
            e.statusCode == 403);
    if (isAuthErr) {
      widget.controller.recordApiAuthFailure(e);
    }
    if (!isAuthErr && !showGenericSnackBar) return false;
    final activeHub = widget.controller.activeHub;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        duration: Duration(seconds: isAuthErr ? 6 : 4),
        persist: false,
        content: Text(
          isAuthErr
              ? s.t(
                  '인증이 만료되어 전송하지 못했습니다. 다시 로그인해 주세요.',
                  'Authentication expired — sign in again to send.',
                )
              : s.t('전송 실패: $e', 'Send failed: $e'),
        ),
        action: isAuthErr && activeHub != null && !widget.controller.isDemoMode
            ? SnackBarAction(
                label: s.t('다시 로그인', 'Sign In'),
                onPressed: () {
                  unawaited(_openReauthFromChat(activeHub, e.authGate));
                },
              )
            : null,
      ),
    );
    return isAuthErr;
  }

  Future<void> _openReauthFromChat(HubProfile hub, AuthGateType gate) async {
    if ((gate == AuthGateType.cloudflareAccess ||
            gate == AuthGateType.customProxy) &&
        widget.controller.supportsInteractiveWebLogin) {
      final ok = await runHubWebReauth(context, widget.controller, hub);
      if (ok || !mounted) return;
    }
    if (!mounted) return;
    await showHubAuthSheet(context, widget.controller, hub, detectedGate: gate);
  }

  Future<void> _sendQuickChoice(ChatMessage sourceMsg, String choice) async {
    if (_sending || _consumedChoiceMsgIds.contains(sourceMsg.id)) return;
    setState(() => _consumedChoiceMsgIds.add(sourceMsg.id));
    await _send(
      overrideText: choice,
      overrideReplyToId: sourceMsg.id,
      overrideReplyToSenderId: sourceMsg.fromId,
    );
  }

  HumanApproval? _approvalForMessage(ChatMessage m) {
    for (final approval in widget.controller.approvals) {
      if (approval.relayMessageId == m.id) return approval;
    }
    final match =
        RegExp(r'\[승인요청\s*#(\d+)\]').firstMatch(m.text) ??
        RegExp(
          r'\[Approval Request\s*#(\d+)\]',
          caseSensitive: false,
        ).firstMatch(m.text);
    if (match == null) return null;
    final id = int.tryParse(match.group(1) ?? '');
    if (id == null) return null;
    for (final approval in widget.controller.approvals) {
      if (approval.id == id) return approval;
    }
    return null;
  }

  Future<void> _decideApproval(
    HumanApproval approval,
    String decision, {
    String? note,
    String? selectedOption,
  }) async {
    if (_submittingApprovalIds.contains(approval.id)) return;
    setState(() => _submittingApprovalIds.add(approval.id));
    try {
      await widget.controller.decideApproval(
        approval.id,
        decision: decision,
        note: note,
        selectedOption: selectedOption,
      );
    } catch (e) {
      if (!mounted) return;
      final s = AppStrings.of(context, widget.controller);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('승인 처리 실패: $e', 'Approval failed: $e'))),
      );
    } finally {
      if (mounted) {
        setState(() => _submittingApprovalIds.remove(approval.id));
      }
    }
  }

  Future<void> _showReviseApprovalDialog(HumanApproval approval) async {
    final s = AppStrings.of(context, widget.controller);
    final confirmedNote = await showDialog<String>(
      context: context,
      builder: (_) => _ReviseApprovalDialog(
        approvalId: approval.id,
        title: s.t('수정 요청', 'Request revision'),
        labelText: s.t('수정 메모', 'Revision note'),
        hintText: s.t(
          '어떻게 바꿔야 하는지 적어 주세요.',
          'Describe what should change.',
        ),
        emptyErrorText: s.t(
          '수정 내용을 입력해 주세요.',
          'Please enter a revision note.',
        ),
        cancelLabel: s.t('취소', 'Cancel'),
        sendLabel: s.t('보내기', 'Send'),
      ),
    );
    if (confirmedNote == null || confirmedNote.isEmpty || !mounted) return;
    await _decideApproval(approval, 'revised', note: confirmedNote);
  }

  String _approvalStatusLabel(AppStrings s, String status) {
    return switch (status.trim().toLowerCase()) {
      'pending' => s.t('승인 대기', 'Pending'),
      'approved' || 'approve' => s.t('승인됨', 'Approved'),
      'rejected' || 'reject' => s.t('거절됨', 'Rejected'),
      'revision_requested' ||
      'revise' ||
      'revised' => s.t('수정 요청됨', 'Revision requested'),
      'cancelled' || 'canceled' => s.t('취소됨', 'Cancelled'),
      _ => status,
    };
  }

  Color _approvalStatusColor(HumanApproval approval, bool isDark) {
    if (approval.isPending) return AppColors.amber;
    if (approval.isCancelled) {
      return isDark ? AppColors.darkMuted : AppColors.lightMuted;
    }
    return switch (approval.status.trim().toLowerCase()) {
      'approved' || 'approve' => AppColors.emerald,
      'rejected' || 'reject' => AppColors.rose,
      _ => AppColors.violet,
    };
  }

  Widget _buildApprovalCard(AppStrings s, HumanApproval approval, bool isDark) {
    final color = _approvalStatusColor(approval, isDark);
    final submitting = _submittingApprovalIds.contains(approval.id);
    // Server-provided options (>= 2) turn a pending card into a multi-choice
    // card; classic approvals keep the exact legacy [승인][거절][수정 요청] row.
    final showChoiceButtons =
        approval.isPending && approval.options.length >= 2;
    final selectedOption = approval.selectedOption?.trim() ?? '';
    final decisionNote = approval.decisionNote?.trim() ?? '';
    final fromBotRoom =
        approval.sourceRoomId.trim().isNotEmpty &&
        !approval.sourceRoomId.startsWith('direct:');
    return Container(
      key: ValueKey('approval-card-${approval.id}'),
      width: double.infinity,
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: isDark
            ? Colors.black.withValues(alpha: 0.20)
            : Colors.white.withValues(alpha: 0.78),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: color.withValues(alpha: 0.42), width: 0.9),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 5,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                decoration: BoxDecoration(
                  color: color.withValues(alpha: 0.14),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  _approvalStatusLabel(s, approval.status),
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w800,
                    color: color,
                  ),
                ),
              ),
              if (fromBotRoom)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 7,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.violet.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    s.t('🤖 봇 대화방에서 전달됨', '🤖 Relayed from bot room'),
                    style: const TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.violet,
                    ),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 7),
          Text(
            approval.title,
            style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w800),
          ),
          if (approval.summary.trim().isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              approval.summary,
              style: TextStyle(
                fontSize: 12,
                height: 1.34,
                color: isDark ? AppColors.darkSoft : AppColors.lightMuted,
              ),
            ),
          ],
          if (!approval.isPending && selectedOption.isNotEmpty) ...[
            const SizedBox(height: 6),
            Container(
              key: ValueKey('approval-selected-${approval.id}'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
              decoration: BoxDecoration(
                color: color.withValues(alpha: 0.10),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(
                  color: color.withValues(alpha: 0.32),
                  width: 0.8,
                ),
              ),
              child: Text(
                s.t('선택: $selectedOption', 'Selected: $selectedOption'),
                style: TextStyle(
                  fontSize: 12,
                  height: 1.32,
                  fontWeight: FontWeight.w800,
                  color: color,
                ),
              ),
            ),
          ],
          if (!approval.isPending &&
              decisionNote.isNotEmpty &&
              decisionNote != selectedOption) ...[
            const SizedBox(height: 6),
            Text(
              s.t('메모: $decisionNote', 'Note: $decisionNote'),
              style: const TextStyle(fontSize: 11.5, height: 1.3),
            ),
          ],
          if (showChoiceButtons) ...[
            ..._buildApprovalChoiceSection(s, approval, submitting, isDark),
          ] else if (approval.isPending) ...[
            const SizedBox(height: 9),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                FilledButton(
                  key: ValueKey('approval-approve-${approval.id}'),
                  style: FilledButton.styleFrom(
                    backgroundColor: AppColors.emerald,
                    minimumSize: const Size(0, 32),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                  ),
                  onPressed: submitting
                      ? null
                      : () => _decideApproval(approval, 'approved'),
                  child: Text(
                    s.t('승인', 'Approve'),
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
                OutlinedButton(
                  key: ValueKey('approval-reject-${approval.id}'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.rose,
                    minimumSize: const Size(0, 32),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                  ),
                  onPressed: submitting
                      ? null
                      : () => _decideApproval(approval, 'rejected'),
                  child: Text(
                    s.t('거절', 'Reject'),
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
                OutlinedButton(
                  key: ValueKey('approval-revise-${approval.id}'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(0, 32),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                  ),
                  onPressed: submitting
                      ? null
                      : () => _showReviseApprovalDialog(approval),
                  child: Text(
                    s.t('수정 요청', 'Revise'),
                    style: const TextStyle(fontSize: 12),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  /// Multi-choice section for pending approvals with server-provided
  /// `options`: full-width option buttons (>= 48dp, wrapping gracefully for
  /// long Korean labels), a subtle divider, then a quiet secondary
  /// [거절] / [직접 입력 / 수정 요청] row that both keep a 48dp tap target.
  List<Widget> _buildApprovalChoiceSection(
    AppStrings s,
    HumanApproval approval,
    bool submitting,
    bool isDark,
  ) {
    return [
      const SizedBox(height: 9),
      for (var i = 0; i < approval.options.length; i++) ...[
        if (i > 0) const SizedBox(height: 6),
        _buildApprovalOptionButton(s, approval, i, submitting),
      ],
      const SizedBox(height: 10),
      Divider(
        height: 1,
        thickness: 0.8,
        color: isDark
            ? Colors.white.withValues(alpha: 0.08)
            : Colors.black.withValues(alpha: 0.07),
      ),
      const SizedBox(height: 8),
      Row(
        children: [
          Expanded(
            child: OutlinedButton(
              key: ValueKey('approval-reject-${approval.id}'),
              style: OutlinedButton.styleFrom(
                foregroundColor: AppColors.rose,
                minimumSize: const Size(0, 48),
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              onPressed: submitting
                  ? null
                  : () => _decideApproval(approval, 'rejected'),
              child: Text(
                s.t('거절', 'Reject'),
                style: const TextStyle(fontSize: 12),
                textAlign: TextAlign.center,
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: OutlinedButton(
              key: ValueKey('approval-revise-${approval.id}'),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(0, 48),
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              onPressed: submitting
                  ? null
                  : () => _showReviseApprovalDialog(approval),
              child: Text(
                s.t('직접 입력 / 수정 요청', 'Custom note / Revise'),
                style: const TextStyle(fontSize: 12),
                textAlign: TextAlign.center,
              ),
            ),
          ),
        ],
      ),
    ];
  }

  /// One full-width choice button. The first option is emphasized — filled
  /// emerald when its label marks it as recommended (추천/recommended), tonal
  /// otherwise — and remaining options render as outlined buttons. All grow
  /// vertically so wrapped multi-line labels never clip.
  Widget _buildApprovalOptionButton(
    AppStrings s,
    HumanApproval approval,
    int index,
    bool submitting,
  ) {
    final label = approval.options[index].trim();
    final recommended =
        label.contains('추천') ||
        label.toLowerCase().contains('recommended');
    final onPressed = submitting
        ? null
        : () => _decideApproval(approval, 'approved', selectedOption: label);
    final labelStyle = TextStyle(
      fontSize: 12.5,
      height: 1.3,
      fontWeight: index == 0 ? FontWeight.w700 : FontWeight.w600,
    );
    if (index == 0) {
      // Recommended first option: filled emerald. Otherwise tonal, so the
      // emphasized pick still reads softer than the primary action color.
      final recommendedStyle = FilledButton.styleFrom(
        backgroundColor: AppColors.emerald,
        foregroundColor: Colors.white,
        minimumSize: const Size(double.infinity, 48),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        alignment: Alignment.centerLeft,
      );
      final tonalStyle = FilledButton.styleFrom(
        minimumSize: const Size(double.infinity, 48),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        alignment: Alignment.centerLeft,
      );
      return recommended
          ? FilledButton(
              key: ValueKey('approval-option-${approval.id}-$index'),
              style: recommendedStyle,
              onPressed: onPressed,
              child: Text(
                label,
                style: labelStyle,
                textAlign: TextAlign.start,
              ),
            )
          : FilledButton.tonal(
              key: ValueKey('approval-option-${approval.id}-$index'),
              style: tonalStyle,
              onPressed: onPressed,
              child: Text(
                label,
                style: labelStyle,
                textAlign: TextAlign.start,
              ),
            );
    }
    return OutlinedButton(
      key: ValueKey('approval-option-${approval.id}-$index'),
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(double.infinity, 48),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        alignment: Alignment.centerLeft,
      ),
      onPressed: onPressed,
      child: Text(label, style: labelStyle, textAlign: TextAlign.start),
    );
  }

  String _formatClock(String iso, AppStrings s) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      final h12 = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
      final mm = dt.minute.toString().padLeft(2, '0');
      final isAm = dt.hour < 12;
      if (s.isEnglish) return '$h12:$mm ${isAm ? 'AM' : 'PM'}';
      return '${isAm ? '오전' : '오후'} $h12:$mm';
    } catch (_) {
      return '';
    }
  }

  String _dateKey(String iso) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      return '${dt.year}-${dt.month}-${dt.day}';
    } catch (_) {
      return '';
    }
  }

  DateTime? _parseMessageTime(String iso) {
    try {
      return DateTime.parse(iso).toLocal();
    } catch (_) {
      return null;
    }
  }

  bool _withinGroupWindow(
    DateTime? prevTime,
    DateTime? curTime, [
    Duration window = const Duration(minutes: 5),
  ]) {
    if (prevTime == null || curTime == null) return false;
    final diff = curTime.difference(prevTime);
    if (diff.isNegative) return false;
    return diff <= window;
  }

  bool _isTimeGap(DateTime? prevTime, DateTime? curTime) {
    if (prevTime == null || curTime == null) return false;
    return curTime.difference(prevTime) >= const Duration(minutes: 30);
  }

  String _formatTimeGapClock(DateTime dt) {
    return DateFormat('HH:mm').format(dt);
  }

  String _formatDateBadge(String iso, AppStrings s) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      if (s.isEnglish) {
        return DateFormat('EEE, MMM d, y').format(dt);
      }
      const weekdays = ['월', '화', '수', '목', '금', '토', '일'];
      final wd = weekdays[(dt.weekday - 1).clamp(0, 6)];
      return '${dt.year}년 ${dt.month}월 ${dt.day}일 $wd요일';
    } catch (_) {
      return '';
    }
  }

  String _monogram(String name) {
    final clean = name.trim();
    if (clean.isEmpty) return '?';
    final runes = clean.runes.toList();
    if (runes.first >= 0xAC00 && runes.first <= 0xD7A3) {
      return String.fromCharCodes(runes.take(2));
    }
    return String.fromCharCode(runes.first).toUpperCase();
  }

  String _senderGroupKey(TimelineMessage item, bool isGroup) {
    if (item.fromMe) return '__ME__';
    final m = item.primary;
    final target =
        (isGroup &&
            item.recipients.length == 1 &&
            !widget.controller.isMySender(m.toId))
        ? ':${m.toId}'
        : '';
    return '${m.fromId}$target';
  }

  void _openMarkdownLink(String rawUrl, {String? label}) {
    unawaited(
      showLinkSafetySheet(
        context,
        widget.controller,
        url: rawUrl,
        linkLabel: label,
        urlLauncher: widget.attachmentLauncher,
      ),
    );
  }

  void _syncComposerAutocompletes() {
    setState(() {
      if (!_syncMentionAutocomplete()) {
        _syncSlashAutocomplete();
      }
    });
  }

  bool _syncMentionAutocomplete() {
    final isMulti =
        widget.roomId == 'all' ||
        widget.roomId.startsWith('grp:') ||
        widget.roomId.startsWith('task:') ||
        widget.roomId.startsWith('peer:');
    if (!isMulti) {
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
      return false;
    }
    final text = _textCtrl.text;
    final sel = _textCtrl.selection;
    final pos = sel.isValid && sel.baseOffset >= 0
        ? sel.baseOffset.clamp(0, text.length)
        : text.length;
    final before = text.substring(0, pos);
    final match = RegExp(r'(^|\s)(@[^\s@]*)$').firstMatch(before);
    if (match == null) {
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
      return false;
    }
    final token = match.group(2)!;
    final start = pos - token.length;
    final query = token.substring(1);
    _mentionStart = start;
    _mentionEnd = pos;
    _mentionQuery = query;
    _slashStart = -1;
    _slashEnd = -1;
    _slashQuery = '';
    _slashManualOpen = false;
    return true;
  }

  void _syncSlashAutocomplete() {
    if (widget.roomId == 'history' || _mentionStart >= 0) {
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
      return;
    }
    final val = _textCtrl.value;
    if (val.composing.isValid && !val.composing.isCollapsed) {
      return;
    }
    final text = val.text;
    final sel = val.selection;
    final pos = sel.isValid && sel.baseOffset >= 0
        ? sel.baseOffset.clamp(0, text.length)
        : text.length;
    final before = text.substring(0, pos);
    final match = _slashTriggerRe.firstMatch(before);
    if (match == null) {
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
      return;
    }
    final token = match.group(1)!;
    final start = pos - token.length;
    final query = token.substring(1);
    _slashStart = start;
    _slashEnd = pos;
    _slashQuery = query;
    _slashManualOpen = false;
    _mentionStart = -1;
    _mentionEnd = -1;
    _mentionQuery = '';
  }

  void _toggleSlashMenu() {
    if (widget.roomId == 'history') return;
    final isOpen = _mentionStart < 0 && (_slashStart >= 0 || _slashManualOpen);
    setState(() {
      if (isOpen) {
        _slashManualOpen = false;
        _slashStart = -1;
        _slashEnd = -1;
        _slashQuery = '';
      } else {
        _slashManualOpen = true;
        _slashStart = -1;
        _slashEnd = -1;
        _slashQuery = '';
        _mentionStart = -1;
        _mentionEnd = -1;
        _mentionQuery = '';
      }
    });
  }

  List<_SlashMacro> _filteredSlashMacros() {
    if (_slashStart < 0 && !_slashManualOpen) return const [];
    final q = _slashManualOpen ? '' : _slashQuery;
    return _allSlashMacros.where((m) => m.matchesQuery(q)).toList();
  }

  void _insertSlashMacro(_SlashMacro macro, AppStrings s) {
    final val = _textCtrl.value;
    if (val.composing.isValid && !val.composing.isCollapsed) {
      return;
    }
    final prompt = macro.displayPrompt(s);
    final text = val.text;
    String nextText;
    int caret;
    if (_slashStart >= 0 && _slashEnd >= _slashStart) {
      final start = _slashStart.clamp(0, text.length);
      final end = _slashEnd.clamp(start, text.length);
      nextText = text.replaceRange(start, end, prompt);
      caret = start + prompt.length;
    } else {
      final sel = val.selection;
      final insertAt = sel.isValid && sel.baseOffset >= 0
          ? sel.baseOffset.clamp(0, text.length)
          : text.length;
      final needsLeadingSpace =
          insertAt > 0 && !RegExp(r'\s').hasMatch(text[insertAt - 1]);
      final insertion = needsLeadingSpace ? ' $prompt' : prompt;
      nextText = text.replaceRange(insertAt, insertAt, insertion);
      caret = insertAt + insertion.length;
    }
    _textCtrl.value = TextEditingValue(
      text: nextText,
      selection: TextSelection.collapsed(offset: caret),
      composing: TextRange.empty,
    );
    setState(() {
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _slashManualOpen = false;
    });
  }

  List<_MentionCandidate> _buildMentionCandidates(
    AppStrings s,
    List<PeerInfo> members,
  ) {
    if (_mentionStart < 0) return const [];
    final q = _mentionQuery.trim().toLowerCase();
    final out = <_MentionCandidate>[];
    if (q.isEmpty ||
        'all'.startsWith(q) ||
        '전체'.startsWith(q) ||
        '모두'.startsWith(q)) {
      out.add(
        _MentionCandidate(
          isAll: true,
          label: s.isEnglish ? 'all' : '전체',
          subtitle: s.t('방의 모든 대상에게 전송', 'Send to everyone in room'),
        ),
      );
    }
    final sorted = List<PeerInfo>.from(members)
      ..sort((a, b) {
        final oa = a.isOnline ? 0 : 1;
        final ob = b.isOnline ? 0 : 1;
        if (oa != ob) return oa.compareTo(ob);
        return a.label.compareTo(b.label);
      });
    for (final bot in sorted) {
      final label = bot.label.toLowerCase();
      final alias = (bot.alias ?? '').toLowerCase();
      if (q.isEmpty || label.contains(q) || alias.contains(q)) {
        out.add(
          _MentionCandidate(
            peer: bot,
            label: bot.label,
            subtitle: bot.isOnline ? 'ON' : 'OFF',
          ),
        );
      }
    }
    return out;
  }

  void _insertMention(_MentionCandidate item) {
    final text = _textCtrl.text;
    final start = _mentionStart.clamp(0, text.length);
    final end = _mentionEnd.clamp(start, text.length);
    final replacement = '@${item.label} ';
    final nextText = text.replaceRange(start, end, replacement);
    final caret = start + replacement.length;
    _textCtrl.value = TextEditingValue(
      text: nextText,
      selection: TextSelection.collapsed(offset: caret),
    );
    setState(() {
      if (item.isAll) {
        _mentionIds.clear();
      } else if (item.peer != null) {
        _mentionIds.add(item.peer!.id);
      }
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
    });
  }

  Future<void> _showRenameRoomDialog(AppStrings s) async {
    final room = widget.controller.roomById(widget.roomId);
    final ctrl = TextEditingController(text: room?.name ?? '');
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(s.t('방 이름 변경', 'Rename Room')),
        content: TextField(
          key: const ValueKey('rename-room-input'),
          controller: ctrl,
          autofocus: true,
          maxLength: 48,
          decoration: InputDecoration(
            labelText: s.t('새 방 이름', 'New room name'),
            hintText: s.t('비우면 멤버 이름으로 표시', 'Leave blank for member names'),
          ),
          onSubmitted: (_) => Navigator.of(ctx).pop(true),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('rename-room-save-btn'),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('저장', 'Save')),
          ),
        ],
      ),
    );
    final nextName = ctrl.text.trim();
    if (confirmed != true || !mounted) return;
    try {
      await widget.controller.updateGroupRoom(
        roomId: widget.roomId,
        name: nextName,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('방 이름을 변경했습니다.', 'Room name updated.'))),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('변경 실패: $e', 'Rename failed: $e'))),
      );
    }
  }

  Future<void> _showEditMembersSheet(AppStrings s) async {
    final room = widget.controller.roomById(widget.roomId);
    final selected = <String>{...(room?.members ?? const [])};
    final bots = widget.controller.botPeers;

    final saved = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) => AppSheetSafeArea(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Text(
                    s.t('그룹 멤버 편집', 'Edit Group Members'),
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const Spacer(),
                  if (bots.any((b) => b.isOnline))
                    TextButton(
                      onPressed: () {
                        setModalState(() {
                          selected
                            ..clear()
                            ..addAll(
                              bots.where((b) => b.isOnline).map((b) => b.id),
                            );
                        });
                      },
                      child: Text(s.t('온라인만 선택', 'Select online')),
                    ),
                ],
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final b in bots)
                    Opacity(
                      opacity: b.isOnline ? 1.0 : 0.48,
                      child: FilterChip(
                        avatar: Container(
                          width: 8,
                          height: 8,
                          decoration: BoxDecoration(
                            color: b.isOnline
                                ? AppColors.emerald
                                : Colors.transparent,
                            shape: BoxShape.circle,
                            border: b.isOnline
                                ? null
                                : Border.all(
                                    color: AppColors.darkMuted,
                                    width: 1.6,
                                  ),
                          ),
                        ),
                        label: Text(
                          b.isOnline
                              ? b.label
                              : '${b.label} (${s.t('오프라인', 'Off')})',
                        ),
                        selected: selected.contains(b.id),
                        onSelected: (v) {
                          setModalState(() {
                            if (v) {
                              selected.add(b.id);
                            } else {
                              selected.remove(b.id);
                            }
                          });
                        },
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  key: const ValueKey('edit-members-save-btn'),
                  onPressed: selected.isEmpty
                      ? null
                      : () => Navigator.of(ctx).pop(true),
                  child: Text(s.t('멤버 저장', 'Save Members')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    if (saved != true || !mounted) return;
    try {
      await widget.controller.updateGroupRoom(
        roomId: widget.roomId,
        memberIds: selected.toList(),
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(s.t('그룹 멤버를 업데이트했습니다.', 'Group members updated.')),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('저장 실패: $e', 'Update failed: $e'))),
      );
    }
  }

  Future<void> _confirmDeleteRoom(AppStrings s) async {
    final title = widget.controller.roomTitle(widget.roomId);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(s.t('그룹방 삭제', 'Delete Group Room')),
        content: Text(
          s.t('"$title" 그룹방을 삭제하시겠습니까?', 'Delete group room "$title"?'),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('delete-room-confirm-btn'),
            style: FilledButton.styleFrom(backgroundColor: AppColors.rose),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('삭제', 'Delete')),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await widget.controller.deleteGroupRoom(widget.roomId);
      if (!mounted) return;
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('삭제 실패: $e', 'Delete failed: $e'))),
      );
    }
  }

  Future<void> _showInviteToGroupSheet(
    AppStrings s,
    PeerInfo directPeer,
  ) async {
    final nameCtrl = TextEditingController();
    final selected = <String>{directPeer.id};
    final bots = widget.controller.botPeers;
    ChatRoomInfo? createdRoom;

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) => AppSheetSafeArea(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                s.t('그룹방 초대', 'Invite to Group'),
                style: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: nameCtrl,
                decoration: InputDecoration(
                  labelText: s.t('그룹방 이름', 'Group Name'),
                  hintText: s.t(
                    '비우면 멤버 이름으로 자동 표시',
                    'Leave blank to use member names',
                  ),
                ),
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final b in bots)
                    Opacity(
                      opacity: b.isOnline ? 1.0 : 0.48,
                      child: FilterChip(
                        avatar: Container(
                          width: 8,
                          height: 8,
                          decoration: BoxDecoration(
                            color: b.isOnline
                                ? AppColors.emerald
                                : Colors.transparent,
                            shape: BoxShape.circle,
                            border: b.isOnline
                                ? null
                                : Border.all(
                                    color: AppColors.darkMuted,
                                    width: 1.6,
                                  ),
                          ),
                        ),
                        label: Text(
                          b.isOnline
                              ? b.label
                              : '${b.label} (${s.t('오프라인', 'Off')})',
                        ),
                        selected: selected.contains(b.id),
                        onSelected: (v) {
                          setModalState(() {
                            if (v) {
                              selected.add(b.id);
                            } else {
                              selected.remove(b.id);
                            }
                          });
                        },
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: selected.isEmpty
                      ? null
                      : () async {
                          createdRoom = await widget.controller.createGroupRoom(
                            name: nameCtrl.text.trim(),
                            memberIds: selected.toList(),
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                        },
                  child: Text(s.t('그룹방 열기', 'Open Group Room')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    if (createdRoom != null && mounted) {
      _textFocus.unfocus();
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(
          builder: (_) => ChatRoomScreen(
            controller: widget.controller,
            roomId: createdRoom!.id,
          ),
        ),
      );
    }
  }

  Future<void> _wakePeer(AppStrings s, PeerInfo peer) async {
    try {
      final msg = await widget.controller.wakePeer(peer.id);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('깨우기 실패: $e', 'Wake failed: $e'))),
      );
    }
  }

  Future<void> _interruptWorkingBots(AppStrings s) async {
    if (_interrupting) return;
    setState(() => _interrupting = true);
    try {
      final ok = await widget.controller.interruptWorkingBotsInRoom(
        widget.roomId,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              ok
                  ? s.t('⏹ 작업 중단을 요청했습니다.', '⏹ Stop requested.')
                  : s.t('중단할 작업이 없거나 요청에 실패했습니다.', 'No active task to stop.'),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('중단 요청 실패: $e', 'Stop failed: $e'))),
        );
    } finally {
      if (mounted) setState(() => _interrupting = false);
    }
  }

  Future<void> _cancelPendingMessage(AppStrings s, ChatMessage msg) async {
    if (_cancellingMsgIds.contains(msg.id)) return;
    setState(() => _cancellingMsgIds.add(msg.id));
    try {
      final result = await widget.controller.cancelPendingMessageDetailed(
        msg.id,
        roomId: widget.roomId,
      );
      if (!mounted) return;
      if (result == CancelPendingResult.alreadyDelivered) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 2),
              content: Text(
                s.t(
                  '이미 전달 완료되어 대기 목록에서 정리했습니다.',
                  'Already delivered; cleared from queue.',
                ),
              ),
            ),
          );
      } else if (result == CancelPendingResult.notFound) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 2),
              content: Text(
                s.t(
                  '서버에 남아 있지 않아 대기 목록에서 정리했습니다.',
                  'Already removed on server; cleared from queue.',
                ),
              ),
            ),
          );
      }
      // CancelPendingResult.cancelled: the chip disappears immediately via
      // the controller's local cache removal; no extra feedback needed.
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('전송 취소 실패: $e', 'Cancel failed: $e'))),
        );
    } finally {
      if (mounted) setState(() => _cancellingMsgIds.remove(msg.id));
    }
  }

  Widget _buildInterruptBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required ColorScheme cs,
    required List<PeerInfo> members,
    required List<TypingPeerStatus> typingPeers,
  }) {
    final workingMembers = members
        .where(
          (b) =>
              b.isOnline &&
              !b.isHuman &&
              !b.muted &&
              (b.isWorking || b.isWaiting),
        )
        .toList();
    final isWaiting =
        workingMembers.any((b) => b.isWaiting) ||
        typingPeers.any((t) => t.phase == 'waiting');
    final accent = isWaiting
        ? AppColors.amber
        : (isDark ? AppColors.teal : AppColors.lightTeal);

    final String statusLabel;
    if (workingMembers.isNotEmpty) {
      final first = workingMembers.first;
      statusLabel = workingMembers.length == 1
          ? (first.isWaiting
                ? s.t(
                    '${first.label} 승인 대기 중…',
                    '${first.label} awaiting approval…',
                  )
                : s.t('${first.label} 작업 중…', '${first.label} working…'))
          : s.t(
              '${first.label} 외 ${workingMembers.length - 1}명 작업 중…',
              '${first.label} +${workingMembers.length - 1} working…',
            );
    } else {
      final first = typingPeers.first;
      statusLabel = typingPeers.length == 1
          ? '${first.name} · ${first.label}'
          : s.t(
              '${first.name} 외 ${typingPeers.length - 1}명 응답 준비 중…',
              '${first.name} +${typingPeers.length - 1} preparing reply…',
            );
    }

    return Container(
      key: const ValueKey('chat-interrupt-bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: isDark ? 0.11 : 0.08),
        border: Border(
          top: BorderSide(
            color: accent.withValues(alpha: isDark ? 0.30 : 0.24),
            width: 0.7,
          ),
        ),
      ),
      child: Row(
        children: [
          Container(
            width: 7,
            height: 7,
            decoration: BoxDecoration(color: accent, shape: BoxShape.circle),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: Text(
              statusLabel,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: cs.onSurface.withValues(alpha: 0.88),
              ),
            ),
          ),
          const SizedBox(width: 8),
          Material(
            color: AppColors.rose.withValues(alpha: isDark ? 0.18 : 0.12),
            borderRadius: BorderRadius.circular(999),
            child: InkWell(
              key: const ValueKey('chat-interrupt-bot-btn'),
              borderRadius: BorderRadius.circular(999),
              onTap: _interrupting ? null : () => _interruptWorkingBots(s),
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 4,
                ),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(
                    color: AppColors.rose.withValues(
                      alpha: isDark ? 0.55 : 0.45,
                    ),
                  ),
                ),
                child: Text(
                  s.t('■ 중지', '■ Stop'),
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: isDark
                        ? const Color(0xFFFDA4AF)
                        : const Color(0xFFBE123C),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPendingQueueBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required ColorScheme cs,
    required bool isMulti,
    required List<ChatMessage> pendingOutgoing,
  }) {
    final badgeBg = AppColors.amber.withValues(alpha: isDark ? 0.16 : 0.14);
    final chipBg = isDark ? const Color(0xFF261E10) : const Color(0xFFFFFBEB);
    final chipBorder = AppColors.amber.withValues(alpha: isDark ? 0.45 : 0.42);
    final textColor = isDark
        ? const Color(0xFFF6C87C)
        : const Color(0xFF92400E);

    return Container(
      key: const ValueKey('chat-pending-queue-bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: AppColors.amber.withValues(alpha: isDark ? 0.09 : 0.08),
        border: Border(
          top: BorderSide(
            color: AppColors.amber.withValues(alpha: isDark ? 0.30 : 0.25),
            width: 0.7,
          ),
        ),
      ),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
            decoration: BoxDecoration(
              color: badgeBg,
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              s.t(
                '⏳ 대기 중 (${pendingOutgoing.length})',
                '⏳ Queued (${pendingOutgoing.length})',
              ),
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                color: isDark ? AppColors.amber : const Color(0xFFB45309),
              ),
            ),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (var i = 0; i < pendingOutgoing.length; i++) ...[
                    if (i > 0) const SizedBox(width: 6),
                    Builder(
                      builder: (_) {
                        final msg = pendingOutgoing[i];
                        final cancelling = _cancellingMsgIds.contains(msg.id);
                        final cleanText = msg.text
                            .replaceAll(RegExp(r'\s+'), ' ')
                            .trim();
                        final preview = cleanText.isNotEmpty
                            ? cleanText
                            : (msg.attachments.isNotEmpty
                                  ? '📎 ${msg.attachments.first.name}'
                                  : s.t('(내용 없음)', '(empty)'));
                        final targetLabel = isMulti && msg.toId.isNotEmpty
                            ? '@${widget.controller.peerLabelById(msg.toId)} '
                            : '';
                        return Container(
                          padding: const EdgeInsets.fromLTRB(9, 3, 4, 3),
                          decoration: BoxDecoration(
                            color: chipBg,
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(color: chipBorder),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              ConstrainedBox(
                                constraints: const BoxConstraints(
                                  maxWidth: 155,
                                ),
                                child: Text(
                                  '$targetLabel$preview',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 11.5,
                                    fontWeight: FontWeight.w500,
                                    color: textColor,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 4),
                              Tooltip(
                                message: s.t('전송 취소', 'Cancel queued message'),
                                child: InkWell(
                                  key: ValueKey(
                                    'chat-cancel-pending-${msg.id}',
                                  ),
                                  borderRadius: BorderRadius.circular(999),
                                  onTap: cancelling
                                      ? null
                                      : () => _cancelPendingMessage(s, msg),
                                  child: Padding(
                                    padding: const EdgeInsets.all(2),
                                    child: Icon(
                                      Icons.close_rounded,
                                      size: 14,
                                      color: cancelling
                                          ? cs.onSurface.withValues(alpha: 0.35)
                                          : textColor,
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        );
                      },
                    ),
                  ],
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  List<TimelineMessage> _collectSummaryItems(
    List<TimelineMessage> timeline,
    String scope,
  ) {
    final valid = timeline
        .where((item) => item.primary.text.trim().isNotEmpty)
        .toList();
    if (valid.isEmpty) return const [];
    if (scope == 'latest_round') {
      final lastMineIdx = valid.lastIndexWhere((it) => it.fromMe);
      if (lastMineIdx >= 0) {
        final slice = valid.sublist(lastMineIdx);
        if (slice.length > 1) return slice;
      }
      return valid.length <= 15 ? valid : valid.sublist(valid.length - 15);
    }
    if (scope == 'last_15') {
      return valid.length <= 15 ? valid : valid.sublist(valid.length - 15);
    }
    if (scope == 'last_30') {
      return valid.length <= 30 ? valid : valid.sublist(valid.length - 30);
    }
    final botOnly = valid.where((it) => !it.fromMe).toList();
    return botOnly.length <= 20
        ? botOnly
        : botOnly.sublist(botOnly.length - 20);
  }

  Future<void> _showSummarizeSheet(
    AppStrings s,
    List<PeerInfo> members,
    List<TimelineMessage> timeline,
  ) async {
    final bots = members.isNotEmpty ? members : widget.controller.botPeers;
    if (bots.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(s.t('정리할 봇이 없습니다.', 'No bots available to summarize.')),
        ),
      );
      return;
    }
    String selectedBotId =
        bots.where((b) => b.isOnline && !b.muted).firstOrNull?.id ??
        bots.first.id;
    String scope = 'latest_round';
    final promptCtrl = TextEditingController(
      text: s.t(
        '아래 그룹 대화방에 모인 에이전트별 의견을 공통점·차이점·핵심 결론 순으로 한 번에 정리해 줘.',
        'Summarize the agent opinions below by commonalities, differences, and key conclusions.',
      ),
    );

    final shouldSend = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) {
          final items = _collectSummaryItems(timeline, scope);
          return AppSheetSafeArea(
            padding: const EdgeInsets.all(20),
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.t('📋 그룹 의견 한 번에 정리', '📋 Summarize Group Opinions'),
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('정리할 봇', 'Summarizer bot'),
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final b in bots)
                        ChoiceChip(
                          label: Text(
                            '${b.label}${b.isOnline ? '' : ' (OFF)'}',
                            style: const TextStyle(fontSize: 12),
                          ),
                          selected: selectedBotId == b.id,
                          onSelected: (_) =>
                              setModalState(() => selectedBotId = b.id),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('포함 범위', 'Scope'),
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final entry in [
                        ('latest_round', s.t('최근 라운드', 'Latest round')),
                        ('last_15', s.t('최근 15건', 'Last 15')),
                        ('last_30', s.t('최근 30건', 'Last 30')),
                        ('bots_20', s.t('봇 발언만 20건', 'Bots only (20)')),
                      ])
                        ChoiceChip(
                          label: Text(
                            entry.$2,
                            style: const TextStyle(fontSize: 12),
                          ),
                          selected: scope == entry.$1,
                          onSelected: (_) =>
                              setModalState(() => scope = entry.$1),
                        ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Text(
                    s.t(
                      '포함될 메시지: ${items.length}건',
                      'Messages included: ${items.length}',
                    ),
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.darkMuted,
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: promptCtrl,
                    minLines: 2,
                    maxLines: 4,
                    decoration: InputDecoration(
                      labelText: s.t('정리 지시문', 'Summary instruction'),
                    ),
                  ),
                  const SizedBox(height: 14),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      key: const ValueKey('summarize-send-btn'),
                      onPressed: items.isEmpty
                          ? null
                          : () => Navigator.of(ctx).pop(true),
                      child: Text(s.t('✨ 정리 요청 보내기', '✨ Send Summary Request')),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );

    final instruction = promptCtrl.text.trim();
    if (shouldSend != true || !mounted) return;

    final items = _collectSummaryItems(timeline, scope);
    if (items.isEmpty) return;

    const maxTotal = 24000;
    const maxEach = 3500;
    final lines = <String>[];
    var used = 0;
    for (final it in items) {
      final who = it.fromMe
          ? s.t('나', 'Me')
          : widget.controller.senderLabelFor(it.primary);
      final body = it.primary.text.trim();
      final clipped = body.length > maxEach
          ? '${body.substring(0, maxEach)}…'
          : body;
      final entry = '[$who]\n$clipped';
      if (used + entry.length > maxTotal && lines.isNotEmpty) {
        lines.add(s.t('… (이후 메시지 생략)', '… (remaining messages truncated)'));
        break;
      }
      lines.add(entry);
      used += entry.length;
    }

    final roomName = widget.controller.roomTitle(widget.roomId);
    final header = s.t(
      '[그룹 의견 정리 요청 · $roomName]',
      '[Group opinion summary · $roomName]',
    );
    final divider = s.t(
      '--- 모인 의견 (${items.length}건) ---',
      '--- Collected opinions (${items.length}) ---',
    );
    final footer = s.t('--- 끝 ---', '--- End ---');
    final fullText =
        '$header\n$instruction\n\n$divider\n${lines.join('\n\n')}\n$footer';

    try {
      await widget.controller.sendDirectTargetInRoom(
        roomId: widget.roomId,
        targetBotId: selectedBotId,
        text: fullText,
      );
      _scrollToBottom();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('정리 요청 실패: $e', 'Summary failed: $e'))),
      );
    }
  }

  Future<void> _toggleNotifyMute(AppStrings s, PeerInfo directPeer) async {
    final next = !directPeer.notifyMuted;
    final ok = await widget.controller.setPeerNotifyMuted(directPeer.id, next);
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            ok
                ? (next
                      ? s.t(
                          '${directPeer.label} 알림을 껐습니다',
                          'Muted alerts for ${directPeer.label}',
                        )
                      : s.t(
                          '${directPeer.label} 알림을 켰습니다',
                          'Unmuted alerts for ${directPeer.label}',
                        ))
                : s.t(
                    '알림 설정을 변경하지 못했습니다.',
                    'Failed to update alert setting.',
                  ),
          ),
        ),
      );
  }

  Future<void> _toggleAutoReadTts(AppStrings s) async {
    final next = !widget.controller.autoReadTts;
    await widget.controller.setAutoReadTts(next);
    if (!next && _speakingMsgId != null) {
      await _voice.stopSpeak();
      if (mounted) setState(() => _speakingMsgId = null);
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            next
                ? s.t(
                    '새 봇 답장을 자동으로 읽어줍니다.',
                    'Auto-Read enabled for new bot replies.',
                  )
                : s.t('자동 읽기가 꺼졌습니다.', 'Auto-Read disabled.'),
          ),
        ),
      );
  }

  Widget _buildConnectionBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required HubConnectionState connState,
  }) {
    final isConnecting = connState == HubConnectionState.connecting;
    final isReconnecting = connState == HubConnectionState.reconnecting;
    final isWarning = isConnecting || isReconnecting;
    final bgColor = isWarning
        ? (isDark
              ? AppColors.amber.withValues(alpha: 0.16)
              : const Color(0xFFFFFBEB))
        : (isDark
              ? AppColors.rose.withValues(alpha: 0.16)
              : const Color(0xFFFFF1F2));
    final fgColor = isWarning
        ? (isDark ? const Color(0xFFFCD34D) : const Color(0xFFB45309))
        : (isDark ? const Color(0xFFFDA4AF) : const Color(0xFFBE123C));
    final borderColor = fgColor.withValues(alpha: isDark ? 0.35 : 0.28);
    final label = isConnecting
        ? s.t('연결 중…', 'Connecting…')
        : isReconnecting
        ? s.t('재연결 중…', 'Reconnecting…')
        : s.t('오프라인 · 연결 끊김', 'Offline · Disconnected');

    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        key: const ValueKey('chat-connection-banner'),
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
        decoration: BoxDecoration(
          color: bgColor,
          border: Border(bottom: BorderSide(color: borderColor, width: 0.8)),
        ),
        child: Row(
          children: [
            if (isWarning)
              SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: fgColor,
                ),
              )
            else
              Icon(Icons.cloud_off_rounded, size: 16, color: fgColor),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                label,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: fgColor,
                ),
              ),
            ),
            const SizedBox(width: 6),
            TextButton(
              key: const ValueKey('chat-connection-retry-btn'),
              style: TextButton.styleFrom(
                foregroundColor: fgColor,
                visualDensity: VisualDensity.compact,
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                minimumSize: const Size(0, 30),
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              onPressed: () => unawaited(_retryConnection()),
              child: Text(
                s.t('다시 연결', 'Retry'),
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildHubVoiceCallLink(
    BuildContext context, {
    required AppStrings s,
    required Color color,
    required HubBotInfo hubbot,
  }) {
    return Padding(
      padding: const EdgeInsets.only(left: 6),
      child: Semantics(
        button: true,
        label: s.t('허브봇 음성 통화', 'HubBot voice call'),
        child: Tooltip(
          message: s.t(
            '허브봇 음성 통화 (AI 자율)',
            'HubBot voice call (AI autonomous)',
          ),
          child: Material(
            color: Colors.transparent,
            child: InkWell(
              key: const ValueKey('hubbot-voice-call-btn'),
              borderRadius: BorderRadius.circular(999),
              onTap: () {
                final peer = hubbot.toVirtualPeerInfo();
                Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => VoiceCallScreen(
                      controller: widget.controller,
                      peer: peer,
                      roomId: widget.roomId,
                      voiceService: widget.voiceService,
                    ),
                  ),
                );
              },
              child: Container(
                constraints: const BoxConstraints(minHeight: 22),
                padding: const EdgeInsets.symmetric(
                  horizontal: 7,
                  vertical: 2,
                ),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(
                    color: color.withValues(alpha: 0.45),
                    width: 0.9,
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.call_rounded, size: 11, color: color),
                    const SizedBox(width: 3),
                    Text(
                      s.t('통화', 'Call'),
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                        height: 1.1,
                        color: color,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildHubBotNeedsYouBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required int count,
  }) {
    final bgColor = isDark
        ? AppColors.alertStripDark
        : AppColors.alertStripLight;
    final accentFg = isDark ? AppColors.docAmber : const Color(0xFF92400E);
    final detailFg = isDark ? const Color(0xFFFDE68A) : const Color(0xFF7C2D12);
    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        key: const ValueKey('chat-hubbot-needs-you-banner'),
        width: double.infinity,
        padding: const EdgeInsets.fromLTRB(12, 4, 6, 4),
        decoration: BoxDecoration(
          color: bgColor,
          border: Border(
            bottom: BorderSide(
              color: AppColors.docAmber.withValues(alpha: isDark ? 0.30 : 0.22),
              width: 0.9,
            ),
          ),
        ),
        child: Row(
          children: [
            Container(
              width: 22,
              height: 22,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: AppColors.docAmber.withValues(alpha: 0.16),
                shape: BoxShape.circle,
              ),
              child: Icon(
                Icons.notifications_active_rounded,
                size: 13,
                color: accentFg,
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                s.t(
                  '확인 필요 $count건',
                  '$count need you',
                ),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  height: 1.25,
                  fontWeight: FontWeight.w600,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: detailFg,
                ),
              ),
            ),
            const SizedBox(width: 4),
            Semantics(
              button: true,
              label: s.t('확인 필요 항목 열기', 'Open items that need you'),
              child: TextButton(
                key: const ValueKey('chat-hubbot-scan-btn'),
                style: TextButton.styleFrom(
                  foregroundColor: accentFg,
                  minimumSize: const Size(48, 36),
                  tapTargetSize: MaterialTapTargetSize.padded,
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                  visualDensity: VisualDensity.compact,
                  textStyle: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                onPressed: () => showHubBotOpsSheet(
                  context,
                  widget.controller,
                  onOpenRoom: _openRoomFromHubBotOps,
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(s.t('확인하기', 'Review')),
                    const SizedBox(width: 1),
                    const Icon(Icons.chevron_right_rounded, size: 16),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // Header-diet bell popover: `🔔 알림 및 빠른 도구`
  // ---------------------------------------------------------------------------

  void _closeQuickTools() {
    if (!_quickToolsOpen) return;
    setState(() => _quickToolsOpen = false);
  }

  void _toggleQuickTools() {
    setState(() => _quickToolsOpen = !_quickToolsOpen);
  }

  Widget _quickToolsSmallButton({
    required Key buttonKey,
    required String label,
    required bool isDark,
    required Color fg,
    required VoidCallback onTap,
  }) {
    return Material(
      color: isDark ? const Color(0x1FFFFFFF) : Colors.white,
      borderRadius: BorderRadius.circular(AppRadius.sm),
      child: InkWell(
        key: buttonKey,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 34),
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 7),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(AppRadius.sm),
            border: Border.all(
              color: AppColors.docAmber.withValues(alpha: isDark ? 0.38 : 0.3),
              width: 1,
            ),
          ),
          child: Text(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 11.5,
              height: 1.15,
              fontWeight: FontWeight.w700,
              letterSpacing: -0.1,
              color: fg,
            ),
          ),
        ),
      ),
    );
  }

  Widget _quickToolTile(
    ({IconData icon, String label, VoidCallback onTap}) tool, {
    required bool isDark,
    required Color ink,
    required Color accent,
  }) {
    return Semantics(
      button: true,
      label: tool.label,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          borderRadius: BorderRadius.circular(AppRadius.sm),
          onTap: tool.onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 5, horizontal: 1),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 30,
                  height: 30,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: isDark
                        ? const Color(0xFF1E2836)
                        : const Color(0xFFF1F5FA),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Icon(tool.icon, size: 16, color: accent),
                ),
                const SizedBox(height: 4),
                // `FittedBox(scaleDown)` keeps every label on one unclipped
                // line inside the 75dp tile at textScale 1.3 — the ellipsis
                // stays as a last-resort guard for longer locales.
                FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    tool.label,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 10.5,
                      height: 1.15,
                      fontWeight: FontWeight.w600,
                      color: ink,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildQuickToolsPopover(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required int needsYou,
    required PeerInfo? voicePeer,
  }) {
    final surface = isDark
        ? AppColors.docSurfaceDark
        : AppColors.docSurfaceLight;
    final hairline = isDark
        ? AppColors.docHairlineDark
        : AppColors.docHairlineLight;
    final ink = isDark ? const Color(0xFFEBF1FA) : const Color(0xFF111827);
    final muted = isDark ? const Color(0xFF9FB0C7) : const Color(0xFF64748B);
    final accent = isDark ? AppColors.teal : AppColors.docBlue;
    final needsBg = isDark ? const Color(0x29F59E0B) : const Color(0xFFFFF7E8);
    final amberFg = isDark ? const Color(0xFFFBD28A) : const Color(0xFF8A5A00);
    final amberBody = isDark ? const Color(0xFFD9C7A6) : const Color(0xFF7A5210);

    void run(VoidCallback action) {
      _closeQuickTools();
      action();
    }

    final tools = <({IconData icon, String label, VoidCallback onTap})>[
      (
        icon: Icons.dashboard_customize_outlined,
        label: s.t('앱·모듈', 'Apps'),
        onTap: () => run(
          () => unawaited(showHubBotOpsSheet(context, widget.controller, onOpenRoom: _openRoomFromHubBotOps)),
        ),
      ),
      (
        icon: Icons.tune_rounded,
        label: s.t('설정·제어', 'Settings'),
        onTap: () => run(
          () => unawaited(showHubBotSettingsSheet(context, widget.controller)),
        ),
      ),
      (
        icon: Icons.search_rounded,
        label: s.t('검색', 'Search'),
        onTap: () => run(() {
          if (_zenMode) unawaited(_setZenMode(false));
          _toggleSearch();
        }),
      ),
      (
        icon: Icons.groups_2_outlined,
        label: s.t('담당자', 'Assignees'),
        onTap: () => run(() => unawaited(_showEditMembersSheet(s))),
      ),
      (
        icon: Icons.call_rounded,
        label: s.t('음성 통화', 'Voice call'),
        onTap: () => run(() {
          if (voicePeer == null) return;
          unawaited(
            Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (_) => VoiceCallScreen(
                  controller: widget.controller,
                  peer: voicePeer,
                  roomId: widget.roomId,
                  voiceService: widget.voiceService,
                ),
              ),
            ),
          );
        }),
      ),
      (
        icon: widget.controller.autoReadTts
            ? Icons.volume_up_rounded
            : Icons.volume_up_outlined,
        label: s.t('소리·스피커', 'Speaker'),
        onTap: () => run(() => _toggleAutoReadTts(s)),
      ),
      (
        icon: Icons.refresh_rounded,
        label: s.t('새로고침', 'Refresh'),
        onTap: () => run(
          () => unawaited(widget.controller.loadRoomInitial(widget.roomId)),
        ),
      ),
      (
        icon: Icons.more_horiz_rounded,
        label: s.t('더보기', 'More'),
        onTap: () => run(() => _roomMenuKey.currentState?.showButtonMenu()),
      ),
    ];

    Widget row(int start) => Row(
      children: [
        for (var i = start; i < start + 4; i++) ...[
          if (i > start) const SizedBox(width: 4),
          Expanded(
            child: _quickToolTile(
              tools[i],
              isDark: isDark,
              ink: ink,
              accent: accent,
            ),
          ),
        ],
      ],
    );

    return Material(
      key: const ValueKey('chat-quick-tools-popover'),
      color: surface,
      elevation: 10,
      shadowColor: Colors.black.withValues(alpha: 0.18),
      borderRadius: BorderRadius.circular(AppRadius.card),
      clipBehavior: Clip.antiAlias,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(AppRadius.card),
          border: Border.all(color: hairline, width: 1),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 10, 4, 0),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      s.t('알림 및 빠른 도구', 'Alerts & quick tools'),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 14,
                        height: 1.2,
                        fontWeight: FontWeight.w700,
                        letterSpacing: -0.2,
                        color: ink,
                      ),
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('chat-quick-tools-close-btn'),
                    visualDensity: VisualDensity.compact,
                    padding: EdgeInsets.zero,
                    constraints: const BoxConstraints(
                      minWidth: 40,
                      minHeight: 40,
                    ),
                    tooltip: s.t('닫기', 'Close'),
                    icon: Icon(Icons.close_rounded, size: 17, color: muted),
                    onPressed: _closeQuickTools,
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 4, 12, 0),
              child: Container(
                key: const ValueKey('chat-quick-tools-needs-you'),
                width: double.infinity,
                padding: const EdgeInsets.fromLTRB(10, 9, 10, 10),
                decoration: BoxDecoration(
                  color: needsBg,
                  borderRadius: BorderRadius.circular(AppRadius.md),
                  border: Border.all(
                    color: AppColors.docAmber.withValues(
                      alpha: isDark ? 0.3 : 0.22,
                    ),
                    width: 1,
                  ),
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Icon(
                          needsYou > 0
                              ? Icons.notifications_active_rounded
                              : Icons.check_circle_outline_rounded,
                          size: 14,
                          color: amberFg,
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            needsYou > 0
                                ? s.t(
                                    '확인 필요 $needsYou건',
                                    '$needsYou need you',
                                  )
                                : s.t('확인 필요 없음', 'Nothing needs you'),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 13,
                              height: 1.2,
                              fontWeight: FontWeight.w700,
                              fontFeatures: const [
                                FontFeature.tabularFigures(),
                              ],
                              color: amberFg,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      s.t(
                        '승인·멈춤 작업이 기다리고 있습니다.',
                        'Approvals and blocked tasks are waiting.',
                      ),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11.5,
                        height: 1.35,
                        fontWeight: FontWeight.w500,
                        color: amberBody,
                      ),
                    ),
                    const SizedBox(height: 9),
                    Row(
                      children: [
                        Expanded(
                          child: _quickToolsSmallButton(
                            buttonKey: const ValueKey(
                              'chat-quick-tools-scan-btn',
                            ),
                            label: s.t('지금 점검', 'Scan now'),
                            isDark: isDark,
                            fg: amberFg,
                            onTap: () => run(
                              () => _triggerLiveHubBotScan(s),
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: _quickToolsSmallButton(
                            buttonKey: const ValueKey(
                              'chat-quick-tools-ops-btn',
                            ),
                            label: s.t('규칙·미션', 'Rules'),
                            isDark: isDark,
                            fg: amberFg,
                            onTap: () => run(
                              () => unawaited(
                                showHubBotOpsSheet(context, widget.controller, onOpenRoom: _openRoomFromHubBotOps),
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 2),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.t('빠른 도구', 'Quick tools'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11.5,
                      height: 1.2,
                      fontWeight: FontWeight.w700,
                      letterSpacing: 0.1,
                      color: muted,
                    ),
                  ),
                  const SizedBox(height: 6),
                  row(0),
                  const SizedBox(height: 4),
                  row(4),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 2, 8, 8),
              child: Material(
                color: Colors.transparent,
                child: InkWell(
                  key: const ValueKey('chat-quick-tools-settings-btn'),
                  borderRadius: BorderRadius.circular(AppRadius.sm),
                  onTap: () => run(
                    () => unawaited(
                      showHubBotSettingsSheet(context, widget.controller),
                    ),
                  ),
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 36),
                    alignment: Alignment.center,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 6,
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Flexible(
                          child: Text(
                            s.t(
                              '알림 및 도구 설정',
                              'Alerts & tools settings',
                            ),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12,
                              height: 1.2,
                              fontWeight: FontWeight.w700,
                              color: accent,
                            ),
                          ),
                        ),
                        const SizedBox(width: 1),
                        Icon(
                          Icons.chevron_right_rounded,
                          size: 16,
                          color: accent,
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
    );
  }

  Widget _buildDegradedBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required PeerInfo peer,
  }) {
    final bgColor = isDark
        ? const Color(0xFF2B2111)
        : const Color(0xFFFFFBEB);
    final accentFg = isDark ? AppColors.amber : const Color(0xFF92400E);
    final detailFg = isDark ? AppColors.darkText : const Color(0xFF78350F);
    final borderColor = accentFg.withValues(alpha: 0.42);
    final errorDetail = (peer.backendError ?? '').trim();
    final isReconnecting = widget.controller.isReconnectingPeer(peer.id);

    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        key: const ValueKey('chat-degraded-banner'),
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: bgColor,
          border: Border(bottom: BorderSide(color: borderColor, width: 0.9)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 1),
                  child: KubaiDuoIcon(
                    KubaiIconName.warning,
                    size: 16,
                    color: accentFg,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        s.t(
                          '${peer.label} API 연결이 끊어졌습니다',
                          '${peer.label} API connection is degraded',
                        ),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w700,
                          color: accentFg,
                        ),
                      ),
                      if (errorDetail.isNotEmpty) ...[
                        const SizedBox(height: 2),
                        Text(
                          errorDetail,
                          key: const ValueKey('chat-degraded-error-text'),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11.5,
                            height: 1.35,
                            fontWeight: FontWeight.w500,
                            color: detailFg,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('chat-degraded-probe-btn'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: accentFg,
                    side: BorderSide(color: accentFg.withValues(alpha: 0.55)),
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 8,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  onPressed: isReconnecting
                      ? null
                      : () => unawaited(
                          _handleDegradedReconnect(
                            context,
                            s,
                            peer,
                            mode: 'probe',
                          ),
                        ),
                  icon: isReconnecting
                      ? SizedBox(
                          width: 14,
                          height: 14,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: accentFg,
                          ),
                        )
                      : KubaiDuoIcon(
                          KubaiIconName.refresh,
                          size: 15,
                          color: accentFg,
                        ),
                  label: Text(
                    s.t('연결 재점검', 'Probe'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('chat-degraded-restart-btn'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: accentFg,
                    side: BorderSide(color: accentFg.withValues(alpha: 0.55)),
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 8,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  onPressed: isReconnecting
                      ? null
                      : () => unawaited(
                          _handleDegradedReconnect(
                            context,
                            s,
                            peer,
                            mode: 'restart',
                          ),
                        ),
                  icon: KubaiDuoIcon(
                    KubaiIconName.bolt,
                    size: 15,
                    color: accentFg,
                  ),
                  label: Text(
                    s.t('브리지 재시작', 'Restart'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _handleDegradedReconnect(
    BuildContext context,
    AppStrings s,
    PeerInfo peer, {
    required String mode,
  }) async {
    final reqMode = mode == 'restart' ? 'restart' : 'probe';
    if (reqMode == 'restart') {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (dialogCtx) => AlertDialog(
          title: Text(s.t('브리지 재시작', 'Restart Bridge')),
          content: Text(
            s.t(
              '${peer.label} 브리지 프로세스를 재시작할까요? 약 3초 뒤 자동 복구됩니다.',
              'Restart the bridge process for ${peer.label}? It will recover automatically in ~3 seconds.',
            ),
          ),
          actions: [
            TextButton(
              style: TextButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: () => Navigator.of(dialogCtx).pop(false),
              child: Text(s.t('취소', 'Cancel')),
            ),
            FilledButton(
              key: const ValueKey('chat-degraded-restart-confirm-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: () => Navigator.of(dialogCtx).pop(true),
              child: Text(s.t('재시작', 'Restart')),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }

    final result = await widget.controller.reconnectPeer(
      peer.id,
      mode: reqMode,
    );
    if (!mounted) return;
    final via = (result.deliveredVia ?? '').trim();
    final msg = result.ok
        ? (reqMode == 'restart'
                  ? s.t('브리지 재시작을 요청했습니다', 'Bridge restart requested')
                  : s.t('연결 재점검을 요청했습니다', 'Connection probe requested')) +
              (via.isNotEmpty ? ' ($via)' : '')
        : ((result.error ?? '').trim().isNotEmpty
              ? result.error!.trim()
              : s.t('재연결 요청에 실패했습니다.', 'Reconnect request failed.'));
    ScaffoldMessenger.of(this.context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 3),
          content: Text(msg),
        ),
      );
  }

  Widget _buildSearchBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required ColorScheme cs,
    required List<TimelineMessage> timeline,
    required List<int> searchMatches,
    required int activeSearchIdx,
    required int leadingOffset,
    required int totalListItems,
  }) {
    final mutedFg = cs.onSurface.withValues(alpha: isDark ? 0.78 : 0.74);
    final countText = searchMatches.isEmpty
        ? '0 / 0'
        : '${activeSearchIdx + 1} / ${searchMatches.length}';
    return Container(
      key: const Key('chat-search-bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: isDark ? AppColors.chatHeaderDark : AppColors.lightCard,
        border: Border(
          bottom: BorderSide(
            color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            width: 0.8,
          ),
        ),
      ),
      child: Row(
        children: [
          Expanded(
            child: TextField(
              key: const Key('chat-search-input'),
              controller: _searchCtrl,
              focusNode: _searchFocusNode,
              textInputAction: TextInputAction.search,
              onChanged: (val) {
                setState(() {
                  _searchQuery = val;
                  _searchMatchIndex = 0;
                });
                final nextMatches = _computeSearchMatches(timeline);
                if (nextMatches.isNotEmpty) {
                  _jumpToMessageId(
                    timeline[nextMatches.first].primary.id,
                    timeline,
                    leadingOffset: leadingOffset,
                    totalItems: totalListItems,
                  );
                }
              },
              onSubmitted: (_) => _stepSearchMatch(
                1,
                timeline,
                leadingOffset: leadingOffset,
                totalItems: totalListItems,
              ),
              style: const TextStyle(fontSize: 13.5),
              decoration: InputDecoration(
                isDense: true,
                hintText: s.t('대화 내용 검색…', 'Search messages…'),
                prefixIcon: Icon(
                  Icons.search_rounded,
                  size: 18,
                  color: mutedFg,
                ),
                prefixIconConstraints: const BoxConstraints(
                  minWidth: 32,
                  minHeight: 32,
                ),
                filled: true,
                fillColor: isDark
                    ? const Color(0xFF1A2230)
                    : const Color(0xFFF1F5F6),
                contentPadding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 8,
                ),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(10),
                  borderSide: BorderSide.none,
                ),
              ),
            ),
          ),
          const SizedBox(width: 6),
          Text(
            countText,
            key: const Key('chat-search-count'),
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: mutedFg,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          Semantics(
            button: true,
            label: s.t('이전 검색 결과', 'Previous match'),
            child: IconButton(
              key: const Key('chat-search-prev'),
              tooltip: s.t('이전 결과', 'Previous match'),
              visualDensity: VisualDensity.compact,
              padding: const EdgeInsets.all(4),
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              icon: const Icon(Icons.keyboard_arrow_up_rounded, size: 20),
              onPressed: searchMatches.isEmpty
                  ? null
                  : () => _stepSearchMatch(
                      -1,
                      timeline,
                      leadingOffset: leadingOffset,
                      totalItems: totalListItems,
                    ),
            ),
          ),
          Semantics(
            button: true,
            label: s.t('다음 검색 결과', 'Next match'),
            child: IconButton(
              key: const Key('chat-search-next'),
              tooltip: s.t('다음 결과', 'Next match'),
              visualDensity: VisualDensity.compact,
              padding: const EdgeInsets.all(4),
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              icon: const Icon(Icons.keyboard_arrow_down_rounded, size: 20),
              onPressed: searchMatches.isEmpty
                  ? null
                  : () => _stepSearchMatch(
                      1,
                      timeline,
                      leadingOffset: leadingOffset,
                      totalItems: totalListItems,
                    ),
            ),
          ),
          Semantics(
            button: true,
            label: s.t('검색 닫기', 'Close search'),
            child: IconButton(
              key: const Key('chat-search-close'),
              tooltip: s.t('검색 닫기', 'Close search'),
              visualDensity: VisualDensity.compact,
              padding: const EdgeInsets.all(4),
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              icon: const Icon(Icons.close_rounded, size: 18),
              onPressed: _closeSearch,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildOptimisticBubble(
    BuildContext context, {
    required AppStrings s,
    required _OptimisticMessage opt,
    required bool isDark,
  }) {
    final isFailed = opt.status == _OptimisticSendStatus.failed;
    final bubbleBg = isDark ? AppColors.myBubbleDark : AppColors.myBubbleLight;
    final bubbleFg = AppColors.myBubbleText;
    final statusColor = isFailed
        ? (isDark ? const Color(0xFFFDA4AF) : const Color(0xFFBE123C))
        : (isDark ? const Color(0xFFA9B8CF) : const Color(0xFF334948));

    return Padding(
      key: ValueKey('optimistic-msg-${opt.localId}'),
      padding: const EdgeInsets.only(top: 8.5, bottom: 2),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Padding(
                padding: const EdgeInsets.only(right: 6, bottom: 2),
                child: isFailed
                    ? Icon(Icons.error_outline_rounded, size: 15, color: statusColor)
                    : SizedBox(
                        width: 12,
                        height: 12,
                        child: CircularProgressIndicator(
                          strokeWidth: 1.8,
                          color: statusColor,
                        ),
                      ),
              ),
              Flexible(
                child: Opacity(
                  opacity: isFailed ? 0.92 : 0.78,
                  child: Container(
                    constraints: BoxConstraints(
                      maxWidth: MediaQuery.sizeOf(context).width * 0.78,
                    ),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 11.5,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: bubbleBg,
                      border: isFailed
                          ? Border.all(
                              color: isDark
                                  ? const Color(0xFFFDA4AF)
                                  : const Color(0xFFBE123C),
                              width: 1.4,
                            )
                          : null,
                      borderRadius: const BorderRadius.only(
                        topLeft: _kBubbleRadius,
                        topRight: _kBubbleTailRadius,
                        bottomLeft: _kBubbleRadius,
                        bottomRight: _kBubbleRadius,
                      ),
                    ),
                    child: Text(
                      opt.text,
                      style: TextStyle(
                        fontSize: 13.5,
                        height: 1.44,
                        color: bubbleFg,
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
          Padding(
            padding: const EdgeInsets.only(top: 3, right: 2),
            child: isFailed
                ? Wrap(
                    alignment: WrapAlignment.end,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: 4,
                    runSpacing: 2,
                    children: [
                      Text(
                        s.t('전송 실패', 'Failed to send'),
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color: statusColor,
                        ),
                      ),
                      TextButton.icon(
                        key: ValueKey('optimistic-retry-${opt.localId}'),
                        style: TextButton.styleFrom(
                          foregroundColor: isDark
                              ? AppColors.teal
                              : const Color(0xFF0D5C55),
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2,
                          ),
                          minimumSize: const Size(0, 28),
                          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        ),
                        onPressed: () =>
                            unawaited(_retryOptimisticMessage(opt)),
                        icon: const Icon(Icons.refresh_rounded, size: 14),
                        label: Text(
                          s.t('재시도', 'Retry'),
                          style: const TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      TextButton.icon(
                        key: ValueKey('optimistic-discard-${opt.localId}'),
                        style: TextButton.styleFrom(
                          foregroundColor: statusColor,
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2,
                          ),
                          minimumSize: const Size(0, 28),
                          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        ),
                        onPressed: () => _discardOptimisticMessage(opt),
                        icon: const Icon(
                          Icons.delete_outline_rounded,
                          size: 14,
                        ),
                        label: Text(
                          s.t('삭제', 'Discard'),
                          style: const TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ],
                  )
                : Text(
                    s.t('전송 중…', 'Sending…'),
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      color: statusColor,
                    ),
                  ),
          ),
        ],
      ),
    );
  }

  Future<void> _toggleHiddenTaskRoom(AppStrings s) async {
    final roomId = widget.roomId;
    final wasHidden = widget.controller.isTaskRoomHidden(roomId);
    if (wasHidden) {
      await widget.controller.restoreTaskRoom(roomId);
    } else {
      await widget.controller.hideTaskRoom(roomId);
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            wasHidden
                ? s.t(
                    '이 업무방을 목록에 다시 표시합니다.',
                    'Showing this task room in the list again.',
                  )
                : s.t(
                    '이 업무방을 목록에서 숨겼습니다.',
                    'Hid this task room from the list.',
                  ),
          ),
        ),
      );
  }

  /// Marks the current task room's task as `done` (`완료`) in one tap.
  Future<void> _confirmTaskDone(TaskItem task, AppStrings s) async {
    if (_taskConfirmBusy) return;
    setState(() => _taskConfirmBusy = true);
    try {
      await widget.controller.updateTaskStatus(task.id, 'done');
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t(
                '#${task.id} 업무를 완료로 확인했습니다.',
                'Confirmed #${task.id} as done.',
              ),
            ),
          ),
        );
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 3),
            content: Text(
              s.t('완료 확인에 실패했습니다.', 'Failed to confirm done.'),
            ),
          ),
        );
    } finally {
      if (mounted) setState(() => _taskConfirmBusy = false);
    }
  }

  PreferredSizeWidget _buildSelectionAppBar({
    required AppStrings s,
    required bool isDark,
    required List<TimelineMessage> timeline,
    required List<TimelineMessage> selectedItems,
  }) {
    final allSelected =
        timeline.isNotEmpty && selectedItems.length == timeline.length;
    final headerBg = isDark
        ? AppColors.chatHeaderDark
        : AppColors.chatHeaderLight;
    final titleFg = isDark ? AppColors.darkText : AppColors.lightText;
    final actionFg = isDark ? AppColors.teal : const Color(0xFF0A4F48);
    return AppBar(
      key: const Key('chat-multiselect-appbar'),
      backgroundColor: headerBg,
      foregroundColor: titleFg,
      leading: Semantics(
        button: true,
        label: s.t('선택 취소', 'Cancel selection'),
        child: IconButton(
          key: const Key('chat-multiselect-cancel'),
          tooltip: s.t('선택 취소', 'Cancel'),
          visualDensity: VisualDensity.standard,
          constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
          style: IconButton.styleFrom(minimumSize: const Size(48, 48)),
          icon: Icon(Icons.close_rounded, color: titleFg),
          onPressed: _exitSelectionMode,
        ),
      ),
      title: Text(
        s.t(
          '${selectedItems.length}개 선택됨',
          '${selectedItems.length} selected',
        ),
        key: const Key('chat-multiselect-count'),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 16,
          fontWeight: FontWeight.w700,
          color: titleFg,
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
      ),
      actions: [
        Semantics(
          button: true,
          label: allSelected
              ? s.t('전체 선택 해제', 'Clear selection')
              : s.t('전체 선택', 'Select all'),
          child: Tooltip(
            message: allSelected
                ? s.t('전체 선택 해제', 'Clear selection')
                : s.t('전체 선택', 'Select all'),
            child: TextButton(
              key: const Key('chat-multiselect-select-all'),
              style: TextButton.styleFrom(
                foregroundColor: actionFg,
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.padded,
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              onPressed: timeline.isEmpty
                  ? null
                  : () => _toggleSelectAll(timeline),
              child: Text(
                allSelected ? s.t('해제', 'Clear') : s.t('전체 선택', 'Select All'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ),
        ),
      ],
      bottom: PreferredSize(
        preferredSize: const Size.fromHeight(0.6),
        child: Container(
          height: 0.6,
          color: isDark
              ? Colors.white.withValues(alpha: 0.08)
              : Colors.black.withValues(alpha: 0.08),
        ),
      ),
    );
  }

  Widget _buildBatchActionButton({
    required Key key,
    required IconData icon,
    required String label,
    required String tooltip,
    required Color activeColor,
    required Color disabledColor,
    required bool enabled,
    required VoidCallback onPressed,
  }) {
    final fg = enabled ? activeColor : disabledColor;
    return Semantics(
      button: true,
      enabled: enabled,
      label: tooltip,
      child: Tooltip(
        message: tooltip,
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            key: key,
            borderRadius: BorderRadius.circular(12),
            onTap: enabled ? onPressed : null,
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 48, minHeight: 52),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(icon, size: 20, color: fg),
                    const SizedBox(height: 2),
                    Text(
                      label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                        color: fg,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildMultiSelectBar({
    required AppStrings s,
    required bool isDark,
    required List<TimelineMessage> selectedItems,
  }) {
    final hasSelection = selectedItems.isNotEmpty;
    final allSelectedStarred =
        hasSelection && selectedItems.every(_isTimelineItemStarred);
    final barBg = isDark ? AppColors.darkChrome : AppColors.lightCard;
    final primaryFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final starFg = isDark ? AppColors.amber : AppColors.amberLightText;
    final disabledFg = isDark ? AppColors.darkMuted : AppColors.lightMuted;

    return SafeArea(
      top: false,
      child: Container(
        key: const Key('chat-multiselect-bar'),
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: barBg,
          border: Border(
            top: BorderSide(
              color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            ),
          ),
        ),
        child: Row(
          children: [
            Expanded(
              child: _buildBatchActionButton(
                key: const Key('chat-multiselect-copy'),
                icon: Icons.copy_rounded,
                label: s.t('복사', 'Copy'),
                tooltip: s.t('선택한 메시지 복사', 'Copy selected messages'),
                activeColor: primaryFg,
                disabledColor: disabledFg,
                enabled: hasSelection,
                onPressed: () =>
                    unawaited(_batchCopySelected(s, selectedItems)),
              ),
            ),
            const SizedBox(width: 4),
            Expanded(
              child: _buildBatchActionButton(
                key: const Key('chat-multiselect-star'),
                icon: allSelectedStarred
                    ? Icons.star_rounded
                    : Icons.star_outline_rounded,
                label: allSelectedStarred
                    ? s.t('해제', 'Unstar')
                    : s.t('즐겨찾기', 'Star'),
                tooltip: allSelectedStarred
                    ? s.t('선택한 메시지 즐겨찾기 해제', 'Unstar selected messages')
                    : s.t('선택한 메시지 즐겨찾기', 'Star selected messages'),
                activeColor: starFg,
                disabledColor: disabledFg,
                enabled: hasSelection,
                onPressed: () =>
                    unawaited(_batchToggleStarSelected(s, selectedItems)),
              ),
            ),
            const SizedBox(width: 4),
            Expanded(
              child: _buildBatchActionButton(
                key: const Key('chat-multiselect-task'),
                icon: Icons.push_pin_outlined,
                label: s.t('업무 등록', 'Create Task'),
                tooltip: s.t(
                  '선택한 메시지로 업무 등록',
                  'Create task from selected messages',
                ),
                activeColor: primaryFg,
                disabledColor: disabledFg,
                enabled: hasSelection,
                onPressed: () =>
                    unawaited(_batchCreateTaskFromSelected(s, selectedItems)),
              ),
            ),
          ],
        ),
      ),
    );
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
    final mutedTextAlpha = isDark ? 0.78 : 0.74;
    final rawMessages = widget.controller.messagesForRoom(widget.roomId);
    final fullTimeline = widget.controller.timelineForRoom(widget.roomId);
    final timeline = sliceChatWindow<TimelineMessage>(
      fullTimeline,
      _chatWindowLimit,
    );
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
    final hubbot = isHubBot ? widget.controller.hubbot : null;
    final isMulti = isGroup || isTaskTopic || isAll;
    final roomInfo = (isGroup || isTaskTopic)
        ? widget.controller.roomById(widget.roomId)
        : null;
    final isBotRelayGroup = roomInfo?.botRelay == true;
    final directPeer = isDirect
        ? widget.controller.peerById(widget.roomId.substring(7))
        : null;
    final mentionCandidates = _buildMentionCandidates(s, members);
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
      subtitleText = s.t('🤖 봇끼리 대화', '🤖 Bot-to-Bot Chat');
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
        subtitleText =
            '$base · ${s.t('입력 중…', 'Typing…')}${detail.isNotEmpty ? ' · $detail' : ''}';
        subtitleColor = isDark ? AppColors.cyan : const Color(0xFF075985);
      } else {
        subtitleText = base;
        subtitleColor = hubbot?.isAutonomous == true
            ? (isDark ? AppColors.teal : const Color(0xFF0F766E))
            : cs.onSurface.withValues(alpha: mutedTextAlpha);
      }
    } else if (directPeer != null) {
      if (directPeer.muted) {
        subtitleText = s.t('⏸ 일시정지됨', '⏸ Paused');
        subtitleColor = isDark ? AppColors.rose : const Color(0xFFBE123C);
      } else if (directPeer.isBackendDegraded) {
        subtitleText = s.t('API 끊김', 'API Degraded');
        subtitleColor = isDark ? AppColors.amber : const Color(0xFF92400E);
      } else if (directPeer.isWaiting ||
          directPeer.isWorking ||
          directPeer.isOnline) {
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
          ? s.t('🤖 봇 단톡 · ', '🤖 Bot Group · ')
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
    final hasWorkingMember = members.any(
      (b) =>
          b.isOnline && !b.isHuman && !b.muted && (b.isWorking || b.isWaiting),
    );
    final hasInterruptibleBot =
        !isHistory && (hasWorkingMember || typingPeers.isNotEmpty);
    // Avoid duplicating typing/working indicators in the chat list when the
    // unified bottom _LiveWorkStatusBar is already showing active work.
    final liveWorkKeys = <String>{for (final item in liveWorkItems) item.key};
    final liveWorkNames = <String>{for (final item in liveWorkItems) item.name};
    final filteredTyping = liveWorkItems.isNotEmpty
        ? typingPeers
              .where(
                (t) =>
                    t.phase != 'working' &&
                    t.phase != 'waiting' &&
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
                characterOverride: (hubbot?.avatarId.trim().isNotEmpty ?? false)
                    ? hubbot!.avatarId.trim()
                    : 'spark',
                colorOverride: (hubbot?.avatarColor.trim().isNotEmpty ?? false)
                    ? hubbot!.avatarColor.trim()
                    : 'teal',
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
            if (directPeer != null && !directPeer.isHuman) ...[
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
                          ),
                      ],
                    )
                  else if (isHubBot)
                    Row(
                      children: [
                        Flexible(
                          child: Text(
                            hubbot?.isWorking == true
                                ? subtitleText
                                : s.t('업무 대화', 'Work chat'),
                            key: hubbot?.isWorking == true
                                ? const ValueKey('chat-hubbot-working-pill')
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
                        if (hubbot?.isAutonomous == true)
                          _buildHubVoiceCallLink(
                            context,
                            s: s,
                            color: subtitleColor,
                            hubbot: hubbot!,
                          ),
                      ],
                    )
                  else
                    Text(
                      subtitleText,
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
          ],
        ),
        actions: [
          if (taskTopic != null && !isTaskDone)
            Padding(
              padding: const EdgeInsets.only(right: 2),
              child: Semantics(
                button: true,
                label: s.t(
                  '#${taskTopic.id} 업무 완료 확인',
                  'Confirm task #${taskTopic.id} done',
                ),
                child: Tooltip(
                  message: s.t('완료 확인', 'Confirm done'),
                  child: TextButton(
                    key: const ValueKey('chat-room-confirm-done-btn'),
                    onPressed: _taskConfirmBusy
                        ? null
                        : () => unawaited(_confirmTaskDone(taskTopic, s)),
                    style: TextButton.styleFrom(
                      minimumSize: const Size(44, 40),
                      visualDensity: VisualDensity.compact,
                      tapTargetSize: MaterialTapTargetSize.padded,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                      foregroundColor: isDark
                          ? AppColors.teal
                          : AppColors.chatUnreadLight,
                      textStyle: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    child: _taskConfirmBusy
                        ? const SizedBox(
                            width: 14,
                            height: 14,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        // Narrow phones keep the 1-tap confirm icon-only (with
                        // tooltip + semantics) so the AppBar never overflows.
                        : isNarrow
                        ? const Icon(Icons.check_circle_outline_rounded, size: 20)
                        : Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              const Icon(
                                Icons.check_circle_outline_rounded,
                                size: 16,
                              ),
                              const SizedBox(width: 4),
                              Text(s.t('완료 확인', 'Confirm done')),
                            ],
                          ),
                  ),
                ),
              ),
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
          if (!isHubBot && !isNarrow && directPeer != null && !directPeer.isHuman)
            IconButton(
              key: const ValueKey('chat-notify-mute-btn'),
              visualDensity: VisualDensity.compact,
              tooltip: directPeer.notifyMuted
                  ? s.t('알림 켜기', 'Unmute alerts')
                  : s.t('알림 끄기', 'Mute alerts'),
              icon: KubaiDuoIcon(
                directPeer.notifyMuted
                    ? KubaiIconName.bellOff
                    : KubaiIconName.bell,
                size: 20,
                active: directPeer.notifyMuted,
                color: directPeer.notifyMuted
                    ? (isDark ? AppColors.amber : const Color(0xFFB45309))
                    : null,
                compatIcon: directPeer.notifyMuted
                    ? Icons.notifications_off_outlined
                    : Icons.notifications_outlined,
              ),
              onPressed: () => _toggleNotifyMute(s, directPeer),
            ),
          if (!isHubBot && directPeer != null)
            IconButton(
              key: const ValueKey('chat-voice-call-btn'),
              visualDensity: isNarrow ? VisualDensity.compact : null,
              constraints: compactActionConstraints,
              padding: isNarrow ? const EdgeInsets.all(6) : null,
              tooltip: s.t('음성 통화', 'Voice Call'),
              icon: const KubaiDuoIcon(KubaiIconName.phone, size: 20),
              onPressed: () {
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
              },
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
                  case 'toggle_hide_task':
                    unawaited(_toggleHiddenTaskRoom(s));
                  case 'room_goal':
                    unawaited(_showRoomGoalDialog(s));
                  case 'copy_transcript':
                    unawaited(_copyRoomTranscript(s, fullTimeline));
                  case 'toggle_density':
                    unawaited(_toggleChatDensity());
                  case 'notify_mute':
                    if (directPeer != null) {
                      unawaited(_toggleNotifyMute(s, directPeer));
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
                    if (hubbot != null && hubbot.isAutonomous)
                      PopupMenuItem(
                        key: const ValueKey('chat-voice-call-btn'),
                        value: 'voice_call',
                        child: KubaiPopupMenuRow(
                          icon: KubaiIconName.phone,
                          color: accentColor,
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
                  if (directPeer != null && !directPeer.isHuman) {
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
          if (isMulti && members.isNotEmpty)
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
                itemCount: members.length + (isAll ? 1 : 0),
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
                  final bot = members[idx];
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
                      ListView.builder(
                        controller: _scrollCtrl,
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
                            return _buildTimelineItem(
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

                          return Center(
                            child: Container(
                              margin: const EdgeInsets.only(top: 8),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 11,
                                vertical: 4,
                              ),
                              decoration: BoxDecoration(
                                color: isDark
                                    ? AppColors.darkCard
                                    : Colors.black.withValues(alpha: 0.06),
                                borderRadius: BorderRadius.circular(999),
                                border: isDark
                                    ? Border.all(color: AppColors.darkBorder)
                                    : null,
                              ),
                              child: Text(
                                s.t(
                                  '외 $extraTypingCount명 답변 준비 중…',
                                  '+$extraTypingCount more preparing replies…',
                                ),
                                style: TextStyle(
                                  fontSize: 11,
                                  color: cs.onSurface.withValues(
                                    alpha: isDark ? 0.80 : 0.78,
                                  ),
                                ),
                              ),
                            ),
                          );
                        },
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
            _LiveWorkStatusBar(
              controller: widget.controller,
              roomId: widget.roomId,
              members: members,
              interrupting: _interrupting,
              onInterrupt: () => _interruptWorkingBots(s),
            ),
            if (hasInterruptibleBot && liveWorkItems.isEmpty)
              _buildInterruptBar(
                context,
                s: s,
                isDark: isDark,
                cs: cs,
                members: members,
                typingPeers: typingPeers,
              ),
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
                  padding: const EdgeInsets.fromLTRB(8, 7, 8, 7),
                decoration: BoxDecoration(
                  color: isDark ? AppColors.docSurfaceDark : Colors.white,
                  border: Border(
                    top: BorderSide(
                      color: isDark
                          ? AppColors.docHairlineDark
                          : AppColors.docHairlineLight,
                    ),
                  ),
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
                                  ? const Color(0xFF1B2433)
                                  : const Color(0xFFF4F6FA),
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
                                onPressed: _sending ? null : _toggleVoiceInput,
                                icon: Icon(
                                  _voiceActive
                                      ? Icons.stop_circle_rounded
                                      : Icons.mic_none_rounded,
                                  size: 21,
                                  color: _voiceActive
                                      ? AppColors.rose
                                      : cs.onSurface.withValues(alpha: 0.62),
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
                            const sendBg = AppColors.docBlue;
                            const sendFg = Colors.white;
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
                                              : const Color(0xFFE6EDF7)),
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
              child: Align(
                alignment: Alignment.topRight,
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 336),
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
            ),
          ],
        ],
      ),
    ),
    );
  }

  Widget _buildTimelineItem(
    BuildContext context, {
    required AppStrings s,
    required List<TimelineMessage> timeline,
    required int index,
    required Map<int, ChatMessage> msgById,
    required Map<int, List<ChatMessage>> repliesByParentId,
    required bool isDark,
    required bool isGroup,
    required int leadingOffset,
    required int totalListItems,
    required int? activeSearchMsgId,
  }) {
    final item = timeline[index];
    final m = item.primary;
    final prev = index > 0 ? timeline[index - 1] : null;
    final next = index + 1 < timeline.length ? timeline[index + 1] : null;
    final isMine = widget.controller.isMySender(m.fromId);
    final isBotPair = widget.roomId.startsWith('peer:');
    final pairIds = isBotPair
        ? HubController.parseBotPairRoomId(widget.roomId)
        : null;
    final isPeerB =
        !isMine && isBotPair && pairIds != null && m.fromId == pairIds.$2;
    final alignRight = isMine || isPeerB;

    final curDate = _dateKey(m.sentAt);
    final prevDate = prev != null ? _dateKey(prev.primary.sentAt) : '';
    final nextDate = next != null ? _dateKey(next.primary.sentAt) : '';
    final showDatePill = curDate.isNotEmpty && curDate != prevDate;

    final curTime = _parseMessageTime(m.sentAt);
    final prevTime = prev != null ? _parseMessageTime(prev.primary.sentAt) : null;
    final nextTime = next != null ? _parseMessageTime(next.primary.sentAt) : null;

    final curKey = _senderGroupKey(item, isGroup);
    final prevKey = prev != null ? _senderGroupKey(prev, isGroup) : '';
    final nextKey = next != null ? _senderGroupKey(next, isGroup) : '';

    final showUnreadDivider =
        _firstUnreadMsgId != null && item.ids.contains(_firstUnreadMsgId);
    final nextHasUnreadDivider =
        next != null &&
        _firstUnreadMsgId != null &&
        next.ids.contains(_firstUnreadMsgId);

    final showTimeGapPill =
        prev != null && !showDatePill && _isTimeGap(prevTime, curTime);
    final nextHasTimeGap =
        next != null && curDate == nextDate && _isTimeGap(curTime, nextTime);

    final isSameGroupAsPrev =
        prev != null &&
        !showDatePill &&
        !showUnreadDivider &&
        !showTimeGapPill &&
        curKey == prevKey &&
        _withinGroupWindow(prevTime, curTime, const Duration(minutes: 5));
    final isFirstInGroup = !isSameGroupAsPrev;

    final nextInSameGroup =
        next != null &&
        curKey == nextKey &&
        curDate == nextDate &&
        !nextHasUnreadDivider &&
        !nextHasTimeGap &&
        _withinGroupWindow(curTime, nextTime, const Duration(minutes: 5));

    final isCompact = _chatDensity == _ChatDensity.compact;
    final isStarred = _isTimelineItemStarred(item);
    final reactions = _reactionsForMessage(m.id);
    final threadReplies = repliesByParentId[m.id] ?? const <ChatMessage>[];
    final isSelected = _isSelectionMode && _selectedMsgIds.contains(m.id);

    final senderName = widget.controller.senderLabelFor(m);
    final botToBotSuffix =
        (!isMine &&
            isGroup &&
            item.recipients.length == 1 &&
            !widget.controller.isMySender(m.toId))
        ? ' → ${widget.controller.peerLabelById(m.toId)}'
        : '';
    final singleTargetRoute = (isMine && isGroup && item.recipients.length == 1)
        ? '→ ${widget.controller.peerLabelById(item.recipients.first.peerId)}'
        : null;

    // Resolve quoted reply from loaded messages OR server-supplied reply preview.
    final quotedMsg = m.replyToId != null ? msgById[m.replyToId!] : null;
    String? quoteWho;
    String? quoteBody;
    if (quotedMsg != null) {
      quoteWho = widget.controller.senderLabelFor(quotedMsg);
      quoteBody = quotedMsg.text.trim().isNotEmpty
          ? quotedMsg.text.trim()
          : (quotedMsg.attachments.isNotEmpty
                ? s.t('📎 첨부파일', '📎 Attachment')
                : s.t('원본 메시지', 'Original message'));
    } else if (m.replyToId != null &&
        ((m.replyToText?.trim().isNotEmpty ?? false) ||
            (m.replyToAlias?.trim().isNotEmpty ?? false))) {
      if (m.replyToFromId != null && m.replyToFromId!.trim().isNotEmpty) {
        quoteWho = widget.controller.isMySender(m.replyToFromId!)
            ? s.t('나', 'Me')
            : widget.controller.peerLabelById(m.replyToFromId!);
      } else {
        quoteWho = m.replyToAlias?.trim() ?? s.t('메시지', 'Message');
      }
      quoteBody = m.replyToText?.trim().isNotEmpty == true
          ? m.replyToText!.trim()
          : s.t('원본 메시지', 'Original message');
    }

    final approval = _approvalForMessage(m);
    final parsedChoices = !isMine
        ? extractMessageChoices(m.text)
        : ParsedMessageChoices(bodyText: m.text, choices: const []);
    final displayText = parsedChoices.choices.isNotEmpty
        ? parsedChoices.bodyText
        : m.text;
    final reportParse = !isMine ? parseHubBotReportCard(m.text) : null;
    final hasReportCard = reportParse != null && !reportParse.card.isEmpty;
    final splitTopicMatch = _kSplitTopicNoticeRegex.firstMatch(m.text);
    final splitTopicTaskId = splitTopicMatch != null
        ? int.tryParse(splitTopicMatch.group(1)!)
        : null;
    final choicesDisabled = _sending || _consumedChoiceMsgIds.contains(m.id);

    final bubbleBg = isMine
        ? (isDark ? AppColors.myBubbleDark : AppColors.myBubbleLight)
        : isPeerB
        ? (isDark ? const Color(0xFF2B2D4A) : const Color(0xFFEEF2FF))
        : (isDark ? AppColors.peerBubbleDark : AppColors.peerBubbleLight);
    final bubbleFg = isMine
        ? (isDark ? AppColors.myBubbleTextDark : AppColors.myBubbleText)
        : isPeerB
        ? (isDark ? const Color(0xFFEEF3FB) : const Color(0xFF1E1B4B))
        : (isDark ? const Color(0xFFEEF3FB) : const Color(0xFF111827));
    final peerBBorder = isPeerB
        ? Border.all(
            color: isDark ? const Color(0xFF434873) : const Color(0xFFC7D2FE),
            width: 0.8,
          )
        : null;
    final peerAccent = AppColors.avatarColorFor(m.fromId);
    final showTime = !nextInSameGroup;
    final showUnread = item.undeliveredCount > 0;

    final showQuickSpeak = !isMine && displayText.trim().isNotEmpty;
    final isSpeakingThis = _speakingMsgId == m.id;
    final avatarSize = isCompact ? 28.0 : 36.0;

    final senderPeer = widget.controller.peerById(m.fromId);
    Widget buildPeerAvatar() {
      return SizedBox(
        width: avatarSize,
        child: isFirstInGroup
            ? (senderPeer != null && !senderPeer.isHuman
                  ? BotAvatarWidget(
                      key: ValueKey('msg-avatar-${m.id}'),
                      peer: senderPeer,
                      size: avatarSize,
                      isOffline: !senderPeer.isOnline,
                      slimeState: resolveBotSlimeState(
                        status: senderPeer.status,
                        activity: senderPeer.activity,
                        isBusy: senderPeer.isWorking,
                      ),
                      fallbackMonogram: _monogram(senderName),
                    )
                  : Container(
                      key: ValueKey('msg-avatar-${m.id}'),
                      width: avatarSize,
                      height: avatarSize,
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: [
                            peerAccent,
                            Color.lerp(peerAccent, Colors.black, 0.16)!,
                          ],
                        ),
                        borderRadius: BorderRadius.circular(
                          AppRadius.avatar(avatarSize),
                        ),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(
                              alpha: isDark ? 0.28 : 0.10,
                            ),
                            blurRadius: 3,
                            offset: const Offset(0, 1),
                          ),
                        ],
                      ),
                      alignment: Alignment.center,
                      child: Text(
                        _monogram(senderName),
                        style: TextStyle(
                          fontSize: isCompact ? 10.5 : 12,
                          fontWeight: FontWeight.w700,
                          color: Colors.white,
                        ),
                      ),
                    ))
            : null,
      );
    }

    Widget buildMetaColumn({required bool alignRight}) {
      if (!showUnread && !showTime && !showQuickSpeak && !isStarred) {
        return const SizedBox.shrink();
      }
      return Padding(
        padding: EdgeInsets.only(
          left: alignRight ? 0 : 6,
          right: alignRight ? 6 : 0,
          bottom: 2,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: alignRight
              ? CrossAxisAlignment.end
              : CrossAxisAlignment.start,
          children: [
            if (isStarred)
              Padding(
                padding: const EdgeInsets.only(bottom: 3),
                child: Semantics(
                  label: s.t('즐겨찾기된 메시지', 'Starred message'),
                  child: Tooltip(
                    message: s.t('즐겨찾기됨', 'Starred'),
                    child: Container(
                      key: ValueKey('msg-star-indicator-${m.id}'),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 5,
                        vertical: 2,
                      ),
                      decoration: BoxDecoration(
                        color: isDark ? AppColors.darkCard : Colors.white,
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(
                          color:
                              (isDark
                                      ? AppColors.amber
                                      : AppColors.amberLightText)
                                  .withValues(alpha: 0.45),
                          width: 0.8,
                        ),
                      ),
                      child: Text(
                        '★',
                        style: TextStyle(
                          fontSize: 10.5,
                          fontWeight: FontWeight.w800,
                          height: 1.0,
                          color: isDark
                              ? AppColors.amber
                              : AppColors.amberLightText,
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            if (showQuickSpeak)
              Padding(
                padding: const EdgeInsets.only(bottom: 3),
                child: Tooltip(
                  message: isSpeakingThis
                      ? s.t('읽기 중지', 'Stop reading')
                      : s.t('음성으로 듣기', 'Listen'),
                  child: InkWell(
                    key: ValueKey('msg-speak-${m.id}'),
                    borderRadius: BorderRadius.circular(999),
                    onTap: () => _toggleSpeakMessage(m),
                    child: Padding(
                      padding: const EdgeInsets.all(2),
                      child: Icon(
                        isSpeakingThis
                            ? Icons.stop_circle_outlined
                            : Icons.volume_up_outlined,
                        size: 15,
                        color: isSpeakingThis
                            ? (isDark ? AppColors.teal : AppColors.lightTeal)
                            : (isDark
                                  ? const Color(0xFF8C9DB5)
                                  : const Color(0xFF4B6160)),
                      ),
                    ),
                  ),
                ),
              ),
            if (showUnread)
              Text(
                '${item.undeliveredCount}',
                key: ValueKey('unread-count-${m.id}'),
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w800,
                  height: 1.15,
                  color: isDark
                      ? AppColors.chatUnreadDark
                      : AppColors.chatUnreadLight,
                ),
              ),
            if (showTime)
              Text(
                _formatClock(m.sentAt, s),
                style: TextStyle(
                  fontSize: 10,
                  height: 1.2,
                  color: isDark
                      ? const Color(0xFF9EB0C8)
                      : const Color(0xFF334948),
                ),
              ),
          ],
        ),
      );
    }

        // Document-style incoming reply: quiet inline meta (star / listen /
        // time / unread) that sits next to the sender name instead of a
        // bulky side column.
        Widget buildDocMeta() {
          final parts = <Widget>[];
          final metaMuted = isDark
              ? const Color(0xFF8FA1BA)
              : const Color(0xFF6B7A90);
          final amberFg = isDark
              ? AppColors.amber
              : AppColors.amberLightText;
          if (isStarred) {
            parts.add(
              Padding(
                padding: const EdgeInsets.only(left: 6),
                child: Semantics(
                  label: s.t('즐겨찾기된 메시지', 'Starred message'),
                  child: Container(
                    key: ValueKey('msg-star-indicator-${m.id}'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 5,
                      vertical: 1,
                    ),
                    decoration: BoxDecoration(
                      // Explicit soft amber surface so the ★ chip stays legible
                      // on the neutral chat canvas in both themes (WCAG AA).
                      color: isDark
                          ? const Color(0xFF2C2313)
                          : const Color(0xFFFFF7E8),
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(
                        color: amberFg.withValues(alpha: 0.45),
                        width: 0.8,
                      ),
                    ),
                    child: Text(
                      '★',
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w800,
                        height: 1.0,
                        color: amberFg,
                      ),
                    ),
                  ),
                ),
              ),
            );
          }
          if (showQuickSpeak) {
            parts.add(
              Tooltip(
                message: isSpeakingThis
                    ? s.t('읽기 중지', 'Stop reading')
                    : s.t('음성으로 듣기', 'Listen'),
                child: InkWell(
                  key: ValueKey('msg-speak-${m.id}'),
                  borderRadius: BorderRadius.circular(999),
                  onTap: () => _toggleSpeakMessage(m),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 4,
                      vertical: 2,
                    ),
                    child: Icon(
                      isSpeakingThis
                          ? Icons.stop_circle_outlined
                          : Icons.volume_up_outlined,
                      size: 15,
                      color: isSpeakingThis
                          ? (isDark ? AppColors.teal : AppColors.lightTeal)
                          : metaMuted,
                    ),
                  ),
                ),
              ),
            );
          }
          if (showUnread) {
            parts.add(
              Padding(
                padding: const EdgeInsets.only(left: 4),
                child: Text(
                  '${item.undeliveredCount}',
                  key: ValueKey('unread-count-${m.id}'),
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w800,
                    height: 1.15,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: isDark
                        ? AppColors.chatUnreadDark
                        : AppColors.chatUnreadLight,
                  ),
                ),
              ),
            );
          }
          if (showTime) {
            parts.add(
              Padding(
                padding: const EdgeInsets.only(left: 6),
                child: Text(
                  _formatClock(m.sentAt, s),
                  style: TextStyle(
                    fontSize: 11,
                    height: 1.2,
                    fontWeight: FontWeight.w500,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: metaMuted,
                  ),
                ),
              ),
            );
          }
          if (parts.isEmpty) return const SizedBox.shrink();
          return Row(mainAxisSize: MainAxisSize.min, children: parts);
        }

        // Quiet utility footer (copy / reply) under every bot reply.
        Widget buildDocFooter() {
          final footerMuted = isDark
              ? const Color(0xFF8FA1BA)
              : const Color(0xFF6B7A90);
          Widget action({
            required Key key,
            required IconData icon,
            required String label,
            required VoidCallback onTap,
          }) {
            return Semantics(
              button: true,
              label: label,
              child: Material(
                color: Colors.transparent,
                child: InkWell(
                  key: key,
                  borderRadius: BorderRadius.circular(AppRadius.sm),
                  onTap: onTap,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minWidth: 52,
                      minHeight: 44,
                    ),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 6),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(icon, size: 14, color: footerMuted),
                          const SizedBox(width: 4),
                          Text(
                            label,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11.5,
                              fontWeight: FontWeight.w600,
                              height: 1.2,
                              color: footerMuted,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            );
          }

          return Row(
            key: ValueKey('msg-utility-footer-${m.id}'),
            mainAxisSize: MainAxisSize.min,
            children: [
              action(
                key: ValueKey('msg-copy-${m.id}'),
                icon: Icons.content_copy_rounded,
                label: s.t('복사', 'Copy'),
                onTap: () {
                  Clipboard.setData(ClipboardData(text: m.text));
                  ScaffoldMessenger.of(context)
                    ..hideCurrentSnackBar()
                    ..showSnackBar(
                      SnackBar(
                        duration: const Duration(seconds: 2),
                        content: Text(s.t('복사되었습니다.', 'Copied.')),
                      ),
                    );
                },
              ),
              const SizedBox(width: 2),
              action(
                key: ValueKey('msg-reply-${m.id}'),
                icon: Icons.reply_rounded,
                label: s.t('답글', 'Reply'),
                onTap: () {
                  setState(() => _replyTo = m);
                  _textFocus.requestFocus();
                },
              ),
            ],
          );
        }

    final isHighlighted =
        (_highlightedMessageId != null &&
            item.ids.contains(_highlightedMessageId)) ||
        (activeSearchMsgId != null && item.ids.contains(activeSearchMsgId));
    final highlightColor = isDark ? AppColors.teal : AppColors.lightTeal;
    final unreadDividerColor = isDark
        ? AppColors.teal
        : const Color(0xFF0D5C55);

    return KeyedSubtree(
      key: _keyForMessage(m.id),
      child: Padding(
        padding: EdgeInsets.only(
          top: showDatePill
              ? (isCompact ? 5 : 8)
              : (isFirstInGroup
                    ? (isCompact ? 5.5 : 8.5)
                    : (isCompact ? 1.5 : 2.5)),
          bottom: isCompact ? 0.5 : 1,
        ),
        child: Column(
          crossAxisAlignment: alignRight
              ? CrossAxisAlignment.end
              : CrossAxisAlignment.start,
          children: [
            if (showDatePill)
              Center(
                child: Padding(
                  padding: const EdgeInsets.only(top: 2, bottom: 6),
                  child: Semantics(
                    button: true,
                    label:
                        '${_formatDateBadge(m.sentAt, s)} · ${s.t('날짜로 이동', 'Jump to date')}',
                    child: Tooltip(
                      message: s.t('날짜로 이동', 'Jump to date'),
                      child: Material(
                        color: Colors.transparent,
                        child: InkWell(
                          key: ValueKey('date-pill-${m.id}'),
                          borderRadius: BorderRadius.circular(999),
                          onTap: () => unawaited(
                            _openJumpToDateSheet(
                              s,
                              timeline,
                              leadingOffset: leadingOffset,
                              totalItems: totalListItems,
                            ),
                          ),
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(
                              minWidth: 48,
                              minHeight: 48,
                            ),
                            child: Align(
                              widthFactor: 1.0,
                              alignment: Alignment.center,
                              child: Container(
                                key: ValueKey('date-pill-chip-${m.id}'),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 13,
                                  vertical: 5,
                                ),
                                decoration: BoxDecoration(
                                  color: isDark
                                      ? AppColors.darkCard
                                      : AppColors.lightCard,
                                  borderRadius: BorderRadius.circular(999),
                                  border: Border.all(
                                    color: isDark
                                        ? AppColors.darkBorder
                                        : AppColors.lightBorder,
                                    width: 0.8,
                                  ),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Icon(
                                      Icons.calendar_today_rounded,
                                      size: 12,
                                      color: isDark
                                          ? AppColors.darkSoft
                                          : AppColors.slateLightText,
                                    ),
                                    const SizedBox(width: 5),
                                    Flexible(
                                      child: Text(
                                        _formatDateBadge(m.sentAt, s),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          fontWeight: FontWeight.w600,
                                          color: isDark
                                              ? AppColors.darkSoft
                                              : AppColors.slateLightText,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 2),
                                    Icon(
                                      Icons.expand_more_rounded,
                                      size: 15,
                                      color: isDark
                                          ? AppColors.darkSoft
                                          : AppColors.slateLightText,
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            if (showTimeGapPill && curTime != null)
              Center(
                child: Semantics(
                  label: s.t(
                    '시간 간격 ${_formatTimeGapClock(curTime)}',
                    'Time gap ${_formatTimeGapClock(curTime)}',
                  ),
                  child: Container(
                    key: ValueKey('time-gap-${m.id}'),
                    margin: EdgeInsets.only(
                      top: isCompact ? 4 : 6,
                      bottom: isCompact ? 6 : 10,
                    ),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 11,
                      vertical: 3.5,
                    ),
                    decoration: BoxDecoration(
                      color: isDark ? AppColors.darkCard : AppColors.lightCard,
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(
                        color: isDark
                            ? AppColors.darkBorder
                            : AppColors.lightBorder,
                      ),
                    ),
                    child: Text(
                      _formatTimeGapClock(curTime),
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: isDark
                            ? AppColors.darkSoft
                            : AppColors.slateLightText,
                      ),
                    ),
                  ),
                ),
              ),
            if (showUnreadDivider)
              Padding(
                key: const Key('chat-unread-divider'),
                padding: const EdgeInsets.symmetric(vertical: 10),
                child: Row(
                  children: [
                    Expanded(
                      child: Divider(
                        height: 1,
                        thickness: 1,
                        color: unreadDividerColor.withValues(alpha: 0.45),
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 10),
                      child: Text(
                        s.t('여기까지 읽었습니다', 'New messages'),
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w700,
                          color: unreadDividerColor,
                        ),
                      ),
                    ),
                    Expanded(
                      child: Divider(
                        height: 1,
                        thickness: 1,
                        color: unreadDividerColor.withValues(alpha: 0.45),
                      ),
                    ),
                  ],
                ),
              ),
            Builder(
              builder: (context) {
                final messageRow = Row(
              mainAxisAlignment: alignRight
                  ? MainAxisAlignment.end
                  : MainAxisAlignment.start,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (!alignRight) ...[
                  buildPeerAvatar(),
                  SizedBox(width: isCompact ? 6 : 8),
                ],
                Flexible(
                  child: Column(
                    crossAxisAlignment: alignRight
                        ? CrossAxisAlignment.end
                        : CrossAxisAlignment.start,
                    children: [
                      if (!isMine && isFirstInGroup)
                        Padding(
                          padding: EdgeInsets.only(
                            left: alignRight ? 0 : 2,
                            right: alignRight ? 2 : 0,
                            bottom: isCompact ? 2 : 4,
                          ),
                          child: alignRight
                              ? Text(
                                  '$senderName$botToBotSuffix',
                                  key: ValueKey('msg-sender-${m.id}'),
                                  style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w600,
                                    color: isDark
                                        ? const Color(0xFFB8C7DC)
                                        : const Color(0xFF2A3E3D),
                                  ),
                                )
                              : Row(
                                  children: [
                                    Flexible(
                                      child: Text(
                                        '$senderName$botToBotSuffix',
                                        key: ValueKey('msg-sender-${m.id}'),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 13,
                                          fontWeight: FontWeight.w700,
                                          height: 1.25,
                                          letterSpacing: -0.2,
                                          color: isDark
                                              ? const Color(0xFFCFDCEC)
                                              : const Color(0xFF1F2A3B),
                                        ),
                                      ),
                                    ),
                                    buildDocMeta(),
                                  ],
                                ),
                        ),
                      if (singleTargetRoute != null && isFirstInGroup)
                        Padding(
                          padding: const EdgeInsets.only(right: 4, bottom: 3),
                          child: Text(
                            singleTargetRoute,
                            style: TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w600,
                              color: isDark
                                  ? AppColors.teal.withValues(alpha: 0.9)
                                  : const Color(0xFF0D5C55),
                            ),
                          ),
                        ),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          if (alignRight) buildMetaColumn(alignRight: true),
                          Flexible(
                            child: GestureDetector(
                              onLongPress: () =>
                                  _showMessageActions(context, item),
                              child: Stack(
                                clipBehavior: Clip.none,
                                children: [
                                  if (isFirstInGroup && alignRight)
                                    Positioned(
                                      top: 0,
                                      left: alignRight ? null : -5,
                                      right: alignRight ? -5 : null,
                                      child: CustomPaint(
                                        size: const Size(8, 10),
                                        painter: _BubbleTailPainter(
                                          color: bubbleBg,
                                          isRight: alignRight,
                                        ),
                                      ),
                                    ),
                                  AnimatedContainer(
                                    key: ValueKey('msg-bubble-${m.id}'),
                                    duration: const Duration(milliseconds: 180),
                                    curve: Curves.easeOut,
                                    constraints: BoxConstraints(
                                      maxWidth: alignRight
                                          ? MediaQuery.of(context).size.width *
                                                (_isSelectionMode
                                                    ? 0.68
                                                    : 0.78)
                                          : double.infinity,
                                    ),
                                    padding: isCompact
                                        ? const EdgeInsets.symmetric(
                                            horizontal: 9,
                                            vertical: 5.5,
                                          )
                                        : const EdgeInsets.symmetric(
                                            horizontal: 11.5,
                                            vertical: 8,
                                          ),
                                    decoration: BoxDecoration(
                                      color: isHighlighted
                                          ? Color.lerp(
                                              alignRight
                                                  ? bubbleBg
                                                  : (isDark
                                                        ? AppColors
                                                              .docSurfaceDark
                                                        : AppColors.docSurfaceLight),
                                              highlightColor,
                                              isDark ? 0.22 : 0.16,
                                            )
                                          : (alignRight
                                                ? bubbleBg
                                                : Colors.transparent),
                                      border: isHighlighted
                                          ? Border.all(
                                              color: highlightColor,
                                              width: 1.8,
                                            )
                                          : peerBBorder,
                                      boxShadow: alignRight
                                          ? [
                                              BoxShadow(
                                                color: Colors.black
                                                    .withValues(
                                                      alpha: isDark
                                                          ? 0.24
                                                          : 0.07,
                                                    ),
                                                blurRadius: 3,
                                                offset: const Offset(0, 1),
                                              ),
                                            ]
                                          : const [],
                                      borderRadius: BorderRadius.only(
                                        topLeft:
                                            !alignRight && isFirstInGroup
                                            ? _kBubbleTailRadius
                                            : _kBubbleRadius,
                                        topRight:
                                            alignRight && isFirstInGroup
                                            ? _kBubbleTailRadius
                                            : _kBubbleRadius,
                                        bottomLeft: _kBubbleRadius,
                                        bottomRight: _kBubbleRadius,
                                      ),
                                    ),
                                    child: AbsorbPointer(
                                      absorbing: _isSelectionMode,
                                      child: Column(
                                        crossAxisAlignment: alignRight
                                            ? CrossAxisAlignment.start
                                            : CrossAxisAlignment.stretch,
                                        children: [
                                        if (quoteWho != null &&
                                            quoteBody != null)
                                          Semantics(
                                            button: true,
                                            label: s.t(
                                              '원본 메시지로 이동: $quoteWho',
                                              'Jump to quoted message from $quoteWho',
                                            ),
                                            child: Tooltip(
                                              message: s.t(
                                                '원본 메시지로 이동',
                                                'Jump to original message',
                                              ),
                                              child: Material(
                                                color: Colors.transparent,
                                                child: InkWell(
                                                  key: ValueKey(
                                                    'msg-quote-jump-${m.id}',
                                                  ),
                                                  borderRadius:
                                                      BorderRadius.circular(6),
                                                  onTap: m.replyToId != null
                                                      ? () => _jumpToMessageId(
                                                          m.replyToId!,
                                                          timeline,
                                                          leadingOffset:
                                                              leadingOffset,
                                                          totalItems:
                                                              totalListItems,
                                                        )
                                                      : null,
                                                  child: Container(
                                                    width: double.infinity,
                                                    margin: const EdgeInsets.only(
                                                      bottom: 8,
                                                    ),
                                                    padding:
                                                        const EdgeInsets.fromLTRB(
                                                          8,
                                                          1,
                                                          0,
                                                          1,
                                                        ),
                                                    decoration: BoxDecoration(
                                                      border: Border(
                                                        left: BorderSide(
                                                          color: isMine
                                                              ? const Color(
                                                                  0xFF1B73E8,
                                                                )
                                                              : AppColors
                                                                    .docBlue,
                                                          width: 2.5,
                                                        ),
                                                      ),
                                                    ),
                                                    child: Column(
                                                      crossAxisAlignment:
                                                          CrossAxisAlignment
                                                              .start,
                                                      mainAxisSize:
                                                          MainAxisSize.min,
                                                      children: [
                                                        Text(
                                                          quoteWho,
                                                          maxLines: 1,
                                                          overflow: TextOverflow
                                                              .ellipsis,
                                                          style: TextStyle(
                                                            fontSize: 11.5,
                                                            fontWeight:
                                                                FontWeight.w700,
                                                            height: 1.25,
                                                            color: bubbleFg
                                                                .withValues(
                                                                  alpha: 0.92,
                                                                ),
                                                          ),
                                                        ),
                                                        const SizedBox(height: 1),
                                                        Text(
                                                          quoteBody,
                                                          maxLines: 1,
                                                          overflow: TextOverflow
                                                              .ellipsis,
                                                          style: TextStyle(
                                                            fontSize: 11.5,
                                                            height: 1.25,
                                                            color: bubbleFg
                                                                .withValues(
                                                                  alpha: 0.70,
                                                                ),
                                                          ),
                                                        ),
                                                      ],
                                                    ),
                                                  ),
                                                ),
                                              ),
                                            ),
                                          ),
                                      if (reportParse != null &&
                                          reportParse.card.items.isNotEmpty) ...[
                                        HubBotReportCard(
                                          data: reportParse.card,
                                          isDark: isDark,
                                          onAction: (action) =>
                                              _sendQuickChoice(
                                                m,
                                                action.sendText,
                                              ),
                                        ),
                                        if (reportParse.hasRest) ...[
                                          const SizedBox(height: 8),
                                          _ChatMessageRichBody(
                                            text: reportParse.rest,
                                            baseStyle: TextStyle(
                                              fontSize: 13.5,
                                              height: 1.44,
                                              color: bubbleFg,
                                            ),
                                            isDark: isDark,
                                            isMine: isMine,
                                            onOpenLink: (url, label) =>
                                                _openMarkdownLink(
                                                  url,
                                                  label: label,
                                                ),
                                            onExpandCode: (code, lang) =>
                                                _openCodeArtifactSheet(
                                                  code: code,
                                                  language: lang,
                                                ),
                                          ),
                                        ],
                                      ] else if (displayText
                                          .trim()
                                          .isNotEmpty) ...[
                                        if (hasChatVisualBlocks(displayText)) ...[
                                          ChatVisualSegmentsView(
                                            text: displayText,
                                            isDark: isDark,
                                            proseBuilder: (prose) =>
                                                _ChatMessageRichBody(
                                              text: prose,
                                              baseStyle: TextStyle(
                                                fontSize: 13.5,
                                                height: 1.44,
                                                color: bubbleFg,
                                              ),
                                              isDark: isDark,
                                              isMine: isMine,
                                              onOpenLink: (url, label) =>
                                                  _openMarkdownLink(
                                                    url,
                                                    label: label,
                                                  ),
                                              onExpandCode: (code, lang) =>
                                                  _openCodeArtifactSheet(
                                                    code: code,
                                                    language: lang,
                                                  ),
                                            ),
                                          ),
                                        ] else if (displayText.trim().length >
                                            _kAutoCollapseCharLimit) ...[
                                          Builder(
                                            builder: (_) {
                                              final isLongExpanded =
                                                  _expandedLongMsgIds.contains(
                                                    m.id,
                                                  );
                                              final readingMins =
                                                  estimateReadingMinutes(
                                                    displayText,
                                                  );
                                              final badgeBg = isMine
                                                  ? AppColors.myBubbleText
                                                        .withValues(alpha: 0.10)
                                                  : (isDark
                                                        ? AppColors.darkCard
                                                        : const Color(
                                                            0xFFF1F5F9,
                                                          ));
                                              final badgeFg = isMine
                                                  ? AppColors.myBubbleText
                                                  : (isDark
                                                        ? AppColors.teal
                                                        : const Color(
                                                            0xFF0A534D,
                                                          ));
                                              final toggleLabel = isLongExpanded
                                                  ? s.t('접기', 'Show less')
                                                  : s.t('더 보기', 'Show more');
                                              final toggleTooltip =
                                                  isLongExpanded
                                                  ? s.t(
                                                      '긴 메시지 접기',
                                                      'Collapse long message',
                                                    )
                                                  : s.t(
                                                      '긴 메시지 펼치기',
                                                      'Expand long message',
                                                    );
                                              return Column(
                                                crossAxisAlignment:
                                                    CrossAxisAlignment.start,
                                                mainAxisSize: MainAxisSize.min,
                                                children: [
                                                  Padding(
                                                    padding:
                                                        const EdgeInsets.only(
                                                          bottom: 6,
                                                        ),
                                                    child: Container(
                                                      key: ValueKey(
                                                        'msg-reading-time-${m.id}',
                                                      ),
                                                      padding:
                                                          const EdgeInsets.symmetric(
                                                            horizontal: 8,
                                                            vertical: 3,
                                                          ),
                                                      decoration: BoxDecoration(
                                                        color: badgeBg,
                                                        borderRadius:
                                                            BorderRadius.circular(
                                                              999,
                                                            ),
                                                      ),
                                                      child: Row(
                                                        mainAxisSize:
                                                            MainAxisSize.min,
                                                        children: [
                                                          Icon(
                                                            Icons
                                                                .schedule_rounded,
                                                            size: 12,
                                                            color: badgeFg,
                                                          ),
                                                          const SizedBox(
                                                            width: 4,
                                                          ),
                                                          Flexible(
                                                            child: Text(
                                                              s.t(
                                                                '약 $readingMins분 읽기',
                                                                '~$readingMins min read',
                                                              ),
                                                              maxLines: 1,
                                                              overflow:
                                                                  TextOverflow
                                                                      .ellipsis,
                                                              style: TextStyle(
                                                                fontSize: 11,
                                                                fontWeight:
                                                                    FontWeight
                                                                        .w700,
                                                                color: badgeFg,
                                                              ),
                                                            ),
                                                          ),
                                                        ],
                                                      ),
                                                    ),
                                                  ),
                                                  _ChatMessageRichBody(
                                                    text: isLongExpanded
                                                        ? displayText
                                                        : _buildLongMessagePreview(
                                                            displayText,
                                                          ),
                                                    baseStyle: TextStyle(
                                                      fontSize: 13.5,
                                                      height: 1.44,
                                                      color: bubbleFg,
                                                    ),
                                                    isDark: isDark,
                                                    isMine: isMine,
                                                    maxLines: isLongExpanded
                                                        ? null
                                                        : 12,
                                                    onOpenLink: (url, label) =>
                                                        _openMarkdownLink(
                                                          url,
                                                          label: label,
                                                        ),
                                                    onExpandCode:
                                                        (code, lang) =>
                                                            _openCodeArtifactSheet(
                                                              code: code,
                                                              language: lang,
                                                            ),
                                                  ),
                                                  const SizedBox(height: 6),
                                                  Semantics(
                                                    button: true,
                                                    expanded: isLongExpanded,
                                                    label: toggleLabel,
                                                    child: Tooltip(
                                                      message: toggleTooltip,
                                                      child: Material(
                                                        color:
                                                            Colors.transparent,
                                                        child: InkWell(
                                                          key: ValueKey(
                                                            'msg-expand-toggle-${m.id}',
                                                          ),
                                                          borderRadius:
                                                              BorderRadius.circular(
                                                                8,
                                                              ),
                                                          onTap: () =>
                                                              _toggleLongMessageExpanded(
                                                                m.id,
                                                              ),
                                                          child: ConstrainedBox(
                                                            constraints:
                                                                const BoxConstraints(
                                                                  minWidth: 48,
                                                                  minHeight: 48,
                                                                ),
                                                            child: Container(
                                                              width: double
                                                                  .infinity,
                                                              alignment:
                                                                  Alignment
                                                                      .centerLeft,
                                                              padding:
                                                                  const EdgeInsets.symmetric(
                                                                    horizontal:
                                                                        4,
                                                                    vertical:
                                                                        10,
                                                                  ),
                                                              decoration: BoxDecoration(
                                                                border: Border(
                                                                  top: BorderSide(
                                                                    color: bubbleFg.withValues(
                                                                      alpha: isMine
                                                                          ? 0.16
                                                                          : 0.12,
                                                                    ),
                                                                    width: 0.7,
                                                                  ),
                                                                ),
                                                              ),
                                                              child: Row(
                                                                children: [
                                                                  Expanded(
                                                                    child: Text(
                                                                      toggleLabel,
                                                                      maxLines:
                                                                          1,
                                                                      overflow:
                                                                          TextOverflow
                                                                              .ellipsis,
                                                                      style: TextStyle(
                                                                        fontSize:
                                                                            12.5,
                                                                        fontWeight:
                                                                            FontWeight
                                                                                .w700,
                                                                        color:
                                                                            badgeFg,
                                                                      ),
                                                                    ),
                                                                  ),
                                                                  Icon(
                                                                    isLongExpanded
                                                                        ? Icons
                                                                              .expand_less_rounded
                                                                        : Icons
                                                                              .expand_more_rounded,
                                                                    size: 18,
                                                                    color:
                                                                        badgeFg,
                                                                  ),
                                                                ],
                                                              ),
                                                            ),
                                                          ),
                                                        ),
                                                      ),
                                                    ),
                                                  ),
                                                ],
                                              );
                                            },
                                          ),
                                        ] else if (_shouldCollapseLongMessage(
                                          displayText,
                                        )) ...[
                                          _ChatMessageRichBody(
                                            text: _buildLongMessagePreview(
                                              displayText,
                                            ),
                                            baseStyle: TextStyle(
                                              fontSize: 13.5,
                                              height: 1.44,
                                              color: bubbleFg,
                                            ),
                                            isDark: isDark,
                                            isMine: isMine,
                                            maxLines: 12,
                                            onOpenLink: (url, label) =>
                                                _openMarkdownLink(
                                                  url,
                                                  label: label,
                                                ),
                                            onExpandCode: (code, lang) =>
                                                _openCodeArtifactSheet(
                                                  code: code,
                                                  language: lang,
                                                ),
                                          ),
                                          const SizedBox(height: 8),
                                          InkWell(
                                            key: ValueKey(
                                              'msg-view-all-${m.id}',
                                            ),
                                            borderRadius: BorderRadius.circular(
                                              8,
                                            ),
                                            onTap: () => _openFullMessageViewer(
                                              context,
                                              sender: isMine
                                                  ? s.t('나', 'Me')
                                                  : widget.controller
                                                        .senderLabelFor(m),
                                              timeLabel: _formatClock(
                                                m.sentAt,
                                                s,
                                              ),
                                              text: displayText,
                                              isMine: isMine,
                                            ),
                                            child: Container(
                                              padding: const EdgeInsets.only(
                                                top: 7,
                                              ),
                                              decoration: BoxDecoration(
                                                border: Border(
                                                  top: BorderSide(
                                                    color: bubbleFg.withValues(
                                                      alpha: isMine
                                                          ? 0.16
                                                          : 0.12,
                                                    ),
                                                    width: 0.7,
                                                  ),
                                                ),
                                              ),
                                              child: Row(
                                                children: [
                                                  Text(
                                                    s.t('전체보기', 'View all'),
                                                    style: TextStyle(
                                                      fontSize: 12.5,
                                                      fontWeight:
                                                          FontWeight.w600,
                                                      color: bubbleFg
                                                          .withValues(
                                                            alpha: 0.9,
                                                          ),
                                                    ),
                                                  ),
                                                  const Spacer(),
                                                  Icon(
                                                    Icons.chevron_right_rounded,
                                                    size: 17,
                                                    color: bubbleFg.withValues(
                                                      alpha: 0.72,
                                                    ),
                                                  ),
                                                ],
                                              ),
                                            ),
                                          ),
                                        ] else
                                          _ChatMessageRichBody(
                                            text: displayText,
                                            baseStyle: TextStyle(
                                              fontSize: 13.5,
                                              height: 1.44,
                                              color: bubbleFg,
                                            ),
                                            isDark: isDark,
                                            isMine: isMine,
                                            onOpenLink: (url, label) =>
                                                _openMarkdownLink(
                                                  url,
                                                  label: label,
                                                ),
                                            onExpandCode: (code, lang) =>
                                                _openCodeArtifactSheet(
                                                  code: code,
                                                  language: lang,
                                                ),
                                          ),
                                      ],
                                      if (splitTopicTaskId != null &&
                                          widget.roomId !=
                                              'task:$splitTopicTaskId')
                                        Padding(
                                          padding: const EdgeInsets.only(
                                            top: 8,
                                          ),
                                          child: _buildSplitTopicJumpChip(
                                            context: context,
                                            s: s,
                                            taskId: splitTopicTaskId,
                                            isDark: isDark,
                                            isMine: isMine,
                                          ),
                                        ),
                                      if (approval != null)
                                        _buildApprovalCard(s, approval, isDark),
                                      if (parsedChoices.choices.isNotEmpty &&
                                          approval == null &&
                                          !hasReportCard)
                                        Padding(
                                          padding: const EdgeInsets.only(
                                            top: 8,
                                          ),
                                          child: Wrap(
                                            spacing: 6,
                                            runSpacing: 6,
                                            children: [
                                              for (final choice
                                                  in parsedChoices.choices)
                                                OutlinedButton(
                                                  style: OutlinedButton.styleFrom(
                                                    foregroundColor: isDark
                                                        ? AppColors.primaryText
                                                        : AppColors.lightTeal,
                                                    backgroundColor: isDark
                                                        ? AppColors.primaryBg
                                                        : AppColors.lightTeal
                                                              .withValues(
                                                                alpha: 0.08,
                                                              ),
                                                    side: BorderSide(
                                                      color: isDark
                                                          ? AppColors
                                                                .primaryBorder
                                                          : AppColors.lightTeal
                                                                .withValues(
                                                                  alpha: 0.45,
                                                                ),
                                                    ),
                                                    padding:
                                                        const EdgeInsets.symmetric(
                                                          horizontal: 11,
                                                          vertical: 6,
                                                        ),
                                                    minimumSize: const Size(
                                                      0,
                                                      32,
                                                    ),
                                                    tapTargetSize:
                                                        MaterialTapTargetSize
                                                            .shrinkWrap,
                                                    shape: RoundedRectangleBorder(
                                                      borderRadius:
                                                          BorderRadius.circular(
                                                            10,
                                                          ),
                                                    ),
                                                  ),
                                                  onPressed: choicesDisabled
                                                      ? null
                                                      : () => _sendQuickChoice(
                                                          m,
                                                          choice,
                                                        ),
                                                  child: Text(
                                                    choice,
                                                    style: const TextStyle(
                                                      fontSize: 12.5,
                                                      fontWeight:
                                                          FontWeight.w600,
                                                    ),
                                                  ),
                                                ),
                                            ],
                                          ),
                                        ),
                                      for (final att in m.attachments)
                                        Padding(
                                          padding: const EdgeInsets.only(
                                            top: 6,
                                          ),
                                          child: _buildAttachment(
                                            context,
                                            att,
                                            bubbleFg,
                                          ),
                                        ),
                                    ],
                                  ),
                                    ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                    if (!alignRight && !isFirstInGroup && !_isSelectionMode)
                      // Grouped follow-up bot replies have no sender header, so
                      // keep time / star / listen / unread reachable in a quiet
                      // meta row under the document body.
                      Padding(
                        padding: const EdgeInsets.only(left: 2, top: 3),
                        child: buildDocMeta(),
                      ),
                    if (!alignRight &&
                        !_isSelectionMode &&
                        displayText.trim().isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(left: 1, top: 1),
                        child: buildDocFooter(),
                      ),
                    if (reactions.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 2),
                        child: Wrap(
                          key: ValueKey('msg-reactions-wrap-${m.id}'),
                          spacing: 4,
                          runSpacing: 2,
                          alignment: alignRight
                              ? WrapAlignment.end
                              : WrapAlignment.start,
                          children: [
                            for (final emoji in reactions)
                              Semantics(
                                button: true,
                                selected: true,
                                label: s.t(
                                  '반응 $emoji 해제',
                                  'Remove reaction $emoji',
                                ),
                                child: Tooltip(
                                  message: s.t(
                                    '반응 $emoji 토글',
                                    'Toggle reaction $emoji',
                                  ),
                                  child: Material(
                                    color: Colors.transparent,
                                    child: InkWell(
                                      key: ValueKey(
                                        'msg-reaction-pill-${m.id}-$emoji',
                                      ),
                                      borderRadius: BorderRadius.circular(999),
                                      onTap: _isSelectionMode
                                          ? () => _toggleMessageSelection(m.id)
                                          : () => unawaited(
                                              _toggleMessageReaction(
                                                m.id,
                                                emoji,
                                              ),
                                            ),
                                      child: ConstrainedBox(
                                        constraints: const BoxConstraints(
                                          minWidth: 48,
                                          minHeight: 48,
                                        ),
                                        child: Align(
                                          widthFactor: 1.0,
                                          alignment: Alignment.center,
                                          child: Container(
                                            padding: const EdgeInsets.symmetric(
                                              horizontal: 10,
                                              vertical: 5,
                                            ),
                                            decoration: BoxDecoration(
                                              color: isDark
                                                  ? AppColors.darkCard
                                                  : AppColors.lightCard,
                                              borderRadius:
                                                  BorderRadius.circular(999),
                                              border: Border.all(
                                                color:
                                                    (isDark
                                                            ? AppColors.teal
                                                            : const Color(
                                                                0xFF0A534D,
                                                              ))
                                                        .withValues(
                                                          alpha: 0.55,
                                                        ),
                                                width: 0.9,
                                              ),
                                            ),
                                            child: Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: [
                                                Text(
                                                  emoji,
                                                  style: const TextStyle(
                                                    fontSize: 13,
                                                    height: 1.1,
                                                  ),
                                                ),
                                                const SizedBox(width: 4),
                                                Text(
                                                  '1',
                                                  style: TextStyle(
                                                    fontSize: 11.5,
                                                    fontWeight: FontWeight.w700,
                                                    fontFeatures: const [
                                                      FontFeature.tabularFigures(),
                                                    ],
                                                    color: isDark
                                                        ? AppColors.teal
                                                        : const Color(
                                                            0xFF0A534D,
                                                          ),
                                                  ),
                                                ),
                                              ],
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                          ],
                        ),
                      ),
                    if (threadReplies.isNotEmpty)
                      Semantics(
                        button: true,
                        label: s.t(
                          '답장 ${threadReplies.length}개 보기',
                          'View ${threadReplies.length} ${threadReplies.length == 1 ? 'reply' : 'replies'}',
                        ),
                        child: Tooltip(
                          message: s.t('답장 스레드 보기', 'View reply thread'),
                          child: Material(
                            color: Colors.transparent,
                            child: InkWell(
                              key: ValueKey('msg-thread-pill-${m.id}'),
                              borderRadius: BorderRadius.circular(999),
                              onTap: _isSelectionMode
                                  ? () => _toggleMessageSelection(m.id)
                                  : () => unawaited(
                                      _openReplyThreadSheet(
                                        rootMsg: m,
                                        replies: threadReplies,
                                        timeline: timeline,
                                        leadingOffset: leadingOffset,
                                        totalItems: totalListItems,
                                      ),
                                    ),
                              child: ConstrainedBox(
                                constraints: const BoxConstraints(
                                  minWidth: 48,
                                  minHeight: 48,
                                ),
                                child: Align(
                                  widthFactor: 1.0,
                                  alignment: Alignment.center,
                                  child: Container(
                                    key: ValueKey(
                                      'msg-thread-pill-chip-${m.id}',
                                    ),
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 10,
                                      vertical: 5,
                                    ),
                                    decoration: BoxDecoration(
                                      color: isDark
                                          ? AppColors.darkCard
                                          : AppColors.lightCard,
                                      borderRadius: BorderRadius.circular(999),
                                      border: Border.all(
                                        color:
                                            (isDark
                                                    ? AppColors.teal
                                                    : AppColors.chatUnreadLight)
                                                .withValues(
                                                  alpha: isDark ? 0.50 : 0.45,
                                                ),
                                        width: 0.9,
                                      ),
                                    ),
                                    child: Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Flexible(
                                          child: Text(
                                            s.t(
                                              '💬 ${threadReplies.length}개 답장',
                                              '💬 ${threadReplies.length} ${threadReplies.length == 1 ? 'reply' : 'replies'}',
                                            ),
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: TextStyle(
                                              fontSize: 12,
                                              fontWeight: FontWeight.w700,
                                              color: isDark
                                                  ? AppColors.teal
                                                  : AppColors.chatUnreadLight,
                                            ),
                                          ),
                                        ),
                                        const SizedBox(width: 2),
                                        Icon(
                                          Icons.chevron_right_rounded,
                                          size: 16,
                                          color: isDark
                                              ? AppColors.teal
                                              : AppColors.chatUnreadLight,
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
              if (isPeerB) ...[const SizedBox(width: 8), buildPeerAvatar()],
            ],
          );
                if (!_isSelectionMode) {
                  if (widget.roomId == 'history') {
                    return messageRow;
                  }
                  final replyBg = isDark
                      ? AppColors.primaryBg
                      : const Color(0xFFF0FDFA);
                  final replyBorder = isDark
                      ? AppColors.primaryBorder
                      : const Color(0xFF99F6E4);
                  final replyFg = isDark
                      ? AppColors.primaryText
                      : AppColors.chatUnreadLight;
                  return Dismissible(
                    key: ValueKey('msg-swipe-reply-${m.id}'),
                    direction: DismissDirection.startToEnd,
                    dismissThresholds: const {
                      DismissDirection.startToEnd: 0.22,
                    },
                    confirmDismiss: (_) async {
                      if (!mounted) return false;
                      _triggerLightHaptic();
                      setState(() => _replyTo = m);
                      _textFocus.requestFocus();
                      return false;
                    },
                    background: Align(
                      alignment: Alignment.centerLeft,
                      child: Container(
                        margin: const EdgeInsets.only(left: 8),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 6,
                        ),
                        decoration: BoxDecoration(
                          color: replyBg,
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(color: replyBorder),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(Icons.reply_rounded, size: 16, color: replyFg),
                            const SizedBox(width: 4),
                            Text(
                              s.t('답장', 'Reply'),
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: replyFg,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    child: messageRow,
                  );
                }
                final checkFill = isDark
                    ? AppColors.teal
                    : AppColors.chatUnreadLight;
                final checkIconColor = isDark ? AppColors.darkBg : Colors.white;
                final unselectedBorder = isDark
                    ? AppColors.darkSoft
                    : AppColors.slateLightText;
                return Semantics(
                  selected: isSelected,
                  button: true,
                  label: isSelected
                      ? s.t('선택됨 · $senderName', 'Selected · $senderName')
                      : s.t('선택 안 됨 · $senderName', 'Not selected · $senderName'),
                  child: Material(
                    color: isSelected
                        ? checkFill.withValues(alpha: isDark ? 0.14 : 0.11)
                        : Colors.transparent,
                    borderRadius: BorderRadius.circular(12),
                    child: InkWell(
                      key: ValueKey('msg-select-row-${m.id}'),
                      borderRadius: BorderRadius.circular(12),
                      onTap: () => _toggleMessageSelection(m.id),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 4,
                          vertical: 4,
                        ),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.center,
                          children: [
                            Container(
                              key: ValueKey('msg-select-check-${m.id}'),
                              width: 22,
                              height: 22,
                              decoration: BoxDecoration(
                                color: isSelected
                                    ? checkFill
                                    : (isDark
                                          ? AppColors.darkCard
                                          : AppColors.lightCard),
                                shape: BoxShape.circle,
                                border: Border.all(
                                  color: isSelected
                                      ? checkFill
                                      : unselectedBorder,
                                  width: 1.6,
                                ),
                              ),
                              alignment: Alignment.center,
                              child: isSelected
                                  ? Icon(
                                      Icons.check_rounded,
                                      size: 14,
                                      color: checkIconColor,
                                    )
                                  : null,
                            ),
                            const SizedBox(width: 8),
                            Expanded(child: messageRow),
                          ],
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
        ],
      ),
    ),
    );
  }

  Widget _buildAttachment(
    BuildContext context,
    MessageAttachment att,
    Color fg,
  ) {
    final url = widget.controller.client?.attachmentUrl(att.id);
    final imgHeaders = widget.controller.client?.imageHeaders;
    if (att.isImage && url != null) {
      return GestureDetector(
        onTap: () {
          if (widget.attachmentLauncher == null && _mediaViewer.isSupported) {
            unawaited(_openAttachment(att, kind: 'image'));
            return;
          }
          showDialog<void>(
            context: context,
            builder: (_) => Dialog(
              backgroundColor: Colors.black,
              child: InteractiveViewer(
                child: Image.network(url, headers: imgHeaders),
              ),
            ),
          );
        },
        child: ClipRRect(
          borderRadius: BorderRadius.circular(10),
          child: Image.network(
            url,
            headers: imgHeaders,
            height: 176,
            fit: BoxFit.cover,
            loadingBuilder: (_, child, progress) {
              if (progress == null) return child;
              return Container(
                height: 120,
                width: 210,
                color: Colors.black.withValues(alpha: 0.22),
                alignment: Alignment.center,
                child: const SizedBox(
                  width: 22,
                  height: 22,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
              );
            },
            errorBuilder: (_, _, _) => Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
              decoration: BoxDecoration(
                color: Colors.black.withValues(alpha: 0.16),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.image_outlined, size: 16, color: fg),
                  const SizedBox(width: 6),
                  Flexible(
                    child: Text(
                      '${att.name}${att.sizeLabel.isNotEmpty ? ' · ${att.sizeLabel}' : ''}',
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 12, color: fg),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }
    if (att.isVideo && url != null) {
      return GestureDetector(
        key: ValueKey('video-att-${att.id}'),
        onTap: () => _openAttachment(att, kind: 'video'),
        child: Container(
          width: 230,
          decoration: BoxDecoration(
            color: const Color(0xFF0A0F18),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AppColors.teal.withValues(alpha: 0.42)),
          ),
          clipBehavior: Clip.antiAlias,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                height: 124,
                width: double.infinity,
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: [Color(0xFF132238), Color(0xFF090E17)],
                  ),
                ),
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    Container(
                      width: 48,
                      height: 48,
                      decoration: BoxDecoration(
                        color: AppColors.myBubbleDark.withValues(alpha: 0.92),
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: AppColors.teal.withValues(alpha: 0.7),
                          width: 1.5,
                        ),
                      ),
                      child: const Icon(
                        Icons.play_arrow_rounded,
                        color: Color(0xFFF0FDFA),
                        size: 28,
                      ),
                    ),
                    Positioned(
                      top: 8,
                      left: 8,
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 6,
                          vertical: 2,
                        ),
                        decoration: BoxDecoration(
                          color: Colors.black.withValues(alpha: 0.55),
                          borderRadius: BorderRadius.circular(5),
                        ),
                        child: Text(
                          att.sizeLabel.isNotEmpty
                              ? 'VIDEO · ${att.sizeLabel}'
                              : 'VIDEO',
                          style: const TextStyle(
                            fontSize: 10,
                            fontWeight: FontWeight.w700,
                            color: AppColors.teal,
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 7,
                ),
                child: Row(
                  children: [
                    const Icon(
                      Icons.movie_outlined,
                      size: 14,
                      color: AppColors.teal,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        att.name,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.darkText,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      );
    }
    if (att.isAudio && url != null) {
      return GestureDetector(
        onTap: () => _openAttachment(att, kind: 'audio'),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          decoration: BoxDecoration(
            color: Colors.black.withValues(alpha: 0.14),
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AppColors.teal.withValues(alpha: 0.35)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.play_circle_outline_rounded,
                size: 20,
                color: AppColors.teal,
              ),
              const SizedBox(width: 7),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 175),
                child: Text(
                  '${att.name}${att.sizeLabel.isNotEmpty ? ' · ${att.sizeLabel}' : ''}',
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: fg,
                  ),
                ),
              ),
            ],
          ),
        ),
      );
    }
    final downloadUrl = widget.controller.client?.attachmentUrl(
      att.id,
      inline: false,
    );
    return GestureDetector(
      onTap: downloadUrl == null ? null : () => _openAttachment(att),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
        decoration: BoxDecoration(
          color: Colors.black.withValues(alpha: 0.08),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.insert_drive_file_outlined, size: 15, color: fg),
            const SizedBox(width: 5),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 190),
              child: Text(
                att.name,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 12, color: fg),
              ),
            ),
            const SizedBox(width: 5),
            Icon(
              _downloadedFiles.containsKey(att.id)
                  ? Icons.check_circle_outline
                  : Icons.open_in_new,
              size: 13,
              color: _downloadedFiles.containsKey(att.id)
                  ? Colors.greenAccent.shade200
                  : fg.withValues(alpha: 0.75),
            ),
          ],
        ),
      ),
    );
  }

  void _showMessageActions(BuildContext context, TimelineMessage item) {
    final s = AppStrings.of(context, widget.controller);
    final m = item.primary;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final isStarred = _isTimelineItemStarred(item);
    final trimmedText = m.text.trim();
    final canReadFullscreen =
        trimmedText.length >= 300 || _hasFencedCodeBlock(trimmedText);
    final senderLabel = item.fromMe
        ? s.t('나', 'Me')
        : widget.controller.senderLabelFor(m);
    final timeLabel = _formatClock(m.sentAt, s);
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => SafeArea(
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
            if (item.fromMe && item.recipients.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 14, 16, 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.undeliveredCount == 0
                          ? s.t(
                              '✓ 모두 읽음 (${item.recipients.length}명)',
                              '✓ Read by all (${item.recipients.length})',
                            )
                          : s.t(
                              '읽음 확인 · ${item.recipients.length - item.undeliveredCount}/${item.recipients.length}명 전달됨',
                              'Read receipts · ${item.recipients.length - item.undeliveredCount}/${item.recipients.length} delivered',
                            ),
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: AppColors.teal,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: [
                        for (final r in item.recipients)
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            decoration: BoxDecoration(
                              color:
                                  (r.delivered
                                          ? AppColors.emerald
                                          : AppColors.amber)
                                      .withValues(alpha: 0.14),
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: Text(
                              '${widget.controller.peerLabelById(r.peerId)} ${r.delivered ? '✓' : '⏳'}',
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w600,
                                color: r.delivered
                                    ? AppColors.emerald
                                    : AppColors.amber,
                              ),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 6),
                    const Divider(height: 1),
                  ],
                ),
              ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 6),
              child: Row(
                key: const ValueKey('msg-action-reactions-row'),
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  for (final emoji in _kQuickReactionEmojis)
                    Builder(
                      builder: (_) {
                        final active = _reactionsForMessage(m.id).contains(
                          emoji,
                        );
                        final activeBg = isDark
                            ? AppColors.primaryBg
                            : const Color(0xFFF0FDFA);
                        final activeBorder = isDark
                            ? AppColors.teal
                            : AppColors.chatUnreadLight;
                        final idleBg = isDark
                            ? AppColors.darkCard
                            : const Color(0xFFF1F5F9);
                        final idleBorder = isDark
                            ? AppColors.darkBorder
                            : AppColors.lightBorder;
                        final reactTooltip = active
                            ? s.t('반응 $emoji 해제', 'Remove $emoji reaction')
                            : s.t('반응 $emoji 추가', 'React with $emoji');
                        return Semantics(
                          button: true,
                          selected: active,
                          label: reactTooltip,
                          child: Tooltip(
                            message: reactTooltip,
                            child: Material(
                              color: active ? activeBg : idleBg,
                              shape: CircleBorder(
                                side: BorderSide(
                                  color: active ? activeBorder : idleBorder,
                                  width: active ? 1.5 : 1,
                                ),
                              ),
                              child: InkWell(
                                key: ValueKey(
                                  'msg-action-react-${m.id}-$emoji',
                                ),
                                customBorder: const CircleBorder(),
                                onTap: () {
                                  Navigator.of(ctx).pop();
                                  unawaited(
                                    _toggleMessageReaction(m.id, emoji),
                                  );
                                },
                                child: SizedBox(
                                  width: 48,
                                  height: 48,
                                  child: Center(
                                    child: Text(
                                      emoji,
                                      style: const TextStyle(fontSize: 20),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                ],
              ),
            ),
            const Divider(height: 1),
            ListTile(
              leading: const Icon(Icons.reply),
              title: Text(s.t('인용 답장', 'Reply')),
              onTap: () {
                Navigator.of(ctx).pop();
                setState(() => _replyTo = m);
              },
            ),
            ListTile(
              key: const ValueKey('msg-action-star'),
              minTileHeight: 48,
              visualDensity: VisualDensity.standard,
              leading: Icon(
                isStarred ? Icons.star_rounded : Icons.star_outline_rounded,
                color: isDark ? AppColors.amber : AppColors.amberLightText,
              ),
              title: Text(
                isStarred
                    ? s.t('즐겨찾기 해제', 'Unstar')
                    : s.t('⭐ 즐겨찾기', '⭐ Star'),
              ),
              onTap: () {
                Navigator.of(ctx).pop();
                unawaited(_toggleStarMessageItem(item));
              },
            ),
            if (m.text.trim().isNotEmpty)
              ListTile(
                leading: Icon(
                  _speakingMsgId == m.id
                      ? Icons.stop_circle_outlined
                      : Icons.volume_up_outlined,
                ),
                title: Text(
                  _speakingMsgId == m.id
                      ? s.t('음성 읽기 중지', 'Stop Reading')
                      : s.t('음성으로 듣기 (내장 TTS)', 'Read Aloud (Built-in TTS)'),
                ),
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_toggleSpeakMessage(m));
                },
              ),
            ListTile(
              leading: const Icon(Icons.copy),
              title: Text(s.t('전체 복사', 'Copy All')),
              onTap: () {
                Clipboard.setData(ClipboardData(text: m.text));
                Navigator.of(ctx).pop();
                ScaffoldMessenger.of(context)
                  ..hideCurrentSnackBar()
                  ..showSnackBar(
                    SnackBar(
                      duration: const Duration(seconds: 2),
                      content: Text(s.t('복사되었습니다.', 'Copied.')),
                    ),
                  );
              },
            ),
            if (canReadFullscreen)
              ListTile(
                key: const ValueKey('msg-action-read-fullscreen'),
                minTileHeight: 48,
                visualDensity: VisualDensity.standard,
                leading: Icon(
                  Icons.chrome_reader_mode_outlined,
                  color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
                ),
                title: Text(s.t('전체 화면으로 읽기', 'Read Fullscreen')),
                onTap: () {
                  Navigator.of(ctx).pop();
                  _openMarkdownReaderSheet(
                    sender: senderLabel,
                    timeLabel: timeLabel,
                    text: m.text,
                  );
                },
              ),
            if (m.text.trim().isNotEmpty)
              ListTile(
                key: const ValueKey('msg-action-partial-copy'),
                leading: const Icon(Icons.select_all_rounded),
                title: Text(s.t('일부 텍스트 선택 · 복사', 'Select & Copy Text')),
                subtitle: Text(
                  s.t('원하는 부분만 드래그해서 복사', 'Drag to select and copy a portion'),
                ),
                onTap: () {
                  Navigator.of(ctx).pop();
                  _showPartialCopySheet(context, m.text);
                },
              ),
            ListTile(
              key: const ValueKey('msg-action-select'),
              minTileHeight: 48,
              visualDensity: VisualDensity.standard,
              leading: Icon(
                Icons.checklist_rounded,
                color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
              ),
              title: Text(s.t('메시지 여러 개 선택', 'Select Messages')),
              onTap: () {
                Navigator.of(ctx).pop();
                _enterSelectionMode(m.id);
              },
            ),
            ListTile(
              key: const ValueKey('msg-action-add-task'),
              leading: const Icon(Icons.push_pin_outlined),
              title: Text(s.t('업무 현황판에 등록', 'Add to Task Board')),
              onTap: () {
                Navigator.of(ctx).pop();
                unawaited(_showCreateTaskFromMessageSheet(m));
              },
            ),
            if (!widget.roomId.startsWith('task:') && widget.roomId != 'history')
              ListTile(
                key: const ValueKey('msg-action-split-topic'),
                minTileHeight: 48,
                visualDensity: VisualDensity.standard,
                leading: KubaiDuoIcon(
                  KubaiIconName.board,
                  size: 18,
                  color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
                ),
                title: Text(
                  s.t('이 메시지부터 업무 주제로 분리', 'Split to Topic from Here'),
                ),
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_showSplitTopicRoomSheet(context, anchorMessage: m));
                },
              ),
          ],
          ),
        ),
      ),
    );
  }

  static final RegExp _kSplitTopicNoticeRegex = RegExp(r'\(task:(\d+)\)');

  Widget _buildSplitTopicJumpChip({
    required BuildContext context,
    required AppStrings s,
    required int taskId,
    required bool isDark,
    required bool isMine,
  }) {
    final chipBg = isMine
        ? (isDark ? const Color(0xFF072522) : Colors.white)
        : (isDark ? AppColors.primaryBg : const Color(0xFFE6F6F3));
    final chipFg = isMine
        ? (isDark ? const Color(0xFF9BF5E5) : const Color(0xFF0A4F48))
        : (isDark ? AppColors.primaryText : const Color(0xFF0A4F48));
    final chipBorder = isMine
        ? (isDark ? const Color(0xFF28635A) : const Color(0xFF0F766E))
        : (isDark ? AppColors.primaryBorder : const Color(0xFF0F766E));
    return OutlinedButton.icon(
      key: Key('split-topic-jump-$taskId'),
      onPressed: () {
        _textFocus.unfocus();
        Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => ChatRoomScreen(
              controller: widget.controller,
              roomId: 'task:$taskId',
              attachmentPicker: widget.attachmentPicker,
              attachmentLauncher: widget.attachmentLauncher,
              voiceService: widget.voiceService,
              mediaViewerService: widget.mediaViewerService,
              onOpenBoard: widget.onOpenBoard,
            ),
          ),
        );
      },
      icon: KubaiDuoIcon(KubaiIconName.board, size: 16, color: chipFg),
      label: Text(
        s.t('업무 #$taskId 주제방 열기', 'Open Task #$taskId Topic Room'),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      style: OutlinedButton.styleFrom(
        foregroundColor: chipFg,
        backgroundColor: chipBg,
        side: BorderSide(color: chipBorder, width: 1),
        minimumSize: const Size(48, 48),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        tapTargetSize: MaterialTapTargetSize.padded,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
        textStyle: const TextStyle(
          fontSize: 12.5,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  Future<void> _showSplitTopicRoomSheet(
    BuildContext context, {
    ChatMessage? anchorMessage,
  }) async {
    final s = AppStrings.of(context, widget.controller);
    final roomMessages =
        widget.controller
            .messagesForRoom(widget.roomId)
            .where((m) => m.text.trim().isNotEmpty)
            .toList()
          ..sort((a, b) => a.id.compareTo(b.id));

    String initialTitle = '';
    if (anchorMessage != null && anchorMessage.text.trim().isNotEmpty) {
      initialTitle = _extractMessageTaskTitle(anchorMessage.text, s);
    } else if (roomMessages.isNotEmpty) {
      initialTitle = _extractMessageTaskTitle(roomMessages.last.text, s);
    }

    final initialAssignees = widget.controller
        .roomMembers(widget.roomId)
        .where((p) => !p.isHuman)
        .map((p) => p.id)
        .toSet();
    if (widget.roomId == 'all') {
      final onlineIds = widget.controller.botPeers
          .where((p) => p.isOnline)
          .map((p) => p.id)
          .toSet();
      if (onlineIds.isNotEmpty) {
        initialAssignees
          ..clear()
          ..addAll(onlineIds);
      }
    }

    final result = await showModalBottomSheet<TaskSplitResult>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _SplitTopicRoomSheet(
        controller: widget.controller,
        sourceRoomId: widget.roomId,
        roomMessages: roomMessages,
        initialTitle: initialTitle,
        initialAssignees: initialAssignees,
        anchorMessage: anchorMessage,
      ),
    );
    if (result == null || !mounted) return;

    ScaffoldMessenger.of(this.context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          persist: false,
          content: Text(
            s.t(
              '업무 #${result.task.id} 주제방으로 분리했습니다',
              'Split into Task #${result.task.id} topic room',
            ),
          ),
        ),
      );

    _textFocus.unfocus();
    final targetRoomId = result.room.id.trim().isNotEmpty
        ? result.room.id.trim()
        : 'task:${result.task.id}';
    await Navigator.of(this.context).push(
      MaterialPageRoute<void>(
        builder: (_) => ChatRoomScreen(
          controller: widget.controller,
          roomId: targetRoomId,
          attachmentPicker: widget.attachmentPicker,
          attachmentLauncher: widget.attachmentLauncher,
          voiceService: widget.voiceService,
          mediaViewerService: widget.mediaViewerService,
          onOpenBoard: widget.onOpenBoard,
        ),
      ),
    );
  }

  String _extractMessageTaskTitle(String rawText, AppStrings s) {
    for (final line in rawText.split(RegExp(r'\r?\n'))) {
      final trimmed = line.trim();
      if (trimmed.isNotEmpty) {
        if (trimmed.length <= 80) return trimmed;
        return trimmed.substring(0, 80).trimRight();
      }
    }
    return s.t('메시지 업무', 'Message Task');
  }

  Future<void> _showCreateTaskFromMessageSheet(ChatMessage m) async {
    final s = AppStrings.of(context, widget.controller);
    final initialTitle = _extractMessageTaskTitle(m.text, s);
    final initialDesc = m.text.trim();
    await _openCreateTaskSheet(
      s: s,
      initialTitle: initialTitle,
      initialDescription: initialDesc,
      roomId: widget.roomId == 'history' ? null : widget.roomId,
      sourceMessageId: m.id > 0 ? m.id : null,
    );
  }

  Future<void> _openCreateTaskSheet({
    required AppStrings s,
    required String initialTitle,
    required String initialDescription,
    required String? roomId,
    required int? sourceMessageId,
  }) async {
    final initialAssignees = <String>{};
    if (widget.roomId.startsWith('direct:')) {
      final peerId = widget.roomId.substring(7);
      if (widget.controller.botPeers.any((b) => b.id == peerId)) {
        initialAssignees.add(peerId);
      }
    }
    final created = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _CreateTaskFromMessageSheet(
        controller: widget.controller,
        initialTitle: initialTitle,
        initialDescription: initialDescription,
        initialAssignees: initialAssignees,
        roomId: roomId,
        sourceMessageId: sourceMessageId,
      ),
    );
    if (created != true || !mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          persist: false,
          content: Text(s.t('업무 등록됨', 'Task created')),
          action: SnackBarAction(
            label: s.t('현황판 보기', 'View Board'),
            onPressed: () {
              final cb = widget.onOpenBoard;
              if (cb != null) {
                cb();
                return;
              }
              if (!mounted) return;
              Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) => Scaffold(
                    appBar: AppBar(
                      title: Text(s.t('업무 현황판', 'Task Board')),
                    ),
                    body: BoardTab(controller: widget.controller),
                  ),
                ),
              );
            },
          ),
        ),
      );
  }

  static const int _kCollapseCharLimit = 420;
  static const int _kCollapseLineLimit = 12;
  static const int _kPreviewCharLimit = 360;
  static const int _kPreviewLineLimit = 10;

  bool _shouldCollapseLongMessage(String text) {
    final trimmed = text.trim();
    if (trimmed.length > _kCollapseCharLimit) return true;
    var lines = 1;
    for (var i = 0; i < trimmed.length; i++) {
      if (trimmed.codeUnitAt(i) == 10) {
        lines++;
        if (lines >= _kCollapseLineLimit) return true;
      }
    }
    return false;
  }

  String _buildLongMessagePreview(String text) {
    return buildSmartMessagePreview(
      text,
      maxLines: _kPreviewLineLimit,
      maxChars: _kPreviewCharLimit,
    );
  }

  void _openFullMessageViewer(
    BuildContext context, {
    required String sender,
    required String timeLabel,
    required String text,
    required bool isMine,
  }) {
    final s = AppStrings.of(context, widget.controller);
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (ctx) {
          final isDark = Theme.of(ctx).brightness == Brightness.dark;
          final fg = isDark ? AppColors.darkText : AppColors.lightText;
          final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
          return Scaffold(
            key: const ValueKey('full-message-viewer'),
            appBar: AppBar(
              titleSpacing: 0,
              title: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    sender,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -0.2,
                    ),
                  ),
                  if (timeLabel.isNotEmpty)
                    Text(
                      timeLabel,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w500,
                        color: muted,
                      ),
                    ),
                ],
              ),
              bottom: PreferredSize(
                preferredSize: const Size.fromHeight(0.6),
                child: Container(
                  height: 0.6,
                  color: isDark
                      ? Colors.white.withValues(alpha: 0.08)
                      : const Color(0xFFE5ECF2),
                ),
              ),
              actions: [
                TextButton.icon(
                  onPressed: () {
                    Clipboard.setData(ClipboardData(text: text));
                    ScaffoldMessenger.of(ctx)
                      ..hideCurrentSnackBar()
                      ..showSnackBar(
                        SnackBar(
                          duration: const Duration(seconds: 2),
                          content: Text(s.t('복사되었습니다.', 'Copied.')),
                        ),
                      );
                  },
                  icon: const Icon(Icons.copy_rounded, size: 16),
                  label: Text(
                    s.t('복사', 'Copy'),
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                const SizedBox(width: 4),
              ],
            ),
            body: SafeArea(
              child: SelectionArea(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(18, 16, 18, 36),
                  child: SizedBox(
                    width: double.infinity,
                    child: _ChatMessageRichBody(
                      key: const ValueKey('full-message-text'),
                      text: text,
                      baseStyle: TextStyle(
                        fontSize: 15,
                        height: 1.6,
                        color: fg,
                      ),
                      isDark: isDark,
                      isMine: false,
                      onOpenLink: (url, label) =>
                          _openMarkdownLink(url, label: label),
                      onExpandCode: (code, lang) => _openCodeArtifactSheet(
                        code: code,
                        language: lang,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
        },
      ),
    );
  }

  void _showPartialCopySheet(BuildContext context, String text) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      backgroundColor: isDark ? AppColors.darkPanel : AppColors.lightCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(
          top: Radius.circular(AppRadius.sheet),
        ),
      ),
      clipBehavior: Clip.antiAlias,
      builder: (ctx) {
        final maxHeight = MediaQuery.of(ctx).size.height * 0.78;
        final textColor = isDark ? AppColors.darkText : const Color(0xFF0F172A);
        final hintColor = isDark ? AppColors.darkSoft : const Color(0xFF475569);
        final boxBg = isDark ? AppColors.darkCard : AppColors.lightBg;
        final boxBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
        final accent = isDark ? AppColors.teal : AppColors.lightTeal;

        return ConstrainedBox(
          constraints: BoxConstraints(maxHeight: maxHeight),
          child: SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          s.t('일부 텍스트 선택 · 복사', 'Select & Copy Text'),
                          style: TextStyle(
                            fontSize: 15.5,
                            fontWeight: FontWeight.w700,
                            color: textColor,
                          ),
                        ),
                      ),
                      TextButton.icon(
                        style: TextButton.styleFrom(
                          foregroundColor: accent,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 10,
                            vertical: 6,
                          ),
                          minimumSize: const Size(0, 32),
                          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        ),
                        onPressed: () {
                          Clipboard.setData(ClipboardData(text: text));
                          Navigator.of(ctx).pop();
                          ScaffoldMessenger.of(context)
                            ..hideCurrentSnackBar()
                            ..showSnackBar(
                              SnackBar(
                                duration: const Duration(seconds: 2),
                                content: Text(s.t('복사되었습니다.', 'Copied.')),
                              ),
                            );
                        },
                        icon: const Icon(Icons.copy_rounded, size: 16),
                        label: Text(
                          s.t('전체 복사', 'Copy All'),
                          style: const TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      IconButton(
                        tooltip: s.t('닫기', 'Close'),
                        icon: Icon(
                          Icons.close_rounded,
                          size: 20,
                          color: hintColor,
                        ),
                        visualDensity: VisualDensity.compact,
                        onPressed: () => Navigator.of(ctx).pop(),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    s.t(
                      '복사할 부분을 길게 누르거나 드래그해서 선택하세요.',
                      'Long-press or drag to select the text you want to copy.',
                    ),
                    style: TextStyle(fontSize: 12, color: hintColor),
                  ),
                  const SizedBox(height: 12),
                  Flexible(
                    child: Container(
                      width: double.infinity,
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: boxBg,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: boxBorder),
                      ),
                      child: SingleChildScrollView(
                        child: SelectableText(
                          text,
                          key: const ValueKey('partial-copy-selectable-text'),
                          enableInteractiveSelection: true,
                          style: TextStyle(
                            fontSize: 14.5,
                            height: 1.5,
                            color: textColor,
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

