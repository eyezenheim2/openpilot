import time

import numpy as np
import raylib_nb as rl
from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.ui import UI_BORDER_SIZE
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.onroad.alert_renderer import AlertRenderer
from openpilot.selfdrive.ui.onroad.blendful_button import BlendfulButton, ViewButton
from openpilot.selfdrive.ui.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.onroad.model_renderer import ModelRenderer
from openpilot.selfdrive.ui.onroad.cameraview import CameraView
from openpilot.selfdrive.ui.onroad.still_panels import StillPanels
from openpilot.selfdrive.ui.onroad.tap_bar import TapBar, TAP_MAX_MOVE
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.common.transformations.camera import DEVICE_CAMERAS, DeviceCameraConfig, view_frame_from_device_frame
from openpilot.common.transformations.orientation import rot_from_euler

if gui_app.sunnypilot_ui():
  from openpilot.selfdrive.ui.sunnypilot.onroad.alert_renderer import AlertRendererSP as AlertRenderer
  from openpilot.selfdrive.ui.sunnypilot.onroad.augmented_road_view import BORDER_COLORS_SP, AugmentedRoadViewSP
  from openpilot.selfdrive.ui.sunnypilot.onroad.hud_renderer import HudRendererSP as HudRenderer
  from openpilot.selfdrive.ui.sunnypilot.ui_state import OnroadTimerStatus

OpState = log.SelfdriveState.OpenpilotState
CALIBRATED = log.ExtrinsicsCalibration.Status.calibrated
NARROW_ROAD_CAM = VisionStreamType.VISION_STREAM_NARROW_ROAD
WIDE_CAM = VisionStreamType.VISION_STREAM_WIDE_ROAD
DEFAULT_DEVICE_CAMERA = DEVICE_CAMERAS["tici", "ar0231"]

BORDER_COLORS = {
  UIStatus.DISENGAGED: rl.Color(0x12, 0x28, 0x39, 0xFF),  # Blue for disengaged state
  UIStatus.OVERRIDE: rl.Color(0x89, 0x92, 0x8D, 0xFF),  # Gray for override state
  UIStatus.ENGAGED: rl.Color(0x16, 0x7F, 0x40, 0xFF),  # Green for engaged state
  **BORDER_COLORS_SP,
}

WIDE_CAM_MAX_SPEED = 5.0  # m/s (11 mph)
ROAD_CAM_MIN_SPEED = 10.0  # m/s (22 mph)
INF_POINT = np.array([1000.0, 0.0, 0.0])
# top view on this bigger screen: a lower, closer chase camera and the scene lower down, so the cars ahead show under the speed
# the driver monitoring icon: the comma four's (a person and the cone of where they look), 2.5x its 60 px like the four's
# other icons, at the top right where the 3X's experimental mode (wheel) button was
DM_SIZE = 150
DM_CENTER_FROM_TOP_RIGHT = (30 + 96, 30 + 96)  # the wheel button's centre: 30 px in, 192 px across
DM_ALERTS = ('driverDistracted2', 'driverDistracted3')  # the four's: these turn the icon orange
TOP_VIEW_CENTER_Y, TOP_VIEW_CAM_HEIGHT, TOP_VIEW_CAM_BACK = 0.64, 4.3, 8.5  # a little closer in on the car and lanes
TOP_VIEW_LANE_SPREAD = 1.35  # the lane lines drawn further out than they are, clear of our car
# a swipe right: the USB side camera full screen for a while (blindspotd makes its picture while PEEK_PATH says so)
SIDE_PEEK_S = 8.0
SIDE_SWIPE_MIN_DX = 150  # px to the right, and mostly sideways
# holding a finger on a button (BLENDFUL, SPEED LOCK ...) shows it much bigger until the finger lifts, and doesn't switch it
BUTTON_HOLD_S = 0.4
BUTTON_HOLD_MAX_S = 10.0  # in case the lift is never seen (the screen slept)
# Cam View (OnroadStyle 5, cam_view.py): the USB side cameras large, the road in a smaller picture under them
CAM_VIEW_STYLE = 5
# the VIEW button, on every screen: each tap the next of these (OnroadStyle), kept like a choice in the settings
VIEWS = (0, 1, 2, CAM_VIEW_STYLE)  # normal, Sunset Drive (gta), top view, Cam View
VIEW_HOLD_S = 2.0  # a tapped view holds this long before the setting is read again (it's written in the background)
ROAD_PEEK_S = 8.0  # a tap on its road: the car dashboard, the road full screen, for this long
SIDE_NO_PICTURE_S = 1.5  # no picture this long after the swipe: say so instead of showing nothing


class AugmentedRoadView(CameraView, AugmentedRoadViewSP):
  def __init__(self, stream_type: VisionStreamType = VisionStreamType.VISION_STREAM_NARROW_ROAD):
    CameraView.__init__(self, "camerad", stream_type)
    AugmentedRoadViewSP.__init__(self)
    self._set_placeholder_color(BORDER_COLORS[UIStatus.DISENGAGED])
    self._top_view = None  # the comma four's top view (OnroadStyle 2), made on first use
    self._top_view_failed = False  # set if the top view ever errors; we fall back to the camera view
    self._sunset = None  # Sunset Drive (OnroadStyle 1, sunset_drive.py), made on first use
    self._sunset_failed = False  # set if it ever errors; we fall back to the camera view
    self._press_pos: tuple[float, float] | None = None
    self._side_from, self._side_until = 0.0, 0.0  # the side camera peek (a swipe right), time.monotonic()
    self._peek_left = False  # the peek is of the left camera (its picture on the dashboard was tapped)
    self._side_views = None  # (right camera, left or only camera) views, made on first use
    self._four_icons = None  # the comma four's driving screen icons (four_icons.py), made on first use
    self._four_icons_failed = False  # set if they ever error: the screen goes on without them
    self._still = StillPanels()  # ready pictures of its side panels over Sunset Drive
    self._cluster = None  # the car dashboard screen (cluster_ui.py), made on first use
    self._cluster_failed = False  # set if it ever errors: the regular screen comes back
    self._cam_panel = None  # Cam View (cam_view.py), made on first use
    self._cam_failed = False  # set if it ever errors: the car dashboard instead
    self._cam_off_until = 0.0  # the car dashboard in place of Cam View until then, time.monotonic()
    self._cam_on = False  # Cam View drawn this frame
    self._view_pick: tuple[int, bool, float] | None = None  # VIEW was tapped: (OnroadStyle, with the dashboard, until)
    self._road_rect = rl.Rectangle()  # where the road camera is drawn: the whole view, or its place in Cam View
    self._hold_key, self._hold_from = "", 0.0  # the button under the finger and since when, time.monotonic()
    self._hold_lifted = False  # the finger just lifted from a button that was shown big
    self._tap_bar = TapBar()  # the camera offset / steer ratio / speaker volume bar, a tap opens it (tap_bar.py)
    self._blendful = BlendfulButton()  # beside the speed: a tap turns Blendful on or off (blendful_button.py)
    self._blendful_shown = False  # drawn last frame: not with the car dashboard, which has its own (panel_buttons.py)

    self.device_camera: DeviceCameraConfig | None = None
    self.view_from_calib = view_frame_from_device_frame.copy()
    self.view_from_wide_calib = view_frame_from_device_frame.copy()

    self._matrix_cache_key = (0, 0.0, 0.0, stream_type)
    self._cached_matrix: np.ndarray | None = None
    self._content_rect = rl.Rectangle()

    self.model_renderer = ModelRenderer()
    self._hud_renderer = HudRenderer()
    self.alert_renderer = AlertRenderer()
    from openpilot.selfdrive.ui.mici.onroad.driver_state import DriverStateRenderer as FourDriverState
    self.driver_state_renderer = FourDriverState(background=False)
    self.driver_state_renderer.set_rect(rl.Rectangle(0, 0, DM_SIZE, DM_SIZE))
    self.driver_state_renderer.load_icons()  # its icons are sized from its rect

  def _render(self, rect):
    # Only render when system is started to avoid invalid data access
    if not ui_state.started:
      return

    self._hold_view()
    self._switch_stream_if_needed(ui_state.sm)

    # Update calibration before rendering
    self._update_calibration()

    # Create inner content area with border padding
    self._content_rect = rl.Rectangle(
      rect.x + UI_BORDER_SIZE,
      rect.y + UI_BORDER_SIZE,
      rect.width - 2 * UI_BORDER_SIZE,
      rect.height - 2 * UI_BORDER_SIZE,
    )

    self._cam_on = self._prepare_cam_view()
    self._road_rect = self._cam_panel.road_rect(self._content_rect) if self._cam_on else self._content_rect
    self._hud_renderer.cam_view = self._cam_on

    # Sunset Drive (OnroadStyle 1) or the comma four's top view (2): a drawn scene from the model instead of the camera
    sunset = self._prepare_sunset()
    top_view = ui_state.onroad_style == 2 and not self._top_view_failed
    if top_view:
      try:
        if self._top_view is None:
          from openpilot.selfdrive.ui.mici.onroad.top_view import TopView
          self._top_view = TopView(center_y=TOP_VIEW_CENTER_Y, cam_height=TOP_VIEW_CAM_HEIGHT, cam_back=TOP_VIEW_CAM_BACK,
                                   lane_spread=TOP_VIEW_LANE_SPREAD, comma_lines=True)
        self._top_view.prepare(self._content_rect)
      except Exception:
        cloudlog.exception("top view failed, falling back to camera view")
        self._top_view_failed = True
        top_view = False

    # Enable scissor mode to clip all rendering within content rectangle boundaries
    # This creates a rendering viewport that prevents graphics from drawing outside the border
    self._scissor(self._content_rect)

    # a side / rear camera (signalling, or a swipe right) fills the view, under the speed, the icons and the alerts: the
    # road isn't drawn behind it, which took most of the frame's time and made the side camera lag (Dec 18 2026)
    camera = self._draw_four_icons(views=True) or self._draw_side_peek()
    if top_view and not camera:
      try:
        self._top_view.draw(self._content_rect)
      except Exception:
        cloudlog.exception("top view failed, falling back to camera view")
        self._top_view_failed = True
        top_view = False
    self._still.skip()
    if sunset and not camera:
      sunset = self._draw_sunset()
    if not top_view and not sunset and not camera:
      if self._cam_on:
        from openpilot.selfdrive.ui.onroad.cam_view import BACK
        rl.draw_rectangle_rec(self._content_rect, BACK)
        self._scissor(self._road_rect)
      # Render the base camera view
      super()._render(self._road_rect)

      # Draw all UI overlays
      self.model_renderer.render(self._road_rect)
      if self._cam_on:
        self._scissor(self._content_rect)
    if not camera and not self._cam_on:
      self._fade_alpha_filter.update(ui_state.status != UIStatus.DISENGAGED)
      self.draw_bottom_fade(self._content_rect, self._still.holes)
      self._draw_no_side_picture()
    self._hud_renderer.render(self._content_rect)
    # the car dashboard screen (cluster_ui.py); while a side / rear camera shows, its panels step aside for the picture
    cluster = ui_state.cluster_ui and self._draw_cluster(camera)
    self._draw_four_icons(overlays_only=cluster)
    self._draw_buttons(cluster)
    self._draw_big_button(cluster)
    self.alert_renderer.render(self._content_rect)
    self._draw_driver_state(in_cluster=cluster)

    # Custom UI extension point - add custom overlays here
    # Use self._content_rect for positioning within camera bounds

    # End clipping region
    rl.end_scissor_mode()

    # Draw colored border based on driving state
    self._draw_border(rect)

    # the tap bar last, across the whole screen: over the sidebar too
    if self._tap_bar.is_open(time.monotonic()):
      self._tap_bar.draw(self._content_rect, ui_state.params, self._learned_ratio())

  @staticmethod
  def _scissor(r: rl.Rectangle) -> None:
    rl.begin_scissor_mode(int(r.x), int(r.y), int(r.width), int(r.height))

  def _prepare_cam_view(self) -> bool:
    """True if Cam View is to be drawn: it's the view picked, and the dashboard isn't shown in its place."""
    if ui_state.onroad_style != CAM_VIEW_STYLE or self._cam_failed:
      return False
    try:
      if self._cam_panel is None:
        from openpilot.selfdrive.ui.onroad.cam_view import CamView
        self._cam_panel = CamView()
      self._cam_panel.sample()
    except Exception:
      cloudlog.exception("Cam View failed, the car dashboard instead")
      self._cam_failed = True
      return False
    return time.monotonic() >= self._cam_off_until

  def _dash(self):
    """What draws the panels and gets their taps: Cam View or the car dashboard (None before its first frame)."""
    return self._cam_panel if self._cam_on else self._cluster

  def _dash_failed(self) -> bool:
    return self._cam_failed if self._cam_on else self._cluster_failed

  def _prepare_sunset(self) -> bool:
    if ui_state.onroad_style != 1 or self._sunset_failed:
      return False
    try:
      if self._sunset is None:
        from openpilot.selfdrive.ui.onroad.sunset_drive import SunsetDrive
        self._sunset = SunsetDrive()
      self._sunset.prepare(self._content_rect)
      return True
    except Exception:
      return self._fail_sunset()

  def _draw_sunset(self) -> bool:
    try:
      self._still_panels()
      self._sunset.draw(self._content_rect, self._still.holes)
      return True
    except Exception:
      return self._fail_sunset()

  def _still_panels(self) -> None:
    """The dashboard's side panels over Sunset Drive as ready pictures (still_panels.py), when both are on."""
    if not ui_state.cluster_ui or self._cluster_failed:
      return
    from openpilot.selfdrive.ui.onroad.cluster_ui import ClusterUI, glass
    r = self._content_rect
    self._sunset.aim(r)

    def behind():
      self._sunset.draw_backdrop(r)
      self.draw_bottom_fade(r)

    key = (r.x, r.y, r.width, r.height, self._sunset.backdrop_key(), self.bottom_fade_alphas())
    self._still.begin(key, [ClusterUI.left_rect(r), ClusterUI.right_rect(r)], behind, glass)

  def _fail_sunset(self) -> bool:
    cloudlog.exception("Sunset Drive failed, falling back to camera view")
    self._still.skip()
    self._sunset_failed = True
    return False

  def _handle_mouse_press(self, mouse_pos):
    self._press_pos = (mouse_pos.x, mouse_pos.y)
    self._hold_key, self._hold_from = self._button_at(mouse_pos.x, mouse_pos.y), time.monotonic()
    self._hold_lifted = False

  def _handle_mouse_event(self, mouse_event):
    # comes before _handle_mouse_release, and also when the finger lifts or slides off the view
    if not self._hold_key:
      return
    big = self._big_button(time.monotonic())
    if mouse_event.left_released:
      self._hold_lifted, self._hold_key = bool(big), ""
    elif not big and self._press_pos is not None and max(abs(mouse_event.pos.x - self._press_pos[0]),
                                                         abs(mouse_event.pos.y - self._press_pos[1])) > TAP_MAX_MOVE:
      self._hold_key = ""  # a swipe that started on a button

  def _button_at(self, x: float, y: float) -> str:
    """The button at x, y ("" for none)."""
    if not ui_state.started:
      return ""
    try:
      if self._blendful_shown:
        now = time.monotonic()
        under_bar = self._tap_bar.is_open(now) and self._tap_bar.covers(self._content_rect, y)
        return "Blendful" if not under_bar and self._blendful.hit(x, y, self._content_rect) else ""
      if self._dash() is not None and not self._dash_failed():
        return self._dash().button_hit(self._content_rect, x, y) or ""
    except Exception:
      cloudlog.exception("finding the held button failed")
    return ""

  def _big_button(self, now: float) -> str:
    """The button to show big ("" for none): held long enough."""
    return self._hold_key if BUTTON_HOLD_S <= now - self._hold_from < BUTTON_HOLD_MAX_S else ""

  def _draw_big_button(self, cluster: bool) -> None:
    key = self._big_button(time.monotonic())
    if not key:
      return
    try:
      if cluster:
        self._dash().draw_big_button(self._content_rect, key)
      elif self._blendful_shown:
        self._blendful.draw_big(self._content_rect)
    except Exception:
      cloudlog.exception("showing the held button failed")
      self._hold_key = ""

  def _handle_mouse_release(self, mouse_pos):
    # the tap bar open: a sideways swipe changes its screen and a tap its value (tap_bar.py). Otherwise a swipe right
    # opens the side camera; a tap closes it, or else does what a tap always did (the sidebar) and opens the tap bar.
    # The tap acts when the finger lifts rather than when it lands, so a swipe doesn't also open the sidebar.
    start, self._press_pos = self._press_pos, None
    if self._hold_lifted:  # it was held to read it, not tapped
      self._hold_lifted = False
      return
    now = time.monotonic()
    dx = dy = 0.0
    if start is not None:
      dx, dy = mouse_pos.x - start[0], mouse_pos.y - start[1]
      if self._tap_bar.is_open(now) and self._tap_bar.swipe(now, dx, dy):
        return
      if ui_state.started and dx >= SIDE_SWIPE_MIN_DX and dx > 2 * abs(dy):
        self._tap_bar.close()
        self._set_side_peek(now, now + SIDE_PEEK_S)
        return
    if now < self._side_until:
      self._set_side_peek(now, 0.0)
      return
    if abs(dx) > TAP_MAX_MOVE or abs(dy) > TAP_MAX_MOVE:  # some other swipe: nothing
      return
    # the car dashboard's FOLLOW DISTANCE tiles (a tap steps that bar closer) and buttons (a tap switches one), nothing else
    if ui_state.started and ui_state.cluster_ui and self._dash() is not None and not self._dash_failed():
      try:
        if self._dash().nav_tap(self._content_rect, mouse_pos.x, mouse_pos.y):
          self._tap_bar.close()
          return
        if self._cam_view_tap(now, mouse_pos.x, mouse_pos.y):
          return
        if self._dash().follow_tap(self._content_rect, mouse_pos.x, mouse_pos.y, ui_state.params):
          return
        if side := self._dash().side_cam_tap(self._content_rect, mouse_pos.x, mouse_pos.y):
          self._tap_bar.close()
          self._set_side_peek(now, now + SIDE_PEEK_S, left=side == "left")
          return
        if self._dash().button_tap(self._content_rect, mouse_pos.x, mouse_pos.y):
          if (offset := self._dash().buttons.take_offset()) is not None:  # the drawn path moves with it at once
            self.model_renderer._camera_offset = offset
          return
      except Exception:
        cloudlog.exception("dashboard tap failed")
    under_bar = self._tap_bar.is_open(now) and self._tap_bar.covers(self._content_rect, mouse_pos.y)
    if ui_state.started and self._blendful_shown and not under_bar:
      if self._blendful.tap(now, mouse_pos.x, mouse_pos.y, self._content_rect):
        return
      if ViewButton.hit(mouse_pos.x, mouse_pos.y, self._content_rect):
        self._next_view(now)
        return
    if self._tap_bar.is_open(now):
      offset = self._tap_bar.tap(now, mouse_pos.x, self._content_rect, ui_state.params, self._learned_ratio(),
                                 ui_state.sm['carState'].vEgo)
      if offset is not None:
        self.model_renderer._camera_offset = offset
      return
    self._open_menu(now)

  def _cam_view_tap(self, now: float, x: float, y: float) -> bool:
    """VIEW: the next onroad view. Cam View's road: the car dashboard for a while, or until its CAMS is tapped. True if the
    tap was on one."""
    if self._cam_on:
      what = self._cam_panel.view_tap(self._content_rect, x, y)
      if what == "view":
        self._next_view(now)
      elif what:
        self._tap_bar.close()
        self._cam_off_until = now + ROAD_PEEK_S
      return bool(what)
    if self._cluster is not None and self._cluster.view_button_tap(self._content_rect, x, y):
      if self._cam_peek():
        self._tap_bar.close()
        self._cam_off_until = 0.0
      else:
        self._next_view(now)
      return True
    return False

  def _cam_peek(self) -> bool:
    """The car dashboard shows in place of Cam View, for a while."""
    return ui_state.onroad_style == CAM_VIEW_STYLE and not self._cam_failed

  def _next_view(self, now: float) -> None:
    """The VIEW button: the next onroad view, skipping one that failed on this drive."""
    failed = {1: self._sunset_failed, 2: self._top_view_failed, CAM_VIEW_STYLE: self._cam_failed}
    views = [v for v in VIEWS if not failed.get(v)]
    style = next((v for v in views if v > ui_state.onroad_style), views[0])
    self._tap_bar.close()
    self._cam_off_until = 0.0
    self._view_pick = (style, ui_state.params.get_bool("ClusterUI") or style == CAM_VIEW_STYLE, now + VIEW_HOLD_S)
    self._hold_view()
    ui_state.params.put("OnroadStyle", style)

  def _hold_view(self) -> None:
    """The view just picked with VIEW, until the setting read back has it."""
    if self._view_pick is None:
      return
    style, cluster, until = self._view_pick
    if time.monotonic() >= until:
      self._view_pick = None
      return
    ui_state.onroad_style, ui_state.cluster_ui = style, cluster

  def _open_menu(self, now: float) -> None:
    """Open or close the sidebar, and open the tap bar."""
    if self._click_callback is not None:
      self._click_callback()
    if ui_state.started:
      self._tap_bar.open(now)

  def _draw_buttons(self, cluster: bool) -> None:
    """The BLENDFUL and VIEW buttons beside the speed (the car dashboard draws its own), and why a tap on a button did
    nothing, if it did."""
    now = time.monotonic()
    self._blendful_shown = not cluster
    if self._blendful_shown:
      self._blendful.render(now, self._content_rect)
      ViewButton.draw(self._content_rect)
    if message := (self._dash().buttons if cluster else self._blendful).message(now):
      self._draw_side_message(message, rl.WHITE)

  @staticmethod
  def _learned_ratio() -> float:
    """The steer ratio openpilot has learned (paramsd), 0 until it has one: the tap bar's STEER RATIO."""
    sm = ui_state.sm
    return float(sm['vehicleParameters'].steerRatio) if sm.valid['vehicleParameters'] else 0.0

  def _set_side_peek(self, now: float, until: float, left: bool = False) -> None:
    from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import PEEK_PATH
    self._side_from, self._side_until, self._peek_left = now, until, left
    try:
      with open(PEEK_PATH, 'w') as f:
        f.write(f"{until:.3f}" + (" left" if left else ""))
    except OSError:
      pass

  def _side_cameras(self):
    if self._side_views is None:
      from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import BlindspotIndicator, PREVIEW_PATH, RIGHT_PREVIEW_PATH
      self._side_views = (BlindspotIndicator(RIGHT_PREVIEW_PATH), BlindspotIndicator(PREVIEW_PATH))
    return self._side_views

  def _fresh_side_cameras(self) -> tuple:
    """(left, right): the side cameras' views that have a picture now, None for one that hasn't."""
    try:
      right, left = self._side_cameras()
      if self._cam_on:
        from openpilot.selfdrive.ui.onroad.cam_view import STALE_S
        return left if left.fresh(STALE_S) else None, right if right.fresh(STALE_S) else None
      return left if left.fresh() else None, right if right.fresh() else None
    except Exception:
      cloudlog.exception("reading the side cameras' pictures failed")
      return None, None

  def _draw_side_peek(self) -> bool:
    """The side camera full screen after a swipe right, under the speed and openpilot's alerts. True while its picture
    shows."""
    now = time.monotonic()
    if now >= self._side_until:
      return False
    right, left = self._side_cameras()
    first, second = (left, right) if self._peek_left else (right, left)
    return first.render_view(self._content_rect, True, full=True) or second.render_view(self._content_rect, True, full=True)

  def _draw_no_side_picture(self) -> None:
    """Over the road, after a swipe right that brought no picture."""
    now = time.monotonic()
    if now < self._side_until and now - self._side_from >= SIDE_NO_PICTURE_S:
      self._draw_side_message("No side camera picture")

  def _dm_state(self) -> tuple[bool, bool]:
    """(warning, active) for the driver monitoring icon: active while engaged (or always-on driver monitoring), warning
    with a driver-distracted alert."""
    ss = ui_state.sm['selfdriveState']
    active = ui_state.status != UIStatus.DISENGAGED or ui_state.always_on_dm
    showing = ss.alertSize != log.SelfdriveState.AlertSize.none
    return showing and ss.alertType.split('/')[0] in DM_ALERTS and active, active

  def _draw_driver_state(self, in_cluster: bool = False) -> None:
    """The comma four's driver monitoring icon at the top right, as on the four: grey while disengaged (unless always-on
    driver monitoring), orange with a driver-distracted alert, and shown under openpilot's alerts too. On the car
    dashboard screen it sits at the top of the right panel."""
    dm = self.driver_state_renderer
    warning, active = self._dm_state()
    dm.set_should_draw(True)
    dm.set_show_under_alerts(True)
    dm.set_dimmed(0.0 if active else 1.0)
    dm.set_warning(warning)
    r = self._content_rect
    if in_cluster:
      from openpilot.selfdrive.ui.onroad.cluster_ui import ClusterUI
      dash = self._dash() if self._dash().panels_shown else ClusterUI  # a camera filling the screen: at the top right
      dm.set_position(*dash.dm_position(r, DM_SIZE))
    else:
      dm.set_position(r.x + r.width - DM_CENTER_FROM_TOP_RIGHT[0] - DM_SIZE / 2, r.y + DM_CENTER_FROM_TOP_RIGHT[1] - DM_SIZE / 2)
    dm.render()

  def _draw_cluster(self, camera: bool = False) -> bool:
    """The car dashboard screen's panels (cluster_ui.py). False if it isn't drawn (an error turns it off for this
    drive, and the regular screen comes back)."""
    if self._dash_failed():
      return False
    try:
      if self._cluster is None:
        from openpilot.selfdrive.ui.onroad.cluster_ui import ClusterUI
        self._cluster = ClusterUI()
      self._cluster.view_button = "CAMS" if self._cam_peek() else "VIEW"
      warning, active = self._dm_state()
      # the side cameras' newest pictures, each for the panel on its side (none while a camera fills the view)
      side_cams = (None, None) if camera else self._fresh_side_cameras()
      self._dash().render(self._content_rect, self._hud_renderer, warning, active, camera=camera,
                           still=self._still if self._still.holes else None, side_cams=side_cams)
      if any(side_cams):
        self._new_frame = True  # rl.cpu.nv12 keeps the last picture it drew: the side camera's, not the road's
      return True
    except Exception:
      if self._cam_on:
        cloudlog.exception("Cam View failed, the car dashboard instead")
        self._cam_failed = True  # from the next frame
        self._scissor(self._content_rect)
        return False
      cloudlog.exception("the car dashboard screen failed, back to the regular screen")
      self._cluster_failed = True
      self._hud_renderer.cluster_failed = True  # the HUD draws the regular speed again
      return False

  def _draw_four_icons(self, views: bool = False, overlays_only: bool = False) -> bool:
    """The comma four's icons (temperature, battery, date, clock, PRNDL, brake %...), under openpilot's alerts; with
    `views`, its side and rear camera pictures instead (drawn first, under everything else)."""
    if self._four_icons_failed:
      return False
    try:
      if self._four_icons is None:
        from openpilot.selfdrive.ui.onroad.four_icons import FourIcons
        self._four_icons = FourIcons()
      if views:
        return self._four_icons.render_views(self._content_rect)
      sm = ui_state.sm
      alert = sm['selfdriveState'].alertSize != log.SelfdriveState.AlertSize.none
      self._four_icons.render(self._content_rect, alert, sm['radarState'].leadOne.present, overlays_only=overlays_only)
    except Exception:
      cloudlog.exception("the comma four's icons failed, the screen goes on without them")
      self._four_icons_failed = True
    return False

  def _draw_side_message(self, text: str, color: rl.Color | None = None) -> None:
    font = gui_app.font(FontWeight.BOLD)
    size = 60
    m = measure_text_cached(font, text, size)
    r = self._content_rect
    box = rl.Rectangle(r.x + (r.width - m.x) / 2 - 40, r.y + r.height / 2 - m.y / 2 - 24, m.x + 80, m.y + 48)
    rl.draw_rectangle_rounded(box, 0.4, 10, rl.Color(0, 0, 0, 200))
    rl.draw_text_ex(font, text, rl.Vector2(box.x + 40, box.y + 24), size, 0, color or rl.Color(255, 176, 0, 255))

  def _draw_border(self, rect: rl.Rectangle):
    rl.draw_rectangle_lines_ex(rect, UI_BORDER_SIZE, rl.BLACK)
    border_roundness = 0.12
    border_color = BORDER_COLORS.get(ui_state.status, BORDER_COLORS[UIStatus.DISENGAGED])
    border_rect = rl.Rectangle(rect.x + UI_BORDER_SIZE, rect.y + UI_BORDER_SIZE,
                               rect.width - 2 * UI_BORDER_SIZE, rect.height - 2 * UI_BORDER_SIZE)
    rl.draw_rectangle_rounded_lines_ex(border_rect, border_roundness, 10, UI_BORDER_SIZE, border_color)
    # no purple border for the speed lock on the 3X: the speed turns purple with a padlock instead (hud_renderer.py)

  def _switch_stream_if_needed(self, sm):
    if sm['selfdriveState'].experimentalMode and sm['carParams'].openpilotLongitudinalControl and WIDE_CAM in self.available_streams:
      v_ego = sm['carState'].vEgo
      if v_ego < WIDE_CAM_MAX_SPEED:
        target = WIDE_CAM
      elif v_ego > ROAD_CAM_MIN_SPEED:
        target = NARROW_ROAD_CAM
      else:
        # Hysteresis zone - keep current stream
        target = self.stream_type
    else:
      target = NARROW_ROAD_CAM

    if self.stream_type != target:
      self.switch_stream(target)

  def _update_calibration(self):
    # Update device camera if not already set
    sm = ui_state.sm
    if not self.device_camera and sm.seen['narrowRoadCameraState'] and sm.seen['deviceState']:
      self.device_camera = DEVICE_CAMERAS[(str(sm['deviceState'].deviceType), str(sm['narrowRoadCameraState'].sensor))]

    # Check if camera calibration data is available and valid
    if not (sm.updated["extrinsicsCalibration"] and sm.valid['extrinsicsCalibration']):
      return

    calib = sm['extrinsicsCalibration']
    if len(calib.rpyCalib) != 3 or calib.calStatus != CALIBRATED:
      return

    # Update view_from_calib matrix
    device_from_calib = rot_from_euler(calib.rpyCalib)
    self.view_from_calib = view_frame_from_device_frame @ device_from_calib

    # Update wide calibration if available
    if hasattr(calib, 'wideFromDeviceEuler') and len(calib.wideFromDeviceEuler) == 3:
      wide_from_device = rot_from_euler(calib.wideFromDeviceEuler)
      self.view_from_wide_calib = view_frame_from_device_frame @ wide_from_device @ device_from_calib

  def _calc_frame_matrix(self, rect: rl.Rectangle) -> np.ndarray:
    # Check if we can use cached matrix
    cache_key = (
      ui_state.sm.recv_frame['extrinsicsCalibration'],
      self._road_rect.width,
      self._road_rect.height,
      self.stream_type,
    )
    if cache_key == self._matrix_cache_key and self._cached_matrix is not None:
      return self._cached_matrix

    # Get camera configuration
    device_camera = self.device_camera or DEFAULT_DEVICE_CAMERA
    is_wide_camera = self.stream_type == WIDE_CAM
    intrinsic = device_camera.wide_road.intrinsics if is_wide_camera else device_camera.narrow_road.intrinsics
    calibration = self.view_from_wide_calib if is_wide_camera else self.view_from_calib
    zoom = 2.0 if is_wide_camera else 1.1
    horizon = 0.5  # how far down the view the vanishing point sits
    if self._cam_on:  # as wide a view as on the whole screen
      from openpilot.selfdrive.ui.onroad.cam_view import ROAD_HORIZON
      zoom, horizon = zoom * self._road_rect.width / self._content_rect.width, ROAD_HORIZON

    # Calculate transforms for vanishing point
    calib_transform = intrinsic @ calibration
    kep = calib_transform @ INF_POINT

    # Calculate center points and dimensions
    x, y = self._road_rect.x, self._road_rect.y
    w, h = self._road_rect.width, self._road_rect.height
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]

    # Ensure zoom views the whole area
    zoom = max(zoom, w / (2 * cx), h / (2 * cy))

    # Calculate max allowed offsets with margins
    margin = 5
    max_x_offset = max(0.0, cx * zoom - w / 2 - margin)
    max_y_offset = max(0.0, cy * zoom - h / 2 - margin)

    # Calculate and clamp offsets to prevent out-of-bounds issues
    try:
      if abs(kep[2]) > 1e-6:
        x_offset = np.clip((kep[0] / kep[2] - cx) * zoom, -max_x_offset, max_x_offset)
        y_offset = np.clip((kep[1] / kep[2] - cy) * zoom + (0.5 - horizon) * h, -max_y_offset, max_y_offset)
      else:
        x_offset, y_offset = 0, 0
    except (ZeroDivisionError, OverflowError):
      x_offset, y_offset = 0, 0

    # Cache the computed transformation matrix to avoid recalculations
    self._matrix_cache_key = cache_key
    self._cached_matrix = np.array([
      [zoom * 2 * cx / w, 0, -x_offset / w * 2],
      [0, zoom * 2 * cy / h, -y_offset / h * 2],
      [0, 0, 1.0]
    ])

    video_transform = np.array([
      [zoom, 0.0, (w / 2 + x - x_offset) - (cx * zoom)],
      [0.0, zoom, (h / 2 + y - y_offset) - (cy * zoom)],
      [0.0, 0.0, 1.0]
    ])
    self.model_renderer.set_transform(video_transform @ calib_transform)

    return self._cached_matrix

  def show_event(self):
    if gui_app.sunnypilot_ui():
      ui_state.reset_onroad_sleep_timer(OnroadTimerStatus.RESUME)

  def hide_event(self):
    if gui_app.sunnypilot_ui():
      ui_state.reset_onroad_sleep_timer(OnroadTimerStatus.PAUSE)


if __name__ == "__main__":
  gui_app.init_window("OnRoad Camera View")
  road_camera_view = AugmentedRoadView(NARROW_ROAD_CAM)
  gui_app.push_widget(road_camera_view)
  print("***press space to switch camera view***")
  try:
    for _ in gui_app.render():
      ui_state.update()
      if rl.is_key_released(rl.KeyboardKey.KEY_SPACE):
        if WIDE_CAM in road_camera_view.available_streams:
          stream = NARROW_ROAD_CAM if road_camera_view.stream_type == WIDE_CAM else WIDE_CAM
          road_camera_view.switch_stream(stream)
  finally:
    road_camera_view.close()
