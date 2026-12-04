# WALKING GUIDE: the phone camera looks ahead and TELLS you where it is safe to walk.
# Camera -> MiDaS depth AI -> left / center / right danger -> voice ("obstacle ahead, move left").
# Start with the phone at chest height, pointing forward. Stop with the red square.
import os, sys, time, threading, queue
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import cv2
import numpy as np

D = "/root/drowsiness_lab/"
MODEL = D + "midas_small.tflite"
SOURCE = 0                 # 0 = live camera. Or a video path to test, e.g. "/sdcard/Movies/room_video.mp4"
CALIBRATE_SECONDS = 4      # at the start, stand about 1 meter from a wall
WARN_M, STOP_M = 1.6, 0.8  # "careful" and "stop" distances in meters (approximate!)
SEEN_FRAMES = 3            # a danger must be seen this many frames in a row before we talk
REPEAT_SECONDS = 4         # do not repeat the same sentence faster than this
CLEAR_EVERY = 12           # say "path clear" at most this often (seconds)
FAKE_DEPTH = os.environ.get("GUIDE_FAKE") == "1"   # only for testing without the AI model

# ---------------- voice: runs in its own thread so the camera never waits for the speech ----------------
import pyttsx3
say_q = queue.Queue(maxsize=1)
def voice_loop():
    eng = pyttsx3.init()
    eng.setProperty("rate", 190)
    while True:
        text = say_q.get()
        if text is None:
            return
        eng.say(text)
        eng.runAndWait()
threading.Thread(target=voice_loop, daemon=True).start()
def speak(text):
    try:
        while True:                       # always keep only the NEWEST sentence
            say_q.get_nowait()
    except queue.Empty:
        pass
    say_q.put_nowait(text)
    print("SAY:", text)

# ---------------- depth AI ----------------
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
if FAKE_DEPTH:
    def closeness(rgb):                   # test stub: a "wall" that slowly moves across the picture
        h, w = rgb.shape[:2]
        time.sleep(0.3)                   # pretend the AI is slow, like on a phone
        c = np.full((h, w), 0.4, np.float32)
        x0 = int((time.time() * 40) % w)
        c[:, x0:x0 + w // 3] = 2.0
        return c
else:
    import tensorflow as tf
    interp = tf.lite.Interpreter(model_path=MODEL)
    interp.allocate_tensors()
    inp, out = interp.get_input_details()[0], interp.get_output_details()[0]
    def closeness(rgb):                   # MiDaS gives "closeness" (bigger = nearer), in its own units
        x = ((cv2.resize(rgb, (256, 256)).astype(np.float32) / 255.0 - MEAN) / STD)[None]
        interp.set_tensor(inp["index"], x)
        interp.invoke()
        d = np.squeeze(interp.get_tensor(out["index"])).astype(np.float32)
        return cv2.resize(d, (rgb.shape[1], rgb.shape[0]))

def zone_values(c):
    """closeness of the left / center / right part of the walking zone (middle band of the picture)."""
    h, w = c.shape
    band = c[int(h * 0.25):int(h * 0.70)]          # skip the floor right at your feet and the ceiling
    parts = np.array_split(band, 3, axis=1)
    return np.array([np.percentile(p, 85) for p in parts])   # the nearest stuff in each part

def decide(dist):
    """dist = smoothed distance in meters for [left, center, right]. Returns (level, sentence)."""
    L, C, R = dist
    if min(L, C, R) < STOP_M and C < STOP_M and L < WARN_M and R < WARN_M:
        return 3, "Stop. Blocked all around."
    if C < STOP_M:
        side = "left" if L > R else "right"
        return 3, "Stop. Obstacle very close. Move %s." % side
    if C < WARN_M:
        if L > WARN_M and L >= R:
            return 2, "Obstacle ahead. Move left."
        if R > WARN_M:
            return 2, "Obstacle ahead. Move right."
        return 2, "Obstacle ahead. Slow down."
    if L < STOP_M:
        return 1, "Something close on your left."
    if R < STOP_M:
        return 1, "Something close on your right."
    return 0, "Path clear."

# ---------------- main loop ----------------
def small(img):
    hh, ww = img.shape[:2]; k = 320.0 / max(hh, ww)
    return cv2.resize(img, (int(ww * k), int(hh * k)))

cap = cv2.VideoCapture(SOURCE)
if not cap.isOpened():
    print("Cannot open the camera / video:", SOURCE); sys.exit()
print("Walking Guide. Stand about 1 meter from a wall for the first", CALIBRATE_SECONDS, "seconds.")
speak("Walking guide ready. Stand one meter from a wall.")

# The depth AI is slow, so it works in its own thread on the NEWEST picture.
# The camera picture on screen stays smooth and live; the colors/boxes update whenever the AI finishes.
box = {"frame": None, "c": None, "z": None, "n": 0, "stop": False}
lock = threading.Lock()
def depth_worker():
    done = 0
    while not box["stop"]:
        with lock:
            f = box["frame"]
        if f is None or id(f) == done:
            time.sleep(0.01); continue
        done = id(f)
        c = closeness(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))
        z = zone_values(c)
        with lock:
            box["c"], box["z"], box["n"] = c, z, box["n"] + 1
threading.Thread(target=depth_worker, daemon=True).start()

ref_samples, REF = [], None
t_start = time.time()
smooth, streak, last_level, seen_n = None, 0, 0, 0
last_said, last_time, last_clear = "", 0.0, 0.0
text, level = "", 0
frames = 0
colors = {0: (0, 200, 0), 1: (0, 200, 255), 2: (0, 120, 255), 3: (0, 0, 255)}
try:
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames += 1
        frame = small(frame)
        with lock:
            box["frame"] = frame
            c, z, n = box["c"], box["z"], box["n"]
        vis = frame.copy()
        h, w = vis.shape[:2]

        if n != seen_n and z is not None:             # the AI finished a new picture
            seen_n = n
            if REF is None:
                ref_samples.append(float(z[1]))
                if time.time() - t_start >= CALIBRATE_SECONDS and len(ref_samples) >= 3:
                    REF = max(float(np.median(ref_samples)), 1e-3)
                    print("Calibrated. 1 meter = closeness %.2f" % REF)
                    speak("Calibrated. Start walking slowly.")
            else:
                dist = 1.0 / np.maximum(z / REF, 1e-3)    # rough meters (one camera = approximate)
                smooth = dist if smooth is None else 0.6 * smooth + 0.4 * dist
                level, text = decide(smooth)
                now = time.time()
                if level > 0:
                    streak = streak + 1 if level == last_level else 1
                    if streak >= SEEN_FRAMES and (text != last_said or now - last_time > REPEAT_SECONDS):
                        speak(text); last_said, last_time = text, now
                else:
                    streak = 0
                    if last_level > 0 and now - last_clear > 2:
                        speak("Path clear."); last_said, last_time, last_clear = "Path clear.", now, now
                    elif now - last_clear > CLEAR_EVERY and now - last_time > CLEAR_EVERY:
                        speak("Path clear."); last_said, last_time, last_clear = "Path clear.", now, now
                last_level = level

        if REF is None:
            left = CALIBRATE_SECONDS - (time.time() - t_start)
            cv2.putText(vis, "Calibrating %.0fs" % max(left, 0), (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        elif c is not None and smooth is not None:
            cn = np.clip(c / (REF * 2.0), 0, 1)
            if cn.shape[:2] != (h, w):
                cn = cv2.resize(cn, (w, h))
            heat = cv2.applyColorMap((cn * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
            vis = cv2.addWeighted(vis, 0.55, heat, 0.45, 0)
            for i, name in enumerate(("L", "C", "R")):
                x0, x1 = i * w // 3, (i + 1) * w // 3
                col = colors[3 if smooth[i] < STOP_M else 2 if smooth[i] < WARN_M else 0]
                cv2.rectangle(vis, (x0 + 2, int(h * 0.25)), (x1 - 2, int(h * 0.70)), col, 2)
                cv2.putText(vis, "%s %.1fm" % (name, smooth[i]), (x0 + 6, int(h * 0.25) - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)
            cv2.putText(vis, text, (10, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colors[level], 2)
        cv2.imshow("walking guide", vis)
        cv2.waitKey(1)
        if SOURCE != 0:
            time.sleep(0.03)                              # video test: play at about normal speed
finally:
    box["stop"] = True
    cap.release()
print("Walking Guide finished after", frames, "frames.")
