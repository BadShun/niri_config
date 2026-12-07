"""Show a clock and interactive monthly calendar below Waybar."""

from calendar import month_name, monthrange
from datetime import date, datetime
import json
import locale
import os
from pathlib import Path
import subprocess
import sys

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell


def clicked_monitor():
    # Niri focuses the output before delivering the Waybar click.
    display = Gdk.Display.get_default()
    if display.get_n_monitors() == 1:
        return display.get_monitor(0)
    try:
        output = json.loads(subprocess.check_output(
            ["niri", "msg", "--json", "focused-output"], text=True, timeout=1,
        ))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if output and (logical := output.get("logical")):
        return display.get_monitor_at_point(logical["x"], logical["y"])
    return None


class ClockPopup(Gtk.ApplicationWindow):
    def __init__(self, app, control, monitor):
        showing_time = control == "time"
        super().__init__(application=app, title="时间" if showing_time else "日历")
        self.control = control
        self.monitor = monitor
        self.set_name("waybar-clock-popup")
        self.set_decorated(False)
        self.set_size_request(180 if showing_time else 280, -1)
        self.set_visual(self.get_screen().get_rgba_visual())
        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "waybar-clock-popup")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_exclusive_zone(self, 0)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, 5)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        if monitor is not None:
            GtkLayerShell.set_monitor(self, monitor)

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.get_style_context().add_class("panel")
        self.add(panel)

        if showing_time:
            self.add_clock(panel)
        else:
            self.add_calendar(panel)

        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        screen = self.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect("destroy", lambda _: Gtk.StyleContext.remove_provider_for_screen(screen, css))

    def add_clock(self, panel):
        self.time_label = Gtk.Label()
        self.time_label.get_style_context().add_class("time")
        panel.add(self.time_label)
        self.refresh_clock()
        timer = GLib.timeout_add(1000, self.refresh_clock)
        self.connect("destroy", lambda _: GLib.source_remove(timer))

    def add_calendar(self, panel):
        # Use Chinese labels with Sunday first, including in GTK's date grid.
        try:
            locale.setlocale(locale.LC_TIME, "zh_SG.UTF-8")
        except locale.Error:
            locale.setlocale(locale.LC_TIME, "C")

        self.date_label = Gtk.Label()
        self.date_label.get_style_context().add_class("date")
        panel.add(self.date_label)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("calendar-card")
        panel.add(card)

        header = Gtk.Box(spacing=6, homogeneous=True)
        header.get_style_context().add_class("calendar-header")
        card.add(header)
        self.year_label = Gtk.Label()
        self.month_label = Gtk.Label()
        header.add(self.calendar_controls(self.year_label, 12, "上一年", "下一年"))
        header.add(self.calendar_controls(self.month_label, 1, "上个月", "下个月"))

        self.calendar = Gtk.Calendar(show_heading=False)
        self.calendar.connect("month-changed", self.update_calendar_header)
        card.add(self.calendar)

        today_button = Gtk.Button(label="回到今天", halign=Gtk.Align.END)
        today_button.connect("clicked", self.go_to_today)
        panel.add(today_button)

        self.today = None
        self.refresh_date()
        self.go_to_today()
        timer = GLib.timeout_add_seconds(1, self.refresh_date)
        self.connect("destroy", lambda _: GLib.source_remove(timer))

    def calendar_controls(self, label, step, previous, following):
        controls = Gtk.Box(spacing=3)
        controls.pack_start(self.calendar_arrow(previous, False, -step), False, False, 0)
        controls.pack_start(label, True, True, 0)
        controls.pack_end(self.calendar_arrow(following, True, step), False, False, 0)
        return controls

    def calendar_arrow(self, description, forward, step):
        icon = "go-next-symbolic" if forward else "go-previous-symbolic"
        image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        image.set_pixel_size(16)
        button = Gtk.Button(image=image, focus_on_click=False)
        button.set_tooltip_text(description)
        button.get_accessible().set_name(description)
        button.connect("clicked", self.move_calendar, step)
        return button

    def move_calendar(self, _button, step):
        year, month, day = self.calendar.get_date()
        year, month = divmod(year * 12 + month + step, 12)
        if date.min.year <= year <= date.max.year:
            self.calendar.select_month(month, year)
            self.calendar.select_day(min(day, monthrange(year, month + 1)[1]))

    def update_calendar_header(self, calendar):
        year, month, _ = calendar.get_date()
        self.year_label.set_text(str(year))
        self.month_label.set_text(month_name[month + 1])
        self.mark_today(calendar)

    def refresh_clock(self):
        self.time_label.set_text(datetime.now().strftime("%H:%M:%S"))
        return GLib.SOURCE_CONTINUE

    def refresh_date(self):
        today = date.today()
        if today != self.today:
            self.today = today
            weekday = "一二三四五六日"[today.weekday()]
            self.date_label.set_text(f"{today.year}年{today.month}月{today.day}日 · 星期{weekday}")
            self.mark_today(self.calendar)
        return GLib.SOURCE_CONTINUE

    def mark_today(self, calendar):
        calendar.clear_marks()
        year, month, _ = calendar.get_date()
        if (year, month + 1) == (self.today.year, self.today.month):
            calendar.mark_day(self.today.day)

    def go_to_today(self, _button=None):
        self.calendar.select_month(self.today.month - 1, self.today.year)
        self.calendar.select_day(self.today.day)

    def show_popup(self):
        display = self.get_display()
        for index in range(display.get_n_monitors()):
            dismiss = Gtk.Window(decorated=False)
            dismiss.set_name("waybar-clock-dismiss")
            dismiss.set_visual(dismiss.get_screen().get_rgba_visual())
            GtkLayerShell.init_for_window(dismiss)
            GtkLayerShell.set_namespace(dismiss, "waybar-clock-dismiss")
            GtkLayerShell.set_layer(dismiss, GtkLayerShell.Layer.TOP)
            GtkLayerShell.set_monitor(dismiss, display.get_monitor(index))
            # Cover the work area below the bar so its time and date stay clickable.
            GtkLayerShell.set_exclusive_zone(dismiss, 0)
            GtkLayerShell.set_keyboard_mode(dismiss, GtkLayerShell.KeyboardMode.NONE)
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                         GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(dismiss, edge, True)
            dismiss.add_events(Gdk.EventMask.BUTTON_RELEASE_MASK)
            dismiss.connect("button-release-event", self.dismiss_on_click)
            self.connect("destroy", lambda _, window=dismiss: window.destroy())
            dismiss.show()
        self.show_all()

    def dismiss_on_click(self, _window, _event):
        self.destroy()
        return True


def toggle_popup(app, command_line):
    args = command_line.get_arguments()[1:]
    if len(args) != 1 or args[0] not in ("time", "date"):
        return 2
    control = args[0]
    monitor = clicked_monitor()
    if window := next(iter(app.get_windows()), None):
        window.destroy()
        if window.control == control and window.monitor == monitor:
            return 0
    ClockPopup(app, control, monitor).show_popup()
    return 0


if __name__ == "__main__":
    instance = Path(os.environ.get("NIRI_SOCKET", "")).stem.rsplit(".", 1)[-1]
    app = Gtk.Application(
        application_id=f"org.niri.WaybarClock.s{instance if instance.isdigit() else '0'}",
        flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
    )
    app.connect("command-line", toggle_popup)
    raise SystemExit(app.run(sys.argv))
