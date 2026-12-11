from droidlog import parsers as p


def test_threadtime_line():
    line = p.parse_line("12-11 09:28:00.123  2214  2230 I HaService: started on :8123\n")
    assert (line.time, line.pid, line.tid, line.level) == ("12-11 09:28:00.123", 2214, 2230, "I")
    assert (line.tag, line.message) == ("HaService", "started on :8123")
    assert not line.crash


def test_padded_tag_empty_message_and_assert_level():
    line = p.parse_line("12-11 09:28:00.123  1000  1000 A libc    :")
    assert (line.level, line.tag, line.message) == ("F", "libc", "")


def test_message_keeps_its_own_colons():
    line = p.parse_line("12-11 09:28:00.123  1  1 W Tag: a: b: c")
    assert (line.tag, line.message) == ("Tag", "a: b: c")


def test_banners_and_garbage_are_skipped():
    assert p.parse_line("--------- beginning of main") is None
    assert p.parse_line("") is None


def test_crash_lines():
    fatal = p.parse_line("12-11 09:28:00.123  1  1 E AndroidRuntime: FATAL EXCEPTION: main")
    anr = p.parse_line("12-11 09:28:00.123  1  1 E ActivityManager: ANR in com.termux")
    other = p.parse_line("12-11 09:28:00.123  1  1 E Wifi: failed")
    assert fatal.crash and anr.crash and not other.crash


def test_text_round_trips_the_fields():
    line = p.parse_line("12-11 09:28:00.123  2214  2230 I HaService: hi")
    assert line.text() == "12-11 09:28:00.123  2214  2230 I HaService: hi"


def test_devices():
    devices = p.parse_devices("List of devices attached\nZY22 device usb:1 model:moto_g32\n"
                              "192.168.1.5:5555 offline\n")
    assert [(d.serial, d.state) for d in devices] == [("ZY22", "device"),
                                                      ("192.168.1.5:5555", "offline")]
    assert [d.label for d in devices] == ["moto g32 (USB)", "192.168.1.5:5555 (Wi-Fi)"]


def test_ps_maps_native_processes_to_the_app_that_runs_them():
    text = ("  PID  PPID   UID ARGS\n    2     0     0 [kthreadd]\n  700     1     0 zygote64\n"
            " 2214   700 10300 com.termux\n   11   700 10300 com.termux.api\n"
            "11473  3160 10300 /data/data/com.termux/files/usr/bin/python3 hass\n"
            "20193   700 10345 dev.hacore.android:ha\n  867     1  1000 android.hardware.x\n"
            "  900     1  2000 ps -A -o PID,PPID,UID,ARGS\n")
    apps = {proc.pid: (proc.name, proc.app) for proc in p.parse_ps(text)}
    assert apps[11473] == ("python3", "com.termux")
    assert apps[20193] == ("dev.hacore.android:ha", "dev.hacore.android")
    assert apps[867] == ("android.hardware.x", None)
    assert 2 not in apps and 900 not in apps


def test_uid_column_from_logcat_v_uid():
    app = p.parse_line("12-11 09:28:00.123 10300: 11473 11480 I hass: up")
    system = p.parse_line("12-11 09:28:00.123  root:   812   812 I lmkd: reaping")
    assert (app.uid, app.pid, app.tid, app.tag) == (10300, 11473, 11480, "hass")
    assert (system.uid, system.pid) == (None, 812)


def test_uid_column_without_colon_or_as_a_name():
    plain = p.parse_line("12-11 09:28:00.123 10300  11473 11480 I hass: up")
    named = p.parse_line("12-11 09:28:00.123  u0_a300  11473 11480 I hass: up")
    system = p.parse_line("12-11 09:28:00.123  1000   812   812 I lmkd: reaping")
    assert (plain.uid, plain.pid, plain.tid) == (10300, 11473, 11480)
    assert (named.uid, named.pid, named.tag) == (10300, 11473, "hass")
    assert (system.uid, system.pid) == (1000, 812)


def test_installed_packages():
    text = ("package:com.termux uid:10300\npackage:com.termux.api uid:10300\n"
            "package:android uid:1000\n")
    assert p.parse_packages(text) == {"com.termux": 10300, "com.termux.api": 10300,
                                      "android": 1000}
