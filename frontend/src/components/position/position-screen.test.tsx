import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { PositionScreen } from "./position-screen";
import type { PositionEvent } from "@/lib/data";
import { ConflictError, NotFoundError } from "@/lib/data";
import type { CandidateRow, PositionDetail, User } from "@/lib/types";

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
const mockReportError = vi.fn((err: unknown) =>
  err instanceof Error ? err.message : "Something went wrong",
);

const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  listPositions: vi.fn().mockResolvedValue([]),
  getPosition: vi.fn<() => Promise<PositionDetail>>(),
  uploadCvs: vi.fn(),
  regenerateReports: vi.fn(),
  replaceCv: vi.fn(),
  deletePosition: vi.fn(),
  deleteCandidate: vi.fn(),
  downloadCandidateReport: vi.fn(),
  downloadPositionReportsZip: vi.fn(),
  subscribeToPosition: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace, push: mocks.push }),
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
    downloadCandidateReport: (...args: unknown[]) => mocks.downloadCandidateReport(...args),
    downloadPositionReportsZip: (...args: unknown[]) => mocks.downloadPositionReportsZip(...args),
    subscribeToPosition: (...args: unknown[]) => mocks.subscribeToPosition(...args),
  };
});

function baseCandidate(overrides: Partial<CandidateRow> = {}): CandidateRow {
  return {
    id: "cand-1",
    fullName: "Henrik Dahl",
    headline: "COO · Nordic Energy",
    status: "ready",
    templateVersion: 2,
    preparedByEmail: consultantUser.email,
    generatedAt: "2026-12-07T01:00:00Z",
    reportFileName: "Henrik_Dahl.docx",
    blankFields: [],
    duplicateOf: [],
    ...overrides,
  };
}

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

    const readyCandidate = baseCandidate();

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
    expect(mocks.uploadCvs).not.toHaveBeenCalled();
    await user.click(await screen.findByRole("button", { name: "Generate 2 reports" }));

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
      { clientId: coverId, file: coverFile },
    ]);
    expect(mocks.uploadCvs.mock.calls[1]?.[2]).toEqual({ skipCheck: true });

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

  it("offers Regenerate all after a template rollback, disables ZIP while no reports are ready, and clears regenIds after SSE drop/reconnect", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    let triggerReconnect: (() => void) | null = null;
    mocks.subscribeToPosition.mockImplementation(
      (
        _id: string,
        onEvent: (ev: PositionEvent) => void,
        options?: { onReconnect?: () => void },
      ) => {
        emitEvent = onEvent;
        triggerReconnect = options?.onReconnect ?? null;
        return () => {};
      },
    );

    const candA = baseCandidate({ id: "cand-a", fullName: "Henrik Dahl", templateVersion: 2 });
    const candB = baseCandidate({
      id: "cand-b",
      fullName: "Maya Soren",
      headline: "VP Finance · Boreal Group",
      templateVersion: 1,
      reportFileName: "Maya_Soren.docx",
    });

    // Active template was rolled back from v2 -> v1; candA (v2) differs from active (v1)
    // Start with candB already failed so candA is the sole Ready report
    mocks.getPosition
      .mockResolvedValueOnce(
        basePosition({
          activeTemplateVersion: 1,
          candidateCount: 2,
          readyCount: 1,
          candidates: [candA, { ...candB, status: "failed" }],
        }),
      )
      .mockResolvedValue(
        basePosition({
          activeTemplateVersion: 1,
          candidateCount: 2,
          readyCount: 2,
          candidates: [{ ...candA, templateVersion: 1, status: "ready" }, candB],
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
      expect(mocks.regenerateReports).toHaveBeenCalledWith("pos-1", undefined, { bulk: true }),
    );

    // Live SSE moves the sole Ready report into extracting -> Download all (.zip) disables live
    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-a", status: "extracting" });
    });
    expect(screen.getByRole("region", { name: "Regenerating reports" })).toHaveTextContent(
      "Henrik Dahl",
    );
    expect(screen.getByRole("button", { name: /download all \(\.zip\)/i })).toBeDisabled();

    // Simulate candA finishing during an SSE drop and reconciling via onReconnect reload (no ready SSE frame)
    act(() => {
      triggerReconnect?.();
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

    const cand = baseCandidate({
      blankFields: ["Mobile", "Nationality"],
      duplicateOf: ["Henrik Dahl (VP Finance · Tailspin · prepared by daniel.okafor@fabrikam.example)"],
    });
    const failedCand = baseCandidate({
      id: "cand-2",
      fullName: "Lukas Berg",
      headline: "VP Engineering · Nordic Cloud",
      status: "failed",
      reportFileName: "Lukas_Berg.docx",
    });

    mocks.getPosition.mockResolvedValue(
      basePosition({
        activeTemplateVersion: 2,
        candidateCount: 2,
        readyCount: 1,
        candidates: [cand, failedCand],
      }),
    );
    mocks.replaceCv.mockResolvedValue(undefined);
    mocks.downloadPositionReportsZip.mockResolvedValue(undefined);
    mocks.downloadCandidateReport.mockResolvedValue(undefined);
    mocks.regenerateReports.mockRejectedValueOnce(new Error("This report is already regenerating."));

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    // Authenticated ZIP and individual .docx downloads route through data helpers
    const zipBtn = await screen.findByRole("button", { name: /download all \(\.zip\)/i });
    await user.click(zipBtn);
    await waitFor(() =>
      expect(mocks.downloadPositionReportsZip).toHaveBeenCalledWith(
        "pos-1",
        "Chief Financial Officer_Contoso Energy_reports.zip",
      ),
    );
    await user.click(screen.getByRole("button", { name: "Download Henrik Dahl's report (.docx)" }));
    await waitFor(() =>
      expect(mocks.downloadCandidateReport).toHaveBeenCalledWith(
        "pos-1",
        "cand-1",
        "Henrik_Dahl.docx",
      ),
    );

    // Duplicate badge + tooltip and compact +1 chip for additional blank-field count
    const dupBadge = screen.getByText("Possible duplicate");
    await user.hover(dupBadge);
    expect(
      await screen.findByRole("tooltip", { name: /VP Finance · Tailspin/i }),
    ).toBeInTheDocument();
    const plusOne = screen.getByText("+1");
    expect(plusOne).toBeInTheDocument();
    fireEvent.focus(plusOne);
    expect(
      await screen.findByRole("tooltip", { name: /2 fields left blank/i }),
    ).toBeInTheDocument();

    // Failed report offers Retry and surfaces 409 error inline while keeping .docx downloadable
    expect(
      screen.getByRole("button", { name: "Download Lukas Berg's report (.docx)" }),
    ).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Retry report for Lukas Berg" }));
    expect(await screen.findByText("This report is already regenerating.")).toBeInTheDocument();

    // Open CandidateSheet and verify cover metadata, duplicate section, blank field list, and Word comments guidance
    await user.click(screen.getByRole("button", { name: "Henrik Dahl" }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("Possible duplicate")).toBeInTheDocument();
    expect(
      within(sheet).getByText(/VP Finance · Tailspin · prepared by daniel\.okafor@fabrikam\.example/i),
    ).toBeInTheDocument();
    expect(within(sheet).getByText("Left blank · not in the CV")).toBeInTheDocument();
    expect(within(sheet).getByText("Mobile")).toBeInTheDocument();
    expect(within(sheet).getByText("Nationality")).toBeInTheDocument();
    expect(within(sheet).getByText(consultantUser.email)).toBeInTheDocument();
    expect(within(sheet).getByText(/write your comments in word/i)).toBeInTheDocument();

    // Download error inside CandidateSheet surfaces inline (and routes 401 to reportError)
    mocks.downloadCandidateReport.mockRejectedValueOnce(new Error("Generated report file not found."));
    await user.click(within(sheet).getByRole("button", { name: /download \.docx/i }));
    expect(await within(sheet).findByText("Generated report file not found.")).toBeInTheDocument();

    // Non-PDF CV replacement is rejected inline in the sheet with no Replace button
    const sheetInput = sheet.querySelector('input[type="file"]') as HTMLInputElement;
    const badFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    fireEvent.change(sheetInput, { target: { files: [badFile] } });
    expect(
      await within(sheet).findByText("Not a PDF · won't be uploaded"),
    ).toBeInTheDocument();
    expect(within(sheet).queryByRole("button", { name: "Replace and regenerate" })).not.toBeInTheDocument();
    expect(mocks.replaceCv).not.toHaveBeenCalled();

    // Over-10 MB PDF is also rejected inline in the sheet
    const oversizedPdf = new File(["%PDF"], "giant.pdf", { type: "application/pdf" });
    Object.defineProperty(oversizedPdf, "size", { value: 11 * 1024 * 1024 });
    fireEvent.change(sheetInput, { target: { files: [oversizedPdf] } });
    expect(
      await within(sheet).findByText("Over 10 MB · won't be uploaded"),
    ).toBeInTheDocument();
    expect(within(sheet).queryByRole("button", { name: "Replace and regenerate" })).not.toBeInTheDocument();

    // Valid PDF shows inline confirm before calling replaceCv
    const newerPdf = new File(["%PDF-1.4"], "henrik_2026.pdf", { type: "application/pdf" });
    fireEvent.change(sheetInput, { target: { files: [newerPdf] } });
    expect(await within(sheet).findByText(/Replace the CV with/i)).toBeInTheDocument();
    expect(within(sheet).getByText("henrik_2026.pdf")).toBeInTheDocument();
    expect(mocks.replaceCv).not.toHaveBeenCalled();

    await user.click(within(sheet).getByRole("button", { name: "Replace and regenerate" }));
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
        candidates: [baseCandidate({ status: "failed" })],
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

    const cand = baseCandidate({ preparedByEmail: managerUser.email });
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

    // Delete position via header menu -> 0 candidates skips type-to-confirm -> redirects to /
    await user.click(screen.getByRole("button", { name: "More position actions" }));
    await user.click(await screen.findByRole("menuitem", { name: /delete position/i }));
    const deletePosDialog = await screen.findByRole("alertdialog");
    expect(within(deletePosDialog).getByText(/this position has no candidates/i)).toBeInTheDocument();
    const submitPos = within(deletePosDialog).getByRole("button", { name: "Delete position" });
    expect(submitPos).toBeEnabled();
    await user.click(submitPos);

    await waitFor(() => expect(mocks.deletePosition).toHaveBeenCalledWith("pos-1"));
    expect(mocks.replace).toHaveBeenCalledWith("/");
  });

  it("reloads on initial SSE open, marks unreplayed pending uploads as Lost connection — Retry after reconnect sync, and routes SSE 401 errors to reportError", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    let triggerOpen: (() => void) | null = null;
    let triggerReconnect: (() => void) | null = null;
    let triggerError: ((err: unknown) => void) | null = null;

    mocks.subscribeToPosition.mockImplementation(
      (
        _positionId: string,
        onEvent: (ev: PositionEvent) => void,
        options?: {
          onOpen?: () => void;
          onReconnect?: () => void;
          onError?: (err: unknown) => void;
        },
      ) => {
        emitEvent = onEvent;
        triggerOpen = options?.onOpen ?? null;
        triggerReconnect = options?.onReconnect ?? null;
        triggerError = options?.onError ?? null;
        return () => {};
      },
    );

    const readyCandidate = baseCandidate();
    mocks.getPosition
      .mockResolvedValueOnce(basePosition())
      .mockResolvedValueOnce(basePosition())
      .mockResolvedValue(
        basePosition({ candidateCount: 1, readyCount: 1, candidates: [readyCandidate] }),
      );
    mocks.uploadCvs.mockResolvedValue({ accepted: [], rejected: [] });

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByText("Upload candidate CVs");

    // Initial SSE open triggers a position reload to close any load-to-subscribe race
    const callsBeforeOpen = mocks.getPosition.mock.calls.length;
    act(() => {
      triggerOpen?.();
    });
    await waitFor(() =>
      expect(mocks.getPosition.mock.calls.length).toBeGreaterThan(callsBeforeOpen),
    );

    // Upload two PDFs; both sit in progress when SSE drops
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const replayedFile = new File(["%PDF-1.4"], "henrik_dahl.pdf", { type: "application/pdf" });
    const lostFile = new File(["%PDF-1.4"], "lost_upload.pdf", { type: "application/pdf" });
    await user.upload(fileInput, [replayedFile, lostFile]);
    await user.click(await screen.findByRole("button", { name: "Generate 2 reports" }));

    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(1));
    const uploadedItems = mocks.uploadCvs.mock.calls[0]?.[1] as { clientId: string }[];
    const [replayedId, lostId] = uploadedItems.map((i) => i.clientId);

    // Reconnect replays replayedId as ready, then emits sync -> lostId has no replayed state
    act(() => {
      triggerReconnect?.();
      emitEvent?.({
        type: "job",
        clientId: replayedId!,
        job: { kind: "ready", candidateId: "cand-1" },
        candidateName: "Henrik Dahl",
      });
      emitEvent?.({ type: "sync" });
    });

    expect(await screen.findByText("Lost connection — Retry")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();

    // Clicking Discard clears the lost row and disengages beforeunload
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("region", { name: "Uploaded CVs" })).not.toBeInTheDocument();
    const leaveEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(leaveEvent);
    expect(leaveEvent.defaultPrevented).toBe(false);

    // Unused variable assertion check to ensure lostId was distinct
    expect(lostId).not.toBe(replayedId);

    // SSE session-expiry error routes to reportError
    const expiredErr = new Error("Session expired");
    act(() => {
      triggerError?.(expiredErr);
    });
    expect(mockReportError).toHaveBeenCalledWith(expiredErr);
  });

  it("renders a 404 state without Try again and never opens SSE when position is not found", async () => {
    mocks.getPosition.mockRejectedValueOnce(new NotFoundError("Position not found."));

    render(
      <TooltipProvider>
        <PositionScreen positionId="bad-id" />
      </TooltipProvider>,
    );

    expect(await screen.findByRole("heading", { name: "This position doesn't exist" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to positions" })).toHaveAttribute("href", "/");
    expect(screen.queryByRole("button", { name: /try again/i })).not.toBeInTheDocument();
    expect(mocks.subscribeToPosition).not.toHaveBeenCalled();
    expect(document.title).toBe("Not found · Fabrikam");
  });

  it("defers opening SSE until the initial position load succeeds and updates document.title", async () => {
    let resolvePosition!: (value: PositionDetail) => void;
    mocks.getPosition.mockReturnValueOnce(
      new Promise<PositionDetail>((resolve) => {
        resolvePosition = resolve;
      }),
    );
    mocks.subscribeToPosition.mockReturnValue(() => {});

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    expect(mocks.subscribeToPosition).not.toHaveBeenCalled();

    act(() => {
      resolvePosition(basePosition());
    });

    await screen.findByRole("heading", { name: "Chief Financial Officer" });
    await waitFor(() => expect(mocks.subscribeToPosition).toHaveBeenCalledTimes(1));
    expect(document.title).toBe("Chief Financial Officer · Fabrikam");
  });

  it("stages CVs with client-side validation, deduplication, 25-file cap, cancel, and posts only valid files on Generate", async () => {
    const user = userEvent.setup();
    mocks.subscribeToPosition.mockReturnValue(() => {});
    mocks.getPosition.mockResolvedValue(basePosition({ activeTemplateVersion: 4 }));
    mocks.uploadCvs.mockResolvedValue({ accepted: [], rejected: [] });

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByText("Upload candidate CVs");

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const validPdf = new File(["%PDF-1.4"], "ana-pereira-cv.pdf", { type: "application/pdf" });
    const docxFile = new File(["docx"], "cover-letter.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    const bigPdf = new File(["%PDF"], "portfolio-scan.pdf", { type: "application/pdf" });
    Object.defineProperty(bigPdf, "size", { value: 11 * 1024 * 1024 });

    fireEvent.change(fileInput, { target: { files: [validPdf, docxFile, bigPdf] } });

    expect(await screen.findByText("Upload CVs · 3 files")).toBeInTheDocument();
    expect(screen.getByText("Reports use template v4.")).toBeInTheDocument();
    expect(screen.getByText("Not a PDF · won't be uploaded")).toBeInTheDocument();
    expect(screen.getByText("Over 10 MB · won't be uploaded")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate 1 report" })).toBeEnabled();
    expect(mocks.uploadCvs).not.toHaveBeenCalled();

    // Duplicate (same name + size) added via Add more is silently ignored
    const stagingInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const dupValidPdf = new File(["%PDF-1.4"], "ana-pereira-cv.pdf", { type: "application/pdf" });
    fireEvent.change(stagingInput, { target: { files: [dupValidPdf] } });
    expect(screen.getByText("Upload CVs · 3 files")).toBeInTheDocument();

    // Removing the only valid file leaves invalid rows and disables Generate
    await user.click(screen.getByRole("button", { name: "Remove ana-pereira-cv.pdf" }));
    expect(screen.getByText("No PDFs to upload.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate reports" })).toBeDisabled();

    // Adding 26 valid files blocks CTA with live count
    const twentySixPdfs = Array.from(
      { length: 26 },
      (_, idx) => new File(["%PDF-1.4"], `cv-${idx + 1}.pdf`, { type: "application/pdf" }),
    );
    fireEvent.change(stagingInput, { target: { files: twentySixPdfs } });
    expect(screen.getByText("Up to 25 files per upload. Remove 1 to continue.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate 26 reports" })).toBeDisabled();

    // Cancel empties the staging list and restores empty Dropzone
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Upload candidate CVs")).toBeInTheDocument();
    expect(mocks.uploadCvs).not.toHaveBeenCalled();

    // Re-stage 1 valid + 1 invalid and click Generate -> posts only the valid file
    const dropzoneInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(dropzoneInput, { target: { files: [validPdf, docxFile] } });
    await user.click(await screen.findByRole("button", { name: "Generate 1 report" }));

    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(1));
    const posted = mocks.uploadCvs.mock.calls[0]?.[1] as { file: File }[];
    expect(posted).toHaveLength(1);
    expect(posted[0]?.file.name).toBe("ana-pereira-cv.pdf");
    expect(screen.queryByText("Upload CVs · 2 files")).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Uploaded CVs" })).toBeInTheDocument();
  });

  it("handles all-ready toast, mixed-batch pinned summary with Discard all, all-failed title, and Upload CVs lock", async () => {
    const user = userEvent.setup();
    const toastSuccessSpy = vi.spyOn(toast, "success");
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation((_id: string, onEvent: (ev: PositionEvent) => void) => {
      emitEvent = onEvent;
      return () => {};
    });

    const cand1 = baseCandidate({ id: "cand-1", fullName: "Ana Pereira" });
    const cand2 = baseCandidate({ id: "cand-2", fullName: "Bruno Silva", reportFileName: "Bruno_Silva.docx" });

    mocks.getPosition
      .mockResolvedValueOnce(basePosition())
      .mockResolvedValueOnce(basePosition({ candidateCount: 1, readyCount: 1, candidates: [cand1] }))
      .mockResolvedValue(basePosition({ candidateCount: 2, readyCount: 2, candidates: [cand1, cand2] }));
    mocks.uploadCvs.mockResolvedValue({ accepted: [], rejected: [] });

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByText("Upload candidate CVs");

    // 1. All-ready batch collapses with toast and New badge
    const f1 = new File(["%PDF-1.4"], "ana.pdf", { type: "application/pdf" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [f1] },
    });
    await user.click(await screen.findByRole("button", { name: "Generate 1 report" }));
    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(1));
    const id1 = (mocks.uploadCvs.mock.calls[0]?.[1] as { clientId: string }[])[0]!.clientId;

    act(() => {
      emitEvent?.({ type: "job", clientId: id1, job: { kind: "ready", candidateId: "cand-1" }, candidateName: "Ana Pereira" });
    });

    await waitFor(() => expect(screen.queryByRole("region", { name: "Uploaded CVs" })).not.toBeInTheDocument());
    expect(toastSuccessSpy).toHaveBeenCalledWith("1 report ready");
    expect(await screen.findByText("New")).toBeInTheDocument();

    // 2. Mixed batch: 1 ready + 1 not a CV + 1 failed -> pinned summary with Discard all & Upload CVs disabled
    const f2 = new File(["%PDF-1.4"], "bruno.pdf", { type: "application/pdf" });
    const f3 = new File(["%PDF-1.4"], "cover.pdf", { type: "application/pdf" });
    const f4 = new File(["%PDF-1.4"], "scan.pdf", { type: "application/pdf" });
    const headerInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(headerInput, { target: { files: [f2, f3, f4] } });
    await user.click(await screen.findByRole("button", { name: "Generate 3 reports" }));
    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(2));
    const [id2, id3, id4] = (mocks.uploadCvs.mock.calls[1]?.[1] as { clientId: string }[]).map((i) => i.clientId);

    // While running, Upload CVs is disabled
    expect(screen.getByRole("button", { name: /upload cvs/i })).toBeDisabled();

    act(() => {
      emitEvent?.({ type: "job", clientId: id2!, job: { kind: "ready", candidateId: "cand-2" }, candidateName: "Bruno Silva" });
      emitEvent?.({ type: "job", clientId: id3!, job: { kind: "flagged", reason: "not_cv" } });
      emitEvent?.({ type: "job", clientId: id4!, job: { kind: "failed", message: "We couldn't read this file." } });
    });

    expect(await screen.findByText("Batch finished · 1 ready · 1 not a CV · 1 failed")).toBeInTheDocument();
    expect(screen.getByText("2 files need your decision. They aren't saved until you do.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /upload cvs/i })).toBeDisabled();

    // Newest ready candidate (Bruno Silva) appears first in the table above Ana Pereira
    await waitFor(() => {
      const rows = screen.getAllByRole("row").slice(1);
      expect(rows[0]).toHaveTextContent("Bruno Silva");
      expect(rows[1]).toHaveTextContent("Ana Pereira");
    });

    // Discard all collapses the panel and shows Batch closed toast
    await user.click(screen.getByRole("button", { name: "Discard all" }));
    expect(screen.queryByRole("region", { name: "Uploaded CVs" })).not.toBeInTheDocument();
    expect(toastSuccessSpy).toHaveBeenCalledWith("Batch closed · 1 report ready");
    expect(screen.getByRole("button", { name: /upload cvs/i })).toBeEnabled();

    // 3. All-failed batch shows "None of the 2 files could be processed"
    const f5 = new File(["%PDF-1.4"], "bad1.pdf", { type: "application/pdf" });
    const f6 = new File(["%PDF-1.4"], "bad2.pdf", { type: "application/pdf" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [f5, f6] },
    });
    await user.click(await screen.findByRole("button", { name: "Generate 2 reports" }));
    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(3));
    const [id5, id6] = (mocks.uploadCvs.mock.calls[2]?.[1] as { clientId: string }[]).map((i) => i.clientId);

    act(() => {
      emitEvent?.({ type: "job", clientId: id5!, job: { kind: "failed", message: "Corrupt" } });
      emitEvent?.({ type: "job", clientId: id6!, job: { kind: "flagged", reason: "not_cv" } });
    });
    expect(await screen.findByText("None of the 2 files could be processed")).toBeInTheDocument();
    toastSuccessSpy.mockRestore();
  });

  it("supports multi-select checkboxes, bulk action bar (single .docx, subset .zip, bulk regen, 409 inline error, Clear/Esc), and Consultant Regenerate all reports confirm", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation((_id: string, onEvent: (ev: PositionEvent) => void) => {
      emitEvent = onEvent;
      return () => {};
    });

    const cand1 = baseCandidate({ id: "cand-1", fullName: "Ana Pereira", templateVersion: 4, reportFileName: "Ana_Pereira.docx" });
    const cand2 = baseCandidate({ id: "cand-2", fullName: "Bruno Silva", templateVersion: 4, reportFileName: "Bruno_Silva.docx" });

    mocks.getPosition.mockResolvedValue(
      basePosition({
        activeTemplateVersion: 4,
        candidateCount: 2,
        readyCount: 2,
        candidates: [cand1, cand2],
      }),
    );
    mocks.downloadCandidateReport.mockResolvedValue(undefined);
    mocks.downloadPositionReportsZip.mockResolvedValue(undefined);
    mocks.regenerateReports.mockResolvedValue(undefined);

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );

    await screen.findByRole("button", { name: "Ana Pereira" });

    // Selecting 1 row via checkbox does NOT open the sheet and shows Download .docx
    await user.click(screen.getByRole("checkbox", { name: "Select Ana Pereira" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    const toolbar = screen.getByRole("toolbar", { name: "Bulk actions" });
    expect(within(toolbar).getByText("1 selected")).toBeInTheDocument();
    expect(within(toolbar).getByRole("button", { name: /download \.docx/i })).toBeInTheDocument();

    await user.click(within(toolbar).getByRole("button", { name: /download \.docx/i }));
    await waitFor(() =>
      expect(mocks.downloadCandidateReport).toHaveBeenCalledWith("pos-1", "cand-1", "Ana_Pereira.docx"),
    );
    // Selection is kept after download
    expect(within(toolbar).getByText("1 selected")).toBeInTheDocument();

    // Header checkbox selects all -> Download selected (.zip)
    await user.click(within(toolbar).getByRole("checkbox", { name: "Select all candidates" }));
    expect(within(toolbar).getByText("2 selected")).toBeInTheDocument();
    await user.click(within(toolbar).getByRole("button", { name: /download selected \(\.zip\)/i }));
    await waitFor(() =>
      expect(mocks.downloadPositionReportsZip).toHaveBeenCalledWith(
        "pos-1",
        "Chief Financial Officer_Contoso Energy_reports.zip",
        ["cand-1", "cand-2"],
      ),
    );

    // 409 busy error on Regenerate selected maps ConflictError to §1.2 copy inline in the bar and keeps selection
    mocks.regenerateReports.mockRejectedValueOnce(new ConflictError("This report is already regenerating."));
    await user.click(within(toolbar).getByRole("button", { name: /regenerate selected/i }));
    expect(
      await within(toolbar).findByText("Wait for the current regeneration to finish."),
    ).toBeInTheDocument();
    expect(within(toolbar).getByText("2 selected")).toBeInTheDocument();

    // Successful Regenerate selected calls bulk endpoint, clears selection, and opens RegeneratePanel
    await user.click(within(toolbar).getByRole("button", { name: /regenerate selected/i }));
    await waitFor(() =>
      expect(mocks.regenerateReports).toHaveBeenLastCalledWith("pos-1", ["cand-1", "cand-2"], {
        bulk: true,
      }),
    );
    expect(screen.queryByRole("toolbar", { name: "Bulk actions" })).not.toBeInTheDocument();

    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-1", status: "extracting" });
    });
    expect(screen.getByRole("region", { name: "Regenerating reports" })).toBeInTheDocument();

    // While regenerating, selecting a row disables Regenerate selected
    await user.click(screen.getByRole("checkbox", { name: "Select Bruno Silva" }));
    expect(
      within(screen.getByRole("toolbar", { name: "Bulk actions" })).getByRole("button", {
        name: /regenerate selected/i,
      }),
    ).toBeDisabled();

    // Clear deselects all
    await user.click(within(screen.getByRole("toolbar", { name: "Bulk actions" })).getByRole("button", { name: /clear/i }));
    expect(screen.queryByRole("toolbar", { name: "Bulk actions" })).not.toBeInTheDocument();

    // Finish regeneration so menu item is enabled
    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-1", status: "ready" });
    });

    // Consultant sees ⋯ menu with Regenerate all reports… (and NOT Delete position…)
    await user.click(screen.getByRole("button", { name: "More position actions" }));
    expect(screen.queryByRole("menuitem", { name: /delete position/i })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("menuitem", { name: /regenerate all reports/i }));

    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Regenerate all 2 reports?")).toBeInTheDocument();
    expect(within(dialog).getByText(/Every report already uses template v4/i)).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Regenerate 2 reports" }));
    await waitFor(() =>
      expect(mocks.regenerateReports).toHaveBeenLastCalledWith("pos-1", undefined, { bulk: true }),
    );
  });

  it("intercepts in-app links, Sign out, and popstate with LeaveGuardDialog for uploading, processing, and undecided batches without guarding staging", async () => {
    const user = userEvent.setup();
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation((_id: string, onEvent: (ev: PositionEvent) => void) => {
      emitEvent = onEvent;
      return () => {};
    });

    let resolveUpload!: (v: { accepted: never[]; rejected: never[] }) => void;
    mocks.uploadCvs.mockReturnValue(
      new Promise((resolve) => {
        resolveUpload = resolve;
      }),
    );
    mocks.getPosition.mockResolvedValue(basePosition());

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByText("Upload candidate CVs");

    // 1. Staging list is NOT guarded
    const f1 = new File(["%PDF-1.4"], "cover.pdf", { type: "application/pdf" });
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [f1] },
    });
    expect(await screen.findByText("Upload CVs · 1 file")).toBeInTheDocument();
    const breadcrumbPositions = within(
      screen.getByRole("navigation", { name: "Breadcrumb" }),
    ).getByRole("link", { name: "Positions" });
    await user.click(breadcrumbPositions);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    // 2. Uploading state (C): clicking breadcrumb link opens LeaveGuardDialog
    await user.click(screen.getByRole("button", { name: "Generate 1 report" }));
    await waitFor(() => expect(mocks.uploadCvs).toHaveBeenCalledTimes(1));
    const clientId = (mocks.uploadCvs.mock.calls[0]?.[1] as { clientId: string }[])[0]!.clientId;

    await user.click(breadcrumbPositions);
    const uploadDialog = await screen.findByRole("alertdialog");
    expect(within(uploadDialog).getByText("Leave before the upload finishes?")).toBeInTheDocument();
    expect(within(uploadDialog).getByText(/1 file hasn't finished uploading/i)).toBeInTheDocument();
    await user.click(within(uploadDialog).getByRole("button", { name: "Stay" }));
    expect(mocks.push).not.toHaveBeenCalled();

    // 3. Processing state (B): clicking Sign out opens LeaveGuardDialog
    await act(async () => {
      resolveUpload({ accepted: [], rejected: [] });
    });
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    const procDialog = await screen.findByRole("alertdialog");
    expect(within(procDialog).getByText("Leave while 1 file is processing?")).toBeInTheDocument();
    await user.click(within(procDialog).getByRole("button", { name: "Stay" }));
    expect(mockSignOut).not.toHaveBeenCalled();

    // 4. Undecided state (A): browser popstate opens LeaveGuardDialog
    act(() => {
      emitEvent?.({ type: "job", clientId, job: { kind: "flagged", reason: "not_cv" } });
    });
    act(() => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    const popDialog = await screen.findByRole("alertdialog");
    expect(within(popDialog).getByText("Leave without deciding on 1 file?")).toBeInTheDocument();
    expect(within(popDialog).getByText(/1 not a CV/i)).toBeInTheDocument();
    await user.click(within(popDialog).getByRole("button", { name: "Stay and review" }));

    // 5. Confirming Leave anyway on Sign out proceeds with signOut
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    const signOutDialog = await screen.findByRole("alertdialog");
    await user.click(within(signOutDialog).getByRole("button", { name: "Leave anyway" }));
    expect(mockSignOut).toHaveBeenCalledTimes(1);
  });

  it("does not emit a regeneration success toast when all regenerating reports fail", async () => {
    const toastSuccessSpy = vi.spyOn(toast, "success");
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation((_id: string, onEvent: (ev: PositionEvent) => void) => {
      emitEvent = onEvent;
      return () => {};
    });

    const cand = baseCandidate({ id: "cand-1", fullName: "Ana Pereira", status: "ready", templateVersion: 4 });
    mocks.getPosition
      .mockResolvedValueOnce(basePosition({ activeTemplateVersion: 4, candidateCount: 1, readyCount: 1, candidates: [cand] }))
      .mockResolvedValue(
        basePosition({
          activeTemplateVersion: 4,
          candidateCount: 1,
          readyCount: 0,
          candidates: [{ ...cand, status: "failed" }],
        }),
      );

    render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByRole("button", { name: "Ana Pereira" });

    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-1", status: "extracting" });
    });
    expect(screen.getByRole("region", { name: "Regenerating reports" })).toBeInTheDocument();

    act(() => {
      emitEvent?.({ type: "report", candidateId: "cand-1", status: "failed" });
    });
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "Regenerating reports" })).not.toBeInTheDocument(),
    );
    expect(toastSuccessSpy).not.toHaveBeenCalled();
    toastSuccessSpy.mockRestore();
  });

  it("coalesces rapid ready and failed SSE events into a single debounced position reload", async () => {
    let emitEvent: ((ev: PositionEvent) => void) | null = null;
    mocks.subscribeToPosition.mockImplementation((_id: string, onEvent: (ev: PositionEvent) => void) => {
      emitEvent = onEvent;
      return () => {};
    });

    const candidates = [
      baseCandidate({ id: "cand-1", fullName: "Ana Pereira", status: "generating" }),
      baseCandidate({ id: "cand-2", fullName: "Henrik Dahl", status: "generating" }),
      baseCandidate({ id: "cand-3", fullName: "Maya Soren", status: "generating" }),
    ];
    mocks.getPosition.mockResolvedValue(
      basePosition({ candidateCount: 3, readyCount: 0, candidates }),
    );

    const { unmount } = render(
      <TooltipProvider>
        <PositionScreen positionId="pos-1" />
      </TooltipProvider>,
    );
    await screen.findByRole("button", { name: "Ana Pereira" });

    const callsAfterLoad = mocks.getPosition.mock.calls.length;
    vi.useFakeTimers();
    try {
      act(() => {
        emitEvent?.({ type: "report", candidateId: "cand-1", status: "ready" });
        emitEvent?.({ type: "report", candidateId: "cand-2", status: "ready" });
        emitEvent?.({ type: "report", candidateId: "cand-3", status: "failed" });
        emitEvent?.({
          type: "job",
          clientId: "cid-1",
          job: { kind: "ready", candidateId: "cand-4" },
          candidateName: "Nora Lind",
        });
      });

      // No immediate burst reloads before the debounce window elapses.
      expect(mocks.getPosition).toHaveBeenCalledTimes(callsAfterLoad);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(300);
      });
      expect(mocks.getPosition).toHaveBeenCalledTimes(callsAfterLoad + 1);

      // Unmounting cancels any pending debounced reload.
      act(() => {
        emitEvent?.({ type: "report", candidateId: "cand-1", status: "ready" });
      });
      unmount();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(350);
      });
      expect(mocks.getPosition).toHaveBeenCalledTimes(callsAfterLoad + 1);
    } finally {
      vi.useRealTimers();
    }
  });
});
