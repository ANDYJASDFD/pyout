# QR code reader: show a QR code to the camera and its text is printed (and drawn).
import cv2

det = cv2.QRCodeDetector()
cap = cv2.VideoCapture(0)
last = ""
for _ in range(1200):
    ok, frame = cap.read()
    if not ok: break
    frame = cv2.resize(frame, (360, 270))
    text, pts, _ = det.detectAndDecode(frame)
    if pts is not None:
        cv2.polylines(frame, [pts.astype(int).reshape(-1, 1, 2)], True, (0, 255, 0), 3)
    if text and text != last:
        last = text; print("QR says:", text)
    cv2.putText(frame, last[:30] or "show a QR code", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
    cv2.imshow("QR reader", frame)
    cv2.waitKey(1)
cap.release()
