# ModularAI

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

## Proposed module contract

Use the UTF-8 workspace_id as the Kafka key and UTF-8 JSON as the value.
For example, publish this observation with key demo.

~~~json
{"id":"da277e68-5cd5-49af-96e2-53038524e473","workspace_id":"demo","source":"sensor","type":"observation.v1","data":{"text":"The meeting moved to Friday."}}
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

## Next milestone

Implement a coordinator that selects candidates, persists workspace state
and an outbox in one PostgreSQL transaction, then publishes selected updates.
Keep symbolic reasoning in ontological_memory. Its current SurrealDB storage
can evolve independently behind the adapter. No database, reasoning service,
MCP server or selection policy is deployed by this chart.
