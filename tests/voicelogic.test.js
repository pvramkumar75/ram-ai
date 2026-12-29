// node --test tests/voicelogic.test.js
const test = require("node:test"), assert = require("node:assert");
const V = require("../ramai/ui/voicelogic.js");

test("a finished sentence waits the normal pause", () => assert.equal(V.endWait("send the copper report to Suresh", 2000), 2000));
test("trailing off on 'and' / 'um' waits much longer", () => {
  assert.ok(V.endWait("send the copper report to Suresh and", 2000) >= 4000);
  assert.ok(V.endWait("email KVR about the, um", 2000) >= 4000);
});
test("the first word or two waits a little longer", () => assert.equal(V.endWait("send mail", 2000), 3000));
test("commands act at once", () => assert.equal(V.endWait("stop", 2000, true), 600));
test("pause setting is kept within sensible limits", () => { assert.equal(V.endWait("a b c d", 100), 800); assert.equal(V.endWait("a b c d", 99999), 5000); });
test("its own voice is ignored", () => {
  assert.ok(V.isEcho("the task is complete", "The task is complete. Three mails were sent."));
  assert.ok(V.isEcho("three mails were", "The task is complete. Three mails were sent."));
});
test("the user cutting in is noticed", () => {
  assert.ok(!V.isEcho("no wait send it to ravi instead", "Your approval is required to send this email."));
});
// What really happened on 19 Dec: after one interruption RAM AI took its own replies as new tasks.
const DONE = "The task is complete. Hey Asha, I'm here and ready. The full details are on screen.";
test("its own reply heard back is not your words", () => {
  assert.equal(V.yours("Understood, starting the task. Now what?", "Understood. Starting the task now."), "");
  assert.equal(V.yours("starting the task now", "Understood. Starting the task now."), "");
});
test("only your words are kept when you talk over a reply", () => {
  assert.equal(V.yours("Understood. Starting the task now what task are you talking about?", "Understood. Starting the task now."), "what task are you talking about?");
  assert.equal(V.yours("no, send it to Ravi instead", DONE), "no, send it to Ravi instead");
  assert.equal(V.yours("stop", "Understood. Starting the task now."), "stop");
  assert.equal(V.yours("the task is not complete", DONE), "not complete");
});
test("the last words of a reply are recognised, your answer is not", () => {
  assert.ok(V.isTail("are on screen", DONE));
  assert.ok(!V.isTail("show me the details", DONE));
  assert.ok(!V.isTail("", DONE));
});
test("its name alone is a call, not a task", () => {
  for (const t of ["Hey Ram AI.", "Ram AI", "ok ramai", "Hi Ram A.I."]) assert.ok(V.isCall(t, "hey ram ai"), t);
  assert.ok(V.isCall("Hey Jarvis", "hey jarvis"));
  assert.ok(!V.isCall("Hey Ram AI open Excel", "hey ram ai"));
});
test("cutting in late in a long reply is noticed at once, a misheard name is not", () => {
  assert.ok(!V.isEcho("understood starting the task no make it", "Understood. Starting the task now."));
  assert.ok(V.isEcho("understood starting the task now what", "Understood. Starting the task now."));
  assert.ok(V.isEcho("the task is complete hey as her", DONE));
});
test("a sentence begun over the last words of a reply is kept", () => {
  assert.ok(V.begun("understood starting the task no make", "Understood. Starting the task now."));
  assert.ok(!V.begun("understood starting the task now what", "Understood. Starting the task now."));
  assert.ok(!V.begun("", DONE));
});

// How it sounds: short, warm, varied; the most natural voice; no stiff or symbol-heavy phrases read out.
test("what it says on its own varies and never repeats the same sentence twice in a row", () => {
  V.reset();
  const a = V.line("start"), b = V.line("start"), c = V.line("start"), d = V.line("start");
  assert.notEqual(a, b); assert.notEqual(b, c); assert.equal(a, d);
  for (const k of Object.keys(V.LINES)) for (const s of V.LINES[k]) assert.ok(!/\b(Understood|Noted|I will|I am|do not|cannot)\b/.test(s), s);     // no robot talk
});
test("written text is made to sound like a person talking", () => {
  assert.equal(V.humanise("I have successfully found 3 mails & I cannot open the file."), "I have found 3 mails and I can't open the file.");
  assert.equal(V.humanise("Summary: It is not there — 45% done."), "It's not there, 45 percent done.");
  assert.equal(V.humanise("The file was not saved, e.g. the folder is full."), "The file wasn't saved, for example the folder is full.");
  assert.equal(V.humanise("All set \u{1F389}"), "All set");
  assert.equal(V.humanise("Yes it is"), "Yes it is");      // only before another word
});
const voice = (name, lang, local) => ({ name, lang, localService: local });
const VOICES = [voice("Microsoft Heera - English (India)", "en-IN", true), voice("Microsoft Zira - English (United States)", "en-US", true),
  voice("Microsoft Neerja Online (Natural) - English (India)", "en-IN", false), voice("Microsoft Aria Online (Natural) - English (United States)", "en-US", false),
  voice("Microsoft Swara Online (Natural) - Hindi (India)", "hi-IN", false)];
test("the most natural voice for the language is chosen, not the machine-like one", () => {
  assert.equal(V.pickVoice(VOICES, { lang: "en-IN" }).name, "Microsoft Neerja Online (Natural) - English (India)");
  assert.equal(V.pickVoice(VOICES, { lang: "en-US" }).name, "Microsoft Aria Online (Natural) - English (United States)");
  assert.equal(V.pickVoice(VOICES, { lang: "hi-IN" }).name, "Microsoft Swara Online (Natural) - Hindi (India)");
});
test("with online voices switched off, only voices on this PC are used", () => {
  assert.equal(V.pickVoice(VOICES, { lang: "en-IN", natural: false }).name, "Microsoft Heera - English (India)");
  assert.equal(V.pickVoice(VOICES, { lang: "hi-IN", natural: false }), null);
});
test("a voice picked in Settings wins, unless it is online and online voices are off", () => {
  assert.equal(V.pickVoice(VOICES, { lang: "en-IN", name: "Microsoft Zira - English (United States)" }).name, "Microsoft Zira - English (United States)");
  assert.equal(V.pickVoice(VOICES, { lang: "en-IN", name: "Microsoft Aria Online (Natural) - English (United States)", natural: false }).name, "Microsoft Heera - English (India)");
  assert.equal(V.pickVoice([], { lang: "en-IN" }), null);
});

// Approving by voice: only the word "confirm" approves; "yes" alone asks for it; "no" always works; longer sentences are requests.
const yes = new Set("yes|yeah|yep|ok|okay|sure|approve|approved|send|go|ahead|do|it|please|now|that|this|the|mail|email|message".split("|"));
const no = new Set("no|nope|dont|not|reject|decline".split("|"));
test("only 'confirm' approves", () => {
  for (const s of ["confirm", "Confirm.", "yes confirm", "confirmed", "yes, I confirm", "ok confirm send it"]) assert.equal(V.verdict(s, yes, no), "confirm", s);
});
test("a plain yes is not enough: it gets a reminder to say confirm", () => {
  for (const s of ["yes", "okay", "yes send it", "go ahead", "sure please"]) assert.equal(V.verdict(s, yes, no), "yes", s);
});
test("no always works, even inside a few words", () => {
  for (const s of ["no", "no don't send it", "don't", "reject"]) assert.equal(V.verdict(s, yes, no), "no", s);
});
test("a change request or chatter is not an answer", () => {
  for (const s of ["no make the subject shorter", "send it to Suresh instead", "yes but change the date to Friday please", "what is the weather", "confirm the meeting with Ravi tomorrow morning", ""]) assert.equal(V.verdict(s, yes, no), null, s);
});
test("what RAM AI reads out is its own prompt, never an approval", () => {
  assert.equal(V.verdict("Say confirm to go ahead, or no to leave it.", yes, no), null);      // its own words coming back through the microphone
});
test("the action is read out in a few words, not the whole message", () => {
  const s = "SEND EMAIL from Outlook account\nTo: ravi@example.com\nCc: -\nBcc: -\nSubject: Sample quote\nAttachments: none\n--- message ---\nLong body here\nReversible: NO — cannot be undone\nPerformed on: Office PC";
  assert.equal(V.gist(s), "Send email from Outlook account. To: ravi@example.com. Subject: Sample quote");
  assert.ok(!/Long body|Reversible|Performed/.test(V.gist(s)));
  assert.ok(V.gist("x ".repeat(300)).length <= 220);
});

// Talk nearby (a cooking show, a conversation) must not become a task.
test("noise from a television or people nearby is not a request", () => {
  for (const s of ["With a little salt the sauce turns out thick and you get a lovely glossy finish on the noodles", "Kal subah dekhte hain yaar.",
    "Arre thoda idhar bhi dena.", "And yeah, yeah.", "OK I found two of them. You're talking about the other one.",
    "So that I can see it.", "salt and pepper noodles"]) assert.equal(V.isRequest(s), false, s);
});
test("real commands and questions still are", () => {
  for (const s of ["Open Outlook.", "Hi, Alexa, Open Outlook.", "Check my unread mails and summarize", "Now send a mail to the team say hi",
    "Open the latest energy news.", "Can you please go to the cinema website and see if I can get the tickets", "Under the date select today.",
    "What is the weather today", "In Outlook open the latest mail", "Send a message to the supplier and ask about delivery", "I want the last three mails",
    "Latest follow up report."]) assert.equal(V.isRequest(s), true, s);
  assert.equal(V.isRequest("no the other one", true), true);                    // correcting a running task
});

test("short words that carry on the chat are heard right after an answer", () => {
  for (const s of ["Continue.", "carry on", "Try again", "please try that again", "the other one", "No, the second one", "and the price", "and for the red one", "I mean in Chrome", "once more"])
    assert.equal(V.isFollowUp(s), true, s);
  for (const s of ["and yeah yeah", "he told me about the other one yesterday", "the one with the green lid is nice", "again he said no", "so that I can see it", ""])
    assert.equal(V.isFollowUp(s), false, s);
});
