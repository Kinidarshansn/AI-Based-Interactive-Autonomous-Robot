Raspberry Pi wiring (BCM numbers used in `t1`)

Motors (L298N, BCM / Physical PIN):
- IN1: GPIO17 -> Pin 11 (LEFT_IN1)
- IN2: GPIO27 -> Pin 13 (LEFT_IN2)
- IN3: GPIO22 -> Pin 15 (RIGHT_IN3)
- IN4: GPIO23 -> Pin 16 (RIGHT_IN4)
- ENA (optional PWM): GPIO24 -> Pin 18 (LEFT_EN)
- ENB (optional PWM): GPIO25 -> Pin 22 (RIGHT_EN)

Ultrasonic sensors (HC-SR04) - Trig/Echo (BCM / Physical PIN):
- Front Left: Trig GPIO5 (Pin 29), Echo GPIO6 (Pin 31)
- Front Right: Trig GPIO13 (Pin 33), Echo GPIO19 (Pin 35)
- Back: Trig GPIO20 (Pin 38), Echo GPIO21 (Pin 40)

Power / Grounds:
- Use Pi Pin 2 (5V) or Pin 4 (5V) to supply sensors' VCC if needed.
- Use dedicated motor power supply for L298N motor Vcc; do NOT power motors from Pi 5V if current exceeds Pi capability.
- Connect all grounds together: Pi GND, motor driver GND, sensors GND (common ground required).
- Recommended Pi GND pins: Pin 6, Pin 30, Pin 34, Pin 39 as convenient.

Safety notes:
- HC-SR04 Echo is 5V. The Raspberry Pi GPIO is NOT 5V tolerant. Use a voltage divider or a logic level shifter on every Echo line to bring 5V down to 3.3V.
- Ensure motor driver enable/jumpers are set correctly. If using PWM enables (`LEFT_EN`/`RIGHT_EN`), set them to appropriate GPIOs (24 and 25 in `t1`).
- Double-check wiring before powering up. Motors can draw large current; ensure your power supply and wiring are rated for the load.

Software notes (in `t1`):
- The code uses BCM numbering (gpiozero default). Do not switch to BOARD mode unless you adjust all pin constants.
- `/api/detect` returns local OpenCV detection results (description, labels, zone, approx_cm).
- `/analyze_view` runs local detection (OpenCV) and forwards the image + local summary to the OpenRouter vision model, then returns a merged JSON response.

If you want a printable wiring diagram (SVG) or a labeled photo overlay, tell me which format and I will generate it.
