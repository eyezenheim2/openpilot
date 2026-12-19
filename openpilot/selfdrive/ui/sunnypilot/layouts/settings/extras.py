"""Extras: the fork's own settings on the comma 3X's (big) screen, the ones the comma four has on its own screen.

Built from sunnylink's settings_ui.json, so the titles, descriptions, choices and "needs X on" rules are the same as on
sunnylink and there's one place to change them. Only the keys in SECTIONS show here (the rest are on sunnypilot's own
pages already). A setting sunnylink changes shows its new value the next time this page opens.
"""
import json
import os

import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.sunnypilot.widgets.list_view import button_item_sp, toggle_item_sp, multiple_button_item_sp, option_item_sp
from openpilot.system.ui.widgets import Widget, DialogResult
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.widgets.scroller_tici import Scroller

SETTINGS_UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../../sunnypilot/sunnylink/settings_ui.json")

# (heading, keys): in this order. Keys sunnylink doesn't list are skipped.
SECTIONS = (
  ("Speed Lock", ("GasHoldSetSpeed", "GasHoldTime", "GasHoldRound5", "SpeedLockBorder", "SpeedLockResume",
                  "SpeedLockPedestrian")),
  ("Stop-Line Assist", ("StopLineAssist", "CaliforniaStop", "YoloStopSign")),
  ("Planted Steering", ("PlantedSteering", "PlantedDamping", "PlantedCentering")),
  ("Steer Ratio", ("FixedSteerRatioEnabled", "FixedSteerRatio")),
  ("Blind-Spot Camera", ("BlindspotCam", "BlindspotCamView", "BlindspotLoneRight", "SideCarWarning", "SideCamRecord", "BlindspotCamRecord",
                         "BlindspotCamFormat", "BlindspotCamFollow", "BlindspotSmall", "ConnectOverlay", "BlindspotMic",
                         "ShowBatteryBadge")),
  ("Drive Narration", ("DriveNarration", "DriveNarrationVoice", "DriveNarrationVoiceId", "DriveNarrationVolume",
                       "DriveNarrationGreeting", "DriveNarrationGreetName", "DriveNarrationNameId", "DriveNarrationWeather",
                       "DriveNarrationTime", "DriveNarrationLive")),
  ("Sound", ("AlertVolumeFloor", "UsbAudioOutput", "UsbAudioAlarmBackup")),
  ("Potholes", ("RecordPotholes", "SharePotholes")),
  ("Screen", ("OnroadStyle", "ParkedCharacters")),
  ("Recording and Voice", ("VoiceEnabled", "BuiltinMic", "AutoRestoreCalibration", "NavigationEnabled")),
  ("At Home", ("HomeFeatures", "HomeOnroad", "SmartCameraMode", "SmartCameraView", "SelfieCam", "WifiWebcam",
               "BlindspotCamSentry", "SentryConnectUpload", "GoLive", "GoLiveLayout")),
)
MAX_BUTTONS = 5  # more choices than this don't fit in a row: shown as a - / + control instead
BUTTON_WIDTH, BUTTON_WIDTH_WIDE = 230, 310
LABELS_HERE = {"OnroadStyle": {1: "Sunset Drive"}}  # what a choice is called on this screen, where it isn't the comma four's
SAME_HERE = {"OnroadStyle": {3: 1}}  # choices that are the same thing on the comma 3X (Sunset Drive): listed once, as the second
DROPDOWNS = ("ParkedCharacters",)  # shown as the current choice and a button that opens the list


def load_items() -> dict[str, dict]:
  """Every setting sunnylink lists, by key."""
  with open(SETTINGS_UI, encoding="utf-8") as f:
    ui = json.load(f)
  items: dict[str, dict] = {}

  def walk(o):
    if isinstance(o, dict):
      if "key" in o and "widget" in o:
        items.setdefault(o["key"], o)
      for v in o.values():
        walk(v)
    elif isinstance(o, list):
      for v in o:
        walk(v)
  walk(ui)
  return items


def rule_ok(rule: dict) -> bool:
  """One of sunnylink's enablement rules. A kind it doesn't know never locks a setting."""
  kind = rule.get("type")
  if kind == "param":
    want = rule.get("equals", True)
    if isinstance(want, bool):
      return ui_state.params.get_bool(rule["key"]) == want
    return ui_state.params.get(rule["key"], return_default=True) == want
  if kind == "not_engaged":
    return not ui_state.engaged
  if kind == "capability" and rule.get("field") == "has_longitudinal_control":
    return ui_state.has_longitudinal_control == rule.get("equals", True)
  return True


def enabled_fn(item: dict):
  rules = item.get("enablement") or []
  if not rules:
    return True
  return lambda: all(rule_ok(r) for r in rules)


class SectionHeader(Widget):
  def __init__(self, text: str):
    super().__init__()
    self._text = text
    self.set_rect(rl.Rectangle(0, 0, 0, 110))

  def _render(self, rect: rl.Rectangle):
    rl.draw_text_ex(gui_app.font(FontWeight.BOLD), self._text, rl.Vector2(rect.x + 20, rect.y + 45), 50, 0, rl.Color(150, 150, 150, 255))


class ExtrasLayout(Widget):
  def __init__(self):
    super().__init__()
    self._choices: list[tuple[str, list, object]] = []  # (key, option values, multiple-button item) to refresh
    self._toggles: list[tuple[str, object]] = []
    self._dropdowns: list[tuple[str, list, list[str], object]] = []  # (key, option values, labels, row)
    try:
      widgets = self._build(load_items())
    except Exception:
      cloudlog.exception("extras: couldn't build the page")
      widgets = [SectionHeader("Extras: couldn't load the settings list")]
    self._scroller = Scroller(widgets, line_separator=True, spacing=0)

  def _build(self, items: dict[str, dict]) -> list:
    out: list = []
    for heading, keys in SECTIONS:
      rows = [w for w in (self._row(items[k]) for k in keys if k in items) if w is not None]
      if rows:
        out.append(SectionHeader(heading))
        out += rows
    return out

  def _row(self, item: dict):
    key, widget = item["key"], item["widget"]
    title, desc = item.get("title", key), item.get("description", "")
    enabled = enabled_fn(item)
    here = LABELS_HERE.get(key, {})
    options = [{**o, "label": here.get(o["value"], o["label"])} for o in item.get("options") or []
               if o["value"] not in SAME_HERE.get(key, {})]
    if widget == "toggle":
      row = toggle_item_sp(title=title, description=desc, param=key, initial_state=ui_state.params.get_bool(key),
                           enabled=enabled)
      self._toggles.append((key, row))
      return row
    if options and key in DROPDOWNS:
      return self._dropdown(key, title, desc, options, enabled)
    if options and len(options) <= MAX_BUTTONS:
      values = [o["value"] for o in options]
      row = multiple_button_item_sp(title=title, description=desc, buttons=[str(o["label"]) for o in options],
                                    selected_index=self._index(key, values), button_width=BUTTON_WIDTH if key not in LABELS_HERE else BUTTON_WIDTH_WIDE,
                                    callback=lambda i, k=key, v=values: self._put(k, v[i]), inline=False)
      if enabled is not True:
        row.action_item.set_enabled(enabled)
      self._choices.append((key, values, row))
      return row
    if options:  # too many to show as buttons: step through them
      values = [o["value"] for o in options]
      labels = {i: str(o["label"]) for i, o in enumerate(options)}
      return option_item_sp(title=title, param=key, min_value=0, max_value=len(values) - 1, description=desc,
                            value_map=dict(enumerate(values)), label_callback=lambda i, lb=labels: lb.get(i, ""),
                            enabled=enabled)
    if "min" in item and "max" in item:
      lo, hi, step = item["min"], item["max"], item.get("step", 1)
      if all(float(x).is_integer() for x in (lo, hi, step)):
        return option_item_sp(title=title, param=key, min_value=int(lo), max_value=int(hi), value_change_step=int(step),
                              description=desc, enabled=enabled)
      return option_item_sp(title=title, param=key, min_value=round(lo * 100), max_value=round(hi * 100),
                            value_change_step=max(1, round(step * 100)), description=desc, enabled=enabled,
                            use_float_scaling=True, label_callback=lambda v: f"{v / 100:.2f}")
    return None

  def _dropdown(self, key: str, title: str, desc: str, options: list[dict], enabled):
    """The current choice, and a button that opens the list to pick from."""
    values, labels = [o["value"] for o in options], [str(o["label"]) for o in options]

    def open_list():
      dialog = MultiOptionDialog(title, labels, labels[self._index(key, values)])

      def picked(result: DialogResult):
        if result == DialogResult.CONFIRM and dialog.selection in labels:
          self._put(key, values[labels.index(dialog.selection)])
          row.action_item.set_value(dialog.selection)
      dialog._callback = picked
      gui_app.push_widget(dialog)

    row = button_item_sp(title, "CHANGE", desc, callback=open_list, enabled=enabled)
    row.action_item.set_value(labels[self._index(key, values)])
    self._dropdowns.append((key, values, labels, row))
    return row

  @staticmethod
  def _index(key: str, values: list) -> int:
    try:
      v = ui_state.params.get(key, return_default=True)
      v = SAME_HERE.get(key, {}).get(v, v)
      return values.index(v) if v in values else values.index(int(v))
    except Exception:
      return 0

  @staticmethod
  def _put(key: str, value) -> None:
    try:
      ui_state.params.put(key, value)
    except Exception:
      try:
        ui_state.params.put(key, str(value))
      except Exception:
        cloudlog.exception(f"extras: couldn't save {key}")

  def show_event(self):
    super().show_event()
    self._scroller.show_event()
    for key, row in self._toggles:  # sunnylink may have changed them
      row.action_item.set_state(ui_state.params.get_bool(key))
    for key, values, row in self._choices:
      row.action_item.selected_button = self._index(key, values)
    for key, values, labels, row in self._dropdowns:
      row.action_item.set_value(labels[self._index(key, values)])

  def _render(self, rect):
    self._scroller.render(rect)
