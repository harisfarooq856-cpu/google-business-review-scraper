import os
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    PROJECT_NAME: str = "GBR Review Scraper Service"
    VERSION: str = "2.0.0"
    HOST: str = "127.0.0.1"
    PORT: int = 8780

    # Required secret key for authenticating WordPress requests (loaded from .env)
    GBR_SCRAPER_SECRET: str = ""

    # Headless browser settings
    USER_AGENT: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    HEADLESS: bool = True

    # Optional fallback SerpApi key (loaded from .env; per-site key from WordPress takes precedence)
    SERPAPI_KEY: str = ""

    # Rate limit: max requests per minute per client IP
    RATE_LIMIT_PER_MIN: int = 25

    @property
    def API_SECRET_KEY(self) -> str:
        return (self.GBR_SCRAPER_SECRET or os.getenv("GBR_SCRAPER_SECRET", "")).strip()

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()
