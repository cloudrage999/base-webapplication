"""Desktop gateway simulator for the test kit (stands in for guacd + a Windows machine). Not the real product: a model.

Speaks the Guacamole protocol on 127.0.0.1:4822: checks the handshake, then draws a Windows-style desktop at the size the
browser asks for (wallpaper, icons, a taskbar with a clock, a Notepad window). What it does with input:
  keys    -> typed into Notepad (Enter, Backspace; Ctrl+C sends Notepad's text to the browser clipboard)
  mouse   -> a click on the Start button opens / closes the Start menu
  size    -> the desktop is redrawn at the new size
  clipboard (browser -> desktop) -> pasted into Notepad
  file    -> saved into the simulated drive ($REMOTE_SIM_ROOT/rdp-drive/<user>/), each blob acknowledged, listed in Notepad
Every handshake and input line is printed (the end-to-end tests read the log).
"""
import asyncio
import base64
import io
import os
import time

from PIL import Image, ImageDraw, ImageFont

DRIVE = os.path.join(os.getenv("REMOTE_SIM_ROOT", "/tmp/appbase-remote-sim"), "rdp-drive")


def enc(*a):
    return (",".join(f"{len(str(x))}.{x}" for x in a) + ";").encode()


def font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


F12, F14, F16, MONO = font(12), font(14), font(16), font(13)


class Desktop:
    def __init__(self, w, h, user):
        self.w, self.h, self.user = max(320, w), max(240, h), user or "user"
        self.text = ["Welcome to the simulated Windows desktop.", "Type here; Ctrl+C copies this text to your clipboard.", ""]
        self.start = False

    def render(self) -> bytes:
        W, H = self.w, self.h
        im = Image.new("RGB", (W, H))
        d = ImageDraw.Draw(im)
        for y in range(0, H, 4):                                   # wallpaper gradient
            t = y / H
            d.rectangle([0, y, W, y + 4], fill=(int(10 + 20 * t), int(60 + 50 * t), int(140 + 60 * t)))
        for i, (name, col) in enumerate((("This PC", (70, 140, 230)), ("Documents", (240, 190, 60)), ("App Base", (150, 90, 230)), ("Recycle Bin", (180, 180, 190)))):
            x, y = 24, 24 + i * 92
            d.rounded_rectangle([x + 10, y, x + 58, y + 44], 8, fill=col)
            d.text((x + 34, y + 60), name, font=F12, fill="white", anchor="mm")
        nx, ny, nw, nh = int(W * 0.22), int(H * 0.12), int(W * 0.56), int(H * 0.58)   # Notepad
        d.rectangle([nx + 6, ny + 6, nx + nw + 6, ny + nh + 6], fill=(0, 0, 0))
        d.rectangle([nx, ny, nx + nw, ny + nh], fill="white", outline=(90, 90, 90))
        d.rectangle([nx, ny, nx + nw, ny + 30], fill=(245, 245, 248))
        d.text((nx + 12, ny + 15), "notes.txt - Notepad", font=F14, fill=(30, 30, 30), anchor="lm")
        for j, c in enumerate(((232, 17, 35), (200, 200, 200), (200, 200, 200))):
            d.rectangle([nx + nw - 46 * (j + 1), ny, nx + nw - 46 * j, ny + 30], fill=c if j == 0 else (245, 245, 248))
        d.text((nx + nw - 23, ny + 15), "x", font=F14, fill="white", anchor="mm")
        lines = self.text[-max(1, (nh - 50) // 18):]
        for k, line in enumerate(lines):
            d.text((nx + 12, ny + 42 + k * 18), line[:200], font=MONO, fill=(20, 20, 20))
        cx = nx + 12 + int(d.textlength(lines[-1][:200], font=MONO))
        d.rectangle([cx + 1, ny + 42 + (len(lines) - 1) * 18, cx + 2, ny + 56 + (len(lines) - 1) * 18], fill=(20, 20, 20))
        d.rectangle([0, H - 44, W, H], fill=(28, 30, 38))             # taskbar
        d.rounded_rectangle([8, H - 38, 44, H - 6], 6, fill=(0, 120, 215) if self.start else (50, 54, 66))
        for gx in (0, 1):
            for gy in (0, 1):
                d.rectangle([18 + gx * 9, H - 30 + gy * 9, 25 + gx * 9, H - 23 + gy * 9], fill="white")
        d.rounded_rectangle([56, H - 36, 200, H - 8], 6, fill=(60, 64, 78))
        d.text((128, H - 22), "notes.txt - Notepad", font=F12, fill="white", anchor="mm")
        d.text((W - 16, H - 22), time.strftime("%H:%M"), font=F14, fill="white", anchor="rm")
        if self.start:
            d.rounded_rectangle([8, H - 44 - 300, 300, H - 50], 10, fill=(40, 43, 54))
            d.text((24, H - 330), f"Signed in as {self.user}", font=F16, fill="white")
            for i, item in enumerate(("Notepad", "File Explorer", "Settings", "Command Prompt", "Sign out")):
                d.text((28, H - 290 + i * 40), item, font=F14, fill=(220, 225, 235))
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=False, compress_level=3)
        return buf.getvalue()

    def frame(self, sync_no) -> bytes:
        b64 = base64.b64encode(self.render()).decode()
        out = [enc("size", 0, self.w, self.h), enc("img", 1, 14, 0, "image/png", 0, 0)]
        for i in range(0, len(b64), 6000):
            out.append(enc("blob", 1, b64[i:i + 6000]))
        out += [enc("end", 1), enc("sync", int(time.time() * 1000))]
        return b"".join(out)


async def handle(r, w):
    buf = ""

    async def read_ins():
        nonlocal buf
        while True:
            parts, pos = [], 0
            while True:                                            # length-prefixed elements: never split on a ';' inside a value
                dot = buf.find(".", pos)
                if dot < 0:
                    break
                n = int(buf[pos:dot]); end = dot + 1 + n
                if end >= len(buf):
                    break
                parts.append(buf[dot + 1:end]); term = buf[end]; pos = end + 1
                if term == ";":
                    buf = buf[pos:]
                    return parts
            d = await r.read(65536)
            if not d:
                raise ConnectionError
            buf += d.decode("utf-8", "replace")

    sel = await read_ins()
    ARGS = ["hostname", "port", "username", "password", "width", "height", "security", "recording-path", "recording-name", "create-recording-path",
            "enable-drive", "drive-path", "disable-copy", "disable-paste", "disable-download", "enable-printing"]
    w.write(enc("args", "VERSION_1_5_0", *ARGS))
    await w.drain()
    width, height, connect = 1024, 640, None
    while True:
        ins = await read_ins()
        if ins[0] == "size" and len(ins) >= 3:
            width, height = int(ins[1]), int(ins[2])
        if ins[0] == "connect":
            connect = ins[1:]
            break
    vals = dict(zip(ARGS, connect[1:]))                            # connect's first element is the protocol version
    user = vals.get("username") or "user"
    rec = None                                                     # like guacd: everything sent to the client, as a recording
    if vals.get("recording-path") and vals.get("recording-name"):
        try:
            if vals.get("create-recording-path") == "true":
                os.makedirs(vals["recording-path"], exist_ok=True)
            rec = open(os.path.join(vals["recording-path"], os.path.basename(vals["recording-name"])), "wb")
        except OSError as e:
            print("RECORDING FAILED", e, flush=True)
    raw_write = w.write
    def out(data):
        raw_write(data)
        if rec:
            rec.write(data)
    w.write = out
    print("CONNECT", sel[1], connect, flush=True)
    desk = Desktop(width, height, user)
    w.write(enc("ready", "$sim-desktop"))
    sync = 1
    w.write(desk.frame(sync))
    await w.drain()
    uploads, ctrl = {}, False
    try:
        while True:
            ins = await read_ins()
            op = ins[0]
            if op in ("key", "mouse", "size", "clipboard", "file", "end"):
                print("INPUT", ins[:4], flush=True)
            redraw = False
            if op == "key" and len(ins) >= 3:
                ks, down = int(ins[1]), ins[2] == "1"
                if ks in (0xffe3, 0xffe4):
                    ctrl = down
                elif down:
                    if ctrl and ks in (ord("c"), ord("C")) and vals.get("disable-copy") != "true":
                        text = "\n".join(desk.text)
                        w.write(enc("clipboard", 9, "text/plain") + enc("blob", 9, base64.b64encode(text.encode()).decode()) + enc("end", 9))
                    elif ks == 0xff0d:
                        desk.text.append(""); redraw = True
                    elif ks == 0xff08:
                        desk.text[-1] = desk.text[-1][:-1]; redraw = True
                    elif 0x20 <= ks <= 0x7e and not ctrl:
                        desk.text[-1] += chr(ks); redraw = True
            elif op == "mouse" and len(ins) >= 4:
                x, y, mask = int(ins[1]), int(ins[2]), int(ins[3])
                if mask & 1 and 8 <= x <= 44 and desk.h - 38 <= y <= desk.h - 6:
                    desk.start = not desk.start; redraw = True
            elif op == "size" and len(ins) >= 3:
                desk.w, desk.h = max(320, int(ins[1])), max(240, int(ins[2])); redraw = True
            elif op == "clipboard" and vals.get("disable-paste") == "true":
                pass                                                   # like guacd with disable-paste: the paste is ignored
            elif op == "clipboard":
                uploads[ins[1]] = {"clip": True, "data": b""}
            elif op == "file" and len(ins) >= 4 and vals.get("enable-drive") != "true":
                w.write(enc("ack", ins[1], "File transfer is disabled", 0x0100))   # like guacd without a session drive
            elif op == "file" and len(ins) >= 4:
                d = os.path.join(DRIVE, os.path.basename(user.replace("\\", "/")) or "user")
                os.makedirs(d, exist_ok=True)
                name = os.path.basename(ins[3].replace("\\", "/")) or "file"
                uploads[ins[1]] = {"path": os.path.join(d, name), "data": b"", "name": name}
                w.write(enc("ack", ins[1], "OK", 0))
            elif op == "blob" and len(ins) >= 3:
                up = uploads.get(ins[1])
                if up is not None:
                    up["data"] += base64.b64decode(ins[2])
                w.write(enc("ack", ins[1], "OK", 0))
            elif op == "end" and len(ins) >= 2:
                up = uploads.pop(ins[1], None)
                if up and up.get("clip"):
                    desk.text += up["data"].decode("utf-8", "replace").splitlines() or [""]; redraw = True
                elif up:
                    with open(up["path"], "wb") as f:
                        f.write(up["data"])
                    print("SAVED", up["path"], len(up["data"]), flush=True)
                    desk.text.append(f"Saved to drive: {up['name']} ({len(up['data'])} bytes)"); desk.text.append(""); redraw = True
            elif op == "disconnect":
                break
            if redraw:
                sync += 1
                w.write(desk.frame(sync))
            await w.drain()
    except (ConnectionError, ValueError):
        pass
    finally:
        if rec:
            rec.close()
        w.close()


async def main():
    s = await asyncio.start_server(handle, "127.0.0.1", int(os.getenv("FAKEGUACD_PORT", "4822")))
    async with s:
        await s.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
