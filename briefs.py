"""Customer briefs written by a small language model running inside Nabd (no data leaves the server).

Model: Qwen2.5-0.5B-Instruct (Apache-2.0), 4-bit GGUF, run with llama.cpp on the CPU.
The model never sees raw data: Nabd hands it a short list of checked facts and asks it to use only those.
The Eval Agent then checks every number and claim in the brief against the same facts (evalagent.check_brief).
If the model file or llama.cpp is missing, a plain template brief is written instead, and labelled as such.
"""
import os
import re
import threading
import time
from datetime import date

import scoring

MODEL_FILE = None   # set by app.py: instance/models/qwen2.5-0.5b-instruct-q4_k_m.gguf
MODEL_NAME = "Qwen2.5-0.5B-Instruct (local)"
_llm, _lock = None, threading.Lock()

SYSTEM = ("You explain, for bank collection staff, what has changed for a customer. The customer has NOT missed any "
          "payment: they are up to date. Use ONLY the facts given; never invent events. Do not write any numbers, "
          "dates or amounts: Nabd adds those itself. Never say the customer will default or has missed a payment, and "
          "never mention legal action or penalties. Answer with 1 or 2 plain sentences, no headings, no lists.")

# One worked example: small models follow a demonstration far better than instructions alone.
EXAMPLE_FACTS = ("Risk level: Medium\nChance of missing a payment in the next 60 days: 24%\n"
                 "What changed: Spending more than income; Using overdraft more\nMain scenario: Tight monthly budget\n"
                 "Next payment: 120 JOD due on 03 March (in 9 days)\n"
                 "Recommended first step: Send a reminder a few days before the due date")
EXAMPLE_BRIEF = ("This customer is still up to date, but they are now spending more than they earn and leaning on their "
                 "overdraft, which points to a tight monthly budget rather than a lost income.")


def fixed_facts(f):
    """The sentence Nabd writes itself, so the hard facts are always exact."""
    text = f"Nabd rates them {f['tier']} risk, with a {f['chance_pct']}% chance of missing a payment{f.get('horizon', ' in the next 60 days')}."
    if f["next_due"]:
        when = {0: "today", 1: "in 1 day"}.get(f["days_left"], f"in {f['days_left']} days")
        text += f" The next payment of {f['next_amount']} JOD is due on {f['next_due']} ({when})."
    return text + f" Recommended first step: {f['first_step'][0].lower() + f['first_step'][1:]}."


def facts(sc, s, today=None):
    """The checked facts for one in-scope customer, from their latest score row."""
    import json
    today = today or date.today()
    codes = json.loads(sc["codes"])
    due = date.fromisoformat(sc["next_due"]) if sc["next_due"] else None
    scen = scoring.SCENARIOS.get(sc["scenario"]) if sc["scenario"] else None
    probs = json.loads(sc["scenario_probs"]) if sc["scenario_probs"] else {}
    top_forecast = sorted(probs.items(), key=lambda kv: -kv[1])[:2]
    tier = sc["override_tier"] or sc["tier"]
    return {
        "tier": tier,
        "chance_pct": round(sc["probability"] * 100),
        "changes": [scoring.SIGNALS[c][1] for c in codes[:3]],
        "scenario": scen["title"] if scen else None,
        "forecasts": [(scoring.SCENARIOS[k]["title"], round(v * 100)) for k, v in top_forecast if v >= 0.15],
        "next_amount": round(sc["next_amount"] or 0),
        "next_due": due.strftime("%d %B") if due else None,
        "days_left": (due - today).days if due else None,
        "first_step": scoring.suggested_action(tier, sc["scenario"]),
        # The Retail DATA model has no time window (one snapshot), so the brief must not claim one.
        "horizon": "" if "Retail DATA" in (sc["model"] or "") else " in the next 60 days",
    }


def fact_lines(f):
    lines = [f"Risk level: {f['tier']}", f"Chance of missing a payment{f.get('horizon', ' in the next 60 days')}: {f['chance_pct']}%"]
    lines.append("What changed: " + ("; ".join(f["changes"]) if f["changes"] else "no single rule signal; the model sees a risky pattern"))
    if f["scenario"]:
        lines.append(f"Main scenario: {f['scenario']}")
    for title, pct in f["forecasts"]:
        lines.append(f"Forecast: {pct}% chance of '{title}' in the next 60 days")
    if f["next_due"]:
        when = "today" if f["days_left"] == 0 else f"in {f['days_left']} days"
        lines.append(f"Next payment: {f['next_amount']} JOD due on {f['next_due']} ({when})")
    lines.append(f"Recommended first step: {f['first_step']}")
    return lines


def template_brief(f):
    """Fallback when no language model is available: the same facts, in fixed sentences."""
    changed = ", ".join(c.lower() for c in f["changes"]) or "a risky overall pattern"
    text = f"This customer is {f['tier']} risk, with a {f['chance_pct']}% chance of missing a payment{f.get('horizon', ' in the next 60 days')}. "
    text += f"What changed: {changed}. "
    if f["next_due"]:
        text += f"The next payment of {f['next_amount']} JOD is due on {f['next_due']}. "
    return text + f"Recommended first step: {f['first_step']}."


def _model():
    global _llm
    if _llm is None:
        from llama_cpp import Llama  # imported lazily: the rest of Nabd works without it
        _llm = Llama(model_path=MODEL_FILE, n_ctx=2048, n_threads=max(1, (os.cpu_count() or 2) - 1),
                     seed=7, verbose=False)
    return _llm


def available():
    if not (MODEL_FILE and os.path.exists(MODEL_FILE)):
        return False
    try:
        import llama_cpp  # noqa: F401
        return True
    except ImportError:
        return False


def write(f, previous=None, problems=None):
    """Returns (text, generator name, milliseconds).

    previous/problems: a first draft and the Eval Agent's findings on it, for one guided rewrite.
    """
    start = time.time()
    if not available():
        return template_brief(f), "Template (no language model)", int((time.time() - start) * 1000)
    # No worked example: with this narrow task the model copied the example's wording onto other customers.
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "Facts:\n" + "\n".join(fact_lines(f)) +
                 "\n\nIn 1 or 2 sentences, starting 'This customer is still up to date, but', say what has changed."}]
    if previous and problems:
        messages += [{"role": "assistant", "content": previous.split(" Nabd rates them")[0]},
                     {"role": "user", "content": "A checker found these problems:\n- " + "\n- ".join(problems)
                      + "\nRewrite the 1 or 2 sentences using only the facts, with no numbers."}]
    with _lock:  # llama.cpp is not thread-safe: one brief at a time
        out = _model().create_chat_completion(messages=messages, temperature=0.1, top_p=0.9, max_tokens=90,
                                              repeat_penalty=1.1)
    narrative = " ".join(out["choices"][0]["message"]["content"].replace("*", "").split())
    # Nabd supplies every number itself, so any sentence where the model wrote a number is dropped.
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", narrative) if x and not re.search(r"\d", x)]
    narrative = " ".join(sentences[:2]) or "This customer is still up to date, but Nabd sees a change in their pattern."
    if narrative[-1] not in ".!?":
        narrative += "."
    return f"{narrative} {fixed_facts(f)}", MODEL_NAME, int((time.time() - start) * 1000)
