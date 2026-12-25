import 'dart:async';

import 'package:flutter/widgets.dart';

import '../models/hub_models.dart';
import '../services/hub_api_client.dart';
import 'hub_controller.dart';

/// Result of a [JobCardsFeed] action, so the screen can word the error.
enum JobActionResult { ok, alreadyFinishing, failed }

/// Job cards of the connected hub, for one screen.
///
/// Refreshes when the open chat gets a new message, and every [pollInterval]
/// only while work is running and the app is in front. Nothing here raises a
/// notification.
class JobCardsFeed extends ChangeNotifier {
  JobCardsFeed() {
    _lifecycle = AppLifecycleListener(
      onHide: _stopTimer,
      onShow: () {
        if (_controller != null && !_paused) unawaited(refresh());
      },
    );
  }

  static const Duration pollInterval = Duration(seconds: 5);

  /// A sent message may still turn into a job for this long.
  static const Duration awaitReply = Duration(minutes: 10);

  late final AppLifecycleListener _lifecycle;
  HubController? _controller;
  String _watchKey = '';
  String _hubId = '';
  TimelineMessage? _lastMessage;
  List<HubBotJobCard> _cards = const <HubBotJobCard>[];
  int _pending = 0;
  bool _supported = true;
  bool _loaded = false;
  bool _loading = false;
  bool _refreshAgain = false;
  bool _disposed = false;
  bool _busy = false;
  bool _paused = false;
  Timer? _timer;

  /// Unsent instructions, kept per job while the screen is open.
  final Map<int, String> drafts = <int, String>{};
  final Map<int, JobActionResult> _failures = <int, JobActionResult>{};

  /// Called right before new cards are laid out.
  VoidCallback? onCardsChanged;

  List<HubBotJobCard> get cards => _cards;
  bool get isBusy => _busy;

  /// `false` until the first answer, so a screen can tell empty from loading.
  bool get isLoaded => _loaded;

  /// The connected hub is too old to report job cards.
  bool get isUnsupported => !_supported;

  JobActionResult? failureOf(int jobId) => _failures[jobId];

  HubBotJobCard? cardById(int jobId) {
    for (final card in _cards) {
      if (card.id == jobId) return card;
    }
    return null;
  }

  /// Points the feed at what is on screen. Safe to call from every build.
  void watch(
    HubController controller, {
    String roomId = '',
    TimelineMessage? lastMessage,
  }) {
    final hubId = controller.activeHub?.id ?? '';
    final key = '$hubId|$roomId|${lastMessage?.primary.id ?? 0}';
    if (identical(_controller, controller) && _watchKey == key) return;
    _paused = false;
    if (!identical(_controller, controller) || _hubId != hubId) {
      _cards = const <HubBotJobCard>[];
      _pending = 0;
      _supported = true;
      _loaded = false;
    }
    _controller = controller;
    _hubId = hubId;
    _watchKey = key;
    _lastMessage = lastMessage;
    scheduleMicrotask(refresh);
  }

  /// Stops asking while the screen is hidden; the next [watch] resumes.
  void pause() {
    _paused = true;
    _watchKey = '';
    _stopTimer();
  }

  /// This room's cards that belong right under [item], oldest first.
  List<HubBotJobCard> cardsUnder(
    String roomId,
    TimelineMessage item,
    TimelineMessage? next,
  ) {
    if (_cards.isEmpty) return const <HubBotJobCard>[];
    int sentAt(TimelineMessage message) =>
        DateTime.tryParse(message.primary.sentAt)?.millisecondsSinceEpoch ?? 0;
    final found = <HubBotJobCard>[
      for (final card in _cards)
        if (card.roomId == roomId &&
            (card.requestMessageId > 0
                ? item.ids.contains(card.requestMessageId)
                : sentAt(item) <= card.createdAt &&
                      (next == null || sentAt(next) > card.createdAt)))
          card,
    ];
    return found..sort((a, b) => a.id.compareTo(b.id));
  }

  Future<void> refresh() async {
    final controller = _controller;
    if (_disposed || controller == null || !_supported) return;
    if (_loading) {
      _refreshAgain = true;
      return;
    }
    _loading = true;
    _stopTimer();
    final hubId = _hubId;
    try {
      final result = await controller.fetchHubBotJobCards();
      if (_disposed) return;
      if (hubId == _hubId && result != null) {
        _supported = result.cards != null;
        _cards = result.cards ?? const <HubBotJobCard>[];
        _pending = result.pending;
        _loaded = true;
        onCardsChanged?.call();
        notifyListeners();
      }
    } catch (_) {
      // Keep the cards on screen; the next poll tries again.
    } finally {
      _loading = false;
    }
    if (_disposed) return;
    if (_refreshAgain) {
      _refreshAgain = false;
      return refresh();
    }
    _schedule();
  }

  Future<JobActionResult> sendInstruction(
    HubBotJobCard card,
    String message, {
    bool acceptDirection = false,
  }) => _act(
    card.id,
    (controller) => controller.messageHubBotJob(
      card.id,
      message,
      acceptDirection: acceptDirection,
    ),
  );

  Future<JobActionResult> stop(HubBotJobCard card) =>
      _act(card.id, (controller) => controller.cancelHubBotJob(card.id));

  Future<JobActionResult> _act(
    int jobId,
    Future<Object?> Function(HubController controller) action,
  ) async {
    final controller = _controller;
    if (_busy || controller == null) return JobActionResult.failed;
    _busy = true;
    _failures.remove(jobId);
    notifyListeners();
    var result = JobActionResult.ok;
    try {
      await action(controller);
    } on HubApiException catch (error) {
      result = error.statusCode == 409
          ? JobActionResult.alreadyFinishing
          : JobActionResult.failed;
    } catch (_) {
      result = JobActionResult.failed;
    }
    _busy = false;
    if (_disposed) return result;
    if (result != JobActionResult.ok) _failures[jobId] = result;
    notifyListeners();
    await refresh();
    return result;
  }

  bool get _isAwaitingReply {
    final last = _lastMessage;
    if (last == null || !last.fromMe) return false;
    final sentAt = DateTime.tryParse(last.primary.sentAt);
    return sentAt != null && DateTime.now().difference(sentAt) < awaitReply;
  }

  void _schedule() {
    _stopTimer();
    final state = WidgetsBinding.instance.lifecycleState;
    final inFront =
        state == null ||
        state == AppLifecycleState.resumed ||
        state == AppLifecycleState.inactive;
    if (!_supported || _paused || !inFront) return;
    final working = _pending > 0 || _cards.any((card) => card.isActive);
    if (!working && !_isAwaitingReply) return;
    _timer = Timer(pollInterval, () => unawaited(refresh()));
  }

  void _stopTimer() {
    _timer?.cancel();
    _timer = null;
  }

  @override
  void dispose() {
    _disposed = true;
    _stopTimer();
    _lifecycle.dispose();
    super.dispose();
  }
}
