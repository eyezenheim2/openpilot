import math

import numpy as np

from openpilot.selfdrive.ui.mici.onroad import critters, ghosts


def convex(p):
  d = np.roll(p, -1, axis=0) - p
  d = d[np.hypot(d[:, 0], d[:, 1]) > 1e-6]
  n = np.roll(d, -1, axis=0)
  cross = d[:, 0] * n[:, 1] - d[:, 1] * n[:, 0]
  return (cross > -1e-6).all() or (cross < 1e-6).all()


def test_every_shape_draws_as_a_fan():
  for kind in critters.KINDS:
    for t in np.arange(0.0, 8.0, 0.37):
      shapes = critters.critter_shapes(500, 300, 100, float(t), 1.0, 0.5, kind=kind)
      assert len(shapes) > 8
      for poly, rgb, a in shapes:
        assert np.isfinite(poly).all() and convex(poly), (kind, t)
        assert np.abs(poly - (500, 300)).max() < 140 and 0 <= a <= 0.5 and len(rgb) == 3


def test_all_kinds_turn_up_and_stay_the_same():
  for cast, kinds in ((critters.ROAD_CREW, critters.CREW), (critters.POCKET, critters.POCKETS)):
    assert {critters.look(ghosts.phase_for(i * 0.73), cast)[0] for i in range(400)} == set(kinds)
  looks = [critters.look(ghosts.phase_for(i * 0.73)) for i in range(400)]
  assert looks == [critters.look(ghosts.phase_for(i * 0.73)) for i in range(400)]
  assert 10 < [k for k, _ in looks].count('honkers') < 80  # the goose is the rare one


def test_each_has_its_own_shout():
  phase = 2 * math.pi * 0.25
  on = [critters.name_bubble(500, 300, 100, t, phase) for t in np.arange(0.0, ghosts.BOO_EVERY, 0.1)]
  texts = {b[3] for b in on if b}
  assert texts == {critters.SHOUTS[critters.look(phase)[0]]} and None in on


def test_cars_seen_one_after_another_differ():
  # first seen at an even pace, as when cars come into view in turn: still a mix, with about one goose in ten
  for step in (0.05, 0.35, 1.0):
    kinds = [critters.look(ghosts.phase_for(100 + i * step))[0] for i in range(1000)]
    groups = [len(set(kinds[i:i + 5])) for i in range(0, 1000, 5)]
    assert np.mean(groups) > 2.5 and 60 < kinds.count('honkers') < 150, (step, np.mean(groups), kinds.count('honkers'))


def test_the_setting_picks_who():
  phases = [ghosts.phase_for(100 + i * 0.35) for i in range(900)]
  for setting in (critters.GHOSTS, critters.ROAD_CREW, critters.POCKET):
    assert {critters.cast_for(setting, p) for p in phases} == {setting}
  assert {critters.cast_for(99, p) for p in phases} == {critters.GHOSTS}
  mix = [critters.cast_for(critters.MIX, p) for p in phases]
  assert all(200 < mix.count(c) < 400 for c in (critters.GHOSTS, critters.ROAD_CREW, critters.POCKET))
  kinds = {critters.look(p, c)[0] for p, c in zip(phases, mix, strict=True) if c != critters.GHOSTS}
  assert kinds == set(critters.KINDS) == set(critters.SHOUTS)
