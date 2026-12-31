"""The car dashboard screen on the comma 3X (the ClusterUI setting, Settings > Visuals > Car Dashboard Screen).

The camera and openpilot's path stay full screen; dark glass panels sit over it, like a car's instrument cluster:
  - left panel: MAX (the cruise set speed, purple with the locked speed while a speed lock is on), the speed limit sign,
    the speed (purple digits and the padlock while a speed lock is on, as before), the unit, acceleration, openpilot's
    gas / brake request (the label lights while your foot is on that pedal) and PRNDL, or in their place the left USB side
    camera live while it has a picture, and four buttons: Blendful, Speed
    Lock, Accel Boost and Learn Boost (panel_buttons.py), green while on; a tap switches one, and the camera offset's - and +
  - top bar: the road name, the time, Wi-Fi / cell with the upload arrow, and the blind-spot camera's REC / SD tag
  - right panel: the driver monitoring icon (the comma four's, drawn by augmented_road_view) with the driver's state,
    the lead car (distance, its speed, how fast you're closing) with the follow distance (the Honda-style icon: the car ahead over 1-3 bars), the right USB
    side camera live (a tap on either side's shows it full screen for a while), or with no picture from it, steering (angle, desired, lateral
    accel, torque), the comma's temperature and free space, and FOLLOW DISTANCE: three tiles (1 BAR, 2 BARS,
    3 BARS) with how close each bar follows (FollowCloser1Bar/2Bar/3Bar, as in sunnylink): 0% is stock, 100% the closest
    allowed (half the stock gap; never under 1.0 s at freeway speed). The bar you're on is lit green; a tap steps that
    bar 10% closer (0, 10 ... 100, then back to 0)
  - bottom bar: the turn signals, openpilot's state and the follow personality; the steering arc sits just above it
  - the blind-spot warning: an orange glow on the screen edge on that side
Every value is read on its own and shows "--" when it isn't there, so one missing message never blanks the screen.
"""
import json
import math
import time

import raylib_nb as rl
from zoneinfo import ZoneInfo

from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.gps_clock import gps_clock
from openpilot.selfdrive.ui.onroad.hud_renderer import LOCK_PURPLE, LOCK_W, LOCK_TOP, LOCK_BOTTOM, _draw_padlock, \
  speed_lock_level, speed_lock_speed
from openpilot.selfdrive.ui.onroad.nav_panel import nav_panel
from openpilot.selfdrive.ui.onroad.panel_buttons import PanelButtons
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

TZ = ZoneInfo("America/Los_Angeles")

# layout (px on the 3X's 2160x1080 screen, inside the content rect)
MARGIN = 20  # between the screen edge, the panels and the bars
PANEL_W = 440
PAD = 40  # inside a panel
TOP_H = 92
BOTTOM_H = 110
RADIUS = 40

# colors
GLASS = rl.Color(10, 13, 18, 196)
GLASS_EDGE = rl.Color(255, 255, 255, 26)
DIVIDER = rl.Color(255, 255, 255, 22)
LABEL = rl.Color(255, 255, 255, 118)
DIM = rl.Color(255, 255, 255, 64)
WHITE = rl.Color(255, 255, 255, 255)
GREEN = rl.Color(47, 208, 138, 255)
GREEN_SOFT = rl.Color(47, 208, 138, 40)
ORANGE = rl.Color(255, 188, 0, 255)
RED = rl.Color(255, 74, 74, 255)
GREY = rl.Color(145, 155, 149, 255)
TRACK = rl.Color(255, 255, 255, 26)
PURPLE = rl.Color(*LOCK_PURPLE, 255)

GEARS = (("P", "park"), ("R", "reverse"), ("N", "neutral"), ("D", "drive"), ("L", "low"))
PERSONALITY = {0: "AGGRESSIVE", 1: "STANDARD", 2: "RELAXED"}
NA = "--"
# FOLLOW DISTANCE tiles (the right panel's bottom row)
FOLLOW_KEYS = ("FollowCloser1Bar", "FollowCloser2Bar", "FollowCloser3Bar")
FOLLOW_MIN, FOLLOW_MAX, FOLLOW_STEP = 0, 100, 10  # 0: stock gap, 100: the closest allowed (half of stock)
FOLLOW_Y, FOLLOW_H, FOLLOW_GAP = 806, 110, 14  # px down the right panel, tile height, gap between tiles
NAV_H = 278  # the route map is at the left side camera's place, down to the line above the buttons
SIDE_CAM_X, SIDE_CAM_Y, SIDE_CAM_SIZE = 20, 454, (400, 225)  # each side camera's place in its panel, level with the other
FOLLOW_FLASH_S = 1.2  # a tapped tile glows this long


def follow_pct(params, key: str) -> int:
  try:
    v = params.get(key)
    return FOLLOW_MIN if v is None else max(FOLLOW_MIN, min(FOLLOW_MAX, int(v)))
  except (TypeError, ValueError):
    return FOLLOW_MIN


def follow_step(pct: int) -> int:
  """One tap: 10% closer (a value set in sunnylink between steps goes to the next step up); from 100 back to 0 (stock)."""
  if pct >= FOLLOW_MAX:
    return FOLLOW_MIN
  return min(FOLLOW_MAX, (pct // FOLLOW_STEP + 1) * FOLLOW_STEP)


def _roundness(w: float, h: float, radius: float) -> float:
  return min(1.0, 2 * radius / max(1.0, min(w, h)))


def glass(r: rl.Rectangle, radius: float = RADIUS) -> None:
  """A dark rounded panel with a faint edge."""
  rn = _roundness(r.width, r.height, radius)
  rl.draw_rectangle_rounded(r, rn, 16, GLASS)
  rl.draw_rectangle_rounded_lines_ex(r, rn, 16, 2, GLASS_EDGE)


def triangle(a, b, c, color: rl.Color) -> None:
  """A filled triangle (this raylib build has no draw_triangle: a 3-point fan, as blendful.py draws its arrows)."""
  rl.draw_triangle_fan([a, b, c], 3, color)


def fade(c: rl.Color, a: float) -> rl.Color:
  return rl.Color(c.r, c.g, c.b, max(0, min(255, round(c.a * a))))


def honda_distance_icon(cx: float, top: float, lit: int, s: float, on: rl.Color, off: rl.Color) -> float:
  """The follow-distance icon as on the Honda's display: the car ahead (from behind) at the top, and under it three flat
  bars, each wider than the one above (the road coming toward you), `lit` of them lit from the car down. `s` scales it
  (1.0: 44 px wide, 40 px tall). Returns its bottom."""
  # the car ahead: body, roof, wheels
  bw, bh = 26 * s, 9 * s
  rl.draw_rectangle_rounded(rl.Rectangle(cx - bw / 2, top + 6 * s, bw, bh), 0.45, 6, on)
  rl.draw_rectangle_rounded(rl.Rectangle(cx - bw * 0.32, top, bw * 0.64, 8 * s), 0.5, 6, on)
  for side in (-1, 1):
    rl.draw_rectangle_rounded(rl.Rectangle(cx + side * bw * 0.32 - 3 * s, top + 6 * s + bh - 1, 6 * s, 4 * s), 0.5, 4, on)
  # the bars, wider toward you
  y = top + 22 * s
  for j in range(3):
    w = (26 + 9 * j) * s
    rl.draw_rectangle_rounded(rl.Rectangle(cx - w / 2, y, w, 4 * s), 1.0, 4, on if j < lit else off)
    y += 7 * s
  return y


class ClusterUI:
  def __init__(self):
    self._bold = gui_app.font(FontWeight.BOLD)
    self._semi = gui_app.font(FontWeight.SEMI_BOLD)
    self._medium = gui_app.font(FontWeight.MEDIUM)
    self._display = gui_app.font(FontWeight.DISPLAY)
    self._elements = None  # sunnypilot's developer UI values (desired steer / lateral accel), made on first use
    self._next_file_check = 0.0
    self._uploading = False
    self._rec = ""  # "REC" while the blind-spot camera records, "SD" with it, "" with nothing to show
    self._rec_to_card = False
    self.nav = nav_panel()  # the route: map, next turn and destination button
    self._nav_map: rl.Rectangle | None = None  # where the map was drawn
    self._pasted = False  # the side panels came from ready pictures this frame (still_panels.py)
    self.panels_shown = False  # the side panels (and so the FOLLOW DISTANCE tiles) on screen last frame
    self._follow_flash = (-1, 0.0)  # (tile, time.monotonic()) of the last tap
    self._follow_values = [FOLLOW_MIN] * 3
    self._next_follow_read = 0.0
    self.buttons = PanelButtons()
    self.view_button = "VIEW"  # in the top bar: VIEW, the next onroad view, or CAMS while this shows in place of Cam View
    self._side_cams = (None, None)  # the left and right cameras' views with a picture to show this frame, or None
    self._side_cams_drawn: set[str] = set()  # "left", "right"
    self._side_cam_failed = False  # set if drawing it ever errors: the usual numbers instead

  # ---------- layout ----------
  @staticmethod
  def left_rect(r: rl.Rectangle) -> rl.Rectangle:
    return rl.Rectangle(r.x + MARGIN, r.y + MARGIN, PANEL_W, r.height - 2 * MARGIN)

  @staticmethod
  def right_rect(r: rl.Rectangle) -> rl.Rectangle:
    return rl.Rectangle(r.x + r.width - MARGIN - PANEL_W, r.y + MARGIN, PANEL_W, r.height - 2 * MARGIN)

  @staticmethod
  def middle(r: rl.Rectangle) -> tuple[float, float]:
    """(x, width) of the room between the two panels."""
    x = r.x + 2 * MARGIN + PANEL_W
    return x, r.width - 2 * (2 * MARGIN + PANEL_W)

  @classmethod
  def dm_position(cls, r: rl.Rectangle, dm_size: float) -> tuple[float, float]:
    """Top left of the driver monitoring icon: the right panel's top left."""
    p = cls.right_rect(r)
    return p.x + PAD - 14, p.y + 30 + (130 - dm_size) / 2

  @classmethod
  def follow_rects(cls, r: rl.Rectangle) -> list[rl.Rectangle]:
    """The three FOLLOW DISTANCE tiles (1, 2, 3 bars) in the right panel's bottom row."""
    p = cls.right_rect(r)
    inner = p.width - 2 * PAD
    w = (inner - 2 * FOLLOW_GAP) / 3
    return [rl.Rectangle(p.x + PAD + i * (w + FOLLOW_GAP), p.y + FOLLOW_Y + 34, w, FOLLOW_H) for i in range(3)]

  def follow_tap(self, r: rl.Rectangle, x: float, y: float, params) -> bool:
    """A tap on a FOLLOW DISTANCE tile steps that bar 10% closer. True if the tap was on a tile."""
    if not self.panels_shown:
      return False
    for i, t in enumerate(self.follow_rects(r)):
      if t.x - 8 <= x <= t.x + t.width + 8 and t.y - 8 <= y <= t.y + t.height + 8:
        new = follow_step(follow_pct(params, FOLLOW_KEYS[i]))
        params.put(FOLLOW_KEYS[i], int(new))
        self._follow_flash = (i, time.monotonic())
        return True
    return False

  @classmethod
  def side_cam_rect(cls, r: rl.Rectangle, side: str) -> rl.Rectangle:
    p = cls.left_rect(r) if side == "left" else cls.right_rect(r)
    return rl.Rectangle(p.x + SIDE_CAM_X, p.y + SIDE_CAM_Y, *SIDE_CAM_SIZE)

  def side_cam_tap(self, r: rl.Rectangle, x: float, y: float) -> str:
    """Which side camera's picture a tap was on ("left", "right"), "" for neither."""
    if self.panels_shown:
      for side in self._side_cams_drawn:
        t = self.side_cam_rect(r, side)
        if t.x <= x <= t.x + t.width and t.y <= y <= t.y + t.height:
          return side
    return ""

  @classmethod
  def nav_button_rect(cls, r: rl.Rectangle) -> rl.Rectangle:
    """The destination button, beside VIEW."""
    v = cls.view_rect(r)
    return rl.Rectangle(v.x + v.width + 16, v.y, v.width, v.height)

  def nav_tap(self, r: rl.Rectangle, x: float, y: float) -> bool:
    """A tap on the destination button or the map opens the saved places. True if the tap was on one."""
    if not (self.panels_shown and self.nav.on):
      return False
    if self.nav.speaker_tap(x, y):  # the speaker on the turn card: spoken directions on / muted
      return True
    for t in (self.nav_button_rect(r), self._nav_map):
      if t is not None and t.x <= x <= t.x + t.width and t.y - 10 <= y <= t.y + t.height + 10:
        self.nav.tap()
        return True
    return False

  def button_tap(self, r: rl.Rectangle, x: float, y: float) -> bool:
    """A tap on one of the speed panel's buttons switches its setting. True if the tap was on one."""
    return self.panels_shown and self.buttons.tap(time.monotonic(), x, y, self.left_rect(r), PAD)

  def button_hit(self, r: rl.Rectangle, x: float, y: float) -> str | None:
    """The setting of the button at x, y."""
    return self.buttons.hit(x, y, self.left_rect(r), PAD) if self.panels_shown else None

  def draw_big_button(self, r: rl.Rectangle, key: str) -> None:
    """A held button, much bigger, beside the speed panel and above the bottom bar."""
    if self.panels_shown:
      self.buttons.draw_big(key, self.left_rect(r), PAD, r.y + r.height - self.arc_bottom_room() - 10)

  @classmethod
  def view_rect(cls, r: rl.Rectangle) -> rl.Rectangle:
    mx, _ = cls.middle(r)
    return rl.Rectangle(mx + 14, r.y + MARGIN + 12, 150, TOP_H - 24)

  def view_button_tap(self, r: rl.Rectangle, x: float, y: float) -> bool:
    t = self.view_rect(r)
    return self.panels_shown and t.x - 14 <= x <= t.x + t.width + 10 and t.y - 12 <= y <= t.y + t.height + 12

  @staticmethod
  def arc_bottom_room() -> float:
    """How much of the bottom the steering arc stays above (the bottom bar and a gap)."""
    return BOTTOM_H + MARGIN + 6

  # ---------- text helpers ----------
  def _text(self, font, text: str, x: float, y: float, size: float, color: rl.Color, spacing: float = 0.0) -> float:
    rl.draw_text_ex(font, text, rl.Vector2(x, y), size, spacing, color)
    return measure_text_cached(font, text, int(size), spacing).x

  def _width(self, font, text: str, size: float, spacing: float = 0.0) -> float:
    return measure_text_cached(font, text, int(size), spacing).x

  def _label(self, text: str, x: float, y: float, size: int = 20, color: rl.Color = LABEL) -> float:
    return self._text(self._semi, text, x, y, size, color, spacing=size * 0.16)

  def _cell(self, x: float, y: float, label: str, value: str, unit: str = "", color: rl.Color = WHITE) -> None:
    """A label over a value with a small unit after it."""
    self._label(label, x, y)
    w = self._text(self._bold, value, x, y + 28, 42, color if value != NA else DIM)
    if unit and value != NA:
      self._text(self._semi, unit, x + w + 6, y + 28 + 42 - 30, 22, LABEL)

  def _divider(self, p: rl.Rectangle, y: float) -> None:
    rl.draw_rectangle_rec(rl.Rectangle(p.x + PAD, y, p.width - 2 * PAD, 2), DIVIDER)

  def _bar(self, x: float, y: float, w: float, h: float, frac: float, color: rl.Color, centred: bool = False) -> None:
    """A track with a fill: from the left, or (centred) from the middle to either side for -1..1."""
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 1.0, 8, TRACK)
    if centred:
      frac = max(-1.0, min(1.0, frac))
      mid = x + w / 2
      fw = abs(frac) * w / 2
      if fw >= 1:
        rl.draw_rectangle_rounded(rl.Rectangle(mid if frac > 0 else mid - fw, y, fw, h), 1.0, 8, color)
      rl.draw_rectangle_rec(rl.Rectangle(mid - 1.5, y - 5, 3, h + 10), rl.Color(255, 255, 255, 130))
    else:
      fw = max(0.0, min(1.0, frac)) * w
      if fw >= 1:
        rl.draw_rectangle_rounded(rl.Rectangle(x, y, fw, h), 1.0, 8, color)

  # ---------- render ----------
  def render(self, r: rl.Rectangle, hud, dm_warning: bool, dm_active: bool, camera: bool = False, still=None,
             side_cams=(None, None)) -> None:
    """`camera`: a side / rear camera's picture fills the view (a blinker, the high-beam stalk or a swipe): only the
    bottom bar and the blind-spot glow are drawn, so the picture isn't hidden under the panels. `still`: ready pictures of
    the side panels (still_panels.py), to paste instead of drawing them. `side_cams`: the left and
    right cameras' views (blindspot_indicator.py), each None without a picture, for the panel on its side."""
    sm = ui_state.sm
    self._side_cams, self._side_cams_drawn = side_cams, set()
    self._check_files()
    self._pasted = still is not None and not camera
    if self._pasted:
      still.paste()
    self._draw_blindspots(r, sm)
    if camera:
      mx, mw = self.middle(r)
      if mw > 300:
        self._draw_bottom(rl.Rectangle(mx, r.y + r.height - MARGIN - BOTTOM_H, mw, BOTTOM_H), sm)
      self.panels_shown = False
      return
    self.panels_shown = True
    self.nav.update()
    self._nav_map = None
    self._draw_left(self.left_rect(r), hud, sm)
    self._draw_right(self.right_rect(r), sm, dm_warning, dm_active)
    mx, mw = self.middle(r)
    if mw > 300:
      self._draw_top(rl.Rectangle(mx, r.y + MARGIN, mw, TOP_H), hud, sm)
      self._draw_bottom(rl.Rectangle(mx, r.y + r.height - MARGIN - BOTTOM_H, mw, BOTTOM_H), sm)

  def _check_files(self) -> None:
    """The upload and blind-spot camera status files, at most once a second."""
    now = time.monotonic()
    if now < self._next_file_check:
      return
    self._next_file_check = now + 1.0
    try:
      from openpilot.selfdrive.ui.mici.onroad.net_badge import alive, UPLOADING_PATH
      self._uploading = alive(UPLOADING_PATH)
    except Exception:
      self._uploading = False
    self._rec, self._rec_to_card = "", False
    try:
      from openpilot.selfdrive.ui.mici.onroad import blindspot_indicator as bi
      with open(bi.STATUS_PATH) as f:
        status = json.load(f)
      state, _ = bi.classify(status, time.time())
      if state == bi.RECORDING:
        self._rec = "REC"
        self._rec_to_card = status.get('storage') == 'card'
    except Exception:
      pass

  # ---------- left: speed cluster ----------
  def _draw_left(self, p: rl.Rectangle, hud, sm) -> None:
    if not self._pasted:
      glass(p)
    x0, y0, inner = p.x + PAD, p.y, p.width - 2 * PAD
    k = speed_lock_level()
    locked = k > 0.02

    self._max_chip(x0, y0 + 40, hud)
    if (limit := self._speed_limit(hud)) > 0:
      self._limit_sign(p.x + p.width - PAD - 108, y0 + 36, limit)

    # the speed: purple digits and the padlock while a speed lock is on
    speed_text = str(round(hud.speed))
    size = 230
    room = inner - (LOCK_W + 22 if locked else 0)
    while size > 120 and self._width(self._display, speed_text, size) > room:
      size -= 10
    sy = y0 + 172
    color = rl.Color(round(255 + (LOCK_PURPLE[0] - 255) * k), round(255 + (LOCK_PURPLE[1] - 255) * k),
                     round(255 + (LOCK_PURPLE[2] - 255) * k), 255)
    rl.draw_text_ex(self._display, speed_text, rl.Vector2(x0 + 4, sy + 4), size, 0, rl.Color(0, 0, 0, 120))
    sw = self._text(self._display, speed_text, x0, sy, size, color)
    if locked:
      lock_y0 = sy + size * 0.86 - LOCK_BOTTOM  # the padlock's bottom level with the digits' baseline
      _draw_padlock(x0 + sw + 22, lock_y0, rl.Color(*LOCK_PURPLE, round(255 * k)), rl.Color(0, 0, 0, round(140 * k)))
    self._label("KM/H" if ui_state.is_metric else "MPH", x0, sy + 240, 32, LABEL)

    if not self._draw_side_cam(p, "left"):
      box = rl.Rectangle(p.x + SIDE_CAM_X, y0 + SIDE_CAM_Y, SIDE_CAM_SIZE[0], NAV_H)
      if self.nav.draw_map(box):
        self._nav_map = box
      else:
        self._draw_motion(x0, y0, inner, sm)

    # the buttons: Blendful, Speed Lock and the two boosts (where fuel, the 12 V battery, altitude and heading were)
    self._divider(p, y0 + 741)
    self.buttons.render(time.monotonic(), p, PAD)

  def _max_chip(self, x: float, y: float, hud) -> None:
    """The set speed (140x112); the locked speed in purple while a speed lock is on."""
    chip = rl.Rectangle(x, y, 140, 112)
    if speed_lock_level() > 0.02 and (ls := speed_lock_speed()) is not None:
      max_text, accent = str(ls), PURPLE
    elif hud.is_cruise_set:
      max_text, accent = str(round(hud.set_speed)), GREEN if ui_state.status == UIStatus.ENGAGED else GREY
    else:
      max_text, accent = "–", GREY
    rn = _roundness(chip.width, chip.height, 22)
    rl.draw_rectangle_rounded(chip, rn, 12, fade(accent, 0.14))
    rl.draw_rectangle_rounded_lines_ex(chip, rn, 12, 2, fade(accent, 0.6))
    lw = self._width(self._bold, "MAX", 22, 3)
    self._text(self._bold, "MAX", chip.x + (chip.width - lw) / 2, chip.y + 14, 22, accent, 3)
    vw = self._width(self._bold, max_text, 56)
    self._text(self._bold, max_text, chip.x + (chip.width - vw) / 2, chip.y + 42, 56, WHITE if max_text != "–" else DIM)

  @staticmethod
  def _speed_limit(hud) -> float:
    """The speed limit to show, 0 for none."""
    sl = getattr(hud, 'speed_limit_renderer', None)
    if sl is not None:
      if sl.speed_limit_valid and sl.speed_limit > 0:
        return sl.speed_limit
      if sl.speed_limit_last_valid and sl.speed_limit_last > 0:
        return sl.speed_limit_last
    return 0.0

  def _limit_sign(self, x: float, y: float, limit: float) -> None:
    """The speed limit sign (US style, 108x136)."""
    sign = rl.Rectangle(x, y, 108, 136)
    rl.draw_rectangle_rounded(sign, _roundness(108, 136, 16), 12, WHITE)
    inner_sign = rl.Rectangle(sign.x + 7, sign.y + 7, sign.width - 14, sign.height - 14)
    rl.draw_rectangle_rounded_lines_ex(inner_sign, _roundness(94, 122, 10), 12, 4, rl.BLACK)
    for i, word in enumerate(("SPEED", "LIMIT")):
      ww = self._width(self._bold, word, 19)
      self._text(self._bold, word, sign.x + (sign.width - ww) / 2, sign.y + 16 + i * 20, 19, rl.BLACK)
    t = str(round(limit))
    tw = self._width(self._bold, t, 56)
    self._text(self._bold, t, sign.x + (sign.width - tw) / 2, sign.y + 62, 56, rl.BLACK)

  def _draw_motion(self, x0: float, y0: float, inner: float, sm) -> None:
    """Acceleration, openpilot's gas / brake request and PRNDL."""
    # acceleration
    cs = sm['carState']
    y = y0 + 470
    a_ego = float(getattr(cs, 'aEgo', 0.0))
    self._label("ACCEL", x0, y, 24)
    val = f"{a_ego:+.2f} m/s²"
    self._text(self._semi, val, x0 + inner - self._width(self._semi, val, 28), y - 4, 28, WHITE)
    self._bar(x0, y + 40, inner, 14, a_ego / 3.0, GREEN if a_ego >= 0 else RED, centred=True)

    # openpilot's gas / brake request; the label lights while your foot is on that pedal
    y = y0 + 560
    accel_cmd = 0.0
    try:
      if sm['carControl'].longActive:
        accel_cmd = float(sm['carControl'].actuators.accel)
    except Exception:
      pass
    half = (inner - 24) / 2
    for i, (name, pressed, frac, col) in enumerate((
        ("GAS", bool(getattr(cs, 'gasPressed', False)), max(0.0, accel_cmd) / 2.0, GREEN),
        ("BRAKE", bool(getattr(cs, 'brakePressed', False)), max(0.0, -accel_cmd) / 3.5, RED))):
      bx = x0 + i * (half + 24)
      self._label(name, bx, y, 20, col if pressed else LABEL)
      pct = f"{round(min(1.0, frac) * 100)}%"
      self._text(self._semi, pct, bx + half - self._width(self._semi, pct, 24), y - 2, 24, WHITE)
      self._bar(bx, y + 34, half, 12, frac, col)

    # PRNDL
    y = y0 + 640
    box = rl.Rectangle(x0, y, inner, 88)
    rl.draw_rectangle_rounded(box, _roundness(inner, 88, 24), 12, rl.Color(255, 255, 255, 13))
    gear = str(getattr(cs, 'gearShifter', '')).lower()
    if gear == 'sport':
      gear = 'drive'
    step = inner / len(GEARS)
    for i, (letter, name) in enumerate(GEARS):
      on = gear == name
      lw = self._width(self._bold, letter, 46)
      lx = x0 + step * i + (step - lw) / 2
      if on:
        rl.draw_circle_v(rl.Vector2(lx + lw / 2, y + 44), 34, GREEN_SOFT)
      self._text(self._bold, letter, lx, y + 20, 46, WHITE if on else DIM)

  # ---------- right: driver, lead, steering, device ----------
  def _draw_right(self, p: rl.Rectangle, sm, dm_warning: bool, dm_active: bool) -> None:
    if not self._pasted:
      glass(p)
    x0, y0, inner = p.x + PAD, p.y, p.width - 2 * PAD
    col2 = x0 + inner / 2 + 10

    # the driver's state beside the driver monitoring icon (the icon is drawn by augmented_road_view)
    tx = x0 + 150
    self._label("DRIVER", tx, y0 + 62, 20)
    if dm_warning:
      state, c = "Distracted", ORANGE
    elif dm_active:
      state, c = "Attentive", GREEN
    else:
      state, c = "Standby", GREY
    self._text(self._bold, state, tx, y0 + 90, 34, c)

    # the lead car
    self._divider(p, y0 + 180)
    y = y0 + 204
    self._label("LEAD VEHICLE", x0, y, 22)
    personality = self._personality(sm)
    # the follow distance, Honda style: aggressive 1 bar, standard 2, relaxed 3
    honda_distance_icon(x0 + inner - 24, y - 12, personality + 1, 1.0, GREEN, rl.Color(255, 255, 255, 50))
    lead = sm['radarState'].leadOne
    present = bool(lead.present)
    metric = ui_state.is_metric
    speed_conv = CV.MS_TO_KPH if metric else CV.MS_TO_MPH
    speed_unit = "km/h" if metric else "mph"
    if present:
      d = float(lead.dRel)
      dist = f"{round(d)}" if metric else f"{round(d * 3.28084)}"
      dcol = RED if d < 5 else ORANGE if d < 15 else WHITE
    else:
      dist, dcol = NA, DIM
    w = self._text(self._bold, dist, x0, y + 40, 84, dcol)
    if present:
      self._text(self._semi, "M" if metric else "FT", x0 + w + 10, y + 40 + 84 - 40, 30, LABEL, 2)
    y += 150
    lead_speed = f"{round(max(0.0, float(lead.vLead)) * speed_conv)}" if present else NA
    v_rel = float(lead.vRel) if present else 0.0
    closing = f"{round(v_rel * speed_conv):+d}".replace("+0", "0") if present else NA
    ccol = RED if v_rel < -4.4704 else ORANGE if v_rel < -0.3 else WHITE
    self._cell(x0, y, "LEAD SPEED", lead_speed, speed_unit)
    self._cell(col2, y, "CLOSING", closing, speed_unit, ccol)

    self._divider(p, y0 + 440)
    if not self._draw_side_cam(p, "right"):
      self._draw_steering(x0, col2, y0, sm)

    # the comma itself
    self._divider(p, y0 + 686)
    y = y0 + 710
    temp, free, tcol = self._device(sm)
    self._cell(x0, y, "DEVICE", temp, "°C" if metric else "°F", tcol)
    self._cell(col2, y, "FREE SPACE", free, "%")
    # (the blind-spot camera's REC / SD shows in the top bar)

    self._draw_follow(p, sm)

  @staticmethod
  def _device(sm) -> tuple[str, str, rl.Color]:
    """The comma's (temperature, free space %, the temperature's color)."""
    try:
      if sm.seen['deviceState']:
        ds = sm['deviceState']
        t = float(ds.maxTempC)
        temp = f"{round(t if ui_state.is_metric else t * 9 / 5 + 32)}"
        return temp, f"{round(float(ds.freeSpacePercent))}", RED if t >= 80 else ORANGE if t >= 70 else WHITE
    except Exception:
      pass
    return NA, NA, WHITE

  def _draw_side_cam(self, p: rl.Rectangle, side: str) -> bool:
    """That side camera's picture in panel `p`. False if there's none to show."""
    view = self._side_cams[0 if side == "left" else 1]
    if view is None or self._side_cam_failed:
      return False
    try:
      view.draw_inside(rl.Rectangle(p.x + SIDE_CAM_X, p.y + SIDE_CAM_Y, *SIDE_CAM_SIZE))
    except Exception:
      cloudlog.exception("the dashboard's side camera failed, the usual numbers instead")
      self._side_cam_failed = True
      return False
    self._side_cams_drawn.add(side)
    return True

  def _draw_steering(self, x0: float, col2: float, y0: float, sm) -> None:
    y = y0 + 464
    self._label("STEERING", x0, y, 22)
    cs = sm['carState']
    angle = f"{float(cs.steeringAngleDeg):.1f}"
    desired, lat = self._steer_values(sm)
    torque = NA
    try:
      if sm['carControl'].latActive:
        torque = f"{round(abs(float(sm['carOutput'].actuatorsOutput.torque)) * 100)}"
    except Exception:
      pass
    y += 44
    self._cell(x0, y, "ANGLE", angle, "°")
    self._cell(col2, y, "DESIRED", desired[0], desired[1])
    self._cell(x0, y + 96, "LAT ACCEL", lat[0], lat[1])
    self._cell(col2, y + 96, "TORQUE", torque, "%")

  def _draw_follow(self, p: rl.Rectangle, sm) -> None:
    """FOLLOW DISTANCE: a tile per bar with its gap as a percent of stock; the bar you're on lit green."""
    x0, y0, inner = p.x + PAD, p.y, p.width - 2 * PAD
    now = time.monotonic()
    if now >= self._next_follow_read or now - self._follow_flash[1] < 0.3:
      self._next_follow_read = now + 1.0
      self._follow_values = [follow_pct(ui_state.params, k) for k in FOLLOW_KEYS]
    self._divider(p, y0 + FOLLOW_Y - 16)
    self._label("FOLLOW DISTANCE", x0, y0 + FOLLOW_Y, 22)
    personality = self._personality(sm)
    w = (inner - 2 * FOLLOW_GAP) / 3
    for i in range(3):
      t = rl.Rectangle(x0 + i * (w + FOLLOW_GAP), y0 + FOLLOW_Y + 34, w, FOLLOW_H)
      on = i == personality
      flash = max(0.0, 1.0 - (now - self._follow_flash[1]) / FOLLOW_FLASH_S) if self._follow_flash[0] == i else 0.0
      rn = _roundness(t.width, t.height, 22)
      rl.draw_rectangle_rounded(t, rn, 12, fade(GREEN, 0.16 + 0.3 * flash) if on or flash else rl.Color(255, 255, 255, 14))
      rl.draw_rectangle_rounded_lines_ex(t, rn, 12, 2, fade(GREEN, 0.75) if on else rl.Color(255, 255, 255, 34))
      # the Honda-style icon: the car ahead and 1, 2 or 3 bars, centred at the top
      honda_distance_icon(t.x + t.width / 2, t.y + 12, i + 1, 0.9, GREEN if on else WHITE, fade(WHITE, 0.18))
      # the percent closer: dimmer at 0 (stock)
      pct = self._follow_values[i]
      num = str(pct)
      nw, uw = self._width(self._bold, num, 38), self._width(self._semi, "%", 22)
      vx = t.x + (t.width - nw - 3 - uw) / 2
      vcol = WHITE if pct > FOLLOW_MIN else fade(WHITE, 0.6)
      self._text(self._bold, num, vx, t.y + 56, 38, vcol)
      self._text(self._semi, "%", vx + nw + 3, t.y + 68, 22, LABEL)

  @staticmethod
  def _personality(sm) -> int:
    try:
      if ui_state.started and sm.valid['selfdriveState']:
        return int(sm['selfdriveState'].personality.raw)
    except Exception:
      pass
    try:
      return int(ui_state.personality_param)
    except Exception:
      return 1

  def _steer_values(self, sm) -> tuple[tuple[str, str], tuple[str, str]]:
    """(desired, lateral accel) as (value, unit), from sunnypilot's developer UI values."""
    desired, lat = (NA, ""), (NA, "")
    try:
      if self._elements is None:
        from openpilot.selfdrive.ui.sunnypilot.onroad.developer_ui import elements as e
        self._elements = (e.DesiredSteeringAngleElement(), e.DesiredLateralAccelElement(),
                          e.DesiredSteeringPIDElement(), e.ActualLateralAccelElement())
      ang, des_la, pid, act_la = self._elements
      which = sm['controlsState'].lateralControlState.which()
      el = {'angleState': ang, 'torqueState': des_la, 'pidState': pid}.get(which)
      if el is not None:
        u = el.update(sm, ui_state.is_metric)
        desired = (u.value if u.value not in ("", "-") else NA, u.unit)
      u = act_la.update(sm, ui_state.is_metric)
      lat = (u.value if u.value not in ("", "-") else NA, "")
    except Exception:
      pass
    return desired, lat

  # ---------- top bar ----------
  def _draw_top(self, b: rl.Rectangle, hud, sm) -> None:
    glass(b, b.height / 2)
    cy = b.y + b.height / 2
    t = rl.Rectangle(b.x + 14, b.y + 12, 150, b.height - 24)
    rl.draw_rectangle_rounded(t, 1.0, 12, rl.Color(255, 255, 255, 14))
    rl.draw_rectangle_rounded_lines_ex(t, 1.0, 12, 2, fade(WHITE, 0.35))
    vw = self._width(self._bold, self.view_button, 32)
    self._text(self._bold, self.view_button, t.x + (t.width - vw) / 2, cy - 20, 32, WHITE)
    x = t.x + t.width + 26
    if self.nav.on:
      self.nav.draw_button(rl.Rectangle(t.x + t.width + 16, t.y, t.width, t.height))
      x += t.width + 16
    rn = getattr(hud, 'road_name_renderer', None)
    road = (rn.road_name if rn is not None else "") or ""
    right_x = b.x + b.width - 40

    # right side, drawn right to left: REC/SD, network + upload, time
    if self._rec:
      tag = "SD" if self._rec_to_card else "REC"
      tw = self._width(self._semi, tag, 30)
      right_x -= tw
      self._text(self._semi, tag, right_x, cy - 17, 30, WHITE)
      right_x -= 22
      blink = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(time.monotonic() * 4))
      rl.draw_circle_v(rl.Vector2(right_x, cy), 10, fade(RED, blink))
      right_x -= 40
    if self._uploading:
      ax = right_x - 10
      triangle(rl.Vector2(ax, cy - 18), rl.Vector2(ax - 11, cy - 4), rl.Vector2(ax + 11, cy - 4), GREEN)
      rl.draw_rectangle_rec(rl.Rectangle(ax - 4, cy - 5, 8, 20), GREEN)
      right_x -= 34
    right_x = self._draw_network(right_x, cy, sm) - 30
    now = gps_clock.now(TZ)
    if now is not None:
      half = "AM" if now.hour < 12 else "PM"
      hw = self._width(self._semi, half, 28)
      right_x -= hw
      self._text(self._semi, half, right_x, cy - 15, 28, LABEL)
      digits = f"{now.hour % 12 or 12}:{now.minute:02d}"
      dw = self._width(self._semi, digits, 36)
      right_x -= dw + 10
      self._text(self._semi, digits, right_x, cy - 19, 36, WHITE)

    # the next turn on the left, or the road name cut to the room left
    if self.nav.draw_line(x, cy, right_x - 30 - x):
      return
    if road:
      room = right_x - 40 - x
      size = 42
      while size > 26 and self._width(self._bold, road, size) > room:
        size -= 2
      while road and self._width(self._bold, road, size) > room:
        road = road[:-2] + "…" if len(road) > 2 else ""
      self._text(self._bold, road, x, cy - size * 0.55, size, WHITE)

  def _draw_network(self, right: float, cy: float, sm) -> float:
    """Wi-Fi arcs or the cell type ending at `right`; returns where it starts."""
    try:
      from openpilot.selfdrive.ui.mici.onroad.net_badge import network
      kind, arcs = network(sm)
    except Exception:
      return right
    if kind == 'wifi':
      cx = right - 22
      base = rl.Vector2(cx, cy + 14)
      rl.draw_circle_v(base, 5, WHITE)
      for i in range(3):
        rad = 13 + i * 10
        rl.draw_ring(base, rad, rad + 4.5, -135, -45, 20, WHITE if i < arcs else DIM)
      return right - 46
    if kind != 'none':
      w = self._width(self._semi, kind, 28)
      self._text(self._semi, kind, right - w, cy - 15, 28, WHITE)
      return right - w
    return right

  # ---------- bottom bar ----------
  def _draw_bottom(self, b: rl.Rectangle, sm) -> None:
    glass(b, b.height / 2)
    cs = sm['carState']
    cy = b.y + b.height / 2
    blink_on = (time.monotonic() % 0.8) < 0.5
    for side, on in ((-1, bool(cs.leftBlinker)), (1, bool(cs.rightBlinker))):
      cx = b.x + 70 if side < 0 else b.x + b.width - 70
      lit = on and blink_on
      rl.draw_circle_v(rl.Vector2(cx, cy), 40, GREEN_SOFT if on else rl.Color(255, 255, 255, 12))
      self._arrow(cx, cy, side, GREEN if lit else (fade(GREEN, 0.45) if on else DIM))

    status = ui_state.status
    if status == UIStatus.ENGAGED:
      text, c = "OPENPILOT ENGAGED", GREEN
    elif status == UIStatus.OVERRIDE:
      text, c = "DRIVER OVERRIDE", GREY
    else:
      text, c = "OPENPILOT READY", WHITE
    try:
      if ui_state.status == UIStatus.DISENGAGED and not sm['selfdriveState'].engageable:
        text, c = "OPENPILOT UNAVAILABLE", ORANGE
    except Exception:
      pass
    size = 34
    tw = self._width(self._bold, text, size, 2)
    mid = b.x + b.width / 2
    top = cy - 36
    rl.draw_circle_v(rl.Vector2(mid - tw / 2 - 24, top + size / 2 + 1), 10, c)
    self._text(self._bold, text, mid - tw / 2 + 6, top, size, WHITE, 2)
    sub = f"{PERSONALITY.get(self._personality(sm), 'STANDARD')} FOLLOW"
    try:
      if sm['carControl'].latActive:
        sub += " · STEERING"
    except Exception:
      pass
    sw = self._width(self._semi, sub, 24, 3)
    self._text(self._semi, sub, mid - sw / 2, top + 46, 24, LABEL, 3)

  @staticmethod
  def _arrow(cx: float, cy: float, side: int, color: rl.Color) -> None:
    """A turn signal arrow pointing left (side -1) or right (1)."""
    tip = rl.Vector2(cx + 24 * side, cy)
    a = rl.Vector2(cx + 2 * side, cy - 20)
    c = rl.Vector2(cx + 2 * side, cy + 20)
    if side < 0:
      triangle(tip, c, a, color)
    else:
      triangle(tip, a, c, color)
    rl.draw_rectangle_rec(rl.Rectangle(cx - 20 if side > 0 else cx - 4, cy - 8, 24, 16), color)  # the shaft, into the head

  # ---------- blind spots ----------
  def _draw_blindspots(self, r: rl.Rectangle, sm) -> None:
    cs = sm['carState']
    pulse = 0.6 + 0.4 * (0.5 + 0.5 * math.sin(time.monotonic() * 6))
    for side, on in ((-1, bool(getattr(cs, 'leftBlindspot', False))), (1, bool(getattr(cs, 'rightBlindspot', False)))):
      if not on:
        continue
      x = r.x + 4 if side < 0 else r.x + r.width - 16
      h = r.height * 0.42
      y = r.y + (r.height - h) / 2
      glow = rl.Rectangle(x - 10, y - 20, 32, h + 40)
      rl.draw_rectangle_rounded(glow, 1.0, 12, fade(ORANGE, 0.25 * pulse))
      rl.draw_rectangle_rounded(rl.Rectangle(x, y, 12, h), 1.0, 12, fade(ORANGE, pulse))
