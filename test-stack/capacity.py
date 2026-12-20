"""Linux counters for bounded test groups. Host rates include concurrent activity."""
from contextlib import contextmanager
import datetime
import json
import os
from pathlib import Path
import shutil
import time

from lab import require


def read():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    mem = {key.rstrip(":"): int(n) for key, n, *_ in
           (line.split() for line in Path("/proc/meminfo").read_text().splitlines())}
    vm = dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())
    return dict(t=time.monotonic(), ticks=sum(cpu), idle=cpu[3], wait=cpu[4],
                available=mem["MemAvailable"], swap=mem["SwapTotal"]-mem["SwapFree"],
                pages_in=int(vm["pswpin"]), pages_out=int(vm["pswpout"]),
                free=shutil.disk_usage("/var/lib/docker").free)


def summarize(a, b):
    total = b["ticks"] - a["ticks"]
    require(total > 0 and b["t"] > a["t"], "invalid sampling interval")
    wait = max(0, b["wait"] - a["wait"])
    unit = os.sysconf("SC_PAGE_SIZE") / 2**20
    return dict(seconds=round(b["t"] - a["t"], 2),
                busy_pct=round(100 * (total - b["idle"] + a["idle"] - wait) / total, 2),
                iowait_pct=round(100 * wait / total, 2),
                available_gib=round(b["available"]/2**20, 2), disk_free_gib=round(b["free"]/2**30, 2),
                swap_used_gib=round(b["swap"]/2**20, 2),
                swap_in_mib=round(unit * (b["pages_in"] - a["pages_in"]), 2),
                swap_out_mib=round(unit * (b["pages_out"] - a["pages_out"]), 2))


def headroom(sample, minimum=6):
    require(sample["available"] >= minimum * 2**20 and sample["free"] >= 10 * 2**30,
            "insufficient memory or Docker disk headroom")


def event(group, **fields):
    print(json.dumps({"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                      "group": group, **fields}), flush=True)


@contextmanager
def measure(group, expected, minimum=6):
    start = read()
    headroom(start, minimum)
    try:
        yield
        end = read()
        values = summarize(start, end)
        headroom(end)
        require(values["iowait_pct"] < 20 and values["busy_pct"] < 95 and
                values["swap_out_mib"] / values["seconds"] < 8, "host under pressure")
    except BaseException:
        event(group, expected=expected, result="failed", **summarize(start, read()))
        raise
    event(group, expected=expected, result="passed", **values)
