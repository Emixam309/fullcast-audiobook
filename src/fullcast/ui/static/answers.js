// The owner's answers to a request, as the Requests tab keeps them: kept apart from the page
// so that they run under plain node (tests/ui/test_answers.py). Imports nothing.
//
// An entry per item: { skipped, chosen: [names], otherOn, other, defects: {media: [labels]},
// remark }. `chosen` holds the opaque names of variants (listen, voice) or the ids of options
// (choice); `otherOn` says the owner picked "other" (its text in `other`). payloadOf() turns
// the entries into what the server takes (RequestStore.check_answer), and problemOf() says,
// as the store does, what an item still lacks before submission.

export function letter(index) {
  let name = "";
  let n = index;
  do {
    name = String.fromCharCode(65 + (n % 26)) + name;
    n = Math.floor(n / 26) - 1;
  } while (n >= 0);
  return name;
}

export function emptyEntry() {
  return { skipped: false, chosen: [], otherOn: false, other: "", defects: {}, remark: "" };
}

function texts(value) {
  return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
}

// An entry from what the server gave (a draft's item); anything odd becomes empty.
export function entryFrom(value) {
  const entry = emptyEntry();
  if (!value || typeof value !== "object") return entry;
  entry.skipped = value.skipped === true;
  entry.chosen = texts(value.chosen);
  if (typeof value.other === "string") {
    entry.otherOn = true;
    entry.other = value.other;
  }
  if (value.defects && typeof value.defects === "object" && !Array.isArray(value.defects)) {
    for (const [media, labels] of Object.entries(value.defects)) {
      const kept = texts(labels);
      if (kept.length) entry.defects[media] = kept;
    }
  }
  entry.remark = typeof value.remark === "string" ? value.remark : "";
  return entry;
}

export function entriesFrom(items, draft) {
  const given = draft && typeof draft.items === "object" && draft.items ? draft.items : {};
  const entries = {};
  for (const item of items ?? []) entries[item.id] = entryFrom(given[item.id]);
  return entries;
}

// What the server takes, for every item: a skipped item takes no choice and no defect, an
// empty "other" is no answer, defects only for an item with variants.
export function payloadOf(items, entries) {
  const out = {};
  for (const item of items ?? []) {
    const entry = entries[item.id] ?? emptyEntry();
    const one = { skipped: entry.skipped, chosen: [], defects: {}, remark: entry.remark };
    if (!entry.skipped) {
      one.chosen = [...entry.chosen];
      if (item.other && entry.otherOn && entry.other.trim()) one.other = entry.other;
      if (item.variants) {
        for (const [media, labels] of Object.entries(entry.defects)) {
          if (labels.length) one.defects[media] = [...labels];
        }
      }
    }
    out[item.id] = one;
  }
  return { items: out };
}

// What an item lacks before submission, as RequestStore.check_answer says it; null: ready.
export function problemOf(item, entry) {
  if (!entry || entry.skipped || item.select === "none") return null;
  if (item.other && entry.otherOn && !entry.other.trim()) return "other_empty";
  const given = entry.chosen.length + (item.other && entry.otherOn && entry.other.trim() ? 1 : 0);
  if (item.select === "several") return given ? null : "choose_some";
  if (given === 0) return "choose_one";
  return given > 1 ? "one_only" : null;
}

// A choice made: with select one, it replaces the others (and "other"); with several, it is
// added or removed.
export function choose(item, entry, name, on) {
  const next = { ...entry, chosen: [...entry.chosen] };
  if (item.select === "one") {
    if (on) {
      next.chosen = [name];
      next.otherOn = false;
    } else next.chosen = next.chosen.filter((value) => value !== name);
  } else if (on && !next.chosen.includes(name)) next.chosen.push(name);
  else if (!on) next.chosen = next.chosen.filter((value) => value !== name);
  return next;
}

export function chooseOther(item, entry, on) {
  const next = { ...entry, otherOn: on };
  if (on && item.select === "one") next.chosen = [];
  return next;
}

export function markDefect(entry, media, label, on) {
  const labels = new Set(entry.defects[media] ?? []);
  if (on) labels.add(label);
  else labels.delete(label);
  const defects = { ...entry.defects, [media]: [...labels] };
  if (!defects[media].length) delete defects[media];
  return { ...entry, defects };
}

// The entries of another page (a draft saved there), except the text field the owner is in:
// what they are typing is never replaced under their cursor. focused: { item, field } or null
// (field: "remark" or "other").
export function adopt(local, remote, focused) {
  const merged = {};
  for (const [id, entry] of Object.entries(remote)) {
    merged[id] = { ...entry };
    if (focused && focused.item === id && local[id]) {
      merged[id][focused.field] = local[id][focused.field];
      if (focused.field === "other") merged[id].otherOn = local[id].otherOn;
    }
  }
  return merged;
}

// The same draft, whatever the order of its keys and lists.
export function draftKey(draft) {
  if (!draft) return "null";
  const items = {};
  for (const id of Object.keys(draft.items ?? {}).sort()) {
    const entry = entryFrom(draft.items[id]);
    const defects = {};
    for (const media of Object.keys(entry.defects).sort()) defects[media] = [...entry.defects[media]].sort();
    items[id] = [entry.skipped, [...entry.chosen].sort(), entry.otherOn ? entry.other : null, defects,
      entry.remark];
  }
  return JSON.stringify([items, draft.decision ?? null]);
}
