# OMNIVISION LIVE: real-time look like the research demos.
# Shows the 3D room being built as colored dots, your path (green line), the camera positions (red pyramids),
# and two small pictures: "Last Keyframe" and "Current Image". Walk slowly. Stop with the red square.
import os, sys, time
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import cv2
import numpy as np

D = "/root/drowsiness_lab/"
SOURCE = 0                      # 0 = live camera, or a video path such as D + "room_video.mp4"
MAX_SECONDS = 180               # stops by itself after this long
STEP = 0.05                     # assumed camera move per tracked frame (one camera cannot know the real size)
MOVE_PX = 10                    # new keyframe after the picture moved this many pixels
STRIDE = 4                      # use every 4th pixel for the map
VOXEL = 0.03                    # merge dots closer than this (keeps the map light)
MAX_DOTS = 70000
VIEW_W, VIEW_H = 640, 480
FAKE_DEPTH = os.environ.get("OMNI_FAKE") == "1"   # only for testing without the AI model

print("--- OMNIVISION LIVE ---")
if FAKE_DEPTH:
    def depth_of(rgb, w, h):
        yy = np.linspace(0, 1, h, dtype=np.float32)[:, None] * np.ones((1, w), np.float32)
        xx = np.ones((h, 1), np.float32) * np.linspace(0, 1, w, dtype=np.float32)[None]
        return 1.0 / (0.4 + 0.5 * (1 - yy) + 0.3 * np.abs(xx - 0.5))
else:
    import tensorflow as tf
    interp = tf.lite.Interpreter(model_path=D + "midas_small.tflite")
    interp.allocate_tensors()
    inp, out = interp.get_input_details()[0], interp.get_output_details()[0]
    MEAN = np.array([0.485, 0.456, 0.406], np.float32); STD = np.array([0.229, 0.224, 0.225], np.float32)
    def depth_of(rgb, w, h):                       # RGB -> depth (bigger = farther)
        x = ((cv2.resize(rgb, (256, 256)).astype(np.float32) / 255.0 - MEAN) / STD)[None]
        interp.set_tensor(inp["index"], x); interp.invoke()
        d = cv2.resize(np.squeeze(interp.get_tensor(out["index"])), (w, h))
        d = (d - d.min()) / (d.max() - d.min() + 1e-9)    # MiDaS = inverse depth: bigger = closer
        return 1.0 / (d + 0.25)

def small(img):
    hh, ww = img.shape[:2]; k = 320.0 / max(hh, ww)
    return cv2.resize(img, (int(ww * k), int(hh * k)))

cap = cv2.VideoCapture(SOURCE)
ret, frame = cap.read()
if not ret:
    print("Cannot open", SOURCE); sys.exit()
frame = small(frame)
old_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
h, w = old_gray.shape
fx = fy = 0.9 * max(w, h); cx, cy = w / 2.0, h / 2.0
K = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]])
feature_params = dict(maxCorners=150, qualityLevel=0.2, minDistance=7, blockSize=7)
lk_params = dict(winSize=(15, 15), maxLevel=2, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 10, 0.03))
p0 = cv2.goodFeaturesToTrack(old_gray, mask=None, **feature_params)
uu, vv = np.meshgrid(np.arange(0, w, STRIDE), np.arange(0, h, STRIDE)); uu, vv = uu.ravel(), vv.ravel()

R_f, t_f = np.eye(3), np.zeros(3)
pts = np.zeros((0, 3), np.float32); cols = np.zeros((0, 3), np.uint8)       # the map (colors are BGR for drawing)
path, frusta = [], []                                                         # camera centers and orientations
last_key_img, last_new = frame.copy(), None
fresh = 0                                                                     # number of newest dots shown in rainbow

def voxelize(P, C):
    key = np.floor(P / VOXEL).astype(np.int64)
    _, idx = np.unique(key[:, 0] * 73856093 ^ key[:, 1] * 19349663 ^ key[:, 2] * 83492791, return_index=True)
    return P[idx], C[idx]

def frustum_lines(R, t, s=0.25):
    a = s * 0.6; b = s * 0.45
    cs = np.array([[-a, -b, s], [a, -b, s], [a, b, s], [-a, b, s]])
    cs = (R @ cs.T).T + t
    L = [(t, cs[i]) for i in range(4)] + [(cs[i], cs[(i + 1) % 4]) for i in range(4)]
    return L

def render(azim):
    """Draw the map from a camera that looks down at it at an angle (like the demo picture)."""
    img = np.full((VIEW_H, VIEW_W, 3), (38, 38, 34), np.uint8)
    if len(pts) < 50: return img
    up = np.array([0, -1.0, 0])
    c = np.median(pts, axis=0)
    ext = np.percentile(np.abs(pts - c), 95, axis=0).max() + 1e-6
    el = np.radians(50)
    f = np.array([np.sin(azim) * np.cos(el), -np.sin(el), np.cos(azim) * np.cos(el)])   # looks forward and DOWN (y is down in map)
    right = np.cross(f, up); right /= np.linalg.norm(right)
    tup = np.cross(right, f)
    scale = 0.42 * min(VIEW_W, VIEW_H) / ext
    def proj(P):
        q = P - c
        x = q @ right; y = q @ tup; z = q @ f
        return (VIEW_W / 2 + x * scale).astype(np.int32), (VIEW_H / 2 - y * scale).astype(np.int32), z
    sx, sy, z = proj(pts)
    ok = (sx >= 2) & (sx < VIEW_W - 2) & (sy >= 2) & (sy < VIEW_H - 2)
    order = np.argsort(-z[ok])                                   # far first, near last
    X, Y, C = sx[ok][order], sy[ok][order], cols[ok][order]
    if fresh > 0:                                                # newest keyframe in rainbow, like the demo
        newest = np.zeros(len(pts), bool); newest[-fresh:] = True
        rb = cv2.applyColorMap(np.clip(((pts[-fresh:, 1] - pts[-fresh:, 1].min()) / (np.ptp(pts[-fresh:, 1]) + 1e-6) * 255), 0, 255).astype(np.uint8)[:, None], cv2.COLORMAP_TURBO)[:, 0]
        Cn = cols.copy(); Cn[-fresh:] = rb
        C = Cn[ok][order]
    for dx in (-1, 0, 1):                                       # each dot is 3x3 pixels so the map looks solid
        for dy in (-1, 0, 1):
            img[Y + dy, X + dx] = C
    if len(path) > 1:
        P = np.array(path); px, py, _ = proj(P)
        for i in range(len(P) - 1):
            cv2.line(img, (px[i], py[i]), (px[i + 1], py[i + 1]), (0, 220, 0), 2, cv2.LINE_AA)
    for R, t in frusta[-25:]:
        L = frustum_lines(R, t)
        A = np.array([a for a, b in L]); B = np.array([b for a, b in L])
        ax, ay, _ = proj(A); bx, by, _ = proj(B)
        for i in range(len(L)):
            cv2.line(img, (ax[i], ay[i]), (bx[i], by[i]), (40, 40, 235), 1, cv2.LINE_AA)
    return img

def hud(img, cur, keyimg, kf, fps, secs):
    cv2.putText(img, "Real-time", (8, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    cv2.putText(img, "keyframes %d  %.1f fps  %ds" % (kf, fps, secs), (8, 52), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1)
    BW, BH = 150, 112                                  # each little picture fits in a 150 x 112 box
    for i, (title, pic) in enumerate((("Last Keyframe", keyimg), ("Current Image", cur))):
        k = min(BW / pic.shape[1], BH / pic.shape[0])
        th = cv2.resize(pic, (max(1, int(pic.shape[1] * k)), max(1, int(pic.shape[0] * k))))
        x0, y0 = VIEW_W - BW - 6, 4 + i * (BH + 26)
        cv2.rectangle(img, (x0 - 2, y0 - 2), (x0 + BW + 2, y0 + BH + 20), (255, 255, 255), 1)
        img[y0 + 18:y0 + 18 + th.shape[0], x0:x0 + th.shape[1]] = th
        cv2.putText(img, title, (x0 + 2, y0 + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1)
    return img

keyframes, since_key, frame_count, azim = 0, 0.0, 0, 0.0
t_start = time.time(); t_last = t_start; fps = 0.0
print("Walk slowly! The 3D room builds on the screen.")
while time.time() - t_start < MAX_SECONDS:
    ret, new_frame = cap.read()
    if not ret: break
    frame_count += 1
    new_frame = small(new_frame)
    new_gray = cv2.cvtColor(new_frame, cv2.COLOR_BGR2GRAY)
    moved = 0.0
    if p0 is not None and len(p0) >= 8:
        p1, st, err = cv2.calcOpticalFlowPyrLK(old_gray, new_gray, p0, None, **lk_params)
        if p1 is not None:
            ok = st.ravel() == 1
            gn, go = p1[ok].reshape(-1, 2), p0[ok].reshape(-1, 2)
            if len(gn) >= 12:
                moved = float(np.median(np.linalg.norm(gn - go, axis=1)))
                if moved > 1.0:
                    try:
                        E, m = cv2.findEssentialMat(go, gn, K, method=cv2.RANSAC, prob=0.999, threshold=1.5)
                        if E is not None and E.shape == (3, 3):
                            _, R, t, m2 = cv2.recoverPose(E, go, gn, K)
                            if int(m2.sum()) >= 8:
                                t_f = t_f + R_f @ (-R.T @ t.ravel()) * STEP
                                R_f = R_f @ R.T
                    except cv2.error:
                        pass
            p0 = gn.reshape(-1, 1, 2) if len(gn) else None
    old_gray = new_gray
    if p0 is None or len(p0) < 20:
        p0 = cv2.goodFeaturesToTrack(old_gray, mask=None, **feature_params)

    since_key += moved
    if (since_key > MOVE_PX and frame_count % 3 == 0) or (keyframes == 0 and frame_count == 5):
        since_key = 0.0; keyframes += 1
        Z = depth_of(cv2.cvtColor(new_frame, cv2.COLOR_BGR2RGB), w, h)[vv, uu]
        pc = np.stack([(uu - cx) * Z / fx, (vv - cy) * Z / fy, Z], axis=1)
        newP = ((R_f @ pc.T).T + t_f).astype(np.float32)
        newC = new_frame[vv, uu]
        newP, newC = voxelize(newP, newC)
        pts = np.vstack([pts, newP]); cols = np.vstack([cols, newC]); fresh = len(newP)
        if len(pts) > MAX_DOTS:
            pts, cols = voxelize(pts, cols); fresh = 0
            if len(pts) > MAX_DOTS:
                i = np.random.choice(len(pts), MAX_DOTS, replace=False); pts, cols = pts[i], cols[i]
        path.append(t_f.copy()); frusta.append((R_f.copy(), t_f.copy()))
        last_key_img = new_frame.copy()
        print("keyframe %d  dots %d" % (keyframes, len(pts)))
    elif frame_count % 5 == 0 and len(path):
        path[-1:] = [path[-1]]
    if frame_count % 3 == 0 or keyframes <= 1:
        azim += 0.01 if keyframes > 2 else 0
        view = render(azim)
        now = time.time(); fps = 0.9 * fps + 0.1 * (3.0 / max(now - t_last, 1e-3)); t_last = now
        cv2.imshow("omnivision live", hud(view, new_frame, last_key_img, keyframes, fps, now - t_start))
        cv2.waitKey(1)
    if SOURCE != 0:
        cap.grab()

cap.release()
if len(pts) < 50:
    print("No map yet. Walk slowly with the camera on the room."); sys.exit()
np.save(D + "omnivision_points.npy", pts.astype(np.float32))
print("Saved %d dots to omnivision_points.npy (run room_map.py next)." % len(pts))
try:
    import open3d as o3d
    pc = o3d.geometry.PointCloud()
    pc.points = o3d.utility.Vector3dVector(pts * np.array([1, -1, -1]))
    pc.colors = o3d.utility.Vector3dVector(cols[:, ::-1] / 255.0)
    o3d.io.write_point_cloud(D + "omnivision_map.ply", pc)
    print("Opening the 3D view (1 finger rotate, 2 fingers zoom)")
    o3d.visualization.draw_geometries([pc])
except Exception as e:
    print("Open3D view skipped:", e)
