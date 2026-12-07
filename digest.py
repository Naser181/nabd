"""Daily digest: a short summary of Nabd's day, by email (SMTP) or a Microsoft Teams incoming webhook.

OFF by default. Delivery is configured in Settings (credit risk) and stored in digest.json next to the database,
never in the database or the audit log. Saved passwords and webhook URLs are never shown again.
`flask --app app digest` (Windows Task Scheduler) sends it when on and configured, and otherwise prints it.
"""
import json
import os
import re
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
import retail
from email.message import EmailMessage

from markupsafe import Markup

CONF_FILE = None  # set by app.py: digest.json beside the database in use
EMAIL = re.compile(r"^[^@\s<>,;:\"'()\[\]\\]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")  # no spaces or CR/LF: no header injection


def config():
    if CONF_FILE and os.path.exists(CONF_FILE):
        with open(CONF_FILE) as f:
            return json.load(f)
    return {}


def save_config(conf):
    with open(CONF_FILE, "w") as f:
        json.dump(conf, f)
    try:
        os.chmod(CONF_FILE, 0o600)
    except OSError:
        pass


def clear_config():
    if CONF_FILE and os.path.exists(CONF_FILE):
        os.remove(CONF_FILE)


def configured(conf):
    if conf.get("method") == "teams":
        return bool(conf.get("webhook"))
    return conf.get("method") == "smtp" and bool(conf.get("host") and conf.get("sender") and conf.get("to"))


def public_config():
    """What Settings may show: everything except the password and the webhook, which are masked."""
    c = config()
    hook = c.get("webhook") or ""
    return {**{k: v for k, v in c.items() if k not in ("password", "webhook")},
            "password_set": bool(c.get("password")),
            "webhook_masked": f"{urllib.parse.urlparse(hook).hostname}/••••{hook[-4:]}" if hook else None}


def from_form(f, old):
    """Validated config from the Settings form, or (None, error). A blank password or webhook keeps the saved one."""
    method = f.get("method")
    link = f.get("link", "").strip()
    if link and not re.match(r"^https?://[^\s]+$", link):
        return None, "The Nabd address must start with http:// or https://."
    conf = {"on": f.get("on") == "1", "method": method, "link": link}
    if method == "teams":
        hook = f.get("webhook", "").strip() or (old.get("webhook") if old.get("method") == "teams" else "")
        u = urllib.parse.urlparse(hook or "")
        if u.scheme != "https" or not u.hostname or re.search(r"\s", hook):
            return None, "Enter the Teams incoming-webhook URL (it must start with https://)."
        return {**conf, "webhook": hook}, None
    if method != "smtp":
        return None, "Choose email (SMTP) or Microsoft Teams."
    host, user = f.get("host", "").strip(), f.get("username", "").strip()
    to = [a for a in re.split(r"[,;\s]+", f.get("to", "")) if a]
    sender = f.get("sender", "").strip()
    try:
        port = int(f.get("port", "587"))
    except ValueError:
        port = 0
    if not re.match(r"^[A-Za-z0-9.-]{1,253}$", host) or not 0 < port < 65536:
        return None, "Enter the SMTP server name and a port between 1 and 65535."
    if not EMAIL.match(sender) or not to or len(to) > 50 or not all(EMAIL.match(a) for a in to):
        return None, "Enter a valid From address and 1–50 valid To addresses (separated by commas)."
    if re.search(r"[\r\n]", user):
        return None, "The SMTP username can't contain line breaks."
    password = f.get("password", "") or (old.get("password", "") if old.get("method") == "smtp" else "")
    return {**conf, "host": host, "port": port, "starttls": f.get("starttls") == "1", "username": user,
            "password": password, "sender": sender, "to": to}, None


def digest(con, link):
    """The day's summary as {"text", "html", "facts"}: new High alerts since the previous sheet, High/Medium totals,
    unpaid on the report date, top 3 branches by High alerts, paid and plans in the last day."""
    tier = "COALESCE(sc.override_tier, sc.tier)"
    one = lambda sql, *a: con.execute(sql, a).fetchone()  # noqa: E731
    new_high = one(f"SELECT COUNT(*) FROM scores sc WHERE sc.in_scope = 1 AND {tier} = 'High' "
                   "AND COALESCE(sc.prev_tier, '') != 'High'")[0]
    high, medium = one(f"SELECT SUM({tier} = 'High'), SUM({tier} = 'Medium') FROM scores sc WHERE sc.in_scope = 1")
    unpaid_n, unpaid_jod = one("SELECT COUNT(*), COALESCE(SUM(next_amount), 0) FROM scores "
                               "WHERE in_scope = 1 AND next_due IS NULL AND next_amount > 0")
    report = one("SELECT MAX(report_date) FROM scores")[0]
    branches = con.execute(f"""SELECT COALESCE(c.BRANCH_NAME, '–'), COUNT(*) n FROM scores sc
                               JOIN customers c ON c.CUSTOMER_NO = sc.CUSTOMER_NO
                               WHERE sc.in_scope = 1 AND {tier} = 'High' GROUP BY 1 ORDER BY n DESC, 1 LIMIT 3""").fetchall()
    since = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
    paid = one("SELECT COUNT(DISTINCT CUSTOMER_NO) FROM contacts WHERE at >= ? AND outcome = 'Paid - resolved'", since)[0]
    plans = one("SELECT COUNT(DISTINCT CUSTOMER_NO) FROM contacts WHERE at >= ? AND plan_agreed = 1", since)[0]
    lines = [
        f"New High alerts since the previous sheet: {new_high:,}",
        f"High alerts: {high or 0:,} · Medium alerts: {medium or 0:,}",
        f"Unpaid on the report date{f' ({retail.show_date(report)})' if report else ''}: {unpaid_n:,} clients, {unpaid_jod:,.0f} JOD",
        "Top branches by High alerts: " + (", ".join(f"{b} ({n:,})" for b, n in branches) or "none"),
        f"Last 24 hours: {paid:,} resolved (paid), {plans:,} plans agreed",
    ]
    title = f"Nabd daily digest, {datetime.now():%d %b %Y}"
    text = "\n".join([title, ""] + [f"- {x}" for x in lines] + ["", f"Open Nabd: {link}"])
    html = Markup("<h2>{}</h2><ul>{}</ul><p><a href=\"{}\">Open Nabd</a></p>").format(
        title, Markup("").join(Markup("<li>{}</li>").format(x) for x in lines), link)
    return {"title": title, "text": text, "html": html, "lines": lines, "link": link}


def send(conf, d, test=False):
    """Send by Teams webhook or SMTP. Raises RuntimeError with a message that never contains the secret."""
    subject = ("[Test] " if test else "") + d["title"]
    try:
        if conf["method"] == "teams":
            req = urllib.request.Request(conf["webhook"], method="POST", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"text": d["text"].replace("\n", "\n\n")}).encode())
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp.read()
            return
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, conf["sender"], ", ".join(conf["to"])
        msg.set_content(d["text"])
        msg.add_alternative(str(d["html"]), subtype="html")
        smtp = smtplib.SMTP_SSL if conf["port"] == 465 else smtplib.SMTP
        with smtp(conf["host"], conf["port"], timeout=30) as s:
            if conf.get("starttls") and conf["port"] != 465:
                s.starttls(context=ssl.create_default_context())
            if conf.get("username"):
                s.login(conf["username"], conf.get("password", ""))
            s.send_message(msg)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Teams returned HTTP {e.code}") from None
    except (urllib.error.URLError, smtplib.SMTPException, OSError) as e:
        raise RuntimeError(f"Could not send the digest: {type(e).__name__}: {str(e)[:150]}") from None
