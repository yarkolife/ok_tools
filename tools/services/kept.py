"""Files made from a video that are asked for again and again while somebody edits."""

from pathlib import Path
import hashlib
import os
import shutil
import tempfile
import time


KEEP = 6 * 3600          # seconds


def folder_for(name: str, path: str, key: tuple, fill) -> Path:
    """The folder ``fill(folder)`` has filled for this file and key, made once.

    ``name`` is the folder in the temporary directory where all of a kind are;
    old ones are deleted there. If ``fill`` leaves nothing, nothing is kept.
    """
    stat = os.stat(path)
    root = Path(tempfile.gettempdir()) / name
    folder = root / hashlib.sha256(repr((path, stat.st_size, stat.st_mtime, *key)).encode()).hexdigest()
    if folder.is_dir():
        return folder
    root.mkdir(exist_ok=True)
    for old in root.iterdir():
        try:
            if time.time() - old.stat().st_mtime > KEEP:
                shutil.rmtree(old, ignore_errors=True)
        except FileNotFoundError:  # another request was faster
            continue
    made = Path(tempfile.mkdtemp(dir=root))
    try:
        fill(made)
        if any(made.iterdir()):
            made.rename(folder)
    except OSError:
        if not folder.is_dir():  # else another request has made the same files
            raise
    finally:
        shutil.rmtree(made, ignore_errors=True)
    return folder
