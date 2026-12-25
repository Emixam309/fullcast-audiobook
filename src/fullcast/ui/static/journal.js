// The journal's logic, kept apart from the page so that node can run it (test_journal.py):
// the events as they come, numbered; which of them the journal has not shown yet; one
// readable sentence per event; the journal folded (the course of a production, the tries of
// a stretch in one line, a run of lines of one sort in one line that opens); which lines say
// something went wrong; whether the reader is at the bottom of the list.
// This module imports nothing: the string table (t) and the formats come as arguments.
// `format` gives number(n), duration(seconds), plural(n) (the language's plural category).

// The events source: the new events of an answer of /api/events, each numbered (seq) in
// the order they came, the oldest dropped past `keep`. A log replaced (reset) starts a new
// epoch: the journal then starts over. `earlier`: the first answer (or the first after a
// reset) starts after the log's beginning: lines before it are not shown.
export function mergeEvents(previous, answer, state, keep) {
  let { seq, epoch } = state;
  let earlier = state.earlier ?? false;
  if (answer.reset) {
    epoch += 1;
    earlier = false; // a new log is read from its beginning
  }
  if (seq === 0 && !answer.reset) earlier = answer.earlier === true;
  const kept = answer.reset ? [] : (previous ?? []);
  const added = (answer.events ?? []).map((event) => ({ ...event, seq: (seq += 1) }));
  return { events: [...kept, ...added].slice(-keep), state: { seq, epoch, earlier } };
}

// What the journal adds: the events it has not shown (a line shown is never written again),
// or all of them after a new epoch (clear first).
export function journalUpdate(view, events, epoch) {
  const clear = epoch !== view.epoch;
  const last = clear ? 0 : view.last;
  const add = events.filter((event) => event.seq > last);
  const newest = add.length ? add[add.length - 1].seq : last;
  return { clear, add, view: { epoch, last: newest } };
}

// A counted phrase of the string table: key.one, key.other... chosen by the language's rules.
export function counted(t, format, key, count, more = {}) {
  const values = { ...more, count: format.number(count) };
  const form = `${key}.${format.plural(count)}`;
  const text = t(form, values);
  return text === form ? t(`${key}.other`, values) : text;
}

// A code of lot 1 in words (step.generate, refusal.cut_end...); a code the page does not
// know stays as it is.
export function word(t, prefix, code) {
  if (typeof code !== "string" || !code) return "";
  const key = `${prefix}.${code}`;
  const text = t(key);
  return text === key ? code : text;
}

// Kinds whose sentence depends on a field: journal.<kind>.<variant>.
const VARIANTS = {
  produce_end: (fields) => (fields.ok === true ? "ok" : "stopped"),
  produce_step: (fields) => (fields.ran === false ? "skipped" : "ran"),
  take_kept: (fields) => (fields.accepted === false ? "below" : "kept"),
  guard_resumed: (fields) => (fields.switched_off === true ? "off" : "clear"),
  scout_clips: (fields) => (fields.errors > 0 ? "errors" : null),
};
// Counted fields, as phrases (<name>_text in the sentences).
const PHRASES = {
  generate_start: [["takes", "count.takes_to_make", "takes_text"]],
  generate_end: [["made", "count.takes_made", "made_text"], ["errors", "count.errors", "errors_text"]],
  scout_clips: [["errors", "count.errors", "errors_text"]],
  take_kept: [["attempts", "count.tries", "tries_text"]],
  worker_hang: [["left", "count.takes_left", "left_text"]],
  music_answers_recorded: [["kept", "music.count.kept", "kept_text"],
    ["refused", "music.count.refused", "refused_text"], ["skipped", "music.count.skipped", "skipped_text"]],
};
// The sort of a line: that of its sentence.
function sortOf(event) {
  const variant = VARIANTS[event.kind]?.(event.fields ?? {});
  return variant ? `${event.kind}.${variant}` : event.kind;
}

// Codes in words, by field (a cancel's reason has words of its own; a blind reason is the
// Guard view's sentence for it).
const WORDS = { step: "step", reason: "refusal", code: "refusal" };
const REASON_WORDS = { request_cancel: "cancel", guard_blind: "guard.blind" };

// One sentence for an event. Text of the book never comes here for a hidden event: the
// server sends its counts and fixed words only.
export function describe(event, t, format) {
  const fields = event.fields ?? {};
  const kind = typeof event.kind === "string" ? event.kind : "unknown";
  const values = { kind };
  for (const [name, value] of Object.entries(fields)) {
    if (typeof value === "number") {
      values[name] = name.endsWith("seconds") ? format.duration(value) : format.number(value);
    } else if (typeof value === "string") {
      const prefix = name === "reason" && kind in REASON_WORDS ? REASON_WORDS[kind] : WORDS[name];
      values[name] = prefix ? word(t, prefix, value) : value;
    } else if (typeof value === "boolean") {
      values[name] = String(value);
    }
  }
  for (const [name, key, as] of PHRASES[kind] ?? []) {
    if (typeof fields[name] === "number") values[as] = counted(t, format, key, fields[name]);
  }
  if (kind === "guard_paused") {
    const program = event.hidden ? null : event.details?.program;
    values.program = typeof program === "string" && program
      ? program
      : t("journal.process_pid", { pid: values.pid ?? "?" });
  }
  const key = `journal.${sortOf({ kind, fields })}`;
  let text = t(key, values);
  if (text === key) text = t("journal.unknown", values);
  if (!event.hidden && typeof event.details === "string" && event.details) {
    text = format.sentences([text, event.details]);
  }
  // a value the event does not carry: the table's own mark for "none"
  return text.replace(/\{[a-z_]+\}/g, t("journal.no_value"));
}

// -- what went wrong ----------------------------------------------------------------------

const BAD = new Set(["take_failed", "music_plan_refused", "worker_crash", "worker_hang"]);
const BAD_IF = {
  media_episode: (fields) => fields.state === "failed",
};
const WARN = new Set(["guard_blind", "guard_settings_unreadable", "guard_project_keys",
  "worker_cuda_leak", "worker_close_failed"]);
const WARN_IF = {
  produce_end: (fields) => fields.ok === false,
  generate_end: (fields) => fields.errors > 0,
  take_kept: (fields) => fields.accepted === false,
  media_episode: (fields) => fields.state === "suspect",
  music_analyzed: (fields) => fields.degraded > 0,
  music_chapter_done: (fields) => fields.warnings > 0,
  scout_clips: (fields) => fields.errors > 0,
};

// The line of an error ("bad") or of a warning ("warn"), which never joins a run; else null.
function trouble(event) {
  const fields = event.fields ?? {};
  if (BAD.has(event.kind) || BAD_IF[event.kind]?.(fields)) return "bad";
  return WARN.has(event.kind) || WARN_IF[event.kind]?.(fields) ? "warn" : null;
}

// The state of an event's pill.
export function eventState(event) {
  return trouble(event) ?? "none";
}

// The state of a line of the folded journal: for a stretch of tries, the worst of what it counts.
export function entryState(entry) {
  if (entry.type === "tries") return entry.failed ? "bad" : entry.below ? "warn" : "none";
  return eventState(entry.event); // of a run: its first event, as untroubled as the others
}

// The day of an event, on this computer's clock: the journal has a heading for each.
export function dayOf(stamp) {
  return new Date(stamp).toDateString();
}

// -- the journal folded -------------------------------------------------------------------

// The tries of the takes are folded, per volume, into one line per stretch: a stretch ends
// when an event of the production's course comes for that volume.
const TRIES = new Set(["take_kept", "take_refused", "take_failed"]);
// The engine's ordinary comings and goings, left out of the folded journal: every job opens a
// session. What went wrong (a hang, a crash, a session not closed cleanly) is not in this list.
const QUIET = new Set(["session_start", "worker_start", "worker_ready", "session_end"]);

// `earlier`: the journal starts after the log's beginning; a stretch of a volume whose course
// has not been seen yet may have begun before: its counts are those of the lines shown only
// (`partial`), never presented as the stretch's total.
export function createFold(earlier = false) {
  return { next: 1, open: new Map(), earlier, seen: new Set(), last: null };
}

// An event that says the same thing (its sort) of the same volume as the last line, on the
// same day, joins it: the line is then a run. An error or a warning never does.
function joins(line, event, volume) {
  return line?.sort === sortOf(event) && line.volume === volume && !trouble(event)
    && !trouble(line.event) && dayOf(line.event.ts) === dayOf(event.ts);
}

// Adds events to the folded journal: `append` the new lines (an event of the course, or a
// stretch of tries that starts), `update` the lines already shown that grew: a stretch, or
// the last line that became a run (type "run", all its `events`) or went on as one. A line
// keeps its id: the page writes it once and then updates it in place. A quiet event adds
// nothing and ends neither a stretch nor a run. A new day ends both.
export function foldAdd(fold, events) {
  const append = [];
  const update = new Set();
  for (const event of events) {
    if (QUIET.has(event.kind)) continue;
    const volume = event.volume ?? null;
    if (!TRIES.has(event.kind)) {
      fold.open.delete(volume);
      fold.seen?.add(volume);
      if (joins(fold.last, event, volume)) {
        const run = fold.last;
        run.events = [...(run.events ?? [run.event]), event];
        run.type = "run";
        if (!append.includes(run)) update.add(run);
        continue;
      }
      fold.last = { id: fold.next++, type: "event", event, volume, sort: sortOf(event) };
      append.push(fold.last);
      continue;
    }
    let stretch = fold.open.get(volume);
    if (!stretch || dayOf(stretch.ts) !== dayOf(event.ts)) {
      const begunBefore = !stretch && Boolean(fold.earlier) && !fold.seen?.has(volume);
      stretch = { id: fold.next++, type: "tries", volume, ts: event.ts, kept: 0, below: 0,
        failed: 0, refused: 0, reasons: {},
        partial: begunBefore };
      fold.open.set(volume, stretch);
      append.push(stretch);
      fold.last = stretch;
    }
    const fields = event.fields ?? {};
    if (event.kind === "take_kept") {
      stretch.kept += 1;
      if (fields.accepted === false) stretch.below += 1;
    } else if (event.kind === "take_failed") {
      stretch.failed += 1;
    } else {
      stretch.refused += 1;
      const reason = typeof fields.reason === "string" ? fields.reason : "unknown";
      stretch.reasons[reason] = (stretch.reasons[reason] ?? 0) + 1;
    }
    stretch.ts = event.ts ?? stretch.ts;
    if (!append.includes(stretch)) update.add(stretch);
  }
  return { append, update: [...update] };
}

// The sentence of a stretch of tries: the takes kept (below the threshold, failed), then
// the tries refused by reason, the most frequent first.
export function describeFold(stretch, t, format) {
  let head = counted(t, format, "count.takes_kept", stretch.kept);
  const parts = [head];
  if (stretch.below) parts.push(counted(t, format, "count.below_among", stretch.below));
  if (stretch.failed) parts.push(counted(t, format, "count.takes_failed", stretch.failed));
  head = format.list(parts);
  let text;
  if (!stretch.refused) text = t("journal.tries.plain", { head });
  else {
    const reasons = Object.entries(stretch.reasons)
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([code, count]) => t("journal.reason_count", { reason: word(t, "refusal", code),
        number: format.number(count) }));
    const refused = counted(t, format, "count.tries_refused", stretch.refused);
    text = t("journal.tries.refused", { head, reasons: format.list(reasons),
      refused_text: refused });
  }
  // begun before the first line shown: what is counted is that part only
  return stretch.partial ? t("journal.tries.partial", { text }) : text;
}

// The sentence of a run: how many lines, with what its sort adds up (the steps, their time);
// a sort without a sentence of its own gives the last line's.
export function describeRun(run, t, format) {
  const { events } = run;
  const last = describe(events[events.length - 1], t, format);
  const key = `journal.run.${run.sort}`;
  const text = counted(t, format, key, events.length, {
    steps: format.list(events.map((event) => word(t, "step", event.fields?.step))),
    seconds: format.duration(events.reduce((sum, event) => sum + (event.fields?.seconds ?? 0), 0)),
  });
  return text === `${key}.other`
    ? counted(t, format, "journal.run.alike", events.length, { last }) : text;
}

// Whether a scrolled list shows its last line (a few pixels of slack): new lines then keep
// it at the bottom; otherwise the reader's place is kept.
export function isAtBottom(box, slack = 8) {
  return box.scrollHeight - box.scrollTop - box.clientHeight <= slack;
}
