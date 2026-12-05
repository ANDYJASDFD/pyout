# Train a small CNN (the kind of network used for pictures) to tell circles, squares and triangles apart.
# The pictures are drawn by the program, so there is nothing to download.
import numpy as np, torch, torch.nn as nn
import cv2
import matplotlib.pyplot as plt

rng = np.random.default_rng(0); torch.manual_seed(0)
def draw(k):
    im = np.zeros((32, 32), np.uint8); c = rng.integers(12, 20, 2); r = int(rng.integers(6, 11))
    if k == 0: cv2.circle(im, tuple(int(v) for v in c), r, 255, -1)
    elif k == 1: cv2.rectangle(im, (int(c[0] - r), int(c[1] - r)), (int(c[0] + r), int(c[1] + r)), 255, -1)
    else: cv2.fillPoly(im, [np.array([[c[0], c[1] - r], [c[0] - r, c[1] + r], [c[0] + r, c[1] + r]], np.int32)], 255)
    return im
def batch(n):
    y = rng.integers(0, 3, n); x = np.stack([draw(k) for k in y]).astype("float32") / 255.0
    return torch.tensor(x).unsqueeze(1), torch.tensor(y)
net = nn.Sequential(nn.Conv2d(1, 8, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2), nn.Conv2d(8, 16, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2), nn.Flatten(), nn.Linear(16 * 8 * 8, 3))
opt = torch.optim.Adam(net.parameters(), 0.003)
for step in range(150):
    x, y = batch(64); loss = nn.functional.cross_entropy(net(x), y); opt.zero_grad(); loss.backward(); opt.step()
    if step % 30 == 0: print("step %3d loss %.3f" % (step, loss.item()))
x, y = batch(300)
with torch.no_grad(): pred = net(x).argmax(1)
print("accuracy on new shapes: %.1f%%" % (100 * (pred == y).float().mean().item()))
names = ["circle", "square", "triangle"]
fig, axs = plt.subplots(2, 4, figsize=(6, 3.4))
for a, im, p in zip(axs.ravel(), x[:8], pred[:8]):
    a.imshow(im[0], cmap="gray"); a.axis("off"); a.set_title(names[p])
plt.show()
