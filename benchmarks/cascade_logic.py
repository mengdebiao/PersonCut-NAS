"""Bounded lookahead for the Tiny-hit +/- context review rule."""
from collections import deque


class ReviewQueue:
    def __init__(self, radius):
        if radius < 0:
            raise ValueError('Review radius must be nonnegative')
        self.radius = radius
        self.pending = deque()
        self.active_until = -1
        self.peak_pending = 0

    def push(self, index, hit, payload):
        if hit:
            self.active_until = index + self.radius
            for item in self.pending:
                if item['index'] >= index - self.radius:
                    item['selected'] = True
        self.pending.append({'index': index, 'payload': payload,
                             'selected': index <= self.active_until})
        self.peak_pending = max(self.peak_pending, len(self.pending))
        if len(self.pending) > self.radius:
            return [self.pending.popleft()]
        return []

    def finish(self):
        remaining = list(self.pending)
        self.pending.clear()
        return remaining


def segments_from_hits(hits, duration):
    segments = []
    for t in hits:
        start, end = max(0, t - 1), min(duration, t + 2)
        if segments and start <= segments[-1][1] + 1:
            segments[-1][1] = end
        else:
            segments.append([start, end])
    return segments
