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
    assert (found.name(500), found.name(1)) == ("logd", None)
    assert found.apps() == ["com.termux"]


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
