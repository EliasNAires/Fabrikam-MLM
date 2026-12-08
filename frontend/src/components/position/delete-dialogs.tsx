"use client";

import { Loader2, Trash2 } from "lucide-react";
import { useState } from "react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { plural } from "@/lib/format";

/** Runs a confirm action, keeping the dialog open with the error inline if it fails. */
function useConfirmAction(action: () => Promise<void>) {
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setRunning(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Something went wrong. Try again.");
    } finally {
      setRunning(false);
    }
  };
  const reset = () => setError(null);
  return { running, error, run, reset };
}

function InlineError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p role="alert" className="text-xs text-danger">
      {message}
    </p>
  );
}

interface DeletePositionDialogProps {
  open: boolean;
  position: { jobTitle: string; hiringCompany: string; candidateCount: number; readyCount?: number };
  onOpenChange: (open: boolean) => void;
  onConfirm: () => Promise<void>;
}

/** Manager only. `onConfirm` rejects with a displayable message on failure. Type-to-confirm when candidates exist. */
export function DeletePositionDialog({ open, position, onOpenChange, onConfirm }: DeletePositionDialogProps) {
  const [typed, setTyped] = useState("");
  const { running: deleting, error, run, reset } = useConfirmAction(onConfirm);
  const hasCandidates = position.candidateCount > 0;
  const reportCount = position.readyCount ?? position.candidateCount;
  const canConfirm = !hasCandidates || typed.trim() === position.jobTitle.trim();

  const close = (next: boolean) => {
    if (!next) {
      setTyped("");
      reset();
    }
    onOpenChange(next);
  };

  return (
    <AlertDialog open={open} onOpenChange={close}>
      <AlertDialogContent className="sm:max-w-[480px]">
        <AlertDialogHeader className="flex-row items-start gap-3 text-left">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-danger-bg text-danger">
            <Trash2 className="size-4" strokeWidth={1.8} aria-hidden />
          </span>
          <div className="min-w-0 space-y-1">
            <AlertDialogTitle className="break-words text-lg">
              Delete &quot;{position.jobTitle}&quot;?
            </AlertDialogTitle>
            <AlertDialogDescription>
              {hasCandidates ? (
                <>
                  This permanently deletes{" "}
                  <strong className="font-semibold text-foreground">{plural(position.candidateCount, "candidate")}</strong>
                  , their CVs and{" "}
                  <strong className="font-semibold text-foreground">{plural(reportCount, "report")}</strong> for{" "}
                  {position.hiringCompany}. You can&apos;t undo this.
                </>
              ) : (
                "This position has no candidates. It's removed for everyone."
              )}
            </AlertDialogDescription>
          </div>
        </AlertDialogHeader>
        <form
          className="space-y-2"
          onSubmit={async (e) => {
            e.preventDefault();
            if (canConfirm) await run();
          }}
        >
          {hasCandidates && (
            <>
              <Label htmlFor="confirm-position-name" className="block text-[13px] font-normal text-muted-foreground">
                Type <strong className="font-semibold break-words text-foreground">{position.jobTitle}</strong> to confirm
              </Label>
              <Input
                id="confirm-position-name"
                autoFocus
                autoComplete="off"
                spellCheck={false}
                placeholder="Type the position name"
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
              />
            </>
          )}
          <InlineError message={error} />
          <AlertDialogFooter className="pt-3">
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <Button type="submit" variant="destructive" disabled={!canConfirm || deleting}>
              {deleting ? <Loader2 className="animate-spin" /> : <Trash2 strokeWidth={1.8} />}
              {deleting ? "Deleting…" : "Delete position"}
            </Button>
          </AlertDialogFooter>
        </form>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** Manager only (state I). */
export function DeleteCandidateDialog({
  candidateName,
  onOpenChange,
  onConfirm,
}: {
  candidateName: string | null;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => Promise<void>;
}) {
  const { running: deleting, error, run, reset } = useConfirmAction(onConfirm);
  return (
    <AlertDialog
      open={candidateName !== null}
      onOpenChange={(next) => {
        if (!next) reset();
        onOpenChange(next);
      }}
    >
      <AlertDialogContent className="sm:max-w-[440px]">
        <AlertDialogHeader className="text-left">
          <AlertDialogTitle className="text-lg">Delete {candidateName}?</AlertDialogTitle>
          <AlertDialogDescription>The CV and report are deleted for good. This can&apos;t be undone.</AlertDialogDescription>
        </AlertDialogHeader>
        <InlineError message={error} />
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={deleting}
            onClick={run}
          >
            {deleting && <Loader2 className="animate-spin" />}
            Delete candidate
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
