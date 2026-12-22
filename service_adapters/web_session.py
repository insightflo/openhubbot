"""Persistent web-session adapter for SaaS bots (muse.ai, Pickle, etc.).

Supports two browser drivers:
1. `ego` (default when `ego-browser` / Ego Lite is installed): drives the user's own
   signed-in Ego Lite browser via `ego-browser nodejs`, reusing existing cookies/OAuth
   sessions and handing off cleanly (`task.handOff()`) if manual login/2FA is needed.
2. `playwright`: launches a dedicated persistent Chromium profile under
   `<state_dir>/browser-profile/` (outside the git repo so code updates never wipe it).

Neither driver ever attempts to bypass CAPTCHAs, anti-bot gates, 2FA, or OAuth screens.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .base import AdapterReply, IncomingTurn, NeedsLoginError, ProgressCallback, ServiceAdapter

PRESETS_DIR = Path(__file__).resolve().parent / "presets"

DEFAULT_USER_SELECTORS: tuple[str, ...] = (
    "[data-message-item='true'][data-message-role='user']",
    "[data-message-role='user']",
    "[data-message-author-role='user']",
)

CAPTCHA_MARKERS = (
    "challenges.cloudflare.com",
    "cf-turnstile",
    "g-recaptcha",
    "h-captcha",
    "verify you are human",
    "로봇이 아닙니다",
)

_REPLY_POLL_INTERVAL_SEC = 0.45
_SETTLE_STABLE_SEC = 1.0
_SETTLE_MAX_SEC = 4.0
_SETTLE_POLL_INTERVAL_SEC = 0.25

# Single shared DOM extraction JS used by BOTH the Playwright driver and the Ego Lite
# driver (issue #231). It returns the latest-turn candidate anchored on the user's own
# message node — NEVER a cumulative join of every message after the pre-submit snapshot.
#
# Evaluates to a function `(a) => {...}` taking:
#   userSelectors, assistantSelectors, beforeUserIds, beforeCount, beforeLast,
#   turnText, promptText, userMode
# and returning:
#   { mode: "anchor"|"fallback", anchor_id, candidate, user_selector,
#     assistant_selector, user_count, assistant_count, responses, user_ids }
_TURN_EXTRACT_JS = r"""(a) => {
  /* peers-turn-extract v1 — shared Playwright & Ego turn extraction (issue #231) */
  const args = (a && typeof a === "object") ? a : {};
  const userSelectors = Array.isArray(args.userSelectors) ? args.userSelectors.map(String) : [];
  const assistantSelectors = Array.isArray(args.assistantSelectors) ? args.assistantSelectors.map(String) : [];
  const beforeUserIds = new Set(
    (Array.isArray(args.beforeUserIds) ? args.beforeUserIds : [])
      .map((x) => (x === null || x === undefined ? "" : String(x)))
      .filter(Boolean)
  );
  const beforeCount = Number(args.beforeCount) || 0;
  const beforeLast = args.beforeLast === null || args.beforeLast === undefined ? "" : String(args.beforeLast);
  const promptText = args.promptText === null || args.promptText === undefined ? "" : String(args.promptText);
  const turnText = args.turnText === null || args.turnText === undefined ? "" : String(args.turnText);
  const turnToken = args.turnToken === null || args.turnToken === undefined ? "" : String(args.turnToken);
  const userModeLocked = !!args.userMode;

  const IGNORE_BTN = /^(?:예약된 작업 보기|업그레이드|upgrade|복사|copy|다시 시도|retry|공유|share|좋아요|싫어요|like|dislike|더 보기|more|닫기|close|취소|cancel|편집|edit|삭제|delete|작업 중지|stop)$/i;

  const extractChoices = (node) => {
    const seen = new Set();
    const out = [];
    for (const btn of node.querySelectorAll("button")) {
      try {
        if (btn.disabled) continue;
        const r = btn.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        const cs = getComputedStyle(btn);
        if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) <= 0.05) continue;
        const label = (btn.innerText || btn.textContent || "").replace(/\s+/g, " ").trim();
        if (!label || label.length > 100 || IGNORE_BTN.test(label) || seen.has(label)) continue;
        seen.add(label);
        out.push(label);
      } catch (err) {}
    }
    return out.length <= 8 ? out : [];
  };

  const cleanAssistantText = (node) => {
    const choices = extractChoices(node);
    const allBtns = Array.from(node.querySelectorAll("button"));
    const removeIdx = new Set();
    const choiceSet = new Set(choices);
    allBtns.forEach((btn, idx) => {
      const label = (btn.innerText || btn.textContent || "").replace(/\s+/g, " ").trim();
      if (choiceSet.has(label) || IGNORE_BTN.test(label)) removeIdx.add(idx);
    });
    let body = "";
    if (removeIdx.size) {
      const host = document.createElement("div");
      host.style.cssText = "position:fixed;left:-99999px;top:0;visibility:hidden;pointer-events:none;white-space:normal;";
      const clone = node.cloneNode(true);
      const cloneBtns = Array.from(clone.querySelectorAll("button"));
      for (const idx of removeIdx) if (cloneBtns[idx]) cloneBtns[idx].remove();
      clone.querySelectorAll("[data-message-accessibility-surrogate], .sr-only").forEach((el) => el.remove());
      host.appendChild(clone);
      document.body.appendChild(host);
      try {
        body = (clone.innerText || clone.textContent || "").replace(/^(?:어시스턴트 메시지|Assistant message):\s*/i, "").trim();
      } finally {
        host.remove();
      }
    } else {
      body = (node.innerText || "").replace(/^(?:어시스턴트 메시지|Assistant message):\s*/i, "").trim();
    }
    if (choices.length) {
      const block = "[선택지]\n" + choices.map((c) => "- " + c).join("\n");
      return body ? body + "\n\n" + block : block;
    }
    return body;
  };

  // Normalize markdown prompt text to match its rendered DOM text: [label](url) -> label,
  // strip leading list bullet/number markers per line, then drop remaining punctuation.
  const stripMarkdown = (s) => String(s === null || s === undefined ? "" : s)
    .replace(/\[([^\]]*)\]\(([^)]*)\)/g, "$1")
    .split(/\r?\n/)
    .map((line) => line.replace(/^\s*(?:[-*+]|\d+\.)\s+/, ""))
    .join(" ")
    .replace(/[*_`#>]+/g, " ");
  const normText = (s) => stripMarkdown(s).replace(/\s+/g, " ").trim();
  const normKey = (s) => normText(s).toLowerCase();

  // Clean a user message node: strip surrogate labels, sr-only text, buttons, the
  // "You:"-style prefix, markdown punctuation, then collapse whitespace.
  const userNodeText = (node) => {
    let text = "";
    try {
      const host = document.createElement("div");
      host.style.cssText = "position:fixed;left:-99999px;top:0;visibility:hidden;pointer-events:none;white-space:normal;";
      const clone = node.cloneNode(true);
      clone.querySelectorAll("[data-message-accessibility-surrogate], .sr-only, button").forEach((el) => el.remove());
      host.appendChild(clone);
      document.body.appendChild(host);
      try {
        text = String(clone.innerText || clone.textContent || "");
      } finally {
        host.remove();
      }
    } catch (err) {
      try {
        text = String(node.textContent || "");
      } catch (err2) {
        text = "";
      }
    }
    text = text.replace(/^(?:사용자 메시지|User message|You):\s*/i, "");
    return normText(text);
  };

  const PB_LINE_RE = /^\[\s*peers-bridge[^\]]*\]$/i;
  const turnLines = String(turnText).split(/\r?\n/).map(normText).filter(Boolean);
  const coreLines = turnLines.filter((l) => !PB_LINE_RE.test(l));
  const useLines = coreLines.length ? coreLines : turnLines;
  const coreFull = normKey(useLines.join(" "));
  const longestLine = normKey(useLines.slice().sort((x, y) => y.length - x.length)[0] || "");
  const shortExactOk = coreFull.length > 0 && coreFull.length <= 40;

  const userTextMatches = (uTxt) => {
    if (!uTxt) return false;
    const u = uTxt.toLowerCase();
    if (coreFull && u.indexOf(coreFull) !== -1) return true;
    if (longestLine && u.indexOf(longestLine) !== -1) return true;
    if (shortExactOk && u === coreFull) return true;
    return false;
  };

  // Stamp used to filter out pre-existing user nodes: data-message-id, or data-pb-seen.
  const nodeStamp = (el) => {
    try {
      const id = el.getAttribute("data-message-id");
      if (id) return String(id);
      const seen = el.getAttribute("data-pb-seen");
      if (seen) return String(seen);
    } catch (err) {}
    return null;
  };

  const firstMatching = (selectors) => {
    for (const sel of selectors) {
      try {
        const nodes = Array.from(document.querySelectorAll(sel));
        if (nodes.length) return { selector: sel, nodes: nodes };
      } catch (err) {}
    }
    return { selector: null, nodes: [] };
  };

  const userHit = firstMatching(userSelectors);
  const assistantHit = firstMatching(assistantSelectors);
  const userNodes = userHit.nodes;
  const assistantNodes = assistantHit.nodes;
  const responses = assistantNodes.map(cleanAssistantText).filter(Boolean);

  const result = {
    mode: "fallback",
    anchor_id: null,
    candidate: "",
    user_selector: userHit.selector,
    assistant_selector: assistantHit.selector,
    user_count: userNodes.length,
    assistant_count: assistantNodes.length,
    responses: responses,
    user_ids: userNodes.map(nodeStamp),
  };

  if (userNodes.length > 0) {
    // Primary path: user nodes matched — NEVER falls back to the non-user path.
    result.mode = "anchor";
    // Pre-existing nodes are rejected either by their data-message-id or by the
    // per-turn data-pb-seen stamp (id-less user nodes have no stable message id).
    const isPreexisting = (el) => {
      let mid = "";
      let seen = "";
      try {
        mid = String(el.getAttribute("data-message-id") || "");
        seen = String(el.getAttribute("data-pb-seen") || "");
      } catch (err) {}
      if (turnToken && seen && seen === turnToken) return true;
      if (mid && beforeUserIds.has(mid)) return true;
      if (seen && beforeUserIds.has(seen)) return true;
      return false;
    };
    const newNodes = userNodes.filter((el) => !isPreexisting(el));
    const matches = [];
    for (const el of newNodes) {
      const text = userNodeText(el);
      if (text && userTextMatches(text)) matches.push(el);
    }
    let anchor = null;
    if (matches.length) {
      const rightmost = matches[matches.length - 1];
      let hasSubsequentUser = false;
      for (const u of userNodes) {
        if (u === rightmost) continue;
        if (rightmost.compareDocumentPosition(u) & Node.DOCUMENT_POSITION_FOLLOWING) {
          hasSubsequentUser = true;
          break;
        }
      }
      if (!hasSubsequentUser) anchor = rightmost;
    }
    if (anchor) {
      result.anchor_id = nodeStamp(anchor);
      const subsequentUsers = userNodes.filter(
        (u) => u !== anchor && (anchor.compareDocumentPosition(u) & Node.DOCUMENT_POSITION_FOLLOWING)
      );
      const afterTexts = [];
      for (const n of assistantNodes) {
        if (!(anchor.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
        let beforeSubsequentUser = true;
        for (const u of subsequentUsers) {
          if (!(n.compareDocumentPosition(u) & Node.DOCUMENT_POSITION_FOLLOWING)) {
            beforeSubsequentUser = false;
            break;
          }
        }
        if (!beforeSubsequentUser) continue;
        const t = cleanAssistantText(n);
        if (t) afterTexts.push(t);
      }
      result.candidate = afterTexts.join("\n\n");
    }
    // No valid anchor yet -> candidate stays "" (NEVER dump history).
  } else if (userModeLocked) {
    // User nodes were detected earlier: stay locked on the anchor path.
    result.mode = "anchor";
  } else {
    // Fallback path (site has 0 matching user-selector nodes): exact safe condition.
    const currentCount = responses.length;
    const currentLast = currentCount ? responses[currentCount - 1] : "";
    const safe =
      (beforeCount === 0 && currentCount === 1) ||
      (beforeCount > 0 && currentCount > beforeCount) ||
      (beforeCount > 0 && currentCount === beforeCount && currentLast !== beforeLast && currentLast !== promptText);
    if (safe) result.candidate = currentLast;
  }
  return result;
}"""

# Stamps every currently matched user node with data-pb-seen=<turn_token> right before
# submit so id-less pre-existing user nodes can be excluded during anchor matching.
_STAMP_USER_NODES_JS = r"""(a) => {
  /* peers-stamp-user-nodes */
  const args = (a && typeof a === "object") ? a : {};
  const selectors = Array.isArray(args.userSelectors) ? args.userSelectors.map(String) : [];
  const token = args.turnToken === null || args.turnToken === undefined ? "" : String(args.turnToken);
  let nodes = [];
  for (const sel of selectors) {
    try {
      const found = Array.from(document.querySelectorAll(sel));
      if (found.length) { nodes = found; break; }
    } catch (err) {}
  }
  const ids = [];
  for (const el of nodes) {
    try {
      if (token) el.setAttribute("data-pb-seen", token);
      const id = el.getAttribute("data-message-id");
      if (id) ids.push(String(id));
    } catch (err) {}
  }
  return { stamped: nodes.length, user_ids: ids };
}"""


def _log_turn_timeout_diag(name: str, diag: dict[str, Any], timeout_sec: int, driver: str = "playwright") -> None:
    """Log matched selectors + node counts on reply timeout. NEVER logs message bodies."""
    info = diag if isinstance(diag, dict) else {}
    mode = str(info.get("mode") or "unknown")
    user_selector = info.get("user_selector") or "-"
    assistant_selector = info.get("assistant_selector") or "-"
    user_count = int(info.get("user_count") or 0)
    assistant_count = int(info.get("assistant_count") or 0)
    print(
        f"[web-session] {name} ({driver}) reply timeout after {timeout_sec}s: "
        f"mode={mode} user_selector={user_selector!r} assistant_selector={assistant_selector!r} "
        f"user_count={user_count} assistant_count={assistant_count}",
        flush=True,
    )


def _poll_turn_candidate(
    page: Any,
    *,
    user_selectors: Any = None,
    assistant_selectors: Any = None,
    before_user_ids: Any = None,
    before_responses: Any = None,
    turn_text: str = "",
    prompt_text: str = "",
    user_mode: bool = False,
    turn_token: str = "",
) -> dict[str, Any]:
    """One shared DOM poll for the latest turn reply (used by Playwright, Ego and service_bridge).

    Runs `_TURN_EXTRACT_JS` in the page and returns the structured extraction dict.
    Returns `{}` when `page.evaluate` raises so the caller retries on the next poll —
    it NEVER falls back to an inner_text locator history dump.
    """
    before_list = [str(x) for x in (before_responses or [])]
    args = {
        "userSelectors": [str(s) for s in (user_selectors or [])],
        "assistantSelectors": [str(s) for s in (assistant_selectors or [])],
        "beforeUserIds": [str(x) for x in (before_user_ids or []) if x],
        "beforeCount": len(before_list),
        "beforeLast": before_list[-1] if before_list else "",
        "turnText": str(turn_text or prompt_text or ""),
        "promptText": str(prompt_text or ""),
        "userMode": bool(user_mode),
        "turnToken": str(turn_token or ""),
    }
    try:
        result = page.evaluate(_TURN_EXTRACT_JS, args)
    except Exception:
        return {}
    return result if isinstance(result, dict) else {}


def load_web_preset(preset_name: str) -> dict[str, Any]:
    if not preset_name:
        return {}
    candidate = Path(preset_name).expanduser()
    if candidate.is_file():
        return json.loads(candidate.read_text(encoding="utf-8"))
    builtin = PRESETS_DIR / f"{preset_name}.json"
    if builtin.is_file():
        return json.loads(builtin.read_text(encoding="utf-8"))
    available = sorted(p.stem for p in PRESETS_DIR.glob("*.json"))
    raise FileNotFoundError(f"Unknown web preset '{preset_name}'. Available: {', '.join(available)}")


def detect_ego_browser_bin() -> str | None:
    override = os.environ.get("EGO_BROWSER_BIN", "").strip()
    if override and os.path.isfile(override):
        return override
    found = shutil.which("ego-browser")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "ego-browser"
    return str(fallback) if fallback.is_file() else None


def _atomic_write_json_0600(payload: dict[str, Any], output_path: Path) -> Path:
    """Write JSON atomically and enforce owner-only permissions on the final file."""
    target = Path(output_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
        os.chmod(target, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    return target


class SharedPlaywrightBrowserPool:
    """Process-shared headless Chromium browser with per-account isolated contexts."""

    LAUNCH_ARGS = ["--disable-gpu", "--disable-dev-shm-usage", "--no-first-run"]

    _shared: "SharedPlaywrightBrowserPool | None" = None
    _shared_lock = threading.Lock()

    def __init__(self, playwright_factory: Any | None = None) -> None:
        self._playwright_factory = playwright_factory or self._start_playwright
        self._pw: Any = playwright_factory() if playwright_factory is not None else None
        self._browser: Any = None
        self._contexts: dict[str, Any] = {}
        self._storage_state_paths: dict[str, Path] = {}
        self._lock = threading.RLock()
        self._closed = False

    @staticmethod
    def _start_playwright() -> Any:
        from playwright.sync_api import sync_playwright

        return sync_playwright().start()

    @classmethod
    def shared(cls, playwright_factory: Any | None = None) -> "SharedPlaywrightBrowserPool":
        with cls._shared_lock:
            if cls._shared is None or cls._shared._closed:
                cls._shared = cls(playwright_factory=playwright_factory)
            return cls._shared

    @staticmethod
    def _is_closed(obj: Any) -> bool:
        if obj is None:
            return True
        is_closed = getattr(obj, "is_closed", None)
        if callable(is_closed):
            try:
                return bool(is_closed())
            except Exception:
                return True
        return bool(getattr(obj, "closed", False))

    def _ensure_browser_locked(self) -> Any:
        if self._closed:
            raise RuntimeError("SharedPlaywrightBrowserPool is closed")
        if self._browser is None or self._is_closed(self._browser):
            if self._pw is None:
                self._pw = self._playwright_factory()
            self._browser = self._pw.chromium.launch(
                headless=True,
                args=list(self.LAUNCH_ARGS),
            )
        return self._browser

    def acquire_context(self, account_id: str, storage_state_path: str | Path | None = None) -> Any:
        """Return the isolated BrowserContext for an account, creating it on first use."""
        key = str(account_id or "default").strip() or "default"
        state_path = Path(storage_state_path).expanduser() if storage_state_path else None
        with self._lock:
            existing = self._contexts.get(key)
            existing_state_path = self._storage_state_paths.get(key)
            if existing is not None and not self._is_closed(existing) and existing_state_path == state_path:
                return existing
            if existing is not None:
                try:
                    self._save_context_state_locked(key)
                except Exception:
                    pass
                try:
                    existing.close()
                except Exception:
                    pass
                self._contexts.pop(key, None)
                self._storage_state_paths.pop(key, None)

            kwargs: dict[str, Any] = {}
            if state_path is not None and state_path.is_file():
                kwargs["storage_state"] = str(state_path)
            context = self._ensure_browser_locked().new_context(**kwargs)
            self._contexts[key] = context
            if state_path is not None:
                self._storage_state_paths[key] = state_path
            return context

    def _save_context_state_locked(self, account_id: str) -> Path | None:
        key = str(account_id or "default").strip() or "default"
        context = self._contexts.get(key)
        state_path = self._storage_state_paths.get(key)
        if context is None or state_path is None or self._is_closed(context):
            return None
        storage_state = getattr(context, "storage_state", None)
        if not callable(storage_state):
            return None
        return _atomic_write_json_0600(storage_state(), state_path)

    def save_context_state(self, account_id: str) -> Path | None:
        with self._lock:
            return self._save_context_state_locked(account_id)

    def release_context(self, account_id: str, *, save: bool = True) -> bool:
        key = str(account_id or "default").strip() or "default"
        with self._lock:
            context = self._contexts.get(key)
            if context is None:
                return False
            if save:
                self._save_context_state_locked(key)
            self._contexts.pop(key, None)
            self._storage_state_paths.pop(key, None)
            try:
                context.close()
            except Exception:
                pass
            return True

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for key in list(self._contexts):
                try:
                    self._save_context_state_locked(key)
                except Exception:
                    pass
                try:
                    self._contexts[key].close()
                except Exception:
                    pass
            self._contexts.clear()
            self._storage_state_paths.clear()
            try:
                if self._browser is not None:
                    self._browser.close()
            except Exception:
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._browser = None
            self._pw = None


class WebSessionAdapter(ServiceAdapter):
    """Bridges a web-login chatbot using Ego Lite (`ego-browser`) or persistent Playwright."""

    adapter_type = "web"

    def __init__(self, name: str, state_dir: Path, config: dict[str, Any] | None = None) -> None:
        raw_cfg = dict(config or {})
        preset_name = str(raw_cfg.get("preset") or os.environ.get("SERVICE_WEB_PRESET", "")).strip()
        merged: dict[str, Any] = load_web_preset(preset_name) if preset_name else {}
        merged.update({k: v for k, v in raw_cfg.items() if v is not None})
        super().__init__(name, state_dir, merged)

        self.preset_name = preset_name or str(self.config.get("preset") or "web")
        self.url = str(self.config.get("url") or os.environ.get("SERVICE_WEB_URL", "")).strip()
        req_driver = str(self.config.get("driver") or os.environ.get("SERVICE_WEB_DRIVER", "auto")).strip().lower()
        self.ego_bin = detect_ego_browser_bin()
        if req_driver in ("auto", "default"):
            self.driver = "ego" if self.ego_bin else "playwright"
        elif req_driver in ("ego", "playwright"):
            self.driver = req_driver
        else:
            raise ValueError(f"Unsupported web driver '{req_driver}' (use auto, default, ego, or playwright)")

        self.profile_dir = Path(
            str(self.config.get("profile_dir") or os.environ.get("SERVICE_WEB_PROFILE_DIR", "")).strip()
            or str(self.state_dir / "browser-profile")
        ).expanduser()
        self.session_meta_path = self.state_dir / "session.json"
        self.ego_space_path = self.state_dir / "ego-space.json"
        self.channel = str(self.config.get("browser_channel") or os.environ.get("SERVICE_WEB_CHANNEL", "chrome")).strip()
        self.headless = str(self.config.get("headless", os.environ.get("SERVICE_WEB_HEADLESS", "1"))).lower() not in (
            "0",
            "false",
            "no",
        )
        self.login_url_patterns = [str(p).lower() for p in (self.config.get("login_url_patterns") or [])]
        self.login_selectors = [str(s) for s in (self.config.get("login_selectors") or [])]
        self.composer_selectors = [str(s) for s in (self.config.get("composer_selectors") or ["textarea", "div[contenteditable='true']"])]
        self.send_button_selectors = [str(s) for s in (self.config.get("send_button_selectors") or [])]
        self.response_selectors = [str(s) for s in (self.config.get("response_selectors") or ["article"])]
        # Prioritized user-message selectors for turn anchoring (issue #231). First
        # matching selector wins — never comma-merged, never data-testid-based.
        self.user_selectors = [
            str(s)
            for s in (self.config.get("user_selectors") or DEFAULT_USER_SELECTORS)
        ]
        self.busy_selectors = [str(s) for s in (self.config.get("busy_selectors") or [])]
        self.file_input_selector = str(self.config.get("file_input_selector") or "").strip()
        self.submit_key = str(self.config.get("submit_key") or "Enter").strip()
        self.response_timeout_sec = float(self.config.get("response_timeout_seconds") or 120)
        self.stable_ms = int(self.config.get("stable_ms") or 2200)
        storage_state_value = str(
            self.config.get("storage_state_path") or os.environ.get("SERVICE_WEB_STORAGE_STATE", "")
        ).strip()
        self.storage_state_path = Path(storage_state_value).expanduser() if storage_state_value else None
        self.account_id = str(self.config.get("account_id") or os.environ.get("SERVICE_WEB_ACCOUNT", "")).strip()
        inbound_raw = self.config.get("inbound_only", os.environ.get("SERVICE_WEB_INBOUND_ONLY", ""))
        if isinstance(inbound_raw, str):
            self.inbound_only = inbound_raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            self.inbound_only = bool(inbound_raw)

        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._pool: SharedPlaywrightBrowserPool | None = None
        self._pool_context_key: str | None = None
        # Per-turn baseline state read by _wait_for_reply and by service_bridge's
        # interruptible wrapper. Kept out of the call signature so older 4-arg
        # monkey-patches of _wait_for_reply stay compatible.
        self._current_turn_ctx: dict[str, Any] | None = None

    def _login_reason(self, reason: str) -> str:
        if self.account_id and self.account_id not in reason:
            return f"{reason} [account_id: {self.account_id}]"
        return reason

    def _login_error(self, reason: str, login_hint: str = "") -> NeedsLoginError:
        return NeedsLoginError(self._login_reason(reason), login_hint)

    def _require_url(self) -> None:
        if not self.url:
            raise self._login_error("Missing web service URL (SERVICE_WEB_URL or preset url)")

    def _save_session_meta(self, status: str, detail: str = "") -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "service": self.name,
            "preset": self.preset_name,
            "driver": self.driver,
            "url": self.url,
            "profile_dir": str(self.profile_dir),
            "status": status,
            "detail": detail,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        tmp = self.session_meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.session_meta_path)

    # --- Ego Lite (`ego-browser`) driver ---

    def _load_ego_space_id(self) -> int | None:
        if not self.ego_space_path.is_file():
            return None
        try:
            data = json.loads(self.ego_space_path.read_text(encoding="utf-8"))
            sid = data.get("space_id")
            return int(sid) if sid is not None else None
        except Exception:
            return None

    def _save_ego_space_id(self, space_id: int) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.ego_space_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"space_id": space_id, "name": self.name, "url": self.url}, indent=2), encoding="utf-8")
        os.replace(tmp, self.ego_space_path)

    def _run_ego_script(self, script: str, timeout: float = 150.0) -> dict[str, Any]:
        ego_bin = self.ego_bin or detect_ego_browser_bin()
        if not ego_bin:
            raise RuntimeError("ego-browser CLI not found. Install Ego Lite or pass --driver playwright.")
        proc = subprocess.run(
            [ego_bin, "nodejs"],
            input=script,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        for line in reversed(combined.splitlines()):
            line = line.strip()
            if line.startswith("PEERS_EGO_JSON:"):
                return json.loads(line[len("PEERS_EGO_JSON:"):])
        if proc.returncode != 0:
            raise RuntimeError(f"ego-browser exited {proc.returncode}: {combined.strip()[-400:]}")
        raise RuntimeError(f"ego-browser returned no structured result: {combined.strip()[-300:]}")

    def _ego_check_auth(self) -> tuple[bool, str]:
        self._require_url()
        space_id = self._load_ego_space_id()
        cfg_json = json.dumps({
            "spaceId": space_id,
            "spaceName": f"peers-bridge: {self.name}",
            "url": self.url,
            "loginPatterns": self.login_url_patterns,
            "captchaMarkers": list(CAPTCHA_MARKERS),
            "composerSelectors": self.composer_selectors,
            "loginSelectors": self.login_selectors,
        })
        script = f"""
const CFG = {cfg_json};
const spaces = await listTaskSpaces();
const entry = CFG.spaceId === null ? spaces.find((s) => s.name === CFG.spaceName) : spaces.find((s) => s.id === CFG.spaceId);
const task = !entry
  ? await taskSpace(CFG.spaceName)
  : entry.ownership === "user"
    ? await claimTaskSpace(entry.id)
    : entry.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(entry.id)
      : await taskSpace(entry.id);
const existing = await task.pages();
const tabs = await task.tabs();
const page = existing[0] ?? (tabs[0] ? await task.adopt(tabs[0].page) : await task.newPage());
const cur = await page.url();
if (!cur || !cur.startsWith(CFG.url.replace(/\\/+$/, ""))) {{
  await page.goto(CFG.url);
  await page.waitForTimeout(1500);
}}
const state = await page.evaluate((c) => {{
  const u = (location.href || "").toLowerCase();
  const body = ((document.body && document.body.innerText) || "").slice(0, 2000).toLowerCase();
  for (const p of c.loginPatterns) if (p && u.includes(p)) return {{ ok: false, reason: "Login redirect (" + p + ")" }};
  for (const m of c.captchaMarkers) if (u.includes(m) || body.includes(m)) return {{ ok: false, reason: "Human verification required in Ego Lite" }};
  const vis = (sel) => {{
    try {{
      const el = document.querySelector(sel);
      if (!el) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    }} catch {{ return false; }}
  }};
  const hasComposer = c.composerSelectors.some(vis);
  if (hasComposer) return {{ ok: true, reason: "authenticated @ " + location.href }};
  return {{ ok: false, reason: "Chat composer not visible — sign in to " + c.url + " in Ego Lite" }};
}}, CFG);
await task.finish({{ keep: [page.label] }});
console.log("PEERS_EGO_JSON:" + JSON.stringify({{ spaceId: task.spaceId, ...state }}));
"""
        res = self._run_ego_script(script, timeout=45.0)
        if res.get("spaceId") is not None:
            self._save_ego_space_id(int(res["spaceId"]))
        ok = bool(res.get("ok"))
        reason = str(res.get("reason") or "")
        self._save_session_meta("ok" if ok else "needs_login", reason)
        return ok, reason

    def _ego_login_interactive(self) -> None:
        self._require_url()
        space_id = self._load_ego_space_id()
        cfg_json = json.dumps({
            "spaceId": space_id,
            "spaceName": f"peers-bridge: {self.name}",
            "url": self.url,
        })
        script = f"""
const CFG = {cfg_json};
const spaces = await listTaskSpaces();
const entry = CFG.spaceId === null ? spaces.find((s) => s.name === CFG.spaceName) : spaces.find((s) => s.id === CFG.spaceId);
const task = !entry
  ? await taskSpace(CFG.spaceName)
  : entry.ownership === "user"
    ? await claimTaskSpace(entry.id)
    : entry.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(entry.id)
      : await taskSpace(entry.id);
const existing = await task.pages();
const tabs = await task.tabs();
const page = existing[0] ?? (tabs[0] ? await task.adopt(tabs[0].page) : await task.newPage());
await page.goto(CFG.url);
await task.handOff();
console.log("PEERS_EGO_JSON:" + JSON.stringify({{ spaceId: task.spaceId, url: CFG.url, handedOff: true }}));
"""
        res = self._run_ego_script(script, timeout=45.0)
        if res.get("spaceId") is not None:
            self._save_ego_space_id(int(res["spaceId"]))
        self._save_session_meta("handoff", f"Handed off {self.url} to user in Ego Lite")
        print(f"[ego-login] Opened {self.url} in Ego Lite (space #{res.get('spaceId')}). Sign in directly in Ego Lite, then start service_bridge.py.")

    def _ego_handle_turn(
        self,
        turn: IncomingTurn,
        on_progress: ProgressCallback | None = None,
    ) -> AdapterReply:
        self._require_url()
        if on_progress:
            on_progress(f"Ego Lite ({self.name})에 전달 중…")
        space_id = self._load_ego_space_id()
        prompt_text = self._format_prompt(turn)
        cfg_json = json.dumps({
            "spaceId": space_id,
            "spaceName": f"peers-bridge: {self.name}",
            "url": self.url,
            "prompt": prompt_text,
            "turnText": turn.text,
            "inboundOnly": self.inbound_only,
            "userSelectors": self.user_selectors,
            "loginPatterns": self.login_url_patterns,
            "captchaMarkers": list(CAPTCHA_MARKERS),
            "composerSelectors": self.composer_selectors,
            "sendSelectors": self.send_button_selectors,
            "responseSelectors": self.response_selectors,
            "busySelectors": self.busy_selectors,
            "submitKey": self.submit_key,
            "timeoutMs": int(self.response_timeout_sec * 1000),
            "stableMs": self.stable_ms,
            "settleStableMs": int(_SETTLE_STABLE_SEC * 1000),
            "settleMaxMs": int(_SETTLE_MAX_SEC * 1000),
        })
        script = f"""
const CFG = {cfg_json};
const TURN_EXTRACT = {_TURN_EXTRACT_JS};
const STAMP_USER_NODES = {_STAMP_USER_NODES_JS};
const spaces = await listTaskSpaces();
const entry = CFG.spaceId === null ? spaces.find((s) => s.name === CFG.spaceName) : spaces.find((s) => s.id === CFG.spaceId);
const task = !entry
  ? await taskSpace(CFG.spaceName)
  : entry.ownership === "user"
    ? await claimTaskSpace(entry.id)
    : entry.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(entry.id)
      : await taskSpace(entry.id);
const existing = await task.pages();
const tabs = await task.tabs();
const page = existing[0] ?? (tabs[0] ? await task.adopt(tabs[0].page) : await task.newPage());
const cur = await page.url();
if (!cur || !cur.startsWith(CFG.url.replace(/\\/+$/, ""))) {{
  await page.goto(CFG.url);
  await page.waitForTimeout(1500);
}}
const checkGate = () => page.evaluate((c) => {{
  const u = (location.href || "").toLowerCase();
  const body = ((document.body && document.body.innerText) || "").slice(0, 2000).toLowerCase();
  for (const p of c.loginPatterns) if (p && u.includes(p)) return "Login redirect (" + p + ")";
  for (const m of c.captchaMarkers) if (u.includes(m) || body.includes(m)) return "Human verification required in Ego Lite";
  const vis = (sel) => {{
    try {{
      const el = document.querySelector(sel);
      if (!el) return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    }} catch {{ return false; }}
  }};
  for (const s of c.composerSelectors) if (vis(s)) return null;
  return "Chat composer not visible — sign in to " + c.url + " in Ego Lite";
}}, CFG);
const isBusy = () => page.evaluate((sels) => {{
  const trulyActive = (el) => {{
    if (!el || el.disabled) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    let cur = el;
    for (let depth = 0; cur && depth < 6; depth++, cur = cur.parentElement) {{
      if (cur.getAttribute && cur.getAttribute("aria-hidden") === "true") return false;
      const cs = getComputedStyle(cur);
      if (cs.display === "none" || cs.visibility === "hidden") return false;
      if (parseFloat(cs.opacity) <= 0.05) return false;
      if (depth === 0 && cs.pointerEvents === "none") return false;
    }}
    return true;
  }};
  for (const s of sels) {{
    try {{
      for (const el of document.querySelectorAll(s)) {{
        if (trulyActive(el)) return true;
      }}
    }} catch {{}}
  }}
  return false;
}}, CFG.busySelectors);

const gate = await checkGate();
if (gate) {{
  await task.handOff();
  console.log("PEERS_EGO_JSON:" + JSON.stringify({{ spaceId: task.spaceId, needsLogin: true, reason: gate }}));
}} else {{
  // Pre-submit hydration settle (issue #231): poll total message count until stable
  // (~1s, hard cap CFG.settleMaxMs) so late-rendering history is captured as "before".
  let snap = {{ user_count: 0, assistant_count: 0, responses: [], user_ids: [] }};
  if (!CFG.inboundOnly) {{
    const settleStart = Date.now();
    let stableTotal = -1;
    let stableSince = Date.now();
    while (Date.now() - settleStart < CFG.settleMaxMs) {{
      snap = await page.evaluate(TURN_EXTRACT, {{
        userSelectors: CFG.userSelectors,
        assistantSelectors: CFG.responseSelectors,
        beforeUserIds: [],
        beforeCount: 0,
        beforeLast: "",
        turnText: "",
        promptText: "",
        userMode: false,
      }});
      const total = (snap.user_count || 0) + (snap.assistant_count || 0);
      if (total !== stableTotal) {{ stableTotal = total; stableSince = Date.now(); }}
      if (Date.now() - stableSince >= CFG.settleStableMs) break;
      await page.waitForTimeout(250);
    }}
  }}
  const beforeResponses = Array.isArray(snap.responses) ? snap.responses : [];
  const beforeUserIds = Array.isArray(snap.user_ids) ? snap.user_ids.filter(Boolean) : [];
  const turnToken = "pb-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
  // Stamp pre-existing user nodes (including id-less ones) before submit so the
  // anchor matcher can exclude them via data-pb-seen=<turnToken>.
  const stampRes = await page.evaluate(STAMP_USER_NODES, {{
    userSelectors: CFG.userSelectors,
    turnToken: turnToken,
  }});
  if (stampRes && Array.isArray(stampRes.user_ids)) {{
    for (const id of stampRes.user_ids) {{
      const sid = (id === null || id === undefined) ? "" : String(id);
      if (sid && beforeUserIds.indexOf(sid) === -1) beforeUserIds.push(sid);
    }}
  }}
  const pollArgs = {{
    userSelectors: CFG.userSelectors,
    assistantSelectors: CFG.responseSelectors,
    beforeUserIds: beforeUserIds,
    beforeCount: beforeResponses.length,
    beforeLast: beforeResponses.length ? beforeResponses[beforeResponses.length - 1] : "",
    turnText: CFG.turnText,
    promptText: CFG.prompt,
    userMode: (snap.user_count || 0) > 0,
    turnToken: turnToken,
  }};
  const composerSel = await page.evaluate((sels) => {{
    for (const s of sels) {{
      try {{
        const el = document.querySelector(s);
        if (!el) continue;
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) return s;
      }} catch {{}}
    }}
    return null;
  }}, CFG.composerSelectors);
  if (!composerSel) {{
    await task.handOff();
    console.log("PEERS_EGO_JSON:" + JSON.stringify({{ spaceId: task.spaceId, needsLogin: true, reason: "Composer disappeared" }}));
  }} else {{
    await page.click(composerSel, {{ label: "Focus service chat input" }});
    try {{
      await page.fill(composerSel, CFG.prompt);
    }} catch {{
      await page.keyboard.insertText(CFG.prompt);
    }}
    await page.press(composerSel, CFG.submitKey);
    const start = Date.now();
    let lastCandidate = "";
    let lastAnchorId = null;
    let lastChange = Date.now();
    let lastDiag = {{}};
    while (Date.now() - start < CFG.timeoutMs) {{
      await page.waitForTimeout(500);
      let curSnap = {{}};
      try {{ curSnap = await page.evaluate(TURN_EXTRACT, pollArgs); }} catch (err) {{ curSnap = {{}}; }}
      const anchorId = (curSnap && curSnap.anchor_id) || null;
      const cand = String((curSnap && curSnap.candidate) || "").trim();
      if (curSnap) {{
        lastDiag = curSnap;
        if ((curSnap.user_count || 0) > 0) pollArgs.userMode = true;
      }}
      if (anchorId !== lastAnchorId || !cand) {{
        lastCandidate = "";
        lastChange = Date.now();
        lastAnchorId = anchorId;
      }}
      if (cand && cand !== lastCandidate) {{
        lastCandidate = cand;
        lastChange = Date.now();
      }} else if (lastCandidate) {{
        const idleMs = Date.now() - lastChange;
        if ((!(await isBusy()) && idleMs >= CFG.stableMs) || idleMs >= Math.max(CFG.stableMs * 3, 7000)) break;
      }}
    }}
    await task.finish({{ keep: [page.label] }});
    const diag = lastDiag
      ? {{
          mode: lastDiag.mode || null,
          user_selector: lastDiag.user_selector || null,
          assistant_selector: lastDiag.assistant_selector || null,
          user_count: lastDiag.user_count || 0,
          assistant_count: lastDiag.assistant_count || 0,
        }}
      : null;
    console.log("PEERS_EGO_JSON:" + JSON.stringify({{ spaceId: task.spaceId, ok: !!lastCandidate, reply: lastCandidate, diag: diag }}));
  }}
}}
"""
        res = self._run_ego_script(script, timeout=self.response_timeout_sec + 30.0)
        if res.get("spaceId") is not None:
            self._save_ego_space_id(int(res["spaceId"]))
        if res.get("needsLogin"):
            reason = str(res.get("reason") or "Sign in required in Ego Lite")
            self._save_session_meta("needs_login", reason)
            raise self._login_error(reason, f"Ego Lite 창에서 {self.url} 로그인을 완료해 주세요.")
        reply = str(res.get("reply") or "").strip()
        if not reply:
            diag = res.get("diag") if isinstance(res.get("diag"), dict) else {}
            _log_turn_timeout_diag(self.name, diag, int(self.response_timeout_sec), driver="ego")
            raise TimeoutError(f"{self.name} (Ego Lite) did not produce a reply within {int(self.response_timeout_sec)}s")
        self._save_session_meta("ok", "replied via Ego Lite")
        return AdapterReply(text=reply)

    # --- Playwright persistent profile driver ---

    def _pool_account_key(self) -> str:
        return self.account_id or "default"

    def _ensure_browser(self, *, headless: bool | None = None) -> Any:
        self._require_url()
        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                pass
            self.close()

        use_headless = self.headless if headless is None else headless
        if self.storage_state_path is not None:
            pool = SharedPlaywrightBrowserPool.shared()
            key = self._pool_account_key()
            self._pool = pool
            self._pool_context_key = key
            self._context = pool.acquire_context(key, storage_state_path=self.storage_state_path)
            pages = list(getattr(self._context, "pages", []) or [])
            self._page = pages[0] if pages else self._context.new_page()
            return self._page

        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright driver requires `pip install playwright` (or use `--driver ego` with Ego Lite)."
            ) from exc

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        launch_kwargs: dict[str, Any] = {
            "user_data_dir": str(self.profile_dir),
            "headless": use_headless,
            "viewport": {"width": 1280, "height": 860},
        }
        if self.channel:
            launch_kwargs["channel"] = self.channel
        try:
            self._context = self._pw.chromium.launch_persistent_context(**launch_kwargs)
        except Exception:
            launch_kwargs.pop("channel", None)
            self._context = self._pw.chromium.launch_persistent_context(**launch_kwargs)
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        return self._page

    def _first_visible(self, page: Any, selectors: list[str]) -> Any | None:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    return loc
            except Exception:
                continue
        return None

    def _detect_auth_or_gate_block(self, page: Any) -> str | None:
        cur_url = str(getattr(page, "url", "") or "").lower()
        for pat in self.login_url_patterns:
            if pat and pat in cur_url:
                return f"Login redirect detected ({pat})"
        try:
            body_snippet = str(page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 2000)") or "").lower()
        except Exception:
            body_snippet = ""
        for marker in CAPTCHA_MARKERS:
            if marker in cur_url or marker in body_snippet:
                return "Human verification / anti-bot challenge detected — complete it directly in the browser via --login"
        if self._first_visible(page, self.composer_selectors) is not None:
            return None
        if self._first_visible(page, self.login_selectors) is not None:
            return "Login screen visible — session expired or not signed in"
        return "Chat composer not found — session may need re-login or selector update"

    def _extract_responses(self, page: Any) -> list[str]:
        js = r"""(sels) => {
  const IGNORE_BTN = /^(?:예약된 작업 보기|업그레이드|upgrade|복사|copy|다시 시도|retry|공유|share|좋아요|싫어요|like|dislike|더 보기|more|닫기|close|취소|cancel|편집|edit|삭제|delete|작업 중지|stop)$/i;
  const extractChoices = (node) => {
    const seen = new Set();
    const out = [];
    for (const btn of node.querySelectorAll("button")) {
      try {
        if (btn.disabled) continue;
        const r = btn.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        const cs = getComputedStyle(btn);
        if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) <= 0.05) continue;
        const label = (btn.innerText || btn.textContent || "").replace(/\s+/g, " ").trim();
        if (!label || label.length > 100 || IGNORE_BTN.test(label) || seen.has(label)) continue;
        seen.add(label);
        out.push(label);
      } catch {}
    }
    return out.length <= 8 ? out : [];
  };
  const cleanText = (node) => {
    const choices = extractChoices(node);
    const allBtns = [...node.querySelectorAll("button")];
    const removeIdx = new Set();
    const choiceSet = new Set(choices);
    allBtns.forEach((btn, idx) => {
      const label = (btn.innerText || btn.textContent || "").replace(/\s+/g, " ").trim();
      if (choiceSet.has(label) || IGNORE_BTN.test(label)) removeIdx.add(idx);
    });
    let body = "";
    if (removeIdx.size) {
      const host = document.createElement("div");
      host.style.cssText = "position:fixed;left:-99999px;top:0;visibility:hidden;pointer-events:none;white-space:normal;";
      const clone = node.cloneNode(true);
      const cloneBtns = [...clone.querySelectorAll("button")];
      for (const idx of removeIdx) if (cloneBtns[idx]) cloneBtns[idx].remove();
      clone.querySelectorAll("[data-message-accessibility-surrogate], .sr-only").forEach((s) => s.remove());
      host.appendChild(clone);
      document.body.appendChild(host);
      try {
        body = (clone.innerText || clone.textContent || "").replace(/^(?:어시스턴트 메시지|Assistant message):\s*/i, "").trim();
      } finally {
        host.remove();
      }
    } else {
      body = (node.innerText || "").replace(/^(?:어시스턴트 메시지|Assistant message):\s*/i, "").trim();
    }
    if (choices.length) {
      const block = "[선택지]\n" + choices.map((c) => "- " + c).join("\n");
      return body ? body + "\n\n" + block : block;
    }
    return body;
  };
  for (const s of sels) {
    try {
      const nodes = [...document.querySelectorAll(s)].map(cleanText).filter(Boolean);
      if (nodes.length) return nodes;
    } catch {}
  }
  return [];
}"""
        try:
            res = page.evaluate(js, self.response_selectors)
            if isinstance(res, list):
                return [str(x) for x in res if str(x).strip()]
        except Exception:
            pass
        for sel in self.response_selectors:
            try:
                loc = page.locator(sel)
                cnt = loc.count()
                if cnt <= 0:
                    continue
                texts: list[str] = []
                for idx in range(cnt):
                    t = str(loc.nth(idx).inner_text() or "").strip()
                    if t:
                        texts.append(t)
                if texts:
                    return texts
            except Exception:
                continue
        return []

    def _is_busy(self, page: Any) -> bool:
        js = r"""(sels) => {
  const trulyActive = (el) => {
    if (!el || el.disabled) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    let cur = el;
    for (let depth = 0; cur && depth < 6; depth++, cur = cur.parentElement) {
      if (cur.getAttribute && cur.getAttribute("aria-hidden") === "true") return false;
      const cs = getComputedStyle(cur);
      if (cs.display === "none" || cs.visibility === "hidden") return false;
      if (parseFloat(cs.opacity) <= 0.05) return false;
      if (depth === 0 && cs.pointerEvents === "none") return false;
    }
    return true;
  };
  for (const s of sels) {
    try {
      for (const el of document.querySelectorAll(s)) {
        if (trulyActive(el)) return true;
      }
    } catch {}
  }
  return false;
}"""
        try:
            res = page.evaluate(js, self.busy_selectors)
            if isinstance(res, bool):
                return res
        except Exception:
            pass
        return self._first_visible(page, self.busy_selectors) is not None

    def _wait_composer_ready(self, page: Any, timeout_sec: float = 6.0) -> str | None:
        deadline = time.monotonic() + timeout_sec
        block: str | None = None
        while time.monotonic() < deadline:
            block = self._detect_auth_or_gate_block(page)
            if block is None:
                return None
            if "Login redirect" in block or "Human verification" in block or "Login screen" in block:
                return block
            time.sleep(0.5)
        return block

    def check_auth(self) -> tuple[bool, str]:
        if self.driver == "ego":
            return self._ego_check_auth()
        self._require_url()
        if self.storage_state_path is not None:
            if not self.storage_state_path.is_file():
                return False, f"No saved storage state — run `python3 service_bridge.py --adapter web --preset {self.preset_name} --name {self.name} --login`"
        elif not self.profile_dir.exists() or not any(self.profile_dir.iterdir()):
            return False, f"No saved browser profile — run `python3 service_bridge.py --adapter web --preset {self.preset_name} --name {self.name} --login`"
        page = self._ensure_browser(headless=self.headless)
        if not str(page.url or "").startswith(self.url.rstrip("/")):
            page.goto(self.url, wait_until="domcontentloaded", timeout=30_000)
        block = self._wait_composer_ready(page, timeout_sec=6.0)
        if block:
            self._save_session_meta("needs_login", block)
            return False, block
        self._save_session_meta("ok", "authenticated")
        return True, f"authenticated @ {self.url}"

    def login_interactive(self) -> None:
        if self.driver == "ego":
            self._ego_login_interactive()
            return
        self._require_url()
        self.close()
        page = self._ensure_browser(headless=False)
        page.goto(self.url, wait_until="domcontentloaded", timeout=60_000)
        print(f"[login] Opened {self.url} with persistent profile: {self.profile_dir}")
        print("[login] Sign in manually (Google / Kakao / ID+PW / 2FA). Waiting until chat composer is ready...")
        deadline = time.monotonic() + 300.0
        while time.monotonic() < deadline:
            if page.is_closed():
                raise self._login_error("Browser window closed before login completed")
            if (
                self._detect_auth_or_gate_block(page) is None
                and self._first_visible(page, self.login_selectors) is None
            ):
                self._persist_storage_state()
                self._save_session_meta("ok", "human login completed")
                print(f"[login] Session saved cleanly to {self.profile_dir}")
                time.sleep(1.5)
                self.close()
                return
            time.sleep(1.5)
        self.close()
        raise self._login_error("Login timed out after 5 minutes")

    def _format_prompt(self, turn: IncomingTurn) -> str:
        lines: list[str] = []
        if turn.reply_to_text:
            who = turn.reply_to_from_alias or "previous"
            lines.append(f"> [{who}] {turn.reply_to_text.strip()}")
        if turn.text.strip():
            lines.append(turn.text.strip())
        return "\n".join(lines).strip() or "(attachment)"

    def _settle_before_state(self, page: Any) -> tuple[list[str], list[str], bool]:
        """Wait for late-hydrating chat history to settle, then capture pre-submit turn state.

        Polls the total message count (assistant + user) until it has been stable for
        ~1.0s (hard cap 4.0s), then returns (before_responses, before_user_ids,
        had_user_nodes) captured from the settled DOM so the reply wait can anchor on
        the NEW user message instead of mis-detecting hydrated history as new replies.
        """
        deadline = time.monotonic() + _SETTLE_MAX_SEC
        last_total = -1
        last_change = time.monotonic()
        snapshot: dict[str, Any] = {}
        while True:
            snapshot = _poll_turn_candidate(
                page,
                user_selectors=self.user_selectors,
                assistant_selectors=self.response_selectors,
                before_user_ids=[],
                before_responses=[],
            )
            total = int(snapshot.get("user_count") or 0) + int(snapshot.get("assistant_count") or 0)
            now = time.monotonic()
            if total != last_total:
                last_total = total
                last_change = now
            if now - last_change >= _SETTLE_STABLE_SEC or now >= deadline:
                break
            time.sleep(_SETTLE_POLL_INTERVAL_SEC)
        before_responses = [str(x) for x in (snapshot.get("responses") or []) if str(x).strip()]
        before_user_ids = [str(x) for x in (snapshot.get("user_ids") or []) if x and str(x).strip()]
        had_user_nodes = int(snapshot.get("user_count") or 0) > 0
        return before_responses, before_user_ids, had_user_nodes

    def _stamp_user_nodes(self, page: Any, turn_token: str) -> list[str]:
        """Stamp matched user nodes with data-pb-seen=<turn_token> before submit.

        Returns the stamped nodes' data-message-id values (if any) so the caller can
        merge them into the pre-submit baseline. Never raises on evaluate failures.
        """
        if not turn_token:
            return []
        try:
            result = page.evaluate(
                _STAMP_USER_NODES_JS,
                {"userSelectors": list(self.user_selectors), "turnToken": turn_token},
            )
        except Exception:
            return []
        if not isinstance(result, dict):
            return []
        return [str(x) for x in (result.get("user_ids") or []) if x]

    def _wait_for_reply(
        self,
        page: Any,
        before_responses: list[str],
        prompt_text: str,
        on_progress: ProgressCallback | None = None,
        *,
        before_user_ids: list[str] | None = None,
        had_user_nodes: bool | None = None,
        turn_text: str | None = None,
        turn_token: str | None = None,
    ) -> str:
        # Baseline state lives on the adapter so handle_turn can keep calling this with
        # the original 4 arguments (older service_bridge monkey-patches lack kwargs).
        ctx = self._current_turn_ctx if isinstance(getattr(self, "_current_turn_ctx", None), dict) else {}
        if before_user_ids is None:
            before_user_ids = ctx.get("before_user_ids") or []
        if had_user_nodes is None:
            had_user_nodes = bool(ctx.get("had_user_nodes"))
        if turn_text is None:
            turn_text = str(ctx.get("turn_text") or "")
        if turn_token is None:
            turn_token = str(ctx.get("turn_token") or "")
        deadline = time.monotonic() + self.response_timeout_sec
        stable_sec = self.stable_ms / 1000.0
        last_candidate = ""
        last_anchor_id: str | None = None
        user_mode = bool(had_user_nodes)
        last_change = time.monotonic()
        last_diag: dict[str, Any] = {}

        while time.monotonic() < deadline:
            block = self._detect_auth_or_gate_block(page)
            if block and ("Login redirect" in block or "Human verification" in block or "Login screen" in block):
                self._save_session_meta("needs_login", block)
                raise self._login_error(block, f"Run --login for {self.name}")

            result = _poll_turn_candidate(
                page,
                user_selectors=self.user_selectors,
                assistant_selectors=self.response_selectors,
                before_user_ids=before_user_ids or [],
                before_responses=before_responses,
                turn_text=turn_text,
                prompt_text=prompt_text,
                user_mode=user_mode,
                turn_token=turn_token,
            )
            if result:
                user_mode = user_mode or int(result.get("user_count") or 0) > 0
                anchor_id = result.get("anchor_id") or None
                candidate = str(result.get("candidate") or "").strip()
                last_diag = result
                if anchor_id != last_anchor_id or not candidate:
                    # Anchor moved (re-render / new turn) or the candidate vanished:
                    # never keep (or return) a stale candidate from the previous anchor.
                    last_candidate = ""
                    last_change = time.monotonic()
                    last_anchor_id = anchor_id
                if candidate and candidate != last_candidate:
                    last_candidate = candidate
                    last_change = time.monotonic()
                    if on_progress:
                        on_progress(f"{self.name} 응답 수신 중… ({len(candidate)}자)")
                elif last_candidate and not self._is_busy(page) and (time.monotonic() - last_change) >= stable_sec:
                    return last_candidate

            time.sleep(_REPLY_POLL_INTERVAL_SEC)

        if last_candidate:
            return last_candidate
        _log_turn_timeout_diag(self.name, last_diag, int(self.response_timeout_sec))
        raise TimeoutError(f"{self.name} did not produce a reply within {int(self.response_timeout_sec)}s")

    def handle_turn(
        self,
        turn: IncomingTurn,
        on_progress: ProgressCallback | None = None,
    ) -> AdapterReply:
        try:
            if self.driver == "ego":
                return self._ego_handle_turn(turn, on_progress=on_progress)
            return self._playwright_handle_turn(turn, on_progress=on_progress)
        finally:
            self._current_turn_ctx = None

    def _playwright_handle_turn(
        self,
        turn: IncomingTurn,
        on_progress: ProgressCallback | None = None,
    ) -> AdapterReply:
        page = self._ensure_browser(headless=self.headless)
        if not str(page.url or "").startswith(self.url.rstrip("/")):
            page.goto(self.url, wait_until="domcontentloaded", timeout=30_000)

        block = self._wait_composer_ready(page, timeout_sec=5.0)
        if block and "Chat composer not found" in block:
            # Stale SPA tab after long idle — reload once and re-check before declaring needs_login.
            try:
                page.goto(self.url, wait_until="domcontentloaded", timeout=30_000)
                block = self._wait_composer_ready(page, timeout_sec=8.0)
            except Exception:
                pass
        if block:
            self._save_session_meta("needs_login", block)
            raise self._login_error(block, f"Run --login for {self.name}")

        before: list[str] = []
        before_user_ids: list[str] = []
        had_user_nodes = False
        if not self.inbound_only:
            # Pre-submit hydration settle (issue #231): snapshot what already existed
            # only after the message count has stopped changing, so late-hydrating
            # history is never mistaken for new replies.
            before, before_user_ids, had_user_nodes = self._settle_before_state(page)
        prompt_text = self._format_prompt(turn)
        turn_token = f"pb-{int(time.time() * 1000)}-{os.urandom(6).hex()}"
        self._current_turn_ctx = {
            "before_user_ids": before_user_ids,
            "had_user_nodes": had_user_nodes,
            "turn_text": turn.text,
            "turn_token": turn_token,
        }

        local_files = [
            str(att.get("local_path"))
            for att in turn.attachments
            if att.get("local_path") and os.path.isfile(str(att.get("local_path")))
        ]
        if local_files and self.file_input_selector:
            try:
                file_input = page.locator(self.file_input_selector).first
                if file_input.count() > 0:
                    file_input.set_input_files(local_files)
                    time.sleep(0.6)
            except Exception:
                pass

        composer = self._first_visible(page, self.composer_selectors)
        if composer is None:
            raise self._login_error("Chat composer disappeared — re-login or check selectors")

        if on_progress:
            on_progress(f"{self.name}에 메시지 입력 중…")

        composer.click()
        try:
            composer.fill(prompt_text)
        except Exception:
            page.keyboard.insert_text(prompt_text)

        # Stamp every currently matched user node (id-less included) before submit so
        # old turns can be excluded from anchor matching via data-pb-seen=<turn_token>.
        for uid in self._stamp_user_nodes(page, turn_token):
            if uid and uid not in before_user_ids:
                before_user_ids.append(uid)

        send_btn = self._first_visible(page, self.send_button_selectors)
        if send_btn is not None:
            try:
                send_btn.click()
            except Exception:
                composer.press(self.submit_key)
        else:
            composer.press(self.submit_key)

        if self.inbound_only:
            self._persist_storage_state()
            self._save_session_meta("ok", "submitted inbound-only")
            return AdapterReply(text="", suppress_reply=True)

        if on_progress:
            on_progress(f"{self.name} 응답 대기 중…")

        reply_text = self._wait_for_reply(page, before, prompt_text, on_progress=on_progress)
        self._persist_storage_state()
        self._save_session_meta("ok", "replied")
        return AdapterReply(text=reply_text)

    def _persist_storage_state(self) -> Path | None:
        if self.storage_state_path is None or self._context is None:
            return None
        if self._pool is not None and self._pool_context_key:
            return self._pool.save_context_state(self._pool_context_key)
        storage_state = getattr(self._context, "storage_state", None)
        if not callable(storage_state):
            return None
        return _atomic_write_json_0600(storage_state(), self.storage_state_path)

    def export_storage_state(self, output_path: str | Path) -> Path:
        if self.driver != "playwright":
            raise RuntimeError("storage_state export is only supported for the playwright driver")
        self._ensure_browser(headless=self.headless)
        if self._context is None:
            raise RuntimeError("Playwright browser context is not available")
        storage_state = getattr(self._context, "storage_state", None)
        if not callable(storage_state):
            raise RuntimeError("Playwright browser context cannot export storage_state")
        return _atomic_write_json_0600(storage_state(), Path(output_path))

    def close(self) -> None:
        try:
            if self._pool is not None and self._pool_context_key:
                self._pool.release_context(self._pool_context_key, save=True)
            elif self._context is not None:
                try:
                    self._persist_storage_state()
                except Exception:
                    pass
                self._context.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._page = None
        self._context = None
        self._pw = None
        self._pool = None
        self._pool_context_key = None
