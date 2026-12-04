# Agent working rules

## Portfolio-wide agent delivery contract (2026-12-04)

Canonical policy: https://github.com/StreetDesignStudio/streetdesignstudio.github.io/blob/main/docs/quality/agent-orchestration.md . Preserve all pre-existing requirements.

1. **Preflight:** read current HEAD, source/generator, tests, open related PRs and issues, latest CI and active workers before editing. Confirm this repo's authority. One file writer at a time; isolate independent workers in branches.
2. **Complete slices:** convert major requests into bounded user tasks with written acceptance criteria, plus durable backlog for remaining authorized scope. Finish existing failing/near-finished work before unrelated redesigns. Do not claim a partial slice satisfies everything.
3. **Orchestrate truthfully:** one accountable lead, bounded delegated files and input SHAs, named tests and stop condition. Delegate only when real tools exist; mechanical tasks to lighter resources, independent high-capability QA for high-risk work where available. No fabricated agents or tests.
4. **Verify outcomes:** record `implemented`, `checked`, `committed`, `pr`, `merged`, `deployed`, `verified`, `blocked` separately. Each check must say PASS/FAIL/BLOCKED/NOT RUN, exact environment and evidence. A code commit is not a published site; a format-valid DWG is not a working AutoCAD dynamic block; a picture is not verified geometry.
5. **Safety and anti-loop:** max two identical failed retries without new evidence, then record exact blocker and recovery. No guesswork for source standards, engineering geometry, map coordinates, numerical answers or screenshots. No destructive reset/force push, suppressed test, fake build artifact, leaking secret, unauthorized proprietary/public code transfer.
6. **Handoff:** update an existing GitHub issue/PR for multi-step work: user job, acceptance, baseline SHA, file owners, commit/PR, tests and their results, exact release state, open risks and first executable next step. Resume it before planning another round. Instruction files are soft rules; CI/rulesets protect branches only when actually configured.

## Repository-specific controls

Canonical supporting geospatial snapshot repo. Preserve original sources, provenance/edition/date, license, CRS, units, geometry type, feature counts and reproducible build. No invented geocodes, no mixing observed/inferred data. Test schema against SDS consumer, spatial joins and representative map layer render.
