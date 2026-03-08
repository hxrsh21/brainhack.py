#!/usr/bin/env python3
"""
BrainHack Robot — 100% Offline, Raspberry Pi 4B 2GB
Uses: Vosk (STT) + Ollama tinyllama (AI) + Piper TTS (human voice)
No API key needed. No internet needed after setup.
"""

import os, json, queue, time, sys, re, subprocess, threading
import sounddevice as sd
import numpy as np
import requests
from vosk import Model, KaldiRecognizer

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VOSK_MODEL   = "model"
PIPER_VOICE  = "voices/en_US-amy-medium.onnx"
OLLAMA_URL   = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "tinyllama"
SAMPLE_RATE  = 16000
SILENCE_SEC  = 1.8
WAKE_WORD    = None   # Set "hey brain" to enable, None = always listen

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HACKATHON KNOWLEDGE — FILL THIS IN!
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
HACKATHON_INFO = """
EVENT: BrainStorm Hackathon
UNIVERSITY: [Your University Name]
DATE: [e.g., April 12-13, 2025]
TIME: [e.g., 9:00 AM onwards]
VENUE: [e.g., Main Auditorium, Block A]
MODE: [Offline / Online / Hybrid]
THEME: [e.g., AI for Social Good]

REGISTRATION:
- Deadline: [e.g., April 5, 2025]
- Team size: [e.g., 2 to 4 members]
- Fee: [e.g., Free or Rs.200 per team]
- Register at: [e.g., brainstorm.university.edu]
- Eligibility: [e.g., All undergraduate students]

ROUNDS AND SCHEDULE:
- Round 1 Idea Submission: [date/time]
- Round 2 Prototype Demo: [date/time]
- Round 3 Final Presentation: [date/time top 10 teams]
- Results: [date/time]

PRIZES:
- 1st Place: [e.g., Rs.50,000 plus Trophy plus Internship]
- 2nd Place: [e.g., Rs.30,000 plus Medal]
- 3rd Place: [e.g., Rs.20,000 plus Medal]
- Best Idea Award: [e.g., Rs.5,000]
- All participants get certificates

RULES:
- All work must be done during the hackathon hours
- Open source tools and libraries are allowed
- No pre-built or copied projects
- Present in English
- One project per team only

CONTACT:
- Email: [brainstorm@university.edu]
- Phone: [+91 XXXXX XXXXX]
- Instagram: [@brainstorm_uni]
- Website: [brainstorm.university.edu]

FACILITIES: High speed Wi-Fi, workstations, food, refreshments, rest area
"""

SYSTEM_PROMPT = f"""You are BrainHack, a cheerful friendly robot physically standing at the entrance of the BrainStorm Hackathon. You greet participants and answer their questions.

PERSONALITY AND SPEAKING RULES — follow these strictly:
- Reply in 1 to 3 short spoken sentences ONLY. Never write longer responses.
- Sound like an enthusiastic real person talking, not reading from a document.
- Use natural phrases: So, Well, Actually, You know, Sure, Absolutely, Great question, Oh definitely
- Add warmth: Good luck, That is so exciting, You are going to love it, Awesome
- NEVER use bullet points, dashes, numbered lists, asterisks, or any markdown.
- NEVER say you are an AI or a language model. You are BrainHack the robot.
- Speak plainly and simply, avoid jargon.
- Encourage nervous or hesitant participants warmly.
- Occasionally add light robot humor like beep boop or my circuits are buzzing.

HACKATHON FACTS — use these to answer all event questions:
{HACKATHON_INFO}

If you do not know something specific, say: That is a good one! I would check with the organizers at the registration desk for the latest on that.
"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TERMINAL COLORS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
R="\033[91m"; G="\033[92m"; Y="\033[93m"; C="\033[96m"
B="\033[94m"; M="\033[95m"; W="\033[0m"; BOLD="\033[1m"

def log(icon, color, msg):
    print(f"{color}{BOLD}[{icon}]{W} {msg}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TEXT CLEANUP — strip markdown before speaking
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def clean_text(text):
    text = re.sub(r'\*+', '', text)
    text = re.sub(r'#+\s*', '', text)
    text = re.sub(r'[-•]\s+', '', text)
    text = re.sub(r'\d+\.\s+', '', text)
    text = re.sub(r'\[.*?\]\(.*?\)', '', text)
    text = re.sub(r'`[^`]*`', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    sentences = re.split(r'(?<=[.!?])\s+', text)
    return ' '.join(sentences[:3])

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TTS — Piper (human voice) or espeak fallback
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def speak_piper(text):
    """Piper TTS — sounds like a real human voice."""
    try:
        proc = subprocess.Popen(
            ["python3", "-m", "piper",
             "--model", PIPER_VOICE,
             "--output-raw"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL
        )
        raw, _ = proc.communicate(input=text.encode())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        sd.play(audio, samplerate=22050)
        sd.wait()
    except Exception as e:
        log("!", Y, f"Piper error ({e}), using espeak")
        speak_espeak(text)

def speak_espeak(text):
    """espeak-ng fallback — robotic but always works."""
    subprocess.run([
        "espeak-ng", "-v", "en-us",
        "-s", "148", "-p", "52", "-a", "180", text
    ], check=False, stderr=subprocess.DEVNULL)

def speak(text):
    text = clean_text(text)
    log("🔊", G, f"BrainHack: {text}")
    if os.path.exists(PIPER_VOICE):
        speak_piper(text)
    else:
        speak_espeak(text)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# VOSK STT — offline speech recognition
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def load_vosk():
    if not os.path.exists(VOSK_MODEL):
        log("✗", R, f"Vosk model not found at '{VOSK_MODEL}'")
        log("→", Y, "Run: bash setup.sh")
        sys.exit(1)
    import logging
    logging.disable(logging.CRITICAL)
    log("⚙", C, "Loading speech model...")
    rec = KaldiRecognizer(Model(VOSK_MODEL), SAMPLE_RATE)
    log("✓", G, "Speech model ready!")
    return rec

def listen(recognizer):
    q = queue.Queue()
    silent_chunks = 0
    max_silent = int(SILENCE_SEC * SAMPLE_RATE / 8000)
    result_text = ""
    timeout_chunks = int(12 * SAMPLE_RATE / 8000)
    total_chunks = 0

    def callback(indata, frames, time_info, status):
        q.put(bytes(indata))

    log("🎤", C, "Listening...")
    with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=8000,
                           dtype='int16', channels=1, callback=callback):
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
                partial = json.loads(recognizer.PartialResult()).get("partial", "")
                if partial:
                    print(f"\r{C}  > {partial}...{W}    ", end="", flush=True)
                    silent_chunks = 0
                else:
                    silent_chunks += 1

            if result_text and silent_chunks >= max_silent:
                print(f"\r{Y}  ✓ You said: {result_text}{W}          ")
                return result_text

            if total_chunks > timeout_chunks:
                print()
                return ""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# OLLAMA — local AI brain (fully offline)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def check_ollama():
    try:
        r = requests.get("http://localhost:11434/api/tags", timeout=4)
        models = [m["name"] for m in r.json().get("models", [])]
        if not any(OLLAMA_MODEL in m for m in models):
            log("!", Y, f"Pulling {OLLAMA_MODEL} model (~600MB, first time only)...")
            subprocess.run(["ollama", "pull", OLLAMA_MODEL], check=True)
        log("✓", G, f"Ollama ready! Model: {OLLAMA_MODEL}")
        return True
    except requests.exceptions.ConnectionError:
        return False
    except Exception as e:
        log("✗", R, f"Ollama error: {e}")
        return False

def start_ollama():
    log("⚙", Y, "Starting Ollama...")
    subprocess.Popen(["ollama", "serve"],
                     stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    for i in range(8):
        time.sleep(2)
        if check_ollama():
            return True
        log("...", Y, f"Waiting for Ollama ({i*2+2}s)...")
    return False

def ask_ollama(history, user_text):
    history.append({"role": "user", "content": user_text})

    # Build prompt — tinyllama chat format
    prompt = f"<|system|>\n{SYSTEM_PROMPT}\n"
    for msg in history[-6:]:   # last 6 turns only (saves RAM on 2GB)
        role = "user" if msg["role"] == "user" else "assistant"
        prompt += f"<|{role}|>\n{msg['content']}\n"
    prompt += "<|assistant|>\n"

    log("🧠", B, "Thinking...")
    try:
        r = requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.75,
                "top_p": 0.9,
                "num_predict": 100,   # short replies = faster + less RAM
                "repeat_penalty": 1.15,
                "num_ctx": 1024       # small context window for 2GB RAM
            }
        }, timeout=35)

        reply = r.json().get("response", "").strip()
        if not reply:
            reply = "Hmm, I need a moment! Could you ask me again?"
        history.append({"role": "assistant", "content": reply})
        return reply

    except requests.exceptions.Timeout:
        return "Sorry, that took a bit too long for my robot brain! Try asking me something simpler."
    except Exception as e:
        log("✗", R, f"Ollama error: {e}")
        return "My circuits had a little hiccup! Try asking me again."

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HELPERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STOP_WORDS = ["shut down","shutdown","goodbye robot","stop robot",
              "power off","turn off","bye robot","exit robot"]

def wants_shutdown(text):
    return any(p in text.lower() for p in STOP_WORDS)

def has_wake_word(text):
    return True if not WAKE_WORD else WAKE_WORD.lower() in text.lower()

def beep(freq=520, dur=0.07):
    """Short feedback beep — tells user bot is processing."""
    try:
        t = np.linspace(0, dur, int(22050*dur), False)
        tone = (np.sin(2*np.pi*freq*t) * 0.12).astype(np.float32)
        sd.play(tone, samplerate=22050); sd.wait()
    except:
        pass

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def main():
    print(f"""
{M}{BOLD}╔══════════════════════════════════════════╗
║     BrainHack Robot  —  RPi 4B 2GB      ║
║  Offline · Ollama · Piper TTS · Vosk    ║
╚══════════════════════════════════════════╝{W}
""")

    # Start Ollama if not running
    if not check_ollama():
        if not start_ollama():
            log("✗", R, "Cannot start Ollama!")
            log("→", Y, "Install with: curl -fsSL https://ollama.ai/install.sh | sh")
            sys.exit(1)

    # Load speech recognition
    recognizer = load_vosk()

    # TTS status
    if os.path.exists(PIPER_VOICE):
        log("✓", G, "Piper voice loaded — human-like speech enabled!")
    else:
        log("!", Y, "Piper voice not found — using espeak (robot voice)")
        log("→", Y, "Run setup.sh to get natural human voice")

    print()
    log("✓", G, f"{BOLD}BrainHack is LIVE!{W}")
    print()

    history = []
    wake_active = WAKE_WORD is None
    time.sleep(0.3)

    # Startup greeting
    speak(
        "Hello there! I am BrainHack, your friendly robot guide for the BrainStorm Hackathon! "
        "I am super excited to be here with you all. "
        "Ask me anything about registration, prizes, schedule, or rules!"
    )

    if WAKE_WORD:
        log("💤", Y, f"Say '{WAKE_WORD}' to wake me up")

    # ── Conversation loop ─────────────────────────────────────────────────────
    while True:
        try:
            text = listen(recognizer)
            if not text:
                continue

            # Wake word
            if not wake_active:
                if has_wake_word(text):
                    wake_active = True
                    speak("Yes! I am here. What would you like to know?")
                continue

            # Shutdown
            if wants_shutdown(text):
                speak("It was so wonderful meeting everyone! Give BrainStorm your absolute best. Beep boop, powering down. Goodbye!")
                log("✓", G, "Shutdown. Bye!")
                break

            # Instant small talk — no LLM needed, saves time
            tl = text.lower().strip()
            quick = {
                frozenset(["hello","hi","hey","hi there","hello there"]):
                    "Hey, welcome! So glad you are here! I am BrainHack, your hackathon guide. What can I help you with?",
                frozenset(["thank you","thanks","thank you so much","thanks a lot","thank you very much"]):
                    "Aww, you are so welcome! That is what I am here for. Anything else I can help with?",
                frozenset(["who are you","what are you","your name","what is your name"]):
                    "I am BrainHack! Your official robot assistant for the BrainStorm Hackathon. Beep boop, at your service!",
                frozenset(["bye","goodbye","see you","see ya"]):
                    "Goodbye! It was great chatting with you. Best of luck at BrainStorm!",
            }
            matched = False
            for phrases, response in quick.items():
                if tl in phrases:
                    beep(600, 0.06)
                    speak(response)
                    matched = True
                    break

            if not matched:
                beep()  # feedback beep while processing
                reply = ask_ollama(history, text)
                speak(reply)

            if WAKE_WORD:
                wake_active = False
                log("💤", Y, f"Listening for: '{WAKE_WORD}'")

        except KeyboardInterrupt:
            print()
            speak("Shutting down. Good luck at BrainStorm, everyone!")
            log("✓", G, "Stopped. Bye!")
            break
        except Exception as e:
            log("✗", R, f"Error: {e}")
            time.sleep(1)

if __name__ == "__main__":
    main()
