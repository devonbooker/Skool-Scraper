from pathlib import Path

from skool_archiver.config import load_settings


def test_load_settings_from_yaml(tmp_path: Path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "headless: false\nparallel_workers: 7\ndatabase_path: data/custom.db\n",
        encoding="utf-8",
    )
    settings = load_settings(cfg)
    assert settings.headless is False
    assert settings.parallel_workers == 7
    assert str(settings.database_path) == "data/custom.db"
    assert settings.database_url == "sqlite:///data/custom.db"


def test_env_overrides_yaml(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("parallel_workers: 2\n", encoding="utf-8")
    monkeypatch.setenv("SKOOL_ARCHIVER_PARALLEL_WORKERS", "9")
    settings = load_settings(cfg)
    assert settings.parallel_workers == 9


def test_missing_config_uses_defaults(tmp_path: Path):
    settings = load_settings(tmp_path / "does-not-exist.yaml")
    assert settings.base_url.startswith("https://")
    assert settings.retry_count >= 1
