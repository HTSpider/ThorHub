// Thor Hub's own page script with a pretend page and a pretend Thor: sound on opening, and what comes back after a drop.
const fs = require("fs"), path = require("path"), vm = require("vm");
const html = fs.readFileSync(path.join(__dirname, "../hub/thor_hub.html"), "utf8");
const code = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).join("\n");
let failures = 0;
const check = (name, ok, detail) => { console.log((ok ? "PASS " : "FAIL ") + name + (ok ? "" : "  " + JSON.stringify(detail))); if (!ok) failures++; };
const later = ms => new Promise(r => setTimeout(r, ms));
function thing() {
  const kept = { classList: { add() {}, remove() {}, toggle() {}, contains: () => true }, style: {}, dataset: {}, value: "", querySelectorAll: () => [], querySelector: () => null, getBoundingClientRect: () => ({ left: 0, top: 0, width: 9, height: 9 }), addEventListener() {}, appendChild() {}, append() {}, setAttribute() {}, focus() {} };
  return kept;
}
function open(answers) {
  const calls = [], ids = {};
  const api = new Proxy({}, { get: (_, name) => async (...args) => { calls.push([name, ...args]); const a = answers[name]; return typeof a === "function" ? a(...args) : a ?? { ok: true, message: "" }; } });
  const document = Object.assign(thing(), { getElementById: id => ids[id] ||= thing(), querySelector: s => ids[s] ||= thing(), body: thing(), documentElement: thing(), createElement: thing, hidden: false });
  const box = { document, console, performance, setTimeout, clearTimeout, setInterval() {}, clearInterval() {}, requestAnimationFrame: f => setTimeout(f, 0), cancelAnimationFrame() {}, ResizeObserver: class { observe() {} }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, addEventListener() {}, innerWidth: 900, pywebview: { api }, navigator: {} };
  box.window = box; vm.createContext(box); vm.runInContext(code, box);
  return { box, calls, run: s => vm.runInContext(s, box), count: (n, first) => calls.filter(c => c[0] === n && (first === undefined || c[1] === first)).length };
}
const on = { connected: true, name: "Thor", displays: [[0, ""], [4, ""]] };
(async () => {
  let h = open({}); h.run(`show(${JSON.stringify(on)})`); await later(20);
  check("opening starts the sound on this PC, once", h.count("sound_pc", true) === 1, h.calls);
  h.run("soundWanted = true; drawSound(false); soundSwitched(false)"); await later(20); h.run("keepSound(false)"); await later(20);
  check("Sound on Thor stays on the Thor", h.count("sound_pc", true) === 1 && h.count("sound_pc", false) === 1, h.calls);

  h = open({}); h.run("keepSound(false)"); await later(20); h.run("keepSound(true)"); h.run("keepSound(false)"); await later(20);
  check("sound lost in a drop comes back", h.count("sound_pc", true) === 2, h.calls);

  h = open({ sound_pc: { ok: false, message: "no" } }); for (let i = 0; i < 6; i++) { h.run("keepSound(false)"); await later(5); }
  check("a Thor that won't share its sound is asked three times at most", h.count("sound_pc", true) === 3, h.count("sound_pc"));

  const minimised = async answers => { const m = open(answers); m.run(`show(${JSON.stringify(on)}); started = true`); await later(20); m.box.document.hidden = true; return m; };
  h = await minimised({ pulse: { connected: true, sound: false } }); h.run("pulse()"); await later(20);
  check("sound lost while minimised comes back", h.count("pulse") === 1 && h.count("sound_pc", true) === 2, h.calls);
  h.run("soundSwitched(false)"); await later(20); h.run("pulse()"); await later(20);
  check("minimised with Sound on Thor: left alone", h.count("pulse") === 1 && h.count("sound_pc", true) === 2, h.calls);
  h = await minimised({ pulse: { connected: true, sound: false }, sound_pc: { ok: false, message: "no" } });
  for (let i = 0; i < 6; i++) { h.run("pulse()"); await later(10); }
  check("minimised, a Thor that won't share its sound: the checks stop", h.count("sound_pc", true) === 3 && h.count("pulse") === 2, h.calls);

  let tries = 0; h = open({ play: () => ++tries === 2 ? { ok: false, message: "away" } : { ok: true, message: "Playing." } });
  h.run("play('both')"); await later(20); h.run("playStopped('gone')"); await later(1700);
  check("the picture comes back by itself, both screens with sound", tries === 3 && h.run("playing") === "both" && h.calls.filter(c => c[0] === "play").every(c => c[1] === "both" && c[2] === true), h.calls);

  h = open({ play: () => ({ ok: true, message: "Playing." }) }); h.run("play('top')"); await later(10);
  for (let i = 0; i < 6; i++) { h.run("playStopped('gone')"); await later(10); }
  check("a picture that keeps dropping stops trying", h.run("playing") === "" && h.count("play") === 5, h.count("play"));

  h = open({ pulse: { connected: true, sound: true }, screens: [[0, ""], [4, ""]] });
  h.run(`show(${JSON.stringify({ ...on, displays: [[0, ""]] })}); started = true`); await later(20);
  check("one screen found: Both is off", h.run("screens.length") === 1);
  h.run("pulse()"); await later(20); h.run("pulse()"); await later(20);
  check("the bottom screen is found later, then it stops looking", h.run("screens.length") === 2 && h.count("screens") === 1, h.calls);
  process.exit(failures ? 1 : 0);
})();
