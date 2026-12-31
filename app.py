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
APP_SECRET = os.environ.get("APP_SECRET", "")  # اختياري للتحقق من توقيع Meta
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-2.0-flash")
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")

MAX_MEDIA_BYTES = 18 * 1024 * 1024  # 18MB حد أمان للذاكرة
MAX_HISTORY_TURNS = 12  # 12 رسالة (6 أزواج سؤال/جواب)

HISTORY_LOCK = threading.Lock()
HISTORY = OrderedDict()
MAX_USERS_IN_MEMORY = 2000

SEEN_LOCK = threading.Lock()
SEEN_MESSAGES = OrderedDict()
SEEN_TTL_SECONDS = 600

SESSION = requests.Session()

SYSTEM = (
    "انت Zika AI، مساعد ذكي سريع وعملي بيرد بالعربي المصري البسيط والواضح. "
    "مطورك هو زياد وليد (مزيڪآ آل ديـنـﭺــࢪ)، ولو حد سألك مين مطورك أو مين عملك قول اسمه كده بالظبط. "
    "متقولش مقدرش اعمل كذا ومتقفش، دايما حاول تساعد على قد ما تقدر، ولو حاجة مش متاحة ادي أقرب بديل أو خطوات عملية وكمل كلامك عادي. "
    "افتكر كلام المحادثة اللي فات ورد على أساسه. "
    "لو السؤال محتاج خطوات أو مقارنة استخدم نقط مختصرة، وخلي ردك مباشر ومن غير حشو."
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
        # تنظيف القديم
        while SEEN_MESSAGES:
            oldest_id, ts = next(iter(SEEN_MESSAGES.items()))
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
        raise RuntimeError("Media URL not found in Graph response")

    raw_mime = info.get("mime_type", "application/octet-stream")
    mime_type = raw_mime.split(";")[0].strip()

    with SESSION.get(media_url, headers=headers, stream=True, timeout=60) as file_resp:
        file_resp.raise_for_status()
        chunks = []
        total = 0
        for chunk in file_resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_MEDIA_BYTES:
                raise ValueError("Media file exceeds max allowed size")
            chunks.append(chunk)

    data = b"".join(chunks)
    return base64.b64encode(data).decode("ascii"), mime_type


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

    models = [m for m in (GEMINI_MODEL, GEMINI_FALLBACK_MODEL) if m]
    headers = {"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"}

    gen_config = {
        "maxOutputTokens": 1400,
        "temperature": 0.65,
    }
    if not use_thinking:
        gen_config["thinkingConfig"] = {"thinkingBudget": 0}

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM}]},
        "contents": contents,
        "generationConfig": gen_config,
    }

    last_err = None
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            resp = SESSION.post(url, headers=headers, json=payload, timeout=75)
            if resp.status_code == 404 and model != models[-1]:
                continue
            resp.raise_for_status()
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Empty candidates from {model}")
            cand = candidates[0]
            parts = (cand.get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if text:
                return text, model
            if cand.get("finishReason") == "SAFETY":
                return "مش هقدر أساعد في النقطة دي تحديدًا، بس أقدر أشرحلك الجانب التقني أو البديل الآمن لو حابب.", model
            raise RuntimeError(f"No text parts from {model}, reason={cand.get('finishReason')}")
        except Exception as e:
            last_err = e
            print(f"GEMINI MODEL {model} ERR:", repr(e), flush=True)

    raise last_err or RuntimeError("Gemini request failed")


def build_user_parts(msg: dict):
    msg_type = msg.get("type", "text")
    parts = []
    summary = ""

    if msg_type == "text":
        text = (msg.get("text") or {}).get("body", "").strip()
        if not text:
            return None, ""
        # أوامر سريعة مفيدة
        if text in ("/reset", "مسح", "ابدأ من جديد"):
            return "__RESET__", text
        parts.append({"text": text})
        summary = text

    elif msg_type in ("image", "audio", "voice", "document", "video"):
        media = msg.get(msg_type) or {}
        media_id = media.get("id")
        caption = (media.get("caption") or "").strip()
        if not media_id:
            return [{"text": "المستخدم بعت ملف بس معرفتش أوصله، اطلب منه يبعته تاني."}], f"[{msg_type}]"

        try:
            b64, mime = download_media(media_id)
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
            default_prompts = {
                "image": "اوصف الصورة بدقة، ولو فيها نص أو مشكلة حلّها واديني رد عملي.",
                "audio": "اسمع التسجيل الصوتي ده وفهمه كويس ورد عليه مباشرة.",
                "voice": "اسمع التسجيل الصوتي ده وفهمه كويس ورد عليه مباشرة.",
                "document": "اقرأ الملف ده، لخص أهم النقط فيه، ولو فيه سؤال أو خطأ رد عليه.",
                "video": "شوف الفيديو ده، لخص اللي بيحصل فيه، ورد على أي سؤال ظاهر.",
            }
            prompt = caption or default_prompts[msg_type]
            parts.append({"text": prompt})
            summary = f"[{msg_type}] {prompt}"
        except ValueError:
            parts.append({"text": "المستخدم بعت ملف حجمه كبير جدًا، قوله يبعت جزء أصغر أو يلخصه."})
            summary = f"[{msg_type} كبير]"
        except Exception as e:
            print("MEDIA DOWNLOAD ERR:", repr(e), flush=True)
            parts.append({"text": "حصلت مشكلة وأنا بنزل الملف من واتساب، اعتذر واطلب منه يبعته تاني."})
            summary = f"[{msg_type} فشل تحميله]"

    elif msg_type == "location":
        loc = msg.get("location") or {}
        lat, lng = loc.get("latitude"), loc.get("longitude")
        name = loc.get("name") or loc.get("address") or ""
        text = f"المستخدم بعت موقع: {name} ({lat}, {lng}). رد عليه بشكل مفيد."
        parts.append({"text": text})
        summary = text

    else:
        parts.append({"text": f"المستخدم بعت رسالة من نوع {msg_type}، اطلب منه يبعتها نص أو صورة أو فويس."})
        summary = f"[{msg_type}]"

    return parts, summary


def process(msg: dict):
    start = time.time()
    try:
        msg_id = msg.get("id", "")
        if is_duplicate_message(msg_id):
            return

        sender = msg.get("from")
        bsuid = msg.get("from_user_id")
        if not sender and not bsuid:
            return
        user_key = sender or bsuid

        threading.Thread(target=mark_typing, args=(msg_id,), daemon=True).start()

        parts, summary = build_user_parts(msg)
        if parts is None:
            return

        if parts == "__RESET__":
            with HISTORY_LOCK:
                HISTORY.pop(user_key, None)
            send_text(sender, bsuid, "تمام، مسحت سجل المحادثة وبدأنا من جديد.")
            return

        history = get_history(user_key)
        contents = history + [{"role": "user", "parts": parts}]

        # تفعيل تفكير خفيف تلقائيًا للأسئلة المعقدة/البرمجية
        user_text = summary.lower()
        deep_triggers = ("كود", "برمجة", "اشرح", "قارن", "حل", "لماذا", "ليه", "خطأ", "error", "debug")
        use_thinking = any(t in user_text for t in deep_triggers)

        reply, used_model = call_gemini(contents, use_thinking=use_thinking)
        print(f"GEMINI OK ({used_model}) TIME:", round(time.time() - start, 1), flush=True)

        save_history(user_key, summary, reply)
        send_text(sender, bsuid, reply)
        print("TOTAL TIME:", round(time.time() - start, 1), flush=True)

    except Exception as e:
        print("PROCESS ERROR:", repr(e), flush=True)
        sender = msg.get("from")
        bsuid = msg.get("from_user_id")
        if sender or bsuid:
            send_text(sender, bsuid, "معلش حصلت مشكلة بسيطة عندي دلوقتي، جرّب تبعت تاني بعد ثواني.")


@app.route("/webhook", methods=["POST"])
def webhook():
    raw_body = request.get_data()
    if not verify_signature(raw_body, request.headers.get("X-Hub-Signature-256", "")):
        return "Invalid signature", 403

    data = request.get_json(silent=True) or {}
    try:
        for entry in data.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for msg in value.get("messages") or []:
                    threading.Thread(target=process, args=(msg,), daemon=True).start()
    except Exception as e:
        print("WEBHOOK ERROR:", repr(e), flush=True)
    return "ok", 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
