"use strict";

const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];

/* ---------- sealed messages (see seal.py) ---------- */
const toText = (bytes) => btoa(String.fromCharCode(...bytes));
const toBytes = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
const encoder = new TextEncoder(), decoder = new TextDecoder();
let line = null;          // { session, shared, count } once the code has been right

function seal(shared, value) {
  const nonce = nacl.randomBytes(24), box = nacl.box.after(encoder.encode(JSON.stringify(value)), nonce, shared);
  const out = new Uint8Array(24 + box.length);
  out.set(nonce);
  out.set(box, 24);
  return toText(out);
}

function unseal(shared, text) {
  const bytes = toBytes(text), clear = nacl.box.open.after(bytes.subarray(24), bytes.subarray(0, 24), shared);
  if (!clear) throw new Error("not from the Raspberry Pi");
  return JSON.parse(decoder.decode(clear));
}

const remember = () => (line ? sessionStorage.setItem("line", JSON.stringify({ ...line, shared: toText(line.shared) })) : sessionStorage.removeItem("line"));
try {
  const kept = JSON.parse(sessionStorage.getItem("line"));
  if (kept) line = { ...kept, shared: toBytes(kept.shared) };
} catch { /* it starts anew */ }

const send = (path, data) => fetch(path, { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

/* ---------- talking to the Raspberry Pi ---------- */
class No extends Error {}         // the text is for the person at this page
class Outside extends Error {}    // the code is needed again

let queue = Promise.resolve();    // one question after the other, because they are counted
function ask(what, data = {}) {
  const answer = queue.then(() => askNow(what, data));
  queue = answer.catch(() => {});
  return answer;
}

async function askNow(what, data) {
  if (!line) throw new Outside();
  const count = line.count = line.count + 1;
  remember();
  let answer;
  try {
    answer = await send("/api/do", { session: line.session, sealed: seal(line.shared, { count, do: what, with: data }) });
  } catch {
    throw new No("The Raspberry Pi does not answer. Is this device in the same network?");
  }
  if (!answer.ok) {
    await stillHere();
    line = null;
    remember();
    throw new Outside();
  }
  const reply = unseal(line.shared, (await answer.json()).sealed);
  if (reply.to !== count) throw new No("That did not work. Please try again.");
  if (reply.value.error) throw new No(reply.value.error);
  return reply.value.value;
}

/** Once the home screen has come back, it has a page of its own at this address. */
async function stillHere() {
  const answer = await fetch("/api/hello", { cache: "no-store" });
  if (answer.status === 404) {
    location.replace("/");
    await new Promise(() => {});
  }
  const hello = await answer.json();
  $("picture").hidden = !hello.picture;
  $("picture").href = `//${location.hostname}${hello.picture || "/"}`;
  return hello;
}

let hiding = 0;
function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("on");
  clearTimeout(hiding);
  hiding = setTimeout(() => $("toast").classList.remove("on"), 4500);
}

/** Do something that a person has asked for, and say so if it does not work. */
async function attempt(work, place = null) {
  const error = place?.querySelector(".error"), buttons = place ? all("button", place).filter((b) => !b.disabled) : [];
  if (error) error.textContent = "";
  buttons.forEach((b) => { b.disabled = true; });
  try {
    await work();
    return true;
  } catch (reason) {
    if (reason instanceof Outside) await enter();
    else if (error) error.textContent = reason instanceof No ? reason.message : "That did not work. Please try again.";
    else toast(reason instanceof No ? reason.message : "That did not work. Please try again.");
    return false;
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
  }
}

/* ---------- the pages ---------- */
let state = null;
let joining = false;      // whether somebody is choosing a console although there are cameras already

function open(name) {
  for (const page of ["enter", "join", "wall"]) $(page).hidden = page !== name;
}

async function enter(code = "") {
  line = null;
  remember();
  let hello;
  try { hello = await stillHere(); } catch { $("state").textContent = "No connection"; setTimeout(() => enter(code), 3000); return; }
  $("state").textContent = "";
  $("show-code").hidden = hello.shown;
  $("code-help").textContent = hello.shown ? "The TV shows six letters and digits. They prove that you are in front of it." : "Let the TV show a code first. It proves that you are in front of it.";
  open("enter");
  if (code) { $("code").value = code; await knock(); } else if (matchMedia("(hover: hover)").matches) $("code").focus();
}

async function knock() {
  await attempt(async () => {
    const code = $("code").value.replace(/\s/g, "").toUpperCase();
    if (code.length !== 6) throw new No("The code has six letters and digits.");
    const hello = await stillHere(), own = nacl.box.keyPair(), shared = nacl.box.before(toBytes(hello.key), own.secretKey);
    const answer = await send("/api/enter", { key: toText(own.publicKey), sealed: seal(shared, { code }) }).catch(() => { throw new No("The Raspberry Pi does not answer."); });
    if (!answer.ok) throw new No("This is not the code on the TV. Please look again.");
    const reply = await answer.json();
    if (!unseal(shared, reply.sealed).ok) throw new No("That did not work. Please try again.");
    line = { session: reply.session, shared, count: 0 };
    remember();
    $("code").value = "";
    ask("clock", { now: Date.now() - new Date().getTimezoneOffset() * 60000 }).catch(() => {});
    await refresh();
  }, $("code-form"));
}

async function refresh() {
  state = await ask("state");
  if (joining || (!state.console && !state.cameras.length)) {
    if ($("join").hidden) join();
    return;
  }
  open("wall");
  showWall();
}

/* ---------- step by step to a console ---------- */
function join() {
  open("join");
  $("state").textContent = "";
  $("step-console").hidden = false;
  $("key-form").hidden = true;
  $("back").hidden = !joining;
  $("link-instead").hidden = joining;
  search();
}

async function search() {
  $("searching").textContent = "Looking for it in your network…";
  $("search").hidden = true;
  $("found").replaceChildren();
  await attempt(async () => {
    const found = await ask("find");
    $("found").replaceChildren(...found.map((console) => {
      const button = document.createElement("button"), host = document.createElement("span");
      button.type = "button";
      button.textContent = console.name;
      host.textContent = console.host;
      button.append(host);
      button.onclick = () => meet(console.host);
      return button;
    }));
    $("searching").textContent = found.length ? "" : "No console has answered. If you know its address, type it below.";
  }, null) || ($("searching").textContent = "");
  $("search").hidden = false;
}

const meet = (host) => attempt(async () => {
  const met = await ask("meet", { host });
  $("key-host").textContent = met.host;
  $("key-link").textContent = $("key-link").href = `https://${met.host}`;
  $("pin").textContent = met.pin;
  $("step-console").hidden = true;
  $("key-form").hidden = false;
  $("key").value = "";
}, $("step-console"));

$("search").onclick = search;
$("host-form").onsubmit = (e) => { e.preventDefault(); meet($("host").value); };
$("other-console").onclick = () => join();
$("key-form").onsubmit = async (e) => {
  e.preventDefault();
  const done = await attempt(async () => {
    await ask("join", { key: $("key").value });
    $("key").value = "";
  }, $("key-form"));
  if (!done) return;
  joining = false;
  toast("Connected. The cameras appear on the TV.");
  await attempt(refresh);
};
$("back").onclick = () => { joining = false; attempt(refresh); };
$("link-instead").onclick = () => { open("wall"); showWall(); $("advanced").open = true; $("link-name").focus(); };

/* ---------- the wall ---------- */
const WORDS = {
  live: "Live", offline: "This camera is offline", away: "No picture. The wall keeps trying", refused: "The console does not show this video",
  large: "This video is too large for this Raspberry Pi", changed: "Its certificate has changed", waiting: "Connecting…",
};
let drawn = "";

function showWall() {
  const console = state.console, live = state.cameras.filter((camera) => camera.state === "live").length, on = state.cameras.filter((camera) => camera.on).length;
  $("state").textContent = on ? `${live} of ${on} live` : "";
  $("trouble").hidden = !state.trouble;
  $("trouble-text").textContent = state.sentence;
  $("trouble-help").textContent = state.trouble === "changed" ? "That is normal after a reset, a big update or a new console. If nothing like that has happened, somebody else may be answering in its place. The fingerprint of the new certificate:" :
    state.trouble === "away" ? "The wall tries again by itself." : "";
  $("trouble-pin").textContent = state.trouble === "changed" ? state.found : "";
  $("trust").hidden = state.trouble !== "changed";
  $("new-key").hidden = state.trouble !== "key";
  $("no-cameras").hidden = state.cameras.length > 0;
  const list = JSON.stringify(state.cameras.map((camera) => [camera.id, camera.name, camera.on]));
  if (list !== drawn) { drawn = list; $("cameras").replaceChildren(...state.cameras.map(row)); }
  state.cameras.forEach((camera, number) => {
    const facts = $("cameras").children[number].querySelector(".facts");
    facts.textContent = camera.on ? WORDS[camera.state] ?? "" : "Not on the wall";
    facts.title = camera.facts;
    facts.className = `facts ${camera.on ? { live: "live", offline: "bad", refused: "bad", large: "bad", changed: "bad" }[camera.state] ?? "" : ""}`;
  });
  for (const name of ["turn", "stay"]) {
    if (!$(name).children.length) $(name).append(...state.options[name].map((seconds) => new Option(`${seconds} seconds`, seconds)));
  }
  for (const [name, value] of Object.entries(state.look)) if (document.activeElement !== $(name)) $(name).value = String(value);
  const pages = (state.page || 16) < on;
  $("stay-row").hidden = state.look.attention === "off";
  $("turn-row").hidden = !pages;
  $("more").hidden = !state.page;
  $("fit").textContent = !pages ? "" : (state.page ? `This Raspberry Pi manages ${state.page} of these cameras at the same time` : "The TV shows up to 16 cameras at the same time") + ", so the wall has pages that turn by themselves.";
  $("console-card").hidden = !console;
  $("no-console").hidden = Boolean(console);
  if (console) {
    $("console-name").textContent = console.name || "UniFi console";
    $("console-host").textContent = console.host + (console.version ? `, UniFi Protect ${console.version}` : "");
    $("console-pin").textContent = console.pin;
  }
  $("home").hidden = !state.home;
}

function row(camera, number) {
  const item = document.createElement("div"), tick = document.createElement("input"), name = document.createElement("label"), facts = document.createElement("p"), keys = document.createElement("div");
  item.className = "camera";
  tick.type = "checkbox";
  tick.id = `camera-${number}`;
  tick.checked = camera.on;
  tick.onchange = () => { camera.on = tick.checked; choose(); };
  name.htmlFor = tick.id;
  name.textContent = camera.name;
  facts.className = "facts";
  keys.className = "keys";
  const key = (text, label, act, off = false) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.disabled = off;
    button.setAttribute("aria-label", `${label}: ${camera.name}`);
    button.title = label;
    button.onclick = act;
    button.className = text === "↑" || text === "↓" ? "move" : "";
    keys.append(button);
  };
  const move = (by) => {
    const list = state.cameras;
    [list[number], list[number + by]] = [list[number + by], list[number]];
    choose().then(() => {
      const [up, down] = $("cameras").children[number + by]?.querySelectorAll(".move") ?? [];
      (by < 0 ? [up, down] : [down, up]).find((one) => one && !one.disabled)?.focus();
    });
    showWall();
  };
  key("Show", "Show on the TV which one this is", () => attempt(async () => { await ask("point", { id: camera.id }); toast(`Look at the TV: ${camera.name}`); }));
  key("↑", "Move up", () => move(-1), number === 0);
  key("↓", "Move down", () => move(1), number === state.cameras.length - 1);
  if (camera.link) key("×", "Remove", () => { if (confirm(`Remove ${camera.name}?`)) attempt(async () => { await ask("unlink", { id: camera.id }); await refresh(); }); });
  item.append(tick, name, keys, facts);
  return item;
}

const choose = () => attempt(async () => {
  drawn = "";
  await ask("cameras", { cameras: state.cameras.map(({ id, on }) => ({ id, on })) });
  await refresh();
});

for (const name of ["layout", "names", "attention", "stay", "turn"]) {
  $(name).onchange = () => attempt(async () => {
    const text = $(name).value, value = name === "names" ? text === "true" : name === "stay" || name === "turn" ? Number(text) : text;
    await ask("look", { [name]: value });
    await refresh();
  });
}
$("more").onclick = () => attempt(async () => { await ask("more"); toast("The wall tries it. That takes a moment."); await refresh(); });
$("trust").onclick = () => attempt(async () => { await ask("trust"); toast("Good. The wall connects again."); await refresh(); }, $("trouble"));
const again = () => { joining = true; join(); };
$("new-key").onclick = $("change-key").onclick = async () => { joining = true; join(); await meet(state.console.host); };
$("add-console").onclick = again;
$("forget").onclick = () => {
  if (confirm("Forget the console? The wall deletes the key and shows its cameras no longer.")) attempt(async () => { await ask("forget"); drawn = ""; await refresh(); });
};
$("link-form").onsubmit = (e) => {
  e.preventDefault();
  attempt(async () => {
    const answer = await ask("link", { name: $("link-name").value, link: $("link").value });
    e.target.reset();
    toast(answer.open ? "Added. This video is not encrypted, so others in the network could watch it." : "Added.");
    await refresh();
  }, e.target);
};
$("home").onclick = () => {
  if (confirm("Go back to the home screen? The TV shows no cameras then.")) attempt(async () => {
    await ask("home");
    toast("The home screen opens. This page follows.");
    const follow = () => stillHere().catch(() => {}).then(() => setTimeout(follow, 1500));
    setTimeout(follow, 2500);
  });
};

/* ---------- start ---------- */
$("code-form").onsubmit = (e) => { e.preventDefault(); knock(); };
$("show-code").onclick = () => attempt(async () => {
  const answer = await send("/api/code", {});
  if (!answer.ok) throw new No("That did not work. Please try again.");
  $("show-code").hidden = true;
  $("code-help").textContent = "The TV shows the code now, at the lower right.";
  $("code").focus();
});
const code = /^#([A-Z0-9]{6})$/i.exec(location.hash)?.[1] ?? "";
if (code) history.replaceState(null, "", "/");
if (line && !code) { attempt(refresh); stillHere().catch(() => {}); } else enter(code);
setInterval(() => {
  if (!document.hidden && line && !$("wall").hidden) refresh().catch((reason) => (reason instanceof Outside ? enter() : ($("state").textContent = "No connection")));
}, 3000);
