"""Minimal, read-only kubectl tools for investigating a live Kubernetes cluster."""

from __future__ import annotations

import os
import json
import re
import subprocess
from typing import Any

K8S_CONTEXT = os.getenv(
    "K8S_CONTEXT", "kind-aiagent-k8s-cluster"
)
KUBECTL_TIMEOUT_SECONDS = 15
MAX_OUTPUT_CHARS = 8000
MAX_TAIL_LINES = 200

_K8S_DNS_SUBDOMAIN_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")
_K8S_DNS_LABEL_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        re.compile(r"(?i)\b(Bearer\s+)(?!\[REDACTED\])[A-Za-z0-9._\-+/=]{8,}"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
        ),
        "[REDACTED_JWT]",
    ),
    (
        re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|AKIA[0-9A-Z]{16})\b"),
        "[REDACTED_KEY]",
    ),
    (
        re.compile(
            r"""(?i)\b(password|passwd|client_secret|api[_-]?key|access[_-]?token|auth[_-]?token|secret|token)\s*([=:])\s*(['"]?)(?!\[REDACTED)[^\s'",;}{]{4,}\3"""
        ),
        r"\1\2\3[REDACTED]\3",
    ),
]

_NO_LOGS_MARKERS = (
    "is waiting to start",
    "containercreating",
    "imagepullbackoff",
    "errimagepull",
    "createcontainerconfigerror",
    "podinitializing",
    "has not started",
)


def _redact_secrets(text: str) -> tuple[str, int]:
    """Redact common credentials/tokens before returning output to the LLM."""
    total = 0
    for pattern, replacement in _SECRET_PATTERNS:
        text, count = pattern.subn(replacement, text)
        total += count
    return text, total


def _limit_output(text: str, *, keep_tail: bool = True) -> tuple[str, bool]:
    """Bound text length to MAX_OUTPUT_CHARS."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False
    if keep_tail:
        return text[-MAX_OUTPUT_CHARS:], True
    return text[:MAX_OUTPUT_CHARS], True


def _validate_inputs(name: str, namespace: str) -> tuple[str, str] | dict[str, str]:
    """Validate Kubernetes resource name and namespace (also blocks flag injection)."""
    clean_name = name.strip() if name else ""
    clean_ns = namespace.strip() if namespace else "default"

    if (
        not clean_name
        or len(clean_name) > 253
        or not _K8S_DNS_SUBDOMAIN_RE.match(clean_name)
    ):
        return {
            "status": "error",
            "error_type": "invalid_input",
            "message": f"Invalid resource name: {name!r}.",
        }
    if len(clean_ns) > 63 or not _K8S_DNS_LABEL_RE.match(clean_ns):
        return {
            "status": "error",
            "error_type": "invalid_input",
            "message": f"Invalid namespace: {namespace!r}.",
        }
    return clean_name, clean_ns


def _run_kubectl(args: list[str]) -> tuple[bool, str, str]:
    """Execute a read-only kubectl command without a shell."""
    cmd = ["kubectl", "--context", K8S_CONTEXT, *args]
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=KUBECTL_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return False, "", "kubectl binary not found on PATH."
    except subprocess.TimeoutExpired:
        return False, "", f"kubectl timed out after {KUBECTL_TIMEOUT_SECONDS}s."
    except OSError as exc:
        return False, "", f"Failed to run kubectl: {exc}"
    return proc.returncode == 0, proc.stdout or "", proc.stderr or ""

def get_pod_status(name: str, namespace: str = "default") -> dict[str, Any]:
    """Fetch pod phase, container state, last state, and restart count."""
    validated = _validate_inputs(name, namespace)
    if isinstance(validated, dict):
        return validated

    clean_name, clean_ns = validated
    source = f"k8s://{K8S_CONTEXT}/{clean_ns}/pods/{clean_name}/status"

    ok, stdout, stderr = _run_kubectl(
        ["get", "pod", clean_name, "-n", clean_ns, "-o", "json"]
    )
    if not ok:
        limited_err, _ = _limit_output(stderr, keep_tail=True)
        return {
            "status": "error",
            "error_type": "kubectl_error",
            "source": source,
            "message": limited_err or "kubectl get pod failed.",
        }

    try:
        pod = json.loads(stdout)
    except json.JSONDecodeError:
        return {
            "status": "error",
            "error_type": "invalid_json",
            "source": source,
            "message": "kubectl returned invalid pod JSON.",
        }

    pod_status = pod.get("status", {})
    containers: list[dict[str, Any]] = []

    for container in pod_status.get("containerStatuses", []):
        containers.append(
            {
                "name": container.get("name"),
                "ready": container.get("ready"),
                "restart_count": container.get("restartCount"),
                "state": container.get("state", {}),
                "last_state": container.get("lastState", {}),
            }
        )

    return {
        "status": "ok",
        "source": source,
        "name": clean_name,
        "namespace": clean_ns,
        "pod_phase": pod_status.get("phase"),
        "container_statuses": containers,
    }

def get_pod_logs(name: str, namespace: str = "default") -> dict[str, Any]:
    """Fetch recent logs for a pod (read-only) using kubectl.

    Falls back once to previous container logs if the current container has no
    output yet. If the pod has not started (for example ImagePullBackOff or
    ContainerCreating), returns `no_logs: True` so the agent uses events and
    deployment history instead.

    Args:
        name: Pod name.
        namespace: Kubernetes namespace (defaults to "default").
    """
    validated = _validate_inputs(name, namespace)
    if isinstance(validated, dict):
        return validated
    clean_name, clean_ns = validated
    source = f"k8s://{K8S_CONTEXT}/{clean_ns}/pods/{clean_name}/logs"

    base_args = [
        "logs",
        clean_name,
        "-n",
        clean_ns,
        f"--tail={MAX_TAIL_LINES}",
        "--timestamps",
    ]
    ok, stdout, stderr = _run_kubectl(base_args)
    previous = False

    if ok and not stdout.strip():
        prev_ok, prev_stdout, _ = _run_kubectl([*base_args, "--previous"])
        if prev_ok and prev_stdout.strip():
            stdout = prev_stdout
            previous = True

    if not ok:
        redacted_err, redactions = _redact_secrets(stderr.strip())
        limited_err, truncated = _limit_output(redacted_err)
        if any(marker in limited_err.lower() for marker in _NO_LOGS_MARKERS):
            return {
                "status": "ok",
                "source": source,
                "name": clean_name,
                "namespace": clean_ns,
                "previous": False,
                "no_logs": True,
                "redactions_applied": redactions,
                "truncated": truncated,
                "logs": "",
                "message": (
                    f"{limited_err} Use get_pod_events and get_deployment_history instead."
                ),
            }
        return {
            "status": "error",
            "error_type": "kubectl_error",
            "source": source,
            "redactions_applied": redactions,
            "message": limited_err or "kubectl logs failed.",
        }

    if not stdout.strip():
        return {
            "status": "ok",
            "source": source,
            "name": clean_name,
            "namespace": clean_ns,
            "previous": previous,
            "no_logs": True,
            "redactions_applied": 0,
            "truncated": False,
            "logs": "",
            "message": (
                "No logs available for this pod (current or previous container). "
                "Use get_pod_events and get_deployment_history instead."
            ),
        }

    redacted, redactions = _redact_secrets(stdout.strip())
    limited, truncated = _limit_output(redacted, keep_tail=True)
    return {
        "status": "ok",
        "source": source,
        "name": clean_name,
        "namespace": clean_ns,
        "previous": previous,
        "no_logs": False,
        "redactions_applied": redactions,
        "truncated": truncated,
        "logs": limited,
    }


def get_pod_events(name: str, namespace: str = "default") -> dict[str, Any]:
    """Fetch Kubernetes events for a pod (read-only) using kubectl.

    Args:
        name: Pod name.
        namespace: Kubernetes namespace (defaults to "default").
    """
    validated = _validate_inputs(name, namespace)
    if isinstance(validated, dict):
        return validated
    clean_name, clean_ns = validated
    source = f"k8s://{K8S_CONTEXT}/{clean_ns}/pods/{clean_name}/events"

    ok, stdout, stderr = _run_kubectl(
        [
            "get",
            "events",
            "-n",
            clean_ns,
            "--field-selector",
            f"involvedObject.kind=Pod,involvedObject.name={clean_name}",
            "--sort-by=.lastTimestamp",
        ]
    )
    if not ok:
        redacted_err, redactions = _redact_secrets(stderr.strip())
        limited_err, _ = _limit_output(redacted_err)
        return {
            "status": "error",
            "error_type": "kubectl_error",
            "source": source,
            "redactions_applied": redactions,
            "message": limited_err or "kubectl get events failed.",
        }

    text = stdout.strip()
    if not text or text.lower().startswith("no resources found"):
        return {
            "status": "ok",
            "source": source,
            "name": clean_name,
            "namespace": clean_ns,
            "no_events": True,
            "redactions_applied": 0,
            "truncated": False,
            "events": "",
            "message": f"No events found for pod {clean_ns}/{clean_name}.",
        }

    redacted, redactions = _redact_secrets(text)
    limited, truncated = _limit_output(redacted, keep_tail=True)
    return {
        "status": "ok",
        "source": source,
        "name": clean_name,
        "namespace": clean_ns,
        "no_events": False,
        "redactions_applied": redactions,
        "truncated": truncated,
        "events": limited,
    }


def get_deployment_history(name: str, namespace: str = "default") -> dict[str, Any]:
    """Fetch rollout revision history for a Deployment (read-only) using kubectl.

    Args:
        name: Deployment name (not a pod name).
        namespace: Kubernetes namespace (defaults to "default").
    """
    validated = _validate_inputs(name, namespace)
    if isinstance(validated, dict):
        return validated
    clean_name, clean_ns = validated
    source = f"k8s://{K8S_CONTEXT}/{clean_ns}/deployments/{clean_name}/history"

    ok, stdout, stderr = _run_kubectl(
        ["rollout", "history", f"deployment/{clean_name}", "-n", clean_ns]
    )
    if not ok:
        redacted_err, redactions = _redact_secrets(stderr.strip())
        limited_err, _ = _limit_output(redacted_err)
        return {
            "status": "error",
            "error_type": "kubectl_error",
            "source": source,
            "redactions_applied": redactions,
            "message": (
                f"{limited_err or 'kubectl rollout history failed.'} "
                "(Ensure `name` is a Deployment name.)"
            ),
        }

    redacted, redactions = _redact_secrets(stdout.strip())
    limited, truncated = _limit_output(redacted, keep_tail=True)
    return {
        "status": "ok",
        "source": source,
        "name": clean_name,
        "namespace": clean_ns,
        "redactions_applied": redactions,
        "truncated": truncated,
        "history": limited,
    }
