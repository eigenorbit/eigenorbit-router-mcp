"""Settings of the server process. No tool can read or change them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from eigenorbit_router_client import DEFAULT_BASE_URL


PER_JOB = "EIGENORBIT_MCP_MAX_USD_PER_JOB"
PER_DAY = "EIGENORBIT_MCP_MAX_USD_PER_DAY"
ALLOW_IBM = "EIGENORBIT_MCP_ALLOW_IBM"
API_KEY = "EIGENORBIT_ROUTER_API_KEY"
URL = "EIGENORBIT_ROUTER_URL"
STATE_DIR = "EIGENORBIT_MCP_STATE_DIR"

_MAX_USD = 1_000_000


def _limit(env: Mapping[str, str], name: str) -> int:
    """The limit in micro-USD. Anything unclear stops the server: it is never "no limit"."""
    text = (env.get(name) or "0").strip()
    try:
        amount = Decimal(text)
    except ArithmeticError:
        amount = Decimal("NaN")
    if not (amount.is_finite() and 0 <= amount <= _MAX_USD):
        raise SystemExit(
            f"{name} must be an amount in US dollars such as 5 or 2.50, got {text!r}"
        )
    return int(amount * 1_000_000)


@dataclass(frozen=True)
class Settings:
    max_per_job: int  # micro-USD, as every amount in this package
    max_per_day: int
    allow_ibm: bool
    base_url: str
    state_file: Path
    api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        # Not XDG_STATE_HOME: a desktop app does not see what the shell profile sets, and
        # two records would mean two daily limits.
        state = env.get(STATE_DIR) or (
            Path.home() / ".local" / "state" / "eigenorbit-router-mcp"
        )
        return cls(
            max_per_job=_limit(env, PER_JOB),
            max_per_day=_limit(env, PER_DAY),
            allow_ibm=(env.get(ALLOW_IBM) or "").strip().lower() in ("1", "true", "yes"),
            base_url=(env.get(URL) or DEFAULT_BASE_URL).strip().rstrip("/"),
            state_file=Path(state) / "runs.db",
            api_key=(env.get(API_KEY) or "").strip() or None,
        )
