import { QueryClient, queryOptions } from "@tanstack/react-query";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type Estimate = Schemas["Estimate"];
export type EstimateAnswer = Schemas["EstimateAnswer"];
export type LineChange = Schemas["LineChange"];
export type PastGame = Schemas["PastGameItem"];
export type PreGame = Schemas["PreGame"];
export type Receiver = Schemas["ReceiverItem"];
export type ReceiverDetail = Schemas["ReceiverDetail"];
export type Status = Schemas["Status"];
export type TrackRecord = Schemas["TrackRecord"];
export type Update = Schemas["Update"];
export type UserMessage = Schemas["UserMessage"];
export type Weeks = Schemas["Weeks"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Call the API. Every failure becomes an `ApiError` with a sentence to show. */
export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const file = body instanceof Blob;
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": file ? "text/csv" : "application/json" },
      body: body === undefined ? undefined : file ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The app cannot be reached. Check that you are on the home network.");
  }
  const answer = await response.json().catch(() => null);
  if (!response.ok) {
    // The session ran out, or the password changed: show the sign-in page.
    if (response.status === 401 && path !== "/login") {
      client.setQueryData(session.queryKey, { signed_in: false });
    }
    throw new ApiError(response.status, answer?.detail ?? `The app failed (${response.status}).`);
  }
  return answer as T;
}

const get = <T>(path: string) => call<T>("GET", path);

export const client = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      // An answer such as 404 will not change on a second try.
      retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status >= 400),
    },
  },
});

/** Load everything again except the session, after a line or an update changed the data. */
export function refreshData() {
  return client.invalidateQueries({ predicate: (query) => query.queryKey[0] === "data" });
}

export const session = queryOptions({
  queryKey: ["session"],
  queryFn: () => get<Schemas["Session"]>("/session"),
});
export const status = queryOptions({
  queryKey: ["status"],
  queryFn: () => get<Status>("/status"),
  refetchInterval: 60_000,
});
export const currentUpdate = queryOptions({
  queryKey: ["update"],
  queryFn: () => get<Update | null>("/updates/current"),
  refetchInterval: (query) => (query.state.data?.state === "running" ? 1_500 : 60_000),
});
export const weeks = queryOptions({
  queryKey: ["data", "weeks"],
  queryFn: () => get<Weeks>("/weeks"),
});
export const weekReceivers = (season: number, week: number) =>
  queryOptions({
    queryKey: ["data", "week", season, week],
    queryFn: () => get<Receiver[]>(`/weeks/${season}/${week}/receivers`),
  });
export const receiverPath = (gameId: string, playerId: string) =>
  `/games/${encodeURIComponent(gameId)}/receivers/${encodeURIComponent(playerId)}`;
export const receiver = (path: string) =>
  queryOptions({
    queryKey: ["data", "receiver", path],
    queryFn: () => get<ReceiverDetail>(path),
  });
export const estimate = (path: string, line: number | null) =>
  queryOptions({
    queryKey: ["data", "estimate", path, line],
    queryFn: () => get<EstimateAnswer>(`${path}/estimate?line=${line}`),
    enabled: line !== null,
  });
export const trackRecord = (season: number) =>
  queryOptions({
    queryKey: ["data", "track-record", season],
    queryFn: () => get<TrackRecord>(`/track-record/${season}`),
  });
