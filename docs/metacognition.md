# Metacognition in ModularAI

Design and first implementation based on Pina Tarricone's *Taxonomy of Metacognition* cognitive tool. The local archive is the reference. Figure numbers and assertion numbers below refer to its HTML pages. The software interpretation and evaluation plan are proposals for ModularAI.

## Implementation boundary

The first monitor implements prospective forecasting and advisory review
for information_gain.v1, adaptive.v1 and corroborate.v1. The software taxonomy contains 21 selected
concepts. GET /metacognition/taxonomy navigates inferred part-of links.
The review endpoint and live test are documented in the [README](../README.md#advisory-metacognition).
The acquisition planner can opt into [executive regulation](../README.md#executive-regulation).

## What should the system know about its own reasoning?

The taxonomy separates knowledge of cognition from regulation of cognition. It also distinguishes the person, the task and the strategy. For a software system, a useful analogue of the person is a particular module or configuration with a documented performance history. This analogy makes no claim about subjective experience.

| Source in the archive | Question for ModularAI | Existing evidence | Proposed addition |
| --- | --- | --- | --- |
| Figure 10.1, declarative knowledge, assertions 9.7-9.14 | What can this module do, and where does it fail? | registry.py discovers available models and limits | Record measured strengths and limitations by version and task |
| Figure 10.2, procedural knowledge, 9.19-9.26 | How do we execute a strategy? | reasoner.py and hierarchy.py link workers and retries | Identify each strategy, its prerequisites, expected outputs and stopping rule |
| Figure 10.3, conditional knowledge, 9.27-9.31 | When does that strategy fit this task? | composition.py assumes independent causes and triggers | Record which assumptions were checked, unsupported or unknown |
| Figure 10.4, executive regulation, 9.34-9.38 | Should the system continue, switch or stop? | goals.py prioritizes work and acquisition.py spends a budget | Separate observed evidence, evaluative judgment and proposed control action |
| Figures 10.5 and 9.8, experiences and judgments, 9.45-9.48 and 9.55-9.56 | How difficult did we expect this to be? What happened? | episodes.py compares forecast and reported utility | Preserve prospective estimates before execution and evaluate them against independently observed outcomes |

## First experiment: did a lookup resolve the question?

The acquisition planner already estimates the chance of retrieving a calibration. Its gain calculation assumes that a hit resolves the relevant uncertainty. Test that assumption before changing the planner.

1. Before lookup, save the workspace, goal and child IDs, source offer, strategy version, task context, predicted hit probability, predicted cost and intended question. Keep these immutable.
2. After lookup, record whether the provider returned data, whether the fact passed selection, whether it supported the child's completion and whether the retry produced a belief. Follow item IDs and supporting references. A different fact may have completed the goal.
3. Track correctness separately. A belief is an output. Correctness needs independent verification. Without it, mark correctness unknown. A successful intervention alone does not verify every causal inference.
4. Emit a review linked to the supporting items. Initially the review is advisory and cannot spend budget, trigger another review or modify source rankings.

For example, a source may return a calibration that conflicts with another selected fact. Record a hit for availability, flag the contradiction, and leave correctness undecided. A suitable next step is to request independent adjudication. Retrying the same immutable record adds no information.

## Evaluation and safeguards

- Compare predicted hit probability with the binary hit using mean squared error (Brier score). Show sample counts and compare with the existing baseline on later observations.
- Measure attributable child completions per hit and spend per attributable completion. Report unresolved, paused and cancelled cases separately. Keep pending work distinct from failure.
- Do not report expected information gain as realized information gain. Measuring the latter needs comparable before and after distributions over the same hypotheses.
- Historical choices bias which sources have outcomes. Compare strategies on matched replay cases with known outcomes before enabling control. Keep source availability, evidence usefulness and factual correctness separate.
- Scope each review to a workspace and strategy version. Deduplicate by attempt ID. Preserve the original budget, cancellation and one-retry limits.

## Local reading guide

Start in TaxonomyOfMetacognition/Diagrams/finalconceptualframeworkofmetacognition1420.png for the hierarchy and Diagrams/ConceptualFWM_1420_729.jpg for cross-links. Read diag10_1.html through diag10_5.html for the five design questions, and diag9_8.html for judgments. Epistemic.html is a bibliography for further work on justification. The archive is not required at runtime.

## Executive regulation

Figure 10.4 informs the separation between advisory reviews and control.
Only the acquisition worker acts on a policy. Reviews cannot initiate work.

For each provider and cause, the planner uses up to 100 recent attributed
calibration hits in the workspace, pooling effects and strategy versions.
Count retries producing a belief as supported and blocked or conflicting
retries as unsupported. Pending retries are excluded. Misses already
influence the availability estimate.

Until `min_reviews` (default 2), the weight is 1. Then multiply expected
gain by (1 + supported) / (1 + counted). Fewer than half supported triggers
a warning. With `on_warning` (default), a warned offer needs a second
provider for the same cause. Other providers can still compete alone.
Use `always` to require pairs or `never` to allow only single offers
while retaining the discount.

Pair score equals hypothesis entropy times both availability probabilities
times the lower weight. This assumes independent availability, which
distinct provider names cannot guarantee. Discard options below
`min_gain_per_cost` (default 0). The optimizer maximizes total score
within the remaining budget, choosing at most one option per gap per round.

Both lookups cost budget. Exact agreement on prior and strength produces
one fact with both sources. Both attempts can receive credit. A missing
response leaves the other hit unconfirmed. Disagreement withholds both
results and calls for adjudication. The score estimates usefulness for
producing a belief. Independent evidence is still needed to assess truth.
