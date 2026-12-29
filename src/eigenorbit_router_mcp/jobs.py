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

from . import settings as names
from ._text import outside, usd
from .circuits import top_counts
from .devices import AUTO, METHOD, Machine, catalogue, compared
from .runs import VALID_SECONDS, OverDailyLimit, RecordError, Runs
from .settings import Settings


UTM = "utm_source=eigenorbit-router-mcp&utm_medium=mcp"

# Refusals of a submit that prove there is no job under its idempotency key: the Router
# promises never to give them to the retry of a job that exists. It does not promise that
# for the device, the rate limit and the API key, so those refusals say nothing about an
# earlier attempt whose answer was lost. Nor does `price_limit_exceeded`: the Router checks
# the price before it looks the key up for the last time, so a parallel call can win.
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


def _same_request(run: sqlite3.Row, device: str, shots: int, price_usd: str) -> bool:
    try:
        price = Decimal(price_usd.strip().removeprefix("$")) * 1_000_000
    except ArithmeticError:
        return False
    return (device, shots, price) == (run["device"], run["shots"], run["price"])


def _job(spec: CircuitSpec, shots: int) -> dict[str, Any]:
    """The request of a job, without its machine."""
    return {
        "method": METHOD,
        "shots": shots,
        "circuit_spec": circuit_spec_to_json(spec),
        "observables": observables_to_json(all_z(spec.n_qubits)),
        "weights": [],
        "inputs": [],
    }


def _billed_by_vendor(device: str, price: int) -> bool:
    """By the vendor as well as by the price: one wrong price must not open IBM."""
    return price == 0 or device.startswith("ibm/")


def _older_than_valid(moment: float) -> bool:
    return time.time() - moment > VALID_SECONDS


def _amount(value: Any) -> int | None:
    return value if type(value) is int else None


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
        machines = catalogue(self._settings.base_url).values()
        return {
            "devices": [machine.describe() for machine in machines],
            "pricing": "The price depends on the shots. It does not depend on the circuit.",
            "limits": self._limits(),
            "free": "`simulate` runs up to 22 qubits on this computer at no cost",
        }

    def estimate(self, spec: CircuitSpec, device: str, shots: int) -> dict[str, Any]:
        out: dict[str, Any] = {"device": device, "shots": shots, "qubits": spec.n_qubits}
        if device == AUTO:
            picked, out["compared"] = self._compare(spec, shots)
            if picked is None:
                return out | {
                    "limits": self._limits(),
                    "can_run": False,
                    "reason": "No machine can run this circuit now within the limits: "
                    "`compared` says why for each.",
                }
            out["device"] = device = picked
        machine = self._checked_machine(spec, device, shots)
        if self._settings.api_key is None:
            price = machine.price(shots)
            no_key = f"No API key: the person must set {names.API_KEY} for this server."
            return out | {
                "price_usd": usd(price),
                "limits": self._limits(),
                "can_run": False,
                "reason": " ".join(
                    filter(None, [no_key, self._not_allowed(device, price)])
                ),
            }
        body = {"device": device, **_job(spec, shots)}
        with self._tool_errors():
            price, refusal, balance = self._quote(body)
            out["price_usd"] = usd(price)
            if price:  # the Router does not look the balance up for a free job
                out["balance_usd"] = usd(balance)
            out["limits"] = self._limits()
            if self._terms_notice:
                out["router_notice"] = self._terms_notice
            reason = refusal or self._not_allowed(device, price)
            if not reason and self._runs.spent() + price > self._settings.max_per_day:
                reason = self._over_daily_limit(price)
            if reason:
                return out | {"can_run": False, "reason": reason}
            # The Router refuses the job itself if its price has risen by then.
            confirmation = self._runs.add(
                device=device,
                shots=shots,
                price=price,
                body=body | {"max_usd_micro": price},
            )
        if bill := self._vendor_bill(device, price):
            out["not_in_the_price"] = bill.strip()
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
        with self._tool_errors():  # no record, no question: then nothing may run
            run = self._runs.find(confirmation)
        if (
            run is None
            or run["reserved"] is not None
            or _older_than_valid(run["created"])
            or not _same_request(run, device, shots, price_usd)
        ):
            return None
        circuit = json.loads(run["body"])["circuit_spec"]
        return (
            f"Run a circuit of {circuit['n_qubits']} qubits and {len(circuit['gates'])} "
            f"gates on {run['device']} with {run['shots']} shots for "
            f"${usd(run['price'])}?{self._vendor_bill(run['device'], run['price'])}"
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
                else:
                    self._check_retry(run)
                try:
                    run = self._runs.reserve(confirmation, self._settings.max_per_day)
                except OverDailyLimit:
                    raise ToolError(self._over_daily_limit(run["price"])) from None
        if run is None:
            raise ToolError(f"This confirmation is not known. {AGAIN}")
        job_id = run["job_id"]
        if job_id is None:
            job_id = self._submit(run)
        elif run["charge"] > run["price"]:
            self._cancel_too_expensive(job_id, run["price"])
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
        if _older_than_valid(run["created"]):
            self._runs.void(run["confirmation"])
            raise ToolError(f"This confirmation has expired. {AGAIN}")
        if not approved:
            self._runs.void(run["confirmation"])
            raise ToolError("The person did not approve this job, so nothing ran.")
        if reason := self._not_allowed(run["device"], run["price"]):
            raise ToolError(reason)
        body = json.loads(run["body"])
        if "max_usd_micro" not in body:  # estimated by an older version of this server
            self._runs.void(run["confirmation"])
            raise ToolError(f"This confirmation is out of date. {AGAIN}")
        price, refusal, _ = self._quote(body)
        if price != run["price"]:
            self._runs.void(run["confirmation"])
            raise ToolError(f"The price has changed to ${usd(price)}. {AGAIN}")
        if refusal:
            raise ToolError(refusal)

    def _check_retry(self, run: sqlite3.Row) -> None:
        """Check a run whose submit got no clear answer.

        The same submit finds its job, or creates it if there is none. So it must still
        be what the person approved, and a refusal must not say that there is no job.
        """
        look = (
            f"The job may exist: look for it at {self._page('jobs')} before you estimate "
            "it again."
        )
        if _older_than_valid(run["reserved"]):
            raise ToolError(f"It is too late to repeat this run. {look}")
        if reason := self._not_allowed(run["device"], run["price"]):
            raise ToolError(f"{reason} {look}")
        if "max_usd_micro" not in json.loads(run["body"]):
            raise ToolError(
                f"An older version of this server began this run, so it is not repeated. {look}"
            )
        if self._runs.spent() > self._settings.max_per_day:  # this run is in it already
            raise ToolError(f"{self._over_daily_limit(run['price'])} {look}")
        with self._tool_errors(self._unclear(run)):
            price, _, _ = self._quote(json.loads(run["body"]))
        if price > run["price"]:
            raise ToolError(f"The price has risen to ${usd(price)}. {look}")

    def _unclear(self, run: sqlite3.Row) -> str:
        return (
            "There is no clear answer, and the job may exist. Call `run_job` again within "
            f"10 minutes with the same confirmation {run['confirmation']} and the same "
            "values: it finds that job instead of paying for a second one. All jobs are "
            f"at {self._page('jobs')}. The reason"
        )

    def _submit(self, run: sqlite3.Row) -> str:
        """Submit a reserved run and return its job ID."""
        try:
            job = self._router.submit(
                json.loads(run["body"]), idempotency_key=run["idempotency_key"]
            )
            job_id = str(uuid.UUID(job.get("id")))
        except RouterError as error:
            if error.code in NO_JOB:
                # If this fails, the amount stays reserved, which is the safe side.
                with suppress(RecordError):
                    self._runs.release(run["confirmation"])
                raise self._router_error(
                    error, "Nothing ran. EigenOrbit Router refused", AGAIN
                ) from None
            with suppress(RecordError):
                self._runs.keep(run)
            raise self._router_error(error, self._unclear(run)) from None
        except Exception as error:
            # Whatever went wrong, the job may exist, and the person must hear that.
            with suppress(RecordError):
                self._runs.keep(run)
            raise ToolError(f"{self._unclear(run)}: {type(error).__name__}.") from None
        held = _amount(job.get("estimate_usd_micro"))
        if held is None:
            held = run["price"] + 1  # unknown, so not what the person approved
        # The amount is reserved already, and the person needs the job ID.
        with suppress(RecordError):
            self._runs.submitted(run, job_id, held)
        if held > run["price"]:
            # The price rose between the last estimate and the submit.
            self._cancel_too_expensive(job_id, run["price"])
        return job_id

    def _cancel_too_expensive(self, job_id: str, approved_price: int) -> None:
        try:
            self._router.cancel(job_id)
            outcome = "It is being cancelled"
        except Exception as error:  # whatever went wrong, name the job
            reason = getattr(error, "code", None) or type(error).__name__
            outcome = f"It could not be cancelled ({outside(reason, 64)})"
        raise ToolError(
            f"Job {job_id} costs more than the approved ${usd(approved_price)}. "
            f"{outcome}. Check it with `get_job` or at {self._page(f'jobs/{job_id}')}"
        )

    # The Router

    def _compare(
        self, spec: CircuitSpec, shots: int
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """The best machine the limits allow, or None, and how all of them compare."""
        if self._settings.api_key is None:
            raise ToolError(
                "Comparing the machines needs an API key: the person must set "
                f"{names.API_KEY} for this server. Without it, name a `device` from "
                "`list_devices`."
            )
        with self._tool_errors():
            left = self._settings.max_per_day - self._runs.spent()
            answer = self._router.recommend(
                _job(spec, shots)
                | {"max_usd_micro": max(0, min(self._settings.max_per_job, left))}
            )
            machines = compared(answer)
        for machine in machines:
            if machine.left_out is None and machine.price is not None:
                machine.left_out = self._not_allowed(machine.id, machine.price)
        picked = next((m.id for m in machines if m.left_out is None), None)
        return picked, [machine.describe() for machine in machines]

    def _checked_machine(self, spec: CircuitSpec, device: str, shots: int) -> Machine:
        """The machine `device`, once the circuit and the shots fit it."""
        machine = catalogue(self._settings.base_url).get(device)
        if machine is None:
            raise ToolError(
                f"There is no device {outside(device, 64)!r} here. `list_devices` shows "
                "the ones that can be used. Machines priced by the minute are left out, "
                "because their charge can exceed the estimate."
            )
        if not machine.min_shots <= shots <= machine.max_shots:
            raise ToolError(
                f"{device} takes {machine.min_shots} to {machine.max_shots} shots."
            )
        if spec.n_qubits > machine.qubits:
            raise ToolError(
                f"The circuit has {spec.n_qubits} qubits and {device} has "
                f"{machine.qubits}."
            )
        supported = RouterBackend(
            RouterConfig(device=device)
        ).capabilities.supported_gates
        if unknown := {gate.name for gate in spec.gates} - set(supported):
            raise ToolError(
                f"{device} does not run these gates: {', '.join(sorted(unknown))}."
            )
        return machine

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
        out: dict[str, Any] = {
            "job_id": job_id,
            "status": outside(job.get("status"), 32),
            "device": outside(job.get("device"), 64),
            "shots": _amount(job.get("shots")),
            "job_page": self._page(f"jobs/{job_id}"),
        }
        price = _amount(job.get("estimate_usd_micro"))
        if price is not None:
            out["price_usd"] = usd(price)
        cost = _amount(job.get("actual_cost_usd_micro"))
        if cost is not None:
            out["cost_usd"] = usd(cost)
            # If this fails, the estimate keeps counting, which is the safe side.
            with suppress(RecordError):
                self._runs.settled(job_id, cost)
        if type(usage := job.get("ibm_usage_seconds")) in (int, float):
            out["ibm_usage_seconds"] = usage
        if isinstance(error := job.get("error"), dict):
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

    @staticmethod
    def _vendor_bill(device: str, price: int) -> str:
        """What to add to the price of a machine that the vendor bills."""
        if not _billed_by_vendor(device, price):
            return ""
        return (
            " The vendor bills your own account for the machine time. That is not in this "
            "price, and your limits do not cover it."
        )

    def _not_allowed(self, device: str, price: int) -> str | None:
        """Why the settings forbid a job on this machine at this price, or None."""
        if _billed_by_vendor(device, price) and not self._settings.allow_ibm:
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

    def _router_error(
        self, error: RouterError, before: str, after: str = ""
    ) -> ToolError:
        parts = [
            f"{before}: {outside(error.code, 64)}.{self._how_to_fix(error.code)}",
            after,
            f"outside_text: {outside(error.message)!r}",
        ]
        return ToolError(" ".join(filter(None, parts)))

    @contextmanager
    def _tool_errors(self, before: str = "EigenOrbit Router refused") -> Iterator[None]:
        try:
            yield
        except RouterError as error:
            raise self._router_error(error, before) from None
        except httpx.RequestError as error:
            raise ToolError(f"{before}: {type(error).__name__}. Try again.") from None
        except RecordError as error:
            raise ToolError(
                "The spending record cannot be used, so nothing was run. The person can "
                f"repair or delete this file: {outside(error)}"
            ) from None
