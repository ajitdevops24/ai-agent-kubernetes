# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import contextlib
import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import AsyncIterator

from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner

from app.app_utils import services
from app.app_utils.a2a import attach_a2a_routes

load_dotenv()
allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)
otel_to_cloud = False
# Cloud Run marks about one request every 10 s per instance as sampled
# (https://cloud.google.com/run/docs/trace), and a load balancer or caller can do
# the same on GKE. The default sampler follows that flag and drops every span of
# the other requests, so record a trace for each request.
os.environ.setdefault("OTEL_TRACES_SAMPLER", "always_on")

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from app.agent import app as adk_app
    from app.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name
    await attach_a2a_routes(
        app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    yield


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    otel_to_cloud=otel_to_cloud,
    lifespan=lifespan,
)
app.title = "k8s-investigator"
app.description = "API for interacting with the Agent k8s-investigator"

@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Return process liveness."""
    return {"status": "alive"}


def _ollama_tags() -> dict[str, object]:
    ollama_base = os.getenv(
        "OLLAMA_API_BASE", "http://127.0.0.1:11434"
    ).rstrip("/")
    with urllib.request.urlopen(
        f"{ollama_base}/api/tags", timeout=3
    ) as response:
        return json.load(response)


def _kubectl_context_reachable() -> bool:
    try:
        proc = subprocess.run(
            [
                "kubectl",
                "--context",
                os.getenv(
                    "K8S_CONTEXT", "kind-aiagent-k8s-cluster"
                ),
                "get",
                "pods",
                "-n",
                "default",
                "--request-timeout=3s",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    return proc.returncode == 0


@app.get("/readyz")
def readyz() -> JSONResponse:
    """Return readiness for Ollama, model, kubectl, and Kubernetes context."""
    ollama_reachable = False
    model_available = False
    model_names: set[str] = set()

    try:
        tags = _ollama_tags()
        ollama_reachable = True
        model_names = {
            str(model.get("name"))
            for model in tags.get("models", [])
            if isinstance(model, dict)
        }
        model_available = "qwen3:1.7b" in model_names
    except (
        json.JSONDecodeError,
        urllib.error.URLError,
        TimeoutError,
        OSError,
    ):
        pass

    try:
        kubectl_proc = subprocess.run(
            ["kubectl", "version", "--client", "--output=json"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        kubectl_available = kubectl_proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        kubectl_available = False

    kubernetes_context_reachable = _kubectl_context_reachable()

    checks = {
        "ollama_reachable": ollama_reachable,
        "model_available": model_available,
        "kubectl_available": kubectl_available,
        "kubernetes_context_reachable": kubernetes_context_reachable,
    }
    ready = all(checks.values())

    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "checks": checks,
        },
    )

# Main execution
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
