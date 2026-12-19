// Voice helpers with no screen or microphone in them, so they can be tested on their own (tests/voicelogic.test.js).
//  - endWait: how long hands-free waits after you stop talking before it takes the sentence as finished.
//  - isEcho:  whether words heard while RAM AI is speaking are its own voice coming back through the microphone.
//  - yours:   what is left of a sentence you began while it was speaking, once its own words are taken off the front.
//  - isTail:  whether words heard right after it stopped are just the end of its own reply.
//  - isCall:  whether you only said its name ("Hey RAM AI"), which is not a task.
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
    const mostlyNew = (list, least) => { const n = list.filter(x => !said.has(x)).length; return n >= least && n / list.length >= 0.5; };
    // new words overall, or after the part of the reply that was caught first (then one more word, as names are often misheard)
    return !mostlyNew(w, 2) && !mostlyNew(words(yours(heard, saying)), 3);
  }

  /** You talked over a reply: the microphone also heard the reply, usually just before your words. Returns your words only. */
  function yours(heard, saying) {
    const raw = String(heard || "").trim().split(/\s+/).filter(Boolean), w = raw.map(x => words(x).join("")), said = words(saying);
    let best = 0;
    for (let from = 0; from < said.length; from++) {        // the reply may have been caught from any point on
      let i = 0, j = from;
      while (i < w.length) {
        let k = j; while (k < said.length && k - j < 3 && said[k] !== w[i]) k++;      // a word or two it did not catch
        if (k < said.length && said[k] === w[i]) { i++; j = k + 1; } else break;
      }
      best = Math.max(best, i);
    }
    if (best < 3) return raw.join(" ");                      // too little to be sure it is the reply
    const rest = raw.slice(best);
    return rest.length < 2 && best >= 4 ? "" : rest.join(" ");   // one odd word after the whole reply is a mishearing
  }
  /** The reply has just ended: had you already begun a sentence over its last words? */
  function begun(heard, saying) {
    const said = new Set(words(saying)), rest = words(yours(heard, saying));
    const n = rest.filter(x => !said.has(x)).length;
    return rest.length < words(heard).length && n >= 2 && n / rest.length >= 0.5;
  }
  function isTail(heard, saying) {
    const w = words(heard), s = words(saying);
    return w.length > 0 && w.length <= s.length && w.every((x, i) => x === s[s.length - w.length + i]);
  }
  function isCall(text, phrase) {
    const n = norm(text);
    return /^(?:(?:hey|hi|hello|ok|okay) )?(?:ram ai|ramai|ram a i|ram eye)$/.test(n) || (!!norm(phrase) && n === norm(phrase));
  }

  const api = { endWait, isEcho, yours, begun, isTail, isCall, norm, words, TRAIL };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.RamVoice = api;
})(typeof window !== "undefined" ? window : globalThis);
