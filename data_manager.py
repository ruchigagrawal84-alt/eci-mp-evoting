"""
data_manager.py — Centralized data layer using Pandas + Excel files.

Files managed:
  voter_data.xlsx     — Voter master data (VoterID, Name, Password, Constituency)
  campaigns.xlsx      — Campaign master (CampaignID, Name, Constituency, Start, End, Published)
  candidates.xlsx     — Candidates per campaign
  vote_records.xlsx   — One row per (CampaignID, VoterID) cast vote
  audit_log.xlsx      — Security/activity audit trail
"""

import os
import pandas as pd
from datetime import datetime, timedelta
from utils import hash_password, parse_datetime, now, fmt_dt, next_id, DATE_FMT

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

VOTER_FILE     = os.path.join(DATA_DIR, "voter_data.xlsx")
CAMPAIGN_FILE  = os.path.join(DATA_DIR, "campaigns.xlsx")
CANDIDATE_FILE = os.path.join(DATA_DIR, "candidates.xlsx")
VOTE_FILE      = os.path.join(DATA_DIR, "vote_records.xlsx")
AUDIT_FILE     = os.path.join(DATA_DIR, "audit_log.xlsx")

# ─── Schema definitions ───────────────────────────────────────────────────────

VOTER_COLS     = ["VoterID", "Name", "Password", "Constituency",
                  "FailedAttempts", "LockedUntil"]
CAMPAIGN_COLS  = ["CampaignID", "CampaignName", "Constituency",
                  "StartDateTime", "EndDateTime", "Published"]
CANDIDATE_COLS = ["CandidateID", "CampaignID", "Name",
                  "PartyName", "PartySymbol", "AdditionalInfo"]
VOTE_COLS      = ["VoteID", "CampaignID", "VoterID",
                  "CandidateID", "Timestamp", "EncryptedVote"]
AUDIT_COLS     = ["Timestamp", "Actor", "ActorType", "Action", "Detail"]


def _ensure_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def _load(path: str, columns: list) -> pd.DataFrame:
    """Load an Excel file, or return empty DataFrame with correct columns."""
    if os.path.exists(path):
        try:
            return pd.read_excel(path, dtype=str).fillna("")
        except Exception:
            pass
    return pd.DataFrame(columns=columns)


def _save(df: pd.DataFrame, path: str):
    _ensure_dir()
    df.to_excel(path, index=False)


# ─── Audit Log ────────────────────────────────────────────────────────────────

def audit(actor: str, actor_type: str, action: str, detail: str = ""):
    df = _load(AUDIT_FILE, AUDIT_COLS)
    row = {
        "Timestamp": fmt_dt(now()),
        "Actor": actor,
        "ActorType": actor_type,
        "Action": action,
        "Detail": detail,
    }
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    _save(df, AUDIT_FILE)


# ─── Voter Data ───────────────────────────────────────────────────────────────

def load_voters() -> pd.DataFrame:
    return _load(VOTER_FILE, VOTER_COLS)


def get_voter(voter_id: str) -> dict | None:
    df = load_voters()
    rows = df[df["VoterID"].str.upper() == voter_id.upper()]
    if rows.empty:
        return None
    return rows.iloc[0].to_dict()


def update_voter(voter_id: str, updates: dict):
    df = load_voters()
    mask = df["VoterID"].str.upper() == voter_id.upper()
    for key, val in updates.items():
        df.loc[mask, key] = str(val)
    _save(df, VOTER_FILE)


def is_voter_locked(voter: dict) -> tuple[bool, str]:
    """Returns (is_locked, reason_message)."""
    locked_until_str = voter.get("LockedUntil", "")
    if not locked_until_str:
        return False, ""
    try:
        locked_until = datetime.strptime(locked_until_str, DATE_FMT)
        if now() < locked_until:
            remaining = locked_until - now()
            hrs = int(remaining.total_seconds() // 3600)
            mins = int((remaining.total_seconds() % 3600) // 60)
            return True, f"Account locked. Try after {hrs}h {mins}m."
    except Exception:
        pass
    return False, ""


def record_failed_voter_attempt(voter_id: str, max_attempts: int = 3):
    voter = get_voter(voter_id)
    if not voter:
        return
    attempts = int(voter.get("FailedAttempts", 0) or 0) + 1
    updates = {"FailedAttempts": attempts}
    if attempts >= max_attempts:
        locked_until = now() + timedelta(hours=48)
        updates["LockedUntil"] = fmt_dt(locked_until)
        audit(voter_id, "Voter", "ACCOUNT_LOCKED",
              f"Locked until {fmt_dt(locked_until)}")
    update_voter(voter_id, updates)


def reset_voter_attempts(voter_id: str):
    update_voter(voter_id, {"FailedAttempts": "0", "LockedUntil": ""})


# ─── Campaign Data ────────────────────────────────────────────────────────────

def load_campaigns() -> pd.DataFrame:
    return _load(CAMPAIGN_FILE, CAMPAIGN_COLS)


def save_campaigns(df: pd.DataFrame):
    _save(df, CAMPAIGN_FILE)


def get_campaign(campaign_id: str) -> dict | None:
    df = load_campaigns()
    rows = df[df["CampaignID"] == campaign_id]
    return rows.iloc[0].to_dict() if not rows.empty else None


def create_campaign(name: str, constituency: str,
                    start: datetime, end: datetime) -> str:
    df = load_campaigns()
    cid = next_id("CAMP", df["CampaignID"].tolist())
    row = {
        "CampaignID": cid,
        "CampaignName": name,
        "Constituency": constituency,
        "StartDateTime": fmt_dt(start),
        "EndDateTime": fmt_dt(end),
        "Published": "No",
    }
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    save_campaigns(df)
    audit("Admin", "Admin", "CAMPAIGN_CREATED", f"{cid} – {name}")
    return cid


def publish_campaign_result(campaign_id: str):
    df = load_campaigns()
    df.loc[df["CampaignID"] == campaign_id, "Published"] = "Yes"
    save_campaigns(df)
    audit("Admin", "Admin", "RESULT_PUBLISHED", campaign_id)


def active_campaigns_for_constituency(constituency: str) -> list[dict]:
    df = load_campaigns()
    results = []
    for _, row in df.iterrows():
        try:
            start = parse_datetime(row["StartDateTime"])
            end = parse_datetime(row["EndDateTime"])
        except Exception:
            continue
        if row["Constituency"].strip().lower() == constituency.strip().lower():
            if start <= now() <= end:
                results.append(row.to_dict())
    return results


# ─── Candidate Data ───────────────────────────────────────────────────────────

def load_candidates() -> pd.DataFrame:
    return _load(CANDIDATE_FILE, CANDIDATE_COLS)


def save_candidates(df: pd.DataFrame):
    _save(df, CANDIDATE_FILE)


def get_candidates_for_campaign(campaign_id: str) -> pd.DataFrame:
    df = load_candidates()
    return df[df["CampaignID"] == campaign_id].reset_index(drop=True)


def add_candidate(campaign_id: str, name: str, party_name: str,
                  party_symbol: str, additional_info: str = "") -> str:
    df = load_candidates()
    cid = next_id("CAND", df["CandidateID"].tolist())
    row = {
        "CandidateID": cid,
        "CampaignID": campaign_id,
        "Name": name,
        "PartyName": party_name,
        "PartySymbol": party_symbol,
        "AdditionalInfo": additional_info,
    }
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    save_candidates(df)
    audit("Admin", "Admin", "CANDIDATE_ADDED",
          f"{cid} – {name} ({party_name}) in {campaign_id}")
    return cid


# ─── Vote Records ─────────────────────────────────────────────────────────────

def load_votes() -> pd.DataFrame:
    return _load(VOTE_FILE, VOTE_COLS)


def has_voter_voted(campaign_id: str, voter_id: str) -> bool:
    df = load_votes()
    return not df[
        (df["CampaignID"] == campaign_id) &
        (df["VoterID"].str.upper() == voter_id.upper())
    ].empty


def cast_vote(campaign_id: str, voter_id: str, candidate_id: str) -> bool:
    """Record a vote. Returns False if already voted."""
    if has_voter_voted(campaign_id, voter_id):
        return False
    df = load_votes()
    vid = next_id("VOTE", df["VoteID"].tolist())
    # Simple XOR "encryption" of vote as bonus feature
    encrypted = _encrypt_vote(candidate_id, voter_id)
    row = {
        "VoteID": vid,
        "CampaignID": campaign_id,
        "VoterID": voter_id.upper(),
        "CandidateID": candidate_id,
        "Timestamp": fmt_dt(now()),
        "EncryptedVote": encrypted,
    }
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    _save(df, VOTE_FILE)
    audit(voter_id, "Voter", "VOTE_CAST",
          f"Campaign={campaign_id}, Candidate={candidate_id}")
    return True


def get_results(campaign_id: str) -> dict:
    """Returns {CandidateID: vote_count}."""
    df = load_votes()
    campaign_votes = df[df["CampaignID"] == campaign_id]
    return campaign_votes["CandidateID"].value_counts().to_dict()


# ─── Simple Vote Encryption ───────────────────────────────────────────────────

def _encrypt_vote(candidate_id: str, voter_id: str) -> str:
    """XOR bytes of candidate_id with repeated voter_id bytes → hex string."""
    key = (voter_id * 10).encode("utf-8")
    data = candidate_id.encode("utf-8")
    encrypted = bytes(d ^ key[i % len(key)] for i, d in enumerate(data))
    return encrypted.hex()


# ─── Sample Dataset Creator ───────────────────────────────────────────────────

def create_sample_dataset():
    """Create sample voter_data.xlsx with pre-hashed passwords."""
    _ensure_dir()

    voters = [
        {"VoterID": "MP001", "Name": "Ramesh Sharma",   "Password": hash_password("pass1234"),
         "Constituency": "Bhopal North",     "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP002", "Name": "Sunita Patel",    "Password": hash_password("sunita@99"),
         "Constituency": "Bhopal North",     "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP003", "Name": "Vikram Singh",    "Password": hash_password("vikram2024"),
         "Constituency": "Indore East",      "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP004", "Name": "Priya Joshi",     "Password": hash_password("priya@mp"),
         "Constituency": "Indore East",      "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP005", "Name": "Anita Verma",     "Password": hash_password("anita2024"),
         "Constituency": "Jabalpur West",    "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP006", "Name": "Deepak Tiwari",   "Password": hash_password("deepak@mp"),
         "Constituency": "Jabalpur West",    "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP007", "Name": "Kavita Dubey",    "Password": hash_password("kavita123"),
         "Constituency": "Gwalior South",    "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP008", "Name": "Suresh Yadav",    "Password": hash_password("suresh@99"),
         "Constituency": "Gwalior South",    "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP009", "Name": "Meena Rajput",    "Password": hash_password("meena2024"),
         "Constituency": "Ujjain Central",   "FailedAttempts": "0", "LockedUntil": ""},
        {"VoterID": "MP010", "Name": "Harish Chouhan",  "Password": hash_password("harish@mp"),
         "Constituency": "Ujjain Central",   "FailedAttempts": "0", "LockedUntil": ""},
    ]

    df = pd.DataFrame(voters, columns=VOTER_COLS)
    _save(df, VOTER_FILE)
    print(f"  ✓ Created: {VOTER_FILE}")

    print(f"\n  {'-'*55}")
    print(f"  {'VoterID':<10} {'Name':<20} {'Password (plain)':<15} {'Constituency'}")
    print(f"  {'-'*55}")
    plain = [
        ("MP001","Ramesh Sharma",   "pass1234",   "Bhopal North"),
        ("MP002","Sunita Patel",    "sunita@99",  "Bhopal North"),
        ("MP003","Vikram Singh",    "vikram2024", "Indore East"),
        ("MP004","Priya Joshi",     "priya@mp",   "Indore East"),
        ("MP005","Anita Verma",     "anita2024",  "Jabalpur West"),
        ("MP006","Deepak Tiwari",   "deepak@mp",  "Jabalpur West"),
        ("MP007","Kavita Dubey",    "kavita123",  "Gwalior South"),
        ("MP008","Suresh Yadav",    "suresh@99",  "Gwalior South"),
        ("MP009","Meena Rajput",    "meena2024",  "Ujjain Central"),
        ("MP010","Harish Chouhan",  "harish@mp",  "Ujjain Central"),
    ]
    for row in plain:
        print(f"  {row[0]:<10} {row[1]:<20} {row[2]:<15} {row[3]}")
    print(f"  {'-'*55}")
    print(f"\n  NOTE: Passwords are SHA-256 hashed in voter_data.xlsx\n")
