import createClient from "openapi-fetch";
import type { paths } from "./api-types";

const baseUrl =
  typeof window !== "undefined" && window.location.origin !== "null"
    ? window.location.origin
    : "http://localhost";

export const api = createClient<paths>({
  baseUrl,
  credentials: "include",
  fetch: (request) => globalThis.fetch(request),
});
