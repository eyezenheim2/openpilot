from openpilot.system.updated import start_update as su
from openpilot.selfdrive.ui.mici import update_notice as un

LOCAL = "a" * 40
NEW = "b" * 40


class P:
  def __init__(self, **kw):
    self.d = dict(kw)

  def get(self, k, **_):
    return self.d.get(k)

  def get_bool(self, k):
    return bool(self.d.get(k))

  def put(self, k, v):
    self.d[k] = v

  def put_bool(self, k, v):
    self.d[k] = v

  def remove(self, k):
    self.d.pop(k, None)


class World:
  def __init__(self, params, remote=NEW, online_after=0.0, ready_after=None, skip_after=None, yes_after=0.5):
    self.p, self.t, self.remote, self.online_after = params, 0.0, remote, online_after
    self.ready_after, self.skip_after, self.yes_after = ready_after, skip_after, yes_after
    self.pokes, self.rebooted, self.states = 0, False, []

  def clock(self):
    return self.t

  def sleep(self, s):
    self.t += s
    if self.ready_after is not None and self.pokes and self.t >= self.ready_after:
      self.p.d["UpdateAvailable"] = True
    if self.skip_after is not None and self.t >= self.skip_after:
      self.p.d["StartUpdateSkip"] = True
    if self.yes_after is not None and self.t >= self.yes_after and self.p.d.get(su.PARAM, {}).get("state") == "asking":
      self.p.d["StartUpdateYes"] = True

  def remote_head(self, branch):
    assert branch == "planted_steering2"
    return self.remote if self.t >= self.online_after else None

  def poke(self):
    self.pokes += 1

  def reboot(self):
    self.rebooted = True

  def run(self):
    real_put = self.p.put

    def put(k, v):
      if k == su.PARAM:
        self.states.append(v["state"])
      real_put(k, v)
    self.p.put = put
    return su.StartUpdate(self.p, lambda: LOCAL, lambda: "planted_steering2", self.remote_head, self.poke, self.reboot,
                          clock=self.clock, sleep=self.sleep).run()


def test_update_found_downloads_and_restarts():
  w = World(P(), ready_after=30.0)
  assert w.run() == "restarting"
  assert w.states == ["checking", "asking", "downloading", "restarting"] and w.rebooted and w.pokes >= 1
  assert w.p.d[su.PARAM]["to"] == NEW[:7]


def test_up_to_date_drives():
  w = World(P(), remote=LOCAL)
  assert w.run() == "up to date" and w.states == ["checking", "none"] and not w.rebooted


def test_hotspot_slow_but_in_time():
  w = World(P(), online_after=12.0, ready_after=40.0)
  assert w.run() == "restarting"


def test_no_internet_drives_after_check_window():
  w = World(P(), online_after=1e9)
  assert w.run() == "offline" and w.t >= su.CHECK_MAX_S and w.t < su.CHECK_MAX_S + 5 and not w.rebooted


def test_download_too_slow_fails_and_drives():
  w = World(P())  # never ready
  assert w.run() == "failed" and not w.rebooted and w.pokes >= su.DOWNLOAD_MAX_S // su.POKE_S - 1


def test_swipe_skips():
  w = World(P(), skip_after=15.0)
  assert w.run() == "skipped" and not w.rebooted


def test_asked_no_answer_drives():
  w = World(P(), yes_after=None)
  assert w.run() == "declined" and not w.rebooted and w.pokes == 0
  assert su.ASK_MAX_S <= w.t < su.ASK_MAX_S + 2


def test_asked_swiped_no():
  w = World(P(), yes_after=None, skip_after=3.0)
  assert w.run() == "declined" and w.states[-1] == "skipped" and w.t < 5


def test_disabled():
  w = World(P(DisableUpdates=True))
  assert w.run() == "disabled" and w.states == ["disabled"]


def test_hardwared_hold():
  assert su.holding(None, 5.0, 3.0)  # just started, nothing written yet
  assert not su.holding(None, 500.0, 60.0)  # never wrote: never blocks for long
  assert su.holding({"state": "checking", "time": 10.0}, 15.0, 20.0)
  assert not su.holding({"state": "checking", "time": 10.0}, 10.0 + su.HOLD_LIMITS_S["checking"] + 1, 99)
  assert su.holding({"state": "downloading", "time": 10.0}, 200.0, 99)
  assert not su.holding({"state": "downloading", "time": 10.0}, 10.0 + su.HOLD_LIMITS_S["downloading"] + 1, 99)
  assert su.holding({"state": "asking", "time": 10.0}, 30.0, 99)
  for s in ("none", "failed", "skipped", "disabled"):
    assert not su.holding({"state": s, "time": 10.0}, 11.0, 99)


def test_popup():
  n = un.Notice()
  assert n.step({"state": "checking", "time": 0.0}, 1.0) == ("", None)  # quick checks: no popup
  assert n.step({"state": "checking", "time": 0.0}, 2.5)[0] == "open"
  action, txt = n.step({"state": "asking", "time": 3.0}, 3.0)
  assert action == "set" and txt == (un.ASK, "update found\nslide to update")
  action, txt = n.step({"state": "downloading", "time": 3.0}, 3.5)
  assert action == "set" and txt[0] == "updating" and "skip" in txt[1]
  assert n.step({"state": "restarting", "time": 9.0}, 9.5)[1][0] == "restarting"
  n2 = un.Notice()
  assert n2.step({"state": "none", "time": 0.0}, 0.5) == ("", None)
  n2.step({"state": "failed", "time": 0.0}, 1.0)
  assert n2.step({"state": "failed", "time": 0.0}, 1.0 + un.FAILED_S)[0] == "close"
  for s in ("checking", "asking", "downloading", "restarting", "failed"):  # the card fits a title and two lines
    t = un.text({"state": s})
    assert t[1].count("\n") == 1 and max(len(x) for x in t[1].split("\n")) <= 20
