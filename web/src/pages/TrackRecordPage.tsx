import { useQuery } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router";
import { trackRecord, weeks, type TrackRecord } from "../api";
import { percent, plural } from "../format";
import { Field, Messages, Metric, ResultMark, Waiting } from "../ui";

export function TrackRecordPage() {
  const season = Number(useParams().season);
  const navigate = useNavigate();
  const list = useQuery(weeks);
  const record = useQuery(trackRecord(season));
  const seasons = [...new Set(list.data?.weeks.map((item) => item.season))].reverse();
  return (
    <>
      <div className="flex items-end justify-between gap-4">
        <h1 className="text-xl font-semibold">Graded predictions, {season}</h1>
        <Field label="Season">
          <select
            className="control"
            value={season}
            onChange={(e) => void navigate(`/track-record/${e.target.value}`)}
          >
            {seasons.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </Field>
      </div>
      {record.data ? <Record record={record.data} /> : <Waiting error={record.error} />}
    </>
  );
}

function Record({ record }: { record: TrackRecord }) {
  const { metrics, graded, backtest } = record;
  return (
    <>
      {graded.length === 0 && (
        <p>Nothing graded yet. Predictions with a saved line are graded once the game is final.</p>
      )}
      {metrics.games > 0 && (
        <section className="space-y-3">
          <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Metric label={`Hit rate (${plural(metrics.games, "game")})`} value={percent(metrics.hit_rate)} />
            <Metric
              label={`Confident picks (${plural(metrics.confident, "game")})`}
              value={percent(metrics.confident_hit_rate)}
            />
            <Metric label="Brier score" value={metrics.brier?.toFixed(3) ?? "–"} />
            <Metric label="Log loss" value={metrics.log_loss?.toFixed(3) ?? "–"} />
          </dl>
          <p className="text-sm text-muted">
            For the Brier score and log loss, lower is better. Guessing 50/50 gives 0.250 and 0.693.
            Always picking the under would have hit {percent(metrics.under_rate)}.
            {metrics.games < 100 && " With fewer than 100 games these numbers are mostly luck."}
          </p>
        </section>
      )}
      {graded.length > 0 && (
        <section>
          <p className="text-sm text-muted">
            Left out of the metrics: {plural(metrics.pushes, "push", "pushes")},{" "}
            {plural(metrics.voids, "void")}.
          </p>
          <table className="w-full text-left">
            <thead className="border-b border-edge text-sm text-muted">
              <tr>
                <th className="py-2 font-normal">Receiver</th>
                <th className="font-normal">Pick</th>
                <th className="pr-3 font-normal">P(over)</th>
                <th className="font-normal">Result</th>
              </tr>
            </thead>
            <tbody>
              {graded.map((pick, index) => (
                <tr key={index} className="border-b border-edge">
                  <td className="py-2 pr-2">
                    <div className="font-medium">{pick.name}</div>
                    <div className="text-sm text-muted">
                      Week {pick.week}, {pick.team} vs. {pick.opponent} · {pick.book_or_source}
                    </div>
                  </td>
                  <td className="pr-2">
                    <ResultMark result={pick.pick === "OVER" ? "over" : "under"}>
                      {pick.pick} {pick.line}
                    </ResultMark>
                  </td>
                  <td className="pr-3 tabular-nums">{percent(pick.p_over)}</td>
                  <td className="whitespace-nowrap">
                    {pick.result === "void" ? "void" : `${pick.receptions} · ${pick.result}`}
                    {pick.hit !== null && (
                      <div className={`text-sm ${pick.hit ? "text-good" : "text-bad"}`}>
                        {pick.hit ? "✓ right" : "✕ wrong"}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {record.model_problem && (
        <Messages list={[{ level: "warning", text: `No model details: ${record.model_problem}.` }]} />
      )}
      {backtest && (
        <section className="space-y-2">
          <h2 className="text-lg font-semibold">Backtest on past seasons</h2>
          <p>
            Over {backtest.games.toLocaleString("en-US")} WR games since 2023, confident picks were
            right {percent(backtest.confident_hit_rate, 1)} of the time. Always picking the under
            would have been right {percent(backtest.under_rate, 1)} of the time. The lines were
            generated from each WR's average, not taken from sportsbooks, so this says nothing about
            beating one.
          </p>
        </section>
      )}
    </>
  );
}
