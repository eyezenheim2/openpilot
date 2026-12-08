"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The screensaver: "claude, dreaming". A night sky drifting by as if on a highway after dark, stars twinkling, now
and then a shooting star, and "claude" floating slowly across it in a warm breathing glow, with a little thought
fading in and out underneath. Floating around with it: sunnypilot, mvl-boston and eyezenheim, the names behind this
fork, each drifting on its own path and glowing for a moment when it passes close to claude. The comma and
sunnypilot teams take turns joining them: a few at a time fade in, drift a while, and fade out for the next.
Everything keeps moving, so nothing burns into the screen. Tap to wake.
"""
import math
import os
import random
import time

import raylib_nb as rl

from openpilot.common.hardware import HARDWARE
from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

NAME = "claude"
THOUGHTS = [
  "dreaming of empty highways",
  "counting lane lines",
  "listening for \"hey comma\"",
  "resting my eyes, not my mind",
  "the road will wait for you",
  "thinking about smooth stops",
  "humming along at 0 mph",
  "watching the stars go by",
  "ready when you are",
  "every road leads somewhere",
]
THOUGHT_S = 7.0  # each thought: fades in, stays, fades out
WARM_HUES = (22.0, 38.0, 12.0, 30.0)  # amber, gold, coral, peach: the name's color drifts between them
HUE_PERIOD_S = 40.0
BREATH_S = 5.0  # the glow behind the name breathes in and out
SHOOTING_EVERY_S = (6.0, 16.0)
# the friends floating along: (text, font, size x claude's, hue, saturation)
FRIENDS = [
  ("sunnypilot", FontWeight.AUDIOWIDE, 0.42, 48.0, 0.85),  # sunny yellow, in its own font
  ("mvl-boston", FontWeight.SEMI_BOLD, 0.36, 200.0, 0.55),  # sky blue
  ("eyezenheim", FontWeight.SEMI_BOLD, 0.36, 150.0, 0.55),  # mint
]
# the teams, by GitHub username, taking turns on screen: (usernames, hue, saturation)
COMMA_TEAM = ["sshane", "adeebshihadeh", "haraschax", "greatgitsby", "deanlee", "maxime-desroches", "YassineYousfi",
              "incognitojam", "ZwX1616", "Quantizr", "stefpi", "felsager"]
SUNNYPILOT_TEAM = ["sunnyhaibin", "devtekve", "nayan8teen", "Discountchubbs", "rav4kumar"]
TEAMS = [
  (COMMA_TEAM, 0.0, 0.0),  # comma: white
  (SUNNYPILOT_TEAM, 40.0, 0.45),  # sunnypilot: soft gold
]
TEAM_SIZE = 0.28  # x claude's
TEAM_ON_SCREEN = (3, 6)  # at once: comma four, big screen
TEAM_STAY_S = (14.0, 22.0)  # each one drifts this long before making room for the next
FADE_S = 1.5
NEAR_X = 1.3  # a friend this close to claude (x claude's width) lights up


class _Friend:
  """A name drifting on its own, bouncing off the edges; brighter when it's near claude."""
  def __init__(self, text: str, weight: FontWeight, size: int, hue: float, sat: float, w: float, h: float,
               scale: float, rng: random.Random):
    self.text, self.weight, self.size, self.hue, self.sat = text, weight, size, hue, sat
    self.x, self.y = rng.uniform(0, w * 0.7), rng.uniform(0, h * 0.8)
    ang = rng.uniform(0, math.tau)
    spd = rng.uniform(14, 24) * scale
    self.vx, self.vy = math.cos(ang) * spd, math.sin(ang) * spd
    self.bob = rng.uniform(0, math.tau)  # a little up-and-down of its own
    self.w = self.h = 0.0
    self.near = 0.0  # 0-1, eased
    self.fade = 1.0  # 0-1: team names fade in and out as they take turns
    self.leave_at: float | None = None  # when a team name starts fading out (None: stays for good)

  def move(self, dt: float, w: float, h: float) -> None:
    self.x += self.vx * dt
    self.y += self.vy * dt
    self.keep_in(w, h)

  def keep_in(self, w: float, h: float) -> None:
    pad = self.h * 0.3  # room for its bob and the letters' tails at the edges
    if self.x + self.w > w or self.x < 0:
      self.vx *= -1
      self.x = max(0.0, min(self.x, w - self.w))
    if self.y + self.h + pad > h or self.y < pad:
      self.vy *= -1
      self.y = max(pad, min(self.y, h - self.h - pad))

  def box(self) -> tuple[float, float, float, float]:
    return self.x, self.y, self.w, self.h


def bounce_off(a: "_Friend", box: tuple[float, float, float, float], other: "_Friend | None" = None, gap: float = 4.0) -> None:
  """Names never overlap: `a` overlapping `box` is pushed out the short way and turned back on that axis (and the
  other friend, if it's one, the opposite way)."""
  bx, by, bw, bh = box
  dx = min(a.x + a.w + gap - bx, bx + bw + gap - a.x)
  dy = min(a.y + a.h + gap - by, by + bh + gap - a.y)
  if dx <= 0 or dy <= 0:
    return
  if dx < dy:
    s = -1.0 if a.x + a.w / 2 < bx + bw / 2 else 1.0
    a.x += s * dx * (0.5 if other else 1.0)
    a.vx = s * abs(a.vx)
    if other is not None:
      other.x -= s * dx * 0.5
      other.vx = -s * abs(other.vx)
  else:
    s = -1.0 if a.y + a.h / 2 < by + bh / 2 else 1.0
    a.y += s * dy * (0.5 if other else 1.0)
    a.vy = s * abs(a.vy)
    if other is not None:
      other.y -= s * dy * 0.5
      other.vy = -s * abs(other.vy)


class _Star:
  __slots__ = ("x", "y", "r", "speed", "phase", "twinkle", "warm")

  def __init__(self, w: float, h: float, scale: float, rng: random.Random, x: float | None = None):
    far = rng.random() < 0.7  # most far away: small and slow; some near: bigger and faster
    self.x = rng.uniform(0, w) if x is None else x
    self.y = rng.uniform(0, h)
    self.r = (rng.uniform(0.6, 1.3) if far else rng.uniform(1.4, 2.4)) * scale
    self.speed = (rng.uniform(4, 10) if far else rng.uniform(14, 26)) * scale
    self.phase = rng.uniform(0, math.tau)
    self.twinkle = rng.uniform(0.6, 2.2)
    self.warm = rng.random() < 0.15


class ScreenSaverSP(Widget):
  def __init__(self, params: Params | None = None):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    self._params = params or Params()
    self._is_mici = HARDWARE.get_device_type() == 'mici' or (HARDWARE.get_device_type() == "pc" and os.getenv("BIG") != "1")
    self._scale = 1.0 if self._is_mici else 3.0
    self._rng = random.Random()

    # the name drifts slowly and bounces off the edges (never still: no burn-in)
    self.x = 40.0 * self._scale
    self.y = 50.0 * self._scale
    self.vx = 22.0 * self._scale
    self.vy = 13.0 * self._scale
    self.text = NAME
    self.font_size = int(56 * self._scale)
    self.small_size = int(17 * self._scale)
    self.logo_width = self.logo_height = 0.0
    self.color = rl.Color(255, 170, 90, 255)

    self._friends = [_Friend(t, wt, int(self.font_size * k), hue, sat, self.rect.width, self.rect.height, self._scale, self._rng)
                     for t, wt, k, hue, sat in FRIENDS]
    # the teams take turns: a shuffled line, a few on screen at once
    self._team_line = [(name, hue, sat) for names, hue, sat in TEAMS for name in names]
    self._rng.shuffle(self._team_line)
    self._team_next = 0
    for i in range(TEAM_ON_SCREEN[0 if self._is_mici else 1]):
      # staggered, so they don't all leave together
      self._friends.append(self._next_team_friend(time.monotonic() - i * (TEAM_STAY_S[1] / (i + 2)), fade=1.0))
    self._stars = [_Star(self.rect.width, self.rect.height, self._scale, self._rng) for _ in range(90 if self._is_mici else 220)]
    self._shooting: dict | None = None
    self._next_shooting = time.monotonic() + self._rng.uniform(*SHOOTING_EVERY_S)
    self._thoughts = THOUGHTS[:]
    self._rng.shuffle(self._thoughts)
    self._thought_i = 0
    self._thought_t = time.monotonic()

    self._start_time = None
    self._dismiss = False
    self._screensaver_timeout = 300

  @property
  def is_active(self) -> bool:
    return self._start_time is not None and not self._dismiss

  @property
  def was_dismissed(self) -> bool:
    return self._dismiss

  def initialize(self):
    self._screensaver_timeout = self._params.get("ScreenSaverTimeout", return_default=True)
    if self._start_time is None:
      self._start_time = time.monotonic()
    self._dismiss = False

  def hide_event(self):
    super().hide_event()
    self._dismiss = False
    self._start_time = None

  def _handle_mouse_release(self, mouse_pos):
    self._dismiss = True
    self._start_time = None
    gui_app.pop_widget()
    return super()._handle_mouse_release(mouse_pos)

  def _next_team_friend(self, now: float, fade: float = 0.0) -> _Friend:
    name, hue, sat = self._team_line[self._team_next % len(self._team_line)]
    self._team_next += 1
    fr = _Friend(name, FontWeight.SEMI_BOLD, int(self.font_size * TEAM_SIZE), hue, sat, self.rect.width, self.rect.height,
                 self._scale, self._rng)
    fr.fade = fade
    fr.leave_at = now + self._rng.uniform(*TEAM_STAY_S)
    return fr

  def _place_clear(self, fr: _Friend, w: float, h: float) -> None:
    """A team name arriving: somewhere not on top of claude or anyone else, if there's room."""
    others = [o.box() for o in self._friends if o is not fr] + [(self.x, self.y, self.logo_width, self.logo_height)]
    for _ in range(25):
      fr.x, fr.y = self._rng.uniform(0, max(1.0, w - fr.w)), self._rng.uniform(fr.h * 0.3, max(fr.h * 0.3, h - fr.h * 1.3))
      if all(fr.x + fr.w < ox or fr.x > ox + ow or fr.y + fr.h < oy or fr.y > oy + oh for ox, oy, ow, oh in others):
        return

  # ---------------------------------------------------------------- moving
  def _update_state(self):
    super()._update_state()
    now = time.monotonic()
    w, h = self.rect.width, self.rect.height

    self.font = gui_app.font(FontWeight.BOLD)
    self.small_font = gui_app.font(FontWeight.MEDIUM)
    size = measure_text_cached(self.font, self.text, self.font_size, 0)
    self.logo_width, self.logo_height = size.x, size.y

    if self._start_time and now - self._start_time > self._screensaver_timeout:
      self._dismiss = True
      self._start_time = None

    dt = min(rl.get_frame_time(), 0.1)

    # the name: the box it bounces in leaves room for the thought underneath
    box_h = self.logo_height + self.small_size * 1.8
    self.x += self.vx * dt
    self.y += self.vy * dt
    if self.x + self.logo_width > w or self.x < 0:
      self.vx *= -1
      self.x = max(0.0, min(self.x, w - self.logo_width))
    if self.y + box_h > h or self.y < 0:
      self.vy *= -1
      self.y = max(0.0, min(self.y, h - box_h))

    # the friends: drift, and light up near claude
    cx, cy = self.x + self.logo_width / 2, self.y + self.logo_height / 2
    tw = measure_text_cached(gui_app.font(FontWeight.MEDIUM), max(THOUGHTS, key=len), self.small_size, 0).x
    claude_box = (min(self.x, cx - tw / 2), self.y, max(self.logo_width, tw), box_h)  # the name and its thought
    # team names taking turns: one fades out, the next in line fades in somewhere clear
    for i, fr in enumerate(self._friends):
      if fr.leave_at is None:
        continue
      if now >= fr.leave_at:
        fr.fade -= dt / FADE_S
        if fr.fade <= 0.0:
          new = self._next_team_friend(now)
          sz = measure_text_cached(gui_app.font(new.weight), new.text, new.size, 0)
          new.w, new.h = sz.x, sz.y
          self._place_clear(new, w, h)
          self._friends[i] = new
      elif fr.fade < 1.0:
        fr.fade = min(1.0, fr.fade + dt / FADE_S)

    for fr in self._friends:
      sz = measure_text_cached(gui_app.font(fr.weight), fr.text, fr.size, 0)
      fr.w, fr.h = sz.x, sz.y
      fr.move(dt, w, h)
      bounce_off(fr, claude_box, gap=6.0 * self._scale)
    for i, a in enumerate(self._friends):
      for b in self._friends[i + 1:]:
        bounce_off(a, b.box(), other=b, gap=4.0 * self._scale)
    for fr in self._friends:
      fr.keep_in(w, h)  # a push never sends one off the screen
      bx, by, bw, bh = claude_box
      if min(fr.x + fr.w, bx + bw) > max(fr.x, bx) and min(fr.y + fr.h, by + bh) > max(fr.y, by):
        # squeezed against an edge: claude makes way this time
        self.vx = abs(self.vx) if fr.x + fr.w / 2 < bx + bw / 2 else -abs(self.vx)
        self.vy = abs(self.vy) if fr.y + fr.h / 2 < by + bh / 2 else -abs(self.vy)
      d = math.hypot(fr.x + fr.w / 2 - cx, fr.y + fr.h / 2 - cy)
      target = 1.0 if d < NEAR_X * self.logo_width else 0.0
      fr.near += (target - fr.near) * min(1.0, dt * 2.0)

    # its color: slowly through the warm hues
    k = (now / HUE_PERIOD_S) % 1.0 * len(WARM_HUES)
    a, b = WARM_HUES[int(k) % len(WARM_HUES)], WARM_HUES[(int(k) + 1) % len(WARM_HUES)]
    f = 0.5 - 0.5 * math.cos(math.pi * (k % 1.0))
    self.color = rl.color_from_hsv(a + (b - a) * f, 0.62, 1.0)

    # the sky drifts left, as if driving at night
    for s in self._stars:
      s.x -= s.speed * dt
      if s.x < -4:
        s.__init__(w, h, self._scale, self._rng, x=w + 4)

    # now and then a shooting star
    if self._shooting is None and now >= self._next_shooting:
      sx = self._rng.uniform(w * 0.3, w * 1.0)
      ang = math.radians(self._rng.uniform(200, 235))  # down and to the left
      spd = self._rng.uniform(260, 380) * self._scale
      self._shooting = {"x": sx, "y": self._rng.uniform(-10, h * 0.35), "vx": math.cos(ang) * spd,
                        "vy": -math.sin(ang) * spd, "life": 0.0, "dur": self._rng.uniform(0.7, 1.2)}
    if self._shooting is not None:
      sh = self._shooting
      sh["x"] += sh["vx"] * dt
      sh["y"] += sh["vy"] * dt
      sh["life"] += dt
      if sh["life"] > sh["dur"]:
        self._shooting = None
        self._next_shooting = now + self._rng.uniform(*SHOOTING_EVERY_S)

    # the next thought
    if now - self._thought_t > THOUGHT_S:
      self._thought_t = now
      self._thought_i = (self._thought_i + 1) % len(self._thoughts)

  # ---------------------------------------------------------------- drawing
  def _render(self, rect: rl.Rectangle):
    self.set_rect(rect)
    rl.clear_background(rl.BLACK)
    now = time.monotonic()
    self._draw_stars(now)
    self._draw_shooting()
    self._draw_friends(now)
    self._draw_name(now)
    return -1

  def _draw_stars(self, now: float) -> None:
    for s in self._stars:
      tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(now * s.twinkle + s.phase))
      a = int(255 * tw)
      col = rl.Color(255, 214, 170, a) if s.warm else rl.Color(205, 220, 255, a)
      rl.draw_circle_v(rl.Vector2(s.x, s.y), s.r, col)

  def _draw_shooting(self) -> None:
    sh = self._shooting
    if sh is None:
      return
    fade = math.sin(math.pi * min(1.0, sh["life"] / sh["dur"]))
    tail = 0.16  # s of its path drawn behind it
    steps = 10
    for i in range(steps):
      t0, t1 = i / steps, (i + 1) / steps
      p0 = rl.Vector2(sh["x"] - sh["vx"] * tail * t0, sh["y"] - sh["vy"] * tail * t0)
      p1 = rl.Vector2(sh["x"] - sh["vx"] * tail * t1, sh["y"] - sh["vy"] * tail * t1)
      a = int(255 * fade * (1.0 - t0))
      rl.draw_line_ex(p0, p1, max(1.0, 2.2 * self._scale * (1.0 - t0)), rl.Color(255, 236, 210, a))
    rl.draw_circle_v(rl.Vector2(sh["x"], sh["y"]), 1.8 * self._scale, rl.Color(255, 250, 240, int(255 * fade)))

  def _draw_friends(self, now: float) -> None:
    for fr in self._friends:
      y = fr.y + math.sin(now * 0.9 + fr.bob) * 2.0 * self._scale
      ease = 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, fr.fade)))
      if ease <= 0.0:
        continue
      a = int((150 + 105 * fr.near) * ease)  # dimmer than claude, brighter when close
      col = rl.color_from_hsv(fr.hue, fr.sat, 0.75 + 0.25 * fr.near)
      if fr.near > 0.05:
        rl.draw_circle_gradient(rl.Vector2(fr.x + fr.w / 2, y + fr.h / 2), fr.w * 0.6,
                                rl.Color(col.r, col.g, col.b, int(40 * fr.near * ease)), rl.BLANK)
      rl.draw_text_ex(gui_app.font(fr.weight), fr.text, rl.Vector2(fr.x, y), fr.size, 0, rl.Color(col.r, col.g, col.b, a))

  def _draw_name(self, now: float) -> None:
    c = self.color
    cx, cy = self.x + self.logo_width / 2, self.y + self.logo_height / 2
    breath = 0.5 - 0.5 * math.cos(math.tau * now / BREATH_S)
    glow_r = self.logo_width * (0.62 + 0.10 * breath)
    rl.draw_circle_gradient(rl.Vector2(cx, cy), glow_r, rl.Color(c.r, c.g, c.b, int(26 + 30 * breath)), rl.BLANK)

    # a soft shadow, then the name
    off = max(1.0, 1.5 * self._scale)
    rl.draw_text_ex(self.font, self.text, rl.Vector2(self.x + off, self.y + off), self.font_size, 0, rl.Color(0, 0, 0, 160))
    rl.draw_text_ex(self.font, self.text, rl.Vector2(self.x, self.y), self.font_size, 0, c)

    # the thought underneath: fades in, stays, fades out
    thought = self._thoughts[self._thought_i]
    p = (now - self._thought_t) / THOUGHT_S
    alpha = min(1.0, p / 0.15, (1.0 - p) / 0.15)
    if alpha <= 0:
      return
    tw = measure_text_cached(self.small_font, thought, self.small_size, 0).x
    tx = max(0.0, min(cx - tw / 2, self.rect.width - tw))  # centered under the name, but never cut off at an edge
    ty = self.y + self.logo_height + self.small_size * 0.35
    rl.draw_text_ex(self.small_font, thought, rl.Vector2(tx, ty), self.small_size, 0, rl.Color(225, 225, 235, int(200 * alpha)))
