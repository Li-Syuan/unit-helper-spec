"""Fixed, offline launch prerequisite check for QA agent."""
import argparse
import importlib
import struct
import sys
from pathlib import Path


class LaunchCheckError(Exception):
    pass


def check_environment(project, check_sdk=False, check_web=False):
    """No credentials, network, application data, or user configuration are read."""
    if sys.platform != 'win32':
        raise LaunchCheckError('WINDOWS_REQUIRED')
    if sys.version_info[:3] != (3, 10, 4):
        raise LaunchCheckError('PYTHON_3104_REQUIRED')
    if struct.calcsize('P') != 8:
        raise LaunchCheckError('PYTHON_X64_REQUIRED')
    for relative in ('.venv/Scripts/python.exe', '.venv/Scripts/pythonw.exe',
                     'desktop_app/assets/qa-agent.ico', 'desktop_app/assets/qa-agent.png'):
        if not (project / relative).is_file():
            raise LaunchCheckError('REQUIRED_PROJECT_FILE_MISSING: ' + relative)
    if check_sdk:
        try:
            importlib.import_module('openai')
        except Exception as exc:
            raise LaunchCheckError('OPENAI_SDK_UNAVAILABLE') from exc
        try:
            importlib.import_module('langgraph.graph')
            importlib.import_module('langgraph.checkpoint.sqlite')
        except Exception as exc:
            raise LaunchCheckError('LANGGRAPH_MISSING_USE_OFFLINE_INSTALLER') from exc
    if check_web:
        try:
            for module in ('webview', 'markdown_it', 'bleach', 'dotenv'):
                importlib.import_module(module)
            sys.path.insert(0, str(project))
            try:
                from desktop_app.web_environment import runtime_available
            finally:
                sys.path.pop(0)
        except Exception as exc:
            raise LaunchCheckError('WEB_PACKAGES_MISSING_USE_OFFLINE_INSTALLER') from exc
        if not runtime_available():
            raise LaunchCheckError('WEBVIEW2_OR_DOTNET_MISSING')


def main():
    parser = argparse.ArgumentParser(description='QA agent offline launch checks')
    parser.add_argument('--check-sdk', action='store_true', help='Also check the installed OpenAI SDK')
    parser.add_argument('--check-web',action='store_true',help='Check WebView packages and Windows runtime')
    args = parser.parse_args()
    try:
        check_environment(Path(__file__).resolve().parents[1], args.check_sdk,args.check_web)
    except LaunchCheckError as exc:
        print('QA agent launch check failed: ' + str(exc), file=sys.stderr)
        return 1
    print('QA agent launch prerequisites are ready.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
