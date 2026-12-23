import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/hubbot_settings_sheet.dart';
import 'package:peers_bridge_mobile/services/attachment_image_cache.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';

Map<String, dynamic> _snapshotJson({List<Map<String, dynamic>>? approvals}) => {
  'peers': [
    {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
    {'id': 'bot01', 'alias': 'Helper', 'role': 'openbot', 'status': 'online'},
  ],
  'rooms': const [],
  'recent_messages': const [],
  'tasks': const [],
  'task_counts': const {'queued': 0, 'in_progress': 0, 'review': 0, 'done': 0},
  'approvals': ?approvals,
};

class _BandwidthFakeHubClient extends HubApiClient {
  _BandwidthFakeHubClient({required super.baseUrl, required super.token});

  int snapshotCalls = 0;
  int sseConnectCalls = 0;
  int roomFetchCalls = 0;
  int sendCalls = 0;
  int inboxCalls = 0;
  final List<StreamController<SseEvent>> sseControllers =
      <StreamController<SseEvent>>[];
  final List<HumanApproval> approvals = [
    const HumanApproval(
      id: 42,
      requesterId: 'bot01',
      title: 'Approve deploy',
      status: 'pending',
    ),
  ];

  @override
  Future<HubSnapshot> fetchSnapshot() async {
    snapshotCalls++;
    return HubSnapshot.fromJson({
      ..._snapshotJson(
        approvals: approvals
            .map(
              (a) => {
                'id': a.id,
                'requester_id': a.requesterId,
                'title': a.title,
                'status': a.status,
              },
            )
            .toList(),
      ),
    });
  }

  @override
  Future<VersionInfo> fetchVersionInfo({
    String appVersion = kAppVersion,
    bool refresh = false,
  }) async => VersionInfo(
    serverVersion: appVersion,
    appVersion: appVersion,
    repo: 'insightflo/peers-bridge',
    serverUpdateAvailable: false,
    appUpdateAvailable: false,
    versionMismatch: false,
    updateAvailable: false,
  );

  @override
  Future<VoiceSttConfig> fetchVoiceConfig() async => const VoiceSttConfig();

  @override
  Future<TelephonyConfig> fetchTelephonyConfig() async =>
      const TelephonyConfig.empty();

  @override
  Future<Map<String, dynamic>> probeHealth({
    Duration timeout = const Duration(seconds: 6),
  }) async => const {'status': 'ok'};

  @override
  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async {
    inboxCalls++;
    return const CeoInboxSnapshot(
      ok: true,
      generatedAt: '2026-12-15T08:00:00Z',
      counts: CeoInboxCounts(
        decide: 0,
        unblock: 0,
        respond: 0,
        activity: 0,
        totalAction: 0,
      ),
    );
  }

  @override
  Future<MessagePage> fetchRoomMessages(
    String roomId, {
    int limit = 50,
    int? beforeId,
  }) async {
    roomFetchCalls++;
    return MessagePage(
      messages: [
        ChatMessage(
          id: 1,
          fromId: 'bot01',
          toId: 'me1',
          roomId: roomId,
          text: 'loaded',
          sentAt: '2026-12-15T08:00:00Z',
          delivered: true,
        ),
      ],
      hasMore: false,
    );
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
    sendCalls++;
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
    return HumanApproval(
      id: approvalId,
      requesterId: 'bot01',
      title: 'Approve deploy',
      status: decision,
    );
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    sseConnectCalls++;
    final controller = StreamController<SseEvent>();
    sseControllers.add(controller);
    return controller.stream;
  }

  void emitSnapshot() {
    sseControllers.last.add(
      SseEvent(
        event: 'snapshot',
        data: jsonEncode(
          _snapshotJson(
            approvals: approvals
                .map(
                  (a) => {
                    'id': a.id,
                    'requester_id': a.requesterId,
                    'title': a.title,
                    'status': a.status,
                  },
                )
                .toList(),
          ),
        ),
      ),
    );
  }

  @override
  void close() {}
}

Future<void> _flush([int turns = 8]) async {
  for (var i = 0; i < turns; i++) {
    await Future<void>.microtask(() {});
  }
}

Future<HubController> _createController(
  _BandwidthFakeHubClient fake, {
  Duration resumeGrace = const Duration(seconds: 4),
}) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.en,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 4,
    resumeSnapshotGraceTimeout: resumeGrace,
    clientFactory: (profile) => fake,
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: 'tok',
    name: 'Bandwidth Hub',
  );
  await _flush();
  return controller;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubController SSE snapshot dedup', () {
    test(
      'resume skips duplicate refresh when resumed SSE delivers snapshot',
      () async {
        final fake = _BandwidthFakeHubClient(
          baseUrl: 'https://hub.example.test',
          token: 'tok',
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          for (final c in fake.sseControllers) {
            if (!c.isClosed) await c.close();
          }
        });
        expect(fake.snapshotCalls, 1);
        fake.emitSnapshot();
        await _flush();
        expect(controller.connectionState, HubConnectionState.live);

        controller.pauseForegroundStream();
        controller.resumeForegroundStream();
        expect(fake.sseConnectCalls, 2);
        fake.emitSnapshot();
        await Future<void>.delayed(const Duration(milliseconds: 30));
        expect(
          fake.snapshotCalls,
          1,
          reason: 'SSE already delivered the authoritative snapshot on resume',
        );
        expect(controller.connectionState, HubConnectionState.live);
      },
    );

    test(
      'resume skips duplicate refresh when only the resumed SSE delivers the first snapshot',
      () async {
        final fake = _BandwidthFakeHubClient(
          baseUrl: 'https://hub.example.test',
          token: 'tok',
        );
        final controller = await _createController(
          fake,
          resumeGrace: const Duration(milliseconds: 30),
        );
        addTearDown(() async {
          controller.dispose();
          for (final c in fake.sseControllers) {
            if (!c.isClosed) await c.close();
          }
        });
        expect(fake.snapshotCalls, 1);
        controller.pauseForegroundStream();
        controller.resumeForegroundStream();
        fake.emitSnapshot();
        await Future<void>.delayed(const Duration(milliseconds: 25));
        expect(fake.snapshotCalls, 1);
        expect(controller.connectionState, HubConnectionState.live);
      },
    );

    test(
      'resume falls back to refresh after grace timeout when SSE delivers no snapshot',
      () async {
        final fake = _BandwidthFakeHubClient(
          baseUrl: 'https://hub.example.test',
          token: 'tok',
        );
        final controller = await _createController(
          fake,
          resumeGrace: const Duration(milliseconds: 30),
        );
        addTearDown(() async {
          controller.dispose();
          for (final c in fake.sseControllers) {
            if (!c.isClosed) await c.close();
          }
        });
        fake.emitSnapshot();
        await _flush();
        expect(fake.snapshotCalls, 1);

        controller.pauseForegroundStream();
        controller.resumeForegroundStream();
        await Future<void>.delayed(const Duration(milliseconds: 10));
        expect(fake.snapshotCalls, 1);
        await Future<void>.delayed(const Duration(milliseconds: 70));
        expect(fake.snapshotCalls, 2);
      },
    );

    test(
      'reconnect after proven SSE skips REST snapshot and falls back to REST '
      'when the re-opened SSE fails',
      () async {
        final fake = _BandwidthFakeHubClient(
          baseUrl: 'https://hub.example.test',
          token: 'tok',
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          for (final c in fake.sseControllers) {
            if (!c.isClosed) await c.close();
          }
        });
        fake.emitSnapshot();
        await _flush();
        expect(fake.snapshotCalls, 1);
        expect(fake.sseConnectCalls, 1);

        await fake.sseControllers.last.close();
        await Future<void>.delayed(const Duration(milliseconds: 45));
        expect(fake.sseConnectCalls, 2);
        expect(fake.snapshotCalls, 1);
        fake.emitSnapshot();
        await _flush();

        await fake.sseControllers.last.close();
        await Future<void>.delayed(const Duration(milliseconds: 45));
        expect(fake.sseConnectCalls, 3);
        expect(fake.snapshotCalls, 1);
        // Simulate the re-opened SSE failing to open. The next attempt must
        // reschedule and fall back to the REST snapshot.
        fake.sseControllers.last.addError(
          HubApiException('SSE unavailable', statusCode: 503),
        );
        await Future<void>.delayed(const Duration(milliseconds: 60));
        expect(fake.snapshotCalls, 2);
        expect(fake.sseConnectCalls, 4);
      },
    );
  });

  group('HubController post-mutation refetch trims', () {
    test(
      'send skips 50-message room reload only when SSE is live and room loaded; '
      'disconnected fallback still loads',
      () async {
        final fake = _BandwidthFakeHubClient(
          baseUrl: 'https://hub.example.test',
          token: 'tok',
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          for (final c in fake.sseControllers) {
            if (!c.isClosed) await c.close();
          }
        });
        fake.emitSnapshot();
        await _flush();
        await controller.loadRoomInitial('direct:bot01');
        expect(fake.roomFetchCalls, 1);

        await controller.sendRoomMessage(
          roomId: 'direct:bot01',
          text: 'live send',
        );
        expect(fake.sendCalls, 1);
        expect(fake.roomFetchCalls, 1);

        await controller.sendDirectTargetInRoom(
          roomId: 'direct:bot01',
          targetBotId: 'bot01',
          text: 'live targeted send',
        );
        expect(fake.sendCalls, 2);
        expect(fake.roomFetchCalls, 1);

        controller.pauseForegroundStream();
        await controller.sendRoomMessage(
          roomId: 'direct:bot01',
          text: 'offline fallback',
        );
        expect(fake.roomFetchCalls, 2);
      },
    );

    test(
      'decideApproval skips full refresh when SSE is live but keeps silent '
      'inbox refresh; disconnected path refreshes snapshot',
      () async {
        final fake = _BandwidthFakeHubClient(
          baseUrl: 'https://hub.example.test',
          token: 'tok',
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          for (final c in fake.sseControllers) {
            if (!c.isClosed) await c.close();
          }
        });
        fake.emitSnapshot();
        await _flush();
        final inboxBefore = fake.inboxCalls;
        await controller.decideApproval(42, decision: 'approved');
        await _flush();
        expect(fake.snapshotCalls, 1);
        expect(fake.inboxCalls, greaterThan(inboxBefore));

        controller.pauseForegroundStream();
        await controller.decideApproval(42, decision: 'approved');
        expect(fake.snapshotCalls, 2);
      },
    );
  });

  group('AttachmentImageCache', () {
    test(
      'caches by (hubScope, attachmentId) across token URL changes, dedupes '
      'concurrent downloads, never caches errors, and prunes oldest file',
      () async {
        final dir = await Directory.systemTemp.createTemp(
          'attachment-cache-test-',
        );
        addTearDown(() async {
          if (await dir.exists()) await dir.delete(recursive: true);
        });
        var downloads = 0;
        final gate = Completer<Uint8List>();
        final cache = AttachmentImageCache(
          directory: dir,
          maxBytes: 10,
          downloader: (uri, headers) async {
            downloads++;
            if (uri.queryParameters['token'] == 'gate') {
              return gate.future;
            }
            if (uri.queryParameters['token'] == 'fail') {
              throw StateError('network failure');
            }
            return Uint8List.fromList(List<int>.filled(6, downloads));
          },
        );

        final first = await cache.load(
          hubScope: 'hub-a',
          attachmentId: 'att-1',
          uri: Uri.parse(
            'https://hub.example.test/attachments/att-1?token=old-token',
          ),
        );
        expect(first, isNotNull);
        expect(downloads, 1);

        final second = await cache.load(
          hubScope: 'hub-a',
          attachmentId: 'att-1',
          uri: Uri.parse(
            'https://hub.example.test/attachments/att-1?token=rotated-token',
          ),
        );
        expect(second, first);
        expect(downloads, 1, reason: 'token rotation must not invalidate cache');

        // Another hub scope must not reuse hub-a's cached attachment.
        await cache.load(
          hubScope: 'hub-b',
          attachmentId: 'att-1',
          uri: Uri.parse('https://hub.example.test/attachments/att-1?token=x'),
        );
        expect(downloads, 2);

        // Concurrent callers for the same key share a single download.
        final uriGate = Uri.parse(
          'https://hub.example.test/attachments/att-2?token=gate',
        );
        final concurrentA = cache.load(
          hubScope: 'hub-a',
          attachmentId: 'att-2',
          uri: uriGate,
        );
        final concurrentB = cache.load(
          hubScope: 'hub-a',
          attachmentId: 'att-3',
          uri: uriGate,
        );
        final concurrentSame = cache.load(
          hubScope: 'hub-a',
          attachmentId: 'att-2',
          uri: uriGate,
        );
        await Future<void>.delayed(const Duration(milliseconds: 50));
        expect(downloads, 4);
        gate.complete(Uint8List.fromList([9, 9, 9]));
        final a = await concurrentA;
        final same = await concurrentSame;
        final b = await concurrentB;
        expect(a, isNotNull);
        expect(same, a);
        expect(b, isNotNull);
        expect(downloads, 4);

        // Error responses return null and leave no partial file.
        final failed = await cache.load(
          hubScope: 'hub-a',
          attachmentId: 'att-fail',
          uri: Uri.parse(
            'https://hub.example.test/attachments/att-fail?token=fail',
          ),
        );
        expect(failed, isNull);
        expect(
          await cache.fileFor(hubScope: 'hub-a', attachmentId: 'att-fail'),
          isNull,
        );

        // 6-byte writes with 10-byte budget: oldest file is pruned.
        final pruneCache = AttachmentImageCache(
          directory: dir,
          maxBytes: 10,
          downloader: (uri, headers) async =>
              Uint8List.fromList(List<int>.filled(6, 7)),
        );
        await pruneCache.load(
          hubScope: 'prune-hub',
          attachmentId: 'old',
          uri: Uri.parse('https://hub.example.test/attachments/old'),
        );
        await Future<void>.delayed(const Duration(milliseconds: 25));
        await pruneCache.load(
          hubScope: 'prune-hub',
          attachmentId: 'new',
          uri: Uri.parse('https://hub.example.test/attachments/new'),
        );
        expect(
          await pruneCache.fileFor(hubScope: 'prune-hub', attachmentId: 'old'),
          isNull,
        );
        expect(
          await pruneCache.fileFor(hubScope: 'prune-hub', attachmentId: 'new'),
          isNotNull,
        );
      },
    );

    test('default cache is disabled safely under flutter test', () async {
      final bytes = await AttachmentImageCache.instance.load(
        hubScope: 'hub-a',
        attachmentId: 'att-1',
        uri: Uri.parse('https://hub.example.test/attachments/att-1'),
      );
      expect(bytes, isNull);
    });
  });

  group('HubBot settings OAuth poll cap', () {
    test('hard cap is 300 polls and helper stops at/after cap', () {
      expect(HubBotSettingsSheet.maxAuthPollAttempts, 300);
      expect(HubBotSettingsSheet.hasReachedAuthPollCap(299), isFalse);
      expect(HubBotSettingsSheet.hasReachedAuthPollCap(300), isTrue);
      expect(HubBotSettingsSheet.hasReachedAuthPollCap(301), isTrue);
    });
  });
}
