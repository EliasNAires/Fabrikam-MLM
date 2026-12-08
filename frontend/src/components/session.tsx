"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { getSession, SessionExpiredError, signOut as endSession } from "@/lib/data";
import { loginUrlWithNext } from "@/lib/navigation";
import type { User } from "@/lib/types";

interface SessionContextValue {
  user: User;
  expired: boolean;
  positionCount?: number;
  setPositionCount?: (count: number | undefined) => void;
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
  const pathname = usePathname();
  const [user, setUser] = useState<User | null>(null);
  const [expired, setExpired] = useState(false);
  const [positionCount, setPositionCount] = useState<number>();

  useEffect(() => {
    let active = true;
    const redirectToLogin = () => {
      const search = typeof window !== "undefined" ? window.location.search : "";
      router.replace(loginUrlWithNext(pathname, search));
    };
    getSession()
      .then((current) => {
        if (!active) return;
        if (current) setUser(current);
        else redirectToLogin();
      })
      .catch(() => {
        if (active) redirectToLogin();
      });
    return () => {
      active = false;
    };
    // Only re-check on mount; pathname is read for initial deep-link preservation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router]);

  const signOut = useCallback(async () => {
    await endSession();
    setPositionCount(undefined);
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
  return (
    <SessionContext.Provider value={{ user, expired, positionCount, setPositionCount, signOut, reportError }}>
      {children}
    </SessionContext.Provider>
  );
}
