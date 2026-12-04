# ROOM MAP: turns the dots from omnivision.py into a floor plan and plans a walking path (A*).
# Run omnivision.py first (it saves omnivision_points.npy), then run this.
import os, sys, heapq, math
import numpy as np
import cv2

D = "/root/drowsiness_lab/"
POINTS = os.environ.get("ROOM_POINTS", D + "omnivision_points.npy")
CAM_HEIGHT = 1.40      # meters: how high you held the phone above the floor (this sets the real-world scale)
CELL = 0.10            # grid cell = 10 cm
ROBOT = 0.30           # keep this far away from obstacles (meters)
GOAL = None            # None = go to the farthest reachable spot, or GOAL = (x_meters, z_meters), z = forward
rng = np.random.default_rng(1)

P = np.load(POINTS).astype(np.float64)          # x right, y DOWN, z forward (first camera view = origin)
P = P[np.isfinite(P).all(axis=1)]
print("points:", len(P))
if len(P) < 500:
    print("Not enough points. Walk longer / more slowly in omnivision.py."); sys.exit()

def fit_plane(a, b, c):
    n = np.cross(b - a, c - a); L = np.linalg.norm(n)
    if L < 1e-9: return None
    n = n / L
    return n, -n @ a

def ransac(pts, ok_normal, tol, iters=400):
    best, best_cnt = None, 0
    for _ in range(iters):
        i = rng.choice(len(pts), 3, replace=False)
        pl = fit_plane(pts[i[0]], pts[i[1]], pts[i[2]])
        if pl is None or not ok_normal(pl[0]): continue
        cnt = int((np.abs(pts @ pl[0] + pl[1]) < tol).sum())
        if cnt > best_cnt: best, best_cnt = pl, cnt
    return best, best_cnt

# 1. FLOOR: the big flat surface whose normal points along "down" (y axis) and lies below the camera
span = np.percentile(P, 95, axis=0) - np.percentile(P, 5, axis=0)
tol = 0.03 * max(float(span.max()), 1e-6)
sub = P[rng.choice(len(P), min(len(P), 6000), replace=False)]
vertical = lambda n: abs(n[1]) > 0.9
fl, cnt = ransac(sub, vertical, tol)
if fl is None:
    print("Could not find the floor."); sys.exit()
n, c = fl
if c > 0: n, c = -n, -c                           # make the camera (origin) lie on the positive side...
# distance from camera to floor = |c| (plane n.p + c = 0, origin side)
h_cam = abs(c)
scale = CAM_HEIGHT / h_cam
print("floor found (%d dots). Camera is %.2f map-units above it -> scale %.3f m per unit" % (cnt, h_cam, scale))
up = -n if n[1] > 0 else n                         # unit vector pointing from floor up (toward camera)
if up @ np.array([0, -1.0, 0]) < 0: up = -up
H = (P @ up + (c if n @ up > 0 else -c)) * scale   # height above the floor in meters (approx)
H = np.where(np.isfinite(H), H, 0)
# horizontal coordinates in meters (drop the "up" part)
east = np.array([1.0, 0, 0]) - (np.array([1.0, 0, 0]) @ up) * up; east /= np.linalg.norm(east)
north = np.cross(east, up); north /= np.linalg.norm(north)
if north[2] < 0: north = -north
X, Z = (P @ east) * scale, (P @ north) * scale

# 2. OBSTACLES and WALLS: dots between knee and head height
mask = (H > 0.25) & (H < 1.9)
obs = np.stack([X[mask], Z[mask]], 1)
print("obstacle dots:", len(obs))
if len(obs) < 200:
    print("Almost nothing above the floor was seen."); sys.exit()

# walls = vertical planes, found one after another on the obstacle dots (as 2D lines)
walls, rest = [], obs.copy()
for k in range(4):
    if len(rest) < 150: break
    best, bc = None, 0
    for _ in range(300):
        i = rng.choice(len(rest), 2, replace=False)
        d = rest[i[1]] - rest[i[0]]; L = np.linalg.norm(d)
        if L < 0.5: continue
        nn = np.array([-d[1], d[0]]) / L
        cnt2 = int((np.abs((rest - rest[i[0]]) @ nn) < 0.08).sum())
        if cnt2 > bc: best, bc = (rest[i[0]], nn), cnt2
    if best is None or bc < max(80, 0.08 * len(obs)): break
    o, nn = best
    inl = np.abs((rest - o) @ nn) < 0.08
    pts_in = rest[inl]
    t = (pts_in - o) @ np.array([nn[1], -nn[0]])
    walls.append((o + t.min() * np.array([nn[1], -nn[0]]), o + t.max() * np.array([nn[1], -nn[0]]), bc))
    rest = rest[~inl]
print("walls found:", len(walls))
for i, (a, b, cn_) in enumerate(walls):
    print("  wall %d: %.1f m long (%d dots)" % (i + 1, np.linalg.norm(b - a), cn_))

# 3. COSTMAP
allxz = np.stack([X, Z], 1)
lo = np.percentile(allxz, 1, axis=0) - 0.3
hi = np.percentile(allxz, 99, axis=0) + 0.3
lo = np.minimum(lo, [-0.5, -0.5]); hi = np.maximum(hi, [0.5, 0.5])
gw, gh = int(math.ceil((hi[0] - lo[0]) / CELL)), int(math.ceil((hi[1] - lo[1]) / CELL))
gw, gh = min(gw, 400), min(gh, 400)
occ = np.zeros((gh, gw), np.uint8)
ix = ((obs[:, 0] - lo[0]) / CELL).astype(int); iz = ((obs[:, 1] - lo[1]) / CELL).astype(int)
good = (ix >= 0) & (ix < gw) & (iz >= 0) & (iz < gh)
cntgrid = np.zeros((gh, gw), np.int32)
np.add.at(cntgrid, (iz[good], ix[good]), 1)
occ[cntgrid >= 2] = 1
r = max(1, int(round(ROBOT / CELL)))
inflated = cv2.dilate(occ, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
start = (int((0 - lo[0]) / CELL), int((0 - lo[1]) / CELL))
inflated[max(0, start[1] - 1):start[1] + 2, max(0, start[0] - 1):start[0] + 2] = 0   # you stand here

# 4. A* path
def astar(grid, s, g):
    hq, came, cost = [(0, s)], {s: None}, {s: 0.0}
    while hq:
        _, cur = heapq.heappop(hq)
        if cur == g: break
        for dx, dz in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
            nx, nz = cur[0] + dx, cur[1] + dz
            if not (0 <= nx < grid.shape[1] and 0 <= nz < grid.shape[0]) or grid[nz, nx]: continue
            nc = cost[cur] + (1.414 if dx and dz else 1.0)
            if (nx, nz) not in cost or nc < cost[(nx, nz)]:
                cost[(nx, nz)] = nc; came[(nx, nz)] = cur
                heapq.heappush(hq, (nc + math.hypot(g[0] - nx, g[1] - nz), (nx, nz)))
    if g not in came: return None, cost
    path, cur = [], g
    while cur is not None: path.append(cur); cur = came[cur]
    return path[::-1], cost

if GOAL is None:
    _, cost = astar(inflated, start, (-1, -1))          # flood fill: how far can we get?
    goal = max(cost, key=cost.get)
else:
    goal = (int((GOAL[0] - lo[0]) / CELL), int((GOAL[1] - lo[1]) / CELL))
path, _ = astar(inflated, start, goal)
if path:
    print("path: %d steps, about %.1f meters" % (len(path), len(path) * CELL))
else:
    print("No path (the goal is blocked). Try another GOAL.")

# 5. PICTURE (top-down, forward = up)
S = max(2, min(8, 640 // max(gw, gh)))
img = np.full((gh, gw, 3), 30, np.uint8)
img[inflated > 0] = (90, 40, 60)
img[occ > 0] = (60, 60, 230)
img = cv2.resize(img, (gw * S, gh * S), interpolation=cv2.INTER_NEAREST)
def px(xz): return (int((xz[0] - lo[0]) / CELL * S), int((xz[1] - lo[1]) / CELL * S))
for a, b, _ in walls: cv2.line(img, px(a), px(b), (0, 215, 255), 2)
if path:
    for a, b in zip(path[:-1], path[1:]): cv2.line(img, (a[0]*S+S//2, a[1]*S+S//2), (b[0]*S+S//2, b[1]*S+S//2), (80, 230, 80), 2)
cv2.circle(img, (start[0]*S+S//2, start[1]*S+S//2), 6, (255, 150, 0), -1)
cv2.circle(img, (goal[0]*S+S//2, goal[1]*S+S//2), 6, (255, 0, 255), -1)
img = cv2.flip(img, 0)                                  # forward (z) points UP on the picture
cv2.putText(img, "yellow=walls red=obstacles green=path blue=you", (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
cv2.imwrite(D + "room_map.png", img)
print("saved", D + "room_map.png")
cv2.imshow("room map", img); cv2.waitKey(1)
