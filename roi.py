"""Return on investment of Nabd + Awn, per month: a deliberately simple, defensible estimate.

    clients kept on time = sum over today's High/Medium alerts of the model's chance of going late
                           x uplift (the share of would-be-late clients a contact keeps on time, vs no contact)
    benefit              = kept on time x (collections case cost + chance of default x loss given default x balance)
    cost                 = Awn AI calls (High) + staff calls (Medium) + platform + build spread over its life
    ROI                  = (benefit - cost) / cost

Only the EXTRA effect of contacting counts: clients who would have paid anyway are not a benefit. The uplift is an
assumption (Settings) until the control group measures it: then the measured drop in the late rate, contacted vs
control, replaces it. Simulated Awn outcomes are never used. The cautious case halves the uplift and leaves out the
credit-loss benefit; the break-even uplift is the effect contacting must have for the benefit to cover the cost.
"""


def compute(con, s, measured=None):
    """measured: the control group's relative drop in the late rate (0..1), or None to use the Settings uplift."""
    alerts = con.execute(
        """SELECT COALESCE(sc.override_tier, sc.tier) AS tier, COALESCE(sc.probability, 0) AS p,
                  (SELECT COALESCE(-SUM(JOD), 0) FROM products p WHERE p.CUSTOMER_NO = sc.CUSTOMER_NO) AS balance
           FROM scores sc WHERE sc.in_scope = 1 AND COALESCE(sc.override_tier, sc.tier) IN ('High', 'Medium')""").fetchall()
    uplift = measured if measured is not None else s["roi_uplift"]
    late = sum(a["p"] for a in alerts)                                      # expected to go late with no contact
    loss = sum(a["p"] * max(0, a["balance"]) for a in alerts) * s["roi_roll_rate"] * s["roi_lgd"]  # per unit of uplift
    high = sum(a["tier"] == "High" for a in alerts)
    costs = {"Awn AI calls (High)": high * s["roi_cost_ai_call"],
             "Staff calls (Medium)": (len(alerts) - high) * s["roi_cost_human_call"],
             "Platform": s["roi_platform_month"],
             "Build, spread over its life": s["roi_build_cost"] / max(1, s["roi_build_months"])}
    cost = sum(costs.values())
    ops_per_uplift = late * s["roi_cost_collection_case"]
    benefits = {"Collections work avoided": uplift * ops_per_uplift, "Credit losses avoided": uplift * loss}
    benefit = sum(benefits.values())
    cautious = 0.5 * uplift * ops_per_uplift                                 # half the uplift, no credit-loss benefit
    return {"alerts": len(alerts), "high": high, "late": late, "uplift": uplift, "measured": measured is not None,
            "kept": uplift * late, "benefits": benefits, "costs": costs, "benefit": benefit, "cost": cost,
            "net": benefit - cost, "roi": (benefit - cost) / cost if cost else None,
            "roi_cautious": (cautious - cost) / cost if cost else None,
            "break_even": cost / (ops_per_uplift + loss) if ops_per_uplift + loss else None}


def measured_uplift(effect):
    """The control group's relative drop in the late rate, once it can be trusted (2+ sheets, 100+ per group)."""
    if not effect or not effect.get("ready") or effect.get("small") or effect.get("diff") is None:
        return None
    base = effect["control"]["rate"]
    return max(0.0, effect["diff"] / base) if base else None
