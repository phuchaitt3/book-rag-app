"""Separate processors for the stores and the senders during the rate steps (#491). Linux only.

Each side gets whole physical cores, so neither slows the other through a shared core. Everything
runs with `taskset` as the owner of the processes: root in a container may lack the right to move
another user's processes.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

from compare_lib import split_processors

Pids = Callable[[], dict[str, list[int]]]


def halves() -> tuple[set[int], set[int]]:
    """(processors of the senders, processors of the stores) on this machine."""
    siblings = {}
    for cpu in os.sched_getaffinity(0):
        path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
        siblings[cpu] = path.read_text()
    return split_processors(siblings)


def pin_self(cpus: set[int]) -> None:
    """Every thread of this process; threads started later inherit it."""
    for task in Path("/proc/self/task").iterdir():
        with contextlib.suppress(OSError):  # the thread ended meanwhile
            os.sched_setaffinity(int(task.name), cpus)


def _elsewhere(pids: list[int], cpus: set[int]) -> list[int]:
    """The processes with a thread that may run on other processors than `cpus`."""
    out = []
    for pid in pids:
        with contextlib.suppress(OSError):  # it ended meanwhile
            tasks = [int(t.name) for t in Path(f"/proc/{pid}/task").iterdir()]
            if any(os.sched_getaffinity(t) != cpus for t in tasks):
                out.append(pid)
    return out


def pin_stores(pids: Pids, cpus: set[int]) -> None:
    """All threads of both stores. Later Postgres processes inherit it from the first one; one
    started in between is caught by the next look."""
    where = ",".join(map(str, sorted(cpus)))
    for _ in range(5):
        left = {name: _elsewhere(found, cpus) for name, found in pids().items()}
        if not any(left.values()):
            return
        for name, found in left.items():
            if not found:
                continue
            command = "; ".join(f"taskset -a -cp {where} {pid}" for pid in found)
            if name == "postgres":
                command = f"su postgres -c '{command}'"
            p = subprocess.run(command, shell=True, capture_output=True, text=True)
    raise RuntimeError(f"the stores could not be moved to processors {where}: {p.stderr[-300:]}")


@contextlib.contextmanager
def apart(pids: Pids, senders: set[int], stores: set[int]) -> Iterator[None]:
    """The stores on `stores` and this program on `senders`; afterwards both on all again."""
    everything = senders | stores
    try:
        pin_stores(pids, stores)
        pin_self(senders)
        yield
    finally:
        pin_self(everything)
        pin_stores(pids, everything)  # raises if a store does not get them back
