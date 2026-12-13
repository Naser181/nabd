// Hover explanations for coded items used across every page (risk levels, statuses, verdicts, badges).
(function () {
  var TIPS = {
    "High": "Strong chance of missing a payment within 60 days. Call personally before the next due date.",
    "Medium": "Real chance of missing a payment. Remind first, then call if the payment still looks at risk.",
    "Watch": "Early signs only. No contact yet; Nabd re-scores daily and moves them up if it gets worse.",
    "Low": "No meaningful change in their payment pattern.",
    "New": "Flagged, nobody has contacted the customer yet.",
    "Follow up": "Contacted but not resolved: no answer or needs another call.",
    "Escalated": "Referred to the team lead.",
    "Plan agreed": "Customer agreed a plan. Alerts pause for the agreed period.",
    "Monitoring": "Customer will pay or declined support. Re-scored daily, no further contact unless it worsens.",
    "Agree": "Model, rule scorecard and evidence point the same way.",
    "Review": "Evidence and risk level don't match. A person should check before acting.",
    "Disagree": "The ML model and the rule scorecard are two or more levels apart.",
    "Strong": "Out-of-time AUC of at least 0.80.", "Good": "Out-of-time AUC of at least 0.70.",
    "Weak": "Out-of-time AUC of 0.60 to 0.70: use as a hint only.", "Not useful": "Out-of-time AUC below 0.60.",
    "Deployed": "The model Nabd uses for daily scoring.", "Now": "This scenario is already showing for the customer.",
    "Not connected": "Jev needs an API key in Settings.", "Connected": "Jev answers when you press Ask Jev."
  };
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll(".pill, .status, .badge").forEach(function (el) {
      if (el.hasAttribute("data-tip")) return;
      var text = el.textContent.trim(), key = Object.keys(TIPS).find(function (k) {
        return text === k || text.indexOf(k + " ") === 0 || text.indexOf("Eval Agent: " + k) === 0 || text.indexOf(k + " ·") === 0;
      });
      if (key) el.setAttribute("data-tip", TIPS[key]);
    });
  });
})();

// Chart tooltip: one floating tip for every [data-tip] mark, on hover and on keyboard focus.
(function () {
  var tip = document.createElement("div");
  tip.className = "chart-tip";
  tip.setAttribute("role", "status");
  document.addEventListener("DOMContentLoaded", function () { document.body.appendChild(tip); });
  function show(el, x, y) {
    tip.textContent = el.getAttribute("data-tip");
    tip.classList.add("on");
    var w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.min(window.innerWidth - w - 8, Math.max(8, x + 14)) + "px";
    tip.style.top = Math.max(8, y - h - 12) + "px";
  }
  function hide() { tip.classList.remove("on"); }
  document.addEventListener("mousemove", function (e) {
    var el = e.target.closest && e.target.closest("[data-tip]");
    if (el) show(el, e.clientX, e.clientY); else hide();
  });
  document.addEventListener("focusin", function (e) {
    var el = e.target.closest && e.target.closest("[data-tip]");
    if (!el) return hide();
    var r = el.getBoundingClientRect();
    show(el, r.left + r.width / 2, r.top);
  });
  document.addEventListener("focusout", hide);
})();

// Count tile numbers up from zero once, unless the user prefers reduced motion.
(function () {
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  document.querySelectorAll(".tile b").forEach(function (el) {
    var text = el.textContent.trim(), target = parseFloat(text.replace(/,/g, ""));
    if (!isFinite(target) || target === 0) return;
    var decimals = (text.split(".")[1] || "").replace(/\D/g, "").length, start = null, dur = 900;
    var fmt = function (v) { return v.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals }); };
    function step(t) {
      start = start || t;
      var k = Math.min(1, (t - start) / dur), eased = 1 - Math.pow(1 - k, 3);
      el.textContent = fmt(target * eased) + (text.match(/[^\d.,]+$/) || [""])[0];
      if (k < 1) requestAnimationFrame(step); else el.textContent = text;
    }
    requestAnimationFrame(step);
  });
})();

// Forms that need a yes first (data-confirm), e.g. the kill switch.
document.addEventListener("submit", function (e) {
  var msg = e.target.getAttribute && e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) e.preventDefault();
});

// Long-running forms (data-busy): show progress on the button and block a second submit.
document.addEventListener("submit", function (e) {
  var form = e.target, msg = form.getAttribute && form.getAttribute("data-busy");
  if (!msg) return;
  if (form.dataset.sent) { e.preventDefault(); return; }
  form.dataset.sent = "1";
  var btn = form.querySelector("button");
  if (btn) { btn.textContent = msg; btn.setAttribute("aria-busy", "true"); btn.classList.add("busy"); }
});
