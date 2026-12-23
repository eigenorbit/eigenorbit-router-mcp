# eigenorbit-router-mcp

[![CI](https://github.com/eigenorbit/eigenorbit-router-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/eigenorbit/eigenorbit-router-mcp/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/eigenorbit/eigenorbit-router-mcp/blob/main/LICENSE)

**Run quantum circuits from an AI assistant: free on your computer, or on real quantum machines within a spending limit
that you set.**

This is a local [MCP](https://modelcontextprotocol.io) server. You write in your assistant: "run this circuit on IQM,
but spend no more than $5". The assistant finds the machine, shows the price, asks you, runs the job through
[EigenOrbit Router](https://router.eigenorbit.com/?utm_source=github&utm_medium=readme&utm_campaign=router-mcp), and
brings back the counts.

## Connect it

You need [uv](https://docs.astral.sh/uv/). The package is not on PyPI yet, so clone this repository and use its path
below.

Claude Code:

```bash
claude mcp add eigenorbit-router -- uv run --directory /path/to/eigenorbit-router-mcp eigenorbit-router-mcp
```

Claude Desktop (`claude_desktop_config.json`), Cursor (`~/.cursor/mcp.json`) and most other clients:

```json
{
  "mcpServers": {
    "eigenorbit-router": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/eigenorbit-router-mcp", "eigenorbit-router-mcp"]
    }
  }
}
```

If the client does not find `uv`, write its full path (`which uv`).

## Try it for free

No account and no key are needed for this:

> Make a 3-qubit GHZ circuit and simulate it with 1000 shots. Then tell me what the same job costs on IQM Garnet.

The circuit runs on your computer. The answer is about 500 times `000` and 500 times `111`, and a price of $2.10 for
1000 shots on Garnet. Nothing is sent to a quantum machine.

## Run on a real machine

Paid jobs are off until you turn them on.

1. Create an API key on the
   [Keys page](https://router.eigenorbit.com/keys?utm_source=github&utm_medium=readme&utm_campaign=router-mcp), and
   **set a budget on it**. The Router enforces that budget whatever happens on your computer.
2. Set the key and your limits in the settings of the server, and restart the assistant. In Claude Code, first remove
   the free setup with `claude mcp remove eigenorbit-router`:

```bash
claude mcp add eigenorbit-router \
  -e EIGENORBIT_ROUTER_API_KEY="$EIGENORBIT_ROUTER_API_KEY" \
  -e EIGENORBIT_MCP_MAX_USD_PER_JOB=5 \
  -e EIGENORBIT_MCP_MAX_USD_PER_DAY=10 \
  -- uv run --directory /path/to/eigenorbit-router-mcp eigenorbit-router-mcp
```

| Variable | Default | Meaning |
|---|---|---|
| `EIGENORBIT_ROUTER_API_KEY` | none | Your Router API key |
| `EIGENORBIT_MCP_MAX_USD_PER_JOB` | 0 | The most one job may cost |
| `EIGENORBIT_MCP_MAX_USD_PER_DAY` | 0 | The most all jobs may cost in any 24 hours |
| `EIGENORBIT_MCP_ALLOW_IBM` | off | `1` allows IBM machines. The Router charges nothing for them, but IBM bills your own IBM account, and these limits do not cover that. |

## Tools

| Tool | What it does | Cost |
|---|---|---|
| `simulate` | Runs a circuit on this computer, up to 22 qubits | free |
| `list_devices` | Lists the real machines with status, size and price | free |
| `estimate` | Prices a circuit on a machine and returns a confirmation | free |
| `run_job` | Runs an estimated job | **paid** |
| `get_job` | Returns the status, the cost and the counts | free |
| `cancel_job` | Asks to cancel a job | free |

Circuits are OpenQASM 2.0. From Qiskit, use `qiskit.qasm2.dumps(circuit)`. In every result, qubit 0 is the leftmost
bit; Qiskit writes it rightmost.

## How your money is protected

- The limits are settings of the server. No tool can read a new one from the conversation.
- A paid run needs a confirmation from an estimate. It works for 10 minutes and only for that circuit, machine, number
  of shots and price.
- If your assistant supports questions from MCP servers, the server asks you directly before it pays. If not, the
  approval window of the assistant shows the machine, the shots and the price. Do not set `run_job` to run without
  asking.
- A retry never pays twice, also after a lost connection or a restart.
- Only machines with a fixed price are offered. The cloud simulators priced by the minute are left out, because their
  charge can exceed the estimate.

**What this does not cover.** An assistant that can also run commands on your computer could read the key or change the
settings. The budget on the API key is the limit that holds in that case.

## Data

`simulate` sends nothing. `list_devices`, and `estimate` without a key, only download the public device list. With a
key, `estimate` and `run_job` send the circuit to EigenOrbit Router. A record of your runs is kept in
`~/.local/state/eigenorbit-router-mcp/runs.db`. The circuit is removed from it once the job exists.

## Support

For a question about a job, a charge or your account, write to support@eigenorbit.com with the job ID. For a bug or an
idea, open an [issue](https://github.com/eigenorbit/eigenorbit-router-mcp/issues). Report a vulnerability
[privately](SECURITY.md).

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) has the setup, the checks and the rules. [ARCHITECTURE.md](ARCHITECTURE.md) explains
the design.

## License

Apache License 2.0. See [LICENSE](LICENSE).
