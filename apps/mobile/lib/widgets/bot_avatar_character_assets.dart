import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../theme/app_theme.dart';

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

/// Canonical ordered list of the 7 bundled Bot Avatar v2 base asset keys.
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

/// Provenance of how a bot avatar character was chosen (1:1 parity with Web).
enum BotAvatarMatchSource { custom, explicitFamily, hashFallback }

/// Resolved bot avatar tuple (`character`, `shape`, `color`) with provenance
/// metadata (`isCustom`, `matchedByFamily`, `matchSource`).
class ResolvedBotAvatar {
  const ResolvedBotAvatar({
    required this.character,
    required this.shape,
    required this.color,
    required this.autoCharacter,
    required this.autoColor,
    this.isCustom = false,
    this.matchedByFamily = false,
    this.matchSource = BotAvatarMatchSource.hashFallback,
  });

  final String character;
  final String shape;
  final String color;
  final String autoCharacter;
  final String autoColor;
  final bool isCustom;
  final bool matchedByFamily;
  final BotAvatarMatchSource matchSource;

  String get assetPath => 'assets/bot-avatars/$character.png';

  @override
  bool operator ==(Object other) =>
      other is ResolvedBotAvatar &&
      other.character == character &&
      other.shape == shape &&
      other.color == color &&
      other.autoCharacter == autoCharacter &&
      other.autoColor == autoColor &&
      other.isCustom == isCustom &&
      other.matchedByFamily == matchedByFamily &&
      other.matchSource == matchSource;

  @override
  int get hashCode => Object.hash(
    character,
    shape,
    color,
    autoCharacter,
    autoColor,
    isCustom,
    matchedByFamily,
    matchSource,
  );

  @override
  String toString() => 'ResolvedBotAvatar($character, $shape, $color)';
}

/// Only completely uncustomized non-personal service bots matched by an actual
/// recognized service family auto-default to v2. Personal personas stay on
/// legacy default unless the user explicitly selects `v2-*` in the picker.
const Set<String> kBotAvatarV2AutoCharacterIds = <String>{
  'herdr',
  'grokbot',
  'hermes',
  'muse',
  'claude',
  'openbot',
};

/// Personal peer roles guarded from automatic v2 promotion unless explicitly
/// opted into `v2-*` (case-insensitive, 1:1 parity with Web).
const Set<String> kBotAvatarV2PersonalRoles = <String>{
  'pickle',
  'bui',
  'personal',
  'human',
};

/// Personal peer kinds guarded from automatic v2 promotion unless explicitly
/// opted into `v2-*` (case-insensitive, 1:1 parity with Web).
const Set<String> kBotAvatarV2PersonalKinds = <String>{
  'personal',
  'human',
};

/// True when [peer] is a personal/human persona that must never be
/// auto-promoted to a v2 service character without explicit `v2-*` opt-in.
bool isPersonalBotAvatarPeer(PeerInfo? peer) {
  if (peer == null) return false;
  final role = (peer.role ?? '').trim().toLowerCase();
  final kind = (peer.kind ?? '').trim().toLowerCase();
  return kBotAvatarV2PersonalRoles.contains(role) ||
      kBotAvatarV2PersonalKinds.contains(kind);
}

/// Metadata for one of the 7 explicit opt-in Bot Avatar v2 characters (`v2-*`).
class BotAvatarV2OptInSpec {
  const BotAvatarV2OptInSpec({
    required this.id,
    required this.baseId,
    required this.nameKo,
    required this.nameEn,
  });

  final String id;
  final String baseId;
  final String nameKo;
  final String nameEn;

  String label(AppStrings s) => s.isEnglish ? nameEn : nameKo;
}

/// Canonical 7 explicit opt-in v2 character IDs (synced 1:1 with Broker & Web).
const List<BotAvatarV2OptInSpec> kBotAvatarV2OptInCharacters =
    <BotAvatarV2OptInSpec>[
      BotAvatarV2OptInSpec(
        id: 'v2-herdr',
        baseId: 'herdr',
        nameKo: 'Herdr · 3D',
        nameEn: 'Herdr · 3D',
      ),
      BotAvatarV2OptInSpec(
        id: 'v2-grokbot',
        baseId: 'grokbot',
        nameKo: 'GrokBot · 3D',
        nameEn: 'GrokBot · 3D',
      ),
      BotAvatarV2OptInSpec(
        id: 'v2-hermes',
        baseId: 'hermes',
        nameKo: '헤르메스 · 3D',
        nameEn: 'Hermes · 3D',
      ),
      BotAvatarV2OptInSpec(
        id: 'v2-muse',
        baseId: 'muse',
        nameKo: 'Muse · 3D',
        nameEn: 'Muse · 3D',
      ),
      BotAvatarV2OptInSpec(
        id: 'v2-claude',
        baseId: 'claude',
        nameKo: 'Claude · 3D',
        nameEn: 'Claude · 3D',
      ),
      BotAvatarV2OptInSpec(
        id: 'v2-openbot',
        baseId: 'openbot',
        nameKo: 'OpenBot · 3D',
        nameEn: 'OpenBot · 3D',
      ),
      BotAvatarV2OptInSpec(
        id: 'v2-pickle',
        baseId: 'pickle',
        nameKo: '피클(Dot) · 3D',
        nameEn: 'Pickle (Dot) · 3D',
      ),
    ];

final Set<String> kBotAvatarV2OptInIds = <String>{
  for (final c in kBotAvatarV2OptInCharacters) c.id,
};

/// Returns the base v2 asset key (e.g. `'pickle'`) if [character] is a valid
/// explicit opt-in ID (`'v2-pickle'`), otherwise `null`.
String? extractBotAvatarV2OptInKey(String character) {
  final clean = character.trim().toLowerCase();
  if (!clean.startsWith('v2-')) return null;
  final base = clean.substring(3);
  return kBotAvatarV2CharacterIds.contains(base) ? base : null;
}

/// True when [character] is an explicit opt-in `v2-*` character ID.
bool isBotAvatarV2OptInCharacter(String character) =>
    extractBotAvatarV2OptInKey(character) != null;

/// Strips the `v2-` prefix from an opt-in ID so fallback slime painters and
/// shape previews inherit the matching character eyes.
String stripBotAvatarV2Prefix(String character) {
  final clean = character.trim().toLowerCase();
  final base = extractBotAvatarV2OptInKey(clean);
  return base ?? clean;
}

/// Returns true when [character] (base key or `v2-*` opt-in ID) has a bundled
/// v2 3D clay character asset.
bool isBotAvatarV2Character(String character) {
  final clean = character.trim().toLowerCase();
  return kBotAvatarV2CharacterIds.contains(clean) ||
      isBotAvatarV2OptInCharacter(clean);
}

/// Returns true when [character] is eligible for automatic v2 default rendering
/// on completely uncustomized non-personal service bots.
bool isBotAvatarV2AutoCharacter(String character) =>
    kBotAvatarV2AutoCharacterIds.contains(character.trim().toLowerCase());

BotAvatarV2OptInSpec? findBotAvatarV2OptInCharacter(String id) {
  final clean = id.trim().toLowerCase();
  for (final spec in kBotAvatarV2OptInCharacters) {
    if (spec.id == clean) return spec;
  }
  return null;
}

/// Resolved rendering decision for Bot Avatar v2 vs legacy vector slime.
class BotAvatarV2RenderPlan {
  const BotAvatarV2RenderPlan({
    required this.assetKey,
    required this.isOptIn,
    required this.applyShapeAndColor,
    this.shape = '',
    this.color = '',
  });

  final String assetKey;
  final bool isOptIn;
  final bool applyShapeAndColor;
  final String shape;
  final String color;
}

/// Single source of truth for deciding whether a bot renders a v2 3D clay
/// portrait or the legacy vector Slime renderer (1:1 parity with Web):
/// - **Rule D**: Explicit `v2-*` opt-in -> V2Frame honoring user-chosen `shape`
///   clip & subtle `color` tint rim.
/// - **Rule A**: Any explicit legacy customization (`isCustom` or widget
///   override with non-`v2-*` ID) -> legacy Slime!
/// - **Rule B**: Personal peers (`role` in `{pickle, bui, personal, human}` or
///   `kind` in `{personal, human}`) -> never auto-switched.
/// - **Rule C**: Completely uncustomized non-personal service bots in
///   `{herdr, grokbot, hermes, muse, claude, openbot}` matched by an actual
///   recognized service family ([matchedByFamily] == true, NEVER hash fallback)
///   -> neutral unified V2Frame.
BotAvatarV2RenderPlan? resolveBotAvatarV2RenderPlan({
  required String character,
  required bool isCustom,
  required String shape,
  required String color,
  PeerInfo? peer,
  bool matchedByFamily = false,
  bool forceSlime = false,
  bool hasWidgetOverride = false,
}) {
  if (forceSlime) return null;
  final clean = character.trim().toLowerCase();
  if (clean.isEmpty) return null;

  final optInKey = extractBotAvatarV2OptInKey(clean);
  if (optInKey != null) {
    final cleanShape = shape.trim().toLowerCase();
    final cleanColor = color.trim().toLowerCase();
    return BotAvatarV2RenderPlan(
      assetKey: optInKey,
      isOptIn: true,
      applyShapeAndColor: true,
      shape: cleanShape.isNotEmpty ? cleanShape : 'circle',
      color: cleanColor.isNotEmpty ? cleanColor : 'slate',
    );
  }

  if (isCustom || hasWidgetOverride) return null;

  if (isPersonalBotAvatarPeer(peer)) return null;

  if (!matchedByFamily) return null;

  if (!kBotAvatarV2AutoCharacterIds.contains(clean)) return null;

  return BotAvatarV2RenderPlan(
    assetKey: clean,
    isOptIn: false,
    applyShapeAndColor: false,
  );
}

/// Resolves the bundled v2 PNG asset path for [character] (accepts both base
/// keys like `'herdr'` and opt-in IDs like `'v2-herdr'`), choosing the
/// full-character portrait (`v2-full/`) for enlarged/profile/picker views
/// (`>= 64dp` or [preferFullCharacter]) and the tight face-centered crop
/// (`v2/`) for standard avatar sizes (`<= 52dp`).
String? botAvatarV2AssetPath(
  String character, {
  required double size,
  bool preferFullCharacter = false,
}) {
  final raw = character.trim().toLowerCase();
  final clean = extractBotAvatarV2OptInKey(raw) ?? raw;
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

Path _scaleNormalizedPath(Path normalized100, Size size) {
  final sx = size.width / 100.0;
  final sy = size.height / 100.0;
  final matrix = Float64List.fromList(<double>[
    sx, 0, 0, 0,
    0, sy, 0, 0,
    0, 0, 1, 0,
    0, 0, 0, 1,
  ]);
  return normalized100.transform(matrix);
}

class _BotAvatarV2ShapeClipper extends CustomClipper<Path> {
  const _BotAvatarV2ShapeClipper({required this.shapePath});

  final Path shapePath;

  @override
  Path getClip(Size size) => _scaleNormalizedPath(shapePath, size);

  @override
  bool shouldReclip(covariant _BotAvatarV2ShapeClipper oldClipper) =>
      oldClipper.shapePath != shapePath;
}

class _BotAvatarV2ShapeFramePainter extends CustomPainter {
  const _BotAvatarV2ShapeFramePainter({
    required this.shapePath,
    required this.fillColor,
    required this.rimColor,
    required this.strokeWidth,
  });

  final Path shapePath;
  final Color fillColor;
  final Color rimColor;
  final double strokeWidth;

  @override
  void paint(Canvas canvas, Size size) {
    final scaled = _scaleNormalizedPath(shapePath, size);
    canvas.drawPath(
      scaled,
      Paint()
        ..color = fillColor
        ..style = PaintingStyle.fill,
    );
    canvas.drawPath(
      scaled,
      Paint()
        ..color = rimColor
        ..style = PaintingStyle.stroke
        ..strokeWidth = strokeWidth
        ..strokeJoin = StrokeJoin.round,
    );
  }

  @override
  bool shouldRepaint(covariant _BotAvatarV2ShapeFramePainter oldDelegate) =>
      oldDelegate.shapePath != shapePath ||
      oldDelegate.fillColor != fillColor ||
      oldDelegate.rimColor != rimColor ||
      oldDelegate.strokeWidth != strokeWidth;
}

/// Renders one of the 7 bundled Bot Avatar v2 3D clay characters inside either:
/// - a unified neutral rounded-square frame (for auto-v2 uncustomized service
///   bots: `radius 8` at `<= 32dp`, `12` at `>= 36dp`), OR
/// - a shape-clipped & color-tinted frame (`circle`/`squircle`/`hex`/`badge` +
///   subtle color tint rim) when the user explicitly opted into a `v2-*`
///   character in the avatar picker ([applyShapeAndColor] == true).
///
/// Includes optional top-left same-engine role badge at `>= 36dp`, offline
/// opacity `0.58` preserving full character identity, zero continuous animation
/// ticker, and graceful fallback to [fallbackBuilder].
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
    this.applyShapeAndColor = false,
    this.shape = 'circle',
    this.colorId = '',
    this.tintSurfaceColor,
    this.tintRimColor,
    this.shapePath,
  });

  final String character;
  final double size;
  final Widget Function() fallbackBuilder;
  final PeerInfo? peer;
  final bool isOffline;
  final bool preferFullCharacter;
  final bool hideRoleBadge;
  final bool applyShapeAndColor;
  final String shape;
  final String colorId;
  final Color? tintSurfaceColor;
  final Color? tintRimColor;
  final Path? shapePath;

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
    final useFull = preferFullCharacter || size >= 64.0;
    final roleBadge = (!hideRoleBadge && size >= 36.0)
        ? resolveBotRoleBadge(peer)
        : '';

    final baseSurface = isDark ? kDarkSurface : kLightSurface;
    final baseRim = isDark ? kDarkRim : kLightRim;
    final surfaceColor = (applyShapeAndColor && tintSurfaceColor != null)
        ? Color.lerp(baseSurface, tintSurfaceColor, isDark ? 0.38 : 0.48)!
        : baseSurface;
    final rimColor = (applyShapeAndColor && tintRimColor != null)
        ? tintRimColor!.withValues(alpha: isDark ? 0.78 : 0.65)
        : baseRim;
    final rimWidth = applyShapeAndColor ? 1.5 : 1.0;

    final imageWidget = Image.asset(
      assetPath,
      width: size,
      height: size,
      fit: BoxFit.contain,
      filterQuality: FilterQuality.medium,
      errorBuilder: (_, _, _) => fallbackBuilder(),
    );

    Widget frame;
    if (applyShapeAndColor && shape == 'circle') {
      frame = Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: surfaceColor,
          shape: BoxShape.circle,
          border: Border.all(color: rimColor, width: rimWidth),
        ),
        child: ClipOval(
          child: Padding(
            padding: EdgeInsets.all(useFull ? (size * 0.06) : (size * 0.04)),
            child: imageWidget,
          ),
        ),
      );
    } else if (applyShapeAndColor &&
        (shape == 'hex' || shape == 'badge') &&
        shapePath != null) {
      frame = SizedBox(
        width: size,
        height: size,
        child: CustomPaint(
          foregroundPainter: _BotAvatarV2ShapeFramePainter(
            shapePath: shapePath!,
            fillColor: Colors.transparent,
            rimColor: rimColor,
            strokeWidth: rimWidth,
          ),
          painter: _BotAvatarV2ShapeFramePainter(
            shapePath: shapePath!,
            fillColor: surfaceColor,
            rimColor: Colors.transparent,
            strokeWidth: 0,
          ),
          child: ClipPath(
            clipper: _BotAvatarV2ShapeClipper(shapePath: shapePath!),
            child: Padding(
              padding: EdgeInsets.all(size * 0.09),
              child: imageWidget,
            ),
          ),
        ),
      );
    } else {
      final radius = applyShapeAndColor
          ? (size * 0.26)
          : (size <= 32.0 ? 8.0 : 12.0);
      frame = Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: surfaceColor,
          borderRadius: BorderRadius.circular(radius),
          border: Border.all(color: rimColor, width: rimWidth),
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(
            (radius - rimWidth).clamp(0.0, radius),
          ),
          child: Padding(
            padding: useFull ? const EdgeInsets.all(2.0) : EdgeInsets.zero,
            child: imageWidget,
          ),
        ),
      );
    }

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

/// Renders the explicit 7-item `3D 캐릭터 (7종)` opt-in grid inside the mobile
/// avatar picker sheet, keeping `bot_avatar.dart` compact and below its file
/// size gate.
class BotAvatarV2OptInPickerSection extends StatelessWidget {
  const BotAvatarV2OptInPickerSection({
    super.key,
    required this.s,
    required this.selectedCharacter,
    required this.accentFg,
    required this.borderCol,
    required this.cardBg,
    required this.isDark,
    required this.textScale,
    required this.saving,
    required this.onSelect,
    required this.avatarBuilder,
  });

  final AppStrings s;
  final String selectedCharacter;
  final Color accentFg;
  final Color borderCol;
  final Color cardBg;
  final bool isDark;
  final double textScale;
  final bool saving;
  final ValueChanged<String> onSelect;
  final Widget Function(BotAvatarV2OptInSpec spec) avatarBuilder;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t('3D 캐릭터 (7종)', '3D Character (7)'),
          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 8),
        LayoutBuilder(
          builder: (context, constraints) {
            final cols = (constraints.maxWidth / 86).floor().clamp(3, 5);
            final tileExtent = textScale > 1.15 ? 92.0 : 80.0;
            return GridView.builder(
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              itemCount: kBotAvatarV2OptInCharacters.length,
              gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                crossAxisCount: cols,
                mainAxisSpacing: 8,
                crossAxisSpacing: 8,
                mainAxisExtent: tileExtent,
              ),
              itemBuilder: (context, index) {
                final spec = kBotAvatarV2OptInCharacters[index];
                final selected = selectedCharacter == spec.id;
                final label = spec.label(s);
                return Semantics(
                  button: true,
                  selected: selected,
                  label: label,
                  child: Material(
                    color: selected
                        ? accentFg.withValues(alpha: isDark ? 0.18 : 0.12)
                        : cardBg,
                    borderRadius: BorderRadius.circular(AppRadius.sm),
                    child: InkWell(
                      key: ValueKey('bot-avatar-char-${spec.id}'),
                      borderRadius: BorderRadius.circular(AppRadius.sm),
                      onTap: saving ? null : () => onSelect(spec.id),
                      child: Container(
                        decoration: BoxDecoration(
                          borderRadius: BorderRadius.circular(AppRadius.sm),
                          border: Border.all(
                            color: selected ? accentFg : borderCol,
                            width: selected ? 2.0 : 1.0,
                          ),
                        ),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 4,
                          vertical: 6,
                        ),
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            avatarBuilder(spec),
                            const SizedBox(height: 4),
                            Text(
                              label,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: selected
                                    ? FontWeight.w700
                                    : FontWeight.w500,
                                color: selected ? accentFg : cs.onSurface,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                );
              },
            );
          },
        ),
        const SizedBox(height: 14),
      ],
    );
  }
}

/// Reusable online/busy/sleep preview state chip for the bot avatar picker.
class BotAvatarPreviewStateChip extends StatelessWidget {
  const BotAvatarPreviewStateChip({
    super.key,
    required this.s,
    required this.state,
    required this.selected,
    required this.label,
    required this.dotColor,
    required this.accentFg,
    required this.borderCol,
    required this.isDark,
    required this.onTap,
  });

  final AppStrings s;
  final BotSlimeState state;
  final bool selected;
  final String label;
  final Color dotColor;
  final Color accentFg;
  final Color borderCol;
  final bool isDark;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final bg = selected
        ? accentFg.withValues(alpha: isDark ? 0.22 : 0.14)
        : (isDark ? AppColors.darkBg : Colors.white).withValues(alpha: 0.65);

    return Semantics(
      button: true,
      selected: selected,
      label: s.t('표정 미리보기: $label', 'Preview state: $label'),
      child: Material(
        color: bg,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        child: InkWell(
          key: ValueKey('bot-avatar-preview-state-${state.name}'),
          borderRadius: BorderRadius.circular(AppRadius.sm),
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(AppRadius.sm),
                border: Border.all(
                  color: selected ? accentFg : borderCol,
                  width: selected ? 1.8 : 1.0,
                ),
              ),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.center,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    width: 7,
                    height: 7,
                    decoration: BoxDecoration(
                      color: dotColor,
                      shape: BoxShape.circle,
                    ),
                  ),
                  const SizedBox(width: 5),
                  Flexible(
                    child: Text(
                      label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: selected
                            ? FontWeight.w700
                            : FontWeight.w500,
                        color: selected ? accentFg : cs.onSurface,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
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
