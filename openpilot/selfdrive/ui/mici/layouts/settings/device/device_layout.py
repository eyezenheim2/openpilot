import os
import threading
import raylib_nb as rl
from collections.abc import Callable
from typing import Union

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.time_helpers import system_time_valid
from openpilot.selfdrive.ui.mici.layouts.settings.device.prime import PrimeScroller
from openpilot.system.ui.widgets.scroller import NavRawScrollPanel, NavScroller
from openpilot.selfdrive.ui.mici.widgets.info import InfoLayoutMici
from openpilot.selfdrive.ui.mici.widgets.button import BigButton, BigCircleButton, BigToggle, BigParamControl, BigMultiParamToggle

SMART_CAMERA_VIEWS = ("road", "wide", "driver", "all")  # SmartCameraView: 0, 1, 2, 3
GO_LIVE_LAYOUTS = ("forward", "grid", "selfie")  # GoLiveLayout: 0, 1, 2 (selfdrive/dashcam/go_live.py)
from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog, BigConfirmationDialog, BigInputDialog
from openpilot.selfdrive.voice.intents import DEFAULT_WAKE, WAKE_PARAM, wake_words
from openpilot.selfdrive.voice.wake_train import TAKES, TRAIN_PARAM
from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialogBase
from openpilot.selfdrive.ui.mici.onroad.cabin_camera_dialog import CabinCameraDialog
from openpilot.selfdrive.ui.mici.layouts.onboarding import TrainingGuide, TermsPage
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.system.ui.lib.application import gui_app, MousePos
from openpilot.system.ui.lib.multilang import tr
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.system.ui.widgets.html_render import HtmlRenderer
from openpilot.system.athena.registration import UNREGISTERED_DONGLE_ID


class WakeTrainDialog(BigDialogBase):
  """The box that pops up when "record my trigger words" is turned on: voiced's recording, live. Swipe it away any
  time; the recording goes on until it's done or the toggle's turned off."""
  def __init__(self, wake: str):
    super().__init__()
    self._wake = wake

  def _render(self, rect):
    import time
    from openpilot.selfdrive.ui.mici.onroad.voice_overlay import draw_train_box, read_state
    s = read_state()
    draw_train_box(rect, s, time.monotonic(), self._wake)
    if s.get("train", {}) is None and not ui_state.params.get_bool(TRAIN_PARAM) and s.get("on"):
      self.dismiss()  # turned off (or done and shown): the box goes


class ReviewTermsPage(TermsPage, NavScroller):
  """TermsPage with NavWidget swipe-to-dismiss for reviewing in device settings."""
  def __init__(self):
    super().__init__(on_accept=self.dismiss, on_decline=self.dismiss)
    self._terms_header.set_visible(False)
    self._must_accept_card.set_visible(False)
    self._accept_button.set_visible(False)
    self._decline_button.set_visible(False)


class ReviewTrainingGuide(TrainingGuide):
  def show_event(self):
    super().show_event()
    device.set_override_interactive_timeout(300)

  def hide_event(self):
    super().hide_event()
    device.set_override_interactive_timeout(None)
    ui_state.params.put_bool("IsDriverViewEnabled", False)


class MiciFccModal(NavRawScrollPanel):
  def __init__(self, file_path: str | None = None, text: str | None = None):
    super().__init__()
    self._content = HtmlRenderer(file_path=file_path, text=text)
    self._fcc_logo = gui_app.texture("icons_mici/settings/device/fcc_logo.png", 76, 64)

  def _render(self, rect: rl.Rectangle):
    content_height = self._content.get_total_height(int(rect.width))
    content_height += self._fcc_logo.height + 20

    scroll_content_rect = rl.Rectangle(rect.x, rect.y, rect.width, content_height)
    scroll_offset = round(self._scroll_panel.update(rect, scroll_content_rect.height))

    fcc_pos = rl.Vector2(rect.x + 20, rect.y + 20 + scroll_offset)

    scroll_content_rect.y += scroll_offset + self._fcc_logo.height + 20
    self._content.render(scroll_content_rect)

    rl.draw_texture_ex(self._fcc_logo, fcc_pos, 0.0, 1.0, rl.WHITE)


def _engaged_confirmation_click(callback: Callable, action_text: str, icon: rl.Texture, exit_on_confirm: bool = True, red: bool = False):
  if not ui_state.engaged:
    def confirm_callback():
      # Check engaged again in case it changed while the dialog was open
      # TODO: if true, we stay on the dialog if not exit_on_confirm until normal onroad timeout
      if not ui_state.engaged:
        callback()

    gui_app.push_widget(BigConfirmationDialog(f"slide to\n{action_text.lower()}", icon, confirm_callback, exit_on_confirm=exit_on_confirm, red=red))
  else:
    gui_app.push_widget(BigDialog("", f"Disengage to {action_text}"))


class EngagedConfirmationCircleButton(BigCircleButton):
  def __init__(self, title: str, icon: rl.Texture, callback: Callable[[], None], exit_on_confirm: bool = True,
               red: bool = False, icon_offset: tuple[int, int] = (0, 0), *, description: str = ""):
    super().__init__(icon, red, icon_offset, description=description, title=title)
    self.set_click_callback(lambda: _engaged_confirmation_click(callback, title, icon, exit_on_confirm=exit_on_confirm, red=red))


class EngagedConfirmationButton(BigButton):
  def __init__(self, text: str, action_text: str, icon: rl.Texture, callback: Callable[[], None],
               exit_on_confirm: bool = True, red: bool = False, *, description: str = "",
               description_icon: Union[rl.Texture, None] = None):
    super().__init__(text, "", icon, description=description, description_icon=description_icon)
    self.set_click_callback(lambda: _engaged_confirmation_click(callback, action_text, icon, exit_on_confirm=exit_on_confirm, red=red))


class DeviceInfoLayoutMici(InfoLayoutMici):
  def __init__(self):
    params = Params()
    super().__init__("device ID", params.get("DongleId") or 'N/A', "serial", params.get("HardwareSerial") or 'N/A', width=380)


class PairBigButton(BigButton):
  def __init__(self):
    self._commacare_badge = gui_app.texture("icons_mici/settings/device/commacare.png", 27, 32)
    self._show_commacare = False
    self._comma_icon = gui_app.texture("icons_mici/settings/comma_icon.png", 33, 60)
    self._provider_icons = {provider: gui_app.texture(f"icons_mici/settings/device/paired_{provider}.png", 64, 64)
                           for provider in ("github", "google", "apple")}
    super().__init__("pair to connect", "connect.comma.ai", self._comma_icon)

  def _update_state(self):
    super()._update_state()

    self._show_commacare = (ui_state.prime_state.is_paired() and ui_state.prime_state.is_prime()
                            and ui_state.prime_state.has_commacare())
    if ui_state.prime_state.is_paired():
      self.set_icon(self._provider_icons.get(ui_state.prime_state.get_pairing_provider(), self._comma_icon))
      self.set_text("paired")
      if ui_state.prime_state.is_prime():
        self.set_value("prime" if ui_state.prime_state.is_full_prime() else "prime lite")
      else:
        self.set_value("claim prime trial" if ui_state.prime_state.can_claim_prime_trial() else "upgrade to prime")
    else:
      self.set_icon(self._comma_icon)
      self.set_text("pair to connect")
      self.set_value("connect.comma.ai")

  def _draw_subtitle(self, rect: rl.Rectangle):
    if self._show_commacare:
      y = rect.y + rect.height - self._commacare_badge.height
      rl.draw_texture_v(self._commacare_badge, rl.Vector2(rect.x, y), rl.WHITE)
      offset = self._commacare_badge.width + 14
      rect = rl.Rectangle(rect.x + offset, rect.y, rect.width - offset, rect.height)
    super()._draw_subtitle(rect)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    super()._handle_mouse_release(mouse_pos)

    dlg: BigDialog | PrimeScroller
    if not system_time_valid():
      dlg = BigDialog("", tr("Please connect to Wi-Fi to complete initial pairing."))
    elif UNREGISTERED_DONGLE_ID == (ui_state.params.get("DongleId") or UNREGISTERED_DONGLE_ID):
      dlg = BigDialog("", tr("Device must be registered with the comma.ai backend to pair."))
    else:
      dlg = PrimeScroller()
    gui_app.push_widget(dlg)


class DeviceLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

    self._fcc_dialog: MiciFccModal | None = None
    self._pairing_button = PairBigButton()
    self._pending_pairing_grow_animation = False

    def power_off_callback():
      ui_state.params.put_bool("DoShutdown", True, block=True)

    def reboot_callback():
      ui_state.params.put_bool("DoReboot", True, block=True)

    def reset_calibration_callback():
      params = ui_state.params
      params.remove("CalibrationParams")
      params.remove("LiveTorqueParameters")
      params.remove("LiveParametersV2")
      params.remove("LiveDelay")
      params.put_bool("CalibrationRelearn", True)  # auto restore calibration: relearn, don't put the old one back
      params.put_bool("OnroadCycleRequested", True, block=True)

    reset_calibration_btn = EngagedConfirmationButton("reset calibration", "reset", gui_app.texture("icons_mici/settings/device/lkas.png", 122, 64),
                                                      reset_calibration_callback,
                                                      description="Mount the device within 4° left or right and 5° up or 9° down. openpilot calibrates " +
                                                                  "continuously; resetting is rarely needed. Resetting clears learned calibration.")

    self._auto_restore = BigParamControl("auto restore calibration", "AutoRestoreCalibration",
                                         description="When a drive starts with no finished calibration for that car (after " +
                                                     "a reset or a wipe), its own comes back by itself: its saved car " +
                                                     "profile, else its drive logs. Pressing reset calibration still " +
                                                     "relearns: it waits until that car has calibrated again.")
    def restore_calibration_callback():
      # the car you're in (car_profiles.py): its saved calibration, else its drive logs; in the background (logs are slow)
      def run():
        try:
          from openpilot.selfdrive.locationd.car_profiles import Profiles
          pr = Profiles(ui_state.params)
          choice = pr.pick_restore(pr.active())
          if choice is None:
            restore_calibration_btn.set_value("nothing saved for this car yet")
            return
          desc = pr.apply_restore(choice)
          ui_state.params.put_bool("OnroadCycleRequested", True)
          restore_calibration_btn.set_value(f"restored: {desc}")
        except Exception:
          restore_calibration_btn.set_value("couldn't restore")
      restore_calibration_btn.set_value("looking...")
      threading.Thread(target=run, name="restore_calibration", daemon=True).start()

    restore_calibration_btn = EngagedConfirmationButton("restore calibration", "restore",
                                                        gui_app.texture("icons_mici/settings/device/lkas.png", 122, 64),
                                                        restore_calibration_callback,
                                                        description="Puts back the calibration of the car you're in: its " +
                                                                    "saved one, else its drive logs. Usually automatic " +
                                                                    "(auto restore calibration, above); this is by hand. Or " +
                                                                    "say \"hey comma, restore calibration\".")

    reboot_btn = EngagedConfirmationCircleButton("reboot", gui_app.texture("icons_mici/settings/device/reboot.png", 64, 70),
                                                 reboot_callback, exit_on_confirm=False)

    self._power_off_btn = EngagedConfirmationCircleButton("power off", gui_app.texture("icons_mici/settings/device/power.png", 64, 66),
                                                          power_off_callback, exit_on_confirm=False, red=True)
    self._power_off_btn.set_visible(lambda: not ui_state.ignition)

    self._metric_toggle = BigToggle("use metric units", initial_state=ui_state.params.get_bool("IsMetric"), toggle_callback=self._on_metric_toggle)
    record_front = BigParamControl("record & upload cabin camera", "RecordFront",
                                   description_icon=gui_app.texture("icons_mici/settings/device/cameras.png", 64, 64),
                                   toggle_callback=restart_needed_callback, description="Upload cabin camera data to help improve driver monitoring.")
    record_front.set_enabled(False if ui_state.params.get_bool("RecordFrontLock") else (lambda: not ui_state.engaged))
    record_local = BigParamControl("record cabin camera (keep on comma)", "RecordDriverLocal",
                                   description_icon=gui_app.texture("icons_mici/settings/device/cameras.png", 64, 64),
                                   toggle_callback=restart_needed_callback,
                                   description="Record the cabin camera on the comma (dcamera.hevc) for your own use. " +
                                               "Never uploaded to comma, even if comma connect asks for it.")
    record_local.set_enabled(lambda: not ui_state.engaged)
    record_mic = BigParamControl("record & upload mic audio", "RecordAudio", description_icon=gui_app.texture("icons_mici/microphone.png", 64, 64),
                                 toggle_callback=restart_needed_callback,
                                 description="Record microphone audio while driving.\n" +
                                             "Audio is included in dashcam videos in sunnylink.")
    record_mic.set_enabled(lambda: not ui_state.engaged)
    voice = BigParamControl("hey comma (external mic)", "VoiceEnabled", description_icon=gui_app.texture("icons_mici/microphone.png", 64, 64),
                             description="Say \"Hey comma, …\" to change settings by voice, through the USB-C mic (plugged in). " +
                                         "Nothing is saved unless you say \"Hey comma, record\".")
    def wake_text() -> str:
      return " ".join(wake_words(ui_state.params.get(WAKE_PARAM)) or DEFAULT_WAKE)

    def wake_callback(text: str):
      words = wake_words(text)
      if text.strip() and words is None:  # too short or not letters: keep what was there
        gui_app.push_widget(BigDialog("", "use 2-3 words, or one long word (6+ letters)"))
        return
      ui_state.params.put(WAKE_PARAM, " ".join(words) if words else "")
      self._wake_btn.set_value(wake_text())

    self._wake_btn = BigButton("trigger words", wake_text(),
                               description="What you say before a command, like \"hey comma, experimental mode on\". " +
                                           "Type your own: 2-3 words, or one long word, that you don't say in normal talk. " +
                                           "Leave it empty for \"hey comma\". A word the speech model doesn't know is " +
                                           "ignored and \"hey comma\" is used: the chip on the driving screen shows which.")
    self._wake_btn.set_click_callback(lambda: gui_app.push_widget(
      BigInputDialog("trigger words...", ui_state.params.get(WAKE_PARAM) or "", minimum_length=0,
                     confirm_callback=wake_callback)))

    def train_callback(on: bool):
      if on:
        gui_app.push_widget(WakeTrainDialog(wake_text()))

    self._wake_train = BigParamControl("record my trigger words", TRAIN_PARAM, toggle_callback=train_callback,
                                       description_icon=gui_app.texture("icons_mici/microphone.png", 64, 64),
                                       description=f"Say your trigger words {TAKES} times in your own voice, through the " +
                                                   "USB-C mic, and the assistant hears them faster and more surely. A box " +
                                                   "pops up and walks you through it. Best in the car, parked, engine " +
                                                   "running, as you'd say it driving. Turns itself off when done; again " +
                                                   "to record over them. New trigger words need a new recording.")
    self._wake_train.set_enabled(lambda: ui_state.params.get_bool("VoiceEnabled"))

    builtin_mic = BigParamControl("built-in mic", "BuiltinMic", description_icon=gui_app.texture("icons_mici/microphone.png", 64, 64),
                                  description="The comma's own mic, when the assistant's USB-C mic isn't in use. Off: the alerts " +
                                              "don't get louder in a noisy cabin (they stay at their volume floor).")
    home_features = BigParamControl("home features", "HomeFeatures",
                                    description="The at-home modes, with the comma unplugged from the car: onroad at " +
                                                "home, smart camera mode (and its sentry recording), selfie cam, wifi " +
                                                "webcam and YouTube live. Off (default): stock, none of them start and " +
                                                "their settings are hidden. Never affects the car.")
    home_onroad = BigParamControl("onroad at home", "HomeOnroad",
                                  description="Plugged in at home (no car harness): show the driving screen anyway, to try " +
                                              "the screen, the cameras and the voice assistant. Never applies in the car: " +
                                              "there only the car turning on starts openpilot.")
    smart_camera_mode = BigParamControl("smart camera mode", "SmartCameraMode",
                                  description="At home (no car harness): openpilot starts and records the road camera " +
                                              "like a drive, and the screen shows just the camera with a REC icon, no " +
                                              "overlays. Never applies in the car.")
    self._smart_camera_view = BigMultiParamToggle("smart camera", "SmartCameraView", list(SMART_CAMERA_VIEWS),
                                                  description="Which camera smart camera mode shows: road (the narrow " +
                                                              "road camera), wide, driver, or all three at once.")
    selfie_cam = BigParamControl("selfie cam", "SelfieCam",
                                 description="At home (no car harness): the driver camera full screen, mirrored like a " +
                                             "selfie. Its record button saves the video with sound (the USB-C mic, else " +
                                             "the built-in one) as an MP4 in /data/media/0/selfie. Recording people " +
                                             "needs their consent in California. Never applies in the car.")
    wifi_webcam = BigParamControl("wifi webcam", "WifiWebcam",
                                      description="At home: the driver camera streams over Wi-Fi to a computer on the same " +
                                                  "network (the screen shows the address). In OBS: Media Source, input " +
                                                  "format h264, then Start Virtual Camera for Zoom etc. The built-in mic " +
                                                  "streams too (mic.wav, same address). Anyone on the same " +
                                                  "Wi-Fi can open it while it's on. Never applies in the car.")
    youtube_live = BigParamControl("youtube live", "GoLive",
                                   description="Streams the cameras and mic straight to your YouTube channel, for walking " +
                                               "around or parked, with the comma unplugged from the car (power bank, phone " +
                                               "hotspot). Never on a drive. Needs your stream key (YouTube Studio: Go live, " +
                                               "Stream), set once over SSH. About 1.1 GB of data an hour. The red light " +
                                               "shows LIVE. Off after a reboot. Or say \"hey comma, go live\".")
    self._live_picture = BigMultiParamToggle("live picture", "GoLiveLayout", list(GO_LIVE_LAYOUTS),
                                             description="What YouTube viewers see: forward (the road camera, you in the " +
                                                         "corner), grid (every camera, the USB ones too) or selfie (just you).")
    self._param_toggles = (("RecordFront", record_front), ("RecordDriverLocal", record_local), ("RecordAudio", record_mic), ("VoiceEnabled", voice),
                           (TRAIN_PARAM, self._wake_train),
                           ("BuiltinMic", builtin_mic), ("HomeOnroad", home_onroad), ("SmartCameraMode", smart_camera_mode),
                           ("SelfieCam", selfie_cam), ("WifiWebcam", wifi_webcam), ("GoLive", youtube_live),
                           ("HomeFeatures", home_features), ("AutoRestoreCalibration", self._auto_restore))
    home_on = lambda: ui_state.home_features  # noqa: E731
    for item in (home_onroad, smart_camera_mode, self._smart_camera_view, selfie_cam, wifi_webcam, youtube_live,
                 self._live_picture):
      item.set_visible(home_on)  # hidden while home features are off

    regulatory_btn = BigButton("regulatory info", "", gui_app.texture("icons_mici/settings/device/info.png", 64, 64))
    regulatory_btn.set_click_callback(self._on_regulatory)

    cabin_cam_btn = BigButton("driver\ncamera preview", "", gui_app.texture("icons_mici/settings/device/cameras.png", 64, 64),
                              description="Preview the cabin camera to check driver monitoring visibility. The vehicle must be off.")
    cabin_cam_btn.set_click_callback(lambda: gui_app.push_widget(CabinCameraDialog()))
    cabin_cam_btn.set_enabled(lambda: ui_state.is_offroad())

    review_training_guide_btn = BigButton("review\ntraining guide", "", gui_app.texture("icons_mici/settings/device/info.png", 64, 64))
    review_training_guide_btn.set_click_callback(lambda: gui_app.push_widget(
      ReviewTrainingGuide(completed_callback=lambda: gui_app.pop_widgets_to(self, self._update_toggles))))
    review_training_guide_btn.set_enabled(lambda: ui_state.is_offroad())

    terms_btn = BigButton("terms &\nconditions", "", gui_app.texture("icons_mici/settings/device/info.png", 64, 64))
    terms_btn.set_click_callback(lambda: gui_app.push_widget(ReviewTermsPage()))

    self._scroller.add_widgets([
      DeviceInfoLayoutMici(),
      self._pairing_button,
      self._metric_toggle,
      record_front,
      record_local,
      record_mic,
      voice,
      self._wake_btn,
      self._wake_train,
      builtin_mic,
      home_features,
      home_onroad,
      smart_camera_mode,
      self._smart_camera_view,
      selfie_cam,
      wifi_webcam,
      youtube_live,
      self._live_picture,
      review_training_guide_btn,
      cabin_cam_btn,
      terms_btn,
      regulatory_btn,
      reset_calibration_btn,
      self._auto_restore,
      restore_calibration_btn,
      reboot_btn,
      self._power_off_btn,
    ])

    ui_state.add_engaged_transition_callback(self._update_toggles)

  def _on_metric_toggle(self, state: bool):
    ui_state.params.put_bool("IsMetric", state, block=True)
    ui_state.update_params()

  def _update_toggles(self):
    # mirror external param changes
    self._metric_toggle.set_checked(ui_state.params.get_bool("IsMetric"))
    for key, item in self._param_toggles:
      item.set_checked(ui_state.params.get_bool(key))
    view = int(ui_state.params.get("SmartCameraView", return_default=True) or 0)
    if 0 <= view < len(SMART_CAMERA_VIEWS):
      self._smart_camera_view.set_value(SMART_CAMERA_VIEWS[view])
    layout = int(ui_state.params.get("GoLiveLayout", return_default=True) or 0)
    if 0 <= layout < len(GO_LIVE_LAYOUTS):
      self._live_picture.set_value(GO_LIVE_LAYOUTS[layout])


  def _update_state(self):
    super()._update_state()
    if self._pending_pairing_grow_animation:
      btn_right = self._pairing_button.rect.x + self._pairing_button.rect.width
      visible_right = self._rect.x + self._rect.width
      if btn_right < visible_right + 50:
        self._pending_pairing_grow_animation = False
        self._pairing_button.trigger_grow_animation()

  def show_event(self):
    super().show_event()
    self._update_toggles()
    if not ui_state.prime_state.is_paired():
      self.set_shown_callback(self._pairing_button.trigger_grow_animation)

  def hide_event(self):
    super().hide_event()
    self.set_shown_callback(None)
    self._pending_pairing_grow_animation = False

  def scroll_to_pairing(self):
    self._scroller._layout()
    offset = (self._pairing_button.rect.x + self._pairing_button.rect.width / 2) - (self._rect.x + self._rect.width / 2)
    self._scroller.scroll_to(offset, smooth=True, block_interrupt=True, block_widget_interaction=True)
    self._pending_pairing_grow_animation = True

  def _on_regulatory(self):
    if not self._fcc_dialog:
      self._fcc_dialog = MiciFccModal(os.path.join(BASEDIR, "openpilot/selfdrive/assets/offroad/mici_fcc.html"))
    gui_app.push_widget(self._fcc_dialog)
