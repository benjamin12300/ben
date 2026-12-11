"""Safety rails: daily-loss guard (persisted across restarts)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


class DailyLossGuard:
    """Halts NEW entries for the rest of the UTC day once equity <= day_start_balance * (1 - max_loss_pct%).

    day_start_balance is the balance seen at the first check of the UTC day and is persisted
    to a state file so restarting the bot does not reset the limit.
    """

    def __init__(self, max_loss_pct: float, state_file: Optional[str] = None):
        self.max_loss_pct = max_loss_pct
        self.state_file = Path(state_file) if state_file else None
        self.day: Optional[str] = None
        self.day_start_balance: Optional[float] = None
        self.halted = False
        self._load()

    def _load(self) -> None:
        if self.state_file and self.state_file.exists():
            try:
                d = json.loads(self.state_file.read_text())
                self.day = d.get("day")
                self.day_start_balance = d.get("day_start_balance")
                self.halted = bool(d.get("halted", False))
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if not self.state_file:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(
            {"day": self.day, "day_start_balance": self.day_start_balance, "halted": self.halted}))

    @property
    def limit_equity(self) -> Optional[float]:
        if self.day_start_balance is None:
            return None
        return self.day_start_balance * (1 - self.max_loss_pct / 100.0)

    def update(self, balance: float, equity: float, now: Optional[datetime] = None) -> bool:
        """Feed current balance/equity. Returns True if trading is allowed."""
        now = now or datetime.now(timezone.utc)
        today = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
        if self.day != today or self.day_start_balance is None:
            self.day, self.day_start_balance, self.halted = today, balance, False
            self._save()
        if not self.halted and equity <= self.limit_equity:  # type: ignore[operator]
            self.halted = True
            self._save()
        return not self.halted
