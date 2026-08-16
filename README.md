# Physical Grok Bot

Virtual-first desk-device software for the Physical Grok Bot. Prove the full
**tap → listen → think → speak → animate** loop on a normal computer today.
The same stack is meant to flash later to a Raspberry Pi 5 with a round
1080×1080 touch display. Grok stays in the cloud; this machine is only mic,
speaker, face, Wi-Fi, and state.

Wake is **tap**, not a wake word.

## Quick start

```bash
git clone https://github.com/BallerBoi/physical-grok-bot.git
cd physical-grok-bot
python3 device/controller.py
```

Then open **http://127.0.0.1:8765/** in a browser (fullscreen feels most like
the desk orb). No pip install needed — the controller uses the Python
standard library only.

```bash
# optional: pin a port
python3 device/controller.py --port 8765
```

## What you should see

A circular black desk-orb face (white 3D Grok sphere, simple black eyes):

| State | Look |
| --- | --- |
| **IDLE** | Neutral sphere |
| **LISTENING** | Surprised face + teal ring |
| **THINKING** | Sleepy capsule + gold ring |
| **SPEAKING** | Happy face + gold ring + waveform |
| **ERROR** | Sad face + red ring |

### Controls

- **Tap** the face → enter **LISTENING** (starts a mock voice turn)
- **Tap again** while listening → cancel back to **IDLE**
- **Long-press** (~700ms) → **IDLE** from anywhere
- After **SPEAKING**, the bot returns to **LISTENING** (multi-turn stays open)
- ~20s of silence in **LISTENING** → **IDLE**

Keyboard fallback (useful on a laptop):

| Key | Action |
| --- | --- |
| `Space` | Tap |
| `I` | Idle / long-press |
| `1`–`5` | Force IDLE / LISTENING / THINKING / SPEAKING / ERROR |
| `E` | Error |
| `R` | Reset to IDLE |

Cloud voice is **mocked** for now (a few short warm replies). The
`CloudVoiceClient` class in `device/controller.py` is the hook for a real
Grok realtime voice API later.

## Layout

```
face/                 Circular face UI (static HTML/CSS/JS + WebSocket client)
  assets/             Official Grok Bot face art for all 5 states
  index.html
  style.css
  app.js
device/
  controller.py       State machine + HTTP face server + WebSocket
requirements.txt      Empty on purpose (stdlib only)
```

## Hardware target (later)

Same software, physical shell:

- Raspberry Pi 5 (4GB)
- Waveshare 5″ 1080×1080 round HDMI + USB touch
- USB microphone
- 8Ω speaker
- 27W USB-C power supply

On the Pi, run the controller at boot and open the face UI kiosk-style
against the round display (dark outside the circle, no browser chrome).

## Notes

- States are only: `IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, `ERROR`
- The face is a desk orb, not a website — use a circular crop / kiosk mode
- Mic capture and speaker playback are stubbed in the virtual build; the
  state machine and face animations are real
