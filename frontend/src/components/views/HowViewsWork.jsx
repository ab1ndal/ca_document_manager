import React, { useMemo, useRef, useState } from "react";
import { ArrowLeft, BookOpen, CircleHelp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useItemKind } from "@/hooks/useItemKind";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import {
  BACK_TO_SUMMARY,
  CLOSE_HELP,
  GUIDE_LINK,
  GUIDE_TITLE,
  helpDescription,
  HELP_LINK,
  helpSummary,
  HELP_TITLE,
  inlineParts,
  parseGuide,
} from "@/lib/viewsHelp";
// One source for the repo and the app: the guide in docs/, read as text at build time.
import guideText from "../../../../docs/guides/views.md?raw";

function Inline({ text }) {
  return inlineParts(text).map((p, i) => {
    if (p.strong) return <strong key={i} className="font-semibold text-slate-900">{p.text}</strong>;
    if (p.em) return <em key={i}>{p.text}</em>;
    if (p.code) return <code key={i} className="rounded bg-slate-100 px-1 font-mono text-[0.85em]">{p.text}</code>;
    return <React.Fragment key={i}>{p.text}</React.Fragment>;
  });
}

const HEADING_CLASS = {
  1: "text-lg font-semibold text-slate-900",
  2: "pt-2 text-base font-semibold text-slate-900",
  3: "text-sm font-semibold text-slate-900",
};

/** The guide's blocks as plain elements; the guide's own title is the sheet title, so h1 is skipped. */
export function GuideBody({ blocks }) {
  return blocks.map((b, i) => {
    if (b.type === "heading") {
      if (b.level === 1) return null;
      const Tag = b.level === 2 ? "h3" : "h4";
      return (
        <Tag key={i} className={HEADING_CLASS[Math.min(b.level, 3)]}>
          <Inline text={b.text} />
        </Tag>
      );
    }
    if (b.type === "list") {
      const List = b.ordered ? "ol" : "ul";
      return (
        <List key={i} className={b.ordered ? "list-decimal space-y-1.5 pl-5" : "list-disc space-y-1.5 pl-5"}>
          {b.items.map((item, j) => (
            <li key={j}>
              <Inline text={item.text} />
              {item.children.length ? (
                <ul className="mt-1 list-[circle] space-y-1 pl-5">
                  {item.children.map((c, k) => (
                    <li key={k}><Inline text={c} /></li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </List>
      );
    }
    if (b.type === "table") {
      return (
        <div key={i} className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-slate-50 text-slate-700">
              <tr>
                {b.head.map((h, j) => (
                  <th key={j} scope="col" className="border-b border-slate-200 px-2.5 py-1.5 font-semibold"><Inline text={h} /></th>
                ))}
              </tr>
            </thead>
            <tbody>
              {b.rows.map((row, j) => (
                <tr key={j} className="border-t border-slate-100 align-top">
                  {row.map((c, k) => (
                    <td key={k} className="px-2.5 py-1.5"><Inline text={c} /></td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    return (
      <p key={i} className="text-pretty">
        <Inline text={b.text} />
      </p>
    );
  });
}

/**
 * "How views work": a link in the Edit views header opening a side panel with the short help;
 * "Read the full guide" shows docs/guides/views.md in the same panel. Esc or ✕ closes it and
 * focus goes back to the link (Radix returns it to the trigger). Static words: lib/viewsHelp.js.
 */
export default function HowViewsWork() {
  const ui = useItemKind();
  const [open, setOpen] = useState(false);
  const [guide, setGuide] = useState(false);
  const blocks = useMemo(() => (guide ? parseGuide(guideText) : null), [guide]);
  const contentRef = useRef(null);

  const change = (next) => {
    setOpen(next);
    if (!next) setGuide(false); // opens on the summary next time
  };
  // Switching between summary and guide puts focus on the panel top, so reading starts there.
  const show = (asGuide) => {
    setGuide(asGuide);
    contentRef.current?.focus();
  };

  return (
    <Sheet open={open} onOpenChange={change}>
      <SheetTrigger asChild>
        <Button variant="link" className="h-auto gap-1.5 p-0 text-sm font-medium text-sky-700">
          <CircleHelp className="h-4 w-4" aria-hidden="true" />
          {HELP_LINK}
        </Button>
      </SheetTrigger>
      <SheetContent
        ref={contentRef}
        tabIndex={-1}
        closeLabel={CLOSE_HELP}
        className={guide ? "sm:w-[min(40rem,94vw)]" : undefined}
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          contentRef.current?.focus();
        }}
      >
        <SheetHeader>
          <SheetTitle>{guide ? GUIDE_TITLE : HELP_TITLE}</SheetTitle>
          <SheetDescription>{helpDescription(ui)}</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-6 py-5 text-sm leading-relaxed text-slate-700">
          {guide ? (
            <>
              <Button variant="ghost" size="sm" className="-ml-2 gap-1.5 text-slate-700" onClick={() => show(false)}>
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                {BACK_TO_SUMMARY}
              </Button>
              <GuideBody blocks={blocks} />
            </>
          ) : (
            <>
              {helpSummary(ui).map((line) => (
                <p key={line} className="text-pretty">{line}</p>
              ))}
              <Button variant="outline" size="sm" className="mt-2 gap-1.5" onClick={() => show(true)}>
                <BookOpen className="h-4 w-4" aria-hidden="true" />
                {GUIDE_LINK}
              </Button>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
