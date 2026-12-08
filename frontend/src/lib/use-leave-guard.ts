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
 * - Capture-phase `popstate` listener that stops Next's bubble-phase listener and restores
 *   the guarded history state + URL while the confirmation dialog is open
 */
export function useLeaveGuard({
  when,
  copy,
  onOpen,
}: {
  when: boolean;
  copy: LeaveGuardCopy;
  /** Optional hook called right before the dialog opens (e.g. close an open sheet so dialogs never stack). */
  onOpen?: () => void;
}) {
  const router = useRouter();
  const routerRef = useRef(router);
  useEffect(() => {
    routerRef.current = router;
  }, [router]);
  const pathname = usePathname();
  const [pendingAction, setPendingAction] = useState<(() => void) | null>(null);
  const leavingRef = useRef(false);
  const guardedUrlRef = useRef<string>("");
  const guardedHistoryStateRef = useRef<unknown>(null);
  const onOpenRef = useRef(onOpen);
  useEffect(() => {
    onOpenRef.current = onOpen;
  }, [onOpen]);

  const requestLeave = useCallback((proceed: () => void) => {
    onOpenRef.current?.();
    setPendingAction(() => proceed);
  }, []);

  const stay = useCallback(() => {
    setPendingAction(null);
  }, []);

  const leave = useCallback(() => {
    const proceed = pendingAction;
    setPendingAction(null);
    if (!proceed) return;
    leavingRef.current = true;
    activeGuardTrigger = null;
    proceed();
  }, [pendingAction]);

  useEffect(() => {
    if (!when) {
      leavingRef.current = false;
      return;
    }

    leavingRef.current = false;
    guardedUrlRef.current = window.location.href;
    guardedHistoryStateRef.current = window.history.state;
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
      if (
        link.origin === window.location.origin &&
        link.pathname === pathname &&
        link.search === window.location.search
      ) {
        return;
      }

      event.preventDefault();
      event.stopPropagation();
      requestLeave(() => {
        if (link.origin === window.location.origin) {
          routerRef.current.push(`${link.pathname}${link.search}${link.hash}`);
        } else {
          window.location.assign(link.href);
        }
      });
    };

    // Capture phase runs before Next.js App Router's bubble-phase popstate listener,
    // keeping the guarded screen mounted while the user decides.
    const interceptPopState = (event: PopStateEvent) => {
      if (leavingRef.current) return;
      event.stopImmediatePropagation();
      window.history.pushState(guardedHistoryStateRef.current, "", guardedUrlRef.current);
      requestLeave(() => {
        window.history.back();
      });
    };

    window.addEventListener("beforeunload", warnOnUnload);
    document.addEventListener("click", interceptLinkClick, true);
    window.addEventListener("popstate", interceptPopState, true);

    return () => {
      if (activeGuardTrigger === requestLeave) {
        activeGuardTrigger = null;
      }
      window.removeEventListener("beforeunload", warnOnUnload);
      document.removeEventListener("click", interceptLinkClick, true);
      window.removeEventListener("popstate", interceptPopState, true);
      setPendingAction(null);
    };
  }, [when, requestLeave, pathname]);

  return { open: when && pendingAction !== null, copy, onStay: stay, onLeave: leave };
}
