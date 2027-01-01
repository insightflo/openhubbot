import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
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

const List<String> _kAutoV2ServiceBots = <String>[
  'herdr',
  'grokbot',
  'hermes',
  'muse',
  'claude',
  'openbot',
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

// Real A1 explicit customization fixtures (Rule A: MUST stay legacy Slime)
const PeerInfo _kA1HermesCustom = PeerInfo(
  id: 'hermes-a1',
  alias: 'Hermes-A1',
  role: 'hermes',
  status: 'online',
  avatarCharacter: 'hermes',
  avatarShape: 'hex',
  avatarColor: 'rose',
);
const PeerInfo _kA1OpenBotCustom = PeerInfo(
  id: 'openbot-mac-sys',
  alias: 'OpenBot-Mac-시스',
  role: 'openbot',
  status: 'online',
  avatarCharacter: 'openbot',
  avatarShape: '',
  avatarColor: 'indigo',
);
const PeerInfo _kA1PipiCustom = PeerInfo(
  id: 'pipi-1',
  alias: 'PiPi',
  role: 'pickle',
  status: 'online',
  avatarCharacter: 'pickle',
  avatarShape: 'squircle',
  avatarColor: 'indigo',
);

// Unselected personal peers (Rule B: MUST NOT auto-switch to v2)
const PeerInfo _kPersonalMaradot = PeerInfo(
  id: 'bik4i087',
  alias: '마닷',
  role: 'pickle',
  status: 'online',
);
const PeerInfo _kPersonalBuiRolePickle = PeerInfo(
  id: '2wkjwl4q',
  alias: '부이',
  role: 'pickle',
  status: 'online',
);
const PeerInfo _kPersonalBuiRoleBui = PeerInfo(
  id: '2wkjwl4q',
  alias: '부이',
  role: 'bui',
  status: 'online',
);
const PeerInfo _kPersonalKindHermes = PeerInfo(
  id: 'pers-1',
  alias: 'Hermes Personal',
  kind: 'personal',
  role: 'peer',
  status: 'online',
);
const PeerInfo _kPersonalRolePersonalClaude = PeerInfo(
  id: 'pers-2',
  alias: 'Claude Personal',
  role: 'Personal',
  status: 'online',
);
const PeerInfo _kPersonalBuiHermesAlias = PeerInfo(
  id: 'bui-h1',
  alias: 'Hermes 부이',
  role: 'BUI',
  status: 'online',
);

// Concrete FNV-1a hash-fallback counterexample: hashes to 'hermes' (3948611596 % 14 == 6)
// MUST stay on neutral legacy Slime and NEVER auto-promote to Nous Girl v2!
const PeerInfo _kNeutralHashFallback = PeerInfo(
  id: 'neutral-x1',
  alias: 'Neutral',
  role: 'peer',
  status: 'online',
);

// Explicit v2-pickle opt-in with custom shape & color (Rule D)
const PeerInfo _kOptInV2Pickle = PeerInfo(
  id: 'bik4i087',
  alias: '마닷',
  role: 'pickle',
  status: 'online',
  avatarCharacter: 'v2-pickle',
  avatarShape: 'hex',
  avatarColor: 'rose',
);

// Uncustomized service bots for auto-v2 rendering (Rule C)
PeerInfo _autoServicePeer(String key) => switch (key) {
  'herdr' => const PeerInfo(id: 'auto-herdr', alias: 'Herdr', role: 'herdr', status: 'online'),
  'grokbot' => const PeerInfo(id: 'auto-grok', alias: 'GrokBot', role: 'grokbot', status: 'online'),
  'hermes' => const PeerInfo(id: 'auto-hermes', alias: 'Hermes', role: 'hermes', status: 'online'),
  'muse' => const PeerInfo(id: 'auto-muse', alias: 'Muse', role: 'muse', status: 'online'),
  'claude' => const PeerInfo(id: 'auto-claude', alias: 'Claude', role: 'claude', status: 'online'),
  'openbot' => const PeerInfo(id: 'auto-openbot', alias: 'OpenBot', role: 'openbot', status: 'online'),
  _ => PeerInfo(id: 'optin-$key', alias: key, status: 'online', avatarCharacter: 'v2-$key'),
};

Image? _firstImageIn(WidgetTester tester, Finder scope) {
  final found = find.descendant(of: scope, matching: find.byType(Image)).evaluate();
  if (found.isEmpty) return null;
  return found.first.widget as Image;
}

SlimeAvatarPainter? _firstSlimePainterIn(WidgetTester tester, Finder scope) {
  final found = find.descendant(of: scope, matching: find.byType(CustomPaint)).evaluate();
  for (final el in found) {
    final p = (el.widget as CustomPaint).painter;
    if (p is SlimeAvatarPainter) return p;
  }
  return null;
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

Widget _withStatusDot(Widget child, {required Color bg, double dotSize = 8}) {
  return Stack(
    clipBehavior: Clip.none,
    children: [
      child,
      Positioned(
        right: -1,
        bottom: -1,
        child: Container(
          width: dotSize,
          height: dotSize,
          decoration: BoxDecoration(
            color: const Color(0xFF10B981),
            shape: BoxShape.circle,
            border: Border.all(color: bg, width: 1.5),
          ),
        ),
      ),
    ],
  );
}

Widget _buildComparisonBoard(Brightness brightness) {
  final isDark = brightness == Brightness.dark;
  final pageBg = isDark ? const Color(0xFF0B101A) : const Color(0xFFFFFFFF);
  final cardBg = isDark ? const Color(0xFF121A28) : const Color(0xFFF8FAFC);
  final borderCol = isDark ? const Color(0xFF263348) : const Color(0xFFE2E8F0);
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
              ? 'Mobile Bot Avatar v2 (P1+P2) — Dark: Tight Crop, Clean 76dp Soles, Styled Opt-In & Preserved A1 Customs'
              : 'Mobile Bot Avatar v2 (P1+P2) — Light: Tight Crop, Clean 76dp Soles, Styled Opt-In & Preserved A1 Customs',
          style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: fg),
        ),
        const SizedBox(height: 12),
        for (final sz in const <double>[24, 32, 40]) ...[
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              SizedBox(
                width: 96,
                child: Text('${sz.toInt()}dp tight', style: TextStyle(fontSize: 11, color: muted)),
              ),
              for (final id in _kAutoV2ServiceBots) ...[
                _withStatusDot(
                  BotAvatarWidget(
                    peer: _autoServicePeer(id),
                    size: sz,
                    animate: false,
                  ),
                  bg: pageBg,
                  dotSize: sz <= 24 ? 7 : 8,
                ),
                const SizedBox(width: 14),
              ],
              _withStatusDot(
                BotAvatarWidget(
                  peer: _kOptInV2Pickle,
                  size: sz,
                  animate: false,
                ),
                bg: pageBg,
                dotSize: sz <= 24 ? 7 : 8,
              ),
              const SizedBox(width: 14),
              // HubBot Concept A stays untouched alongside v2 set
              BotAvatarWidget(
                peerId: 'hubbot',
                size: sz,
                animate: false,
              ),
            ],
          ),
          const SizedBox(height: 10),
        ],
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 96,
              child: Text('40dp off', style: TextStyle(fontSize: 11, color: muted)),
            ),
            for (final id in _kAutoV2ServiceBots) ...[
              BotAvatarWidget(
                peer: _autoServicePeer(id).copyWith(status: 'offline'),
                size: 40,
                isOffline: true,
                slimeState: BotSlimeState.offline,
                animate: false,
              ),
              const SizedBox(width: 14),
            ],
            BotAvatarWidget(
              peer: _kOptInV2Pickle.copyWith(status: 'offline'),
              size: 40,
              isOffline: true,
              slimeState: BotSlimeState.offline,
              animate: false,
            ),
          ],
        ),
        const SizedBox(height: 12),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 96,
              child: Text('Role >=36', style: TextStyle(fontSize: 11, color: muted)),
            ),
            for (final peer in badgePeers) ...[
              _withStatusDot(
                BotAvatarWidget(
                  peer: peer,
                  size: 40,
                  animate: false,
                ),
                bg: pageBg,
              ),
              const SizedBox(width: 14),
            ],
          ],
        ),
        const SizedBox(height: 12),
        // Real list/header/chat badge placement check
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 96,
              child: Text('List/Hdr/Msg', style: TextStyle(fontSize: 11, color: muted)),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: cardBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: borderCol),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _withStatusDot(
                    BotAvatarWidget(peer: badgePeers[0], size: 40, animate: false),
                    bg: cardBg,
                  ),
                  const SizedBox(width: 8),
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('peers 리드', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: fg)),
                      Text('List 40dp (badge P + dot)', style: TextStyle(fontSize: 10, color: muted)),
                    ],
                  ),
                ],
              ),
            ),
            const SizedBox(width: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: cardBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: borderCol),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _withStatusDot(
                    BotAvatarWidget(peer: badgePeers[3], size: 32, animate: false),
                    bg: cardBg,
                    dotSize: 7,
                  ),
                  const SizedBox(width: 8),
                  Text('Header 32dp (no badge)', style: TextStyle(fontSize: 11, color: fg)),
                ],
              ),
            ),
            const SizedBox(width: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: cardBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: borderCol),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  BotAvatarWidget(peer: badgePeers[5], size: 24, animate: false),
                  const SizedBox(width: 8),
                  Text('Chat 24dp bubble', style: TextStyle(fontSize: 11, color: fg)),
                ],
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        // Rule A + B + Provenance + D verification row:
        // 3 A1 custom fixtures + 마닷 (role=pickle) + 부이 (role=bui) + neutral-x1 (hash fallback) + 4 v2-pickle opt-in shapes
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 96,
              child: Text('A1 / Guard /\nHash / v2-*', style: TextStyle(fontSize: 10.5, color: muted)),
            ),
            for (final (label, peer) in const <(String, PeerInfo)>[
              ('Hermes-A1\nhex/rose', _kA1HermesCustom),
              ('OpenBot-시스\ncircle/indigo', _kA1OpenBotCustom),
              ('PiPi\nsquircle/indigo', _kA1PipiCustom),
              ('마닷 (auto)\nrole=pickle', _kPersonalMaradot),
              ('부이 (auto)\nrole=bui', _kPersonalBuiRoleBui),
              ('neutral-x1\nhash fallback', _kNeutralHashFallback),
            ]) ...[
              Column(
                children: [
                  BotAvatarWidget(peer: peer, size: 44, animate: false),
                  const SizedBox(height: 3),
                  Text(label, textAlign: TextAlign.center, style: TextStyle(fontSize: 9.5, color: muted)),
                ],
              ),
              const SizedBox(width: 10),
            ],
            for (final (sh, col) in const [
              ('circle', 'mint'),
              ('squircle', 'ocean'),
              ('hex', 'rose'),
              ('badge', 'indigo'),
            ]) ...[
              Column(
                children: [
                  BotAvatarWidget(
                    characterOverride: 'v2-pickle',
                    shapeOverride: sh,
                    colorOverride: col,
                    size: 44,
                    animate: false,
                  ),
                  const SizedBox(height: 3),
                  Text('v2-pickle\n$sh/$col', textAlign: TextAlign.center, style: TextStyle(fontSize: 9.5, color: muted)),
                ],
              ),
              const SizedBox(width: 10),
            ],
          ],
        ),
        const SizedBox(height: 14),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              width: 96,
              child: Text('76dp full\n(clean soles)', style: TextStyle(fontSize: 11, color: muted)),
            ),
            for (final id in _kAutoV2ServiceBots) ...[
              BotAvatarWidget(
                peer: _autoServicePeer(id),
                size: 76,
                preferFullCharacter: true,
                animate: false,
              ),
              const SizedBox(width: 12),
            ],
            BotAvatarWidget(
              characterOverride: 'v2-pickle',
              shapeOverride: 'squircle',
              colorOverride: 'mint',
              size: 76,
              preferFullCharacter: true,
              animate: false,
            ),
          ],
        ),
      ],
    ),
  );
}

String _resolveAvatarV2ShotsDir() {
  final explicit = Platform.environment['AVATAR_V2_SHOTS_DIR']?.trim() ?? '';
  if (explicit.isNotEmpty) return explicit;
  final jobShots = Platform.environment['JOB_CARD_SHOTS_DIR']?.trim() ?? '';
  if (jobShots.isNotEmpty) {
    final normalized = jobShots.replaceFirst(RegExp(r'[/\\]+$'), '');
    if (normalized.isNotEmpty) {
      return '${Directory(normalized).parent.path}/avatar-v2';
    }
  }
  return '/tmp/verify-avatar-v2';
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Bot Avatar v2 Character Set — Catalog, Assets & Role Badges', () {
    test('all 7 v2 face-crop and full-character PNG assets exist with valid headers and opt-in IDs', () {
      expect(kBotAvatarV2Characters, equals(_kExpectedV2));
      expect(kBotAvatarV2AutoCharacterIds, equals(_kAutoV2ServiceBots.toSet()));
      expect(kBotAvatarV2AutoCharacterIds.contains('pickle'), isFalse);
      expect(kBotAvatarV2OptInCharacters.length, 7);

      const pngMagic = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
      for (final id in _kExpectedV2) {
        expect(isBotAvatarV2Character(id), isTrue);
        expect(isBotAvatarV2OptInCharacter('v2-$id'), isTrue);
        expect(extractBotAvatarV2OptInKey('v2-$id'), id);
        expect(botAvatarV2AssetPath('v2-$id', size: 24), 'assets/bot-avatars/v2/$id.png');
        expect(botAvatarV2AssetPath(id, size: 40), 'assets/bot-avatars/v2/$id.png');
        expect(botAvatarV2AssetPath(id, size: 76), 'assets/bot-avatars/v2-full/$id.png');
        expect(
          botAvatarV2AssetPath('v2-$id', size: 40, preferFullCharacter: true),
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
        expect(isBotAvatarV2OptInCharacter('v2-$nonV2'), isFalse);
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
        resolveBotRoleBadge(const PeerInfo(id: 'm1', alias: '뮤즈1', status: 'online')),
        '1',
      );
      expect(
        resolveBotRoleBadge(const PeerInfo(id: 'm2', alias: '뮤즈2', status: 'online')),
        '2',
      );
      expect(
        resolveBotRoleBadge(const PeerInfo(id: 'hermes-a1-default', alias: 'Hermes', status: 'online')),
        'D',
      );
      expect(
        resolveBotRoleBadge(const PeerInfo(id: 'hermes-a1-researcher', alias: 'Hermes', status: 'online')),
        'R',
      );
      expect(
        resolveBotRoleBadge(const PeerInfo(id: 'grok-main', alias: 'GrokBot', status: 'online')),
        '',
      );
    });
  });

  group('P1 Rules A/B/C/D — Real A1 Customizations, Personal Opt-In & Styled V2Frame', () {
    testWidgets('Rule A: all 3 real A1 explicit fixtures stay legacy Slime honoring exact saved shape & color', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: const Scaffold(
            body: Column(
              children: [
                BotAvatarWidget(key: ValueKey('a1-hermes'), peer: _kA1HermesCustom, size: 44, animate: false),
                BotAvatarWidget(key: ValueKey('a1-openbot'), peer: _kA1OpenBotCustom, size: 44, animate: false),
                BotAvatarWidget(key: ValueKey('a1-pipi'), peer: _kA1PipiCustom, size: 44, animate: false),
              ],
            ),
          ),
        ),
      );
      await tester.pump();

      for (final (keyName, expChar, expShape, expColor) in const [
        ('a1-hermes', 'hermes', 'hex', 'rose'),
        ('a1-openbot', 'openbot', 'circle', 'indigo'),
        ('a1-pipi', 'pickle', 'squircle', 'indigo'),
      ]) {
        final scope = find.byKey(ValueKey(keyName));
        expect(
          find.descendant(of: scope, matching: find.byType(BotAvatarV2CharacterFrame)),
          findsNothing,
          reason: '$keyName MUST NOT be hijacked by V2Frame',
        );
        expect(_firstImageIn(tester, scope), isNull);
        final painter = _firstSlimePainterIn(tester, scope);
        expect(painter, isNotNull);
        expect(painter!.character, expChar);
        expect(painter.shape, expShape);
        expect(painter.palette.id, expColor);
      }
    });

    testWidgets('Rule B: unselected personal peers (role=pickle/bui/personal/human, kind=personal/human) stay legacy default Slime unless explicitly opted into v2-*', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Column(
              children: [
                const BotAvatarWidget(key: ValueKey('p-maradot'), peer: _kPersonalMaradot, size: 44, animate: false),
                const BotAvatarWidget(key: ValueKey('p-bui-pickle'), peer: _kPersonalBuiRolePickle, size: 44, animate: false),
                const BotAvatarWidget(key: ValueKey('p-bui-role'), peer: _kPersonalBuiRoleBui, size: 44, animate: false),
                const BotAvatarWidget(key: ValueKey('p-bui-hermes'), peer: _kPersonalBuiHermesAlias, size: 44, animate: false),
                const BotAvatarWidget(key: ValueKey('p-kind-personal'), peer: _kPersonalKindHermes, size: 44, animate: false),
                const BotAvatarWidget(key: ValueKey('p-role-personal'), peer: _kPersonalRolePersonalClaude, size: 44, animate: false),
                BotAvatarWidget(
                  key: const ValueKey('p-bui-optin'),
                  peer: _kPersonalBuiRoleBui.copyWith(
                    avatarCharacter: 'v2-pickle',
                    avatarShape: 'circle',
                    avatarColor: 'mint',
                  ),
                  size: 44,
                  animate: false,
                ),
                BotAvatarWidget(
                  key: const ValueKey('p-kind-optin'),
                  peer: _kPersonalKindHermes.copyWith(
                    avatarCharacter: 'v2-hermes',
                    avatarShape: 'squircle',
                    avatarColor: 'ocean',
                  ),
                  size: 44,
                  animate: false,
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();

      for (final (keyName, expChar) in const [
        ('p-maradot', 'pickle'),
        ('p-bui-pickle', 'bui'),
        ('p-bui-role', 'bui'),
        ('p-bui-hermes', 'bui'),
        ('p-kind-personal', 'hermes'),
        ('p-role-personal', 'claude'),
      ]) {
        final scope = find.byKey(ValueKey(keyName));
        expect(
          find.descendant(of: scope, matching: find.byType(BotAvatarV2CharacterFrame)),
          findsNothing,
          reason: '$keyName MUST NOT auto-switch to v2',
        );
        final painter = _firstSlimePainterIn(tester, scope);
        expect(painter, isNotNull);
        expect(painter!.character, expChar);
      }

      // Guard helper also blocks human role/kind (case-insensitive)
      expect(
        resolveBotAvatarV2RenderPlan(
          character: 'hermes',
          isCustom: false,
          matchedByFamily: true,
          shape: 'circle',
          color: 'ocean',
          peer: const PeerInfo(id: 'h1', alias: 'Hermes', role: 'Human', status: 'online'),
        ),
        isNull,
      );
      expect(
        resolveBotAvatarV2RenderPlan(
          character: 'claude',
          isCustom: false,
          matchedByFamily: true,
          shape: 'circle',
          color: 'amber',
          peer: const PeerInfo(id: 'h2', alias: 'Claude', kind: 'HUMAN', status: 'online'),
        ),
        isNull,
      );

      // Explicit v2-* opt-in works on personal peers (role=bui & kind=personal)
      for (final (keyName, expAsset, expShape, expColor) in const [
        ('p-bui-optin', 'pickle', 'circle', 'mint'),
        ('p-kind-optin', 'hermes', 'squircle', 'ocean'),
      ]) {
        final scope = find.byKey(ValueKey(keyName));
        final frame = tester.widget<BotAvatarV2CharacterFrame>(
          find.descendant(of: scope, matching: find.byType(BotAvatarV2CharacterFrame)),
        );
        expect(frame.character, expAsset);
        expect(frame.applyShapeAndColor, isTrue);
        expect(frame.shape, expShape);
        expect(frame.colorId, expColor);
      }
    });

    testWidgets('Provenance: unknown hash-fallback peer neutral-x1 (hashes to hermes) stays neutral legacy Slime and NEVER auto-promotes to Nous Girl v2', (tester) async {
      final resolvedNeutral = resolveBotAvatar(_kNeutralHashFallback);
      expect(resolvedNeutral.character, 'hermes');
      expect(resolvedNeutral.isCustom, isFalse);
      expect(resolvedNeutral.matchedByFamily, isFalse);
      expect(resolvedNeutral.matchSource, BotAvatarMatchSource.hashFallback);
      expect(
        resolveBotAvatarV2RenderPlan(
          character: resolvedNeutral.character,
          isCustom: resolvedNeutral.isCustom,
          matchedByFamily: resolvedNeutral.matchedByFamily,
          shape: resolvedNeutral.shape,
          color: resolvedNeutral.color,
          peer: _kNeutralHashFallback,
        ),
        isNull,
      );

      // Sweep 60 arbitrary unknown peers: none may ever auto-promote to v2
      for (var i = 0; i < 60; i++) {
        final peer = PeerInfo(id: 'unknown-peer-$i', alias: 'Peer $i', role: 'peer', status: 'online');
        final r = resolveBotAvatar(peer);
        expect(r.matchedByFamily, isFalse);
        expect(r.matchSource, BotAvatarMatchSource.hashFallback);
        expect(
          resolveBotAvatarV2RenderPlan(
            character: r.character,
            isCustom: r.isCustom,
            matchedByFamily: r.matchedByFamily,
            shape: r.shape,
            color: r.color,
            peer: peer,
          ),
          isNull,
          reason: 'unknown-peer-$i must never auto-promote to v2 via hash fallback',
        );
      }

      // All 6 recognized service families have matchedByFamily=true and auto-promote to v2
      for (final fam in _kAutoV2ServiceBots) {
        final peer = _autoServicePeer(fam);
        final r = resolveBotAvatar(peer);
        expect(r.matchedByFamily, isTrue, reason: fam);
        expect(r.matchSource, BotAvatarMatchSource.explicitFamily, reason: fam);
        final plan = resolveBotAvatarV2RenderPlan(
          character: r.character,
          isCustom: r.isCustom,
          matchedByFamily: r.matchedByFamily,
          shape: r.shape,
          color: r.color,
          peer: peer,
        );
        expect(plan, isNotNull, reason: fam);
        expect(plan!.assetKey, fam);
        expect(plan.isOptIn, isFalse);
      }

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Column(
              children: [
                const BotAvatarWidget(
                  key: ValueKey('neutral-x1-auto'),
                  peer: _kNeutralHashFallback,
                  size: 44,
                  animate: false,
                ),
                BotAvatarWidget(
                  key: const ValueKey('neutral-x1-optin'),
                  peer: _kNeutralHashFallback.copyWith(
                    avatarCharacter: 'v2-hermes',
                    avatarShape: 'circle',
                    avatarColor: 'ocean',
                  ),
                  size: 44,
                  animate: false,
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();

      final autoScope = find.byKey(const ValueKey('neutral-x1-auto'));
      expect(
        find.descendant(of: autoScope, matching: find.byType(BotAvatarV2CharacterFrame)),
        findsNothing,
        reason: 'neutral-x1 MUST stay legacy Slime, NOT Nous Girl v2',
      );
      expect(_firstImageIn(tester, autoScope), isNull);
      final painter = _firstSlimePainterIn(tester, autoScope);
      expect(painter, isNotNull);
      expect(painter!.character, 'hermes');

      // Explicit v2-* opt-in still renders styled V2Frame even on neutral-x1
      final optInScope = find.byKey(const ValueKey('neutral-x1-optin'));
      final optInFrame = tester.widget<BotAvatarV2CharacterFrame>(
        find.descendant(of: optInScope, matching: find.byType(BotAvatarV2CharacterFrame)),
      );
      expect(optInFrame.character, 'hermes');
      expect(optInFrame.applyShapeAndColor, isTrue);
      expect(optInFrame.shape, 'circle');
      expect(optInFrame.colorId, 'ocean');
    });

    testWidgets('Rule D: explicit v2-pickle opt-in renders v2 Dot AND honors explicit shape & color in V2Frame', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Row(
              children: [
                for (final sh in const ['circle', 'squircle', 'hex', 'badge'])
                  BotAvatarWidget(
                    key: ValueKey('optin-$sh'),
                    peer: _kPersonalMaradot.copyWith(
                      avatarCharacter: 'v2-pickle',
                      avatarShape: sh,
                      avatarColor: 'rose',
                    ),
                    size: 44,
                    animate: false,
                  ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();

      for (final sh in const ['circle', 'squircle', 'hex', 'badge']) {
        final scope = find.byKey(ValueKey('optin-$sh'));
        final frame = tester.widget<BotAvatarV2CharacterFrame>(
          find.descendant(of: scope, matching: find.byType(BotAvatarV2CharacterFrame)),
        );
        expect(frame.character, 'pickle');
        expect(frame.applyShapeAndColor, isTrue);
        expect(frame.shape, sh);
        expect(frame.colorId, 'rose');
        final img = _firstImageIn(tester, scope);
        expect(img, isNotNull);
        expect((img!.image as AssetImage).assetName, 'assets/bot-avatars/v2/pickle.png');
        if (sh == 'circle') {
          expect(find.descendant(of: scope, matching: find.byType(ClipOval)), findsOneWidget);
        } else if (sh == 'hex' || sh == 'badge') {
          expect(find.descendant(of: scope, matching: find.byType(ClipPath)), findsOneWidget);
        }
      }
    });

    testWidgets('Picker round-trip: selecting v2-pickle + hex + rose updates preview & POSTs valid v2-pickle payload; selecting legacy preserves Slime', (tester) async {
      SharedPreferences.setMockInitialValues({});
      final posts = <Map<String, dynamic>>[];
      final sseCtrls = <StreamController<List<int>>>[];
      final mock = MockClient.streaming((req, bodyStream) async {
        final bodyText = await utf8.decodeStream(bodyStream);
        final path = req.url.path;
        if (req.method == 'GET' && path.endsWith('/api/stream')) {
          final ctrl = StreamController<List<int>>();
          sseCtrls.add(ctrl);
          return http.StreamedResponse(ctrl.stream, 200, headers: const {'content-type': 'text/event-stream'});
        }
        if (req.method == 'GET' && path.endsWith('/api/snapshot')) {
          return http.StreamedResponse(
            Stream.value(utf8.encode(jsonEncode({
              'peers': [
                {'id': 'bik4i087', 'alias': '마닷', 'role': 'pickle', 'status': 'online'},
              ],
              'rooms': const [],
              'recent_messages': const [],
              'tasks': const [],
              'task_counts': const {'queued': 0, 'in_progress': 0, 'review': 0, 'done': 0},
              'approvals': const [],
            }))),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }
        if (req.method == 'POST' && path.endsWith('/avatar')) {
          final decoded = jsonDecode(bodyText) as Map<String, dynamic>;
          posts.add(decoded);
          return http.StreamedResponse(
            Stream.value(utf8.encode(jsonEncode({
              'ok': true,
              'id': 'bik4i087',
              'avatar_character': decoded['character'] ?? '',
              'avatar_shape': decoded['shape'] ?? '',
              'avatar_color': decoded['color'] ?? '',
            }))),
            200,
            headers: const {'content-type': 'application/json'},
          );
        }
        return http.StreamedResponse(Stream.value(utf8.encode('{"ok":true}')), 200);
      });

      final controller = HubController(
        enableNotifications: false,
        defaultLanguage: AppLanguage.ko,
        maxReconnectAttempts: 0,
        reconnectDelays: const [Duration(milliseconds: 10)],
        standaloneUpdateFetcher: (_) async => null,
        clientFactory: (p) => HubApiClient(baseUrl: p.url, token: p.token, httpClient: mock),
      );
      await controller.init();
      await controller.addAndActivateHub(name: 'Test', url: 'https://hub.example.test', token: 'tok');
      await controller.refresh();
      addTearDown(() {
        controller.dispose();
        for (final c in sseCtrls) {
          if (!c.isClosed) c.close();
        }
      });

      final maradot = controller.peerById('bik4i087')!;
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => ElevatedButton(
                onPressed: () => showBotAvatarPickerSheet(ctx, controller, maradot),
                child: const Text('Open Picker'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Open Picker'));
      await tester.pumpAndSettle();

      // Initially unselected personal peer previews as legacy Slime!
      final previewFinder = find.byKey(const ValueKey('bot-avatar-live-preview'));
      expect(_firstSlimePainterIn(tester, previewFinder)?.character, 'pickle');

      // Select explicit v2-pickle + hex + rose -> preview switches to styled V2Frame
      final v2PickleTile = find.byKey(const ValueKey('bot-avatar-char-v2-pickle'));
      await tester.ensureVisible(v2PickleTile);
      await tester.tap(v2PickleTile);
      await tester.pumpAndSettle();

      final hexChip = find.byKey(const ValueKey('bot-avatar-shape-hex'));
      await tester.ensureVisible(hexChip);
      await tester.tap(hexChip);
      await tester.pumpAndSettle();

      final roseSwatch = find.byKey(const ValueKey('bot-avatar-color-rose'));
      await tester.ensureVisible(roseSwatch);
      await tester.tap(roseSwatch);
      await tester.pumpAndSettle();

      final frame = tester.widget<BotAvatarV2CharacterFrame>(
        find.descendant(of: previewFinder, matching: find.byType(BotAvatarV2CharacterFrame)),
      );
      expect(frame.character, 'pickle');
      expect(frame.applyShapeAndColor, isTrue);
      expect(frame.shape, 'hex');
      expect(frame.colorId, 'rose');

      // Save -> POST payload carries v2-pickle / hex / rose
      await tester.tap(find.byKey(const ValueKey('bot-avatar-save-btn')));
      await tester.pumpAndSettle();
      expect(posts.length, 1);
      expect(posts.first, {'character': 'v2-pickle', 'shape': 'hex', 'color': 'rose'});
    });
  });

  group('Bot Avatar v2 Widget Rendering, Offline, Overrides, HubBot & Zero Ticker', () {
    for (final mode in [ThemeMode.light, ThemeMode.dark]) {
      testWidgets('renders all 6 auto-v2 service bots at 24/32/40/76dp in ${mode.name} with correct asset variants & frame geometry', (tester) async {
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
                          for (final id in _kAutoV2ServiceBots)
                            BotAvatarWidget(
                              key: ValueKey('v2-$id-${sz.toInt()}'),
                              peer: _autoServicePeer(id),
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
          for (final id in _kAutoV2ServiceBots) {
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

    testWidgets('offline preserves v2 character image at 0.58 opacity, role badges only show >=36dp, HubBot Concept A preserved, zero idle ticker', (tester) async {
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

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: const Scaffold(
            body: Column(
              children: [
                BotAvatarWidget(
                  key: ValueKey('lead-28'),
                  peer: peersLead,
                  size: 28,
                  forceAnimateInTest: true,
                ),
                BotAvatarWidget(
                  key: ValueKey('lead-40'),
                  peer: peersLead,
                  size: 40,
                  forceAnimateInTest: true,
                ),
                BotAvatarWidget(
                  key: ValueKey('muse-offline'),
                  peer: offlineMuse,
                  size: 40,
                  isOffline: true,
                ),
                BotAvatarWidget(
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
        tester.view.physicalSize = const Size(2200, 1480);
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
                child: SingleChildScrollView(
                  child: RepaintBoundary(
                    key: boundaryKey,
                    child: _buildComparisonBoard(brightness),
                  ),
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
          final outDir = Directory(_resolveAvatarV2ShotsDir());
          if (!outDir.existsSync()) outDir.createSync(recursive: true);
          final outFile = File(
            '${outDir.path}/mobile_avatar_v2_${brightness.name}.png',
          );
          outFile.writeAsBytesSync(byteData!.buffer.asUint8List());
          expect(outFile.existsSync(), isTrue);
          expect(outFile.lengthSync(), greaterThan(5000));
        });
      });
    }
  });
}
