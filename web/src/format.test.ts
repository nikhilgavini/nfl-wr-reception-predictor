import { expect, test } from "vitest";
import type { Receiver } from "./api";
import { eastern, injuryText, odds, readLine, resultAt, signed, sortReceivers } from "./format";

test("times are shown in Eastern, in winter and summer", () => {
  expect(eastern("2027-01-03T18:00:00Z")).toBe("Sun, Jan 3, 1:00 PM ET");
  expect(eastern("2026-09-11T00:20:00Z")).toBe("Thu, Sep 10, 8:20 PM ET");
});

test("only whole and half lines in range are read", () => {
  expect(["4.5", " 5 ", "4,5", "0.5", "10.5"].map(readLine)).toEqual([4.5, 5, 4.5, 0.5, 10.5]);
  expect(readLine("")).toBeNull();
  for (const text of ["4.2", "0", "11", "-3", "abc", "Infinity"]) {
    expect(readLine(text), text).toMatch(/^A line is/);
  }
});

test("a game on the line is a push", () => {
  expect([4, 5, 6].map((receptions) => resultAt({ receptions }, 5))).toEqual(["under", "push", "over"]);
});

test("signs are written out", () => {
  expect([signed(3.2), signed(-3.2), signed(-0.2), odds(-110), odds(150), odds(null)]).toEqual([
    "+3", "−3", "+0", "−110", "+150", "n/a",
  ]);
});

const wr = (name: string, p_pick?: number) =>
  ({ name, prediction: p_pick ? { p_pick } : null }) as Receiver;

test("receivers without an estimate come last in both directions", () => {
  const list = [wr("B"), wr("C", 0.6), wr("A"), wr("D", 0.7)];
  const names = (descending: boolean) =>
    sortReceivers(list, "chance", descending).map((item) => item.name).join("");
  expect([names(true), names(false)]).toEqual(["DCAB", "CDAB"]);
});

test("a missing injury status is never guessed", () => {
  const report = { report_status: null, practice_status: null };
  expect(injuryText({ ...report, report_fetched_at: null } as Receiver)).toContain("none in our data");
  const fetched = { ...report, report_fetched_at: "2027-01-02T13:37:00Z" } as Receiver;
  expect(injuryText(fetched)).toBe("Injury report: no status listed (fetched Sat, Jan 2, 8:37 AM ET)");
});
