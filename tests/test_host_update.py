import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import host_update


class HostUpdateTests(unittest.TestCase):
    def test_disk_guard_checks_temporary_filesystem_and_can_be_disabled(self):
        project = Path.cwd()
        docker_root = project / "docker"
        temporary = project / "temp"
        total, used = 10 * 1024**3, 0
        with (
            patch.dict(host_update.os.environ, {"NIGHT_BOT_MIN_FREE_MIB": "512"}),
            patch.object(host_update, "PROJECT", project),
            patch.object(host_update.tempfile, "gettempdir", return_value=str(temporary)),
            patch.object(host_update, "run", return_value=str(docker_root)),
            patch.object(host_update.shutil, "disk_usage", side_effect=lambda path:
                         host_update.shutil._ntuple_diskusage(total, used, (511 if path == temporary else 600) * 1024**2)),
        ):
            with self.assertRaisesRegex(RuntimeError, r"temporary filesystem: 511 MiB free, need 512 MiB"):
                host_update.check_space()
        with patch.dict(host_update.os.environ), patch.object(host_update, "run") as run:
            host_update.os.environ.pop("NIGHT_BOT_MIN_FREE_MIB", None)
            host_update.check_space()
            host_update.os.environ["NIGHT_BOT_MIN_FREE_MIB"] = "0"
            host_update.check_space()
            host_update.os.environ["NIGHT_BOT_MIN_FREE_MIB"] = "-1"
            with self.assertRaisesRegex(ValueError, "must be non-negative"):
                host_update.check_space()
            run.assert_not_called()

    def test_docs_commits_keep_runtime_and_next_update_uses_runtime_base(self):
        deployed, docs1, docs2, runtime = (letter * 40 for letter in "abcd")
        image = f"night-fun-drug-bot:candidate-{deployed[:12]}"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state.json"
            state.write_text(json.dumps({"commit": deployed, "image": image}), encoding="utf-8")
            for target, diff in ((docs1, "README.md\0"), (docs2, "README.md\0docs/AUTO_UPDATE.md\0"),
                                 (runtime, "README.md\0scripts/host_update.py\0")):
                # Abort at the build boundary to prove the mixed diff took the normal path.
                effects = ["sha256:live", "", diff, RuntimeError("build boundary")]
                with (
                    patch.object(host_update, "PROJECT", root),
                    patch.object(host_update, "STATE", state),
                    patch.object(host_update, "PENDING", root / "pending"),
                    patch.object(host_update, "container_image", return_value="sha256:live"),
                    patch.object(host_update, "healthy", return_value=True),
                    patch.object(host_update, "remote_git", side_effect=[f"{target} refs/heads/main", str(root)]),
                    patch.object(host_update, "run", side_effect=[target, *effects]) as run,
                    patch.object(host_update, "check_space"),
                    patch.object(host_update, "report_failure"),
                    patch.object(host_update, "compose") as compose,
                ):
                    if target == runtime:
                        with self.assertRaisesRegex(RuntimeError, "build boundary"):
                            host_update.deploy()
                        self.assertEqual(run.call_args.args[:2], ("docker", "build"))
                    else:
                        host_update.deploy()
                        self.assertEqual(run.call_count, 4)
                        self.assertEqual(json.loads(state.read_text())["observed_commit"], target)
                    self.assertIn(deployed, run.call_args_list[3].args)
                    self.assertEqual(json.loads(state.read_text())["commit"], deployed)
                    compose.assert_not_called()

    def test_duplicate_reports_reuse_existing_closed_issue(self):
        with tempfile.TemporaryDirectory() as directory:
            pending = Path(directory) / "pending.txt"
            with (
                patch.object(host_update, "PENDING", pending),
                patch.object(host_update, "run", return_value='[{"number": 15, "title": "Auto-update failed: unknown (clone)"}]') as command,
            ):
                host_update.report_failure("unknown", "clone", "old containers remained running", "dns")
                host_update.report_failure("unknown", "clone", "old containers remained running", "timeout")
            self.assertEqual(command.call_count, 2)
            self.assertTrue(all("list" in call.args for call in command.call_args_list))
            self.assertFalse(pending.exists())

    def test_failed_issue_lookup_keeps_pending_report_without_creating_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            pending = Path(directory) / "pending.txt"
            with (
                patch.object(host_update, "PENDING", pending),
                patch.object(host_update, "run", side_effect=RuntimeError("offline")) as command,
            ):
                host_update.report_failure("unknown", "clone", "old containers remained running")
            self.assertTrue(pending.exists())
            command.assert_called_once()

    def test_clone_failure_preserves_state_and_containers(self):
        for error, attempts, reason in (
            (subprocess.CompletedProcess([], 128, "", "Authentication failed SECRET"), 1, "authentication"),
            (subprocess.CompletedProcess([], 128, "", "could not resolve host SECRET"), 3, "dns"),
            (subprocess.CompletedProcess([], 128, "", "no space left on device"), 1, "storage"),
            (subprocess.TimeoutExpired("SECRET", 90), 3, "timeout"),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                state = root / "state.json"
                state.write_text('{"commit":"old"}', encoding="utf-8")
                with (
                    patch.object(host_update, "STATE", state),
                    patch.object(host_update, "PENDING", root / "pending"),
                    patch.object(host_update, "container_image", return_value="sha256:old"),
                    patch.object(host_update, "compose") as compose,
                    patch.object(host_update, "run") as run,
                    patch.object(host_update, "report_failure") as report,
                    patch.object(host_update.time, "sleep"),
                    patch("sys.stderr") as log,
                    patch.object(subprocess, "run", side_effect=[
                        subprocess.CompletedProcess([], 0, "new refs/heads/main", ""), *([error] * attempts)
                    ]) as git,
                ):
                    with self.assertRaisesRegex(host_update.GitFailure, reason):
                        host_update.deploy()
                self.assertEqual(git.call_count, attempts + 1)
                self.assertEqual(state.read_text(encoding="utf-8"), '{"commit":"old"}')
                self.assertEqual(report.call_args.args[1:3], ("clone", "old containers remained running"))
                self.assertNotIn("SECRET", str(report.mock_calls) + str(log.mock_calls))
                run.assert_not_called()
                compose.assert_not_called()

    def test_http2_retry_uses_fresh_target_and_http1(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(host_update.time, "sleep") as sleep,
            patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 128, "", "HTTP/2 stream closed"),
                subprocess.CompletedProcess([], 0, "", ""),
            ]) as git,
        ):
            path = host_update.remote_git("clone", "url", root=Path(directory))
            first, second = git.call_args_list
            self.assertNotEqual(first.args[0][-1], path)
            self.assertEqual(second.args[0][-1], path)
            self.assertIn("http.version=HTTP/1.1", second.args[0])
            self.assertEqual(second.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            sleep.assert_called_once_with(3)

    def test_healthy_unchanged_main_skips_clone(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state.json"
            state.write_text('{"commit":"abc"}', encoding="utf-8")
            with (
                patch.object(host_update, "STATE", state),
                patch.object(host_update, "PENDING", root / "pending"),
                patch.object(host_update, "container_image", return_value="sha256:old"),
                patch.object(host_update, "healthy", return_value=True),
                patch.object(host_update, "remote_git", return_value="abc refs/heads/main") as git,
            ):
                host_update.deploy()
            git.assert_called_once_with("ls-remote", "--exit-code", host_update.SOURCE_URL, "refs/heads/main")

    def test_preflight_failure_keeps_old_containers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = []
            issues = []

            def command(*args, **kwargs):
                calls.append(args)
                if args[:3] == ("git", "rev-parse", "HEAD"):
                    return "b" * 40
                if args[:2] == ("docker", "build"):
                    raise RuntimeError("build failed")
                raise AssertionError(args)

            with (
                patch.object(host_update, "check_space"),
                patch.object(host_update, "PROJECT", root),
                patch.object(host_update, "STATE", root / "state.json"),
                patch.object(host_update, "PENDING", root / "issue.txt"),
                patch.object(host_update, "container_image", return_value="sha256:old"),
                patch.object(host_update, "remote_git", return_value=str(root / "source")),
                patch.object(host_update, "run", side_effect=command),
                patch.object(host_update, "compose") as compose,
                patch.object(host_update, "report_failure", side_effect=lambda *x: issues.append(x)),
            ):
                with self.assertRaises(RuntimeError):
                    host_update.deploy()
            compose.assert_not_called()
            self.assertEqual(issues[0][1:3], ("build", "old containers remained running"))

    def test_failed_health_restarts_previous_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            switched = []
            issues = []

            def command(*args, **kwargs):
                if args[:3] == ("git", "rev-parse", "HEAD"):
                    return "b" * 40
                if args[:2] in (("docker", "build"), ("docker", "run")):
                    return ""
                raise AssertionError(args)

            def compose(*args, **kwargs):
                if args[:1] == ("run",):
                    self.assertEqual(args[1:5], ("--rm", "--no-deps", "-T", "backup"))
                    self.assertEqual(args[-5:], ("--output-dir", "/app/backups", "--verify-restore", "--keep", "7"))
                    self.assertIn("candidate-", kwargs["override"].read_text(encoding="utf-8"))
                    return ""
                if args[:1] == ("up",):
                    self.assertEqual(args[-1], "bot")
                    switched.append(Path(kwargs["override"]).read_text(encoding="utf-8"))
                    return ""
                raise AssertionError(args)

            with (
                patch.object(host_update, "check_space"),
                patch.object(host_update, "PROJECT", root),
                patch.object(host_update, "STATE", root / "state.json"),
                patch.object(host_update, "PENDING", root / "issue.txt"),
                patch.object(host_update, "container_image", side_effect=["sha256:oldbot", "sha256:oldbackup"]),
                patch.object(host_update, "remote_git", return_value=str(root / "source")),
                patch.object(host_update, "run", side_effect=command),
                patch.object(host_update, "compose", side_effect=compose),
                patch.object(host_update, "health_status", return_value=(False, "bot: state=false false 1")),
                patch.object(host_update, "healthy", return_value=True),
                patch.object(host_update.time, "sleep"),
                patch.object(host_update, "report_failure", side_effect=lambda *x: issues.append(x)),
            ):
                with self.assertRaises(RuntimeError):
                    host_update.deploy()
            self.assertEqual(len(switched), 2)
            self.assertIn("candidate-", switched[0])
            self.assertIn("sha256:oldbot", switched[1])
            self.assertIn("sha256:oldbackup", switched[1])
            self.assertEqual(issues[0][1:3], ("health", "previous images restarted"))
            self.assertIn("bot: state=", issues[0][3])


if __name__ == "__main__":
    unittest.main()
