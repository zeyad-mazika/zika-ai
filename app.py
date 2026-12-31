import os
import requests
from flask import Flask, request

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "zika123")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

@app.route("/", methods=["GET"])
def home():
    return "Zika AI is running"

@app.route("/webhook", methods=["GET"])
def verify():
    if request.args.get("hub.verify_token") == VERIFY_TOKEN:
        return request.args.get("hub.challenge")
    return "Error", 403

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json()
    try:
        value = data["entry"][0]["changes"][0]["value"]
        messages = value.get("messages")
        if not messages:
            return "ok"
        msg = messages[0]
        sender = msg["from"]
        text = msg.get("text", {}).get("body", "")
        if not text:
            reply = "ابعتلي سؤال مكتوب وهرد عليك"
        else:
            url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
            r = requests.post(url, params={"key": GEMINI_API_KEY}, json={
                "contents": [{"parts": [{"text": "انت Zika AI، مساعد ذكي بيرد بالعربي المصري البسيط. مطورك هو زياد وليد (مزيڪآ آل ديـنـﭺــࢪ)، ولو حد سألك مين مطورك أو مين عملك قول اسمه كده بالظبط. متقولش مقدرش اعمل كذا ومتقفش، دايما حاول تساعد على قد ما تقدر، ولو حاجة مش متاحة ادي أقرب بديل أو خطوات عملية وكمل كلامك عادي. جاوب على: " + text}]}]
            }, timeout=30)
            reply = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        requests.post(
            f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages",
            headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
            json={"messaging_product": "whatsapp", "to": sender, "type": "text", "text": {"body": reply[:4000]}},
            timeout=30,
        )
    except Exception as e:
        print(e)
    return "ok"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
