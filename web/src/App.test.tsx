import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { client, type Estimate, type Receiver, type Status } from "./api";
import { App } from "./App";

const WR: Receiver = {
  season: 2026, week: 17, game_id: "g1", player_id: "p1", name: "Made Up", team: "DET", opponent: "CHI",
  matchup: "vs CHI", kickoff_utc: "2027-01-03T18:00:00Z", is_open: true, final: false, status: "unpriced",
  line: null, line_source: null, prediction: null, predicted_at: null, roster_status: "ACT",
  report_status: null, practice_status: null, report_fetched_at: null, receptions: null, result: null, hit: null,
};
const STATUS: Status = {
  label: "Up to date", level: "good", detail: "Fine.", last_sync: null, last_scored: null, messages: [],
};
const estimateAt = (line: number): Estimate => ({
  line, p_over: 0.4, p_push: line % 1 ? 0 : 0.15, baseline_p_over: 0.5, pick: "UNDER", p_pick: 0.6, edge: 0.1,
  tier: "Confident", worst_odds: -150, worst_odds_over: 150, worst_odds_under: -150,
});

type Answer = [status: number, body: unknown];
let answers: Record<string, unknown>;
let calls: string[];

beforeEach(() => {
  client.clear();
  calls = [];
  const week = { season: 2026, week: 17, name: "Week 17" };
  answers = {
    "GET /api/session": { signed_in: true },
    "GET /api/status": STATUS,
    "GET /api/updates/current": null,
    "GET /api/weeks": { weeks: [week], default: week },
    "GET /api/weeks/2026/17/receivers": [WR],
    "GET /api/games/g1/receivers/p1": {
      receiver: WR, estimate: null, note: "No line.", game_log: [], pre_game: null,
    },
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${url}`;
    calls.push(init.body ? `${key} ${String(init.body)}` : key);
    const line = /estimate\?line=(.+)$/.exec(url)?.[1];
    const found = line ? { estimate: estimateAt(Number(line)), note: "Not saved." } : answers[key];
    const [status, body] = Array.isArray(found) && typeof found[0] === "number" ? (found as Answer) : [200, found];
    return new Response(JSON.stringify(body), { status });
  });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(cleanup);

const open = (path: string) =>
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );

test("signing in leads to the page that was asked for", async () => {
  answers["GET /api/session"] = { signed_in: false };
  answers["POST /api/login"] = [401, { detail: "Wrong password." }];
  open("/games/g1/receivers/p1");
  await userEvent.type(await screen.findByLabelText("Password"), "a guess");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByText("Wrong password.");
  answers["POST /api/login"] = { signed_in: true };
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await screen.findByRole("heading", { name: /Made Up/ });
});

test("an expired session shows the sign-in page", async () => {
  answers["GET /api/weeks/2026/17/receivers"] = [401, { detail: "Sign in first." }];
  open("/");
  await screen.findByLabelText("Password");
});

test("signing out shows the sign-in page", async () => {
  answers["POST /api/logout"] = { signed_in: false };
  open("/");
  await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
  await screen.findByLabelText("Password");
});

test("a receiver without a line is unpriced, and a what-if is not saved", async () => {
  open("/");
  await screen.findByText("unpriced");
  await userEvent.click(screen.getByRole("link", { name: "Made Up" }));
  await screen.findByText("none (unpriced)");
  await userEvent.type(screen.getByLabelText(/Try a line/), "5");
  await screen.findByText(/UNDER 5 receptions/);
  screen.getByText(/Chance of exactly 5 \(push\): 15%/);
  expect(calls.some((item) => item.startsWith("PUT"))).toBe(false);
});

test("saving sends the line, and a refusal is shown", async () => {
  answers["PUT /api/games/g1/receivers/p1/line"] = [409, { detail: "The game has started." }];
  open("/games/g1/receivers/p1");
  await userEvent.type(await screen.findByLabelText(/Try a line/), "4.5");
  await userEvent.click(screen.getByRole("button", { name: "Save line" }));
  await screen.findByText("The game has started.");
  expect(calls).toContain('PUT /api/games/g1/receivers/p1/line {"line":4.5}');
  await userEvent.type(screen.getByLabelText(/Try a line/), "9");
  await screen.findByText(/A line is a whole or half number/);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save line" }).disabled).toBe(true);
});

test("a graded game is locked and a void one says so", async () => {
  const done = { ...WR, is_open: false, final: true, line: 4.5, line_source: "manual", result: "void" };
  answers["GET /api/games/g1/receivers/p1"] = {
    receiver: done, estimate: estimateAt(4.5), note: "Frozen.", game_log: [], pre_game: null,
  };
  open("/games/g1/receivers/p1");
  await screen.findByText(/Did not play on offense/);
  await screen.findByText("Frozen.");
  expect(screen.queryByRole("button", { name: "Save line" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Remove line" })).toBeNull();
});

test("the off-season and a partial update are shown", async () => {
  answers["GET /api/status"] = { ...STATUS, label: "Off-season", level: "idle" };
  answers["GET /api/updates/current"] = {
    id: "1", state: "partial", started_at: "2027-01-02T13:00:00Z", finished_at: "2027-01-02T13:01:00Z",
    messages: ["Injuries could not be loaded."],
  };
  open("/");
  await screen.findByText("Off-season");
  await waitFor(() => screen.getByText("Injuries could not be loaded."));
});
