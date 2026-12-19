// Every visible string of the page, in English and in French: t(key) picks the browser's
// language (French when the browser asks for it first, English otherwise).
// The table between the two markers is plain JSON: the tests read it.
// {name} in a string is replaced by the value of the same name: t("key", { name: 3 }).

/* strings:begin */
const STRINGS = {
  "en": {
    "app.title": "fullcast",
    "tabs.label": "Sections of the page",
    "tab.followup": "Follow-up",
    "tab.requests": "Requests",
    "tab.takes": "Takes",
    "tab.voices": "Voices",
    "tab.guard": "Guard",
    "tab.badge": "{count} waiting",
    "empty.followup": "Nothing to follow yet. Each volume in production will appear here with its current step, its progress and the latest events of its log.",
    "empty.requests": "No request yet. When the AI needs you to listen to something or to make a choice, its request will appear here and you will answer it on this page.",
    "empty.takes": "No assembled chapter yet. Once a chapter is assembled, you will be able to play it here take by take, with the text, the voice and the verdict of each take.",
    "empty.voices": "No voice to show yet. The voices of each volume will appear here with their references and auditions, so that you can approve or refuse them.",
    "empty.guard": "The GPU guard is not shown yet. Its switch, what it measures and the history of its pauses will appear here.",
    "connection.connecting": "Connecting to the server\u2026",
    "connection.connected": "Connected",
    "connection.disconnected": "Disconnected: the server does not answer. Next try in {seconds} s.",
    "connection.unauthorized": "This page has no valid session key. Open the address printed by fullcast ui.",
    "connection.retry": "Try again now",
    "error.generic": "Something went wrong (code {code})."
  },
  "fr": {
    "app.title": "fullcast",
    "tabs.label": "Sections de la page",
    "tab.followup": "Suivi",
    "tab.requests": "Demandes",
    "tab.takes": "Prises",
    "tab.voices": "Voix",
    "tab.guard": "Garde",
    "tab.badge": "{count} en attente",
    "empty.followup": "Rien à suivre pour l\u2019instant. Chaque tome en production apparaîtra ici, avec son étape en cours, son avancement et les derniers événements de son journal.",
    "empty.requests": "Aucune demande pour l\u2019instant. Quand l\u2019IA aura besoin que vous écoutiez quelque chose ou que vous fassiez un choix, sa demande apparaîtra ici et vous y répondrez sur cette page.",
    "empty.takes": "Aucun chapitre assemblé pour l\u2019instant. Dès qu\u2019un chapitre sera assemblé, vous pourrez l\u2019écouter ici prise par prise, avec le texte, la voix et le verdict de chacune.",
    "empty.voices": "Aucune voix à afficher pour l\u2019instant. Les voix de chaque tome apparaîtront ici avec leurs références et leurs auditions, pour que vous puissiez les approuver ou les refuser.",
    "empty.guard": "La garde de la carte graphique n\u2019est pas encore affichée. Son interrupteur, ce qu\u2019elle mesure et l\u2019historique de ses pauses apparaîtront ici.",
    "connection.connecting": "Connexion au serveur\u2026",
    "connection.connected": "Connecté",
    "connection.disconnected": "Déconnecté\u00a0: le serveur ne répond pas. Nouvel essai dans {seconds}\u00a0s.",
    "connection.unauthorized": "Cette page n\u2019a pas de clé de session valide. Ouvrez l\u2019adresse affichée par fullcast ui.",
    "connection.retry": "Réessayer maintenant",
    "error.generic": "Une erreur est survenue (code {code})."
  }
};
/* strings:end */

function pickLanguage(wanted) {
  for (const tag of wanted) {
    const base = String(tag).toLowerCase().split("-")[0];
    if (base in STRINGS) return base;
  }
  return "en";
}

export const LANGUAGE = pickLanguage(navigator.languages?.length ? navigator.languages : [navigator.language || "en"]);

export function t(key, values = {}) {
  const text = STRINGS[LANGUAGE][key] ?? STRINGS.en[key] ?? key;
  return text.replace(/\{([a-z_]+)\}/g, (whole, name) => (name in values ? String(values[name]) : whole));
}

// Fill the elements of the page that name a string: data-i18n (text), data-i18n-label
// (aria-label).
export function translatePage(root = document) {
  document.documentElement.lang = LANGUAGE;
  for (const element of root.querySelectorAll("[data-i18n]")) {
    element.textContent = t(element.dataset.i18n);
  }
  for (const element of root.querySelectorAll("[data-i18n-label]")) {
    element.setAttribute("aria-label", t(element.dataset.i18nLabel));
  }
}
