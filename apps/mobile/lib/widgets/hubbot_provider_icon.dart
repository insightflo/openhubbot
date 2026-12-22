import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Pure-Dart provider glyphs mirroring the web dashboard's
/// `hubBotProviderIconSvg` (18x18 stroke icons). No external SVG package is
/// used; every glyph is rendered by a [CustomPainter].
class HubBotProviderIcon extends StatelessWidget {
  const HubBotProviderIcon({
    super.key,
    required this.providerId,
    this.size = 18,
    this.color,
  });

  final String providerId;
  final double size;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final resolved =
        color ??
        IconTheme.of(context).color ??
        Theme.of(context).iconTheme.color ??
        const Color(0xFF2DD4BF);
    return SizedBox(
      width: size,
      height: size,
      child: Semantics(
        label: providerId,
        child: CustomPaint(
          painter: HubBotProviderIconPainter(
            providerId: providerId,
            color: resolved,
          ),
        ),
      ),
    );
  }
}

/// Resolves the canonical icon key for [providerId] via the full alias map
/// shared with the web dashboard (Guardrail 13).
String hubBotProviderIconKey(String providerId) {
  final raw = providerId.trim().toLowerCase();
  const aliases = <String, String>{
    'chatgpt-sub': 'openai',
    'claude-sub': 'anthropic',
    'anthropic-compat': 'anthropic',
    'grok-sub': 'xai',
    'gemini-sub': 'gemini',
    'google': 'gemini',
    'kimi-coding': 'moonshot',
    'zhipu-bigmodel': 'zai',
    'oauth-bearer': 'oauth-direct',
    'custom-openai': 'openai-compat',
  };
  return aliases[raw] ?? raw;
}

class HubBotProviderIconPainter extends CustomPainter {
  const HubBotProviderIconPainter({
    required this.providerId,
    required this.color,
  });

  final String providerId;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final scale = math.min(size.width, size.height) / 18.0;
    canvas.save();
    canvas.scale(scale);
    final stroke = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.6
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    final fill = Paint()..color = color;
    final glyph = _glyphs[hubBotProviderIconKey(providerId)] ?? _glyphs[''];
    for (final shape in glyph!) {
      switch (shape) {
        case _SvgPathShape():
          final path = _parseSvgPath(shape.d);
          canvas.drawPath(path, shape.filled ? fill : stroke);
        case _SvgCircleShape():
          final center = Offset(shape.cx, shape.cy);
          if (shape.filled) {
            canvas.drawCircle(center, shape.r, fill);
          } else {
            canvas.drawCircle(center, shape.r, stroke);
          }
        case _SvgRectShape():
          final rect = RRect.fromRectAndRadius(
            Rect.fromLTWH(shape.x, shape.y, shape.w, shape.h),
            Radius.circular(shape.rx),
          );
          canvas.drawRRect(rect, stroke);
      }
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant HubBotProviderIconPainter oldDelegate) =>
      oldDelegate.providerId != providerId || oldDelegate.color != color;
}

sealed class _SvgShape {
  const _SvgShape();
}

class _SvgPathShape extends _SvgShape {
  const _SvgPathShape(this.d, {this.filled = false});
  final String d;
  final bool filled;
}

class _SvgCircleShape extends _SvgShape {
  const _SvgCircleShape(this.cx, this.cy, this.r, {this.filled = false});
  final double cx;
  final double cy;
  final double r;
  final bool filled;
}

class _SvgRectShape extends _SvgShape {
  const _SvgRectShape(this.x, this.y, this.w, this.h, this.rx);
  final double x;
  final double y;
  final double w;
  final double h;
  final double rx;
}

_SvgPathShape _p(String d, {bool fill = false}) =>
    _SvgPathShape(d, filled: fill);
_SvgCircleShape _c(double cx, double cy, double r, {bool fill = false}) =>
    _SvgCircleShape(cx, cy, r, filled: fill);
_SvgRectShape _r(double x, double y, double w, double h, double rx) =>
    _SvgRectShape(x, y, w, h, rx);

final Map<String, List<_SvgShape>> _glyphs = <String, List<_SvgShape>>{
  'openai': [
    _p('M9 2.4 14 5.3v5.4L9 13.6 4 10.7V5.3z'),
    _p('M9 5.1 11.8 6.7v3.6L9 12 6.2 10.3V6.7z'),
    _c(9, 8.5, 1.1, fill: true),
  ],
  'anthropic': [
    _p('M9 2.4v13.2'),
    _p('M2.4 9h13.2'),
    _p('M4.3 4.3l9.4 9.4'),
    _p('M13.7 4.3l-9.4 9.4'),
  ],
  'xai': [
    _p('M3.4 4.2 14.6 13.8'),
    _p('M14.6 4.2 3.4 13.8'),
    _p('M6.6 4.2h4.8'),
    _c(9, 9, 1.2, fill: true),
  ],
  'gemini': [
    _p('M9 2.2 10.6 7.4 15.8 9 10.6 10.6 9 15.8 7.4 10.6 2.2 9 7.4 7.4z'),
    _c(9, 9, .9, fill: true),
  ],
  'ocx-proxy': [
    _p('M9 2.2 14.8 5.5v7L9 15.8 3.2 12.5v-7z'),
    _p('M5.9 9h6.2'),
    _p('M10.1 7.1 12 9l-1.9 1.9'),
    _p('M7.9 10.9 6 9l1.9-1.9'),
    _c(9, 9, 1.1, fill: true),
  ],
  'deepseek': [
    _p(
      'M2.6 10.6c1.5-3 4.2-4.5 7.1-4.1 1.2.2 2.1.6 2.8 1.2l2.2-1.8-.7 3.4c-.2 2.6-2.5 4.5-5.5 4.5-2.8 0-5.2-1.4-5.9-3.2z',
    ),
    _p('M5.2 8.3c1-.6 1.8-.8 2.8-.8'),
    _c(10.4, 8.4, .8, fill: true),
  ],
  'openrouter': [
    _p('M3 4.6h2.6l3.4 4.4h6'),
    _p('M3 13.4h2.6L9 9'),
    _c(14.6, 9, 1.1, fill: true),
    _c(3, 4.6, 1),
    _c(3, 13.4, 1),
  ],
  'moonshot': [
    _p('M13.4 3.4a5.8 5.8 0 1 0 1.5 9.4 4.8 4.8 0 0 1-1.5-9.4z'),
    _c(12.8, 4.6, .7, fill: true),
  ],
  'zai': [_p('M4 4h10l-7 10h8'), _p('M4 14h2.2'), _p('M12 4h2')],
  'qwen-cloud': [
    _p(
      'M5.4 12.8a3.3 3.3 0 0 1 .2-6.5 4.5 4.5 0 0 1 8.4 1 2.8 2.8 0 0 1 .4 5.5z',
    ),
    _p('M11.8 13.4 14.4 15.8'),
  ],
  'minimax': [
    _p('M2.6 13.4V5.2l3.2 4.4L9 5.2l3.2 4.4 3.2-4.4v8.2'),
    _p('M5.8 13.4h6.4'),
  ],
  'groq': [_p('M10.4 2.2 4.4 9.8h3.4l-.9 6 6.6-8.2h-3.6z', fill: true)],
  'cerebras': [
    _r(3.6, 3.6, 10.8, 10.8, 2),
    _r(6.6, 6.6, 4.8, 4.8, .8),
    _p('M9 1.8v1.8M9 14.4v1.8M1.8 9h1.8M14.4 9h1.8'),
  ],
  'opencode': [
    _p('M6.6 5.4 3.4 9l3.2 3.6'),
    _p('M11.4 5.4 14.6 9l-3.2 3.6'),
    _p('M10.1 4.4 7.9 13.6'),
  ],
  'ollama': [
    _p('M5.4 6.2C4.6 4 4.8 3 5.8 2.8c1 0 1.6 1 2 2.4'),
    _p('M12.6 6.2c.8-2.2.6-3.2-.4-3.4-1 0-1.6 1-2 2.4'),
    _p(
      'M5.4 6.2c-.4 1.8-.4 3.6.2 5.6.8 2.4 2 3.8 3.4 3.8s2.6-1.4 3.4-3.8c.6-2 .6-3.8.2-5.6',
    ),
    _c(7.5, 8.2, .6, fill: true),
    _c(10.5, 8.2, .6, fill: true),
  ],
  'openai-compat': [
    _p('M9 2.6 14 5.4v5.2L9 13.4 4 10.6V5.4z'),
    _c(9, 8.4, 1.5),
    _p('M9 6.9V4.4'),
  ],
  'decision': [_p('M9 2.4 4.6 9.6h3.1l-1.3 6 4.9-7.6H8.3z', fill: true)],
  'oauth-direct': [
    _c(6, 9, 2.6),
    _p('M8.6 9h6.4'),
    _p('M12.4 9v2.4'),
    _p('M14.8 9v2'),
    _c(6, 9, .8, fill: true),
  ],
  'web-search': [_c(8, 8, 4.3), _p('M11.2 11.2 15 15')],
  '': [
    _r(3, 3.5, 12, 11, 2.5),
    _c(9, 7.4, 1.3),
    _p('M6.2 12.4c.7-1.3 1.6-2 2.8-2s2.1.7 2.8 2'),
  ],
};

// ---------------------------------------------------------------------------
// Minimal SVG path parser (M/L/H/V/C/A/Z + relative variants)
// ---------------------------------------------------------------------------

final RegExp _tokenRe = RegExp(
  r'[a-zA-Z]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?',
);

Path _parseSvgPath(String data) {
  final tokens = _tokenRe
      .allMatches(data)
      .map((m) => m.group(0)!)
      .toList(growable: false);
  final path = Path();
  var i = 0;
  String? command;
  var current = Offset.zero;
  var start = Offset.zero;

  double nextDouble() {
    if (i >= tokens.length) return 0;
    return double.tryParse(tokens[i++]) ?? 0;
  }

  bool hasNumber() {
    if (i >= tokens.length) return false;
    final first = tokens[i][0];
    return first != 'e' &&
        first != 'E' &&
        !(first.codeUnitAt(0) >= 65 && first.codeUnitAt(0) <= 90) &&
        !(first.codeUnitAt(0) >= 97 && first.codeUnitAt(0) <= 122);
  }

  while (i < tokens.length) {
    if (!hasNumber()) {
      command = tokens[i++];
    }
    final cmd = command;
    if (cmd == null) break;
    final rel = cmd == cmd.toLowerCase();
    final upper = cmd.toUpperCase();
    switch (upper) {
      case 'M':
        var x = nextDouble();
        var y = nextDouble();
        if (rel) {
          x += current.dx;
          y += current.dy;
        }
        current = Offset(x, y);
        start = current;
        path.moveTo(current.dx, current.dy);
        command = rel ? 'l' : 'L';
      case 'L':
        var x = nextDouble();
        var y = nextDouble();
        if (rel) {
          x += current.dx;
          y += current.dy;
        }
        current = Offset(x, y);
        path.lineTo(current.dx, current.dy);
      case 'H':
        var x = nextDouble();
        if (rel) x += current.dx;
        current = Offset(x, current.dy);
        path.lineTo(current.dx, current.dy);
      case 'V':
        var y = nextDouble();
        if (rel) y += current.dy;
        current = Offset(current.dx, y);
        path.lineTo(current.dx, current.dy);
      case 'C':
        var x1 = nextDouble();
        var y1 = nextDouble();
        var x2 = nextDouble();
        var y2 = nextDouble();
        var x = nextDouble();
        var y = nextDouble();
        if (rel) {
          x1 += current.dx;
          y1 += current.dy;
          x2 += current.dx;
          y2 += current.dy;
          x += current.dx;
          y += current.dy;
        }
        path.cubicTo(x1, y1, x2, y2, x, y);
        current = Offset(x, y);
      case 'Q':
        var x1 = nextDouble();
        var y1 = nextDouble();
        var x = nextDouble();
        var y = nextDouble();
        if (rel) {
          x1 += current.dx;
          y1 += current.dy;
          x += current.dx;
          y += current.dy;
        }
        path.quadraticBezierTo(x1, y1, x, y);
        current = Offset(x, y);
      case 'A':
        final rx = nextDouble().abs();
        final ry = nextDouble().abs();
        final xAxisRot = nextDouble();
        final largeArc = nextDouble() != 0;
        final sweep = nextDouble() != 0;
        var x = nextDouble();
        var y = nextDouble();
        if (rel) {
          x += current.dx;
          y += current.dy;
        }
        _appendArc(
          path,
          current,
          Offset(x, y),
          rx,
          ry,
          xAxisRot,
          largeArc,
          sweep,
        );
        current = Offset(x, y);
      case 'Z':
        path.close();
        current = start;
      default:
        // Unsupported command: stop parsing remaining tokens defensively.
        return path;
    }
  }
  return path;
}

/// Converts an SVG elliptical arc to cubic Bézier segments.
void _appendArc(
  Path path,
  Offset from,
  Offset to,
  double rx,
  double ry,
  double xAxisRotationDeg,
  bool largeArc,
  bool sweep,
) {
  if (rx == 0 || ry == 0 || from == to) {
    path.lineTo(to.dx, to.dy);
    return;
  }
  final phi = xAxisRotationDeg * math.pi / 180.0;
  final cosPhi = math.cos(phi);
  final sinPhi = math.sin(phi);
  final dx = (from.dx - to.dx) / 2.0;
  final dy = (from.dy - to.dy) / 2.0;
  final x1p = cosPhi * dx + sinPhi * dy;
  final y1p = -sinPhi * dx + cosPhi * dy;
  var rxSq = rx * rx;
  var rySq = ry * ry;
  final x1pSq = x1p * x1p;
  final y1pSq = y1p * y1p;
  final lambda = x1pSq / rxSq + y1pSq / rySq;
  if (lambda > 1) {
    final factor = math.sqrt(lambda);
    rx *= factor;
    ry *= factor;
    rxSq = rx * rx;
    rySq = ry * ry;
  }
  final numerator = math.max(0, rxSq * rySq - rxSq * y1pSq - rySq * x1pSq);
  final denominator = rxSq * y1pSq + rySq * x1pSq;
  final sign = largeArc == sweep ? -1.0 : 1.0;
  final coefficient = denominator == 0
      ? 0.0
      : sign * math.sqrt(numerator / denominator);
  final cxp = coefficient * (rx * y1p / ry);
  final cyp = coefficient * -(ry * x1p / rx);
  final cx = cosPhi * cxp - sinPhi * cyp + (from.dx + to.dx) / 2.0;
  final cy = sinPhi * cxp + cosPhi * cyp + (from.dy + to.dy) / 2.0;

  double angleBetween(double ux, double uy, double vx, double vy) {
    final dot = ux * vx + uy * vy;
    final len = math.sqrt((ux * ux + uy * uy) * (vx * vx + vy * vy));
    if (len == 0) return 0;
    final value = (dot / len).clamp(-1.0, 1.0);
    final angle = math.acos(value);
    final cross = ux * vy - uy * vx;
    return cross < 0 ? -angle : angle;
  }

  final theta1 = angleBetween((x1p - cxp) / rx, (y1p - cyp) / ry, 1, 0);
  var deltaTheta = angleBetween(
    (x1p - cxp) / rx,
    (y1p - cyp) / ry,
    (-x1p - cxp) / rx,
    (-y1p - cyp) / ry,
  );
  if (!sweep && deltaTheta > 0) deltaTheta -= 2 * math.pi;
  if (sweep && deltaTheta < 0) deltaTheta += 2 * math.pi;

  final segments = math.max(1, (deltaTheta.abs() / (math.pi / 2)).ceil());
  final delta = deltaTheta / segments;
  final alpha = 4 / 3 * math.tan(delta / 4);
  for (var s = 0; s < segments; s++) {
    final t1 = theta1 + s * delta;
    final t2 = t1 + delta;
    final cos1 = math.cos(t1);
    final sin1 = math.sin(t1);
    final cos2 = math.cos(t2);
    final sin2 = math.sin(t2);

    double mapX(double ex, double ey) =>
        cosPhi * rx * ex - sinPhi * ry * ey + cx;
    double mapY(double ex, double ey) =>
        sinPhi * rx * ex + cosPhi * ry * ey + cy;

    final x1 = cos1 - alpha * sin1;
    final y1 = sin1 + alpha * cos1;
    final x2 = cos2 + alpha * sin2;
    final y2 = sin2 - alpha * cos2;
    path.cubicTo(
      mapX(x1, y1),
      mapY(x1, y1),
      mapX(x2, y2),
      mapY(x2, y2),
      mapX(cos2, sin2),
      mapY(cos2, sin2),
    );
  }
}
