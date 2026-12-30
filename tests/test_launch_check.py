"""Failure coverage for the fixed offline launcher check."""
import importlib.util
import io
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

from desktop_app import __main__ as entrypoint

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/check-launch.py'
spec = importlib.util.spec_from_file_location('qa_launch_check', SCRIPT)
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


class LaunchCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="qa launch ' 中文 ")
        self.project = Path(self.tmp.name)
        for relative in ('.venv/Scripts/python.exe', '.venv/Scripts/pythonw.exe',
                         'desktop_app/assets/qa-agent.ico', 'desktop_app/assets/qa-agent.png'):
            target = self.project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'fixture')

    def tearDown(self):
        self.tmp.cleanup()

    def test_version_architecture_and_platform_fail_closed(self):
        cases = [('version_info', (3, 10, 5), 'PYTHON_3104_REQUIRED'),
                 ('platform', 'linux', 'WINDOWS_REQUIRED')]
        for attribute, value, code in cases:
            with self.subTest(attribute=attribute), patch.object(launch.sys, attribute, value):
                with self.assertRaisesRegex(launch.LaunchCheckError, code):
                    launch.check_environment(self.project)
        with patch.object(launch.struct, 'calcsize', return_value=4):
            with self.assertRaisesRegex(launch.LaunchCheckError, 'PYTHON_X64_REQUIRED'):
                launch.check_environment(self.project)

    def test_base_python_check_has_no_gui_dependency(self):
        with patch.dict(sys.modules, {'tkinter':None, '_tkinter':None}), redirect_stdout(io.StringIO()):
            runpy.run_path(str(SCRIPT.with_name('check-python.py')))
            with patch.object(sys, 'version_info', (3,10,5)), self.assertRaises(SystemExit):
                runpy.run_path(str(SCRIPT.with_name('check-python.py')))

    def test_missing_asset_fails_before_webview(self):
        (self.project / 'desktop_app/assets/qa-agent.png').unlink()
        with patch.object(launch.importlib, 'import_module') as importer:
            with self.assertRaisesRegex(launch.LaunchCheckError, 'REQUIRED_PROJECT_FILE_MISSING'):
                launch.check_environment(self.project, check_web=True)
            importer.assert_not_called()

    def test_webview_packages_and_runtime_fail_closed_without_creating_windows(self):
        with patch.object(launch.importlib, 'import_module', side_effect=ImportError('private details')):
            with self.assertRaisesRegex(launch.LaunchCheckError, '^WEB_PACKAGES_MISSING_USE_OFFLINE_INSTALLER$'):
                launch.check_environment(self.project, check_web=True)
        original_path = list(sys.path)
        with patch('desktop_app.web_environment.runtime_available', return_value=False) as runtime, \
                patch.object(launch.importlib, 'import_module') as importer:
            with self.assertRaisesRegex(launch.LaunchCheckError, '^WEBVIEW2_OR_DOTNET_MISSING$'):
                launch.check_environment(self.project, check_web=True)
            runtime.return_value = True
            launch.check_environment(self.project, check_web=True)
            self.assertEqual(importer.mock_calls, [
                call('webview'), call('markdown_it'), call('bleach'), call('dotenv')
            ] * 2)
        self.assertEqual(sys.path, original_path)

    def test_sdk_failures_are_clear(self):
        with patch.object(launch.importlib, 'import_module', side_effect=ImportError('secret')):
            with self.assertRaisesRegex(launch.LaunchCheckError, '^OPENAI_SDK_UNAVAILABLE$'):
                launch.check_environment(self.project, check_sdk=True)
        with patch.object(launch.importlib, 'import_module', side_effect=[Mock(), ImportError('private path')]):
            with self.assertRaisesRegex(launch.LaunchCheckError, '^LANGGRAPH_MISSING_USE_OFFLINE_INSTALLER$'):
                launch.check_environment(self.project, check_sdk=True)

    def test_relocated_shortcut_fixture_needs_no_ui_or_sdk_imports(self):
        with patch.object(launch.importlib, 'import_module') as importer:
            launch.check_environment(self.project)
            importer.assert_not_called()

    def test_entrypoint_web_only_and_preview_never_starts_workspace(self):
        web, login = Mock(), Mock()
        with patch.dict(sys.modules, {'desktop_app.web_app': web, 'desktop_app.web_login': login}):
            for args in ([], ['--ui', 'web']):
                with patch.object(sys, 'argv', ['desktop_app', *args]):
                    entrypoint.main()
            with patch.object(sys, 'argv', ['desktop_app', '--login-preview']):
                entrypoint.main()
            for args in (['--ui', 'tk'], ['--agent-demo', '--login-preview'], ['--demo-login', '--login-preview']):
                with patch.object(sys, 'argv', ['desktop_app', *args]), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        entrypoint.main()
                    self.assertEqual(error.exception.code, 2)
        self.assertEqual(web.launch.call_args_list, [call(None, groq_trial=False)] * 2)
        login.preview.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
