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

export function createPoller({ turn, onError, isHidden, base = 2000, max = 30000, timers = globalThis }) {
  let timer = null;
  let delay = base;
  let running = false;
  let stopped = false;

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
    try {
      await turn();
      delay = base;
    } catch (error) {
      delay = Math.min(delay * 2, max);
      if (onError(error, delay) === "stop") stopped = true;
    } finally {
      running = false;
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
