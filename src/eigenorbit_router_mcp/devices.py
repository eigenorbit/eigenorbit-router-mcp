"""The machines that EigenOrbit Router offers, and what a job on them costs."""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
from eigenorbit_router_client import RouterConfig, RouterError
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from ._text import outside, usd


METHOD = "sample"
# The `device` that lets the Router choose the machine.
AUTO = "auto"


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


@dataclass
class Compared:
    """A machine as the Router compared it for one circuit."""

    id: str
    name: str
    price: int | None  # micro-USD
    success: float | None  # the chance of a shot without an error, 0 to 1
    open_now: bool | None
    left_out: str | None  # why it cannot be the choice

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"device": self.id, "name": self.name}
        if self.price is not None:
            out["price_usd"] = usd(self.price)
        if self.success is not None:
            out["expected_success"] = self.success
        if self.open_now is not None:
            out["open_now"] = self.open_now
        if self.left_out is not None:
            out["left_out"] = self.left_out
        return out


def _code(value: Any) -> str:
    """A code of the Router, and nothing that reads as a sentence to the assistant."""
    if isinstance(value, str) and re.fullmatch(r"[a-z][a-z_]{0,63}", value):
        return value
    return "unknown_reason"


def compared(answer: dict[str, Any]) -> list[Compared]:
    """The machines of a recommendation, the best first. The Router puts the ones that can
    run the job before the others.

    Raises:
        RouterError: The answer is malformed. A comparison with a hole in it would choose
            the wrong machine, so no entry is skipped.
    """
    try:
        machines = []
        for entry in answer["devices"]:
            price, success = entry["estimate_usd_micro"], entry["expected_success"]
            if success is not None and not (
                type(success) in (int, float) and 0 <= success <= 1
            ):
                raise ValueError("not a probability")
            reason, open_now = entry["skip_reason"], entry["available_now"]
            if reason is None and (price is None or success is None):
                raise ValueError("a machine to choose has no price or no success")
            machines.append(
                Compared(
                    id=RouterConfig(device=entry["device"]).device,
                    name=outside(entry["name"], 64),
                    price=None if price is None else _int(price),
                    success=None if success is None else float(success),
                    open_now=open_now if isinstance(open_now, bool) else None,
                    left_out=None if reason is None else _code(reason),
                )
            )
        if len({m.id for m in machines}) != len(machines):
            raise ValueError("a machine is listed twice")
        can_run = [m.id for m in machines if m.left_out is None]
        if answer["recommended"] != (can_run[0] if can_run else None):
            raise ValueError("the choice is not the first machine that can run the job")
        return machines
    except (ValueError, KeyError, TypeError, AttributeError):
        raise RouterError("invalid_response", "the comparison is malformed") from None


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
