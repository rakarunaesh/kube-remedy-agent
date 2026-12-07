# Attribution

## sre-skills (CC BY 4.0)

Two files are adapted from [prakhar-mathur4/sre-skills](https://github.com/prakhar-mathur4/sre-skills),
Copyright (c) 2026 prakhar-mathur4, licensed under
[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/):

| Our file | Original | Changes |
| --- | --- | --- |
| `src/core/prompts/postmortem_template.md` | `assets/postmortem-template.md` | Added attribution notice only |
| `src/evals/postmortem_review_checklist.md` | `assets/postmortem-review-checklist.md` | Added attribution notice only |

The original author does not endorse this project. The upstream material is itself based on
Google's *Site Reliability Engineering* (2016) and *The Site Reliability Workbook* (2018); see the
upstream NOTICE file.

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

