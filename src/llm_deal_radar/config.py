"""Настройки сервиса: читаются один раз при старте, из окружения и `.env`.

Отсутствующая настройка — отказ при старте с её именем. Умолчание в месте
чтения запрещено (`.agents/rules/16-clean-contour.md`): оно прячет незаполненный
`.env` до первого запроса к чужому API, а там уже не видно, чья это ошибка.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = ".env"


class Settings(BaseSettings):
    """Всё, что сервису нужно от окружения."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Ключ продукта DeepSeek: поиск, загрузка страниц, извлечение условий.
    deepseek_api_key: SecretStr
    # Файл SQLite; каталог заводит прогон, а не старт сервиса.
    database_path: Path = Field(default=Path("var/deal-radar.db"))
    # Уровень структурных логов: debug, info, warning, error.
    log_level: str = Field(default="info")


class SettingsError(SystemExit):
    """Старт остановлен: в окружении нет настройки или она неверна."""

    def __init__(self, message: str) -> None:
        super().__init__(2, message)
        self.message = message


def load_settings(env_file: str | None = ENV_FILE) -> Settings:
    """Собрать настройки или остановить старт, назвав настройки."""
    try:
        return Settings(_env_file=env_file)  # type: ignore[call-arg]  # поля из окружения
    except ValidationError as error:
        raise SettingsError(name_missing(error)) from error


def name_missing(error: ValidationError) -> str:
    """Сообщение с именами переменных окружения, а не полей модели."""
    parts = [f"{_env_name(item['loc'])}: {item['msg']}" for item in error.errors()]
    return "Настройки не прочитаны — " + "; ".join(parts)


def _env_name(loc: tuple[int | str, ...]) -> str:
    """Имя переменной окружения: имя поля модели в верхнем регистре."""
    return str(loc[0]).upper() if loc else "?"
