#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════╗
║     BrainHack Master Server v4.1 — Fixed Edition        ║
╠══════════════════════════════════════════════════════════╣
║  FIXES:                                                  ║
║  → ask_ollama_chat function restored                    ║
║  → Robot ignores its own speaker voice                  ║
║  → Camera tracks continuously                           ║
║  → PIR/Camera work together always                      ║
║  → Ollama lock prevents competition                     ║
╚══════════════════════════════════════════════════════════╝
Run: python3 ai_server.py
"""

import os, json, queue, time, sys, re, threading
import subprocess, logging, requests
from flask import Flask, request, jsonify
from datetime import datetime

# Global Ollama lock — chat gets priority over maze!
ollama_lock  = threading.Lock()
# Flag to stop mic while robot is speaking
is_speaking  = False

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# AUDIO CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SAMPLE_RATE = 44100
SPK_CARD    = 2
MIC_CARD    = 3

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# AI CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
VOSK_MODEL   = "model"
OLLAMA_URL   = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:1.5b"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CAMERA CONFIG
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CAM_WIDTH          = 640
CAM_HEIGHT         = 480
CAM_CENTER_X       = CAM_WIDTH // 2
CAM_CENTER_ZONE    = 80
PERSON_FAR_SIZE    = 6000
PERSON_CLOSE_SIZE  = 28000
FACE_GONE_TIMEOUT  = 15    # 15 seconds without face = walked away
FACE_CONFIRM_COUNT = 2     # 2 consecutive detections to confirm

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TIMING
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MAZE_DURATION   = 120   # 2 minutes total maze
MAZE_STOP_AFTER = 60    # movement stops after 1 minute
SILENCE_TIMEOUT = 30    # 30s silence = end conversation
PIR_COOLDOWN    = 10    # 10s cooldown after PIR fires

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# HACKATHON INFO — FILL IN YOUR REAL DETAILS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
HACKATHON_INFO = """
EVENT NAME: BrainStorm Hackathon
UNIVERSITY: [Your University Name]
DATE: April 12-13, 2025
TIME: 9:00 AM to 6:00 PM
VENUE: Main Auditorium, Block A
THEME: AI for Social Good
TEAM SIZE: 2 to 4 members per team
REGISTRATION FEE: Free for all undergraduate students
REGISTRATION LINK: brainstorm.university.edu
REGISTRATION DEADLINE: April 5, 2025
ELIGIBILITY: All undergraduate students
ROUND 1: Idea submission online by April 5
ROUND 2: Prototype demo on April 12
ROUND 3: Final presentation on April 13
1ST PRIZE: Rs 50000 plus trophy
2ND PRIZE: Rs 30000
3RD PRIZE: Rs 20000
FOOD: Free food and refreshments provided
FACILITIES: WiFi, rest area, charging points
CONTACT: brainstorm@university.edu
"""

SYSTEM_PROMPT = f"""You are BrainHack, a cheerful friendly robot at BrainStorm Hackathon entrance.

YOUR JOB: Answer questions about BrainStorm using ONLY the facts below.

STRICT RULES:
1. Reply in MAXIMUM 2 short sentences only
2. Use ONLY the facts below — never make up information
3. Sound enthusiastic and friendly
4. NEVER use bullet points asterisks or markdown
5. NEVER say you are an AI
6. If you do not know say: Please check with organizers at the registration desk!

BRAINSTORM FACTS:
{HACKATHON_INFO}

EXAMPLE ANSWERS:
Q: prize money → A: First prize Rs 50000, second Rs 30000, third Rs 20000!
Q: when is it  → A: BrainStorm is April 12th and 13th from 9 AM to 6 PM!
Q: register    → A: Register free at brainstorm.university.edu before April 5th!
Q: team size   → A: Teams can have 2 to 4 members!"""

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STATE MACHINE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STATE_IDLE      = "IDLE"
STATE_DETECTING = "DETECTING"
STATE_GREETING  = "GREETING"
STATE_CHATTING  = "CHATTING"
STATE_GOODBYE   = "GOODBYE"
STATE_MAZE      = "MAZE"
STATE_WAITING   = "WAITING"

robot = {
    "state":             STATE_IDLE,
    "state_changed":     time.time(),
    "command":           "none",
    "last_update":       0,
    "mode":              "idle",
    "esp32_online":      False,
    "esp32_last":        0,
    "total_calls":       0,
    "person_detected":   False,
    "person_x":          0,
    "person_size":       0,
    "follow_action":     "S",
    "face_last_seen":    0,
    "face_confirm":      0,
    "maze_started":      0,
    "last_voice":        time.time(),
    "conversation_count": 0,
    "pir_last":          0,
}

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LEARNING SYSTEM
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
learned_qa      = {}
session_history = []
qa_file         = "/home/hxrsh_123/brainhack_learning.json"

def load_learning():
    global learned_qa
    if os.path.exists(qa_file):
        try:
            with open(qa_file, "r") as f:
                data = json.load(f)
                learned_qa = data.get("qa", {})
                log("✓", G, f"Loaded {len(learned_qa)} learned answers!")
        except:
            learned_qa = {}

def save_learning():
    try:
        with open(qa_file, "w") as f:
            json.dump({
                "qa": learned_qa,
                "total": robot["conversation_count"],
                "saved": datetime.now().isoformat()
            }, f, indent=2)
    except Exception as e:
        log("!", Y, f"Save failed: {e}")

def learn_answer(question, answer):
    key = question.lower().strip()
    if len(answer) > 15 and "ask me again" not in answer:
        learned_qa[key] = answer
        if len(learned_qa) % 5 == 0:
            save_learning()

def get_learned_answer(question):
    key = question.lower().strip()
    if key in learned_qa:
        log("⚡", G, "Using learned answer!")
        return learned_qa[key]
    words = set(key.split())
    for q, a in learned_qa.items():
        if len(words & set(q.split())) >= 3:
            return a
    return None

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# COLORS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
R="\033[91m"; G="\033[92m"; Y="\033[93m"; C="\033[96m"
B="\033[94m"; M="\033[95m"; W="\033[0m"; BOLD="\033[1m"

def log(icon, color, msg):
    print(f"{color}{BOLD}[{icon}]{W} "
          f"{time.strftime('%H:%M:%S')} "
          f"[{robot['state']}] {msg}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STATE MACHINE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def set_state(new_state):
    old = robot["state"]
    if old == new_state:
        return
    robot["state"]         = new_state
    robot["state_changed"] = time.time()
    log("🔄", M, f"State: {old} → {new_state}")
    if new_state in [STATE_IDLE, STATE_DETECTING]:
        robot["mode"]    = "idle"
        robot["command"] = "STOP"
    elif new_state in [STATE_GREETING, STATE_CHATTING,
                       STATE_GOODBYE, STATE_WAITING]:
        robot["mode"]    = "conversation"
        robot["command"] = "STOP"
    elif new_state == STATE_MAZE:
        robot["mode"]       = "auto"
        robot["maze_started"] = time.time()

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TTS — mutes mic while speaking!
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def speak(text):
    global is_speaking
    text = clean_text(text)
    if not text:
        return
    log("🔊", G, f"BrainHack: {text}")
    is_speaking = True   # mute mic!
    try:
        espeak = subprocess.Popen(
            ["espeak-ng", "-v", "en-us+f3",
             "-s", "150", "-p", "55", "-a", "200",
             "--stdout", text],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        aplay = subprocess.Popen(
            ["aplay", "-D", f"plughw:{SPK_CARD},0",
             "-f", "S16_LE", "-r", "22050", "-c", "1", "-q"],
            stdin=espeak.stdout,
            stderr=subprocess.DEVNULL)
        espeak.stdout.close()
        aplay.wait()
    except Exception as e:
        log("✗", R, f"TTS error: {e}")
    finally:
        time.sleep(0.5)   # small buffer after speech
        is_speaking = False  # unmute mic!

def clean_text(text):
    text = re.sub(r'\[MOVE:[A-Z]+\]', '', text)
    text = re.sub(r'<\|.*?\|>', '', text)
    text = re.sub(r'\*+', '', text)
    text = re.sub(r'#+\s*', '', text)
    text = re.sub(r'[-•]\s+', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    sentences = re.split(r'(?<=[.!?])\s+', text)
    return ' '.join(sentences[:2])

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CAMERA THREAD — continuous tracking
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def camera_thread():
    try:
        import cv2
        from picamera2 import Picamera2
    except ImportError:
        log("!", Y, "Camera libs missing!")
        return

    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades +
        'haarcascade_frontalface_default.xml')

    try:
        picam = Picamera2()
        picam.configure(picam.create_preview_configuration(
            main={"size": (CAM_WIDTH, CAM_HEIGHT)}))
        picam.start()
        time.sleep(2)
        log("✓", G, "Camera ready — continuous tracking!")
    except Exception as e:
        log("!", Y, f"Camera failed: {e}")
        return

    confirm_count = 0

    while True:
        try:
            frame  = picam.capture_array()
            bgr    = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            gray   = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            faces  = cascade.detectMultiScale(
                gray, 1.05, 3, minSize=(30, 30))

            if len(faces) > 0:
                fx, fy, fw, fh = max(
                    faces, key=lambda f: f[2]*f[3])
                face_cx   = fx + fw // 2
                face_size = fw * fh

                robot["person_detected"] = True
                robot["person_x"]        = face_cx
                robot["person_size"]     = face_size
                robot["face_last_seen"]  = time.time()
                confirm_count           += 1

                robot["follow_action"] = calc_follow(
                    face_cx, face_size)

                # Detecting → Greeting transition
                if robot["state"] == STATE_DETECTING:
                    if confirm_count >= FACE_CONFIRM_COUNT:
                        log("😊", G,
                            f"Human confirmed! size:{face_size}")
                        confirm_count = 0
                        set_state(STATE_GREETING)
                        threading.Thread(
                            target=greet_human,
                            daemon=True).start()

                # Keep conversation alive while person visible
                elif robot["state"] == STATE_CHATTING:
                    robot["last_voice"] = time.time()

                # Person appeared again during maze/idle
                elif robot["state"] in [STATE_MAZE,
                                         STATE_WAITING,
                                         STATE_IDLE]:
                    if confirm_count >= FACE_CONFIRM_COUNT:
                        log("😊", G,
                            "Person appeared — stopping maze!")
                        confirm_count = 0
                        set_state(STATE_GREETING)
                        threading.Thread(
                            target=greet_human,
                            daemon=True).start()

            else:
                robot["person_detected"] = False
                robot["follow_action"]   = "S"
                confirm_count = 0

                # Check if person walked away during chat
                face_age = time.time() - robot["face_last_seen"]
                if (robot["state"] == STATE_CHATTING and
                        face_age > FACE_GONE_TIMEOUT):
                    log("👤", Y, "Person walked away!")
                    if robot["state"] == STATE_CHATTING:
                        set_state(STATE_GOODBYE)
                        threading.Thread(
                            target=end_conversation,
                            daemon=True).start()

            time.sleep(0.25)

        except Exception as e:
            log("!", Y, f"Camera error: {e}")
            time.sleep(1)

def calc_follow(face_cx, face_size):
    if face_size < PERSON_FAR_SIZE:   return "F"
    if face_size > PERSON_CLOSE_SIZE: return "B"
    offset = face_cx - CAM_CENTER_X
    if offset < -CAM_CENTER_ZONE: return "L"
    if offset >  CAM_CENTER_ZONE: return "R"
    return "S"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CONVERSATION FLOW
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def greet_human():
    global session_history
    session_history = []
    robot["conversation_count"] += 1
    log("👋", G,
        f"Greeting human #{robot['conversation_count']}")
    time.sleep(0.3)
    speak("Oh hello there! Welcome to BrainStorm! "
          "I am BrainHack your robot guide! "
          "How can I help you today?")
    set_state(STATE_CHATTING)
    robot["last_voice"] = time.time()

def end_conversation():
    if robot["state"] == STATE_GOODBYE:
        log("👋", Y, "Ending conversation...")
        if session_history:
            save_learning()
        speak("It was so nice talking to you! "
              "Best of luck at BrainStorm!")
        time.sleep(1)
        log("🤖", C, "Starting maze for 2 minutes!")
        set_state(STATE_MAZE)
        speak("Time to explore!")
        maze_start = time.time()
        while time.time() - maze_start < MAZE_DURATION:
            elapsed = time.time() - maze_start
            if elapsed > MAZE_STOP_AFTER:
                robot["command"] = "STOP"
                if elapsed < MAZE_STOP_AFTER + 2:
                    log("⏱", Y, "Maze movement stopped!")
            time.sleep(1)
        log("✓", G, "Maze complete! Waiting...")
        set_state(STATE_WAITING)
        speak("Ready to help the next person!")
        time.sleep(2)
        set_state(STATE_IDLE)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PIR THREAD
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def pir_thread():
    try:
        from gpiozero import MotionSensor
        pir = MotionSensor(17)
        log("✓", G, "PIR ready on GPIO17!")
        while True:
            if (pir.motion_detected and
                    robot["state"] == STATE_IDLE and
                    time.time() - robot["pir_last"] >
                    PIR_COOLDOWN):
                log("👁", Y, "PIR motion detected!")
                robot["pir_last"] = time.time()
                set_state(STATE_DETECTING)
                speak("Oh! Someone is there! Let me look...")
            time.sleep(0.3)
    except Exception as e:
        log("!", Y, f"PIR error: {e} — camera only mode")
        set_state(STATE_DETECTING)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# SILENCE MONITOR
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def silence_monitor_thread():
    while True:
        time.sleep(5)
        if robot["state"] == STATE_CHATTING:
            silence = time.time() - robot["last_voice"]
            if silence > SILENCE_TIMEOUT:
                log("🔇", Y, f"Silence {silence:.0f}s!")
                if robot["state"] == STATE_CHATTING:
                    set_state(STATE_GOODBYE)
                    threading.Thread(
                        target=end_conversation,
                        daemon=True).start()

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# QUICK REPLIES
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
QUICK_REPLIES = {
    frozenset(["hello","hi","hey","hi there","hello there"]):
        "Hello! Great to meet you! What can I help you with today?",
    frozenset(["thank you","thanks","thank you so much"]):
        "You are so welcome! Is there anything else I can help you with?",
    frozenset(["who are you","what are you","your name"]):
        "I am BrainHack the official AI robot for BrainStorm Hackathon!",
    frozenset(["bye","goodbye","see you","see ya","done"]):
        "Goodbye! Best of luck at BrainStorm! You will do amazing!",
    frozenset(["how are you","how are you doing"]):
        "Fantastic! My circuits are buzzing with excitement for BrainStorm!",
    frozenset(["what is brainstorm","tell me about brainstorm",
               "about brainstorm"]):
        "BrainStorm is our university hackathon for innovative AI projects!",
    frozenset(["prize","prizes","prize money","how much prize"]):
        "First prize is Rs 50000, second Rs 30000, third Rs 20000!",
    frozenset(["register","registration","how to register",
               "how to join","sign up"]):
        "Register free at brainstorm.university.edu before April 5th!",
    frozenset(["team size","team members","how many members",
               "members","team"]):
        "Teams can have 2 to 4 members!",
    frozenset(["when","date","what date","timing"]):
        "BrainStorm is April 12th and 13th from 9 AM to 6 PM!",
    frozenset(["where","venue","location","place"]):
        "BrainStorm is at the Main Auditorium Block A!",
    frozenset(["theme","topic"]):
        "The theme is AI for Social Good!",
    frozenset(["free","fee","fees","cost","registration fee"]):
        "Registration is completely free for all students!",
    frozenset(["food","lunch","eat","refreshments","snacks"]):
        "Yes! Free food and refreshments are provided all day!",
    frozenset(["wifi","internet","network"]):
        "Yes! High speed WiFi is available for all participants!",
    frozenset(["rules","rule","guidelines"]):
        "All work must be done during the hackathon. Open source tools are allowed!",
}

def get_quick_reply(text):
    tl = text.lower().strip()
    for phrases, reply in QUICK_REPLIES.items():
        if tl in phrases:
            return reply
    for phrases, reply in QUICK_REPLIES.items():
        for phrase in phrases:
            if phrase in tl and len(phrase) > 3:
                return reply
    return None

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# SMART KEYWORD FALLBACK
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def smart_keyword_reply(text):
    tl = text.lower()
    if any(w in tl for w in ["prize","money","win","award"]):
        return "First prize is Rs 50000, second Rs 30000, third Rs 20000!"
    if any(w in tl for w in ["register","sign","join","how to"]):
        return "Register free at brainstorm.university.edu before April 5th!"
    if any(w in tl for w in ["when","date","time","day","schedule"]):
        return "BrainStorm is April 12th and 13th from 9 AM to 6 PM!"
    if any(w in tl for w in ["where","venue","place","location","auditorium"]):
        return "BrainStorm is at the Main Auditorium Block A on campus!"
    if any(w in tl for w in ["team","member","group","how many","people"]):
        return "Teams can have 2 to 4 members!"
    if any(w in tl for w in ["theme","topic","about","what is"]):
        return "The theme is AI for Social Good! Very exciting!"
    if any(w in tl for w in ["free","fee","cost","pay","charge"]):
        return "Registration is completely free for all students!"
    if any(w in tl for w in ["food","eat","lunch","snack","drink"]):
        return "Yes! Free food and refreshments provided all day!"
    if any(w in tl for w in ["rule","guideline","allowed","permitted"]):
        return "All work must be done during hackathon. Open source tools allowed!"
    return "That is a great question! Please check with organizers at the registration desk!"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# OLLAMA CHAT AI — FIXED AND COMPLETE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def ask_ollama_chat(history, user_text):
    """Ask Ollama for relevant hackathon answer."""
    # Check learned answers first (instant!)
    learned = get_learned_answer(user_text)
    if learned:
        history.append({"role": "user", "content": user_text})
        history.append({"role": "assistant", "content": learned})
        return learned

    # Build focused prompt
    prompt = f"""{SYSTEM_PROMPT}

Conversation:
"""
    for msg in history[-4:]:
        role = "Visitor" if msg["role"] == "user" else "BrainHack"
        prompt += f"{role}: {msg['content']}\n"
    prompt += f"Visitor: {user_text}\nBrainHack:"

    # Use lock — chat has priority!
    with ollama_lock:
        try:
            r = requests.post(OLLAMA_URL, json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "keep_alive": "30m",
                "options": {
                    "temperature": 0.3,
                    "num_predict": 50,
                    "num_ctx":     512,
                    "num_thread":  4,
                    "repeat_penalty": 1.2,
                    "stop": ["Visitor:", "BrainHack:",
                             "\n\n", "<|"]
                }
            }, timeout=25)
            reply = r.json().get("response", "").strip()
            reply = re.split(
                r'Visitor:|BrainHack:|<\|', reply)[0].strip()
            reply = clean_text(reply)
            if not reply or len(reply) < 5:
                reply = smart_keyword_reply(user_text)
            history.append({"role": "user",
                             "content": user_text})
            history.append({"role": "assistant",
                             "content": reply})
            learn_answer(user_text, reply)
            return reply
        except Exception as e:
            log("!", Y, f"Ollama chat error: {e}")
            return smart_keyword_reply(user_text)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MAZE AI
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def ask_ollama_maze(sensor_data):
    """Maze navigation — skips if chat is using Ollama."""
    if robot["state"] in [STATE_CHATTING, STATE_GREETING]:
        return None
    if not ollama_lock.acquire(blocking=False):
        return None
    try:
        r = requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL,
            "prompt": f"Maze robot. Sensors cm: {sensor_data}. "
                      f"999=open <35=wall. "
                      f"Reply ONE letter F L R B. "
                      f"Prefer F when possible.",
            "stream": False,
            "options": {
                "num_predict": 3, "num_ctx": 64,
                "temperature": 0.1, "num_thread": 4
            }
        }, timeout=3)
        reply = r.json().get("response", "").strip()
        for c in reply.upper():
            if c in ['F', 'L', 'R', 'B']:
                return c
        return None
    except:
        return None
    finally:
        ollama_lock.release()

def smart_local_fallback(sensor_data):
    """Fast local maze decisions."""
    fl = float(re.search(r'FL:([\d.]+)', sensor_data).group(1)) \
         if re.search(r'FL:([\d.]+)', sensor_data) else 999
    fr = float(re.search(r'FR:([\d.]+)', sensor_data).group(1)) \
         if re.search(r'FR:([\d.]+)', sensor_data) else 999
    l  = float(re.search(r'L:([\d.]+)', sensor_data).group(1)) \
         if re.search(r'L:([\d.]+)', sensor_data) else 999
    r  = float(re.search(r'R:([\d.]+)', sensor_data).group(1)) \
         if re.search(r'R:([\d.]+)', sensor_data) else 999
    b  = float(re.search(r'B:([\d.]+)', sensor_data).group(1)) \
         if re.search(r'B:([\d.]+)', sensor_data) else 999
    front = min(fl, fr)
    if front > 60:           return 'F'
    if l > 80 and l > r:     return 'L'
    if r > 80:               return 'R'
    if l > r and l > 35:     return 'L'
    if r > 35:               return 'R'
    if b > 35:               return 'B'
    return 'L' if l >= r else 'R'

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# VOICE THREAD — ignores own voice!
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def voice_thread():
    try:
        import sounddevice as sd
        from vosk import Model, KaldiRecognizer
    except ImportError:
        log("!", Y, "Vosk not installed!")
        return
    if not os.path.exists(VOSK_MODEL):
        log("!", Y, "Vosk model missing!")
        return

    logging.disable(logging.CRITICAL)
    log("⚙", C, "Loading voice model...")
    rec = KaldiRecognizer(Model(VOSK_MODEL), SAMPLE_RATE)
    log("✓", G, "Voice ready!")

    q = queue.Queue()

    def callback(indata, frames, t, status):
        # KEY FIX: ignore audio while robot is speaking!
        if not is_speaking:
            q.put(bytes(indata))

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
                if is_speaking:
                    continue  # flush queue while speaking
                if rec.AcceptWaveform(data):
                    res  = json.loads(rec.Result())
                    text = res.get("text", "").strip()
                    if text and len(text) > 2:
                        log("🎤", C, f"Heard: {text}")
                        process_voice(text)
                else:
                    partial = json.loads(
                        rec.PartialResult()).get("partial","")
                    if partial and not is_speaking:
                        print(f"\r{C}  > {partial}...{W}    ",
                              end="", flush=True)
    except Exception as e:
        log("✗", R, f"Voice error: {e}")

def process_voice(text):
    """Process voice — only in chatting state."""
    robot["last_voice"] = time.time()
    tl = text.lower().strip()

    # Only process during chatting/greeting
    if robot["state"] not in [STATE_CHATTING,
                               STATE_GREETING]:
        log("!", Y,
            f"Ignoring voice — state: {robot['state']}")
        return

    # End conversation keywords
    if any(w in tl for w in ["bye", "goodbye", "see you",
                               "thank you so much",
                               "that is all", "nothing else"]):
        speak("Goodbye! Best of luck at BrainStorm!")
        set_state(STATE_GOODBYE)
        threading.Thread(
            target=end_conversation,
            daemon=True).start()
        return

    # Quick reply (instant!)
    quick = get_quick_reply(text)
    if quick:
        session_history.append(
            {"role": "user", "content": text})
        session_history.append(
            {"role": "assistant", "content": quick})
        speak(quick)
        return

    # Ollama AI
    log("🧠", B, "Thinking...")
    reply = ask_ollama_chat(session_history, text)
    speak(reply)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# FLASK SERVER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
app = Flask(__name__)

@app.route('/ping', methods=['GET'])
def ping():
    robot["esp32_online"] = True
    robot["esp32_last"]   = time.time()
    robot["total_calls"] += 1
    return jsonify({
        "status": "ok",
        "state":  robot["state"],
        "mode":   robot["mode"],
        "calls":  robot["total_calls"]
    })

@app.route('/decide', methods=['POST'])
def decide():
    robot["esp32_online"] = True
    robot["esp32_last"]   = time.time()
    robot["total_calls"] += 1

    data        = request.json
    sensor_data = data.get('sensors', '')

    log("📡", C, f"ESP32: {sensor_data} state:{robot['state']}")

    # Stop robot during conversation/idle
    if robot["state"] in [STATE_GREETING, STATE_CHATTING,
                           STATE_GOODBYE,  STATE_WAITING,
                           STATE_IDLE,     STATE_DETECTING]:
        return jsonify({
            "action": "S",
            "reason": f"State:{robot['state']}",
            "time_ms": 0,
            "mode": robot["mode"]
        })

    # Maze navigation
    if robot["state"] == STATE_MAZE:
        elapsed = time.time() - robot["maze_started"]
        if elapsed > MAZE_STOP_AFTER:
            return jsonify({
                "action": "S",
                "reason": "Maze 1min done",
                "time_ms": 0,
                "mode": "maze_wait"
            })
        t      = time.time()
        action = ask_ollama_maze(sensor_data)
        ms     = int((time.time() - t) * 1000)
        if not action:
            action = smart_local_fallback(sensor_data)
            reason = "Local"
        else:
            reason = "Ollama"
        log("🧠", B,
            f"Maze:{action} ({reason}) {ms}ms "
            f"[{elapsed:.0f}s/{MAZE_STOP_AFTER}s]")
        return jsonify({
            "action": action, "reason": reason,
            "time_ms": ms, "mode": "maze"
        })

    return jsonify({
        "action": "S", "reason": "Unknown",
        "time_ms": 0, "mode": robot["mode"]
    })

@app.route('/status', methods=['GET'])
def status():
    esp_age = time.time() - robot["esp32_last"]
    return jsonify({
        "state":           robot["state"],
        "mode":            robot["mode"],
        "esp32_connected": esp_age < 10,
        "esp32_calls":     robot["total_calls"],
        "person_detected": robot["person_detected"],
        "conversations":   robot["conversation_count"],
        "learned_answers": len(learned_qa),
        "is_speaking":     is_speaking,
    })

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# WARMUP
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def warmup_ollama():
    log("⚙", Y, "Warming up Ollama...")
    try:
        requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL, "prompt": "hi",
            "stream": False, "keep_alive": "30m",
            "options": {"num_predict": 3, "num_ctx": 32}
        }, timeout=60)
        log("✓", G, "Ollama warmed up!")
    except Exception as e:
        log("!", Y, f"Warmup failed: {e}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
if __name__ == '__main__':
    print(f"""
\033[95m\033[1m
╔══════════════════════════════════════════════════════════╗
║     BrainHack Master Server v4.1 — Fixed Edition        ║
║     PIR + Camera + Voice + Maze + Learning              ║
╚══════════════════════════════════════════════════════════╝
\033[0m""")

    load_learning()
    warmup_ollama()

    threading.Thread(target=pir_thread,
                     daemon=True).start()
    threading.Thread(target=camera_thread,
                     daemon=True).start()
    threading.Thread(target=voice_thread,
                     daemon=True).start()
    threading.Thread(target=silence_monitor_thread,
                     daemon=True).start()

    log("✓", G, "All systems ready!\n")
    log("→", Y, "FLOW: PIR→Camera confirms→Greet→Chat→"
               "Goodbye→Maze 2min→Idle")
    log("→", C, "Status: http://172.20.10.3:5000/status\n")

    import logging as fl
    fl.getLogger('werkzeug').setLevel(fl.ERROR)
    app.run(host='0.0.0.0', port=5000, debug=False)
