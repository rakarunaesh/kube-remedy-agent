"""Log forensics: pure-code signature matching over container logs. No model, no cluster, no network.

The signature catalog and the line parser are adapted from the `k8s_forensics` package of the Google ADK
reference project (see docs/ATTRIBUTION.md). Here they only produce EVIDENCE (matched lines with line
numbers); the model still decides the cause, and the claim check still verifies what it says.
"""

from core.forensics.analyzer import Finding, analyze_logs, format_findings

__all__ = ["Finding", "analyze_logs", "format_findings"]
