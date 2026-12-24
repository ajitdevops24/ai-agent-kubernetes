# Setup: Kubernetes Investigation Agent on Google Cloud

Environment setup for building an AI agent that investigates Kubernetes issues and deploying it to Google Cloud.

Environment: Ubuntu (WSL2). Replace `YOUR_PROJECT_ID` with your own Google Cloud project ID.

## Prerequisites

- Google account with access to Gemini
- Google Cloud project with billing enabled (here: `k8s-investigation-agent`)
- [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (`gcloud`) installed

## 1. System packages

Node.js 18 or higher is needed so that agent skills install through `npx`.

```bash
sudo apt update
sudo apt install -y curl git nodejs npm
node -v
which npx    # on WSL, this must not point to /mnt/c/
```

## 2. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source $HOME/.local/bin/env
```

## 3. Google Cloud authentication

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project YOUR_PROJECT_ID
echo 'export GOOGLE_CLOUD_PROJECT="YOUR_PROJECT_ID"' >> ~/.bashrc
source ~/.bashrc
```

## 4. Install Agents CLI

```bash
uvx google-agents-cli setup
agents-cli login --status
```

## 5. Install Antigravity CLI

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
agy --version
```

## 6. Start working

```bash
git clone <YOUR_REPO_URL> ai-agent-kubernetes
cd ai-agent-kubernetes
agy
```

## Verify

| Command | Expected |
|---|---|
| `node -v` | v18 or higher |
| `agents-cli login --status` | Shows your project |
| `ls ~/.agents/skills` | `google-agents-cli-*` folders |
| `agy --version` | A version number |

## Troubleshooting

| Problem | Fix |
|---|---|
| `'npx' is not installed or not on PATH` | Do step 1, then run `agents-cli setup` again |
| `uvx: command not found` | Do step 2 |
| `agents-cli` or `agy` not found | `export PATH="$HOME/.local/bin:$PATH"` |

## Security

Never commit credentials, service account keys, `.env` files or kubeconfig files.
