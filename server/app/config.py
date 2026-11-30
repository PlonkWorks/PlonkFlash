"""
Settings, from environment variables (set by deploy/compose.yml and grendle's secret.env).

    PLONKFLASH_DATA_DIR        where the database and release files live      (default /data)
    PLONKFLASH_PUBLISH_TOKEN   the token CI's publish job sends               (required to publish)
    PLONKFLASH_TRUSTED_KEYS    public keys a release must be signed by, separated by ":"
                               (default: the two keys baked into the image from keys/)
    PLONKFLASH_SITE_URL        the site's own address, for the invite links the admin tool prints
                               (default https://flash.plonklab.com)
"""
import os
from dataclasses import dataclass
from pathlib import Path

MiB = 1024 * 1024


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    publish_token: str
    trusted_keys: tuple
    site_url: str = "https://flash.plonklab.com"
    max_file_bytes: int = 16 * MiB     # per uploaded file; PlonkWave's factory.bin is ~2.7 MB

    @property
    def database(self) -> Path:
        return self.data_dir / "plonkflash.sqlite3"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def auth_log(self) -> Path:
        """Login events, one per line. fail2ban on grendle reads it (data/logs/auth.log)."""
        return self.data_dir / "logs" / "auth.log"


def from_env() -> Settings:
    keys = os.environ.get("PLONKFLASH_TRUSTED_KEYS",
                          "/srv/keys/release-current.pub.pem:/srv/keys/release-next.pub.pem")
    return Settings(
        data_dir=Path(os.environ.get("PLONKFLASH_DATA_DIR", "/data")),
        publish_token=os.environ.get("PLONKFLASH_PUBLISH_TOKEN", ""),
        trusted_keys=tuple(Path(p) for p in keys.split(":") if p),
        site_url=os.environ.get("PLONKFLASH_SITE_URL", "https://flash.plonklab.com").rstrip("/"),
    )
