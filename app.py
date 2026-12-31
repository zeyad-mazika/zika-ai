import os
import time
import base64
import threading
import requests
from flask import Flask, request

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "zika123")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

HISTORY = {}

SYSTEM = "انت Zika AI، مساعد ذكي بيرد بالعربي المصري البسيط. مطورك هو زياد وليد (مزيڪآ آل ديـنـﭺــࢪ)، ولو حد سألك مين مطورك أو مين عملك قول اسمه كده بالظبط. متقولش مقدرش اعمل كذا ومتقفش، دايما حاول تساعد على قد ما تقدر، ولو حاجة مش متاحة ادي أقرب بديل أو خطوات عملية وكمل كلامك عادي. افتكر كلام المحادثة اللي فات ورد على أساسه. خلي ردك واضح ومختصر على قد السؤال، ومتطولش من غير لازمة."

@app.route("/", methods=["GET"])
def home():
    return "Zika AI is running"

@app.route("/webhook", methods=["GET"])
def verify():
    if request.args.get("hub.verify_token") == VERIFY_TOKEN:
        return request.args.get("hub.challenge")
    return "Error", 403

def download_media(media_id):
    headers = {"Authorization": "Bearer " + WHATSAPP_TOKEN}
    r = requests.get("https://graph.facebook.com/v23.0/" + media_id, headers=headers, timeout=30)
    info = r.json()
    r2 = requests.get(info["url"], headers=headers, timeout=60)
    return base64.b64encode(r2.content).decode(), info.get("mime_type", "application/octet-stream")

def send_payload(sender, bsuid, payload):
    payload["messaging_product"] = "whatsapp"
    if sender:
        payload["to"] = sender
    else:
        payload["recipient"] = bsuid
    r = requests.post(
        "https://graph.facebook.com/v23.0/" + PHONE_NUMBER_ID + "/messages",
        headers={"Authorization": "Bearer " + WHATSAPP_TOKEN},
        json=payload,
        timeout=30,
    )
    print("WHATSAPP SEND:", r.status_code, r.text[:300], flush=True)
    return r

def send_text(sender, bsuid, body):
    chunks = []
    while len(body) > 3500:
        cut = body.rfind("\n", 0, 3500)
        if cut < 1000:
            cut = body.rfind(" ", 0, 3500)
        if cut < 1000:
            cut = 3500
        chunks.append(body[:cut].strip())
        body = body[cut:].strip()
    if body:
        chunks.append(body)
    for chunk in chunks:
        send_payload(sender, bsuid, {"type": "text", "text": {"body": chunk}})
        def send_voice(sender, bsuid, text):
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-lite-tts:generateContent"
    r = requests.post(url, params={"key": GEMINI_API_KEY}, json={
        "contents": [{"parts": [{"text": "قول النص ده بالعربي المصري زي ما هو بالظبط: " + text[:1000]}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Puck"}}}
        }
    }, timeout=60)
    print("TTS:", r.status_code, r.text[:200], flush=True)
    part = r.json()["candidates"][0]["content"]["parts"][0]
    inline = part.get("inlineData") or part.get("inline_data")
    audio_bytes = base64.b64decode(inline["data"])
    mime = inline.get("mimeType") or inline.get("mime_type") or "audio/wav"
    if "wav" not in mime and "mpeg" not in mime and "ogg" not in mime:
        mime = "audio/wav"
    up = requests.post(
        "https://graph.facebook.com/v23.0/" + PHONE_NUMBER_ID + "/media",
        headers={"Authorization": "Bearer " + WHATSAPP_TOKEN},
        data={"messaging_product": "whatsapp", "type": mime},
        files={"file": ("voice.wav", audio_bytes, mime)},
        timeout=60,
    )
    print("MEDIA UPLOAD:", up.status_code, up.text[:300], flush=True)
    media_id = up.json()["id"]
    send_payload(sender, bsuid, {"type": "audio", "audio": {"id": media_id, "voice": True}})

def process(msg):
    start = time.time()
    sender = msg.get("from")
    bsuid = msg.get("from_user_id")
    try:
        if not sender and not bsuid:
            return
        user_key = sender or bsuid
        msg_type = msg.get("type", "text")
        parts = []
        history_text = ""
        if msg_type == "text":
            text = msg.get("text", {}).get("body", "")
            parts.append({"text": text})
            history_text = text
        elif msg_type in ("image", "audio", "voice", "document", "video"):
            media = msg.get(msg_type, {})
            caption = media.get("caption", "")
            b64, mime = download_media(media["id"])
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
            prompts = {
                "image": "اوصف الصورة دي ورد عليها",
                "audio": "اسمع الفويس ده ورد على اللي اتقال فيه",
                "voice": "اسمع الفويس ده ورد على اللي اتقال فيه",
                "document": "اقرا الملف ده ولخصه ورد عليه",
                "video": "شوف الفيديو ده واوصفه ورد عليه",
            }
            prompt = caption or prompts[msg_type]
            parts.append({"text": prompt})
            history_text = "[" + msg_type + "] " + prompt
        else:
            parts.append({"text": "المستخدم بعت حاجة مش مفهومة، اطلب منه يبعتها كتابة أو صورة أو فويس"})
            history_text = "[" + msg_type + "]"
        print("START:", msg_type, history_text[:50], flush=True)
        history = HISTORY.get(user_key, [])
        contents = history + [{"role": "user", "parts": parts}]
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-helium:generateContent"
        r = requests.post(url, params={"key": GEMINI_API_KEY}, json={
            "system_instruction": {"parts": [{"text": SYSTEM}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": 4000, "temperature": 0.7}
        }, timeout=60)
        print("GEMINI:", r.status_code, "TIME:", round(time.time() - start, 1), r.text[:300], flush=True)
        candidate = r.json()["candidates"][0]
        reply = "".join(p.get("text", "") for p in candidate["content"]["parts"]).strip()
        if not reply:
            reply = "معلش، الرد وقع مني، ابعت تاني"
        history = history + [
            {"role": "user", "parts": [{"text": history_text}]},
            {"role": "model", "parts": [{"text": reply}]}
        ]
        HISTORY[user_key] = history[-8:]
        if msg_type in ("audio", "voice"):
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

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
