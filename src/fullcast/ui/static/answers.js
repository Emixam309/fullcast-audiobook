// The owner's answers to a request, as the Requests view keeps them: kept apart from the page
// so that they run under plain node (tests/ui/test_answers.py). Imports nothing.
//
// An entry per item: { skipped, chosen: [names], otherOn, other, defects: {media: [labels]},
// remark }. `chosen` holds the opaque names of variants (listen, voice), the ids of options
// (choice), or "keep" or "refuse" (transition: an item that has a `transition`); `otherOn` says the owner picked "other" (its text in `other`). payloadOf() turns
// the entries into what the server takes (RequestStore.check_answer), and problemOf() says,
// as the store does, what an item still lacks before submission.
//
// Item ids are the AI's (letters, digits, "-", "_", "."): "__proto__" or "constructor" are
// ids like any other, so the entries are kept in objects without a prototype (table()) and
// read with own(): a plain object would take "__proto__" as its prototype, not as an item.

// An object without a prototype: any id is a key of its own.
export function table(entries = []) {
  const out = Object.create(null);
  for (const [key, value] of entries) out[key] = value;
  return out;
}

function own(object, key) {
  return object && Object.prototype.hasOwnProperty.call(object, key) ? object[key] : undefined;
}

// The entries with one changed (a new table: the old one is never changed in place).
export function withEntry(entries, id, entry) {
  const out = table(Object.entries(entries));
  out[id] = entry;
  return out;
}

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
  entry.defects = table();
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
  const entries = table();
  for (const item of items ?? []) entries[item.id] = entryFrom(own(given, item.id));
  return entries;
}

// What the server takes, for every item: a skipped item takes no choice and no defect, an
// empty "other" is no answer, defects only for an item with variants.
export function payloadOf(items, entries) {
  const out = table();
  for (const item of items ?? []) {
    const entry = own(entries, item.id) ?? emptyEntry();
    const one = { skipped: entry.skipped, chosen: [], defects: table(), remark: entry.remark };
    if (!entry.skipped) {
      one.chosen = [...entry.chosen];
      if (item.other && entry.otherOn && entry.other.trim()) one.other = entry.other;
      // a kept transition carries no defect (a draft saved before this rule may hold some)
      if (item.variants && !(item.transition && entry.chosen.includes("keep"))) {
        for (const [media, labels] of Object.entries(entry.defects)) {
          if (labels.length) one.defects[media] = [...labels];
        }
      }
    }
    out[item.id] = one;
  }
  return { items: out };
}

// The two answers of a transition item (RequestStore TRANSITION_CHOICES).
export const TRANSITION_CHOICES = ["keep", "refuse"];

// A transition kept or refused: one of the two, replacing the other; `on` false takes it back.
// Defects belong to a refusal: they are kept only while the transition stays refused.
export function decide(entry, choice, on = true) {
  if (!TRANSITION_CHOICES.includes(choice)) return entry;
  const chosen = on ? [choice] : entry.chosen.filter((value) => value !== choice);
  const refused = entry.chosen.includes("refuse") && chosen.includes("refuse");
  const defects = refused ? entry.defects : table();
  return { ...entry, chosen, otherOn: false, other: "", defects };
}

// What an item lacks before submission, as RequestStore.check_answer says it; null: ready.
export function problemOf(item, entry) {
  if (!entry || entry.skipped || item.select === "none") return null;
  if (item.transition) {
    const given = entry.chosen.filter((value) => TRANSITION_CHOICES.includes(value)).length;
    if (given === 0) return "choose_one";
    return given > 1 || entry.chosen.length > given ? "one_only" : null;
  }
  if (item.other && entry.otherOn && !entry.other.trim()) return "other_empty";
  const given = entry.chosen.length + (item.other && entry.otherOn && entry.other.trim() ? 1 : 0);
  if (item.select === "several") return given ? null : "choose_some";
  if (given === 0) return "choose_one";
  return given > 1 ? "one_only" : null;
}

// What keeps a request from being sent: item id -> problem, for the items that lack something.
// Empty: it can be sent.
export function problemsOf(items, entries) {
  const out = table();
  for (const item of items ?? []) {
    const problem = problemOf(item, own(entries, item.id));
    if (problem) out[item.id] = problem;
  }
  return out;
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
  const labels = new Set(own(entry.defects, media) ?? []);
  if (on) labels.add(label);
  else labels.delete(label);
  const defects = withEntry(entry.defects, media, [...labels]);
  if (!defects[media].length) delete defects[media];
  return { ...entry, defects };
}

// The entries of another page (a draft saved there), except the text field the owner is in:
// what they are typing is never replaced under their cursor. focused: { item, field } or null
// (field: "remark" or "other").
export function adopt(local, remote, focused) {
  const merged = table();
  for (const [id, entry] of Object.entries(remote)) {
    merged[id] = { ...entry };
    const mine = own(local, id);
    if (focused && focused.item === id && mine) {
      merged[id][focused.field] = mine[focused.field];
      if (focused.field === "other") merged[id].otherOn = mine.otherOn;
    }
  }
  return merged;
}

// The same draft, whatever the order of its keys and lists.
export function draftKey(draft) {
  if (!draft) return "null";
  const items = table();
  for (const id of Object.keys(draft.items ?? {}).sort()) {
    const entry = entryFrom(own(draft.items, id));
    const defects = table();
    for (const media of Object.keys(entry.defects).sort()) defects[media] = [...entry.defects[media]].sort();
    items[id] = [entry.skipped, [...entry.chosen].sort(), entry.otherOn ? entry.other : null, defects,
      entry.remark];
  }
  return JSON.stringify([items, draft.decision ?? null]);
}

// A page's own draft of one request (the Requests view's block, the Tracks view's): `entries`,
// `remoteKey` (draftKey of the last draft the server gave or took), `editSeq` (the owner's
// edits), `writes` (drafts sent), `dirty` (an edit waits to be sent), `saving`.
// draftMark: where it stands when a read of the server begins.
export function draftMark(state) {
  return `${state.editSeq}:${state.writes}:${state.dirty || state.saving}`;
}

// A draft read from the server (saved from another page): its entries to show, merged by
// adopt(), or null to keep the page's own. It is taken only when the owner changed nothing and
// the page wrote nothing since the read began (`seq`: draftMark then), and nothing was waiting
// to be written then (the read could hold a draft older than the page's).
export function remoteEntries(state, items, draft, seq, focused) {
  const key = draftKey(draft);
  if (key === state.remoteKey || state.dirty || state.saving || seq !== draftMark(state)) return null;
  return { entries: adopt(state.entries, entriesFrom(items, draft), focused), key };
}
