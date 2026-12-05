"""Environment-backed application settings."""
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8",
                                      extra="ignore", case_sensitive=False)
    database_url: str = "postgresql://postgres:postgres@localhost:5432/inventory"
    payment_base_url: str = "http://localhost:8001"
    replica_id: str = "local"
    reservation_ttl_seconds: int = 300
    payment_timeout_seconds: float = 1.5
    saga_lease_seconds: int = 10
    recovery_interval_seconds: float = 2.0
    # Keep a live request's lease beyond the bounded duplicate wait window.
    # This prevents healthy requests from being mistaken for crashed owners.
    idempotency_lease_seconds: int = 30
    idempotency_wait_timeout_seconds: float = 14.0
    reconcile_interval_seconds: float = 1.0
    db_pool_min: int = 5
    db_pool_max: int = 40
    solver_time_limit_ms: int = 20
    solver_node_limit: int = 2000
    expiry_sweep_interval_seconds: float = 1.0
    enable_test_hooks: bool = False

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
