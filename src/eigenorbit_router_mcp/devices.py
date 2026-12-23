"""The machines that EigenOrbit Router offers, and what a job on them costs."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
from eigenorbit_router_client import RouterConfig
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from ._text import outside


METHOD = "sample"


def _int(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("not a non-negative integer")
    return value


@dataclass(frozen=True)
class Machine:
    """A machine that runs circuits at a price that is known before the run.

    Every field is checked or cleaned, so it can be shown as it is.
    """

    id: str
    name: str
    qubits: int
    status: str
    open_now: bool | None
    hours_utc: tuple[str, ...]
    min_shots: int
    max_shots: int
    task_fee: int  # micro-USD, before the EigenOrbit fee
    per_shot: int
    markup_bps: int

    @classmethod
    def read(cls, entry: dict[str, Any]) -> Machine | None:
        """Read an entry of the catalogue; None for a machine that is not offered.

        A machine priced by the minute can cost more than its estimate, and one without
        `sample` does not run circuits.

        Raises:
            ValueError, KeyError, TypeError, AttributeError: The entry is malformed.
        """
        price = entry["price"]
        method = next((m for m in entry["methods"] if m["method"] == METHOD), None)
        if price["pricing_model"] != "task_plus_shot" or method is None:
            return None
        open_now = entry["available_now"]
        return cls(
            id=RouterConfig(device=entry["id"]).device,  # refuses what is not an ID
            name=outside(entry["name"], 64),
            qubits=_int(entry["qubits"]),
            status=outside(entry["status"], 32),
            open_now=open_now if isinstance(open_now, bool) else None,
            hours_utc=tuple(
                outside(f"{w['day']} {w['start_utc'][:5]}-{w['end_utc'][:5]}", 32)
                for w in entry["availability_windows"]
            ),
            min_shots=_int(method["min_shots"]),
            max_shots=_int(method["max_shots"]),
            task_fee=_int(price["task_fee_usd_micro"]),
            per_shot=_int(price["per_shot_usd_micro"]),
            markup_bps=_int(price["markup_bps"]),
        )

    def price(self, shots: int) -> int:
        """What a job costs in micro-USD, by the Router's own formula."""
        cost = self.task_fee + shots * self.per_shot
        return -(-cost * (10_000 + self.markup_bps) // 10_000)

    def describe(self) -> dict[str, Any]:
        """The machine for the assistant, with the EigenOrbit fee in the price."""
        markup = (1 + Decimal(self.markup_bps) / 10_000) / 1_000_000
        task, shot = (
            (self.task_fee * markup).normalize(),
            (self.per_shot * markup).normalize(),
        )
        return {
            "device": self.id,
            "name": self.name,
            "qubits": self.qubits,
            "status": self.status,
            "open_now": self.open_now,
            "hours_utc": list(self.hours_utc),
            "min_shots": self.min_shots,
            "max_shots": self.max_shots,
            "price": f"${task:f} per job + ${shot:f} per shot"
            if task or shot
            else "no Router charge; the vendor bills your own account",
        }


def catalogue(base_url: str) -> dict[str, Machine]:
    """The machines on offer, by ID. It needs no API key and sends none."""
    machines = {}
    try:
        response = httpx.get(
            f"{base_url}/v1/devices",
            headers={"User-Agent": f"eigenorbit-router-mcp/{__version__}"},
            timeout=15,
        )
        response.raise_for_status()
        for entry in response.json()["devices"]:
            # One odd entry must not hide the other machines.
            with suppress(ValueError, KeyError, TypeError, AttributeError):
                if machine := Machine.read(entry):
                    machines[machine.id] = machine
        reason = "it has no machine that this version can use"
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        reason = type(error).__name__
    if not machines:
        raise ToolError(
            f"The device list of EigenOrbit Router cannot be read ({reason}). Try again "
            "in a minute. `simulate` works without it."
        )
    return machines
