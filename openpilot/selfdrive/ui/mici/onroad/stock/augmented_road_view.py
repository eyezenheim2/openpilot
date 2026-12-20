import json
import math
import time
import numpy as np
import raylib_nb as rl
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.mici.onroad import SIDE_PANEL_WIDTH
from openpilot.selfdrive.ui.mici.onroad.alert_renderer import AlertRenderer
from openpilot.selfdrive.ui.mici.onroad.blindspot_indicator import REAR_PREVIEW_PATH, RIGHT_PREVIEW_PATH, BlindspotIndicator
from openpilot.selfdrive.ui.mici.onroad.side_peek import SidePeek
from openpilot.selfdrive.ui.mici.onroad.pothole_sign import PotholeSign
from openpilot.selfdrive.ui.mici.onroad.temp_badge import TempBadge
from openpilot.selfdrive.ui.mici.onroad.speed_lock_border import SpeedLockBorder
from openpilot.selfdrive.ui.mici.onroad import net_badge
from openpilot.selfdrive.ui.mici.onroad.net_badge import NetBadge
from openpilot.selfdrive.ui.mici.onroad import bar_pages
from openpilot.selfdrive.ui.mici.onroad.brake_bar import BrakeBar
from openpilot.selfdrive.ui.mici.onroad.learning_bar import LearningRing
from openpilot.selfdrive.ui.mici.onroad.driver_state import DriverStateRenderer
from openpilot.selfdrive.ui.mici.onroad.status import StatusFade
from openpilot.selfdrive.ui.mici.onroad.stock.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.mici.onroad.stock.long_indicator import LongIndicator
from openpilot.selfdrive.ui.mici.onroad.stock.model_renderer import ModelRenderer
from openpilot.selfdrive.ui.mici.onroad.navigation import NavigationPanel, PANEL_WIDTH
from openpilot.selfdrive.ui.mici.onroad.stock.confidence_ball import ConfidenceBall
from openpilot.selfdrive.ui.mici.onroad.stock.cameraview import CameraView
from openpilot.selfdrive.ui.onroad.cameraview import CameraView as PlainCameraView
from openpilot.selfdrive.ui.mici.onroad.cabin_camera_dialog import CabinCameraView
from openpilot.system.ui.lib.application import FontWeight, gui_app, MousePos, MouseEvent, TextAlignment, TextAlignmentVertical
from openpilot.system.ui.widgets.label import UnifiedLabel
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.common.filter_simple import BounceFilter, FirstOrderFilter
from openpilot.common.transformations.camera import DEVICE_CAMERAS, DeviceCameraConfig, view_frame_from_device_frame
from openpilot.common.transformations.orientation import rot_from_euler
from enum import IntEnum

if gui_app.sunnypilot_ui():
  from openpilot.selfdrive.ui.mici.onroad.stock.hud_renderer_sp import HudRendererSP as HudRenderer
  from openpilot.selfdrive.ui.sunnypilot.ui_state import OnroadTimerStatus

OpState = log.SelfdriveState.OpenpilotState
CALIBRATED = log.ExtrinsicsCalibration.Status.calibrated
NARROW_ROAD_CAM = VisionStreamType.VISION_STREAM_NARROW_ROAD
WIDE_CAM = VisionStreamType.VISION_STREAM_WIDE_ROAD
VisualAlert = car.CarControl.HUDControl.VisualAlert
DM_ALERTS = ('driverDistracted2', 'driverDistracted3')
UNCOLORED_ALERTS = ('brakeHold', 'resumeRequired', 'laneChangeBlocked', 'driverUnresponsive1', 'driverUnresponsive2', 'driverUnresponsive3')
DEFAULT_DEVICE_CAMERA = DEVICE_CAMERAS["tici", "ar0231"]


WEBCAM_STATUS = '/dev/shm/webcam.json'  # webcam.py's state
RECORD_BUTTON_R = 34  # px: the selfie view's record button
SWITCH_S = 2.0  # s the recorder is off while it restarts for a new camera (the manager looks twice a second)
OFFSET_BAR_S = 5.0  # s the camera offset bar stays open after a tap (the top view's)
OFFSET_LIMIT = 0.50  # m, either way
SMART_CAMERA_ORDER = (3, 0, 1, 2)  # a tap in smart camera mode: all, road, wide, selfie (SmartCameraView)


class BookmarkState(IntEnum):
  HIDDEN = 0
  DRAGGING = 1
  TRIGGERED = 2

WIDE_CAM_MAX_SPEED = 5.0  # m/s (11 mph)
ROAD_CAM_MIN_SPEED = 10.0  # m/s (22 mph)

CAM_Y_OFFSET = 20
LEFT_COLUMN_WIDTH = 92


class BookmarkIcon(Widget):
  PEEK_THRESHOLD = 150 # If icon peeks out this much, snap it fully visible
  FULL_VISIBLE_OFFSET = 200  # How far onscreen when fully visible
  HIDDEN_OFFSET = -50  # How far offscreen when hidden

  def __init__(self, bookmark_callback):
    super().__init__()
    self._bookmark_callback = bookmark_callback
    self._icon = gui_app.texture("icons_mici/onroad/bookmark.png", 180, 180)
    self._filled_icon = gui_app.texture("icons_mici/onroad/bookmark_fill.png", 180, 180)
    self._offset_filter = BounceFilter(0.0, 0.1, 1 / gui_app.target_fps)
    self._active_alpha = FirstOrderFilter(0.0, 0.1, 1 / gui_app.target_fps)

    # State
    self._interacting = False
    self._state = BookmarkState.HIDDEN
    self._swipe_start_x = 0.0
    self._swipe_current_x = 0.0
    self._is_swiping = False
    self._is_swiping_left: bool = False
    self._triggered_time: float = 0.0
    self._triggered_duration = 1.5
    self._swipe_expired = False
    self.blocked = lambda: False  # the tap bar is open: its screens get the swipe, not the bookmark (bar_pages.py)

  def is_swiping_left(self) -> bool:
    """Check if currently swiping left (for scroller to disable)."""
    return self._is_swiping_left

  def interacting(self):
    interacting, self._interacting = self._interacting, False
    return interacting

  def _update_state(self):
    if self._state == BookmarkState.TRIGGERED and rl.get_time() - self._triggered_time >= self._triggered_duration:
      self._state = BookmarkState.HIDDEN
      self._swipe_expired = self._is_swiping

    swipe_offset = self._swipe_start_x - self._swipe_current_x
    armed = self._state == BookmarkState.DRAGGING and swipe_offset > self.PEEK_THRESHOLD
    if self._state == BookmarkState.DRAGGING:
      # Snap to the released position when armed, while allowing further dragging or cancellation.
      if armed:
        swipe_offset += self.FULL_VISIBLE_OFFSET - self.PEEK_THRESHOLD
      swipe_offset = min(swipe_offset, self.FULL_VISIBLE_OFFSET + 50)
      self._offset_filter.update(swipe_offset)

    elif self._state == BookmarkState.TRIGGERED:
      # Let another left swipe move the same bookmark.
      offset = self.FULL_VISIBLE_OFFSET
      if self._is_swiping and self._is_swiping_left:
        offset += min(swipe_offset, 50)
      self._offset_filter.update(offset)

    elif self._state == BookmarkState.HIDDEN:
      self._offset_filter.update(self.HIDDEN_OFFSET)

      if self._offset_filter.x < 1e-3:
        self._interacting = False

    self._active_alpha.update(float(armed or self._state == BookmarkState.TRIGGERED))

  def _handle_mouse_event(self, mouse_event: MouseEvent):
    if not ui_state.started:
      return
    if self.blocked() and self._state != BookmarkState.DRAGGING:
      self._is_swiping = self._is_swiping_left = False
      return

    if mouse_event.left_pressed:
      if self._state == BookmarkState.TRIGGERED:
        self._triggered_time = rl.get_time()
        self._triggered_duration = 0.5

      # Store relative position within widget
      self._swipe_start_x = mouse_event.pos.x
      self._swipe_current_x = mouse_event.pos.x
      self._is_swiping = True
      self._is_swiping_left = False
      self._swipe_expired = False

    elif mouse_event.left_down and self._is_swiping:
      self._swipe_current_x = mouse_event.pos.x
      swipe_offset = self._swipe_start_x - self._swipe_current_x
      self._is_swiping_left = swipe_offset > 0
      if self._is_swiping_left:
        self._interacting = True
        if self._state == BookmarkState.HIDDEN and not self._swipe_expired:
          self._state = BookmarkState.DRAGGING

    elif mouse_event.left_released:
      if self._is_swiping and self._state == BookmarkState.DRAGGING:
        swipe_distance = self._swipe_start_x - self._swipe_current_x

        # If peeking past threshold, transition to animating to fully visible and bookmark
        if swipe_distance > self.PEEK_THRESHOLD:
          self._state = BookmarkState.TRIGGERED
          self._triggered_time = rl.get_time()
          self._triggered_duration = 1.5
          self._bookmark_callback()
        else:
          # Otherwise, transition back to hidden
          self._state = BookmarkState.HIDDEN

      # Reset swipe state
      self._is_swiping = False
      self._is_swiping_left = False

  def _render(self, _):
    """Render the bookmark icon."""
    if self._offset_filter.x > 0:
      icon_x = self.rect.x + self.rect.width - round(self._offset_filter.x)
      icon_y = self.rect.y + (self.rect.height - self._icon.height) / 2  # Vertically centered
      for icon, alpha in ((self._icon, 1.0 - self._active_alpha.x), (self._filled_icon, self._active_alpha.x)):
        rl.draw_texture_ex(icon, rl.Vector2(icon_x, icon_y), 0.0, 1.0, rl.Color(255, 255, 255, round(255 * alpha)))


class AugmentedRoadView(CameraView):
  def __init__(self, bookmark_callback=None, stream_type: VisionStreamType = VisionStreamType.VISION_STREAM_NARROW_ROAD):
    super().__init__("camerad", stream_type)
    self._bookmark_callback = bookmark_callback
    self._set_placeholder_color(rl.BLACK)

    self.device_camera: DeviceCameraConfig | None = None
    self.view_from_calib = view_frame_from_device_frame.copy()
    self.view_from_wide_calib = view_frame_from_device_frame.copy()

    self._matrix_cache_key: tuple | None = None
    self._cached_matrix: np.ndarray | None = None
    self._content_rect = rl.Rectangle()
    self._last_click_time = 0.0

    # Bookmark icon with swipe gesture
    self._bookmark_icon = BookmarkIcon(bookmark_callback)
    self._brake_bar = BrakeBar()  # along the bottom edge: how hard the car is braking (brake_bar.py)
    self._learning_ring = LearningRing()  # left of the black box: the model's stops collected for a review (learning_bar.py)

    self._navigation = NavigationPanel()
    self._blindspot_indicator = BlindspotIndicator()  # side camera view, as on the car view
    self._right_view = BlindspotIndicator(RIGHT_PREVIEW_PATH)  # the right side camera, while signalling right
    self._rear_view = BlindspotIndicator(REAR_PREVIEW_PATH)  # the rear camera, after pushing the high-beam stalk
    self._side_peek = SidePeek(self._right_view, self._blindspot_indicator)  # a right swipe while engaged
    self._model_renderer = ModelRenderer()
    self._hud_renderer = HudRenderer()
    self._long_indicator = LongIndicator()
    self._alert_renderer = AlertRenderer()
    self._pothole_sign = PotholeSign()  # a known pothole coming up (the narrator says it; this view has no captions)
    self._temp_badge = TempBadge()  # the comma's temperature, top right
    self._speed_lock_border = SpeedLockBorder()
    self._net_badge = NetBadge()  # Wi-Fi and the dashcam uploading, left of the temperature
    self._driver_state_renderer = DriverStateRenderer(background=False)
    self._status = StatusFade(0.1)
    self._confidence_ball = ConfidenceBall()
    self._offroad_label = UnifiedLabel("start the car", 46, FontWeight.DISPLAY,
                                       text_color=rl.Color(255, 255, 255, 255),
                                       alignment=TextAlignment.LEFT,
                                       alignment_vertical=TextAlignmentVertical.TOP)
    self._offroad_sublabel = UnifiedLabel("to use sunnypilot", 40, FontWeight.ROMAN,
                                          text_color=rl.Color(255, 255, 255, int(255 * 0.65)),
                                          alignment=TextAlignment.LEFT)

    self._fade_texture = gui_app.texture("icons_mici/onroad/onroad_fade.png")
    self._smart_camera_since: float | None = None  # smart camera mode: when the REC started
    self._switch_until: float | None = None  # the recorder restarting for a new camera until then
    self._smart_camera_views: dict = {}  # its own plain camera views (no color grade), made the first time they're shown
    # the camera offset bar, as on the top view: a tap opens it for OFFSET_BAR_S, a tap on either half steps the offset
    self._control_press: tuple[float, float] | None = None
    self._offset_controls_until = 0.0
    self._camera_offset_value = float(ui_state.params.get("CameraOffset", return_default=True))
    self._bar_page = 0  # which of the bar's screens: camera offset, speaker volume (bar_pages.py)
    self._bookmark_icon.blocked = self._bar_open

  def _bar_open(self) -> bool:
    return ui_state.started and rl.get_time() < self._offset_controls_until

  def is_swiping_left(self) -> bool:
    """Check if currently swiping left (for scroller to disable). While the tap bar is open, its screens get the swipes;
    while engaged a right swipe is the side camera's (side_peek.py)."""
    return self._bookmark_icon.is_swiping_left() or self._bar_open() or self._side_peek.takes_swipe()

  def _update_state(self):
    super()._update_state()

    # update offroad label
    if ui_state.panda_type == log.PandaState.PandaType.unknown:
      self._offroad_label.set_text("openpilot starting")
      self._offroad_label.set_font_size(46)
      self._offroad_sublabel.set_text("system booting")
    elif ui_state.ignition and not ui_state.started:
      self._offroad_label.set_text("openpilot can't start")
      self._offroad_label.set_font_size(46)
      self._offroad_sublabel.set_text("check alerts")
    else:
      self._offroad_label.set_text("start the car")
      self._offroad_label.set_font_size(46)
      self._offroad_sublabel.set_text("to use sunnypilot")

  def _handle_mouse_press(self, mouse_pos: MousePos):
    self._control_press = (mouse_pos.x, mouse_pos.y)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    start, self._control_press = self._control_press, None
    # a right swipe while engaged: the side camera; a tap closes it
    if start is not None and not self._bar_open():
      dx, dy = mouse_pos.x - start[0], mouse_pos.y - start[1]
      if self._side_peek.swipe(dx, dy) or (abs(dx) <= 30 and abs(dy) <= 30 and self._side_peek.close()):
        self._bookmark_icon.interacting()  # clears it
        return
    # Don't trigger click callback if bookmark was triggered
    if self._bookmark_icon.interacting():
      return
    if ui_state.smart_camera_mode:  # smart camera mode: a tap goes to the next camera (swipe for the home screen)
      c, r = self._record_button()
      if self._selfie_view() and (mouse_pos.x - c.x) ** 2 + (mouse_pos.y - c.y) ** 2 <= (r + 12) ** 2:
        self._toggle_selfie_recording()  # the selfie view's record button
      else:
        self._next_smart_camera()
      return
    # the bar open: a left swipe to the next screen, a right swipe back (from camera offset: closes it)
    if self._bar_open() and start is not None:
      page = bar_pages.swipe(self._bar_page, mouse_pos.x - start[0], mouse_pos.y - start[1])
      if page is not None:
        if page < 0:
          self._offset_controls_until = 0.0
        else:
          self._bar_page = page
          self._offset_controls_until = rl.get_time() + OFFSET_BAR_S
        return
    # a tap while driving: the camera offset bar, as on the top view (a swipe still goes on to the home screen)
    if ui_state.started and start is not None and abs(mouse_pos.x - start[0]) <= 30 and abs(mouse_pos.y - start[1]) <= 30:
      now = rl.get_time()
      up = mouse_pos.x >= self.rect.x + self.rect.width / 2
      if now < self._offset_controls_until and self._bar_page:  # speaker volume: the left half down, the right half up
        bar_pages.step_volume(ui_state.params, up)
      elif now < self._offset_controls_until:  # the left half -0.01, the right half +0.01
        step = -0.01 if mouse_pos.x < self.rect.x + self.rect.width / 2 else 0.01
        value = float(ui_state.params.get("CameraOffset", return_default=True))
        value = round(max(-OFFSET_LIMIT, min(OFFSET_LIMIT, value + step)), 2)
        ui_state.params.put("CameraOffset", value)
        self._camera_offset_value = value
        self._model_renderer._camera_offset = value
      else:
        self._camera_offset_value = float(ui_state.params.get("CameraOffset", return_default=True))
        self._bar_page = 0
      self._offset_controls_until = now + OFFSET_BAR_S
      return
    super()._handle_mouse_release(mouse_pos)

  @staticmethod
  def _selfie_view() -> bool:
    return ui_state.selfie_cam_param or ui_state.wifi_webcam_param or ui_state.smart_camera_view == 2

  def _record_button(self) -> tuple[rl.Vector2, float]:
    """The selfie view's record button: bottom right."""
    r = RECORD_BUTTON_R
    return rl.Vector2(self.rect.x + self.rect.width - r - 18, self.rect.y + self.rect.height - r - 18), r

  @staticmethod
  def _set_selfie_recording(on: bool) -> None:
    if ui_state.selfie_recording != on:
      ui_state.params.put_bool("SelfieRecording", on)
      ui_state.selfie_recording = on

  def _toggle_selfie_recording(self) -> None:
    self._set_selfie_recording(not ui_state.selfie_recording)
    self._smart_camera_since = None  # REC from 0:00 when it starts

  def _next_smart_camera(self) -> None:
    """all -> road -> wide -> selfie (the driver camera) -> all. Selfie cam on: the tap leaves it, to all."""
    if ui_state.selfie_cam_param:
      ui_state.params.put_bool("SelfieCam", False)
      ui_state.selfie_cam_param = False
      new = SMART_CAMERA_ORDER[0]
    else:
      cur = ui_state.smart_camera_view
      new = SMART_CAMERA_ORDER[(SMART_CAMERA_ORDER.index(cur) + 1) % len(SMART_CAMERA_ORDER)] if cur in SMART_CAMERA_ORDER \
        else SMART_CAMERA_ORDER[0]
    ui_state.params.put("SmartCameraView", new)
    ui_state.smart_camera_view = new
    self._set_selfie_recording(False)  # selfie records only when its button is pressed again
    if ui_state.sentry_param:  # the recorder restarts with the new camera: a new recording, REC from 0:00
      ui_state.params.put_bool("SmartCameraSwitching", True)
      self._switch_until = time.monotonic() + SWITCH_S
      self._smart_camera_since = None

  def _render(self, rect: rl.Rectangle):
    # Offroad shows the side panel in its disengaged state with text in the camera area
    if not ui_state.started:
      rl.draw_rectangle_rec(self.rect, rl.BLACK)
      self._render_offroad_text(rl.Rectangle(self.rect.x + SIDE_PANEL_WIDTH, self.rect.y, self.rect.width - SIDE_PANEL_WIDTH, self.rect.height))
      self._hud_renderer.set_wheel_critical_icon(False)
      self._driver_state_renderer.set_warning(False)
      self._render_left_panel(False)
      return

    self._switch_stream_if_needed(ui_state.sm)

    # Update calibration before rendering
    self._update_calibration()

    if ui_state.smart_camera_mode:  # at home: just the road camera, full screen, and REC
      self._render_smart_camera()
      return
    self._smart_camera_since = None

    alert_to_render, not_animating_out = self._alert_renderer.will_render()
    show_navigation = ui_state.navigation_enabled and ui_state.nav_destination_set and alert_to_render is None

    # Create inner content area with border padding. Without navigation, the black side panel is on the left
    side_panel = 0 if show_navigation else SIDE_PANEL_WIDTH
    self._content_rect = rl.Rectangle(
      self.rect.x + side_panel,
      self.rect.y,
      self.rect.width - (PANEL_WIDTH if show_navigation else SIDE_PANEL_WIDTH),
      self.rect.height,
    )

    # Enable scissor mode to clip all rendering within content rectangle boundaries
    # This creates a rendering viewport that prevents graphics from drawing outside the border
    rl.begin_scissor_mode(
      int(self._content_rect.x),
      int(self._content_rect.y),
      int(self._content_rect.width),
      int(self._content_rect.height)
    )

    # Render the base camera view
    super()._render(self._content_rect)

    # Draw all UI overlays
    self._model_renderer.render(self._content_rect)

    # Fade out bottom of overlays for looks
    rl.draw_texture_ex(self._fade_texture, rl.Vector2(self._content_rect.x, self._content_rect.y), 0.0, 1.0, rl.WHITE)

    self._hud_renderer.set_can_draw_top_icons(alert_to_render is None)
    # critical alerts show a warning icon where the torque bar is
    self._hud_renderer.set_torque_bar_hidden(alert_to_render is not None and alert_to_render.status == log.SelfdriveState.AlertStatus.critical)
    showing = alert_to_render is not None and not not_animating_out
    event = alert_to_render.alert_type.split('/')[0] if showing else ''
    warning = showing and event not in UNCOLORED_ALERTS and (alert_to_render.status != log.SelfdriveState.AlertStatus.normal or
                                                             alert_to_render.visual_alert == VisualAlert.steerRequired)
    self._hud_renderer.set_wheel_critical_icon(warning and event not in DM_ALERTS)
    self._driver_state_renderer.set_warning(warning and event in DM_ALERTS and (ui_state.status != UIStatus.DISENGAGED or ui_state.always_on_dm))
    # blind-spot camera side view (BlindspotCamView): full screen while signaling left, under openpilot's alerts
    view = self._blindspot_indicator.view_mode(ui_state.params)
    left = view == 1 and ui_state.sm['carState'].leftBlinker
    self._blindspot_indicator.render_view(self._content_rect, view == 2 or left, full=left)
    # a right side camera (two or more cameras): full screen while signalling right; shown only while it's fresh
    right = view in (1, 2) and ui_state.sm['carState'].rightBlinker
    self._right_view.render_view(self._content_rect, right, full=True)
    # the rear camera, for a few seconds after pushing the high-beam stalk (the recorder writes it only then)
    cs = ui_state.sm['carState']
    self._rear_view.render_view(self._content_rect, view in (1, 2) and not (cs.leftBlinker or cs.rightBlinker), full=True)
    # a right swipe while engaged: the side camera for a while (side_peek.py)
    self._side_peek.render(self._content_rect, view in (1, 2) and (cs.leftBlinker or cs.rightBlinker))
    self._pothole_sign.hidden = alert_to_render is not None
    self._pothole_sign.render(self._content_rect)
    self._temp_badge.render(self._content_rect)
    self._net_badge.right = self._temp_badge.left
    self._net_badge.render(self._content_rect)
    if ui_state.started:
      self._learning_ring.render(self._net_badge.left - net_badge.GAP, self._content_rect.y + net_badge.MARGIN, ui_state.sm)
    self._alert_renderer.render(self._content_rect)
    self._hud_renderer.render(self._content_rect)

    if not show_navigation:
      self._confidence_ball.set_hidden(alert_to_render is not None and not not_animating_out)
      self._confidence_ball.render(self._content_rect)

    # a speed lock on: a purple edge (speed_lock_border.py), under openpilot's alerts
    self._speed_lock_border.render(self._content_rect, hidden=alert_to_render is not None)

    # Draw fake rounded border
    rl.draw_rectangle_rounded_lines_ex(self._content_rect, 0.2 * 1.02, 10, 50, rl.BLACK)

    # End clipping region
    rl.end_scissor_mode()

    self._render_left_panel(show_navigation)

    # Custom UI extension point - add custom overlays here
    # Use self._content_rect for positioning within camera bounds
    if show_navigation:
      self._navigation.render(rl.Rectangle(self._content_rect.x + self._content_rect.width, self.rect.y, PANEL_WIDTH, self.rect.height))

    self._draw_offset_controls()
    if ui_state.started:
      self._brake_bar.render(self.rect, ui_state.sm)
    self._bookmark_icon.render(self.rect)

  def _draw_offset_controls(self) -> None:
    """The camera offset bar, as on the top view: the value, - and + on either side, CAMERA OFFSET under it. Swiped to
    the speaker volume, that screen instead (bar_pages.py)."""
    now = rl.get_time()
    if now >= self._offset_controls_until:
      self._offset_controls_until = 0.0
      return
    if self._bar_page:
      bar_pages.draw_volume(ui_state.params, self.rect, gui_app.font(FontWeight.DISPLAY), measure_text_cached)
      return
    rect = self.rect
    height = min(rect.height * 0.80, max(160.0, rect.height * 0.40))
    top = rect.y + (rect.height - height) / 2
    rl.draw_rectangle_rec(rl.Rectangle(rect.x, top, rect.width, height), rl.BLACK)
    font = gui_app.font(FontWeight.DISPLAY)
    value = f"{self._camera_offset_value:+.2f}"
    measured = measure_text_cached(font, value, 82, 0)
    rl.draw_text_ex(font, value, rl.Vector2(rect.x + (rect.width - measured.x) / 2, top + height * 0.24), 82, 0, rl.WHITE)
    for symbol, x in (("-", rect.x + rect.width * 0.16), ("+", rect.x + rect.width * 0.84)):
      m = measure_text_cached(font, symbol, 68, 0)
      rl.draw_text_ex(font, symbol, rl.Vector2(x - m.x / 2, top + (height - m.y) / 2), 68, 0, rl.Color(0, 220, 80, 255))
    m = measure_text_cached(font, "CAMERA OFFSET", 22, 0)
    rl.draw_text_ex(font, "CAMERA OFFSET", rl.Vector2(rect.x + (rect.width - m.x) / 2, top + height * 0.72), 22, 0, rl.WHITE)
    bar_pages.draw_dots(rect, 0)

  def _render_smart_camera(self) -> None:
    """Smart camera mode (SmartCameraMode, at home): the road camera on the whole screen, no overlays, and a REC icon with the
    time recorded (loggerd records the camera as on a drive)."""
    now = time.monotonic()
    if self._switch_until is not None and now >= self._switch_until:
      self._switch_until = None
      ui_state.params.put_bool("SmartCameraSwitching", False)
    # at home: the selfie view records while its button is on, the other cameras with sentry on
    selfie = self._selfie_view()
    recording = (ui_state.selfie_recording if selfie else ui_state.sentry_param) and self._switch_until is None
    if not recording:
      self._smart_camera_since = None
    elif self._smart_camera_since is None:
      self._smart_camera_since = now
    self._content_rect = rl.Rectangle(self.rect.x, self.rect.y, self.rect.width, self.rect.height)
    r = self._content_rect
    rl.draw_rectangle_rec(r, rl.BLACK)
    rl.begin_scissor_mode(int(r.x), int(r.y), int(r.width), int(r.height))
    choice = 2 if (ui_state.selfie_cam_param or ui_state.wifi_webcam_param) else ui_state.smart_camera_view  # selfie / webcam
    if choice == 3:  # all: the road camera on the left half, wide and driver stacked on the right
      g = 2
      half_w, half_h = (r.width - g) / 2, (r.height - g) / 2
      panes = ((VisionStreamType.VISION_STREAM_NARROW_ROAD, rl.Rectangle(r.x, r.y, half_w, r.height), "ROAD"),
               (VisionStreamType.VISION_STREAM_WIDE_ROAD, rl.Rectangle(r.x + half_w + g, r.y, half_w, half_h), "WIDE"),
               (VisionStreamType.VISION_STREAM_CABIN, rl.Rectangle(r.x + half_w + g, r.y + half_h + g, half_w, half_h), "DRIVER"))
    else:
      stream = {1: VisionStreamType.VISION_STREAM_WIDE_ROAD, 2: VisionStreamType.VISION_STREAM_CABIN}.get(
        choice, VisionStreamType.VISION_STREAM_NARROW_ROAD)
      panes = ((stream, r, ""),)
    for stream, pane, label in panes:
      key = "selfie" if selfie else stream  # selfie: the cabin preview's own view, so the face box lines up
      view = self._smart_camera_views.get(key)
      if view is None:
        view = PlainCameraView("camerad", stream) if key != "selfie" else CabinCameraView("camerad", stream)
        view._set_placeholder_color(rl.BLACK)
        self._smart_camera_views[key] = view
      view.render(pane)
      if selfie:
        self._draw_face_box(pane)
      if label:
        lf = gui_app.font(FontWeight.BOLD)
        rl.draw_text_ex(lf, label, rl.Vector2(pane.x + 8, pane.y + pane.height - 24), 16, 0, rl.Color(255, 255, 255, 200))
    rl.end_scissor_mode()
    if ui_state.wifi_webcam_param:
      self._draw_webcam_status()
    elif selfie:
      self._draw_record_button(recording, now)
    if self._smart_camera_since is None:  # not recording (sentry off, or switching cameras): no REC
      return
    s = int(now - self._smart_camera_since)
    elapsed = f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
    font = gui_app.font(FontWeight.BOLD)
    size = 26
    tw = measure_text_cached(font, "REC " + elapsed, size, 0).x
    box = rl.Rectangle(self.rect.x + 14, self.rect.y + 14, 22 + 12 + tw + 18, 40)
    rl.draw_rectangle_rounded(box, 1.0, 16, rl.Color(0, 0, 0, 170))
    pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * 0.8)
    cx, cy = box.x + 22, box.y + box.height / 2
    rl.draw_circle(int(cx), int(cy), 10 + 4 * pulse, rl.Color(255, 40, 40, int(60 * pulse)))
    rl.draw_circle(int(cx), int(cy), 9, rl.Color(255, 40, 40, 255))
    rl.draw_text_ex(font, "REC " + elapsed, rl.Vector2(cx + 18, cy - size / 2), size, 0, rl.WHITE)

  def _draw_webcam_status(self) -> None:
    """WiFi webcam: the address to open on the computer (webcam.py writes its state), at the bottom."""
    try:
      with open(WEBCAM_STATUS) as f:
        st = json.load(f)
    except (OSError, ValueError):
      st = {}
    state, viewers = st.get("state", "starting"), int(st.get("viewers", 0) or 0)
    if state == "ready":
      text = f"Webcam: streaming to {viewers} viewer{'s' if viewers != 1 else ''}" if viewers else \
        f"Webcam: {st.get('url', '')}"
      color = rl.Color(40, 230, 90, 255) if viewers else rl.WHITE
    elif state == "error":
      text, color = "Webcam: couldn't start", rl.Color(255, 170, 0, 255)
    elif state == "no_wifi":
      text, color = "Webcam: connect the comma to Wi-Fi", rl.Color(255, 170, 0, 255)
    elif state == "restarting":
      text, color = "Webcam: no video, restarting the stream...", rl.Color(255, 170, 0, 255)
    elif state == "no_video":
      text, color = "Webcam: no video from the camera - reboot the comma", rl.Color(255, 90, 60, 255)
    else:
      text, color = "Webcam: starting...", rl.Color(200, 200, 200, 255)
    font = gui_app.font(FontWeight.BOLD)
    size = 20
    w = measure_text_cached(font, text, size, 0).x
    box = rl.Rectangle(self.rect.x + (self.rect.width - w) / 2 - 12, self.rect.y + self.rect.height - 40, w + 24, 30)
    rl.draw_rectangle_rounded(box, 1.0, 12, rl.Color(0, 0, 0, 170))
    rl.draw_text_ex(font, text, rl.Vector2(box.x + 12, box.y + 5), size, 0, color)

  @staticmethod
  def _draw_face_box(rect: rl.Rectangle) -> None:
    """Selfie view: a green box on your face while the driver monitoring model sees it (you're in the shot), "no face"
    when it doesn't. Placed as in the cabin camera preview (cabin_camera_dialog._draw_face_detection)."""
    sm = ui_state.sm
    if not sm.alive['driverStateV2']:
      return  # the model is still starting
    ds = sm['driverStateV2']
    data = ds.rightDriverData if ds.wheelOnRightProb > 0.5 else ds.leftDriverData
    font = gui_app.font(FontWeight.BOLD)
    if data.faceProb < 0.5:
      text = "no face"
      w = measure_text_cached(font, text, 24, 0).x
      rl.draw_text_ex(font, text, rl.Vector2(rect.x + (rect.width - w) / 2, rect.y + 14), 24, 0, rl.Color(200, 200, 200, 220))
      return
    face_x, face_y = data.facePosition
    face_std = max(data.faceOrientationStd[0], data.faceOrientationStd[1])
    alpha = 1.0 if face_std <= 0.15 else max(1.0 - (face_std - 0.15) * 3.5, 0.3)
    tici_x = 1080.0 - 1714.0 * face_x
    tici_y = -135.0 + (504.0 + abs(face_x) * 112.0) + (1205.0 - abs(face_x) * 724.0) * face_y
    cx = rect.x + rect.width / 2 + (tici_x - 1080.0) * 1.25 * rect.width / 2160.0
    cy = rect.y + rect.height / 2 + (tici_y - 540.0) * 1.25 * rect.height / 1080.0
    size = 95
    green = rl.Color(40, 230, 90, int(255 * alpha))
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(cx - size / 2, cy - size / 2, size, size), 0.2, 8, 4, green)

  def _draw_record_button(self, recording: bool, now: float) -> None:
    """A camera app's record button: a white ring with a red dot, a red square while recording."""
    c, r = self._record_button()
    rl.draw_circle_v(c, r, rl.Color(0, 0, 0, 110))
    rl.draw_ring(c, r - 5, r, 0, 360, 48, rl.WHITE)
    red = rl.Color(255, 40, 40, 255)
    if recording:
      s = r * 0.8
      rl.draw_rectangle_rounded(rl.Rectangle(c.x - s / 2, c.y - s / 2, s, s), 0.25, 8, red)
    else:
      rl.draw_circle_v(c, r - 10, red)

  def _render_offroad_text(self, rect: rl.Rectangle):
    rect = rl.Rectangle(rect.x + 8, rect.y + 8, rect.width - 16, rect.height - 16)
    if not self._offroad_sublabel.text:
      self._offroad_label.render(rect)
      return
    gap = 8
    label_h = self._offroad_label.get_content_height(int(rect.width))
    sub_h = self._offroad_sublabel.get_content_height(int(rect.width))
    y = rect.y
    self._offroad_label.render(rl.Rectangle(rect.x, y, rect.width, label_h))
    self._offroad_sublabel.render(rl.Rectangle(rect.x, y + label_h + gap, rect.width, sub_h))

  def _render_left_panel(self, show_navigation: bool):
    # DMoji, longitudinal indicator, and steering wheel are centered in the black side panel on the left,
    # or in a column along the left edge of the camera when navigation takes the side panel
    left_rect = rl.Rectangle(self._rect.x, self._rect.y, SIDE_PANEL_WIDTH, self._rect.height)
    if show_navigation:
      left_rect = rl.Rectangle(self._content_rect.x, self._content_rect.y, LEFT_COLUMN_WIDTH, self._content_rect.height)

    # Grey out DMoji when disengaged unless AlwaysOnDM is enabled. In the side panel nothing overlaps it, otherwise it hides under the set speed
    self._driver_state_renderer.set_should_draw(not show_navigation or not self._hud_renderer.drawing_top_icons())
    self._driver_state_renderer.set_dimmed(1.0 if not ui_state.started else 0.0 if ui_state.always_on_dm else self._status.weight(UIStatus.DISENGAGED))
    self._driver_state_renderer.set_show_under_alerts(not show_navigation)
    # the 52px cone is centered 36px from the top left
    dm_size = self._driver_state_renderer.rect.width
    self._driver_state_renderer.set_position(left_rect.x + (left_rect.width - dm_size) / 2, left_rect.y + 36 - dm_size / 2)
    self._driver_state_renderer.render()
    self._long_indicator.set_should_draw(not show_navigation or not self._hud_renderer.drawing_top_icons())
    self._long_indicator.set_has_lead(ui_state.started and self._model_renderer.has_lead)
    self._long_indicator.render(left_rect)
    self._hud_renderer.render_steering_wheel(left_rect)

  def close(self):
    self._navigation.close()
    super().close()

  def _switch_stream_if_needed(self, sm):
    if sm['carParams'].openpilotLongitudinalControl and WIDE_CAM in self.available_streams:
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
    cache_key = (
      ui_state.sm.recv_frame['extrinsicsCalibration'],
      int(self._content_rect.width),
      int(self._content_rect.height),
      self.stream_type,
      round(ui_state.sm['carState'].vEgo, 1),
    )

    if cache_key == self._matrix_cache_key and self._cached_matrix is not None:
      return self._cached_matrix

    # Get camera configuration
    device_camera = self.device_camera or DEFAULT_DEVICE_CAMERA
    is_wide_camera = self.stream_type == WIDE_CAM
    intrinsic = device_camera.wide_road.intrinsics if is_wide_camera else device_camera.narrow_road.intrinsics
    calibration = self.view_from_wide_calib if is_wide_camera else self.view_from_calib
    if is_wide_camera:
      zoom = 0.7 * 1.5
    else:
      zoom = np.interp(ui_state.sm['carState'].vEgo, [10, 30], [0.8, 1.0])

    # Calculate transforms for vanishing point
    inf_point = np.array([1000.0, 0.0, 0.0])
    calib_transform = intrinsic @ calibration
    kep = calib_transform @ inf_point

    # Calculate center points and dimensions
    w, h = self._content_rect.width, self._content_rect.height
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
        y_offset = np.clip((kep[1] / kep[2] - cy) * zoom + CAM_Y_OFFSET, -max_y_offset, max_y_offset)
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

    # built without rect.x/y so cache stays hot during scroll. ModelRenderer adds offset at draw time
    video_transform = np.array([
      [zoom, 0.0, (w / 2 - x_offset) - (cx * zoom)],
      [0.0, zoom, (h / 2 - y_offset) - (cy * zoom)],
      [0.0, 0.0, 1.0]
    ])
    self._model_renderer.set_transform(video_transform @ calib_transform)

    return self._cached_matrix

  def show_event(self):
    if gui_app.sunnypilot_ui():
      ui_state.reset_onroad_sleep_timer(OnroadTimerStatus.RESUME)

  def hide_event(self):
    if gui_app.sunnypilot_ui():
      ui_state.reset_onroad_sleep_timer(OnroadTimerStatus.PAUSE)


if __name__ == "__main__":
  gui_app.init_window("OnRoad Camera View")
  road_camera_view = AugmentedRoadView(lambda: None, stream_type=NARROW_ROAD_CAM)
  print("***press space to switch camera view***")
  try:
    for _ in gui_app.render():
      ui_state.update()
      if rl.is_key_released(rl.KeyboardKey.KEY_SPACE):
        if WIDE_CAM in road_camera_view.available_streams:
          stream = NARROW_ROAD_CAM if road_camera_view.stream_type == WIDE_CAM else WIDE_CAM
          road_camera_view.switch_stream(stream)
      road_camera_view.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
  finally:
    road_camera_view.close()
