"""The route on the comma 3X's driving screens (cluster_ui.py, cam_view.py): the map, the next turn and the destination
button. openpilot doesn't follow the route, the driver takes the turns: that's why it is blue and not green.

  - mapsd draws the map at its size on the screen (renderer.DISPLAY_SIZE); here it only gets its colors and is copied in.
    The UI renders in software, where scaling a picture this big every frame would cost several ms
  - without a map to show (no route yet, no GPS, no internet) the map's place shows what it always did, and the line for
    the next turn says what's missing. A turn is never shown from an old position
  - the destination button opens the saved places (navigation/places.py). Only while standing still, and the list closes
    by itself when the car moves
  - "Type an address" there (and Go to an Address in Extras): the keyboard, then OpenStreetMap's matches near the car
    (navigation/geocode.py); picking one starts the route (AddressSearch)
"""
import threading
import time

import numpy as np
import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import geocode, places
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.navigation.renderer import DISPLAY_EGO, DISPLAY_ROAD, DISPLAY_SIZE
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import DialogResult
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.sunnypilot.widgets.input_dialog import InputDialogSP

MAP_W, MAP_H = DISPLAY_SIZE
MAP_STALE_S = 1.0  # no new map for this long: not shown
INSTRUCTION_STALE_S = 3.5  # navd sends one a second, but none while it asks for a new route
CONNECT_EVERY_S = 1.0
NO_ROUTE_S = 15.0  # a route usually takes a second or two; after this long say what to check
MOVING = 0.5  # m/s: the places can only be picked slower than this
NOTE_S = 4.0

BACK, ROAD, ROUTE = (20, 23, 31), (108, 118, 138), (64, 156, 255)
BLUE = rl.Color(22, 66, 140, 255)
BLUE_SOFT = rl.Color(226, 236, 255, 255)
GHOST = rl.Color(110, 125, 155, 255)
WHITE = rl.Color(255, 255, 255, 255)
TAG = rl.Color(12, 14, 18, 215)
AMBER = rl.Color(255, 188, 0, 255)
MUTED = rl.Color(255, 70, 70, 255)
SPEAKER_SIZE = 56

SAVE_SPOT, SAVE_DESTINATION, END_ROUTE = "+ Save this spot", "+ Save this destination", "End route"
TYPE_ADDRESS, SEARCH_AGAIN = "Type an address", "Search again"


def map_colors() -> np.ndarray:
  """The screen's packed color for each level of mapsd's display frame."""
  level = np.arange(256, dtype=np.float64)[:, None]
  back, road, route = (np.array(c, dtype=np.float64) for c in (BACK, ROAD, ROUTE))
  roads = back + (road - back) * np.minimum(level / DISPLAY_ROAD, 1)
  colors = np.where(level > DISPLAY_ROAD, road + (route - road) * (level - DISPLAY_ROAD) / (255 - DISPLAY_ROAD), roads)
  c = np.rint(colors).astype(np.uint32)
  return c[:, 0] | c[:, 1] << 8 | c[:, 2] << 16 | np.uint32(255 << 24)


COLORS = map_colors()


def turn_distance(meters: float, metric: bool) -> str:
  """How far to the next turn, in steps that can be read at a glance."""
  if metric:
    if meters < 15:
      return "Now"
    if meters < 1000:
      return f"{max(1, round(meters / (10 if meters < 300 else 50))) * (10 if meters < 300 else 50)} m"
    return f"{meters / 1000:.1f} km"
  feet = meters * CV.METER_TO_FOOT
  if feet < 50:
    return "Now"
  if feet < 975:
    return f"{max(1, round(feet / 50)) * 50} ft"
  miles = meters * CV.METER_TO_MILE
  return f"{miles:.1f} mi" if miles < 10 else f"{miles:.0f} mi"


def turn_shape(kind: str, modifier: str) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
  """The arrow for a turn, in a 1x1 box: its line (the arrowhead goes on the end) and the road it leaves, if any."""
  side = -1 if "left" in modifier else 1
  ghost: list[tuple[float, float]] = []
  if "uturn" in modifier:
    # Mapbox doesn't say which way; here they are to the left
    return [(0.72, 0.92), (0.72, 0.34), (0.6, 0.18), (0.42, 0.18), (0.3, 0.34), (0.3, 0.72)], ghost
  if "left" not in modifier and "right" not in modifier:
    return [(0.5, 0.92), (0.5, 0.2)], ghost
  if "slight" in modifier or kind in ("off ramp", "on ramp", "fork", "merge"):
    line = [(0.32, 0.92), (0.32, 0.6), (0.4, 0.47), (0.68, 0.22)]
    if kind in ("off ramp", "fork"):
      ghost = [(0.32, 0.5), (0.32, 0.1)]
  elif "sharp" in modifier:
    line = [(0.32, 0.92), (0.32, 0.3), (0.42, 0.24), (0.72, 0.6)]
  else:
    line = [(0.28, 0.92), (0.28, 0.46), (0.38, 0.36), (0.74, 0.36)]
  if side < 0:
    line, ghost = ([(1 - x, y) for x, y in q] for q in (line, ghost))
  return line, ghost


class PlacesDialog(MultiOptionDialog):
  """Closes when the car starts moving: it covers the road."""
  _closed = False

  def _set_result(self, result: DialogResult):
    if not self._closed:
      self._closed = True
      super()._set_result(result)

  def _render(self, rect):
    if ui_state.started and moving():
      self._set_result(DialogResult.CANCEL)
      return
    super()._render(rect)


def moving() -> bool:
  return bool(ui_state.started) and abs(float(ui_state.sm['carState'].vEgo)) > MOVING


def car_position() -> dict | None:
  """Where the car is, or where it was parked while there's no GPS."""
  source = latest_gps_source(ui_state.sm)
  if source is not None:
    gps = ui_state.sm[source]
    return {"latitude": gps.latitude, "longitude": gps.longitude}
  if ui_state.started:  # driving without GPS: the last position is somewhere else
    return None
  at = places.coordinates(ui_state.params.get("LastGPSPositionFused"))
  return None if at is None else {"latitude": at[0], "longitude": at[1]}


class NavPanel:
  def __init__(self):
    self._bold = gui_app.font(FontWeight.BOLD)
    self._semi = gui_app.font(FontWeight.SEMI_BOLD)
    self._client = None
    self._next_connect = 0.0
    self._map: np.ndarray | None = None  # the newest map in the screen's colors, bottom row first
    self._map_at = -1e9
    self._waiting_from: float | None = None  # a destination but no route since
    self._note, self._note_until = "", 0.0
    self._failed = False
    self._address = AddressSearch(self.note)
    self.message = ""  # in place of the next turn
    self.distance, self.text, self.kind, self.modifier, self.rest = "", "", "", "", ""
    self.speaker_rect: rl.Rectangle | None = None  # the spoken directions' speaker on the turn card, where drawn
    self._voice_on, self._voice_read_at = True, -1e9

  # ---------- state ----------
  @property
  def on(self) -> bool:
    """Navigation is switched on (Settings, Extras): there's a destination button."""
    return bool(ui_state.navigation_enabled) and not self._failed

  @property
  def routing(self) -> bool:
    """There's a next turn to show, from where the car is now."""
    return self.on and bool(self.distance)

  @property
  def map_ready(self) -> bool:
    return self.routing and self._map is not None and time.monotonic() - self._map_at < MAP_STALE_S

  @property
  def shown(self) -> bool:
    """There's something for the next turn's line."""
    return self.on and bool(self.message or self.distance)

  def update(self) -> None:
    """Once every drawn frame."""
    if self._failed or not ui_state.navigation_enabled:
      self._forget()
      return
    try:
      now = time.monotonic()
      self._address.poll()
      self._read_route(now)
      if ui_state.nav_destination_set:
        self._read_map(now)
      else:
        self._map = None
    except Exception:
      cloudlog.exception("the route panel failed, the screen goes on without it")
      self._failed = True
      self._forget()

  def _forget(self) -> None:
    self.message = self.distance = self.text = self.kind = self.modifier = self.rest = ""
    self._map, self._waiting_from, self._client = None, None, None

  def _read_route(self, now: float) -> None:
    self.message = self._note if now < self._note_until else ""
    self.distance = self.text = self.kind = self.modifier = self.rest = ""
    if not ui_state.nav_destination_set:
      self._waiting_from = None
      return
    sm = ui_state.sm
    age = now - sm.recv_time['navInstruction']
    if latest_gps_source(sm) is None:
      self._waiting_from = None
      self.message = self.message or "No GPS signal"
      return
    if not (sm.seen['navInstruction'] and sm.valid['navInstruction'] and 0 <= age < INSTRUCTION_STALE_S):
      if self._waiting_from is None:
        self._waiting_from = now
      self.message = self.message or ("Finding a route…" if now - self._waiting_from < NO_ROUTE_S else "No route: check internet")
      return
    self._waiting_from = None
    turn, speed, metric = sm['navInstruction'], max(0.0, float(sm['carState'].vEgo)), ui_state.is_metric
    self.distance = turn_distance(max(0.0, turn.maneuverDistance - speed * age), metric)
    self.text = turn.maneuverPrimaryText or "Follow the route"
    self.kind, self.modifier = turn.maneuverType, turn.maneuverModifier
    left = max(0.0, turn.distanceRemaining - speed * age)
    minutes = max(1, round(turn.timeRemaining / 60))
    clock = f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"
    self.rest = f"{clock} · {left / 1000:.1f} km" if metric else f"{clock} · {left * CV.METER_TO_MILE:.1f} mi"

  def _read_map(self, now: float) -> None:
    if self._client is None or not self._client.is_connected():
      if now < self._next_connect:
        return
      self._next_connect = now + CONNECT_EVERY_S
      if self._client is None:
        from msgq.visionipc import VisionIpcClient
        from openpilot.cereal.visionipc import VisionStreamType
        self._client = VisionIpcClient('mapsd', VisionStreamType.VISION_STREAM_MAP, True)
      if not self._client.connect(False) or not self._client.num_buffers:
        return
    frame = self._client.recv(timeout_ms=0)
    if frame is None:
      return
    if not self._client.timestamp_sof:  # mapsd has no usable map
      self._map = None
      return
    levels = np.frombuffer(frame.data, dtype=np.uint8, count=MAP_W * MAP_H).reshape(MAP_H, MAP_W)
    self._map, self._map_at = COLORS[levels[::-1]], now

  # ---------- drawing ----------
  def _width(self, font, text: str, size: float) -> float:
    return measure_text_cached(font, text, int(size), 0).x

  def _text(self, font, text: str, x: float, y: float, size: float, color: rl.Color) -> None:
    rl.draw_text_ex(font, text, rl.Vector2(x, y), size, 0, color)

  def _fit(self, font, text: str, size: float, room: float, smallest: float) -> tuple[str, float]:
    """The text made smaller, then cut, to fit."""
    while size > smallest and self._width(font, text, size) > room:
      size -= 2
    if self._width(font, text, size) > room:
      while text and self._width(font, text + "…", size) > room:
        text = text[:-1].rstrip()
      text = text + "…" if text else ""
    return text, size

  @staticmethod
  def _arrow(x: float, y: float, s: float, kind: str, modifier: str) -> None:
    """The next turn's arrow in a box of `s`."""
    if kind == "arrive":
      rl.draw_circle_v(rl.Vector2(x + s * 0.5, y + s * 0.5), s * 0.34, WHITE)
      rl.draw_circle_v(rl.Vector2(x + s * 0.5, y + s * 0.5), s * 0.16, BLUE)
      return
    line, ghost = turn_shape(kind, modifier)
    for points, width, color in ((ghost, 0.10, GHOST), (line, 0.13, WHITE)):
      at = [rl.Vector2(x + px * s, y + py * s) for px, py in points]
      for a, b in zip(at, at[1:], strict=False):
        rl.draw_line_ex(a, b, width * s, color)
      for p in at[:-1]:
        rl.draw_circle_v(p, width * s / 2, color)
    (ax, ay), (bx, by) = line[-2:]
    length = max(1e-6, float(np.hypot(bx - ax, by - ay)))
    dx, dy = (bx - ax) / length, (by - ay) / length
    tip, left, right = ((bx + dx * 0.2, by + dy * 0.2), (bx + dy * 0.2, by - dx * 0.2), (bx - dy * 0.2, by + dx * 0.2))
    rl.draw_triangle_fan([rl.Vector2(x + px * s, y + py * s) for px, py in (tip, left, right)], 3, WHITE)

  def _paste(self, box: rl.Rectangle) -> float:
    """The map in `box` (up to its own size), the car at the same height above the bottom. The car's x on the screen."""
    x, y, w, h = int(box.x), int(box.y), min(MAP_W, int(box.width)), min(MAP_H, int(box.height))
    x += (int(box.width) - w) // 2
    left = (MAP_W - w) // 2
    rl.cpu.target_raylib()
    screen = rl.cpu.screen()  # its rows are bottom up, as the map's
    bottom = screen.shape[0] - y - int(box.height)
    screen.view(np.uint32)[bottom:bottom + h, x:x + w, 0] = self._map[:h, left:left + w]
    return x + float(DISPLAY_EGO[0]) - left

  def _car(self, cx: float, cy: float, s: float) -> None:
    rl.draw_circle_v(rl.Vector2(cx, cy), s, WHITE)
    for side in (-1, 1):
      tip, tail, wing = rl.Vector2(cx, cy - s * 0.72), rl.Vector2(cx, cy + s * 0.3), rl.Vector2(cx + side * s * 0.55, cy + s * 0.56)
      rl.draw_triangle_fan([tip, wing, tail] if side < 0 else [tip, tail, wing], 3, BLUE)

  def _safely(self, draw, *args) -> bool:
    if self._failed:
      return False
    try:
      draw(*args)
      return True
    except Exception:
      cloudlog.exception("drawing the route failed, the screen goes on without it")
      self._failed = True
      return False

  def draw_map(self, box: rl.Rectangle) -> bool:
    """The map alone. False if there's none to show."""
    return self.map_ready and self._safely(self._draw_map, box)

  def _draw_map(self, box: rl.Rectangle) -> None:
    rl.draw_rectangle_rec(box, rl.Color(*BACK, 255))
    cx = self._paste(box)
    self._car(cx, box.y + box.height - (MAP_H - float(DISPLAY_EGO[1])), 26)
    rl.draw_rectangle_lines_ex(box, 2, rl.Color(255, 255, 255, 60))
    w = self._width(self._semi, self.rest, 24)
    if self.rest and w + 40 < box.width / 2 - 26:
      rl.draw_rectangle_rounded(rl.Rectangle(box.x + 12, box.y + box.height - 54, w + 26, 42), 0.4, 8, TAG)
      self._text(self._semi, self.rest, box.x + 25, box.y + box.height - 48, 24, WHITE)

  def draw_card(self, box: rl.Rectangle) -> bool:
    """The next turn over the map (Cam View), with the spoken directions' speaker. False if there's no map to show."""
    self.speaker_rect = None
    return self.map_ready and self._safely(self._draw_card, box)

  # ---------- the spoken directions' speaker (on the turn card) ----------
  def voice_on(self) -> bool:
    now = time.monotonic()
    if now - self._voice_read_at > 1.0:
      self._voice_read_at, self._voice_on = now, ui_state.params.get_bool("NavVoice")
    return self._voice_on

  def _speaker(self, r: rl.Rectangle) -> None:
    """White speaker: directions are spoken; red with a slash: muted (Spoken Directions off)."""
    from openpilot.selfdrive.ui.mici.onroad.hud_renderer import speaker_polygons
    from openpilot.system.ui.lib.polygon import draw_polygon
    on = self.voice_on()
    color = WHITE if on else MUTED
    screen = rl.Rectangle(0, 0, gui_app.width, gui_app.height)
    for poly in speaker_polygons(r.x + 2, r.y + 2, r.height):
      draw_polygon(screen, poly, color=rl.Color(0, 0, 0, 120))
    for poly in speaker_polygons(r.x, r.y, r.height):
      draw_polygon(screen, poly, color=color)
    if not on:
      rl.draw_line_ex(rl.Vector2(r.x - 4, r.y + r.height + 2), rl.Vector2(r.x + r.width + 6, r.y - 4), 6, MUTED)

  def speaker_tap(self, x: float, y: float) -> bool:
    """A tap on the speaker turns the spoken directions on or off (the Spoken Directions setting). True if it was on it."""
    r = self.speaker_rect
    if r is None or not (r.x - 20 <= x <= r.x + r.width + 20 and r.y - 20 <= y <= r.y + r.height + 20):
      return False
    on = not self.voice_on()
    ui_state.params.put_bool("NavVoice", on)
    self._voice_on, self._voice_read_at = on, time.monotonic()
    self.note("Spoken directions on" if on else "Spoken directions muted")
    return True

  def _draw_card(self, box: rl.Rectangle) -> None:
    head = box.height - MAP_H
    self._draw_map(rl.Rectangle(box.x, box.y + head, box.width, MAP_H))
    rl.draw_rectangle_rec(rl.Rectangle(box.x, box.y, box.width, head), BLUE)
    s = head - 32
    self._arrow(box.x + 20, box.y + 16, s, self.kind, self.modifier)
    icon = min(SPEAKER_SIZE, head - 40)
    x, room = box.x + s + 44, box.width - s - 68
    if icon >= 28:  # room for the speaker at the right end of the card's blue band
      self.speaker_rect = rl.Rectangle(box.x + box.width - icon - 28, box.y + (head - icon) / 2, icon, icon)
      self._speaker(self.speaker_rect)
      room -= icon + 28
    self._text(self._bold, self.distance, x, box.y + 12, 64, WHITE)
    text, size = self._fit(self._semi, self.text, 40, room, 28)
    self._text(self._semi, text, x, box.y + head - 24 - size, size, BLUE_SOFT)

  def draw_line(self, x: float, cy: float, room: float, height: float = 72.0) -> bool:
    """The next turn, or what's missing for it, in one line from `x`. False with nothing to say or too little room."""
    return self.shown and room >= 220 and self._safely(self._draw_line, x, cy, room, height)

  def _draw_line(self, x: float, cy: float, room: float, height: float) -> None:
    if self.message:
      text, size = self._fit(self._semi, self.message, 32, room - 48, 24)
      rl.draw_rectangle_rounded(rl.Rectangle(x, cy - height / 2, self._width(self._semi, text, size) + 48, height), 1.0, 12, TAG)
      self._text(self._semi, text, x + 24, cy - size * 0.62, size, AMBER)
      return
    s = height - 14
    dw = self._width(self._bold, self.distance, 38)
    left = room - s - dw - 72
    text, size = self._fit(self._semi, self.text, 32, left, 26) if left > 60 else ("", 32)
    tw = self._width(self._semi, text, size) + 20 if text else 0
    rl.draw_rectangle_rounded(rl.Rectangle(x, cy - height / 2, s + dw + tw + 48, height), 1.0, 12, BLUE)
    self._arrow(x + 16, cy - s / 2, s, self.kind, self.modifier)
    self._text(self._bold, self.distance, x + s + 24, cy - 24, 38, WHITE)
    if text:
      self._text(self._semi, text, x + s + dw + 44, cy - size * 0.62, size, BLUE_SOFT)

  def draw_button(self, r: rl.Rectangle) -> None:
    """The destination button: blue with a route."""
    if self.on:
      self._safely(self._draw_button, r)

  def _draw_button(self, r: rl.Rectangle) -> None:
    active = bool(ui_state.nav_destination_set)
    rl.draw_rectangle_rounded(r, 1.0, 12, BLUE if active else TAG)
    rl.draw_rectangle_rounded_lines_ex(r, 1.0, 12, 2, rl.Color(*ROUTE, 255) if active else rl.Color(255, 255, 255, 90))
    label = "ROUTE" if active else "GO TO"
    self._text(self._bold, label, r.x + (r.width - self._width(self._bold, label, 30)) / 2, r.y + r.height / 2 - 19, 30, WHITE)

  # ---------- the saved places ----------
  def tap(self) -> None:
    """The destination button (or the map) was tapped: the saved places, or why not now."""
    if moving():
      self.note("Stop to pick a place")
      return
    try:
      self._open_places()
    except Exception:
      cloudlog.exception("opening the saved places failed")
      self.note("Couldn't open the places")

  def note(self, text: str) -> None:
    self._note, self._note_until = text, time.monotonic() + NOTE_S

  def _open_places(self) -> None:
    params = ui_state.params
    saved = [p["name"] for p in places.load(params)]
    going = places.current(params)
    options = ([END_ROUTE] if going else []) + [TYPE_ADDRESS] + saved + [SAVE_SPOT]
    if going == "Destination":  # sent from comma connect
      options.append(SAVE_DESTINATION)
    title = f"Going to: {going}" if going else "Where to?" if saved else "No saved places yet"
    dialog = PlacesDialog(title, options)

    def picked(result: DialogResult):
      if result == DialogResult.CONFIRM:
        self._pick(dialog.selection, options, saved)
    dialog._callback = picked
    gui_app.push_widget(dialog)

  def _pick(self, choice: str, options: list[str], saved: list[str]) -> None:
    params = ui_state.params
    if choice not in options:
      return
    if choice == TYPE_ADDRESS:
      self._address.ask()
    elif choice in saved:
      if places.go(params, choice):
        ui_state.nav_destination_set = True
    elif choice == END_ROUTE:
      places.stop(params)
      ui_state.nav_destination_set = False
    else:
      at = car_position() if choice == SAVE_SPOT else params.get(places.DESTINATION)
      name = places.add(params, "Place" if choice == SAVE_SPOT else "Saved destination", at)
      full = len(places.load(params)) >= places.MAX_PLACES
      self.note(f"Saved as {name}" if name else "The list is full" if full else "No GPS: not saved")


class AddressSearch:
  """Type an address, pick one of OpenStreetMap's matches near the car (navigation/geocode.py), and the route starts.
  For the destination button's list and for Extras. The search runs in the background; poll() (every frame, on the UI
  thread) opens the matches once they're in. `status` gets what to tell the driver ("Searching…", "Going to …")."""

  def __init__(self, status):
    self._status = status
    self._lock = threading.Lock()
    self._busy = False
    self._done: tuple[str, list[dict] | None] | None = None  # (what was typed, its matches; None: the search failed)

  def ask(self, text: str = "") -> None:
    def typed(result: DialogResult, typed_text: str):
      if result == DialogResult.CONFIRM and typed_text.strip():
        self._start(typed_text.strip())
    InputDialogSP("Where to?", "An address or a place, for example 123 Main St Fresno", current_text=text,
                  callback=typed, min_text_size=1).show()

  def _start(self, query: str) -> None:
    with self._lock:
      if self._busy:
        return
      self._busy = True
    self._status("Searching…")
    at = car_position()
    near = places.coordinates(at) if at is not None else None

    def run():
      try:
        found: list[dict] | None = geocode.search(query, near)
      except Exception:
        cloudlog.exception("address search failed")
        found = None
      with self._lock:
        self._done, self._busy = (query, found), False
    threading.Thread(target=run, name="nav_address_search", daemon=True).start()

  def poll(self) -> None:
    with self._lock:
      done, self._done = self._done, None
    if done is None:
      return
    query, found = done
    if found is None:
      self._status("Search failed: check internet")
      return
    if moving():
      self._status("Stop to pick a place")
      return
    if not found:
      self._status(f"Nothing found for {query[:30]}")
      return
    names = [r["name"] for r in found]
    dialog = PlacesDialog(f"Matches for {query[:30]}", names + [SEARCH_AGAIN])

    def picked(result: DialogResult):
      if result != DialogResult.CONFIRM:
        return
      if dialog.selection == SEARCH_AGAIN:
        self.ask(query)
      elif dialog.selection in names:
        match = found[names.index(dialog.selection)]
        if places.go_to(ui_state.params, match):
          ui_state.nav_destination_set = True
          self._status(f"Going to {match['name'][:40]}")
    dialog._callback = picked
    gui_app.push_widget(dialog)


_panel: NavPanel | None = None


def nav_panel() -> NavPanel:
  """One for all the driving screens."""
  global _panel
  if _panel is None:
    _panel = NavPanel()
  return _panel
