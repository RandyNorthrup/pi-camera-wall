# Camera Wall

The cameras of your UniFi console on a TV, with a Raspberry Pi. You set it up once with a phone, and from then on it is there whenever the TV is on.

![The wall](docs/screenshots/3-wall.jpg)

| | |
|---|---|
| ![One camera large](docs/screenshots/5-large.jpg) | ![The first camera large, the others around it](docs/screenshots/10-large-first.jpg) |
| ![The doorbell rings](docs/screenshots/11-doorbell.jpg) | ![A camera is offline](docs/screenshots/9-trouble.jpg) |

- **Everything stays in your network.** The Pi talks to your console and to nothing else: no cloud, no account, no recording, no sound.
- **The console is found by itself**, and so are the cameras with their names.
- **Never an old picture that looks live.** If a camera stops, its picture turns gray and says since when.
- **It looks after itself.** Cameras, the console, the network and the power can go and come back in any order.

## What you need

- A UniFi console with UniFi Protect 5.3 or newer, and an administrator of it for one minute. Older consoles and cameras of other makers work through [links](#cameras-by-link).
- A Raspberry Pi with Raspberry Pi OS Lite, version 13, in the same network as the console, best with a cable. How many cameras it shows at the same time depends on the model: [measure it](#how-many-cameras).
- A TV.
- A power supply that is made for your Raspberry Pi, such as 5.1 V with 2.5 A for a 3 B+. With too little power the Pi slows down to less than half, and the wall begins to stutter. Use a short cable: a long, thin or worn one takes voltage away.

## Installation

With [Pi Home](https://github.com/RandyNorthrup/pi-home), the home screen for the Raspberry Pi: open its Pi Store on the TV, choose Camera Wall and then *Get*. Over SSH, `sudo pi-home/scripts/install.sh pi-camera-wall` does the same.

Then choose Camera Wall on the TV. In the settings of Pi Home, *when the power comes back: the app that was on* makes a display that needs nobody.

Without Pi Home, the Raspberry Pi starts straight into the wall:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/RandyNorthrup/pi-camera-wall.git
sudo pi-camera-wall/scripts/install.sh
```

`--update` gets the newest version, and `--remove` brings the text console back.

## Setting it up

![The first screen](docs/screenshots/1-setup.jpg)

1. Scan the code on the TV with a phone in the same network. On a computer, open the address next to it and type the six letters and digits. If the Raspberry Pi has a hotspot of its own, the TV shows how a phone gets in there as well, with a label for each code.
2. Choose your console. If it is not in the list, type its address.
3. Give the wall a key. In the web interface of the console, as an administrator: **Protect → Integrations → Create New API Key** (on some consoles **Settings → Control Plane → Integrations**). The console shows it only once, so copy it straight into the page.

The cameras appear on the TV. On the same page you choose which ones, in which order, and how: all of the same size or the first one large, with or without names, and whether a camera gets large by itself when the doorbell rings or a person is seen. *Show* points at a camera on the TV, so that nobody has to guess which one it is.

To change something later, press Back for the menu and choose *Set up with a phone or computer*.

The codes always fit the network that the Raspberry Pi has at that moment: a cable, a Wi-Fi, its hotspot, or several of them. After a change the TV shows the new ones within a few seconds, and without any network it says so. Pi Home tells the wall about its hotspot and the name of the Wi-Fi, in the file that `PI_HOME_NETWORK` names. Without Pi Home, the wall finds out by itself.

![The menu](docs/screenshots/6-menu.jpg)

## Using it

| | TV remote or keyboard | Controller | Mouse |
|---|---|---|---|
| Move | Arrows | D-pad or left stick | Point |
| One camera large, and back | OK | A / ✕ | Click |
| The next camera, while one is large | Left, right | Left, right | |
| Menu | Back (Esc) | B / ○ or Start | Right click |

With [Pi Home](https://github.com/RandyNorthrup/pi-home) you can also see and control the wall on a phone, a tablet or a computer: open the address of the Raspberry Pi and tap *See the wall on this screen*.

If there are more cameras than fit, the wall has pages that turn by themselves.

## How many cameras

The wall uses the small video of each camera for the tiles, and the large one for a camera that fills the screen. It watches its own work: if that gets too much, it shows fewer cameras on a page instead of stuttering, and the setup page says so.

A Raspberry Pi 3B+ shows 9 small videos (640 x 360) at the same time, 3 of medium size (1280 x 720), or one of 1920 x 1080, all with 30 pictures in a second. Newer ones show more. To see what yours manages, without a console:

```bash
cd ~/apps/pi-camera-wall
python3 -u scripts/bench.py                                          # decoding, about five minutes
sudo systemctl stop pi-home                                          # or camera-wall: the display has to be free
SDL_VIDEODRIVER=kmsdrm python3 -u scripts/bench.py --display --quick  # with drawing
sudo systemctl start pi-home
```

**Choose the encoding "Standard" (H.264) for the cameras in UniFi Protect** if the Raspberry Pi is a 4 or older. "Enhanced" (H.265) costs far more there.

## If something does not work

| The TV or the page says | What helps |
|---|---|
| No console has answered | Type its address. Consoles in another network (VLAN) are never found by themselves. The Pi has to reach the ports 443 and 7441 of the console. |
| The console does not accept the key | Make a new one, as in step 3. |
| The certificate has changed | Normal after a reset or a new console. Compare the fingerprint and confirm it at the setup page. If nothing has been changed, find out who answers at that address before you confirm. |
| The console does not show this video | In UniFi Protect, open the settings of the camera and switch on RTSPS (in some versions *Share Livestream*) for all qualities. |
| It stutters, although fewer cameras than measured are on | Often the power supply or its cable is too weak. [Pi Home](https://github.com/RandyNorthrup/pi-home#power) shows a bolt then, and tests it under *Settings → Power supply*. |
| This video is too large | It has more than 1920 × 1080 pixels, which is the most for a Raspberry Pi up to 3. |

`journalctl -u pi-home -f` (or `-u camera-wall`) shows what happens. It never contains keys, links or names of cameras.

## Cameras by link

Under *Advanced*, the setup page takes links that begin with `rtsps://` or `rtsp://`. For UniFi, the link is in the settings of a camera. Videos behind `rtsp://` are not encrypted, and the page says so.

## Security

The key is encrypted on its way to the Raspberry Pi and stays there, in a file that only one user can read. Connections to the console are encrypted and tied to its certificate. [SECURITY.md](SECURITY.md) says how, and also what this does **not** protect from.

## Working on it

```bash
pip install -r requirements-dev.txt
python scripts/demo.py              # nine cameras that exist only on your computer
python scripts/demo.py --fresh      # from the first step on
python -m pytest
ruff check .
```

`python scripts/demo.py --serve ADDRESS` is only the console, for trying a real Raspberry Pi without a real console. [docs/research.md](docs/research.md) has the sources for everything about UniFi, and what could not be verified.

The font is [M PLUS 1p](https://fonts.google.com/specimen/M+PLUS+1p), under the [SIL Open Font License](camera_wall/assets/OFL.txt). [TweetNaCl.js](https://github.com/dchest/tweetnacl-js) is in the public domain. The code is under the [MIT License](LICENSE). UniFi and UniFi Protect are trademarks of Ubiquiti Inc., which has nothing to do with this project.
