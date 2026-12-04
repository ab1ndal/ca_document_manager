// Highlight-rule colour palette (Tailwind v4 shades, as hex). Same ids/names as the server's
// `backend/highlight_palette.py`; `excel` is the Excel ARGB of the chip background.
//   chip.bg = -100, chip.text = -900, chip.border = -400,
//   marker  = lightest shade reaching >= 3:1 on white (row bar / dot, non-text contrast).

const entry = (id, name, bg, text, border, marker) => ({
  id,
  name,
  chip: { bg, text, border },
  marker,
  excel: `FF${bg.slice(1).toUpperCase()}`,
});

export const PALETTE = [
  entry("red", "Red", "#ffe2e2", "#82181a", "#ff6467", "#fb2c36"),
  entry("orange", "Orange", "#ffedd4", "#7e2a0c", "#ff8904", "#f54900"),
  entry("amber", "Amber", "#fef3c6", "#7b3306", "#ffb900", "#e17100"),
  entry("green", "Green", "#dcfce7", "#0d542b", "#05df72", "#00a63e"),
  entry("teal", "Teal", "#cbfbf1", "#0b4f4a", "#00d5be", "#009689"),
  entry("blue", "Blue", "#dbeafe", "#1c398e", "#51a2ff", "#2b7fff"),
  entry("purple", "Purple", "#f3e8ff", "#59168b", "#c27aff", "#ad46ff"),
  entry("gray", "Gray", "#f3f4f6", "#101828", "#99a1af", "#6a7282"),
];

const GRAY = PALETTE[PALETTE.length - 1];

/** Entry for a colour id; anything unknown renders as gray. */
export const paletteEntry = (id) => PALETTE.find((p) => p.id === id) || GRAY;

const channel = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
function luminance(hex) {
  const h = String(hex).replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => channel(parseInt(h.slice(i, i + 2), 16) / 255));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio of two #rrggbb colours (1 to 21). */
export function contrastRatio(hexA, hexB) {
  const [a, b] = [luminance(hexA), luminance(hexB)];
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
