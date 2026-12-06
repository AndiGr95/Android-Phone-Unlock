#!/usr/bin/env python3
"""
Blind pattern-unlock helper for an Android phone with a dead display.

It talks to the phone over USB with the Android Open Accessory (AOA) HID
protocol, the same mechanism `scrcpy --otg` uses, so it needs neither ADB
authorisation nor a working screen.

Two virtual input devices are available:

  pen   (default) An absolute stylus/digitizer. The PC always knows exactly
        where the "finger" is on the phone, because absolute coordinates are
        sent. States: away (lifted, out of range), hover (TalkBack
        announces what is under it) and touch (tip down = drawing).

  mouse A relative mouse, like scrcpy --otg. The position is only estimated
        by dead reckoning after a "home" move into the top-left corner.
        Use it only if pen mode does not react at all.

A small web UI (http://127.0.0.1:8765) shows a picture of the phone with the
pattern grid and where the pen currently is.

Close scrcpy before starting this tool.
"""

import argparse
import atexit
import json
import math
import signal
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import usb.core
    import usb.util
except ImportError:
    sys.exit("pyusb is missing. Run:  .venv/bin/pip install pyusb")

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "calibration.json"

# AOA requests
AOA_GET_PROTOCOL = 51
AOA_REGISTER_HID = 54
AOA_UNREGISTER_HID = 55
AOA_SET_HID_REPORT_DESC = 56
AOA_SEND_HID_EVENT = 57
REQ_OUT = 0x40  # host-to-device | vendor | device
REQ_IN = 0xC0

HID_ID = 0x5A17  # arbitrary, different from the ids scrcpy uses

# Stylus / pen digitizer: 1 byte (bit0 tip switch, bit1 in range), X u16, Y u16
PEN_DESC = bytes([
    0x05, 0x0D,        # Usage Page (Digitizer)
    0x09, 0x02,        # Usage (Pen)
    0xA1, 0x01,        # Collection (Application)
    0x09, 0x20,        #   Usage (Stylus)
    0xA1, 0x00,        #   Collection (Physical)
    0x09, 0x42,        #     Usage (Tip Switch)
    0x09, 0x32,        #     Usage (In Range)
    0x15, 0x00,        #     Logical Minimum (0)
    0x25, 0x01,        #     Logical Maximum (1)
    0x75, 0x01,        #     Report Size (1)
    0x95, 0x02,        #     Report Count (2)
    0x81, 0x02,        #     Input (Data,Var,Abs)
    0x95, 0x06,        #     Report Count (6)
    0x81, 0x03,        #     Input (Const) padding
    0x05, 0x01,        #     Usage Page (Generic Desktop)
    0x09, 0x30,        #     Usage (X)
    0x09, 0x31,        #     Usage (Y)
    0x15, 0x00,        #     Logical Minimum (0)
    0x26, 0xFF, 0x7F,  #     Logical Maximum (32767)
    0x75, 0x10,        #     Report Size (16)
    0x95, 0x02,        #     Report Count (2)
    0x81, 0x02,        #     Input (Data,Var,Abs)
    0xC0,              #   End Collection
    0xC0,              # End Collection
])

# Relative mouse (same layout scrcpy uses): buttons, dx, dy, wheel
MOUSE_DESC = bytes([
    0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x09, 0x01, 0xA1, 0x00,
    0x05, 0x09, 0x19, 0x01, 0x29, 0x05, 0x15, 0x00, 0x25, 0x01,
    0x95, 0x05, 0x75, 0x01, 0x81, 0x02,
    0x95, 0x01, 0x75, 0x03, 0x81, 0x01,
    0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x38,
    0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x03, 0x81, 0x06,
    0xC0, 0xC0,
])

KNOWN_VENDORS = (0x18D1, 0x2717)  # Google (adb/mtp mode), Xiaomi


class Aborted(Exception):
    pass


class AoaHid:
    def __init__(self, dev, desc, vid=None, pid=None):
        self.desc = desc
        self.vid, self.pid = vid, pid
        self._register(dev)

    def _register(self, dev):
        self.dev = dev
        self.registered = False
        desc = self.desc
        try:
            self.protocol = int.from_bytes(
                dev.ctrl_transfer(REQ_IN, AOA_GET_PROTOCOL, 0, 0, 2), "little")
        except usb.core.USBError:
            self.protocol = -1
        # In case a previous run crashed without unregistering
        try:
            dev.ctrl_transfer(REQ_OUT, AOA_UNREGISTER_HID, HID_ID, 0, None)
        except usb.core.USBError:
            pass
        dev.ctrl_transfer(REQ_OUT, AOA_REGISTER_HID, HID_ID, len(desc), None)
        dev.ctrl_transfer(REQ_OUT, AOA_SET_HID_REPORT_DESC, HID_ID, 0, desc)
        self.registered = True
        time.sleep(0.6)  # give Android time to create the input device

    def send(self, report: bytes):
        try:
            self.dev.ctrl_transfer(REQ_OUT, AOA_SEND_HID_EVENT, HID_ID, 0, report)
        except usb.core.USBError:
            # Phone was unplugged/replugged or switched USB mode: find it again,
            # register the virtual device again and retry once.
            self.reconnect()
            self.dev.ctrl_transfer(REQ_OUT, AOA_SEND_HID_EVENT, HID_ID, 0, report)

    def reconnect(self):
        try:
            usb.util.dispose_resources(self.dev)
        except Exception:  # noqa: BLE001
            pass
        dev = find_device(self.vid, self.pid)
        if dev is None:
            raise RuntimeError("phone not found on USB (unplugged?)")
        self._register(dev)
        print(f"Reconnected to {dev.idVendor:04x}:{dev.idProduct:04x}")

    def close(self):
        if self.registered:
            try:
                self.dev.ctrl_transfer(REQ_OUT, AOA_UNREGISTER_HID, HID_ID, 0, None)
            except usb.core.USBError:
                pass
            self.registered = False


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


class Controller:
    TICK = 0.012  # seconds between interpolated reports

    def __init__(self, hid, mode, width, height):
        self.hid = hid
        self.mode = mode
        self.w = width
        self.h = height
        self.x = width / 2
        self.y = height / 2
        self.state = "away"
        self.lock = threading.RLock()
        self.busy = None        # name of running background job
        self.abort_flag = False
        self.last_error = ""
        self.last_job = ""
        self.mouse_gain = 1.0   # phone pixels per mouse unit (mouse mode)
        self.mouse_homed = False

    # ---------- low level ----------
    def _pen(self, state, x, y):
        x = clamp(x, 0, self.w - 1)
        y = clamp(y, 0, self.h - 1)
        tip = 1 if state == "touch" else 0
        rng = 0 if state == "away" else 1
        X = round(x / (self.w - 1) * 32767)
        Y = round(y / (self.h - 1) * 32767)
        self.hid.send(bytes([tip | (rng << 1), X & 0xFF, X >> 8, Y & 0xFF, Y >> 8]))
        self.x, self.y, self.state = x, y, state

    def _mouse_report(self, button, dx=0, dy=0):
        self.hid.send(bytes([1 if button else 0, dx & 0xFF, dy & 0xFF, 0]))

    def _mouse_set_state(self, state):
        self._mouse_report(state == "touch")
        self.state = "hover" if state == "away" else state

    def _check_abort(self):
        if self.abort_flag:
            raise Aborted()

    # ---------- primitives (call with lock held) ----------
    def put(self, x, y, state):
        """Instant move (no interpolation). Used for live mode / nudges."""
        if self.mode == "pen":
            self._pen(state, x, y)
        else:
            if (state == "touch") != (self.state == "touch"):
                self._mouse_set_state(state)
            self.glide(x, y, state, speed=3000, check_abort=False)

    def set_state(self, state):
        if self.mode == "pen":
            self._pen(state, self.x, self.y)
        else:
            self._mouse_set_state(state)

    def jump(self, x, y, state="hover"):
        """Teleport: lift the pen, move it out of range, put it down/hover at x,y.
        Nothing on the screen is crossed on the way (pen mode only)."""
        if self.mode == "pen":
            self._pen("away", self.x, self.y)
            time.sleep(0.03)
            self._pen("away", x, y)
            time.sleep(0.03)
            if state != "away":
                self._pen(state, x, y)
        else:
            self._mouse_set_state("hover")
            self.glide(x, y, "hover", speed=1500)
            if state == "touch":
                self._mouse_set_state("touch")

    def glide(self, x, y, state, speed=500.0, check_abort=True):
        """Move in a straight line at `speed` phone-pixels per second."""
        x = clamp(x, 0, self.w - 1)
        y = clamp(y, 0, self.h - 1)
        if self.mode == "pen":
            x0, y0 = self.x, self.y
            dist = math.hypot(x - x0, y - y0)
            steps = max(1, math.ceil(dist / max(1.0, speed * self.TICK)))
            for i in range(1, steps + 1):
                if check_abort:
                    self._check_abort()
                t = i / steps
                self._pen(state, x0 + (x - x0) * t, y0 + (y - y0) * t)
                time.sleep(self.TICK)
        else:
            button = state == "touch"
            max_units = max(1, min(127, round(speed * self.TICK / self.mouse_gain)))
            while True:
                if check_abort:
                    self._check_abort()
                ux = round((x - self.x) / self.mouse_gain)
                uy = round((y - self.y) / self.mouse_gain)
                if ux == 0 and uy == 0:
                    break
                n = max(abs(ux), abs(uy))
                k = min(1.0, max_units / n)
                dx, dy = round(ux * k), round(uy * k)
                if dx == 0 and dy == 0:
                    dx, dy = int(math.copysign(1, ux)) if ux else 0, int(math.copysign(1, uy)) if uy else 0
                self._mouse_report(button, dx, dy)
                self.x = clamp(self.x + dx * self.mouse_gain, 0, self.w - 1)
                self.y = clamp(self.y + dy * self.mouse_gain, 0, self.h - 1)
                time.sleep(self.TICK)
            self.state = "touch" if button else "hover"

    # ---------- jobs ----------
    def job_draw(self, points, method, speed, hold, dot_pause):
        p0 = points[0]
        if self.mode == "pen":
            if method == "hover":
                # With TalkBack on, the pattern view turns hover into touch.
                self.jump(p0[0], p0[1], "hover")
                time.sleep(hold)
                for p in points[1:]:
                    self.glide(p[0], p[1], "hover", speed)
                    time.sleep(dot_pause)
                self._pen("away", self.x, self.y)
            else:
                self._pen("away", self.x, self.y)
                time.sleep(0.05)
                self._pen("away", p0[0], p0[1])
                time.sleep(0.05)
                self._pen("touch", p0[0], p0[1])   # straight from away to touch, no hover
                time.sleep(hold)
                for p in points[1:]:
                    self.glide(p[0], p[1], "touch", speed)
                    time.sleep(dot_pause)
                time.sleep(0.15)
                self._pen("away", self.x, self.y)  # tip up AND out of range together
        else:
            self._mouse_set_state("hover")
            self.glide(p0[0], p0[1], "hover", speed=1500)
            time.sleep(0.3)
            self._mouse_set_state("touch")
            time.sleep(hold)
            for p in points[1:]:
                self.glide(p[0], p[1], "touch", speed)
                time.sleep(dot_pause)
            time.sleep(0.15)
            self._mouse_set_state("hover")

    def job_tap(self, x, y, count):
        for i in range(count):
            self._check_abort()
            if self.mode == "pen":
                self._pen("away", x, y)
                time.sleep(0.02)
                self._pen("touch", x, y)
                time.sleep(0.06)
                self._pen("away", x, y)
            else:
                if i == 0:
                    self.glide(x, y, "hover", speed=1500)
                self._mouse_set_state("touch")
                time.sleep(0.06)
                self._mouse_set_state("hover")
            time.sleep(0.09)

    def job_swipe(self, x1, y1, x2, y2, duration):
        dist = math.hypot(x2 - x1, y2 - y1)
        speed = dist / max(0.05, duration)
        if self.mode == "pen":
            self._pen("away", x1, y1)
            time.sleep(0.03)
            self._pen("touch", x1, y1)
        else:
            self.glide(x1, y1, "hover", speed=1500)
            self._mouse_set_state("touch")
        time.sleep(0.03)
        self.glide(x2, y2, "touch", speed)
        if self.mode == "pen":
            self._pen("away", x2, y2)
        else:
            self._mouse_set_state("hover")

    def job_home(self):
        """Mouse mode: slam the pointer into the top-left corner."""
        self._mouse_set_state("hover")
        for _ in range(60):
            self._check_abort()
            self._mouse_report(False, -127, -127)
            time.sleep(0.004)
        time.sleep(0.2)
        self.x, self.y = 0.0, 0.0
        self.mouse_homed = True

    def run_job(self, name, fn, *args):
        with self.lock:
            if self.busy:
                return False
            self.busy = name
            self.abort_flag = False

        def runner():
            with self.lock:
                try:
                    fn(*args)
                    self.last_job = f"{name}: done"
                except Aborted:
                    self.last_job = f"{name}: aborted"
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"{name}: {e}"
                    self.last_job = f"{name}: error"
                finally:
                    try:
                        if self.mode == "pen" and self.state != "away":
                            self._pen("away", self.x, self.y)
                        elif self.mode == "mouse" and self.state == "touch":
                            self._mouse_set_state("hover")
                    except Exception:  # noqa: BLE001
                        pass
                    self.busy = None
                    self.abort_flag = False

        threading.Thread(target=runner, daemon=True).start()
        return True

    def status(self):
        return {
            "mode": self.mode, "w": self.w, "h": self.h,
            "x": round(self.x, 1), "y": round(self.y, 1), "state": self.state,
            "busy": self.busy, "last_job": self.last_job, "error": self.last_error,
            "mouse_gain": self.mouse_gain, "mouse_homed": self.mouse_homed,
        }

    def shutdown(self):
        try:
            self.abort_flag = True
            with self.lock:
                if self.mode == "pen":
                    self._pen("away", self.x, self.y)
                else:
                    self._mouse_report(False)
        except Exception:  # noqa: BLE001
            pass
        self.hid.close()


def make_handler(ctrl: Controller, info: dict):
    index_html = (HERE / "index.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(index_html)))
                self.end_headers()
                self.wfile.write(index_html)
            elif self.path == "/api/status":
                s = ctrl.status()
                s.update(info)
                self._json(s)
            elif self.path == "/api/config":
                cfg = json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}
                self._json(cfg)
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return self._json({"ok": False, "error": "bad json"}, 400)
            if self.path == "/api/config":
                CONFIG_FILE.write_text(json.dumps(body, indent=2))
                return self._json({"ok": True})
            if self.path != "/api/cmd":
                return self._json({"error": "not found"}, 404)
            try:
                self._json(self.handle_cmd(body))
            except Exception as e:  # noqa: BLE001
                ctrl.last_error = str(e)
                self._json({"ok": False, "error": str(e)}, 500)

        def handle_cmd(self, b):
            cmd = b.get("cmd")
            if cmd == "abort":
                ctrl.abort_flag = True
                return {"ok": True}
            if cmd == "set_gain":
                ctrl.mouse_gain = max(0.05, float(b["gain"]))
                return {"ok": True}
            if cmd == "set_resolution":
                w, h = int(b["w"]), int(b["h"])
                if not (200 <= w <= 10000 and 200 <= h <= 10000):
                    return {"ok": False, "error": "resolution out of range (200-10000)"}
                if ctrl.busy:
                    return {"ok": False, "error": f"busy: {ctrl.busy}"}
                with ctrl.lock:
                    ctrl.x = clamp(ctrl.x * w / ctrl.w, 0, w - 1)
                    ctrl.y = clamp(ctrl.y * h / ctrl.h, 0, h - 1)
                    ctrl.w, ctrl.h = w, h
                return {"ok": True}
            if cmd == "set_pos":  # mouse mode: tell the tool where the pointer really is
                ctrl.x, ctrl.y = float(b["x"]), float(b["y"])
                return {"ok": True}

            long_jobs = {
                "draw": lambda: ctrl.run_job(
                    "draw", ctrl.job_draw, [tuple(p) for p in b["points"]],
                    b.get("method", "touch"), float(b.get("speed", 500)),
                    float(b.get("hold", 0.6)), float(b.get("dot_pause", 0.12))),
                "tap": lambda: ctrl.run_job("tap", ctrl.job_tap, float(b["x"]), float(b["y"]), 1),
                "doubletap": lambda: ctrl.run_job("double tap", ctrl.job_tap, float(b["x"]), float(b["y"]), 2),
                "swipe": lambda: ctrl.run_job(
                    "swipe", ctrl.job_swipe, float(b["x1"]), float(b["y1"]),
                    float(b["x2"]), float(b["y2"]), float(b.get("duration", 0.25))),
                "home": lambda: ctrl.run_job("home", ctrl.job_home),
            }
            if cmd in long_jobs:
                ok = long_jobs[cmd]()
                return {"ok": ok, "error": None if ok else f"busy: {ctrl.busy}"}

            # Instant commands, refused while a job runs.
            if ctrl.busy:
                return {"ok": False, "error": f"busy: {ctrl.busy}"}
            with ctrl.lock:
                if cmd == "put":
                    ctrl.put(float(b["x"]), float(b["y"]), b.get("state", "hover"))
                elif cmd == "jump":
                    ctrl.jump(float(b["x"]), float(b["y"]), b.get("state", "hover"))
                elif cmd == "state":
                    ctrl.set_state(b["state"])
                else:
                    return {"ok": False, "error": f"unknown cmd {cmd}"}
            return {"ok": True}

    return Handler


def find_device(vid, pid):
    if vid is not None:
        dev = usb.core.find(idVendor=vid, idProduct=pid) if pid is not None else usb.core.find(idVendor=vid)
        return dev
    for v in KNOWN_VENDORS:
        dev = usb.core.find(idVendor=v)
        if dev is not None:
            return dev
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["pen", "mouse"], default="pen")
    ap.add_argument("--width", type=int, default=1080, help="phone screen width in pixels (portrait)")
    ap.add_argument("--height", type=int, default=2400, help="phone screen height in pixels (portrait)")
    ap.add_argument("--vid", type=lambda s: int(s, 16), help="USB vendor id (hex), default: auto")
    ap.add_argument("--pid", type=lambda s: int(s, 16), help="USB product id (hex)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    dev = find_device(args.vid, args.pid)
    if dev is None:
        sys.exit("Phone not found on USB. Plug it in (and close scrcpy), or pass --vid/--pid.")
    name = f"{dev.idVendor:04x}:{dev.idProduct:04x}"
    print(f"Found phone {name}")

    try:
        hid = AoaHid(dev, PEN_DESC if args.mode == "pen" else MOUSE_DESC, args.vid, args.pid)
    except usb.core.USBError as e:
        sys.exit(f"Could not register the HID device over AOA: {e}\n"
                 "Is scrcpy still running? Do you have USB permissions (scrcpy --otg worked as this user)?")
    print(f"AOA protocol version {hid.protocol}, registered virtual {args.mode}")

    ctrl = Controller(hid, args.mode, args.width, args.height)
    atexit.register(ctrl.shutdown)
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))

    info = {"device": name, "aoa_protocol": hid.protocol}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(ctrl, info))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Open {url}   (Ctrl+C to quit)")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
