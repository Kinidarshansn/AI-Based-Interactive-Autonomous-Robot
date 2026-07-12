import cv2
import os
import re
import time
import threading
import base64
import requests
import subprocess
import numpy as np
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
CRITICAL_CM = 15.0    # Immediate stop - no movement allowed
WARNING_CM = 35.0     # Slow down - reduced speed only
SAFE_CM = 80.0        # Normal speed allowed
# Camera depth proxy: bbox area threshold for "close" (pixels^2)
CAM_CLOSE_AREA = 25000   # Large object in center = close
CAM_WARN_AREA = 12000    # Medium object = warning

# --- ROBOT STATE MACHINE ---
from enum import Enum
class RobotState(Enum):
    IDLE = "idle"
    MOVING = "moving"
    AVOIDING = "avoiding"
    EDGE_DETECTED = "edge_detected"
    EXPLORING = "exploring"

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

# --- API CONFIGURATION ---
OPENROUTER_API_KEY = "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"
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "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")
# We use GPT-4o-mini for vision as it is fast and supports images
VISION_MODEL = "openai/gpt-4o-mini"
PI_CAM_WIDTH, PI_CAM_HEIGHT = 640, 480

# --- Pi camera object detection (on-demand; same logic as object_detection_camera.py) ---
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
    return None

def detect_objects_from_image(image_bgr, prompt=None):
    """
    Send image to vision API; return text description of objects/people.
    If prompt is provided, it overrides the default question so we can
    specialize for explore-all (cupboards, bed, etc.).
    """
    _, buf = cv2.imencode(".jpg", image_bgr)
    b64 = base64.b64encode(buf).decode("utf-8")
    text_prompt = prompt or (
        "You are a robot describing a real room. "
        "List all clearly visible objects, especially big furniture like beds, cupboards, wardrobes, tables, chairs, and sofas, "
        "and any electronics or notable items on the floor or bed. "
        "Answer in one short paragraph."
    )
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": VISION_MODEL,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": text_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                ]
            }]
        },
        timeout=30
    )
    data = response.json()
    return data.get("choices", [{}])[0].get("message", {}).get("content", "Could not get description.")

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
EXPLORE_NUM_SEGMENTS = 10          # how many waypoints to visit
EXPLORE_MOVE_SEC_PER_SEGMENT = 2.0 # forward time per segment (short for safety)
EXPLORE_TURN_SEC = 0.9             # duration of a ~90Â° pivot turn
EXPLORE_DANGER_CM = 20.0           # <20 cm: hard stop / back away
EXPLORE_CAUTION_MIN_CM = 15.0      # 15â€“30 cm: steer away instead of straight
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
        """Capture a single frame using rpicam-still or libcamera-still"""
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
        return None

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
        last_camera_check = 0
        cam_check_interval = 0.15
        while self.running:
            try:
                now = time.time()
                critical_detected = False
                edge_detected = False

                if self.sensors and self.sensors.enabled:
                    dists = self.sensors.get_all_distances()
                    for k, v in dists.items():
                        if v >= 0 and v < CRITICAL_CM:
                            critical_detected = True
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
                else:
                    set_critical_stop(False)
            except Exception as e:
                print(f"SafetyMonitor error: {e}")
            time.sleep(self.poll_interval)

# Initialize Globals
global_camera = None
motors = None
sensors = None
safety_monitor = None

def init_hardware():
    global motors, sensors, global_camera, safety_monitor
    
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
    
    print("Hardware initialization complete")

# ==========================================
# 3. HTML / JS INTERFACE (Updated)
# ==========================================

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Sana Ã¢â‚¬â€œ Voice Companion</title>
  <title>Sana - Voice Companion</title>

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
    // Anything that should trigger Piâ€‘cam vision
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
      robot.classList.remove("state-idle", "state-intro", "state-listening", "state-speaking", "state-sleeping", "state-waking");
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
      if (!synth) { if (onEnd) onEnd(); return; }
      
      // Stop listening while robot speaks
      stopListening(); 
      isRobotSpeaking = true;

      if (synth.speaking) synth.cancel();
      
      // Start lip-sync IMMEDIATELY (onstart is unreliable in many browsers)
      setState("speaking");
      startMouthSync();
      
      const utt = new SpeechSynthesisUtterance(text);
      
      utt.onend = function() { 
          isRobotSpeaking = false;
          stopMouthSync(); 
          setState("idle");
          startIdleTimer();
          onEnd && onEnd(); 
          setTimeout(startListening, 100); 
      };
      
      utt.onerror = function(e) { 
          console.error("Speech error", e); 
          isRobotSpeaking = false;
          stopMouthSync();
          setState("idle");
          startIdleTimer();
          onEnd && onEnd(); 
          setTimeout(startListening, 100);
      };
      
      synth.speak(utt);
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

                // 1. Movement
                if (transcript.includes("move forward") || transcript.includes("go forward")) {
                    speakText("Moving forward.");
                    sendCommand("forward");
                    return;
                } else if (transcript.includes("move back") || transcript.includes("go back")) {
                    speakText("Backing up.");
                    sendCommand("backward");
                    return;
                } else if (transcript.includes("stop")) {
                    speakText("Stopping.");
                    sendCommand("stop");
                    return;
                }

                // 2. Intro
                if (INTRO_PHRASE_REGEX.test(transcript)) {
                    performIntro();
                    return;
                }

                // 3. All other replies (vision + chat): backend decides via /chat
                try {
                    const response = await fetch('/chat', {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ message: transcript })
                    });
                    const data = await response.json();
                    const aiText = data.reply || "I didn't catch that.";
                    speakText(aiText);
                } catch (err) {
                    speakText("Connection error.");
                }
            };
        }
    }

    startBtn.addEventListener("click", () => {
        startOverlay.style.display = "none";
        if(synth) { synth.cancel(); }
        initSystem();
        startListening();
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
        if not self.enabled: return
        if self._check_critical_and_stop(): return
        self.motor_left.forward(self.speed)
        self.motor_right.forward(self.speed)
    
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

class UltrasonicSystem:
    def __init__(self):
        try:
            # gpiozero DistanceSensor(echo, trigger)
            self.sensor_front_left = DistanceSensor(echo=ECHO_FRONT_LEFT, trigger=TRIG_FRONT_LEFT, max_distance=4)
            self.sensor_front_right = DistanceSensor(echo=ECHO_FRONT_RIGHT, trigger=TRIG_FRONT_RIGHT, max_distance=4)
            self.sensor_back = DistanceSensor(echo=ECHO_BACK, trigger=TRIG_BACK, max_distance=4)
            self.enabled = True
            print("Ultrasonic sensors initialized (Front Left, Front Right, Back)")
        except Exception as e:
            print(f"Sensor initialization failed: {e}")
            self.enabled = False
            raise

    def get_distance(self, sensor_name):
        if not self.enabled: return -1
        try:
            if sensor_name == "front_left":
                return round(self.sensor_front_left.distance * 100, 2)  # meters to cm
            elif sensor_name == "front_right":
                return round(self.sensor_front_right.distance * 100, 2)
            elif sensor_name == "back":
                return round(self.sensor_back.distance * 100, 2)
            elif sensor_name == "front":
                fl = self.get_distance("front_left")
                fr = self.get_distance("front_right")
                if fl < 0 and fr < 0: return -1
                if fl < 0: return fr
                if fr < 0: return fl
                return min(fl, fr)
            elif sensor_name == "left":
                return self.get_distance("front_left")
            elif sensor_name == "right":
                return self.get_distance("front_right")
            else:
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

def gen(camera):
    while True:
        frame = camera.get_frame()
        if frame: yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame + b'\r\n\r\n')
        else: time.sleep(0.1)

@app.route('/video_feed')
def video_feed():
    if not global_camera: return "Camera not ready"
    return Response(gen(global_camera), mimetype='multipart/x-mixed-replace; boundary=frame')

def get_fused_zone():
    """Sensor fusion: ultrasonic + camera. Returns 'critical', 'warning', 'safe', or 'clear'."""
    zone = "clear"
    if sensors and sensors.enabled:
        dists = sensors.get_all_distances()
        for v in dists.values():
            if v < 0:
                continue
            if v < CRITICAL_CM:
                return "critical"
            if v < WARNING_CM and zone != "critical":
                zone = "warning"
            elif v < SAFE_CM and zone == "clear":
                zone = "safe"
    if global_camera:
        frame = get_camera_frame_safe(global_camera)
        if frame is not None:
            cam_zone, _ = camera_depth_approximation(frame)
            if cam_zone == "critical":
                return "critical"
            if cam_zone == "warning" and zone == "clear":
                zone = "warning"
            elif cam_zone == "safe" and zone == "clear":
                zone = "safe"
    return zone

@app.route('/move/<direction>')
def move(direction):
    global exploration_stop_requested
    if not motors: return jsonify({"status": "error", "message": "Hardware not initialized"})
    if get_critical_stop() and direction != "stop":
        motors.stop()
        return jsonify({"status": "blocked", "action": direction, "reason": "critical_zone"})
    if direction == "stop":
        exploration_stop_requested = True
        set_robot_state(RobotState.IDLE)
        motors.stop()
        return jsonify({"status": "success", "action": direction})
    zone = get_fused_zone()
    if zone == "critical":
        motors.stop()
        return jsonify({"status": "blocked", "action": direction, "reason": "critical_zone"})
    if zone == "warning":
        motors.set_speed(55)   # reduced but still responsive in caution
    else:
        motors.set_speed(85)   # normal full speed in clear space
    set_robot_state(RobotState.MOVING)
    exploration_stop_requested = False
    if direction == "forward":
        motors.forward()
    elif direction == "backward":
        motors.backward()
    elif direction == "left":
        motors.left()
    elif direction == "right":
        motors.right()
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
    """Get a frame from Pi camera (use existing stream if running, else on-demand capture) + vision API."""
    frame = None
    # 1) If Sana already has the camera streaming (RpiCamCamera), use that frame. Retry a few times for first frame.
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
    # 2) If no stream or no frame yet, capture on-demand (rpicam-still). Only works when camera is not already in use.
    if frame is None and global_camera is None:
        frame = capture_frame_pi()
    if frame is None:
        return "I cannot access my camera right now. Make sure the Pi camera is connected and enabled in raspi-config."
    try:
        # General vision: ask for a friendly short description of the view.
        desc = detect_objects_from_image(frame)
        return "Let me take a look. " + desc
    except Exception as e:
        print(f"Vision Error: {e}")
        return "I had trouble analyzing the image."


def _run_exploration_360():
    """
    360Â° EXPLORATION MODE ("explore the room"):
    - Slow 360Â° scan in place, build spatial map (angle -> distance)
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
        if global_camera:
            frame = get_camera_frame_safe(global_camera)
            if frame is None:
                frame = capture_frame_pi()
            if frame is not None:
                try:
                    desc = detect_objects_from_image(frame, (
                        "List every visible object. Output: comma-separated names."
                    ))
                    descriptions.append(desc)
                    for part in re.split(r"[,;.\n]", desc):
                        n = part.strip()
                        if len(n) > 2: all_objects.add(n)
                except Exception: pass
        set_robot_state(RobotState.IDLE)
        return all_objects, descriptions

    EXPLORE_SCAN_STEPS = 12
    EXPLORE_SCAN_TURN = 0.35
    EXPLORE_MOVE_TIME = 1.5

    def read_dists():
        try:
            return sensors.get_all_distances()
        except Exception:
            return {"front": -1, "left": -1, "right": -1}

    def any_critical(d):
        for v in d.values():
            if v >= 0 and v < CRITICAL_CM:
                return True
        return False

    def best_direction_from_map(spatial_map):
        if not spatial_map:
            return 0
        best_angle = max(spatial_map, key=lambda a: spatial_map[a])
        return best_angle

    def capture_and_collect():
        frame = get_camera_frame_safe(global_camera)
        if frame is None and global_camera is None:
            frame = capture_frame_pi()
        if frame is None: return
        try:
            desc = detect_objects_from_image(frame, (
                "List EVERY object you see. Output: comma-separated names."
            ))
            descriptions.append(desc)
            for part in re.split(r"[,;.\n]", desc):
                n = part.strip()
                if len(n) > 2: all_objects.add(n)
        except Exception as e:
            print(f"Explore vision error: {e}")

    for segment in range(EXPLORE_NUM_SEGMENTS):
        if exploration_stop_requested:
            break

        if get_robot_state() == RobotState.EDGE_DETECTED:
            edge_recovery()
            continue

        if any_critical(read_dists()):
            motors.stop()
            motors.backward_for(0.4)
            if exploration_stop_requested:
                break

        spatial_map = {}
        current_angle = 0
        motors.set_speed(65)

        for step in range(EXPLORE_SCAN_STEPS):
            if exploration_stop_requested:
                break
            d = read_dists()
            front = d.get("front", -1)
            left = d.get("left", -1)
            right = d.get("right", -1)
            if any_critical(d):
                motors.stop()
                break
            dist = front if front >= 0 else max(left, right)
            if dist < 0:
                dist = SAFE_CM
            spatial_map[current_angle] = dist
            motors.pivot_right_for(EXPLORE_SCAN_TURN)
            current_angle += 360 / EXPLORE_SCAN_STEPS

        motors.stop()
        if exploration_stop_requested:
            break

        best_angle = best_direction_from_map(spatial_map)
        turn_amount = best_angle * (EXPLORE_TURN_SEC / 90)
        if turn_amount > 0:
            motors.pivot_right_for(min(turn_amount, EXPLORE_TURN_SEC * 1.5))
        elif turn_amount < 0:
            motors.pivot_left_for(min(-turn_amount, EXPLORE_TURN_SEC * 1.5))

        if exploration_stop_requested:
            break

        d = read_dists()
        if any_critical(d):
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
            if any_critical(d):
                motors.stop()
                break
            time.sleep(0.03)
        motors.stop()

        if exploration_stop_requested:
            break
        capture_and_collect()

    set_robot_state(RobotState.IDLE)
    return all_objects, descriptions


def _run_exploration():
    """
    Legacy explore-all: now delegates to 360Â° exploration for "explore the room".
    For other explore triggers, use 360Â° as well.
    """
    return _run_exploration_360()


def get_explore_all_reply():
    """
    High-level helper for /chat:
    - Runs explore-all routine
    - Builds a friendly, short summary of what Sana saw.
    """
    objects_seen, descriptions = _run_exploration()
    if not objects_seen and not descriptions:
        return "I tried to explore, but I couldn't clearly see or sense anything around me."

    # Build a concise list of objects
    obj_list = ", ".join(sorted(objects_seen)) if objects_seen else "various items"
    summary = f"I explored the area and I saw: {obj_list}."
    if descriptions:
        # Add a little extra context from the last detailed description
        last = descriptions[-1].strip()
        if last:
            summary += " In my last view I noticed: " + last[:150].strip()
    return summary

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

    # 1. Explore room / explore all: 360Â° scan, build spatial map, move toward max space
    if (
        "explore the room" in text_lower or
        "explore all" in text_lower or
        "explore everything" in text_lower or
        "explore your surroundings" in text_lower or
        ("explore" in text_lower and any(w in text_lower for w in ("room", "around", "area", "place", "surroundings")))
    ):
        reply = get_explore_all_reply()
        return jsonify({"reply": reply})

    # 2. Vision: see / objects / people in front right now
    if is_vision_request(user_message):
        reply = get_vision_reply()
        return jsonify({"reply": reply})
    
    try:
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": "openai/gpt-3.5-turbo",
                "messages": [
                    {"role": "system", "content": "You are Sana, a friendly robot companion. Keep answers short (1-2 sentences)."},
                    {"role": "user", "content": user_message}
                ],
                "max_tokens": 100
            }
        )
        result = response.json()
        reply = result.get('choices', [{}])[0].get('message', {}).get('content', "I'm not sure how to respond.")
        return jsonify({"reply": reply})
    except Exception as e:
        print(f"Chat Error: {e}")
        return jsonify({"reply": "I had trouble thinking of a response."})

# --- CAMERA TEST ENDPOINT ---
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

# --- VISION ENDPOINT ---
@app.route('/analyze_view')
def analyze_view():
    print("Vision endpoint called")
    
    if not global_camera:
        print("ERROR: global_camera is None")
        return jsonify({"message": "I cannot access my camera right now."})
    
    print("Camera object exists, attempting to capture frame...")
    
    # 1. Capture base64 frame
    base64_image = global_camera.get_base64_frame()
    if not base64_image:
        print("ERROR: get_base64_frame() returned None")
        print("ERROR: get_base64_frame() returned None. Camera might be initializing.")
        return jsonify({"message": "The camera isn't capturing frames yet. Please wait a moment."})

    print(f"Frame captured successfully, size: {len(base64_image)} bytes")

    # 2. Send to OpenRouter (Vision Model)
    try:
        print("Sending to OpenRouter vision API...")
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": VISION_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "What do you see in this image? Describe it briefly in 1-2 sentences."},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}}
                        ]
                    }
                ]
            }
        )
        data = response.json()
        description = data['choices'][0]['message']['content']
        print(f"Vision response: {description}")
        return jsonify({"message": description})
    except Exception as e:
        print(f"Vision Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"message": "I had trouble analyzing the image."})

if __name__ == '__main__':
    init_hardware()
    try:
        app.run(host='0.0.0.0', port=5000, debug=False)
    finally:
        if safety_monitor:
            safety_monitor.stop()
            print("SafetyMonitor stopped")
        if motors:
            motors.cleanup()
        if global_camera:
            global_camera.stop()
            print("Camera stopped")#2