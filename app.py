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
   
