# Sana Voice Assistant — Refactored Guide

## Overview

Sana is now a **clean, stable AI voice assistant** with Flask backend support. The refactoring focuses on:

- **Stability**: Prevent overlapping speech, duplicate recognition, and API conflicts
- **Clarity**: Organized code sections with clear responsibilities
- **Debugging**: Comprehensive console logging for troubleshooting
- **Backend-Ready**: Flask integration prepared for Raspberry Pi commands

---

## Architecture Overview

### Core Sections

1. **STATE MANAGEMENT** — Robot animation states (idle, intro, listening, speaking, sleeping)
2. **MOUTH SYNC & EYE MOVEMENT** — Lip sync animation and eye tracking
3. **STATE TRANSITIONS** — Safe state changes with logging
4. **BLINKING & SLEEP** — Natural animation and idle timeout behavior
5. **VOICE OUTPUT** — Speech synthesis with 80-120ms thinking delay
6. **VOICE INPUT** — Speech recognition with stability guards
7. **AI INTEGRATION** — OpenRouter API with improved error handling
8. **FLASK BACKEND** — Robot command interface for Raspberry Pi
9. **EVENT LISTENERS** — User interaction handling

---

## Key Improvements

### 1. Stability Flags

```javascript
let isListening = false;      // Prevents multiple listen sessions
let isSpeaking = false;       // Prevents speaking overlaps
let isProcessing = false;     // Prevents rapid API calls
```

These flags prevent:
- Multiple `recognition.start()` calls
- Overlapping speech synthesis
- Duplicate AI requests
- Race conditions

### 2. Enhanced Speech Flow

**Old behavior:** State changes were reactive  
**New behavior:** Explicit state machine with guards

```
click → startListening() → [LISTENING state]
        ↓ (speech detected)
        → askAI() → [stays LISTENING] 
        ↓ (API response)
        → speak() → [SPEAKING state]
        ↓ (speech ends)
        → [IDLE state] → sleep schedule
```

### 3. Improved Error Messages

| Scenario | Response |
|----------|----------|
| API error | "I'm having trouble connecting right now." |
| Backend offline | "Robot connection is offline." |
| No speech detected | "Could not hear you clearly. Please try again." |
| Browser unsupported | "Speech recognition is not supported in this browser." |

### 4. Thinking Delay

```javascript
var anticipationMs = 80 + Math.floor(Math.random() * 41);  // 80-120ms
```

Natural pause before speaking makes responses feel more human-like.

### 5. System Prompt

```
"You are Sana, a warm, intelligent, friendly AI companion.
Speak naturally. Keep responses under 3 short sentences.
Be expressive but concise. Avoid long paragraphs."
```

Updated for warmth and conciseness.

---

## API Reference

### Public Functions (window scope)

#### `speak(text)`
Speak text using Web Speech API with mouth sync.

```javascript
speak("Hello! How can I help?");
```

**Behavior:**
- Cancels previous speech if still speaking
- Animates mouth during speech
- Handles fallback timing if Speech API unavailable
- Auto-returns to idle after speech ends

---

#### `startListening()`
Start voice recognition with stability checks.

```javascript
startListening();
```

**Guards:**
- Checks browser support
- Prevents multiple listening sessions
- Skips if currently speaking or processing
- Auto-resets after 500ms

---

#### `stopListening()`
Stop voice recognition gracefully.

```javascript
stopListening();
```

**Behavior:**
- Calls `recognition.abort()` to stop cleanly
- Sets `isListening = false`
- Does not stop speech

---

#### `sendCommandToRobot(commandName, payload)`
Send POST request to Flask backend.

```javascript
sendCommandToRobot("ping", { message: "hello" })
  .then(response => console.log("Backend response:", response))
  .catch(err => console.error("Failed:", err));
```

**Request Format:**
```json
POST http://raspberrypi.local:5000/command
Content-Type: application/json

{
  "command": "ping",
  "data": { "message": "hello" }
}
```

**Response:**
- On success: Returns parsed JSON response
- On failure: Speaks "Robot connection is offline." and returns `null`
- Logs all activity to console with `[ROBOT]` prefix

---

## Console Logging

All major events are logged with prefixes for easy debugging:

```javascript
[INIT]      // Initialization
[STATE]     // State transitions
[SPEAK]     // Speech output
[LISTEN]    // Speech recognition
[AI]        // OpenRouter API
[ROBOT]     // Flask backend
[UI]        // User interactions
[WAKE]      // Sleep/wake events
[SLEEP]     // Sleep events
[CLEANUP]   // Shutdown
```

**Example console output:**
```
[INIT] Sana voice assistant initialized
[INIT] Backend URL: http://raspberrypi.local:5000
[INIT] Speech synthesis available: true
[INIT] Speech recognition available: true
[UI] Click to start listening
[LISTEN] Starting recognition...
[LISTEN] Recognition started
[LISTEN] Recognized: what's the weather
[AI] Sending query: what's the weather
[STATE] listening → listening
[AI] Response: I don't have access to weather data...
[SPEAK] I don't have access to weather data...
[STATE] listening → intro
[STATE] intro → speaking
[SPEAK] Speech ended
[STATE] speaking → idle
```

---

## Configuration

### OpenRouter API

**Variable:** `OPENROUTER_API_KEY`  
**Current key:** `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`

To change, edit in [groot.html](groot.html) line ~18:
```javascript
const OPENROUTER_API_KEY = "your-key-here";
```

### AI Model

**Current:** `openai/gpt-3.5-turbo`  
**Token limit:** 100 tokens  
**Temperature:** 0.7 (balanced creativity)

### Flask Backend

**URL:** `http://raspberrypi.local:5000`

To change, edit line ~19:
```javascript
const BACKEND_URL = "http://raspberrypi.local:5000";
```

### Idle Timeout

**Duration:** 12 seconds  
**Behavior:** Falls asleep with "Zzz" animation

---

## State Diagram

```
        ┌─────────────┐
        │   IDLE      │ ← start, sleep timeout ends
        └──────┬──────┘
               │ click
               ↓
        ┌─────────────┐
        │  LISTENING  │ ← voice detected, AI returning
        └──────┬──────┘
               │ speech ends
               ↓
        ┌─────────────┐
        │   INTRO     │ ← first speech only
        └──────┬──────┘
               │ 1.6s delay
               ↓
        ┌─────────────┐
        │  SPEAKING   │ ← speech output, mouth sync
        └──────┬──────┘
               │ speech ends
               ↓
        ┌─────────────┐    timeout (12s)    ┌─────────────┐
        │   IDLE      │──────────────→│  SLEEPING  │
        └─────────────┘                └──────┬──────┘
                ↑                             │ click
                └─────────────────────────────┘
                         (wake + LISTENING)
```

---

## Testing the Backend Connection

### In Browser Console

```javascript
// Test backend connection
sendCommandToRobot("ping", { message: "hello" });

// Open DevTools → Console to see [ROBOT] logs
```

### Expected Flask Endpoint

Your Flask app should handle:

```python
@app.route("/command", methods=["POST"])
def handle_command():
    data = request.json
    command = data.get("command")
    payload = data.get("data", {})
    
    # Handle commands
    if command == "ping":
        return {"status": "ok", "message": "pong"}
    
    return {"status": "error", "message": "Unknown command"}
```

---

## Next Steps

### For Robot Movement
Once backend is tested, add command triggers in `askAI()` or event listeners:

```javascript
// Example: Move forward on command
if (userText.includes("move forward")) {
  askAI(userText);  // Get AI response
  sendCommandToRobot("move", { direction: "forward", speed: 100 });
}
```

### For Multiple Commands
Batch commands for efficiency:

```javascript
Promise.all([
  sendCommandToRobot("move", { direction: "forward", speed: 100 }),
  sendCommandToRobot("lights", { brightness: 50 })
]).then(() => console.log("All commands sent"));
```

---

## Troubleshooting

### Sana doesn't respond to speech
1. Check console for `[LISTEN] Error`
2. Verify microphone permission granted
3. Check if backend URL is correct (not needed for speech)

### Speech synthesis not working
1. Check `[INIT] Speech synthesis available` in console
2. Browser might not support Web Speech API
3. Try a different browser (Chrome recommended)

### Backend not responding
1. Check Flask server is running on Raspberry Pi
2. Verify URL is correct: `http://raspberrypi.local:5000`
3. Check console for `[ROBOT] Error`
4. Sana will speak "Robot connection is offline."

### API errors
1. Check `[AI] Error` in console
2. Verify OpenRouter API key is valid
3. Check OpenRouter account has credits
4. Try test query: `sendCommandToRobot("ping", {})`

---

## File Structure

```
groot/
├── groot.html           ← Main file (fully refactored)
├── SANA_REFACTOR_GUIDE.md  ← This file
└── [Flask app on Pi]    ← To be created
```

---

## Summary of Changes

| Aspect | Before | After |
|--------|--------|-------|
| API Key | `sk-or-v1-ce5ffc...` | `sk-or-v1-fd139e...` |
| System Prompt | Generic companion | Warm, intelligent, concise |
| Max Tokens | 120 | 100 |
| Error Handling | Basic | Comprehensive with fallbacks |
| Backend Support | None | Full Flask integration |
| Console Logging | Minimal | Detailed with prefixes |
| State Guards | Missing | Multiple stability flags |
| Thinking Delay | Fixed | 80-120ms random |
| Code Organization | Mixed | 8 clear sections |
| Public API | 1 function | 4 functions |

---

**Ready to enhance with robot commands!** 🤖

