import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    key_file: str
    public_url: str = "http://localhost:8080"
    mode: str = "all"  # all | web | worker
    static_dir: str = "/app/static"

    @property
    def origin(self) -> str:
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("AILYTIK_MODE", "all")
        if mode not in ("all", "web", "worker"):
            raise SystemExit(f"AILYTIK_MODE must be all, web or worker, not {mode!r}")
        return cls(
            database_url=os.environ["AILYTIK_DATABASE_URL"],
            key_file=os.environ["AILYTIK_KEY_FILE"],
            public_url=os.environ.get("AILYTIK_PUBLIC_URL", cls.public_url).rstrip("/"),
            mode=mode,
            static_dir=os.environ.get("AILYTIK_STATIC_DIR", cls.static_dir),
        )
