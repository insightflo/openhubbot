import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'chat_chart_relaxed_json.dart';

/// Native, dependency-free chat visual blocks: fenced ```svg / ```chart /
/// ```hubbot-chart / ```mermaid / ```diagram blocks rendered with pure Flutter
/// [CustomPainter] + [TextPainter]. Ordinary code fences and ```hubbot-card
/// fences are never treated as visuals.

// ---------------------------------------------------------------------------
// Segment parsing
// ---------------------------------------------------------------------------

enum ChatVisualSegmentKind { prose, chart, mermaid, svg }

class ChatVisualSegment {
  const ChatVisualSegment({
    required this.kind,
    required this.text,
    this.fenceTag,
  });

  final ChatVisualSegmentKind kind;

  /// Raw text: for prose, the prose itself; for visuals, the fenced content.
  final String text;

  /// The matched fence tag (e.g. `chart`, `svg`) — null for prose.
  final String? fenceTag;
}

/// Matches fenced visual blocks. The terminator `(?:\r?\n```|```|$)` is
/// anchored on the closing fence (or end-of-input for unterminated blocks):
/// Dart's `RegExp` has no `\z` anchor (ECMAScript semantics turn `\z` into a
/// literal `z`/`Z` match), which used to truncate bodies at the first `z`
/// (e.g. inside `font-size`) and leak the tail as raw XML prose.
const Set<String> _visualFenceTags = <String>{
  'svg',
  'chart',
  'hubbot-chart',
  'mermaid',
  'diagram',
};

final RegExp _fenceOpenRegex = RegExp(r'^[ \t]*(`{3,})(.*)$');
final RegExp _fenceCloseRegex = RegExp(r'^[ \t]*(`{3,})[ \t]*$');
final RegExp _fenceAnyTagRegex = RegExp(r'^[ \t]*`{3,}[ \t]*\S');
final RegExp _inlineChartHeaderRegex = RegExp(
  r'^[ \t]*(chart|hubbot-chart)[ \t]+((?:JSON[ \t]*\(|\{).*)$',
  caseSensitive: false,
);
final RegExp _visualOnlyHeaderRegex = RegExp(
  r'^[ \t]*(?:svg|chart|hubbot-chart|mermaid|diagram)[ \t]*$',
  caseSensitive: false,
);
final RegExp _jsonWrapperPrefixRegex = RegExp(
  r'^JSON[ \t]*\(',
  caseSensitive: false,
);
final RegExp _leadingBraceRegex = RegExp(r'^[ \t]*\{');

class _VisualFenceLine {
  const _VisualFenceLine(this.start, this.end, this.text);
  final int start;
  final int end;
  final String text;
}

class _VisualFenceRange {
  const _VisualFenceRange({
    required this.start,
    required this.end,
    required this.tag,
    required this.body,
  });

  final int start;
  final int end;
  final String tag;
  final String body;
}

/// Validates that an inline chart payload (`{...}` or `JSON({...})`) closes
/// cleanly with no trailing prose after its matching delimiter (linear-time,
/// string-aware).
bool _isCompleteInlineChartBody(String raw) {
  final s = raw.trim();
  if (s.isEmpty) return false;
  final jsonWrap = _jsonWrapperPrefixRegex.firstMatch(s);
  int start;
  var allowSemi = false;
  if (jsonWrap != null) {
    if (!_leadingBraceRegex.hasMatch(s.substring(jsonWrap.end))) return false;
    start = jsonWrap.end - 1;
    allowSemi = true;
  } else if (s.startsWith('{')) {
    start = 0;
  } else {
    return false;
  }
  final stack = <String>[];
  var i = start;
  while (i < s.length) {
    final ch = s[i];
    if (ch == '"' || ch == "'") {
      final quote = ch;
      i++;
      while (i < s.length) {
        if (s[i] == r'\') {
          i += 2;
          continue;
        }
        if (s[i] == quote) {
          i++;
          break;
        }
        i++;
      }
      continue;
    }
    if (ch == '(') {
      stack.add(')');
    } else if (ch == '{') {
      stack.add('}');
    } else if (ch == '[') {
      stack.add(']');
    } else if (ch == ')' || ch == '}' || ch == ']') {
      if (stack.isEmpty || stack.removeLast() != ch) return false;
      if (stack.isEmpty) {
        final tail = s.substring(i + 1).trim();
        return allowSemi ? (tail.isEmpty || tail == ';') : tail.isEmpty;
      }
    }
    i++;
  }
  return false;
}

/// Linear-time line scanner returning visual fence ranges. Tracks outer
/// non-visual code fences (```md, ```text, ```hubbot-card, ````md, plain ```)
/// so nested ```chart examples stay ordinary prose/code and are never treated
/// as visuals or stripped for TTS.
List<_VisualFenceRange> _scanVisualFenceRanges(String text) {
  final ranges = <_VisualFenceRange>[];
  if (text.isEmpty) return ranges;

  final lines = <_VisualFenceLine>[];
  var pos = 0;
  while (pos <= text.length) {
    final nl = text.indexOf('\n', pos);
    if (nl == -1) {
      lines.add(_VisualFenceLine(pos, text.length, text.substring(pos)));
      break;
    }
    final hasCr = nl > pos && text.codeUnitAt(nl - 1) == 13;
    final lineEnd = hasCr ? nl - 1 : nl;
    lines.add(_VisualFenceLine(pos, lineEnd, text.substring(pos, lineEnd)));
    pos = nl + 1;
  }

  bool isClosingTicks(String lineText, int minTicks) {
    final m = _fenceCloseRegex.firstMatch(lineText);
    return m != null && (m.group(1)?.length ?? 0) >= minTicks;
  }

  var i = 0;
  while (i < lines.length) {
    final line = lines[i];
    final open = _fenceOpenRegex.firstMatch(line.text);
    if (open == null) {
      i++;
      continue;
    }
    final ticks = open.group(1)!.length;
    final rest = open.group(2) ?? '';
    final inlineMatch =
        ticks == 3 ? _inlineChartHeaderRegex.firstMatch(rest) : null;
    if (inlineMatch != null) {
      var closeIdx = -1;
      for (var j = i + 1; j < lines.length; j++) {
        if (isClosingTicks(lines[j].text, ticks)) {
          closeIdx = j;
          break;
        }
        if (_fenceAnyTagRegex.hasMatch(lines[j].text)) break;
      }
      if (closeIdx != -1) {
        final buf = StringBuffer(inlineMatch.group(2) ?? '');
        for (var j = i + 1; j < closeIdx; j++) {
          buf
            ..write('\n')
            ..write(lines[j].text);
        }
        final body = buf.toString().trim();
        if (_isCompleteInlineChartBody(body)) {
          ranges.add(
            _VisualFenceRange(
              start: line.start,
              end: lines[closeIdx].end,
              tag: (inlineMatch.group(1) ?? '').toLowerCase(),
              body: body,
            ),
          );
          i = closeIdx + 1;
          continue;
        }
      }
      // Prose/meta line mentioning ```chart JSON(...) / {...} without a clean
      // closed body stays plain prose.
      i++;
      continue;
    }

    final trimmedRest = rest.trim();
    final tag =
        trimmedRest.isEmpty ? '' : trimmedRest.toLowerCase().split(RegExp(r'\s+')).first;
    final isVisualTag =
        _visualFenceTags.contains(tag) && _visualOnlyHeaderRegex.hasMatch(rest);
    var closeIdx = -1;
    for (var j = i + 1; j < lines.length; j++) {
      if (isClosingTicks(lines[j].text, ticks)) {
        closeIdx = j;
        break;
      }
    }
    if (isVisualTag) {
      final endIdx = closeIdx != -1 ? closeIdx : lines.length - 1;
      final bodyEnd = closeIdx != -1 ? closeIdx : lines.length;
      final buf = StringBuffer();
      for (var j = i + 1; j < bodyEnd; j++) {
        if (j > i + 1) buf.write('\n');
        buf.write(lines[j].text);
      }
      ranges.add(
        _VisualFenceRange(
          start: line.start,
          end: lines[endIdx].end,
          tag: tag,
          body: buf.toString(),
        ),
      );
      i = endIdx + 1;
      continue;
    }
    i = closeIdx != -1 ? closeIdx + 1 : lines.length;
  }
  return ranges;
}

/// Matches an un-fenced raw `<svg ...>...</svg>` block embedded in prose,
/// mirroring the web messenger's raw-SVG detection.
final RegExp _rawSvgRegex = RegExp(
  r'<svg[\s>][\s\S]*?</svg>',
  caseSensitive: false,
);

/// Splits [text] into ordered [ChatVisualSegment]s. Visual fences
/// (svg/chart/hubbot-chart/mermaid/diagram) become dedicated segments; for
/// parity with the web client, un-fenced raw `<svg>` blocks in prose are
/// parsed as `svg` segments too so raw XML never leaks as chat text. Every
/// other content (including ```hubbot-card, ```md, and plain code blocks)
/// stays prose.
List<ChatVisualSegment> parseChatVisualSegments(String text) {
  final fenceRanges = _scanVisualFenceRanges(text);
  // Raw <svg> blocks living inside a visual fence body are already consumed
  // by the fence match; skip them so they are not double-parsed.
  final rawSvgMatches = _rawSvgRegex
      .allMatches(text)
      .where(
        (m) => !fenceRanges.any(
          (f) => m.start >= f.start && m.end <= f.end,
        ),
      )
      .toList();
  final entries = <({int start, int end, String tag, String body})>[
    for (final f in fenceRanges)
      (start: f.start, end: f.end, tag: f.tag, body: f.body),
    for (final m in rawSvgMatches)
      (start: m.start, end: m.end, tag: 'svg', body: m.group(0) ?? ''),
  ]..sort((a, b) => a.start.compareTo(b.start));

  final segments = <ChatVisualSegment>[];
  var cursor = 0;
  for (final entry in entries) {
    // Guard against overlapping entries: never rewind the cursor.
    if (entry.start < cursor) continue;
    if (entry.start > cursor) {
      segments.add(
        ChatVisualSegment(
          kind: ChatVisualSegmentKind.prose,
          text: text.substring(cursor, entry.start),
        ),
      );
    }
    segments.add(
      ChatVisualSegment(
        kind: _kindForFenceTag(entry.tag),
        text: entry.body,
        fenceTag: entry.tag,
      ),
    );
    cursor = entry.end;
  }
  if (cursor < text.length) {
    segments.add(
      ChatVisualSegment(
        kind: ChatVisualSegmentKind.prose,
        text: text.substring(cursor),
      ),
    );
  }
  return segments;
}

ChatVisualSegmentKind _kindForFenceTag(String tag) {
  switch (tag) {
    case 'svg':
      return ChatVisualSegmentKind.svg;
    case 'chart':
    case 'hubbot-chart':
      return ChatVisualSegmentKind.chart;
    case 'mermaid':
    case 'diagram':
    default:
      return ChatVisualSegmentKind.mermaid;
  }
}

/// True when [text] contains at least one visual fence block or an un-fenced
/// raw `<svg>` block.
bool hasChatVisualBlocks(String text) {
  if (_scanVisualFenceRanges(text).isNotEmpty) return true;
  return _rawSvgRegex.hasMatch(text.trim());
}

/// Removes visual fence blocks and raw `<svg>` blocks so TTS never reads
/// JSON/SVG/Mermaid aloud.
String stripVisualBlocksForTts(String text) {
  final ranges = _scanVisualFenceRanges(text);
  final withoutFences = ranges.isEmpty
      ? text
      : (() {
          final buf = StringBuffer();
          var cursor = 0;
          for (final r in ranges) {
            if (r.start < cursor) continue;
            buf
              ..write(text.substring(cursor, r.start))
              ..write(' ');
            cursor = r.end;
          }
          buf.write(text.substring(cursor));
          return buf.toString();
        })();
  return withoutFences.replaceAllMapped(_rawSvgRegex, (_) => ' ');
}

// ---------------------------------------------------------------------------
// Chart model + parser
// ---------------------------------------------------------------------------

enum ChatChartType { bar, horizontalBar, line, donut, pie, progress }

class ChatChartItem {
  const ChatChartItem({
    required this.label,
    required this.value,
    this.max,
    this.color,
    this.note,
  });

  final String label;
  final double value;
  final double? max;
  final Color? color;
  final String? note;
}

class ChatChartSeries {
  const ChatChartSeries({required this.label, required this.values, this.color});

  final String label;
  final List<double> values;
  final Color? color;
}

class ChatChartSpec {
  const ChatChartSpec({
    required this.type,
    required this.items,
    this.series = const [],
    this.title,
    this.subtitle,
    this.unit,
  });

  final ChatChartType type;
  final List<ChatChartItem> items;
  final List<ChatChartSeries> series;
  final String? title;
  final String? subtitle;
  final String? unit;
}

Color? _tryParseColor(Object? v) {
  if (v is! String) return null;
  return parseSvgColor(v, fallback: null);
}

double? _tryParseDouble(Object? v) {
  if (v is num) return v.toDouble();
  if (v is String) return double.tryParse(v.trim());
  return null;
}

ChatChartType _chartTypeFromString(String s) {
  switch (s.trim().toLowerCase()) {
    case 'bar':
    case 'vertical_bar':
    case 'column':
      return ChatChartType.bar;
    case 'horizontal_bar':
    case 'hbar':
    case 'bar_h':
      return ChatChartType.horizontalBar;
    case 'line':
      return ChatChartType.line;
    case 'donut':
    case 'doughnut':
      return ChatChartType.donut;
    case 'pie':
      return ChatChartType.pie;
    case 'progress':
    case 'progress_bar':
      return ChatChartType.progress;
    default:
      throw const FormatException('unknown chart type');
  }
}

/// Parses chart JSON. Returns null on malformed input (never throws).
ChatChartSpec? parseChatChartSpec(String source) {
  try {
    final decoded = decodeRelaxedChartJson(source);
    if (decoded is! Map<String, dynamic>) return null;
    final typeRaw = decoded['type'];
    if (typeRaw is! String || typeRaw.trim().isEmpty) return null;
    final type = _chartTypeFromString(typeRaw);

    final items = <ChatChartItem>[];
    final rawItems = decoded['items'];
    if (rawItems is List) {
      for (final e in rawItems) {
        if (e is! Map) continue;
        final label = e['label'];
        final value = _tryParseDouble(e['value']);
        if (label is! String || value == null) continue;
        items.add(
          ChatChartItem(
            label: label,
            value: value,
            max: _tryParseDouble(e['max']),
            color: _tryParseColor(e['color']),
            note: e['note'] is String ? e['note'] as String : null,
          ),
        );
      }
    }
    if (items.isEmpty) {
      final labels = decoded['labels'];
      final values = decoded['values'];
      if (labels is List && values is List) {
        final n = math.min(labels.length, values.length);
        for (var i = 0; i < n; i++) {
          final label = labels[i];
          final value = _tryParseDouble(values[i]);
          if (label is String && value != null) {
            items.add(ChatChartItem(label: label, value: value));
          }
        }
      }
    }

    final series = <ChatChartSeries>[];
    final rawSeries = decoded['series'];
    if (rawSeries is List) {
      for (final e in rawSeries) {
        if (e is! Map) continue;
        final label = e['label'] is String ? e['label'] as String : '';
        final values = (e['values'] is List ? e['values'] as List : const [])
            .map(_tryParseDouble)
            .whereType<double>()
            .toList();
        if (values.isEmpty) continue;
        series.add(
          ChatChartSeries(label: label, values: values, color: _tryParseColor(e['color'])),
        );
      }
    }

    if (items.isEmpty && series.isEmpty) return null;
    if (type == ChatChartType.line && series.isEmpty && items.isNotEmpty) {
      series.add(
        ChatChartSeries(
          label: '',
          values: items.map((i) => i.value).toList(),
        ),
      );
    }
    return ChatChartSpec(
      type: type,
      items: items,
      series: series,
      title: decoded['title'] is String ? decoded['title'] as String : null,
      subtitle: decoded['subtitle'] is String
          ? decoded['subtitle'] as String
          : null,
      unit: decoded['unit'] is String ? decoded['unit'] as String : null,
    );
  } catch (_) {
    return null;
  }
}

// ---------------------------------------------------------------------------
// Mermaid model + parser
// ---------------------------------------------------------------------------

enum MermaidNodeShape { box, round, pill, diamond, bare }

class MermaidNode {
  MermaidNode({
    required this.id,
    required this.label,
    required this.shape,
    required this.index,
  });

  final String id;
  final String label;
  final MermaidNodeShape shape;
  final int index;

  double width = 0;
  double height = 0;
  double x = 0; // center
  double y = 0; // center
}

enum MermaidEdgeStyle { solid, dashed, thick, plain }

class MermaidEdge {
  const MermaidEdge({
    required this.fromIndex,
    required this.toIndex,
    required this.style,
    this.label,
  });

  final int fromIndex;
  final int toIndex;
  final MermaidEdgeStyle style;
  final String? label;
}

class MermaidParticipant {
  MermaidParticipant({required this.label, required this.index});

  final String label;
  final int index;

  double x = 0;
  double labelWidth = 0;
}

enum MermaidMessageStyle { solid, dashed }

class MermaidMessage {
  const MermaidMessage({
    required this.fromIndex,
    required this.toIndex,
    required this.label,
    required this.style,
  });

  final int fromIndex;
  final int toIndex;
  final String label;
  final MermaidMessageStyle style;
}

class MermaidDiagram {
  MermaidDiagram({required this.isSequence});

  final bool isSequence;

  // Flowchart fields
  final Map<String, MermaidNode> nodesById = {};
  final List<MermaidNode> nodes = [];
  final List<MermaidEdge> edges = [];
  String direction = 'TD';

  // Sequence fields
  final List<MermaidParticipant> participants = [];
  final List<MermaidMessage> messages = [];

  double width = 0;
  double height = 0;
}

final RegExp _mermaidEdgeToken = RegExp(
  r'(==>|-->|->|-\.->|---)',
);

/// Splits [line] into alternating [node, edgeToken, node, ...] parts,
/// keeping the edge tokens in the result (Dart's [String.split] drops them).
List<String> _splitEdgeChain(String line) {
  final out = <String>[];
  var cursor = 0;
  for (final m in _mermaidEdgeToken.allMatches(line)) {
    if (m.start > cursor) out.add(line.substring(cursor, m.start));
    out.add(m.group(0)!);
    cursor = m.end;
  }
  if (cursor < line.length) out.add(line.substring(cursor));
  return out;
}

MermaidEdgeStyle? _matchEdgeStyle(String token) {
  final t = token.replaceAll(' ', '');
  switch (t) {
    case '-->':
    case '->':
      return MermaidEdgeStyle.solid;
    case '-.->':
      return MermaidEdgeStyle.dashed;
    case '==>':
      return MermaidEdgeStyle.thick;
    case '---':
      return MermaidEdgeStyle.plain;
    default:
      return null;
  }
}

String _stripMatchingOuterQuotes(String value) {
  final trimmed = value.trim();
  if (trimmed.length >= 2) {
    final first = trimmed[0];
    final last = trimmed[trimmed.length - 1];
    if ((first == '"' || first == "'") && first == last) {
      return trimmed.substring(1, trimmed.length - 1).trim();
    }
  }
  return trimmed;
}

String _stripNodeClassSuffix(String value) =>
    value.replaceFirst(RegExp(r':::[A-Za-z0-9_.-]+\s*$'), '').trim();

MermaidNodeShape _shapeFromBrackets(String inner) {
  final s = inner.trim();
  if (s.startsWith('((') && s.endsWith('))')) {
    return MermaidNodeShape.round;
  }
  if (s.startsWith('[[') && s.endsWith(']]')) {
    return MermaidNodeShape.box;
  }
  if (s.startsWith('{{') && s.endsWith('}}')) {
    return MermaidNodeShape.diamond;
  }
  if (s.startsWith('([') && s.endsWith('])')) {
    return MermaidNodeShape.pill;
  }
  if (s.startsWith('[(') && s.endsWith(')]')) {
    return MermaidNodeShape.box;
  }
  if (s.startsWith('[') && s.endsWith(']')) {
    return MermaidNodeShape.box;
  }
  if (s.startsWith('(') && s.endsWith(')')) {
    return MermaidNodeShape.round;
  }
  if (s.startsWith('{') && s.endsWith('}')) {
    return MermaidNodeShape.diamond;
  }
  return MermaidNodeShape.bare;
}

String _stripShape(String inner) {
  final s = inner.trim();
  for (final pair in [
    ('((', '))'),
    ('[[', ']]'),
    ('{{', '}}'),
    ('([', '])'),
    ('[(', ')]'),
    ('[', ']'),
    ('(', ')'),
    ('{', '}'),
  ]) {
    final open = pair.$1;
    final close = pair.$2;
    if (s.startsWith(open) &&
        s.endsWith(close) &&
        s.length >= open.length + close.length) {
      return _stripMatchingOuterQuotes(
        s.substring(open.length, s.length - close.length),
      );
    }
  }
  return _stripMatchingOuterQuotes(s);
}

/// Parses a Mermaid flowchart/graph or sequenceDiagram. Returns null when the
/// source is malformed or unsupported (never throws).
MermaidDiagram? parseMermaidDiagram(String source) {
  final lines = source
      .split('\n')
      .map((l) => l.trim())
      .where((l) => l.isNotEmpty && !l.startsWith('%%'))
      .toList();
  if (lines.isEmpty) return null;

  final header = lines.first;
  final headerLower = header.toLowerCase();
  if (headerLower.startsWith('sequencediagram')) {
    return _parseSequence(lines.skip(1));
  }
  if (headerLower.startsWith('flowchart') || headerLower.startsWith('graph')) {
    final diagram = _parseFlowchart(lines.skip(1));
    if (diagram == null) return null;
    final parts = header.split(RegExp(r'\s+'));
    if (parts.length >= 2) {
      final dir = parts[1].toUpperCase();
      if (dir == 'TB' || dir == 'TD' || dir == 'LR' || dir == 'RL') {
        diagram.direction = dir;
      }
    }
    return diagram;
  }
  return null;
}

(String, String) _splitNodeSpec(String s) {
  final cleaned = _stripNodeClassSuffix(s);
  final m = RegExp(r'^([\w\-]+)\s*(.*)$').firstMatch(cleaned);
  if (m == null) return (cleaned, cleaned);
  final id = m.group(1)!;
  final inner = m.group(2)!.trim();
  return (id, inner.isEmpty ? id : inner);
}

MermaidDiagram? _parseFlowchart(Iterable<String> bodyLines) {
  final diagram = MermaidDiagram(isSequence: false);
  MermaidNode node(String rawId, String inner) {
    final id = rawId.toLowerCase();
    final existing = diagram.nodesById[id];
    if (existing != null) return existing;
    final cleanInner = _stripNodeClassSuffix(inner);
    final stripped = _stripShape(cleanInner).trim();
    final n = MermaidNode(
      id: id,
      label: stripped.isEmpty ? id : stripped,
      shape: stripped.isEmpty
          ? MermaidNodeShape.bare
          : _shapeFromBrackets(cleanInner),
      index: diagram.nodes.length,
    );
    diagram.nodesById[id] = n;
    diagram.nodes.add(n);
    return n;
  }

  for (final rawLine in bodyLines) {
    final line = rawLine.trim();
    if (line.isEmpty) continue;
    if (line.toLowerCase() == 'end' ||
        RegExp(
          r'^(?:classDef|class|style|linkStyle|click|direction|subgraph)\b',
          caseSensitive: false,
        ).hasMatch(line)) {
      continue;
    }
    // Canonicalize inline edge-label forms (`-- text -->`, `-. text .->`,
    // `== text ==>`) into the pipe form `-->|text|`.
    final canon = line
        .replaceAllMapped(
          RegExp(r'--\s+([^|>]+?)\s+-->'),
          (m) => '-->|${m.group(1)}|',
        )
        .replaceAllMapped(
          RegExp(r'-\.\s+([^|>]+?)\s+\.->'),
          (m) => '-.->|${m.group(1)}|',
        )
        .replaceAllMapped(
          RegExp(r'==\s+([^|>]+?)\s+==>'),
          (m) => '==>|${m.group(1)}|',
        );
    final parts = _splitEdgeChain(canon);
    if (parts.length >= 3) {
      // Edge chain: A --> B --> C (with optional labels).
      final firstSpec = _splitNodeSpec(parts.first);
      var cursor = node(firstSpec.$1, firstSpec.$2);
      var i = 1;
      while (i < parts.length) {
        final style = _matchEdgeStyle(parts[i]);
        if (style == null) break;
        if (i + 1 >= parts.length) break;
        var rest = parts[i + 1].trim();
        String? edgeLabel;
        final pipe = RegExp(r'^\|([^|]*)\|\s*(.*)$').firstMatch(rest);
        if (pipe != null) {
          edgeLabel = pipe.group(1)?.trim();
          rest = pipe.group(2)!.trim();
        }
        if (rest.isEmpty) {
          // Label-only part; the real target follows the next edge token.
          i += 2;
          if (i >= parts.length) break;
          rest = parts[i].trim();
        }
        if (rest.isEmpty) break;
        final spec = _splitNodeSpec(rest);
        final nextNode = node(spec.$1, spec.$2);
        diagram.edges.add(
          MermaidEdge(
            fromIndex: cursor.index,
            toIndex: nextNode.index,
            style: style,
            label: (edgeLabel == null || edgeLabel.isEmpty) ? null : edgeLabel,
          ),
        );
        cursor = nextNode;
        i += 2;
      }
      continue;
    }
    // Standalone node declaration.
    final m = RegExp(r'^([\w\-]+)\s*(.+)$').firstMatch(line);
    if (m != null) {
      node(m.group(1)!, m.group(2)!.trim());
    } else {
      final spec = _splitNodeSpec(line);
      node(spec.$1, spec.$2);
    }
  }
  if (diagram.nodes.isEmpty) return null;
  return diagram;
}

MermaidDiagram? _parseSequence(Iterable<String> bodyLines) {
  final diagram = MermaidDiagram(isSequence: true);
  final ids = <String, int>{};
  void participant(String id, String label) {
    if (ids.containsKey(id)) return;
    ids[id] = diagram.participants.length;
    diagram.participants.add(
      MermaidParticipant(label: label.trim().isEmpty ? id : label.trim(), index: ids[id]!),
    );
  }

  for (final line in bodyLines) {
    if (line.isEmpty) continue;
    final p = RegExp(
      r'^participant\s+([\w\-]+)(?:\s+as\s+(.+))?$',
      caseSensitive: false,
    ).firstMatch(line);
    if (p != null) {
      participant(p.group(1)!, p.group(2) ?? p.group(1)!);
      continue;
    }
    final msg = RegExp(
      r'^([A-Za-z0-9_]+)\s*(-{2}>>|->>|->|--)\s*([A-Za-z0-9_]+)\s*:\s*(.+)$',
    ).firstMatch(line);
    if (msg != null) {
      final from = msg.group(1)!;
      final to = msg.group(3)!;
      participant(from, from);
      participant(to, to);
      final token = msg.group(2)!;
      diagram.messages.add(
        MermaidMessage(
          fromIndex: ids[from]!,
          toIndex: ids[to]!,
          label: msg.group(4)!.trim(),
          style: token == '-->>' || token == '--'
              ? MermaidMessageStyle.dashed
              : MermaidMessageStyle.solid,
        ),
      );
    }
  }
  if (diagram.participants.isEmpty) return null;
  return diagram;
}

// ---------------------------------------------------------------------------
// SVG model + sanitized parser
// ---------------------------------------------------------------------------

enum SvgShapeKind { rect, circle, ellipse, line, polyline, polygon, path }

class SvgShape {
  const SvgShape({
    required this.kind,
    required this.attributes,
    required this.translateX,
    required this.translateY,
  });

  final SvgShapeKind kind;
  final Map<String, String> attributes;
  final double translateX;
  final double translateY;
}

class SvgTextRun {
  const SvgTextRun({
    required this.text,
    required this.x,
    required this.y,
    required this.fontSize,
    required this.fontWeight,
    required this.anchor,
    required this.fill,
    required this.opacity,
  });

  final String text;
  final double x;
  final double y;
  final double fontSize;
  final FontWeight fontWeight;
  final String anchor; // start | middle | end
  final String fill;
  final double opacity;
}

class SvgDocument {
  const SvgDocument({
    required this.width,
    required this.height,
    required this.shapes,
    required this.texts,
  });

  final double width;
  final double height;
  final List<SvgShape> shapes;
  final List<SvgTextRun> texts;
}

const Set<String> _svgAllowedElements = {
  'svg',
  'g',
  'rect',
  'circle',
  'ellipse',
  'line',
  'polyline',
  'polygon',
  'path',
  'text',
  'tspan',
  'title',
  'desc',
};

const Set<String> _svgBlockedElements = {'script', 'foreignobject'};

const Set<String> _svgAllowedAttributes = {
  'x',
  'y',
  'width',
  'height',
  'rx',
  'ry',
  'cx',
  'cy',
  'r',
  'x1',
  'y1',
  'x2',
  'y2',
  'points',
  'd',
  'fill',
  'stroke',
  'stroke-width',
  'stroke-opacity',
  'fill-opacity',
  'opacity',
  'viewbox',
  'font-size',
  'font-weight',
  'text-anchor',
  'dx',
  'dy',
  'transform',
};

class _SvgToken {
  const _SvgToken(this.kind, this.name, this.attrs, this.text);
  final String kind; // 'open' | 'close' | 'selfclose' | 'text'
  final String name;
  final Map<String, String> attrs;
  final String text;
}

List<_SvgToken> _tokenizeSvg(String source) {
  final tokens = <_SvgToken>[];
  final tagRe = RegExp(r'<(/?)([a-zA-Z][a-zA-Z0-9:_\-]*)((?:\s+[^<>]*?)?)(/?)>');
  var cursor = 0;
  for (final m in tagRe.allMatches(source)) {
    if (m.start > cursor) {
      final text = source.substring(cursor, m.start);
      if (text.trim().isNotEmpty) tokens.add(_SvgToken('text', '', const {}, text));
    }
    final closing = m.group(1) == '/';
    final selfClosing = m.group(4) == '/';
    final name = (m.group(2) ?? '').toLowerCase();
    final attrs = <String, String>{};
    final attrRe = RegExp(
      r'''([\w:.\-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s"'=<>`]+))''',
    );
    for (final a in attrRe.allMatches(m.group(3) ?? '')) {
      final key = (a.group(1) ?? '').toLowerCase();
      final value = a.group(3) ?? a.group(4) ?? a.group(5) ?? '';
      // Sanitization: drop event handlers and URL/reference attributes.
      if (key.startsWith('on')) continue;
      if (key == 'href' || key == 'xlink:href' || key == 'src') continue;
      if (key == 'style') continue;
      attrs[key] = value;
    }
    tokens.add(
      _SvgToken(
        closing ? 'close' : (selfClosing ? 'selfclose' : 'open'),
        name,
        attrs,
        '',
      ),
    );
    cursor = m.end;
  }
  if (cursor < source.length) {
    final text = source.substring(cursor);
    if (text.trim().isNotEmpty) tokens.add(_SvgToken('text', '', const {}, text));
  }
  return tokens;
}

/// Parses and sanitizes an SVG document. Blocked elements (`<script>`,
/// `<foreignObject>`) are dropped entirely, `on*` handlers and external URLs
/// are removed, and only allowlisted elements/attributes survive. Returns
/// null on malformed input (never throws).
SvgDocument? parseSvgDocument(String source) {
  try {
    final tokens = _tokenizeSvg(source);
    var viewBoxW = 0.0;
    var viewBoxH = 0.0;
    final shapes = <SvgShape>[];
    final texts = <SvgTextRun>[];

    final translateStack = <Offset>[const Offset(0, 0)];
    var blockedDepth = 0;
    final elementStack = <String>[];

    // Text accumulation state.
    var inText = false;
    var textX = 0.0;
    var textY = 0.0;
    var textFontSize = 14.0;
    var textFontWeight = FontWeight.w400;
    var textAnchor = 'start';
    var textFill = 'currentColor';
    var textOpacity = 1.0;

    void flushText() {
      inText = false;
    }

    for (final t in tokens) {
      if (t.kind == 'text') {
        if (inText && blockedDepth == 0 && t.text.trim().isNotEmpty) {
          final dx = _translateX(translateStack);
          final dy = _translateY(translateStack);
          texts.add(
            SvgTextRun(
              text: _decodeXmlEntities(t.text.trim()),
              x: textX + dx,
              y: textY + dy,
              fontSize: textFontSize,
              fontWeight: textFontWeight,
              anchor: textAnchor,
              fill: textFill,
              opacity: textOpacity,
            ),
          );
        }
        continue;
      }
      if (blockedDepth > 0) {
        if (t.kind == 'open' && _svgBlockedElements.contains(t.name)) {
          blockedDepth++;
        } else if (t.kind == 'close') {
          blockedDepth--;
        }
        continue;
      }
      if (t.kind == 'open' && _svgBlockedElements.contains(t.name)) {
        blockedDepth = 1;
        continue;
      }
      if (t.kind == 'close') {
        if (elementStack.isNotEmpty) {
          final top = elementStack.removeLast();
          if (top == 'g' && translateStack.length > 1) translateStack.removeLast();
          if (top == 'text') flushText();
        }
        continue;
      }
      if (!_svgAllowedElements.contains(t.name)) continue;
      final attrs = <String, String>{};
      for (final e in t.attrs.entries) {
        if (_svgAllowedAttributes.contains(e.key)) attrs[e.key] = e.value;
      }

      if (t.name == 'svg') {
        final vb = _parseViewBox(attrs['viewbox']);
        if (vb != null) {
          viewBoxW = vb.$1;
          viewBoxH = vb.$2;
        }
        final w = double.tryParse((attrs['width'] ?? '').replaceAll(RegExp(r'[a-z%]+'), ''));
        final h = double.tryParse((attrs['height'] ?? '').replaceAll(RegExp(r'[a-z%]+'), ''));
        if (viewBoxW <= 0 && w != null && w > 0) viewBoxW = w;
        if (viewBoxH <= 0 && h != null && h > 0) viewBoxH = h;
        if (t.kind == 'open') elementStack.add('svg');
        continue;
      }
      if (t.name == 'title' || t.name == 'desc') {
        // Skip content nodes (they carry no visuals).
        continue;
      }
      if (t.name == 'g') {
        final translate = _parseTranslate(attrs['transform']);
        translateStack.add(
          translateStack.last + (translate ?? Offset.zero),
        );
        if (t.kind == 'open') elementStack.add('g');
        continue;
      }
      if (t.name == 'text') {
        if (t.kind == 'close') {
          flushText();
          continue;
        }
        inText = true;
        textX = _parseSvgLength(attrs['x']) ?? 0;
        textY = _parseSvgLength(attrs['y']) ?? 0;
        textFontSize = _parseSvgLength(attrs['font-size']) ?? 14;
        textFontWeight = _parseFontWeight(attrs['font-weight']);
        textAnchor = (attrs['text-anchor'] ?? 'start').toLowerCase();
        textFill = attrs['fill'] ?? 'currentColor';
        textOpacity = _parseOpacity(attrs);
        if (t.kind == 'open') elementStack.add('text');
        continue;
      }
      if (t.name == 'tspan') {
        if (inText && t.kind != 'close') {
          final nx = _parseSvgLength(attrs['x']) ?? textX;
          final ny = _parseSvgLength(attrs['y']) ?? textY;
          final ddx = _parseSvgLength(attrs['dx']) ?? 0;
          final ddy = _parseSvgLength(attrs['dy']) ?? 0;
          textX = nx + ddx;
          textY = ny + ddy;
          if (attrs.containsKey('font-size')) {
            textFontSize = _parseSvgLength(attrs['font-size']) ?? textFontSize;
          }
          if (attrs.containsKey('fill')) textFill = attrs['fill']!.toLowerCase();
        }
        continue;
      }

      // Visual shape elements.
      final kind = switch (t.name) {
        'rect' => SvgShapeKind.rect,
        'circle' => SvgShapeKind.circle,
        'ellipse' => SvgShapeKind.ellipse,
        'line' => SvgShapeKind.line,
        'polyline' => SvgShapeKind.polyline,
        'polygon' => SvgShapeKind.polygon,
        'path' => SvgShapeKind.path,
        _ => null,
      };
      if (kind == null) continue;
      if (t.kind == 'close') continue;
      shapes.add(
        SvgShape(
          kind: kind,
          attributes: attrs,
          translateX: _translateX(translateStack),
          translateY: _translateY(translateStack),
        ),
      );
    }

    if (viewBoxW <= 0) viewBoxW = 600;
    if (viewBoxH <= 0) viewBoxH = 340;
    return SvgDocument(
      width: viewBoxW,
      height: viewBoxH,
      shapes: shapes,
      texts: texts,
    );
  } catch (_) {
    return null;
  }
}

double? _parseSvgLength(String? raw) {
  if (raw == null) return null;
  final cleaned = raw.trim().replaceFirst(RegExp(r'(?:px|pt)$', caseSensitive: false), '');
  return double.tryParse(cleaned);
}

double _translateX(List<Offset> stack) => stack.isEmpty ? 0 : stack.last.dx;
double _translateY(List<Offset> stack) => stack.isEmpty ? 0 : stack.last.dy;

(double, double)? _parseViewBox(String? value) {
  if (value == null) return null;
  final parts = value
      .split(RegExp(r'[\s,]+'))
      .map(double.tryParse)
      .whereType<double>()
      .toList();
  if (parts.length != 4) return null;
  if (parts[2] <= 0 || parts[3] <= 0) return null;
  return (parts[2], parts[3]);
}

Offset? _parseTranslate(String? transform) {
  if (transform == null) return null;
  final m = RegExp(
    r'translate\(\s*(-?[\d.]+)\s*(?:[, ]\s*(-?[\d.]+)\s*)?\)',
    caseSensitive: false,
  ).firstMatch(transform);
  if (m == null) return null;
  final x = double.tryParse(m.group(1) ?? '') ?? 0;
  final y = double.tryParse(m.group(2) ?? '') ?? 0;
  return Offset(x, y);
}

FontWeight _parseFontWeight(String? value) {
  switch ((value ?? '').trim().toLowerCase()) {
    case 'bold':
    case '700':
    case '800':
    case '900':
      return FontWeight.w700;
    case '600':
      return FontWeight.w600;
    case '500':
      return FontWeight.w500;
    case '300':
    case '200':
    case '100':
      return FontWeight.w300;
    default:
      return FontWeight.w400;
  }
}

double _parseOpacity(Map<String, String> attrs) {
  final candidates = [
    attrs['opacity'],
    attrs['fill-opacity'],
  ].whereType<String>();
  for (final c in candidates) {
    final v = double.tryParse(c);
    if (v != null) return v.clamp(0.0, 1.0);
  }
  return 1.0;
}

String _decodeXmlEntities(String s) => s
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&quot;', '"')
    .replaceAll('&apos;', "'")
    .replaceAll('&amp;', '&');

// ---------------------------------------------------------------------------
// Color parsing
// ---------------------------------------------------------------------------

const Map<String, int> _namedColors = {
  'black': 0xFF000000,
  'white': 0xFFFFFFFF,
  'red': 0xFFFF0000,
  'green': 0xFF008000,
  'blue': 0xFF0000FF,
  'yellow': 0xFFFFFF00,
  'orange': 0xFFFFA500,
  'purple': 0xFF800080,
  'pink': 0xFFFFC0CB,
  'gray': 0xFF808080,
  'grey': 0xFF808080,
  'brown': 0xFFA52A2A,
  'cyan': 0xFF00FFFF,
  'magenta': 0xFFFF00FF,
  'navy': 0xFF000080,
  'teal': 0xFF008080,
  'silver': 0xFFC0C0C0,
  'gold': 0xFFFFD700,
};

/// Parses an SVG/CSS color string (`#RGB`, `#RRGGBB`, `rgb(...)`, named,
/// `currentColor`, `none`). Returns [fallback] (default black) when unparseable.
Color? parseSvgColor(String value, {Color? fallback}) {
  final v = value.trim().toLowerCase();
  if (v == 'none') return null;
  if (v == 'currentcolor') return fallback ?? const Color(0xFF000000);
  if (v.startsWith('#')) {
    var hex = v.substring(1);
    if (hex.length == 3) {
      hex = hex.split('').map((c) => c + c).join();
    }
    if (hex.length == 6) {
      final parsed = int.tryParse('FF$hex', radix: 16);
      if (parsed != null) return Color(parsed);
    }
    if (hex.length == 8) {
      final parsed = int.tryParse(hex, radix: 16);
      if (parsed != null) return Color(parsed);
    }
    return fallback;
  }
  final rgb = RegExp(r'^rgba?\(([^)]+)\)$').firstMatch(v);
  if (rgb != null) {
    final parts = rgb
        .group(1)!
        .split(',')
        .map((s) => double.tryParse(s.trim()))
        .whereType<double>()
        .toList();
    if (parts.length >= 3) {
      return Color.fromARGB(
        255,
        parts[0].round().clamp(0, 255),
        parts[1].round().clamp(0, 255),
        parts[2].round().clamp(0, 255),
      );
    }
  }
  final named = _namedColors[v];
  if (named != null) return Color(named);
  return fallback;
}

// ---------------------------------------------------------------------------
// Shared text helpers
// ---------------------------------------------------------------------------

const List<FontFeature> _tabular = [FontFeature.tabularFigures()];

TextStyle _numStyle(double size, Color color, {FontWeight weight = FontWeight.w600}) =>
    TextStyle(
      fontSize: size,
      color: color,
      fontWeight: weight,
      fontFeatures: _tabular,
    );

TextPainter _layoutText(
  String text,
  TextStyle style, {
  double maxWidth = double.infinity,
  TextScaler scaler = TextScaler.noScaling,
}) {
  final tp = TextPainter(
    text: TextSpan(text: text, style: style),
    textDirection: TextDirection.ltr,
    textScaler: scaler,
    maxLines: 1,
  );
  tp.layout(maxWidth: maxWidth);
  return tp;
}

double _fmtValue(double v, String? unit) {
  if (v == v.roundToDouble()) return v;
  return double.parse(v.toStringAsFixed(1));
}

String _valueLabel(double v, String? unit) {
  final s = switch (_fmtValue(v, unit)) {
    double d when d == d.roundToDouble() => d.round().toString(),
    _ => _fmtValue(v, unit).toString(),
  };
  return unit == null || unit.isEmpty ? s : '$s$unit';
}

// ---------------------------------------------------------------------------
// Chart painter
// ---------------------------------------------------------------------------

class ChatChartCanvas extends StatelessWidget {
  const ChatChartCanvas({super.key, required this.spec, required this.isDark});

  final ChatChartSpec spec;
  final bool isDark;

  static const Size logicalSize = Size(600, 340);

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return CustomPaint(
      key: ValueKey('chat-chart-canvas-${spec.type.name}'),
      size: logicalSize,
      painter: ChatChartPainter(spec: spec, isDark: isDark, colorScheme: cs),
    );
  }
}

class ChatChartPainter extends CustomPainter {
  ChatChartPainter({
    required this.spec,
    required this.isDark,
    required this.colorScheme,
  });

  final ChatChartSpec spec;
  final bool isDark;
  final ColorScheme colorScheme;

  static const Size logicalSize = Size(600, 340);

  List<Color> get palette => [
        colorScheme.primary,
        colorScheme.tertiary,
        colorScheme.secondary,
        colorScheme.primaryFixedDim,
        colorScheme.tertiaryFixedDim,
        colorScheme.secondaryFixedDim,
      ];

  Color get gridColor => (isDark ? Colors.white : Colors.black).withValues(alpha: 0.10);
  Color get axisLabelColor => colorScheme.onSurface.withValues(alpha: 0.65);
  Color get valueColor => colorScheme.onSurface.withValues(alpha: 0.85);

  @override
  void paint(Canvas canvas, Size size) {
    switch (spec.type) {
      case ChatChartType.bar:
        _paintBar(canvas, size);
      case ChatChartType.horizontalBar:
        _paintHorizontalBar(canvas, size);
      case ChatChartType.line:
        _paintLine(canvas, size);
      case ChatChartType.donut:
      case ChatChartType.pie:
        _paintDonut(canvas, size);
      case ChatChartType.progress:
        _paintProgress(canvas, size);
    }
  }

  double _maxValue() {
    var maxV = 0.0;
    for (final s in spec.series) {
      for (final v in s.values) {
        if (v.isFinite) maxV = math.max(maxV, v.abs());
      }
    }
    for (final i in spec.items) {
      if (i.value.isFinite) maxV = math.max(maxV, i.value.abs());
    }
    if (maxV <= 0) maxV = 1;
    return maxV;
  }

  void _subtitle(Canvas canvas, Size size) {
    final sub = spec.subtitle;
    if (sub == null || sub.trim().isEmpty) return;
    final tp = _layoutText(sub, TextStyle(fontSize: 13, color: axisLabelColor));
    tp.paint(canvas, Offset((size.width - tp.width) / 2, 8));
  }

  void _paintBar(Canvas canvas, Size size) {
    _subtitle(canvas, size);
    final items = spec.items;
    if (items.isEmpty) return;
    final left = 46.0;
    final top = spec.subtitle == null ? 16.0 : 32.0;
    final bottom = size.height - 34;
    final plotW = size.width - left - 12;
    final plotH = bottom - top;
    final maxV = _maxValue();

    for (var g = 0; g <= 4; g++) {
      final y = top + plotH * (1 - g / 4);
      final line = Paint()
        ..color = gridColor
        ..strokeWidth = 1;
      canvas.drawLine(Offset(left, y), Offset(left + plotW, y), line);
      final tp = _layoutText(
        _valueLabel(maxV * g / 4, spec.unit),
        _numStyle(10, axisLabelColor, weight: FontWeight.w500),
      );
      tp.paint(canvas, Offset(left - 6 - tp.width, y - tp.height / 2));
    }

    final slot = plotW / items.length;
    final barW = math.min(56.0, slot * 0.62);
    for (var i = 0; i < items.length; i++) {
      final item = items[i];
      final cx = left + slot * (i + 0.5);
      final h = (item.value / maxV).clamp(0.0, 1.0) * plotH;
      final rect = RRect.fromRectAndRadius(
        Rect.fromLTRB(cx - barW / 2, bottom - h, cx + barW / 2, bottom),
        const Radius.circular(5),
      );
      final paint = Paint()
        ..color = item.color ?? palette[i % palette.length]
        ..isAntiAlias = true;
      canvas.drawRRect(rect, paint);
      final vtp = _layoutText(
        _valueLabel(item.value, spec.unit),
        _numStyle(11, valueColor),
        maxWidth: slot,
      );
      vtp.paint(canvas, Offset(cx - vtp.width / 2, bottom - h - vtp.height - 4));
      final ltp = _layoutText(
        item.label,
        TextStyle(fontSize: 11, color: axisLabelColor),
        maxWidth: slot,
      );
      ltp.paint(canvas, Offset(cx - ltp.width / 2, bottom + 8));
    }
  }

  void _paintHorizontalBar(Canvas canvas, Size size) {
    _subtitle(canvas, size);
    final items = spec.items;
    if (items.isEmpty) return;
    final labelW = 130.0;
    final left = labelW + 10;
    final top = spec.subtitle == null ? 14.0 : 32.0;
    final rowH = math.min(44.0, (size.height - top - 10) / items.length);
    final plotW = size.width - left - 84;
    final maxV = _maxValue();
    for (var i = 0; i < items.length; i++) {
      final item = items[i];
      final y = top + rowH * i;
      final ltp = _layoutText(
        item.label,
        TextStyle(fontSize: 12, color: colorScheme.onSurface.withValues(alpha: 0.85)),
        maxWidth: labelW,
      );
      ltp.paint(canvas, Offset(labelW - ltp.width, y + (rowH - ltp.height) / 2));
      final track = Paint()
        ..color = gridColor
        ..strokeWidth = rowH * 0.5
        ..strokeCap = StrokeCap.round;
      final barY = y + rowH / 2;
      canvas.drawLine(Offset(left, barY), Offset(left + plotW, barY), track);
      final w = (item.value / maxV).clamp(0.0, 1.0) * plotW;
      final bar = Paint()
        ..color = item.color ?? palette[i % palette.length]
        ..strokeWidth = rowH * 0.5
        ..strokeCap = StrokeCap.round;
      canvas.drawLine(Offset(left, barY), Offset(left + w, barY), bar);
      final vtp = _layoutText(
        _valueLabel(item.value, spec.unit),
        _numStyle(12, valueColor),
      );
      vtp.paint(
        canvas,
        Offset(left + plotW + 84 - vtp.width - 4, barY - vtp.height / 2),
      );
    }
  }

  void _paintLine(Canvas canvas, Size size) {
    _subtitle(canvas, size);
    final labels = spec.items.map((i) => i.label).toList();
    final left = 46.0;
    final top = spec.subtitle == null ? 16.0 : 32.0;
    final bottom = size.height - 34;
    final plotW = size.width - left - 12;
    final plotH = bottom - top;
    final maxV = _maxValue();
    for (var g = 0; g <= 4; g++) {
      final y = top + plotH * (1 - g / 4);
      final line = Paint()
        ..color = gridColor
        ..strokeWidth = 1;
      canvas.drawLine(Offset(left, y), Offset(left + plotW, y), line);
      final tp = _layoutText(
        _valueLabel(maxV * g / 4, spec.unit),
        _numStyle(10, axisLabelColor, weight: FontWeight.w500),
      );
      tp.paint(canvas, Offset(left - 6 - tp.width, y - tp.height / 2));
    }
    final count = math.max(
      labels.isNotEmpty ? labels.length : 0,
      spec.series.fold<int>(0, (m, s) => math.max(m, s.values.length)),
    );
    if (count == 0) return;
    Offset point(int i, double v) => Offset(
          left + plotW * (count == 1 ? 0.5 : i / (count - 1)),
          top + plotH * (1 - (v / maxV).clamp(0.0, 1.0)),
        );
    for (var si = 0; si < spec.series.length; si++) {
      final series = spec.series[si];
      final color = series.color ?? palette[si % palette.length];
      final pts = <Offset>[
        for (var i = 0; i < series.values.length; i++) point(i, series.values[i]),
      ];
      if (pts.isEmpty) continue;
      final area = Path()..addPolygon(pts + [Offset(pts.last.dx, bottom), Offset(pts.first.dx, bottom)], true);
      canvas.drawPath(
        area,
        Paint()
          ..color = color.withValues(alpha: 0.14)
          ..isAntiAlias = true,
      );
      final line = Path()..addPolygon(pts, false);
      canvas.drawPath(
        line,
        Paint()
          ..color = color
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.4
          ..strokeCap = StrokeCap.round
          ..strokeJoin = StrokeJoin.round
          ..isAntiAlias = true,
      );
      for (final p in pts) {
        canvas.drawCircle(p, 3.6, Paint()..color = color);
        canvas.drawCircle(
          p,
          3.6,
          Paint()
            ..color = colorScheme.surface
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.6,
        );
      }
    }
    if (labels.isNotEmpty) {
      for (var i = 0; i < labels.length && i < count; i++) {
        final p = point(i, 0);
        final tp = _layoutText(
          labels[i],
          TextStyle(fontSize: 11, color: axisLabelColor),
          maxWidth: plotW / count + 12,
        );
        tp.paint(canvas, Offset(p.dx - tp.width / 2, bottom + 8));
      }
    }
  }

  void _paintDonut(Canvas canvas, Size size) {
    _subtitle(canvas, size);
    final items = spec.items;
    if (items.isEmpty) return;
    final total = items.fold<double>(0, (s, i) => s + math.max(0, i.value));
    final isPie = spec.type == ChatChartType.pie;
    final cx = 128.0;
    final cy = (size.height - (spec.subtitle == null ? 0 : 16)) / 2;
    final radius = math.min(92.0, size.height * 0.30);
    final stroke = isPie ? 0.0 : radius * 0.52;
    final rect = Rect.fromCircle(center: Offset(cx, cy), radius: radius);
    var start = -math.pi / 2;
    for (var i = 0; i < items.length; i++) {
      final item = items[i];
      final fraction = total <= 0 ? 1 / items.length : math.max(0, item.value) / total;
      final sweep = fraction * 2 * math.pi;
      if (sweep > 0) {
        canvas.drawArc(
          rect,
          start,
          sweep - 0.02,
          false,
          Paint()
            ..color = item.color ?? palette[i % palette.length]
            ..style = isPie ? PaintingStyle.fill : PaintingStyle.stroke
            ..strokeWidth = stroke
            ..strokeCap = StrokeCap.butt
            ..isAntiAlias = true,
        );
      }
      start += sweep;
    }
    if (!isPie) {
      final tp = _layoutText(
        _valueLabel(total, spec.unit),
        _numStyle(17, valueColor, weight: FontWeight.w700),
      );
      tp.paint(canvas, Offset(cx - tp.width / 2, cy - tp.height / 2));
    }
    // Legend column.
    final legendX = 250.0;
    var ly = spec.subtitle == null ? 18.0 : 34.0;
    final legendW = size.width - legendX - 10;
    final rowH = math.min(30.0, (size.height - ly - 8) / items.length);
    for (var i = 0; i < items.length; i++) {
      final item = items[i];
      final color = item.color ?? palette[i % palette.length];
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromCenter(center: Offset(legendX + 7, ly + rowH * i + rowH / 2 - 2), width: 10, height: 10),
          const Radius.circular(3),
        ),
        Paint()..color = color,
      );
      final pct = total <= 0 ? 0 : math.max(0, item.value) / total * 100;
      final labelTp = _layoutText(
        item.label,
        TextStyle(fontSize: 12, color: colorScheme.onSurface.withValues(alpha: 0.85)),
        maxWidth: legendW * 0.55,
      );
      labelTp.paint(canvas, Offset(legendX + 20, ly + rowH * i + (rowH - labelTp.height) / 2));
      final valTp = _layoutText(
        '${_valueLabel(item.value, spec.unit)} (${pct.round()}%)',
        _numStyle(12, valueColor),
        maxWidth: legendW * 0.42,
      );
      valTp.paint(
        canvas,
        Offset(size.width - 10 - valTp.width, ly + rowH * i + (rowH - valTp.height) / 2),
      );
    }
  }

  void _paintProgress(Canvas canvas, Size size) {
    _subtitle(canvas, size);
    final items = spec.items;
    if (items.isEmpty) return;
    final left = 16.0;
    final right = size.width - 16;
    final top = spec.subtitle == null ? 18.0 : 34.0;
    final rowH = math.min(60.0, (size.height - top - 8) / items.length);
    for (var i = 0; i < items.length; i++) {
      final item = items[i];
      final y = top + rowH * i;
      final maxV = item.max ?? 100;
      final ratio = maxV <= 0 ? 0.0 : (item.value / maxV).clamp(0.0, 1.0);
      final labelTp = _layoutText(
        item.label,
        TextStyle(fontSize: 12.5, color: colorScheme.onSurface.withValues(alpha: 0.9)),
        maxWidth: right - left,
      );
      labelTp.paint(canvas, Offset(left, y + 2));
      final pctTp = _layoutText(
        '${(ratio * 100).round()}%',
        _numStyle(12.5, valueColor),
      );
      pctTp.paint(canvas, Offset(right - pctTp.width, y + 2));
      final trackY = y + labelTp.height + 12;
      final trackRect = RRect.fromRectAndRadius(
        Rect.fromLTRB(left, trackY, right, trackY + 8),
        const Radius.circular(4),
      );
      canvas.drawRRect(
        trackRect,
        Paint()..color = gridColor,
      );
      final barRect = RRect.fromRectAndRadius(
        Rect.fromLTRB(left, trackY, left + (right - left) * ratio, trackY + 8),
        const Radius.circular(4),
      );
      canvas.drawRRect(
        barRect,
        Paint()
          ..color = item.color ?? colorScheme.primary
          ..isAntiAlias = true,
      );
      if (item.note != null && item.note!.trim().isNotEmpty) {
        final noteTp = _layoutText(
          item.note!.trim(),
          TextStyle(fontSize: 11, color: axisLabelColor),
          maxWidth: right - left,
        );
        noteTp.paint(canvas, Offset(left, trackY + 14));
      }
    }
  }

  @override
  bool shouldRepaint(ChatChartPainter oldDelegate) =>
      oldDelegate.spec != spec || oldDelegate.isDark != isDark;
}

// ---------------------------------------------------------------------------
// Mermaid layout + painter
// ---------------------------------------------------------------------------

class ChatMermaidCanvas extends StatelessWidget {
  const ChatMermaidCanvas({super.key, required this.diagram, required this.isDark});

  final MermaidDiagram diagram;
  final bool isDark;

  @override
  Widget build(BuildContext context) {
    final model = MermaidLayout.compute(diagram, Theme.of(context).colorScheme);
    return CustomPaint(
      key: ValueKey(
        'chat-mermaid-canvas-${diagram.isSequence ? 'seq' : 'flow'}',
      ),
      size: Size(model.width, model.height),
      painter: ChatMermaidPainter(model: model, isDark: isDark),
    );
  }
}

class MermaidLayout {
  MermaidLayout._({
    required this.diagram,
    required this.width,
    required this.height,
    required this.colorScheme,
  }) : isSequence = diagram.isSequence;

  final MermaidDiagram diagram;
  final bool isSequence;
  final double width;
  final double height;
  final ColorScheme colorScheme;

  static const double nodePaddingX = 18;
  static const double nodePaddingY = 10;
  static const double nodeGapX = 64;
  static const double nodeGapY = 56;
  static const double participantGap = 120;

  static MermaidLayout compute(MermaidDiagram diagram, ColorScheme cs) {
    if (diagram.isSequence) {
      return _computeSequence(diagram, cs);
    }
    return _computeFlow(diagram, cs);
  }

  static MermaidLayout _computeSequence(MermaidDiagram diagram, ColorScheme cs) {
    final participants = diagram.participants;
    final labelW = <double>[
      for (final p in participants)
        _layoutText(
          p.label,
          TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: cs.onSurface),
        ).width +
            24,
    ];
    final colW = <double>[
      for (var i = 0; i < participants.length; i++)
        math.max(participantGap, labelW[i]),
    ];
    var x = colW.first / 2;
    for (var i = 0; i < participants.length; i++) {
      participants[i].x = x;
      participants[i].labelWidth = labelW[i];
      x += colW[i];
    }
    final top = 34.0;
    final msgGap = 46.0;
    final height = top + diagram.messages.length * msgGap + 24;
    return MermaidLayout._(
      diagram: diagram,
      width: x - colW.last / 2 + 12,
      height: math.max(height, 120),
      colorScheme: cs,
    );
  }

  static MermaidLayout _computeFlow(MermaidDiagram diagram, ColorScheme cs) {
    final nodes = diagram.nodes;
    final style = TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: cs.onSurface);
    for (final n in nodes) {
      final tp = _layoutText(n.label, style, maxWidth: 240);
      n.width = tp.width + nodePaddingX * 2;
      n.height = tp.height + nodePaddingY * 2;
      if (n.shape == MermaidNodeShape.diamond) {
        n.width *= 1.7;
        n.height *= 2.0;
      }
    }

    // Longest-path layering (topological-ish; cycles tolerated).
    final layer = List<int>.filled(nodes.length, 0);
    final incoming = List<int>.filled(nodes.length, 0);
    for (final e in diagram.edges) {
      if (e.toIndex != e.fromIndex) incoming[e.toIndex]++;
    }
    final queue = <int>[
      for (var i = 0; i < nodes.length; i++)
        if (incoming[i] == 0) i,
    ];
    final seen = <int>{};
    while (queue.isNotEmpty) {
      final i = queue.removeAt(0);
      if (!seen.add(i)) continue;
      for (final e in diagram.edges) {
        if (e.fromIndex == i && e.toIndex != i) {
          layer[e.toIndex] = math.max(layer[e.toIndex], layer[i] + 1);
          if (--incoming[e.toIndex] <= 0) queue.add(e.toIndex);
        }
      }
    }
    for (var i = 0; i < nodes.length; i++) {
      if (!seen.contains(i)) layer[i] = layer[i]; // cycle members keep current layer
    }

    final isLR = diagram.direction == 'LR' || diagram.direction == 'RL';
    final layers = <int, List<int>>{};
    for (var i = 0; i < nodes.length; i++) {
      layers.putIfAbsent(layer[i], () => []).add(i);
    }
    final sortedLayerKeys = layers.keys.toList()..sort();

    // Offsets along the primary axis.
    final layerOffsets = <int, double>{};
    final layerSizes = <int, double>{};
    for (final key in sortedLayerKeys) {
      final members = layers[key]!;
      final size = members.fold<double>(0, (s, i) {
        final n = nodes[i];
        return s + (isLR ? n.width : n.height);
      });
      layerSizes[key] = size;
      if (key == sortedLayerKeys.first) {
        layerOffsets[key] = 0;
      } else {
        final prev = sortedLayerKeys[sortedLayerKeys.indexOf(key) - 1];
        layerOffsets[key] = layerOffsets[prev]! +
            layerSizes[prev]! +
            (isLR ? nodeGapX : nodeGapY);
      }
    }

    final crossMax = <int, double>{};
    for (final key in sortedLayerKeys) {
      var m = 0.0;
      for (final i in layers[key]!) {
        final n = nodes[i];
        m = math.max(m, isLR ? n.height : n.width);
      }
      crossMax[key] = m;
    }
    final crossTotal = crossMax.values.fold<double>(0, (s, v) => math.max(s, v));
    final primaryTotal = layerOffsets[sortedLayerKeys.last]! +
        layerSizes[sortedLayerKeys.last]!;
    final width = isLR ? primaryTotal + 16 : crossTotal + 32;
    final height = isLR ? crossTotal + 16 : primaryTotal + 16;

    for (final key in sortedLayerKeys) {
      var pos = layerOffsets[key]!;
      final crossCenter = crossMax[key]! / 2 + 12;
      for (final i in layers[key]!) {
        final n = nodes[i];
        if (isLR) {
          n.x = pos + n.width / 2 + 8;
          n.y = crossCenter;
          pos += n.width;
        } else {
          n.x = crossCenter;
          n.y = pos + n.height / 2 + 8;
          pos += n.height;
        }
      }
    }
    return MermaidLayout._(
      diagram: diagram,
      width: math.max(width, 60),
      height: math.max(height, 60),
      colorScheme: cs,
    );
  }
}

class ChatMermaidPainter extends CustomPainter {
  ChatMermaidPainter({required this.model, required this.isDark});

  final MermaidLayout model;
  final bool isDark;

  @override
  void paint(Canvas canvas, Size size) {
    if (model.isSequence) {
      _paintSequence(canvas, size);
    } else {
      _paintFlow(canvas, size);
    }
  }

  ColorScheme get cs => model.colorScheme;

  void _paintFlow(Canvas canvas, Size size) {
    final nodes = model.diagram.nodes;
    // Edges first.
    for (final e in model.diagram.edges) {
      final from = nodes[e.fromIndex];
      final to = nodes[e.toIndex];
      final start = _portPoint(from, to);
      final end = _portPoint(to, from, incoming: false);
      final paint = Paint()
        ..color = cs.onSurface.withValues(alpha: 0.6)
        ..strokeWidth = e.style == MermaidEdgeStyle.thick ? 3.0 : 1.6
        ..strokeCap = StrokeCap.round
        ..isAntiAlias = true;
      if (e.style == MermaidEdgeStyle.dashed) {
        _dashedLine(canvas, start, end, paint);
      } else {
        canvas.drawLine(start, end, paint);
      }
      if (e.style != MermaidEdgeStyle.plain) {
        _arrowHead(canvas, end, (end - start).direction, paint);
      }
      if (e.label != null && e.label!.trim().isNotEmpty) {
        _edgeLabelPill(canvas, (start + end) / 2 - const Offset(0, 1), e.label!);
      }
    }
    // Nodes.
    for (final n in nodes) {
      final rect = Rect.fromCenter(
        center: Offset(n.x, n.y),
        width: n.width,
        height: n.height,
      );
      final fill = Paint()
        ..color = cs.surfaceContainerHighest.withValues(alpha: 0.9)
        ..isAntiAlias = true;
      final stroke = Paint()
        ..color = cs.primary.withValues(alpha: 0.75)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.4
        ..isAntiAlias = true;
      final path = Path();
      switch (n.shape) {
        case MermaidNodeShape.box:
          path.addRRect(RRect.fromRectAndRadius(rect, const Radius.circular(6)));
        case MermaidNodeShape.round:
          path.addRRect(RRect.fromRectAndRadius(rect, const Radius.circular(14)));
        case MermaidNodeShape.pill:
          path.addRRect(RRect.fromRectAndRadius(rect, Radius.circular(rect.height / 2)));
        case MermaidNodeShape.diamond:
          path.moveTo(rect.center.dx, rect.top);
          path.lineTo(rect.right, rect.center.dy);
          path.lineTo(rect.center.dx, rect.bottom);
          path.lineTo(rect.left, rect.center.dy);
          path.close();
        case MermaidNodeShape.bare:
          path.addRRect(RRect.fromRectAndRadius(rect, const Radius.circular(4)));
      }
      canvas.drawPath(path, fill);
      canvas.drawPath(path, stroke);
      final tp = _layoutText(
        n.label,
        TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: cs.onSurface),
        maxWidth: n.width,
      );
      tp.paint(canvas, Offset(n.x - tp.width / 2, n.y - tp.height / 2));
    }
  }

  Offset _portPoint(MermaidNode from, MermaidNode to, {bool incoming = true}) {
    final dx = to.x - from.x;
    final dy = to.y - from.y;
    final vertical = dy.abs() >= dx.abs();
    if (vertical) {
      return Offset(from.x, from.y + (dy >= 0 ? from.height / 2 : -from.height / 2));
    }
    return Offset(from.x + (dx >= 0 ? from.width / 2 : -from.width / 2), from.y);
  }

  void _arrowHead(Canvas canvas, Offset tip, double direction, Paint paint) {
    final p = Path()
      ..moveTo(tip.dx, tip.dy)
      ..lineTo(
        tip.dx - 10 * math.cos(direction - 0.42),
        tip.dy - 10 * math.sin(direction - 0.42),
      )
      ..lineTo(
        tip.dx - 10 * math.cos(direction + 0.42),
        tip.dy - 10 * math.sin(direction + 0.42),
      )
      ..close();
    canvas.drawPath(p, Paint()..color = paint.color..isAntiAlias = true);
  }

  void _dashedLine(Canvas canvas, Offset a, Offset b, Paint paint) {
    const dash = 6.0;
    const gap = 4.0;
    final total = (b - a).distance;
    final dir = (b - a) / (total == 0 ? 1 : total);
    var d = 0.0;
    var drawing = true;
    while (d < total) {
      final len = math.min(drawing ? dash : gap, total - d);
      if (drawing) {
        canvas.drawLine(a + dir * d, a + dir * (d + len), paint);
      }
      d += len;
      drawing = !drawing;
    }
  }

  void _edgeLabelPill(Canvas canvas, Offset center, String label) {
    final tp = _layoutText(
      label,
      TextStyle(fontSize: 11, color: cs.onSurface.withValues(alpha: 0.9)),
    );
    final rect = RRect.fromRectAndRadius(
      Rect.fromCenter(
        center: center,
        width: tp.width + 12,
        height: tp.height + 6,
      ),
      const Radius.circular(9),
    );
    canvas.drawRRect(
      rect,
      Paint()..color = cs.surface.withValues(alpha: 0.95)..isAntiAlias = true,
    );
    canvas.drawRRect(
      rect,
      Paint()
        ..color = cs.outlineVariant.withValues(alpha: 0.8)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1,
    );
    tp.paint(canvas, Offset(center.dx - tp.width / 2, center.dy - tp.height / 2));
  }

  void _paintSequence(Canvas canvas, Size size) {
    final participants = model.diagram.participants;
    final boxH = 30.0;
    for (final p in participants) {
      final rect = RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(p.x, 16), width: p.labelWidth, height: boxH),
        const Radius.circular(8),
      );
      canvas.drawRRect(
        rect,
        Paint()..color = cs.surfaceContainerHighest.withValues(alpha: 0.95)..isAntiAlias = true,
      );
      canvas.drawRRect(
        rect,
        Paint()
          ..color = cs.primary.withValues(alpha: 0.7)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.4,
      );
      final tp = _layoutText(
        p.label,
        TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: cs.onSurface),
      );
      tp.paint(canvas, Offset(p.x - tp.width / 2, 16 - tp.height / 2));
      // Lifeline.
      final line = Paint()
        ..color = cs.onSurface.withValues(alpha: 0.28)
        ..strokeWidth = 1;
      _dashedLine(canvas, Offset(p.x, 16 + boxH / 2), Offset(p.x, size.height - 8), line);
    }

    var y = 62.0;
    for (final m in model.diagram.messages) {
      final from = participants[m.fromIndex];
      final to = participants[m.toIndex];
      final self = from.index == to.index;
      final paint = Paint()
        ..color = cs.onSurface.withValues(alpha: 0.72)
        ..strokeWidth = 1.7
        ..strokeCap = StrokeCap.round;
      final start = Offset(from.x, y);
      if (self) {
        canvas.drawLine(start, Offset(start.dx + 26, start.dy), paint);
        canvas.drawLine(Offset(start.dx + 26, start.dy), Offset(start.dx + 26, start.dy + 16), paint);
        final back = Offset(start.dx, start.dy + 16);
        canvas.drawLine(Offset(start.dx + 26, start.dy + 16), back, paint);
        _arrowHead(canvas, back, math.pi, paint);
        _edgeLabelPill(canvas, Offset(start.dx + 13, start.dy - 12), m.label);
        y += 46;
        continue;
      }
      final end = Offset(to.x, y);
      if (m.style == MermaidMessageStyle.dashed) {
        _dashedLine(canvas, start, end, paint);
      } else {
        canvas.drawLine(start, end, paint);
      }
      _arrowHead(canvas, end, (end - start).direction, paint);
      _edgeLabelPill(canvas, Offset((start.dx + end.dx) / 2, y - 12), m.label);
      y += 46;
    }
  }

  @override
  bool shouldRepaint(ChatMermaidPainter oldDelegate) =>
      oldDelegate.model != model || oldDelegate.isDark != isDark;
}

// ---------------------------------------------------------------------------
// SVG painter
// ---------------------------------------------------------------------------

class ChatSvgCanvas extends StatelessWidget {
  const ChatSvgCanvas({super.key, required this.document});

  final SvgDocument document;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    // The canvas is laid out at document coordinates (callers wrap it in a
    // FittedBox / InteractiveViewer for scaling), so text runs can be real
    // Text widgets: they stay in sync with the painted shapes, land in the
    // widget tree for tests, and become accessible to screen readers.
    return SizedBox(
      key: const ValueKey('chat-svg-canvas'),
      width: document.width,
      height: document.height,
      child: MediaQuery.withNoTextScaling(
        child: Stack(
          alignment: Alignment.topLeft,
          clipBehavior: Clip.none,
          children: [
            Positioned.fill(
              child: CustomPaint(
                painter: ChatSvgPainter(
                  document: document,
                  colorScheme: cs,
                ),
              ),
            ),
            for (final run in document.texts)
              _SvgTextRunView(run: run, colorScheme: cs),
          ],
        ),
      ),
    );
  }
}

/// Renders one sanitized SVG `<text>` run as a positioned [Text] widget at
/// document coordinates, matching the painter's anchor/centering math.
class _SvgTextRunView extends StatelessWidget {
  const _SvgTextRunView({required this.run, required this.colorScheme});

  final SvgTextRun run;
  final ColorScheme colorScheme;

  @override
  Widget build(BuildContext context) {
    final color =
        parseSvgColor(run.fill, fallback: colorScheme.onSurface) ??
            colorScheme.onSurface;
    final style = TextStyle(
      fontSize: run.fontSize,
      fontWeight: run.fontWeight,
      color: color.withValues(alpha: run.opacity),
    );
    final tp = _layoutText(run.text, style);
    final dx = switch (run.anchor) {
      'middle' => run.x - tp.width / 2,
      'end' => run.x - tp.width,
      _ => run.x,
    };
    return Transform.translate(
      offset: Offset(dx, run.y - tp.height / 2),
      child: SizedBox(
        width: math.max(tp.width, 1),
        child: Text(
          run.text,
          maxLines: 1,
          softWrap: false,
          overflow: TextOverflow.visible,
          style: style,
        ),
      ),
    );
  }
}

class ChatSvgPainter extends CustomPainter {
  ChatSvgPainter({required this.document, required this.colorScheme});

  final SvgDocument document;
  final ColorScheme colorScheme;

  @override
  void paint(Canvas canvas, Size size) {
    final scale = size.width / document.width;
    canvas.save();
    canvas.scale(scale, scale);
    for (final shape in document.shapes) {
      _paintShape(canvas, shape);
    }
    // Text runs are rendered as real Text widgets by [ChatSvgCanvas]; the
    // painter only draws the shape layer.
    canvas.restore();
  }

  Color defaultFill() => colorScheme.onSurface.withValues(alpha: 0.85);

  void _paintShape(Canvas canvas, SvgShape shape) {
    final attrs = shape.attributes;
    final fillValue = attrs['fill']?.toLowerCase();
    final usesFill = fillValue != 'none' || !attrs.containsKey('fill');
    final fill = parseSvgColor(attrs['fill'] ?? 'currentColor', fallback: defaultFill());
    final stroke = parseSvgColor(attrs['stroke'] ?? 'none', fallback: null);
    final strokeWidth = _parseSvgLength(attrs['stroke-width']) ?? 1.5;
    final opacity = _shapeOpacity(attrs);
    final tx = shape.translateX;
    final ty = shape.translateY;
    final paint = Paint()..isAntiAlias = true..style = usesFill && fill != null ? PaintingStyle.fill : PaintingStyle.stroke;
    if (usesFill && fill != null) {
      paint.color = fill.withValues(alpha: opacity);
    } else {
      paint.color = (stroke ?? defaultFill()).withValues(alpha: opacity);
    }
    final strokeColor = stroke;
    final strokePaint = strokeColor == null
        ? null
        : (Paint()
            ..color = strokeColor.withValues(alpha: opacity)
            ..style = PaintingStyle.stroke
            ..strokeWidth = strokeWidth
            ..isAntiAlias = true);

    final path = _shapePath(shape, tx, ty);
    if (path != null) {
      if (fill == null && stroke != null) {
        canvas.drawPath(path, strokePaint!);
      } else {
        canvas.drawPath(path, paint);
        if (strokePaint != null && fill != null) canvas.drawPath(path, strokePaint);
      }
    }
  }

  double _shapeOpacity(Map<String, String> attrs) {
    for (final key in ['opacity', 'fill-opacity', 'stroke-opacity']) {
      final v = double.tryParse(attrs[key] ?? '');
      if (v != null) return v.clamp(0.0, 1.0);
    }
    return 1.0;
  }

  Path? _shapePath(SvgShape shape, double tx, double ty) {
    final a = shape.attributes;
    double d(String key, [double fallback = 0]) =>
        double.tryParse(a[key] ?? '') ?? fallback;
    switch (shape.kind) {
      case SvgShapeKind.rect:
        final w = d('width');
        final h = d('height');
        if (w <= 0 || h <= 0) return null;
        final rx = d('rx', d('ry'));
        final ry = d('ry', rx);
        return Path()
          ..addRRect(
            RRect.fromRectAndRadius(
              Rect.fromLTWH(d('x') + tx, d('y') + ty, w, h),
              Radius.elliptical(math.min(rx, w / 2), math.min(ry, h / 2)),
            ),
          );
      case SvgShapeKind.circle:
        final r = d('r');
        if (r <= 0) return null;
        return Path()
          ..addOval(Rect.fromCircle(center: Offset(d('cx') + tx, d('cy') + ty), radius: r));
      case SvgShapeKind.ellipse:
        final rx = d('rx');
        final ry = d('ry');
        if (rx <= 0 || ry <= 0) return null;
        return Path()
          ..addOval(Rect.fromCenter(center: Offset(d('cx') + tx, d('cy') + ty), width: rx * 2, height: ry * 2));
      case SvgShapeKind.line:
        final p = Path()
          ..moveTo(d('x1') + tx, d('y1') + ty)
          ..lineTo(d('x2') + tx, d('y2') + ty);
        return p;
      case SvgShapeKind.polyline:
      case SvgShapeKind.polygon:
        final pts = _parsePoints(a['points'] ?? '', tx, ty);
        if (pts.length < 2) return null;
        final p = Path()..addPolygon(pts, shape.kind == SvgShapeKind.polygon);
        return p;
      case SvgShapeKind.path:
        return _parsePathData(a['d'] ?? '', tx, ty);
    }
  }

  List<Offset> _parsePoints(String raw, double tx, double ty) {
    final nums = raw
        .split(RegExp(r'[\s,]+'))
        .map(double.tryParse)
        .whereType<double>()
        .toList();
    final pts = <Offset>[];
    for (var i = 0; i + 1 < nums.length; i += 2) {
      pts.add(Offset(nums[i] + tx, nums[i + 1] + ty));
    }
    return pts;
  }

  Path? _parsePathData(String d, double tx, double ty) {
    if (d.trim().isEmpty) return null;
    final path = Path();
    final re = RegExp(r'([MmLlHhVvCcQqZzSsTtAa])|(-?\d*\.?\d+(?:e[-+]?\d+)?)', caseSensitive: true);
    final tokens = <Object>[];
    for (final m in re.allMatches(d)) {
      if (m.group(1) != null) {
        tokens.add(m.group(1)!);
      } else {
        tokens.add(double.parse(m.group(2)!));
      }
    }
    var i = 0;
    var cx = 0.0, cy = 0.0;
    var startX = 0.0, startY = 0.0;
    double num() {
      final v = tokens[i] as double;
      i++;
      return v;
    }

    bool has(int n) => i + n <= tokens.length && tokens[i] is! String;

    String cmd = '';
    while (i < tokens.length) {
      if (tokens[i] is String) {
        cmd = tokens[i] as String;
        i++;
      } else if (cmd.isEmpty) {
        i++;
        continue;
      }
      switch (cmd) {
        case 'M':
          if (!has(2)) return path;
          cx = num() + tx;
          cy = num() + ty;
          startX = cx;
          startY = cy;
          path.moveTo(cx, cy);
          cmd = 'L';
        case 'm':
          if (!has(2)) return path;
          cx += num();
          cy += num();
          startX = cx;
          startY = cy;
          path.moveTo(cx, cy);
          cmd = 'l';
        case 'L':
          if (!has(2)) return path;
          cx = num() + tx;
          cy = num() + ty;
          path.lineTo(cx, cy);
        case 'l':
          if (!has(2)) return path;
          cx += num();
          cy += num();
          path.lineTo(cx, cy);
        case 'H':
          if (!has(1)) return path;
          cx = num() + tx;
          path.lineTo(cx, cy);
        case 'h':
          if (!has(1)) return path;
          cx += num();
          path.lineTo(cx, cy);
        case 'V':
          if (!has(1)) return path;
          cy = num() + ty;
          path.lineTo(cx, cy);
        case 'v':
          if (!has(1)) return path;
          cy += num();
          path.lineTo(cx, cy);
        case 'C':
          if (!has(6)) return path;
          final x1 = num() + tx, y1 = num() + ty, x2 = num() + tx, y2 = num() + ty, x = num() + tx, y = num() + ty;
          path.cubicTo(x1, y1, x2, y2, x, y);
          cx = x;
          cy = y;
        case 'c':
          if (!has(6)) return path;
          final dx1 = num(), dy1 = num(), dx2 = num(), dy2 = num(), dx = num(), dy = num();
          path.cubicTo(cx + dx1, cy + dy1, cx + dx2, cy + dy2, cx + dx, cy + dy);
          cx += dx;
          cy += dy;
        case 'Q':
          if (!has(4)) return path;
          final x1 = num() + tx, y1 = num() + ty, x = num() + tx, y = num() + ty;
          path.quadraticBezierTo(x1, y1, x, y);
          cx = x;
          cy = y;
        case 'q':
          if (!has(4)) return path;
          final dx1 = num(), dy1 = num(), dx = num(), dy = num();
          path.quadraticBezierTo(cx + dx1, cy + dy1, cx + dx, cy + dy);
          cx += dx;
          cy += dy;
        case 'Z':
        case 'z':
          path.close();
          cx = startX;
          cy = startY;
        default:
          // Unsupported command — stop parsing (render what we have).
          return path;
      }
    }
    return path;
  }

  @override
  bool shouldRepaint(ChatSvgPainter oldDelegate) => oldDelegate.document != document;
}

// ---------------------------------------------------------------------------
// Card shell
// ---------------------------------------------------------------------------

class ChatVisualBlockCard extends StatefulWidget {
  const ChatVisualBlockCard({
    super.key,
    required this.kind,
    required this.source,
    required this.isDark,
    this.title,
    this.visual,
    this.canvas,
  });

  /// `chart` | `mermaid` | `svg`
  final String kind;
  final String? title;
  final String source;
  final bool isDark;
  final Widget? visual;

  /// Unscaled canvas used inside the fullscreen InteractiveViewer.
  final Widget? canvas;

  @override
  State<ChatVisualBlockCard> createState() => _ChatVisualBlockCardState();
}

class _ChatVisualBlockCardState extends State<ChatVisualBlockCard> {
  bool _showCode = false;

  String get _badgeLabel => switch (widget.kind) {
        'chart' => '차트',
        'mermaid' => '다이어그램',
        _ => 'SVG',
      };

  void _openFullscreen() {
    final canvas = widget.canvas ?? widget.visual;
    if (canvas == null) return;
    showDialog<void>(
      context: context,
      barrierDismissible: true,
      builder: (dialogContext) => Dialog(
        key: const ValueKey('chat-visual-fullscreen-dialog'),
        insetPadding: const EdgeInsets.all(12),
        clipBehavior: Clip.antiAlias,
        child: Stack(
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 8, bottom: 8),
              child: InteractiveViewer(
                key: const ValueKey('chat-visual-fullscreen-viewer'),
                minScale: 0.6,
                maxScale: 4.0,
                boundaryMargin: const EdgeInsets.all(400),
                constrained: false,
                child: Center(
                  child: Padding(
                    padding: const EdgeInsets.all(16),
                    child: canvas,
                  ),
                ),
              ),
            ),
            Positioned(
              top: 0,
              right: 0,
              child: IconButton(
                key: const ValueKey('chat-visual-fullscreen-close'),
                tooltip: '닫기',
                iconSize: 20,
                onPressed: () => Navigator.of(dialogContext).pop(),
                icon: const Icon(Icons.close_rounded),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final badgeFg = cs.primary;
    final badgeBg = cs.primaryContainer.withValues(alpha: 0.45);
    final cardBg = cs.surfaceContainerLow;
    final fallback = widget.visual == null;
    return Container(
      key: ValueKey('chat-visual-card-${widget.kind}'),
      margin: const EdgeInsets.symmetric(vertical: 6),
      padding: const EdgeInsets.fromLTRB(10, 8, 6, 8),
      decoration: BoxDecoration(
        color: cardBg,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: cs.outlineVariant.withValues(alpha: 0.6)),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: badgeBg,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  _badgeLabel,
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w700,
                    color: badgeFg,
                    letterSpacing: 0.2,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              if (widget.title != null && widget.title!.trim().isNotEmpty)
                Expanded(
                  child: Text(
                    widget.title!.trim(),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      color: cs.onSurface.withValues(alpha: 0.9),
                    ),
                  ),
                )
              else
                const Spacer(),
              IconButton(
                key: const ValueKey('chat-visual-code-toggle'),
                tooltip: '원본 코드 보기',
                iconSize: 18,
                visualDensity: VisualDensity.compact,
                constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                padding: const EdgeInsets.symmetric(horizontal: 10),
                onPressed: () => setState(() => _showCode = !_showCode),
                icon: Icon(
                  _showCode ? Icons.code_off_rounded : Icons.code,
                  color: cs.onSurface.withValues(alpha: 0.7),
                ),
              ),
              IconButton(
                key: const ValueKey('chat-visual-fullscreen'),
                tooltip: '전체 화면 확대',
                iconSize: 18,
                visualDensity: VisualDensity.compact,
                constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                padding: const EdgeInsets.symmetric(horizontal: 10),
                onPressed: fallback ? null : _openFullscreen,
                icon: Icon(
                  Icons.open_in_full,
                  color: fallback
                      ? cs.onSurface.withValues(alpha: 0.3)
                      : cs.onSurface.withValues(alpha: 0.7),
                ),
              ),
            ],
          ),
          const SizedBox(height: 2),
          if (fallback || _showCode)
            _CodeFallback(source: widget.source, isDark: widget.isDark)
          else if (widget.visual != null)
            Semantics(
              button: true,
              label: '전체 화면 확대',
              onTap: _openFullscreen,
              child: GestureDetector(
                onTap: _openFullscreen,
                behavior: HitTestBehavior.opaque,
                child: widget.visual,
              ),
            ),
        ],
      ),
    );
  }
}

class _CodeFallback extends StatelessWidget {
  const _CodeFallback({required this.source, required this.isDark});

  final String source;
  final bool isDark;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final trimmed = source.trim().isEmpty ? '(빈 블록)' : source.trim();
    return Container(
      key: const ValueKey('chat-visual-code-fallback'),
      width: double.infinity,
      constraints: const BoxConstraints(maxHeight: 180),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: isDark ? const Color(0xFF14181D) : const Color(0xFFF6F8FA),
        borderRadius: BorderRadius.circular(10),
      ),
      child: SingleChildScrollView(
        child: SelectableText(
          trimmed,
          style: TextStyle(
            fontFamily: 'monospace',
            fontSize: 11.5,
            height: 1.45,
            color: cs.onSurface.withValues(alpha: 0.85),
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Composed visuals + segment list
// ---------------------------------------------------------------------------

Widget _fittedCanvas(Widget canvas, {double height = 230}) => SizedBox(
      height: height,
      width: double.infinity,
      child: FittedBox(
        fit: BoxFit.contain,
        clipBehavior: Clip.hardEdge,
        child: canvas,
      ),
    );

/// True when the SVG source explicitly closes its root element. A missing
/// `</svg>` means the block was truncated (e.g. an unterminated fence), so the
/// card should fall back to the code view instead of a half-parsed visual.
bool _hasClosedSvgRoot(String source) =>
    RegExp(r'</svg\s*>', caseSensitive: false).hasMatch(source);

/// Builds the visual card for one parsed segment; falls back to a monospace
/// code card when the source is malformed.
Widget buildChatVisualBlockCard(
  BuildContext context,
  ChatVisualSegment segment, {
  required bool isDark,
}) {
  final source = segment.text.trim();
  switch (segment.kind) {
    case ChatVisualSegmentKind.chart:
      final spec = parseChatChartSpec(source);
      if (spec == null) {
        return ChatVisualBlockCard(
          kind: 'chart',
          source: source,
          isDark: isDark,
          title: null,
        );
      }
      final canvas = ChatChartCanvas(spec: spec, isDark: isDark);
      return ChatVisualBlockCard(
        kind: 'chart',
        source: source,
        isDark: isDark,
        title: spec.title,
        visual: _fittedCanvas(canvas),
        canvas: canvas,
      );
    case ChatVisualSegmentKind.mermaid:
      final diagram = parseMermaidDiagram(source);
      if (diagram == null) {
        return ChatVisualBlockCard(
          kind: 'mermaid',
          source: source,
          isDark: isDark,
        );
      }
      final canvas = ChatMermaidCanvas(diagram: diagram, isDark: isDark);
      return ChatVisualBlockCard(
        kind: 'mermaid',
        source: source,
        isDark: isDark,
        visual: _fittedCanvas(canvas, height: 260),
        canvas: canvas,
      );
    case ChatVisualSegmentKind.svg:
      final doc = parseSvgDocument(source);
      if (doc == null ||
          !_hasClosedSvgRoot(source) ||
          (doc.shapes.isEmpty && doc.texts.isEmpty)) {
        return ChatVisualBlockCard(
          kind: 'svg',
          source: source,
          isDark: isDark,
        );
      }
      final canvas = ChatSvgCanvas(document: doc);
      return ChatVisualBlockCard(
        kind: 'svg',
        source: source,
        isDark: isDark,
        visual: _fittedCanvas(canvas, height: 240),
        canvas: canvas,
      );
    case ChatVisualSegmentKind.prose:
      return const SizedBox.shrink();
  }
}

/// Renders a chat message that contains visual blocks: prose segments use
/// [proseBuilder] (the host screen's existing rich-text widgets), visual
/// segments render [ChatVisualBlockCard]s in order.
class ChatVisualSegmentsView extends StatelessWidget {
  const ChatVisualSegmentsView({
    super.key,
    required this.text,
    required this.proseBuilder,
    required this.isDark,
  });

  final String text;
  final Widget Function(String prose) proseBuilder;
  final bool isDark;

  @override
  Widget build(BuildContext context) {
    final segments = parseChatVisualSegments(text);
    final children = <Widget>[];
    for (final segment in segments) {
      if (segment.kind == ChatVisualSegmentKind.prose) {
        if (segment.text.trim().isEmpty) continue;
        children.add(proseBuilder(segment.text));
        children.add(const SizedBox(height: 6));
      } else {
        children.add(buildChatVisualBlockCard(context, segment, isDark: isDark));
      }
    }
    if (children.isNotEmpty && children.last is SizedBox) children.removeLast();
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }
}
