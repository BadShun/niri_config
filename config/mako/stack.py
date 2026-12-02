import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GLibUnix", "2.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GLibUnix, Gtk, GtkLayerShell, Pango


MAKO_NAME = "org.freedesktop.Notifications"
MAKO_PATH = "/fr/emersion/Mako"
MAKO_INTERFACE = "fr.emersion.Mako"
STACK_MODE = "stacked-popups"
VISIBLE_LIMIT = 3
STACK_WIDTH = 344
STACK_TRANSITION_MS = 200


def on_nested_output():
    if not os.environ.get("NIRI_SOCKET"):
        return False
    try:
        outputs = json.loads(subprocess.check_output(
            ["niri", "msg", "--json", "outputs"], timeout=2,
        ))
    except (OSError, ValueError, subprocess.SubprocessError):
        return True
    return "winit" in outputs


def notification_icon(notification):
    icon = notification.get("app-icon", "")
    if icon.startswith(("/", "file://")):
        try:
            path = GLib.filename_from_uri(icon)[0] if icon.startswith("file://") else icon
            return Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 32, 32, True))
        except GLib.Error:
            pass
    elif icon:
        theme = Gtk.IconTheme.get_default()
        symbolic = f"{icon}-symbolic"
        if theme.has_icon(symbolic):
            icon = symbolic
        if theme.has_icon(icon):
            image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DIALOG)
            image.set_pixel_size(32)
            return image

    entry = notification.get("desktop-entry", "")
    if entry and (app := Gio.DesktopAppInfo.new(f"{entry.removesuffix('.desktop')}.desktop")):
        if app_icon := app.get_icon():
            image = Gtk.Image.new_from_gicon(app_icon, Gtk.IconSize.DIALOG)
            image.set_pixel_size(32)
            return image
    return None


def notification_label(text, style_class, max_lines):
    label = Gtk.Label(label=text, xalign=0, yalign=0)
    label.get_style_context().add_class(style_class)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_max_width_chars(30)
    label.set_lines(max_lines)
    return label


class NotificationCards(Gtk.Box):
    def do_get_preferred_height(self):
        # GtkScrolledWindow queries the child's height without supplying a width.
        # Measure wrapped labels at the popup width.
        minimum_width, _ = self.get_preferred_width()
        return self.get_preferred_height_for_width(max(STACK_WIDTH, minimum_width))


class NotificationStack:
    def __init__(self, app):
        self.notifications = []
        self.owner = None
        self.refresh_source = 0
        self.window = Gtk.ApplicationWindow(application=app)
        self.window.set_name("notification-stack")
        self.window.set_decorated(False)
        self.window.set_resizable(False)
        self.window.set_default_size(STACK_WIDTH, -1)
        self.window.set_visual(self.window.get_screen().get_rgba_visual())
        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_namespace(self.window, "niri-notification-stack")
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.OVERLAY)
        # Let the compositor place notifications below reserved surfaces such as Waybar.
        GtkLayerShell.set_exclusive_zone(self.window, 0)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self.window, edge, True)
            GtkLayerShell.set_margin(self.window, edge, 12)

        cards = NotificationCards(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        cards.set_size_request(STACK_WIDTH, -1)
        self.leading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        cards.pack_start(self.leading, False, False, 0)

        pile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack_front = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        pile.pack_start(self.stack_front, False, False, 0)

        self.stack_edges = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
            transition_duration=STACK_TRANSITION_MS,
            reveal_child=True,
        )
        self.stack_edges.add(Gtk.Box(orientation=Gtk.Orientation.VERTICAL))
        pile.pack_start(self.stack_edges, False, False, 0)

        self.stack_overflow = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
            transition_duration=STACK_TRANSITION_MS,
        )
        self.stack_overflow.add(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8))
        self.stack_overflow.connect("notify::child-revealed", self.on_overflow_transition_end)
        pile.pack_start(self.stack_overflow, False, False, 0)

        stack_target = Gtk.EventBox()
        stack_target.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK)
        stack_target.connect("enter-notify-event", self.on_stack_enter)
        stack_target.add(pile)
        cards.pack_start(stack_target, False, False, 0)

        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_propagate_natural_height(True)
        self.scroller.add(cards)
        area = Gtk.EventBox()
        area.add_events(Gdk.EventMask.LEAVE_NOTIFY_MASK)
        area.connect("leave-notify-event", self.on_area_leave)
        area.add(self.scroller)
        self.window.add(area)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("stack.css")))
        Gtk.StyleContext.add_provider_for_screen(
            self.window.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self.backend = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION, Gio.DBusProxyFlags.GET_INVALIDATED_PROPERTIES,
            None, MAKO_NAME, MAKO_PATH, MAKO_INTERFACE, None,
        )
        self.backend.connect("notify::g-name-owner", self.on_owner_changed)
        self.backend.connect("g-properties-changed", self.on_properties_changed)
        app.connect("shutdown", self.on_shutdown)
        self.on_owner_changed()

    def call(self, method, parameters=None):
        reply = self.backend.call_sync(method, parameters, Gio.DBusCallFlags.NONE, 2000, None)
        return reply.unpack()

    def set_stack_mode(self, enabled):
        modes, = self.call("ListModes")
        if enabled != (STACK_MODE in modes):
            if enabled:
                modes.append(STACK_MODE)
            else:
                modes.remove(STACK_MODE)
            self.call("SetModes", GLib.Variant("(as)", (modes,)))

    def on_owner_changed(self, *_args):
        self.owner = None
        owner = self.backend.get_name_owner()
        if owner and self.backend.get_cached_property("Notifications") is not None:
            try:
                self.set_stack_mode(True)
                self.owner = owner
            except GLib.Error as error:
                print(f"Notification stack: {error.message}", file=sys.stderr)
        self.schedule_refresh()

    def on_shutdown(self, _app):
        if self.owner and self.backend.get_name_owner() == self.owner:
            try:
                self.set_stack_mode(False)
            except GLib.Error as error:
                print(f"Notification stack: {error.message}", file=sys.stderr)

    def on_properties_changed(self, _proxy, changed, invalidated):
        if {"Notifications", "Modes"} & (changed.unpack().keys() | set(invalidated)):
            self.schedule_refresh()

    def schedule_refresh(self):
        if not self.refresh_source:
            self.refresh_source = GLib.idle_add(self.refresh)

    def refresh(self):
        self.refresh_source = 0
        notifications = []
        if self.owner:
            modes = self.backend.get_cached_property("Modes")
            active = self.backend.get_cached_property("Notifications")
            if modes is not None and active is not None:
                enabled_modes = modes.unpack()
                if STACK_MODE in enabled_modes and "do-not-disturb" not in enabled_modes:
                    notifications = active.unpack()
        if notifications != self.notifications:
            self.notifications = notifications
            self.render()
        return GLib.SOURCE_REMOVE

    def dismiss(self, notification_id):
        self.call("DismissNotifications", GLib.Variant("(a{sv})", ({
            "id": GLib.Variant("u", notification_id),
        },)))

    def invoke(self, notification_id, action):
        self.call("InvokeAction", GLib.Variant("(us)", (notification_id, action)))

    def card(self, notification):
        notification_id = notification["id"]
        card = Gtk.Box(spacing=10)
        card.get_style_context().add_class("card")
        if notification.get("urgency") == 2:
            card.get_style_context().add_class("critical")
        if icon := notification_icon(notification):
            icon.set_valign(Gtk.Align.START)
            card.pack_start(icon, False, False, 0)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        summary = notification.get("summary") or notification.get("app-name", "")
        content.pack_start(notification_label(summary, "summary", 2), False, False, 0)
        if body := notification.get("body"):
            body_label = notification_label(body, "body", 3)
            try:
                Pango.parse_markup(body, -1, "\0")
                body_label.set_markup(body)
            except GLib.Error:
                pass
            content.pack_start(body_label, False, False, 0)

        if actions := notification.get("actions"):
            buttons = Gtk.FlowBox()
            buttons.set_selection_mode(Gtk.SelectionMode.NONE)
            buttons.set_homogeneous(False)
            buttons.set_max_children_per_line(3)
            for key, title in actions.items():
                label = title or ("打开" if key == "default" else key)
                button = Gtk.Button()
                button.add(notification_label(label, "action", 1))
                button.connect("clicked", lambda _button, action=key: self.invoke(notification_id, action))
                buttons.add(button)
            content.pack_start(buttons, False, False, 0)

        card.pack_start(content, True, True, 0)
        close = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
        close.set_valign(Gtk.Align.START)
        close.get_accessible().set_name("关闭通知")
        close.connect("clicked", lambda _button: self.dismiss(notification_id))
        card.pack_end(close, False, False, 0)
        return card

    def on_stack_enter(self, _widget, event):
        if (event.mode == Gdk.CrossingMode.NORMAL and event.detail != Gdk.NotifyType.INFERIOR
                and not self.stack_overflow.get_reveal_child() and len(self.notifications) > VISIBLE_LIMIT):
            monitor = self.window.get_display().get_monitor_at_window(self.window.get_window())
            if monitor:
                height = monitor.get_geometry().height
                # Leave room for the top bar and margins even when the list fills the output.
                self.scroller.set_max_content_height(max(1, height - max(72, height // 10)))
            if not self.stack_overflow.get_child().get_children():
                self.render_overflow()
            self.stack_edges.set_reveal_child(False)
            self.stack_overflow.set_reveal_child(True)
        return False

    def on_area_leave(self, _widget, event):
        if (event.mode == Gdk.CrossingMode.NORMAL and event.detail != Gdk.NotifyType.INFERIOR
                and self.stack_overflow.get_reveal_child()):
            self.collapse_stack()
        return False

    def collapse_stack(self):
        self.scroller.get_vadjustment().set_value(0)
        self.stack_overflow.set_reveal_child(False)
        self.stack_edges.set_reveal_child(True)

    def on_overflow_transition_end(self, revealer, _property):
        if not revealer.get_reveal_child() and not revealer.get_child_revealed():
            for child in revealer.get_child().get_children():
                child.destroy()

    def render_overflow(self):
        overflow = self.stack_overflow.get_child()
        for child in overflow.get_children():
            child.destroy()
        for notification in self.notifications[VISIBLE_LIMIT:]:
            overflow.pack_start(self.card(notification), False, False, 0)
        overflow.show_all()

    def render_pile(self):
        for child in self.stack_front.get_children():
            child.destroy()
        if len(self.notifications) >= VISIBLE_LIMIT:
            self.stack_front.pack_start(self.card(self.notifications[VISIBLE_LIMIT - 1]), False, False, 0)

        edges = self.stack_edges.get_child()
        for child in edges.get_children():
            child.destroy()
        hidden_count = len(self.notifications) - VISIBLE_LIMIT
        for depth in range(1, min(hidden_count, 2) + 1):
            edge = Gtk.Box()
            edge.set_size_request(-1, 7)
            edge.set_margin_start(8 * depth)
            edge.set_margin_end(8 * depth)
            edge.get_style_context().add_class("stack-edge")
            edges.pack_start(edge, False, False, 0)

        if self.stack_overflow.get_child().get_children():
            self.render_overflow()

    def render(self):
        for child in self.leading.get_children():
            child.destroy()
        if len(self.notifications) <= VISIBLE_LIMIT:
            self.collapse_stack()
        for notification in self.notifications[:VISIBLE_LIMIT - 1]:
            self.leading.pack_start(self.card(notification), False, False, 0)
        self.render_pile()
        if not self.notifications:
            self.window.hide()
            return
        self.window.show_all()


def activate(app):
    if not app.get_windows():
        if not GtkLayerShell.is_supported():
            app.quit()
            return
        try:
            NotificationStack(app)
        except GLib.Error as error:
            print(f"Notification stack: {error.message}", file=sys.stderr)
            app.quit()


if __name__ == "__main__" and not on_nested_output():
    app = Gtk.Application(application_id="org.niri.NotificationStack")
    app.connect("activate", activate)
    for signum in (signal.SIGINT, signal.SIGTERM):
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signum, app.quit)
    raise SystemExit(app.run())
