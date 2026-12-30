"""Windows process DPI policy with simulated API results."""
import ctypes
import unittest
from unittest.mock import patch

from desktop_app.display import awareness, initialize_dpi


class DisplayPolicyTests(unittest.TestCase):
    def test_awareness_preserves_existing_context_without_setting_process(self):
        for current in ('system', 'per_monitor', 'unknown', 'not_windows'):
            with self.subTest(current=current), patch('desktop_app.display.awareness', return_value=current), patch('desktop_app.display.ctypes.WinDLL') as api:
                self.assertEqual(initialize_dpi(), {'before': current, 'after': current, 'changed': False})
                api.assert_not_called()

    def test_unaware_startup_requests_system_context_and_reports_failure(self):
        for success, final in ((True, 'system'), (False, 'unaware')):
            with self.subTest(success=success), patch('desktop_app.display.awareness', side_effect=['unaware', final]), patch('desktop_app.display.ctypes.WinDLL') as api:
                user = api.return_value
                user.SetProcessDpiAwarenessContext.return_value = success
                outcome = initialize_dpi()
                self.assertEqual(outcome, {'before': 'unaware', 'after': final, 'changed': success})
                requested = user.SetProcessDpiAwarenessContext.call_args.args[0]
                self.assertEqual(requested.value, ctypes.c_void_p(-2).value)

    def test_older_api_fallback_and_total_failure_are_explicit(self):
        for success in (True, False):
            with self.subTest(success=success), patch('desktop_app.display.awareness', side_effect=['unaware', 'system' if success else 'unaware']), patch('desktop_app.display.ctypes.WinDLL', side_effect=AttributeError), patch('desktop_app.display.ctypes.windll') as legacy:
                legacy.user32.SetProcessDPIAware.return_value = success
                self.assertEqual(initialize_dpi()['changed'], success)
                legacy.user32.SetProcessDPIAware.assert_called_once_with()
        with patch('desktop_app.display.awareness', return_value='unaware'), patch('desktop_app.display.ctypes.WinDLL', side_effect=OSError), patch('desktop_app.display.ctypes.windll') as legacy:
            legacy.user32.SetProcessDPIAware.side_effect = OSError('unavailable')
            self.assertEqual(initialize_dpi(), {'before': 'unaware', 'after': 'unaware', 'changed': False})

    def test_awareness_read_mapping_and_unavailable_are_not_fabricated(self):
        for code, expected in ((0, 'unaware'), (1, 'system'), (2, 'per_monitor'), (99, 'unknown')):
            with self.subTest(code=code), patch('desktop_app.display.sys.platform', 'win32'), patch('desktop_app.display.ctypes.WinDLL') as api:
                api.return_value.GetAwarenessFromDpiAwarenessContext.return_value = code
                self.assertEqual(awareness(), expected)
        with patch('desktop_app.display.sys.platform', 'win32'), patch('desktop_app.display.ctypes.WinDLL', side_effect=OSError):
            self.assertEqual(awareness(), 'unknown')
