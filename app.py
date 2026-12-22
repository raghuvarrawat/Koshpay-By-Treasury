"""
Koshpay By Treasury — Pure Python Live Web Application (Streamlit)
Connects live to your 3 Google Sheets + Google Firebase Auth & Realtime Database.
"""

import gzip
import io
import json
import os
import re
from datetime import date, datetime
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="Koshpay By Treasury",
    page_icon="💎",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Eye-pleasing Treasury Navy & Royal Teal CSS
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.4rem; padding-bottom: 2rem; }
    .kosh-banner {
        background: linear-gradient(135deg, #0F172A 0%, #1E293B 65%, #115E59 100%);
        color: #F8FAFC;
        padding: 1.35rem 1.75rem;
        border-radius: 16px;
        margin-bottom: 1.2rem;
        box-shadow: 0 10px 25px rgba(15, 23, 42, 0.10);
        display: flex;
        justify-content: space-between;
        align-items: center;
    }
    .kosh-title { font-size: 1.65rem; font-weight: 700; letter-spacing: -0.02em; margin: 0; }
    .kosh-sub { font-size: 0.92rem; color: #CBD5E1; margin-top: 0.2rem; }
    .kosh-pill {
        background: rgba(20, 184, 166, 0.2);
        border: 1px solid rgba(20, 184, 166, 0.45);
        color: #5EEAD4;
        padding: 0.35rem 0.85rem;
        border-radius: 999px;
        font-size: 0.8rem;
        font-weight: 600;
    }
    .kpi-card {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-left: 5px solid #0D9488;
        border-radius: 14px;
        padding: 1rem 1.15rem;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
    }
    .kpi-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.05em; color: #64748B; font-weight: 600; }
    .kpi-val { font-size: 1.55rem; font-weight: 700; color: #0F172A; margin-top: 0.2rem; }
    .kpi-note { font-size: 0.78rem; color: #0D9488; margin-top: 0.15rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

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


def fmt_inr(val: float) -> str:
    try:
        n = float(val or 0)
    except Exception:
        n = 0.0
    sign = "-" if n < 0 else ""
    n = abs(n)
    if n >= 1e7:
        return f"{sign}₹{n/1e7:,.2f} Cr"
    if n >= 1e5:
        return f"{sign}₹{n/1e5:,.2f} L"
    return f"{sign}₹{n:,.0f}"


def extract_sheet_csv_url(raw_url: str, tab_name: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        return ""
    if "output=csv" in url or "tqx=out:csv" in url:
        return url
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", url)
    if m:
        sid = m.group(1)
        return f"https://docs.google.com/spreadsheets/d/{sid}/gviz/tq?tqx=out:csv&sheet={quote(tab_name)}"
    return url


@st.cache_data(show_spinner=False)
def load_bundled_seed() -> list[dict]:
    seed_path = os.path.join(os.path.dirname(__file__), "data", "seed_invoices.json.gz")
    if not os.path.exists(seed_path):
        return []
    with gzip.open(seed_path, "rt", encoding="utf-8") as f:
        return json.load(f)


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


def reconcile_three_dataframes(df_bills: pd.DataFrame, df_stat: pd.DataFrame, df_pay: pd.DataFrame) -> list[dict]:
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
        raw_pay = c_str(row.iloc[4] if len(row) > 4 else "")
        status_by_tkr[tkr] = {
            "aud_dt": c_dt(row.iloc[0] if len(row) > 0 else ""),
            "cancelled": "CANCEL" in raw_pay.upper(),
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
        }
        if tkr and tkr.upper() not in ("XX", "MANNUAL", "KIRAN"):
            pay_by_key[(tkr, bno.upper())] = rec
            pay_by_tkr.setdefault(tkr, []).append(rec)

    out = []
    for _, row in df_bills.iterrows():
        sno_raw = row.iloc[0] if len(row) > 0 else None
        if pd.isna(sno_raw) or not str(sno_raw).strip():
            continue
        try:
            sno = int(float(sno_raw))
        except Exception:
            continue
        tkr = c_tkr(row.iloc[1] if len(row) > 1 else "")
        co = c_str(row.iloc[2] if len(row) > 2 else "")
        erp_dt = c_dt(row.iloc[3] if len(row) > 3 else "")
        ven = c_str(row.iloc[4] if len(row) > 4 else "")
        inv = c_str(row.iloc[5] if len(row) > 5 else "")
        amt = c_num(row.iloc[6] if len(row) > 6 else 0)

        special = (not tkr) or (tkr.upper() in ("XX", "MANNUAL", "KIRAN"))
        st_rec = {} if special else status_by_tkr.get(tkr, {})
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

        if st_rec.get("cancelled"):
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
            "rmk": "",
        })
    return out


# ----------------FIREBASE HELPERS----------------
def firebase_sign_in(api_key: str, email: str, password: str, sign_up: bool = False) -> dict:
    endpoint = "signUp" if sign_up else "signInWithPassword"
    url = f"https://identitytoolkit.googleapis.com/v1/accounts:{endpoint}?key={api_key}"
    resp = requests.post(url, json={"email": email, "password": password, "returnSecureToken": True}, timeout=15)
    data = resp.json()
    if "error" in data:
        raise ValueError(data["error"].get("message", "Authentication failed"))
    return data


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


# ----------------SESSION STATE----------------
if "user" not in st.session_state:
    st.session_state.user = None
if "fb_api_key" not in st.session_state:
    st.session_state.fb_api_key = st.secrets.get("FIREBASE_API_KEY", "") if hasattr(st, "secrets") else ""
if "fb_db_url" not in st.session_state:
    st.session_state.fb_db_url = st.secrets.get("FIREBASE_DB_URL", "") if hasattr(st, "secrets") else ""
if "sheet_urls" not in st.session_state:
    st.session_state.sheet_urls = {"bills": "", "status": "", "payable": ""}
if "live_records" not in st.session_state:
    st.session_state.live_records = load_bundled_seed()
if "local_overrides" not in st.session_state:
    st.session_state.local_overrides = {}


# ----------------LOGIN SCREEN----------------
if st.session_state.user is None:
    st.markdown(
        """
        <div class="kosh-banner">
            <div>
                <div class="kosh-title">💎 Koshpay By Treasury</div>
                <div class="kosh-sub">Enterprise Vendor Invoice Workflow, Audit Custody & Payment Tracker</div>
            </div>
            <div class="kosh-pill">Python Web Suite • Live Sheets + Firebase</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns([1, 1.35, 1])
    with c2:
        st.subheader("Sign In to Treasury Workspace")
        auth_mode = st.radio("Authentication Method", ["Firebase Email Login", "Quick Treasury Officer Access"], horizontal=True)
        if auth_mode == "Firebase Email Login":
            fb_key = st.text_input("Firebase Web API Key", value=st.session_state.fb_api_key, type="password")
            fb_db = st.text_input("Firebase Realtime Database URL", value=st.session_state.fb_db_url, placeholder="https://your-project-default-rtdb.firebaseio.com")
            email = st.text_input("Corporate Email", placeholder="name@omaxe.com")
            pwd = st.text_input("Password", type="password")
            col_a, col_b = st.columns(2)
            with col_a:
                if st.button("Sign In", type="primary", use_container_width=True):
                    try:
                        res = firebase_sign_in(fb_key.strip(), email.strip(), pwd, sign_up=False)
                        st.session_state.fb_api_key = fb_key.strip()
                        st.session_state.fb_db_url = fb_db.strip()
                        st.session_state.user = {"email": res["email"], "token": res["idToken"], "mode": "Firebase Live"}
                        st.rerun()
                    except Exception as err:
                        st.error(f"Firebase Sign-In Error: {err}")
            with col_b:
                if st.button("Create Account", use_container_width=True):
                    try:
                        res = firebase_sign_in(fb_key.strip(), email.strip(), pwd, sign_up=True)
                        st.session_state.fb_api_key = fb_key.strip()
                        st.session_state.fb_db_url = fb_db.strip()
                        st.session_state.user = {"email": res["email"], "token": res["idToken"], "mode": "Firebase Live"}
                        st.rerun()
                    except Exception as err:
                        st.error(f"Account Creation Error: {err}")
        else:
            officer_email = st.text_input("Treasury Officer Email", value="treasury.desk@omaxe.com")
            opt_db = st.text_input("Optional Firebase Database URL (for live shared edits)", value=st.session_state.fb_db_url)
            if st.button("Enter Koshpay Workspace", type="primary", use_container_width=True):
                st.session_state.fb_db_url = opt_db.strip()
                st.session_state.user = {"email": officer_email.strip() or "treasury@omaxe.com", "token": "", "mode": "Workspace Session"}
                st.rerun()
    st.stop()


# ----------------MERGE OVERRIDES----------------
fb_overrides = {}
if st.session_state.fb_db_url:
    try:
        fb_overrides = firebase_load_overrides(st.session_state.fb_db_url, st.session_state.user.get("token", ""))
    except Exception:
        fb_overrides = {}

merged_map = {r["id"]: dict(r) for r in st.session_state.live_records}
for rid, ov in {**fb_overrides, **st.session_state.local_overrides}.items():
    if rid in merged_map and isinstance(ov, dict):
        merged_map[rid].update(ov)
    elif isinstance(ov, dict) and "id" in ov:
        merged_map[rid] = ov

df_all = pd.DataFrame(list(merged_map.values()))

# ----------------SIDEBAR----------------
with st.sidebar:
    st.markdown("### 💎 Koshpay By Treasury")
    st.caption(f"Signed in: **{st.session_state.user['email']}** ({st.session_state.user['mode']})")
    include_archive = st.toggle("Include Pre-Apr 2024 ERP Archive (14,253 bills)", value=False)
    if st.button("🔄 Refresh Live Sheets & Firebase", use_container_width=True):
        u_b = extract_sheet_csv_url(st.session_state.sheet_urls["bills"], "Bills")
        u_s = extract_sheet_csv_url(st.session_state.sheet_urls["status"], "Invoice status")
        u_p = extract_sheet_csv_url(st.session_state.sheet_urls["payable"], "Net Payable")
        if u_b and u_s and u_p:
            with st.spinner("Pulling live data from all 3 Google Sheets..."):
                try:
                    dfb = pd.read_csv(u_b)
                    dfs = pd.read_csv(u_s)
                    dfp = pd.read_csv(u_p)
                    st.session_state.live_records = reconcile_three_dataframes(dfb, dfs, dfp)
                    st.success("Synced live from all 3 Google Sheets!")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Sheet sync error: {exc}")
        else:
            st.rerun()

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
    search_q = st.text_input("Search Tracker / Vendor / Invoice No.", placeholder="e.g. 22015 or MANEX or VODAFONE")

    st.divider()
    if st.button("Sign Out", use_container_width=True):
        st.session_state.user = None
        st.rerun()

# Apply filters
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

# ----------------HEADER----------------
st.markdown(
    f"""
    <div class="kosh-banner">
        <div>
            <div class="kosh-title">💎 Koshpay By Treasury</div>
            <div class="kosh-sub">Live 3-Sheet Vendor Invoice Pipeline • {len(df_view):,} Matching Invoices Across {df_view['co'].nunique()} Companies</div>
        </div>
        <div class="kosh-pill">Live Connector Ready</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ----------------TABS----------------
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
        st.markdown(f'<div class="kpi-card"><div class="kpi-label">Invoices in View</div><div class="kpi-val">{len(df_view):,}</div><div class="kpi-note">{df_view["ven"].nunique():,} Active Vendors</div></div>', unsafe_allow_html=True)
    with c2:
        st.markdown(f'<div class="kpi-card" style="border-left-color:#F59E0B"><div class="kpi-label">Booked in ERP • Pending Audit</div><div class="kpi-val">{n_erp_pend:,}</div><div class="kpi-note">Awaiting Audit Handoff</div></div>', unsafe_allow_html=True)
    with c3:
        st.markdown(f'<div class="kpi-card" style="border-left-color:#6366F1"><div class="kpi-label">Audited • Pending Payment</div><div class="kpi-val">{n_aud_pend:,}</div><div class="kpi-note">In Custody for Net Payable</div></div>', unsafe_allow_html=True)
    with c4:
        st.markdown(f'<div class="kpi-card" style="border-left-color:#10B981"><div class="kpi-label">Processed to Payment</div><div class="kpi-val">{n_paid:,}</div><div class="kpi-note">TDS & Net Settled</div></div>', unsafe_allow_html=True)
    with c5:
        st.markdown(f'<div class="kpi-card" style="border-left-color:#0F172A"><div class="kpi-label">Total Net Payable</div><div class="kpi-val">{fmt_inr(tot_net)}</div><div class="kpi-note">Gross: {fmt_inr(tot_gross)}</div></div>', unsafe_allow_html=True)

    st.write("")
    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown("#### Pipeline Breakdown by Stage")
        stg_summary = df_view.groupby("stg", as_index=False).agg(Invoices=("id", "count"), Gross_Amount=("amt", "sum"), Net_Payable=("net", "sum"))
        st.dataframe(stg_summary, use_container_width=True, hide_index=True)
    with col_r:
        st.markdown("#### Custody Breakdown (Who Has the Invoices)")
        h_summary = df_view.groupby(["holder", "stg"], as_index=False).agg(Invoices=("id", "count"), Net_Payable=("net", "sum")).sort_values("Invoices", ascending=False)
        st.dataframe(h_summary.head(12), use_container_width=True, hide_index=True)

    col_c1, col_c2 = st.columns(2)
    with col_c1:
        st.markdown("#### Top Companies by Invoice Volume")
        co_agg = df_view.groupby("co")["net"].sum().sort_values(ascending=False).head(10)
        st.bar_chart(co_agg, color="#0D9488")
    with col_c2:
        st.markdown("#### Department Distribution")
        dept_agg = df_view.groupby("dept")["id"].count().sort_values(ascending=False)
        st.bar_chart(dept_agg, color="#1E293B")

with tab_track:
    st.markdown("#### Live Invoice Workflow Pipeline")
    display_cols = ["tkr", "co", "dept", "ven", "inv", "holder", "stg", "erp_dt", "aud_dt", "pay_dt", "amt", "tds", "net", "rmk"]
    disp = df_view[display_cols].head(1000).rename(columns={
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
    })
    st.caption(f"Showing latest {len(disp):,} of {len(df_view):,} filtered records (use sidebar search to pinpoint any Tracker or Bill No.).")
    st.dataframe(disp, use_container_width=True, hide_index=True, height=520)

with tab_update:
    col_u1, col_u2 = st.columns([1.2, 1])
    with col_u1:
        st.markdown("#### Update Existing Invoice Status, Custody & Dates")
        lookup_tkr = st.text_input("Enter Tracker No. or Record ID to Edit", value="22023")
        matches = df_all[(df_all["tkr"].astype(str) == lookup_tkr.strip()) | (df_all["id"].astype(str) == lookup_tkr.strip())]
        if len(matches) == 0:
            st.info("Enter a valid Tracker No. (e.g., 22023, 22015, 16104, 3891) to load its workflow card.")
        else:
            rec = matches.iloc[0].to_dict()
            st.success(f"Loaded **{rec['ven']}** • Invoice `{rec['inv']}` • Company: **{rec['co']}** (`{rec['id']}`)")
            with st.form("update_workflow_form"):
                f_dept = st.selectbox("Providing Department", DEPARTMENTS, index=DEPARTMENTS.index(rec["dept"]) if rec["dept"] in DEPARTMENTS else 0)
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
                        "updated_at": datetime.utcnow().isoformat(),
                    }
                    st.session_state.local_overrides[rec["id"]] = updated_payload
                    saved_fb = firebase_save_override(
                        st.session_state.fb_db_url,
                        rec["id"],
                        updated_payload,
                        st.session_state.user.get("token", ""),
                    )
                    msg = "Saved to live Firebase & session!" if saved_fb else "Saved in live workspace session (connect Firebase URL in Connectors tab for multi-user cloud persistence)."
                    st.success(msg)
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
                }
                st.session_state.local_overrides[nid] = new_rec
                firebase_save_override(st.session_state.fb_db_url, nid, new_rec, st.session_state.user.get("token", ""))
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
    st.write(f"Current selection contains **{len(df_view):,}** invoices across **{df_view['ven'].nunique():,}** vendors.")
    exp_df = df_view[["tkr", "co", "dept", "ven", "inv", "holder", "stg", "erp_dt", "aud_dt", "pay_dt", "amt", "tds", "net", "rmk"]].rename(columns={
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
    })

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
            exp_df.head(10000).to_excel(writer, index=False, sheet_name="Koshpay Workflow")
        st.download_button(
            "📊 Download Excel Workbook (.xlsx)",
            data=xlsx_buf.getvalue(),
            file_name=f"Koshpay_Invoices_{date.today()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with c_e3:
        html_report = f"""<html><head><meta charset='utf-8'><title>Koshpay By Treasury Report</title>
        <style>body{{font-family:Arial,sans-serif;padding:24px;color:#0F172A}}h1{{color:#0D9488}}
        table{{border-collapse:collapse;width:100%;font-size:12px}}th{{background:#0F172A;color:#fff;padding:8px;text-align:left}}
        td{{border-bottom:1px solid #CBD5E1;padding:6px}}</style></head>
        <body><h1>Koshpay By Treasury — Workflow Status Report</h1>
        <p>Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} | Records: {len(exp_df):,} | Net Payable: {fmt_inr(tot_net)}</p>
        {exp_df.head(500).to_html(index=False)}
        <script>window.onload=function(){{window.print();}}</script></body></html>"""
        st.download_button(
            "🖨️ Download Printable PDF Report (.html)",
            data=html_report.encode("utf-8"),
            file_name=f"Koshpay_Print_Report_{date.today()}.html",
            mime="text/html",
            use_container_width=True,
        )

with tab_connect:
    st.markdown("#### Live 3-Google-Sheets Connector (Zero Apps Script Required!)")
    st.info(
        "Open your 3 sheets in Google Drive, click **File → Save as Google Sheets**, and set **Share → Anyone with the link (Viewer)** "
        "(or **File → Share → Publish to web → CSV**). Paste the 3 links below—whenever anyone edits any of the 3 Google Sheets, "
        "clicking **Refresh Live Sheets** pulls the latest changes directly into Koshpay!"
    )
    u1 = st.text_input("1. 'Details of invoices' Google Sheet URL (Tab: Bills)", value=st.session_state.sheet_urls["bills"])
    u2 = st.text_input("2. 'Invoice Status' Google Sheet URL (Tab: Invoice status)", value=st.session_state.sheet_urls["status"])
    u3 = st.text_input("3. 'Invoice Net Payable Amount' Google Sheet URL (Tab: Net Payable)", value=st.session_state.sheet_urls["payable"])
    fb_u = st.text_input("Firebase Realtime Database URL", value=st.session_state.fb_db_url)
    if st.button("Save & Connect Live Sources", type="primary"):
        st.session_state.sheet_urls = {"bills": u1.strip(), "status": u2.strip(), "payable": u3.strip()}
        st.session_state.fb_db_url = fb_u.strip()
        st.success("Connector URLs saved! Click 'Refresh Live Sheets & Firebase' in the left sidebar anytime to sync.")
