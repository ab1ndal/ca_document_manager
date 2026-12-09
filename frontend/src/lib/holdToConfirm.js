// Words and timing of the hold-to-confirm button (setup -> Delete project).

export const HOLD_MS = 2000;

export const HOLD_WORDS = {
  hint: "Press and hold for 2 seconds, with the mouse or by holding Space or Enter. Can't hold? Click it to type the name instead.",
  holding: "Keep holding to delete the project.",
  released: "Released early. Nothing was deleted.",
  done: "Deleting the project…",
};

export const HOLD_KEYS = new Set([" ", "Enter"]);
