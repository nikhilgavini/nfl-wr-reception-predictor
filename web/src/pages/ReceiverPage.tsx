import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useParams } from "react-router";
import {
  call, estimate, receiver, receiverPath, refreshData, type EstimateAnswer, type LineChange, type PastGame,
  type PreGame, type Receiver, type ReceiverDetail,
} from "../api";
import { LastFive, ReceptionChart } from "../charts";
import { catches, eastern, injuryText, MAX_LINE, MIN_LINE, odds, percent, readLine, resultAt, signed } from "../format";
import { Messages, Metric, problem, ResultMark, Waiting } from "../ui";

export function ReceiverPage() {
  const { gameId = "", playerId = "" } = useParams();
  const path = receiverPath(gameId, playerId);
  const { data, error } = useQuery(receiver(path));
  if (!data) return <Waiting error={error} />;
  // The key gives each WR a fresh line entry.
  return <Detail key={path} path={path} data={data} />;
}

function Detail({ path, data }: { path: string; data: ReceiverDetail }) {
  const wr = data.receiver;
  // Null until something is typed. Until then the entry follows the active line.
  const [typed, setTyped] = useState<string | null>(null);
  const text = typed ?? (wr.line === null ? "" : String(wr.line));
  const read = readLine(text);
  const line = typeof read === "string" ? null : read;
  const own = line === wr.line;
  const whatIf = useQuery({
    ...estimate(path, line),
    enabled: line !== null && !own,
    placeholderData: keepPreviousData,
  });
  const from = (useLocation().state as { from?: string } | null)?.from;
  return (
    <>
      <div className="space-y-1">
        <Link to={from ?? `/weeks/${wr.season}/${wr.week}`} className="inline-flex min-h-11 items-center text-accent">
          ← Week list
        </Link>
        <h1 className="text-xl font-semibold">
          {wr.name} · {wr.team} {wr.matchup}
        </h1>
        <p className="text-sm text-muted">
          {eastern(wr.kickoff_utc)}
          {wr.roster_status && ` · Roster status: ${wr.roster_status}`}
        </p>
        <p className="text-sm text-muted">{injuryText(wr)}</p>
        {wr.receptions !== null && (
          <p>
            Final result: <b>{catches(wr.receptions)}</b>
            {wr.result && (
              <>
                {" · graded "}
                <b>{wr.result}</b>
              </>
            )}
          </p>
        )}
        {wr.receptions === null && wr.result === "void" && (
          <p>
            Did not play on offense · graded <b>void</b>
          </p>
        )}
      </div>
      <div className="grid gap-6 md:grid-cols-[1fr_2fr]">
        <LineEntry
          path={path}
          wr={wr}
          text={text}
          line={line}
          mistake={typeof read === "string" ? read : null}
          onType={setTyped}
        />
        <Prediction
          answer={own ? data : line === null ? undefined : whatIf.data}
          error={own ? null : whatIf.error}
          waiting={!own && whatIf.isFetching}
          empty={line === null}
        />
      </div>
      <History log={data.game_log} line={line} />
      {data.pre_game && <Averages values={data.pre_game} />}
    </>
  );
}

interface LineEntryProps {
  path: string;
  wr: Receiver;
  text: string;
  line: number | null;
  mistake: string | null;
  onType: (text: string | null) => void;
}

function LineEntry({ path, wr, text, line, mistake, onType }: LineEntryProps) {
  const change = useMutation({
    mutationFn: (body: { line: number } | null) =>
      call<LineChange>(body ? "PUT" : "DELETE", `${path}/line`, body ?? undefined),
    onSuccess: async () => {
      await refreshData();
      onType(null);
    },
  });
  const manual = wr.line_source === "manual";
  const step = (by: number) =>
    onType(String(Math.min(MAX_LINE, Math.max(MIN_LINE, line === null ? 4.5 : line + by))));
  const messages = change.error ? [problem(change.error)] : (change.data?.messages ?? []);
  return (
    <section className="space-y-3">
      <p>
        Active line:{" "}
        {wr.line === null ? (
          <b>none (unpriced)</b>
        ) : (
          <>
            <b>{wr.line}</b> ({manual ? "entered by hand" : wr.line_source})
          </>
        )}
      </p>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (wr.is_open && line !== null) change.mutate({ line });
        }}
      >
        <label htmlFor="line" className="text-sm text-muted">
          Try a line. This does not save it.
        </label>
        <div className="grid grid-cols-[3rem_1fr_3rem] gap-2">
          <button type="button" className="button" aria-label="Lower the line" onClick={() => step(-0.5)}>
            −
          </button>
          <input
            id="line"
            className="control w-full text-center"
            inputMode="decimal"
            autoComplete="off"
            placeholder="For example 4.5"
            value={text}
            aria-invalid={mistake !== null}
            onChange={(event) => onType(event.target.value)}
          />
          <button type="button" className="button" aria-label="Raise the line" onClick={() => step(0.5)}>
            +
          </button>
        </div>
        {mistake && <p className="text-sm text-bad">{mistake}</p>}
        {wr.is_open && (
          <>
            <div className="grid grid-cols-2 gap-2">
              <button
                className="button"
                disabled={change.isPending || line === null || (line === wr.line && manual)}
              >
                {change.isPending ? "Saving…" : "Save line"}
              </button>
              {manual && (
                <button
                  type="button"
                  className="button"
                  disabled={change.isPending}
                  onClick={() => change.mutate(null)}
                >
                  Remove line
                </button>
              )}
            </div>
            <p className="text-sm text-muted">
              A saved line sets the prediction that is graded after the game.
            </p>
          </>
        )}
      </form>
      <Messages list={messages} />
    </section>
  );
}

interface PredictionProps {
  answer: EstimateAnswer | undefined;
  error: unknown;
  waiting: boolean;
  empty: boolean;
}

function Prediction({ answer, error, waiting, empty }: PredictionProps) {
  const card = "space-y-3 rounded-lg border border-edge bg-raised p-4";
  if (error || !answer) {
    return (
      <section className={card}>
        {empty ? <p>Enter a line to see an estimate.</p> : <Waiting error={error} />}
      </section>
    );
  }
  const result = answer.estimate;
  if (!result) {
    return (
      <section className={card}>
        <h2 className="text-lg font-semibold">No estimate</h2>
        <p>{answer.note}</p>
      </section>
    );
  }
  return (
    // Faded while it still shows the line before the one being typed.
    <section className={`${card} ${waiting ? "opacity-60" : ""}`} aria-busy={waiting}>
      <h2 className="text-xl font-semibold">
        <ResultMark result={result.pick === "OVER" ? "over" : "under"}>
          {result.pick} {result.line} receptions
        </ResultMark>
      </h2>
      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Metric label="Calibrated probability" value={percent(result.p_pick)} />
        <Metric label="Confidence" value={result.tier} />
        <Metric label="Worst odds to bet" value={odds(result.worst_odds)} />
        <Metric label="Edge vs. baseline" value={`${signed(100 * result.edge)} pts`} />
      </dl>
      {result.p_push > 0 && (
        <p>
          Chance of exactly {result.line} (push): {percent(result.p_push)}. The probability above
          assumes no push.
        </p>
      )}
      <p className="text-sm">{answer.note}</p>
      <details className="text-sm text-muted">
        <summary className="py-2">What these numbers mean</summary>
        <div className="space-y-2">
          <p>
            <b>Probability:</b> over {percent(result.p_over)}, under {percent(1 - result.p_over)}.
          </p>
          <p>
            <b>Confidence:</b> Confident is 58% or more, Lean is 53% or more, and Toss-up is anything
            lower.
          </p>
          <p>
            <b>Worst odds:</b> the break-even American odds for this pick. At anything worse, the
            odds imply a higher probability than the estimate, and it is only as good as the
            estimate. Break-even for over: {odds(result.worst_odds_over)}, for under:{" "}
            {odds(result.worst_odds_under)}.
          </p>
          <p>
            <b>Edge:</b> the probability minus the baseline, which is how often this WR landed on
            that side in up to 10 previous games, pulled slightly toward 50%. It is not an edge over
            a sportsbook.
          </p>
        </div>
      </details>
    </section>
  );
}

function History({ log, line }: { log: PastGame[]; line: number | null }) {
  const [count, setCount] = useState(10);
  const season = log.at(-1)?.season;
  if (season === undefined) return <p>No earlier games in the data, which starts in 2016.</p>;
  const shown = log.slice(-count);
  const groups: [string, PastGame[]][] = [
    ["last 5", log.slice(-5)],
    ["last 10", log.slice(-10)],
    [`${season} season`, log.filter((game) => game.season === season)],
  ];
  return (
    <>
      <section className="space-y-3">
        <div className="flex items-end justify-between gap-4">
          <h2 className="text-lg font-semibold">Game log</h2>
          <label className="text-sm text-muted">
            Games shown{" "}
            <select className="control" value={count} onChange={(e) => setCount(Number(e.target.value))}>
              {[10, 20, 40].map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
        </div>
        {line !== null && (
          <dl className="grid grid-cols-3 gap-3">
            {groups.map(([name, games]) => (
              <Metric
                key={name}
                label={`Over ${line}, ${name}`}
                value={`${games.filter((game) => game.receptions > line).length} of ${games.length}`}
              />
            ))}
          </dl>
        )}
        <ReceptionChart games={shown} line={line} />
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Last five games</h2>
        <LastFive games={log} />
        <p className="text-sm text-muted">
          Only games before the selected one. Games the WR missed are left out.
        </p>
      </section>
      <details className="rounded-lg border border-edge px-4">
        <summary className="py-3 font-medium">Games as a table</summary>
        <div className="overflow-x-auto pb-3">
          <table className="w-full text-left text-sm whitespace-nowrap tabular-nums">
            <thead className="text-muted">
              <tr>
                {["Game", "Opp.", "Catches", "Targets", "Yards", "Target share", "Snap share"].map((name) => (
                  <th key={name} className="py-1 pr-4 font-normal">
                    {name}
                  </th>
                ))}
                {line !== null && <th className="font-normal">vs. {line}</th>}
              </tr>
            </thead>
            <tbody>
              {shown.toReversed().map((game) => (
                <tr key={`${game.season}-${game.week}`} className="border-t border-edge">
                  <td className="py-2 pr-4">
                    {game.season} W{game.week}
                  </td>
                  <td className="pr-4">{game.matchup}</td>
                  <td className="pr-4">{game.receptions}</td>
                  <td className="pr-4">{game.targets}</td>
                  <td className="pr-4">{game.receiving_yards}</td>
                  <td className="pr-4">{percent(game.target_share)}</td>
                  <td className="pr-4">{percent(game.offense_pct)}</td>
                  {line !== null && (
                    <td>
                      <ResultMark result={resultAt(game, line)} />
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
}

const ROWS: [string, string, "number" | "share"][] = [
  ["Receptions per game", "receptions", "number"],
  ["Targets per game", "targets", "number"],
  ["Catch rate", "catch_rate", "share"],
  ["Share of team targets", "target_share", "share"],
  ["Share of team air yards", "air_yards_share", "share"],
  ["Share of snaps", "snap_share", "share"],
  ["Opponent: catches allowed to WRs", "opp_wr_receptions", "number"],
  ["Opponent: targets allowed to WRs", "opp_wr_targets", "number"],
  ["Opponent: passes faced", "opp_pass_attempts", "number"],
  ["Team: passes per game", "team_pass_attempts", "number"],
];
const WINDOWS = { l3: "Last 3", l5: "Last 5", l10: "Last 10", season: "Season" };

function Averages({ values }: { values: PreGame }) {
  const facts = [
    // Sportsbooks write a favorite's spread with a minus.
    values.team_spread !== null &&
      `Team spread: ${values.team_spread === 0 ? "0" : signed(-values.team_spread, values.team_spread % 1 ? 1 : 0)}`,
    values.total_line !== null && `Game total: ${values.total_line}`,
    values.rest_days !== null && `Days of rest: ${values.rest_days}`,
    "The model does not use the last-5 averages.",
  ].filter(Boolean);
  return (
    <details className="rounded-lg border border-edge px-4">
      <summary className="py-3 font-medium">Pre-game averages behind the estimate</summary>
      <table className="w-full text-left text-sm tabular-nums">
        <thead className="text-muted">
          <tr>
            <th className="py-1 font-normal">Average</th>
            {Object.values(WINDOWS).map((name) => (
              <th key={name} className="pl-2 font-normal">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {ROWS.map(([label, name, kind]) => (
            <tr key={name} className="border-t border-edge">
              <td className="py-2">{label}</td>
              {Object.keys(WINDOWS).map((window) => {
                const value = values.averages[name]?.[window];
                return (
                  <td key={window} className="pl-2">
                    {kind === "share" ? percent(value) : (value?.toFixed(1) ?? "–")}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="py-3 text-sm text-muted">{facts.join(" · ")}</p>
    </details>
  );
}
