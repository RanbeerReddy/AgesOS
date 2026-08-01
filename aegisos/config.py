from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import PostgresDsn, RedisDsn
from typing import List, Union

class Settings(BaseSettings):
    """
    Application configuration settings.
    """
    project_name: str = "AegisOS"
    version: str = "0.1.0"
    debug: bool = False
    
    # API Routing
    api_v1_str: str = "/api/v1"
    
    # CORS
    cors_origins: List[str] = ["*"]
    
    # Database
    database_url: PostgresDsn
    
    # Redis
    redis_url: RedisDsn
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

def get_settings() -> Settings:
    """
    Dependency injection for application settings.
    """
    return Settings() # type: ignore
