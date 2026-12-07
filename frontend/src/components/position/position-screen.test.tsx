import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { PositionScreen } from "./position-screen";
import type { PositionEvent } from "@/lib/data";
import type { PositionDetail, User } from "@/lib/types";

const consultantUser: User = {
  id: "u-1",
  email: "clara.whitfield@fabrikam.example",
  name: "Clara Whitfield",
  role: "consultant",
};

const managerUser: User = {
  id: "u-2",
  email: "daniel.okafor@fabrikam.example",
  name: "Daniel Okafor",
  role: "manager",
};

let activeUser: User = consultantUser;

const mockSignOut = vi.fn();
const mockReportError = (err: unknown) =>
  err instanceof Error ? err.message : "Something went wrong";

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  listPositions: vi.fn().mockResolvedValue([]),
  getPosition: vi.fn<() => Promise<PositionDetail>>(),
  uploadCvs: vi.fn(),
  regenerateReports: vi.fn(),
  replaceCv: vi.fn(),
  deletePosition: vi.fn(),
  deleteCandidate: vi.fn(),
  subscribeToPosition: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace, push: vi.fn() }),
  usePathname: () => "/positions/pos-1",
}));

vi.mock("@/components/session", () => ({
  useSession: () => ({
    user: activeUser,
    signOut: mockSignOut,
    reportError: mockReportError,
  }),
}));

vi.mock("@/lib/data", async () => {
  const actual = await vi.importActual<typeof import("@/lib/data")>("@/lib/data");
  return {
    ...actual,
    listPositions: (...args: unknown[]) => mocks.listPositions(...args),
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
  activeUser = consultantUser;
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
      preparedByEmail: consultantUser.email,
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

    // SSE reconnect triggers a GET /api/positions/{id} re-sync
    const callsBeforeReconnect = mocks.getPosition.mock.calls.length;
    act(() => {
      triggerReconnect?.();
    });
    await waitFor(() =>
      expect(mocks.getPosition.mock.calls.length).toBeGreaterThan(callsBeforeReconnect),
    );
  });

  it("offers Regenerate all after a template rollback and clears finished regenIds before another run", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation(
      (_id: string, onEvent: (ev: PositionEvent) => void) => {
        emitEvent = onEvent;
        return () => {};
      },
    );

    const candA = {
      id: "cand-a",
      fullName: "Henrik Dahl",
      headline: "COO · Nordic Energy",
      status: "ready" as const,
      templateVersion: 2,
      preparedByEmail: consultantUser.email,
      generatedAt: "2026-12-07T01:00:00Z",
      reportFileName: "Henrik_Dahl.docx",
      blankFields: [],
      duplicateOf: [],
    };
    const candB = {
      id: "cand-b",
      fullName: "Maya Soren",
      headline: "VP Finance · Boreal Group",
      status: "ready" as const,
      templateVersion: 1,
      preparedByEmail: consultantUser.email,
      generatedAt: "2026-12-07T01:00:00Z",
      reportFileName: "Maya_Soren.docx",
      blankFields: [],
      duplicateOf: [],
    };

    // Active template was rolled back from v2 -> v1; candA (v2) differs from active (v1)
    mocks.getPosition.mockResolvedValue(
      basePosition({
        activeTemplateVersion: 1,
        candidateCount: 2,
        readyCount: 2,
        candidates: [candA, candB],
      }),
    );
    mocks.regenerateReports.mockResolvedValue(undefined);

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    const regenAllBtn = await screen.findByRole("button", { name: "Regenerate all" });
    await user.click(regenAllBtn);

    await waitFor(() =>
      expect(mocks.regenerateReports).toHaveBeenCalledWith("pos-1", ["cand-a"], { bulk: true }),
    );

    // Live SSE advances candA to extracting -> ready; panel opens then closes
    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-a", status: "extracting" });
    });
    expect(screen.getByRole("region", { name: "Regenerating reports" })).toHaveTextContent(
      "Henrik Dahl",
    );

    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-a", status: "ready" });
    });
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "Regenerating reports" })).not.toBeInTheDocument(),
    );

    // When another user starts regenerating candB, finished candA must not leak back into the panel
    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-b", status: "extracting" });
    });
    const panel = screen.getByRole("region", { name: "Regenerating reports" });
    expect(panel).toHaveTextContent("Maya Soren");
    expect(panel).not.toHaveTextContent("Henrik Dahl");
  });

  it("renders downloads, duplicate & blank-field indicators, CandidateSheet details, CV replacement, and failed-report retry", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation(
      (_id: string, onEvent: (ev: PositionEvent) => void) => {
        emitEvent = onEvent;
        return () => {};
      },
    );

    const cand = {
      id: "cand-1",
      fullName: "Henrik Dahl",
      headline: "COO · Nordic Energy",
      status: "ready" as const,
      templateVersion: 2,
      preparedByEmail: consultantUser.email,
      generatedAt: "2026-12-07T01:00:00Z",
      reportFileName: "Henrik_Dahl.docx",
      blankFields: ["Mobile", "Nationality"],
      duplicateOf: ["daniel.okafor@fabrikam.example"],
    };
    const failedCand = {
      id: "cand-2",
      fullName: "Lukas Berg",
      headline: "VP Engineering · Nordic Cloud",
      status: "failed" as const,
      templateVersion: 2,
      preparedByEmail: consultantUser.email,
      generatedAt: "2026-12-07T01:00:00Z",
      reportFileName: "Lukas_Berg.docx",
      blankFields: [],
      duplicateOf: [],
    };

    mocks.getPosition.mockResolvedValue(
      basePosition({
        activeTemplateVersion: 2,
        candidateCount: 2,
        readyCount: 1,
        candidates: [cand, failedCand],
      }),
    );
    mocks.replaceCv.mockResolvedValue(undefined);
    mocks.regenerateReports.mockRejectedValueOnce(new Error("This report is already regenerating."));

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    // Batch ZIP download and individual .docx download links are wired
    const zipLink = await screen.findByRole("link", { name: /download all \(\.zip\)/i });
    expect(zipLink).toHaveAttribute("href", "/api/positions/pos-1/reports.zip");
    expect(
      screen.getByRole("link", { name: "Download Henrik Dahl's report (.docx)" }),
    ).toHaveAttribute("href", "/api/positions/pos-1/candidates/cand-1/report");

    // Duplicate badge + tooltip and blank-field count indicator
    const dupBadge = screen.getByText("Possible duplicate");
    await user.hover(dupBadge);
    expect(
      await screen.findByRole("tooltip", { name: /daniel\.okafor@fabrikam\.example/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("2 blank fields")).toBeInTheDocument();

    // Failed report offers Retry and surfaces 409 error inline while keeping .docx downloadable
    expect(
      screen.getByRole("link", { name: "Download Lukas Berg's report (.docx)" }),
    ).toHaveAttribute("href", "/api/positions/pos-1/candidates/cand-2/report");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("This report is already regenerating.")).toBeInTheDocument();

    // Open CandidateSheet and verify cover metadata, blank field list, and Word comments guidance
    await user.click(screen.getByRole("button", { name: "Henrik Dahl" }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("Left blank · not in the CV")).toBeInTheDocument();
    expect(within(sheet).getByText("Mobile")).toBeInTheDocument();
    expect(within(sheet).getByText("Nationality")).toBeInTheDocument();
    expect(within(sheet).getByText(consultantUser.email)).toBeInTheDocument();
    expect(within(sheet).getByText(/write your comments in word/i)).toBeInTheDocument();

    // Non-PDF CV replacement is rejected inline in the sheet
    const sheetInput = sheet.querySelector('input[type="file"]') as HTMLInputElement;
    const badFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    fireEvent.change(sheetInput, { target: { files: [badFile] } });
    expect(
      await within(sheet).findByText("Only PDF CVs can be uploaded. Skipped: notes.txt"),
    ).toBeInTheDocument();
    expect(mocks.replaceCv).not.toHaveBeenCalled();

    // Valid PDF calls replaceCv, disables sheet actions while busy, and tracks live SSE status
    const newerPdf = new File(["%PDF-1.4"], "henrik_2026.pdf", { type: "application/pdf" });
    fireEvent.change(sheetInput, { target: { files: [newerPdf] } });
    await waitFor(() => expect(mocks.replaceCv).toHaveBeenCalledWith("pos-1", "cand-1", newerPdf));

    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-1", status: "extracting" });
    });
    expect(within(sheet).getByRole("button", { name: /upload newer cv/i })).toBeDisabled();
    expect(within(sheet).getByRole("button", { name: /regenerate/i })).toBeDisabled();
    expect(screen.getByRole("region", { name: "Regenerating reports" })).toHaveTextContent(
      "Henrik Dahl",
    );
  });

  it("disables Download all (.zip) when no reports are ready", async () => {
    mocks.subscribeToPosition.mockReturnValue(() => {});
    mocks.getPosition.mockResolvedValue(
      basePosition({
        candidateCount: 1,
        readyCount: 0,
        candidates: [
          {
            id: "cand-1",
            fullName: "Henrik Dahl",
            headline: "COO · Nordic Energy",
            status: "failed",
            templateVersion: 2,
            preparedByEmail: consultantUser.email,
            generatedAt: "2026-12-07T01:00:00Z",
            reportFileName: "Henrik_Dahl.docx",
            blankFields: [],
            duplicateOf: [],
          },
        ],
      }),
    );

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    expect(
      await screen.findByRole("button", { name: /download all \(\.zip\)/i }),
    ).toBeDisabled();
  });

  it("wires Manager-only cascading Delete candidate and Delete position dialogs end-to-end", async () => {
    activeUser = managerUser;
    const user = userEvent.setup();
    mocks.subscribeToPosition.mockReturnValue(() => {});

    const cand = {
      id: "cand-1",
      fullName: "Henrik Dahl",
      headline: "COO · Nordic Energy",
      status: "ready" as const,
      templateVersion: 2,
      preparedByEmail: managerUser.email,
      generatedAt: "2026-12-07T01:00:00Z",
      reportFileName: "Henrik_Dahl.docx",
      blankFields: [],
      duplicateOf: [],
    };
    mocks.getPosition
      .mockResolvedValueOnce(
        basePosition({
          candidateCount: 1,
          readyCount: 1,
          candidates: [cand],
        }),
      )
      .mockResolvedValue(basePosition({ candidateCount: 0, readyCount: 0, candidates: [] }));
    mocks.deleteCandidate.mockResolvedValue(undefined);
    mocks.deletePosition.mockResolvedValue(undefined);

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    // Delete candidate via row menu -> confirmation dialog -> reloads position
    await user.click(await screen.findByRole("button", { name: "More actions for Henrik Dahl" }));
    await user.click(await screen.findByRole("menuitem", { name: /delete candidate/i }));
    const deleteCandDialog = await screen.findByRole("alertdialog");
    await user.click(within(deleteCandDialog).getByRole("button", { name: "Delete candidate" }));

    await waitFor(() => expect(mocks.deleteCandidate).toHaveBeenCalledWith("pos-1", "cand-1"));
    await waitFor(() => expect(mocks.getPosition).toHaveBeenCalledTimes(2));

    // Delete position via header menu -> type-to-confirm -> redirects to /
    await user.click(screen.getByRole("button", { name: "More position actions" }));
    await user.click(await screen.findByRole("menuitem", { name: /delete position/i }));
    const deletePosDialog = await screen.findByRole("alertdialog");
    const submitPos = within(deletePosDialog).getByRole("button", { name: "Delete position" });
    expect(submitPos).toBeDisabled();
    await user.type(
      within(deletePosDialog).getByLabelText(/type chief financial officer to confirm/i),
      "Chief Financial Officer",
    );
    expect(submitPos).toBeEnabled();
    await user.click(submitPos);

    await waitFor(() => expect(mocks.deletePosition).toHaveBeenCalledWith("pos-1"));
    expect(mocks.replace).toHaveBeenCalledWith("/");
  });
});
