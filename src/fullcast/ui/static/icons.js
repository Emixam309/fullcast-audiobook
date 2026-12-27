// The page's icons, drawn as lines in the colour of the text around them (style.css .icon).
//
//   icon("home")   a new <svg>, hidden from screen readers: the text beside it says the same

const SVG = ["http:", "", "www.w3.org", "2000", "svg"].join("/"); // the name, not an address

const SHAPES = {
  check: [["path", { d: "M5 12.5l4.5 4.5L19 7.5" }]],
  home: [["path", { d: "M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z" }]],
  inbox: [["path", { d: "M4 13l2.5-8h11L20 13v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z" }],
    ["path", { d: "M4 13h4.5a3.5 3.5 0 0 0 7 0H20" }]],
  shield: [["path", { d: "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z" }]],
  list: [["path", { d: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" }]],
  lock: [["rect", { x: "5", y: "11", width: "14", height: "9", rx: "2" }],
    ["path", { d: "M8 11V8a4 4 0 0 1 8 0v3" }]],
  play: [["path", { d: "M7 4.5v15l12.5-7.5z" }]],
  pause: [["path", { d: "M7 5h3.5v14H7zM13.5 5H17v14h-3.5z" }]],
  ear: [["path", { d: "M7 10a5 5 0 0 1 10 0c0 3-3 3.5-3 6.5a3 3 0 0 1-5.5 1.5" }],
    ["path", { d: "M10 10a2 2 0 0 1 4 0" }]],
  music: [["path", { d: "M9 18V6l10-2v12" }],
    ["circle", { cx: "6.5", cy: "18", r: "2.5" }],
    ["circle", { cx: "16.5", cy: "16", r: "2.5" }]],
  mic: [["rect", { x: "9", y: "3", width: "6", height: "11", rx: "3" }],
    ["path", { d: "M6 11a6 6 0 0 0 12 0M12 17v4" }]],
  people: [["circle", { cx: "9", cy: "8", r: "3.5" }],
    ["path", { d: "M3 19.5a6 6 0 0 1 12 0M15.5 4.8a3.5 3.5 0 0 1 0 6.4M17.5 14a6 6 0 0 1 3.5 5.5" }]],
  archive: [["rect", { x: "3", y: "4", width: "18", height: "5", rx: "1" }],
    ["path", { d: "M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9M10 13h4" }]],
  search: [["circle", { cx: "11", cy: "11", r: "6" }],
    ["path", { d: "M20 20l-4.5-4.5" }]],
  book: [["path", { d: "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z" }],
    ["path", { d: "M5 17a3 3 0 0 1 3-3h11" }]],
  menu: [["path", { d: "M4 7h16M4 12h16M4 17h16" }]],
  auto: [["circle", { cx: "12", cy: "12", r: "8" }],
    ["path", { d: "M12 4v16M12 8h5M12 12h8M12 16h5" }]],
  sun: [["circle", { cx: "12", cy: "12", r: "4" }],
    ["path", { d: "M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4" }]],
  moon: [["path", { d: "M19 14.5A8 8 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z" }]],
};

export function icon(name) {
  const root = document.createElementNS(SVG, "svg");
  root.setAttribute("viewBox", "0 0 24 24");
  root.setAttribute("class", "icon");
  root.setAttribute("aria-hidden", "true");
  for (const [tag, attributes] of SHAPES[name]) {
    const shape = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) shape.setAttribute(key, value);
    root.append(shape);
  }
  return root;
}
