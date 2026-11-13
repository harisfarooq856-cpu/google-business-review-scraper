import os
import secrets
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    PROJECT_NAME: str = "Google Business Reviews Scraper API"
    VERSION: str = "1.0.0"
    HOST: str = "127.0.0.1"
    PORT: int = 8780
    
    # Secret key for authenticating WordPress requests
    API_SECRET_KEY: str = os.getenv("GBR_SCRAPER_SECRET", "gbr_sec_99a8b7c6d5e4f3a210fedcba98765432")
    
    # Headless browser settings
    USER_AGENT: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    HEADLESS: bool = True
    # API key for direct SerpApi Google Maps Review engine
    SERPAPI_KEY: str = os.getenv("SERPAPI_KEY", "f0204c44a2f3d308eb1b7cc6c0c529cff2366ceb98832080c713f0c8785fd023")
    
    class Config:
        env_file = ".env"

settings = Settings()

