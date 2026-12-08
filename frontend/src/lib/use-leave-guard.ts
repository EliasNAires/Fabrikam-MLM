"use client";

import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

export interface LeaveGuardCopy {
  title: string;
  body: string;
  stayLabel: string;
  leaveLabel: string;
}

type GuardTrigger = (proceed: () => void) => void;

let activeGuardTrigger: GuardTrigger | null = null;

/**
 * Wraps imperative leave actions (such as Sign out in AppShell) so an active screen guard
 * can intercept them with LeaveGuardDialog before proceeding.
 */
export function guardNavigation(proceed: () => void): void {
  if (activeGuardTrigger) {
    activeGuardTrigger(proceed);
    return;
  }
  proceed();
}

/**
 * Guards against accidental navigation while `when` is true:
 * - Native `beforeunload` fallback for tab close / reload / typed URLs
 * - Capture-phase link interception for in-app `<Link>` / `<a>` clicks
 * - Active guard registry for imperative actions like Sign out
 * - `popstate` listener that re-pushes the current URL while the dialog is open
 */
export function useLeaveGuard({ when, copy }: { when: boolean; copy: LeaveGuardCopy }) {
  const router = useRouter();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const pendingActionRef = useRef<(() => void) | null>(null);
  const leavingRef = useRef(false);
  const currentUrlRef = useRef<string>("");

  const requestLeave = useCallback((proceed: () => void) => {
    pendingActionRef.current = proceed;
    setOpen(true);
  }, []);

  const stay = useCallback(() => {
    pendingActionRef.current = null;
    setOpen(false);
  }, []);

  const leave = useCallback(() => {
    const proceed = pendingActionRef.current;
    pendingActionRef.current = null;
    leavingRef.current = true;
    activeGuardTrigger = null;
    setOpen(false);
    proceed?.();
  }, []);

  useEffect(() => {
    if (!when) {
      pendingActionRef.current = null;
      leavingRef.current = false;
      return;
    }

    leavingRef.current = false;
    currentUrlRef.current = window.location.href;
    activeGuardTrigger = requestLeave;

    const warnOnUnload = (event: BeforeUnloadEvent) => {
      if (leavingRef.current) return;
      event.preventDefault();
      event.returnValue = "";
    };

    const interceptLinkClick = (event: MouseEvent) => {
      if (leavingRef.current) return;
      if (event.defaultPrevented || event.button !== 0) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = (event.target as Element | null)?.closest("a[href]") as HTMLAnchorElement | null;
      if (!link || link.hasAttribute("download") || link.getAttribute("target") === "_blank") return;
      const href = link.getAttribute("href");
      if (!href || href.startsWith("#")) return;
      // Same-route click does not leave the current screen.
      if (link.origin === window.location.origin && link.pathname === pathname && link.search === window.location.search) {
        return;
      }

      event.preventDefault();
      event.stopPropagation();
      requestLeave(() => {
        if (link.origin === window.location.origin) {
          router.push(`${link.pathname}${link.search}${link.hash}`);
        } else {
          window.location.assign(link.href);
        }
      });
    };

    const interceptPopState = () => {
      if (leavingRef.current) return;
      window.history.pushState(null, "", currentUrlRef.current);
      requestLeave(() => {
        window.history.back();
      });
    };

    window.addEventListener("beforeunload", warnOnUnload);
    document.addEventListener("click", interceptLinkClick, true);
    window.addEventListener("popstate", interceptPopState);

    return () => {
      if (activeGuardTrigger === requestLeave) {
        activeGuardTrigger = null;
      }
      window.removeEventListener("beforeunload", warnOnUnload);
      document.removeEventListener("click", interceptLinkClick, true);
      window.removeEventListener("popstate", interceptPopState);
    };
  }, [when, requestLeave, router, pathname]);

  return { open: when && open, copy, onStay: stay, onLeave: leave };
}
