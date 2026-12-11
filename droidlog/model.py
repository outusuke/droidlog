"""What the UI filters on, kept free of GTK so it can be tested."""

from dataclasses import dataclass

from .parsers import LEVELS


class AppMap:
    """pid → (app, process name). Exited pids are kept so their old lines still match."""

    def __init__(self):
        self.by_pid = {}

    def update(self, processes):
        changed = False
        for process in processes:
            value = (process.app, process.name)
            if self.by_pid.get(process.pid) != value:
                self.by_pid[process.pid] = value
                changed = True
        return changed

    def app(self, pid):
        return self.by_pid.get(pid, (None, None))[0]

    def name(self, pid):
        app, name = self.by_pid.get(pid, (None, None))
        return app or name

    def apps(self):
        return sorted({app for app, _ in self.by_pid.values() if app})


@dataclass
class Filter:
    app: str | None = None
    min_level: str = "V"
    text: str = ""
    crashes_only: bool = False

    def matches(self, line, apps):
        if LEVELS.index(line.level) < LEVELS.index(self.min_level):
            return False
        if self.crashes_only and not line.crash:
            return False
        if self.app and apps.app(line.pid) != self.app:
            return False
        if not self.text:
            return True
        haystack = f"{line.tag}\n{line.message}\n{apps.name(line.pid) or ''}".lower()
        # Words must all appear; a leading "-" excludes a word instead.
        for word in self.text.lower().split():
            if word.startswith("-") and len(word) > 1:
                if word[1:] in haystack:
                    return False
            elif word not in haystack:
                return False
        return True
