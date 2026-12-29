// Voice helpers with no screen or microphone in them, so they can be tested on their own (tests/voicelogic.test.js).
//  - endWait: how long hands-free waits after you stop talking before it takes the sentence as finished.
//  - isEcho:  whether words heard while RAM AI is speaking are its own voice coming back through the microphone.
//  - yours:   what is left of a sentence you began while it was speaking, once its own words are taken off the front.
//  - isTail:  whether words heard right after it stopped are just the end of its own reply.
//  - isCall:  whether you only said its name ("Hey RAM AI"), which is not a task.
//  - line / humanise / pickVoice: how it sounds. Short, warm, varied sentences with contractions, and the most natural voice available.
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

  // ---- how it sounds -------------------------------------------------------------------------------------------------
  // What RAM AI says on its own (not the answer to a task). Several ways to say each, taken in turn, so it never repeats itself.
  const LINES = {
    on: ["Voice is on. What can I do for you?", "I'm listening. Go ahead.", "Voice is on. Tell me what you need."],
    here: ["Yes, I'm here. What do you need?", "I'm listening. Go ahead.", "Hi! What can I do for you?"],
    start: ["Sure, I'm on it.", "Okay, starting now.", "Got it. Working on it."],
    queued: ["Okay, I'll add that in.", "Got it. I'll work that in."],
    changed: ["Okay, I'll change that and show you before anything goes out.", "Sure. I'll redo it and check with you first."],
    answered: ["Thanks, got it. Carrying on.", "Perfect, thanks. Carrying on."],
    waiting: ["Got it. I just need your okay on the screen first.", "Got it. There's something on the screen waiting for your okay first."],
    cancelled: ["Okay, I've cancelled that.", "Alright, that's cancelled."],
    button: ["I can't take a spoken yes for that one. Please press the button on the screen.", "For safety, I need you to press the button on the screen for that."],
    approved: ["Okay, approved. Carrying on.", "Confirmed. I'll go ahead."],
    sayConfirm: ["Just say \"confirm\" and I'll go ahead, or tell me what to change.", "Say \"confirm\" to go ahead, or tell me what to change."],
    nothing: ["There's nothing waiting for your okay.", "Nothing needs your okay right now."],
    stopped: ["Okay, I've stopped.", "Stopped."],
    idle: ["There's nothing running right now.", "Nothing's running at the moment."],
    paused: ["Paused. Say resume when you're ready.", "Okay, I'm holding. Say resume when you want me to go on."],
    resumed: ["Okay, carrying on.", "Right, carrying on."],
    done: ["All done.", "Done.", "That's finished."],
    partly: ["I only got part of that done.", "Only part of that worked."],
    failed: ["Sorry, I couldn't finish that.", "Sorry, that didn't work."],
    question: ["Quick question.", "One question for you."],
    muted: ["Okay, I'll stay quiet. I'm still listening.", "Muted. I'm still listening."],
    unmuted: ["Okay, I'm talking again.", "Voice is back on."],
  };
  const turn = {};
  function line(key) { const a = LINES[key], i = turn[key] = ((turn[key] ?? -1) + 1) % a.length; return a[i]; }
  function reset() { for (const k of Object.keys(turn)) delete turn[k]; }

  const PAIRS = { "i am": "I'm", "i will": "I'll", "i would": "I'd", "you are": "you're", "you will": "you'll", "we are": "we're", "they are": "they're",
    "it is": "it's", "that is": "that's", "there is": "there's", "here is": "here's", "what is": "what's", "let us": "let's",
    "do not": "don't", "does not": "doesn't", "did not": "didn't", "is not": "isn't", "are not": "aren't", "was not": "wasn't", "were not": "weren't",
    "has not": "hasn't", "have not": "haven't", "had not": "hadn't", "will not": "won't", "would not": "wouldn't", "could not": "couldn't",
    "should not": "shouldn't", "cannot": "can't", "can not": "can't" };
  const PAIR_RE = new RegExp("\\b(" + Object.keys(PAIRS).sort((a, b) => b.length - a.length).join("|") + ")\\b(?=\\s+[\\p{L}\\p{N}])", "giu");
  const KEEP_RE = new RegExp("\\b(" + ["do not", "does not", "did not", "is not", "are not", "was not", "were not", "has not", "have not", "had not", "will not",
    "would not", "could not", "should not", "cannot", "can not"].join("|") + ")\\b", "giu");
  const cased = (m, r) => (m[0] !== m[0].toLowerCase() && r[0] !== "I" ? r[0].toUpperCase() + r.slice(1) : r);
  /** Written text, made to sound like a person talking: contractions, no symbols or stiff phrases a voice would read out. */
  function humanise(text) {
    return String(text || "")
      .replace(/\p{Extended_Pictographic}|\uFE0F/gu, "")
      .replace(/^\s*(summary|result|outcome|answer|done)\s*[:\-\u2013\u2014]\s*/i, "")
      .replace(/\b(please note that|as requested,?|kindly)\s+/gi, "")
      .replace(/\s*\bsuccessfully\b/gi, "")
      .replace(/\bI have been unable to\b/gi, "I couldn't").replace(/\bI was unable to\b/gi, "I couldn't").replace(/\bunable to\b/gi, "not able to")
      .replace(/\be\.g\.,?/gi, "for example").replace(/\bi\.e\.,?/gi, "that is").replace(/\betc\.?/gi, "and so on").replace(/\bvs\.?/gi, "versus")
      .replace(/\s*&\s*/g, " and ").replace(/(\d)\s*%/g, "$1 percent").replace(/\s*[\u2013\u2014]\s*/g, ", ")
      .replace(PAIR_RE, m => cased(m, PAIRS[m.toLowerCase()])).replace(KEEP_RE, m => cased(m, PAIRS[m.toLowerCase()]))
      .replace(/\s{2,}/g, " ").replace(/\s+([,.!?])/g, "$1").trim();
  }

  // ---- approving by voice ---------------------------------------------------------------------------------------------
  /** What a short spoken answer to "may I send this?" means: "no" (always accepted), "confirm" (the one word that approves),
   * "yes" (not enough on its own: RAM AI asks for "confirm"), or null (a change request or chatter, which is not an answer).
   * yes / no are the word sets for the languages in use. */
  function verdict(said, yes, no) {
    const w = words(said);
    if (!w.length || w.length > 6) return null;                                      // a longer sentence is a request, not an answer
    if (w.some(x => no.has(x))) return w.every(x => no.has(x) || yes.has(x)) ? "no" : null;
    if (w.some(x => x === "confirm" || x === "confirmed")) return w.length <= 4 && w.every(x => x === "confirm" || x === "confirmed" || x === "i" || yes.has(x)) ? "confirm" : null;
    return w.every(x => yes.has(x)) ? "yes" : null;
  }
  const unshout = s => s.replace(/^[A-Z][A-Z ]{3,}/, m => m.charAt(0) + m.slice(1).toLowerCase());     // "SEND EMAIL from ..." is not read letter by letter
  /** The action in a few spoken words: the lines above the message body, minus the empty ones ("Cc: -"), not the whole text. */
  function gist(summary, max) {
    const out = [];
    for (const raw of String(summary || "").split("\n")) {
      const l = raw.trim();
      if (!l) continue;
      if (/^---/.test(l)) break;
      if (/^(reversible|performed on)\b/i.test(l) || /^(cc|bcc)\s*:\s*-?\s*$/i.test(l) || /^attachments\s*:\s*none/i.test(l) || l.startsWith("\u26A0")) continue;
      out.push(unshout(l).replace(/[.\s]+$/, ""));
      if (out.length >= 3) break;
    }
    const s = out.join(". ");
    return s.length > (max || 220) ? s.slice(0, max || 220).replace(/\s\S*$/, "") : s;
  }

  // ---- is it a request at all? ----------------------------------------------------------------------------------------
  // A television or people talking nearby must not become tasks: a task holds the screen, so one started by noise makes
  // RAM AI look stuck. A request says what to do near its start, asks a question, or follows RAM AI's name.
  const FILLER = new Set(("ok okay so and yeah yes hey hi hello um uh uhm please now then also alright right well just ram ai ramai alexa jarvis " +
    "kindly again").split(" "));
  const DO = new Set(("open close start stop send reply forward mail email message call text write draft type create make build prepare generate add " +
    "remove delete change edit update rename move copy save print download upload attach share check find search look show read list get fetch give " +
    "tell summarize summarise translate compare calculate book order schedule remind set turn switch play pause resume cancel undo go navigate visit " +
    "browse click press scroll select fill submit login log sign run launch restart refresh minimize maximize take bring pick choose use sort filter " +
    "count export import extract convert merge split plan track follow review verify confirm approve reject ask remember note record join mute unmute " +
    "keep let help explain enable disable lock unlock connect disconnect install uninstall clean organise organize arrange fix repair please").split(" "));
  const APPS = new Set("outlook whatsapp chatgpt google youtube chrome edge excel word powerpoint telegram gmail sap notepad teams explorer".split(" "));
  const ASK = new Set("what whats who when where which why how is are do does did can could will would should has have any".split(" "));
  const FIX = new Set("no not instead actually only skip first second third last next wait dont".split(" "));      // corrections of a running task
  function isRequest(said, correcting) {
    const plain = String(said || "");
    if (/[^\u0000-\u024F\u2000-\u27BF]/.test(plain)) return true;          // another script: these English word lists do not apply
    const w = words(plain.replace(/['\u2019]/g, ""));
    let i = 0;
    while (i < w.length && FILLER.has(w[i])) i++;
    const r = w.slice(i);
    if (!r.length) return false;
    if (ASK.has(r[0]) || APPS.has(r[0]) || (correcting && FIX.has(r[0])) || r.includes("please")) return true;
    const head = r.slice(0, 4).join(" ");
    if (/^(i want|i need|id like|i would like|lets|can you|could you|would you|will you)\b/.test(head)) return true;
    return r.slice(0, 4).some(x => DO.has(x));      // "in Outlook open the latest mail", "under the date select today"
  }

  /** Short words that only make sense right after RAM AI answered: "continue", "try again", "the other one", "and the price". */
  const FOLLOW = /^(?:(?:please|now|then|ok|okay|yes|no) )*(?:(?:continue|carry on|keep going|go on|go ahead|proceed|resume|again|once more|try (?:it |that )?again|retry|do (?:it|that) again|same again|finish it)(?: (?:it|that|please|now|with (?:it|that)))?|(?:the|that|this) (?:other|first|second|third|last|next|same) one|(?:and|also) (?:the|his|her|their|its|for|in|on) (?:\w+ ?){1,3}|i mean(?:t)? .+)$/;
  function isFollowUp(said) { const w = words(said); return w.length > 0 && w.length <= 14 && FOLLOW.test(w.join(" ")); }

  /** The voice to speak with: the one you chose, else the most natural one for the language (Microsoft's "Natural" voices sound
   * like a person; the older built-in ones sound like a machine). natural=false keeps to voices installed on this PC. */
  function pickVoice(voices, o) {
    o = o || {};
    const lang = String(o.lang || "en-IN").replace("_", "-"), base = lang.slice(0, 2).toLowerCase();
    const vs = (voices || []).filter(v => v && v.name);
    const chosen = o.name && vs.find(v => v.name === o.name);
    if (chosen && (o.natural !== false || chosen.localService !== false)) return chosen;
    const fit = vs.filter(v => String(v.lang).replace("_", "-").slice(0, 2).toLowerCase() === base && (o.natural !== false || v.localService !== false));
    const GOOD = /neerja|prabhat|aria|jenny|sonia|libby|ryan|guy|swara|madhur|ava|emma|andrew|brian/i;
    const rank = v => {
      const natural = /natural|neural/i.test(v.name), online = v.localService === false;
      let r = String(v.lang).replace("_", "-") === lang ? 12 : 0;
      if (o.natural !== false) r += (natural ? 50 : 0) + (online ? 6 : 0) + (GOOD.test(v.name) ? 8 : 0);
      else r += online ? -100 : 20;
      return r;
    };
    return fit.slice().sort((a, b) => rank(b) - rank(a))[0] || null;
  }

  const api = { endWait, isEcho, yours, begun, isTail, isCall, norm, words, TRAIL, line, reset, humanise, pickVoice, LINES, verdict, gist, isRequest, isFollowUp };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.RamVoice = api;
})(typeof window !== "undefined" ? window : globalThis);
