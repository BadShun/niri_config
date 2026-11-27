import os
from pathlib import Path
import subprocess
import sys

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell


SINK = "@DEFAULT_AUDIO_SINK@"
POPUP_WIDTH = 168
# Logical pixels from the right edge to the centers of the fixed slots in style.css.
CENTER_FROM_RIGHT = {"brightness": 274, "volume": 210}


class SliderPopup(Gtk.ApplicationWindow):
    def __init__(self, app, control):
        super().__init__(application=app)
        self.control = control
        self.set_name("waybar-slider-popup")
        self.set_decorated(False)
        self.set_size_request(POPUP_WIDTH, -1)
        self.set_visual(self.get_screen().get_rgba_visual())
        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "waybar-slider-popup")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_exclusive_zone(self, 0)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.ON_DEMAND)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self, edge, True)
        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, 5)
        GtkLayerShell.set_margin(
            self, GtkLayerShell.Edge.RIGHT, CENTER_FROM_RIGHT[control] - POPUP_WIDTH // 2,
        )

        brightness = control == "brightness"
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5 if brightness else 0, 100, 1)
        self.scale.set_draw_value(False)
        self.scale.get_accessible().set_name("屏幕亮度" if brightness else "音量")
        self.add(self.scale)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )
        self.connect("destroy", lambda window: Gtk.StyleContext.remove_provider_for_screen(
            window.get_screen(), css,
        ))

    def show_slider(self):
        try:
            value = self.read_level()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"Waybar slider: {error}", file=sys.stderr)
            self.destroy()
            return

        self.scale.set_value(value)
        self.change_handler = self.scale.connect("value-changed", self.write_level)
        timer = GLib.timeout_add(400, self.refresh)
        self.connect("destroy", lambda _: GLib.source_remove(timer))
        self.connect("key-press-event", self.on_key_press)
        self.show_all()

    def read_level(self):
        if self.control == "brightness":
            output = subprocess.check_output(
                ["brightnessctl", "--class=backlight", "--machine-readable", "info"],
                text=True, timeout=1,
            )
            self.device, _, current, _, maximum = output.strip().split(",")
            self.maximum = max(1, int(maximum))
            return round(100 * int(current) / self.maximum)

        output = subprocess.check_output(["wpctl", "get-volume", SINK], text=True, timeout=1)
        _, volume, *status = output.split()
        self.muted = "[MUTED]" in status
        return 0 if self.muted else round(100 * float(volume))

    def refresh(self):
        try:
            value = self.read_level()
        except (OSError, ValueError, subprocess.SubprocessError):
            return GLib.SOURCE_CONTINUE
        with self.scale.handler_block(self.change_handler):
            self.scale.set_value(value)
        return GLib.SOURCE_CONTINUE

    def write_level(self, scale):
        value = round(scale.get_value())
        try:
            if self.control == "brightness":
                level = (value * self.maximum + 50) // 100
                Gio.bus_get_sync(Gio.BusType.SYSTEM).call_sync(
                    "org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                    "org.freedesktop.login1.Session", "SetBrightness",
                    GLib.Variant("(ssu)", ("backlight", self.device, level)),
                    None, Gio.DBusCallFlags.NONE, 1000, None,
                )
            else:
                subprocess.run(["wpctl", "set-volume", SINK, f"{value}%"], check=True, timeout=1)
                if self.muted:
                    subprocess.run(["wpctl", "set-mute", SINK, "0"], check=True, timeout=1)
                    self.muted = False
        except (OSError, GLib.Error, subprocess.SubprocessError) as error:
            print(f"Waybar slider: {error}", file=sys.stderr)

    def on_key_press(self, _window, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False


def toggle_popup(app, command_line):
    arguments = command_line.get_arguments()[1:]
    if len(arguments) != 1 or arguments[0] not in CENTER_FROM_RIGHT:
        return 2
    control = arguments[0]
    if current := next(iter(app.get_windows()), None):
        current.destroy()
        if current.control == control:
            return 0
    SliderPopup(app, control).show_slider()
    return 0


if __name__ == "__main__":
    instance = Path(os.environ.get("NIRI_SOCKET", "")).stem.rsplit(".", 1)[-1]
    app = Gtk.Application(
        application_id=f"org.niri.WaybarSlider.s{instance if instance.isdigit() else '0'}",
        flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
    )
    app.connect("command-line", toggle_popup)
    raise SystemExit(app.run(sys.argv))
