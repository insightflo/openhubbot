import 'dart:async';
import 'dart:math' as math;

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

  /// Waits after the first, second, ... failure in a row; the last one repeats.
  static const List<Duration> retryDelays = <Duration>[
    Duration(seconds: 5),
    Duration(seconds: 10),
    Duration(seconds: 20),
    Duration(seconds: 60),
  ];

  /// A sent message may still turn into a job for this long.
  static const Duration awaitReply = Duration(minutes: 10);

  late final AppLifecycleListener _lifecycle;
  HubController? _controller;
  String _watchKey = '';
  String _hubId = '';

  /// Goes up with every hub switch, so late answers of the old one are dropped.
  int _generation = 0;
  TimelineMessage? _lastMessage;
  List<HubBotJobCard> _cards = const <HubBotJobCard>[];
  int _pending = 0;
  bool _supported = true;
  bool _loaded = false;
  bool _loading = false;
  bool _denied = false;
  int _failedLoads = 0;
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

  /// The first answer never came. [refresh] tries again.
  bool get hasFailed => !_loaded && _failedLoads > 0;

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
      _generation++;
      drafts.clear();
      _failures.clear();
    }
    _failedLoads = 0;
    _denied = false;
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
    final itemSentAt = sentAt(item);
    final found = <HubBotJobCard>[
      for (final card in _cards)
        if (card.roomId == roomId &&
            (card.requestMessageId > 0
                ? item.ids.contains(card.requestMessageId)
                : itemSentAt > 0 &&
                      itemSentAt <= card.createdAt &&
                      (next == null || sentAt(next) > card.createdAt)))
          card,
    ];
    return found..sort((a, b) => a.id.compareTo(b.id));
  }

  Future<void> refresh() async {
    final controller = _controller;
    if (_disposed || _paused || controller == null || !_supported) return;
    if (_loading) {
      _refreshAgain = true;
      return;
    }
    _loading = true;
    _stopTimer();
    final generation = _generation;
    try {
      final result = await controller.fetchHubBotJobCards();
      if (_disposed) return;
      if (generation == _generation && result != null) _take(result);
    } catch (error) {
      if (_disposed) return;
      if (generation == _generation) {
        // Keep the cards on screen and try again later. A hub that refuses the
        // sign-in is not asked again until the screen or the hub changes.
        _failedLoads++;
        _denied =
            error is HubApiException &&
            (error.statusCode == 401 || error.statusCode == 403);
        if (!_loaded) notifyListeners();
      }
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

  void _take(HubBotJobsResult result) {
    final cards = result.cards ?? const <HubBotJobCard>[];
    final changed =
        !_loaded ||
        cards.length != _cards.length ||
        Iterable<int>.generate(
          cards.length,
        ).any((index) => cards[index].fingerprint != _cards[index].fingerprint);
    _supported = result.cards != null;
    _pending = result.pending;
    _failedLoads = 0;
    _denied = false;
    _loaded = true;
    if (!changed) return;
    _cards = cards;
    onCardsChanged?.call();
    notifyListeners();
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
    final generation = _generation;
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
    if (result != JobActionResult.ok && generation == _generation) {
      _failures[jobId] = result;
    }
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
    if (!_supported || _denied || _paused || !inFront) return;
    final working = _pending > 0 || _cards.any((card) => card.isActive);
    if (!working && !_isAwaitingReply && _failedLoads == 0) return;
    final delay = _failedLoads == 0
        ? pollInterval
        : retryDelays[math.min(_failedLoads, retryDelays.length) - 1];
    _timer = Timer(delay, () => unawaited(refresh()));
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
