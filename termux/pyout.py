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
MPLWANT = os.path.join(HOME, "mpl.want")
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
    mplwin = bool(os.environ.get("PYOUT_MPLWIN"))          # MPLWIN: a real matplotlib window (Desktop tab / virtual screen)
    if mplwin:
        be = None
        for _mod, _name in (("tkinter", "TkAgg"), ("PySide6", "QtAgg"), ("PyQt6", "QtAgg"), ("PyQt5", "Qt5Agg"), ("PySide2", "Qt5Agg")):
            try:
                __import__(_mod); be = _name; break
            except Exception:
                pass
        if be: os.environ["MPLBACKEND"] = be
        else:
            mplwin = False
            print("[pyout] no window toolkit for matplotlib (run once in Ubuntu: apt install -y python3-tk). Showing the plot in the Output tab instead.", flush=True)
    if not mplwin: os.environ["MPLBACKEND"] = "Agg"
    os.makedirs(HOME, exist_ok=True)
    sys.argv = [script]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    state = {"last": 0.0, "mouse": (0, 0), "btn": (0, 0, 0), "keys": set(), "lastkey": -1}
    import queue as _queue
    mq = _queue.Queue()                       # MPLI: plot gestures from the app

    def publish(bgr_or_jpg):
        tmp = "%s.%d.%d.tmp" % (FRAME, os.getpid(), threading.get_ident())   # own temp name: two writers can never collide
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
        import numpy as np

        def _frame(fig, band=None):           # draw the figure and send it to the app
            fig.canvas.draw()
            buf = np.array(fig.canvas.buffer_rgba())[..., :3]
            if band:
                H, W = buf.shape[:2]
                x0, x1 = sorted((max(0, min(W - 1, int(band[0]))), max(0, min(W - 1, int(band[2])))))
                y0, y1 = sorted((max(0, min(H - 1, int(band[1]))), max(0, min(H - 1, int(band[3])))))
                reg = buf[y0:y1 + 1, x0:x1 + 1].astype(np.float32)
                buf[y0:y1 + 1, x0:x1 + 1] = (reg * 0.82 + np.array([40, 120, 255], np.float32) * 0.18).astype(np.uint8)
                for sl in (buf[y0:y0 + 2, x0:x1 + 1], buf[max(y1 - 1, 0):y1 + 1, x0:x1 + 1],
                           buf[y0:y1 + 1, x0:x0 + 2], buf[y0:y1 + 1, max(x1 - 1, 0):x1 + 1]):
                    sl[...] = (20, 90, 230)
            publish_array(np.ascontiguousarray(buf))
            try:                               # the browser only shows a picture once the next one starts, so send it twice
                b = open(FRAME, "rb").read(); time.sleep(0.05); publish(b)
            except Exception: pass

        def _is3d(a): return hasattr(a, "get_proj") and hasattr(a, "view_init")
        def _polar(a): return getattr(a, "name", "") == "polar"

        def _zoom3d(a, z):
            a._pyz = z
            try: a.set_box_aspect(getattr(a, "_pybox", None), zoom=z)
            except Exception: pass

        def _snap(fig):                       # remember every axes' view (for Home / Back / Forward)
            v = []
            for a in fig.axes:
                if _is3d(a): v.append((a, ("3d", a.elev, a.azim, getattr(a, "_pyz", 1.0))))
                elif _polar(a): v.append((a, None))
                else: v.append((a, (tuple(a.get_xlim()), tuple(a.get_ylim()))))
            return v

        def _apply(v):
            for a, st in v:
                if st is None: continue
                try:
                    if st[0] == "3d": a.view_init(elev=st[1], azim=st[2]); _zoom3d(a, st[3])
                    else: a.set_xlim(st[0]); a.set_ylim(st[1])
                except Exception: pass

        def _axes_at(fig, X, Y):
            out = []
            for a in fig.axes:
                try:
                    if a.get_visible() and a.get_navigate() and a.get_window_extent().contains(X, Y): out.append(a)
                except Exception: pass
            return out

        def _zoom_axes(a, x0, y0, x1, y1, s):  # the content under (x0,y0) moves to (x1,y1) and grows by s
            if _is3d(a):
                _zoom3d(a, max(0.3, min(6.0, getattr(a, "_pyz", 1.0) * s))); return
            if _polar(a): return
            bb = a.get_window_extent(); inv = a.transData.inverted()
            (xa, ya), (xb, yb) = [inv.transform((x0 + (bx - x1) / s, y0 + (by - y1) / s)) for bx, by in ((bb.x0, bb.y0), (bb.x1, bb.y1))]
            if not np.all(np.isfinite([xa, ya, xb, yb])) or xa == xb or ya == yb: return
            a.set_xlim(xa, xb); a.set_ylim(ya, yb)

        def _save(fig):
            import datetime
            fn = "pyout_plot_%s.png" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            for d in ("/sdcard/Download", os.path.expanduser("~/storage/downloads"), os.getcwd()):
                try:
                    if os.path.isdir(d) and os.access(d, os.W_OK):
                        p = os.path.join(d, fn); fig.savefig(p, dpi=fig.dpi); print("[saved plot: %s]" % p, flush=True)
                        try: _areq("toast", "Saved " + fn)
                        except Exception: pass
                        return p
                except Exception: pass
            print("[could not save the plot]", flush=True)

        def _interactive(fig, n=1, total=1):  # touch navigation: pan, pinch, box zoom, home/back/forward, save
            while True:                        # drop events left over from before
                try: mq.get_nowait()
                except _queue.Empty: break
            W0, H0 = fig.get_size_inches()
            fig.set_dpi(max(80.0, min(300.0, 1080.0 / W0, 1700.0 / H0)))
            home = _snap(fig); stack, idx = [home], 0
            mode, drag, band, grid, pend = "pan", None, None, False, False
            open(MPLWANT, "w").close()
            if total > 1:
                try: _areq("toast", "Figure %d of %d - tap X for the next" % (n, total))
                except Exception: pass

            def sig(v): return [st for _, st in v]
            def commit():
                nonlocal idx
                cur = _snap(fig)
                if sig(cur) != sig(stack[idx]):
                    del stack[idx + 1:]; stack.append(cur); idx = len(stack) - 1
            dirty = True
            try:
                while True:
                    if dirty:
                        _frame(fig, band); dirty = False
                    try: first = mq.get(timeout=0.25)
                    except _queue.Empty: continue
                    batch = [first]
                    while True:
                        try: batch.append(mq.get_nowait())
                        except _queue.Empty: break
                    ev = []
                    for e in batch:            # merge floods of moves / pinches
                        if ev and e.get("a") == "move" and ev[-1].get("a") == "move": ev[-1] = e
                        elif ev and e.get("a") == "pinch" and ev[-1].get("a") == "pinch":
                            p = ev[-1]; ev[-1] = {"a": "pinch", "x0": p["x0"], "y0": p["y0"], "x1": e["x1"], "y1": e["y1"], "s": p["s"] * e["s"]}
                        else: ev.append(e)
                    H = fig.canvas.get_width_height()[1]
                    for e in ev:
                        act = e.get("a")
                        try:
                            if act == "down":
                                x, y = float(e["x"]), float(e["y"]); axs = _axes_at(fig, x, H - y)
                                if mode == "pan" and axs:
                                    drag = {"k": "pan", "axs": axs, "x": x, "y": H - y, "w": {}}
                                    for a in axs:
                                        if _is3d(a): drag["w"][a] = (a.elev, a.azim)
                                        else: a.start_pan(x, H - y, 1)
                                elif mode == "zoom" and axs:
                                    drag = {"k": "zoom", "axs": axs, "x": x, "y": y}; band = (x, y, x, y); dirty = True
                            elif act == "move" and drag:
                                x, y = float(e["x"]), float(e["y"])
                                if drag["k"] == "pan":
                                    for a in drag["axs"]:
                                        if _is3d(a):
                                            bb = a.get_window_extent(); e0, z0 = drag["w"][a]
                                            a.view_init(elev=e0 - ((H - y) - drag["y"]) / max(bb.height, 1) * 180.0, azim=z0 - (x - drag["x"]) / max(bb.width, 1) * 180.0)
                                        else: a.drag_pan(1, None, x, H - y)
                                else: band = (drag["x"], drag["y"], x, y)
                                dirty = True
                            elif act in ("up", "cancel") and drag:
                                x, y = float(e.get("x", drag["x"])), float(e.get("y", drag["y"]))
                                if drag["k"] == "pan":
                                    for a in drag["axs"]:
                                        if not _is3d(a): a.end_pan()
                                    commit()
                                else:
                                    if act == "up" and abs(x - drag["x"]) > 12 and abs(y - drag["y"]) > 12:
                                        for a in drag["axs"]:
                                            if _is3d(a) or _polar(a): continue
                                            bb = a.get_window_extent(); inv = a.transData.inverted()
                                            px0, px1 = sorted((min(max(drag["x"], bb.x0), bb.x1), min(max(x, bb.x0), bb.x1)))
                                            py0, py1 = sorted((min(max(H - drag["y"], bb.y0), bb.y1), min(max(H - y, bb.y0), bb.y1)))
                                            (xa, ya), (xb, yb) = inv.transform((px0, py0)), inv.transform((px1, py1))
                                            if xa != xb and ya != yb: a.set_xlim(xa, xb); a.set_ylim(ya, yb)
                                        commit()
                                    band = None
                                drag = None; dirty = True
                            elif act == "pinch":
                                x0, y0, x1, y1, sc = float(e["x0"]), H - float(e["y0"]), float(e["x1"]), H - float(e["y1"]), float(e["s"])
                                sc = max(0.2, min(5.0, sc))
                                for a in _axes_at(fig, x0, y0): _zoom_axes(a, x0, y0, x1, y1, sc)
                                pend = True; dirty = True
                            elif act == "pinchend":
                                if pend: commit(); pend = False
                            elif act == "home":
                                _apply(home); commit(); dirty = True
                            elif act == "back":
                                idx = max(0, idx - 1); _apply(stack[idx]); dirty = True
                            elif act == "fwd":
                                idx = min(len(stack) - 1, idx + 1); _apply(stack[idx]); dirty = True
                            elif act == "mode":
                                mode = e.get("m", "none")
                            elif act == "grid":
                                grid = not grid
                                for a in fig.axes:
                                    try: a.grid(grid)
                                    except Exception: pass
                                dirty = True
                            elif act == "save":
                                _frame(fig); _save(fig)
                            elif act == "close":
                                return
                        except Exception as ex:
                            print("[plot gesture error: %s]" % ex, flush=True)
            finally:
                try: os.remove(MPLWANT)
                except Exception: pass

        def _show(*a, **k):                   # plt.show(): open the figure and wait until you tap X
            figs = [plt.figure(n) for n in plt.get_fignums()]
            if not figs: return
            if k.get("block") is False or (a and a[0] is False):
                for f in figs: _frame(f)
                return
            for i, f in enumerate(figs):
                _interactive(f, i + 1, len(figs))
                plt.close(f)

        def _pause(t=0.001):                  # plt.pause(): animation frames, no waiting
            for n in plt.get_fignums(): _frame(plt.figure(n))
            time.sleep(max(t, 0.001))

        plt.show, plt.pause = _show, _pause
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
        if t == "m":
            mq.put(e); return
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

    def hook_o3d():                              # O3D: Open3D has no window here, so draw into the interactive 3D plot
        import open3d as o3d
        import numpy as np
        vis = o3d.visualization
        _RealVis = vis.Visualizer                  # the real Open3D window class, kept for the real renderer
        MAXP, MAXF = 12000, 6000

        def _arr(x):
            try: return np.asarray(x, dtype=float)
            except Exception: return np.zeros((0, 3))

        def _m(p):                               # Open3D is y-up, matplotlib is z-up
            p = _arr(p).reshape(-1, 3)
            return np.column_stack([p[:, 0], -p[:, 2], p[:, 1]])

        def _norm(geoms):
            if geoms is None: return []
            if not isinstance(geoms, (list, tuple)): geoms = [geoms]
            out = []
            for g in geoms:
                if isinstance(g, dict): g = g.get("geometry")
                if g is not None and hasattr(g, "to_legacy"):
                    try: g = g.to_legacy()
                    except Exception: pass
                if g is not None: out.append(g)
            return out

        def _build(geoms, title):
            import matplotlib.pyplot as plt          # also switches on PyOut's interactive plots
            from mpl_toolkits.mplot3d.art3d import Poly3DCollection, Line3DCollection
            fig = plt.figure(figsize=(6.4, 6.4), facecolor="white")
            ax = fig.add_subplot(projection="3d")
            allp = []
            for g in _norm(geoms):
                nm = type(g).__name__
                try:
                    if "BoundingBox" in nm:
                        L = o3d.geometry.LineSet
                        g = L.create_from_oriented_bounding_box(g) if nm.startswith("Oriented") else L.create_from_axis_aligned_bounding_box(g)
                        nm = "LineSet"
                    if nm == "PointCloud":
                        p = _m(g.points)
                        if len(p) == 0: continue
                        c = _arr(g.colors) if g.has_colors() else None
                        if len(p) > MAXP:
                            i = np.linspace(0, len(p) - 1, MAXP).astype(int)
                            print("[pyout] drew %d of %d points to stay smooth" % (MAXP, len(p)), flush=True)
                            p = p[i]; c = c[i] if c is not None else None
                        ax.scatter(p[:, 0], p[:, 1], p[:, 2], s=2.0, c=c if c is not None else "#555555", depthshade=False, linewidths=0)
                        allp.append(p)
                    elif nm == "TriangleMesh":
                        v, t = _m(g.vertices), np.asarray(g.triangles, dtype=int).reshape(-1, 3)
                        if len(v) == 0: continue
                        if len(t) == 0:
                            ax.scatter(v[:, 0], v[:, 1], v[:, 2], s=2.0, c="#555555", depthshade=False, linewidths=0); allp.append(v); continue
                        if len(t) > MAXF:
                            print("[pyout] drew %d of %d triangles to stay smooth" % (MAXF, len(t)), flush=True)
                            t = t[np.linspace(0, len(t) - 1, MAXF).astype(int)]
                        tri = v[t]
                        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]); n /= (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
                        light = np.array([-0.3, -0.8, 0.5]); light /= np.linalg.norm(light)
                        k = (0.4 + 0.6 * np.abs(n @ light))[:, None]
                        if g.has_vertex_colors(): base = _arr(g.vertex_colors)[t].mean(axis=1)
                        else: base = np.tile([0.78, 0.78, 0.82], (len(t), 1))
                        pc = Poly3DCollection(tri, facecolors=np.clip(base * k, 0, 1), edgecolor="none", linewidths=0)
                        ax.add_collection3d(pc); allp.append(v)
                    elif nm == "LineSet":
                        p, ln = _m(g.points), np.asarray(g.lines, dtype=int).reshape(-1, 2)
                        if len(ln) == 0: continue
                        c = _arr(g.colors) if g.has_colors() else "#333333"
                        ax.add_collection3d(Line3DCollection(p[ln], colors=c, linewidths=1.2)); allp.append(p)
                    else:
                        print("[pyout] cannot draw a %s here yet" % nm, flush=True)
                except Exception as ex:
                    print("[pyout] could not draw %s: %s" % (nm, ex), flush=True)
            if allp:
                P = np.vstack(allp); lo, hi = P.min(0), P.max(0)
                c, r = (lo + hi) / 2, max(float((hi - lo).max()) / 2, 1e-6) * 1.05
                ax.set_xlim(c[0] - r, c[0] + r); ax.set_ylim(c[1] - r, c[1] + r); ax.set_zlim(c[2] - r, c[2] + r)
            ax.set_box_aspect((1, 1, 1)); ax._pybox = (1, 1, 1)
            ax.view_init(elev=12, azim=-90)
            ax.set_axis_off()
            fig.suptitle(str(title), fontsize=11)
            return fig

        def _draw_simple(geoms, title="Open3D"):  # the look-alike viewer (matplotlib)
            _build(geoms, title)
            import matplotlib.pyplot as plt
            plt.show()

        # ---- the REAL Open3D renderer: a virtual screen (Xvfb) + software OpenGL, pictures sent to the app
        o3s = {"xvfb": None, "ok": None, "why": ""}
        APT = "apt install -y xvfb libgl1 libgl1-mesa-dri libglx-mesa0 libegl1 libx11-6 libxi6 libxrandr2 libxinerama1 libxcursor1 libgomp1"

        def _xvfb():
            if os.environ.get("DISPLAY") and o3s["xvfb"] is None: return True
            if o3s["xvfb"] is not None and o3s["xvfb"].poll() is None: return True
            exe = shutil.which("Xvfb")
            if not exe: o3s["why"] = "Xvfb is not installed"; return False
            try:
                o3s["xvfb"] = subprocess.Popen([exe, ":77", "-screen", "0", "1280x1280x24", "-nolisten", "tcp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as ex:
                o3s["why"] = "could not start Xvfb: %s" % ex; return False
            for _ in range(40):
                if os.path.exists("/tmp/.X11-unix/X77"): break
                time.sleep(0.1)
            os.environ["DISPLAY"] = ":77"
            import atexit; atexit.register(lambda: o3s["xvfb"] and o3s["xvfb"].poll() is None and o3s["xvfb"].terminate())
            return True

        def _real_ok():
            if os.environ.get("PYOUT_O3D") == "simple": o3s["why"] = "PYOUT_O3D=simple"; return False
            if o3s["ok"] is not None: return o3s["ok"]
            os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
            os.environ.setdefault("GALLIUM_DRIVER", "llvmpipe")
            if not (os.environ.get("XDG_RUNTIME_DIR") and os.path.isdir(os.environ["XDG_RUNTIME_DIR"])):
                try:                            # the graphics libraries want this folder; Termux has none
                    xd = "/tmp/pyout-runtime-%d" % os.getuid(); os.makedirs(xd, exist_ok=True); os.chmod(xd, 0o700)
                    os.environ["XDG_RUNTIME_DIR"] = xd
                except Exception:
                    pass
            flag = os.path.join(HOME, "o3d2.ok")
            try:
                age = time.time() - os.path.getmtime(flag); txt = open(flag).read().strip()
                if txt == "ok" and _xvfb(): o3s["ok"] = True; return True
                if txt.startswith("fail") and age < 120: o3s["ok"] = False; o3s["why"] = txt[5:]; return False
            except OSError:
                pass
            print("[pyout] starting the Open3D renderer (the first time takes a few seconds)...", flush=True)
            ok = _xvfb()
            if ok:
                code = ("import numpy as np, open3d as o3d\n"
                        "v = o3d.visualization.Visualizer()\n"
                        "assert v.create_window(width=64, height=64, visible=True), 'create_window failed (no OpenGL?)'\n"
                        "p = o3d.geometry.PointCloud(); p.points = o3d.utility.Vector3dVector(np.random.rand(10, 3)); v.add_geometry(p)\n"
                        "for _ in range(3): v.poll_events(); v.update_renderer()\n"
                        "im = np.asarray(v.capture_screen_float_buffer(True))\n"
                        "assert im.shape[0] > 0 and im.max() > 0.01, 'Open3D gave a black picture'\n"
                        "v.destroy_window(); print('PROBE_OK')\n")
                try:
                    r = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60, text=True)
                    ok = "PROBE_OK" in r.stdout
                    if not ok:
                        lines = [l.strip() for l in (r.stderr + r.stdout).strip().splitlines() if l.strip()]
                        o3s["why"] = (" | ".join(lines[-3:]) if lines else "the renderer test crashed (code %s)" % r.returncode)[:400]
                except Exception as ex:
                    ok = False; o3s["why"] = "renderer test failed: %s" % ex
            o3s["ok"] = ok
            try: open(flag, "w").write("ok" if ok else "fail " + o3s["why"])
            except OSError: pass
            return ok

        def _real_draw(geoms, title):
            import numpy as np
            gl = _norm(geoms)
            for g in gl:                        # meshes need normals to look 3D
                try:
                    if type(g).__name__ == "TriangleMesh" and not g.has_vertex_normals(): g.compute_vertex_normals()
                except Exception: pass
            W, H = 720, 800
            v = _RealVis()
            if not v.create_window(window_name=str(title), width=W, height=H, left=0, top=0, visible=True):
                raise RuntimeError("could not open the Open3D window")
            for g in gl: v.add_geometry(g)
            ro, vc = v.get_render_option(), v.get_view_control()
            try: ro.background_color = np.asarray([1.0, 1.0, 1.0])
            except Exception: pass
            ctr = []
            for g in gl:
                try: ctr.append(np.asarray(g.get_axis_aligned_bounding_box().get_center(), float))
                except Exception: pass
            center = np.mean(ctr, axis=0) if ctr else np.zeros(3)
            for _ in range(4): v.poll_events(); v.update_renderer()

            def grab(): 
                v.poll_events(); v.update_renderer()
                im = np.asarray(v.capture_screen_float_buffer(True))   # True = render first (False gives a black picture here)
                if float(im.max()) <= 0.001: raise RuntimeError("Open3D gave a black picture")
                arr = np.ascontiguousarray((np.clip(im, 0, 1) * 255).astype(np.uint8))
                for attempt in (0, 1):
                    try:
                        publish_array(arr); break
                    except OSError:
                        if attempt: raise
                        time.sleep(0.05)
                try:                            # the browser shows a picture once the next one starts, so send it twice
                    b = open(FRAME, "rb").read(); time.sleep(0.05); publish(b)
                except Exception: pass

            def zoom(sc, dx, dy):
                if dx or dy: vc.translate(dx, dy)
                p = vc.convert_to_pinhole_camera_parameters()
                E = np.array(p.extrinsic, float)
                d = float((E[:3, :3] @ center + E[:3, 3])[2])        # how far the scene is in front of the camera
                if d > 1e-6:
                    E[2, 3] -= d - d / sc                              # move the camera toward / away from the scene
                    p.extrinsic = E
                    vc.convert_from_pinhole_camera_parameters(p, True)

            stack, idx = [vc.convert_to_pinhole_camera_parameters()], 0
            def commit():
                nonlocal idx
                del stack[idx + 1:]; stack.append(vc.convert_to_pinhole_camera_parameters()); idx = len(stack) - 1
            def setview(i): vc.convert_from_pinhole_camera_parameters(stack[i], True)

            while True:                         # drop old gestures
                try: mq.get_nowait()
                except _queue.Empty: break
            open(MPLWANT, "w").close()
            mode, last, pend, axes_on, dirty = "pan", None, False, False, True
            try:
                while True:
                    if dirty: grab(); dirty = False
                    try: first = mq.get(timeout=0.25)
                    except _queue.Empty: continue
                    batch = [first]
                    while True:
                        try: batch.append(mq.get_nowait())
                        except _queue.Empty: break
                    ev = []
                    for e in batch:
                        if ev and e.get("a") == "move" and ev[-1].get("a") == "move":
                            ev[-1] = {"a": "move", "x": e["x"], "y": e["y"], "px": ev[-1].get("px", ev[-1]["x"]), "py": ev[-1].get("py", ev[-1]["y"])}
                        elif ev and e.get("a") == "pinch" and ev[-1].get("a") == "pinch":
                            p = ev[-1]; ev[-1] = {"a": "pinch", "x0": p["x0"], "y0": p["y0"], "x1": e["x1"], "y1": e["y1"], "s": p["s"] * e["s"]}
                        else: ev.append(e)
                    for e in ev:
                        act = e.get("a")
                        try:
                            if act == "down": last = (float(e["x"]), float(e["y"]))
                            elif act == "move" and last:
                                x, y = float(e["x"]), float(e["y"]); dx, dy = x - last[0], y - last[1]; last = (x, y)
                                if mode == "zoom": vc.translate(dx, dy)          # the magnifier button moves the view
                                elif mode == "pan": vc.rotate(dx * 0.8, dy * 0.8)  # the cross button rotates it
                                dirty = True; pend = True
                            elif act in ("up", "cancel"):
                                last = None
                                if pend: commit(); pend = False
                            elif act == "pinch":
                                sc = max(0.2, min(5.0, float(e["s"])))
                                zoom(sc, float(e["x1"]) - float(e["x0"]), float(e["y1"]) - float(e["y0"])); dirty = True; pend = True
                            elif act == "pinchend":
                                if pend: commit(); pend = False
                            elif act == "home":
                                v.reset_view_point(True); commit(); dirty = True
                            elif act == "back": idx = max(0, idx - 1); setview(idx); dirty = True
                            elif act == "fwd": idx = min(len(stack) - 1, idx + 1); setview(idx); dirty = True
                            elif act == "mode": mode = e.get("m", "none")
                            elif act == "grid":
                                axes_on = not axes_on; ro.show_coordinate_frame = axes_on; dirty = True
                            elif act == "save":
                                fn = "pyout_open3d_%s.png" % time.strftime("%Y%m%d_%H%M%S")
                                for d in ("/sdcard/Download", os.path.expanduser("~/storage/downloads"), os.getcwd()):
                                    if os.path.isdir(d) and os.access(d, os.W_OK):
                                        v.capture_screen_image(os.path.join(d, fn), True); print("[saved: %s]" % os.path.join(d, fn), flush=True)
                                        try: _areq("toast", "Saved " + fn)
                                        except Exception: pass
                                        break
                            elif act == "close": return
                        except Exception as ex:
                            print("[open3d gesture error: %s]" % ex, flush=True)
            finally:
                try: os.remove(MPLWANT)
                except Exception: pass
                try: v.destroy_window()
                except Exception: pass

        def _draw(geoms, title="Open3D"):
            if _real_ok():
                try:
                    _real_draw(geoms, title); return
                except Exception as ex:
                    o3s["why"] = str(ex)[:300]; o3s["ok"] = False
                    try: os.remove(MPLWANT)
                    except OSError: pass
            if not o3s.get("said"):
                o3s["said"] = True
                hint = "" if "black picture" in o3s["why"] else "\n[pyout] To switch the real renderer on, run once in Ubuntu:\n[pyout]   " + APT
                print("[pyout] real Open3D drawing is not available (%s). Using the simple viewer.%s" % (o3s["why"], hint), flush=True)
            _draw_simple(geoms, title)

        def draw_geometries(geometry_list=None, window_name="Open3D", *a, **k): _draw(geometry_list, window_name)
        def draw(geometry=None, title="Open3D", *a, **k): _draw(geometry, title)

        class _Dummy:
            def __getattr__(self, n): return lambda *a, **k: None

        class _Vis:                              # a stand-in for o3d.visualization.Visualizer
            def __init__(self, *a, **k): self.g, self.title, self.ro, self.done = [], "Open3D", _Dummy(), False
            def create_window(self, window_name="Open3D", *a, **k): self.title = window_name; return True
            def add_geometry(self, g, *a, **k): self.g.append(g); return True
            def remove_geometry(self, g, *a, **k):
                try: self.g.remove(g)
                except ValueError: pass
                return True
            def clear_geometries(self): self.g = []; return True
            def update_geometry(self, g): return True
            def update_renderer(self): return True
            def poll_events(self):               # first call shows the window until you tap X, then the "window" is closed
                if not self.done: self.done = True; _draw(self.g, self.title)
                return False
            def run(self):
                if not self.done: self.done = True; _draw(self.g, self.title)
            def destroy_window(self): pass
            def close(self): pass
            def get_render_option(self): return self.ro
            def get_view_control(self): return _Dummy()
            def register_key_callback(self, *a, **k): pass
            def capture_screen_image(self, filename, do_render=False):
                fig = _build(self.g, self.title); fig.savefig(filename, dpi=120)
                import matplotlib.pyplot as plt; plt.close(fig); return True

        vis.draw_geometries, vis.draw, vis.Visualizer = draw_geometries, draw, _Vis
        vis.draw_geometries_with_editing = draw_geometries
        vis.draw_geometries_with_key_callbacks = lambda geometry_list, key_to_callback=None, window_name="Open3D", *a, **k: _draw(geometry_list, window_name)
        vis.draw_geometries_with_animation_callback = lambda geometry_list, callback=None, window_name="Open3D", *a, **k: _draw(geometry_list, window_name)
        vis.draw_geometries_with_vertex_selection = draw_geometries
        vis.VisualizerWithEditing = vis.VisualizerWithKeyCallback = vis.VisualizerWithVertexSelection = _Vis

    # import hooks lazily: patch each library right after the script imports it
    import builtins
    real_import = builtins.__import__
    hooked = set()
    table = {"pygame": hook_pygame, "matplotlib.pyplot": hook_mpl, "cv2": hook_cv2, "open3d": hook_o3d, "turtle": hook_turtle, "tkinter": hook_tk}
    table.update({_n: _hook_qt(_n) for _n in ("PySide6.QtWidgets", "PySide2.QtWidgets", "PyQt5.QtWidgets", "PyQt6.QtWidgets")})
    if mplwin: table.pop("matplotlib.pyplot", None)        # MPLWIN: let matplotlib open its own window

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

    # ---------------- plyer.gps through Termux:API (termux-location)
    def _termux_loc(provider="network", timeout=12.0):
        import json as _j
        exe = shutil.which("termux-location")
        if not exe and os.path.exists("/data/data/com.termux/files/usr/bin/termux-location"):
            exe = "/data/data/com.termux/files/usr/bin/termux-location"
        if exe:
            try:
                r = subprocess.run([exe, "-p", provider], capture_output=True, timeout=timeout)
                if r.returncode == 0 and r.stdout.strip(): return _j.loads(r.stdout)
            except Exception:
                pass
        req, rep = os.path.join(HOME, "loc.req"), os.path.join(HOME, "loc.json")   # ask the helper running in Termux
        try: os.remove(rep)
        except OSError: pass
        os.makedirs(HOME, exist_ok=True)
        open(req, "w").write(provider)
        end = time.time() + timeout
        while time.time() < end:
            if os.path.exists(rep):
                try:
                    v = _j.load(open(rep)); os.remove(rep); return v
                except Exception:
                    pass
            time.sleep(0.25)
        try: os.remove(req)
        except OSError: pass
        return None

    class _GPS:
        def __init__(self):
            self.cb_loc = self.cb_stat = None
            self.run, self.gen, self.provider = False, 0, "network"
        def configure(self, on_location=None, on_status=None):
            self.cb_loc, self.cb_stat = on_location, on_status
        def _call(self, f, *a, **k):
            if not f: return
            try: f(*a, **k)
            except Exception:
                import traceback; traceback.print_exc()
        def start(self, minTime=1000, minDistance=0):
            if self.run: return
            self.run = True; self.gen += 1; g = self.gen
            def loop():
                told = False
                while self.run and self.gen == g:
                    d = _termux_loc(self.provider)
                    if not (self.run and self.gen == g): break
                    if d and "latitude" in d:
                        if not told:
                            told = True; self._call(self.cb_stat, "provider-enabled", self.provider)
                        self._call(self.cb_loc, lat=d["latitude"], lon=d["longitude"], speed=d.get("speed", 0.0),
                                   bearing=d.get("bearing", 0.0), altitude=d.get("altitude", 0.0), accuracy=d.get("accuracy", 0.0))
                    else:
                        told = False
                        self._call(self.cb_stat, "provider-disabled", "no location yet: is ~/pyout_speak.sh running, and is Termux:API allowed to use location?")
                    time.sleep(max(1.0, float(minTime) / 1000.0))
            threading.Thread(target=loop, daemon=True).start()
        def stop(self):
            self.run = False
    _plmod = _types.ModuleType("plyer")
    _plmod.gps = _GPS()
    sys.modules["plyer"] = _plmod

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
        self.xvfb, self.gui, self.warned, self.ext = None, False, set(), ""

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
        for _f in (WANT, CAMFILE, MICWANT, MPLWANT):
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
        _src = open(path, errors="ignore").read()
        self.glw = bool(re.search(r"^\s*(?:import|from)\s+(?:PySide[0-9]\.Qt(?:3D|OpenGL|Quick3D)|kivy|pyglet|arcade|pyray|raylib|ursina|panda3d|direct\.|moderngl|glfw|vispy)", _src, re.M)) or bool(re.search(r"visualization\.gui|import\s+open3d\.visualization\.gui|\bgui\.Application\b|O3DVisualizer|OffscreenRenderer", _src))  # GLWINDOW (+ O3DGUI: Open3D's own GUI app needs a real window)
        self.gui = self.glw or bool(re.search(r"\b[Tt]kinter\b|\bturtle\b|\bPySide[0-9]\b|\bPyQt[0-9]\b|\bqtpy\b", _src))  # PYQT
        _h3 = " ".join(l.strip().lower() for l in _src.splitlines()[:3])
        self.mplwin = bool(re.search(r"^\s*(?:import|from)\s+matplotlib", _src, re.M)) and ("pyout: desktop-plot" in _h3 or (desk_mode() and DESK.running()))
        if self.mplwin: self.gui = True                   # MPLWIN: matplotlib opens a real window
        self.ext = (os.environ.get("PYOUT_DISPLAY", "").strip() or (Desktop.DISP if DESK.running() else "")) if self.gui else ""        # EXTDISPLAY
        if self.gui:
            if self.mplwin:
                env["PYOUT_MPLWIN"] = "1"
                self.say("[pyout] matplotlib opens a real window (zoom / pan with its toolbar). Close the window or press Stop when you are done.\n")
            if self.ext:                                  # use a real X display such as the Termux:X11 app
                env["DISPLAY"] = self.ext
                self.say("[pyout] display %s: the window opens on the Desktop tab (or the Termux:X11 app), open it to see it.\n" % self.ext)
            else:
                if not self.ensure_x():
                    return False
                env["DISPLAY"] = ":99"
            if self.glw:                                  # GLWINDOW: software OpenGL on the virtual screen
                env["LIBGL_ALWAYS_SOFTWARE"] = "1"; env["GALLIUM_DRIVER"] = "llvmpipe"
                try:
                    xd = "/tmp/pyout-runtime-%d" % os.getuid(); os.makedirs(xd, exist_ok=True); os.chmod(xd, 0o700)
                    env.setdefault("XDG_RUNTIME_DIR", xd)
                except Exception:
                    pass
                self.say("[pyout] window mode: this script opens its own window, shown here with software OpenGL (no GPU, so keep scenes simple).\n")
                if re.search(r"visualization\.gui|\bgui\.Application\b|O3DVisualizer|OffscreenRenderer", _src):
                    self.say("[pyout] this uses the Open3D GUI app. It needs Vulkan (software) and is heavy: it may fail on a phone. If it does, try o3d.visualization.draw() or draw_geometries() instead.\n")
                if re.search(r"^\s*(?:import|from)\s+kivy", _src, re.M):      # KIVYENV: calmer log, fewer frames
                    env.setdefault("KIVY_NO_FILELOG", "1"); env.setdefault("KIVY_NO_ARGS", "1")
                    env.setdefault("KCFG_KIVY_LOG_LEVEL", "warning"); env.setdefault("KCFG_GRAPHICS_MAXFPS", "30")
                    env.setdefault("KCFG_GRAPHICS_MIN_STATE_TIME", "0.2")      # a pressed button stays visibly pressed (a VNC tap is very short)
            env["QT_QPA_PLATFORM"] = "xcb"; env["QT_X11_NO_MITSHM"] = "1"; env["QT_QUICK_BACKEND"] = "software"
            if self.glw and re.search(r"Qt3D|QtOpenGL|QOpenGL|QtQuick3D", _src):
                env["QT_XCB_GL_INTEGRATION"] = "xcb_glx"; env.pop("QT_QUICK_BACKEND", None)   # Qt3D needs real (software) OpenGL
            else:
                env["QT_XCB_GL_INTEGRATION"] = "none"
        self.proc = subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), "child", path], cwd=os.path.dirname(path),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, env=env)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        if self.gui and not self.ext:
            threading.Thread(target=self._grab, args=(self.proc,), daemon=True).start()
        return True

    def _wm(self):
        """openbox on the virtual screen: every window fills the screen, like Pydroid (tkinter, turtle, Qt...)."""
        try:
            w = getattr(self, "wmproc", None)
            if w is not None and w.poll() is None: return
            exe = shutil.which("openbox")
            if not exe: return
            cf = os.path.join(HOME, "openbox-full.xml")
            open(cf, "w").write('<?xml version="1.0"?><openbox_config xmlns="http://openbox.org/3.4/rc"><applications><application class="*"><decor>no</decor><maximized>yes</maximized></application></applications></openbox_config>')
            e = dict(os.environ); e["DISPLAY"] = ":99"
            self.wmproc = subprocess.Popen([exe, "--config-file", cf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=e)
            time.sleep(0.4)
        except Exception:
            pass

    def ensure_x(self):
        want = "800x600" if getattr(self, "glw", False) else "540x960"      # GLWINDOW
        if self.xvfb and self.xvfb.poll() is None:
            if getattr(self, "xsize", want) == want:
                self._wm()
                return True
            try:
                if getattr(self, "wmproc", None): self.wmproc.terminate()
            except Exception: pass
            try: self.xvfb.terminate(); self.xvfb.wait(3)
            except Exception: pass
            for f in ("/tmp/.X99-lock", "/tmp/.X11-unix/X99"):
                try: os.remove(f)
                except Exception: pass
        self.xsize = want
        exe = shutil.which("Xvfb")
        if not exe:
            self.say("[pyout] tkinter scripts need a virtual screen. Run once:\n   apt install -y xvfb xdotool python3-tk\n")
            return False
        for attempt in (0, 1):                       # PYX2
            dpi = [] if (attempt or getattr(self, "glw", False)) else ["-dpi", "160"]      # tkinter text as big as in Pydroid
            self.xvfb = subprocess.Popen([exe, ":99", "-screen", "0", want + "x24", "-nolisten", "tcp"] + dpi,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            time.sleep(1.0)
            if self.xvfb.poll() is None or self._x_ok():      # ours is running, or another one already serves :99
                self._wm()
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
        if p is None: return                       # the script was stopped before the grabber started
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
                    tmp = "%s.%d.%d.tmp" % (FRAME, os.getpid(), threading.get_ident())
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
        elif t == "text":
            cmd = ["type", "--clearmodifiers", "--delay", "1", "--", str(e.get("text", ""))[:200]]
        elif t == "key" and str(e.get("key")) in ("BackSpace", "Return", "Tab", "Escape", "Left", "Right", "Up", "Down", "Delete", "Home", "End"):
            cmd = ["key", "--clearmodifiers", str(e["key"])]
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


PIP = {"log": [], "lock": threading.Lock(), "busy": False, "prog": None, "hist": [], "pname": ""}
_PKG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*(\[[A-Za-z0-9_,\-]+\])?(([=<>!~]=?|===)[A-Za-z0-9_.*+!]+)?$")
def backup_file(path, new_code):
    """Before Run overwrites a file, keep the old version in ~/.pyout/backups (newest 15 per file)."""
    try:
        if not os.path.exists(path): return
        old = open(path).read()
        if old == new_code or not old.strip(): return
        bdir = os.path.join(os.path.expanduser("~"), ".pyout", "backups"); os.makedirs(bdir, exist_ok=True)
        base = os.path.basename(path)[:-3]
        open(os.path.join(bdir, "%s.%s.py" % (base, time.strftime("%Y%m%d-%H%M%S"))), "w").write(old)
        mine = sorted(x for x in os.listdir(bdir) if x.startswith(base + ".") and x.endswith(".py") and x[len(base) + 1:len(base) + 9].isdigit())
        for x in mine[:-15]: os.remove(os.path.join(bdir, x))
    except Exception:
        pass

HOME_SAMPLES = [('01_basics.py', 'Python basics', 'Start here! print, input, if / elif / else, for, while, def and lists, one small step at a time.', '# 1. PYTHON BASICS: print, input, if, for, while, def, list\nprint("Hello, PyOut!")                      # print() shows text\n\nname = input("Your name? ")                 # input() asks you a question\nage = int(input("Your age? "))              # int() turns text into a number\nprint("Hi", name, "- next year you will be", age + 1)\n\nif age >= 18:                               # if / elif / else = choices\n    print("adult")\nelif age >= 13:\n    print("teen")\nelse:\n    print("kid")\n\nfor i in range(1, 6):                       # for = repeat a fixed number of times\n    print("for loop:", i)\n\nn = 3\nwhile n > 0:                                # while = repeat until the test is False\n    print("countdown", n)\n    n = n - 1\n\ndef square(x):                              # def = make your own function\n    return x * x                            # return = give the answer back\n\nprint("square of 7 is", square(7))\n\nfruits = ["apple", "banana", "mango"]       # a list holds many things\nfruits.append("kiwi")                       # add one more\nfor f in fruits:\n    print(f)\nprint("I have", len(fruits), "fruits")\n'), ('02_tkinter.py', 'tkinter window', 'Make a real window with a label and buttons. Tap +1 and the number goes up.', '# 2. TKINTER: a window with buttons and labels\nimport tkinter as tk\n\nroot = tk.Tk()\nroot.title("Counter")\nroot.geometry("400x500")\nroot.configure(bg="#1e1e2e")\n\ncount = tk.IntVar(value=0)                  # a number the window can show\n\ndef add():\n    count.set(count.get() + 1)\n\ndef reset():\n    count.set(0)\n\ntk.Label(root, text="Tap the button!", font=("Arial", 22),\n         bg="#1e1e2e", fg="white").pack(pady=25)\ntk.Label(root, textvariable=count, font=("Arial", 70),\n         bg="#1e1e2e", fg="#ffcc00").pack(pady=10)\ntk.Button(root, text="+1", font=("Arial", 28), width=8, command=add).pack(pady=15)\ntk.Button(root, text="Reset", font=("Arial", 20), command=reset).pack()\n\nroot.mainloop()                             # keeps the window open\n'), ('03_pygame.py', 'pygame bouncing balls', 'A tiny game screen. Tap anywhere to add a new bouncing ball.', '# 3. PYGAME: tap the screen to add bouncing balls\nimport pygame, random\n\npygame.init()\nscreen = pygame.display.set_mode((540, 960))\nclock = pygame.time.Clock()\nfont = pygame.font.Font(None, 48)\n\nballs = []                                   # each ball: [x, y, speed_x, speed_y, color]\n\ndef add_ball(x, y):\n    color = (random.randint(80, 255), random.randint(80, 255), random.randint(80, 255))\n    balls.append([x, y, random.choice([-6, -4, 4, 6]), random.choice([-6, -4, 4, 6]), color])\n\nadd_ball(270, 300)\n\nwhile True:\n    for e in pygame.event.get():\n        if e.type == pygame.MOUSEBUTTONDOWN:  # a tap\n            add_ball(*e.pos)\n\n    screen.fill((15, 15, 35))\n    for b in balls:\n        b[0] += b[2]\n        b[1] += b[3]\n        if b[0] < 20 or b[0] > 520:           # bounce off the sides\n            b[2] = -b[2]\n        if b[1] < 20 or b[1] > 940:           # bounce off top and bottom\n            b[3] = -b[3]\n        pygame.draw.circle(screen, b[4], (int(b[0]), int(b[1])), 20)\n\n    text = font.render("balls: " + str(len(balls)) + "  (tap to add)", True, (255, 255, 255))\n    screen.blit(text, (20, 20))\n    pygame.display.flip()\n    clock.tick(60)                            # 60 frames per second\n'), ('04_time_random_sys_os.py', 'time, random, sys, os', 'Four helpers in one file: the clock and waiting, dice and shuffling, info about Python, and files and folders.', '# 4. TIME, RANDOM, SYS, OS: four small helpers in one file\nimport time, random, sys, os\n\nprint("=== time ===")\nprint("now:", time.strftime("%Y-%m-%d %H:%M:%S"))\nstart = time.time()\ntime.sleep(1)                                # wait 1 second\nprint("I waited", round(time.time() - start, 2), "seconds")\n\nprint()\nprint("=== random ===")\nprint("dice:", random.randint(1, 6))         # whole number from 1 to 6\nprint("pick:", random.choice(["andy", "lean", "farid", "ghassan"]))\ncards = [1, 2, 3, 4, 5]\nrandom.shuffle(cards)                        # mix the list\nprint("shuffled:", cards)\nprint("0 to 1:", round(random.random(), 3))\n\nprint()\nprint("=== sys ===")\nprint("python:", sys.version.split()[0])\nprint("system:", sys.platform)\nprint("arguments:", sys.argv)\n\nprint()\nprint("=== os ===")\nprint("I am working in:", os.getcwd())\nprint("files here:", os.listdir(".")[:8])\nprint("does hello.py exist?", os.path.exists("hello.py"))\nprint("join a path:", os.path.join("folder", "file.txt"))\n'), ('05_math.py', 'math', 'Square roots, pi, rounding, circles, sin and cos, and more.', '# 5. MATH: numbers and shapes\nimport math\n\nprint("pi =", math.pi)\nprint("square root of 144 =", math.sqrt(144))\nprint("2 to the power 10 =", math.pow(2, 10))\nprint("round up 4.2 =", math.ceil(4.2))        # ceiling\nprint("round down 4.8 =", math.floor(4.8))     # floor\nprint("factorial of 5 =", math.factorial(5))   # 5*4*3*2*1\nprint("biggest common divisor of 12 and 18 =", math.gcd(12, 18))\n\nr = 7\nprint()\nprint("circle with radius", r)\nprint("  area =", round(math.pi * r ** 2, 2))\nprint("  edge length =", round(2 * math.pi * r, 2))\n\nprint()\nprint("sin and cos use RADIANS:")\nfor deg in (0, 30, 45, 90):\n    rad = math.radians(deg)                    # degrees -> radians\n    print(deg, "degrees  sin =", round(math.sin(rad), 3), " cos =", round(math.cos(rad), 3))\n\nprint()\nprint("triangle sides 3 and 4, long side =", math.hypot(3, 4))\nprint("log10 of 1000 =", math.log10(1000))\n'), ('06_numpy.py', 'numpy', 'Arrays: do math on many numbers at once, filter them, make tables and random numbers.', '# 6. NUMPY: fast lists of numbers (arrays)\nimport numpy as np\n\na = np.array([3, 5, 4, 8, 10])\nprint("array:", a)\nprint("sum:", a.sum(), " mean:", a.mean(), " biggest:", a.max(), " smallest:", a.min())\nprint("times 2:", a * 2)                       # works on every item at once\nprint("only bigger than 4:", a[a > 4])         # filter\nprint("first item:", a[0], " last item:", a[-1])\n\nprint()\nprint("numbers 0 to 9:", np.arange(10))\nprint("5 steps from 0 to 1:", np.linspace(0, 1, 5))\nprint("zeros:", np.zeros(4))\n\nprint()\ngrid = np.arange(1, 13).reshape(3, 4)          # a table of 3 rows, 4 columns\nprint(grid)\nprint("shape:", grid.shape)\nprint("row 1:", grid[1], " column 2:", grid[:, 2])\nprint("each row sum:", grid.sum(axis=1))\n\nprint()\ntable = np.arange(1, 6).reshape(-1, 1) * np.arange(1, 6)\nprint("multiplication table:")\nprint(table)\n\nprint()\nnp.random.seed(1)\nprint("random numbers:", np.random.randint(1, 100, 5))\n'), ('07_matplotlib.py', 'matplotlib', 'A bar chart with numbers on top and a sin/cos line chart, both on one page.', '# 7. MATPLOTLIB: draw charts\nimport numpy as np\nimport matplotlib.pyplot as plt\n\ndays = ["Mon", "Tue", "Wed", "Thu", "Fri"]\nscores = [3, 5, 4, 8, 10]\n\nplt.figure(figsize=(6, 8))\n\nplt.subplot(2, 1, 1)                           # top chart: bars\nplt.bar(days, scores, color="green", width=0.5)\nplt.title("My scores this week")\nfor i, s in enumerate(scores):\n    plt.text(i, s + 0.2, str(s), ha="center")  # number above each bar\n\nplt.subplot(2, 1, 2)                           # bottom chart: lines\nx = np.linspace(0, 10, 200)\nplt.plot(x, np.sin(x), label="sin", color="red")\nplt.plot(x, np.cos(x), label="cos", color="blue")\nplt.legend()\nplt.title("Waves")\nplt.grid(True)\n\nplt.tight_layout()\nplt.show()\n'), ('08_turtle.py', 'turtle', 'A robot pen draws a colorful ring of circles on a black screen.', '# 8. TURTLE: draw with a little robot pen\nimport turtle\n\nt = turtle.Turtle()\nt.speed(0)                                     # 0 = fastest\nt.hideturtle()\nturtle.bgcolor("black")\ncolors = ["red", "orange", "yellow", "green", "cyan", "magenta"]\n\nfor i in range(72):                            # 72 circles, each turned a bit\n    t.pencolor(colors[i % 6])\n    t.circle(80)\n    t.left(5)\n\nt.penup()\nt.goto(-80, -220)\nt.pencolor("white")\nt.write("PyOut + turtle", font=("Arial", 20, "bold"))\nturtle.done()\n'), ('09_opencv_camera.py', 'OpenCV camera', 'Use the phone camera and find the edges of everything you see. Allow the camera first.', '# 9. OPENCV: see through the phone camera\n# Allow the camera when PyOut asks. Stop with the red square.\nimport cv2\n\ncap = cv2.VideoCapture(0)                      # 0 = the phone camera\nprint("camera opened:", cap.isOpened())\n\nfor n in range(900):\n    ok, frame = cap.read()                     # take one picture\n    if not ok:\n        print("no picture - keep PyOut open and allow the camera")\n        break\n    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)   # black and white\n    edges = cv2.Canny(gray, 100, 200)                # find the edges\n    cv2.putText(edges, "frame " + str(n), (20, 40),\n                cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 2)\n    cv2.imshow("edges", edges)                 # show it in Output\n    cv2.waitKey(1)\n\ncap.release()\n'), ('10_microphone.py', 'sounddevice microphone', 'A live volume meter that listens to your mic. Allow the microphone first, then make noise.', '# 10. SOUNDDEVICE: hear the microphone (volume meter)\n# Allow the microphone when PyOut asks. Make noise!\nimport sounddevice as sd\nimport numpy as np\nimport math\n\nSR = 16000\n\ndef meter(indata, frames, time, status):\n    volume = float(np.sqrt(np.mean(indata ** 2)))       # how loud\n    db = 20 * math.log10(max(volume, 1e-6))            # decibels (relative)\n    bars = int(max(0, min(40, (db + 60) / 60 * 40)))   # -60 db .. 0 db -> 0..40\n    print("#" * bars + "." * (40 - bars), round(db), "dB")\n\nwith sd.InputStream(samplerate=SR, channels=1, blocksize=SR // 5, callback=meter):\n    sd.sleep(15000)                            # listen for 15 seconds\nprint("done")\n'), ('11_gps_location.py', 'GPS location', 'Shows your latitude and longitude, using the phone GPS. Needs the Termux:API app and the helper script (pyout_speak.sh).', '# GPS location (tkinter). Needs Termux:API, location permission,\n# and the helper ~/pyout_speak.sh running in a second Termux session.\nimport tkinter as tk\nfrom plyer import gps\n\nroot = tk.Tk()\nroot.title("GPS test")\nloc = tk.StringVar(value="")\nstatus = tk.StringVar(value="Tap Start to get GPS location updates")\ntk.Label(root, textvariable=loc, font=("Arial", 18), justify="left").pack(expand=True, fill="both")\ntk.Label(root, textvariable=status, font=("Arial", 14)).pack(fill="x")\n\ninbox = []                                   # callbacks run in another thread, so we pass the data through a list\n\ndef on_location(**kw):\n    inbox.append(("loc", "\\n".join("%s=%s" % kv for kv in kw.items())))\n\ndef on_status(stype, s):\n    inbox.append(("st", "type=%s\\n%s" % (stype, s)))\n\ngps.configure(on_location=on_location, on_status=on_status)\nrunning = [False]\n\ndef toggle():\n    running[0] = not running[0]\n    if running[0]:\n        gps.start(2000, 0)\n        btn.config(text="Stop")\n    else:\n        gps.stop()\n        btn.config(text="Start")\n\nbtn = tk.Button(root, text="Start", font=("Arial", 20), height=2, command=toggle)\nbtn.pack(fill="x")\n\ndef pump():\n    while inbox:\n        k, v = inbox.pop(0)\n        (loc if k == "loc" else status).set(v)\n    root.after(200, pump)\n\npump()\nroot.mainloop()\n'), ('12_walking_guide.py', 'Walking guide', 'The camera looks ahead and tells you by voice where it is safe to walk. Needs the depth model and the voice helper.', '# WALKING GUIDE: the phone camera looks ahead and TELLS you where it is safe to walk.\n# Camera -> MiDaS depth AI -> left / center / right danger -> voice ("obstacle ahead, move left").\n# Start with the phone at chest height, pointing forward. Stop with the red square.\nimport os, sys, time, threading, queue\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport cv2\nimport numpy as np\n\nD = "/root/drowsiness_lab/"\nMODEL = D + "midas_small.tflite"\nSOURCE = 0                 # 0 = live camera. Or a video path to test, e.g. "/sdcard/Movies/room_video.mp4"\nCALIBRATE_SECONDS = 4      # at the start, stand about 1 meter from a wall\nWARN_M, STOP_M = 1.6, 0.8  # "careful" and "stop" distances in meters (approximate!)\nSEEN_FRAMES = 3            # a danger must be seen this many frames in a row before we talk\nREPEAT_SECONDS = 4         # do not repeat the same sentence faster than this\nCLEAR_EVERY = 12           # say "path clear" at most this often (seconds)\nFAKE_DEPTH = os.environ.get("GUIDE_FAKE") == "1"   # only for testing without the AI model\n\n# ---------------- voice: runs in its own thread so the camera never waits for the speech ----------------\nimport pyttsx3\nsay_q = queue.Queue(maxsize=1)\ndef voice_loop():\n    eng = pyttsx3.init()\n    eng.setProperty("rate", 190)\n    while True:\n        text = say_q.get()\n        if text is None:\n            return\n        eng.say(text)\n        eng.runAndWait()\nthreading.Thread(target=voice_loop, daemon=True).start()\ndef speak(text):\n    try:\n        while True:                       # always keep only the NEWEST sentence\n            say_q.get_nowait()\n    except queue.Empty:\n        pass\n    say_q.put_nowait(text)\n    print("SAY:", text)\n\n# ---------------- depth AI ----------------\nMEAN = np.array([0.485, 0.456, 0.406], np.float32)\nSTD = np.array([0.229, 0.224, 0.225], np.float32)\nif FAKE_DEPTH:\n    def closeness(rgb):                   # test stub: a "wall" that slowly moves across the picture\n        h, w = rgb.shape[:2]\n        time.sleep(0.3)                   # pretend the AI is slow, like on a phone\n        c = np.full((h, w), 0.4, np.float32)\n        x0 = int((time.time() * 40) % w)\n        c[:, x0:x0 + w // 3] = 2.0\n        return c\nelse:\n    import tensorflow as tf\n    interp = tf.lite.Interpreter(model_path=MODEL)\n    interp.allocate_tensors()\n    inp, out = interp.get_input_details()[0], interp.get_output_details()[0]\n    def closeness(rgb):                   # MiDaS gives "closeness" (bigger = nearer), in its own units\n        x = ((cv2.resize(rgb, (256, 256)).astype(np.float32) / 255.0 - MEAN) / STD)[None]\n        interp.set_tensor(inp["index"], x)\n        interp.invoke()\n        d = np.squeeze(interp.get_tensor(out["index"])).astype(np.float32)\n        return cv2.resize(d, (rgb.shape[1], rgb.shape[0]))\n\ndef zone_values(c):\n    """closeness of the left / center / right part of the walking zone (middle band of the picture)."""\n    h, w = c.shape\n    band = c[int(h * 0.25):int(h * 0.70)]          # skip the floor right at your feet and the ceiling\n    parts = np.array_split(band, 3, axis=1)\n    return np.array([np.percentile(p, 85) for p in parts])   # the nearest stuff in each part\n\ndef decide(dist):\n    """dist = smoothed distance in meters for [left, center, right]. Returns (level, sentence)."""\n    L, C, R = dist\n    if min(L, C, R) < STOP_M and C < STOP_M and L < WARN_M and R < WARN_M:\n        return 3, "Stop. Blocked all around."\n    if C < STOP_M:\n        side = "left" if L > R else "right"\n        return 3, "Stop. Obstacle very close. Move %s." % side\n    if C < WARN_M:\n        if L > WARN_M and L >= R:\n            return 2, "Obstacle ahead. Move left."\n        if R > WARN_M:\n            return 2, "Obstacle ahead. Move right."\n        return 2, "Obstacle ahead. Slow down."\n    if L < STOP_M:\n        return 1, "Something close on your left."\n    if R < STOP_M:\n        return 1, "Something close on your right."\n    return 0, "Path clear."\n\n# ---------------- main loop ----------------\ndef small(img):\n    hh, ww = img.shape[:2]; k = 320.0 / max(hh, ww)\n    return cv2.resize(img, (int(ww * k), int(hh * k)))\n\ncap = cv2.VideoCapture(SOURCE)\nif not cap.isOpened():\n    print("Cannot open the camera / video:", SOURCE); sys.exit()\nprint("Walking Guide. Stand about 1 meter from a wall for the first", CALIBRATE_SECONDS, "seconds.")\nspeak("Walking guide ready. Stand one meter from a wall.")\n\n# The depth AI is slow, so it works in its own thread on the NEWEST picture.\n# The camera picture on screen stays smooth and live; the colors/boxes update whenever the AI finishes.\nbox = {"frame": None, "c": None, "z": None, "n": 0, "stop": False}\nlock = threading.Lock()\ndef depth_worker():\n    done = 0\n    while not box["stop"]:\n        with lock:\n            f = box["frame"]\n        if f is None or id(f) == done:\n            time.sleep(0.01); continue\n        done = id(f)\n        c = closeness(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))\n        z = zone_values(c)\n        with lock:\n            box["c"], box["z"], box["n"] = c, z, box["n"] + 1\nthreading.Thread(target=depth_worker, daemon=True).start()\n\nref_samples, REF = [], None\nt_start = time.time()\nsmooth, streak, last_level, seen_n = None, 0, 0, 0\nlast_said, last_time, last_clear = "", 0.0, 0.0\ntext, level = "", 0\nframes = 0\ncolors = {0: (0, 200, 0), 1: (0, 200, 255), 2: (0, 120, 255), 3: (0, 0, 255)}\ntry:\n    while True:\n        ok, frame = cap.read()\n        if not ok:\n            break\n        frames += 1\n        frame = small(frame)\n        with lock:\n            box["frame"] = frame\n            c, z, n = box["c"], box["z"], box["n"]\n        vis = frame.copy()\n        h, w = vis.shape[:2]\n\n        if n != seen_n and z is not None:             # the AI finished a new picture\n            seen_n = n\n            if REF is None:\n                ref_samples.append(float(z[1]))\n                if time.time() - t_start >= CALIBRATE_SECONDS and len(ref_samples) >= 3:\n                    REF = max(float(np.median(ref_samples)), 1e-3)\n                    print("Calibrated. 1 meter = closeness %.2f" % REF)\n                    speak("Calibrated. Start walking slowly.")\n            else:\n                dist = 1.0 / np.maximum(z / REF, 1e-3)    # rough meters (one camera = approximate)\n                smooth = dist if smooth is None else 0.6 * smooth + 0.4 * dist\n                level, text = decide(smooth)\n                now = time.time()\n                if level > 0:\n                    streak = streak + 1 if level == last_level else 1\n                    if streak >= SEEN_FRAMES and (text != last_said or now - last_time > REPEAT_SECONDS):\n                        speak(text); last_said, last_time = text, now\n                else:\n                    streak = 0\n                    if last_level > 0 and now - last_clear > 2:\n                        speak("Path clear."); last_said, last_time, last_clear = "Path clear.", now, now\n                    elif now - last_clear > CLEAR_EVERY and now - last_time > CLEAR_EVERY:\n                        speak("Path clear."); last_said, last_time, last_clear = "Path clear.", now, now\n                last_level = level\n\n        if REF is None:\n            left = CALIBRATE_SECONDS - (time.time() - t_start)\n            cv2.putText(vis, "Calibrating %.0fs" % max(left, 0), (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)\n        elif c is not None and smooth is not None:\n            cn = np.clip(c / (REF * 2.0), 0, 1)\n            if cn.shape[:2] != (h, w):\n                cn = cv2.resize(cn, (w, h))\n            heat = cv2.applyColorMap((cn * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)\n            vis = cv2.addWeighted(vis, 0.55, heat, 0.45, 0)\n            for i, name in enumerate(("L", "C", "R")):\n                x0, x1 = i * w // 3, (i + 1) * w // 3\n                col = colors[3 if smooth[i] < STOP_M else 2 if smooth[i] < WARN_M else 0]\n                cv2.rectangle(vis, (x0 + 2, int(h * 0.25)), (x1 - 2, int(h * 0.70)), col, 2)\n                cv2.putText(vis, "%s %.1fm" % (name, smooth[i]), (x0 + 6, int(h * 0.25) - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)\n            cv2.putText(vis, text, (10, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colors[level], 2)\n        cv2.imshow("walking guide", vis)\n        cv2.waitKey(1)\n        if SOURCE != 0:\n            time.sleep(0.03)                              # video test: play at about normal speed\nfinally:\n    box["stop"] = True\n    cap.release()\nprint("Walking Guide finished after", frames, "frames.")\n'), ('13_sign_trainer.py', 'Sign trainer', 'Teach the phone your own signs or hand shapes, then it reads them live and speaks the sentence.', '# SIGN TRAINER: teach the phone YOUR signs (letters or words, any sign language), then it reads them live.\n# 1) Collect: pick a name (A, HELLO, ...) and show the sign inside the box. It takes 60 photos.\n# 2) Test: checks how well it learned (hides 20% of the photos and guesses them).\n# 3) Live: shows the sign you make, builds words, and speaks the sentence.\n# Special names you can teach: NOTHING (teach it with NO hand in the box so it can say "no sign"), SPACE (adds a space), DELETE (removes the last letter), SPEAK (says the sentence).\nimport os, sys, time, json, glob, threading, queue\nimport numpy as np\nimport cv2\n\nD = "/root/drowsiness_lab/signs/"\nBOX = 0.60            # the hand box is this fraction of the picture height, in the middle\nPHOTOS = 60           # photos per sign\nHOLD_SECONDS = 1.0    # hold a sign steady this long to type it\nK = 5                 # nearest neighbours\nSIZE = 64\nos.makedirs(D, exist_ok=True)\n\n# ---------- voice (own thread, so the camera never waits) ----------\ntry:\n    import pyttsx3\nexcept Exception:\n    pyttsx3 = None\nsay_q = queue.Queue(maxsize=1)\ndef _voice():\n    eng = pyttsx3.init(); eng.setProperty("rate", 170)\n    while True:\n        t = say_q.get()\n        eng.say(t); eng.runAndWait()\nif pyttsx3:\n    threading.Thread(target=_voice, daemon=True).start()\ndef speak(t):\n    print("SAY:", t)\n    if not pyttsx3: return\n    try:\n        while True: say_q.get_nowait()\n    except queue.Empty:\n        pass\n    say_q.put_nowait(t)\n\n# ---------- features ----------\nhog = cv2.HOGDescriptor((SIZE, SIZE), (16, 16), (8, 8), (8, 8), 9)\ndef crop(frame):\n    h, w = frame.shape[:2]\n    s = int(min(h, w) * BOX)\n    x0, y0 = (w - s) // 2, (h - s) // 2\n    return frame[y0:y0 + s, x0:x0 + s], (x0, y0, s)\ndef feature(img):\n    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img\n    g = cv2.resize(g, (SIZE, SIZE))\n    g = cv2.createCLAHE(2.0, (4, 4)).apply(g)           # steadier in different light\n    return hog.compute(g).ravel().astype(np.float32)\ndef draw_box(frame, text, color=(0, 255, 255)):\n    _, (x0, y0, s) = crop(frame)\n    cv2.rectangle(frame, (x0, y0), (x0 + s, y0 + s), color, 2)\n    cv2.putText(frame, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)\n\ndef read(cap):\n    ok, f = cap.read()\n    if not ok: return None\n    h, w = f.shape[:2]; k = 480.0 / max(h, w)\n    return cv2.resize(f, (int(w * k), int(h * k)))\n\n# ---------- 1. collect ----------\ndef collect(cap):\n    name = input("Name of the sign (A, B, HELLO, SPACE ...): ").strip().upper().replace(" ", "_")\n    if not name: return\n    folder = os.path.join(D, name); os.makedirs(folder, exist_ok=True)\n    n0 = len(glob.glob(os.path.join(folder, "*.jpg")))\n    for c in (3, 2, 1):\n        t0 = time.time()\n        while time.time() - t0 < 1:\n            f = read(cap)\n            if f is None: print("camera error"); return\n            draw_box(f, "Get ready: %s in %d" % (name, c)); cv2.imshow("sign trainer", f); cv2.waitKey(1)\n    got, last = 0, 0.0\n    while got < PHOTOS:\n        f = read(cap)\n        if f is None: break\n        roi, _ = crop(f)\n        if time.time() - last > 0.2:\n            cv2.imwrite(os.path.join(folder, "%05d.jpg" % (n0 + got)), roi); got += 1; last = time.time()\n        draw_box(f, "%s  %d/%d  (move the hand a little)" % (name, got, PHOTOS), (0, 255, 0))\n        cv2.imshow("sign trainer", f); cv2.waitKey(1)\n    print("saved %d photos for %s (total %d)" % (got, name, n0 + got))\n\n# ---------- load / test ----------\ndef load():\n    X, y, names = [], [], []\n    for d in sorted(glob.glob(os.path.join(D, "*", ""))):\n        name = os.path.basename(os.path.dirname(d))\n        files = sorted(glob.glob(d + "*.jpg"))\n        if len(files) < 10: continue\n        names.append(name)\n        for fp in files:\n            im = cv2.imread(fp)\n            if im is None: continue\n            X.append(feature(im)); y.append(len(names) - 1)\n    return (np.array(X, np.float32), np.array(y, np.int32), names) if names else (None, None, [])\n\ndef knn(X, y):\n    m = cv2.ml.KNearest_create(); m.setDefaultK(K); m.train(X, cv2.ml.ROW_SAMPLE, y); return m\n\ndef predict(model, f, ncls):\n    _, res, nb, dist = model.findNearest(f[None], K)\n    lab = int(res[0, 0]); agree = float((nb[0] == lab).mean())\n    return lab, agree, float(dist[0].mean())\n\ndef test():\n    X, y, names = load()\n    if X is None or len(names) < 2:\n        print("Teach at least 2 signs first (option 1)."); return\n    rng = np.random.default_rng(0); idx = rng.permutation(len(X)); cut = int(len(X) * 0.8)\n    tr, te = idx[:cut], idx[cut:]\n    m = knn(X[tr], y[tr]); hit = {n: [0, 0] for n in names}\n    for i in te:\n        lab, _, _ = predict(m, X[i], len(names)); hit[names[y[i]]][1] += 1; hit[names[y[i]]][0] += int(lab == y[i])\n    tot = sum(v[0] for v in hit.values()); n = sum(v[1] for v in hit.values())\n    print("Overall: %.0f%% right (%d of %d hidden photos)" % (100.0 * tot / n, tot, n))\n    for k, (a, b) in hit.items(): print("  %-10s %3.0f%%" % (k, 100.0 * a / max(b, 1)))\n    print("Tip: photos from the SAME session look alike, so live accuracy is lower. Teach in different light and angles.")\n\n# ---------- 3. live ----------\ndef live(cap):\n    X, y, names = load()\n    if X is None:\n        print("Teach some signs first (option 1)."); return\n    m = knn(X, y); print("Signs I know:", ", ".join(names))\n    speak("Sign reader ready")\n    sentence, cur, since, fired = "", None, 0.0, False\n    votes = []; t_end = time.time() + 600\n    while time.time() < t_end:\n        f = read(cap)\n        if f is None: break\n        roi, _ = crop(f)\n        lab, agree, d = predict(m, feature(roi), len(names))\n        sure = agree >= 0.8\n        votes = (votes + [names[lab] if sure else None])[-6:]\n        top = max(set(votes), key=votes.count) if votes else None\n        stable = top if top is not None and votes.count(top) >= 5 else None\n        now = time.time()\n        if stable != cur: cur, since, fired = stable, now, False\n        if cur and not fired and now - since >= HOLD_SECONDS:\n            fired = True\n            if cur == "SPACE": sentence += " "\n            elif cur == "DELETE": sentence = sentence[:-1]\n            elif cur == "SPEAK": speak(sentence.strip() or "nothing yet")\n            elif cur == "NOTHING": pass\n            elif len(cur) == 1: sentence += cur\n            else: sentence = (sentence if (not sentence or sentence.endswith(" ")) else sentence + " ") + cur + " "\n            print("typed:", cur, "->", repr(sentence))\n        prog = min(1.0, (now - since) / HOLD_SECONDS) if cur and not fired else 0\n        draw_box(f, "%s  (%.0f%%)" % (names[lab] if sure else "?", 100 * agree), (0, 255, 0) if stable else (0, 200, 255))\n        h, w = f.shape[:2]\n        cv2.rectangle(f, (0, h - 6), (int(w * prog), h), (0, 255, 0), -1)\n        cv2.putText(f, sentence[-28:], (10, h - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)\n        cv2.imshow("sign trainer", f); cv2.waitKey(1)\n    print("Sentence:", sentence)\n\ndef main():\n    cap = cv2.VideoCapture(0)\n    if not cap.isOpened(): print("Cannot open the camera"); return\n    while True:\n        known = [os.path.basename(os.path.dirname(d)) + "(%d)" % len(glob.glob(d + "*.jpg")) for d in sorted(glob.glob(D + "*/"))]\n        print("\\nSigns taught:", ", ".join(known) or "none yet")\n        c = input("1 = teach a sign   2 = test how well   3 = LIVE   4 = delete a sign   0 = quit : ").strip()\n        if c == "1": collect(cap)\n        elif c == "2": test()\n        elif c == "3": live(cap)\n        elif c == "4":\n            n = input("Sign to delete: ").strip().upper()\n            for fp in glob.glob(os.path.join(D, n, "*.jpg")): os.remove(fp)\n            print("deleted", n)\n        elif c == "0": break\n    cap.release()\n\nif __name__ == "__main__":\n    main()\n'), ('14_omnivision_live.py', 'OMNIVISION live 3D', 'Walk around and watch your room appear as 3D dots with your path and camera positions. Needs the depth model.', '# OMNIVISION LIVE: real-time look like the research demos.\n# Shows the 3D room being built as colored dots, your path (green line), the camera positions (red pyramids),\n# and two small pictures: "Last Keyframe" and "Current Image". Walk slowly. Stop with the red square.\nimport os, sys, time\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport cv2\nimport numpy as np\n\nD = "/root/drowsiness_lab/"\nSOURCE = 0                      # 0 = live camera, or a video path such as D + "room_video.mp4"\nMAX_SECONDS = 180               # stops by itself after this long\nSTEP = 0.05                     # assumed camera move per tracked frame (one camera cannot know the real size)\nMOVE_PX = 10                    # new keyframe after the picture moved this many pixels\nSTRIDE = 4                      # use every 4th pixel for the map\nVOXEL = 0.03                    # merge dots closer than this (keeps the map light)\nMAX_DOTS = 70000\nVIEW_W, VIEW_H = 640, 480\nFAKE_DEPTH = os.environ.get("OMNI_FAKE") == "1"   # only for testing without the AI model\n\nprint("--- OMNIVISION LIVE ---")\nif FAKE_DEPTH:\n    def depth_of(rgb, w, h):\n        yy = np.linspace(0, 1, h, dtype=np.float32)[:, None] * np.ones((1, w), np.float32)\n        xx = np.ones((h, 1), np.float32) * np.linspace(0, 1, w, dtype=np.float32)[None]\n        return 1.0 / (0.4 + 0.5 * (1 - yy) + 0.3 * np.abs(xx - 0.5))\nelse:\n    import tensorflow as tf\n    interp = tf.lite.Interpreter(model_path=D + "midas_small.tflite")\n    interp.allocate_tensors()\n    inp, out = interp.get_input_details()[0], interp.get_output_details()[0]\n    MEAN = np.array([0.485, 0.456, 0.406], np.float32); STD = np.array([0.229, 0.224, 0.225], np.float32)\n    def depth_of(rgb, w, h):                       # RGB -> depth (bigger = farther)\n        x = ((cv2.resize(rgb, (256, 256)).astype(np.float32) / 255.0 - MEAN) / STD)[None]\n        interp.set_tensor(inp["index"], x); interp.invoke()\n        d = cv2.resize(np.squeeze(interp.get_tensor(out["index"])), (w, h))\n        d = (d - d.min()) / (d.max() - d.min() + 1e-9)    # MiDaS = inverse depth: bigger = closer\n        return 1.0 / (d + 0.25)\n\ndef small(img):\n    hh, ww = img.shape[:2]; k = 320.0 / max(hh, ww)\n    return cv2.resize(img, (int(ww * k), int(hh * k)))\n\ncap = cv2.VideoCapture(SOURCE)\nret, frame = cap.read()\nif not ret:\n    print("Cannot open", SOURCE); sys.exit()\nframe = small(frame)\nold_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)\nh, w = old_gray.shape\nfx = fy = 0.9 * max(w, h); cx, cy = w / 2.0, h / 2.0\nK = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]])\nfeature_params = dict(maxCorners=150, qualityLevel=0.2, minDistance=7, blockSize=7)\nlk_params = dict(winSize=(15, 15), maxLevel=2, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 10, 0.03))\np0 = cv2.goodFeaturesToTrack(old_gray, mask=None, **feature_params)\nuu, vv = np.meshgrid(np.arange(0, w, STRIDE), np.arange(0, h, STRIDE)); uu, vv = uu.ravel(), vv.ravel()\n\nR_f, t_f = np.eye(3), np.zeros(3)\npts = np.zeros((0, 3), np.float32); cols = np.zeros((0, 3), np.uint8)       # the map (colors are BGR for drawing)\npath, frusta = [], []                                                         # camera centers and orientations\nlast_key_img, last_new = frame.copy(), None\nfresh = 0                                                                     # number of newest dots shown in rainbow\n\ndef voxelize(P, C):\n    key = np.floor(P / VOXEL).astype(np.int64)\n    _, idx = np.unique(key[:, 0] * 73856093 ^ key[:, 1] * 19349663 ^ key[:, 2] * 83492791, return_index=True)\n    return P[idx], C[idx]\n\ndef frustum_lines(R, t, s=0.25):\n    a = s * 0.6; b = s * 0.45\n    cs = np.array([[-a, -b, s], [a, -b, s], [a, b, s], [-a, b, s]])\n    cs = (R @ cs.T).T + t\n    L = [(t, cs[i]) for i in range(4)] + [(cs[i], cs[(i + 1) % 4]) for i in range(4)]\n    return L\n\ndef render(azim):\n    """Draw the map from a camera that looks down at it at an angle (like the demo picture)."""\n    img = np.full((VIEW_H, VIEW_W, 3), (38, 38, 34), np.uint8)\n    if len(pts) < 50: return img\n    up = np.array([0, -1.0, 0])\n    c = np.median(pts, axis=0)\n    ext = np.percentile(np.abs(pts - c), 95, axis=0).max() + 1e-6\n    el = np.radians(50)\n    f = np.array([np.sin(azim) * np.cos(el), -np.sin(el), np.cos(azim) * np.cos(el)])   # looks forward and DOWN (y is down in map)\n    right = np.cross(f, up); right /= np.linalg.norm(right)\n    tup = np.cross(right, f)\n    scale = 0.42 * min(VIEW_W, VIEW_H) / ext\n    def proj(P):\n        q = P - c\n        x = q @ right; y = q @ tup; z = q @ f\n        return (VIEW_W / 2 + x * scale).astype(np.int32), (VIEW_H / 2 - y * scale).astype(np.int32), z\n    sx, sy, z = proj(pts)\n    ok = (sx >= 2) & (sx < VIEW_W - 2) & (sy >= 2) & (sy < VIEW_H - 2)\n    order = np.argsort(-z[ok])                                   # far first, near last\n    X, Y, C = sx[ok][order], sy[ok][order], cols[ok][order]\n    if fresh > 0:                                                # newest keyframe in rainbow, like the demo\n        newest = np.zeros(len(pts), bool); newest[-fresh:] = True\n        rb = cv2.applyColorMap(np.clip(((pts[-fresh:, 1] - pts[-fresh:, 1].min()) / (np.ptp(pts[-fresh:, 1]) + 1e-6) * 255), 0, 255).astype(np.uint8)[:, None], cv2.COLORMAP_TURBO)[:, 0]\n        Cn = cols.copy(); Cn[-fresh:] = rb\n        C = Cn[ok][order]\n    for dx in (-1, 0, 1):                                       # each dot is 3x3 pixels so the map looks solid\n        for dy in (-1, 0, 1):\n            img[Y + dy, X + dx] = C\n    if len(path) > 1:\n        P = np.array(path); px, py, _ = proj(P)\n        for i in range(len(P) - 1):\n            cv2.line(img, (px[i], py[i]), (px[i + 1], py[i + 1]), (0, 220, 0), 2, cv2.LINE_AA)\n    for R, t in frusta[-25:]:\n        L = frustum_lines(R, t)\n        A = np.array([a for a, b in L]); B = np.array([b for a, b in L])\n        ax, ay, _ = proj(A); bx, by, _ = proj(B)\n        for i in range(len(L)):\n            cv2.line(img, (ax[i], ay[i]), (bx[i], by[i]), (40, 40, 235), 1, cv2.LINE_AA)\n    return img\n\ndef hud(img, cur, keyimg, kf, fps, secs):\n    cv2.putText(img, "Real-time", (8, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)\n    cv2.putText(img, "keyframes %d  %.1f fps  %ds" % (kf, fps, secs), (8, 52), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1)\n    BW, BH = 150, 112                                  # each little picture fits in a 150 x 112 box\n    for i, (title, pic) in enumerate((("Last Keyframe", keyimg), ("Current Image", cur))):\n        k = min(BW / pic.shape[1], BH / pic.shape[0])\n        th = cv2.resize(pic, (max(1, int(pic.shape[1] * k)), max(1, int(pic.shape[0] * k))))\n        x0, y0 = VIEW_W - BW - 6, 4 + i * (BH + 26)\n        cv2.rectangle(img, (x0 - 2, y0 - 2), (x0 + BW + 2, y0 + BH + 20), (255, 255, 255), 1)\n        img[y0 + 18:y0 + 18 + th.shape[0], x0:x0 + th.shape[1]] = th\n        cv2.putText(img, title, (x0 + 2, y0 + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1)\n    return img\n\nkeyframes, since_key, frame_count, azim = 0, 0.0, 0, 0.0\nt_start = time.time(); t_last = t_start; fps = 0.0\nprint("Walk slowly! The 3D room builds on the screen.")\nwhile time.time() - t_start < MAX_SECONDS:\n    ret, new_frame = cap.read()\n    if not ret: break\n    frame_count += 1\n    new_frame = small(new_frame)\n    new_gray = cv2.cvtColor(new_frame, cv2.COLOR_BGR2GRAY)\n    moved = 0.0\n    if p0 is not None and len(p0) >= 8:\n        p1, st, err = cv2.calcOpticalFlowPyrLK(old_gray, new_gray, p0, None, **lk_params)\n        if p1 is not None:\n            ok = st.ravel() == 1\n            gn, go = p1[ok].reshape(-1, 2), p0[ok].reshape(-1, 2)\n            if len(gn) >= 12:\n                moved = float(np.median(np.linalg.norm(gn - go, axis=1)))\n                if moved > 1.0:\n                    try:\n                        E, m = cv2.findEssentialMat(go, gn, K, method=cv2.RANSAC, prob=0.999, threshold=1.5)\n                        if E is not None and E.shape == (3, 3):\n                            _, R, t, m2 = cv2.recoverPose(E, go, gn, K)\n                            if int(m2.sum()) >= 8:\n                                t_f = t_f + R_f @ (-R.T @ t.ravel()) * STEP\n                                R_f = R_f @ R.T\n                    except cv2.error:\n                        pass\n            p0 = gn.reshape(-1, 1, 2) if len(gn) else None\n    old_gray = new_gray\n    if p0 is None or len(p0) < 20:\n        p0 = cv2.goodFeaturesToTrack(old_gray, mask=None, **feature_params)\n\n    since_key += moved\n    if (since_key > MOVE_PX and frame_count % 3 == 0) or (keyframes == 0 and frame_count == 5):\n        since_key = 0.0; keyframes += 1\n        Z = depth_of(cv2.cvtColor(new_frame, cv2.COLOR_BGR2RGB), w, h)[vv, uu]\n        pc = np.stack([(uu - cx) * Z / fx, (vv - cy) * Z / fy, Z], axis=1)\n        newP = ((R_f @ pc.T).T + t_f).astype(np.float32)\n        newC = new_frame[vv, uu]\n        newP, newC = voxelize(newP, newC)\n        pts = np.vstack([pts, newP]); cols = np.vstack([cols, newC]); fresh = len(newP)\n        if len(pts) > MAX_DOTS:\n            pts, cols = voxelize(pts, cols); fresh = 0\n            if len(pts) > MAX_DOTS:\n                i = np.random.choice(len(pts), MAX_DOTS, replace=False); pts, cols = pts[i], cols[i]\n        path.append(t_f.copy()); frusta.append((R_f.copy(), t_f.copy()))\n        last_key_img = new_frame.copy()\n        print("keyframe %d  dots %d" % (keyframes, len(pts)))\n    elif frame_count % 5 == 0 and len(path):\n        path[-1:] = [path[-1]]\n    if frame_count % 3 == 0 or keyframes <= 1:\n        azim += 0.01 if keyframes > 2 else 0\n        view = render(azim)\n        now = time.time(); fps = 0.9 * fps + 0.1 * (3.0 / max(now - t_last, 1e-3)); t_last = now\n        cv2.imshow("omnivision live", hud(view, new_frame, last_key_img, keyframes, fps, now - t_start))\n        cv2.waitKey(1)\n    if SOURCE != 0:\n        cap.grab()\n\ncap.release()\nif len(pts) < 50:\n    print("No map yet. Walk slowly with the camera on the room."); sys.exit()\nnp.save(D + "omnivision_points.npy", pts.astype(np.float32))\nprint("Saved %d dots to omnivision_points.npy (run room_map.py next)." % len(pts))\ntry:\n    import open3d as o3d\n    pc = o3d.geometry.PointCloud()\n    pc.points = o3d.utility.Vector3dVector(pts * np.array([1, -1, -1]))\n    pc.colors = o3d.utility.Vector3dVector(cols[:, ::-1] / 255.0)\n    o3d.io.write_point_cloud(D + "omnivision_map.ply", pc)\n    print("Opening the 3D view (1 finger rotate, 2 fingers zoom)")\n    o3d.visualization.draw_geometries([pc])\nexcept Exception as e:\n    print("Open3D view skipped:", e)\n'), ('15_room_map.py', 'Room floor plan', 'Turns the OMNIVISION dots into walls, a top-down map and an A* walking path. Run 14 first.', '# ROOM MAP: turns the dots from omnivision.py into a floor plan and plans a walking path (A*).\n# Run omnivision.py first (it saves omnivision_points.npy), then run this.\nimport os, sys, heapq, math\nimport numpy as np\nimport cv2\n\nD = "/root/drowsiness_lab/"\nPOINTS = os.environ.get("ROOM_POINTS", D + "omnivision_points.npy")\nCAM_HEIGHT = 1.40      # meters: how high you held the phone above the floor (this sets the real-world scale)\nCELL = 0.10            # grid cell = 10 cm\nROBOT = 0.30           # keep this far away from obstacles (meters)\nGOAL = None            # None = go to the farthest reachable spot, or GOAL = (x_meters, z_meters), z = forward\nrng = np.random.default_rng(1)\n\nP = np.load(POINTS).astype(np.float64)          # x right, y DOWN, z forward (first camera view = origin)\nP = P[np.isfinite(P).all(axis=1)]\nprint("points:", len(P))\nif len(P) < 500:\n    print("Not enough points. Walk longer / more slowly in omnivision.py."); sys.exit()\n\ndef fit_plane(a, b, c):\n    n = np.cross(b - a, c - a); L = np.linalg.norm(n)\n    if L < 1e-9: return None\n    n = n / L\n    return n, -n @ a\n\ndef ransac(pts, ok_normal, tol, iters=400):\n    best, best_cnt = None, 0\n    for _ in range(iters):\n        i = rng.choice(len(pts), 3, replace=False)\n        pl = fit_plane(pts[i[0]], pts[i[1]], pts[i[2]])\n        if pl is None or not ok_normal(pl[0]): continue\n        cnt = int((np.abs(pts @ pl[0] + pl[1]) < tol).sum())\n        if cnt > best_cnt: best, best_cnt = pl, cnt\n    return best, best_cnt\n\n# 1. FLOOR: the big flat surface whose normal points along "down" (y axis) and lies below the camera\nspan = np.percentile(P, 95, axis=0) - np.percentile(P, 5, axis=0)\ntol = 0.03 * max(float(span.max()), 1e-6)\nsub = P[rng.choice(len(P), min(len(P), 6000), replace=False)]\nvertical = lambda n: abs(n[1]) > 0.9\nfl, cnt = ransac(sub, vertical, tol)\nif fl is None:\n    print("Could not find the floor."); sys.exit()\nn, c = fl\nif c > 0: n, c = -n, -c                           # make the camera (origin) lie on the positive side...\n# distance from camera to floor = |c| (plane n.p + c = 0, origin side)\nh_cam = abs(c)\nscale = CAM_HEIGHT / h_cam\nprint("floor found (%d dots). Camera is %.2f map-units above it -> scale %.3f m per unit" % (cnt, h_cam, scale))\nup = -n if n[1] > 0 else n                         # unit vector pointing from floor up (toward camera)\nif up @ np.array([0, -1.0, 0]) < 0: up = -up\nH = (P @ up + (c if n @ up > 0 else -c)) * scale   # height above the floor in meters (approx)\nH = np.where(np.isfinite(H), H, 0)\n# horizontal coordinates in meters (drop the "up" part)\neast = np.array([1.0, 0, 0]) - (np.array([1.0, 0, 0]) @ up) * up; east /= np.linalg.norm(east)\nnorth = np.cross(east, up); north /= np.linalg.norm(north)\nif north[2] < 0: north = -north\nX, Z = (P @ east) * scale, (P @ north) * scale\n\n# 2. OBSTACLES and WALLS: dots between knee and head height\nmask = (H > 0.25) & (H < 1.9)\nobs = np.stack([X[mask], Z[mask]], 1)\nprint("obstacle dots:", len(obs))\nif len(obs) < 200:\n    print("Almost nothing above the floor was seen."); sys.exit()\n\n# walls = vertical planes, found one after another on the obstacle dots (as 2D lines)\nwalls, rest = [], obs.copy()\nfor k in range(4):\n    if len(rest) < 150: break\n    best, bc = None, 0\n    for _ in range(300):\n        i = rng.choice(len(rest), 2, replace=False)\n        d = rest[i[1]] - rest[i[0]]; L = np.linalg.norm(d)\n        if L < 0.5: continue\n        nn = np.array([-d[1], d[0]]) / L\n        cnt2 = int((np.abs((rest - rest[i[0]]) @ nn) < 0.08).sum())\n        if cnt2 > bc: best, bc = (rest[i[0]], nn), cnt2\n    if best is None or bc < max(80, 0.08 * len(obs)): break\n    o, nn = best\n    inl = np.abs((rest - o) @ nn) < 0.08\n    pts_in = rest[inl]\n    t = (pts_in - o) @ np.array([nn[1], -nn[0]])\n    walls.append((o + t.min() * np.array([nn[1], -nn[0]]), o + t.max() * np.array([nn[1], -nn[0]]), bc))\n    rest = rest[~inl]\nprint("walls found:", len(walls))\nfor i, (a, b, cn_) in enumerate(walls):\n    print("  wall %d: %.1f m long (%d dots)" % (i + 1, np.linalg.norm(b - a), cn_))\n\n# 3. COSTMAP\nallxz = np.stack([X, Z], 1)\nlo = np.percentile(allxz, 1, axis=0) - 0.3\nhi = np.percentile(allxz, 99, axis=0) + 0.3\nlo = np.minimum(lo, [-0.5, -0.5]); hi = np.maximum(hi, [0.5, 0.5])\ngw, gh = int(math.ceil((hi[0] - lo[0]) / CELL)), int(math.ceil((hi[1] - lo[1]) / CELL))\ngw, gh = min(gw, 400), min(gh, 400)\nocc = np.zeros((gh, gw), np.uint8)\nix = ((obs[:, 0] - lo[0]) / CELL).astype(int); iz = ((obs[:, 1] - lo[1]) / CELL).astype(int)\ngood = (ix >= 0) & (ix < gw) & (iz >= 0) & (iz < gh)\ncntgrid = np.zeros((gh, gw), np.int32)\nnp.add.at(cntgrid, (iz[good], ix[good]), 1)\nocc[cntgrid >= 2] = 1\nr = max(1, int(round(ROBOT / CELL)))\ninflated = cv2.dilate(occ, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))\nstart = (int((0 - lo[0]) / CELL), int((0 - lo[1]) / CELL))\ninflated[max(0, start[1] - 1):start[1] + 2, max(0, start[0] - 1):start[0] + 2] = 0   # you stand here\n\n# 4. A* path\ndef astar(grid, s, g):\n    hq, came, cost = [(0, s)], {s: None}, {s: 0.0}\n    while hq:\n        _, cur = heapq.heappop(hq)\n        if cur == g: break\n        for dx, dz in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):\n            nx, nz = cur[0] + dx, cur[1] + dz\n            if not (0 <= nx < grid.shape[1] and 0 <= nz < grid.shape[0]) or grid[nz, nx]: continue\n            nc = cost[cur] + (1.414 if dx and dz else 1.0)\n            if (nx, nz) not in cost or nc < cost[(nx, nz)]:\n                cost[(nx, nz)] = nc; came[(nx, nz)] = cur\n                heapq.heappush(hq, (nc + math.hypot(g[0] - nx, g[1] - nz), (nx, nz)))\n    if g not in came: return None, cost\n    path, cur = [], g\n    while cur is not None: path.append(cur); cur = came[cur]\n    return path[::-1], cost\n\nif GOAL is None:\n    _, cost = astar(inflated, start, (-1, -1))          # flood fill: how far can we get?\n    goal = max(cost, key=cost.get)\nelse:\n    goal = (int((GOAL[0] - lo[0]) / CELL), int((GOAL[1] - lo[1]) / CELL))\npath, _ = astar(inflated, start, goal)\nif path:\n    print("path: %d steps, about %.1f meters" % (len(path), len(path) * CELL))\nelse:\n    print("No path (the goal is blocked). Try another GOAL.")\n\n# 5. PICTURE (top-down, forward = up)\nS = max(2, min(8, 640 // max(gw, gh)))\nimg = np.full((gh, gw, 3), 30, np.uint8)\nimg[inflated > 0] = (90, 40, 60)\nimg[occ > 0] = (60, 60, 230)\nimg = cv2.resize(img, (gw * S, gh * S), interpolation=cv2.INTER_NEAREST)\ndef px(xz): return (int((xz[0] - lo[0]) / CELL * S), int((xz[1] - lo[1]) / CELL * S))\nfor a, b, _ in walls: cv2.line(img, px(a), px(b), (0, 215, 255), 2)\nif path:\n    for a, b in zip(path[:-1], path[1:]): cv2.line(img, (a[0]*S+S//2, a[1]*S+S//2), (b[0]*S+S//2, b[1]*S+S//2), (80, 230, 80), 2)\ncv2.circle(img, (start[0]*S+S//2, start[1]*S+S//2), 6, (255, 150, 0), -1)\ncv2.circle(img, (goal[0]*S+S//2, goal[1]*S+S//2), 6, (255, 0, 255), -1)\nimg = cv2.flip(img, 0)                                  # forward (z) points UP on the picture\ncv2.putText(img, "yellow=walls red=obstacles green=path blue=you", (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)\ncv2.imwrite(D + "room_map.png", img)\nprint("saved", D + "room_map.png")\ncv2.imshow("room map", img); cv2.waitKey(1)\n'), ('16_torch_mnist.py', 'PyTorch digits', 'Train a small neural network on handwritten digits and see its accuracy. Needs torch and torchvision.', '# PyTorch on the phone: train a small network on handwritten digits (MNIST), then test it on pictures it never saw.\n# The whole dataset is loaded into memory once, so training is not slowed down by per-picture conversion.\nimport time\nimport torch, torch.nn as nn\nimport torchvision\nimport matplotlib.pyplot as plt\n\ntorch.manual_seed(0)\nprint("torch", torch.__version__, "| threads:", torch.get_num_threads())\ntrain = torchvision.datasets.MNIST("./data", train=True, download=True)\ntest = torchvision.datasets.MNIST("./data", train=False, download=True)\nprep = lambda d: ((d.data.float() / 255.0 - 0.5) / 0.5).view(-1, 784)     # one conversion for all pictures\nXtr, ytr, Xte, yte = prep(train), train.targets, prep(test), test.targets\n\nnet = nn.Sequential(nn.Linear(784, 128), nn.ReLU(), nn.Linear(128, 10))\nopt = torch.optim.Adam(net.parameters(), lr=0.002)\nloss_fn = nn.CrossEntropyLoss()\nBATCH = 256\nfor epoch in range(3):\n    t0 = time.time(); order = torch.randperm(len(Xtr)); total = 0.0\n    for i in range(0, len(Xtr), BATCH):\n        idx = order[i:i + BATCH]\n        loss = loss_fn(net(Xtr[idx]), ytr[idx])\n        opt.zero_grad(); loss.backward(); opt.step()\n        total += loss.item() * len(idx)\n    with torch.no_grad():\n        acc = (net(Xte).argmax(1) == yte).float().mean().item()\n    print("epoch %d: loss %.3f, test accuracy %.1f%%, %.1f s" % (epoch + 1, total / len(Xtr), 100 * acc, time.time() - t0))\n\nwith torch.no_grad():\n    pred = net(Xte[:8]).argmax(1)\nfig, axs = plt.subplots(2, 4, figsize=(6, 3.4), facecolor="#202020")\nfor a, im, p, t in zip(axs.ravel(), test.data[:8], pred, yte[:8]):\n    a.imshow(im, cmap="gray"); a.axis("off")\n    a.set_title("%d" % p, color="#66bb6a" if p == t else "#ef5350", fontsize=11)\nfig.suptitle("AI guesses (green = right)", color="white")\nplt.show()\n'), ('17_torch_check.py', 'PyTorch check', 'Quick test that torch, torch.nn and torchvision work on your phone.', '# Quick check that torch, torch.nn and torchvision work.\nimport time\nimport torch, torch.nn as nn\nimport torchvision, torchvision.models as models\n\nprint("torch", torch.__version__, "| torchvision", torchvision.__version__)\nprint("GPU available:", torch.cuda.is_available())   # False on a phone: it uses the CPU\n\na, b = torch.rand(500, 500), torch.rand(500, 500)\nt = time.time(); c = a @ b\nprint("matrix 500x500: %.3f s" % (time.time() - t))\n\nnet = nn.Sequential(nn.Linear(1, 8), nn.ReLU(), nn.Linear(8, 1))\nopt = torch.optim.Adam(net.parameters(), lr=0.05)\nx = torch.linspace(-1, 1, 100).unsqueeze(1)\ny = 2 * x + 1\nfor step in range(300):\n    loss = nn.functional.mse_loss(net(x), y)\n    opt.zero_grad(); loss.backward(); opt.step()\nprint("training loss: %.5f" % loss.item())\nprint("net(0.5) =", net(torch.tensor([[0.5]])).item(), "(should be about 2.0)")\n\nmodel = models.mobilenet_v3_small(weights=None).eval()\nimg = torch.rand(1, 3, 224, 224)\nt = time.time()\nwith torch.no_grad():\n    out = model(img)\nprint("mobilenet output:", tuple(out.shape), "in %.2f s" % (time.time() - t))\nprint("ALL TESTS PASSED")\n'), ('18_benchmark.py', 'Phone benchmark', 'Times Python, NumPy, OpenCV and matplotlib on your phone.', '# Speed test for your phone. Run it twice and use the second result (the first run warms things up).\n# The score is just for fun: compare your own runs with each other, not with other devices.\nimport time\nimport numpy as np\nimport matplotlib.pyplot as plt\nimport cv2\n\ndef bench(name, func, repeats=3):\n    func()                                   # warm-up\n    times = []\n    for _ in range(repeats):\n        t = time.time(); func(); times.append(time.time() - t)\n    med = sorted(times)[len(times) // 2]\n    print("%-34s %.3f s (median of %d)" % (name, med, repeats))\n    return med\n\ndef python_loop():\n    total = 0\n    for i in range(2000000): total += i * i\n\ndef numpy_math():\n    a, b = np.random.rand(500, 500), np.random.rand(500, 500)\n    np.dot(a, b)\n\ndef opencv_pipeline():\n    img = np.random.randint(0, 255, (1080, 1920, 3), dtype=np.uint8)\n    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)\n    cv2.Canny(cv2.GaussianBlur(g, (15, 15), 0), 50, 150)\n\ndef matplotlib_draw():\n    fig, ax = plt.subplots(); x = np.linspace(0, 10, 1000)\n    for i in range(5): ax.plot(x, np.sin(x + i) * 100, linewidth=2)\n    fig.canvas.draw(); plt.close(fig)\n\nprint("=== PYOUT BENCHMARK ===")\nt = [bench("1. Python loop (2M steps)", python_loop),\n     bench("2. NumPy matrix 500x500", numpy_math),\n     bench("3. OpenCV pipeline (1080p)", opencv_pipeline),\n     bench("4. Matplotlib draw (in memory)", matplotlib_draw)]\ntotal = sum(t)\nprint("\\nTotal: %.3f s   Fun score: %.0f (higher is faster)" % (total, 10000 / total))\n'), ('19_pyglet_ball.py', 'pyglet window', 'A pyglet window shown in the Output tab (window mode). Install with: pip install pyglet', '# pyglet in PyOut (window mode). Install once:  pip install pyglet\n# Tap the screen to move the ball. It bounces off the edges of whatever size the window is.\nimport pyglet\n\nwindow = pyglet.window.Window(640, 480, "pyglet in PyOut", resizable=True)\nR = 30\nball = pyglet.shapes.Circle(window.width // 2, window.height // 2, R, color=(255, 160, 40))\nlabel = pyglet.text.Label("Tap to move the ball", x=10, y=window.height - 30)\nvx, vy = 220, 170\n\n@window.event\ndef on_resize(width, height):\n    label.y = height - 30\n\n@window.event\ndef on_draw():\n    window.clear()\n    ball.draw()\n    label.draw()\n\n@window.event\ndef on_mouse_press(x, y, button, modifiers):\n    ball.x, ball.y = x, y\n\ndef update(dt):\n    global vx, vy\n    ball.x += vx * dt\n    ball.y += vy * dt\n    if ball.x < R or ball.x > window.width - R:\n        vx = -vx\n        ball.x = min(max(ball.x, R), window.width - R)\n    if ball.y < R or ball.y > window.height - R:\n        vy = -vy\n        ball.y = min(max(ball.y, R), window.height - R)\n\npyglet.clock.schedule_interval(update, 1 / 60)\npyglet.app.run()\n'), ('20_arcade_ball.py', 'Arcade window', 'An Arcade window shown in the Output tab (window mode). Install with: pip install arcade', '# Arcade in PyOut (window mode). Install once:  pip install arcade\n# Tap the screen to move the ball.\nimport arcade\n\nclass Game(arcade.Window):\n    def __init__(self):\n        super().__init__(640, 480, "arcade in PyOut")\n        self.x, self.y, self.vx, self.vy = 320, 240, 180, 140\n        self.text = arcade.Text("Tap to move the ball", 10, 450, arcade.color.WHITE, 14)\n        self.background_color = arcade.color.DARK_SLATE_BLUE\n\n    def on_draw(self):\n        self.clear()\n        arcade.draw_circle_filled(self.x, self.y, 30, arcade.color.ORANGE)\n        self.text.draw()\n\n    def on_update(self, dt):\n        self.x += self.vx * dt\n        self.y += self.vy * dt\n        if self.x < 30 or self.x > 610: self.vx = -self.vx\n        if self.y < 30 or self.y > 450: self.vy = -self.vy\n\n    def on_mouse_press(self, x, y, button, modifiers):\n        self.x, self.y = x, y\n\nGame()\narcade.run()\n'), ('21_opencv_image_tricks.py', 'Image tricks (no camera)', 'Draw shapes and text, blur, find edges and contours on a picture made from scratch.', '# OpenCV basics with no camera: draw, blur, find edges and shapes on a picture made from scratch.\nimport cv2\nimport numpy as np\n\nimg = np.full((240, 320, 3), 30, np.uint8)\ncv2.rectangle(img, (20, 30), (120, 130), (0, 200, 255), -1)\ncv2.circle(img, (220, 90), 50, (255, 120, 0), -1)\ncv2.putText(img, "PyOut", (90, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3)\n\ngray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)\nblur = cv2.GaussianBlur(img, (21, 21), 0)\nedges = cv2.Canny(gray, 60, 160)\n_, mask = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)\n\ncnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)\nout = img.copy()\nfor c in cnts:\n    if cv2.contourArea(c) > 2000:\n        x, y, w, h = cv2.boundingRect(c)\n        cv2.rectangle(out, (x, y), (x + w, y + h), (0, 255, 0), 2)\nprint("shapes found:", sum(cv2.contourArea(c) > 2000 for c in cnts))\n\nto3 = lambda g: cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)\ntop = np.hstack([img, blur])\nbottom = np.hstack([to3(edges), out])\ncv2.imshow("OpenCV tricks", np.vstack([top, bottom]))\ncv2.waitKey(0)\n'), ('22_opencv_camera_edges.py', 'Camera: gray and edges', 'Live camera shown as original, gray and Canny edges.', '# Live camera: original | gray | edges. Stop with the red square.\nimport cv2\nimport numpy as np\n\ncap = cv2.VideoCapture(0)\nif not cap.isOpened():\n    print("Cannot open the camera"); raise SystemExit\nfor _ in range(900):\n    ok, frame = cap.read()\n    if not ok: break\n    frame = cv2.resize(frame, (240, 180))\n    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)\n    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 60, 140)\n    to3 = lambda g: cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)\n    cv2.imshow("camera", np.vstack([frame, to3(gray), to3(edges)]))\n    cv2.waitKey(1)\ncap.release()\n'), ('23_opencv_face_detect.py', 'Face detection', "Find faces with OpenCV's Haar cascade and draw a box (needs OpenCV 4).", '# Face detection with OpenCV\'s built-in Haar cascade. Needs OpenCV 4 (opencv-python-headless<5): OpenCV 5 dropped it.\nimport cv2\n\nif not hasattr(cv2, "CascadeClassifier"):\n    print("This OpenCV has no CascadeClassifier. Install OpenCV 4:  pip install \'opencv-python-headless<5\'"); raise SystemExit\nface = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")\ncap = cv2.VideoCapture(0)\nfor _ in range(900):\n    ok, frame = cap.read()\n    if not ok: break\n    frame = cv2.resize(frame, (320, 240))\n    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)\n    faces = face.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))\n    for (x, y, w, h) in faces:\n        cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 0, 255), 2)\n        cv2.putText(frame, "TARGET LOCKED", (x, max(15, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)\n    cv2.putText(frame, "Faces: %d" % len(faces), (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)\n    cv2.imshow("faces", frame)\n    cv2.waitKey(1)\ncap.release()\n'), ('24_opencv_color_tracker.py', 'Color tracker', 'Follow a green object with the camera using HSV colors and contours.', '# Track a colored object: hold something GREEN in front of the camera (change LOW/HIGH for other colors).\n# HSV hue: red 0-10, orange 10-25, yellow 25-35, green 40-80, blue 100-130.\nimport cv2\nimport numpy as np\n\nLOW, HIGH = np.array([40, 80, 60]), np.array([80, 255, 255])\ncap = cv2.VideoCapture(0)\nfor _ in range(900):\n    ok, frame = cap.read()\n    if not ok: break\n    frame = cv2.resize(frame, (320, 240))\n    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (7, 7), 0), cv2.COLOR_BGR2HSV)\n    mask = cv2.inRange(hsv, LOW, HIGH)\n    mask = cv2.erode(mask, None, iterations=2); mask = cv2.dilate(mask, None, iterations=3)\n    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)\n    if cnts:\n        c = max(cnts, key=cv2.contourArea)\n        if cv2.contourArea(c) > 400:\n            x, y, w, h = cv2.boundingRect(c)\n            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)\n            cv2.circle(frame, (x + w // 2, y + h // 2), 4, (0, 0, 255), -1)\n            cv2.putText(frame, "x=%d y=%d" % (x + w // 2, y + h // 2), (x, max(15, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)\n    both = np.hstack([frame, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)])\n    cv2.imshow("color tracker", both)\n    cv2.waitKey(1)\ncap.release()\n'), ('25_opencv_motion_detect.py', 'Motion detector', 'Compare camera pictures and box whatever moves.', '# Motion detector: compares each picture with the previous one and boxes whatever moved.\nimport cv2\n\ncap = cv2.VideoCapture(0)\nprev = None\nfor _ in range(900):\n    ok, frame = cap.read()\n    if not ok: break\n    frame = cv2.resize(frame, (320, 240))\n    gray = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (21, 21), 0)\n    if prev is None:\n        prev = gray; continue\n    diff = cv2.threshold(cv2.absdiff(prev, gray), 25, 255, cv2.THRESH_BINARY)[1]\n    diff = cv2.dilate(diff, None, iterations=2)\n    cnts, _ = cv2.findContours(diff, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)\n    moving = False\n    for c in cnts:\n        if cv2.contourArea(c) > 500:\n            x, y, w, h = cv2.boundingRect(c); moving = True\n            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 255), 2)\n    cv2.putText(frame, "MOTION!" if moving else "quiet", (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255) if moving else (0, 200, 0), 2)\n    cv2.imshow("motion", frame)\n    cv2.waitKey(1)\n    prev = gray\ncap.release()\n'), ('26_opencv_qr_reader.py', 'QR code reader', 'Show a QR code to the camera and read its text.', '# QR code reader: show a QR code to the camera and its text is printed (and drawn).\nimport cv2\n\ndet = cv2.QRCodeDetector()\ncap = cv2.VideoCapture(0)\nlast = ""\nfor _ in range(1200):\n    ok, frame = cap.read()\n    if not ok: break\n    frame = cv2.resize(frame, (360, 270))\n    text, pts, _ = det.detectAndDecode(frame)\n    if pts is not None:\n        cv2.polylines(frame, [pts.astype(int).reshape(-1, 1, 2)], True, (0, 255, 0), 3)\n    if text and text != last:\n        last = text; print("QR says:", text)\n    cv2.putText(frame, last[:30] or "show a QR code", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)\n    cv2.imshow("QR reader", frame)\n    cv2.waitKey(1)\ncap.release()\n'), ('27_tf_hello.py', 'TensorFlow hello', 'Tensors, matrix math and automatic derivatives with GradientTape.', '# TensorFlow basics: tensors and automatic derivatives.\nimport os\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport tensorflow as tf\n\nprint("TensorFlow", tf.__version__)\na = tf.constant([[1.0, 2.0], [3.0, 4.0]])\nb = tf.constant([[0.5], [1.0]])\nprint("a @ b =\\n", (a @ b).numpy())\n\nx = tf.Variable(3.0)\nwith tf.GradientTape() as tape:\n    y = x ** 2 + 2 * x\nprint("y = x^2 + 2x at x=3 ->", y.numpy(), "  slope dy/dx =", tape.gradient(y, x).numpy(), "(should be 8)")\n'), ('28_tf_linear_fit.py', 'Keras learns a line', 'A one-neuron Keras model learns y = 3x + 2 from noisy dots, with a plot.', '# Keras learns a straight line from noisy dots: y = 3x + 2.\nimport os\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport numpy as np\nimport tensorflow as tf\nimport matplotlib.pyplot as plt\n\nrng = np.random.default_rng(0)\nx = rng.uniform(-1, 1, 200).astype("float32")\ny = (3 * x + 2 + rng.normal(0, 0.2, 200)).astype("float32")\n\nmodel = tf.keras.Sequential([tf.keras.Input(shape=(1,)), tf.keras.layers.Dense(1)])\nmodel.compile(optimizer=tf.keras.optimizers.Adam(0.1), loss="mse")\nmodel.fit(x, y, epochs=60, batch_size=32, verbose=0)\nw, b = model.layers[0].get_weights()\nprint("learned: y = %.2f x + %.2f   (true: 3x + 2)" % (w[0][0], b[0]))\n\nxs = np.linspace(-1, 1, 50).astype("float32")\nplt.scatter(x, y, s=8, label="data")\nplt.plot(xs, model.predict(xs, verbose=0), "r", label="AI line")\nplt.legend(); plt.show()\n'), ('29_tf_mnist.py', 'Keras digits (MNIST)', 'Train a small network on handwritten digits and see its accuracy. Downloads 11 MB once.', '# TensorFlow/Keras learns handwritten digits (MNIST, about 11 MB download the first time).\nimport os\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport numpy as np\nimport tensorflow as tf\nimport matplotlib.pyplot as plt\n\n(xtr, ytr), (xte, yte) = tf.keras.datasets.mnist.load_data()\nxtr, xte = xtr / 255.0, xte / 255.0\nmodel = tf.keras.Sequential([\n    tf.keras.Input(shape=(28, 28)), tf.keras.layers.Flatten(),\n    tf.keras.layers.Dense(128, activation="relu"), tf.keras.layers.Dense(10)])\nmodel.compile(optimizer="adam", loss=tf.keras.losses.SparseCategoricalCrossentropy(from_logits=True), metrics=["accuracy"])\nmodel.fit(xtr, ytr, epochs=2, batch_size=128, verbose=2)\nloss, acc = model.evaluate(xte, yte, verbose=0)\nprint("accuracy on pictures it never saw: %.1f%%" % (100 * acc))\n\npred = model.predict(xte[:8], verbose=0).argmax(1)\nfig, axs = plt.subplots(2, 4, figsize=(6, 3.4))\nfor a, im, p, t in zip(axs.ravel(), xte[:8], pred, yte[:8]):\n    a.imshow(im, cmap="gray"); a.axis("off"); a.set_title(str(p), color="green" if p == t else "red")\nplt.show()\n'), ('30_tf_xor.py', 'XOR network', 'A tiny network learns XOR, with nothing to download.', '# A tiny neural network learns XOR (output 1 only when the two inputs differ). No downloads.\nimport os\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport numpy as np\nimport tensorflow as tf\n\nx = np.array([[0, 0], [0, 1], [1, 0], [1, 1]], "float32")\ny = np.array([0, 1, 1, 0], "float32")\ntf.keras.utils.set_random_seed(1)\nmodel = tf.keras.Sequential([tf.keras.Input(shape=(2,)), tf.keras.layers.Dense(8, activation="tanh"), tf.keras.layers.Dense(1, activation="sigmoid")])\nmodel.compile(optimizer=tf.keras.optimizers.Adam(0.05), loss="binary_crossentropy")\nmodel.fit(x, y, epochs=400, verbose=0)\nfor inp, out in zip(x, model.predict(x, verbose=0).ravel()):\n    print(inp.astype(int), "->", round(float(out), 2))\n'), ('31_tflite_depth.py', 'TFLite depth (MiDaS)', 'Depth from one picture with the MiDaS TFLite model. Needs midas_small.tflite and room.jpg.', '# Depth from ONE picture with the MiDaS TFLite model. Needs ~/drowsiness_lab/midas_small.tflite and room.jpg.\nimport os\nos.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"\nimport cv2\nimport numpy as np\nimport tensorflow as tf\n\nD = "/root/drowsiness_lab/"\nimg = cv2.imread(D + "room.jpg")\nif img is None:\n    print("Put a picture at", D + "room.jpg"); raise SystemExit\ninterp = tf.lite.Interpreter(model_path=D + "midas_small.tflite")\ninterp.allocate_tensors()\ninp, out = interp.get_input_details()[0], interp.get_output_details()[0]\nMEAN = np.array([0.485, 0.456, 0.406], np.float32); STD = np.array([0.229, 0.224, 0.225], np.float32)\nrgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)\nx = ((cv2.resize(rgb, (256, 256)).astype(np.float32) / 255.0 - MEAN) / STD)[None]\ninterp.set_tensor(inp["index"], x); interp.invoke()\nd = np.squeeze(interp.get_tensor(out["index"]))\nd = cv2.resize(d, (img.shape[1], img.shape[0]))\nd = (255 * (d - d.min()) / (d.max() - d.min() + 1e-9)).astype(np.uint8)    # bright = close\nheat = cv2.applyColorMap(d, cv2.COLORMAP_INFERNO)\nk = 320.0 / max(img.shape[:2])\nboth = np.hstack([cv2.resize(img, None, fx=k, fy=k), cv2.resize(heat, None, fx=k, fy=k)])\ncv2.imshow("picture | depth (bright = close)", both)\ncv2.waitKey(0)\n'), ('32_torch_autograd.py', 'Autograd and a fitted line', 'PyTorch tensors, derivatives and gradient descent drawing a line through dots.', '# PyTorch basics: tensors, automatic derivatives, and a line fitted by gradient descent.\nimport torch\nimport matplotlib.pyplot as plt\n\nprint("torch", torch.__version__)\nx = torch.tensor(3.0, requires_grad=True)\ny = x ** 2 + 2 * x\ny.backward()\nprint("slope of x^2 + 2x at x=3:", x.grad.item(), "(should be 8)")\n\ntorch.manual_seed(0)\nxs = torch.linspace(-1, 1, 100)\nys = 3 * xs + 2 + 0.2 * torch.randn(100)\nw = torch.zeros(1, requires_grad=True); b = torch.zeros(1, requires_grad=True)\nopt = torch.optim.SGD([w, b], lr=0.1)\nfor step in range(200):\n    loss = ((w * xs + b - ys) ** 2).mean()\n    opt.zero_grad(); loss.backward(); opt.step()\nprint("learned: y = %.2f x + %.2f   (true: 3x + 2)" % (w.item(), b.item()))\nplt.scatter(xs, ys, s=8); plt.plot(xs, (w * xs + b).detach(), "r"); plt.show()\n'), ('33_torch_classify_image.py', 'Name what is in a picture', 'MobileNetV3 gives its top 5 guesses for a picture (downloads 10 MB once).', '# PyTorch names what is in a picture (MobileNetV3, trained on 1000 kinds of things; about 10 MB download once).\n# Uses ~/drowsiness_lab/room.jpg, or change PATH. It only knows its 1000 classes, so a room gives odd guesses.\nimport torch, torchvision\nfrom torchvision.io import read_image\n\nPATH = "/root/drowsiness_lab/room.jpg"\nweights = torchvision.models.MobileNet_V3_Small_Weights.DEFAULT\nmodel = torchvision.models.mobilenet_v3_small(weights=weights).eval()\nprep = weights.transforms()\nimg = read_image(PATH)\nwith torch.no_grad():\n    p = model(prep(img).unsqueeze(0)).softmax(1)[0]\nfor v, i in zip(*p.topk(5)):\n    print("%5.1f%%  %s" % (100 * v.item(), weights.meta["categories"][i]))\n'), ('34_torch_cnn_shapes.py', 'CNN: circles, squares, triangles', 'Train a small convolutional network on shapes the program draws itself.', '# Train a small CNN (the kind of network used for pictures) to tell circles, squares and triangles apart.\n# The pictures are drawn by the program, so there is nothing to download.\nimport numpy as np, torch, torch.nn as nn\nimport cv2\nimport matplotlib.pyplot as plt\n\nrng = np.random.default_rng(0); torch.manual_seed(0)\ndef draw(k):\n    im = np.zeros((32, 32), np.uint8); c = rng.integers(12, 20, 2); r = int(rng.integers(6, 11))\n    if k == 0: cv2.circle(im, tuple(int(v) for v in c), r, 255, -1)\n    elif k == 1: cv2.rectangle(im, (int(c[0] - r), int(c[1] - r)), (int(c[0] + r), int(c[1] + r)), 255, -1)\n    else: cv2.fillPoly(im, [np.array([[c[0], c[1] - r], [c[0] - r, c[1] + r], [c[0] + r, c[1] + r]], np.int32)], 255)\n    return im\ndef batch(n):\n    y = rng.integers(0, 3, n); x = np.stack([draw(k) for k in y]).astype("float32") / 255.0\n    return torch.tensor(x).unsqueeze(1), torch.tensor(y)\nnet = nn.Sequential(nn.Conv2d(1, 8, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2), nn.Conv2d(8, 16, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2), nn.Flatten(), nn.Linear(16 * 8 * 8, 3))\nopt = torch.optim.Adam(net.parameters(), 0.003)\nfor step in range(150):\n    x, y = batch(64); loss = nn.functional.cross_entropy(net(x), y); opt.zero_grad(); loss.backward(); opt.step()\n    if step % 30 == 0: print("step %3d loss %.3f" % (step, loss.item()))\nx, y = batch(300)\nwith torch.no_grad(): pred = net(x).argmax(1)\nprint("accuracy on new shapes: %.1f%%" % (100 * (pred == y).float().mean().item()))\nnames = ["circle", "square", "triangle"]\nfig, axs = plt.subplots(2, 4, figsize=(6, 3.4))\nfor a, im, p in zip(axs.ravel(), x[:8], pred[:8]):\n    a.imshow(im[0], cmap="gray"); a.axis("off"); a.set_title(names[p])\nplt.show()\n'), ('21_kivy_counter.py', 'Kivy counter', 'A Kivy app with a big number and buttons. Open the Desktop tab to touch it.', "# Kivy in PyOut: a counter. Open the Desktop tab to touch it.\n# Install once:  pip install kivy   and   apt install -y libmtdev1t64\nfrom kivy.config import Config\nConfig.set('graphics', 'maxfps', '30')          # less work for the phone\nfrom kivy.app import App\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.label import Label\n\n\nclass CounterApp(App):\n    def build(self):\n        self.n = 0\n        root = BoxLayout(orientation='vertical', padding=24, spacing=18)\n        self.label = Label(text='0', font_size=140)\n        add = Button(text='+1', font_size=56, size_hint=(1, 0.25))\n        reset = Button(text='Reset', font_size=36, size_hint=(1, 0.15))\n        add.bind(on_release=self.add)\n        reset.bind(on_release=self.reset)\n        for w in (self.label, add, reset):\n            root.add_widget(w)\n        return root\n\n    def add(self, *_):\n        self.n += 1\n        self.label.text = str(self.n)\n\n    def reset(self, *_):\n        self.n = 0\n        self.label.text = '0'\n\n\nCounterApp().run()\n"), ('22_kivy_paint.py', 'Kivy finger paint', 'Draw with your finger, pick colors, clear. Open the Desktop tab.', "# Kivy in PyOut: finger painting. Draw with your finger, pick a color, clear.\nfrom kivy.config import Config\nConfig.set('graphics', 'maxfps', '30')\nfrom kivy.app import App\nfrom kivy.graphics import Color, Line\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.widget import Widget\n\n\nclass Board(Widget):\n    color = (1, 0.6, 0.1)\n\n    def on_touch_down(self, touch):\n        if not self.collide_point(*touch.pos):\n            return False\n        with self.canvas:\n            Color(*self.color)\n            touch.ud['line'] = Line(points=[touch.x, touch.y], width=4)\n        return True\n\n    def on_touch_move(self, touch):\n        if 'line' in touch.ud:\n            touch.ud['line'].points += [touch.x, touch.y]\n            return True\n        return False\n\n\nclass PaintApp(App):\n    def build(self):\n        root = BoxLayout(orientation='vertical')\n        self.board = Board()\n        bar = BoxLayout(size_hint=(1, 0.12))\n        for name, col in (('Orange', (1, .6, .1)), ('Blue', (.2, .6, 1)), ('Green', (.3, .9, .4)), ('White', (1, 1, 1))):\n            b = Button(text=name)\n            b.bind(on_release=lambda _b, c=col: setattr(self.board, 'color', c))\n            bar.add_widget(b)\n        clear = Button(text='Clear')\n        clear.bind(on_release=lambda _b: self.board.canvas.clear())\n        bar.add_widget(clear)\n        root.add_widget(self.board)\n        root.add_widget(bar)\n        return root\n\n\nPaintApp().run()\n"), ('23_kivy_pictures.py', 'Kivy picture viewer', 'Drag photos around, rotate and resize them. Uses your camera photos or colored samples.', '# Kivy in PyOut: picture viewer (like Kivy\'s "pictures" example, no extra files needed).\n# Drag a photo with your finger. The buttons rotate or resize the photo you touched last.\n# Real photos: put .jpg/.png files in an "images" folder next to this script, or it uses your\n# newest camera photos from /sdcard/DCIM/Camera. If there are none, it draws colored samples.\nimport glob\nimport os\nimport random\nfrom kivy.config import Config\nConfig.set(\'graphics\', \'maxfps\', \'30\')\nfrom kivy.app import App\nfrom kivy.core.window import Window\nfrom kivy.graphics import Color, Ellipse, Rectangle\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.floatlayout import FloatLayout\nfrom kivy.uix.image import Image\nfrom kivy.uix.label import Label\nfrom kivy.uix.scatter import Scatter\n\nW, H = 300, 230\n\n\nclass Photo(Scatter):\n    def __init__(self, source=None, tint=(0.3, 0.6, 1.0), caption=\'\', **kw):\n        super().__init__(size=(W, H), size_hint=(None, None), do_scale=True, do_rotation=True, **kw)\n        with self.canvas.before:\n            Color(0, 0, 0, 0.35)\n            Rectangle(pos=(-5, -9), size=(W + 10, H + 10))      # shadow\n            Color(1, 1, 1, 1)\n            Rectangle(pos=(0, 0), size=(W, H))                  # white frame\n        if source:\n            self.add_widget(Image(source=source, pos=(10, 10), size=(W - 20, H - 20),\n                                  size_hint=(None, None), fit_mode=\'cover\'))\n        else:\n            with self.canvas:\n                Color(*tint)\n                Rectangle(pos=(10, 10), size=(W - 20, H - 20))\n                Color(1, 1, 1, 0.85)\n                Ellipse(pos=(W * 0.55, H * 0.5), size=(70, 70))\n                Color(0, 0, 0, 0.25)\n                Ellipse(pos=(25, 20), size=(150, 90))\n            self.add_widget(Label(text=caption, pos=(10, 10), size=(W - 20, 40), size_hint=(None, None)))\n\n    def on_touch_down(self, touch):\n        if self.collide_point(*touch.pos):\n            App.get_running_app().selected = self\n            parent = self.parent\n            if parent is not None and parent.children and parent.children[0] is not self:\n                parent.remove_widget(self)                      # bring this photo to the front\n                parent.add_widget(self)\n        return super().on_touch_down(touch)\n\n\nclass PicturesApp(App):\n    selected = None\n\n    def build(self):\n        Window.clearcolor = (0.10, 0.12, 0.18, 1)\n        self.field = FloatLayout()\n        self.n = 0\n        files = sorted(glob.glob(os.path.join(os.getcwd(), \'images\', \'*.jp*g\')) + glob.glob(os.path.join(os.getcwd(), \'images\', \'*.png\')))\n        if not files:\n            cam = glob.glob(\'/sdcard/DCIM/Camera/*.jp*g\')\n            files = sorted(cam, key=os.path.getmtime, reverse=True)[:4]\n        for f in files[:5]:\n            self.add_photo(source=f)\n        if not files:\n            for name, col in ((\'Sunrise\', (1, .55, .2)), (\'Ocean\', (.2, .55, 1)), (\'Forest\', (.25, .75, .4))):\n                self.add_photo(tint=col, caption=name)\n        bar = BoxLayout(size_hint=(1, None), height=90)\n        for text, fn in ((\'Rotate\', lambda: self.change(rotation=15)), (\'Bigger\', lambda: self.change(scale=1.15)),\n                         (\'Smaller\', lambda: self.change(scale=1 / 1.15)), (\'Add\', lambda: self.add_photo(\n                             tint=(random.random() * .7 + .2, random.random() * .7 + .2, random.random() * .7 + .2), caption=\'New\'))):\n            b = Button(text=text, font_size=26)\n            b.bind(on_release=lambda _b, f=fn: f())\n            bar.add_widget(b)\n        root = FloatLayout()\n        root.add_widget(self.field)\n        root.add_widget(bar)\n        return root\n\n    def add_photo(self, **kw):\n        w = Window.width or 400\n        h = Window.height or 700\n        p = Photo(pos=(random.randint(10, max(11, int(w - W - 10))), random.randint(110, max(111, int(h - H - 10)))),\n                  rotation=random.randint(-25, 25), **kw)\n        self.field.add_widget(p)\n        self.selected = p\n\n    def change(self, rotation=0, scale=1.0):\n        p = self.selected\n        if p is None:\n            return\n        p.rotation += rotation\n        p.scale = min(3.0, max(0.3, p.scale * scale))\n\n\nPicturesApp().run()\n')]   # PYSAMPLES
HOME_SAMPLES += [('40_snake.py', 'Snake', 'Swipe to steer, eat the red dots, do not bite yourself. Kivy game, runs in PyOut Lite.', "# SNAKE: swipe to steer, eat the red dots, do not bite yourself. Walls wrap around.\nimport random\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.graphics import Color, Ellipse, Rectangle\nfrom kivy.metrics import sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.label import Label\nfrom kivy.uix.widget import Widget\n\nCOLS = 14\n\n\nclass Board(Widget):\n    def __init__(self, say, **kw):\n        super().__init__(**kw)\n        self.say = say\n        self.start = None\n        self.reset()\n        Clock.schedule_interval(self.step, 0.13)\n        self.bind(size=self.draw, pos=self.draw)\n\n    @property\n    def cell(self):\n        return max(self.width, 1) / COLS\n\n    @property\n    def rows(self):\n        return max(5, int(self.height / self.cell))\n\n    def reset(self):\n        self.body = [(5, 2), (4, 2), (3, 2)]\n        self.dir = self.next_dir = (1, 0)\n        self.score = 0\n        self.alive = True\n        self.place_food()\n        self.say('Score 0  -  swipe to steer')\n\n    def place_food(self):\n        free = [(x, y) for x in range(COLS) for y in range(self.rows) if (x, y) not in self.body]\n        self.food = random.choice(free)\n\n    def step(self, dt):\n        if not self.alive or self.width < 10:\n            return\n        self.dir = self.next_dir\n        hx, hy = self.body[0]\n        head = ((hx + self.dir[0]) % COLS, (hy + self.dir[1]) % self.rows)\n        if head in self.body[:-1]:\n            self.alive = False\n            self.say('Game over! Score %d  -  tap to play again' % self.score)\n            self.draw()\n            return\n        self.body.insert(0, head)\n        if head == self.food:\n            self.score += 1\n            self.say('Score %d' % self.score)\n            self.place_food()\n        else:\n            self.body.pop()\n        self.draw()\n\n    def on_touch_down(self, touch):\n        if self.collide_point(*touch.pos):\n            self.start = touch.pos\n            return True\n        return False\n\n    def on_touch_up(self, touch):\n        if self.start is None:\n            return False\n        dx, dy = touch.x - self.start[0], touch.y - self.start[1]\n        self.start = None\n        if abs(dx) < 20 and abs(dy) < 20:\n            if not self.alive:\n                self.reset()\n            return True\n        if abs(dx) > abs(dy):\n            d = (1 if dx > 0 else -1, 0)\n        else:\n            d = (0, 1 if dy > 0 else -1)\n        if d != (-self.dir[0], -self.dir[1]):\n            self.next_dir = d\n        return True\n\n    def draw(self, *a):\n        c = self.cell\n        self.canvas.clear()\n        with self.canvas:\n            Color(0.07, 0.09, 0.12)\n            Rectangle(pos=self.pos, size=self.size)\n            Color(0.95, 0.3, 0.3)\n            Ellipse(pos=(self.x + self.food[0] * c + 3, self.y + self.food[1] * c + 3), size=(c - 6, c - 6))\n            for i, (x, y) in enumerate(self.body):\n                if not self.alive:\n                    Color(0.6, 0.3, 0.3)\n                elif i == 0:\n                    Color(0.7, 1, 0.5)\n                else:\n                    Color(0.25, 0.85, 0.4)\n                Rectangle(pos=(self.x + x * c + 1, self.y + y * c + 1), size=(c - 2, c - 2))\n\n\nclass SnakeApp(App):\n    def build(self):\n        root = BoxLayout(orientation='vertical')\n        label = Label(text='', font_size=sp(18), size_hint=(1, None), height=sp(48))\n        root.add_widget(label)\n        root.add_widget(Board(say=lambda t: setattr(label, 'text', t)))\n        return root\n\n\nSnakeApp().run()\n"), ('41_simon.py', 'Simon memory game', 'Watch the color pattern, then repeat it. Kivy game, runs in PyOut Lite.', "# SIMON: watch the colours light up, then repeat them in the same order. It gets longer every round.\nimport random\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.metrics import sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.gridlayout import GridLayout\nfrom kivy.uix.label import Label\n\nCOLORS = [(0.9, 0.2, 0.2), (0.2, 0.8, 0.3), (0.25, 0.45, 0.95), (0.95, 0.85, 0.2)]\n\n\ndef dim(c):\n    return (c[0] * 0.4, c[1] * 0.4, c[2] * 0.4, 1)\n\n\ndef bright(c):\n    return (c[0], c[1], c[2], 1)\n\n\nclass Simon(BoxLayout):\n    def __init__(self, **kw):\n        super().__init__(orientation='vertical', padding=10, spacing=10, **kw)\n        self.msg = Label(text='Press Start', font_size=sp(22), size_hint=(1, None), height=sp(60))\n        self.add_widget(self.msg)\n        grid = GridLayout(cols=2, spacing=10)\n        self.pads = []\n        for i, c in enumerate(COLORS):\n            b = Button(background_normal='', background_down='', background_color=dim(c))\n            b.bind(on_press=lambda w, i=i: self.press(i))\n            grid.add_widget(b)\n            self.pads.append(b)\n        self.add_widget(grid)\n        start = Button(text='Start', font_size=sp(20), size_hint=(1, None), height=sp(56))\n        start.bind(on_release=self.new_game)\n        self.add_widget(start)\n        self.seq = []\n        self.idx = 0\n        self.locked = True\n\n    def new_game(self, *a):\n        self.seq = [random.randrange(4)]\n        self.show()\n\n    def show(self, *a):\n        self.locked = True\n        self.idx = 0\n        self.msg.text = 'Watch...'\n        for k, idx in enumerate(self.seq):\n            Clock.schedule_once(lambda dt, i=idx: self.flash(i), 0.8 + 0.7 * k)\n        Clock.schedule_once(self.your_turn, 0.8 + 0.7 * len(self.seq))\n\n    def your_turn(self, dt):\n        self.locked = False\n        self.msg.text = 'Your turn! (%d to repeat)' % len(self.seq)\n\n    def flash(self, i):\n        self.pads[i].background_color = bright(COLORS[i])\n        Clock.schedule_once(lambda dt: setattr(self.pads[i], 'background_color', dim(COLORS[i])), 0.4)\n\n    def press(self, i):\n        if self.locked:\n            return\n        self.flash(i)\n        if i != self.seq[self.idx]:\n            self.locked = True\n            self.msg.text = 'Wrong! You reached %d. Press Start.' % (len(self.seq) - 1)\n            return\n        self.idx += 1\n        if self.idx == len(self.seq):\n            self.locked = True\n            self.msg.text = 'Good!'\n            self.seq.append(random.randrange(4))\n            Clock.schedule_once(self.show, 1.0)\n\n\nclass SimonApp(App):\n    def build(self):\n        return Simon()\n\n\nSimonApp().run()\n"), ('42_whack.py', 'Whack-a-mole', 'Tap the moles before they hide. Kivy game, runs in PyOut Lite.', '# WHACK-A-MOLE: tap the yellow square. 30 seconds. It speeds up. Wrong taps cost a point.\nimport random\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.metrics import sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.gridlayout import GridLayout\nfrom kivy.uix.label import Label\n\nOFF = (0.2, 0.22, 0.3, 1)\nON = (1, 0.85, 0.1, 1)\n\n\nclass Whack(BoxLayout):\n    def __init__(self, **kw):\n        super().__init__(orientation=\'vertical\', padding=10, spacing=10, **kw)\n        self.msg = Label(text=\'Press Start\', font_size=sp(22), size_hint=(1, None), height=sp(60))\n        self.add_widget(self.msg)\n        grid = GridLayout(cols=3, spacing=8)\n        self.holes = []\n        for i in range(12):\n            b = Button(background_normal=\'\', background_down=\'\', background_color=OFF)\n            b.bind(on_press=lambda w, i=i: self.hit(i))\n            grid.add_widget(b)\n            self.holes.append(b)\n        self.add_widget(grid)\n        start = Button(text=\'Start\', font_size=sp(20), size_hint=(1, None), height=sp(56))\n        start.bind(on_release=self.start)\n        self.add_widget(start)\n        self.running = False\n        self.ev_mole = self.ev_sec = None\n\n    def start(self, *a):\n        for ev in (self.ev_mole, self.ev_sec):\n            if ev is not None:\n                ev.cancel()\n        self.score, self.time_left, self.interval, self.lit = 0, 30, 0.9, None\n        self.running = True\n        self.show()\n        self.ev_sec = Clock.schedule_interval(self.second, 1)\n        self.next_mole(0)\n\n    def show(self):\n        self.msg.text = \'Score %d     Time %d\' % (self.score, self.time_left)\n\n    def next_mole(self, dt):\n        if not self.running:\n            return\n        if self.lit is not None:\n            self.holes[self.lit].background_color = OFF\n        self.lit = random.randrange(12)\n        self.holes[self.lit].background_color = ON\n        self.ev_mole = Clock.schedule_once(self.next_mole, self.interval)\n\n    def hit(self, i):\n        if not self.running:\n            return\n        if i == self.lit:\n            self.score += 1\n            self.interval = max(0.45, self.interval - 0.02)\n            self.holes[i].background_color = OFF\n            self.lit = None\n            self.ev_mole.cancel()\n            self.next_mole(0)\n        else:\n            self.score = max(0, self.score - 1)\n        self.show()\n\n    def second(self, dt):\n        self.time_left -= 1\n        if self.time_left <= 0:\n            self.running = False\n            if self.lit is not None:\n                self.holes[self.lit].background_color = OFF\n            self.msg.text = "Time\'s up! Score %d. Press Start." % self.score\n            return False\n        self.show()\n\n\nclass WhackApp(App):\n    def build(self):\n        return Whack()\n\n\nWhackApp().run()\n'), ('43_bounce.py', 'Bouncing balls', 'Tap to add balls that bounce around. Kivy, runs in PyOut Lite.', "# BOUNCY BALLS: tap anywhere to drop a ball. They fall, bounce off the walls and pile up.\nimport random\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.graphics import Color, Ellipse, Rectangle\nfrom kivy.metrics import sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.widget import Widget\n\n\nclass Pit(Widget):\n    def __init__(self, **kw):\n        super().__init__(**kw)\n        self.balls = []                      # each ball: [x, y, vx, vy, radius, (r, g, b)]\n        Clock.schedule_interval(self.update, 1 / 60.0)\n\n    def on_touch_down(self, touch):\n        if not self.collide_point(*touch.pos):\n            return False\n        r = random.randint(14, 34)\n        col = (random.uniform(0.3, 1), random.uniform(0.3, 1), random.uniform(0.3, 1))\n        self.balls.append([touch.x, touch.y, random.uniform(-250, 250), random.uniform(0, 300), r, col])\n        if len(self.balls) > 60:\n            self.balls.pop(0)\n        return True\n\n    def update(self, dt):\n        for b in self.balls:\n            b[3] -= 900 * dt                                   # gravity\n            b[0] += b[2] * dt\n            b[1] += b[3] * dt\n            r = b[4]\n            if b[0] < self.x + r:\n                b[0], b[2] = self.x + r, abs(b[2]) * 0.9\n            if b[0] > self.right - r:\n                b[0], b[2] = self.right - r, -abs(b[2]) * 0.9\n            if b[1] < self.y + r:\n                b[1], b[3] = self.y + r, abs(b[3]) * 0.8\n                b[2] *= 0.99\n            if b[1] > self.top - r:\n                b[1], b[3] = self.top - r, -abs(b[3]) * 0.8\n        self.canvas.clear()\n        with self.canvas:\n            Color(0.08, 0.09, 0.14)\n            Rectangle(pos=self.pos, size=self.size)\n            for x, y, vx, vy, r, col in self.balls:\n                Color(*col)\n                Ellipse(pos=(x - r, y - r), size=(2 * r, 2 * r))\n\n\nclass BounceApp(App):\n    def build(self):\n        root = BoxLayout(orientation='vertical')\n        pit = Pit()\n        root.add_widget(pit)\n        clear = Button(text='Clear', font_size=sp(18), size_hint=(1, None), height=sp(50))\n        clear.bind(on_release=lambda *a: pit.balls.clear())\n        root.add_widget(clear)\n        return root\n\n\nBounceApp().run()\n"), ('44_walker3d.py', '3D stick walker', 'A little 3D walker with a tiny random neural net. Kivy lines, no extra libraries.', '# 3D stick walker with a tiny neural network, pure Python + Kivy (no GPU tricks needed).\n# The 3D is done with maths: rotate the points, add perspective, draw lines.\n# Drag with your finger to turn the camera. Tap "New brain" for a new random walker.\nimport math\nimport random\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.graphics import Color, Ellipse, Line\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.widget import Widget\n\n\nclass TinyNet:\n    """2 inputs (time) -> 8 hidden (tanh) -> 6 outputs (joint angles)."""\n\n    def __init__(self):\n        r = random.uniform\n        self.w1 = [[r(-1, 1) for _ in range(8)] for _ in range(2)]\n        self.b1 = [r(-1, 1) for _ in range(8)]\n        self.w2 = [[r(-1, 1) for _ in range(6)] for _ in range(8)]\n        self.b2 = [r(-1, 1) for _ in range(6)]\n\n    def forward(self, x):\n        h = [math.tanh(sum(x[j] * self.w1[j][i] for j in range(2)) + self.b1[i]) for i in range(8)]\n        out = [sum(h[j] * self.w2[j][i] for j in range(8)) + self.b2[i] for i in range(6)]\n        return [0.9 * math.tanh(o) for o in out]          # keep the angles sensible (about +-50 degrees)\n\n\ndef limb(origin, angle, length):\n    """a straight limb that swings forward/back (x) and hangs down (z)"""\n    return (origin[0] + length * math.sin(angle), origin[1], origin[2] - length * math.cos(angle))\n\n\nclass Walker3D(Widget):\n    def __init__(self, **kw):\n        super().__init__(**kw)\n        self.brain = TinyNet()\n        self.t = 0.0\n        self.yaw = 0.6          # camera turn (radians)\n        self.auto = True\n        Clock.schedule_interval(self.update, 1 / 30.0)\n        self.bind(size=lambda *a: self.update(0))\n\n    def new_brain(self, *_):\n        self.brain = TinyNet()\n\n    def on_touch_down(self, touch):\n        if self.collide_point(*touch.pos):\n            self.auto = False\n        return super().on_touch_down(touch)\n\n    def on_touch_move(self, touch):\n        if self.collide_point(*touch.pos):\n            self.yaw += touch.dx * 0.01\n        return super().on_touch_move(touch)\n\n    # ---- 3D -> 2D\n    def project(self, p):\n        x, y, z = p\n        c, s = math.cos(self.yaw), math.sin(self.yaw)\n        x, y = x * c - y * s, x * s + y * c                  # turn around the vertical axis\n        tilt = 0.35                                          # look slightly from above\n        ct, st = math.cos(tilt), math.sin(tilt)\n        y, z = y * ct - (z - 0.9) * st, y * st + (z - 0.9) * ct   # tilt around the centre of the body\n        depth = 5.0 + y                                      # y is now "away from the camera"\n        f = min(self.width, self.height) * 1.9\n        k = f / depth\n        return self.center_x + x * k, self.center_y + z * k, depth\n\n    def update(self, dt):\n        if self.auto:\n            self.yaw += dt * 0.4\n        self.t += dt * 3.0\n        a = self.brain.forward([math.sin(self.t), math.cos(self.t)])\n\n        hip_c = (0.0, 0.0, 1.0)\n        sh_c = (0.0, 0.0, 1.6)\n        l_hip, r_hip = (0.0, 0.12, 1.0), (0.0, -0.12, 1.0)\n        l_sh, r_sh = (0.0, 0.22, 1.6), (0.0, -0.22, 1.6)\n        l_knee = limb(l_hip, a[0], 0.5)\n        r_knee = limb(r_hip, a[1], 0.5)\n        l_foot = limb(l_knee, a[0] - abs(a[2]), 0.5)          # shins only bend backwards\n        r_foot = limb(r_knee, a[1] - abs(a[3]), 0.5)\n        l_hand = limb(l_sh, a[4], 0.55)\n        r_hand = limb(r_sh, a[5], 0.55)\n        head = (0.0, 0.0, 1.85)\n\n        bones = [  # (from, to, colour, width)\n            (hip_c, sh_c, (0.3, 0.9, 0.3), 7),\n            (l_hip, r_hip, (0.3, 0.9, 0.3), 6),\n            (l_sh, r_sh, (0.3, 0.9, 0.3), 6),\n            (l_hip, l_knee, (0.9, 0.9, 0.3), 5), (l_knee, l_foot, (0.9, 0.9, 0.3), 5),\n            (r_hip, r_knee, (0.9, 0.6, 0.2), 5), (r_knee, r_foot, (0.9, 0.6, 0.2), 5),\n            (l_sh, l_hand, (0.3, 0.6, 0.95), 4), (r_sh, r_hand, (0.4, 0.5, 0.95), 4),\n        ]\n        floor = []\n        for i in range(-4, 5):                                # a grid on the floor\n            floor.append(((i * 0.5, -2.0, -0.6), (i * 0.5, 2.0, -0.6)))\n            floor.append(((-2.0, i * 0.5, -0.6), (2.0, i * 0.5, -0.6)))\n\n        self.canvas.clear()\n        with self.canvas:\n            Color(0.35, 0.35, 0.45)\n            for p, q in floor:\n                x1, y1, _ = self.project(p)\n                x2, y2, _ = self.project(q)\n                Line(points=[x1, y1, x2, y2], width=1)\n            items = []                                        # far things first (painter\'s order)\n            for p, q, col, w in bones:\n                x1, y1, d1 = self.project(p)\n                x2, y2, d2 = self.project(q)\n                items.append(((d1 + d2) / 2, \'bone\', (x1, y1, x2, y2), col, w))\n            hx, hy, hd = self.project(head)\n            items.append((hd, \'head\', (hx, hy), (1.0, 0.8, 0.6), 0))\n            for d, kind, pts, col, w in sorted(items, key=lambda i: -i[0]):\n                Color(*col)\n                if kind == \'bone\':\n                    Line(points=list(pts), width=w, cap=\'round\')\n                else:\n                    r = min(self.width, self.height) * 0.045\n                    Ellipse(pos=(pts[0] - r, pts[1] - r), size=(2 * r, 2 * r))\n\n\nclass WalkerApp(App):\n    def build(self):\n        root = BoxLayout(orientation=\'vertical\')\n        self.w = Walker3D()\n        root.add_widget(self.w)\n        b = Button(text=\'New brain\', size_hint=(1, None), height=110)\n        b.bind(on_release=self.w.new_brain)\n        root.add_widget(b)\n        return root\n\n\nWalkerApp().run()\n'), ('45_digit_draw.py', 'Draw a digit (AI)', 'Draw 0-9 with your finger and a scikit-learn model guesses it. Open the Desktop tab first.', '# pyout: desktop\n# DRAW A DIGIT: draw a number 0-9 with your finger, a scikit-learn model guesses it.\n# (the line above keeps this app inside PyOut, because PyOut Lite has no scikit-learn)\nimport threading\nimport warnings\n\nimport numpy as np\nfrom sklearn import datasets\nfrom sklearn.svm import SVC\n\nwarnings.filterwarnings(\'ignore\', category=FutureWarning)      # scikit-learn 1.9 grumbles about probability=True; it still works\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.graphics import Color, Line, Rectangle\nfrom kivy.metrics import dp, sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.label import Label\nfrom kivy.uix.widget import Widget\n\n\n# --- brain ---------------------------------------------------------------\ndef train():\n    d = datasets.load_digits()\n    X = d.images.reshape(len(d.images), -1)\n    model = SVC(gamma=0.001, probability=True)\n    model.fit(X, d.target)\n    return model\n\n\ndef strokes_to_8x8(strokes):\n    """strokes = list of lists of (x, y) touch points -> an 8x8 picture like the training digits (values 0..16)"""\n    pts = [p for s in strokes for p in s]\n    if len(pts) < 3:\n        return None\n    xs = [p[0] for p in pts]\n    ys = [p[1] for p in pts]\n    size = max(max(xs) - min(xs), max(ys) - min(ys))\n    if size < 8:\n        return None\n    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2\n    k = 22.0 / size                                    # the digit fills about 22 of 32 cells, centred\n    grid = np.zeros((32, 32))\n    rr, cc = np.mgrid[0:32, 0:32]\n    for s in strokes:\n        for (x1, y1), (x2, y2) in zip(s, s[1:] if len(s) > 1 else s):\n            n = max(1, int(max(abs(x2 - x1), abs(y2 - y1)) * k * 2))\n            for t in np.linspace(0, 1, n + 1):\n                col = 16 + (x1 + (x2 - x1) * t - cx) * k\n                row = 16 - (y1 + (y2 - y1) * t - cy) * k          # touch y goes up, picture rows go down\n                r0, r1 = int(row) - 5, int(row) + 6\n                c0, c1 = int(col) - 5, int(col) + 6\n                if r1 < 0 or c1 < 0 or r0 > 31 or c0 > 31:\n                    continue\n                r0, c0 = max(r0, 0), max(c0, 0)\n                sub = (rr[r0:r1, c0:c1] + .5 - row) ** 2 + (cc[r0:r1, c0:c1] + .5 - col) ** 2\n                grid[r0:r1, c0:c1] = np.maximum(grid[r0:r1, c0:c1], np.clip(3.5 - np.sqrt(sub), 0, 1))\n    img = grid.reshape(8, 4, 8, 4).mean(axis=(1, 3))\n    m = img.max()\n    return None if m <= 0 else img / m * 16\n\n\ndef guess(model, strokes):\n    img = strokes_to_8x8(strokes)\n    if img is None:\n        return None\n    p = model.predict_proba(img.reshape(1, -1))[0]\n    best = np.argsort(p)[::-1][:3]\n    return [(int(model.classes_[i]), float(p[i])) for i in best]\n\n\n# --- app -----------------------------------------------------------------\nclass Pad(Widget):\n    def __init__(self, on_done, **kw):\n        super().__init__(**kw)\n        self.on_done = on_done\n        self.strokes = []\n        self.bind(size=self.redraw, pos=self.redraw)\n\n    def redraw(self, *a):\n        self.canvas.clear()\n        with self.canvas:\n            Color(0.04, 0.05, 0.08)\n            Rectangle(pos=self.pos, size=self.size)\n            Color(1, 1, 1)\n            for s in self.strokes:\n                if len(s) > 1:\n                    Line(points=[c for p in s for c in p], width=dp(9), cap=\'round\', joint=\'round\')\n\n    def clear(self):\n        self.strokes = []\n        self.redraw()\n\n    def on_touch_down(self, touch):\n        if not self.collide_point(*touch.pos):\n            return False\n        self.strokes.append([(touch.x, touch.y)])\n        self.redraw()\n        return True\n\n    def on_touch_move(self, touch):\n        if self.strokes and self.collide_point(*touch.pos):\n            self.strokes[-1].append((touch.x, touch.y))\n            self.redraw()\n            return True\n        return False\n\n    def on_touch_up(self, touch):\n        if self.strokes:\n            self.on_done()\n            return True\n        return False\n\n\nclass DigitApp(App):\n    def build(self):\n        self.model = None\n        root = BoxLayout(orientation=\'vertical\', padding=8, spacing=8)\n        self.msg = Label(text=\'Learning the digits...\', font_size=sp(22), size_hint=(1, None), height=sp(90))\n        root.add_widget(self.msg)\n        self.pad = Pad(on_done=self.ask)\n        root.add_widget(self.pad)\n        bar = BoxLayout(size_hint=(1, None), height=sp(56), spacing=8)\n        b1 = Button(text=\'Guess\', font_size=sp(18))\n        b1.bind(on_release=lambda *a: self.ask())\n        b2 = Button(text=\'Clear\', font_size=sp(18))\n        b2.bind(on_release=lambda *a: self.wipe())\n        bar.add_widget(b1)\n        bar.add_widget(b2)\n        root.add_widget(bar)\n        threading.Thread(target=self.learn, daemon=True).start()\n        return root\n\n    def learn(self):\n        m = train()\n        Clock.schedule_once(lambda dt: self.ready(m), 0)\n\n    def ready(self, m):\n        self.model = m\n        self.msg.text = \'Draw a digit (0-9) with your finger\'\n\n    def wipe(self):\n        self.pad.clear()\n        self.msg.text = \'Draw a digit (0-9) with your finger\' if self.model else \'Learning the digits...\'\n\n    def ask(self):\n        if self.model is None:\n            return\n        r = guess(self.model, self.pad.strokes)\n        if r is None:\n            self.msg.text = \'Draw a bigger digit\'\n            return\n        top, rest = r[0], r[1:]\n        self.msg.text = \'I think it is  %d   (%d%%)\\nthen: %s\' % (top[0], round(top[1] * 100), \'   \'.join(\'%d (%d%%)\' % (d, round(p * 100)) for d, p in rest))\n\n\nDigitApp().run()\n'), ('46_myfont.py', 'MyFont: draw your own font', 'Draw every letter, press Build font and get a real .ttf font file. Open the Desktop tab first.', '# pyout: desktop\n# MyFont - draw your own letters with your finger, get a real .ttf font file.\n# Needs: fonttools  (pip install fonttools)   Run it in PyOut\'s Desktop tab.\n#\n# 1) Draw each letter (guide lines show baseline / x-height / capital height)\n# 2) Press "Build font"  -> MyFont.ttf  (also copied to /sdcard/Download)\n# 3) "Type test" lets you type with an on-screen keyboard in YOUR font\n#    and save the text as a picture.\n# Your drawings are saved, so you can come back later and continue.\nimport os, json, math, shutil, time\n\nfrom kivy.app import App\nfrom kivy.clock import Clock\nfrom kivy.core.text import LabelBase\nfrom kivy.graphics import Color, Line, Rectangle\nfrom kivy.metrics import dp, sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.gridlayout import GridLayout\nfrom kivy.uix.label import Label\nfrom kivy.uix.screenmanager import ScreenManager, Screen\nfrom kivy.uix.scrollview import ScrollView\nfrom kivy.uix.widget import Widget\n\nDIR = os.path.expanduser("~/pyout_projects/myfont")\nSAVE = os.path.join(DIR, "glyphs.json")\nos.makedirs(DIR, exist_ok=True)\n\nCHARS = (list("abcdefghijklmnopqrstuvwxyz") + list("0123456789") +\n         list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + list(".,!?\'-"))\n\n# ---- font geometry (font units, 1000 per em) -------------------------------\nUPM = 1000\nCAP = 700            # capital height\nSCALE = 1400.0       # font units per "pad height"  (pad height = 0.5 * 1400 = CAP above baseline)\nBASE_N = 0.30        # baseline, as a fraction of pad height\nXH_N = 0.64          # x-height guide\nCAP_N = 0.80         # capital-height guide\nSTROKE = 56          # pen width in font units\nHW = STROKE / 2.0\nBEARING = 60\nSPACE_ADV = 380\n\n\n# ---- turning strokes into font outlines ------------------------------------\ndef _area(pts):\n    a = 0.0\n    for i in range(len(pts)):\n        x1, y1 = pts[i]\n        x2, y2 = pts[(i + 1) % len(pts)]\n        a += x1 * y2 - x2 * y1\n    return a / 2.0\n\n\ndef _clockwise(pts):                       # TrueType outer contours are clockwise\n    return pts if _area(pts) < 0 else pts[::-1]\n\n\ndef _disc(cx, cy, r, n=10):\n    return _clockwise([(cx + r * math.cos(2 * math.pi * i / n),\n                        cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)])\n\n\ndef stroke_contours(stroke):\n    """stroke = list of (x, y) in font units -> list of polygons."""\n    pts = [stroke[0]]\n    for p in stroke[1:]:                    # drop points that are too close together\n        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) >= 14:\n            pts.append(p)\n    polys = [_disc(pts[0][0], pts[0][1], HW)]\n    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):\n        dx, dy = x2 - x1, y2 - y1\n        d = math.hypot(dx, dy) or 1.0\n        nx, ny = -dy / d * HW, dx / d * HW\n        polys.append(_clockwise([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),\n                                 (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]))\n        polys.append(_disc(x2, y2, HW))\n    return polys\n\n\ndef glyph_from_strokes(strokes_n):\n    """normalised pad strokes -> (polygons, advance)  or (None, None) if empty."""\n    strokes = [[(nx * SCALE, (ny - BASE_N) * SCALE) for nx, ny in s] for s in strokes_n if s]\n    if not strokes:\n        return None, None\n    xs = [x for s in strokes for x, _ in s]\n    shift = BEARING + HW - min(xs)          # leftmost ink sits at BEARING\n    polys = []\n    for s in strokes:\n        polys += stroke_contours([(x + shift, y) for x, y in s])\n    width = max(x for p in polys for x, _ in p)\n    return polys, int(round(width + BEARING))\n\n\ndef build_ttf(glyphs, path, family="MyFont", reuse_lower_for_upper=True):\n    """glyphs: {char: strokes_n}. Writes a TrueType font. Returns number of letters."""\n    from fontTools.fontBuilder import FontBuilder\n    from fontTools.pens.ttGlyphPen import TTGlyphPen\n\n    data = {c: s for c, s in glyphs.items() if s and any(s)}\n    if reuse_lower_for_upper:               # capitals you did not draw use your small letters\n        for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":\n            if c not in data and c.lower() in data:\n                data[c] = data[c.lower()]\n    order, cmap, glyf, metrics = [".notdef", "space"], {32: "space"}, {}, {}\n\n    pen = TTGlyphPen(None)                  # .notdef = a plain box\n    for pts in ([(50, 0), (50, 700), (450, 700), (450, 0)], [(90, 40), (410, 40), (410, 660), (90, 660)]):\n        pen.moveTo(pts[0])\n        for p in pts[1:]:\n            pen.lineTo(p)\n        pen.closePath()\n    glyf[".notdef"], metrics[".notdef"] = pen.glyph(), (500, 50)\n    glyf["space"], metrics["space"] = TTGlyphPen(None).glyph(), (SPACE_ADV, 0)\n\n    count = 0\n    for ch, strokes_n in data.items():\n        polys, adv = glyph_from_strokes(strokes_n)\n        if not polys:\n            continue\n        name = "uni%04X" % ord(ch)\n        pen = TTGlyphPen(None)\n        for poly in polys:\n            ip = [(int(round(x)), int(round(y))) for x, y in poly]\n            pen.moveTo(ip[0])\n            for p in ip[1:]:\n                pen.lineTo(p)\n            pen.closePath()\n        glyf[name] = pen.glyph()\n        metrics[name] = (adv, BEARING)\n        order.append(name)\n        cmap[ord(ch)] = name\n        count += 1\n\n    fb = FontBuilder(UPM, isTTF=True)\n    fb.setupGlyphOrder(order)\n    fb.setupCharacterMap(cmap)\n    fb.setupGlyf(glyf)\n    fb.setupHorizontalMetrics(metrics)\n    fb.setupHorizontalHeader(ascent=850, descent=-350)\n    fb.setupNameTable({"familyName": family, "styleName": "Regular"})\n    fb.setupOS2(sTypoAscender=850, sTypoDescender=-350, usWinAscent=850, usWinDescent=350,\n                sxHeight=480, sCapHeight=CAP)\n    fb.setupPost()\n    fb.save(path)\n    return count\n\n\n# ---- the drawing pad -------------------------------------------------------\nclass Pad(Widget):\n    def __init__(self, **kw):\n        super().__init__(**kw)\n        self.strokes = []                    # list of lists of (nx, ny); both divided by pad HEIGHT\n        self.cur = None\n        self.on_done = None\n        self.bind(pos=self.redraw, size=self.redraw)\n\n    def to_n(self, x, y):\n        return ((x - self.x) / self.height, (y - self.y) / self.height)\n\n    def load(self, strokes):\n        self.strokes = [list(map(tuple, s)) for s in strokes]\n        self.redraw()\n\n    def redraw(self, *a):\n        self.canvas.clear()\n        H = self.height\n        with self.canvas:\n            Color(0.08, 0.09, 0.11, 1)\n            Rectangle(pos=self.pos, size=self.size)\n            for frac, rgb in ((BASE_N, (0.30, 0.75, 0.45)), (XH_N, (0.30, 0.45, 0.80)),\n                              (CAP_N, (0.80, 0.55, 0.25))):\n                Color(*rgb, 0.7)\n                y = self.y + frac * H\n                Line(points=[self.x, y, self.right, y], width=1)\n            Color(1, 1, 1, 1)\n            w = max(dp(2), STROKE / SCALE * H)          # what you see is what you get\n            for s in self.strokes:\n                pts = []\n                for nx, ny in s:\n                    pts += [self.x + nx * H, self.y + ny * H]\n                if len(pts) == 2:\n                    pts += pts                          # a dot\n                Line(points=pts, width=w / 2.0, cap="round", joint="round")\n\n    def on_touch_down(self, t):\n        if not self.collide_point(*t.pos):\n            return False\n        t.grab(self)\n        self.cur = [self.to_n(*t.pos)]\n        self.strokes.append(self.cur)\n        self.redraw()\n        return True\n\n    def on_touch_move(self, t):\n        if t.grab_current is self and self.cur is not None:\n            self.cur.append(self.to_n(*t.pos))\n            self.redraw()\n            return True\n\n    def on_touch_up(self, t):\n        if t.grab_current is self:\n            t.ungrab(self)\n            self.cur = None\n            if self.on_done:\n                self.on_done()\n            return True\n\n\ndef btn(text, cb, color=(0.22, 0.24, 0.30, 1)):\n    b = Button(text=text, font_size=sp(15), background_normal="", background_color=color)\n    b.bind(on_release=lambda *_: cb())\n    return b\n\n\nclass MyFontApp(App):\n    def build(self):\n        self.glyphs = {}\n        try:\n            self.glyphs = json.load(open(SAVE))\n        except Exception:\n            pass\n        self.i = 0\n        self.font_n = 0\n        self.font_name = None\n        self.typed = ""\n\n        self.sm = ScreenManager()\n        self.sm.add_widget(self._draw_screen())\n        self.sm.add_widget(self._type_screen())\n        self.show_char()\n        return self.sm\n\n    # --- drawing screen ---\n    def _draw_screen(self):\n        s = Screen(name="draw")\n        root = BoxLayout(orientation="vertical", padding=dp(6), spacing=dp(4))\n        self.head = Label(font_size=sp(22), size_hint_y=None, height=dp(46), markup=True)\n        self.pad = Pad()\n        self.pad.on_done = self.autosave\n        r1 = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))\n        for t, cb in (("Undo", self.undo), ("Clear", self.clear), ("< Prev", self.prev),\n                      ("Next >", self.next)):\n            r1.add_widget(btn(t, cb))\n        r2 = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))\n        r2.add_widget(btn("Build font", self.build_font, (0.15, 0.45, 0.25, 1)))\n        r2.add_widget(btn("Type test", self.open_type, (0.20, 0.35, 0.60, 1)))\n        self.status = Label(font_size=sp(12), size_hint_y=None, height=dp(52), color=(0.8, 0.8, 0.8, 1),\n                            halign="left", valign="middle")\n        self.status.bind(size=lambda w, v: setattr(w, "text_size", (v[0] - dp(8), v[1])))\n        for w in (self.head, self.pad, r1, r2, self.status):\n            root.add_widget(w)\n        s.add_widget(root)\n        return s\n\n    def done_count(self):\n        return sum(1 for c in CHARS if self.glyphs.get(c))\n\n    def show_char(self):\n        self.show_char_title()\n        self.pad.load(self.glyphs.get(CHARS[self.i], []))\n\n    def autosave(self):\n        ch = CHARS[self.i]\n        self.glyphs[ch] = [[list(p) for p in s] for s in self.pad.strokes]\n        try:\n            json.dump(self.glyphs, open(SAVE, "w"))\n        except Exception as e:\n            self.status.text = "could not save: %s" % e\n        self.show_char_title()\n\n    def show_char_title(self):\n        ch = CHARS[self.i]\n        self.head.text = "Draw:  [b][size=%d]%s[/size][/b]    %d/%d   (done %d)" % (\n            int(sp(34)), ch, self.i + 1, len(CHARS), self.done_count())\n\n    def undo(self):\n        if self.pad.strokes:\n            self.pad.strokes.pop()\n            self.pad.redraw()\n            self.autosave()\n\n    def clear(self):\n        self.pad.strokes = []\n        self.pad.redraw()\n        self.autosave()\n\n    def next(self):\n        self.i = (self.i + 1) % len(CHARS)\n        self.show_char()\n\n    def prev(self):\n        self.i = (self.i - 1) % len(CHARS)\n        self.show_char()\n\n    def build_font(self):\n        if self.done_count() == 0:\n            self.status.text = "Draw at least one letter first"\n            return\n        self.font_n += 1\n        path = os.path.join(DIR, "MyFont_%d_%d.ttf" % (int(time.time()), self.font_n))\n        try:\n            n = build_ttf(self.glyphs, path)\n        except ImportError:\n            self.status.text = "Need fonttools:  pip install fonttools"\n            return\n        except Exception as e:\n            self.status.text = "Build failed: %s" % e\n            return\n        self.font_name = "MyFont%d" % self.font_n\n        LabelBase.register(name=self.font_name, fn_regular=path)\n        stable = os.path.join(DIR, "MyFont.ttf")\n        shutil.copy(path, stable)\n        msg = "Font built with %d letters.  %s" % (n, stable)\n        try:\n            shutil.copy(path, "/sdcard/Download/MyFont.ttf")\n            msg += "\\nAlso: /sdcard/Download/MyFont.ttf"\n        except Exception:\n            msg += "\\n(could not copy to Downloads)"\n        self.status.text = msg\n\n    # --- type test screen ---\n    def _type_screen(self):\n        s = Screen(name="type")\n        self.troot = BoxLayout(orientation="vertical", padding=dp(6), spacing=dp(4))\n        s.add_widget(self.troot)\n        return s\n\n    def open_type(self):\n        if not self.font_name:\n            self.build_font()\n            if not self.font_name:\n                return\n        self.typed = ""\n        self.troot.clear_widgets()\n        self.out = Label(text="", font_name=self.font_name, font_size=sp(44), color=(1, 1, 1, 1),\n                         halign="left", valign="top", size_hint_y=0.38)\n        self.out.bind(size=lambda w, v: setattr(w, "text_size", (v[0] - dp(16), v[1] - dp(12))))\n        with self.out.canvas.before:\n            Color(0.08, 0.09, 0.11, 1)\n            self._bg = Rectangle(pos=self.out.pos, size=self.out.size)\n        self.out.bind(pos=lambda w, v: setattr(self._bg, "pos", v),\n                      size=lambda w, v: setattr(self._bg, "size", v))\n        self.troot.add_widget(self.out)\n\n        have = [c for c in CHARS if self.glyphs.get(c)]\n        have += [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in have and c.lower() in have]\n        grid = GridLayout(cols=8, spacing=dp(3), size_hint_y=None, row_default_height=dp(46),\n                          row_force_default=True)\n        grid.bind(minimum_height=grid.setter("height"))\n        for c in have:\n            grid.add_widget(btn(c, lambda c=c: self.key(c)))\n        sv = ScrollView(size_hint_y=0.42)\n        sv.add_widget(grid)\n        self.troot.add_widget(sv)\n        row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))\n        for t, cb in (("Space", lambda: self.key(" ")), ("Del", self.delkey),\n                      ("Clear", self.clear_text), ("Save pic", self.save_pic), ("Back", self.back)):\n            row.add_widget(btn(t, cb))\n        self.troot.add_widget(row)\n        self.tmsg = Label(font_size=sp(12), size_hint_y=None, height=dp(44), color=(0.8, 0.8, 0.8, 1),\n                          halign="left", valign="middle")\n        self.tmsg.bind(size=lambda w, v: setattr(w, "text_size", (v[0] - dp(8), v[1])))\n        self.troot.add_widget(self.tmsg)\n        self.sm.current = "type"\n\n    def key(self, c):\n        self.typed += c\n        self.out.text = self.typed\n\n    def delkey(self):\n        self.typed = self.typed[:-1]\n        self.out.text = self.typed\n\n    def clear_text(self):\n        self.typed = ""\n        self.out.text = ""\n\n    def save_pic(self):\n        p = os.path.join(DIR, "my_text.png")\n        try:\n            self.out.export_to_png(p)\n            msg = p\n            try:\n                shutil.copy(p, "/sdcard/Download/my_text.png")\n                msg += "\\nAlso: /sdcard/Download/my_text.png"\n            except Exception:\n                pass\n            self.tmsg.text = "Saved " + msg\n        except Exception as e:\n            self.tmsg.text = "could not save picture: %s" % e\n\n    def back(self):\n        self.sm.current = "draw"\n\n\nif __name__ == "__main__":\n    MyFontApp().run()\n'), ('47_sound_numpy.py', 'Sound with NumPy', 'Beeps, a scale, a chord, a laser and a tune, made from NumPy numbers and played through the app.', '# Sound test with NumPy in PyOut. Run it in PyOut (not Lite). The sound plays through the PyOut app,\n# so turn the phone volume up and keep the PyOut app on screen.\nimport numpy as np\nimport sounddevice as sd            # PyOut gives you a sounddevice that plays in the app\n\nSR = 22050                           # samples per second\n\n\ndef tone(freq, secs=0.4, vol=0.5):\n    t = np.linspace(0, secs, int(SR * secs), endpoint=False)\n    wave = np.sin(2 * np.pi * freq * t)\n    env = np.minimum(1, t * 40) * np.minimum(1, (secs - t) * 20)      # no clicks at start and end\n    return (vol * wave * env).astype(np.float32)\n\n\ndef play(data):\n    sd.play(data, SR)\n    sd.wait()                        # wait until it has finished\n\n\nprint("1) one beep, 440 Hz (the note A)")\nplay(tone(440, 0.6))\n\nprint("2) the C major scale")\nscale = [261.63, 293.66, 329.63, 349.23, 392.00, 440.00, 493.88, 523.25]\nplay(np.concatenate([tone(f, 0.35) for f in scale]))\n\nprint("3) a chord: C + E + G together")\nplay(tone(261.63, 1.0, 0.3) + tone(329.63, 1.0, 0.3) + tone(392.00, 1.0, 0.3))\n\nprint("4) a laser (the pitch slides down)")\nt = np.linspace(0, 0.5, int(SR * 0.5), endpoint=False)\nfreq = 1500 * np.exp(-5 * t)\nplay((0.5 * np.sin(2 * np.pi * np.cumsum(freq) / SR) * (1 - t / 0.5)).astype(np.float32))\n\nprint("5) twinkle twinkle little star")\nC, D, E, F, G, A = 261.63, 293.66, 329.63, 349.23, 392.00, 440.00\ntune = [(C, 1), (C, 1), (G, 1), (G, 1), (A, 1), (A, 1), (G, 2), (F, 1), (F, 1), (E, 1), (E, 1), (D, 1), (D, 1), (C, 2)]\nplay(np.concatenate([np.concatenate([tone(f, 0.28 * n, 0.5), np.zeros(int(SR * 0.04), np.float32)]) for f, n in tune]))\nprint("done")\n'), ('48_sound_pad.py', 'Sound pad', 'Eight notes and six effects as buttons. Kivy, makes its own sounds. Best in PyOut Lite.', '# Sound pad: one file, no .wav files needed. It makes its own notes with code and plays them.\n# Works inside PyOut Lite (the phone has a speaker). In PyOut\'s Desktop tab there is no sound device,\n# so the buttons will say "no sound here".\n# Based on Kivy\'s audio example, but self-contained.\nimport math\nimport os\nimport struct\nimport tempfile\nimport wave\n\nfrom kivy.app import App\nfrom kivy.core.audio import SoundLoader\nfrom kivy.metrics import dp, sp\nfrom kivy.uix.boxlayout import BoxLayout\nfrom kivy.uix.button import Button\nfrom kivy.uix.gridlayout import GridLayout\nfrom kivy.uix.label import Label\nfrom kivy.uix.slider import Slider\n\nRATE = 22050\nNOTES = [(\'C\', 261.63), (\'D\', 293.66), (\'E\', 329.63), (\'F\', 349.23), (\'G\', 392.00), (\'A\', 440.00),\n         (\'B\', 493.88), (\'C high\', 523.25)]\nOTHER = [(\'Beep\', 880, 0.12, \'sine\'), (\'Buzz\', 110, 0.35, \'square\'), (\'Laser\', 1200, 0.35, \'sweep\'),\n         (\'Drop\', 600, 0.45, \'down\'), (\'Chirp\', 500, 0.30, \'up\'), (\'Low\', 80, 0.5, \'sine\')]\n\n\ndef make_wav(path, freq, secs=0.5, kind=\'sine\'):\n    n = int(RATE * secs)\n    frames = bytearray()\n    phase = 0.0\n    for i in range(n):\n        t = i / float(n)\n        f = freq\n        if kind == \'sweep\':\n            f = freq * (1.0 - 0.8 * t)\n        elif kind == \'down\':\n            f = freq * (1.0 - 0.7 * t)\n        elif kind == \'up\':\n            f = freq * (1.0 + 1.5 * t)\n        phase += 2 * math.pi * f / RATE\n        s = math.sin(phase)\n        if kind == \'square\':\n            s = 1.0 if s >= 0 else -1.0\n        env = min(1.0, t * 30) * (1.0 - t) ** 1.5          # quick attack, smooth fade\n        frames += struct.pack(\'<h\', int(s * env * 22000))\n    with wave.open(path, \'wb\') as w:\n        w.setnchannels(1)\n        w.setsampwidth(2)\n        w.setframerate(RATE)\n        w.writeframes(bytes(frames))\n\n\nclass SoundPad(App):\n    def build(self):\n        self.dir = tempfile.mkdtemp(prefix=\'soundpad_\')\n        self.sounds = {}\n        self.volume = 1.0\n        root = BoxLayout(orientation=\'vertical\', padding=dp(8), spacing=dp(6))\n        self.info = Label(text=\'Tap a button to play it\', font_size=sp(16), size_hint_y=None, height=dp(36))\n        root.add_widget(self.info)\n        grid = GridLayout(cols=2, spacing=dp(6))\n        for name, f in NOTES:\n            grid.add_widget(self.button(name, f, 0.5, \'sine\', (0.2, 0.45, 0.8, 1)))\n        for name, f, secs, kind in OTHER:\n            grid.add_widget(self.button(name, f, secs, kind, (0.8, 0.45, 0.2, 1)))\n        root.add_widget(grid)\n        vol = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))\n        vol.add_widget(Label(text=\'Volume\', size_hint_x=0.25, font_size=sp(15)))\n        slider = Slider(min=0, max=1, value=1.0)\n        slider.bind(value=lambda w, v: setattr(self, \'volume\', v))\n        vol.add_widget(slider)\n        root.add_widget(vol)\n        return root\n\n    def button(self, name, freq, secs, kind, color):\n        b = Button(text=name, font_size=sp(20), background_normal=\'\', background_color=color)\n        b.bind(on_press=lambda *_: self.play(name, freq, secs, kind))\n        return b\n\n    def play(self, name, freq, secs, kind):\n        snd = self.sounds.get(name)\n        if snd is None:\n            path = os.path.join(self.dir, name.replace(\' \', \'_\') + \'.wav\')\n            if not os.path.exists(path):\n                make_wav(path, freq, secs, kind)\n            snd = SoundLoader.load(path)\n            self.sounds[name] = snd\n        if snd is None:\n            self.info.text = \'no sound here (no audio player). Use PyOut Lite on the phone.\'\n            return\n        if snd.state != \'stop\':\n            snd.stop()\n        snd.volume = self.volume\n        snd.play()\n        self.info.text = \'Playing: %s\' % name\n\n\nSoundPad().run()\n'), ('49_squares.py', 'Square finder (OpenCV)', 'Finds squares and rectangles in test pictures it draws itself, or in your own photo.', '\'\'\'\nSquare detector (fixed for PyOut: the original needed ../data/pic*.png, which you don\'t have).\nIt now makes its own test pictures: a square, a rectangle, a tilted square, a triangle and a circle.\nIt finds every shape with four right angles (squares AND rectangles, plus the picture border).\nYour own photos:  python squares.py /sdcard/Download/photo.jpg\nPress any key (Esc to quit) to go to the next picture.\n\'\'\'\nimport sys\nimport numpy as np\nimport cv2 as cv\n\n\ndef angle_cos(p0, p1, p2):\n    d1, d2 = (p0 - p1).astype(\'float\'), (p2 - p1).astype(\'float\')\n    return abs(np.dot(d1, d2) / np.sqrt(np.dot(d1, d1) * np.dot(d2, d2)))\n\n\ndef find_squares(img):\n    img = cv.GaussianBlur(img, (5, 5), 0)\n    squares = []\n    for gray in cv.split(img):\n        for thrs in range(0, 255, 26):\n            if thrs == 0:\n                bin = cv.Canny(gray, 0, 50, apertureSize=5)\n                bin = cv.dilate(bin, None)\n            else:\n                _retval, bin = cv.threshold(gray, thrs, 255, cv.THRESH_BINARY)\n            contours, _hierarchy = cv.findContours(bin, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)\n            for cnt in contours:\n                cnt_len = cv.arcLength(cnt, True)\n                cnt = cv.approxPolyDP(cnt, 0.02 * cnt_len, True)\n                if len(cnt) == 4 and cv.contourArea(cnt) > 1000 and cv.isContourConvex(cnt):\n                    cnt = cnt.reshape(-1, 2)\n                    max_cos = np.max([angle_cos(cnt[i], cnt[(i + 1) % 4], cnt[(i + 2) % 4]) for i in range(4)])\n                    if max_cos < 0.1:\n                        squares.append(cnt)\n    return squares\n\n\ndef make_pictures():\n    """Two test pictures made with code."""\n    a = np.full((480, 640, 3), 235, np.uint8)\n    cv.rectangle(a, (40, 40), (190, 190), (200, 60, 60), -1)         # square\n    cv.rectangle(a, (260, 60), (470, 170), (60, 160, 60), -1)        # rectangle\n    cv.fillPoly(a, [np.array([[540, 200], [620, 330], [460, 330]])], (60, 60, 200))   # triangle (NOT a square)\n    cv.circle(a, (120, 350), 70, (160, 60, 160), -1)                 # circle (NOT a square)\n    tilted = cv.boxPoints(((330, 350), (120, 120), 30)).astype(np.int32)\n    cv.fillPoly(a, [tilted], (30, 140, 200))                         # tilted square\n    b = np.full((480, 640, 3), 40, np.uint8)\n    for i, (x, y, s) in enumerate([(60, 60, 100), (240, 120, 160), (460, 80, 120), (120, 300, 140)]):\n        cv.rectangle(b, (x, y), (x + s, y + s), (90 + 40 * i, 200, 255 - 50 * i), -1)\n    cv.circle(b, (480, 350), 80, (220, 220, 220), -1)\n    return [("test picture 1", a), ("test picture 2", b)]\n\n\ndef main(argv):\n    if argv:\n        pics = []\n        for fn in argv:\n            img = cv.imread(fn)\n            if img is None:\n                print("could not open", fn)\n            else:\n                pics.append((fn, img))\n    else:\n        pics = make_pictures()\n\n    for name, img in pics:\n        squares = find_squares(img)\n        print(name, "->", len(squares), "square detections (the same square can be found several times)")\n        cv.drawContours(img, squares, -1, (0, 255, 0), 3)\n        cv.imshow(\'squares\', img)\n        if cv.waitKey() == 27:\n            break\n    print(\'Done\')\n\n\nif __name__ == \'__main__\':\n    print(__doc__)\n    main(sys.argv[1:])\n    cv.destroyAllWindows()\n'), ('50_picture_border.py', 'Picture borders (OpenCV)', 'Add colored or mirrored borders to a photo. Keys: c, r, Esc.', '"""\ncopyMakeBorder demo (fixed for PyOut: uses a photo that comes with scikit-learn).\nKeys: c = random coloured border, r = replicated border, Esc = quit.\nUse your own photo:  python copy_make_border.py /sdcard/Download/photo.jpg\n"""\nimport sys\nfrom random import randint\nimport cv2 as cv\n\n\ndef load_image(argv):\n    if argv:                                           # your own file\n        src = cv.imread(argv[0], cv.IMREAD_COLOR)\n        if src is None:\n            print("Error opening image:", argv[0])\n        return src\n    from sklearn.datasets import load_sample_image    # built-in photo, no download\n    return cv.cvtColor(load_sample_image("china.jpg"), cv.COLOR_RGB2BGR)\n\n\ndef main(argv):\n    borderType = cv.BORDER_CONSTANT\n    window_name = "copyMakeBorder Demo"\n\n    src = load_image(argv)\n    if src is None:\n        return -1\n\n    print("\\n copyMakeBorder Demo:\\n --------------------\\n"\n          " ** Press \'c\' to set the border to a random constant value\\n"\n          " ** Press \'r\' to set the border to be replicated\\n"\n          " ** Press \'ESC\' to exit the program")\n\n    cv.namedWindow(window_name, cv.WINDOW_AUTOSIZE)\n    top = int(0.05 * src.shape[0])\n    bottom = top\n    left = int(0.05 * src.shape[1])\n    right = left\n\n    while True:\n        value = [randint(0, 255), randint(0, 255), randint(0, 255)]\n        dst = cv.copyMakeBorder(src, top, bottom, left, right, borderType, None, value)\n        cv.imshow(window_name, dst)\n        c = cv.waitKey(500)\n        if c == 27:\n            break\n        elif c == 99:            # \'c\'\n            borderType = cv.BORDER_CONSTANT\n        elif c == 114:           # \'r\'\n            borderType = cv.BORDER_REPLICATE\n    return 0\n\n\nif __name__ == "__main__":\n    main(sys.argv[1:])\n')]                                      # PROJECTS
SAMPLES = [('micropython.py', '# micropython\n# The first line above makes PyOut run this file with real MicroPython.\nimport sys\nprint("Hello from", sys.implementation.name, sys.implementation.version)\ntry:\n    import gc\n    print("free memory:", gc.mem_free())\nexcept Exception:\n    pass\nfor i in range(5):\n    print(i, "squared is", i * i)\nname = input("Your name? ")\nprint("Hi", name)\n'), ('hello.py', 'name = input("What is your name? ")\nprint("Hello,", name, "- PyOut works!")\n'), ('functions_loops.py', 'def grade(score):\n    if score >= 90:\n        return "A"\n    elif score >= 75:\n        return "B"\n    elif score >= 60:\n        return "C"\n    else:\n        return "try again"\n\nfor s in (95, 80, 65, 30):\n    print(s, "->", grade(s))\n\nsquares = [n * n for n in range(1, 11)]\nprint("squares:", squares)\n\nclass Dog:\n    def __init__(self, name):\n        self.name = name\n    def bark(self):\n        print(self.name, "says woof!")\n\nDog("Rex").bark()\n'), ('cowsay_demo.py', '# first: Libs tab -> type  cowsay  -> Install\nimport cowsay\ncowsay.cow("PyOut works! :)")\n'), ('turtle_colors.py', 'import turtle\nt = turtle.Turtle()\nt.speed(0)\nturtle.bgcolor("black")\ncolors = ["red", "orange", "yellow", "green", "cyan", "magenta"]\nfor i in range(120):\n    t.pencolor(colors[i % 6])\n    t.forward(i * 3)\n    t.left(59)\nturtle.done()\n'), ('opencv_bounce.py', 'import cv2, numpy as np, math, time\n\nW, H = 640, 480\nx, y, vx, vy = 100.0, 100.0, 5.0, 3.5\nt0 = time.time()\nfor n in range(300):\n    img = np.zeros((H, W, 3), np.uint8)\n    for i in range(0, W, 8):\n        c = int(127 + 127 * math.sin(i / 40 + n / 10))\n        img[:, i:i + 8] = (c, 255 - c, 128)\n    x += vx; y += vy\n    if x < 30 or x > W - 30: vx = -vx\n    if y < 30 or y > H - 30: vy = -vy\n    cv2.circle(img, (int(x), int(y)), 30, (255, 255, 255), -1)\n    cv2.putText(img, "OpenCV works!", (150, 250), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 4)\n    cv2.imshow("test", img)\n    cv2.waitKey(1)\nprint("fps:", round(300 / (time.time() - t0)))\n'), ('camera_edges.py', 'import cv2\n\ncap = cv2.VideoCapture(0)          # the phone camera, through the PyOut app\nprint("camera opened:", cap.isOpened())\nfor _ in range(900):\n    ok, frame = cap.read()\n    if not ok:\n        print("no picture - keep PyOut open and allow the camera")\n        break\n    edges = cv2.Canny(frame, 100, 200)\n    cv2.imshow("edges", edges)\n    cv2.waitKey(1)\ncap.release()\n'), ('matplotlib_plot.py', 'import numpy as np\nimport matplotlib.pyplot as plt\n\nx = np.linspace(0, 10, 200)\nplt.plot(x, np.sin(x), label="sin")\nplt.plot(x, np.cos(x), label="cos")\nplt.legend()\nplt.title("PyOut + matplotlib")\nplt.show()\n'), ('pygame_bounce.py', '# if pygame is missing: Libs tab -> pygame -> Install\nimport pygame\npygame.init()\nscreen = pygame.display.set_mode((540, 960))\nclock = pygame.time.Clock()\nx, y, vx, vy = 100, 100, 6, 5\nfor _ in range(900):\n    for e in pygame.event.get():\n        if e.type == pygame.MOUSEBUTTONDOWN:\n            x, y = e.pos                 # tap the screen to move the ball\n    x += vx; y += vy\n    if x < 30 or x > 510: vx = -vx\n    if y < 30 or y > 930: vy = -vy\n    screen.fill((20, 20, 40))\n    pygame.draw.circle(screen, (255, 200, 0), (int(x), int(y)), 30)\n    pygame.display.flip()\n    clock.tick(60)\n'), ('numpy_demo.py', 'import numpy as np\n\na = np.arange(12).reshape(3, 4)\nprint(a)\nprint("sum:", a.sum(), "mean:", a.mean())\nprint("transpose:")\nprint(a.T)\n'), ('tensorflow_hello.py', 'import tensorflow as tf      # the first import can take a while\nprint("TensorFlow", tf.__version__)\nprint(tf.reduce_sum(tf.random.normal((3, 3))))\n')]


def pip_say(t):
    with PIP["lock"]:
        PIP["log"].append(t)


def pip_prog(done, total):                       # PIPBAR: bytes done / total + speed from the last ~2 seconds
    now = time.time()
    with PIP["lock"]:
        h = PIP["hist"]; h.append((now, done))
        while len(h) > 2 and now - h[0][0] > 2.0: h.pop(0)
        sp = (done - h[0][1]) / (now - h[0][0]) if now - h[0][0] > 0.05 else 0
        PIP["prog"] = {"done": done, "total": total, "speed": max(0, sp), "name": PIP["pname"]}


def pip_name(line):                              # "Downloading pillow-13.0.0-cp313-...whl (7.1 MB)" -> "pillow 13.0.0"
    f = line.split()[1] if len(line.split()) > 1 else ""
    m = re.match(r"([A-Za-z0-9_.]+?)-([0-9][^-]*?)(?:-|\.tar|\.zip|\.whl|$)", f)
    return ("%s %s" % (m.group(1), m.group(2))) if m else f[:40]


def pip_run(action, pkgs, extra=()):
    if PIP["busy"]:
        pip_say("[busy - wait for the current job to finish]\n"); return
    PIP["busy"] = True

    def work():
        try:
            base = [sys.executable, "-m", "pip"]
            pb, bsp = "raw", False
            for _ in range(3):
                if action == "list": cmd = base + ["list", "--disable-pip-version-check"]
                elif action == "uninstall": cmd = base + ["uninstall", "-y"] + pkgs
                else: cmd = base + ["install", "--progress-bar", pb, "--disable-pip-version-check"] + (["--upgrade"] if action == "upgrade" else []) + list(extra) + pkgs
                if _ == 0: pip_say("$ pip " + " ".join(x for x in cmd[3:] if x not in ("raw",) and x != "--progress-bar") + "\n")
                p = subprocess.Popen(cmd + (["--break-system-packages"] if bsp else []),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                out = ""
                for line in p.stdout:
                    if line.startswith("Progress "):                     # PIPBAR: raw progress lines feed the bar, not the log
                        try:
                            w = line.split(); pip_prog(int(w[1]), int(w[3]))
                        except Exception:
                            pass
                        continue
                    if line.startswith("Downloading "):
                        with PIP["lock"]: PIP["pname"] = pip_name(line); PIP["prog"] = None; PIP["hist"] = []
                    out += line; pip_say(line)
                p.wait()
                with PIP["lock"]: PIP["prog"] = None; PIP["hist"] = []
                if p.returncode == 0:
                    if action in ("install", "upgrade"): pip_say("[done] installed - now use it in a script (import it)\n")
                    elif action == "uninstall": pip_say("[done] removed\n")
                    break
                if pb == "raw" and action not in ("list", "uninstall") and "invalid choice" in out:
                    pb = "off"; continue                                   # old pip: no raw progress, just install
                if not bsp and "externally-managed" in out and action != "list":
                    bsp = True; pip_say("[retrying with --break-system-packages]\n"); continue
                pip_say("[failed, code %d]\n" % p.returncode); break
        except Exception as ex:
            pip_say("[error] %s\n" % ex)
        finally:
            PIP["busy"] = False
    threading.Thread(target=work, daemon=True).start()


class Desktop:                                           # DESKTOP
    """A real X desktop (TigerVNC Xvnc) shown inside PyOut through noVNC."""
    DISP, RFB, WEB = ":98", 5998, 6080
    def __init__(self):
        self.procs = []
    def _novnc_dir(self):
        for d in ("/usr/share/novnc", "/usr/share/novnc/utils/..", "/opt/novnc"):
            if os.path.isfile(os.path.join(d, "vnc.html")): return d
        return ""
    def missing(self):
        m = []
        if not shutil.which("Xvnc"): m.append("tigervnc-standalone-server")
        if not self._novnc_dir(): m.append("novnc")
        if not (shutil.which("websockify") or self._py_websockify()): m.append("websockify")
        return m
    def _py_websockify(self):
        try:
            import importlib.util as u
            return u.find_spec("websockify") is not None
        except Exception:
            return False
    def running(self):
        return bool(self.procs) and all(p.poll() is None for p in self.procs)
    def start(self, size="900x600"):
        if self.running() and size == getattr(self, "size", ""): return True, ""
        self.stop()
        self._kill_stale()
        self.size = size
        miss = self.missing()
        if miss: return False, "missing: apt install -y " + " ".join(miss)
        if not re.fullmatch(r"\d{3,4}x\d{3,4}", size): size = "900x600"
        env = dict(os.environ); env["HOME"] = os.path.expanduser("~")
        try:
            base = ["Xvnc", self.DISP, "-geometry", size, "-depth", "24", "-SecurityTypes", "None",
                    "-localhost", "yes", "-rfbport", str(self.RFB), "-AlwaysShared"]
            for extra in (["-FrameRate", "30"], []):            # speed tuning first; plain start if Xvnc rejects it
                x = subprocess.Popen(base + extra, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=env)
                self.procs = [x]
                time.sleep(1.0)
                if x.poll() is None: break
                self.procs = []
            else:
                return False, "Xvnc stopped at once (is another desktop already on %s?)" % self.DISP
            wm = shutil.which("openbox") or shutil.which("fluxbox") or shutil.which("icewm")
            if wm:
                e2 = dict(env); e2["DISPLAY"] = self.DISP
                args = [wm]
                if os.path.basename(wm) == "openbox":      # every window fills the screen, no title bar
                    cf = os.path.join(HOME, "openbox-full.xml")
                    try:
                        open(cf, "w").write('<?xml version="1.0"?><openbox_config xmlns="http://openbox.org/3.4/rc"><applications><application class="*"><decor>no</decor><maximized>yes</maximized></application></applications></openbox_config>')
                        args += ["--config-file", cf]
                    except Exception:
                        pass
                self.procs.append(subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=e2))
            ws = shutil.which("websockify")
            cmd = ([ws] if ws else [sys.executable, "-m", "websockify"]) + ["--web", self._novnc_dir(), "127.0.0.1:%d" % self.WEB, "127.0.0.1:%d" % self.RFB]
            self.procs.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=env))
            time.sleep(0.8)
            if self.procs[-1].poll() is not None:
                self.stop()
                return False, "websockify stopped at once (port %d busy?)" % self.WEB
            return True, ""
        except Exception as e:
            self.stop()
            return False, str(e)
    def _kill_stale(self):
        """Stop a desktop left behind by an earlier PyOut run (it would keep the ports busy)."""
        me = os.getpid()
        try:
            for d in os.listdir("/proc"):
                if not d.isdigit() or int(d) == me: continue
                try: cmd = open("/proc/%s/cmdline" % d, "rb").read().replace(b"\0", b" ").decode("utf-8", "ignore")
                except Exception: continue
                if ("Xvnc %s " % self.DISP) in cmd or ("%d" % self.WEB in cmd and "websockify" in cmd) or ("http.server %d" % self.WEB) in cmd:
                    try: os.kill(int(d), signal.SIGTERM)
                    except Exception: pass
            time.sleep(0.4)
        except Exception:
            pass
    def stop(self):
        for p in self.procs:
            try: os.killpg(p.pid, signal.SIGTERM)
            except Exception: pass
        self.procs = []

DESK = Desktop()
MODEFILE = os.path.join(HOME, "desktop.mode")


def desk_mode():                                         # DESKMODE: "desktop" typed in the Console turns this on
    return os.path.exists(MODEFILE)


def set_desk_mode(on):
    try:
        if on: os.makedirs(HOME, exist_ok=True); open(MODEFILE, "w").write("1")
        elif os.path.exists(MODEFILE): os.remove(MODEFILE)
    except Exception:
        pass
import atexit; atexit.register(DESK.stop)


R = None


PYF = {"done": False, "ok": False, "lock": threading.Lock()}


class _LintReporter:                                  # LINT: collects pyflakes messages instead of printing them
    def __init__(self): self.items = []
    def unexpectedError(self, filename, msg): pass
    def syntaxError(self, filename, msg, lineno, offset, text): pass
    def flake(self, message):
        if type(message).__name__ in ("ImportStarUsage", "ImportStarUsed"): return   # "from x import *" noise on every line
        try: text = message.message % message.message_args
        except Exception: text = str(message)
        self.items.append({"line": int(getattr(message, "lineno", 0) or 0), "col": int(getattr(message, "col", 0) or 0), "msg": text, "kind": "warn"})


def lint_code(code):
    """Warnings for the editor while typing. compile() finds syntax errors, pyflakes finds the rest.
    The code is only READ, never run or imported; pyflakes is imported the first time it is needed."""
    if len(code.splitlines()) > 3000:                 # big files: do not slow the editor down
        return {"items": [], "skip": True}
    items = []
    try:
        compile(code, "<editor>", "exec")
    except SyntaxError as e:
        items.append({"line": int(e.lineno or 1), "col": int(e.offset or 1), "msg": str(e.msg or "invalid syntax"), "kind": "err"})
    except (ValueError, RecursionError, MemoryError):
        pass
    with PYF["lock"]:
        if not PYF["done"]:
            PYF["done"] = True
            try:
                import pyflakes.api, pyflakes.reporter       # lazy: only here, and never the user's code
                PYF["ok"] = True
            except Exception:
                PYF["ok"] = False
        have = PYF["ok"]
    if not have:
        return {"items": items[:200], "missing": True}
    try:
        import pyflakes.api
        rep = _LintReporter()
        pyflakes.api.check(code, "<editor>", rep)
        items.extend(rep.items)
    except Exception:
        pass
    items.sort(key=lambda i: (i["line"], i["col"]))
    return {"items": items[:200]}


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


# ---- PYLITE: hand Kivy scripts over to the PyOut Lite app (real GPU, no Termux window) ----
LITE = {"name": "", "code": "", "pending": False}
LITE_ACT = "com.andy.pyoutlite/org.kivy.android.PythonActivity"


def lite_handoff(name, code):
    """Store the code for PyOut Lite and try to open that app. Returns (ok, message)."""
    LITE.update(name=name, code=code, pending=True)
    cands = [shutil.which("am"), shutil.which("termux-am"), "/data/data/com.termux/files/usr/bin/am",
             "/system/bin/am"]
    why = "no am command found in %s" % [c for c in cands if c]
    for am in cands:
        if not am or not os.path.exists(am):
            continue
        try:
            r = subprocess.run([am, "start", "--user", "0", "-n", LITE_ACT], capture_output=True, text=True, timeout=15)
        except Exception as e:
            why = "%s failed: %r" % (am, e)
            continue
        out = (r.stdout or "") + (r.stderr or "")
        why = "%s said rc=%s: %s" % (am, r.returncode, out.strip()[:300])
        if r.returncode == 0 and not re.search(r"Error|Exception|Denial|does not exist", out):
            return True, "opened PyOut Lite"
        if "does not exist" in out or "Unable to find" in out:
            LITE["pending"] = False
            return False, "PyOut Lite is not installed"
    return False, "could not open PyOut Lite (%s)" % why


EX_SRC = {                                       # EXLIBS: official example collections
    "kivy": {"title": "Kivy", "kind": "pip", "pkg": "Kivy-examples", "prefix": "kivy_examples", "mb": 12},
    "open3d": {"title": "Open3D", "kind": "git", "url": "https://github.com/isl-org/Open3D",
               "sub": "examples/python", "sparse": ("cone", ["examples/python"]), "mb": 2},
    "pytorch": {"title": "PyTorch", "kind": "git", "url": "https://github.com/pytorch/examples",
                "sub": "", "sparse": None, "mb": 18},
    "keras": {"title": "TensorFlow / Keras", "kind": "git", "url": "https://github.com/keras-team/keras-io",
              "sub": "examples", "sparse": ("nocone", ["/examples/**/*.py"]), "mb": 4},
    "opencv": {"title": "OpenCV", "kind": "git", "url": "https://github.com/opencv/opencv",
               "sub": "samples/python", "sparse": ("cone", ["samples/python"]), "mb": 2},
    "sklearn": {"title": "scikit-learn", "kind": "git", "url": "https://github.com/scikit-learn/scikit-learn",
                "sub": "examples", "sparse": ("cone", ["examples"]), "mb": 3},
    "pygame": {"title": "pygame", "kind": "module", "module": "pygame", "sub": "examples", "pkg": "pygame-ce", "mb": 5},
    "turtle": {"title": "Turtle demos", "kind": "git", "url": "https://github.com/python/cpython",
               "sub": "Lib/turtledemo", "sparse": ("cone", ["Lib/turtledemo"]), "mb": 1},
    "algos": {"title": "Algorithms (TheAlgorithms)", "kind": "git", "url": "https://github.com/TheAlgorithms/Python",
              "sub": "", "sparse": ("nocone", ["/**/*.py"]), "mb": 6},
    "mpl": {"title": "Matplotlib", "kind": "git", "url": "https://github.com/matplotlib/matplotlib",
            "sub": "galleries/examples", "sparse": ("cone", ["galleries/examples"]), "mb": 3},
}
EX_DIR = os.path.join(HOME, "examples_src")


def kx_root():                                   # where "pip install Kivy-examples" puts the demos
    import site
    for base in (sys.prefix, site.getuserbase(), "/usr", "/usr/local", os.path.expanduser("~/.local")):
        d = os.path.join(base, "share", "kivy-examples")
        if os.path.isdir(d):
            return d
    return ""


def ex_root(name):
    c = EX_SRC.get(name)
    if not c:
        return ""
    if c["kind"] == "pip":
        return kx_root()
    if c["kind"] == "module":
        try:
            import importlib.util
            sp = importlib.util.find_spec(c["module"])
            loc = list(sp.submodule_search_locations or []) if sp else []
        except Exception:
            loc = []
        d = os.path.join(loc[0], c["sub"]) if loc and c["sub"] else (loc[0] if loc else "")
        return d if d and os.path.isdir(d) else ""
    base = os.path.join(EX_DIR, name)
    if not os.path.exists(os.path.join(base, ".pyout_ok")):
        return ""
    d = os.path.join(base, c["sub"]) if c["sub"] else base
    return d if os.path.isdir(d) else ""


def ex_prefix(name):
    return EX_SRC[name].get("prefix") or (name + "_examples")


def _mb(path):
    tot = 0
    for dp, dn, fn in os.walk(path):
        for f in fn:
            try:
                tot += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return round(tot / 1048576.0, 1)


def ex_usage():
    dl = sum(_mb(os.path.join(EX_DIR, n)) for n, c in EX_SRC.items() if c["kind"] == "git")
    cp = sum(_mb(os.path.join(R.root, ex_prefix(n))) for n in EX_SRC)
    return {"download": round(dl, 1), "copies": round(cp, 1), "kivy": bool(kx_root())}


def ex_remove_all(what):
    """what = 'download', 'copies' or 'both' - for every example library at once."""
    msgs = []
    if what in ("download", "both"):
        shutil.rmtree(EX_DIR, ignore_errors=True)
        msgs.append("downloads deleted")
        if kx_root():
            pip_run("uninstall", [EX_SRC["kivy"]["pkg"]], [])
            msgs.append("removing the Kivy examples (see the Libs tab)")
    if what in ("copies", "both"):
        n = 0
        for name in EX_SRC:
            d = os.path.realpath(os.path.join(R.root, ex_prefix(name)))
            if d.startswith(os.path.realpath(R.root) + os.sep) and d.endswith("_examples") and os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True); n += 1
        msgs.append("%d copied example folders deleted" % n)
    return ", ".join(msgs) or "nothing to do"


def ex_remove(name, what):
    """what = 'download' (the downloaded collection) or 'copies' (the examples copied into the projects folder)."""
    c = EX_SRC.get(name)
    if not c:
        return "unknown library"
    if what == "copies":
        d = os.path.realpath(os.path.join(R.root, ex_prefix(name)))
        if not d.startswith(os.path.realpath(R.root) + os.sep) or not d.endswith("_examples") or not os.path.isdir(d):
            return "nothing to delete"
        shutil.rmtree(d, ignore_errors=True)
        return "deleted your copied %s examples" % c["title"]
    if c["kind"] == "git":
        shutil.rmtree(os.path.join(EX_DIR, name), ignore_errors=True)
        return "deleted the %s download" % c["title"]
    if c["kind"] == "pip":
        pip_run("uninstall", [c["pkg"]], [])
        return "removing %s (see the Libs tab)" % c["pkg"]
    return "%s comes with its Python package, so there is nothing to delete (your copies can be deleted)" % c["title"]


def ex_list(name):
    root = ex_root(name)
    c = EX_SRC.get(name)
    if not c:
        return {"installed": False, "mb": 0, "title": name}
    if not root:
        return {"installed": False, "mb": c["mb"], "title": c["title"], "kind": c["kind"]}
    kivy = name == "kivy"
    cats = {}
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if not d.startswith(("__", ".")))
        rel_dir = os.path.relpath(dp, root).replace(os.sep, "/")
        parts = [] if rel_dir == "." else rel_dir.split("/")
        if len(parts) > 4 or (parts and parts[0] in ("android", "kinect")):
            continue
        for f in sorted(fn):
            if not f.endswith(".py") or f.startswith("__") or f in ("setup.py", "conftest.py"):
                continue
            rel = (rel_dir + "/" + f) if parts else f
            if kivy:
                if f == "main.py" and len(parts) >= 2:
                    cat, label = parts[0], "/".join(parts[1:])
                elif len(parts) == 1:
                    cat, label = parts[0], f
                else:
                    continue
            else:
                cat = parts[0] if parts else "(main folder)"
                label = "/".join(parts[1:] + [f]) if parts else f
            cats.setdefault(cat, []).append({"label": label, "rel": rel})
    return {"installed": True, "title": c["title"], "kind": c["kind"],
            "used": _mb(os.path.join(EX_DIR, name)) if c["kind"] == "git" else 0,
            "copies": _mb(os.path.join(R.root, ex_prefix(name))), "cats": [{"name": k, "items": cats[k]} for k in sorted(cats)]}


def ex_open(name, rel):
    """Copy the example's category folder (and top-level helper files) into the projects folder. Never overwrites."""
    root0 = ex_root(name)
    if not root0:
        return ""
    root = os.path.realpath(root0)
    src = os.path.realpath(os.path.join(root, rel))
    if not src.startswith(root + os.sep) or not os.path.isfile(src) or not src.endswith(".py"):
        return ""
    dst_base = os.path.join(R.root, ex_prefix(name))
    os.makedirs(dst_base, exist_ok=True)

    def put(sp, dp):
        if not os.path.exists(dp):
            os.makedirs(os.path.dirname(dp), exist_ok=True)
            shutil.copy2(sp, dp)
    for f in os.listdir(root):                       # top-level helper files (open3d_example.py and similar)
        if os.path.isfile(os.path.join(root, f)):
            put(os.path.join(root, f), os.path.join(dst_base, f))
    for d0 in os.listdir(root):                      # pure data folders (no .py inside): copy them too
        full = os.path.join(root, d0)
        if os.path.isdir(full) and not d0.startswith(("__", ".")) and not any(
                f.endswith(".py") for _dp, _dn, fs in os.walk(full) for f in fs):
            for dp, dn, fn in os.walk(full):
                for f in fn:
                    put(os.path.join(dp, f), os.path.join(dst_base, os.path.relpath(os.path.join(dp, f), root)))
    if "/" in rel:
        cat = rel.split("/")[0]
        for dp, dn, fn in os.walk(os.path.join(root, cat)):
            dn[:] = [d for d in dn if not d.startswith(("__", "."))]
            for f in fn:
                put(os.path.join(dp, f), os.path.join(dst_base, os.path.relpath(os.path.join(dp, f), root)))
    if "/" in rel:                                   # examples in a sub folder import the helpers that sit in the top folder (import video, import common)
        here = os.path.join(dst_base, os.path.dirname(rel))
        for f in os.listdir(root):
            if f.endswith(".py") and os.path.isfile(os.path.join(root, f)):
                put(os.path.join(root, f), os.path.join(here, f))
    return ex_prefix(name) + "/" + rel


def ex_install(name):
    c = EX_SRC.get(name)
    if not c:
        return
    if c["kind"] == "pip":
        pip_run("install", [c["pkg"]], [])
        return
    if c["kind"] == "module":
        if c["pkg"]:
            pip_run("install", [c["pkg"]], [])
        else:
            pip_say("[%s is part of Python but is missing here. In Ubuntu try:  apt install python3-tk ]\n" % c["title"])
        return

    def work():
        base = os.path.join(EX_DIR, name)
        try:
            if not shutil.which("git"):
                pip_say("[git is missing. In Ubuntu run:  apt install git ]\n"); return
            shutil.rmtree(base, ignore_errors=True)
            os.makedirs(EX_DIR, exist_ok=True)
            pip_say("[downloading %s examples (about %d MB)...]\n" % (c["title"], c["mb"]))
            cmd = ["git", "clone", "-q", "--depth", "1"]
            if c["sparse"]:
                cmd += ["--filter=blob:none", "--sparse"]
            r = subprocess.run(cmd + [c["url"], base], capture_output=True, text=True, timeout=900)
            if r.returncode == 0 and c["sparse"]:
                mode, pats = c["sparse"]
                r = subprocess.run(["git", "-C", base, "sparse-checkout", "set"] + (["--no-cone"] if mode == "nocone" else []) + pats,
                                   capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                pip_say("[download failed: %s]\n" % (r.stderr.strip()[-300:] or "git error")); shutil.rmtree(base, ignore_errors=True); return
            open(os.path.join(base, ".pyout_ok"), "w").write("ok")
            pip_say("[%s examples are ready. Open Samples again.]\n" % c["title"])
        except Exception as e:
            pip_say("[download failed: %s]\n" % e)
    threading.Thread(target=work, daemon=True).start()


def wants_lite(code, path=None):
    if path and os.path.dirname(os.path.realpath(path)) != os.path.realpath(R.root):
        return False                              # project in a folder: Lite cannot run it yet (one file only)
    if re.search(r"^\s*#\s*pyout\s*:\s*desktop", code, re.M | re.I):
        return False
    return bool(re.search(r"^\s*(?:import|from)\s+kivy", code, re.M)) and not os.path.exists(os.path.join(HOME, "lite.off"))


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
            self._send(200, {"text": "".join(chunk), "n": n, "running": R.running(), "cam": R.running() and os.path.exists(WANT), "pg": R.running() and bool(getattr(R, "pg", False)), "gui": R.running() and bool(R.gui) and not R.ext, "desk": R.running() and bool(getattr(R, "ext", "")), "mpl": R.running() and os.path.exists(MPLWANT), "mic": R.running() and os.path.exists(MICWANT), "snds": snd_tail()})
        elif p == "/mode":
            self._send(200, {"desktop": desk_mode()})
        elif p == "/desktop/status":
            self._send(200, {"running": DESK.running(), "missing": DESK.missing(), "port": Desktop.WEB})
        elif p == "/lite/code":
            want_last = "last=1" in q
            if LITE["pending"] or (want_last and LITE["code"]):
                LITE["pending"] = False
                self._send(200, {"pending": True, "name": LITE["name"], "code": LITE["code"]})
            else:
                self._send(200, {"pending": False})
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
            self._send(200, {"text": "".join(chunk), "n": n, "busy": PIP["busy"], "prog": PIP["prog"]})
        elif p == "/ex_usage":
            self._send(200, ex_usage())
        elif p == "/ex":                                               # EXLIBS
            import urllib.parse
            self._send(200, ex_list(urllib.parse.unquote(dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("src", ""))))
        elif p == "/samples":
            self._send(200, [{"name": a, "title": t, "desc": d, "code": c, "home": True} for a, t, d, c in HOME_SAMPLES] + [{"name": a, "title": a, "desc": "", "code": b, "home": False} for a, b in SAMPLES])
        elif p == "/frame":
            try: self._send(200, open(FRAME, "rb").read(), "image/jpeg")
            except FileNotFoundError: self._send(404, b"", "text/plain")
        elif p == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f"); self.end_headers()
            last = 0; sent = False
            try:
                import select, socket
                while True:
                    if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK): break   # PYFAST
                    try: m = os.stat(FRAME).st_mtime_ns
                    except FileNotFoundError: m = 0
                    if m and m != last:
                        last = m
                        d = open(FRAME, "rb").read()
                        part = b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(d) + d + b"\r\n"
                        self.wfile.write(part + (part if not sent else b""))   # STREAMDUP: the first picture is sent twice so the browser shows it at once
                        sent = True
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
        if self.path == "/lite/done":
            txt = str(d.get("text", ""))[-4000:]
            R.say("[PyOut Lite finished %s]\n%s%s" % (d.get("name", ""), txt, "" if txt.endswith("\n") else "\n"))
            return self._send(200, {"ok": True})
        if self.path == "/mode":
            set_desk_mode(bool(d.get("desktop"))); return self._send(200, {"ok": True, "desktop": desk_mode()})
        if self.path == "/desktop/start":
            ok, err = DESK.start(str(d.get("size", "900x600")))
            return self._send(200, {"ok": ok, "error": err, "port": Desktop.WEB, "missing": DESK.missing()})
        if self.path == "/desktop/type":
            xd = shutil.which("xdotool")
            if not xd: return self._send(200, {"ok": False, "error": "apt install -y xdotool"})
            env = dict(os.environ); env["DISPLAY"] = Desktop.DISP
            try:
                key = str(d.get("key", ""))
                if key:
                    if key in ("BackSpace", "Return", "Tab", "Escape", "Left", "Right", "Up", "Down", "Delete", "Home", "End"):
                        subprocess.run([xd, "key", "--clearmodifiers", key], env=env, timeout=5)
                else:
                    txt = str(d.get("text", ""))[:200]
                    if txt: subprocess.run([xd, "type", "--clearmodifiers", "--delay", "1", "--", txt], env=env, timeout=10)
                return self._send(200, {"ok": True})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)})
        if self.path == "/desktop/stop":
            DESK.stop()
            return self._send(200, {"ok": True})
        if self.path == "/run":
            f = d.get("file", "").strip()
            path = os.path.realpath(os.path.join(R.root, f))
            if "code" in d and f.endswith(".py") and path.startswith(os.path.realpath(R.root) + os.sep):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                backup_file(path, d["code"])                                  # AUTOBACKUP
                open(path, "w").write(d["code"])
            try:
                _code = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
            except Exception:
                _code = ""
            if _code and wants_lite(_code, path):                               # PYLITE
                _ok, _msg = lite_handoff(f, _code)
                if _ok:
                    R.stop()
                    R.say("[Kivy app sent to PyOut Lite: %s. Press Back in Lite to come back here.]\n" % _msg)
                    return self._send(200, {"ok": True})
                R.say("[PyOut Lite: %s. Running here instead.]\n" % _msg)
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
        elif self.path == "/ex_open":                                  # EXLIBS
            f = ex_open(d.get("src", ""), d.get("rel", ""))
            self._send(200, {"ok": bool(f), "file": f})
        elif self.path == "/ex_remove_all":
            self._send(200, {"ok": True, "msg": ex_remove_all(d.get("what", "both"))})
        elif self.path == "/ex_remove":
            self._send(200, {"ok": True, "msg": ex_remove(d.get("src", ""), d.get("what", "download"))})
        elif self.path == "/ex_install":
            ex_install(d.get("src", "")); self._send(200, {"ok": True})
        elif self.path == "/complete": self._send(200, complete(d.get("code", ""), int(d.get("pos", 0))))
        elif self.path == "/lint": self._send(200, lint_code(str(d.get("code", ""))[:400000]))   # LINT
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
#gkey{display:none;position:absolute;top:8px;right:8px;z-index:6;padding:6px 12px;font-size:20px;opacity:.7}#out.gui #gkey{display:block}
#gin{display:none;position:absolute;left:0;right:0;bottom:0;z-index:7;padding:12px;font-size:18px;background:#222;color:#fff;border:1px solid #555}
#ktog,#camtog,#camflip,#mictog{display:none}#out.pg #ktog,#out.showbtn #ktog,#out.showbtn #camtog,#out.showbtn #camflip,#out.showbtn #mictog{display:block}
#camtog{position:absolute;top:8px;right:104px;z-index:5;padding:6px 10px;opacity:.6}#camflip{position:absolute;top:8px;right:196px;z-index:5;padding:6px 10px;opacity:.6}#camtog.on{background:#238636;opacity:1}
#pad{position:absolute;bottom:10px;left:10px;display:grid;grid-template-columns:repeat(3,52px);gap:4px;opacity:.55}
#pad2{position:absolute;bottom:10px;right:10px;display:flex;gap:6px;opacity:.55}#pad button,#pad2 button{padding:0;height:52px;font-size:18px}
#con{flex:1;margin:0;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,monospace;background:#010409}
#inrow{display:flex;flex-wrap:wrap;gap:6px;padding:8px;background:#161b22;box-sizing:border-box;max-width:100%}#inrow button{flex:1 1 0;min-width:0}#inp{flex:1 1 100%;min-width:0;box-sizing:border-box;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px;font:inherit}
#sbar{display:flex;gap:4px;overflow-x:auto;padding:4px 6px;background:#161b22}#sbar button{flex:none;padding:8px 13px;font:17px ui-monospace,monospace}#erow{display:flex;gap:6px;padding:8px;background:#161b22}#fname{flex:1;min-width:0;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px;font:inherit}
#code{flex:1.4;min-height:0;margin:0;padding:10px;background:#0d1117;color:#e6edf3;border:0;outline:0;resize:none;font:14px ui-monospace,monospace;white-space:pre;overflow:auto;tab-size:4}
#con2{flex:1;min-height:0;margin:0;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,monospace;background:#010409;border-top:2px solid #238636}
#prow,#prow2,#srow{display:flex;gap:6px;padding:8px;background:#161b22}#pkg{flex:1;min-width:0;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:10px;font:inherit}
#chips{display:flex;flex-wrap:wrap;gap:6px;padding:0 8px 8px;background:#161b22}#chips button{padding:6px 10px;font-size:13px}#prow2{padding-top:0}#srow{padding-top:0}#samp{flex:1}
/*TOUR*/#tour{position:fixed;inset:0;z-index:300;display:none}#tour.on{display:block}
#thole{position:absolute;left:50%;top:45%;width:0;height:0;border-radius:14px;box-shadow:0 0 0 100vmax rgba(0,0,0,.78);transition:left .3s,top .3s,width .3s,height .3s;pointer-events:none}
#thole.on{border:2px solid #4fc3f7;animation:tpulse 1.4s ease-in-out infinite}@keyframes tpulse{0%,100%{border-color:#4fc3f7}50%{border-color:#fff}}
#tcard{position:absolute;left:14px;right:14px;max-width:430px;margin:0 auto;background:#161b22;color:#e6edf3;border:1px solid #30363d;border-radius:16px;padding:14px 16px 12px;box-shadow:0 8px 30px rgba(0,0,0,.6);font-size:15px;line-height:1.5}
#ttitle{font-size:18px;font-weight:700;margin-bottom:4px}#ttext{color:#c9d1d9}#ttext b{color:#fff}#tdots{display:flex;gap:6px;margin:12px 0 10px}#tdots i{width:7px;height:7px;border-radius:50%;background:#444c56}#tdots i.on{background:#4fc3f7}
#tbtns{display:flex;gap:8px;align-items:center}#tbtns button{padding:8px 14px}#tskip{opacity:.7}
#cdesk.on{outline:2px solid #3fd05a;outline-offset:-2px}
/*SMOOTHTABS*/main .tab.on{animation:tabin .22s ease-out}main[data-dir=l] .tab.on{animation-name:tabinl}main[data-dir=r] .tab.on{animation-name:tabinr}
@keyframes tabin{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}@keyframes tabinl{from{opacity:0;transform:translateX(-20px)}to{opacity:1;transform:none}}@keyframes tabinr{from{opacity:0;transform:translateX(20px)}to{opacity:1;transform:none}}
nav{position:relative}#nind{position:absolute;top:0;left:0;height:2px;width:0;background:#4fc3f7;pointer-events:none;transition:transform .3s cubic-bezier(.4,0,.2,1),width .3s cubic-bezier(.4,0,.2,1),background-color .3s}nav button.on{border-top-color:transparent!important}
#tabs{position:relative}#tind{position:absolute;bottom:0;left:0;height:2px;width:0;background:#4fc3f7;pointer-events:none;opacity:0;transition:transform .28s cubic-bezier(.4,0,.2,1),width .28s cubic-bezier(.4,0,.2,1),opacity .2s}.tab1.on{border-bottom-color:transparent!important}
@media(prefers-reduced-motion:reduce){main .tab.on{animation:none}#nind,#tind{transition:none}}
/*PIPBAR*/#pprog{display:none;position:relative;height:24px;background:#0d1117;overflow:hidden;border-top:1px solid #30363d;font-size:12px;color:#e6edf3;flex:none}#pprog.on{display:block}
#pfill{position:absolute;left:0;top:0;bottom:0;width:0;background:linear-gradient(90deg,#1f6feb,#58a6ff);transition:width .4s linear;opacity:.9}
#pprog.ind #pfill{width:30%!important;transition:none;animation:pind 1.1s ease-in-out infinite alternate}@keyframes pind{from{transform:translateX(0)}to{transform:translateX(233%)}}
#ptxt{position:relative;display:block;line-height:24px;padding:0 10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-shadow:0 1px 2px rgba(0,0,0,.6)}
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
/*RUNMORPH*/#run,#top #run{border:0!important;position:relative;flex:none;width:40px;height:40px;padding:0!important;margin:1px 7px 1px 4px;border-radius:50%!important;background:#fafafa!important;color:#111!important;opacity:1!important;box-shadow:0 1px 4px rgba(0,0,0,.45),0 0 0 1px rgba(0,0,0,.08);transition:transform .18s cubic-bezier(.3,1.5,.5,1),box-shadow .3s;-webkit-tap-highlight-color:transparent}
#run svg{position:absolute;left:50%;top:50%;width:22px;height:22px;margin:-11px 0 0 -11px;fill:#111;transition:opacity .26s ease,transform .26s cubic-bezier(.3,1.4,.5,1),filter .26s ease}
#run .icq,#run.stop .icp{opacity:0;transform:scale(.55);filter:blur(5px)}
#run.stop .icq{opacity:1;transform:none;filter:none}
#run:active{transform:scale(.86)}
#run.stop{animation:runpulse 1.6s ease-in-out infinite}
@keyframes runpulse{0%,100%{box-shadow:0 1px 4px rgba(0,0,0,.45),0 0 0 0 rgba(63,208,90,.55)}50%{box-shadow:0 1px 4px rgba(0,0,0,.45),0 0 0 6px rgba(63,208,90,0)}}
#run.fab{position:absolute;right:14px;bottom:110px;width:58px;height:58px;margin:0;z-index:30;box-shadow:0 4px 14px rgba(0,0,0,.6),0 0 0 1px rgba(0,0,0,.1);animation:fabin .28s cubic-bezier(.3,1.5,.5,1)}
#run.fab svg{width:28px;height:28px;margin:-14px 0 0 -14px}
@keyframes fabin{from{opacity:0;transform:scale(.5)}to{opacity:1;transform:none}}
#run.fab.stop{animation:runpulse 1.6s ease-in-out infinite}
@media(prefers-reduced-motion:reduce){#run svg,#run{transition:none}#run.fab{animation:none}#run.stop{animation:none}}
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
/*LINT*/#lmarks{position:absolute;inset:0;overflow:hidden;pointer-events:none;z-index:3}
#lmarks .lk{position:absolute;left:46px;right:0;height:0;border-bottom:2px dotted #d7ba1e;opacity:.85}
#lmarks .ld{position:absolute;left:5px;width:9px;height:9px;padding:0;border:0;border-radius:50%;background:#d7ba1e;pointer-events:auto;cursor:pointer}
#lmarks .lk.err{border-bottom-color:#f85149}#lmarks .ld.err{background:#f85149}
#lpop{position:fixed;display:none;z-index:90;left:52px;top:80px;max-width:74%;background:#2b2b24;color:#f5e79e;border:1px solid #6b6420;border-radius:10px;padding:8px 10px;font-size:13px;line-height:1.45;box-shadow:0 4px 18px rgba(0,0,0,.5);text-align:left}
#lpop div+div{margin-top:4px}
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
#mbar{display:none}
#out.mpl{background:#fff}
#out.mpl #mbar{display:flex;position:absolute;left:0;right:0;bottom:0;z-index:6;background:#d9d9d9;border-top:1px solid #bbb;justify-content:space-around}
#out #mbar button{background:transparent!important;color:#111!important;border:0!important;border-radius:0!important;font-size:24px;padding:10px 12px;min-width:44px;opacity:1}
#out #mbar button.on{background:#9db7d5!important}
#out.mpl #ktog,#out.mpl #camtog,#out.mpl #camflip,#out.mpl #mictog,#out.mpl #pad,#out.mpl #pad2,#out.mpl #pad3{display:none!important}
#out.mpl #scr{height:calc(100% - 54px)}
</style></head><body>
<header id=top><button id=menu>&#9776;</button><div id=tabs></div><select id=sel hidden></select><button class=go id=run aria-label=Run><svg class=icp viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg><svg class=icq viewBox="0 0 24 24"><rect x=6.5 y=5 width=4 height=14 rx=1.2 /><rect x=13.5 y=5 width=4 height=14 rx=1.2 /></svg></button><button class=stop id=stp hidden>&#9632;</button></header>
<main>
<div class=tab id=out><img id=scr alt=""><button id=gkey title=Keyboard>&#9000;</button><input id=gin autocomplete=off autocapitalize=off spellcheck=false><div id=mbar><button data-m=home title=Home>&#127968;</button><button data-m=back>&#9664;</button><button data-m=fwd>&#9654;</button><button data-m=pan class=on>&#10021;</button><button data-m=zoom>&#128269;</button><button data-m=grid>&#9638;</button><button data-m=save>&#128190;</button><button data-m=close>&#10005;</button></div><button id=ktog>&#9000; keys</button><button id=camtog>&#128247; cam</button><button id=camflip>&#8635;</button><div id=pad><span></span><button data-k=up>&#9650;</button><span></span><button data-k=left>&#9664;</button><button data-k=down>&#9660;</button><button data-k=right>&#9654;</button></div>
<div id=pad3><button data-k=r>R</button><button data-k=p>P</button><button id=kbtn>Aa</button></div><input id=kbd autocomplete=off autocapitalize=off style="position:fixed;left:0;bottom:0;width:1px;height:1px;opacity:0"><div id=pad2><button data-k=space style="width:80px">SPACE</button><button data-k=return>&#9166;</button><button data-k=escape>ESC</button></div></div>
<div class=tab id=cons><pre id=con></pre><div id=inrow><input id=inp placeholder="input() text...  or type: desktop"><button id=cdesk title="Desktop mode">&#128421;</button><button id=cclr title="Clear the console">Clear</button><button id=snd>Send</button></div></div>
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
<div id=pprog><i id=pfill></i><span id=ptxt></span></div><div id=lstat></div></div>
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
<button class=mi data-act=desktop><i>&#128421;</i>Desktop</button>
<button class=mi data-act=samples><i>&#127891;</i>Samples</button>
<select id=samp style="display:none"><option value="">Load a sample...</option></select>
<div class=dsec>Settings</div>
<button class=mi data-act=snips><i>&#9998;</i>Snippets</button>
<button class=mi data-act=theme><i>&#127912;</i>Theme</button>
<button class=mi data-act=settings><i>&#9881;</i>Settings</button>
<button class=mi data-act=tour><i>&#10067;</i>Quick tour</button>
<button class=mi data-act=tset><i>&#9638;</i>Terminal settings</button>
<button class=mi data-act=privacy><i>&#128274;</i>Privacy policy</button>
</div><div id=dshade></div></div>
<div id=modal><div id=mcard><div id=mtitle></div><div id=mbody></div><button id=mclose>Close</button></div></div><div id=toast></div>
<div id=tour><div id=thole></div><div id=tcard><div id=ttitle></div><div id=ttext></div><div id=tdots></div><div id=tbtns><button id=tskip>Skip</button><span style="flex:1"></span><button id=tback>Back</button><button id=tnext class=go>Next</button></div></div></div>

<script>
const $=s=>document.querySelector(s),post=(u,d)=>fetch(u,{method:'POST',body:JSON.stringify(d||{})}).catch(()=>{});
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x==b));
 document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('on',t.id==b.dataset.t))});
async function files(){try{const r=await (await fetch('/files')).json();const s=$('#sel'),cur=s.value||r.name;
 s.innerHTML=r.files.map(f=>`<option>${f}</option>`).join('')||'<option>(no .py files in '+r.root+')</option>';if(cur)s.value=cur}catch(e){}}
files();setInterval(files,5000);
$('#run').onclick=()=>{$('#con').textContent='';since=0;post('/run',{file:$('#sel').value})};
$('#stp').onclick=()=>post('/stop');
let mplOn=false;let since=0;let cbusy=false;setInterval(async()=>{if(cbusy)return;cbusy=true;try{const r=await (await fetch('/console?since='+since)).json();since=r.n;sndPoll(r);if(window.setRunUI)setRunUI(!!r.running);if(r.desk&&DESKMODE){if(!window._deskSeen&&!$('#deskov')){window._deskSeen=1;A.desktop()}}else if(!r.running)window._deskSeen=0;$('#out').classList.toggle('pg',!!r.pg);$('#out').classList.toggle('gui',!!r.gui);if(r.mpl&&!mplOn)mplReset();mplOn=!!r.mpl;$('#out').classList.toggle('mpl',mplOn);if(r.cam&&!camOn){camAuto=true;startCam()}else if(!r.cam&&camOn&&camAuto){stopCam()};
 if(r.text){if(r.text.indexOf('\x07')>=0)pyBell();const c=$('#con');addTxt(c,r.text);c.scrollTop=c.scrollHeight;const c2=$('#con2');addTxt(c2,r.text);c2.scrollTop=c2.scrollHeight}}catch(e){}cbusy=false},120);
function addTxt(el,t){el.appendChild(document.createTextNode(t));if(el.childNodes.length>300){for(let i=0;i<150;i++)el.removeChild(el.firstChild)}}
$('#cclr').onclick=()=>{const c=$('#con');c.style.transition='opacity .15s';c.style.opacity=0;setTimeout(()=>{c.textContent='';$('#con2').textContent='';c.scrollTop=0;c.style.opacity=1},150)};
$('#snd').onclick=()=>{const v=$('#inp').value,t=v.trim().toLowerCase(),idle=!$('#run').classList.contains('stop'),m=t.match(/^:?(desktop|help|tour)(?:\s+(on|off))?$/);
 if(m&&(t[0]==':'||idle)){$('#inp').value='';pyCmd(m[1],m[2]);return}
 post('/stdin',{text:v});$('#inp').value=''};$('#inp').onkeydown=e=>{if(e.key=='Enter')$('#snd').click()};
const img=$('#scr');function pt(e){const r=img.getBoundingClientRect(),t=e.touches?(e.touches[0]||e.changedTouches[0]):e;const nw=img.naturalWidth||1,nh=img.naturalHeight||1,k=Math.min(r.width/nw,r.height/nh),ox=(r.width-nw*k)/2,oy=(r.height-nh*k)/2;return {x:(t.clientX-r.left-ox)/k,y:(t.clientY-r.top-oy)/k}}
let dn=false,lm=0;const PT=new Map();let pinching=false,pref=null;
const mpost=o=>post('/event',{t:'m',...o});
function mplReset(){document.querySelectorAll('#mbar button').forEach(x=>x.classList.toggle('on',x.dataset.m=='pan'))}
function pcd(){const a=[...PT.values()];return {x:(a[0].x+a[1].x)/2,y:(a[0].y+a[1].y)/2,d:Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y)||1}}
img.addEventListener('pointerdown',e=>{img.setPointerCapture(e.pointerId);const p=pt(e);
 if(mplOn){PT.set(e.pointerId,p);if(PT.size==1){dn=true;mpost({a:'down',...p})}else if(PT.size==2){if(dn){mpost({a:'cancel'});dn=false}pinching=true;pref=pcd()}return}
 dn=true;post('/event',{t:'down',...p})});
img.addEventListener('pointermove',e=>{const p=pt(e);
 if(mplOn){if(!PT.has(e.pointerId))return;PT.set(e.pointerId,p);
  if(PT.size==1&&dn&&Date.now()-lm>30){lm=Date.now();mpost({a:'move',...p})}
  else if(PT.size==2&&pinching&&Date.now()-lm>40){lm=Date.now();const c=pcd();mpost({a:'pinch',x0:pref.x,y0:pref.y,x1:c.x,y1:c.y,s:c.d/pref.d});pref=c}return}
 if(dn&&Date.now()-lm>30){lm=Date.now();post('/event',{t:'move',...p})}});
const pend=e=>{const p=pt(e);
 if(mplOn){PT.delete(e.pointerId);if(pinching){if(PT.size<2){pinching=false;mpost({a:'pinchend'})}}else if(dn){dn=false;mpost({a:'up',...p})}if(!PT.size){dn=false;pinching=false}return}
 dn=false;post('/event',{t:'up',...p})};
img.addEventListener('pointerup',pend);img.addEventListener('pointercancel',pend);
img.addEventListener('wheel',e=>{if(!mplOn)return;e.preventDefault();const p=pt(e);mpost({a:'pinch',x0:p.x,y0:p.y,x1:p.x,y1:p.y,s:Math.exp(-e.deltaY*0.002)});clearTimeout(img._w);img._w=setTimeout(()=>mpost({a:'pinchend'}),250)},{passive:false});
document.querySelectorAll('#mbar button').forEach(b=>b.onclick=()=>{const m=b.dataset.m;
 if(m=='pan'||m=='zoom'){const was=b.classList.contains('on');document.querySelectorAll('#mbar [data-m=pan],#mbar [data-m=zoom]').forEach(x=>x.classList.remove('on'));if(!was)b.classList.add('on');mpost({a:'mode',m:was?'none':m})}
 else{if(m=='grid')b.classList.toggle('on');mpost({a:m})}});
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
(function(){const g=$('#gin'),SEN='\u200b';let on=false;const snd=o=>post('/event',o);
 $('#gkey').onclick=()=>{on=!on;g.style.display=on?'block':'none';if(on){g.value=SEN;g.focus()}else g.blur()};
 g.oninput=()=>{const v=g.value;if(v.length<SEN.length)snd({t:'key',key:'BackSpace'});else{const t=v.replace(SEN,'');if(t)snd({t:'text',text:t})}g.value=SEN};
 g.onkeydown=e=>{const m={Enter:'Return',Backspace:'BackSpace',Tab:'Tab',Escape:'Escape',ArrowLeft:'Left',ArrowRight:'Right',ArrowUp:'Up',ArrowDown:'Down'}[e.key];if(m){e.preventDefault();snd({t:'key',key:m});g.value=SEN}};
})();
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
  if(r.text){const p=$('#plog');p.textContent+=r.text;p.scrollTop=p.scrollHeight}$('#pinst').disabled=r.busy;
  const pp=$('#pprog'),fb=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':Math.round(n/1024)+' KB';
  if(r.busy){pp.classList.add('on');if(r.prog&&r.prog.total>0){pp.classList.remove('ind');$('#pfill').style.width=Math.min(100,100*r.prog.done/r.prog.total).toFixed(1)+'%';
   $('#ptxt').textContent=(r.prog.name?r.prog.name+'   ':'')+fb(r.prog.done)+' / '+fb(r.prog.total)+'   \u00b7   '+(r.prog.speed>0?fb(r.prog.speed)+'/s':'...')}else{pp.classList.add('ind');$('#ptxt').textContent='working...'}}else pp.classList.remove('on')}catch(e){}},400);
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
// ---- LINT: yellow marks for mistakes, checked by the runner (it reads the code, never runs it)
let LINT={on:true,txt:null,seq:0,items:[],hint:false,t:null};
try{const _s=JSON.parse(localStorage.getItem('pyset')||'{}');LINT.on=_s.lint!==false}catch(e){}
{const wrap=$('#cwrap'),marks=document.createElement('div'),pop=document.createElement('div');
 marks.id='lmarks';wrap.appendChild(marks);pop.id='lpop';document.body.appendChild(pop);
 const say=t=>{pop.textContent=t;pop.style.transform='translateX(-50%)';pop.style.left='50%';pop.style.top='auto';pop.style.bottom='90px';pop.style.display='block';
  clearTimeout(pop._t);pop._t=setTimeout(()=>{pop.style.display='none'},4200)};
 const draw=()=>{marks.innerHTML='';if(!LINT.on||!LINT.items.length)return;
  const H=parseFloat(getComputedStyle(ta).lineHeight)||22,top0=8-ta.scrollTop,by={};
  LINT.items.forEach(i=>{if(i.line>0)(by[i.line]=by[i.line]||[]).push(i)});
  for(const k in by){const top=top0+(k-1)*H;if(top<-H||top>wrap.clientHeight+40)continue;
   const bad=by[k].some(i=>i.kind=='err'),u=document.createElement('div');u.className='lk'+(bad?' err':'');u.style.top=(top+H-2)+'px';marks.appendChild(u);
   const d=document.createElement('button');d.className='ld'+(bad?' err':'');d.style.top=(top+5)+'px';d.setAttribute('aria-label','warning');
   d.onclick=e=>{e.stopPropagation();show(by[k],d)};marks.appendChild(d)}};
 const show=(list,d)=>{pop.textContent='';list.forEach(i=>{const p=document.createElement('div');p.textContent=i.msg+' (line '+i.line+')';pop.appendChild(p)});
  const r=d.getBoundingClientRect();pop.style.transform='';pop.style.bottom='auto';pop.style.left='52px';
  pop.style.top=Math.max(8,Math.min(r.top+24,innerHeight-120))+'px';pop.style.display='block';
  clearTimeout(pop._t);pop._t=setTimeout(()=>{pop.style.display='none'},7000)};
 pop.onclick=()=>{pop.style.display='none'};
 const run=()=>{if(!LINT.on)return;const code=ta.value;
  if(!code.trim()){LINT.items=[];draw();return}
  if(code.split('\n').length>3000){LINT.items=[];draw();return}
  const me=++LINT.seq;
  fetch('/lint',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})})
   .then(r=>r.ok?r.json():null).then(j=>{if(!j||me!==LINT.seq)return;
    if(j.missing&&!LINT.hint){LINT.hint=true;say('Install pyflakes in Libs to turn on mistake warnings')}
    LINT.items=(j.items||[]).filter(i=>i&&i.line>0&&(!j.missing||i.kind=='err')).slice(0,300);draw()}).catch(()=>{})};
 window.PYLINT={set(v){v=v!==false;if(v===LINT.on){draw();return}LINT.on=v;if(!v){LINT.seq++;LINT.items=[];draw()}else{LINT.txt=null;run()}}};
 ta.addEventListener('scroll',()=>{pop.style.display='none';if(LINT.items.length)draw()});
 setInterval(()=>{if(!LINT.on||ta.value===LINT.txt)return;LINT.txt=ta.value;pop.style.display='none';clearTimeout(LINT.t);LINT.t=setTimeout(run,600)},500)}
// ---- autosave
let dirty=false,st=null;
ta.addEventListener('input',()=>{dirty=true;clearTimeout(st);st=setTimeout(async()=>{if(dirty&&window.PYAUTO!==false){dirty=false;await saveFile()}},1200)});
// ---- open-file tabs
let T=[];try{T=JSON.parse(localStorage.getItem('pytabs')||'[]')}catch(e){}
let cur='';
const persist=()=>{try{localStorage.setItem('pytabs',JSON.stringify(T))}catch(e){}};
let tind=null;function drawTabs(){const el=$('#tabs');if(!tind){tind=document.createElement('div');tind.id='tind';el.appendChild(tind)}[...el.children].forEach(c=>{if(c!==tind)c.remove()});
 T.forEach(f=>{const d=document.createElement('div');d.className='tab1'+(f==cur?' on':'');
  const a=document.createElement('span'),x=document.createElement('b');a.textContent=f.replace(/\.py$/,'');x.textContent='×';
  a.onclick=()=>switchTo(f);x.onclick=e=>{e.stopPropagation();closeTab(f)};d.append(a,x);el.appendChild(d)});
 const p=document.createElement('button');p.id='tplus';p.textContent='+';p.onclick=()=>$('#enew').click();el.appendChild(p);
 const on=el.querySelector('.tab1.on');if(on){tind.style.opacity=1;tind.style.width=on.offsetWidth+'px';tind.style.transform='translateX('+on.offsetLeft+'px)';tind.style.backgroundColor=getComputedStyle(on).color;on.scrollIntoView({inline:'nearest',block:'nearest'})}else tind.style.opacity=0}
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
/*SMOOTHTABS*/(function(){const nav=document.querySelector('nav'),main=document.querySelector('main');const ind=document.createElement('div');ind.id='nind';nav.appendChild(ind);
 const place=()=>{const b=nav.querySelector('button.on');if(!b)return;ind.style.width=b.offsetWidth+'px';ind.style.transform='translateX('+b.offsetLeft+'px)';ind.style.backgroundColor=getComputedStyle(b).color};
 nav.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const a=[...nav.querySelectorAll('button')],o=a.findIndex(x=>x.classList.contains('on')),n=a.indexOf(b);if(o>=0&&n!=o)main.dataset.dir=n>o?'r':'l'},true);
 nav.addEventListener('click',()=>requestAnimationFrame(place));
 addEventListener('resize',()=>{ind.style.transition='none';place();requestAnimationFrame(()=>ind.style.transition='')});
 setTimeout(()=>{ind.style.transition='none';place();setTimeout(()=>ind.style.transition='',60)},50)})();
window.showTab=t=>document.querySelector('nav button[data-t='+t+']').click();
let armT=null;
function armOut(){clearInterval(armT);let n=0;armT=setInterval(async()=>{if(++n>400){clearInterval(armT);return}
 try{const r=await fetch('/frame?'+Date.now(),{cache:'no-store'});if(r.ok){clearInterval(armT);showTab('out')}}catch(e){}},400)}
$('#run').onclick=async()=>{if(dirty){dirty=false}await $('#erun').onclick();showTab('cons');armOut()};
/*RUNMORPH*/(function(){const b=$('#run');const start=b.onclick;let hold=0;
 window.setRunUI=function(on,force){if(!on&&!force&&Date.now()<hold)return;b.classList.toggle('stop',on);b.classList.toggle('go',!on);b.setAttribute('aria-label',on?'Stop':'Run')};
 b.onclick=function(){if(b.classList.contains('stop')){setRunUI(false,true);hold=0;post('/stop')}else{hold=Date.now()+1800;setRunUI(true,true);ensureDesk().then(()=>start())}};
 /*RUNFAB*/const main=document.querySelector('main'),hdr=$('#top');
 function moveRun(){const edit=$('#edit').classList.contains('on'),lib=$('#libs').classList.contains('on');
  if(edit){if(b.parentNode!==main){main.appendChild(b);b.classList.add('fab')}
   const m=main.getBoundingClientRect();let top=1e9;['sbar','etool','findbar'].forEach(id=>{const e=document.getElementById(id);if(e&&e.offsetHeight>0){const r=e.getBoundingClientRect();if(r.top<top&&r.top>m.top)top=r.top}});
   const bt=top<1e9?Math.max(8,Math.round(m.bottom-top+12)):20;if(b.style.bottom!=bt+'px')b.style.bottom=bt+'px'}
  else if(b.parentNode!==hdr){hdr.insertBefore(b,$('#stp'));b.classList.remove('fab');b.style.bottom=''}
  b.style.display=lib?'none':''}
 document.querySelector('nav').addEventListener('click',()=>requestAnimationFrame(moveRun));setInterval(moveRun,250);moveRun();
 $('#erun').addEventListener('click',()=>{hold=Date.now()+1800;setRunUI(true,true)});$('#estop').addEventListener('click',()=>{hold=0;setRunUI(false,true)})})();
$('#stp').addEventListener('click',()=>clearInterval(armT));
})();
/*MENU2*/(function(){
const ta=$('#code'),fname=$('#fname');
const close=()=>$('#drawer').classList.remove('open');
function toast(t){const e=$('#toast');e.textContent=t;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>e.style.display='none',2600)}
// ---- settings (remembered)
let S={fs:14,cfs:14,auto:true,sym:true,btn:false};try{Object.assign(S,JSON.parse(localStorage.getItem('pyset')||'{}'))}catch(e){}
function applyS(){const r=document.documentElement.style;r.setProperty('--fs',S.fs+'px');r.setProperty('--lh',Math.round(S.fs*1.6)+'px');r.setProperty('--cfs',S.cfs+'px');
 window.PYAUTO=S.auto;window.PYLINT&&window.PYLINT.set(S.lint!==false);$('#out').classList.toggle('showbtn',!!S.btn);$('#sbar').classList.toggle('hide',!S.sym);try{localStorage.setItem('pyset',JSON.stringify(S))}catch(e){}}
applyS();$('#emore').addEventListener('click',()=>{S.sym=!$('#sbar').classList.contains('hide');applyS()});
// ---- themes
const THEMES={
 monokai:{n:'Monokai',bg:'#272822',gut:'#1e1f1c',fg:'#f8f8f2',cm:'#75715e',st:'#e6db74',kw:'#f92672',fn:'#a6e22e',nu:'#ae81ff',sf:'#fd971f',bi:'#66d9ef',sel:'#49483e',bar:'#262626',btn:'#333333',tx:'#ffffff'},
 dracula:{n:'Dracula',bg:'#282a36',gut:'#21222c',fg:'#f8f8f2',cm:'#6272a4',st:'#f1fa8c',kw:'#ff79c6',fn:'#50fa7b',nu:'#bd93f9',sf:'#ffb86c',bi:'#8be9fd',sel:'#44475a',bar:'#21222c',btn:'#343746',tx:'#ffffff'},
 onedark:{n:'One Dark',bg:'#282c34',gut:'#21252b',fg:'#abb2bf',cm:'#5c6370',st:'#98c379',kw:'#c678dd',fn:'#61afef',nu:'#d19a66',sf:'#e06c75',bi:'#56b6c2',sel:'#3e4451',bar:'#21252b',btn:'#333842',tx:'#e6e6e6'},
 nord:{n:'Nord',bg:'#2e3440',gut:'#272c36',fg:'#d8dee9',cm:'#616e88',st:'#a3be8c',kw:'#81a1c1',fn:'#88c0d0',nu:'#b48ead',sf:'#d08770',bi:'#8fbcbb',sel:'#434c5e',bar:'#272c36',btn:'#3b4252',tx:'#eceff4'},
 solar:{n:'Solarized Dark',bg:'#002b36',gut:'#00212b',fg:'#93a1a1',cm:'#586e75',st:'#2aa198',kw:'#859900',fn:'#268bd2',nu:'#d33682',sf:'#cb4b16',bi:'#b58900',sel:'#073642',bar:'#00212b',btn:'#073642',tx:'#eee8d5'},
 amoled:{n:'AMOLED Black',bg:'#000000',gut:'#000000',fg:'#e6e6e6',cm:'#6a737d',st:'#9ecbff',kw:'#ff7b72',fn:'#d2a8ff',nu:'#79c0ff',sf:'#ffa657',bi:'#7ee787',sel:'#264f78',bar:'#000000',btn:'#161616',tx:'#ffffff'},
 light:{n:'GitHub Light',bg:'#ffffff',gut:'#f6f8fa',fg:'#24292f',cm:'#6e7781',st:'#0a3069',kw:'#cf222e',fn:'#8250df',nu:'#0550ae',sf:'#953800',bi:'#116329',sel:'#b6d6fd',bar:'#f6f8fa',btn:'#eaeef2',tx:'#24292f'}
};
function applyTheme(id){const t=THEMES[id]||THEMES.monokai;let st=document.getElementById('thm');if(!st){st=document.createElement('style');st.id='thm';document.head.appendChild(st)}
 st.textContent='html,body{background:'+t.gut+'!important}#cwrap{background:'+t.bg+'!important}#gut{background:'+t.gut+'!important;color:'+t.cm+'!important}#hl{color:'+t.fg+'!important}#code{caret-color:'+t.fg+'!important}#code::selection{background:'+t.sel+'!important;color:transparent!important}'
 +'#hl .c{color:'+t.cm+'!important}#hl .s{color:'+t.st+'!important}#hl .k{color:'+t.kw+'!important}#hl .n{color:'+t.fn+'!important}#hl .cn{color:'+t.nu+'!important}#hl .sf{color:'+t.sf+'!important}#hl .b{color:'+t.bi+'!important}'
 +'#top,nav,#etool,#sbar,#erow,#findbar,#inrow,#lseg,#lhead,#prow,#prow2,#srow,#chips,#dcard,#mcard{background:'+t.bar+'!important}'
 +'button,select{background:'+t.btn+'!important;color:'+t.tx+'!important}#top button,.tab1,nav button,#etool button,.mi,.mi i,#dhead,.dsec,#mcard,#mbody,#mtitle{color:'+t.tx+'!important}'
 +'#top button.go{color:#43a047!important}#top button.stop{color:#e53935!important}.mi,#etool button{background:transparent!important}#dstat{background:'+t.btn+'!important;color:'+t.tx+'!important}'
 +'#con,#con2{background:'+t.bg+'!important;color:'+t.fg+'!important}#fq,#drawer input,#inp,#kbd{background:'+t.bg+'!important;color:'+t.fg+'!important}'
 +'#top{background:transparent!important;border-bottom:0!important;padding:0 2px!important}#top button{background:transparent!important;font-size:17px!important;padding:3px 8px!important;opacity:.8}#top button.go{font-size:19px!important}#top button.stop{font-size:15px!important}';  /* SLIMBAR */
 try{localStorage.setItem('pytheme',id)}catch(e){}}
let THEME='monokai';try{THEME=localStorage.getItem('pytheme')||'monokai'}catch(e){}
applyTheme(THEME);

// ---- snippets library
const BUILTIN_SNIPS=[
 ['for loop','for i in range(10):\n    print(i)\n'],
 ['while loop','n = 0\nwhile n < 5:\n    print(n)\n    n += 1\n'],
 ['function','def my_func(x):\n    return x * 2\n\nprint(my_func(4))\n'],
 ['class','class Person:\n    def __init__(self, name):\n        self.name = name\n\n    def hello(self):\n        print("Hi, I am", self.name)\n\nPerson("Andy").hello()\n'],
 ['try / except','try:\n    x = int(input("number: "))\n    print(10 / x)\nexcept ZeroDivisionError:\n    print("cannot divide by zero")\nexcept ValueError:\n    print("that is not a number")\n'],
 ['read a file','with open("notes.txt") as f:\n    for line in f:\n        print(line.strip())\n'],
 ['write a file','with open("notes.txt", "w") as f:\n    f.write("hello\\n")\n'],
 ['input loop','while True:\n    t = input("type (q to quit): ")\n    if t == "q":\n        break\n    print("you typed", t)\n'],
 ['list comprehension','squares = [n * n for n in range(10)]\nprint(squares)\n'],
 ['json','import json\ndata = {"name": "Andy", "score": 10}\ntext = json.dumps(data)\nprint(json.loads(text))\n'],
 ['speak (pyttsx3)','import pyttsx3\ne = pyttsx3.init()\ne.setProperty("rate", 150)\ne.say("Hello from PyOut")\ne.runAndWait()\n'],
 ['plot (matplotlib)','import matplotlib.pyplot as plt\nplt.plot([1, 2, 3, 4], [1, 4, 9, 16])\nplt.title("My chart")\nplt.show()\n'],
 ['timer','import time\nstart = time.time()\n# your code here\nprint("took", round(time.time() - start, 2), "s")\n']
];
let SNIPS=[];try{SNIPS=JSON.parse(localStorage.getItem('pysnips')||'[]')}catch(e){}
const saveSnips=()=>{try{localStorage.setItem('pysnips',JSON.stringify(SNIPS))}catch(e){toast('Could not save')}};
function insertSnip(code){const p=ta.selectionStart;ta.setRangeText(code,p,ta.selectionEnd,'end');ta.dispatchEvent(new Event('input'));$('#modal').classList.remove('open');try{showTab('edit')}catch(e){}ta.focus();toast('Snippet inserted')}
function snipsUI(){const b=document.createElement('div');
 const el=(tag,txt,st)=>{const e=document.createElement(tag);e.textContent=txt;if(st)e.style.cssText=st;return e};
 const card=(name,code,del)=>{const w=document.createElement('div');w.style.cssText='display:flex;gap:6px;align-items:stretch';
  const c=document.createElement('button');c.className='scard';c.style.flex='1';const t=el('b',name),pv=el('span',code.split('\n').filter(x=>x.trim()).slice(0,2).join('  /  '));pv.style.fontFamily='monospace';c.append(t,pv);c.onclick=()=>insertSnip(code);w.appendChild(c);
  if(del){const d=el('button','\u2715');d.onclick=()=>{if(confirm('Delete "'+name+'"?')){del();draw()}};w.appendChild(d)}return w};
 const draw=()=>{b.textContent='';
  const row=document.createElement('div');row.className='mrow';const nm=document.createElement('input');nm.placeholder='name for a new snippet';nm.style.cssText='flex:1;min-width:0;padding:10px;border-radius:8px';
  const sv=el('button','Save');sv.onclick=()=>{const n=nm.value.trim();if(!n){toast('Type a name first');return}
   const sel=ta.value.slice(ta.selectionStart,ta.selectionEnd),code=sel||ta.value;if(!code.trim()){toast('Editor is empty');return}
   SNIPS=SNIPS.filter(x=>x[0]!==n);SNIPS.unshift([n,code]);saveSnips();toast(sel?'Saved selection':'Saved whole file');draw()};
  row.append(nm,sv);b.appendChild(row);
  b.appendChild(el('div','Select some code first to save only that part. With nothing selected, the whole file is saved.','font-size:12px;opacity:.7'));
  b.appendChild(el('div','MY SNIPPETS','font-size:12px;opacity:.7;letter-spacing:1px;margin-top:6px'));
  if(!SNIPS.length)b.appendChild(el('div','Nothing yet.','opacity:.6'));
  SNIPS.forEach((x,i)=>b.appendChild(card(x[0],x[1],()=>{SNIPS.splice(i,1);saveSnips()})));
  b.appendChild(el('div','STARTER SNIPPETS','font-size:12px;opacity:.7;letter-spacing:1px;margin-top:10px'));
  BUILTIN_SNIPS.forEach(x=>b.appendChild(card(x[0],x[1],null)))};
 draw();return b}
function themePicker(first){const b=document.createElement('div');
 if(first){const w=document.createElement('div');w.textContent='Pick how the editor looks. You can change it anytime from the menu (Theme).';b.appendChild(w)}
 const cards=[];
 Object.keys(THEMES).forEach(id=>{const t=THEMES[id],c=document.createElement('button');c.className='thcard';
  c.style.cssText='display:block;width:100%;text-align:left;padding:10px;border-radius:10px;border:2px solid transparent;background:'+t.bg+'!important;color:'+t.fg+'!important';
  c.innerHTML='<div style="font:600 14px system-ui;margin-bottom:6px;color:'+t.tx+'">'+t.n+'</div><div style="font:13px/1.45 monospace;white-space:pre"><span style="color:'+t.cm+';font-style:italic"># say hi</span>\n<span style="color:'+t.kw+'">def</span> <span style="color:'+t.fn+'">hi</span>(<span style="color:'+t.sf+'">name</span>):\n  <span style="color:'+t.bi+'">print</span>(<span style="color:'+t.st+'">"hi "</span>+name, <span style="color:'+t.nu+'">42</span>)</div>';
  c.onclick=()=>{THEME=id;applyTheme(id);cards.forEach(x=>x.style.borderColor='transparent');c.style.borderColor=t.kw;toast(t.n+' on')};
  if(id==THEME)c.style.borderColor=t.kw;cards.push(c);b.appendChild(c)});
 b.appendChild(stepper('Editor font size',()=>S.fs,v=>S.fs=v,10,24,1));
 modal(first?'Welcome to PyOut':'Theme',b)}
setTimeout(()=>{let seen=0;try{seen=localStorage.getItem('pyseen')}catch(e){}if(!seen){try{localStorage.setItem('pyseen','1')}catch(e){}themePicker(true)}},700);
/*DESKCMD*/window.DESKMODE=false;
const paintDesk=()=>{const b=$('#cdesk');if(b){b.classList.toggle('on',DESKMODE);b.title=DESKMODE?'Desktop mode is ON (tap to turn off)':'Desktop mode is OFF (tap to turn on)'}};
fetch('/mode').then(r=>r.json()).then(j=>{DESKMODE=!!j.desktop;paintDesk()}).catch(()=>{});
const conSay=t=>{const c=$('#con');addTxt(c,t+'\n');c.scrollTop=c.scrollHeight};
async function setDesk(on){DESKMODE=on;paintDesk();await post('/mode',{desktop:on});
 if(on){conSay('[pyout] Desktop mode ON: windows (tkinter, turtle, Qt) and matplotlib plots open on the Desktop. Opening it now...');A.desktop()}
 else conSay('[pyout] Desktop mode OFF: windows and plots show in the Output tab again.')}
function pyCmd(c,arg){if(c=='desktop')setDesk(arg!='off');else if(c=='tour')PYTOUR.start();
 else conSay('[pyout] commands (type them here when nothing is running, or start with a colon any time):\n  desktop       send windows and plots to the Desktop\n  desktop off   back to the Output tab\n  tour          show the quick tour\n  help          this list')}
$('#cdesk').onclick=()=>setDesk(!DESKMODE);
window.pyCmd=pyCmd;
async function ensureDesk(){if(!DESKMODE||!/matplotlib|tkinter|turtle|PySide|PyQt|qtpy/.test(ta.value))return;
 try{const s=await (await fetch('/desktop/status')).json();if(s.running)return;
  const k=parseFloat(localStorage.getItem('pyout_deskq')||'1')||1;
  await fetch('/desktop/start',{method:'POST',body:JSON.stringify({size:(Math.round(Math.min(1200,innerWidth*k)/2)*2)+'x'+(Math.round(Math.min(2400,innerHeight*k)/2)*2)})})}catch(e){}}
window.ensureDesk=ensureDesk;
/*TOUR*/const PYTOUR=(()=>{const el=$('#tour'),hole=$('#thole'),card=$('#tcard'),tt=$('#ttitle'),tx=$('#ttext'),dots=$('#tdots'),nx=$('#tnext'),bk=$('#tback'),sk=$('#tskip');
 const nav=t=>{const b=document.querySelector('nav button[data-t='+t+']');if(b)b.click()},drawer=o=>$('#drawer').classList[o?'add':'remove']('open');
 const S=[
  {t:'Welcome to PyOut',x:'A free Python editor on your phone. This quick tour shows <b>where things are</b>. Tap Next.',pre:()=>{drawer(false);nav('edit')}},
  {sel:'#menu',t:'The menu',x:'Your <b>files</b>, New / Save / Rename, the Terminal, Pip and the settings are all in here.',pre:()=>{drawer(false);nav('edit')}},
  {sel:'[data-act=samples]',t:'Samples',x:'Where the <b>samples</b> are: dozens of ready programs and projects (games, 3D, sound, AI...). Inside you also find the <b>example libraries</b> for Kivy, Open3D, PyTorch, Keras, OpenCV and more. Open one, then press Run.',pre:()=>drawer(true)},
  {sel:'[data-act=desktop]',t:'Desktop',x:'A full Linux desktop inside PyOut for big windows (tkinter, Qt, matplotlib with zoom). Tip: type <b>desktop</b> in the Console to send windows and plots there.',pre:()=>drawer(true)},
  {sel:'[data-act=settings]',t:'Settings',x:'Font size, auto-save, the <b>yellow mistake marks</b> (and the switch for them), the symbol bar. <b>Theme</b> and <b>Snippets</b> are next to it.',pre:()=>drawer(true)},
  {sel:'nav button[data-t=libs]',t:'Libs',x:'Where the <b>libraries</b> are: install Python packages with one tap (numpy, pandas, matplotlib...). A blue bar shows the download progress.',pre:()=>{drawer(false)}},
  {sel:'#run',t:'Run',x:'Tap <b>&#9654;</b> to run your code. It turns into <b>&#8214;</b> while the script runs. Tap it again to stop.',pre:()=>{drawer(false);nav('edit')}},
  {sel:'#sbar',t:'Symbol keys',x:'Tab ( ) [ ] { } : and more, so you do not have to hunt on the keyboard. The <b>&raquo;</b> button below opens more tools.',pre:()=>{drawer(false);nav('edit')}},
  {sel:'nav button[data-t=out]',t:'Output',x:'Games, plots, the camera and windows show up here. You can touch them.',pre:()=>{drawer(false)}},
  {sel:'nav button[data-t=cons]',t:'Console',x:'Text output and <b>input()</b> live here. <b>Clear</b> wipes it. Type <b>desktop</b> to use the Desktop, or <b>help</b> for the commands.',pre:()=>{drawer(false)}},
  {t:'You are ready!',x:'Your files live in <b>~/pyout_projects</b> (in Termux). If the app says <b>runner stopped</b>, open Termux and type <b>pyout</b>. See this tour again: menu &gt; <b>Quick tour</b>, or type <b>tour</b> in the Console. Have fun! &#128013;',pre:()=>{drawer(false);nav('edit')}}];
 let i=0;
 const done=()=>{try{localStorage.setItem('pytour','1')}catch(e){}el.classList.remove('on');drawer(false);nav('edit')};
 function show(n){i=Math.max(0,Math.min(S.length-1,n));const s=S[i];s.pre&&s.pre();
  tt.textContent=s.t;tx.innerHTML=s.x;dots.innerHTML=S.map((_,k)=>'<i class="'+(k==i?'on':'')+'"></i>').join('');
  nx.textContent=i==S.length-1?'Done':'Next';bk.style.visibility=i?'visible':'hidden';sk.style.visibility=i==S.length-1?'hidden':'visible';
  const e=s.sel&&document.querySelector(s.sel);if(e&&e.scrollIntoView)try{e.scrollIntoView({block:'center'})}catch(x){}
  setTimeout(()=>{if(!el.classList.contains('on'))return;let r=null;const e2=s.sel&&document.querySelector(s.sel);if(e2&&e2.offsetWidth>0)r=e2.getBoundingClientRect();
   if(r){const p=6;hole.style.left=(r.left-p)+'px';hole.style.top=(r.top-p)+'px';hole.style.width=(r.width+2*p)+'px';hole.style.height=(r.height+2*p)+'px';hole.classList.add('on')}
   else{hole.style.left='50%';hole.style.top='45%';hole.style.width='0';hole.style.height='0';hole.classList.remove('on')}
   const low=r&&(r.top+r.height/2)>innerHeight*0.5;card.style.top=low?'70px':'auto';card.style.bottom=low?'auto':'64px'},s.pre?420:80)}
 nx.onclick=()=>{if(i>=S.length-1)done();else show(i+1)};bk.onclick=()=>show(i-1);sk.onclick=done;
 return{start(){el.classList.add('on');show(0)},done}})();
setTimeout(()=>{let t=setInterval(()=>{if($('#modal').classList.contains('open'))return;clearInterval(t);let seen=0;try{seen=localStorage.getItem('pytour')}catch(e){}if(!seen)setTimeout(()=>PYTOUR.start(),500)},600)},1100)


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
 const G=[['Basics',['01_basics.py','04_time_random_sys_os.py'],'Examples that show the basic features of Python language.'],['Math and data',['05_math.py','06_numpy.py','07_matplotlib.py'],'Examples for math, NumPy and Matplotlib plotting.'],['Games and windows',['02_tkinter.py','03_pygame.py','08_turtle.py'],'Examples that show usage of Tkinter, pygame and turtle.'],['Camera and sound',['09_opencv_camera.py','10_microphone.py'],'Use the phone camera and microphone.'],['OpenCV',['21_opencv_image_tricks.py','22_opencv_camera_edges.py','23_opencv_face_detect.py','24_opencv_color_tracker.py','25_opencv_motion_detect.py','26_opencv_qr_reader.py','09_opencv_camera.py'],'Examples that show usage of the OpenCV computer vision library. All free here.'],['TensorFlow',['27_tf_hello.py','28_tf_linear_fit.py','30_tf_xor.py','29_tf_mnist.py','31_tflite_depth.py'],'Examples that show usage of TensorFlow and Keras. All free here.'],['PyTorch',['32_torch_autograd.py','34_torch_cnn_shapes.py','16_torch_mnist.py','33_torch_classify_image.py','17_torch_check.py'],'Examples that show usage of PyTorch and torchvision. All free here.'],['Phone',['11_gps_location.py'],'Use the phone GPS location.'],['Projects',['40_snake.py','41_simon.py','42_whack.py','43_bounce.py','44_walker3d.py','45_digit_draw.py','46_myfont.py','47_sound_numpy.py','48_sound_pad.py','49_squares.py','50_picture_border.py'],'Small complete projects: games, a digit-reading AI, your own font, sound and OpenCV tools.'],['Vision and AI',['12_walking_guide.py','13_sign_trainer.py','14_omnivision_live.py','15_room_map.py','18_benchmark.py'],'Bigger projects: walking guide, sign reader, live 3D room map and more.'],['Windows (OpenGL)',['19_pyglet_ball.py','20_arcade_ball.py'],'pyglet and Arcade windows shown in the Output tab (window mode).'],['Kivy',['21_kivy_counter.py','22_kivy_paint.py','23_kivy_pictures.py'],'Kivy apps. Open the Desktop tab to touch them.']];
 const by={},used=new Set();samples.forEach(x=>by[x.name]=x);G.forEach(g=>g[1].forEach(n=>used.add(n)));
 const rest=samples.filter(x=>!used.has(x.name));
 const el=(tag,cls,txt)=>{const e=document.createElement(tag);e.className=cls;e.textContent=txt;return e};
 const card=(title,desc,fn)=>{const c=el('button','scard','');c.append(el('b','',title),el('span','',desc));c.onclick=fn;return c};
 const home=()=>{b.textContent='';
  G.forEach(g=>{const it=g[1].map(n=>by[n]).filter(Boolean);if(it.length)b.appendChild(card(g[0],(g[2]||'')+' ('+it.length+')',()=>sub(g[0],it,0)))});
  LIBS.forEach(L=>b.appendChild(card(L[1]+' examples (all)',L[2],()=>exlib(L[0],L[1]))));
  if(rest.length)b.appendChild(card('More examples',rest.length+' small examples',()=>sub('More examples',rest,1)));
  fetch('/ex_usage').then(r=>r.json()).then(u=>{const tot=Math.round((u.download+u.copies)*10)/10;if(!(tot>0||u.kivy))return;
   const x=el('button','smore','Uninstall ALL downloaded examples ('+tot+' MB'+(u.kivy?' + Kivy examples':'')+')');
   x.onclick=()=>{if(!confirm('Delete every downloaded example library AND all example copies in your projects folder? Your own scripts are not touched, but any edits you made to copied examples are lost.'))return;
    fetch('/ex_remove_all',{method:'POST',body:JSON.stringify({what:'both'})}).then(r=>r.json()).then(o=>{toast(o.msg);home()})};b.appendChild(x)})};
 const sub=(name,it,plain)=>{b.textContent='';const back=el('button','smore','< All categories');back.onclick=home;b.append(back,el('div','shead',name));
  it.forEach(x=>{if(plain){const c=el('button','smore',x.name);c.onclick=()=>openSample(x);b.appendChild(c)}else b.appendChild(card(x.title,x.desc,()=>openSample(x)))})};
 const LIBS=[['kivy','Kivy','Every official Kivy example, including Showcase.'],['open3d','Open3D','Official 3D examples (point clouds, meshes, visualization).'],['pytorch','PyTorch','Official PyTorch examples: MNIST, GAN, VAE, translation and more.'],['keras','TensorFlow / Keras','Over 200 Keras examples: vision, text, audio, time series.'],['opencv','OpenCV','Official OpenCV Python samples.'],['sklearn','scikit-learn','Official scikit-learn examples (about 280).'],['pygame','pygame','Official pygame examples: aliens, chimp, fonts, sound and more.'],['turtle','Turtle demos','Python turtle drawing demos: clock, tree, peace, minimal hanoi and more.'],['algos','Algorithms','TheAlgorithms: sorting, search, maths, graphs, ciphers and more (about 1,400).'],['mpl','Matplotlib','Official Matplotlib gallery examples (about 500).']];
 let exTok=0;
 const exlib=(id,name)=>{b.textContent='';const tok=++exTok;const back=el('button','smore','< All categories');back.onclick=home;b.append(back,el('div','shead',name+' examples'));
  fetch('/ex?src='+id).then(r=>r.json()).then(k=>{
   if(tok!==exTok)return;
   if(!k.installed){b.appendChild(el('div','shead','Not downloaded yet (about '+k.mb+' MB, free, needs internet).'));const ins=el('button','smore','Download '+name+' examples');
    ins.onclick=()=>{fetch('/ex_install',{method:'POST',body:JSON.stringify({src:id})});ins.textContent='Downloading... (progress is in the Libs tab)';ins.disabled=true;let n=0;
     const t=setInterval(()=>{n++;if(tok!==exTok||n>150){clearInterval(t);return}
      fetch('/ex?src='+id).then(r=>r.json()).then(z=>{if(z.installed){clearInterval(t);exlib(id,name)}})},3000)};b.appendChild(ins);return}
   const rm=(what,label)=>{const x=el('button','smore',label);x.onclick=()=>{if(!confirm(label+'?'+(what=='copies'?' Your edits to those copies will be lost.':'')))return;
     fetch('/ex_remove',{method:'POST',body:JSON.stringify({src:id,what:what})}).then(r=>r.json()).then(o=>{toast(o.msg);home()})};b.appendChild(x)};
   if(k.kind!=='module')rm('download','Delete the '+name+' download'+(k.used?' ('+k.used+' MB)':''));
   if(k.copies>0)rm('copies','Delete my copied '+name+' examples ('+k.copies+' MB)');
   k.cats.forEach(c=>b.appendChild(card(c.name,c.items.length+' examples',()=>excat(id,name,c))))})};
 const excat=(id,name,c)=>{b.textContent='';const back=el('button','smore','< '+name);back.onclick=()=>exlib(id,name);b.append(back,el('div','shead',c.name));
  c.items.forEach(x=>{const e=el('button','smore',x.label);e.onclick=()=>{fetch('/ex_open',{method:'POST',body:JSON.stringify({src:id,rel:x.rel})}).then(r=>r.json()).then(o=>{
    if(!o.ok){toast('could not open that example');return}
    fetch('/read?file='+encodeURIComponent(o.file)).then(r=>r.text()).then(t=>openSample({name:o.file,code:t}))})};b.appendChild(e)})};
 home();modal('Samples',b)}

function stepper(label,get,set,min,max,step){const row=document.createElement('div');row.className='mrow';const s=document.createElement('span'),m=document.createElement('button'),p=document.createElement('button');
 m.textContent='−';p.textContent='+';const show=()=>s.textContent=label+': '+get();show();
 m.onclick=()=>{set(Math.max(min,get()-step));show();applyS()};p.onclick=()=>{set(Math.min(max,get()+step));show();applyS()};row.append(s,m,p);return row}
function toggle(label,get,set){const row=document.createElement('div');row.className='mrow';const s=document.createElement('span'),b=document.createElement('button');s.textContent=label;
 const show=()=>b.textContent=get()?'ON':'OFF';show();b.onclick=()=>{set(!get());show();applyS()};row.append(s,b);return row}
// ---- actions
const A={
 tour:()=>{try{close()}catch(e){}PYTOUR.start()},
 async desktop(){close();if($('#deskov'))return;
  const ov=document.createElement('div');ov.id='deskov';
  ov.style.cssText='position:fixed;inset:0;z-index:9999;background:#111;display:flex;flex-direction:column';
  const bar=document.createElement('div');bar.style.cssText='display:flex;gap:6px;align-items:center;padding:6px 8px;background:#1b1b1b;color:#eee;font-size:14px;flex-wrap:wrap';
  const msg=document.createElement('span');msg.style.cssText='flex:1;min-width:90px';msg.textContent='Starting desktop...';
  const mk=(t)=>{const b=document.createElement('button');b.textContent=t;b.style.cssText='padding:6px 10px';return b};
  const qual=document.createElement('select');qual.style.cssText='padding:6px';
  [['0.7','Fast'],['1','Normal'],['1.5','Sharp'],['3','Full (slow)']].forEach(o=>{const op=document.createElement('option');op.value=o[0];op.textContent=o[1];qual.appendChild(op)});
  let q='1';try{q=localStorage.getItem('pyout_deskq')||'1'}catch(e){}qual.value=q;
  const kb=mk('⌨ Keys'),full=mk('Full'),hide=mk('Hide'),stop=mk('Stop');
  bar.append(msg,qual,kb,full,hide,stop);
  const body=document.createElement('div');body.style.cssText='flex:1;position:relative;min-height:0';
  const inp=document.createElement('input');inp.autocomplete='off';inp.autocapitalize='off';inp.spellcheck=false;
  inp.style.cssText='position:absolute;left:0;right:0;bottom:0;z-index:3;display:none;padding:12px;font-size:18px;background:#222;color:#fff;border:1px solid #555';
  const SEN='​';
  const send=(o)=>fetch('/desktop/type',{method:'POST',body:JSON.stringify(o)}).then(r=>r.json()).then(r=>{if(!r.ok)toast(r.error||'could not type')}).catch(()=>{});
  inp.oninput=()=>{const v=inp.value;if(v.length<SEN.length){send({key:'BackSpace'})}else{const t=v.replace(SEN,'');if(t)send({text:t})}inp.value=SEN};
  inp.onkeydown=(e)=>{const m={Enter:'Return',Backspace:'BackSpace',Tab:'Tab',Escape:'Escape',ArrowLeft:'Left',ArrowRight:'Right',ArrowUp:'Up',ArrowDown:'Down'}[e.key];if(m){e.preventDefault();send({key:m});inp.value=SEN}};
  kb.onclick=()=>{if(inp.style.display==='block'){inp.style.display='none';inp.blur()}else{inp.style.display='block';inp.value=SEN;inp.focus()}};
  const fb=document.createElement('button');fb.textContent='✕';fb.style.cssText='position:absolute;top:6px;right:6px;z-index:2;opacity:.45;display:none;padding:4px 10px';
  full.onclick=()=>{bar.style.display='none';fb.style.display='block'};fb.onclick=()=>{bar.style.display='flex';fb.style.display='none'};
  body.append(fb,inp);ov.append(bar,body);document.body.appendChild(ov);
  hide.onclick=()=>ov.remove();
  stop.onclick=async()=>{await fetch('/desktop/stop',{method:'POST',body:'{}'}).catch(()=>{});ov.remove();toast('Desktop stopped')};
  let frame=null;
  const go=async()=>{
   const k=parseFloat(qual.value)||1;
   msg.textContent='Starting desktop...';if(frame){frame.remove();frame=null}
   let r;try{r=await (await fetch('/desktop/start',{method:'POST',body:JSON.stringify({size:(Math.round(Math.min(1200,innerWidth*k)/2)*2)+'x'+(Math.round(Math.min(2400,innerHeight*k)/2)*2)})})).json()}catch(e){r={ok:false,error:'runner not reachable'}}
   if(!r.ok){msg.textContent='Desktop could not start';const h=document.createElement('div');h.style.cssText='padding:18px;color:#eee;font-size:15px;line-height:1.5';
    h.textContent=r.error||'unknown error';body.appendChild(h);
    if(r.missing&&r.missing.length){const c=document.createElement('pre');c.style.cssText='background:#000;padding:10px;user-select:all;white-space:pre-wrap';c.textContent='apt install -y '+r.missing.join(' ');h.append(document.createElement('br'),'Run this in Ubuntu (Termux), then tap Desktop again:',c)}
    stop.style.display='none';return}
   msg.textContent='Desktop';
   frame=document.createElement('iframe');frame.style.cssText='position:absolute;inset:0;width:100%;height:100%;border:0;background:#000';
   frame.src='http://127.0.0.1:'+r.port+'/vnc.html?autoconnect=true&resize=scale&reconnect=true&show_dot=true&quality=5&compression=1&_='+Date.now();body.insertBefore(frame,body.firstChild)};
  qual.onchange=()=>{try{localStorage.setItem('pyout_deskq',qual.value)}catch(e){}go()};
  go()},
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
 theme(){close();themePicker(false)},
 snips(){close();modal('Snippets',snipsUI());$('#mcard').scrollTop=0;setTimeout(()=>{$('#mcard').scrollTop=0},50)},
 settings(){close();const b=document.createElement('div');
  b.append(stepper('Editor font size',()=>S.fs,v=>S.fs=v,10,24,1),toggle('Auto-save while typing',()=>S.auto,v=>S.auto=v),toggle('Symbol bar',()=>S.sym,v=>S.sym=v),toggle('Show camera / mic buttons',()=>S.btn,v=>S.btn=v),toggle('Mistake warnings (pyflakes)',()=>S.lint!==false,v=>S.lint=v));modal('Settings',b)},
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
