# Security

Camera Wall shows pictures from places that matter to somebody. This page says what it does to protect them, and where that ends.

## What it does

- **Local only.** The program contacts the console, and the cameras that you add by link. Nothing goes to the internet. Nothing is recorded, and sound is never requested.
- **The console is recognized.** Consoles have certificates that no authority has signed. The wall remembers the SHA-256 fingerprint at the first contact, before it sends the key, and checks it with every connection, also with those that carry the videos. If the certificate changes, the wall stops and asks. Nothing is sent to a console with another certificate.
- **The videos are encrypted.** They come over RTSPS (TLS). The decoder does not check certificates itself, so it connects to a tunnel within the program, on `127.0.0.1`, and only the tunnel talks to the console.
- **The setup page is for people in front of the TV.** It asks for a code that is only shown there. After five wrong ones there is a new code. Once the wall is set up, the TV only shows a code when somebody asks for it. It is good for one page and five minutes, and a page has to give a new one after an hour without use.
- **What the page sends is encrypted.** A browser accepts no certificate of a Raspberry Pi, so the page comes over plain HTTP. It therefore agrees on a secret with the program itself (X25519) and encrypts every message (XSalsa20-Poly1305), with TweetNaCl in the browser and libsodium on the Raspberry Pi. Somebody who only listens learns neither the key nor the names of the cameras. Repeated and changed messages are refused.
- **The key is write-only.** The page never shows it again, and neither the page nor the log contains links to videos. Key and links are in `~/.camera_wall.json`, which only the user of the program can read (0600).
- **No pictures on the page.** Whoever opens it sees names and states, no cameras.
- **Few rights.** The program runs as a normal user, on port 8080. Other websites cannot use the page (content type, Content Security Policy, no frames).

## What it does not protect from

- **Somebody who actively changes traffic in your network during the setup.** The page itself comes over plain HTTP. An attacker between the phone and the Raspberry Pi, for example with forged ARP answers, can deliver another page that passes the key on. The encryption only stops those who listen. If you do not trust the network, do the setup on a computer that is connected directly to the Raspberry Pi, or with SSH:

  ```bash
  ssh -L 8080:127.0.0.1:8080 user@raspberry-pi     # then open http://127.0.0.1:8080
  ```

- **A console that was wrong from the first contact on.** The first certificate is taken on trust. The page shows its fingerprint. Compare it with the one that your browser shows for the console, and you know.
- **Somebody who has the Raspberry Pi or its SD card.** The key has to be there in a form that the program can use after a power cut, without a person. Whoever takes the card can read it. Then delete the key at the console.
- **Somebody who can become root** on the Raspberry Pi, or who controls the user that the program runs as. Other apps in Pi Home run as the same user.
- **The rights of the key.** The documentation of UniFi Protect knows no keys that may only watch. The same key can also change settings, of cameras and of other devices, up to the alarm. The wall only reads, with one exception: for a camera without links it asks the console to create them for the qualities low, medium and high. These links stay on the console until you switch them off there. Whoever knows such a link sees the camera without a password.
- **Other programs on the Raspberry Pi.** While a video runs, they could connect to its tunnel on `127.0.0.1` if they guess its port and know the link.
- **Links with `rtsp://`.** They are not encrypted. The page warns about it.
- **People who see the TV.** Think about what is on it, and who walks by. If the Raspberry Pi has a hotspot, its name and password are on the TV together with the codes for the setup page.

## Recommendations

- Make a key of its own for each wall, so that you can delete one without touching the others.
- Put the Raspberry Pi in the network of the cameras, or allow only TCP 443 and 7441 from it to the console.
- Keep Raspberry Pi OS up to date. The program that decodes the videos (FFmpeg) comes from there.

## Reporting a vulnerability

Please open a private GitHub Security Advisory in the **Security** tab of this repository instead of a public issue.
