#!/usr/bin/env python3
"""Update on start: when the comma comes up (the car started: it loses power with the car), check GitHub for a newer
version of this branch before driving; if there is one, download it, show it, and restart into it.

updated (the background updater) only runs offroad and sleeps for its first minute, and a comma that's only powered
while the car runs is almost never offroad that long, so on its own it practically never updates. This holds
openpilot offroad for a moment at the start (hardwared's "not_start_updating"):

  checking     up to CHECK_MAX_S: waits for internet (the phone hotspot), asks GitHub for the branch's newest commit.
               Same as what's installed, or no internet: "none", drive.
  asking       newer: the screen asks "update found: slide to update" (StartUpdateYes). A swipe down, or no answer in
               ASK_MAX_S: no update this time ("skipped"), the drive starts; it asks again at the next start.
  downloading  yes: wakes updated to fetch it now (SIGHUP, as the settings' "download" does), waits for it to be
               ready (UpdateAvailable), up to DOWNLOAD_MAX_S. The screen says so; a swipe on the popup skips it
               (StartUpdateSkip) and the drive starts on this version.
  restarting   ready: says so for RESTART_SHOW_S, then reboots; the new version goes in as the comma boots.
  failed       didn't finish in time or updated failed: the drive starts on this version.

Once per boot (StartUpdate clears on manager start). Off with DisableUpdates. StartUpdate: {"state", "time" (monotonic),
"from", "to"}; hardwared holds onroad while the state is checking / downloading / restarting, each only up to its limit
(HOLD_LIMITS_S), and for hardwared's first BOOT_GRACE_S before this has written anything, so a crash never keeps the
car from starting.
"""
import os
import signal
import subprocess
import time

PARAM = "StartUpdate"
SKIP_PARAM = "StartUpdateSkip"
YES_PARAM = "StartUpdateYes"
CHECK_MAX_S = 20.0
ASK_MAX_S = 30.0
DOWNLOAD_MAX_S = 300.0
RESTART_SHOW_S = 4.0
POKE_S = 10.0  # s between wake-ups sent to updated (it may not be running yet)
HOLD = ("checking", "asking", "downloading", "restarting")
HOLD_LIMITS_S = {"checking": CHECK_MAX_S + 5, "asking": ASK_MAX_S + 5, "downloading": DOWNLOAD_MAX_S + 10, "restarting": 60.0}
BOOT_GRACE_S = 20.0  # s after hardwared starts that it waits for this to say anything


def holding(state, now: float, up_s: float) -> bool:
  """hardwared: keep openpilot offroad for now? up_s: seconds since hardwared started (this boot)."""
  if state is None:
    return up_s < BOOT_GRACE_S  # give this a moment to start
  if not isinstance(state, dict) or state.get("state") not in HOLD:
    return False
  try:
    return now - float(state.get("time", 0.0)) < HOLD_LIMITS_S[state["state"]]
  except (TypeError, ValueError):
    return False


def git(args: list[str], cwd: str, timeout: float) -> str:
  return subprocess.check_output(["git", *args], cwd=cwd, stderr=subprocess.DEVNULL, encoding="utf8", timeout=timeout).strip()


class StartUpdate:
  """The steps, with the outside world passed in (tests run it without a comma)."""

  def __init__(self, params, local_head, branch, remote_head, poke_updated, reboot, clock=time.monotonic, sleep=time.sleep):
    self.params, self.local_head, self.branch, self.remote_head = params, local_head, branch, remote_head
    self.poke_updated, self.reboot, self.clock, self.sleep = poke_updated, reboot, clock, sleep

  def _set(self, state: str, **kw) -> None:
    self.params.put(PARAM, {"state": state, "time": self.clock(), **kw})

  def run(self) -> str:
    if self.params.get_bool("DisableUpdates"):
      self._set("disabled")
      return "disabled"
    self.params.remove(SKIP_PARAM)
    self.params.remove(YES_PARAM)
    self._set("checking")
    start = self.clock()
    local, branch, remote = self.local_head(), self.branch(), None
    while remote is None and self.clock() - start < CHECK_MAX_S:
      remote = self.remote_head(branch)  # None: no internet yet
      if remote is None:
        self.sleep(2.0)
    if remote is None or remote == local:
      self._set("none")
      return "offline" if remote is None else "up to date"

    info = {"from": local[:7], "to": remote[:7]}
    self._set("asking", **info)
    start = self.clock()
    while not self.params.get_bool(YES_PARAM):
      if self.params.get_bool(SKIP_PARAM) or self.clock() - start >= ASK_MAX_S:
        self._set("skipped", **info)
        return "declined"
      self.sleep(0.5)

    self.params.remove(SKIP_PARAM)
    self._set("downloading", **info)
    start, poked = self.clock(), -1e9
    while self.clock() - start < DOWNLOAD_MAX_S:
      if self.params.get_bool(SKIP_PARAM):
        self._set("skipped", **info)
        return "skipped"
      if self.params.get_bool("UpdateAvailable"):
        self._set("restarting", **info)
        self.sleep(RESTART_SHOW_S)
        self.reboot()
        return "restarting"
      if self.clock() - poked >= POKE_S:
        poked = self.clock()
        self.poke_updated()
      self.sleep(1.0)
    self._set("failed", **info)
    return "failed"


def main() -> None:
  from openpilot.common.basedir import BASEDIR
  from openpilot.common.hardware import HARDWARE
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog

  params = Params()
  if params.get(PARAM) is not None:  # already ran this boot (restarted by the manager)
    while True:
      time.sleep(3600)

  def local_head() -> str:
    return git(["rev-parse", "HEAD"], BASEDIR, 10)

  def branch() -> str:
    return params.get("UpdaterTargetBranch") or git(["rev-parse", "--abbrev-ref", "HEAD"], BASEDIR, 10)

  def remote_head(b: str) -> str | None:
    try:
      out = git(["ls-remote", "origin", f"refs/heads/{b}"], BASEDIR, 8)
      return out.split()[0] if out else None
    except (subprocess.SubprocessError, OSError, IndexError):
      return None

  def poke_updated() -> None:
    # updated's "download now" (WaitTimeHelper.update_now)
    subprocess.run(["pkill", "-HUP", "-f", "openpilot.system.updated.updated"], check=False)

  def reboot() -> None:
    cloudlog.event("start update: restarting into the new version")
    HARDWARE.reboot()

  try:
    result = StartUpdate(params, local_head, branch, remote_head, poke_updated, reboot).run()
    cloudlog.event("start update", result=result, state=params.get(PARAM))
  except Exception:
    cloudlog.exception("start update failed")
    params.put(PARAM, {"state": "failed", "time": time.monotonic()})
  while True:  # stay up: the manager restarts a process that exits
    time.sleep(3600)


if __name__ == "__main__":
  signal.signal(signal.SIGINT, lambda *_: os._exit(0))
  main()
