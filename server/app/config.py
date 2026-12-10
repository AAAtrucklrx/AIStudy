"""Runtime configuration for the Starry distribution backend."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    admin_token: str
    public_base_url: str
    nginx_accel_prefix: str
    max_book_upload_bytes: int
    max_release_upload_bytes: int
    max_preview_bytes: int = 2 * 1024 ** 3
    max_preview_files: int = 50_000

    @property
    def db_path(self) -> Path:
        return self.data_dir / "starry.db"

    @property
    def packages_dir(self) -> Path:
        return self.data_dir / "packages"

    @property
    def releases_dir(self) -> Path:
        return self.data_dir / "releases"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"


def load_settings() -> Settings:
    default_data = Path(__file__).resolve().parent.parent / "data"
    data_dir = Path(os.environ.get("STARRY_DATA_DIR", str(default_data))).expanduser().resolve()
    admin_token = os.environ.get("STARRY_ADMIN_TOKEN", "").strip()
    public_base_url = os.environ.get(
        "STARRY_PUBLIC_BASE_URL", "https://starry.xn--fiqy8y78zk5k.com"
    ).strip().rstrip("/")
    nginx_accel_prefix = os.environ.get("STARRY_NGINX_ACCEL_PREFIX", "").strip().rstrip("/")
    max_book_mb = int(os.environ.get("STARRY_MAX_BOOK_UPLOAD_MB", "512"))
    max_release_mb = int(os.environ.get("STARRY_MAX_RELEASE_UPLOAD_MB", "512"))
    return Settings(
        data_dir=data_dir,
        admin_token=admin_token,
        public_base_url=public_base_url,
        nginx_accel_prefix=nginx_accel_prefix,
        max_book_upload_bytes=max_book_mb * 1024 * 1024,
        max_release_upload_bytes=max_release_mb * 1024 * 1024,
        max_preview_bytes=int(os.environ.get("STARRY_MAX_PREVIEW_MB", "2048")) * 1024 * 1024,
        max_preview_files=int(os.environ.get("STARRY_MAX_PREVIEW_FILES", "50000")),
    )
