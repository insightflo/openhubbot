import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/board_tab.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/job_card.dart';

/// Set in CI: each scene is saved there as a PNG for a person to look at.
final String _shotsDir = Platform.environment['JOB_CARD_SHOTS_DIR'] ?? '';

const String _request = '지난주 배포에서 느려진 원인을 찾아서 정리해 줘';
const _shotKey = ValueKey('shot');

Map<String, dynamic> _cardJson({
  int id = 7,
  String status = 'running',
  int requestMessageId = 0,
  int currentStep = 2,
  Object? direction,
  Object? live,
  List<String> notes = const <String>[],
  String blockedReason = '',
  String resultSummary = '',
  String error = '',
}) {
  const titles = <String>[
    '배포 기록 모으기',
    '느려진 시점 찾기',
    '원인 좁히기',
    '고칠 방법 정리하기',
  ];
  const details = <String>['', '화요일 오후 3시부터', '새 검색 기능의 조회를 살펴보고 있어요', ''];
  final finished = status == 'completed';
  return <String, dynamic>{
    'id': id,
    'kind': 'detached_turn',
    'status': status,
    'title': '배포 뒤 느려진 원인 찾기',
    'request': _request,
    'request_message_id': requestMessageId,
    'room_id': 'direct:hubbot',
    'created_at': '2026-12-25T09:00:00Z',
    'started_at': '2026-12-25T09:00:02Z',
    'finished_at': status == 'running' ? null : '2026-12-25T09:12:02Z',
    'steps': <Map<String, dynamic>>[
      for (var index = 0; index < titles.length; index++)
        <String, dynamic>{
          'title': titles[index],
          'status': finished || index < currentStep
              ? 'completed'
              : (index == currentStep ? 'in_progress' : 'pending'),
          'detail': details[index],
        },
    ],
    'blocked_reason': blockedReason,
    'steering_notes': notes,
    'direction': direction,
    'live': live,
    'result_summary': resultSummary,
    'error': error,
  };
}

const Map<String, dynamic> _offRequest = <String, dynamic>{
  'state': 'off_request',
  'note': '원인 대신 검색 화면을 새로 꾸미고 있어요.',
  'at': '2026-12-25T09:04:00Z',
};

class _JobsClient extends DemoHubApiClient {
  _JobsClient() : super(korean: true, replyDelay: Duration.zero);

  /// `null` answers like a hub that does not know `view=card`.
  List<Map<String, dynamic>>? cards = <Map<String, dynamic>>[];
  int cardFetches = 0;
  final List<({int id, String message, bool accept})> sent = [];
  final List<int> stopped = <int>[];
  int failWith = 0;
  int failLoadsWith = 0;

  @override
  Future<HubBotJobsResult> fetchHubBotJobs({
    String? status,
    int limit = 50,
    bool cards = false,
  }) async {
    if (!cards) return super.fetchHubBotJobs(status: status, limit: limit);
    cardFetches++;
    if (failLoadsWith != 0) {
      throw HubApiException('nope', statusCode: failLoadsWith);
    }
    return HubBotJobsResult.fromJson(<String, dynamic>{
      'ok': true,
      if (this.cards != null) 'cards': this.cards,
      if (this.cards == null) 'jobs': const <Object>[],
    });
  }

  void _failIfAsked() {
    if (failWith != 0) throw HubApiException('nope', statusCode: failWith);
  }

  @override
  Future<HubBotJob> messageHubBotJob(
    int jobId,
    String message, {
    bool acceptDirection = false,
  }) async {
    _failIfAsked();
    sent.add((id: jobId, message: message, accept: acceptDirection));
    return HubBotJob(id: jobId, status: 'running');
  }

  @override
  Future<HubBotJob> cancelHubBotJob(int jobId, {String? reason}) async {
    _failIfAsked();
    stopped.add(jobId);
    return HubBotJob(id: jobId, status: 'cancelled');
  }
}

Future<HubController> _connect(_JobsClient client) async {
  SharedPreferences.setMockInitialValues(<String, Object>{
    'peers_bridge.language.v1': 'ko',
  });
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    clientFactory: (_) => client,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Jobs',
    url: 'http://localhost',
    token: 'demo',
  );
  return controller;
}

Future<void> _pump(
  WidgetTester tester,
  Widget screen, {
  bool dark = false,
  Size size = const Size(390, 844),
  double textScale = 1,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    RepaintBoundary(
      key: _shotKey,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: dark ? ThemeMode.dark : ThemeMode.light,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: screen,
      ),
    ),
  );
  await tester.pumpAndSettle();
}

/// Opens HubBot's chat with the request in it; returns the request's id.
Future<(HubController, int)> _openChat(
  WidgetTester tester,
  _JobsClient client, {
  required List<Map<String, dynamic>>? Function(int requestId) cards,
  bool dark = false,
  Size size = const Size(390, 844),
  double textScale = 1,
}) async {
  await client.triggerHubBotWelcome();
  await client.sendMessage(
    fromId: 'me',
    toId: 'hubbot',
    roomId: 'direct:hubbot',
    text: _request,
  );
  await tester.pump(const Duration(seconds: 1));
  final page = await client.fetchRoomMessages('direct:hubbot', limit: 50);
  final requestId = page.messages.firstWhere((m) => m.text == _request).id;
  client.cards = cards(requestId);
  final controller = await _connect(client);
  addTearDown(controller.dispose);
  await _pump(
    tester,
    ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
    dark: dark,
    size: size,
    textScale: textScale,
  );
  return (controller, requestId);
}

Future<void> _shot(WidgetTester tester, String name) async {
  if (_shotsDir.isEmpty) return;
  await tester.pumpAndSettle();
  final boundary = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(_shotKey),
  );
  await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    final file = File('$_shotsDir/$name.png');
    await file.create(recursive: true);
    await file.writeAsBytes(bytes!.buffer.asUint8List());
    image.dispose();
  });
}

Future<void> _openSheet(WidgetTester tester) async {
  await tester.ensureVisible(find.byKey(const ValueKey('job-card-7')));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const ValueKey('job-card-7')));
  await tester.pumpAndSettle();
  expect(find.byKey(const ValueKey('job-sheet-7')), findsOneWidget);
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    if (_shotsDir.isEmpty) return;
    final manifest = await rootBundle.loadStructuredData<List<dynamic>>(
      'FontManifest.json',
      (text) async => jsonDecode(text) as List<dynamic>,
    );
    for (final entry in manifest.cast<Map<String, dynamic>>()) {
      final loader = FontLoader(entry['family'] as String);
      for (final font in (entry['fonts'] as List).cast<Map<String, dynamic>>()) {
        loader.addFont(rootBundle.load(font['asset'] as String));
      }
      await loader.load();
    }
  });

  group('HubBotJobCard', () {
    test('reads every field of view=card', () {
      final card = HubBotJobCard.tryParse(
        _cardJson(
          requestMessageId: 42,
          direction: _offRequest,
          live: <String, dynamic>{
            'activity': 'bot',
            'waiting_on': <String, dynamic>{'name': '리드', 'seconds': 130},
          },
          notes: const ['검색 화면은 놔둬 줘'],
        ),
      )!;
      expect(card.requestMessageId, 42);
      expect(card.isActive, isTrue);
      expect(card.currentStep, 2);
      expect(card.steps[1].detail, '화요일 오후 3시부터');
      expect(card.isOffRequest, isTrue);
      expect(card.notes, ['검색 화면은 놔둬 줘']);
      const s = AppStrings.ko();
      expect(card.stepCountText(s), '4단계 중 3단계');
      expect(card.nowText(s), '리드의 답을 2분째 기다려요');
    });

    test('drops rows without an id and tolerates missing parts', () {
      expect(HubBotJobCard.tryParse(<String, dynamic>{'title': 'x'}), isNull);
      final card = HubBotJobCard.tryParse(<String, dynamic>{
        'id': 3,
        'status': 'running',
      })!;
      const s = AppStrings.ko();
      expect(card.titleText(s), '작업 #3');
      expect(card.stepCountText(s), '');
      expect(card.directionText(s), '');
      expect(card.nowText(s), '작업하고 있어요');
    });

    test('an older hub without cards reads as null, not as empty', () {
      expect(
        HubBotJobsResult.fromJson(<String, dynamic>{'jobs': []}).cards,
        isNull,
      );
      expect(
        HubBotJobsResult.fromJson(<String, dynamic>{'cards': []}).cards,
        isEmpty,
      );
    });

    test('waiting status stays active with step progress, never done (Issue #466)', () {
      final card = HubBotJobCard.tryParse(<String, dynamic>{
        'id': 466,
        'kind': 'detached_turn',
        'status': 'waiting',
        'title': '5단계 목표 진행',
        'request': '5단계 작업을 끝까지 챙겨 줘',
        'room_id': 'direct:hubbot',
        'created_at': '2026-12-30T10:00:00Z',
        'started_at': '2026-12-30T10:00:02Z',
        'finished_at': null,
        'progress_detail': '2단계 대기 (bot-a): 초안 확인',
        'steps': const <Map<String, dynamic>>[
          {'title': '1단계 수집', 'status': 'completed', 'detail': '완료'},
          {'title': '2단계 초안', 'status': 'in_progress', 'detail': ''},
          {'title': '3단계 검토', 'status': 'pending', 'detail': ''},
          {'title': '4단계 수정', 'status': 'pending', 'detail': ''},
          {'title': '5단계 배포', 'status': 'pending', 'detail': ''},
        ],
      })!;
      const ko = AppStrings.ko();
      const en = AppStrings.en();
      expect(card.isWaiting, isTrue);
      expect(card.isActive, isTrue);
      expect(card.isCompleted, isFalse);
      expect(card.finishedAt, 0);
      expect(card.currentStep, 1);
      expect(card.statusText(ko), '진행 대기');
      expect(card.statusText(en), 'Waiting');
      expect(card.stepCountText(ko), '5단계 중 2단계');
      expect(card.stepCountText(en), 'Step 2 of 5');
      expect(card.nowText(ko), '2단계 대기 (bot-a): 초안 확인');
      expect(card.summaryText(ko), isNot(contains('끝났어요')));
    });
  });

  group('waiting job card rendering (Issue #466)', () {
    testWidgets('renders waiting card expanded as 진행 대기, never 끝났어요', (
      tester,
    ) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        cards: (id) => [
          <String, dynamic>{
            'id': 466,
            'kind': 'detached_turn',
            'status': 'waiting',
            'title': '5단계 목표 진행',
            'request': _request,
            'request_message_id': id,
            'room_id': 'direct:hubbot',
            'created_at': '2026-12-30T10:00:00Z',
            'started_at': '2026-12-30T10:00:02Z',
            'finished_at': null,
            'progress_detail': '2단계 대기: 다음 작업',
            'steps': const <Map<String, dynamic>>[
              {'title': '1단계', 'status': 'completed', 'detail': '완료'},
              {'title': '2단계', 'status': 'pending', 'detail': ''},
              {'title': '3단계', 'status': 'pending', 'detail': ''},
              {'title': '4단계', 'status': 'pending', 'detail': ''},
              {'title': '5단계', 'status': 'pending', 'detail': ''},
            ],
          },
        ],
      );
      expect(find.byKey(const ValueKey('job-card-466')), findsOneWidget);
      expect(find.text('진행 대기'), findsOneWidget);
      expect(find.text('5단계 중 2단계'), findsOneWidget);
      expect(find.text('2단계 대기: 다음 작업'), findsOneWidget);
      expect(find.textContaining('끝났어요'), findsNothing);
    });
  });

  group('chat', () {
    testWidgets('shows the card under the request and folds it when done', (
      tester,
    ) async {
      final client = _JobsClient();
      final (_, requestId) = await _openChat(
        tester,
        client,
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      final tile = find.byKey(const ValueKey('job-card-7'));
      expect(tile, findsOneWidget);
      expect(find.text('4단계 중 3단계'), findsOneWidget);
      expect(find.text('새 검색 기능의 조회를 살펴보고 있어요'), findsOneWidget);
      expect(
        tester.getTopLeft(tile).dy,
        greaterThan(tester.getBottomLeft(find.text(_request).first).dy),
      );
      final activeHeight = tester.getSize(tile).height;
      await _shot(tester, 'app-1-chat-running');

      client.cards = [
        _cardJson(
          status: 'completed',
          requestMessageId: requestId,
          resultSummary: '새 검색 기능이 원인이에요.',
        ),
      ];
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();
      expect(find.text('끝났어요 · 4단계 · 12분 걸림'), findsOneWidget);
      expect(tester.getSize(tile).height, lessThan(activeHeight / 2));
      await _shot(tester, 'app-2-chat-finished');
    });

    testWidgets('asks again only while work is running', (tester) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      final before = client.cardFetches;
      await tester.pump(const Duration(seconds: 5));
      await tester.pump();
      expect(client.cardFetches, before + 1);

      // The app leaves the screen: no polling until it is back.
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      await tester.pump(const Duration(seconds: 30));
      expect(client.cardFetches, before + 1);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(client.cardFetches, before + 2);
    });

    testWidgets('waits longer after each failure, and stops when refused', (
      tester,
    ) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      client.failLoadsWith = 503;
      final before = client.cardFetches;
      await tester.pump(const Duration(seconds: 5));
      await tester.pump(const Duration(seconds: 5));
      await tester.pump(const Duration(seconds: 9));
      expect(client.cardFetches, before + 2);
      await tester.pump(const Duration(seconds: 1));
      expect(client.cardFetches, before + 3);
      expect(find.byKey(const ValueKey('job-card-7')), findsOneWidget);

      client.failLoadsWith = 401;
      await tester.pump(const Duration(seconds: 20));
      expect(client.cardFetches, before + 4);
      await tester.pump(const Duration(minutes: 5));
      expect(client.cardFetches, before + 4);
    });

    testWidgets('does not ask while another screen covers the chat', (
      tester,
    ) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      final navigator = tester.state<NavigatorState>(find.byType(Navigator));
      navigator.push(
        MaterialPageRoute<void>(builder: (_) => const Scaffold()),
      );
      await tester.pumpAndSettle();
      final before = client.cardFetches;
      await tester.pump(const Duration(seconds: 30));
      expect(client.cardFetches, before);
      navigator.pop();
      await tester.pumpAndSettle();
      expect(client.cardFetches, before + 1);
    });

    testWidgets('a poll without news leaves the scroll position alone', (
      tester,
    ) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        size: const Size(390, 520),
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      final position = tester
          .state<ScrollableState>(
            find
                .ancestor(
                  of: find.byKey(const ValueKey('job-card-7')),
                  matching: find.byType(Scrollable),
                )
                .first,
          )
          .position;
      expect(position.maxScrollExtent, greaterThan(40));
      position.jumpTo(position.maxScrollExtent - 40);
      // The date line that appears while scrolling shifts the list once.
      await tester.pumpAndSettle();
      final reading = position.pixels;
      expect(position.extentAfter, closeTo(40, 1));
      final asked = client.cardFetches;
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();
      expect(client.cardFetches, asked + 1);
      expect(position.pixels, reading);
    });

    testWidgets('an older hub gets one question and no card', (tester) async {
      final client = _JobsClient();
      await _openChat(tester, client, cards: (_) => null);
      expect(find.byType(JobCardTile), findsNothing);
      final asked = client.cardFetches;
      await tester.pump(const Duration(minutes: 1));
      expect(client.cardFetches, asked);
    });

    testWidgets('a detour can be accepted', (tester) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        dark: true,
        cards: (id) => [
          _cardJson(
            requestMessageId: id,
            direction: _offRequest,
            notes: const ['검색 화면은 놔둬 줘'],
          ),
        ],
      );
      expect(
        find.text('부탁에서 벗어난 것 같아요: 원인 대신 검색 화면을 새로 꾸미고 있어요.'),
        findsOneWidget,
      );
      await _shot(tester, 'app-3-chat-detour-dark');
      await _openSheet(tester);
      expect(find.text(_request), findsWidgets);
      expect(find.text('검색 화면은 놔둬 줘'), findsOneWidget);
      await _shot(tester, 'app-4-sheet-detour-dark');

      final accept = find.byKey(const ValueKey('job-accept-direction-btn'));
      await tester.ensureVisible(accept);
      await tester.pumpAndSettle();
      await tester.tap(accept);
      await tester.pumpAndSettle();
      expect(client.sent.single.id, 7);
      expect(client.sent.single.accept, isTrue);
      expect(client.sent.single.message, contains('검색 화면을 새로'));
    });

    testWidgets('an instruction keeps its text until it is delivered', (
      tester,
    ) async {
      final client = _JobsClient()..failWith = 409;
      await _openChat(
        tester,
        client,
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      await _openSheet(tester);
      final input = find.byKey(const ValueKey('job-instruction-input'));
      final send = find.byKey(const ValueKey('job-instruction-send-btn'));
      await tester.enterText(input, '표로 정리해 줘');
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(find.text('작업이 이미 마무리 중이라 더 받을 수 없어요.'), findsOneWidget);
      expect(find.text('표로 정리해 줘'), findsOneWidget);

      client.failWith = 0;
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(client.sent.single.message, '표로 정리해 줘');
      expect(client.sent.single.accept, isFalse);
      expect(find.byKey(const ValueKey('job-action-error')), findsNothing);
      expect(tester.widget<TextField>(input).controller!.text, isEmpty);
      await _shot(tester, 'app-5-sheet-running');
    });

    testWidgets('stopping asks first', (tester) async {
      final client = _JobsClient();
      await _openChat(
        tester,
        client,
        cards: (id) => [_cardJson(requestMessageId: id)],
      );
      await _openSheet(tester);
      await tester.tap(find.byKey(const ValueKey('job-stop-btn')));
      await tester.pumpAndSettle();
      expect(client.stopped, isEmpty);
      await tester.tap(find.text('계속하기'));
      await tester.pumpAndSettle();
      expect(client.stopped, isEmpty);

      await tester.tap(find.byKey(const ValueKey('job-stop-btn')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('job-stop-confirm-btn')));
      await tester.pumpAndSettle();
      expect(client.stopped, [7]);
    });

    for (final dark in [false, true]) {
      testWidgets('fits a small phone with large text (dark: $dark)', (
        tester,
      ) async {
        final client = _JobsClient();
        await _openChat(
          tester,
          client,
          dark: dark,
          size: const Size(360, 640),
          textScale: 1.3,
          cards: (id) => [
            _cardJson(
              requestMessageId: id,
              direction: _offRequest,
              blockedReason: '운영 기록을 볼 권한이 없어서 기다리고 있어요',
              notes: const ['검색 화면은 놔둬 줘'],
            ),
            _cardJson(
              id: 8,
              requestMessageId: id,
              status: 'failed',
              error: '연결이 끊겼어요',
            ),
          ],
        );
        expect(tester.takeException(), isNull);
        await _openSheet(tester);
        tester.view.viewInsets = const FakeViewPadding(bottom: 280);
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      });
    }
  });

  testWidgets('the board offers another try when the first load fails', (
    tester,
  ) async {
    final client = _JobsClient()..failLoadsWith = 403;
    final controller = await _connect(client);
    addTearDown(controller.dispose);
    await _pump(tester, Scaffold(body: BoardTab(controller: controller)));
    await tester.tap(find.byKey(const ValueKey('board-mode-jobs-btn')));
    await tester.pumpAndSettle();
    expect(find.text('작업 목록을 불러오지 못했어요.'), findsOneWidget);
    client
      ..failLoadsWith = 0
      ..cards = [_cardJson()];
    await tester.tap(find.byKey(const ValueKey('board-jobs-retry-btn')));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('board-job-7')), findsOneWidget);
  });

  testWidgets('the board lists running work first', (tester) async {
    final client = _JobsClient()
      ..cards = [
        _cardJson(id: 9, status: 'completed', resultSummary: '끝'),
        _cardJson(id: 7, direction: _offRequest),
      ];
    final controller = await _connect(client);
    addTearDown(controller.dispose);
    await _pump(tester, Scaffold(body: BoardTab(controller: controller)));
    await tester.tap(find.byKey(const ValueKey('board-mode-jobs-btn')));
    await tester.pumpAndSettle();
    expect(find.text('지금 하는 일'), findsOneWidget);
    expect(find.text('끝난 일'), findsOneWidget);
    expect(
      tester.getTopLeft(find.byKey(const ValueKey('board-job-7'))).dy,
      lessThan(tester.getTopLeft(find.byKey(const ValueKey('board-job-9'))).dy),
    );
    await _shot(tester, 'app-6-board-jobs');
    await tester.tap(find.byKey(const ValueKey('board-job-9')));
    await tester.pumpAndSettle();
    expect(find.text('결과'), findsOneWidget);
    await _shot(tester, 'app-7-sheet-finished');
  });
}
