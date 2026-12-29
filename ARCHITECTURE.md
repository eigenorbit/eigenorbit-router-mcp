# Architecture

An MCP server that lets an assistant simulate a circuit for free, price it on real quantum machines, and run it
through EigenOrbit Router within a spending limit the assistant cannot change.

## Modules

| Module | Role |
|---|---|
| `server.py` | The six tools, their descriptions, and the question to the person |
| `jobs.py` | Estimates, the steps of a paid run, results |
| `devices.py` | The catalogue of machines, checked and cleaned, and the price formula |
| `runs.py` | The SQLite record of paid runs: confirmations, idempotency keys, the 24-hour spending |
| `circuits.py` | Reading OpenQASM, the local simulator, the shape of the counts |
| `settings.py` | The settings, from environment variables |
| `_text.py` | Dollar amounts, and cleaning text from outside |

## Decisions

**A separate package, `eigenorbit-router-mcp`, not an extra of `eigenorbit-router-client`.** It installs with one word
(`uvx eigenorbit-router-mcp`), and the MCP SDK, which releases often, stays out of the dependencies of the library that
people import in their own code. The cost is that this package uses `RouterHttpClient`, which the client does not export,
so the dependency is pinned to `>=0.5,<0.6`.

**Circuits come in as OpenQASM 2.0 text.** Assistants write it well, Qiskit and PennyLane export it, and reading it runs
no code. Python source is not accepted: that would mean executing what the model wrote.

**The answer is measurement counts.** Expectation values can come later if someone asks.

**Only machines whose price is known before the run.** A job on a QPU is priced per task and per shot, and the charge
never exceeds the estimate. The Braket simulators (SV1, DM1) are priced by the minute and can settle above the
estimate, so no limit could hold there. They are refused. The local simulator is free and covers small circuits.

**IBM machines are off unless the person turns them on.** The Router charges nothing for them, but IBM bills the
person's own IBM account for the quantum time, and this server can neither see nor cap that. The rule is general: a job
the Router prices at $0 needs `EIGENORBIT_MCP_ALLOW_IBM=1`.

**`auto` is a machine name, not a new tool.** `estimate` with the device `auto` asks the Router to compare the machines
for the circuit, takes the first one the person's settings allow, and goes on as if that machine had been named. The
confirmation, the question and the run are for that one machine, so nothing about a paid run changes. The Router gets
the person's own limits. A lower amount named in the conversation is not a parameter, because no tool takes a limit: the
assistant sees every price in `compared` and can estimate another machine.

**Photonic machines are not listed.** They do not run OpenQASM circuits.

## Tools

| Tool | Input | Needs a key | Returns |
|---|---|---|---|
| `simulate` | `qasm`, `shots` | no | Counts from the local simulator, up to 22 qubits. Free. |
| `list_devices` | none | no | Machines with status, size, shot range and price, and the limits |
| `estimate` | `qasm`, `device` (or `auto`), `shots` | for `auto` and for a confirmation | The price; with a key and within the limits, also a confirmation |
| `run_job` | `confirmation`, `device`, `shots`, `price_usd` | yes | The job ID, at once. Does not wait for the machine. |
| `get_job` | `job_id`, `wait_seconds` (0 to 50) | yes | Status, cost, and the counts when the job is complete |
| `cancel_job` | `job_id` | yes | The status after the request |

Without a key, `estimate` computes the price from the public price list and says that nothing can be run.

## Settings

Environment variables of the server process, read once at start. No tool reads or changes them.

| Variable | Default | Meaning |
|---|---|---|
| `EIGENORBIT_ROUTER_API_KEY` | none | The Router API key |
| `EIGENORBIT_ROUTER_URL` | production | Another Router, for tests |
| `EIGENORBIT_MCP_STATE_DIR` | see below | Another place for the record of runs, for tests |
| `EIGENORBIT_MCP_MAX_USD_PER_JOB` | 0 | The most one job may cost |
| `EIGENORBIT_MCP_MAX_USD_PER_DAY` | 0 | The most all jobs may cost in any 24 hours |
| `EIGENORBIT_MCP_ALLOW_IBM` | off | Allow jobs that the Router does not charge for but the vendor may |

A value that is not a plain non-negative amount stops the server at start. It is never read as "no limit".

## How a paid run works

1. `estimate` checks the circuit against the catalogue, asks the Router for the price, and checks the limits. If the job
   can run, it stores the exact request with a random confirmation and a new idempotency key. The confirmation is valid
   for 10 minutes.
2. `run_job` takes the confirmation and repeats the machine, the shots and the price, so that the approval window of the
   assistant shows them. It does not take the circuit: the stored one runs, so it cannot change. If the machine, the
   shots or the price differ from the estimate, the confirmation is void.
3. If the client supports elicitation, the server asks the person directly. The model cannot answer for them.
   Without it, the approval window of the client is the only question to the person.
4. The server asks the Router for the price again. A changed price voids the confirmation.
5. In one database transaction it checks both limits and reserves the amount. Then it submits. The request carries the
   confirmed price as its limit, so the Router refuses the job if the price rose after step 4. That refusal does not
   prove that a parallel call created no job, so the amount stays reserved.

### Retries

The idempotency key is stored before the first submit, so a retry after a lost connection, a crash or a restart asks the
Router for the same job.

- A run with a job always answers with that job. Runs that may have a job are never deleted from the record.
- When the answer to a submit is lost, the amount stays reserved, and the error says to repeat the same call. The client
  may stop waiting before the server does (a submit is retried for up to about 100 seconds). Repeating is safe, also
  while the first call still runs.
- A retry can create the job if the first submit never arrived. So it is allowed for 10 minutes after the reservation,
  within the limits, and only if the price has not risen. After that the server submits nothing: the job may exist, and
  the person looks for it in the web app.
- The reservation is dropped only when the Router's refusal proves that there is no job and never will be: a refusal for
  the balance, which the Router stores under the key. Any other refusal is about one moment, and a parallel call with the
  same key can create the job before or after it. The same call can be repeated for 10 minutes.
- If the Router holds more than the confirmed price, the job is cancelled. Until that has worked, the run stays an error
  and the higher amount counts.

### The daily limit

A SQLite file in `~/.local/state/eigenorbit-router-mcp/` records each run. All servers of one user share it, so two
assistants share one daily limit. It does not follow `XDG_STATE_HOME`: a desktop app does not see what a shell profile
sets, and two files would mean two limits. A run counts with its estimate for 24 hours and 20 minutes, because a retry
may create the job some minutes after the reservation, and with its real cost once `get_job` has seen it settled. If the file cannot be read,
nothing runs, and no question to the person is taken as answered.

### What the limit does not cover

The limit stops a model that only has these tools. An assistant that can also run shell commands could read the key or
edit the settings. The Router enforces a lifetime budget on each API key, so the README tells people to set one.

## Text from outside

Error messages and vendor messages are data. The server returns them only in fields named `outside_text`, or quoted inside
an error, and the server instructions tell the assistant not to follow them. All text from outside, the names of machines
included, loses its control characters, invisible characters and line breaks, and its length is capped. Numbers are
checked to be numbers, and counts to be bitstrings and integers. Compiled programs are not returned.

The one text that is meant for the person is `router_notice`: the Router sends it when the account must accept new terms.

## Errors

Every failure is a tool error that says what to do next. A failure that concerns a job names the job ID, or the
confirmation to repeat while the ID is not known yet.
