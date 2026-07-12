<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Sana – Voice Companion</title>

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

    let state = "idle";
    let blinkTimer = null;
    let eyeMoveTimer = null;
    let introTimer = null;
    let speakingFallbackTimer = null;
    let mouthSyncTimer = null;
    let hasSpokenOnce = false;
    let idleTimer = null;
    let sleepTransitionTimer = null;
    let speakDelayTimer = null;
    const IDLE_TIMEOUT_MS = 12000;

    var INTRO_PHRASE_REGEX = /introduce\s+(about\s+)?yourself|introduce\s+yourself|who\s+are\s+you|tell\s+me\s+about\s+yourself|what('s|\s+is)\s+your\s+name/i;
    var INTRO_SPEECH = "Hey! I'm Sana, your friendly voice companion. I'm here to chat and help whenever you need.";

    const OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions";
    const OPENROUTER_MODEL = "openai/gpt-3.5-turbo";
    const OPENROUTER_API_KEY = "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";

    var mouthSyncActive = false;
    function startMouthSync() {
      if (mouthSyncTimer || mouthSyncActive) return;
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
        /* Cancel any in-progress sleep transition – force lids open */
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
        robot.classList.add("state-sleeping");
        state = "sleeping";
        eyes.forEach(function(eye) {
          var lid = eye.querySelector(".lid");
          lid.style.animation = "none";
          lid.style.transform = "scaleY(1)";
        });
      }, 2200);
    }

    function scheduleIdleSleep() {
      if (idleTimer) clearTimeout(idleTimer);
      if (state !== "idle" && state !== "intro") return;
      idleTimer = setTimeout(enterSleep, IDLE_TIMEOUT_MS);
    }

    function onListeningStart() {
      resetIdleTimer();
      if (state === "speaking") return;
      if (state === "waking") return;
      setState("listening");
    }

    function onListeningEnd() {
      if (state === "listening") setState("idle");
      scheduleIdleSleep();
    }

    function onSpeechStart(text) {
      resetIdleTimer();
      clearTimeout(speakingFallbackTimer);
      startMouthSync();
      if (!hasSpokenOnce) {
        hasSpokenOnce = true;
        setState("intro");
        introTimer = setTimeout(function() { if (state === "intro") setState("speaking"); }, 1600);
      } else {
        setState("speaking");
      }
    }

    function onSpeechEnd() {
      stopMouthSync();
      clearTimeout(speakingFallbackTimer);
      if (state === "speaking" || state === "intro") {
        setState("idle");
        scheduleIdleSleep();
      }
    }

    function speak(text) {
      var t = (text || "").trim();
      if (!t) return;
      if (speakDelayTimer) clearTimeout(speakDelayTimer);

      if (!synth) {
        onSpeechStart(t);
        speakingFallbackTimer = setTimeout(onSpeechEnd, Math.max(2200, t.length * 48));
        return;
      }

      if (synth.speaking) synth.cancel();
      onSpeechStart(t);

      var anticipationMs = 80 + Math.floor(Math.random() * 41);
      var u = new SpeechSynthesisUtterance(t);
      u.rate = 0.93;
      u.pitch = 1.03;
      u.volume = 1.0;

      var voices = synth.getVoices();
      if (voices.length) {
        var female = voices.filter(function(v) { return v.gender === "female"; });
        if (!female.length) female = voices.filter(function(v) { return v.name && /female|woman|samantha|karen|victoria|zira|google|natural|premium|neural/i.test(v.name); });
        if (!female.length) female = voices.filter(function(v) { return v.name && v.name.indexOf("Female") !== -1; });
        var naturalFirst = female.filter(function(v) { return v.name && /natural|premium|neural|samantha|zira|google\s+us/i.test(v.name); });
        if (naturalFirst.length) u.voice = naturalFirst[0];
        else if (female.length) u.voice = female[0];
      }
      u.onend = u.onerror = onSpeechEnd;

      speakDelayTimer = setTimeout(function() {
        speakDelayTimer = null;
        synth.speak(u);
      }, anticipationMs);
    }

    function askAI(userText) {
      if (!OPENROUTER_API_KEY.trim()) {
        speak("Please add your OpenRouter API key in the source code to use voice AI.");
        return;
      }
      if (!userText || !userText.trim()) return;

      onListeningStart();

      fetch(OPENROUTER_URL, {
        method: "POST",
        headers: {
          "Authorization": "Bearer " + OPENROUTER_API_KEY,
          "Content-Type": "application/json",
          "HTTP-Referer": window.location.origin || ""
        },
        body: JSON.stringify({
          model: OPENROUTER_MODEL,
          messages: [
            { role: "system", content: "You are Sana, a warm and friendly voice companion. When asked who you are or what your name is, say: I'm Sana, your friendly voice companion. Always respond in 2 to 3 short sentences. Be concise and natural for voice." },
            { role: "user", content: userText.trim() }
          ],
          max_tokens: 120,
          temperature: 0.7
        })
      })
        .then(function(res) { if (!res.ok) throw new Error("API " + res.status); return res.json(); })
        .then(function(data) {
          var text = (data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content) ? data.choices[0].message.content.trim() : "";
          onListeningEnd();
          speak(text || "I'm not sure how to answer that.");
        })
        .catch(function(err) {
          onListeningEnd();
          speak("Sorry, I couldn't get an answer. Please check your connection and API key.");
        });
    }

    var SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    var recognition = null;

    function startVoiceRecognition() {
      if (!SpeechRecognition) {
        speak("Speech recognition is not supported in this browser.");
        return;
      }
      if (!recognition) {
        recognition = new SpeechRecognition();
        recognition.continuous = false;
        recognition.interimResults = false;
        recognition.lang = "en-US";
        recognition.onstart = function() { resetIdleTimer(); onListeningStart(); };
        recognition.onend = function() {
          if (state === "listening") onListeningEnd();
          scheduleIdleSleep();
        };
        recognition.onresult = function(ev) {
          var transcript = "";
          for (var i = ev.resultIndex; i < ev.results.length; i++) transcript += ev.results[i][0].transcript;
          var t = transcript.trim();
          if (!t) return;
          if (INTRO_PHRASE_REGEX.test(t)) {
            speak(INTRO_SPEECH);
            return;
          }
          askAI(transcript);
        };
        recognition.onerror = function(ev) {
          if (ev.error !== "no-speech" && ev.error !== "aborted") speak("Could not hear you clearly. Please try again.");
          if (state === "listening") onListeningEnd();
          scheduleIdleSleep();
        };
      }
      try { recognition.start(); } catch (e) {}
    }

    document.addEventListener("click", function() {
      if (state !== "speaking" && state !== "listening") startVoiceRecognition();
    });

    setState("idle");
    scheduleNextEyeMove();
    scheduleIdleSleep();

    window.addEventListener("beforeunload", function() {
      clearTimeout(blinkTimer);
      clearTimeout(eyeMoveTimer);
      clearTimeout(introTimer);
      clearTimeout(speakingFallbackTimer);
      clearTimeout(idleTimer);
      clearTimeout(sleepTransitionTimer);
      if (speakDelayTimer) clearTimeout(speakDelayTimer);
      if (synth && synth.speaking) synth.cancel();
    });

    window.speak = speak;
  </script>
</body>
</html>