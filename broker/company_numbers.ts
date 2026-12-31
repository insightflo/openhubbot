// Numbers in what a bot wrote. A number is taken only when it can mean one thing:
// no dates, times, ranges, fractions or scales ("1.2만", "3k", "2026-12-30", "30~40"),
// because a wrong number would steer a whole round, and a missing one is only asked again.

const PLAIN = /^[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$/;
/** A scale, a date or a time right behind the digits makes them part of something else. */
const PART_OF_MORE = /^\s*(?:[십백천만억조경]|(?:thousand|million|billion|bn|mm|[kmbte])(?![a-z])|년|월|일|시|분|초|차|주|배|분의|\/)/iu;
const UNREAD = /못\s?(?:읽|잼|재|쟀|봄|봤)|확인\s?불가|측정\s?불가|미수집|unread|not available|n\/a/iu;
/** The number behind these words is not the one that was read. */
const OPEN_ENDED = /^\s*(?:이상|이하|미만|초과|넘|남짓|정도|쯤|내외|가량|or more|or less|plus)/iu;
const NOT_READ = /목표|계획|예상|예정|추정|짐작|어림|대략|(?:^|\s)약\s?\d|지난번|이전\s?값|target|goal|expected|about|approx/iu;
/** Over how long something was counted: "최근 7일 노출수 226" gives one number, not two. */
const PERIOD = /(?:최근|지난)\s*\d+\s*(?:일|주|개월|달)(?:\s*(?:간|동안))?(?![가-힣])|\b(?:last|past)\s+\d+\s+(?:days?|weeks?|months?)\b/giu;

export interface Reading { value: number | null; note: string }

const plainText = (text: string): string => text.replace(/[*`]/g, "").normalize("NFKC").replace(/[\u2212\u2010\u2011\u2013\u2014]/g, "-").replace(/[\u223c\u301c]/g, "~").replace(/[\u200b-\u200d\ufeff]/g, "");
const bare = (text: string): string => text.replace(/\s+/g, "").toLowerCase();

/** The one plain number in these words, when every other sign agrees that it is one. Null otherwise. */
export function plainNumber(words: string, unit = ""): number | null {
  const text = plainText(words).replace(PERIOD, " ");
  if (NOT_READ.test(text)) return null;
  const found = [...text.matchAll(/\d(?:[\d,.:/~-]*\d)?/g)];
  if (found.length !== 1) return null;
  const at = found[0]!.index!;
  const before = text.slice(0, at), digits = found[0]![0], behind = text.slice(at + digits.length);
  const sign = /(?:^|[\s=:(])([-+])$/.exec(before)?.[1] ?? "";
  // "~5", "3 x 5", "v5", "$5" and "-5" after a word are not plain either.
  if (!sign && (/[-+~<>≤≥/*×$€£¥₩#.,]\s*$/.test(before) || /[a-z]$|\d\s*x\s*$/i.test(before))) return null;
  if (!PLAIN.test(digits)) return null;
  const named = unit !== "" && bare(behind).startsWith(bare(plainText(unit)));
  if (!named && (PART_OF_MORE.test(behind) || /^\s*[~+*x×^<>-]/i.test(behind))) return null;
  if (OPEN_ENDED.test(named ? behind.replace(/^\s*/, "").slice(plainText(unit).length) : behind)) return null;
  // A measure in "명" is not answered with "30회".
  if (unit !== "" && !named && /^\s*[\p{L}%]/u.test(behind) && !/^\s*(?:입니다|이에요|예요|이고|이며|임)/u.test(behind)) return null;
  const value = Number(sign.replace("+", "") + digits.replace(/,/g, ""));
  return Number.isFinite(value) ? value : null;
}

/** Says that it could not be read, and gives no number. */
export const saysUnread = (words: string): boolean => UNREAD.test(plainText(words));

/**
 * What a bot wrote about one measure: `지표 12 = 1,052 (when, where)` or
 * `지표 12 = 못 읽음 (why)`. Null when it said nothing plain about it.
 */
export function readingIn(text: string, measure: { id: number; name?: string; unit?: string }): Reading | null {
  const lines = [...plainText(text).matchAll(new RegExp(`지표\\s*#?${measure.id}(?!\\d)([^=\\n]{0,80})=[ \\t]*([^\\n]+)`, "gu"))].flatMap((match): Reading[] => {
    // "지표 12 목표 = 30" is about something else.
    const label = bare(match[1]!.replace(/\([^)]*\)/g, "").replace(/[:"“”]/g, ""));
    if (label && label !== bare(plainText(measure.name ?? "")).replace(/["“”]/g, "") && label !== "값") return [];
    const said = match[2]!.trim();
    const cut = said.search(/\(|,\s/);
    const head = cut < 0 ? said : said.slice(0, cut), note = cut < 0 ? "" : said.slice(cut);
    // A second number outside brackets, or a bracket that calls this one a target, leaves it open.
    const open = note.replace(/\([^)]*\)?/g, "");
    const value = /\d/.test(open) || /=/.test(open) || (NOT_READ.test(note) || /실제|정정|아님|아니|못\s?읽/u.test(note)) ? null : plainNumber(head, measure.unit);
    if (value !== null) return [{ value, note: note.replace(/^[,\s]+/, "").slice(0, 200) }];
    return !/\d/.test(head) && saysUnread(head) ? [{ value: null, note: said.slice(0, 200) }] : [];
  });
  const last = lines.at(-1);
  return last && lines.every((line) => line.value === last.value) ? last : null;
}

/** Whether HubBot's reading of a bot's own words really stands in them. `around` is what stands just before the quote. */
export function standsIn(quote: string, value: unknown, unit: string, around = ""): boolean {
  if (NOT_READ.test(plainText(around + quote))) return false;
  if (value === null) return !/\d/.test(quote) && saysUnread(quote);
  return typeof value === "number" && plainNumber(quote, unit) === value;
}
