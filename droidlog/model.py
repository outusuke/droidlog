"""What the UI filters on, kept free of GTK so it can be tested."""

from dataclasses import dataclass, field

from .parsers import LEVELS, uid_owner


class AppMap:
    """pid → (app, process name). Exited pids are kept so their old lines still match."""

    def __init__(self):
        self.by_pid = {}
        self.running = set()
        self.installed = {}  # package -> uid
        self.uid_packages = {}

    def update(self, processes):
        changed = False
        self.running = {p.app for p in processes if p.app}
        for process in processes:
            if process.app and process.uid is not None:
                self.uid_packages.setdefault(process.uid, set()).add(process.app)
            value = (process.app, process.name)
            if self.by_pid.get(process.pid) != value:
                self.by_pid[process.pid] = value
                changed = True
        return changed

    def set_installed(self, packages):
        self.installed = dict(packages)
        for package, uid in packages.items():
            self.uid_packages.setdefault(uid, set()).add(package)

    def owner(self, uid):
        # Below 10000 are system uids that many packages and daemons share.
        if uid is None or uid < 10000:
            return None
        return uid_owner(self.uid_packages.get(uid, ()))

    def app(self, pid):
        return self.by_pid.get(pid, (None, None))[0]

    def app_of(self, line):
        # The pid is exact while it is known; the uid also covers processes that already exited.
        app = self.app(line.pid)
        if app is None and line.pid not in self.by_pid and line.uid is not None:
            app = self.owner(line.uid)
        return app

    def name(self, line):
        known = self.by_pid.get(line.pid)
        return (known and (known[0] or known[1])) or self.app_of(line)

    def apps(self):
        """Running apps first, then installed ones that are not running."""
        running = sorted(self.running)
        return running, sorted(set(self.installed) - self.running)


@dataclass
class Filter:
    app: str | None = None
    min_level: str = "V"
    text: str = ""
    crashes_only: bool = False
    expression: object = None
    hide: list = field(default_factory=list)

    def matches(self, line, apps):
        if LEVELS.index(line.level) < LEVELS.index(self.min_level):
            return False
        if self.crashes_only and not line.crash:
            return False
        if self.app and apps.app_of(line) != self.app:
            return False
        if self.expression and not self.expression(line, apps):
            return False
        if any(test(line, apps) for test in self.hide):
            return False
        if not self.text:
            return True
        haystack = f"{line.tag}\n{line.message}\n{apps.name(line) or ''}".lower()
        # Words must all appear; a leading "-" excludes a word instead.
        for word in self.text.lower().split():
            if word.startswith("-") and len(word) > 1:
                if word[1:] in haystack:
                    return False
            elif word not in haystack:
                return False
        return True
