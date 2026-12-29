# Local setup: Kubernetes Investigation Agent

This repository contains a local Kubernetes investigation agent built with
ADK Python and `agents-cli`.

The current runtime uses:

- Local Ollama
- Model `ollama_chat/qwen3:4b`
- Host `kubectl`
- Kubernetes context `kind-aiagent-k8s-cluster`
- ADK Development UI on port 8080

No Google API key or Google Cloud credentials are required for the current
local workflow.

## Prerequisites

- Ubuntu or WSL2 Ubuntu
- Git
- Python 3.11-3.13
- `uv`
- `kubectl`
- A working kind cluster named `kind-aiagent-k8s-cluster`
- Ollama
- `qwen3:4b` available in Ollama
- `agents-cli` 1.19.0 or compatible
- Node.js 18+ and `npx` for `agents-cli setup`

## 1. Install system packages

```bash
sudo apt update
sudo apt install -y curl git nodejs npm
node -v
npx --version
```

## 2. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"
uv --version
```

## 3. Install Ollama

Install Ollama using the official installer for your platform, then verify:

```bash
ollama --version
curl -sS http://127.0.0.1:11434/api/tags
```

Pull the current agent model:

```bash
ollama pull qwen3:4b
ollama list
```

The model must appear as:

```text
qwen3:4b
```

## 4. Install agents-cli

```bash
uvx google-agents-cli setup
agents-cli --version
```

If `agents-cli` is not on PATH:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

## 5. Clone the repository

```bash
git clone https://github.com/ajitdevops24/ai-agent-kubernetes.git
cd ai-agent-kubernetes
```

## 6. Install project dependencies

```bash
cd k8s-investigator
uv sync
```

Or:

```bash
agents-cli install
```

## 7. Verify Kubernetes access

```bash
kubectl config get-contexts kind-aiagent-k8s-cluster
kubectl --context kind-aiagent-k8s-cluster get nodes
```

The kind cluster must be reachable.

The current agent tools execute read-only `kubectl` commands against:

```text
kind-aiagent-k8s-cluster
```

The context can be changed with:

```bash
K8S_CONTEXT=your-context
```

## 8. Start the local server

From the project directory:

```bash
cd ~/ai-agent-kubernetes/k8s-investigator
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

## 9. Run with agents-cli

For a temporary local server:

```bash
cd ~/ai-agent-kubernetes/k8s-investigator
agents-cli run "What can you do?"
```

For the persistent host server:

```bash
agents-cli run \
  --url http://127.0.0.1:8080 \
  --mode adk \
  "identify issue with pod payments-db-749547ccd-jjdjt"
```

## 10. Systemd persistent local service

The current systemd unit is:

```text
k8s-investigator.service
```

Check:

```bash
systemctl status k8s-investigator.service --no-pager
```

Enable/start:

```bash
sudo systemctl enable --now k8s-investigator.service
```

Restart after code changes:

```bash
sudo systemctl restart k8s-investigator.service
```

Logs:

```bash
journalctl -u k8s-investigator.service -n 100 --no-pager
```

The service binds to:

```text
127.0.0.1:8080
```

It uses the project virtual environment and local Ollama.

## 11. Health and readiness

```bash
curl -sS http://127.0.0.1:8080/healthz
curl -sS -i http://127.0.0.1:8080/readyz
```

`/readyz` verifies:

- Ollama is reachable
- `qwen3:4b` is available
- `kubectl` is available
- The configured Kubernetes context can list pods

## 12. Kubernetes RBAC

The investigator service account manifests are stored under:

```text
k8s-investigator/deployment/kubernetes/
```

Apply:

```bash
kubectl --context kind-aiagent-k8s-cluster apply -f \
  ~/ai-agent-kubernetes/k8s-investigator/deployment/kubernetes/
```

The dedicated identity is:

```text
system:serviceaccount:default:k8s-investigator
```

The ClusterRole permits read-only:

- Pods
- Pod logs
- Events
- Deployments
- ReplicaSets

It does not permit create/update/delete or Secrets access.

## 13. Dedicated kubeconfig token

The practice kubeconfig is:

```text
/home/ajit/.kube/k8s-investigator.config
```

The current practice token is 24 hours. Tomorrow or whenever it expires:

```bash
TOKEN=$(kubectl create token k8s-investigator \
  -n default \
  --duration=24h \
  -o jsonpath='{.status.token}')

kubectl config set-credentials k8s-investigator \
  --token="$TOKEN" \
  --kubeconfig=/home/ajit/.kube/k8s-investigator.config
```

Verify:

```bash
kubectl --kubeconfig=/home/ajit/.kube/k8s-investigator.config \
  --context kind-aiagent-k8s-cluster \
  auth can-i get pods -n default
```

Expected:

```text
yes
```

## 14. Tests and evaluation

Run unit/integration tests:

```bash
cd ~/ai-agent-kubernetes/k8s-investigator
uv run pytest tests/unit tests/integration
```

Run local Ollama evaluation:

```bash
agents-cli eval run
```

The current eval configuration contains a local Ollama judge and a
Google-based judge. For a fully local evaluation, run only the local
Ollama metric or disable the Google-based custom metric.

## Security

- Never commit `.env`, kubeconfig files, tokens, credentials, or private keys.
- Keep the server bound to `127.0.0.1` for local-only use.
- Use a reverse proxy with authentication/TLS before LAN/shared access.
- Use the dedicated read-only service account kubeconfig for the agent.
- Do not grant cluster-admin, Secrets access, or create/update/delete permissions.
