import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Where CI keeps the pictures of the working sign; empty means none.
final String _shotsDir = Platform.environment['JOB_CARD_SHOTS_DIR'] ?? '';
const _shotKey = ValueKey('shot');
const _jobLine = '1월 블로그 글감 고르기 · 작업 중…';

DateTime _ago(Duration age) => DateTime.now().toUtc().subtract(age);

/// A hub with HubBot, one other bot and a group; tests edit what it reports.
class _Hub {
  bool botWorking = true;
  Duration botSince = const Duration(minutes: 9);
  Duration? botAnswered;
  List<String>? hubBotRooms = ['direct:hubbot'];
  bool refuse = false;
  final List<StreamController<List<int>>> _streams = [];
  final List<String> interrupted = [];

  Map<String, dynamic> _message(int id, String from, String to, Duration age) =>
      <String, dynamic>{
        'id': id,
        'from_id': from,
        'to_id': to,
        'from_alias': from == 'me1' ? '대표' : '리서치봇',
        'room_id': 'direct:b1',
        'text': from == 'me1' ? '경쟁사 가격 정리해 줘' : '표를 만드는 중이에요',
        'sent_at': _ago(age).toIso8601String(),
        'delivered': true,
      };

  List<Map<String, dynamic>> get _messages => [
    _message(1, 'me1', 'b1', botSince),
    if (botAnswered != null) _message(2, 'b1', 'me1', botAnswered!),
  ];

  Map<String, dynamic> get _snapshot => <String, dynamic>{
    'peers': [
      {'id': 'me1', 'alias': '대표', 'role': 'human', 'status': 'online'},
      {
        'id': 'b1',
        'alias': '리서치봇',
        'role': 'codex',
        'kind': 'openbot',
        'status': 'online',
        'activity': botWorking ? 'working' : 'idle',
        'activity_detail': botWorking ? '가격표를 읽고 있어요' : '',
        'activity_updated_at': _ago(botSince).toIso8601String(),
      },
    ],
    'rooms': [
      {
        'id': 'grp:blog',
        'name': '블로그팀',
        'members': ['b1'],
      },
    ],
    'recent_messages': _messages,
    'tasks': const <Object>[],
    'task_counts': const <String, Object>{},
    'hubbot': {
      'id': 'hubbot',
      'name': 'hubbot',
      'display_name': '허브봇',
      'kind': 'hubbot',
      'status': 'online',
      'online': true,
      'room_id': 'direct:hubbot',
      'activity': hubBotRooms == null ? 'idle' : 'working',
      'activity_detail': hubBotRooms == null ? '' : _jobLine,
      'activity_updated_at': _ago(
        const Duration(minutes: 7),
      ).millisecondsSinceEpoch,
      'working_rooms': ?hubBotRooms,
      'summary': '내 봇·업무·설정을 안내하는 기본 내장 AI',
      'mode': 'autonomous',
      'configured': true,
      'avatar_id': 'spark',
      'avatar_color': 'teal',
    },
  };

  HubApiClient client(HubProfile profile) => HubApiClient(
    baseUrl: profile.url,
    token: profile.token,
    httpClient: MockClient.streaming((request, body) async {
      await body.bytesToString();
      final path = request.url.path;
      if (refuse) throw http.ClientException('offline');
      if (path == '/api/stream') {
        final stream = StreamController<List<int>>();
        _streams.add(stream);
        return http.StreamedResponse(
          stream.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      final stop = RegExp(r'^/api/peers/([^/]+)/interrupt$').firstMatch(path);
      if (stop != null) interrupted.add(stop.group(1)!);
      final Object data = switch (path) {
        '/api/snapshot' => _snapshot,
        '/api/messages' => {'messages': _messages, 'has_more': false},
        '/api/version' => {'update_available': false},
        '/api/voice/config' => {'livekit_enabled': false},
        '/api/telephony/config' => {'enabled': false},
        _ => {'ok': true},
      };
      return http.StreamedResponse(
        Stream.value(utf8.encode(jsonEncode(data))),
        200,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
    }),
  );

  /// The network goes away: the stream ends and nothing answers any more.
  Future<void> cut() async {
    refuse = true;
    await close();
  }

  Future<void> close() async {
    for (final stream in _streams) {
      if (!stream.isClosed) await stream.close();
    }
  }
}

Future<HubController> _connect(_Hub hub) async {
  SharedPreferences.setMockInitialValues(<String, Object>{
    'peers_bridge.language.v1': 'ko',
  });
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    reconnectDelays: const [Duration(milliseconds: 100)],
    maxReconnectAttempts: 40,
    clientFactory: hub.client,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Signal',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  addTearDown(() async {
    controller.dispose();
    await hub.close();
  });
  return controller;
}

Future<void> _pump(
  WidgetTester tester,
  Widget screen, {
  bool dark = false,
}) async {
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    RepaintBoundary(
      key: _shotKey,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: dark ? buildDarkTheme() : buildLightTheme(),
        home: screen,
      ),
    ),
  );
  // The dots keep moving, so nothing here ever settles.
  for (var i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _shot(WidgetTester tester, String name) async {
  if (_shotsDir.isEmpty) return;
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

List<String> _signs(HubController controller, String roomId) => [
  for (final status in controller.typingPeersForRoom(roomId))
    '${status.peer.id}:${status.phase}',
];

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

  group('who shows as working', () {
    test('a bot nine minutes into its work still does', () async {
      final controller = await _connect(_Hub());
      expect(_signs(controller, 'direct:b1'), ['b1:working']);
    });

    test('a note on the way does not end it, a fresh answer does', () async {
      final note = await _connect(
        _Hub()..botAnswered = const Duration(minutes: 5),
      );
      expect(_signs(note, 'direct:b1'), ['b1:working']);
      final answer = await _connect(_Hub()..botAnswered = Duration.zero);
      expect(_signs(answer, 'direct:b1'), isEmpty);
    });

    test('a bot that stopped does not', () async {
      final controller = await _connect(_Hub()..botWorking = false);
      expect(_signs(controller, 'direct:b1'), isEmpty);
    });

    test('HubBot does in the rooms its work belongs to', () async {
      final own = await _connect(_Hub());
      expect(_signs(own, 'direct:hubbot'), ['hubbot:working']);
      expect(_signs(own, 'grp:blog'), isEmpty);
      final group = await _connect(_Hub()..hubBotRooms = ['grp:blog']);
      expect(_signs(group, 'grp:blog'), ['hubbot:working']);
      expect(_signs(group, 'direct:hubbot'), isEmpty);
      expect(group.roomMembers('direct:hubbot').single.isWorking, isFalse);
      final idle = await _connect(_Hub()..hubBotRooms = null);
      expect(_signs(idle, 'direct:hubbot'), isEmpty);
    });

    test('nobody does once the connection is lost', () async {
      final hub = _Hub();
      final controller = await _connect(hub);
      await hub.cut();
      final deadline = DateTime.now().add(const Duration(seconds: 5));
      while (_signs(controller, 'direct:b1').isNotEmpty &&
          DateTime.now().isBefore(deadline)) {
        await Future<void>.delayed(const Duration(milliseconds: 20));
      }
      expect(_signs(controller, 'direct:b1'), isEmpty);
      expect(_signs(controller, 'direct:hubbot'), isEmpty);

      hub.refuse = false;
      while (_signs(controller, 'direct:b1').isEmpty &&
          DateTime.now().isBefore(deadline)) {
        await Future<void>.delayed(const Duration(milliseconds: 20));
      }
      expect(_signs(controller, 'direct:b1'), ['b1:working']);
    });
  });

  testWidgets('the chat list says who is working', (tester) async {
    final controller = await _connect(_Hub());
    await _pump(tester, ChatsTab(controller: controller));
    expect(find.text(_jobLine), findsOneWidget);
    expect(find.text('작업 중…'), findsOneWidget);
    expect(find.textContaining('입력 중'), findsNothing);
    expect(tester.takeException(), isNull);
    await _shot(tester, 'app-8-working-list');
    await _pump(tester, ChatsTab(controller: controller), dark: true);
    await _shot(tester, 'app-9-working-list-dark');
  });

  testWidgets('the chat with a working bot says so and can stop it', (
    tester,
  ) async {
    final hub = _Hub();
    final controller = await _connect(hub);
    await _pump(
      tester,
      ChatRoomScreen(controller: controller, roomId: 'direct:b1'),
    );
    expect(
      find.byKey(const ValueKey('chat-work-status-bar')),
      findsNothing,
    );
    expect(
      find.byKey(const ValueKey('chat-interrupt-bot-btn')),
      findsOneWidget,
    );
    final trigger = find.byKey(
      const ValueKey('chat-appbar-work-status-trigger'),
    );
    expect(trigger, findsOneWidget);
    expect(tester.getTopLeft(trigger).dy, lessThan(120));
    expect(tester.takeException(), isNull);
    await _shot(tester, 'app-10-working-chat');

    await tester.tap(trigger);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.textContaining('가격표를 읽고 있어요'), findsWidgets);
    expect(tester.takeException(), isNull);
  });

  testWidgets('HubBot shows its job after the turn, and Stop reaches it', (
    tester,
  ) async {
    final hub = _Hub();
    final controller = await _connect(hub);
    await _pump(
      tester,
      ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
    );
    expect(find.byKey(const ValueKey('chat-work-status-bar')), findsNothing);
    expect(
      find.byKey(const ValueKey('chat-appbar-work-status-trigger')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('chat-interrupt-bot-btn')),
      findsOneWidget,
    );
    expect(
      tester
          .widget<Text>(find.byKey(const ValueKey('chat-hubbot-working-pill')))
          .data,
      matches(RegExp(r'^\d{1,2}:\d{2}(:\d{2})?$')),
    );
    expect(tester.takeException(), isNull);
    await _shot(tester, 'app-11-working-hubbot');

    // Direct 1-tap stop on the circular loading ring with centered square.
    await tester.tap(find.byKey(const ValueKey('chat-interrupt-bot-btn')));
    await tester.pump(const Duration(milliseconds: 100));
    expect(hub.interrupted, ['hubbot']);
    await tester.pump(const Duration(seconds: 5));
  });
}
