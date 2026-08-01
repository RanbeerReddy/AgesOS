from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import PostgresDsn, RedisDsn

class Settings(BaseSettings):
    """
    Application configuration settings.
    """
    project_name: str = "AegisOS"
    version: str = "0.1.0"
    debug: bool = False
    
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
    return Settings() # type: ignore
