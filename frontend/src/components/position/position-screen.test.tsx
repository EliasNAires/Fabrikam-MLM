import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { PositionScreen } from "./position-screen";
import type { PositionEvent } from "@/lib/data";
import type { PositionDetail, User } from "@/lib/types";

const mockUser: User = {
  id: "u-1",
  email: "clara.whitfield@fabrikam.example",
  name: "Clara Whitfield",
  role: "consultant",
};

const mocks = vi.hoisted(() => ({
  getPosition: vi.fn<() => Promise<PositionDetail>>(),
  uploadCvs: vi.fn(),
  regenerateReports: vi.fn(),
  replaceCv: vi.fn(),
  deletePosition: vi.fn(),
  deleteCandidate: vi.fn(),
  subscribeToPosition: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/positions/pos-1",
}));

vi.mock("@/components/session", () => ({
  useSession: () => ({
    user: mockUser,
    signOut: vi.fn(),
    reportError: (err: unknown) => (err instanceof Error ? err.message : "Something went wrong"),
  }),
}));

vi.mock("@/lib/data", async () => {
  const actual = await vi.importActual<typeof import("@/lib/data")>("@/lib/data");
  return {
    ...actual,
    getPosition: (...args: unknown[]) => mocks.getPosition(...(args as [])),
    uploadCvs: (...args: unknown[]) => mocks.uploadCvs(...args),
    regenerateReports: (...args: unknown[]) => mocks.regenerateReports(...args),
    replaceCv: (...args: unknown[]) => mocks.replaceCv(...args),
    deletePosition: (...args: unknown[]) => mocks.deletePosition(...args),
    deleteCandidate: (...args: unknown[]) => mocks.deleteCandidate(...args),
    subscribeToPosition: (...args: unknown[]) => mocks.subscribeToPosition(...args),
  };
});

function basePosition(overrides: Partial<PositionDetail> = {}): PositionDetail {
  return {
    id: "pos-1",
    jobTitle: "Chief Financial Officer",
    hiringCompany: "Contoso Energy",
    createdAt: "2026-12-06T10:00:00Z",
    createdByName: "Clara Whitfield",
    candidateCount: 0,
    readyCount: 0,
    activeTemplateVersion: 2,
    candidates: [],
    ...overrides,
  };
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("PositionScreen live CV pipeline & SSE flows", () => {
  it("streams live transitions, handles Process anyway & Discard, auto-collapses panel, and re-syncs on SSE reconnect", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    let triggerReconnect: (() => void) | null = null;

    mocks.subscribeToPosition.mockImplementation(
      (
        _positionId: string,
        onEvent: (ev: PositionEvent) => void,
        options?: { onReconnect?: () => void },
      ) => {
        emitEvent = onEvent;
        triggerReconnect = options?.onReconnect ?? null;
        return () => {};
      },
    );

    const readyCandidate = {
      id: "cand-1",
      fullName: "Henrik Dahl",
      headline: "COO · Nordic Energy",
      status: "ready" as const,
      templateVersion: 2,
      preparedByEmail: mockUser.email,
      generatedAt: "2026-12-07T01:00:00Z",
      reportFileName: "Henrik_Dahl.docx",
      blankFields: [],
      duplicateOf: [],
    };

    mocks.getPosition
      .mockResolvedValueOnce(basePosition())
      .mockResolvedValue(basePosition({ candidateCount: 1, readyCount: 1, candidates: [readyCandidate] }));

    mocks.uploadCvs.mockResolvedValue({ accepted: [], rejected: [] });

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByText("Upload candidate CVs");

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const goodFile = new File(["%PDF-1.4"], "henrik_dahl.pdf", { type: "application/pdf" });
    const coverFile = new File(["%PDF-1.4"], "cover_letter.pdf", { type: "application/pdf" });

    await user.upload(fileInput, [goodFile, coverFile]);

    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(1));
    const uploadedItems = mocks.uploadCvs.mock.calls[0]?.[1] as {
      clientId: string;
      file: File;
      skipCheck: boolean;
    }[];
    const [goodId, coverId] = uploadedItems.map((i) => i.clientId);

    // Live stage transition -> Reading CV -> Ready; second file -> Flagged
    act(() => {
      emitEvent?.({ type: "job", clientId: goodId!, job: { kind: "extracting" } });
    });
    expect(
      screen.getByText("Reading CV", { selector: '[data-slot="badge"]' }),
    ).toBeInTheDocument();

    act(() => {
      emitEvent?.({
        type: "job",
        clientId: goodId!,
        job: { kind: "ready", candidateId: "cand-1" },
        candidateName: "Henrik Dahl",
      });
      emitEvent?.({
        type: "job",
        clientId: coverId!,
        job: { kind: "flagged", reason: "not_cv" },
      });
    });

    // Decision panel remains open for the flagged file and beforeunload guard is active
    expect(await screen.findByText("Not a CV")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Process anyway" })).toBeInTheDocument();
    const beforeUnloadActive = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnloadActive);
    expect(beforeUnloadActive.defaultPrevented).toBe(true);

    // Clicking Process anyway resends with skipCheck=true
    await user.click(screen.getByRole("button", { name: "Process anyway" }));
    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(2));
    expect(mocks.uploadCvs.mock.calls[1]?.[1]).toEqual([
      { clientId: coverId, file: coverFile, skipCheck: true },
    ]);

    // If it fails and consultant clicks Discard, the batch panel collapses and leave guard disengages
    act(() => {
      emitEvent?.({
        type: "job",
        clientId: coverId!,
        job: { kind: "failed", message: "Unreadable scan" },
      });
    });
    await user.click(await screen.findByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("region", { name: "Uploaded CVs" })).not.toBeInTheDocument();
    const beforeUnloadCleared = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnloadCleared);
    expect(beforeUnloadCleared.defaultPrevented).toBe(false);

    // SSE reconnect triggers a GET /api/positions/{id} re-sync (Amendment 11)
    const callsBeforeReconnect = mocks.getPosition.mock.calls.length;
    act(() => {
      triggerReconnect?.();
    });
    await waitFor(() =>
      expect(mocks.getPosition.mock.calls.length).toBeGreaterThan(callsBeforeReconnect),
    );
  });
});
