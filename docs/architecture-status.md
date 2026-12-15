# ModularAI and the original cognitive architecture

The local Compose system supports a structured causal reasoning cycle.
It can explain a named effect, recommend one intervention, record what
happened and use eligible verified outcomes in later simulations.

## First integrated trial · 15 December 2026

**Goal** — Follow one English decision from observation through recall,
inference, recommendation, correction and reported outcome. Verify what the
system remembers when two machines compete for attention.

| Trial step | Evidence | Status |
| --- | --- | --- |
| Semantic grounding, ontology, Julia inference, optimization and cited explanation | cycle_smoke.py and conversation_smoke.py | Passed |
| Replan, history, deferral report, isolation, conflict detection and replay | conversation_smoke.py | Passed |
| Corrections, explicit topic switches, return to a recent incident and ambiguous choices | conversation_smoke.py with no arguments | Passed |
| Terminal chat and live FastMCP calls | chat.py and local_mcp_server/tools/modular_ai.py | Passed |
| Run a human-led conversation with unfamiliar wording and inspect the traces | Record the first failed turn and its request ID | Next |
| Exercise the simulation and learning path separately using eligible verified outcomes | episode_smoke.py changed Alignment to Balance after one synthetic verified failure | Passed |

### Run the trial

With the [local services](../README.md#conversational-working-memory) running
and both sibling repositories updated, run from ModularAI in PowerShell.

~~~powershell
Get-Content -Raw conversation_smoke.py | docker compose --profile language exec -T linguistic python -
~~~

To test simulation and learning independently run
`docker compose exec -T api python episode_smoke.py`. Both commands create
synthetic rows. The last line of the dialogue test identifies the workspace and
conversation. Use the workspace with a fresh conversation_id in the
[language API](http://127.0.0.1:18082/docs) for the manual trial. Use a new
request_id UUID for each turn. Try a $100 Machine 42 shaking investigation,
“Actually, I meant $50”, “What about Press B?”, “Excessive vibration”,
“$100”, “Back to Machine 42”, then “Have we encountered this problem before?”

### Manual trial in PowerShell

Run `python chat.py` from ModularAI for interactive input. Type /details
to inspect the request and response. The example below also works without
the terminal client.

The workspace below already has both profiles on the local Docker volumes.
Keep this shell open to retain the conversation ID. Each call writes a
synthetic turn. For a pending reply, retry the same body shown in $lastTurn.

~~~powershell
$conversation = [guid]::NewGuid().ToString()
function Send-ModularTrialTurn([string]$Text) {
    $script:lastTurn = @{
        workspace_id = 'language-d03ca62d-a1aa-4750-9a17-14ad2faf1518'
        conversation_id = $conversation
        request_id = [guid]::NewGuid().ToString()
        text = $Text
    } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri http://127.0.0.1:18082/ask -ContentType application/json -Body $script:lastTurn
}
Send-ModularTrialTurn 'Machine 42 is shaking. We have a budget of $100. What should we investigate first?'
Send-ModularTrialTurn 'Actually, I meant $50.'
Send-ModularTrialTurn 'What about Press B?'
~~~

Expect alignment, then balance, then a question about the condition.
Try the remaining turns above in your own words. Record the response
and $lastTurn when the behavior first diverges from what you expect.

**Scope boundary** — Fix wrong decisions, unsupported assertions, lost
context and broken replay found in this trial first. The direct-payoff
example records a deferral. It cannot demonstrate learning. Keep simulation,
goal recovery and metacognitive evaluation independently testable. Defer
general dialogue, long-term consolidation, new providers and deployment work
until the trial identifies a concrete need. Update this table and the handoff
when a check changes status.

## Broader architecture

| Original capability | Current scope | Open work |
| --- | --- | --- |
| Coordination | Kafka, persistent PostgreSQL workspace, attention and replay | Deploy the full set of services beyond local Compose. The Kubernetes chart covers Kafka. |
| Memory | [pgvector recall](../README.md#semantic-and-associative-memory), ontology associations and linked episodes | Consolidation and broader evaluation |
| Symbolic and probabilistic reasoning | ontological_memory and Julia Bayesian inference linked through calibrated noisy-OR causes | More model families for automatic composition |
| Imagination and choice | SimPy interventions and optimal expected utility | Multi-step planning and procedural decision trees |
| Motivation | Goal priorities, decomposition and automatic gap recovery | General drives, competing objectives and homeostasis |
| Metacognition | Forecasts, reviews, adaptive source selection and bounded stage routing | Evaluate route quality against later outcomes and computational cost |
| Capability access | Provider registry and local MCP evidence lookup | Broader module discovery |
| Language | Profile-based requests, bounded conversational focus and cited explanations | Broader interpretation and dialogue |

## First language milestone

The [language profile](../README.md#local-language-explanations) runs a read-only explanation service for one plan ID and workspace.
Follow the plan's references to its prediction if present, belief, symbolic
reflection, source facts and observation. Include the route and any linked
outcome. Bound retrieval to this workspace and treat retrieved text as data.
Have the model cite item IDs for claims and distinguish estimates from
verified outcomes. Validate cited IDs and render numerical values from
the underlying records. When a reference is missing, identify the gap.

A useful acceptance test asks why a particular action was recommended.
Compare direct and simulated plans. Verify that the answer identifies
the chosen method, budget, alternatives and supporting evidence, and
that no workspace item or external action is created.

[Natural-language decision requests](../README.md#natural-language-decision-requests) now support read-only previews and explicit submission through the language service.
