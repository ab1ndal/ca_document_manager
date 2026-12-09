// "How views work": the in-app help of Edit views (components/views/HowViewsWork.jsx). The short
// summary's words, and a tiny reader for the full guide (docs/guides/views.md, imported raw):
// headings, paragraphs, bullet / numbered lists (one level of nesting), tables and inline
// **bold**, *italic* and `code`. Nothing else of Markdown is needed by the guide; no dependency.

export const HELP_LINK = "How views work";
export const HELP_TITLE = "How views work";
export const GUIDE_LINK = "Read the full guide";
export const GUIDE_TITLE = "The full guide";
export const BACK_TO_SUMMARY = "Back to the summary";
export const CLOSE_HELP = "Close help";

/** The panel's subtitle in the page's kind (`ui` from itemKinds: countMany "RFIs" / "submittals"). */
export const helpDescription = (ui) => `What decides which ${ui.countMany} a view lists.`;

/** The short help (about 150 words) in the page's kind, one paragraph per entry. */
export const helpSummary = (ui) => [
  `A view lists ${ui.countMany} NYA took part in. Which ones those are is set once for the project, on Project setup: the Scope and the "Received by NYA" rule. Each view's rule then picks its share.`,
  "A label view finds a label your team writes, such as INC 3, Phase 2 or Package B, in the places you tick: the label field, the type or the title.",
  `When those places disagree, or the label is only in the question, the ${ui.countOne} goes to Needs review. Accept or Reject there counts for everyone on the project.`,
  `"Narrow this view" adds extra conditions: the view then lists only its ${ui.countMany} that also match them.`,
  "The columns a view shows are set in Table columns, on the main page.",
];

const HEADING = /^(#{1,6})\s+(.*)$/;
const BULLET = /^(\s*)[-*]\s+(.*)$/;
const NUMBERED = /^(\s*)\d+[.)]\s+(.*)$/;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

const cells = (line) =>
  line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());

/**
 * The guide as blocks: {type: "heading", level, text} | {type: "paragraph", text} |
 * {type: "list", ordered, items: [{text, children: [text]}]} | {type: "table", head, rows}.
 * Texts are still inline Markdown (see `inlineParts`).
 */
export function parseGuide(md) {
  const lines = String(md ?? "").replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const h = HEADING.exec(line);
    if (h) {
      blocks.push({ type: "heading", level: h[1].length, text: h[2].trim() });
      i += 1;
      continue;
    }
    if (TABLE_ROW.test(line) && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1])) {
      const head = cells(line);
      const rows = [];
      i += 2;
      while (i < lines.length && TABLE_ROW.test(lines[i])) {
        rows.push(cells(lines[i]));
        i += 1;
      }
      blocks.push({ type: "table", head, rows });
      continue;
    }
    const first = BULLET.exec(line) || NUMBERED.exec(line);
    if (first && first[1].length === 0) {
      const ordered = !BULLET.exec(line);
      const items = [];
      while (i < lines.length && lines[i].trim()) {
        const cur = lines[i];
        const top = (ordered ? NUMBERED : BULLET).exec(cur);
        const sub = BULLET.exec(cur) || NUMBERED.exec(cur);
        if (top && top[1].length === 0) {
          items.push({ text: top[2].trim(), children: [] });
        } else if (sub && sub[1].length > 0 && items.length) {
          items[items.length - 1].children.push(sub[2].trim());
        } else if (/^\s+/.test(cur) && items.length) {
          // a continuation line: joins the last nested item, else the last item
          const last = items[items.length - 1];
          if (last.children.length) last.children[last.children.length - 1] += ` ${cur.trim()}`;
          else last.text += ` ${cur.trim()}`;
        } else {
          break;
        }
        i += 1;
      }
      blocks.push({ type: "list", ordered, items });
      continue;
    }
    const para = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !HEADING.exec(lines[i]) &&
      !(BULLET.exec(lines[i]) && !/^\s/.test(lines[i])) &&
      !(NUMBERED.exec(lines[i]) && !/^\s/.test(lines[i])) &&
      !TABLE_ROW.test(lines[i])
    ) {
      para.push(lines[i].trim());
      i += 1;
    }
    if (para.length) blocks.push({ type: "paragraph", text: para.join(" ") });
    else i += 1; // a stray table row without a rule line: skipped
  }
  return blocks;
}

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g;

/** Inline Markdown as parts: [{text, strong?, em?, code?}]. */
export function inlineParts(text) {
  const out = [];
  let last = 0;
  const s = String(text ?? "");
  for (const m of s.matchAll(INLINE)) {
    if (m.index > last) out.push({ text: s.slice(last, m.index) });
    const tok = m[0];
    if (tok.startsWith("**")) out.push({ text: tok.slice(2, -2), strong: true });
    else if (tok.startsWith("`")) out.push({ text: tok.slice(1, -1), code: true });
    else out.push({ text: tok.slice(1, -1), em: true });
    last = m.index + tok.length;
  }
  if (last < s.length) out.push({ text: s.slice(last) });
  return out;
}
