from pathlib import Path

from app.core.config import Settings


def test_default_workspace_is_an_absolute_path_under_backend_data(monkeypatch):
    # A developer's own WORKSPACE_DIR must not change what the default test checks.
    monkeypatch.delenv("WORKSPACE_DIR", raising=False)
    settings = Settings(_env_file=None)
    assert settings.workspace_dir.is_absolute()
    assert settings.workspace_dir.parts[-2:] == ("data", "workspaces")


def test_workspace_dir_can_be_changed_with_an_environment_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "custom"))
    settings = Settings(_env_file=None)
    assert settings.workspace_dir == Path(tmp_path / "custom")


def test_workspace_dir_can_be_passed_directly(tmp_path):
    settings = Settings(_env_file=None, workspace_dir=tmp_path)
    assert settings.workspace_dir == tmp_path