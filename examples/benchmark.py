# Speed test for your phone. Run it twice and use the second result (the first run warms things up).
# The score is just for fun: compare your own runs with each other, not with other devices.
import time
import numpy as np
import matplotlib.pyplot as plt
import cv2

def bench(name, func, repeats=3):
    func()                                   # warm-up
    times = []
    for _ in range(repeats):
        t = time.time(); func(); times.append(time.time() - t)
    med = sorted(times)[len(times) // 2]
    print("%-34s %.3f s (median of %d)" % (name, med, repeats))
    return med

def python_loop():
    total = 0
    for i in range(2000000): total += i * i

def numpy_math():
    a, b = np.random.rand(500, 500), np.random.rand(500, 500)
    np.dot(a, b)

def opencv_pipeline():
    img = np.random.randint(0, 255, (1080, 1920, 3), dtype=np.uint8)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    cv2.Canny(cv2.GaussianBlur(g, (15, 15), 0), 50, 150)

def matplotlib_draw():
    fig, ax = plt.subplots(); x = np.linspace(0, 10, 1000)
    for i in range(5): ax.plot(x, np.sin(x + i) * 100, linewidth=2)
    fig.canvas.draw(); plt.close(fig)

print("=== PYOUT BENCHMARK ===")
t = [bench("1. Python loop (2M steps)", python_loop),
     bench("2. NumPy matrix 500x500", numpy_math),
     bench("3. OpenCV pipeline (1080p)", opencv_pipeline),
     bench("4. Matplotlib draw (in memory)", matplotlib_draw)]
total = sum(t)
print("\nTotal: %.3f s   Fun score: %.0f (higher is faster)" % (total, 10000 / total))
