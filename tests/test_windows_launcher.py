"""Tests for the Windows entry points and their shared launcher logic."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from scripts import windows_launcher as launcher


class WindowsLauncherTests(unittest.TestCase):
    def test_batch_files_anchor_to_project_and_choose_mode(self):
        for filename, mode in (("首次安装.bat", "install"), ("启动知识库.bat", "start")):
            text = (launcher.PROJECT / filename).read_text(encoding="ascii")
            self.assertIn(f'call "%~dp0scripts\\windows_entry.bat" {mode}', text)
            self.assertIn("exit /b %errorlevel%", text)
        shared = (launcher.PROJECT / "scripts" / "windows_entry.bat").read_text(encoding="utf-8")
        self.assertIn('pushd "%~dp0.."', shared)
        self.assertIn('".venv\\Scripts\\python.exe" -X utf8 -m scripts.windows_launcher start', shared)
        self.assertIn("sys.version_info[:2] < (3, 11)", shared)
        self.assertNotIn("taskkill", shared.lower())

    def test_node_version_check(self):
        for supported in ("v22.12.0", "v22.15.1", "v24.4.0"):
            self.assertTrue(launcher._node_supported(supported))
        for unsupported in ("v18.20.5", "v22.11.0", "v24.1.0-pre", "not a version"):
            self.assertFalse(launcher._node_supported(unsupported))

    def test_missing_or_old_tools_report_actionable_errors(self):
        with mock.patch.object(launcher.shutil, "which", return_value=None):
            with self.assertRaisesRegex(launcher.LauncherError, "未找到 Node.js"):
                launcher._tools()
        with (mock.patch.object(launcher.shutil, "which", return_value="node"),
              mock.patch.object(launcher.subprocess, "check_output", return_value="v22.11.0")):
            with self.assertRaisesRegex(launcher.LauncherError, "需要 22.12"):
                launcher._tools()
        with (mock.patch.object(launcher.shutil, "which", side_effect=["node", None]),
              mock.patch.object(launcher.subprocess, "check_output", return_value="v22.12.0")):
            with self.assertRaisesRegex(launcher.LauncherError, "未找到 npm"):
                launcher._tools()

    def test_install_uses_virtualenv_frozen_npm_and_build(self):
        with tempfile.TemporaryDirectory(prefix="知识库 测试 ") as directory:
            project = Path(directory)
            with (mock.patch.object(launcher, "PROJECT", project),
                  mock.patch.object(launcher, "_tools", return_value=["npm"]),
                  mock.patch.object(launcher, "_run") as run,
                  mock.patch.object(launcher, "_check_build") as verify,
                  redirect_stdout(io.StringIO())):
                launcher.install()
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(commands[0][-3:], ["-m", "venv", ".venv"])
            self.assertTrue(Path(commands[1][0]).is_relative_to(project / ".venv"))
            self.assertEqual(commands[1][1:], ["-m", "pip", "install", "-r", "requirements.txt"])
            self.assertEqual(commands[2][1:], ["-m", "pip", "check"])
            self.assertEqual(commands[3][:4], ["npm", "--prefix", "frontend", "ci"])
            self.assertEqual(commands[4], ["npm", "--prefix", "frontend", "run", "build"])
            verify.assert_called_once_with()
            self.assertFalse((project / "data").exists())

    def test_dependency_failure_keeps_error_context(self):
        error = subprocess.CalledProcessError(5, ["npm", "ci"])
        with mock.patch.object(launcher.subprocess, "run", side_effect=error), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(launcher.LauncherError, "安装前端依赖失败。请检查网络"):
                launcher._run(["npm", "ci"], "安装前端依赖", "请检查网络")

    def test_missing_build_has_a_recovery_hint(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(launcher, "PROJECT", Path(directory)):
                with self.assertRaisesRegex(launcher.LauncherError, "首次安装"):
                    launcher.start()

    def test_incomplete_build_refuses_to_start(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            built = project / "frontend" / "dist"
            (built / "assets").mkdir(parents=True)
            (built / "index.html").write_text(
                '<script src="/assets/main.js"></script><link href="/assets/main.css">',
                encoding="utf-8",
            )
            (built / "assets" / "main.js").touch()
            with mock.patch.object(launcher, "PROJECT", project):
                with self.assertRaisesRegex(launcher.LauncherError, "完整的网页构建文件"):
                    launcher._check_build()
                (built / "assets" / "main.css").touch()
                launcher._check_build()

    def test_occupied_port_refuses_to_start_or_reopen_other_apps(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            with mock.patch.object(launcher, "PORT", occupied.getsockname()[1]):
                with self.assertRaisesRegex(launcher.LauncherError, "本机端口"):
                    launcher._bind_listener()
            self.assertEqual(occupied.getsockname()[0], "127.0.0.1")

    def test_health_checks_identify_application_and_html(self):
        with mock.patch.object(launcher.http.client, "HTTPConnection") as cls:
            conn = cls.return_value
            unknown_app = mock.Mock(status=200, **{"read.return_value": b'{"status":"ok"}'})
            conn.getresponse.return_value = unknown_app
            self.assertFalse(launcher._ready(3000))
            conn.request.assert_called_once_with("GET", "/api/health")

            conn.request.reset_mock()
            own_app = mock.Mock(status=200, **{"read.return_value": (
                b'{"status":"ok","service":"personal-knowledge-system"}'
            )})
            index = mock.Mock(status=200, **{"getheader.return_value": "text/html; charset=utf-8"})
            conn.getresponse.side_effect = [own_app, index]
            self.assertTrue(launcher._ready(3000))
            self.assertEqual(conn.request.call_args_list, [mock.call("GET", "/api/health"), mock.call("GET", "/")])

    def test_browser_opens_only_for_ready_server(self):
        with (mock.patch.object(launcher, "_ready", side_effect=[False, True]) as ready,
              mock.patch.object(launcher.webbrowser, "open", return_value=True) as open_url,
              mock.patch.dict(os.environ, clear=True),
              redirect_stdout(io.StringIO())):
            launcher._show_browser(threading.Event(), 3000)
            self.assertEqual(ready.call_count, 2)
            open_url.assert_called_once_with("http://127.0.0.1:3000")

        stopped = threading.Event()
        stopped.set()
        with mock.patch.object(launcher.webbrowser, "open") as open_url:
            launcher._show_browser(stopped, 3000)
            open_url.assert_not_called()

    @unittest.skipUnless(
        (launcher.PROJECT / "frontend" / "dist" / "index.html").is_file(),
        "Build the frontend before checking the real Windows launcher lifecycle.",
    )
    def test_shared_launcher_runs_and_closes_real_server(self):
        import uvicorn

        server_factory = uvicorn.Server
        servers = []
        errors = []

        def record_server(config):
            server = server_factory(config)
            servers.append(server)
            return server

        def launch():
            try:
                launcher.start()
            except Exception as exc:
                errors.append(exc)

        with tempfile.TemporaryDirectory(prefix="知识库 运行测试 ") as directory:
            library = Path(directory) / "独立数据"
            output = io.StringIO()
            with (mock.patch.dict(os.environ, {"PKS_DATA_DIR": str(library), "PKS_NO_BROWSER": "1"}),
                  mock.patch.object(launcher, "PORT", 0),
                  mock.patch.object(uvicorn, "Server", side_effect=record_server),
                  mock.patch.object(launcher.webbrowser, "open") as open_url,
                  redirect_stdout(output)):
                worker = threading.Thread(target=launch, daemon=True)
                worker.start()
                try:
                    deadline = time.monotonic() + 20
                    while worker.is_alive() and time.monotonic() < deadline:
                        if "知识库已启动：" in output.getvalue():
                            break
                        time.sleep(0.05)
                    self.assertFalse(errors)
                    self.assertIn("知识库已启动：http://127.0.0.1:", output.getvalue())
                    self.assertTrue((library / "library.sqlite3").is_file())
                    self.assertEqual(servers[0].config.host, "127.0.0.1")
                    self.assertTrue(launcher._ready(servers[0].config.port))
                    open_url.assert_not_called()
                finally:
                    if servers:
                        servers[0].should_exit = True
                    worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
