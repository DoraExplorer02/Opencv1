"""Optional webcam check (off until you turn it on): is someone at the screen, facing it, eyes open,
holding a phone? Uses OpenCV's built-in face/eye detectors and a small pre-trained YOLO model for phones.
Frames are analysed in memory and never saved."""
import collections
import json
import threading
import time
import urllib.request

import cv2
import numpy as np

# YOLOv4-tiny, trained on the COCO dataset (80 everyday objects; class 67 is "cell phone").
# Downloaded once (~24 MB) the first time the camera check runs.
YOLO_FILES = {
    "yolov4-tiny.cfg": "https://raw.githubusercontent.com/AlexeyAB/darknet/master/cfg/yolov4-tiny.cfg",
    "yolov4-tiny.weights": "https://github.com/AlexeyAB/darknet/releases/download/darknet_yolo_v4_pre/"
                           "yolov4-tiny.weights",
}
COCO_CELL_PHONE = 67


def load_phone_model(models_dir):
    models_dir.mkdir(parents=True, exist_ok=True)
    for name, url in YOLO_FILES.items():
        path = models_dir / name
        if not path.exists():
            tmp = path.with_suffix(".part")
            urllib.request.urlretrieve(url, tmp)
            tmp.replace(path)
    model = cv2.dnn_DetectionModel(str(models_dir / "yolov4-tiny.weights"), str(models_dir / "yolov4-tiny.cfg"))
    model.setInputParams(size=(416, 416), scale=1 / 255, swapRB=True)
    return model


class AttentionMonitor(threading.Thread):
    def __init__(self, cfg, data_dir, stop_event, screen):
        super().__init__(daemon=True)
        self.cfg, self.stop_event, self.screen = cfg, stop_event, screen
        self.state_file = data_dir / "settings.json"
        self.enabled = threading.Event()
        self.enabled_since = None
        self.history = collections.deque(maxlen=300)  # (ts, face_found, eyes_found, phone_found)
        self.error = None
        self.models_dir = data_dir / "models"
        self.phone_model = None  # loaded on the first check; False if it couldn't be loaded
        self.phone_error = None
        self.face_model = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        self.eye_model = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye_tree_eyeglasses.xml")
        if self._load_setting():
            self.set_enabled(True)

    def _load_setting(self):
        try:
            return json.loads(self.state_file.read_text()).get("camera_enabled", False)
        except (OSError, ValueError):
            return self.cfg.get("camera_enabled", False)

    def set_enabled(self, on):
        if on:
            self.history.clear()
            self.error = None
            if self.phone_model is False:  # try the download again
                self.phone_model, self.phone_error = None, None
            self.enabled_since = time.time()
            self.enabled.set()
        else:
            self.enabled.clear()
        try:
            self.state_file.write_text(json.dumps({"camera_enabled": bool(on)}))
        except OSError:
            pass

    def _sample(self):
        """Open the camera, grab one frame, release it (so other apps like Meet/Zoom can still use it)."""
        cap = cv2.VideoCapture(self.cfg["camera_index"], cv2.CAP_DSHOW)
        frame = None
        try:
            if not cap.isOpened():
                return None
            for _ in range(6):  # the first frames are often dark while the camera adjusts
                ok, f = cap.read()
                if ok:
                    frame = f
        finally:
            cap.release()
        if frame is None:
            return None
        phone = self._phone_seen(frame)
        gray = cv2.equalizeHist(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        faces = self.face_model.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(60, 60))
        if len(faces) == 0:
            return False, False, phone
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        upper_face = gray[y:y + int(h * 0.6), x:x + w]
        eyes = self.eye_model.detectMultiScale(upper_face, scaleFactor=1.1, minNeighbors=4,
                                               minSize=(w // 10, w // 10))
        return True, len(eyes) > 0, phone

    def _phone_seen(self, frame):
        if self.phone_model is None:
            try:
                self.phone_model = load_phone_model(self.models_dir)
            except Exception as e:
                self.phone_model, self.phone_error = False, f"Phone check unavailable: {e}"
        if not self.phone_model:
            return False
        classes, _, _ = self.phone_model.detect(frame, confThreshold=self.cfg["phone_confidence"], nmsThreshold=0.4)
        return COCO_CELL_PHONE in np.array(classes).flatten()

    def run(self):
        next_sample = 0.0
        while not self.stop_event.is_set():
            # no camera checks while the screen is off, asleep or locked
            if self.enabled.is_set() and self.screen.is_on() and time.time() >= next_sample:
                result = self._sample()
                if result is None:
                    self.error = "Camera not available (maybe another app is using it)."
                else:
                    self.error = None
                    self.history.append((time.time(), *result))
                next_sample = time.time() + self.cfg["camera_interval_sec"]
            self.stop_event.wait(1)

    # ---- what the widget asks ----------------------------------------------
    def _fresh(self):
        return (self.enabled.is_set() and self.history
                and time.time() - self.history[-1][0] < self.cfg["camera_interval_sec"] * 3)

    def face_present(self):
        return bool(self._fresh() and self.history[-1][1])

    def minutes_without_face(self):
        if not self._fresh():
            return 0
        last_face = max((ts for ts, face, *_ in self.history if face), default=self.enabled_since)
        return (self.history[-1][0] - max(last_face, self.enabled_since)) / 60

    def eyes_closed_samples(self):
        """How many of the latest checks in a row found your face but no open eyes."""
        if not self._fresh():
            return 0
        count = 0
        for _, face, eyes, _ in reversed(self.history):
            if not face or eyes:
                break
            count += 1
        return count

    def phone_seen_recently(self, within_sec=120):
        """A phone showed up in any camera check in the last couple of minutes (it's not in view every time)."""
        if not self._fresh():
            return False
        latest = self.history[-1][0]
        return any(phone and latest - ts <= within_sec for ts, _, _, phone in self.history)

    def status(self):
        if not self.enabled.is_set():
            return ""
        if self.error:
            return "cam: unavailable"
        if not self.history:
            return "cam: starting"
        if self.history[-1][3]:
            return "cam: phone spotted"
        return "cam: you're here" if self.face_present() else "cam: no one at screen"
