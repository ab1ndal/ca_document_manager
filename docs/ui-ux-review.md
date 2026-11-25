# Frontend UI/UX Review

_Date: 2026-11-25 · Scope: `frontend/src` (App, MainPage, LoginPage, RFITable, ConfigTab, FiltersPanel, ExportButton)_
_Method: taste review (design / product / UI copy) + general UI/UX checklist review (`ui-ux-pro-max`)_

## Verdict

The building blocks are solid (shadcn, AG Grid, lucide icons), but the screen does not know what it is for. Every element gets similar visual weight: gradients, blur, rounded-2xl cards, a shadow on every button. Meanwhile the two things a CA reviewer cares about most, **status** and **due date**, are shown as a pastel row tint with a legend and a plain date string. Lots of decoration, little meaning. That is why the interface feels both dated and unintuitive.

| Area | Score (1–5) | Why |
|---|---|---|
| Design | 2 | Decoration instead of hierarchy; colour does not carry meaning |
| Product | 2 | The screen does not answer "what needs my attention?"; export does not match what's on screen |
| UI copy | 2 | "Overview", "Connected", and three different sign-in messages on the login page tell the user nothing |

## Findings (most important first)

### 1. No clear main action
- "Search RFIs" (bottom of sidebar) and "Refresh" (results header) do the same thing in two places.
- The header's "Connected" pill is always green, because the page is only reachable when signed in. It carries no information.
- The "Overview" label above the results title says nothing.

### 2. Status relies on colour alone
- Row tints (`#ecfdf5`, `#fffbeb`) are barely visible against white and need a legend to decode. They also clash with AG Grid's row-selection highlight.
- **Fix:** a status column with icon + text (`● Open`, `◐ Revision 1`, `✓ Closed`); remove the legend.

### 3. Due dates show no urgency
- Due date is the key field for CA work, but it is a plain `toLocaleDateString()`.
- **Fix:** show relative text ("Overdue 2d", "Due in 3d"), with colour as a secondary cue.

### 4. Rows are too tall to scan
- Every column wraps and auto-sizes; Question and Responses are each at least 500px wide. Rows get huge, the table scrolls sideways, and a page of 20 rows is mostly text.
- **Fix:** limit text in the table to 2–3 lines. Clicking a row opens a **side panel** with the full question, responses and attachment download. Table for scanning, panel for reading. This is the single biggest UX improvement.

### 5. Loading is loud
- An 80px spinner plus 30px "Fetching Results..." covers the screen and fades the table to 10% opacity, with no sense of progress.
- **Fix:** AG Grid's own loading overlay or skeleton rows; keep previous results visible and dimmed.

### 6. Sidebar filters hide what's going on
- Choosing an increment silently overwrites the search box; the user cannot tell the text came from a saved config. **Fix:** show a chip such as "from INC 3".
- "Updated After (PT)" uses a native date-time picker. **Fix:** presets (Last 7 days, Last 30 days, Custom).
- "NYA Team / Other" assignee options are unclear.
- Pressing Enter does not run the search.
- Labels are `<p>` tags, not `<label>`, so screen readers cannot associate them with their fields.
- The sidebar collapse button is icon-only with no accessible label; the collapsed sidebar leaves an empty 48px white strip.

### 7. Typography flattens everything
- `index.css` sets the whole body to font-weight 500, so nothing stands out.
- Labels are 11px uppercase grey with wide letter-spacing — below a readable size.
- The Manrope font loads through a CSS `@import`, which delays first render.
- `text-slate-400` on white is roughly 3:1 contrast, below the WCAG AA minimum of 4.5:1.

### 8. Configure Table takes you away from your results
- It is a full-page swap with no URL, so the browser Back button leaves the app.
- The title "Table Configuration" appears twice.
- Field names use the faintest style on the page (`text-xs text-slate-400`).
- The Remove button only appears on hover (`opacity-0`), so keyboard users cannot find it.
- Drag-to-reorder is not keyboard accessible.
- **Fix:** a "Columns" button in the table toolbar that opens a side sheet, so changes are visible live.

### 9. Export does not match the screen
- Excel export includes every row, ignoring the grid's filters and sort.
- Search, download and export failures give the user no feedback.

### 10. Login page
- Two-column grid with only one card: the card sits in the left half beside empty space.
- "Secure Autodesk sign-in", "Autodesk Sign-in" and "Login to continue" repeat the same message three times.
- "Token stored locally" is inaccurate — tokens are stored in Redis.
- Its dark gradient makes it feel like a different product from the light main app.

## Proposed layout

```
┌──────────────────────────────────────────────────────────────────────────┐
│ CA Document Manager    INC 1  INC 2  [INC 3]  INC 4 … Custom   ⚙  Logout │
├──────────────────────────────────────────────────────────────────────────┤
│ [search] "INC 3" OR "INC3"  ⓘ from INC 3   Updated: Last 7d ▾   Assignee ▾  [Search] │
│ Open 12 · Revision 3 · Overdue 2 · All 47               Columns ▾  Export │
├────────────────────────────────────────────────┬─────────────────────────┤
│ RFI#  Title                Status     Due      │ RFI-142        ● Open   │
│ 142   Beam splice at C/4…  ● Open     in 3d    │ Beam splice at grid C/4 │
│ 139   Footing F2 rebar…    ◐ Rev 1    Overdue  │ Question …              │
│ 137   Slab edge detail…    ✓ Closed   —        │ Responses (3) …         │
│                                                │ [Download attachments]  │
└────────────────────────────────────────────────┴─────────────────────────┘
```

- Status chips (Open 12 · Revision 3 · …) double as filters: one control both summarises and filters.
- One blue as the action colour throughout. Today shadcn's default primary is near-black while spinners and links are blue.

## Suggested order

### Quick wins — no structural change (~half a day)
- [ ] Remove gradients, backdrop blur, the "Connected" pill, the "Overview" label, the duplicate Refresh button, and per-button shadows.
- [ ] Body text weight 400; smallest labels ≥ 12px; fix low-contrast `slate-400` text.
- [ ] Status badge column (icon + text); remove row tints and legend.
- [ ] Relative due dates with overdue highlighting.
- [ ] Clamp long text to 3 lines in the table.
- [ ] Quieter loading state (grid overlay / skeleton).
- [ ] Excel export uses the grid's filtered and sorted rows.
- [ ] Toast notifications for errors and successes.
- [ ] Real `<label>` elements, Enter-to-search, accessible labels on icon-only buttons.
- [ ] Login page: single centred card, accurate copy.

### Medium
- [ ] Row detail side panel.
- [ ] Status summary chips that act as filters.
- [ ] Date range presets.
- [ ] "Columns" side sheet replacing the full-page config screen.
- [ ] Chip showing where the search term came from.

### Bigger
- [ ] Increments as top-level tabs with the layout above.

## Open question

What do people mostly open this app to do (e.g. triage new RFIs, check status before a meeting, pull an Excel report)? Increments as top-level tabs only makes sense if people mainly work one increment at a time. The answer shapes the "Bigger" step.
