from typing import Any

from app.diagnostics import collect_ollama_diagnostics, parse_nvidia_smi_output


def test_parse_nvidia_smi_output() -> None:
    output = "NVIDIA GeForce RTX 4060 Laptop GPU, 595.97, 8188\ninvalid\n"

    assert parse_nvidia_smi_output(output) == [
        {
            "name": "NVIDIA GeForce RTX 4060 Laptop GPU",
            "driver_version": "595.97",
            "memory_mib": "8188",
        }
    ]


def test_collect_ollama_diagnostics() -> None:
    responses: dict[str, dict[str, Any]] = {
        "/api/version": {"version": "0.30.5"},
        "/api/tags": {"models": [{"name": "qwen3.5:4b"}]},
        "/api/ps": {
            "models": [
                {
                    "name": "qwen3.5:4b",
                    "details": {"parameter_size": "4.0B"},
                    "size_vram": 3500000000,
                }
            ]
        },
    }

    def request_json(base_url: str, path: str, timeout: float) -> dict[str, Any]:
        assert base_url == "http://localhost:11434"
        assert timeout == 5
        return responses[path]

    assert collect_ollama_diagnostics("http://localhost:11434", request_json=request_json) == {
        "available": True,
        "base_url": "http://localhost:11434",
        "version": "0.30.5",
        "installed_models": ["qwen3.5:4b"],
        "running_models": [
            {"name": "qwen3.5:4b", "parameter_size": "4.0B", "size_vram": 3500000000}
        ],
    }


def test_collect_ollama_diagnostics_reports_connection_failure() -> None:
    def request_json(base_url: str, path: str, timeout: float) -> dict[str, Any]:
        raise OSError("connection refused")

    result = collect_ollama_diagnostics("http://localhost:11434", request_json=request_json)

    assert result == {
        "available": False,
        "base_url": "http://localhost:11434",
        "reason": "connection refused",
    }
