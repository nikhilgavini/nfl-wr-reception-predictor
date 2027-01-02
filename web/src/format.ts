import type { PastGame, Receiver } from "./api";

export type Result = "over" | "under" | "push";
export const MIN_LINE = 0.5;
export const MAX_LINE = 10.5;
export const DISCLAIMER = "Statistical estimates for analysis. Not financial or betting advice.";
/** Repeats the result next to its color, so it never depends on color alone. */
export const MARKERS: Record<Result, string> = { over: "▲", under: "▼", push: "=" };

const EASTERN = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/New_York",
  weekday: "short",
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

/** Format a UTC time as US Eastern, such as `Sun, Jan 3, 1:00 PM ET`. */
export const eastern = (utc: string) =>
  `${EASTERN.format(new Date(utc)).replace(/\s/g, " ").replace(" at ", ", ")} ET`;

export const percent = (share: number | null | undefined, digits = 0) =>
  share == null ? "–" : `${(100 * share).toFixed(digits)}%`;

export const signed = (value: number, digits = 0) => {
  const text = Math.abs(value).toFixed(digits);
  return `${value < 0 && Number(text) !== 0 ? "−" : "+"}${text}`;
};

export const odds = (value: number | null) => (value === null ? "n/a" : signed(value));

export const plural = (count: number, one: string, many = `${one}s`) =>
  `${count} ${count === 1 ? one : many}`;

export const catches = (count: number) => plural(count, "catch", "catches");

/** Read a typed line: a number, null if empty, or a sentence on what is wrong. */
export function readLine(text: string): number | null | string {
  const trimmed = text.trim().replace(",", ".");
  if (!trimmed) return null;
  const line = Number(trimmed);
  if (!Number.isInteger(line * 2) || line < MIN_LINE || line > MAX_LINE) {
    return `A line is a whole or half number from ${MIN_LINE} to ${MAX_LINE}.`;
  }
  return line;
}

export function resultAt(game: Pick<PastGame, "receptions">, line: number): Result {
  if (game.receptions === line) return "push";
  return game.receptions > line ? "over" : "under";
}

/** Describe the injury report without ever guessing a status. */
export function injuryText(wr: Receiver): string {
  if (!wr.report_fetched_at) return "Injury report: none in our data for this week";
  const parts = [wr.report_status, wr.practice_status].filter(Boolean).join(", ");
  return `Injury report: ${parts || "no status listed"} (fetched ${eastern(wr.report_fetched_at)})`;
}

export const SORTS = ["name", "kickoff", "line", "pick", "chance"] as const;
export type Sort = (typeof SORTS)[number];

/** Sort a copy of `list`. WRs without a value come last in both directions. */
export function sortReceivers(list: Receiver[], sort: Sort, descending: boolean): Receiver[] {
  const value = (wr: Receiver): string | number | null => {
    if (sort === "name") return wr.name;
    if (sort === "kickoff") return wr.kickoff_utc;
    if (sort === "line") return wr.line;
    return (sort === "pick" ? wr.prediction?.pick : wr.prediction?.p_pick) ?? null;
  };
  return [...list].sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    if (x === null || y === null) {
      if (x !== y) return x === null ? 1 : -1;
    } else if (x !== y) {
      const order =
        typeof x === "string" ? x.localeCompare(String(y)) : x - Number(y);
      if (order) return descending ? -order : order;
    }
    return a.name.localeCompare(b.name);
  });
}
