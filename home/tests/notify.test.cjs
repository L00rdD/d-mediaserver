// Tests of the notification bells (home/site/notify.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { page, run } = require("./cards-page.cjs");

const TOPICS = "/devices/api/topics";
const topics = (onepiece, ohara = false) => [
  { id: "onepiece", name: "Nouveaux scans de One Piece", on: onepiece },
  { id: "ohara", name: "Nouveaux tomes dans Ohara", on: ohara },
];
const bellOf = (card) => card.children.find((c) => c.className === "notify-bell");
const tap = () => {
  const event = { prevented: false, stopped: false, key: "Enter" };
  event.preventDefault = () => (event.prevented = true);
  event.stopPropagation = () => (event.stopped = true);
  return event;
};

test("a phone that gets notifications sees a bell on the One Piece card, as it follows it", async () => {
  const { card } = page({ id: "kpiece", answers: { [TOPICS]: { push: true, topics: topics(true) } } });
  await run("notify.js");
  const bell = bellOf(card);
  assert.equal(bell.textContent, "🔔");
  assert.equal(bell.title, "Ne plus recevoir : Nouveaux scans de One Piece");
  assert.equal(bell.getAttribute("aria-pressed"), "true");
  assert.equal(bell.style.position, "absolute");
});

test("a tap follows the topic, without opening the card's link", async () => {
  // the fake fetch takes any JSON for a success, a number for a failed status
  const p = page({ id: "ohara", answers: { [TOPICS]: (url, options) => (options?.method === "POST" ? {} : { push: true, topics: topics(false) }) } });
  await run("notify.js");
  const bell = bellOf(p.card);
  assert.equal(bell.textContent, "🔕");
  const event = tap();
  await bell.fire("click", event);
  assert.ok(event.prevented && event.stopped);
  const sent = p.calls.find((c) => c.options?.method === "POST");
  assert.deepEqual(JSON.parse(sent.options.body), { topic: "ohara", on: true });
  assert.equal(bell.textContent, "🔔");
  await bell.fire("keydown", tap());
  assert.equal(bell.textContent, "🔕", "Enter does it too");
});

test("a choice the service refuses changes nothing", async () => {
  const { card } = page({ id: "ohara", answers: { [TOPICS]: (url, options) => (options?.method === "POST" ? 500 : { push: true, topics: topics(false) }) } });
  await run("notify.js");
  const bell = bellOf(card);
  await bell.fire("click", tap());
  assert.equal(bell.textContent, "🔕");
  await bell.fire("keydown", { key: "a", preventDefault() {}, stopPropagation() {} });
  assert.equal(bell.textContent, "🔕");
});

test("no bell on a device without notifications, nor without the service", async () => {
  for (const answer of [{ push: false, topics: topics(false) }, 404, new Error("down")]) {
    const { card } = page({ id: "kpiece", answers: { [TOPICS]: answer } });
    await run("notify.js");
    assert.equal(bellOf(card), undefined);
  }
});

test("a topic without its card on the page is skipped", async () => {
  const { card } = page({ id: "other", answers: { [TOPICS]: { push: true } } });
  await run("notify.js");
  assert.equal(bellOf(card), undefined);
  page({ id: "other", answers: { [TOPICS]: { push: true, topics: topics(true) } } });
  await run("notify.js");
});

test("the bells keep to contracts/mobile.json", () => {
  const routes = Object.keys(require("../../contracts/mobile.json").devices.routes);
  assert.ok(routes.includes(`GET ${TOPICS}`) && routes.includes(`POST ${TOPICS}`));
  const answer = require("../../contracts/mobile.json").devices.routes[`GET ${TOPICS}`].answer;
  assert.deepEqual(Object.keys(answer.topics[0]).sort(), ["id", "name", "on"]);
  assert.ok("push" in answer);
});
