import { Check } from "lucide-react";
import type { Stage } from "@/lib/status";
import { cn } from "@/lib/utils";

const STEPS = [
  { stage: "checking", label: "Checking" },
  { stage: "reading", label: "Reading CV" },
  { stage: "building", label: "Building report" },
] as const;

const ORDER: Stage[] = ["waiting", "checking", "reading", "building", "done"];

/**
 * The signature stage line: Checking → Reading CV → Building report.
 * Shown wherever a report is built (upload, regenerate, regenerate all) and nowhere else.
 * Decorative for assistive tech: the row's status badge carries the live text.
 */
export function ProcessingSteps({ stage }: { stage: Stage }) {
  const current = ORDER.indexOf(stage);
  return (
    <ol aria-hidden className="flex items-center gap-2 text-[13px]">
      {STEPS.map((step, index) => {
        const position = ORDER.indexOf(step.stage);
        const state = position < current ? "done" : position === current ? "current" : "todo";
        return (
          <li key={step.stage} className="flex items-center gap-2">
            {index > 0 && <span className="h-px w-3 bg-border" />}
            <StepMark state={state} />
            <span
              className={cn(
                state === "done" && "text-success",
                state === "current" && "font-medium text-foreground",
                state === "todo" && "text-muted-foreground",
              )}
            >
              {step.label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function StepMark({ state }: { state: "done" | "current" | "todo" }) {
  if (state === "done") {
    return (
      <span className="flex size-3.5 items-center justify-center rounded-full bg-success text-white">
        <Check className="size-2.5" strokeWidth={3} />
      </span>
    );
  }
  if (state === "current") {
    // Navy three-quarter ring.
    return (
      <span className="size-3.5 rounded-full border-[1.5px] border-primary border-t-transparent motion-safe:animate-spin" />
    );
  }
  return <span className="size-3.5 rounded-full border-[1.5px] border-border" />;
}
