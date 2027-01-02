import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { call, client, session } from "../api";
import { Disclaimer, Field, Messages, problem } from "../ui";

export function SignInPage() {
  const [password, setPassword] = useState("");
  const signIn = useMutation({
    mutationFn: () => call<{ signed_in: boolean }>("POST", "/login", { password }),
    onSuccess: (answer) => client.setQueryData(session.queryKey, answer),
  });
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center gap-4 p-4">
      <h1 className="text-2xl font-semibold">WR Reception O/U</h1>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          signIn.mutate();
        }}
      >
        <Field label="Password">
          <input
            className="control"
            type="password"
            autoComplete="current-password"
            autoFocus
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </Field>
        <button className="button w-full" disabled={signIn.isPending}>
          {signIn.isPending ? "Signing in…" : "Sign in"}
        </button>
        <Messages list={signIn.error ? [problem(signIn.error)] : []} />
      </form>
      <Disclaimer />
    </main>
  );
}
