# Depth from ONE picture with the MiDaS TFLite model. Needs ~/drowsiness_lab/midas_small.tflite and room.jpg.
import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import cv2
import numpy as np
import tensorflow as tf

D = "/root/drowsiness_lab/"
img = cv2.imread(D + "room.jpg")
if img is None:
    print("Put a picture at", D + "room.jpg"); raise SystemExit
interp = tf.lite.Interpreter(model_path=D + "midas_small.tflite")
interp.allocate_tensors()
inp, out = interp.get_input_details()[0], interp.get_output_details()[0]
MEAN = np.array([0.485, 0.456, 0.406], np.float32); STD = np.array([0.229, 0.224, 0.225], np.float32)
rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
x = ((cv2.resize(rgb, (256, 256)).astype(np.float32) / 255.0 - MEAN) / STD)[None]
interp.set_tensor(inp["index"], x); interp.invoke()
d = np.squeeze(interp.get_tensor(out["index"]))
d = cv2.resize(d, (img.shape[1], img.shape[0]))
d = (255 * (d - d.min()) / (d.max() - d.min() + 1e-9)).astype(np.uint8)    # bright = close
heat = cv2.applyColorMap(d, cv2.COLORMAP_INFERNO)
k = 320.0 / max(img.shape[:2])
both = np.hstack([cv2.resize(img, None, fx=k, fy=k), cv2.resize(heat, None, fx=k, fy=k)])
cv2.imshow("picture | depth (bright = close)", both)
cv2.waitKey(0)
