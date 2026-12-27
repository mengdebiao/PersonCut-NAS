"""Pure temporal rules. Times are camera wall-clock times, not UTC conversions."""

import math
import re
from collections import deque
from datetime import datetime, timedelta

from .config import DEFAULTS


class CascadeWindow:
    def __init__(self, radius, probe_every):
        if radius < 0 or probe_every < 0:
            raise ValueError("Window and probe interval must be nonnegative")
        self.radius = radius
        self.probe_every = probe_every
        self.pending = deque()
        self.active_until = -1
        self.peak_pending = 0

    def push(self, index, tiny_hit, payload, high):
        item = dict(index=index, tiny=tiny_hit, payload=payload, high=None, selected=False)
        probe = self.probe_every > 0 and index % self.probe_every == 0
        if probe:
            item["high"] = bool(high(payload))
        if tiny_hit or (probe and item["high"]):
            self.active_until = max(self.active_until, index + self.radius)
            for old in self.pending:
                if old["index"] >= index - self.radius:
                    old["selected"] = True
        item["selected"] = index <= self.active_until
        self.pending.append(item)
        self.peak_pending = max(self.peak_pending, len(self.pending))
        return [self._finish(self.pending.popleft(), high)] if len(self.pending) > self.radius else []

    @staticmethod
    def _finish(item, high):
        if item["selected"] and item["high"] is None:
            item["high"] = bool(high(item["payload"]))
        return item["index"], bool(item["tiny"] or item["high"])

    def finish(self, high):
        result = [self._finish(item, high) for item in self.pending]
        self.pending.clear()
        return result


def segments_from_hits(
    hits,
    duration,
    before=DEFAULTS["before_seconds"],
    after=DEFAULTS["after_seconds"],
    gap=DEFAULTS["merge_seconds"],
):
    segments = []
    for t in sorted(hits):
        start, end = max(0, t - before), min(duration, t + after)
        if end <= start:
            continue
        if segments and start <= segments[-1][1] + gap:
            segments[-1] = (segments[-1][0], max(end, segments[-1][1]))
        else:
            segments.append((start, end))
    return segments


def recording_clock(filename, duration, modified):
    match = re.search(r"(.+)_([0-9]{14})_([0-9]{14})$", filename.rsplit(".", 1)[0])
    if match:
        try:
            start = datetime.strptime(match[2], "%Y%m%d%H%M%S")
            end = datetime.strptime(match[3], "%Y%m%d%H%M%S")
            if end > start:
                return start, "filename"
        except ValueError:
            pass
    return datetime.fromtimestamp(modified) - timedelta(seconds=duration), "estimated_mtime"


def safe_component(value):
    value = re.sub(r'[/\\\x00-\x1f<>:"|?*]', "_", value).strip(" .")
    return value.encode("utf-8")[:100].decode("utf-8", errors="ignore") or "camera"


def clip_identity(camera, clock, start, end):
    if not math.isfinite(start + end) or start < 0 or end <= start:
        raise ValueError("Invalid clip interval")
    a, b = clock + timedelta(seconds=start), clock + timedelta(seconds=end)
    from_name = clock + timedelta(seconds=math.floor(start))
    to_name = clock + timedelta(seconds=math.ceil(end))
    name = f"{safe_component(camera)}_{from_name:%Y%m%d%H%M%S}_{to_name:%Y%m%d%H%M%S}.mp4"
    return (
        a.isoformat(timespec="milliseconds"),
        b.isoformat(timespec="milliseconds"),
        name,
        a.date().isoformat(),
    )
