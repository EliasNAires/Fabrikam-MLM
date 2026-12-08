"use client";

import { Loader2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Brand } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { signIn } from "@/lib/data";
import { safeNextPath } from "@/lib/navigation";
import { useDocumentTitle } from "@/lib/use-document-title";
import { cn } from "@/lib/utils";

/** Screen 00. One generic error for a wrong email or password (no account enumeration). */
export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}

function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useDocumentTitle("Sign in");

  return (
    <main className="flex min-h-screen items-center justify-center bg-muted px-4">
      <form
        className="w-full max-w-[400px] rounded-lg border bg-card p-8 shadow-sm"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          try {
            const user = await signIn(email, password);
            if (user) {
              router.replace(safeNextPath(searchParams.get("next")));
            } else {
              setError("That email and password don't match. Try again.");
            }
          } catch (err) {
            if (err instanceof TypeError) {
              setError("Couldn't reach the server. Try again.");
            } else {
              setError(err instanceof Error ? err.message : "Couldn't sign in. Try again.");
            }
          } finally {
            setBusy(false);
          }
        }}
      >
        <Brand />
        <h1 className="mt-6 text-lg font-semibold">Sign in</h1>
        <p className="mt-1 text-[13px] text-muted-foreground">Use your Fabrikam account.</p>

        <div className="mt-5 space-y-1.5">
          <Label htmlFor="email" className="text-[13px]">
            Email
          </Label>
          <Input
            id="email"
            type="email"
            autoComplete="username"
            required
            aria-invalid={error !== null || undefined}
            className={cn(error && "border-destructive")}
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              setError(null);
            }}
          />
        </div>
        <div className="mt-4 space-y-1.5">
          <Label htmlFor="password" className="text-[13px]">
            Password
          </Label>
          <Input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            aria-invalid={error !== null || undefined}
            aria-describedby="sign-in-error"
            className={cn(error && "border-destructive")}
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              setError(null);
            }}
          />
        </div>

        <div id="sign-in-error" aria-live="polite" className="mt-2 min-h-8 text-xs leading-4 text-danger">
          {error && <span role="alert">{error}</span>}
        </div>

        <Button type="submit" className="mt-2 w-full" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />}
          Sign in
        </Button>
        <p className="mt-5 text-center text-xs text-muted-foreground">Candidate data is confidential. Access is logged.</p>
      </form>
    </main>
  );
}
