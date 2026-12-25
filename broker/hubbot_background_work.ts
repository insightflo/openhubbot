/**
 * HubBot work that outlives the turn that started it.
 *
 * A long request leaves its turn and goes on as a job in the engine. The hub
 * asks the engine which of those jobs still run and shows HubBot as working in
 * their rooms. The engine's answer is the only evidence: without one for a
 * while the sign goes off, and with no jobs nobody asks.
 */

/** `started_at` is 0 when the engine gave no readable time. */
export type HubBotBackgroundJob = { id: number; room_id: string; title: string; started_at: number };

/** Answers that may go missing in a row before the sign goes off. */
const MAX_MISSED_ANSWERS = 3;

export function parseHubBotActiveJobs(payload: unknown): HubBotBackgroundJob[] | null {
  const rows = (payload as { active?: unknown } | null | undefined)?.active;
  if (!Array.isArray(rows)) return null;
  const jobs: HubBotBackgroundJob[] = [];
  for (const row of rows) {
    if (!row || typeof row !== "object") continue;
    const { id, room_id, title, started_at } = row as Record<string, unknown>;
    if (typeof id !== "number" || typeof room_id !== "string" || !room_id.trim()) continue;
    const started = typeof started_at === "string" ? Date.parse(started_at) : NaN;
    jobs.push({
      id,
      room_id: room_id.trim(),
      title: typeof title === "string" ? title.trim() : "",
      started_at: Number.isFinite(started) ? started : 0,
    });
  }
  return jobs;
}

export function createHubBotBackgroundWork(options: {
  /** The engine's `view=card` body, or null when it gave none. */
  readJobs: () => Promise<unknown>;
  onChange: () => void;
  intervalMs: number;
}): { jobs: () => HubBotBackgroundJob[]; refresh: () => Promise<void> } {
  let jobs: HubBotBackgroundJob[] = [];
  let missed = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let running: Promise<void> | null = null;
  let again = false;

  const read = async (): Promise<void> => {
    if (timer) clearTimeout(timer);
    timer = null;
    const next = parseHubBotActiveJobs(await options.readJobs().catch(() => null));
    missed = next ? 0 : missed + 1;
    const known = next ?? (missed < MAX_MISSED_ANSWERS ? jobs : []);
    const changed = JSON.stringify(known) !== JSON.stringify(jobs);
    jobs = known;
    if (changed) options.onChange();
    if (!jobs.length) {
      missed = 0;
      return;
    }
    timer = setTimeout(() => void refresh(), options.intervalMs);
    timer.unref?.();
  };

  function refresh(): Promise<void> {
    if (running) {
      again = true;
      return running;
    }
    running = (async () => {
      do {
        again = false;
        await read();
      } while (again);
    })().finally(() => {
      running = null;
    });
    return running;
  }

  return { jobs: () => jobs, refresh };
}
