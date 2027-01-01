import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/bot_avatar.dart';

const List<String> _kExpectedV2 = <String>[
  'herdr',
  'grokbot',
  'hermes',
  'muse',
  'claude',
  'openbot',
  'pickle',
];

const List<String> _kNonV2Slimes = <String>[
  'codex',
  'nous',
  'bui',
  'radar',
  'spark',
  'shield',
  'sunbeam',
];

Image? _firstImageIn(WidgetTester tester, Finder scope) {
  final found = find.descendant(of: scope, matching: find.byType(Image)).evaluate();
  if (found.isEmpty) return null;
  return found.first.widget as Image;
}

Future<void> _loadPretendardForScreenshot() async {
  final loader = FontLoader('Pretendard');
  for (final path in const [
    'assets/fonts/Pretendard-Regular.otf',
    'assets/fonts/Pretendard-Medium.otf',
    'assets/fonts/Pretendard-SemiBold.otf',
    'assets/fonts/Pretendard-Bold.otf',
  ]) {
    final file = File(path);
    if (file.existsSync()) {
      final bytes = file.readAsBytesSync();
      loader.addFont(Future.value(ByteData.sublistView(bytes)));
    }
  }
  await loader.load();
}

Future<void> _precacheV2Assets(WidgetTester tester) async {
  final ctx = tester.element(find.byType(Scaffold));
  for (final id in _kExpectedV2) {
    await precacheImage(AssetImage('assets/bot-avatars/v2/$id.png'), ctx);
    await precacheImage(AssetImage('assets/bot-avatars/v2-full/$id.png'), ctx);
  }
  await precacheImage(
    const AssetImage('assets/images/hubbot_avatar_a.png'),
    ctx,
  );
  await tester.pumpAndSettle();
}

Widget _buildComparisonBoard(Brightness brightness) {
  final isDark = brightness == Brightness.dark;
  final pageBg = isDark ? const Color(0xFF0B101A) : const Color(0xFFFFFFFF);
  final fg = isDark ? const Color(0xFFE6EDF7) : const Color(0xFF0F172A);
  final muted = isDark ? const Color(0xFF94A3B8) : const Color(0xFF475569);

  final badgePeers = <PeerInfo>[
    const PeerInfo(id: 'herdr-peers', alias: 'peers 리드', role: 'herdr', status: 'online'),
    const PeerInfo(id: 'herdr-team', alias: 'peers-team 리드', role: 'herdr', status: 'online'),
    const PeerInfo(id: 'herdr-pw', alias: 'paperwork 리드', role: 'herdr', status: 'online'),
    const PeerInfo(id: 'muse-1', alias: '뮤즈1', status: 'online'),
    const PeerInfo(id: 'muse-2', alias: '뮤즈2', status: 'online'),
    const PeerInfo(id: 'hermes-a1-default', alias: 'Hermes', status: 'online'),
    const PeerInfo(id: 'hermes-a1-researcher', alias: 'Hermes', status: 'online'),
  ];

  return Container(
    color: pageBg,
    padding: const EdgeInsets.all(20),
    child: Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          isDark
              ? 'Mobile Bot Avatar v2 — Dark Theme (24 / 32 / 40 / Offline / 76dp Full + Role Badges)'
              : 'Mobile Bot Avatar v2 — Light Theme (24 / 32 / 40 / Offline / 76dp Full + Role Badges)',
          style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: fg),
        ),
        const SizedBox(height: 12),
        for (final sz in const <double>[24, 32, 40]) ...[
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              SizedBox(
                width: 68,
                child: Text('${sz.toInt()}dp', style: TextStyle(fontSize: 11, color: muted)),
              ),
              for (final id in _kExpectedV2) ...[
                BotAvatarWidget(
                  characterOverride: id,
                  size: sz,
                  animate: false,
                ),
                const SizedBox(width: 14),
              ],
              // HubBot Concept A stays untouched alongside v2 set
              BotAvatarWidget(
                peerId: 'hubbot',
                size: sz,
                animate: false,
              ),
            ],
          ),
          const SizedBox(height: 12),
        ],
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 68,
              child: Text('40dp off', style: TextStyle(fontSize: 11, color: muted)),
            ),
            for (final id in _kExpectedV2) ...[
              BotAvatarWidget(
                characterOverride: id,
                size: 40,
                isOffline: true,
                slimeState: BotSlimeState.offline,
                animate: false,
              ),
              const SizedBox(width: 14),
            ],
          ],
        ),
        const SizedBox(height: 14),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 68,
              child: Text('Role >=36', style: TextStyle(fontSize: 11, color: muted)),
            ),
            for (final peer in badgePeers) ...[
              BotAvatarWidget(
                peer: peer,
                size: 40,
                animate: false,
              ),
              const SizedBox(width: 14),
            ],
          ],
        ),
        const SizedBox(height: 16),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 68,
              child: Text('76dp full', style: TextStyle(fontSize: 11, color: muted)),
            ),
            for (final id in _kExpectedV2) ...[
              BotAvatarWidget(
                characterOverride: id,
                size: 76,
                preferFullCharacter: true,
                animate: false,
              ),
              const SizedBox(width: 12),
            ],
          ],
        ),
      ],
    ),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Bot Avatar v2 Character Set — Catalog, Assets & Role Badges', () {
    test('all 7 v2 face-crop and full-character PNG assets exist with valid headers', () {
      expect(kBotAvatarV2Characters, equals(_kExpectedV2));
      const pngMagic = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
      for (final id in _kExpectedV2) {
        expect(isBotAvatarV2Character(id), isTrue);
        expect(botAvatarV2AssetPath(id, size: 24), 'assets/bot-avatars/v2/$id.png');
        expect(botAvatarV2AssetPath(id, size: 40), 'assets/bot-avatars/v2/$id.png');
        expect(botAvatarV2AssetPath(id, size: 76), 'assets/bot-avatars/v2-full/$id.png');
        expect(
          botAvatarV2AssetPath(id, size: 40, preferFullCharacter: true),
          'assets/bot-avatars/v2-full/$id.png',
        );
        for (final folder in const ['v2', 'v2-full']) {
          final file = File('assets/bot-avatars/$folder/$id.png');
          expect(file.existsSync(), isTrue, reason: 'Missing ${file.path}');
          final bytes = file.readAsBytesSync();
          expect(bytes.length, greaterThan(1000));
          expect(bytes.sublist(0, 8), equals(pngMagic));
        }
      }
      for (final nonV2 in _kNonV2Slimes) {
        expect(isBotAvatarV2Character(nonV2), isFalse);
        expect(botAvatarV2AssetPath(nonV2, size: 40), isNull);
      }
    });

    test('resolveBotRoleBadge differentiates same-engine bots deterministically', () {
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'herdr-peers', alias: 'peers 리드', role: 'herdr', status: 'online'),
        ),
        'P',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'herdr-team', alias: 'peers-team 리드', role: 'herdr', status: 'online'),
        ),
        'T',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'herdr-pw', alias: 'paperwork 리드', role: 'herdr', status: 'online'),
        ),
        'W',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'm1', alias: '뮤즈1', status: 'online'),
        ),
        '1',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'm2', alias: '뮤즈2', status: 'online'),
        ),
        '2',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'hermes-a1-default', alias: 'Hermes', status: 'online'),
        ),
        'D',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'hermes-a1-researcher', alias: 'Hermes', status: 'online'),
        ),
        'R',
      );
      expect(
        resolveBotRoleBadge(
          const PeerInfo(id: 'grok-main', alias: 'GrokBot', status: 'online'),
        ),
        '',
      );
    });
  });

  group('Bot Avatar v2 Widget Rendering, Offline, Overrides, HubBot & Zero Ticker', () {
    for (final mode in [ThemeMode.light, ThemeMode.dark]) {
      testWidgets('renders all 7 v2 characters at 24/32/40/76dp in ${mode.name} with correct asset variants & frame geometry', (tester) async {
        final theme = mode == ThemeMode.dark ? buildDarkTheme() : buildLightTheme();
        await tester.pumpWidget(
          MaterialApp(
            theme: theme,
            home: Scaffold(
              body: SingleChildScrollView(
                child: Column(
                  children: [
                    for (final sz in const <double>[24, 32, 40, 76])
                      Row(
                        children: [
                          for (final id in _kExpectedV2)
                            BotAvatarWidget(
                              key: ValueKey('v2-$id-${sz.toInt()}'),
                              characterOverride: id,
                              size: sz,
                              animate: false,
                            ),
                        ],
                      ),
                  ],
                ),
              ),
            ),
          ),
        );
        await tester.pump();

        for (final sz in const <double>[24, 32, 40, 76]) {
          final expectedFolder = sz >= 64 ? 'v2-full' : 'v2';
          final expectedRadius = sz <= 32 ? 8.0 : 12.0;
          for (final id in _kExpectedV2) {
            final scope = find.byKey(ValueKey('v2-$id-${sz.toInt()}'));
            expect(scope, findsOneWidget);
            expect(
              find.descendant(of: scope, matching: find.byType(BotAvatarV2CharacterFrame)),
              findsOneWidget,
            );
            final img = _firstImageIn(tester, scope);
            expect(img, isNotNull);
            expect(
              (img!.image as AssetImage).assetName,
              'assets/bot-avatars/$expectedFolder/$id.png',
            );
            final box = tester.widget<Container>(
              find.descendant(of: scope, matching: find.byType(Container)).first,
            );
            final deco = box.decoration! as BoxDecoration;
            expect(deco.borderRadius, BorderRadius.circular(expectedRadius));
            expect(
              deco.color,
              mode == ThemeMode.dark
                  ? BotAvatarV2CharacterFrame.kDarkSurface
                  : BotAvatarV2CharacterFrame.kLightSurface,
            );
          }
        }
      });
    }

    testWidgets('offline preserves v2 character image at 0.58 opacity, role badges only show >=36dp, explicit overrides & HubBot Concept A preserved, zero idle ticker', (tester) async {
      const peersLead = PeerInfo(
        id: 'herdr-peers',
        alias: 'peers 리드',
        role: 'herdr',
        status: 'online',
        activity: 'working',
      );
      const offlineMuse = PeerInfo(
        id: 'muse-1',
        alias: '뮤즈1',
        status: 'offline',
      );
      const personalCustom = PeerInfo(
        id: 'maradot',
        alias: '마닷',
        status: 'online',
        avatarCharacter: 'spark',
        avatarColor: 'rose',
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Column(
              children: [
                BotAvatarWidget(
                  key: const ValueKey('lead-28'),
                  peer: peersLead,
                  size: 28,
                  forceAnimateInTest: true,
                ),
                BotAvatarWidget(
                  key: const ValueKey('lead-40'),
                  peer: peersLead,
                  size: 40,
                  forceAnimateInTest: true,
                ),
                const BotAvatarWidget(
                  key: ValueKey('muse-offline'),
                  peer: offlineMuse,
                  size: 40,
                  isOffline: true,
                ),
                const BotAvatarWidget(
                  key: ValueKey('personal-override'),
                  peer: personalCustom,
                  size: 40,
                  animate: false,
                ),
                const BotAvatarWidget(
                  key: ValueKey('hubbot-a'),
                  peerId: 'hubbot',
                  size: 40,
                  animate: false,
                ),
              ],
            ),
          ),
        ),
      );
      // Zero continuous ticker: pumpAndSettle completes cleanly even with forceAnimateInTest: true
      await tester.pumpAndSettle();

      // Role badge hidden at 28dp, visible at 40dp
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('lead-28')),
          matching: find.byKey(const ValueKey('bot-avatar-role-badge-P')),
        ),
        findsNothing,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('lead-40')),
          matching: find.byKey(const ValueKey('bot-avatar-role-badge-P')),
        ),
        findsOneWidget,
      );

      // Offline preserves Muse v2 image at 0.58 opacity (no sleepy-eye CustomPaint overwrite)
      final offlineScope = find.byKey(const ValueKey('muse-offline'));
      final offlineImg = _firstImageIn(tester, offlineScope);
      expect(offlineImg, isNotNull);
      expect((offlineImg!.image as AssetImage).assetName, 'assets/bot-avatars/v2/muse.png');
      final opacityWidget = tester.widget<Opacity>(
        find.descendant(of: offlineScope, matching: find.byType(Opacity)).first,
      );
      expect(opacityWidget.opacity, closeTo(0.58, 0.001));
      expect(
        find.descendant(of: offlineScope, matching: find.byType(CustomPaint)),
        findsNothing,
      );

      // Personal custom override ('spark') stays vector slime untouched
      final customScope = find.byKey(const ValueKey('personal-override'));
      expect(_firstImageIn(tester, customScope), isNull);
      expect(
        find.descendant(of: customScope, matching: find.byType(CustomPaint)),
        findsOneWidget,
      );

      // HubBot Concept A stays 100% untouched
      final hubScope = find.byKey(const ValueKey('hubbot-a'));
      final hubImg = _firstImageIn(tester, hubScope);
      expect(hubImg, isNotNull);
      expect((hubImg!.image as AssetImage).assetName, 'assets/images/hubbot_avatar_a.png');
    });
  });

  group('Real Rendered Comparison Screenshots (Light & Dark)', () {
    for (final brightness in [Brightness.light, Brightness.dark]) {
      testWidgets('exports real rendered mobile avatar v2 comparison PNG (${brightness.name})', (tester) async {
        tester.view.physicalSize = const Size(1700, 920);
        tester.view.devicePixelRatio = 2.0;
        addTearDown(tester.view.reset);

        final boundaryKey = GlobalKey();
        await tester.pumpWidget(
          MaterialApp(
            debugShowCheckedModeBanner: false,
            theme: brightness == Brightness.dark ? buildDarkTheme() : buildLightTheme(),
            home: Scaffold(
              body: SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: RepaintBoundary(
                  key: boundaryKey,
                  child: _buildComparisonBoard(brightness),
                ),
              ),
            ),
          ),
        );

        await tester.runAsync(() async {
          await _loadPretendardForScreenshot();
          await _precacheV2Assets(tester);
          final boundary =
              boundaryKey.currentContext!.findRenderObject()! as RenderRepaintBoundary;
          final image = await boundary.toImage(pixelRatio: 2.0);
          final byteData = await image.toByteData(format: ui.ImageByteFormat.png);
          image.dispose();
          expect(byteData, isNotNull);
          final outDir = Directory('/tmp/verify-avatar-v2');
          if (!outDir.existsSync()) outDir.createSync(recursive: true);
          final outFile = File(
            '/tmp/verify-avatar-v2/mobile_avatar_v2_${brightness.name}.png',
          );
          outFile.writeAsBytesSync(byteData!.buffer.asUint8List());
          expect(outFile.existsSync(), isTrue);
          expect(outFile.lengthSync(), greaterThan(5000));
        });
      });
    }
  });
}
