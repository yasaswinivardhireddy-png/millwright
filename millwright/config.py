"""Settings, all from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(f"MILLWRIGHT_{name}", default)
    if value is None:
        raise SystemExit(f"Set MILLWRIGHT_{name}.")
    return value


@dataclass(frozen=True)
class Settings:
    server: str = field(default_factory=lambda: _env("SQLSERVER", "Server=localhost;Encrypt=yes;TrustServerCertificate=yes"))
    database: str = field(default_factory=lambda: _env("SQLSERVER_DATABASE", "millwright"))
    # Three logins with different rights. Only `migrate` and `demo` use the admin's.
    admin_login: str = field(default_factory=lambda: _env("ADMIN_LOGIN", "Trusted_Connection=yes"), repr=False)
    app_password: str = field(default_factory=lambda: _env("APP_PASSWORD"), repr=False)
    agent_password: str = field(default_factory=lambda: _env("AGENT_PASSWORD"), repr=False)
    postgres: str = field(default_factory=lambda: _env("POSTGRES"), repr=False)

    def admin(self, database: str | None = None) -> str:
        return f"{self.server};Database={database or self.database};{self.admin_login}"

    @property
    def app(self) -> str:
        return f"{self.server};Database={self.database};Uid={self.database}_app;Pwd={self.app_password}"

    @property
    def agent(self) -> str:
        return f"{self.server};Database={self.database};Uid={self.database}_agent;Pwd={self.agent_password}"


@dataclass(frozen=True)
class ApiSettings:
    jwt_secret: str = field(default_factory=lambda: _env("JWT_SECRET"), repr=False)
    device_key: str = field(default_factory=lambda: _env("DEVICE_KEY"), repr=False)

    def __post_init__(self) -> None:
        if len(self.jwt_secret) < 32 or len(self.device_key) < 16:
            raise SystemExit("MILLWRIGHT_JWT_SECRET needs 32 characters or more, MILLWRIGHT_DEVICE_KEY 16.")


@dataclass(frozen=True)
class ModelSettings:
    """Any OpenAI-compatible API. For Azure OpenAI: https://<resource>.openai.azure.com/openai/v1/"""

    name: str = field(default_factory=lambda: _env("MODEL", "scripted"))
    url: str = field(default_factory=lambda: _env("MODEL_URL", "https://api.openai.com/v1/"))
    key: str = field(default_factory=lambda: _env("MODEL_KEY", ""), repr=False)
