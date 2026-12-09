from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

OWNER_AUTH_ENV = "LLM_RADAR_OWNER_TOKEN"
DEEPSEEK_AUTH_ENV = "LLM_RADAR_DEEPSEEK_API_KEY"


class SettingsError(RuntimeError):
    pass


class MissingSettingError(SettingsError):
    def __init__(self, setting_name: str) -> None:
        self.setting_name = setting_name
        super().__init__(f"missing required setting: {setting_name}")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LLM_RADAR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
    )

    database_path: Path = Path("data/llm-deal-radar.db")
    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "INFO"
    run_timeout_seconds: int = 1800
    run_budget_usd: float = 0.50
    discovery_max_queries: int = 0
    discovery_max_pages: int = 0
    verification_max_targets: int = 0
    provider_limits_max_pages: int = 9
    schedule_enabled: bool = True
    schedule_hour: int = 6
    owner_token: SecretStr | None = None
    deepseek_api_key: SecretStr | None = None

    def required_owner_token(self) -> SecretStr:
        if self.owner_token is None:
            raise MissingSettingError(OWNER_AUTH_ENV)
        return self.owner_token

    def required_deepseek_api_key(self) -> SecretStr:
        if self.deepseek_api_key is None:
            raise MissingSettingError(DEEPSEEK_AUTH_ENV)
        return self.deepseek_api_key
