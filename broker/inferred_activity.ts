/**
 * "Working" for bots that never report their own activity.
 *
 * Some bots only read and write messages, so nothing says when they work. Two
 * facts stand in: the bot picked up a person's message, and it called a hub
 * tool since. Its answer ends the state, and so does a while without either.
 */

export function createInferredActivity(options: {
  ttlMs: number;
  onChange: () => void;
  onExpire?: (peerId: string) => void;
}): {
  /** The bot fetched a message a person sent it. */
  pickedUp: (peerId: string) => void;
  /** The bot did something else on the hub; only extends what is under way. */
  acted: (peerId: string) => void;
  /** The bot answered. */
  answered: (peerId: string) => void;
  /** Epoch millis since when the bot works, or null. */
  workingSince: (peerId: string) => number | null;
} {
  const open = new Map<string, { since: number; seenAt: number }>();
  let timer: ReturnType<typeof setTimeout> | null = null;
  const isFresh = (entry: { seenAt: number }): boolean => Date.now() - entry.seenAt < options.ttlMs;

  const schedule = (): void => {
    if (timer) clearTimeout(timer);
    timer = null;
    if (!open.size) return;
    const oldest = Math.min(...[...open.values()].map((entry) => entry.seenAt));
    timer = setTimeout(expire, Math.max(20, oldest + options.ttlMs - Date.now()));
    timer.unref?.();
  };
  const expire = (): void => {
    const expiredIds: string[] = [];
    for (const [peerId, entry] of open) {
      if (!isFresh(entry)) {
        open.delete(peerId);
        expiredIds.push(peerId);
      }
    }
    for (const peerId of expiredIds) options.onExpire?.(peerId);
    if (expiredIds.length > 0) options.onChange();
    schedule();
  };

  return {
    pickedUp(peerId) {
      const now = Date.now();
      const entry = open.get(peerId);
      open.set(peerId, { since: entry && isFresh(entry) ? entry.since : now, seenAt: now });
      schedule();
      options.onChange();
    },
    acted(peerId) {
      const entry = open.get(peerId);
      if (!entry || !isFresh(entry)) return;
      entry.seenAt = Date.now();
      schedule();
    },
    answered(peerId) {
      if (!open.delete(peerId)) return;
      schedule();
      options.onChange();
    },
    workingSince(peerId) {
      const entry = open.get(peerId);
      return entry && isFresh(entry) ? entry.since : null;
    },
  };
}
