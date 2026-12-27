import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULTS = dict(
    mode="smart",
    sample_fps=1.0,
    confidence=0.3,
    nms_iou=0.45,
    review_seconds=5.0,
    probe_seconds=10.0,
    before_seconds=3.0,
    after_seconds=3.0,
    merge_seconds=20.0,
    scan_seconds=30,
    stable_seconds=60,
    auto_scan=True,
    delete_originals=False,
    cleanup_delay_minutes=60,
)


@dataclass
class Config:
    data: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", "/data")))
    output: Path = field(default_factory=lambda: Path(os.getenv("OUTPUT_DIR", "/exports")))
    model_dir: Path = field(default_factory=lambda: Path(os.getenv("MODEL_DIR", "/opt/personcut/models")))
    roots: list = field(
        default_factory=lambda: [
            Path(p) for p in os.getenv("RECORDING_ROOTS", "/recordings").split(os.pathsep) if p
        ]
    )
    password: str = field(default_factory=lambda: os.getenv("PERSONCUT_PASSWORD", ""))
    storage_root: Path | None = field(
        default_factory=lambda: Path(os.environ["STORAGE_ROOT"]) if os.getenv("STORAGE_ROOT") else None
    )
    storage_host_path: str = field(default_factory=lambda: os.getenv("STORAGE_HOST_PATH", ""))
    threads: int = field(default_factory=lambda: int(os.getenv("ORT_THREADS", "1")))
    workers: bool = True
