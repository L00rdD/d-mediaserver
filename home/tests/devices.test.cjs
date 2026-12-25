// Tests of the Devices card (home/site/devices.js) on a fake page
const test = require("node:test");
const assert = require("node:assert");
const { element, page, run, settle } = require("./cards-page.cjs");

const STATUS = "/devices/api/status.json";
const now = () => Date.now() / 1000;
const pi = { node: "1eb1b19046", name: "dpi", authorized: true, ip: "172.28.165.96", app: "", lastSeen: now() - 30, self: false, server: true };
const phone = { node: "2e11346321", name: "iPhone", authorized: true, ip: "172.28.150.190", app: "d-mediaserver-mobile/0.1.0", lastSeen: now() - 600, self: true, server: false };
const waiting = { node: "4c5cd4244b", name: "", authorized: false, ip: "", app: "", lastSeen: 0, self: false, server: false };
// a row: the name, then its tags; the address; last seen; the actions, when there are any
const cells = (li) => [li.children[0].children[0].textContent, li.children[1].textContent, li.children[2].textContent];
const tags = (li) => li.children[0].children.slice(1).map((t) => t.textContent);
const buttons = (li) => (li.children[3] ? li.children[3].children : []);
const click = (b) => b.fire("click", { preventDefault() {} });
const named = (li, text) => buttons(li).find((b) => b.textContent === text);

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
  assert.deepEqual(cells(rows[0]), ["4c5cd4244b", "asks to join", "never seen"]);
  assert.deepEqual(tags(rows[0]), ["waiting"]);
  assert.ok(rows[0].classList.contains("waiting"));
  assert.deepEqual(cells(rows[1]), ["dpi", "172.28.165.96 · 1eb1b19046", "just now"]);
  assert.deepEqual(tags(rows[1]), ["server"]);
  assert.deepEqual(cells(rows[2]), ["iPhone", "172.28.150.190 · 2e11346321", "10 min ago"]);
  assert.deepEqual(tags(rows[2]), ["this device", "app"]);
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
  assert.deepEqual(tags(rows[1]), ["admin", "this device", "app"]);
  assert.deepEqual(buttons(rows[1]).map((b) => b.textContent), ["Rename", "Remove"], "no dropping itself");
  assert.deepEqual(tags(rows[2]), ["admin", "app"]);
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

test("a waiting device with a name shows its node as its address", async () => {
  const { part } = page({ id: "devices", answers: { [STATUS]: { devices: [{ ...waiting, name: "Pixel" }] } } });
  await run("devices.js");
  assert.deepEqual(cells(part("list").children[0]), ["Pixel", "4c5cd4244b", "never seen"]);
});

test("a device let in shows its node beside its address, unless the node is its name", async () => {
  const unnamed = { ...phone, name: "", self: false };
  const { part } = page({ id: "devices", answers: { [STATUS]: { devices: [phone, unnamed, { ...phone, ip: "" }] } } });
  await run("devices.js");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["iPhone", "172.28.150.190 · 2e11346321", "10 min ago"]);
  assert.deepEqual(cells(rows[1]), ["2e11346321", "172.28.150.190", "10 min ago"]);
  assert.deepEqual(cells(rows[2]), ["iPhone", "2e11346321", "10 min ago"]);
});

test("renaming opens a field in the card; an empty name changes nothing, Cancel closes it", async () => {
  const { calls, part } = page({ id: "devices", answers: { [STATUS]: { devices: [phone] }, "/devices/api/rename": {} } });
  await run("devices.js");
  const list = part("list");
  await click(named(list.children[0], "Rename"));
  let [form] = buttons(list.children[0]);
  const [input, save, cancel] = form.children;
  assert.equal(form.tagName, "FORM");
  assert.equal(input.value, "iPhone");
  assert.equal(save.type, "submit");
  await click(cancel);
  assert.deepEqual(buttons(list.children[0]).map((b) => b.textContent), ["Rename", "Make admin", "Remove"]);
  await click(named(list.children[0], "Rename"));
  [form] = buttons(list.children[0]);
  form.children[0].value = "  ";
  await form.fire("submit", { preventDefault() {} });
  await click(named(list.children[0], "Rename"));
  [form] = buttons(list.children[0]);
  form.children[0].value = " Pixel ";
  await form.fire("submit", { preventDefault() {} });
  await settle();
  const posts = calls.filter((c) => c.url === "/devices/api/rename");
  assert.equal(posts.length, 1);
  assert.deepEqual(JSON.parse(posts[0].options.body), { node: "2e11346321", name: "Pixel" });
  assert.equal(named(list.children[0], "Rename").textContent, "Rename", "the field is closed");
});

test("removing asks in the card first", async () => {
  const { calls, part } = page({ id: "devices", answers: { [STATUS]: { devices: [phone] }, "/devices/api/forget": {} } });
  await run("devices.js");
  const list = part("list");
  await click(named(list.children[0], "Remove"));
  assert.deepEqual(buttons(list.children[0]).map((b) => b.textContent), ["Remove for good?", "Remove", "Cancel"]);
  await click(named(list.children[0], "Cancel"));
  assert.equal(calls.filter((c) => c.url === "/devices/api/forget").length, 0);
  await click(named(list.children[0], "Remove"));
  const remove = named(list.children[0], "Remove");
  assert.equal(remove.className, "dv-danger");
  await click(remove);
  await settle();
  const posts = calls.filter((c) => c.url === "/devices/api/forget");
  assert.deepEqual(posts.map((c) => JSON.parse(c.options.body)), [{ node: "2e11346321" }]);
});

test("the 20 s look leaves a device being renamed alone", async () => {
  const { calls, part, timers } = page({ id: "devices", answers: { [STATUS]: { devices: [phone] } } });
  await run("devices.js");
  await click(named(part("list").children[0], "Rename"));
  const looks = calls.length;
  await timers[0].fn();
  assert.equal(calls.length, looks);
  assert.equal(buttons(part("list").children[0])[0].tagName, "FORM");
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
  // every route but /me and /push, which the app calls, and /topics, the bells' (notify.js)
  const others = ["/me", "/push", "/topics"];
  for (const route of Object.keys(contract.devices.routes).filter((r) => !others.some((o) => r.endsWith(o)))) {
    const name = route.split("/devices/api/")[1];
    assert.ok(source.includes(`"${name}"`), route);
  }
});

test("on a device that is no admin, the card is only a list", async () => {
  const { part } = page({ id: "devices", answers: { [STATUS]: { admin: false, devices: [waiting, phone] } } });
  await run("devices.js");
  const rows = part("list").children;
  assert.deepEqual(cells(rows[0]), ["4c5cd4244b", "asks to join", "never seen"]);
  assert.deepEqual(buttons(rows[0]), []);
  assert.deepEqual(buttons(rows[1]), []);
});

test("on an admin device, the buttons are there", async () => {
  const { part } = page({ id: "devices", answers: { [STATUS]: { admin: true, devices: [waiting] } } });
  await run("devices.js");
  assert.deepEqual(buttons(part("list").children[0]).map((b) => b.textContent), ["Let in"]);
});

// the page's apps: an element per data-app, as document.querySelectorAll("[data-app]") finds them
function appsOnPage(...names) {
  const all = names.map((name) => Object.assign(element("a"), { dataset: { app: name } }));
  return { all, html: { querySelectorAll: (sel) => (sel === "[data-app]" ? all : []) } };
}
const off = (all) => all.filter((e) => e.classList.contains("role-off")).map((e) => e.dataset.app);

test("closed, the card says how many, online, waiting, and who this device is", async () => {
  const { card, text, part } = page({ id: "devices", answers: { [STATUS]: { role: "admin", devices: [waiting, pi, phone] } } });
  await run("devices.js");
  assert.deepEqual([text("count"), text("online"), text("waiting")], ["2", "1", "1"], "the phone was seen 10 min ago");
  assert.equal(text("me"), "iPhone · admin");
  assert.equal(part("details").hidden, true);
  assert.ok(!card.classList.contains("open"));
});

test("the waiting box hides when nobody waits; a member, or a browser that is no member, is told so", async () => {
  const box = element("div");
  box.hidden = false;
  let p = page({ id: "devices", answers: { [STATUS]: { admin: false, role: "member", devices: [pi, phone] } } });
  p.part("waiting").parentElement = box;
  await run("devices.js");
  assert.equal(box.hidden, true);
  assert.equal(p.text("me"), "iPhone · member");
  p = page({ id: "devices", answers: { [STATUS]: { admin: false, devices: [pi] } } });
  await run("devices.js");
  assert.equal(p.text("me"), "This browser · member", "an older service: the role from admin");
  p = page({ id: "devices", answers: { [STATUS]: { devices: [{ ...pi, self: true, name: "" }] } } });
  await run("devices.js");
  assert.equal(p.text("me"), "1eb1b19046 · admin");
});

test("a click on the face opens the list, another or Enter closes it", async () => {
  const { card, part, text } = page({ id: "devices", answers: { [STATUS]: { devices: [pi] } } });
  await run("devices.js");
  const face = part("open");
  await face.fire("click", { preventDefault() {} });
  assert.equal(part("details").hidden, false);
  assert.ok(card.classList.contains("open"));
  assert.equal(face.getAttribute("aria-expanded"), "true");
  assert.equal(text("more"), "Close ↑");
  await face.fire("keydown", { key: "a", preventDefault() {} });
  assert.equal(part("details").hidden, false, "another key does nothing");
  await face.fire("keydown", { key: "Enter", preventDefault() {} });
  assert.equal(part("details").hidden, true);
  assert.equal(text("more"), "Details →");
});

test("an admin sees every app and ticks the ones members see", async () => {
  const { all, html } = appsOnPage("jellyfin", "radarr", "radarr", "kpiece", "mystery");
  const answer = { role: "admin", admin: true, hidden: [], views: { member: ["radarr"] }, devices: [phone] };
  const { calls, part } = page({ id: "devices", html, answers: { [STATUS]: answer, "/devices/api/views": {} } });
  await run("devices.js");
  assert.deepEqual(off(all), [], "an admin hides nothing");
  assert.equal(part("views").hidden, false);
  const labels = part("apps").children.map((li) => li.children[0]);
  assert.deepEqual(labels.map((l) => l.children[1]), ["Jellyfin", "Radarr", "One Piece", "mystery"], "once each, named");
  assert.deepEqual(labels.map((l) => l.children[0].checked), [true, false, true, true]);
  const box = labels[0].children[0];
  box.checked = false;
  await box.fire("change");
  await settle();
  const post = calls.find((c) => c.url === "/devices/api/views");
  assert.deepEqual(JSON.parse(post.options.body), { app: "jellyfin", role: "member", shown: false });
});

test("a member hides the apps the service says, and no choices", async () => {
  const { all, html } = appsOnPage("jellyfin", "radarr", "printer");
  const { part } = page({ id: "devices", html, answers: { [STATUS]: { role: "member", admin: false, hidden: ["radarr", "printer"], devices: [phone] } } });
  await run("devices.js");
  assert.deepEqual(off(all), ["radarr", "printer"]);
  assert.equal(part("views").hidden, true);
  assert.deepEqual(part("apps").children, []);
});

test("the apps hidden are remembered for the next opening, before the service answers", async () => {
  const { all, html } = appsOnPage("jellyfin", "radarr");
  const saved = {};
  const storage = { getItem: (k) => saved[k] ?? null, setItem: (k, v) => (saved[k] = v) };
  page({ id: "devices", html, answers: { [STATUS]: { role: "member", hidden: ["radarr"], devices: [phone] } } });
  window.localStorage = storage;
  await run("devices.js");
  assert.equal(saved["dv-hidden"], '["radarr"]');
  for (const e of all) e.classList.toggle("role-off", false);
  page({ id: "devices", html, answers: { [STATUS]: 502 } });
  window.localStorage = storage;
  await run("devices.js");
  assert.deepEqual(off(all), ["radarr"], "the service is down: the last answer holds");
  saved["dv-hidden"] = "{broken";
  page({ id: "devices", html, answers: { [STATUS]: 502 } });
  window.localStorage = storage;
  await run("devices.js");
  assert.deepEqual(off(all), ["radarr"], "a broken memory changes nothing");
});

test("an older service hides nothing; no apps list on the page is skipped", async () => {
  const { all, html } = appsOnPage("radarr");
  all[0].classList.add("role-off");
  const p = page({ id: "devices", html, missing: ["views", "apps"], answers: { [STATUS]: { devices: [phone] } } });
  await run("devices.js");
  assert.deepEqual(off(all), []);
  assert.equal(p.card.hidden, false);
});

test("an admin hides apps from one member in its row; those hidden from all stay locked", async () => {
  const { html } = appsOnPage("jellyfin", "radarr", "kirby");
  const mac = { ...phone, node: "a5d5c7f244", name: "Mac", self: false, admin: true };
  const kid = { ...phone, node: "7f7f7f7f7f", name: "Tablet", self: false, app: "" };
  const answer = { role: "admin", admin: true, hidden: [], views: { member: ["radarr"], devices: { "7f7f7f7f7f": ["kirby"] } }, devices: [pi, mac, kid] };
  const { calls, part, timers } = page({ id: "devices", html, answers: { [STATUS]: answer, "/devices/api/views": {} } });
  await run("devices.js");
  const row = () => part("list").children[2];
  assert.deepEqual(tags(row()), ["1 app hidden"]);
  assert.ok(!named(part("list").children[0], "Apps"), "not the server");
  assert.ok(!named(part("list").children[1], "Apps"), "not an admin: it sees everything");
  await click(named(row(), "Apps"));
  const [list, done] = buttons(row());
  const boxes = list.children.map((li) => li.children[0].children[0]);
  assert.deepEqual(list.children.map((li) => li.children[0].children[1]), ["Jellyfin", "Radarr", "Kirby"]);
  assert.deepEqual(boxes.map((b) => [b.checked, b.disabled]), [[true, false], [false, true], [false, false]]);
  boxes[2].checked = true;
  await boxes[2].fire("change");
  await settle();
  const post = calls.find((c) => c.url === "/devices/api/views");
  assert.deepEqual(JSON.parse(post.options.body), { app: "kirby", node: "7f7f7f7f7f", shown: true });
  assert.equal(buttons(row())[0].className, "dv-apps", "still open after a change");
  const looks = calls.length;
  await timers[0].fn();
  assert.equal(calls.length, looks, "the 20 s look leaves it open");
  await click(done);
  assert.deepEqual(buttons(row()).map((b) => b.textContent), ["Rename", "Apps", "Make admin", "Remove"]);
});

test("several apps hidden from a member are counted, and a member's card has no Apps button", async () => {
  const kid = { ...phone, self: false, app: "" };
  let p = page({ id: "devices", answers: { [STATUS]: { role: "admin", admin: true, views: { member: [], devices: { [kid.node]: ["a", "b"] } }, devices: [kid] } } });
  await run("devices.js");
  assert.deepEqual(tags(p.part("list").children[0]), ["2 apps hidden"]);
  p = page({ id: "devices", answers: { [STATUS]: { role: "admin", admin: true, views: { member: [] }, devices: [kid] } } });
  await run("devices.js");
  assert.deepEqual(tags(p.part("list").children[0]), [], "an older service: no single devices");
  assert.ok(named(p.part("list").children[0], "Apps"));
  p = page({ id: "devices", answers: { [STATUS]: { role: "member", admin: true, devices: [kid] } } });
  await run("devices.js");
  assert.ok(!named(p.part("list").children[0], "Apps"), "no views: no apps to choose");
});
