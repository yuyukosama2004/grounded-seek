from pathlib import Path

from app.config import BACKEND_ENV_FILE, Settings


def test_settings_uses_backend_env_file_regardless_of_working_directory(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.chdir(tmp_path)

    assert BACKEND_ENV_FILE == Path(__file__).resolve().parents[1] / ".env"
    assert Settings.model_config["env_file"] == BACKEND_ENV_FILE