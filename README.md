# AI Agent Kubernetes

Local Kubernetes investigation projects and sample workloads.

## Repository contents

| Path | Purpose |
|---|---|
| [`k8s-investigator/`](./k8s-investigator/) | ADK Python Kubernetes investigation agent |
| [`payments-app/`](./payments-app/) | Sample MySQL workload used for live pod investigation |
| [`SETUP.md`](./SETUP.md) | Local Ollama, kind, kubectl, agents-cli, systemd, and RBAC setup |
| [`k8s-investigator/README.md`](./k8s-investigator/README.md) | Agent architecture, tools, run commands, evaluation, and security |
| [`k8s-investigator/INITIAL_PROMPTS.md`](./k8s-investigator/INITIAL_PROMPTS.md) | Exact original Antigravity/agents-cli prompts |
| [`k8s-investigator/screenshots/`](./k8s-investigator/screenshots/) | Browser evidence from the local agent |

## Current agent

The current local agent uses:

- ADK Python
- Local Ollama
- `qwen3:4b`
- Host `kubectl`
- Kind context `kind-aiagent-k8s-cluster`
- ADK Dev UI at `http://127.0.0.1:8080/dev-ui/?app=app`

The agent is read-only and investigates:

- Pod status
- Current pod logs
- Pod events
- Deployment rollout history

## Detailed architecture

```text
User browser
    |
    | HTTP localhost
    v
ADK Dev UI (/dev-ui)
    |
    | ADK /run_sse API
    v
FastAPI app (app.fast_api_app:app)
    |
    | ADK App / Runner
    v
k8s_investigator Agent
    |
    +--> Local Ollama (127.0.0.1:11434)
    |       |
    |       +--> qwen3:4b
    |
    +--> Python tools
            |
            +--> get_pod_status
            +--> get_pod_logs
            +--> get_pod_events
            +--> get_deployment_history
                    |
                    | subprocess kubectl (no shell)
                    v
Dedicated kubeconfig
/home/ajit/.kube/k8s-investigator.config
                    |
                    | ServiceAccount token
                    v
Kubernetes API server
kind-aiagent-k8s-cluster
                    |
                    +--> Pod status/logs/events
                    +--> Deployment/ReplicaSet history
```

Systemd manages the host-local FastAPI process:

```text
ollama.service
    |
    +--> k8s-investigator.service
             |
             +--> uvicorn app.fast_api_app:app
                      |
                      +--> 127.0.0.1:8080
```

The dedicated service account is:

```text
system:serviceaccount:default:k8s-investigator
```

The ClusterRole permits read-only pod, pod-log, event, deployment, and
ReplicaSet access. It does not permit create/update/delete or Secrets access.

## Browser output screenshots

### Pod status tool

![Pod status tool output](./k8s-investigator/screenshots/agent-status-tool.png)

The status response shows the pod currently Running, previous container
OOMKilled, exit code 137, and restart count 14.

### Full 4b workflow

![4b full tool workflow](./k8s-investigator/screenshots/agent-4b-diagnosis.png)

The 4b model workflow calls status, logs, events, and deployment history,
then produces a grounded OOM diagnosis.

### Nginx ImagePullBackOff workflow

![Nginx ImagePullBackOff workflow](./k8s-investigator/screenshots/agent-nginx-crashloopbackoff.png)

The browser output shows a live nginx pod investigation with pod logs, events,
and deployment history. The agent identifies an image pull failure and
recommends checking the deployment image tag and registry access.

## Quick start

```bash
cd k8s-investigator
uv sync
ollama pull qwen3:4b
kubectl --context kind-aiagent-k8s-cluster get nodes
.venv/bin/uvicorn app.fast_api_app:app \
  --host 127.0.0.1 \
  --port 8080
```

Open:

```text
http://127.0.0.1:8080/dev-ui/?app=app
```

Test prompt:

```text
identify issue with pod payments-db-749547ccd-jjdjt
```

For complete setup, see [`SETUP.md`](./SETUP.md).
