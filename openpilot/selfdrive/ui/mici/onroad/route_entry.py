"""comma four: the ROUTE button, to type a destination, like the comma 3X's "Type an address".

A ROUTE button shows on the driving screen while Navigation is on and the car is standing still. It opens the same
GO TO list as the comma 3X (navigation/places.py, shared with it): End route, Type an address, the saved places,
+ Save this spot, + Save this destination. Tap one, or Up/Down and Enter on a keyboard.
"Type an address":
  - No keyboard plugged in: the comma four's own on-screen keyboard; the matches then show here to tap.
  - A USB keyboard plugged in (any standard one; a small keyboard icon shows by ROUTE): no on-screen keyboard, this:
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

SAVE_SPOT, SAVE_DESTINATION, END_ROUTE = "+ Save this spot", "+ Save this destination", "End route"  # as the comma 3X
TYPE_ADDRESS = "Type an address"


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
    self._field_rect = None
    self.mode = "menu"  # "menu" (the GO TO list) or "type" (typing and the matches)
    self.title = ""
    self.options: list[str] = []
    self._saved: list[str] = []
    self.top = 0  # first list row shown
    self._up_rect = self._down_rect = None

  # ---------- state ----------
  def button_shown(self) -> bool:
    now = time.monotonic()
    if now - self._keyboard_at > KEYBOARD_CHECK_S:
      self._keyboard_at, self._keyboard = now, keyboard_connected()
    return standing_still() and not self.open

  def keyboard(self) -> bool:
    self.button_shown()
    return self._keyboard

  def _start(self) -> None:
    """ROUTE: the GO TO list, like the comma 3X's destination button."""
    self.keyboard()
    self.open, self.mode, self.status = True, "menu", ""
    self._menu()
    while rl.get_char_pressed():
      pass

  def _menu(self) -> None:
    params = ui_state.params
    self._saved = [p["name"] for p in places.load(params)]
    going = places.current(params)
    self.options = ([END_ROUTE] if going else []) + [TYPE_ADDRESS] + self._saved + [SAVE_SPOT]
    if going == "Destination":  # sent from comma connect
      self.options.append(SAVE_DESTINATION)
    self.title = f"Going to: {going}" if going else "Where to?" if self._saved else "No saved places yet"
    self.selected, self.top = 0, 0

  def _choose(self, choice: str) -> None:
    params = ui_state.params
    if choice == TYPE_ADDRESS:
      self._type()
    elif choice in self._saved:
      if places.go(params, choice):
        ui_state.nav_destination_set = True
        self.close()
    elif choice == END_ROUTE:
      places.stop(params)
      ui_state.nav_destination_set = False
      self.close()
    elif choice in (SAVE_SPOT, SAVE_DESTINATION):
      from openpilot.selfdrive.ui.onroad.nav_panel import car_position
      at = car_position() if choice == SAVE_SPOT else params.get(places.DESTINATION)
      name = places.add(params, "Place" if choice == SAVE_SPOT else "Saved destination", at)
      full = len(places.load(params)) >= places.MAX_PLACES
      self._menu()
      self.status = f"Saved as {name}" if name else "The list is full" if full else "No GPS: not saved"

  def _type(self) -> None:
    """Type an address: on the USB keyboard if one's plugged in, else on the on-screen keyboard."""
    if not self.keyboard():
      self.close()
      self._on_screen_keyboard()
      return
    self.open, self.mode = True, "type"
    self.text, self.status, self.results, self.selected, self.top = "", "Type a destination, then Enter", [], 0, 0
    while rl.get_char_pressed():  # drop keys typed before it opened
      pass

  def _on_screen_keyboard(self) -> None:
    """No keyboard: the comma four's own keyboard screen; Enter there searches and the matches show here."""
    from openpilot.selfdrive.ui.mici.widgets.dialog import BigInputDialog
    from openpilot.system.ui.lib.application import gui_app

    def typed(text: str) -> None:
      self.open, self.mode, self.text, self.results, self.selected, self.top = True, "type", text, [], 0, 0
      self._search()
    gui_app.push_widget(BigInputDialog("where to?", self.text, confirm_callback=typed))

  def close(self) -> None:
    self.open, self.results, self.mode = False, [], "menu"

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
        self.results, self.selected, self.top = found, 0, 0
        self.status = "Up/Down and Enter, or tap one" if self._keyboard else "Tap one"
    if not self.open:
      return
    if not standing_still():
      self.close()
      return
    if self._keyboard:
      self._keys()

  def _rows(self) -> list[str]:
    return self.options if self.mode == "menu" else [r['name'] for r in self.results]

  def _keys(self) -> None:
    if self.mode == "menu":
      while rl.get_char_pressed():
        pass
      key = rl.get_key_pressed()
      while key:
        if key == rl.KEY_ESCAPE:
          self.close()
          return
        if key in (rl.KEY_ENTER, rl.KEY_KP_ENTER) and self.options:
          self._choose(self.options[self.selected])
          return
        if key == rl.KEY_DOWN:
          self.selected = min(len(self.options) - 1, self.selected + 1)
        elif key == rl.KEY_UP:
          self.selected = max(0, self.selected - 1)
        key = rl.get_key_pressed()
      return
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
      rows = self._rows()
      if self._up_rect and self._inside(self._up_rect, x, y, 6):
        self.top = max(0, self.top - max(1, len(self._row_rects) - 1))
        self.selected = self.top
        return True
      if self._down_rect and self._inside(self._down_rect, x, y, 6):
        self.top = min(max(0, len(rows) - 1), self.top + max(1, len(self._row_rects) - 1))
        self.selected = self.top
        return True
      for i, r in self._row_rects:
        if r.x <= x <= r.x + r.width and r.y <= y <= r.y + r.height:
          if self.mode == "menu":
            self._choose(self.options[i])
          else:
            self._pick(i)
          return True
      if self._close_rect and self._inside(self._close_rect, x, y, 8):
        self.close()
      elif self.mode == "type" and not self._keyboard and self._field_rect and self._inside(self._field_rect, x, y):
        self.close()
        self._on_screen_keyboard()  # tap the text to change it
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
    if self._keyboard:  # a keyboard's plugged in: a small keyboard icon right of ROUTE
      k = rl.Rectangle(r.x + r.width + 10, r.y + 8, 30, 20)
      rl.draw_rectangle_rounded(k, 0.25, 6, rl.Color(0, 0, 0, 150))
      rl.draw_rectangle_rounded_lines_ex(k, 0.25, 6, 2, rl.WHITE)
      for row in range(2):
        for col in range(4):
          rl.draw_rectangle(int(k.x + 5 + col * 6), int(k.y + 4 + row * 5), 3, 3, rl.WHITE)
      rl.draw_rectangle(int(k.x + 9), int(k.y + 14), 12, 2, rl.WHITE)

  def render(self, screen: rl.Rectangle) -> None:
    """The GO TO list, or the typing and the matches, over the whole driving screen."""
    self._row_rects, self._up_rect, self._down_rect, self._field_rect = [], None, None, None
    if not self.open:
      return
    rl.draw_rectangle_rec(screen, PANEL)
    x, y, w = screen.x + 14, screen.y + 10, screen.width - 28
    title = self.title if self.mode == "menu" else "Where to?"
    gui_label(rl.Rectangle(x, y, w - 40, 28), title, 26, rl.WHITE, FontWeight.BOLD, alignment_vertical=TextAlignmentVertical.TOP)
    self._close_rect = rl.Rectangle(screen.x + screen.width - 44, y, 32, 28)
    cx, cy = self._close_rect.x + 16, self._close_rect.y + 13  # an X, drawn (the font has no ✕)
    rl.draw_line_ex(rl.Vector2(cx - 8, cy - 8), rl.Vector2(cx + 8, cy + 8), 3, MUTED)
    rl.draw_line_ex(rl.Vector2(cx + 8, cy - 8), rl.Vector2(cx - 8, cy + 8), 3, MUTED)
    y += 34
    bottom = screen.y + screen.height - 6
    if self.mode == "menu":
      if self.status:
        gui_label(rl.Rectangle(x, y, w, 22), self.status, 20, ACCENT, FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.TOP)
        y += 24
      self._list(self.options, x, y, w, bottom)
      return
    field = rl.Rectangle(x, y, w, 38)
    rl.draw_rectangle_rounded(field, 0.3, 8, FIELD)
    self._field_rect = field
    cursor = "|" if self._keyboard and int(rl.get_time() * 2) % 2 == 0 else ""
    shown = self.text[-38:] if len(self.text) > 38 else self.text
    gui_label(rl.Rectangle(field.x + 10, field.y, field.width - 20, field.height), shown + cursor, 24,
              rl.WHITE, FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.MIDDLE)
    y = field.y + field.height + 6
    if not self.results:
      gui_label(rl.Rectangle(x, y, w, 24), self.status, 20, MUTED, FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.TOP)
      gui_label(rl.Rectangle(x, screen.y + screen.height - 30, w, 24),
                "Enter: search  ·  Esc: close" if self._keyboard else "Tap the text to change it", 18, MUTED,
                FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.TOP)
      return
    self._list([r['name'] for r in self.results], x, y, w, bottom)

  def _list(self, rows: list[str], x: float, y: float, w: float, bottom: float) -> None:
    """Rows from self.top that fit; the highlight follows the keys; ▲/▼ on the right page through a long list."""
    row_h, gap = 32, 4
    fit = max(1, int((bottom - y + gap) // (row_h + gap)))
    if self.selected < self.top:
      self.top = self.selected
    elif self.selected >= self.top + fit:
      self.top = self.selected - fit + 1
    self.top = max(0, min(self.top, max(0, len(rows) - fit)))
    paged = len(rows) > fit
    rw = w - 46 if paged else w
    for i in range(self.top, min(len(rows), self.top + fit)):
      rr = rl.Rectangle(x, y, rw, row_h)
      on = i == self.selected and (self._keyboard or self.mode == "type")
      rl.draw_rectangle_rounded(rr, 0.3, 8, ROW_ON if on else ROW)
      gui_label(rl.Rectangle(rr.x + 10, rr.y, rr.width - 20, rr.height), rows[i], 20, rl.WHITE,
                FontWeight.MEDIUM, alignment_vertical=TextAlignmentVertical.MIDDLE)
      self._row_rects.append((i, rr))
      y += row_h + gap
    if paged:
      top_y = self._row_rects[0][1].y
      ax = x + w - 38
      self._up_rect = rl.Rectangle(ax, top_y, 38, 40)
      self._down_rect = rl.Rectangle(ax, bottom - 40, 38, 40)
      for r, up, live in ((self._up_rect, True, self.top > 0), (self._down_rect, False, self.top + fit < len(rows))):
        col = rl.WHITE if live else rl.Color(255, 255, 255, 60)
        mx, t, b = r.x + 19, r.y + 10, r.y + 30
        if up:
          rl.draw_triangle(rl.Vector2(mx, t), rl.Vector2(mx - 12, b), rl.Vector2(mx + 12, b), col)
        else:
          rl.draw_triangle(rl.Vector2(mx - 12, t), rl.Vector2(mx, b), rl.Vector2(mx + 12, t), col)
