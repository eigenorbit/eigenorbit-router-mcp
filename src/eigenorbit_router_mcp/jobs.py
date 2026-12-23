"""Pricing and running jobs on EigenOrbit Router, within the limits.

The order of the checks matters here: see "How a paid run works" in ARCHITECTURE.md.
Amounts are integers in micro-USD, as on the wire.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from decimal import Decimal
from typing import Any

import httpx
from eigenkit.core.ir import CircuitSpec
from eigenkit.core.observables import all_z
from eigenkit.core.wire import circuit_spec_to_json, observables_to_json
from eigenorbit_router_client import RouterBackend, RouterConfig, RouterError
from eigenorbit_router_client._client import TERMS_NOTICE_HEADER, RouterHttpClient
from eigenorbit_router_client._decode import decode_result
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from . import settings as names
from ._text import outside, usd
from .circuits import top_counts
from .runs import VALID_SECONDS, OverDailyLimit, RecordError, Runs
from .settings import Settings


METHOD = "sample"
UTM = "utm_source=eigenorbit-router-mcp&utm_medium=mcp"

# Refusals of a submit that prove there is no job under its idempotency key: the Router
# gives them only after it has looked the key up. It checks the device, the rate limit
# and the API key before that, so those refusals say nothing about an earlier attempt
# whose answer was lost.
NO_JOB = frozenset(
    {
        "insufficient_balance",
        "negative_balance",
        "key_budget_exceeded",
        "terms_not_accepted",
        "concurrency_limit_exceeded",
        "ibm_account_not_connected",
        "ibm_connection_invalid",
        "device_access_restricted",
    }
)
# The page of the Router web app where the person can fix a refusal.
FIX_PAGE = {
    "insufficient_balance": "balance",
    "negative_balance": "balance",
    "key_budget_exceeded": "keys",
    "unauthenticated": "keys",
    "terms_not_accepted": "",
    "ibm_account_not_connected": "ibm",
    "ibm_connection_invalid": "ibm",
}
AGAIN = "Call `estimate` again."


def total_price(price: dict[str, Any], shots: int) -> int:
    """The Router's formula for a machine priced per task and per shot."""
    cost = price["task_fee_usd_micro"] + shots * price["per_shot_usd_micro"]
    return -(-cost * (10_000 + price["markup_bps"]) // 10_000)


def price_text(price: dict[str, Any]) -> str:
    """The price list entry of a machine, with the EigenOrbit fee included."""
    markup = 1 + Decimal(price["markup_bps"]) / 10_000
    task, shot = (
        (price[key] * markup / 1_000_000).normalize()
        for key in ("task_fee_usd_micro", "per_shot_usd_micro")
    )
    if not task and not shot:
        return "no Router charge; the vendor bills your own account"
    return f"${task:f} per job + ${shot:f} per shot"


def _shot_range(device: dict[str, Any]) -> tuple[int, int]:
    method = next(m for m in device["methods"] if m["method"] == METHOD)
    return method["min_shots"], method["max_shots"]


def _same_request(run: sqlite3.Row, device: str, shots: int, price_usd: str) -> bool:
    try:
        price = Decimal(price_usd.strip().removeprefix("$")) * 1_000_000
    except ArithmeticError:
        return False
    return (device, shots, price) == (run["device"], run["shots"], run["price"])


def _expired(run: sqlite3.Row) -> bool:
    return time.time() - run["created"] > VALID_SECONDS


def _checked_id(job_id: str) -> str:
    """The ID goes into a URL, so only a UUID may pass."""
    try:
        return str(uuid.UUID(job_id))
    except ValueError:
        raise ToolError("This is not a job ID. `run_job` returns one.") from None


class Jobs:
    """Everything the tools do with EigenOrbit Router.

    Every failure is a `ToolError` that says what to do next.
    """

    def __init__(self, settings: Settings):
        self._settings = settings
        self._runs = Runs(settings.state_file)
        try:
            # The connection does not depend on the device: every request names its own.
            config = RouterConfig(
                device="braket/sv1",
                api_key=settings.api_key,
                base_url=settings.base_url,
                request_timeout_seconds=15,
            )
        except ValueError as error:
            raise SystemExit(f"{names.URL}: {error}") from None
        self._router = RouterHttpClient(config)
        self._terms_notice: str | None = None
        http = self._router._client_for(settings.base_url)
        http.event_hooks["response"].append(self._keep_terms_notice)

    # What the tools call

    def list_devices(self) -> dict[str, Any]:
        devices = []
        for device in self._catalogue().values():
            low, high = _shot_range(device)
            devices.append(
                {
                    "device": outside(device["id"]),
                    "name": outside(device["name"]),
                    "qubits": device["qubits"],
                    "status": outside(device["status"]),
                    "open_now": device["available_now"],
                    "hours_utc": [
                        outside(f"{w['day']} {w['start_utc'][:5]}-{w['end_utc'][:5]}")
                        for w in device["availability_windows"]
                    ],
                    "min_shots": low,
                    "max_shots": high,
                    "price": price_text(device["price"]),
                }
            )
        return {
            "devices": devices,
            "pricing": "The price depends on the shots. It does not depend on the circuit.",
            "limits": self._limits(),
            "free": "`simulate` runs up to 22 qubits on this computer at no cost",
        }

    def estimate(self, spec: CircuitSpec, device: str, shots: int) -> dict[str, Any]:
        listed = self._checked_device(spec, device, shots)
        out = {"device": device, "shots": shots, "qubits": spec.n_qubits}
        if self._settings.api_key is None:
            price = total_price(listed["price"], shots)
            no_key = f"No API key: the person must set {names.API_KEY} for this server."
            return out | {
                "price_usd": usd(price),
                "limits": self._limits(),
                "can_run": False,
                "reason": " ".join(filter(None, [no_key, self._not_allowed(price)])),
            }
        body = {
            "device": device,
            "method": METHOD,
            "shots": shots,
            "circuit_spec": circuit_spec_to_json(spec),
            "observables": observables_to_json(all_z(spec.n_qubits)),
            "weights": [],
            "inputs": [],
        }
        with self._tool_errors():
            price, refusal, balance = self._quote(body)
            out["price_usd"] = usd(price)
            if price:  # the Router does not look the balance up for a free job
                out["balance_usd"] = usd(balance)
            out["limits"] = self._limits()
            if self._terms_notice:
                out["router_notice"] = self._terms_notice
            reason = refusal or self._not_allowed(price)
            if not reason and self._runs.spent() + price > self._settings.max_per_day:
                reason = self._over_daily_limit(price)
            if reason:
                return out | {"can_run": False, "reason": reason}
            confirmation = self._runs.add(
                device=device, shots=shots, price=price, body=body
            )
        return out | {
            "can_run": True,
            "confirmation": confirmation,
            "valid_for_minutes": VALID_SECONDS // 60,
            "next": "Ask the person. After their yes, call `run_job` with these exact "
            "values.",
        }

    def question(
        self, confirmation: str, device: str, shots: int, price_usd: str
    ) -> str | None:
        """What to ask the person before this run, or None when nothing would be sent.

        Whatever is wrong with the request is left to `run`, which refuses it. A run that
        is reserved was approved already: this is a retry.
        """
        if self._settings.api_key is None:
            return None
        try:
            run = self._runs.find(confirmation)
        except RecordError:
            return None
        if (
            run is None
            or run["reserved"] is not None
            or _expired(run)
            or not _same_request(run, device, shots, price_usd)
        ):
            return None
        circuit = json.loads(run["body"])["circuit_spec"]
        return (
            f"Run a circuit of {circuit['n_qubits']} qubits and {len(circuit['gates'])} "
            f"gates on {run['device']} with {run['shots']} shots for "
            f"${usd(run['price'])}?"
        )

    def run(
        self,
        confirmation: str,
        device: str,
        shots: int,
        price_usd: str,
        *,
        approved: bool,
    ) -> dict[str, Any]:
        self._need_key()
        with self._tool_errors():
            run = self._runs.find(confirmation)
            if run is not None and not run["job_id"]:
                self._check_request(run, device, shots, price_usd)
                if run["reserved"] is None:
                    self._check_first_submit(run, approved)
                try:
                    run = self._runs.reserve(confirmation, self._settings.max_per_day)
                except OverDailyLimit:
                    raise ToolError(self._over_daily_limit(run["price"])) from None
        if run is None:
            raise ToolError(f"This confirmation is not known. {AGAIN}")
        job_id = run["job_id"] or self._submit(run)
        return {
            "job_id": job_id,
            "device": run["device"],
            "shots": run["shots"],
            "price_usd": usd(run["price"]),
            "job_page": self._page(f"jobs/{job_id}"),
            "next": "Call `get_job` with this job_id. A real machine can take minutes or "
            "hours.",
        }

    def get(self, job_id: str, wait_seconds: int) -> dict[str, Any]:
        job_id = _checked_id(job_id)
        self._need_key()
        with self._tool_errors(f"Job {job_id}"):
            try:
                job = self._router.wait(job_id, timeout_seconds=wait_seconds)
            except RouterError as error:
                if error.code != "poll_timeout":
                    raise
                job = self._router.get_job(job_id)
            out = self._describe(job, job_id)
            if job.get("status") != "completed":
                return out
            if job.get("method") != METHOD:
                return out | {"note": "This job has no counts. See it on `job_page`."}
            payload = self._router.get_result(job_id)
            result = payload.get("result")
            counts = decode_result(
                payload,
                method=METHOD,
                n_qubits=result.get("n_qubits") if isinstance(result, dict) else None,
                n_observables=0,
                job_id=job_id,
            )
        return out | top_counts(counts)

    def cancel(self, job_id: str) -> dict[str, Any]:
        job_id = _checked_id(job_id)
        self._need_key()
        with self._tool_errors(f"Job {job_id}"):
            return self._describe(self._router.cancel(job_id), job_id)

    # The steps of a paid run

    def _check_request(
        self, run: sqlite3.Row, device: str, shots: int, price_usd: str
    ) -> None:
        if _same_request(run, device, shots, price_usd):
            return
        self._runs.void(run["confirmation"])
        values = f"{run['device']}, {run['shots']} shots, ${usd(run['price'])}"
        if run["reserved"] is not None:
            raise ToolError(f"Repeat the exact values of the estimate: {values}.")
        raise ToolError(
            f"This is not what was estimated ({values}), so nothing ran. {AGAIN}"
        )

    def _check_first_submit(self, run: sqlite3.Row, approved: bool) -> None:
        if _expired(run):
            self._runs.void(run["confirmation"])
            raise ToolError(f"This confirmation has expired. {AGAIN}")
        if not approved:
            self._runs.void(run["confirmation"])
            raise ToolError("The person did not approve this job, so nothing ran.")
        if reason := self._not_allowed(run["price"]):
            raise ToolError(reason)
        price, refusal, _ = self._quote(json.loads(run["body"]))
        if price != run["price"]:
            self._runs.void(run["confirmation"])
            raise ToolError(f"The price has changed to ${usd(price)}. {AGAIN}")
        if refusal:
            raise ToolError(refusal)

    def _submit(self, run: sqlite3.Row) -> str:
        """Submit a reserved run and return its job ID."""
        confirmation = run["confirmation"]
        unclear = (
            "There is no clear answer, and the job may exist. Call `run_job` again with "
            f"the same confirmation {confirmation} and the same values: it finds that job "
            f"instead of paying for a second one. All jobs are at {self._page('jobs')}. "
            "The reason"
        )
        try:
            job = self._router.submit(
                json.loads(run["body"]), idempotency_key=run["idempotency_key"]
            )
            job_id = str(uuid.UUID(job.get("id")))
        except RouterError as error:
            if error.code in NO_JOB:
                # If this fails, the amount stays reserved, which is the safe side.
                with suppress(RecordError):
                    self._runs.release(confirmation)
                raise self._router_error(
                    error, "Nothing ran. EigenOrbit Router refused"
                ) from None
            raise self._router_error(error, unclear) from None
        except (TypeError, ValueError, AttributeError):
            raise ToolError(f"{unclear}: the answer has no job ID.") from None
        # The amount is reserved already, and the person needs the job ID.
        with suppress(RecordError):
            self._runs.submitted(confirmation, job_id)
        held = job.get("estimate_usd_micro")
        if type(held) is not int or held > run["price"]:
            # The price rose between the last estimate and the submit.
            self._cancel_too_expensive(job_id, run["price"])
        return job_id

    def _cancel_too_expensive(self, job_id: str, approved_price: int) -> None:
        try:
            self._router.cancel(job_id)
            outcome = "It is being cancelled"
        except RouterError as error:
            outcome = f"It could not be cancelled ({outside(error.code, 64)})"
        raise ToolError(
            f"Job {job_id} costs more than the approved ${usd(approved_price)}. "
            f"{outcome}. Check it with `get_job` or at {self._page(f'jobs/{job_id}')}"
        )

    # The Router

    def _catalogue(self) -> dict[str, dict[str, Any]]:
        """The machines that run circuits at a price that is known before the run."""
        try:
            response = httpx.get(
                f"{self._settings.base_url}/v1/devices",
                headers={"User-Agent": f"eigenorbit-router-mcp/{__version__}"},
                timeout=15,
            )
            response.raise_for_status()
            return {
                device["id"]: device
                for device in response.json()["devices"]
                if device["price"]["pricing_model"] == "task_plus_shot"
                and any(m["method"] == METHOD for m in device["methods"])
            }
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            raise ToolError(
                "The device list of EigenOrbit Router cannot be read "
                f"({type(error).__name__}). Try again in a minute. `simulate` works "
                "without it."
            ) from None

    def _checked_device(
        self, spec: CircuitSpec, device: str, shots: int
    ) -> dict[str, Any]:
        """The catalogue entry of `device`, once the circuit and the shots fit it."""
        listed = self._catalogue().get(device)
        if listed is None:
            raise ToolError(
                f"There is no device {outside(device, 64)!r} here. `list_devices` shows "
                "the ones that can be used. Machines priced by the minute are left out, "
                "because their charge can exceed the estimate."
            )
        low, high = _shot_range(listed)
        if not low <= shots <= high:
            raise ToolError(f"{device} takes {low} to {high} shots.")
        if spec.n_qubits > listed["qubits"]:
            raise ToolError(
                f"The circuit has {spec.n_qubits} qubits and {device} has "
                f"{listed['qubits']}."
            )
        supported = RouterBackend(
            RouterConfig(device=device)
        ).capabilities.supported_gates
        if unknown := {gate.name for gate in spec.gates} - set(supported):
            raise ToolError(
                f"{device} does not run these gates: {', '.join(sorted(unknown))}."
            )
        return listed

    def _quote(self, body: dict[str, Any]) -> tuple[int, str | None, int]:
        """The price, why the Router would refuse the job now or None, and the balance."""
        answer = self._router.estimate(body)
        price, balance = (
            answer.get("estimate_usd_micro"),
            answer.get("available_usd_micro"),
        )
        if type(price) is not int or type(balance) is not int or price < 0:
            raise RouterError("invalid_response", "the estimate has no price")
        code = answer.get("would_reject_reason")
        if not code:
            return price, None, balance
        refusal = f"The Router would refuse this job now: {outside(code, 64)}."
        return price, refusal + self._how_to_fix(code), balance

    def _describe(self, job: dict[str, Any], job_id: str) -> dict[str, Any]:
        """The job for the assistant. A settled cost also updates the daily limit."""
        out = {
            "job_id": job_id,
            "status": outside(job.get("status"), 32),
            "device": outside(job.get("device"), 64),
            "shots": job.get("shots"),
            "price_usd": usd(job.get("estimate_usd_micro") or 0),
            "job_page": self._page(f"jobs/{job_id}"),
        }
        cost = job.get("actual_cost_usd_micro")
        if type(cost) is int:
            out["cost_usd"] = usd(cost)
            # If this fails, the estimate keeps counting, which is the safe side.
            with suppress(RecordError):
                self._runs.settled(job_id, cost)
        if job.get("ibm_usage_seconds") is not None:
            out["ibm_usage_seconds"] = job["ibm_usage_seconds"]
        if error := job.get("error"):
            out["error_code"] = outside(error.get("code"), 64)
            out["outside_text"] = outside(error.get("message"))
        return out

    def _keep_terms_notice(self, response: httpx.Response) -> None:
        """Keep the Router's sentence about new terms: the client only logs it."""
        notice = response.headers.get(TERMS_NOTICE_HEADER)
        self._terms_notice = outside(notice, 500) if notice else None

    # The limits, and what to say

    def _limits(self) -> dict[str, str]:
        return {
            "max_usd_per_job": usd(self._settings.max_per_job),
            "max_usd_per_24_hours": usd(self._settings.max_per_day),
            "set_by": f"the person, in the settings of this MCP server: {names.PER_JOB} "
            f"and {names.PER_DAY}",
        }

    def _not_allowed(self, price: int) -> str | None:
        """Why the settings forbid a job at this price, or None."""
        if price == 0 and not self._settings.allow_ibm:
            return (
                "The Router charges nothing for this machine, but the vendor bills the "
                "person's own account for the time, and this server cannot see or limit "
                f"that. The person can allow it with {names.ALLOW_IBM}=1."
            )
        if price > self._settings.max_per_job:
            return (
                f"${usd(price)} is over the limit of ${usd(self._settings.max_per_job)} "
                f"per job. Only the person can change it, with {names.PER_JOB}."
            )
        return None

    def _over_daily_limit(self, price: int) -> str:
        return (
            f"${usd(price)} does not fit in the limit of "
            f"${usd(self._settings.max_per_day)} per 24 hours, of which "
            f"${usd(self._runs.spent())} is used. Only the person can change it, with "
            f"{names.PER_DAY}."
        )

    def _need_key(self) -> None:
        if self._settings.api_key is None:
            raise ToolError(
                f"No API key: the person must set {names.API_KEY} for this server."
            )

    def _page(self, path: str) -> str:
        return f"{self._settings.base_url}/{path}?{UTM}"

    def _how_to_fix(self, code: str) -> str:
        if code not in FIX_PAGE:
            return ""
        return f" The person can fix it at {self._page(FIX_PAGE[code])}"

    def _router_error(self, error: RouterError, before: str) -> ToolError:
        return ToolError(
            f"{before}: {outside(error.code, 64)}.{self._how_to_fix(error.code)} "
            f"outside_text: {outside(error.message)!r}"
        )

    @contextmanager
    def _tool_errors(self, before: str = "EigenOrbit Router refused") -> Iterator[None]:
        try:
            yield
        except RouterError as error:
            raise self._router_error(error, before) from None
        except RecordError as error:
            raise ToolError(
                "The spending record cannot be used, so nothing was run. The person can "
                f"repair or delete this file: {outside(error)}"
            ) from None
