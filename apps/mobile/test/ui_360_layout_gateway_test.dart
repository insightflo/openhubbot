import 'dart:async' as async;
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

const double _kViewportWidth = 360;
const double _kViewportHeight = 640;
const double _kImeInset = 260;
const double _kImeTop = _kViewportHeight - _kImeInset;

const String _cjkRun =
    '모바일레이아웃게이트웨이장문한국어텍스트공백없음육십자이상확인용문자열입니다추가글자를더붙여서육십자를넘기는검증용한글문장';
const String _longToken =
    'gateway0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-extra-long-token-without-spaces';
const String _multiLineCopy =
    '첫 번째 줄: 레이아웃 게이트웨이가 긴 본문을 감싸는지 확인합니다.\n'
    'Second line: the same copy must remain inside the narrow viewport.\n'
    '세 번째 줄: https://example.invalid/$_longToken';
const String _longTaskTitle = '긴 업무 $_cjkRun$_longToken';
const String _longTaskLatest =
    '최신 상태 업데이트 $_cjkRun$_longToken\n$_multiLineCopy';
const String _longScheduleTitle = '긴 일정 $_cjkRun$_longToken';
const String _longScheduleDetails =
    '일정 상세 $_multiLineCopy\n세부 식별자 $_cjkRun$_longToken';
const String _longIncomingMessage =
    '**장문 수신 메시지** $_cjkRun$_longToken\n\n$_multiLineCopy';
const String _longOutgoingMessage =
    '장문 발신 메시지 $_cjkRun$_longToken\n\n$_multiLineCopy';
const int _gatewayApprovalId = 987654;

/// Floors proven on main for follow-up `fl360-f1-tap48`.
///
/// If a debtor reaches 48dp this test intentionally fails with the ratchet
/// message so the control is promoted to the strict set in the same PR.
const Map<String, double> _tapDebtFloors = <String, double>{
  'chat-attach-btn': 40,
  'chat-search-toggle': 40,
  'chat-voice-call-btn': 40,
  'chat-room-menu': 36,
  'BackButton': 44,
  'optimistic-retry-*': 20,
  'optimistic-discard-*': 20,
  'ceo-inbox-approve-*': 40,
  'ceo-inbox-reject-*': 40,
  'ceo-inbox-revise-*': 40,
  'ceo-inbox-tab-*': 44,
  'schedule-filter-sheet-btn': 42,
  'schedule-date-prev-btn': 30,
  'schedule-date-next-btn': 30,
  'schedule-date-today-btn': 30,
  'schedule-view-cards-btn': 34,
  'schedule-view-timeline-btn': 34,
  'board-mode-tasks-btn': 40, // updated from Gate 1 38 to measured 40
  'board-mode-schedule-btn': 40,
  'board-mode-jobs-btn': 40,
};

class _GatewayDemoClient extends DemoHubApiClient {
  _GatewayDemoClient({required super.korean})
    : super(
        replyDelay: const Duration(milliseconds: 10),
        includeChoiceApproval: true,
      );

  bool failNextSend = false;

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
    if (failNextSend) {
      failNextSend = false;
      throw StateError('gateway-forced-send-failure');
    }
    return super.sendMessage(
      fromId: fromId,
      toId: toId,
      toIds: toIds,
      text: text,
      roomId: roomId,
      replyToId: replyToId,
      createTask: createTask,
      attachments: attachments,
    );
  }

  @override
  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async {
    final base = await super.fetchInbox(limit: limit, viewerId: viewerId);
    final custom = CeoInboxDecideItem(
      key: 'decide:$_gatewayApprovalId',
      id: _gatewayApprovalId,
      title: '장문 결정 $_cjkRun$_longToken',
      summary: '$_multiLineCopy\n결정 식별자 $_cjkRun$_longToken',
      requesterId: 'scout',
      requesterAlias: 'Scout',
      targetHumanId: 'me',
      roomId: 'direct:scout',
      sourceRoomId: 'direct:scout',
      options: const ['A', 'B', 'C'],
      status: 'pending',
      sourceRoomLabel: 'Gateway Room',
      createdAt: DateTime.now().toUtc().toIso8601String(),
      ageMs: 60000,
    );
    final decide = <CeoInboxDecideItem>[custom, ...base.decide];
    return CeoInboxSnapshot(
      ok: base.ok,
      generatedAt: base.generatedAt,
      counts: CeoInboxCounts(
        decide: base.counts.decide + 1,
        unblock: base.counts.unblock,
        respond: base.counts.respond,
        activity: base.counts.activity,
        totalAction: base.counts.totalAction + 1,
      ),
      decide: List<CeoInboxDecideItem>.unmodifiable(decide),
      unblock: base.unblock,
      respond: base.respond,
      activity: base.activity,
      isFallback: base.isFallback,
    );
  }
}

class _GatewayFixture {
  const _GatewayFixture({
    required this.controller,
    required this.client,
    required this.taskId,
    required this.scheduleId,
    required this.incomingMessageId,
    required this.outgoingMessageId,
    required this.reactionMessageId,
  });

  final HubController controller;
  final _GatewayDemoClient client;
  final int taskId;
  final int scheduleId;
  final int incomingMessageId;
  final int outgoingMessageId;
  final int reactionMessageId;
}

class _FlutterErrorTrap {
  final List<FlutterErrorDetails> errors = <FlutterErrorDetails>[];
  FlutterExceptionHandler? _previous;

  void install() {
    _previous = FlutterError.onError;
    FlutterError.onError = errors.add;
  }

  void restore() {
    FlutterError.onError = _previous;
  }
}

Future<_GatewayFixture> _createFixture(AppLanguage language) async {
  final korean = language == AppLanguage.ko;
  SharedPreferences.setMockInitialValues(<String, Object>{
    'peers_bridge.language.v1': korean ? 'ko' : 'en',
    'peers_bridge.boardView': 'board',
  });
  final client = _GatewayDemoClient(korean: korean);

  final initialScoutPage = await client.fetchRoomMessages(
    'direct:scout',
    limit: 100,
  );
  final reactionMessage = initialScoutPage.messages.lastWhere(
    (message) => message.fromId == 'scout' && message.roomId == 'direct:scout',
  );

  final task = await client.createTask(
    title: _longTaskTitle,
    description: '- [ ] $_multiLineCopy\n- [x] 완료된 하위 항목 $_longToken',
    status: 'review',
    priority: 'high',
    assignees: const ['scout'],
    roomId: 'direct:scout',
  );
  await client.updateTask(task.id, latestUpdate: _longTaskLatest);

  final now = DateTime.now();
  final scheduledAt = DateTime(
    now.year,
    now.month,
    now.day,
    12,
  ).toUtc().toIso8601String();
  final schedule = await client.createBotSchedule(
    botId: 'scout',
    theme: 'gateway',
    title: _longScheduleTitle,
    why: '360x640 layout gateway regression coverage',
    scheduledAt: scheduledAt,
    durationMin: 60,
    details: _longScheduleDetails,
    roomId: 'direct:scout',
  );

  await client.sendMessage(
    fromId: 'scout',
    toId: 'me',
    roomId: 'direct:scout',
    text: _longIncomingMessage,
  );
  await client.sendMessage(
    fromId: 'me',
    toId: 'scout',
    roomId: 'direct:scout',
    text: _longOutgoingMessage,
  );
  final page = await client.fetchRoomMessages('direct:scout', limit: 100);
  final incoming = page.messages.lastWhere(
    (message) => message.text == _longIncomingMessage,
  );
  final outgoing = page.messages.lastWhere(
    (message) => message.text == _longOutgoingMessage,
  );

  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: language,
    clientFactory: (_) => client,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Gateway Demo Hub',
    url: 'http://localhost',
    token: 'demo',
  );

  final prefs = await SharedPreferences.getInstance();
  await prefs.setString(
    'peers_bridge.msgReactions.${controller.activeHub!.id}.direct:scout',
    jsonEncode(<String, List<String>>{
      '${reactionMessage.id}': <String>['✅', '👀', '🔥'],
    }),
  );

  return _GatewayFixture(
    controller: controller,
    client: client,
    taskId: task.id,
    scheduleId: schedule.id,
    incomingMessageId: incoming.id,
    outgoingMessageId: outgoing.id,
    reactionMessageId: reactionMessage.id,
  );
}

void _setViewport(WidgetTester tester) {
  tester.view.physicalSize = const Size(_kViewportWidth, _kViewportHeight);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
}

Future<void> _pumpGatewayApp(
  WidgetTester tester,
  HubController controller, {
  required ThemeMode themeMode,
  int? initialTabIndex,
}) {
  return tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      darkTheme: buildDarkTheme(),
      themeMode: themeMode,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(textScaler: const TextScaler.linear(1.3)),
        child: child!,
      ),
      home: HomeShell(controller: controller, initialTabIndex: initialTabIndex),
    ),
  );
}

Finder _keyPattern(String pattern, {String? description}) {
  final regex = RegExp(pattern);
  return find.byWidgetPredicate((widget) {
    final key = widget.key;
    return key is ValueKey<String> && regex.hasMatch(key.value);
  }, description: description ?? 'ValueKey matching $pattern');
}

void _expectClean(WidgetTester tester, _FlutterErrorTrap trap, String state) {
  expect(
    trap.errors,
    isEmpty,
    reason: 'FlutterError in $state: ${trap.errors.join('\n')}',
  );
  expect(
    tester.takeException(),
    isNull,
    reason: 'uncaught tester exception in $state',
  );
}

void _expectNavigationLanguageMarker(
  WidgetTester tester,
  AppLanguage language,
) {
  final marker = language == AppLanguage.ko ? '현황판' : 'Board';
  expect(
    find.descendant(
      of: find.byType(NavigationBar),
      matching: find.text(marker),
    ),
    findsOneWidget,
    reason: 'EN/KO language marker must reflect ${language.name}',
  );
}

Rect _rect(WidgetTester tester, Finder finder) {
  expect(finder, findsWidgets);
  return tester.getRect(finder.first);
}

double _minSide(WidgetTester tester, Finder finder) {
  final size = tester.getSize(finder.first);
  return math.min(size.width, size.height);
}

void _expectStrictTarget(WidgetTester tester, Finder finder, String label) {
  expect(finder, findsOneWidget, reason: '$label must exist exactly once');
  final minSide = _minSide(tester, finder);
  expect(
    minSide,
    greaterThanOrEqualTo(kMinInteractiveDimension),
    reason: '$label measured $minSide dp',
  );
}

void _expectDebtTarget(WidgetTester tester, Finder finder, String ledgerKey) {
  final floor = _tapDebtFloors[ledgerKey]!;
  expect(finder, findsOneWidget, reason: '$ledgerKey must exist exactly once');
  final minSide = _minSide(tester, finder);
  expect(
    minSide,
    greaterThanOrEqualTo(floor),
    reason:
        '$ledgerKey regressed below the fl360-f1-tap48 floor: $minSide < $floor',
  );
  if (minSide >= kMinInteractiveDimension) {
    fail('promote $ledgerKey to STRICT set and delete its ledger entry');
  }
}

void _expectInsideViewport(Rect rect, String label) {
  const epsilon = 0.1;
  expect(
    rect.left,
    greaterThanOrEqualTo(-epsilon),
    reason: '$label left=${rect.left}',
  );
  expect(
    rect.right,
    lessThanOrEqualTo(_kViewportWidth + epsilon),
    reason: '$label right=${rect.right}',
  );
}

Future<void> _assertPatternWidthsInsideViewport(
  WidgetTester tester,
  String pattern,
  double minWidth,
) async {
  final finder = _keyPattern(pattern);
  expect(finder, findsWidgets, reason: 'expected keyed widgets for $pattern');
  final keys = <String>{};
  for (final element in finder.evaluate()) {
    final key = element.widget.key;
    if (key is ValueKey<String>) keys.add(key.value);
  }
  for (final key in keys) {
    final exact = find.byKey(ValueKey<String>(key));
    final rect = _rect(tester, exact);
    expect(
      rect.width,
      greaterThanOrEqualTo(minWidth),
      reason: '$key width=${rect.width}',
    );
    _expectInsideViewport(rect, key);
  }
}

void _expectDisjoint(WidgetTester tester, List<(String, Finder)> controls) {
  final rects = <(String, Rect)>[
    for (final control in controls) (control.$1, _rect(tester, control.$2)),
  ];
  for (var i = 0; i < rects.length; i++) {
    for (var j = i + 1; j < rects.length; j++) {
      expect(
        rects[i].$2.overlaps(rects[j].$2),
        isFalse,
        reason:
            '${rects[i].$1} overlaps ${rects[j].$1}: ${rects[i].$2} vs ${rects[j].$2}',
      );
    }
  }
}

Future<void> _focusWithIme(WidgetTester tester, Finder field) async {
  expect(field, findsOneWidget);
  await tester.ensureVisible(field);
  await tester.pumpAndSettle();
  await tester.tap(field);
  await tester.pump();
  tester.view.viewInsets = const FakeViewPadding(bottom: _kImeInset);
  await tester.pumpAndSettle();
}

Future<void> _resetIme(WidgetTester tester) async {
  tester.view.viewInsets = FakeViewPadding.zero;
  await tester.pumpAndSettle();
}

Future<void> _scrollHostUntilVisible(
  WidgetTester tester,
  Finder target,
  Finder host, {
  double delta = 280,
  int maxScrolls = 80,
}) async {
  expect(host, findsOneWidget, reason: 'scroll host must exist for $target');
  final scrollable = find.descendant(
    of: host,
    matching: find.byType(Scrollable),
  );
  expect(
    scrollable,
    findsOneWidget,
    reason: 'Scrollable child missing in $host',
  );
  await tester.scrollUntilVisible(
    target,
    delta,
    scrollable: scrollable.first,
    maxScrolls: maxScrolls,
  );
  await tester.pumpAndSettle();
}

void _expectAboveIme(WidgetTester tester, Finder finder, String label) {
  final rect = _rect(tester, finder);
  expect(
    rect.bottom,
    lessThanOrEqualTo(_kImeTop + 0.1),
    reason: '$label bottom=${rect.bottom}, IME top=$_kImeTop',
  );
}

Future<void> _closeSheetByKey(WidgetTester tester, String key) async {
  Navigator.of(tester.element(find.byKey(ValueKey<String>(key)))).pop();
  await tester.pumpAndSettle();
}

Future<void> _tapInboxLane(WidgetTester tester, String lane) async {
  final tab = find.byKey(ValueKey<String>('ceo-inbox-tab-$lane'));
  final laneList = find
      .descendant(
        of: find.byKey(const Key('ceo-inbox-sheet')),
        matching: find.byWidgetPredicate(
          (widget) =>
              widget is Scrollable &&
              widget.axisDirection == AxisDirection.right,
          description: 'horizontal inbox lane Scrollable',
        ),
      )
      .first;
  await tester.scrollUntilVisible(
    tab,
    lane == 'decide' ? -90 : 90,
    scrollable: laneList,
  );
  await tester.pumpAndSettle();
  await tester.tap(tab);
  await tester.pumpAndSettle();
}

Future<void> _tearDownGateway(
  WidgetTester tester,
  HubController controller,
) async {
  await tester.pumpWidget(const SizedBox.shrink());
  controller.dispose();
}

Future<void> _runChatGateway(
  WidgetTester tester,
  AppLanguage language,
  ThemeMode themeMode,
) async {
  final fixture = await _createFixture(language);
  final controller = fixture.controller;
  final client = fixture.client;
  _setViewport(tester);
  final trap = _FlutterErrorTrap()..install();
  try {
    await _pumpGatewayApp(tester, controller, themeMode: themeMode);
    await tester.pumpAndSettle();
    _expectNavigationLanguageMarker(tester, language);
    _expectClean(tester, trap, 'chat launcher');

    final shellContext = tester.element(find.byType(HomeShell));
    Navigator.of(shellContext).push(
      MaterialPageRoute<void>(
        builder: (_) =>
            ChatRoomScreen(controller: controller, roomId: 'direct:scout'),
      ),
    );
    await tester.pumpAndSettle();
    _expectClean(tester, trap, 'chat room initial');

    final visibleBubble = _keyPattern('^msg-bubble-\\d+\$');
    expect(visibleBubble, findsWidgets);
    final chatScrollable = find.ancestor(
      of: visibleBubble.first,
      matching: find.byType(Scrollable),
    );
    final reactionWrap = find.byKey(
      ValueKey<String>('msg-reactions-wrap-${fixture.reactionMessageId}'),
    );
    await tester.scrollUntilVisible(
      reactionWrap,
      -240,
      scrollable: chatScrollable.first,
    );
    await tester.pumpAndSettle();
    expect(reactionWrap, findsOneWidget);
    expect(find.textContaining(_longToken), findsWidgets);
    await _assertPatternWidthsInsideViewport(tester, '^msg-bubble-\\d+\$', 150);
    _expectClean(tester, trap, 'chat long bubbles');

    _expectStrictTarget(
      tester,
      find.byKey(const ValueKey<String>('chat-send-btn')),
      'chat-send-btn',
    );
    _expectStrictTarget(
      tester,
      find.byKey(const ValueKey<String>('voice-mic-btn')),
      'voice-mic-btn',
    );
    _expectStrictTarget(
      tester,
      find.byKey(const Key('chat-slash-btn')),
      'chat-slash-btn',
    );
    _expectDebtTarget(
      tester,
      find.byKey(const Key('chat-attach-btn')),
      'chat-attach-btn',
    );
    _expectDebtTarget(
      tester,
      find.byKey(const Key('chat-search-toggle')),
      'chat-search-toggle',
    );
    _expectDebtTarget(
      tester,
      find.byKey(const Key('chat-voice-call-btn')),
      'chat-voice-call-btn',
    );
    // The 24x24 keyed SizedBox is only the icon child; the actual hit target is
    // its PopupMenuButton ancestor, hence this intentional ancestor measurement.
    _expectDebtTarget(
      tester,
      find.ancestor(
        of: find.byKey(const Key('chat-room-menu-btn')),
        matching: find.byWidgetPredicate(
          (widget) => widget is PopupMenuButton,
          description: 'chat room PopupMenuButton',
        ),
      ),
      'chat-room-menu',
    );
    _expectDebtTarget(tester, find.byType(BackButton), 'BackButton');
    _expectClean(tester, trap, 'chat touch targets');

    final composer = find.descendant(
      of: find.byType(ChatRoomScreen),
      matching: find.byType(TextField),
    );
    client.failNextSend = true;
    await tester.enterText(composer, 'gateway optimistic failure probe');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey<String>('chat-send-btn')));
    await tester.pumpAndSettle();
    final retry = _keyPattern('^optimistic-retry-.+\$');
    final discard = _keyPattern('^optimistic-discard-.+\$');
    expect(retry, findsOneWidget);
    expect(discard, findsOneWidget);
    _expectDebtTarget(tester, retry, 'optimistic-retry-*');
    _expectDebtTarget(tester, discard, 'optimistic-discard-*');
    _expectDisjoint(tester, <(String, Finder)>[
      ('optimistic-retry', retry),
      ('optimistic-discard', discard),
    ]);
    _expectClean(tester, trap, 'chat failed optimistic bubble');

    await _focusWithIme(tester, composer);
    _expectAboveIme(tester, composer, 'chat composer');
    _expectAboveIme(
      tester,
      find.byKey(const ValueKey<String>('chat-send-btn')),
      'chat-send-btn',
    );
    _expectClean(tester, trap, 'chat composer IME');
    await _resetIme(tester);
    _expectClean(tester, trap, 'chat IME reset');
  } finally {
    trap.restore();
  }
  await _tearDownGateway(tester, controller);
}

Future<void> _runBoardGateway(
  WidgetTester tester,
  AppLanguage language,
  ThemeMode themeMode,
) async {
  final fixture = await _createFixture(language);
  final controller = fixture.controller;
  _setViewport(tester);
  final trap = _FlutterErrorTrap()..install();
  try {
    await _pumpGatewayApp(
      tester,
      controller,
      themeMode: themeMode,
      initialTabIndex: 1,
    );
    await tester.pumpAndSettle();
    _expectNavigationLanguageMarker(tester, language);
    _expectClean(tester, trap, 'board initial');

    final taskId = fixture.taskId;
    final taskCard = find.byKey(ValueKey<String>('task-card-$taskId'));
    await _scrollHostUntilVisible(
      tester,
      taskCard,
      find.byKey(const ValueKey<String>('board-grouped-view')),
    );
    expect(
      find.byKey(ValueKey<String>('task-checklist-badge-$taskId')),
      findsOneWidget,
    );
    await _assertPatternWidthsInsideViewport(tester, '^task-card-\\d+\$', 260);
    _expectClean(tester, trap, 'board long task cards');
    await _scrollHostUntilVisible(
      tester,
      taskCard,
      find.byKey(const ValueKey<String>('board-grouped-view')),
    );

    final cycle = find.byKey(ValueKey<String>('task-cycle-status-btn-$taskId'));
    final followup = find.byKey(ValueKey<String>('task-followup-btn-$taskId'));
    final topic = find.byKey(ValueKey<String>('task-topic-chat-btn-$taskId'));
    final popup = find.descendant(
      of: taskCard,
      matching: find.byWidgetPredicate(
        (widget) => widget is PopupMenuButton,
        description: 'task card PopupMenuButton',
      ),
    );
    _expectStrictTarget(tester, cycle, 'task-cycle-status-btn-$taskId');
    _expectStrictTarget(tester, followup, 'task-followup-btn-$taskId');
    _expectStrictTarget(tester, topic, 'task-topic-chat-btn-$taskId');
    _expectStrictTarget(tester, popup, 'task-card PopupMenuButton');
    _expectDisjoint(tester, <(String, Finder)>[
      ('cycle', cycle),
      ('followup', followup),
      ('topic', topic),
      ('popup', popup),
    ]);
    // Default top chrome hides quick-add row and keeps only 2 icon buttons.
    expect(find.byKey(const Key('board-quick-add-field')), findsNothing);
    expect(find.byKey(const Key('board-quick-add-btn')), findsNothing);
    _expectStrictTarget(
      tester,
      find.byKey(const ValueKey<String>('board-multifacet-btn')),
      'board-multifacet-btn',
    );
    _expectStrictTarget(
      tester,
      find.byKey(const Key('board-overflow-menu')),
      'board-overflow-menu',
    );
    _expectDebtTarget(
      tester,
      find.byKey(const ValueKey<String>('board-mode-tasks-btn')),
      'board-mode-tasks-btn',
    );
    _expectDebtTarget(
      tester,
      find.byKey(const ValueKey<String>('board-mode-schedule-btn')),
      'board-mode-schedule-btn',
    );
    _expectClean(tester, trap, 'board touch targets');

    // Open Filter & Display sheet -> verify board-view-toggle >=48dp and cycle to timeline.
    await tester.tap(
      find.byKey(const ValueKey<String>('board-multifacet-btn')),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey<String>('board-multifacet-sheet')),
      findsOneWidget,
    );
    _expectStrictTarget(
      tester,
      find.byKey(const Key('board-view-toggle')),
      'board-view-toggle',
    );
    await tester.tap(find.byKey(const Key('board-view-toggle')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('board-view-toggle')));
    await tester.pumpAndSettle();
    _expectClean(tester, trap, 'board multi-facet sheet');
    await _closeSheetByKey(tester, 'board-multifacet-sheet');
    final ageChipFinder = find.byKey(ValueKey<String>('task-age-chip-$taskId'));
    if (ageChipFinder.evaluate().isEmpty) {
      final verticalScrollable = find.byWidgetPredicate(
        (w) => w is Scrollable && w.axisDirection == AxisDirection.down,
      );
      if (verticalScrollable.evaluate().isNotEmpty) {
        await tester.scrollUntilVisible(
          ageChipFinder,
          160,
          scrollable: verticalScrollable.first,
        );
        await tester.pumpAndSettle();
      }
    }
    expect(ageChipFinder, findsWidgets);
    _expectClean(tester, trap, 'board timeline age chip state');

    // Cycle back to board view via Filter & Display sheet.
    await tester.tap(
      find.byKey(const ValueKey<String>('board-multifacet-btn')),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('board-view-toggle')));
    await tester.pumpAndSettle();
    await _closeSheetByKey(tester, 'board-multifacet-sheet');
    _expectClean(tester, trap, 'board multi-facet closed');

    // Toggle quick-add via overflow menu -> verify >=48dp button + IME visibility.
    await tester.tap(find.byKey(const Key('board-overflow-menu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('board-toggle-quick-add-item')));
    await tester.pumpAndSettle();
    _expectStrictTarget(
      tester,
      find.byKey(const Key('board-quick-add-btn')),
      'board-quick-add-btn',
    );
    final quickAdd = find.byKey(const Key('board-quick-add-field'));
    await _focusWithIme(tester, quickAdd);
    _expectAboveIme(tester, quickAdd, 'board-quick-add-field');
    _expectClean(tester, trap, 'board quick-add IME');
    await _resetIme(tester);

    expect(find.byType(FloatingActionButton), findsNothing);
    final boardNewTask = find.byKey(
      const ValueKey<String>('board-new-task-btn'),
    );
    _expectStrictTarget(tester, boardNewTask, 'board-new-task-btn');
    await tester.tap(boardNewTask);
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('task-create-sheet')), findsOneWidget);
    final createTitle = find.byKey(const Key('task-create-title-field'));
    final createDesc = find.byKey(const Key('task-create-desc-field'));
    await _focusWithIme(tester, createTitle);
    _expectAboveIme(tester, createTitle, 'task-create title');
    _expectClean(tester, trap, 'task-create title IME');
    await tester.tap(createDesc);
    await tester.pumpAndSettle();
    _expectAboveIme(tester, createDesc, 'task-create desc');
    _expectClean(tester, trap, 'task-create desc IME');
    await _resetIme(tester);
    await _closeSheetByKey(tester, 'task-create-sheet');
    _expectClean(tester, trap, 'task-create closed');
  } finally {
    trap.restore();
  }
  await _tearDownGateway(tester, controller);
}

Future<void> _runScheduleGateway(
  WidgetTester tester,
  AppLanguage language,
  ThemeMode themeMode,
) async {
  final fixture = await _createFixture(language);
  final controller = fixture.controller;
  _setViewport(tester);
  final trap = _FlutterErrorTrap()..install();
  try {
    await _pumpGatewayApp(
      tester,
      controller,
      themeMode: themeMode,
      initialTabIndex: 1,
    );
    await tester.pumpAndSettle();
    _expectNavigationLanguageMarker(tester, language);
    await tester.tap(
      find.byKey(const ValueKey<String>('board-mode-schedule-btn')),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey<String>('bot-schedule-view')),
      findsOneWidget,
    );
    _expectClean(tester, trap, 'schedule initial cards');

    final viewRect = _rect(
      tester,
      find.byKey(const ValueKey<String>('bot-schedule-view')),
    );
    final listRect = _rect(
      tester,
      find.byKey(const ValueKey<String>('schedule-card-list')),
    );
    expect(
      listRect.top - viewRect.top,
      lessThanOrEqualTo(140),
      reason: 'schedule header consumed ${listRect.top - viewRect.top}dp',
    );
    expect(
      listRect.height,
      greaterThanOrEqualTo(256),
      reason: 'schedule card viewport height=${listRect.height}',
    );

    final customCard = find.byKey(
      ValueKey<String>('schedule-card-${fixture.scheduleId}'),
    );
    await _scrollHostUntilVisible(
      tester,
      customCard,
      find.byKey(const ValueKey<String>('schedule-card-list')),
    );
    expect(
      find.byKey(
        ValueKey<String>('schedule-card-chamfer-${fixture.scheduleId}'),
      ),
      findsOneWidget,
    );
    await _assertPatternWidthsInsideViewport(
      tester,
      '^schedule-card-\\d+\$',
      260,
    );
    _expectClean(tester, trap, 'schedule cards long content');

    _expectStrictTarget(
      tester,
      find.byKey(const ValueKey<String>('board-new-task-btn')),
      'board-new-task-btn',
    );
    expect(
      find.byKey(const ValueKey<String>('schedule-add-btn')),
      findsNothing,
    );
    expect(
      find.byKey(const ValueKey<String>('schedule-overflow-menu')),
      findsNothing,
    );
    // Initial today view hides duplicate schedule-date-today-btn.
    expect(
      find.byKey(const ValueKey<String>('schedule-date-today-btn')),
      findsNothing,
    );
    for (final entry in const <(String, String)>[
      ('schedule-filter-sheet-btn', 'schedule-filter-sheet-btn'),
      ('schedule-date-prev-btn', 'schedule-date-prev-btn'),
      ('schedule-date-next-btn', 'schedule-date-next-btn'),
      ('schedule-view-cards-btn', 'schedule-view-cards-btn'),
      ('schedule-view-timeline-btn', 'schedule-view-timeline-btn'),
    ]) {
      _expectDebtTarget(
        tester,
        find.byKey(ValueKey<String>(entry.$1)),
        entry.$2,
      );
    }
    // Navigating away from today reveals schedule-date-today-btn meeting its ratchet floor.
    await tester.tap(
      find.byKey(const ValueKey<String>('schedule-date-next-btn')),
    );
    await tester.pumpAndSettle();
    _expectDebtTarget(
      tester,
      find.byKey(const ValueKey<String>('schedule-date-today-btn')),
      'schedule-date-today-btn',
    );
    await tester.tap(
      find.byKey(const ValueKey<String>('schedule-date-today-btn')),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey<String>('schedule-date-today-btn')),
      findsNothing,
    );
    _expectClean(tester, trap, 'schedule touch targets');

    await tester.tap(
      find.byKey(const ValueKey<String>('schedule-view-timeline-btn')),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey<String>('schedule-timeline-view')),
      findsOneWidget,
    );
    final timelineCards = _keyPattern('^schedule-timeline-card-\\d+\$');
    expect(timelineCards, findsWidgets);
    for (final element in timelineCards.evaluate()) {
      final key = element.widget.key;
      if (key is! ValueKey<String>) continue;
      final rect = tester.getRect(find.byKey(key).first);
      final viewport = const Rect.fromLTWH(
        0,
        0,
        _kViewportWidth,
        _kViewportHeight,
      );
      if (rect.overlaps(viewport)) {
        expect(rect.width, greaterThan(0), reason: '${key.value} width');
        expect(rect.height, greaterThan(0), reason: '${key.value} height');
      }
    }
    _expectClean(tester, trap, 'schedule timeline');

    await tester.tap(
      find.byKey(const ValueKey<String>('schedule-filter-sheet-btn')),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey<String>('schedule-filter-sheet')),
      findsOneWidget,
    );
    final search = find.byKey(const ValueKey<String>('schedule-search-field'));
    await _focusWithIme(tester, search);
    _expectAboveIme(tester, search, 'schedule-search-field');
    _expectClean(tester, trap, 'schedule filter search IME');
    await _resetIme(tester);
    await _closeSheetByKey(tester, 'schedule-filter-sheet');
    _expectClean(tester, trap, 'schedule filter closed');

    await tester.tap(find.byKey(const ValueKey<String>('board-new-task-btn')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey<String>('schedule-form-sheet')),
      findsOneWidget,
    );
    for (final key in const <String>[
      'schedule-form-save-btn',
      'schedule-form-date-btn',
      'schedule-form-time-btn',
      'schedule-preset-plus-30m',
    ]) {
      _expectStrictTarget(tester, find.byKey(ValueKey<String>(key)), key);
    }
    final title = find.byKey(
      const ValueKey<String>('schedule-form-title-field'),
    );
    final details = find.byKey(
      const ValueKey<String>('schedule-form-details-field'),
    );
    await _focusWithIme(tester, title);
    _expectClean(
      tester,
      trap,
      'schedule form title IME (fl360-f2-schedule-form-ime)',
    );
    await _resetIme(tester);
    await _focusWithIme(tester, details);
    _expectClean(
      tester,
      trap,
      'schedule form details IME (fl360-f2-schedule-form-ime)',
    );
    await tester.ensureVisible(
      find.byKey(const ValueKey<String>('schedule-form-save-btn')),
    );
    await tester.pumpAndSettle();
    _expectClean(tester, trap, 'schedule form save reachable');
    await _resetIme(tester);
    await _closeSheetByKey(tester, 'schedule-form-sheet');
    _expectClean(tester, trap, 'schedule form closed');
  } finally {
    trap.restore();
  }
  await _tearDownGateway(tester, controller);
}

Future<void> _runInboxGateway(
  WidgetTester tester,
  AppLanguage language,
  ThemeMode themeMode,
) async {
  final fixture = await _createFixture(language);
  final controller = fixture.controller;
  _setViewport(tester);
  final trap = _FlutterErrorTrap()..install();
  try {
    await _pumpGatewayApp(tester, controller, themeMode: themeMode);
    await tester.pumpAndSettle();
    _expectNavigationLanguageMarker(tester, language);
    // The AppBar inbox shortcut was retired; the CEO inbox opens through the
    // shared public helper exactly like the remaining entry points do. Its
    // future resolves on sheet close, so kick it off un-awaited.
    final shellFinder = find.byType(HomeShell);
    async.unawaited(
      openHomeCeoInboxSheet(
        tester.element(shellFinder),
        tester.widget<HomeShell>(shellFinder).controller,
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
    expect(find.byKey(const Key('home-global-search-btn')), findsOneWidget);
    expect(find.byKey(const Key('ceo-inbox-sheet')), findsOneWidget);
    expect(
      find.text(
        language == AppLanguage.ko ? '인박스' : 'Inbox',
      ),
      findsOneWidget,
    );
    _expectClean(tester, trap, 'inbox initial');

    final card = find.byKey(
      const ValueKey<String>('ceo-inbox-decide-item-$_gatewayApprovalId'),
    );
    expect(card, findsOneWidget);
    final cardWidth = tester.getSize(card).width;
    expect(
      cardWidth - 28,
      greaterThanOrEqualTo(260),
      reason: 'inbox decide body width=${cardWidth - 28}',
    );
    _expectInsideViewport(_rect(tester, card), 'ceo inbox custom decide card');

    _expectStrictTarget(
      tester,
      find.byKey(const Key('ceo-inbox-close-btn')),
      'ceo-inbox-close-btn',
    );
    final controls = <(String, Finder)>[];
    for (final opt in const <String>['A', 'B', 'C']) {
      final finder = find.byKey(
        ValueKey<String>('ceo-inbox-option-$_gatewayApprovalId-$opt'),
      );
      _expectStrictTarget(tester, finder, 'ceo-inbox-option-$opt');
      controls.add(('option-$opt', finder));
    }
    // Plain single-select option cards approve through their inline option
    // buttons; the option-less blind approve button must stay hidden.
    expect(
      find.byKey(
        const ValueKey<String>('ceo-inbox-approve-$_gatewayApprovalId'),
      ),
      findsNothing,
    );
    for (final entry in const <(String, String, String)>[
      ('reject', 'ceo-inbox-reject-*', 'ceo-inbox-reject'),
      ('revise', 'ceo-inbox-revise-*', 'ceo-inbox-revise'),
    ]) {
      final finder = find.byKey(
        ValueKey<String>('${entry.$3}-$_gatewayApprovalId'),
      );
      _expectDebtTarget(tester, finder, entry.$2);
      controls.add((entry.$1, finder));
    }
    for (final control in controls) {
      _expectInsideViewport(
        _rect(tester, control.$2),
        'inbox control ${control.$1}',
      );
    }
    _expectDisjoint(tester, controls);
    _expectClean(tester, trap, 'inbox decide controls');

    for (final lane in const <String>[
      'decide',
      'unblock',
      'respond',
      'activity',
    ]) {
      final tab = find.byKey(ValueKey<String>('ceo-inbox-tab-$lane'));
      _expectDebtTarget(tester, tab, 'ceo-inbox-tab-*');
      await _tapInboxLane(tester, lane);
      _expectClean(tester, trap, 'inbox lane $lane');
    }
    await _tapInboxLane(tester, 'decide');
    _expectClean(tester, trap, 'inbox returned to decide');

    final revise = find.byKey(
      const ValueKey<String>('ceo-inbox-revise-$_gatewayApprovalId'),
    );
    await tester.ensureVisible(revise);
    await tester.pumpAndSettle();
    await tester.tap(revise);
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('ceo-inbox-revise-note')), findsOneWidget);
    _expectStrictTarget(
      tester,
      find.byKey(const Key('ceo-inbox-revise-submit')),
      'ceo-inbox-revise-submit',
    );
    final note = find.byKey(const Key('ceo-inbox-revise-note'));
    await tester.tap(note);
    await tester.pump();
    tester.view.viewInsets = const FakeViewPadding(bottom: _kImeInset);
    await tester.pumpAndSettle();
    _expectAboveIme(tester, note, 'ceo-inbox-revise-note');
    _expectClean(tester, trap, 'inbox revise IME');
    await _resetIme(tester);
    await tester.tap(find.text(language == AppLanguage.ko ? '취소' : 'Cancel'));
    await tester.pumpAndSettle();
    _expectClean(tester, trap, 'inbox revise closed');
  } finally {
    trap.restore();
  }
  await _tearDownGateway(tester, controller);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const surfaces =
      <String, Future<void> Function(WidgetTester, AppLanguage, ThemeMode)>{
        'chat': _runChatGateway,
        'board': _runBoardGateway,
        'schedule': _runScheduleGateway,
        'ceo-inbox': _runInboxGateway,
      };

  for (final surface in surfaces.entries) {
    for (final language in AppLanguage.values.where(
      (lang) => lang == AppLanguage.ko || lang == AppLanguage.en,
    )) {
      for (final themeMode in const <ThemeMode>[
        ThemeMode.light,
        ThemeMode.dark,
      ]) {
        testWidgets(
          '${surface.key} 360x640@1.3x ${language.name} ${themeMode.name}',
          (tester) => surface.value(tester, language, themeMode),
        );
      }
    }
  }

  testWidgets('negative control catches deliberate RenderFlex overflow', (
    tester,
  ) async {
    final controller = HubController(enableNotifications: false);
    _setViewport(tester);
    final trap = _FlutterErrorTrap()..install();
    try {
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(
            body: Row(
              children: <Widget>[
                SizedBox(width: 320, height: 40),
                SizedBox(width: 80, height: 40),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
      expect(
        trap.errors.any(
          (details) =>
              details.exceptionAsString().contains('A RenderFlex overflowed'),
        ),
        isTrue,
        reason: 'the gateway error trap must capture RenderFlex overflow',
      );
    } finally {
      trap.restore();
    }
    await _tearDownGateway(tester, controller);
  });
}
