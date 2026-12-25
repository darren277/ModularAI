# ModularAI

## Persistent workspace with Docker Compose

Run from this directory with Docker Desktop in Linux mode. Build the shared
image once before starting the stack. The API binds to 127.0.0.1:18080
(override with WORKSPACE_PORT). Kafka and PostgreSQL stay inside Compose.

~~~powershell
docker compose build api
docker compose up -d --no-build
docker compose exec -T api python smoke.py
~~~

The smoke test creates a unique synthetic workspace, checks HTTP retries,
conflicts and validation, reads a selected event from Kafka, replays it and
checks that a lower priority observation is deferred. Test rows persist.
Use docker compose down to stop while keeping the named volumes.

Open [API docs](http://127.0.0.1:18080/docs) or try this example.

~~~powershell
$base = 'http://127.0.0.1:18080'
$item = @{
    id = [guid]::NewGuid().ToString()
    workspace_id = 'demo'
    source = 'sensor'
    type = 'observation.v1'
    data = @{content = @{text = 'Excess vibration'}; relevance = 0.9; salience = 0.7}
} | ConvertTo-Json -Depth 6
Invoke-RestMethod "$base/items" -Method Post -Body $item -ContentType application/json
Invoke-RestMethod "$base/workspaces/demo/items" | ConvertTo-Json -Depth 8
~~~

POST stores an immutable event and outgoing candidate in one PostgreSQL
transaction. An identical retry returns current status. Changing the payload
under the same workspace and UUID returns 409. Use a new UUID and reference
earlier IDs in data.derived_from for revisions. data.content is an object.
Optional data.probability is independent of attention. Keep events under
512 KiB including defaults. GET returns the newest 50 items (limit up to 200).

The worker consumes candidates and direct observations with the same schema.
It stores the mean of relevance and salience (each defaults to 0.5), selects
scores at least 0.5 and retains lower scores as deferred. Selection publishes
the normalized event unchanged on the selected topic. Delivery is at least
once. Deduplicate by workspace and ID within each topic. Invalid records and
conflicting replays are logged by offset and skipped. Inspect with
docker compose logs worker. The single worker retries unsent rows after
restart. Sent outbox rows remain available for inspection.

Local development only. No authentication or automatic pruning. The Helm chart below runs a separate broker.

## Kafka on Kubernetes
The first milestone is a local Kafka bus for independently deployed cognitive
modules. The chart runs one combined KRaft broker/controller, provisions topics
after install and upgrade, and provides an isolated round-trip test.

## Run locally

Use Helm, kubectl and a running Minikube cluster with a default storage class.
If using the Docker driver, start Docker Desktop first.

~~~powershell
minikube start --keep-context
helm lint --strict charts/coordination
helm upgrade --install mai charts/coordination --kube-context minikube -n modularai --create-namespace --wait --timeout 5m
helm test mai --kube-context minikube -n modularai --logs
~~~

The test checks topic names, writes a uniquely identified event to
modularai.smoke.v1 and checks both key and value on replay. It waits for
10 seconds of consumer inactivity before finishing. CI runs this on kind.

Clients inside Kubernetes use mai-kafka.modularai.svc:9092. The advertised
address requires cluster DNS. Plaintext access is unauthenticated. Use an
isolated development cluster with synthetic data only. One broker provides
no failover. The 5 Gi claim survives Helm uninstall. The 24-hour retention
target is segment-based and does not guarantee a disk usage limit.

~~~powershell
kubectl --context minikube -n modularai get pods,pvc,events
kubectl --context minikube -n modularai logs mai-kafka-0
helm uninstall mai --kube-context minikube -n modularai
~~~

## Module contract

Use the UTF-8 workspace_id as the Kafka key and UTF-8 JSON as the value.
For example, publish this observation with key demo.

~~~json
{"id":"da277e68-5cd5-49af-96e2-53038524e473","workspace_id":"demo","source":"sensor","type":"observation.v1","data":{"content":{"text":"The meeting moved to Friday."}}}
~~~

| Topic | Intended flow |
| --- | --- |
| modularai.observations.v1 | Inputs to interested modules, including a future ontological_memory adapter |
| modularai.workspace.candidates.v1 | Module proposals to the attention coordinator |
| modularai.workspace.selected.v1 | Accepted workspace updates to subscribers |

Give each logical subscriber its own consumer group. Replicas share a group.
With one partition per topic only one replica in each group processes that
topic at a time. Ordering applies within a partition. Preserve event IDs on
retry and deduplicate by ID before applying side effects. Kafka does not
enforce this contract. The topic job creates missing topics and leaves
existing topics and their settings intact.

## Julia reasoning profile

Build the separate Julia repository once, then run these commands from ModularAI.
Adjust the checkout path for your machine.

~~~powershell
$repo = "$HOME/work/amt/bayesian"
docker build -f "$repo/Dockerfile.inference" -t bayesian-inference:local $repo
docker compose build api
docker compose --profile reasoning up -d --no-build
docker compose exec -T api python reasoning_smoke.py
~~~

GET /capabilities checks configured HTTP providers live. The base profile
reports Julia unavailable unless its container is running. Try a belief update.

~~~powershell
$base = 'http://127.0.0.1:18080'
Invoke-RestMethod "$base/capabilities"
$body = @{
    id = [guid]::NewGuid().ToString()
    workspace_id = 'example'
    source = 'experiment'
    type = 'observation.v1'
    data = @{content = @{inference = @{
        model_type = 'beta_bernoulli'
        alpha = 8
        beta = 2
        successes = 1
        failures = 1
    }}}
} | ConvertTo-Json -Depth 8
Invoke-RestMethod "$base/items" -Method Post -Body $body -ContentType application/json
~~~

Read the workspace after asynchronous processing.

~~~powershell
Invoke-RestMethod "$base/workspaces/example/items" | ConvertTo-Json -Depth 12
~~~

Only selected observations with data.content.inference request computation.
Supply the Julia model and evidence explicitly. See
[the integration test](services/workspace/reasoning_smoke.py) for both request formats.
The reasoner discovers a provider by model_type and writes a belief through
the same candidate pipeline. The belief includes the result, its parent UUID
and a stable ID per workspace and observation. Probability is the posterior
mean for Beta updates or the true marginal for a single binary query.
Multi-query results use data.content.result.posterior directly.

The independent consumer starts at the earliest retained selection on first
use. Replays can repeat computation before persistence. Invalid requests
are logged and skipped. A provider outage stalls this consumer until retry
succeeds. Check docker compose logs reasoner. Use docker compose --profile
reasoning down to stop the full stack without removing stored data.

## Ontological memory

The memory profile mounts the sibling ontological_memory/triple_memory
package read-only. Set ONTOLOGY_DIR to the repo root for another checkout.
Run from ModularAI. Add --profile reasoning alongside --profile memory
to enable Julia too.

~~~powershell
docker compose build api
docker compose --profile memory up -d --no-build
docker compose exec -T api python memory_smoke.py
~~~

Submit fact.v1 items through POST /items using this envelope. Give each
assertion its own UUID. Wait for selection before asking a question.

~~~json
{
  "id": "b6248c56-ef97-496e-b254-8ab9115ece8e",
  "workspace_id": "geography",
  "type": "fact.v1",
  "source": "demo",
  "data": {"content": {"triple": {"subject":"Vancouver","predicate":"located_in","object":"BC"}}}
}
~~~

~~~json
{
  "id": "bd33bc20-9711-40eb-90e4-d453c2444c07",
  "workspace_id": "geography",
  "type": "question.v1",
  "source": "demo",
  "data": {"content": {"ontology": {"subject":"BC","predicate":"contains"}}}
}
~~~

GET /workspaces/geography/items returns a reflection.v1 with Vancouver
as an inferred match via the inverse predicate. Include object to check
a specific triple. Names match exactly. GET /capabilities lists seeded
predicates. Other assertions are ignored. An unsupported query predicate
returns unsupported_predicate. No matching evidence means unknown.

The independent Kafka group workspace-memory-v1 processes selected
questions. The adapter computes closure over up to 64 selected triple
assertions in the same PostgreSQL workspace at processing time. Above
this limit it returns capacity_exceeded. Each match lists its supporting IDs.
The reflection references the question and evidence and never becomes a
new assertion. Resubmit with a new question UUID after adding facts.

This profile uses the Python symbolic reasoner directly. It does not read
existing SurrealDB records, extract triples from prose or resolve aliases.
Inspect logs with docker compose logs memory-worker ontology.

## Explain an observation with symbolic and Bayesian reasoning

Enable both profiles after building the Julia image and checking out
ontological_memory as described above. From ModularAI run the following.

~~~powershell
docker compose build api
docker compose --profile memory --profile reasoning up -d --no-build
docker compose exec -T api python composition_smoke.py
~~~

The [runnable example](services/workspace/composition_smoke.py) uses synthetic
probabilities and prints a workspace ID. Inspect GET /workspaces/{id}/items.
The example checks all three posterior marginals against a separate calculation.

### Supply knowledge once per workspace

POST /items with type fact.v1 and a unique UUID for each possible cause.
Here is one complete example.

~~~json
{
  "id": "a4f1869a-6ffa-4d61-8b08-716077fc9d7a",
  "workspace_id": "machine-42",
  "type": "fact.v1",
  "source": "demo",
  "data": {"content": {
    "triple": {"subject":"bearing failure","predicate":"causes","object":"excess vibration"},
    "noisy_or": {"prior":0.05,"strength":0.9}
  }}
}
~~~

The inverse caused_by representation works too. Prior is the probability
the cause is active before observing the effect. Strength is the probability
that an active cause independently triggers the effect. The model assumes
independent binary root causes and independent triggers. Use a workspace
scoped to the applicable asset or population. Free-form entity metadata
does not filter the workspace. Use exact entity names.

### Submit one observation

Wait for the fact items to reach selected status. POST /items again.

~~~json
{
  "id": "441125ae-a1f0-45b6-9398-47097464e68f",
  "workspace_id": "machine-42",
  "type": "observation.v1",
  "source": "sensor",
  "data": {"content": {"explain": {"effect":"excess vibration","leak":0.02}}}
}
~~~

An explain observation asserts the effect is present. Leak is the independent
background probability of the effect when no listed cause is active.
All three parameters are explicit probabilities in [0,1]. The ontology
worker queries caused_by across selected facts and saves a reflection with
the matched facts and parameter snapshot. Once selected, a ready reflection
triggers Julia inference. No client-supplied network is required.

For each combination of active causes, the probability of the effect
being absent is (1 - leak) times the product of (1 - strength) over
active causes. Julia returns one posterior marginal per cause. Multiple
causes can coexist, so these probabilities need not sum to one. The
belief ranks causes by posterior probability. Follow derived_from to the
reflection and then to the source observation and facts.

The adapter accepts up to eight causes (256 conditional rows) and the
ontology's existing 64-fact limit. Missing or conflicting parameter sets
produce needs_parameters with the affected names. Unknown effects,
capacity limits, self-reference and impossible evidence also stop at the
reflection. Check data.content.noisy_or.status. Facts are immutable.
New gaps can now trigger evidence goals and a single automatic retry. Use a
fresh workspace for conflicting calibrations. Replaying the same observation
reuses its original reflection and belief.

## Observe, explain, evaluate and decide

The decision profile includes memory and reasoning. Build the Julia image
as above and keep optimal and ontological_memory beside ModularAI, or set
OPTIMAL_DIR and ONTOLOGY_DIR to their checkout roots. The optimizer mounts
only optimal/chalicelib read-only and calls its solve function locally.
It does not require a cloud account. Run from ModularAI.

~~~powershell
docker compose --profile decision build api optimal acquisition-worker
docker compose --profile decision up -d --no-build
docker compose exec -T api python composition_smoke.py --decision
~~~

The [test](services/workspace/composition_smoke.py) creates synthetic
causal facts and varies the budget while holding the evidence fixed.
For your own test, select the bearing failure fact from the preceding
section first. Submit a fresh observation with POST /items.

~~~json
{
  "id": "fd94d431-4047-4fc9-bf03-3c69883729be",
  "workspace_id": "machine-42",
  "source": "demo",
  "type": "observation.v1",
  "data": {"content": {
    "explain": {"effect": "excess vibration", "leak": 0.02},
    "decision": {
      "budget": 50,
      "actions": [
        {"name":"Inspect bearing","cause":"bearing failure","cost":40,
         "if_present":300,"if_absent":0}
      ]
    }
  }}
}
~~~

Each action targets one exact cause name. Use integer budget, cost and
gross payoffs in the same units. Payoffs are relative to doing nothing
and may be negative. Supply 1 to 32 uniquely named alternatives. For
posterior marginal p, the score rounded to six decimal places is

    p * if_present + (1 - p) * if_absent - cost

PuLP/CBC maximizes this score with a binary variable per option, total
cost at most budget and at most one action. If no affordable action has
positive value the recommendation is null. Tied positive optima may yield
any maximizing action. Missing cause probabilities block the comparison.
This assumes each action's payoff depends only on its named cause. The
posterior estimates cause presence. It does not estimate intervention
success or learn payoffs.

The workspace-decision-v1 Kafka group follows a selected Bayesian belief
back to its own symbolic reflection and observation. Only observations
with decision opt in. GET /workspaces/machine-42/items returns the
plan.v1 record under data.content.decision, including solver status,
option scores and affordability. A plan references its belief and original
observation. No action is executed. Use a fresh observation UUID to change
a budget. Inspect docker compose logs decision-worker optimal for errors.
Stop all profiles with docker compose --profile decision down.

## Forward simulation before optimization

The simulation profile includes the decision profile's services. First meet
the Julia and sibling checkout prerequisites above. From ModularAI run:

~~~powershell
docker build -t forward-simulation:local ../forward_simulation
docker compose --profile simulation build api optimal acquisition-worker
docker compose --profile simulation up -d --no-build
docker compose exec -T api python composition_smoke.py --decision --simulation
~~~

The simulation service exposes [its own API](http://localhost:18081/docs)
on localhost (override SIMULATION_PORT). It can also run independently
as an MCP tool. See the forward_simulation repository README for the model
and standalone commands.

Use simulation in place of decision on an explain observation. The following
POST /items body assumes the bearing failure fact above has been selected.

~~~json
{
  "id": "6347e139-c92d-4994-9c49-4b47aa0fa1aa",
  "workspace_id": "machine-42",
  "source": "demo",
  "type": "observation.v1",
  "data": {"content": {
    "explain": {"effect":"excess vibration","leak":0.02},
    "simulation": {
      "budget":100,
      "scenario":{
        "model":"intervention.v1","horizon":24,"seed":42,"trials":2000,
        "actions":[
          {"name":"Bearing service","cause":"bearing failure","cost":30,
           "mean_time_to_loss":12,"loss":800,"delay":1,"duration":[1,3],
           "effectiveness":0.9,"disruption_per_time":4}
        ]
      }
    }
  }}
}
~~~

The simulation worker follows selected beliefs back to the requesting
observation. It saves conditional payoff estimates and sampling errors in
prediction.v1. Only after selection of the prediction does optimal weight
those estimates by the original belief and apply costs and budget. The
optimizer maximizes estimated mean utility without a risk adjustment.
Plan provenance points to the prediction and observation. A rejected
scenario yields an invalid_scenario reflection. Review the simulator
schema for details. Submitting simulation requests without this profile
leaves them awaiting the simulation worker. No recommendation executes
an action. Use docker compose --profile simulation down to stop the stack.

## Episodic memory and learning from outcomes

A selected optimal plan opens an episode, including plans created before
this upgrade. Rebuild the shared image and apply the additive schema.
With the simulation stack already running:

~~~powershell
docker compose build api
docker compose run --rm --no-deps migrate
docker compose --profile simulation up -d --no-build
docker compose exec -T api python episode_smoke.py
~~~

GET /workspaces/{workspace_id}/episodes lists the latest 50 plans (limit
up to 200). Append /{plan_id} to retrieve the original events by following
derived_from links within the workspace, plus the terminal outcome if
reported. A null closed_at means no experience has been recorded yet.

To enable learning add a learning object inside data.content.simulation
alongside budget and scenario, for example:

~~~json
{"cohort":"production-line-A-v1","prior_weight":10}
~~~

Keep the original scenario effectiveness and weight fixed across comparable
observations. Use a distinct cohort when the equipment, method or outcome
definition changes. Each initial effectiveness p must be strictly between
zero and one. For weight w the prior is Beta(p*w, (1-p)*w).
The scenario still runs unchanged without learning enabled.

### Report what happened

POST /workspaces/{workspace_id}/episodes/{plan_id}/outcome with a unique
outcome UUID. Use an evaluated action name, even if a different action
was recommended, or null for deferral. actual_net is the observed or
assessed value relative to deferral after all costs in the forecast units.
The baseline can be uncertain. Use notes to document how it was estimated.

~~~json
{
  "id":"7ed338ce-00bb-4475-8905-bcbf10443091",
  "source":"synthetic",
  "action":"Bearing service",
  "actual_net":-38,
  "verified_effective":false,
  "notes":"Cause confirmed. Intervention completed in time but failed."
}
~~~

Only supply verified_effective for a learning-enabled episode where the
target cause was confirmed, the action completed in time, and effectiveness
could actually be assessed. True means verified success, false means
verified failure. Omit it or use null for unknown, late, unexecuted or
inconclusive cases. The service trusts the reporter and does not verify
these conditions independently. A missed deadline or negative payoff alone
is not an effectiveness failure.

The report, episode link and outbox entry commit together. Identical retries
return the original event. A conflicting report returns 409. The first
report is final, so wait for complete evidence. Generic outcome.v1 events
posted to /items do not train the model. net_error is actual_net minus the
forecast for the action taken. Reports are available to learning immediately
after commit, independently of Kafka delivery.

### Reuse experience

Submit another observation with a new UUID after reporting. For each action
the worker counts verified trials recorded before the new observation in
the same workspace, cohort, effect, cause and action name. It sends counts
and the original prior to Julia's beta_bernoulli model. The posterior mean
(p*w + successes)/(w + successes + failures) replaces effectiveness only
in the new SimPy request. Never feed the last posterior back as the prior
with the same counts. The new prediction records the inputs and counts
in data.content.simulation.learning. Inspect the plan's episode to see the
result. Prior predictions and plans are immutable.

This first loop learns intervention effectiveness only. It assumes comparable
independent trials. It does not update cause prevalence, timing, payoffs or
the symbolic facts. A single observed result is noisy and a selected sample
of interventions can be biased. The demo deliberately uses a weak weight
of one to show a recommendation change with very few synthetic reports.

## Goals and motivation

A goal directs attention toward new observations in one workspace. Create
goals through the goals API. Each revision also produces an immutable
goal.v1 item via the workspace outbox. Posting a raw item does not activate
a goal. Existing items are never rescored.

For a running simulation stack, rebuild and apply the additive schema:

~~~powershell
docker compose build api
docker compose run --rm --no-deps migrate
docker compose --profile simulation up -d --no-build
docker compose exec -T api python goal_smoke.py
~~~

Manual goals work with the base workspace. This example sets an objective
with two manually reported milestones. Save the returned version for edits.

~~~powershell
$url = 'http://localhost:18080/workspaces/machine-42/goals'
$id = [guid]::NewGuid().ToString()
$goal = @{
  id = $id
  title = 'Complete two vibration checks'
  effect = 'excess vibration'
  importance = 1.0
  target = 2
  deadline = [DateTimeOffset]::UtcNow.AddHours(12).ToString('o')
}
$state = Invoke-RestMethod $url -Method Post -ContentType application/json -Body ($goal | ConvertTo-Json)
$edit = @{version=$state.version; operation='advance'}
Invoke-RestMethod "$url/$id" -Method Patch -ContentType application/json -Body ($edit | ConvertTo-Json)
Invoke-RestMethod $url
~~~

GET returns all goals ranked by current priority. Retry creation with the
same ID and original fields to retrieve the latest state. PATCH requires
the current version. Operations are pause, resume, cancel, advance by one
manual milestone, or reprioritize with an importance between zero and one.
Stale edits and invalid transitions return 409. Reaching the positive
integer target (default one) completes the goal. Cancellation and completion
are terminal. Deadline is optional and must include a time zone.

### How urgency changes attention

For active goals urgency rises linearly from zero to one over the final
24 hours before the deadline and stays at one when overdue. Without a
deadline it is zero. Inactive goals have zero priority.

    remaining = (target - progress) / target
    priority = importance * remaining * (0.75 + 0.25 * urgency)
    score = min(1, (relevance + salience) / 2 + 0.30 * priority)

When processing observation.v1, only active manual or outcome leaves whose effect exactly
matches data.content.explain.effect compete. The highest priority wins,
with ascending goal UUID breaking ties. Bonuses never stack. The selection
threshold remains 0.5. Inspect attention on the workspace item or episode
trace for the winning revision, base score and actual boost at selection.
This changes admission, not Kafka processing order or the solver objective.

### Outcome-driven goals

To count successful interventions instead of manual steps, set this field
on the goal at creation:

~~~json
{"verified_success":{"action":"Alignment","cause":"misalignment"}}
~~~

Use learning-enabled simulation observations and the episode outcome API
described above. Only the winning goal recorded on the observation can
advance, and it must still be active when the episode closes. The actual
action and its modeled cause must match and verified_effective must be true.
The goal revision references the outcome and prior revision. Progress and
the outcome commit together. Duplicate reports, forecasts and recommendations
cannot earn additional credit. Paused goals receive no retroactive credit.
The [live test](services/workspace/goal_smoke.py) uses synthetic outcomes.

## Autonomous goals and hierarchical decomposition

With the memory and reasoning services running, a selected ontology
reflection for an explain observation can create an evidence tree.
No LLM or extra service is needed. The rules apply to new selections.

| Reflection | Generated work |
| --- | --- |
| unknown | Find one cause with a supplied prior and strength |
| needs_parameters without conflicts | Obtain one calibration for each missing cause |
| Conflict, capacity error, impossible evidence | Leave the reflection for review |

Each blocked observation has its own deterministic tree. Replaying the
same event cannot duplicate it. GET /workspaces/{workspace_id}/goals lists
the revisions currently in effect. Find kind acquire_evidence and use
GET /workspaces/{workspace_id}/goals/{goal_id}/tree for nested subgoals.
trigger_id identifies the reflection, observation_id the original input
and retry_id the follow-up observation issued on completion.

To satisfy a calibration child, submit a fact.v1 item in the same workspace
using the normal POST /items envelope. For example, use this data.content:

~~~json
{
  "triple": {"subject":"imbalance","predicate":"causes","object":"vibration"},
  "noisy_or": {"prior":0.1,"strength":0.8}
}
~~~

The inverse caused_by form also works. Use real supplied probabilities.
Each generated leaf starts at importance 1.0 and boosts attention only
for matching calibrated facts. Names match exactly. Only selected facts
count. Inconsistent parameter sets block completion. The worker checks
existing evidence on creation and resume, so facts arriving during an
ontology lookup or pause remain usable. This differs from verified
intervention credit, which is only earned when an episode closes.

All children must complete. The final revision triggers one new observation
with the original request, source goals.retry and references to the original
observation and completed goal revision. Its relevance and salience are each
at least 0.5. This retries reasoning only. No actions are executed.
Completion means the requested evidence arrived. If the new model still
cannot run, inspect the latest reflection. Retries never spawn more trees.

### Decompose a manual goal

POST /workspaces/{workspace_id}/goals/{goal_id}/decompose with the current
version and 1 to 12 new children. Use a fresh UUID per child.

~~~json
{
  "version": 1,
  "children": [
    {"id":"6dd70445-2cbf-4b7b-81fa-b39c27f16756","title":"Measure vibration",
     "effect":"vibration","importance":0.8,"target":2},
    {"id":"7b894553-39c8-41ac-aafa-a3456cbbcbed","title":"Confirm alignment",
     "effect":"vibration","importance":0.9,
     "verified_success":{"action":"Alignment","cause":"misalignment"}}
  ]
}
~~~

Only unstarted active manual leaves can be split. Their target becomes
the number of direct children. Repeat on eligible children down to depth
five (root depth zero). Only leaves compete for attention. Each leaf uses
its own importance and deadline. Advance manual leaves via PATCH. Completing
a required child increments its parent once, recursively through ancestors.
Pause, resume and cancel at the root. Changes cascade to unfinished branches.
Use fresh versions after a cascade. A cancelled tree never retries.

### Live test

On the existing simulation stack run the following from ModularAI.

~~~powershell
docker compose build api
docker compose --profile simulation up -d --no-build
docker compose exec -T api python hierarchy_smoke.py
~~~

The [test](services/workspace/hierarchy_smoke.py) covers automatic discovery,
evidence filtering, a paused branch, recovery through Julia, replay,
cancellation, workspace isolation and three-level manual decomposition.

## Active information acquisition

The decision and simulation profiles include a Kafka consumer that uses a
local stdio MCP server to discover and query a workspace-specific catalog.
On an existing simulation deployment run:

~~~powershell
docker compose --profile simulation build api optimal acquisition-worker
docker compose run --rm --no-deps migrate
docker compose --profile simulation up -d --no-build
docker compose exec -T api python acquisition_smoke.py
~~~

### Minimal example

Register a local evidence record with POST /workspaces/pump-demo/sources.
These are illustrative inputs. Only register trusted, reviewed calibrations.
A null calibration represents a lookup that returns no data. The metadata
endpoint GET /workspaces/pump-demo/sources omits the calibration.

~~~json
{
  "id":"16dec53c-9d7c-4cfb-97df-c52ed33cbe8a",
  "provider":"maintenance archive",
  "effect":"vibration",
  "cause":"imbalance",
  "cost":2,
  "calibration":{"prior":0.08,"strength":0.6}
}
~~~

Send an observation to POST /items. Use a new workspace with no existing
calibration for this example. Omit acquisition to keep manual evidence
collection. The investigation budget is separate from the action budget.

~~~json
{
  "id":"a381bbb7-3f1d-4edc-9126-fcc7999b29be",
  "workspace_id":"pump-demo",
  "source":"demo",
  "type":"observation.v1",
  "data":{"content":{
    "explain":{"effect":"vibration","leak":0.02},
    "acquisition":{"budget":3,"hypotheses":{"*":[0.5,0.5]}}
  }}
}
~~~

Inspect GET /workspaces/pump-demo/investigations for the latest 100
reports and GET /workspaces/pump-demo/items for acquired facts, the goal
revisions and the resulting belief. A report marked retrieved means all
requested records were found. Workspace selection and subsequent reasoning
are asynchronous. Unresolved goals can still receive facts manually.

### Planning assumptions

Each hypotheses entry is a probability distribution over mutually exclusive
calibration alternatives for one cause. Use exact cause names or the
fallback key "*". These weights describe uncertainty about the calibration,
not the probability of the fault. A lookup is assumed to resolve the whole
question on a hit and provide zero information on a miss. For each offer:

    entropy_bits = -sum(p * log2(p))
    hit_probability = (1 + previous hits) / (2 + hits + misses)
    expected_gain_bits = entropy_bits * hit_probability

The hit rate uses a Beta(1,1) prior per provider within a workspace.
Distinct previously attempted immutable records count once. This measures
availability, not correctness. Only causes with positive specified entropy
are eligible. The unknown-cause goal needs a single calibrated cause.

PuLP/CBC maximizes the sum of expected gains under the remaining budget,
with at most one lookup per unresolved child per round. Misses consume
budget and can trigger another round on untried sources. A successful
lookup creates an attributable fact through the usual workspace pipeline.
The original evidence goal still governs completion and its single retry.

The current catalog is local and read-only during acquisition. Costs are
modeled units. No external paid tools run. Offers are immutable by ID,
limited to 32 per effect per workspace. Register sources before the
observation. Each goal has one persisted investigation, including if
nothing is affordable. Tool reads can repeat on worker failure before
commit. The audit, acquired facts and outbox writes commit together.
See [the live regression test](services/workspace/acquisition_smoke.py).

## Advisory metacognition

See [the design and taxonomy mapping](docs/metacognition.md). The memory
profile exposes GET /metacognition/taxonomy and accepts an optional concept
query parameter, such as conditional.strategy. The separate symbolic graph
comes from the sibling ontological_memory checkout. Its concepts do not
use the 64 domain fact slots. Restart ontology after changing its module.

For an existing simulation stack, run from ModularAI:

~~~powershell
docker compose --profile simulation build api optimal acquisition-worker
docker compose run --rm --no-deps migrate
docker compose --profile simulation up -d --no-build
docker compose exec -T api python acquisition_smoke.py
~~~

GET /workspaces/{workspace_id}/metacognition returns the forecasts,
latest reviews and per-provider metrics for new acquisition attempts.
The forecast commits before the MCP read. An interrupted attempt without
a committed result stays unreviewed. No retroactive forecasts are created.
Each workspace, evidence goal and immutable offer defines one logical
attempt. A retry retains its original forecast. Previous reviews remain
in workspace history as reflection.v1 items from metacognition. Reviews
never dispatch lookups, change rankings, modify budgets or grade themselves.

The hit Brier score is the mean squared error of predicted record
availability. Lower is better. A fixed 50 percent forecast scores 0.25.
The provider summary pools effects for the same task and strategy version.
Its counts measure selected attempts, not all possible sources. Spending
uses modeled lookup costs. No lookup means no attempt and no score.

An attributable completion requires the exact acquired fact ID in the
child's evidence revision. A belief is recorded at the retry level, so
all attempts serving that retry may report belief_produced. Only attributed
attempts count toward supported_beliefs. That count is per attempt, not
distinct beliefs. Neither signal establishes correctness. Model assumptions,
selection bias and independent validation remain matters for review.

## Executive regulation

For a calibration gap, add this acquisition object alongside `explain` in
observation `data.content`. Omit `regulation` to keep the original planner.

```json
{
  "acquisition": {
    "budget": 2,
    "hypotheses": {"*": [0.5, 0.5]},
    "regulation": {
      "mode": "shadow",
      "verification": "on_warning",
      "min_reviews": 2,
      "min_gain_per_cost": 0.05
    }
  }
}
```

Start with `shadow`. Each round compares two plans on the same offers and
executes the baseline, spending its normal lookup costs. Unchosen offers
have no observed outcome. Set `mode` to `adaptive` on a fresh observation
to execute the proposed plan within the same budget. Use matched workspaces
for replay because previously tried records and resolved gaps affect eligibility.

Inspect `GET /workspaces/{id}/investigations` for candidate assessments,
review IDs, baseline, proposed and executed selections, costs and stop reasons.
The [selection rules](docs/metacognition.md#executive-regulation) explain
when the planner switches providers, asks for corroboration or stops.

To update an existing local simulation stack and run the synthetic scenarios,

```powershell
docker compose --profile simulation build api optimal acquisition-worker
docker compose run --rm --no-deps migrate
docker compose --profile simulation up -d --no-build
docker compose exec -T api python executive_smoke.py
```

## Cross-faculty executive regulation

Add `executive` to an observation's `data.content` alongside `explain`.
Omission preserves existing behavior. For example, this request caps an
adaptive cycle at a belief even though a decision is available.

```json
{
  "explain": {"effect": "excess vibration", "leak": 0.02},
  "executive": {"mode": "adaptive", "max_stages": 2},
  "decision": {"budget": 100, "actions": [
    {"name": "Alignment", "cause": "misalignment", "cost": 30,
     "if_present": 500, "if_absent": 0}
  ]}
}
```

| max_stages | Adaptive behavior when evidence is ready |
| --- | --- |
| 1 | Stop at symbolic matches. Suppress evidence goals too. |
| 2 | Compute the posterior and stop. |
| 3 | Optimize known payoffs directly or produce a simulation prediction only. |
| 4 (default) | Allow simulation followed by optimization. |

Missing calibration can open evidence goals at stages 2–4. Automatic lookup
requires the separate acquisition policy. Its budget and one retry remain
independent of the per-observation stage cap. Conflicts stop the chain.
A missing posterior for an action cause also stops adaptive evaluation.

For a simulation request, optionally put the decision object shown above
in `executive.direct` instead of a top-level decision. Both paths must
have identical action names, causes, costs and budget. Supply comparable
payoffs in the same units. This alternative excludes simulation learning.
At stage limit 3 it selects direct optimization. At 4 it skips simulation
when all action causes have uncertainty below `simulation_uncertainty`
(default 0.5). Each marginal scores 2 × min(p, 1 − p). This heuristic
measures uncertainty about causes, not the value of simulating outcomes.
Omit direct to require simulation for a simulation-based plan.

Use `mode` of `shadow` to execute the original path while recording the
proposal. Inspect `data.content.routing` in the symbolic reflection and
Bayesian belief from `GET /workspaces/{id}/items`. Follow `derived_from`
to verify actual results. A selected route records intent and does not
guarantee a downstream worker completed. Routes are fixed on replay.

```powershell
docker compose --profile simulation build api acquisition-worker
docker compose --profile simulation up -d --no-build
docker compose exec -T api python composition_smoke.py --routing --decision --simulation
```

## Local language explanations

Keep the linguistic repository beside ModularAI. The optional language
profile runs llama.cpp with a cached Qwen2.5 1.5B Instruct model and exposes
the explanation service at http://127.0.0.1:18082/docs. The first run needs
internet access for the model download. Allow time for model initialization.

~~~powershell
docker compose --profile language up -d --build
$body=@{workspace_id="composition-73547c7d-4a9e-4909-869f-354e770250fb";plan_id="308ba1ef-aa11-5dec-8fb8-c34d4370c651"} | ConvertTo-Json
$result=Invoke-RestMethod -Method Post -Uri http://127.0.0.1:18082/explain -ContentType application/json -Body $body
$result.explanation
$result.claims
~~~

Substitute a workspace and plan ID from GET /workspaces/{workspace_id}/episodes.
The API advertises linguistic through GET /capabilities. Call POST /explain
on the linguistic service directly. It reads one episode without publishing
events. The model selects sentence order and wording from supported options.
The service binds each sentence to source IDs and renders recorded quantities.
A reported outcome is separate from the expected value.

To test, use an existing simulation stack with the language profile running.
Use the composition workspace printed by the first command for the second.

~~~powershell
docker compose exec -T api python composition_smoke.py --decision --simulation --routing
docker compose --profile language exec -T linguistic python smoke.py $workspaceId
~~~

## Natural-language decision requests

Run from ModularAI with the sibling linguistic repository present. The
smoke test creates synthetic workspaces and prints the working workspace ID.

~~~powershell
docker compose --profile simulation --profile language up -d --build
docker compose --profile language exec -T linguistic python cycle_smoke.py
~~~

Use the printed ID for $ws and keep the request ID stable for retries.

~~~powershell
$body = @{
  workspace_id = $ws
  request_id = [guid]::NewGuid().ToString()
  text = 'Machine 42 has started vibrating excessively. We have a maintenance budget of $100. What should we investigate first?'
} | ConvertTo-Json
$base = 'http://127.0.0.1:18082'
Invoke-RestMethod "$base/comprehend" -Method Post -ContentType application/json -Body $body
$answer = Invoke-RestMethod "$base/ask" -Method Post -ContentType application/json -Body $body
$answer.explanation
$answer.claims
~~~

POST /comprehend previews a recommendation request without writes. POST /ask
reinterprets the text, submits a ready observation and follows the exact
observation → reflection → belief → plan chain to POST /explain logic.
It can create evidence goals but never executes the recommended action.
A pending response after 25 seconds of polling can be retried with the
same body. Use a new request ID for changed inputs. Conflicting observation
content returns 409. A blocked response points to a reasoning gap.
A needs_clarification response creates no observation.

Configure a workspace by submitting calibrated causal facts and a
constraint.v1 item via POST /items. Example constraint data.content follows.

~~~json
{
  "language_profile": {
    "entity": "Machine 42",
    "aliases": ["vibrating excessively", "excessive vibration"],
    "explain": {"effect": "excess vibration", "leak": 0.02},
    "actions": [
      {"name": "Check alignment", "cause": "misalignment", "cost": 70,
       "if_present": 500, "if_absent": 0}
    ]
  }
}
~~~

GET /workspaces/{workspace_id}/language-profiles returns selected profiles
(up to 32). Use distinct effects or workspaces where different entities have
different causal models. The ontology matches by effect within a workspace.
Use trusted profiles with comparable payoffs and costs in one unit.

The parser requires one named entity, a configured effect or alias, an
English recommendation request and one explicit whole-unit budget. Qwen
classifies intent after deterministic matching. Arbitrary paraphrases,
currency conversion and multiple objectives are outside this version.
The model receives the question and matched labels. The observation stores
structured fields and the profile reference. Keep the service on a trusted
network and review provider settings before sending sensitive questions.

### Simulate before recommending

Add an optional scenario to the language profile to allow simulation. Its
actions must repeat the profile's names, causes and costs. The remaining
fields follow the forward simulation service.

~~~json
"scenario": {
  "horizon": 24, "trials": 2000, "seed": 42,
  "actions": [
    {"name": "Check alignment", "cause": "misalignment", "cost": 70,
     "loss": 800, "mean_time_to_loss": 12, "delay": 22, "duration": [1, 3],
     "effectiveness": 0.9, "disruption_per_time": 4}
  ]
}
~~~

Mention simulation in a full request, or follow up in a conversation with
"Can you simulate those options before recommending one?" The observation then
carries simulation instead of decision and simulated payoffs replace
if_present and if_absent. Later budget changes stay simulated until a new
full request. A profile without a scenario prompts clarification.

### Report findings

Rule out or confirm a cause in a conversation, or inside a full request.

- "There was no recent deploy. What should we check next?"
- "We ruled out the cache failure"
- "We confirmed a bad deploy"
- "Forget the findings" clears them. A new full request also starts fresh.

Findings accumulate in the conversation and stay in force when the budget
changes or options are simulated. They are stored on each observation under
explain.findings as {"bad deploy": false} and passed to the Bayesian network
as evidence, so the other causes are updated too. A finding about a cause
without calibrated facts blocks with unknown_findings.

Cause names are recognized as written. Add optional cause_terms to a language
profile for other wording. Aliases name the cause itself. The absence of a
requires entry rules the cause out, but its presence confirms nothing.

~~~json
"cause_terms": [
  {"cause": "bad deploy", "aliases": ["faulty release"], "requires": ["recent deploy"]}
]
~~~

Uncertain wording such as "it might not be the cache" prompts clarification.

### Report results in conversation

After a recommendation, say how it went.

- "The rollback didn't work" or "Restarting the connection pool fixed it"
- "It worked" refers to the recommended action

Learning needs a confirmed cause, because a failed fix can also mean the cause
was wrong. If the cause is open the service asks "Was bad deploy confirmed as
the cause?" Yes records a verified trial. No rules the cause out. Not sure
records the result without learning from it. Only report interventions that
finished in time. The first report on a plan is final.

A failed action is left out for the rest of the incident, so "What should we
try next?" moves on. A new full request considers it again. Add learning to a
profile with a scenario to use verified trials in later simulations. Direct
decisions contribute trials but keep using the recorded payoffs.

~~~json
"learning": {"cohort": "checkout-v1", "prior_weight": 4},
"action_terms": [{"action": "Roll back the deploy", "aliases": ["rollback"]}]
~~~

These reports have no actual_net, so their net_error is null. Post to the
episode's outcome endpoint instead to include a measured value.

### Interview about symptoms

**Research demo on synthetic patients only. Not for real patients.**

~~~sh
python medical_demo.py                # one full interview
python medical_demo.py --patients 40  # scored against the data
~~~

A workspace with an interview_profile can take a complaint, ask yes/no questions
and read replies in plain words. Submit the profile as a constraint.v1 item. It
holds the complaint, 2 to 8 conditions with starting odds, and the chance of a yes
to each question for each condition. See services/workspace/interviews.py for the
fields and medical_demo.py for an example built from evals/medical/patients.json.

Each answer is saved as an observation whose Bayesian network starts from the
previous belief, so derived_from links every belief back to the first message.
The observation keeps the reply and how it was read. The next question is the one
expected to leave the least uncertainty. A reply read as 10% to 90% yes is asked
again once. The patient can also say "not sure", "you misread that", "stop" or
"start over".

The first message can also answer up to 4 of the questions. The embedding model
shortlists the closest questions and Qwen reads the message against each one. Only
answers it is at least 90% sure of count. They are listed as picked_up and shown to
the patient, and "you misread that" straight away drops them all. Anything missed can
still be asked. A question with a needs list is considered only if the message has one
of those words. Without the embedding model, only the complaint and age are used.
python evals/medical/read_openings.py scores this on messages written by Claude.

The patient can correct one answer at any time, even after the result, for example
"no, I don't have a cough" or "I never said I had a fever". The first changes the answer
and the second removes it, so it may be asked again. "You misread that" puts it back. The
correction is saved as a new observation that weighs the conditions by how much better
the new answer fits than the old one. The belief comes out as if the new answer had been
given all along, and the old one stays in the history. If a message sounds like a
correction but not which answer it means, nothing changes and the service asks.
python evals/medical/read_corrections.py scores this.

Findings are treated as independent once the
condition is known, so the percentages run too confident. The profile's note is
shown at the start and with the result.

## Semantic and associative memory

Enable the optional semantic profile from ModularAI. The first run downloads
a local BGE small English v1.5 Q8 encoder. Wait for the embedding and language
models to load before testing.

~~~powershell
docker compose --profile simulation --profile language --profile semantic up -d --build
docker compose --profile semantic exec -T semantic python semantic_smoke.py
docker compose --profile language exec -T linguistic python cycle_smoke.py
~~~

Set $ws to the language workspace printed by cycle_smoke.py. The semantic
test intentionally leaves a tie in its own workspace.

~~~powershell
$q = @{workspace_id=$ws; entity='Machine 42'; text='shaking'; predicate='caused_by'} | ConvertTo-Json
$r = Invoke-RestMethod http://127.0.0.1:18083/recall -Method Post -ContentType application/json -Body $q
$r.status
$r.matches[0].associations.matches
$r.matches[0].episodes

$body = @{
  workspace_id = $ws
  request_id = [guid]::NewGuid().ToString()
  text = 'Machine 42 is shaking. We have a budget of $100. What should we investigate first?'
} | ConvertTo-Json
$reply = Invoke-RestMethod http://127.0.0.1:18082/ask -Method Post -ContentType application/json -Body $body
$reply.observation.data.content.language
$reply.explanation
~~~

POST /recall searches selected workspace facts and decision profile effects
and aliases. Omit entity for concept search. Include a canonical entity to
rank only that entity's decision profiles. Set predicate to an ontology
predicate such as causes, caused_by, related_to or part_of. Inspect status
before using a match. Unknown and ambiguous responses can include candidates
for inspection. The limit of 1–10 controls presentation only.

The semantic service caches 384-dimensional vectors in a separate PostgreSQL
16 pgvector volume. On each request it reads current selected records, embeds
missing labels, and runs exact cosine comparisons scoped by workspace, model
and eligible terms. Query text is transient. Cached labels persist separately
from source records. The index can be rebuilt from the workspace. Version
the model key in semantic.py when changing weights or pooling.

Each match includes label sources, ontology links with their own supporting
IDs, and up to three recent matching episodes. A recommendation can exist
without a reported outcome. Similarity cannot add facts or replace evidence.
The ontology's 64-fact limit and the 32-profile limit still apply.

The language service tries exact matches first. Configure entity_aliases
such as ["unit 42"] separately from symptom aliases. An unmatched symptom
can use semantic recall when the entity is explicit, the top cosine score
is at least 0.77, the lead over the next profile is at least 0.04, and
the ontology supports the causal relationship. These are initial English
maintenance heuristics, not probabilities. Evaluate them on representative
examples before using other domains. Weak, ambiguous or unavailable recall
leads to clarification. Semantic matching works best when the observation
comes first in a separate sentence. /comprehend may warm the derived vector
cache but does not publish workspace items.

## Conversational working memory

Migrate the workspace before starting the updated API. Supply conversation_id
to /ask and /comprehend on the linguistic service to opt in. Use a fresh
request_id UUID per turn. Send expected_revision (initially 0) to reject stale
clients. Omit conversation_id for independent questions.

GET /workspaces/{workspace_id}/conversations/{conversation_id} returns revision,
pending and focus. The workspace serializes commits per conversation and saves
the observation and outbox entry in the same transaction as the turn. Retry
pending calls with the original body before submitting another turn. HTTP 409
can indicate a busy conversation, stale revision or conflicting request ID.

Only the latest structured focus goes into resolution. The durable journal
retains question text and results for replay without automatic expiry. Use
trusted local clients. A new explicit observation starts an incident and
requires its own budget. A budget-only replan shares the original incident
and cites inherited fields. History searches selected optimal plans across
the workspace by entity and effect. Legacy observations count individually.
Totals cover all matches and citations cover the latest 20 plans. Reports
include deferrals and do not imply success.

Run the [acceptance dialogue](docs/HANDOFF.md#acceptance-dialogue) using a
synthetic workspace printed by cycle_smoke.py. This adds plans and a test
deferral report.

~~~powershell
$demo = 'language-ecb31d13-341e-4ea2-bcad-5a11509f641f'
Get-Content -Raw conversation_smoke.py | docker compose --profile language exec -T linguistic python - $demo
~~~

### First integrated trial

See the [progress tracker and manual trial](docs/architecture-status.md).
Run the full dialogue check from ModularAI with the local services running.

~~~powershell
Get-Content -Raw conversation_smoke.py | docker compose --profile language exec -T linguistic python -
~~~

With no workspace argument the test seeds a fresh synthetic workspace,
runs the original decision cycle and adds a second machine. The resolver
retains one previous topic. “Back to Machine 42” can return focused without
creating a plan. “Actually, I meant $50” links a new observation to the one
it corrects. Switching machines requires a fresh budget. Resolve competing
references by naming one of the offered machines or conditions.

### Terminal chat

Run `python chat.py` from ModularAI on the Windows host. This uses only
Python's standard library and the existing demo workspace. For new volumes
run the integrated trial first, then pass its workspace as `--workspace ID`.
Use `--conversation ID` to resume. The terminal prints the conversation ID.
Try “Machine 42 is shaking. We have $100. What should we investigate first?”
then “Actually, I meant $50.” Use /details for the last request and response,
/retry to repeat the same request, /new to switch conversations and /quit
to exit. Each submitted turn is durable. Workspace history spans conversations.

The sibling local_mcp_server exposes modularai_ask, bayesian_inference and
forward_simulation. Julia now binds to loopback port 18084 (BAYESIAN_PORT)
for direct host calls. The chat client still uses the language API on 18082.
