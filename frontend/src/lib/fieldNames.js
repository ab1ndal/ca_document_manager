// Field names as the UI shows them: sentence case ("Ball In Court" -> "Ball in court"). ACC
// writes its field names in Title Case; this is display only — stored names and keys never
// change, and a name an admin typed (catalog `nameSource: "manual"`) is shown as typed.
//
// Only plain Title Case words ("In", "Court") are lowered. A word in capitals ("RFI", "NYA"),
// with a digit ("V2"), or mixed case ("iPad", "McKenzie") is kept as written; a few initialisms
// ACC sometimes writes as words ("Id", "Rfi") are put back in capitals. A leading "NN - "
// numbering prefix is kept and the name after it starts with a capital.

const INITIALISMS = new Set(["ACC", "ACD", "CCD", "ID", "INC", "MEP", "NMA", "NYA", "PM", "RFI", "URN"]);
const TITLE_WORD = /^[A-Z][a-z']*$/;
const PREFIX = /^(\s*\d+\s*[-–]\s*)(.*)$/s;

function casePhrase(text) {
  let first = true;
  return text.replace(/[A-Za-z0-9']+/g, (word) => {
    const upper = word.toUpperCase();
    if (INITIALISMS.has(upper) && TITLE_WORD.test(word)) {
      first = false;
      return upper;
    }
    if (first) {
      first = false;
      return /^[a-z]/.test(word) && word === word.toLowerCase() ? word[0].toUpperCase() + word.slice(1) : word;
    }
    return TITLE_WORD.test(word) ? word.toLowerCase() : word;
  });
}

/** "Ball In Court" -> "Ball in court"; "01 - Trade Partner" -> "01 - Trade partner". */
export function sentenceCase(name) {
  if (typeof name !== "string" || !name.trim()) return name;
  const m = PREFIX.exec(name);
  return m && m[2].trim() ? m[1] + casePhrase(m[2]) : casePhrase(name);
}

/** A field name for display: as typed when an admin named it (`manual`), else sentence case. */
export function displayFieldName(name, nameSource) {
  return nameSource === "manual" ? name : sentenceCase(name);
}
