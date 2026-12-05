# OpenCV basics with no camera: draw, blur, find edges and shapes on a picture made from scratch.
import cv2
import numpy as np

img = np.full((240, 320, 3), 30, np.uint8)
cv2.rectangle(img, (20, 30), (120, 130), (0, 200, 255), -1)
cv2.circle(img, (220, 90), 50, (255, 120, 0), -1)
cv2.putText(img, "PyOut", (90, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (255, 255, 255), 3)

gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
blur = cv2.GaussianBlur(img, (21, 21), 0)
edges = cv2.Canny(gray, 60, 160)
_, mask = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)

cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
out = img.copy()
for c in cnts:
    if cv2.contourArea(c) > 2000:
        x, y, w, h = cv2.boundingRect(c)
        cv2.rectangle(out, (x, y), (x + w, y + h), (0, 255, 0), 2)
print("shapes found:", sum(cv2.contourArea(c) > 2000 for c in cnts))

to3 = lambda g: cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
top = np.hstack([img, blur])
bottom = np.hstack([to3(edges), out])
cv2.imshow("OpenCV tricks", np.vstack([top, bottom]))
cv2.waitKey(0)
