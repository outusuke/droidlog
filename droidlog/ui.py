import queue
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

try:
    gi.require_version("Adw", "1")
    from gi.repository import Adw
except (ValueError, ImportError):
    Adw = None

from . import __version__  # noqa: E402
from .adb import Adb, AdbError, AdbNotFound  # noqa: E402
from .expression import ExpressionError, compile_expression, quote  # noqa: E402
from .model import AppMap, Filter  # noqa: E402
from .parsers import LEVEL_NAMES, LEVELS, parse_line  # noqa: E402

WEBSITE = "https://github.com/outusuke/droidlog"
MAX_LINES = 50000
TRIM = 5000
DRAIN_MS = 100
DRAIN_BATCH = 5000
PS_SECONDS = 5
RETRY_SECONDS = 2
COLORS = 6
EXPRESSION_HELP = ("Fields: tag, msg, app, text, pid, tid, uid, level\n"
                   "Operators: == != contains matches (or ~), and > >= < <= for numbers and "
                   "level\nCombine with && || ! and parentheses. A bare word searches tag, "
                   "message and app.")

CSS = """
.log { font-family: monospace; }
.lvl-V { opacity: 0.55; }
.lvl-D { opacity: 0.75; }
.lvl-W { color: #c88800; }
.lvl-E { color: #e01b24; }
.lvl-F { color: #ffffff; background: #c01c28; }
.crash { font-weight: bold; }
.rule-0 { background: rgba(53, 132, 228, 0.30); }
.rule-1 { background: rgba(46, 194, 126, 0.30); }
.rule-2 { background: rgba(245, 194, 17, 0.30); }
.rule-3 { background: rgba(255, 120, 0, 0.30); }
.rule-4 { background: rgba(145, 65, 172, 0.30); }
.rule-5 { background: rgba(153, 193, 241, 0.30); }
.marked { background: rgba(229, 165, 10, 0.60); }
"""


class LogItem(GObject.Object):
    marked = GObject.Property(type=bool, default=False)
    color = GObject.Property(type=int, default=-1)

    def __init__(self, line):
        super().__init__()
        self.line = line
        self.hidden = False


def descendants(widget):
    child = widget.get_first_child()
    while child:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()


def label(text="", css=None, xalign=0):
    widget = Gtk.Label(label=text, xalign=xalign)
    if css:
        widget.add_css_class(css)
    return widget


def save_text(window, text):
    name = time.strftime("logcat-%Y%m%d-%H%M%S.txt")

    def write(path):
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)

    # Gtk.FileDialog is GTK 4.10+; older GTK gets the deprecated chooser.
    if hasattr(Gtk, "FileDialog"):
        dialog = Gtk.FileDialog(initial_name=name)

        def done(_dialog, result):
            try:
                write(dialog.save_finish(result).get_path())
            except GLib.Error:
                pass

        dialog.save(window, None, done)
        return
    chooser = Gtk.FileChooserNative(transient_for=window, action=Gtk.FileChooserAction.SAVE)
    chooser.set_current_name(name)

    def response(_chooser, answer):
        if answer == Gtk.ResponseType.ACCEPT:
            write(chooser.get_file().get_path())
        chooser.destroy()

    chooser.connect("response", response)
    chooser.show()


def show_about(parent):
    details = dict(version=__version__, website=WEBSITE, license_type=Gtk.License.GPL_3_0,
                   copyright="© 2026 outusuke")
    # Adw.AboutDialog needs libadwaita 1.5; anything older falls back to GTK's own.
    if Adw and hasattr(Adw, "AboutDialog"):
        Adw.AboutDialog(application_name="Droid Log", developer_name="outusuke",
                        issue_url=WEBSITE + "/issues", **details).present(parent)
    else:
        Gtk.AboutDialog(transient_for=parent, modal=True, program_name="Droid Log",
                        authors=["outusuke"], **details).present()


class Window(Gtk.ApplicationWindow):
    def __init__(self, app, adb):
        super().__init__(application=app, title="Droid Log", default_width=1200,
                         default_height=780)
        self.adb = adb
        self.apps = AppMap()
        self.filter = Filter()
        self.devices = []
        self.serial = None
        self.stream = None
        self.stream_id = 0
        self.lines = queue.Queue()
        self.held = []
        self.ps_due = 0
        self.ps_busy = False
        self.updating = False
        self.connection = ""
        self.app_choices = [None]
        self.color_rules = []
        self.hidden_count = 0
        # Cleared if this phone's logcat rejects "-v uid" (older than Android 7).
        self.with_uid = True
        self.stream_lines = 0

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.build()
        GLib.timeout_add(DRAIN_MS, self.drain)
        GLib.timeout_add_seconds(RETRY_SECONDS, self.poll_devices)
        self.poll_devices()
        self.connect("close-request", lambda *_: self.stop_stream())

    def build(self):
        header = Gtk.HeaderBar()
        self.set_titlebar(header)
        self.device_names = Gtk.StringList()
        self.device_dropdown = Gtk.DropDown(model=self.device_names)
        self.device_dropdown.connect("notify::selected", lambda *_: self.on_device_selected())
        header.pack_start(self.device_dropdown)
        self.pause = Gtk.ToggleButton(label="Pause", tooltip_text="Stop adding new lines; "
                                      "they are kept and added on resume")
        self.pause.connect("toggled", lambda *_: self.on_pause())
        header.pack_end(self.pause)
        menu = Gio.Menu()
        menu.append("About Droid Log", "win.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Menu"))
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", lambda *_: show_about(self))
        self.add_action(about)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_child(outer)

        bar = Gtk.Box(spacing=6, margin_start=8, margin_end=8, margin_top=8, margin_bottom=6)
        outer.append(bar)
        self.app_names = Gtk.StringList.new(["All apps"])
        self.app_dropdown = Gtk.DropDown(model=self.app_names, enable_search=True,
                                         tooltip_text="Apps include processes they started, "
                                         "like Termux's shells")
        self.app_dropdown.set_expression(
            Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        self.app_dropdown.connect("notify::selected", lambda *_: self.on_app_selected())
        self.app_popup = next(
            (w for w in descendants(self.app_dropdown) if isinstance(w, Gtk.Popover)), None)
        for widget in descendants(self.app_popup) if self.app_popup else ():
            if isinstance(widget, Gtk.ScrolledWindow):
                # Otherwise the popup resizes to the widest row on screen while scrolling.
                widget.set_propagate_natural_width(False)
                widget.set_min_content_width(420)
        if self.app_popup:
            self.app_popup.connect("notify::visible", lambda *_: self.update_apps())
        bar.append(self.app_dropdown)
        self.level = Gtk.DropDown.new_from_strings(
            [f"{LEVEL_NAMES[level]} and up" if level != "F" else "Fatal only"
             for level in LEVELS])
        self.level.connect("notify::selected", lambda *_: self.apply_filter())
        bar.append(self.level)
        self.search = Gtk.SearchEntry(
            hexpand=True, placeholder_text="Search tag, message or app  (-word excludes)")
        self.search.connect("search-changed", lambda *_: self.apply_filter())
        bar.append(self.search)
        self.crashes = Gtk.ToggleButton(label="Crashes",
                                        tooltip_text="Only crash, ANR and fatal lines")
        self.crashes.connect("toggled", lambda *_: self.apply_filter())
        bar.append(self.crashes)
        self.follow = Gtk.ToggleButton(label="Follow", active=True,
                                       tooltip_text="Keep the newest line in view")
        self.follow.connect("toggled", lambda *_: self.follow.get_active() and self.scroll_end())
        bar.append(self.follow)
        clear = Gtk.Button(label="Clear", tooltip_text="Clear this view; the phone keeps its log")
        clear.connect("clicked", lambda *_: self.clear())
        bar.append(clear)
        save = Gtk.Button(label="Save…", tooltip_text="Save the lines that match the filters")
        save.connect("clicked", lambda *_: save_text(self, self.shown_text()))
        bar.append(save)

        self.expression = Gtk.Entry(
            margin_start=8, margin_end=8, margin_bottom=6,
            placeholder_text='Filter, e.g. tag == "Wifi" && level >= W   (Enter applies)',
            tooltip_text=EXPRESSION_HELP)
        self.expression.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY,
                                                "edit-clear-symbolic")
        self.expression.connect("icon-press", lambda *_: self.expression.set_text(""))
        self.expression.connect("changed", lambda *_: self.check_expression())
        self.expression.connect("activate", lambda *_: self.apply_expression())
        outer.append(self.expression)
        self.chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, margin_start=8,
                                 margin_end=8, margin_bottom=6, visible=False,
                                 max_children_per_line=12)
        outer.append(self.chips)

        self.store = Gio.ListStore(item_type=LogItem)
        self.custom_filter = Gtk.CustomFilter.new(
            lambda item: not item.hidden and self.filter.matches(item.line, self.apps))
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.custom_filter)
        self.selection = Gtk.MultiSelection(model=self.filtered)
        self.selection.connect("selection-changed", lambda *_: self.show_details())
        self.view = Gtk.ColumnView(model=self.selection, show_row_separators=False,
                                   reorderable=False)
        self.view.add_css_class("data-table")
        for title, value, expand in (
                ("Time", lambda line: line.time[6:], False),
                ("App", lambda line: self.apps.name(line) or str(line.pid), False),
                ("PID", lambda line: str(line.pid), False),
                ("Level", lambda line: line.level, False),
                ("Tag", lambda line: line.tag, False),
                ("Message", lambda line: line.message, True)):
            column = Gtk.ColumnViewColumn(title=title, factory=self.factory(value),
                                          expand=expand, resizable=True)
            if title in ("App", "Tag"):
                column.set_fixed_width(180)
            self.view.append_column(column)
        menu = Gtk.GestureClick(button=3)
        menu.connect("pressed", lambda _g, _n, x, y: self.show_menu(x, y))
        self.view.add_controller(menu)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.view.add_controller(keys)
        # Scrolling up means the user is reading, so stop jumping to the end.
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", lambda _c, _dx, dy: dy < 0 and self.follow.set_active(False))
        self.view.add_controller(scroll)
        self.scroller = Gtk.ScrolledWindow(child=self.view, vexpand=True)
        outer.append(self.scroller)

        self.details = label(css="log")
        self.details.set_selectable(True)
        self.details.set_wrap(True)
        self.details.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.details.set_margin_start(8)
        self.details.set_margin_end(8)
        self.details.set_visible(False)
        outer.append(self.details)
        self.status = label(css="dim-label")
        self.status.set_margin_start(8)
        self.status.set_margin_bottom(4)
        self.status.set_margin_top(4)
        outer.append(self.status)

    def factory(self, value):
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, item):
            text = label()
            text.set_ellipsize(Pango.EllipsizeMode.END)
            item.set_child(text)

        watching = {}

        def bind(_factory, item):
            row = item.get_item()
            line = row.line
            text = item.get_child()
            text.set_label(value(line))

            def style(*_):
                classes = ["log", f"lvl-{line.level}"]
                if line.crash:
                    classes.append("crash")
                if row.color >= 0:
                    classes.append(f"rule-{row.color}")
                if row.marked:
                    classes.append("marked")
                text.set_css_classes(classes)

            style()
            watching[item] = row.connect("notify", style)

        def unbind(_factory, item):
            row = item.get_item()
            if row and item in watching:
                row.disconnect(watching.pop(item))

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        factory.connect("unbind", unbind)
        return factory

    def selected_items(self):
        found = []
        selected = self.selection.get_selection()
        for index in range(selected.get_size()):
            item = self.filtered.get_item(selected.get_nth(index))
            if item:
                found.append(item)
        return found

    def selected_lines(self):
        return [item.line for item in self.selected_items()]

    def copy_selected(self):
        lines = self.selected_lines()
        if lines:
            self.get_clipboard().set("\n".join(line.text() for line in lines) + "\n")

    def on_key(self, _controller, keyval, _code, state):
        if not state & Gdk.ModifierType.CONTROL_MASK:
            return False
        shift = state & Gdk.ModifierType.SHIFT_MASK
        if keyval in (Gdk.KEY_c, Gdk.KEY_C):
            self.copy_selected()
        elif keyval in (Gdk.KEY_d, Gdk.KEY_D):
            self.hide_selected()
        elif keyval in (Gdk.KEY_m, Gdk.KEY_M):
            self.toggle_mark()
        elif shift and keyval in (Gdk.KEY_n, Gdk.KEY_N):
            self.jump_mark(1)
        elif shift and keyval in (Gdk.KEY_b, Gdk.KEY_B):
            self.jump_mark(-1)
        else:
            return False
        return True

    def show_menu(self, x, y):
        lines = self.selected_lines()
        if not lines:
            return
        first, count = lines[0], len(lines)
        plural = "s" if count > 1 else ""
        menu, group = Gio.Menu(), Gio.SimpleActionGroup()

        def add(parent, title, function):
            name = f"item{len(group.list_actions())}"
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_: function())
            group.add_action(action)
            parent.append(title.replace("_", "__"), f"log.{name}")

        def submenu(parent, title):
            child = Gio.Menu()
            parent.append_submenu(title, child)
            return child

        def section():
            child = Gio.Menu()
            menu.append_section(None, child)
            return child

        basics = section()
        add(basics, f"Copy {count} line{plural}", self.copy_selected)
        app = self.apps.app_of(first)
        if app and app != self.filter.app:
            add(basics, f"Show only {app}", lambda: self.select_app(app))
        add(basics, f"Search for tag {first.tag}", lambda: self.search.set_text(first.tag))

        rows = section()
        add(rows, f"Hide {count} line{plural}   Ctrl+D", self.hide_selected)
        add(rows, f"Mark or unmark {count} line{plural}   Ctrl+M", self.toggle_mark)
        add(rows, "Next mark   Ctrl+Shift+N", lambda: self.jump_mark(1))
        add(rows, "Previous mark   Ctrl+Shift+B", lambda: self.jump_mark(-1))
        add(rows, "Unmark all", self.unmark_all)

        who = self.apps.name(first)
        fields = [(f"Tag {first.tag}", f"tag == {quote(first.tag)}")]
        if who:
            fields.append((f"App {who}", f"app == {quote(who)}"))
        fields.append((f"PID {first.pid}", f"pid == {first.pid}"))
        if first.message:
            short = first.message[:40] + ("…" if len(first.message) > 40 else "")
            fields.append((f"Message {short}", f"msg == {quote(first.message)}"))

        rules = section()
        apply = submenu(rules, "Apply as filter")
        for title, join, negate in (
                ("Selected", "", False), ("Not selected", "", True),
                ("…and selected", "&&", False), ("…or selected", "||", False),
                ("…and not selected", "&&", True), ("…or not selected", "||", True)):
            part = submenu(apply, title)
            for name, test in fields:
                add(part, name, lambda t=test, j=join, n=negate: self.apply_as_filter(t, j, n))
        hide, color = submenu(rules, "Hide all lines with"), submenu(rules, "Colorize lines with")
        for name, test in fields:
            add(hide, name, lambda t=test: self.apply_as_filter(t, "&&", True))
            add(color, name, lambda t=test: self.add_color(t))

        popover = Gtk.PopoverMenu.new_from_model(menu)
        popover.insert_action_group("log", group)
        popover.set_has_arrow(False)
        popover.set_parent(self.view)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
        popover.popup()

    def check_expression(self):
        text = self.expression.get_text()
        try:
            compile_expression(text)
        except ExpressionError as error:
            self.expression.add_css_class("error")
            self.expression.set_tooltip_text(str(error))
            return
        self.expression.remove_css_class("error")
        self.expression.set_tooltip_text(EXPRESSION_HELP)
        if not text.strip() and self.filter.expression:
            self.apply_expression()

    def apply_expression(self):
        try:
            self.filter.expression = compile_expression(self.expression.get_text())
        except ExpressionError:
            return
        self.apply_filter()

    def apply_as_filter(self, test, join, negate):
        clause = f"!({test})" if negate else test
        current = self.expression.get_text().strip()
        self.expression.set_text(f"({current}) {join} {clause}" if join and current else clause)
        self.apply_expression()

    def add_color(self, test):
        if all(test != text for text, _ in self.color_rules):
            self.color_rules.append((test, compile_expression(test)))
            self.recolor()
            self.refresh_chips()

    def remove_color(self, test):
        self.color_rules = [rule for rule in self.color_rules if rule[0] != test]
        self.recolor()
        self.refresh_chips()

    def color_for(self, line):
        for number, (_, test) in enumerate(self.color_rules):
            if test(line, self.apps):
                return number % COLORS
        return -1

    def recolor(self):
        for index in range(self.store.get_n_items()):
            item = self.store.get_item(index)
            color = self.color_for(item.line)
            if item.color != color:
                item.color = color

    def hide_selected(self):
        for item in self.selected_items():
            item.hidden = True
        self.refresh_chips()
        self.apply_filter()

    def unhide_all(self):
        for index in range(self.store.get_n_items()):
            self.store.get_item(index).hidden = False
        self.refresh_chips()
        self.apply_filter()

    def toggle_mark(self):
        items = self.selected_items()
        mark = not all(item.marked for item in items)
        for item in items:
            item.marked = mark

    def unmark_all(self):
        for index in range(self.store.get_n_items()):
            self.store.get_item(index).marked = False

    def jump_mark(self, step):
        count = self.filtered.get_n_items()
        selected = self.selection.get_selection()
        if not selected.get_size():
            start = -1 if step > 0 else count
        else:
            start = selected.get_maximum() if step > 0 else selected.get_minimum()
        for offset in range(1, count + 1):
            index = (start + step * offset) % count
            if self.filtered.get_item(index).marked:
                self.follow.set_active(False)
                self.selection.select_item(index, True)
                self.scroll_to_index(index, focus=True)
                return

    def refresh_chips(self):
        self.hidden_count = sum(self.store.get_item(i).hidden
                                for i in range(self.store.get_n_items()))
        while (child := self.chips.get_first_child()):
            self.chips.remove(child)
        chips = []
        if self.hidden_count:
            chips.append((f"{self.hidden_count:,} hidden lines", None, self.unhide_all))
        for number, (text, _) in enumerate(self.color_rules):
            chips.append((f"Color {text}", number % COLORS, lambda t=text: self.remove_color(t)))
        for title, color, remove in chips:
            button = Gtk.Button(label=f"{title}  ✕", tooltip_text="Click to remove")
            button.add_css_class("pill")
            if color is not None:
                button.add_css_class(f"rule-{color}")
            button.connect("clicked", lambda _b, remove=remove: remove())
            self.chips.append(button)
        self.chips.set_visible(bool(chips))

    def clear(self):
        self.store.remove_all()
        self.refresh_chips()
        self.update_status()

    def show_details(self):
        lines = self.selected_lines()
        self.details.set_visible(len(lines) == 1)
        if len(lines) == 1:
            line = lines[0]
            who = self.apps.name(line)
            self.details.set_label(f"{line.text()}" + (f"\n{who}" if who else ""))

    def shown_text(self):
        return "".join(self.filtered.get_item(i).line.text() + "\n"
                       for i in range(self.filtered.get_n_items()))

    def apply_filter(self):
        self.filter.min_level = LEVELS[self.level.get_selected()]
        self.filter.text = self.search.get_text().strip()
        self.filter.crashes_only = self.crashes.get_active()
        following = self.follow.get_active()
        anchor = None if following else self.top_time()
        self.custom_filter.changed(Gtk.FilterChange.DIFFERENT)
        self.update_status()
        if following:
            self.scroll_end()
            # Rows are laid out after the filter settles, so scroll once more then.
            GLib.timeout_add(100, lambda: self.scroll_end())
        elif anchor:
            GLib.idle_add(self.scroll_to_time, anchor)

    def top_time(self):
        adjustment = self.scroller.get_vadjustment()
        count, upper = self.filtered.get_n_items(), adjustment.get_upper()
        if not count or not upper:
            return None
        index = min(count - 1, int(adjustment.get_value() / upper * count))
        return self.filtered.get_item(index).line.time

    def scroll_to_time(self, time_text):
        # Lines are in time order, so bisect for the first one at or after the old top line.
        low, high = 0, self.filtered.get_n_items()
        while low < high:
            middle = (low + high) // 2
            if self.filtered.get_item(middle).line.time < time_text:
                low = middle + 1
            else:
                high = middle
        if self.filtered.get_n_items():
            self.scroll_to_index(min(low, self.filtered.get_n_items() - 1))

    def scroll_to_index(self, index, focus=False):
        if hasattr(self.view, "scroll_to"):
            flags = Gtk.ListScrollFlags.FOCUS if focus else Gtk.ListScrollFlags.NONE
            self.view.scroll_to(index, None, flags, None)
        else:
            adjustment = self.scroller.get_vadjustment()
            count = self.filtered.get_n_items()
            adjustment.set_value(adjustment.get_upper() * index / count
                                 - adjustment.get_page_size() / 2)

    def on_app_selected(self):
        if self.updating:
            return
        index = self.app_dropdown.get_selected()
        self.filter.app = self.app_choices[index] if index < len(self.app_choices) else None
        self.apply_filter()

    def select_app(self, app):
        if app in self.app_choices:
            self.app_dropdown.set_selected(self.app_choices.index(app))

    def update_apps(self):
        # Changing the list under an open popup throws its scroll position away.
        if self.app_popup and self.app_popup.get_visible():
            return
        running, stopped = self.apps.apps()
        if self.filter.app and self.filter.app not in running + stopped:
            stopped.append(self.filter.app)
        choices = [None] + running + stopped
        names = (["All apps"] + running + [f"{app} (not running)" for app in stopped])
        current = [self.app_names.get_string(i) for i in range(self.app_names.get_n_items())]
        if names == current:
            return
        self.updating = True
        self.app_choices = choices
        self.app_names.splice(0, len(current), names)
        self.app_dropdown.set_selected(choices.index(self.filter.app))
        self.updating = False

    def update_status(self):
        total, shown = self.store.get_n_items(), self.filtered.get_n_items()
        device = next((d.label for d in self.devices if d.serial == self.serial), None)
        parts = [f"{total:,} lines" + (f", {shown:,} shown" if shown != total else "")]
        if self.held:
            parts.append(f"{len(self.held):,} waiting while paused")
        parts.append(self.connection or (f"Reading {device}" if device else ""))
        self.status.set_label(" · ".join(p for p in parts if p))

    def scroll_end(self):
        def go():
            count = self.filtered.get_n_items()
            # ColumnView.scroll_to is GTK 4.12+.
            if count and hasattr(self.view, "scroll_to"):
                self.view.scroll_to(count - 1, None, Gtk.ListScrollFlags.NONE, None)
            else:
                adjustment = self.scroller.get_vadjustment()
                adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
            return False

        GLib.idle_add(go)

    def on_pause(self):
        if not self.pause.get_active() and self.held:
            self.add_lines(self.held)
            self.held = []
        self.update_status()

    def add_lines(self, lines):
        if len(lines) > MAX_LINES:
            lines = lines[-MAX_LINES:]
        overflow = self.store.get_n_items() + len(lines) - MAX_LINES
        if overflow > 0:
            # Trimmed in chunks; removing one line per new line would be slow.
            self.store.splice(0, min(self.store.get_n_items(), overflow + TRIM), [])
            if self.hidden_count:
                self.refresh_chips()
        items = [LogItem(line) for line in lines]
        if self.color_rules:
            for item in items:
                item.color = self.color_for(item.line)
        self.store.splice(self.store.get_n_items(), 0, items)
        if self.follow.get_active():
            self.scroll_end()

    def drain(self):
        lines, unknown = [], False
        while len(lines) < DRAIN_BATCH:
            try:
                stream_id, line = self.lines.get_nowait()
            except queue.Empty:
                break
            if stream_id != self.stream_id:
                continue
            if line is None:
                self.on_stream_ended()
                continue
            lines.append(line)
            self.stream_lines += 1
            unknown = unknown or line.pid not in self.apps.by_pid
        if lines:
            if self.pause.get_active():
                self.held = (self.held + lines)[-MAX_LINES:]
            else:
                self.add_lines(lines)
        # A new pid asks for ps early, but at most once a second.
        now = time.monotonic()
        if now >= self.ps_due or (unknown and now >= self.ps_due - PS_SECONDS + 1):
            self.refresh_processes()
        if lines or unknown:
            self.update_status()
        return True

    def run_async(self, work, done):
        def thread():
            try:
                result, error = work(), None
            except AdbError as caught:
                result, error = None, caught
            GLib.idle_add(lambda: done(result, error) and False)

        threading.Thread(target=thread, daemon=True).start()

    def refresh_processes(self):
        if self.ps_busy or not self.serial:
            return
        self.ps_busy = True
        self.ps_due = time.monotonic() + PS_SECONDS
        serial = self.serial

        def done(processes, _error):
            self.ps_busy = False
            if processes and serial == self.serial and self.apps.update(processes):
                self.update_apps()
                # Lines that arrived before their pid was known can now match an app filter.
                if self.filter.app or self.filter.text:
                    self.custom_filter.changed(Gtk.FilterChange.DIFFERENT)

        self.run_async(lambda: self.adb.processes(serial), done)

    def poll_devices(self):
        def done(devices, error):
            if isinstance(error, AdbNotFound):
                self.connection = "adb was not found. Install Android platform-tools."
            elif error:
                self.connection = f"adb failed: {error}"
            self.devices = [d for d in devices or [] if d.state == "device"]
            names = [d.label for d in self.devices] or ["No device"]
            current = [self.device_names.get_string(i)
                       for i in range(self.device_names.get_n_items())]
            if names != current:
                self.updating = True
                self.device_names.splice(0, len(current), names)
                serials = [d.serial for d in self.devices]
                self.device_dropdown.set_selected(
                    serials.index(self.serial) if self.serial in serials else 0)
                self.updating = False
                self.on_device_selected()
            if not self.devices:
                if not error:
                    self.connection = "No device. Plug in a phone with USB debugging enabled."
                self.stop_stream()
                self.serial = None
            elif self.stream is None:
                self.start_stream()
            self.update_status()

        self.run_async(self.adb.devices, done)
        return True

    def on_device_selected(self):
        if self.updating:
            return
        index = self.device_dropdown.get_selected()
        serial = self.devices[index].serial if index < len(self.devices) else None
        if serial and serial != self.serial:
            self.serial = serial
            self.with_uid = True
            self.apps = AppMap()
            self.clear()
            self.held = []
            self.update_apps()
            self.start_stream()

    def start_stream(self):
        self.stop_stream()
        if not self.serial:
            return
        self.stream_id += 1
        stream_id = self.stream_id
        self.stream_lines = 0
        try:
            self.stream = self.adb.logcat(self.serial, self.with_uid)
        except AdbError as error:
            self.connection = f"Could not start logcat: {error}"
            return
        self.connection = ""
        process = self.stream
        with_uid = self.with_uid

        def read():
            parsed = unparsed = 0
            for text in process.stdout:
                line = parse_line(text)
                if line:
                    parsed += 1
                    self.lines.put((stream_id, line))
                elif with_uid and not parsed and not text.startswith("---"):
                    unparsed += 1
                    # Output we can't read; ending the stream retries without -v uid.
                    if unparsed == 20:
                        process.terminate()
            self.lines.put((stream_id, None))

        threading.Thread(target=read, daemon=True).start()
        self.refresh_processes()
        self.refresh_packages()

    def refresh_packages(self):
        serial = self.serial

        def done(packages, _error):
            if packages and serial == self.serial:
                self.apps.set_installed(packages)
                self.update_apps()
                if self.filter.app:
                    self.custom_filter.changed(Gtk.FilterChange.DIFFERENT)

        self.run_async(lambda: self.adb.packages(serial), done)

    def stop_stream(self):
        if self.stream:
            self.stream.terminate()
            self.stream = None
        self.stream_id += 1

    def on_stream_ended(self):
        # Usually a disconnect; the device poll starts a new stream once it is back.
        if self.with_uid and not self.stream_lines:
            self.with_uid = False
        self.stream = None
        self.connection = "Log stream ended, reconnecting…"
        self.update_status()


def main(argv):
    base = Adw.Application if Adw else Gtk.Application
    app = base(application_id="local.droidlog", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", lambda a: Window(a, Adb()).present())
    return app.run(argv)
