# Quick check that torch, torch.nn and torchvision work.
import time
import torch, torch.nn as nn
import torchvision, torchvision.models as models

print("torch", torch.__version__, "| torchvision", torchvision.__version__)
print("GPU available:", torch.cuda.is_available())   # False on a phone: it uses the CPU

a, b = torch.rand(500, 500), torch.rand(500, 500)
t = time.time(); c = a @ b
print("matrix 500x500: %.3f s" % (time.time() - t))

net = nn.Sequential(nn.Linear(1, 8), nn.ReLU(), nn.Linear(8, 1))
opt = torch.optim.Adam(net.parameters(), lr=0.05)
x = torch.linspace(-1, 1, 100).unsqueeze(1)
y = 2 * x + 1
for step in range(300):
    loss = nn.functional.mse_loss(net(x), y)
    opt.zero_grad(); loss.backward(); opt.step()
print("training loss: %.5f" % loss.item())
print("net(0.5) =", net(torch.tensor([[0.5]])).item(), "(should be about 2.0)")

model = models.mobilenet_v3_small(weights=None).eval()
img = torch.rand(1, 3, 224, 224)
t = time.time()
with torch.no_grad():
    out = model(img)
print("mobilenet output:", tuple(out.shape), "in %.2f s" % (time.time() - t))
print("ALL TESTS PASSED")
