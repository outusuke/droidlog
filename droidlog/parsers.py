import re
from dataclasses import dataclass

LEVELS = "VDIWEF"
LEVEL_NAMES = {"V": "Verbose", "D": "Debug", "I": "Info", "W": "Warning", "E": "Error",
               "F": "Fatal"}
# Tags whose error lines are part of a crash report.
CRASH_TAGS = {"AndroidRuntime", "DEBUG", "crash_dump32", "crash_dump64", "libc"}


@dataclass(slots=True)
class LogLine:
    time: str
    pid: int
    tid: int
    level: str
    tag: str
    message: str
    uid: int | None = None

    @property
    def crash(self):
        if self.level == "F":
            return True
        if self.level == "E" and self.tag in CRASH_TAGS:
            return True
        return self.tag == "ActivityManager" and self.message.startswith("ANR in ")

    def text(self):
        return f"{self.time} {self.pid:5} {self.tid:5} {self.level} {self.tag}: {self.message}"


# With -v uid the uid (10300, u0_a300 or root, colon optional) comes before the pid.
_LINE = re.compile(r"(\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+(?:([^\s:]+):?\s+)?(\d+)\s+(\d+)\s+"
                   r"([VDIWEFA])\s+(.*?)\s*:(?: (.*))?$")


def _uid(text):
    if not text:
        return None
    if text.isdigit():
        return int(text)
    # Some builds print app uids by name: u0_a300 is 10300.
    named = re.fullmatch(r"u(\d+)_a(\d+)", text)
    return int(named[1]) * 100000 + 10000 + int(named[2]) if named else None


def parse_line(text):
    """One `logcat -v threadtime` line, or None for buffer banners and anything unexpected."""
    match = _LINE.match(text.rstrip("\r\n"))
    if not match:
        return None
    # "A" is assert, which Android shows as fatal.
    level = "F" if match[5] == "A" else match[5]
    return LogLine(match[1], int(match[3]), int(match[4]), level, match[6], match[7] or "",
                   _uid(match[2]))


def parse_packages(text):
    """`pm list packages -U` → {package: uid}."""
    return {m[1]: int(m[2]) for m in re.finditer(r"^package:(\S+) uid:(\d+)", text, re.M)}


@dataclass
class DeviceInfo:
    serial: str
    state: str
    model: str | None = None

    @property
    def label(self):
        name = self.model.replace("_", " ") if self.model else self.serial
        if self.serial.startswith("emulator-"):
            link = "Emulator"
        elif ":" in self.serial or "_adb-tls" in self.serial:
            link = "Wi-Fi"
        else:
            link = "USB"
        return f"{name} ({link})"


def parse_devices(text):
    devices, listing = [], False
    for line in text.splitlines():
        if line.startswith("List of devices"):
            listing = True
            continue
        parts = line.split()
        if not listing or len(parts) < 2 or line.startswith("*"):
            continue
        state = "no permissions" if parts[1] == "no" else parts[1]
        model = re.search(r"\bmodel:(\S+)", line)
        devices.append(DeviceInfo(parts[0], state, model[1] if model else None))
    return devices


PS_COLUMNS = "PID,PPID,UID,ARGS"


@dataclass
class Process:
    pid: int
    name: str
    app: str | None  # package, also for native processes an app started (Termux's python)
    uid: int | None = None


def uid_owner(packages):
    # Plugins like com.termux.api share their app's uid; the base package owns the natives.
    base = min(packages, key=len, default=None)
    if base and all(p == base or p.startswith(base + ".") for p in packages):
        return base
    return None


def parse_ps(text):
    rows = []
    for line in text.splitlines():
        match = re.match(r"\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S.*?)\s*$", line)
        if match and not match[4].startswith("[") and not match[4].endswith(PS_COLUMNS):
            rows.append((int(match[1]), int(match[2]), int(match[3]), match[4]))
    zygotes = {pid for pid, _, _, args in rows
               if re.match(r"\S*(zygote(64)?|usap(32|64))$", args.split()[0])}
    packages, uids = {}, {}
    for pid, parent, uid, args in rows:
        base = args.split()[0].split(":")[0]
        # HAL daemons have dotted names too; only apps are forked from a zygote.
        if parent in zygotes and "." in base:
            packages[pid] = base
            uids.setdefault(uid, set()).add(base)
    processes = []
    for pid, _, uid, args in rows:
        app = packages.get(pid)
        # Below 10000 are system uids that many packages share.
        if app is None and uid >= 10000:
            app = uid_owner(uids.get(uid, ()))
        processes.append(Process(pid, args.split()[0].rsplit("/", 1)[-1], app, uid))
    return processes
