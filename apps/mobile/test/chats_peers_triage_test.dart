import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

Future<HubController> _createTriageController({
  bool includeTaskRoom = true,
  bool includeOfflineBot = true,
  Map<String, Object> initialPrefs = const {},
}) async {
  SharedPreferences.setMockInitialValues(initialPrefs);
  final mock = MockClient((req) async {
    final path = req.url.path;
    if (path.endsWith('/api/snapshot')) {
      return http.Response(
        jsonEncode({
          'peers': [
            {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
            {
              'id': 'host1',
              'alias': 'MacStudio',
              'kind': 'openbot-host',
              'role': 'host',
              'status': 'online',
            },
            {
              'id': 'bot_approval',
              'alias': 'DeployBot',
              'role': 'devops',
              'status': 'online',
              'host_id': 'host1',
              'host_alias': 'MacStudio',
            },
            {
              'id': 'bot_waiting',
              'alias': 'ReviewBot',
              'role': 'qa',
              'status': 'online',
              'activity': 'waiting',
              'undelivered_count': 2,
            },
            {
              'id': 'bot_unread',
              'alias': 'AnalystBot',
              'role': 'research',
              'status': 'online',
            },
            if (includeOfflineBot)
              {
                'id': 'bot_quiet',
                'alias': 'ArchiveBot',
                'role': 'ops',
                'status': 'offline',
              },
          ],
          'rooms': [
            {
              'id': 'grp:release',
              'name': 'Release War Room',
              'members': ['me1', 'bot_approval', 'bot_waiting'],
              'bot_relay': false,
            },
            if (includeTaskRoom)
              {
                'id': 'task:77',
                'name': 'Fix CI Pipeline',
                'members': ['me1', 'bot_waiting'],
                'bot_relay': false,
              },
          ],
          'recent_messages': [
            // Quiet room has a high message id, sent by me -> should STILL sort BELOW Needs-You rooms!
            {
              'id': 900,
              'from_id': 'me1',
              'from_alias': 'CEO',
              'to_id': 'bot_quiet',
              'room_id': 'direct:bot_quiet',
              'text': 'Archived weekly backup summary',
              'sent_at': '2026-12-08T01:00:00Z',
              'delivered': true,
            },
            // Unread room: undelivered message from bot_unread to me
            {
              'id': 110,
              'from_id': 'bot_unread',
              'from_alias': 'AnalystBot',
              'to_id': 'me1',
              'room_id': 'direct:bot_unread',
              'text': 'Quarterly metrics ready for review',
              'sent_at': '2026-12-08T01:05:00Z',
              'delivered': false,
            },
            // Waiting room (activity=waiting + latest message from me so priority is waiting=2)
            {
              'id': 105,
              'from_id': 'me1',
              'from_alias': 'CEO',
              'to_id': 'bot_waiting',
              'room_id': 'direct:bot_waiting',
              'text': 'Check staging logs',
              'sent_at': '2026-12-08T01:04:00Z',
              'delivered': true,
            },
            // Approval room has lowest message id, but pending approval -> priority 3 (top!)
            {
              'id': 101,
              'from_id': 'me1',
              'from_alias': 'CEO',
              'to_id': 'bot_approval',
              'room_id': 'direct:bot_approval',
              'text': 'Deploy v2.1 to production',
              'sent_at': '2026-12-08T01:01:00Z',
              'delivered': true,
            },
            {
              'id': 102,
              'from_id': 'me1',
              'from_alias': 'CEO',
              'to_id': 'grp:release',
              'room_id': 'grp:release',
              'text': 'Launch checklist',
              'sent_at': '2026-12-08T01:02:00Z',
              'delivered': true,
            },
          ],
          'tasks': [
            {
              'id': 77,
              'title': 'Fix CI Pipeline',
              'status': 'review',
              'priority': 'high',
              'assignees': ['bot_waiting'],
              'room_id': 'task:77',
            },
          ],
          'task_counts': {'review': 1},
          'approvals': [
            {
              'id': 42,
              'requester_id': 'bot_approval',
              'requester_alias': 'DeployBot',
              'target_human_id': 'me1',
              'source_room_id': 'direct:bot_approval',
              'source_room_label': 'DeployBot',
              'title': 'Approve prod rollout',
              'summary': 'Production deployment requires sign-off.',
              'status': 'pending',
              'created_at': '2026-12-08T01:06:00Z',
            },
          ],
        }),
        200,
        headers: {'content-type': 'application/json'},
      );
    }
    if (path.endsWith('/api/approvals')) {
      return http.Response(
        jsonEncode({
          'approvals': [
            {
              'id': 42,
              'requester_id': 'bot_approval',
              'requester_alias': 'DeployBot',
              'target_human_id': 'me1',
              'source_room_id': 'direct:bot_approval',
              'source_room_label': 'DeployBot',
              'title': 'Approve prod rollout',
              'summary': 'Production deployment requires sign-off.',
              'status': 'pending',
              'created_at': '2026-12-08T01:06:00Z',
            },
          ],
        }),
        200,
        headers: {'content-type': 'application/json'},
      );
    }
    return http.Response(
      '{}',
      200,
      headers: {'content-type': 'application/json'},
    );
  });

  final controller = HubController(
    enableNotifications: false,
    clientFactory: (profile) => HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    ),
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: 'tok',
    name: 'Triage Hub',
  );
  return controller;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Issue #10 — ChatsTab triage, search & filter chips', () {
    testWidgets(
      'Needs-You rows sort Pending Approval > Review Task > Waiting/Unanswered > Unread above quiet rooms',
      (tester) async {
        final controller = await _createTriageController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatsTab(controller: controller),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 50));

        expect(
          find.byKey(const ValueKey('chats-needs-you-header')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chats-quick-approval-card')),
          findsNothing,
          reason:
              'the bulky top quick-attention card is replaced by row badges',
        );

        final approvalRow = find.byKey(
          const ValueKey('chat-room-row-direct:bot_approval'),
        );
        final reviewRow = find.byKey(const ValueKey('task-topic-row-task:77'));
        final waitingRow = find.byKey(
          const ValueKey('chat-room-row-direct:bot_waiting'),
        );
        final unreadRow = find.byKey(
          const ValueKey('chat-room-row-direct:bot_unread'),
        );

        for (final row in [approvalRow, reviewRow, waitingRow]) {
          expect(row, findsOneWidget);
        }
        for (final roomId in const [
          'direct:bot_approval',
          'task:77',
          'direct:bot_waiting',
        ]) {
          expect(
            find.byKey(ValueKey('chat-needs-you-badge-$roomId')),
            findsOneWidget,
            reason: '$roomId should carry its own 확인 필요 pill',
          );
        }

        // Verify deterministic vertical ordering below pinned 'all'/'history':
        // approval -> review -> waiting -> unread, all above ArchiveBot (quiet
        // even though it has the newest message id 900).
        final approvalY = tester.getTopLeft(approvalRow).dy;
        final reviewY = tester.getTopLeft(reviewRow).dy;
        final waitingY = tester.getTopLeft(waitingRow).dy;
        final unreadY = tester.getTopLeft(unreadRow).dy;

        expect(approvalY, lessThan(reviewY));
        expect(reviewY, lessThan(waitingY));
        expect(waitingY, lessThan(unreadY));

        // Scroll to confirm ArchiveBot (quiet room) is positioned strictly below Needs-You rooms.
        final listView = find.byType(ListView).last;
        await tester.scrollUntilVisible(
          find.byKey(const ValueKey('chat-room-row-direct:bot_quiet')),
          120,
          scrollable: find.descendant(
            of: listView,
            matching: find.byType(Scrollable),
          ),
        );
        expect(
          find.byKey(const ValueKey('chat-room-row-direct:bot_quiet')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'Needs You and Unread headers separate approval, review, waiting, unread, and quiet rows in order',
      (tester) async {
        tester.view.physicalSize = const Size(420, 1200);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final controller = await _createTriageController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatsTab(controller: controller),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 50));

        final needsYouHeader = find.byKey(
          const ValueKey('chats-needs-you-header'),
        );
        final unreadHeader = find.byKey(const ValueKey('chats-unread-header'));
        expect(needsYouHeader, findsOneWidget);
        expect(unreadHeader, findsOneWidget);
        expect(tester.getSize(unreadHeader).height, lessThanOrEqualTo(24.0));

        final approvalY = tester
            .getTopLeft(
              find.byKey(const ValueKey('chat-room-row-direct:bot_approval')),
            )
            .dy;
        final reviewY = tester
            .getTopLeft(find.byKey(const ValueKey('task-topic-row-task:77')))
            .dy;
        final waitingY = tester
            .getTopLeft(
              find.byKey(const ValueKey('chat-room-row-direct:bot_waiting')),
            )
            .dy;
        final unreadHeaderY = tester.getTopLeft(unreadHeader).dy;
        final unreadY = tester
            .getTopLeft(
              find.byKey(const ValueKey('chat-room-row-direct:bot_unread')),
            )
            .dy;
        final quietY = tester
            .getTopLeft(
              find.byKey(const ValueKey('chat-room-row-direct:bot_quiet')),
            )
            .dy;

        expect(approvalY, lessThan(reviewY));
        expect(reviewY, lessThan(waitingY));
        expect(waitingY, lessThan(unreadHeaderY));
        expect(unreadHeaderY, lessThan(unreadY));
        expect(unreadY, lessThan(quietY));
      },
    );

    testWidgets(
      'Pinned unread room keeps subtle tint, bold title, and badge without extra controls',
      (tester) async {
        final controller = await _createTriageController(
          initialPrefs: {
            'peers_bridge.pinnedRooms': ['direct:bot_unread'],
          },
        );
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatsTab(controller: controller),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pump();

        final rowFinder = find.byKey(
          const ValueKey('chat-room-row-direct:bot_unread'),
        );
        expect(
          find.byKey(const ValueKey('chats-pinned-header')),
          findsOneWidget,
        );
        expect(rowFinder, findsOneWidget);
        expect(
          find.byKey(const ValueKey('chat-pinned-badge-direct:bot_unread')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chat-unread-badge-direct:bot_unread')),
          findsOneWidget,
        );

        final inkFinder = find.descendant(
          of: rowFinder,
          matching: find.byType(Ink),
        );
        expect(inkFinder, findsWidgets);
        final ink = tester.widget<Ink>(inkFinder.first);
        final decoration = ink.decoration;
        expect(decoration, isA<BoxDecoration>());
        final boxDecoration = decoration! as BoxDecoration;
        expect(boxDecoration.color, isNotNull);
        expect(boxDecoration.color!.a, greaterThan(0.0));
        expect(boxDecoration.border, isNull);

        final title = tester.widget<Text>(
          find.descendant(of: rowFinder, matching: find.text('AnalystBot')),
        );
        expect(title.style?.fontWeight, FontWeight.w800);
        expect(
          find.descendant(of: rowFinder, matching: find.byType(InkWell)),
          findsNothing,
        );
      },
    );

    testWidgets(
      'borderless high-density room rows use indented hairlines without overflow at 360x640 @ 1.3x',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        for (final theme in [buildLightTheme(), buildDarkTheme()]) {
          final controller = await _createTriageController();
          addTearDown(controller.dispose);

          await tester.pumpWidget(
            MaterialApp(
              key: ValueKey(theme.brightness),
              theme: theme,
              builder: (context, child) => MediaQuery(
                data: MediaQuery.of(
                  context,
                ).copyWith(textScaler: const TextScaler.linear(1.3)),
                child: child!,
              ),
              home: ChatsTab(controller: controller),
            ),
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 50));
          expect(tester.takeException(), isNull);

          final approvalRow = find.byKey(
            const ValueKey('chat-room-row-direct:bot_approval'),
          );
          final reviewRow = find.byKey(
            const ValueKey('task-topic-row-task:77'),
          );
          final waitingRow = find.byKey(
            const ValueKey('chat-room-row-direct:bot_waiting'),
          );
          final chatList = find.byType(ListView).last;
          await tester.scrollUntilVisible(
            approvalRow,
            120,
            scrollable: find.descendant(
              of: chatList,
              matching: find.byType(Scrollable),
            ),
          );
          await tester.pump();
          expect(approvalRow, findsOneWidget);
          expect(reviewRow, findsOneWidget);
          expect(waitingRow, findsOneWidget);
          expect(tester.getSize(approvalRow).height, greaterThanOrEqualTo(48));
          expect(tester.getSize(reviewRow).height, greaterThanOrEqualTo(48));
          expect(tester.getSize(waitingRow).height, greaterThanOrEqualTo(48));

          final approvalInk = tester.widget<Ink>(
            find.descendant(of: approvalRow, matching: find.byType(Ink)).first,
          );
          expect(approvalInk.decoration, isNull);

          final approvalRect = tester.getRect(approvalRow);
          final reviewRect = tester.getRect(reviewRow);
          var hasIndentedHairlineBetweenRows = false;
          for (final element in find.byType(Divider).evaluate()) {
            final divider = element.widget as Divider;
            if (divider.height != 0.6 ||
                divider.thickness != 0.6 ||
                divider.indent != 79 ||
                divider.endIndent != 16) {
              continue;
            }
            final render = element.renderObject;
            if (render is! RenderBox || !render.hasSize) {
              continue;
            }
            final rect = render.localToGlobal(Offset.zero) & render.size;
            if ((rect.top - approvalRect.bottom).abs() <= 1.0 &&
                (reviewRect.top - rect.bottom).abs() <= 1.0) {
              hasIndentedHairlineBetweenRows = true;
              break;
            }
          }
          expect(hasIndentedHairlineBetweenRows, isTrue);
          expect(tester.takeException(), isNull);
        }
      },
    );

    testWidgets(
      'ChatsTab hides duplicate fixed search field, supports quick filter chips, and 1-tap Reset filters empty state',
      (tester) async {
        final controller = await _createTriageController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: ChatsTab(controller: controller),
          ),
        );
        await tester.pump();

        // Duplicate fixed search field is removed (Global Search lives in AppBar).
        expect(find.byKey(const Key('chats-search-field')), findsNothing);

        // Filter chip: Groups
        await tester.tap(find.byKey(const ValueKey('chats-filter-groups')));
        await tester.pump();
        expect(
          find.byKey(const ValueKey('chat-room-row-grp:release')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chat-room-row-direct:bot_quiet')),
          findsNothing,
        );

        // Filter chip: Tasks
        await tester.tap(find.byKey(const ValueKey('chats-filter-tasks')));
        await tester.pump();
        expect(
          find.byKey(const ValueKey('task-topic-row-task:77')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chat-room-row-grp:release')),
          findsNothing,
        );

        // Filter chip: Needs You
        await tester.tap(find.byKey(const ValueKey('chats-filter-needs_you')));
        await tester.pump();
        expect(
          find.byKey(const ValueKey('chat-room-row-direct:bot_approval')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chat-room-row-direct:bot_quiet')),
          findsNothing,
        );

        // Filter-only empty state -> Reset filters restores all rooms.
        final emptyTasksController = await _createTriageController(
          includeTaskRoom: false,
        );
        addTearDown(emptyTasksController.dispose);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: ChatsTab(
              key: const ValueKey('chats-empty-tasks'),
              controller: emptyTasksController,
            ),
          ),
        );
        await tester.pump();

        await tester.tap(find.byKey(const ValueKey('chats-filter-tasks')));
        await tester.pump();

        final resetBtn = find.byKey(const ValueKey('chats-reset-filters-btn'));
        expect(resetBtn, findsOneWidget);

        await tester.tap(resetBtn);
        await tester.pump();
        // Reset restores every real room; the retired 'all' broadcast room
        // stays out of the mobile list while the pinned history row returns.
        expect(find.byKey(const ValueKey('chat-room-row-all')), findsNothing);
        expect(
          find.byKey(const ValueKey('chat-room-row-history')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chat-room-row-grp:release')),
          findsOneWidget,
        );
      },
    );
  });

  group(
    'Issue #10 — PeersTab tappable metric filters & Global Search host match',
    () {
      testWidgets(
        'PeersTab hides duplicate fixed search field, toggles metric filters, and resets filter-only empty state',
        (tester) async {
          final controller = await _createTriageController();
          addTearDown(controller.dispose);

          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              home: PeersTab(controller: controller),
            ),
          );
          await tester.pumpAndSettle();

          // Duplicate fixed search field is removed.
          expect(find.byKey(const Key('peers-search-field')), findsNothing);

          // Tap OFF metric -> only offline ArchiveBot visible
          await tester.tap(find.byKey(const ValueKey('peers-metric-offline')));
          await tester.pumpAndSettle();
          expect(find.text('ArchiveBot'), findsOneWidget);
          expect(find.text('DeployBot'), findsNothing);

          // Tapping active OFF metric again resets to TOTAL
          await tester.tap(find.byKey(const ValueKey('peers-metric-offline')));
          await tester.pumpAndSettle();
          expect(find.text('DeployBot'), findsOneWidget);

          // Tap QUEUED metric -> only ReviewBot (undelivered_count = 2)
          await tester.tap(find.byKey(const ValueKey('peers-metric-queued')));
          await tester.pumpAndSettle();
          expect(find.text('ReviewBot'), findsOneWidget);
          expect(find.text('DeployBot'), findsNothing);

          // Tap WORK metric -> ReviewBot (activity=waiting)
          await tester.tap(find.byKey(const ValueKey('peers-metric-working')));
          await tester.pumpAndSettle();
          expect(find.text('ReviewBot'), findsOneWidget);
          expect(find.text('AnalystBot'), findsNothing);

          // Tap TOTAL metric -> resets
          await tester.tap(find.byKey(const ValueKey('peers-metric-total')));
          await tester.pumpAndSettle();
          expect(find.text('DeployBot'), findsOneWidget);

          // Filter-only empty state on PeersTab (no offline bots -> tap OFF -> Reset filters).
          final noOfflineController = await _createTriageController(
            includeOfflineBot: false,
          );
          addTearDown(noOfflineController.dispose);
          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              home: PeersTab(
                key: const ValueKey('peers-no-offline'),
                controller: noOfflineController,
              ),
            ),
          );
          await tester.pumpAndSettle();

          await tester.tap(find.byKey(const ValueKey('peers-metric-offline')));
          await tester.pumpAndSettle();
          expect(
            find.byKey(const ValueKey('peers-reset-filters-btn')),
            findsOneWidget,
          );
          await tester.tap(
            find.byKey(const ValueKey('peers-reset-filters-btn')),
          );
          await tester.pumpAndSettle();
          expect(find.text('ReviewBot'), findsOneWidget);
        },
      );

      testWidgets(
        'PeersTab queued metric counts waiting bots instead of queued messages',
        (tester) async {
          final controller = await _createTriageController();
          addTearDown(controller.dispose);

          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              home: PeersTab(controller: controller),
            ),
          );
          await tester.pumpAndSettle();

          final queuedMetric = find.byKey(
            const ValueKey('peers-metric-queued'),
          );
          expect(
            find.descendant(of: queuedMetric, matching: find.text('1')),
            findsOneWidget,
          );
          expect(
            find.descendant(of: queuedMetric, matching: find.text('2')),
            findsNothing,
          );

          await tester.tap(queuedMetric);
          await tester.pumpAndSettle();

          final visiblePeerRowCount = tester
              .widgetList(
                find.byWidgetPredicate((widget) {
                  final key = widget.key;
                  return key is ValueKey<String> &&
                      key.value.startsWith('peer-card-') &&
                      !key.value.startsWith('peer-card-avatar-');
                }),
              )
              .length;
          expect(visiblePeerRowCount, 1);
          expect(
            find.descendant(
              of: queuedMetric,
              matching: find.text('$visiblePeerRowCount'),
            ),
            findsOneWidget,
          );
          expect(find.text('ReviewBot'), findsOneWidget);
          expect(find.text('DeployBot'), findsNothing);
        },
      );

      testWidgets(
        'HomeShell Global Search matches bots by host label and hostId',
        (tester) async {
          final controller = await _createTriageController();
          addTearDown(controller.dispose);

          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              home: HomeShell(controller: controller),
            ),
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 250));

          await tester.tap(find.byKey(const Key('home-global-search-btn')));
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 350));
          expect(find.byKey(const Key('global-search-sheet')), findsOneWidget);

          await tester.enterText(
            find.byKey(const Key('global-search-input')),
            'MacStudio',
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 100));
          await tester.tap(
            find.byKey(const ValueKey('global-search-filter-bots')),
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 100));

          expect(
            find.byKey(const ValueKey('global-search-bot-bot_approval')),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('global-search-bot-bot_waiting')),
            findsNothing,
          );
        },
      );
    },
  );
}
