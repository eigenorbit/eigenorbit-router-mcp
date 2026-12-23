import asyncio
import sqlite3
from contextlib import closing, contextmanager

import pytest
from mcp import Client

from eigenorbit_router_mcp.server import create_server
from eigenorbit_router_mcp.settings import Settings
from fake_router import FakeRouter


BELL = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[2];
creg c[2];
h q[0];
cx q[0],q[1];
measure q -> c;
"""
GARNET = "braket/iqm_garnet"
KEY = "eo_test_" + "A" * 43


class ToolFailed(Exception):
    pass


class Assistant:
    """What an assistant can do with the server: list the tools and call them."""

    def __init__(self, server, elicitation_callback=None):
        self.server = server
        self.elicitation_callback = elicitation_callback

    def _run(self, action):
        async def go():
            async with Client(
                self.server, elicitation_callback=self.elicitation_callback
            ) as client:
                return await action(client)

        return asyncio.run(go())

    def tools(self):
        return self._run(lambda client: client.list_tools()).tools

    def call(self, name, **arguments):
        result = self._run(lambda client: client.call_tool(name, arguments))
        if result.is_error:
            raise ToolFailed(result.content[0].text)
        return result.structured_content


@pytest.fixture
def router():
    with FakeRouter(KEY) as fake:
        yield fake


@pytest.fixture
def assistant(tmp_path, router, monkeypatch):
    """Build an assistant; each call is a new server process over the same state file."""
    from eigenorbit_router_client import _client

    monkeypatch.setattr(_client, "_sleep", lambda seconds: None)

    def make(*, api_key=KEY, per_job="5", per_day="20", allow_ibm=False, elicit=None):
        env = {
            "EIGENORBIT_ROUTER_URL": router.url,
            "EIGENORBIT_MCP_MAX_USD_PER_JOB": per_job,
            "EIGENORBIT_MCP_MAX_USD_PER_DAY": per_day,
            "EIGENORBIT_MCP_ALLOW_IBM": "1" if allow_ibm else "",
            "EIGENORBIT_MCP_STATE_DIR": str(tmp_path),
        }
        if api_key:
            env["EIGENORBIT_ROUTER_API_KEY"] = api_key
        return Assistant(create_server(Settings.from_env(env)), elicit)

    return make


def estimate(a, *, qasm=BELL, device=GARNET, shots=10):
    return a.call("estimate", qasm=qasm, device=device, shots=shots)


def run(a, quote, **changed):
    keys = ("confirmation", "device", "shots", "price_usd")
    return a.call("run_job", **{key: quote[key] for key in keys} | changed)


@contextmanager
def record(tmp_path):
    """The record of the runs, closed again: Windows does not delete an open file."""
    path = tmp_path / "runs.db"
    with closing(sqlite3.connect(path)) as db, db:
        yield db


def age(tmp_path, hours):
    """Move every stored run back in time."""
    with record(tmp_path) as db:
        db.execute(
            "UPDATE runs SET created = created - ?, reserved = reserved - ?",
            [hours * 3600] * 2,
        )


def answering(answers, seen):
    async def callback(context, params):
        seen.append(params.message)
        return answers.pop(0)

    return callback
