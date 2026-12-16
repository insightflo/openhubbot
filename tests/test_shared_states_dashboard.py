from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard.html"


class SurfaceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, dict[str, str | None]]] = []
        self.ids: dict[str, dict[str, str | None]] = {}
        self.scripts: list[str] = []
        self._script: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids[str(values["id"])] = values
        if tag == "script":
            self._script = []
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append((tag, values))

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            self.scripts.append("".join(self._script))
            self._script = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._script.append(data)


class SharedStatesDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD.read_text(encoding="utf-8")
        cls.parser = SurfaceParser()
        cls.parser.feed(cls.html)

    def test_inline_scripts_parse_and_forbidden_constructs_are_absent(self) -> None:
        scripts = self.parser.scripts
        self.assertEqual(len(scripts), 2)
        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for inline script syntax checks")
        with tempfile.TemporaryDirectory() as tmp:
            for index, script in enumerate(scripts):
                path = Path(tmp) / f"inline-{index}.js"
                path.write_text(script, encoding="utf-8")
                result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
        forbidden = ["inner" + "HTML", "outer" + "HTML", "insertAdjacent" + "HTML", "document." + "write", "state." + "peers", "eval" + "(", "new " + "Function"]
        for value in forbidden:
            self.assertNotIn(value, self.html)

    def test_trigger_is_inside_workspace_tools_menu_and_drawer_starts_hidden(self) -> None:
        self.assertIn('id="openSharedStatesBtn"', self.html)
        self.assertIn('data-kub-ico="target"', self.html)
        self.assertLess(self.html.index('id="openCeoInboxBtn"'), self.html.index('id="openSharedStatesBtn"'))
        self.assertIn("mtmTitleWorkspace", self.html[: self.html.index('id="openSharedStatesBtn"')])
        attrs = self.parser.ids["sharedStatesDrawer"]
        self.assertIn("hidden", attrs)
        self.assertIn('id="sharedStatesDrawer" class="shared-states-drawer"', self.html)
        self.assertIn("shared-states-filters{display:flex;flex-wrap:wrap;gap:6px", self.html)
        self.assertIn("padding-bottom:calc(10px + env(safe-area-inset-bottom, 0px))", self.html)
        self.assertIn("overflow-wrap:anywhere", self.html[self.html.index(".shared-state-card h3"):self.html.index(".shared-state-card-meta")])

    def test_api_workflow_localization_and_safe_boot_contracts(self) -> None:
        required = [
            "api('/api/shared-states?active_only=1&limit=100')",
            "api('/api/shared-states', { method: 'POST', body: JSON.stringify(payload) })",
            "method:'PATCH', body:{status:'decided',needs_ceo_decision:false}",
            "method:'PATCH', body:{status:'done',needs_ceo_decision:false}",
            "method:'DELETE'",
            "encodeURIComponent(String(row.id))",
            "error && error.status === 404",
            "if (typeof renderSharedStates === 'function') renderSharedStates();",
            "setTxt('#openSharedStatesLabel', '공유 진척·결정', 'Shared State');",
            "setAria('openSharedStatesBtn', '공유 진척·결정 열기', 'Open Shared State');",
            "setTitle('openSharedStatesBtn', '공유 진척·결정 열기', 'Open Shared State');",
        ]
        for snippet in required:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, self.html)
        start = self.html.index("async function refreshSharedStates()")
        end = self.html.index("function scheduleSharedStatesRefresh", start)
        refresh = self.html[start:end]
        self.assertIn("error && error.status === 404", refresh)
        self.assertNotIn("status('globalError'", refresh)
        self.assertIn("function renderSharedStates()", self.html)
        self.assertIn("SHARED_STATE_FILTERS", self.html)
        self.assertIn("function updateSharedStatesBadge()", self.html)

    def test_vm_exercises_render_filter_create_patch_delete_and_missing_route(self) -> None:
        state_start = self.html.index("const sharedStatesState =")
        state_end = self.html.index("function applyStaticLang", state_start)
        start = self.html.index("function sharedStateStatusLabel", state_end)
        end = self.html.index("async function refreshCeoInbox", start)
        feature = self.html[state_start:state_end] + self.html[start:end].replace("initSharedStates();", "")
        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for shared-state VM behavior test")
        harness = r'''
const vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
class Node {
 constructor(tag='div') { this.tagName=tag; this.children=[]; this.attrs={}; this.events={}; this.hidden=false; this.value=''; this.checked=false; this.disabled=false; this.className=''; this.classList={add(){},remove(){}}; }
 set textContent(value) { this._text=String(value); this.children=[]; }
 get textContent() { return (this._text || '') + this.children.map(child => child.textContent).join(''); }
 append(...nodes) { this.children.push(...nodes); }
 setAttribute(key,value) { this.attrs[key]=String(value); }
 getAttribute(key) { return this.attrs[key] ?? null; }
 addEventListener(name,fn) { this.events[name]=fn; }
 focus() { this.didFocus=true; }
 reset() { for (const field of Object.values(fields)) { field.value=''; field.checked=false; } }
}
const ids = {};
for (const id of ['sharedStatesTitle','sharedStatesSub','sharedStatesFilters','sharedStatesList','sharedStatesBadge','openSharedStatesBtn','sharedStatesDrawer','sharedStatesClose','toggleSharedStateFormBtn','sharedStateForm','sharedStateFormError','sharedStatesStatus','mobileMenuBtn','moreToolsBtn','moreToolsMenu']) ids[id]=new Node();
const fields={topic:new Node('input'),status:new Node('select'),summary:new Node('textarea'),next_action:new Node('input'),needs_ceo_decision:new Node('input')};
fields.status.value='in_progress';
ids.sharedStateForm.elements={namedItem(name){return fields[name];}};
const calls=[];
let rows=[{id:7,status:'blocked',topic:'Blocker',summary:'Waiting',next_action:'Ask',needs_ceo_decision:true,bot_alias:'Bot A',created_at:'2025-01-01T00:00:00Z'}];
let missing=false;
const context={
 console, Date, URLSearchParams, Promise, setTimeout, clearTimeout, lang:'en',
 document:{getElementById(id){return ids[id] || null;},addEventListener(){}},
 window:{innerWidth:1280},
 $:id=>ids[id] || null,
 text:value=>value == null ? '' : String(value), num:value=>Number(value)||0,
 t:(ko,en)=>en, el:(tag,cls,content)=>{const n=new Node(tag);n.className=cls||'';if(content!=null)n.textContent=String(content);return n;},
 api:async (path,options={})=>{
  calls.push([path,options]);
  if(missing) {const error=new Error('missing');error.status=404;throw error;}
  if(path.startsWith('/api/shared-states?')) return {states:rows,count:rows.length};
  if(path==='/api/shared-states' && options.method==='POST') {rows.push({id:8,...JSON.parse(options.body),bot_id:'b',created_at:'2025-01-02T00:00:00Z'});return {};}
  const id=Number(path.split('/').pop());
  if(options.method==='PATCH') {rows=rows.map(row=>row.id===id?{...row,...JSON.parse(options.body)}:row);return {};}
  if(options.method==='DELETE') {rows=rows.filter(row=>row.id!==id);return {};}
  return {};
 },
 syncMoreToolsDot(){}, requestAnimationFrame(fn){fn();}
};
vm.runInNewContext(source + '\ninitSharedStates();', context);
(async()=>{
 await context.refreshSharedStates();
 if(!ids.sharedStatesList.textContent.includes('Blocker')) throw new Error('row did not render');
 ids.sharedStatesFilters.children[3].events.click();
 if(ids.sharedStatesList.children.length!==1 || !ids.sharedStatesList.textContent.includes('Blocker')) throw new Error('status filter failed');
 ids.sharedStatesFilters.children[4].events.click();
 if(ids.sharedStatesList.children.length!==1) throw new Error('CEO filter failed');
 ids.sharedStatesFilters.children[0].events.click();
 fields.topic.value='New topic';fields.status.value='in_progress';fields.summary.value='New summary';fields.next_action.value='Review';fields.needs_ceo_decision.checked=true;
 await ids.sharedStateForm.events.submit({preventDefault(){}});
 if(!calls.some(call=>call[0]==='/api/shared-states' && call[1].method==='POST')) throw new Error('create failed');
 await context.refreshSharedStates();
 const card=ids.sharedStatesList.children[0];
 await card.children[5].children[0].events.click();
 if(!calls.some(call=>call[0]==='/api/shared-states/7' && call[1].method==='PATCH')) throw new Error('patch failed');
 await context.refreshSharedStates();
 await ids.sharedStatesList.children[0].children[5].children[2].events.click();
 if(!calls.some(call=>call[0]==='/api/shared-states/7' && call[1].method==='DELETE')) throw new Error('delete failed');
 missing=true;
 await context.refreshSharedStates();
 if(ids.sharedStatesStatus.textContent) throw new Error('missing route was surfaced');
})().catch(error=>{console.error(error);process.exitCode=1;});
'''
        result = subprocess.run([node, "-e", harness], input=__import__("json").dumps(feature), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_connect_delta_tracks_shared_state_sequences_and_allows_unsequenced_events(self) -> None:
        seq_start = self.html.index("function deltaSeqFromEvent(event, payload)")
        seq_end = self.html.index("function mergeDeltaTaskIntoSnapshot", seq_start)
        connect_start = self.html.index("function connectDelta(epoch, baseSeq, baseEpoch)")
        connect_end = self.html.index("function connect(epoch)", connect_start)
        source = self.html[seq_start:seq_end] + self.html[connect_start:connect_end]
        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for connectDelta behavior test")
        harness = r'''
const vm = require('node:vm');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const listeners = {};
const stream = {addEventListener(name, fn) { listeners[name] = fn; }};
let refreshes = 0, resyncs = 0;
const context = {
 EventSource: function() { return stream; }, URLSearchParams, API_BASE:'', token:'',
 generation:1, source:null, deltaSync:{}, latest:null,
 text:value=>value == null ? '' : String(value),
 deltaStreamUrl:()=>'', scheduleSharedStatesRefresh(){refreshes++;},
 resyncDeltaStream(){resyncs++;}, scheduleCeoInboxRefresh(){},
};
vm.runInNewContext(source, context);
context.connectDelta(1, 4, 'epoch-a');
listeners.shared_states_updated({data:JSON.stringify({event_seq:5,stream_epoch:'epoch-a'}),lastEventId:'',type:'shared_states_updated'});
if (context.deltaSync.streamSeq !== 5 || context.deltaSync.lastAppliedSeq !== 5) throw new Error('sequenced event was not applied');
listeners.shared_states_updated({data:'{}',lastEventId:'',type:'shared_states_updated'});
if (refreshes !== 2 || resyncs !== 0) throw new Error('unsequenced event was not safely refreshed');
'''
        result = subprocess.run([node, "-e", harness], input=__import__("json").dumps(source), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dual_sse_handlers_are_outside_ordered_delta_handler(self) -> None:
        legacy_start = self.html.index("function connectLegacy(epoch)")
        legacy_end = self.html.index("function deltaStreamUrl", legacy_start)
        legacy = self.html[legacy_start:legacy_end]
        self.assertIn("stream.addEventListener('shared_states_updated'", legacy)
        self.assertIn("scheduleSharedStatesRefresh()", legacy)
        delta_start = self.html.index("function connectDelta(epoch, baseSeq, baseEpoch)")
        delta_end = self.html.index("function connect(epoch)", delta_start)
        delta = self.html[delta_start:delta_end]
        handler_end = delta.index(" };\n for (const name of")
        listener_at = delta.index("stream.addEventListener('shared_states_updated'")
        self.assertGreater(listener_at, handler_end)
        self.assertIn("stream.addEventListener('snapshot'", delta[handler_end:])
        self.assertIn("scheduleSharedStatesRefresh()", delta[handler_end:])
        self.assertIn("scheduleSharedStatesRefresh();", delta[:handler_end])

    def test_escape_focus_restoration_and_drawer_exclusion(self) -> None:
        start = self.html.index("function closeSharedStatesDrawer(")
        end = self.html.index("function initSharedStates()", start)
        drawer = self.html[start:end]
        self.assertIn("window.innerWidth) <= 760", drawer)
        self.assertIn("btn.offsetParent === null", drawer)
        self.assertIn("$('mobileMenuBtn')", drawer)
        self.assertIn("$('moreToolsBtn')", drawer)
        self.assertIn("if (typeof ceoInboxState !== 'undefined' && ceoInboxState.open) closeCeoInboxDrawer(false);", drawer)
        self.assertIn("if (typeof sharedStatesState !== 'undefined' && sharedStatesState.open) closeSharedStatesDrawer(false);", self.html)
        escape_start = self.html.index("document.addEventListener('keydown', event => {", self.html.index("function initSharedStates()"))
        escape_end = self.html.index(" });", escape_start) + 4
        escape_listener = self.html[escape_start:escape_end]
        for guard in ("event.defaultPrevented", "event.isComposing", "event.keyCode === 229", "document.querySelector('dialog[open]')", "!$('moreToolsMenu').hidden"):
            self.assertIn(guard, escape_listener)

    def test_required_form_fields_cards_and_actions_are_wired(self) -> None:
        for name in ("topic", "status", "summary", "next_action", "needs_ceo_decision"):
            self.assertRegex(self.html, rf'<(?:input|textarea|select)[^>]*name="{name}"')
        self.assertIn('id="sharedStateForm" class="shared-state-form" hidden', self.html)
        self.assertIn('id="toggleSharedStateFormBtn"', self.html)
        self.assertIn('id="sharedStateFormError"', self.html)
        for text in ("row.bot_alias || row.bot_id", "row.needs_ceo_decision", "row.topic", "row.summary", "row.next_action", "row.updated_at || row.created_at"):
            self.assertIn(text, self.html)
        self.assertIn("button.addEventListener('click', async ()", self.html)
        self.assertIn("form.addEventListener('submit', async event", self.html)
        self.assertIn("void refreshSharedStates();", self.html)


if __name__ == "__main__":
    unittest.main()
