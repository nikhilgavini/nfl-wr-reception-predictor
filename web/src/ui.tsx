import type { ReactNode } from "react";
import type { UserMessage } from "./api";
import { DISCLAIMER, MARKERS, type Result } from "./format";

const TONES: Record<UserMessage["level"], [string, string]> = {
  success: ["✓", "text-good"],
  info: ["i", "text-accent"],
  warning: ["!", "text-warning"],
  error: ["✕", "text-bad"],
};

export function Messages({ list }: { list: UserMessage[] }) {
  return (
    <div role="status" className="space-y-2 empty:hidden">
      {list.map((message, index) => (
        <p key={index} className="flex gap-2 rounded-lg border border-edge bg-raised p-3 text-sm">
          <b aria-hidden className={TONES[message.level][1]}>
            {TONES[message.level][0]}
          </b>
          <span className="min-w-0 wrap-anywhere">{message.text}</span>
        </p>
      ))}
    </div>
  );
}

export const problem = (error: unknown): UserMessage => ({
  level: "error",
  text: error instanceof Error ? error.message : "Something went wrong.",
});

/** What to show while a page's data is missing. */
export function Waiting({ error }: { error: unknown }) {
  return error ? <Messages list={[problem(error)]} /> : <p className="text-muted">Loading…</p>;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-sm text-muted">
      {label}
      {children}
    </label>
  );
}

export function Metric({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="text-2xl font-semibold">{value}</dd>
    </div>
  );
}

/** An arrow in the result's color with its name in plain ink. */
export function ResultMark({ result, children }: { result: Result; children?: ReactNode }) {
  const color = { over: "text-over", under: "text-under", push: "text-muted" }[result];
  return (
    <span className="whitespace-nowrap">
      <span aria-hidden className={color}>
        {MARKERS[result]}
      </span>{" "}
      {children ?? result}
    </span>
  );
}

export const Disclaimer = () => <p className="text-sm text-muted">{DISCLAIMER}</p>;
