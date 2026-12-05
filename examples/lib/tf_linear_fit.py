# Keras learns a straight line from noisy dots: y = 3x + 2.
import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import numpy as np
import tensorflow as tf
import matplotlib.pyplot as plt

rng = np.random.default_rng(0)
x = rng.uniform(-1, 1, 200).astype("float32")
y = (3 * x + 2 + rng.normal(0, 0.2, 200)).astype("float32")

model = tf.keras.Sequential([tf.keras.Input(shape=(1,)), tf.keras.layers.Dense(1)])
model.compile(optimizer=tf.keras.optimizers.Adam(0.1), loss="mse")
model.fit(x, y, epochs=60, batch_size=32, verbose=0)
w, b = model.layers[0].get_weights()
print("learned: y = %.2f x + %.2f   (true: 3x + 2)" % (w[0][0], b[0]))

xs = np.linspace(-1, 1, 50).astype("float32")
plt.scatter(x, y, s=8, label="data")
plt.plot(xs, model.predict(xs, verbose=0), "r", label="AI line")
plt.legend(); plt.show()
