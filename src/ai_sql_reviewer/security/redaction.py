from __future__ import annotations


class SecretRedactor:
    def __init__(self, secrets: list[str]) -> None:
        self._secrets = sorted((value for value in secrets if value), key=len, reverse=True)

    def redact(self, value: str) -> str:
        result = value
        for secret in self._secrets:
            result = result.replace(secret, "[REDACTED]")
        return result
