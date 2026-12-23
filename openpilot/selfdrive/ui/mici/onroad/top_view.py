"""Bird's-eye view in the style of the sunnylink.wiki driving sim.

Everything comes from what openpilot actually perceives through the road camera:
  - road surface between the model's road edges
  - lane lines from the model (fading with their confidence)
  - the planned path (teal, like the sim) up to the lead car
  - our car (silver/black crossover) and the other cars (lavender rounded shells), styled after a robotaxi view;
    in park the other cars are little characters floating over their spots instead (ghosts.py, critters.py)
  - the lead car from the vision model (modelV2.leadsV3), at its measured distance and lateral position
  - on the 11th-gen Accord, the other cars the car's own sensors track (decoded by honda_objectd from the
    driver-assist bus and published on customReservedRawData1, UI only)
Nothing is invented: elsewhere the vision model only reports the lead in our lane, so that is the only other car drawn.

Rendering is plain 2D: the 3D projection is done here in numpy (like the sim's SVG renderer) and the
result is drawn with ordinary 2D triangles in back-to-front order. No render textures, no 3D mode and no
depth buffer, so it uses exactly the same GL path as the rest of the HUD.

World frame: X = right, Y = up, Z = backwards (forward is -Z). Model frame: x forward, y right.
"""
import math
import random

import numpy as np
import raylib_nb as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.mici.onroad import blend_colors, critters, ghosts
from openpilot.selfdrive.ui.mici.onroad.model_renderer import LANE_LINE_COLORS
from openpilot.selfdrive.ui.mici.onroad.status import StatusFade
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

# Night palette from the sim (highway)
BG = (21, 29, 43)
ROAD = (45, 56, 73)
SHOULDER = (31, 42, 57)
LINE = (204, 214, 227)
LINE_HALF = 0.06  # m: half a lane line's width
LINE_HALF_SURE = (0.035, 0.14)  # ...or, with comma_lines, from no confidence to 100 %
HIGH_TORQUE = (0.6, 0.8)  # as in comma's camera view: steering hard, the line on the outside of the turn goes orange
ORANGE = rl.Color(255, 115, 0, 255)
PATH = (40, 182, 154)  # sim's teal path
PATH_ALPHA = 0.38

# our car: compact crossover, silver lower body, glossy near-black upper body and panoramic roof, coral light bar
EGO_LOWER = (150, 155, 163)
EGO_UPPER = (30, 32, 37)
EGO_GLASS = (16, 18, 22)
EGO_ACCENT = (244, 120, 104)  # coral light bar across the front of the roof
# other cars (camera lead and the car's own tracked objects): soft rounded "pills" in translucent lavender, no detail,
# like the reference robotaxi view. Size still varies with a body style per car (sedan / SUV / hatch proportions).
SHELL_SIDE = (182, 170, 248)
SHELL_TOP = (226, 220, 255)
SHELL_ALPHA = 0.9
LEAD_BRAKE = (255, 138, 150)  # rear of the lead glows coral-pink while it brakes
LEAD_BRAKE_ACCEL = -1.0  # m/s2: model lead acceleration that counts as braking
BODY_STYLES = [('sedan', 3), ('suv', 3), ('hatch', 2)]  # (body, weight)
SHADOW_OFFSET = (0.55, -0.45)  # m (right, forward): shadows fall right and back, away from the light
SHADOW_ALPHA = 0.32
DISPLAY_DIST_SCALE = 0.5  # far cars are drawn at this fraction of their real gap to us, so they sit where they can be seen
DISPLAY_BLEND = 12.0  # m: ...easing to true scale near us, so cars come alongside and pass at their real positions
MIN_DISPLAY_GAP = 1.0  # m of drawn gap kept between our bumper and the nearest car
IN_LANE_Y = 1.4  # m from our path: a car this close sideways is in our lane
FAR_BOOST = (15.0, 60.0, 1.25)  # other cars drawn up to 1.25x larger with distance (position unchanged) so they read on the small screen
GLASS = (52, 71, 78)
UNDER = (59, 73, 75)
TIRE = (38, 49, 49)
BRAKE_ON, BRAKE_OFF = (255, 34, 20), (64, 19, 17)

FOG_NEAR, FOG_FAR = 30.0, 95.0
FOG_BANDS = 10  # fog is stepped so long ribbons go out in a few draw calls
BEHIND = 12.0  # m of road drawn behind us (the virtual camera sits further back than this)
EGO_CENTER_X = -1.2  # the camera sits near the windshield, the car's centre is behind it
CAR_LEN = 4.65  # our car (sedan)
SHELL_SIZE = {'sedan': (4.65, 1.86, 1.45), 'suv': (4.8, 1.95, 1.75), 'hatch': (4.25, 1.8, 1.5)}  # length, width, height
EGO_LEN = 4.5
LEAD_MIN_PROB = 0.5
NEAR = 0.5  # m: anything closer to the virtual camera is skipped
RADAR_TO_CAMERA = 0.0  # m: honda_objectd's distance is fitted directly against the camera lead (camera frame)
OBJ_DTYPE = np.dtype([('id', 'u1'), ('dist', '<f4'), ('lat', '<f4'), ('vrel', '<f4')])  # honda_objectd record
PAYLOAD_VERSION = 2  # honda_objectd header: (version, tsr_code)
TSR_STOP = 121  # car's Traffic Sign Recognition code for a stop sign
YOLO_VERSION = 1  # stopsignd (narrow road camera YOLO): (version, stop 0/1, ...)
YOLO_SIGN_HOLD = 3.0  # s the sign stays up after YOLO last saw it (the narrow lens loses it close by, off to the side)
# stop sign post: placed at the estimated stop line on the right curb (the car's camera says a sign is there, not where)
SIGN_ROLL_V, SIGN_STOP_V = 2.6, 0.3  # m/s: model plan speeds that mark where it stops / rolls (same as the planner)
SIGN_DEFAULT_DIST = 20.0  # m: where to show it if the model's plan doesn't say
SIGN_CURB_OFFSET = 0.6  # m outside the right road edge
SIGN_POST_H, SIGN_RADIUS = 2.1, 0.38  # m: real post height to the sign's centre, 30-inch octagon
SIGN_BOOST = 1.6  # drawn larger, like the other cars, so it reads on the small screen
SIGN_POST, SIGN_FACE, SIGN_RIM = (205, 208, 214), (196, 200, 207), (165, 169, 177)  # plain light greys, like the reference
OBJ_TIMEOUT = 0.4  # s without an update before a tracked car fades out
LEAD_MATCH_X, LEAD_MATCH_Y = 6.0, 1.8  # m: a tracked car this close to the camera lead is the same car
# Passing: the car's sensors only look forward, so a car we overtake drops out of the list before it's beside us. If we
# were closing on it, it was near and out of our lane, it keeps sliding back at its last closing speed until it has
# left the bottom of the screen (or GHOST_MAX_T passes), instead of vanishing.
PASS_MAX_X = 30.0  # m ahead: lost closer than this while closing = being passed
PASS_MIN_CLOSING = 0.5  # m/s
GHOST_END_X = -16.0  # m: rear bumper this far behind the camera is off the bottom of the screen
GHOST_MAX_T = 8.0  # s

# Chase camera, relative to our car (metres), matched to the reference robotaxi view: ~9 m up and 11 m back, tilted
# ~37 deg down with a wide lens, so our car sits mid-screen with traffic ahead and on both sides in view
CAM_HEIGHT = 9.0
CAM_BACK = 11.0
CAM_LOOK_AHEAD = 0.9
CAM_FOVY = 60.0

# Flat low-poly lighting: sun from above, slightly left/front
LIGHT = np.array([-0.35, 0.85, -0.4])
LIGHT /= np.linalg.norm(LIGHT)


def _wp(x, y, h=0.0):
  """Model-frame (x fwd, y right) + height -> world point."""
  return np.array([y, h, -x], dtype=np.float64)


def _rgba(rgb, a: float = 1.0, k: float = 1.0) -> rl.Color:
  return rl.Color(min(255, int(rgb[0] * k)), min(255, int(rgb[1] * k)), min(255, int(rgb[2] * k)), int(max(0.0, min(1.0, a)) * 255))


class _Camera:
  def __init__(self, eye: np.ndarray, target: np.ndarray, fovy_deg: float, rect: rl.Rectangle, center_y: float = 0.5):
    f = target - eye
    f /= np.linalg.norm(f)
    r = np.cross(f, np.array([0.0, 1.0, 0.0]))
    r /= np.linalg.norm(r)
    self.eye, self.f, self.r, self.u = eye, f, r, np.cross(r, f)
    self.focal = (rect.height / 2) / math.tan(math.radians(fovy_deg) / 2)
    self.cx, self.cy = rect.x + rect.width / 2, rect.y + rect.height * center_y

  def project(self, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(N,3) world -> (N,2) screen, (N,) depth along the view direction."""
    d = pts - self.eye
    z = d @ self.f
    zs = np.where(z > 1e-6, z, 1e-6)
    sx = self.cx + self.focal * (d @ self.r) / zs
    sy = self.cy - self.focal * (d @ self.u) / zs
    return np.column_stack((sx, sy)), z


def _pack(col: rl.Color) -> np.ndarray:
  """rl.Color -> the packed RGBA rl.cpu.triangles takes"""
  return np.array([col.r | col.g << 8 | col.b << 16 | col.a << 24], dtype=np.uint32)


def _triangles(pts: np.ndarray, col: rl.Color, mode: int):
  # rl.cpu draws both windings: the scene's faces come in either order, and raylib's own triangle calls cull one
  rl.cpu.target_raylib()
  rl.cpu.triangles(np.ascontiguousarray(pts, dtype=np.float32), _pack(col), mode)


def _strip2d(left: np.ndarray, right: np.ndarray, col: rl.Color):
  """One draw call for a ribbon: interleave its two edges into a triangle strip."""
  n = len(left)
  if n < 2:
    return
  pts = np.empty((2 * n, 2), dtype=np.float32)
  pts[0::2], pts[1::2] = left, right
  _triangles(pts, col, rl.cpu.TRIANGLE_STRIP)


def _fan2d(pts: np.ndarray, col: rl.Color):
  _triangles(pts, col, rl.cpu.TRIANGLE_FAN)


def _regular_polygon(center: rl.Vector2, sides: int, radius: float, rotation_deg: float) -> np.ndarray:
  ang = np.radians(rotation_deg + np.arange(sides) * 360.0 / sides)
  return np.column_stack((center.x + radius * np.cos(ang), center.y + radius * np.sin(ang)))


class TopView:
  DIST_SCALE, DIST_BLEND = DISPLAY_DIST_SCALE, DISPLAY_BLEND
  LEAD_JUMP = 15.0  # m: a camera lead that jumps further than this is a different car
  PATH_WHEN_OFF = False  # draw the planned path when not engaged too

  def __init__(self, center_y: float = 0.5, cam_height: float = CAM_HEIGHT, cam_back: float = CAM_BACK, lane_spread: float = 1.0,
               comma_lines: bool = False):
    # lane lines as in comma's camera view: thicker the surer the model is of them, the two beside us green when engaged
    self._comma_lines = comma_lines
    self._status = StatusFade(0.1)
    self._torque = FirstOrderFilter(0.0, 0.1, 1 / gui_app.target_fps)
    # lane_spread: everything beside our path is drawn this many times further out (1: where it really is)
    self._lane_spread = lane_spread
    # the comma 3X's bigger screen keeps its speed at the top middle: its chase camera sits lower and the scene lower
    # on the screen (center_y, the fraction of the height the camera looks at), so the cars ahead stay clear of it
    self._center_y, self._cam_height, self._cam_back = center_y, cam_height, cam_back
    self._odometer = 0.0
    self._cam: _Camera | None = None
    self._bodies = {b: self._build_shell_template(*SHELL_SIZE[b]) for b in SHELL_SIZE}
    self._bodies['ego'] = self._build_car_template('ego')
    self._rng = random.Random()

    self._path = np.zeros((0, 2), dtype=np.float32)
    self._lanes = [np.zeros((0, 2), dtype=np.float32) for _ in range(4)]
    self._edges = [np.zeros((0, 2), dtype=np.float32) for _ in range(2)]
    self._lane_probs = np.zeros(4, dtype=np.float32)
    self._edge_stds = np.ones(2, dtype=np.float32)

    dt = 1 / gui_app.target_fps
    self._lead_x = FirstOrderFilter(0.0, 0.15, dt, initialized=False)
    self._lead_y = FirstOrderFilter(0.0, 0.15, dt, initialized=False)
    self._lead_alpha = FirstOrderFilter(0.0, 0.15, dt)
    self._lead_look = self._new_look()  # (paint, body) of the camera lead, re-picked when it becomes a different car
    self._lead_born = 0.0
    self._lead_slot: dict = {}  # as the tracked cars' own dicts: what sunset_drive.py remembers about where it's drawn
    self._lead_brake = FirstOrderFilter(0.0, 0.2, dt)
    self._camera_offset = 0.0
    self._counter = 0
    self._objects: dict[int, dict] = {}  # id -> {'x', 'y' filters, 'alpha' filter, 'seen' time}
    self._tsr_code = 0
    self._yolo_sign_until = -1e9
    self._yolo_only = False
    self._plan_v = np.zeros(0, dtype=np.float32)
    self._sign_x = FirstOrderFilter(SIGN_DEFAULT_DIST, 0.3, dt)
    self._stop_sign_alpha = FirstOrderFilter(0.0, 0.15, dt)

  # ---------------------------------------------------------------- data
  def _update_data(self):
    sm = ui_state.sm
    if self._counter % 180 == 0:
      self._camera_offset = float(ui_state.params.get("CameraOffset", return_default=True)) if ui_state.active_bundle else 0.0
      self._yolo_only = ui_state.params.get_bool("YoloStopSign")  # testing YOLO: the car's own stop signs are left out
    self._counter += 1

    if self._comma_lines:
      self._torque.update(-sm['carOutput'].actuatorsOutput.torque)
    v_ego = max(0.0, sm['carState'].vEgo)
    self._odometer += v_ego / gui_app.target_fps

    if sm.updated['modelV2'] or self._path.size == 0:
      model = sm['modelV2']
      off = self._camera_offset
      self._path = np.column_stack((model.position.x, np.array(model.position.y) + off)).astype(np.float32)
      self._plan_v = np.array(model.velocity.x, dtype=np.float32)
      for i, line in enumerate(model.laneLines):
        self._lanes[i] = np.column_stack((line.x, np.array(line.y) + off)).astype(np.float32)
      for i, edge in enumerate(model.roadEdges):
        self._edges[i] = np.column_stack((edge.x, np.array(edge.y) + off)).astype(np.float32)
      self._lane_probs = np.array(model.laneLineProbs, dtype=np.float32)
      self._edge_stds = np.array(model.roadEdgeStds, dtype=np.float32)

    # lead from the vision model (camera), not radar
    seen = self._camera_lead()
    visible = seen is not None
    if visible:
      x, y = seen[:2]
      if not self._lead_x.initialized or self._lead_alpha.x < 0.02 or abs(y - self._lead_y.x) > 3.0 or abs(x - self._lead_x.x) > self.LEAD_JUMP:
        self._lead_x.initialized = self._lead_y.initialized = False  # a different car: snap, don't slide
        self._lead_look = self._new_look()
        self._lead_born = rl.get_time()
        self._lead_slot = {}
      self._lead_x.update(x)
      self._lead_y.update(y)
    self._lead_alpha.update(1.0 if visible else 0.0)
    lead_accel = seen[2] if visible else 0.0
    self._lead_brake.update(1.0 if lead_accel < LEAD_BRAKE_ACCEL else 0.0)
    self._update_objects()

  def _camera_lead(self) -> tuple[float, float, float] | None:
    """The car ahead as the model sees it: (m ahead, m to the right, accel), or None."""
    leads = ui_state.sm['modelV2'].leadsV3
    lead = leads[0] if len(leads) else None
    if lead is None or lead.prob <= LEAD_MIN_PROB or len(lead.x) == 0 or not 0.0 < lead.x[0] < 120.0:
      return None
    return float(lead.x[0]), float(lead.y[0]) + self._camera_offset, float(lead.a[0]) if len(lead.a) else 0.0

  def _update_objects(self):
    """Tracked cars from the car's own sensors (Accord 11G), smoothed per track id."""
    sm = ui_state.sm
    now = rl.get_time()
    dt = 1 / gui_app.target_fps
    if sm.updated['customReservedRawData1'] and sm.recv_frame['customReservedRawData1'] >= ui_state.started_frame:
      raw = bytes(sm['customReservedRawData1'])
      if len(raw) >= 2 and raw[0] == PAYLOAD_VERSION and (len(raw) - 2) % OBJ_DTYPE.itemsize == 0:
        self._tsr_code, raw = raw[1], raw[2:]
      recs = np.frombuffer(raw[:len(raw) - len(raw) % OBJ_DTYPE.itemsize], dtype=OBJ_DTYPE)
      for r in recs:
        oid = int(r['id'])
        x, y = float(r['dist']) + RADAR_TO_CAMERA, -float(r['lat'])  # model frame: y right-positive
        o = self._objects.get(oid)
        if o is None or o.get('ghost') or abs(o['x'].x - x) > 10.0 or abs(o['y'].x - y) > 3.0:
          o = {'x': FirstOrderFilter(x, 0.1, dt), 'y': FirstOrderFilter(y, 0.1, dt), 'alpha': FirstOrderFilter(0.0, 0.15, dt),
               'look': self._new_look(), 'born': now, 'rate': FirstOrderFilter(0.0, 0.5, dt), 'last': (now, x)}
          self._objects[oid] = o
        t_prev, x_prev = o['last']
        if now - t_prev > 0.03:  # closing speed from the distance itself (the speed field is only approximate)
          o['rate'].update(float(np.clip((x - x_prev) / (now - t_prev), -40.0, 40.0)))
          o['last'] = (now, x)
        o['x'].update(x)
        o['y'].update(y)
        o['seen'] = now
    if sm.updated['customReservedRawData2'] and sm.recv_frame['customReservedRawData2'] >= ui_state.started_frame:
      raw = bytes(sm['customReservedRawData2'])
      if len(raw) >= 2 and raw[0] == YOLO_VERSION and raw[1] == 1:
        self._yolo_sign_until = now + YOLO_SIGN_HOLD
    car_sign = self._tsr_code == TSR_STOP and not self._yolo_only
    self._stop_sign_alpha.update(1.0 if car_sign or now < self._yolo_sign_until else 0.0)
    path = self._path
    for oid in list(self._objects):
      o = self._objects[oid]
      lost = now - o['seen'] >= OBJ_TIMEOUT
      if lost and not o.get('ghost'):
        x, y, rate = o['x'].x, o['y'].x, o['rate'].x
        y_path = float(np.interp(x, path[:, 0], path[:, 1])) if path.shape[0] >= 2 else 0.0
        if x < PASS_MAX_X and rate < -PASS_MIN_CLOSING and abs(y - y_path) > IN_LANE_Y and o['alpha'].x > 0.5:
          o['ghost'], o['ghost_t'] = True, now
      if o.get('ghost'):
        o['x'].x += o['rate'].x * dt  # keep sliding back past us at the last closing speed
        gone = o['x'].x < GHOST_END_X or now - o['ghost_t'] > GHOST_MAX_T
        o['alpha'].update(0.0 if gone else 1.0)
        if gone and o['alpha'].x < 0.02:
          del self._objects[oid]
        continue
      o['alpha'].update(0.0 if lost else 1.0)
      if lost and o['alpha'].x < 0.02:
        del self._objects[oid]

  def _new_look(self) -> tuple:
    """(paint, body) for a newly seen car: one lavender style for all, with a random body size (sedan / SUV / hatch)."""
    body = self._rng.choices([b for b, _ in BODY_STYLES], [w for _, w in BODY_STYLES])[0]
    return SHELL_SIDE, body

  # ---------------------------------------------------------------- helpers
  @staticmethod
  def _fog(rgb, a: float, depth: float) -> rl.Color:
    """Fade toward the background with distance from the camera, like the sim's fog."""
    t = min(1.0, max(0.0, (depth - FOG_NEAR) / (FOG_FAR - FOG_NEAR)))
    return rl.Color(int(rgb[0] + (BG[0] - rgb[0]) * t), int(rgb[1] + (BG[1] - rgb[1]) * t),
                    int(rgb[2] + (BG[2] - rgb[2]) * t), int(255 * max(0.0, min(1.0, a))))

  def _line_half(self, prob: float) -> float:
    lo, hi = LINE_HALF_SURE
    return lo + (hi - lo) * min(1.0, max(0.0, prob)) if self._comma_lines else LINE_HALF

  def _line_color(self, adjacent: bool, left: bool) -> tuple[int, int, int]:
    """comma's lane line colors (model_renderer.py's _get_ll_color)."""
    if not self._comma_lines or not adjacent:
      return LINE
    color, torque = self._status.color(LANE_LINE_COLORS), self._torque.x
    if abs(torque) > HIGH_TORQUE[0] and left == (torque > 0):
      color = blend_colors(color, ORANGE, float(np.interp(abs(torque), HIGH_TORQUE, (0.0, 1.0))))
    return color.r, color.g, color.b

  def _spread(self, x, y):
    """Where to draw what's at (x, y): further from our path by lane_spread, so the lines stand clear of our car. Lines
    and cars move out alike, so each car stays in its lane. Drawing only: which car is in our lane goes by the real y."""
    path = self._path
    if self._lane_spread == 1.0 or path.shape[0] < 2:
      return y
    return y + (self._lane_spread - 1.0) * (y - np.interp(x, path[:, 0], path[:, 1]))

  def _spread_line(self, line: np.ndarray) -> np.ndarray:
    return np.column_stack((line[:, 0], self._spread(line[:, 0], line[:, 1]))).astype(np.float32) if line.shape[0] else line

  @staticmethod
  def _extend_back(line: np.ndarray) -> np.ndarray:
    """Model lines start at us; continue them straight behind so the chase camera sees road under the car."""
    if line.shape[0] == 0:
      return line
    back = np.array([[-BEHIND, line[0, 1]], [min(-0.5, line[0, 0] - 0.5), line[0, 1]]], dtype=np.float32)
    return np.vstack((back, line[line[:, 0] >= 0]))

  def _strip(self, xs, y_left, y_right, rgb, a: float, dash: tuple | None = None):
    """Ground strip between two lateral offsets. Segments sharing a fog shade go out as one triangle strip."""
    xs = np.asarray(xs, dtype=np.float64)
    n = len(xs)
    world = np.zeros((2 * n, 3))
    world[:n, 0], world[n:, 0] = y_left, y_right
    world[:n, 2] = world[n:, 2] = -xs
    scr, z = self._cam.project(world)
    L, R, zl, zr = scr[:n], scr[n:], z[:n], z[n:]
    seg_ok = np.minimum(np.minimum(zl[:-1], zl[1:]), np.minimum(zr[:-1], zr[1:])) >= NEAR
    if dash is not None:
      period, on = dash
      seg_ok &= ((xs[:-1] + xs[1:]) / 2 + self._odometer) % period <= on
    depth = (zl[:-1] + zl[1:] + zr[:-1] + zr[1:]) / 4
    band = np.round(np.clip((depth - FOG_NEAR) / (FOG_FAR - FOG_NEAR), 0.0, 1.0) * FOG_BANDS).astype(int)
    i = 0
    while i < n - 1:
      if not seg_ok[i]:
        i += 1
        continue
      j = i
      while j + 1 < n - 1 and seg_ok[j + 1] and band[j + 1] == band[i]:
        j += 1
      col = self._fog(rgb, a, FOG_NEAR + band[i] / FOG_BANDS * (FOG_FAR - FOG_NEAR))
      _strip2d(L[i:j + 2], R[i:j + 2], col)
      i = j + 1

  def _ribbon(self, line: np.ndarray, half: float, x0: float, x1: float, rgb, a: float, dash: tuple | None = None):
    if line.shape[0] < 2 or x1 <= x0 or a <= 0.01:
      return
    xs = np.append(np.arange(x0, x1, 2.0), x1)
    ys = np.interp(xs, line[:, 0], line[:, 1])
    self._strip(xs, ys - half, ys + half, rgb, a, dash)

  @staticmethod
  def _build_car_template(body: str = 'sedan'):
    """Low-poly car after the sim's buildCar, in local coords around the car's centre (world axes).
    body: 'sedan' (the sim's car, also ours), 'suv' (taller, boxy, near-vertical tailgate) or 'hatch' (short, no trunk).
    Returns quads (F,4,3), outward normals (F,3) and colour keys ('paint', 'brake' or an rgb)."""
    quads, normals, keys = [], [], []

    def box(x, y, z, sx, sy, sz, key):
      c = np.array([x, y, -z])  # sim z is forward; world forward is -Z
      hx, hy, hz = sx / 2, sy / 2, sz / 2
      for n, (u, v) in (((0, 1, 0), ((1, 0, 0), (0, 0, 1))), ((-1, 0, 0), ((0, 1, 0), (0, 0, 1))), ((1, 0, 0), ((0, 1, 0), (0, 0, 1))),
                        ((0, 0, -1), ((1, 0, 0), (0, 1, 0))), ((0, 0, 1), ((1, 0, 0), (0, 1, 0)))):
        n, u, v = np.array(n, float), np.array(u, float), np.array(v, float)
        h = np.array([hx, hy, hz])
        fc = c + n * h
        du, dv = u * h, v * h
        quads.append([fc - du - dv, fc + du - dv, fc + du + dv, fc - du + dv])
        normals.append(n)
        keys.append(key)

    if body == 'ego':
      # always seen from the same angle (behind, above), so it's drawn in this order rather than depth-sorted:
      # wheels, then the body, then what sits on it, then the glasshouse
      box(0, 0.34, 0, 1.78, 0.14, 4.2, UNDER)
      for z in (1.4, -1.42):
        for s in (-1, 1):
          box(s * 0.93, 0.36, z, 0.24, 0.72, 0.72, TIRE)
      box(0, 0.68, 0, 1.9, 0.62, EGO_LEN, EGO_LOWER)  # silver body, its shoulders visible from above
      box(0, 1.01, 1.55, 1.7, 0.04, 1.15, EGO_UPPER)  # black hood panel
      for s in (-1, 1):
        box(s * 1.04, 1.08, 0.72, 0.24, 0.12, 0.28, EGO_UPPER)  # mirrors
      box(0, 1.66, 0.66, 1.36, 0.08, 0.2, EGO_ACCENT)  # coral light bar on the front edge of the roof
      box(0, 0.94, -EGO_LEN / 2 - 0.01, 1.56, 0.07, 0.03, 'brake')  # full-width tail light
      profile = [(-1.95, 0.99), (-1.75, 1.6), (0.55, 1.63), (1.18, 1.0)]  # glossy black glasshouse and roof
      half = 0.74
    elif body == 'suv':
      box(0, 0.42, 0, 1.84, 0.18, 4.5, UNDER)
      box(0, 0.74, 0, 1.92, 0.78, 4.75, 'paint')
      box(0, 1.17, 1.66, 1.8, 0.1, 1.3, 'paint')  # hood
      for z in (1.5, -1.55):
        for s in (-1, 1):
          box(s * 0.93, 0.39, z, 0.26, 0.78, 0.78, TIRE)
      for s in (-1, 1):
        box(s * 0.78, 1.86, -0.7, 0.07, 0.08, 2.4, 'paint')  # roof rails
        box(s * 1.05, 1.25, 0.82, 0.28, 0.16, 0.35, 'paint')  # mirrors
        box(s * 0.8, 1.0, -2.36, 0.24, 0.3, 0.05, 'brake')  # tail lights, up the tailgate corners
      box(0, 1.76, -2.2, 0.44, 0.045, 0.05, 'brake')  # CHMSL
      profile = [(-2.25, 1.12), (-2.12, 1.8), (0.72, 1.82), (1.32, 1.14)]  # near-vertical tailgate, long flat roof
      half = 0.84
    elif body == 'hatch':
      box(0, 0.36, 0, 1.72, 0.15, 4.0, UNDER)
      box(0, 0.56, 0, 1.8, 0.6, 4.25, 'paint')
      box(0, 0.83, 1.4, 1.66, 0.18, 1.15, 'paint')  # hood
      for z in (1.32, -1.32):
        for s in (-1, 1):
          box(s * 0.87, 0.33, z, 0.22, 0.64, 0.64, TIRE)
      for s in (-1, 1):
        box(s * 0.98, 0.98, 0.62, 0.26, 0.13, 0.32, 'paint')  # mirrors
        box(s * 0.68, 0.84, -2.1, 0.32, 0.16, 0.05, 'brake')  # tail lights
      box(0, 1.4, -1.86, 0.4, 0.045, 0.05, 'brake')  # CHMSL
      profile = [(-1.95, 0.86), (-1.78, 1.42), (0.42, 1.45), (1.12, 0.84)]  # roof runs almost to the back
      half = 0.74
    else:
      box(0, 0.38, 0, 1.79, 0.16, 4.4, UNDER)
      box(0, 0.57, 0, 1.88, 0.62, 4.65, 'paint')
      box(0, 0.85, 1.52, 1.72, 0.2, 1.35, 'paint')
      for z in (1.45, -1.48):
        for s in (-1, 1):
          box(s * 0.91, 0.36, z, 0.24, 0.7, 0.7, TIRE)
      for s in (-1, 1):
        box(s * 0.73, 1.49, -0.13, 0.07, 0.08, 1.45, 'paint')  # roof rails
        box(s * 1.02, 1.0, 0.78, 0.28, 0.14, 0.35, 'paint')  # mirrors
        box(s * 0.63, 0.77, -2.26, 0.57, 0.11, 0.05, 'brake')  # tail lights
      box(0, 1.45, -1.35, 0.44, 0.045, 0.05, 'brake')  # CHMSL
      profile = [(-1.45, 0.8), (-0.9, 1.42), (0.67, 1.43), (1.33, 0.82)]
      half = 0.775

    # glass cabin: sloped rear glass, curved roof, windshield, two sides (a convex prism)
    # profile: (sim z forward, height), half: half-width
    Lp = [np.array([-half, h, -z]) for z, h in profile]
    Rp = [np.array([half, h, -z]) for z, h in profile]
    centre = np.mean(Lp + Rp, axis=0)
    faces = [[Lp[i], Rp[i], Rp[i + 1], Lp[i + 1]] for i in range(3)] + [Lp, Rp]
    for f in faces:
      f = np.array(f)
      n = np.cross(f[1] - f[0], f[2] - f[0])
      n /= np.linalg.norm(n)
      if np.dot(n, f.mean(axis=0) - centre) < 0:
        n = -n
      quads.append(f)
      normals.append(n)
      keys.append(EGO_GLASS if body == 'ego' else GLASS)

    normals = np.array(normals)
    shade = 0.55 + 0.45 * np.clip(normals @ LIGHT, 0.0, 1.0)
    return np.array(quads, dtype=np.float64), normals, keys, shade

  @staticmethod
  def _build_shell_template(length: float, width: float, height: float):
    """Rounded pill (stadium-shaped in plan, softened top edge) in local coords around its centre (world axes).
    Same layout as the car template; keys 'shell' (sides), 'top' and 'rear' (the back end, which glows when braking)."""
    def ring(hx, hz, r, y, n=4):
      pts = []
      for cx, cz, a0 in ((hx - r, hz - r, 0.0), (-(hx - r), hz - r, 90.0), (-(hx - r), -(hz - r), 180.0), (hx - r, -(hz - r), 270.0)):
        for j in range(n + 1):
          a = math.radians(a0 + 90.0 * j / n)
          pts.append((cx + r * math.cos(a), y, -(cz + r * math.sin(a))))  # sim z forward -> world -Z
      return np.array(pts)

    hx, hz = width / 2, length / 2
    r = hx * 0.82  # strongly rounded ends
    bevel = 0.16
    lo, mid, top = ring(hx, hz, r, 0.04), ring(hx, hz, r, height - bevel), ring(hx - bevel, hz - bevel, r - bevel, height)
    centre = np.array([0.0, height / 2, 0.0])
    quads, normals, keys = [], [], []

    def add(f, key):
      f = np.array(f)
      n = np.cross(f[1] - f[0], f[2] - f[0])
      if np.linalg.norm(n) < 1e-9:
        n = np.cross(f[2] - f[0], f[3] - f[0])
      n /= np.linalg.norm(n)
      if np.dot(n, f.mean(axis=0) - centre) < 0:
        n = -n
      quads.append(f)
      normals.append(n)
      keys.append(key)

    m = len(lo)
    for i in range(m):
      j = (i + 1) % m
      rear = (lo[i][2] + lo[j][2]) / 2 > hz - r  # world +Z is backwards
      add([lo[i], lo[j], mid[j], mid[i]], 'rear' if rear else 'shell')
      add([mid[i], mid[j], top[j], top[i]], 'shell')
    c = np.array([0.0, height, 0.0])
    for i in range(m):  # flat top as a fan of degenerate quads (it's convex)
      j = (i + 1) % m
      add([c, top[i], top[j], top[j]], 'top')
    normals = np.array(normals)
    shade = 0.78 + 0.22 * np.clip(normals @ LIGHT, 0.0, 1.0)  # soft, bright lighting
    return np.array(quads, dtype=np.float64), normals, keys, shade

  def _draw_car(self, x_center: float, y: float, paint, alpha: float, brake: bool, scale: float = 1.0, body: str = 'sedan'):
    """Translate the template, drop faces turned away from the camera, paint the rest far to near."""
    quads, normals, keys, shade = self._bodies[body]
    pts = quads * scale + _wp(x_center, y)
    centres = pts.mean(axis=1)
    to_eye = self._cam.eye - centres
    visible = np.einsum('ij,ij->i', normals, to_eye) > 0
    scr, z = self._cam.project(pts.reshape(-1, 3))
    scr, z = scr.reshape(-1, 4, 2), z.reshape(-1, 4)
    visible &= z.min(axis=1) >= NEAR
    dist = np.linalg.norm(to_eye, axis=1)
    order = range(len(quads)) if body == 'ego' else np.argsort(-dist)  # ego template is built in drawing order
    for i in order:
      if not visible[i]:
        continue
      key = keys[i]
      if key == 'shell' or key == 'rear':
        rgb = LEAD_BRAKE if (key == 'rear' and brake) else SHELL_SIDE
      elif key == 'top':
        rgb = SHELL_TOP
      else:
        rgb = paint if key == 'paint' else (BRAKE_ON if brake else BRAKE_OFF) if key == 'brake' else key
      k = shade[i]
      _fan2d(scr[i], _rgba(rgb, alpha, k))

  def _sign_distance(self) -> float:
    """Estimated stop line ahead (model frame x): where the model's plan stops or rolls, a few metres short of it."""
    v, x = self._plan_v, self._path[:, 0] if self._path.shape[0] else np.zeros(0)
    if v.size and v.size == x.size:
      stopped = np.nonzero(v < SIGN_STOP_V)[0]
      i = int(stopped[0]) if stopped.size else int(np.argmin(v))
      if v[i] < SIGN_ROLL_V and x[i] > 2.0:
        return max(3.0, 0.9 * float(x[i]) - 2.5)
    return SIGN_DEFAULT_DIST

  def _draw_stop_sign_post(self, x: float, y_curb: float, alpha: float, k: float):
    """Plain sign in the robotaxi style: thin light-grey post, flat light-grey round plate facing back toward us,
    a soft shadow on the road. No red or text on the road; the corner badge still says STOP."""
    base = _wp(x, y_curb)
    post_top = SIGN_POST_H * k
    w = 0.06 * k
    # shadow: a thin streak from the foot of the post away from the light, ending in the plate's shadow
    sx, sz = SHADOW_OFFSET[0], -SHADOW_OFFSET[1]  # world: right, backwards
    n = math.hypot(sx, sz)
    sx, sz = sx / n, sz / n
    reach = post_top * 0.55
    px, pz = -sz * w * 1.5, sx * w * 1.5  # streak half-width, perpendicular to its direction
    streak = np.array([base + [px, 0.02, pz], base + [-px, 0.02, -pz], base + [sx * reach - px, 0.02, sz * reach - pz],
                       base + [sx * reach + px, 0.02, sz * reach + pz]])
    scr, z = self._cam.project(streak)
    if z.min() >= NEAR:
      _fan2d(scr, rl.Color(0, 0, 0, int(255 * SHADOW_ALPHA * alpha)))
    ang = np.radians(np.arange(0, 360, 30))
    spot = base + [sx * reach, 0.02, sz * reach] + np.column_stack((np.cos(ang) * SIGN_RADIUS * k * 0.9, np.zeros(ang.size),
                                                                   np.sin(ang) * SIGN_RADIUS * k * 0.45))
    scr, z = self._cam.project(spot)
    if z.min() >= NEAR:
      _fan2d(scr, rl.Color(0, 0, 0, int(255 * SHADOW_ALPHA * alpha)))
    # post: one solid face toward us (two side faces at this size alias into dashes on the small screen)
    pts = np.array([base + [-w, 0, 0], base + [w, 0, 0], base + [w, post_top, 0], base + [-w, post_top, 0]])
    scr, z = self._cam.project(pts)
    if z.min() >= NEAR:
      _fan2d(scr, _rgba(SIGN_POST, alpha, 0.9))
    # plate: a slightly darker rim, then the face, both round discs in the vertical plane facing us
    centre = base + [0, post_top, 0.02]
    ang = np.radians(np.arange(0, 360, 360 / 20))
    for radius, rgb, dz in ((SIGN_RADIUS * k, SIGN_RIM, 0.0), (SIGN_RADIUS * k * 0.88, SIGN_FACE, 0.01)):
      ring = centre + np.column_stack((np.cos(ang) * radius, np.sin(ang) * radius, np.full(ang.size, dz)))
      scr, z = self._cam.project(ring)
      if z.min() < NEAR:
        return
      _fan2d(scr, _rgba(rgb, alpha))

  def _draw_critter(self, x_center: float, y: float, h: float, alpha: float, scale: float, phase: float):
    """A ghost (ghosts.py) or a critter (critters.py) floating h m over the spot, about a car wide."""
    pts, z = self._cam.project(np.array([_wp(x_center, y, h), _wp(x_center, y + 1.0, h)]))
    if z.min() < NEAR:
      return
    w = abs(pts[1, 0] - pts[0, 0]) * ghosts.GHOST_W * scale
    if w < 4:
      return
    sx, sy, t = float(pts[0, 0]), float(pts[0, 1]), rl.get_time()
    cast = critters.cast_for(ui_state.parked_characters, phase)
    if cast == critters.GHOSTS:
      shapes, bubble = ghosts.ghost_shapes(sx, sy, w, t, phase, alpha), ghosts.boo_bubble(sx, sy, w, t, phase)
      bubble = bubble and (*bubble, "BOO!")
    else:
      shapes, bubble = critters.critter_shapes(sx, sy, w, t, phase, alpha, cast), critters.name_bubble(sx, sy, w, t, phase, cast)
    for poly, rgb, a in shapes:
      _fan2d(poly, _rgba(rgb, a))
    if bubble is not None:
      (bx, by, bw, bh), tail, fs, text = bubble
      rl.draw_rectangle_rounded(rl.Rectangle(bx, by, bw, bh), 0.5, 10, _rgba((255, 255, 255), alpha))
      _fan2d(tail, _rgba((255, 255, 255), alpha))
      font = gui_app.font(FontWeight.BOLD)
      m = measure_text_cached(font, text, int(fs))
      rl.draw_text_ex(font, text, rl.Vector2(bx + (bw - m.x) / 2, by + (bh - m.y) / 2), int(fs), 0,
                      _rgba((120, 40, 200), alpha))

  def _shadow(self, x_center: float, y: float, alpha: float, scale: float = 1.0, length: float = CAR_LEN):
    """Soft rounded footprint, offset away from the light: a darker core over a slightly larger, fainter one."""
    o = _wp(x_center + SHADOW_OFFSET[1] * scale, y + SHADOW_OFFSET[0] * scale, 0.02)
    for grow, a in ((0.25, 0.45), (0.0, 1.0)):
      hx, hz = (0.95 + grow) * scale, (length / 2 + grow) * scale
      r = hx * 0.8
      ang = np.radians(np.arange(0, 360, 30))
      cx = np.where(np.cos(ang) >= 0, hx - r, -(hx - r))
      cz = np.where(np.sin(ang) >= 0, hz - r, -(hz - r))
      pts = o + np.column_stack((cx + r * np.cos(ang), np.zeros(ang.size), cz + r * np.sin(ang)))
      scr, z = self._cam.project(pts)
      if z.min() >= NEAR:
        _fan2d(scr, rl.Color(0, 0, 0, int(255 * SHADOW_ALPHA * a * alpha)))

  # ---------------------------------------------------------------- render
  def prepare(self, rect: rl.Rectangle):
    self._update_data()

  def draw(self, rect: rl.Rectangle):
    eye = _wp(EGO_CENTER_X - self._cam_back, 0.0, self._cam_height)
    target = _wp(EGO_CENTER_X + CAM_LOOK_AHEAD, 0.0, 0.0)
    self._cam = _Camera(eye, target, CAM_FOVY, rect, self._center_y)

    rl.draw_rectangle_rec(rect, _rgba(BG))
    self._draw_scene()
    self._draw_stop_sign_badge(rect)

  def _draw_stop_sign_badge(self, rect: rl.Rectangle):
    """Red octagon while the car's own camera (Traffic Sign Recognition) or YOLO on the narrow camera sees a stop sign."""
    a = self._stop_sign_alpha.x
    if a < 0.02:
      return
    r = 24.0
    c = rl.Vector2(rect.x + rect.width - 62, rect.y + rect.height * 0.58)
    _fan2d(_regular_polygon(c, 8, r + 3, 22.5), rl.Color(255, 255, 255, int(255 * a)))
    _fan2d(_regular_polygon(c, 8, r, 22.5), rl.Color(200, 16, 32, int(255 * a)))
    font = gui_app.font(FontWeight.BOLD)
    size = 13
    m = measure_text_cached(font, "STOP", size)
    rl.draw_text_ex(font, "STOP", rl.Vector2(c.x - m.x / 2, c.y - m.y / 2), size, 0, rl.Color(255, 255, 255, int(255 * a)))

  def _draw_road(self, edges: list[np.ndarray], lanes: list[np.ndarray]):
    # road: shoulder band, then the surface between the model's road edges
    left, right = self._extend_back(edges[0]), self._extend_back(edges[1])
    if left.shape[0] >= 2 and right.shape[0] >= 2:
      far = float(min(left[-1, 0], right[-1, 0], 140.0))
      xs = np.append(np.arange(-BEHIND, far, 3.0), far)
      yl = np.interp(xs, left[:, 0], left[:, 1])
      yr = np.interp(xs, right[:, 0], right[:, 1])
      self._strip(xs, yl - 1.2, yr + 1.2, SHOULDER, 1.0)
      self._strip(xs, yl, yr, ROAD, 1.0)

    # road edges (soft) and lane lines: ours solid, the outer ones dashed and flowing with distance
    for i, edge in enumerate(edges):
      e = self._extend_back(edge)
      if e.shape[0]:
        # no sure lane line on this side: the road edge takes its place, and its color
        beside = self._comma_lines and len(self._lane_probs) > i + 1 and float(self._lane_probs[i + 1]) < 0.25
        self._ribbon(e, 0.06, -BEHIND, float(min(e[-1, 0], 140.0)), self._line_color(beside, i == 0), (0.7 if beside else 0.38) * (1.0 - min(1.0, float(self._edge_stds[i]))))
    for i, lane in enumerate(lanes):
      ln = self._extend_back(lane)
      if ln.shape[0] == 0:
        continue
      prob = float(self._lane_probs[i]) if i < len(self._lane_probs) else 0.0
      dash = None if i in (1, 2) else (12.0, 3.0)
      self._ribbon(ln, self._line_half(prob), -BEHIND, float(min(ln[-1, 0], 120.0)), self._line_color(i in (1, 2), i in (0, 1)),
                   0.85 * min(1.0, prob * 1.4), dash)

  def _draw_path(self, path: np.ndarray, end: float):
    self._ribbon(path, 0.75, EGO_CENTER_X + 2.4, end, PATH, PATH_ALPHA)

  def _draw_lead_glow(self, x_center: float, y: float, alpha: float, scale: float):
    """Around the car ahead, under its body: nothing here (sunset_drive.py warns with it)."""

  def _drawn_road(self) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    """The road edges, lane lines and path to draw: here the model's own (sunset_drive.py steadies them)."""
    return [self._spread_line(e) for e in self._edges], [self._spread_line(ln) for ln in self._lanes], self._path

  def _pick_cars(self, cars: list[tuple]) -> list[tuple]:
    """Which cars to draw, as (x, y, look, alpha, is_lead, born, the car's own dict): here all of them."""
    return cars

  def _place_car(self, x: float, y: float, car: dict, is_lead: bool, to_display) -> tuple[float, float]:
    """Where a car is drawn: here where it really is, closer (sunset_drive.py keeps it in its lane)."""
    return to_display(x, y)

  def _draw_scene(self):
    status = ui_state.status
    sm = ui_state.sm

    edges, lanes, drawn = self._drawn_road()
    self._draw_road(edges, lanes)

    # cars to draw: tracked cars from the car's sensors, plus the camera lead unless one of them is that car
    lead_a = self._lead_alpha.x if self._lead_x.initialized else 0.0
    cars = []  # (x_rear, y, (paint, body), alpha, is_camera_lead, born, its own dict)
    lead_matched = False
    for o in self._objects.values():
      x, y, a = o['x'].x, o['y'].x, o['alpha'].x
      y_path = float(np.interp(x, self._path[:, 0], self._path[:, 1])) if self._path.shape[0] >= 2 else 0.0
      if a < 0.02 or (abs(y - y_path) < IN_LANE_Y and x < EGO_CENTER_X + CAR_LEN):
        continue  # cars beside and behind us are drawn; only one in our own lane overlapping us is skipped
      if lead_a > 0.3 and abs(x - self._lead_x.x) < LEAD_MATCH_X and abs(y - self._lead_y.x) < LEAD_MATCH_Y:
        # same car seen by camera and sensors: keep whichever look it showed first, so it doesn't change when they pair up
        if o['born'] <= self._lead_born:
          self._lead_look = o['look']
        else:
          o['look'] = self._lead_look
        lead_matched = True
        cars.append((x, y, o['look'], a, True, o['born'], o))
      else:
        cars.append((x, y, o['look'], a, False, o['born'], o))
    if lead_a > 0.02 and not lead_matched:
      cars.append((self._lead_x.x, self._lead_y.x, self._lead_look, lead_a, True, self._lead_born, self._lead_slot))
    cars = self._pick_cars(cars)

    # draw other cars closer than they are (DISPLAY_DIST_SCALE of the real gap), keeping their lane:
    # their offset from our path is preserved, so on curves they stay on the road
    path = self._path
    ego_front = EGO_CENTER_X + CAR_LEN / 2

    def to_display(x: float, y: float) -> tuple[float, float]:
      g = x - ego_front
      if g > 0:  # slope 1 at our bumper, DISPLAY_DIST_SCALE far away: no jump as a car comes alongside
        g = g * self.DIST_SCALE + (1.0 - self.DIST_SCALE) * self.DIST_BLEND * (1.0 - math.exp(-g / self.DIST_BLEND))
      x_d = ego_front + g
      y_path = float(np.interp(x, path[:, 0], path[:, 1])) if path.shape[0] >= 2 else 0.0
      if abs(y - y_path) < IN_LANE_Y:
        x_d = max(x_d, ego_front + MIN_DISPLAY_GAP)
      if path.shape[0] >= 2:
        y += float(np.interp(x_d, drawn[:, 0], drawn[:, 1]) - np.interp(x, path[:, 0], path[:, 1]))
      return x_d, y

    cars = [(*self._place_car(x, y, car, is_lead, to_display), look, a, is_lead, born) for x, y, look, a, is_lead, born, car in cars]
    # the path stops at the nearest drawn car in our lane, whether the camera or the car's sensors reported it
    in_lane = [x for x, y, _, a, _, _ in cars if a > 0.5 and path.shape[0] >= 2 and abs(y - float(np.interp(x, drawn[:, 0], drawn[:, 1]))) < IN_LANE_Y]
    lead_disp_x = min(in_lane) if in_lane else None
    cars = [(x, float(self._spread(x, y)), look, a, is_lead, born) for x, y, look, a, is_lead, born in cars]

    # planned path: teal, from our front bumper to the (drawn) lead, or as far as the model plans
    if path.shape[0] >= 2 and (self.PATH_WHEN_OFF or status != UIStatus.DISENGAGED):
      end = float(min(path[-1, 0], 85.0))
      if lead_disp_x is not None:
        end = min(end, lead_disp_x - 0.5)
      self._draw_path(drawn, end)

    # cars: shadows on the road first, then the bodies far to near
    cc = sm['carControl']
    braking = sm['carState'].brakePressed or (cc.longActive and cc.actuators.accel < -0.5)
    y0 = float(np.interp(0.0, drawn[:, 0], drawn[:, 1])) if drawn.shape[0] >= 2 else 0.0
    lead_braking = self._lead_brake.x > 0.5
    bodies = []  # (centre x, draw call) for every car including ours, painted far to near
    # in park, the cars around us are ghosts or critters floating over their spots (the ParkedCharacters setting)
    parked = str(sm['carState'].gearShifter) == 'park'
    for x, y, (paint, body), a, is_lead, born in cars:
      near, far, most = FAR_BOOST
      k = 1.0 + (most - 1.0) * min(1.0, max(0.0, (x - near) / (far - near)))
      length = SHELL_SIZE[body][0]
      cx = x + length * k / 2  # keep the rear bumper where the sensors put it
      if parked:
        t = rl.get_time()
        phase = ghosts.phase_for(born)
        _, _, fh = ghosts.float_offset(t, phase)
        gx, gy, lift, fa = ghosts.fly_by(t, born, phase, cx, y, EGO_CENTER_X)  # now and then it swoops past us
        fh += lift
        self._shadow(gx, gy, a * fa * max(0.15, 1.0 - fh / 3.0), k * 0.8, length * 0.6)
        bodies.append((gx, lambda gx=gx, gy=gy, h=fh, a=a * fa, k=k, phase=phase:
                       self._draw_critter(gx, gy, h, a, k, phase)))
        continue
      self._shadow(cx, y, a, k, length)
      if is_lead:
        self._draw_lead_glow(cx, y, a, k)
      bodies.append((cx, lambda cx=cx, y=y, paint=paint, a=a, k=k, body=body, brake=is_lead and lead_braking:
                     self._draw_car(cx, y, paint, a * SHELL_ALPHA, brake, k, body)))
    self._shadow(EGO_CENTER_X, y0, 1.0, 1.0, EGO_LEN)
    bodies.append((EGO_CENTER_X, lambda: self._draw_car(EGO_CENTER_X, y0, EGO_LOWER, 1.0, braking, 1.0, 'ego')))
    sign_a = self._stop_sign_alpha.x
    if sign_a > 0.02:
      sx = self._sign_x.update(self._sign_distance())
      if sx > ego_front:
        x_d, _ = to_display(sx, 0.0)
        edge = edges[1]
        if edge.shape[0] >= 2:
          y_curb = float(np.interp(x_d, edge[:, 0], edge[:, 1])) + SIGN_CURB_OFFSET
        else:
          y_curb = (float(np.interp(x_d, drawn[:, 0], drawn[:, 1])) if drawn.shape[0] >= 2 else 0.0) + 3.5
        self._draw_stop_sign_post(x_d, y_curb, sign_a, SIGN_BOOST)
    for _, draw in sorted(bodies, key=lambda b: -b[0]):  # far to near, so a car beside or behind us overlaps ours correctly
      draw()
