#!/usr/bin/env python3
"""PyOut - run Python from Termux, see the output in the PyOut app (like Pydroid, but yours).

  python pyout.py serve [--dir ~/projects] [--port 8765]    start the runner (leave it running)
  python pyout.py run myscript.py                            run one script from the shell

What it captures:  print()/input()  -> Console tab
                   pygame window    -> Output tab (touch = mouse, buttons = keys)
                   matplotlib show  -> Output tab
                   cv2.imshow       -> Output tab
Needs only the standard library. Your libs (pygame, tensorflow, cv2, matplotlib) come from the
Python you start it with, so start it inside your venv:  source ~/tfenv/bin/activate
"""
import argparse, glob, io, json, os, re, shutil, signal, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOME = os.path.expanduser("~/.pyout")
FRAME = os.path.join(HOME, "frame.jpg")
EVENTS = os.path.join(HOME, "events.jsonl")
CAMFILE = os.path.join(HOME, "cam.jpg")
WANT = os.path.join(HOME, "cam.want")
SNDDIR = os.path.join(HOME, "snd")   # PYSOUND
MICDIR = os.path.join(HOME, "mic")   # PYMIC
MICWANT = os.path.join(HOME, "mic.want")
MIC_LAST = [0]

def snd_tail():
    try:
        return open(os.path.join(SNDDIR, "log")).read().split()[-10:]
    except Exception:
        return []


# =========================================================== child side: runs the user's script
def child_main(script):
    os.environ["SDL_VIDEODRIVER"] = "dummy"
    os.environ["SDL_AUDIODRIVER"] = "dummy"
    os.environ["MPLBACKEND"] = "Agg"
    os.makedirs(HOME, exist_ok=True)
    sys.argv = [script]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    state = {"last": 0.0, "mouse": (0, 0), "btn": (0, 0, 0), "keys": set(), "lastkey": -1}

    def publish(bgr_or_jpg):
        tmp = FRAME + ".tmp"
        with open(tmp, "wb") as f:
            f.write(bgr_or_jpg)
        os.replace(tmp, FRAME)

    def publish_array(arr, rgb=True):
        try:
            import cv2
        except ImportError:                      # NOCV: no OpenCV installed -> encode the picture with Pillow
            import io as _io
            import numpy as _np
            from PIL import Image
            a = _np.ascontiguousarray(arr if rgb else arr[..., ::-1])
            if a.ndim == 2:
                a = _np.stack([a, a, a], -1)
            b = _io.BytesIO()
            Image.fromarray(a[..., :3].astype("uint8")).save(b, "JPEG", quality=80)
            publish(b.getvalue())
            return
        a = arr if not rgb else arr[..., ::-1]
        ok, buf = cv2.imencode(".jpg", a, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            publish(buf.tobytes())

    # ---------------- pygame hooks
    def hook_pygame():
        import pygame
        real_flip, real_update = pygame.display.flip, pygame.display.update

        def grab():
            now = time.time()
            if now - state["last"] < 1 / 30:
                return
            state["last"] = now
            surf = pygame.display.get_surface()
            if surf is None:
                return
            import numpy as np
            w, h = surf.get_size()
            raw = pygame.image.tostring(surf, "RGB")
            publish_array(np.frombuffer(raw, np.uint8).reshape(h, w, 3))

        def flip():
            real_flip(); grab()

        def update(*a, **k):
            real_update(*a, **k); grab()

        pygame.display.flip, pygame.display.update = flip, update
        pygame.mouse.get_pos = lambda: state["mouse"]
        pygame.mouse.get_pressed = lambda *a, **k: state["btn"]
        pygame.key.get_pressed = lambda: _Keys(pygame, state["keys"])

    class _Keys:
        def __init__(self, pg, keys): self.pg, self.keys = pg, keys
        def __getitem__(self, k): return k in self.keys

    # ---------------- matplotlib hook
    def hook_mpl():
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import io

        def show(*a, **k):
            for n in plt.get_fignums():
                fig = plt.figure(n)
                fig.canvas.draw()
                import numpy as np
                buf = np.asarray(fig.canvas.buffer_rgba())[..., :3]
                publish_array(np.ascontiguousarray(buf))
                time.sleep(0.6)

        def pause(t=0.001):
            show(); time.sleep(max(t, 0.001))

        def _hold(*a, **k):  # fix30

            end = time.time() + 10

            while True:

                show(*a, **k)

                if time.time() >= end:

                    break

                time.sleep(0.3)

        plt.show, plt.pause = _hold, pause
    # ---------------- OpenCV hook
    def hook_cv2():
        import cv2
        for _k in ('QT_QPA_PLATFORM_PLUGIN_PATH', 'QT_QPA_FONTDIR'): os.environ.pop(_k, None)   # PYQT2
        cv2.imshow = lambda name, img: publish_array(img if img.ndim == 3 else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR), rgb=False)
        cv2.namedWindow = lambda *a, **k: None
        cv2.destroyAllWindows = lambda *a, **k: None
        cv2.destroyWindow = lambda *a, **k: None
        cam = ""
        try:
            cam = open(os.path.join(HOME, "camera.txt")).read().strip()
        except Exception:
            pass

        class PyOutCam:                           # the phone camera, sent by the PyOut app
            def __init__(self):
                open(WANT, "w").close()
                self.on, self.last, self.img = True, 0, None

            def isOpened(self): return self.on

            def _wait(self, timeout):
                end = time.time() + timeout
                while time.time() < end:
                    try:
                        m = os.stat(CAMFILE).st_mtime_ns
                        if m != self.last:
                            self.last = m
                            return True
                    except FileNotFoundError:
                        pass
                    time.sleep(0.01)
                return False

            def read(self):
                if not self.on: return False, None
                if not self._wait(10.0 if self.img is None else 3.0):
                    if self.img is None:
                        print("[pyout] no camera pictures yet - keep the PyOut app open and allow the camera", flush=True)
                    return False, None
                img = cv2.imread(CAMFILE)
                if img is None: return False, None
                self.img = img
                return True, img

            def grab(self): return self.read()[0]
            def retrieve(self): return (self.img is not None), self.img
            def set(self, *a): return True

            def get(self, p):
                h, w = self.img.shape[:2] if self.img is not None else (480, 640)
                return {3: float(w), 4: float(h), 5: 30.0}.get(int(p), 0.0)

            def release(self):
                self.on = False
                try: os.remove(WANT)
                except Exception: pass

        real_vc = cv2.VideoCapture

        def VideoCapture(src=0, *a, **k):
            if isinstance(src, int):
                if cam and cam != "phone":        # camera.txt holds an IP Webcam address
                    return real_vc(cam, *a, **k)
                return PyOutCam()
            return real_vc(src, *a, **k)
        cv2.VideoCapture = VideoCapture

        def waitKey(ms=0):
            time.sleep(max(ms, 1) / 1000.0)
            k, state["lastkey"] = state["lastkey"], -1
            return k
        cv2.waitKey = waitKey

    def hook_turtle():
        import turtle
        turtle._CFG["width"] = 1.0              # window = whole screen (no skinny window, no scrollbars)
        turtle._CFG["height"] = 1.0

    def hook_tk():
        import tkinter
        real_init = tkinter.Tk.__init__

        def init(self, *a, **k):
            real_init(self, *a, **k)
            try:
                self.geometry("%dx%d+0+0" % (self.winfo_screenwidth(), self.winfo_screenheight()))
            except Exception:
                pass
        tkinter.Tk.__init__ = init

    # ---------------- events from the app
    def pump():
        pos = 0
        while True:
            time.sleep(0.01)
            try:
                with open(EVENTS, "rb") as f:
                    f.seek(pos); data = f.read(); pos += len(data)
            except FileNotFoundError:
                continue
            for line in data.splitlines():
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                handle(e)

    def handle(e):
        t = e.get("t")
        if "pygame" in sys.modules:
            pg = sys.modules["pygame"]
            if t in ("down", "up", "move"):
                x, y = int(e["x"]), int(e["y"])
                state["mouse"] = (x, y)
                if t == "down": state["btn"] = (1, 0, 0)
                if t == "up": state["btn"] = (0, 0, 0)
                typ = {"down": pg.MOUSEBUTTONDOWN, "up": pg.MOUSEBUTTONUP, "move": pg.MOUSEMOTION}[t]
                d = {"pos": (x, y)}
                if t == "move": d.update(rel=(0, 0), buttons=state["btn"])
                else: d["button"] = 1
                pg.event.post(pg.event.Event(typ, d))
            elif t in ("kdown", "kup"):
                code = getattr(pg, "K_" + (e["key"] if len(e["key"]) == 1 else e["key"].upper()), None)  # KEYFIX
                if code is None: return
                (state["keys"].add if t == "kdown" else state["keys"].discard)(code)
                pg.event.post(pg.event.Event(pg.KEYDOWN if t == "kdown" else pg.KEYUP, key=code, mod=0, unicode=e["key"] if len(e["key"]) == 1 else ""))
        if t == "kdown":
            ch = e["key"]
            state["lastkey"] = ord(ch) if len(ch) == 1 else {"left": 81, "up": 82, "right": 83, "down": 84, "space": 32, "return": 13, "escape": 27}.get(ch, -1)

    threading.Thread(target=pump, daemon=True).start()

    # PYQT3 ---- Qt: top-level windows fill the PyOut screen (there is no window manager to do it)
    def _hook_qt(modname):
        def hook():
            m = sys.modules[modname]
            W = m.QWidget; real_show = W.show
            def show(self, *a, **k):
                try:
                    if self.isWindow() and self.parent() is None and not isinstance(self, m.QDialog):
                        sz = m.QApplication.primaryScreen().size()
                        self.setGeometry(0, 0, sz.width(), sz.height())
                except Exception:
                    pass
                return real_show(self, *a, **k)
            W.show = show
        return hook

    # import hooks lazily: patch each library right after the script imports it
    import builtins
    real_import = builtins.__import__
    hooked = set()
    table = {"pygame": hook_pygame, "matplotlib.pyplot": hook_mpl, "cv2": hook_cv2, "turtle": hook_turtle, "tkinter": hook_tk}
    table.update({_n: _hook_qt(_n) for _n in ("PySide6.QtWidgets", "PySide2.QtWidgets", "PyQt5.QtWidgets", "PyQt6.QtWidgets")})

    depth = [0]

    def imp(name, *a, **k):
        depth[0] += 1
        try:
            mod = real_import(name, *a, **k)
        finally:
            depth[0] -= 1
        if depth[0] == 0:                       # only after a whole top-level import finished
            for key, fn in table.items():
                if key not in hooked and key in sys.modules:
                    hooked.add(key)
                    try:
                        fn()
                    except Exception as ex:
                        print(f"[pyout] could not hook {key}: {ex}", file=sys.stderr)
        return mod
    builtins.__import__ = imp

    # ---------------- sound: sounddevice / winsound / playsound -> the PyOut app
    import types as _types
    snd = {"last": 0, "end": 0.0}

    def snd_put(data, ext):
        os.makedirs(SNDDIR, exist_ok=True)
        n = max(int(time.time() * 1000), snd["last"] + 1); snd["last"] = n
        name = "%d.%s" % (n, ext)
        if ext != "stop":
            with open(os.path.join(SNDDIR, name), "wb") as f: f.write(data)
        lg = os.path.join(SNDDIR, "log")
        with open(lg, "a") as f: f.write(name + "\n")
        try:
            lines = open(lg).read().split()
            if len(lines) > 200:
                open(lg, "w").write("\n".join(lines[-50:]) + "\n")
                keep = set(lines[-50:])
                for fn in os.listdir(SNDDIR):
                    if fn != "log" and fn not in keep:
                        try: os.remove(os.path.join(SNDDIR, fn))
                        except Exception: pass
        except Exception:
            pass
        return name

    def snd_wav(data, sr):
        import io, wave, numpy as np
        a = np.asarray(data)
        if a.dtype.kind == "f": a = np.clip(a, -1, 1) * 32767
        a = a.astype("<i2")
        ch = 1 if a.ndim == 1 else a.shape[1]
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(ch); w.setsampwidth(2); w.setframerate(int(sr)); w.writeframes(a.tobytes())
        return b.getvalue(), len(a) / float(sr)

    def snd_play(data, sr=44100, blocking=False):
        raw, dur = snd_wav(data, sr)
        snd_put(raw, "wav")
        snd["end"] = time.time() + dur
        if blocking: time.sleep(dur)

    def snd_wait():
        time.sleep(max(0.0, snd["end"] - time.time()))

    def snd_stop():
        snd_put(b"", "stop"); snd["end"] = 0.0

    sdm = _types.ModuleType("sounddevice")
    sdm.play = lambda data, samplerate=44100, mapping=None, blocking=False, loop=False, **k: snd_play(data, samplerate, blocking)
    sdm.wait = lambda *a, **k: snd_wait()
    sdm.stop = lambda *a, **k: snd_stop()
    sdm.query_devices = lambda *a, **k: {"name": "PyOut speaker", "max_output_channels": 2, "max_input_channels": 1, "default_samplerate": 44100.0}
    sdm.default = _types.SimpleNamespace(samplerate=44100, channels=2, device=(0, 0))
    sdm.get_stream = lambda: None

    # PYMIC  ---- microphone: the PyOut page sends 16-bit chunks, we hand them to the script
    class _MicSrc:
        def __init__(self, sr): self.sr, self.seq, self.warned = int(sr), 0, False
        def start(self):
            open(MICWANT, "w").close()
            try:
                self.seq = max([0] + [int(f.split("_")[0]) for f in os.listdir(MICDIR) if f.endswith(".pcm")])
            except Exception:
                self.seq = 0
        def stop(self):
            try: os.remove(MICWANT)
            except Exception: pass
        def get(self, timeout=5.0):
            import numpy as np
            end = time.time() + timeout
            while time.time() < end:
                try: names = sorted(f for f in os.listdir(MICDIR) if f.endswith(".pcm"))
                except Exception: names = []
                for nm in names:
                    seq = int(nm.split("_")[0])
                    if seq <= self.seq: continue
                    try: raw = open(os.path.join(MICDIR, nm), "rb").read()
                    except Exception: continue
                    self.seq = seq
                    sr_in = int(nm.split("_")[1].split(".")[0])
                    a = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
                    if sr_in != self.sr and len(a) > 1:
                        m = max(1, int(round(len(a) * self.sr / float(sr_in))))
                        a = np.interp(np.linspace(0, len(a) - 1, m), np.arange(len(a)), a).astype("float32")
                    return a
                time.sleep(0.01)
            if not self.warned:
                self.warned = True
                print("[pyout] no microphone sound yet - keep the PyOut app open and allow the microphone", flush=True)
            return None

    def _shape(a, ch, dtype):
        import numpy as np
        a = np.asarray(a, dtype="float32").reshape(-1, 1)
        if ch and ch > 1: a = np.repeat(a, ch, axis=1)
        dt = np.dtype(dtype or "float32")
        if dt.kind in "iu": a = np.clip(a, -1, 1) * (32767 if dt.itemsize == 2 else 2147483647)
        return a.astype(dt)

    mic = {"rec": None}

    def _rec(frames=None, samplerate=None, channels=None, dtype=None, out=None, mapping=None, blocking=False, **k):
        import numpy as np
        sr = int(samplerate or sdm.default.samplerate or 44100); ch = channels or 1; n = int(frames)
        res = np.zeros((n, ch), dtype=dtype or "float32") if out is None else out
        src = _MicSrc(sr); src.start()
        def fill():
            got = 0
            while got < n:
                a = src.get(10.0)
                if a is None: break
                a = _shape(a[:n - got], ch, res.dtype)
                res[got:got + len(a)] = a; got += len(a)
            src.stop()
        t = threading.Thread(target=fill, daemon=True); t.start(); mic["rec"] = t
        if blocking: t.join()
        return res

    class _Flags:
        def __bool__(self): return False
        def __str__(self): return ""
        input_underflow = input_overflow = output_underflow = output_overflow = priming_output = False

    class _In:
        def __init__(self, samplerate=None, blocksize=None, device=None, channels=None, dtype=None, latency=None,
                     extra_settings=None, callback=None, finished_callback=None, **k):
            self.samplerate = int(samplerate or 44100); self.channels = channels or 1
            self.blocksize = int(blocksize or 1024); self.dtype = dtype or "float32"
            self.cb, self.src, self.active, self.closed = callback, _MicSrc(self.samplerate), False, False
            self.stopped, self.buf, self.th = True, None, None
        def _take(self, n, timeout=2.0):
            import numpy as np
            if self.buf is None: self.buf = np.zeros(0, "float32")
            while len(self.buf) < n:
                a = self.src.get(timeout)
                if a is None: return None
                self.buf = np.concatenate([self.buf, a])
            b, self.buf = self.buf[:n], self.buf[n:]
            return b
        def _pump(self):
            fl = _Flags(); ti = _types.SimpleNamespace(inputBufferAdcTime=0.0, currentTime=0.0, outputBufferDacTime=0.0)
            while self.active:
                b = self._take(self.blocksize, 1.0)
                if b is None: continue
                ti.currentTime = time.time()
                try: self.cb(_shape(b, self.channels, self.dtype), len(b), ti, fl)
                except Exception as ex:
                    import traceback; traceback.print_exc(); self.active = False
        def start(self):
            self.src.start(); self.active, self.stopped = True, False
            if self.cb: self.th = threading.Thread(target=self._pump, daemon=True); self.th.start()
        def stop(self): self.active, self.stopped = False, True; self.src.stop()
        abort = stop
        def close(self): self.stop(); self.closed = True
        def read(self, frames):
            b = self._take(int(frames), 10.0)
            if b is None: b = __import__("numpy").zeros(int(frames), "float32")
            return _shape(b, self.channels, self.dtype), False
        def __enter__(self): self.start(); return self
        def __exit__(self, *a): self.close()

    def _wait_all(*a, **k):
        t = mic.get("rec")
        if t is not None: t.join()
        snd_wait()
    sdm.rec, sdm.InputStream, sdm.Stream, sdm.wait = _rec, _In, _In, _wait_all
    sdm.check_input_settings = lambda *a, **k: None

    class _Out:
        def __init__(self, samplerate=44100, channels=1, **k): self.sr, self.ch = samplerate, channels; self.on = False
        def start(self): self.on = True
        def stop(self): self.on = False
        def close(self): self.on = False
        def write(self, data): snd_play(data, self.sr, True)
        def __enter__(self): self.start(); return self
        def __exit__(self, *a): self.close()
    sdm.OutputStream = _Out
    sys.modules["sounddevice"] = sdm

    def snd_file(path, block=True):
        raw = open(path, "rb").read()
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        ext = ext if ext in ("wav", "mp3", "ogg", "m4a", "flac") else "wav"
        snd_put(raw, ext)
        dur = 0.0
        try:
            import wave
            with wave.open(path) as w: dur = w.getnframes() / float(w.getframerate())
        except Exception:
            dur = len(raw) / 16000.0
        snd["end"] = time.time() + dur
        if block: time.sleep(dur)

    psm = _types.ModuleType("playsound")
    psm.playsound = lambda path, block=True: snd_file(path, block)
    sys.modules["playsound"] = psm

    if sys.platform != "win32":
        wsm = _types.ModuleType("winsound")
        def _beep(freq, dur):
            import numpy as np
            sr = 22050
            t = np.arange(int(sr * dur / 1000.0)) / sr
            snd_play(0.4 * np.sin(2 * np.pi * freq * t), sr, True)
        wsm.Beep = _beep
        wsm.MessageBeep = lambda *a: _beep(800, 150)
        wsm.SND_FILENAME, wsm.SND_ASYNC, wsm.SND_LOOP, wsm.SND_PURGE, wsm.SND_NODEFAULT = 0x20000, 1, 8, 0x40, 2
        wsm.PlaySound = lambda name, flags=0: snd_file(name, not (flags & 1)) if name else snd_stop()
        sys.modules["winsound"] = wsm

    # ---------------- android: phone features through the PyOut app
    amod = _types.ModuleType("android")
    def _areq(cmd, arg=None, wait=False, timeout=5.0):
        os.makedirs(HOME, exist_ok=True)
        rid = str(time.time_ns())
        with open(os.path.join(HOME, "android.req"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": rid, "cmd": cmd, "arg": arg}) + "\n")
        if not wait: return None
        rp = os.path.join(HOME, "android.rep." + rid + ".json")
        end = time.time() + timeout
        while time.time() < end:
            if os.path.exists(rp):
                try:
                    v = json.load(open(rp, encoding="utf-8"))["value"]
                    os.remove(rp)
                    return v
                except Exception:
                    pass
            time.sleep(0.05)
        print("[android] no answer - keep the PyOut app open", flush=True)
    amod.vibrate = lambda ms=300: _areq("vibrate", int(ms))
    amod.toast = lambda text: _areq("toast", str(text))
    amod.speak = lambda text, lang="": _areq("speak", {"text": str(text), "lang": lang})
    amod.copy = lambda text: _areq("copy", str(text))
    amod.battery = lambda: _areq("battery", wait=True)
    amod.info = lambda: _areq("info", wait=True)
    sys.modules["android"] = amod

    # ---------------- pyttsx3: text-to-speech through the PyOut app (PYTTS)
    def _termux_say(text, rate):
        exe = shutil.which("termux-tts-speak")
        if not exe:
            for c in ("/data/data/com.termux/files/usr/bin/termux-tts-speak",):
                if os.path.exists(c): exe = c
        if not exe: return False
        try:
            return subprocess.run([exe, "-r", "%.2f" % rate, text], timeout=120,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except Exception:
            return False
    class _TTSEngine:
        def __init__(self):
            self.q, self.props = [], {"rate": 200, "volume": 1.0, "voice": "default"}
        def say(self, text, name=None): self.q.append(str(text))
        def runAndWait(self):
            q, self.q = self.q, []
            for t in q:
                wpm = max(40.0, float(self.props["rate"]))
                r = max(0.1, min(4.0, wpm / 200.0))
                if _termux_say(t, r):
                    continue
                try:
                    with open(os.path.join(os.path.expanduser("~"), ".pyout", "tts.q"), "a") as f:
                        f.write("%.2f\t%s\n" % (r, " ".join(t.split())))
                except Exception:
                    pass
                time.sleep(max(0.4, len(t.split()) / (wpm / 60.0)))
        def stop(self): self.q = []
        def setProperty(self, name, value): self.props[name] = value
        def getProperty(self, name):
            if name == "voices": return [_types.SimpleNamespace(id="default", name="PyOut voice", languages=["en"])]
            return self.props.get(name)
        def isBusy(self): return False
        def startLoop(self, *a): pass
        def iterate(self): pass
        def endLoop(self): pass
        def connect(self, *a, **k): return None
        def disconnect(self, *a, **k): return None
    _tts = [None]
    def _tts_init(driverName=None, debug=False):
        if _tts[0] is None: _tts[0] = _TTSEngine()
        return _tts[0]
    _tmod = _types.ModuleType("pyttsx3")
    _tmod.init, _tmod.Engine = _tts_init, _TTSEngine
    sys.modules["pyttsx3"] = _tmod

    code = compile(open(script, "rb").read(), script, "exec")
    try:
        exec(code, {"__name__": "__main__", "__file__": os.path.abspath(script)})
    except SystemExit:
        pass
    except BaseException:
        import traceback
        traceback.print_exc()
    print("\n[program finished]", flush=True)


# =========================================================== server side
class Runner:
    def __init__(self, root):
        self.root, self.proc, self.log, self.lock, self.name = root, None, [], threading.Lock(), ""
        self.xvfb, self.gui, self.warned = None, False, set()

    def say(self, s):
        with self.lock:
            self.log.append(s)

    def run(self, rel):
        self.stop()
        path = os.path.realpath(os.path.join(self.root, rel))
        if not path.startswith(os.path.realpath(self.root)) or not os.path.isfile(path):
            self.say(f"[pyout] file not found: {rel}\n"); return False
        os.makedirs(HOME, exist_ok=True)
        open(EVENTS, "wb").close()
        for _f in (WANT, CAMFILE, MICWANT):
            try: os.remove(_f)
            except Exception: pass
        try:
            for _f in os.listdir(MICDIR): os.remove(os.path.join(MICDIR, _f))
        except Exception: pass
        if os.path.exists(FRAME): os.remove(FRAME)
        with self.lock: self.log = []
        self.name = rel
        self.pg = bool(re.search(r"^\s*(?:import|from)\s+pygame", open(path, errors="ignore").read(), re.M))  # PYCLEAN
        env = dict(os.environ)
        # PYMICRO ---- a file whose first lines contain "# micropython" runs on the real MicroPython
        _head = [l.strip().lower() for l in open(path, errors="ignore").read(600).splitlines()[:3]]
        if any(l.startswith("#") and "micropython" in l for l in _head):
            mp = shutil.which("micropython")
            if not mp:
                self.say("[pyout] MicroPython is not installed. Run once in Ubuntu:\n   apt update && apt install -y micropython\n"); return False
            self.proc = subprocess.Popen([mp, path], cwd=os.path.dirname(path), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, start_new_session=True, env=env)
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
            return True
        self.gui = bool(re.search(r"\b[Tt]kinter\b|\bturtle\b|\bPySide[0-9]\b|\bPyQt[0-9]\b", open(path, errors="ignore").read()))  # PYQT
        if self.gui:
            if not self.ensure_x():
                return False
            env["DISPLAY"] = ":99"
            env["QT_QPA_PLATFORM"] = "xcb"; env["QT_X11_NO_MITSHM"] = "1"; env["QT_QUICK_BACKEND"] = "software"
            env["QT_XCB_GL_INTEGRATION"] = "none"
        self.proc = subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), "child", path], cwd=os.path.dirname(path),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        if self.gui:
            threading.Thread(target=self._grab, args=(self.proc,), daemon=True).start()
        return True

    def ensure_x(self):
        if self.xvfb and self.xvfb.poll() is None:
            return True
        exe = shutil.which("Xvfb")
        if not exe:
            self.say("[pyout] tkinter scripts need a virtual screen. Run once:\n   apt install -y xvfb xdotool python3-tk\n")
            return False
        for attempt in (0, 1):                       # PYX2
            self.xvfb = subprocess.Popen([exe, ":99", "-screen", "0", "540x960x24", "-nolisten", "tcp"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            time.sleep(1.0)
            if self.xvfb.poll() is None or self._x_ok():      # ours is running, or another one already serves :99
                return True
            for f in ("/tmp/.X99-lock", "/tmp/.X11-unix/X99"):  # it died and nobody serves :99 -> old leftovers
                try: os.remove(f)
                except Exception: pass
        self.say("[pyout] could not start the virtual screen. Run:  pkill Xvfb ; rm -f /tmp/.X99-lock  and try again\n")
        return False

    def _x_ok(self):
        try:
            from PIL import ImageGrab
            ImageGrab.grab(xdisplay=":99"); return True
        except Exception:
            return False

    def _grab(self, p):
        """copy the virtual screen into the Output tab"""
        try:
            from PIL import ImageGrab
        except Exception:
            self.say("[pyout] Pillow is missing: pip install pillow\n"); return
        lasth = None
        while p.poll() is None:
            try:
                im = ImageGrab.grab(xdisplay=":99").convert("RGB")
                hh = hash(im.tobytes())
                if hh != lasth:                                  # only send a picture that changed
                    lasth = hh
                    buf = io.BytesIO(); im.save(buf, "JPEG", quality=72)
                    tmp = FRAME + ".tmp"
                    with open(tmp, "wb") as f: f.write(buf.getvalue())
                    os.replace(tmp, FRAME)
            except Exception as ex:
                if "grab" not in self.warned:
                    self.warned.add("grab"); self.say(f"[pyout] screen grab failed: {ex}\n")
            time.sleep(0.03)

    def xinput(self, e):
        """touch/keys -> the virtual screen (needs xdotool)"""
        exe = shutil.which("xdotool")
        if not exe:
            if "xdo" not in self.warned:
                self.warned.add("xdo"); self.say("[pyout] touch needs xdotool: apt install -y xdotool\n")
            return
        t, env = e.get("t"), dict(os.environ, DISPLAY=":99")
        keys = {"left": "Left", "up": "Up", "right": "Right", "down": "Down", "space": "space", "return": "Return", "escape": "Escape", "backspace": "BackSpace"}
        if t in ("down", "up", "move"):
            x, y = int(e["x"]), int(e["y"])
            cmd = ["mousemove", str(x), str(y)] + {"down": ["mousedown", "1"], "up": ["mouseup", "1"], "move": []}[t]
        elif t in ("kdown", "kup"):
            cmd = [("keydown" if t == "kdown" else "keyup"), keys.get(e["key"], e["key"])]
        else:
            return
        subprocess.Popen([exe] + cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _read(self, p):
        while True:
            b = p.stdout.read1(4096)
            if not b: break
            self.say(b.decode("utf-8", "replace"))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try: os.killpg(self.proc.pid, signal.SIGKILL)
            except Exception: pass
            self.say("\n[stopped]\n")
        self.proc = None

    def running(self): return bool(self.proc and self.proc.poll() is None)

    def stdin(self, text):
        if self.running():
            self.proc.stdin.write((text + "\n").encode()); self.proc.stdin.flush()
            self.say(text + "\n")


PIP = {"log": [], "lock": threading.Lock(), "busy": False}
_PKG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*(\[[A-Za-z0-9_,\-]+\])?(([=<>!~]=?|===)[A-Za-z0-9_.*+!]+)?$")
HOME_SAMPLES = [('01_basics.py', 'Python basics', 'Start here! print, input, if / elif / else, for, while, def and lists, one small step at a time.', '# 1. PYTHON BASICS: print, input, if, for, while, def, list\nprint("Hello, PyOut!")                      # print() shows text\n\nname = input("Your name? ")                 # input() asks you a question\nage = int(input("Your age? "))              # int() turns text into a number\nprint("Hi", name, "- next year you will be", age + 1)\n\nif age >= 18:                               # if / elif / else = choices\n    print("adult")\nelif age >= 13:\n    print("teen")\nelse:\n    print("kid")\n\nfor i in range(1, 6):                       # for = repeat a fixed number of times\n    print("for loop:", i)\n\nn = 3\nwhile n > 0:                                # while = repeat until the test is False\n    print("countdown", n)\n    n = n - 1\n\ndef square(x):                              # def = make your own function\n    return x * x                            # return = give the answer back\n\nprint("square of 7 is", square(7))\n\nfruits = ["apple", "banana", "mango"]       # a list holds many things\nfruits.append("kiwi")                       # add one more\nfor f in fruits:\n    print(f)\nprint("I have", len(fruits), "fruits")\n'), ('02_tkinter.py', 'tkinter window', 'Make a real window with a label and buttons. Tap +1 and the number goes up.', '# 2. TKINTER: a window with buttons and labels\nimport tkinter as tk\n\nroot = tk.Tk()\nroot.title("Counter")\nroot.geometry("400x500")\nroot.configure(bg="#1e1e2e")\n\ncount = tk.IntVar(value=0)                  # a number the window can show\n\ndef add():\n    count.set(count.get() + 1)\n\ndef reset():\n    count.set(0)\n\ntk.Label(root, text="Tap the button!", font=("Arial", 22),\n         bg="#1e1e2e", fg="white").pack(pady=25)\ntk.Label(root, textvariable=count, font=("Arial", 70),\n         bg="#1e1e2e", fg="#ffcc00").pack(pady=10)\ntk.Button(root, text="+1", font=("Arial", 28), width=8, command=add).pack(pady=15)\ntk.Button(root, text="Reset", font=("Arial", 20), command=reset).pack()\n\nroot.mainloop()                             # keeps the window open\n'), ('03_pygame.py', 'pygame bouncing balls', 'A tiny game screen. Tap anywhere to add a new bouncing ball.', '# 3. PYGAME: tap the screen to add bouncing balls\nimport pygame, random\n\npygame.init()\nscreen = pygame.display.set_mode((540, 960))\nclock = pygame.time.Clock()\nfont = pygame.font.Font(None, 48)\n\nballs = []                                   # each ball: [x, y, speed_x, speed_y, color]\n\ndef add_ball(x, y):\n    color = (random.randint(80, 255), random.randint(80, 255), random.randint(80, 255))\n    balls.append([x, y, random.choice([-6, -4, 4, 6]), random.choice([-6, -4, 4, 6]), color])\n\nadd_ball(270, 300)\n\nwhile True:\n    for e in pygame.event.get():\n        if e.type == pygame.MOUSEBUTTONDOWN:  # a tap\n            add_ball(*e.pos)\n\n    screen.fill((15, 15, 35))\n    for b in balls:\n        b[0] += b[2]\n        b[1] += b[3]\n        if b[0] < 20 or b[0] > 520:           # bounce off the sides\n            b[2] = -b[2]\n        if b[1] < 20 or b[1] > 940:           # bounce off top and bottom\n            b[3] = -b[3]\n        pygame.draw.circle(screen, b[4], (int(b[0]), int(b[1])), 20)\n\n    text = font.render("balls: " + str(len(balls)) + "  (tap to add)", True, (255, 255, 255))\n    screen.blit(text, (20, 20))\n    pygame.display.flip()\n    clock.tick(60)                            # 60 frames per second\n'), ('04_time_random_sys_os.py', 'time, random, sys, os', 'Four helpers in one file: the clock and waiting, dice and shuffling, info about Python, and files and folders.', '# 4. TIME, RANDOM, SYS, OS: four small helpers in one file\nimport time, random, sys, os\n\nprint("=== time ===")\nprint("now:", time.strftime("%Y-%m-%d %H:%M:%S"))\nstart = time.time()\ntime.sleep(1)                                # wait 1 second\nprint("I waited", round(time.time() - start, 2), "seconds")\n\nprint()\nprint("=== random ===")\nprint("dice:", random.randint(1, 6))         # whole number from 1 to 6\nprint("pick:", random.choice(["andy", "lean", "farid", "ghassan"]))\ncards = [1, 2, 3, 4, 5]\nrandom.shuffle(cards)                        # mix the list\nprint("shuffled:", cards)\nprint("0 to 1:", round(random.random(), 3))\n\nprint()\nprint("=== sys ===")\nprint("python:", sys.version.split()[0])\nprint("system:", sys.platform)\nprint("arguments:", sys.argv)\n\nprint()\nprint("=== os ===")\nprint("I am working in:", os.getcwd())\nprint("files here:", os.listdir(".")[:8])\nprint("does hello.py exist?", os.path.exists("hello.py"))\nprint("join a path:", os.path.join("folder", "file.txt"))\n'), ('05_math.py', 'math', 'Square roots, pi, rounding, circles, sin and cos, and more.', '# 5. MATH: numbers and shapes\nimport math\n\nprint("pi =", math.pi)\nprint("square root of 144 =", math.sqrt(144))\nprint("2 to the power 10 =", math.pow(2, 10))\nprint("round up 4.2 =", math.ceil(4.2))        # ceiling\nprint("round down 4.8 =", math.floor(4.8))     # floor\nprint("factorial of 5 =", math.factorial(5))   # 5*4*3*2*1\nprint("biggest common divisor of 12 and 18 =", math.gcd(12, 18))\n\nr = 7\nprint()\nprint("circle with radius", r)\nprint("  area =", round(math.pi * r ** 2, 2))\nprint("  edge length =", round(2 * math.pi * r, 2))\n\nprint()\nprint("sin and cos use RADIANS:")\nfor deg in (0, 30, 45, 90):\n    rad = math.radians(deg)                    # degrees -> radians\n    print(deg, "degrees  sin =", round(math.sin(rad), 3), " cos =", round(math.cos(rad), 3))\n\nprint()\nprint("triangle sides 3 and 4, long side =", math.hypot(3, 4))\nprint("log10 of 1000 =", math.log10(1000))\n'), ('06_numpy.py', 'numpy', 'Arrays: do math on many numbers at once, filter them, make tables and random numbers.', '# 6. NUMPY: fast lists of numbers (arrays)\nimport numpy as np\n\na = np.array([3, 5, 4, 8, 10])\nprint("array:", a)\nprint("sum:", a.sum(), " mean:", a.mean(), " biggest:", a.max(), " smallest:", a.min())\nprint("times 2:", a * 2)                       # works on every item at once\nprint("only bigger than 4:", a[a > 4])         # filter\nprint("first item:", a[0], " last item:", a[-1])\n\nprint()\nprint("numbers 0 to 9:", np.arange(10))\nprint("5 steps from 0 to 1:", np.linspace(0, 1, 5))\nprint("zeros:", np.zeros(4))\n\nprint()\ngrid = np.arange(1, 13).reshape(3, 4)          # a table of 3 rows, 4 columns\nprint(grid)\nprint("shape:", grid.shape)\nprint("row 1:", grid[1], " column 2:", grid[:, 2])\nprint("each row sum:", grid.sum(axis=1))\n\nprint()\ntable = np.arange(1, 6).reshape(-1, 1) * np.arange(1, 6)\nprint("multiplication table:")\nprint(table)\n\nprint()\nnp.random.seed(1)\nprint("random numbers:", np.random.randint(1, 100, 5))\n'), ('07_matplotlib.py', 'matplotlib', 'A bar chart with numbers on top and a sin/cos line chart, both on one page.', '# 7. MATPLOTLIB: draw charts\nimport numpy as np\nimport matplotlib.pyplot as plt\n\ndays = ["Mon", "Tue", "Wed", "Thu", "Fri"]\nscores = [3, 5, 4, 8, 10]\n\nplt.figure(figsize=(6, 8))\n\nplt.subplot(2, 1, 1)                           # top chart: bars\nplt.bar(days, scores, color="green", width=0.5)\nplt.title("My scores this week")\nfor i, s in enumerate(scores):\n    plt.text(i, s + 0.2, str(s), ha="center")  # number above each bar\n\nplt.subplot(2, 1, 2)                           # bottom chart: lines\nx = np.linspace(0, 10, 200)\nplt.plot(x, np.sin(x), label="sin", color="red")\nplt.plot(x, np.cos(x), label="cos", color="blue")\nplt.legend()\nplt.title("Waves")\nplt.grid(True)\n\nplt.tight_layout()\nplt.show()\n'), ('08_turtle.py', 'turtle', 'A robot pen draws a colorful ring of circles on a black screen.', '# 8. TURTLE: draw with a little robot pen\nimport turtle\n\nt = turtle.Turtle()\nt.speed(0)                                     # 0 = fastest\nt.hideturtle()\nturtle.bgcolor("black")\ncolors = ["red", "orange", "yellow", "green", "cyan", "magenta"]\n\nfor i in range(72):                            # 72 circles, each turned a bit\n    t.pencolor(colors[i % 6])\n    t.circle(80)\n    t.left(5)\n\nt.penup()\nt.goto(-80, -220)\nt.pencolor("white")\nt.write("PyOut + turtle", font=("Arial", 20, "bold"))\nturtle.done()\n'), ('09_opencv_camera.py', 'OpenCV camera', 'Use the phone camera and find the edges of everything you see. Allow the camera first.', '# 9. OPENCV: see through the phone camera\n# Allow the camera when PyOut asks. Stop with the red square.\nimport cv2\n\ncap = cv2.VideoCapture(0)                      # 0 = the phone camera\nprint("camera opened:", cap.isOpened())\n\nfor n in range(900):\n    ok, frame = cap.read()                     # take one picture\n    if not ok:\n        print("no picture - keep PyOut open and allow the camera")\n        break\n    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)   # black and white\n    edges = cv2.Canny(gray, 100, 200)                # find the edges\n    cv2.putText(edges, "frame " + str(n), (20, 40),\n                cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 2)\n    cv2.imshow("edges", edges)                 # show it in Output\n    cv2.waitKey(1)\n\ncap.release()\n'), ('10_microphone.py', 'sounddevice microphone', 'A live volume meter that listens to your mic. Allow the microphone first, then make noise.', '# 10. SOUNDDEVICE: hear the microphone (volume meter)\n# Allow the microphone when PyOut asks. Make noise!\nimport sounddevice as sd\nimport numpy as np\nimport math\n\nSR = 16000\n\ndef meter(indata, frames, time, status):\n    volume = float(np.sqrt(np.mean(indata ** 2)))       # how loud\n    db = 20 * math.log10(max(volume, 1e-6))            # decibels (relative)\n    bars = int(max(0, min(40, (db + 60) / 60 * 40)))   # -60 db .. 0 db -> 0..40\n    print("#" * bars + "." * (40 - bars), round(db), "dB")\n\nwith sd.InputStream(samplerate=SR, channels=1, blocksize=SR // 5, callback=meter):\n    sd.sleep(15000)                            # listen for 15 seconds\nprint("done")\n')]   # PYSAMPLES
SAMPLES = [('micropython.py', '# micropython\n# The first line above makes PyOut run this file with real MicroPython.\nimport sys\nprint("Hello from", sys.implementation.name, sys.implementation.version)\ntry:\n    import gc\n    print("free memory:", gc.mem_free())\nexcept Exception:\n    pass\nfor i in range(5):\n    print(i, "squared is", i * i)\nname = input("Your name? ")\nprint("Hi", name)\n'), ('hello.py', 'name = input("What is your name? ")\nprint("Hello,", name, "- PyOut works!")\n'), ('functions_loops.py', 'def grade(score):\n    if score >= 90:\n        return "A"\n    elif score >= 75:\n        return "B"\n    elif score >= 60:\n        return "C"\n    else:\n        return "try again"\n\nfor s in (95, 80, 65, 30):\n    print(s, "->", grade(s))\n\nsquares = [n * n for n in range(1, 11)]\nprint("squares:", squares)\n\nclass Dog:\n    def __init__(self, name):\n        self.name = name\n    def bark(self):\n        print(self.name, "says woof!")\n\nDog("Rex").bark()\n'), ('cowsay_demo.py', '# first: Libs tab -> type  cowsay  -> Install\nimport cowsay\ncowsay.cow("PyOut works! :)")\n'), ('turtle_colors.py', 'import turtle\nt = turtle.Turtle()\nt.speed(0)\nturtle.bgcolor("black")\ncolors = ["red", "orange", "yellow", "green", "cyan", "magenta"]\nfor i in range(120):\n    t.pencolor(colors[i % 6])\n    t.forward(i * 3)\n    t.left(59)\nturtle.done()\n'), ('opencv_bounce.py', 'import cv2, numpy as np, math, time\n\nW, H = 640, 480\nx, y, vx, vy = 100.0, 100.0, 5.0, 3.5\nt0 = time.time()\nfor n in range(300):\n    img = np.zeros((H, W, 3), np.uint8)\n    for i in range(0, W, 8):\n        c = int(127 + 127 * math.sin(i / 40 + n / 10))\n        img[:, i:i + 8] = (c, 255 - c, 128)\n    x += vx; y += vy\n    if x < 30 or x > W - 30: vx = -vx\n    if y < 30 or y > H - 30: vy = -vy\n    cv2.circle(img, (int(x), int(y)), 30, (255, 255, 255), -1)\n    cv2.putText(img, "OpenCV works!", (150, 250), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 4)\n    cv2.imshow("test", img)\n    cv2.waitKey(1)\nprint("fps:", round(300 / (time.time() - t0)))\n'), ('camera_edges.py', 'import cv2\n\ncap = cv2.VideoCapture(0)          # the phone camera, through the PyOut app\nprint("camera opened:", cap.isOpened())\nfor _ in range(900):\n    ok, frame = cap.read()\n    if not ok:\n        print("no picture - keep PyOut open and allow the camera")\n        break\n    edges = cv2.Canny(frame, 100, 200)\n    cv2.imshow("edges", edges)\n    cv2.waitKey(1)\ncap.release()\n'), ('matplotlib_plot.py', 'import numpy as np\nimport matplotlib.pyplot as plt\n\nx = np.linspace(0, 10, 200)\nplt.plot(x, np.sin(x), label="sin")\nplt.plot(x, np.cos(x), label="cos")\nplt.legend()\nplt.title("PyOut + matplotlib")\nplt.show()\n'), ('pygame_bounce.py', '# if pygame is missing: Libs tab -> pygame -> Install\nimport pygame\npygame.init()\nscreen = pygame.display.set_mode((540, 960))\nclock = pygame.time.Clock()\nx, y, vx, vy = 100, 100, 6, 5\nfor _ in range(900):\n    for e in pygame.event.get():\n        if e.type == pygame.MOUSEBUTTONDOWN:\n            x, y = e.pos                 # tap the screen to move the ball\n    x += vx; y += vy\n    if x < 30 or x > 510: vx = -vx\n    if y < 30 or y > 930: vy = -vy\n    screen.fill((20, 20, 40))\n    pygame.draw.circle(screen, (255, 200, 0), (int(x), int(y)), 30)\n    pygame.display.flip()\n    clock.tick(60)\n'), ('numpy_demo.py', 'import numpy as np\n\na = np.arange(12).reshape(3, 4)\nprint(a)\nprint("sum:", a.sum(), "mean:", a.mean())\nprint("transpose:")\nprint(a.T)\n'), ('tensorflow_hello.py', 'import tensorflow as tf      # the first import can take a while\nprint("TensorFlow", tf.__version__)\nprint(tf.reduce_sum(tf.random.normal((3, 3))))\n')]


def pip_say(t):
    with PIP["lock"]:
        PIP["log"].append(t)


def pip_run(action, pkgs, extra=()):
    if PIP["busy"]:
        pip_say("[busy - wait for the current job to finish]\n"); return
    PIP["busy"] = True

    def work():
        try:
            base = [sys.executable, "-m", "pip"]
            if action == "list": cmd = base + ["list", "--disable-pip-version-check"]
            elif action == "uninstall": cmd = base + ["uninstall", "-y"] + pkgs
            else: cmd = base + ["install", "--progress-bar", "off", "--disable-pip-version-check"] + (["--upgrade"] if action == "upgrade" else []) + list(extra) + pkgs
            pip_say("$ pip " + " ".join(cmd[3:]) + "\n")
            for attempt in (0, 1):
                p = subprocess.Popen(cmd + (["--break-system-packages"] if attempt else []),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                out = ""
                for line in p.stdout:
                    out += line; pip_say(line)
                p.wait()
                if p.returncode == 0:
                    if action in ("install", "upgrade"): pip_say("[done] installed - now use it in a script (import it)\n")
                    elif action == "uninstall": pip_say("[done] removed\n")
                    break
                if attempt == 0 and "externally-managed" in out and action != "list":
                    pip_say("[retrying with --break-system-packages]\n"); continue
                pip_say("[failed, code %d]\n" % p.returncode); break
        except Exception as ex:
            pip_say("[error] %s\n" % ex)
        finally:
            PIP["busy"] = False
    threading.Thread(target=work, daemon=True).start()


R = None


def complete(code, pos):
    try:
        import jedi
    except ImportError:
        return {"err": "jedi"}
    try:
        before = code[:pos]
        line, col = before.count("\n") + 1, len(before) - (before.rfind("\n") + 1)
        found = jedi.Script(code).complete(line, col)[:12]
        return {"items": [{"n": c.name, "s": c.complete or ""} for c in found]}
    except Exception:
        return {"items": []}


def android_since(n):
    try:
        lines = open(os.path.join(HOME, "android.req"), encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        lines = []
    if n < 0:
        return {"n": len(lines), "reqs": []}
    return {"n": len(lines), "reqs": [json.loads(l) for l in lines[n:] if l.strip()]}


def android_reply(d):
    rid = str(d.get("id", ""))
    if rid.isdigit():
        with open(os.path.join(HOME, "android.rep." + rid + ".json"), "w", encoding="utf-8") as f:
            json.dump({"value": d.get("value")}, f)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)): body = json.dumps(body)
        if isinstance(body, str): body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        p, _, q = self.path.partition("?")
        if p == "/":
            self._send(200, UI, "text/html; charset=utf-8")
        elif p == "/files":
            files = sorted(os.path.relpath(f, R.root) for f in glob.glob(os.path.join(R.root, "**", "*.py"), recursive=True))
            self._send(200, {"files": files, "root": R.root, "running": R.running(), "name": R.name})
        elif p == "/console":
            since = int(dict(x.split("=") for x in q.split("&") if "=" in x).get("since", 0))
            with R.lock: chunk = R.log[since:]; n = len(R.log)
            self._send(200, {"text": "".join(chunk), "n": n, "running": R.running(), "cam": R.running() and os.path.exists(WANT), "pg": R.running() and bool(getattr(R, "pg", False)), "mic": R.running() and os.path.exists(MICWANT), "snds": snd_tail()})
        elif p == "/android": self._send(200, android_since(int(dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("since", -1))))
        elif p == "/snd":
            import re as _re, mimetypes
            f = dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("f", "")
            if _re.fullmatch(r"\d+\.(wav|mp3|ogg|m4a|flac)", f) and os.path.isfile(os.path.join(SNDDIR, f)):
                self._send(200, open(os.path.join(SNDDIR, f), "rb").read(), mimetypes.guess_type(f)[0] or "audio/wav")
            else:
                self._send(404, b"", "text/plain")
        elif p == "/read":
            import urllib.parse
            f = urllib.parse.unquote(dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("file", ""))
            path = os.path.realpath(os.path.join(R.root, f))
            if path.startswith(os.path.realpath(R.root)) and os.path.isfile(path):
                self._send(200, open(path, "rb").read(), "text/plain; charset=utf-8")
            else:
                self._send(404, b"", "text/plain")
        elif p == "/pkgs":
            try:
                out = subprocess.run([sys.executable, "-m", "pip", "list", "--format=json", "--disable-pip-version-check"],
                                     capture_output=True, text=True, timeout=90).stdout
                pk = json.loads(out)
            except Exception:
                pk = []
            self._send(200, {"pkgs": pk, "python": sys.version.split()[0], "env": sys.prefix})
        elif p == "/piplog":
            since = int(dict(x.split("=") for x in q.split("&") if "=" in x).get("since", 0))
            with PIP["lock"]: chunk = PIP["log"][since:]; n = len(PIP["log"])
            self._send(200, {"text": "".join(chunk), "n": n, "busy": PIP["busy"]})
        elif p == "/samples":
            self._send(200, [{"name": a, "title": t, "desc": d, "code": c, "home": True} for a, t, d, c in HOME_SAMPLES] + [{"name": a, "title": a, "desc": "", "code": b, "home": False} for a, b in SAMPLES])
        elif p == "/frame":
            try: self._send(200, open(FRAME, "rb").read(), "image/jpeg")
            except FileNotFoundError: self._send(404, b"", "text/plain")
        elif p == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f"); self.end_headers()
            last = 0
            try:
                import select, socket
                while True:
                    if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK): break   # PYFAST
                    try: m = os.stat(FRAME).st_mtime_ns
                    except FileNotFoundError: m = 0
                    if m and m != last:
                        last = m
                        d = open(FRAME, "rb").read()
                        self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(d) + d + b"\r\n")
                        self.wfile.flush()
                    time.sleep(0.02)
            except Exception:
                pass
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n)
        if self.path.startswith("/mic"):
            try: sr = int(self.path.split("sr=")[1].split("&")[0])
            except Exception: sr = 44100
            try:
                os.makedirs(MICDIR, exist_ok=True)
                seq = max(int(time.time() * 1000), MIC_LAST[0] + 1); MIC_LAST[0] = seq
                tmp = os.path.join(MICDIR, "%d.tmp" % seq)
                with open(tmp, "wb") as f: f.write(raw)
                os.replace(tmp, os.path.join(MICDIR, "%d_%d.pcm" % (seq, sr)))
                for fn in os.listdir(MICDIR):          # keep only the last ~20 s
                    try:
                        if int(fn.split("_")[0].split(".")[0]) < seq - 20000: os.remove(os.path.join(MICDIR, fn))
                    except Exception: pass
            except Exception:
                pass
            return self._send(200, {"ok": True})
        if self.path == "/cam":
            tmp = "%s.%d.tmp" % (CAMFILE, threading.get_ident())
            try:
                with open(tmp, "wb") as f: f.write(raw)
                os.replace(tmp, CAMFILE)
            except Exception:
                pass
            return self._send(200, {"ok": True})
        try: d = json.loads(raw or b"{}")
        except Exception: d = {}
        if self.path == "/run":
            f = d.get("file", "").strip()
            path = os.path.realpath(os.path.join(R.root, f))
            if "code" in d and f.endswith(".py") and path.startswith(os.path.realpath(R.root) + os.sep):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").write(d["code"])
            self._send(200, {"ok": R.run(f)})
        elif self.path == "/save":
            f = d.get("file", "").strip()
            path = os.path.realpath(os.path.join(R.root, f))
            if f.endswith(".py") and path.startswith(os.path.realpath(R.root) + os.sep):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").write(d.get("code", ""))
                self._send(200, {"ok": True})
            else:
                self._send(400, {"ok": False, "error": "file name must end in .py"})
        elif self.path == "/fop":   # PYUI2
            import shutil
            op, f, t = d.get("op", ""), d.get("file", "").strip(), d.get("to", "").strip()
            root = os.path.realpath(R.root)
            def _ok(n):
                p = os.path.realpath(os.path.join(R.root, n))
                return n.endswith(".py") and p.startswith(root + os.sep), p
            a_ok, a = _ok(f)
            if not a_ok or not os.path.isfile(a):
                self._send(200, {"ok": False, "error": "no such file"})
            elif op == "delete":
                tr = os.path.join(HOME, "trash"); os.makedirs(tr, exist_ok=True)
                shutil.move(a, os.path.join(tr, "%d_%s" % (int(time.time()), os.path.basename(a))))
                self._send(200, {"ok": True})
            elif op in ("rename", "copy"):
                b_ok, b = _ok(t)
                if not b_ok or os.path.exists(b):
                    self._send(200, {"ok": False, "error": "bad or existing name"})
                else:
                    os.makedirs(os.path.dirname(b), exist_ok=True)
                    (os.rename if op == "rename" else shutil.copy)(a, b)
                    self._send(200, {"ok": True})
            else:
                self._send(200, {"ok": False})
        elif self.path == "/paste":   # PYPASTE
            import urllib.request, urllib.parse
            code, url, err = d.get("code", "")[:200000], None, ""
            for kind in ("dpaste", "pasters"):
                try:
                    if kind == "dpaste":
                        req = urllib.request.Request("https://dpaste.org/api/", data=urllib.parse.urlencode({"content": code, "syntax": "python", "expiry_days": 7}).encode(), headers={"User-Agent": "PyOut"})
                    else:
                        req = urllib.request.Request("https://paste.rs", data=code.encode(), headers={"User-Agent": "PyOut"})
                    url = urllib.request.urlopen(req, timeout=15).read().decode().strip().strip('"')
                    if url.startswith("http"): break
                    url = None
                except Exception as e:
                    err = str(e)
            self._send(200, {"ok": bool(url), "url": url, "error": err})
        elif self.path == "/pip":
            action, toks = d.get("action", "install"), d.get("pkgs", "").split()
            if action in ("install", "upgrade", "uninstall", "list") and len(toks) <= 8 and all(_PKG.match(t) for t in toks) and (action == "list" or toks):
                pip_run(action, toks, ["--index-url", "https://download.pytorch.org/whl/cpu"] if d.get("cpu") else []); self._send(200, {"ok": True})
            else:
                pip_say("[that is not a valid package name]\n"); self._send(200, {"ok": False})
        elif self.path == "/complete": self._send(200, complete(d.get("code", ""), int(d.get("pos", 0))))
        elif self.path == "/android_reply": android_reply(d); self._send(200, {"ok": True})
        elif self.path == "/stop": R.stop(); self._send(200, {"ok": True})
        elif self.path == "/stdin": R.stdin(d.get("text", "")); self._send(200, {"ok": True})
        elif self.path == "/event":
            with open(EVENTS, "ab") as f: f.write((json.dumps(d) + "\n").encode())
            if R.gui and R.running(): R.xinput(d)
            self._send(200, {"ok": True})
        else: self._send(404, {"error": "not found"})


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass                                      # a closed connection is not an error


def serve(root, port):
    global R
    R = Runner(os.path.expanduser(root))
    os.makedirs(R.root, exist_ok=True); os.makedirs(HOME, exist_ok=True)
    print(f"PyOut runner on http://127.0.0.1:{port}   projects: {R.root}\nOpen the PyOut app. Ctrl+C to quit.")
    QuietServer(("127.0.0.1", port), H).serve_forever()


UI = r"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1,user-scalable=no">
<title>PyOut</title><style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}html,body{margin:0;height:100%;background:#0d1117;color:#e6edf3;font:15px system-ui,sans-serif}
body{display:flex;flex-direction:column}header{display:flex;gap:6px;padding:8px;background:#161b22;align-items:center}
button,select{background:#21262d;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px 12px;font:inherit}
button.go{background:#238636;border-color:#2ea043}button.stop{background:#da3633;border-color:#f85149}
select{flex:1;min-width:0}nav{display:flex;background:#161b22;border-top:1px solid #30363d}
nav button{flex:1;border:0;border-radius:0;background:transparent;padding:12px}nav button.on{color:#58a6ff;border-bottom:2px solid #58a6ff}
main{flex:1;position:relative;min-height:0}.tab{position:absolute;inset:0;display:none}.tab.on{display:flex;flex-direction:column}
#out{align-items:center;justify-content:center;background:#000;touch-action:none}#scr{width:100%;height:100%;object-fit:contain;image-rendering:auto;user-select:none;-webkit-user-drag:none}
#out:not(.keys) #pad,#out:not(.keys) #pad2,#out:not(.keys) #pad3{display:none}#pad3{position:absolute;bottom:72px;right:10px;display:flex;gap:6px;opacity:.55}#pad3 button{height:44px;min-width:52px;font-size:16px}
#ktog{position:absolute;top:8px;right:8px;z-index:5;padding:6px 10px;opacity:.6}
#ktog,#camtog,#camflip,#mictog{display:none}#out.pg #ktog,#out.showbtn #ktog,#out.showbtn #camtog,#out.showbtn #camflip,#out.showbtn #mictog{display:block}
#camtog{position:absolute;top:8px;right:104px;z-index:5;padding:6px 10px;opacity:.6}#camflip{position:absolute;top:8px;right:196px;z-index:5;padding:6px 10px;opacity:.6}#camtog.on{background:#238636;opacity:1}
#pad{position:absolute;bottom:10px;left:10px;display:grid;grid-template-columns:repeat(3,52px);gap:4px;opacity:.55}
#pad2{position:absolute;bottom:10px;right:10px;display:flex;gap:6px;opacity:.55}#pad button,#pad2 button{padding:0;height:52px;font-size:18px}
#con{flex:1;margin:0;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,monospace;background:#010409}
#inrow{display:flex;gap:6px;padding:8px;background:#161b22}#inp{flex:1;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px;font:inherit}
#sbar{display:flex;gap:4px;overflow-x:auto;padding:4px 6px;background:#161b22}#sbar button{flex:none;padding:8px 13px;font:17px ui-monospace,monospace}#erow{display:flex;gap:6px;padding:8px;background:#161b22}#fname{flex:1;min-width:0;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px;font:inherit}
#code{flex:1.4;min-height:0;margin:0;padding:10px;background:#0d1117;color:#e6edf3;border:0;outline:0;resize:none;font:14px ui-monospace,monospace;white-space:pre;overflow:auto;tab-size:4}
#con2{flex:1;min-height:0;margin:0;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,monospace;background:#010409;border-top:2px solid #238636}
#prow,#prow2,#srow{display:flex;gap:6px;padding:8px;background:#161b22}#pkg{flex:1;min-width:0;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:10px;font:inherit}
#chips{display:flex;flex-wrap:wrap;gap:6px;padding:0 8px 8px;background:#161b22}#chips button{padding:6px 10px;font-size:13px}#prow2{padding-top:0}#srow{padding-top:0}#samp{flex:1}
#plog{flex:1;min-height:0;margin:0;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,monospace;background:#010409;border-top:2px solid #238636}
#lhead{padding:8px 10px;font-size:12px;color:#8b949e;background:#161b22;word-break:break-all}
#lseg{display:flex;background:#161b22;border-top:1px solid #30363d}#lseg button{flex:1;border:0;border-radius:0;background:transparent;padding:10px}#lseg button.on{color:#58a6ff;border-bottom:2px solid #58a6ff}
#lbody{flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden}
#vinst{flex:1;min-height:0;flex-direction:column}#lfilter{margin:8px;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px;font:inherit}
#llist{flex:1;min-height:0;overflow:auto}#vquick{flex:1;min-height:0;overflow:auto}
.lrow{display:flex;align-items:center;gap:8px;padding:9px 10px;border-bottom:1px solid #21262d}.ln{flex:1;min-width:0;word-break:break-all}.ln small{display:block;color:#8b949e;font-size:12px}.lv{color:#8b949e;font-size:12px}
.lrow button{padding:7px 10px;font-size:13px}#lstat{padding:6px 10px;font-size:13px;color:#3fb950;background:#161b22;min-height:30px}#lcount{margin-left:auto;align-self:center;color:#8b949e;font-size:12px}
/* ===== PyOut v2 look: Pydroid-style ===== */
html,body{background:#1e1f1c}
#top{background:#121212;padding:2px 4px;gap:0;border-bottom:1px solid #2a2a2a}
#top button{background:transparent;border:0;border-radius:6px;color:#e6e6e6;font-size:22px;padding:8px 11px;flex:none}
#top button.go{color:#3fd05a;font-size:26px}#top button.stop{color:#ff5a52;font-size:20px}
#tabs{flex:1;min-width:0;display:flex;overflow-x:auto;scrollbar-width:none}#tabs::-webkit-scrollbar{display:none}
.tab1{display:flex;align-items:center;gap:8px;padding:0 10px 0 12px;height:42px;color:#9a9a9a;white-space:nowrap;flex:none;font-size:15px;border-bottom:2px solid transparent}
.tab1.on{color:#4fc3f7;border-bottom-color:#4fc3f7}.tab1 b{font-weight:400;opacity:.7;padding:4px}
#tplus{font-size:22px!important;color:#9a9a9a!important}
nav{background:#121212;border-top:1px solid #2a2a2a}nav button{font-size:13px;padding:10px 4px;color:#9a9a9a}nav button.on{color:#4fc3f7;border-bottom:0;border-top:2px solid #4fc3f7}
#cwrap{position:relative;flex:1;min-height:0;background:#272822;overflow:hidden}
#gut,#hl,#code{position:absolute;top:0;bottom:0;margin:0;border:0;font:var(--fs,14px)/var(--lh,22px) ui-monospace,monospace;white-space:pre;tab-size:4;padding:8px 10px 80px 8px;box-sizing:border-box}
#gut{left:0;width:46px;text-align:right;color:#75715e;background:#1e1f1c;padding-right:8px;overflow:hidden;z-index:2;user-select:none}
#hl{left:46px;right:0;color:#f8f8f2;overflow:hidden;pointer-events:none}
#code{left:46px;right:0;flex:none;background:transparent;color:transparent;caret-color:#f8f8f2;resize:none;outline:0;overflow:auto;z-index:1}
#code::selection{background:#49483e;color:transparent}#code::placeholder{color:#75715e}
#hl .c{color:#75715e;font-style:italic}#hl .s{color:#e6db74}#hl .k{color:#f92672}#hl .n{color:#a6e22e}#hl .cn{color:#ae81ff}#hl .sf{color:#fd971f;font-style:italic}#hl .b{color:#66d9ef}
#sbar{background:#1c1c1c;border-top:1px solid #2a2a2a}#sbar.hide{display:none}#sbar button{background:#2a2b26;border-color:#3a3b35}
#findbar{display:none;gap:6px;padding:6px;background:#1c1c1c;border-top:1px solid #2a2a2a}#findbar.on{display:flex}#fq{flex:1;min-width:0;background:#272822;color:#f8f8f2;border:1px solid #3a3b35;border-radius:8px;padding:9px;font:inherit}
#etool{display:flex;justify-content:space-around;background:#1c1c1c;border-top:1px solid #2a2a2a}#etool button{background:transparent;border:0;border-radius:0;font-size:22px;padding:11px 18px;color:#ddd}
#con{background:#000;color:#fff;font-size:var(--cfs,14px)}
#drawer{position:fixed;inset:0;z-index:50;display:none}#drawer.open{display:flex}
#dcard{width:84%;max-width:340px;background:#1e1f1c;display:flex;flex-direction:column;overflow:auto;padding:12px;gap:8px;border-right:1px solid #333}
#dshade{flex:1;background:rgba(0,0,0,.55)}#dhead{font-size:20px;font-weight:600;padding:4px 2px 6px;color:#4fc3f7}.dl{font-size:12px;color:#8b8b80;margin-top:6px}
.drow{display:flex;gap:6px}.drow button,.drow input{flex:1;min-width:0}#drawer input,#drawer select{background:#272822;color:#f8f8f2;border:1px solid #3a3b35;border-radius:8px;padding:10px;font:inherit}
#flist{border:1px solid #333;border-radius:8px;overflow:auto;max-height:38vh}.frow{display:flex;gap:6px;align-items:center;padding:4px 4px 4px 10px;border-bottom:1px solid #2c2c28}.frow.on{background:#2a3a44}.frow span{flex:1;min-width:0;padding:8px 0;word-break:break-all}.frow button{background:transparent;border:0;padding:8px 10px;font-size:15px}

#dstat{background:#16324a;margin:-12px -12px 4px;padding:16px;color:#cfd8dc;font-size:15px;line-height:1.6}
.dsec{color:#aaa;font-size:14px;padding:14px 8px 4px;border-top:1px solid #333;margin-top:6px}
.mi{display:flex;align-items:center;gap:18px;width:100%;text-align:left;background:transparent!important;border:0!important;border-radius:0;padding:13px 8px;font-size:16px;color:#f2f2f2}
.mi i{width:28px;text-align:center;font-style:normal;font-size:20px;color:#bbb}
.scard{display:block;width:100%;text-align:left;background:#1f2937!important;border:1px solid #374151!important;border-radius:10px;padding:10px 12px;color:#fff}
.scard b{display:block;font-size:15px;color:#4fc3f7;margin-bottom:3px}.scard span{display:block;font-size:13px;color:#cfd8dc;line-height:1.4;font-weight:400}
.shead{font-size:12px;color:#9aa;text-transform:uppercase;letter-spacing:1px;margin-top:6px}.smore{background:transparent!important;border:1px solid #374151!important;border-radius:8px;padding:7px 10px;color:#ddd;text-align:left;font-size:13px}
#modal{position:fixed;inset:0;z-index:60;display:none;align-items:center;justify-content:center;background:rgba(0,0,0,.6);padding:18px}#modal.open{display:flex}
#mcard{background:#2a2b26;border-radius:14px;padding:16px;width:100%;max-width:420px;max-height:80vh;overflow:auto;display:flex;flex-direction:column;gap:10px}
#mtitle{font-size:18px;font-weight:600;color:#4fc3f7}#mbody{font-size:14px;line-height:1.55;color:#e6e6e6;display:flex;flex-direction:column;gap:10px}
.mrow{display:flex;align-items:center;gap:8px}.mrow span{flex:1}.mrow button{min-width:44px}
#toast{position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:#333;color:#fff;padding:10px 16px;border-radius:20px;z-index:80;display:none;max-width:86%;text-align:center;font-size:14px}
/* ===== PyOut basic look (PYFAST) ===== */
html,body{background:#1c1c1c;font:16px Roboto,system-ui,sans-serif}
#top,nav,#etool,#sbar,#erow,#findbar,#inrow,#lseg,#lhead,#prow,#prow2,#srow,#chips{background:#262626!important;border-color:#3a3a3a!important}
button,select,input{border-radius:4px!important}
button,select{background:#333;border-color:#4a4a4a}
#top button{color:#fff}#top button.go{color:#66bb6a}#top button.stop{color:#ef5350}
.tab1.on{color:#fff;border-bottom-color:#fff}nav button.on{color:#fff;border-top-color:#fff;background:#303030}
nav button,.tab1{font-size:15px}
#dhead{color:#fff}#dstat{background:#333;color:#eee}#flist .frow.on{background:#3a3a3a}
#lseg button.on{color:#fff;border-bottom-color:#fff}
#cwrap{background:#1e1e1e}#gut{background:#1c1c1c}
#con2,#plog{border-top-color:#555}
</style></head><body>
<header id=top><button id=menu>&#9776;</button><div id=tabs></div><select id=sel hidden></select><button class=go id=run>&#9654;</button><button class=stop id=stp>&#9632;</button></header>
<main>
<div class=tab id=out><img id=scr alt=""><button id=ktog>&#9000; keys</button><button id=camtog>&#128247; cam</button><button id=camflip>&#8635;</button><div id=pad><span></span><button data-k=up>&#9650;</button><span></span><button data-k=left>&#9664;</button><button data-k=down>&#9660;</button><button data-k=right>&#9654;</button></div>
<div id=pad3><button data-k=r>R</button><button data-k=p>P</button><button id=kbtn>Aa</button></div><input id=kbd autocomplete=off autocapitalize=off style="position:fixed;left:0;bottom:0;width:1px;height:1px;opacity:0"><div id=pad2><button data-k=space style="width:80px">SPACE</button><button data-k=return>&#9166;</button><button data-k=escape>ESC</button></div></div>
<div class=tab id=cons><pre id=con></pre><div id=inrow><input id=inp placeholder="input() text..."><button id=snd>Send</button></div></div>
<div class="tab on" id=edit>
<div id=cwrap><pre id=gut></pre><pre id=hl></pre><textarea id=code spellcheck=false autocapitalize=off autocorrect=off autocomplete=off data-gramm=false placeholder="write python here..."></textarea></div>
<div id=findbar><input id=fq placeholder="find..." autocapitalize=off autocomplete=off spellcheck=false><button id=fnext>&#8595;</button><button id=fprev>&#8593;</button><button id=fclose>&#10005;</button></div>
<div id=sbar></div>
<div id=etool><button id=eind title="indent">&#8677;</button><button id=eundo>&#8630;</button><button id=eredo>&#8631;</button><button id=efind>&#128269;</button><button id=emore>&#187;</button></div>
<pre id=con2 hidden></pre></div>
<div class=tab id=libs><div id=lhead>...</div>
<div id=prow><input id=pkg placeholder="any package, e.g. numpy or numpy==1.26.4" autocapitalize=off autocomplete=off spellcheck=false><button class=go id=pinst>Install</button></div>
<div id=prow2><button id=pupg>Upgrade</button><button id=prem>Remove</button><button id=plist>Refresh</button><span id=lcount></span></div>
<div id=lseg><button data-v=inst class=on>Installed</button><button data-v=quick>Quick install</button><button data-v=logv>Log</button></div>
<div id=lbody><div id=vinst><input id=lfilter placeholder="filter installed..." autocapitalize=off autocomplete=off spellcheck=false><div id=llist></div></div><div id=vquick><div id=qlist></div></div><pre id=plog></pre></div>
<div id=lstat></div></div>
</main>
<nav><button class=on data-t=edit>Editor</button><button data-t=out>Output</button><button data-t=cons>Console</button><button data-t=libs>Libs</button></nav>
<div id=drawer><div id=dcard>
<div id=dstat><div id=dl1>Line: 1/1</div><div id=dl2>Line offset: 0</div></div>
<div class=dsec style="border:0;margin:0">File</div>
<input id=fname placeholder="name.py" value="new.py">
<div class=drow><button id=enew>New</button><button id=esave>Save</button></div>
<div class=drow><input id=rname placeholder="rename to..." autocapitalize=off autocomplete=off spellcheck=false><button id=rbtn>Rename</button></div>
<button id=erun hidden></button><button id=estop hidden></button>
<div id=flist></div>
<div class=dsec>Run</div>
<button class=mi data-act=interp><i>&#9654;</i>Interpreter</button>
<button class=mi data-act=term><i>&#9638;</i>Terminal</button>
<div class=dsec>Tools</div>
<button class=mi data-act=pip><i>&#128214;</i>Pip</button>
<button class=mi data-act=share><i>&#10150;</i>Share</button>
<button class=mi data-act=paste><i>&#9729;</i>Pastebin</button>
<button class=mi data-act=samples><i>&#127891;</i>Samples</button>
<select id=samp style="display:none"><option value="">Load a sample...</option></select>
<div class=dsec>Settings</div>
<button class=mi data-act=settings><i>&#9881;</i>Settings</button>
<button class=mi data-act=tset><i>&#9638;</i>Terminal settings</button>
<button class=mi data-act=privacy><i>&#128274;</i>Privacy policy</button>
</div><div id=dshade></div></div>
<div id=modal><div id=mcard><div id=mtitle></div><div id=mbody></div><button id=mclose>Close</button></div></div><div id=toast></div>

<script>
const $=s=>document.querySelector(s),post=(u,d)=>fetch(u,{method:'POST',body:JSON.stringify(d||{})}).catch(()=>{});
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x==b));
 document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('on',t.id==b.dataset.t))});
async function files(){try{const r=await (await fetch('/files')).json();const s=$('#sel'),cur=s.value||r.name;
 s.innerHTML=r.files.map(f=>`<option>${f}</option>`).join('')||'<option>(no .py files in '+r.root+')</option>';if(cur)s.value=cur}catch(e){}}
files();setInterval(files,5000);
$('#run').onclick=()=>{$('#con').textContent='';since=0;post('/run',{file:$('#sel').value})};
$('#stp').onclick=()=>post('/stop');
let since=0;let cbusy=false;setInterval(async()=>{if(cbusy)return;cbusy=true;try{const r=await (await fetch('/console?since='+since)).json();since=r.n;sndPoll(r);$('#out').classList.toggle('pg',!!r.pg);if(r.cam&&!camOn){camAuto=true;startCam()}else if(!r.cam&&camOn&&camAuto){stopCam()};
 if(r.text){if(r.text.indexOf('\x07')>=0)pyBell();const c=$('#con');addTxt(c,r.text);c.scrollTop=c.scrollHeight;const c2=$('#con2');addTxt(c2,r.text);c2.scrollTop=c2.scrollHeight}}catch(e){}cbusy=false},120);
function addTxt(el,t){el.appendChild(document.createTextNode(t));if(el.childNodes.length>300){for(let i=0;i<150;i++)el.removeChild(el.firstChild)}}
$('#snd').onclick=()=>{post('/stdin',{text:$('#inp').value});$('#inp').value=''};$('#inp').onkeydown=e=>{if(e.key=='Enter')$('#snd').click()};
const img=$('#scr');function pt(e){const r=img.getBoundingClientRect(),t=e.touches?(e.touches[0]||e.changedTouches[0]):e;const nw=img.naturalWidth||1,nh=img.naturalHeight||1,k=Math.min(r.width/nw,r.height/nh),ox=(r.width-nw*k)/2,oy=(r.height-nh*k)/2;return {x:(t.clientX-r.left-ox)/k,y:(t.clientY-r.top-oy)/k}}
let dn=false,lm=0;
img.addEventListener('pointerdown',e=>{dn=true;img.setPointerCapture(e.pointerId);post('/event',{t:'down',...pt(e)})});
img.addEventListener('pointermove',e=>{if(dn&&Date.now()-lm>30){lm=Date.now();post('/event',{t:'move',...pt(e)})}});
img.addEventListener('pointerup',e=>{dn=false;post('/event',{t:'up',...pt(e)})});
img.ondragstart=e=>e.preventDefault();
document.querySelectorAll('[data-k]').forEach(b=>{const k=b.dataset.k;
 b.addEventListener('pointerdown',e=>{e.preventDefault();post('/event',{t:'kdown',key:k})});
 const up=e=>post('/event',{t:'kup',key:k});b.addEventListener('pointerup',up);b.addEventListener('pointerleave',up)});


const code=$('#code'),fname=$('#fname');
code.addEventListener('keydown',e=>{if(e.key=='Tab'){e.preventDefault();const a=code.selectionStart;document.execCommand('insertText',false,'    ')}});
async function openFile(f){try{const r=await fetch('/read?file='+encodeURIComponent(f));if(r.ok){code.value=await r.text();fname.value=f}}catch(e){}}
$('#sel').addEventListener('change',()=>{if($('#sel').value.endsWith('.py'))openFile($('#sel').value)});
async function saveFile(){let f=fname.value.trim();if(!f.endsWith('.py'))f+='.py';fname.value=f;
 const r=await (await fetch('/save',{method:'POST',body:JSON.stringify({file:f,code:code.value})})).json();return r.ok?f:null}
$('#esave').onclick=async()=>{const f=await saveFile();$('#esave').textContent=f?'Saved':'Error';setTimeout(()=>$('#esave').textContent='Save',1200);files()};
$('#erun').onclick=async()=>{const out=$('#con2');
 let f=fname.value.trim();if(!f.endsWith('.py'))f+='.py';fname.value=f;
 out.textContent='[running '+f+']\n';$('#con').textContent='';since=0;
 const sel=$('#sel');if(![...sel.options].some(o=>o.value==f))sel.add(new Option(f,f));sel.value=f;
 const ac=new AbortController(),tm=setTimeout(()=>ac.abort(),4000);
 try{await fetch('/run',{method:'POST',body:JSON.stringify({file:f,code:code.value}),signal:ac.signal})}
 catch(e){const m='[runner stopped - open Termux and start it again with:  pyout]\n';out.textContent=m;$('#con').textContent=m;try{toast('Runner stopped. Open Termux and run: pyout')}catch(x){}}
 clearTimeout(tm)};
$('#estop').onclick=()=>post('/stop');
/*SYMBAR*/(function(){const bar=$('#sbar'),ta=$('#code');
 function ins(t,back){const a=ta.selectionStart;ta.focus();document.execCommand('insertText',false,t);if(back)ta.setSelectionRange(a+t.length-back,a+t.length-back)}
 [['Tab','    '],['(',"("],[')',")"],['[','['],[']',']'],['{','{'],['}','}'],[':',':'],['"','"'],["'","'"],['=','='],['_','_'],['#','#'],[',',','],['.','.'],['()','()',1],['""','""',1]].forEach(([l,t,b])=>{
  const e=document.createElement('button');e.textContent=l;e.addEventListener('pointerdown',ev=>{ev.preventDefault();ins(t,b||0)});bar.appendChild(e)});
 ta.addEventListener('keydown',e=>{if(e.key!='Enter')return;e.preventDefault();
  const a=ta.selectionStart,v=ta.value,ls=v.lastIndexOf('\n',a-1)+1,line=v.slice(ls,a);let ind=(line.match(/^[ \t]*/)||[''])[0];
  if(/:\s*$/.test(line))ind+='    ';document.execCommand('insertText',false,'\n'+ind)});
 $('#enew').onclick=()=>{let n=1;const names=[...$('#sel').options].map(o=>o.value);while(names.includes('untitled'+n+'.py'))n++;
  fname.value='untitled'+n+'.py';ta.value="print('hello')\n";ta.focus()}})();
document.querySelectorAll('nav button').forEach(b=>b.addEventListener('click',()=>{document.querySelector('header').style.display=(b.dataset.t=='libs')?'none':'flex'}));

/*PULL*/let streaming=false;   /* PYFAST: one open connection, the runner pushes every new picture */
setInterval(()=>{const on=$('#out').classList.contains('on');
 if(on&&!streaming){streaming=true;img.src='/stream?'+Date.now()}
 else if(!on&&streaming){streaming=false;img.removeAttribute('src')}},250);
$('#ktog').onclick=()=>$('#out').classList.toggle('keys');
(function(){const kb=$('#kbd');
 function tap(k){post('/event',{t:'kdown',key:k});setTimeout(()=>post('/event',{t:'kup',key:k}),70)}
 $('#kbtn').onclick=()=>{kb.value='';kb.focus()};
 kb.addEventListener('input',e=>{const v=kb.value;kb.value='';for(const c of v){const k=c==' '?'space':c.toLowerCase();if(/^[a-z0-9]$|^space$/.test(k))tap(k)}});
 kb.addEventListener('keydown',e=>{if(e.key=='Enter'){tap('return');e.preventDefault()}else if(e.key=='Backspace'){tap('backspace')}else if(e.key=='Escape'){tap('escape')}})})();

/*CAM*/let camStream=null,camOn=false,camAuto=false,camFacing=(function(){try{return localStorage.getItem('camface')||'user'}catch(e){return 'user'}})();/*CAMFRONT*/
let camN=0,camT=Date.now();const camVid=document.createElement('video'),camCv=document.createElement('canvas');camVid.muted=true;camVid.playsInline=true;
async function startCam(){if(camOn)return;camOn=true;
 try{camStream=await navigator.mediaDevices.getUserMedia({video:{facingMode:camFacing,width:{ideal:480},height:{ideal:360}},audio:false});
  camVid.srcObject=camStream;await camVid.play();$('#camtog').classList.add('on');camLoop()}
 catch(e){camOn=false;camAuto=false;const o=$('#con2');o.textContent+='[camera error] '+e+'\n';$('#con').textContent+='[camera error] '+e+'\n'}}
function stopCam(){camOn=false;if(camStream)camStream.getTracks().forEach(t=>t.stop());camStream=null;$('#camtog').classList.remove('on');$('#camtog').textContent='\uD83D\uDCF7 cam'}
async function camLoop(){const x=camCv.getContext('2d');
 while(camOn){if(camVid.videoWidth){camCv.width=camVid.videoWidth;camCv.height=camVid.videoHeight;if(camFacing=='user'){x.save();x.translate(camCv.width,0);x.scale(-1,1);x.drawImage(camVid,0,0);x.restore()}else x.drawImage(camVid,0,0);
   const b=await new Promise(r=>camCv.toBlob(r,'image/jpeg',0.6));try{await fetch('/cam',{method:'POST',body:b});camN++;const tn=Date.now();if(tn-camT>1000){$('#camtog').textContent='\uD83D\uDCF7 '+Math.round(camN*1000/(tn-camT))+' fps';camN=0;camT=tn}}catch(e){}}
  await new Promise(r=>setTimeout(r,4))}}
$('#camtog').onclick=()=>{camAuto=false;camOn?stopCam():startCam()};
$('#camflip').onclick=()=>{camFacing=camFacing=='environment'?'user':'environment';try{localStorage.setItem('camface',camFacing)}catch(e){}if(camOn){stopCam();startCam()}};

/*PYPAIR*/(function(){const ta=document.getElementById('code');if(!ta)return;
const PR={'(':')','[':']','{':'}','"':'"',"'":"'"},CL=')]}"'+"'";let busy=false;
ta.addEventListener('beforeinput',e=>{if(busy)return;const s=ta.selectionStart,en=ta.selectionEnd,v=ta.value;
 if(e.inputType==='insertText'&&e.data&&e.data.length===1&&s===en&&CL.indexOf(e.data)>=0&&v[s]===e.data&&e.cancelable){e.preventDefault();ta.setSelectionRange(s+1,s+1);return}
 if(e.inputType==='deleteContentBackward'&&s===en&&s>0&&PR[v[s-1]]===v[s]&&e.cancelable){e.preventDefault();ta.setSelectionRange(s-1,s+1);busy=true;document.execCommand('delete');busy=false}});
ta.addEventListener('input',e=>{if(busy||e.isComposing||e.inputType!=='insertText'||!e.data||e.data.length!==1)return;
 const c=e.data;if(!(c in PR))return;const s=ta.selectionStart,v=ta.value,nx=v[s]||'';
 if((c==='"'||c==="'")&&/[A-Za-z0-9_]/.test(v[s-2]||''))return;
 if(nx&&!/[\s)\]}.,:;]/.test(nx))return;
 busy=true;document.execCommand('insertText',false,PR[c]);ta.setSelectionRange(s,s);busy=false});
})();

/*LIBS*/let psince=0;
setInterval(async()=>{if(!$('#libs').classList.contains('on'))return;
 try{const r=await (await fetch('/piplog?since='+psince)).json();psince=r.n;
  if(r.text){const p=$('#plog');p.textContent+=r.text;p.scrollTop=p.scrollHeight}$('#pinst').disabled=r.busy}catch(e){}},400);
const pipDo=a=>{const v=$('#pkg').value.trim();if(a!='list'&&!v){$('#pkg').focus();return}post('/pip',{action:a,pkgs:v})};
$('#pinst').onclick=()=>pipDo('install');$('#prem').onclick=()=>pipDo('uninstall');$('#plist').onclick=()=>pipDo('list');
$('#pkg').onkeydown=e=>{if(e.key=='Enter')pipDo('install')};
document.querySelectorAll('#chips button').forEach(b=>b.onclick=()=>{$('#pkg').value=b.dataset.p});
let samples=[];
fetch('/samples').then(r=>r.json()).then(r=>{samples=r;$('#samp').innerHTML='<option value="">Load a sample...</option>'+r.map((x,i)=>`<option value="${i}">${x.name}</option>`).join('')}).catch(()=>{});
$('#samp').onchange=()=>{const x=samples[$('#samp').value];if(x){$('#code').value=x.code;$('#fname').value=x.name}$('#samp').value=''};

/*LIBS2*/
const QUICK=[["numpy","Fast arrays and math"],["pandas","Tables and data analysis"],["matplotlib","Charts and plots"],["scipy","Science and math tools"],["scikit-learn","Machine learning"],["pillow","Images"],["opencv-python-headless","Computer vision (OpenCV)"],["requests","Web requests"],["flask","Make websites"],["pygame","Games"],["sympy","Algebra by computer"],["beautifulsoup4","Read web pages"],["tqdm","Progress bars"],["rich","Pretty text"],["cowsay","ASCII cow"],["pyserial","Talk to Arduino / ESP32"],["torch","PyTorch AI (CPU build, big download)",1]];
let inst={},armed=null,lastBusy=false;
const norm=n=>n.toLowerCase().replace(/[-_.]+/g,'-');
function mk(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
async function loadPkgs(){try{const r=await (await fetch('/pkgs')).json();inst={};r.pkgs.forEach(p=>inst[norm(p.name)]=p.version);
 $('#lhead').textContent='Python '+r.python+'  |  '+r.env;drawLibs()}catch(e){$('#lstat').textContent='could not read the package list'}}
function drawLibs(){const f=$('#lfilter').value.trim().toLowerCase(),L=$('#llist');L.textContent='';
 Object.keys(inst).sort().filter(n=>!f||n.includes(f)).forEach(n=>{const row=mk('div','lrow');row.appendChild(mk('span','ln',n));row.appendChild(mk('span','lv',inst[n]));
  const b=mk('button',null,'Remove');b.onclick=()=>{if(armed==n){armed=null;libJob('uninstall',n)}else{armed=n;b.textContent='Sure?';setTimeout(()=>{if(armed==n){armed=null;b.textContent='Remove'}},3000)}};
  row.appendChild(b);L.appendChild(row)});
 $('#lcount').textContent=Object.keys(inst).length+' installed';
 const Q=$('#qlist');Q.textContent='';
 QUICK.forEach(([n,d,cpu])=>{const row=mk('div','lrow'),nm=mk('span','ln',n);nm.appendChild(mk('small',null,d));row.appendChild(nm);
  const have=inst[norm(n)],b=mk('button',have?null:'go',have?'Installed '+have:'Install');
  if(have)b.disabled=true;else b.onclick=()=>libJob('install',n,cpu);row.appendChild(b);Q.appendChild(row)})}
async function libJob(action,pkgs,cpu){$('#lstat').textContent=({install:'Installing ',upgrade:'Upgrading ',uninstall:'Removing '})[action]+pkgs+'...';setLibView('logv');
 await post('/pip',{action,pkgs,cpu:!!cpu})}
function setLibView(v){document.querySelectorAll('#lseg button').forEach(b=>b.classList.toggle('on',b.dataset.v==v));
 $('#vinst').style.display=v=='inst'?'flex':'none';$('#vquick').style.display=v=='quick'?'block':'none';$('#plog').style.display=v=='logv'?'block':'none'}
document.querySelectorAll('#lseg button').forEach(b=>b.onclick=()=>setLibView(b.dataset.v));
$('#lfilter').oninput=drawLibs;
$('#pinst').onclick=()=>{const v=$('#pkg').value.trim();if(v)libJob('install',v)};
$('#pupg').onclick=()=>{const v=$('#pkg').value.trim();if(v)libJob('upgrade',v)};
$('#prem').onclick=()=>{const v=$('#pkg').value.trim();if(v)libJob('uninstall',v)};
$('#plist').onclick=loadPkgs;$('#pkg').onkeydown=e=>{if(e.key=='Enter')$('#pinst').click()};
$('nav button[data-t=libs]').addEventListener('click',loadPkgs);
setInterval(async()=>{if(!$('#libs').classList.contains('on'))return;
 try{const r=await (await fetch('/piplog?since=999999999')).json();if(lastBusy&&!r.busy){$('#lstat').textContent='Done';loadPkgs()}lastBusy=r.busy}catch(e){}},700);
setLibView('inst');
/*WATCHDOG*/(function(){let bad=0,last=0;setInterval(async()=>{const ac=new AbortController(),t=setTimeout(()=>ac.abort(),2500);
 try{await fetch('/files',{signal:ac.signal});bad=0}catch(e){bad++;
  if(bad>=2&&Date.now()-last>20000&&window.PyOutApp){last=Date.now();try{PyOutApp.start()}catch(x){}}}
 clearTimeout(t)},3000)})();
/*PYBELL*/let bellCtx=null;function pyBell(){try{bellCtx=bellCtx||new (window.AudioContext||window.webkitAudioContext)();bellCtx.resume();
 for(let i=0;i<4;i++){const o=bellCtx.createOscillator(),g=bellCtx.createGain();o.frequency.value=880;o.connect(g);g.connect(bellCtx.destination);
  const t=bellCtx.currentTime+i*0.45;g.gain.setValueAtTime(0.5,t);g.gain.setValueAtTime(0,t+0.28);o.start(t);o.stop(t+0.3)}}catch(e){}
 try{navigator.vibrate&&navigator.vibrate([300,100,300])}catch(e){}}
/*PYSOUND*/let sndSeen=null,sndAud=[];
function sndPoll(r){if(!r.snds)return;const ids=r.snds.map(x=>parseInt(x));
 if(sndSeen===null){sndSeen=ids.length?Math.max(...ids):0;return}
 r.snds.forEach((f,i)=>{if(ids[i]>sndSeen){sndSeen=ids[i];
  if(f.endsWith('.stop')){sndAud.forEach(a=>{try{a.pause()}catch(e){}});sndAud=[]}
  else{const a=new Audio('/snd?f='+f);sndAud.push(a);a.onended=()=>{sndAud=sndAud.filter(x=>x!==a)};a.play().catch(e=>{})}}})}
/*V2*/(function(){
const ta=$('#code'),hl=$('#hl'),gut=$('#gut');
const esc=s=>s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const RE=/(#[^\n]*)|("{3}[\s\S]*?(?:"{3}|$)|'{3}[\s\S]*?(?:'{3}|$)|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)|\b(def|class)(\s+)([A-Za-z_]\w*)|\b(and|as|assert|break|continue|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|async|await)\b|\b(None|True|False)\b|\b(self|cls)\b|\b(print|len|range|int|str|float|list|dict|set|tuple|open|input|enumerate|zip|map|sum|min|max|abs|round|type|isinstance|super|sorted|reversed|bool|any|all)(?=\()|\b(\d[\d_]*\.?\d*(?:e[+-]?\d+)?)\b/g;
function paint(t){let o='',last=0,m;RE.lastIndex=0;
 const sp=(c,x)=>'<span class='+c+'>'+esc(x)+'</span>';
 while((m=RE.exec(t))){o+=esc(t.slice(last,m.index));
  if(m[1]!==undefined)o+=sp('c',m[1]);else if(m[2]!==undefined)o+=sp('s',m[2]);
  else if(m[3]!==undefined)o+=sp('k',m[3])+esc(m[4])+sp('n',m[5]);
  else if(m[6]!==undefined)o+=sp('k',m[6]);else if(m[7]!==undefined)o+=sp('cn',m[7]);
  else if(m[8]!==undefined)o+=sp('sf',m[8]);else if(m[9]!==undefined)o+=sp('b',m[9]);else o+=sp('cn',m[10]);
  last=RE.lastIndex;if(m[0].length==0)RE.lastIndex++}
 return o+esc(t.slice(last))}
let lastTxt=null;
function render(){const t=ta.value;if(t===lastTxt)return;lastTxt=t;hl.innerHTML=paint(t)+'\n';
 const n=t.split('\n').length;let g='';for(let i=1;i<=n;i++)g+=i+'\n';gut.textContent=g}
function sync(){hl.scrollTop=ta.scrollTop;hl.scrollLeft=ta.scrollLeft;gut.scrollTop=ta.scrollTop}
ta.addEventListener('scroll',sync);setInterval(()=>{render();sync()},120);render();
// ---- autosave
let dirty=false,st=null;
ta.addEventListener('input',()=>{dirty=true;clearTimeout(st);st=setTimeout(async()=>{if(dirty&&window.PYAUTO!==false){dirty=false;await saveFile()}},1200)});
// ---- open-file tabs
let T=[];try{T=JSON.parse(localStorage.getItem('pytabs')||'[]')}catch(e){}
let cur='';
const persist=()=>{try{localStorage.setItem('pytabs',JSON.stringify(T))}catch(e){}};
function drawTabs(){const el=$('#tabs');el.innerHTML='';
 T.forEach(f=>{const d=document.createElement('div');d.className='tab1'+(f==cur?' on':'');
  const a=document.createElement('span'),x=document.createElement('b');a.textContent=f.replace(/\.py$/,'');x.textContent='×';
  a.onclick=()=>switchTo(f);x.onclick=e=>{e.stopPropagation();closeTab(f)};d.append(a,x);el.appendChild(d)});
 const p=document.createElement('button');p.id='tplus';p.textContent='+';p.onclick=()=>$('#enew').click();el.appendChild(p);
 const on=el.querySelector('.on');if(on)on.scrollIntoView({inline:'nearest',block:'nearest'})}
async function switchTo(f){if(f==fname.value.trim())return;if(dirty){dirty=false;await saveFile()}await openFile(f)}
function closeTab(f){T=T.filter(x=>x!=f);persist();
 if(f==cur){if(T.length)switchTo(T[T.length-1]);else $('#enew').click()}drawTabs()}
setInterval(()=>{const f=fname.value.trim();if(f&&f!=cur&&!(f=='new.py'&&!dirty&&!ta.value)){cur=f;if(!T.includes(f))T.push(f);persist();drawTabs()}},200);
if(T.length){cur=T[T.length-1];openFile(cur)}
// ---- new file saves the old one first
const oldNew=$('#enew').onclick;
$('#enew').onclick=async()=>{if(dirty){dirty=false;await saveFile()}oldNew();dirty=true;closeDrawer()};
// ---- bottom toolbar
$('#eundo').onclick=()=>{ta.focus();document.execCommand('undo')};
$('#eredo').onclick=()=>{ta.focus();document.execCommand('redo')};
$('#eind').onclick=()=>{ta.focus();document.execCommand('insertText',false,'    ')};
$('#emore').onclick=()=>$('#sbar').classList.toggle('hide');
function findNext(dir){const q=$('#fq').value;if(!q)return;const v=ta.value.toLowerCase(),s=q.toLowerCase();
 let i=dir>0?v.indexOf(s,ta.selectionEnd):v.lastIndexOf(s,Math.max(ta.selectionStart-1,0));
 if(i<0)i=dir>0?v.indexOf(s):v.lastIndexOf(s);if(i<0)return;
 ta.setSelectionRange(i,i+q.length);const line=v.slice(0,i).split('\n').length-1;ta.scrollTop=Math.max(0,line*parseFloat(getComputedStyle(ta).lineHeight)-80);sync()}
$('#efind').onclick=()=>{$('#findbar').classList.toggle('on');if($('#findbar').classList.contains('on'))$('#fq').focus()};
$('#fnext').onclick=()=>findNext(1);$('#fprev').onclick=()=>findNext(-1);$('#fclose').onclick=()=>$('#findbar').classList.remove('on');
$('#fq').onkeydown=e=>{if(e.key=='Enter'){findNext(1);e.preventDefault()}};
// ---- drawer (menu)
function closeDrawer(){$('#drawer').classList.remove('open')}
async function drawFiles(){try{const r=await (await fetch('/files')).json();const L=$('#flist');L.innerHTML='';
 r.files.forEach(f=>{const row=document.createElement('div');row.className='frow'+(f==cur?' on':'');
  const n=document.createElement('span'),d=document.createElement('button');n.textContent=f;d.textContent='🗑';
  n.onclick=()=>{closeDrawer();switchTo(f)};
  let armed=0;d.onclick=async()=>{if(!armed){armed=1;d.textContent='Sure?';d.style.color='#ff5a52';setTimeout(()=>{armed=0;d.textContent='🗑';d.style.color=''},2500);return}
   await fetch('/fop',{method:'POST',body:JSON.stringify({op:'delete',file:f})});T=T.filter(x=>x!=f);persist();
   if(f==cur){if(T.length)switchTo(T[T.length-1]);else $('#enew').click()}drawTabs();drawFiles();files()};
  row.append(n,d);L.appendChild(row)})}catch(e){}}
$('#menu').onclick=()=>{$('#drawer').classList.add('open');drawFiles()};$('#dshade').onclick=closeDrawer;
$('#rbtn').onclick=async()=>{let to=$('#rname').value.trim();if(!to)return;if(!to.endsWith('.py'))to+='.py';if(dirty){dirty=false;await saveFile()}
 const r=await (await fetch('/fop',{method:'POST',body:JSON.stringify({op:'rename',file:cur,to})})).json();
 if(r.ok){T=T.map(x=>x==cur?to:x);persist();fname.value=to;cur=to;$('#rname').value='';drawTabs();drawFiles();files()}else{$('#rbtn').textContent='Error';setTimeout(()=>$('#rbtn').textContent='Rename',1500)}};
// ---- run like Pydroid: Console first, graphics screen when a picture appears
window.showTab=t=>document.querySelector('nav button[data-t='+t+']').click();
let armT=null;
function armOut(){clearInterval(armT);let n=0;armT=setInterval(async()=>{if(++n>400){clearInterval(armT);return}
 try{const r=await fetch('/frame?'+Date.now(),{cache:'no-store'});if(r.ok){clearInterval(armT);showTab('out')}}catch(e){}},400)}
$('#run').onclick=async()=>{if(dirty){dirty=false}await $('#erun').onclick();showTab('cons');armOut()};
$('#stp').addEventListener('click',()=>clearInterval(armT));
})();
/*MENU2*/(function(){
const ta=$('#code'),fname=$('#fname');
const close=()=>$('#drawer').classList.remove('open');
function toast(t){const e=$('#toast');e.textContent=t;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>e.style.display='none',2600)}
// ---- settings (remembered)
let S={fs:14,cfs:14,auto:true,sym:true,btn:false};try{Object.assign(S,JSON.parse(localStorage.getItem('pyset')||'{}'))}catch(e){}
function applyS(){const r=document.documentElement.style;r.setProperty('--fs',S.fs+'px');r.setProperty('--lh',Math.round(S.fs*1.6)+'px');r.setProperty('--cfs',S.cfs+'px');
 window.PYAUTO=S.auto;$('#out').classList.toggle('showbtn',!!S.btn);$('#sbar').classList.toggle('hide',!S.sym);try{localStorage.setItem('pyset',JSON.stringify(S))}catch(e){}}
applyS();$('#emore').addEventListener('click',()=>{S.sym=!$('#sbar').classList.contains('hide');applyS()});
// ---- line status in the menu header
function stat(){const v=ta.value,p=ta.selectionStart,line=v.slice(0,p).split('\n').length,tot=v.split('\n').length,off=p-(v.lastIndexOf('\n',p-1)+1);
 $('#dl1').textContent='Line: '+line+'/'+tot;$('#dl2').textContent='Line offset: '+off}
['keyup','click','input','focus'].forEach(e=>ta.addEventListener(e,stat));stat();
// ---- modal
function modal(title,html){$('#mtitle').textContent=title;$('#mbody').innerHTML='';if(typeof html=='string')$('#mbody').innerHTML=html;else $('#mbody').appendChild(html);$('#modal').classList.add('open')}
$('#mclose').onclick=()=>$('#modal').classList.remove('open');
/*PYSAMPLES*/
function openSample(x){$('#modal').classList.remove('open');
 const ta2=$('#code'),fn2=$('#fname');
 if(fn2.value.trim()&&ta2.value)$('#esave').click();   /* save what was open, then switch */
 fn2.value=x.name;ta2.value=x.code;ta2.dispatchEvent(new Event('input'));ta2.scrollTop=0;
 window.showTab('edit');toast('Opened '+x.name+' - press the green play button')}
function showSamples(){/*CATS32*/const b=document.createElement('div');
 const G=[['Basics',['01_basics.py','04_time_random_sys_os.py']],['Math and data',['05_math.py','06_numpy.py','07_matplotlib.py']],['Games and windows',['02_tkinter.py','03_pygame.py','08_turtle.py']],['Camera and sound',['09_opencv_camera.py','10_microphone.py']]];
 const by={},used=new Set();samples.forEach(x=>by[x.name]=x);G.forEach(g=>g[1].forEach(n=>used.add(n)));
 const rest=samples.filter(x=>!used.has(x.name));
 const el=(tag,cls,txt)=>{const e=document.createElement(tag);e.className=cls;e.textContent=txt;return e};
 const card=(title,desc,fn)=>{const c=el('button','scard','');c.append(el('b','',title),el('span','',desc));c.onclick=fn;return c};
 const home=()=>{b.textContent='';
  G.forEach(g=>{const it=g[1].map(n=>by[n]).filter(Boolean);if(it.length)b.appendChild(card(g[0],it.length+' lessons: '+it.map(x=>x.title).join(', '),()=>sub(g[0],it,0)))});
  if(rest.length)b.appendChild(card('More examples',rest.length+' small examples',()=>sub('More examples',rest,1)))};
 const sub=(name,it,plain)=>{b.textContent='';const back=el('button','smore','< All categories');back.onclick=home;b.append(back,el('div','shead',name));
  it.forEach(x=>{if(plain){const c=el('button','smore',x.name);c.onclick=()=>openSample(x);b.appendChild(c)}else b.appendChild(card(x.title,x.desc,()=>openSample(x)))})};
 home();modal('Samples',b)}

function stepper(label,get,set,min,max,step){const row=document.createElement('div');row.className='mrow';const s=document.createElement('span'),m=document.createElement('button'),p=document.createElement('button');
 m.textContent='−';p.textContent='+';const show=()=>s.textContent=label+': '+get();show();
 m.onclick=()=>{set(Math.max(min,get()-step));show();applyS()};p.onclick=()=>{set(Math.min(max,get()+step));show();applyS()};row.append(s,m,p);return row}
function toggle(label,get,set){const row=document.createElement('div');row.className='mrow';const s=document.createElement('span'),b=document.createElement('button');s.textContent=label;
 const show=()=>b.textContent=get()?'ON':'OFF';show();b.onclick=()=>{set(!get());show();applyS()};row.append(s,b);return row}
// ---- actions
const A={
 interp(){close();$('#run').click()},
 async term(){close();$('#con').textContent='';since=0;
  await fetch('/run',{method:'POST',body:JSON.stringify({file:'.terminal.py',code:"import code\ncode.interact(banner='PyOut terminal - type code, exit() to leave', local=globals())\n"})}).catch(()=>{});showTab('cons');$('#inp').focus()},
 pip(){close();showTab('libs')},
 async share(){close();const t=ta.value;try{if(navigator.share){await navigator.share({title:fname.value,text:t});return}}catch(e){}
  try{await navigator.clipboard.writeText(t);toast('Code copied - paste it anywhere')}catch(e){ta.select();document.execCommand('copy');toast('Code copied - paste it anywhere')}},
 paste(){const b=document.createElement('div');b.innerHTML='<div>Upload <b></b> to a public paste site (dpaste / paste.rs) and get a link? Anyone with the link can read it.</div>';b.querySelector('b').textContent=fname.value;
  const go=document.createElement('button');go.className='go';go.textContent='Upload';b.appendChild(go);const out=document.createElement('div');b.appendChild(out);
  go.onclick=async()=>{go.disabled=true;out.textContent='uploading...';try{const r=await (await fetch('/paste',{method:'POST',body:JSON.stringify({code:ta.value})})).json();
   if(r.ok){out.innerHTML='';const a=document.createElement('div');a.style.wordBreak='break-all';a.textContent=r.url;const cp=document.createElement('button');cp.textContent='Copy link';cp.onclick=()=>{navigator.clipboard&&navigator.clipboard.writeText(r.url).catch(()=>{});toast('Link copied')};out.append(a,cp)}
   else out.textContent='Could not upload ('+(r.error||'no internet?')+')'}catch(e){out.textContent='Could not upload'}go.disabled=false};
  close();modal('Pastebin',b)},
 samples(){close();showSamples()},
 settings(){close();const b=document.createElement('div');
  b.append(stepper('Editor font size',()=>S.fs,v=>S.fs=v,10,24,1),toggle('Auto-save while typing',()=>S.auto,v=>S.auto=v),toggle('Symbol bar',()=>S.sym,v=>S.sym=v),toggle('Show camera / mic buttons',()=>S.btn,v=>S.btn=v));modal('Settings',b)},
 tset(){close();const b=document.createElement('div');b.append(stepper('Console font size',()=>S.cfs,v=>S.cfs=v,10,24,1));
  const c=document.createElement('button');c.textContent='Clear console';c.onclick=()=>{$('#con').textContent='';$('#con2').textContent='';toast('Console cleared')};b.appendChild(c);modal('Terminal settings',b)},
 privacy(){close();modal('Privacy policy','<div>PyOut runs only on your phone. Your code and files stay in your own folder.</div><div>The camera is used only while a script opens the camera, and the pictures never leave your phone.</div><div>The only things that use the internet are what you start yourself: installing libraries with pip, the first download of a model file, and Pastebin if you tap Upload.</div><div>PyOut has no ads, accounts or tracking.</div>')}
};
document.querySelectorAll('[data-act]').forEach(b=>b.onclick=()=>A[b.dataset.act]());
})();
/*AUTOC33*/(function(){const ta=document.getElementById('code');if(!ta)return;
 const bar=document.createElement('div');bar.style.cssText='display:none;gap:6px;padding:6px 8px;overflow-x:auto;white-space:nowrap;background:#161b22;border-bottom:1px solid #30363d;flex:none';
 ta.parentNode.insertBefore(bar,ta);
 let seq=0,tm=null,skip=false;
 const hide=()=>{bar.style.display='none';bar.textContent=''};
 const show=items=>{bar.textContent='';if(!items.length){hide();return}
  items.forEach(it=>{const b=document.createElement('button');b.textContent=it.n;b.style.cssText='flex:none;padding:6px 10px;font-size:14px';
   b.addEventListener('mousedown',e=>e.preventDefault());
   b.onclick=()=>{const p=ta.selectionStart;ta.setRangeText(it.s,p,ta.selectionEnd,'end');skip=true;ta.dispatchEvent(new Event('input'));ta.focus();hide()};
   bar.appendChild(b)});bar.style.display='flex'};
 const ask=async()=>{const p=ta.selectionStart,prev=ta.value[p-1]||'';if(!/[A-Za-z0-9_.]/.test(prev)){hide();return}
  const my=++seq;
  try{const r=await(await fetch('/complete',{method:'POST',body:JSON.stringify({code:ta.value,pos:p})})).json();
   if(my!==seq)return;
   if(r.err){bar.textContent='autocomplete needs:  pip install jedi';bar.style.color='#8b949e';bar.style.display='flex';return}
   show(r.items||[])}catch(e){}};
 ta.addEventListener('input',()=>{if(skip){skip=false;return}clearTimeout(tm);tm=setTimeout(ask,200)});
 ta.addEventListener('blur',()=>setTimeout(hide,250));
})();
/*ANDR34*/(function(){let n=-1;
 const tst=m=>{let e=document.getElementById('andtoast');if(!e){e=document.createElement('div');e.id='andtoast';
  e.style.cssText='position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:#333;color:#fff;padding:10px 16px;border-radius:20px;z-index:99999;max-width:80%;font-size:15px;pointer-events:none;transition:opacity .3s';document.body.appendChild(e)}
  e.textContent=m;e.style.opacity=1;clearTimeout(e._t);e._t=setTimeout(()=>{e.style.opacity=0},2200)};
 const rep=(id,v)=>fetch('/android_reply',{method:'POST',body:JSON.stringify({id:id,value:v})}).catch(()=>{});
 const run=async q=>{const a=q.arg;
  try{
   if(q.cmd=='vibrate'){const ok=navigator.vibrate&&navigator.vibrate(a||300);if(!ok)tst('vibrate blocked: the app needs the VIBRATE permission')}
   else if(q.cmd=='toast'){tst(String(a))}
   else if(q.cmd=='speak'){if(!window.speechSynthesis){tst('speech is not supported in this app')}else if(a.stop){window.speechSynthesis.cancel()}else{const u=new SpeechSynthesisUtterance(a.text);if(a.lang)u.lang=a.lang;if(a.rate)u.rate=a.rate;if(a.volume!=null)u.volume=a.volume;u.onerror=ev=>tst('speech error: '+ev.error);if(a.cancel!==false)window.speechSynthesis.cancel();window.speechSynthesis.speak(u)}}
   else if(q.cmd=='copy'){await navigator.clipboard.writeText(String(a))}
   else if(q.cmd=='battery'){const b=await navigator.getBattery();rep(q.id,{level:Math.round(b.level*100),charging:b.charging})}
   else if(q.cmd=='info'){rep(q.id,{screen:[screen.width,screen.height],language:navigator.language,online:navigator.onLine})}
  }catch(e){if(q.cmd=='battery'||q.cmd=='info')rep(q.id,null)}};
 setInterval(async()=>{try{const r=await(await fetch('/android?since='+n)).json();
  if(n<0||r.n<n){n=r.n;return}n=r.n;r.reqs.forEach(run)}catch(e){}},300);
})();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve"); s.add_argument("--dir", default="~/drowsiness_lab"); s.add_argument("--port", type=int, default=8765)
    r = sub.add_parser("run"); r.add_argument("script")
    c = sub.add_parser("child"); c.add_argument("script")
    m = sub.add_parser("camera"); m.add_argument("url", help="IP Webcam address, or 'off'")
    a = ap.parse_args()
    if a.cmd == "serve": serve(a.dir, a.port)
    elif a.cmd == "child": child_main(a.script)
    elif a.cmd == "camera":
        os.makedirs(HOME, exist_ok=True)
        f = os.path.join(HOME, "camera.txt")
        if a.url == "off":
            os.path.exists(f) and os.remove(f); print("camera: off (VideoCapture(0) uses the real camera)")
        else:
            open(f, "w").write(a.url); print("camera: VideoCapture(0) now reads", a.url)
    else: child_main(a.script)


if __name__ == "__main__":
    main()
