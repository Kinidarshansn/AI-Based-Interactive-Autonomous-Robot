"""
robot.py

Compact Robot helper for voice-controllable motor actions and animation state.
This module exposes a `Robot` class that wraps the existing `MotorController`
(if available in the project) and provides simple methods that can be invoked
from voice handlers to move the robot and update the UI animation state.

Keep this file minimal and independent so voice logic can import it.
"""

import threading
import time
from typing import Optional


class Robot:
    """Simple wrapper for motor control + animation state.

    Methods are intentionally small and synchronous so they can be
    called from a voice handler. The class will try to import and
    instantiate the project's `MotorController` if available.
    """

    def __init__(self, motor_controller: Optional[object] = None):
        self._lock = threading.Lock()
        self._anim_state = "idle"
        self._last_action_ts = 0.0

        if motor_controller is not None:
            self.motors = motor_controller
        else:
            try:
                # Attempt to use MotorController defined in t1 (if present)
                from t1 import MotorController  # type: ignore
                try:
                    self.motors = MotorController()
                except Exception:
                    # If hardware not present, keep motors None
                    self.motors = None
            except Exception:
                self.motors = None

    # Animation state (for UI or external code to poll)
    def set_animation(self, state: str) -> None:
        with self._lock:
            self._anim_state = state
            self._last_action_ts = time.time()

    def get_animation(self) -> str:
        with self._lock:
            return self._anim_state

    # Motor wrappers (voice-controllable)
    def move_forward(self, duration: Optional[float] = None) -> str:
        self.set_animation("moving")
        if self.motors:
            try:
                if duration is None:
                    self.motors.forward()
                else:
                    self.motors.forward_for(duration)
            except Exception:
                pass
        return "moving forward"

    def move_backward(self, duration: Optional[float] = None) -> str:
        self.set_animation("moving")
        if self.motors:
            try:
                if duration is None:
                    self.motors.backward()
                else:
                    self.motors.backward_for(duration)
            except Exception:
                pass
        return "moving backward"

    def turn_left(self, duration: Optional[float] = None) -> str:
        self.set_animation("moving")
        if self.motors:
            try:
                if duration is None:
                    self.motors.left()
                else:
                    self.motors.pivot_left_for(duration)
            except Exception:
                pass
        return "turning left"

    def turn_right(self, duration: Optional[float] = None) -> str:
        self.set_animation("moving")
        if self.motors:
            try:
                if duration is None:
                    self.motors.right()
                else:
                    self.motors.pivot_right_for(duration)
            except Exception:
                pass
        return "turning right"

    def stop(self) -> str:
        self.set_animation("idle")
        if self.motors:
            try:
                self.motors.stop()
            except Exception:
                pass
        return "stopped"

    def set_speed(self, percent: int) -> str:
        if self.motors:
            try:
                self.motors.set_speed(percent)
            except Exception:
                pass
        return f"speed set to {percent}%"

    # Convenience: interpret a short voice transcript and act
    def handle_voice_command(self, transcript: str) -> str:
        """Parse a short voice transcript and execute the matching motor action.

        Returns a short status string suitable for TTS.
        """
        t = (transcript or "").lower()

        if any(k in t for k in ("move forward", "go forward", "forward", "move ahead")):
            return self.move_forward()
        if any(k in t for k in ("move back", "go back", "backward", "reverse")):
            return self.move_backward()
        if any(k in t for k in ("turn left", "left")) and "turn" in t or ("left" in t and "turn" not in t and "move" in t):
            return self.turn_left()
        if any(k in t for k in ("turn right", "right")) and "turn" in t or ("right" in t and "turn" not in t and "move" in t):
            return self.turn_right()
        if "stop" in t or "halt" in t or "hold" in t:
            return self.stop()
        if "speed" in t:
            # Try to parse a percent like "speed 70" or "set speed to 80"
            import re
            m = re.search(r"(\d{1,3})%?", t)
            if m:
                try:
                    pct = int(m.group(1))
                    pct = max(0, min(100, pct))
                    self.set_speed(pct)
                    return f"speed set to {pct} percent"
                except Exception:
                    pass
            return "speed command noted"

        return "command not recognized"


# Minimal CLI demo when run directly (safe; will not start motors if unavailable)
if __name__ == "__main__":
    r = Robot()
    print("Robot wrapper created. Motors available:", bool(r.motors))
    print(r.handle_voice_command("move forward"))
    time.sleep(0.5)
    print(r.handle_voice_command("stop"))


# Animation fragment copied from the main template (CSS + robot markup + animation JS)
# This string can be inserted into Flask templates to render the same Sana animation.
ANIMATION_FRAGMENT = r'''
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

        body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: var(--bg); font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
        .wrap { display: grid; justify-items: center; padding: 0; }
        .card { display: grid; justify-items: center; background: transparent; padding: 0; gap: 0; }
        .robot { width: 260px; height: 240px; position: relative; display: grid; justify-items: center; align-content: start; gap: 10px; transform-origin: 50% 90%; }
        .robot.state-idle { animation: idle-sway 7s ease-in-out infinite; }
        .head { width: 220px; height: 160px; border-radius: var(--head-round); background: radial-gradient(circle at 38% 12%, var(--shell) 0, var(--shell2) 72%); box-shadow: 0 16px 32px rgba(0,0,0,0.18), 0 0 0 1px rgba(255,255,255,0.08) inset; position: relative; transform-origin: 50% 80%; animation: breathe var(--breath) ease-in-out infinite; }
        .head::before { content: ""; position: absolute; inset: 14px 16px 20px; border-radius: calc(var(--head-round) - 12px); background: linear-gradient(180deg, rgba(255,255,255,0.12) 0%, rgba(255,255,255,0.06) 100%); pointer-events: none; }
        .head::after { content: ""; position: absolute; top: 16px; right: 20px; width: 12px; height: 12px; border-radius: 999px; background: radial-gradient(circle at 28% 22%, #ffffff 0%, rgba(255,255,255,0.7) 45%, rgba(255,255,255,0.2) 70%, transparent 100%); opacity: 0.85; pointer-events: none; }
        .face { position: absolute; inset: 0; display: grid; align-content: center; justify-items: center; gap: 18px; padding-top: 12px; }
        .eyes { width: 192px; display: flex; justify-content: space-between; align-items: center; }
        .eye { width: 56px; height: 68px; border-radius: 999px; background: linear-gradient(165deg, #ffffff 0%, rgba(255,252,248,0.98) 30%, rgba(248,242,255,0.95) 70%, rgba(240,248,255,0.92) 100%); position: relative; overflow: hidden; box-shadow: 0 0 0 1px rgba(255,255,255,0.4) inset, 0 0 20px rgba(255,255,255,0.15), 0 8px 20px rgba(0,0,0,0.12); transform-origin: 50% 60%; }
        .eye.left { transform: rotate(-5deg); }
        .eye.right { transform: rotate(5deg); }
        .pupil { position: absolute; left: 50%; top: 44%; width: 30px; height: 38px; transform: translate(-50%, -50%); border-radius: 999px; background: radial-gradient(circle at 35% 28%, rgba(255,255,255,0.22) 0, rgba(255,255,255,0) 40%), radial-gradient(circle at 50% 60%, var(--pupil-warm) 0, var(--pupil-brown) 55%, var(--pupil-dark) 92%); box-shadow: 0 0 0 1px rgba(0,0,0,0.2) inset; transition: transform 1.2s ease-in-out; }
        .tear { position: absolute; left: 0; right: 0; bottom: -4px; height: 32px; background: radial-gradient(ellipse 80% 100% at 50% 0%, rgba(200,220,255,0.35) 0%, rgba(180,210,255,0.18) 50%, transparent 100%); pointer-events: none; }
        .shine.main { position: absolute; left: 10px; top: 12px; width: 20px; height: 20px; border-radius: 999px; background: radial-gradient(circle at 38% 12%, #ffffff 0%, rgba(255,255,255,0.7) 45%, rgba(255,255,255,0.2) 70%, transparent 100%); opacity: 1; filter: drop-shadow(0 1px 2px rgba(255,255,255,0.5)); transition: transform 1.2s ease-in-out; pointer-events: none; }
        .shine.soft { position: absolute; left: 18px; top: 28px; width: 16px; height: 16px; border-radius: 999px; background: radial-gradient(circle at 35% 35%, rgba(255,255,255,0.9) 0%, rgba(255,255,255,0.3) 55%, transparent 100%); opacity: 0.88; filter: blur(0.5px); transition: transform 1.2s ease-in-out; pointer-events: none; }
        .eye.left .pupil.eye-look-left, .eye.right .pupil.eye-look-left { transform: translate(-50%, -50%) translate(-10px, -2px); }
        .eye.left .pupil.eye-look-right, .eye.right .pupil.eye-look-right { transform: translate(-50%, -50%) translate(10px, 0px); }
        .shine.main.eye-look-left { transform: translate(-3px, -1px); }
        .shine.main.eye-look-right { transform: translate(3px, 1px); }
        .lid { position: absolute; inset: 0; background: linear-gradient(to bottom, var(--lid) 0, var(--lid) 55%, rgba(245,217,194,0.92) 100%); transform: scaleY(0); transform-origin: top; pointer-events: none; border-radius: 999px; }
        .eye.is-blinking .lid { animation: blink var(--blink-speed) ease-in-out forwards; }
        .eye.is-blinking { animation: eye-squish var(--blink-speed) ease-in-out forwards; }
        .mouth { width: 96px; height: 44px; position: relative; transform-origin: 50% 50%; }
        .mouth .smile { position: absolute; left: 50%; top: 50%; width: 52px; height: 18px; margin-left: -26px; margin-top: -6px; border: none; border-bottom: 2px solid rgba(175,130,120,0.8); border-radius: 0 0 50% 50%; box-shadow: 0 1px 0 rgba(255,245,240,0.5); }
        .mouth .open { position: absolute; left: 50%; top: 50%; width: 36px; height: 16px; margin-left: -18px; margin-top: 0; transform: scaleY(0); transform-origin: 50% 50%; border-radius: 50%; background: radial-gradient(ellipse 70% 80% at 50% 45%, rgba(100,70,65,0.4) 0%, rgba(55,38,35,0.88) 100%); opacity: 0; box-shadow: inset 0 1px 3px rgba(0,0,0,0.15); transition: transform 0.09s ease-in-out, opacity 0.1s ease-in-out; }
        .mouth .tongue { position: absolute; left: 50%; top: 50%; width: 14px; height: 8px; margin-left: -7px; margin-top: 4px; transform: scaleY(0); border-radius: 50% 50% 0 0; background: var(--tongue); opacity: 0; transition: transform 0.08s ease-in-out, opacity 0.1s ease-in-out; }
        .robot.state-speaking .mouth .smile { opacity: 0.55; }
        .robot.state-speaking .mouth .open, .robot.state-speaking .mouth .tongue { opacity: 1; }
        .robot.state-speaking .mouth.mouth-open-phase .open { transform: scaleY(0.82) scaleX(1.06); opacity: 1; }
        .robot.state-speaking .mouth.mouth-open-phase .tongue { transform: scaleY(0.6); opacity: 0.85; }
        .robot.state-speaking .mouth:not(.mouth-open-phase) .open { transform: scaleY(0); }
        .robot.state-speaking .mouth:not(.mouth-open-phase) .tongue { transform: scaleY(0); opacity: 0.6; }
        .hands { width: 260px; display: flex; justify-content: space-between; align-items: center; padding: 0 10px; margin-top: -4px; }
        .hand { width: 72px; height: 42px; border-radius: 999px; background: radial-gradient(circle at 50% 12%, #fff8f2 0, var(--hand) 60%); box-shadow: 0 8px 20px rgba(0,0,0,0.1), 0 0 0 1px rgba(255,255,255,0.06) inset; transform-origin: 50% 30%; }
        .hand.left { transform: rotate(2deg); }
        .hand.right { transform: rotate(-2deg); }
        .robot.state-idle .hand.left { animation: hand-idle-left 5.2s ease-in-out infinite; }
        .robot.state-idle .hand.right { animation: hand-idle-right 5.5s ease-in-out infinite; }
        .robot.state-listening .hands { padding: 0 22px; }
        .robot.state-speaking .hand.left { animation: shy-hand-left var(--hand-speak) ease-in-out infinite; }
        .robot.state-speaking .hand.right { animation: shy-hand-right var(--hand-speak) ease-in-out infinite; }
        @keyframes breathe { 0%, 100% { transform: translateY(0) scale(1); } 50% { transform: translateY(-4px) scale(1.02); } }
        @keyframes idle-sway { 0%, 100% { transform: translateY(0) translateX(0) rotate(0deg); } 25% { transform: translateY(-2px) translateX(4px) rotate(0.6deg); } 50% { transform: translateY(0) translateX(0) rotate(0deg); } 75% { transform: translateY(-2px) translateX(-4px) rotate(-0.6deg); } }
        @keyframes hand-idle-left { 0%, 100% { transform: rotate(2deg) translateY(0) translateX(0); } 40% { transform: rotate(1deg) translateY(-2px) translateX(-1px); } 70% { transform: rotate(2.5deg) translateY(0) translateX(1px); } }
        @keyframes hand-idle-right { 0%, 100% { transform: rotate(-2deg) translateY(0) translateX(0); } 35% { transform: rotate(-1.5deg) translateY(-2px) translateX(1px); } 65% { transform: rotate(-2.5deg) translateY(0) translateX(-1px); } }
        @keyframes intro-head { 0% { transform: rotate(0deg) translateY(0); } 30% { transform: rotate(-6deg) translateY(-2px); } 65% { transform: rotate(-3deg) translateY(-1px); } 100% { transform: rotate(0deg) translateY(0); } }
        @keyframes blink { 0% { transform: scaleY(0); } 40% { transform: scaleY(1); } 60% { transform: scaleY(1); } 100% { transform: scaleY(0); } }
        @keyframes eye-squish { 0%, 100% { transform: scale(1) rotate(var(--r, 0deg)); } 40%, 60% { transform: scaleX(1.02) scaleY(0.08) rotate(var(--r, 0deg)); } }
        .eye.left { --r: -6deg; }
        .eye.right { --r: 6deg; }
        @keyframes shy-hand-left { 0%, 100% { transform: rotate(2deg) translateY(0); } 50% { transform: rotate(1deg) translateY(-1px) translateX(-2px); } }
        @keyframes shy-hand-right { 0%, 100% { transform: rotate(-2deg) translateY(0); } 50% { transform: rotate(-1deg) translateY(-1px) translateX(2px); } }
        .robot.state-listening .head { transform: rotate(-3deg) translateY(-1px); animation: breathe 8s ease-in-out infinite; }
        .robot.state-intro .head { animation: intro-head 1.8s ease-out forwards; }
        .robot.state-intro .hand.left { transform: translateX(-6px) rotate(0deg); }
        .robot.state-intro .hand.right { transform: translateX(6px) rotate(0deg); }
        @keyframes sleepy-lid-close { 0% { transform: scaleY(0); } 100% { transform: scaleY(1); } }
        @keyframes sleepy-breathe { 0%, 100% { transform: rotate(4deg) translateY(0); } 50% { transform: rotate(4deg) translateY(-2px); } }
        @keyframes zzz-float { 0% { opacity: 0; transform: translateY(0) scale(0.85); } 15% { opacity: 0.9; transform: translateY(-8px) scale(1); } 70% { opacity: 0.9; transform: translateY(-28px) scale(1.12); } 100% { opacity: 0; transform: translateY(-40px) scale(1.15); } }
        .zzz { display: none; position: absolute; top: 8px; right: 18px; font-size: 14px; font-weight: 600; letter-spacing: 0.08em; color: rgba(220, 235, 255, 0.92); text-shadow: 0 0 8px rgba(200, 225, 255, 0.6); pointer-events: none; z-index: 10; }
        .robot.state-sleeping .head { animation: sleepy-breathe 5s ease-in-out infinite; transform: rotate(4deg); }
        .robot.state-sleeping .eye .lid { transform: scaleY(1); transform-origin: top; transition: transform 0.8s ease-out; }
        .robot.state-sleeping .zzz { display: block; animation: zzz-float 4s ease-out infinite; }
        .robot.state-sleeping .hands { animation: none; }
        .robot.state-sleeping .hand.left, .robot.state-sleeping .hand.right { animation: none; transform: rotate(2deg); }
        .robot.state-waking .eye .lid { transform: scaleY(0); transition: transform 0.6s ease-out; }
        .robot.state-waking .zzz { animation: none; opacity: 0; transition: opacity 0.4s ease-out; }
        .robot.state-waking .head { animation: none; transform: rotate(0); transition: transform 0.5s ease-out; }

</style>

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

<script>
    // Animation-only JS helper: exposes `setState` to control robot animation classes
    (function(){
        const robot = document.getElementById("robot");
        const eyes = Array.from(document.querySelectorAll(".eye"));
        const mouthEl = document.querySelector(".mouth");

        let blinkTimer = null;
        let eyeMoveTimer = null;
        let idleTimer = null;
        let mouthSyncTimer = null;
        let mouthSyncActive = false;

        function startMouthSync() {
            if (mouthSyncActive || mouthSyncTimer) { stopMouthSync(); }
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
        function stopMouthSync() { mouthSyncActive = false; if (mouthSyncTimer) { clearTimeout(mouthSyncTimer); mouthSyncTimer = null; } if (mouthEl) mouthEl.classList.remove("mouth-open-phase"); }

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
            eyeMoveTimer = setTimeout(function() {
                setEyeLook(Math.random() < 0.5 ? "left" : "right");
                eyeMoveTimer = setTimeout(function() { setEyeLook("center"); scheduleNextEyeMove(); }, 1200 + Math.random() * 800);
            }, 2500 + Math.random() * 3500);
        }

        function doBlink() { eyes.forEach(function(eye) { eye.classList.add("is-blinking"); }); setTimeout(function() { eyes.forEach(function(eye) { eye.classList.remove("is-blinking"); }); }, 320); }

        function rescheduleBlink() { if (blinkTimer) clearTimeout(blinkTimer); var r = [4800, 11000]; blinkTimer = setTimeout(function() { doBlink(); rescheduleBlink(); }, r[0] + Math.random() * (r[1] - r[0])); }

        function setState(next) {
            robot.classList.remove("state-idle", "state-intro", "state-listening", "state-speaking", "state-sleeping", "state-waking");
            robot.classList.add("state-" + next);
            rescheduleBlink();
            if (next === "listening") setEyeLook("center");
            if (next === "idle" || next === "intro") scheduleNextEyeMove();
            if (next === "speaking") startMouthSync(); else stopMouthSync();
        }

        function startIdleTimer() { if (idleTimer) clearTimeout(idleTimer); idleTimer = setTimeout(function(){ setState('sleeping'); }, 12000); }

        // Start initial behaviors
        scheduleNextEyeMove();
        rescheduleBlink();
        startIdleTimer();

        // Expose control globally for external scripts to call
        window.sanaAnimation = { setState: setState, startMouthSync: startMouthSync, stopMouthSync: stopMouthSync };
    })();
</script>
'''


def get_animation_fragment() -> str:
        """Return the HTML fragment containing animation CSS/HTML/JS.

        Use this from Flask templates, e.g. `{{ get_animation_fragment()|safe }}`
        """
        return ANIMATION_FRAGMENT
