# TensorFlow basics: tensors and automatic derivatives.
import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import tensorflow as tf

print("TensorFlow", tf.__version__)
a = tf.constant([[1.0, 2.0], [3.0, 4.0]])
b = tf.constant([[0.5], [1.0]])
print("a @ b =\n", (a @ b).numpy())

x = tf.Variable(3.0)
with tf.GradientTape() as tape:
    y = x ** 2 + 2 * x
print("y = x^2 + 2x at x=3 ->", y.numpy(), "  slope dy/dx =", tape.gradient(y, x).numpy(), "(should be 8)")
