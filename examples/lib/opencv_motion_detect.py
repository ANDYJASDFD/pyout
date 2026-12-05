# Motion detector: compares each picture with the previous one and boxes whatever moved.
import cv2

cap = cv2.VideoCapture(0)
prev = None
for _ in range(900):
    ok, frame = cap.read()
    if not ok: break
    frame = cv2.resize(frame, (320, 240))
    gray = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (21, 21), 0)
    if prev is None:
        prev = gray; continue
    diff = cv2.threshold(cv2.absdiff(prev, gray), 25, 255, cv2.THRESH_BINARY)[1]
    diff = cv2.dilate(diff, None, iterations=2)
    cnts, _ = cv2.findContours(diff, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    moving = False
    for c in cnts:
        if cv2.contourArea(c) > 500:
            x, y, w, h = cv2.boundingRect(c); moving = True
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 255), 2)
    cv2.putText(frame, "MOTION!" if moving else "quiet", (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255) if moving else (0, 200, 0), 2)
    cv2.imshow("motion", frame)
    cv2.waitKey(1)
    prev = gray
cap.release()
