from droidlog.model import AppMap, Filter
from droidlog.parsers import Process, parse_line


def apps():
    found = AppMap()
    found.update([Process(2214, "com.termux", "com.termux"),
                  Process(11473, "python3", "com.termux"), Process(500, "logd", None)])
    return found


def line(text):
    return parse_line(f"12-11 09:28:00.123 {text}")


def test_app_map_keeps_exited_pids_and_reports_changes():
    found = apps()
    assert not found.update([Process(2214, "com.termux", "com.termux")])
    assert found.update([Process(9, "sh", None)])
    assert found.app(11473) == "com.termux"
    assert found.name(line("500 500 I logd: x")) == "logd"
    assert found.name(line("1 1 I x: y")) is None
    assert found.apps() == ([], [])


def test_app_filter_includes_native_processes():
    only = Filter(app="com.termux")
    assert only.matches(line("11473 11473 I python3: hi"), apps())
    assert not only.matches(line("500 500 I logd: hi"), apps())


def test_level_and_crash_filters():
    assert not Filter(min_level="W").matches(line("1 1 I Tag: x"), apps())
    assert Filter(min_level="W").matches(line("1 1 F Tag: x"), apps())
    assert not Filter(crashes_only=True).matches(line("1 1 E Tag: x"), apps())
    assert Filter(crashes_only=True).matches(line("1 1 E AndroidRuntime: x"), apps())


def test_text_needs_every_word_and_minus_excludes():
    hit = line("11473 1 I hass: Setting up mqtt")
    assert Filter(text="MQTT setting").matches(hit, apps())
    assert Filter(text="termux").matches(hit, apps())
    assert not Filter(text="mqtt -setting").matches(hit, apps())
    assert not Filter(text="zigbee").matches(hit, apps())


def test_exited_processes_match_their_app_by_uid():
    found = apps()
    found.set_installed({"com.termux": 10300, "com.termux.api": 10300, "dev.hacore.android": 10345,
                         "android": 1000, "com.android.settings": 1000})
    gone = parse_line("12-11 09:28:00.123 10300: 31000 31000 I bash: bye")
    stopped = parse_line("12-11 09:28:00.123 10345: 32000 32000 E AndroidRuntime: boom")
    system = parse_line("12-11 09:28:00.123  1000:  1543  1543 I ActivityManager: hi")
    assert (found.app_of(gone), found.app_of(stopped), found.app_of(system)) == (
        "com.termux", "dev.hacore.android", None)
    assert Filter(app="dev.hacore.android").matches(stopped, found)


def test_a_known_pid_wins_over_its_uid():
    found = apps()
    found.set_installed({"com.termux": 10300, "com.termux.api": 10300})
    found.update([Process(77, "com.termux.api", "com.termux.api", 10300)])
    line = parse_line("12-11 09:28:00.123 10300: 77 77 I TermuxApi: hi")
    assert found.app_of(line) == "com.termux.api"


def test_apps_lists_running_first_then_installed():
    found = AppMap()
    found.update([Process(1, "com.termux", "com.termux", 10300)])
    found.set_installed({"com.termux": 10300, "dev.hacore.android": 10345})
    assert found.apps() == (["com.termux"], ["dev.hacore.android"])
