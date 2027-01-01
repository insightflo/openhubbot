import 'package:flutter/material.dart';

import '../models/hub_models.dart';

/// Live behavioral animation & eye expression state for a slime avatar.
enum BotSlimeState { online, busy, offline }

/// Resolves the live [BotSlimeState] from peer [status], optional [activity],
/// and explicit [isBusy] flag (`'offline'` -> `offline`, `'busy'` or `isBusy`
/// -> `busy`, else `online`).
BotSlimeState resolveBotSlimeState({
  String? status,
  bool isBusy = false,
  String? activity,
}) {
  final cleanStatus = (status ?? '').trim().toLowerCase();
  if (cleanStatus == 'offline') return BotSlimeState.offline;
  final cleanActivity = (activity ?? '').trim().toLowerCase();
  if (isBusy ||
      cleanStatus == 'busy' ||
      cleanActivity == 'busy' ||
      cleanActivity == 'working') {
    return BotSlimeState.busy;
  }
  return BotSlimeState.online;
}

/// True when a bot's raw [activity]/[status] pair represents live engagement
/// (`busy`, `working`, `thinking`, `listening`, or `speaking`) that warrants a
/// continuous slime ticker. Idle and offline bots never drive tickers.
bool isBotActivelyEngaged({String? activity, String? status}) {
  final cleanStatus = (status ?? '').trim().toLowerCase();
  if (cleanStatus == 'offline') return false;
  if (cleanStatus == 'busy') return true;
  return switch ((activity ?? '').trim().toLowerCase()) {
    'busy' || 'working' || 'thinking' || 'listening' || 'speaking' => true,
    _ => false,
  };
}

String? hubbotCharacterOverride(String? avatarId) {
  final clean = (avatarId ?? '').trim();
  if (clean.isEmpty) return null;
  final lower = clean.toLowerCase();
  if (lower == 'hubbot' || lower == 'spark') return null;
  return clean;
}

String? hubbotColorOverride(String? avatarColor) {
  final clean = (avatarColor ?? '').trim();
  return clean.isEmpty ? null : clean;
}

/// Canonical ordered list of the 7 active Bot Avatar v2 characters.
/// Removing an ID from this list immediately falls back to the built-in
/// procedural vector slime renderer (`SlimeAvatarPainter`).
const List<String> kBotAvatarV2Characters = <String>[
  'herdr',
  'grokbot',
  'hermes',
  'muse',
  'claude',
  'openbot',
  'pickle',
];

const Set<String> kBotAvatarV2CharacterIds = <String>{
  'herdr',
  'grokbot',
  'hermes',
  'muse',
  'claude',
  'openbot',
  'pickle',
};

/// Returns true when [character] has a bundled v2 3D clay character asset.
bool isBotAvatarV2Character(String character) =>
    kBotAvatarV2CharacterIds.contains(character.trim().toLowerCase());

/// Resolves the bundled v2 PNG asset path for [character], choosing the
/// full-character portrait (`v2-full/`) for enlarged/profile/picker views
/// (`>= 64dp` or [preferFullCharacter]) and the tight face-centered crop
/// (`v2/`) for standard avatar sizes (`<= 52dp`).
String? botAvatarV2AssetPath(
  String character, {
  required double size,
  bool preferFullCharacter = false,
}) {
  final clean = character.trim().toLowerCase();
  if (!kBotAvatarV2CharacterIds.contains(clean)) return null;
  final useFull = preferFullCharacter || size >= 64.0;
  final folder = useFull ? 'v2-full' : 'v2';
  return 'assets/bot-avatars/$folder/$clean.png';
}

final RegExp _rePeersTeam = RegExp(r'(?:^|[\s:_-])peers[\s_-]*team(?:$|[\s:_-])');
final RegExp _rePaperwork = RegExp(r'(?:^|[\s:_-])paperwork(?:$|[\s:_-])');
final RegExp _rePeersWord = RegExp(r'(?:^|[\s:_-])peers(?:$|[\s:_-])');
final RegExp _reLeadHint = RegExp(r'(?:리드|\blead\b|\bherdr\b)');
final RegExp _rePeersLead = RegExp(r'peers[\s_-]*(?:lead|리드)');
final RegExp _reMuseNum = RegExp(r'(?:뮤즈|muse)[\s_-]*([1-9])(?:\b|$)');
final RegExp _reHermes = RegExp(r'(?:\bhermes\b|헤르메스)');
final RegExp _reResearcher = RegExp(r'(?:researcher|research|리서치)');
final RegExp _reDefault = RegExp(r'(?:default|기본)');
final RegExp _reOps = RegExp(r'(?:^|[\s:_-])ops(?:$|[\s:_-])|운영');
final RegExp _reCoder = RegExp(r'(?:coder|dev|개발)');
final RegExp _reEngineNum = RegExp(
  r'(?:grokbot|grok|그록|claude|클로드|openbot|오픈봇|herdr|hermes|헤르메스|pickle|피클)[\s_-]*([1-9])(?:\b|$)',
);

/// Pure deterministic non-color role badge resolver for same-engine bots
/// (1:1 parity with Web `resolveBotRoleBadge`). Uses immutable `peer.id` plus
/// role/alias hints and returns a compact 1-char code (`P`/`T`/`W`, `1`/`2`,
/// `D`/`R`) or `''` when no disambiguation badge is needed.
String resolveBotRoleBadge(PeerInfo? peer) {
  if (peer == null) return '';
  final parts = <String?>[
    peer.id,
    peer.alias,
    peer.displayName,
    peer.agentName,
    peer.role,
  ].whereType<String>().where((v) => v.trim().isNotEmpty).toList();
  if (parts.isEmpty) return '';
  final hay = parts.join(' ').toLowerCase();

  if (_rePeersTeam.hasMatch(hay)) return 'T';
  if (_rePaperwork.hasMatch(hay)) return 'W';
  if (_rePeersWord.hasMatch(hay) &&
      (_reLeadHint.hasMatch(hay) || _rePeersLead.hasMatch(hay))) {
    return 'P';
  }

  final museMatch = _reMuseNum.firstMatch(hay);
  if (museMatch != null) return museMatch.group(1)!;

  if (_reHermes.hasMatch(hay)) {
    if (_reResearcher.hasMatch(hay)) return 'R';
    if (_reDefault.hasMatch(hay)) return 'D';
    if (_reOps.hasMatch(hay)) return 'O';
    if (_reCoder.hasMatch(hay)) return 'C';
  }

  final engMatch = _reEngineNum.firstMatch(hay);
  if (engMatch != null) return engMatch.group(1)!;

  return '';
}

/// Renders one of the 7 bundled Bot Avatar v2 3D clay characters inside a
/// unified rounded-square neutral frame (`radius 8` at `<= 32dp`, `12` at
/// `>= 36dp`), with dark/light surface + `1px` rim, optional top-left
/// same-engine role badge at `>= 36dp`, offline opacity `0.58` preserving full
/// character identity, zero continuous animation ticker, and graceful fallback
/// to [fallbackBuilder].
class BotAvatarV2CharacterFrame extends StatelessWidget {
  const BotAvatarV2CharacterFrame({
    super.key,
    required this.character,
    required this.size,
    required this.fallbackBuilder,
    this.peer,
    this.isOffline = false,
    this.preferFullCharacter = false,
    this.hideRoleBadge = false,
  });

  final String character;
  final double size;
  final Widget Function() fallbackBuilder;
  final PeerInfo? peer;
  final bool isOffline;
  final bool preferFullCharacter;
  final bool hideRoleBadge;

  static const Color kDarkSurface = Color(0xFF202938);
  static const Color kDarkRim = Color(0x4794A3B8);
  static const Color kLightSurface = Color(0xFFF3F5F7);
  static const Color kLightRim = Color(0x240F172A);

  static const Color kBadgeBgDark = Color(0xFF0F172A);
  static const Color kBadgeCutoutDark = Color(0xFF0B101A);
  static const Color kBadgeBgLight = Color(0xFF1E293B);
  static const Color kBadgeCutoutLight = Color(0xFFFFFFFF);
  static const Color kBadgeFg = Color(0xFFF8FAFC);

  @override
  Widget build(BuildContext context) {
    final assetPath = botAvatarV2AssetPath(
      character,
      size: size,
      preferFullCharacter: preferFullCharacter,
    );
    if (assetPath == null) return fallbackBuilder();

    final isDark = Theme.of(context).brightness == Brightness.dark;
    final radius = size <= 32.0 ? 8.0 : 12.0;
    final useFull = preferFullCharacter || size >= 64.0;
    final roleBadge = (!hideRoleBadge && size >= 36.0)
        ? resolveBotRoleBadge(peer)
        : '';

    Widget frame = Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        color: isDark ? kDarkSurface : kLightSurface,
        borderRadius: BorderRadius.circular(radius),
        border: Border.all(
          color: isDark ? kDarkRim : kLightRim,
          width: 1.0,
        ),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular((radius - 1.0).clamp(0.0, radius)),
        child: Padding(
          padding: useFull ? const EdgeInsets.all(2.0) : EdgeInsets.zero,
          child: Image.asset(
            assetPath,
            width: size,
            height: size,
            fit: BoxFit.contain,
            filterQuality: FilterQuality.medium,
            errorBuilder: (_, _, _) => fallbackBuilder(),
          ),
        ),
      ),
    );

    if (isOffline) {
      frame = Opacity(opacity: 0.58, child: frame);
    }

    if (roleBadge.isEmpty) {
      return SizedBox(width: size, height: size, child: frame);
    }

    return SizedBox(
      width: size,
      height: size,
      child: Stack(
        clipBehavior: Clip.none,
        children: [
          frame,
          Positioned(
            top: -3,
            left: -3,
            child: ExcludeSemantics(
              child: Container(
                key: ValueKey('bot-avatar-role-badge-$roleBadge'),
                constraints: const BoxConstraints(minWidth: 15, minHeight: 15),
                padding: const EdgeInsets.symmetric(horizontal: 3.5),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: isDark ? kBadgeBgDark : kBadgeBgLight,
                  borderRadius: BorderRadius.circular(5),
                  border: Border.all(
                    color: isDark ? kBadgeCutoutDark : kBadgeCutoutLight,
                    width: 1.5,
                  ),
                ),
                child: Text(
                  roleBadge,
                  textScaler: TextScaler.noScaling,
                  style: const TextStyle(
                    fontSize: 9.5,
                    fontWeight: FontWeight.w800,
                    height: 1.0,
                    color: kBadgeFg,
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Opens a clean enlarged dialog displaying the full-body character portrait
/// (160dp) when a user taps a bot's avatar in profile/picker views.
Future<void> showBotAvatarFullPreviewDialog(
  BuildContext context, {
  required String title,
  required Widget avatar,
  String? subtitle,
}) {
  final isDark = Theme.of(context).brightness == Brightness.dark;
  return showDialog<void>(
    context: context,
    builder: (ctx) => Dialog(
      backgroundColor: isDark ? const Color(0xFF0F172A) : Colors.white,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(24, 24, 24, 18),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            avatar,
            const SizedBox(height: 14),
            Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
            ),
            if (subtitle != null && subtitle.trim().isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                subtitle,
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 12.5,
                  color: isDark
                      ? const Color(0xFF94A3B8)
                      : const Color(0xFF475569),
                ),
              ),
            ],
            const SizedBox(height: 14),
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(),
              child: const Text('닫기'),
            ),
          ],
        ),
      ),
    ),
  );
}
