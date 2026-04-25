"""
utils.py — Shared utilities: terminal colors, banner, date helpers, constants
"""

import os
import hashlib
from datetime import datetime


# ─── ANSI Color Helper ────────────────────────────────────────────────────────

COLORS = {
    "red":    "\033[91m",
    "green":  "\033[92m",
    "yellow": "\033[93m",
    "blue":   "\033[94m",
    "magenta":"\033[95m",
    "cyan":   "\033[96m",
    "white":  "\033[97m",
    "bold":   "\033[1m",
    "reset":  "\033[0m",
}

def color(text: str, col: str) -> str:
    """Wrap text in ANSI color codes."""
    return f"{COLORS.get(col, '')}{text}{COLORS['reset']}"


# ─── Banner ───────────────────────────────────────────────────────────────────

def print_banner():
    banner = r"""
  ███████╗ ██████╗██╗    ███╗   ███╗██████╗
  ██╔════╝██╔════╝██║    ████╗ ████║██╔══██╗
  █████╗  ██║     ██║    ██╔████╔██║██████╔╝
  ██╔══╝  ██║     ██║    ██║╚██╔╝██║██╔═══╝
  ███████╗╚██████╗██║    ██║ ╚═╝ ██║██║
  ╚══════╝ ╚═════╝╚═╝    ╚═╝     ╚═╝╚═╝
    Election Commission of India — Madhya Pradesh
    """
    print(color(banner, "cyan"))


# ─── Password Hashing ─────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    """SHA-256 hash of a password string."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def verify_password(plain: str, hashed: str) -> bool:
    return hash_password(plain) == hashed


# ─── Date / Time Helpers ──────────────────────────────────────────────────────

DATE_FMT = "%Y-%m-%d %H:%M"

def parse_datetime(dt_str: str) -> datetime:
    return datetime.strptime(dt_str.strip(), DATE_FMT)

def now() -> datetime:
    return datetime.now().replace(second=0, microsecond=0)

def fmt_dt(dt: datetime) -> str:
    return dt.strftime(DATE_FMT)

def is_campaign_active(start: datetime, end: datetime) -> bool:
    current = now()
    return start <= current <= end

def campaign_status(start: datetime, end: datetime) -> str:
    current = now()
    if current < start:
        return color("UPCOMING", "yellow")
    elif current > end:
        return color("ENDED", "red")
    else:
        return color("ACTIVE ✓", "green")


# ─── ID Generators ────────────────────────────────────────────────────────────

def next_id(prefix: str, existing_ids: list) -> str:
    nums = []
    for eid in existing_ids:
        try:
            nums.append(int(eid.replace(prefix, "")))
        except ValueError:
            pass
    next_num = (max(nums) + 1) if nums else 1
    return f"{prefix}{next_num:03d}"


# ─── Input Helpers ────────────────────────────────────────────────────────────

def prompt(label: str, required=True, secret=False) -> str:
    """Prompt user for input with optional masking."""
    import getpass
    while True:
        if secret:
            val = getpass.getpass(f"  {label}: ").strip()
        else:
            val = input(f"  {label}: ").strip()
        if val or not required:
            return val
        print(f"  {color('✗ This field is required.', 'red')}")

def divider(char="─", width=50, col="cyan"):
    print(color(char * width, col))

def section_header(title: str):
    divider()
    print(color(f"  {title}", "bold"))
    divider()

def clear():
    os.system("cls" if os.name == "nt" else "clear")
