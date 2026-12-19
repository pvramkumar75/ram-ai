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
