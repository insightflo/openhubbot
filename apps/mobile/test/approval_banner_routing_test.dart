import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/notification_service.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

import 'home_shell_sheet_nav.dart';

HumanApproval _approval({
  int id = 1,
  String sourceRoomId = '',
  String requesterId = 'krru4prd',
  int? sourceMessageId,
  int? relayMessageId,
  String? relayRoomId,
}) => HumanApproval(
  id: id,
  requesterId: requesterId,
  requesterAlias: 'Krru',
  sourceRoomId: sourceRoomId,
  sourceMessageId: sourceMessageId,
  relayMessageId: relayMessageId,
  relayRoomId: relayRoomId,
  title: 'Deploy approval',
  createdAt: '2026-01-02T03:04:05Z',
);

ChatMessage _fixtureMessage(
  int id,
  String roomId, {
  String text = 'fixture message',
}) => ChatMessage(
  id: id,
  fromId: 'scout',
  toId: 'me',
  roomId: roomId,
  text: text,
  sentAt: '2026-01-02T03:04:05Z',
  delivered: true,
);

/// Demo client whose approval list is fully controlled by the test, so the
/// banner and per-room counts only see the fixtures declared here.
class _FixedApprovalsDemoClient extends DemoHubApiClient {
  _FixedApprovalsDemoClient(
    this.fixed, {
    this.roomPages = const <String, List<ChatMessage>>{},
  }) : super(korean: true, replyDelay: Duration.zero);

  final List<HumanApproval> fixed;
  final Map<String, List<ChatMessage>> roomPages;

  @override
  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async =>
      fixed;


  @override
  Future<HubSnapshot> fetchSnapshot() async {
    final snap = await super.fetchSnapshot();
    return HubSnapshot(
      peers: snap.peers,
      recentMessages: snap.recentMessages,
      rooms: snap.rooms,
      tasks: snap.tasks,
      taskCounts: snap.taskCounts,
      autoTaskEnabled: snap.autoTaskEnabled,
      approvals: List<HumanApproval>.unmodifiable(fixed),
      pendingApprovalsCount: fixed.where((a) => a.isPending).length,
      hubbot: snap.hubbot,
      schedulesSummary: snap.schedulesSummary,
      eventSeq: snap.eventSeq,
    );
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    return super
        .connectSse(idleTimeout: idleTimeout, lastEventId: lastEventId)
        .map((event) {
          if (event.event != 'snapshot') return event;
          final data = event.jsonData;
          if (data == null) return event;
          final patched = <String, dynamic>{
            ...data,
            'approvals': fixed.map((a) => a.toJson()).toList(growable: false),
            'pending_approvals_count': fixed
                .where((a) => a.isPending)
                .length,
          };
          return SseEvent(
            event: event.event,
            data: jsonEncode(patched),
            id: event.id,
          );
        });
  }

  @override
  Future<MessagePage> fetchRoomMessages(
    String roomId, {
    int limit = 50,
    int? beforeId,
  }) async {
    final custom = roomPages[roomId];
    if (custom == null) {
      return super.fetchRoomMessages(roomId, limit: limit, beforeId: beforeId);
    }
    final ascending = [...custom]..sort((a, b) => a.id.compareTo(b.id));
    final filtered = beforeId == null
        ? ascending
        : ascending.where((m) => m.id < beforeId).toList();
    final safeLimit = limit <= 0 ? 50 : limit;
    final hasMore = filtered.length > safeLimit;
    final page = hasMore
        ? filtered.sublist(filtered.length - safeLimit)
        : filtered;
    return MessagePage(
      messages: List<ChatMessage>.unmodifiable(page),
      hasMore: hasMore,
      nextBeforeId: hasMore && page.isNotEmpty ? page.first.id : null,
    );
  }
}

/// Returns the id of a cached message in [roomId] to act as the relay message.
int _cachedMessageIdIn(HubController controller, String roomId) {
  final messages = controller.messagesForRoom(roomId);
  expect(messages, isNotEmpty);
  return messages.last.id;
}

Future<HubController> _controllerWith(
  List<HumanApproval> approvals, {
  Map<String, List<ChatMessage>> roomPages = const {},
}) async {
  SharedPreferences.setMockInitialValues({'peers_bridge.uiMode': 'advanced'});
  final client = _FixedApprovalsDemoClient(approvals, roomPages: roomPages);
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    clientFactory: (_) => client,
  );
  addTearDown(controller.dispose);
  await controller.init();
  await controller.enterDemoMode();
  await controller.refreshApprovals();
  return controller;
}

Future<void> _tapBannerAndExpectRoom(
  WidgetTester tester,
  HubController controller,
  String expectedRoomId,
) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: buildDarkTheme(),
      home: Scaffold(body: ChatsTab(controller: controller)),
    ),
  );
  await tester.pumpAndSettle();
  final banner = find.byKey(const ValueKey('chats-pending-approvals-banner'));
  expect(banner, findsOneWidget);
  await tester.tap(banner);
  await tester.pumpAndSettle();
  final room = tester.widget<ChatRoomScreen>(find.byType(ChatRoomScreen));
  expect(room.roomId, expectedRoomId);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('pendingApprovalCountForRoom routes via sourceRoomId', () {
    test('task source room counts for the task room only', () async {
      final controller = await _controllerWith([
        _approval(sourceRoomId: 'task:182'),
      ]);
      expect(controller.pendingApprovalCountForRoom('task:182'), 1);
      expect(controller.pendingApprovalCountForRoom('direct:krru4prd'), 0);
    });

    test('blank source room falls back to requester direct room', () async {
      final controller = await _controllerWith([_approval()]);
      expect(controller.pendingApprovalCountForRoom('direct:krru4prd'), 1);
    });

    test('group source room counts for the group room only', () async {
      final controller = await _controllerWith([
        _approval(sourceRoomId: 'grp:alpha'),
      ]);
      expect(controller.pendingApprovalCountForRoom('grp:alpha'), 1);
      expect(controller.pendingApprovalCountForRoom('direct:krru4prd'), 0);
    });
  });

  group('ChatsTab pending-approval banner routing', () {
    testWidgets('opens the approval source room', (tester) async {
      final controller = await _controllerWith([
        _approval(sourceRoomId: 'task:182'),
      ]);
      await _tapBannerAndExpectRoom(tester, controller, 'task:182');
    });

    testWidgets('falls back to the requester direct room', (tester) async {
      final controller = await _controllerWith([_approval()]);
      await _tapBannerAndExpectRoom(tester, controller, 'direct:krru4prd');
    });

    testWidgets('opens the room holding the cached relay message', (
      tester,
    ) async {
      final controller = await _controllerWith([]);
      final relayId = _cachedMessageIdIn(controller, 'direct:scout');
      final client = controller.client as _FixedApprovalsDemoClient;
      client.fixed.add(
        _approval(sourceRoomId: 'grp:launch', relayMessageId: relayId),
      );
      await controller.refreshApprovals();
      final approval = controller.pendingApprovals.single;
      expect(controller.resolveApprovalRoomId(approval), 'direct:scout');
      expect(controller.pendingApprovalCountForRoom('direct:scout'), 1);
      expect(controller.pendingApprovalCountForRoom('grp:launch'), 0);
      await _tapBannerAndExpectRoom(tester, controller, 'direct:scout');
    });

    testWidgets(
      'task approval routes via relayRoomId to task room, not requester direct',
      (tester) async {
        final controller = await _controllerWith([
          _approval(
            id: 9,
            sourceRoomId: 'direct:krru4prd',
            relayRoomId: 'task:182',
            relayMessageId: 424242,
          ),
        ]);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: Scaffold(body: ChatsTab(controller: controller)),
          ),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('chats-pending-approvals-banner')),
        );
        await tester.pumpAndSettle();
        final room = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(room.roomId, 'task:182');
        expect(room.initialApprovalId, 9);
        expect(room.initialHighlightMessageId, 424242);
        // The unreachable pending approval is surfaced as a focused sheet.
        expect(
          find.byKey(const ValueKey('focused-approval-sheet-9')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'single banner wires both ids and scrolls the approval card into view '
      'even with many newer messages below',
      (tester) async {
        const roomId = 'direct:scout';
        final messages = <ChatMessage>[
          _fixtureMessage(
            1000,
            roomId,
            text: '[승인요청 #41] Deploy approval fixture',
          ),
          for (var i = 1; i <= 80; i++)
            _fixtureMessage(1000 + i, roomId, text: 'newer message $i'),
        ];
        final controller = await _controllerWith(
          [
            _approval(
              id: 41,
              sourceRoomId: 'grp:launch',
              relayRoomId: roomId,
              relayMessageId: 1000,
            ),
          ],
          roomPages: {roomId: messages},
        );
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: Scaffold(body: ChatsTab(controller: controller)),
          ),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('chats-pending-approvals-banner')),
        );
        await tester.pumpAndSettle();
        final room = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(room.roomId, roomId);
        expect(room.initialApprovalId, 41);
        expect(room.initialHighlightMessageId, 1000);
        final card = find.byKey(const ValueKey('approval-card-41'));
        expect(card, findsOneWidget);
        final rect = tester.getRect(card);
        final viewHeight =
            tester.view.physicalSize.height / tester.view.devicePixelRatio;
        expect(rect.top, greaterThanOrEqualTo(0));
        expect(rect.bottom, lessThanOrEqualTo(viewHeight));
      },
    );
  });

  group('Issue #250 canonical approval room resolution', () {
    test('relayRoomId wins over sourceRoomId when relay message is uncached', () async {
      final controller = await _controllerWith([
        _approval(
          id: 7,
          sourceRoomId: 'direct:krru4prd',
          relayRoomId: 'task:182',
          relayMessageId: 999999,
        ),
      ]);
      final approval = controller.pendingApprovals.single;
      expect(controller.resolveApprovalRoomId(approval), 'task:182');
      expect(controller.pendingApprovalCountForRoom('task:182'), 1);
      expect(controller.pendingApprovalCountForRoom('direct:krru4prd'), 0);
    });

    test('resolveApprovalJumpMessageId prefers relayMessageId then source', () async {
      final controller = await _controllerWith([
        _approval(
          id: 8,
          sourceRoomId: 'task:182',
          sourceMessageId: 11,
          relayMessageId: 22,
        ),
      ]);
      final approval = controller.pendingApprovals.single;
      expect(controller.resolveApprovalJumpMessageId(approval), 22);
      final legacy = approval.copyWith(status: 'pending');
      expect(controller.resolveApprovalJumpMessageId(legacy), 22);
      final noRelay = _approval(
        id: 10,
        sourceRoomId: 'task:182',
        sourceMessageId: 33,
      );
      expect(controller.resolveApprovalJumpMessageId(noRelay), 33);
    });

    test('HumanApproval preserves relay_room_id through JSON and copyWith', () {
      final parsed = HumanApproval.fromJson({
        'id': 12,
        'requester_id': 'scout',
        'source_room_id': 'direct:scout',
        'relay_room_id': 'task:42',
        'title': 'Route me',
        'created_at': '2026-01-02T03:04:05Z',
      });
      expect(parsed.relayRoomId, 'task:42');
      expect(parsed.toJson()['relay_room_id'], 'task:42');
      expect(parsed.copyWith(status: 'approved').relayRoomId, 'task:42');
      final legacy = HumanApproval.fromJson({
        'id': 13,
        'requester_id': 'scout',
        'title': 'Legacy',
        'created_at': '2026-01-02T03:04:05Z',
      });
      expect(legacy.relayRoomId, isNull);
    });
  });

  group('Issue #249/#250 HomeShell approval targets', () {
    testWidgets(
      'Activity Center routes approval via relayRoomId and relayMessageId',
      (tester) async {
        final controller = await _controllerWith([
          _approval(
            id: 501,
            sourceRoomId: 'direct:krru4prd',
            sourceMessageId: 111,
            relayRoomId: 'task:182',
            relayMessageId: 424242,
          ),
        ]);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: HomeShell(controller: controller),
          ),
        );
        await tester.pumpAndSettle();
        await openManageHubsTab(tester);
        await tapHubsWorkspaceKey(tester, const Key('home-activity-btn'));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('activity-approval-501')),
          findsOneWidget,
        );
        await tester.tap(
          find.byKey(const ValueKey('activity-approval-501')),
        );
        await tester.pumpAndSettle();
        final room = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(room.roomId, 'task:182');
        expect(room.initialApprovalId, 501);
        expect(room.initialHighlightMessageId, 424242);
      },
    );

    testWidgets(
      'approval object link recomputes room and jump from relay fields',
      (tester) async {
        final controller = await _controllerWith([
          _approval(
            id: 502,
            sourceRoomId: 'direct:krru4prd',
            sourceMessageId: 111,
            relayRoomId: 'task:182',
            relayMessageId: 424242,
          ),
        ]);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: HomeShell(controller: controller),
          ),
        );
        await tester.pumpAndSettle();
        NotificationService.instance.dispatchTapForTest(
          '#object=approval:502',
        );
        await tester.pumpAndSettle();
        final room = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(room.roomId, 'task:182');
        expect(room.initialApprovalId, 502);
        expect(room.initialHighlightMessageId, 424242);
      },
    );
  });
}
