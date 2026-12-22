# UI Gate (peers_bridge / OpenHubBot)

Every UI change (web dashboard or mobile) MUST satisfy all items below at **Gate 1 (Plan)** and **Gate 3 (Pre-Merge)**.

## 1. Visual System & Accent Consistency
- **Single brand accent**: `--teal` (`#2dd4bf` dark / `#0f766e` light) across ALL spaces (Board, List, Schedule, Messenger Send, Settings).
  - **Only approved exception**: `.chat-launch` (`💬 대화방` button) stays classic warm yellow (`#fee500` / `#191919`).
  - **Approved semantic exception**: the 10-color topic-classification palette (`--topic-bar-*` / `--topic-text-*` / `--topic-bg-*` for emerald, sky, violet, amber, rose, teal, indigo, orange, cyan, pink) may color a topic's inset bar, dot, chip, and swatch across Board, List, and Schedule. It classifies topics, never replaces the single brand accent for buttons/navigation, and must keep WCAG AA contrast (bar >= 3:1, text >= 4.5:1) in both themes.
  - **Forbidden**: legacy blue accent tokens (`#245fc2`, `#91b6ff`) or mixed accent colors across peer views.
- **Header symmetry**: Peer views (`보드` · `리스트` · `일정`) MUST share the exact same left-anchored navigation strip (`[← 토폴로지] + 제목 + [ 보드 | 리스트 | 일정 ]`), matching header height, pill radius, and spacing.
- **Interaction minimalism**:
  - Avoid 2-click native `<select>` dropdowns where a 1-click inline segmented pill or chip fits better.
  - No SSE/snapshot tick may destroy an actively focused control or drop user clicks (`renderSig` + interaction defer).
  - Preserve permanent hide contracts: `.kt-react-row{display:none!important}`, `#boardSavedViewsBar{display:none!important}`, `#schedViewAgendaBtn{display:none!important}`.
  - No thick `border-left` crescent stripes on rounded cards; no face-only horizontal bot rails.

## 2. Accessibility, Performance & Build Hygiene
- **WCAG AA contrast** `>= 4.5:1` in BOTH dark and light themes.
- **Security & hygiene**: zero `innerHTML`, zero `eval(`, zero `state.peers`, zero new em dashes (`—`), transitions `<= 150ms`.
- **Module size**: every authored file under `web/dashboard/` MUST stay `< 2,500` lines and end with a trailing newline.
- **Build parity**: rebuild `dashboard.html` via `bun scripts/build_dashboard.mjs` and verify BOTH `bun scripts/build_dashboard.mjs --check` AND `node scripts/build_dashboard.mjs --check`.

## 3. Visual Verification
- Run `ibelick/skills` (`ui-skills-root` → `baseline-ui` / `fixing-accessibility`) checks when introducing new layout patterns.
- For visible layout/theme changes, verify with real rendered screenshots (Ego Lite) or explicit DOM/style regression tests before shipping.
