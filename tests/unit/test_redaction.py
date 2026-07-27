from ai_sql_reviewer.security.redaction import SecretRedactor


def test_redacts_all_known_secret_occurrences() -> None:
    redactor = SecretRedactor(["postgresql://user:password@host/db", "password"])
    result = redactor.redact("connect postgresql://user:password@host/db password")
    assert "password" not in result
    assert result == "connect [REDACTED] [REDACTED]"
