"""Read installed core component versions once when an application is created."""
import platform
import re
import sqlite3
import subprocess
from importlib import metadata


def package_version(name):
    try:
        return metadata.version(name) or '无法读取'
    except metadata.PackageNotFoundError:
        return '未安装'
    except (OSError, ValueError, KeyError):
        return '无法读取'


def media_version(tool):
    try:
        result = subprocess.run([tool, '-version'], capture_output=True, text=True, check=True, timeout=2)
        match = re.match(rf'{tool} version (\S+)', result.stdout)
        return match[1] if match else '无法读取'
    except FileNotFoundError:
        return '未安装'
    except (OSError, subprocess.SubprocessError, ValueError):
        return '无法读取'


def read_runtime_versions():
    return dict(
        python=platform.python_version(),
        fastapi=package_version('fastapi'),
        uvicorn=package_version('uvicorn'),
        starlette=package_version('starlette'),
        pydantic=package_version('pydantic'),
        sqlite=sqlite3.sqlite_version,
        ffmpeg=media_version('ffmpeg'),
        ffprobe=media_version('ffprobe'),
        onnxruntime=package_version('onnxruntime'),
        litert=package_version('ai-edge-litert'),
        numpy=package_version('numpy'),
    )
