#!/usr/bin/python3
"""T3UsageTray para Linux: icono en la bandeja con el uso de las cuentas de T3 Code.

Lee los datos del servidor local de T3 Code (server.getConfig -> providers[].usageLimits)
con un token de solo lectura (scope orchestration:read). Solo funciona con T3 Code abierto.

No hay que compilar nada: usa el Python del sistema con GTK 3 (ver README).
Con --print escribe el uso en la terminal y termina.
"""

import base64
import http.client
import json
import math
import os
import socket
import struct
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

APP_ID = "io.github.igarbayo.T3UsageTray"
POLL_SECONDS = 60
THRESHOLDS = (80, 95)
T3_HOME = Path(os.environ.get("T3CODE_HOME") or Path.home() / ".t3")
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
TOKEN_FILE = CONFIG_HOME / "t3-usage-tray" / "token.txt"
AUTOSTART_FILE = CONFIG_HOME / "autostart" / "t3-usage-tray.desktop"


# --- Datos -----------------------------------------------------------------

class UsageWindow:
    def __init__(self, raw):
        self.id = raw.get("id")
        self.kind = raw.get("kind")
        self.label = raw.get("label")
        self.used_percent = float(raw.get("usedPercent") or 0)
        try:
            self.resets_at = datetime.fromisoformat(raw["resetsAt"].replace("Z", "+00:00")).astimezone()
        except (KeyError, AttributeError, ValueError):
            self.resets_at = None


class Account:
    def __init__(self, raw):
        limits = raw["usageLimits"]
        self.id = raw.get("instanceId")
        self.name = raw.get("displayName") or self.id
        self.needs_access = limits.get("needsUsageAccess") is True
        self.windows = [UsageWindow(w) for w in limits.get("windows") or []]


class Snapshot:
    def __init__(self, accounts=(), error=None, t3_closed=False):
        self.accounts = list(accounts)
        self.error = error
        self.t3_closed = t3_closed
        self.taken_at = datetime.now()

    @property
    def max_percent(self):
        """Porcentaje más alto de todas las cuentas, o None si no hay datos."""
        if not self.accounts:
            return None
        return max((w.used_percent for a in self.accounts for w in a.windows), default=0)

    @property
    def message(self):
        """Texto que sustituye a las cuentas cuando no hay nada que mostrar."""
        if self.t3_closed:
            return "T3 Code está cerrado. Ábrelo para ver el uso."
        if self.error:
            return "Error: " + self.error
        if not self.accounts:
            return "Ninguna cuenta tiene activada la lectura de uso."
        return None


# --- Cliente de T3 Code ----------------------------------------------------

class Unauthorized(Exception):
    pass


def fetch():
    origin = read_origin()
    if origin is None:
        return Snapshot(t3_closed=True)
    try:
        try:
            config = get_config(origin, load_token())
        except Unauthorized:
            config = get_config(origin, load_token(force_new=True))
        return Snapshot(parse_accounts(config))
    except ConnectionRefusedError:
        return Snapshot(t3_closed=True)
    except Unauthorized:
        return Snapshot(error="T3 Code ha rechazado el token de lectura")
    except Exception as ex:
        return Snapshot(error=str(ex) or type(ex).__name__)


def read_origin():
    try:
        runtime = json.loads((T3_HOME / "userdata" / "server-runtime.json").read_text())
        if "pid" in runtime:
            os.kill(int(runtime["pid"]), 0)
        return runtime.get("origin")
    except PermissionError:  # el proceso existe, pero es de otro usuario
        return runtime.get("origin")
    except (OSError, ValueError):  # no hay fichero, o el proceso ya no existe: T3 Code cerrado
        return None


def load_token(force_new=False):
    if not force_new:
        try:
            token = TOKEN_FILE.read_text().strip()
            if token:
                return token
        except FileNotFoundError:
            pass
    cli = T3_HOME / "bin" / "t3"
    if not cli.exists():
        raise Exception(f"No encuentro t3 en {cli}")
    result = subprocess.run(
        [str(cli), "auth", "session", "issue", "--scope", "orchestration:read",
         "--ttl", "365d", "--label", "Bandeja de uso", "--token-only"],
        cwd=Path.home(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    token = result.stdout.strip()
    if result.returncode != 0 or len(token.split()) != 1:
        raise Exception("No he podido crear el token de lectura de T3 Code")
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.unlink(missing_ok=True)
    with open(os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(token)
    return token


def get_config(origin, token):
    url = urlsplit(origin)
    secure = url.scheme == "https"

    # 1) ticket de un solo uso para abrir el WebSocket
    http_class = http.client.HTTPSConnection if secure else http.client.HTTPConnection
    conn = http_class(url.hostname, url.port, timeout=10)
    try:
        conn.request("POST", "/api/auth/websocket-ticket/rpc", headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        body = response.read()
    finally:
        conn.close()
    if response.status in (401, 403):
        raise Unauthorized()
    if response.status != 200:
        raise Exception(f"T3 Code respondió {response.status}")
    ticket = json.loads(body)["ticket"]

    # 2) WebSocket RPC: server.getConfig
    with WebSocket(url, f"/ws?wsTicket={quote(ticket, safe='')}&orchestrationProtocol=2") as ws:
        ws.send(json.dumps({"_tag": "Request", "id": "1", "tag": "server.getConfig", "payload": {}, "headers": []}))
        while True:
            message = json.loads(ws.receive())
            if isinstance(message, dict) and message.get("_tag") == "Exit" and message.get("requestId") == "1":
                break
    if message["exit"]["_tag"] != "Success":
        raise Exception("T3 Code devolvió un error")
    return message["exit"]["value"]


def parse_accounts(config):
    accounts = [Account(p) for p in config["providers"]
                if p.get("enabled") is not False and p.get("usageLimits")]
    return [a for a in accounts if a.windows or a.needs_access]


class WebSocket:
    """Cliente WebSocket mínimo (RFC 6455) para no depender de paquetes externos."""

    TEXT, CLOSE, PING, PONG = 0x1, 0x8, 0x9, 0xA

    def __init__(self, url, path):
        self.sock = socket.create_connection((url.hostname, url.port or (443 if url.scheme == "https" else 80)), 20)
        try:
            if url.scheme == "https":
                import ssl
                self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=url.hostname)
            self.reader = self.sock.makefile("rb")
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {url.netloc}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                               "Sec-WebSocket-Version: 13\r\n\r\n").encode())
            status = self.reader.readline().split()
            while self.reader.readline().strip():
                pass
            if len(status) < 2 or status[1] != b"101":
                raise Exception("T3 Code rechazó la conexión")
        except BaseException:
            self.sock.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            self._send_frame(self.CLOSE, struct.pack("!H", 1000))
        except OSError:
            pass
        self.reader.close()
        self.sock.close()

    def send(self, text):
        self._send_frame(self.TEXT, text.encode())

    def receive(self):
        message = b""
        while True:
            head, size = self._read(2)
            size &= 0x7F
            if size == 126:
                size, = struct.unpack("!H", self._read(2))
            elif size == 127:
                size, = struct.unpack("!Q", self._read(8))
            payload = self._read(size)
            opcode = head & 0x0F
            if opcode == self.CLOSE:
                raise Exception("T3 Code cerró la conexión")
            if opcode == self.PING:
                self._send_frame(self.PONG, payload)
            elif opcode != self.PONG:
                message += payload
                if head & 0x80:
                    return message.decode()

    def _read(self, size):
        data = self.reader.read(size)
        if len(data) < size:
            raise Exception("T3 Code cerró la conexión")
        return data

    def _send_frame(self, opcode, payload):  # el cliente siempre enmascara; los mensajes son cortos
        if len(payload) < 126:
            header = struct.pack("!BB", 0x80 | opcode, 0x80 | len(payload))
        else:
            header = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, len(payload))
        mask = os.urandom(4)
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))


# --- Textos ----------------------------------------------------------------

DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def percent(value):
    return f"{math.floor(value + 0.5)} %"


def window_label(w):
    if w.kind == "session":
        return "Sesión (5 h)"
    if w.kind == "weekly":
        return (w.label or "Weekly").replace("· Weekly", "· semana").replace("Weekly", "Semana")
    if w.kind == "monthly":
        return (w.label or "Monthly").replace("· Monthly", "· mes").replace("Monthly", "Mes")
    return w.label or w.id or ""


def short_label(w):
    return {"session": "ses.", "weekly": "sem.", "monthly": "mes"}.get(w.kind) or w.label or w.id or ""


def resets_text(at):
    if at is None:
        return ""
    seconds = (at - datetime.now().astimezone()).total_seconds()
    if seconds <= 0:
        return "se reinicia ya"
    if seconds < 3600:
        return f"se reinicia en {math.ceil(seconds / 60)} min"
    if seconds < 86400:
        return f"se reinicia en {int(seconds // 3600)} h {int(seconds % 3600 // 60):02} min"
    return f"se reinicia el {DAYS[at.weekday()]} {at.day}, {at:%H:%M}"


def summary(snap):
    """Una línea por cuenta: «Claude: 0 % ses. · 17 % sem.»"""
    return "\n".join(
        a.name + ": " + ("sin permiso" if a.needs_access else
                         " · ".join(f"{percent(w.used_percent)} {short_label(w)}" for w in a.windows))
        for a in snap.accounts)


def level(value):
    return "crit" if value >= 90 else "warn" if value >= 70 else "ok"


# El menú lo dibuja el escritorio y solo admite texto: el color va en un emoji.
DOTS = {"ok": "🟢", "warn": "🟡", "crit": "🔴"}


if __name__ == "__main__" and "--print" in sys.argv[1:]:
    snapshot = fetch()
    print(snapshot.message or summary(snapshot))
    sys.exit(1 if snapshot.error else 0)


# --- Interfaz --------------------------------------------------------------

# Wayland no deja que una ventana elija su posición; con X11 (XWayland) el panel sale junto al icono.
os.environ.setdefault("GDK_BACKEND", "x11,*")

try:
    import cairo
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk
except (ImportError, ValueError) as ex:
    sys.exit(f"Faltan dependencias de GTK 3 para Python ({ex}). Mira el apartado Linux del README.")

COLORS = {"ok": (48, 164, 108), "warn": (245, 166, 35), "crit": (229, 72, 77), "off": (120, 120, 120)}

CSS = """
window { background: transparent; }
.panel { background: #202020; border: 1px solid #464646; border-radius: 10px; padding: 14px 16px 10px; }
.panel label { color: #f0f0f0; font-size: 12px; }
.panel label.title { font-size: 15px; font-weight: 600; }
.panel label.account { font-size: 13px; font-weight: 600; }
.panel label.muted { color: #a0a0a0; }
.panel label.small { font-size: 11px; }
.panel progressbar trough, .panel progressbar progress {
  min-height: 6px; min-width: 0; border: none; border-radius: 3px; box-shadow: none; background: #3e3e3e; }
""" + "\n".join(".panel progressbar.%s progress { background: rgb(%d, %d, %d); }" % (name, *rgb)
                for name, rgb in COLORS.items())


def draw_icon(value, size):
    """Cuadrado de color con el porcentaje, en el formato de IconPixmap (ARGB, big endian)."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    cr.set_source_rgb(*(c / 255 for c in COLORS["off" if value is None else level(value)]))
    r = size * 0.22
    for x, y, start in ((size - r, r, -90), (size - r, size - r, 0), (r, size - r, 90), (r, r, 180)):
        cr.arc(x, y, r, math.radians(start), math.radians(start + 90))
    cr.fill()
    text = "–" if value is None else "!" if value >= 100 else str(min(99, math.floor(value + 0.5)))
    cr.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(size * (0.62 if len(text) >= 2 else 0.74))
    ext = cr.text_extents(text)
    cr.move_to((size - ext.width) / 2 - ext.x_bearing, (size - ext.height) / 2 - ext.y_bearing)
    cr.set_source_rgb(1, 1, 1)
    cr.show_text(text)
    surface.flush()
    pixels = memoryview(surface.get_data()).cast("I")
    return size, size, struct.pack(f">{len(pixels)}I", *pixels)


class Panel(Gtk.Window):
    """Panel con una barra por cada límite. Se cierra al perder el foco o con Escape."""

    WIDTH, MARGIN = 340, 8

    def __init__(self, snap, anchor, startup_id):
        # DIALOG: GNOME no da el foco a las ventanas UTILITY, y sin foco no se cerraría al pulsar fuera.
        super().__init__(title="Uso de T3 Code", decorated=False, resizable=False, skip_taskbar_hint=True,
                         skip_pager_hint=True, type_hint=Gdk.WindowTypeHint.DIALOG)
        self.anchor = anchor
        self.set_keep_above(True)
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)
        if startup_id:
            self.set_startup_id(startup_id)
        self.connect("focus-out-event", lambda *_: self.destroy())
        self.connect("key-press-event", lambda _, e: e.keyval == Gdk.KEY_Escape and self.destroy())
        self.connect("size-allocate", lambda *_: self.place())
        self.set_snapshot(snap)
        self.present()

    def set_snapshot(self, snap):
        if self.get_child():
            self.get_child().destroy()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.get_style_context().add_class("panel")
        box.set_size_request(self.WIDTH, -1)

        def label(text, *classes, parent=box, top=0, **props):
            widget = Gtk.Label(label=text, xalign=0, margin_top=top, **props)
            for c in classes:
                widget.get_style_context().add_class(c)
            parent.pack_start(widget, props.get("hexpand", False), True, 0)

        label("Uso de las cuentas de T3 Code", "title")
        message = snap.message if snap else "Cargando…"
        if message:
            label(message, "muted", top=8, wrap=True, max_width_chars=1)
        for account in snap.accounts if snap else ():
            label(account.name, "account", top=14, ellipsize=3, max_width_chars=1)
            if account.needs_access:
                label("Activa la lectura de uso en los ajustes de T3 Code.", "muted", "small", top=4)
            for w in account.windows:
                row = Gtk.Box(margin_top=8)
                label(window_label(w), parent=row, hexpand=True, ellipsize=3, max_width_chars=1)
                label(percent(w.used_percent), parent=row)
                bar = Gtk.ProgressBar(fraction=min(max(w.used_percent / 100, 0), 1), margin_top=4, margin_bottom=3)
                bar.get_style_context().add_class(level(w.used_percent))
                box.pack_start(row, False, False, 0)
                box.pack_start(bar, False, False, 0)
                label(resets_text(w.resets_at), "muted", "small")
        if snap:
            label(f"Actualizado a las {snap.taken_at:%H:%M}", "muted", "small", top=14)
        self.add(box)
        box.show_all()

    def place(self):
        """Junto al punto del clic, en el borde de la pantalla donde esté la barra del escritorio."""
        display = self.get_display()
        if self.anchor:
            monitor = display.get_monitor_at_point(*self.anchor)
        else:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        screen, area = monitor.get_geometry(), monitor.get_workarea()
        width, height = self.get_size()
        if self.anchor:
            x, at_top = self.anchor[0] - width // 2, self.anchor[1] < screen.y + screen.height / 2
        else:  # sin coordenadas: a la derecha, arriba salvo que la barra esté abajo
            x = area.x + area.width
            at_top = screen.y + screen.height - (area.y + area.height) <= area.y - screen.y
        x = max(area.x + self.MARGIN, min(x, area.x + area.width - width - self.MARGIN))
        y = area.y + self.MARGIN if at_top else area.y + area.height - height - self.MARGIN
        self.move(x, y)


SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
    <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
  </interface>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
      <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in"/><arg type="s" direction="in"/>
      <arg type="v" direction="in"/><arg type="u" direction="in"/>
    </method>
    <method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
    <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
    <method name="AboutToShowGroup">
      <arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
    <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
  </interface>
</node>
"""


class TrayItem:
    """Icono de bandeja StatusNotifierItem y su menú (com.canonical.dbusmenu), directamente por D-Bus."""

    ITEM_PATH, MENU_PATH = "/StatusNotifierItem", "/MenuBar"
    ITEM_IFACE, MENU_IFACE = "org.kde.StatusNotifierItem", "com.canonical.dbusmenu"
    WATCHER = "org.kde.StatusNotifierWatcher"

    def __init__(self, bus, on_activate, on_menu_open):
        self.bus = bus
        self.on_activate = on_activate
        self.on_menu_open = on_menu_open
        self.startup_id = None
        self.registered = False
        self.menu, self.actions, self.revision, self.next_id = {}, {}, 1, 1
        empty = GLib.Variant("a(iiay)", [])
        self.item_props = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", "t3-usage-tray"),
            "Title": GLib.Variant("s", "Uso de T3 Code"),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", ""),
            "IconPixmap": empty,
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "Uso de T3 Code", "")),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", self.MENU_PATH),
        }
        self.menu_props = {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", []),
        }
        node = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        # GLib 2.84 renombró register_object; las versiones anteriores solo tienen el nombre viejo.
        register = getattr(bus, "register_object_with_closures2", bus.register_object)
        for path, iface, props in ((self.ITEM_PATH, self.ITEM_IFACE, self.item_props),
                                   (self.MENU_PATH, self.MENU_IFACE, self.menu_props)):
            register(path, node.lookup_interface(iface), self._on_call,
                     lambda *args, props=props: props[args[4]], None)
        # Se registra ahora y cada vez que la bandeja (re)aparezca.
        Gio.bus_watch_name_on_connection(bus, self.WATCHER, Gio.BusNameWatcherFlags.NONE,
                                         self._register, self._unregistered)

    def _register(self, *_):
        self.registered = True
        self.bus.call(self.WATCHER, "/StatusNotifierWatcher", self.WATCHER, "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, -1, None, None)

    def _unregistered(self, *_):
        self.registered = False

    def set_icon(self, value, tooltip):
        self.item_props["IconPixmap"] = GLib.Variant("a(iiay)", [draw_icon(value, s) for s in (22, 32, 48, 64)])
        self.item_props["ToolTip"] = GLib.Variant("(sa(iiay)ss)", ("", [], "Uso de T3 Code", tooltip))
        self._emit(self.ITEM_PATH, self.ITEM_IFACE, "NewIcon")
        self._emit(self.ITEM_PATH, self.ITEM_IFACE, "NewToolTip")

    def set_menu(self, entries):
        """entries: lista de (texto, acción, marcado); texto None es un separador, marcado None no lleva casilla."""
        items = []
        for text, action, checked in entries:
            if text is None:
                props = {"type": GLib.Variant("s", "separator")}
            else:
                props = {"type": GLib.Variant("s", "standard"),
                         "label": GLib.Variant("s", text.replace("_", "__")),
                         "toggle-type": GLib.Variant("s", "" if checked is None else "checkmark"),
                         "toggle-state": GLib.Variant("i", int(bool(checked)))}
            items.append((props, action))
        old = self.menu
        same_shape = [p["type"].unpack() for p in old.values()] == [p["type"].unpack() for p, _ in items]
        if same_shape:
            ids = list(old)
        else:  # identificadores nuevos: la extensión de GNOME pierde elementos si se reciclan en otro orden
            ids = range(self.next_id, self.next_id + len(items))
            self.next_id = ids.stop
        self.menu = {i: props for i, (props, _) in zip(ids, items)}
        self.actions = {i: action for i, (_, action) in zip(ids, items)}
        if not same_shape:
            self.revision += 1
            self._emit(self.MENU_PATH, self.MENU_IFACE, "LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))
            return
        changed = [(i, p) for i, p in self.menu.items() if not self._same(p, old[i])]
        if changed:
            self._emit(self.MENU_PATH, self.MENU_IFACE, "ItemsPropertiesUpdated",
                       GLib.Variant("(a(ia{sv})a(ias))", (changed, [])))

    @staticmethod
    def _same(a, b):
        return a.keys() == b.keys() and all(a[k].equal(b[k]) for k in a)

    def _emit(self, path, iface, signal, args=None):
        self.bus.emit_signal(None, path, iface, signal, args)

    def _on_call(self, _conn, _sender, _path, _iface, method, params, invocation):
        args = params.unpack()
        reply = None
        if method == "ProvideXdgActivationToken":
            self.startup_id = args[0]
        elif method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self.on_activate, args)
        elif method == "GetLayout":
            children = [] if args[0] else [
                GLib.Variant("(ia{sv}av)", (i, p, [])) for i, p in self.menu.items()]
            root = {} if args[0] else {"children-display": GLib.Variant("s", "submenu")}
            reply = GLib.Variant("(u(ia{sv}av))",
                                 (self.revision, (args[0], self.menu.get(args[0], root), children)))
        elif method == "GetGroupProperties":
            ids = args[0] or list(self.menu)
            reply = GLib.Variant("(a(ia{sv}))", ([(i, self.menu[i]) for i in ids if i in self.menu],))
        elif method == "GetProperty":
            value = self.menu.get(args[0], {}).get(args[1])
            if value is None:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "No existe")
                return
            reply = GLib.Variant("(v)", (value,))
        elif method == "Event":
            self._on_menu_event(args[0], args[1])
        elif method == "EventGroup":
            for event in args[0]:
                self._on_menu_event(event[0], event[1])
            reply = GLib.Variant("(ai)", ([],))
        elif method == "AboutToShow":
            self.on_menu_open()
            reply = GLib.Variant("(b)", (False,))  # los cambios ya se han avisado con señales
        elif method == "AboutToShowGroup":
            self.on_menu_open()
            reply = GLib.Variant("(aiai)", ([], []))
        invocation.return_value(reply)

    def _on_menu_event(self, item_id, event):
        if event == "clicked" and self.actions.get(item_id):
            GLib.idle_add(self.actions[item_id])


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)  # el identificador garantiza una sola instancia
        self.tray = self.panel = self.last = None
        self.panel_closed_at = 0
        self.fetching = False
        self.notified = {}  # (cuenta, ventana) -> mayor umbral ya avisado
        # GNOME abre el menú con el clic izquierdo, así que allí el menú enseña también el uso.
        self.usage_in_menu = "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")

    def do_activate(self):
        if self.tray:  # ya estaba abierta y la han vuelto a lanzar: enseña el panel
            self.show_panel()
            return
        self.hold()
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.tray = TrayItem(self.get_dbus_connection(), self.toggle_panel, self.on_menu_open)
        self.tray.set_icon(None, "Cargando…")
        self.update_menu()
        self.refresh()
        GLib.timeout_add_seconds(POLL_SECONDS, self.refresh)
        GLib.timeout_add_seconds(10, self.check_tray)

    def check_tray(self):
        if not self.tray.registered:
            self.notify("Tu escritorio no tiene bandeja del sistema",
                        "En GNOME, instala la extensión «AppIndicator and KStatusNotifierItem Support». "
                        "Mientras tanto, vuelve a lanzar la app para ver el panel.")
        return GLib.SOURCE_REMOVE

    # Actualización

    def refresh(self):
        if not self.fetching:
            self.fetching = True
            threading.Thread(target=lambda: GLib.idle_add(self.apply, fetch()), daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def apply(self, snap):
        self.fetching = False
        self.last = snap
        self.tray.set_icon(snap.max_percent, snap.message or summary(snap))
        self.update_menu()
        if self.panel:
            self.panel.set_snapshot(snap)
        self.check_thresholds(snap)

    def check_thresholds(self, snap):
        for a in snap.accounts:
            for w in a.windows:
                reached = max((t for t in THRESHOLDS if w.used_percent >= t), default=0)
                if reached > self.notified.get((a.id, w.id), 0):
                    self.notify(f"{a.name}: {percent(w.used_percent)} usado",
                                ", ".join(filter(None, (window_label(w), resets_text(w.resets_at)))) + ".",
                                critical=reached >= 95)
                self.notified[a.id, w.id] = reached  # al reiniciarse la ventana vuelve a 0

    def notify(self, title, body, critical=False):
        self.get_dbus_connection().call(
            "org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications",
            "Notify", GLib.Variant("(susssasa{sv}i)", (
                "Uso de T3 Code", 0, "dialog-warning" if critical else "dialog-information", title, body, [], {}, 8000)),
            None, Gio.DBusCallFlags.NONE, -1, None, None)

    # Menú

    def update_menu(self):
        entries = []
        if self.usage_in_menu:
            if self.last is None or self.last.message:
                entries.append((self.last.message if self.last else "Cargando…", self.show_panel, None))
            else:
                for a in self.last.accounts:
                    entries.append((a.name, self.show_panel, None))
                    if a.needs_access:
                        entries.append(("    Sin permiso para leer el uso", self.show_panel, None))
                    for w in a.windows:
                        filled = min(max(math.ceil(w.used_percent / 10), 0), 10)
                        text = (f"    {DOTS[level(w.used_percent)]}  {'▰' * filled}{'▱' * (10 - filled)}"
                                f"  {percent(w.used_percent)}  {window_label(w)}")
                        entries.append((" · ".join(filter(None, (text, resets_text(w.resets_at)))),
                                        self.show_panel, None))
            entries.append((None, None, None))
        entries += [
            ("Ver panel", self.show_panel, None),
            ("Actualizar ahora", self.refresh, None),
            ("Iniciar con la sesión", self.toggle_autostart, AUTOSTART_FILE.exists()),
            (None, None, None),
            ("Salir", self.quit, None),
        ]
        self.tray.set_menu(entries)

    def on_menu_open(self):
        self.update_menu()  # recalcula «se reinicia en…»
        self.refresh()

    def toggle_autostart(self):
        if AUTOSTART_FILE.exists():
            AUTOSTART_FILE.unlink()
        else:
            command = " ".join(desktop_quote(arg) for arg in (sys.executable, os.path.abspath(__file__)))
            AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
            AUTOSTART_FILE.write_text("[Desktop Entry]\nType=Application\nName=Uso de T3 Code\n"
                                      f"Exec={command}\nX-GNOME-Autostart-enabled=true\n")
        self.update_menu()

    # Panel

    def toggle_panel(self, position):
        # El clic en el icono quita el foco al panel y lo cierra justo antes: no lo reabras.
        if GLib.get_monotonic_time() - self.panel_closed_at < 300_000:
            return
        if self.panel:
            self.panel.destroy()
        else:
            self.show_panel(position if any(position) else None)

    def show_panel(self, position=None):
        if self.panel:
            self.panel.present()
            return
        self.panel = Panel(self.last, position, self.tray.startup_id)
        self.tray.startup_id = None
        self.panel.connect("destroy", self.on_panel_closed)
        self.refresh()

    def on_panel_closed(self, _):
        self.panel = None
        self.panel_closed_at = GLib.get_monotonic_time()


def desktop_quote(arg):
    """Entrecomilla un argumento para la clave Exec de un fichero .desktop."""
    for char in '\\"`$':
        arg = arg.replace(char, "\\" + char)
    return '"' + arg.replace("\\", "\\\\").replace("%", "%%") + '"'


if __name__ == "__main__":
    GLib.set_prgname("t3-usage-tray")
    sys.exit(App().run(sys.argv[:1]))
