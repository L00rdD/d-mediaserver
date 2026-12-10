// Tests of the Dressrosa card (home/site/dressrosa.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { page, run } = require("./cards-page.cjs");

const URL = "http://dpi.lan:8686/api/status.json";
const cells = (li) => li.children.map((c) => c.textContent);

test("each wardrobe and its garments", async () => {
  const shops = [{ name: "Fanny", slug: "fanny", garments: 129 }, { name: "Maison Viola", slug: "maison-viola", garments: 1 }];
  const { card, text, part } = page({ id: "dressrosa", answers: { [URL]: { garments: 130, shops } } });
  await run("dressrosa.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "130 garments");
  assert.equal(text("shops"), "2");
  assert.equal(text("garments"), "130");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["Fanny", "wardrobe", "", "129 garments"]);
  assert.deepEqual(cells(rows[1]), ["Maison Viola", "wardrobe", "", "1 garment"]);
  assert.equal(rows.length, 2);
});

test("no wardrobe yet says how to start", async () => {
  const { card, text, part } = page({ id: "dressrosa", answers: { [URL]: { garments: 0, shops: [] } } });
  await run("dressrosa.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "0 garments");
  const hint = part("list").children[0].children[0];
  assert.equal(hint.textContent, "Open Dressrosa to make the first wardrobe.");
  assert.equal(hint.style.gridColumn, "1 / -1");
});

test("missing parts are skipped", async () => {
  const { card } = page({ id: "dressrosa", missing: ["state", "shops", "garments"], answers: { [URL]: { garments: 0, shops: [] } } });
  await run("dressrosa.js");
  assert.equal(card.hidden, false);
});

for (const [why, answer] of [["the service is off", 404], ["the page cannot reach it", new Error("offline")]]) {
  test(`hidden when ${why}`, async () => {
    const { card } = page({ id: "dressrosa", answers: { [URL]: answer } });
    await run("dressrosa.js");
    assert.equal(card.hidden, true);
  });
}

test("does nothing on a page without the card", async () => {
  page({});
  await run("dressrosa.js");
});
