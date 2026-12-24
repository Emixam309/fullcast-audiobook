// The page's theme, set before anything is drawn (loaded in <head>, before the style is used:
// no module, which would run after the first display). "auto" follows the system; the header's
// button (app.js) chooses auto, light or dark, kept in this browser. style.css reads
// data-theme on <html>.
(() => {
  const KEY = "fullcast.theme";
  const CHOICES = ["auto", "light", "dark"];
  const system = matchMedia("(prefers-color-scheme: dark)");
  let choice = "auto";
  try {
    const kept = localStorage.getItem(KEY);
    if (CHOICES.includes(kept)) choice = kept;
  } catch {
    // storage refused: the system's theme
  }
  const apply = () => {
    const dark = choice === "dark" || (choice === "auto" && system.matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  };
  apply();
  system.addEventListener("change", apply);
  globalThis.fullcastTheme = {
    choice: () => choice,
    // the next of the three, applied and kept
    next() {
      choice = CHOICES[(CHOICES.indexOf(choice) + 1) % CHOICES.length];
      try {
        localStorage.setItem(KEY, choice);
      } catch {
        // not kept: holds until the page is reloaded
      }
      apply();
      return choice;
    },
  };
})();
