// The data every view shares, fetched in each turn of the polling loop, whatever the view and
// however many volumes the work has: the overview (the work, its volumes, what waits for the
// owner; the views' own sources read it, so they wait for it), a card per volume (in one
// request: the left column's dots, Home, a volume's Summary) and the event log (read from where
// it stopped; each event numbered as it comes, see journal.js).

import { mergeEvents } from "./journal.js";
import { registerSource } from "./views.js";

const KEPT_EVENTS = 500;

registerSource("overview", (client) => client.get("/api/overview"), { first: true });
// By name, in the order of the volumes.
registerSource("volumes", async (client) => {
  const { volumes } = await client.get("/api/volumes");
  return Object.fromEntries(volumes.map((card) => [card.volume, card]));
});
registerSource("events", async (client, previous, state) => {
  const answer = await client.get("/api/events", { since: state.eventsNext ?? undefined });
  const merged = mergeEvents(previous, answer, state.eventsLog ?? { seq: 0, epoch: 0 }, KEPT_EVENTS);
  state.eventsNext = answer.next;
  state.eventsLog = merged.state;
  state.events = merged.events; // with its log: the page may be drawn before this returns
  return merged.events;
});
