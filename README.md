# Droid Log

A GTK4 logcat viewer for the PC, in the spirit of LogFox. It streams the phone's log over `adb`
(USB or wireless debugging) and filters it by app, level and text.

## Features

- **Filter by app.** An app includes the processes it starts, so `com.termux` also shows its
  shells and `python3`. Lines from processes that already exited still match.
- **Level** (Verbose … Fatal), **search** across tag, message and app name. Every word must
  match; `-word` excludes lines containing it.
- **Filter bar** takes Wireshark-style expressions, for example
  `tag == "Wifi" && level >= W && !(app == "com.termux")`. Fields are `tag`, `msg`, `app`, `text`,
  `pid`, `tid`, `uid` and `level`; operators are `==`, `!=`, `contains`, `matches` (or `~`) and
  `>`, `>=`, `<`, `<=` for numbers and level. A bare word searches tag, message and app.
- **Hide** lines with Ctrl+D or right-click, hide everything with a tag, app, PID or message,
  or pick *Apply as filter* (selected, not selected, and/or) as in Wireshark. These write the
  expression into the filter bar, where you can edit or clear it. Lines hidden with Ctrl+D are
  counted in a chip under the bar; click it to bring them back.
- **Mark** lines with Ctrl+M and jump between them with Ctrl+Shift+N and Ctrl+Shift+B.
  **Colorize** all lines with a tag, app, PID or message from the right-click menu.
- **Crashes** shows only Java crashes, native crashes, ANRs and fatal lines.
- **Follow** keeps the newest line in view; scrolling up turns it off. **Pause** holds new lines
  and adds them when you resume.
- Select a line to see it in full below the list. Select several with Shift or Ctrl, then
  Ctrl+C or right-click to copy them. Right-click also offers "Show only this app" and a search for
  the line's tag.
- **Save…** writes the lines that match the current filters to a text file.
- Keeps the newest 50,000 lines. Reconnects by itself when the phone comes back.

## Requirements

- Python 3.10+
- GTK 4 (4.6 or later; scrolling to the newest line is smoother on 4.12+)
- PyGObject
- `adb` (Android platform-tools)
- libadwaita (optional, used for styling if present)
- pytest 7+ (tests only)

| System | Command |
|---|---|
| Debian, Ubuntu | `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 adb python3-pytest` |
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita android-tools python3-pytest` |
| Arch | `sudo pacman -S python-gobject gtk4 libadwaita android-tools python-pytest` |

## Run

    ./run.py          # or: python3 run.py

Use the system Python; a separately installed one usually cannot import the distribution's `gi`.
`adb` is taken from `$ADB`, then `PATH`, then the Android SDK's `platform-tools`.

Enable USB debugging and accept the prompt on the phone. For wireless debugging, pair and connect
with `adb pair` and `adb connect` (or Droid Metrics' "Wireless…" button) first; the phone then
shows up in the device menu.

## Tests

    python3 -m pytest

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
