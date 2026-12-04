# PyTorch on the phone: train a small network on handwritten digits (MNIST), then test it on pictures it never saw.
# The whole dataset is loaded into memory once, so training is not slowed down by per-picture conversion.
import time
import torch, torch.nn as nn
import torchvision
import matplotlib.pyplot as plt

torch.manual_seed(0)
print("torch", torch.__version__, "| threads:", torch.get_num_threads())
train = torchvision.datasets.MNIST("./data", train=True, download=True)
test = torchvision.datasets.MNIST("./data", train=False, download=True)
prep = lambda d: ((d.data.float() / 255.0 - 0.5) / 0.5).view(-1, 784)     # one conversion for all pictures
Xtr, ytr, Xte, yte = prep(train), train.targets, prep(test), test.targets

net = nn.Sequential(nn.Linear(784, 128), nn.ReLU(), nn.Linear(128, 10))
opt = torch.optim.Adam(net.parameters(), lr=0.002)
loss_fn = nn.CrossEntropyLoss()
BATCH = 256
for epoch in range(3):
    t0 = time.time(); order = torch.randperm(len(Xtr)); total = 0.0
    for i in range(0, len(Xtr), BATCH):
        idx = order[i:i + BATCH]
        loss = loss_fn(net(Xtr[idx]), ytr[idx])
        opt.zero_grad(); loss.backward(); opt.step()
        total += loss.item() * len(idx)
    with torch.no_grad():
        acc = (net(Xte).argmax(1) == yte).float().mean().item()
    print("epoch %d: loss %.3f, test accuracy %.1f%%, %.1f s" % (epoch + 1, total / len(Xtr), 100 * acc, time.time() - t0))

with torch.no_grad():
    pred = net(Xte[:8]).argmax(1)
fig, axs = plt.subplots(2, 4, figsize=(6, 3.4), facecolor="#202020")
for a, im, p, t in zip(axs.ravel(), test.data[:8], pred, yte[:8]):
    a.imshow(im, cmap="gray"); a.axis("off")
    a.set_title("%d" % p, color="#66bb6a" if p == t else "#ef5350", fontsize=11)
fig.suptitle("AI guesses (green = right)", color="white")
plt.show()
