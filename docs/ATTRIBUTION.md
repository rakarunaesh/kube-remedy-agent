# Attribution

## sre-skills (idea only)

The idea of the "misleading signal" eval scenario (`src/evals/scenarios/misleading_signal.yaml`) was
inspired by the `quota-cut-below-real-usage` case in [prakhar-mathur4/sre-skills](https://github.com/prakhar-mathur4/sre-skills)
(CC BY 4.0); the scenario itself is written from scratch for Kubernetes. The postmortem template and checklist that were once adapted
from that repository were removed together with the postmortem step.

## Google ADK reference project (`ai-agents-zero-to-hero`, no licence file found)

`src/core/forensics/` adapts the failure-signature catalog (regular expressions and the rule ids such as `K8S_OOM_001`) and the CRI/timestamp
line handling from that project's `app/k8s_forensics/` package. Our versions map every signature to our own categories and only produce
evidence; its remediation text, severity model and report builder were not used. The local copy is git-ignored and not redistributed.
**Before publishing this repository, confirm the licence of that source or replace the signatures with ones written from scratch.**

The idea of the "misleading signal" eval scenario (`src/evals/scenarios/misleading_signal.yaml`) was
inspired by the `quota-cut-below-real-usage` case in the same repository; the scenario itself is
written from scratch for Kubernetes.

## Idea-only references (no code copied)

- DevOpsCube tutorials ("Build a Kubernetes AI agent", "Kubernetes Agent Sandbox", repo `techiescamp/kubernetes-ai-projects`; no license stated): ideas only. Influenced: the stale-events lesson, the "restart would not help" policy rule, and protected namespaces.
- OpenSRE (`swapnildahiphale/OpenSRE`, Apache-2.0): ideas only, no code copied. Influenced: the healthy-control scenario, judge label design, one-fault-at-a-time eval runs, output sanitizing.

## Interview-preparation question bank (idea-only reference)
"DevOps & Cloud Interview Preparation" by DevOps Shack (`jaiswaladi246/DevOps-Cloud-Interview-Preparation-by-DevOps-Shack`),
licensed CC BY-NC-SA 4.0. We read its Kubernetes troubleshooting and production sections only to learn which
failure families and diagnostic commands matter. No text, code, diagrams or examples were copied; the scenarios
and taxonomy in `src/evals/` were written for this project. The clone is git-ignored and not redistributed.
Because of the NonCommercial and ShareAlike terms, do not copy material from it into this repository.

