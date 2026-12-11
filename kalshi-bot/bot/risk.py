"""Safety rails: daily-loss guard persisted across restarts, plus a small JSON state store."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


class StateStore:
    def __init__(self, path: Optional[str]):
        self.path = Path(path) if path else None
        self.data: dict[str, Any] = {}
        if self.path and self.path.exists():
            try:
                self.data = json.loads(self.path.read_text())
            except (OSError, ValueError):
                self.data = {}

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1, default=str))
            tmp.replace(self.path)


class DailyLossGuard:
    """Halts NEW entries for the rest of the UTC day once equity <= day_start_equity * (1 - max_loss_pct%)."""

    def __init__(self, max_loss_pct: float, store: Optional[StateStore] = None, key: str = "daily"):
        self.max_loss_pct = max_loss_pct
        self.store, self.key = store, key
        d = (store.data.get(key) if store else None) or {}
        self.day: Optional[str] = d.get("day")
        self.day_start_equity: Optional[float] = d.get("day_start_equity")
        self.halted: bool = bool(d.get("halted", False))

    def _save(self) -> None:
        if self.store:
            self.store.data[self.key] = {"day": self.day, "day_start_equity": self.day_start_equity,
                                         "halted": self.halted}
            self.store.save()

    @property
    def limit_equity(self) -> Optional[float]:
        if self.day_start_equity is None:
            return None
        return self.day_start_equity * (1 - self.max_loss_pct / 100.0)

    def update(self, equity: float, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        today = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
        if self.day != today or self.day_start_equity is None:
            self.day, self.day_start_equity, self.halted = today, equity, False
            self._save()
        if not self.halted and equity <= self.limit_equity:  # type: ignore[operator]
            self.halted = True
            self._save()
        return not self.halted
