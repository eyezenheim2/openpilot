"""Cam View (OnroadStyle 5, comma 3X): the two USB side cameras large at the top with the speed between them, and under
them the road with openpilot's path between the buttons.

  - the side cameras are shown as they film (blindspotd.py), so our own car is at the outer edge of each picture, where
    most of it is cut off (CUT)
  - a side without a camera shows the lead car graph (our speed and the lead car's over the last 30 s), or with a route its
    map and next turn (nav_panel.py; with both cameras the next turn is on the road). The destination button is on the road;
    with no camera at
    all the other side shows the gear and pedals. A camera that worked on this drive and stopped says so instead
  - the road has openpilot's state (ENGAGED ...) in its corner, with the comma's temperature after it and the name of the driving model along its bottom
  - under Speed Lock the camera offset, with - and +
  - tapping a side camera shows it full screen for a while; tapping the road shows the car dashboard (cluster_ui.py) for a
    while, or until its CAMS button is tapped; VIEW goes to the next onroad view. The buttons and FOLLOW DISTANCE tiles work as on the dashboard,
    and holding a button shows it bigger
  - on the right camera's picture, over our own door, BLIND SPOT turns its "Car on your right." warning on or off
    (SideCarWarning, dashcam/sided.py: at night only). Without that picture there's no button: the warning needs the camera
  - a tap between the side cameras opens the menu, as a tap does on the other views
"""
import time
from collections import deque

import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.onroad.cluster_ui import ClusterUI, FOLLOW_FLASH_S, FOLLOW_KEYS, FOLLOW_MIN, GREEN, GREY, LABEL, \
  DIM, NA, ORANGE, PURPLE, RED, WHITE, _roundness, fade, follow_pct, honda_distance_icon
from openpilot.selfdrive.ui.onroad.hud_renderer import LOCK_PURPLE, speed_lock_level
from openpilot.selfdrive.ui.onroad.panel_buttons import BASE_H, BUTTONS, MESSAGE_S, OFFSET, TOUCH, PanelButtons, draw_button
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus

GAP = 16.0  # between everything, and to the border
SIDE_W, TOP_H = 819.0, 590.0  # each side camera
ROAD_W = 1000.0
VIEW_W = 130.0  # the VIEW button
NAV_BUTTON_W, NAV_BUTTON_H = 170.0, 76.0  # the destination button
ROWS = 3  # rows of buttons beside the road
DM_ROOM = 170.0  # the driver monitoring icon at the road's top right
CUT = 0.22  # how much of a side picture's width is cut off at the outer edge: our own car
ROAD_HORIZON = 0.40  # how far down the road picture the horizon sits
STALE_S = 0.5  # a side picture older than this isn't shown: a frozen one looks like an empty lane
RESUME_S = 1.5  # after a camera filled the screen the other one's picture needs a moment: no warning yet
NEW_DRIVE_S = 5.0  # not drawn for this long: which cameras worked is forgotten
MODEL_EVERY_S = 2.0  # how often the driving model's name is looked up
SIDES = ("left", "right")
WARN, WARN_NAME = "SideCarWarning", "BLIND SPOT"
WARN_W, WARN_H = 210.0, 84.0  # its button, on the right camera's picture

BACK = rl.Color(10, 12, 16, 255)
BOX = rl.Color(20, 23, 29, 255)
GRID = rl.Color(255, 255, 255, 28)
TAG = rl.Color(12, 14, 18, 215)
WARN_BACK = rl.Color(38, 29, 10, 255)


def driving_model() -> str:
  """The name of the model that drives now, without its date ("" if it can't be told). While the big model isn't running
  (no power, still loading) that's the small one picked in the settings."""
  from openpilot.selfdrive.ui.sunnypilot.model_info import carrying_model, default_model_name, get_selected_bundle
  name = carrying_model()[2]
  if not name:
    small = get_selected_bundle(ui_state.params, "qcom")
    name = small.displayName if small else default_model_name("qcom")
  return name.split(" (")[0].strip()


class LeadTrack:
  """Our speed and the lead car's over the last SPAN seconds (m/s; None without a lead car)."""
  SPAN, EVERY = 30.0, 0.2
  SMOOTH = 0.6  # s: the radar / model speed of the lead car jumps around, its line is the average over this long
  JUMP = 8.0  # m/s between two samples: another car, so the line breaks

  def __init__(self):
    self.points: deque[tuple[float, float, float | None]] = deque()
    self._recent: deque[tuple[float, float]] = deque()

  def add(self, now: float, v_ego: float, v_lead: float | None) -> None:
    if self.points and not 0 <= now - self.points[-1][0] <= 2.0:  # a new drive, or the screen slept
      self.points.clear()
      self._recent.clear()
    if v_lead is None or (self._recent and abs(v_lead - self._recent[-1][1]) > self.JUMP):
      if self._recent and self.points and self.points[-1][2] is not None:
        self.points.append((now, v_ego, None))
      self._recent.clear()
    if v_lead is not None:
      self._recent.append((now, max(0.0, v_lead)))
      while now - self._recent[0][0] > self.SMOOTH:
        self._recent.popleft()
    if not self.points or now - self.points[-1][0] >= self.EVERY - 0.01:
      self.points.append((now, v_ego, sum(v for _, v in self._recent) / len(self._recent) if self._recent else None))
    while now - self.points[0][0] > self.SPAN:
      self.points.popleft()

  def limits(self, conv: float, step: int = 10) -> tuple[int, int]:
    """The graph's bottom and top speed: whole steps around every point, at least two steps apart."""
    vs = [v * conv for p in self.points for v in p[1:] if v is not None] or [0.0]
    lo, hi = int(max(0.0, min(vs)) // step) * step, int(-(-max(vs) // step)) * step
    if hi - lo < 2 * step:
      lo = max(0, lo - step)
      hi = max(hi, lo + 2 * step)
    return lo, hi


class CamButtons(PanelButtons):
  def __init__(self):
    super().__init__()
    self.values[WARN] = False
    self._held_until[WARN] = 0.0
    self.warn_shown = False  # set by CamView: the right camera has a picture

  @staticmethod
  def warn_rect(p: rl.Rectangle) -> rl.Rectangle:
    """In the top right corner of the right camera's picture: our own door, no road."""
    box = CamView.side_rect(p, "right")
    return rl.Rectangle(box.x + box.width - WARN_W - 14, box.y + 14, WARN_W, WARN_H)

  def state(self, key: str) -> tuple[bool, str, str]:
    if key == WARN:
      on = self.values[WARN]
      return on, "ON AT NIGHT" if on else "OFF", ""
    return super().state(key)

  def hit(self, x: float, y: float, p: rl.Rectangle, pad: float) -> str | None:
    if self.warn_shown and not self._failed:
      r = self.warn_rect(p)
      if r.x - TOUCH <= x <= r.x + r.width + TOUCH and r.y - TOUCH <= y <= r.y + r.height + TOUCH:
        return WARN
    return super().hit(x, y, p, pad)

  def tap(self, now: float, x: float, y: float, p: rl.Rectangle, pad: float) -> bool:
    warn = self.hit(x, y, p, pad) == WARN
    done = super().tap(now, x, y, p, pad)
    if warn and self.values[WARN]:
      self._message, self._message_until = "NIGHT ONLY. CHECK YOUR MIRROR", now + MESSAGE_S
    return done

  def draw_one(self, r: rl.Rectangle, key: str, scale: float, big: bool | None = None) -> None:
    if key != WARN:
      super().draw_one(r, key, scale, big)
      return
    if not big and scale <= 1.2:
      rl.draw_rectangle_rounded(r, 0.4, 12, TAG)  # readable over the picture
    draw_button(r, WARN_NAME, *self.state(WARN), scale=scale, big=big)

  @staticmethod
  def rects(p: rl.Rectangle, pad: float) -> list[rl.Rectangle]:
    """Blendful and Speed Lock left of the road, the two boosts right of it (`p`: the whole view)."""
    rows = [CamView.row(p, side, i) for side in SIDES for i in range(2)]
    return rows

  @staticmethod
  def offset_rect(p: rl.Rectangle, pad: float) -> rl.Rectangle:
    """Under Speed Lock, beside VIEW."""
    row = CamView.row(p, "left", 2)
    return rl.Rectangle(row.x, row.y, row.width - VIEW_W - GAP, row.height)

  def draw_held(self, key: str, r: rl.Rectangle) -> None:
    """The held button big, over the side camera above it: clear of the finger, the speed and the road."""
    i = 0 if key == OFFSET else 2 if key == WARN else [k for k, _ in BUTTONS].index(key)  # WARN: on its own camera
    box = CamView.side_rect(r, SIDES[i // 2])
    w, h = box.width - 40, 340.0
    self.draw_one(rl.Rectangle(box.x + 20, box.y + box.height - h - 20, w, h), key, h / BASE_H)

  def render(self, now: float, p: rl.Rectangle, pad: float) -> None:
    if self._failed:
      return
    try:
      self._read(now)
      for (key, _), r in zip(BUTTONS, self.rects(p, pad), strict=True):
        self.draw_one(r, key, r.height / BASE_H, big=False)
      r = self.offset_rect(p, pad)
      self.draw_one(r, OFFSET, r.height / BASE_H, big=False)
      if self.warn_shown:
        self.draw_one(self.warn_rect(p), WARN, WARN_H / BASE_H, big=False)
    except Exception:
      cloudlog.exception("Cam View's buttons failed, it goes on without them")
      self._failed = True


class CamView(ClusterUI):
  def __init__(self):
    super().__init__()
    self.buttons = CamButtons()
    self.track = LeadTrack()
    self._worked = dict.fromkeys(SIDES, False)  # had a picture on this drive
    self._resume_until = 0.0
    self._drawn_at = -1e9
    self._model, self._next_model = "", 0.0

  # ---------- layout (r: the view inside the border) ----------
  @staticmethod
  def side_rect(r: rl.Rectangle, side: str) -> rl.Rectangle:
    return rl.Rectangle(r.x + GAP if side == "left" else r.x + r.width - GAP - SIDE_W, r.y + GAP, SIDE_W, TOP_H)

  @staticmethod
  def road_rect(r: rl.Rectangle) -> rl.Rectangle:
    y = r.y + 2 * GAP + TOP_H
    return rl.Rectangle(r.x + (r.width - ROAD_W) / 2, y, ROAD_W, r.y + r.height - GAP - y)

  @classmethod
  def row(cls, r: rl.Rectangle, side: str, i: int) -> rl.Rectangle:
    """The i-th of the three rows beside the road."""
    road = cls.road_rect(r)
    h = (road.height - (ROWS - 1) * GAP) / ROWS
    w = road.x - r.x - 2 * GAP
    return rl.Rectangle(r.x + GAP if side == "left" else road.x + road.width + GAP, road.y + i * (h + GAP), w, h)

  @classmethod
  def view_rect(cls, r: rl.Rectangle) -> rl.Rectangle:
    row = cls.row(r, "left", 2)
    return rl.Rectangle(row.x + row.width - VIEW_W, row.y, VIEW_W, row.height)

  @classmethod
  def follow_rects(cls, r: rl.Rectangle) -> list[rl.Rectangle]:
    row = cls.row(r, "right", 2)
    w = (row.width - 2 * GAP) / 3
    return [rl.Rectangle(row.x + i * (w + GAP), row.y + 32, w, row.height - 32) for i in range(3)]

  @classmethod
  def side_cam_rect(cls, r: rl.Rectangle, side: str) -> rl.Rectangle:
    return cls.side_rect(r, side)

  @classmethod
  def nav_button_rect(cls, r: rl.Rectangle) -> rl.Rectangle:
    """The destination button, in the road's bottom left corner."""
    road = cls.road_rect(r)
    return rl.Rectangle(road.x + 14, road.y + road.height - NAV_BUTTON_H - 14, NAV_BUTTON_W, NAV_BUTTON_H)

  @classmethod
  def dm_position(cls, r: rl.Rectangle, dm_size: float) -> tuple[float, float]:
    road = cls.road_rect(r)
    return road.x + road.width - dm_size - 6, road.y + 6

  # ---------- taps ----------
  @staticmethod
  def _in(t: rl.Rectangle, x: float, y: float) -> bool:
    return t.x <= x <= t.x + t.width and t.y <= y <= t.y + t.height

  def button_tap(self, r: rl.Rectangle, x: float, y: float) -> bool:
    return self.panels_shown and self.buttons.tap(time.monotonic(), x, y, r, 0)

  def side_cam_tap(self, r: rl.Rectangle, x: float, y: float) -> str:
    return "" if self.button_hit(r, x, y) else super().side_cam_tap(r, x, y)

  def button_hit(self, r: rl.Rectangle, x: float, y: float) -> str | None:
    return self.buttons.hit(x, y, r, 0) if self.panels_shown else None

  def draw_big_button(self, r: rl.Rectangle, key: str) -> None:
    if self.panels_shown:
      self.buttons.draw_held(key, r)

  def view_tap(self, r: rl.Rectangle, x: float, y: float) -> str:
    """"view" for a tap on VIEW, "road" for one on the road, "" for neither."""
    if self.panels_shown:
      if self._in(self.view_rect(r), x, y):
        return "view"
      if self._in(self.road_rect(r), x, y):
        return "road"
    return ""

  # ---------- render ----------
  def sample(self) -> None:
    """Every drawn frame, also while the dashboard shows: keeps the graph's last 30 s."""
    sm = ui_state.sm
    lead = sm['radarState'].leadOne
    self.track.add(time.monotonic(), float(sm['carState'].vEgo), float(lead.vLead) if lead.present else None)

  def render(self, r: rl.Rectangle, hud, dm_warning: bool, dm_active: bool, camera: bool = False, still=None,
             side_cams=(None, None)) -> None:
    """Everything but the road, which is already drawn in road_rect()."""
    now, sm = time.monotonic(), ui_state.sm
    if camera:
      self._resume_until = now + RESUME_S
      self._drawn_at = now
      super().render(r, hud, dm_warning, dm_active, camera=True)
      return
    self._side_cams, self._side_cams_drawn = side_cams, set()
    parked = str(getattr(sm['carState'], 'gearShifter', '')).lower() == 'park'  # the recorder stops in park: no warning
    if parked or now - self._drawn_at > NEW_DRIVE_S:
      self._worked = dict.fromkeys(SIDES, False)
    self._drawn_at = now
    self.panels_shown = True
    self.nav.update()
    self._nav_map = None
    self.nav.speaker_rect = None  # drawn again with the turn card below, if it shows

    graph = False
    for side in SIDES:
      box = self.side_rect(r, side)
      if self._draw_side_picture(r, box, side):
        self._worked[side] = True
      elif self._worked[side]:
        self._draw_no_picture(box, side, now)
      elif not graph and (side == "left" or self._side_cams[0] is not None or self._worked["left"]):
        if self.nav.draw_card(box):
          self._nav_map = box
        else:
          self._draw_graph(box, sm)
        graph = True
      else:
        self._draw_numbers(box, sm, dm_warning, dm_active)
    self._draw_centre(r, hud, sm)

    road = self.road_rect(r)
    rl.draw_rectangle_lines_ex(road, 2, GRID)
    self._draw_model(road, now)
    self.buttons.warn_shown = "right" in self._side_cams_drawn
    self.buttons.render(now, r, 0)
    self._draw_status(r, sm)
    self._draw_follow(r, sm)
    self._draw_blindspots(r, sm)

  def _draw_model(self, road: rl.Rectangle, now: float) -> None:
    if now >= self._next_model:
      self._next_model = now + MODEL_EVERY_S
      try:
        self._model = driving_model()
      except Exception:
        cloudlog.exception("Cam View couldn't tell which model drives")
        self._model, self._next_model = "", float('inf')
    name = self._model
    if not name:
      return
    room = road.width - (2 * NAV_BUTTON_W + 120 if self.nav.on else 80)  # clear of the destination button
    while len(name) > 2 and self._width(self._bold, name, 30) > room:
      name = name[:-2] + "…"
    w = self._width(self._bold, name, 30)
    x, y = road.x + (road.width - w) / 2, road.y + road.height - 58
    rl.draw_rectangle_rounded(rl.Rectangle(x - 22, y, w + 44, 48), 0.5, 8, TAG)
    self._text(self._bold, name, x, y + 5, 30, WHITE)

  def _tag(self, text: str, x: float, y: float, color: rl.Color = WHITE) -> None:
    w = self._width(self._bold, text, 24)
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w + 26, 42), 0.4, 8, TAG)
    self._text(self._bold, text, x + 13, y + 6, 24, color)

  def _centred(self, font, text: str, cx: float, y: float, size: float, color: rl.Color) -> None:
    self._text(font, text, cx - self._width(font, text, size) / 2, y, size, color)

  def _draw_side_picture(self, r: rl.Rectangle, box: rl.Rectangle, side: str) -> bool:
    view = self._side_cams[SIDES.index(side)]
    if view is None or self._side_cam_failed:
      return False
    try:
      rl.begin_scissor_mode(int(box.x), int(box.y), int(box.width), int(box.height))
      view.draw_covering(box, CUT, cut_left=side == "left")
    except Exception:
      cloudlog.exception("Cam View's side camera failed, it goes on without it")
      self._side_cam_failed = True
      return False
    finally:
      rl.begin_scissor_mode(int(r.x), int(r.y), int(r.width), int(r.height))
    self._side_cams_drawn.add(side)
    self._tag(side.upper(), box.x + 14, box.y + 14)
    return True

  def _draw_no_picture(self, box: rl.Rectangle, side: str, now: float) -> None:
    if now < self._resume_until:
      rl.draw_rectangle_rounded(box, 0.06, 12, BOX)
      return
    rl.draw_rectangle_rounded(box, 0.06, 12, WARN_BACK)
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(box.x + 4, box.y + 4, box.width - 8, box.height - 8), 0.06, 12, 4, ORANGE)
    cx = box.x + box.width / 2
    self._centred(self._bold, f"{side.upper()} CAMERA OFF", cx, box.y + box.height / 2 - 66, 60, ORANGE)
    self._centred(self._semi, "Use your mirror", cx, box.y + box.height / 2 + 22, 38, WHITE)

  def _draw_graph(self, box: rl.Rectangle, sm) -> None:
    """Our speed (purple) and the lead car's (green) over the last 30 s, with both speeds now."""
    rl.draw_rectangle_rounded(box, 0.06, 12, BOX)
    metric = ui_state.is_metric
    conv = CV.MS_TO_KPH if metric else CV.MS_TO_MPH
    unit = "km/h" if metric else "mph"
    x0, x1 = box.x + 36, box.x + box.width - 36
    self._label(f"SPEED VS LEAD CAR ({unit.upper()})", x0, box.y + 28, 26)
    lo, hi = self.track.limits(conv)
    step = 10 if hi - lo <= 60 else 20
    px0, px1, py0, py1 = x0 + 56, x1 - 170, box.y + 98, box.y + box.height - 128
    now = time.monotonic()

    def at(t: float, v: float) -> rl.Vector2:
      return rl.Vector2(px1 - (px1 - px0) * (now - t) / LeadTrack.SPAN, py1 - (py1 - py0) * (v * conv - lo) / (hi - lo))

    for g in range(lo, hi + 1, step):
      y = py1 - (py1 - py0) * (g - lo) / (hi - lo)
      rl.draw_rectangle_rec(rl.Rectangle(px0, y - 1, px1 - px0, 2), GRID)
      n = str(g)
      self._text(self._semi, n, px0 - 14 - self._width(self._semi, n, 24), y - 15, 24, LABEL)
    points = list(self.track.points)
    for which, color, thick in ((2, GREEN, 5), (1, PURPLE, 6)):
      for a, b in zip(points, points[1:], strict=False):
        if a[which] is not None and b[which] is not None:
          rl.draw_line_ex(at(a[0], a[which]), at(b[0], b[which]), thick, color)
    self._text(self._semi, f"{round(LeadTrack.SPAN)} s ago", px0, py1 + 12, 23, LABEL)
    self._text(self._semi, "now", px1 - self._width(self._semi, "now", 23), py1 + 12, 23, LABEL)

    # the speeds now, at the lines' ends (moved apart when they'd overlap)
    v = float(sm['carState'].vEgo)
    lead = sm['radarState'].leadOne
    present = bool(lead.present)
    ends = [("YOU", v, PURPLE)] + ([("LEAD", max(0.0, float(lead.vLead)), GREEN)] if present else [])
    ends.sort(key=lambda e: -e[1])
    ys = [min(py1 - 20, max(py0 + 20, at(now, e[1]).y)) for e in ends]
    if len(ys) == 2 and ys[1] - ys[0] < 84:
      mid = min(py1 - 62, max(py0 + 62, (ys[0] + ys[1]) / 2))
      ys = [mid - 42, mid + 42]
    for (name, speed, color), y in zip(ends, ys, strict=True):
      rl.draw_circle_v(at(now, min(max(speed, lo / conv), hi / conv)), 9, color)
      rl.draw_rectangle_rounded(rl.Rectangle(px1 + 26, y - 32, 8, 64), 1.0, 6, color)
      self._label(name, px1 + 48, y - 38, 20)
      self._text(self._bold, str(round(speed * conv)), px1 + 48, y - 14, 44, WHITE)

    # in words: what the gap is doing
    y = box.y + box.height - 72
    if not present:
      self._text(self._bold, "No lead car", x0, y, 36, DIM)
      return
    diff = round(max(0.0, float(lead.vLead)) * conv) - round(v * conv)
    if abs(diff) <= 1:
      text, color = "Matching speed", GREEN
    else:
      text, color = f"Lead {abs(diff)} {unit} {'faster' if diff > 0 else 'slower'}", GREEN if diff > 0 else ORANGE
    self._text(self._bold, text, x0, y, 36, color)

  def _draw_numbers(self, box: rl.Rectangle, sm, dm_warning: bool, dm_active: bool) -> None:
    """With no side camera at all: acceleration, pedals, gear, the driver and the comma's temperature."""
    rl.draw_rectangle_rounded(box, 0.06, 12, BOX)
    x0, inner = box.x + 44, box.width - 88
    self._draw_motion(x0, box.y + 48 - 470, inner, sm)  # its first row is 470 px down the dashboard's panel
    state, color = ("Distracted", ORANGE) if dm_warning else ("Attentive", GREEN) if dm_active else ("Standby", GREY)
    self._label("DRIVER", x0, box.y + 360, 24)
    self._text(self._bold, state, x0, box.y + 394, 46, color)
    temp, _, tcol = self._device(sm)
    x = x0 + inner / 2 + 12
    self._label("DEVICE", x, box.y + 360, 24)
    self._text(self._bold, temp if temp == NA else f"{temp} °{'C' if ui_state.is_metric else 'F'}", x, box.y + 394, 46, tcol)

  def _draw_centre(self, r: rl.Rectangle, hud, sm) -> None:
    cx, y = r.x + r.width / 2, r.y + GAP
    room = r.width - 2 * (SIDE_W + 2 * GAP) - 16
    limit = self._speed_limit(hud)
    x = cx - (266 if limit > 0 else 140) / 2
    self._max_chip(x, y + 14, hud)
    if limit > 0:
      self._limit_sign(x + 158, y + 2, limit)
    text, size = str(round(hud.speed)), 220
    while size > 110 and self._width(self._display, text, size) > room:
      size -= 10
    k = speed_lock_level()
    color = rl.Color(*(round(255 + (c - 255) * k) for c in LOCK_PURPLE), 255)
    self._centred(self._display, text, cx, y + 146 + (220 - size) * 0.62, size, color)
    metric = ui_state.is_metric
    self._centred(self._semi, "KM/H" if metric else "MPH", cx, y + 392, 30, LABEL)
    rl.draw_rectangle_rec(rl.Rectangle(cx - room / 2 + 20, y + 442, room - 40, 2), GRID)
    self._centred(self._semi, "LEAD CAR", cx, y + 454, 22, LABEL)
    lead = sm['radarState'].leadOne
    if not lead.present:
      self._centred(self._bold, NA, cx, y + 480, 62, DIM)
      return
    d, v_rel = float(lead.dRel), float(lead.vRel)
    self._centred(self._bold, f"{round(d)} m" if metric else f"{round(d * 3.28084)} ft", cx, y + 480, 62,
                  RED if d < 5 else ORANGE if d < 15 else WHITE)
    closing = round(v_rel * (CV.MS_TO_KPH if metric else CV.MS_TO_MPH))
    self._centred(self._bold, f"{closing:+d}".replace("+0", "0") + (" km/h" if metric else " mph"), cx, y + 550, 28,
                  RED if v_rel < -4.4704 else ORANGE if v_rel < -0.3 else WHITE)

  def _draw_status(self, r: rl.Rectangle, sm) -> None:
    """openpilot's state on the road, and VIEW."""
    road = self.road_rect(r)
    if ui_state.status == UIStatus.ENGAGED:
      text, color = "ENGAGED", GREEN
    elif ui_state.status == UIStatus.OVERRIDE:
      text, color = "OVERRIDE", GREY
    elif not sm['selfdriveState'].engageable:
      text, color = "UNAVAILABLE", ORANGE
    else:
      text, color = "READY", WHITE
    self._tag(text, road.x + 12, road.y + 12, color)
    # the comma's temperature right after it, white / orange from 70 °C / red from 80 °C, as on the dashboard
    temp, _, tcol = self._device(sm)
    temp = temp if temp == NA else f"{temp} °{'C' if ui_state.is_metric else 'F'}"
    tx = road.x + 12 + self._width(self._bold, text, 24) + 26 + 10
    self._tag(temp, tx, road.y + 12, tcol)
    self.nav.draw_button(self.nav_button_rect(r))
    if self._nav_map is None or self.nav.message:  # the map has the next turn above it
      x = tx + self._width(self._bold, temp, 24) + 26 + 16
      self.nav.draw_line(x, road.y + 48, road.x + road.width - DM_ROOM - x)
    v = self.view_rect(r)
    rl.draw_rectangle_rounded(v, 0.3, 12, rl.Color(255, 255, 255, 14))
    rl.draw_rectangle_rounded_lines_ex(v, 0.3, 12, 2, fade(WHITE, 0.35))
    self._centred(self._bold, "VIEW", v.x + v.width / 2, v.y + v.height / 2 - 21, 34, WHITE)

  def _draw_follow(self, r: rl.Rectangle, sm) -> None:
    """The dashboard's FOLLOW DISTANCE tiles: the bar you're on lit green, a tap steps that bar 10% closer."""
    now = time.monotonic()
    if now >= self._next_follow_read or now - self._follow_flash[1] < 0.3:
      self._next_follow_read = now + 1.0
      self._follow_values = [follow_pct(ui_state.params, k) for k in FOLLOW_KEYS]
    row = self.row(r, "right", 2)
    self._centred(self._semi, "FOLLOW DISTANCE", row.x + row.width / 2, row.y - 2, 22, LABEL)
    personality = self._personality(sm)
    for i, t in enumerate(self.follow_rects(r)):
      on = i == personality
      flash = max(0.0, 1.0 - (now - self._follow_flash[1]) / FOLLOW_FLASH_S) if self._follow_flash[0] == i else 0.0
      rn = _roundness(t.width, t.height, 20)
      rl.draw_rectangle_rounded(t, rn, 12, fade(GREEN, 0.16 + 0.3 * flash) if on or flash else rl.Color(255, 255, 255, 14))
      rl.draw_rectangle_rounded_lines_ex(t, rn, 12, 3 if on else 2, GREEN if on else fade(WHITE, 0.25))
      honda_distance_icon(t.x + 42, t.y + (t.height - 43) / 2, i + 1, 1.0, GREEN if on else WHITE, fade(WHITE, 0.18))
      pct = self._follow_values[i]
      num = f"{pct}%"
      self._text(self._bold, num, t.x + 76 + (t.width - 84 - self._width(self._bold, num, 32)) / 2, t.y + t.height / 2 - 20, 32,
                 WHITE if pct > FOLLOW_MIN else fade(WHITE, 0.6))
