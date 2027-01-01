/**
 * A reviewer of its own on GitHub.
 *
 * Bots that share one GitHub account cannot approve each other's pull requests:
 * GitHub sees the author. With a GitHub App that the owner makes here, a bot
 * they name as reviewer leaves its review under the app, and a repository that
 * asks for an approval takes it. Nothing else about the repository changes, and
 * a new push still needs a new review where its rules say so.
 *
 *   - Only a person starts, connects bots and removes (the routes check that).
 *     GitHub's own page shows them what the app may do; they press Create there
 *     and choose the repositories.
 *   - The app's private key comes straight from GitHub into the vault. No bot
 *     and no page ever sees it.
 *   - GitHub counts an approval only from an app that could write to the
 *     repository, so the app asks for that. Each token made here is narrowed to
 *     one repository and to pull requests, and the one thing done with it is
 *     the review.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import { createHash, createSign, randomBytes, timingSafeEqual } from "node:crypto";

const SETTING = "github_reviewer";
export const KEY_ENTRY = "github-reviewer-key";
/** GitHub gives the key only within the hour. */
const START_MS = 60 * 60_000;
const TIMEOUT_MS = 15_000;
const MAX_REVIEWERS = 10;
const MIN_REVIEW = 40;
const MAX_REVIEW = 20_000;
const REPO = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
const SHA = /^[0-9a-f]{40}$/;
const SLUG = /^[a-z0-9](?:[a-z0-9-]{0,98}[a-z0-9])?$/;

interface Saved {
  app?: { id: number; slug: string; owner: string; created_at: string };
  reviewers?: string[];
  /** The page the owner opened last: the hash of its secret, and until when it holds. */
  started?: { hash: string; until: number };
}

export class GitHubReviewerError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

export interface GitHubReviewerDeps {
  getSetting: (key: string) => string | null;
  setSetting: (key: string, value: string) => void;
  vault: {
    /** Throws where nothing could be stored. */
    ready: () => void;
    store: (name: string, label: string, value: string) => void;
    use: (name: string, by: string) => string;
    remove: (name: string) => void;
  };
  /** The bot's name, or null when this is no bot that can review. */
  botName: (peerId: string) => string | null;
  fetch?: typeof fetch;
  apiUrl?: string;
  now?: () => number;
}

export type GitHubReviewer = ReturnType<typeof createGitHubReviewer>;

const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");
const b64 = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");

/** GitHub's proof that a call comes from the app, good for a few minutes. */
export function appToken(appId: number, key: string, nowMs: number): string {
  const at = Math.floor(nowMs / 1000);
  const body = `${b64({ alg: "RS256", typ: "JWT" })}.${b64({ iat: at - 60, exp: at + 480, iss: String(appId) })}`;
  return `${body}.${createSign("RSA-SHA256").update(body).sign(key, "base64url")}`;
}

export function createGitHubReviewer(deps: GitHubReviewerDeps) {
  const now = deps.now ?? Date.now;
  const apiUrl = (deps.apiUrl || "https://api.github.com").replace(/\/+$/, "");

  function saved(): Saved {
    try {
      const value: unknown = JSON.parse(deps.getSetting(SETTING) ?? "{}");
      return value && typeof value === "object" ? (value as Saved) : {};
    } catch {
      return {};
    }
  }
  const save = (change: Partial<Saved>) => deps.setSetting(SETTING, JSON.stringify({ ...saved(), ...change }));

  /** What GitHub answers. Its words go no further than its status and message. */
  async function github(method: string, path: string, token: string, body?: unknown): Promise<Record<string, any>> {
    let response: Response;
    try {
      response = await (deps.fetch ?? fetch)(`${apiUrl}${path}`, {
        method,
        redirect: "error",
        signal: AbortSignal.timeout(TIMEOUT_MS),
        headers: {
          Accept: "application/vnd.github+json",
          "User-Agent": "openhubbot",
          "X-GitHub-Api-Version": "2022-11-28",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new GitHubReviewerError(502, "github_unreachable", "GitHub did not answer. Try again in a moment.");
    }
    const answer = (await response.json().catch(() => ({}))) as Record<string, any>;
    if (!response.ok) {
      const words = typeof answer.message === "string" ? `: ${answer.message.slice(0, 200)}` : "";
      throw new GitHubReviewerError(response.status === 404 ? 404 : 502, `github_${response.status}`, `GitHub answered ${response.status}${words}`);
    }
    return answer;
  }

  function connected(): NonNullable<Saved["app"]> {
    const { app } = saved();
    if (!app) throw new GitHubReviewerError(409, "not_connected", "No GitHub review app is connected to this hub. The owner makes one in HubBot's settings.");
    return app;
  }
  const asApp = (by: string) => appToken(connected().id, deps.vault.use(KEY_ENTRY, by), now());

  function reviewersFrom(value: unknown): string[] {
    if (!Array.isArray(value) || value.length > MAX_REVIEWERS) {
      throw new GitHubReviewerError(400, "invalid_reviewers", `reviewers must be a list of at most ${MAX_REVIEWERS} bots`);
    }
    return [...new Set(value.map((id) => {
      if (typeof id !== "string" || !deps.botName(id)) throw new GitHubReviewerError(400, "invalid_reviewers", "Every reviewer must be a registered bot");
      return id;
    }))];
  }

  return {
    /** What the owner sees. The repositories come from GitHub each time. */
    async status(): Promise<Record<string, unknown>> {
      const { app, reviewers = [] } = saved();
      const bots = reviewers.flatMap((id) => {
        const name = deps.botName(id);
        return name ? [{ id, name }] : [];
      });
      if (!app) return { connected: false, reviewers: bots };
      const shown = { connected: true, app: { slug: app.slug, owner: app.owner, created_at: app.created_at }, reviewers: bots };
      try {
        const token = asApp("owner");
        const installations = (await github("GET", "/app/installations?per_page=20", token)) as unknown as Array<Record<string, any>>;
        const repos: string[] = [];
        for (const one of installations) {
          const access = await github("POST", `/app/installations/${Number(one.id)}/access_tokens`, token, { permissions: { metadata: "read" } });
          const list = await github("GET", "/installation/repositories?per_page=100", String(access.token));
          repos.push(...(list.repositories ?? []).map((repo: Record<string, any>) => String(repo.full_name)));
        }
        return { ...shown, repositories: repos.sort() };
      } catch (error) {
        return { ...shown, repositories: null, problem: error instanceof Error ? error.message : "unknown" };
      }
    },

    /** The form the owner's browser hands to GitHub. */
    start(body: Record<string, unknown>, origin: string): { action: string; manifest: string } {
      if (saved().app) throw new GitHubReviewerError(409, "already_connected", "A GitHub review app is already connected. Remove it first.");
      const reviewers = reviewersFrom(body.reviewers ?? []);
      deps.vault.ready();
      const state = randomBytes(32).toString("base64url");
      save({ reviewers, started: { hash: sha256(state), until: now() + START_MS } });
      return {
        action: `https://github.com/settings/apps/new?state=${state}`,
        manifest: JSON.stringify({
          // Names are unique across GitHub. The owner can change it there.
          name: `Openhubbot reviewer ${randomBytes(3).toString("hex")}`,
          url: origin,
          description: "Leaves the reviews of the owner's reviewer bots.",
          public: false,
          redirect_url: `${origin}/github-reviewer/created`,
          setup_url: `${origin}/github-reviewer/installed`,
          hook_attributes: { url: origin, active: false },
          default_events: [],
          default_permissions: { metadata: "read", pull_requests: "write", contents: "write" },
        }),
      };
    },

    /** GitHub sends the owner back with a code. Returns where they choose the repositories. */
    async created(code: string, state: string): Promise<string> {
      const { started, app } = saved();
      const given = Buffer.from(sha256(state));
      const wanted = Buffer.from(started?.hash ?? "".padEnd(given.length));
      if (app || !started || started.until < now() || given.length !== wanted.length || !timingSafeEqual(given, wanted) || !/^[A-Za-z0-9_-]{8,200}$/.test(code)) {
        throw new GitHubReviewerError(400, "expired", "This page is no longer valid.");
      }
      // Once only, whatever comes of it.
      save({ started: undefined });
      const made = await github("POST", `/app-manifests/${code}/conversions`, "");
      const slug = String(made.slug ?? "");
      if (!Number.isInteger(made.id) || !SLUG.test(slug) || typeof made.pem !== "string" || !made.pem.includes("PRIVATE KEY")) {
        throw new GitHubReviewerError(502, "github_answer", "GitHub's answer could not be read.");
      }
      deps.vault.store(KEY_ENTRY, "GitHub 검토 앱의 키", made.pem);
      save({ app: { id: made.id, slug, owner: String(made.owner?.login ?? ""), created_at: new Date(now()).toISOString() } });
      return `https://github.com/apps/${slug}/installations/new`;
    },

    setReviewers(body: Record<string, unknown>): void {
      save({ reviewers: reviewersFrom(body.reviewers) });
    },

    /** The hub forgets the app and its key. The app itself stays on GitHub until the owner deletes it there. */
    remove(): void {
      deps.vault.remove(KEY_ENTRY);
      deps.setSetting(SETTING, "{}");
    },

    /** One approval by a bot the owner named, for the very commit it read. */
    async approve(peerId: string, body: Record<string, unknown>): Promise<Record<string, unknown>> {
      const { reviewers = [] } = saved();
      connected();
      const name = reviewers.includes(peerId) ? deps.botName(peerId) : null;
      if (!name) throw new GitHubReviewerError(403, "not_a_reviewer", "The owner has not named this bot as a reviewer, so it cannot approve pull requests.");
      const repo = String(body.repo ?? "").trim();
      const number = Number(body.number);
      const sha = String(body.head_sha ?? "").trim().toLowerCase();
      const review = typeof body.review === "string" ? body.review.trim() : "";
      if (!REPO.test(repo) || repo.split("/").some((part) => /^\.+$/.test(part))) throw new GitHubReviewerError(400, "invalid_repo", "repo must be owner/name");
      if (!Number.isInteger(number) || number < 1) throw new GitHubReviewerError(400, "invalid_number", "number must be the pull request's number");
      if (!SHA.test(sha)) throw new GitHubReviewerError(400, "invalid_head_sha", "head_sha must be the full 40-character commit you reviewed");
      if (review.length < MIN_REVIEW || review.length > MAX_REVIEW) {
        throw new GitHubReviewerError(400, "invalid_review", `review must say what you checked and found (${MIN_REVIEW} to ${MAX_REVIEW} characters)`);
      }
      const token = asApp(peerId);
      const installation = await github("GET", `/repos/${repo}/installation`, token).catch((error) => {
        if (error instanceof GitHubReviewerError && error.status === 404) {
          throw new GitHubReviewerError(403, "repo_not_chosen", `The owner has not let the review app into ${repo}.`);
        }
        throw error;
      });
      const access = await github("POST", `/app/installations/${Number(installation.id)}/access_tokens`, token, {
        repositories: [repo.split("/")[1]],
        permissions: { pull_requests: "write" },
      });
      const pull = await github("GET", `/repos/${repo}/pulls/${number}`, String(access.token));
      if (pull.state !== "open" || pull.draft === true) throw new GitHubReviewerError(409, "not_open", "The pull request is closed or still a draft.");
      if (pull.head?.sha !== sha) {
        throw new GitHubReviewerError(409, "head_moved", `The pull request now stands at ${String(pull.head?.sha ?? "")}. Review that commit first.`);
      }
      const left = await github("POST", `/repos/${repo}/pulls/${number}/reviews`, String(access.token), {
        commit_id: sha,
        event: "APPROVE",
        body: `${review}\n\nReviewed by ${name} (Openhubbot)`,
      });
      return { ok: true, review_id: left.id, url: left.html_url, head_sha: sha, reviewer: name };
    },
  };
}
