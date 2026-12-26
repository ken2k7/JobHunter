"use strict";

// Everything on this page comes from Python as data and is shown as text, never as HTML.

const LOOK_EVERY = 1000;
const MESSAGE_TIME = 5000;
const PROBLEM_TIME = 20000;
const ENDPOINT = "_call";

const $ = (id) => document.getElementById(id);

// --- Asking Python ---

// pywebview would make functions for this with eval, which the security policy forbids. So the
// page uses the two parts underneath them.
function ask(name, value = null) {
  return new Promise((resolve, reject) => {
    const bridge = window.pywebview;
    const id = String(Math.random()).slice(2);
    bridge._returnValuesCallbacks[ENDPOINT] ??= {};
    bridge._checkValue(ENDPOINT, resolve, reject, id);
    bridge._jsApiCallback(ENDPOINT, [name, value], id);
  });
}

let busy = 0; // Actions that have no answer yet.
let turn = 0; // Goes up with every action, so an older look cannot undo what it shows.
let messageTimer = 0;

function say(text, isBad = false) {
  clearTimeout(messageTimer);
  $("message").textContent = text;
  $("message").classList.toggle("bad", isBad);
  if (text) messageTimer = setTimeout(() => say(""), isBad ? PROBLEM_TIME : MESSAGE_TIME);
}

async function act(name, value, done = "") {
  busy += 1;
  turn += 1;
  let answer = { ok: false, message: "The worker did not answer. Please try again." };
  try {
    answer = await ask(name, value);
  } catch {
    // The sentence above is shown.
  }
  busy -= 1;
  if (answer.now) show(answer.now);
  say(answer.ok ? done : answer.message, !answer.ok);
  return answer;
}

async function look() {
  const mine = turn;
  try {
    const answer = await ask("look");
    if (busy === 0 && mine === turn && answer.now) show(answer.now);
  } catch {
    // The next look comes in a second.
  }
  setTimeout(look, LOOK_EVERY);
}

// --- Small helpers ---

function make(tag, text = "", kind = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (kind) element.className = kind;
  return element;
}

function setText(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}

const WORDS = {
  starting: ["Starting", ""],
  idle: ["Ready", "good"],
  running: ["Working", ""],
  paused: ["Paused", "careful"],
  problem: ["Needs help", "bad"],
  ready: ["Ready", "good"],
  sample: ["Sample", "careful"],
  unknown: ["Not checked", "careful"],
  none: ["Not chosen", "careful"],
};

function setWord(id, state) {
  const [word, kind] = WORDS[state];
  setText(id, word);
  $(id).className = `word ${kind}`;
}

function enable(button, on) {
  button.setAttribute("aria-disabled", String(!on));
}

function onPress(button, action) {
  button.addEventListener("click", () => {
    if (button.getAttribute("aria-disabled") !== "true") action();
  });
}

function fillList(list, items, build) {
  const text = JSON.stringify(items);
  if (list.dataset.shown === text) return false;
  list.dataset.shown = text;
  list.replaceChildren(...items.map(build));
  return true;
}

function dateText(iso) {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function durationText(seconds) {
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes} min ${seconds % 60} s` : `${seconds} s`;
}

// --- Showing the state ---

let now = null;
let toCancel = "";
let lastStage = "";

function show(news) {
  now = news;
  setText("version", news.version);
  setWord("state-word", news.state);
  setText("state-text", news.text);
  $("sample").hidden = news.settings.engine.name !== "mock";
  $("settings-wait").hidden = !news.settings_wait;
  setText("pause", news.accepting ? "Pause new work" : "Continue with new work");
  enable($("cancel"), Boolean(news.running) && !news.running.cancelling);
  setText("cancel", news.running?.cancelling ? "Cancelling…" : "Cancel current batch");
  enable($("retry"), news.can_retry);
  const last = news.last_success;
  setText("last", last ? `${dateText(last.at)} (${last.name}, ${last.engine})` : "none yet");
  setText(
    "closing",
    news.has_tray
      ? "When you close this window, the worker keeps running. Its icon is beside the clock."
      : "When you close this window, the worker stops.",
  );
  showRunning(news.running);
  showWaiting(news);
  showConnection(news);
  showSettings(news);
}

function showRunning(running) {
  $("running").hidden = !running;
  const stage = running
    ? `${running.stage_number ? `Step ${running.stage_number} of ${running.stage_count}: ` : ""}${running.stage}`
    : "";
  if (stage !== lastStage) {
    lastStage = stage;
    $("announce").textContent = stage || now.text;
  }
  if (!running) return;
  setText("running-name", running.name);
  setText("stage", stage);
  $("progress").max = running.stage_count ?? 1;
  $("progress").value = running.stage_number ? running.stage_number - 1 : 0;
  for (const name of ["found", "unique", "open", "selected"]) {
    $(`${name}-part`).hidden = !running.counts;
    if (running.counts) setText(name, String(running.counts[name]));
  }
  setText("time", durationText(running.seconds));
  setText("ai-calls", String(running.ai_calls));
  $("warnings-part").hidden = running.warnings.length === 0;
  fillList($("warnings"), running.warnings, (text) => make("li", text));
}

function showWaiting(news) {
  const list = $("waiting");
  const focused = list.contains(document.activeElement) ? document.activeElement.id : "";
  $("waiting-part").hidden = news.waiting.length === 0;
  $("holds-samples").hidden = !news.holds_samples;
  const items = news.waiting.map((item) => ({ ...item, can_start: news.can_start }));
  const changed = fillList(list, items, (item) => {
    const row = make("li");
    const sent = `${item.name}, sent ${dateText(item.sent_at)}`;
    row.append(make("span", item.starts_alone ? `${sent}. It starts by itself.` : sent));
    if (!item.starts_alone) {
      row.append(rowButton("Start", item, () => act("start", item.id), item.can_start));
    }
    row.append(rowButton("Cancel", item, () => askToCancel(item.id)));
    return row;
  });
  // The pressed button can be gone. The keyboard then goes on from the heading.
  if (changed && focused) ($(focused) ?? $("waiting-title")).focus();
}

function rowButton(text, item, action, on = true) {
  const button = make("button", text);
  button.type = "button";
  button.id = `${text}-${item.id}`;
  button.setAttribute("aria-label", `${text}: ${item.name}, sent ${dateText(item.sent_at)}`);
  enable(button, on);
  onPress(button, action);
  return button;
}

function showConnection(news) {
  setWord("engine-word", news.engine.state);
  const again = news.engine.retry_at
    ? ` It tries again by itself: ${dateText(news.engine.retry_at)}.`
    : "";
  setText("engine-text", news.engine.text + again);
  $("gemini").hidden = news.settings.engine.name !== "gemini";
  setText("key-state", news.key_saved ? "A key is saved on this computer." : "No key is saved.");
  enable($("delete-key"), Boolean(news.key_saved));
  setText("folder-path", news.folder.path);
  $("folder-path").hidden = !news.folder.path;
  setWord("folder-word", news.folder.state);
  setText("folder-text", news.folder.text);
}

function showSettings(news) {
  for (const radio of document.getElementsByName("engine")) {
    radio.checked = radio.value === news.settings.engine.name;
  }
  for (const control of document.querySelectorAll("[data-setting]")) {
    const [table, name] = control.dataset.setting.split(".");
    const value = name ? news.settings[table][name] : news.settings[table];
    if (control.type === "checkbox") control.checked = value;
    // A number that the Helper is typing now stays as it is.
    else if (control !== document.activeElement) control.value = String(value);
  }
  $("with-windows-part").hidden = news.with_windows === null;
  $("with-windows").checked = Boolean(news.with_windows);
}

function showChecks(checks) {
  const words = { ok: ["OK", "good"], note: ["Note", "careful"], problem: ["Fix", "bad"] };
  $("checks-part").hidden = false;
  fillList($("checks"), checks, (check) => {
    const row = make("li");
    const [word, kind] = words[check.state];
    row.append(make("strong", word, `word ${kind}`), make("span", `${check.name}: ${check.text}`));
    return row;
  });
  const open = checks.filter((check) => check.state === "problem").length;
  if (open === 0) say("The connection works.");
  else say(open === 1 ? "One thing needs a fix." : `${open} things need a fix.`, true);
}

// --- What the Helper does ---

function save(control, value) {
  return act("save", { name: control.dataset.setting, value }, "Saved");
}

function listen(control) {
  control.addEventListener("change", () => {
    if (control.type === "checkbox") {
      save(control, control.checked);
    } else if (control.value === "" || !control.checkValidity()) {
      say(`Use a whole number from ${control.min} to ${control.max}.`, true);
    } else {
      save(control, Number(control.value));
    }
  });
}

function askToCancel(id) {
  toCancel = id;
  $("ask").showModal();
  $("ask-no").focus();
}

async function test() {
  enable($("test"), false);
  setText("test", "Testing…");
  const answer = await act("test");
  setText("test", "Test connection");
  enable($("test"), true);
  if (answer.checks) showChecks(answer.checks);
}

async function chooseFolder() {
  const answer = await act("folder");
  if (answer.checks) showChecks(answer.checks);
}

async function saveKey() {
  const field = $("key");
  const key = field.value;
  field.value = ""; // The key does not stay on the page, also when it is wrong.
  await act("save_key", key, "The key is saved.");
}

function addSwitches(names) {
  for (const [table, entries] of Object.entries(names)) {
    for (const name of Object.keys(now.settings[table])) {
      const label = make("label");
      const box = make("input");
      box.type = "checkbox";
      box.dataset.setting = `${table}.${name}`;
      label.append(box, make("span", entries[name] ?? name));
      $(table).append(label);
    }
  }
}

async function start() {
  onPress($("pause"), () => act("pause", now.accepting));
  onPress($("cancel"), () => askToCancel(now.running.id));
  onPress($("retry"), () => act("retry", null, "Trying again."));
  onPress($("folder"), chooseFolder);
  onPress($("test"), test);
  onPress($("save-key"), saveKey);
  onPress($("delete-key"), () => act("delete_key", null, "The key is removed."));
  onPress($("ask-no"), () => $("ask").close());
  onPress($("ask-yes"), () => {
    $("ask").close();
    act("cancel", toCancel);
  });
  for (const radio of document.getElementsByName("engine")) {
    radio.addEventListener("change", () => {
      $("checks-part").hidden = true; // The last test was about another choice.
      act("save", { name: "engine.name", value: radio.value }, "Saved");
    });
  }
  $("with-windows").addEventListener("change", (event) =>
    act("with_windows", event.target.checked, "Saved"),
  );
  const answer = await act("names");
  if (!answer.ok) return;
  addSwitches(answer.names);
  document.querySelectorAll("[data-setting]").forEach(listen);
  show(answer.now);
  look();
}

window.addEventListener("pywebviewready", start, { once: true });
