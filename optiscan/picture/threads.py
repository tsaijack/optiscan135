"""Work in numpy done in parts on a few threads that everyone shares: the blocks of a developed frame (develop.py),
the rows of the sensor brought together (wide.py), the passes of a frame joined (tools/merge.py)."""

from __future__ import annotations

import os
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait

WORKERS = min(4, os.cpu_count() or 2)  # beyond 4 nothing was gained (memory traffic), and the page needs a core
_pool = None
_pool_lock = threading.Lock()


def in_order(work, items):
    """work(item) of every item, in the order of the items, made on WORKERS threads that all callers share (numpy
    lets go of the interpreter in its loops). No more than WORKERS results are under way or waiting to be taken, so
    the memory is that of a few blocks, and two callers at once take turns: an item should take a fraction of a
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
            if len(waiting) >= WORKERS:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()
    finally:  # the caller stopped taking, or a block failed: what has not begun is not made, and what has is waited for (it reads the caller's pass)
        wait([f for f in waiting if not f.cancel()])
