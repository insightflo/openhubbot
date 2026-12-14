import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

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
      expect(find.text('한글 제목'), findsNothing); // painted, not Text widget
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
