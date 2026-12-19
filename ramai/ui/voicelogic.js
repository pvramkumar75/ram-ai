// Voice helpers with no screen or microphone in them, so they can be tested on their own (tests/voicelogic.test.js).
//  - endWait: how long hands-free waits after you stop talking before it takes the sentence as finished.
//  - isEcho:  whether words heard while RAM AI is speaking are its own voice coming back through the microphone.
(function (root) {
  "use strict";
  // A sentence that ends on one of these is not finished yet ("send the report to Suresh and ...").
  const TRAIL = new Set(("and or but so to the a an of for with in on at from by about because then also plus " +
    "if when that which who after before into than like um uh er erm hmm ah aa matlab aur ya ki ka ke se ko par " +
    "mariyu inka leda ante").split(" "));
  const norm = s => String(s || "").toLowerCase().replace(/['’]/g, "").replace(/[^\p{L}\p{M}\p{N}\s]/gu, " ").replace(/\s+/g, " ").trim();
  const words = s => norm(s).split(" ").filter(Boolean);

  /** Milliseconds to wait after the last word. base: the user's pause setting; command: a known short command such as "stop". */
  function endWait(text, base, command) {
    base = Math.min(Math.max(Number(base) || 2000, 800), 5000);
    const w = words(text);
    if (!w.length) return base;
    if (command) return 600;                                       // "stop", "pause": act at once
    if (TRAIL.has(w[w.length - 1])) return Math.max(base * 2, 4000); // trailing off on "and", "um": you are still thinking
    if (w.length < 3) return base + 1000;                          // only the first words so far
    return base;
  }

  /** True when what was heard is (almost) only words RAM AI is saying itself. */
  function isEcho(heard, saying) {
    const said = new Set(words(saying)), w = words(heard);
    if (!w.length) return true;
    const novel = w.filter(x => !said.has(x));
    return novel.length < 2 || novel.length / w.length < 0.5;
  }

  const api = { endWait, isEcho, norm, words, TRAIL };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.RamVoice = api;
})(typeof window !== "undefined" ? window : globalThis);
