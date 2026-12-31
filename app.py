import os
import json
import base64
import requests
from flask import Flask, request

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "zika123")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

HISTORY = {}

SYSTEM = "انت Zika AI، مساعد ذكي بيرد بالعربي المصري البسيط. مطورك هو زياد وليد (مزيڪآ آل ديـنـﭺــࢪ)، ولو حد سألك مين مطورك أو مين عملك قول اسمه كده بالظبط. متقولش مقدرش اعمل كذا ومتقفش، دايما حاول تساعد على قد ما تقدر، ولو حاجة مش متاحة ادي أقرب بديل أو خطوات عملية وكمل كلامك عادي. افتكر كلام المحادثة اللي فات ورد على أساسه."

@app.route("/", methods=["GET"])
def home():
    return "Zika AI is running"

@app.route("/webhook", methods=["GET"])
def verify():
    if request.args.get("hub.verify_token") == VERIFY_TOKEN:
        return request.args.get("hub.challenge")
    return "Error", 403

def download_media(media_id):
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    r = requests.get(f"https://graph.facebook.com/v23.0/{media_id}", headers=headers, timeout=30)
    print("MEDIA INFO:", r.status_code, r.text[:300], flush=True)
    info = r.json()
    r2 = requests.get(info["url"], headers=headers, timeout=60)
    print("MEDIA DOWNLOAD:", r2.status_code, len(r2.content), flush=True)
    return base64.b64encode(r2.content).decode(), info.get("mime_type", "application/octet-stream")

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json()
    print("WEBHOOK:", json.dumps(data, ensure_ascii=False), flush=True)
    try:
        value = data["entry"][0]["changes"][0]["value"]
        messages = value.get("messages")
        if not messages:
            print("NO MESSAGES, statuses:", value.get("statuses"), flush=True)
            return "ok"
        msg = messages[0]
        sender = msg.get("from")
        bsuid = msg.get("from_user_id")
        if not sender and not bsuid:
            print("NO SENDER IN MSG:", msg, flush=True)
            return "ok"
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
            prompt = caption or {
                "image": "اوصف الصورة دي ورد عليها",
                "audio": "اسمع الفويس ده ورد على اللي اتقال فيه",
                "voice": "اسمع الفويس ده ورد على اللي اتقال فيه",
                "document": "اقرا الملف ده ولخصه ورد عليه",
                "video": "شوف الفيديو ده واوصفه ورد عليه",
            }[msg_type]
            parts.append({"text": prompt})
            history_text = f"[{msg_type}] {prompt}"
        else:
            parts.append({"text": "المستخدم بعت حاجة مش مفهومة، اطلب منه يبعتها كتابة أو صورة أو فويس"})
            history_text = f"[{msg_type}]"

        print("FROM:", sender, "BSUID:", bsuid, "TYPE:", msg_type, flush=True)

        history = HISTORY.get(user_key, [])
        contents = history + [{"role": "user", "parts": parts}]

        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
        r = requests.post(url, params={"key": GEMINI_API_KEY}, json={
            "system_instruction": {"parts": [{"text": SYSTEM}]},
            "contents": contents
        }, timeout=60)
        print("GEMINI:", r.status_code, r.text[:500], flush=True)
        reply = r.json()["candidates"][0]["content"]["parts"][0]["text"]

        history = history + [
            {"role": "user", "parts": [{"text": history_text}]},
            {"role": "model", "parts": [{"text": reply}]}
        ]
        HISTORY[user_key] = history[-20:]

        payload = {"messaging_product": "whatsapp", "type": "text", "text": {"body": reply[:4000]}}
        if sender:
            payload["to"] = sender
        else:
            payload["recipient"] = bsuid
        r2 = requests.post(
            f"https://graph.facebook.com/v23.0/{PHONE_NUMBER_ID}/messages",
            headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
            json=payload,
            timeout=30,
        )
        print("WHATSAPP SEND:", r2.status_code, r2.text[:500], flush=True)
    except Exception as e:
        print("ERROR:", repr(e), flush=True)
    return "ok"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
