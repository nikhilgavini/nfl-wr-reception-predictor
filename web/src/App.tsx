import { useQuery } from "@tanstack/react-query";
import { Navigate, Route, Routes } from "react-router";
import { session, weeks } from "./api";
import { ReceiverPage } from "./pages/ReceiverPage";
import { SignInPage } from "./pages/SignInPage";
import { TrackRecordPage } from "./pages/TrackRecordPage";
import { WeekPage } from "./pages/WeekPage";
import { TopBar } from "./TopBar";
import { Disclaimer, Waiting } from "./ui";

export function App() {
  const { data, error } = useQuery(session);
  if (!data) {
    return (
      <main className="p-4">
        <Waiting error={error} />
      </main>
    );
  }
  // The address stays the same, so signing in leads to the page that was asked for.
  if (!data.signed_in) return <SignInPage />;
  return (
    <div className="mx-auto max-w-5xl px-4 pb-10">
      <TopBar />
      <main className="space-y-6 py-4">
        <Routes>
          <Route path="/" element={<DefaultWeek />} />
          <Route path="/weeks" element={<DefaultWeek />} />
          <Route path="/weeks/:season/:week" element={<WeekPage />} />
          <Route path="/games/:gameId/receivers/:playerId" element={<ReceiverPage />} />
          <Route path="/track-record" element={<DefaultWeek record />} />
          <Route path="/track-record/:season" element={<TrackRecordPage />} />
          <Route path="*" element={<p>There is no such page.</p>} />
        </Routes>
      </main>
      <footer className="border-t border-edge pt-4">
        <Disclaimer />
      </footer>
    </div>
  );
}

/** Go to the week to show first, or to its season's track record. */
function DefaultWeek({ record = false }: { record?: boolean }) {
  const { data, error } = useQuery(weeks);
  if (!data) return <Waiting error={error} />;
  const { season, week } = data.default;
  return <Navigate replace to={record ? `/track-record/${season}` : `/weeks/${season}/${week}`} />;
}
