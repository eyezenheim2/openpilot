"""comma four: type a destination on a USB keyboard (any standard one), like the comma 3X's "Type an address".

A ROUTE button shows on the driving screen while a keyboard is plugged in and the car is standing still. It opens this:
  1. type an address or a place ("123 Main St Fresno"); Enter searches, Esc closes, Backspace deletes
  2. OpenStreetMap's matches near the car (navigation/geocode.py), in a short list: Up/Down and Enter, or tap one
  3. picking one starts the route (navigation/places.py go_to); the navigation panel and the spoken directions take over
The comma four's own keyboard screen only reads taps, so this one reads the keys itself (raylib's key and character
queues: the keyboard is a generic USB HID one, nothing to pair or set up). Closed by itself if the car moves.
"""
import threading
import time
from pathlib import Path

import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import geocode, places
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, TextAlignmentVertical
from openpilot.system.ui.widgets.label import gui_label

INPUT_DEVICES = Path('/proc/bus/input/devices')
KEYBOARD_CHECK_S = 2.0
MAX_TEXT = 80
MOVING_MS = 1.0  # m/s: faster than this, no ROUTE button and the entry closes

BLUE = rl.Color(38, 98, 255, 255)
PANEL = rl.Color(7, 13, 18, 245)
FIELD = rl.Color(30, 36, 48, 255)
ROW = rl.Color(24, 30, 40, 255)
ROW_ON = rl.Color(38, 98, 255, 255)
MUTED = rl.Color(162, 175, 185, 255)
ACCENT = rl.Color(155, 230, 185, 255)


def keyboard_connected(text: str | None = None) -> bool:
  """A keyboard among the input devices: a 'kbd' handler and the key-repeat bit (EV=...12..13), which mice, the touch
  screen and the power button don't have."""
  if text is None:
    try:
      text = INPUT_DEVICES.read_text()
    except OSError:
      return False
  for block in text.split('\n\n'):
    handlers = next((ln for ln in block.splitlines() if ln.startswith('H: Handlers=')), '')
    ev = next((ln for ln in block.splitlines() if ln.startswith('B: EV=')), '')
    if 'kbd' not in handlers.split() or not ev:
      continue
    try:
      bits = int(ev.split('=', 1)[1].strip(), 16)
    except ValueError:
      continue
    if bits & (1 << 1) and bits & (1 << 20):  # EV_KEY and EV_REP: a real keyboard
      return True
  return False


def standing_still() -> bool:
  try:
    return not ui_state.started or abs(ui_state.sm['carState'].vEgo) < MOVING_MS
  except Exception:
    return True


class RouteEntry:
  """The ROUTE button and the type-and-pick screen. Call update() every frame, draw_button() / render() to draw,
  and tap() with taps (True when it used the tap)."""

  def __init__(self):
    self.open = False
    self.text = ""
    self.status = ""
    self.results: list[dict] = []
    self.selected = 0
    self._keyboard = False
    self._keyboard_at = -1e9
    self._lock = threading.Lock()
    self._busy = False
    self._done: tuple[str, list[dict] | None] | None = None
    self.button_rect: rl.Rectangle | None = None
    self._row_rects: list = []
    self._close_rect = None

  # ---------- state ----------
  def button_shown(self) -> bool:
    now = time.monotonic()
    if now - self._keyboard_at > KEYBOARD_CHECK_S:
      self._keyboard_at, self._keyboard = now, keyboard_connected()
    return self._keyboard and standing_still() and not self.open

  def _start(self) -> None:
    self.open, self.text, self.status, self.results, self.selected = True, "", "Type a destination, then Enter", [], 0
    while rl.get_char_pressed():  # drop keys typed before it opened
      pass

  def close(self) -> None:
    self.open, self.results = False, []

  def _search(self) -> None:
    query = " ".join(self.text.split())
    if not query:
      return
    with self._lock:
      if self._busy:
        return
      self._busy = True
    self.status, self.results = "Searching…", []
    near = None
    try:
      from openpilot.selfdrive.ui.onroad.nav_panel import car_position
      at = car_position()
      near = places.coordinates(at) if at is not None else None
    except Exception:
      near = None

    def run():
      try:
        found: list[dict] | None = geocode.search(query, near)
      except Exception:
        cloudlog.exception("route entry: address search failed")
        found = None
      with self._lock:
        self._done, self._busy = (query, found), False
    threading.Thread(target=run, name="mici_route_search", daemon=True).start()

  def _pick(self, i: int) -> None:
    if not (0 <= i < len(self.results)):
      return
    match = self.results[i]
    if places.go_to(ui_state.params, match):
      ui_state.nav_destination_set = True
      cloudlog.info(f"route entry: going to {match['name']!r}")
      self.close()

  def update(self) -> None:
    with self._lock:
      done, self._done = self._done, None
    if done is not None and self.open:
      query, found = done
      if found is None:
        self.status = "Search failed: check internet"
      elif not found:
        self.status = f"Nothing found for {query[:30]}"
      else:
        self.results, self.selected, self.status = found, 0, "Up/Down and Enter, or tap one"
    if not self.open:
      return
    if not standing_still():
      self.close()
      return
    self._keys()

  def _keys(self) -> None:
    c = rl.get_char_pressed()
    while c:
      if 32 <= c < 0x110000 and len(self.text) < MAX_TEXT:
        self.text += chr(c)
        self.results = []
      c = rl.get_char_pressed()
    key = rl.get_key_pressed()
    while key:
      if key == rl.KEY_ESCAPE:
        self.close()
        return
      if key == rl.KEY_BACKSPACE and self.text:
        self.text, self.results = self.text[:-1], []
      elif key in (rl.KEY_ENTER, rl.KEY_KP_ENTER):
        if self.results:
          self._pick(self.selected)
          return
        self._search()
      elif key == rl.KEY_DOWN and self.results:
        self.selected = min(len(self.results) - 1, self.selected + 1)
      elif key == rl.KEY_UP and self.results:
        self.selected = max(0, self.selected - 1)
      key = rl.get_key_pressed()
    if getattr(rl, "is_key_pressed_repeat", lambda k: False)(rl.KEY_BACKSPACE) and self.text:
      self.text, self.results = self.text[:-1], []

  # ---------- taps ----------
  def tap(self, x: float, y: float) -> bool:
    if self.open:
      for i, r in enumerate(self._row_rects):
        if r.x <= x <= r.x + r.width and r.y <= y <= r.y + r.height:
          self._pick(i)
          return True
      if self._close_rect and self._inside(self._close_rect, x, y):
        self.close()
      return True  # the screen under it doesn't get taps while it's open
    r = self.button_rect
    if r is not None and self.button_shown() and self._inside(r, x, y, 10):
      self._start()
      return True
    return False

  @staticmethod
  def _inside(r: rl.Rectangle, x: float, y: float, pad: float = 0) -> bool:
    return r.x - pad <= x <= r.x + r.width + pad and r.y - pad <= y <= r.y + r.height + pad

  # ---------- drawing ----------
  def draw_button(self, content: rl.Rectangle) -> None:
    """ROUTE, bottom middle of the camera view, while a keyboard's plugged in and the car stands still."""
    self.button_rect = None
    if not self.button_shown():
      return
    w, h = 96, 36
    r = rl.Rectangle(content.x + (content.width - w) / 2, content.y + content.height - h - 10, w, h)
    rl.draw_rectangle_rounded(r, 0.5, 10, BLUE)
    gui_label(r, "ROUTE", 22, rl.WHITE, FontWeight.BOLD, alignment=TextAlignment.CENTER, alignment_vertical=TextAlignmentVertical.MIDDLE)
    self.button_rect = r

  def render(self, screen: rl.Rectangle) -> None:
    """The entry over the whole driving screen."""
    self._row_rects = []
    if not self.open:
      return
    rl.draw_rectangle_rec(screen, PANEL)
    x, y, w = screen.x + 14, screen.y + 10, screen.width - 28
    gui_label(rl.Rectangle(x, y, w - 40, 28), "Where to?", 26, rl.WHITE, FontWeight.BOLD, alignment_vertical=TextAlignmentVertical.TOP)
    self._close_rect = rl.Rectangle(screen.x + screen.width - 44, y, 32, 28)
    gui_label(self._close_rect, "✕", 24, MUTED, FontWeight.BOLD, alignment=TextAlignment.CENTER, alignment_vertical=TextAlignmentVertical.TOP)
    field = rl.Rectangle(x, y + 34, w, 38)
    rl.draw_rectangle_rounded(field, 0.3, 8, FIELD)
    cursor = "|" if int(rl.get_time() * 2) % 2 == 0 else " "
    shown = self.text[-38:] if len(self.text) > 38 else self.text
    gui_label(rl.Rectangle(field.x + 10, field.y, field.width - 20, field.height), shown + cursor, 24,
              rl.WHITE, FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.MIDDLE)
    y = field.y + field.height + 6
    if not self.results:
      gui_label(rl.Rectangle(x, y, w, 24), self.status, 20, MUTED, FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.TOP)
      gui_label(rl.Rectangle(x, screen.y + screen.height - 30, w, 24), "Enter: search  ·  Esc: close", 18, MUTED,
                FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.TOP)
      return
    row_h = max(26, min(34, (screen.y + screen.height - y - 6) / max(1, len(self.results)) - 4))
    for i, r in enumerate(self.results):
      rr = rl.Rectangle(x, y, w, row_h)
      rl.draw_rectangle_rounded(rr, 0.3, 8, ROW_ON if i == self.selected else ROW)
      gui_label(rl.Rectangle(rr.x + 10, rr.y, rr.width - 20, rr.height), r['name'], 20, rl.WHITE,
                FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.MIDDLE)
      self._row_rects.append(rr)
      y += row_h + 4
