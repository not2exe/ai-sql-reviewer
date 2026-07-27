from __future__ import annotations

import pytest

from ai_sql_reviewer.config import ConfigError, LLMConfig


def test_missing_api_key_names_only_required_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PRIVATE_MODEL_TOKEN", raising=False)
    config = LLMConfig(model="provider/model", api_key_env="PRIVATE_MODEL_TOKEN")
    with pytest.raises(ConfigError, match="PRIVATE_MODEL_TOKEN") as error:
        config.api_key()
    assert "PATH" not in str(error.value)
