"""Settings, read from environment variables (see .env.example)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres@127.0.0.1:5433/datahub_dev"
    secret_key: str = "dev-only-change-me-dev-only-change-me"
    # test_mode: background jobs run inside the API process, the virus scan is
    # skipped (and logged as skipped), verification links are shown to the admin.
    test_mode: bool = True
    # outside test mode, uploads are refused unless this accepts them without a virus scan
    allow_unscanned_uploads: bool = False
    cookie_secure: bool = False
    session_hours: int = 12
    verify_link_hours: int = 24
    max_upload_mb: int = 500
    extract_max_mb: int = 60  # larger files are searchable by name and tags only
    trash_days: int = 30
    master_auto: bool = True  # rebuild a project's master sheet when its spreadsheets change
    public_url: str = ""
    render_external_url: str = ""  # set automatically by Render

    storage_backend: str = "local"  # "local" or "s3"
    local_storage_dir: str = "./storage"
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint_url: str = ""
    download_link_seconds: int = 300

    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""
    bootstrap_admin_name: str = "Administrator"

    # Google Sheets (registers and linked sheets): the JSON of the service account key, as one value.
    google_service_account_json: str = ""
    register_sync_seconds: int = 300
    sheet_sync_seconds: int = 60          # how often linked Google Sheets are refreshed in the background

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    # Privacy: who people complain to, and how long things are kept.
    grievance_email: str = ""
    retention_read_notifications_days: int = 90
    retention_notifications_days: int = 180
    retention_deactivated_days: int = 365

    # The assistant (chat over the data, through Amazon Bedrock). Off until both of the first two are set.
    ask_enabled: bool = False
    ask_model_id: str = ""              # from the Bedrock console; choose an India inference profile to keep data in India
    ask_region: str = "ap-south-1"
    ask_daily_limit: int = 50           # questions per person per day

    static_dir: str = "../frontend/dist"

    @property
    def site_url(self) -> str:
        return (self.public_url or self.render_external_url or "http://localhost:8000").rstrip("/")

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
