"""
Koshpay By Treasury (v3.0) — Pure Python Live Web Application (Streamlit)
Upgraded with:
  1. Global 3-Google-Sheets Connector Persistence (shared across ALL logged-in users via
     Firebase Realtime Database `/koshpay_config/connectors` + Server-Wide Shared Store + st.secrets)
  2. Automatic 60-Second Live Refresh for all logged-in users (native Streamlit 60s fragment
     heartbeat + shared 60s minute-bucket server cache + automatic Firebase token renewal)
"""

import base64
import gzip
import hashlib
import secrets
import io
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

_ICON_PATH = os.path.join(os.path.dirname(__file__), "assets", "koshpay_icon.png")
st.set_page_config(
    page_title="Koshpay By Treasury",
    page_icon=_ICON_PATH if os.path.exists(_ICON_PATH) else "💎",
    layout="wide",
    initial_sidebar_state="expanded",
)

IST = timezone(timedelta(hours=5, minutes=30))

DEPARTMENTS = [
    "Corporate / Operations",
    "Projects & Operations",
    "Admin & Facilities",
    "IT & Telecom",
    "Treasury & Finance",
    "Marketing & Sales",
    "HR & Corporate",
    "Travel & Hospitality",
    "Legal & Compliance",
]

STAGES = [
    "Pending ERP Booking",
    "ERP Booked (Pending Audit)",
    "Audited (Pending Payment)",
    "Processed to Payment",
    "Cancelled",
    "Historical ERP Booked",
]

GLOBAL_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "data", "global_connectors.json")


# ---------------- THEME & STYLING ----------------
def inject_theme_css(dark_mode: bool = False) -> None:
    if dark_mode:
        bg_main = "#0B1120"
        card_bg = "#1E293B"
        card_border = "#334155"
        text_primary = "#F8FAFC"
        text_muted = "#94A3B8"
        sync_bg = "#111827"
        sync_border = "#1E293B"
    else:
        bg_main = "#F4F7FB"
        card_bg = "#FFFFFF"
        card_border = "#E2E8F0"
        text_primary = "#0F172A"
        text_muted = "#64748B"
        sync_bg = "#FFFFFF"
        sync_border = "#CBD5E1"

    st.markdown(
        f"""
        <style>
        .stApp {{ background-color: {bg_main}; color: {text_primary}; }}
        .block-container {{ padding-top: 1.25rem; padding-bottom: 2rem; }}
        .kosh-banner {{
            background: linear-gradient(135deg, #0F172A 0%, #1E293B 62%, #115E59 100%);
            color: #F8FAFC;
            padding: 1.25rem 1.65rem;
            border-radius: 16px;
            margin-bottom: 0.75rem;
            box-shadow: 0 10px 25px rgba(15, 23, 42, 0.12);
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.75rem;
        }}
        .kosh-title {{ font-size: 1.6rem; font-weight: 700; letter-spacing: -0.02em; margin: 0; color: #F8FAFC; }}
        .kosh-sub {{ font-size: 0.9rem; color: #CBD5E1; margin-top: 0.2rem; }}
        .kosh-pill {{
            background: rgba(20, 184, 166, 0.22);
            border: 1px solid rgba(94, 234, 212, 0.45);
            color: #5EEAD4;
            padding: 0.35rem 0.9rem;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 600;
        }}
        .sync-strip {{
            background: {sync_bg};
            border: 1px solid {sync_border};
            border-radius: 12px;
            padding: 0.55rem 1rem;
            margin-bottom: 1rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.5rem;
            font-size: 0.83rem;
            color: {text_primary};
        }}
        .sync-dot-live {{
            display: inline-block;
            width: 9px;
            height: 9px;
            border-radius: 50%;
            background: #10B981;
            margin-right: 6px;
            box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.2);
        }}
        .sync-dot-seed {{
            display: inline-block;
            width: 9px;
            height: 9px;
            border-radius: 50%;
            background: #F59E0B;
            margin-right: 6px;
        }}
        .kpi-card {{
            background: {card_bg};
            border: 1px solid {card_border};
            border-left: 5px solid #0D9488;
            border-radius: 14px;
            padding: 0.95rem 1.1rem;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
        }}
        .kpi-label {{
            font-size: 0.76rem;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: {text_muted};
            font-weight: 600;
        }}
        .kpi-val {{ font-size: 1.5rem; font-weight: 700; color: {text_primary}; margin-top: 0.2rem; }}
        .kpi-note {{ font-size: 0.78rem; color: #14B8A6; margin-top: 0.15rem; font-weight: 500; }}
        @media (max-width: 768px) {{
            .block-container {{ padding-top: 0.85rem; padding-left: 0.75rem; padding-right: 0.75rem; }}
            .kosh-banner {{ padding: 1rem 1.15rem; border-radius: 14px; }}
            .kosh-title {{ font-size: 1.28rem; }}
            .kosh-sub {{ font-size: 0.82rem; }}
            .kpi-card {{ margin-bottom: 0.55rem; padding: 0.85rem 0.95rem; }}
            .kpi-val {{ font-size: 1.3rem; }}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


# ---------------- UTILITY & FORMATTING ----------------
def now_ist_str() -> str:
    return datetime.now(IST).strftime("%d %b %Y, %I:%M:%S %p IST")


def safe_secret(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return os.environ.get(key, default).strip()


def fmt_inr(val: float) -> str:
    try:
        n = float(val or 0)
    except Exception:
        n = 0.0
    sign = "-" if n < 0 else ""
    n = abs(n)
    if n >= 1e7:
        return f"{sign}₹{n / 1e7:,.2f} Cr"
    if n >= 1e5:
        return f"{sign}₹{n / 1e5:,.2f} L"
    return f"{sign}₹{n:,.0f}"


def extract_sheet_csv_url(raw_url: str, tab_name: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        return ""
    if "output=csv" in url or "tqx=out:csv" in url or "/export?format=csv" in url:
        return url
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", url)
    if m:
        sid = m.group(1)
        return f"https://docs.google.com/spreadsheets/d/{sid}/gviz/tq?tqx=out:csv&sheet={quote(tab_name)}"
    return url


def infer_dept(vendor_name: str, inv_no: str) -> str:
    v = f"{vendor_name} {inv_no}".upper()
    if any(k in v for k in ["INFOCOMM", "VODAFONE", "AIRTEL", "SOFTWARE", "TECH", "DIGITAL", "COMPUTER"]):
        return "IT & Telecom"
    if any(k in v for k in ["RENT", "ESTATE", "FACILITY", "PEST", "SECURITY", "COURIER", "BEVERAGES"]):
        return "Admin & Facilities"
    if any(k in v for k in ["MARKETING", "MEDIA", "ADVERT", "PRINT", "EVENT"]):
        return "Marketing & Sales"
    if any(k in v for k in ["HR ", "MANEX", "STAFF", "CONSULT"]):
        return "HR & Corporate"
    if any(k in v for k in ["INSURANCE", "BANK", "FINANC", "LEGAL", "AUDIT"]):
        return "Treasury & Finance"
    if any(k in v for k in ["INFRA", "BUILD", "CONSTRUCT", "INTERIOR", "CEILING", "HILT", "MOTOR", "TYRE", "AUTOMOBILE"]):
        return "Projects & Operations"
    if any(k in v for k in ["TRIP", "MAKEMYTRIP", "TRAVEL", "HOTEL"]):
        return "Travel & Hospitality"
    return "Corporate / Operations"


# ---------------- SERVER-WIDE GLOBAL STATE (SHARED ACROSS ALL USERS) ----------------
@st.cache_resource
def get_server_shared_store() -> dict:
    """Singleton dictionary shared across ALL logged-in user sessions on this Python server."""
    initial = {
        "fb_api_key": safe_secret("FIREBASE_API_KEY", ""),
        "fb_db_url": safe_secret("FIREBASE_DB_URL", ""),
        "bills_url": safe_secret("SHEETS_BILLS_URL", ""),
        "status_url": safe_secret("SHEETS_STATUS_URL", ""),
        "payable_url": safe_secret("SHEETS_PAYABLE_URL", ""),
        "auto_refresh_enabled": True,
        "auto_refresh_sec": 60,
        "updated_by": "System Default",
        "updated_at": "",
        "manual_sync_version": 0,
    }
    if os.path.exists(GLOBAL_CONFIG_PATH):
        try:
            with open(GLOBAL_CONFIG_PATH, "r", encoding="utf-8") as f:
                disk_cfg = json.load(f)
            if isinstance(disk_cfg, dict):
                for k in ("fb_db_url", "bills_url", "status_url", "payable_url", "updated_by", "updated_at"):
                    if disk_cfg.get(k):
                        initial[k] = disk_cfg[k]
                if "auto_refresh_enabled" in disk_cfg:
                    initial["auto_refresh_enabled"] = bool(disk_cfg["auto_refresh_enabled"])
        except Exception:
            pass
    return initial


def persist_server_shared_store(updates: dict) -> None:
    store = get_server_shared_store()
    store.update(updates)
    try:
        os.makedirs(os.path.dirname(GLOBAL_CONFIG_PATH), exist_ok=True)
        disk_payload = {
            "fb_db_url": store.get("fb_db_url", ""),
            "bills_url": store.get("bills_url", ""),
            "status_url": store.get("status_url", ""),
            "payable_url": store.get("payable_url", ""),
            "auto_refresh_enabled": store.get("auto_refresh_enabled", True),
            "auto_refresh_sec": 60,
            "updated_by": store.get("updated_by", ""),
            "updated_at": store.get("updated_at", ""),
        }
        with open(GLOBAL_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(disk_payload, f, indent=2)
    except Exception:
        pass


# ---------------- FIREBASE AUTH & GLOBAL CLOUD DATABASE ----------------
def firebase_sign_in(api_key: str, email: str, password: str, sign_up: bool = False) -> dict:
    endpoint = "signUp" if sign_up else "signInWithPassword"
    url = f"https://identitytoolkit.googleapis.com/v1/accounts:{endpoint}?key={api_key}"
    resp = requests.post(
        url,
        json={"email": email, "password": password, "returnSecureToken": True},
        timeout=15,
    )
    data = resp.json()
    if "error" in data:
        raise ValueError(data["error"].get("message", "Authentication failed"))
    return data


def ensure_fresh_firebase_token() -> str:
    """Automatically renews Firebase idToken before 60-min expiry so all-day 60s auto-sync never drops."""
    user = st.session_state.get("user") or {}
    token = user.get("token", "")
    refresh_token = user.get("refresh_token", "")
    fetched_at = float(user.get("token_fetched_at", 0))
    api_key = st.session_state.get("fb_api_key") or get_server_shared_store().get("fb_api_key", "")

    if token and refresh_token and api_key and (time.time() - fetched_at > 2700):
        try:
            resp = requests.post(
                f"https://securetoken.googleapis.com/v1/token?key={api_key}",
                data={"grant_type": "refresh_token", "refresh_token": refresh_token},
                timeout=12,
            )
            if resp.status_code == 200:
                rdata = resp.json()
                new_tok = rdata.get("id_token", token)
                st.session_state.user["token"] = new_tok
                st.session_state.user["refresh_token"] = rdata.get("refresh_token", refresh_token)
                st.session_state.user["token_fetched_at"] = time.time()
                return new_tok
        except Exception:
            pass
    return token


def firebase_load_global_connectors(db_url: str, id_token: str = "") -> dict:
    """Reads globally saved 3-Google-Sheets links from Firebase for ALL logged-in users."""
    if not db_url:
        return {}
    clean = db_url.rstrip("/")
    q = f"?auth={id_token}" if id_token else ""
    resp = requests.get(f"{clean}/koshpay_config/connectors.json{q}", timeout=10)
    if resp.status_code == 200 and isinstance(resp.json(), dict):
        return resp.json()
    return {}


def firebase_save_global_connectors(db_url: str, payload: dict, id_token: str = "") -> tuple[bool, str]:
    """Saves the 3 Google Sheet links globally to Firebase so every user/device inherits them."""
    if not db_url:
        return False, "No Firebase Database URL provided."
    clean = db_url.rstrip("/")
    q = f"?auth={id_token}" if id_token else ""
    try:
        resp = requests.put(f"{clean}/koshpay_config/connectors.json{q}", json=payload, timeout=12)
        if resp.status_code in (200, 204):
            return True, "Saved to Firebase Cloud"
        if resp.status_code in (401, 403):
            return False, (
                "Firebase rejected unauthenticated write (HTTP 401/403). Sign in using 'Firebase Email Login' "
                "or paste the 5 lines below into Streamlit Cloud -> Settings -> Secrets for permanent storage."
            )
        return False, f"Firebase returned HTTP {resp.status_code}"
    except Exception as exc:
        return False, f"Firebase connection error: {exc}"


def firebase_load_overrides(db_url: str, id_token: str = "") -> dict:
    if not db_url:
        return {}
    clean = db_url.rstrip("/")
    q = f"?auth={id_token}" if id_token else ""
    resp = requests.get(f"{clean}/koshpay_overrides.json{q}", timeout=12)
    if resp.status_code == 200 and isinstance(resp.json(), dict):
        return resp.json()
    return {}


def firebase_save_override(db_url: str, rec_id: str, payload: dict, id_token: str = "") -> bool:
    if not db_url:
        return False
    clean = db_url.rstrip("/")
    q = f"?auth={id_token}" if id_token else ""
    resp = requests.put(f"{clean}/koshpay_overrides/{rec_id}.json{q}", json=payload, timeout=12)
    return resp.status_code in (200, 204)


def sync_global_connector_settings(id_token: str = "") -> dict:
    """Merges Firebase global config + server shared config so all users share the exact same 3 sheet links."""
    store = get_server_shared_store()
    db_url = st.session_state.get("fb_db_url") or store.get("fb_db_url", "")
    if db_url and not store.get("fb_db_url"):
        persist_server_shared_store({"fb_db_url": db_url})

    if db_url:
        try:
            cloud_cfg = firebase_load_global_connectors(db_url, id_token)
            if cloud_cfg:
                updates = {}
                for k in ("bills_url", "status_url", "payable_url", "updated_by", "updated_at"):
                    if cloud_cfg.get(k):
                        updates[k] = str(cloud_cfg[k]).strip()
                if "auto_refresh_enabled" in cloud_cfg:
                    updates["auto_refresh_enabled"] = bool(cloud_cfg["auto_refresh_enabled"])
                if updates:
                    persist_server_shared_store(updates)
        except Exception:
            pass
    return get_server_shared_store()


# ---------------- DATA RECONCILIATION & 60s SHARED CACHE ----------------
@st.cache_data(show_spinner=False)
def load_bundled_seed() -> list[dict]:
    seed_path = os.path.join(os.path.dirname(__file__), "data", "seed_invoices.json.gz")
    if not os.path.exists(seed_path):
        return []
    with gzip.open(seed_path, "rt", encoding="utf-8") as f:
        return json.load(f)


def reconcile_three_dataframes(
    df_bills: pd.DataFrame, df_stat: pd.DataFrame, df_pay: pd.DataFrame
) -> list[dict]:
    """Reconciles all 3 Google Sheets ('Bills', 'Invoice status', 'Net Payable') by Tracker No."""
    def c_str(v):
        if pd.isna(v):
            return ""
        s = str(v).strip()
        return "" if s.lower() == "nan" else s

    def c_tkr(v):
        s = c_str(v)
        return s[:-2] if s.endswith(".0") else s

    def c_dt(v):
        if pd.isna(v):
            return ""
        if hasattr(v, "strftime"):
            return v.strftime("%Y-%m-%d")
        s = str(v).strip()
        if not s or s.lower() == "nan" or "CANCEL" in s.upper():
            return ""
        dt = pd.to_datetime(s, errors="coerce")
        return dt.strftime("%Y-%m-%d") if pd.notna(dt) else s[:10]

    def c_num(v):
        if pd.isna(v):
            return 0.0
        try:
            return round(float(str(v).replace(",", "")), 2)
        except Exception:
            return 0.0

    status_by_tkr = {}
    for _, row in df_stat.iterrows():
        tkr = c_tkr(row.iloc[3] if len(row) > 3 else "")
        if not tkr:
            continue
        raw_pay = row.iloc[4] if len(row) > 4 else ""
        raw_pay_str = c_str(raw_pay)
        is_canc = "CANCEL" in raw_pay_str.upper()
        status_by_tkr[tkr] = {
            "aud_dt": c_dt(row.iloc[0] if len(row) > 0 else ""),
            "status_pay_dt": "" if is_canc else c_dt(raw_pay),
            "cancelled": is_canc,
            "holder": c_str(row.iloc[5] if len(row) > 5 else "") or "Audit Desk",
        }

    pay_by_key = {}
    pay_by_tkr = {}
    used_pay = set()
    for idx, row in df_pay.iterrows():
        tkr = c_tkr(row.iloc[8] if len(row) > 8 else "")
        bno = c_str(row.iloc[4] if len(row) > 4 else "")
        rec = {
            "idx": idx,
            "co": c_str(row.iloc[1] if len(row) > 1 else ""),
            "pay_dt": c_dt(row.iloc[2] if len(row) > 2 else ""),
            "ven": c_str(row.iloc[3] if len(row) > 3 else ""),
            "inv": bno,
            "amt": c_num(row.iloc[5] if len(row) > 5 else 0),
            "tds": c_num(row.iloc[6] if len(row) > 6 else 0),
            "net": c_num(row.iloc[7] if len(row) > 7 else 0),
            "tkr": tkr,
        }
        if tkr and tkr.upper() not in ("XX", "MANNUAL", "KIRAN"):
            pay_by_key[(tkr, bno.upper())] = rec
            pay_by_tkr.setdefault(tkr, []).append(rec)

    out = []
    max_sno = 0
    matched_status_tkrs = set()

    for _, row in df_bills.iterrows():
        sno_raw = row.iloc[0] if len(row) > 0 else None
        tkr = c_tkr(row.iloc[1] if len(row) > 1 else "")
        co = c_str(row.iloc[2] if len(row) > 2 else "")
        erp_dt = c_dt(row.iloc[3] if len(row) > 3 else "")
        ven = c_str(row.iloc[4] if len(row) > 4 else "")
        inv = c_str(row.iloc[5] if len(row) > 5 else "")
        amt_raw = row.iloc[6] if len(row) > 6 else None

        sno = None
        if not pd.isna(sno_raw) and str(sno_raw).strip():
            try:
                sno = int(float(sno_raw))
            except Exception:
                sno = None

        # Also support newly appended rows in Google Sheets where S.No. was left blank but Tracker + Vendor + Invoice exist
        if sno is None:
            if tkr and ven and inv and not pd.isna(amt_raw):
                sno = max_sno + 1
            else:
                continue

        if sno > max_sno:
            max_sno = sno

        amt = c_num(amt_raw)
        rmk_parts = []
        for col_i in (7, 8, 9):
            if len(row) > col_i:
                rv = c_str(row.iloc[col_i])
                if rv:
                    rmk_parts.append(rv)
        rmk = " | ".join(rmk_parts)

        special = (not tkr) or (tkr.upper() in ("XX", "MANNUAL", "KIRAN"))
        st_rec = {} if special else status_by_tkr.get(tkr, {})
        if st_rec:
            matched_status_tkrs.add(tkr)

        pay_rec = None
        if not special:
            k = (tkr, inv.upper())
            if k in pay_by_key and pay_by_key[k]["idx"] not in used_pay:
                pay_rec = pay_by_key[k]
                used_pay.add(pay_rec["idx"])
            elif tkr in pay_by_tkr:
                for cand in pay_by_tkr[tkr]:
                    if cand["idx"] not in used_pay:
                        pay_rec = cand
                        used_pay.add(cand["idx"])
                        break

        is_canc = bool(st_rec.get("cancelled")) or ("CANCEL" in rmk.upper())
        if is_canc:
            stg = "Cancelled"
        elif pay_rec is not None:
            stg = "Processed to Payment"
        elif st_rec:
            stg = "Audited (Pending Payment)"
        elif erp_dt:
            stg = "ERP Booked (Pending Audit)" if (erp_dt >= "2024-03-30" and not special) else "Historical ERP Booked"
        else:
            stg = "Pending ERP Booking"

        co_f = co or (pay_rec["co"] if pay_rec else "Omaxe Limited")
        ven_f = ven or (pay_rec["ven"] if pay_rec else "Unspecified Vendor")
        inv_f = inv or (pay_rec["inv"] if pay_rec else "")

        out.append({
            "id": f"REC-{sno:05d}",
            "sno": sno,
            "tkr": tkr or "XX",
            "co": co_f,
            "dept": infer_dept(ven_f, inv_f),
            "ven": ven_f,
            "inv": inv_f,
            "amt": amt,
            "tds": pay_rec["tds"] if pay_rec else 0.0,
            "net": pay_rec["net"] if pay_rec else amt,
            "erp_booked": bool(erp_dt),
            "erp_dt": erp_dt,
            "audited": bool(st_rec.get("aud_dt")) or stg == "Processed to Payment",
            "aud_dt": st_rec.get("aud_dt", ""),
            "paid_proc": stg == "Processed to Payment",
            "pay_dt": pay_rec["pay_dt"] if pay_rec else "",
            "holder": st_rec.get("holder") or ("ERP / Dept Desk" if stg == "ERP Booked (Pending Audit)" else "Treasury Archive"),
            "stg": stg,
            "rmk": rmk,
        })

    # Include any Net Payable rows not matched in Bills (e.g., Kiran / MANNUAL / direct payment entries)
    extra_count = 0
    for idx, row in df_pay.iterrows():
        if idx not in used_pay:
            tkr = c_tkr(row.iloc[8] if len(row) > 8 else "")
            ven_f = c_str(row.iloc[3] if len(row) > 3 else "")
            inv_f = c_str(row.iloc[4] if len(row) > 4 else "")
            if not ven_f and not inv_f:
                continue
            extra_count += 1
            st_rec = status_by_tkr.get(tkr, {})
            if st_rec:
                matched_status_tkrs.add(tkr)
            amt = c_num(row.iloc[5] if len(row) > 5 else 0)
            tds = c_num(row.iloc[6] if len(row) > 6 else 0)
            net = c_num(row.iloc[7] if len(row) > 7 else 0)
            pay_dt = c_dt(row.iloc[2] if len(row) > 2 else "")
            ven_clean = ven_f or "Unspecified Vendor"
            out.append({
                "id": f"PAY-{idx + 1:05d}",
                "sno": max_sno + extra_count,
                "tkr": tkr or "MANNUAL",
                "co": c_str(row.iloc[1] if len(row) > 1 else "") or "Omaxe Limited",
                "dept": infer_dept(ven_clean, inv_f),
                "ven": ven_clean,
                "inv": inv_f,
                "amt": amt,
                "tds": tds,
                "net": net,
                "erp_booked": True,
                "erp_dt": st_rec.get("aud_dt", pay_dt),
                "audited": True,
                "aud_dt": st_rec.get("aud_dt", pay_dt),
                "paid_proc": True,
                "pay_dt": pay_dt,
                "holder": st_rec.get("holder", "Naveen"),
                "stg": "Processed to Payment",
                "rmk": "",
            })

    # Include any newly added Tracker in Invoice Status not yet entered in Bills or Net Payable
    for tkr, st_rec in status_by_tkr.items():
        if tkr not in matched_status_tkrs:
            extra_count += 1
            stg = "Cancelled" if st_rec.get("cancelled") else "Audited (Pending Payment)"
            out.append({
                "id": f"AUD-{tkr}",
                "sno": max_sno + extra_count,
                "tkr": tkr,
                "co": "Omaxe Limited",
                "dept": "Corporate / Operations",
                "ven": f"Tracker #{tkr} (Pending ERP Bill Match)",
                "inv": f"TKR-{tkr}",
                "amt": 0.0,
                "tds": 0.0,
                "net": 0.0,
                "erp_booked": False,
                "erp_dt": "",
                "audited": True,
                "aud_dt": st_rec.get("aud_dt", ""),
                "paid_proc": False,
                "pay_dt": "",
                "holder": st_rec.get("holder", "Audit Desk"),
                "stg": stg,
                "rmk": "Logged in Invoice Status sheet",
            })

    return out


def download_sheet_csv(csv_url: str, sheet_label: str) -> pd.DataFrame:
    resp = requests.get(
        csv_url,
        headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
        timeout=25,
    )
    if resp.status_code != 200:
        raise ValueError(f"{sheet_label} returned HTTP {resp.status_code}. Check that link sharing is enabled.")
    head_sample = resp.text[:350].lstrip().lower()
    if head_sample.startswith("<!doctype html") or head_sample.startswith("<html"):
        raise ValueError(
            f"'{sheet_label}' is Restricted in Google Drive. Open it in Google Sheets -> Share -> "
            "set General access to 'Anyone with the link (Viewer)' (or File -> Share -> Publish to web -> CSV)."
        )
    return pd.read_csv(io.BytesIO(resp.content), low_memory=False)


@st.cache_data(ttl=120, max_entries=3, show_spinner=False)
def fetch_live_sheets_dataset(
    bills_csv_url: str,
    status_csv_url: str,
    payable_csv_url: str,
    minute_bucket: int,
    manual_sync_version: int,
) -> tuple[list[dict], str, dict]:
    """
    Server-wide 60-second cached fetcher shared by ALL logged-in users.
    `minute_bucket` advances every 60 seconds (`int(time.time() // 60)`), guaranteeing fresh
    60-second pulls while avoiding duplicate downloads when multiple users are online.
    """
    _ = (minute_bucket, manual_sync_version)
    dfb = download_sheet_csv(bills_csv_url, "Details of invoices (Bills)")
    dfs = download_sheet_csv(status_csv_url, "Invoice Status (Invoice status)")
    dfp = download_sheet_csv(payable_csv_url, "Invoice Net Payable Amount (Net Payable)")

    records = reconcile_three_dataframes(dfb, dfs, dfp)
    payload_bytes = json.dumps(records, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(payload_bytes).hexdigest()[:16]
    counts = {
        "bills_rows": len(dfb),
        "status_rows": len(dfs),
        "payable_rows": len(dfp),
        "unified_rows": len(records),
    }
    return records, digest, counts


def compute_overrides_digest(overrides: dict) -> str:
    if not overrides:
        return "empty"
    raw = json.dumps(overrides, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


# ---------------- SESSION INITIALIZATION & 30-DAY PERSISTENT LOGIN ----------------
PERSIST_SESSIONS_PATH = "/tmp/koshpay_active_sessions.json"
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days


@st.cache_resource
def get_persistent_sessions() -> dict:
    store = {}
    if os.path.exists(PERSIST_SESSIONS_PATH):
        try:
            with open(PERSIST_SESSIONS_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                now_ts = time.time()
                store = {
                    k: v for k, v in raw.items()
                    if isinstance(v, dict) and v.get("exp", 0) > now_ts
                }
        except Exception:
            store = {}
    return store


def save_persistent_sessions() -> None:
    try:
        with open(PERSIST_SESSIONS_PATH, "w", encoding="utf-8") as f:
            json.dump(get_persistent_sessions(), f)
    except Exception:
        pass


@st.cache_resource
def get_ls_auth_bridge():
    try:
        if hasattr(st, "components") and hasattr(st.components, "v2"):
            return st.components.v2.component(
                name="koshpay_persistence_bridge_v3",
                html="",
                css=":host { display: none !important; }",
                js="""
                export default function(component) {
                    const { data, setStateValue } = component;
                    const KEY = "koshpay_persistent_bundle_v3";
                    const op = (data && data.op) ? data.op : "read";
                    try {
                        if (op === "write" && data && data.payload) {
                            window.localStorage.setItem(KEY, data.payload);
                            setStateValue("result", "SAVED:" + (data.nonce || "1"));
                        } else if (op === "clear") {
                            window.localStorage.removeItem(KEY);
                            setStateValue("result", "CLEARED:" + (data.nonce || "1"));
                        } else {
                            const saved = window.localStorage.getItem(KEY);
                            setStateValue("result", saved ? saved : "__EMPTY__");
                        }
                    } catch (e) {
                        setStateValue("result", "__ERROR__");
                    }
                }
                """,
            )
    except Exception:
        pass
    return None


def exchange_firebase_refresh_token(api_key: str, refresh_tok: str) -> tuple[str, str]:
    resp = requests.post(
        f"https://securetoken.googleapis.com/v1/token?key={api_key}",
        data={"grant_type": "refresh_token", "refresh_token": refresh_tok},
        timeout=12,
    )
    if resp.status_code != 200:
        raise ValueError("Saved Firebase session expired; please sign in again.")
    rdata = resp.json()
    return rdata["id_token"], rdata.get("refresh_token", refresh_tok)


def build_browser_backup_bundle(user_dict: dict, fb_key: str, fb_db: str, exp_ts: float) -> str:
    g_store = get_server_shared_store()
    ls_bundle = {
        "email": user_dict.get("email", ""),
        "mode": user_dict.get("mode", "Workspace Session"),
        "refresh_token": user_dict.get("refresh_token", ""),
        "fb_api_key": fb_key,
        "fb_db_url": fb_db or g_store.get("fb_db_url", ""),
        "bills_url": g_store.get("bills_url", ""),
        "status_url": g_store.get("status_url", ""),
        "payable_url": g_store.get("payable_url", ""),
        "exp": exp_ts,
    }
    return base64.urlsafe_b64encode(json.dumps(ls_bundle).encode("utf-8")).decode("ascii")


def activate_user_session(user_dict: dict, fb_key: str, fb_db: str, remember: bool = True) -> None:
    if remember:
        sid = secrets.token_urlsafe(24)
        exp_ts = time.time() + SESSION_TTL_SECONDS
        user_with_sid = {**user_dict, "sid": sid}
        sessions = get_persistent_sessions()
        sessions[sid] = {
            "user": user_with_sid,
            "fb_api_key": fb_key,
            "fb_db_url": fb_db,
            "exp": exp_ts,
        }
        save_persistent_sessions()
        st.session_state["_active_sid"] = sid
        st.session_state["_pending_ls_write"] = build_browser_backup_bundle(
            user_with_sid, fb_key, fb_db, exp_ts
        )
        st.session_state["_ls_write_nonce"] = secrets.token_hex(4)
        st.session_state.user = user_with_sid
    else:
        st.session_state["_active_sid"] = ""
        st.session_state.user = dict(user_dict)


shared_store = get_server_shared_store()

if "user" not in st.session_state:
    st.session_state.user = None
if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = False
if "fb_api_key" not in st.session_state:
    st.session_state.fb_api_key = shared_store.get("fb_api_key", "")
if "fb_db_url" not in st.session_state:
    st.session_state.fb_db_url = shared_store.get("fb_db_url", "")
if "live_records" not in st.session_state:
    st.session_state.live_records = load_bundled_seed()
if "data_source_label" not in st.session_state:
    st.session_state.data_source_label = "Pre-Loaded 3-Sheet Database (32,875 records)"
if "last_synced_str" not in st.session_state:
    st.session_state.last_synced_str = now_ist_str()
if "last_sync_error" not in st.session_state:
    st.session_state.last_sync_error = ""
if "last_data_digest" not in st.session_state:
    st.session_state.last_data_digest = ""
if "fb_overrides" not in st.session_state:
    st.session_state.fb_overrides = {}
if "local_overrides" not in st.session_state:
    st.session_state.local_overrides = {}
if "user_auto_refresh" not in st.session_state:
    st.session_state.user_auto_refresh = True
if "force_full_reload_60s" not in st.session_state:
    st.session_state.force_full_reload_60s = False

# Handle explicit Sign Out vs. automatic session recovery on refresh
if st.session_state.user is None and st.session_state.get("_was_authenticated", False):
    sessions = get_persistent_sessions()
    for tok_id in (st.session_state.get("_active_sid", ""), st.query_params.get("ksid", "")):
        if tok_id and tok_id in sessions:
            sessions.pop(tok_id, None)
    save_persistent_sessions()
    try:
        st.query_params.clear()
    except Exception:
        pass
    st.session_state["_was_authenticated"] = False
    st.session_state["_active_sid"] = ""
    st.session_state["_pending_ls_write"] = ""
    st.session_state["_clear_ls_nonce"] = secrets.token_hex(4)
elif st.session_state.user is None and not st.session_state.get("_clear_ls_nonce"):
    url_sid = st.query_params.get("ksid", "")
    saved_entry = get_persistent_sessions().get(url_sid) if url_sid else None
    if saved_entry and saved_entry.get("exp", 0) > time.time():
        if saved_entry.get("fb_api_key"):
            st.session_state.fb_api_key = saved_entry["fb_api_key"]
        if saved_entry.get("fb_db_url"):
            st.session_state.fb_db_url = saved_entry["fb_db_url"]
        st.session_state.user = dict(saved_entry["user"])
        st.session_state["_active_sid"] = url_sid
    elif url_sid:
        try:
            del st.query_params["ksid"]
        except Exception:
            pass

inject_theme_css(st.session_state.dark_mode)


# ---------------- LOGIN SCREEN ----------------
if st.session_state.user is None:
    ls_bridge = get_ls_auth_bridge()
    if ls_bridge is not None:
        try:
            if st.session_state.get("_clear_ls_nonce"):
                cn = st.session_state["_clear_ls_nonce"]
                c_res = ls_bridge(
                    data={"op": "clear", "nonce": cn},
                    on_result_change=lambda: None,
                    key=f"k_ls_clr_{cn}",
                )
                if getattr(c_res, "result", None) == f"CLEARED:{cn}":
                    st.session_state["_clear_ls_nonce"] = ""
            elif not st.session_state.get("_ls_checked_once"):
                r_res = ls_bridge(
                    data={"op": "read"},
                    on_result_change=lambda: None,
                    key="k_ls_read",
                )
                raw_ls = getattr(r_res, "result", None)
                if raw_ls and raw_ls not in ("__EMPTY__", "__ERROR__"):
                    st.session_state["_ls_checked_once"] = True
                    ls_data = json.loads(base64.urlsafe_b64decode(raw_ls.encode("ascii")).decode("utf-8"))
                    if ls_data.get("exp", 0) > time.time():
                        fb_k = ls_data.get("fb_api_key") or st.session_state.fb_api_key
                        fb_d = ls_data.get("fb_db_url") or st.session_state.fb_db_url
                        st.session_state.fb_api_key = fb_k
                        st.session_state.fb_db_url = fb_d
                        # Also restore any saved Google Sheet connector URLs if server woke up from sleep!
                        restored_urls = {}
                        for uk in ("fb_db_url", "bills_url", "status_url", "payable_url"):
                            if ls_data.get(uk) and not get_server_shared_store().get(uk):
                                restored_urls[uk] = ls_data[uk]
                        if restored_urls:
                            persist_server_shared_store(restored_urls)
                        if ls_data.get("mode") == "Firebase Live" and ls_data.get("refresh_token") and fb_k:
                            id_tok, ref_tok = exchange_firebase_refresh_token(fb_k, ls_data["refresh_token"])
                            activate_user_session(
                                {
                                    "email": ls_data["email"],
                                    "token": id_tok,
                                    "refresh_token": ref_tok,
                                    "token_fetched_at": time.time(),
                                    "mode": "Firebase Live",
                                },
                                fb_k,
                                fb_d,
                                remember=True,
                            )
                            st.rerun()
                        elif ls_data.get("mode") == "Workspace Session" and ls_data.get("email"):
                            activate_user_session(
                                {
                                    "email": ls_data["email"],
                                    "token": "",
                                    "refresh_token": "",
                                    "token_fetched_at": 0,
                                    "mode": "Workspace Session",
                                },
                                fb_k,
                                fb_d,
                                remember=True,
                            )
                            st.rerun()
                elif raw_ls in ("__EMPTY__", "__ERROR__"):
                    st.session_state["_ls_checked_once"] = True
        except Exception:
            st.session_state["_ls_checked_once"] = True

    st.markdown(
        """
        <div class="kosh-banner">
            <div>
                <div class="kosh-title">💎 Koshpay By Treasury</div>
                <div class="kosh-sub">Enterprise Vendor Invoice Workflow, Audit Custody & Live 3-Sheet Payment Suite</div>
            </div>
            <div class="kosh-pill">Python Web App • Global 60s Live Sync</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns([1, 1.35, 1])
    with c2:
        st.subheader("Sign In to Treasury Workspace")
        auth_mode = st.radio(
            "Authentication Method",
            ["Firebase Email Login", "Quick Treasury Officer Access"],
            horizontal=True,
        )
        remember_me = st.checkbox("Keep me signed in on this browser (30 days)", value=True)
        if auth_mode == "Firebase Email Login":
            fb_key = st.text_input(
                "Firebase Web API Key",
                value=st.session_state.fb_api_key,
                type="password",
                help="Pre-fill automatically for everyone by adding FIREBASE_API_KEY in Streamlit Cloud Secrets.",
            )
            fb_db = st.text_input(
                "Firebase Realtime Database URL",
                value=st.session_state.fb_db_url,
                placeholder="https://your-project-default-rtdb.firebaseio.com",
            )
            email = st.text_input("Corporate Email", placeholder="name@omaxe.com")
            pwd = st.text_input("Password", type="password")
            col_a, col_b = st.columns(2)
            with col_a:
                if st.button("Sign In", type="primary", use_container_width=True):
                    try:
                        res = firebase_sign_in(fb_key.strip(), email.strip(), pwd, sign_up=False)
                        st.session_state.fb_api_key = fb_key.strip()
                        st.session_state.fb_db_url = fb_db.strip()
                        persist_server_shared_store(
                            {"fb_api_key": fb_key.strip(), "fb_db_url": fb_db.strip()}
                        )
                        activate_user_session(
                            {
                                "email": res["email"],
                                "token": res["idToken"],
                                "refresh_token": res.get("refreshToken", ""),
                                "token_fetched_at": time.time(),
                                "mode": "Firebase Live",
                            },
                            fb_key.strip(),
                            fb_db.strip(),
                            remember=remember_me,
                        )
                        st.rerun()
                    except Exception as err:
                        st.error(f"Firebase Sign-In Error: {err}")
            with col_b:
                if st.button("Create Account", use_container_width=True):
                    try:
                        res = firebase_sign_in(fb_key.strip(), email.strip(), pwd, sign_up=True)
                        st.session_state.fb_api_key = fb_key.strip()
                        st.session_state.fb_db_url = fb_db.strip()
                        persist_server_shared_store(
                            {"fb_api_key": fb_key.strip(), "fb_db_url": fb_db.strip()}
                        )
                        activate_user_session(
                            {
                                "email": res["email"],
                                "token": res["idToken"],
                                "refresh_token": res.get("refreshToken", ""),
                                "token_fetched_at": time.time(),
                                "mode": "Firebase Live",
                            },
                            fb_key.strip(),
                            fb_db.strip(),
                            remember=remember_me,
                        )
                        st.rerun()
                    except Exception as err:
                        st.error(f"Account Creation Error: {err}")
        else:
            officer_email = st.text_input("Treasury Officer Email", value="treasury.desk@omaxe.com")
            opt_db = st.text_input(
                "Optional Firebase Database URL (for global sheet links & shared edits)",
                value=st.session_state.fb_db_url,
            )
            if st.button("Enter Koshpay Workspace", type="primary", use_container_width=True):
                if opt_db.strip():
                    st.session_state.fb_db_url = opt_db.strip()
                    persist_server_shared_store({"fb_db_url": opt_db.strip()})
                activate_user_session(
                    {
                        "email": officer_email.strip() or "treasury@omaxe.com",
                        "token": "",
                        "refresh_token": "",
                        "token_fetched_at": 0,
                        "mode": "Workspace Session",
                    },
                    st.session_state.fb_api_key,
                    st.session_state.fb_db_url,
                    remember=remember_me,
                )
                st.rerun()
    st.stop()

st.session_state["_was_authenticated"] = True
st.session_state["_ls_checked_once"] = False
_curr_sid = st.session_state.get("_active_sid") or (st.session_state.user or {}).get("sid", "")
if _curr_sid and st.query_params.get("ksid", "") != _curr_sid:
    st.query_params["ksid"] = _curr_sid
if st.session_state.get("_pending_ls_write") and get_ls_auth_bridge() is not None:
    try:
        _wn = st.session_state.get("_ls_write_nonce", "1")
        _w_res = get_ls_auth_bridge()(
            data={"op": "write", "payload": st.session_state["_pending_ls_write"], "nonce": _wn},
            on_result_change=lambda: None,
            key=f"k_ls_wrt_{_wn}",
        )
        if getattr(_w_res, "result", None) == f"SAVED:{_wn}":
            st.session_state["_pending_ls_write"] = ""
    except Exception:
        st.session_state["_pending_ls_write"] = ""


# ---------------- GLOBAL SYNC ENGINE (RUNS ON LOAD & EVERY 60 SECONDS) ----------------
def execute_live_sync_cycle(force_manual: bool = False) -> bool:
    """
    Pulls global 3-Sheet URLs (from Firebase / server store), downloads & reconciles the 3 Google Sheets
    using the 60s minute-bucket cache, and merges live Firebase overrides.
    Returns True if underlying data changed since the last render.
    """
    active_token = ensure_fresh_firebase_token()
    g_cfg = sync_global_connector_settings(active_token)
    if g_cfg.get("fb_db_url"):
        st.session_state.fb_db_url = g_cfg["fb_db_url"]

    if force_manual:
        persist_server_shared_store({"manual_sync_version": int(g_cfg.get("manual_sync_version", 0)) + 1})
        g_cfg = get_server_shared_store()

    u_b = extract_sheet_csv_url(g_cfg.get("bills_url", ""), "Bills")
    u_s = extract_sheet_csv_url(g_cfg.get("status_url", ""), "Invoice status")
    u_p = extract_sheet_csv_url(g_cfg.get("payable_url", ""), "Net Payable")

    sheets_digest = "seed"
    if u_b and u_s and u_p:
        minute_bucket = int(time.time() // 60)
        manual_ver = int(g_cfg.get("manual_sync_version", 0))
        try:
            records, sheets_digest, counts = fetch_live_sheets_dataset(
                u_b, u_s, u_p, minute_bucket, manual_ver
            )
            st.session_state.live_records = records
            st.session_state.data_source_label = (
                f"Live 3 Google Sheets ({counts['unified_rows']:,} unified bills)"
            )
            st.session_state.last_sync_error = ""
        except Exception as exc:
            st.session_state.last_sync_error = str(exc)

    fb_ov = {}
    if st.session_state.fb_db_url:
        try:
            fb_ov = firebase_load_overrides(st.session_state.fb_db_url, active_token)
            st.session_state.fb_overrides = fb_ov
        except Exception:
            fb_ov = st.session_state.fb_overrides

    combined_digest = f"{sheets_digest}::{compute_overrides_digest(fb_ov)}::{u_b}::{u_s}::{u_p}"
    st.session_state.last_synced_str = now_ist_str()

    changed = st.session_state.last_data_digest != combined_digest
    st.session_state.last_data_digest = combined_digest
    return changed


# Initial sync on first authenticated render so newly logged-in users immediately see global sheets
if not st.session_state.last_data_digest:
    execute_live_sync_cycle(force_manual=False)

global_cfg = get_server_shared_store()
all_three_connected = bool(
    global_cfg.get("bills_url") and global_cfg.get("status_url") and global_cfg.get("payable_url")
)

# Merge base dataset + global Firebase overrides + current session overrides
merged_map = {r["id"]: dict(r) for r in st.session_state.live_records}
for rid, ov in {**st.session_state.fb_overrides, **st.session_state.local_overrides}.items():
    if rid in merged_map and isinstance(ov, dict):
        merged_map[rid].update(ov)
    elif isinstance(ov, dict) and "id" in ov:
        merged_map[rid] = ov

df_all = pd.DataFrame(list(merged_map.values()))


# ---------------- SIDEBAR ----------------
with st.sidebar:
    st.markdown("### 💎 Koshpay By Treasury")
    st.caption(f"Signed in: **{st.session_state.user['email']}** ({st.session_state.user['mode']})")

    c_tog1, c_tog2 = st.columns(2)
    with c_tog1:
        auto_on = st.toggle(
            "⏱️ 60s Sync",
            value=bool(global_cfg.get("auto_refresh_enabled", True) and st.session_state.user_auto_refresh),
            help="Automatically checks all 3 Google Sheets & Firebase every 60 seconds.",
        )
        st.session_state.user_auto_refresh = auto_on
    with c_tog2:
        dark_tog = st.toggle("🌙 Dark UI", value=st.session_state.dark_mode)
        if dark_tog != st.session_state.dark_mode:
            st.session_state.dark_mode = dark_tog
            st.rerun()

    st.session_state.force_full_reload_60s = st.checkbox(
        "Reload full screen every 60s (even if no cells changed)",
        value=st.session_state.force_full_reload_60s,
    )

    if st.button("🔄 Sync Now (All 3 Sheets & Firebase)", use_container_width=True, type="primary"):
        with st.spinner("Pulling latest rows from all 3 Google Sheets & Firebase..."):
            execute_live_sync_cycle(force_manual=True)
            st.rerun()

    include_archive = st.toggle("Include Pre-Apr 2024 ERP Archive (14,253 bills)", value=False)

    st.divider()
    st.markdown("#### Quick Filters")
    df_scope = df_all if include_archive else df_all[df_all["stg"] != "Historical ERP Booked"]
    sel_stage = st.multiselect("Workflow Stage", options=STAGES, default=[])
    companies = sorted(df_scope["co"].dropna().unique().tolist())
    sel_co = st.multiselect("Company", options=companies, default=[])
    depts = sorted(df_scope["dept"].dropna().unique().tolist())
    sel_dept = st.multiselect("Providing Department", options=depts, default=[])
    holders = sorted(df_scope["holder"].dropna().unique().tolist())
    sel_holder = st.multiselect("Current Holder (Bills At)", options=holders, default=[])
    search_q = st.text_input("Search Tracker / Vendor / Invoice No.", placeholder="e.g. 22023 or MANEX or VODAFONE")

    with st.expander("📱 Get One-Tap App Icon"):
        st.caption(
            "**Windows / Mac (Chrome or Edge):** Click the **Install App** icon in the right side of the address bar "
            "(or browser menu `⋮` → *Cast, save, and share* → *Install page as app*).\n\n"
            "**Android (Chrome):** Tap `⋮` (top right) → **Add to Home screen** → **Install**.\n\n"
            "**iPhone / iPad (Safari):** Tap **Share** (`↑` at bottom) → **Add to Home Screen** → **Add**."
        )

    st.divider()
    if st.button("Sign Out", use_container_width=True):
        st.session_state.user = None
        st.session_state.last_data_digest = ""
        st.rerun()


# Apply Filters
df_view = df_scope.copy()
if sel_stage:
    df_view = df_view[df_view["stg"].isin(sel_stage)]
if sel_co:
    df_view = df_view[df_view["co"].isin(sel_co)]
if sel_dept:
    df_view = df_view[df_view["dept"].isin(sel_dept)]
if sel_holder:
    df_view = df_view[df_view["holder"].isin(sel_holder)]
if search_q.strip():
    q = search_q.strip().upper()
    mask = (
        df_view["tkr"].astype(str).str.upper().str.contains(q, na=False)
        | df_view["ven"].astype(str).str.upper().str.contains(q, na=False)
        | df_view["inv"].astype(str).str.upper().str.contains(q, na=False)
        | df_view["co"].astype(str).str.upper().str.contains(q, na=False)
    )
    df_view = df_view[mask]

df_view = df_view.sort_values(by="sno", ascending=False)


# ---------------- HEADER & 60-SECOND AUTO-REFRESH HEARTBEAT ----------------
st.markdown(
    f"""
    <div class="kosh-banner">
        <div>
            <div class="kosh-title">💎 Koshpay By Treasury</div>
            <div class="kosh-sub">Live 3-Sheet Vendor Invoice Pipeline • {len(df_view):,} Matching Invoices Across {df_view['co'].nunique()} Companies</div>
        </div>
        <div class="kosh-pill">{'🟢 Global 3-Sheet Sync Active' if all_three_connected else '⚡ Ready for Global 3-Sheet Links'}</div>
    </div>
    """,
    unsafe_allow_html=True,
)


def _render_sync_heartbeat_body(periodic_tick: bool = False) -> None:
    if periodic_tick and st.session_state.user_auto_refresh:
        data_changed = execute_live_sync_cycle(force_manual=False)
        if data_changed or st.session_state.force_full_reload_60s:
            try:
                st.rerun(scope="app")
            except TypeError:
                st.rerun()

    dot_cls = "sync-dot-live" if all_three_connected else "sync-dot-seed"
    fb_badge = "🟢 Firebase Cloud Linked" if st.session_state.fb_db_url else "⚪ Local Server Mode"
    auto_badge = "⏱️ Auto-Refresh: Every 60s (ON)" if st.session_state.user_auto_refresh else "⏸️ Auto-Refresh: Paused"
    st.markdown(
        f"""
        <div class="sync-strip">
            <div><span class="{dot_cls}"></span><strong>Source:</strong> {st.session_state.data_source_label} &nbsp;|&nbsp; {fb_badge}</div>
            <div>{auto_badge} &nbsp;•&nbsp; <strong>Last Checked:</strong> {st.session_state.last_synced_str}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.session_state.last_sync_error:
        st.warning(f"Live Sheet Sync Notice: {st.session_state.last_sync_error}")


if hasattr(st, "fragment"):
    @st.fragment(run_every=timedelta(seconds=60))
    def live_60s_sync_heartbeat():
        # Skip duplicate fetch on the immediate initial mount; run full check on every 60s timer tick
        if st.session_state.get("_heartbeat_mounted", False):
            _render_sync_heartbeat_body(periodic_tick=True)
        else:
            st.session_state["_heartbeat_mounted"] = True
            _render_sync_heartbeat_body(periodic_tick=False)

    live_60s_sync_heartbeat()
else:
    _render_sync_heartbeat_body(periodic_tick=False)


# ---------------- WORKSPACE TABS ----------------
tab_dash, tab_track, tab_update, tab_vendors, tab_export, tab_connect = st.tabs([
    "📊 Executive Dashboard",
    "📋 Invoice Workflow Tracker",
    "✏️ Update Custody & Stage",
    "🏢 Vendor Master Directory",
    "📥 File Exports (Excel / CSV / PDF)",
    "🔗 Google Sheets & Firebase Connectors",
])

with tab_dash:
    c1, c2, c3, c4, c5 = st.columns(5)
    n_erp_pend = int((df_view["stg"] == "ERP Booked (Pending Audit)").sum())
    n_aud_pend = int((df_view["stg"] == "Audited (Pending Payment)").sum())
    n_paid = int((df_view["stg"] == "Processed to Payment").sum())
    tot_gross = float(df_view["amt"].sum())
    tot_net = float(df_view["net"].sum())

    with c1:
        st.markdown(
            f'<div class="kpi-card"><div class="kpi-label">Invoices in View</div>'
            f'<div class="kpi-val">{len(df_view):,}</div>'
            f'<div class="kpi-note">{df_view["ven"].nunique():,} Active Vendors</div></div>',
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f'<div class="kpi-card" style="border-left-color:#F59E0B"><div class="kpi-label">Booked in ERP • Pending Audit</div>'
            f'<div class="kpi-val">{n_erp_pend:,}</div>'
            f'<div class="kpi-note">Awaiting Audit Handoff</div></div>',
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            f'<div class="kpi-card" style="border-left-color:#6366F1"><div class="kpi-label">Audited • Pending Payment</div>'
            f'<div class="kpi-val">{n_aud_pend:,}</div>'
            f'<div class="kpi-note">In Custody for Net Payable</div></div>',
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            f'<div class="kpi-card" style="border-left-color:#10B981"><div class="kpi-label">Processed to Payment</div>'
            f'<div class="kpi-val">{n_paid:,}</div>'
            f'<div class="kpi-note">TDS & Net Settled</div></div>',
            unsafe_allow_html=True,
        )
    with c5:
        st.markdown(
            f'<div class="kpi-card" style="border-left-color:#0D9488"><div class="kpi-label">Total Net Payable</div>'
            f'<div class="kpi-val">{fmt_inr(tot_net)}</div>'
            f'<div class="kpi-note">Gross: {fmt_inr(tot_gross)}</div></div>',
            unsafe_allow_html=True,
        )

    st.write("")
    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown("#### Pipeline Breakdown by Stage")
        stg_summary = df_view.groupby("stg", as_index=False).agg(
            Invoices=("id", "count"),
            Gross_Amount=("amt", "sum"),
            Net_Payable=("net", "sum"),
        )
        st.dataframe(stg_summary, use_container_width=True, hide_index=True)
    with col_r:
        st.markdown("#### Custody Breakdown (Who Has the Invoices)")
        h_summary = (
            df_view.groupby(["holder", "stg"], as_index=False)
            .agg(Invoices=("id", "count"), Net_Payable=("net", "sum"))
            .sort_values("Invoices", ascending=False)
        )
        st.dataframe(h_summary.head(12), use_container_width=True, hide_index=True)

    col_c1, col_c2 = st.columns(2)
    with col_c1:
        st.markdown("#### Top Companies by Net Payable Volume")
        co_agg = df_view.groupby("co")["net"].sum().sort_values(ascending=False).head(10)
        st.bar_chart(co_agg, color="#0D9488")
    with col_c2:
        st.markdown("#### Department Invoice Distribution")
        dept_agg = df_view.groupby("dept")["id"].count().sort_values(ascending=False)
        st.bar_chart(dept_agg, color="#14B8A6")

with tab_track:
    st.markdown("#### Live Invoice Workflow Pipeline")
    display_cols = [
        "tkr", "co", "dept", "ven", "inv", "holder", "stg",
        "erp_dt", "aud_dt", "pay_dt", "amt", "tds", "net", "rmk",
    ]
    disp = df_view[display_cols].head(1000).rename(
        columns={
            "tkr": "Tracker No.",
            "co": "Company",
            "dept": "Department",
            "ven": "Vendor Name",
            "inv": "Invoice / Bill No.",
            "holder": "Current Holder (Bills At)",
            "stg": "Workflow Stage",
            "erp_dt": "ERP Booking Date",
            "aud_dt": "Audited Date",
            "pay_dt": "Payment Section Date",
            "amt": "Gross Amount (₹)",
            "tds": "TDS (₹)",
            "net": "Net Payable (₹)",
            "rmk": "Remarks",
        }
    )
    st.caption(
        f"Showing latest {len(disp):,} of {len(df_view):,} filtered records "
        "(use sidebar search to pinpoint any Tracker No., Vendor, or Bill No.)."
    )
    st.dataframe(disp, use_container_width=True, hide_index=True, height=520)

with tab_update:
    col_u1, col_u2 = st.columns([1.2, 1])
    with col_u1:
        st.markdown("#### Update Existing Invoice Status, Custody & Dates")
        lookup_tkr = st.text_input("Enter Tracker No. or Record ID to Edit", value="22023", key="edit_lookup_tkr")
        matches = df_all[
            (df_all["tkr"].astype(str) == lookup_tkr.strip())
            | (df_all["id"].astype(str) == lookup_tkr.strip())
        ]
        if len(matches) == 0:
            st.info("Enter a valid Tracker No. (e.g., 22023, 22015, 16104, 3891) to load its workflow card.")
        else:
            rec = matches.iloc[0].to_dict()
            st.success(f"Loaded **{rec['ven']}** • Invoice `{rec['inv']}` • Company: **{rec['co']}** (`{rec['id']}`)")
            with st.form("update_workflow_form"):
                f_dept = st.selectbox(
                    "Providing Department",
                    DEPARTMENTS,
                    index=DEPARTMENTS.index(rec["dept"]) if rec["dept"] in DEPARTMENTS else 0,
                )
                f_holder = st.text_input("Who Currently Has the Invoice (Bills At)", value=rec["holder"])
                c_s1, c_s2, c_s3 = st.columns(3)
                with c_s1:
                    f_erp_ok = st.checkbox("1. Booked in ERP?", value=bool(rec.get("erp_dt")))
                    f_erp_dt = st.text_input("ERP Booking Date (YYYY-MM-DD)", value=rec.get("erp_dt") or str(date.today()))
                with c_s2:
                    f_aud_ok = st.checkbox("2. Audited?", value=bool(rec.get("aud_dt")))
                    f_aud_dt = st.text_input("Audit Date (YYYY-MM-DD)", value=rec.get("aud_dt") or "")
                with c_s3:
                    f_pay_ok = st.checkbox("3. Processed to Payment?", value=bool(rec.get("pay_dt")))
                    f_pay_dt = st.text_input("Payment Section Date (YYYY-MM-DD)", value=rec.get("pay_dt") or "")
                c_a1, c_a2, c_a3 = st.columns(3)
                with c_a1:
                    f_amt = st.number_input("Gross Amount (₹)", value=float(rec.get("amt", 0.0)), step=100.0)
                with c_a2:
                    f_tds = st.number_input("TDS / Settlement (₹)", value=float(rec.get("tds", 0.0)), step=10.0)
                with c_a3:
                    f_net = st.number_input("Net Payable (₹)", value=float(f_amt - f_tds), step=100.0)
                f_rmk = st.text_input("Workflow Remarks", value=rec.get("rmk", ""))

                if st.form_submit_button("💾 Save Live Workflow Update", type="primary"):
                    if f_pay_ok:
                        new_stg = "Processed to Payment"
                    elif f_aud_ok:
                        new_stg = "Audited (Pending Payment)"
                    elif f_erp_ok:
                        new_stg = "ERP Booked (Pending Audit)"
                    else:
                        new_stg = "Pending ERP Booking"

                    updated_payload = {
                        **rec,
                        "dept": f_dept,
                        "holder": f_holder.strip() or "Treasury Desk",
                        "erp_booked": f_erp_ok,
                        "erp_dt": f_erp_dt.strip() if f_erp_ok else "",
                        "audited": f_aud_ok,
                        "aud_dt": f_aud_dt.strip() if f_aud_ok else "",
                        "paid_proc": f_pay_ok,
                        "pay_dt": f_pay_dt.strip() if f_pay_ok else "",
                        "amt": f_amt,
                        "tds": f_tds,
                        "net": f_net,
                        "stg": new_stg,
                        "rmk": f_rmk.strip(),
                        "updated_by": st.session_state.user["email"],
                        "updated_at": now_ist_str(),
                    }
                    st.session_state.local_overrides[rec["id"]] = updated_payload
                    tok = ensure_fresh_firebase_token()
                    saved_fb = firebase_save_override(
                        st.session_state.fb_db_url, rec["id"], updated_payload, tok
                    )
                    if saved_fb:
                        st.session_state.fb_overrides[rec["id"]] = updated_payload
                        st.success("Saved to live shared Firebase database for all logged-in users!")
                    else:
                        st.success("Saved in workspace session (add Firebase Database URL in the Global Connectors tab for cloud sync).")
                    st.rerun()

    with col_u2:
        st.markdown("#### Register New Vendor Invoice")
        with st.form("new_invoice_form"):
            n_tkr = st.text_input("Tracker No.", value=str(int(df_all["sno"].max()) + 1))
            n_co = st.text_input("Company Name", value="Omaxe Limited")
            n_dept = st.selectbox("Submitted By Department", DEPARTMENTS)
            n_ven = st.text_input("Vendor Name")
            n_inv = st.text_input("Invoice / Bill No.")
            n_holder = st.text_input("Current Holder (Bills At)", value="Naveen")
            n_amt = st.number_input("Invoice Gross Amount (₹)", min_value=0.0, step=500.0)
            n_erp_dt = st.date_input("ERP Booking Date", value=date.today())
            if st.form_submit_button("➕ Add Invoice to Pipeline"):
                new_sno = int(df_all["sno"].max()) + 1
                nid = f"REC-{new_sno:05d}"
                new_rec = {
                    "id": nid,
                    "sno": new_sno,
                    "tkr": n_tkr.strip(),
                    "co": n_co.strip(),
                    "dept": n_dept,
                    "ven": n_ven.strip() or "New Vendor",
                    "inv": n_inv.strip(),
                    "amt": float(n_amt),
                    "tds": 0.0,
                    "net": float(n_amt),
                    "erp_booked": True,
                    "erp_dt": str(n_erp_dt),
                    "audited": False,
                    "aud_dt": "",
                    "paid_proc": False,
                    "pay_dt": "",
                    "holder": n_holder.strip() or "Naveen",
                    "stg": "ERP Booked (Pending Audit)",
                    "rmk": f"Logged by {st.session_state.user['email']}",
                    "updated_by": st.session_state.user["email"],
                    "updated_at": now_ist_str(),
                }
                st.session_state.local_overrides[nid] = new_rec
                tok = ensure_fresh_firebase_token()
                if firebase_save_override(st.session_state.fb_db_url, nid, new_rec, tok):
                    st.session_state.fb_overrides[nid] = new_rec
                st.success(f"Added Tracker {n_tkr} ({nid})!")
                st.rerun()

with tab_vendors:
    st.markdown("#### Vendor Master Directory")
    v_agg = (
        df_view.groupby("ven", as_index=False)
        .agg(
            Total_Invoices=("id", "count"),
            Pending_Audit=("stg", lambda s: int((s == "ERP Booked (Pending Audit)").sum())),
            Pending_Payment=("stg", lambda s: int((s == "Audited (Pending Payment)").sum())),
            Processed=("stg", lambda s: int((s == "Processed to Payment").sum())),
            Gross_Billed=("amt", "sum"),
            Total_TDS=("tds", "sum"),
            Net_Payable=("net", "sum"),
        )
        .sort_values("Net_Payable", ascending=False)
    )
    st.dataframe(v_agg, use_container_width=True, hide_index=True, height=500)

with tab_export:
    st.markdown("#### Export Filtered Workflow Data")
    tot_net_exp = float(df_view["net"].sum())
    st.write(f"Current selection contains **{len(df_view):,}** invoices across **{df_view['ven'].nunique():,}** vendors.")
    exp_df = df_view[
        ["tkr", "co", "dept", "ven", "inv", "holder", "stg", "erp_dt", "aud_dt", "pay_dt", "amt", "tds", "net", "rmk"]
    ].rename(
        columns={
            "tkr": "Tracker No",
            "co": "Company Name",
            "dept": "Department",
            "ven": "Vendor Name",
            "inv": "Invoice No",
            "holder": "Current Holder",
            "stg": "Workflow Stage",
            "erp_dt": "ERP Booking Date",
            "aud_dt": "Audited Date",
            "pay_dt": "Payment Section Date",
            "amt": "Gross Amount",
            "tds": "TDS",
            "net": "Net Payable",
            "rmk": "Remarks",
        }
    )

    c_e1, c_e2, c_e3 = st.columns(3)
    with c_e1:
        csv_bytes = exp_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            "📄 Download CSV Report (.csv)",
            data=csv_bytes,
            file_name=f"Koshpay_Invoices_{date.today()}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with c_e2:
        xlsx_buf = io.BytesIO()
        with pd.ExcelWriter(xlsx_buf, engine="openpyxl") as writer:
            exp_df.head(15000).to_excel(writer, index=False, sheet_name="Koshpay Workflow")
        st.download_button(
            "📊 Download Excel Workbook (.xlsx)",
            data=xlsx_buf.getvalue(),
            file_name=f"Koshpay_Invoices_{date.today()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with c_e3:
        html_report = (
            f"<html><head><meta charset='utf-8'><title>Koshpay By Treasury Report</title>"
            f"<style>body{{font-family:Arial,sans-serif;padding:24px;color:#0F172A}}h1{{color:#0D9488}}"
            f"table{{border-collapse:collapse;width:100%;font-size:12px}}th{{background:#0F172A;color:#fff;padding:8px;text-align:left}}"
            f"td{{border-bottom:1px solid #CBD5E1;padding:6px}}</style></head>"
            f"<body><h1>Koshpay By Treasury — Workflow Status Report</h1>"
            f"<p>Generated: {now_ist_str()} | Records: {len(exp_df):,} | Net Payable: {fmt_inr(tot_net_exp)}</p>"
            f"{exp_df.head(500).to_html(index=False)}"
            f"<script>window.onload=function(){{window.print();}}</script></body></html>"
        )
        st.download_button(
            "🖨️ Download Printable PDF Report (.html)",
            data=html_report.encode("utf-8"),
            file_name=f"Koshpay_Print_Report_{date.today()}.html",
            mime="text/html",
            use_container_width=True,
        )

with tab_connect:
    st.markdown("#### 🌐 Google Sheets & Firebase Connectors (Permanent Global Setup)")

    has_secrets_sheets = bool(
        safe_secret("SHEETS_BILLS_URL")
        and safe_secret("SHEETS_STATUS_URL")
        and safe_secret("SHEETS_PAYABLE_URL")
    )
    if has_secrets_sheets:
        st.success(
            "🔒 **Locked in Streamlit Cloud Secrets:** All 3 Google Sheet URLs are permanently stored in your "
            "Streamlit Cloud Secrets vault. They will stay connected across refreshes, overnight sleep, and restarts."
        )
    else:
        st.info(
            "**How to keep your links permanent forever:** Paste your URLs below and click **Save Globally**. "
            "If you are signed in via **Firebase Email Login**, Koshpay saves them permanently to Firebase Cloud. "
            "For extra permanence (even without Firebase Login), copy the auto-generated **5-line Secrets block** at the bottom "
            "into **Manage app → Settings → Secrets** once."
        )

    if global_cfg.get("updated_at"):
        st.caption(
            f"Last updated in workspace by **{global_cfg.get('updated_by', 'Admin')}** on **{global_cfg.get('updated_at')}**"
        )

    with st.form("global_connectors_form"):
        fb_u = st.text_input(
            "Firebase Realtime Database URL (Global Cloud Persistence)",
            value=st.session_state.fb_db_url or global_cfg.get("fb_db_url", ""),
            placeholder="https://koshpay-treasury-default-rtdb.firebaseio.com",
        )
        u1 = st.text_input(
            "1. 'Details of invoices' Google Sheet URL (Tab: Bills)",
            value=global_cfg.get("bills_url", ""),
            placeholder="https://docs.google.com/spreadsheets/d/.../edit?usp=sharing",
        )
        u2 = st.text_input(
            "2. 'Invoice Status' Google Sheet URL (Tab: Invoice status)",
            value=global_cfg.get("status_url", ""),
            placeholder="https://docs.google.com/spreadsheets/d/.../edit?usp=sharing",
        )
        u3 = st.text_input(
            "3. 'Invoice Net Payable Amount' Google Sheet URL (Tab: Net Payable)",
            value=global_cfg.get("payable_url", ""),
            placeholder="https://docs.google.com/spreadsheets/d/.../edit?usp=sharing",
        )
        g_auto = st.checkbox(
            "Enable automatic 60-second background refresh by default for all logged-in users",
            value=bool(global_cfg.get("auto_refresh_enabled", True)),
        )

        submitted_global = st.form_submit_button(
            "💾 Save Globally for All Users & Activate 60s Auto-Sync",
            type="primary",
            use_container_width=True,
        )

    if submitted_global:
        clean_fb = fb_u.strip().rstrip("/")
        payload = {
            "bills_url": u1.strip(),
            "status_url": u2.strip(),
            "payable_url": u3.strip(),
            "auto_refresh_enabled": bool(g_auto),
            "auto_refresh_sec": 60,
            "updated_by": st.session_state.user["email"],
            "updated_at": now_ist_str(),
        }
        st.session_state.fb_db_url = clean_fb
        persist_server_shared_store({**payload, "fb_db_url": clean_fb})

        # Also update browser localStorage backup so links survive even if Streamlit Cloud container sleeps
        st.session_state["_pending_ls_write"] = build_browser_backup_bundle(
            st.session_state.user,
            st.session_state.fb_api_key,
            clean_fb,
            time.time() + SESSION_TTL_SECONDS,
        )
        st.session_state["_ls_write_nonce"] = secrets.token_hex(4)

        saved_to_cloud = False
        fb_msg = ""
        if clean_fb:
            tok = ensure_fresh_firebase_token()
            saved_to_cloud, fb_msg = firebase_save_global_connectors(clean_fb, payload, tok)

        if u1.strip() and u2.strip() and u3.strip():
            with st.spinner("Testing all 3 Google Sheet links and running initial reconciliation..."):
                execute_live_sync_cycle(force_manual=True)
                if st.session_state.last_sync_error:
                    st.error(f"Saved URLs, but encountered a Google Sheet access issue: {st.session_state.last_sync_error}")
                elif saved_to_cloud:
                    st.success(
                        "✅ Saved permanently to Firebase Cloud + Browser Backup! All 3 Google Sheets are live and auto-refreshing every 60s."
                    )
                    time.sleep(0.8)
                    st.rerun()
                else:
                    st.warning(
                        f"Sheets connected for this server session & backed up in your browser! "
                        f"({fb_msg or 'No Firebase URL entered.'}) Copy the 5 lines below into Streamlit Cloud -> Settings -> Secrets "
                        f"so your links remain permanently locked in even after server sleep."
                    )
        else:
            if saved_to_cloud:
                st.success("Connector settings saved permanently to Firebase Cloud.")
            else:
                st.info(f"Saved in current session. {fb_msg}")

    st.markdown("##### 🔒 Permanent Vault Block (Copy into Streamlit Cloud → Manage app → Settings → Secrets)")
    st.caption(
        "Pasting these 5 lines into Streamlit Cloud Secrets permanently locks in your Firebase & Google Sheet links "
        "so they never disappear across refreshes, different devices, or overnight server sleep:"
    )
    st.code(
        f"""FIREBASE_API_KEY = "{st.session_state.fb_api_key or 'paste_your_AIza_Web_API_Key_here'}"
FIREBASE_DB_URL = "{st.session_state.fb_db_url or global_cfg.get('fb_db_url') or 'https://your-project-default-rtdb.firebaseio.com'}"
SHEETS_BILLS_URL = "{global_cfg.get('bills_url') or 'https://docs.google.com/spreadsheets/d/.../edit?usp=sharing'}"
SHEETS_STATUS_URL = "{global_cfg.get('status_url') or 'https://docs.google.com/spreadsheets/d/.../edit?usp=sharing'}"
SHEETS_PAYABLE_URL = "{global_cfg.get('payable_url') or 'https://docs.google.com/spreadsheets/d/.../edit?usp=sharing'}"
""",
        language="toml",
    )
