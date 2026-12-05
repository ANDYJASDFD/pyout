# Face detection with OpenCV's built-in Haar cascade. Needs OpenCV 4 (opencv-python-headless<5): OpenCV 5 dropped it.
import cv2

if not hasattr(cv2, "CascadeClassifier"):
    print("This OpenCV has no CascadeClassifier. Install OpenCV 4:  pip install 'opencv-python-headless<5'"); raise SystemExit
face = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
cap = cv2.VideoCapture(0)
for _ in range(900):
    ok, frame = cap.read()
    if not ok: break
    frame = cv2.resize(frame, (320, 240))
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = face.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
    for (x, y, w, h) in faces:
        cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 0, 255), 2)
        cv2.putText(frame, "TARGET LOCKED", (x, max(15, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)
    cv2.putText(frame, "Faces: %d" % len(faces), (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
    cv2.imshow("faces", frame)
    cv2.waitKey(1)
cap.release()
