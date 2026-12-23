# Security policy

## Supported versions

Security fixes go into the latest release of `eigenorbit-router-mcp`. Older versions are
not patched.

## Reporting a vulnerability

Please do not report a security vulnerability in a public GitHub issue.

Report it privately instead, either through GitHub's
[private vulnerability reporting](https://github.com/eigenorbit/eigenorbit-router-mcp/security/advisories/new)
or by e-mail to **info@eigenorbit.com**. Include as much of the following as you can:

- what the issue is and what it lets an attacker do;
- the steps to reproduce it, ideally the tool calls;
- the `eigenorbit-router-mcp` and Python versions you used, and the assistant.

We will acknowledge the report, keep you informed while we work on a fix, and credit you
in the release notes unless you prefer to stay anonymous. Please keep the issue private
until a fixed release is out.

## What counts as a vulnerability

This server spends money on behalf of a person, and its input comes from a language
model. These are security issues and belong in a private report:

- a sequence of tool calls that runs a job above a limit, without a valid confirmation,
  or twice;
- a way to run a job after the person has declined it;
- the API key in the answer of a tool, in the log or in a file;
- a message from a vendor or a job that reaches the assistant outside `outside_text` or a
  quoted error, or any text from outside with hidden characters or line breaks.

An assistant that can also run commands on the same computer can read the key and change
the settings. That is a limit of any local server, not a vulnerability of this one. The
budget on the API key, which EigenOrbit Router enforces, holds in that case.
