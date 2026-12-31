import os
import operator
import platform

from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.params import Params
from openpilot.common.hardware import PC, COMMA_HARDWARE
from openpilot.system.manager.process import PythonProcess, NativeProcess, DaemonProcess
from openpilot.common.hardware.hw import Paths

from openpilot.sunnypilot.mapd.mapd_manager import MAPD_PATH

from openpilot.sunnypilot.models.helpers import get_active_model_runner
from openpilot.sunnypilot.sunnylink.utils import sunnylink_need_register, sunnylink_ready, use_sunnylink_uploader

WEBCAM = os.getenv("USE_WEBCAM") is not None

def driverview(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started or params.get_bool("IsDriverViewEnabled")

def notcar(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and CP.notCar

def iscar(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not CP.notCar

def logging(started: bool, params: Params, CP: car.CarParams) -> bool:
  run = (not CP.notCar) or not params.get_bool("DisableLogging")
  return started and run

def ublox_available() -> bool:
  return os.path.exists('/dev/ttyHS0') and not os.path.exists('/persist/comma/use-quectel-gps')

def ublox(started: bool, params: Params, CP: car.CarParams) -> bool:
  use_ublox = ublox_available()
  if use_ublox != params.get_bool("UbloxAvailable"):
    params.put_bool("UbloxAvailable", use_ublox, block=True)
  return started and use_ublox

def joystick(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("JoystickDebugMode")

def not_joystick(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not params.get_bool("JoystickDebugMode")

def long_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("LongitudinalManeuverMode")

def lat_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("LateralManeuverMode")

def not_long_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not params.get_bool("LongitudinalManeuverMode")

def qcomgps(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not ublox_available()

def always_run(started: bool, params: Params, CP: car.CarParams) -> bool:
  return True

def not_home(started: bool, params: Params, CP: car.CarParams) -> bool:
  # onroad at home (HomeOnroad / SmartCameraMode, no car harness): the driving processes stay off, so it runs cool.
  # Only the cameras, the screen, the car interface and the voice assistant (and, in smart camera mode, recording) run
  return not params.get_bool("HomeOnroadActive")

def home_selfie(started: bool, params: Params, CP: car.CarParams) -> bool:
  # at home on the selfie view: the driver monitoring model runs, for the face box (the "in shot" green box)
  return params.get_bool("HomeOnroadActive") and (params.get_bool("SelfieCam") or params.get_bool("WifiWebcam") or
                                                  params.get("SmartCameraView", return_default=True) == 2)

def wifi_webcam(started: bool, params: Params, CP: car.CarParams) -> bool:
  # at home: the driver camera streamed over Wi-Fi, a wifi webcam (selfdrive/dashcam/webcam.py)
  return started and params.get_bool("HomeOnroadActive") and params.get_bool("WifiWebcam")

def home(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("HomeOnroadActive")

def records(started: bool, params: Params, CP: car.CarParams) -> bool:
  # recording: always on a drive. At home only in smart camera mode or selfie cam, with sentry on (BlindspotCamSentry),
  # of the camera(s) on the screen (loggerd.h camera_recorded); restarted for a moment when the camera changes
  if not_home(started, params, CP):
    return True
  if params.get_bool("SmartCameraSwitching"):
    return False
  if params.get_bool("CarSentryActive") or not (params.get_bool("SmartCameraMode") or params.get_bool("SelfieCam")):
    # sentry alone at home, or in the car after it turns off (car_sentry.py): loggerd's minute folders pace
    # sentry_rec.py's files (no HEVC: loggerd.h camera_recorded)
    return params.get_bool("BlindspotCamSentry")
  selfie = params.get_bool("SelfieCam") or params.get("SmartCameraView", return_default=True) == 2
  # selfie: only while its on-screen record button is on; the other cameras: with sentry on
  return params.get_bool("SelfieRecording") if selfie else params.get_bool("BlindspotCamSentry")

def go_live(started: bool, params: Params, CP: car.CarParams) -> bool:
  # streaming to YouTube (selfdrive/dashcam/go_live.py): only onroad at home (no car, no ignition), never on a drive
  return home(started, params, CP) and params.get_bool("GoLive")

def only_onroad(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started

def navigation(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("NavigationEnabled")

def navigate_on_openpilot(started: bool, params: Params, CP: car.CarParams) -> bool:
  # the route goes into the driving model: only the 2023-24 models have the input (sunnypilot/modeld_v2/nav_inputs.py)
  return navigation(started, params, CP) and params.get_bool("NavigateOnOpenpilot")

def honda_objects(started: bool, params: Params, CP: car.CarParams) -> bool:
  # decodes the car's own tracked-object list for the UI's top view; never feeds driving
  return started and CP is not None and CP.carFingerprint == "HONDA_ACCORD_11G"

def blindspot_cam(started: bool, params: Params, CP: car.CarParams) -> bool:
  # USB blind-spot camera test (selfdrive/dashcam): records and feeds the screen's side view; never feeds driving.
  # Sentry mode keeps it recording after the car turns off, until the car battery runs low or the time limit.
  if not params.get_bool("BlindspotCam"):
    # its own off-and-on restart cut short by a power cut leaves it off: back on (selfdrive/dashcam/restart.py)
    from openpilot.selfdrive.dashcam import restart
    if not restart.restore(params):
      return False
  return started or (params.get_bool("BlindspotCamSentry") and not params.get_bool("BlindspotSentryStopped"))

def blindspot_small(started, params, CP) -> bool:
  # not tied to BlindspotCam: the recorder restarts itself by switching that off for 4 s, which killed this mid-video
  return params.get_bool("BlindspotSmall")

def yolo_stop_sign(started, params, CP) -> bool:
  # narrow road camera stop signs (selfdrive/dashcam/stopsignd.py): only confirms a stop the model already plans.
  # Idles by itself while the chestnut (big model) is on the port.
  return started and params.get_bool("YoloStopSign")

def side_car_warning(started, params, CP) -> bool:
  # a car in the right blind spot, from the USB right side camera (selfdrive/dashcam/sided.py): warns only
  return started and params.get_bool("SideCarWarning") and params.get_bool("BlindspotCam")

def record_potholes(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("RecordPotholes")

def only_offroad(started: bool, params: Params, CP: car.CarParams) -> bool:
  return not started

def parked(started: bool, params: Params, CP: car.CarParams) -> bool:
  # offroad, or "onroad at home" (HomeOnroad: the comma parked at home goes onroad for its cameras): not on a drive
  return not started or home(started, params, CP)

def livestream(started: bool, params: Params, CP: car.CarParams) -> bool:
  return params.get_bool("IsLiveStreaming")

def use_copyparty(started, params, CP: car.CarParams) -> bool:
  return bool(params.get_bool("EnableCopyparty"))

def sunnylink_ready_shim(started, params, CP: car.CarParams) -> bool:
  """Shim for sunnylink_ready to match the process manager signature."""
  return sunnylink_ready(params)

def sunnylink_need_register_shim(started, params, CP: car.CarParams) -> bool:
  """Shim for sunnylink_need_register to match the process manager signature."""
  return sunnylink_need_register(params)

def use_sunnylink_uploader_shim(started, params, CP: car.CarParams) -> bool:
  """Shim for use_sunnylink_uploader to match the process manager signature."""
  return use_sunnylink_uploader(params)

def is_tinygrad_model(started, params, CP: car.CarParams) -> bool:
  """Check if the active model runner is tinygrad."""
  return bool(get_active_model_runner(params, not started) == custom.ModelManagerSP.Runner.tinygrad)

def is_stock_model(started, params, CP: car.CarParams) -> bool:
  """Check if the active model runner is stock."""
  return bool(get_active_model_runner(params, not started) == custom.ModelManagerSP.Runner.stock)

def mapd_ready(started: bool, params: Params, CP: car.CarParams) -> bool:
  return bool(os.path.exists(Paths.mapd_root()))

def uploader_ready(started: bool, params: Params, CP: car.CarParams) -> bool:
  if not params.get_bool("OnroadUploads"):
    return only_offroad(started, params, CP)

  return always_run(started, params, CP)

def or_(*fns):
  return lambda *args: operator.or_(*(fn(*args) for fn in fns))

def and_(*fns):
  return lambda *args: operator.and_(*(fn(*args) for fn in fns))

procs = [
  DaemonProcess("manage_athenad", "openpilot.system.athena.manage_athenad", "AthenadPid", always_run),

  NativeProcess("loggerd", "openpilot/system/loggerd", ["./loggerd"], and_(logging, records)),
  NativeProcess("encoderd", "openpilot/system/loggerd", ["./encoderd"], and_(only_onroad, records)),
  NativeProcess("stream_encoderd", "openpilot/system/loggerd", ["./encoderd", "--stream"], or_(or_(livestream, notcar), wifi_webcam)),
  PythonProcess("logmessaged", "openpilot.system.logmessaged", always_run),

  NativeProcess("camerad", "openpilot/system/camerad", ["./camerad"], or_(driverview, livestream), enabled=not WEBCAM),
  PythonProcess("webcamerad", "openpilot.system.camerad.webcam.camerad", driverview, enabled=WEBCAM),
  PythonProcess("proclogd", "openpilot.system.proclogd", only_onroad, enabled=platform.system() != "Darwin"),
  PythonProcess("journald", "openpilot.system.journald", only_onroad, platform.system() != "Darwin"),
  PythonProcess("micd", "openpilot.system.micd", iscar),
  PythonProcess("voiced", "openpilot.selfdrive.voice.voiced", iscar, enabled=not PC),  # "Hey comma, …" voice commands (VOICE_DESIGN.md)
  PythonProcess("timed", "openpilot.system.timed", always_run, enabled=not PC),

  PythonProcess("modeld", "openpilot.selfdrive.modeld.modeld", and_(and_(only_onroad, is_stock_model), not_home)),
  PythonProcess("navd", "openpilot.selfdrive.navigation.navd", navigation),
  PythonProcess("mapsd", "openpilot.selfdrive.navigation.mapsd", navigation),
  PythonProcess("navmodeld", "openpilot.selfdrive.navigation.navmodeld", and_(navigate_on_openpilot, not_home)),
  PythonProcess("dmonitoringmodeld", "openpilot.selfdrive.modeld.dmonitoringmodeld", and_(driverview, or_(not_home, home_selfie)), enabled=(WEBCAM or not PC)),

  PythonProcess("sensord", "openpilot.system.sensord.sensord", only_onroad, enabled=not PC),
  PythonProcess("connect_overlayd", "openpilot.selfdrive.dashcam.connect_overlay", always_run, enabled=not PC),  # the overlay on connect's video
  PythonProcess("knockd", "openpilot.selfdrive.locationd.knockd", only_onroad, enabled=not PC),  # knock twice: battery icon
  PythonProcess("stop_recorderd", "openpilot.selfdrive.controls.lib.stop_recorder", and_(only_onroad, not_home), enabled=not PC),  # saves clean stops
  PythonProcess("steer_recorderd", "openpilot.selfdrive.controls.lib.steer_recorder", and_(only_onroad, not_home), enabled=not PC),  # let-gos in bends
  PythonProcess("blackboxd", "openpilot.selfdrive.blackbox.blackbox", and_(only_onroad, not_home), enabled=not PC),  # clips around takeovers and marks
  PythonProcess("blackbox_syncd", "openpilot.selfdrive.blackbox.sync", parked, enabled=not PC),  # its clips to Google Drive once parked
  PythonProcess("ui", "openpilot.selfdrive.ui.ui", always_run),
  PythonProcess("soundd", "openpilot.selfdrive.ui.soundd", driverview),
  PythonProcess("locationd", "openpilot.selfdrive.locationd.locationd", and_(only_onroad, not_home)),
  NativeProcess("_pandad", "openpilot/selfdrive/pandad", ["./pandad"], always_run, enabled=False),
  PythonProcess("calibrationd", "openpilot.selfdrive.locationd.calibrationd", and_(only_onroad, not_home)),
  PythonProcess("car_profilesd", "openpilot.selfdrive.locationd.car_profiles", and_(only_onroad, not_home), enabled=not PC),  # per-car calibration
  PythonProcess("car_profiles_sd", "openpilot.selfdrive.locationd.car_profiles_sd", always_run, enabled=not PC),  # onto the SD card once it's in
  PythonProcess("torqued", "openpilot.selfdrive.locationd.torqued", and_(only_onroad, not_home)),
  PythonProcess("controlsd", "openpilot.selfdrive.controls.controlsd", and_(and_(not_joystick, iscar), not_home)),
  PythonProcess("joystickd", "openpilot.tools.joystick.joystickd", or_(joystick, notcar)),
  PythonProcess("selfdrived", "openpilot.selfdrive.selfdrived.selfdrived", only_onroad),
  PythonProcess("card", "openpilot.selfdrive.car.card", only_onroad),
  PythonProcess("deleter", "openpilot.system.loggerd.deleter", always_run),
  PythonProcess("dmonitoringd", "openpilot.selfdrive.monitoring.dmonitoringd", and_(driverview, not_home), enabled=(WEBCAM or not PC)),
  PythonProcess("qcomgpsd", "openpilot.system.qcomgpsd.qcomgpsd", qcomgps, enabled=COMMA_HARDWARE),
  PythonProcess("pandad", "openpilot.selfdrive.pandad.pandad", always_run),
  PythonProcess("paramsd", "openpilot.selfdrive.locationd.paramsd", and_(only_onroad, not_home)),
  PythonProcess("lagd", "openpilot.selfdrive.locationd.lagd", and_(only_onroad, not_home)),
  PythonProcess("ubloxd", "openpilot.system.ubloxd.ubloxd", ublox, enabled=COMMA_HARDWARE),
  PythonProcess("pigeond", "openpilot.system.ubloxd.pigeond", ublox, enabled=COMMA_HARDWARE),
  PythonProcess("plannerd", "openpilot.selfdrive.controls.plannerd", and_(not_long_maneuver, not_home)),
  PythonProcess("maneuversd", "openpilot.tools.longitudinal_maneuvers.maneuversd", long_maneuver),
  PythonProcess("lateral_maneuversd", "openpilot.tools.lateral_maneuvers.lateral_maneuversd", lat_maneuver),
  PythonProcess("radard", "openpilot.selfdrive.controls.radard", and_(only_onroad, not_home)),
  PythonProcess("honda_objectd", "openpilot.selfdrive.car.honda_objectd", and_(honda_objects, not_home)),
  PythonProcess("blindspotd", "openpilot.selfdrive.dashcam.blindspotd", blindspot_cam),
  PythonProcess("stopsignd", "openpilot.selfdrive.dashcam.stopsignd", and_(yolo_stop_sign, not_home)),
  PythonProcess("sided", "openpilot.selfdrive.dashcam.sided", and_(side_car_warning, not_home)),
  PythonProcess("selfie_recd", "openpilot.selfdrive.dashcam.selfie_rec", home, enabled=not PC),  # selfie video + sound at home
  PythonProcess("sentry_recd", "openpilot.selfdrive.dashcam.sentry_rec", home, enabled=not PC),  # home sentry minutes -> media/0/sentry
  PythonProcess("golived", "openpilot.selfdrive.dashcam.go_live", go_live, enabled=not PC),  # live on YouTube (walking / parked)
  PythonProcess("webcamd", "openpilot.selfdrive.dashcam.webcam", wifi_webcam, enabled=not PC),  # webcam over USB-C
  PythonProcess("blindspot_smalld", "openpilot.selfdrive.dashcam.smalld", blindspot_small),
  PythonProcess("potholed", "openpilot.selfdrive.potholes.potholed", record_potholes),
  PythonProcess("hardwared", "openpilot.system.hardware.hardwared", always_run),
  PythonProcess("tombstoned", "openpilot.system.tombstoned", always_run, enabled=not PC),
  PythonProcess("updated", "openpilot.system.updated.updated", only_offroad, enabled=not PC),
  PythonProcess("uploader", "openpilot.system.loggerd.uploader", uploader_ready),
  PythonProcess("statsd", "openpilot.sunnypilot.system.statsd", always_run),

  # debug procs
  PythonProcess("webrtcd", "openpilot.system.webrtc.webrtcd", or_(livestream, notcar)),
  PythonProcess("joystick", "openpilot.tools.joystick.joystick_control", and_(joystick, iscar)),

  # sunnylink <3
  DaemonProcess("manage_sunnylinkd", "openpilot.sunnypilot.sunnylink.athena.manage_sunnylinkd", "SunnylinkdPid", always_run),
  PythonProcess("sunnylink_registration_manager", "openpilot.sunnypilot.sunnylink.registration_manager", sunnylink_need_register_shim),
  PythonProcess("statsd_sp", "openpilot.sunnypilot.sunnylink.statsd", and_(always_run, sunnylink_ready_shim)),
]

# sunnypilot
procs += [
  # Models
  PythonProcess("models_manager", "openpilot.sunnypilot.models.manager", only_offroad),
  NativeProcess("modeld_tinygrad", "openpilot/sunnypilot/modeld_v2", ["./modeld"], and_(and_(only_onroad, is_tinygrad_model), not_home)),
  PythonProcess("modeld_warmup", "openpilot.sunnypilot.modeld_v2.warmup", only_offroad),

  # Backup
  PythonProcess("backup_manager", "openpilot.sunnypilot.sunnylink.backups.manager", and_(only_offroad, sunnylink_ready_shim)),

  # mapd
  NativeProcess("mapd", Paths.mapd_root(), ["bash", "-c", f"{MAPD_PATH} > /dev/null 2>&1"], mapd_ready),
  PythonProcess("mapd_manager", "openpilot.sunnypilot.mapd.mapd_manager", always_run),

  # Automatic local time zone (looked up once internet is available)
  PythonProcess("timezoned", "openpilot.sunnypilot.system.timezoned", always_run, enabled=not PC),

  PythonProcess("gps_fuser", "openpilot.sunnypilot.selfdrive.locationd.gps_fuser", only_onroad),
]

if os.path.exists("../../sunnypilot/sunnylink/uploader.py"):
  procs += [PythonProcess("sunnylink_uploader", "openpilot.sunnypilot.sunnylink.uploader", use_sunnylink_uploader_shim)]

if os.path.exists("../../third_party/copyparty/copyparty-sfx.py"):
  sunnypilot_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
  copyparty_args = [f"-v{Paths.crash_log_root()}:/swaglogs:r"]
  copyparty_args += [f"-v{Paths.log_root()}:/routes:r"]
  copyparty_args += [f"-v{Paths.model_root()}:/models:rw"]
  copyparty_args += [f"-v{sunnypilot_root}:/sunnypilot:rw"]
  copyparty_args += ["-p8080"]
  copyparty_args += ["-z"]
  copyparty_args += ["-q"]
  procs += [NativeProcess("copyparty-sfx", "openpilot/third_party/copyparty", ["./copyparty-sfx.py", *copyparty_args], and_(only_offroad, use_copyparty))]

managed_processes = {p.name: p for p in procs}
