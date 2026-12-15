"""The driving screen's tap bar has three screens, one at a time: CAMERA OFFSET (the one a tap opens), DAMPING and
CENTERING (planted steering's trims, the same settings as Developer > planted damping / planted centering:
PlantedDamping, PlantedCentering, an index into TRIMS). While the bar is open a left swipe goes to the next screen and a
right swipe back (from CAMERA OFFSET it closes the bar); this comes before the bookmark swipe. Each screen looks like the
camera offset bar: the value, - and + on either side (a tap on the left half steps it down, the right half up), the name
under it, and three dots for which screen it is."""
import raylib_nb as rl

PAGES = ("CAMERA OFFSET", "DAMPING", "CENTERING")
TRIM_KEYS = (None, "PlantedDamping", "PlantedCentering")
TRIMS = ("50%", "75%", "100%", "150%", "200%")  # latcontrol_pid.PLANTED_TRIMS
TRIM_DEFAULT = 2
SWIPE_MIN_DX = 80  # px sideways (and more sideways than up or down) for a swipe between screens
GREEN, GREY = rl.Color(0, 220, 80, 255), rl.Color(120, 125, 125, 255)
DOT_ON, DOT_OFF = rl.Color(255, 255, 255, 255), rl.Color(90, 95, 100, 255)


def swipe(page: int, dx: float, dy: float) -> int | None:
  """The screen a swipe goes to (-1: close the bar), or None if it isn't a sideways swipe."""
  if abs(dx) < SWIPE_MIN_DX or abs(dx) <= abs(dy):
    return None
  return min(page + 1, len(PAGES) - 1) if dx < 0 else page - 1


def trim_index(params, page: int) -> int:
  try:
    i = params.get(TRIM_KEYS[page])
    i = TRIM_DEFAULT if i is None else int(i)
  except Exception:
    i = TRIM_DEFAULT
  return min(max(i, 0), len(TRIMS) - 1)


def step_trim(params, page: int, up: bool) -> None:
  """DAMPING or CENTERING one step down (the left half) or up (the right half)."""
  params.put(TRIM_KEYS[page], min(max(trim_index(params, page) + (1 if up else -1), 0), len(TRIMS) - 1))


def bar_box(rect: rl.Rectangle) -> tuple[float, float]:
  """(top, height): the camera offset bar's black band."""
  height = min(rect.height * 0.80, max(160.0, rect.height * 0.40))
  return rect.y + (rect.height - height) / 2, height


def draw_dots(rect: rl.Rectangle, page: int) -> None:
  top, height = bar_box(rect)
  y, gap = top + height * 0.90, 22
  x0 = rect.x + rect.width / 2 - gap * (len(PAGES) - 1) / 2
  for i in range(len(PAGES)):
    rl.draw_circle(int(x0 + i * gap), int(y), 6 if i == page else 5, DOT_ON if i == page else DOT_OFF)


def draw_trim(params, rect: rl.Rectangle, font, page: int, planted: bool, measure) -> None:
  """DAMPING or CENTERING, laid out like the camera offset bar (measure: measure_text_cached). Grey - and + while
  planted steering is off (the trims do nothing then)."""
  top, height = bar_box(rect)
  rl.draw_rectangle_rec(rl.Rectangle(rect.x, top, rect.width, height), rl.BLACK)
  value = TRIMS[trim_index(params, page)]
  m = measure(font, value, 82, 0)
  rl.draw_text_ex(font, value, rl.Vector2(rect.x + (rect.width - m.x) / 2, top + height * 0.24), 82, 0, rl.WHITE)
  for symbol, x in (("-", rect.x + rect.width * 0.16), ("+", rect.x + rect.width * 0.84)):
    m = measure(font, symbol, 68, 0)
    rl.draw_text_ex(font, symbol, rl.Vector2(x - m.x / 2, top + (height - m.y) / 2), 68, 0, GREEN if planted else GREY)
  label = PAGES[page] if planted else f"{PAGES[page]} (PLANTED OFF)"
  m = measure(font, label, 22, 0)
  rl.draw_text_ex(font, label, rl.Vector2(rect.x + (rect.width - m.x) / 2, top + height * 0.72), 22, 0, rl.WHITE)
  draw_dots(rect, page)
