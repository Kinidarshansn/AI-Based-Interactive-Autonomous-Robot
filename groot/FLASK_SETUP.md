# Flask Backend Setup for Sana

This guide helps you set up the Flask backend on your Raspberry Pi to receive commands from Sana.

## Quick Start

### 1. Install Flask (on Raspberry Pi)

```bash
pip install flask flask-cors
```

### 2. Minimal Flask App

Create `app.py`:

```python
from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)  # Allow requests from Sana

@app.route("/command", methods=["POST"])
def handle_command():
    """
    Receive commands from Sana and execute robot actions.
    
    Expected JSON:
    {
        "command": "move",
        "data": {"direction": "forward", "speed": 100}
    }
    """
    try:
        data = request.json
        command = data.get("command")
        payload = data.get("data", {})
        
        print(f"[COMMAND] Received: {command} with data: {payload}")
        
        # Route commands
        if command == "ping":
            return jsonify({"status": "ok", "message": "pong"})
        
        elif command == "move":
            direction = payload.get("direction", "stop")
            speed = payload.get("speed", 100)
            print(f"  → Moving {direction} at speed {speed}")
            # TODO: Implement actual motor control here
            return jsonify({"status": "ok", "action": "moved", "direction": direction})
        
        elif command == "lights":
            brightness = payload.get("brightness", 50)
            print(f"  → Setting brightness to {brightness}")
            # TODO: Implement LED control here
            return jsonify({"status": "ok", "action": "lights_set", "brightness": brightness})
        
        elif command == "spin":
            degrees = payload.get("degrees", 360)
            speed = payload.get("speed", 100)
            print(f"  → Spinning {degrees}° at speed {speed}")
            # TODO: Implement spinning here
            return jsonify({"status": "ok", "action": "spun", "degrees": degrees})
        
        else:
            return jsonify({"status": "error", "message": f"Unknown command: {command}"}), 400
    
    except Exception as e:
        print(f"[ERROR] {str(e)}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/status", methods=["GET"])
def get_status():
    """Get robot status."""
    return jsonify({
        "status": "online",
        "battery": 85,
        "position": {"x": 0, "y": 0},
        "commands_available": ["ping", "move", "lights", "spin"]
    })

if __name__ == "__main__":
    # Run on all network interfaces, port 5000
    app.run(host="0.0.0.0", port=5000, debug=True)
```

### 3. Run the Server

```bash
python app.py
```

You should see:
```
 * Serving Flask app 'app'
 * Debug mode: on
 * Running on http://0.0.0.0:5000
```

---

## Testing from Your Computer

### Option A: Browser Console

```javascript
// In browser DevTools console on your computer
sendCommandToRobot("ping", {});
// Watch console for [ROBOT] logs
```

### Option B: curl (macOS/Linux)

```bash
curl -X POST http://raspberrypi.local:5000/command \
  -H "Content-Type: application/json" \
  -d '{"command": "ping", "data": {}}'
```

### Option C: Python

```python
import requests

response = requests.post(
    "http://raspberrypi.local:5000/command",
    json={
        "command": "move",
        "data": {"direction": "forward", "speed": 100}
    }
)
print(response.json())
```

---

## Supported Commands (Extensible)

These are examples. Add more as needed!

### `ping`
**Purpose:** Test connection  
**Payload:** `{}`

```javascript
sendCommandToRobot("ping", {});
```

### `move`
**Purpose:** Move robot  
**Payload:** `{direction, speed}`

```javascript
sendCommandToRobot("move", {
  direction: "forward",  // "forward" | "backward" | "left" | "right" | "stop"
  speed: 100             // 0-255
});
```

### `lights`
**Purpose:** Control LEDs  
**Payload:** `{brightness, color}`

```javascript
sendCommandToRobot("lights", {
  brightness: 50,  // 0-255
  color: "red"     // "red" | "green" | "blue" | "white"
});
```

### `spin`
**Purpose:** Rotate in place  
**Payload:** `{degrees, speed}`

```javascript
sendCommandToRobot("spin", {
  degrees: 360,  // rotation angle
  speed: 100     // 0-255
});
```

### `beep`
**Purpose:** Sound buzzer  
**Payload:** `{frequency, duration}`

```javascript
sendCommandToRobot("beep", {
  frequency: 1000,  // Hz
  duration: 500     // ms
});
```

---

## Integration with Motor Libraries

### Example: GPIO Control (RPi.GPIO)

```python
import RPi.GPIO as GPIO

# Setup GPIO
GPIO.setmode(GPIO.BCM)
GPIO.setup(17, GPIO.OUT)  # Motor pin

@app.route("/command", methods=["POST"])
def handle_command():
    data = request.json
    command = data.get("command")
    
    if command == "move":
        direction = data["data"].get("direction")
        if direction == "forward":
            GPIO.output(17, GPIO.HIGH)
        elif direction == "stop":
            GPIO.output(17, GPIO.LOW)
        
        return jsonify({"status": "ok"})
```

### Example: Using GrovePi (sensors)

```python
from grovepi import *

@app.route("/status", methods=["GET"])
def get_status():
    # Read sensor values
    temp = grovepi.temp(temp_sensor_pin)
    distance = grovepi.ultrasonicRead(ultrasonic_pin)
    
    return jsonify({
        "status": "online",
        "temperature": temp,
        "distance": distance
    })
```

### Example: Using PWM for Speed Control

```python
import RPi.GPIO as GPIO
import time

GPIO.setmode(GPIO.BCM)
motor_pin = 17
GPIO.setup(motor_pin, GPIO.OUT)
pwm = GPIO.PWM(motor_pin, 100)  # 100 Hz frequency

@app.route("/command", methods=["POST"])
def handle_command():
    data = request.json
    
    if data["command"] == "move":
        speed = data["data"].get("speed", 100)  # 0-255
        duty_cycle = (speed / 255) * 100  # Convert to 0-100%
        pwm.ChangeDutyCycle(duty_cycle)
        
        return jsonify({"status": "ok", "speed": speed})
```

---

## Service Management (Optional)

Run Flask as a systemd service on Raspberry Pi:

Create `/etc/systemd/system/sana-robot.service`:

```ini
[Unit]
Description=Sana Robot Backend
After=network.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/sana-robot
ExecStart=/usr/bin/python3 /home/pi/sana-robot/app.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable and start:

```bash
sudo systemctl enable sana-robot
sudo systemctl start sana-robot
sudo systemctl status sana-robot
```

---

## Debugging

### Enable Verbose Logging

Modify Flask startup in `app.py`:

```python
if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=True,
        use_reloader=False  # Prevent double startup
    )
```

### Check if Server is Running

```bash
curl http://raspberrypi.local:5000/status
```

Should return:
```json
{
  "status": "online",
  "battery": 85,
  "commands_available": ["ping", "move", "lights", "spin"]
}
```

### Monitor Network

```bash
# On Pi
netstat -tuln | grep 5000

# From computer
ping raspberrypi.local
```

---

## Common Issues

### "Connection refused" Error
- Flask app not running: `python app.py`
- Wrong hostname: Check Raspberry Pi's actual hostname
- Firewall blocking: May need to open port 5000

### "No module named 'flask'"
```bash
pip install flask
pip install flask-cors
```

### CORS Errors (Cross-Origin)
Make sure this is in `app.py`:
```python
from flask_cors import CORS
CORS(app)
```

### Pi Can't Find Hostname
Try IP address instead:
```javascript
const BACKEND_URL = "http://192.168.1.100:5000";  // Replace with actual Pi IP
```

Get Pi IP:
```bash
hostname -I
```

---

## Example: Full Robot Integration

```python
# app.py — Complete example with motor control

from flask import Flask, request, jsonify
from flask_cors import CORS
import RPi.GPIO as GPIO
import time

app = Flask(__name__)
CORS(app)

# GPIO Setup
GPIO.setmode(GPIO.BCM)
FORWARD_PIN = 17
BACKWARD_PIN = 27
SPEED_PIN = 22

GPIO.setup([FORWARD_PIN, BACKWARD_PIN, SPEED_PIN], GPIO.OUT)
pwm = GPIO.PWM(SPEED_PIN, 100)
pwm.start(0)

def move_robot(direction, speed):
    """Move robot with PWM speed control."""
    speed_percent = (speed / 255) * 100
    
    if direction == "forward":
        GPIO.output(FORWARD_PIN, GPIO.HIGH)
        GPIO.output(BACKWARD_PIN, GPIO.LOW)
    elif direction == "backward":
        GPIO.output(FORWARD_PIN, GPIO.LOW)
        GPIO.output(BACKWARD_PIN, GPIO.HIGH)
    else:  # stop
        GPIO.output(FORWARD_PIN, GPIO.LOW)
        GPIO.output(BACKWARD_PIN, GPIO.LOW)
    
    pwm.ChangeDutyCycle(speed_percent)

@app.route("/command", methods=["POST"])
def handle_command():
    try:
        data = request.json
        command = data.get("command")
        payload = data.get("data", {})
        
        if command == "ping":
            return jsonify({"status": "ok", "message": "pong"})
        
        elif command == "move":
            direction = payload.get("direction", "stop")
            speed = payload.get("speed", 100)
            move_robot(direction, speed)
            return jsonify({"status": "ok", "direction": direction, "speed": speed})
        
        else:
            return jsonify({"status": "error", "message": "Unknown command"}), 400
    
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

if __name__ == "__main__":
    try:
        app.run(host="0.0.0.0", port=5000)
    finally:
        GPIO.cleanup()
```

---

## Next: Automate Commands from Sana

Once backend is working, trigger robot actions from speech in `groot.html`:

```javascript
// Add to askAI() after getting response
function askAI(userText) {
  // ... existing code ...
  
  // Check for movement commands in user text
  if (userText.includes("move forward")) {
    sendCommandToRobot("move", { direction: "forward", speed: 150 });
  } else if (userText.includes("spin")) {
    sendCommandToRobot("spin", { degrees: 360, speed: 120 });
  }
}
```

Ready to give Sana a body! 🤖

