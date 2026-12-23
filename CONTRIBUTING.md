# Contributing to eigenorbit-router-mcp

Thanks for your interest in contributing. Read [ARCHITECTURE.md](ARCHITECTURE.md) first:
it says what each module does and why a paid run takes the steps it takes.

## Local setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.12, 3.13 or 3.14. The pre-commit
hooks run under `python3.13`.

```bash
uv sync
uv run pre-commit install
```

## Checks

```bash
uv run pytest
uv run pre-commit run --all-files
```

No test reaches the network or costs money. `tests/fake_router.py` is a small router on a
local socket, so the tests cover the real HTTP client, lost connections included.

To try your copy in an assistant, connect it with this command instead of `uvx
eigenorbit-router-mcp`:

```bash
uv run --directory /path/to/your/checkout eigenorbit-router-mcp
```

## Rules

- **A change to a paid run needs a test that fails without it.** The limits, the
  confirmation, the retries and the lost answers are what people trust this server with.
- **No tool takes a limit, and no tool changes a setting.** The model must not be able to
  talk its way past them.
- **When in doubt, do not spend.** An unreadable setting stops the server. An unreadable
  record stops the run. An unclear answer keeps the amount reserved.
- **Text from outside is data.** It goes through `outside()`.
- Keep the list of tools short: an assistant reads all of them in every conversation.
- Default to no comments. Add one when the reason is not obvious from the code.

## Continuous integration

Every pull request to `main` runs two workflows: `lint` (the pre-commit hooks) and `ci`
(the tests on Linux, macOS and Windows, and the built wheel in a clean environment). Once
a week `latest-deps` tests the newest versions of the dependencies and opens an issue when
they break something.

The workflows pin every action to a full commit SHA, with the version in a comment, and
every checkout sets `persist-credentials: false`. `tests/test_workflows.py` fails when a
workflow breaks either rule. Dependabot opens the pull requests that move a SHA.

## Commit messages and releases

`main` is squash-merged, so the title of a pull request becomes the commit. Write it as a
[Conventional Commit](https://www.conventionalcommits.org/): it decides the next version.

| Prefix | Bump |
|---|---|
| `feat: ...` | minor |
| `fix: ...`, `perf: ...` | patch |
| `docs: ...`, `refactor: ...`, `chore: ...`, `ci: ...` | none |

While the version is 0.x, a breaking change (`feat!: ...`) raises the minor version too.
Nothing raises it to 1.0.0 by itself: that takes a change of `major_on_zero` in
`pyproject.toml`.

Merging never publishes a version. A maintainer cuts a release on purpose: Actions →
**release** → **Run workflow** on `main`. It tests the tree again, then
python-semantic-release bumps the version, updates `CHANGELOG.md`, tags `vX.Y.Z` and
creates the GitHub release. The wheel and the sdist go to PyPI through Trusted Publishing,
after a maintainer approves the `pypi` environment. Tick **prerelease** for a release
candidate, or choose **bump** to raise the minor or the patch version whatever the commits
say.
