import cv2
import os
import re
import time
import threading
import base64
import requests
import subprocess
import numpy as np
import shutil
from gpiozero import Motor, DistanceSensor
from flask import Flask, Response, jsonify, render_template_string

# ==========================================
# 1. HARDWARE CONFIGURATION
# ==========================================

# --- Motor Pins (L298N) - Match your wiring: IN1=17, IN2=27, IN3=22, IN4=23 ---
# Left motor: IN1, IN2  |  Right motor: IN3, IN4
# ENA/ENB: use 24,25 if connected to Pi for PWM; else board jumper enables full speed
LEFT_IN1 = 17   # IN1 -> GPIO 17 (Pin 11)
LEFT_IN2 = 27   # IN2 -> GPIO 27 (Pin 13)
LEFT_EN = 24    # ENA (optional) - use 24 if connected; if jumpered on board, this pin is unused

RIGHT_IN3 = 22  # IN3 -> GPIO 22 (Pin 15)
RIGHT_IN4 = 23  # IN4 -> GPIO 23 (Pin 16)
RIGHT_EN = 25   # ENB (optional) - use 25 if connected; if jumpered on board, this pin is unused

# --- Ultrasonic Sensor Pins (match your wiring) ---
# Front Left: Trig=Pin29(GPIO5), Echo=Pin31(GPIO6)
# Front Right: Trig=Pin33(GPIO13), Echo=Pin35(GPIO19)
# Back: Trig=Pin38(GPIO20), Echo=Pin40(GPIO21)
TRIG_FRONT_LEFT = 5
ECHO_FRONT_LEFT = 6
TRIG_FRONT_RIGHT = 13
ECHO_FRONT_RIGHT = 19
TRIG_BACK = 20
ECHO_BACK = 21

# --- SAFETY ZONES (cm) - Larger than physical body ---
CRITICAL_CM = 25.0    # Immediate stop - no movement allowed (increased for ultrasonic reliability)
WARNING_CM = 45.0     # Slow down - reduced speed only
SAFE_CM = 80.0        # Normal speed allowed
# When moving: if any object is within this range (15-20 cm), stop and turn left/right toward more space
OBSTACLE_TURN_CM_MIN = 15.0
OBSTACLE_TURN_CM_MAX = 20.0
# Camera depth proxy: bbox area threshold for "close" (pixels^2)
CAM_CLOSE_AREA = 25000   # Large object in center = close
CAM_WARN_AREA = 12000    # Medium object = warning

# --- ROBOT STATE MACHINE ---
from enum import Enum
class RobotState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    MOVING = "moving"
    AVOIDING = "avoiding"
    EDGE_DETECTED = "edge_detected"
    EXPLORING = "exploring"
    STOPPED = "stopped"

# --- CRITICAL STOP FLAG - Overrides ALL navigation (instant stop, no delay) ---
critical_stop_flag = False
critical_stop_lock = threading.Lock()

def set_critical_stop(flag):
    global critical_stop_flag
    with critical_stop_lock:
        critical_stop_flag = flag

def get_critical_stop():
    with critical_stop_lock:
        return critical_stop_flag

# --- Obstacle turn (15-20 cm: turn toward more space when moving) ---
obstacle_turn_lock = threading.Lock()
obstacle_turn_in_progress = False

def _do_turn_toward_more_space():
    """Run in thread: stop, then pivot left or right toward the side with more space. Clears critical_stop when done."""
    global obstacle_turn_in_progress
    try:
        if motors and motors.enabled:
            motors.stop()
            time.sleep(0.1)
        if not sensors or not sensors.enabled:
            set_critical_stop(False)
            with obstacle_turn_lock:
                obstacle_turn_in_progress = False
            return
        dists = sensors.get_all_distances()
        left = dists.get("left", -1)
        right = dists.get("right", -1)
        if motors and motors.enabled:
            if left >= 0 and right >= 0:
                if left >= right:
                    motors.pivot_left_for(EXPLORE_TURN_SEC)
                else:
                    motors.pivot_right_for(EXPLORE_TURN_SEC)
            elif left >= 0:
                motors.pivot_left_for(EXPLORE_TURN_SEC)
            elif right >= 0:
                motors.pivot_right_for(EXPLORE_TURN_SEC)
            else:
                motors.pivot_right_for(EXPLORE_TURN_SEC)
    except Exception as e:
        print(f"Turn toward more space error: {e}")
    finally:
        set_critical_stop(False)
        with obstacle_turn_lock:
            obstacle_turn_in_progress = False

# --- CHAT API (Q&A only; vision is 100% local) ---
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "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")
CHAT_MODEL = "openai/gpt-3.5-turbo"
FALLBACK_CHAT_MODELS = ["openai/gpt-3.5-turbo", "meta-llama/llama-3-8b-instruct:free", "google/gemma-2-9b-it:free"]
 
PI_CAM_WIDTH, PI_CAM_HEIGHT = 1280, 720

# --- LOCAL VISION: models folder (MobileNet-SSD optional) ---
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(_SCRIPT_DIR, "models")
VISION_DIR = os.path.join(_SCRIPT_DIR, "vision")
os.makedirs(MODELS_DIR, exist_ok=True)
os.makedirs(VISION_DIR, exist_ok=True)

# Auto-download helper removed; models must be placed in models/ manually.

# --- OpenCV vision: capture fallback (USB webcam / any camera OpenCV can open) ---
def capture_frame_opencv():
    """Capture one frame using OpenCV VideoCapture (e.g. USB webcam). Returns BGR or None."""
    cap = None
    try:
        # Open laptop camera using DirectShow (preferred on Windows to prevent driver crashes)
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(0)
        
        if cap.isOpened():
            ret, frame = cap.read()
            if ret and frame is not None:
                return frame
    except Exception as e:
        print(f"  Webcam capture error: {e}")
    finally:
        if cap:
            cap.release()
    
    # Fallback to a mock frame if the webcam is unavailable/not connected
    try:
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        cv2.putText(img, "Webcam Unavailable", (150, 240),
                    cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)
        return img
    except Exception as e:
        print(f"  Fallback generation error: {e}")
    return None

# --- Pi camera object detection (on-demand); vision pipeline uses OpenCV for capture/decode ---
def capture_frame_pi():
    """Capture one frame using Pi camera (rpicam-still / libcamera-still or vid stream). Returns BGR image or None."""
    for cmd, out_flag in [("rpicam-still", "-o"), ("libcamera-still", "-o")]:
        try:
            result = subprocess.run(
                [cmd, "-t", "1", "--width", str(PI_CAM_WIDTH), "--height", str(PI_CAM_HEIGHT), out_flag, "-", "-n"],
                capture_output=True, timeout=10
            )
            if result.returncode == 0 and result.stdout:
                img = cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    print("  Frame captured with", cmd)
                    return img
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"  {cmd} error: {e}")
            continue
    for cmd, out_arg in [("rpicam-vid", ["--output", "-"]), ("libcamera-vid", ["-o", "-"])]:
        try:
            proc = subprocess.Popen(
                [cmd, "-t", "2000", "--codec", "mjpeg",
                 "--width", str(PI_CAM_WIDTH), "--height", str(PI_CAM_HEIGHT), "--inline", "--nopreview"] + out_arg,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
            )
            data, deadline = b"", time.time() + 5
            while time.time() < deadline:
                chunk = proc.stdout.read(8192)
                if not chunk:
                    time.sleep(0.05)
                    continue
                data += chunk
                start, end = data.find(b"\xff\xd8"), data.find(b"\xff\xd9")
                if start != -1 and end != -1 and end > start:
                    jpg = data[start:end + 2]
                    proc.terminate()
                    proc.wait(timeout=2)
                    img = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        print("  Frame captured with", cmd, "(stream)")
                        return img
                    break
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"  {cmd} stream error: {e}")
            continue
    # Fallback: OpenCV VideoCapture (USB webcam or any cv2 camera)
    frame = capture_frame_opencv()
    if frame is not None:
        print("  Frame captured with OpenCV VideoCapture")
    return frame

def preprocess_vision_frame_opencv(image_bgr):
    """OpenCV preprocessing: resize if large. Used for local detection input."""
    if image_bgr is None or image_bgr.size == 0:
        return image_bgr
    h, w = image_bgr.shape[:2]
    max_side = 1280
    if max(h, w) > max_side:
        scale = max_side / max(h, w)
        new_w, new_h = int(w * scale), int(h * scale)
        image_bgr = cv2.resize(image_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    return image_bgr

# --- LOCAL OBJECT DETECTION (YOLOv8; no cloud) ---
# YOLOv8 supports 80+ object classes including bottle, box, etc.
_LOCAL_DETECT_CONFIDENCE = 0.45
_LOCAL_DETECT_MODEL = None
_LOCAL_DETECT_LOCK = threading.Lock()
_yolo_warning_printed = False

def _load_local_detector():
    """Load YOLOv8 nano model. Returns True if loaded."""
    global _LOCAL_DETECT_MODEL, _yolo_warning_printed
    with _LOCAL_DETECT_LOCK:
        if _LOCAL_DETECT_MODEL is not None:
            return True
        try:
            from ultralytics import YOLO
            _LOCAL_DETECT_MODEL = YOLO('yolov8n.pt')  # nano model - fastest
            print("Local vision: YOLOv8 nano loaded successfully")
            return True
        except ImportError:
            if not _yolo_warning_printed:
                print("Local vision: ultralytics not installed. Install with: pip install ultralytics")
                _yolo_warning_printed = True
            return False
        except Exception as e:
            print(f"Local vision: could not load YOLOv8: {e}")
            return False
            return False

def _detect_objects_contour_fallback(frame_bgr):
    """Fallback when no DNN model: use contours to get blob positions (left/center/right). Returns list of (label, position)."""
    if frame_bgr is None or frame_bgr.size == 0:
        return []
    h, w = frame_bgr.shape[:2]
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < 2000:  # Minimum area threshold
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        cx = x + bw // 2
        if cx < w * 0.33:
            pos = "left"
        elif cx > w * 0.66:
            pos = "right"
        else:
            pos = "center"
        out.append(("object", pos))
    if out:
        print(f"[DETECT] Contour fallback found {len(out)} objects")
    return out

def local_detect_objects(frame_bgr):
    """
    Run LOCAL object detection on frame using YOLOv8.
    Returns list of (class_name, position) where position is "left"|"center"|"right".
    YOLOv8 supports 80+ object classes including bottle, box, etc.
    """
    if frame_bgr is None or frame_bgr.size == 0:
        return []
    
    # Use full resolution frame for detection
    h, w = frame_bgr.shape[:2]
    
    if not _load_local_detector():
        return _detect_objects_contour_fallback(frame_bgr)
        
    try:
        out = []
        
        with _LOCAL_DETECT_LOCK:
            if _LOCAL_DETECT_MODEL is None:
                return _detect_objects_contour_fallback(frame_bgr)
            # YOLOv8 inference
            results = _LOCAL_DETECT_MODEL(frame_bgr, conf=_LOCAL_DETECT_CONFIDENCE, verbose=False)
        
        for result in results:
            if result.boxes is None:
                continue
            for box in result.boxes:
                conf = float(box.conf)
                if conf < _LOCAL_DETECT_CONFIDENCE:
                    continue
                class_id = int(box.cls)
                class_name = _LOCAL_DETECT_MODEL.names[class_id]
                
                # Get box coordinates (YOLOv8 returns xyxy format)
                x1, y1, x2, y2 = box.xyxy[0].tolist()
                cx = int((x1 + x2) / 2)
                
                if cx < w * 0.33: pos = "left"
                elif cx > w * 0.66: pos = "right"
                else: pos = "center"
                out.append((class_name, pos))
        
        if out:
            print(f"[DETECT] YOLOv8 detected {len(out)} objects: {[name for name, _ in out]}")
        return out
    except Exception as e:
        print(f"[DETECT] YOLOv8 error: {e}, falling back to contours")
        import traceback
        traceback.print_exc()
        return _detect_objects_contour_fallback(frame_bgr)

def local_scene_description(detections):
    """
    Generate scene description from local detection results (Python logic only; no API).
    Example: "I see a chair on the left" or "The area looks clear".
    """
    if not detections:
        return "The area looks clear."
    # Dedupe by (name, pos) and build phrases
    seen = set()
    phrases = []
    for name, pos in detections:
        key = (name, pos)
        if key in seen:
            continue
        seen.add(key)
        phrases.append(f"{name} on the {pos}")
    if not phrases:
        return "The area looks clear."
    return "I see " + ", ".join(phrases[:5]) + "."

def vision_to_spoken(desc):
    """Normalize local scene description for spoken reply (compat with exploration)."""
    if not desc or not isinstance(desc, str):
        return "The area looks clear."
    s = desc.strip()
    if not s or s == "The area looks clear.":
        return "The area looks clear."
    return s

# ==========================================
# 1b. OFFLINE CAMERA DEPTH APPROXIMATION + EDGE DETECTION
# ==========================================

def camera_depth_approximation(frame_bgr):
    """
    Offline depth proxy: larger + lower objects = closer.
    Returns: (zone, approx_dist_cm) where zone in ("critical", "warning", "safe", "clear")
    approx_dist_cm is approximate distance (lower = closer); -1 if no obstacle.
    """
    if frame_bgr is None or frame_bgr.size == 0:
        return "clear", -1
    h, w = frame_bgr.shape[:2]
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_dist = -1
    closest_zone = "clear"
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < 1500:
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        cy = y + bh // 2
        # Depth proxy: larger area + lower in frame = closer
        # Scale: area factor + vertical position (lower y = closer)
        area_score = area / (w * h)
        vert_score = 1.0 - (cy / h)
        closeness = area_score * 2.0 + vert_score
        if closeness > 1.5:
            approx_cm = max(10, 100 - closeness * 40)
        elif closeness > 0.8:
            approx_cm = max(20, 150 - closeness * 80)
        else:
            approx_cm = 200
        if min_dist < 0 or approx_cm < min_dist:
            min_dist = approx_cm
            if approx_cm < CRITICAL_CM:
                closest_zone = "critical"
            elif approx_cm < WARNING_CM:
                closest_zone = "warning"
            elif approx_cm < SAFE_CM:
                closest_zone = "safe"
    if min_dist < 0:
        return "clear", -1
    return closest_zone, min_dist


def detect_table_edge(frame_bgr):
    """
    Detect floor/table edge: analyze bottom strip for horizontal edge or floor disappearance.
    Returns True if edge likely detected (stop, reverse, turn away).
    """
    if frame_bgr is None or frame_bgr.size == 0:
        return False
    h, w = frame_bgr.shape[:2]
    bottom_strip = frame_bgr[int(h * 0.65):, :]
    gray = cv2.cvtColor(bottom_strip, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 30, 100)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=50, minLineLength=w * 0.3, maxLineGap=20)
    if lines is None:
        return False
    horizontal_count = 0
    for line in lines:
        x1, y1, x2, y2 = line[0]
        angle = np.abs(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
        if angle < 15 or angle > 165:
            horizontal_count += 1
            if horizontal_count >= 2:
                return True
    return False


def get_camera_frame_safe(camera_obj):
    """Get current frame from camera (stream or capture mode)."""
    if camera_obj is None:
        return None
    try:
        if camera_obj.mode == "capture":
            return camera_obj._capture_single_frame()
        with camera_obj.lock:
            return camera_obj.frame.copy() if camera_obj.frame is not None else None
    except Exception:
        return None

# ==========================================
# 2. FLASK & CAMERA SETUP
# ==========================================

app = Flask(__name__)

# --- Explore-all movement configuration ---
EXPLORE_NUM_SEGMENTS = 6           # Outer scan angle count (less relevant now, kept for compat)
EXPLORE_MOVE_SEC_PER_SEGMENT = 2.0 # forward time per segment (short for safety)
EXPLORE_TURN_SEC = 0.9             # duration of a ~90° pivot turn
EXPLORE_OBSTACLE_CM = 25.0         # stop and turn when any sensor < 25cm
EXPLORE_DANGER_CM = 20.0           # <20 cm: hard stop / back away
EXPLORE_CAUTION_MIN_CM = 15.0      # 15–30 cm: steer away instead of straight
EXPLORE_CAUTION_MAX_CM = 30.0
EXPLORE_BUBBLE_CM = 60.0           # wider safety bubble around Sana

exploration_stop_requested = False  # set when user says "stop" via /move/stop

# Raspberry Pi Camera - tries multiple methods
class RpiCamCamera:
    def __init__(self, width=640, height=480):
        self.width = width
        self.height = height
        self.frame = None
        self.running = True
        self.lock = threading.Lock()
        self.process = None
        self.mode = None  # 'rpicam', 'libcamera', or 'capture'
        
        # Try rpicam-vid first (Pi 5 / newer OS)
        if self._try_rpicam_vid():
            self.mode = 'rpicam'
            print("Camera: Using rpicam-vid (streaming mode)")
        # Try libcamera-vid (older Pi OS)
        elif self._try_libcamera_vid():
            self.mode = 'libcamera'
            print("Camera: Using libcamera-vid (streaming mode)")
        else:
            # Fallback to single-frame capture mode
            self.mode = 'capture'
            print("Camera: Using capture mode (rpicam-still/libcamera-still)")
        
        # Start streaming thread only if we have a process
        if self.process:
            self.thread = threading.Thread(target=self._reader, daemon=True)
            self.thread.start()
    
    def _try_rpicam_vid(self):
        try:
            self.process = subprocess.Popen(
                ["rpicam-vid", "-t", "0", "--codec", "mjpeg",
                 "--width", str(self.width), "--height", str(self.height),
                 "--inline", "--nopreview", "--output", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
            )
            time.sleep(1)
            if self.process.poll() is not None:
                stderr = self.process.stderr.read().decode()
                print(f"rpicam-vid failed: {stderr}")
                return False
            return True
        except FileNotFoundError:
            print("rpicam-vid not found")
            return False
        except Exception as e:
            print(f"rpicam-vid error: {e}")
            return False
    
    def _try_libcamera_vid(self):
        try:
            self.process = subprocess.Popen(
                ["libcamera-vid", "-t", "0", "--codec", "mjpeg",
                 "--width", str(self.width), "--height", str(self.height),
                 "--inline", "--nopreview", "-o", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
            )
            time.sleep(1)
            if self.process.poll() is not None:
                stderr = self.process.stderr.read().decode()
                print(f"libcamera-vid failed: {stderr}")
                return False
            return True
        except FileNotFoundError:
            print("libcamera-vid not found")
            return False
        except Exception as e:
            print(f"libcamera-vid error: {e}")
            return False

    def _reader(self):
        data = b""
        frame_count = 0
        while self.running and self.process:
            try:
                chunk = self.process.stdout.read(4096)
                if not chunk:
                    time.sleep(0.01)
                    continue
                data += chunk

                # JPEG start/end markers
                start = data.find(b"\xff\xd8")
                end = data.find(b"\xff\xd9")

                if start != -1 and end != -1 and end > start:
                    jpg = data[start:end + 2]
                    data = data[end + 2:]

                    img = cv2.imdecode(
                        np.frombuffer(jpg, dtype=np.uint8),
                        cv2.IMREAD_COLOR
                    )
                    if img is not None:
                        with self.lock:
                            self.frame = img
                            frame_count += 1
                            if frame_count == 1:
                                print("First camera frame captured successfully")
            except Exception as e:
                print(f"Camera reader error: {e}")
                break
    
    def _capture_single_frame(self):
        """Capture a single frame: rpicam/libcamera first, then OpenCV VideoCapture."""
        for cmd in ["rpicam-still", "libcamera-still"]:
            try:
                result = subprocess.run(
                    [cmd, "-t", "1", "--width", str(self.width),
                     "--height", str(self.height), "-o", "-", "-n"],
                    capture_output=True, timeout=5
                )
                if result.returncode == 0 and result.stdout:
                    img = cv2.imdecode(
                        np.frombuffer(result.stdout, dtype=np.uint8),
                        cv2.IMREAD_COLOR
                    )
                    if img is not None:
                        return img
            except FileNotFoundError:
                continue
            except Exception as e:
                print(f"{cmd} error: {e}")
                continue
        # Vision: OpenCV fallback (USB webcam)
        return capture_frame_opencv()

    def get_frame(self):
        # Check if we need single capture (don't hold lock during capture)
        if self.mode == 'capture':
            img = self._capture_single_frame()
            if img is not None:
                _, jpeg = cv2.imencode(".jpg", img)
                return jpeg.tobytes()
            return None
        
        # Streaming mode - use cached frame
        with self.lock:
            if self.frame is None:
                # Try single capture as fallback
                img = self._capture_single_frame()
                if img is not None:
                    _, jpeg = cv2.imencode(".jpg", img)
                    return jpeg.tobytes()
                return None
            _, jpeg = cv2.imencode(".jpg", self.frame)
            return jpeg.tobytes()

    def get_base64_frame(self):
        # Check if we need single capture (don't hold lock during capture)
        if self.mode == 'capture':
            img = self._capture_single_frame()
            if img is not None:
                _, buf = cv2.imencode(".jpg", img)
                return base64.b64encode(buf).decode("utf-8")
            return None
        
        # Streaming mode - use cached frame
        with self.lock:
            if self.frame is None:
                # Try single capture as fallback
                img = self._capture_single_frame()
                if img is not None:
                    _, buf = cv2.imencode(".jpg", img)
                    return base64.b64encode(buf).decode("utf-8")
                return None
            _, buf = cv2.imencode(".jpg", self.frame)
            return base64.b64encode(buf).decode("utf-8")

    def stop(self):
        self.running = False
        if hasattr(self, 'thread') and self.thread and self.thread.is_alive():
            self.thread.join(timeout=2)
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()

# ==========================================
# 2b. SAFETY MONITOR - Priority override for instant stop
# ==========================================

robot_state = RobotState.IDLE
robot_state_lock = threading.Lock()

def set_robot_state(state):
    global robot_state
    with robot_state_lock:
        robot_state = state

def get_robot_state():
    with robot_state_lock:
        return robot_state

class SafetyMonitor:
    """
    Daemon thread: fuses ultrasonic + camera. If CRITICAL zone detected,
    sets critical_stop_flag and stops motors immediately. NO delay, NO grace period.
    Overrides ALL navigation logic.
    """
    def __init__(self, motors_ref, sensors_ref, camera_ref, poll_interval=0.03):
        self.motors = motors_ref
        self.sensors = sensors_ref
        self.camera = camera_ref
        self.poll_interval = poll_interval
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        print("SafetyMonitor started (instant-stop on CRITICAL zone)")

    def stop(self):
        self.running = False
        self.thread.join(timeout=2)

    def _run(self):
        global obstacle_turn_in_progress
        last_camera_check = 0
        cam_check_interval = 0.15
        while self.running:
            try:
                now = time.time()
                critical_detected = False
                edge_detected = False
                obstacle_in_turn_zone = False  # any sensor in 15-20 cm

                if self.sensors and self.sensors.enabled:
                    dists = self.sensors.get_all_distances()
                    for k, v in dists.items():
                        if v >= 0 and v < CRITICAL_CM:
                            critical_detected = True
                            break
                    # Check 15-20 cm: when moving, trigger turn toward more space
                    if not critical_detected:
                        for k, v in dists.items():
                            if v >= 0 and OBSTACLE_TURN_CM_MIN <= v <= OBSTACLE_TURN_CM_MAX:
                                obstacle_in_turn_zone = True
                                break

                if self.camera and now - last_camera_check >= cam_check_interval:
                    last_camera_check = now
                    frame = get_camera_frame_safe(self.camera)
                    if frame is not None:
                        zone, _ = camera_depth_approximation(frame)
                        if zone == "critical":
                            critical_detected = True
                        if detect_table_edge(frame):
                            edge_detected = True
                            critical_detected = True

                if critical_detected:
                    set_critical_stop(True)
                    if self.motors and self.motors.enabled:
                        self.motors.stop()
                    if edge_detected:
                        set_robot_state(RobotState.EDGE_DETECTED)
                    else:
                        set_robot_state(RobotState.AVOIDING)
                elif obstacle_in_turn_zone and (get_robot_state() == RobotState.MOVING or get_robot_state() == RobotState.EXPLORING):
                    with obstacle_turn_lock:
                        if not obstacle_turn_in_progress:
                            obstacle_turn_in_progress = True
                    set_critical_stop(True)
                    if self.motors and self.motors.enabled:
                        self.motors.stop()
                    set_robot_state(RobotState.AVOIDING)
                    t = threading.Thread(target=_do_turn_toward_more_space, daemon=True)
                    t.start()
                else:
                    set_critical_stop(False)
            except Exception as e:
                print(f"SafetyMonitor error: {e}")
            time.sleep(self.poll_interval)

# --- Background local vision cache (same frame used by safety/face; detection runs here) ---
_local_vision_cache = {"description": "The area looks clear.", "time": 0}
_local_vision_cache_lock = threading.Lock()
_local_vision_thread_running = True
LOCAL_VISION_CACHE_MAX_AGE = 2.0  # seconds; use cache in get_vision_reply if newer

def _local_vision_background_loop():
    """Daemon: run local object detection on latest camera frame; cache description. Does not block motors."""
    global _local_vision_thread_running
    last_run = 0
    interval = 0.4
    while _local_vision_thread_running:
        try:
            cam = global_camera
            if cam and (time.time() - last_run) >= interval:
                frame = get_camera_frame_safe(cam)
                if frame is not None:
                    detections = local_detect_objects(frame)
                    desc = local_scene_description(detections)
                    with _local_vision_cache_lock:
                        _local_vision_cache["description"] = desc
                        _local_vision_cache["time"] = time.time()
                    last_run = time.time()
        except Exception as e:
            print(f"Local vision background error: {e}")
        time.sleep(0.1)

def get_cached_vision_description():
    """Return cached local description if fresh; else None (caller should run detection)."""
    with _local_vision_cache_lock:
        t = _local_vision_cache.get("time", 0)
        if (time.time() - t) <= LOCAL_VISION_CACHE_MAX_AGE:
            return _local_vision_cache.get("description", "The area looks clear.")
    return None

# ==========================================
# 2c. LOCAL FACE RECOGNITION (all in main.py; single folder: face_data)
# ==========================================
# Face data and model in one folder: face_data/sharath/*.jpg, face_data/lbph_model.yml, face_data/labels.txt
FACE_DATA_DIR = os.path.join(_SCRIPT_DIR, "face_data")
FACE_CONFIDENCE_THRESHOLD = 60
FACE_MIN_SIZE = (80, 80)
FACE_NO_FACE_RESET_SEC = 5.0
FACE_LOOP_INTERVAL = 0.25
FACE_SIZE = (100, 100)

try:
    from cv2 import face as _cv2_face
    _LBPH_AVAILABLE = True
except (ImportError, AttributeError):
    _cv2_face = None
    _LBPH_AVAILABLE = False

def _face_cascade_path():
    name = "haarcascade_frontalface_default.xml"
    # Project-local path first (download once into face_data/ if system has no package)
    paths = [
        os.path.join(FACE_DATA_DIR, name),
        "/usr/share/opencv4/data/haarcascades/" + name,
        "/usr/share/opencv/haarcascades/" + name,
        os.path.join(os.path.dirname(cv2.__file__), "data", name),
    ]
    # Use variable so we never access cv2.data when it doesn't exist (raises AttributeError)
    cv2_data = getattr(cv2, "data", None)
    if cv2_data is not None:
        haarcascades = getattr(cv2_data, "haarcascades", None)
        if haarcascades:
            paths.insert(0, haarcascades + name)
    cv2_samples = getattr(cv2, "samples", None)
    if cv2_samples is not None and hasattr(cv2_samples, "findFile"):
        try:
            found = cv2_samples.findFile(name)
            if found and os.path.isfile(found):
                return found
        except Exception:
            pass
    for p in paths:
        if p and os.path.isfile(p):
            return p
    if cv2_data is not None:
        haarcascades = getattr(cv2_data, "haarcascades", None)
        if haarcascades:
            return haarcascades + name
    return paths[-1]  # CascadeClassifier will raise if file missing

def _load_face_cascade():
    p = _face_cascade_path()
    return cv2.CascadeClassifier(p)

def _load_face_recognizer():
    """Load LBPH model and id->name from face_data/. Returns (recognizer, id_to_name) or (None, {})."""
    if not _LBPH_AVAILABLE:
        return None, {}
    model_path = os.path.join(FACE_DATA_DIR, "lbph_model.yml")
    labels_path = os.path.join(FACE_DATA_DIR, "labels.txt")
    if not os.path.isfile(model_path) or not os.path.isfile(labels_path):
        return None, {}
    try:
        recognizer = _cv2_face.LBPHFaceRecognizer_create()
        recognizer.read(model_path)
        id_to_name = {}
        with open(labels_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = line.split(" ", 1)
                if len(parts) == 2:
                    id_to_name[int(parts[0])] = parts[1]
        return recognizer, id_to_name
    except Exception:
        return None, {}

def _detect_faces(gray, cascade):
    if cascade is None:
        return []
    return list(cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=5, minSize=FACE_MIN_SIZE, flags=cv2.CASCADE_SCALE_IMAGE
    ))

def _recognize_face(roi_gray, recognizer, id_to_name):
    if recognizer is None or not id_to_name:
        return None, 999
    try:
        label, confidence = recognizer.predict(roi_gray)
        if confidence > FACE_CONFIDENCE_THRESHOLD:
            return None, confidence
        return id_to_name.get(label), confidence
    except Exception:
        return None, 999

def robot_speak(text):
    """Speak text on robot (offline, espeak). Non-blocking."""
    if not text or not isinstance(text, str):
        return
    text = text.strip()
    if not text:
        return
    try:
        subprocess.Popen(
            ["espeak", "-s", "140", text],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        try:
            subprocess.Popen(
                ["espeak-ng", "-s", "140", text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            pass
    except Exception:
        pass

class FaceRecognitionEngine:
    """Local face detection + LBPH recognition. Greeting once per appearance."""
    def __init__(self, speak_callback=None):
        self.speak_callback = speak_callback
        self.cascade = _load_face_cascade()
        self.recognizer, self.id_to_name = _load_face_recognizer()
        self._lock = threading.Lock()
        self._state = "no_face"
        self._last_face_time = 0.0
        self._running = True

    def process_frame(self, frame_bgr):
        if frame_bgr is None or frame_bgr.size == 0:
            return []
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        faces = _detect_faces(gray, self.cascade)
        results = []
        for (x, y, w, h) in faces:
            roi = gray[y:y+h, x:x+w]
            if roi.size == 0:
                continue
            roi = cv2.resize(roi, FACE_SIZE, interpolation=cv2.INTER_LINEAR)
            name, confidence = _recognize_face(roi, self.recognizer, self.id_to_name)
            results.append({"rect": (x, y, w, h), "name": name, "confidence": confidence})
        return results

    def update_greeting_state(self, results):
        if not self.speak_callback:
            return
        now = time.time()
        with self._lock:
            if not results:
                if self._state != "no_face" and (now - self._last_face_time) >= FACE_NO_FACE_RESET_SEC:
                    self._state = "no_face"
                return
            self._last_face_time = now
            if self._state == "no_face":
                known_name = None
                for r in results:
                    if r.get("name"):
                        known_name = r["name"]
                        break
                if known_name and known_name.strip().lower() == "sharath":
                    self.speak_callback("Hi Sharath, what's up?")
                    self._state = "greeted_known"
                else:
                    self.speak_callback("Hello there.")
                    self._state = "greeted_unknown"

def train_face_recognizer():
    """Train LBPH from face_data/<name>/*.jpg. Saves face_data/lbph_model.yml and face_data/labels.txt."""
    if not _LBPH_AVAILABLE:
        return "opencv-contrib-python required for cv2.face"
    cascade = cv2.CascadeClassifier(_face_cascade_path())
    if cascade.empty():
        return "Could not load Haar cascade"
    faces_list, labels_list, id_to_name = [], [], {}
    current_id = 0
    if not os.path.isdir(FACE_DATA_DIR):
        os.makedirs(FACE_DATA_DIR, exist_ok=True)
        return "Created face_data. Add subfolders per person (e.g. face_data/sharath/) with .jpg images, then call again."
    for name in sorted(os.listdir(FACE_DATA_DIR)):
        dir_path = os.path.join(FACE_DATA_DIR, name)
        if not os.path.isdir(dir_path) or name.startswith("."):
            continue
        id_to_name[current_id] = name
        for fname in os.listdir(dir_path):
            if not fname.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            path = os.path.join(dir_path, fname)
            img = cv2.imread(path)
            if img is None:
                continue
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            for (x, y, w, h) in cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80)):
                roi = cv2.resize(gray[y:y+h, x:x+w], FACE_SIZE, interpolation=cv2.INTER_LINEAR)
                faces_list.append(roi)
                labels_list.append(current_id)
        current_id += 1
    if not faces_list:
        return "No faces found. Add images to face_data/<name>/*.jpg (e.g. face_data/sharath/)."
    os.makedirs(FACE_DATA_DIR, exist_ok=True)
    labels_path = os.path.join(FACE_DATA_DIR, "labels.txt")
    with open(labels_path, "w", encoding="utf-8") as f:
        for idx, name in sorted(id_to_name.items()):
            f.write(f"{idx} {name}\n")
    recognizer = _cv2_face.LBPHFaceRecognizer_create()
    recognizer.train(faces_list, np.array(labels_list))
    recognizer.save(os.path.join(FACE_DATA_DIR, "lbph_model.yml"))
    return f"Trained {len(faces_list)} faces. Restart app to use new model."

def _face_recognition_loop():
    """Daemon thread: face detection + recognition; greetings once per appearance."""
    global face_engine, global_camera
    while getattr(face_engine, "_running", True) and global_camera:
        try:
            frame = get_camera_frame_safe(global_camera)
            if frame is not None and face_engine is not None:
                results = face_engine.process_frame(frame)
                face_engine.update_greeting_state(results)
        except Exception as e:
            print(f"Face recognition loop error: {e}")
        time.sleep(FACE_LOOP_INTERVAL)

# Initialize Globals
global_camera = None
motors = None
sensors = None
safety_monitor = None
face_engine = None
face_thread = None
local_vision_thread = None

def init_hardware():
    global motors, sensors, global_camera, safety_monitor, face_engine, face_thread, local_vision_thread
    
    # Initialize motors (optional - continue if fails)
    try:
        motors = MotorController()
        print("Motors initialized successfully")
    except Exception as e:
        print(f"Motor initialization failed: {e}")
        print("Continuing without motor control...")
        motors = None
    
    # Initialize sensors (optional - continue if fails)
    try:
        sensors = UltrasonicSystem()
        print("Sensors initialized successfully")
    except Exception as e:
        print(f"Sensor initialization failed: {e}")
        print("Continuing without sensors...")
        sensors = None
    
    # Initialize camera (critical for vision)
    try:
        print("Initializing camera...")
        global_camera = RpiCamCamera(width=640, height=480)
        print(f"Camera mode: {global_camera.mode}")
        time.sleep(3)  # Give camera time to capture first frame
        
        # Test if we can get a frame
        test_frame = global_camera.get_base64_frame()
        if test_frame:
            print(f"Camera test successful! Frame size: {len(test_frame)} bytes")
        else:
            print("Warning: Camera initialized but no frame captured yet")
    except Exception as cam_err:
        print(f"Camera initialization failed: {cam_err}")
        import traceback
        traceback.print_exc()
        print("Note: If you're running object detection separately, the camera may be busy.")
        global_camera = None
    
    if motors and (sensors or global_camera):
        safety_monitor = SafetyMonitor(motors, sensors, global_camera)
        safety_monitor.start()
    
    # Background local vision (runs detection on latest frame; does not block motors)
    if global_camera:
        local_vision_thread = threading.Thread(target=_local_vision_background_loop, daemon=True)
        local_vision_thread.start()
        print("Local vision background thread started")
    # Local face recognition (non-blocking daemon thread; does not block safety or exploration)
    if global_camera:
        global face_engine, face_thread
        face_engine = FaceRecognitionEngine(speak_callback=robot_speak)
        face_thread = threading.Thread(target=_face_recognition_loop, daemon=True)
        face_thread.start()
        print("Face recognition thread started (local LBPH + greeting)")
    print("Hardware initialization complete")

# ==========================================
# 3. HTML / JS INTERFACE (Updated)
# ==========================================

REMOTE_HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Sana – Robot Remote Control</title>
  <style>
    :root {
      --bg: #0b1630;
      --card-bg: rgba(255, 255, 255, 0.08);
      --border: rgba(255, 255, 255, 0.15);
      --accent: #e98a88;
      --accent-hover: #f0a3a1;
      --stop: #ef4444;
      --stop-hover: #f87171;
      --text: #ffffff;
      --text-muted: rgba(255, 255, 255, 0.6);
    }
    body {
      margin: 0; padding: 20px;
      background: var(--bg);
      color: var(--text);
      font-family: system-ui, -apple-system, sans-serif;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      min-height: 90vh;
      user-select: none;
      -webkit-user-select: none;
    }
    .container {
      background: var(--card-bg);
      border: 1px solid var(--border);
      padding: 40px; border-radius: 24px;
      box-shadow: 0 12px 40px rgba(0, 0, 0, 0.4);
      display: flex; flex-direction: column; align-items: center;
      max-width: 400px; width: 100%; box-sizing: border-box;
    }
    h1 {
      margin: 0 0 10px 0; font-size: 24px; font-weight: bold;
    }
    .status-text {
      color: var(--text-muted); font-size: 14px; margin-bottom: 30px;
      height: 20px;
    }
    .dpad {
      display: grid;
      grid-template-columns: repeat(3, 80px);
      grid-template-rows: repeat(3, 80px);
      gap: 15px;
      justify-content: center;
      align-content: center;
    }
    .dpad-btn {
      width: 80px; height: 80px;
      border-radius: 50%;
      border: 1px solid var(--border);
      background: rgba(255, 255, 255, 0.1);
      color: var(--text);
      font-size: 28px; font-weight: bold;
      cursor: pointer;
      display: flex; align-items: center; justify-content: center;
      transition: all 0.15s ease;
      touch-action: manipulation;
    }
    .dpad-btn:active {
      transform: scale(0.92);
      background: var(--accent);
      color: var(--bg);
      border-color: var(--accent);
      box-shadow: 0 0 15px rgba(233, 138, 136, 0.4);
    }
    .dpad-btn.stop-btn {
      background: rgba(239, 68, 68, 0.15);
      border-color: rgba(239, 68, 68, 0.3);
      color: var(--stop);
      font-size: 18px;
    }
    .dpad-btn.stop-btn:active {
      background: var(--stop);
      color: white;
      border-color: var(--stop);
      box-shadow: 0 0 15px rgba(239, 68, 68, 0.4);
    }
    .empty { pointer-events: none; visibility: hidden; }
  </style>
</head>
<body>

  <div class="container">
    <h1>Sana Remote</h1>
    <div id="status" class="status-text">Status: Idle</div>

    <div class="dpad">
      <div class="empty"></div>
      <button class="dpad-btn" data-dir="forward">▲</button>
      <div class="empty"></div>

      <button class="dpad-btn" data-dir="left">◀</button>
      <button class="dpad-btn stop-btn" data-dir="stop">STOP</button>
      <button class="dpad-btn" data-dir="right">▶</button>

      <div class="empty"></div>
      <button class="dpad-btn" data-dir="backward">▼</button>
      <div class="empty"></div>
    </div>
  </div>

  <script>
    const statusEl = document.getElementById("status");
    const buttons = document.querySelectorAll(".dpad-btn");
    let activeCommand = null;

    async function sendMoveCommand(dir) {
      if (activeCommand === dir) return;
      activeCommand = dir;
      statusEl.textContent = "Status: " + dir.toUpperCase();
      try {
        await fetch("/move/" + dir);
      } catch (e) {
        console.error("Failed to send command:", e);
      }
    }

    async function sendStop() {
      if (activeCommand === "stop" || activeCommand === null) return;
      activeCommand = null;
      statusEl.textContent = "Status: Stopped";
      try {
        await fetch("/move/stop");
      } catch (e) {
        console.error("Failed to stop:", e);
      }
    }

    buttons.forEach(btn => {
      const dir = btn.getAttribute("data-dir");
      
      if (dir !== "stop") {
        btn.addEventListener("mousedown", () => sendMoveCommand(dir));
        btn.addEventListener("touchstart", (e) => {
          e.preventDefault();
          sendMoveCommand(dir);
        });
        
        btn.addEventListener("mouseup", sendStop);
        btn.addEventListener("touchend", (e) => {
          e.preventDefault();
          sendStop();
        });
        btn.addEventListener("mouseleave", sendStop);
      } else {
        btn.addEventListener("click", sendStop);
        btn.addEventListener("touchstart", (e) => {
          e.preventDefault();
          sendStop();
        });
      }
    });
  </script>
</body>
</html>
"""

CAMERA_REMOTE_HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Sana – Camera Remote Control</title>
  <style>
    :root {
      --bg: #0b1630;
      --card-bg: rgba(255, 255, 255, 0.08);
      --border: rgba(255, 255, 255, 0.15);
      --accent: #e98a88;
      --accent-hover: #f0a3a1;
      --stop: #ef4444;
      --stop-hover: #f87171;
      --text: #ffffff;
      --text-muted: rgba(255, 255, 255, 0.6);
    }
    body {
      margin: 0; padding: 20px;
      background: var(--bg);
      color: var(--text);
      font-family: system-ui, -apple-system, sans-serif;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      min-height: 90vh;
      user-select: none;
      -webkit-user-select: none;
    }
    .camera-panel {
      width: 100%; max-width: 400px;
      margin-bottom: 20px;
      border: 1px solid var(--border);
      border-radius: 16px;
      overflow: hidden;
      background: #000;
      box-shadow: 0 8px 20px rgba(0,0,0,0.3);
      position: relative;
    }
    #camera-stream {
      width: 100%; height: auto; display: block;
    }
    .camera-info {
      position: absolute; bottom: 8px; right: 12px;
      color: rgba(255, 255, 255, 0.7);
      background: rgba(0,0,0,0.6);
      padding: 4px 10px; border-radius: 12px;
      font-size: 11px;
    }
    .container {
      background: var(--card-bg);
      border: 1px solid var(--border);
      padding: 25px 40px 35px 40px; border-radius: 24px;
      box-shadow: 0 12px 40px rgba(0, 0, 0, 0.4);
      display: flex; flex-direction: column; align-items: center;
      max-width: 400px; width: 100%; box-sizing: border-box;
    }
    h1 {
      margin: 0 0 10px 0; font-size: 24px; font-weight: bold;
    }
    .status-text {
      color: var(--text-muted); font-size: 14px; margin-bottom: 25px;
      height: 20px;
    }
    .dpad {
      display: grid;
      grid-template-columns: repeat(3, 80px);
      grid-template-rows: repeat(3, 80px);
      gap: 15px;
      justify-content: center;
      align-content: center;
    }
    .dpad-btn {
      width: 80px; height: 80px;
      border-radius: 50%;
      border: 1px solid var(--border);
      background: rgba(255, 255, 255, 0.1);
      color: var(--text);
      font-size: 28px; font-weight: bold;
      cursor: pointer;
      display: flex; align-items: center; justify-content: center;
      transition: all 0.15s ease;
      touch-action: manipulation;
    }
    .dpad-btn:active {
      transform: scale(0.92);
      background: var(--accent);
      color: var(--bg);
      border-color: var(--accent);
      box-shadow: 0 0 15px rgba(233, 138, 136, 0.4);
    }
    .dpad-btn.stop-btn {
      background: rgba(239, 68, 68, 0.15);
      border-color: rgba(239, 68, 68, 0.3);
      color: var(--stop);
      font-size: 18px;
    }
    .dpad-btn.stop-btn:active {
      background: var(--stop);
      color: white;
      border-color: var(--stop);
      box-shadow: 0 0 15px rgba(239, 68, 68, 0.4);
    }
    .empty { pointer-events: none; visibility: hidden; }
  </style>
</head>
<body>

  <div class="camera-panel">
    <img id="camera-stream" src="/video_feed" alt="Camera Feed" />
    <div id="camera-info" class="camera-info">Live Feed</div>
  </div>

  <div class="container">
    <h1>Sana Remote</h1>
    <div id="status" class="status-text">Status: Idle</div>

    <div class="dpad">
      <div class="empty"></div>
      <button class="dpad-btn" data-dir="forward">▲</button>
      <div class="empty"></div>

      <button class="dpad-btn" data-dir="left">◀</button>
      <button class="dpad-btn stop-btn" data-dir="stop">STOP</button>
      <button class="dpad-btn" data-dir="right">▶</button>

      <div class="empty"></div>
      <button class="dpad-btn" data-dir="backward">▼</button>
      <div class="empty"></div>
    </div>
  </div>

  <script>
    const statusEl = document.getElementById("status");
    const buttons = document.querySelectorAll(".dpad-btn");
    let activeCommand = null;

    async function sendMoveCommand(dir) {
      if (activeCommand === dir) return;
      activeCommand = dir;
      statusEl.textContent = "Status: " + dir.toUpperCase();
      try {
        await fetch("/move/" + dir);
      } catch (e) {
        console.error("Failed to send command:", e);
      }
    }

    async function sendStop() {
      if (activeCommand === "stop" || activeCommand === null) return;
      activeCommand = null;
      statusEl.textContent = "Status: Stopped";
      try {
        await fetch("/move/stop");
      } catch (e) {
        console.error("Failed to stop:", e);
      }
    }

    buttons.forEach(btn => {
      const dir = btn.getAttribute("data-dir");
      
      if (dir !== "stop") {
        btn.addEventListener("mousedown", () => sendMoveCommand(dir));
        btn.addEventListener("touchstart", (e) => {
          e.preventDefault();
          sendMoveCommand(dir);
        });
        
        btn.addEventListener("mouseup", sendStop);
        btn.addEventListener("touchend", (e) => {
          e.preventDefault();
          sendStop();
        });
        btn.addEventListener("mouseleave", sendStop);
      } else {
        btn.addEventListener("click", sendStop);
        btn.addEventListener("touchstart", (e) => {
          e.preventDefault();
          sendStop();
        });
      }
    });

    const cameraStream = document.getElementById("camera-stream");
    if (cameraStream) {
      setInterval(function() {
        if (cameraStream.src.indexOf("?t=") > -1) {
            cameraStream.src = cameraStream.src.split("?")[0] + "?t=" + Date.now();
        } else {
            cameraStream.src = cameraStream.src + "?t=" + Date.now();
        }
      }, 5000);
    }
  </script>
</body>
</html>
"""

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Sana â€“ Voice Companion</title>

  <style>
    :root {
      --bg: #0b1630;
      --shell: #fff3e6;
      --shell2: #f4e1d2;
      --lid: #f5d9c2;
      --pupil-dark: #050505;
      --pupil-brown: #0b0b0b;
      --pupil-warm: #1a1a1a;
      --tongue: #e98a88;
      --hand: #ffe9d6;
      --breath: 7.2s;
      --blink-speed: 0.32s;
      --hand-speak: 0.55s;
      --head-round: 48px;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      background: var(--bg);
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    }

    .wrap { display: grid; justify-items: center; padding: 0; }
    .card { display: grid; justify-items: center; background: transparent; padding: 0; gap: 0; }

    /* Overlay */
    #start-overlay {
        position: fixed; top: 0; left: 0; right: 0; bottom: 0;
        background: rgba(11, 22, 48, 0.95);
        z-index: 999;
        display: flex;
        justify-content: center;
        align-items: center;
        flex-direction: column;
        color: white;
        text-align: center;
    }
    #start-btn {
        padding: 15px 30px; font-size: 1.2rem;
        background: #e98a88; border: none; border-radius: 30px;
        color: white; font-weight: bold; cursor: pointer;
        margin-top: 20px;
    }

    .robot {
      width: 260px;
      height: 240px;
      position: relative;
      display: grid;
      justify-items: center;
      align-content: start;
      gap: 10px;
      transform-origin: 50% 90%;
    }

    .robot.state-idle { animation: idle-sway 7s ease-in-out infinite; }

    .head {
      width: 220px;
      height: 160px;
      border-radius: var(--head-round);
      background: radial-gradient(circle at 38% 12%, var(--shell) 0, var(--shell2) 72%);
      box-shadow: 0 16px 32px rgba(0,0,0,0.18), 0 0 0 1px rgba(255,255,255,0.08) inset;
      position: relative;
      transform-origin: 50% 80%;
      animation: breathe var(--breath) ease-in-out infinite;
    }

    .head::before {
      content: "";
      position: absolute;
      inset: 14px 16px 20px;
      border-radius: calc(var(--head-round) - 12px);
      background: linear-gradient(180deg, rgba(255,255,255,0.12) 0%, rgba(255,255,255,0.06) 100%);
      pointer-events: none;
    }

    .head::after {
      content: "";
      position: absolute;
      top: 16px; right: 20px;
      width: 12px; height: 12px;
      border-radius: 999px;
      background: radial-gradient(circle, rgba(255,255,255,0.9) 0, rgba(255,255,255,0) 65%);
      opacity: 0.85;
      pointer-events: none;
    }

    .face {
      position: absolute;
      inset: 0;
      display: grid;
      align-content: center;
      justify-items: center;
      gap: 18px;
      padding-top: 12px;
    }

    .eyes {
      width: 192px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .eye {
      width: 56px;
      height: 68px;
      border-radius: 999px;
      background: linear-gradient(165deg, #ffffff 0%, rgba(255,252,248,0.98) 30%, rgba(248,242,255,0.95) 70%, rgba(240,248,255,0.92) 100%);
      position: relative;
      overflow: hidden;
      box-shadow: 0 0 0 1px rgba(255,255,255,0.4) inset, 0 0 20px rgba(255,255,255,0.15), 0 8px 20px rgba(0,0,0,0.12);
      transform-origin: 50% 60%;
    }

    .eye.left { transform: rotate(-5deg); }
    .eye.right { transform: rotate(5deg); }

    .pupil {
      position: absolute;
      left: 50%; top: 44%;
      width: 30px; height: 38px;
      transform: translate(-50%, -50%);
      border-radius: 999px;
      background: radial-gradient(circle at 35% 28%, rgba(255,255,255,0.22) 0, rgba(255,255,255,0) 40%),
                  radial-gradient(circle at 50% 60%, var(--pupil-warm) 0, var(--pupil-brown) 55%, var(--pupil-dark) 92%);
      box-shadow: 0 0 0 1px rgba(0,0,0,0.2) inset;
      transition: transform 1.2s ease-in-out;
    }

    .tear {
      position: absolute;
      left: 0; right: 0; bottom: -4px;
      height: 32px;
      background: radial-gradient(ellipse 80% 100% at 50% 0%, rgba(200,220,255,0.35) 0%, rgba(180,210,255,0.18) 50%, transparent 100%);
      pointer-events: none;
    }

    .shine.main {
      position: absolute;
      left: 10px; top: 12px;
      width: 20px; height: 20px;
      border-radius: 999px;
      background: radial-gradient(circle at 28% 22%, #ffffff 0%, rgba(255,255,255,0.7) 45%, rgba(255,255,255,0.2) 70%, transparent 100%);
      opacity: 1;
      filter: drop-shadow(0 1px 2px rgba(255,255,255,0.5));
      transition: transform 1.2s ease-in-out;
      pointer-events: none;
    }

    .shine.soft {
      position: absolute;
      left: 18px; top: 28px;
      width: 16px; height: 16px;
      border-radius: 999px;
      background: radial-gradient(circle at 35% 35%, rgba(255,255,255,0.9) 0%, rgba(255,255,255,0.3) 55%, transparent 100%);
      opacity: 0.88;
      filter: blur(0.5px);
      transition: transform 1.2s ease-in-out;
      pointer-events: none;
    }

    .eye.left .pupil.eye-look-left, .eye.right .pupil.eye-look-left { transform: translate(-50%, -50%) translate(-10px, -2px); }
    .eye.left .pupil.eye-look-right, .eye.right .pupil.eye-look-right { transform: translate(-50%, -50%) translate(10px, 0px); }
    .shine.main.eye-look-left { transform: translate(-3px, -1px); }
    .shine.main.eye-look-right { transform: translate(3px, 1px); }

    .lid {
      position: absolute;
      inset: 0;
      background: linear-gradient(to bottom, var(--lid) 0, var(--lid) 55%, rgba(245,217,194,0.92) 100%);
      transform: scaleY(0);
      transform-origin: top;
      pointer-events: none;
      border-radius: 999px;
    }

    .eye.is-blinking .lid { animation: blink var(--blink-speed) ease-in-out forwards; }
    .eye.is-blinking { animation: eye-squish var(--blink-speed) ease-in-out forwards; }

    .mouth {
      width: 96px; height: 44px;
      position: relative;
      transform-origin: 50% 50%;
    }

    .mouth .smile {
      position: absolute;
      left: 50%; top: 50%;
      width: 52px; height: 18px;
      margin-left: -26px; margin-top: -6px;
      border: none;
      border-bottom: 2px solid rgba(175,130,120,0.8);
      border-radius: 0 0 50% 50%;
      box-shadow: 0 1px 0 rgba(255,245,240,0.5);
    }

    .mouth .open {
      position: absolute;
      left: 50%; top: 50%;
      width: 36px; height: 16px;
      margin-left: -18px; margin-top: 0;
      transform: scaleY(0);
      transform-origin: 50% 50%;
      border-radius: 50%;
      background: radial-gradient(ellipse 70% 80% at 50% 45%, rgba(100,70,65,0.4) 0%, rgba(55,38,35,0.88) 100%);
      opacity: 0;
      box-shadow: inset 0 1px 3px rgba(0,0,0,0.15);
      transition: transform 0.09s ease-in-out, opacity 0.1s ease-in-out;
    }

    .mouth .tongue {
      position: absolute;
      left: 50%; top: 50%;
      width: 14px; height: 8px;
      margin-left: -7px; margin-top: 4px;
      transform: scaleY(0);
      border-radius: 50% 50% 0 0;
      background: var(--tongue);
      opacity: 0;
      transition: transform 0.08s ease-in-out, opacity 0.1s ease-in-out;
    }

    .robot.state-speaking .mouth .smile { opacity: 0.55; }
    .robot.state-speaking .mouth .open, .robot.state-speaking .mouth .tongue { opacity: 1; }
    .robot.state-speaking .mouth.mouth-open-phase .open { transform: scaleY(0.82) scaleX(1.06); opacity: 1; }
    .robot.state-speaking .mouth.mouth-open-phase .tongue { transform: scaleY(0.6); opacity: 0.85; }
    .robot.state-speaking .mouth:not(.mouth-open-phase) .open { transform: scaleY(0); }
    .robot.state-speaking .mouth:not(.mouth-open-phase) .tongue { transform: scaleY(0); opacity: 0.6; }

    .hands {
      width: 260px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 0 10px;
      margin-top: -4px;
    }

    .hand {
      width: 72px; height: 42px;
      border-radius: 999px;
      background: radial-gradient(circle at 50% 12%, #fff8f2 0, var(--hand) 60%);
      box-shadow: 0 8px 20px rgba(0,0,0,0.1), 0 0 0 1px rgba(255,255,255,0.06) inset;
      transform-origin: 50% 30%;
    }

    .hand.left { transform: rotate(2deg); }
    .hand.right { transform: rotate(-2deg); }
    .robot.state-idle .hand.left { animation: hand-idle-left 5.2s ease-in-out infinite; }
    .robot.state-idle .hand.right { animation: hand-idle-right 5.5s ease-in-out infinite; }
    .robot.state-listening .hands { padding: 0 22px; }
    .robot.state-speaking .hand.left { animation: shy-hand-left var(--hand-speak) ease-in-out infinite; }
    .robot.state-speaking .hand.right { animation: shy-hand-right var(--hand-speak) ease-in-out infinite; }

    @keyframes breathe {
      0%, 100% { transform: translateY(0) scale(1); }
      50% { transform: translateY(-4px) scale(1.02); }
    }
    @keyframes idle-sway {
      0%, 100% { transform: translateY(0) translateX(0) rotate(0deg); }
      25% { transform: translateY(-2px) translateX(4px) rotate(0.6deg); }
      50% { transform: translateY(0) translateX(0) rotate(0deg); }
      75% { transform: translateY(-2px) translateX(-4px) rotate(-0.6deg); }
    }
    @keyframes hand-idle-left {
      0%, 100% { transform: rotate(2deg) translateY(0) translateX(0); }
      40% { transform: rotate(1deg) translateY(-2px) translateX(-1px); }
      70% { transform: rotate(2.5deg) translateY(0) translateX(1px); }
    }
    @keyframes hand-idle-right {
      0%, 100% { transform: rotate(-2deg) translateY(0) translateX(0); }
      35% { transform: rotate(-1.5deg) translateY(-2px) translateX(1px); }
      65% { transform: rotate(-2.5deg) translateY(0) translateX(-1px); }
    }
    @keyframes intro-head {
      0% { transform: rotate(0deg) translateY(0); }
      30% { transform: rotate(-6deg) translateY(-2px); }
      65% { transform: rotate(-3deg) translateY(-1px); }
      100% { transform: rotate(0deg) translateY(0); }
    }
    @keyframes blink {
      0% { transform: scaleY(0); }
      40% { transform: scaleY(1); }
      60% { transform: scaleY(1); }
      100% { transform: scaleY(0); }
    }
    @keyframes eye-squish {
      0%, 100% { transform: scale(1) rotate(var(--r, 0deg)); }
      40%, 60% { transform: scaleX(1.02) scaleY(0.08) rotate(var(--r, 0deg)); }
    }
    .eye.left { --r: -6deg; }
    .eye.right { --r: 6deg; }
    @keyframes shy-hand-left {
      0%, 100% { transform: rotate(2deg) translateY(0); }
      50% { transform: rotate(1deg) translateY(-1px) translateX(-2px); }
    }
    @keyframes shy-hand-right {
      0%, 100% { transform: rotate(-2deg) translateY(0); }
      50% { transform: rotate(-1deg) translateY(-1px) translateX(2px); }
    }

    .robot.state-listening .head { transform: rotate(-3deg) translateY(-1px); animation: breathe 8s ease-in-out infinite; }
    .robot.state-intro .head { animation: intro-head 1.8s ease-out forwards; }
    .robot.state-intro .hand.left { transform: translateX(-6px) rotate(0deg); }
    .robot.state-intro .hand.right { transform: translateX(6px) rotate(0deg); }

    @keyframes sleepy-lid-close {
      0% { transform: scaleY(0); }
      100% { transform: scaleY(1); }
    }
    @keyframes sleepy-breathe {
      0%, 100% { transform: rotate(4deg) translateY(0); }
      50% { transform: rotate(4deg) translateY(-2px); }
    }
    @keyframes zzz-float {
      0% { opacity: 0; transform: translateY(0) scale(0.85); }
      15% { opacity: 0.9; transform: translateY(-8px) scale(1); }
      70% { opacity: 0.9; transform: translateY(-28px) scale(1.12); }
      100% { opacity: 0; transform: translateY(-40px) scale(1.15); }
    }

    .zzz {
      display: none;
      position: absolute;
      top: 8px; right: 18px;
      font-size: 14px;
      font-weight: 600;
      letter-spacing: 0.08em;
      color: rgba(220, 235, 255, 0.92);
      text-shadow: 0 0 8px rgba(200, 225, 255, 0.6);
      pointer-events: none;
      z-index: 10;
    }

    .robot.state-sleeping .head {
      animation: sleepy-breathe 5s ease-in-out infinite;
      transform: rotate(4deg);
    }
    .robot.state-sleeping .eye .lid {
      transform: scaleY(1);
      transform-origin: top;
      transition: transform 0.8s ease-out;
    }
    .robot.state-sleeping .zzz {
      display: block;
      animation: zzz-float 4s ease-out infinite;
    }
    .robot.state-sleeping .hands { animation: none; }
    .robot.state-sleeping .hand.left, .robot.state-sleeping .hand.right {
      animation: none;
      transform: rotate(2deg);
    }

    .robot.state-waking .eye .lid {
      transform: scaleY(0);
      transition: transform 0.6s ease-out;
    }
    .robot.state-waking .zzz {
      animation: none;
      opacity: 0;
      transition: opacity 0.4s ease-out;
    }
    .robot.state-waking .head {
      animation: none;
      transform: rotate(0);
      transition: transform 0.5s ease-out;
    }

  </style>
</head>
<body>
  <div id="start-overlay">
    <h2>Tap to Wake Sana</h2>
    <p>Required for Microphone & Voice</p>
    <button id="start-btn">Wake Up</button>
  </div>

  <div class="wrap">
    <div class="card">
      <div id="robot" class="robot state-idle" aria-label="Sana, voice companion">
        <div class="head">
          <div class="zzz" aria-hidden="true">Zzz</div>
          <div class="face">
            <div class="eyes">
              <div class="eye left">
                <div class="pupil"></div>
                <div class="tear"></div>
                <div class="shine main"></div>
                <div class="shine soft"></div>
                <div class="lid"></div>
              </div>
              <div class="eye right">
                <div class="pupil"></div>
                <div class="tear"></div>
                <div class="shine main"></div>
                <div class="shine soft"></div>
                <div class="lid"></div>
              </div>
            </div>
            <div class="mouth" aria-hidden="true">
              <div class="smile"></div>
              <div class="open"></div>
              <div class="tongue"></div>
            </div>
          </div>
        </div>
        <div class="hands" aria-hidden="true">
          <div class="hand left"></div>
          <div class="hand right"></div>
        </div>
      </div>
    </div>
  </div>

  <script>
    const robot = document.getElementById("robot");
    const eyes = Array.from(document.querySelectorAll(".eye"));
    const mouthEl = document.querySelector(".mouth");
    const synth = "speechSynthesis" in window ? window.speechSynthesis : null;
    const startOverlay = document.getElementById("start-overlay");
    const startBtn = document.getElementById("start-btn");

    // Log speech synthesis availability
    console.log("[INIT] speechSynthesis available:", !!synth);
    if (synth) {
        console.log("[INIT] synth object:", synth);
        // Test if speech synthesis works
        const testUtt = new SpeechSynthesisUtterance("test");
        testUtt.onstart = () => console.log("[INIT] Speech synthesis works!");
        testUtt.onerror = (e) => console.error("[INIT] Speech synthesis error:", e);
    }

    let state = "idle";
    let blinkTimer = null;
    let eyeMoveTimer = null;
    let idleTimer = null;
    let sleepTransitionTimer = null;
    let mouthSyncTimer = null;
    let recognition = null;
    let isRobotSpeaking = false;
    let isListening = false;
    
    const IDLE_TIMEOUT_MS = 12000;

    // --- API KEY IS IN BACKEND ONLY ---

    var INTRO_PHRASE_REGEX = /introduce\s+(about\s+)?yourself|introduce\s+yourself|who\s+are\s+you|tell\s+me\s+about\s+yourself|what('s|\s+is)\s+your\s+name/i;
    // Anything that should trigger Pi‑cam vision
    // Triggers Pi-cam: "can you see any object?", "do you have ability to see?", etc.
    var VISION_PHRASE_REGEX = /(what\s+(do|are)\s+you\s+(see|seeing)|describe\s+(the\s+)?(view|scene|room)|can\s+(you|u)\s+(see|access)(\s+(your\s+)?camera|\s+any\s+(object|person|thing))?|(do\s+you\s+have\s+(the\s+)?ability\s+to\s+see|can\s+you\s+see\s+(any\s+)?(object|person|thing|me)?)|turn\s+on\s+your\s+camera|what\s+object\s+(is\s+this|do\s+you\s+see)|(do\s+you\s+)?see\s+any\s+(object|person))/i;
    var INTRO_SPEECH = "Hey! I'm Sana, your friendly voice companion. I'm here to chat and help whenever you need.";

    // --- Animation Logic ---

    var mouthSyncActive = false;
    function startMouthSync() {
      // Force stop any existing sync first
      if (mouthSyncActive || mouthSyncTimer) {
        stopMouthSync();
      }
      
      if (!mouthEl) return;
      mouthEl.classList.remove("mouth-open-phase");
      mouthSyncActive = true;
      var phase = false;
      function tick() {
        if (!mouthSyncActive) return;
        phase = !phase;
        mouthEl.classList.toggle("mouth-open-phase", phase);
        mouthSyncTimer = setTimeout(tick, 165 + (Math.random() - 0.5) * 14);
      }
      mouthSyncTimer = setTimeout(tick, 0);
    }
    function stopMouthSync() {
      mouthSyncActive = false;
      if (mouthSyncTimer) { clearTimeout(mouthSyncTimer); mouthSyncTimer = null; }
      if (mouthEl) mouthEl.classList.remove("mouth-open-phase");
    }

    const EYE_LOOK = { center: "", left: "eye-look-left", right: "eye-look-right" };
    function setEyeLook(look) {
      eyes.forEach(function(eye) {
        var pupil = eye.querySelector(".pupil");
        var mainShine = eye.querySelector(".shine.main");
        var softShine = eye.querySelector(".shine.soft");
        pupil && pupil.classList.remove(EYE_LOOK.left, EYE_LOOK.right);
        mainShine && mainShine.classList.remove(EYE_LOOK.left, EYE_LOOK.right);
        softShine && softShine.classList.remove(EYE_LOOK.left, EYE_LOOK.right);
        if (look && look !== "center") {
          pupil && pupil.classList.add(look);
          mainShine && mainShine.classList.add(look);
          softShine && softShine.classList.add(look);
        }
      });
    }

    function scheduleNextEyeMove() {
      if (eyeMoveTimer) clearTimeout(eyeMoveTimer);
      if (state === "sleeping" || state === "listening" || state === "speaking") { setEyeLook("center"); return; }
      eyeMoveTimer = setTimeout(function() {
        if (state !== "idle" && state !== "intro") return scheduleNextEyeMove();
        setEyeLook(Math.random() < 0.5 ? "left" : "right");
        eyeMoveTimer = setTimeout(function() {
          eyeMoveTimer = setTimeout(function() { setEyeLook("center"); scheduleNextEyeMove(); }, 200 + Math.random() * 150);
        }, 1200 + Math.random() * 800);
      }, 2500 + Math.random() * 3500);
    }

    function setState(next) {
      state = next;
      robot.classList.remove("state-idle", "state-intro", "state-listening", "state-speaking", "state-sleeping", "state-waking", "state-moving", "state-exploring", "state-stopped");
      robot.classList.add("state-" + next);
      rescheduleBlink();
      if (next === "listening") setEyeLook("center");
      if (next === "idle" || next === "intro") scheduleNextEyeMove();
    }

    function getBlinkRangeMs() {
      if (state === "listening") return [6000, 9000];
      if (state === "speaking") return [6000, 8000];
      if (state === "intro") return [5200, 8600];
      return [4800, 11000];
    }

    function doBlink() {
      if (state === "sleeping") return;
      eyes.forEach(function(eye) { eye.classList.add("is-blinking"); });
      setTimeout(function() { eyes.forEach(function(eye) { eye.classList.remove("is-blinking"); }); }, 320);
    }

    function rescheduleBlink() {
      if (state === "sleeping") return;
      if (blinkTimer) clearTimeout(blinkTimer);
      var r = getBlinkRangeMs();
      blinkTimer = setTimeout(function() { doBlink(); rescheduleBlink(); }, r[0] + Math.random() * (r[1] - r[0]));
    }

    function resetIdleTimer() {
      if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; }
      if (sleepTransitionTimer) { clearTimeout(sleepTransitionTimer); sleepTransitionTimer = null; }
      if (state === "sleeping" || state === "waking") {
        wakeFromSleep();
      } else {
        eyes.forEach(function(eye) {
          var lid = eye.querySelector(".lid");
          if (lid) { lid.style.animation = ""; lid.style.transform = ""; }
        });
      }
    }

    function wakeFromSleep() {
      if (state !== "sleeping" && state !== "waking") return;
      robot.classList.remove("state-sleeping");
      robot.classList.add("state-waking");
      state = "waking";
      eyes.forEach(function(eye) {
        var lid = eye.querySelector(".lid");
        if (lid) { lid.style.animation = ""; lid.style.transform = ""; }
      });
      if (blinkTimer) { clearTimeout(blinkTimer); blinkTimer = null; }
      sleepTransitionTimer = setTimeout(function() {
        sleepTransitionTimer = null;
        robot.classList.remove("state-waking");
        setState("listening");
      }, 600);
    }

    function enterSleep() {
      if (state === "sleeping" || state === "speaking" || state === "listening") return;
      if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; }
      if (eyeMoveTimer) { clearTimeout(eyeMoveTimer); eyeMoveTimer = null; }
      if (blinkTimer) { clearTimeout(blinkTimer); blinkTimer = null; }
      robot.classList.remove("state-idle", "state-intro", "state-waking");
      eyes.forEach(function(eye) {
        eye.classList.remove("is-blinking");
        eye.querySelector(".lid").style.animation = "sleepy-lid-close 2.2s ease-out forwards";
      });
      sleepTransitionTimer = setTimeout(function() {
        sleepTransitionTimer = null;
        setState("sleeping");
      }, 2100);
    }

    function startIdleTimer() {
      if (idleTimer) clearTimeout(idleTimer);
      idleTimer = setTimeout(enterSleep, IDLE_TIMEOUT_MS);
    }

    // --- SPEECH & LOGIC ---

    function speakText(text, onEnd) {
      console.log("[SPEAK] speakText called with:", text.substring(0, 100));
      if (!text) { console.log("[SPEAK] text is empty, returning"); if (onEnd) onEnd(); return; }
      if (!synth) { console.error("[SPEAK] synth is null! Speech synthesis not available"); if (onEnd) onEnd(); return; }
      
      console.log("[SPEAK] synth state before cancel:", {speaking: synth.speaking, pending: synth.pending});
      
      // Stop listening while robot speaks
      stopListening(); 
      isRobotSpeaking = true;

      if (synth.speaking) {
        console.log("[SPEAK] Cancelling currently speaking utterance");
        synth.cancel();
      }
      
      // Start lip-sync IMMEDIATELY (onstart is unreliable in many browsers)
      setState("speaking");
      startMouthSync();
      
      const utt = new SpeechSynthesisUtterance(text);
      utt.rate = 1.0;
      utt.pitch = 1.0;
      utt.volume = 1.0;
      
      console.log("[SPEAK] Created utterance, about to call synth.speak()");
      
      utt.onstart = function() {
        console.log("[SPEAK] onstart: speech started");
      };
      
      utt.onend = function() { 
          console.log("[SPEAK] onend: speech finished");
          isRobotSpeaking = false;
          stopMouthSync(); 
          setState("idle");
          startIdleTimer();
          onEnd && onEnd(); 
          setTimeout(startListening, 100); 
      };
      
      utt.onerror = function(e) { 
          console.error("[SPEAK] onerror:", e); 
          isRobotSpeaking = false;
          stopMouthSync();
          setState("idle");
          startIdleTimer();
          onEnd && onEnd(); 
          setTimeout(startListening, 100);
      };
      
      synth.speak(utt);
      console.log("[SPEAK] synth.speak() called, utterance queued");
    }

    function performIntro() {
      speakText(INTRO_SPEECH);
    }

    // --- Mic Control ---

    function startListening() {
        if (!recognition || isRobotSpeaking || isListening) return;
        try {
            recognition.start();
            isListening = true;
            robot.style.opacity = "1";
        } catch (e) {
            console.log("Mic start error (likely already started):", e);
        }
    }

    function stopListening() {
        if (!recognition) return;
        try {
            recognition.stop();
            isListening = false;
        } catch(e) {}
    }

    async function sendCommand(cmd) {
        try { await fetch('/move/' + cmd); } catch(e) { console.error(e); }
    }

    // --- Initialization ---

    function initSystem() {
        rescheduleBlink();
        scheduleNextEyeMove();
        startIdleTimer();

        const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (SpeechRecognition) {
            recognition = new SpeechRecognition();
            recognition.continuous = false;
            recognition.interimResults = false;
            recognition.lang = "en-US";

            recognition.onstart = () => {
                isListening = true;
                resetIdleTimer();
                setState("listening");
            };

            recognition.onend = () => {
                isListening = false;
                if (!isRobotSpeaking) {
                    setTimeout(startListening, 100);
                } else {
                    setState("idle");
                }
            };

            recognition.onresult = async (event) => {
                const transcript = event.results[0][0].transcript.toLowerCase();
                console.log("Heard:", transcript);
                resetIdleTimer();

                // 1. Movement - send motor command FIRST (priority), then speak (non-blocking)
                if (transcript.includes("move forward") || transcript.includes("go forward")) {
                    sendCommand("forward");
                    setState("moving");
                    setTimeout(function() { speakText("Moving forward."); }, 50);
                    return;
                } else if (transcript.includes("move back") || transcript.includes("go back")) {
                    sendCommand("backward");
                    setState("moving");
                    setTimeout(function() { speakText("Backing up."); }, 50);
                    return;
                } else if (transcript.includes("stop")) {
                    sendCommand("stop");
                    setState("stopped");
                    setTimeout(function() { speakText("Stopping."); }, 50);
                    return;
                } else if (transcript.includes("turn left") || transcript.includes("go left")) {
                    sendCommand("left");
                    setState("moving");
                    setTimeout(function() { speakText("Turning left."); }, 50);
                    return;
                } else if (transcript.includes("turn right") || transcript.includes("go right")) {
                    sendCommand("right");
                    setState("moving");
                    setTimeout(function() { speakText("Turning right."); }, 50);
                    return;
                }

                // 2. Intro
                if (INTRO_PHRASE_REGEX.test(transcript)) {
                    performIntro();
                    return;
                }

                // 3. All other replies (vision + chat): backend decides via /chat
                try {
                    console.log("[CHAT-JS] Sending chat request:", transcript);
                    const response = await fetch('/chat', {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ message: transcript })
                    });
                    console.log("[CHAT-JS] Got response, status:", response.status);
                    const data = await response.json();
                    console.log("[CHAT-JS] Parsed JSON:", data);
                    const aiText = data.reply || "I didn't catch that.";
                    console.log("[CHAT-JS] About to speak:", aiText.substring(0, 100));
                    speakText(aiText);
                } catch (err) {
                    console.error("[CHAT-JS] Error:", err);
                    speakText("Connection error.");
                }
            };
        }
    }

    // Button handler to initialize audio/mic contexts (required by browsers)
    startBtn.addEventListener("click", () => {
        startOverlay.style.display = "none";
        if (synth) { synth.cancel(); }
        initSystem();
        startListening();
        console.log("[INIT] Robot initialized via wake button");
    });



  </script>
</body>
</html>
"""

# ==========================================
# 4. MOTOR CONTROLLER CLASS (using gpiozero)
# ==========================================

class MotorController:
    def __init__(self):
        try:
            # gpiozero Motor: forward/backward pins, enable pin (PWM)
            # Motor(forward, backward, enable=pwm_pin)
            self.motor_left = Motor(forward=LEFT_IN1, backward=LEFT_IN2, enable=LEFT_EN)
            self.motor_right = Motor(forward=RIGHT_IN3, backward=RIGHT_IN4, enable=RIGHT_EN)
            self.speed = 0.85  # gpiozero uses 0.0 to 1.0 (85% for responsive movement)
            self.enabled = True
            self.stop()  # Ensure both motors are stopped at startup (prevents left wheels running)
            print("Motors initialized with gpiozero")
        except Exception as e:
            print(f"Motor initialization failed: {e}")
            self.enabled = False
            raise

    def set_speed(self, speed): 
        # Convert 0-100 to 0.0-1.0
        self.speed = max(0.0, min(1.0, speed / 100.0))
    
    def _check_critical_and_stop(self):
        """If critical zone, stop immediately. Returns True if blocked."""
        if get_critical_stop():
            self.stop()
            return True
        return False

    def forward(self):
        if not self.enabled:
            print("[MOTOR] forward skipped: motors not enabled")
            return
        if self._check_critical_and_stop(): return
        self.motor_left.forward(self.speed)
        self.motor_right.forward(self.speed)
        print("[MOTOR] GPIO: LEFT IN1=HIGH IN2=LOW, RIGHT IN3=HIGH IN4=LOW (forward)")
    
    def backward(self):
        if not self.enabled: return
        if self._check_critical_and_stop(): return
        self.motor_left.backward(self.speed)
        self.motor_right.backward(self.speed)
    
    def left(self):
        if not self.enabled: return
        if self._check_critical_and_stop(): return
        self.motor_left.backward(self.speed)
        self.motor_right.forward(self.speed)
    
    def right(self):
        if not self.enabled: return
        if self._check_critical_and_stop(): return
        self.motor_left.forward(self.speed)
        self.motor_right.backward(self.speed)
    
    def stop(self):
        if not self.enabled: return
        self.motor_left.stop()
        self.motor_right.stop()

    def emergency_stop(self):
        """Instant stop - no checks, no delay. Overrides everything."""
        self.stop()

    # --- Timed helpers: check critical_stop every tick - instant abort ---
    def forward_for(self, seconds):
        if not self.enabled: return
        start = time.time()
        self.forward()
        while time.time() - start < seconds:
            if get_critical_stop():
                self.stop()
                return
            time.sleep(0.02)
        self.stop()

    def backward_for(self, seconds):
        if not self.enabled: return
        start = time.time()
        self.backward()
        while time.time() - start < seconds:
            if get_critical_stop():
                self.stop()
                return
            time.sleep(0.02)
        self.stop()

    def pivot_left_for(self, seconds):
        if not self.enabled: return
        start = time.time()
        self.left()
        while time.time() - start < seconds:
            if get_critical_stop():
                self.stop()
                return
            time.sleep(0.02)
        self.stop()

    def pivot_right_for(self, seconds):
        if not self.enabled: return
        start = time.time()
        self.right()
        while time.time() - start < seconds:
            if get_critical_stop():
                self.stop()
                return
            time.sleep(0.02)
        self.stop()

    def cleanup(self):
        self.stop()
        if self.enabled:
            self.motor_left.close()
            self.motor_right.close()

# ==========================================
# 5. ULTRASONIC SENSOR CLASS (using gpiozero)
# ==========================================

def _read_hcsr04_manual(trigger_gpio, echo_gpio):
    """Manual HC-SR04 reading using RPi.GPIO when gpiozero is flaky."""
    try:
        import RPi.GPIO as GPIO
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        GPIO.setup(trigger_gpio, GPIO.OUT)
        GPIO.setup(echo_gpio, GPIO.IN)
        GPIO.output(trigger_gpio, False)
        time.sleep(0.00002)
        GPIO.output(trigger_gpio, True)
        time.sleep(0.00001)
        GPIO.output(trigger_gpio, False)
        timeout = time.time() + 0.04
        while GPIO.input(echo_gpio) == 0 and time.time() < timeout:
            pass
        pulse_start = time.time()
        while GPIO.input(echo_gpio) == 1 and time.time() < timeout:
            pass
        pulse_end = time.time()
        duration = pulse_end - pulse_start
        return round(duration * 17150, 2) if duration > 0 else -1
    except Exception:
        return -1

class UltrasonicSystem:
    def __init__(self):
        self.use_manual = False
        self.sensor_front_left = None
        self.sensor_front_right = None
        self.sensor_back = None
        try:
            try:
                from gpiozero.pins.pigpio import PiGPIOFactory
                factory = PiGPIOFactory()
                self.sensor_front_left = DistanceSensor(echo=ECHO_FRONT_LEFT, trigger=TRIG_FRONT_LEFT, max_distance=4, pin_factory=factory)
                self.sensor_front_right = DistanceSensor(echo=ECHO_FRONT_RIGHT, trigger=TRIG_FRONT_RIGHT, max_distance=4, pin_factory=factory)
                self.sensor_back = DistanceSensor(echo=ECHO_BACK, trigger=TRIG_BACK, max_distance=4, pin_factory=factory)
                print("Ultrasonic sensors initialized with pigpio (Front Left, Front Right, Back)")
            except Exception:
                self.sensor_front_left = DistanceSensor(echo=ECHO_FRONT_LEFT, trigger=TRIG_FRONT_LEFT, max_distance=4)
                self.sensor_front_right = DistanceSensor(echo=ECHO_FRONT_RIGHT, trigger=TRIG_FRONT_RIGHT, max_distance=4)
                self.sensor_back = DistanceSensor(echo=ECHO_BACK, trigger=TRIG_BACK, max_distance=4)
                print("Ultrasonic sensors initialized with RPi.GPIO (run 'sudo pigpiod' for better accuracy)")
            self.enabled = True
        except Exception as e:
            print(f"Sensor gpiozero failed: {e}, trying manual GPIO...")
            self.use_manual = True
            self.enabled = True
            print("Ultrasonic sensors: using manual GPIO fallback")

    def get_distance(self, sensor_name):
        if not self.enabled:
            return -1
        try:
            if self.use_manual:
                if sensor_name == "front_left":
                    return _read_hcsr04_manual(TRIG_FRONT_LEFT, ECHO_FRONT_LEFT)
                elif sensor_name == "front_right":
                    return _read_hcsr04_manual(TRIG_FRONT_RIGHT, ECHO_FRONT_RIGHT)
                elif sensor_name == "back":
                    return _read_hcsr04_manual(TRIG_BACK, ECHO_BACK)
                elif sensor_name == "front":
                    fl = _read_hcsr04_manual(TRIG_FRONT_LEFT, ECHO_FRONT_LEFT)
                    fr = _read_hcsr04_manual(TRIG_FRONT_RIGHT, ECHO_FRONT_RIGHT)
                    if fl < 0 and fr < 0:
                        return -1
                    if fl < 0:
                        return fr
                    if fr < 0:
                        return fl
                    return min(fl, fr)
                elif sensor_name == "left":
                    return _read_hcsr04_manual(TRIG_FRONT_LEFT, ECHO_FRONT_LEFT)
                elif sensor_name == "right":
                    return _read_hcsr04_manual(TRIG_FRONT_RIGHT, ECHO_FRONT_RIGHT)
                return -1
            if sensor_name == "front_left":
                d = self.sensor_front_left.distance * 100
            elif sensor_name == "front_right":
                d = self.sensor_front_right.distance * 100
            elif sensor_name == "back":
                d = self.sensor_back.distance * 100
            elif sensor_name == "front":
                fl = self.get_distance("front_left")
                fr = self.get_distance("front_right")
                if fl < 0 and fr < 0:
                    return -1
                if fl < 0:
                    return fr
                if fr < 0:
                    return fl
                return min(fl, fr)
            elif sensor_name == "left":
                return self.get_distance("front_left")
            elif sensor_name == "right":
                return self.get_distance("front_right")
            else:
                return -1
            if d is not None and d >= 0 and d <= 400:
                return round(d, 2)
            return -1
        except Exception:
            return -1

    def get_all_distances(self):
        fl = self.get_distance("front_left")
        fr = self.get_distance("front_right")
        back = self.get_distance("back")
        front = min(fl, fr) if fl >= 0 and fr >= 0 else (fl if fl >= 0 else fr)
        return {
            "front": front,
            "left": fl,
            "right": fr,
            "back": back
        }

# ==========================================
# 6. MAIN FLASK APP
# ==========================================

@app.route('/')
def index(): return render_template_string(HTML_TEMPLATE)

@app.route('/remote')
def remote(): return render_template_string(REMOTE_HTML_TEMPLATE)

@app.route('/cameraremote')
def cameraremote(): return render_template_string(CAMERA_REMOTE_HTML_TEMPLATE)

def gen(camera):
    while True:
        frame = camera.get_frame()
        if frame: yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame + b'\r\n\r\n')
        else: time.sleep(0.1)

@app.route('/video_feed')
def video_feed():
    if not global_camera: return "Camera not ready"
    return Response(gen(global_camera), mimetype='multipart/x-mixed-replace; boundary=frame')

def get_fused_zone(use_camera=True):
    """Sensor fusion: ultrasonic + optional camera. Returns 'critical', 'warning', 'safe', or 'clear'.
    use_camera=False: ultrasonic only. Sensor failure (-1) treated as critical (conservative)."""
    zone = "clear"
    if sensors and sensors.enabled:
        try:
            dists = sensors.get_all_distances()
            front = dists.get("front", -1)
            left = dists.get("left", -1)
            right = dists.get("right", -1)
            if front < 0 and left < 0 and right < 0:
                return "critical"  # All front sensors failed - stop
            for v in dists.values():
                if v < 0:
                    continue
                if v < CRITICAL_CM:
                    return "critical"
                if v < WARNING_CM and zone != "critical":
                    zone = "warning"
                elif v < SAFE_CM and zone == "clear":
                    zone = "safe"
        except Exception as e:
            print(f"get_fused_zone sensor error: {e}")
            return "critical"
    if use_camera and global_camera:
        try:
            frame = get_camera_frame_safe(global_camera)
            if frame is not None:
                cam_zone, _ = camera_depth_approximation(frame)
                if cam_zone == "critical":
                    return "critical"
                if cam_zone == "warning" and zone == "clear":
                    zone = "warning"
                elif cam_zone == "safe" and zone == "clear":
                    zone = "safe"
        except Exception as e:
            print(f"get_fused_zone camera error (continuing): {e}")
    return zone

def _run_motor_command(direction):
    """Execute motor command in main thread - fast, non-blocking. Motors keep running until stop."""
    if direction == "forward":
        motors.forward()
        print("[MOTOR] forward command issued - GPIO forward")
    elif direction == "backward":
        motors.backward()
        print("[MOTOR] backward command issued - GPIO backward")
    elif direction == "left":
        motors.left()
        print("[MOTOR] left command issued - GPIO left")
    elif direction == "right":
        motors.right()
        print("[MOTOR] right command issued - GPIO right")

@app.route('/move/<direction>')
def move(direction):
    global exploration_stop_requested
    from flask import request
    if not motors:
        print("[MOTOR] move rejected: Hardware not initialized")
        return jsonify({"status": "error", "message": "Hardware not initialized"})
    # Voice/UI: skip camera fusion to avoid blocking; ultrasonic only for safety
    use_camera = request.args.get("camera", "0") == "1"
    if get_critical_stop() and direction != "stop":
        motors.stop()
        print("[MOTOR] move blocked: critical_stop flag set")
        return jsonify({"status": "blocked", "action": direction, "reason": "critical_zone"})
    if direction == "stop":
        exploration_stop_requested = True
        set_robot_state(RobotState.STOPPED)
        motors.stop()
        print("[MOTOR] stop command issued - GPIO LOW")
        return jsonify({"status": "success", "action": direction})
    zone = get_fused_zone(use_camera=use_camera)
    if zone == "critical":
        motors.stop()
        print(f"[MOTOR] move blocked: zone=critical (ultrasonic < {CRITICAL_CM}cm)")
        return jsonify({"status": "blocked", "action": direction, "reason": "critical_zone"})
    if zone == "warning":
        motors.set_speed(55)
    else:
        motors.set_speed(85)
    set_robot_state(RobotState.MOVING)
    exploration_stop_requested = False
    _run_motor_command(direction)
    return jsonify({"status": "success", "action": direction})

@app.route('/sensors')
def get_sensors():
    if not sensors: return jsonify({"status": "error", "message": "Hardware not initialized"})
    return jsonify(sensors.get_all_distances())

# --- Vision request detection (backend decides; no regex on transcript) ---
def is_vision_request(text):
    if not text:
        return False
    t = text.lower().strip()
    # "see" + something about viewing / objects / person / camera / ability
    if "see" in t and any(w in t for w in ("object", "person", "people", "thing", "camera", "view", "scene", "room", "ability", "anything", "something", "anybody", "me")):
        return True
    if "what do you see" in t or "what are you seeing" in t or "describe the" in t:
        return True
    if re.search(r"can\s+(you|u)\s+see", t) or re.search(r"do\s+you\s+see", t) or "are you able to see" in t or "ability to see" in t:
        return True
    return False

def edge_recovery():
    """On table edge: stop, reverse slightly, turn away from edge. Clears EDGE_DETECTED."""
    if not motors: return
    set_robot_state(RobotState.AVOIDING)
    motors.stop()
    time.sleep(0.1)
    motors.set_speed(60)
    motors.backward_for(0.5)
    motors.pivot_left_for(EXPLORE_TURN_SEC)
    set_critical_stop(False)
    set_robot_state(RobotState.IDLE)

def get_vision_reply():
    """Vision: use cached local description if fresh, else run local detection on current frame (no API)."""
    cached = get_cached_vision_description()
    if cached is not None:
        return "Let me take a look. " + cached
    frame = None
    if global_camera:
        for _ in range(5):
            b64 = global_camera.get_base64_frame()
            if b64:
                try:
                    img_bytes = base64.b64decode(b64)
                    frame = cv2.imdecode(np.frombuffer(img_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if frame is not None:
                        break
                except Exception:
                    pass
            time.sleep(0.4)
    if frame is None:
        frame = capture_frame_pi()
    if frame is None:
        return "I cannot access my camera right now. Make sure the Pi camera is connected and enabled in raspi-config."
    try:
        detections = local_detect_objects(frame)
        desc = local_scene_description(detections)
        return "Let me take a look. " + desc
    except Exception as e:
        print(f"Vision Error: {e}")
        return "I had trouble analyzing the image."


def _run_exploration_360():
    """
    360° EXPLORATION MODE ("explore the room"):
    - Slow 360° scan in place, build spatial map (angle -> distance)
    - Find sector with MAXIMUM free space
    - Move toward that direction (not blindly left)
    - On obstacle: stop, rescan, recalculate best direction
    - Edge recovery: stop, reverse, turn away
    Returns (objects_set, descriptions_list).
    """
    global exploration_stop_requested
    exploration_stop_requested = False
    set_robot_state(RobotState.EXPLORING)

    all_objects = set()
    descriptions = []

    if not motors or not sensors:
        scan_results = []
        if global_camera:
            frame = get_camera_frame_safe(global_camera)
            if frame is None:
                frame = capture_frame_pi()
            if frame is not None:
                try:
                    detections = local_detect_objects(frame)
                    desc = local_scene_description(detections)
                    spoken = vision_to_spoken(desc)
                    scan_results.append((0, SAFE_CM, spoken))
                    if detections:
                        for name, pos in detections:
                            all_objects.add(name)
                            descriptions.append(f"{name} on the {pos}")
                except Exception:
                    scan_results.append((0, SAFE_CM, "The area looks clear."))
        set_robot_state(RobotState.IDLE)
        return all_objects, descriptions, scan_results

    EXPLORE_SCAN_STEPS = 12        # 12 steps x 30° = full 360°
    EXPLORE_SCAN_TURN = 0.55       # seconds per 30° step (slow rotation)
    EXPLORE_MOVE_TIME = 1.5

    def read_dists():
        try:
            return sensors.get_all_distances()
        except Exception:
            return {"front": -1, "left": -1, "right": -1}

    def obstacle_near(d):
        """True when any sensor reads < 25cm, or when front sensors fail (conservative)."""
        front = d.get("front", -1)
        left = d.get("left", -1)
        right = d.get("right", -1)
        if front >= 0 and front < EXPLORE_OBSTACLE_CM:
            return True
        if left >= 0 and left < EXPLORE_OBSTACLE_CM:
            return True
        if right >= 0 and right < EXPLORE_OBSTACLE_CM:
            return True
        if front < 0 and left < 0 and right < 0:
            return True  # All sensors failed - assume obstacle, stop
        return False

    def turn_toward_more_space(d):
        """Stop, back up, then turn toward left or right (whichever has more space)."""
        motors.stop()
        time.sleep(0.2)
        motors.backward_for(0.4)
        time.sleep(0.5)  # Wait for backward to complete
        left = d.get("left", -1)
        right = d.get("right", -1)
        print(f"[EXPLORE] Turning toward more space: left={left}cm, right={right}cm")
        if left >= 0 and right >= 0:
            if left >= right:
                motors.pivot_left_for(EXPLORE_TURN_SEC)
                time.sleep(EXPLORE_TURN_SEC + 0.2)
            else:
                motors.pivot_right_for(EXPLORE_TURN_SEC)
                time.sleep(EXPLORE_TURN_SEC + 0.2)
        elif left >= 0:
            motors.pivot_left_for(EXPLORE_TURN_SEC)
            time.sleep(EXPLORE_TURN_SEC + 0.2)
        elif right >= 0:
            motors.pivot_right_for(EXPLORE_TURN_SEC)
            time.sleep(EXPLORE_TURN_SEC + 0.2)
        else:
            motors.pivot_right_for(EXPLORE_TURN_SEC)
            time.sleep(EXPLORE_TURN_SEC + 0.2)
        motors.stop()

    def best_direction_from_map(spatial_map):
        if not spatial_map:
            return 0
        best_angle = max(spatial_map, key=lambda a: spatial_map[a])
        return best_angle

    def capture_frame_for_explore():
        frame = None
        try:
            frame = get_camera_frame_safe(global_camera)
            if frame is None:
                frame = capture_frame_pi()
        except Exception as e:
            print(f"Explore camera capture error: {e}")
        return frame

    # TRUE 360° SCAN: at each step, pivot 30°, wait for stabilization, capture frame, run object detection, store results
    spatial_map = {}
    scan_results = []   # [(angle, dist, spoken_desc), ...]
    current_angle = 0
    motors.set_speed(60)

    print(f"[EXPLORE] Starting 360° scan: {EXPLORE_SCAN_STEPS} steps")

    for step in range(EXPLORE_SCAN_STEPS):
        if exploration_stop_requested:
            motors.stop()
            break
        
        # Read sensors BEFORE pivoting
        d = read_dists()
        if obstacle_near(d):
            motors.stop()
            print(f"[EXPLORE] Obstacle detected at step {step}, stopping scan")
            turn_toward_more_space(d)
            break
        
        dist = d.get("front", -1)
        if dist < 0:
            dist = max(d.get("left", -1), d.get("right", -1))
        if dist < 0:
            dist = SAFE_CM
        spatial_map[current_angle] = dist

        # CRITICAL: Wait for robot to stabilize BEFORE capturing frame
        # First, ensure motors are stopped
        motors.stop()
        time.sleep(0.2)  # Wait for motors to fully stop
        
        # Now capture frame + local object detection
        spoken_desc = "The area looks clear."
        print(f"[EXPLORE] Step {step+1}/{EXPLORE_SCAN_STEPS} at angle {current_angle:.0f}° - capturing frame...")
        frame = capture_frame_for_explore()
        
        if frame is not None:
            try:
                print(f"[EXPLORE] Running object detection on frame (size: {frame.shape})...")
                detections = local_detect_objects(frame)
                print(f"[EXPLORE] Detected {len(detections)} objects: {detections}")
                
                spoken_desc = local_scene_description(detections)
                spoken_desc = vision_to_spoken(spoken_desc)
                
                if detections:
                    for name, pos in detections:
                        all_objects.add(name)
                        descriptions.append(f"{name} on the {pos}")
                    print(f"[EXPLORE] Objects collected so far: {sorted(all_objects)}")
                else:
                    print(f"[EXPLORE] No objects detected at angle {current_angle:.0f}°")
            except Exception as e:
                print(f"[EXPLORE] Vision error at step {step}: {e}")
                import traceback
                traceback.print_exc()
        else:
            print(f"[EXPLORE] Failed to capture frame at step {step}")
        
        scan_results.append((current_angle, dist, spoken_desc))
        print(f"[EXPLORE] Step {step+1} complete: dist={dist:.0f}cm, desc='{spoken_desc[:50]}...'")

        # Pivot to next step (30°) - ONLY if not last step
        if step < EXPLORE_SCAN_STEPS - 1:
            print(f"[EXPLORE] Pivoting to next position...")
            motors.pivot_right_for(EXPLORE_SCAN_TURN)
            # CRITICAL: Wait for pivot to complete + stabilization time
            time.sleep(EXPLORE_SCAN_TURN + 0.3)  # Wait for pivot duration + extra stabilization
            current_angle += 360 / EXPLORE_SCAN_STEPS
            print(f"[EXPLORE] Pivot complete, now at angle {current_angle:.0f}°")
        else:
            print(f"[EXPLORE] Scan complete! Total objects detected: {len(all_objects)}")

    motors.stop()

    # Turn toward best direction (path with most space)
    motors.stop()
    time.sleep(0.2)
    best_angle = best_direction_from_map(spatial_map)
    print(f"[EXPLORE] Best direction: {best_angle:.0f}°")
    turn_amount = best_angle * (EXPLORE_TURN_SEC / 90)
    if turn_amount > 0:
        motors.pivot_right_for(min(turn_amount, EXPLORE_TURN_SEC * 1.5))
        time.sleep(min(turn_amount, EXPLORE_TURN_SEC * 1.5) + 0.3)
    elif turn_amount < 0:
        motors.pivot_left_for(min(-turn_amount, EXPLORE_TURN_SEC * 1.5))
        time.sleep(min(-turn_amount, EXPLORE_TURN_SEC * 1.5) + 0.3)
    motors.stop()

    # Move and avoid: when any sensor 15-20cm, stop and turn toward more space (left/right)
    for segment in range(EXPLORE_NUM_SEGMENTS):
        if exploration_stop_requested:
            break

        if get_robot_state() == RobotState.EDGE_DETECTED:
            edge_recovery()
            continue

        d = read_dists()
        if obstacle_near(d):
            turn_toward_more_space(d)
            if exploration_stop_requested:
                break
            continue

        motors.set_speed(70)
        start = time.time()
        motors.forward()
        while time.time() - start < EXPLORE_MOVE_TIME:
            if exploration_stop_requested or get_critical_stop():
                motors.stop()
                break
            if get_robot_state() == RobotState.EDGE_DETECTED:
                motors.stop()
                break
            d = read_dists()
            if obstacle_near(d):
                motors.stop()
                turn_toward_more_space(d)
                break
            time.sleep(0.03)
        motors.stop()

        if exploration_stop_requested:
            break
        
        # Wait for stabilization after stopping
        motors.stop()
        time.sleep(0.3)
        
        # Capture after each move segment; local detection
        print(f"[EXPLORE] Capturing frame after move segment {segment+1}...")
        frame = capture_frame_for_explore()
        if frame is not None:
            try:
                detections = local_detect_objects(frame)
                print(f"[EXPLORE] Segment {segment+1}: detected {len(detections)} objects")
                if detections:
                    for name, pos in detections:
                        descriptions.append(f"{name} on the {pos}")
                        all_objects.add(name)
                    print(f"[EXPLORE] Total objects so far: {sorted(all_objects)}")
            except Exception as e:
                print(f"[EXPLORE] Vision segment {segment} error: {e}")
                import traceback
                traceback.print_exc()
        else:
            print(f"[EXPLORE] Failed to capture frame after segment {segment+1}")

    set_robot_state(RobotState.IDLE)
    return all_objects, descriptions, scan_results


def _run_exploration():
    """
    Legacy explore-all: now delegates to 360° exploration for "explore the room".
    For other explore triggers, use 360° as well.
    """
    return _run_exploration_360()


def get_explore_all_reply():
    """
    High-level helper for /chat:
    - Runs explore-all routine
    - Builds a spoken summary from scan results (e.g. "I see a chair on the left", "The area looks clear")
    """
    try:
        objects_seen, descriptions, scan_results = _run_exploration()
    except Exception as e:
        print(f"Exploration error: {e}")
        return f"I tried to explore but ran into an issue: {e}. Please try again."
    if not scan_results and not objects_seen and not descriptions:
        return "I explored the area. The area looks clear."

    # Build spoken summary from scan_results (angle -> spoken_desc)
    parts = []
    seen = set()
    for angle, dist, spoken in scan_results:
        if spoken and spoken != "The area looks clear." and spoken not in seen:
            parts.append(spoken)
            seen.add(spoken)
    if parts:
        reply = "I explored the room. " + " ".join(parts[:4])
    elif objects_seen:
        obj_list = ", ".join(sorted(objects_seen)[:8])
        reply = f"I explored the area and I saw: {obj_list}."
    elif descriptions:
        last = descriptions[-1].strip() if descriptions else ""
        if last and len(last) > 5 and last.lower() not in ("clear", "empty", "nothing"):
            reply = f"I explored the area. I noticed: {last[:120]}."
        else:
            reply = "I explored the area. The area looks clear."
    else:
        reply = "I explored the area. The area looks clear."
    if "couldn't" in reply.lower() or "could not" in reply.lower() or "no description" in reply.lower():
        reply = "I explored the area. The area looks clear."
    return reply

# --- CHAT ENDPOINT (keeps API key server-side) ---
@app.route('/chat', methods=['POST'])
def chat():
    from flask import request
    data = request.get_json() or {}
    user_message = data.get('message', '').strip()
    if not user_message:
        return jsonify({"reply": "I didn't hear anything."})

    # Normalize text once
    text_lower = user_message.lower()

    # 1. Explore room / explore all: 360° scan, build spatial map, move toward max space
    if (
        "explore the room" in text_lower or
        "explore all" in text_lower or
        "explore everything" in text_lower or
        "explore your surroundings" in text_lower or
        ("explore" in text_lower and any(w in text_lower for w in ("room", "around", "area", "place", "surroundings")))
    ):
        reply = get_explore_all_reply()
        return jsonify({"reply": reply})

    # 2. Vision: see / objects / people (local only)
    if is_vision_request(user_message):
        reply = get_vision_reply()
        return jsonify({"reply": reply})
    
    # Optional Q&A via OpenRouter (with fallback model retry)
    if OPENROUTER_API_KEY:
        tried_models = []
        models_to_try = [CHAT_MODEL] + [m for m in FALLBACK_CHAT_MODELS if m != CHAT_MODEL]
        for model_try in models_to_try:
            tried_models.append(model_try)
            try:
                print(f"[CHAT] Sending to {model_try}: {user_message[:60]}")
                response = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": model_try,
                        "messages": [
                            {"role": "system", "content": "You are Sana, a friendly robot. Answer briefly in 1-2 sentences. Respond in the user's language."},
                            {"role": "user", "content": user_message}
                        ],
                        "max_tokens": 150,
                        "temperature": 0.7
                    },
                    timeout=12
                )
                print(f"[CHAT] OpenRouter response: {response.status_code}")
                if response.status_code == 200:
                    result = response.json()
                    if isinstance(result, dict) and result.get('choices'):
                        reply = result['choices'][0].get('message', {}).get('content', "").strip()
                        if reply:
                            print(f"[CHAT] Success ({model_try}): {reply[:80]}")
                            return jsonify({"reply": reply})
                else:
                    # Check for invalid model error and continue trying fallbacks
                    try:
                        err = response.json()
                        msg = err.get('error', {}).get('message', '')
                        print(f"[CHAT] API error ({model_try}): {msg}")
                        if 'not a valid model' in msg.lower():
                            continue  # try next model
                    except Exception:
                        print(f"[CHAT] Non-JSON error body: {response.text[:200]}")
                        continue
            except requests.exceptions.Timeout:
                print(f"[CHAT] Timeout with {model_try}")
                continue
            except Exception as e:
                print(f"[CHAT] Exception with {model_try}: {type(e).__name__}: {e}")
                continue
        # All models failed
        print(f"[CHAT] All attempted models failed: {tried_models}")
        return jsonify({"reply": "I couldn't reach the chat service right now. Please try again later."})
    return jsonify({"reply": "I'm not sure how to respond. You can ask me to explore the room or what I see."})

# --- CAMERA TEST ENDPOINT ---
@app.route('/train_faces')
def train_faces():
    """Train LBPH from face_data/<name>/*.jpg. Saves model in face_data/. Restart app to use new model."""
    msg = train_face_recognizer()
    return jsonify({"message": msg})

@app.route('/test_camera')
def test_camera():
    """Test endpoint to check camera status"""
    result = {
        "camera_initialized": global_camera is not None,
        "camera_mode": None,
        "frame_available": False,
        "frame_size": 0,
        "error": None
    }
    
    if global_camera:
        result["camera_mode"] = global_camera.mode
        try:
            frame = global_camera.get_base64_frame()
            if frame:
                result["frame_available"] = True
                result["frame_size"] = len(frame)
            else:
                result["error"] = "No frame captured yet"
        except Exception as e:
            result["error"] = str(e)
    else:
        result["error"] = "Camera not initialized"
    
    print(f"Camera test result: {result}")
    return jsonify(result)

# --- VISION ENDPOINT (100% local: OpenCV capture + local detection) ---
@app.route('/analyze_view')
def analyze_view():
    print("Vision endpoint called")
    if not global_camera:
        frame = capture_frame_pi()
        if frame is None:
            return jsonify({"message": "I cannot access my camera right now."})
    else:
        base64_image = global_camera.get_base64_frame()
        if not base64_image:
            frame = capture_frame_pi()
            if frame is None:
                return jsonify({"message": "The camera isn't capturing frames yet. Please wait a moment."})
        else:
            img_bytes = base64.b64decode(base64_image)
            frame = cv2.imdecode(np.frombuffer(img_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                frame = capture_frame_pi()
    if frame is None:
        return jsonify({"message": "I cannot access my camera right now."})
    try:
        detections = local_detect_objects(frame)
        description = local_scene_description(detections)
        return jsonify({"message": description})
    except Exception as e:
        print(f"Vision Error: {e}")
        return jsonify({"message": "I had trouble analyzing the image."})

# --- /detect (merged from object_detection_camera.py: same local vision, JSON key "result") ---
@app.route('/detect')
def detect():
    """Capture frame, run local detection, return JSON { result: "..." } or { error: "..." }."""
    if not global_camera:
        frame = capture_frame_pi()
    else:
        base64_image = global_camera.get_base64_frame()
        if base64_image:
            try:
                frame = cv2.imdecode(np.frombuffer(base64.b64decode(base64_image), dtype=np.uint8), cv2.IMREAD_COLOR)
            except Exception:
                frame = None
        else:
            frame = None
        if frame is None:
            frame = capture_frame_pi()
    if frame is None:
        return jsonify({"error": "Could not capture frame. Check camera on the Pi."})
    try:
        detections = local_detect_objects(frame)
        text = local_scene_description(detections)
        return jsonify({"result": text})
    except Exception as e:
        return jsonify({"error": str(e)})

# Removed `/detect_page` UI - detection is available via voice commands on the main page.

if __name__ == '__main__':
    init_hardware()
    try:
        app.run(host='0.0.0.0', port=5000, debug=False)
    finally:
        _local_vision_thread_running = False
        if face_engine is not None:
            face_engine._running = False
        if face_thread is not None and face_thread.is_alive():
            face_thread.join(timeout=2)
            print("Face recognition thread stopped")
        if safety_monitor:
            safety_monitor.stop()
            print("SafetyMonitor stopped")
        if motors:
            motors.cleanup()
        if global_camera:
            global_camera.stop()
            print("Camera stopped")