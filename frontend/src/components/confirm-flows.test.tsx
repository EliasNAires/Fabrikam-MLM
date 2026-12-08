import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DeletePositionDialog } from "@/components/position/delete-dialogs";
import { NewPositionDialog } from "@/components/positions/new-position-dialog";
import { ReviewConfirm } from "@/components/templates/review-confirm";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { TemplateDraft, TemplateEditSchema } from "@/lib/types";

describe("Delete position (type-to-confirm)", () => {
  const position = { jobTitle: "Chief Financial Officer", hiringCompany: "Halden Maritime Group", candidateCount: 4, readyCount: 3 };

  it("keeps Delete disabled until the position name is typed exactly, with non-prefilled placeholder and auto-focus", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<DeletePositionDialog open position={position} onOpenChange={vi.fn()} onConfirm={onConfirm} />);

    expect(screen.getByRole("heading", { name: 'Delete "Chief Financial Officer"?' })).toBeInTheDocument();
    expect(screen.getByText(/4 candidates/i)).toBeInTheDocument();
    expect(screen.getByText(/3 reports/i)).toBeInTheDocument();
    const deleteButton = screen.getByRole("button", { name: "Delete position" });
    const input = screen.getByLabelText(/type chief financial officer to confirm/i);
    expect(input).toHaveAttribute("placeholder", "Type the position name");
    expect(input).toHaveFocus();

    await userEvent.type(input, "Chief Financial");
    expect(deleteButton).toBeDisabled();

    await userEvent.type(input, " Officer");
    expect(deleteButton).toBeEnabled();
    await userEvent.click(deleteButton);
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("skips type-to-confirm when the position has 0 candidates", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <DeletePositionDialog
        open
        position={{ ...position, candidateCount: 0, readyCount: 0 }}
        onOpenChange={vi.fn()}
        onConfirm={onConfirm}
      />,
    );

    expect(screen.getByText(/this position has no candidates/i)).toBeInTheDocument();
    expect(screen.queryByPlaceholderText("Type the position name")).not.toBeInTheDocument();
    const deleteButton = screen.getByRole("button", { name: "Delete position" });
    expect(deleteButton).toBeEnabled();
    await userEvent.click(deleteButton);
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("clears a prior error when closed and reopened", async () => {
    const onConfirm = vi.fn().mockRejectedValue(new Error("Server busy"));
    const onOpenChange = vi.fn();
    const { rerender } = render(
      <DeletePositionDialog open position={position} onOpenChange={onOpenChange} onConfirm={onConfirm} />,
    );

    await userEvent.type(screen.getByLabelText(/type chief financial officer to confirm/i), "Chief Financial Officer");
    await userEvent.click(screen.getByRole("button", { name: "Delete position" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Server busy");

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    rerender(<DeletePositionDialog open={false} position={position} onOpenChange={onOpenChange} onConfirm={onConfirm} />);
    rerender(<DeletePositionDialog open position={position} onOpenChange={onOpenChange} onConfirm={onConfirm} />);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("NewPositionDialog", () => {
  it("enforces maxLength=120, shows character counter from 100 chars, and trims on submit", async () => {
    const onCreate = vi.fn().mockResolvedValue(null);
    render(<NewPositionDialog open onOpenChange={vi.fn()} onCreate={onCreate} />);

    const titleInput = screen.getByLabelText("Job title");
    const companyInput = screen.getByLabelText("Hiring company");
    expect(titleInput).toHaveAttribute("maxlength", "120");
    expect(companyInput).toHaveAttribute("maxlength", "120");
    expect(screen.queryByText(/\/ 120/)).not.toBeInTheDocument();

    const longTitle = "A".repeat(105);
    await userEvent.type(titleInput, `  ${longTitle}  `);
    expect(screen.getByText("109 / 120")).toBeInTheDocument();

    await userEvent.type(companyInput, "  Nordic Group  ");
    await userEvent.click(screen.getByRole("button", { name: "Create position" }));

    expect(onCreate).toHaveBeenCalledWith({
      jobTitle: longTitle,
      hiringCompany: "Nordic Group",
    });
  });
});

const draft: TemplateDraft = {
  draftId: "d1",
  versionNumber: 4,
  fileName: "Fabrikam Candidate Report 2027.docx",
  activeVersionNumber: 3,
  dateFormat: "D MMMM YYYY",
  instructions: [
    {
      id: "inst_1",
      type: "ordering",
      scope: { sectionKey: "education", fieldKey: null, label: "Education" },
      text: "List education oldest first",
      anchors: ["p18"],
      dismissed: false,
    },
    {
      id: "inst_2",
      type: "formatting",
      scope: { sectionKey: "education", fieldKey: null, label: "Education" },
      text: "Highest degree in bold.",
      anchors: ["p19"],
      dismissed: false,
    },
    {
      id: "inst_3",
      type: "content_guidance",
      scope: { sectionKey: null, fieldKey: null, label: null },
      text: "Keep entries concise.",
      anchors: ["p20"],
      dismissed: false,
    },
  ],
  activeFields: [
    { key: "f-email", label: "Email", rule: "leave_blank" },
    { key: "f-courses", label: "Courses", rule: "remove_line" },
    { key: "f-position", label: "Current position", rule: "leave_blank" },
    { key: "f-education", label: "Education", rule: "remove_line" },
    { key: "f-family", label: "Family status", rule: "remove_line" },
  ],
  droppedLabels: ["Family status"],
  fields: [
    { key: "f-email", label: "Email", kind: "single", kindLabel: "Contact detail", section: "Personal", lock: "contact", matchedKey: "f-email", matchKind: "same_label", rule: "leave_blank" },
    { key: "f-courses", label: "Courses", kind: "list", kindLabel: "List", section: "Qualifications", lock: null, matchedKey: "f-courses", matchKind: "same_label", rule: "remove_line" },
    { key: "d-role", label: "Current role", kind: "single", kindLabel: "Single value", section: "Career", lock: null, matchedKey: "f-position", matchKind: "suggested", rule: "leave_blank" },
    { key: "d-academic", label: "Academic background", kind: "section_list", kindLabel: "Section · list", section: "Education", lock: null, matchedKey: "f-education", matchKind: "suggested", rule: "remove_line" },
    { key: "d-notice", label: "Notice period", kind: "single", kindLabel: "Single value", section: "Personal", lock: null, matchedKey: null, matchKind: "new", rule: "leave_blank" },
    {
      key: "d-comments",
      label: "Consultant comments",
      kind: "single",
      kindLabel: "Filled in by hand",
      section: "Comments",
      lock: "manual",
      matchedKey: null,
      matchKind: "new",
      rule: "leave_blank",
      placeholder: "[Write your comments on the candidate here.]",
    },
  ],
};

const editSchema: TemplateEditSchema = {
  templateId: "t-5",
  versionNumber: 5,
  nextVersionNumber: 6,
  fileName: "Fabrikam candidate report.docx",
  dateFormatDetected: null,
  dateFormat: null,
  fields: [
    {
      key: "f-email",
      label: "Email",
      kind: "single",
      kindLabel: "Contact detail",
      section: "Personal Details",
      lock: "contact",
      rule: "leave_blank",
      dismissed: false,
    },
    {
      key: "f-education",
      label: "Education",
      kind: "section_list",
      kindLabel: "Section · list",
      section: "Education",
      lock: null,
      rule: "leave_blank",
      dismissed: false,
    },
    {
      key: "f-hobbies",
      label: "Hobbies",
      kind: "single",
      kindLabel: "Single value",
      section: "Personal Details",
      lock: null,
      rule: "remove_line",
      dismissed: true,
    },
    {
      key: "f-comments",
      label: "Consultant comments",
      kind: "single",
      kindLabel: "Filled in by hand",
      section: "Comments",
      lock: "manual",
      rule: "leave_blank",
      placeholder: "[Write your comments on the candidate here.]",
      dismissed: false,
    },
  ],
  instructions: [
    {
      id: "inst_1",
      type: "ordering",
      scope: { sectionKey: "education", fieldKey: null, label: "Education" },
      text: "List from oldest to most recent.",
      anchors: ["p5"],
      dismissed: false,
    },
    {
      id: "inst_2",
      type: "content_guidance",
      scope: { sectionKey: "career", fieldKey: null, label: "Professional Career" },
      text: "Only the last 10 years.",
      anchors: ["p9"],
      dismissed: true,
    },
  ],
};

const renderWithTooltips = (ui: React.ReactElement) => render(<TooltipProvider>{ui}</TooltipProvider>);
const rowFor = (label: string) => screen.getByText(label, { selector: "p" }).closest("tr")!;

describe("Review & confirm a template draft (New upload & Edit rules)", () => {
  it("renders diff-first fields with unchanged collapsed, typed/scoped instructions, and Cover details", async () => {
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);

    // Info alert explains D13 rule carryover
    expect(
      screen.getByText(/Matching carries each field's missing-field rule over from v3\. Only what changed is listed\./i),
    ).toBeInTheDocument();

    // Diff items (to check, new) are visible without subheader noise; unchanged & removed are tucked in the collapsible
    expect(screen.getByText("Current role")).toBeInTheDocument();
    expect(screen.getByText("Notice period")).toBeInTheDocument();
    expect(screen.queryByText("TO CHECK")).not.toBeInTheDocument();
    expect(screen.queryByText("REMOVED")).not.toBeInTheDocument();
    expect(screen.queryByText("Courses")).not.toBeInTheDocument();
    expect(screen.queryByText(/Not in v4 \(in v3\): Family status/i)).not.toBeInTheDocument();

    // Expand unchanged group: match is plain text + Change button, removed fields sit quietly at the bottom
    const unchangedTrigger = screen.getByRole("button", { name: /2 unchanged fields/i });
    await userEvent.click(unchangedTrigger);
    expect(screen.getByText("Courses")).toBeInTheDocument();
    expect(screen.getByText(/Not in v4 \(in v3\): Family status/i)).toBeInTheDocument();
    const coursesRow = within(rowFor("Courses"));
    expect(coursesRow.getByText(/Same as in v3/i)).toBeInTheDocument();

    // Override rule on Courses -> shows Changed from v3 + Reset, and collapsed header counts it
    await userEvent.click(coursesRow.getByRole("radio", { name: "Keep blank" }));
    expect(coursesRow.getByText("Changed from v3")).toBeInTheDocument();
    expect(coursesRow.getByRole("button", { name: "Reset" })).toBeInTheDocument();

    // Collapse again -> header surfaces the changed rule count
    await userEvent.click(screen.getByRole("button", { name: /2 unchanged fields · 1 rule changed/i }));
    expect(screen.queryByText("Courses")).not.toBeInTheDocument();

    // Expand again and click Change -> swaps plain text for Select
    await userEvent.click(screen.getByRole("button", { name: /2 unchanged fields · 1 rule changed/i }));
    await userEvent.click(within(rowFor("Courses")).getByRole("button", { name: "Change" }));
    expect(within(rowFor("Courses")).getByRole("combobox")).toBeInTheDocument();

    // Typed and scoped Instructions card
    expect(screen.getByRole("heading", { name: /Instructions \(not printed\) · 3/i })).toBeInTheDocument();
    expect(screen.getByText("Ordering")).toBeInTheDocument();
    expect(screen.getByText("Formatting")).toBeInTheDocument();
    expect(screen.getByText("Content guidance")).toBeInTheDocument();
    expect(screen.getByText("Whole report")).toBeInTheDocument();

    // Cover details card
    expect(screen.getByRole("heading", { name: "Cover details" })).toBeInTheDocument();
    expect(screen.getByText("Found in the template")).toBeInTheDocument();
    expect(screen.getByText("Email of the person who generates the report")).toBeInTheDocument();
  });

  it("renders explicit empty-state instructions and null date_format default when absent", () => {
    const emptyDraft: TemplateDraft = {
      ...draft,
      dateFormat: null,
      instructions: [],
    };
    renderWithTooltips(<ReviewConfirm draft={emptyDraft} onConfirm={vi.fn()} onCancel={vi.fn()} />);

    expect(screen.getByRole("heading", { name: /Instructions \(not printed\) · 0/i })).toBeInTheDocument();
    expect(
      screen.getByText(/No formatting, ordering or content instructions found in this template\./i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No date example in the template, so reports use the default\./i),
    ).toBeInTheDocument();
  });

  it("locks contact details and hand-filled slots as Always kept with no Dismiss button", async () => {
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);

    // Manual slot is in the Fields table (New) with Always kept and no Dismiss
    const manualRow = within(rowFor("Consultant comments"));
    expect(manualRow.getByText("Always kept")).toBeInTheDocument();
    expect(manualRow.queryByRole("group")).not.toBeInTheDocument();
    expect(manualRow.queryByRole("button", { name: /Dismiss/i })).not.toBeInTheDocument();

    // Contact field inside unchanged group also shows Always kept and no Dismiss
    await userEvent.click(screen.getByRole("button", { name: /2 unchanged fields/i }));
    const emailRow = within(rowFor("Email"));
    expect(emailRow.getByText("Always kept")).toBeInTheDocument();
    expect(emailRow.queryByRole("group")).not.toBeInTheDocument();
    expect(emailRow.queryByRole("button", { name: /Dismiss/i })).not.toBeInTheDocument();
  });

  it("offers section-level choices on section rows and line-level ones on single values", () => {
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(within(rowFor("Academic background")).getByRole("radio", { name: "Remove section" })).toBeChecked();
    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Keep blank" })).toBeChecked();
  });

  it("counts suggested matches that still need a look until the manager opens and confirms or changes one", async () => {
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByText("2 suggested matches still need a look")).toBeInTheDocument();

    // Opening and re-selecting the already-matched option confirms it
    await userEvent.click(within(rowFor("Current role")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "Current position" }));
    expect(screen.getByText("1 suggested match still needs a look")).toBeInTheDocument();

    // Changing the remaining suggested match clears the count completely
    await userEvent.click(within(rowFor("Academic background")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "New field" }));
    expect(screen.getByText("Every match has been checked")).toBeInTheDocument();
  });

  it("supports Dismiss and Undo on unlocked CV fields and instructions, and disables Dismiss on the last remaining CV field", async () => {
    const onConfirm = vi.fn();
    const minimalDraft: TemplateDraft = {
      ...draft,
      activeVersionNumber: 0,
      activeFields: [],
      droppedLabels: [],
      fields: [
        { key: "d-role", label: "Current role", kind: "single", kindLabel: "Single value", lock: null, matchedKey: null, matchKind: "new", rule: "leave_blank" },
        { key: "d-notice", label: "Notice period", kind: "single", kindLabel: "Single value", lock: null, matchedKey: null, matchKind: "new", rule: "leave_blank" },
      ],
    };
    renderWithTooltips(<ReviewConfirm draft={minimalDraft} onConfirm={onConfirm} onCancel={vi.fn()} />);

    // Dismiss Notice period -> only 1 CV field left, so Current role's Dismiss button must be disabled
    await userEvent.click(screen.getByRole("button", { name: "Dismiss Notice period" }));
    expect(screen.getByRole("button", { name: "Dismiss Current role" })).toBeDisabled();

    // Dismiss one instruction
    await userEvent.click(screen.getByRole("button", { name: "Dismiss instruction List education oldest first" }));
    expect(screen.getByText("Dismissed · reports ignore it")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v4 active" }));

    const confirmed: TemplateDraft = onConfirm.mock.calls[0][0];
    expect(confirmed.fields.map((f) => f.key)).toEqual(["d-role"]);
    expect(confirmed.instructions.map((i) => i.id)).toEqual(["inst_2", "inst_3"]);
  });

  it("confirms with the manager's missing-field and cover date choices", async () => {
    const onConfirm = vi.fn();
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={onConfirm} onCancel={vi.fn()} />);
    await userEvent.click(within(rowFor("Notice period")).getByRole("radio", { name: "Remove line" }));

    // Change cover date format
    await userEvent.click(screen.getByRole("combobox", { name: "Cover date format" }));
    await userEvent.click(screen.getByRole("option", { name: /DD\/MM\/YYYY/i }));

    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v4 active" }));

    const confirmed: TemplateDraft = onConfirm.mock.calls[0][0];
    expect(confirmed.fields.find((f) => f.key === "d-notice")?.rule).toBe("remove_line");
    expect(confirmed.dateFormat).toBe("DD/MM/YYYY");
  });

  it("carries over the active field's rule and clears the removed footer note when rematched", async () => {
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: /2 unchanged fields/i }));
    expect(screen.getByText(/Not in v4 \(in v3\): Family status/i)).toBeInTheDocument();
    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Keep blank" })).toBeChecked();

    await userEvent.click(within(rowFor("Notice period")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "Family status" }));

    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Remove line" })).toBeChecked();
    expect(screen.queryByText(/Not in v4 \(in v3\):/i)).not.toBeInTheDocument();
  });

  it("clears a restored field's match on Undo if another field claimed that active key", async () => {
    const onConfirm = vi.fn();
    renderWithTooltips(<ReviewConfirm draft={draft} onConfirm={onConfirm} onCancel={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: "Dismiss Current role" }));
    await userEvent.click(within(rowFor("Notice period")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "Current position" }));
    await userEvent.click(screen.getByRole("button", { name: "Undo dismiss Current role" }));

    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v4 active" }));

    const confirmed: TemplateDraft = onConfirm.mock.calls[0][0];
    expect(confirmed.fields.find((f) => f.key === "d-notice")?.matchedKey).toBe("f-position");
    expect(confirmed.fields.find((f) => f.key === "d-role")?.matchedKey).toBeNull();
  });

  it("supports Edit rules mode: zero changes disables Save, restoring dismissed items and toggling rules enables Save as v6", async () => {
    const onSaveRevision = vi.fn();
    const onDirtyChange = vi.fn();
    renderWithTooltips(
      <ReviewConfirm
        mode="edit"
        editSchema={editSchema}
        onSaveRevision={onSaveRevision}
        onCancel={vi.fn()}
        onDirtyChange={onDirtyChange}
      />,
    );

    expect(screen.getByRole("heading", { name: "Edit rules · v5" })).toBeInTheDocument();
    expect(screen.getByText(/Same \.docx as v5, no AI needed/i)).toBeInTheDocument();
    const saveBtn = screen.getByRole("button", { name: "Save as v6" });
    expect(saveBtn).toBeDisabled();
    expect(screen.getByText("No changes yet")).toBeInTheDocument();

    // Flip Education rule -> enables Save and shows Changed from v5
    await userEvent.click(within(rowFor("Education")).getByRole("radio", { name: "Remove section" }));
    expect(within(rowFor("Education")).getByText("Changed from v5")).toBeInTheDocument();
    expect(saveBtn).toBeEnabled();
    expect(screen.getByText("1 change")).toBeInTheDocument();

    // Expand Dismissed (1) in Fields card and restore Hobbies
    const dismissedFieldsTriggers = screen.getAllByRole("button", { name: /Dismissed \(1\)/i });
    await userEvent.click(dismissedFieldsTriggers[0]!);
    await userEvent.click(screen.getByRole("button", { name: "Restore Hobbies" }));
    expect(screen.getByText("2 changes")).toBeInTheDocument();

    // Expand Dismissed (1) in Instructions card and restore instruction
    await userEvent.click(screen.getByRole("button", { name: /Dismissed \(1\)/i }));
    await userEvent.click(screen.getByRole("button", { name: /Restore instruction Only the last 10 years/i }));
    expect(screen.getByText("3 changes")).toBeInTheDocument();

    await userEvent.click(saveBtn);
    expect(onSaveRevision).toHaveBeenCalledWith({
      fields: [
        { key: "f-email", rule: "leave_blank", dismissed: false },
        { key: "f-education", rule: "remove_line", dismissed: false },
        { key: "f-hobbies", rule: "remove_line", dismissed: false },
        { key: "f-comments", rule: "leave_blank", dismissed: false },
      ],
      instructions: [
        { id: "inst_1", dismissed: false },
        { id: "inst_2", dismissed: false },
      ],
      dateFormat: null,
    });
  });

  it("renders a 409 conflict alert with recovery button when active version drifted", async () => {
    const onReloadActive = vi.fn();
    renderWithTooltips(
      <ReviewConfirm
        mode="edit"
        editSchema={editSchema}
        onSaveRevision={vi.fn()}
        onCancel={vi.fn()}
        onReloadActive={onReloadActive}
        conflict={{
          activeVersionNumber: 6,
          message: "v6 became active while you were reviewing. Nothing was saved.",
        }}
      />,
    );

    expect(screen.getByText(/v6 became active while you were reviewing/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Start again from v6" }));
    expect(onReloadActive).toHaveBeenCalledOnce();
  });
});
