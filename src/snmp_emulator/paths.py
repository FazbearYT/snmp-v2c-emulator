import os
from pathlib import Path, PureWindowsPath

WINDOWS_LITERAL_PATH_PREFIXES = ("\\\\?\\", "\\\\.\\")


def windows_reserved_name(name: str) -> bool:
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(name)
    return name.endswith((" ", ".")) or PureWindowsPath(name).is_reserved()


def filesystem_path(path: Path) -> Path:
    if os.name != "nt" or path.drive.startswith(WINDOWS_LITERAL_PATH_PREFIXES):
        return path
    absolute = Path(os.path.abspath(path))
    if any(windows_reserved_name(name) for name in absolute.parts[1:]):
        return path
    if absolute.drive.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + str(absolute)[2:])
    return Path("\\\\?\\" + str(absolute))
