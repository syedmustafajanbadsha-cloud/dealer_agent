import os
import re
import sqlite3
from datetime import date, datetime
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Dealer Agent — Final", page_icon="🏢", layout="wide")

DB_PATH = os.getenv("DEALER_DB_PATH", "dealer_agent.db")


def get_secret_or_env(key: str) -> str:
    try:
        if key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return os.getenv(key, "").strip()


SUPABASE_URL = get_secret_or_env("SUPABASE_URL").rstrip("/")
SUPABASE_KEY = get_secret_or_env("SUPABASE_KEY")
USE_SUPABASE = bool(SUPABASE_URL and SUPABASE_KEY)


# ---------------------------------------------------------
# SESSION STATE INIT
# ---------------------------------------------------------
if "auth_user" not in st.session_state:
    st.session_state.auth_user = None
if "access_token" not in st.session_state:
    st.session_state.access_token = None
if "refresh_token" not in st.session_state:
    st.session_state.refresh_token = None


# ---------------------------------------------------------
# SQLITE FALLBACK INIT
# ---------------------------------------------------------
def init_sqlite() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS properties (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prop_type TEXT NOT NULL,
                purpose TEXT NOT NULL,
                size TEXT NOT NULL,
                location TEXT NOT NULL,
                price_pkr INTEGER NOT NULL DEFAULT 0,
                contact TEXT NOT NULL DEFAULT '',
                features TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                budget_pkr INTEGER NOT NULL DEFAULT 0,
                preferred_location TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'New',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


init_sqlite()


# ---------------------------------------------------------
# SUPABASE AUTH (SIGN UP / SIGN IN / SIGN OUT)
# ---------------------------------------------------------
def auth_headers() -> dict:
    return {
        "apikey": SUPABASE_KEY,
        "Content-Type": "application/json",
    }


def supabase_sign_up(email: str, password: str) -> tuple[bool, str]:
    try:
        res = requests.post(
            f"{SUPABASE_URL}/auth/v1/signup",
            headers=auth_headers(),
            json={"email": email, "password": password},
            timeout=15,
        )
        data = res.json() if res.content else {}
        if res.status_code in (200, 201):
            session = data.get("session") or {}
            if session.get("access_token"):
                st.session_state.access_token = session["access_token"]
                st.session_state.refresh_token = session.get("refresh_token")
                st.session_state.auth_user = data.get("user") or {"email": email}
                return True, "اکاؤنٹ بن گیا اور آپ لاگ ان ہو چکے ہیں۔"
            return True, "اکاؤنٹ بن گیا۔ اگر ای میل کنفرمیشن آن ہے تو ان باکس چیک کریں، پھر لاگ ان کریں۔"
        msg = data.get("msg") or data.get("error_description") or res.text
        return False, f"سائن اپ ناکام: {msg}"
    except Exception as exc:
        return False, f"Auth request failed: {exc}"


def supabase_sign_in(email: str, password: str) -> tuple[bool, str]:
    try:
        res = requests.post(
            f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
            headers=auth_headers(),
            json={"email": email, "password": password},
            timeout=15,
        )
        data = res.json() if res.content else {}
        if res.status_code == 200 and data.get("access_token"):
            st.session_state.access_token = data["access_token"]
            st.session_state.refresh_token = data.get("refresh_token")
            st.session_state.auth_user = data.get("user") or {"email": email}
            return True, "کامیابی سے لاگ ان ہو گیا۔"
        msg = data.get("msg") or data.get("error_description") or res.text
        return False, f"لاگ ان ناکام: {msg}"
    except Exception as exc:
        return False, f"Auth request failed: {exc}"


def sign_out() -> None:
    token = st.session_state.access_token
    if USE_SUPABASE and token:
        try:
            requests.post(
                f"{SUPABASE_URL}/auth/v1/logout",
                headers={**auth_headers(), "Authorization": f"Bearer {token}"},
                timeout=10,
            )
        except Exception:
            pass
    st.session_state.auth_user = None
    st.session_state.access_token = None
    st.session_state.refresh_token = None


def _sb_db_headers() -> dict:
    bearer = st.session_state.access_token or SUPABASE_KEY
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {bearer}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }


# ---------------------------------------------------------
# DATABASE LAYER (Supabase Auth RLS + SQLite Fallback)
# ---------------------------------------------------------
def add_property(record: dict) -> tuple[bool, str]:
    record = {**record, "created_at": datetime.utcnow().isoformat()}
    if USE_SUPABASE:
        try:
            res = requests.post(
                f"{SUPABASE_URL}/rest/v1/properties",
                headers=_sb_db_headers(),
                json=record,
                timeout=15,
            )
            if res.status_code in (200, 201):
                return True, "Supabase میں پراپرٹی محفوظ ہو گئی۔"
            return False, f"Supabase error ({res.status_code}): {res.text}"
        except Exception as exc:
            return False, f"Supabase request failed: {exc}"

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO properties (prop_type, purpose, size, location, price_pkr, contact, features, created_at)
            VALUES (:prop_type, :purpose, :size, :location, :price_pkr, :contact, :features, :created_at)
            """,
            record,
        )
        conn.commit()
    return True, "SQLite میں پراپرٹی محفوظ ہو گئی۔"


def list_properties() -> pd.DataFrame:
    cols = ["id", "prop_type", "purpose", "size", "location", "price_pkr", "contact", "features", "created_at"]
    if USE_SUPABASE:
        try:
            res = requests.get(
                f"{SUPABASE_URL}/rest/v1/properties?select=*&order=id.desc",
                headers=_sb_db_headers(),
                timeout=15,
            )
            if res.status_code == 200:
                data = res.json()
                return pd.DataFrame(data, columns=cols) if data else pd.DataFrame(columns=cols)
        except Exception:
            pass

    with sqlite3.connect(DB_PATH) as conn:
        df = pd.read_sql_query("SELECT * FROM properties ORDER BY id DESC", conn)
    return df if not df.empty else pd.DataFrame(columns=cols)


def delete_property(prop_id: int) -> None:
    if USE_SUPABASE:
        try:
            requests.delete(
                f"{SUPABASE_URL}/rest/v1/properties?id=eq.{int(prop_id)}",
                headers=_sb_db_headers(),
                timeout=15,
            )
            return
        except Exception:
            pass
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM properties WHERE id = ?", (int(prop_id),))
        conn.commit()


def add_lead(record: dict) -> tuple[bool, str]:
    record = {**record, "created_at": datetime.utcnow().isoformat()}
    if USE_SUPABASE:
        try:
            res = requests.post(
                f"{SUPABASE_URL}/rest/v1/leads",
                headers=_sb_db_headers(),
                json=record,
                timeout=15,
            )
            if res.status_code in (200, 201):
                return True, "Supabase میں لیڈ محفوظ ہو گئی۔"
            return False, f"Supabase error ({res.status_code}): {res.text}"
        except Exception as exc:
            return False, f"Supabase request failed: {exc}"

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO leads (client_name, phone, budget_pkr, preferred_location, status, notes, created_at)
            VALUES (:client_name, :phone, :budget_pkr, :preferred_location, :status, :notes, :created_at)
            """,
            record,
        )
        conn.commit()
    return True, "SQLite میں لیڈ محفوظ ہو گئی۔"


def list_leads() -> pd.DataFrame:
    cols = ["id", "client_name", "phone", "budget_pkr", "preferred_location", "status", "notes", "created_at"]
    if USE_SUPABASE:
        try:
            res = requests.get(
                f"{SUPABASE_URL}/rest/v1/leads?select=*&order=id.desc",
                headers=_sb_db_headers(),
                timeout=15,
            )
            if res.status_code == 200:
                data = res.json()
                return pd.DataFrame(data, columns=cols) if data else pd.DataFrame(columns=cols)
        except Exception:
            pass

    with sqlite3.connect(DB_PATH) as conn:
        df = pd.read_sql_query("SELECT * FROM leads ORDER BY id DESC", conn)
    return df if not df.empty else pd.DataFrame(columns=cols)


def update_lead_status(lead_id: int, status: str) -> None:
    if USE_SUPABASE:
        try:
            requests.patch(
                f"{SUPABASE_URL}/rest/v1/leads?id=eq.{int(lead_id)}",
                headers=_sb_db_headers(),
                json={"status": status},
                timeout=15,
            )
            return
        except Exception:
            pass
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE leads SET status = ? WHERE id = ?", (status, int(lead_id)))
        conn.commit()


def delete_lead(lead_id: int) -> None:
    if USE_SUPABASE:
        try:
            requests.delete(
                f"{SUPABASE_URL}/rest/v1/leads?id=eq.{int(lead_id)}",
                headers=_sb_db_headers(),
                timeout=15,
            )
            return
        except Exception:
            pass
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM leads WHERE id = ?", (int(lead_id),))
        conn.commit()


def parse_pkr(val) -> int:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 0
    digits = re.sub(r"[^\d]", "", str(val))
    return int(digits) if digits else 0


# ---------------------------------------------------------
# AUTH GATE (SIGN IN / SIGN UP SCREEN)
# ---------------------------------------------------------
if USE_SUPABASE and not st.session_state.access_token:
    st.title("🏢 Dealer Agent — Login / Sign Up")
    st.caption("اپنے ای میل اور پاس ورڈ سے لاگ ان کریں یا نیا اکاؤنٹ بنائیں۔")

    tab_login, tab_signup = st.tabs(["لاگ ان (Sign In)", "نیا اکاؤنٹ (Sign Up)"])

    with tab_login:
        with st.form("login_form"):
            email = st.text_input("ای میل (Email)", key="login_email")
            password = st.text_input("پاس ورڈ (Password)", type="password", key="login_pass")
            if st.form_submit_button("لاگ ان کریں"):
                if not email.strip() or not password:
                    st.warning("ای میل اور پاس ورڈ دونوں درج کریں۔")
                else:
                    ok, msg = supabase_sign_in(email.strip(), password)
                    if ok:
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    with tab_signup:
        with st.form("signup_form"):
            s_email = st.text_input("ای میل (Email)", key="signup_email")
            s_password = st.text_input("پاس ورڈ (کم از کم 6 حروف)", type="password", key="signup_pass")
            s_confirm = st.text_input("پاس ورڈ دوبارہ لکھیں", type="password", key="signup_confirm")
            if st.form_submit_button("اکاؤنٹ بنائیں (Sign Up)"):
                if not s_email.strip() or not s_password:
                    st.warning("ای میل اور پاس ورڈ درج کریں۔")
                elif s_password != s_confirm:
                    st.error("دونوں پاس ورڈ آپس میں میل نہیں کھاتے۔")
                else:
                    ok, msg = supabase_sign_up(s_email.strip(), s_password)
                    if ok:
                        st.success(msg)
                        if st.session_state.access_token:
                            st.rerun()
                    else:
                        st.error(msg)
    st.stop()


# ---------------------------------------------------------
# MAIN APP (AUTHENTICATED OR LOCAL SQLITE)
# ---------------------------------------------------------
user_email = (st.session_state.auth_user or {}).get("email") or "Local Dealer"
st.title("🏢 Dealer Agent (ڈیلر ایجنٹ)")
db_badge = "Supabase Auth + Cloud DB" if USE_SUPABASE else f"SQLite ({DB_PATH})"
st.caption(f"User: {user_email} | Storage: {db_badge}")

with st.sidebar:
    st.write(f"👤 {user_email}")
    if USE_SUPABASE and st.button("لاگ آؤٹ (Sign Out)"):
        sign_out()
        st.rerun()
    st.divider()
    menu = st.radio(
        "سیکشن منتخب کریں:",
        [
            "1. پراپرٹیز (Inventory DB)",
            "2. کلائنٹ لیڈز (Leads DB)",
            "3. اسمارٹ میچنگ (Budget Match)",
            "4. اشتہار بنائیں (Ad Generator)",
            "5. کمیشن اور بیانہ (Deal Math)",
            "6. بیانہ / کرایہ ڈرافٹ (Docs)",
            "7. بلک امپورٹ (Lead Cleanup)",
        ],
    )

# 1. PROPERTIES INVENTORY DB
if menu == "1. پراپرٹیز (Inventory DB)":
    st.subheader("🏠 پراپرٹی شامل کریں اور محفوظ لسٹ دیکھیں")
    with st.form("add_prop_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        prop_type = c1.selectbox("قسم", ["House", "Plot", "Flat", "Shop", "Office"])
        purpose = c2.selectbox("غرض", ["For Sale", "For Rent"])
        size = c3.text_input("سائز", "5 Marla")

        c4, c5, c6 = st.columns(3)
        location = c4.text_input("لوکیشن / سیکٹر", "G-9/3 Islamabad")
        price_pkr = c5.number_input("قیمت (PKR)", min_value=0, value=25000000, step=500000)
        contact = c6.text_input("رابطہ نمبر", "0300-0000000")

        features = st.text_input("خصوصیات", "3 Bedrooms, Car Porch, Gas & Electricity")
        if st.form_submit_button("پراپرٹی محفوظ کریں"):
            if not location.strip():
                st.warning("لوکیشن درج کریں۔")
            else:
                ok, msg = add_property(
                    {
                        "prop_type": prop_type,
                        "purpose": purpose,
                        "size": size.strip(),
                        "location": location.strip(),
                        "price_pkr": int(price_pkr),
                        "contact": contact.strip(),
                        "features": features.strip(),
                    }
                )
                (st.success if ok else st.error)(msg)

    props_df = list_properties()
    st.dataframe(props_df, width="stretch")

    if not props_df.empty:
        csv = props_df.to_csv(index=False).encode("utf-8")
        st.download_button("📥 Properties CSV ڈاؤن لوڈ کریں", csv, "dealer_agent_properties.csv", "text/csv")

        del_id = st.number_input("حذف کرنے کے لیے Property ID", min_value=1, step=1, key="del_prop_id")
        if st.button("پراپرٹی حذف کریں"):
            delete_property(int(del_id))
            st.rerun()

# 2. CLIENT LEADS DB
elif menu == "2. کلائنٹ لیڈز (Leads DB)":
    st.subheader("📇 کلائنٹ لیڈ شامل کریں اور فالو اپ ٹریک کریں")
    with st.form("add_lead_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        client_name = c1.text_input("کلائنٹ کا نام", "")
        phone = c2.text_input("فون / WhatsApp", "")
        budget_pkr = c3.number_input("بجٹ (PKR)", min_value=0, value=25000000, step=500000)

        c4, c5 = st.columns(2)
        preferred_location = c4.text_input("پسندیدہ علاقہ", "G-9 / G-10")
        status = c5.selectbox("اسٹیٹس", ["New", "Visit Scheduled", "Negotiation", "Closed", "Lost"])

        notes = st.text_area("نوٹس", "")
        if st.form_submit_button("لیڈ محفوظ کریں"):
            if not client_name.strip():
                st.warning("کلائنٹ کا نام درج کریں۔")
            else:
                ok, msg = add_lead(
                    {
                        "client_name": client_name.strip(),
                        "phone": phone.strip(),
                        "budget_pkr": int(budget_pkr),
                        "preferred_location": preferred_location.strip(),
                        "status": status,
                        "notes": notes.strip(),
                    }
                )
                (st.success if ok else st.error)(msg)

    leads_df = list_leads()
    st.dataframe(leads_df, width="stretch")

    if not leads_df.empty:
        csv = leads_df.to_csv(index=False).encode("utf-8")
        st.download_button("📥 Leads CSV ڈاؤن لوڈ کریں", csv, "dealer_agent_leads.csv", "text/csv")

        c_upd1, c_upd2, c_upd3 = st.columns(3)
        upd_id = c_upd1.number_input("Lead ID", min_value=1, step=1, key="upd_lead_id")
        new_status = c_upd2.selectbox("نیا اسٹیٹس", ["New", "Visit Scheduled", "Negotiation", "Closed", "Lost"])
        if c_upd3.button("اسٹیٹس اپڈیٹ کریں"):
            update_lead_status(int(upd_id), new_status)
            st.rerun()

        del_lead_id = st.number_input("حذف کرنے کے لیے Lead ID", min_value=1, step=1, key="del_lead_id")
        if st.button("لیڈ حذف کریں"):
            delete_lead(int(del_lead_id))
            st.rerun()

# 3. SMART MATCHING
elif menu == "3. اسمارٹ میچنگ (Budget Match)":
    st.subheader("🎯 محفوظ پراپرٹیز سے کلائنٹ میچنگ")
    props_df = list_properties()
    if props_df.empty:
        st.info("پہلے 'پراپرٹیز' سیکشن میں کم از کم ایک پراپرٹی محفوظ کریں۔")
    else:
        max_budget = st.number_input("زیادہ سے زیادہ بجٹ (PKR)", min_value=0, value=30000000, step=500000)
        loc_filter = st.text_input("لوکیشن فلٹر (اختیاری)", "")
        matched = props_df[props_df["price_pkr"] <= max_budget]
        if loc_filter.strip():
            matched = matched[matched["location"].str.contains(loc_filter.strip(), case=False, na=False)]
        st.success(f"{len(matched)} پراپرٹیز میچ ہوئیں۔")
        st.dataframe(matched, width="stretch")

# 4. AD GENERATOR
elif menu == "4. اشتہار بنائیں (Ad Generator)":
    st.subheader("📢 WhatsApp / OLX اشتہار")
    c1, c2 = st.columns(2)
    prop_type = c1.selectbox("قسم", ["House", "Plot", "Flat", "Shop"])
    purpose = c2.selectbox("غرض", ["For Sale", "For Rent"])
    size = st.text_input("سائز", "5 Marla")
    location = st.text_input("لوکیشن", "G-9/3 Islamabad")
    demand = st.text_input("ڈیمانڈ", "2.50 Crore")
    phone = st.text_input("فون", "0300-0000000")
    features = st.text_input("خصوصیات", "3 Bedrooms, Car Porch, Gas")
    if st.button("اشتہار تیار کریں"):
        ad = (
            f"🔥 {prop_type} {purpose} — {location} 🔥\n"
            f"📐 Size: {size}\n💰 Demand: {demand}\n"
            f"✨ Features: {features}\n📞 Contact: {phone}"
        )
        st.code(ad, language="markdown")

# 5. DEAL MATH
elif menu == "5. کمیشن اور بیانہ (Deal Math)":
    st.subheader("💰 کمیشن اور بیانہ کیلکولیٹر")
    price = st.number_input("کل قیمت (PKR)", min_value=0, value=25000000, step=500000)
    c1, c2, c3 = st.columns(3)
    c1.metric("1% کمیشن", f"Rs. {price * 0.01:,.0f}")
    c2.metric("2% کمیشن", f"Rs. {price * 0.02:,.0f}")
    c3.metric("5% ٹوکن", f"Rs. {price * 0.05:,.0f}")

# 6. TOKEN / RENT DOCS
elif menu == "6. بیانہ / کرایہ ڈرافٹ (Docs)":
    st.subheader("📝 فوری بیانہ رسید ڈرافٹ")
    seller = st.text_input("بیچنے والا", "")
    buyer = st.text_input("خریدار", "")
    prop = st.text_input("پراپرٹی", "")
    token = st.text_input("ٹوکن رقم", "Rs. 500,000")
    if st.button("ڈرافٹ بنائیں"):
        st.code(
            f"Date: {date.today()}\nSeller: {seller}\nBuyer: {buyer}\nProperty: {prop}\nToken Received: {token}",
            language="text",
        )

# 7. BULK LEAD IMPORT
elif menu == "7. بلک امپورٹ (Lead Cleanup)":
    st.subheader("🧹 بلک امپورٹ: رف ٹیکسٹ یا Excel / CSV فائل")
    mode = st.radio("طریقہ منتخب کریں:", ["رف ٹیکسٹ سے پراپرٹیز (DB)", "Excel / CSV سے لیڈز (DB)"], horizontal=True)

    if mode == "رف ٹیکسٹ سے پراپرٹیز (DB)":
        raw = st.text_area(
            "فارمیٹ: Type | Purpose | Size | Location | Price_PKR | Contact",
            value="House | For Sale | 5 Marla | G-9/3 | 25000000 | 0300-1112223",
            height=120,
        )
        if st.button("پراپرٹیز DB میں امپورٹ کریں"):
            saved = 0
            for line in raw.strip().splitlines():
                parts = [p.strip() for p in re.split(r"[|,]", line)]
                if len(parts) >= 5:
                    price_num = parse_pkr(parts[4])
                    ok, _ = add_property(
                        {
                            "prop_type": parts[0] or "House",
                            "purpose": parts[1] or "For Sale",
                            "size": parts[2] or "5 Marla",
                            "location": parts[3] or "Islamabad",
                            "price_pkr": price_num,
                            "contact": parts[5] if len(parts) > 5 else "",
                            "features": "",
                        }
                    )
                    if ok:
                        saved += 1
            st.success(f"{saved} پراپرٹیز محفوظ ہو گئیں۔")
    else:
        st.caption("کالم کے نام client_name / Name, phone / Phone, budget_pkr / Budget, preferred_location / Location ہو سکتے ہیں۔")
        uploaded_file = st.file_uploader("فائل اپلوڈ کریں (.xlsx, .xls, .csv)", type=["xlsx", "xls", "csv"])
        if uploaded_file is not None:
            try:
                name_lower = uploaded_file.name.lower()
                if name_lower.endswith(".csv"):
                    df_import = pd.read_csv(uploaded_file)
                else:
                    df_import = pd.read_excel(uploaded_file)
                st.dataframe(df_import.head(10), width="stretch")

                if st.button("لیڈز DB میں امپورٹ کریں"):
                    saved, skipped = 0, 0
                    for _, row in df_import.iterrows():
                        client_name = str(
                            row.get("client_name")
                            or row.get("Name")
                            or row.get("name")
                            or ""
                        ).strip()
                        if not client_name:
                            skipped += 1
                            continue
                        phone = str(row.get("phone") or row.get("Phone") or "").strip()
                        budget_val = parse_pkr(row.get("budget_pkr") or row.get("Budget") or 0)
                        loc_val = str(
                            row.get("preferred_location")
                            or row.get("Location")
                            or row.get("location")
                            or ""
                        ).strip()
                        status_val = str(row.get("status") or row.get("Status") or "New").strip() or "New"
                        notes_val = str(row.get("notes") or row.get("Notes") or "Bulk Imported").strip()

                        ok, _ = add_lead(
                            {
                                "client_name": client_name,
                                "phone": phone,
                                "budget_pkr": budget_val,
                                "preferred_location": loc_val,
                                "status": status_val,
                                "notes": notes_val,
                            }
                        )
                        if ok:
                            saved += 1
                        else:
                            skipped += 1
                    st.success(f"{saved} لیڈز محفوظ ہو گئیں (اسکپ: {skipped})۔")
            except Exception as exc:
                st.error(f"فائل پڑھنے میں مسئلہ آیا: {exc}")