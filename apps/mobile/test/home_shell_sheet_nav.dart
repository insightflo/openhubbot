import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:peers_bridge_mobile/screens/hubs_tab.dart';

/// Opens the Manage tab, which renders [HubsTab] directly (the retired
/// `봇 | 허브·설정` top segment switcher no longer exists).
Future<void> openManageHubsTab(WidgetTester tester) async {
  expect(
    find.byKey(const Key('manage-segment-hubs-btn')),
    findsNothing,
    reason: 'The top Bots|Hubs segment switcher must be gone.',
  );
  expect(find.byKey(const Key('manage-segment-bots-btn')), findsNothing);

  int? activeIndex;
  final bar = find.byType(NavigationBar);
  if (bar.evaluate().isNotEmpty) {
    activeIndex = tester.widget<NavigationBar>(bar).selectedIndex;
  } else {
    final rail = find.byType(NavigationRail);
    if (rail.evaluate().isNotEmpty) {
      activeIndex = tester.widget<NavigationRail>(rail).selectedIndex;
    }
  }

  if (activeIndex != 2) {
    final manageIcon = find.byIcon(Icons.smart_toy_outlined);
    if (manageIcon.evaluate().isNotEmpty) {
      await tester.tap(manageIcon.first);
    } else {
      final navScope = bar.evaluate().isNotEmpty
          ? bar
          : find.byType(NavigationRail);
      final manageEn = find.descendant(
        of: navScope,
        matching: find.text('Manage'),
      );
      await tester.tap(
        manageEn.evaluate().isNotEmpty
            ? manageEn
            : find.descendant(of: navScope, matching: find.text('봇·설정')),
      );
    }
    await tester.pumpAndSettle();
  }

  final barAfter = find.byType(NavigationBar);
  if (barAfter.evaluate().isNotEmpty) {
    expect(tester.widget<NavigationBar>(barAfter).selectedIndex, 2);
  }
  expect(find.byType(HubsTab), findsOneWidget);
}

Finder hubsVerticalScrollable() => find
    .descendant(of: find.byType(HubsTab), matching: find.byType(Scrollable))
    .first;

/// Expands the collapsed 1-depth `hubs-advanced-settings-toggle` section when
/// HubsTab is mounted and no tucked card is built yet. Drags the lazy list
/// until the toggle row is built, then taps it. No-op when the section is
/// already expanded or the toggle is absent (older layouts / other tabs).
Future<void> expandHubsAdvancedSettings(WidgetTester tester) async {
  const probe = ValueKey('hubs-workspace-prefs-card');
  if (find.byKey(probe).evaluate().isNotEmpty) return;
  final toggle = find.byKey(const ValueKey('hubs-advanced-settings-toggle'));
  final scrollable = hubsVerticalScrollable();
  for (var i = 0; i < 80 && toggle.evaluate().isEmpty; i++) {
    await tester.drag(scrollable, const Offset(0, -220));
    await tester.pump(const Duration(milliseconds: 50));
  }
  if (toggle.evaluate().isEmpty) return;
  await tester.ensureVisible(toggle);
  await tester.pumpAndSettle();
  await tester.tap(toggle);
  await tester.pumpAndSettle();
}

Future<void> revealHubsWorkspaceKey(WidgetTester tester, Key key) async {
  final target = find.byKey(key);
  final scrollable = hubsVerticalScrollable();

  if (target.evaluate().isEmpty) {
    for (var i = 0; i < 80 && target.evaluate().isEmpty; i++) {
      await tester.drag(scrollable, const Offset(0, -220));
      await tester.pump(const Duration(milliseconds: 50));
    }
  }
  // Target may live inside the collapsed 1-depth advanced section.
  if (target.evaluate().isEmpty) {
    await expandHubsAdvancedSettings(tester);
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
