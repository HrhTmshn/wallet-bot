import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    project_root: Path
    data_dir: Path
    logs_dir: Path
    icon_path: Path
    env_path: Path
    is_frozen: bool

    def ensure(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


def resolve_paths() -> AppPaths:
    is_frozen = hasattr(sys, "_MEIPASS")
    if is_frozen:
        project_root = Path(sys.executable).resolve().parent
        icon_path = Path(sys._MEIPASS) / "icon.ico"
    else:
        # paths.py lives at wallet-bot/src/wallet/infra/paths.py
        project_root = Path(__file__).resolve().parents[3]
        icon_path = project_root / "icon.ico"

    return AppPaths(
        project_root=project_root,
        data_dir=project_root / "data",
        logs_dir=project_root / "logs",
        icon_path=icon_path,
        env_path=project_root / ".env",
        is_frozen=is_frozen,
    )
