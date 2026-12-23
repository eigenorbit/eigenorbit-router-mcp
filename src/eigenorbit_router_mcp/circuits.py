"""Reading a circuit, and running it on this computer."""

from __future__ import annotations

import threading
import warnings
from typing import Any

import numpy as np
from eigenkit import Circuit
from eigenkit.core.ir import CircuitSpec
from eigenkit.interop import ConversionError, from_qasm
from eigenorbit_router_client import TermsWarning
from mcp.server.mcpserver.exceptions import ToolError


MAX_LOCAL_QUBITS = 22
# Gates times amplitudes: about 30 seconds on a laptop.
MAX_LOCAL_WORK = 10**10
MAX_OUTCOMES = 50

# `warnings.catch_warnings` is process-wide, and the tools run in several threads.
_reading = threading.Lock()


def read_circuit(qasm: str) -> tuple[CircuitSpec, list[str]]:
    """Read OpenQASM 2.0 text.

    Returns:
        The circuit, and what the person should know about how it was read.

    Raises:
        ToolError: The text is not a circuit that is measured once, at the end.
    """
    with _reading, warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            spec = from_qasm(qasm)
        except ConversionError as error:
            raise ToolError(f"The circuit cannot be read: {error}") from None
    if any(gate.name in ("Measure", "Reset") for gate in spec.gates):
        raise ToolError(
            "The circuit measures or resets a qubit in the middle of the circuit. Only "
            "circuits that are measured once, at the end, can run here."
        )
    # The client warns about new terms, and it may do so in another thread right now.
    return spec, [
        str(warning.message)
        for warning in caught
        if not issubclass(warning.category, TermsWarning)
    ]


def simulate(spec: CircuitSpec, shots: int) -> dict[str, int]:
    """The counts of `shots` measurements on a noiseless simulator."""
    n_qubits = spec.n_qubits
    if n_qubits > MAX_LOCAL_QUBITS:
        raise ToolError(
            f"The circuit has {n_qubits} qubits. The local simulator takes up to "
            f"{MAX_LOCAL_QUBITS} qubits."
        )
    if len(spec.gates) * 2**n_qubits > MAX_LOCAL_WORK:
        raise ToolError(
            "The circuit is too long to simulate here. Use fewer gates or qubits."
        )
    probabilities = Circuit(spec).probabilities(np.zeros(0))
    drawn = np.random.default_rng().multinomial(
        shots, probabilities / probabilities.sum()
    )
    return {f"{i:0{n_qubits}b}": int(drawn[i]) for i in np.flatnonzero(drawn)}


def top_counts(counts: dict[str, int]) -> dict[str, Any]:
    """The most frequent outcomes, and how many there are in all."""
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return {
        "counts": dict(ordered[:MAX_OUTCOMES]),
        "outcomes_total": len(ordered),
        "bit_order": "qubit 0 is the leftmost bit",
    }
