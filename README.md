


# Everything to download: one page

openpilot itself installs from the branch. This fork's extras need a few more things that aren't in the repo: Python
packages, two small models, rclone and your own sign-ins. This page lists all of them, which feature needs each one,
and how to install it. Each one is a one-time setup.

Everything below runs on the comma over SSH (Settings → Developer → Enable SSH, with your GitHub username under SSH
Keys, then `ssh comma@<comma-ip>`), unless it says "on your PC". **First, in every new SSH session**, switch to
openpilot's Python. A plain SSH shell uses the system's Python, which has no `pip` and can't run openpilot:

```
source /usr/local/venv/bin/activate
```

## comma 3X and comma four

The steps are the same on both: they run the same AGNOS and the same openpilot folders. Do them once on each comma;
nothing is shared between devices, and each needs its own copy of `rclone.conf` (step 3d).

| | comma 3X | comma four |
|---|---|---|
| Turn on SSH | Settings → Developer → Enable SSH, and your GitHub username under SSH Keys | The same, in Settings → Developer |
| Its IP address (for `ssh` and `scp`) | Settings → Network → **Advanced** → IP Address | Settings → Network: shown under your Wi-Fi's name |
| Where this fork's switches are (yolo stop signs, google drive, side camera) | Settings → **Extras** (yolo stop signs under Stop-Line Assist; google drive with the blind spot camera) | Settings → **Developer** |
| Says when Google Drive is set up | No note: use the check in step 3 | "google drive" in Developer says **ready** |

## At a glance

| What | Size | Needed for | Kept through comma updates? |
|---|---|---|---|
| [1. PyAV (video encoder)](#1-pyav-the-video-encoder) | 28 MB download, 64 MB installed | Sentry on comma connect, dashcam videos on Google Drive, the connect overlay, YouTube Live, selfie MP4s | Yes (in `/data`) |
| [2. onnxruntime](#2-onnxruntime-and-the-yolox-model) | 23 MB | Side camera "car on your right", YOLO stop signs, people and bikes ahead (speed lock), passenger check | **No**: install again after an AGNOS update |
| [2. YOLOX-Nano model](#2-onnxruntime-and-the-yolox-model) | 3.7 MB | The same as onnxruntime | Yes (in `/data`) |
| [3. rclone + your Google sign-in](#3-rclone-and-your-google-sign-in) | 29 MB | Dashcam and black box clips to Google Drive, voice memos to Drive, pothole sharing | Yes (in `/data`) |
| [4. Vosk + small English model](#4-vosk-and-the-speech-model) | 2.4 MB + 41 MB | The voice assistant ("hey comma", voice commands) | Vosk: **no**, the model: yes |
| [5. YouTube stream key](#5-youtube-stream-key) | none | YouTube Live | Yes |
| [Nothing to download](#already-included-nothing-to-download) | none | Narrator voices, AGNOS, driving models | Included |

Without one of these, only its feature is missing. The comma still drives normally, and each feature says what's
missing in its log or its settings note.

---

## 1. PyAV, the video encoder

openpilot's Python can't make H.264 video. PyAV adds that (it brings its own FFmpeg with x264).

```
python -m pip install --target /data/dashcam/pylib av
```

**Check it.** It should print the version and `True True`:

```
cd /data/openpilot && python3 -c "from openpilot.selfdrive.dashcam import small; av = small._av(); print(av.__version__, 'libx264' in av.codecs_available, small.have_encoder())"
```

Then **reboot**: the sentry and dashcam programs only look for the encoder when they start.

## 2. onnxruntime and the YOLOX model

The object detector (YOLOX-Nano, Apache 2.0) runs with onnxruntime on the comma's CPU. One install covers the side
camera, stop signs, people/bikes ahead and the passenger check.

```
pip install onnxruntime
cd /data/openpilot && python -m openpilot.selfdrive.dashcam.stopsignd setup     # the model -> /data/dashcam/yolox_nano.onnx
sudo reboot
```

**Check it:**

```
python3 -c "import onnxruntime; print('onnxruntime', onnxruntime.__version__)"; ls -la /data/dashcam/yolox_nano.onnx
```

> onnxruntime goes into the system's Python, outside `/data`, so **an AGNOS update removes it** (the model file
> stays). If the side camera warning, stop signs or the people check stop working after an update, run
> `pip install onnxruntime` again and reboot.

Then turn on the features that use it: **yolo stop signs** (comma 3X: Settings → Extras, under Stop-Line Assist;
comma four: Settings → Developer; or sunnylink Developer → YOLO Stop Signs), the side camera warning, and speed lock's
people/bikes check. More detail: `openpilot/selfdrive/dashcam/YOLO.md`.

## 3. rclone and your Google sign-in

Everything that goes to your own Google Drive uses rclone with a remote named `gdrive`: the dashcam's videos, the
black box clips after a drive, and voice memos. Pothole sharing uses a second remote, `potholes`.

**a. Make your own Google client ID (about 10 minutes, on your PC).** Follow
https://rclone.org/drive/#making-your-own-client-id. At console.cloud.google.com:
1. New project, enable the **Google Drive API**.
2. OAuth consent screen: **External**. Data Access scope: `https://www.googleapis.com/auth/drive.file`.
3. Clients → Create client → **Desktop app**. Copy the client ID and secret.
4. Audience → **Publish app**. Left in Testing, the sign-in expires every week and uploads stop. If Publish is greyed
   out, add a home page and privacy link under Branding (your fork's GitHub URL works).

**b. Make the `gdrive` remote (on your PC).** Install rclone (https://rclone.org/install/; on Windows, unzip it and open
a terminal in that folder), then `rclone config`: new remote **`gdrive`**, storage **drive**, paste your client ID and
secret, scope **drive.file**, no advanced config, sign in with the browser (on the "unverified app" warning: Advanced →
Go to rclone, it's your own app). `rclone config file` shows where `rclone.conf` is.

**c. Put rclone on the comma** (there's no unzip, so Python unpacks it):

```
mkdir -p /data/rclone && cd /data/rclone
curl -LO https://downloads.rclone.org/rclone-current-linux-arm64.zip
python3 -c "import zipfile; z = zipfile.ZipFile('rclone-current-linux-arm64.zip'); n = [x for x in z.namelist() if x.endswith('/rclone')][0]; open('rclone', 'wb').write(z.read(n))"
chmod +x rclone && rm rclone-current-linux-arm64.zip
```

**d. Copy your sign-in to the comma (on your PC, Windows):**

```
scp -i "%USERPROFILE%\.ssh\comma_ed25519" "%APPDATA%\rclone\rclone.conf" comma@COMMA_IP:/data/rclone/rclone.conf
```

Put the comma's IP in place of `COMMA_IP`, then on the comma: `chmod 600 /data/rclone/rclone.conf`.

> `rclone.conf` holds your Google sign-in. Never put it in the openpilot folder, a commit or a message.

**Check it** (shows your Drive's storage):

```
/data/rclone/rclone about gdrive: --config /data/rclone/rclone.conf
```

On the comma four, "google drive" in Settings → Developer says **ready** once everything's set. The 3X has no such
note: the check above is the way to tell.

**Pothole sharing** needs a second remote, `potholes`, locked to the shared pothole-map folder with the wider `drive`
scope. Its steps are in `openpilot/selfdrive/potholes/SHARING.md`. The rclone program from step c is shared.

## 4. Vosk and the speech model

The voice assistant hears you with Vosk, offline, on the comma.

```
pip install vosk
mkdir -p /data/voice && cd /data/voice
curl -LO https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
python3 -m zipfile -e vosk-model-small-en-us-0.15.zip . && rm vosk-model-small-en-us-0.15.zip
cd /data/openpilot && python3 -m openpilot.selfdrive.voice.voiced check
```

`check` says whether Vosk and the model are there and whether the model knows all of the assistant's words.

> Like onnxruntime, Vosk is outside `/data`: after an AGNOS update run `pip install vosk` again (the model stays).

More: `openpilot/selfdrive/voice/README.md`.

## 5. YouTube stream key

Not a download. YouTube Live uses PyAV (step 1) and your channel's stream key. Get the key in YouTube Studio (Create →
Go live → Stream → Stream key), then save it on the comma, between the quotes:

```
cd /data/openpilot && python3 -c "from openpilot.common.params import Params; Params().put('YouTubeStreamKey', 'PASTE-KEY-HERE')"
```

> The stream key is a password for your channel. Don't show it or share it. Full guide:
> `openpilot/selfdrive/dashcam/YOUTUBE_LIVE.md`.

## Already included, nothing to download

- **Narrator voices.** Every line the narrator says is in the repo, in all four voices
  (`openpilot/selfdrive/assets/sounds/narration/`). Piper is only needed on a PC to make *new* lines
  (`tools/narration/`); the comma can't run it.
- **AGNOS.** The branch says which AGNOS it needs; the comma updates itself on the first boot after installing the
  branch (a few minutes and a reboot, parked on Wi-Fi). `cat /VERSION` shows the version it's on.
- **Driving models.** Downloaded by the comma itself from Settings → Models.
- **USB cameras and mic.** No drivers needed: plug them into the hub. Which camera is left, right or rear:
  `python -m openpilot.selfdrive.dashcam.cameras list` (see `openpilot/selfdrive/dashcam/README.md`). A camera mounted on its
  side: `cameras turn right 90`; shown as filmed instead of mirrored: `cameras flip right on`.

## Check everything at once

```
source /usr/local/venv/bin/activate && cd /data/openpilot
python3 -c "from openpilot.selfdrive.dashcam import small; print('PyAV encoder:', small.have_encoder())"
python3 -c "import onnxruntime" 2>/dev/null && echo "onnxruntime: yes" || echo "onnxruntime: NO (step 2)"
ls /data/dashcam/yolox_nano.onnx >/dev/null 2>&1 && echo "YOLOX model: yes" || echo "YOLOX model: NO (step 2)"
ls /data/rclone/rclone /data/rclone/rclone.conf >/dev/null 2>&1 && echo "rclone: yes" || echo "rclone: NO (step 3)"
python3 -c "import vosk" 2>/dev/null && echo "vosk: yes" || echo "vosk: NO (step 4)"
ls -d /data/voice/vosk-model* >/dev/null 2>&1 && echo "speech model: yes" || echo "speech model: NO (step 4)"
[ -s /data/params/d/YouTubeStreamKey ] && echo "YouTube key: saved" || echo "YouTube key: none (step 5)"
echo "AGNOS $(cat /VERSION)"
```

## Or let Claude do it

Instead of typing all of this, you can connect Claude (Claude Code, on your PC) to your comma and ask it to do the
setup. It works over the same SSH connection, on your home Wi-Fi.

1. **Make an SSH key on your PC** (once). In PowerShell:
   ```
   ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\comma_ed25519"
   ```
2. **Add the key to GitHub.** github.com → Settings → SSH and GPG keys → New SSH key, and paste the contents of
   `comma_ed25519.pub`.
3. **Let the comma use it.** On the comma, Settings → Developer → Enable SSH, and enter your GitHub username under SSH
   Keys. The comma fetches your key from GitHub.
4. **Find the comma's IP address** (see the table at the top) and make sure the PC and the comma are on the same Wi-Fi.
5. **Ask Claude**, for example:
   > My comma 3X is at 192.168.1.50, SSH key `~/.ssh/comma_ed25519`. Set up everything in SETUP_DOWNLOADS.md and tell
   > me what's missing.

Claude checks the comma, runs the steps, and tells you what it found. A few things stay with you, because they're your
accounts: Claude asks before each download, and **you** do the Google steps (making the client ID and signing in to
rclone on your PC, step 3a and b) and paste your own YouTube stream key. Keep the car parked while it works: it
may need to reboot the comma.








![](https://user-images.githubusercontent.com/47793918/233812617-beab2e71-57b9-479e-8bff-c3931347ca40.png)

## 🌞 What is sunnypilot?
[sunnypilot](https://github.com/sunnyhaibin/sunnypilot) is a fork of comma.ai's openpilot, an open source driver assistance system. sunnypilot offers the user a unique driving experience for over 300+ supported car makes and models with modified behaviors of driving assist engagements. sunnypilot complies with comma.ai's safety rules as accurately as possible.

## 💭 Join our Community Forum
Join the official sunnypilot community forum to stay up to date with all the latest features and be a part of shaping the future of sunnypilot!
* https://community.sunnypilot.ai/

## Documentation
https://docs.sunnypilot.ai/ is your one stop shop for everything from features to installation to FAQ about the sunnypilot

## 🚘 Running on a dedicated device in a car
First, check out this list of items you'll need to [get started](https://community.sunnypilot.ai/t/getting-started-using-sunnypilot-in-your-supported-car/251).

## Installation
Next, refer to the sunnypilot community forum for [installation instructions](https://community.sunnypilot.ai/t/read-before-installing-sunnypilot/254), as well as a complete list of [Recommended Branch Installations](https://community.sunnypilot.ai/t/recommended-branch-installations/235).

## 🎆 Pull Requests
We welcome both pull requests and issues on GitHub. Bug fixes are encouraged.

Pull requests should be against the most current `master` branch.

## 📊 User Data

By default, sunnypilot uploads the driving data to comma servers. You can also access your data through [comma connect](https://connect.comma.ai/).

sunnypilot is open source software. The user is free to disable data collection if they wish to do so.

sunnypilot logs the road-facing camera, CAN, GPS, IMU, magnetometer, thermal sensors, crashes, and operating system logs.
The driver-facing camera and microphone are only logged if you explicitly opt-in in settings.

By using this software, you understand that use of this software or its related services will generate certain types of user data, which may be logged and stored at the sole discretion of comma. By accepting this agreement, you grant an irrevocable, perpetual, worldwide right to comma for the use of this data.

## Licensing

sunnypilot is released under the [MIT License](LICENSE). This repository includes original work as well as significant portions of code derived from [openpilot by comma.ai](https://github.com/commaai/openpilot), which is also released under the MIT license with additional disclaimers.

The original openpilot license notice, including comma.ai’s indemnification and alpha software disclaimer, is reproduced below as required:

> openpilot is released under the MIT license. Some parts of the software are released under other licenses as specified.
>
> Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys’ fees and costs) which arise out of, relate to or result from any use of this software by user.
>
> **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> NO WARRANTY EXPRESSED OR IMPLIED.**

For full license terms, please see the [`LICENSE`](LICENSE) file.

## 💰 Support sunnypilot
If you find any of the features useful, consider becoming a [sponsor on GitHub](https://github.com/sponsors/sunnyhaibin) to support future feature development and improvements.


By becoming a sponsor, you will gain access to exclusive content, early access to new features, and the opportunity to directly influence the project's development.


<h3>GitHub Sponsor</h3>

<a href="https://github.com/sponsors/sunnyhaibin">
  <img src="https://user-images.githubusercontent.com/47793918/244135584-9800acbd-69fd-4b2b-bec9-e5fa2d85c817.png" alt="Become a Sponsor" width="300" style="max-width: 100%; height: auto;">
</a>
<br>

<h3>PayPal</h3>

<a href="https://paypal.me/sunnyhaibin0850" target="_blank">
<img src="https://www.paypalobjects.com/en_US/i/btn/btn_donateCC_LG.gif" alt="PayPal this" title="PayPal - The safer, easier way to pay online!" border="0" />
</a>
<br></br>

Your continuous love and support are greatly appreciated! Enjoy 🥰

<span>-</span> Jason, Founder of sunnypilot
