"""Work in numpy done in parts on a few threads that everyone shares: the blocks of a developed frame (develop.py),
the rows of the sensor brought together (wide.py), the passes of a frame joined (tools/merge.py)."""

from __future__ import annotations

import functools
import os
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait

import numpy as np

WORKERS = min(4, os.cpu_count() or 2)  # beyond 4 nothing was gained (memory traffic), and the page needs a core
PART = 20000  # pixels of a picture gone through at a time (by_parts): 480 kB in three colours of 8 bytes. Windows takes anything over 508 kB from the system anew each time; at 10000 the threads wait for each other
tight = lambda: False  # noqa: E731  (the program says here whether memory is short: app/memory.py)
_pool = None
_pool_lock = threading.Lock()


def by_parts(work):
    """`work(picture, ...)`, whose every pixel hangs on that pixel alone, done a few rows at a time and put together: the same
    bits in two thirds of the time. For a large picture numpy takes new memory from the system at every step, and much of the time
    went there; what is made for a few rows is used again. Local addition."""
    @functools.wraps(work)
    def parts(picture, *args, **named):
        if picture.ndim != 3 or picture.shape[0] * picture.shape[1] <= PART:
            return work(picture, *args, **named)
        (height, width), out = picture.shape[:2], None
        rows = max(1, PART // width)
        for at in range(0, height, rows):
            made = work(picture[at : at + rows], *args, **named)
            if out is None:  # laid in memory as the whole would be: a mean taken of it later is added up in that order (negative.binned)
                turned = abs(made.strides[0]) < abs(made.strides[1])
                out = np.empty((width, height, *made.shape[2:]), made.dtype).swapaxes(0, 1) if turned else np.empty((height, *made.shape[1:]), made.dtype)
            out[at : at + rows] = made
        return out
    return parts


def in_order(work, items):
    """work(item) of every item, in the order of the items, made on WORKERS threads that all callers share (numpy
    lets go of the interpreter in its loops). No more than WORKERS results are under way or waiting to be taken, so
    the memory is that of a few blocks (of one while `tight()`), and two callers at once take turns: an item should take a fraction of a
    second. One item, one worker, or a call from one of the threads themselves: made here, one after another."""
    global _pool
    items = list(items)
    if len(items) < 2 or WORKERS < 2 or threading.current_thread().name.startswith("picture-"):
        for item in items:
            yield work(item)
        return
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="picture-")
    waiting = deque()
    try:
        for item in items:
            waiting.append(_pool.submit(work, item))
            while len(waiting) >= (1 if tight() else WORKERS):
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()
    finally:  # the caller stopped taking, or a block failed: what has not begun is not made, and what has is waited for (it reads the caller's pass)
        wait([f for f in waiting if not f.cancel()])
