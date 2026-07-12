# Sana Quick Reference & Troubleshooting

## Quick Command Reference

### In Browser Console

```javascript
// Speech output
speak("Hello, how can I help?");

// Start listening
startListening();

// Stop listening
stopListening();

// Send command to robot (test)
sendCommandToRobot("ping", {});

// Move robot
sendCommandToRobot("move", { direction: "forward", speed: 100 });

// Control lights
sendCommandToRobot("lights", { brightness: 50, color: "red" });

// Spin robot
sendCommandToRobot("spin", { degrees: 360, speed: 100 });
```

---

## Console Log Decoder

Watch the browser DevTools console (Ctrl+Shift+J) for these:

```
[INIT] ...                  → Startup sequence
[STATE] old → new           → State changed
[UI] Click to start listening  → User clicked robot
[LISTEN] Starting recognition  → Microphone active
[LISTEN] Recognized: ...    → Heard user speech
[AI] Sending query: ...     → API request sent
[AI] Response: ...          → AI response received
[SPEAK] ...                 → Speaking audio
[ROBOT] Sending command: ... → Backend request
[ROBOT] Success: ...        → Backend responded
```

---

## User Interaction Flow

```
1. CLICK robot
   ↓
2. Microphone icon appears, robot listens
   ↓
3. Say something: "What's the weather?"
   ↓
4. [LISTEN] Recognized in console
   ↓
5. [AI] Sending query...
   ↓
6. Wait (robot stays listening)
   ↓
7. [AI] Response received
   ↓
8. Robot speaks response
   ↓
9. Returns to idle (with sleep timer)
```

---

## Troubleshooting Checklist

### "Nothing happens when I click the robot"

- [ ] Check browser console for errors (F12)
- [ ] Look for `[LISTEN] Error:` messages
- [ ] Grant microphone permission when prompted
- [ ] Try Chrome or Edge (most compatible)

### "Sana doesn't hear me"

- [ ] Check microphone is plugged in (or working on laptop)
- [ ] Microphone permission granted? Check browser settings
- [ ] Speak clearly, wait for robot to finish blinking
- [ ] Try test: `startListening()` in console

### "Sana hears but doesn't respond"

- [ ] Check `[AI] Sending query` in console
- [ ] If shown: OpenRouter API key issue
  - Go to [openrouter.ai](https://openrouter.ai) → Settings
  - Copy new API key
  - Edit `groot.html` line ~18
  - Replace in `OPENROUTER_API_KEY`
- [ ] Check internet connection

### "Sana freezes after speaking"

- [ ] Browser might not support Speech Synthesis
- [ ] Try refreshing page (Ctrl+R)
- [ ] Try different browser

### "Backend not responding"

- [ ] Is Flask app running on Pi?
  ```bash
  python app.py
  ```
- [ ] Can you ping the Pi?
  ```bash
  ping raspberrypi.local
  ```
- [ ] Check Flask URL in console: `[INIT] Backend URL:`
- [ ] Try IP address instead of hostname:
  ```javascript
  // In groot.html, line ~19
  const BACKEND_URL = "http://192.168.1.100:5000";
  ```

### "CORS error from backend"

- [ ] Ensure Flask has `CORS` enabled:
  ```python
  from flask_cors import CORS
  CORS(app)
  ```

### "API returns 401 Unauthorized"

- [ ] OpenRouter API key expired or used up
- [ ] Get new key from [openrouter.ai](https://openrouter.ai)

---

## Performance Tuning

### Make Sana respond faster

**Increase thinking speed** (reduce delay):
```javascript
// In groot.html, around line 615
var anticipationMs = 40 + Math.floor(Math.random() * 20);  // 40-60ms instead of 80-120ms
```

**Reduce token limit** (faster API response):
```javascript
// In askAI() function, around line 835
max_tokens: 60  // Down from 100
```

### Make Sana sound different

**Voice speed:**
```javascript
u.rate = 0.80;  // Slower (0.5-2.0)
```

**Voice pitch:**
```javascript
u.pitch = 1.20;  // Higher (0.5-2.0)
```

**Voice volume:**
```javascript
u.volume = 0.8;  // Quieter (0-1.0)
```

---

## Debug Mode

Enable extra logging (paste in console):

```javascript
// Override console to show timestamps
const originalLog = console.log;
console.log = function(...args) {
  const timestamp = new Date().toLocaleTimeString();
  originalLog(`[${timestamp}]`, ...args);
};

// Re-run Sana logs
startListening();
```

---

## Testing Checklist

### Before deploying to users:

- [ ] Click robot → starts listening
- [ ] Speak phrase → recognized correctly
- [ ] Wait for response → AI responds
- [ ] Sana speaks → mouth animates
- [ ] Robot sleeps → after 12 seconds of idle
- [ ] Click while sleeping → wakes up
- [ ] `sendCommandToRobot("ping", {})` in console → receives response
- [ ] Backend offline → Sana says "Robot connection is offline."

---

## Common Phrases to Test

```
1. "Who are you?"           → Intro response
2. "What's 2+2?"            → AI math
3. "Tell a joke"            → AI creativity
4. "Move forward"           → Backend test
5. "What time is it?"       → Current knowledge cutoff
```

---

## API Key Management

### Getting a new OpenRouter API key:

1. Go to [openrouter.ai](https://openrouter.ai)
2. Sign up / Log in
3. Click "Keys" → "Create Key"
4. Copy the full key: `sk-or-v1-...`
5. Edit `groot.html` line ~18:
   ```javascript
   const OPENROUTER_API_KEY = "sk-or-v1-your-key-here";
   ```
6. Save and refresh browser

### Check API usage:

Visit [openrouter.ai/keys](https://openrouter.ai/keys) to see:
- Monthly credits remaining
- Requests used
- Cost per request

---

## Network Debugging

### Can't reach `raspberrypi.local`?

Try Pi's IP address instead:

**On Raspberry Pi:**
```bash
hostname -I
```

**Use in groot.html:**
```javascript
const BACKEND_URL = "http://192.168.1.X:5000";  // Replace X with last octet
```

### Check network from Pi:

```bash
# Can browser reach Pi?
curl http://raspberrypi.local:5000/status

# What's the Pi's IP?
ifconfig

# Is port 5000 open?
netstat -tuln | grep 5000
```

---

## File Structure

```
groot/
├── groot.html                 ← Main application (1004 lines)
├── SANA_REFACTOR_GUIDE.md     ← Architecture & API docs
├── FLASK_SETUP.md             ← Backend setup guide
└── QUICK_REFERENCE.md         ← This file
```

---

## One-Line Fixes

### "Sana is talking too slow"
```javascript
// In groot.html, line ~616
u.rate = 1.2;  // Faster speech
```

### "Sana won't stop talking when I click"
```javascript
// In browser console
speak(""); stopListening(); isSpeaking = false;
```

### "Want to change personality?"
```javascript
// In groot.html, line ~39
const SYSTEM_PROMPT = "You are [your personality here]...";
```

### "Backend URL keeps failing?"
```javascript
// In console, test directly:
fetch("http://raspberrypi.local:5000/status").then(r => r.json()).then(console.log);
```

---

## Feature Checklist

- [x] Voice input (speech recognition)
- [x] AI response (OpenRouter)
- [x] Voice output (speech synthesis)
- [x] Animated robot (CSS + JS)
- [x] Sleep mode (idle timeout)
- [x] Backend connection (Flask ready)
- [x] Error handling (graceful failures)
- [x] Console logging (debugging ready)
- [ ] Robot movement (your code)
- [ ] Sensor integration (your code)
- [ ] Personality tweaking (configure)

---

## Next Steps

1. **Test Speech:** Click robot, speak "hello"
2. **Test Backend:** Run `sendCommandToRobot("ping", {})`
3. **Setup Flask:** Follow [FLASK_SETUP.md](FLASK_SETUP.md)
4. **Add Motor Control:** Connect GPIO pins to Flask
5. **Integrate Commands:** Link speech to robot actions

---

**Version:** 1.0 (Refactored 2026-02-17)  
**Status:** Ready for production + backend integration

