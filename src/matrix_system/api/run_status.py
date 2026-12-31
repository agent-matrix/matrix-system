"""Explicit OS read profile. Never use a Hub credential for this operation."""

import json
import os
import re
from typing import Any

import httpx

from matrix_system.api.client import MatrixClient

STAGES = frozenset(
    "created observing remembering discovering deliberating governing funding simulating "
    "compiling executing verifying evaluating learning waiting_human completed failed "
    "cancelled rolled_back".split()
)
WORKERS = frozenset("queued pending running completed failed cancelled timed_out".split())
VERSIONS = ("2.0", "1.0")
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}")


def _label(value: Any, allowed: frozenset[str]) -> str:
    if isinstance(value, str) and ID.fullmatch(value):
        return value if value in allowed else "unknown(" + value + ")"
    return "unknown"


def _catalog(item: Any) -> dict[str, Any]:
    try:
        from matrix_sdk.evidence import decode_evidence
    except ImportError:
        return {"status": "unavailable"}
    if not isinstance(item, dict):
        return {"status": "unknown"}
    proof = decode_evidence(item)
    if proof.status == "verified" and proof.release:
        return {"status": "verified", "key": list(proof.release.key), "runtime": proof.runtime}
    return {"status": proof.status}


def project(data: Any, run_id: str, *, release: bool = False) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("run_id") != run_id or not ID.fullmatch(run_id):
        raise ValueError("unbound run")
    version = data.get("schema_version")
    if version not in VERSIONS:
        raise ValueError("unsupported response")
    # Legacy status describes a worker only. Do not infer the OS stage from it.
    stage = _label(data.get("stage"), STAGES) if version == "2.0" else "unknown"
    worker = _label(data.get("worker_status" if version == "2.0" else "status"), WORKERS)
    proof = data.get("verification")
    verdict = "unknown"
    if version == "2.0" and isinstance(proof, dict):
        if proof.get("status") == "pending":
            verdict = "pending"
        elif (proof.get("status") in ("pass", "fail") and proof.get("run_id") == run_id
              and isinstance(proof.get("reference"), str)
              and re.fullmatch(r"sha256:[a-f0-9]{64}", proof["reference"])):
            verdict = proof["status"]
    output: dict[str, Any] = {
        "run_id": run_id, "os_stage": stage, "worker": worker, "reported_verification": verdict,
    }
    if release:
        output["catalog"] = _catalog(data.get("catalog_item")) if version == "2.0" else {"status": "unknown"}
    return output


def read_status(client: MatrixClient, run_id: str, *, release: bool = False) -> dict[str, Any]:
    endpoint = os.getenv("MATRIX_OS_STATUS_URL", "")
    token = os.getenv("MATRIX_OS_STATUS_TOKEN", "")
    if not ID.fullmatch(run_id) or not re.fullmatch(r"[!-~]{1,2048}", token):
        raise ValueError("missing read scope or invalid identifier")
    url = httpx.URL(endpoint)
    if (url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment
            or not re.fullmatch(r"/[A-Za-z0-9_/-]*", url.path)):
        raise ValueError("missing read endpoint")
    # Use the configured transport timeout but bypass generic retries, tokens and response logging.
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "X-Matrix-Status-Versions": ",".join(VERSIONS),
        "Cache-Control": "no-store",
    }
    target = url.copy_with(path=url.path.rstrip("/") + "/" + run_id)
    with client.client.stream("GET", target, headers=headers, follow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("status unavailable")
        payload = bytearray()
        for chunk in response.iter_bytes(chunk_size=8192):
            payload.extend(chunk)
            if len(payload) > 65536:
                raise ValueError("response too large")
    return project(json.loads(payload), run_id, release=release)
