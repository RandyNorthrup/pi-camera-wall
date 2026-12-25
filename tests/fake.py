"""A UniFi console that exists only on this computer: web interface, events, and videos over RTSPS.

It behaves as https://developer.ui.com/protect describes the real one. The
videos are test pictures that move, so that everything behind it is real: TLS,
RTSP, the decoder and the display.
"""

import base64
from datetime import datetime, timedelta, UTC
from fractions import Fraction
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import socketserver
import ssl
import struct
import threading
import time

import av
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import numpy as np

KEY = "test-key-0123456789"
SIZES = {"low": (640, 360), "medium": (1280, 720), "high": (1920, 1080)}
RATE = 15
_clips = {}


def certificate(folder, name="unifi.local"):
    """A new self-signed one, as a file with key and certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    signed = x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key()).serial_number(x509.random_serial_number()) \
        .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30)).sign(key, hashes.SHA256())
    file = folder / f"{signed.serial_number:x}.pem"
    file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) + signed.public_bytes(serialization.Encoding.PEM))
    return file, hashlib.sha256(signed.public_bytes(serialization.Encoding.DER)).hexdigest()


def picture(width, height, at, hue):
    """A simple scene with something that moves, as RGB. ``hue``: 0 to 1."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    x, y = x / width, y / height
    base = 0.5 + 0.5 * np.cos(2 * np.pi * (hue + np.array([0, 0.33, 0.67])))
    ground = (0.25 + 0.5 * (1 - y))[..., None] * (0.35 + 0.65 * base)
    ground[y > 0.62] = (0.28 + 0.1 * np.sign(np.sin(x * 40) * np.sin(y * 40)))[y > 0.62][:, None] * np.array([1.0, 0.95, 0.9])
    cx = 0.5 + 0.35 * np.cos(2 * np.pi * at)
    body = (np.abs(x - cx) < 0.035) & (y > 0.4) & (y < 0.8) | (np.hypot((x - cx) * width / height, y - 0.35) < 0.05)
    ground[body] = 0.95, 0.9, 0.85
    return (np.clip(ground, 0, 1) * 255).astype(np.uint8)


def clip(width, height, hue=0.0, codec="libx264", seconds=2, rate=RATE):
    """[list of NAL units of each picture] of a loop, from one complete picture to the next."""
    known = width, height, hue, codec, seconds, rate
    if known not in _clips:
        context = av.CodecContext.create(codec, "w")
        context.width, context.height, context.pix_fmt = width, height, "yuv420p"
        context.time_base, context.framerate = Fraction(1, rate), rate
        count = seconds * rate
        context.gop_size = count
        context.options = {"preset": "ultrafast", "crf": "30", **({"x264-params": "scenecut=0:bframes=0:repeat-headers=1"} if codec == "libx264" else
                                                               {"x265-params": "log-level=none:scenecut=0:bframes=0:repeat-headers=1"})}
        packets = []
        small = 640 / width
        for number in range(count):
            image = picture(640, round(height * small), number / count, hue)
            if width != 640:
                image = image.repeat(round(width / 640 + 0.49), 0).repeat(round(width / 640 + 0.49), 1)[:height, :width]
            frame = av.VideoFrame.from_ndarray(image[:height, :width], format="rgb24")
            frame.pts = number
            packets += context.encode(frame.reformat(format="yuv420p"))
        packets += context.encode(None)
        _clips[known] = [_split(bytes(packet)) for packet in packets]
    return _clips[known]


def _split(data):
    """The NAL units between the start codes."""
    parts, at = [], 0
    while (found := data.find(b"\x00\x00\x01", at)) >= 0:
        parts.append((found, found + 3))
        at = found + 3
    ends = [start for start, _ in parts[1:]] + [len(data)]
    return [data[begin:end].rstrip(b"\x00") if end != len(data) else data[begin:end] for (_, begin), end in zip(parts, ends, strict=True)]


class Camera:
    def __init__(self, number, name, online=True, codec="libx264", shape=None):
        self.id, self.name, self.online, self.codec, self.hue = f"66d025b301ebc903e8000{number:03x}", name, online, codec, number * 0.13 % 1
        self.sizes = dict(SIZES) if shape is None else {quality: shape for quality in SIZES}
        self.tokens = {}            # {quality: path}
        self.frozen = False         # it is there, but sends no more pictures
        self.silent = False         # it accepts a connection and never answers


class Console:
    """Starts at once. ``host`` is what one types at the setup page."""

    def __init__(self, folder, cameras, *, port=0, video_port=0, where="127.0.0.1"):
        self.where = where
        self.folder, self.cameras, self.key, self.version = folder, cameras, KEY, "7.3.70"
        self.file, self.pin = certificate(folder)
        self.asked, self.listeners, self.connections = [], [], set()
        self.refuse_post = False
        self.discovery = None
        self.start(port, video_port)

    def start(self, port=0, video_port=0):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.file)
        self._web, self._video = _Web((self.where, port), _Interface), _Videos((self.where, video_port), _Video)
        for server in self._web, self._video:
            server.console, server.context = self, context
            threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.port, self.video_port = self._web.server_address[1], self._video.server_address[1]
        self.host = f"{self.where}:{self.port}"

    def stop(self):
        for server in self._web, self._video:
            server.shutdown()
            server.server_close()
        for connection in list(self.connections):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.connections.clear()
        self.listeners.clear()

    def restart(self, *, new_certificate=False):
        """As after an update. All links to videos become invalid as well, if the certificate is new."""
        self.stop()
        if new_certificate:
            self.file, self.pin = certificate(self.folder)
        self.start(self.port, self.video_port)

    def tell(self, kind, camera, **more):
        """Send an event to everybody who listens."""
        event = {"type": "add", "item": {"id": f"event-{time.monotonic_ns()}", "modelKey": "event", "type": kind, "start": 1, "device": camera.id, **more}}
        for listener in list(self.listeners):
            listener(json.dumps(event).encode())

    def links(self, camera):
        return {quality: f"rtsps://192.168.1.1:{self.video_port}{camera.tokens[quality]}?enableSrtp" if quality in camera.tokens else None for quality in (*SIZES, "package")}

    def find(self):
        """Answer the question that finds consoles. Returns the port."""
        line = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        line.bind(("127.0.0.1", 0))

        def answer():
            while True:
                try:
                    data, address = line.recvfrom(100)
                except OSError:
                    return
                if data == b"\x01\x00\x00\x00":
                    fields = b"".join(struct.pack(">BH", kind, len(value)) + value for kind, value in ((1, b"\x02" * 6), (0x0b, b"Front-Office"), (0x06, "Front Office é".encode()), (0x0c, b"UCKP")))
                    line.sendto(struct.pack(">BBH", 1, 0, len(fields)) + fields, address)

        threading.Thread(target=answer, daemon=True).start()
        self.discovery = line
        return line.getsockname()[1]


class _Encrypted:
    """TLS for each connection in its own thread, so that a silent one stops nobody."""

    daemon_threads, allow_reuse_address = True, True

    def finish_request(self, request, client_address):
        request.settimeout(10)
        try:
            with self.context.wrap_socket(request, server_side=True) as line:
                self.console.connections.add(line)
                self.RequestHandlerClass(line, client_address, self)
        except (OSError, ValueError):
            pass

    def handle_error(self, *_):
        pass


class _Web(_Encrypted, ThreadingHTTPServer):
    pass


class _Videos(_Encrypted, socketserver.ThreadingTCPServer):
    pass


class _Interface(BaseHTTPRequestHandler):
    base = "/proxy/protect/integration/v1"

    def log_message(self, *_):
        pass

    def answer(self, value, code=200):
        content = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        console = self.server.console
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "null")
        console.asked.append((self.command, self.path, body))
        if not self.path.startswith(self.base):
            self.answer({"error": "sign in"}, 401 if self.path.startswith("/proxy/protect/api") else 404)
            return
        path = self.path.removeprefix(self.base)
        if self.headers.get("X-API-KEY") != console.key:
            self.answer({"error": "Unauthorized", "name": "UNAUTHORIZED"}, 401)
        elif path == "/meta/info":
            self.answer({"applicationVersion": console.version})
        elif path == "/nvrs":
            self.answer({"id": "1", "modelKey": "nvr", "name": "Front Office"})
        elif path == "/cameras":
            self.answer([{"id": camera.id, "modelKey": "camera", "name": camera.name, "state": "CONNECTED" if camera.online else "DISCONNECTED", "type": "UVC G5 Bullet"} for camera in console.cameras])
        elif path == "/subscribe/events":
            self.listen()
        elif path.endswith("/rtsps-stream"):
            camera = next((camera for camera in console.cameras if camera.id == path.split("/")[2]), None)
            if camera is None:
                self.answer({"error": "Not found", "name": "NOT_FOUND"}, 404)
            elif self.command == "POST":
                if console.refuse_post:
                    self.answer({"error": "Bad request", "name": "BAD_REQUEST"}, 400)
                    return
                for quality in body["qualities"]:
                    camera.tokens.setdefault(quality, f"/{hashlib.sha256(f'{camera.id}{quality}{time.monotonic_ns()}'.encode()).hexdigest()[:16]}")
                self.answer({quality: link for quality, link in console.links(camera).items() if link and quality in body["qualities"]})
            else:
                self.answer(console.links(camera))
        else:
            self.answer({"error": "Not found", "name": "NOT_FOUND"}, 404)

    do_POST = do_GET

    def listen(self):
        """The other side of a WebSocket, just enough to send short texts."""
        accept = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()  # noqa: S324
        self.wfile.write(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        gone = threading.Event()

        def send(text):
            try:
                self.connection.sendall((struct.pack(">BB", 0x81, len(text)) if len(text) < 126 else struct.pack(">BBH", 0x81, 126, len(text))) + text)
            except OSError:
                gone.set()

        self.server.console.listeners.append(send)
        gone.wait(600)


class _Video(socketserver.StreamRequestHandler):
    """RTSP as in RFC 2326, with the video inside of the same connection."""

    def handle(self):
        console, line = self.server.console, self.connection
        line.settimeout(60)
        path = None
        while request := self.rfile.readline(4096).decode("latin-1").strip():
            headers = {}
            while text := self.rfile.readline(4096).decode("latin-1").strip():
                name, _, value = text.partition(":")
                headers[name.lower()] = value.strip()
            method, address, _ = request.split(" ")
            console.asked.append((method, address, None))
            path = "/" + address.split("/", 3)[3].split("?")[0].split("/")[0]
            camera, quality = next(((camera, quality) for camera in console.cameras for quality, token in camera.tokens.items() if token == path), (None, None))
            if camera is not None and camera.silent:
                time.sleep(60)
                return
            if method == "OPTIONS":
                self.reply(headers, "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER")
            elif camera is None or not camera.online:
                self.reply(headers, code="404 Not Found")
            elif method == "DESCRIBE":
                self.reply(headers, f"Content-Base: rtsps://192.168.1.1:7441{path}/", "Content-Type: application/sdp", body=self.describe(camera, quality))
            elif method == "SETUP":
                self.reply(headers, "Session: 12345678;timeout=60", "Transport: RTP/AVP/TCP;unicast;interleaved=0-1")
            elif method == "PLAY":
                self.reply(headers, "Session: 12345678", "Range: npt=0.000-")
                self.play(camera, quality)
                return
            else:
                self.reply(headers)
                if method == "TEARDOWN":
                    return

    def reply(self, asked, *headers, code="200 OK", body=""):
        lines = [f"RTSP/1.0 {code}", f"CSeq: {asked.get('cseq', 0)}", *headers, *([f"Content-Length: {len(body)}"] if body else []), "", body]
        self.connection.sendall("\r\n".join(lines).encode())

    def describe(self, camera, quality):
        first = clip(*camera.sizes[quality], camera.hue, camera.codec)[0]
        if camera.codec == "libx264":
            sets = ",".join(base64.b64encode(unit).decode() for unit in first if unit[0] & 31 in (7, 8))
            kind, facts = "H264", f"packetization-mode=1;profile-level-id=42C01E;sprop-parameter-sets={sets}"
        else:
            named = {32: "sprop-vps", 33: "sprop-sps", 34: "sprop-pps"}
            kind, facts = "H265", ";".join(f"{named[unit[0] >> 1 & 63]}={base64.b64encode(unit).decode()}" for unit in first if unit[0] >> 1 & 63 in named)
        # A camera has sound as well. Nobody should ask for it.
        return "\r\n".join(("v=0", "o=- 0 0 IN IP4 127.0.0.1", "s=Session", "t=0 0", "a=control:*", "m=audio 0 RTP/AVP 97", "a=rtpmap:97 opus/48000/2", "a=control:trackID=0",
                             "m=video 0 RTP/AVP 96", f"a=rtpmap:96 {kind}/90000", f"a=fmtp:96 {facts}", "a=control:trackID=1", ""))

    def play(self, camera, quality):
        pictures, number, sequence, began = clip(*camera.sizes[quality], camera.hue, camera.codec), 0, 0, time.monotonic()
        stopped = threading.Event()

        def drain():
            try:
                while self.rfile.read(4):
                    pass
            except (OSError, ValueError):
                pass
            stopped.set()

        threading.Thread(target=drain, daemon=True).start()
        while not stopped.is_set():
            wait = began + number / RATE - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            while camera.frozen and not stopped.is_set():
                time.sleep(0.05)
                began = time.monotonic() - number / RATE
            if not camera.online:
                self.connection.shutdown(socket.SHUT_RDWR)  # the thread that still reads would keep it open otherwise
                return
            units = pictures[number % len(pictures)]
            for place, unit in enumerate(units):
                for payload, end in self.cut(unit, camera.codec):
                    head = struct.pack(">BBHII", 0x80, 96 | (0x80 if end and place == len(units) - 1 else 0), sequence & 0xFFFF, number * 90000 // RATE & 0xFFFFFFFF, 0x1234)
                    self.connection.sendall(struct.pack(">BBH", 0x24, 0, len(head) + len(payload)) + head + payload)
                    sequence += 1
            number += 1

    @staticmethod
    def cut(unit, codec, most=1300):
        """Packets of a NAL unit, as (data, whether it is the last one)."""
        if len(unit) <= most:
            yield unit, True
            return
        long = codec != "libx264"
        head = bytes([unit[0] & 0x81 | 49 << 1, unit[1]]) if long else bytes([unit[0] & 0xE0 | 28])
        kind, body = (unit[0] >> 1 & 63, unit[2:]) if long else (unit[0] & 31, unit[1:])
        for at in range(0, len(body), most):
            last = at + most >= len(body)
            yield head + bytes([(0x80 if at == 0 else 0) | (0x40 if last else 0) | kind]) + body[at:at + most], last
