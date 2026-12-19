import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:peers_bridge_mobile/screens/hubs_tab.dart';

Future<void> openManageHubsTab(WidgetTester tester) async {
  var hubsSegment = find.byKey(const Key('manage-segment-hubs-btn'));
  if (hubsSegment.evaluate().isEmpty) {
    final manageIcon = find.byIcon(Icons.smart_toy_outlined);
    if (manageIcon.evaluate().isNotEmpty) {
      await tester.tap(manageIcon.first);
    } else {
      final manageEn = find.text('Manage');
      await tester.tap(
        manageEn.evaluate().isNotEmpty ? manageEn : find.text('봇·설정'),
      );
    }
    await tester.pumpAndSettle();
  }
  hubsSegment = find.byKey(const Key('manage-segment-hubs-btn'));
  if (hubsSegment.evaluate().isNotEmpty) {
    await tester.tap(hubsSegment);
    await tester.pumpAndSettle();
  }
}

Finder hubsVerticalScrollable() => find
    .descendant(of: find.byType(HubsTab), matching: find.byType(Scrollable))
    .first;

Future<void> revealHubsWorkspaceKey(WidgetTester tester, Key key) async {
  final target = find.byKey(key);
  final scrollable = hubsVerticalScrollable();

  if (target.evaluate().isEmpty) {
    for (var i = 0; i < 80 && target.evaluate().isEmpty; i++) {
      await tester.drag(scrollable, const Offset(0, -220));
      await tester.pump(const Duration(milliseconds: 50));
    }
  }
  if (target.evaluate().isEmpty) {
    for (var i = 0; i < 80 && target.evaluate().isEmpty; i++) {
      await tester.drag(scrollable, const Offset(0, 220));
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  expect(target, findsOneWidget);
  await tester.ensureVisible(target);
  await tester.pumpAndSettle();
}

Future<void> tapHubsWorkspaceKey(WidgetTester tester, Key key) async {
  await openManageHubsTab(tester);
  await revealHubsWorkspaceKey(tester, key);
  await tester.tap(find.byKey(key));
  await tester.pumpAndSettle();
}
