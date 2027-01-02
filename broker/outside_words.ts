/**
 * HubBot's own messages that hold what it read in a service the owner connected
 * (see `broker/connectors.ts`).
 *
 * The person reads them like any other message. Everybody else does not: a mail
 * that HubBot summed up must not come back as HubBot's own words, in a later
 * turn, a job, a report or another bot's inbox, where nobody knows any more
 * that a stranger wrote it. So `messages.text` holds only a line in its place,
 * and with that every reader of the table, also one written later. The words
 * lie here, and two places put them back: the person's own screens, and a turn
 * of the person's that goes on from them, which then starts under the limits of
 * a turn that has read.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";

/** What stands in the message itself. */
export const IN_ITS_PLACE = "🔒 연결된 서비스에서 읽은 내용을 담은 글입니다. 내용은 대화방 화면에만 보입니다.";
/** The same for HubBot's model, which may look again. */
export const LEFT_OUT = "[이 자리의 답은 연결된 서비스에서 읽은 내용을 담고 있어 뺐습니다. 그 내용이 필요하면 read_connection으로 다시 읽으세요. 이 문구를 답에 옮기지 마세요.]";

export interface OutsideWords {
  text: string;
  /** The connections it was read from, as far as the hub knows. */
  from: string[];
}

export function ensureOutsideWordsSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_outside_words (
      message_id INTEGER PRIMARY KEY,
      text TEXT NOT NULL,
      from_json TEXT NOT NULL DEFAULT '[]'
    )
  `);
  db.run(`CREATE TRIGGER IF NOT EXISTS hubbot_outside_words_ad AFTER DELETE ON messages BEGIN
    DELETE FROM hubbot_outside_words WHERE message_id = old.id;
  END`);
}

export function createOutsideWords(db: Database) {
  ensureOutsideWordsSchema(db);
  return {
    /** In the same transaction as the message, whose own text is `IN_ITS_PLACE`. */
    keep(messageId: number, { text, from }: OutsideWords): void {
      db.run("INSERT INTO hubbot_outside_words (message_id, text, from_json) VALUES (?, ?, ?)", [messageId, text, JSON.stringify(from)]);
    },
    of(messageId: number): OutsideWords | null {
      const row = db.query("SELECT text, from_json FROM hubbot_outside_words WHERE message_id = ?").get(messageId) as { text: string; from_json: string } | null;
      return row && { text: row.text, from: JSON.parse(row.from_json) as string[] };
    },
  };
}
