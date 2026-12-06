"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { getSession, SessionExpiredError, signOut as endSession } from "@/lib/data";
import type { User } from "@/lib/types";

interface SessionContextValue {
  user: User;
  expired: boolean;
  signOut: () => Promise<void>;
  /**
   * Call with any error from lib/data. A 401 switches the screen to the
   * "Session expired" prompt; anything else comes back as a message to show inline.
   */
  reportError: (error: unknown) => string;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside <SessionProvider>");
  return value;
}

/** Loads the signed-in user; sends anonymous visitors to Sign in. */
export function SessionProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [expired, setExpired] = useState(false);

  useEffect(() => {
    let active = true;
    getSession()
      .then((current) => {
        if (!active) return;
        if (current) setUser(current);
        else router.replace("/login");
      })
      .catch(() => {
        if (active) router.replace("/login");
      });
    return () => {
      active = false;
    };
  }, [router]);

  const signOut = useCallback(async () => {
    await endSession();
    router.replace("/login");
  }, [router]);

  const reportError = useCallback((error: unknown) => {
    if (error instanceof SessionExpiredError) {
      setExpired(true);
      return "Your session expired.";
    }
    return error instanceof Error ? error.message : "Something went wrong. Try again.";
  }, []);

  if (!user) return null;
  return <SessionContext.Provider value={{ user, expired, signOut, reportError }}>{children}</SessionContext.Provider>;
}
