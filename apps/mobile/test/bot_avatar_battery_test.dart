import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/widgets/bot_avatar.dart';
import 'package:peers_bridge_mobile/widgets/typing_dots.dart';

const PeerInfo _idlePeer = PeerInfo(
  id: 'bot-codex',
  alias: 'Codex',
  status: 'online',
  activity: 'idle',
  avatarCharacter: 'codex',
);

const PeerInfo _workingPeer = PeerInfo(
  id: 'bot-spark',
  alias: 'Spark',
  status: 'online',
  activity: 'working',
  avatarCharacter: 'spark',
);

SlimeAvatarPainter _painterInside(WidgetTester tester, Key key) {
  final cpFinder = find.descendant(
    of: find.byKey(key),
    matching: find.byType(CustomPaint),
  );
  expect(cpFinder, findsOneWidget);
  final cp = tester.widget<CustomPaint>(cpFinder);
  return cp.painter! as SlimeAvatarPainter;
}

void main() {
  group('isBotActivelyEngaged activity gating', () {
    test('only live engagement activities count as active', () {
      expect(isBotActivelyEngaged(activity: 'idle', status: 'online'), isFalse);
      expect(
        isBotActivelyEngaged(activity: 'waiting', status: 'online'),
        isFalse,
      );
      expect(isBotActivelyEngaged(), isFalse);
      expect(isBotActivelyEngaged(activity: 'idle', status: 'offline'), isFalse);
      expect(
        isBotActivelyEngaged(activity: 'working', status: 'offline'),
        isFalse,
      );
      for (final activity in const [
        'busy',
        'working',
        'thinking',
        'listening',
        'speaking',
        ' WORKING ',
      ]) {
        expect(
          isBotActivelyEngaged(activity: activity, status: 'online'),
          isTrue,
          reason: activity,
        );
      }
      expect(isBotActivelyEngaged(activity: 'idle', status: 'busy'), isTrue);
    });
  });

  group('BotAvatar battery ticker gating', () {
    testWidgets(
      'idle message/list row BotAvatars never run a continuous ticker while a working bot does',
      (tester) async {
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  // Mirrors chat_room_timeline/chats_tab message-row usage:
                  // idle bots pass animate: false from the call site.
                  BotAvatarWidget(
                    key: const ValueKey('battery-idle-row-avatar'),
                    peer: _idlePeer,
                    isOffline: !_idlePeer.isOnline,
                    slimeState: resolveBotSlimeState(
                      status: _idlePeer.status,
                      activity: _idlePeer.activity,
                      isBusy: _idlePeer.isWorking,
                    ),
                    animate: isBotActivelyEngaged(
                      activity: _idlePeer.activity,
                      status: _idlePeer.status,
                    ),
                  ),
                  // Defense in depth: even with animate: true and the
                  // test-binding gate bypassed, an idle online bot stays
                  // static thanks to the widget-level activity gate.
                  BotAvatarWidget(
                    key: const ValueKey('battery-idle-forced-avatar'),
                    peer: _idlePeer,
                    isOffline: !_idlePeer.isOnline,
                    slimeState: resolveBotSlimeState(
                      status: _idlePeer.status,
                      activity: _idlePeer.activity,
                      isBusy: _idlePeer.isWorking,
                    ),
                    forceAnimateInTest: true,
                  ),
                  // Actively working bot drives the continuous ticker.
                  BotAvatarWidget(
                    key: const ValueKey('battery-working-row-avatar'),
                    peer: _workingPeer,
                    isOffline: !_workingPeer.isOnline,
                    slimeState: resolveBotSlimeState(
                      status: _workingPeer.status,
                      activity: _workingPeer.activity,
                      isBusy: _workingPeer.isWorking,
                    ),
                    animate: isBotActivelyEngaged(
                      activity: _workingPeer.activity,
                      status: _workingPeer.status,
                    ),
                    forceAnimateInTest: true,
                  ),
                ],
              ),
            ),
          ),
        );
        await tester.pump();

        final idleStatic = _painterInside(
          tester,
          const ValueKey('battery-idle-row-avatar'),
        );
        expect(idleStatic.slimeState, BotSlimeState.online);
        expect(idleStatic.animate, isFalse);
        expect(idleStatic.animation, isNull);
        expect(idleStatic.isAnimating, isFalse);
        expect(idleStatic.effectiveProgress, 0.0);

        final idleForced = _painterInside(
          tester,
          const ValueKey('battery-idle-forced-avatar'),
        );
        expect(idleForced.slimeState, BotSlimeState.online);
        expect(idleForced.animate, isFalse);
        expect(idleForced.animation, isNull);
        expect(idleForced.isAnimating, isFalse);
        expect(idleForced.effectiveProgress, 0.0);

        final busyPainter = _painterInside(
          tester,
          const ValueKey('battery-working-row-avatar'),
        );
        expect(busyPainter.slimeState, BotSlimeState.busy);
        expect(busyPainter.animate, isTrue);
        expect(busyPainter.animation, isNotNull);
        expect(busyPainter.isAnimating, isTrue);
        final busyStart = busyPainter.effectiveProgress;

        await tester.pump(const Duration(milliseconds: 500));

        final busyAfter = _painterInside(
          tester,
          const ValueKey('battery-working-row-avatar'),
        ).effectiveProgress;
        expect(busyAfter, isNot(equals(busyStart)));

        final idleForcedAfter = _painterInside(
          tester,
          const ValueKey('battery-idle-forced-avatar'),
        ).effectiveProgress;
        expect(idleForcedAfter, 0.0);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'AppLifecycleState paused/hidden/detached stop the running ticker cleanly and resumed restarts it',
      (tester) async {
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: Center(
                child: BotAvatarWidget(
                  key: const ValueKey('battery-lifecycle-avatar'),
                  peer: _workingPeer,
                  isOffline: !_workingPeer.isOnline,
                  slimeState: resolveBotSlimeState(
                    status: _workingPeer.status,
                    activity: _workingPeer.activity,
                    isBusy: _workingPeer.isWorking,
                  ),
                  animate: isBotActivelyEngaged(
                    activity: _workingPeer.activity,
                    status: _workingPeer.status,
                  ),
                  forceAnimateInTest: true,
                ),
              ),
            ),
          ),
        );
        await tester.pump();

        Key avatarKey = const ValueKey('battery-lifecycle-avatar');
        expect(_painterInside(tester, avatarKey).isAnimating, isTrue);

        // Valid transition chain: resumed -> inactive -> hidden -> paused.
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        await tester.pump();
        // inactive is transient (split screen, system dialog): keeps ticking.
        expect(_painterInside(tester, avatarKey).isAnimating, isTrue);

        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        await tester.pump();
        final hiddenPainter = _painterInside(tester, avatarKey);
        expect(hiddenPainter.isAnimating, isFalse);
        expect(hiddenPainter.animation, isNull);
        expect(hiddenPainter.effectiveProgress, 0.0);

        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        await tester.pump();
        expect(_painterInside(tester, avatarKey).isAnimating, isFalse);

        // Backgrounded avatar never schedules continuous frames.
        await tester.pumpAndSettle();
        expect(_painterInside(tester, avatarKey).isAnimating, isFalse);

        // Resume chain: paused -> hidden -> inactive -> resumed.
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pump();
        expect(_painterInside(tester, avatarKey).isAnimating, isTrue);
        final resumedStart = _painterInside(
          tester,
          avatarKey,
        ).effectiveProgress;
        await tester.pump(const Duration(milliseconds: 500));
        expect(
          _painterInside(tester, avatarKey).effectiveProgress,
          isNot(equals(resumedStart)),
        );

        // Detached (engine teardown) also stops the ticker cleanly.
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.detached,
        );
        await tester.pump();
        expect(_painterInside(tester, avatarKey).isAnimating, isFalse);
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('TypingDots battery ticker gating', () {
    testWidgets(
      'TypingDots stop scheduling frames while paused/hidden/detached and restart on resumed',
      (tester) async {
        await tester.pumpWidget(
          const MaterialApp(
            home: Scaffold(
              body: Center(child: TypingDots(color: Color(0xFF0F766E))),
            ),
          ),
        );
        await tester.pump();
        // Foregrounded typing indicator keeps scheduling bounce frames.
        expect(tester.binding.hasScheduledFrame, isTrue);

        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        await tester.pump();
        expect(tester.binding.hasScheduledFrame, isTrue);

        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        await tester.pump();
        expect(tester.binding.hasScheduledFrame, isFalse);

        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        await tester.pump();
        expect(tester.binding.hasScheduledFrame, isFalse);

        // Backgrounded dots fully settle: no continuous 60fps frames.
        await tester.pumpAndSettle();

        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pump();
        // Resumed (still mounted) restarts the bounce ticker.
        expect(tester.binding.hasScheduledFrame, isTrue);
        expect(tester.takeException(), isNull);
      },
    );
  });
}
