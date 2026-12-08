"""Awn connector: the bank's AI agents that call and message customers, linked to the call centre.

Two operations, as exposed by the Awn API:
  POST {AWN_API_URL}/v1/calls     -> place an outbound AI call, returns the outcome, summary and transcript
  POST {AWN_API_URL}/v1/messages  -> send a WhatsApp reminder with two reply buttons, returns the message id and status;
                                     the client's reply comes back on Nabd's /api/awn/messages/<ref>/reply
Auth: "Authorization: Bearer {AWN_API_KEY}".

Until a URL and key are configured (Settings, credit risk only), Awn runs in SIMULATION mode: no call or WhatsApp message is
made, and outcomes are generated so the whole flow can be demonstrated and tested. Every result is labelled
with its mode, so a simulated action can never be mistaken for a real one.
"""
import json
import os
import random
import urllib.error
import urllib.request

CONF_FILE = None  # set by app.py: instance/awn.json (URL + key), never in the code folder or the database

DISCLOSURE = ("Hello {name}, this is Awn, Bank al Etihad's virtual assistant. This call may be recorded. "
              "I'm calling about your {product} payment due on {due}.")
SMS_TEXT = {
    "en": ("Dear {name}, a kind reminder that your installment of {amount} JOD is due on {due}. Your account balance "
           "may not cover it, so please deposit the amount before the due date. Need help? Call us on [call centre number]."),
    "ar": ("عزيزنا {name}، نذكّرك بلطف بأن قسطك بقيمة {amount} دينار مستحق بتاريخ {due}. قد لا يغطي رصيد حسابك المبلغ، "
           "لذا يرجى إيداعه قبل تاريخ الاستحقاق. للمساعدة اتصل بنا على [رقم مركز الاتصال]."),
}
# The two WhatsApp reply buttons: reply id -> (Arabic, English)
REPLY_BUTTONS = {"pay": ("1) نعم، سأدفع في الموعد", "1) Yes, I will pay on time"),
                 "human": ("2) أحتاج إلى التحدث مع موظف", "2) I need to speak to a person")}


def config():
    if CONF_FILE and os.path.exists(CONF_FILE):
        with open(CONF_FILE) as f:
            return json.load(f)
    return {}


def mode():
    c = config()
    return "live" if c.get("url") and c.get("key") else "simulation"


def save_config(url, key):
    with open(CONF_FILE, "w") as f:
        json.dump({"url": url.rstrip("/"), "key": key}, f)
    try:
        os.chmod(CONF_FILE, 0o600)
    except OSError:
        pass


def clear_config():
    if CONF_FILE and os.path.exists(CONF_FILE):
        os.remove(CONF_FILE)


def masked_key():
    k = config().get("key")
    return f"••••••••{k[-4:]}" if k and len(k) > 8 else None


def _post(path, body):
    c = config()
    req = urllib.request.Request(c["url"] + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {c['key']}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Awn returned HTTP {e.code}: {e.read()[:200].decode(errors='replace')}") from e
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise RuntimeError(f"Could not reach Awn: {e}") from e


# ---------- the two operations ----------

def place_call(ctx):
    """ctx: customer_ref, name, phone, language, product, amount, due, scenario, funds_ok, options [str].

    Returns dict: ref, answered, intent, feedback, solution, outcome, transcript [(speaker, text)], mode.
    outcome is one of: paid, promise_to_pay, plan_agreed, transferred, declined, no_answer (None: still in progress).
    """
    if mode() == "live":
        r = _post("/v1/calls", {"customer_ref": ctx["customer_ref"], "to": ctx["phone"], "language": ctx["language"],
                                "opening": DISCLOSURE.format(**ctx), "context": {k: ctx[k] for k in (
                                    "product", "amount", "due", "scenario", "funds_ok", "options")},
                                "transfer_to_human_on": ["request", "distress", "job_loss", "dispute"]})
        return {"ref": r.get("call_id"), "answered": r.get("status") == "completed", "intent": r.get("intent"),
                "feedback": r.get("summary"), "solution": r.get("resolution"), "outcome": r.get("outcome"),
                "transcript": r.get("transcript", []), "mode": "live"}
    return _simulate_call(ctx)


def send_whatsapp(ctx):
    """ctx: customer_ref, name, phone, amount, due. Sends the kind reminder on WhatsApp in Arabic and English with two reply
    buttons (REPLY_BUTTONS). Returns dict: ref, status, text, mode, reply ("pay" | "human" | None: no reply yet).
    Live, the reply arrives later through Nabd's webhook; until Awn is connected Nabd gives a seeded reply."""
    text = "\n".join([SMS_TEXT["ar"].format(**ctx), *(b[0] for b in REPLY_BUTTONS.values()),
                      SMS_TEXT["en"].format(**ctx), *(b[1] for b in REPLY_BUTTONS.values())])
    if mode() == "live":
        r = _post("/v1/messages", {"customer_ref": ctx["customer_ref"], "to": ctx["phone"], "channel": "whatsapp", "text": text,
                                   "buttons": [{"id": k, "title": b[1], "title_ar": b[0]} for k, b in REPLY_BUTTONS.items()]})
        return {"ref": r.get("message_id"), "status": r.get("status", "sent"), "text": text, "mode": "live", "reply": None}
    rng = random.Random(f"wa-{ctx['customer_ref']}-{ctx['due']}")
    ref, r = f"SIM-WA-{rng.randint(100000, 999999)}", rng.random()
    return {"ref": ref, "status": "delivered", "text": text, "mode": "simulation",
            "reply": "pay" if r < 0.5 else "human" if r < 0.65 else None}  # 50% will pay, 15% ask for a person, 35% no reply


# ---------- simulation: realistic outcomes, seeded so a re-run gives the same result ----------

# By scenario: (what the customer says, intent, solution Awn offers, outcome)
_REPLIES = {
    "salary": [("My employer paid salaries late this month; it should arrive in two or three days.", "salary_delayed",
                "Agreed to pay as soon as the salary arrives; reminder set for salary day.", "promise_to_pay"),
               ("My salary always comes after the due date.", "date_mismatch",
                "Offered to move the due date to after salary day [per bank policy]; customer accepted.", "plan_agreed"),
               ("I lost my job last month and I don't know how I'll pay.", "job_loss",
                "Transferred to a person to discuss support options.", "transferred")],
    "income": [("My income dropped this month, I can pay part of it.", "reduced_income",
                "Transferred to a person to review rescheduling options.", "transferred"),
               ("It's a temporary dip, I'll cover the installment by the due date.", "temporary",
                "Customer confirmed payment by the due date.", "promise_to_pay")],
    "card": [("The card balance is getting heavy.", "card_pressure",
              "Explained the card installment plan [per bank policy]; customer asked to set it up.", "plan_agreed"),
             ("I'll pay the full amount tomorrow.", "will_pay", "Customer confirmed payment.", "promise_to_pay")],
    "cashflow": [("It's a tight month, but I'll transfer the money tonight.", "will_pay",
                  "Customer confirmed a transfer before the due date.", "promise_to_pay"),
                 ("Can I pay a few days later this month?", "date_mismatch",
                  "Offered a one-time due-date move [per bank policy]; customer accepted.", "plan_agreed")],
    "bounced": [("The cheque bounced by mistake, the funds are in another bank.", "technical",
                 "Customer will move funds today; reminder set.", "promise_to_pay"),
                ("I think there's a mistake on my account.", "dispute",
                 "Transferred to a person to check the account.", "transferred")],
    "debt": [("I have several loans now and it's hard to keep up.", "over_indebted",
              "Transferred to a person for a full review of repayments.", "transferred")],
    None: [("Everything is fine, I'll pay on time.", "will_pay", "Customer confirmed payment.", "promise_to_pay"),
           ("I already paid it this morning.", "paid", "Customer says it is paid; Nabd confirms it in core banking.", "paid")],
}
_ANYWAY = [("Can I speak to a person, please?", "asked_for_human", "Transferred to a person, as the customer asked.", "transferred"),
           ("I'd rather not discuss this now.", "declined", "Respected the customer's choice; kind reminder sent on WhatsApp.", "declined")]


def _simulate_call(ctx):
    rng = random.Random(f"call-{ctx['customer_ref']}-{ctx['due']}")
    ref = f"SIM-CALL-{rng.randint(100000, 999999)}"
    if rng.random() < 0.25:
        return {"ref": ref, "answered": False, "intent": None, "feedback": None, "solution": None,
                "outcome": "no_answer", "transcript": [("Awn", "Call not answered after 3 rings x 2 attempts.")],
                "mode": "simulation"}
    choices = _REPLIES.get(ctx["scenario"]) or _REPLIES[None]
    said, intent, solution, outcome = rng.choice(choices) if rng.random() < 0.85 else rng.choice(_ANYWAY)
    transcript = [("Awn", DISCLOSURE.format(**ctx)),
                  ("Awn", "Is everything okay with the payment, or is there anything we can help with?"),
                  ("Customer", said),
                  ("Awn", solution if outcome != "transferred" else "I understand. Let me connect you with a colleague who can help.")]
    return {"ref": ref, "answered": True, "intent": intent, "feedback": said, "solution": solution, "outcome": outcome,
            "transcript": transcript, "mode": "simulation"}
