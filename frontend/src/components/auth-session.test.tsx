import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.fn();
const routerMock = { replace: replaceMock, push: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => routerMock,
}));

import LoginPage from "@/app/login/page";
import { SessionProvider, useSession } from "@/components/session";
import { SessionExpiredError } from "@/lib/data";
import * as data from "@/lib/data";

afterEach(() => {
  cleanup();
  replaceMock.mockReset();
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

    expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is incorrect.");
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
