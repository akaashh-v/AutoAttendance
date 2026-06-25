import os
import cv2
import pickle
import numpy as np
import face_recognition
from datetime import datetime
import threading
import time
from collections import deque
import queue

try:
    import winsound
except ImportError:
    winsound = None 

# Global flags and stats
camera_stop_flag = False
global_stats = {
    "fps": 0.0,
    "proc_ms": 0.0,
    "mode": "performance",
    "faces_detected": 0
}

# LIGHTNING: Robust Haar Cascade initialization
haarcascade_path = None
if hasattr(cv2, 'data') and hasattr(cv2.data, 'haarcascades'):
    haarcascade_path = os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml')
else:
    haarcascade_path = os.path.join(os.path.dirname(cv2.__file__), 'data', 'haarcascade_frontalface_default.xml')

face_cascade = cv2.CascadeClassifier(haarcascade_path)
if face_cascade.empty():
    face_cascade = cv2.CascadeClassifier(cv2.samples.findFile('haarcascades/haarcascade_frontalface_default.xml'))

# Attempt GPU acceleration
cv2.ocl.setUseOpenCL(True)

def play_beep_async():
    if winsound:
        threading.Thread(target=lambda: winsound.Beep(1000, 150), daemon=True).start()

class CentroidTracker:
    def __init__(self, max_disappeared=10):
        self.next_object_id = 0
        self.objects = {}  # ID -> Centroid
        self.disappeared = {} # ID -> Count
        self.bboxes = {} # ID -> [t, r, b, l]
        self.names = {} # ID -> Name
        self.max_disappeared = max_disappeared

    def register(self, centroid, bbox, name="Unknown"):
        self.objects[self.next_object_id] = centroid
        self.bboxes[self.next_object_id] = bbox
        self.names[self.next_object_id] = name
        self.disappeared[self.next_object_id] = 0
        self.next_object_id += 1

    def deregister(self, object_id):
        del self.objects[object_id]
        del self.disappeared[object_id]
        del self.bboxes[object_id]
        del self.names[object_id]

    def update(self, rects, names=None):
        if len(rects) == 0:
            for object_id in list(self.disappeared.keys()):
                self.disappeared[object_id] += 1
                if self.disappeared[object_id] > self.max_disappeared:
                    self.deregister(object_id)
            return self.bboxes, self.names

        input_centroids = np.zeros((len(rects), 2), dtype="int")
        for (i, (top, right, bottom, left)) in enumerate(rects):
            cX = int((left + right) / 2.0)
            cY = int((top + bottom) / 2.0)
            input_centroids[i] = (cX, cY)

        if len(self.objects) == 0:
            for i in range(0, len(input_centroids)):
                name = names[i] if names else "Unknown"
                self.register(input_centroids[i], rects[i], name)
        else:
            object_ids = list(self.objects.keys())
            object_centroids = list(self.objects.values())

            # Distance matrix
            D = np.linalg.norm(np.array(object_centroids)[:, np.newaxis] - input_centroids, axis=2)
            rows = D.min(axis=1).argsort()
            cols = D.argmin(axis=1)[rows]

            used_rows = set()
            used_cols = set()

            for (row, col) in zip(rows, cols):
                if row in used_rows or col in used_cols:
                    continue
                
                object_id = object_ids[row]
                self.objects[object_id] = input_centroids[col]
                self.bboxes[object_id] = rects[col]
                if names:
                    self.names[object_id] = names[col]
                self.disappeared[object_id] = 0
                used_rows.add(row)
                used_cols.add(col)

            unused_rows = set(range(0, D.shape[0])).difference(used_rows)
            unused_cols = set(range(0, D.shape[1])).difference(used_cols)

            for row in unused_rows:
                object_id = object_ids[row]
                self.disappeared[object_id] += 1
                if self.disappeared[object_id] > self.max_disappeared:
                    self.deregister(object_id)

            for col in unused_cols:
                name = names[col] if names else "Unknown"
                self.register(input_centroids[col], rects[col], name)

        return self.bboxes, self.names

class CameraStream:
    def __init__(self, src=0):
        self.src = src
        self.stream = None
        self.stopped = False
        self.frame = None
        self.frame_id = 0
        self.init_camera()
    
    def init_camera(self):
        if self.stream:
            self.stream.release()
        self.stream = cv2.VideoCapture(self.src, cv2.CAP_DSHOW) if os.name == 'nt' else cv2.VideoCapture(self.src)
        self.stream.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.stream.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self.stream.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        self.stream.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    def start(self):
        threading.Thread(target=self.update, args=(), daemon=True).start()
        return self
        
    def update(self):
        retry_delay = 1
        while not self.stopped and not camera_stop_flag:
            if not self.stream or not self.stream.isOpened():
                time.sleep(retry_delay)
                self.init_camera()
                retry_delay = min(retry_delay * 2, 10)
                continue
                
            grabbed = self.stream.grab()
            if grabbed:
                ret, frame = self.stream.retrieve()
                if ret:
                    self.frame = cv2.flip(frame, 1)
                    self.frame_id += 1
                    retry_delay = 1
            else:
                time.sleep(0.005)
            
    def read(self):
        return self.frame, self.frame_id

    def stop(self):
        self.stopped = True
        if self.stream:
            self.stream.release()

class FaceProcessor:
    def __init__(self, app, db, Attendance, known_encodings, known_names, mode="performance"):
        self.app = app
        self.db = db
        self.Attendance = Attendance
        self.known_encodings = np.array(known_encodings)
        self.known_names = known_names
        self.mode = mode
        self.marked = set()
        self.stopped = False
        
        # Mode settings
        if mode == "accuracy":
            self.proc_interval = 0.5
            self.detect_every_n = 3
            self.scale_factor = 1.1
        else:
            self.proc_interval = 1.0
            self.detect_every_n = 5
            self.scale_factor = 1.2
            
        self.frame_count = 0
        self.results = {"bboxes": {}, "names": {}}
        self.tracker = CentroidTracker()
        self.last_proc_time = 0
        self.frame_queue = queue.Queue(maxsize=1)
        self.results_lock = threading.Lock()

    def start(self):
        threading.Thread(target=self.process, args=(), daemon=True).start()
        return self
        
    def process(self):
        while not self.stopped and not camera_stop_flag:
            try:
                frame = self.frame_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            self.frame_count += 1
            curr_t = time.time()
            
            # Decide if we need recognition
            do_recognition = (curr_t - self.last_proc_time) > self.proc_interval
            
            # Decision: detect faces or just track
            if self.frame_count % self.detect_every_n == 0 or do_recognition:
                start_proc = time.perf_counter()
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                faces_raw = face_cascade.detectMultiScale(gray, scaleFactor=self.scale_factor, minNeighbors=5, minSize=(60, 60))
                
                fr_locations = [(y, x + w, y + h, x) for (x, y, w, h) in faces_raw]
                
                face_names = []
                if do_recognition and len(fr_locations) > 0:
                    self.last_proc_time = curr_t
                    rgb_img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    encodings = face_recognition.face_encodings(rgb_img, fr_locations)
                    
                    for encoding in encodings:
                        name = "Unknown"
                        if len(self.known_encodings) > 0:
                            dists = np.linalg.norm(self.known_encodings - encoding, axis=1)
                            b_idx = np.argmin(dists)
                            if dists[b_idx] < 0.48:
                                name = self.known_names[b_idx]
                                if name not in self.marked:
                                    self.marked.add(name)
                                    play_beep_async()
                                    with self.app.app_context():
                                        atdn = self.Attendance(name=name, date=datetime.now().strftime("%Y-%m-%d"), time=datetime.now().strftime("%H:%M:%S"))
                                        self.db.session.add(atdn)
                                        self.db.session.commit()
                        face_names.append(name)
                    
                    # Log processing time
                    global_stats["proc_ms"] = (time.perf_counter() - start_proc) * 1000
                
                # Update tracker
                with self.results_lock:
                    self.results["bboxes"], self.results["names"] = self.tracker.update(fr_locations, face_names if face_names else None)
                    global_stats["faces_detected"] = len(self.results["bboxes"])

            self.frame_queue.task_done()

    def get_results(self):
        with self.results_lock:
            return self.results.copy()

    def stop(self):
        self.stopped = True

def draw_modern_bbox(img, pt1, pt2, color=(0, 255, 0), thickness=2, l=20, alpha=0.3):
    x1, y1 = pt1
    x2, y2 = pt2
    
    # Overlay semi-transparent fill
    overlay = img.copy()
    cv2.rectangle(overlay, pt1, pt2, color, -1)
    cv2.addWeighted(overlay, alpha, img, 1 - alpha, 0, img)
    
    # Corner brackets
    cv2.rectangle(img, pt1, pt2, (255, 255, 255), 1)
    # Top Left
    cv2.line(img, (x1, y1), (x1 + l, y1), color, thickness)
    cv2.line(img, (x1, y1), (x1, y1 + l), color, thickness)
    # Top Right
    cv2.line(img, (x2, y1), (x2 - l, y1), color, thickness)
    cv2.line(img, (x2, y1), (x2, y1 + l), color, thickness)
    # Bottom Left
    cv2.line(img, (x1, y2), (x1 + l, y2), color, thickness)
    cv2.line(img, (x1, y2), (x1, y2 - l), color, thickness)
    # Bottom Right
    cv2.line(img, (x2, y2), (x2 - l, y2), color, thickness)
    cv2.line(img, (x2, y2), (x2, y2 - l), color, thickness)

# EMA Smoothing state
ema_bboxes = {} # object_id -> np.array([t, r, b, l])
def smooth_bbox(obj_id, new_box, beta=0.7):
    global ema_bboxes
    if obj_id not in ema_bboxes:
        ema_bboxes[obj_id] = np.array(new_box)
    else:
        ema_bboxes[obj_id] = beta * ema_bboxes[obj_id] + (1 - beta) * np.array(new_box)
    return ema_bboxes[obj_id].astype(int)

def gen_frames(app, db, Attendance, duration=0, mode="performance"):
    global camera_stop_flag, global_stats, ema_bboxes
    
    camera_stop_flag = False
    global_stats["mode"] = mode
    ema_bboxes = {} # Reset smoothing

    # Load encodings
    known_encs, known_nms = [], []
    if os.path.exists("encodings.pkl"):
        try:
            with open("encodings.pkl", "rb") as f:
                data = pickle.load(f)
                known_encs = data["encodings"]
                known_nms = data["names"]
        except: pass

    cam = CameraStream().start()
    
    # Wait for first frame
    for _ in range(50):
        frame, frame_id = cam.read()
        if frame is not None: break
        time.sleep(0.1)
        
    frame, frame_id = cam.read()
    if frame is None:
        yield b''
        return

    processor = FaceProcessor(app, db, Attendance, known_encs, known_nms, mode=mode).start()
    start_time = datetime.now()
    fps_history = deque(maxlen=30)
    
    last_frame_id = -1
    
    try:
        while not camera_stop_flag:
            frame, frame_id = cam.read()
            
            if frame is None or frame_id == last_frame_id:
                time.sleep(0.005) # Wait for hardware new frame
                continue
                
            last_frame_id = frame_id
            frame_start = time.perf_counter()

            if duration > 0 and (datetime.now() - start_time).total_seconds() / 60.0 >= duration:
                break

            # Dispatch to processor if queue is empty
            if processor.frame_queue.empty():
                processor.frame_queue.put(frame.copy())

            # Get latest results
            results = processor.get_results()
            bboxes, names = results["bboxes"], results["names"]

            # UI Scaling (640x480 source -> 480x360 display)
            ratio = 480/640
            display_f = cv2.resize(frame, (480, 360), interpolation=cv2.INTER_AREA)

            for obj_id, box in bboxes.items():
                name = names.get(obj_id, "Scanning...")
                
                # Smooth box
                s_box = smooth_bbox(obj_id, box)
                t, r, b, l = [int(v * ratio) for v in s_box]
                
                color = (0, 0, 255) if name == "Unknown" else (60, 240, 60)
                if name == "Scanning...": color = (255, 200, 50)
                
                draw_modern_bbox(display_f, (l, t), (r, b), color, 2, 12)
                
                # Label
                cv2.rectangle(display_f, (l, t - 22), (r, t), color, -1)
                cv2.putText(display_f, f"{name}", (l + 5, t - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)

            # Stats Overlay
            fps_history.append(time.perf_counter())
            if len(fps_history) > 1:
                fps = len(fps_history) / (fps_history[-1] - fps_history[0])
                global_stats["fps"] = round(fps, 1)
            
            # Render FPS and Mode info on top left
            cv2.rectangle(display_f, (0, 0), (140, 45), (0, 0, 0), -1)
            cv2.putText(display_f, f"FPS: {global_stats['fps']}", (10, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1, cv2.LINE_AA)
            cv2.putText(display_f, f"MODE: {mode.upper()}", (10, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1, cv2.LINE_AA)

            # JPEG with decent quality
            ret, buffer = cv2.imencode('.jpg', display_f, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ret:
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
            
            # REMOVED: artificial time.sleep for 30FPS. The loop is now hardware-paced by frame_id.
            
    finally:
        cam.stop()
        processor.stop()
        set_camera_stop(True)

def set_camera_stop(flag):
    global camera_stop_flag
    camera_stop_flag = flag
