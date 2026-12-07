"""Grid limits for the Energy Manager: the import peak window.

Some grid tariffs charge for the highest average import over a fixed window
(often 15 minutes, aligned to the clock). PeakWindow tracks the running
average of the current window and projects where it will end if the present
import continues, so loads can give way before the window's average passes
the limit.

No Home Assistant imports: the caller feeds it P1 readings with timestamps.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PeakWindow:
    """Energy imported so far in the current clock-aligned window.

    Timestamps are seconds since the epoch, so windows line up with the
    meter's own quarter hours.
    """

    window_s: float = 900.0
    _start: float | None = None
    _last_t: float | None = None
    _last_w: float = 0.0
    _energy_ws: float = 0.0

    def _window_start(self, now: float) -> float:
        return now - (now % self.window_s)

    def add(self, now: float, import_w: float) -> None:
        """Record a grid reading (positive import; export counts as zero)."""
        import_w = max(import_w, 0.0)
        start = self._window_start(now)
        if self._start != start:
            # New window: carry the previous reading up to its start.
            self._energy_ws = 0.0
            if self._last_t is not None and self._last_t < start:
                self._energy_ws = self._last_w * min(now - start, self.window_s)
            self._start = start
        elif self._last_t is not None and now > self._last_t:
            self._energy_ws += self._last_w * (now - self._last_t)
        self._last_t = now
        self._last_w = import_w

    def average_w(self, now: float) -> float:
        """The window's average import so far."""
        if self._start is None or self._start != self._window_start(now):
            return 0.0
        elapsed = now - self._start
        if elapsed <= 0:
            return self._last_w
        return self._energy_ws_until(now) / elapsed

    def projected_w(self, now: float) -> float:
        """The window's average if the latest reading holds to its end."""
        if self._start is None or self._start != self._window_start(now):
            return self._last_w
        remaining = self._start + self.window_s - now
        return (self._energy_ws_until(now) + self._last_w * remaining) / self.window_s

    def _energy_ws_until(self, now: float) -> float:
        extra = self._last_w * (now - self._last_t) if self._last_t is not None else 0.0
        return self._energy_ws + max(extra, 0.0)


def import_limit_w(
    fuse_a: float, phases: int, voltage: float = 230.0, margin: float = 0.1
) -> float:
    """Total import the main fuse allows, less a safety margin."""
    return fuse_a * phases * voltage * (1 - margin)


def phase_limit_a(fuse_a: float, margin: float = 0.1) -> float:
    """Current one phase may carry, less a safety margin."""
    return fuse_a * (1 - margin)
