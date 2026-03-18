#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════╗
║     BrainHack Master Server — Combined Edition          ║
║     Voice Bot + Maze AI + Robot Voice Control           ║
╠══════════════════════════════════════════════════════════╣
║  Features:                                               ║
║  → Answers hackathon questions (voice chatbot)          ║
║  → Controls maze robot via voice commands               ║
║  → Provides AI decisions to ESP32                       ║
║  → "Hello robot" / "Come here" → robot moves!          ║
║                                                          ║
║  Voice commands:                                         ║
║  "hello robot"     → robot greets and comes closer      ║
║  "come here"       → robot moves forward                ║
║  "stop robot"      → robot stops                        ║
║  "go left"         → robot turns left                   ║
║  "go right"        → robot turns right                  ║
║  "go back"         → robot reverses                     ║
║  "follow me"       → robot follows voice                ║
║  "dance"           → robot does happy dance             ║
╚══════════════════════════════════════════════════════════╝

Run: python3 ai_server.py
"""

import os, json, queue, time, sys, re, threading
import subprocess, logging, requests
from flask import Flask, request, jsonify

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# AUDIO CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SAMPLE_RATE = 44100
SPK_CARD    = 2    # hw:2,0 = 3.5mm speaker
MIC_CARD    = 3    # hw:3,0 = USB mic

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# AI CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VOSK_MODEL   = "model"
OLLAMA_URL   = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:1.5b"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HACKATHON INFO
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
HACKATHON_INFO = """
EVENT: BrainStorm Hackathon
UNIVERSITY: [Your University Name]
DATE: [e.g., April 12-13, 2025]
TIME: [e.g., 9:00 AM to 6:00 PM]
VENUE: [e.g., Main Auditorium, Block A]
THEME: [e.g., AI for Social Good]
TEAM SIZE: 2 to 4 members
PRIZES: 1st Rs.50000, 2nd Rs.30000, 3rd Rs.20000
CONTACT: brainstorm@university.edu
"""

SYSTEM_PROMPT = f"""You are BrainHack, a cheerful robot at BrainStorm Hackathon.
Reply in MAX 2 short sentences. Sound enthusiastic and friendly.
Never use bullet points or markdown. Never say you are AI.
HACKATHON FACTS: {HACKATHON_INFO}"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ROBOT STATE — shared between voice and ESP32
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
robot_state = {
    "command":     "none",   # current voice command for ESP32
    "mode":        "auto",   # auto=maze solving, manual=voice control
    "last_update": 0,
    "is_following": False,   # follow voice mode
}

decision_history = []

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# COLORS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
R="\033[91m"; G="\033[92m"; Y="\033[93m"; C="\033[96m"
B="\033[94m"; M="\033[95m"; W="\033[0m"; BOLD="\033[1m"

def log(icon, color, msg):
    print(f"{color}{BOLD}[{icon}]{W} {time.strftime('%H:%M:%S')} {msg}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TTS — speak out loud
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def speak(text):
    text = clean_text(text)
    if not text: return
    log("🔊", G, f"BrainHack: {text}")
    try:
        espeak = subprocess.Popen(
            ["espeak-ng", "-v", "en-us+f3",
             "-s", "150", "-p", "55", "-a", "200",
             "--stdout", text],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        aplay = subprocess.Popen(
            ["aplay", "-D", f"plughw:{SPK_CARD},0",
             "-f", "S16_LE", "-r", "22050", "-c", "1", "-q"],
            stdin=espeak.stdout, stderr=subprocess.DEVNULL)
        espeak.stdout.close()
        aplay.wait()
    except Exception as e:
        log("✗", R, f"TTS error: {e}")

def clean_text(text):
    text = re.sub(r'<\|.*?\|>', '', text)
    text = re.sub(r'\*+', '', text)
    text = re.sub(r'#+\s*', '', text)
    text = re.sub(r'[-•]\s+', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    sentences = re.split(r'(?<=[.!?])\s+', text)
    return ' '.join(sentences[:2])

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# VOICE COMMANDS — detect robot control words
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VOICE_COMMANDS = {
    # Wake commands — robot comes to you
    "hello robot":   ("COME", "Oh hello! I am coming to you right now!"),
    "hey robot":     ("COME", "Hey! Coming your way!"),
    "come here":     ("COME", "Sure! Moving toward you!"),
    "come to me":    ("COME", "On my way!"),
    "robot come":    ("COME", "Coming!"),

    # Stop commands
    "stop robot":    ("STOP", "Stopping! How can I help you?"),
    "stop":          ("STOP", "Stopped! What do you need?"),
    "freeze":        ("STOP", "Freezing in place!"),
    "halt":          ("STOP", "Halted!"),

    # Direction commands
    "go left":       ("LEFT",  "Turning left!"),
    "turn left":     ("LEFT",  "Turning left!"),
    "go right":      ("RIGHT", "Turning right!"),
    "turn right":    ("RIGHT", "Turning right!"),
    "go back":       ("BACK",  "Going backward!"),
    "reverse":       ("BACK",  "Reversing!"),
    "go forward":    ("FORWARD", "Moving forward!"),
    "move forward":  ("FORWARD", "Moving forward!"),

    # Mode commands
    "follow me":     ("FOLLOW", "Follow mode activated! I will follow your voice!"),
    "auto mode":     ("AUTO",   "Switching to automatic maze mode!"),
    "manual mode":   ("MANUAL", "Switching to manual voice control mode!"),

    # Fun commands
    "dance":         ("DANCE", "Lets dance! Beep boop boogie!"),
    "spin":          ("SPIN",  "Spinning around! Wheee!"),
    "wave":          ("WAVE",  "Waving hello to everyone!"),
}

def detect_voice_command(text):
    """Check if text contains a robot control command."""
    tl = text.lower().strip()
    for phrase, (cmd, response) in VOICE_COMMANDS.items():
        if phrase in tl:
            return cmd, response
    return None, None

def handle_voice_command(cmd, response):
    """Execute voice command — update robot state."""
    global robot_state
    robot_state["command"]     = cmd
    robot_state["last_update"] = time.time()

    if cmd == "FOLLOW":
        robot_state["is_following"] = True
        robot_state["mode"] = "manual"
    elif cmd == "AUTO":
        robot_state["mode"] = "auto"
        robot_state["is_following"] = False
    elif cmd == "MANUAL":
        robot_state["mode"] = "manual"
        robot_state["is_following"] = False
    else:
        robot_state["mode"] = "manual"

    log("🎮", M, f"Robot command: {cmd}")
    speak(response)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# QUICK REPLIES — instant responses
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
QUICK_REPLIES = {
    frozenset(["hello","hi","hey","hi there","hello there"]):
        "Hey! Welcome to BrainStorm! I am BrainHack your robot guide!",
    frozenset(["thank you","thanks","thank you so much"]):
        "You are so welcome! That is what I am here for!",
    frozenset(["who are you","what are you","your name"]):
        "I am BrainHack, the official AI robot for BrainStorm Hackathon!",
    frozenset(["bye","goodbye","see you"]):
        "Goodbye! Best of luck at BrainStorm! You are going to do amazing!",
    frozenset(["how are you","how are you doing"]):
        "I am doing fantastic! My circuits are buzzing with excitement!",
}

def get_quick_reply(text):
    tl = text.lower().strip()
    for phrases, reply in QUICK_REPLIES.items():
        if tl in phrases:
            return reply
    return None

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# OLLAMA — ask AI for reply
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def ask_ollama_chat(history, user_text):
    """For chatbot conversation."""
    history.append({"role": "user", "content": user_text})
    prompt = f"SYSTEM: {SYSTEM_PROMPT}\n\n"
    for msg in history[-2:]:
        role = "Human" if msg["role"] == "user" else "BrainHack"
        prompt += f"{role}: {msg['content']}\n"
    prompt += "BrainHack:"
    try:
        r = requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": 0.7,
                "num_predict": 40,
                "num_ctx": 128,
                "num_thread": 4,
                "stop": ["Human:", "SYSTEM:", "\n\n", "<|"]
            }
        }, timeout=30)
        reply = r.json().get("response", "").strip()
        reply = re.split(r'Human:|SYSTEM:|<\|', reply)[0].strip()
        reply = clean_text(reply)
        if not reply:
            reply = "Could you ask me that again please?"
        history.append({"role": "assistant", "content": reply})
        return reply
    except:
        return "My brain had a hiccup! Try again please."

def ask_ollama_maze(sensor_data, total_decisions):
    """For maze robot decisions."""
    prompt = f"""You are the AI brain of a maze solving robot.
SENSOR DATA: {sensor_data}
HISTORY: {total_decisions} total moves.
Distances in cm — 999=open, below 35=wall.
FL=Front-Left, FR=Front-Right, L=Left-scan, R=Right-scan, B=Back.
Reply ONLY one letter: L=turn-left, R=turn-right, B=reverse, F=forward.
Choose direction with MOST space. Nothing else."""
    try:
        r = requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_predict": 5,
                "num_ctx": 128,
                "temperature": 0.1,
                "num_thread": 4
            }
        }, timeout=5)
        reply = r.json().get("response", "").strip()
        for char in reply.upper():
            if char in ['L', 'R', 'B', 'F']:
                return char
        return None
    except Exception as e:
        log("!", Y, f"Ollama maze error: {e}")
        return None

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# VOSK VOICE RECOGNITION THREAD
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def voice_thread():
    """Continuously listen for voice commands and questions."""
    try:
        import sounddevice as sd
        from vosk import Model, KaldiRecognizer
    except ImportError:
        log("!", Y, "Vosk/sounddevice not installed — voice disabled")
        return

    if not os.path.exists(VOSK_MODEL):
        log("!", Y, "Vosk model missing — voice disabled")
        return

    logging.disable(logging.CRITICAL)
    log("⚙", C, "Loading voice model...")
    rec = KaldiRecognizer(Model(VOSK_MODEL), SAMPLE_RATE)
    log("✓", G, "Voice ready! Listening for commands...")

    history = []
    q = queue.Queue()
    silence = 0
    result_text = ""

    def callback(indata, frames, time_info, status):
        q.put(bytes(indata))

    speak("Hello everyone! I am BrainHack! Say hello robot to call me or ask me anything about BrainStorm!")

    try:
        with sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=8000,
            dtype='int16',
            channels=1,
            callback=callback,
            device=None
        ):
            while True:
                data = q.get()
                if rec.AcceptWaveform(data):
                    res = json.loads(rec.Result())
                    text = res.get("text", "").strip()
                    if text:
                        log("🎤", C, f"Heard: {text}")
                        process_voice(text, history)
                else:
                    partial = json.loads(
                        rec.PartialResult()).get("partial", "")
                    if partial:
                        print(f"\r{C}  > {partial}...{W}    ",
                              end="", flush=True)

    except Exception as e:
        log("✗", R, f"Voice error: {e}")

def process_voice(text, history):
    """Process voice input — command or question."""
    # Check for robot control command first
    cmd, response = detect_voice_command(text)
    if cmd:
        handle_voice_command(cmd, response)
        return

    # Check quick reply
    quick = get_quick_reply(text)
    if quick:
        speak(quick)
        return

    # Ask Ollama AI for hackathon question
    log("🧠", B, "Thinking...")
    reply = ask_ollama_chat(history, text)
    speak(reply)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# FLASK SERVER — ESP32 connects here
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
app = Flask(__name__)

@app.route('/ping', methods=['GET'])
def ping():
    return jsonify({
        "status": "ok",
        "message": "BrainHack Master Server ready!",
        "mode": robot_state["mode"]
    })

@app.route('/decide', methods=['POST'])
def decide():
    """ESP32 asks for maze navigation decision."""
    data          = request.json
    sensor_data   = data.get('sensors', '')
    total_decisions = data.get('decisions', 0)
    ai_decisions  = data.get('ai_decisions', 0)

    log("📡", C, f"ESP32 sensors: {sensor_data}")

    # Check if there is a voice command pending
    cmd = robot_state.get("command", "none")
    cmd_age = time.time() - robot_state.get("last_update", 0)

    # Voice command overrides maze AI (if fresh < 3 seconds)
    if cmd != "none" and cmd_age < 3.0:
        action = map_command_to_action(cmd)
        log("🎮", M, f"Voice override: {cmd} → {action}")
        robot_state["command"] = "none"  # clear command
        return jsonify({
            "action": action,
            "reason": f"Voice command: {cmd}",
            "time_ms": 0,
            "mode": "voice_control"
        })

    # Auto maze mode — ask Ollama
    if robot_state["mode"] == "auto":
        t_start = time.time()
        action = ask_ollama_maze(sensor_data, total_decisions)
        t_ms = int((time.time() - t_start) * 1000)

        reason = "Ollama AI"
        if not action:
            action = local_fallback(sensor_data)
            reason = "Local fallback"

        decision_history.append({
            "sensors": sensor_data,
            "action": action,
            "reason": reason,
            "time_ms": t_ms
        })

        log("🧠", B, f"Maze decision: {action} ({reason}) {t_ms}ms")
        return jsonify({
            "action": action,
            "reason": reason,
            "time_ms": t_ms,
            "mode": "auto"
        })

    # Manual mode — wait for voice command
    return jsonify({
        "action": "F",
        "reason": "Manual mode — waiting for voice",
        "time_ms": 0,
        "mode": "manual"
    })

@app.route('/command', methods=['GET'])
def get_command():
    """ESP32 polls for latest voice command."""
    cmd = robot_state.get("command", "none")
    cmd_age = time.time() - robot_state.get("last_update", 0)

    if cmd != "none" and cmd_age < 3.0:
        action = map_command_to_action(cmd)
        robot_state["command"] = "none"
        return jsonify({
            "command": cmd,
            "action": action,
            "has_command": True
        })
    return jsonify({
        "command": "none",
        "action": "F",
        "has_command": False
    })

@app.route('/status', methods=['GET'])
def status():
    """Get robot status."""
    return jsonify({
        "mode": robot_state["mode"],
        "command": robot_state["command"],
        "is_following": robot_state["is_following"],
        "total_decisions": len(decision_history),
        "last_decisions": decision_history[-5:]
    })

@app.route('/history', methods=['GET'])
def history():
    return jsonify({
        "total": len(decision_history),
        "decisions": decision_history[-10:]
    })

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HELPERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def map_command_to_action(cmd):
    """Convert voice command to ESP32 action letter."""
    mapping = {
        "COME":    "F",
        "FORWARD": "F",
        "STOP":    "S",
        "LEFT":    "L",
        "RIGHT":   "R",
        "BACK":    "B",
        "FOLLOW":  "F",
        "DANCE":   "D",
        "SPIN":    "D",
        "WAVE":    "W",
        "AUTO":    "A",
        "MANUAL":  "M",
    }
    return mapping.get(cmd, "F")

def local_fallback(sensor_data):
    """Fast local decision if Ollama too slow."""
    l = float(re.search(r'L:([\d.]+)', sensor_data).group(1)) \
        if re.search(r'L:([\d.]+)', sensor_data) else 999
    r = float(re.search(r'R:([\d.]+)', sensor_data).group(1)) \
        if re.search(r'R:([\d.]+)', sensor_data) else 999
    b = float(re.search(r'B:([\d.]+)', sensor_data).group(1)) \
        if re.search(r'B:([\d.]+)', sensor_data) else 999
    if l > r and l > 30: return 'L'
    if r > 30:           return 'R'
    if b > 35:           return 'B'
    return 'L' if l >= r else 'R'

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
if __name__ == '__main__':
    print(f"""
{M}{BOLD}
╔══════════════════════════════════════════════════════════╗
║     BrainHack Master Server — Starting                  ║
║     Voice Bot + Maze AI + Robot Control                 ║
╚══════════════════════════════════════════════════════════╝
{W}""")
    log("⚙", C, f"Ollama model: {OLLAMA_MODEL}")
    log("⚙", C, "Starting voice thread...")

    # Start voice recognition in background
    vt = threading.Thread(target=voice_thread, daemon=True)
    vt.start()

    log("⚙", C, "Starting Flask server on port 5000...")
    log("✓", G, "Server ready!")
    print()
    log("→", Y, "Voice commands:")
    log("→", Y, "  'hello robot' or 'come here' → robot moves toward you")
    log("→", Y, "  'stop robot'                 → robot stops")
    log("→", Y, "  'go left/right/back'         → robot turns")
    log("→", Y, "  'follow me'                  → robot follows voice")
    log("→", Y, "  'auto mode'                  → maze solving mode")
    print()

    import logging as fl_log
    fl_log.getLogger('werkzeug').setLevel(fl_log.ERROR)
    app.run(host='0.0.0.0', port=5000, debug=False)
