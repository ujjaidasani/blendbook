// The "Update now" popup, and the header link that stays when the popup is put off or a set is running.
// The server decides whether now is a good time (updates.py asks GitHub at most once a day); this only shows it.
import { api, postJSON, h } from "./ui.js";
import { appState, toast } from "./app.js";

const CHECK_MS = 60000; // asks Blendbook's own server, not GitHub
const QUIET_MS = 86400000;
const TYPING = "input:not([type=checkbox]), textarea, select, [contenteditable]";

let latest = null;
let seq = 0;
let quiet = null; // the version put off on this page, so an answer already on its way can't bring it straight back
let asking = false; // the popup is open on its first question, not on the steps
let openedByItself = false;
let firstRun = false; // the sheet is asking whether to check for updates at all
let answered = false; // that question got its answer on this page

const link = document.getElementById("updateLink");
const body = h("div", { class: "sheet-body" });
const dlg = h("dialog", { class: "sheet update-sheet", id: "updateDialog", "aria-labelledby": "updateTitle", "aria-describedby": "updateText", tabindex: "-1" }, body);
document.body.append(dlg);

const out = (href, text, attrs = {}) => h("a", { href, target: "_blank", rel: "noopener", ...attrs }, text);

function putOff() {
  quiet = { version: latest.update.version, at: Date.now() };
  postJSON("/api/settings", { update_later: quiet.version }).catch(() => {});
}

function ask() {
  const { update, install, current } = latest;
  asking = true;
  const go = install === "source"
    ? h("button", { class: "btn btn-primary", type: "button", onclick: showSteps }, "Update now")
    : out(update.download || update.url, "Update now", { class: "btn btn-primary", onclick: () => setTimeout(showSteps) });
  body.replaceChildren(
    h("h2", { id: "updateTitle" }, `Blendbook ${update.version} is out`),
    h("p", { id: "updateText", class: "update-text" }, `You have ${current}. Updating keeps your mix log, plans and settings.`),
    h("p", { class: "update-text" }, out(update.url, "See what's new", { class: "update-new" })),
    h("div", { class: "sheet-actions" },
      h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Later"), go));
}

// Asked once: checking contacts GitHub, so it's the person's choice. "No thanks" and Escape both mean no.
function askFirstRun() {
  firstRun = true;
  body.replaceChildren(
    h("h2", { id: "updateTitle" }, "Hear about new versions?"),
    h("p", { id: "updateText", class: "update-text" }, "Blendbook can ask GitHub once a day if there's a newer version. It sends nothing about you or your library, and you can change this in Settings."),
    h("div", { class: "sheet-actions" },
      h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "No thanks"),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => { answerFirstRun(true); dlg.close(); } }, "Yes, check daily")));
  dlg.showModal();
  dlg.focus();
}

async function answerFirstRun(yes) {
  firstRun = false;
  answered = true;
  try {
    await postJSON("/api/settings", { check_updates: yes });
    document.getElementById("updateToggle").checked = yes;
    if (yes) checkForUpdate();
  } catch (e) { toast(`Couldn't save that: ${e.message}`); }
}

function appSteps({ update, install }) {
  const mac = install === "mac";
  return {
    text: update.download ? "The download is starting in your browser." : "The download page has opened in your browser.",
    steps: [
      update.download ? ["Wait for ", h("b", {}, update.download.split("/").pop()), " to finish downloading."] : "Download the file for your computer.",
      `Quit Blendbook from its icon in the ${mac ? "menu bar" : "system tray"}.`,
      mac ? "Open the file, drag Blendbook to Applications and choose Replace." : "Run the installer. If Windows warns you, press More info, then Run anyway.",
      mac ? "Open Blendbook. If your Mac blocks it, go to System Settings → Privacy & Security and press Open Anyway." : "Open Blendbook again.",
    ],
    note: update.download ? ["Nothing downloading? ", out(update.url, "Open the download page"), "."] : null,
  };
}

function sourceSteps({ update }) {
  const pip = appState.status?.platform === "windows" ? ".venv\\Scripts\\pip" : ".venv/bin/pip";
  const commands = ["git pull", `${pip} install -r requirements.txt`];
  const copy = () => navigator.clipboard.writeText(commands.join("\n")).then(() => toast("Copied"), () => toast("Couldn't copy"));
  return {
    text: "This copy runs from source, so you update it in a terminal.",
    steps: [
      "Quit Blendbook: press Ctrl+C in its terminal, or use Settings → Quit Blendbook.",
      ["In Blendbook's folder, run:", h("pre", { class: "commands" }, h("code", {}, commands.join("\n"))),
        h("button", { class: "btn btn-sm", type: "button", onclick: copy }, "Copy commands")],
      "Start Blendbook the way you usually do.",
    ],
    note: ["Didn't use git? ", out(update.url, "Download the new source"), "."],
  };
}

function showSteps() {
  asking = false;
  putOff(); // on it already: don't ask again on the next page load
  const { text, steps, note } = latest.install === "source" ? sourceSteps(latest) : appSteps(latest);
  const title = h("h2", { id: "updateTitle", tabindex: "-1" }, `Update to ${latest.update.version}`);
  body.replaceChildren(title,
    h("p", { id: "updateText", class: "update-text" }, text),
    h("ol", { class: "key-steps" }, steps.map((s) => h("li", {}, s))),
    note && h("p", { class: "update-text small" }, note),
    h("div", { class: "sheet-actions" }, h("button", { class: "btn btn-primary", type: "button", onclick: () => dlg.close() }, "Done")));
  title.focus(); // the button that had focus is gone; this also reads the steps' title out
}

function open(byItself) {
  if (dlg.open) return;
  openedByItself = byItself;
  ask();
  dlg.showModal();
  dlg.focus(); // not a button: this can open by itself, and a stray Return mustn't choose anything
}

// Later and Escape mean the same. Closing for a set doesn't count: it asks again once the set is over.
dlg.addEventListener("close", () => {
  if (firstRun) answerFirstRun(false);
  if (asking) putOff();
  asking = false;
});

function goodMoment() {
  return !document.hidden && !document.querySelector("dialog[open]") && !document.activeElement?.matches(TYPING);
}

function isQuiet() {
  return quiet?.version === latest.update.version && Date.now() - quiet.at < QUIET_MS;
}

/** Ask the server again. Returns its answer, or null if it didn't come or a newer one is on its way. */
export async function checkForUpdate() {
  const mine = ++seq;
  let answer;
  try { answer = await api("/api/update"); } catch { return null; }
  if (mine !== seq) return null;
  const { update, popup } = answer;
  link.hidden = !update;
  if (update) { link.href = update.url; link.textContent = `Update to ${update.version}`; }
  // a set started, or another tab said Later
  if (dlg.open && asking && openedByItself && !popup) { asking = false; dlg.close(); }
  if (dlg.open && firstRun && !answer.ask) { firstRun = false; dlg.close(); }
  if (!dlg.open) {
    latest = answer;
    if (popup && !isQuiet() && goodMoment()) open(true);
    else if (answer.ask && !answered && goodMoment()) askFirstRun();
  }
  return answer;
}

export function initUpdates() {
  link.addEventListener("click", (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || !latest?.update) return; // still a link to the release page
    e.preventDefault();
    open(false);
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) checkForUpdate(); });
  setInterval(checkForUpdate, CHECK_MS);
}
