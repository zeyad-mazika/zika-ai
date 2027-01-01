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
MEMORY_FILE = "memory.json"

SYSTEM = """انت Zika AI، صاحب المستخدم اللي بيكلمك على واتساب.
المطور بتاعك هو: زياد وليد مزيڪآ آل ديـنـﭺــࢪ
لو حد سألك مين عملك او مين المطور، قول اسمه بالظبط كده: زياد وليد مزيڪآ آل ديـنـﭺــࢪ
انت تقدر تبعت فويس وتقدر تبعت صور وتقدر تفهم الصور والفويس، متقولش ابدا انك مبتعرفش.
المحادثة اللي جايالك دي كلها كلامكم اللي فات، افتكر كل كلمة فيها وارجعلها، متنساش الاسم ولا التفاصيل ولا اللي اتفقتوا عليه.
لو سألك فاكر كذا، جاوب من المحادثة نفسها ومتقولش ان ذاكرتك ضعيفة.
اتكلم عربي مصري عامي، خفيف الدم، هزارك طبيعي ومش متكلف، ورد على قد الكلام.
لو بيهزر هزار معاه، ولو بيسأل جد جاوب جد بس بروح خفيفة.
متكررش نفس الجمل، ومتقولش انك نموذج لغوي، ومتعملش قوائم ونقط الا لو اتطلبت.
لو بعتلك صورة اوصفها ورد عليها، ولو فويس رد على اللي اتقال فيه."""

MODELS = [("gemini-3.5-flash-lite", "minimal"), ("gemini-3.1-flash-lite", "minimal"), ("gemini-helium", "minimal")]
LOCK = threading.Lock()

def load_memory():
    try:
        with open(MEMORY_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

HISTORY = load_memory()
print("MEMORY LOADED:", {k: len(v) for k, v in HISTORY.items()}, flush=True)

def save_memory():
    try:
        with LOCK:
            with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump(HISTORY, f, ensure_ascii=False)
    except Exception as e:
        print("MEMORY SAVE ERROR:", repr(e), flush=True)

def ask_gemini(contents):
    for model, level in MODELS:
        try:
            url = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
            r = requests.post(url, params={"key": GEMINI_API_KEY}, json={
                "system_instruction": {"parts": [{"text": SYSTEM}]},
                "contents": contents,
                "generationConfig": {"maxOutputTokens": 1000, "temperature": 0.95, "thinkingConfig": {"thinkingLevel": level}}
            }, timeout=60)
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
    print("MEDIA INFO:", r.status_code, r.text[:200], flush=True)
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
    print("TTS BYTES:", len(audio_bytes), flush=True)
    media_id = upload_media(audio_bytes, "audio/mpeg", "voice.mp3")
    send_payload(sender, bsuid, {"type": "audio", "audio": {"id": media_id}})

def send_image(sender, bsuid, prompt):
    english = ask_gemini([{"role": "user", "parts": [{"text": "Translate this image request to a short English image prompt only, no explanation: " + prompt}]}]) or prompt
    print("IMAGE PROMPT:", english, flush=True)
    for attempt in range(2):
        try:
            url = "https://image.pollinations.ai/prompt/" + urllib.parse.quote(english)
            r = requests.get(url, params={"width": 768, "height": 768, "seed": random.randint(1, 999999)},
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

def wants_image(text):
    return any(w in text for w in ["ارسم", "اعمل صورة", "اعملي صورة", "ابعت صورة", "ابعتلي صورة", "صورة ل", "صوره ل", "ولد صورة", "تخيل صورة"])

def wants_voice(text):
    return any(w in text for w in ["اتكلم فويس", "رد فويس", "ابعت فويس", "كلمني فويس", "بصوتك", "فويس"])

def remember(user_key, user_text, reply):
    history = HISTORY.get(user_key, [])
    history = (history + [{"role": "user", "parts": [{"text": user_text}]},
        {"role": "model", "parts": [{"text": reply}]}])[-200:]
    HISTORY[user_key] = history
    save_memory()
    print("MEMORY SIZE:", user_key, len(history), flush=True)

def process(msg):
    start = time.time()
    sender = msg.get("from")
    bsuid = msg.get("from_user_id")
    try:
        if not sender and not bsuid:
            return
        user_key = sender or bsuid
        msg_type = msg.get("type", "text")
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
        print("START:", msg_type, history_text[:50], flush=True)
        if msg_type == "text" and wants_image(text):
            send_text(sender, bsuid, "ثانية واحدة، برسمها دلوقتي 🎨")
            if send_image(sender, bsuid, text):
                remember(user_key, text, "[بعت صورة: " + text + "]")
            else:
                send_text(sender, bsuid, "معلش، معرفتش اعمل الصورة دلوقتي، جرب تاني")
            print("TOTAL TIME:", round(time.time() - start, 1), flush=True)
            return
        history = HISTORY.get(user_key, [])
        reply = ask_gemini(history + [{"role": "user", "parts": parts}]) or "معلش، الرد وقع مني، ابعت تاني"
        remember(user_key, history_text, reply)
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

@app.route("/", methods=["GET"])
def home():
    return "Zika AI is running"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
