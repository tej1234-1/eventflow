# Architecture

## Data flow

Browser (Next.js static) → FastAPI → PostgreSQL (or SQLite locally)
                                           ↓
                                    durable worker
                                           ↓
                         run state, step checkpoints, audit

A workflow is a validated DAG with one trigger and at least one finish; each nonterminal node has its required outgoing edges. Conditions use named true/false edges. Every node is reachable and cycles are rejected. Configuration is data, never executed as Python or JavaScript.

Events are accepted as bounded JSON. Every new execution snapshots the graph and revision: modifying the workflow cannot modify already queued work. A workspace-scoped row lock serializes quota accounting and idempotent enqueue in PostgreSQL. The workflow/key pair is unique. Reusing a key with another payload fails instead of silently merging different events.

The worker claims an available run using a short-lived lease. A fencing token prevents a previous claim from updating a run after a later claim or cancellation. Each committed step updates state and inserts a step log in the same transaction. Waiting nodes release the worker until their due time. Transient simulated failures retry after exponential backoff; repeated failures go to dead letter. Owners can requeue or cancel.

One polling worker is embedded in the API process by default. A standalone worker is available as `python -m eventflow.engine` (set WORKER_ENABLED=false for web workers separately). The local SQLite profile is not a parallel-worker benchmark. PostgreSQL locking, cloud proxy behavior, outage simulations and realistic load tests are required before a production-grade deployment.

## Demonstration

1. Register an example workspace using a unique dummy email and password.
2. Create the example order routing workflow. View the graph; drag a node and save.
3. Submit an order with customer and total fields; wait for outcome. Inspect steps and result.
4. Submit a low value order and compare the condition branch.
5. Generate a webhook key. Send a JSON event using the provided curl example with an idempotency key; resend exactly the same event and observe the same run ID.
6. In a fresh private window, create another workspace; check that runs and workflows cannot be seen there.
7. Invite a member, accept that invite in a private window, and verify owner controls are absent.

## Operational limitations

- No outbound actions, sensitive data, third-party connections or email delivery.
- No production migration framework, automatic backups or dedicated observability service.
- The cloud Blueprint prunes terminal execution and audit history after 7 days. Local mode retains history by default. Idempotency retention is tied to the retained run; active runs are not pruned. Maintain backups and monitor storage for long-term use.
- No dedicated UI pagination beyond latest 50 executions. API supports offset/limit.
- Free host sleep means scheduled executions may be delayed. 
