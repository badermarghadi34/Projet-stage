from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "OPENLABS"
    app_env: str = "local"
    secret_key: str = "change-me"
    database_url: str = "postgresql+psycopg://afpa:afpa@127.0.0.1:5432/afpa_lab_manager"
    trainer_username: str = "admin@afpa.local"
    trainer_password: str = "afpa1234"
    student_username: str = "stagiaire"
    student_password: str = "afpa"
    guacamole_base_url: str = "http://10.20.57.2:8080/guacamole/api"
    guacamole_web_url: str = "http://10.20.57.2:8080/guacamole"
    guacamole_username: str = "guacadmin"
    guacamole_password: str = "guacadmin"
    guacamole_datasource: str = "mysql"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
