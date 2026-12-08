"use client";

import { RefreshCw } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { plural } from "@/lib/format";
import { differsFromActiveTemplate } from "@/lib/status";
import type { CandidateRow } from "@/lib/types";

interface RegenerateAllDialogProps {
  open: boolean;
  candidates: CandidateRow[];
  activeTemplateVersion: number;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
}

export function RegenerateAllDialog({
  open,
  candidates,
  activeTemplateVersion,
  onOpenChange,
  onConfirm,
}: RegenerateAllDialogProps) {
  const total = candidates.length;
  const older = candidates.filter((c) =>
    differsFromActiveTemplate(c.templateVersion, activeTemplateVersion),
  );
  const currentCount = total - older.length;
  const distinctOlderVersions = [...new Set(older.map((c) => c.templateVersion))];

  let body: string;
  if (older.length === 0) {
    body = `Every report already uses template v${activeTemplateVersion}. Regenerating rebuilds each one from its CV and sets today's date and you as Prepared by. New uploads to this position wait while it runs.`;
  } else {
    const olderPhrase =
      distinctOlderVersions.length === 1
        ? `${plural(older.length, "report")} ${older.length === 1 ? "uses" : "use"} template v${distinctOlderVersions[0]}`
        : `${plural(older.length, "report")} ${older.length === 1 ? "uses" : "use"} an older template`;
    body = `${olderPhrase} and ${currentCount} already ${currentCount === 1 ? "uses" : "use"} v${activeTemplateVersion}. All ${total} are rebuilt with v${activeTemplateVersion}, with today's date and you as Prepared by.`;
  }

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Regenerate all {plural(total, "report")}?</AlertDialogTitle>
          <AlertDialogDescription>{body}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>
            <RefreshCw strokeWidth={1.8} />
            Regenerate {plural(total, "report")}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
