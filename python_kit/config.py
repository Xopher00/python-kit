"""Typed settings; a missing one stops the start."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False,
                       hide_input_in_errors=True)
