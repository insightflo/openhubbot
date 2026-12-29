import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room/chat_room_notice_badges.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/hubbot_ops_sheet.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

HumanApproval _pendingApproval({
  int id = 77,
  String requesterId = 'hubbot',
  String sourceRoomId = 'direct:hubbot',
  String relayRoomId = 'direct:hubbot',
}) => HumanApproval(
  id: id,
  requesterId: requesterId,
  requesterAlias: requesterId == 'hubbot' ? '허브봇' : 'Scout',
  sourceRoomId: sourceRoomId,
  relayRoomId: relayRoomId,
  title: '승인 테스트 요청',
  createdAt: '2026-12-29T03:00:00Z',
);

class _NoticeDemoClient extends DemoHubApiClient {
  _NoticeDemoClient({
    required this.needsYouCount,
    required this.approvals,
  }) : super(korean: true, replyDelay: Duration.zero);

  final int needsYouCount;
  final List<HumanApproval> approvals;

  HubBotInfo _patchHubBot(HubBotInfo base) => HubBotInfo(
    id: base.id,
    name: base.name,
    displayName: base.displayName,
    kind: base.kind,
    isBuiltin: base.isBuiltin,
    online: true,
    status: 'online',
    roomId: base.roomId,
    mode: 'autonomous',
    model: base.model,
    provider: base.provider,
    configured: base.configured,
    needsYouCount: needsYouCount,
    avatarId: base.avatarId,
    avatarColor: base.avatarColor,
  );

  @override
  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async =>
      approvals;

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
      approvals: List<HumanApproval>.unmodifiable(approvals),
      pendingApprovalsCount: approvals.where((a) => a.isPending).length,
      hubbot: snap.hubbot != null ? _patchHubBot(snap.hubbot!) : null,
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
          final hubbotMap = data['hubbot'] is Map<String, dynamic>
              ? <String, dynamic>{
                  ...(data['hubbot'] as Map<String, dynamic>),
                  'needs_you_count': needsYouCount,
                  'mode': 'autonomous',
                  'online': true,
                }
              : data['hubbot'];
          return SseEvent(
            event: event.event,
            data: jsonEncode(<String, dynamic>{
              ...data,
              'hubbot': hubbotMap,
              'approvals': approvals.map((a) => a.toJson()).toList(),
              'pending_approvals_count': approvals
                  .where((a) => a.isPending)
                  .length,
            }),
            id: event.id,
          );
        });
  }
}

Future<HubController> _createController({
  required int needsYouCount,
  required List<HumanApproval> approvals,
}) async {
  SharedPreferences.setMockInitialValues(<String, Object>{
    'peers_bridge.language.v1': 'ko',
  });
  final client = _NoticeDemoClient(
    needsYouCount: needsYouCount,
    approvals: approvals,
  );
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

double _contrastRatio(Color a, Color b) {
  final l1 = a.computeLuminance();
  final l2 = b.computeLuminance();
  final hi = math.max(l1, l2);
  final lo = math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<void> pumpRoom(
    WidgetTester tester, {
    required HubController controller,
    required String roomId,
    required Size size,
    required double textScale,
    ThemeMode themeMode = ThemeMode.light,
  }) async {
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });
    await tester.pumpWidget(
      MaterialApp(
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: themeMode,
        home: MediaQuery(
          data: MediaQueryData(
            size: size,
            textScaler: TextScaler.linear(textScale),
          ),
          child: ChatRoomScreen(controller: controller, roomId: roomId),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  group('ChatRoomNoticeBadges', () {
    testWidgets(
      'removes both stacked banners so message list keeps full vertical height',
      (tester) async {
        final controller = await _createController(
          needsYouCount: 1,
          approvals: [_pendingApproval()],
        );
        await pumpRoom(
          tester,
          controller: controller,
          roomId: 'direct:hubbot',
          size: const Size(412, 915),
          textScale: 1.0,
        );

        expect(
          find.byKey(const ValueKey('chat-hubbot-needs-you-banner')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('room-pending-approvals-bar')),
          findsNothing,
        );

        final appBarBottom = tester.getBottomLeft(find.byType(AppBar)).dy;
        final listTop = tester.getTopLeft(find.byType(ListView).first).dy;
        expect(
          listTop,
          closeTo(appBarBottom, 1.0),
          reason: 'No stacked notice banner should sit below the AppBar',
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'shows two tappable pills on 412x915 @ 1.0x and routes each to its detail view',
      (tester) async {
        final controller = await _createController(
          needsYouCount: 2,
          approvals: [_pendingApproval(id: 88)],
        );
        await pumpRoom(
          tester,
          controller: controller,
          roomId: 'direct:hubbot',
          size: const Size(412, 915),
          textScale: 1.0,
        );

        final needsBadge = find.byKey(ChatRoomNoticeBadges.needsYouBadgeKey);
        final approvalsBadge = find.byKey(
          ChatRoomNoticeBadges.pendingApprovalsBadgeKey,
        );
        expect(needsBadge, findsOneWidget);
        expect(approvalsBadge, findsOneWidget);
        expect(
          find.descendant(of: needsBadge, matching: find.text('2')),
          findsOneWidget,
        );
        expect(
          find.descendant(of: approvalsBadge, matching: find.text('1')),
          findsOneWidget,
        );

        await tester.tap(needsBadge);
        await tester.pumpAndSettle();
        expect(find.byType(HubBotOpsSheet), findsOneWidget);
        Navigator.of(tester.element(find.byType(HubBotOpsSheet))).pop();
        await tester.pumpAndSettle();

        await tester.tap(approvalsBadge);
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('focused-approval-sheet-88')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      '360x640 @ 1.3x light & dark has zero overflow and both actions reachable',
      (tester) async {
        final overflowErrors = <FlutterErrorDetails>[];
        final prev = FlutterError.onError;
        FlutterError.onError = (details) {
          if (details.exceptionAsString().contains('overflowed')) {
            overflowErrors.add(details);
          }
          prev?.call(details);
        };
        addTearDown(() => FlutterError.onError = prev);

        final controller = await _createController(
          needsYouCount: 1,
          approvals: [_pendingApproval(id: 91)],
        );

        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          await pumpRoom(
            tester,
            controller: controller,
            roomId: 'direct:hubbot',
            size: const Size(360, 640),
            textScale: 1.3,
            themeMode: mode,
          );

          expect(
            find.byKey(const ValueKey('chat-hubbot-needs-you-banner')),
            findsNothing,
          );
          expect(
            find.byKey(const ValueKey('room-pending-approvals-bar')),
            findsNothing,
          );

          final titleParagraph = tester.renderObject<RenderParagraph>(
            find.byKey(const ValueKey('chat-appbar-room-title')),
          );
          expect(titleParagraph.didExceedMaxLines, isFalse);

          final summaryBadge = find.byKey(ChatRoomNoticeBadges.summaryBadgeKey);
          final needsBadge = find.byKey(ChatRoomNoticeBadges.needsYouBadgeKey);
          final approvalsBadge = find.byKey(
            ChatRoomNoticeBadges.pendingApprovalsBadgeKey,
          );

          if (summaryBadge.evaluate().isNotEmpty) {
            expect(
              find.descendant(of: summaryBadge, matching: find.text('2')),
              findsOneWidget,
            );
            await tester.tap(summaryBadge);
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('chat-notice-summary-sheet')),
              findsOneWidget,
            );
            await tester.tap(
              find.byKey(const ValueKey('chat-notice-summary-needs-you-row')),
            );
            await tester.pumpAndSettle();
            expect(find.byType(HubBotOpsSheet), findsOneWidget);
            Navigator.of(tester.element(find.byType(HubBotOpsSheet))).pop();
            await tester.pumpAndSettle();

            await tester.tap(summaryBadge);
            await tester.pumpAndSettle();
            await tester.tap(
              find.byKey(const ValueKey('chat-notice-summary-approvals-row')),
            );
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('focused-approval-sheet-91')),
              findsOneWidget,
            );
            Navigator.of(
              tester.element(
                find.byKey(const ValueKey('focused-approval-sheet-91')),
              ),
            ).pop();
            await tester.pumpAndSettle();
          } else {
            expect(needsBadge, findsOneWidget);
            expect(approvalsBadge, findsOneWidget);
          }

          expect(tester.takeException(), isNull);
        }

        expect(overflowErrors, isEmpty);
      },
    );

    testWidgets(
      'direct bot room pending-approval badge opens approval sheet instead of bot inspector',
      (tester) async {
        final controller = await _createController(
          needsYouCount: 0,
          approvals: [
            _pendingApproval(
              id: 77,
              requesterId: 'scout',
              sourceRoomId: 'direct:scout',
              relayRoomId: 'direct:scout',
            ),
          ],
        );
        await pumpRoom(
          tester,
          controller: controller,
          roomId: 'direct:scout',
          size: const Size(360, 640),
          textScale: 1.3,
        );

        final approvalsBadge = find.byKey(
          ChatRoomNoticeBadges.pendingApprovalsBadgeKey,
        );
        final inspectorTrigger = find.byKey(
          const ValueKey('chat-appbar-bot-inspector-trigger'),
        );
        expect(approvalsBadge, findsOneWidget);
        expect(inspectorTrigger, findsOneWidget);
        expect(
          find.descendant(of: inspectorTrigger, matching: approvalsBadge),
          findsNothing,
          reason: 'Notice badge must stay outside the Bot Inspector tap target',
        );
        expect(
          find.byKey(const ValueKey('room-pending-approvals-bar')),
          findsNothing,
        );

        await tester.tap(approvalsBadge);
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('focused-approval-sheet-77')),
          findsOneWidget,
        );
        Navigator.of(
          tester.element(find.byKey(const ValueKey('focused-approval-sheet-77'))),
        ).pop();
        await tester.pumpAndSettle();

        await tester.tap(inspectorTrigger);
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('chat-inspector-tab-ledger')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('hides all badges when both counts are zero', (tester) async {
      final controller = await _createController(
        needsYouCount: 0,
        approvals: const [],
      );
      await pumpRoom(
        tester,
        controller: controller,
        roomId: 'direct:hubbot',
        size: const Size(360, 640),
        textScale: 1.3,
      );

      expect(find.byKey(ChatRoomNoticeBadges.needsYouBadgeKey), findsNothing);
      expect(
        find.byKey(ChatRoomNoticeBadges.pendingApprovalsBadgeKey),
        findsNothing,
      );
      expect(find.byKey(ChatRoomNoticeBadges.summaryBadgeKey), findsNothing);
    });

    for (final (label, theme) in [
      ('light', buildLightTheme()),
      ('dark', buildDarkTheme()),
    ]) {
      testWidgets('meets WCAG AA contrast in $label theme', (tester) async {
        await tester.pumpWidget(
          MaterialApp(
            theme: theme,
            home: Scaffold(
              body: ChatRoomNoticeBadges(
                strings: const AppStrings(isEnglish: false),
                needsYouCount: 1,
                pendingApprovalsCount: 0,
                onOpenNeedsYou: () {},
              ),
            ),
          ),
        );
        final badge = find.byKey(ChatRoomNoticeBadges.needsYouBadgeKey);
        final container = tester.widget<Container>(
          find.descendant(of: badge, matching: find.byType(Container)).first,
        );
        final bg = (container.decoration! as BoxDecoration).color!;
        final text = tester.widget<Text>(
          find.descendant(of: badge, matching: find.text('1')),
        );
        final fg = text.style!.color!;
        expect(
          _contrastRatio(fg, bg),
          greaterThanOrEqualTo(4.5),
          reason: '$label badge text contrast must meet WCAG AA',
        );
      });
    }
  });
}
