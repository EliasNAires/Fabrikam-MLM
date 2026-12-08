import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PositionsScreen } from "@/components/positions/positions-screen";
import { TooltipProvider } from "@/components/ui/tooltip";
import * as data from "@/lib/data";
import type { PositionSummary, User } from "@/lib/types";

const pushMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
  usePathname: () => "/",
}));

const setPositionCountMock = vi.fn();
const reportErrorMock = vi.fn((err: unknown) => (err instanceof Error ? err.message : "Error"));
const signOutMock = vi.fn();
const managerUser: User = {
  id: "u-m",
  email: "daniel@fabrikam.example",
  name: "Daniel Okafor",
  role: "manager",
};

vi.mock("@/components/session", () => ({
  useSession: () => ({
    user: managerUser,
    expired: false,
    positionCount: undefined,
    setPositionCount: setPositionCountMock,
    signOut: signOutMock,
    reportError: reportErrorMock,
  }),
}));

const samplePositions: PositionSummary[] = [
  {
    id: "p-1",
    jobTitle: "Chief Financial Officer",
    hiringCompany: "Halden Maritime Group",
    createdAt: "2026-12-06T10:00:00Z",
    createdByName: "Daniel Okafor",
    candidateCount: 4,
    readyCount: 4,
  },
];

afterEach(() => {
  vi.restoreAllMocks();
  pushMock.mockReset();
  setPositionCountMock.mockReset();
});

describe("PositionsScreen", () => {
  it("renders h2 empty state, fetches listPositions only once, and sets document.title", async () => {
    const listSpy = vi.spyOn(data, "listPositions").mockResolvedValueOnce([]);

    render(
      <TooltipProvider>
        <PositionsScreen />
      </TooltipProvider>,
    );

    expect(await screen.findByRole("heading", { name: "No positions yet", level: 2 })).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledTimes(1);
    expect(setPositionCountMock).toHaveBeenCalledWith(0);
    expect(document.title).toBe("Positions · Fabrikam");
  });

  it("renders zero-match row with Clear search button that restores rows", async () => {
    const user = userEvent.setup();
    vi.spyOn(data, "listPositions").mockResolvedValueOnce(samplePositions);

    render(
      <TooltipProvider>
        <PositionsScreen />
      </TooltipProvider>,
    );

    expect(await screen.findByText("Chief Financial Officer")).toBeInTheDocument();

    const searchInput = screen.getByLabelText("Filter by job title or company");
    await user.type(searchInput, "nonexistent");

    expect(screen.getByText(/no positions match "nonexistent"\./i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear search" }));

    await waitFor(() => expect(screen.getByText("Chief Financial Officer")).toBeInTheDocument());
  });
});
