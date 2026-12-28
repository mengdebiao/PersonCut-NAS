"""Translate the web workspace paths without granting access outside the bind mount."""

import os
from pathlib import Path, PurePosixPath


def overlaps(first, second):
    first, second = Path(first).resolve(), Path(second).resolve()
    return first == second or first in second.parents or second in first.parents


class StoragePaths:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def resolve(self, value):
        if (not value.startswith("/") or value.startswith("//")
                or ".." in PurePosixPath(value).parts or "\\" in value
                or any(ord(char) < 32 for char in value)):
            raise ValueError("请填写以 / 开头的挂载相对路径，不能包含 .. 或反斜杠")
        path = (self.root / value.lstrip("/")).resolve()
        if path != self.root and self.root not in path.parents:
            raise ValueError("目录不能通过软链接指向挂载范围以外")
        return path

    def display(self, path):
        relative = Path(path).absolute().relative_to(self.root)
        return "/" if str(relative) == "." else "/" + relative.as_posix()


def output_root(config, value):
    root = Path(value).absolute()
    base = config.storage_root.resolve()
    resolved = root.resolve()
    if root != resolved or not (resolved == base or base in resolved.parents):
        raise ValueError("导出目录已变化或超出挂载范围")
    return resolved


def clip_path(config, clip, thumbnail=False):
    if thumbnail:
        root = config.data.resolve() / "thumbnails"
        relative = Path(clip["thumbnail"]).relative_to("thumbnails")
    else:
        root = output_root(config, clip["output_root"])
        relative = Path(clip["path"])
    path = root / relative
    if relative.is_absolute() or path.is_symlink() or path.resolve() != path.absolute() or root not in path.parents:
        raise ValueError("片段路径不安全")
    return path


def writable_directory(path):
    path = Path(path)
    # Validate the nearest existing ancestor before creating missing directories.
    parent = path
    while not parent.exists():
        parent = parent.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        raise ValueError("生成目录不存在或没有写入权限")
    path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise ValueError("生成目录没有写入权限")
