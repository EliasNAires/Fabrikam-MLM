"use client";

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
import type { LeaveGuardCopy } from "@/lib/use-leave-guard";

interface LeaveGuardDialogProps {
  open: boolean;
  copy: LeaveGuardCopy;
  onStay: () => void;
  onLeave: () => void;
}

/** Custom Fabrikam leave confirmation modal shared by PositionScreen and TemplatesScreen. */
export function LeaveGuardDialog({ open, copy, onStay, onLeave }: LeaveGuardDialogProps) {
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && onStay()}>
      <AlertDialogContent className="max-w-md">
        <AlertDialogHeader>
          <AlertDialogTitle>{copy.title}</AlertDialogTitle>
          <AlertDialogDescription>{copy.body}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel onClick={onStay}>{copy.stayLabel}</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={onLeave}>
            {copy.leaveLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
