---
name: NYA CA Document Manager
description: NYA's construction-administration log for RFIs and submittals, read from Postgres, edited by the team.
colors:
  primary: "oklch(0.205 0 0)"
  primary-foreground: "oklch(0.985 0 0)"
  nya: "#4c9f49"
  nya-ink: "#2f6e2d"
  nya-ink-hover: "#265a25"
  nya-wash: "#e8f1e7"
  nya-ground: "#f3f5f2"
  nya-rule: "#d3dad1"
  background: "oklch(1 0 0)"
  page-ground: "#f7f9fc"
  foreground: "oklch(0.145 0 0)"
  ink: "#0f172a"
  secondary: "oklch(0.97 0 0)"
  muted-foreground: "oklch(0.556 0 0)"
  border: "oklch(0.922 0 0)"
  ring: "oklch(0.708 0 0)"
  destructive: "oklch(0.577 0.245 27.325)"
  nya-cell-tint: "rgb(240 248 255 / 0.85)"
  nya-header-tint: "#eef6fd"
  superseded-text: "#475569"
  live-flash: "#f59e0b"
  scrim-dialog: "rgb(15 23 42 / 0.4)"
  scrim-sheet: "rgb(15 23 42 / 0.3)"
  chart-1: "oklch(0.646 0.222 41.116)"
  chart-2: "oklch(0.6 0.118 184.704)"
  chart-3: "oklch(0.398 0.07 227.392)"
  chart-4: "oklch(0.828 0.189 84.429)"
  chart-5: "oklch(0.769 0.188 70.08)"
  highlight-red-bg: "#ffe2e2"
  highlight-red-text: "#82181a"
  highlight-orange-bg: "#ffedd4"
  highlight-orange-text: "#7e2a0c"
  highlight-amber-bg: "#fef3c6"
  highlight-amber-text: "#7b3306"
  highlight-green-bg: "#dcfce7"
  highlight-green-text: "#0d542b"
  highlight-teal-bg: "#cbfbf1"
  highlight-teal-text: "#0b4f4a"
  highlight-blue-bg: "#dbeafe"
  highlight-blue-text: "#1c398e"
  highlight-purple-bg: "#f3e8ff"
  highlight-purple-text: "#59168b"
  highlight-gray-bg: "#f3f4f6"
  highlight-gray-text: "#101828"
typography:
  headline:
    fontFamily: "Manrope, Segoe UI, system-ui, -apple-system, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
  title:
    fontFamily: "Manrope, Segoe UI, system-ui, -apple-system, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1
    letterSpacing: "-0.025em"
  body:
    fontFamily: "Manrope, Segoe UI, system-ui, -apple-system, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 500
    lineHeight: 1.6
  label:
    fontFamily: "Manrope, Segoe UI, system-ui, -apple-system, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 500
    fontFeature: "tnum"
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
  xl: "14px"
  full: "9999px"
spacing:
  "1": "4px"
  "1.5": "6px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "6": "24px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-foreground}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "36px"
    typography: "{typography.body}"
  button-brand:
    backgroundColor: "{colors.nya-ink}"
    textColor: "{colors.primary-foreground}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "36px"
  button-brand-hover:
    backgroundColor: "{colors.nya-ink-hover}"
  button-outline:
    backgroundColor: "{colors.background}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "36px"
  button-outline-hover:
    backgroundColor: "{colors.secondary}"
  button-sm:
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "32px"
    typography: "{typography.label}"
  button-destructive:
    backgroundColor: "{colors.destructive}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "36px"
  card:
    backgroundColor: "{colors.background}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.xl}"
    padding: "24px"
  dialog:
    backgroundColor: "{colors.background}"
    padding: "24px"
    width: "512px"
  sheet:
    backgroundColor: "{colors.background}"
  highlight-chip-amber:
    backgroundColor: "{colors.highlight-amber-bg}"
    textColor: "{colors.highlight-amber-text}"
    rounded: "{rounded.full}"
---

# Design System: NYA CA Document Manager

## Overview

**Creative North Star: "The Working Log"**

The Excel log made trustworthy: dense, numbers lined up, nothing hidden.

Calm, dense, exact: neutral chrome; colour only where it means something. The workspace is built around one dense grid. The table is the product; everything else (headers, side sheets, banners, chips) frames it and steps back. Chrome is neutral grey-slate on white with a faint cool page ground (#f7f9fc with two very soft radial washes), and NYA's brand green appears only as a mark of ownership: on the team's columns, on the brand button, on rules around NYA-owned surfaces. Colour is reserved for meaning: a status, a warning, a teammate's edit, a user-chosen highlight.

Density is Excel-like: 14px body text (text-sm, 348 uses) and 12px labels (text-xs, 274 uses) dominate, numbers are tabular (74 `tabular-nums`), and gaps run 4-16px. Light mode only in practice (a shadcn `.dark` block exists but nothing switches to it). WCAG 2.2 AA is a product requirement, and several tokens carry their contrast ratio in code comments.

**Key Characteristics:**
- One grid (AG Grid Quartz theme, unmodified) is the centre of gravity.
- Neutral shadcn "new-york" base (`neutral`) with slate for the app's own text and borders.
- Brand green is a mark, never body text: `nya` (#4c9f49) is 3.3:1 on white, so text and filled buttons use `nya-ink`.
- Status colour comes from Tailwind tone families (red, amber, sky, emerald, slate) as border-200 / bg-50 / text-800 triplets.
- Motion is short (150-200 ms) and honours `prefers-reduced-motion`.

## Colors

A near-monochrome working palette (neutral and slate) with a single owned green and a strict set of meaning colours.

### Primary
- **Graphite Ink** (`primary`): shadcn's default button fill and the link colour. Used for generic primary actions.
- **NYA Ink Green** (`nya-ink`, hover `nya-ink-hover`): NYA's brand green in its text-safe form (6.2:1 with white). Login and "New project" buttons, NYA-owned links and selected text.

### Secondary
- **NYA Logo Green** (`nya`): NYA's brand colour (logo assets on the firm share M:\Logo); marks, rules and icons only, never text (3.3:1 on white).
- **Fern Wash** (`nya-wash`), **Moss Ground** (`nya-ground`), **Lichen Rule** (`nya-rule`): selection, NYA-surface grounds and the 26 hairline borders around NYA-owned panels.

### Tertiary
- **NYA Column Sky** (`nya-cell-tint`, `nya-header-tint`): the tint of the team's own columns in the grid, header and cells, so the zone you can type in reads at a glance.
- **Live Amber** (`live-flash`): the 2px inset ring when a teammate's value arrives (sky would vanish on the NYA tint).
- **Highlight palette** (`highlight-*-bg` / `-text`): eight user-pickable row-highlight colours (Tailwind v4 100 / 900 pairs, 400 borders, a >= 3:1 marker shade), mirrored by the server and the Excel export.

### Neutral
- **Page Ground** (`page-ground`) and **Paper White** (`background`): page and surfaces.
- **Slate Ink** (`ink`, slate-900) and **Near Black** (`foreground`): body text.
- **Slate 600 / 500**: secondary text (the two most used text classes, 233 and 229 uses). **Superseded Slate** (`superseded-text`) mutes earlier submittal revisions (6.9:1 on their slate-100 tint).
- **Hairline** (`border`, plus slate-200 in app code, 142 uses), **Soft Grey** (`secondary`, also muted / accent): hover fills and quiet buttons.

### Status tones (Tailwind, used as triplets)
- Error: `border-red-200 bg-red-50 text-red-800/900`; Warning: `border-amber-200 bg-amber-50 text-amber-900/950`; Info / running: `border-sky-200 bg-sky-50 text-sky-800`; OK: `border-emerald-100 bg-emerald-50/60 text-emerald-800`; Neutral: `border-slate-200 bg-slate-50 text-slate-700`. Admin health badges map Sync failed / ACC disconnected -> red, Paused / Out of date -> amber, Syncing -> sky, Up to date -> emerald, Not set up / Waiting -> slate, each with an icon and a word.

### Named Rules
**The Green Is a Signature Rule.** The logo green marks and rules; anything a person must read in green uses `nya-ink`.

**The Colour Means Something Rule.** Outside the NYA tint and user highlights, colour appears only as a status tone, always with an icon or a word, never colour alone.

## Typography

**Body Font:** Manrope (with Segoe UI, system-ui, -apple-system, sans-serif), weights 400-700 from Google Fonts.

**Character:** One geometric-humanist sans for everything; a medium (500) root weight gives small grid text enough body on a large monitor.

### Hierarchy
- **Headline** (600, 1.5rem): page titles and dashboard KPI figures (text-2xl, rare).
- **Title** (600, 1rem, leading 1, -0.025em): card and sheet titles.
- **Body** (500, 0.875rem, line-height 1.6): table cells, forms, panels; the default size of the app.
- **Label** (500, 0.75rem, tabular figures): column meta, chips, counts, timestamps, small buttons. Uppercase appears only 10 times; it is not a system style.

### Named Rules
**The Numbers Line Up Rule.** Counts, dates and RFI numbers use tabular figures.

### Accessibility
**The AA Floor Rule.** WCAG 2.2 AA is required: text >= 4.5:1 against its actual background (large text >= 3:1), non-text marks >= 3:1, and focus rings >= 3:1 and 2px wide.

Known debts to fix (they do not set the standard):
- `text-slate-400` (about #90a1b9, about 2.6:1 on white) is used as text in about 20 places.
- The shadcn button's focus ring is 1px of `ring` grey (about 2.6:1); app code's 2px sky-600 ring is the pattern to follow.
- `text-amber-600` and `text-emerald-600` small text (about 3-3.6:1).
- `muted-foreground` (#737373) is borderline (about 4.5:1) on the #f7f9fc page ground.
- `--color-destructive-foreground` is not defined, so the destructive button's text colour is inherited, not set.

## Layout

A full-width workspace: header with the project switcher, then the grid filling the page, with detail and settings opening as right-hand side sheets rather than new pages. Spacing follows Tailwind's 4px grid; observed rhythm is gap 1.5-4 (6-16px), control padding px-3 / px-4 with py-1.5 / py-2, and section padding px-6 (24px). Buttons are 32px (sm) / 36px (default) / 40px (lg) tall. Dialogs cap at 512px wide; sheets take the full height at the right edge. Designed for a desk and a large monitor; no mobile-first layout.

## Elevation & Depth

Mostly flat with hairline borders; shadow is structural, not decorative. Resting cards and default buttons carry Tailwind's small `shadow` / `shadow-sm`; overlays (dialogs, sheets) lift with a larger, slate-tinted shadow over a translucent slate scrim. NYA-green surfaces use a green-tinted shadow instead of slate.

### Shadow Vocabulary
- **Resting** (`shadow`, `shadow-sm`): cards, filled and outline buttons.
- **Raised control** (`box-shadow: 0 1px 2px rgba(15,23,42,0.08), 0 1px 6px -2px rgba(15,23,42,0.08)`): small floating controls.
- **Popover** (`box-shadow: 0 8px 24px -6px rgb(15 23 42 / 0.18)`): menus and pickers.
- **Side sheet** (`box-shadow: -8px 0 32px -12px rgba(15,23,42,0.25)`): the right-hand sheet edge.
- **NYA surface** (`box-shadow: 0 1px 2px rgb(20 40 20 / 0.05), 0 12px 32px -16px rgb(20 40 20 / 0.18)`): green-grounded panels such as the login card.
- **Live ring** (`box-shadow: inset 0 0 0 2px #f59e0b`): a teammate's change, 1.5 s, then a 400 ms fade.

### Named Rules
**The Borders Before Shadows Rule.** Separation inside a surface is a 1px slate-200 / nya-rule hairline; shadow only says "this floats above the page".

## Shapes

Gently rounded throughout from one base radius (`--radius` 0.625rem = 10px): controls 8px (`rounded-md`, 58 uses), panels 10-14px (`rounded-lg` / `rounded-xl`, the most used at 60), large containers 16px (`rounded-2xl`), pills and avatars fully round (37 uses). Grid cells are square (AG Grid). Borders are 1px.

## Components

Component philosophy: **quiet and exact**: neutral shadcn primitives at small sizes, with state shown by a tint, a hairline or a word rather than by weight.

### Buttons
- **Shape:** gently rounded (8px), 36px tall, text-sm medium, icons 16px.
- **Primary:** graphite fill, near-white text, small shadow; hover 90% opacity. **Brand:** `nya-ink` fill, white text, hover `nya-ink-hover`.
- **Outline / Secondary / Ghost / Link:** outline = 1px input border on white, hover soft grey; ghost = no fill until hover; link = underline on hover.
- **Focus:** `focus-visible` ring, 1px `ring` grey on the shadcn button; app code more often uses a 2px sky-600 ring.
- **Disabled:** 50% opacity, no pointer events.

### Chips
- **Highlight chips:** user-picked palette pairs (100 background, 900 text, 400 border), fully round.
- **Person chips:** initials chips in team order, first = lead.
- **Status badges:** tone triplet + icon + word (see Colors).

### Cards / Containers
- **Corner Style:** 14px (`rounded-xl`).
- **Background:** white on the pale page ground.
- **Shadow Strategy:** resting `shadow`.
- **Border:** 1px hairline.
- **Internal Padding:** 24px header and body.

### Inputs / Fields
- **Style:** 1px `input` hairline, white, 8px radius, 36px tall, text-sm.
- **Focus:** visible ring.
- **Error / Disabled:** error copy in red-700/800 text with a red-50 banner; disabled 50% opacity.

### Navigation
- **Tabs:** shadcn tabs on a soft-grey track; the active tab is a white raised pill. Admin tabs and filters live in the URL.
- **Header:** project switcher, "Dashboard", "Project setup", "Admin" / "Projects overview" entries.

### Dialogs and Sheets
- **Dialog:** centred, max 512px, 24px padding, large shadow, 40% slate scrim, 200 ms fade and zoom.
- **Sheet:** right edge, full height, slate-200 left border, the side-sheet shadow, 30% slate scrim, slide in from the right; no animation under reduced motion.

### The Log Grid (signature)
AG Grid Quartz theme with no parameter overrides. NYA columns tinted sky (`nya-header-tint`, `nya-cell-tint`) with a plain pointer (editable cells show the cell cursor); superseded revision rows tinted slate-100 with record text in `superseded-text`; the live amber ring on a teammate's edit; "(inactive)" and lock chips ("<name> is editing") inline.

## Do's and Don'ts

### Do:
- **Do** use `nya-ink` (#2f6e2d) for any green text or filled green button; keep `nya` (#4c9f49) for marks and rules.
- **Do** pair every status colour with an icon or a word, using the border-200 / bg-50 / text-800 triplets.
- **Do** keep body text at 14px with tabular figures for numbers, and keep motion at 150-200 ms with a `prefers-reduced-motion` fallback.
- **Do** use a right-hand sheet for details and settings so the grid stays in view.

### Don't:
- **Don't** set the logo green (#4c9f49) as text; it is 3.3:1 on white.
- **Don't** mark a NYA cell's live change in sky; on the NYA tint it disappears (use the amber ring).
- **Don't** show IDs, codes or raw platform text in any visual element; names and plain words only.
- **Don't** convey state by colour alone.
- **Don't** add new text below 4.5:1 or a focus ring below 3:1 / 2px; the known debts listed under Accessibility are to be fixed, not copied.
