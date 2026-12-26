import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:peers_bridge_mobile/widgets/chat_chart_relaxed_json.dart';
import 'package:peers_bridge_mobile/widgets/chat_visual_blocks.dart';

const String _barChartJson = '''
{
  "type": "bar",
  "title": "주간 사용량",
  "subtitle": "지난 7일",
  "unit": "회",
  "items": [
    {"label": "월", "value": 12},
    {"label": "화", "value": 19},
    {"label": "수", "value": 8},
    {"label": "목", "value": 24}
  ]
}
''';

const String _hbarChartJson = '''
{"type": "horizontal_bar", "title": "팀별 점수", "items": [
  {"label": "알파팀", "value": 82},
  {"label": "브라보팀", "value": 64},
  {"label": "찰리팀", "value": 47}
]}
''';

const String _lineChartJson = '''
{"type": "line", "labels": ["1월", "2월", "3월", "4월", "5월"], "values": [3, 7, 5, 11, 9]}
''';

const String _donutChartJson = '''
{"type": "donut", "title": "브라우저 점유율", "items": [
  {"label": "크로미움", "value": 62},
  {"label": "사파리", "value": 24},
  {"label": "기타", "value": 14}
]}
''';

const String _progressChartJson = '''
{"type": "progress", "items": [
  {"label": "API 연동", "value": 86, "note": "거의 완료"},
  {"label": "UI 마감", "value": 42}
]}
''';

const String _flowchartSrc = '''
flowchart TD
  A[시작] --> B{승인?}
  B -->|예| C[배포]
  B -->|아니오| D[수정]
  D --> B
''';

const String _flowchartLrSrc = '''
graph LR
  A --> B --> C
''';

const String _sequenceSrc = '''
sequenceDiagram
  participant U as 사용자
  participant S as 서버
  U->>S: 요청 전송
  S-->>U: 응답 반환
  S->>S: 내부 처리
''';

const String _svgSrc = '''
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 160">
  <rect x="10" y="10" width="280" height="140" rx="12" fill="#0EA5A2" opacity="0.15"/>
  <circle cx="50" cy="80" r="22" fill="teal"/>
  <line x1="90" y1="30" x2="90" y2="130" stroke="#888" stroke-width="2"/>
  <path d="M110 120 L140 40 L170 90 Z" fill="#F59E0B"/>
  <text x="160" y="36" font-size="14" font-weight="bold" text-anchor="middle" fill="#0A534D">한글 제목</text>
  <text x="160" y="150" font-size="12" text-anchor="middle">부제 텍스트</text>
</svg>
''';

/// Regression source for the invalid `\z` fence terminator: Dart's RegExp has
/// no `\z` anchor, so it matched the literal `z` in `font-size` and truncated
/// the block mid-attribute, leaking `e="18" ...` as raw XML prose below the
/// rendered card.
const String _svgFenceZMessage = '''
아래 카드를 확인하세요.
```svg
<svg viewBox="0 0 320 120">
  <rect x="0" y="0" width="320" height="120" rx="10" fill="#0f172a"/>
  <text x="16" y="64" font-size="18" font-family="sans-serif">통합 업무 원장 분류</text>
</svg>
```
''';

/// Un-fenced raw `<svg>` block embedded in prose (web-client parity).
const String _rawSvgMessage =
    '요약 카드:\n<svg viewBox="0 0 100 40"><rect x="0" y="0" width="100" height="40" fill="#0f172a"/><text x="10" y="24" font-size="14">OK</text></svg>\n끝 문장.';

Widget _wrap(Widget child, {ThemeData? theme}) => MaterialApp(
      theme: theme ?? ThemeData.light(),
      home: Scaffold(
        body: Center(
          child: SingleChildScrollView(
            child: Padding(
              padding: const EdgeInsets.all(8),
              child: child,
            ),
          ),
        ),
      ),
    );

void main() {
  group('parseChatVisualSegments', () {
    test('splits prose + chart + mermaid + svg in order', () {
      const text = '''
앞 문장입니다.
```chart
{"type":"bar","items":[{"label":"a","value":1}]}
```
중간 문장.
```mermaid
flowchart TD
  A --> B
```
```svg
<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>
```
끝 문장.
''';
      final segments = parseChatVisualSegments(text);
      expect(segments.length, 7);
      expect(segments[0].kind, ChatVisualSegmentKind.prose);
      expect(segments[0].text, contains('앞 문장입니다'));
      expect(segments[1].kind, ChatVisualSegmentKind.chart);
      expect(segments[1].text.trim(), startsWith('{'));
      expect(segments[2].kind, ChatVisualSegmentKind.prose);
      expect(segments[2].text, contains('중간 문장'));
      expect(segments[3].kind, ChatVisualSegmentKind.mermaid);
      expect(segments[4].kind, ChatVisualSegmentKind.prose);
      expect(segments[4].text.trim().isEmpty, isTrue);
      expect(segments[5].kind, ChatVisualSegmentKind.svg);
      expect(segments[6].kind, ChatVisualSegmentKind.prose);
      expect(segments[6].text, contains('끝 문장'));
    });

    test('leaves hubbot-card and plain code fences as prose', () {
      const text = '''
```hubbot-card
{"title":"보고서","items":[]}
```
```dart
void main() {}
```
일반 텍스트
''';
      final segments = parseChatVisualSegments(text);
      expect(segments.every((s) => s.kind == ChatVisualSegmentKind.prose), isTrue);
      expect(hasChatVisualBlocks(text), isFalse);
      expect(segments.length, 1);
      expect(segments.first.text, contains('hubbot-card'));
      expect(segments.first.text, contains('void main()'));
    });

    test('detects diagram and hubbot-chart aliases case-insensitively', () {
      const text = '```DIAGRAM\nflowchart TD\nA-->B\n```\n```HubBot-Chart\n{}\n```';
      expect(hasChatVisualBlocks(text), isTrue);
      final segments = parseChatVisualSegments(text);
      expect(
        segments.where((s) => s.kind == ChatVisualSegmentKind.mermaid).length,
        1,
      );
      expect(
        segments.firstWhere((s) => s.kind != ChatVisualSegmentKind.prose).fenceTag,
        'diagram',
      );
      expect(
        segments.where((s) => s.kind == ChatVisualSegmentKind.chart).length,
        1,
      );
    });

    test('captures full multi-line svg body containing literal z (\\z anchor regression)', () {
      final segments = parseChatVisualSegments(_svgFenceZMessage);
      expect(
        segments.where((s) => s.kind == ChatVisualSegmentKind.svg).length,
        1,
      );
      final svg = segments.firstWhere((s) => s.kind == ChatVisualSegmentKind.svg);
      expect(svg.text, startsWith('<svg'));
      expect(svg.text, contains('fill="#0f172a"'));
      expect(svg.text, contains('font-size="18"'));
      expect(svg.text, contains('통합 업무 원장 분류'));
      expect(svg.text.trim(), endsWith('</svg>'));
      final prose = segments
          .where((s) => s.kind == ChatVisualSegmentKind.prose)
          .map((s) => s.text)
          .join();
      expect(prose, contains('아래 카드를 확인하세요'));
      // Zero XML leakage into prose segments.
      expect(prose, isNot(contains('e="18"')));
      expect(prose, isNot(contains('font-size')));
      expect(prose, isNot(contains('</text>')));
      expect(prose, isNot(contains('</svg>')));
    });

    test('unterminated visual fence consumes body to end of input', () {
      const text =
          '설명입니다.\n```svg\n<svg viewBox="0 0 100 50"><rect x="0" y="0" width="20" height="20" fill="teal"/>';
      final segments = parseChatVisualSegments(text);
      expect(segments.length, 2);
      expect(segments[0].kind, ChatVisualSegmentKind.prose);
      expect(segments[0].text, contains('설명입니다'));
      expect(segments[1].kind, ChatVisualSegmentKind.svg);
      expect(segments[1].text, startsWith('<svg'));
      expect(segments[1].text, contains('width="20"'));
    });

    test('detects and parses un-fenced raw svg blocks in prose', () {
      expect(hasChatVisualBlocks(_rawSvgMessage), isTrue);
      final segments = parseChatVisualSegments(_rawSvgMessage);
      expect(segments.length, 3);
      expect(segments[0].kind, ChatVisualSegmentKind.prose);
      expect(segments[0].text, contains('요약 카드:'));
      expect(segments[1].kind, ChatVisualSegmentKind.svg);
      expect(segments[1].fenceTag, 'svg');
      expect(segments[1].text, startsWith('<svg'));
      expect(segments[1].text, contains('font-size="14"'));
      expect(segments[1].text, endsWith('</svg>'));
      expect(segments[2].kind, ChatVisualSegmentKind.prose);
      expect(segments[2].text, contains('끝 문장'));
      final prose = segments
          .where((s) => s.kind == ChatVisualSegmentKind.prose)
          .map((s) => s.text)
          .join();
      expect(prose, isNot(contains('<svg')));
      expect(prose, isNot(contains('viewBox')));
      expect(prose, isNot(contains('</svg>')));
    });

    test('raw svg nested inside a fenced svg body is not double-parsed', () {
      const text =
          '```svg\n<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>\n```\n끝.';
      final segments = parseChatVisualSegments(text);
      expect(
        segments.where((s) => s.kind == ChatVisualSegmentKind.svg).length,
        1,
      );
      expect(segments.last.kind, ChatVisualSegmentKind.prose);
      expect(segments.last.text, contains('끝'));
    });

    test('parses inline ```chart JSON({...}) fences (#9890 and #10771)', () {
      const msg9890 =
          '```chart JSON({"type":"horizontal_bar","title":"브랜드커넥트 실적 (12-02~12-20)","unit":"건","items":[{"label":"누적 클릭","value":0,"max":10,"color":"#9ca3af","note":"제휴 링크 클릭 없음"}]})\n```';
      const msg10771 =
          '```chart JSON({"type":"horizontal_bar","title":"오늘 처리한 일","unit":"건","items":[{"label":"확정·완료","value":6,"max":9,"color":"#0f766e"},{"label":"진행 중","value":3,"max":9,"color":"#b45309"}]})\n```';

      for (final (msg, expectedTitle, expectedFirstLabel) in [
        (msg9890, '브랜드커넥트 실적 (12-02~12-20)', '누적 클릭'),
        (msg10771, '오늘 처리한 일', '확정·완료'),
      ]) {
        final wrapped = '요약입니다.\n$msg\n마무리입니다.';
        expect(hasChatVisualBlocks(wrapped), isTrue);
        final segments = parseChatVisualSegments(wrapped);
        final charts =
            segments.where((s) => s.kind == ChatVisualSegmentKind.chart).toList();
        expect(charts.length, 1);
        final spec = parseChatChartSpec(charts.single.text);
        expect(spec, isNotNull);
        expect(spec!.type, ChatChartType.horizontalBar);
        expect(spec.title, expectedTitle);
        expect(spec.items.first.label, expectedFirstLabel);

        final tts = stripVisualBlocksForTts(wrapped);
        expect(tts, isNot(contains('```')));
        expect(tts, isNot(contains('JSON(')));
        expect(tts, contains('요약입니다.'));
        expect(tts, contains('마무리입니다.'));
      }
    });

    test('parses inline ```chart {...}, ```hubbot-chart JSON({...}), and multiline inline charts', () {
      const cases = [
        (
          '```chart {"type":"bar","title":"직접 JSON","items":[{"label":"A","value":4}]}\n```',
          '직접 JSON',
          'chart',
        ),
        (
          '```hubbot-chart JSON({"type":"bar","title":"허브봇 차트","items":[{"label":"B","value":7}]})\n```',
          '허브봇 차트',
          'hubbot-chart',
        ),
        (
          '```chart JSON({"type":"bar",\n"title":"멀티라인 인라인",\n"items":[{"label":"C","value":2}]})\n```',
          '멀티라인 인라인',
          'chart',
        ),
      ];
      for (final (msg, expectedTitle, expectedTag) in cases) {
        expect(hasChatVisualBlocks(msg), isTrue);
        final segments = parseChatVisualSegments(msg);
        expect(segments.length, 1);
        expect(segments.single.kind, ChatVisualSegmentKind.chart);
        expect(segments.single.fenceTag, expectedTag);
        final spec = parseChatChartSpec(segments.single.text);
        expect(spec, isNotNull);
        expect(spec!.title, expectedTitle);
        expect(stripVisualBlocksForTts(msg).trim(), isEmpty);
      }
    });

    test('keeps prose/meta inline ```chart mentions without closing fence as prose', () {
      const bulletProse =
          "- ```chart JSON({type:'bar'|..., title, unit, items:[...]}) 처럼 JSON( 래퍼 + 따옴표 없는 키로 적혀 있어...";
      const col0Prose =
          "```chart JSON({type:'bar'|..., title, unit, items:[...]}) 처럼 JSON( 래퍼로 적혀 있어...";
      const mixed = '$col0Prose\n```dart\nvoid main() {}\n```';

      for (final prose in [bulletProse, col0Prose, mixed]) {
        expect(hasChatVisualBlocks(prose), isFalse);
        final segments = parseChatVisualSegments(prose);
        expect(
          segments.every((s) => s.kind == ChatVisualSegmentKind.prose),
          isTrue,
        );
        expect(stripVisualBlocksForTts(prose), prose);
      }
    });

    test('ignores inline ```chart inside outer non-visual fences (md/text/4-backtick)', () {
      const inner =
          '```chart JSON({"type":"bar","title":"예시","items":[{"label":"fake","value":1}]})\n```';
      for (final msg in [
        '```md\n$inner\n```',
        '```text\n$inner\n```',
        '````md\n$inner\n````',
      ]) {
        expect(hasChatVisualBlocks(msg), isFalse);
        final segments = parseChatVisualSegments(msg);
        expect(
          segments.every((s) => s.kind == ChatVisualSegmentKind.prose),
          isTrue,
        );
        expect(stripVisualBlocksForTts(msg), msg);
      }

      // Real chart after a 4-backtick outer fence is still parsed.
      const real =
          '```chart JSON({"type":"bar","title":"실제","items":[{"label":"ok","value":2}]})\n```';
      const after = '````md\n$inner\n````\n$real';
      expect(hasChatVisualBlocks(after), isTrue);
      final charts = parseChatVisualSegments(after)
          .where((s) => s.kind == ChatVisualSegmentKind.chart)
          .toList();
      expect(charts.length, 1);
      expect(parseChatChartSpec(charts.single.text)!.title, '실제');
    });

    test('rejects column-0 inline ```chart prose with trailing text before bare fence', () {
      const cases = [
        '```chart JSON({"type":"bar","items":[{"label":"a","value":1}]}) 설명\n다음 줄\n```\n코드\n```',
        '```chart JSON({"type":"bar","items":[{"label":"a","value":1}]}) 설명 (참고)\n```\n코드\n```',
      ];
      for (final msg in cases) {
        expect(hasChatVisualBlocks(msg), isFalse);
        final segments = parseChatVisualSegments(msg);
        expect(
          segments.every((s) => s.kind == ChatVisualSegmentKind.prose),
          isTrue,
        );
        expect(stripVisualBlocksForTts(msg), msg);
      }
    });

    test('parses CRLF inline ```chart JSON({...}) fences (#9890 and #10771)', () {
      const cases = [
        (
          '요약\r\n```chart JSON({"type":"horizontal_bar","title":"브랜드커넥트 실적 (12-02~12-20)","unit":"건","items":[{"label":"누적 클릭","value":0,"max":10,"color":"#9ca3af","note":"제휴 링크 클릭 없음"}]})\r\n```\r\n끝',
          '브랜드커넥트 실적 (12-02~12-20)',
        ),
        (
          '요약\r\n```chart JSON({"type":"horizontal_bar","title":"오늘 처리한 일","unit":"건","items":[{"label":"확정·완료","value":6,"max":9,"color":"#0f766e"},{"label":"진행 중","value":3,"max":9,"color":"#b45309"}]})\r\n```\r\n끝',
          '오늘 처리한 일',
        ),
      ];
      for (final (msg, expectedTitle) in cases) {
        expect(hasChatVisualBlocks(msg), isTrue);
        final charts = parseChatVisualSegments(msg)
            .where((s) => s.kind == ChatVisualSegmentKind.chart)
            .toList();
        expect(charts.length, 1);
        final spec = parseChatChartSpec(charts.single.text);
        expect(spec, isNotNull);
        expect(spec!.title, expectedTitle);
        final tts = stripVisualBlocksForTts(msg);
        expect(tts, isNot(contains('```')));
        expect(tts, isNot(contains('JSON(')));
        expect(tts, contains('요약'));
        expect(tts, contains('끝'));
      }
    });
  });

  group('stripVisualBlocksForTts', () {
    test('removes visual fences, keeps Korean prose', () {
      const text = '안녕하세요.\n```chart\n{"type":"bar"}\n```\n시각 자료는 읽지 않습니다.';
      final stripped = stripVisualBlocksForTts(text);
      expect(stripped, isNot(contains('chart')));
      expect(stripped, isNot(contains('"type"')));
      expect(stripped, contains('안녕하세요.'));
      expect(stripped, contains('시각 자료는 읽지 않습니다.'));
    });

    test('keeps hubbot-card content for TTS', () {
      const text = '```hubbot-card\n{"title":"요약"}\n```\n본문';
      final stripped = stripVisualBlocksForTts(text);
      expect(stripped, contains('hubbot-card'));
    });

    test('strips un-fenced raw svg blocks for TTS', () {
      final stripped = stripVisualBlocksForTts(_rawSvgMessage);
      expect(stripped, contains('요약 카드:'));
      expect(stripped, contains('끝 문장'));
      expect(stripped, isNot(contains('<svg')));
      expect(stripped, isNot(contains('viewBox')));
      expect(stripped, isNot(contains('OK')));
    });
  });

  group('chart parser', () {
    test('parses items, labels/values, and series forms', () {
      final spec = parseChatChartSpec(_barChartJson);
      expect(spec, isNotNull);
      expect(spec!.type, ChatChartType.bar);
      expect(spec.items.length, 4);
      expect(spec.items[1].value, 19);
      expect(spec.title, '주간 사용량');

      final lineSpec = parseChatChartSpec(_lineChartJson);
      expect(lineSpec, isNotNull);
      expect(lineSpec!.type, ChatChartType.line);
      expect(lineSpec.items.length, 5);
      expect(lineSpec.series.length, 1);
      expect(lineSpec.series.first.values, [3, 7, 5, 11, 9]);

      final seriesJson = '{"type":"line","series":[{"label":"A","values":[1,2,3]}]}';
      expect(parseChatChartSpec(seriesJson)!.series.first.label, 'A');
    });

    test('accepts pseudo-JSON charts written by the LLM', () {
      // Real 12/25 executive briefing block: JSON( ) wrapper, bare keys,
      // single quotes and a trailing comma.
      const pseudo = 'JSON({type:"horizontal_bar", title:"12/25 하루 성과 (건)", '
          'unit:"건", items:[{label:"업무 완료", value:3, color:"#0f766e", '
          'note:"#204·#119·#209"},'
          "{label:'발행 완료', value:3, color:'#2563eb', note:'릴스·쇼츠·롱폼'},]})";
      final spec = parseChatChartSpec(pseudo);
      expect(spec, isNotNull);
      expect(spec!.type, ChatChartType.horizontalBar);
      expect(spec.title, '12/25 하루 성과 (건)');
      expect(spec.items.map((e) => e.label).toList(), ['업무 완료', '발행 완료']);
      expect(spec.items.first.value, 3);

      expect(
        decodeRelaxedChartJson("{label:'it\\'s \"q\"', value:-2}"),
        {'label': 'it\'s "q"', 'value': -2},
      );
      expect(decodeRelaxedChartJson("{type:'bar"), isNull);
    });

    test('returns null on malformed JSON', () {
      expect(parseChatChartSpec('{not json'), isNull);
      expect(parseChatChartSpec('{"type":"nope","items":[]}'), isNull);
      expect(parseChatChartSpec('{"type":"bar"}'), isNull);
    });
  });

  group('mermaid parser', () {
    test('parses flowchart TD with shapes, labels, and chained edges', () {
      final d = parseMermaidDiagram('''
flowchart TD
  A[시작] --> B{분기}
  B -->|예| C
  C --> D[완료]
''');
      expect(d, isNotNull);
      expect(d!.nodes.length, 4);
      expect(d.nodesById['a']!.shape, MermaidNodeShape.box);
      expect(d.nodesById['b']!.shape, MermaidNodeShape.diamond);
      expect(d.edges.length, 3);
      expect(d.edges[1].label, '예');
      expect(d.edges[1].style, MermaidEdgeStyle.solid);

      final chained = parseMermaidDiagram(_flowchartLrSrc);
      expect(chained!.edges.length, 2);
      expect(chained.edges[0].toIndex, chained.edges[1].fromIndex);
      expect(chained.direction, 'LR');
    });

    test('parses pill/round shapes and dashed/thick edges', () {
      final d = parseMermaidDiagram('''
graph TD
  A([시작]) -.-> B(중간)
  B ==> C
  A --- D
''');
      expect(d!.nodesById['a']!.shape, MermaidNodeShape.pill);
      expect(d.nodesById['b']!.shape, MermaidNodeShape.round);
      expect(d.edges[0].style, MermaidEdgeStyle.dashed);
      expect(d.edges[1].style, MermaidEdgeStyle.thick);
      expect(d.edges[2].style, MermaidEdgeStyle.plain);
    });

    test('parses live 4513 double-delimiter labels and skips directives', () {
      final d = parseMermaidDiagram('''
flowchart TD
  CEO(("대표님")) --> HUB["허브봇 · 운영 총괄"]
  HUB -.-> SB1["PiPi · 뮤즈2"]
  classDef off fill:#1f2937,stroke:#475569,color:#e5e7eb
  class PXH,PB,SB2 off
''');
      expect(d, isNotNull);
      expect(d!.nodes.length, 3);
      expect(d.nodesById.keys, isNot(contains('classdef')));
      expect(d.nodesById.keys, isNot(contains('class')));
      expect(d.nodesById['ceo']!.label, '대표님');
      expect(d.nodesById['ceo']!.shape, MermaidNodeShape.round);
      expect(d.nodesById['hub']!.label, '허브봇 · 운영 총괄');
      expect(d.nodesById['sb1']!.label, 'PiPi · 뮤즈2');
      expect(d.edges.length, 2);
      expect(d.edges[1].style, MermaidEdgeStyle.dashed);
    });

    test('parses double-delimiter shapes, quotes, and class suffixes', () {
      final d = parseMermaidDiagram('''
flowchart TD
  C(("원")):::hot --> SUB[['서브루틴']]
  SUB --> HEX{{"육각"}}
  HEX --> STD(["경기장"])
  STD --> CYL[("실린더")]:::cold
  ALONE["독립"]:::cold
''');
      expect(d, isNotNull);
      expect(d!.nodes.length, 6);
      expect(d.nodesById['c']!.label, '원');
      expect(d.nodesById['c']!.shape, MermaidNodeShape.round);
      expect(d.nodesById['sub']!.label, '서브루틴');
      expect(d.nodesById['sub']!.shape, MermaidNodeShape.box);
      expect(d.nodesById['hex']!.label, '육각');
      expect(d.nodesById['hex']!.shape, MermaidNodeShape.diamond);
      expect(d.nodesById['std']!.label, '경기장');
      expect(d.nodesById['std']!.shape, MermaidNodeShape.pill);
      expect(d.nodesById['cyl']!.label, '실린더');
      expect(d.nodesById['cyl']!.shape, MermaidNodeShape.box);
      expect(d.nodesById['alone']!.label, '독립');
      expect(d.nodes.any((n) => n.label.contains(':::')), isFalse);
    });

    test('skips every flowchart directive family as floating nodes', () {
      final d = parseMermaidDiagram('''
flowchart TD
  A --> B
  classDef off fill:#1f2937
  class A,B off
  style A fill:#ffffff
  linkStyle 0 stroke:#ffffff
  click A callback
  direction TB
  subgraph inner
  end
''');
      expect(d, isNotNull);
      expect(d!.nodes.length, 2);
      expect(d.nodes.map((n) => n.id), containsAll(<String>['a', 'b']));
    });

    test('parses sequenceDiagram with participants and message styles', () {
      final d = parseMermaidDiagram(_sequenceSrc);
      expect(d, isNotNull);
      expect(d!.participants.length, 2);
      expect(d.participants[0].label, '사용자');
      expect(d.participants[1].label, '서버');
      expect(d.messages.length, 3);
      expect(d.messages[0].style, MermaidMessageStyle.solid);
      expect(d.messages[1].style, MermaidMessageStyle.dashed);
      expect(d.messages[2].fromIndex, d.messages[2].toIndex);
    });

    test('returns null on malformed input', () {
      expect(parseMermaidDiagram(''), isNull);
      expect(parseMermaidDiagram('not a diagram'), isNull);
    });
  });

  group('SVG sanitizer/parser', () {
    test('strips script/foreignObject and on* handlers', () {
      const src = '''
<svg viewBox="0 0 100 100" onload="alert(1)">
  <script>evil()</script>
  <rect width="50" height="50" fill="red" onclick="evil()"/>
  <foreignObject width="10" height="10"><body>evil</body></foreignObject>
  <circle cx="10" cy="10" r="5"/>
</svg>
''';
      final doc = parseSvgDocument(src);
      expect(doc, isNotNull);
      expect(doc!.shapes.length, 2); // rect + circle only
      final rect = doc.shapes.first;
      expect(rect.kind, SvgShapeKind.rect);
      expect(rect.attributes.containsKey('onclick'), isFalse);
      expect(doc.width, 100);
      expect(doc.height, 100);
    });

    test('parses rect/circle/line/path/text and viewBox', () {
      final doc = parseSvgDocument(_svgSrc);
      expect(doc, isNotNull);
      expect(doc!.shapes.length, 4);
      expect(doc.shapes.map((s) => s.kind), containsAll(<SvgShapeKind>[
        SvgShapeKind.rect,
        SvgShapeKind.circle,
        SvgShapeKind.line,
        SvgShapeKind.path,
      ]));
      expect(doc.texts.length, 2);
      expect(doc.texts.first.text, '한글 제목');
      expect(doc.texts.first.fontWeight, FontWeight.w700);
      expect(doc.texts.first.anchor, 'middle');
      expect(doc.width, 300);
      expect(doc.height, 160);
    });

    test('supports translate transform on groups and tspan', () {
      const src = '''
<svg viewBox="0 0 200 100">
  <g transform="translate(30,10)">
    <rect x="0" y="0" width="10" height="10"/>
    <text x="5" y="20" font-size="12">기준<tspan dx="5" fill="#FF0000">강조</tspan></text>
  </g>
</svg>
''';
      final doc = parseSvgDocument(src);
      expect(doc, isNotNull);
      expect(doc!.shapes.single.translateX, 30);
      expect(doc.shapes.single.translateY, 10);
      expect(doc.texts.length, 2);
      expect(doc.texts.last.fill, '#ff0000');
    });

    test('color parsing', () {
      expect(parseSvgColor('#0f0')!.toARGB32(), 0xFF00FF00);
      expect(parseSvgColor('#0EA5A2')!.toARGB32(), 0xFF0EA5A2);
      expect(parseSvgColor('rgb(1, 2, 3)')!.toARGB32(), 0xFF010203);
      expect(parseSvgColor('teal')!.toARGB32(), 0xFF008080);
      expect(parseSvgColor('none', fallback: null), isNull);
      expect(parseSvgColor('currentColor', fallback: const Color(0xFF123456))!.toARGB32(), 0xFF123456);
    });

    test('malformed SVG never throws', () {
      expect(parseSvgDocument('<svg <<< broken'), isNotNull);
      expect(parseSvgDocument(''), isNotNull);
    });
  });

  group('chart widget rendering', () {
    for (final (name, json) in const [
      ('bar', _barChartJson),
      ('horizontal_bar', _hbarChartJson),
      ('line', _lineChartJson),
      ('donut', _donutChartJson),
      ('progress', _progressChartJson),
    ]) {
      testWidgets('renders $name chart without exception', (tester) async {
        final spec = parseChatChartSpec(json);
        expect(spec, isNotNull);
        await tester.pumpWidget(
          _wrap(
            ChatVisualBlockCard(
              kind: 'chart',
              source: json,
              isDark: false,
              title: spec!.title,
              visual: _TestFitted(
                ChatChartCanvas(spec: spec, isDark: false),
              ),
              canvas: ChatChartCanvas(spec: spec, isDark: false),
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(find.byKey(ValueKey('chat-visual-card-chart')), findsOneWidget);
        expect(find.byType(CustomPaint), findsWidgets);
      });
    }
  });

  group('mermaid widget rendering', () {
    testWidgets('renders flowchart', (tester) async {
      final d = parseMermaidDiagram(_flowchartSrc);
      expect(d, isNotNull);
      await tester.pumpWidget(
        _wrap(
          ChatVisualBlockCard(
            kind: 'mermaid',
            source: _flowchartSrc,
            isDark: false,
            visual: _TestFitted(ChatMermaidCanvas(diagram: d!, isDark: false)),
            canvas: ChatMermaidCanvas(diagram: d, isDark: false),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(ValueKey('chat-visual-card-mermaid')), findsOneWidget);
    });

    testWidgets('renders sequenceDiagram', (tester) async {
      final d = parseMermaidDiagram(_sequenceSrc);
      expect(d, isNotNull);
      await tester.pumpWidget(
        _wrap(
          ChatVisualBlockCard(
            kind: 'mermaid',
            source: _sequenceSrc,
            isDark: false,
            visual: _TestFitted(ChatMermaidCanvas(diagram: d!, isDark: false)),
            canvas: ChatMermaidCanvas(diagram: d, isDark: false),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    });
  });

  group('svg widget rendering', () {
    testWidgets('renders inline SVG with Korean text', (tester) async {
      final doc = parseSvgDocument(_svgSrc);
      expect(doc, isNotNull);
      await tester.pumpWidget(
        _wrap(
          ChatVisualBlockCard(
            kind: 'svg',
            source: _svgSrc,
            isDark: false,
            visual: _TestFitted(ChatSvgCanvas(document: doc!)),
            canvas: ChatSvgCanvas(document: doc),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(ValueKey('chat-visual-card-svg')), findsOneWidget);
      // SVG text runs are real Text widgets (accessible + widget-tree testable).
      expect(find.text('한글 제목'), findsOneWidget);
    });

    testWidgets('renders \\z regression message: no XML leak, text in tree', (tester) async {
      await tester.pumpWidget(
        _wrap(
          ChatVisualSegmentsView(
            text: _svgFenceZMessage,
            isDark: false,
            proseBuilder: (prose) => Text(prose.trim()),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-card-svg')), findsOneWidget);
      expect(find.text('아래 카드를 확인하세요.'), findsOneWidget);
      // The SVG text renders inside the widget tree.
      expect(find.text('통합 업무 원장 분류'), findsOneWidget);
      // Zero leaked raw XML prose below the card.
      expect(find.textContaining('e="18"'), findsNothing);
      expect(find.textContaining('font-size'), findsNothing);
      expect(find.textContaining('</text>'), findsNothing);
      expect(find.textContaining('</svg>'), findsNothing);
      expect(find.textContaining('sans-serif'), findsNothing);
    });

    testWidgets('renders un-fenced raw svg as a visual card', (tester) async {
      await tester.pumpWidget(
        _wrap(
          ChatVisualSegmentsView(
            text: _rawSvgMessage,
            isDark: false,
            proseBuilder: (prose) => Text(prose.trim()),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-card-svg')), findsOneWidget);
      expect(find.text('요약 카드:'), findsOneWidget);
      expect(find.text('끝 문장.'), findsOneWidget);
      // Raw svg text is rendered, never leaked as XML.
      expect(find.text('OK'), findsOneWidget);
      expect(find.textContaining('<svg'), findsNothing);
      expect(find.textContaining('viewBox'), findsNothing);
    });
  });

  group('card interactions', () {
    testWidgets('코드 toggle reveals raw source', (tester) async {
      final spec = parseChatChartSpec(_barChartJson);
      await tester.pumpWidget(
        _wrap(
          ChatVisualBlockCard(
            kind: 'chart',
            source: _barChartJson,
            isDark: false,
            title: spec!.title,
            visual: _TestFitted(ChatChartCanvas(spec: spec, isDark: false)),
            canvas: ChatChartCanvas(spec: spec, isDark: false),
          ),
        ),
      );
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsNothing);
      await tester.tap(find.byKey(const ValueKey('chat-visual-code-toggle')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsOneWidget);
      expect(find.textContaining('"type": "bar"'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('chat-visual-code-toggle')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('확대 opens fullscreen InteractiveViewer and closes cleanly', (tester) async {
      final spec = parseChatChartSpec(_barChartJson);
      await tester.pumpWidget(
        _wrap(
          ChatVisualBlockCard(
            kind: 'chart',
            source: _barChartJson,
            isDark: false,
            visual: _TestFitted(ChatChartCanvas(spec: spec!, isDark: false)),
            canvas: ChatChartCanvas(spec: spec, isDark: false),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('chat-visual-fullscreen')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-visual-fullscreen-viewer')), findsOneWidget);
      expect(find.byType(InteractiveViewer), findsOneWidget);
      final viewer = tester.widget<InteractiveViewer>(
        find.byKey(const ValueKey('chat-visual-fullscreen-viewer')),
      );
      expect(viewer.minScale, 0.6);
      expect(viewer.maxScale, 4.0);
      await tester.tap(find.byKey(const ValueKey('chat-visual-fullscreen-close')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-visual-fullscreen-viewer')), findsNothing);
      expect(tester.takeException(), isNull);
    });
  });

  group('malformed fallback', () {
    testWidgets('malformed JSON chart falls back to code card', (tester) async {
      const segment = ChatVisualSegment(
        kind: ChatVisualSegmentKind.chart,
        text: '{broken json',
      );
      await tester.pumpWidget(
        _wrap(
          Builder(
            builder: (context) =>
                buildChatVisualBlockCard(context, segment, isDark: false),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-visual-fullscreen')), findsOneWidget);
      // Fullscreen button disabled on fallback.
      await tester.tap(find.byKey(const ValueKey('chat-visual-fullscreen')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-visual-fullscreen-dialog')), findsNothing);
    });

    testWidgets('malformed mermaid falls back safely', (tester) async {
      const segment = ChatVisualSegment(kind: ChatVisualSegmentKind.mermaid, text: 'gibberish');
      await tester.pumpWidget(
        _wrap(
          Builder(
            builder: (context) =>
                buildChatVisualBlockCard(context, segment, isDark: true),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsOneWidget);
    });

    testWidgets('malformed svg falls back safely', (tester) async {
      const segment = ChatVisualSegment(kind: ChatVisualSegmentKind.svg, text: '');
      await tester.pumpWidget(
        _wrap(
          Builder(
            builder: (context) =>
                buildChatVisualBlockCard(context, segment, isDark: false),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsOneWidget);
    });

    testWidgets('svg without closing </svg> root falls back to code view', (tester) async {
      const text =
          '```svg\n<svg viewBox="0 0 100 50"><rect x="0" y="0" width="20" height="20" fill="teal"/>\n```';
      await tester.pumpWidget(
        _wrap(
          ChatVisualSegmentsView(
            text: text,
            isDark: false,
            proseBuilder: (prose) => Text(prose.trim()),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-card-svg')), findsOneWidget);
      // Truncated root: clean code fallback, no half-rendered dark box.
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-svg-canvas')), findsNothing);
      // Full source stays visible in the fallback (nothing swallowed).
      expect(find.textContaining('viewBox="0 0 100 50"'), findsOneWidget);
    });

    testWidgets('svg with zero valid elements falls back to code view', (tester) async {
      const segment = ChatVisualSegment(
        kind: ChatVisualSegmentKind.svg,
        text: '<svg viewBox="0 0 100 50"><title>메타데이터만</title></svg>',
      );
      await tester.pumpWidget(
        _wrap(
          Builder(
            builder: (context) =>
                buildChatVisualBlockCard(context, segment, isDark: false),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-svg-canvas')), findsNothing);
    });

    testWidgets('renders >3.5KB multi-group Korean SVG with &, px units, and job header', (tester) async {
      final groups = List.generate(
        36,
        (i) =>
            '  <g transform="translate(20, ${40 + i * 28})">'
            '<rect width="200" height="24" fill="#1e293b"/>'
            '<text x="8" y="16" fill="#e2e8f0" font-size="11px">구독 & 혜택 R&D 항목 $i</text>'
            '</g>',
      ).join('\n');
      final largeSvg = '<svg viewBox="0 0 680 1200" xmlns="http://www.w3.org/2000/svg">\n'
          '  <rect width="680" height="1200" fill="#0f172a" stroke="#334155" stroke-width="2px"/>\n'
          '$groups\n'
          '</svg>';
      expect(largeSvg.length, greaterThan(3500));

      final msg = '📋 [작업 완료 · SVG 보고]\n```svg\n$largeSvg\n```\n후속 안내.';
      final doc = parseSvgDocument(largeSvg)!;
      expect(doc.shapes.length, 37);
      expect(doc.texts.length, 36);
      expect(doc.texts.first.fontSize, 11);
      expect(doc.texts.first.text, '구독 & 혜택 R&D 항목 0');
      expect(doc.texts.last.text, '구독 & 혜택 R&D 항목 35');

      await tester.pumpWidget(
        _wrap(
          SingleChildScrollView(
            child: ChatVisualSegmentsView(
              text: msg,
              isDark: true,
              proseBuilder: (prose) => Text(prose.trim()),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.byKey(const ValueKey('chat-visual-card-svg')), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-svg-canvas')), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-visual-code-fallback')), findsNothing);
      expect(find.text('구독 & 혜택 R&D 항목 35'), findsOneWidget);
    });

    test('tspan inside translated group does not double-subtract translate offset', () {
      const svg = '<svg viewBox="0 0 200 100">'
          '<g transform="translate(10, 20)">'
          '<text x="5" y="10" font-size="12px">A<tspan dy="14">B</tspan></text>'
          '</g></svg>';
      final doc = parseSvgDocument(svg)!;
      expect(doc.texts.length, 2);
      expect(doc.texts[0].x, 15);
      expect(doc.texts[0].y, 30);
      expect(doc.texts[1].x, 15);
      expect(doc.texts[1].y, 44);
    });
  });

  group('segments view', () {
    testWidgets('interleaves prose and visual cards', (tester) async {
      final text = '설명입니다.\n```chart\n$_barChartJson\n```\n```mermaid\n$_flowchartSrc\n```\n마무리.';
      await tester.pumpWidget(
        _wrap(
          ChatVisualSegmentsView(
            text: text,
            isDark: false,
            proseBuilder: (prose) => Text(prose.trim()),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text('설명입니다.'), findsOneWidget);
      expect(find.text('마무리.'), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-visual-card-chart')), findsOneWidget);
      expect(find.byKey(const ValueKey('chat-visual-card-mermaid')), findsOneWidget);
    });
  });

  group('constrained layout 360x640 @1.3x both themes', () {
    final combos = [
      ('light', ThemeData.light()),
      ('dark', ThemeData.dark()),
    ];
    for (final (name, theme) in combos) {
      testWidgets('no overflow in $name theme', (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        tester.platformDispatcher.textScaleFactorTestValue = 1.3;
        addTearDown(tester.platformDispatcher.clearAllTestValues);
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final text = '안녕하세요 요약입니다.\n```chart\n$_barChartJson\n```\n'
            '```mermaid\n$_flowchartSrc\n```\n```svg\n$_svgSrc\n```';
        await tester.pumpWidget(
          MaterialApp(
            theme: theme,
            home: Scaffold(
              body: SingleChildScrollView(
                child: Padding(
                  padding: const EdgeInsets.all(8),
                  child: ChatVisualSegmentsView(
                    text: text,
                    isDark: theme.brightness == Brightness.dark,
                    proseBuilder: (prose) => Text(
                      prose.trim(),
                      style: const TextStyle(fontSize: 13.5, height: 1.44),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(find.byKey(const ValueKey('chat-visual-card-chart')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-visual-card-mermaid')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-visual-card-svg')), findsOneWidget);
      });
    }
  });
}

class _TestFitted extends StatelessWidget {
  const _TestFitted(this.canvas);

  final Widget canvas;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 230,
      width: double.infinity,
      child: FittedBox(
        fit: BoxFit.contain,
        clipBehavior: Clip.hardEdge,
        child: canvas,
      ),
    );
  }
}
