# Initial project prompts

These are the original prompts used with Antigravity and `agents-cli` while
building the Kubernetes investigation agent.

## 1. Initial agent

```text
Build a simple kubernetes investigation agent in python that takes logs as input to perform investigation. Post investigation it should provide a
detailed analysis with supporting evidence
```

## 2. Live pod logs tool

```text
create a tool with name get_pod_logs that can fetch the logs of a specific kubernetes pod. Going ahead agent should use this tool instead of reading this
log file as input
```

## 3. Pod events tool

```text
create another tool called get_pod_events to fetch the event of specific pod
```

## 4. Deployment history tool

```text
create another tool called get_deployment_history to analyze recent changes in pod version
```

## 5. Evaluation incident cases

```text
Synthesize 5 kubernetes incident test cases for our evaluation dataset related to OOM Killed, CPU throttling, container crash, crashloopbackoff, Readiness/liveness probe,
Incorrect resource request/limits, service has no endpoints, service routes to wrong/healthy pods
```

## 6. Generate traces

```text
execute the agent on our test dataset and generate the traces
```

## 7. Grade traces

```text
Grade the recorded traces and show me the test scorecard.
```
