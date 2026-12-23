// Tests of the Devices card (home/site/devices.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { page, run, settle } = require("./cards-page.cjs");

const STATUS = "/devices/api/status.json";
const now = () => Date.now() / 1000;
const pi = { node: "1eb1b19046", name: "dpi", authorized: true, ip: "172.28.165.96", app: "", lastSeen: now() - 30, self: false, server: true };
const phone = { node: "2e11346321", name: "iPhone", authorized: true, ip: "172.28.150.190", app: "d-mediaserver-mobile/0.1.0", lastSeen: now() - 600, self: true, server: false };
const waiting = { node: "4c5cd4244b", name: "", authorized: false, ip: "", app: "", lastSeen: 0, self: false, server: false };
const cells = (li) => li.children.slice(0, 3).map((c) => c.textContent);
const buttons = (li) => li.children[3].children;

function userAgent(ua) {
  Object.defineProperty(globalThis, "navigator", { value: { userAgent: ua }, configurable: true, writable: true });
}

test.beforeEach(() => userAgent("Mozilla/5.0 Safari"));

test("the devices, the ones waiting first, as the service lists them", async () => {
  const { card, text, part } = page({ id: "devices", answers: { [STATUS]: { network: "233ccaac27a3aff2", devices: [waiting, pi, phone] } } });
  await run("devices.js");
  assert.equal(card.hidden, false);
  assert.equal(text("state"), "1 waiting");
  assert.ok(card.classList.contains("waiting"));
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["4c5cd4244b", "4c5cd4244b · waiting", "never seen"]);
  assert.ok(rows[0].classList.contains("waiting"));
  assert.deepEqual(cells(rows[1]), ["dpi · server", "172.28.165.96", "just now"]);
  assert.deepEqual(cells(rows[2]), ["iPhone · this device", "172.28.150.190", "app · 10 min ago"]);
  assert.deepEqual(buttons(rows[0]).map((b) => b.textContent), ["Let in"]);
  assert.deepEqual(buttons(rows[1]).map((b) => b.textContent), ["Rename"], "the server cannot be removed");
  assert.deepEqual(buttons(rows[2]).map((b) => b.textContent), ["Rename", "Make admin", "Remove"]);
});

test("admins are marked, made and dropped, but not the device asking", async () => {
  const mac = { ...phone, node: "a5d5c7f244", name: "Mac", self: false, admin: true };
  const me = { ...phone, admin: true };
  const { calls, part } = page({ id: "devices", answers: { [STATUS]: { admin: true, devices: [pi, me, mac, { ...phone, self: false }] }, "/devices/api/admin": {} } });
  await run("devices.js");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[1])[0], "iPhone · admin · this device");
  assert.deepEqual(buttons(rows[1]).map((b) => b.textContent), ["Rename", "Remove"], "no dropping itself");
  assert.deepEqual(cells(rows[2])[0], "Mac · admin");
  assert.deepEqual(buttons(rows[2]).map((b) => b.textContent), ["Rename", "Drop admin", "Remove"]);
  assert.deepEqual(buttons(rows[3]).map((b) => b.textContent), ["Rename", "Make admin", "Remove"]);
  await buttons(rows[2])[1].fire("click", { preventDefault() {} });
  await settle();
  const post = calls.find((c) => c.url === "/devices/api/admin");
  assert.deepEqual(JSON.parse(post.options.body), { node: "a5d5c7f244", admin: false });
});

test("the count when nobody waits", async () => {
  let p = page({ id: "devices", answers: { [STATUS]: { devices: [pi, phone] } } });
  await run("devices.js");
  assert.equal(p.text("state"), "2 devices");
  p = page({ id: "devices", answers: { [STATUS]: { devices: [pi] } } });
  await run("devices.js");
  assert.equal(p.text("state"), "1 device");
});

test("long ago is told in hours and days", async () => {
  const old = (s) => ({ ...phone, app: "", self: false, lastSeen: now() - s });
  const { part } = page({ id: "devices", answers: { [STATUS]: { devices: [old(3 * 3600), old(3 * 86400)] } } });
  await run("devices.js");
  assert.deepEqual(part("list").children.map((li) => li.children[2].textContent), ["3 h ago", "3 days ago"]);
});

test("letting a device in posts its node and reads the list again", async () => {
  const lists = [{ devices: [waiting] }, { devices: [{ ...waiting, authorized: true, ip: "172.28.1.2" }] }];
  const { calls, part, text } = page({
    id: "devices",
    answers: {
      [STATUS]: () => lists.shift() ?? { devices: [] },
      "/devices/api/authorize": {},
    },
  });
  await run("devices.js");
  await buttons(part("list").children[0])[0].fire("click", { preventDefault() {} });
  await settle();
  const post = calls.find((c) => c.url === "/devices/api/authorize");
  assert.equal(post.options.method, "POST");
  assert.deepEqual(JSON.parse(post.options.body), { node: "4c5cd4244b" });
  assert.equal(text("state"), "1 device");
});

test("renaming asks the name; an empty one changes nothing", async () => {
  const { calls, part } = page({ id: "devices", answers: { [STATUS]: { devices: [phone] }, "/devices/api/rename": {} } });
  await run("devices.js");
  const rename = buttons(part("list").children[0])[0];
  window.prompt = () => "  ";
  await rename.fire("click", { preventDefault() {} });
  window.prompt = (question, value) => (assert.equal(value, "iPhone"), " Pixel ");
  await rename.fire("click", { preventDefault() {} });
  await settle();
  const posts = calls.filter((c) => c.url === "/devices/api/rename");
  assert.equal(posts.length, 1);
  assert.deepEqual(JSON.parse(posts[0].options.body), { node: "2e11346321", name: "Pixel" });
});

test("removing asks first", async () => {
  const { calls, part } = page({ id: "devices", answers: { [STATUS]: { devices: [phone] }, "/devices/api/forget": {} } });
  await run("devices.js");
  const remove = buttons(part("list").children[0]).find((b) => b.textContent === "Remove");
  window.confirm = () => false;
  await remove.fire("click", { preventDefault() {} });
  window.confirm = () => true;
  await remove.fire("click", { preventDefault() {} });
  await settle();
  assert.equal(calls.filter((c) => c.url === "/devices/api/forget").length, 1);
});

test("a refused action leaves the card as it was", async () => {
  const { part, text } = page({ id: "devices", answers: { [STATUS]: { devices: [waiting] }, "/devices/api/authorize": 502 } });
  await run("devices.js");
  await buttons(part("list").children[0])[0].fire("click", { preventDefault() {} });
  await settle();
  assert.equal(text("state"), "1 waiting");
});

test("in the app, a button opens the app's settings through its bridge", async () => {
  userAgent("Mozilla/5.0 Mobile Safari d-mediaserver-mobile/0.1.0");
  const { part } = page({ id: "devices", answers: { [STATUS]: { devices: [phone] } } });
  const sent = [];
  window.mediaserverApp = { postMessage: (text) => sent.push(JSON.parse(text)) };
  await run("devices.js");
  const settings = part("app");
  assert.equal(settings.hidden, false);
  await settings.fire("click", { preventDefault() {} });
  assert.deepEqual(sent, [{ type: "settings" }]);
});

test("outside the app, or without its bridge, no settings button", async () => {
  let p = page({ id: "devices", answers: { [STATUS]: { devices: [phone] } } });
  await run("devices.js");
  assert.equal(p.part("app").hidden, true);
  userAgent("d-mediaserver-mobile/0.1.0");
  p = page({ id: "devices", answers: { [STATUS]: { devices: [phone] } } });
  await run("devices.js");
  assert.equal(p.part("app").hidden, true);
});

test("looks again every 20 s, and keeps the card when a look fails", async () => {
  let answer = { devices: [pi] };
  const { timers, text } = page({ id: "devices", answers: { [STATUS]: () => answer } });
  await run("devices.js");
  assert.equal(timers[0].ms, 20000);
  answer = { devices: [pi, waiting] };
  await timers[0].fn();
  assert.equal(text("state"), "1 waiting");
  answer = 502;
  await timers[0].fn();
  assert.equal(text("state"), "1 waiting");
});

test("no service, no card", async () => {
  const { card } = page({ id: "devices", answers: { [STATUS]: 502 } });
  await run("devices.js");
  assert.equal(card.hidden, true);
});

test("missing parts are skipped", async () => {
  const { card } = page({ id: "devices", missing: ["state", "app"], answers: { [STATUS]: { devices: [phone] } } });
  await run("devices.js");
  assert.equal(card.hidden, false);
});

test("the card keeps to contracts/mobile.json", () => {
  const contract = require("../../contracts/mobile.json");
  const source = require("node:fs").readFileSync(require("node:path").join(__dirname, "../site/devices.js"), "utf8");
  assert.ok(source.includes(`"${contract.userAgent.prefix}"`), "the app's user agent prefix");
  assert.ok(source.includes(`window.${contract.bridge.object}.${contract.bridge.method}`), "the bridge");
  for (const type of Object.keys(contract.bridge.messages)) assert.ok(source.includes(`type: "${type}"`), type);
  // every route but /me, which the app calls
  for (const route of Object.keys(contract.devices.routes).filter((r) => !r.endsWith("/me"))) {
    const name = route.split("/devices/api/")[1];
    assert.ok(source.includes(`"${name}"`), route);
  }
});

test("on a device that is no admin, the card is only a list", async () => {
  const { part } = page({ id: "devices", answers: { [STATUS]: { admin: false, devices: [waiting, phone] } } });
  await run("devices.js");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["4c5cd4244b", "4c5cd4244b · waiting", "never seen"]);
  assert.deepEqual(buttons(rows[0]), []);
  assert.deepEqual(buttons(rows[1]), []);
});

test("on an admin device, the buttons are there", async () => {
  const { part } = page({ id: "devices", answers: { [STATUS]: { admin: true, devices: [waiting] } } });
  await run("devices.js");
  assert.deepEqual(buttons(part("list").children[0]).map((b) => b.textContent), ["Let in"]);
});
