"""Runs adb. Everything here blocks, so call it off the UI thread."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from . import parsers


class AdbError(Exception):
    pass


class AdbNotFound(AdbError):
    pass


def find_adb():
    explicit = os.environ.get("ADB")
    if explicit:
        return shutil.which(explicit)
    found = shutil.which("adb")
    if found:
        return found
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
             Path.home() / "Android/Sdk", Path.home() / "Library/Android/sdk"]
    for root in filter(None, roots):
        found = shutil.which("adb", path=str(Path(root) / "platform-tools"))
        if found:
            return found
    return None


class Adb:
    def __init__(self, path=None):
        self.path = path

    def executable(self):
        # Looked up until found, so installing adb doesn't need an app restart.
        self.path = self.path or find_adb()
        if not self.path:
            raise AdbNotFound("adb was not found")
        return self.path

    def run(self, *args, timeout=20):
        try:
            result = subprocess.run([self.executable(), *args], capture_output=True, text=True,
                                    errors="replace", timeout=timeout)
        except FileNotFoundError as error:
            self.path = None
            raise AdbNotFound(str(error)) from error
        except subprocess.TimeoutExpired as error:
            raise AdbError(f"adb timed out after {timeout} s") from error
        except OSError as error:
            raise AdbError(str(error)) from error
        if result.returncode != 0:
            raise AdbError((result.stderr or result.stdout).strip()
                           or f"adb exited with {result.returncode}")
        return result.stdout

    def shell(self, serial, *args, timeout=20):
        # The device shell re-parses the command line, so every argument is quoted.
        return self.run("-s", serial, "shell", shlex.join(map(str, args)), timeout=timeout)

    def devices(self):
        return parsers.parse_devices(self.run("devices", "-l", timeout=10))

    def processes(self, serial):
        return parsers.parse_ps(self.shell(serial, "ps", "-A", "-o", parsers.PS_COLUMNS))

    def sdk_version(self, serial):
        text = self.shell(serial, "getprop", "ro.build.version.sdk").strip()
        return int(text) if text.isdigit() else None

    def packages(self, serial):
        try:
            return parsers.parse_packages(self.shell(serial, "pm", "list", "packages", "-U"))
        except AdbError:
            return parsers.parse_packages(
                self.shell(serial, "cmd", "package", "list", "packages", "-U"))

    def logcat(self, serial, with_uid=True):
        """A running `adb logcat`; read lines from its stdout and terminate() it when done.

        It starts with everything still in the phone's log buffer, then follows new lines.
        """
        modifiers = ["-v", "uid"] if with_uid else []
        return subprocess.Popen(
            [self.executable(), "-s", serial, "logcat", "-v", "threadtime", *modifiers],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, errors="replace", bufsize=1)
