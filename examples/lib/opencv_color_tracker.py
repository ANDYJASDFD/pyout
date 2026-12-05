# Track a colored object: hold something GREEN in front of the camera (change LOW/HIGH for other colors).
# HSV hue: red 0-10, orange 10-25, yellow 25-35, green 40-80, blue 100-130.
import cv2
import numpy as np

LOW, HIGH = np.array([40, 80, 60]), np.array([80, 255, 255])
cap = cv2.VideoCapture(0)
for _ in range(900):
    ok, frame = cap.read()
    if not ok: break
    frame = cv2.resize(frame, (320, 240))
    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (7, 7), 0), cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, LOW, HIGH)
    mask = cv2.erode(mask, None, iterations=2); mask = cv2.dilate(mask, None, iterations=3)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if cnts:
        c = max(cnts, key=cv2.contourArea)
        if cv2.contourArea(c) > 400:
            x, y, w, h = cv2.boundingRect(c)
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
            cv2.circle(frame, (x + w // 2, y + h // 2), 4, (0, 0, 255), -1)
            cv2.putText(frame, "x=%d y=%d" % (x + w // 2, y + h // 2), (x, max(15, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
    both = np.hstack([frame, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)])
    cv2.imshow("color tracker", both)
    cv2.waitKey(1)
cap.release()
