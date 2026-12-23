"""The GitHub workflows keep the rules that protect a release.

The workflows are read as text, so the tests need no YAML parser.
"""

import re
import tomllib
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
assert WORKFLOWS, "no workflow found: the tests below would pass without a check"

every_workflow = pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)


@every_workflow
def test_every_action_is_pinned_to_a_commit(workflow):
    # A tag or a branch can move, and then the release jobs run other code with
    # the release token and with `id-token: write`.
    for ref in re.findall(r"uses:\s*([^\s#]+)", workflow.read_text(encoding="utf-8")):
        if not ref.startswith("./"):
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), ref


@every_workflow
def test_no_checkout_keeps_its_credentials(workflow):
    text = workflow.read_text(encoding="utf-8")
    assert text.count("actions/checkout@") == text.count("persist-credentials: false")


def test_the_release_token_is_scoped_and_minted_after_the_install():
    (release,) = (
        w.read_text(encoding="utf-8") for w in WORKFLOWS if w.name == "release.yml"
    )
    job = release[release.index("\n  release:") : release.index("\n  pypi:")]
    # The dependencies are installed before a token that can write exists.
    assert job.index("uv sync") < job.index("actions/create-github-app-token@")
    # Without `permission-*` the token carries every permission of the app.
    assert re.findall(r"permission-([\w-]+): (\w+)", job) == [("contents", "write")]
    # GITHUB_TOKEN only reads in this job: the app token does every write.
    assert re.findall(r"^    permissions:\n((?:      .+\n)+)", job, re.M) == [
        "      contents: read\n"
    ]


def test_no_release_can_become_1_0_0_by_itself():
    # 1.0.0 is a decision, not the result of a commit message or of a click.
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    release = settings["tool"]["semantic_release"]
    assert release["allow_zero_version"] is True
    assert release["major_on_zero"] is False
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8"
    )
    assert re.search(r"options: \[(.+)\]", workflow)[1] == "auto, minor, patch"
    assert "--major" not in workflow
