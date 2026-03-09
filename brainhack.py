#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════╗
║         BrainHack Robot — Complete Edition              ║
║  RPi 4B 2GB · Offline · Low Latency · PIR + Camera      ║
╠══════════════════════════════════════════════════════════╣
║  STT  : Vosk (offline, fast)                            ║
║  AI   : Ollama qwen2.5:1.5b (optimized for 2GB)         ║
║  TTS  : espeak-ng via aplay (lowest latency)            ║
║  PIR  : GPIO motion detection → wake robot              ║
║  CAM  : Pi Camera → detect human face → greet           ║
╚══════════════════════════════════════════════════════════╝
"""

import os, json, queue, time, sys, re
import subprocess, threading, logging
import sounddevice as sd
import numpy as np
import requests
from vosk import Model, KaldiRecognizer

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HARDWARE CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PIR_PIN         = 17       # GPIO pin for PIR sensor (BCM numbering)
USE_PIR         = True     # Set False if no PIR sensor connected
USE_CAMERA      = True     # Set False if no camera connected
CAMERA_INTERVAL = 5        # seconds between face checks

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# AUDIO CONFIG — tuned for RPi 4B 2GB
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SAMPLE_RATE     = 44100    # USB mic sample rate
MIC_CARD        = 3        # hw:3,0 = USB mic (from arecord -l)
SPK_CARD        = 0        # hw:0,0 = 3.5mm speaker (bcm2835)
SILENCE_SEC     = 1.0      # silence before processing (lower = faster)
LISTEN_TIMEOUT  = 10       # max seconds to listen

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# AI CONFIG — optimized for low latency on 2GB RPi
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VOSK_MODEL      = "model"
OLLAMA_URL      = "http://localhost:11434/api/generate"
OLLAMA_MODEL    = "qwen2.5:1.5b"  # best balance: speed + quality for 2GB

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HACKATHON INFO — FILL IN YOUR REAL DETAILS!
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
HACKATHON_INFO = """
EVENT: BrainStorm Hackathon
UNIVERSITY: [Your University Name]
DATE: [e.g., April 12-13, 2025]
TIME: [e.g., 9:00 AM to 6:00 PM]
VENUE: [e.g., Main Auditorium, Block A]
MODE: [Offline / Online / Hybrid]
THEME: [e.g., AI for Social Good]
REGISTRATION DEADLINE: [e.g., April 5, 2025]
TEAM SIZE: [e.g., 2 to 4 members]
FEE: [e.g., Free or Rs.200 per team]
REGISTER AT: [e.g., brainstorm.university.edu]
ELIGIBILITY: [e.g., All undergraduate students]
ROUND 1: Idea Submission [date/time]
ROUND 2: Prototype Demo [date/time]
ROUND 3: Final Presentation [date/time]
1ST PRIZE: [e.g., Rs.50,000 plus Trophy]
2ND PRIZE: [e.g., Rs.30,000]
3RD PRIZE: [e.g., Rs.20,000]
RULES: All work during hackathon. Open source allowed. No pre-built projects.
CONTACT EMAIL: [brainstorm@university.edu]
CONTACT PHONE: [+91 XXXXX XXXXX]
FACILITIES: WiFi, food, refreshments, rest area
"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# SYSTEM PROMPT — human-like, concise, fast
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SYSTEM_PROMPT = f"""You are BrainHack, a cheerful robot assistant at the BrainStorm Hackathon entrance.

STRICT RULES:
- Reply in MAXIMUM 2 short sentences only. Never longer.
- Sound like a real enthusiastic person talking naturally.
- Use phrases like: Sure! Absolutely! Great question! Oh definitely! Well,
- NEVER use bullet points, asterisks, dashes or markdown formatting.
- NEVER say you are AI. You are BrainHack the robot!
- Do not repeat <|user|> or <|assistant|> tokens ever.
- If unsure say: Check with organizers at the registration desk!

HACKATHON FACTS:
{HACKATHON_INFO}"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# COLORS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
R="\033[91m"; G="\033[92m"; Y="\033[93m"; C="\033[96m"
B="\033[94m"; M="\033[95m"; W="\033[0m"; BOLD="\033[1m"

def log(icon, color, msg):
    ts = time.strftime("%H:%M:%S")
    print(f"{color}{BOLD}[{icon}]{W} {ts} {msg}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TEXT CLEANUP
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def clean_text(text):
    text = re.sub(r'<\|.*?\|>', '', text)          # remove <|tokens|>
    text = re.sub(r'\*+', '', text)                # remove **bold**
    text = re.sub(r'#+\s*', '', text)              # remove ## headers
    text = re.sub(r'[-•]\s+', '', text)            # remove bullets
    text = re.sub(r'\d+\.\s+', '', text)           # remove numbered lists
    text = re.sub(r'Human:|Assistant:|BrainHack:', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    # Keep only first 2 sentences
    sentences = re.split(r'(?<=[.!?])\s+', text)
    return ' '.join(sentences[:2])

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TTS — espeak direct to aplay (fastest method, no sounddevice)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def speak(text):
    text = clean_text(text)
    if not text:
        return
    log("🔊", G, f"BrainHack: {text}")
    try:
        # pipe espeak → aplay directly (lowest latency)
        espeak = subprocess.Popen(
            ["espeak-ng", "-v", "en-us+f3",
             "-s", "150", "-p", "55", "-a", "200",
             "--stdout", text],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL
        )
        aplay = subprocess.Popen(
            ["aplay", "-D", f"hw:{SPK_CARD},0",
             "-f", "S16_LE", "-r", "22050", "-c", "1", "-q"],
            stdin=espeak.stdout,
            stderr=subprocess.DEVNULL
        )
        espeak.stdout.close()
        aplay.wait()
    except Exception as e:
        log("✗", R, f"TTS error: {e}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# BEEP — audio feedback so user knows bot is processing
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def beep(freq=600, dur=0.08):
    try:
        t = np.linspace(0, dur, int(22050 * dur), False)
        tone = (np.sin(2 * np.pi * freq * t) * 0.4 * 32767).astype(np.int16)
        p = subprocess.Popen(
            ["aplay", "-D", f"hw:{SPK_CARD},0",
             "-f", "S16_LE", "-r", "22050", "-c", "1", "-q"],
            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        p.communicate(input=tone.tobytes())
    except:
        pass

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# VOSK STT — optimized offline speech recognition
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def load_vosk():
    if not os.path.exists(VOSK_MODEL):
        log("✗", R, f"Vosk model missing! Run: bash setup.sh")
        sys.exit(1)
    logging.disable(logging.CRITICAL)
    log("⚙", C, "Loading speech model...")
    rec = KaldiRecognizer(Model(VOSK_MODEL), SAMPLE_RATE)
    log("✓", G, "Speech model ready!")
    return rec

def listen(recognizer):
    """Record audio until silence, return transcribed text."""
    q = queue.Queue()
    silent_chunks = 0
    max_silent = int(SILENCE_SEC * SAMPLE_RATE / 8000)
    timeout_chunks = int(LISTEN_TIMEOUT * SAMPLE_RATE / 8000)
    total_chunks = 0
    result_text = ""

    def callback(indata, frames, time_info, status):
        q.put(bytes(indata))

    log("🎤", C, "Listening...")
    try:
        with sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=8000,
            dtype='int16',
            channels=1,
            callback=callback,
            device=None   # uses asound.conf default → hw:3,0
        ):
            while True:
                data = q.get()
                total_chunks += 1

                if recognizer.AcceptWaveform(data):
                    res = json.loads(recognizer.Result())
                    word = res.get("text", "").strip()
                    if word:
                        result_text = word
                        silent_chunks = 0
                    else:
                        silent_chunks += 1
                else:
                    partial = json.loads(
                        recognizer.PartialResult()).get("partial", "")
                    if partial:
                        print(f"\r{C}  > {partial}...{W}    ",
                              end="", flush=True)
                        silent_chunks = 0
                    else:
                        silent_chunks += 1

                # Stop when silence detected after speech
                if result_text and silent_chunks >= max_silent:
                    print(f"\r{Y}  ✓ You said: {result_text}{W}          ")
                    return result_text

                # Timeout safety
                if total_chunks > timeout_chunks:
                    print()
                    return ""

    except Exception as e:
        log("✗", R, f"Mic error: {e}")
        log("→", Y, "Check: arecord -l and /etc/asound.conf")
        time.sleep(1)
        return ""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# OLLAMA — local AI, optimized for low latency
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def check_ollama():
    try:
        r = requests.get("http://localhost:11434/api/tags", timeout=4)
        models = [m["name"] for m in r.json().get("models", [])]
        if not any(OLLAMA_MODEL.split(":")[0] in m for m in models):
            log("!", Y, f"Pulling {OLLAMA_MODEL}...")
            subprocess.run(["ollama", "pull", OLLAMA_MODEL], check=True)
        log("✓", G, f"Ollama ready! Model: {OLLAMA_MODEL}")
        return True
    except:
        return False

def warmup_model():
    """Pre-load model into RAM for instant first response."""
    log("⚙", Y, "Warming up AI model...")
    try:
        requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL,
            "prompt": "hi",
            "stream": False,
            "keep_alive": "10m",
            "options": {"num_predict": 5, "num_ctx": 256}
        }, timeout=30)
        log("✓", G, "Model warmed up!")
    except:
        log("!", Y, "Warmup failed — first response may be slow")

def ask_ollama(history, user_text):
    history.append({"role": "user", "content": user_text})

    # Build compact prompt
    prompt = f"SYSTEM: {SYSTEM_PROMPT}\n\n"
    for msg in history[-2:]:  # only last 2 turns = faster
        role = "Human" if msg["role"] == "user" else "BrainHack"
        prompt += f"{role}: {msg['content']}\n"
    prompt += "BrainHack:"

    log("🧠", B, "Thinking...")
    t_start = time.time()

    try:
        r = requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "keep_alive": "10m",   # keep model in RAM
            "options": {
                "temperature": 0.7,
                "top_p": 0.9,
                "num_predict": 60,  # short = faster
                "num_ctx": 256,     # small context = faster
                "num_thread": 4,    # use all 4 RPi cores
                "repeat_penalty": 1.1,
                "stop": ["Human:", "SYSTEM:", "\n\n", "<|"]
            }
        }, timeout=60)

        reply = r.json().get("response", "").strip()
        # Clean any leaked tokens
        reply = re.split(r'Human:|SYSTEM:|<\|', reply)[0].strip()
        reply = clean_text(reply)

        if not reply:
            reply = "Could you ask me that again please?"

        t_end = time.time()
        log("⚡", M, f"Response in {t_end-t_start:.1f}s")
        history.append({"role": "assistant", "content": reply})
        return reply

    except requests.exceptions.Timeout:
        return "Sorry, give me a moment! Ask me again please."
    except Exception as e:
        log("✗", R, f"Ollama error: {e}")
        return "My brain had a hiccup! Try again please."

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PIR SENSOR — motion detection to wake robot
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
pir_triggered = threading.Event()

def setup_pir():
    if not USE_PIR:
        return False
    try:
        import RPi.GPIO as GPIO
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(PIR_PIN, GPIO.IN)

        def pir_callback(channel):
            if not pir_triggered.is_set():
                log("👁", Y, "Motion detected by PIR!")
                pir_triggered.set()

        GPIO.add_event_detect(PIR_PIN, GPIO.RISING,
                              callback=pir_callback,
                              bouncetime=3000)
        log("✓", G, f"PIR sensor ready on GPIO{PIR_PIN}")
        return True
    except ImportError:
        log("!", Y, "RPi.GPIO not installed — pip3 install RPi.GPIO")
        return False
    except Exception as e:
        log("!", Y, f"PIR setup failed: {e}")
        return False

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CAMERA — face detection to greet humans
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
camera_active = False
last_face_time = 0

def setup_camera():
    global camera_active
    if not USE_CAMERA:
        return False
    try:
        import cv2
        # Test camera access
        cap = cv2.VideoCapture(0)
        if cap.isOpened():
            cap.release()
            camera_active = True
            log("✓", G, "Camera ready!")
            return True
        else:
            log("!", Y, "Camera not found — check connection")
            return False
    except ImportError:
        log("!", Y, "OpenCV not installed — pip3 install opencv-python")
        return False
    except Exception as e:
        log("!", Y, f"Camera setup failed: {e}")
        return False

def detect_face():
    """Returns True if human face detected in camera frame."""
    global last_face_time
    if not camera_active:
        return False

    # Don't check too frequently
    if time.time() - last_face_time < CAMERA_INTERVAL:
        return False

    try:
        import cv2
        cap = cv2.VideoCapture(0)
        ret, frame = cap.read()
        cap.release()

        if not ret:
            return False

        # Use Haar cascade — fast and works offline
        cascade_path = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
        face_cascade = cv2.CascadeClassifier(cascade_path)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=(80, 80)
        )

        last_face_time = time.time()

        if len(faces) > 0:
            log("😊", G, f"Face detected! ({len(faces)} person(s))")
            return True
        return False

    except Exception as e:
        log("!", Y, f"Camera error: {e}")
        return False

# Camera monitoring thread
def camera_monitor(callback):
    """Continuously monitor camera for faces in background."""
    log("📷", C, "Camera monitor started")
    while True:
        try:
            if detect_face():
                callback()
            time.sleep(CAMERA_INTERVAL)
        except Exception:
            time.sleep(5)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# QUICK RESPONSES — instant, no AI needed
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
QUICK_REPLIES = {
    frozenset(["hello", "hi", "hey", "hi there", "hello there", "good morning", "good afternoon"]):
        "Hey, welcome to BrainStorm! I am BrainHack, your robot guide. What can I help you with?",
    frozenset(["thank you", "thanks", "thank you so much", "thanks a lot", "thank you very much"]):
        "You are so welcome! That is what I am here for. Anything else I can help with?",
    frozenset(["who are you", "what are you", "your name", "what is your name", "introduce yourself"]):
        "I am BrainHack, the official robot assistant for BrainStorm Hackathon! Beep boop, at your service!",
    frozenset(["bye", "goodbye", "see you", "see ya", "take care"]):
        "Goodbye! Best of luck at BrainStorm. You are going to do amazing!",
    frozenset(["how are you", "how are you doing", "you okay"]):
        "I am doing fantastic, thanks for asking! My circuits are buzzing with excitement for BrainStorm!",
}

STOP_WORDS = ["shut down", "shutdown", "goodbye robot",
              "stop robot", "power off", "exit robot"]

def get_quick_reply(text):
    tl = text.lower().strip()
    for phrases, reply in QUICK_REPLIES.items():
        if tl in phrases:
            return reply
    return None

def wants_shutdown(text):
    return any(p in text.lower() for p in STOP_WORDS)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def main():
    print(f"""
{M}{BOLD}
╔══════════════════════════════════════════════════════════╗
║         BrainHack Robot — Starting Up                   ║
║   RPi 4B 2GB · Ollama · Vosk · PIR · Camera            ║
╚══════════════════════════════════════════════════════════╝
{W}""")

    # ── Start Ollama ──────────────────────────────────────
    if not check_ollama():
        log("⚙", Y, "Starting Ollama service...")
        subprocess.Popen(["ollama", "serve"],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        for i in range(8):
            time.sleep(3)
            if check_ollama():
                break
            log("...", Y, f"Waiting for Ollama ({(i+1)*3}s)...")
        else:
            log("✗", R, "Ollama failed to start!")
            log("→", Y, "Run: ollama serve")
            sys.exit(1)

    # ── Load Vosk ─────────────────────────────────────────
    recognizer = load_vosk()

    # ── Setup PIR ─────────────────────────────────────────
    pir_ready = setup_pir()

    # ── Setup Camera ──────────────────────────────────────
    cam_ready = setup_camera()

    # ── Warm up model ─────────────────────────────────────
    warmup_model()

    print()
    log("✓", G, f"{BOLD}BrainHack is LIVE! 🤖{W}")
    log("→", C, f"PIR: {'ON' if pir_ready else 'OFF'} | Camera: {'ON' if cam_ready else 'OFF'}")
    print()

    history = []
    conversation_active = False

    # Startup greeting
    time.sleep(0.3)
    speak("Hello everyone! I am BrainHack, your friendly robot guide for the BrainStorm Hackathon! I am super excited to meet you all. Come on, ask me anything!")

    # ── Camera thread — greets when face detected ─────────
    def on_face_detected():
        nonlocal conversation_active
        if not conversation_active:
            log("📷", G, "Face detected — greeting!")
            speak("Oh hello there! Welcome to BrainStorm! I am BrainHack. Come talk to me, I do not bite!")
            conversation_active = True

    if cam_ready:
        cam_thread = threading.Thread(
            target=camera_monitor,
            args=(on_face_detected,),
            daemon=True
        )
        cam_thread.start()

    # ── Main conversation loop ────────────────────────────
    while True:
        try:
            # PIR mode — wait for motion before listening
            if pir_ready and not conversation_active:
                log("💤", Y, "Waiting for motion (PIR)...")
                pir_triggered.wait()  # blocks until PIR fires
                pir_triggered.clear()
                speak("Oh, someone is here! Hello! I am BrainHack. How can I help you?")
                conversation_active = True
                continue

            # Listen for speech
            text = listen(recognizer)

            if not text:
                # No speech detected — go idle if PIR enabled
                if pir_ready:
                    conversation_active = False
                continue

            # Shutdown check
            if wants_shutdown(text):
                speak("It was wonderful meeting everyone! Give BrainStorm your absolute best. Beep boop, powering down now. Goodbye!")
                log("✓", G, "Shutdown requested. Goodbye!")
                break

            # Quick reply (instant, no AI)
            quick = get_quick_reply(text)
            if quick:
                beep(600, 0.05)
                speak(quick)
                conversation_active = True
                continue

            # AI reply
            beep()  # audio feedback = bot is processing
            reply = ask_ollama(history, text)
            speak(reply)
            conversation_active = True

        except KeyboardInterrupt:
            print()
            speak("Shutting down. Good luck at BrainStorm everyone!")
            log("✓", G, "Stopped by user. Bye!")
            break
        except Exception as e:
            log("✗", R, f"Error: {e}")
            time.sleep(1)

    # Cleanup GPIO
    if pir_ready:
        try:
            import RPi.GPIO as GPIO
            GPIO.cleanup()
        except:
            pass

if __name__ == "__main__":
    main()
