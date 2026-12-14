"""The driving screen's tap bar: three rows, CAMERA OFFSET, DAMPING and CENTERING (planted steering's trims), each with
- on the left and + on the right. A tap on a row's left half steps it down, the right half up. The trims are the same
settings as Developer > planted damping / planted centering (PlantedDamping, PlantedCentering: an index into TRIMS)."""
import raylib_nb as rl

OFFSET_PARAM = "CameraOffset"
OFFSET_LIMIT = 0.35  # m, either way
OFFSET_STEP = 0.01
TRIM_ROWS = (("DAMPING", "PlantedDamping"), ("CENTERING", "PlantedCentering"))
TRIMS = ("50%", "75%", "100%", "150%", "200%")  # latcontrol_pid.PLANTED_TRIMS
TRIM_DEFAULT = 2
GREEN, GREY = rl.Color(0, 220, 80, 255), rl.Color(120, 125, 125, 255)
ROWS = 1 + len(TRIM_ROWS)


def bar_rect(rect: rl.Rectangle) -> tuple[float, float]:
  """(top, height) of the bar on the screen."""
  height = rect.height * 0.86
  return rect.y + (rect.height - height) / 2, height


def trim_index(params, key: str) -> int:
  try:
    i = params.get(key)
    i = TRIM_DEFAULT if i is None else int(i)
  except Exception:
    i = TRIM_DEFAULT
  return min(max(i, 0), len(TRIMS) - 1)


def row_at(rect: rl.Rectangle, y: float) -> int:
  top, height = bar_rect(rect)
  return min(max(int((y - top) / (height / ROWS)), 0), ROWS - 1)


def tap(params, rect: rl.Rectangle, x: float, y: float) -> float | None:
  """Step the row tapped (left half down, right half up). Returns the new camera offset if that row changed, else None."""
  up = x >= rect.x + rect.width / 2
  row = row_at(rect, y)
  if row == 0:
    value = float(params.get(OFFSET_PARAM, return_default=True))
    value = round(max(-OFFSET_LIMIT, min(OFFSET_LIMIT, value + (OFFSET_STEP if up else -OFFSET_STEP))), 2)
    params.put(OFFSET_PARAM, value)
    return value
  key = TRIM_ROWS[row - 1][1]
  params.put(key, min(max(trim_index(params, key) + (1 if up else -1), 0), len(TRIMS) - 1))
  return None


def draw(params, rect: rl.Rectangle, font, offset: float, planted: bool, measure) -> None:
  """The bar: a black band with the three rows (measure: measure_text_cached)."""
  top, height = bar_rect(rect)
  rl.draw_rectangle_rec(rl.Rectangle(rect.x, top, rect.width, height), rl.BLACK)
  row_h = height / ROWS
  rows = [("CAMERA OFFSET", f"{offset:+.2f}", GREEN)]
  for label, key in TRIM_ROWS:
    rows.append((label, TRIMS[trim_index(params, key)], GREEN if planted else GREY))  # grey: planted steering is off
  for i, (label, value, color) in enumerate(rows):
    y0 = top + i * row_h
    if i:
      rl.draw_rectangle_rec(rl.Rectangle(rect.x + rect.width * 0.08, y0, rect.width * 0.84, 1), rl.Color(60, 64, 70, 255))
    text = f"{label}  {value}"
    size = min(34, row_h * 0.5)
    sign = size * 1.4
    m = measure(font, text, size, 0)
    while m.x > rect.width * 0.72 and size > 14:  # clear of the - and + at either end
      size -= 1
      m = measure(font, text, size, 0)
    rl.draw_text_ex(font, text, rl.Vector2(rect.x + (rect.width - m.x) / 2, y0 + (row_h - m.y) / 2), size, 0, rl.WHITE)
    for symbol, x in (("-", rect.x + rect.width * 0.08), ("+", rect.x + rect.width * 0.92)):
      sm = measure(font, symbol, sign, 0)
      rl.draw_text_ex(font, symbol, rl.Vector2(x - sm.x / 2, y0 + (row_h - sm.y) / 2), sign, 0, color)
