// What the person chose in the page (keys, panels, layout, the options of the scanner), kept by the server in
// editor.json of the scans folder. The page's own storage would not do: the application serves the page from another
// port at every start, and the browser keeps its storage per address. They come inside the page (#prefs, written there
// by server.Handler.page) and are not asked for here: with an `await` at the top of this module, which nearly every other
// imports, some WebKits may run an importer before the answer is there, and that window then stays dead (tests/test_page.py).
let data = {}, unread = false;
try {
  data = JSON.parse(document.getElementById("prefs").textContent);
  unread = data === null;  // the server could not read them (server.choices): what this page would write would take their place
} catch (e) { /* a page without them: the defaults */ }
data = data || {};

function note(text) {  // local addition: until then a choice that was not kept was lost without a word
  const line = document.getElementById("prefs-note");
  if (!line) return;
  line.hidden = !text;
  line.textContent = text;
}
if (unread) note("Your settings cannot be read now: is the disk with the scans connected? Load this page again when it is. Until then no setting is kept.");

let queue = Promise.resolve();
const write = () => {
  if (unread) return queue;
  const body = JSON.stringify(data);
  queue = queue.then(() => fetch("/api/prefs", { method: "PUT", body, keepalive: true })).then(async (r) => {
    note(r.ok ? "" : `Your settings are not kept: ${(await r.json().catch(() => ({}))).error || r.status}`);
  }).catch(() => {});
  return queue;
};

export const pref = (key, fallback) => (key in data ? data[key] : fallback);
export function setPref(key, value) {
  data[key] = value;
  return write();
}
export function resetPrefs() {
  data = {};
  return write();
}
