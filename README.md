# eigenorbit-router-mcp

[![PyPI](https://img.shields.io/pypi/v/eigenorbit-router-mcp)](https://pypi.org/project/eigenorbit-router-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/eigenorbit-router-mcp)](https://pypi.org/project/eigenorbit-router-mcp/)
[![CI](https://github.com/eigenorbit/eigenorbit-router-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eigenorbit/eigenorbit-router-mcp/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/LICENSE)

**Run quantum circuits from your AI assistant.**

eigenorbit-router-mcp is an [MCP](https://modelcontextprotocol.io) server by
[EigenOrbit](https://eigenorbit.com/?utm_source=github&utm_medium=readme&utm_campaign=router-mcp).
It gives an assistant such as Claude, Cursor or VS Code a free quantum simulator
and access to real quantum computers from IQM, Rigetti, IonQ, AQT and IBM through
[EigenOrbit Router](https://router.eigenorbit.com/?utm_source=github&utm_medium=readme&utm_campaign=router-mcp).

You ask in plain words:

> Run this circuit on IQM, but spend no more than $5.

The assistant finds the machine, shows the price, asks you, runs the job and brings
back the counts. The spending limit is yours: the assistant cannot change it.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It downloads
the server the first time your assistant starts it.

**Claude Code**

```bash
claude mcp add eigenorbit-router -- uvx eigenorbit-router-mcp
```

**Claude Desktop, Cursor and other clients**

Add this to the MCP settings of the client: `claude_desktop_config.json` for Claude
Desktop, `~/.cursor/mcp.json` for Cursor.

```json
{
  "mcpServers": {
    "eigenorbit-router": {
      "command": "uvx",
      "args": ["eigenorbit-router-mcp"]
    }
  }
}
```

**VS Code**

Add this to `.vscode/mcp.json`:

```json
{
  "servers": {
    "eigenorbit-router": {
      "command": "uvx",
      "args": ["eigenorbit-router-mcp"]
    }
  }
}
```

If the client cannot find `uvx`, write its full path, which `which uvx` prints.

## Try it

Simulating a circuit and asking for a price are free and need no account:

> Make a 3-qubit GHZ circuit and simulate it with 1000 shots. What would it cost on
> IQM Garnet?

You get about 500 times `000` and 500 times `111`, and the price of 1000 shots on
IQM Garnet.

## Run on a quantum computer

Name a machine, or let the Router choose:

> Run this circuit on the best machine within my limits.

The Router compares the machines for your circuit and picks the one most likely to
succeed; of nearly equal ones, the cheapest. You see which one, its price and how the others compare before you say yes. The
expected success is an estimate from the error rates the vendors publish, and real
results are usually worse. Comparing needs an API key.

Paid jobs are off until you turn them on:

1. Create an API key on the
   [Keys page](https://router.eigenorbit.com/keys?utm_source=github&utm_medium=readme&utm_campaign=router-mcp)
   of EigenOrbit Router and set a budget on it. Add funds on the
   [Balance page](https://router.eigenorbit.com/balance?utm_source=github&utm_medium=readme&utm_campaign=router-mcp).
2. Give the server the key and your limits, and restart the assistant.

In Claude Code:

```bash
claude mcp remove eigenorbit-router
claude mcp add eigenorbit-router \
  -e EIGENORBIT_ROUTER_API_KEY="$EIGENORBIT_ROUTER_API_KEY" \
  -e EIGENORBIT_MCP_MAX_USD_PER_JOB=5 \
  -e EIGENORBIT_MCP_MAX_USD_PER_DAY=10 \
  -- uvx eigenorbit-router-mcp
```

In the other clients, add the same variables as `"env": {...}` next to `"args"`.

| Variable | Default | Meaning |
|---|---|---|
| `EIGENORBIT_ROUTER_API_KEY` | none | Your EigenOrbit Router API key |
| `EIGENORBIT_MCP_MAX_USD_PER_JOB` | 0 | The most one job may cost, in US dollars |
| `EIGENORBIT_MCP_MAX_USD_PER_DAY` | 0 | The most all jobs may cost in any 24 hours |
| `EIGENORBIT_MCP_ALLOW_IBM` | off | `1` allows IBM machines. The Router charges nothing for them, but IBM bills your own IBM account, and the limits above do not cover that. |

## Tools

| Tool | What it does | Cost |
|---|---|---|
| `simulate` | Runs a circuit of up to 22 qubits on your computer | free |
| `list_devices` | Lists the quantum computers with status, size and price | free |
| `estimate` | Prices a circuit on a machine, or picks the best one, and returns a confirmation | free |
| `run_job` | Runs an estimated job | **paid** |
| `get_job` | Returns the status, the cost and the counts | free |
| `cancel_job` | Asks to cancel a job | free |

The tools take OpenQASM 2.0, and the assistant translates other formats to it. In
every result, qubit 0 is the leftmost bit; Qiskit writes it rightmost.

## How your money is protected

- **The limits are yours.** They are settings of the server, and no tool changes them.
- **Nothing runs without a price.** A run needs a confirmation from an estimate. It
  must start within 10 minutes, and only with that circuit, machine, number of shots
  and price.
- **You are asked.** If your assistant supports questions from MCP servers, the
  server asks you directly before it pays. Otherwise the approval window of the
  assistant shows the machine, the shots and the price, so do not let `run_job` run
  without asking.
- **A retry never pays twice**, even after a lost connection or a restart. When it is
  too late to find out by itself whether a job exists, the server runs nothing and
  sends you to your list of jobs.
- **The price is known before the run.** Cloud simulators priced by the minute are
  left out, because they can cost more than the estimate.

An assistant that can also run commands on your computer could read the key or change
these settings. The budget on the API key holds in that case too, because EigenOrbit
Router enforces it.

## What leaves your computer

`simulate` sends nothing. Without a key, `estimate` only downloads the public price
list. With a key, `estimate` and `run_job` send the circuit to EigenOrbit Router. The
record of your runs (machine, shots, price, job ID) stays in
`~/.local/state/eigenorbit-router-mcp/`. A circuit is erased from it once its job exists, and one that never ran goes when you ask
for another estimate more than 10 minutes later.

## Support

Write to support@eigenorbit.com about a job, a charge or your account, and include the
job ID. Report bugs and ideas in the
[issues](https://github.com/eigenorbit/eigenorbit-router-mcp/issues), and a
vulnerability [privately](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/SECURITY.md).

## Contributing

[CONTRIBUTING.md](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/CONTRIBUTING.md)
has the setup and the rules.
[ARCHITECTURE.md](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/ARCHITECTURE.md)
explains the design.

## License

eigenorbit-router-mcp is licensed under the
[Apache License 2.0](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/LICENSE).
