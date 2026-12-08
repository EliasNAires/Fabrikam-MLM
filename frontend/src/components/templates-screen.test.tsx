import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TemplatesScreen } from "@/components/templates/templates-screen";
import { TooltipProvider } from "@/components/ui/tooltip";
import * as data from "@/lib/data";
import type { TemplateDraft, TemplateVersion, User } from "@/lib/types";

const mockPush = vi.fn();
vi.mock("next/navigation", () => ({
  usePathname: () => "/templates",
  useRouter: () => ({ push: mockPush }),
}));

const mockSession = vi.fn<() => { user: User; expired: boolean; signOut: () => Promise<void>; reportError: (e: unknown) => string }>();
vi.mock("@/components/session", () => ({
  useSession: () => mockSession(),
}));

const manager: User = { id: "u-m", email: "daniel@fabrikam.example", name: "Daniel Okafor", role: "manager" };
const consultant: User = { id: "u-c", email: "clara@fabrikam.example", name: "Clara Whitfield", role: "consultant" };

const v1: TemplateVersion = {
  id: "t-1",
  versionNumber: 1,
  status: "active",
  fileName: "Fabrikam_v1.docx",
  fieldCount: 2,
  reportCount: 0,
  uploadedByName: "Daniel Okafor",
  createdAt: "2026-12-06T10:00:00Z",
};

const sampleDraft: TemplateDraft = {
  draftId: "draft-123",
  versionNumber: 2,
  fileName: "Fabrikam_v2.docx",
  activeVersionNumber: 1,
  dateFormat: "D MMMM YYYY",
  instructions: [],
  fields: [
    {
      key: "email",
      label: "Email",
      kind: "single",
      kindLabel: "Contact detail",
      lock: "contact",
      matchedKey: "email",
      matchKind: "same_label",
      rule: "leave_blank",
    },
  ],
  activeFields: [{ key: "email", label: "Email", rule: "leave_blank" }],
  droppedLabels: [],
};

describe("TemplatesScreen behavioral flows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockSession.mockReturnValue({
      user: manager,
      expired: false,
      signOut: vi.fn().mockResolvedValue(undefined),
      reportError: (e) => (e instanceof Error ? e.message : "Something went wrong."),
    });
  });

  it("blocks consultants from template management", () => {
    mockSession.mockReturnValue({
      user: consultant,
      expired: false,
      signOut: vi.fn().mockResolvedValue(undefined),
      reportError: () => "error",
    });

    render(
      <TooltipProvider>
        <TemplatesScreen />
      </TooltipProvider>,
    );
    expect(screen.getByRole("heading", { name: "Report templates", level: 1 })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Managers only", level: 2 })).toBeInTheDocument();
    expect(screen.getByText(/only managers can change the report template/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to positions" })).toHaveAttribute("href", "/");
  });

  it("renders 0 instead of a dash in the Reports column when zero reports exist", async () => {
    vi.spyOn(data, "listTemplates").mockResolvedValue([v1]);

    render(
      <TooltipProvider>
        <TemplatesScreen />
      </TooltipProvider>,
    );

    const row = (await screen.findByText("Fabrikam_v1.docx")).closest("tr")!;
    const cells = row.querySelectorAll("td");
    expect(cells[4]).toHaveTextContent("0");
    expect(cells[4]).not.toHaveTextContent("—");
  });

  it("calls cancelTemplateDraft when the manager cancels a draft", async () => {
    vi.spyOn(data, "listTemplates").mockResolvedValue([v1]);
    vi.spyOn(data, "uploadTemplate").mockResolvedValue(sampleDraft);
    const cancelSpy = vi.spyOn(data, "cancelTemplateDraft").mockResolvedValue(undefined);

    render(
      <TooltipProvider>
        <TemplatesScreen />
      </TooltipProvider>,
    );

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(fileInput, new File(["docx"], "Fabrikam_v2.docx"));

    expect(await screen.findByText(/review & confirm/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /cancel · keep v1/i }));

    expect(cancelSpy).toHaveBeenCalledWith("draft-123");
    expect(await screen.findByText("Upload a new template")).toBeInTheDocument();
  });

  it("exits an expired draft and prompts a fresh upload on 410 DraftExpiredError", async () => {
    vi.spyOn(data, "listTemplates").mockResolvedValue([v1]);
    vi.spyOn(data, "uploadTemplate").mockResolvedValue(sampleDraft);
    vi.spyOn(data, "confirmTemplateDraft").mockRejectedValue(
      new data.DraftExpiredError("This template draft expired. Please upload the .docx again."),
    );

    render(
      <TooltipProvider>
        <TemplatesScreen />
      </TooltipProvider>,
    );

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(fileInput, new File(["docx"], "Fabrikam_v2.docx"));
    expect(await screen.findByText(/review & confirm/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v2 active" }));
    expect(await screen.findByText(/draft expired/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /choose another file/i })).toBeInTheDocument();
  });

  it("opens LeaveGuardDialog on in-app navigation when an unconfirmed template draft is open", async () => {
    mockPush.mockClear();
    vi.spyOn(data, "listTemplates").mockResolvedValue([v1]);
    vi.spyOn(data, "uploadTemplate").mockResolvedValue(sampleDraft);

    render(
      <TooltipProvider>
        <TemplatesScreen />
      </TooltipProvider>,
    );

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(fileInput, new File(["docx"], "Fabrikam_v2.docx"));
    expect(await screen.findByText(/review & confirm/i)).toBeInTheDocument();

    // Clicking sidebar Positions link opens the custom LeaveGuardDialog
    await userEvent.click(screen.getByRole("link", { name: "Positions" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Leave without confirming v2?")).toBeInTheDocument();
    expect(
      within(dialog).getByText(/This draft isn't saved\. If you leave, v1 stays the active template/i),
    ).toBeInTheDocument();

    // Keep reviewing cancels navigation
    await userEvent.click(within(dialog).getByRole("button", { name: "Keep reviewing" }));
    expect(mockPush).not.toHaveBeenCalled();

    // Confirming Discard draft and leave proceeds to "/"
    await userEvent.click(screen.getByRole("link", { name: "Positions" }));
    const dialog2 = await screen.findByRole("alertdialog");
    await userEvent.click(within(dialog2).getByRole("button", { name: "Discard draft and leave" }));
    expect(mockPush).toHaveBeenCalledWith("/");
  });
});
