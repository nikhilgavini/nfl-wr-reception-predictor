import { useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, LabelList, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip,
  XAxis, YAxis,
} from "recharts";
import type { PastGame } from "./api";
import { catches, MARKERS, percent, resultAt } from "./format";

const MUTED = { fill: "var(--muted)", fontSize: 11 };
const MIN_LABEL = 46; // pixels one game's label needs

interface Point {
  key: string;
  game: PastGame;
  mark: string;
  color: string;
}

interface TickProps {
  x?: number | string;
  y?: number | string;
  payload?: { value: string };
}

/** The week and year, which keeps Week 3 of two seasons apart, over the opponent. */
function gameTick(points: Point[]) {
  return ({ x, y, payload }: TickProps) => {
    const game = points.find((point) => point.key === payload?.value)?.game;
    return (
      <text x={x} y={Number(y) + 8} textAnchor="middle" {...MUTED}>
        <tspan x={x}>{game && `W${game.week} '${game.season % 100}`}</tspan>
        <tspan x={x} dy={13}>
          {game?.matchup}
        </tspan>
      </text>
    );
  };
}

function GameTip({ active, payload }: { active?: boolean; payload?: readonly { payload?: Point }[] }) {
  const game = payload?.[0]?.payload?.game;
  if (!active || !game) return null;
  return (
    <div className="rounded-lg border border-edge bg-surface p-2 text-sm">
      <p className="text-muted">
        Week {game.week}, {game.season} {game.matchup}
      </p>
      <p>
        <b>{catches(game.receptions)}</b> on {game.targets} targets
      </p>
      <p>
        {game.receiving_yards} yards, {percent(game.target_share)} of team targets
      </p>
    </div>
  );
}

const toPoints = (games: PastGame[], line: number | null): Point[] =>
  games.map((game) => {
    const result = line === null ? null : resultAt(game, line);
    return {
      key: `${game.season}-${game.week}`,
      game,
      mark: result ? MARKERS[result] : "",
      color: `var(--${result ?? "over"})`,
    };
  });

/** Receptions per game, colored by the result against `line` if there is one. */
export function ReceptionChart({ games, line }: { games: PastGame[]; line: number | null }) {
  const [width, setWidth] = useState(340);
  const points = toPoints(games, line);
  const step = Math.max(1, Math.ceil((games.length * MIN_LABEL) / (width - 30)));
  const top = Math.ceil(Math.max(line ?? 0, ...games.map((game) => game.receptions)) * 1.1 + 0.5);
  return (
    <figure aria-label="Receptions in each earlier game, compared with the line">
      {line !== null && (
        <figcaption className="flex flex-wrap gap-x-4 text-sm">
          {(["over", "under", "push"] as const).map((result) => (
            <span key={result}>
              <span aria-hidden style={{ color: `var(--${result})` }}>
                ■
              </span>{" "}
              {MARKERS[result]} {result}
            </span>
          ))}
          <span className="text-muted">┄ line {line}</span>
        </figcaption>
      )}
      <ResponsiveContainer width="100%" height={280} onResize={setWidth}>
        <BarChart data={points} margin={{ top: 16, right: 18, bottom: 16, left: 0 }} accessibilityLayer>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis
            dataKey="key"
            // Counted from the right, so the latest game always has a label.
            ticks={points.filter((_, i) => (points.length - 1 - i) % step === 0).map((point) => point.key)}
            interval={0}
            tick={gameTick(points)}
            tickLine={false}
            stroke="var(--grid)"
          />
          <YAxis width={24} domain={[0, top]} allowDecimals={false} tick={MUTED} tickLine={false} axisLine={false} />
          <Tooltip content={<GameTip />} cursor={{ fill: "var(--raised)" }} />
          {/* One pixel at least, because a bar without height loses its arrow. */}
          <Bar dataKey="game.receptions" maxBarSize={24} minPointSize={1} radius={[4, 4, 0, 0]} isAnimationActive={false}>
            {points.map((point) => (
              <Cell key={point.key} fill={point.color} />
            ))}
            <LabelList dataKey="mark" position="top" {...MUTED} />
          </Bar>
          {line !== null && (
            <ReferenceLine y={line} stroke="var(--muted)" strokeWidth={1.5} strokeDasharray="6 4" />
          )}
        </BarChart>
      </ResponsiveContainer>
    </figure>
  );
}

const PANELS = [
  ["Targets", "game.targets"],
  ["Catches", "game.receptions"],
  ["Share of team targets", "game.target_share"],
] as const;

/** Targets, catches and target share in the last five games. */
export function LastFive({ games }: { games: PastGame[] }) {
  const points = toPoints(games.slice(-5), null);
  return (
    <div className="grid gap-4 sm:grid-cols-3">
      {PANELS.map(([title, key]) => (
        <figure key={key} aria-label={`${title} in the last five games`}>
          <figcaption className="text-sm">{title}</figcaption>
          <ResponsiveContainer width="100%" height={150}>
            <LineChart data={points} margin={{ top: 10, right: 24, bottom: 16, left: 0 }} accessibilityLayer>
              <CartesianGrid vertical={false} stroke="var(--grid)" />
              <XAxis dataKey="key" interval={0} tick={gameTick(points)} tickLine={false} stroke="var(--grid)" padding={{ left: 16 }} />
              <YAxis
                width={36}
                domain={[0, "auto"]}
                tickCount={4}
                allowDecimals={key === "game.target_share"}
                tickFormatter={key === "game.target_share" ? (value: number) => percent(value) : undefined}
                tick={MUTED}
                tickLine={false}
                axisLine={false}
              />
              <Tooltip content={<GameTip />} cursor={{ stroke: "var(--edge)" }} />
              <Line
                dataKey={key}
                stroke="var(--over)"
                strokeWidth={2}
                dot={{ r: 4.5, fill: "var(--over)", stroke: "var(--surface)", strokeWidth: 2 }}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </figure>
      ))}
    </div>
  );
}
