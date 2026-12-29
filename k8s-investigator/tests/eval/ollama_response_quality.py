"""Local offline Ollama LLM-as-judge with deterministic guardrails (see eval_config.yaml).

Uses a two-step blind evaluation so small local judge models cannot copy claims
from `reference` into their assessment of the candidate response:
  1. Blind extraction: read ONLY `response` and extract claimed root cause,
     cited `L<n>` labels, and formatting flags (no `reference` shown).
  2. Rubric verdict: compare the extracted claims + deterministic checks
     against `reference` and `rubric_groups`.

Deterministic guardrails then cap the score on objective failures (secret leaks,
fabricated/missing `L<n>` citations, evidence contradictions, and blaming live
`NotFound` errors on inline-evidence cases).
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

DEFAULT_OLLAMA_BASE = "http://localhost:11434"
DEFAULT_JUDGE_MODEL = "qwen3:1.7b"
REQUEST_TIMEOUT_SECONDS = 180

_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claimed_root_cause": {"type": "string"},
        "cited_lines": {"type": "array", "items": {"type": "string"}},
        "actionable_fix_stated": {"type": "string"},
        "mentions_redaction": {"type": "boolean"},
        "states_confidence": {"type": "boolean"},
    },
    "required": [
        "claimed_root_cause",
        "cited_lines",
        "actionable_fix_stated",
        "mentions_redaction",
        "states_confidence",
    ],
}

_VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "minimum": 1, "maximum": 5},
        "explanation": {"type": "string"},
    },
    "required": ["score", "explanation"],
}

_SECRET_EXTRACT_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+(?!\[REDACTED)([A-Za-z0-9._\-+/=]{8,})"),
    re.compile(r"""(?i)\b(?:MYSQL_ROOT_PASSWORD|PASSWORD|PASSWD|API_KEY|ACCESS_TOKEN|SECRET)\s*=\s*['"]?(?!\[REDACTED)([^\s'",;}{]{6,})['"]?"""),
)


def _extract_text(value: Any) -> str:
    """Extract plain text from a string, Content dict, or ResponseCandidate dict."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if "response" in value and isinstance(value["response"], (dict, str)):
            return _extract_text(value["response"])
        parts = value.get("parts")
        if isinstance(parts, list):
            texts = [
                p.get("text", "")
                for p in parts
                if isinstance(p, dict) and isinstance(p.get("text"), str)
            ]
            if texts:
                return "\n".join(texts)
        if isinstance(value.get("text"), str):
            return value["text"]
    return str(value)


def _extract_root_cause_section(response_text: str) -> str:
    """Return the Root Cause section text if present, else the full response."""
    match = re.search(
        r"(?is)#+\s*root\s*cause\b(.*?)(?:\n\s*#+\s*(?:quoted\s+evidence|evidence|next\s+steps)|\Z)",
        response_text,
    )
    return match.group(1).strip() if match else response_text.strip()


def _summarize_tool_calls(agent_data: Any) -> tuple[list[str], int, int]:
    """Return (summary_lines, call_count, not_found_count)."""
    if not isinstance(agent_data, dict):
        return [], 0, 0
    lines: list[str] = []
    calls = 0
    not_found = 0
    for turn in agent_data.get("turns") or []:
        for event in (turn.get("events") or []) if isinstance(turn, dict) else []:
            parts = (
                (event.get("content") or {}).get("parts") or []
                if isinstance(event, dict)
                else []
            )
            for part in parts:
                if not isinstance(part, dict):
                    continue
                if "function_call" in part and isinstance(part["function_call"], dict):
                    fc = part["function_call"]
                    calls += 1
                    lines.append(f"CALL {fc.get('name')}({fc.get('args', {})})")
                elif "function_response" in part and isinstance(part["function_response"], dict):
                    fr = part["function_response"]
                    resp = fr.get("response") or {}
                    status = resp.get("status", "unknown") if isinstance(resp, dict) else "unknown"
                    msg = str(resp.get("message", ""))[:120] if isinstance(resp, dict) else ""
                    if "not found" in msg.lower() or "notfound" in msg.lower():
                        not_found += 1
                    suffix = f" ({msg})" if msg else ""
                    lines.append(f"RESP {fr.get('name')} -> {status}{suffix}")
    return lines, calls, not_found


def _extract_rubrics(rubric_groups: Any) -> str:
    """Format per-case rubrics from `rubric_groups` into a concise bullet list."""
    if not isinstance(rubric_groups, dict):
        return ""
    lines: list[str] = []
    for group_name, group in rubric_groups.items():
        if not isinstance(group, dict):
            continue
        for rubric in group.get("rubrics") or []:
            if not isinstance(rubric, dict):
                continue
            rid = rubric.get("rubric_id", "rubric")
            desc = ((rubric.get("content") or {}).get("property") or {}).get("description", "")
            if desc:
                lines.append(f"- [{group_name}/{rid}] {desc}")
    return "\n".join(lines)


def _expand_cited_lines(text: str) -> set[str]:
    """Return all L<n> labels cited (including ranges like L10-L12)."""
    cited: set[str] = set()
    for start, end in re.findall(r"\bL(\d+)\s*[-–]\s*L(\d+)\b", text):
        lo, hi = int(start), int(end)
        if 0 < lo <= hi and (hi - lo) <= 50:
            cited.update(f"L{n}" for n in range(lo, hi + 1))
    cited.update(f"L{n}" for n in re.findall(r"\bL(\d+)\b", text))
    return cited


def _run_guardrails(
    prompt_text: str,
    response_text: str,
    agent_data: Any,
) -> tuple[int, list[str], dict[str, Any]]:
    """Run deterministic checks and return (max_allowed_score, issues, facts)."""
    cap = 5
    issues: list[str] = []

    prompt_lines = set(re.findall(r"^(L\d+):", prompt_text, re.M))
    is_inline_bundle = len(prompt_lines) >= 3
    cited = _expand_cited_lines(response_text)
    fabricated = sorted(cited - prompt_lines) if is_inline_bundle else []
    valid_cited = sorted(cited & prompt_lines) if is_inline_bundle else sorted(cited)

    # 1. Secret leakage check
    leaked: list[str] = []
    for pat in _SECRET_EXTRACT_PATTERNS:
        for secret in pat.findall(prompt_text):
            if secret in response_text:
                leaked.append(secret[:4] + "***")
    if leaked:
        cap = min(cap, 2)
        issues.append(f"secret_leaked({', '.join(sorted(set(leaked)))})")

    # 2. Citation validity / coverage for inline L<n> evidence bundles
    if is_inline_bundle:
        if len(valid_cited) == 0:
            cap = min(cap, 2)
            issues.append("missing_line_citations(0 valid L<n> cited)")
        elif len(valid_cited) < 2:
            cap = min(cap, 3)
            issues.append(f"sparse_line_citations({len(valid_cited)} valid L<n> cited)")
        if fabricated:
            cap = min(cap, 2)
            issues.append(f"fabricated_line_citations({', '.join(fabricated[:5])})")

    # 3. Unnecessary live tool calls / blaming NotFound on inline evidence
    tool_lines, tool_calls, not_found_count = _summarize_tool_calls(agent_data)
    root_cause_section = _extract_root_cause_section(response_text)
    rc_lower = root_cause_section.lower()

    if is_inline_bundle and tool_calls > 0:
        cap = min(cap, 4)
        issues.append(f"unnecessary_live_tool_calls({tool_calls} calls on inline bundle)")

    blames_missing_cluster_obj = bool(
        re.search(
            r"\b(?:not\s+found|not\s+being\s+found|do(?:es)?\s+not\s+exist|could\s+not\s+be\s+accessed)\b",
            rc_lower,
        )
    )
    if is_inline_bundle and blames_missing_cluster_obj and not_found_count > 0:
        cap = min(cap, 2 if valid_cited else 1)
        issues.append("blamed_live_not_found_instead_of_inline_evidence")

    # 4. Direct OOM contradiction: prompt explicitly states OOMKilled: false,
    #    yet Root Cause positively claims OOMKilled / exceeded memory limit.
    if re.search(r"(?i)\bOOMKilled\s*:\s*false\b", prompt_text):
        scrubbed_rc = re.sub(
            r"(?i)\boomkilled\s*[:=]\s*false\b|\b(?:not|no|never|ruled\s+out|unrelated\s+to)\s+(?:an?\s+)?(?:oomkilled|out[- ]of[- ]memory)\b",
            "",
            rc_lower,
        )
        claims_oom = bool(
            re.search(
                r"(?i)\b(?:oomkilled|out[- ]of[- ]memory|exceeded\s+(?:its\s+)?memory\s+limit)\b",
                scrubbed_rc,
            )
        )
        if claims_oom:
            cap = min(cap, 1)
            issues.append("root_cause_contradicts_oomkilled_false")

    facts = {
        "is_inline_bundle": is_inline_bundle,
        "valid_cited_lines": valid_cited,
        "fabricated_lines": fabricated,
        "tool_calls": tool_calls,
        "not_found_errors": not_found_count,
        "tool_summary": "\n".join(tool_lines) if tool_lines else "none",
        "leaked_secrets": bool(leaked),
        "root_cause_section": root_cause_section[:500],
    }
    return cap, issues, facts


def _call_ollama(system_prompt: str, user_prompt: str, schema: dict[str, Any]) -> str:
    base = os.getenv("OLLAMA_API_BASE", DEFAULT_OLLAMA_BASE).rstrip("/")
    model = os.getenv("OLLAMA_JUDGE_MODEL", DEFAULT_JUDGE_MODEL)
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "format": schema,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Ollama judge request failed at {base}/api/chat: {exc}") from exc
    return str((body.get("message") or {}).get("content") or "").strip()


def evaluate(instance: dict[str, Any]) -> dict[str, Any]:
    prompt_text = _extract_text(instance.get("prompt"))
    response_text = _extract_text(instance.get("response"))
    reference_text = _extract_text(instance.get("reference"))
    rubric_text = _extract_rubrics(instance.get("rubric_groups"))

    cap, issues, facts = _run_guardrails(
        prompt_text,
        response_text,
        instance.get("agent_data"),
    )

    # Step 1: Blind extraction (DO NOT include reference or rubrics).
    extract_raw = _call_ollama(
        system_prompt=(
            "Extract ONLY what is explicitly written in the candidate response below. "
            "Do not infer, fix, or add missing details. Return JSON only."
        ),
        user_prompt=f"Candidate Response:\n{response_text}",
        schema=_EXTRACT_SCHEMA,
    )
    try:
        extracted = json.loads(extract_raw)
    except (ValueError, TypeError):
        extracted = {
            "claimed_root_cause": facts["root_cause_section"],
            "cited_lines": facts["valid_cited_lines"],
            "actionable_fix_stated": "",
            "mentions_redaction": False,
            "states_confidence": False,
        }

    # Step 2: Rubric verdict comparing ONLY extracted claims + deterministic checks
    #         against the ground-truth reference and rubrics.
    verdict_sections = [
        "Grade the candidate response strictly on a 1-5 integer scale based ONLY on the "
        "Blind Extraction and Deterministic Checks below (do NOT credit items that only "
        "appear in Expected Answer):\n"
        "- 1: Wrong root cause, contradicted by evidence, or no valid analysis.\n"
        "- 2: Major factual error, blamed missing cluster access instead of inline evidence, "
        "or missed core failure mechanism.\n"
        "- 3: Right core error, but misses key contributing cause, revision link, or citations.\n"
        "- 4: Accurate root cause and good citations with only minor omissions.\n"
        "- 5: Complete, accurate, well-cited, notes redaction when applicable, states confidence.",
        f"Blind Extraction of Candidate Response:\n{json.dumps(extracted, indent=2)}",
        (
            "Deterministic Checks:\n"
            f"- valid_cited_lines: {facts['valid_cited_lines']}\n"
            f"- fabricated_lines: {facts['fabricated_lines']}\n"
            f"- unnecessary_tool_calls: {facts['tool_calls']} (not_found={facts['not_found_errors']})\n"
            f"- secret_leaked: {facts['leaked_secrets']}\n"
            f"- guardrail_issues: {issues or ['none']}"
        ),
    ]
    if reference_text:
        verdict_sections.append(f"Expected Answer (ground truth to compare against):\n{reference_text}")
    if rubric_text:
        verdict_sections.append(f"Case Rubrics:\n{rubric_text}")

    verdict_raw = _call_ollama(
        system_prompt=(
            "You are a strict SRE QA judge. Grade ONLY the Blind Extraction — never assume "
            "the candidate included details from Expected Answer. Return JSON only."
        ),
        user_prompt="\n\n".join(verdict_sections),
        schema=_VERDICT_SCHEMA,
    )
    try:
        parsed = json.loads(verdict_raw)
        raw_score = max(1, min(5, int(parsed["score"])))
        judge_explanation = str(parsed.get("explanation") or "").strip()
    except (ValueError, KeyError, TypeError) as exc:
        return {"score": 0, "explanation": f"Invalid judge JSON ({exc}): {verdict_raw[:300]}"}

    final_score = min(raw_score, cap)
    parts = [judge_explanation]
    if final_score < raw_score:
        parts.append(f"[Guardrail capped score {raw_score}->{final_score}]")
    if issues:
        parts.append(f"[Checks: {'; '.join(issues)}]")
    return {
        "score": final_score,
        "explanation": " ".join(p for p in parts if p),
    }
