// "Open archived roll…" of the Rolls page: the rolls that were archived with their original scans, and one of them brought back into the scans
// folder as it was (app/scankeep.py). The archive is only read. The dialog is that of finish.js, which gives it here (`d`) and puts the button on the page.
// Local addition (Film-scanner, 2026-12-27), not upstream.
const HEAD = "Open an archived roll";

/** `d`: {make, note, place, size, count, show, follow, close, post} of finish.js. */
export function opener(d) {
  /** Its last answer in words, and the page anew, as after a roll has gone. */
  function answered(s) {
    if (s.error) return d.show(HEAD, [d.note(s.error)], [d.close]);
    if (s.stopped) return d.show("Stopped", [d.note("Nothing was brought back. The archive is as it was.")], [d.close]);
    if (!s.back) return d.show(HEAD, [d.note("The program does not know of it any more.")], [d.close]);
    const text = `${s.back.name} is in the scans folder again${s.back.changed.length ? `. The preview ${s.back.changed.join(", ")} was worked on since and stayed as it is: the colours may begin otherwise` : ""}.`;
    sessionStorage.setItem("optiscan-tab", "rolls");
    sessionStorage.setItem("optiscan-strips-said", text);
    location.reload();
  }
  async function bring(path) {
    try {
      await d.post("", { what: "back", path });
      answered(await d.follow(HEAD, true));
    } catch (e) { d.show(HEAD, [d.note(e.message)], [d.close]); }
  }
  async function other() {
    try {
      const got = await d.post("/archived", {});
      if (!got.cancelled) await bring(got.path);
    } catch (e) { d.show(HEAD, [d.note(e.message)], [d.close]); }
  }
  async function ask() {
    const got = await fetch("/api/rolls/finish/archived").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (!got) return d.show(HEAD, [d.note("The program does not answer")], [d.close]);
    const rows = got.archives.map((a) => d.make("div", { className: "archived-roll" },
      d.make("div", {}, d.make("b", { textContent: a.name }), d.note(`${d.count(a.strips, "strip")}, ${d.size(a.bytes)}, archived ${a.made}`), d.place(a.folder)),
      d.make("button", { textContent: a.here ? "Is open here" : "Open", disabled: a.here, title: a.here ? "Its strips are in the scans folder" : "Copy its scans back into the scans folder, and check every file", onclick: () => bring(a.folder) })));
    d.show(HEAD, [d.note(rows.length ? "The scans are copied back into the scans folder and the roll is as it was, with its corrections and repairs. The archive stays."
      : "No roll was archived with its original scans in:"), ...(rows.length ? rows : got.places.map(d.place))], [["Other folder…", other], d.close]);
  }
  return { ask, answered };
}
