"""
robot_explorer.py

Raspberry Pi 5 Robot Exploration Program
- Uses Picamera2 for continuous video capture
- L298N via gpiozero Motor for two DC motors
- HC-SR04 via gpiozero DistanceSensor for obstacle sensing
- OpenRouter vision API using model: google/gemma-3-12b-it:free
- espeak for TTS

Behavior (triggered by calling `start_exploration()` or voice command "explore all"):
1. Start Picamera2 continuous stream
2. Rotate slowly 360 degrees, sampling ultrasonic every 20 degrees
   and capturing frames at 0, 90, 180, 270 degrees
3. Determine direction with maximum free space and rotate to it
4. Send the 4 frames together to OpenRouter vision model and speak short reply
5. Move forward while monitoring ultrasonic; on obstacle (<25cm): stop, rotate 90deg, rescan

Usage:
- Configure GPIO pin numbers in CONFIG section
- Set OPENROUTER_API_KEY environment variable or fill in the value
- Run on Raspberry Pi OS with required packages installed

Notes:
- This script is written to be clear and production-ready; adjust timing calibration
  constants for your robot's motors and surface.

"""

import os
import io
import time
import base64
import json
import threading
import logging
import traceback
import requests
import subprocess
from typing import List, Tuple, Optional

# Try imports that may not be available on desktop
try:
    from picamera2 import Picamera2
    PICAMERA2_AVAILABLE = True
except Exception:
    PICAMERA2_AVAILABLE = False

try:
    import cv2
    CV2_AVAILABLE = True
except Exception:
    CV2_AVAILABLE = False

# gpiozero provides high-level motor and distance sensor wrappers
try:
    from gpiozero import Motor, DistanceSensor
    GPIOZERO_AVAILABLE = True
except Exception:
    GPIOZERO_AVAILABLE = False

# ---------------------- CONFIG ----------------------
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "YOUR_OPENROUTER_API_KEY_HERE")
OPENROUTER_VISION_API = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "google/gemma-3-12b-it:free"

# Motor pins (BCM) for L298N: adjust to your wiring
LEFT_IN1 = 17
LEFT_IN2 = 27
LEFT_EN = 24
RIGHT_IN3 = 22
RIGHT_IN4 = 23
RIGHT_EN = 25

# HC-SR04 pins (BCM)
TRIG_PIN = 5
ECHO_PIN = 6

# Camera capture size and frame resize width
CAPTURE_WIDTH = 1280
CAPTURE_HEIGHT = 720
FRAME_SEND_WIDTH = 512

# Exploration timing calibration (tweak for your robot)
ROTATE_360_SEC = 8.0        # seconds required to perform a full 360-degree rotation (calibrate)
STEPS_PER_360 = 18         # 360 / 18 = 20 degree steps
STEP_ROTATE_SEC = ROTATE_360_SEC / STEPS_PER_360

# Movement settings
FORWARD_SPEED = 0.85       # 0.0 - 1.0 (gpiozero scale)
ROTATE_SPEED = 0.75
OBSTACLE_STOP_CM = 25.0
API_MIN_INTERVAL = 5.0      # seconds between vision API calls

# Logging
logging.basicConfig(level=logging.INFO, format='[%(levelname)s] %(message)s')
logger = logging.getLogger("robot_explorer")

# ---------------------- UTIL ----------------------

def encode_frame_to_base64_jpeg(frame) -> Optional[str]:
    """Resize (keeping aspect) to FRAME_SEND_WIDTH, encode to JPEG and base64."""
    try:
        if not CV2_AVAILABLE:
            logger.error("cv2 not available; cannot process frames")
            return None
        h, w = frame.shape[:2]
        if w != FRAME_SEND_WIDTH:
            new_h = int(FRAME_SEND_WIDTH * (h / w))
            frame = cv2.resize(frame, (FRAME_SEND_WIDTH, new_h), interpolation=cv2.INTER_AREA)
        # Encode to JPEG
        ret, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ret:
            logger.error("Failed to encode frame to JPEG")
            return None
        b64 = base64.b64encode(buf.tobytes()).decode('utf-8')
        return b64
    except Exception:
        logger.exception("Error encoding frame")
        return None

# ---------------------- HARDWARE CLASSES ----------------------
class MotorController:
    """Wraps two gpiozero Motor objects to control differential drive.

    Provides simple methods: forward, backward, left (pivot), right (pivot), stop,
    forward_for(seconds) etc. Uses enable pins for PWM if wired.
    """
    def __init__(self, left_in1=LEFT_IN1, left_in2=LEFT_IN2, left_en=LEFT_EN,
                 right_in3=RIGHT_IN3, right_in4=RIGHT_IN4, right_en=RIGHT_EN):
        if not GPIOZERO_AVAILABLE:
            logger.warning("gpiozero not available; MotorController will be a stub")
            self.enabled = False
            return
        try:
            self.left = Motor(forward=left_in1, backward=left_in2, enable=left_en)
            self.right = Motor(forward=right_in3, backward=right_in4, enable=right_en)
            self.speed = FORWARD_SPEED
            self.enabled = True
            self.stop()
            logger.info("MotorController initialized")
        except Exception:
            logger.exception("Motor initialization failed")
            self.enabled = False

    def set_speed(self, percent: float):
        # percent either 0.0-1.0 or 0-100
        try:
            if percent > 1.5:  # assume percent given as 0-100
                percent = max(0.0, min(100.0, percent)) / 100.0
            else:
                percent = max(0.0, min(1.0, percent))
            self.speed = percent
            logger.debug(f"Motor speed set to {self.speed}")
        except Exception:
            logger.exception("set_speed failed")

    def forward(self):
        if not getattr(self, 'enabled', False): return
        self.left.forward(self.speed)
        self.right.forward(self.speed)

    def backward(self):
        if not getattr(self, 'enabled', False): return
        self.left.backward(self.speed)
        self.right.backward(self.speed)

    def left_pivot(self):
        if not getattr(self, 'enabled', False): return
        self.left.backward(self.speed)
        self.right.forward(self.speed)

    def right_pivot(self):
        if not getattr(self, 'enabled', False): return
        self.left.forward(self.speed)
        self.right.backward(self.speed)

    def stop(self):
        if not getattr(self, 'enabled', False): return
        try:
            self.left.stop()
            self.right.stop()
        except Exception:
            logger.exception("Motor stop failed")

    def forward_for(self, seconds: float):
        if not getattr(self, 'enabled', False): return
        self.forward()
        start = time.time()
        try:
            while time.time() - start < seconds:
                time.sleep(0.02)
        finally:
            self.stop()

    def backward_for(self, seconds: float):
        if not getattr(self, 'enabled', False): return
        self.backward()
        start = time.time()
        try:
            while time.time() - start < seconds:
                time.sleep(0.02)
        finally:
            self.stop()

    def pivot_right_for(self, seconds: float):
        if not getattr(self, 'enabled', False): return
        self.right_pivot()
        start = time.time()
        try:
            while time.time() - start < seconds:
                time.sleep(0.02)
        finally:
            self.stop()

    def pivot_left_for(self, seconds: float):
        if not getattr(self, 'enabled', False): return
        self.left_pivot()
        start = time.time()
        try:
            while time.time() - start < seconds:
                time.sleep(0.02)
        finally:
            self.stop()

    def cleanup(self):
        try:
            self.stop()
        except Exception:
            pass


class UltrasonicSensor:
    """Simple wrapper for HC-SR04 via gpiozero DistanceSensor."""
    def __init__(self, trigger=TRIG_PIN, echo=ECHO_PIN):
        if not GPIOZERO_AVAILABLE:
            logger.warning("gpiozero not available; UltrasonicSensor will be a stub")
            self.enabled = False
            return
        try:
            self.sensor = DistanceSensor(echo=echo, trigger=trigger, max_distance=4)
            self.enabled = True
            logger.info("UltrasonicSensor initialized")
        except Exception:
            logger.exception("Ultrasonic sensor init failed")
            self.enabled = False

    def get_distance_cm(self) -> float:
        if not getattr(self, 'enabled', False):
            return -1.0
        try:
            # DistanceSensor.distance gives meters
            d = self.sensor.distance
            if d is None:
                return -1.0
            return round(d * 100.0, 2)
        except Exception:
            logger.exception("Error reading ultrasonic sensor")
            return -1.0

# ---------------------- VISION & VOICE ----------------------
class VisionAI:
    """Handles Picamera2 frame capture and OpenRouter vision API requests."""
    def __init__(self, model=OPENROUTER_MODEL, api_key=OPENROUTER_API_KEY, api_url=OPENROUTER_VISION_API):
        self.model = model
        self.api_key = api_key
        self.api_url = api_url
        self.last_api_time = 0.0
        if not PICAMERA2_AVAILABLE:
            logger.warning("Picamera2 not available; VisionAI will be limited to offline frames if provided")
            self.picam = None
        else:
            try:
                self.picam = Picamera2()
                config = self.picam.create_preview_configuration({'format':'RGB888','size':(CAPTURE_WIDTH, CAPTURE_HEIGHT)})
                self.picam.configure(config)
                self.picam.start()
                logger.info("Picamera2 started")
            except Exception:
                logger.exception("Picamera2 initialization failed")
                self.picam = None

    def capture_frame(self):
        """Capture a single RGB frame as a numpy array (BGR for cv2 conversion)."""
        try:
            if self.picam:
                arr = self.picam.capture_array()
                # Picamera2 returns RGB; convert to BGR for OpenCV
                if CV2_AVAILABLE:
                    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
                    return bgr
                return arr
            else:
                logger.error("Picamera2 not initialized; cannot capture frame")
                return None
        except Exception:
            logger.exception("capture_frame failed")
            return None

    def analyze_multiple_frames(self, frames_bgr: List, prompt: str) -> Tuple[bool, str]:
        """Send multiple base64-encoded JPEG frames in a single OpenRouter chat completion.

        frames_bgr: list of OpenCV BGR frames (numpy arrays)
        prompt: text prompt

        Returns (success, reply_text)
        """
        now = time.time()
        if now - self.last_api_time < API_MIN_INTERVAL:
            logger.info("Vision API call suppressed to respect rate limit")
            return False, "Rate limit"
        if not self.api_key or "YOUR_OPENROUTER_API_KEY_HERE" in self.api_key:
            logger.warning("OpenRouter API key not configured; skipping API call")
            return False, "No API key"

        images_payload = []
        for idx, f in enumerate(frames_bgr):
            b64 = encode_frame_to_base64_jpeg(f)
            if not b64:
                logger.warning(f"Frame {idx} encoding failed; skipping")
                continue
            images_payload.append({"type":"image","image":f"data:image/jpeg;base64,{b64}"})

        if not images_payload:
            logger.error("No frames available to send")
            return False, "No frames"

        # Build messages: one user entry with prompt text and appended images
        content = []
        content.append({"type":"text","text":prompt})
        content.extend(images_payload)

        payload = {
            "model": self.model,
            "messages": [
                {"role":"system","content":"You are a concise vision assistant. Keep reply to two short sentences."},
                {"role":"user","content": content}
            ],
            "max_tokens": 150
        }

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        try:
            logger.info("Sending multi-image vision request to OpenRouter...")
            resp = requests.post(self.api_url, headers=headers, json=payload, timeout=25)
            if resp.status_code != 200:
                logger.error(f"Vision API returned {resp.status_code}: {resp.text[:200]}")
                return False, f"API error {resp.status_code}"
            data = resp.json()
            reply = data.get('choices', [{}])[0].get('message', {}).get('content', '')
            # Truncate to two sentences if needed
            reply_text = str(reply).strip()
            parts = [p.strip() for p in reply_text.split('.') if p.strip()]
            if len(parts) > 2:
                reply_text = '. '.join(parts[:2]) + '.'
            self.last_api_time = time.time()
            logger.info(f"Vision API reply: {reply_text}")
            return True, reply_text
        except Exception:
            logger.exception("Vision API request failed")
            return False, "Vision API error"


class VoiceAssistant:
    """Simple wrapper to speak text using espeak. Optional ASR (speech_recognition) to listen.

    For reliability on Pi, we provide both TTS and optional speech recognition.
    """
    def __init__(self):
        pass

    def speak(self, text: str):
        try:
            # Use espeak; ensure installed on Pi
            subprocess.run(["espeak", text], check=False, timeout=8)
        except Exception:
            logger.exception("espeak failed")

    def listen_for_keyword(self, keyword: str, timeout: float = 30.0) -> bool:
        """Optional: listen from microphone for the keyword using `speech_recognition` if available.
        If speech_recognition not installed, returns False.
        """
        try:
            import speech_recognition as sr
        except Exception:
            logger.warning("speech_recognition not installed; listen_for_keyword disabled")
            return False
        r = sr.Recognizer()
        mic = None
        try:
            mic = sr.Microphone()
            with mic as source:
                r.adjust_for_ambient_noise(source, duration=0.5)
                logger.info("Listening for keyword...")
                audio = r.listen(source, timeout=timeout)
            try:
                text = r.recognize_google(audio).lower()
                logger.info(f"Heard: {text}")
                return keyword.lower() in text
            except Exception:
                logger.exception("ASR failed")
                return False
        except Exception:
            logger.exception("Microphone listen failed")
            return False

# ---------------------- ROBOT CONTROLLER ----------------------
class RobotController:
    def __init__(self):
        self.motors = MotorController()
        self.sensor = UltrasonicSensor()
        self.vision = VisionAI()
        self.voice = VoiceAssistant()

        self.exploring = False
        self._stop_event = threading.Event()
        self._movement_thread = None
        self._vision_thread = None

    def cleanup(self):
        logger.info("Cleaning up robot...")
        try:
            if self.motors:
                self.motors.cleanup()
        except Exception:
            logger.exception("Motor cleanup failed")

    # --- exploration routine ---
    def start_exploration(self):
        if self.exploring:
            logger.info("Already exploring")
            return
        self.exploring = True
        self._stop_event.clear()
        t = threading.Thread(target=self._explore_main_thread, daemon=True)
        t.start()
        self._movement_thread = t
        logger.info("Exploration started")

    def stop_exploration(self):
        self._stop_event.set()
        self.exploring = False
        logger.info("Exploration stop requested")

    def _explore_main_thread(self):
        try:
            # 1) Ensure camera is running and warmed up (VisionAI handles it)
            time.sleep(0.5)

            # 2) Perform 360 scan and capture frames
            distances, frames = self._perform_360_scan()
            if self._stop_event.is_set():
                return

            # 3) Decide best direction
            best_angle = self._best_free_angle(distances)
            logger.info(f"Best free angle: {best_angle} degrees (distances sampled)")

            # 4) Rotate to that direction
            self._rotate_to_angle(best_angle)

            # 5) Send four frames in one API request
            prompt = "Based on these multiple views of the room, briefly describe the surroundings in two short sentences."
            success, reply = self.vision.analyze_multiple_frames(frames, prompt)
            if success:
                logger.info(f"Vision summary: {reply}")
                self.voice.speak(reply)
            else:
                logger.warning(f"Vision analysis failed: {reply}")
                self.voice.speak("I couldn't analyze the room right now.")

            # 6) Move forward and continue exploration loop until stopped
            while not self._stop_event.is_set():
                # Move forward in short bursts while checking sensor
                self.motors.set_speed(FORWARD_SPEED)
                self.motors.forward()
                logger.debug("Moving forward...")
                start = time.time()
                blocked = False
                while time.time() - start < 0.5 and not self._stop_event.is_set():
                    d = self.sensor.get_distance_cm()
                    if d > 0 and d < OBSTACLE_STOP_CM:
                        logger.info(f"Obstacle detected at {d} cm - stopping")
                        blocked = True
                        break
                    time.sleep(0.05)
                self.motors.stop()
                if blocked:
                    # Stop, rotate 90 degrees, rescan, continue
                    self.voice.speak("Obstacle ahead, turning")
                    self.motors.pivot_right_for(STEP_ROTATE_SEC * (STEPS_PER_360 / 4))  # 90 degree pivot
                    # quick rescan to choose best direction
                    distances_quick, _ = self._perform_quick_scan()
                    best_angle = self._best_free_angle(distances_quick)
                    logger.info(f"New best angle after obstacle: {best_angle}")
                    self._rotate_to_angle(best_angle)
                    continue
                # otherwise continue forward loop
                if self._stop_event.is_set():
                    break
                time.sleep(0.2)

        except Exception:
            logger.exception("Exploration thread failed")
        finally:
            self.motors.stop()
            self.exploring = False
            logger.info("Exploration thread exiting")

    def _perform_360_scan(self) -> Tuple[List[float], List]:
        """Rotate 360 degrees slowly, sample distances every 20 degrees, and capture frames at 0,90,180,270.

        Returns (distances_list, frames_list_of_4) where distances_list length=STEPS_PER_360
        """
        logger.info("Starting 360 scan...")
        distances = []
        frames = []
        target_angles = {0, 90, 180, 270}
        current_angle = 0.0

        # ensure motors rotate at a slower rotation speed
        self.motors.set_speed(ROTATE_SPEED)

        for step in range(STEPS_PER_360):
            if self._stop_event.is_set():
                break
            # sample distance
            d = self.sensor.get_distance_cm()
            distances.append(d)
            logger.debug(f"Scan step {step}: angle {int(current_angle)} deg dist={d} cm")

            # capture frame if angle is in target_angles (within step tolerance)
            angle_int = int(round(current_angle)) % 360
            if angle_int in target_angles:
                frame = self.vision.capture_frame()
                if frame is not None:
                    frames.append(frame)
                    logger.info(f"Captured frame at {angle_int}°")
                else:
                    logger.warning(f"No frame at {angle_int}°")

            # rotate by one step (pivot right)
            self.motors.pivot_right_for(STEP_ROTATE_SEC)
            current_angle += 360.0 / STEPS_PER_360
            time.sleep(0.05)

        # ensure we have 4 frames; if fewer, duplicate last or capture extra
        while len(frames) < 4:
            f = self.vision.capture_frame()
            if f is not None:
                frames.append(f)
            else:
                # create a black frame placeholder if nothing else
                if CV2_AVAILABLE:
                    import numpy as np
                    frames.append(np.zeros((FRAME_SEND_WIDTH, FRAME_SEND_WIDTH, 3), dtype='uint8'))
                else:
                    frames.append(None)
        logger.info("360 scan complete")
        return distances, frames[:4]

    def _perform_quick_scan(self) -> Tuple[List[float], List]:
        """Quick scan: sample distances at four cardinal directions without sending frames."""
        logger.info("Performing quick 360-lite scan")
        distances = []
        frames = []
        # rotate in 90-degree increments, sampling distance
        for _ in range(4):
            if self._stop_event.is_set():
                break
            d = self.sensor.get_distance_cm()
            distances.append(d)
            self.motors.pivot_right_for(STEP_ROTATE_SEC * (STEPS_PER_360 / 4))
            time.sleep(0.05)
        return distances, frames

    def _best_free_angle(self, distances: List[float]) -> int:
        """Pick the angle index (0..STEPS_PER_360-1) with maximum distance and return its angle in degrees."""
        best_idx = 0
        best_val = -1.0
        for i, v in enumerate(distances):
            val = v if v >= 0 else 0
            if val > best_val:
                best_val = val
                best_idx = i
        angle = int(round(best_idx * (360.0 / STEPS_PER_360))) % 360
        return angle

    def _rotate_to_angle(self, target_angle: int):
        """Rotate robot to approximate target_angle from current heading by performing shortest pivot."""
        # For simplicity, perform a right-pivot in small steps until approximated
        # Calculate number of steps to rotate (clockwise)
        steps_needed = int((target_angle / 360.0) * STEPS_PER_360) % STEPS_PER_360
        logger.info(f"Rotating approximately {target_angle}° -> {steps_needed} steps")
        self.motors.set_speed(ROTATE_SPEED)
        for _ in range(steps_needed):
            if self._stop_event.is_set():
                break
            self.motors.pivot_right_for(STEP_ROTATE_SEC)
            time.sleep(0.03)
        self.motors.stop()


# ---------------------- MAIN (demo CLI) ----------------------
if __name__ == '__main__':
    logger.info("Starting Robot Explorer")
    robot = RobotController()

    try:
        # If speech recognition exists, wait for voice trigger; otherwise use keyboard
        logger.info("Say 'explore all' or press Enter to start exploration")
        started = False
        try:
            import speech_recognition as sr
            logger.info("speech_recognition available: listening for 'explore all' (10s)")
            if robot.voice.listen_for_keyword('explore all', timeout=10.0):
                started = True
        except Exception:
            logger.info("speech_recognition not available or listening failed; press Enter to start")

        if not started:
            input("Press Enter to start exploration...")

        robot.start_exploration()

        # Wait until exploration finishes or user interrupts
        while robot.exploring:
            time.sleep(1)

    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received")
    finally:
        robot.stop_exploration()
        time.sleep(0.2)
        robot.cleanup()
        logger.info("Exited")
