"""Presentation-only helpers for the guided review workspace.

Navigation never changes workflow state; approvals remain in Workflow.approve.
"""
from html import escape

STAGES = (
    ("Data review", "Gate 1 · Review rows"),
    ("Model plan", "Gate 2 · Approve plan"),
    ("Screening", "Automatic · Fit and check"),
    ("Candidate review", "Gate 3 · Choose model"),
    ("Final inference", "Automatic · Estimate effects"),
    ("Results review", "Gate 4 · Approve export"),
)
POSITIONS = {"data_review": 0, "plan_review": 1, "screening_queued": 2,
             "screening_running": 2, "refit_queued": 3, "refit_running": 3, "model_review": 3, "final_queued": 4,
             "final_running": 4, "results_review": 5, "approved": 5}
PROBLEMS = {"blocked", "failed", "cancelled", "interrupted"}


def stage_state(row, approvals, attempts):
    """Derive navigation and completed stages from persisted evidence only."""
    gates = {a["gate"] for a in approvals}
    complete = {i for gate, i in ((1, 0), (2, 1), (3, 3), (4, 5)) if gate in gates}
    if row.get("screening"):
        complete.add(2)
    if row.get("final_result") and (row["final_result"].get("schema_version") != 3 or row["final_result"].get("status") == "completed"):
        complete.add(4)
    available = {0}
    if 1 in gates:
        available.add(1)
    if 2 in gates:
        available.add(2)
    if row.get("screening"):
        available.add(3)
    if 3 in gates:
        available.add(4)
    if row.get("final_result") and (row["final_result"].get("schema_version") != 3 or row["final_result"].get("status") == "completed"):
        available.add(5)
    position = POSITIONS.get(row["status"])
    if position is None:
        position = max(available)
        if attempts and 3 in gates and 5 not in available:
            position = 4
    available.add(position)
    items = []
    for i, (title, role) in enumerate(STAGES):
        status = "Complete" if i in complete else "Locked"
        if i == position and row["status"] != "approved":
            if row["status"] in PROBLEMS:
                status = row["status"].capitalize()
            elif row["status"] == "superseded":
                status = "Superseded"
            elif row["status"].endswith("queued"):
                status = "Queued"
            elif row["status"].endswith("running"):
                status = "Running"
            else:
                status = "Awaiting review"
        items.append(dict(index=i, title=title, role=role, status=status,
                          available=i in available, complete=i in complete))
    return position, len(complete), items


def summary_html(title, subtitle, status, tone="neutral"):
    tone = tone if tone in {"neutral", "good", "warning", "danger"} else "neutral"
    return f'''<div class="lmm-context"><div><strong>{escape(str(title))}</strong>
        <div class="lmm-muted">{escape(str(subtitle))}</div></div>
        <span class="lmm-badge {tone}">{escape(str(status))}</span></div>'''


def facts_html(facts):
    return '<div class="lmm-facts">' + ''.join(
        f'<div><span class="lmm-muted">{escape(str(label))}</span>'
        f'<div class="lmm-value">{escape(str(value))}</div></div>' for label, value in facts
    ) + '</div>'


STYLE = '''<style>
[data-testid="stMainBlockContainer"] { max-width:1450px; padding-top:2rem; }
.lmm-context, .lmm-facts { --lmm-line:color-mix(in srgb, var(--text-color, #233943) 15%, transparent); }
.lmm-context { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap;
    gap:12px; padding:16px 20px; border:1px solid var(--lmm-line); border-radius:10px;
    background:var(--secondary-background-color, #f4f7f8); margin-bottom:4px; }
.lmm-muted { font-size:13px; opacity:.78; overflow-wrap:anywhere; }
.lmm-badge { font-size:12px; padding:5px 10px; border-radius:6px; background:var(--background-color, #fff); }
.lmm-badge.good { color:var(--primary-color, #087f8c); }
.lmm-badge.warning { background:color-mix(in srgb, #db9e36 18%, var(--background-color, #fff)); }
.lmm-badge.danger { background:color-mix(in srgb, #d34f58 18%, var(--background-color, #fff)); }
.lmm-facts { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:16px;
    padding:16px 18px; border:1px solid var(--lmm-line); border-radius:9px; margin:4px 0 8px; }
.lmm-value { font-size:20px; font-weight:500; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; margin-top:4px; }
.st-key-guided-stage-rail { background:var(--secondary-background-color, #f4f7f8);
    padding:16px 12px; border-radius:10px; }
.st-key-guided-stage-rail button { text-align:left; justify-content:flex-start; }
[data-testid="stMain"] [data-testid="stVerticalBlock"].st-key-guided-stage-rail { gap:8px; }
.st-key-guided-stage-rail [data-testid="stCaptionContainer"] { margin:0 0 6px; }
.st-key-guided-stage-rail [data-testid="stCaptionContainer"] p { margin:0; font-size:13px; line-height:1.4; }
.st-key-guided-stage-content { min-width:0; }
[data-testid="stMain"] h2 { font-size:1.65rem; }
@media (max-width:640px) {
    .lmm-facts { grid-template-columns:1fr; gap:10px; }
    .lmm-value { font-size:18px; }
    .lmm-context { padding:14px; }
    .st-key-guided-stage-rail [data-testid="stVerticalBlock"] { gap:8px; }
}
</style>'''
