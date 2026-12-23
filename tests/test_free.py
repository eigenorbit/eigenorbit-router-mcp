"""What works with no key and costs nothing: simulation, the catalogue, public prices."""

import os
import subprocess
import sys

import pytest
from mcp import Client, StdioServerParameters

from conftest import BELL, ToolFailed
from eigenorbit_router_mcp.server import create_server
from eigenorbit_router_mcp.settings import Settings


def qasm(n, body):
    return f'OPENQASM 2.0;include "qelib1.inc";qreg q[{n}];{body}'


def test_simulates_a_bell_pair_without_a_key(assistant, router):
    out = assistant(api_key=None).call("simulate", qasm=BELL, shots=1000)
    assert set(out["counts"]) == {"00", "11"}
    assert sum(out["counts"].values()) == 1000
    assert out["cost_usd"] == "0.00"
    assert router.paths == []


def test_qubit_0_is_the_leftmost_bit(assistant):
    out = assistant().call("simulate", qasm=qasm(3, "x q[0];"), shots=10)
    assert out["counts"] == {"100": 10}


def test_says_when_the_bits_are_ordered_differently_from_the_source(assistant):
    source = qasm(2, "creg c[2];x q[1];measure q[1]->c[0];measure q[0]->c[1];")
    out = assistant().call("simulate", qasm=source, shots=10)
    assert "ordered differently" in out["notes"][0]


def test_shows_the_most_frequent_outcomes_and_counts_the_rest(assistant):
    out = assistant().call("simulate", qasm=qasm(8, "h q;"), shots=100_000)
    assert len(out["counts"]) == 50
    assert out["outcomes_total"] == 256
    assert list(out["counts"].values()) == sorted(out["counts"].values(), reverse=True)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("hello", "OPENQASM 2.0"),
        (qasm(1, "creg c[1];if(c==1) x q[0];"), "classical control"),
        (qasm(1, "creg c[1];measure q[0]->c[0];h q[0];"), "middle of the circuit"),
        (qasm(1, "h q[0];reset q[0];"), "middle of the circuit"),
        (qasm(23, "h q;"), "22 qubits"),
        (qasm(20, "h q;" * 1000), "too long"),
    ],
)
def test_refuses_a_circuit_it_cannot_simulate_and_says_why(assistant, source, message):
    with pytest.raises(ToolFailed, match=message):
        assistant().call("simulate", qasm=source, shots=10)


def test_lists_the_machines_that_run_circuits_without_a_key(assistant):
    out = assistant(api_key=None).call("list_devices")
    devices = {d["device"]: d for d in out["devices"]}
    assert set(devices) == {"braket/iqm_garnet", "braket/aqt_ibex_q1", "ibm/ibm_fez"}
    garnet = devices["braket/iqm_garnet"]
    assert garnet["status"] == "online"
    assert garnet["price"] == "$0.36 per job + $0.00174 per shot"
    assert garnet["max_shots"] == 20_000


def test_prices_a_job_from_the_public_list_without_a_key(assistant, router):
    out = assistant(api_key=None).call(
        "estimate", qasm=BELL, device="braket/iqm_garnet", shots=10
    )
    assert out["price_usd"] == "0.3774"
    assert out["can_run"] is False
    assert "confirmation" not in out
    assert "EIGENORBIT_ROUTER_API_KEY" in out["reason"]
    assert router.paths == ["GET /v1/devices"]


def test_without_a_key_it_also_says_where_the_limits_are_set(assistant):
    a = assistant(api_key=None, per_job="", per_day="")
    out = a.call("estimate", qasm=BELL, device="braket/iqm_garnet", shots=10)
    assert "EIGENORBIT_ROUTER_API_KEY" in out["reason"]
    assert "EIGENORBIT_MCP_MAX_USD_PER_JOB" in out["reason"]


def test_says_that_the_limits_belong_to_this_server_and_not_to_the_router(assistant):
    limits = assistant().call("list_devices")["limits"]
    assert "settings of this MCP server" in limits["set_by"]
    assert "EIGENORBIT_MCP_MAX_USD_PER_DAY" in limits["set_by"]


def test_says_that_the_price_does_not_depend_on_the_circuit(assistant):
    out = assistant().call("list_devices")
    assert "does not depend on the circuit" in out["pricing"]


def test_paid_jobs_are_off_by_default():
    settings = Settings.from_env({})
    assert settings.max_per_job == settings.max_per_day == 0
    assert settings.allow_ibm is False


@pytest.mark.parametrize("value", ["five", "-1", "nan", "inf", "1e400", "5,00"])
def test_an_unreadable_limit_stops_the_server(value):
    with pytest.raises(SystemExit, match="EIGENORBIT_MCP_MAX_USD_PER_JOB"):
        Settings.from_env({"EIGENORBIT_MCP_MAX_USD_PER_JOB": value})


def test_starts_as_a_command_over_stdio(tmp_path):
    import asyncio

    async def go():
        command = StdioServerParameters(
            command=sys.executable,
            args=["-m", "eigenorbit_router_mcp.server"],
            env={"EIGENORBIT_MCP_STATE_DIR": str(tmp_path)},
        )
        async with Client(command) as client:
            return await client.call_tool("simulate", {"qasm": BELL, "shots": 10})

    assert sum(asyncio.run(go()).structured_content["counts"].values()) == 10


def test_a_bad_setting_is_explained_on_stderr():
    run = subprocess.run(
        [sys.executable, "-m", "eigenorbit_router_mcp.server"],
        env={**os.environ, "EIGENORBIT_MCP_MAX_USD_PER_DAY": "lots"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode != 0
    assert "EIGENORBIT_MCP_MAX_USD_PER_DAY" in run.stderr
    assert "Traceback" not in run.stderr


def test_a_router_url_that_would_send_the_key_in_clear_text_stops_the_server():
    settings = Settings.from_env({"EIGENORBIT_ROUTER_URL": "http://router.example.com"})
    with pytest.raises(SystemExit, match="EIGENORBIT_ROUTER_URL"):
        create_server(settings)


@pytest.mark.parametrize(
    ("circuit", "shots", "message"),
    [
        (qasm(21, "h q;"), 10, "21 qubits"),
        (qasm(2, "h q;"), 20_001, "1 to 20000 shots"),
    ],
)
def test_refuses_what_does_not_fit_the_machine(assistant, circuit, shots, message):
    with pytest.raises(ToolFailed, match=message):
        assistant(api_key=None).call(
            "estimate", qasm=circuit, device="braket/iqm_garnet", shots=shots
        )


def test_says_so_when_the_device_list_cannot_be_read(assistant, router):
    router.devices = {"broken": {"id": "broken"}}
    with pytest.raises(ToolFailed, match="cannot be read"):
        assistant().call("list_devices")
