import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { NavLink } from "react-router";
import { call, client, currentUpdate, refreshData, session, status, type Status, type Update } from "./api";
import { eastern, plural } from "./format";
import { Messages, problem } from "./ui";

const BADGES: Record<Status["level"], [string, string]> = {
  good: ["✓", "text-good"],
  warning: ["!", "text-warning"],
  bad: ["✕", "text-bad"],
  idle: ["☾", "text-muted"],
};
const link = ({ isActive }: { isActive: boolean }) =>
  `flex min-h-11 items-center border-b-2 ${isActive ? "border-accent font-semibold" : "border-transparent text-muted"}`;

export function TopBar() {
  const sync = useQuery(status);
  const update = useQuery(currentUpdate);
  const start = useMutation({
    mutationFn: () => call<Update>("POST", "/updates"),
    onSuccess: (started) => client.setQueryData(currentUpdate.queryKey, started),
  });
  const signOut = useMutation({
    mutationFn: () => call("POST", "/logout"),
    onSuccess: () => {
      client.setQueryData(session.queryKey, { signed_in: false });
      // Not clear(), which would cut the page off from the session as well.
      client.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
    },
  });
  const running = start.isPending || update.data?.state === "running";

  // Scheduled updates and other devices change the data too, and this is how a page finds out.
  const version = sync.data && `${sync.data.last_sync} ${sync.data.last_scored}`;
  const seen = useRef(version);
  useEffect(() => {
    if (seen.current && version && seen.current !== version) void refreshData();
    seen.current = version;
  }, [version]);
  const finished = update.data?.finished_at;
  useEffect(() => {
    if (finished) {
      void client.invalidateQueries({ queryKey: status.queryKey });
      void refreshData();
    }
  }, [finished]);

  const badge = sync.data && BADGES[sync.data.level];
  const problems = [start.error, signOut.error, sync.error].filter(Boolean).slice(0, 1);
  return (
    <header className="space-y-2 border-b border-edge pt-3">
      <div className="flex items-center justify-between gap-3">
        <p className="text-lg font-semibold">WR Reception O/U</p>
        <button className="button" disabled={running} onClick={() => start.mutate()}>
          {running ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      {sync.data && badge && (
        <details className="text-sm">
          <summary>
            <span className={`font-semibold ${badge[1]}`}>
              <span aria-hidden>{badge[0]}</span> {sync.data.label}
            </span>
            {sync.data.messages.length > 0 && (
              <span className="text-muted"> · {plural(sync.data.messages.length, "message")}</span>
            )}
          </summary>
          <div className="space-y-1 py-2 text-muted">
            <p>{sync.data.detail}</p>
            <p>nflverse data: {sync.data.last_sync ? eastern(sync.data.last_sync) : "never"}</p>
            <p>Predictions: {sync.data.last_scored ? eastern(sync.data.last_scored) : "never"}</p>
            {sync.data.messages.map((message) => (
              <p key={message} className="wrap-anywhere">
                {message}
              </p>
            ))}
          </div>
        </details>
      )}
      <Messages list={problems.map(problem)} />
      <UpdateResult update={update.data} />
      <nav className="flex gap-6">
        <NavLink to="/weeks" className={link}>
          Week
        </NavLink>
        <NavLink to="/track-record" className={link}>
          Track record
        </NavLink>
        <button className="ml-auto min-h-11 text-sm text-muted" onClick={() => signOut.mutate()}>
          Sign out
        </button>
      </nav>
    </header>
  );
}

/** Say how an update ended if it was not a plain success. */
function UpdateResult({ update }: { update: Update | null | undefined }) {
  if (!update || update.state === "running" || update.state === "success") return null;
  const level = update.state === "failed" ? "error" : update.state === "partial" ? "warning" : "info";
  const text = update.messages.join(" ") || `The last update ended as: ${update.state}.`;
  return <Messages list={[{ level, text }]} />;
}
