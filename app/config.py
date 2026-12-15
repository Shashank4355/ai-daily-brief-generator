"""Runtime settings, loaded from environment variables or a local .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_qa_model: str = ""  # empty -> reuse gemini_model
    gemini_thinking_level: str = "low"  # minimal|low|medium|high; empty -> model default

    # Serve every source from fixtures (offline demo, tests, CI).
    use_mock_data: bool = False

    source_timeout_s: float = 6.0
    cache_ttl_s: int = 900  # shared fetch cache (weather by geo cell, news by topic)
    brief_ttl_s: int = 6 * 3600  # how long a brief's context stays available for Q&A

    max_news_per_topic: int = 6
    max_items_to_llm: int = 14  # token budget guard: pre-scorer keeps the top N

    target_words: int = 200
    min_words: int = 160
    max_words: int = 240

    @property
    def qa_model(self) -> str:
        return self.gemini_qa_model or self.gemini_model


@lru_cache
def get_settings() -> Settings:
    return Settings()
