import 'dart:convert';

/// Chart blocks are written by an LLM, which sometimes emits JS-object style
/// pseudo-JSON (`JSON({type:"bar", items:[{label:'a', value:1},]})`). Accept
/// that shape so the chart renders instead of showing raw source: strip an
/// outer `JSON( ... )` wrapper, quote bare keys, turn single-quoted strings
/// into JSON strings and drop trailing commas. Strings are copied verbatim.
/// Returns null when the source still is not valid JSON.
Object? decodeRelaxedChartJson(String source) {
  var src = source.trim();
  try {
    return jsonDecode(src);
  } on FormatException {
    // fall through to the relaxed path
  }
  final wrap =
      RegExp(r'^JSON\s*\(([\s\S]*)\)\s*;?$', caseSensitive: false)
          .firstMatch(src);
  if (wrap != null) src = wrap.group(1)!.trim();
  final identStart = RegExp(r'[A-Za-z_$]');
  final identPart = RegExp(r'[\w$-]');
  final space = RegExp(r'\s');
  final out = StringBuffer();
  final n = src.length;
  var i = 0;
  while (i < n) {
    final ch = src[i];
    if (ch == '"' || ch == "'") {
      final quote = ch;
      final body = StringBuffer();
      i += 1;
      while (i < n && src[i] != quote) {
        if (src[i] == r'\' && i + 1 < n) {
          final next = src[i + 1];
          if (next == "'" && quote == "'") {
            body.write("'");
          } else {
            body.write('\\$next');
          }
          i += 2;
          continue;
        }
        if (src[i] == '"' && quote == "'") {
          body.write(r'\"');
        } else {
          body.write(src[i]);
        }
        i += 1;
      }
      if (i >= n) return null;
      out
        ..write('"')
        ..write(body)
        ..write('"');
      i += 1;
      continue;
    }
    if (identStart.hasMatch(ch)) {
      var j = i;
      while (j < n && identPart.hasMatch(src[j])) {
        j += 1;
      }
      final word = src.substring(i, j);
      var k = j;
      while (k < n && space.hasMatch(src[k])) {
        k += 1;
      }
      final isKey = k < n &&
          src[k] == ':' &&
          word != 'true' &&
          word != 'false' &&
          word != 'null';
      out.write(isKey ? '"$word"' : word);
      i = j;
      continue;
    }
    if (ch == ',') {
      var k = i + 1;
      while (k < n && space.hasMatch(src[k])) {
        k += 1;
      }
      if (k < n && (src[k] == '}' || src[k] == ']')) {
        i += 1;
        continue;
      }
    }
    out.write(ch);
    i += 1;
  }
  try {
    return jsonDecode(out.toString());
  } on FormatException {
    return null;
  }
}
