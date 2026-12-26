"""Chat visual renderers for the web dashboard: sanitized SVG, charts, Mermaid.

Guards the ``chat-visual`` contract in ``dashboard.html``:

1. ``renderSanitizedSvgElement(rawSvg)`` — strict allowlist sanitizer built on
   ``DOMParser`` + ``createElementNS`` rebuild (drops ``<script>``,
   ``<foreignObject>``, ``on*`` handlers and non-local ``url()``/scheme values).
2. ``renderChartVisualSvg(json)`` — native ``createElementNS`` vector renderer for
   ``bar`` / ``horizontal_bar`` / ``line`` / ``donut`` / ``progress`` chart specs.
3. ``renderMermaidVisualSvg(source)`` — pure-JS Mermaid parser + layout for
   ``flowchart TD/LR`` and ``sequenceDiagram`` (arrowheads, CJK-aware node widths).
4. ``buildChatVisualCard`` shell + ``#chatVisualLightbox`` fullscreen zoom lightbox
   (ESC/backdrop close, ARIA labels, focus restore) and the TTS fence stripper.
5. Strict DOM-construction safety: ZERO ``innerHTML`` / ``outerHTML`` /
   ``insertAdjacentHTML`` / ``eval`` / ``new Function`` anywhere in the new code.

The behavior tests run the dashboard JS under Bun with a real DOM (linkedom).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
SKILLS_PATH = ROOT / "hubbot_skills.ts"
ENGINE_PATH = ROOT / "services/hubbot-rust/crates/hubbot-rig/src/guidelines.rs"

CV_START = "// --- Chat visual card: sanitized SVG · chart · Mermaid renderer (start) ---"
CV_END = "// --- Chat visual card: sanitized SVG · chart · Mermaid renderer (end) ---"
CV_CSS_START = "/* --- Chat visual cards: sanitized SVG · charts · Mermaid (start) --- */"
CV_CSS_END = "/* --- Chat visual cards: sanitized SVG · charts · Mermaid (end) --- */"

FORBIDDEN_DOM_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function")

EXPECTED_EXEC_PROMPT = (
    "executive_briefing: 보고는 항상 사용자 현재 시간대(current_time) 기준으로 환산하고, "
    "[긴급·오늘 마감 → 사용자만 결정할 3건 이내(추천안 1줄 포함) → 내가 처리할 일 → 참고] 순으로 간결히 정리한다. "
    "수치·진행률·비교·흐름·구조 보고에는 ```chart(bar/line/donut/progress JSON)·```mermaid·```svg "
    "시각 블록을 적극 활용하되, 도시에·scope·폐루프·probe·백그라운드 작업 #N·무분별한 #메시지ID 나열은 금지한다."
)

ENGINE_CHAT_VISUAL_LINE = "현황·진행률·비교·일정·아키텍처·흐름을 보고할 때는 텍스트만 길게 나열하지 말고"
ENGINE_VOICE_VISUAL_BAN = "```chart·```mermaid·```svg 시각 블록을 절대 사용하지 마세요."

XSS_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
    '<defs><linearGradient id="grad1"><stop offset="0" stop-color="#38bdf8"/></linearGradient></defs>'
    "<script>alert(1)</script>"
    "<foreignObject><div>evil</div></foreignObject>"
    '<rect x="0" y="0" width="10" height="10" fill="url(#grad1)" onload="alert(2)"/>'
    '<circle cx="5" cy="5" r="4" stroke="url(#grad2)"/>'
    '<text x="1" y="2">hello</text>'
    '<path d="M0 0L10 10" fill="javascript:alert(3)"/>'
    '<a href="javascript:alert(4)"><text>bad link</text></a>'
    '<image href="https://evil.example/x.png" x="0" y="0" width="1" height="1"/>'
    "</svg>"
)

CHART_BAR = {
    "type": "bar",
    "title": "주간 처리량",
    "subtitle": "최근 7일",
    "unit": "건",
    "items": [
        {"label": "월요일", "value": 12, "color": "blue"},
        {"label": "화요일", "value": 34, "color": "green"},
        {"label": "수요일", "value": 21, "color": "amber"},
    ],
}
CHART_HBAR = {
    "type": "horizontal_bar",
    "title": "봇별 업무 수",
    "unit": "개",
    "items": [
        {"label": "헌터", "value": 18},
        {"label": "지수", "value": 12},
        {"label": "세라", "value": 7},
    ],
}
CHART_LINE = {
    "type": "line",
    "title": "응답 시간 추이",
    "unit": "ms",
    "labels": ["1주", "2주", "3주", "4주"],
    "values": [820, 640, 710, 430],
}
CHART_DONUT = {
    "type": "donut",
    "title": "점유율",
    "items": [
        {"label": "A팀", "value": 30, "color": "blue"},
        {"label": "B팀", "value": 10, "color": "teal"},
    ],
}
CHART_PROGRESS = {
    "type": "progress",
    "title": "배포 진행률",
    "items": [
        {"label": "빌드", "value": 100, "max": 100, "color": "green", "note": "완료"},
        {"label": "배포", "value": 75, "max": 100, "color": "blue"},
        {"label": "검증", "value": 3, "max": 12, "color": "amber", "note": "12건 중 3건 통과"},
    ],
}
CHART_SPECS = {
    "bar": CHART_BAR,
    "horizontal_bar": CHART_HBAR,
    "line": CHART_LINE,
    "donut": CHART_DONUT,
    "progress": CHART_PROGRESS,
}

MERMAID_TD = (
    "flowchart TD\n"
    "A[시작] -->|승인| B{결제 필요?}\n"
    "B -->|예| C[결제 처리]\n"
    "B -->|아니오| D[완료]\n"
    "C --> D"
)
MERMAID_LR = "flowchart LR\nA[요청 수신] --> B[검증] --> C[실행] --> D[보고]"
MERMAID_SEQ = (
    "sequenceDiagram\n"
    "participant U as 사용자\n"
    "participant S as 서버\n"
    "U->>S: 요청 전송\n"
    "S-->>U: 응답 반환\n"
    "U->S: 확인"
)
MERMAID_LIVE_4513 = (
    "flowchart TD\n"
    "CEO((\"대표님\")) --> HUB[\"허브봇 · 운영 총괄\"]\n"
    "HUB -.-> SB1[\"PiPi · 뮤즈2\"]\n"
    "classDef off fill:#1f2937,stroke:#475569,color:#e5e7eb\n"
    "class PXH,PB,SB2 off"
)


def _linkedom_path() -> Path | None:
    candidates = [
        ROOT / "node_modules" / "linkedom",
        Path.home() / ".bun" / "install" / "global" / "node_modules" / "linkedom",
    ]
    bun_install = os.environ.get("BUN_INSTALL")
    if bun_install:
        candidates.append(Path(os.environ["BUN_INSTALL"]) / "install" / "global" / "node_modules" / "linkedom")
    for cand in candidates:
        if (cand / "esm" / "index.js").exists():
            return cand
    return None


def _extract_visual_block(html: str) -> str:
    start = html.index(CV_START)
    end = html.index(CV_END, start) + len(CV_END)
    return html[start:end]


def _extract_lightbox_markup(html: str) -> str:
    match = re.search(r'<dialog id="chatVisualLightbox".*?</dialog>', html, re.DOTALL)
    assert match is not None, "dashboard.html lost the #chatVisualLightbox dialog"
    return match.group(0)


def _extract_top_level_function(html: str, name: str) -> str:
    lines = html.split("\n")
    starts = [i for i, line in enumerate(lines) if line.startswith(f"function {name}(")]
    if len(starts) != 1:
        raise AssertionError(f"expected exactly one top-level definition of {name}, found {len(starts)}")
    start = starts[0]
    end = start + 1
    while end < len(lines) and lines[end] != "}":
        end += 1
    return "\n".join(lines[start : end + 1])


def _extract_const_line(html: str, name: str) -> str:
    prefix = f"const {name} = "
    lines = [line for line in html.split("\n") if line.startswith(prefix)]
    if len(lines) != 1:
        raise AssertionError(f"expected exactly one top-level const {name}, found {len(lines)}")
    return lines[0]


def _run_bun_json(js_body: str) -> dict:
    bun = shutil.which("bun")
    if bun is None:
        raise unittest.SkipTest("bun is required for chat visual behavior tests")
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for chat visual behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _harness(body: str, extra_functions: tuple[str, ...] = ()) -> str:
    html = DASHBOARD_PATH.read_text(encoding="utf-8")
    linkedom = _linkedom_path()
    if linkedom is None:
        raise unittest.SkipTest("linkedom is required for chat visual behavior tests")
    parts = [
        f"import {{ DOMParser, parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
        "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(_extract_lightbox_markup(html)) + " + '</body></html>');",
        "const document = page.document;",
        "globalThis.document = document;",
        "globalThis.DOMParser = DOMParser;",
        "const text = value => value == null ? '' : String(value);",
        "const t = (ko, en) => ko;",
        "const copyLog = [];",
        "const copyPlainText = (src, btn) => { copyLog.push(String(src)); };",
        "const openLinkWithSafetyCheck = () => {};",
        "const el = (tag, className, content) => { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; };",
        _extract_top_level_function(html, "el").split("\n", 1)[1],  # keep dashboard's el body shape out; prelude defines it
    ]
    # The prelude already defines `el`; drop the duplicate placeholder entry.
    parts = parts[:-1]
    parts.append(_extract_const_line(html, "MD_HEADING_RE"))
    parts.append(_extract_visual_block(html))
    for name in extra_functions:
        parts.append(_extract_top_level_function(html, name))
    parts.append(
        """
function serialize(node) {
  const attrs = {};
  for (const attr of (node.attributes || [])) attrs[attr.name] = attr.value;
  return { tag: node.tagName, attrs, text: node.textContent, children: Array.from(node.children || []).map(serialize) };
}
function flat(node, out) {
  out.push({ tag: node.tag, text: node.text, attrs: node.attrs });
  for (const child of node.children) flat(child, out);
  return out;
}
function textsOf(node) { return flat(node, []).map(n => n.text).filter(Boolean); }
function findAll(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const child of root.children) findAll(child, pred, out);
  return out;
}
function findButton(root, label) {
  return findAll(root, n => n.tag === 'BUTTON' && (n.text || '').trim() === label)[0] || null;
}
"""
    )
    parts.append(body)
    return "\n".join(parts)


class ChatVisualsStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.block = _extract_visual_block(cls.html)
        css_start = cls.html.index(CV_CSS_START)
        css_end = cls.html.index(CV_CSS_END, css_start) + len(CV_CSS_END)
        cls.css = cls.html[css_start:css_end]

    def test_markers_are_unique(self) -> None:
        self.assertEqual(self.html.count(CV_START), 1)
        self.assertEqual(self.html.count(CV_END), 1)
        self.assertEqual(self.html.count(CV_CSS_START), 1)
        self.assertEqual(self.html.count(CV_CSS_END), 1)

    def test_zero_html_writer_primitives_everywhere(self) -> None:
        for forbidden in FORBIDDEN_DOM_WRITERS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.html)

    def test_visual_block_is_dom_constructor_only(self) -> None:
        self.assertIn("document.createElementNS(", self.block)
        self.assertIn("document.createElement(", self.block)
        self.assertIn("DOMParser().parseFromString", self.block)
        self.assertIn("textContent", self.block)

    def test_sanitizer_allowlists_and_drop_lists(self) -> None:
        for tag in ("'script'", "'foreignobject'", "'iframe'", "'style'", "'use'", "'animate'", "'feimage'"):
            with self.subTest(tag=tag):
                self.assertIn(tag, self.block)
        for tag in ("'rect'", "'path'", "'text'", "'lineargradient'", "'clippath'"):
            with self.subTest(tag=tag):
                self.assertIn(tag, self.block)

    def test_css_uses_tabular_nums_and_no_transition_all(self) -> None:
        self.assertIn("font-variant-numeric:tabular-nums", self.css)
        self.assertIn(".chat-visual-card", self.css)
        self.assertIn(".chat-visual-stage", self.css)
        self.assertIn("#chatVisualLightbox", self.css)
        for pattern in ("transition:all", "transition: all", "transition :all"):
            with self.subTest(pattern=pattern):
                self.assertNotIn(pattern, self.html)

    def test_lightbox_markup_and_aria(self) -> None:
        markup = _extract_lightbox_markup(self.html)
        self.assertIn('id="chatVisualLightbox"', markup)
        self.assertIn('role="dialog"', markup)
        self.assertIn('aria-modal="true"', markup)
        self.assertIn('id="chatVisualLightboxClose"', markup)
        self.assertIn('aria-label="닫기"', markup)
        self.assertIn('id="chatVisualLbZoomIn"', markup)
        self.assertIn('aria-label="확대"', markup)
        self.assertIn('id="chatVisualLbZoomOut"', markup)
        self.assertIn('aria-label="축소"', markup)
        self.assertIn('id="chatVisualLightboxStage"', markup)

    def test_lightbox_js_wiring_esc_backdrop_focus(self) -> None:
        self.assertIn("event.key !== 'Escape' && event.key !== 'Esc'", self.block)
        self.assertIn("event.target === lb", self.block)
        self.assertIn("lastFocus", self.block)
        self.assertIn("wireChatVisualLightbox", self.html)
        # Chart/visual numbers use the tabular-nums class.
        self.assertIn("class: 'cv-num'", self.block)

    def test_chat_rendering_routes_visual_fences_to_visual_cards(self) -> None:
        fn = _extract_top_level_function(self.html, "renderMentionParagraph")
        self.assertIn("buildChatVisualCard(", fn)
        self.assertIn("fenceLang === 'chart' || fenceLang === 'hubbot-chart'", fn)
        self.assertIn("fenceLang === 'diagram'", fn)
        self.assertNotIn("renderDiagramCard(", fn)
        # hubbot-card fences keep flowing through the plain code-block branch.
        self.assertIn("type:'code'", fn)

    def test_long_message_fold_is_skipped_for_visual_messages(self) -> None:
        idx = self.html.index("const foldMeta = typeof formatMessageFoldMeta")
        window = self.html[idx : idx + 400]
        self.assertIn("messageHasVisualBlocks(displayBody)", window)

    def test_tts_speech_helper_strips_visual_fences(self) -> None:
        fn = _extract_top_level_function(self.html, "cleanTextForChatSpeech")
        self.assertIn("stripChatVisualFencesForSpeech", fn)
        stripper = _extract_top_level_function(self.html, "stripChatVisualFencesForSpeech")
        self.assertIn("scanChatVisualFenceRanges", stripper)
        tags_const = _extract_const_line(self.html, "CHAT_VISUAL_TAGS")
        for kind in ("svg", "chart", "hubbot-chart", "mermaid", "diagram"):
            with self.subTest(kind=kind):
                self.assertIn(f"'{kind}'", tags_const)

    def test_skills_prompt_is_byte_for_byte_parity(self) -> None:
        skills = SKILLS_PATH.read_text(encoding="utf-8")
        self.assertIn('prompt: "' + EXPECTED_EXEC_PROMPT + '",', skills)
        self.assertIn('export const PROMPT_SECTION_MAX_CHARS = 3600;', skills)

    def test_engine_prompt_has_chat_mode_visual_instruction(self) -> None:
        engine = ENGINE_PATH.read_text(encoding="utf-8")
        self.assertIn(ENGINE_CHAT_VISUAL_LINE, engine)
        # The chat example must be strict JSON: the old pseudo-JSON example
        # (`JSON({type:...})`, bare keys) was copied verbatim by the LLM and
        # left raw source in the app and web chart cards.
        self.assertIn('{\\"type\\":\\"bar\\",\\"title\\"', engine)
        self.assertNotIn("```chart JSON(", engine)
        self.assertIn(ENGINE_VOICE_VISUAL_BAN, engine)


# Real 12/25 executive briefing chart: pseudo-JSON with a JSON( ) wrapper,
# bare keys and a trailing comma. It must render, not show raw source.
PSEUDO_JSON_CHART = (
    'JSON({type:"horizontal_bar", title:"12/25 하루 성과 (건)", unit:"건", '
    'items:[{label:"업무 완료", value:3, color:"#0f766e", note:"#204·#119·#209"},'
    "{label:'발행 완료', value:3, color:'#2563eb', note:'릴스·쇼츠·롱폼'},]})"
)


class ChatVisualRelaxedChartJsonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = _run_bun_json(
            _harness(
                "const pseudo = " + json.dumps(PSEUDO_JSON_CHART, ensure_ascii=False) + ";\n"
                "const svg = renderChartVisualSvg(pseudo);\n"
                "const card = buildChatVisualCard('chart', pseudo);\n"
                "console.log(JSON.stringify({"
                " parsed: chatVisualRelaxedJson(pseudo),"
                " svg: svg ? serialize(svg) : null,"
                " cardHasSvg: !!card.querySelector('svg'),"
                " strict: chatVisualRelaxedJson('{\"type\":\"bar\",\"items\":[{\"label\":\"a\",\"value\":1}]}'),"
                " garbage: chatVisualRelaxedJson('{not json'),"
                " unclosed: chatVisualRelaxedJson(\"{type:'bar\")"
                " }));"
            )
        )

    def test_pseudo_json_chart_is_parsed(self) -> None:
        parsed = self.result["parsed"]
        self.assertEqual(parsed["type"], "horizontal_bar")
        self.assertEqual(parsed["unit"], "건")
        self.assertEqual([i["label"] for i in parsed["items"]], ["업무 완료", "발행 완료"])
        self.assertEqual(parsed["items"][0]["note"], "#204·#119·#209")

    def test_pseudo_json_chart_renders_svg_card(self) -> None:
        self.assertIsNotNone(self.result["svg"])
        self.assertEqual(self.result["svg"]["tag"], "SVG")
        self.assertTrue(self.result["cardHasSvg"])
        joined = json.dumps(self.result["svg"], ensure_ascii=False)
        self.assertIn("12/25 하루 성과 (건)", joined)
        self.assertNotIn("JSON(", joined)

    def test_strict_json_unchanged_and_garbage_still_null(self) -> None:
        self.assertEqual(self.result["strict"], {"type": "bar", "items": [{"label": "a", "value": 1}]})
        self.assertIsNone(self.result["garbage"])
        self.assertIsNone(self.result["unclosed"])


class ChatVisualSanitizerNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.html = html
        cls.result = _run_bun_json(
            _harness(
                "const svg = renderSanitizedSvgElement(" + json.dumps(XSS_SVG) + ");\n"
                "const out = svg ? serialize(svg) : null;\n"
                "console.log(JSON.stringify({ svg: out,"
                " garbage: renderSanitizedSvgElement('this is not svg at all'),"
                " empty: renderSanitizedSvgElement(''),"
                " nonSvgRoot: renderSanitizedSvgElement('<div><span>x</span></div>') }));"
            )
        )

    def _flat(self) -> list[dict]:
        out: list[dict] = []
        def walk(node: dict) -> None:
            out.append(node)
            for child in node["children"]:
                walk(child)
        walk(self.result["svg"])
        return out

    def test_xss_svg_is_sanitized_but_kept(self) -> None:
        self.assertIsNotNone(self.result["svg"])
        nodes = self._flat()
        tags = [n["tag"] for n in nodes]
        self.assertEqual(tags[0], "SVG")
        for forbidden in ("SCRIPT", "FOREIGNOBJECT", "A", "IMAGE"):
            with self.subTest(tag=forbidden):
                self.assertNotIn(forbidden, tags)
        joined = json.dumps(nodes, ensure_ascii=False)
        self.assertNotIn("alert", joined)
        self.assertNotIn("onload", joined.lower())
        self.assertNotIn("evil", joined)
        self.assertNotIn("evil.example", joined)

    def test_valid_geometry_is_preserved(self) -> None:
        nodes = self._flat()
        rects = [n for n in nodes if n["tag"] == "RECT"]
        self.assertEqual(len(rects), 1)
        self.assertEqual(rects[0]["attrs"].get("width"), "10")
        self.assertEqual(rects[0]["attrs"].get("fill"), "url(#grad1)")
        circles = [n for n in nodes if n["tag"] == "CIRCLE"]
        self.assertEqual(circles[0]["attrs"].get("stroke"), "url(#grad2)")
        texts = [n for n in nodes if n["tag"] == "TEXT"]
        self.assertEqual(texts[0]["text"], "hello")
        paths = [n for n in nodes if n["tag"] == "PATH"]
        self.assertEqual(len(paths), 1)
        self.assertNotIn("fill", paths[0]["attrs"])

    def test_canonical_camelcase_and_responsive_root(self) -> None:
        root = self.result["svg"]
        self.assertIn("LINEARGRADIENT", [n["tag"] for n in self._flat()])
        self.assertEqual(root["attrs"].get("viewBox"), "0 0 100 100")
        style = root["attrs"].get("style", "")
        for fragment in ("width:100%", "max-width:100%", "height:auto", "display:block"):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, style)

    def test_malformed_svg_degrades_to_null(self) -> None:
        self.assertIsNone(self.result["garbage"])
        self.assertIsNone(self.result["empty"])
        self.assertIsNone(self.result["nonSvgRoot"])

    def test_missing_viewbox_is_synthesized(self) -> None:
        result = _run_bun_json(
            _harness(
                "const svg = renderSanitizedSvgElement('<svg width=\"320\" height=\"180\"><rect x=\"1\" y=\"1\" width=\"2\" height=\"2\"/></svg>');\n"
                "console.log(JSON.stringify({ viewBox: svg ? svg.getAttribute('viewBox') : null }));"
            )
        )
        self.assertEqual(result["viewBox"], "0 0 320 180")


class ChatVisualChartNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        bodies = []
        cases = []
        for name, spec in CHART_SPECS.items():
            bodies.append("const c_" + name + " = renderChartVisualSvg(" + json.dumps(json.dumps(spec, ensure_ascii=False), ensure_ascii=False) + ");")
            cases.append(name + ": c_" + name + " ? serialize(c_" + name + ") : null")
        bodies.append(
            "const malformed = [renderChartVisualSvg('not json at all'),"
            " renderChartVisualSvg(JSON.stringify({type:'bar',items:[]})),"
            " renderChartVisualSvg(JSON.stringify({type:'pie3d',items:[{label:'a',value:1}]}))];"
        )
        bodies.append("console.log(JSON.stringify({ " + ", ".join(cases) + ", malformed }));")
        cls.result = _run_bun_json(_harness("\n".join(bodies)))

    def _flat(self, key: str) -> list[dict]:
        out: list[dict] = []
        def walk(node: dict) -> None:
            out.append(node)
            for child in node["children"]:
                walk(child)
        walk(self.result[key])
        return out

    def _texts(self, key: str) -> list[str]:
        return [n["text"] for n in self._flat(key) if n["text"]]

    def test_all_five_chart_types_render_svg(self) -> None:
        for key in CHART_SPECS:
            with self.subTest(chart=key):
                nodes = self._flat(key)
                self.assertEqual(nodes[0]["tag"], "SVG")
                self.assertIn("viewBox", nodes[0]["attrs"])

    def test_bar_chart_has_title_values_and_gridlines(self) -> None:
        texts = self._texts("bar")
        self.assertIn("주간 처리량", texts)
        self.assertIn("최근 7일", texts)
        for value in ("12 건", "34 건", "21 건"):
            with self.subTest(value=value):
                self.assertIn(value, texts)
        self.assertIn("LINE", [n["tag"] for n in self._flat("bar")])
        self.assertIn("월요일", texts)

    def test_horizontal_bar_aligns_korean_labels_and_values(self) -> None:
        nodes = self._flat("horizontal_bar")
        texts = self._texts("horizontal_bar")
        self.assertIn("봇별 업무 수", texts)
        self.assertIn("헌터", texts)
        for value in ("18 개", "12 개", "7 개"):
            with self.subTest(value=value):
                self.assertIn(value, texts)
        value_nodes = [n for n in nodes if n["tag"] == "TEXT" and "개" in n["text"]]
        self.assertTrue(value_nodes)
        self.assertEqual(value_nodes[0]["attrs"].get("text-anchor"), "start")

    def test_line_chart_draws_polyline_points_and_area(self) -> None:
        nodes = self._flat("line")
        texts = self._texts("line")
        tags = [n["tag"] for n in nodes]
        self.assertIn("POLYLINE", tags)
        self.assertIn("POLYGON", tags)
        self.assertIn("CIRCLE", tags)
        self.assertIn("응답 시간 추이", texts)
        for value in ("820 ms", "640 ms", "430 ms"):
            with self.subTest(value=value):
                self.assertIn(value, texts)

    def test_donut_chart_has_center_total_and_percent_legend(self) -> None:
        texts = self._texts("donut")
        self.assertIn("점유율", texts)
        self.assertIn("전체", texts)
        self.assertIn("A팀", texts)
        self.assertIn("30 · 75%", texts)
        self.assertIn("10 · 25%", texts)
        self.assertIn("PATH", [n["tag"] for n in self._flat("donut")])

    def test_progress_chart_has_percent_badges_and_notes(self) -> None:
        texts = self._texts("progress")
        self.assertIn("배포 진행률", texts)
        self.assertIn("100%", texts)
        self.assertIn("75%", texts)
        self.assertIn("25%", texts)
        self.assertIn("완료", texts)
        self.assertIn("12건 중 3건 통과", texts)

    def test_malformed_chart_json_degrades_to_null(self) -> None:
        self.assertEqual(self.result["malformed"], [None, None, None])

    def test_chart_numbers_use_tabular_nums_class(self) -> None:
        nodes = self._flat("bar")
        value_texts = [n for n in nodes if n["tag"] == "TEXT" and "건" in n["text"]]
        self.assertTrue(value_texts)
        for node in value_texts:
            with self.subTest(text=node["text"]):
                self.assertEqual(node["attrs"].get("class"), "cv-num")


class ChatVisualMermaidNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        body = (
            "const td = renderMermaidVisualSvg(" + json.dumps(MERMAID_TD, ensure_ascii=False) + ");\n"
            "const lr = renderMermaidVisualSvg(" + json.dumps(MERMAID_LR, ensure_ascii=False) + ");\n"
            "const seq = renderMermaidVisualSvg(" + json.dumps(MERMAID_SEQ, ensure_ascii=False) + ");\n"
            "const bad = [renderMermaidVisualSvg('pie title x\\n\"a\":1'),"
            " renderMermaidVisualSvg(''),"
            " renderMermaidVisualSvg('gantt\\nfoo : bar'),"
            " renderMermaidVisualSvg('flowchart TD\\n%% only a comment')];\n"
            "console.log(JSON.stringify({ td: td ? serialize(td) : null,"
            " lr: lr ? serialize(lr) : null,"
            " seq: seq ? serialize(seq) : null, bad, cycle: renderMermaidVisualSvg('flowchart TD\\nA[시작] --> B[다음]\\nB --> A') ? 'ok' : null }));"
        )
        cls.result = _run_bun_json(_harness(body))

    def _flat(self, key: str) -> list[dict]:
        out: list[dict] = []
        def walk(node: dict) -> None:
            out.append(node)
            for child in node["children"]:
                walk(child)
        walk(self.result[key])
        return out

    def test_flowchart_td_renders_all_nodes_and_shapes(self) -> None:
        nodes = self._flat("td")
        texts = [n["text"] for n in nodes if n["text"]]
        for label in ("시작", "결제 필요?", "결제 처리", "완료"):
            with self.subTest(label=label):
                self.assertIn(label, texts)
        tags = [n["tag"] for n in nodes]
        self.assertIn("POLYGON", tags, "diamond node must render as polygon")
        self.assertIn("RECT", tags)

    def test_flowchart_td_renders_arrows_and_edge_labels(self) -> None:
        nodes = self._flat("td")
        texts = [n["text"] for n in nodes if n["text"]]
        for label in ("승인", "예", "아니오"):
            with self.subTest(label=label):
                self.assertIn(label, texts)
        edge_paths = [n for n in nodes if n["tag"] == "PATH" and n["attrs"].get("marker-end") == "url(#cv-mmd-arrow)"]
        self.assertEqual(len(edge_paths), 4)
        markers = [n for n in nodes if n["tag"] == "MARKER"]
        self.assertEqual(markers[0]["attrs"].get("id"), "cv-mmd-arrow")

    def test_flowchart_lr_lays_out_left_to_right(self) -> None:
        nodes = self._flat("lr")
        texts = [n["text"] for n in nodes if n["text"]]
        for label in ("요청 수신", "검증", "실행", "보고"):
            with self.subTest(label=label):
                self.assertIn(label, texts)
        rects = [n for n in nodes if n["tag"] == "RECT"]
        xs = sorted(float(n["attrs"]["x"]) for n in rects)
        self.assertEqual(len(xs), 4)
        self.assertLess(xs[0], xs[-1], "LR layout must place later nodes to the right")
        root = self.result["lr"]
        viewbox = root["attrs"]["viewBox"]
        width = float(viewbox.split(" ")[2])
        self.assertGreater(width, xs[-1], "canvas must contain the last column")

    def test_sequence_diagram_renders_participants_lifelines_and_arrows(self) -> None:
        nodes = self._flat("seq")
        texts = [n["text"] for n in nodes if n["text"]]
        for label in ("사용자", "서버", "요청 전송", "응답 반환", "확인"):
            with self.subTest(label=label):
                self.assertIn(label, texts)
        tags = [n["tag"] for n in nodes]
        self.assertEqual(tags.count("RECT"), 2, "two participant header boxes")
        lines = [n for n in nodes if n["tag"] == "LINE"]
        self.assertTrue(lines)
        dashed = [n for n in lines if n["attrs"].get("stroke-dasharray")]
        self.assertTrue(dashed, "lifelines must be dashed")
        arrow_lines = [n for n in lines if n["attrs"].get("marker-end") == "url(#cv-mmd-arrow)"]
        self.assertEqual(len(arrow_lines), 3)

    def test_unrecognized_mermaid_returns_null_without_throwing(self) -> None:
        self.assertEqual(self.result["bad"], [None, None, None, None])

    def test_cyclic_flowchart_still_renders(self) -> None:
        self.assertEqual(self.result["cycle"], "ok")

    def test_live_4513_double_delim_quoted_labels_and_directives(self) -> None:
        result = _run_bun_json(
            _harness(
                "const svg = renderMermaidVisualSvg(" + json.dumps(MERMAID_LIVE_4513, ensure_ascii=False) + ");\n"
                "const nodes = flat(serialize(svg), []);\n"
                "console.log(JSON.stringify({"
                " texts: nodes.filter(n => n.tag === 'TEXT').map(n => n.text),"
                " nodeRects: nodes.filter(n => n.tag === 'RECT').length,"
                " edgePaths: nodes.filter(n => n.tag === 'PATH' && n.attrs['marker-end'] === 'url(#cv-mmd-arrow)').length"
                " }));"
            )
        )
        texts = result["texts"]
        self.assertIn("대표님", texts)
        self.assertIn("허브봇 · 운영 총괄", texts)
        self.assertIn("PiPi · 뮤즈2", texts)
        self.assertNotIn("(\"대표님\")", texts)
        self.assertNotIn("\"허브봇 · 운영 총괄\"", texts)
        self.assertFalse(any(t.startswith("classDef") or t.startswith("class ") for t in texts))
        self.assertEqual(result["nodeRects"], 3)
        self.assertEqual(result["edgePaths"], 2)

    def test_double_delimiter_shapes_and_class_suffixes_are_cleaned(self) -> None:
        source = (
            "flowchart TD\n"
            "C((\"원\")):::hot --> SUB[['서브루틴']]\n"
            "SUB --> HEX{{\"육각\"}}\n"
            "HEX --> STD([\"경기장\"])\n"
            "STD --> CYL[(\"실린더\")]:::cold"
        )
        result = _run_bun_json(
            _harness(
                "const svg = renderMermaidVisualSvg(" + json.dumps(source, ensure_ascii=False) + ");\n"
                "const nodes = flat(serialize(svg), []);\n"
                "console.log(JSON.stringify({ texts: nodes.filter(n => n.tag === 'TEXT').map(n => n.text) }));"
            )
        )
        self.assertEqual(result["texts"], ["원", "서브루틴", "육각", "경기장", "실린더"])

    def test_cjk_labels_get_wide_node_boxes(self) -> None:
        result = _run_bun_json(
            _harness(
                "const svg = renderMermaidVisualSvg('flowchart TD\\nA[결제 승인 대기 필요] --> B[ok]');\n"
                "const nodes = flat(serialize(svg), []).filter(n => n.tag === 'RECT');\n"
                "console.log(JSON.stringify({ widths: nodes.map(n => Number(n.attrs.width)) }));"
            )
        )
        widths = result["widths"]
        self.assertEqual(len(widths), 2)
        self.assertGreater(widths[0], widths[1], "CJK label must produce a wider box than the ASCII label")


class ChatVisualCardNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        body = (
            "const chartJson = " + json.dumps(json.dumps(CHART_BAR, ensure_ascii=False), ensure_ascii=False) + ";\n"
            "const card = buildChatVisualCard('chart', chartJson);\n"
            "const tree = serialize(card);\n"
            "const codeBtn = findButton(tree, '코드');\n"
            "const copyBtn = findButton(tree, '복사');\n"
            "const zoomBtn = findButton(tree, '확대');\n"
            "const fallback = buildChatVisualCard('chart', 'not json');\n"
            "const fallbackTree = serialize(fallback);\n"
            "console.log(JSON.stringify({ tree, codeBtn, copyBtn, zoomBtn,"
            " aria: { code: codeBtn && codeBtn.attrs['aria-label'], copy: copyBtn && copyBtn.attrs['aria-label'], zoom: zoomBtn && zoomBtn.attrs['aria-label'] },"
            " fallback: { hasPre: findAll(fallbackTree, n => n.tag === 'PRE').length > 0, hasEmpty: textsOf(fallbackTree).some(x => x.indexOf('렌더링') >= 0) }"
            " }));"
        )
        cls.result = _run_bun_json(_harness(body))
        cls.tree = cls.result["tree"]

    def _flat(self) -> list[dict]:
        out: list[dict] = []
        def walk(node: dict) -> None:
            out.append(node)
            for child in node["children"]:
                walk(child)
        walk(self.tree)
        return out

    def test_card_shell_structure(self) -> None:
        nodes = self._flat()
        self.assertEqual(nodes[0]["tag"], "DIV")
        self.assertIn("chat-visual-card", nodes[0]["attrs"].get("class", ""))
        head = [n for n in nodes if n["tag"] == "DIV" and "chat-visual-head" in n["attrs"].get("class", "")]
        self.assertTrue(head)
        stage = [n for n in nodes if n["tag"] == "DIV" and "chat-visual-stage" in n["attrs"].get("class", "")]
        self.assertTrue(stage)
        svgs = [n for n in nodes if n["tag"] == "SVG"]
        self.assertEqual(len(svgs), 1)

    def test_badge_and_title(self) -> None:
        texts = [n["text"] for n in self._flat() if n["text"]]
        self.assertIn("차트", texts)
        self.assertIn("주간 처리량", texts)

    def test_action_buttons_have_aria_labels(self) -> None:
        aria = self.result["aria"]
        self.assertEqual(aria["code"], "코드 보기")
        self.assertEqual(aria["copy"], "복사")
        self.assertEqual(aria["zoom"], "확대")

    def test_malformed_chart_falls_back_to_code_block(self) -> None:
        self.assertTrue(self.result["fallback"]["hasPre"])
        self.assertTrue(self.result["fallback"]["hasEmpty"])

    def test_code_toggle_and_copy_and_lightbox_flow(self) -> None:
        body = (
            "const chartJson = " + json.dumps(json.dumps(CHART_BAR, ensure_ascii=False), ensure_ascii=False) + ";\n"
            "const card = buildChatVisualCard('chart', chartJson);\n"
            "const codeBtn = Array.from(card.querySelectorAll('button')).find(b => (b.textContent || '').trim() === '코드');\n"
            "const copyBtn = Array.from(card.querySelectorAll('button')).find(b => (b.textContent || '').trim() === '복사');\n"
            "const zoomBtn = Array.from(card.querySelectorAll('button')).find(b => (b.textContent || '').trim() === '확대');\n"
            "codeBtn.click();\n"
            "const codeShown = !card.querySelector('.kt-code-block').hidden && card.querySelector('.chat-visual-stage').hidden;\n"
            "codeBtn.click();\n"
            "const codeHiddenAgain = card.querySelector('.kt-code-block').hidden;\n"
            "copyBtn.click();\n"
            "zoomBtn.click();\n"
            "const lb = document.getElementById('chatVisualLightbox');\n"
            "const lbOpen = lb && !lb.hidden;\n"
            "const lbHasSvg = document.getElementById('chatVisualLightboxZoom').children.length === 1;"
            " const lbTitle = document.getElementById('chatVisualLightboxTitle').textContent;\n"
            "const closeBtn = document.getElementById('chatVisualLightboxClose');\n"
            "closeBtn.click();\n"
            "const lbClosed = lb.hidden;\n"
            "console.log(JSON.stringify({ codeShown, codeHiddenAgain, copied: copyLog, lbOpen, lbHasSvg, lbTitle, lbClosed }));"
        )
        result = _run_bun_json(_harness(body))
        self.assertTrue(result["codeShown"])
        self.assertTrue(result["codeHiddenAgain"])
        self.assertEqual(result["copied"], [json.dumps(CHART_BAR, ensure_ascii=False)])
        self.assertTrue(result["lbOpen"])
        self.assertTrue(result["lbHasSvg"])
        self.assertEqual(result["lbTitle"], "주간 처리량")
        self.assertTrue(result["lbClosed"])

    def test_lightbox_zoom_controls_rescale(self) -> None:
        body = (
            "const chartJson = " + json.dumps(json.dumps(CHART_BAR, ensure_ascii=False), ensure_ascii=False) + ";\n"
            "const card = buildChatVisualCard('chart', chartJson);\n"
            "const zoomBtn = Array.from(card.querySelectorAll('button')).find(b => (b.textContent || '').trim() === '확대');\n"
            "zoomBtn.click();\n"
            "document.getElementById('chatVisualLbZoomIn').click();\n"
            "document.getElementById('chatVisualLbZoomIn').click();\n"
            "const zoomedIn = document.getElementById('chatVisualLightboxZoom').getAttribute('style');\n"
            "document.getElementById('chatVisualLbZoomReset').click();\n"
            "const resetStyle = document.getElementById('chatVisualLightboxZoom').getAttribute('style');\n"
            "document.getElementById('chatVisualLightboxClose').click();\n"
            "console.log(JSON.stringify({ zoomedIn, resetStyle }));"
        )
        result = _run_bun_json(_harness(body))
        self.assertIn("scale(1.5625)", result["zoomedIn"])
        self.assertIn("scale(1)", result["resetStyle"])


class ChatVisualMessageNodeTests(unittest.TestCase):
    EXTRA = ("appendInlineRich", "renderRichTextNodes", "splitMdTableRow", "parseMdTableAlign", "renderMentionParagraph")

    @classmethod
    def _render(cls, message: str) -> dict:
        body = (
            "const node = renderMentionParagraph(" + json.dumps(message, ensure_ascii=False) + ");\n"
            "console.log(JSON.stringify({ tree: serialize(node) }));"
        )
        return _run_bun_json(_harness(body, cls.EXTRA))

    def test_prose_and_visuals_interleave(self) -> None:
        message = (
            "아래는 이번 주 처리량입니다.\n\n"
            "```chart\n" + json.dumps(CHART_BAR, ensure_ascii=False) + "\n```\n\n"
            "위 차트처럼 화요일이 가장 많았습니다."
        )
        tree = self._render(message)["tree"]
        nodes: list[dict] = []
        def walk(node: dict) -> None:
            nodes.append(node)
            for child in node["children"]:
                walk(child)
        walk(tree)
        classes = [n["attrs"].get("class", "") for n in nodes]
        order = [i for i, c in enumerate(classes) if "kt-text" in c or "chat-visual-card" in c]
        visual_idx = [i for i, c in enumerate(classes) if "chat-visual-card" in c]
        text_idx = [i for i, c in enumerate(classes) if "kt-text" in c]
        self.assertEqual(len(visual_idx), 1)
        self.assertTrue(text_idx)
        texts = [n["text"] for n in nodes if n["text"]]
        self.assertIn("아래는 이번 주 처리량입니다.", texts)
        self.assertIn("위 차트처럼 화요일이 가장 많았습니다.", texts)
        before = [i for i in text_idx if i < visual_idx[0]]
        after = [i for i in text_idx if i > visual_idx[0]]
        self.assertTrue(before and after, "prose must render before AND after the visual")
        self.assertEqual(nodes[visual_idx[0]]["tag"], "DIV")

    def test_mermaid_and_svg_fences_render_visual_cards(self) -> None:
        message = "```mermaid\n" + MERMAID_TD + "\n```\n```svg\n" + XSS_SVG + "\n```"
        tree = self._render(message)["tree"]
        nodes: list[dict] = []
        def walk(node: dict) -> None:
            nodes.append(node)
            for child in node["children"]:
                walk(child)
        walk(tree)
        classes = [n["attrs"].get("class", "") for n in nodes]
        self.assertEqual(sum(1 for c in classes if "chat-visual-card" in c), 2)
        svgs = [n for n in nodes if n["tag"] == "SVG"]
        self.assertEqual(len(svgs), 2)
        # The raw source stays available only inside the hidden <pre>/<code> toggle,
        # never as live DOM: no <script>, no on* handlers, no javascript: attributes.
        self.assertNotIn("SCRIPT", [n["tag"] for n in nodes])
        attrs_blob = json.dumps([n["attrs"] for n in nodes], ensure_ascii=False)
        self.assertNotIn("javascript:", attrs_blob)
        self.assertNotIn("onload", attrs_blob)
        stage_texts = sorted(n["text"] for n in nodes if n["tag"] == "TEXT")
        self.assertEqual(stage_texts, sorted(["hello", "시작", "결제 필요?", "결제 처리", "완료", "승인", "예", "아니오"]))

    def test_hubbot_card_fence_stays_untouched_code_block(self) -> None:
        message = "```hubbot-card\n{\"title\":\"x\"}\n```"
        tree = self._render(message)["tree"]
        nodes: list[dict] = []
        def walk(node: dict) -> None:
            nodes.append(node)
            for child in node["children"]:
                walk(child)
        walk(tree)
        classes = [n["attrs"].get("class", "") for n in nodes]
        self.assertFalse(any("chat-visual-card" in c for c in classes))
        self.assertTrue(any("kt-code-card" in c for c in classes), "hubbot-card fence must stay a plain code card")

    def test_message_has_visual_blocks_detector(self) -> None:
        result = _run_bun_json(
            _harness(
                "console.log(JSON.stringify({"
                " chart: messageHasVisualBlocks('```chart\\n{}\\n```'),"
                " hubbotChart: messageHasVisualBlocks('```hubbot-chart\\n{}\\n```'),"
                " mermaid: messageHasVisualBlocks('```mermaid\\nflowchart TD\\nA-->B\\n```'),"
                " diagram: messageHasVisualBlocks('```diagram\\nflowchart LR\\nA-->B\\n```'),"
                " svg: messageHasVisualBlocks('```svg\\n<svg/>\\n```'),"
                " rawSvg: messageHasVisualBlocks('<svg viewBox=\"0 0 1 1\"></svg>'),"
                " plain: messageHasVisualBlocks('안녕하세요'),"
                " card: messageHasVisualBlocks('```hubbot-card\\n{}\\n```')"
                " }));"
            )
        )
        self.assertTrue(result["chart"])
        self.assertTrue(result["hubbotChart"])
        self.assertTrue(result["mermaid"])
        self.assertTrue(result["diagram"])
        self.assertTrue(result["svg"])
        self.assertTrue(result["rawSvg"])
        self.assertFalse(result["plain"])
        self.assertFalse(result["card"])

    def test_tts_stripper_removes_visual_fences_only(self) -> None:
        result = _run_bun_json(
            _harness(
                "const msg = '지난주 결과입니다.\\n```chart\\n{\"type\":\"bar\",\"items\":[]}\\n```\\n```mermaid\\nflowchart TD\\nA-->B\\n```\\n정리해 드리겠습니다.';\n"
                "console.log(JSON.stringify({ clean: stripChatVisualFencesForSpeech(msg) }));"
            )
        )
        clean = result["clean"]
        self.assertNotIn("chart", clean)
        self.assertNotIn("mermaid", clean)
        self.assertNotIn("```", clean)
        self.assertIn("지난주 결과입니다.", clean)
        self.assertIn("정리해 드리겠습니다.", clean)

    def test_large_multigroup_svg_and_unescaped_ampersand_render(self) -> None:
        groups = "\n".join(
            f'  <g transform="translate(20, {40 + i * 28})">'
            f'<rect width="200" height="24" fill="#1e293b"/>'
            f'<text x="8" y="16" fill="#e2e8f0" font-size="11">구독 & 혜택 R&D 항목 {i}</text></g>'
            for i in range(36)
        )
        large_svg = (
            '<svg viewBox="0 0 680 1200" xmlns="http://www.w3.org/2000/svg">\n'
            '  <rect width="680" height="1200" fill="#0f172a"/>\n'
            f"{groups}\n"
            "</svg>"
        )
        self.assertGreater(len(large_svg), 3500)
        msg = "📋 [작업 완료 · SVG 보고]\r\n```svg\r\n" + large_svg + "\r\n```\r\n완료."
        tree = self._render(msg)["tree"]
        nodes: list[dict] = []

        def walk(node: dict) -> None:
            nodes.append(node)
            for child in node["children"]:
                walk(child)

        walk(tree)
        self.assertEqual(sum(1 for n in nodes if n["tag"] == "SVG"), 1)
        texts = [n["text"] for n in nodes if n["tag"] == "TEXT"]
        self.assertEqual(len(texts), 36)
        self.assertIn("구독 & 혜택 R&D 항목 0", texts)
        self.assertIn("구독 & 혜택 R&D 항목 35", texts)

        # CRLF visual fence detection and TTS stripping.
        crlf_check = _run_bun_json(
            _harness(
                f"const msg = {json.dumps(msg)};\n"
                "console.log(JSON.stringify({"
                " has: messageHasVisualBlocks(msg),"
                " stripped: stripChatVisualFencesForSpeech(msg)"
                " }));"
            )
        )
        self.assertTrue(crlf_check["has"])
        self.assertNotIn("<svg", crlf_check["stripped"])
        self.assertNotIn("```", crlf_check["stripped"])

    def test_inline_chart_json_wrapper_fences_render_live_9890_and_10771(self) -> None:
        cases = [
            (
                '```chart JSON({"type":"horizontal_bar","title":"브랜드커넥트 실적 (12-02~12-20)","unit":"건","items":[{"label":"누적 클릭","value":0,"max":10,"color":"#9ca3af","note":"제휴 링크 클릭 없음"}]})\n```',
                "브랜드커넥트 실적 (12-02~12-20)",
                ["누적 클릭"],
            ),
            (
                '```chart JSON({"type":"horizontal_bar","title":"오늘 처리한 일","unit":"건","items":[{"label":"확정·완료","value":6,"max":9,"color":"#0f766e"},{"label":"진행 중","value":3,"max":9,"color":"#b45309"}]})\n```',
                "오늘 처리한 일",
                ["확정·완료", "진행 중"],
            ),
        ]
        for raw, expected_title, expected_labels in cases:
            with self.subTest(title=expected_title):
                msg = f"요약입니다.\n{raw}\n마무리입니다."
                tree = self._render(msg)["tree"]
                nodes: list[dict] = []

                def walk(node: dict) -> None:
                    nodes.append(node)
                    for child in node["children"]:
                        walk(child)

                walk(tree)
                classes = [n["attrs"].get("class", "") for n in nodes]
                self.assertEqual(sum(1 for c in classes if "chat-visual-card" in c), 1)
                self.assertFalse(any("kt-code-card" in c for c in classes))
                self.assertEqual(sum(1 for n in nodes if n["tag"] == "SVG"), 1)
                all_texts = [n["text"] for n in nodes if n["text"]]
                self.assertIn("요약입니다.", all_texts)
                self.assertIn("마무리입니다.", all_texts)
                self.assertIn(expected_title, all_texts)
                svg_texts = [n["text"] for n in nodes if n["tag"] == "TEXT"]
                for label in expected_labels:
                    self.assertIn(label, svg_texts)

                check = _run_bun_json(
                    _harness(
                        f"const msg = {json.dumps(msg, ensure_ascii=False)};\n"
                        "console.log(JSON.stringify({"
                        " has: messageHasVisualBlocks(msg),"
                        " stripped: stripChatVisualFencesForSpeech(msg)"
                        " }));"
                    )
                )
                self.assertTrue(check["has"])
                self.assertNotIn("```", check["stripped"])
                self.assertNotIn("JSON(", check["stripped"])
                self.assertIn("요약입니다.", check["stripped"])
                self.assertIn("마무리입니다.", check["stripped"])

    def test_inline_chart_raw_json_hubbot_chart_and_multiline(self) -> None:
        cases = [
            '```chart {"type":"bar","title":"직접 JSON","items":[{"label":"A","value":4}]}\n```',
            '```hubbot-chart JSON({"type":"bar","title":"허브봇 차트","items":[{"label":"B","value":7}]})\n```',
            '```chart JSON({"type":"bar",\n"title":"멀티라인 인라인",\n"items":[{"label":"C","value":2}]})\n```',
        ]
        titles = ["직접 JSON", "허브봇 차트", "멀티라인 인라인"]
        for raw, expected_title in zip(cases, titles):
            with self.subTest(title=expected_title):
                tree = self._render(raw)["tree"]
                nodes: list[dict] = []

                def walk(node: dict) -> None:
                    nodes.append(node)
                    for child in node["children"]:
                        walk(child)

                walk(tree)
                self.assertEqual(sum(1 for n in nodes if "chat-visual-card" in n["attrs"].get("class", "")), 1)
                self.assertEqual(sum(1 for n in nodes if n["tag"] == "SVG"), 1)
                self.assertIn(expected_title, [n["text"] for n in nodes if n["text"]])

                check = _run_bun_json(
                    _harness(
                        f"const msg = {json.dumps(raw, ensure_ascii=False)};\n"
                        "console.log(JSON.stringify({"
                        " has: messageHasVisualBlocks(msg),"
                        " stripped: stripChatVisualFencesForSpeech(msg)"
                        " }));"
                    )
                )
                self.assertTrue(check["has"])
                self.assertNotIn("```", check["stripped"])

    def test_inline_chart_in_prose_without_closing_fence_stays_prose(self) -> None:
        bullet_prose = "- ```chart JSON({type:'bar'|..., title, unit, items:[...]}) 처럼 JSON( 래퍼 + 따옴표 없는 키로 적혀 있어..."
        col0_prose = "```chart JSON({type:'bar'|..., title, unit, items:[...]}) 처럼 JSON( 래퍼로 적혀 있어..."
        for prose in (bullet_prose, col0_prose):
            with self.subTest(prose=prose[:24]):
                tree = self._render(prose)["tree"]
                nodes: list[dict] = []

                def walk(node: dict) -> None:
                    nodes.append(node)
                    for child in node["children"]:
                        walk(child)

                walk(tree)
                classes = [n["attrs"].get("class", "") for n in nodes]
                self.assertFalse(any("chat-visual-card" in c for c in classes))
                self.assertFalse(any("kt-code-card" in c for c in classes))
                self.assertIn("JSON( 래퍼", "".join(n["text"] for n in nodes if n["text"]))

                check = _run_bun_json(
                    _harness(
                        f"const msg = {json.dumps(prose, ensure_ascii=False)};\n"
                        "console.log(JSON.stringify({"
                        " has: messageHasVisualBlocks(msg),"
                        " stripped: stripChatVisualFencesForSpeech(msg)"
                        " }));"
                    )
                )
                self.assertFalse(check["has"])
                self.assertEqual(check["stripped"], prose)

        # Unterminated column-0 inline mention followed by a real js code block
        # must keep the prose as prose AND preserve the js code block intact.
        mixed = f"{col0_prose}\n```js\nconsole.log(1);\n```"
        tree = self._render(mixed)["tree"]
        nodes = []

        def walk_mixed(node: dict) -> None:
            nodes.append(node)
            for child in node["children"]:
                walk_mixed(child)

        walk_mixed(tree)
        classes = [n["attrs"].get("class", "") for n in nodes]
        self.assertFalse(any("chat-visual-card" in c for c in classes))
        self.assertEqual(sum(1 for c in classes if "kt-code-card" in c), 1)
        self.assertIn("console.log(1);", "".join(n["text"] for n in nodes if n["text"]))
        self.assertIn("JSON( 래퍼", "".join(n["text"] for n in nodes if n["text"]))

        check_mixed = _run_bun_json(
            _harness(
                f"const msg = {json.dumps(mixed, ensure_ascii=False)};\n"
                "console.log(JSON.stringify({"
                " has: messageHasVisualBlocks(msg),"
                " stripped: stripChatVisualFencesForSpeech(msg)"
                " }));"
            )
        )
        self.assertFalse(check_mixed["has"])
        self.assertEqual(check_mixed["stripped"], mixed)

    def test_inline_chart_inside_outer_non_visual_fence_is_ignored(self) -> None:
        inner = '```chart JSON({"type":"bar","title":"예시","items":[{"label":"fake","value":1}]})\n```'
        cases = [
            f"```md\n{inner}\n```",
            f"```text\n{inner}\n```",
            f"````md\n{inner}\n````",
        ]
        for msg in cases:
            with self.subTest(prefix=msg.splitlines()[0]):
                tree = self._render(msg)["tree"]
                nodes: list[dict] = []

                def walk(node: dict) -> None:
                    nodes.append(node)
                    for child in node["children"]:
                        walk(child)

                walk(tree)
                classes = [n["attrs"].get("class", "") for n in nodes]
                self.assertFalse(any("chat-visual-card" in c for c in classes))
                self.assertTrue(any("kt-code-card" in c for c in classes))

                check = _run_bun_json(
                    _harness(
                        f"const msg = {json.dumps(msg, ensure_ascii=False)};\n"
                        "console.log(JSON.stringify({"
                        " has: messageHasVisualBlocks(msg),"
                        " stripped: stripChatVisualFencesForSpeech(msg)"
                        " }));"
                    )
                )
                self.assertFalse(check["has"])
                self.assertEqual(check["stripped"], msg)

        # A real chart after a 4-backtick outer markdown fence still renders.
        real = '```chart JSON({"type":"bar","title":"실제","items":[{"label":"ok","value":2}]})\n```'
        after = f"````md\n{inner}\n````\n{real}"
        tree = self._render(after)["tree"]
        nodes = []

        def walk_after(node: dict) -> None:
            nodes.append(node)
            for child in node["children"]:
                walk_after(child)

        walk_after(tree)
        self.assertEqual(sum(1 for n in nodes if "chat-visual-card" in n["attrs"].get("class", "")), 1)
        self.assertEqual(sum(1 for n in nodes if "kt-code-card" in n["attrs"].get("class", "")), 1)
        self.assertIn("실제", [n["text"] for n in nodes if n["text"]])
        self.assertNotIn("fake", [n["text"] for n in nodes if n["tag"] == "TEXT"])

    def test_col0_prose_with_trailing_text_before_bare_fence_stays_prose(self) -> None:
        prose_cases = [
            '```chart JSON({"type":"bar","items":[{"label":"a","value":1}]}) 설명\n다음 줄\n```\n코드\n```',
            '```chart JSON({"type":"bar","items":[{"label":"a","value":1}]}) 설명 (참고)\n```\n코드\n```',
        ]
        for msg in prose_cases:
            with self.subTest(first_line=msg.splitlines()[0][:40]):
                tree = self._render(msg)["tree"]
                nodes: list[dict] = []

                def walk(node: dict) -> None:
                    nodes.append(node)
                    for child in node["children"]:
                        walk(child)

                walk(tree)
                classes = [n["attrs"].get("class", "") for n in nodes]
                self.assertFalse(any("chat-visual-card" in c for c in classes))
                self.assertEqual(sum(1 for c in classes if "kt-code-card" in c), 1)
                joined_text = "".join(n["text"] for n in nodes if n["text"])
                self.assertIn("설명", joined_text)
                self.assertIn("코드", joined_text)

                check = _run_bun_json(
                    _harness(
                        f"const msg = {json.dumps(msg, ensure_ascii=False)};\n"
                        "console.log(JSON.stringify({"
                        " has: messageHasVisualBlocks(msg),"
                        " stripped: stripChatVisualFencesForSpeech(msg)"
                        " }));"
                    )
                )
                self.assertFalse(check["has"])
                self.assertEqual(check["stripped"], msg)

    def test_inline_chart_crlf_live_9890_and_10771(self) -> None:
        cases = [
            (
                '요약\r\n```chart JSON({"type":"horizontal_bar","title":"브랜드커넥트 실적 (12-02~12-20)","unit":"건","items":[{"label":"누적 클릭","value":0,"max":10,"color":"#9ca3af","note":"제휴 링크 클릭 없음"}]})\r\n```\r\n끝',
                "브랜드커넥트 실적 (12-02~12-20)",
            ),
            (
                '요약\r\n```chart JSON({"type":"horizontal_bar","title":"오늘 처리한 일","unit":"건","items":[{"label":"확정·완료","value":6,"max":9,"color":"#0f766e"},{"label":"진행 중","value":3,"max":9,"color":"#b45309"}]})\r\n```\r\n끝',
                "오늘 처리한 일",
            ),
        ]
        for msg, expected_title in cases:
            with self.subTest(title=expected_title):
                tree = self._render(msg)["tree"]
                nodes: list[dict] = []

                def walk(node: dict) -> None:
                    nodes.append(node)
                    for child in node["children"]:
                        walk(child)

                walk(tree)
                self.assertEqual(sum(1 for n in nodes if "chat-visual-card" in n["attrs"].get("class", "")), 1)
                self.assertEqual(sum(1 for n in nodes if n["tag"] == "SVG"), 1)
                self.assertIn(expected_title, [n["text"] for n in nodes if n["text"]])

                check = _run_bun_json(
                    _harness(
                        f"const msg = {json.dumps(msg, ensure_ascii=False)};\n"
                        "console.log(JSON.stringify({"
                        " has: messageHasVisualBlocks(msg),"
                        " stripped: stripChatVisualFencesForSpeech(msg)"
                        " }));"
                    )
                )
                self.assertTrue(check["has"])
                self.assertNotIn("```", check["stripped"])
                self.assertNotIn("JSON(", check["stripped"])
                self.assertIn("요약", check["stripped"])
                self.assertIn("끝", check["stripped"])


if __name__ == "__main__":
    unittest.main()
