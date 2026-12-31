"""Extras: the fork's own settings on the comma 3X's (big) screen, the ones the comma four has on its own screen.

Built from sunnylink's settings_ui.json, so the titles, descriptions, choices and "needs X on" rules are the same as on
sunnylink and there's one place to change them. Only the keys in SECTIONS show here (the rest are on sunnypilot's own
pages already). A setting sunnylink changes shows its new value the next time this page opens.
"""
import json
import os

import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation import places
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.sunnypilot.widgets.list_view import button_item_sp, toggle_item_sp, multiple_button_item_sp, option_item_sp
from openpilot.system.ui.sunnypilot.widgets.input_dialog import InputDialogSP
from openpilot.system.ui.widgets import Widget, DialogResult
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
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
  ("Navigation", ("NavigationEnabled", "NavVoice")),
  ("Recording and Voice", ("VoiceEnabled", "BuiltinMic", "AutoRestoreCalibration")),
  ("At Home", ("HomeFeatures", "HomeOnroad", "SmartCameraMode", "SmartCameraView", "SelfieCam", "WifiWebcam",
               "BlindspotCamSentry", "SentryConnectUpload", "GoLive", "GoLiveLayout")),
)
MAX_BUTTONS = 5  # more choices than this don't fit in a row: shown as a - / + control instead
BUTTON_WIDTH, BUTTON_WIDTH_WIDE = 230, 290  # five wide ones just fit (1520 px)
LABELS_HERE = {"OnroadStyle": {1: "Sunset Drive"}}  # what a choice is called on this screen, where it isn't the comma four's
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
    self._save_row = self._places_row = self._address_row = None
    self._address = None  # nav_panel.AddressSearch, made with the Navigation rows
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
        if heading == "Navigation":
          out += self._place_rows()
    return out

  def _row(self, item: dict):
    key, widget = item["key"], item["widget"]
    title, desc = item.get("title", key), item.get("description", "")
    enabled = enabled_fn(item)
    here = LABELS_HERE.get(key, {})
    options = [{**o, "label": here.get(o["value"], o["label"])} for o in item.get("options") or []]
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

  # ---------- Navigation: the saved places (navigation/places.py) ----------
  def _place_rows(self) -> list:
    some = lambda: bool(places.load(ui_state.params))  # noqa: E731
    self._save_row = button_item_sp("Save This Spot", "SAVE", "Saves where the car is now, under a name you type. The places stay on this comma; " +
                                    "a route's start and end are sent to comma to plan it.", callback=self._save_spot)
    self._places_row = button_item_sp("Rename a Saved Place", "RENAME", callback=lambda: self._choose_place("Rename which?", self._rename_place), enabled=some)
    from openpilot.selfdrive.ui.onroad.nav_panel import AddressSearch, moving
    self._address = AddressSearch(lambda text: self._address_row.action_item.set_value(text))
    self._address_row = button_item_sp("Go to an Address", "SEARCH", "Type an address or a place, pick one of the matches " +
                                       "near the car, and the route starts. Needs internet (OpenStreetMap's address search).",
                                       callback=lambda: self._address.ask(),
                                       enabled=lambda: not moving())
    return [self._address_row, self._save_row, self._places_row,
            button_item_sp("Delete a Saved Place", "DELETE", callback=lambda: self._choose_place("Delete which?", self._delete_place), enabled=some)]

  def _refresh_places(self, saved: str = "") -> None:
    if self._save_row is not None:
      self._save_row.action_item.set_value(saved)
      self._places_row.action_item.set_value(f"{len(places.load(ui_state.params))} saved")

  def _save_spot(self) -> None:
    from openpilot.selfdrive.ui.onroad.nav_panel import car_position
    at = car_position()  # where the car is when SAVE is tapped, not when the name is typed
    if at is None:
      self._refresh_places("No GPS position")
      return
    if len(places.load(ui_state.params)) >= places.MAX_PLACES:
      self._refresh_places("The list is full")
      return

    def named(result: DialogResult, text: str):
      if result == DialogResult.CONFIRM:
        name = places.add(ui_state.params, text, at)
        self._refresh_places(f"Saved: {name}" if name else "Not saved")
    InputDialogSP("Name this place", "For example Home or Work", callback=named, min_text_size=1).show()

  @staticmethod
  def _choose_place(title: str, then) -> None:
    dialog = MultiOptionDialog(title, [p["name"] for p in places.load(ui_state.params)])

    def picked(result: DialogResult):
      if result == DialogResult.CONFIRM and dialog.selection:
        then(dialog.selection)
    dialog._callback = picked
    gui_app.push_widget(dialog)

  def _rename_place(self, name: str) -> None:
    def named(result: DialogResult, text: str):
      if result == DialogResult.CONFIRM:
        places.rename(ui_state.params, name, text)
        self._refresh_places()
    InputDialogSP("New name", current_text=name, callback=named, min_text_size=1).show()

  def _delete_place(self, name: str) -> None:
    def sure(result: DialogResult):
      if result == DialogResult.CONFIRM:
        places.delete(ui_state.params, name)
        self._refresh_places()
    gui_app.push_widget(ConfirmDialog(f"Delete {name}?", "Delete", callback=sure))

  @staticmethod
  def _index(key: str, values: list) -> int:
    try:
      v = ui_state.params.get(key, return_default=True)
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
    self._refresh_places()
    for key, row in self._toggles:  # sunnylink may have changed them
      row.action_item.set_state(ui_state.params.get_bool(key))
    for key, values, row in self._choices:
      row.action_item.selected_button = self._index(key, values)
    for key, values, labels, row in self._dropdowns:
      row.action_item.set_value(labels[self._index(key, values)])

  def _render(self, rect):
    if self._address is not None:
      try:
        self._address.poll()  # the matches open once the search is back
      except Exception:
        cloudlog.exception("extras: address search failed")
    self._scroller.render(rect)
