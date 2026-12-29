# Kubernetes Investigation Agent

A read-only Kubernetes investigation agent built with ADK Python,
`agents-cli`, local Ollama, and host `kubectl`.

The agent investigates a live Kubernetes cluster and produces a grounded
Markdown report using:

- Pod status
- Current pod logs
- Pod events
- Deployment rollout history

Current local model:

```text
ollama_chat/qwen3:4b
```

Current Kubernetes context:

```text
kind-aiagent-k8s-cluster
```

## Project history

The project began as a simple Kubernetes log investigation agent. The exact
original prompts are kept in:

```text
INITIAL_PROMPTS.md
```

## Browser screenshots

The current browser evidence is stored under:

```text
screenshots/
```

- [`agent-status-tool.png`](./screenshots/agent-status-tool.png) — status tool
  response with current Running, previous OOMKilled, exit 137, and restart
  count.
- [`agent-4b-diagnosis.png`](./screenshots/agent-4b-diagnosis.png) — 4b model
  full workflow with status, logs, events, and deployment history.
- [`agent-nginx-crashloopbackoff.png`](./screenshots/agent-nginx-crashloopbackoff.png)
  — nginx live pod investigation with image pull failure evidence.

### Status tool output

![Pod status tool output](./screenshots/agent-status-tool.png)

### Full 4b workflow

![4b full tool workflow](./screenshots/agent-4b-diagnosis.png)

### Nginx ImagePullBackOff workflow

![Nginx ImagePullBackOff workflow](./screenshots/agent-nginx-crashloopbackoff.png)

The project evolved from file/log input to live read-only Kubernetes tools.
The current agent uses live `kubectl` commands instead of reading a local log
file as the primary input.

## Current behavior

For a pod investigation, the agent:

1. Calls `get_pod_status`
2. Calls `get_pod_logs`
3. Calls `get_pod_events`
4. Calls `get_deployment_history` when a deployment name is known
5. Produces a report with:
   - Root cause
   - Quoted evidence
   - Next steps
   - Confidence

The agent is read-only. It does not create/update/delete Kubernetes resources.

## Tools

| Tool | Purpose |
|---|---|
| `get_pod_status` | Pod phase, container state, last state, restart count |
| `get_pod_logs` | Current pod logs; falls back to previous container logs |
| `get_pod_events` | Kubernetes events for a pod |
| `get_deployment_history` | Deployment rollout history |

The tools execute `kubectl` without a shell and validate resource names.

## Architecture

```text
Browser / ADK Dev UI
        |
        v
FastAPI + ADK
        |
        v
Kubernetes Investigation Agent
        |
        v
Python tools
        |
        v
kubectl --> kind Kubernetes cluster

Ollama --> qwen3:4b
```

Detailed runtime flow:

```text
Browser / ADK Dev UI
    |
    | HTTP localhost:8080
    v
FastAPI app.fast_api_app:app
    |
    +--> /healthz
    +--> /readyz
    +--> /dev-ui
    +--> /run_sse
    +--> /apps/app
    |
    | ADK App / Runner
    v
k8s_investigator Agent
    |
    +--> Ollama 127.0.0.1:11434
    |       |
    |       +--> qwen3:4b
    |
    +--> Tool calls
            |
            +--> get_pod_status
            +--> get_pod_logs
            +--> get_pod_events
            +--> get_deployment_history
                    |
                    | subprocess kubectl, shell=False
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

Systemd process management:

```text
ollama.service
    |
    +--> k8s-investigator.service
             |
             +--> uvicorn app.fast_api_app:app
                      |
                      +--> 127.0.0.1:8080
```

The host-local server uses:

```text
127.0.0.1:8080
```

The browser UI:

```text
http://127.0.0.1:8080/dev-ui/?app=app
```

## Local setup

See the repository root:

```text
SETUP.md
```

Quick start:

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

## Temporary agents-cli server

```bash
agents-cli run "What can you do?"
```

For the persistent host server:

```bash
agents-cli run \
  --url http://127.0.0.1:8080 \
  --mode adk \
  "identify issue with pod payments-db-749547ccd-jjdjt"
```

## Systemd local service

The host-local service is:

```text
k8s-investigator.service
```

Check:

```bash
systemctl status k8s-investigator.service --no-pager
```

Restart:

```bash
sudo systemctl restart k8s-investigator.service
```

Logs:

```bash
journalctl -u k8s-investigator.service -n 100 --no-pager
```

The service:

- Runs as `ajit`
- Uses the project virtual environment
- Uses local Ollama
- Binds to `127.0.0.1:8080`
- Restarts after unexpected failures
- Starts after Ollama

## Health and readiness

```bash
curl -sS http://127.0.0.1:8080/healthz
curl -sS -i http://127.0.0.1:8080/readyz
```

`/healthz` confirms the FastAPI process is alive.

`/readyz` confirms:

- Ollama is reachable
- `qwen3:4b` is available
- `kubectl` is available
- The configured Kubernetes context can list pods

## Kubernetes RBAC

Manifests:

```text
deployment/kubernetes/
├── serviceaccount.yaml
├── clusterrole.yaml
└── clusterrolebinding.yaml
```

Apply:

```bash
kubectl --context kind-aiagent-k8s-cluster apply -f \
  deployment/kubernetes/
```

Dedicated identity:

```text
system:serviceaccount:default:k8s-investigator
```

Permissions:

- Pods: get/list
- Pod logs: get
- Events: get/list/watch
- Deployments: get/list
- ReplicaSets: get/list

The identity cannot create/update/delete resources or read Secrets.

## Practice kubeconfig token

Dedicated kubeconfig:

```text
/home/ajit/.kube/k8s-investigator.config
```

The practice token is 24 hours. Renew:

```bash
TOKEN=$(kubectl create token k8s-investigator \
  -n default \
  --duration=24h \
  -o jsonpath='{.status.token}')

kubectl config set-credentials k8s-investigator \
  --token="$TOKEN" \
  --kubeconfig=/home/ajit/.kube/k8s-investigator.config
```

After renewal:

```bash
sudo systemctl restart k8s-investigator.service
curl -sS -i http://127.0.0.1:8080/readyz
```

## Evaluation

Local Ollama evaluation:

```bash
agents-cli eval run
```

The eval configuration contains a local Ollama judge and a Google-based
custom judge. For a fully local evaluation, run only the local Ollama metric
or disable the Google-based metric.

The original project prompts requested:

- Five Kubernetes incident test cases
- Trace generation
- Scorecard grading

The existing evaluation dataset and trace/grade artifacts are kept for
historical project work.

## Tests

```bash
uv run pytest tests/unit tests/integration
```

Some older tests reference the original file-input implementation and may
need updating to the current live Kubernetes tools.

## Project structure

```text
k8s-investigator/
├── app/
│   ├── agent.py
│   ├── tools.py
│   ├── fast_api_app.py
│   └── app_utils/
├── deployment/kubernetes/
├── tests/
├── sample_logs/
├── agents-cli-manifest.yaml
├── pyproject.toml
├── uv.lock
└── README.md
```

## Security and limits

- The server is local-only on `127.0.0.1`.
- The current server has no application authentication.
- For LAN/shared access, add a reverse proxy with authentication/TLS.
- The dedicated kubeconfig is practice RBAC, not workload identity.
- The 24-hour token requires renewal.
- Sessions are currently in-memory; server restart may lose conversations.
- MCP is not required because the agent directly uses its Python tools.
- Cross-session memory is optional and not required for current incident diagnosis.
