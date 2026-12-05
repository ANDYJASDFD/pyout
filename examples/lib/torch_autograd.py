# PyTorch basics: tensors, automatic derivatives, and a line fitted by gradient descent.
import torch
import matplotlib.pyplot as plt

print("torch", torch.__version__)
x = torch.tensor(3.0, requires_grad=True)
y = x ** 2 + 2 * x
y.backward()
print("slope of x^2 + 2x at x=3:", x.grad.item(), "(should be 8)")

torch.manual_seed(0)
xs = torch.linspace(-1, 1, 100)
ys = 3 * xs + 2 + 0.2 * torch.randn(100)
w = torch.zeros(1, requires_grad=True); b = torch.zeros(1, requires_grad=True)
opt = torch.optim.SGD([w, b], lr=0.1)
for step in range(200):
    loss = ((w * xs + b - ys) ** 2).mean()
    opt.zero_grad(); loss.backward(); opt.step()
print("learned: y = %.2f x + %.2f   (true: 3x + 2)" % (w.item(), b.item()))
plt.scatter(xs, ys, s=8); plt.plot(xs, (w * xs + b).detach(), "r"); plt.show()
