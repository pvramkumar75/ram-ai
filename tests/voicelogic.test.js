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
