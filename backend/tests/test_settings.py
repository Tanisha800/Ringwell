import pytest
from pydantic import ValidationError

from ringwell.settings import DatabaseSettings


@pytest.fixture(autouse=True)
def no_real_settings(monkeypatch: pytest.MonkeyPatch):
    """Keep these tests independent of the developer's own environment."""
    for field in DatabaseSettings.model_fields:
        monkeypatch.delenv(f"DB_{field.upper()}", raising=False)


def test_app_password_is_required(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DB_APP_PASSWORD", "")

    with pytest.raises(ValidationError, match="app_password"):
        DatabaseSettings(_env_file=None)


def test_a_settings_error_does_not_print_other_passwords():
    with pytest.raises(ValidationError, match="app_password") as error:
        DatabaseSettings(_env_file=None, owner_password="owner-example")

    assert "owner-example" not in str(error.value)


def test_owner_password_is_only_needed_for_owner_connections():
    settings = DatabaseSettings(_env_file=None, app_password="example")

    assert settings.app_connection()["user"] == "ringwell_app"
    with pytest.raises(ValueError, match="DB_OWNER_PASSWORD is not set"):
        settings.owner_connection()


def test_passwords_are_hidden_when_settings_are_printed():
    settings = DatabaseSettings(
        _env_file=None, app_password="app-example", owner_password="owner-example"
    )

    assert "app-example" not in repr(settings)
    assert "owner-example" not in repr(settings)
