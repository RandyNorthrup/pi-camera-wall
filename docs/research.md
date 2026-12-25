# What is known about UniFi Protect, and from where

As of December 2026. Statements are marked with where they come from: **official** (Ubiquiti, Raspberry Pi, Debian), **community** (projects and users that work with it), **tried** (it worked with a real console and a Raspberry Pi 3 Model B+), or **not verified** (it could not be tried here).

## The interface

| Statement | Source |
|---|---|
| The console has a local interface at `https://CONSOLE/proxy/protect/integration/v1` with the header `X-API-KEY`. | Official: [UniFi Protect API 7.3.70](https://developer.ui.com/protect/v7.3.70/gettingstarted) |
| `GET /cameras` has the id, the name and the state (`CONNECTED`, `CONNECTING`, `DISCONNECTED`). | Official: same documentation |
| `GET` and `POST /cameras/{id}/rtsps-stream` read and create links for `high`, `medium`, `low` and `package`. All cameras have the first three. | Official: [create RTSPS streams](https://developer.ui.com/protect/v7.3.70/post-v1camerasidrtsps-stream) |
| `/subscribe/events` is a WebSocket with events such as `ring` and `smartDetectZone`, which has the kinds of what was seen, for example `person`. | Official: same documentation |
| It came with Protect 5.3. | Community: [uiprotect](https://github.com/uilibs/uiprotect/discussions/442) |
| Some versions answer `POST rtsps-stream` with 400, while `GET` works. The wall then uses the links that exist. | Community: [protect-your-iris](https://github.com/pueblokc/protect-your-iris) |

## The key

The official documentation says for a local console: sign in to the local site, open the section *Integrations*, choose *Create New API Key*, and copy it at once, because it is only shown once. The way there, **Settings → Control Plane → Integrations**, and that it takes an administrator, is from the community ([Home Assistant](https://www.home-assistant.io/integrations/unifiprotect/), uiprotect). Names in the menu can differ between versions: on the console that this was **tried** with, it is **Protect → Integrations**.

## The videos

| Statement | Source |
|---|---|
| Links look like `rtsps://CONSOLE:7441/TOKEN?enableSrtp`. | Official: the examples of the documentation |
| Without `?enableSrtp`, the video comes within the TLS connection without a second encryption. The wall leaves it out for that reason. | Community: this is how [go2rtc](https://github.com/AlexxIT/go2rtc) does it. **Tried** |
| "Standard" encoding is H.264, "Enhanced" is H.265, in the links as well. | Community: Home Assistant and the forum of Ubiquiti |
| Size and rate of `low`, `medium` and `high` for each camera. | Not documented. The wall takes what comes and measures its own work |
| Links to videos have to be switched on in the settings of a camera if the interface cannot do it (*RTSPS* or *Share Livestream*). | Community. The place in the menu is **not verified** |

## Finding the console

UniFi devices answer a UDP packet `01 00 00 00` on port 10001, sent to everybody or to the group 233.89.188.1. The answer has fields with the name and the model. Ubiquiti does not document this. The wall follows [unifi-discovery](https://github.com/uilibs/unifi-discovery) and then checks whether UniFi Protect answers at that address: `GET /proxy/protect/api` without a sign-in gives 401. **Tried**: the console is found within three seconds. Typing the address always works.

## The Raspberry Pi

| Statement | Source |
|---|---|
| The video chip of the 3 Model B+ decodes H.264 up to 1080p30, and no H.265. | Official: [product brief](https://datasheets.raspberrypi.com/rpi3/raspberry-pi-3-b-plus-product-brief.pdf) |
| The Raspberry Pi 5 has no hardware for H.264, but manages it with the processor. | Community: [Jeff Geerling](https://www.jeffgeerling.com/blog/2023/answering-some-questions-about-raspberry-pi-5) |
| Raspberry Pi OS 13 has PyAV 14.2, PyNaCl 1.5 and websocket-client 1.8. | Official: Debian ([av](https://packages.debian.org/trixie/python3-av), [nacl](https://packages.debian.org/trixie/python3-nacl), [websocket](https://packages.debian.org/trixie/python3-websocket)) |
| Raspberry Pi OS 12 has PyAV 10, which is older than anything that this program was tried with. | Official: Debian ([av](https://packages.debian.org/bookworm/python3-av)) |
| FFmpeg reaches the video chip through `h264_v4l2m2m` and `/dev/video10`, but this does not help. | Measured on a 3 Model B+: its pictures lie in memory that is slow to read, so 1080p came to the display 16 times in a second, and 55 times with the processor. The wall does not use the chip |
| The H.265 hardware of the Raspberry Pi 4 and 5 | Not used by the wall. FFmpeg reaches it in another way (a *hwaccel* of `v4l2request`) that PyAV of Raspberry Pi OS does not offer in a way that could be tried here |

## The encryption of the setup page

[TweetNaCl.js](https://github.com/dchest/tweetnacl-js) 1.0.3 from npm, unchanged, was [audited by Cure53](https://cure53.de/tweetnacl.pdf). On the Raspberry Pi, libsodium (PyNaCl) does the same.
