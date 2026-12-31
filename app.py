import os
import json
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
        text = msg.get("text", {}).get("body", "")
        print("FROM:", sender, "BSUID:", bsuid, "TEXT:", text, flush=True)
        if not text:
            reply = "ابعتلي سؤال مكتوب وهرد عليك"
        else:
            url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
            r = requests.post(url, params={"key": GEMINI_API_KEY}, json={
                "contents": [{"parts": [{"text": "انت Zika AI، مساعد ذكي بيرد بالعربي المصري البسيط. مطورك هو زياد وليد (مزيڪآ آل ديـنـﭺــࢪ)، ولو حد سألك مين مطورك أو مين عملك قول اسمه كده بالظبط. متقولش مقدرش اعمل كذا ومتقفش، دايما حاول تساعد على قد ما تقدر، ولو حاجة مش متاحة ادي أقرب بديل أو خطوات عملية وكمل كلامك عادي. جاوب على: " + text}]}]
            }, timeout=30)
            print("GEMINI:", r.status_code, r.text[:500], flush=True)
            reply = r.json()["candidates"][0]["content"]["parts"][0]["text"]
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
