"""The key that gates this process's own inbound routes, read from API_KEY.
Credentials for calling other services belong in the caller's own settings."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: str = ""


settings = AuthSettings()
