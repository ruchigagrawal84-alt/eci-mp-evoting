"""
app.py — Flask Web Application for ECI MP E-Voting System
==========================================================
Local:      python app.py  →  http://localhost:5000
Production: gunicorn wsgi:app  (on Render.com)
First time: visit /setup to seed all demo data
"""

import os, sys
from flask import (Flask, render_template, request, redirect,
                   url_for, session, flash, jsonify)
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))

from data_manager import (
    get_voter, record_failed_voter_attempt, reset_voter_attempts,
    is_voter_locked, active_campaigns_for_constituency,
    get_candidates_for_campaign, has_voter_voted, cast_vote,
    get_campaign, load_campaigns, get_results,
    create_campaign, add_candidate, publish_campaign_result,
    audit, DATA_DIR, VOTER_FILE, VOTE_COLS, AUDIT_COLS,
    CAMPAIGN_COLS, CANDIDATE_COLS, _save, _ensure_dir,
    create_sample_dataset, load_votes
)
from utils import (hash_password, verify_password, now, fmt_dt,
                   parse_datetime, next_id)
import pandas as pd

# ── App Setup ─────────────────────────────────────────────────────────────────
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ECI_MP_LOCAL_DEV_KEY_2024")
app.permanent_session_lifetime = timedelta(minutes=30)

ADMIN_CREDENTIALS = {"ECI_ADMIN": hash_password("Admin@MP2024")}
_admin_failed = {}
_admin_locked = {}

MP_CONSTITUENCIES = [
    "Bhopal North","Bhopal South","Indore East","Indore West",
    "Jabalpur West","Jabalpur East","Gwalior North","Gwalior South",
    "Ujjain Central","Ujjain North","Rewa","Sagar","Satna",
    "Morena","Chhindwara","Ratlam",
]

# ════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ════════════════════════════════════════════════════════════════════════════

def campaign_status_label(start_str, end_str):
    try:
        start = parse_datetime(start_str)
        end   = parse_datetime(end_str)
        cur   = now()
        if cur < start: return "upcoming"
        if cur > end:   return "ended"
        return "active"
    except Exception:
        return "unknown"

def get_all_campaigns_enriched():
    df = load_campaigns()
    result = []
    for _, row in df.iterrows():
        d = row.to_dict()
        d["status"] = campaign_status_label(d.get("StartDateTime",""), d.get("EndDateTime",""))
        d["candidate_count"] = len(get_candidates_for_campaign(d["CampaignID"]))
        result.append(d)
    return result

# ════════════════════════════════════════════════════════════════════════════
#  HEALTH CHECK
# ════════════════════════════════════════════════════════════════════════════

@app.route("/health")
def health():
    return jsonify({"status": "ok", "app": "ECI MP E-Voting"}), 200

# ════════════════════════════════════════════════════════════════════════════
#  HOME
# ════════════════════════════════════════════════════════════════════════════

@app.route("/")
def home():
    campaigns    = get_all_campaigns_enriched()
    active_count = sum(1 for c in campaigns if c["status"] == "active")
    total_votes  = len(load_votes())
    return render_template("home.html", active_count=active_count, total_votes=total_votes)

# ════════════════════════════════════════════════════════════════════════════
#  ADMIN
# ════════════════════════════════════════════════════════════════════════════

@app.route("/admin/login", methods=["GET","POST"])
def admin_login():
    if session.get("admin"):
        return redirect(url_for("admin_dashboard"))
    if request.method == "POST":
        username = request.form.get("username","").upper().strip()
        password = request.form.get("password","").strip()
        if username not in ADMIN_CREDENTIALS:
            flash("Invalid username.", "error")
            audit(username, "Admin", "LOGIN_FAILED_UNKNOWN")
            return render_template("admin_login.html")
        if _admin_locked.get(username):
            flash("Account locked — too many failed attempts.", "error")
            return render_template("admin_login.html")
        if verify_password(password, ADMIN_CREDENTIALS[username]):
            _admin_failed[username] = 0
            session["admin"] = username
            session.permanent = True
            audit(username, "Admin", "LOGIN_SUCCESS")
            flash(f"Welcome back, {username}!", "success")
            return redirect(url_for("admin_dashboard"))
        else:
            _admin_failed[username] = _admin_failed.get(username, 0) + 1
            left = 3 - _admin_failed[username]
            audit(username, "Admin", "LOGIN_FAILED", f"Attempt {_admin_failed[username]}")
            if _admin_failed[username] >= 3:
                _admin_locked[username] = True
                flash("Account LOCKED — too many failed attempts.", "error")
            else:
                flash(f"Wrong password. {left} attempt(s) remaining.", "error")
    return render_template("admin_login.html")

@app.route("/admin/logout")
def admin_logout():
    admin = session.pop("admin", None)
    if admin: audit(admin, "Admin", "LOGOUT")
    flash("Logged out successfully.", "success")
    return redirect(url_for("home"))

@app.route("/admin/dashboard")
def admin_dashboard():
    if not session.get("admin"): return redirect(url_for("admin_login"))
    campaigns   = get_all_campaigns_enriched()
    active      = sum(1 for c in campaigns if c["status"] == "active")
    upcoming    = sum(1 for c in campaigns if c["status"] == "upcoming")
    ended       = sum(1 for c in campaigns if c["status"] == "ended")
    total_votes = len(load_votes())
    return render_template("admin_dashboard.html",
        campaigns=campaigns, active=active, upcoming=upcoming,
        ended=ended, total_votes=total_votes)

@app.route("/admin/campaigns/create", methods=["GET","POST"])
def admin_create_campaign():
    if not session.get("admin"): return redirect(url_for("admin_login"))
    if request.method == "POST":
        name         = request.form.get("name","").strip()
        constituency = request.form.get("constituency","").strip()
        start_str    = request.form.get("start_dt","").strip()
        end_str      = request.form.get("end_dt","").strip()
        errors = []
        if not name:         errors.append("Campaign name is required.")
        if not constituency: errors.append("Constituency is required.")
        try:    start_dt = parse_datetime(start_str)
        except: errors.append("Invalid start date/time."); start_dt = None
        try:    end_dt = parse_datetime(end_str)
        except: errors.append("Invalid end date/time.");   end_dt = None
        if start_dt and end_dt and end_dt <= start_dt:
            errors.append("End time must be after start time.")
        if errors:
            for e in errors: flash(e, "error")
        else:
            cid = create_campaign(name, constituency, start_dt, end_dt)
            flash(f"Campaign '{name}' created! ID: {cid}", "success")
            return redirect(url_for("admin_campaign_detail", campaign_id=cid))
    return render_template("admin_create_campaign.html", constituencies=MP_CONSTITUENCIES)

@app.route("/admin/campaigns/<campaign_id>")
def admin_campaign_detail(campaign_id):
    if not session.get("admin"): return redirect(url_for("admin_login"))
    camp = get_campaign(campaign_id)
    if not camp:
        flash("Campaign not found.", "error")
        return redirect(url_for("admin_dashboard"))
    candidates  = get_candidates_for_campaign(campaign_id)
    status      = campaign_status_label(camp.get("StartDateTime",""), camp.get("EndDateTime",""))
    results     = get_results(campaign_id) if status == "ended" else {}
    total_votes = sum(results.values()) if results else 0
    cand_list = []
    for _, c in candidates.iterrows():
        d = c.to_dict()
        d["votes"] = results.get(d["CandidateID"], 0)
        d["pct"]   = round(d["votes"]/total_votes*100, 1) if total_votes else 0
        cand_list.append(d)
    cand_list.sort(key=lambda x: x["votes"], reverse=True)
    return render_template("admin_campaign_detail.html",
        camp=camp, candidates=cand_list, status=status, total_votes=total_votes)

@app.route("/admin/campaigns/<campaign_id>/add_candidate", methods=["POST"])
def admin_add_candidate(campaign_id):
    if not session.get("admin"): return redirect(url_for("admin_login"))
    name      = request.form.get("name","").strip()
    party     = request.form.get("party_name","").strip()
    sym       = request.form.get("party_symbol","").strip()
    info      = request.form.get("additional_info","").strip()
    if not name or not party or not sym:
        flash("Name, Party and Symbol are required.", "error")
    else:
        add_candidate(campaign_id, name, party, sym, info)
        flash(f"Candidate '{name}' added!", "success")
    return redirect(url_for("admin_campaign_detail", campaign_id=campaign_id))

@app.route("/admin/campaigns/<campaign_id>/publish", methods=["POST"])
def admin_publish_result(campaign_id):
    if not session.get("admin"): return redirect(url_for("admin_login"))
    camp = get_campaign(campaign_id)
    if not camp:
        flash("Campaign not found.", "error")
        return redirect(url_for("admin_dashboard"))
    try:    end_dt = parse_datetime(camp["EndDateTime"])
    except: end_dt = now()
    if now() <= end_dt:
        flash("Cannot publish — campaign is still active.", "error")
    else:
        publish_campaign_result(campaign_id)
        flash("Results published successfully!", "success")
    return redirect(url_for("admin_campaign_detail", campaign_id=campaign_id))

@app.route("/admin/voters")
def admin_voters():
    if not session.get("admin"): return redirect(url_for("admin_login"))
    from data_manager import load_voters
    voters = load_voters().to_dict(orient="records")
    return render_template("admin_voters.html", voters=voters)

@app.route("/admin/audit")
def admin_audit():
    if not session.get("admin"): return redirect(url_for("admin_login"))
    from data_manager import _load, AUDIT_FILE, AUDIT_COLS
    df   = _load(AUDIT_FILE, AUDIT_COLS)
    logs = df.to_dict(orient="records")
    logs.reverse()
    return render_template("admin_audit.html", logs=logs)

# ════════════════════════════════════════════════════════════════════════════
#  VOTER
# ════════════════════════════════════════════════════════════════════════════

@app.route("/voter/login", methods=["GET","POST"])
def voter_login():
    if session.get("voter_id"): return redirect(url_for("voter_dashboard"))
    if request.method == "POST":
        voter_id = request.form.get("voter_id","").upper().strip()
        password = request.form.get("password","").strip()
        voter    = get_voter(voter_id)
        if not voter:
            flash("Voter ID not found.", "error")
            audit(voter_id, "Voter", "LOGIN_FAILED_UNKNOWN")
            return render_template("voter_login.html")
        locked, lock_msg = is_voter_locked(voter)
        if locked:
            flash(f"Account locked: {lock_msg}", "error")
            return render_template("voter_login.html")
        if verify_password(password, voter["Password"]):
            reset_voter_attempts(voter_id)
            session["voter_id"]    = voter_id
            session["voter_name"]  = voter["Name"]
            session["voter_const"] = voter["Constituency"]
            session.permanent = True
            audit(voter_id, "Voter", "LOGIN_SUCCESS", voter["Constituency"])
            flash(f"Welcome, {voter['Name']}!", "success")
            return redirect(url_for("voter_dashboard"))
        else:
            record_failed_voter_attempt(voter_id)
            updated  = get_voter(voter_id)
            attempts = int(updated.get("FailedAttempts", 0) or 0)
            left     = max(0, 3 - attempts)
            audit(voter_id, "Voter", "LOGIN_FAILED", f"Attempt {attempts}")
            if left == 0:
                flash("Account locked for 48 hours.", "error")
            else:
                flash(f"Wrong password. {left} attempt(s) remaining.", "error")
    return render_template("voter_login.html")

@app.route("/voter/logout")
def voter_logout():
    voter_id = session.get("voter_id")
    if voter_id: audit(voter_id, "Voter", "LOGOUT")
    session.clear()
    flash("Logged out successfully.", "success")
    return redirect(url_for("home"))

@app.route("/voter/dashboard")
def voter_dashboard():
    if not session.get("voter_id"): return redirect(url_for("voter_login"))
    campaigns = active_campaigns_for_constituency(session["voter_const"])
    enriched  = []
    for c in campaigns:
        d = dict(c)
        d["already_voted"]   = has_voter_voted(c["CampaignID"], session["voter_id"])
        d["candidate_count"] = len(get_candidates_for_campaign(c["CampaignID"]))
        enriched.append(d)
    return render_template("voter_dashboard.html", campaigns=enriched)

@app.route("/voter/vote/<campaign_id>", methods=["GET","POST"])
def voter_vote(campaign_id):
    if not session.get("voter_id"): return redirect(url_for("voter_login"))
    voter_id   = session["voter_id"]
    camp       = get_campaign(campaign_id)
    if not camp:
        flash("Campaign not found.", "error")
        return redirect(url_for("voter_dashboard"))
    status = campaign_status_label(camp.get("StartDateTime",""), camp.get("EndDateTime",""))
    if status != "active":
        flash("This campaign is not currently active.", "error")
        return redirect(url_for("voter_dashboard"))
    if camp["Constituency"].strip().lower() != session["voter_const"].strip().lower():
        flash("You are not eligible to vote in this campaign.", "error")
        return redirect(url_for("voter_dashboard"))
    if has_voter_voted(campaign_id, voter_id):
        flash("You have already voted in this campaign.", "error")
        return redirect(url_for("voter_dashboard"))
    candidates = get_candidates_for_campaign(campaign_id)
    if request.method == "POST":
        step = request.form.get("step")
        if step == "select":
            candidate_id = request.form.get("candidate_id","").strip()
            if not candidate_id:
                flash("Please select a candidate.", "error")
                return render_template("voter_vote.html", camp=camp, candidates=candidates, step="select")
            session["pending_vote_camp"] = campaign_id
            session["pending_vote_cand"] = candidate_id
            cand_row = candidates[candidates["CandidateID"] == candidate_id]
            cand     = cand_row.iloc[0].to_dict() if not cand_row.empty else {}
            return render_template("voter_vote.html", camp=camp, candidates=candidates, step="confirm", selected_cand=cand)
        elif step == "confirm":
            password     = request.form.get("password","").strip()
            candidate_id = session.get("pending_vote_cand")
            voter        = get_voter(voter_id)
            if not verify_password(password, voter["Password"]):
                flash("Incorrect password. Vote not submitted.", "error")
                session.pop("pending_vote_camp", None)
                session.pop("pending_vote_cand", None)
                return render_template("voter_vote.html", camp=camp, candidates=candidates, step="select")
            success = cast_vote(campaign_id, voter_id, candidate_id)
            session.pop("pending_vote_camp", None)
            session.pop("pending_vote_cand", None)
            if success:
                cand_row  = candidates[candidates["CandidateID"] == candidate_id]
                cand_name = cand_row.iloc[0]["Name"] if not cand_row.empty else ""
                audit(voter_id, "Voter", "AUTO_LOGOUT", "Post-vote")
                voter_name = session.get("voter_name","")
                session.clear()
                return render_template("voter_success.html",
                    voter_name=voter_name, camp_name=camp["CampaignName"], cand_name=cand_name)
            else:
                flash("Duplicate vote detected.", "error")
                return redirect(url_for("voter_dashboard"))
    return render_template("voter_vote.html", camp=camp, candidates=candidates, step="select")

# ════════════════════════════════════════════════════════════════════════════
#  PUBLIC RESULTS
# ════════════════════════════════════════════════════════════════════════════

@app.route("/results")
def public_results():
    df = load_campaigns()
    published = []
    for _, row in df.iterrows():
        if row.get("Published") == "Yes":
            d           = row.to_dict()
            candidates  = get_candidates_for_campaign(d["CampaignID"])
            results_map = get_results(d["CampaignID"])
            total       = sum(results_map.values())
            cand_list   = []
            for _, c in candidates.iterrows():
                cd = c.to_dict()
                cd["votes"] = results_map.get(cd["CandidateID"], 0)
                cd["pct"]   = round(cd["votes"]/total*100, 1) if total else 0
                cand_list.append(cd)
            cand_list.sort(key=lambda x: x["votes"], reverse=True)
            d["candidates"]  = cand_list
            d["total_votes"] = total
            published.append(d)
    return render_template("public_results.html", campaigns=published)

# ════════════════════════════════════════════════════════════════════════════
#  SETUP
# ════════════════════════════════════════════════════════════════════════════

@app.route("/setup")
def run_setup():
    _ensure_dir()
    msgs = []
    if not os.path.exists(VOTER_FILE):
        create_sample_dataset()
        msgs.append("✓ voter_data.xlsx created with 10 sample voters")
    else:
        msgs.append("ℹ voter_data.xlsx already exists")
    from data_manager import VOTE_FILE, AUDIT_FILE
    if not os.path.exists(VOTE_FILE):
        _save(pd.DataFrame(columns=VOTE_COLS), VOTE_FILE)
        msgs.append("✓ vote_records.xlsx created")
    if not os.path.exists(AUDIT_FILE):
        _save(pd.DataFrame(columns=AUDIT_COLS), AUDIT_FILE)
        msgs.append("✓ audit_log.xlsx created")
    df = load_campaigns()
    if df.empty:
        cur = now()
        c1 = create_campaign("MLA General Election – Bhopal North","Bhopal North",
                              cur-timedelta(hours=1), cur+timedelta(days=7))
        c2 = create_campaign("MLA General Election – Indore East","Indore East",
                              cur-timedelta(hours=2), cur+timedelta(days=5))
        c3 = create_campaign("MLA By-Election – Jabalpur West","Jabalpur West",
                              cur+timedelta(days=1), cur+timedelta(days=8))
        for n,p,s,i in [("Rajendra Kumar Sharma","Bharatiya Janata Party","Lotus","Former MLA"),
                         ("Sunita Verma","Indian National Congress","Hand","Social Activist"),
                         ("Mohan Lal Yadav","Aam Aadmi Party","Broom","RTI Activist"),
                         ("Kavita Mishra","Bahujan Samaj Party","Elephant","Teacher"),
                         ("Ramesh Tiwari","Independent","Star","Businessman")]:
            add_candidate(c1,n,p,s,i)
        for n,p,s,i in [("Anil Singh Chouhan","Bharatiya Janata Party","Lotus","Engineer"),
                         ("Priya Patel","Indian National Congress","Hand","Doctor"),
                         ("Deepak Sharma","Samajwadi Party","Cycle","Farmer Rights"),
                         ("Rekha Jain","Independent","Arrow","Retired IAS")]:
            add_candidate(c2,n,p,s,i)
        for n,p,s,i in [("Harish Dubey","Bharatiya Janata Party","Lotus","Youth Leader"),
                         ("Anita Pandey","Indian National Congress","Hand","Journalist"),
                         ("Suresh Nayak","Independent","Torch","Social Worker")]:
            add_candidate(c3,n,p,s,i)
        msgs.append("✓ 3 demo campaigns + 12 candidates created")
    else:
        msgs.append("ℹ Campaigns already exist")
    return "<br>".join(msgs) + '<br><br><a href="/" style="color:#FF6B00">← Go to Home</a>'

# ════════════════════════════════════════════════════════════════════════════
#  RUN
# ════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    port  = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_ENV","development") != "production"
    app.run(debug=debug, host="0.0.0.0", port=port)
