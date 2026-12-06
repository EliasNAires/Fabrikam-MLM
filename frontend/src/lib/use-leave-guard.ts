import { useEffect } from "react";

/**
 * While `active` (session-only uploads in progress or undecided, or an open template
 * draft), asks before the user leaves: the browser prompt on close/reload, and a confirm
 * on in-app links (the App Router has no navigation-blocking API).
 */
export function useLeaveGuard(active: boolean, message: string) {
  useEffect(() => {
    if (!active) return;

    const warnOnUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = ""; // Required by some browsers to show the prompt.
    };

    // Capture phase runs before Next's <Link> handler, so cancelling here stops the navigation.
    const confirmLinkClick = (event: MouseEvent) => {
      const link = (event.target as Element | null)?.closest("a[href]");
      if (!link || link.hasAttribute("download") || link.getAttribute("target") === "_blank") return;
      if (!window.confirm(message)) {
        event.preventDefault();
        event.stopPropagation();
      }
    };

    window.addEventListener("beforeunload", warnOnUnload);
    document.addEventListener("click", confirmLinkClick, true);
    return () => {
      window.removeEventListener("beforeunload", warnOnUnload);
      document.removeEventListener("click", confirmLinkClick, true);
    };
  }, [active, message]);
}
