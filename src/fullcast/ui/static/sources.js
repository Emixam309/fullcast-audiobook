// The data every tab shares, fetched in each turn of the polling loop: the overview (the work
// and each volume's state; the tabs' own sources read it, so they wait for it) and the event
// log (read from where it stopped; each event numbered as it comes, see journal.js).

import { mergeEvents } from "./journal.js";
import { registerSource } from "./tabs.js";

const KEPT_EVENTS = 500;

registerSource("overview", (client) => client.get("/api/overview"), { first: true });
registerSource("events", async (client, previous, state) => {
  const answer = await client.get("/api/events", { since: state.eventsNext ?? undefined });
  const merged = mergeEvents(previous, answer, state.eventsLog ?? { seq: 0, epoch: 0 }, KEPT_EVENTS);
  state.eventsNext = answer.next;
  state.eventsLog = merged.state;
  state.events = merged.events; // with its log: the page may be drawn before this returns
  return merged.events;
});
