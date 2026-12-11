import pytest

from droidlog.expression import ExpressionError, compile_expression, quote
from droidlog.model import AppMap, Filter
from droidlog.parsers import Process, parse_line


def line(text):
    return parse_line(f"12-11 09:28:00.123 {text}")


def apps():
    found = AppMap()
    found.update([Process(2214, "com.termux", "com.termux"), Process(500, "logd", None)])
    return found


def run(expression, text):
    return compile_expression(expression)(line(text), apps())


def test_empty_expression_means_no_filter():
    assert compile_expression("  ") is None


def test_text_and_level_comparisons():
    wifi = "2214 2214 E Wifi: scan failed"
    assert run('tag == "Wifi" && level >= W', wifi)
    assert not run('tag == "Wifi" && level > E', wifi)
    assert not run('tag == "wifi"', wifi)
    assert run("level == error", wifi) and run("level != I", wifi)
    assert run('msg contains "SCAN"', wifi) and run("message ~ f.il", wifi)


def test_app_pid_and_negation():
    termux = "2214 2214 I Tag: hi"
    assert run('app == "com.termux"', termux)
    assert run('!(app == "com.termux")', "500 500 I Tag: hi")
    assert run("pid >= 2000 and not tag == Other", termux)
    assert run('!tag == "Other"', termux) and not run('!tag == "Tag"', termux)
    assert run("pid == 2214 || pid == 1", termux)


def test_bare_words_search_tag_message_and_app():
    assert run("termux", "2214 2214 I Tag: hi")
    assert run('"scan fail"', "500 500 I Wifi: Scan failed")
    assert not run("missing", "500 500 I Wifi: Scan failed")


def test_quote_round_trips():
    value = 'say "hi" \\ now'
    assert run(f"msg == {quote(value)}", f"500 500 I T: {value}")


@pytest.mark.parametrize("bad", ['tag ==', '(tag == x', 'level == Z', 'tag > x', 'pid == abc',
                                 'msg matches "("', 'tag == x )', '&& tag == x', 'tag == "x'])
def test_mistakes_raise(bad):
    with pytest.raises(ExpressionError):
        compile_expression(bad)


def test_filter_applies_the_expression():
    only = Filter(expression=compile_expression('tag == "Wifi"'))
    assert only.matches(line("500 500 I Wifi: x"), apps())
    assert not only.matches(line("500 500 I Other: x"), apps())
    hidden = Filter(expression=compile_expression("!(app == logd)"))
    assert not hidden.matches(line("500 500 I Wifi: x"), apps())
    assert hidden.matches(line("2214 2214 I Wifi: x"), apps())
