"""The comma four's car dashboard screen (the ClusterUI setting), over the top view and Sunset Drive: the comma 3X's
(onroad/cluster_ui.py) cut down to what can be read at a glance on 536x240.

  - left panel: the speed, MAX (the set speed; purple with a padlock and the locked speed while a speed lock is on), the
    gear and the speed limit sign
  - right panel: the time, the car ahead (orange while we close in on it), the follow distance bars and how much closer
    than stock that bar follows. A tap on it shows the second page (steering, altitude, heading, free space, temperature)
    and the road's name at the top; another tap goes back
  - the line along the top: openpilot's state
  - the brake bar along the bottom (brake_bar.py) with its percentage riding on the red marker, as on the comma 3X
  - low fuel, a hot comma, a weak car battery and a lost connection show at the top only while there's a problem
Every value is read on its own and shows "--" when it isn't there. Any error puts the usual screen back
(augmented_road_view.py)."""
import time
from zoneinfo import ZoneInfo

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.car import speed_lock
from openpilot.selfdrive.ui.gps_clock import gps_clock
from openpilot.selfdrive.ui.mici.onroad.battery_badge import WEAK_V, battery_volts
from openpilot.selfdrive.ui.mici.onroad.brake_bar import BOTTOM_GAP, HEIGHT
from openpilot.selfdrive.ui.mici.onroad.net_badge import network
from openpilot.selfdrive.ui.mici.onroad.temp_badge import HOT_C
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

TZ = ZoneInfo("America/Los_Angeles")

# layout (px on the 536x240 screen)
LEFT, RIGHT = (8, 8, 128, 211), (436, 8, 92, 211)  # the panels: x, y, width, height
MID_X, MID_W = 144, 284  # between the panels
CAM_X = 136  # a side camera's picture fills everything right of the left panel
SCENE_SHIFT = (MID_X + MID_W / 2) - 536 / 2  # the road's middle is the middle between the panels
MID_H = 222  # above the brake bar
BADGE_RIGHT = 172  # the scene's stop sign badge, from scene_rect's right edge: left of the right panel
TOP_VIEW_CAMERA = (0.56, 6.3, 7.7)  # the top view closer in (center_y, height, back): our car about 1.5 times as big
TEXT_MID = 0.5  # where the middle of the digits is in a line of text, of its height
NOTE_Y, NOTE_Y_TOP_VIEW = 40, 198  # the warnings: in the sky, or behind our car where the top view has none

WHITE, DIM = rl.Color(255, 255, 255, 255), rl.Color(255, 255, 255, 150)
OFF = rl.Color(255, 255, 255, 60)
GLASS = rl.Color(10, 13, 18, 205)
GREEN, GREY = rl.Color(47, 208, 138, 255), rl.Color(150, 158, 170, 255)
PURPLE, AMBER = rl.Color(186, 120, 255, 255), rl.Color(255, 178, 40, 255)
INK, RED = rl.Color(20, 20, 20, 255), rl.Color(255, 70, 60, 255)

GEARS = {'park': 'P', 'reverse': 'R', 'neutral': 'N', 'drive': 'D', 'low': 'L', 'sport': 'S'}
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
NA = "--"
LOW_FUEL = 0.12
CLOSING = 0.5  # m/s: closing in on the car ahead faster than this shows it in orange
OFFLINE_AFTER_S, OFFLINE_SHOW_S = 20.0, 10.0  # no connection for this long: say so, but not for the whole drive
BRAKE_FELT = 0.15  # the brake % only once you'd feel it (augmented_road_view.py)
BRAKE_SIZE = 20  # px: small enough to stay off the speed limit sign and the follow distance percent
FOLLOW_KEYS = ("FollowCloser1Bar", "FollowCloser2Bar", "FollowCloser3Bar")
PARAM_S, LOCK_S = 1.0, 0.2  # s between looks at the settings and at the speed lock


def brake_pill(frac: float, text_w: float, text_h: float, width: float, height: float) -> tuple[float, float, float, float]:
  """Where the brake % goes (x, y, w, h): on the brake bar, centred on its red marker, kept on the screen."""
  w, h = text_w + 12, text_h + 2
  mid = height - BOTTOM_GAP - HEIGHT / 2
  return min(max(width * frac - w / 2, 2), width - w - 2), min(mid - h / 2, height - h - 1), w, h


def lead_text(present: bool, d_rel: float, v_rel: float, metric: bool) -> tuple[str, str, bool]:
  """(distance, what's under it, closing in on it)."""
  if not present:
    return NA, "clear", False
  return str(round(d_rel if metric else d_rel * CV.METER_TO_FOOT)), "m ahead" if metric else "ft ahead", v_rel < -CLOSING


class Offline:
  """Says there's no connection: after OFFLINE_AFTER_S without one, for OFFLINE_SHOW_S."""
  def __init__(self):
    self._since: float | None = None

  def update(self, offline: bool, now: float) -> bool:
    if not offline:
      self._since = None
      return False
    if self._since is None:
      self._since = now
    return OFFLINE_AFTER_S <= now - self._since < OFFLINE_AFTER_S + OFFLINE_SHOW_S


def warning(max_temp_c: float, volts: float | None, fuel: float, offline: bool) -> str | None:
  """The one problem to show, worst first."""
  if max_temp_c >= HOT_C:
    return "COMMA IS HOT"
  if volts is not None and volts < WEAK_V:
    return "WEAK CAR BATTERY"
  if 0.0 < fuel < LOW_FUEL:
    return "LOW FUEL"
  return "NO CONNECTION" if offline else None


class Dash:
  def __init__(self):
    self._bold, self._semi, self._medium = (gui_app.font(w) for w in (FontWeight.BOLD, FontWeight.SEMI_BOLD, FontWeight.MEDIUM))
    self._watch = speed_lock.HoldWatch()
    self._lock_kph: float | None = None
    self._next_lock = self._next_param = 0.0
    self._closer = [0, 0, 0]
    self._offline = Offline()
    self.page = 0  # of the right panel

  # ---------- where things go ----------
  @staticmethod
  def scene_rect(r: rl.Rectangle) -> rl.Rectangle:
    """For the scene: wider than the screen, so its middle is between the panels."""
    return rl.Rectangle(r.x, r.y, r.width + 2 * SCENE_SHIFT, r.height)

  @staticmethod
  def middle(r: rl.Rectangle) -> rl.Rectangle:
    return rl.Rectangle(r.x + MID_X, r.y, MID_W, MID_H)

  @staticmethod
  def camera_rect(r: rl.Rectangle) -> rl.Rectangle:
    return rl.Rectangle(r.x + CAM_X, r.y, r.width - CAM_X, r.height)

  @staticmethod
  def speed_rect(r: rl.Rectangle) -> rl.Rectangle:
    """A tap here mutes the narrator."""
    return rl.Rectangle(r.x, r.y, LEFT[0] + LEFT[2], 120)

  def tap(self, r: rl.Rectangle, x: float) -> bool:
    """A tap at x: on the right panel it turns the page. True if it was for us."""
    if x < r.x + RIGHT[0]:
      return False
    self.page = 1 - self.page
    return True

  # ---------- drawing ----------
  def _text(self, font, text: str, x: float, y: float, size: float, color: rl.Color, align: float = 0.5) -> None:
    """Text with its digits' middle at y; x is its middle (align 0.5), left (0) or right end (1)."""
    m = measure_text_cached(font, text, size, 0)
    rl.draw_text_ex(font, text, rl.Vector2(x - m.x * align, y - m.y * TEXT_MID), size, 0, color)

  def _fit(self, font, text: str, size: int, room: float) -> int:
    while size > 10 and measure_text_cached(font, text, size, 0).x > room:
      size -= 2
    return size

  @staticmethod
  def _box(x: float, y: float, w: float, h: float, radius: float, color: rl.Color) -> None:
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), min(1.0, 2 * radius / min(w, h)), 10, color)

  def _panel(self, r: rl.Rectangle, p: tuple) -> None:
    self._box(r.x + p[0], r.y + p[1], p[2], p[3], 16, GLASS)

  def _update(self, now: float) -> None:
    if now >= self._next_lock:
      self._next_lock = now + LOCK_S
      self._lock_kph, _ = self._watch.update()
    if now >= self._next_param:
      self._next_param = now + PARAM_S
      self._closer = [min(100, max(0, int(ui_state.params.get(k, return_default=True) or 0))) for k in FOLLOW_KEYS]

  def render(self, r: rl.Rectangle, hud, side: str | None = None, alert: bool = False) -> None:
    """side: 'LEFT', 'RIGHT' or 'REAR' while that camera's picture fills the rest. alert: one of openpilot's is showing."""
    now, sm = time.monotonic(), ui_state.sm
    self._update(now)
    locked = self._lock_kph is not None and ui_state.status != UIStatus.DISENGAGED
    self._draw_left(r, hud, sm, locked)
    if side is None:
      self._draw_right(r, sm)
    else:
      self._draw_side(r, side)
    color = {UIStatus.DISENGAGED: GREY, UIStatus.OVERRIDE: WHITE}.get(ui_state.status, GREEN)
    end = RIGHT[0] - 14 if side is None else 524
    self._box(r.x + 150, r.y + 3, end - 150, 5, 2.5, color)
    note_y = r.y + (NOTE_Y_TOP_VIEW if ui_state.onroad_style == 2 and side is None else NOTE_Y)

    cx = r.x + MID_X + MID_W / 2 + (0 if side is None else 44)
    fuel = float(sm['carState'].fuelGauge)
    offline = self._offline.update(network(sm)[0] == 'none', now)
    problem = warning(float(sm['deviceState'].maxTempC), battery_volts(sm), fuel / 100 if fuel > 1.0 else fuel, offline)
    if alert:
      return
    if problem is not None:
      self._draw_pill(cx, note_y, problem, AMBER)
    elif self.page == 1 and (road := str(sm['liveMapDataSP'].roadName)):
      self._draw_pill(cx, note_y, road, WHITE)

  def _draw_left(self, r: rl.Rectangle, hud, sm, locked: bool) -> None:
    self._panel(r, LEFT)
    cx = r.x + LEFT[0] + LEFT[2] / 2
    metric = ui_state.is_metric
    speed = str(round(hud.speed))
    self._text(self._bold, speed, cx, r.y + 62, self._fit(self._bold, speed, 88, LEFT[2] - 14), PURPLE if locked else WHITE)
    self._text(self._medium, "km/h" if metric else "mph", cx, r.y + 107, 18, DIM)
    if hud.voice_muted:
      hud._draw_speaker(r.x + 18, r.y + 94)

    # the set speed, or the locked one
    kph = self._lock_kph if locked else hud.set_speed if hud.is_cruise_set else None
    value = NA if kph is None else str(round(kph if metric else kph * CV.KPH_TO_MPH))
    color = PURPLE if locked else GREEN if ui_state.status not in (UIStatus.DISENGAGED, UIStatus.LAT_ONLY) and kph is not None else GREY
    x, y, w, h = r.x + 18, r.y + 124, 108, 38
    self._box(x, y, w, h, 12, rl.Color(color.r, color.g, color.b, 60))
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x + 2, y + 2, w - 4, h - 4), 0.6, 10, 2, color)
    if locked:
      rl.draw_ring(rl.Vector2(x + 20, y + 16), 4.0, 7.0, 180, 360, 16, color)  # the padlock
      for side in (-7, 4):
        rl.draw_rectangle_rec(rl.Rectangle(x + 20 + side, y + 15, 3, 4), color)
      self._box(x + 11, y + 18, 18, 13, 3, color)
      self._text(self._bold, value, x + 70, y + h / 2, 30, WHITE)
    else:
      self._text(self._semi, "MAX", x + 9, y + h / 2, 18, color, 0)
      self._text(self._bold, value, x + 77, y + h / 2, self._fit(self._bold, value, 30, 48), WHITE)

    self._text(self._bold, GEARS.get(str(sm['carState'].gearShifter), NA), r.x + 38, r.y + 191, 36, WHITE)
    res = sm['longitudinalPlanSP'].speedLimit.resolver
    limit = res.speedLimit if res.speedLimitValid else res.speedLimitLast if res.speedLimitLastValid else 0.0
    if limit > 0:
      x, y = r.x + 78, r.y + 169
      self._box(x, y, 38, 44, 5, WHITE)
      rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x + 3, y + 3, 32, 38), 0.15, 8, 1.5, INK)
      self._text(self._bold, "LIMIT", x + 19, y + 11, 9, INK)
      text = str(round(limit * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH)))
      self._text(self._bold, text, x + 19, y + 27, self._fit(self._bold, text, 23, 29), INK)

  def _draw_right(self, r: rl.Rectangle, sm) -> None:
    self._panel(r, RIGHT)
    cx = r.x + RIGHT[0] + RIGHT[2] / 2
    clock = gps_clock.now(TZ)
    if clock is not None:
      self._text(self._semi, f"{clock.hour % 12 or 12}:{clock.minute:02d}", cx, r.y + 25, 22, WHITE)
    if self.page == 1:
      self._draw_details(r, sm)
      return
    lead = sm['radarState'].leadOne
    dist, under, closing = lead_text(lead.present, lead.dRel, lead.vRel, ui_state.is_metric)
    self._text(self._bold, dist, cx, r.y + 72, self._fit(self._bold, dist, 42, RIGHT[2] - 12), AMBER if closing else WHITE if lead.present else DIM)
    self._text(self._medium, under, cx, r.y + 101, 17, DIM)
    personality = min(2, max(0, int(sm['selfdriveState'].personality.raw)))
    for i in range(3):  # the bars on the car's own display, the nearest lit first
      w = 34 + 14 * i
      self._box(cx - w / 2, r.y + 176 - 17 * i, w, 10, 4, GREEN if i <= personality else OFF)
    self._text(self._bold, f"{self._closer[personality]}%", cx, r.y + 203, 21, WHITE)

  def _draw_details(self, r: rl.Rectangle, sm) -> None:
    cs, ds, metric = sm['carState'], sm['deviceState'], ui_state.is_metric
    alt = head = NA
    for name in ('gpsLocationExternal', 'gpsLocation'):
      if sm.valid[name] and sm[name].hasFix:
        alt = f"{round(sm[name].altitude * (1 if metric else CV.METER_TO_FOOT))}"
        head = COMPASS[int((sm[name].bearingDeg % 360 + 22.5) // 45) % 8]
        break
    temp = ds.maxTempC
    rows = (("WHEEL", f"{round(cs.steeringAngleDeg)}°"), ("ALT", alt), ("HEAD", head), ("FREE", f"{round(ds.freeSpacePercent)}%"),
            ("TEMP", f"{round(temp)}°"))
    for i, (label, value) in enumerate(rows):
      y = r.y + 56 + 34 * i
      self._text(self._medium, label, r.x + RIGHT[0] + 8, y, 14, DIM, 0)
      room = RIGHT[2] - 20 - measure_text_cached(self._medium, label, 14, 0).x
      self._text(self._bold, value, r.x + RIGHT[0] + RIGHT[2] - 8, y, self._fit(self._bold, value, 20, room), WHITE, 1)

  def _draw_side(self, r: rl.Rectangle, side: str) -> None:
    m = measure_text_cached(self._bold, side, 22, 0)
    arrow = 0 if side == 'REAR' else 34
    right = r.x + 526
    self._box(right - m.x - arrow - 24, r.y + 16, m.x + arrow + 24, 36, 12, GLASS)
    self._text(self._bold, side, right - 12 - (arrow if side == 'RIGHT' else 0), r.y + 34, 22, WHITE, 1)
    if arrow:
      tip = right - 12 if side == 'RIGHT' else right - m.x - arrow - 12
      back = tip - 22 if side == 'RIGHT' else tip + 22
      points = [rl.Vector2(back, r.y + 22), rl.Vector2(back, r.y + 46), rl.Vector2(tip, r.y + 34)]
      rl.draw_triangle_fan(points if side == 'RIGHT' else points[::-1], 3, GREEN)  # counterclockwise, or it isn't drawn

  def render_brake_percent(self, r: rl.Rectangle, frac: float) -> None:
    """The brake % riding on the brake bar, as on the comma 3X: the bar's own value. Drawn after the bar."""
    if frac < BRAKE_FELT:
      return
    stops = ((255, 205, 105), (255, 145, 0), (255, 45, 20), (255, 0, 35))
    q = min(1.0, frac) * 3
    i = min(int(q), 2)
    color = rl.Color(*(int(a + (b - a) * (q - i)) for a, b in zip(stops[i], stops[i + 1], strict=True)), 255)
    text = f"{round(frac * 100)}%"
    m = measure_text_cached(self._bold, text, BRAKE_SIZE, 0)
    x, y, w, h = brake_pill(frac, m.x, m.y, r.width, r.height)
    box = rl.Rectangle(r.x + x, r.y + y, w, h)
    rl.draw_rectangle_rounded(box, 0.5, 10, rl.Color(0, 0, 0, 235))
    rl.draw_rectangle_rounded_lines_ex(box, 0.5, 10, 1.0, color)
    self._text(self._bold, text, box.x + w / 2, box.y + h / 2, BRAKE_SIZE, color)

  def _draw_pill(self, cx: float, cy: float, text: str, color: rl.Color) -> None:
    size = self._fit(self._bold, text, 20, MID_W - 36)
    w = measure_text_cached(self._bold, text, size, 0).x + 28
    self._box(cx - w / 2, cy - 16, w, 32, 14, rl.Color(10, 13, 18, 225))
    self._text(self._bold, text, cx, cy, size, color)
