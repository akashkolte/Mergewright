# Docs: where to find what

Start with the question you have. Open the file next to it.

| I want to know… | Open |
|---|---|
| How Mergewright works today (graph, tools, limits, security) | [architecture.md](architecture.md) |
| What the full system should become (scope, priorities, phases) | [design/spec.md](design/spec.md) |
| The build order, one line per step | [plans/agenda.md](plans/agenda.md) |
| What we built in a phase, and why | [plans/](plans/) (one file per phase) |
| How to run the GitHub issue → pull request demo | [guides/github-demo.md](guides/github-demo.md) |
| The final demo papers: compliance matrix, failure budget, slides | [demo/](demo/) |
| The course report and poster | [course/](course/) |

## Folders

- `architecture.md`: the code as it is now (graph, tools, limits, memory, security).
- `design/`: `spec.md` is the target design (the source of truth for scope).
- `plans/`: how we built it, in order. `agenda.md` lists every step. `phase-0-spikes.md`, `phase-1.md`, `phase-2.html` and `phase-2-prs.md` hold each phase's decisions and results.
- `guides/`: step-by-step how-to pages.
- `demo/`: the final demo hand-ins: `compliance_matrix.md`, `failure-budget.md`, `demo_slides.md` (slide content), `demo_slides.pdf`, and `guide-and-gaps.md` (out of date, history only).
- `course/`: CSE 510 hand-ins. `report.md` is the final report, `poster/` the demo-day poster.

Eval numbers are not in this folder. Each eval run has its own folder in [`../results/`](../results/README.md).
