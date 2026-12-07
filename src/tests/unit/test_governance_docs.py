"""docs/GOVERNANCE.md describes enforced controls, so it must not drift from the code it describes."""

import re
from pathlib import Path

import yaml

from mcp_server.k8s.server import TOOL_NAMES

ROOT = Path(__file__).parents[3]
DOC = (ROOT / "docs" / "GOVERNANCE.md").read_text()
POLICY = yaml.safe_load((ROOT / "src" / "gateway" / "policy.yaml").read_text())


def documented_tools():
    block = DOC.split("<!-- tools:start -->")[1].split("<!-- tools:end -->")[0]
    return re.findall(r"^\| `([a-z_]+)` \|", block, flags=re.MULTILINE)


def test_the_documented_read_tools_are_exactly_what_the_policy_allows():
    allowed = set(POLICY["identities"]["kubeops-agent"]["allow"])
    docs = documented_tools()
    assert len(docs) == len(set(docs)), "a tool is listed twice"
    assert set(docs) == allowed, (
        f"only in doc: {sorted(set(docs) - allowed)}; only in policy: {sorted(allowed - set(docs))}"
    )


def test_the_documented_tools_are_exactly_the_tools_the_server_registers():
    assert set(documented_tools()) == set(TOOL_NAMES)


def test_the_never_allow_list_in_the_doc_matches_the_policy():
    for tool in POLICY["never_allow"]:
        assert f"`{tool}`" in DOC, f"{tool} is never allowed but the document does not say so"


def test_every_repo_path_the_document_names_exists():
    missing = []
    for ref in set(re.findall(r"`((?:src|deploy|docs|\.github)/[^`\s]+)`", DOC)):
        if any(c in ref for c in "{}*<>"):  # patterns and placeholders, not a single file
            continue
        if not (ROOT / ref.rstrip("/")).exists():
            missing.append(ref)
    assert missing == [], f"paths named in GOVERNANCE.md that do not exist: {missing}"


def test_every_control_label_used_is_defined():
    assert {"Enforced", "Process", "Not built"} <= set(
        re.findall(r"\*\*(Enforced|Process|Not built)\*\*", DOC)
    )


def test_the_helm_chart_policy_allows_exactly_the_same_tools_as_the_source_policy():
    # The chart builds the gateway ConfigMap from values.yaml, a separate copy. If it lags, a deployed
    # gateway denies tools that the code and the docs say exist.
    chart = yaml.safe_load((ROOT / "deploy" / "helm" / "kubeops" / "values.yaml").read_text())
    src = POLICY["identities"]["kubeops-agent"]["allow"]
    assert sorted(chart["policy"]["identities"]["kubeops-agent"]["allow"]) == sorted(src)
    assert chart["policy"]["never_allow"] == POLICY["never_allow"]
