"""Install or run the Windows knowledge library without global dependencies."""

import argparse
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser


PROJECT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
PORT = 3000
SERVICE = "personal-knowledge-system"


class LauncherError(RuntimeError):
    """An installation or startup problem with a user-facing remedy."""


def _node_supported(version: str) -> bool:
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", version.strip())
    return match is not None and tuple(map(int, match.groups())) >= (22, 12, 0)


def _tools() -> list[str]:
    if sys.version_info[:2] < (3, 11):
        raise LauncherError("需要 Python 3.11 或更新版本。请安装后重试。")
    node = shutil.which("node")
    if not node:
        raise LauncherError("未找到 Node.js。请从 https://nodejs.org/ 安装当前长期支持版，然后重新打开安装脚本。")
    try:
        version = subprocess.check_output([node, "--version"], cwd=PROJECT, text=True).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise LauncherError("Node.js 无法运行。请重新安装 Node.js 长期支持版。") from exc
    if not _node_supported(version):
        raise LauncherError(f"当前 Node.js {version}。需要 22.12 或更新版本，请升级后重试。")
    if os.name == "nt":
        if not shutil.which("npm.cmd"):
            raise LauncherError("未找到 npm。请使用 Node.js 官方安装包并保留 npm 组件。")
        npm = [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", "npm.cmd"]
    else:
        program = shutil.which("npm")
        if not program:
            raise LauncherError("未找到 npm。请从 Node.js 官方渠道安装 npm。")
        npm = [program]
    _run([*npm, "--version"], "检查 npm", "请重新安装 Node.js 并保留 npm 组件。")
    return npm


def _run(command: list[str], stage: str, remedy: str) -> None:
    print(f"正在{stage}…", flush=True)
    try:
        subprocess.run(command, cwd=PROJECT, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise LauncherError(f"{stage}失败。{remedy}\n详情：{exc}") from exc


def _venv_python() -> Path:
    return PROJECT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _check_build() -> None:
    built = PROJECT / "frontend" / "dist"
    try:
        index = (built / "index.html").read_text(encoding="utf-8")
        assets = re.findall(r'(?:src|href)="/(assets/[^"]+)"', index)
        if any(asset.endswith(".js") for asset in assets) and all(
            (built / asset).is_file() for asset in assets
        ):
            return
    except (OSError, UnicodeError):
        pass
    raise LauncherError("未找到完整的网页构建文件。请重新双击“首次安装.bat”。")


def install() -> None:
    npm = _tools()
    python = _venv_python()
    if not python.is_file():
        _run([sys.executable, "-m", "venv", ".venv"], "创建本地 Python 环境",
             "请确认项目已完整解压，并且当前目录可写。")
    else:
        _run([str(python), "-c", "import sys; raise SystemExit(sys.version_info[:2] < (3, 11))"],
             "检查现有 Python 环境", "请将 .venv 文件夹改名为 .venv-old 后重新运行安装。")
    _run([str(python), "-m", "pip", "install", "-r", "requirements.txt"], "安装 Python 依赖",
         "请检查网络及上方的下载错误，然后重新运行安装。")
    _run([str(python), "-m", "pip", "check"], "检查 Python 依赖",
         "如果仍失败，请将 .venv 文件夹改名为 .venv-old 后重新安装。")
    _run([*npm, "--prefix", "frontend", "ci", "--no-audit", "--no-fund"], "安装前端依赖",
         "请检查网络，并确认项目中有 frontend/package-lock.json。")
    _run([*npm, "--prefix", "frontend", "run", "build"], "构建网页",
         "请查看上方错误，修正后重新运行安装。")
    _check_build()
    print("安装完成。关闭此窗口，然后双击“启动知识库.bat”。", flush=True)


def _ready(port: int) -> bool:
    connection = http.client.HTTPConnection(HOST, port, timeout=0.75)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status != 200 or json.loads(response.read(4096)) != {
            "status": "ok", "service": SERVICE
        }:
            return False
        connection.request("GET", "/")
        response = connection.getresponse()
        return response.status == 200 and response.getheader("Content-Type", "").startswith("text/html")
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _show_browser(stopped: threading.Event, port: int) -> None:
    address = f"http://{HOST}:{port}"
    deadline = time.monotonic() + 25
    while not stopped.is_set() and time.monotonic() < deadline:
        if _ready(port) and not stopped.is_set():
            print(f"知识库已启动：{address}\n使用完毕后，可在此窗口按 Ctrl+C 停止。", flush=True)
            if not os.environ.get("PKS_NO_BROWSER"):
                try:
                    opened = webbrowser.open(address)
                except (OSError, webbrowser.Error):
                    opened = False
                if not opened:
                    print(f"未能自动打开浏览器，请在浏览器地址栏输入 {address}", flush=True)
            return
        stopped.wait(0.2)
    if not stopped.is_set():
        print("网页尚未通过启动检查。请查看本窗口中的错误信息，必要时按 Ctrl+C 后重试。", flush=True)


def _bind_listener(port: int | None = None) -> socket.socket:
    port = PORT if port is None else port
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind((HOST, port))
    except OSError as exc:
        listener.close()
        raise LauncherError(
            f"无法使用本机端口 {port}。如果知识库已经启动，请使用原来的窗口。"
            f"如果该端口被其他应用占用，请在确认用途后自行关闭该应用。\n详情：{exc}"
        ) from exc
    return listener


def start(data_directory: Path | None = None, *, on_bound=None, port: int | None = None) -> None:
    _check_build()
    try:
        import fastapi  # noqa: F401
        import uvicorn
    except ImportError as exc:
        raise LauncherError(f"Python 依赖缺失。请双击“首次安装.bat”。\n详情：{exc}") from exc
    from backend.data_paths import DataDirectoryError, resolve_data_directory
    from backend.app import create_app

    try:
        directory = resolve_data_directory(data_directory)
    except (DataDirectoryError, OSError) as exc:
        raise LauncherError(f"无法打开资料目录。\n详情：{exc}") from exc
    with _bind_listener(port) as listener:
        port = listener.getsockname()[1]
        if on_bound is not None:
            on_bound()
        print(f"资料目录：{directory}", flush=True)
        config = uvicorn.Config(create_app(directory), host=HOST, port=port, proxy_headers=False)
        server = uvicorn.Server(config)
        stopped = threading.Event()
        browser = threading.Thread(target=_show_browser, args=(stopped, port), daemon=True)
        browser.start()
        try:
            server.run(sockets=[listener])
        except KeyboardInterrupt:
            return
        finally:
            stopped.set()
            browser.join(timeout=2)
        if not server.started:
            raise LauncherError("知识库启动失败。请检查上方错误、数据目录权限和文件完整性。")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("install", "start"))
    options = parser.parse_args()
    try:
        if options.command == "install":
            install()
        else:
            start()
    except LauncherError as exc:
        print(exc, file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
