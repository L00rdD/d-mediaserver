// Tests of the Log Pose card (home/site/logpose.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { page, run } = require("./cards-page.cjs");

const URL = "http://dpi.lan:8590/api/status.json";
const cells = (li) => li.children.map((c) => c.textContent);

test("the value of the collection and of each place", async () => {
  const places = [{ place: "pochettes", cards: 12, value: 210.5 }, { place: "classeur", cards: 232, value: 58.81 },
    { place: "deck:Rouge", cards: 50, value: 0 }];
  const { card, text, part } = page({ id: "logpose", answers: { [URL]: { cards: 294, value: 269.31, week: 3.25, places } } });
  await run("logpose.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "269,31 €");
  assert.equal(text("cards"), "294");
  assert.equal(text("value"), "269,31 €");
  assert.equal(text("week"), "+3,3 %");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["Top loaders", "12 cards", "", "210,50 €"]);
  assert.deepEqual(cells(rows[1]), ["Binder", "232 cards", "", "58,81 €"]);
  assert.deepEqual(cells(rows[2]), ["Deck Rouge", "50 cards", "", "0,00 €"]);
});

test("a week falling, a week not yet known, an unknown place", async () => {
  for (const [week, shown] of [[-1.04, "-1,0 %"], [null, "–"]]) {
    const { text, part } = page({ id: "logpose", answers: { [URL]: { cards: 1, value: 1, week, places: [{ place: "bocal", cards: 1, value: 1 }] } } });
    await run("logpose.js");
    assert.equal(text("week"), shown);
    assert.deepEqual(cells(part("list").children[0]), ["bocal", "1 card", "", "1,00 €"]);
  }
});

test("missing parts are skipped", async () => {
  const { card } = page({ id: "logpose", missing: ["state", "cards", "value", "week"], answers: { [URL]: { cards: 0, value: 0, week: null, places: [] } } });
  await run("logpose.js");
  assert.equal(card.hidden, false);
});

for (const [why, answer] of [["the service is off", 404], ["the page cannot reach it", new Error("offline")]]) {
  test(`hidden when ${why}`, async () => {
    const { card } = page({ id: "logpose", answers: { [URL]: answer } });
    await run("logpose.js");
    assert.equal(card.hidden, true);
  });
}

test("does nothing on a page without the card", async () => {
  page({});
  await run("logpose.js");
});
