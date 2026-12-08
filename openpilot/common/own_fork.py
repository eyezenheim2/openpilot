"""Updates only ever come from your own fork (github.com/eyezenheim2/openpilot), never from sunnypilot or anyone
else's: the updater and the home screen's long-press pull check the comma's git remote first and do nothing if it
points anywhere else."""
import re
import subprocess

OWN_REPO = "eyezenheim2/openpilot"


def origin_repo(path: str) -> str:
  """'owner/repo' of the git remote 'origin' at `path`, or '' if it can't be read."""
  try:
    url = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"], capture_output=True, text=True,
                         timeout=10).stdout.strip()
  except (OSError, subprocess.SubprocessError):
    return ""
  m = re.search(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$", url)
  return m.group(1).lower() if m else ""


def is_own_fork(path: str) -> bool:
  return origin_repo(path) == OWN_REPO.lower()
