// Linear-time line scanner for fenced chat visual blocks (`svg`, `chart`,
// `hubbot-chart`, `mermaid`, `diagram`), including inline
// ```chart JSON({...}) / ```chart {...} payloads closed by a matching fence
// line. Tracks outer non-visual fences (e.g. ```md, ```text, ```hubbot-card,
// ````md) so nested examples stay ordinary prose/code and are never treated
// as visuals or stripped for TTS.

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

class VisualFenceRange {
  const VisualFenceRange({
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
bool isCompleteInlineChartBody(String raw) {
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
List<VisualFenceRange> scanVisualFenceRanges(String text) {
  final ranges = <VisualFenceRange>[];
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
        if (isCompleteInlineChartBody(body)) {
          ranges.add(
            VisualFenceRange(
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
        VisualFenceRange(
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

/// Replaces every fenced visual range returned by [scanVisualFenceRanges] with
/// a single space, leaving all prose and non-visual fences untouched.
String stripVisualFenceRanges(String text) {
  final ranges = scanVisualFenceRanges(text);
  if (ranges.isEmpty) return text;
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
}
