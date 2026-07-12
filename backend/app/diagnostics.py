"""Best-effort local diagnostics used during the cross-platform spike."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

JsonRequest = Callable[[str, str, float], dict[str, Any]]


def parse_nvidia_smi_output(output: str) -> list[dict[str, str]]:
    """Convert the selected CSV output of ``nvidia-smi`` into GPU records."""
    gpus: list[dict[str, str]] = []
    for line in output.splitlines():
        values = [value.strip() for value in line.split(",")]
        if len(values) != 3 or not all(values):
            continue
        name, driver_version, memory_mib = values
        gpus.append(
            {
                "name": name,
                "driver_version": driver_version,
                "memory_mib": memory_mib,
            }
        )
    return gpus


def collect_gpu_diagnostics() -> dict[str, Any]:
    """Return GPU information when ``nvidia-smi`` is available on the host."""
    command = shutil.which("nvidia-smi")
    if command is None:
        return {"available": False, "reason": "nvidia-smi was not found"}

    try:
        result = subprocess.run(
            [
                command,
                "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "reason": str(exc)}

    if result.returncode != 0:
        return {"available": False, "reason": result.stderr.strip() or "nvidia-smi failed"}

    return {"available": True, "gpus": parse_nvidia_smi_output(result.stdout)}


def request_ollama_json(base_url: str, path: str, timeout: float) -> dict[str, Any]:
    """Request a small JSON response from Ollama's local API."""
    with urlopen(f"{base_url.rstrip('/')}{path}", timeout=timeout) as response:  # noqa: S310
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError(f"unexpected Ollama response for {path}")
    return payload


def collect_ollama_diagnostics(
    base_url: str,
    *,
    timeout: float = 5,
    request_json: JsonRequest = request_ollama_json,
) -> dict[str, Any]:
    """Report the local Ollama version, installed models, and active processors."""
    try:
        version = request_json(base_url, "/api/version", timeout)
        tags = request_json(base_url, "/api/tags", timeout)
        running = request_json(base_url, "/api/ps", timeout)
    except (OSError, URLError, ValueError, json.JSONDecodeError) as exc:
        return {"available": False, "base_url": base_url, "reason": str(exc)}

    models = tags.get("models", [])
    running_models = running.get("models", [])
    if not isinstance(models, list) or not isinstance(running_models, list):
        return {"available": False, "base_url": base_url, "reason": "unexpected Ollama model list"}

    return {
        "available": True,
        "base_url": base_url,
        "version": version.get("version"),
        "installed_models": [model.get("name") for model in models if isinstance(model, dict)],
        "running_models": [
            {
                "name": model.get("name"),
                "parameter_size": model.get("details", {}).get("parameter_size"),
                "size_vram": model.get("size_vram"),
            }
            for model in running_models
            if isinstance(model, dict)
        ],
    }


def collect_diagnostics(base_url: str) -> dict[str, Any]:
    """Collect serializable phase-0 environment diagnostics."""
    return {
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "gpus": collect_gpu_diagnostics(),
        "ollama": collect_ollama_diagnostics(base_url),
        "python_executable": str(sys.executable),
    }
