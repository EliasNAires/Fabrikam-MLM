/** Validates a post-login redirect target so only same-origin relative paths are allowed. */
export function safeNextPath(raw: string | null | undefined): string {
  if (!raw) return "/";
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.startsWith("/\\") || trimmed.includes("\\")) {
    return "/";
  }
  try {
    const parsed = new URL(trimmed, "https://fabrikam.local");
    if (parsed.origin !== "https://fabrikam.local") return "/";
    if (parsed.pathname === "/login" || parsed.pathname.startsWith("/login/")) return "/";
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return "/";
  }
}

/** Builds `/login` or `/login?next=<encoded>` when redirecting away from a deep link. */
export function loginUrlWithNext(pathname: string | null | undefined, search = ""): string {
  const candidate = safeNextPath(`${pathname ?? "/"}${search}`);
  if (candidate === "/") return "/login";
  return `/login?next=${encodeURIComponent(candidate)}`;
}
