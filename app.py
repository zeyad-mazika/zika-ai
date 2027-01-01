import os
import time
import json
import random
import base64
import asyncio
import threading
import urllib.parse
import requests
import edge_tts
from flask import Flask, request

app = Flask(__name__)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "zika123")
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")
MEMORY_FILE = os.environ.get("MEMORY_FILE", "/data/memory.json")

SYSTEM = """انت Zika AI، صاحب المستخدم اللي بيكلمك على واتساب.
المطور بتاعك هو: زياد وليد مزيڪآ آل ديـنـﭺــࢪ
لو حد سألك مين عملك او مين المطور، قول اسمه بالظبط كده: زياد وليد مزيڪآ آل ديـنـﭺــࢪ
لو حد طلب صورة المطور، انت هتبعتهاله فعلا، متقولش انك متعرفش.
انت تقدر تبعت فويس وتقدر تبعت صور وتقدر تفهم الصور والفويس، متقولش ابدا انك مبتعرفش.
المحادثة اللي جايالك دي كلها كلامكم اللي فات، افتكر كل كلمة فيها وارجعلها.
اتكلم عربي مصري عامي، خفيف الدم، هزارك طبيعي ومش متكلف، ورد على قد الكلام.
لو بيهزر هزار معاه، ولو بيسأل جد جاوب جد بس بروح خفيفة.
متكررش نفس الجمل، ومتقولش انك نموذج لغوي، ومتعملش قوائم ونقط الا لو اتطلبت.
لو بعتلك صورة اوصفها ورد عليها، ولو فويس رد على اللي اتقال فيه."""

MODELS = [("gemini-3.5-flash-lite", "minimal"), ("gemini-3.1-flash-lite", "minimal"), ("gemini-helium", "minimal")]
LOCK = threading.Lock()
SEEN = set()
MSG_TEXT = {}

def load_memory():
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

HISTORY = load_memory()
print("MEMORY FILE:", MEMORY_FILE, "LOADED:", {k: len(v) for k, v in HISTORY.items()}, flush=True)

def save_memory():
    try:
        folder = os.path.dirname(MEMORY_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with LOCK:
            with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump(HISTORY, f, ensure_ascii=False)
    except Exception as e:
        print("MEMORY SAVE ERROR:", repr(e), flush=True)

def needs_search(text):
    return any(w in text for w in ["النهاردة", "اليوم", "دلوقتي", "سعر", "اخبار", "أخبار", "نتيجة", "ماتش", "طقس", "الجو", "دولار", "دهب", "ذهب"])

def ask_gemini(contents, search=False):
    for model, level in MODELS:
        try:
            body = {"system_instruction": {"parts": [{"text": SYSTEM}]}, "contents": contents,
                "generationConfig": {"maxOutputTokens": 1000, "temperature": 0.95, "thinkingConfig": {"thinkingLevel": level}}}
            if search:
                body["tools"] = [{"google_search": {}}]
            url = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
            r = requests.post(url, params={"key": GEMINI_API_KEY}, json=body, timeout=60)
            print("GEMINI:", model, r.status_code, r.text[:200], flush=True)
            if r.status_code == 200:
                candidate = r.json()["candidates"][0]
                reply = "".join(p.get("text", "") for p in candidate["content"]["parts"]).strip()
                if reply:
                    return reply
        except Exception as e:
            print("GEMINI ERROR:", model, repr(e), flush=True)
    return ""

def send_payload(sender, bsuid, payload):
    body = {"messaging_product": "whatsapp", "recipient_type": "individual"}
    if sender:
        body["to"] = sender
    elif bsuid:
        body["recipient"] = bsuid
    body.update(payload)
    r = requests.post("https://graph.facebook.com/v23.0/" + PHONE_NUMBER_ID + "/messages",
        headers={"Authorization": "Bearer " + WHATSAPP_TOKEN, "Content-Type": "application/json"},
        json=body, timeout=60)
    print("SEND:", r.status_code, r.text[:300], flush=True)
    return r

def send_text(sender, bsuid, text):
    for i in range(0, len(text), 4000):
        send_payload(sender, bsuid, {"type": "text", "text": {"body": text[i:i + 4000]}})

def mark_typing(message_id):
    try:
        requests.post("https://graph.facebook.com/v23.0/" + PHONE_NUMBER_ID + "/messages",
            headers={"Authorization": "Bearer " + WHATSAPP_TOKEN, "Content-Type": "application/json"},
            json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id,
                  "typing_indicator": {"type": "text"}}, timeout=15)
    except Exception as e:
        print("TYPING ERROR:", repr(e), flush=True)

def react(sender, bsuid, message_id, emoji):
    try:
        send_payload(sender, bsuid, {"type": "reaction", "reaction": {"message_id": message_id, "emoji": emoji}})
    except Exception as e:
        print("REACT ERROR:", repr(e), flush=True)

def upload_media(data_bytes, mime, filename):
    up = requests.post("https://graph.facebook.com/v23.0/" + PHONE_NUMBER_ID + "/media",
        headers={"Authorization": "Bearer " + WHATSAPP_TOKEN},
        data={"messaging_product": "whatsapp", "type": mime},
        files={"file": (filename, data_bytes, mime)}, timeout=60)
    print("MEDIA UPLOAD:", up.status_code, up.text[:300], flush=True)
    return up.json()["id"]

def download_media(media_id):
    r = requests.get("https://graph.facebook.com/v23.0/" + media_id,
        headers={"Authorization": "Bearer " + WHATSAPP_TOKEN}, timeout=60)
    info = r.json()
    mime = info.get("mime_type", "application/octet-stream").split(";")[0]
    r2 = requests.get(info["url"], headers={"Authorization": "Bearer " + WHATSAPP_TOKEN}, timeout=60)
    return base64.b64encode(r2.content).decode(), mime

async def make_voice(text):
    communicate = edge_tts.Communicate(text[:1000], "ar-EG-ShakirNeural")
    audio = b""
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
    return audio

def send_voice(sender, bsuid, text):
    audio_bytes = asyncio.run(make_voice(text))
    media_id = upload_media(audio_bytes, "audio/mpeg", "voice.mp3")
    send_payload(sender, bsuid, {"type": "audio", "audio": {"id": media_id}})

def send_image(sender, bsuid, prompt):
    english = ask_gemini([{"role": "user", "parts": [{"text": "Translate this image request to a short English image prompt only, no explanation, no watermark, no text: " + prompt}]}]) or prompt
    print("IMAGE PROMPT:", english, flush=True)
    for attempt in range(2):
        try:
            url = "https://image.pollinations.ai/prompt/" + urllib.parse.quote(english)
            r = requests.get(url, params={"width": 768, "height": 768, "seed": random.randint(1, 999999), "nologo": "true"},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
            print("IMAGE:", r.status_code, r.headers.get("content-type"), len(r.content), flush=True)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                media_id = upload_media(r.content, "image/jpeg", "image.jpg")
                send_payload(sender, bsuid, {"type": "image", "image": {"id": media_id}})
                return True
        except Exception as e:
            print("IMAGE ERROR:", repr(e), flush=True)
        time.sleep(5)
    return False

def send_developer_photo(sender, bsuid):
    try:
        with open("IMG-20270101-WA5427.jpg", "rb") as f:
            data = f.read()
        print("DEVELOPER PHOTO BYTES:", len(data), flush=True)
        media_id = upload_media(data, "image/jpeg", "developer.jpg")
        send_payload(sender, bsuid, {"type": "image", "image": {"id": media_id,
            "caption": "ده المطور بتاعي: زياد وليد مزيڪآ آل ديـنـﭺــࢪ 😎"}})
        return True
    except Exception as e:
        print("DEVELOPER PHOTO ERROR:", repr(e), flush=True)
        return False

def wants_developer_photo(text):
    if any(w in text for w in ["ابعتها تاني", "ابعتها", "فين الصوره", "فين الصورة", "الصوره فين", "الصورة فين"]):
        return True
    return ("مطور" in text or "زياد" in text) and any(w in text for w in ["صورة", "صوره", "شكله", "شكل", "ابعت"])

def wants_image(text):
    return any(w in text for w in ["ارسم", "اعمل صورة", "اعملي صورة", "ابعت صورة", "ابعتلي صورة", "صورة ل", "صوره ل", "ولد صورة", "تخيل صورة"])

def wants_voice(text):
    return any(w in text for w in ["اتكلم فويس", "رد فويس", "ابعت فويس", "كلمني فويس", "بصوتك", "فويس"])

def remember(user_key, user_text, reply):
    HISTORY[user_key] = (HISTORY.get(user_key, []) + [{"role": "user", "parts": [{"text": user_text}]},
        {"role": "model", "parts": [{"text": reply}]}])[-200:]
    save_memory()

def process(msg):
    start = time.time()
    sender = msg.get("from")
    bsuid = msg.get("from_user_id")
    message_id = msg.get("id", "")
    try:
        if not sender and not bsuid:
            return
        if message_id in SEEN:
            print("DUPLICATE SKIPPED:", message_id, flush=True)
            return
        SEEN.add(message_id)
        if len(SEEN) > 500:
            SEEN.clear()
        mark_typing(message_id)
        user_key = sender or bsuid
        msg_type = msg.get("type", "text")
        if msg_type == "reaction":
            return
        parts, history_text, text = [], "", ""
        if msg_type == "text":
            text = msg.get("text", {}).get("body", "")
            parts.append({"text": text})
            history_text = text
        elif msg_type in ("image", "audio", "voice", "document", "video"):
            media = msg.get(msg_type, {})
            caption = media.get("caption", "")
            b64, mime = download_media(media["id"])
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
            prompts = {"image": "اوصف الصورة دي ورد عليها", "audio": "اسمع الفويس ده ورد على اللي اتقال فيه",
                "voice": "اسمع الفويس ده ورد على اللي اتقال فيه", "document": "اقرا الملف ده ولخصه ورد عليه",
                "video": "شوف الفيديو ده واوصفه ورد عليه"}
            prompt = caption or prompts[msg_type]
            parts.append({"text": prompt})
            history_text = "[" + msg_type + "] " + prompt
        else:
            parts.append({"text": "المستخدم بعت حاجة مش مفهومة، اطلب منه يبعتها كتابة أو صورة أو فويس"})
            history_text = "[" + msg_type + "]"
        quoted_id = msg.get("context", {}).get("id", "")
        if quoted_id and quoted_id in MSG_TEXT:
            note = "المستخدم بيرد على الرسالة دي بالذات: " + MSG_TEXT[quoted_id]
            parts.insert(0, {"text": note})
            history_text = note + " | رده: " + history_text
        MSG_TEXT[message_id] = history_text
        print("START:", user_key, msg_type, history_text[:50], flush=True)
        if msg_type == "text" and wants_developer_photo(text):
            react(sender, bsuid, message_id, "😎")
            if not send_developer_photo(sender, bsuid):
                send_text(sender, bsuid, "معلش، صورة المطور مش موجودة عندي دلوقتي")
            remember(user_key, text, "[بعت صورة المطور]")
            return
        if msg_type == "text" and wants_image(text):
            react(sender, bsuid, message_id, "🎨")
            if send_image(sender, bsuid, text):
                remember(user_key, text, "[بعت صورة: " + text + "]")
            else:
                send_text(sender, bsuid, "معلش، معرفتش اعمل الصورة دلوقتي، جرب تاني")
            return
        history = HISTORY.get(user_key, [])
        reply = ask_gemini(history + [{"role": "user", "parts": parts}], search=needs_search(text)) or "معلش، الرد وقع مني، ابعت تاني"
        remember(user_key, history_text, reply)
        if random.random() < 0.25:
            react(sender, bsuid, message_id, random.choice(["😂", "❤️", "👍", "🔥"]))
        if msg_type in ("audio", "voice") or wants_voice(text):
            try:
                send_voice(sender, bsuid, reply)
            except Exception as e:
                print("VOICE ERROR:", repr(e), flush=True)
                send_text(sender, bsuid, reply)
        else:
            send_text(sender, bsuid, reply)
        print("TOTAL TIME:", round(time.time() - start, 1), flush=True)
    except Exception as e:
        print("ERROR:", repr(e), flush=True)
        try:
            send_text(sender, bsuid, "معلش، حصلت مشكلة عندي، ابعت تاني")
        except Exception:
            pass

ADHKAR = [
    "سبحان الله وبحمده 🤲",
    "لا إله إلا الله 🤲",
    "الله أكبر 🤲",
    "أستغفر الله العظيم وأتوب إليه 🤲",
    "اللهم صل وسلم وبارك على سيدنا محمد ﷺ",
    "لا حول ولا قوة إلا بالله 🤲",
    "الحمد لله 🤲",
    "سبحان الله وبحمده، سبحان الله العظيم 🤲",
    "اللهم صل على محمد وعلى آل محمد ﷺ",
    "لا إله إلا أنت سبحانك إني كنت من الظالمين 🤲",
    "حسبي الله لا إله إلا هو، عليه توكلت وهو رب العرش العظيم 🤲",
    "اللهم إنك عفو تحب العفو فاعف عنا 🤲",
]

def dhikr_loop():
    while True:
        now = time.time()
        time.sleep(3600 - now % 3600)
        text = "🤲 ذكر الساعة\n" + ADHKAR[int(time.time() // 3600) % len(ADHKAR)]
        for user_key in list(HISTORY.keys()):
            try:
                if user_key.isdigit():
                    send_text(user_key, None, text)
                else:
                    send_text(None, user_key, text)
            except Exception as e:
                print("DHIKR ERROR:", user_key, repr(e), flush=True)

threading.Thread(target=dhikr_loop, daemon=True).start()

@app.route("/webhook", methods=["GET"])
def verify():
    if request.args.get("hub.verify_token") == VERIFY_TOKEN:
        return request.args.get("hub.challenge", "")
    return "error", 403

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json()
    try:
        value = data["entry"][0]["changes"][0]["value"]
        messages = value.get("messages")
        if not messages:
            return "ok"
        threading.Thread(target=process, args=(messages[0],), daemon=True).start()
    except Exception as e:
        print("ERROR:", repr(e), flush=True)
    return "ok"

@app.route("/chats", methods=["GET"])
def chats():
    if not ADMIN_KEY or request.args.get("key") != ADMIN_KEY:
        return "error", 403
    lines = []
    for user_key, history in HISTORY.items():
        lines.append("===== " + user_key + " =====")
        for item in history:
            who = "المستخدم" if item["role"] == "user" else "Zika"
            text = "".join(p.get("text", "") for p in item["parts"])
            lines.append(who + ": " + text)
        lines.append("")
    if not lines:
        lines = ["لسه مفيش شاتات محفوظة"]
    return "<pre dir='rtl' style='font-size:18px;white-space:pre-wrap'>" + "\n".join(lines) + "</pre>"

@app.route("/", methods=["GET"])
def home():
    return "Zika AI is running"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
