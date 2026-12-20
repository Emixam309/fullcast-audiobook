// The page's one polling loop, kept apart from the page so that it can be run alone.
//
// There is never more than one timer pending: every way in (the next turn, "try again now",
// the page shown again) goes through run(), which cancels the pending timer first, and the
// only place a timer is armed is arm(), which cancels the previous one too. A turn already
// running is never doubled: the call is dropped and the running turn arms the next one.
//
// createPoller({ turn, onError, isHidden, base, max, timers })
//   turn()                 async: one turn of the loop (fetch, then render)
//   onError(error, delay)  after a failed turn; delay: the wait before the next try (ms);
//                          return "stop" to end the loop (an invalid session key)
//   isHidden()             true while the page is hidden: no timer is armed then
//   timers                 { setTimeout, clearTimeout } (the tests give their own)
//
// restart() (a new session key) during a turn: that turn's outcome belongs to the old key and
// is dropped (a refusal of the old key must not stop the loop); a new turn starts at once.

export function createPoller({ turn, onError, isHidden, base = 2000, max = 30000, timers = globalThis }) {
  let timer = null;
  let delay = base;
  let running = false;
  let stopped = false;
  let generation = 0; // counts restart(): a turn's outcome counts only in its own generation

  function cancel() {
    if (timer !== null) timers.clearTimeout(timer);
    timer = null;
  }

  function arm(ms) {
    cancel();
    if (!stopped && !isHidden()) timer = timers.setTimeout(run, ms);
  }

  async function run() {
    cancel();
    if (running || stopped || isHidden()) return;
    running = true;
    const mine = generation;
    let failure = null;
    let failed = false;
    try {
      await turn();
    } catch (error) {
      failed = true;
      failure = error;
    } finally {
      running = false;
    }
    if (mine !== generation) return run(); // restarted meanwhile: the old key's outcome
    if (failed) {
      delay = Math.min(delay * 2, max);
      if (onError(failure, delay) === "stop") stopped = true;
    } else {
      delay = base;
    }
    arm(delay);
  }

  return {
    run,
    // "try again now": the back-off starts over
    retry() {
      delay = base;
      return run();
    },
    pause: cancel,
    // a new session key: the loop starts again even after a refusal stopped it
    restart() {
      generation += 1;
      stopped = false;
      delay = base;
      return run();
    },
    stop() {
      stopped = true;
      cancel();
    },
  };
}

// One turn's data: each source in order (sources: [key, fetch(client, previous, state)]).
// A source in `shared` (the overview, the events: every tab needs them) must answer, and so
// must the server: a failure of a shared source, no answer at all (status 0) or a refused key
// (401) fails the turn. Any other failure of a tab's source (a 404, a 500, no answer in time
// from that route, a fault of the page's own code) is that tab's: its last value is kept, the error is kept in
// failures[key] for its tab to show, and the next sources are still fetched. A source that
// answers again has its failure removed.
export async function fetchSources(sources, client, state, shared, failures) {
  for (const [key, fetch] of sources) {
    try {
      state[key] = await fetch(client, state[key], state);
      delete failures[key];
    } catch (error) {
      const status = error?.status;
      const silent = status === 0 && error?.code !== "timeout"; // the server is gone
      if (shared.has(key) || silent || status === 401) throw error;
      failures[key] = error;
    }
  }
}
