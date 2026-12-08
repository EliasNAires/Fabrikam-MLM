import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.fn();
const routerMock = { replace: replaceMock, push: vi.fn() };
let mockPathname = "/";
let mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => routerMock,
  usePathname: () => mockPathname,
  useSearchParams: () => mockSearchParams,
}));

import LoginPage from "@/app/login/page";
import { SessionProvider, useSession } from "@/components/session";
import { SessionExpiredError } from "@/lib/data";
import * as data from "@/lib/data";
import { safeNextPath } from "@/lib/navigation";

afterEach(() => {
  cleanup();
  replaceMock.mockReset();
  mockPathname = "/";
  mockSearchParams = new URLSearchParams();
  vi.restoreAllMocks();
});

function SessionProbe() {
  const { user, expired, signOut, reportError } = useSession();
  return (
    <div>
      <p data-testid="user-name">{user.name}</p>
      <p data-testid="expired">{String(expired)}</p>
      <button type="button" onClick={() => reportError(new SessionExpiredError())}>
        Trigger 401
      </button>
      <button type="button" onClick={() => void signOut()}>
        Sign out
      </button>
    </div>
  );
}

describe("LoginPage", () => {
  it("shows generic error on invalid credentials and redirects on success", async () => {
    const user = userEvent.setup();
    const signInSpy = vi
      .spyOn(data, "signIn")
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({
        id: "u-1",
        email: "clara.whitfield@fabrikam.example",
        name: "Clara Whitfield",
        role: "consultant",
      });

    render(<LoginPage />);

    await user.type(screen.getByLabelText("Email"), "clara.whitfield@fabrikam.example");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("That email and password don't match. Try again.");
    expect(replaceMock).not.toHaveBeenCalled();

    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "fabrikam-dev");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/"));
    expect(signInSpy).toHaveBeenCalledTimes(2);
  });

  it("shows an inline error when sign-in fails with a network or server error", async () => {
    const user = userEvent.setup();
    vi.spyOn(data, "signIn").mockRejectedValueOnce(new Error("Service unavailable"));

    render(<LoginPage />);

    await user.type(screen.getByLabelText("Email"), "clara.whitfield@fabrikam.example");
    await user.type(screen.getByLabelText("Password"), "fabrikam-dev");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Service unavailable");
    expect(replaceMock).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("maps TypeError network failures to a friendly message and links password input to the error region", async () => {
    const user = userEvent.setup();
    vi.spyOn(data, "signIn").mockRejectedValueOnce(new TypeError("Failed to fetch"));

    render(<LoginPage />);
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-describedby", "sign-in-error");
    expect(document.getElementById("sign-in-error")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Email"), "clara.whitfield@fabrikam.example");
    await user.type(screen.getByLabelText("Password"), "fabrikam-dev");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't reach the server. Try again.");
  });

  it("redirects to a valid relative ?next= path after sign-in and rejects external URLs", async () => {
    const user = userEvent.setup();
    vi.spyOn(data, "signIn").mockResolvedValue({
      id: "u-1",
      email: "clara.whitfield@fabrikam.example",
      name: "Clara Whitfield",
      role: "consultant",
    });

    mockSearchParams = new URLSearchParams("next=/positions/pos-42");
    const { unmount } = render(<LoginPage />);
    await user.type(screen.getByLabelText("Email"), "clara.whitfield@fabrikam.example");
    await user.type(screen.getByLabelText("Password"), "fabrikam-dev");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/positions/pos-42"));

    unmount();
    replaceMock.mockReset();

    mockSearchParams = new URLSearchParams("next=https://evil.example/phish");
    render(<LoginPage />);
    await user.type(screen.getByLabelText("Email"), "clara.whitfield@fabrikam.example");
    await user.type(screen.getByLabelText("Password"), "fabrikam-dev");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/"));
  });
});

describe("safeNextPath", () => {
  it("allows relative paths and rejects protocol-relative, backslash, external, and /login targets", () => {
    expect(safeNextPath("/positions/123")).toBe("/positions/123");
    expect(safeNextPath("/templates?tab=all")).toBe("/templates?tab=all");
    expect(safeNextPath("//evil.example")).toBe("/");
    expect(safeNextPath("/\\evil.example")).toBe("/");
    expect(safeNextPath("https://evil.example")).toBe("/");
    expect(safeNextPath("javascript:alert(1)")).toBe("/");
    expect(safeNextPath("/login")).toBe("/");
    expect(safeNextPath("/login?next=/")).toBe("/");
    expect(safeNextPath(null)).toBe("/");
  });
});

describe("SessionProvider", () => {
  it("redirects anonymous visitors to /login", async () => {
    vi.spyOn(data, "getSession").mockResolvedValueOnce(null);

    render(
      <SessionProvider>
        <SessionProbe />
      </SessionProvider>,
    );

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login"));
    expect(screen.queryByTestId("user-name")).toBeNull();
  });

  it("preserves deep-link path via ?next= when redirecting unauthenticated visitors", async () => {
    mockPathname = "/positions/pos-99";
    vi.spyOn(data, "getSession").mockResolvedValueOnce(null);

    render(
      <SessionProvider>
        <SessionProbe />
      </SessionProvider>,
    );

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/login?next=%2Fpositions%2Fpos-99"));
  });

  it("renders signed-in user, flips expired on 401, and signs out to /login", async () => {
    const user = userEvent.setup();
    vi.spyOn(data, "getSession").mockResolvedValueOnce({
      id: "u-2",
      email: "daniel.okafor@fabrikam.example",
      name: "Daniel Okafor",
      role: "manager",
    });
    const signOutSpy = vi.spyOn(data, "signOut").mockResolvedValueOnce(undefined);

    render(
      <SessionProvider>
        <SessionProbe />
      </SessionProvider>,
    );

    expect(await screen.findByTestId("user-name")).toHaveTextContent("Daniel Okafor");
    expect(screen.getByTestId("expired")).toHaveTextContent("false");

    await user.click(screen.getByRole("button", { name: "Trigger 401" }));
    expect(screen.getByTestId("expired")).toHaveTextContent("true");

    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(signOutSpy).toHaveBeenCalledTimes(1));
    expect(replaceMock).toHaveBeenCalledWith("/login");
  });
});
