import { useEffect } from "react";

const DEFAULT_TITLE = "Fabrikam · Candidate reports";

/** Updates the browser tab title for the active client route. */
export function useDocumentTitle(title: string | null | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · Fabrikam` : DEFAULT_TITLE;
  }, [title]);
}
