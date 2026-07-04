import os
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    gigachat_api_key: str = ""
    proxy_api_url: str = ""
    proxy_api_key: str = ""
    crm_webhook_url: str = ""
    gigachat_model: str = "GigaChat:latest"
    request_timeout: int = 5
    max_retries: int = 3

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()

START = "start"
COLLECT_CONTACT = "collect_contact"
QUESTION = "question"
TRANSFER_TO_MANAGER = "transfer_to_manager"
