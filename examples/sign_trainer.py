# SIGN TRAINER: teach the phone YOUR signs (letters or words, any sign language), then it reads them live.
# 1) Collect: pick a name (A, HELLO, ...) and show the sign inside the box. It takes 60 photos.
# 2) Test: checks how well it learned (hides 20% of the photos and guesses them).
# 3) Live: shows the sign you make, builds words, and speaks the sentence.
# Special names you can teach: NOTHING (teach it with NO hand in the box so it can say "no sign"), SPACE (adds a space), DELETE (removes the last letter), SPEAK (says the sentence).
import os, sys, time, json, glob, threading, queue
import numpy as np
import cv2

D = "/root/drowsiness_lab/signs/"
BOX = 0.60            # the hand box is this fraction of the picture height, in the middle
PHOTOS = 60           # photos per sign
HOLD_SECONDS = 1.0    # hold a sign steady this long to type it
K = 5                 # nearest neighbours
SIZE = 64
os.makedirs(D, exist_ok=True)

# ---------- voice (own thread, so the camera never waits) ----------
try:
    import pyttsx3
except Exception:
    pyttsx3 = None
say_q = queue.Queue(maxsize=1)
def _voice():
    eng = pyttsx3.init(); eng.setProperty("rate", 170)
    while True:
        t = say_q.get()
        eng.say(t); eng.runAndWait()
if pyttsx3:
    threading.Thread(target=_voice, daemon=True).start()
def speak(t):
    print("SAY:", t)
    if not pyttsx3: return
    try:
        while True: say_q.get_nowait()
    except queue.Empty:
        pass
    say_q.put_nowait(t)

# ---------- features ----------
hog = cv2.HOGDescriptor((SIZE, SIZE), (16, 16), (8, 8), (8, 8), 9)
def crop(frame):
    h, w = frame.shape[:2]
    s = int(min(h, w) * BOX)
    x0, y0 = (w - s) // 2, (h - s) // 2
    return frame[y0:y0 + s, x0:x0 + s], (x0, y0, s)
def feature(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    g = cv2.resize(g, (SIZE, SIZE))
    g = cv2.createCLAHE(2.0, (4, 4)).apply(g)           # steadier in different light
    return hog.compute(g).ravel().astype(np.float32)
def draw_box(frame, text, color=(0, 255, 255)):
    _, (x0, y0, s) = crop(frame)
    cv2.rectangle(frame, (x0, y0), (x0 + s, y0 + s), color, 2)
    cv2.putText(frame, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

def read(cap):
    ok, f = cap.read()
    if not ok: return None
    h, w = f.shape[:2]; k = 480.0 / max(h, w)
    return cv2.resize(f, (int(w * k), int(h * k)))

# ---------- 1. collect ----------
def collect(cap):
    name = input("Name of the sign (A, B, HELLO, SPACE ...): ").strip().upper().replace(" ", "_")
    if not name: return
    folder = os.path.join(D, name); os.makedirs(folder, exist_ok=True)
    n0 = len(glob.glob(os.path.join(folder, "*.jpg")))
    for c in (3, 2, 1):
        t0 = time.time()
        while time.time() - t0 < 1:
            f = read(cap)
            if f is None: print("camera error"); return
            draw_box(f, "Get ready: %s in %d" % (name, c)); cv2.imshow("sign trainer", f); cv2.waitKey(1)
    got, last = 0, 0.0
    while got < PHOTOS:
        f = read(cap)
        if f is None: break
        roi, _ = crop(f)
        if time.time() - last > 0.2:
            cv2.imwrite(os.path.join(folder, "%05d.jpg" % (n0 + got)), roi); got += 1; last = time.time()
        draw_box(f, "%s  %d/%d  (move the hand a little)" % (name, got, PHOTOS), (0, 255, 0))
        cv2.imshow("sign trainer", f); cv2.waitKey(1)
    print("saved %d photos for %s (total %d)" % (got, name, n0 + got))

# ---------- load / test ----------
def load():
    X, y, names = [], [], []
    for d in sorted(glob.glob(os.path.join(D, "*", ""))):
        name = os.path.basename(os.path.dirname(d))
        files = sorted(glob.glob(d + "*.jpg"))
        if len(files) < 10: continue
        names.append(name)
        for fp in files:
            im = cv2.imread(fp)
            if im is None: continue
            X.append(feature(im)); y.append(len(names) - 1)
    return (np.array(X, np.float32), np.array(y, np.int32), names) if names else (None, None, [])

def knn(X, y):
    m = cv2.ml.KNearest_create(); m.setDefaultK(K); m.train(X, cv2.ml.ROW_SAMPLE, y); return m

def predict(model, f, ncls):
    _, res, nb, dist = model.findNearest(f[None], K)
    lab = int(res[0, 0]); agree = float((nb[0] == lab).mean())
    return lab, agree, float(dist[0].mean())

def test():
    X, y, names = load()
    if X is None or len(names) < 2:
        print("Teach at least 2 signs first (option 1)."); return
    rng = np.random.default_rng(0); idx = rng.permutation(len(X)); cut = int(len(X) * 0.8)
    tr, te = idx[:cut], idx[cut:]
    m = knn(X[tr], y[tr]); hit = {n: [0, 0] for n in names}
    for i in te:
        lab, _, _ = predict(m, X[i], len(names)); hit[names[y[i]]][1] += 1; hit[names[y[i]]][0] += int(lab == y[i])
    tot = sum(v[0] for v in hit.values()); n = sum(v[1] for v in hit.values())
    print("Overall: %.0f%% right (%d of %d hidden photos)" % (100.0 * tot / n, tot, n))
    for k, (a, b) in hit.items(): print("  %-10s %3.0f%%" % (k, 100.0 * a / max(b, 1)))
    print("Tip: photos from the SAME session look alike, so live accuracy is lower. Teach in different light and angles.")

# ---------- 3. live ----------
def live(cap):
    X, y, names = load()
    if X is None:
        print("Teach some signs first (option 1)."); return
    m = knn(X, y); print("Signs I know:", ", ".join(names))
    speak("Sign reader ready")
    sentence, cur, since, fired = "", None, 0.0, False
    votes = []; t_end = time.time() + 600
    while time.time() < t_end:
        f = read(cap)
        if f is None: break
        roi, _ = crop(f)
        lab, agree, d = predict(m, feature(roi), len(names))
        sure = agree >= 0.8
        votes = (votes + [names[lab] if sure else None])[-6:]
        top = max(set(votes), key=votes.count) if votes else None
        stable = top if top is not None and votes.count(top) >= 5 else None
        now = time.time()
        if stable != cur: cur, since, fired = stable, now, False
        if cur and not fired and now - since >= HOLD_SECONDS:
            fired = True
            if cur == "SPACE": sentence += " "
            elif cur == "DELETE": sentence = sentence[:-1]
            elif cur == "SPEAK": speak(sentence.strip() or "nothing yet")
            elif cur == "NOTHING": pass
            elif len(cur) == 1: sentence += cur
            else: sentence = (sentence if (not sentence or sentence.endswith(" ")) else sentence + " ") + cur + " "
            print("typed:", cur, "->", repr(sentence))
        prog = min(1.0, (now - since) / HOLD_SECONDS) if cur and not fired else 0
        draw_box(f, "%s  (%.0f%%)" % (names[lab] if sure else "?", 100 * agree), (0, 255, 0) if stable else (0, 200, 255))
        h, w = f.shape[:2]
        cv2.rectangle(f, (0, h - 6), (int(w * prog), h), (0, 255, 0), -1)
        cv2.putText(f, sentence[-28:], (10, h - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        cv2.imshow("sign trainer", f); cv2.waitKey(1)
    print("Sentence:", sentence)

def main():
    cap = cv2.VideoCapture(0)
    if not cap.isOpened(): print("Cannot open the camera"); return
    while True:
        known = [os.path.basename(os.path.dirname(d)) + "(%d)" % len(glob.glob(d + "*.jpg")) for d in sorted(glob.glob(D + "*/"))]
        print("\nSigns taught:", ", ".join(known) or "none yet")
        c = input("1 = teach a sign   2 = test how well   3 = LIVE   4 = delete a sign   0 = quit : ").strip()
        if c == "1": collect(cap)
        elif c == "2": test()
        elif c == "3": live(cap)
        elif c == "4":
            n = input("Sign to delete: ").strip().upper()
            for fp in glob.glob(os.path.join(D, n, "*.jpg")): os.remove(fp)
            print("deleted", n)
        elif c == "0": break
    cap.release()

if __name__ == "__main__":
    main()
