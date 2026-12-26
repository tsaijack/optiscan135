"""Mould threads in the Dust page and in its repair (optiscan/mould.py does the work). Local addition (Film-scanner,
2026-12-25), not upstream; app/dust.py has the hooks.

The record of a frame (marks.json) has two things more, both the person's:
    "mould": {"on": true, "strength": 100}      the switch, and percent of the strength measured on the frame;
                                                 with "roll": true the switch is as the roll had it, the person has not set it here
    "spared": [{"r": 12, "points": [[x, y], ...], "all": true}]    where Erase went while it was on: the model paints nothing there;
                                                 with "all" the light is not given back either, the film stays as it is
With the switch on the marks from the infrared are left where they are and not used: what the infrared shows is lifted, and the
model gets what cannot be. Marks made by hand are repainted as ever, over "spared" too. With it off nothing of this is looked at.

What was found in a frame is kept in dust-marks/mould-N.npz until its pass, infrared, cut or turn is another: the light to give back at
100 % and the places of the model, as lines x pixels of the window. The strength and "spared" only lay it on, so they are quick."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic, frames, mould  # noqa: E402
from optiscan.picture import develop, infrared, irmarks  # noqa: E402

MOST = 150        # percent: at 125 the first dark threads were seen, at 150 they are plain
STEP = 0.005      # of the light kept (log), in one byte
SHOWN = 0.03      # the light given back from which the page tints a place (log)
ROWS = 128        # lines worked on at a time
STEPS = 6         # the most pixels drawn together in a quick picture


def able(m) -> bool:
    """Whether the switch is offered: a scan at 3600 dpi of colour negative film with an infrared picture (nothing else was tried)."""
    scan = m.scan
    return (scan.dpi == 3600 and irmarks.usable(scan.dpi, scan.width) and mould.usable() and frames.picture_steps(scan.dpi, scan.width) == (1, 1)
            and not getattr(scan, "bw", False) and not getattr(scan, "positive", False) and m.has_infrared())


def setting(m, n: int) -> dict:
    kept = m.entry(n).get("mould")
    kept = kept if isinstance(kept, dict) else {}
    s = kept.get("strength")
    return {"on": kept.get("on") is True, "strength": int(min(MOST, max(0, s))) if isinstance(s, (int, float)) else 100}


def told(m, n: int) -> dict:
    """`setting` for the page, with "by", whose it is: the "person"'s, the "roll"'s, or "none", nobody's. An Undo brings that back too (`put`)."""
    entry = m.entry(n)
    return {**setting(m, n), "by": "none" if not isinstance(entry.get("mould"), dict) else "roll" if of_roll(entry) else "person"}


def on(m, n: int) -> bool:
    return setting(m, n)["on"] and able(m)


def way(m, n: int) -> list:
    """What the repair of frame n hangs on for this, for the key of its patch; [] with the switch off."""
    if not on(m, n):
        return []
    return [["mould", mould.VERSION, setting(m, n)["strength"], [[s["r"], s["points"], bool(s.get("all"))] for s in m.entry(n).get("spared", [])]]]


def put(entry: dict, body: dict) -> None:
    """"mould" and "spared" of what the page sends into the record. A switch nobody touched is not written: `for_all` goes by that. "mould_set" says what the
    person did. False: nothing, the page only sends along what it had, and the roll may have switched it since (`follow`). True: they moved the switch, also back to
    off. "strength": the strength alone; the switch stays as it is here, whatever the page still shows. "none", "roll": an Undo gave the switch back to nobody or
    to the roll; as that has it by now (dust.Marks.put calls `follow`). A page from before says nothing."""
    how, have = body.get("mould_set"), entry.get("mould") if isinstance(entry.get("mould"), dict) else None
    if isinstance(body.get("mould"), dict) and how is not False:
        s = body["mould"].get("strength")
        sent = {"on": body["mould"].get("on") is True, "strength": int(min(MOST, max(0, s))) if isinstance(s, (int, float)) else 100}
        if how == "strength":
            sent["on"], rolls = have is not None and have.get("on") is True, of_roll(entry)
        else:
            rolls = how in GIVEN_BACK or how is not True and have is not None and of_roll(entry) and have.get("on") is sent["on"]
        untouched = sent == {"on": False, "strength": 100}
        if rolls and untouched:
            entry.pop("mould", None)
        elif rolls:
            entry["mould"] = {**sent, "roll": True}
        elif have is not None or not untouched or how is True:
            entry["mould"] = sent
    if isinstance(body.get("spared"), list):
        spared = [{"r": round(float(s["r"]), 1), "points": [[round(float(x), 1), round(float(y), 1)] for x, y in s["points"]], **({"all": True} if s.get("all") is True else {})}
                  for s in body["spared"] if s.get("points")]
        if spared or "spared" in entry:
            entry["spared"] = spared


GIVEN_BACK = ("none", "roll")


# ---- the roll ----
pressing = threading.Lock()  # held while the switch is pressed for all of a roll or a strip: no repair and no reading begins then (dust.Marks.start, rollwork.Work.start)
AT_WORK = "Frames are being read or repaired just now. Repair mould can be switched for all of them when that has ended."


def at_work(m) -> bool:
    """Whether frames of this strip are repaired or read just now: switched meanwhile, one half would be done one way and one half the other. With m.lock held."""
    return m.job["running"] and m.job["what"] in ("repair", "read")


def of_roll(entry: dict) -> bool:
    """Whether the switch of a frame is as nobody set it, or as the roll had it: then it goes with the roll."""
    return "mould" not in entry or isinstance(entry["mould"], dict) and entry["mould"].get("roll") is True


def _switch(entry: dict, state: bool) -> bool:
    """The switch as the roll has it, with the strength the frame has; whether it was another."""
    if not of_roll(entry) or (entry.get("mould") or {}).get("on") is state:
        return False
    entry["mould"] = {"on": state, "strength": (entry.get("mould") or {}).get("strength", 100), "roll": True}
    return True


def follow(m, n: int | None = None) -> bool:
    """Frame n whose infrared was read just now, or (None) every frame that was read and has not heard of it, as when its strip joined the roll: Repair mould as
    the person said it for the whole roll (rollkeeps.py), where nobody set it in the frame; as it is when nothing was said. With m.lock held; it saves nothing.
    Whether anything changed."""
    import rollkeeps
    entries = [m.data["frames"].get(str(k)) for k in ([n] if n else range(1, m.count + 1)) if n or m.infrared_read(k)]
    entries = [e for e in entries if isinstance(e, dict) and of_roll(e)]
    if not entries or not able(m) or (state := rollkeeps.mould_for(m.dir)) is None:
        return False
    return any([_switch(e, state) for e in entries if state or "mould" in e])


# ---- what is found in a frame ----
def _key(m, n: int, s: dict) -> str:
    files = [(p.stat().st_size, p.stat().st_mtime_ns) for p in (m.dir / "pass.raw", m.dir / infrared.FILE)]
    return hashlib.sha1(json.dumps([mould.VERSION, irmarks.VERSION, m.geometry(n, s)["window"], files]).encode()).hexdigest()


def _colours(m, n: int, data) -> np.ndarray:
    """The samples of the frame, lines x pixels x 3, brought to the same line."""
    a, b, p, q = (int(v) for v in m.scan.windows[n - 1])
    return np.stack([np.asarray(data[a + d:b + d, p:q, c]) for c, d in enumerate(frames.shift(m.scan.dpi))], -1)


def _pack(a: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.imencode(".png", a, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1]


def _unpack(a: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.imdecode(a, cv2.IMREAD_UNCHANGED)


def kept(m, n: int, s: dict | None = None) -> dict | None:
    """What was found in frame n, when it is kept and still true: {"strength": None: too few threads, "lift", "paint"}. Looks for nothing."""
    try:
        key = _key(m, n, m.settings(n) if s is None else s)
        last = m.shared.get("mould")
        if last and last["key"] == key:
            return last
        with np.load(m.out / f"mould-{n}.npz") as f:
            if str(f["key"]) != key:
                return None
            k = float(f["strength"])
            got = {"key": key, "strength": k or None, "lift": _unpack(f["lift"]) if k else None, "paint": _unpack(f["paint"]) > 0 if k else None}
    except Exception:  # none yet, or damaged: looked for anew
        return None
    m.shared["mould"] = got  # one frame: some 33 MB
    return got


def few(m, n: int) -> bool:
    """Whether frame n was looked through and has too few threads to measure, so that it is repaired as ever. Reads only what says so of what is kept."""
    try:
        with np.load(m.out / f"mould-{n}.npz") as f:
            return not float(f["strength"]) and str(f["key"]) == _key(m, n, m.settings(n))
    except Exception:  # none yet, or damaged
        return False


def look(m, n: int, s: dict | None = None, halt=None) -> dict:
    """`kept`, found now when it is not there: a few seconds."""
    s = m.settings(n) if s is None else s
    with m.making(n):
        got = kept(m, n, s)
        if got:
            return got
        ir = m.infrared_map()
        if ir is None:
            raise ValueError("this scan has no infrared picture")
        key, where, bent = _key(m, n, s), m.infrared_look(n, s)["place"], m.infrared_bent(n)  # how the infrared lies was found when it was read

        def work(_, data):
            sharp, even = mould.seen(data, ir, m.scan.windows[n - 1], m.scan.dpi, frames.shift(m.scan.dpi), where, bent)
            halt and halt()
            colour = _colours(m, n, data)
            k = mould.strength(colour, sharp)
            return (k, *(mould.find(colour, sharp, even, k, halt=halt) if k else (None, None)))
        k, lift, paint = m.scan.with_pass(work)
        got = {"key": key, "strength": k, "lift": np.minimum(np.round(lift / STEP), 255).astype(np.uint8) if k else None, "paint": paint}
        m.out.mkdir(exist_ok=True)
        with atomic.writing(m.out / f"mould-{n}.npz") as f:
            np.savez(f, key=np.array(key), strength=np.array(k or 0.0), **({"lift": _pack(got["lift"]), "paint": _pack(paint.astype(np.uint8) * 255)} if k else {}))
        m.shared["mould"] = got
        return got


# ---- laid on ----
def _turned(m, n: int, a: np.ndarray, s: dict | None = None) -> np.ndarray:
    """lines x pixels of the window -> the frame as it is developed."""
    now = m.geometry(n, s)
    return develop.orient(a.swapaxes(0, 1), now["mirror"], now["rotation"])


def _back(m, n: int, a: np.ndarray, s: dict | None = None) -> np.ndarray:
    """`_turned` backwards."""
    now = m.geometry(n, s)
    a = np.rot90(a, now["rotation"] // 90)
    return (a[::-1] if now["mirror"] else a).swapaxes(0, 1)


def _spared(m, n: int, s: dict | None = None) -> tuple:
    """(where the model paints nothing, where the light is not given back either), lines x pixels; None each when nowhere."""
    import dust
    w, h = m.geometry(n, s)["size"]
    with m.lock:
        strokes = [dict(k) for k in m.entry(n).get("spared", [])]
    out = [None, None]
    for k in strokes:
        xs, ys, r = [p[0] for p in k["points"]], [p[1] for p in k["points"]], k["r"]
        x0, x1, y0, y1 = max(0, int(min(xs) - r) - 1), min(w, int(max(xs) + r) + 2), max(0, int(min(ys) - r) - 1), min(h, int(max(ys) + r) + 2)
        if x1 <= x0 or y1 <= y0:
            continue
        under = dust.brushed(k, x0, y0, x1 - x0, y1 - y0)
        for i in range(2 if k.get("all") else 1):
            if out[i] is None:
                out[i] = np.zeros((h, w), bool)
            out[i][y0:y1, x0:x1] |= under
    return tuple(None if a is None else _back(m, n, a, s) for a in out)


def _share(found: dict, strength: int, bare, at=np.s_[:]) -> np.ndarray:
    lift = found["lift"][at].astype(np.float32) * STEP * (strength / 100)
    if bare is not None:
        lift[bare[at]] = 0
    return lift


def _developed(m, n: int, s: dict, colour: np.ndarray, gains, grain=None) -> np.ndarray:
    """`colour` (lines x pixels x 3, as the pass has them) developed as frame n, 16 bit, turned."""
    scan, (lines, pixels) = m.scan, colour.shape[:2]
    shift = frames.shift(scan.dpi)
    data = np.zeros((lines + max(shift), scan.width, 3), "<u2")
    for c, d in enumerate(shift):
        data[d:d + lines, :pixels, c] = colour[..., c]
    if gains is not None:
        gains = np.concatenate([gains, np.ones((scan.width - len(gains), *gains.shape[1:]), gains.dtype)])
    return develop.developed(data, [0, lines, 0, pixels], scan.dpi, scan.mirror, gains, scan.numbers_of(n), n, s, grain)


def _gains(m, n: int):
    p, q = (int(v) for v in m.scan.windows[n - 1][2:])
    return None if m.scan.gains is None else np.array(m.scan.gains[p:q])


def _whole(m, n: int, s: dict, lift) -> np.ndarray:
    """The frame developed with `lift` given back, all of it: the sharpening and the grain of Edit look at what is around a pixel."""
    grain = m.scan.grain_level(n, s) if m.scan.needs_grain(s) else None
    return _developed(m, n, s, mould.restored(m.scan.with_pass(lambda _, data: _colours(m, n, data)), lift, 1.0), _gains(m, n), grain)


def _places_only(m, n: int, s: dict, lift, words) -> np.ndarray:
    """The same from the frame as it is developed already (`words`): only the pixels that get light back are developed again, each by itself."""
    scan, numbers = m.scan, m.scan.numbers_of(n)
    out = np.array(words)
    there = _back(m, n, out, s)  # `out` itself, as lines x pixels
    gains = _gains(m, n)
    good_col, interp = None, {}
    if gains is not None:
        good_col = ~np.isnan(gains)
        cols = np.arange(len(gains))
        for c in range(3):
            if not good_col[:, c].all() and good_col[:, c].sum() >= 2:
                ok = np.flatnonzero(good_col[:, c])
                after = np.clip(np.searchsorted(ok, cols), 1, len(ok) - 1)
                lo, hi = ok[after - 1], ok[after]
                t = np.clip((cols - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)
                interp[c] = (lo, hi, t, np.flatnonzero(~good_col[:, c]))
    picture = scan.with_pass(lambda _, data: _colours(m, n, data))

    def rows(a):
        block_lift = lift[a:a + ROWS]
        need = block_lift > 0
        for lo, hi, _, bad_cols in interp.values():
            need[:, bad_cols] |= (block_lift[:, lo[bad_cols]] > 0) | (block_lift[:, hi[bad_cols]] > 0)
        ys, xs = np.nonzero(need)
        if not len(ys):
            return
        v = np.minimum(picture[a + ys, xs].astype(np.float32) * np.exp(block_lift[ys, xs])[:, None], 65535.0)
        if gains is not None:
            for c in range(3):
                gc = good_col[xs, c]
                v[:, c] *= np.where(gc, gains[xs, c], 1.0)
                if c in interp and not gc.all():
                    bad = ~gc
                    yb, xb = ys[bad], xs[bad]
                    lo, hi, t, _ = interp[c]
                    li, hi_i = lo[xb], hi[xb]
                    lv = np.minimum(picture[a + yb, li, c].astype(np.float32) * np.exp(block_lift[yb, li]), 65535.0) * gains[li, c]
                    hv = np.minimum(picture[a + yb, hi_i, c].astype(np.float32) * np.exp(block_lift[yb, hi_i]), 65535.0) * gains[hi_i, c]
                    v[bad, c] = lv * (1.0 - t[xb]) + hv * t[xb]
        v = develop.render_wide(develop.density(v[:, None], numbers, n), numbers, n, s)
        there[a + ys, xs] = np.round(develop.burn(v, None)[:, 0] * 65535).astype("<u2")
    for _ in develop.in_order(rows, range(0, len(lift), ROWS)):
        pass
    return out


def laid(m, n: int, s: dict, words, step=None, halt=None) -> tuple | None:
    """Frame n (`words`: as it is developed) with the light given back as the person set it, 16 bit, and what the model paints in it. None: the switch is off, or
    there are too few threads in the frame, and it is repaired as ever."""
    if not on(m, n):
        return None
    step and kept(m, n, s) is None and step("mould")
    found = look(m, n, s, halt)
    if not found["strength"]:
        return None
    step and step("developing")
    paintless, bare = _spared(m, n, s)
    lift = _share(found, setting(m, n)["strength"], bare)
    with m.room(halt=halt):
        words = _whole(m, n, s, lift) if develop.detail.active(s) else _places_only(m, n, s, lift, words)
    paint = found["paint"] if paintless is None else found["paint"] & ~paintless
    return words, np.ascontiguousarray(_turned(m, n, paint, s))


# ---- for the page ----
def about(m, n: int) -> dict:
    """What the page asks when a frame is opened or the switch is moved; looks for nothing."""
    got = kept(m, n)
    return {"ready": got is not None, "few": got is not None and not got["strength"], "measured": round(got["strength"], 2) if got and got["strength"] else None}


def picture(m, n: int, strength: int, step: int, box) -> bytes | None:
    """The part `box` (x0, y0, x1, y1) of frame n with the light given back, `step` pixels drawn together, as a JPEG: quick, for the slider.
    Without the grain and the sharpening of Edit. None: nothing was found yet."""
    from optiscan.picture import chain
    found = kept(m, n)
    if not found or not found["strength"]:
        return None
    now, s = m.geometry(n), m.settings(n)
    w, h = now["size"]
    x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    step = max(1, min(STEPS, step))
    if x1 - x0 < step or y1 - y0 < step:
        return None
    a, b, p, q = (int(v) for v in m.scan.windows[n - 1])
    r0, r1, c0, c1 = develop.pre_box((q - p, b - a), now["mirror"], now["rotation"], (x0, x1, y0, y1))
    colour = m.scan.with_pass(lambda _, data: np.stack([np.array(data[a + c0 + d:a + c1 + d, p + r0:p + r1, c]) for c, d in enumerate(frames.shift(m.scan.dpi))], -1))
    colour = mould.restored(colour, _share(found, min(MOST, max(0, strength)), _spared(m, n)[1], np.s_[c0:c1, r0:r1]), 1.0)
    gains = _gains(m, n)
    gains = None if gains is None else gains[r0:r1]
    if step > 1:
        import cv2
        lines, pixels = (c1 - c0) // step, (r1 - r0) // step
        colour = cv2.resize(colour, (pixels, lines), interpolation=cv2.INTER_AREA)
        gains = None if gains is None else gains[(np.arange(pixels) * (r1 - r0) // pixels)]
    plain = chain.Clean({**s, **{k: 0.0 for k in develop.detail.KEYS}})
    return develop.page_picture(develop.to_8bit(_developed(m, n, plain, colour, gains)), quality=90, subsampling=0)


def places(m, n: int) -> bytes | None:
    """Where the model paints (red) and where light is given back (blue), over nothing, as a PNG of the frame."""
    found = kept(m, n)
    if not found or not found["strength"]:
        return None
    paintless, bare = _spared(m, n)
    lifted = found["lift"] * STEP * (setting(m, n)["strength"] / 100) > SHOWN
    if bare is not None:
        lifted &= ~bare
    index = lifted.astype(np.uint8)
    index[found["paint"] if paintless is None else found["paint"] & ~paintless] = 2
    image = Image.fromarray(np.ascontiguousarray(_turned(m, n, index)), "P")
    image.putpalette([0, 0, 0, 53, 183, 255, 255, 77, 106])
    body = io.BytesIO()
    image.save(body, "PNG", bits=2, transparency=bytes([0, 110, 255]), compress_level=1)
    return body.getvalue()


def for_all(m, n: int | None, state: bool) -> list:
    """The switch as frame n has it for every other frame of the scan (None: every frame) whose infrared was read and where nobody
    set it. Returns their numbers."""
    done = []
    with m.lock:
        for k in range(1, m.count + 1):
            entry = m.data["frames"].get(str(k))
            if k != n and entry is not None and m.infrared_read(k) and _switch(entry, state):
                done.append(k)
        if done:
            m.save()
    return done


def off_all(m, n: int | None) -> list:
    """Switches Repair mould off on every frame where it is on, but for frame n (None: every frame). Returns their numbers. A frame with the
    strength it began with is as one never touched again, so that `for_all` can switch it on once more; a strength that was set is kept, and the switch
    is the roll's again.
    The records that wait for a cut to come back ("aside") too: a frame would take the switch from them (`Marks.follow`)."""

    def off(entry) -> bool:
        if not isinstance(entry, dict) or not isinstance(entry.get("mould"), dict) or entry["mould"].get("on") is not True:
            return False
        if entry["mould"].get("strength", 100) == 100:
            del entry["mould"]
        else:
            entry["mould"] = {**entry["mould"], "on": False, "roll": True}
        return True
    with m.lock:
        done = [k for k in range(1, m.count + 1) if k != n and off(m.data["frames"].get(str(k)))]
        waiting = [off(e) for e in m.data.get("aside", []) if e.get("frame") != n]
        if done or any(waiting):
            m.save()
    return done


def unread_count(m, n: int | None) -> int:
    """Frames (except n) where nobody set the switch and the infrared has not been read yet."""
    with m.lock:
        return sum(1 for k in range(1, m.count + 1)
                   if k != n and of_roll(m.data["frames"].get(str(k)) or {}) and not m.infrared_read(k))


def route(h, m, n: int, method: str, what: str, rest: list) -> bool:
    """The requests of the page for this; False: not one of them. `rest`: what follows the number of the frame, parted at the dots."""
    if what not in ("mould", "mould-picture", "mould-places", "mould-all"):
        return False
    if not able(m):
        h.json({"error": "mould threads are found in colour negatives scanned at 3600 dpi with infrared"}, 404)
    elif what == "mould" and method == "GET":
        h.json(about(m, n))
    elif what == "mould" and method == "POST":
        h.json({"started": n}) if m.start("mould", n) else h.json({"error": "a repair or a search is running"}, 409)
    elif what == "mould-all" and method == "POST":
        body = h.body()  # read once: a second time waits for ever
        every = None if body.get("every") else n
        with pressing:
            with m.lock:
                busy = at_work(m)
            if busy:
                h.json({"error": AT_WORK}, 409)
            elif body.get("on") is False and body.get("force"):
                h.json({"frames": off_all(m, every)})
            else:
                on_state = body.get("on") is True
                done = for_all(m, every, on_state)
                unread = unread_count(m, every) if on_state else 0
                h.json({"frames": done, **({"unread": unread} if unread else {})})
    elif what == "mould-places" and method == "GET":
        body = places(m, n)
        h.send(body, "image/png") if body else h.json({"error": "nothing was looked for yet"}, 404)
    elif what == "mould-picture" and method == "GET" and len(rest) == 7 and all(v.isdigit() for v in rest[:6]):
        strength, step, *box = (int(v) for v in rest[:6])
        body = picture(m, n, strength, step, box)
        h.send(body, "image/jpeg") if body else h.json({"error": "nothing was looked for yet"}, 404)
    else:
        return False
    return True
