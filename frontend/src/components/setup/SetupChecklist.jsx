import React, { useId, useState } from "react";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Note, Section } from "@/components/setup/parts";
import { goToSection } from "@/lib/focus";
import { describeSetupError, patchProjectStatus } from "@/lib/setup";
import {
  ACTIVATE_LABEL,
  CHECKLIST_TITLE,
  READY_STEPS_HINT,
  checklistSteps,
  progressText,
  readyToActivate,
} from "@/lib/setupChecklist";
import { cn } from "@/lib/utils";

const STATE_WORDS = { done: "done", todo: "to do", checking: "checking", unknown: "couldn't check" };

/** The step's marker: its number while open, a tick when done, a warning when it couldn't be checked. */
function Marker({ n, state }) {
  if (state === "done") return <CheckCircle2 className="h-6 w-6 shrink-0 text-emerald-600" aria-hidden="true" />;
  if (state === "unknown") return <AlertTriangle className="h-6 w-6 shrink-0 p-0.5 text-amber-600" aria-hidden="true" />;
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid h-6 w-6 shrink-0 place-items-center rounded-full border text-xs font-semibold tabular-nums",
        state === "checking" ? "border-slate-200 text-slate-400" : "border-slate-300 bg-white text-slate-700"
      )}
    >
      {n}
    </span>
  );
}

function Step({ n, step }) {
  const open = step.state === "todo" || step.state === "unknown";
  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <Marker n={n} state={step.state} />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">
          {open ? (
            <a
              href={`#${step.target}`}
              onClick={(e) => {
                if (goToSection(step.target)) e.preventDefault();
              }}
              className="rounded-sm text-sky-800 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
            >
              {step.title}
            </a>
          ) : (
            <span className={step.state === "done" ? "text-slate-700" : "text-slate-500"}>{step.title}</span>
          )}
          <span className="sr-only">{`, step ${n}, ${STATE_WORDS[step.state]}`}</span>
          {step.optional ? <span className="ml-2 text-xs font-normal text-slate-500">Optional</span> : null}
        </p>
        <p className={cn("mt-0.5 text-sm text-pretty", step.state === "unknown" ? "text-amber-800" : "text-slate-500")}>{step.text}</p>
      </div>
    </li>
  );
}

/**
 * "Set up this project": the steps to a working project, ticked from data the setup page
 * already has, each open step linking to its section. "Make project active" sends the same
 * status PATCH as the Project status section, enabled once steps 1-5 are done (the optional
 * field names never block). `members` / `missingNames` / `views`: see `checklistSteps`.
 */
export default function SetupChecklist({ api, project, detailReady, members, missingNames, views = null, onActivated, onToast }) {
  const hintId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const steps = checklistSteps({ project, detailReady, members, missingNames, views });
  const ready = readyToActivate(steps);

  const activate = async () => {
    if (!ready || busy) return;
    setBusy(true);
    setError("");
    try {
      await patchProjectStatus(api, "active");
      onToast("The project is active. Everyone on it can work with its RFIs.", "success");
      await onActivated();
    } catch (err) {
      setError(describeSetupError(err, "Couldn't make the project active — please try again."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section
      id="setup-checklist"
      title={CHECKLIST_TITLE}
      description="Members see “Setup incomplete” until the project is active."
      actions={<span className="text-sm font-medium text-slate-600 tabular-nums">{progressText(steps)}</span>}
      className="border-sky-200"
    >
      <ol className="divide-y divide-slate-100 rounded-xl border border-slate-200">
        {steps.map((s, i) => (
          <Step key={s.key} n={i + 1} step={s} />
        ))}
      </ol>
      {error ? <Note tone="error" className="mt-4">{error}</Note> : null}
      <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2">
        <Button onClick={activate} disabled={!ready || busy} aria-busy={busy || undefined} aria-describedby={hintId}>
          {busy ? "Activating…" : ACTIVATE_LABEL}
        </Button>
        <p id={hintId} className="text-sm text-slate-500">
          {ready ? "Everyone on the project can then work with its RFIs." : READY_STEPS_HINT}
        </p>
      </div>
    </Section>
  );
}
