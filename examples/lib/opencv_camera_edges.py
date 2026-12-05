# Live camera: original | gray | edges. Stop with the red square.
import cv2
import numpy as np

cap = cv2.VideoCapture(0)
if not cap.isOpened():
    print("Cannot open the camera"); raise SystemExit
for _ in range(900):
    ok, frame = cap.read()
    if not ok: break
    frame = cv2.resize(frame, (240, 180))
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 60, 140)
    to3 = lambda g: cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    cv2.imshow("camera", np.vstack([frame, to3(gray), to3(edges)]))
    cv2.waitKey(1)
cap.release()
