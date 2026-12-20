import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/hubbot_report_viewer_screen.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Full Markdown body of the canonical report fixture.
const String kReportBodyMd =
    '## 이번 주 진행\n\n'
    '결제 API 리팩터링을 마쳤고 랜딩 페이지 QA가 대기 중입니다.\n\n'
    '- #31 결제 API 리팩터링 (review)\n'
    '- #33 랜딩 페이지 QA (queued)\n\n'
    '다음 주에는 배포 자동화를 점검합니다.';

/// Broker-shaped report row (`GET /api/hubbot/reports` contract).
Map<String, dynamic> buildReportFixture({
  int id = 1,
  String category = 'briefing',
  String status = 'published',
  String title = '주간 업무 브리핑',
  String format = 'markdown',
  bool hasHtml = false,
  String bodyHtml = '',
  String htmlViewUrl = '',
}) => <String, dynamic>{
  'id': id,
  'hub_id': 'default',
  'title': title,
  'summary': '지난주 결제 API 리팩터링이 완료되고 랜딩 QA가 대기 중입니다.',
  'category': category,
  'body_md': kReportBodyMd,
  'status': status,
  'room_id': 'direct:hubbot',
  'source_message_id': 9001,
  'task_id': 31,
  'bot_id': 'hubbot',
  'created_by': 'hubbot',
  'created_at': '2026-12-22T09:30:00Z',
  'updated_at': '2026-12-22T10:00:00Z',
  'body_len': kReportBodyMd.length,
  'sections_count': 2,
  'format': format,
  'has_html': hasHtml,
  'body_html': bodyHtml,
  'html_view_url': htmlViewUrl,
};

Widget _harness({
  required ThemeData theme,
  double textScale = 1.0,
  required Widget child,
}) {
  return MaterialApp(
    theme: theme,
    builder: (ctx, inner) => MediaQuery(
      data: MediaQuery.of(
        ctx,
      ).copyWith(textScaler: TextScaler.linear(textScale)),
      child: inner!,
    ),
    home: child,
  );
}

/// Physical 360x640 phone surface (1.0 DPR) with automatic reset.
void _usePhoneSurface(WidgetTester tester) {
  tester.view.physicalSize = const Size(360, 640);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
}

/// Collects every `RenderFlex overflowed` / clipped-text report raised while
/// pumping a widget tree, so a single expectation can prove zero overflow.
List<String> captureOverflow(WidgetTester tester) {
  final errors = <String>[];
  final previous = FlutterError.onError;
  FlutterError.onError = (details) {
    final message = details.exceptionAsString();
    if (message.contains('overflowed') ||
        message.contains('A RenderFlex overflowed')) {
      errors.add(message);
      return;
    }
    previous?.call(details);
  };
  addTearDown(() => FlutterError.onError = previous);
  return errors;
}

const _urlLauncherChannel = MethodChannel('plugins.flutter.io/url_launcher');

/// In-app browser launches go through the url_launcher method channel, which
/// has no default implementation in the test sandbox. Record the launch URL
/// and answer with `true` so the viewer's happy path completes.
List<String> mockUrlLauncherLaunch(WidgetTester tester) {
  final launched = <String>[];
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
    _urlLauncherChannel,
    (call) async {
      if (call.method == 'launch') {
        final args = call.arguments;
        if (args is Map) {
          final url = args['url'];
          if (url is String) launched.add(url);
        }
        return true;
      }
      return false;
    },
  );
  addTearDown(() {
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      _urlLauncherChannel,
      null,
    );
  });
  return launched;
}

// ---------------------------------------------------------------------------
// Minimal fake hub: snapshot/SSE/messages plus the reports endpoints.
// ---------------------------------------------------------------------------

class _FakeHub {
  _FakeHub({
    this.initialMessages = const <Map<String, dynamic>>[],
    List<Map<String, dynamic>>? reports,
  }) : reports = List<Map<String, dynamic>>.from(
         reports ?? <Map<String, dynamic>>[buildReportFixture()],
       );

  final List<Map<String, dynamic>> initialMessages;

  /// Mutable report table backing `/hubbot/reports` (PATCH mutates it).
  final List<Map<String, dynamic>> reports;

  /// When true, `GET /hubbot/reports/:id` answers HTTP 500 once-ish so the
  /// viewer's error + retry path can be exercised.
  bool failReportFetch = false;

  final List<StreamController<List<int>>> _sse = [];
  int _nextMessageId = 100;

  http.StreamedResponse _json(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  bool _reportsListPath(String p) =>
      p == '/hubbot/reports' || p == '/api/hubbot/reports';

  RegExpMatch? _reportIdPath(String p) =>
      RegExp(r'^/(?:api/)?hubbot/reports/(\d+)$').firstMatch(p);

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final bodyText = await bodyStream.bytesToString();
      final p = req.url.path;
      if (p == '/api/stream') {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      if (p == '/api/snapshot') {
        return _json({
          'peers': [
            {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
          ],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
          'hubbot': {
            'id': 'hubbot',
            'name': 'hubbot',
            'display_name': '허브봇',
            'kind': 'hubbot',
            'is_builtin': true,
            'status': 'online',
            'online': true,
            'room_id': 'direct:hubbot',
            'activity': 'idle',
            'activity_detail': '',
            'summary': '내 봇·업무·설정을 안내하는 기본 내장 AI',
            'mode': 'autonomous',
            'provider': 'chatgpt-sub',
            'auth_type': 'subscription',
            'model': 'gpt-5.2',
            'configured': true,
            'confirm_before_action': true,
            'auto_welcome': true,
            'avatar_id': 'spark',
            'avatar_color': 'teal',
            'proactive_watchdog': true,
            'stall_threshold_minutes': 25,
            'needs_you_count': 0,
            'active_memories_count': 2,
            'running_missions_count': 1,
            'last_message': {
              'id': 7,
              'from_id': 'hubbot',
              'text': '안녕하세요! 허브봇입니다.',
              'created_at': '2026-12-08T01:00:00Z',
            },
          },
          'recent_messages': initialMessages,
        });
      }
      if (p == '/api/messages' && req.method == 'GET') {
        return _json({'messages': initialMessages, 'has_more': false});
      }
      if (p == '/api/messages' && req.method == 'POST') {
        return _json({'ok': true, 'id': _nextMessageId++});
      }
      if (_reportsListPath(p)) {
        if (req.method == 'GET') {
          final qp = req.url.queryParameters;
          var rows = List<Map<String, dynamic>>.from(reports);
          final status = (qp['status'] ?? 'published').toLowerCase();
          if (status != 'all') {
            rows = rows
                .where((r) => (r['status'] ?? 'published') == status)
                .toList();
          }
          final category = (qp['category'] ?? '').trim();
          if (category.isNotEmpty) {
            rows = rows.where((r) => r['category'] == category).toList();
          }
          final q = (qp['q'] ?? '').trim().toLowerCase();
          if (q.isNotEmpty) {
            rows = rows
                .where(
                  (r) => '${r['title']}${r['summary']}${r['body_md']}'
                      .toLowerCase()
                      .contains(q),
                )
                .toList();
          }
          return _json({'ok': true, 'reports': rows});
        }
      }
      final idMatch = _reportIdPath(p);
      if (idMatch != null) {
        final id = int.parse(idMatch.group(1)!);
        if (req.method == 'GET') {
          if (failReportFetch) {
            return _json({'ok': false, 'error': 'hub_unavailable'}, 500);
          }
          Map<String, dynamic>? found;
          for (final r in reports) {
            if (r['id'] == id) found = r;
          }
          if (found == null) {
            return _json({'ok': false, 'error': 'report_not_found'}, 404);
          }
          return _json({'ok': true, 'report': found});
        }
        if (req.method == 'PATCH') {
          final body = jsonDecode(bodyText);
          final idx = reports.indexWhere((r) => r['id'] == id);
          if (idx < 0) {
            return _json({'ok': false, 'error': 'report_not_found'}, 404);
          }
          final updated = <String, dynamic>{
            ...reports[idx],
            'status': (body is Map ? body['status'] : null) ?? 'published',
            'updated_at': '2026-12-22T11:00:00Z',
          };
          reports[idx] = updated;
          return _json({'ok': true, 'report': updated});
        }
      }
      if (p == '/hubbot/config') {
        return _json({
          'configured': true,
          'mode': 'autonomous',
          'provider': 'chatgpt-sub',
          'auth_type': 'subscription',
          'model': 'gpt-5.2',
          'base_url': '',
          'api_key_set': false,
          'api_key_hint': '',
          'confirm_before_action': true,
          'auto_welcome': true,
          'proactive_watchdog': true,
          'stall_threshold_minutes': 25,
          'system_prompt': '',
          'providers': const [
            {
              'id': 'chatgpt-sub',
              'label': 'ChatGPT 구독',
              'auth_type': 'subscription',
            },
          ],
          'cli_status': const [],
        });
      }
      if (p == '/hubbot/briefing') {
        return _json({
          'summary': '확인이 필요한 작업이 0건 있습니다.',
          'needs_you_count': 0,
          'pending_approvals': const [],
          'stalled_tasks': const [],
          'degraded_bots': const [],
          'idle_bots': const [],
          'proactive_watchdog': true,
          'stall_threshold_minutes': 25,
        });
      }
      if (p == '/api/version') {
        return _json({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
          'update_available': false,
        });
      }
      if (p == '/api/voice/config') return _json({'livekit_enabled': false});
      if (p == '/api/telephony/config') return _json({'enabled': false});
      if (p == '/api/peers') return _json({'peers': const []});
      if (p == '/health') return _json({'status': 'ok'});
      return _json(const {});
    });

    return HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    );
  }

  Future<void> dispose() async {
    for (final c in _sse) {
      if (!c.isClosed) await c.close();
    }
  }
}

Future<HubController> _createController(_FakeHub fake) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Reports hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

/// Real `ChatRoomScreen` for `direct:hubbot` on a 360x640 phone surface.
Future<HubController> _pumpHubBotRoom(
  WidgetTester tester, {
  required ThemeData theme,
  double textScale = 1.0,
  _FakeHub? fake,
}) async {
  _usePhoneSurface(tester);
  final hub = fake ?? _FakeHub();
  final controller = await _createController(hub);
  addTearDown(() async {
    controller.dispose();
    await hub.dispose();
  });

  await tester.pumpWidget(
    _harness(
      theme: theme,
      textScale: textScale,
      child: ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
    ),
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
  return controller;
}

void main() {
  group('parseReportMarkers', () {
    test('extracts id and title from chat text and dedupes by id', () {
      const text =
          '저장했습니다. [[report:7|주간 업무 브리핑]] 그리고 '
          '[[report:8|장애 기록]] 그리고 다시 [[report:7|주간 업무 브리핑]]';
      final markers = parseReportMarkers(text);
      expect(markers, hasLength(2));
      expect(markers[0], (id: 7, title: '주간 업무 브리핑'));
      expect(markers[1], (id: 8, title: '장애 기록'));
    });

    test('returns an empty list for marker-free text (identical string)', () {
      const text = '일반 채팅 메시지입니다.\n두 번째 줄';
      expect(parseReportMarkers(text), isEmpty);
    });

    test('ignores malformed markers', () {
      const text =
          '[[report:abc|숫자 아님]] [[report:12|닫힘 없음 '
          '[[report:|빈 id]] [[report:9|파이프|중복]]';
      expect(parseReportMarkers(text), isEmpty);
    });

    test('empty titles still yield a usable marker', () {
      final markers = parseReportMarkers('[[report:3|]]');
      expect(markers, hasLength(1));
      expect(markers.single, (id: 3, title: ''));
    });
  });

  group('stripReportMarkers', () {
    test('removes a marker-only announcement line entirely', () {
      const text = '주간 브리핑을 저장했습니다.\n[[report:7|주간 업무 브리핑]]';
      expect(stripReportMarkers(text), '주간 브리핑을 저장했습니다.');
    });

    test('collapses inline marker holes to one clean space', () {
      const text = '결제 [[report:7|주간 업무 브리핑]] 확인해 주세요.';
      expect(stripReportMarkers(text), '결제 확인해 주세요.');
    });

    test('strips several markers in one pass', () {
      const text = '[[report:1|A]] 중간 [[report:2|B]] 끝';
      expect(stripReportMarkers(text), '중간 끝');
    });

    test('a marker-only message reduces to an empty string', () {
      expect(stripReportMarkers('[[report:1|제목]]'), '');
    });

    test('marker-free text is returned unchanged', () {
      const text = '  그대로  남는  텍스트  \n\n두 번째 줄';
      expect(stripReportMarkers(text), text);
    });
  });

  group('HubBotReport.fromJson', () {
    test('parses the full broker payload', () {
      final report = HubBotReport.fromJson(buildReportFixture());
      expect(report.id, 1);
      expect(report.title, '주간 업무 브리핑');
      expect(
        report.summary,
        '지난주 결제 API 리팩터링이 완료되고 랜딩 QA가 대기 중입니다.',
      );
      expect(report.category, 'briefing');
      expect(report.bodyMd, kReportBodyMd);
      expect(report.status, 'published');
      expect(report.roomId, 'direct:hubbot');
      expect(report.taskId, 31);
      expect(report.botId, 'hubbot');
      expect(report.createdBy, 'hubbot');
      expect(
        report.createdAt,
        DateTime.parse('2026-12-22T09:30:00Z').millisecondsSinceEpoch,
      );
      expect(
        report.updatedAt,
        DateTime.parse('2026-12-22T10:00:00Z').millisecondsSinceEpoch,
      );
      expect(report.bodyLen, kReportBodyMd.length);
      expect(report.isArchived, isFalse);
      expect(report.hasBody, isTrue);
      expect(report.categoryLabel(), '브리핑');
      expect(report.categoryLabel(en: true), 'Briefing');
    });

    test('parses HTML report fields and derives the format', () {
      final report = HubBotReport.fromJson(
        buildReportFixture(
          format: 'html',
          hasHtml: true,
          bodyHtml: '<!doctype html><html lang="ko"><body><h1>브리핑</h1></body></html>',
          htmlViewUrl: '/hubbot/reports/1/html',
        ),
      );
      expect(report.format, 'html');
      expect(report.hasHtml, isTrue);
      expect(report.bodyHtml, startsWith('<!doctype html>'));
      expect(report.htmlViewUrl, '/hubbot/reports/1/html');
      expect(report.normalizedFormat, 'html');
    });

    test('HTML fields default to markdown-only without has_html', () {
      final report = HubBotReport.fromJson(
        buildReportFixture()..remove('has_html')..remove('format'),
      );
      expect(report.format, 'markdown');
      expect(report.hasHtml, isFalse);
      expect(report.bodyHtml, isEmpty);
      expect(report.htmlViewUrl, isEmpty);
    });

    test('tolerates compact rows and sloppy encoders', () {
      final report = HubBotReport.fromJson(<String, dynamic>{
        'id': '5',
        'title': ' 장애 기록 ',
        'category': 'INCIDENT',
        'status': 'Archived',
        'body_len': 42,
        'task_id': null,
      });
      expect(report.id, 5);
      expect(report.title, '장애 기록');
      expect(report.category, 'incident');
      expect(report.categoryLabel(), '장애');
      expect(report.status, 'archived');
      expect(report.isArchived, isTrue);
      expect(report.taskId, isNull);
      expect(report.bodyMd, '');
      expect(report.hasBody, isFalse);
      expect(report.bodyLen, 42);
    });

    test('falls back to the body length when body_len is absent', () {
      final report = HubBotReport.fromJson(<String, dynamic>{
        'id': 1,
        'title': 't',
        'body_md': '12345',
      });
      expect(report.bodyLen, 5);
    });

    test('parseAll reads the reports wrapper and bare arrays', () {
      expect(
        HubBotReport.parseAll(<String, dynamic>{
          'reports': <Map<String, dynamic>>[buildReportFixture()],
        }),
        hasLength(1),
      );
      expect(
        HubBotReport.parseAll(<dynamic>[buildReportFixture()]),
        hasLength(1),
      );
      expect(HubBotReport.parseAll(null), isEmpty);
    });
  });

  group('HubApiClient report endpoints', () {
    test('fetchHubBotReports sends the documented query and parses rows', () async {
      String? method;
      String? path;
      Map<String, String>? query;
      final client = HubApiClient(
        baseUrl: 'https://hub.example.test',
        token: 'tok',
        httpClient: MockClient.streaming((req, bodyStream) async {
          await bodyStream.bytesToString();
          method = req.method;
          path = req.url.path;
          query = req.url.queryParameters;
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode(<String, dynamic>{
                  'ok': true,
                  'reports': <Map<String, dynamic>>[buildReportFixture()],
                }),
              ),
            ),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }),
      );
      addTearDown(client.close);

      final reports = await client.fetchHubBotReports(
        query: ' 결제 ',
        category: 'analysis',
        roomId: 'direct:hubbot',
        status: 'all',
        limit: 250,
      );

      expect(method, 'GET');
      expect(path, '/hubbot/reports');
      expect(
        query,
        <String, String>{
          'q': '결제',
          'category': 'analysis',
          'room_id': 'direct:hubbot',
          'status': 'all',
          'limit': '100',
        },
        reason: 'limit must clamp to the broker max of 100',
      );
      expect(reports, hasLength(1));
      expect(reports.first.title, '주간 업무 브리핑');
      expect(reports.first.category, 'briefing');
    });

    test('fetchHubBotReports falls back to /api/hubbot/reports on 404', () async {
      final paths = <String>[];
      final client = HubApiClient(
        baseUrl: 'https://hub.example.test',
        token: 'tok',
        httpClient: MockClient.streaming((req, bodyStream) async {
          await bodyStream.bytesToString();
          paths.add(req.url.path);
          if (req.url.path == '/hubbot/reports') {
            return http.StreamedResponse(
              Stream.value(utf8.encode(jsonEncode({'error': 'no'}))),
              404,
              headers: const {'content-type': 'application/json'},
            );
          }
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode(<String, dynamic>{
                  'ok': true,
                  'reports': <Map<String, dynamic>>[buildReportFixture()],
                }),
              ),
            ),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }),
      );
      addTearDown(client.close);

      final reports = await client.fetchHubBotReports();
      expect(paths, <String>['/hubbot/reports', '/api/hubbot/reports']);
      expect(reports, hasLength(1));
    });

    test('fetchHubBotReport parses the report wrapper', () async {
      String? method;
      String? path;
      final client = HubApiClient(
        baseUrl: 'https://hub.example.test',
        token: 'tok',
        httpClient: MockClient.streaming((req, bodyStream) async {
          await bodyStream.bytesToString();
          method = req.method;
          path = req.url.path;
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode(<String, dynamic>{
                  'ok': true,
                  'report': buildReportFixture(id: 9),
                }),
              ),
            ),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }),
      );
      addTearDown(client.close);

      final report = await client.fetchHubBotReport(9);
      expect(method, 'GET');
      expect(path, '/hubbot/reports/9');
      expect(report.id, 9);
      expect(report.bodyMd, kReportBodyMd);
    });

    test('updateHubBotReportStatus PATCHes a JSON body and parses the row', () async {
      String? method;
      String? path;
      Map<String, dynamic>? body;
      final client = HubApiClient(
        baseUrl: 'https://hub.example.test',
        token: 'tok',
        httpClient: MockClient.streaming((req, bodyStream) async {
          final text = await bodyStream.bytesToString();
          method = req.method;
          path = req.url.path;
          if (text.trim().isNotEmpty) {
            body = jsonDecode(text) as Map<String, dynamic>;
          }
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode(<String, dynamic>{
                  'ok': true,
                  'report': buildReportFixture(id: 3, status: 'archived'),
                }),
              ),
            ),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }),
      );
      addTearDown(client.close);

      final updated = await client.updateHubBotReportStatus(3, 'archived');
      expect(method, 'PATCH');
      expect(path, '/hubbot/reports/3');
      expect(body, <String, dynamic>{'status': 'archived'});
      expect(updated.isArchived, isTrue);
    });
  });

  group('HubBotReportViewerScreen', () {
    final themes = <String, ThemeData Function()>{
      'light': buildLightTheme,
      'dark': buildDarkTheme,
    };

    for (final entry in themes.entries) {
      testWidgets(
        'renders title, summary callout, markdown body and copy button '
        'without overflow at 360x640 @ 1.3x in ${entry.key}',
        (tester) async {
          _usePhoneSurface(tester);
          final overflow = captureOverflow(tester);
          final fake = _FakeHub();
          final controller = await _createController(fake);
          addTearDown(() async {
            controller.dispose();
            await fake.dispose();
          });

          await tester.pumpWidget(
            _harness(
              theme: entry.value(),
              textScale: 1.3,
              child: HubBotReportViewerScreen(
                controller: controller,
                reportId: 1,
                initialTitle: '주간 업무 브리핑',
              ),
            ),
          );
          await tester.pumpAndSettle();

          expect(find.byKey(const ValueKey('hubbot-report-viewer')), findsOneWidget);
          expect(
            find.byKey(const ValueKey('hubbot-report-viewer-title')),
            findsOneWidget,
          );
          // The headline appears twice: once in the AppBar (collapsed) and
          // once as the full document headline.
          expect(find.text('주간 업무 브리핑'), findsNWidgets(2));
          expect(
            find.byKey(const ValueKey('hubbot-report-viewer-summary')),
            findsOneWidget,
          );
          expect(
            find.text('지난주 결제 API 리팩터링이 완료되고 랜딩 QA가 대기 중입니다.'),
            findsOneWidget,
          );
          // Markdown body renders structured, not raw fences or hashes.
          expect(find.text('## 이번 주 진행'), findsNothing);
          expect(find.text('이번 주 진행'), findsOneWidget);
          expect(
            find.textContaining('결제 API 리팩터링을 마쳤고'),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('hubbot-report-viewer-body')),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('hubbot-report-viewer-copy-btn')),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('hubbot-report-viewer-archive-btn')),
            findsOneWidget,
          );
          // Full-wrap headline: no maxLines cap, no ellipsis.
          final titleWidget = tester.widget<Text>(
            find.byKey(const ValueKey('hubbot-report-viewer-title')),
          );
          expect(titleWidget.maxLines, isNull);
          expect(titleWidget.overflow, isNot(TextOverflow.ellipsis));

          // Copy shows the SnackBar confirmation.
          await tester.tap(
            find.byKey(const ValueKey('hubbot-report-viewer-copy-btn')),
          );
          await tester.pump();
          expect(find.text('보고서 마크다운을 복사했습니다.'), findsOneWidget);
          expect(overflow, isEmpty);
          expect(tester.takeException(), isNull);
        },
      );
    }

    testWidgets('a long headline wraps fully instead of truncating', (
      tester,
    ) async {
      _usePhoneSurface(tester);
      final overflow = captureOverflow(tester);
      const longTitle =
          '주간 업무 브리핑: 결제 API 리팩터링과 랜딩 페이지 QA 재배분, 그리고 다음 주 배포 자동화 점검까지'
          ' 함께 정리한 내용입니다';
      final fake = _FakeHub(
        reports: <Map<String, dynamic>>[
          buildReportFixture(title: longTitle),
        ],
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _harness(
          theme: buildLightTheme(),
          textScale: 1.3,
          child: HubBotReportViewerScreen(
            controller: controller,
            reportId: 1,
            initialTitle: longTitle,
          ),
        ),
      );
      await tester.pumpAndSettle();

      final paragraph = tester.renderObject<RenderParagraph>(
        find.descendant(
          of: find.byKey(const ValueKey('hubbot-report-viewer-title')),
          matching: find.byType(RichText),
        ),
      );
      expect(paragraph.didExceedMaxLines, isFalse);
      expect(paragraph.size.height, greaterThan(40));
      expect(overflow, isEmpty);
    });

    testWidgets(
      'shows the HTML CTA for HTML reports and opens the resolved hub URL',
      (tester) async {
        _usePhoneSurface(tester);
        final overflow = captureOverflow(tester);
        final launched = mockUrlLauncherLaunch(tester);
        final fake = _FakeHub(
          reports: <Map<String, dynamic>>[
            buildReportFixture(
              format: 'html',
              hasHtml: true,
              bodyHtml:
                  '<!doctype html><html lang="ko"><body><h1>주간 업무 브리핑</h1></body></html>',
              htmlViewUrl: '/hubbot/reports/1/html',
            ),
          ],
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          _harness(
            theme: buildDarkTheme(),
            textScale: 1.3,
            child: HubBotReportViewerScreen(
              controller: controller,
              reportId: 1,
              initialTitle: '주간 업무 브리핑',
            ),
          ),
        );
        await tester.pumpAndSettle();

        final btn = find.byKey(const ValueKey('report-viewer-open-html-btn'));
        expect(btn, findsOneWidget);
        expect(
          find.descendant(of: btn, matching: find.text('HTML 보고서로 보기')),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: btn,
            matching: find.byIcon(Icons.open_in_new_rounded),
          ),
          findsOneWidget,
        );

        await tester.tap(btn);
        await tester.pump();

        // The hub-relative view URL resolves against the active hub base URL.
        expect(launched, <String>['https://hub.example.test/hubbot/reports/1/html']);
        expect(overflow, isEmpty);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('markdown-only reports omit the HTML CTA', (tester) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _harness(
          theme: buildLightTheme(),
          child: HubBotReportViewerScreen(
            controller: controller,
            reportId: 1,
            initialTitle: '주간 업무 브리핑',
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('report-viewer-open-html-btn')),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('archive toggle PATCHes and flips to restore', (tester) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _harness(
          theme: buildLightTheme(),
          child: HubBotReportViewerScreen(controller: controller, reportId: 1),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byIcon(Icons.archive_outlined), findsOneWidget);
      await tester.tap(
        find.byKey(const ValueKey('hubbot-report-viewer-archive-btn')),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      expect(find.text('보고서를 보관했습니다.'), findsOneWidget);
      expect(find.byIcon(Icons.unarchive_outlined), findsOneWidget);
      expect(fake.reports.first['status'], 'archived');
      expect(tester.takeException(), isNull);
    });

    testWidgets('shows the error state and recovers on retry', (tester) async {
      final fake = _FakeHub()..failReportFetch = true;
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _harness(
          theme: buildDarkTheme(),
          child: HubBotReportViewerScreen(
            controller: controller,
            reportId: 1,
            initialTitle: '주간 업무 브리핑',
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('hubbot-report-viewer-error')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-report-viewer-retry-btn')),
        findsOneWidget,
      );
      // The marker title survives in the AppBar while the body failed.
      expect(find.text('주간 업무 브리핑'), findsOneWidget);

      fake.failReportFetch = false;
      await tester.tap(
        find.byKey(const ValueKey('hubbot-report-viewer-retry-btn')),
      );
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('hubbot-report-viewer-title')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-report-viewer-error')),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('Reports list sheet', () {
    testWidgets(
      'renders search, category chips and rows, filters and opens the viewer',
      (tester) async {
        _usePhoneSurface(tester);
        final overflow = captureOverflow(tester);
        final fake = _FakeHub(
          reports: <Map<String, dynamic>>[
            buildReportFixture(id: 1, category: 'briefing'),
            buildReportFixture(
              id: 2,
              category: 'analysis',
              title: '결제 분석',
              format: 'html',
              hasHtml: true,
              bodyHtml: '<!doctype html><html lang="ko"><body><h1>결제 분석</h1></body></html>',
              htmlViewUrl: '/hubbot/reports/2/html',
            ),
          ],
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          _harness(
            theme: buildLightTheme(),
            textScale: 1.3,
            child: Builder(
              builder: (ctx) => Scaffold(
                body: Center(
                  child: TextButton(
                    onPressed: () =>
                        showHubBotReportsListSheet(ctx, controller),
                    child: const Text('열기'),
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.tap(find.text('열기'));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('hubbot-reports-sheet')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('hubbot-reports-search-field')),
          findsOneWidget,
        );
        for (final key in <String>[
          'hubbot-reports-filter-all',
          'hubbot-reports-filter-briefing',
          'hubbot-reports-filter-analysis',
          'hubbot-reports-filter-incident',
          'hubbot-reports-filter-progress',
          'hubbot-reports-filter-decision',
        ]) {
          expect(find.byKey(ValueKey(key)), findsOneWidget, reason: key);
        }
        expect(find.byKey(const ValueKey('hubbot-report-row-1')), findsOneWidget);
        expect(find.byKey(const ValueKey('hubbot-report-row-2')), findsOneWidget);

        // HTML reports carry the compact HTML pill in their row.
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('hubbot-report-row-2')),
            matching: find.text('HTML'),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('hubbot-report-row-1')),
            matching: find.text('HTML'),
          ),
          findsNothing,
        );

        // Category chip filters the rows (client-side query round-trip).
        await tester.tap(
          find.byKey(const ValueKey('hubbot-reports-filter-incident')),
        );
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('hubbot-report-row-1')), findsNothing);
        expect(find.byKey(const ValueKey('hubbot-report-row-2')), findsNothing);
        expect(
          find.byKey(const ValueKey('hubbot-reports-empty')),
          findsOneWidget,
        );

        await tester.tap(
          find.byKey(const ValueKey('hubbot-reports-filter-briefing')),
        );
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('hubbot-report-row-1')), findsOneWidget);


        // Tap-to-open pushes the viewer.
        await tester.tap(find.byKey(const ValueKey('hubbot-report-row-1')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('hubbot-report-viewer')),
          findsOneWidget,
        );
        expect(overflow, isEmpty);
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('Chat timeline report links', () {
    testWidgets(
      'strips the raw marker, renders the link card and opens the viewer on tap',
      (tester) async {
        final overflow = captureOverflow(tester);
        final fake = _FakeHub(
          initialMessages: <Map<String, dynamic>>[
            <String, dynamic>{
              'id': 9001,
              'from_id': 'hubbot',
              'to_id': 'me1',
              'text': '주간 브리핑을 저장했습니다.\n[[report:1|주간 업무 브리핑]]',
              'created_at': '2026-12-22T10:00:05Z',
            },
          ],
        );
        await _pumpHubBotRoom(
          tester,
          theme: buildLightTheme(),
          textScale: 1.3,
          fake: fake,
        );

        // Raw marker syntax never leaks into the bubble.
        expect(find.textContaining('[[report:'), findsNothing);
        // The surrounding prose survives.
        expect(find.text('주간 브리핑을 저장했습니다.'), findsOneWidget);
        // The sleek link card renders with title and CTA.
        final card = find.byKey(const ValueKey('hubbot-report-link-card'));
        expect(card, findsOneWidget);
        expect(find.descendant(of: card, matching: find.text('주간 업무 브리핑')), findsOneWidget);
        expect(
          find.descendant(of: card, matching: find.text('보고서 열기')),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: card,
            matching: find.byIcon(Icons.article_outlined),
          ),
          findsOneWidget,
        );
        expect(overflow, isEmpty);

        await tester.ensureVisible(card);
        await tester.tap(card);
        await tester.pumpAndSettle();

        // Tap navigates to the viewer and the report loads.
        final viewer = find.byKey(const ValueKey('hubbot-report-viewer'));
        expect(viewer, findsOneWidget);
        expect(
          find.descendant(
            of: viewer,
            matching: find.byKey(
              const ValueKey('hubbot-report-viewer-title'),
            ),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: viewer,
            matching: find.byKey(const ValueKey('hubbot-report-viewer-copy-btn')),
          ),
          findsOneWidget,
        );
        expect(overflow, isEmpty);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'direct:hubbot AppBar reports button opens the reports list sheet',
      (tester) async {
        await _pumpHubBotRoom(tester, theme: buildLightTheme());

        expect(find.byKey(const Key('chat-hubbot-reports-btn')), findsOneWidget);
        await tester.tap(find.byKey(const Key('chat-hubbot-reports-btn')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('hubbot-reports-sheet')),
          findsOneWidget,
        );
        expect(find.byKey(const ValueKey('hubbot-report-row-1')), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );
  });
}
