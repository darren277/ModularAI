# ModularAI handoff · 15 December 2026

## Resume here

Conversational working memory and contextual attention now support the
acceptance dialogue below. See [usage and verification](../README.md#conversational-working-memory).
The workspace owns conversation_turns, revision checks, atomic submission,
replay and episode aggregation in services/workspace/conversations.py.
The sibling linguistic service owns English resolution in dialogue.py and
comprehend.py. The optional conversation_id scopes focus within a workspace.
Use expected_revision for stale client detection. Retry a pending turn with
its identical body. The latest focus includes a single previous distinct topic. There is no time expiry.

Conversation, cycle and semantic smoke tests passed on 15 December 2026.
Recreating both APIs preserved revision 7 and an outstanding budget question.

**Next milestone** — Run the [first integrated trial](architecture-status.md#first-integrated-trial--15-december-2026).
Keep its status table current. Run conversation_smoke.py without arguments
inside linguistic for the fresh two-machine scenario. The language adapter
uses attention.py for explicit switches, linked corrections and ambiguity.
A focused reply restores an incident without creating items. A new topic
needs its own spending limit. Full requests still use comprehend.py.
History counts the original and corrected plans and groups same-profile
corrections together. Changing machines leaves the original case on record.

The independent episode_smoke.py run confirmed that a synthetic verified
failure changed the next simulated recommendation from Alignment to Balance.
Before adding capabilities, try the manual dialogue and record any failed
turn. Defer expiry, abandoned pending turns and deployment unless blocking.

The user’s architectural goal is a persistent modular cognitive system.
Language is one faculty. The workspace coordinates attention, reasoning,
memory, goals and learning. Keep Julia tasks in Docker. Keep reusable
faculties independently callable. This is a local research prototype.

Start in PowerShell at `C:\Users\darre\projects\ModularAI` even if the
shell opened in `optimal`. Run `git status --short --branch` here and
`git -C ../linguistic status --short --branch` before editing. At handoff
the semantic work spans both working trees. Some files were staged and
others modified or untracked, including tests and design notes. Preserve
that work. A fresh clone of origin may lack local commits and edits.
The linguistic repository may require separate write permission.

## Current code map

Paths below are relative to ModularAI. Workspace Python files are under
[services/workspace](../services/workspace/).

| Area | Entry points and boundaries |
| --- | --- |
| Persistence and attention | workspace.py, worker.py, schema.sql. PostgreSQL 16 stores immutable items. The outbox and Kafka distribute candidates and selected events. Selection uses relevance, salience and goal priority. |
| Explanatory reasoning | reasoner.py, composition.py, ontology.py. The mounted ../ontological_memory package supplies asserted and inferred triples. Selected calibrated causes become a noisy-OR network for the Julia service at C:\Users\darre\work\amt\bayesian. |
| Action selection | decision.py, optimization.py and ../optimal. Supplied payoffs or ../forward_simulation (SimPy) estimates feed expected utility optimization. A plan recommends at most one action. No physical execution. |
| Experience | episodes.py and learning.py. A plan and a reported outcome are distinct. Only eligible verified reports update effectiveness. |
| Motivation and control | goals.py, hierarchy.py, acquisition.py, metacognition.py, executive.py, routing.py. Evidence gaps can generate subgoals. Acquisition is separately budgeted. Forecasts and reviews support opt-in shadow or adaptive control. Cross-faculty routing uses bounded rules. |
| Language | ../linguistic/app.py, comprehend.py, explain.py, interview.py. Local Qwen2.5 1.5B via llama.cpp classifies intent and selects supported phrasing. Code binds numbers, citations, entity names, constraints and profile actions. |
| Semantic recall | semantic.py, registry.py, compose.yaml. Local BGE small English v1.5 gives 384-dimensional embeddings. A separate PostgreSQL 16 pgvector cache indexes selected labels lazily. Ontology links carry supporting fact IDs. |

## Current interfaces and invariants

- Workspace at http://127.0.0.1:18080 exposes GET /capabilities, POST /items
  and GET /workspaces/{workspace_id}/items/{item_id}, /language-profiles,
  /episodes and /episodes/{plan_id} under the same workspace prefix.
- Language at http://127.0.0.1:18082/docs accepts workspace_id, request_id
  (UUID) and text. POST /comprehend previews without creating items.
  POST /ask submits a ready observation and follows deterministic IDs
  through ontology, belief and plan to a cited explanation. A pending
  response after 25 seconds can be retried with the same body. Changed
  observations need fresh IDs. POST /explain takes workspace_id and plan_id.
- POST http://127.0.0.1:18083/recall ranks concepts or profiles, expands
  a requested ontology predicate and links up to three recent episodes.
  Entity names or entity_aliases are explicit. Symptom matching tries
  exact terms first. Semantic fallback needs cosine ≥ 0.77, lead ≥ 0.04
  and ontology support. These are provisional English maintenance heuristics.
- Selected constraint.v1 language profiles supply actions, costs, payoffs,
  effect and leak. Selected fact.v1 triples provide calibration. Current
  limits include 32 profiles, 64 ontology facts and 8 causes per network.
  A workspace scopes causal facts by effect. A conversation ID alone will
  not isolate incompatible causal models. Use trusted local networks.

## Original implementation checklist

1. Add optional conversation identity to the language request. Preserve
   existing stateless callers. Keep canonical conversation state in the
   workspace PostgreSQL database, keyed by workspace and conversation.
   Use an additive migration and a revision or equivalent concurrency check.
2. Retain bounded structured focus with provenance. Track current entity,
   effect, profile reference, budget, outstanding clarification, salient
   observation and plan IDs. Give explicit new information priority over
   compatible recent context. Clarify ambiguity, stale references and topic
   changes. Avoid carrying a budget to a different entity by accident.
3. Resolve budget-only follow-ups into a fresh observation. Preserve the
   previous plan and expose inherited fields with source turn IDs. Keep
   preview free of conversation writes. Deduplicate by request ID before
   resolving mutable state. Handle pending work and simultaneous turns.
4. Answer history questions from matching episodes. Separate hypothetical
   replanning from independent incidents. Count reported outcomes separately
   and cite IDs. A history question should not initiate a new investigation.
5. Test isolation, restart persistence, stale turns, replay, clarification,
   topic switches, and regressions. Update both READMEs and this checkpoint.

### Acceptance dialogue

Use the synthetic Machine 42 profile created by cycle_smoke.py.

- “Machine 42 is shaking. We have a budget of $100. What should we investigate first?”
  Existing result is Check alignment, expected net 169.10.
- “What if we only have $50?” Desired result is Check balance, expected
  net 65.77. The explicit second budget overrides the first.
- “Have we encountered this problem before?” Return cited records for
  the focused entity and effect. Do not invent a count or claim success
  without outcome evidence.
- In another conversation, the same budget-only follow-up should clarify.

## Local verification

At handoff all six providers reported available. The synthetic workspace
`language-e7e25b36-35ca-4247-b360-f2bff521680a` had one profile. Its
[shaking decision trace](http://127.0.0.1:18080/workspaces/language-e7e25b36-35ca-4247-b360-f2bff521680a/episodes/0f1b5a50-29bf-5d1a-96c1-f80eb54e2719)
is local and depends on the persistent volumes. The semantic and language
smoke suites passed before this checkpoint. Smoke tests add synthetic rows.

~~~powershell
Set-Location C:\Users\darre\projects\ModularAI
docker compose --profile simulation --profile language --profile semantic ps
Invoke-RestMethod http://127.0.0.1:18080/capabilities
~~~

For a rebuild, the local images bayesian-inference:local and
forward-simulation:local must exist. See the [README](../README.md)
for their build commands. Keep named volumes. After schema changes
rebuild the workspace image and run the migration before dependent workers.

~~~powershell
docker compose build api
docker compose run --rm migrate
docker compose --profile simulation --profile language --profile semantic up -d --build
docker compose --profile semantic exec -T semantic python semantic_smoke.py
docker compose --profile language exec -T linguistic python cycle_smoke.py
~~~

Use the language workspace printed by cycle_smoke.py for a fresh demo.
The semantic smoke workspace intentionally ends with ambiguous profiles.
See [architecture status](architecture-status.md) and [metacognition](metacognition.md)
for other open areas, including procedural memory, broader planning and
strategy evaluation. The Kubernetes chart currently covers Kafka.

### Trial entry points

Run python chat.py from ModularAI. The default workspace contains Machine 42
and Press B on the local volumes. See README for commands. The sibling
PycharmProjects/local_mcp_server registers three tools in main.py from
tools/modular_ai.py. Live FastMCP dispatch passed for all three services.
Collect examples of unexpected human phrasing before broadening the grammar.
