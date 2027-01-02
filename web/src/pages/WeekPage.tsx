import { useMutation, useQuery } from "@tanstack/react-query";
import { useRef } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { call, refreshData, receiverPath, weekReceivers, weeks, type LineChange, type Receiver } from "../api";
import { catches, eastern, percent, SORTS, sortReceivers, type Result, type Sort } from "../format";
import { Field, Messages, problem, ResultMark, Waiting } from "../ui";

export function WeekPage() {
  const params = useParams();
  const [season, week] = [Number(params.season), Number(params.week)];
  const navigate = useNavigate();
  const list = useQuery(weeks);
  const board = useQuery(weekReceivers(season, week));
  // The filters are in the address, so Back returns to the same list.
  const [filters, setFilters] = useSearchParams();
  const set = (changes: Record<string, string>) =>
    setFilters(
      (old) => {
        for (const [name, value] of Object.entries(changes)) {
          if (value) old.set(name, value);
          else old.delete(name);
        }
        return old;
      },
      { replace: true },
    );

  if (!list.data) return <Waiting error={list.error} />;
  const all = list.data.weeks;
  const seasons = [...new Set(all.map((item) => item.season))].reverse();
  const open = (toSeason: number, toWeek: number) => {
    // A kickoff belongs to one week; the other filters still make sense in the next.
    const kept = new URLSearchParams(filters);
    kept.delete("kickoff");
    void navigate({ pathname: `/weeks/${toSeason}/${toWeek}`, search: kept.toString() });
  };
  const openSeason = (chosen: number) => {
    const first = list.data.default;
    const last = all.findLast((item) => item.season === chosen);
    open(chosen, chosen === first.season ? first.week : (last?.week ?? 1));
  };

  const wrs = board.data ?? [];
  const team = filters.get("team") ?? "";
  const kickoff = filters.get("kickoff") ?? "";
  const name = filters.get("name") ?? "";
  const sort = SORTS.find((item) => item === filters.get("sort")) ?? "chance";
  const descending = (filters.get("dir") ?? (sort === "chance" ? "desc" : "asc")) === "desc";
  const teams = [...new Set(wrs.map((wr) => wr.team))].sort();
  const kickoffs = [...new Set(wrs.map((wr) => wr.kickoff_utc))].sort();
  const shown = sortReceivers(
    wrs.filter(
      (wr) =>
        (!team || wr.team === team) &&
        (!kickoff || wr.kickoff_utc === kickoff) &&
        wr.name.toLowerCase().includes(name.trim().toLowerCase()),
    ),
    sort,
    descending,
  );

  return (
    <>
      <h1 className="sr-only">Receivers of the week</h1>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Field label="Season">
          <select className="control" value={season} onChange={(e) => openSeason(Number(e.target.value))}>
            {seasons.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </Field>
        <Field label="Week">
          <select className="control" value={week} onChange={(e) => open(season, Number(e.target.value))}>
            {all
              .filter((item) => item.season === season)
              .map((item) => (
                <option key={item.week} value={item.week}>
                  {item.name}
                </option>
              ))}
          </select>
        </Field>
        <Field label="Team">
          <select className="control" value={team} onChange={(e) => set({ team: e.target.value })}>
            <option value="">All teams</option>
            {teams.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </Field>
        <Field label="Kickoff">
          <select className="control" value={kickoff} onChange={(e) => set({ kickoff: e.target.value })}>
            <option value="">All games</option>
            {kickoffs.map((item) => (
              <option key={item} value={item}>
                {eastern(item)}
              </option>
            ))}
          </select>
        </Field>
        <div className="col-span-2 grid md:col-span-1">
          <Field label="Name">
            <input
              className="control w-full"
              type="search"
              placeholder="Type a name"
              value={name}
              onChange={(e) => set({ name: e.target.value })}
            />
          </Field>
        </div>
      </div>
      {!board.data ? (
        <Waiting error={board.error} />
      ) : shown.length ? (
        <Board
          wrs={shown}
          sort={sort}
          descending={descending}
          onSort={(next, down) => set({ sort: next, dir: down ? "desc" : "asc" })}
        />
      ) : (
        <p>No wide receivers match these filters.</p>
      )}
      <Upload />
    </>
  );
}

interface BoardProps {
  wrs: Receiver[];
  sort: Sort;
  descending: boolean;
  onSort: (sort: Sort, descending: boolean) => void;
}

function Board({ wrs, sort, descending, onSort }: BoardProps) {
  const { pathname, search } = useLocation();
  const heading = (key: Sort, label: string, className = "") => (
    <th
      className={`font-normal ${className}`}
      aria-sort={sort !== key ? undefined : descending ? "descending" : "ascending"}
    >
      <button
        className="min-h-11 whitespace-nowrap"
        onClick={() => onSort(key, sort === key ? !descending : key === "chance" || key === "line")}
      >
        {label}
        <span aria-hidden>{sort !== key ? "" : descending ? " ↓" : " ↑"}</span>
      </button>
    </th>
  );
  return (
    <section>
      <p className="text-sm text-muted">
        {wrs.length} receivers, {wrs.filter((wr) => wr.line !== null).length} with a line
      </p>
      <table className="w-full text-left">
        <thead className="border-b border-edge text-sm text-muted">
          <tr>
            {heading("name", "Receiver")}
            {heading("kickoff", "Kickoff", "hidden md:table-cell")}
            {heading("line", "Line", "pr-2")}
            {heading("pick", "Pick", "pr-2")}
            {heading("chance", "Chance")}
          </tr>
        </thead>
        <tbody>
          {wrs.map((wr) => (
            // The link covers its whole row, which makes an easy target for a thumb.
            <tr
              key={`${wr.game_id} ${wr.player_id}`}
              className="relative border-b border-edge hover:bg-raised"
            >
              <td className="py-2 pr-2">
                <Link
                  to={receiverPath(wr.game_id, wr.player_id)}
                  state={{ from: pathname + search }}
                  className="font-medium after:absolute after:inset-0"
                >
                  {wr.name}
                </Link>
                <div className="text-sm text-muted">
                  {wr.team} {wr.matchup}
                  <span className="md:hidden"> · {eastern(wr.kickoff_utc)}</span>
                </div>
                <Outcome wr={wr} />
              </td>
              <td className="hidden pr-2 text-sm md:table-cell">{eastern(wr.kickoff_utc)}</td>
              {wr.line === null ? (
                <td colSpan={3} className="text-sm text-muted">
                  unpriced
                </td>
              ) : (
                <>
                  <td className="pr-2 tabular-nums">{wr.line}</td>
                  {wr.prediction ? (
                    <>
                      <td className="pr-2">
                        <ResultMark result={wr.prediction.pick === "OVER" ? "over" : "under"}>
                          {wr.prediction.pick}
                        </ResultMark>
                      </td>
                      <td className="tabular-nums">
                        {percent(wr.prediction.p_pick)}
                        <div className="text-sm text-muted">{wr.prediction.tier}</div>
                      </td>
                    </>
                  ) : (
                    <td colSpan={2} className="text-sm text-muted">
                      no estimate
                    </td>
                  )}
                </>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** The final result, if the game has one. */
function Outcome({ wr }: { wr: Receiver }) {
  if (wr.result === "void") return <div className="text-sm">Did not play · void</div>;
  if (wr.receptions === null) return null;
  return (
    <div className="text-sm">
      {catches(wr.receptions)}
      {wr.result && (
        <>
          {" · "}
          <ResultMark result={wr.result satisfies Result} />
        </>
      )}
      {wr.hit !== null && (wr.hit ? " · pick was right" : " · pick was wrong")}
    </div>
  );
}

function Upload() {
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: (file: File) => call<LineChange>("POST", "/lines/import", file),
    onSuccess: () => {
      if (input.current) input.current.value = "";
      return refreshData();
    },
  });
  const messages = upload.error ? [problem(upload.error)] : (upload.data?.messages ?? []);
  return (
    <details className="rounded-lg border border-edge px-4">
      <summary className="py-3 font-medium">Upload lines from a CSV file</summary>
      <form
        className="space-y-3 pb-4"
        onSubmit={(event) => {
          event.preventDefault();
          const file = input.current?.files?.[0];
          if (file) upload.mutate(file);
        }}
      >
        <p className="text-sm text-muted">
          Required columns: season, week, player, line. Optional: team, player_id, book_or_source.
          Lines you enter by hand take priority over uploaded ones.
        </p>
        <input ref={input} className="control w-full py-2" type="file" accept=".csv,text/csv" aria-label="CSV file" required />
        <button className="button" disabled={upload.isPending}>
          {upload.isPending ? "Importing…" : "Import lines"}
        </button>
        <Messages list={messages} />
      </form>
    </details>
  );
}
