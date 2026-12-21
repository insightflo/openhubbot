import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

HumanApproval _approval({
  int id = 1,
  String sourceRoomId = '',
  String requesterId = 'krru4prd',
  int? relayMessageId,
}) => HumanApproval(
  id: id,
  requesterId: requesterId,
  requesterAlias: 'Krru',
  sourceRoomId: sourceRoomId,
  relayMessageId: relayMessageId,
  title: 'Deploy approval',
  createdAt: '2026-01-02T03:04:05Z',
);

/// Demo client whose approval list is fully controlled by the test, so the
/// banner and per-room counts only see the fixtures declared here.
class _FixedApprovalsDemoClient extends DemoHubApiClient {
  _FixedApprovalsDemoClient(this.fixed)
    : super(korean: true, replyDelay: Duration.zero);

  final List<HumanApproval> fixed;

  @override
  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async =>
      fixed;
}

/// Returns the id of a cached message in [roomId] to act as the relay message.
int _cachedMessageIdIn(HubController controller, String roomId) {
  final messages = controller.messagesForRoom(roomId);
  expect(messages, isNotEmpty);
  return messages.last.id;
}

Future<HubController> _controllerWith(List<HumanApproval> approvals) async {
  SharedPreferences.setMockInitialValues({});
  final client = _FixedApprovalsDemoClient(approvals);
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
  });
}
