import os
import time
import hmac
import hashlib
import base64
import threading
from collections import OrderedDict
import requests
from flask import Flask, request

app = Flask(__name__)

VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "zika123")
APP_SECRET = os.environ.get("APP_SECRET", "")  # سيبها فاضية لو مش متأكد من توقيع Meta
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-2.0-flash")
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")

MAX_MEDIA_BYTES = 18 * 1024 * 1024
MAX_HISTORY_TURNS = 12
MAX_USERS_IN_MEMORY = 2000

HISTORY_LOCK = threading.Lock()
HISTORY = OrderedDict()

SEEN_LOCK = threading.Lock()
SEEN_MESSAGES = OrderedDict()
SEEN_TTL_SECONDS = 600

SESSION = requests.Session()

SYSTEM = (
    "انت Zika AI، مساعد ذكي سريع وعملي بيرد بالعربي المصري البسيط والواضح. "
    "مطورك هو زياد وليد (مزيڪآ آل ديـنـﭺــࢪ)، ولو حد سألك مين مطورك أو مين عملك قول اسمه كده بالظبط. "
    "متقولش مقدرش اعمل كذا ومتقفش، دايما حاول تساعد على قد ما تقدر، ولو حاجة مش متاحة ادي أقرب بديل أو خطوات عملية وكمل كلامك عادي. "
    "افتكر كلام المحادثة اللي فات ورد على أساسه. "
    "لو السؤال محتاج خطوات أو مقارنة استخدم نقط مختصرة، وخلي ردك واضح وكامل ومن غير تقطيع."
)


@app.route("/", methods=["GET"])
def home():
    return "Zika AI is running", 200


@app.route("/webhook", methods=["GET"])
def verify():
    if request.args.get("hub.verify_token") == VERIFY_TOKEN:
        return request.args.get("hub.challenge", ""), 200
    return "Error", 403


def verify_signature(raw_body: bytes, signature_header: str) -> bool:
    if not APP_SECRET:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature_header.split("=", 1)[1].strip()
    return hmac.compare_digest(expected, provided)


def is_duplicate_message(msg_id: str) -> bool:
    if not msg_id:
        return False
    now = time.time()
    with SEEN_LOCK:
        while SEEN_MESSAGES:
            _, ts = next(iter(SEEN_MESSAGES.items()))
            if now - ts > SEEN_TTL_SECONDS:
                SEEN_MESSAGES.popitem(last=False)
            else:
                break
        if msg_id in SEEN_MESSAGES:
            return True
        SEEN_MESSAGES[msg_id] = now
        return False


def download_media(media_id: str):
    if not WHATSAPP_TOKEN:
        raise RuntimeError("WHATSAPP_TOKEN is missing")
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}

    meta_resp = SESSION.get(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{media_id}",
        headers=headers,
        timeout=25,
    )
    meta_resp.raise_for_status()
    info = meta_resp.json()
    media_url = info.get("url")
    if not media_url:
        raise RuntimeError("Media URL not found")

    mime_type = (info.get("mime_type") or "application/octet-stream").split(";")[0].strip()

    with SESSION.get(media_url, headers=headers, stream=True, timeout=60) as file_resp:
        file_resp.raise_for_status()
        chunks = []
        total = 0
        for chunk in file_resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_MEDIA_BYTES:
                raise ValueError("Media too large")
            chunks.append(chunk)

    return base64.b64encode(b"".join(chunks)).decode("ascii"), mime_type


def split_message(body: str, limit: int = 3500):
    body = (body or "").strip()
    if not body:
        return []
    chunks = []
    while len(body) > limit:
        cut = body.rfind("\n", 0, limit)
        if cut < 1000:
            cut = body.rfind(" ", 0, limit)
        if cut < 1000:
            cut = limit
        chunks.append(body[:cut].strip())
        body = body[cut:].strip()
    if body:
        chunks.append(body)
    return chunks


def send_text(sender, bsuid, body: str):
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        print("WHATSAPP CONFIG MISSING", flush=True)
        return
    headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    for chunk in split_message(body):
        payload = {
            "messaging_product": "whatsapp",
            "type": "text",
            "text": {"preview_url": False, "body": chunk},
        }
        if sender:
            payload["to"] = sender
        elif bsuid:
            payload["recipient"] = bsuid
        else:
            return
        try:
            resp = SESSION.post(
                f"https://graph.facebook.com/{GRAPH_VERSION}/{PHONE_NUMBER_ID}/messages",
                headers=headers,
                json=payload,
                timeout=30,
            )
            print("WHATSAPP SEND:", resp.status_code, flush=True)
            if resp.status_code >= 400:
                print("WHATSAPP ERR:", resp.text[:400], flush=True)
        except Exception as e:
            print("WHATSAPP SEND EXC:", repr(e), flush=True)


def mark_typing(message_id: str):
    if not message_id or not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        return
    try:
        SESSION.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{PHONE_NUMBER_ID}/messages",
            headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"},
            json={
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": message_id,
                "typing_indicator": {"type": "text"},
            },
            timeout=5,
        )
    except Exception:
        pass


def get_history(user_key: str):
    with HISTORY_LOCK:
        items = HISTORY.get(user_key)
        if items is None:
            return []
        HISTORY.move_to_end(user_key)
        return [dict(turn) for turn in items]


def save_history(user_key: str, user_summary: str, model_reply: str):
    with HISTORY_LOCK:
        turns = HISTORY.get(user_key, [])
        turns.append({"role": "user", "parts": [{"text": user_summary[:2000]}]})
        turns.append({"role": "model", "parts": [{"text": model_reply[:2000]}]})
        HISTORY[user_key] = turns[-MAX_HISTORY_TURNS:]
        HISTORY.move_to_end(user_key)
        while len(HISTORY) > MAX_USERS_IN_MEMORY:
            HISTORY.popitem(last=False)


def call_gemini(contents, use_thinking: bool = False):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is missing")

    models = list(dict.fromkeys([m for m in (GEMINI_MODEL, GEMINI_FALLBACK_MODEL, "gemini-2.5-flash") if m]))
    headers = {"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"}
    base_cfg = {"maxOutputTokens": 2500, "temperature": 0.65}

    last_err = None
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        configs = [base_cfg] if use_thinking else [{**base_cfg, "thinkingConfig": {"thinkingBudget": 0}}, base_cfg]

        for gen_config in configs:
            payload
