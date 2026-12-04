# TensorFlow/Keras learns handwritten digits (MNIST, about 11 MB download the first time).
import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import numpy as np
import tensorflow as tf
import matplotlib.pyplot as plt

(xtr, ytr), (xte, yte) = tf.keras.datasets.mnist.load_data()
xtr, xte = xtr / 255.0, xte / 255.0
model = tf.keras.Sequential([
    tf.keras.Input(shape=(28, 28)), tf.keras.layers.Flatten(),
    tf.keras.layers.Dense(128, activation="relu"), tf.keras.layers.Dense(10)])
model.compile(optimizer="adam", loss=tf.keras.losses.SparseCategoricalCrossentropy(from_logits=True), metrics=["accuracy"])
model.fit(xtr, ytr, epochs=2, batch_size=128, verbose=2)
loss, acc = model.evaluate(xte, yte, verbose=0)
print("accuracy on pictures it never saw: %.1f%%" % (100 * acc))

pred = model.predict(xte[:8], verbose=0).argmax(1)
fig, axs = plt.subplots(2, 4, figsize=(6, 3.4))
for a, im, p, t in zip(axs.ravel(), xte[:8], pred, yte[:8]):
    a.imshow(im, cmap="gray"); a.axis("off"); a.set_title(str(p), color="green" if p == t else "red")
plt.show()
