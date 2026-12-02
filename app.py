"""
Z-Nxt Consulting Services - Payslip & Attendance System
========================================================
A small, self-contained Flask app.

Roles:
  - admin    : manages everything (employees, holidays, attendance approval,
               salary calculation, marking "Paid", payslip PDF).
  - employee : only fills their own weekly attendance + views/downloads their payslips.

Rules:
  - Working week is Monday-Friday. Saturday + Sunday = weekly off (paid, not deducted).
  - Company holidays are also paid (not deducted).
  - Approved CL/EL = paid leave.
  - Absent (without leave) + half-day = deducted from pay.
  - per_day = gross / (total days in the month).
"""

import calendar
import csv
import io
import json
import os
import random
import re
import secrets
import shutil
import smtplib
import sqlite3
import string
import sys
from datetime import date, datetime, timedelta
from email.message import EmailMessage

from flask import (Flask, abort, flash, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
# Frozen (PyInstaller .exe) support:
#   - BUNDLE_DIR = read-only bundled files (templates, static) -> sys._MEIPASS
#   - BASE_DIR   = writable folder next to the .exe (DB, payslips, proofs, logo)
# In a normal run both are the same (the project folder).
if getattr(sys, "frozen", False):
    BUNDLE_DIR = sys._MEIPASS
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BUNDLE_DIR = os.path.abspath(os.path.dirname(__file__))
    BASE_DIR = BUNDLE_DIR

INSTANCE_DIR = os.path.abspath(
    os.environ.get("INSTANCE_DIR", os.path.join(BASE_DIR, "instance"))
)
PAYSLIP_DIR = os.path.join(INSTANCE_DIR, "payslips")
PROOF_DIR = os.path.join(INSTANCE_DIR, "payment_proofs")
PHOTO_DIR = os.path.join(INSTANCE_DIR, "photos")
EDU_DOC_DIR = os.path.join(INSTANCE_DIR, "edu_docs")
BACKUP_DIR = os.path.join(INSTANCE_DIR, "backups")
LETTER_DIR = os.path.join(INSTANCE_DIR, "letters")   # generated HR letters (offer/appointment/etc.)
# Auto-backups: how many recent snapshots to keep (older ones auto-pruned).
BACKUP_KEEP = 30
os.makedirs(INSTANCE_DIR, exist_ok=True)
os.makedirs(PAYSLIP_DIR, exist_ok=True)
os.makedirs(PROOF_DIR, exist_ok=True)
os.makedirs(PHOTO_DIR, exist_ok=True)
os.makedirs(EDU_DOC_DIR, exist_ok=True)
os.makedirs(BACKUP_DIR, exist_ok=True)
os.makedirs(LETTER_DIR, exist_ok=True)

app = Flask(
    __name__,
    template_folder=os.path.join(BUNDLE_DIR, "templates"),
    static_folder=os.path.join(BUNDLE_DIR, "static"),
)
# Do not allow a production server to start with the public development key.
APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
_secret_key = os.environ.get("SECRET_KEY", "").strip()
if APP_ENV == "production" and not _secret_key:
    raise RuntimeError("SECRET_KEY must be set when APP_ENV=production.")
app.config["SECRET_KEY"] = _secret_key or "znxt-secret-change-this-in-production"
app.config["SESSION_COOKIE_SECURE"] = APP_ENV == "production"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


@app.template_global()
def csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.before_request
def validate_csrf():
    if request.method in {"GET", "HEAD", "OPTIONS"} or request.endpoint is None:
        return
    expected = session.get("_csrf_token")
    submitted = request.form.get("_csrf_token", "")
    if not expected or not secrets.compare_digest(expected.encode(), submitted.encode()):
        abort(400, description="This form has expired or is invalid. Reload the page and try again.")


# Database: if a DATABASE_URL env var is set (hosted MySQL/Postgres) use it,
# otherwise a local SQLite file (portable/dev). This lets the code run in both places.
_db_url = os.environ.get("DATABASE_URL", "").strip()
if _db_url:
    # MySQL: force the "pymysql" driver (otherwise the default mysqlclient is required).
    if _db_url.startswith("mysql://"):
        _db_url = _db_url.replace("mysql://", "mysql+pymysql://", 1)
    # Use the installed Psycopg 3 driver for PostgreSQL URLs.
    elif _db_url.startswith("postgres://"):
        _db_url = _db_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif _db_url.startswith("postgresql://"):
        _db_url = _db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    app.config["SQLALCHEMY_DATABASE_URI"] = _db_url
    # Hosted DB connections sometimes drop when idle -- pre-ping auto-reconnects a
    # dead connection, and recycle avoids stale ones.
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,
        "pool_recycle": 280,
    }
else:
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(INSTANCE_DIR, "payslip.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

# Company details (change them here)
COMPANY_NAME = "Z-Nxt Consulting Services"
COMPANY_ADDRESS = "India"

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Please log in first."

# Leave allotment PER CYCLE (every 6 months: April and October).
# CL resets each cycle (any unused CL lapses/expires).
# EL carries forward (any unused EL is added to the next cycle).
DEFAULT_CL = 6.0
DEFAULT_EL = 3.0

# Employment types that get NO paid leave. Trainees (on a stipend), interns and
# staff on probation are not entitled to CL/EL until they become regular/confirmed
# employees. Their balances stay 0, so any CL/EL day is treated as unpaid (LOP) —
# matching the trainee offer terms ("no stipend for days not reported").
NO_LEAVE_TYPES = {"trainee", "intern", "probation"}


def is_no_leave_type(emp):
    return (getattr(emp, "employment_type", "") or "").strip().lower() in NO_LEAVE_TYPES


def emp_leave_policy(emp):
    """Per-employee leave grant, resolving the no-leave employment types.
    Returns (cl_per_cycle, el_per_cycle, opening_cl, opening_el). Regular
    employees follow the standard policy (CL resets, EL carries forward);
    trainees/interns/probationers get 0 across the board."""
    if is_no_leave_type(emp):
        return 0.0, 0.0, 0.0, 0.0
    ocl = float(emp.opening_cl if emp.opening_cl is not None else DEFAULT_CL)
    oel = float(emp.opening_el if emp.opening_el is not None else DEFAULT_EL)
    return DEFAULT_CL, DEFAULT_EL, ocl, oel

STATUS_LABELS = {
    "present": "Present",
    "wfh": "Work From Home",
    "half": "Half Day",
    "cl": "Casual Leave (CL)",
    "el": "Earned Leave (EL)",
    "absent": "Absent",
    "overtime": "Overtime (OT)",   # weekend/extra work
}

# These statuses count as a "paid full day" (no deduction)
PAID_FULL = {"present", "wfh"}
# Entering hours only makes sense for these statuses
HOURS_STATUSES = {"present", "wfh", "half", "overtime"}
# On a weekend only these statuses are valid (overtime work)
WEEKEND_STATUSES = {"present", "wfh", "overtime"}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class Employee(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    emp_code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default="employee")  # 'admin' | 'employee'

    photo = db.Column(db.String(255), default="")   # profile photo filename (instance/photos)

    department = db.Column(db.String(80), default="")
    designation = db.Column(db.String(80), default="")
    joining_date = db.Column(db.Date)

    # ---- Personal ----
    father_name = db.Column(db.String(120), default="")
    mother_name = db.Column(db.String(120), default="")
    dob = db.Column(db.Date)
    gender = db.Column(db.String(20), default="")
    marital_status = db.Column(db.String(20), default="")
    blood_group = db.Column(db.String(10), default="")
    personal_phone = db.Column(db.String(20), default="")
    personal_email = db.Column(db.String(120), default="")
    address = db.Column(db.String(255), default="")            # current address
    permanent_address = db.Column(db.String(255), default="")
    emergency_name = db.Column(db.String(120), default="")
    emergency_phone = db.Column(db.String(20), default="")

    # ---- ID proofs / statutory ----
    pan = db.Column(db.String(20), default="")
    aadhaar = db.Column(db.String(20), default="")
    uan = db.Column(db.String(30), default="")                 # PF UAN
    pf_number = db.Column(db.String(40), default="")
    esi_number = db.Column(db.String(40), default="")

    # ---- Employment ----
    employment_type = db.Column(db.String(30), default="")     # Full-time/Intern etc.
    work_location = db.Column(db.String(120), default="")
    reporting_manager = db.Column(db.String(120), default="")

    basic = db.Column(db.Float, default=0.0)
    hra = db.Column(db.Float, default=0.0)
    allowances = db.Column(db.Float, default=0.0)

    bank_name = db.Column(db.String(120), default="")
    bank_account = db.Column(db.String(40), default="")
    ifsc = db.Column(db.String(20), default="")

    # NOTE: cl_balance/el_balance are DERIVED (recomputed from the leave ledger).
    # They always equal the current month's closing balance.
    cl_balance = db.Column(db.Float, default=DEFAULT_CL)
    el_balance = db.Column(db.Float, default=DEFAULT_EL)
    # Leave cycle index (Apr/Oct half-yearly). None = not credited yet.
    last_leave_cycle = db.Column(db.Integer)
    # Opening balances at the FIRST tracked cycle (editable for prior-service credit).
    opening_cl = db.Column(db.Float, default=DEFAULT_CL)
    opening_el = db.Column(db.Float, default=DEFAULT_EL)
    # Date from which paid leave (CL/EL) starts accruing. Usually = joining date.
    # For a trainee/intern/probationer who is LATER confirmed as a regular employee,
    # set this to the confirmation/promotion date so NO leave accrues during training.
    leave_start_date = db.Column(db.Date)

    # Date of leaving the company (last working day). When set, the employee becomes inactive.
    resignation_date = db.Column(db.Date)
    active = db.Column(db.Boolean, default=True)  # DB me 0/1 (SQLite boolean)
    # Must change password on first login (when a temp password was issued)
    must_change_password = db.Column(db.Boolean, default=False)

    attendances = db.relationship("Attendance", backref="employee", lazy=True)
    payslips = db.relationship("Payslip", backref="employee", lazy=True)
    educations = db.relationship(
        "Education", backref="employee", cascade="all, delete-orphan",
        order_by="Education.year_of_passing.desc()")

    @property
    def gross(self):
        return round((self.basic or 0) + (self.hra or 0) + (self.allowances or 0), 2)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)


class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(20), nullable=False)  # present/wfh/half/cl/el/absent
    hours = db.Column(db.Float, default=0.0)           # how many hours worked that day
    note = db.Column(db.String(255), default="")       # work description / task
    approved = db.Column(db.Boolean, default=False)
    filled_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint("employee_id", "date", name="uix_emp_date"),)


class Holiday(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)


class Payslip(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    month = db.Column(db.Integer, nullable=False)
    year = db.Column(db.Integer, nullable=False)

    gross = db.Column(db.Float, default=0.0)
    per_day = db.Column(db.Float, default=0.0)
    present_days = db.Column(db.Float, default=0.0)
    paid_leave_days = db.Column(db.Float, default=0.0)
    weekoff_days = db.Column(db.Float, default=0.0)
    holiday_days = db.Column(db.Float, default=0.0)
    absent_days = db.Column(db.Float, default=0.0)
    half_days = db.Column(db.Float, default=0.0)
    deduction = db.Column(db.Float, default=0.0)
    net = db.Column(db.Float, default=0.0)

    status = db.Column(db.String(20), default="generated")  # generated | paid
    generated_at = db.Column(db.DateTime, default=datetime.utcnow)
    paid_at = db.Column(db.DateTime)
    emailed_at = db.Column(db.DateTime)
    # Payment details (when the admin marks it "Paid")
    payment_ref = db.Column(db.String(60), default="")   # UTR / Transaction reference no.
    payment_mode = db.Column(db.String(20), default="")  # NEFT/IMPS/UPI/Cheque/Cash
    payment_proof = db.Column(db.String(255), default="")  # uploaded screenshot filename
    details_json = db.Column(db.Text, default="{}")

    __table_args__ = (db.UniqueConstraint("employee_id", "month", "year", name="uix_emp_month"),)

    @property
    def details(self):
        try:
            return json.loads(self.details_json or "{}")
        except Exception:
            return {}


class PayrollAdjustment(db.Model):
    """Per-employee, per-month ad-hoc EARNING line item (Bonus, Outstation/Special
    Allowance, Incentive, Arrears, etc.). It is added ON TOP of the base salary and
    appears as a separate earning head on the payslip (company-standard).
    When payroll is generated/recalculated, calculate_payroll picks it up
    automatically, so it persists even after regenerating."""
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    label = db.Column(db.String(60), nullable=False)   # "Bonus", "Outstation Allowance"...
    amount = db.Column(db.Float, default=0.0)           # earning amount (>0)
    taxable = db.Column(db.Boolean, default=True)       # informational for now (no TDS calc)
    note = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    employee = db.relationship("Employee", backref="payroll_adjustments")


class GeneratedLetter(db.Model):
    """A record of an HR letter (offer / appointment / confirmation / experience,
    etc.) generated for an employee. Stores a snapshot of the fields used so the
    exact PDF can always be re-created, plus the saved PDF file name."""
    id = db.Column(db.Integer, primary_key=True)
    # Nullable: candidate / new-hire letters are not linked to an employee record.
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=True)
    recipient_name = db.Column(db.String(160), default="")   # for candidate letters (no employee)
    recipient_email = db.Column(db.String(160), default="")  # email target for candidate letters
    letter_type = db.Column(db.String(40), nullable=False)   # trainee_offer / offer / appointment / confirmation / experience
    title = db.Column(db.String(160), default="")
    data_json = db.Column(db.Text, default="")               # snapshot of fields used to render
    filename = db.Column(db.String(255), default="")         # PDF file name inside LETTER_DIR
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.String(120), default="")
    emailed_at = db.Column(db.DateTime)

    employee = db.relationship("Employee", backref="letters")

    @property
    def display_name(self):
        """Recipient name for the list view (employee name, or candidate name)."""
        if self.employee:
            return self.employee.name
        return self.recipient_name or "(candidate)"


class Setting(db.Model):
    """Simple key-value store for app/company/email settings."""
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text, default="")


class Project(db.Model):
    """A company project / client engagement."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    client = db.Column(db.String(150), default="")
    description = db.Column(db.Text, default="")
    status = db.Column(db.String(20), default="active")   # active | on-hold | completed
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    assignments = db.relationship(
        "EmployeeProject", backref="project", cascade="all, delete-orphan")


class Education(db.Model):
    """An employee's educational qualification (an employee can have many).
    Fields mirror what a consulting company collects for background verification."""
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    degree = db.Column(db.String(120), default="")           # e.g. B.Tech, MCA, 12th
    specialization = db.Column(db.String(120), default="")   # stream / branch
    institution = db.Column(db.String(200), default="")      # college / school
    board_university = db.Column(db.String(150), default="")  # board / university
    start_year = db.Column(db.String(10), default="")        # joined year (e.g. 2017)
    year_of_passing = db.Column(db.String(10), default="")   # passing year (e.g. 2021)
    grade = db.Column(db.String(40), default="")             # % or CGPA
    # ---- Extra (background-verification) details ----
    roll_number = db.Column(db.String(60), default="")       # roll / enrollment / reg. no.
    education_type = db.Column(db.String(30), default="")    # Full-time/Part-time/Distance...
    location = db.Column(db.String(120), default="")         # city / state of institution
    verification_status = db.Column(db.String(20), default="Not Verified")  # BGV status
    document = db.Column(db.String(255), default="")         # uploaded marksheet/certificate


class EmployeeProject(db.Model):
    """Which employee works on which project (many-to-many with extra info)."""
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    role = db.Column(db.String(80), default="")           # role on this project
    from_date = db.Column(db.Date)
    to_date = db.Column(db.Date)
    active = db.Column(db.Boolean, default=True)

    employee = db.relationship("Employee", backref="project_links")


class AuditLog(db.Model):
    """Immutable trail of sensitive actions (who / what / when) for payroll
    accountability and dispute resolution. Append-only; never edited."""
    id = db.Column(db.Integer, primary_key=True)
    at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    actor_id = db.Column(db.Integer)                     # Employee.id (None = system)
    actor_name = db.Column(db.String(120), default="")
    actor_code = db.Column(db.String(30), default="")
    action = db.Column(db.String(50), nullable=False, index=True)  # e.g. 'payslip.paid'
    target_type = db.Column(db.String(40), default="")   # 'employee' | 'payslip' | ...
    target_id = db.Column(db.Integer)
    target_label = db.Column(db.String(160), default="")  # human name/period
    detail = db.Column(db.String(400), default="")        # human-readable summary
    ip = db.Column(db.String(50), default="")


def get_setting(key, default=""):
    s = db.session.get(Setting, key)
    return s.value if s and s.value not in (None, "") else default


def set_setting(key, value):
    s = db.session.get(Setting, key)
    if s is None:
        s = Setting(key=key)
        db.session.add(s)
    s.value = value if value is not None else ""


def logo_file():
    """Return a valid path to the company logo (portable).
    First check the path saved in settings; if it does not exist (the absolute
    path changes when copied to another laptop), look for company_logo.* in
    INSTANCE_DIR. Return '' if nothing is found."""
    stored = get_setting("company_logo", "")
    if stored and os.path.exists(stored):
        return stored
    for ext in ("png", "jpg", "jpeg"):
        p = os.path.join(INSTANCE_DIR, "company_logo." + ext)
        if os.path.exists(p):
            return p
    return ""


def payslip_logo_specific():
    """A logo set separately just for the payslip (if any). Otherwise ''.
    (Distinct from the company logo - this one is only for the payslip PDF.)"""
    stored = get_setting("payslip_logo", "")
    if stored and os.path.exists(stored):
        return stored
    for ext in ("png", "jpg", "jpeg"):
        p = os.path.join(INSTANCE_DIR, "payslip_logo." + ext)
        if os.path.exists(p):
            return p
    return ""


def payslip_logo_file():
    """The logo shown on the payslip PDF. First the payslip-specific logo,
    otherwise falls back to the company logo."""
    return payslip_logo_specific() or logo_file()


def signature_file():
    """Path to the authorised signatory's signature image (if one was uploaded).
    Printed above the name in the letter sign-off. Return '' if nothing is found."""
    stored = get_setting("signature_image", "")
    if stored and os.path.exists(stored):
        return stored
    for ext in ("png", "jpg", "jpeg"):
        p = os.path.join(INSTANCE_DIR, "signature." + ext)
        if os.path.exists(p):
            return p
    return ""


def employee_photo_path(emp):
    """Return the path to the employee's profile photo (if it exists), otherwise ''."""
    if not emp:
        return ""
    fn = getattr(emp, "photo", "") or ""
    if fn:
        p = os.path.join(PHOTO_DIR, fn)
        if os.path.exists(p):
            return p
    return ""


# ---------------------------------------------------------------------------
# Database backups (reliability / disaster-recovery)
# ---------------------------------------------------------------------------
# Auto snapshot of the SQLite DB into instance/backups so payroll data can always
# be recovered. Runs once on startup, again before risky bulk operations (payroll
# generate), and on demand from Settings. Old snapshots are auto-pruned.
def _live_db_path():
    return os.path.join(INSTANCE_DIR, "payslip.db")


def create_backup(reason="manual"):
    """Consistent snapshot of the live DB into BACKUP_DIR using SQLite's online
    backup API (safe even while the app is running). Returns the backup path,
    or None if the DB file does not exist yet / backup failed."""
    src = _live_db_path()
    if not os.path.exists(src):
        return None
    safe_reason = "".join(c for c in reason if c.isalnum() or c in "-_") or "manual"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(BACKUP_DIR, f"payslip_{safe_reason}_{ts}.db")
    try:
        source = sqlite3.connect(src)
        try:
            target = sqlite3.connect(dest)
            try:
                with target:
                    source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
    except Exception:
        try:
            shutil.copy2(src, dest)   # fallback: plain file copy
        except Exception:
            return None
    prune_backups()
    return dest


def list_backups():
    """Recent backups, newest first: [{name, size_kb, when}]."""
    out = []
    if os.path.isdir(BACKUP_DIR):
        for fn in os.listdir(BACKUP_DIR):
            if not fn.endswith(".db"):
                continue
            p = os.path.join(BACKUP_DIR, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"name": fn,
                        "size_kb": round(st.st_size / 1024, 1),
                        "when": datetime.fromtimestamp(st.st_mtime)})
    out.sort(key=lambda x: x["when"], reverse=True)
    return out


def prune_backups(keep=BACKUP_KEEP):
    """Keep only the newest `keep` snapshots; delete the rest."""
    for b in list_backups()[keep:]:
        try:
            os.remove(os.path.join(BACKUP_DIR, b["name"]))
        except OSError:
            pass


def auto_daily_backup():
    """One automatic backup per day (called on startup). Skips if today's startup
    snapshot already exists, so restarts don't spam the folder."""
    today = date.today()
    for b in list_backups():
        if b["name"].startswith("payslip_startup") and b["when"].date() == today:
            return None
    return create_backup("startup")


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(Employee, int(user_id))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def admin_required():
    if not current_user.is_authenticated or current_user.role != "admin":
        abort(403)


def log_action(action, target_type="", target_id=None, target_label="", detail=""):
    """Append a row to the audit trail (who/what/when). Best-effort: it commits on
    its own and swallows errors so a logging failure can never break the primary
    operation. Call it AFTER the main change has been committed."""
    try:
        actor_id = actor_name = actor_code = None
        if getattr(current_user, "is_authenticated", False):
            actor_id = current_user.id
            actor_name = current_user.name
            actor_code = current_user.emp_code
        try:
            ip = (request.headers.get("X-Forwarded-For", request.remote_addr) or "")
        except Exception:
            ip = ""
        db.session.add(AuditLog(
            action=action, target_type=target_type or "", target_id=target_id,
            target_label=(target_label or "")[:160], detail=(detail or "")[:400],
            ip=ip[:50], actor_id=actor_id, actor_name=actor_name or "",
            actor_code=actor_code or ""))
        db.session.commit()
    except Exception:
        db.session.rollback()


def week_dates(any_date, n=5):
    """The dates of that week. n=5 -> Mon-Fri, n=7 -> Mon-Sun (weekend allowed)."""
    monday = any_date - timedelta(days=any_date.weekday())
    return [monday + timedelta(days=i) for i in range(n)]


# ---------------------------------------------------------------------------
# Leave cycle (half-yearly: April & October)
# ---------------------------------------------------------------------------
def cycle_index(d):
    """Date -> cycle index. Apr-Sep = first half (index even), Oct-Mar = second half.
    The index lets us compute the difference between cycles."""
    y, m = d.year, d.month
    if 4 <= m <= 9:       # April - September  (Apr cycle of year y)
        return y * 2
    elif m >= 10:         # October - December (Oct cycle of year y)
        return y * 2 + 1
    else:                 # January - March    (Oct cycle of previous year)
        return (y - 1) * 2 + 1


def cycle_start_date(idx):
    """Cycle index -> its start date (1 April or 1 October)."""
    y = idx // 2
    return date(y, 4, 1) if idx % 2 == 0 else date(y, 10, 1)


def months_worked_in_cycle(join_date, cyc):
    """If the employee joined mid-cycle, how many months they worked in that
    cycle (1..6). Joining on the cycle start month = the full 6 months."""
    cs = cycle_start_date(cyc)
    pos = (join_date.year - cs.year) * 12 + (join_date.month - cs.month)
    pos = max(0, min(5, pos))   # 0 = joined in the cycle's first month, 5 = last month
    return 6 - pos


def leave_summary(emp, today=None):
    """How much leave the employee has taken in the current cycle + how much is left."""
    if today is None:
        today = date.today()
    idx = cycle_index(today)
    start = cycle_start_date(idx)
    rows = Attendance.query.filter(
        Attendance.employee_id == emp.id,
        Attendance.approved.is_(True),
        Attendance.date >= start,
    ).all()
    cl_taken = sum(1 for a in rows if a.status == "cl")
    el_taken = sum(1 for a in rows if a.status == "el")
    half = sum(1 for a in rows if a.status == "half")
    absent = sum(1 for a in rows if a.status == "absent")
    return {
        "cycle": cycle_label(idx),
        "cl_balance": round(emp.cl_balance or 0, 1),
        "el_balance": round(emp.el_balance or 0, 1),
        "cl_taken": cl_taken,
        "el_taken": el_taken,
        "paid_leave_taken": cl_taken + el_taken,   # CL + EL = paid leave
        "half_days": half,
        "lop_days": absent + 0.5 * half,           # unpaid (absent + aadha half)
    }


def cycle_label(idx):
    """Index -> readable label like 'Apr 2026 - Sep 2026'."""
    y = idx // 2
    if idx % 2 == 0:
        return f"Apr {y} - Sep {y}"
    return f"Oct {y} - Mar {y + 1}"


# ---------------------------------------------------------------------------
# Deterministic leave engine (single source of truth)
#
# Policy:
#   - Half-yearly cycle: Apr-Sep and Oct-Mar.
#   - Each new cycle: CL resets to DEFAULT_CL (unused CL lapses),
#     EL += DEFAULT_EL (carries forward / accumulates).
#   - Opening balances (opening_cl/opening_el) apply at the employee's FIRST
#     tracked cycle; editable to credit prior service.
#   - Leaves (approved CL/EL attendance) reduce the balance chronologically.
#     Anything taken beyond the available balance is treated as LOP (absent).
#
# cl_balance / el_balance are DERIVED = current month's closing balance.
# ---------------------------------------------------------------------------
def _leave_start_date(emp):
    """Date from which paid-leave (CL/EL) accrual begins for this employee.

    Priority:
      1. Explicit ``leave_start_date`` — used when a trainee/intern is LATER
         confirmed as a regular employee. Leave then starts from the confirmation
         month, NOT the original (unpaid-leave) training joining date.
      2. First attendance record (original behaviour — tracking begins where the
         timesheet data starts; prior service is credited via Opening CL/EL).
      3. Joining date.
      4. Today."""
    lsd = getattr(emp, "leave_start_date", None)
    if lsd:
        return lsd
    first = (Attendance.query.filter_by(employee_id=emp.id)
             .order_by(Attendance.date.asc()).first())
    if first:
        return first.date
    if emp.joining_date:
        return emp.joining_date
    return date.today()


def _month_leave_rows(emp_id, y, m):
    dim = calendar.monthrange(y, m)[1]
    return (Attendance.query.filter(
        Attendance.employee_id == emp_id,
        Attendance.approved.is_(True),
        Attendance.date >= date(y, m, 1),
        Attendance.date <= date(y, m, dim))
        .order_by(Attendance.date.asc()).all())


def build_leave_ledger(emp, upto=None, normalize=False):
    """Month-by-month CL/EL ledger from tracking start to `upto` (inclusive).
    Returns a list of dicts with opening/closing balances, credits and taken.
    If normalize=True, any approved CL/EL beyond the available balance is
    converted to 'absent' (LOP) in-place (caller must commit)."""
    today = date.today()
    d0 = _leave_start_date(emp)
    start = (d0.year, d0.month)
    if upto is None:
        upto = (today.year, today.month)
    # Ex-employees: stop accruing after their last working month.
    if not emp.active and emp.resignation_date:
        rmonth = (emp.resignation_date.year, emp.resignation_date.month)
        if rmonth < upto:
            upto = rmonth
    if start > upto:
        return []

    # Per-employee grant (trainees/interns/probation => 0 leave everywhere).
    dcl, del_, ocl, oel = emp_leave_policy(emp)
    cl = ocl
    el = oel
    rows = []
    prev_cycle = None
    y, m = start
    while (y, m) <= upto:
        cyc = cycle_index(date(y, m, 1))
        cl_credit = el_credit = 0.0
        if prev_cycle is None:
            # First tracked cycle. If leave accrual starts mid-way through THIS cycle
            # (fresh joiner, or a trainee who became regular in this cycle), pro-rate it:
            # CL/EL proportional to the months remaining (1 CL + 0.5 EL per month).
            # Otherwise (prior service / tracking started later) the opening balances
            # are treated as the first-cycle grant. ref = confirmation date (if set) else joining.
            ref = emp.leave_start_date or emp.joining_date
            if ref and cycle_index(ref) == cyc:
                months = months_worked_in_cycle(ref, cyc)
                cl = round(dcl * months / 6.0, 1)
                el = round(del_ * months / 6.0, 1)
        elif cyc > prev_cycle:
            missed = cyc - prev_cycle
            cl_credit = dcl
            el_credit = del_ * missed
            cl = dcl                    # CL resets (unused lapses)
            el = el + el_credit          # EL carries forward + accrues
        open_cl, open_el = cl, el

        month_rows = _month_leave_rows(emp.id, y, m)
        cl_rows = [a for a in month_rows if a.status == "cl"]
        el_rows = [a for a in month_rows if a.status == "el"]
        allow_cl = int(round(cl))
        allow_el = int(round(el))
        if normalize:
            for a in cl_rows[allow_cl:]:
                a.status, a.hours = "absent", 0.0
            for a in el_rows[allow_el:]:
                a.status, a.hours = "absent", 0.0
        take_cl = min(len(cl_rows), allow_cl)
        take_el = min(len(el_rows), allow_el)
        cl -= take_cl
        el -= take_el
        rows.append(dict(
            year=y, month=m, cycle=cyc, cycle_label=cycle_label(cyc),
            open_cl=round(open_cl, 1), cl_credit=cl_credit,
            cl_taken=take_cl, close_cl=round(cl, 1),
            open_el=round(open_el, 1), el_credit=el_credit,
            el_taken=take_el, close_el=round(el, 1)))
        prev_cycle = cyc
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return rows


def month_leave_state(emp, year, month):
    """Opening/closing CL & EL for a specific month (used in payslip snapshot)."""
    rows = build_leave_ledger(emp, upto=(year, month))
    for r in rows:
        if r["year"] == year and r["month"] == month:
            return r
    cyc = cycle_index(date(year, month, 1))
    return dict(year=year, month=month, cycle=cyc, cycle_label=cycle_label(cyc),
                open_cl=0, cl_credit=0, cl_taken=0, close_cl=0,
                open_el=0, el_credit=0, el_taken=0, close_el=0)


def recompute_leave_balances(emp, commit=False, normalize=True):
    """Set live cl_balance/el_balance from the deterministic ledger."""
    rows = build_leave_ledger(emp, normalize=normalize)
    if rows:
        last = rows[-1]
        emp.cl_balance = last["close_cl"]
        emp.el_balance = last["close_el"]
        emp.last_leave_cycle = last["cycle"]
    else:
        _, _, ocl, oel = emp_leave_policy(emp)
        emp.cl_balance = ocl
        emp.el_balance = oel
        emp.last_leave_cycle = cycle_index(date.today())
    if commit:
        db.session.commit()


def run_leave_cycles_for_all():
    """Recompute leave balances for ALL employees deterministically.
    Idempotent & safe (replaces the old mutable accrual). Returns #changed."""
    changed = 0
    for emp in Employee.query.filter_by(role="employee").all():
        before = (emp.cl_balance, emp.el_balance)
        recompute_leave_balances(emp, normalize=True)
        if (round(emp.cl_balance or 0, 2), round(emp.el_balance or 0, 2)) != \
           (round(before[0] or 0, 2), round(before[1] or 0, 2)):
            changed += 1
    db.session.commit()
    return changed


def deactivate_resigned_employees(today=None):
    """Auto-deactivate employees whose resignation/last-working date has passed.
    Returns how many were deactivated."""
    if today is None:
        today = date.today()
    n = 0
    for emp in Employee.query.filter_by(role="employee", active=True).all():
        if emp.resignation_date and emp.resignation_date <= today:
            emp.active = False
            n += 1
    if n:
        db.session.commit()
    return n


def holiday_map(year, month):
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    rows = Holiday.query.filter(Holiday.date >= start, Holiday.date <= end).all()
    return {h.date: h.name for h in rows}


# ---------------------------------------------------------------------------
# Payslip snapshot helpers
# ---------------------------------------------------------------------------
# A payslip freezes a "snapshot" of the employee + company at generation time,
# so a later change (e.g. new bank details or a salary revision) does not silently
# rewrite already-issued payslips. Earnings/deductions/net stay frozen forever.
# Identity-type fields (name, bank, PAN, UAN, address, department, designation,
# and company details) can be re-synced on demand from the current profile.

# Static identity fields that are safe to re-sync onto existing payslips
# (these are attributes, not period-specific amounts).
SNAPSHOT_STATIC_FIELDS = (
    "name", "emp_code", "email", "department", "designation",
    "pan", "uan", "address", "bank_name", "bank_account", "ifsc", "joining_date",
)


def emp_static_snapshot(emp):
    """Current identity/bank/statutory details of an employee (no salary)."""
    return {
        "name": emp.name,
        "emp_code": emp.emp_code,
        "email": emp.email,
        "department": emp.department or "",
        "designation": emp.designation or "",
        "employment_type": emp.employment_type or "",
        "pan": emp.pan or "",
        "uan": emp.uan or "",
        "address": emp.address or "",
        "bank_name": emp.bank_name or "",
        "bank_account": emp.bank_account or "",
        "ifsc": emp.ifsc or "",
        "joining_date": emp.joining_date.isoformat() if emp.joining_date else "",
    }


def company_snapshot():
    """Current company identity details."""
    return {
        "name": COMPANY_NAME,
        "address": get_setting("company_address", COMPANY_ADDRESS),
        "pan": get_setting("company_pan", ""),
        "gstin": get_setting("company_gstin", ""),
    }


def sync_payslip_details(ps, emp=None, include_company=True, include_leave=True):
    """Re-sync identity/bank/statutory (and optionally company + leave balance)
    details onto one payslip's frozen snapshot. Salary and all computed money
    amounts are left untouched so historical net pay never changes.

    Leave balances are informational (they do not affect net pay), so they are
    recomputed from the deterministic leave ledger to stay consistent with the
    current accrual rules (e.g. pro-rata for mid-cycle joiners)."""
    emp = emp or ps.employee
    if emp is None:
        return False
    try:
        d = json.loads(ps.details_json) if ps.details_json else {}
    except (ValueError, TypeError):
        d = {}
    snap = d.get("snapshot") or {}
    snap.update(emp_static_snapshot(emp))
    d["snapshot"] = snap
    if include_company:
        d["company"] = company_snapshot()
    if include_leave:
        d["leave"] = month_leave_state(emp, ps.year, ps.month)
    ps.details_json = json.dumps(d)
    return True


def sync_employee_payslips(emp, include_company=True, include_leave=True):
    """Sync identity (and leave) details onto every existing payslip of an
    employee. Returns the number of payslips updated."""
    count = 0
    for ps in Payslip.query.filter_by(employee_id=emp.id).all():
        if sync_payslip_details(ps, emp, include_company=include_company,
                                include_leave=include_leave):
            count += 1
    return count


def split_salary_components(base_gross, emp):
    """Split a base gross into (basic, hra, allowances) using the employee's
    CURRENT salary structure (the Basic : HRA : Allowances ratio entered on the
    employee profile). The three parts ALWAYS add up exactly to base_gross:
    Allowances takes the remainder so there is no rounding drift.

    For a month whose gross equals the employee's current gross, this returns the
    exact entered Basic / HRA / Allowances. For a month with a different gross
    (e.g. a past month before a raise), the same ratio is scaled to that month's
    gross. If no structure is set, everything goes into Basic."""
    base_gross = round(float(base_gross or 0), 2)
    b = float(emp.basic or 0)
    h = float(emp.hra or 0)
    a = float(emp.allowances or 0)
    total = b + h + a
    if total <= 0:
        return base_gross, 0.0, 0.0
    basic = round(base_gross * b / total, 2)
    hra = round(base_gross * h / total, 2)
    allowances = round(base_gross - basic - hra, 2)   # remainder -> exact sum
    return basic, hra, allowances


def resync_payslip_breakup(emp, include_paid=True):
    """Rewrite the Basic / HRA / Allowances shown on the employee's payslips so
    they match the employee's CURRENT salary structure, scaled to each payslip's
    own base gross (gross minus any extra earnings). The stored gross, deduction
    and net pay are left completely unchanged - only the earnings breakdown is
    re-expressed. Returns the number of payslips updated."""
    count = 0
    for ps in Payslip.query.filter_by(employee_id=emp.id).all():
        if ps.status == "paid" and not include_paid:
            continue
        try:
            d = json.loads(ps.details_json) if ps.details_json else {}
        except (ValueError, TypeError):
            d = {}
        snap = d.get("snapshot")
        if not snap:
            continue
        extras = snap.get("extra_earnings") or []
        extra_total = sum(round(float(x.get("amount") or 0), 2) for x in extras)
        base_gross = round((ps.gross or 0) - extra_total, 2)
        basic, hra, allowances = split_salary_components(base_gross, emp)
        if (snap.get("basic") != basic or snap.get("hra") != hra
                or snap.get("allowances") != allowances):
            snap["basic"] = basic
            snap["hra"] = hra
            snap["allowances"] = allowances
            d["snapshot"] = snap
            ps.details_json = json.dumps(d)
            count += 1
    return count


def get_extra_earnings(emp_id, year, month):
    """Fetch all ad-hoc earning line items (Bonus/Allowance) for that employee and
    month from the PayrollAdjustment table -> in the format calculate_payroll expects."""
    rows = (PayrollAdjustment.query
            .filter_by(employee_id=emp_id, year=year, month=month)
            .order_by(PayrollAdjustment.id).all())
    return [{"label": r.label, "amount": r.amount or 0} for r in rows]


def calculate_payroll(emp, year, month, extra_earnings=None):
    """Compute one employee's salary breakdown for one month.
    Only APPROVED attendance is counted. A working day with no record = absent (LOP).

    extra_earnings: this month's special/one-time earning line items
    (e.g. Outstation Allowance). These are added ON TOP of the base salary and are
    NOT subject to LOP proration/deduction — they show as a separate earning head
    like a company-standard payslip. Format: [{"label": str, "amount": float}, ...].
    If None (default) they are auto-loaded from the PayrollAdjustment table — so any
    bonus/allowance entered by the admin persists when payroll is
    generated/recalculated. Pass an explicit list (even empty) to use that instead."""
    # base_gross = regular monthly salary (Basic+HRA+Allowances); the per-day rate
    # and LOP deduction apply to this. Extra earnings are added afterwards.
    if extra_earnings is None:
        extra_earnings = get_extra_earnings(emp.id, year, month)
    base_gross = emp.gross
    extras = [
        {"label": str(x.get("label", "")).strip() or "Special Allowance",
         "amount": round(float(x.get("amount") or 0), 2)}
        for x in (extra_earnings or [])
        if round(float(x.get("amount") or 0), 2) != 0
    ]
    extra_total = round(sum(x["amount"] for x in extras), 2)
    dim = calendar.monthrange(year, month)[1]
    per_day = base_gross / dim if dim else 0.0

    holidays = holiday_map(year, month)

    # approved attendance for that month (status + hours)
    start = date(year, month, 1)
    end = date(year, month, dim)
    recs = {
        a.date: a
        for a in Attendance.query.filter(
            Attendance.employee_id == emp.id,
            Attendance.approved.is_(True),
            Attendance.date >= start,
            Attendance.date <= end,
        ).all()
    }

    # Setting: if a working day is not marked, how should it be treated?
    #   "1" (default) -> Present (paid)   |   "0" -> Absent (LOP, deducted)
    unmarked_present = get_setting("unmarked_present", "1") == "1"
    allow_weekend = get_setting("allow_weekend", "0") == "1"

    counts = dict(present=0, wfh=0, half=0, cl=0, el=0, absent=0, weekoff=0,
                  holiday=0, not_marked=0, overtime=0)
    total_hours = 0.0
    day_rows = []
    for d in range(1, dim + 1):
        cur = date(year, month, d)
        wd = cur.weekday()  # Mon=0 ... Sat=5, Sun=6
        if wd >= 5:
            # Weekend: normally weekly-off. If overtime is allowed and there is an
            # approved worked entry that day, treat it as overtime (hours will count).
            rec = recs.get(cur)
            if allow_weekend and rec and rec.status in WEEKEND_STATUSES:
                kind = "overtime"
                counts["overtime"] += 1
                total_hours += rec.hours or 0
            else:
                kind = "weekoff"
                counts["weekoff"] += 1
        elif cur in holidays:
            kind = "holiday"
            counts["holiday"] += 1
        else:
            rec = recs.get(cur)
            if rec is None:
                if unmarked_present:
                    kind = "present"          # not marked -> present (paid)
                    counts["present"] += 1
                else:
                    kind = "not_marked"       # not marked -> LOP (deduct)
                    counts["not_marked"] += 1
            else:
                kind = rec.status
                counts[rec.status] = counts.get(rec.status, 0) + 1
                total_hours += rec.hours or 0
        day_rows.append({"date": cur.isoformat(), "kind": kind})

    # Leave balances (opening/closing CL & EL) for this month -> frozen in snapshot
    leave_state = month_leave_state(emp, year, month)

    # Paid leave is CAPPED at the actual entitlement/balance for the month, taken
    # from the deterministic ledger. Trainees/interns have 0 entitlement, and any
    # CL/EL beyond the available balance is UNPAID (LOP) - so it is deducted like an
    # absence. This makes the payslip correct on its own, regardless of whether the
    # attendance-normalization pass has run yet (defence in depth).
    paid_cl = min(counts["cl"], int(round(leave_state.get("cl_taken", 0) or 0)))
    paid_el = min(counts["el"], int(round(leave_state.get("el_taken", 0) or 0)))
    excess_leave = (counts["cl"] - paid_cl) + (counts["el"] - paid_el)
    paid_leave = paid_cl + paid_el
    unpaid_full = counts["absent"] + counts["not_marked"] + excess_leave
    deduction = round(per_day * (unpaid_full + 0.5 * counts["half"]), 2)
    # Gross earnings = base salary + extra earnings (extras are not affected by LOP)
    gross = round(base_gross + extra_total, 2)
    net = round(base_gross - deduction + extra_total, 2)

    # ---- SNAPSHOT: employee + company details freeze at generation time ----
    # (So that a later salary/address change keeps old payslips correct.)
    snapshot = dict(
        emp_static_snapshot(emp),
        basic=round(emp.basic or 0, 2),
        hra=round(emp.hra or 0, 2),
        allowances=round(emp.allowances or 0, 2),
        extra_earnings=extras,
    )
    company = company_snapshot()

    return {
        "gross": round(gross, 2),
        "per_day": round(per_day, 2),
        "days_in_month": dim,
        "present_days": counts["present"] + counts["wfh"],
        "wfh_days": counts["wfh"],
        "paid_leave_days": paid_leave,
        "cl_days": counts["cl"],
        "el_days": counts["el"],
        "weekoff_days": counts["weekoff"],
        "holiday_days": counts["holiday"],
        "absent_days": unpaid_full,
        "half_days": counts["half"],
        "overtime_days": counts["overtime"],
        "not_marked": counts["not_marked"],
        "total_hours": round(total_hours, 1),
        "deduction": deduction,
        "net": net,
        "day_rows": day_rows,
        "leave": leave_state,
        "snapshot": snapshot,
        "company": company,
    }


def money(v):
    return "{:,.2f}".format(float(v or 0))


def _two_digits_words(n):
    ones = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight",
            "Nine", "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen",
            "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy",
            "Eighty", "Ninety"]
    if n < 20:
        return ones[n]
    return (tens[n // 10] + (" " + ones[n % 10] if n % 10 else "")).strip()


def _three_digits_words(n):
    out = ""
    if n >= 100:
        out += _two_digits_words(n // 100) + " Hundred"
        n %= 100
        if n:
            out += " "
    if n:
        out += _two_digits_words(n)
    return out


def rupees_in_words(amount):
    """Indian numbering system (Crore/Lakh/Thousand) -> words for Rupees."""
    amount = round(float(amount or 0), 2)
    rupees = int(amount)
    paise = int(round((amount - rupees) * 100))
    if rupees == 0:
        words = "Zero"
    else:
        crore = rupees // 10000000
        rupees %= 10000000
        lakh = rupees // 100000
        rupees %= 100000
        thousand = rupees // 1000
        rupees %= 1000
        parts = []
        if crore:
            parts.append(_three_digits_words(crore) + " Crore")
        if lakh:
            parts.append(_two_digits_words(lakh) + " Lakh")
        if thousand:
            parts.append(_two_digits_words(thousand) + " Thousand")
        if rupees:
            parts.append(_three_digits_words(rupees))
        words = " ".join(parts)
    result = "Rupees " + words
    if paise:
        result += " and " + _two_digits_words(paise) + " Paise"
    return result + " Only"


def ps_context(ps):
    """Snapshot + company + computed data for rendering a payslip.
    For older payslips (without a snapshot), fall back to the live employee."""
    d = ps.details
    snap = d.get("snapshot")
    if not snap:
        e = ps.employee
        snap = {
            "name": e.name, "emp_code": e.emp_code, "email": e.email,
            "department": e.department or "", "designation": e.designation or "",
            "pan": getattr(e, "pan", "") or "", "uan": getattr(e, "uan", "") or "",
            "address": getattr(e, "address", "") or "",
            "bank_name": getattr(e, "bank_name", "") or "",
            "bank_account": e.bank_account or "", "ifsc": e.ifsc or "",
            "joining_date": e.joining_date.isoformat() if e.joining_date else "",
            "basic": e.basic or 0, "hra": e.hra or 0, "allowances": e.allowances or 0,
        }
    company = d.get("company") or {
        "name": COMPANY_NAME,
        "address": get_setting("company_address", COMPANY_ADDRESS),
        "pan": get_setting("company_pan", ""),
        "gstin": get_setting("company_gstin", ""),
    }
    # Always keep the earnings breakup (Basic/HRA/Allowances + extra earnings)
    # consistent with the stored gross. If a legacy/missing snapshot has a
    # mismatch, consolidate it.
    extras = snap.get("extra_earnings") or []
    extra_total = sum(round(float(x.get("amount") or 0), 2) for x in extras)
    breakup = (snap.get("basic") or 0) + (snap.get("hra") or 0) + \
        (snap.get("allowances") or 0) + extra_total
    if round(breakup, 2) != round(ps.gross or 0, 2):
        snap = dict(snap)
        snap["basic"] = round((ps.gross or 0) - extra_total, 2)
        snap["hra"] = 0
        snap["allowances"] = 0
    return snap, company, d


def send_payslip_email(ps):
    """Email the payslip PDF to the employee. Returns (ok, message)."""
    snap, company, d = ps_context(ps)
    # Email is a DELIVERY address -> always use the employee's CURRENT email
    # (not the old email from the historical snapshot). Salary/amounts still come from history.
    emp = db.session.get(Employee, ps.employee_id)
    to_email = (emp.email if emp and emp.email else snap.get("email"))
    host = get_setting("smtp_host", "smtp.gmail.com")
    port = int(get_setting("smtp_port", "587") or 587)
    sender = get_setting("sender_email", "")
    password = get_setting("sender_password", "")
    sender_name = get_setting("sender_name", COMPANY_NAME)

    if not sender or not password:
        return False, "Email settings incomplete. Go to Settings and add sender email + app password."
    if not to_email:
        return False, "Employee has no email address."

    pdf_path = generate_pdf(ps)
    period = f"{calendar.month_name[ps.month]} {ps.year}"

    msg = EmailMessage()
    msg["Subject"] = f"Payslip - {period} - {company.get('name', COMPANY_NAME)}"
    msg["From"] = f"{sender_name} <{sender}>"
    msg["To"] = to_email
    msg.set_content(
        f"Dear {snap.get('name')},\n\n"
        f"Please find attached your payslip for {period}.\n"
        f"Net Pay: INR {money(ps.net)}\n\n"
        f"Regards,\n{company.get('name', COMPANY_NAME)}"
    )
    with open(pdf_path, "rb") as fh:
        msg.add_attachment(fh.read(), maintype="application", subtype="pdf",
                           filename=os.path.basename(pdf_path))

    try:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls()
            server.login(sender, password)
            server.send_message(msg)
    except Exception as e:
        return False, f"Email failed: {e}"

    ps.emailed_at = datetime.utcnow()
    db.session.commit()
    return True, f"Payslip emailed to {to_email}."


app.jinja_env.filters["money"] = money
app.jinja_env.globals["COMPANY_NAME"] = COMPANY_NAME
app.jinja_env.globals["STATUS_LABELS"] = STATUS_LABELS
app.jinja_env.globals["HOURS_STATUSES"] = HOURS_STATUSES
app.jinja_env.globals["WEEKEND_STATUSES"] = WEEKEND_STATUSES
app.jinja_env.globals["month_name"] = lambda m: calendar.month_name[m]

# Project status options (value -> label, Bootstrap badge class)
PROJECT_STATUSES = [
    ("not-started", "Not Started", "bg-info text-dark"),
    ("active", "Active", "bg-success"),
    ("on-hold", "On Hold", "bg-warning text-dark"),
    ("maintenance", "Maintenance", "bg-primary"),
    ("completed", "Completed", "bg-secondary"),
    ("cancelled", "Cancelled", "bg-dark"),
]
PROJECT_STATUS_MAP = {v: (label, cls) for v, label, cls in PROJECT_STATUSES}
app.jinja_env.globals["PROJECT_STATUSES"] = PROJECT_STATUSES
app.jinja_env.globals["PROJECT_STATUS_MAP"] = PROJECT_STATUS_MAP


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    if current_user.is_authenticated:
        if current_user.role == "admin":
            return redirect(url_for("admin_dashboard"))
        return redirect(url_for("my_attendance"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        # Login is allowed with EITHER Employee Code OR Email
        login_id = request.form.get("login_id", "").strip()
        pw = request.form.get("password", "")
        # First match by Employee Code (case-insensitive), then by email
        user = Employee.query.filter(
            db.func.upper(Employee.emp_code) == login_id.upper()
        ).first()
        if user is None:
            user = Employee.query.filter_by(email=login_id.lower()).first()
        if user and user.active and user.check_password(pw):
            session.pop("_csrf_token", None)
            login_user(user)
            log_action("auth.login", "employee", user.id, user.name, "Logged in")
            return redirect(url_for("index"))
        if user and not user.active:
            flash("This account is inactive. Please contact the admin.", "warning")
        else:
            flash("Invalid Employee Code / Email or password.", "danger")
    return render_template("login.html", has_logo=bool(logo_file()))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """On forgotten password: provide Employee Code/Email -> a temporary password
    is generated and sent to the registered email."""
    if request.method == "POST":
        login_id = request.form.get("login_id", "").strip()
        user = Employee.query.filter(
            db.func.upper(Employee.emp_code) == login_id.upper()
        ).first()
        if user is None:
            user = Employee.query.filter_by(email=login_id.lower()).first()
        if not user:
            flash("No account found with that Employee Code or Email.", "danger")
            return render_template("forgot_password.html")
        if not user.active:
            flash("This account is inactive. Please contact the admin.", "warning")
            return render_template("forgot_password.html")
        temp = generate_reset_password(user)
        user.set_password(temp)
        user.must_change_password = True
        db.session.commit()
        ok, msg = send_reset_email(user, temp)
        if ok:
            flash("A temporary password has been emailed to your registered email address. "
                  "Log in with it and set a new password.", "success")
            return redirect(url_for("login"))
        flash(f"Could not send the reset email ({msg}) Please contact the admin.", "warning")
    return render_template("forgot_password.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    log_action("auth.logout", "employee", current_user.id, current_user.name, "Logged out")
    logout_user()
    session.pop("_csrf_token", None)
    return redirect(url_for("login"))


@app.before_request
def _enforce_password_change():
    """If the user was given a temp password, force a password change first."""
    if not current_user.is_authenticated:
        return
    if not getattr(current_user, "must_change_password", False):
        return
    allowed = {"change_password", "logout", "static", "company_logo"}
    if (request.endpoint or "") in allowed:
        return
    return redirect(url_for("change_password"))


@app.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    forced = bool(getattr(current_user, "must_change_password", False))
    if request.method == "POST":
        cur = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        conf = request.form.get("confirm_password", "")
        ok, perr = validate_password(new)
        if not current_user.check_password(cur):
            flash("Current password is incorrect.", "danger")
        elif new != conf:
            flash("New password and confirmation do not match.", "danger")
        elif new == cur:
            flash("New password must be different from the current one.", "warning")
        elif not ok:
            flash(perr, "danger")
        else:
            current_user.set_password(new)
            current_user.must_change_password = False
            db.session.commit()
            log_action("auth.password_change", "employee", current_user.id,
                       current_user.name, "Changed own password")
            flash("Password updated successfully.", "success")
            return redirect(url_for("index"))
    return render_template("change_password.html", forced=forced)


# ---------------------------------------------------------------------------
# Admin routes
# ---------------------------------------------------------------------------
@app.route("/admin")
@login_required
def admin_dashboard():
    admin_required()
    # Keep leave balances in sync with the deterministic ledger (auto)
    run_leave_cycles_for_all()
    # Auto-deactivate anyone whose resignation date has arrived
    deactivated = deactivate_resigned_employees()
    if deactivated:
        flash(f"{deactivated} employee(s) auto-inactive (resignation date reached).", "info")
    emp_count = Employee.query.filter_by(role="employee", active=True).count()
    pending = Attendance.query.filter_by(approved=False).count()
    today = date.today()
    unpaid = Payslip.query.filter_by(
        status="generated", year=today.year, month=today.month
    ).count()
    return render_template("admin_dashboard.html", emp_count=emp_count,
                           pending=pending, unpaid=unpaid, today=today,
                           cycle=cycle_label(cycle_index(today)))


@app.route("/admin/employees")
@login_required
def employees():
    admin_required()
    emps = Employee.query.order_by(Employee.role.desc(), Employee.name).all()
    return render_template("employees.html", employees=emps)


@app.route("/admin/activity")
@login_required
def activity_log():
    """Immutable trail of sensitive actions (who/what/when), with filters."""
    admin_required()
    q = AuditLog.query
    f_action = request.args.get("action", "").strip()
    f_actor = request.args.get("actor", "").strip()
    f_q = request.args.get("q", "").strip()
    if f_action:
        q = q.filter(AuditLog.action == f_action)
    if f_actor:
        like = f"%{f_actor}%"
        q = q.filter(db.or_(AuditLog.actor_name.ilike(like),
                            AuditLog.actor_code.ilike(like)))
    if f_q:
        like = f"%{f_q}%"
        q = q.filter(db.or_(AuditLog.detail.ilike(like),
                            AuditLog.target_label.ilike(like)))
    logs = q.order_by(AuditLog.at.desc()).limit(500).all()
    actions = [r[0] for r in db.session.query(AuditLog.action)
               .distinct().order_by(AuditLog.action).all()]
    return render_template("activity_log.html", logs=logs, actions=actions,
                           f_action=f_action, f_actor=f_actor, f_q=f_q,
                           shown=len(logs), total=AuditLog.query.count())


@app.route("/admin/employees/<int:emp_id>")
@login_required
def employee_detail(emp_id):
    admin_required()
    emp = db.session.get(Employee, emp_id) or abort(404)
    lv = leave_summary(emp) if emp.role != "admin" else None
    # Per-cycle leave ledger (opening / credited / taken / closing) for verification
    leave_cycles = None
    if emp.role != "admin":
        rows = build_leave_ledger(emp)
        cyc_rows = []
        for r in rows:
            if not cyc_rows or cyc_rows[-1]["cycle"] != r["cycle"]:
                cyc_rows.append(dict(cycle=r["cycle"], label=r["cycle_label"],
                                     open_cl=r["open_cl"], open_el=r["open_el"],
                                     cl_credit=r["cl_credit"], el_credit=r["el_credit"],
                                     cl_taken=r["cl_taken"], el_taken=r["el_taken"],
                                     close_cl=r["close_cl"], close_el=r["close_el"]))
            else:
                c = cyc_rows[-1]
                c["cl_credit"] += r["cl_credit"]; c["el_credit"] += r["el_credit"]
                c["cl_taken"] += r["cl_taken"]; c["el_taken"] += r["el_taken"]
                c["close_cl"] = r["close_cl"]; c["close_el"] = r["close_el"]
        leave_cycles = list(reversed(cyc_rows))   # latest cycle first
    recent = (Payslip.query.filter_by(employee_id=emp.id)
              .order_by(Payslip.year.desc(), Payslip.month.desc()).limit(6).all())
    my_projects = (EmployeeProject.query.filter_by(employee_id=emp.id)
                   .order_by(EmployeeProject.active.desc(), EmployeeProject.id.desc()).all())
    all_projects = Project.query.order_by(Project.name).all()
    return render_template("employee_detail.html", emp=emp, lv=lv, recent=recent,
                           my_projects=my_projects, all_projects=all_projects,
                           leave_cycles=leave_cycles)


@app.route("/admin/employee-report")
@login_required
def employee_by_code():
    """Find an employee by code and open their full report."""
    admin_required()
    code = request.args.get("code", "").strip()
    emp = Employee.query.filter(db.func.lower(Employee.emp_code) == code.lower()).first()
    if not emp:
        flash(f"No employee found with code '{code}'.", "warning")
        return redirect(url_for("employees"))
    return redirect(url_for("employee_detail", emp_id=emp.id))


# ---------------------------------------------------------------------------
# Projects (which employee works on which project)
# ---------------------------------------------------------------------------
@app.route("/admin/projects", methods=["GET", "POST"])
@login_required
def projects():
    admin_required()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Project name is required.", "danger")
        else:
            p = Project(
                name=name,
                client=request.form.get("client", "").strip(),
                description=request.form.get("description", "").strip(),
                status=request.form.get("status", "active").strip() or "active",
            )
            sd = request.form.get("start_date", "").strip()
            ed = request.form.get("end_date", "").strip()
            p.start_date = datetime.strptime(sd, "%Y-%m-%d").date() if sd else None
            p.end_date = datetime.strptime(ed, "%Y-%m-%d").date() if ed else None
            db.session.add(p)
            db.session.commit()
            log_action("project.create", "project", p.id, p.name)
            flash("Project added.", "success")
        return redirect(url_for("projects"))
    plist = Project.query.order_by(Project.status, Project.name).all()
    return render_template("projects.html", projects=plist)


@app.route("/admin/projects/<int:pid>", methods=["GET", "POST"])
@login_required
def project_detail(pid):
    admin_required()
    p = db.session.get(Project, pid) or abort(404)
    if request.method == "POST":
        p.name = (request.form.get("name", "").strip() or p.name)
        p.client = request.form.get("client", "").strip()
        p.description = request.form.get("description", "").strip()
        p.status = request.form.get("status", "active").strip() or "active"
        sd = request.form.get("start_date", "").strip()
        ed = request.form.get("end_date", "").strip()
        p.start_date = datetime.strptime(sd, "%Y-%m-%d").date() if sd else None
        p.end_date = datetime.strptime(ed, "%Y-%m-%d").date() if ed else None
        db.session.commit()
        flash("Project updated.", "success")
        return redirect(url_for("project_detail", pid=p.id))
    active_ids = [a.employee_id for a in p.assignments if a.active]
    q = Employee.query.filter(Employee.role != "admin")
    if active_ids:
        q = q.filter(~Employee.id.in_(active_ids))
    available = q.order_by(Employee.name).all()
    return render_template("project_detail.html", p=p, available=available)


@app.route("/admin/projects/<int:pid>/delete", methods=["POST"])
@login_required
def project_delete(pid):
    admin_required()
    p = db.session.get(Project, pid) or abort(404)
    pname = p.name
    db.session.delete(p)
    db.session.commit()
    log_action("project.delete", "project", pid, pname)
    flash("Project deleted.", "info")
    return redirect(url_for("projects"))


@app.route("/admin/assign", methods=["POST"])
@login_required
def assign():
    """Assign an employee to a project (used from both project & employee pages)."""
    admin_required()
    emp = db.session.get(Employee, request.form.get("employee_id", type=int))
    p = db.session.get(Project, request.form.get("project_id", type=int))
    if not emp or not p:
        flash("Please select both an employee and a project.", "warning")
        return redirect(request.referrer or url_for("projects"))
    # Only block if there is a CURRENTLY ACTIVE assignment (past/ended ones are history)
    active_link = EmployeeProject.query.filter_by(
        employee_id=emp.id, project_id=p.id, active=True).first()
    if active_link:
        flash(f"{emp.name} is already active on {p.name}.", "warning")
    else:
        fd = request.form.get("from_date", "").strip()
        try:
            from_date = datetime.strptime(fd, "%Y-%m-%d").date() if fd else date.today()
        except ValueError:
            from_date = date.today()
        link = EmployeeProject(employee_id=emp.id, project_id=p.id,
                               role=request.form.get("role", "").strip(),
                               from_date=from_date, active=True)
        db.session.add(link)
        db.session.commit()
        flash(f"{emp.name} assigned to {p.name}.", "success")
    return redirect(request.referrer or url_for("project_detail", pid=p.id))


@app.route("/admin/assignment/<int:aid>/end", methods=["POST"])
@login_required
def assignment_end(aid):
    """End an assignment (keeps history: sets end date, marks inactive)."""
    admin_required()
    a = db.session.get(EmployeeProject, aid) or abort(404)
    ed = request.form.get("to_date", "").strip()
    try:
        a.to_date = datetime.strptime(ed, "%Y-%m-%d").date() if ed else date.today()
    except ValueError:
        a.to_date = date.today()
    a.active = False
    db.session.commit()
    flash("Assignment ended (kept in history).", "success")
    return redirect(request.referrer or url_for("projects"))


@app.route("/admin/assignment/<int:aid>/remove", methods=["POST"])
@login_required
def assignment_remove(aid):
    """Permanently delete an assignment record (use only for mistakes)."""
    admin_required()
    a = db.session.get(EmployeeProject, aid) or abort(404)
    db.session.delete(a)
    db.session.commit()
    flash("Assignment record deleted.", "info")
    return redirect(request.referrer or url_for("projects"))


@app.route("/admin/employees/<int:emp_id>/education/add", methods=["POST"])
@login_required
def add_education(emp_id):
    """Add an educational qualification to an employee."""
    admin_required()
    emp = db.session.get(Employee, emp_id) or abort(404)
    f = request.form
    degree = f.get("degree", "").strip()
    if not degree:
        flash("Degree / Qualification is required.", "warning")
        return redirect(url_for("employee_detail", emp_id=emp.id))
    edu = Education(
        employee_id=emp.id,
        degree=degree,
        specialization=f.get("specialization", "").strip(),
        institution=f.get("institution", "").strip(),
        board_university=f.get("board_university", "").strip(),
        start_year=f.get("start_year", "").strip(),
        year_of_passing=f.get("year_of_passing", "").strip(),
        grade=f.get("grade", "").strip(),
        roll_number=f.get("roll_number", "").strip(),
        education_type=f.get("education_type", "").strip(),
        location=f.get("location", "").strip(),
        verification_status=f.get("verification_status", "Not Verified").strip() or "Not Verified",
    )
    db.session.add(edu)
    db.session.commit()

    # Optional certificate / marksheet upload (PDF/JPG/PNG)
    doc = request.files.get("document")
    if doc and doc.filename:
        ext = doc.filename.rsplit(".", 1)[-1].lower()
        if ext in DOC_EXTS:
            fn = f"edu_{edu.id}.{ext}"
            doc.save(os.path.join(EDU_DOC_DIR, fn))
            edu.document = fn
            db.session.commit()
        else:
            flash("Certificate must be PDF, PNG or JPG. Saved without the document.", "warning")

    flash("Education record added.", "success")
    return redirect(url_for("employee_detail", emp_id=emp.id))


@app.route("/education-doc/<int:edu_id>")
@login_required
def education_doc(edu_id):
    """Serve an education certificate/marksheet (admin or the employee themselves)."""
    edu = db.session.get(Education, edu_id) or abort(404)
    if current_user.role != "admin" and current_user.id != edu.employee_id:
        abort(403)
    if edu.document:
        p = os.path.join(EDU_DOC_DIR, edu.document)
        if os.path.exists(p):
            return send_file(p)
    abort(404)


@app.route("/admin/education/<int:edu_id>/delete", methods=["POST"])
@login_required
def delete_education(edu_id):
    """Delete an educational qualification record."""
    admin_required()
    edu = db.session.get(Education, edu_id) or abort(404)
    emp_id = edu.employee_id
    if edu.document:
        try:
            os.remove(os.path.join(EDU_DOC_DIR, edu.document))
        except OSError:
            pass
    db.session.delete(edu)
    db.session.commit()
    flash("Education record deleted.", "info")
    return redirect(url_for("employee_detail", emp_id=emp_id))


@app.route("/admin/employees/<int:emp_id>/reset-password", methods=["POST"])
@login_required
def reset_password(emp_id):
    """Admin: generate a new temp password and email it to the employee."""
    admin_required()
    emp = db.session.get(Employee, emp_id) or abort(404)
    temp = generate_temp_password()
    emp.set_password(temp)
    emp.must_change_password = True
    db.session.commit()
    log_action("employee.reset_password", "employee", emp.id, emp.name,
               "Temporary password issued")
    ok, msg = send_credentials_email(emp, temp)
    if ok:
        flash(msg + " They must change it on next login.", "success")
    else:
        flash(f"Could not email login details ({msg}). "
              f"Temporary password for {emp.emp_code}: {temp}", "warning")
    return redirect(url_for("employee_detail", emp_id=emp.id))


def generate_temp_password(length=8):
    """A short, easy, RANDOM temp password (different every time).

    - Ambiguous characters (I, l, O, 0, 1) are avoided so the password received in
      the email is easy to type.
    - Guarantees at least one letter + one digit (so it looks like a proper password).
    - Default 8 characters — short and convenient, and this is a ONE-TIME password
      that must be changed right after login (must_change_password)."""
    letters = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz"
    digits = "23456789"
    length = max(6, length)
    chars = [random.choice(letters), random.choice(digits)]
    pool = letters + digits
    chars += [random.choice(pool) for _ in range(length - len(chars))]
    random.shuffle(chars)
    return "".join(chars)


# Only these 5 special characters are allowed (when a user sets their own password).
PASSWORD_SPECIALS = "@#$&!"


def validate_password(pw):
    """Rules for a user-set password. Returns (ok, message).

    Rules:
      - at least 8 characters
      - at least one letter (a-z/A-Z)
      - at least one number (0-9)
      - at least one special character, only from: @ # $ & !
      - no other special character allowed
      - simple/sequential ones (like 12345, password, qwerty) not allowed
    """
    if len(pw) < 8:
        return False, "Password must be at least 8 characters long."
    if not any(c.isalpha() for c in pw):
        return False, "Password must include at least one letter."
    if not any(c.isdigit() for c in pw):
        return False, "Password must include at least one number (0-9)."
    if not any(c in PASSWORD_SPECIALS for c in pw):
        return False, "Password must include one special character: @ # $ & !"
    for c in pw:
        if not (c.isalnum() or c in PASSWORD_SPECIALS):
            return False, "Only these special characters are allowed: @ # $ & !"
    low = pw.lower()
    weak = ["12345", "123456", "1234567", "12345678", "abcdef",
            "qwerty", "password", "admin", "111111", "000000"]
    if any(b in low for b in weak):
        return False, ("Password is too simple/guessable. Avoid sequences like 12345 "
                       "or words like 'password'.")
    if len(set(pw)) <= 3:
        return False, "Password is too simple. Please choose a stronger one."
    return True, ""


def generate_reset_password(emp):
    """Forgot-password: a new, short, RANDOM temporary password every time.

    Previously this was built from name + DOB + today's date — so:
      * resetting repeatedly for the same employee (especially on the same day)
        produced almost the same password, and
      * it was fairly long (~11 chars) and guessable (anyone who knew the
        name/DOB could guess it).
    Now it uses the random generator directly — short, unique and secure.
    must_change_password stays ON, so the employee sets their own after login.
    (The emp param is kept for backward compatibility.)"""
    return generate_temp_password()


def send_reset_email(emp, temp_password):
    """Forgot-password: send the new temporary password to the employee's registered email."""
    host = get_setting("smtp_host", "smtp.gmail.com")
    port = int(get_setting("smtp_port", "587") or 587)
    sender = get_setting("sender_email", "")
    password = get_setting("sender_password", "")
    sender_name = get_setting("sender_name", COMPANY_NAME)

    if not sender or not password:
        return False, "Email is not configured. Please contact the admin."
    if not emp.email:
        return False, "No email is registered on this account."

    msg = EmailMessage()
    msg["Subject"] = f"{COMPANY_NAME} - password reset"
    msg["From"] = f"{sender_name} <{sender}>"
    msg["To"] = emp.email
    msg.set_content(
        f"Dear {emp.name},\n\n"
        f"A password reset was requested for your {COMPANY_NAME} account.\n\n"
        f"Login details:\n"
        f"  Employee Code : {emp.emp_code}\n"
        f"  Temporary Password : {temp_password}\n\n"
        f"Please log in with this temporary password. You will be asked to set a new "
        f"password immediately.\n\n"
        f"If you did not request this, please contact the admin.\n\n"
        f"Regards,\n{COMPANY_NAME}"
    )
    try:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls()
            server.login(sender, password)
            server.send_message(msg)
    except Exception as e:
        return False, f"Email failed: {e}"
    return True, f"Temporary password emailed to {emp.email}."


def send_credentials_email(emp, temp_password):
    """Email login credentials (Employee Code + temp password) to a new employee."""
    host = get_setting("smtp_host", "smtp.gmail.com")
    port = int(get_setting("smtp_port", "587") or 587)
    sender = get_setting("sender_email", "")
    password = get_setting("sender_password", "")
    sender_name = get_setting("sender_name", COMPANY_NAME)

    if not sender or not password:
        return False, "Email settings incomplete (set sender email + app password in Settings)."
    if not emp.email:
        return False, "Employee has no email address."

    msg = EmailMessage()
    msg["Subject"] = f"Your {COMPANY_NAME} account - login details"
    msg["From"] = f"{sender_name} <{sender}>"
    msg["To"] = emp.email
    msg.set_content(
        f"Dear {emp.name},\n\n"
        f"Your account for the {COMPANY_NAME} Payslip & Attendance system has been created.\n\n"
        f"Login details:\n"
        f"  Employee Code : {emp.emp_code}\n"
        f"  Temporary Password : {temp_password}\n\n"
        f"Please log in and change your password immediately (you will be asked to do so on first login).\n\n"
        f"Regards,\n{COMPANY_NAME}"
    )
    try:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls()
            server.login(sender, password)
            server.send_message(msg)
    except Exception as e:
        return False, f"Email failed: {e}"
    return True, f"Login details emailed to {emp.email}."


def generate_emp_code(name, joining_date):
    """Emp code = first-letter(first name) + first-letter(last name) + joining date(YYYYMMDD).
    e.g. 'Santosh Singh' + 2025-08-01 -> 'SS20250801'.
    If the code already exists, insert a random letter from the name in the middle."""
    parts = [p for p in (name or "").strip().split() if p]
    if parts:
        first = parts[0][0].upper()
        if len(parts) > 1:
            last = parts[-1][0].upper()
        else:
            last = parts[0][1].upper() if len(parts[0]) > 1 else first
    else:
        first = last = "X"
    dt = (joining_date or date.today()).strftime("%Y%m%d")
    initials = first + last
    code = initials + dt
    # no_autoflush: prevent a pending (incomplete) employee from being flushed,
    # otherwise a NOT NULL error occurs while password_hash is still None.
    def taken(c):
        with db.session.no_autoflush:
            return Employee.query.filter_by(emp_code=c).first() is not None

    if not taken(code):
        return code
    # Collision: insert a random letter from the name in the middle
    letters = [c.upper() for c in (name or "") if c.isalpha()] or list(string.ascii_uppercase)
    for _ in range(30):
        r = random.choice(letters)
        candidate = initials + r + dt
        if not taken(candidate):
            return candidate
    # Last resort: number suffix
    n = 2
    while taken(f"{code}-{n}"):
        n += 1
    return f"{code}-{n}"


@app.route("/admin/employees/new", methods=["GET", "POST"])
@app.route("/admin/employees/<int:emp_id>/edit", methods=["GET", "POST"])
@login_required
def employee_form(emp_id=None):
    admin_required()
    emp = db.session.get(Employee, emp_id) if emp_id else None
    if request.method == "POST":
        f = request.form
        email = f.get("email", "").strip().lower()
        # duplicate check
        existing = Employee.query.filter_by(email=email).first()
        if existing and (emp is None or existing.id != emp.id):
            flash("This email is already registered.", "danger")
            return render_template("employee_form.html", emp=emp, form=f)

        is_new = emp is None
        if emp is None:
            emp = Employee(email=email)
            emp.last_leave_cycle = cycle_index(date.today())  # current cycle set
            db.session.add(emp)
        emp.emp_code = f.get("emp_code", "").strip()
        emp.name = f.get("name", "").strip()
        emp.email = email
        emp.role = f.get("role", "employee")
        emp.department = f.get("department", "").strip()
        emp.designation = f.get("designation", "").strip()
        jd = f.get("joining_date", "").strip()
        emp.joining_date = datetime.strptime(jd, "%Y-%m-%d").date() if jd else None
        lsd = f.get("leave_start_date", "").strip()
        emp.leave_start_date = datetime.strptime(lsd, "%Y-%m-%d").date() if lsd else None
        dob = f.get("dob", "").strip()
        emp.dob = datetime.strptime(dob, "%Y-%m-%d").date() if dob else None

        # Emp code blank chhoda to auto-generate (initials + joining date)
        if not emp.emp_code:
            emp.emp_code = generate_emp_code(emp.name, emp.joining_date)

        # Personal
        emp.father_name = f.get("father_name", "").strip()
        emp.mother_name = f.get("mother_name", "").strip()
        emp.gender = f.get("gender", "").strip()
        emp.marital_status = f.get("marital_status", "").strip()
        emp.blood_group = f.get("blood_group", "").strip()
        emp.personal_phone = f.get("personal_phone", "").strip()
        emp.personal_email = f.get("personal_email", "").strip()
        emp.address = f.get("address", "").strip()
        emp.permanent_address = f.get("permanent_address", "").strip()
        emp.emergency_phone = f.get("emergency_phone", "").strip()

        # ID proofs / statutory
        emp.pan = f.get("pan", "").strip().upper()
        emp.aadhaar = f.get("aadhaar", "").strip()
        emp.uan = f.get("uan", "").strip()
        emp.pf_number = f.get("pf_number", "").strip()
        emp.esi_number = f.get("esi_number", "").strip()

        # Employment
        emp.employment_type = f.get("employment_type", "").strip()
        emp.work_location = f.get("work_location", "").strip()
        emp.reporting_manager = f.get("reporting_manager", "").strip()

        emp.basic = float(f.get("basic") or 0)
        emp.hra = float(f.get("hra") or 0)
        emp.allowances = float(f.get("allowances") or 0)
        emp.bank_name = f.get("bank_name", "").strip()
        emp.bank_account = f.get("bank_account", "").strip()
        emp.ifsc = f.get("ifsc", "").strip()
        # Opening balances at the first tracked cycle (live balances are derived)
        emp.opening_cl = float(f.get("opening_cl") or DEFAULT_CL)
        emp.opening_el = float(f.get("opening_el") or DEFAULT_EL)
        # Trainees/interns/probationers are not entitled to paid leave -> force 0.
        if is_no_leave_type(emp):
            emp.opening_cl = 0.0
            emp.opening_el = 0.0

        # Resignation / last working day
        rd = f.get("resignation_date", "").strip()
        emp.resignation_date = datetime.strptime(rd, "%Y-%m-%d").date() if rd else None

        emp.active = f.get("active") == "on"
        # If the resignation date has passed (<= today), force inactive
        if emp.resignation_date and emp.resignation_date <= date.today():
            emp.active = False
        pw = f.get("password", "")
        emailed_temp = None   # (ok, msg) if a temp password was emailed
        temp_plain = None     # to show the admin as a fallback
        if pw:
            # Admin provided a password directly
            emp.set_password(pw)
            emp.must_change_password = False
        elif is_new:
            # New employee, password blank -> auto temp password + email
            temp_plain = generate_temp_password()
            emp.set_password(temp_plain)
            emp.must_change_password = True
        # (edit + blank => password unchanged)

        db.session.commit()

        # Profile photo (optional) - emp.id is now available (already committed)
        pfile = request.files.get("photo")
        if pfile and pfile.filename:
            ext = pfile.filename.rsplit(".", 1)[-1].lower()
            if ext in LOGO_EXTS:
                for e in LOGO_EXTS:
                    old = os.path.join(PHOTO_DIR, f"emp_{emp.id}.{e}")
                    if os.path.exists(old):
                        os.remove(old)
                fn = f"emp_{emp.id}.{ext}"
                pfile.save(os.path.join(PHOTO_DIR, fn))
                emp.photo = fn
                db.session.commit()
            else:
                flash("Photo must be PNG or JPG.", "warning")
        if f.get("remove_photo") == "on" and emp.photo:
            old = os.path.join(PHOTO_DIR, emp.photo)
            if os.path.exists(old):
                os.remove(old)
            emp.photo = ""
            db.session.commit()

        # Opening balance / attendance changes -> live CL/EL balances refresh
        recompute_leave_balances(emp, commit=True)

        # Keep the Basic / HRA / Allowances shown on EVERY payslip (all months,
        # including already-Paid ones) matching the employee's current salary
        # structure, scaled to each month's gross. Gross / deduction / net pay are
        # never changed - only how the earnings are split into heads.
        if not is_new:
            nb = resync_payslip_breakup(emp, include_paid=True)
            db.session.commit()
            if nb:
                flash(f"Salary breakdown (Basic/HRA/Allowances) updated on "
                      f"{nb} payslip(s).", "info")

        # Optional: push these identity/bank/statutory details onto existing
        # payslips too (salary/earnings on past payslips stay unchanged).
        if not is_new and f.get("sync_payslips") == "on":
            n = sync_employee_payslips(emp, include_company=True)
            db.session.commit()
            if n:
                flash(f"Updated details on {n} existing payslip(s).", "info")

        # Email the temp password to the new employee (if one was auto-generated)
        if is_new and temp_plain:
            emailed_temp = send_credentials_email(emp, temp_plain)

        log_action("employee.create" if is_new else "employee.update",
                   "employee", emp.id, emp.name,
                   f"code={emp.emp_code}, gross INR {money(emp.gross)}")
        flash("Employee saved successfully.", "success")
        if emailed_temp is not None:
            ok, msg = emailed_temp
            if ok:
                flash(msg + " They must change it on first login.", "info")
            else:
                # Email failed -> show the admin the temp password so they can share it manually
                flash(f"Could not email login details ({msg}). "
                      f"Temporary password for {emp.emp_code}: {temp_plain}", "warning")
        return redirect(url_for("employees"))

    return render_template("employee_form.html", emp=emp, form=None)


SETTING_KEYS = [
    "company_address", "company_pan", "company_gstin",
    "smtp_host", "smtp_port", "sender_email", "sender_password",
    "sender_name", "auto_email", "unmarked_present", "full_day_hours",
    "allow_weekend",
    "letter_signatory_name", "letter_signatory_designation",
]


LOGO_EXTS = {"png", "jpg", "jpeg"}
DOC_EXTS = {"pdf", "png", "jpg", "jpeg"}   # education certificate / marksheet uploads


@app.route("/admin/settings", methods=["GET", "POST"])
@login_required
def settings():
    admin_required()
    if request.method == "POST":
        checkbox_keys = {"auto_email", "allow_weekend"}
        for k in SETTING_KEYS:
            if k in checkbox_keys:
                set_setting(k, "1" if request.form.get(k) == "on" else "0")
            else:
                set_setting(k, request.form.get(k, "").strip())
        # Logo upload
        file = request.files.get("logo")
        if file and file.filename:
            ext = file.filename.rsplit(".", 1)[-1].lower()
            if ext in LOGO_EXTS:
                logo_path = os.path.join(INSTANCE_DIR, "company_logo." + ext)
                # remove the old logo (with a different extension)
                for e in LOGO_EXTS:
                    old = os.path.join(INSTANCE_DIR, "company_logo." + e)
                    if os.path.exists(old):
                        os.remove(old)
                file.save(logo_path)
                set_setting("company_logo", logo_path)
                flash("Logo uploaded.", "success")
            else:
                flash("Logo must be PNG or JPG.", "warning")
        if request.form.get("remove_logo") == "on":
            lp = get_setting("company_logo", "")
            if lp and os.path.exists(lp):
                os.remove(lp)
            set_setting("company_logo", "")
            flash("Logo removed.", "info")
        # Payslip logo (separate - only for the payslip PDF)
        pfile = request.files.get("payslip_logo")
        if pfile and pfile.filename:
            ext = pfile.filename.rsplit(".", 1)[-1].lower()
            if ext in LOGO_EXTS:
                for e in LOGO_EXTS:
                    old = os.path.join(INSTANCE_DIR, "payslip_logo." + e)
                    if os.path.exists(old):
                        os.remove(old)
                p = os.path.join(INSTANCE_DIR, "payslip_logo." + ext)
                pfile.save(p)
                set_setting("payslip_logo", p)
                flash("Payslip logo uploaded.", "success")
            else:
                flash("Payslip logo must be PNG or JPG.", "warning")
        if request.form.get("remove_payslip_logo") == "on":
            for e in LOGO_EXTS:
                old = os.path.join(INSTANCE_DIR, "payslip_logo." + e)
                if os.path.exists(old):
                    os.remove(old)
            set_setting("payslip_logo", "")
            flash("Payslip logo removed (payslip will use the company logo).", "info")
        # Signatory signature image (shown on generated letters, above the name)
        sfile = request.files.get("signature_image")
        if sfile and sfile.filename:
            ext = sfile.filename.rsplit(".", 1)[-1].lower()
            if ext in LOGO_EXTS:
                for e in LOGO_EXTS:
                    old = os.path.join(INSTANCE_DIR, "signature." + e)
                    if os.path.exists(old):
                        os.remove(old)
                p = os.path.join(INSTANCE_DIR, "signature." + ext)
                sfile.save(p)
                set_setting("signature_image", p)
                flash("Signature uploaded.", "success")
            else:
                flash("Signature must be PNG or JPG.", "warning")
        if request.form.get("remove_signature") == "on":
            for e in LOGO_EXTS:
                old = os.path.join(INSTANCE_DIR, "signature." + e)
                if os.path.exists(old):
                    os.remove(old)
            set_setting("signature_image", "")
            flash("Signature removed.", "info")
        db.session.commit()
        # Optional: refresh company details on all existing payslips too
        if request.form.get("sync_company_payslips") == "on":
            n = 0
            for ps in Payslip.query.all():
                try:
                    d = json.loads(ps.details_json) if ps.details_json else {}
                except (ValueError, TypeError):
                    d = {}
                d["company"] = company_snapshot()
                ps.details_json = json.dumps(d)
                n += 1
            db.session.commit()
            if n:
                flash(f"Company details updated on {n} existing payslip(s).", "info")
        log_action("settings.update", "settings", detail="Company/email/payroll settings saved")
        flash("Settings saved.", "success")
        return redirect(url_for("settings"))
    values = {k: get_setting(k, "") for k in SETTING_KEYS}
    # sensible defaults for display
    values["smtp_host"] = values["smtp_host"] or "smtp.gmail.com"
    values["smtp_port"] = values["smtp_port"] or "587"
    values["sender_name"] = values["sender_name"] or COMPANY_NAME
    values["unmarked_present"] = values["unmarked_present"] or "1"
    values["full_day_hours"] = values["full_day_hours"] or "8"
    values["letter_signatory_name"] = values["letter_signatory_name"] or "Santosh Kumar Singh"
    values["letter_signatory_designation"] = values["letter_signatory_designation"] or "Partner"
    has_logo = bool(logo_file())
    has_payslip_logo = bool(payslip_logo_specific())
    has_signature = bool(signature_file())
    return render_template("settings.html", v=values, has_logo=has_logo,
                           has_payslip_logo=has_payslip_logo,
                           has_signature=has_signature,
                           backups=list_backups(), backup_keep=BACKUP_KEEP)


@app.route("/admin/backup", methods=["POST"])
@login_required
def backup_now():
    admin_required()
    path = create_backup("manual")
    if path:
        log_action("backup.create", "backup", target_label=os.path.basename(path))
        flash(f"Backup created: {os.path.basename(path)}", "success")
    elif os.environ.get("DATABASE_URL", "").strip():
        flash("This site uses a hosted database (MySQL/Postgres), so file-based backups "
              "do not apply here — your database provider manages backups. Use "
              "Payroll -> Export for a data snapshot.", "info")
    else:
        flash("Backup could not be created (no database file found).", "warning")
    return redirect(url_for("settings"))


@app.route("/admin/backup/<path:name>/download")
@login_required
def backup_download(name):
    admin_required()
    # Whitelist against the known backups to block any path traversal.
    if name not in {b["name"] for b in list_backups()}:
        abort(404)
    return send_file(os.path.join(BACKUP_DIR, name), as_attachment=True,
                     download_name=name)


@app.route("/admin/backup/<path:name>/delete", methods=["POST"])
@login_required
def backup_delete(name):
    admin_required()
    if name in {b["name"] for b in list_backups()}:
        try:
            os.remove(os.path.join(BACKUP_DIR, name))
            log_action("backup.delete", "backup", target_label=name)
            flash(f"Backup deleted: {name}", "info")
        except OSError as e:
            flash(f"Could not delete backup: {e}", "warning")
    return redirect(url_for("settings"))


@app.route("/company-logo")
def company_logo():
    # Public: the logo should also show on the login page (branding, not sensitive).
    lp = logo_file()
    if lp:
        return send_file(lp)
    abort(404)


@app.route("/payslip-logo")
def payslip_logo_view():
    # For the preview in Settings (the logo shown on the payslip PDF).
    lp = payslip_logo_file()
    if lp:
        return send_file(lp)
    abort(404)


@app.route("/signature-image")
@login_required
def signature_view():
    admin_required()
    sp = signature_file()
    if sp:
        return send_file(sp)
    abort(404)


@app.route("/employee-photo/<int:emp_id>")
@login_required
def employee_photo(emp_id):
    """The employee's profile photo. Viewable by the admin or that employee themselves."""
    if current_user.role != "admin" and current_user.id != emp_id:
        abort(403)
    emp = db.session.get(Employee, emp_id) or abort(404)
    p = employee_photo_path(emp)
    if p:
        return send_file(p)
    abort(404)


# Standard fixed-date Indian holidays (festival dates change every year,
# so the admin adds those manually).
STANDARD_INDIAN_HOLIDAYS = [
    ((1, 1), "New Year's Day"),
    ((1, 26), "Republic Day"),
    ((5, 1), "Labour Day"),
    ((8, 15), "Independence Day"),
    ((10, 2), "Gandhi Jayanti"),
    ((12, 25), "Christmas"),
]


@app.route("/admin/holidays/load-standard", methods=["POST"])
@login_required
def load_standard_holidays():
    admin_required()
    year = int(request.form.get("year", date.today().year))
    added = 0
    for (m, d), name in STANDARD_INDIAN_HOLIDAYS:
        dd = date(year, m, d)
        if not Holiday.query.filter_by(date=dd).first():
            db.session.add(Holiday(date=dd, name=name))
            added += 1
    db.session.commit()
    flash(f"{added} standard national holiday(s) added for {year}. "
          f"Festival dates (Holi, Diwali, etc.) add manually as they vary each year.", "success")
    return redirect(url_for("holidays"))


@app.route("/admin/holidays", methods=["GET", "POST"])
@login_required
def holidays():
    admin_required()
    if request.method == "POST":
        d = request.form.get("date", "").strip()
        name = request.form.get("name", "").strip()
        if d and name:
            try:
                dd = datetime.strptime(d, "%Y-%m-%d").date()
                if not Holiday.query.filter_by(date=dd).first():
                    db.session.add(Holiday(date=dd, name=name))
                    db.session.commit()
                    log_action("holiday.add", "holiday", target_label=f"{dd.isoformat()} {name}")
                    flash("Holiday added.", "success")
                else:
                    flash("A holiday already exists on this date.", "warning")
            except ValueError:
                flash("Invalid date.", "danger")
        return redirect(url_for("holidays"))
    hs = Holiday.query.order_by(Holiday.date).all()
    return render_template("holidays.html", holidays=hs, current_year=date.today().year)


@app.route("/admin/holidays/<int:hid>/delete", methods=["POST"])
@login_required
def delete_holiday(hid):
    admin_required()
    h = db.session.get(Holiday, hid)
    if h:
        label = f"{h.date.isoformat()} {h.name}"
        db.session.delete(h)
        db.session.commit()
        log_action("holiday.delete", "holiday", hid, label)
        flash("Holiday deleted.", "success")
    return redirect(url_for("holidays"))


@app.route("/admin/attendance")
@login_required
def attendance_review():
    admin_required()
    pending = (
        Attendance.query.filter_by(approved=False)
        .order_by(Attendance.employee_id, Attendance.date)
        .all()
    )
    # group by employee
    grouped = {}
    for a in pending:
        grouped.setdefault(a.employee_id, {"emp": a.employee, "rows": []})
        grouped[a.employee_id]["rows"].append(a)
    return render_template("attendance_review.html", grouped=grouped)


@app.route("/admin/attendance/<int:emp_id>/approve", methods=["POST"])
@login_required
def approve_attendance(emp_id):
    admin_required()
    emp = db.session.get(Employee, emp_id) or abort(404)
    pending = Attendance.query.filter_by(employee_id=emp_id, approved=False).all()
    for a in pending:
        # If the admin edited the row, apply those changes first (status/hours/note)
        new_status = request.form.get(f"status_{a.id}")
        if new_status and new_status in STATUS_LABELS:
            a.status = new_status
        raw_hours = request.form.get(f"hours_{a.id}")
        if raw_hours is not None:
            try:
                a.hours = float(raw_hours or 0)
            except ValueError:
                pass
        if a.status not in HOURS_STATUSES:
            a.hours = 0.0
        note = request.form.get(f"note_{a.id}")
        if note is not None:
            a.note = note.strip()

        a.approved = True
    db.session.flush()
    # Deterministic leave engine: over-limit CL/EL auto-become LOP, balances synced
    recompute_leave_balances(emp)
    # After approval, refresh the existing (non-paid) payslip for the affected month(s)
    upd, skipped = refresh_existing_payslips(emp, {(a.date.year, a.date.month) for a in pending})
    db.session.commit()
    log_action("attendance.approve", "employee", emp.id, emp.name,
               f"{len(pending)} day(s) approved")
    msg = f"{emp.name}'s timesheet approved (edits saved)."
    if upd:
        msg += f" {upd} payslip(s) recalculated."
    if skipped:
        msg += f" {skipped} PAID payslip(s) left unchanged."
    flash(msg, "success")
    return redirect(url_for("attendance_review"))


@app.route("/admin/attendance/<int:att_id>/reject", methods=["POST"])
@login_required
def reject_attendance(att_id):
    admin_required()
    a = db.session.get(Attendance, att_id)
    if a and not a.approved:
        emp = a.employee
        ym = (a.date.year, a.date.month)
        db.session.delete(a)
        db.session.flush()
        if emp:
            recompute_leave_balances(emp)
            refresh_existing_payslips(emp, {ym})
        db.session.commit()
        log_action("attendance.reject", "employee", emp.id if emp else None,
                   emp.name if emp else "", f"Removed entry for {ym[0]}-{ym[1]:02d}")
        flash("Entry rejected/removed. The employee can fill it again.", "info")
    return redirect(url_for("attendance_review"))


@app.route("/admin/timesheet/<int:emp_id>", methods=["GET", "POST"])
@login_required
def admin_timesheet(emp_id):
    """Lets the admin view/edit any employee's WHOLE MONTH timesheet
    (including approved days). Edits auto-approve, the CL/EL balance is recomputed,
    and that month's non-paid payslip refreshes immediately."""
    admin_required()
    emp = db.session.get(Employee, emp_id) or abort(404)
    today = date.today()
    # Month/year select (default current). Also derive the month from a legacy 'week' param.
    wk = request.values.get("week")
    try:
        if wk:
            wd = datetime.strptime(wk, "%Y-%m-%d").date()
            sel_month, sel_year = wd.month, wd.year
        else:
            sel_month = int(request.values.get("month") or today.month)
            sel_year = int(request.values.get("year") or today.year)
        if not (1 <= sel_month <= 12):
            sel_month = today.month
    except (ValueError, TypeError):
        sel_month, sel_year = today.month, today.year

    dim = calendar.monthrange(sel_year, sel_month)[1]
    days = [date(sel_year, sel_month, dd) for dd in range(1, dim + 1)]

    if request.method == "POST":
        changed = 0
        for d in days:
            iso = d.isoformat()
            status = request.form.get(f"status_{iso}", "").strip()
            rec = Attendance.query.filter_by(employee_id=emp.id, date=d).first()
            if status not in STATUS_LABELS:   # empty/invalid -> delete the entry
                if rec:
                    db.session.delete(rec)
                    changed += 1
                continue
            if rec is None:
                rec = Attendance(employee_id=emp.id, date=d)
                db.session.add(rec)
            rec.status = status
            try:
                hrs = float(request.form.get(f"hours_{iso}") or 0)
            except ValueError:
                hrs = 0.0
            rec.hours = hrs if status in HOURS_STATUSES else 0.0
            rec.note = request.form.get(f"note_{iso}", "").strip()
            rec.approved = True    # admin-edited entry = directly approved
            rec.filled_at = datetime.utcnow()
            changed += 1
        db.session.flush()
        recompute_leave_balances(emp)   # keep CL/EL balances correct after edits
        # Attendance changed -> immediately refresh that month's existing (non-paid) payslip
        upd, skipped = refresh_existing_payslips(emp, {(sel_year, sel_month)})
        db.session.commit()
        log_action("attendance.edit", "employee", emp.id, emp.name,
                   f"{changed} change(s) for {sel_year}-{sel_month:02d}")
        msg = f"{emp.name}'s timesheet updated ({changed} change(s))."
        if upd:
            msg += f" {upd} payslip(s) recalculated."
        if skipped:
            msg += (f" {skipped} PAID payslip(s) left unchanged "
                    "(click 'Unmark Paid' first to update them).")
        flash(msg, "success")
        return redirect(url_for("admin_timesheet", emp_id=emp.id,
                                month=sel_month, year=sel_year))

    existing = {
        a.date: a
        for a in Attendance.query.filter(
            Attendance.employee_id == emp.id,
            Attendance.date >= days[0], Attendance.date <= days[-1],
        ).all()
    }
    hol = {h.date: h.name for h in Holiday.query.filter(
        Holiday.date >= days[0], Holiday.date <= days[-1]).all()}
    prev_month = 12 if sel_month == 1 else sel_month - 1
    prev_year = sel_year - 1 if sel_month == 1 else sel_year
    next_month = 1 if sel_month == 12 else sel_month + 1
    next_year = sel_year + 1 if sel_month == 12 else sel_year
    full_day = float(get_setting("full_day_hours", "8") or 8)
    return render_template("admin_timesheet.html", emp=emp, days=days, existing=existing,
                           holidays=hol, today=today, full_day=full_day,
                           lv=leave_summary(emp), sel_month=sel_month, sel_year=sel_year,
                           prev_month=prev_month, prev_year=prev_year,
                           next_month=next_month, next_year=next_year)


# Ad-hoc earning labels to show the admin in a dropdown (custom ones also allowed).
ADJUSTMENT_LABELS = ["Bonus", "Outstation Allowance", "Special Allowance",
                     "Incentive", "Arrears", "Other"]


def apply_payslip_data(ps, data):
    """Write calculate_payroll's result onto a Payslip row (amount + snapshot).
    Status / payment info is not touched here."""
    ps.gross = data["gross"]
    ps.per_day = data["per_day"]
    ps.present_days = data["present_days"]
    ps.paid_leave_days = data["paid_leave_days"]
    ps.weekoff_days = data["weekoff_days"]
    ps.holiday_days = data["holiday_days"]
    ps.absent_days = data["absent_days"]
    ps.half_days = data["half_days"]
    ps.deduction = data["deduction"]
    ps.net = data["net"]
    ps.details_json = json.dumps(data)


def regenerate_payslip(emp, year, month):
    """Recompute and save one employee's payslip for one month (extras are
    auto-loaded). A paid payslip is left untouched. Returns (status, ps).
    status: 'updated' | 'created' | 'skipped_paid'."""
    ps = Payslip.query.filter_by(employee_id=emp.id, month=month, year=year).first()
    if ps and ps.status == "paid":
        return "skipped_paid", ps
    data = calculate_payroll(emp, year, month)
    created = ps is None
    if created:
        ps = Payslip(employee_id=emp.id, month=month, year=year)
        db.session.add(ps)
    apply_payslip_data(ps, data)
    ps.status = "generated"
    ps.generated_at = datetime.utcnow()
    return ("created" if created else "updated"), ps


def refresh_existing_payslips(emp, months):
    """When attendance changes: for any (year, month) whose payslip already exists
    and is NOT PAID, immediately recalculate it from the current attendance/salary.
    Does NOT CREATE a new payslip (only updates existing ones). The caller commits.
    Returns (updated, skipped_paid)."""
    updated = skipped = 0
    for (y, m) in months:
        ps = Payslip.query.filter_by(employee_id=emp.id, month=m, year=y).first()
        if ps is None:
            continue
        if ps.status == "paid":
            skipped += 1
            continue
        apply_payslip_data(ps, calculate_payroll(emp, y, m))
        ps.generated_at = datetime.utcnow()
        updated += 1
    return updated, skipped


@app.route("/admin/payroll", methods=["GET", "POST"])
@login_required
def payroll():
    admin_required()
    today = date.today()
    # Defensive parse: bad/edited query params should not 500 the page.
    try:
        year = int(request.values.get("year", today.year))
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(request.values.get("month", today.month))
    except (TypeError, ValueError):
        month = today.month
    if not (1 <= month <= 12):
        month = today.month
    if not (2000 <= year <= 2100):
        year = today.year

    if request.method == "POST" and request.form.get("action") == "generate":
        # Guard: never generate payslips for a FUTURE month. Those days haven't
        # happened yet, so (with "Unmarked = Present") everyone would wrongly get
        # full pay. Only the current month and past months can be generated.
        if (year, month) > (today.year, today.month):
            flash(f"Cannot generate payslips for {calendar.month_name[month]} {year} — "
                  "it is a future month. You can generate it once the month has started "
                  "and timesheets are filled.", "warning")
            return redirect(url_for("payroll", year=year, month=month))
        # Safety snapshot before this bulk write (payslips get created/overwritten).
        create_backup("pre-payroll")
        emps = Employee.query.filter_by(role="employee", active=True).all()
        created = 0
        for emp in emps:
            status, _ = regenerate_payslip(emp, year, month)
            if status in ("created", "updated"):
                created += 1
        db.session.commit()
        log_action("payroll.generate", "payroll",
                   detail=f"{created} payslip(s) for {calendar.month_name[month]} {year}")
        flash(f"{created} payslip(s) generated/updated.", "success")
        return redirect(url_for("payroll", year=year, month=month))

    # Show every active employee (so newly added ones appear immediately),
    # plus anyone who already has a slip this month (e.g. left mid-month).
    slip_map = {ps.employee_id: ps for ps in
                Payslip.query.filter_by(month=month, year=year).all()}
    emps = Employee.query.filter_by(role="employee", active=True).order_by(Employee.name).all()
    rows = [(emp, slip_map.get(emp.id)) for emp in emps]
    seen = {emp.id for emp in emps}
    for eid, ps in slip_map.items():
        if eid not in seen and ps.employee:
            rows.append((ps.employee, ps))
    rows.sort(key=lambda r: r[0].name.lower())

    # That month's ad-hoc earnings (Bonus/Allowance) for each employee
    adj_map = {}
    for a in PayrollAdjustment.query.filter_by(year=year, month=month).order_by(
            PayrollAdjustment.id).all():
        adj_map.setdefault(a.employee_id, []).append(a)

    return render_template("payroll.html", rows=rows, year=year, month=month,
                           today=today, auto_email=(get_setting("auto_email", "0") == "1"),
                           adj_map=adj_map, adj_labels=ADJUSTMENT_LABELS)


@app.route("/admin/payroll/adjustment/add", methods=["POST"])
@login_required
def add_adjustment():
    admin_required()
    try:
        emp_id = int(request.form.get("employee_id"))
        year = int(request.form.get("year"))
        month = int(request.form.get("month"))
    except (TypeError, ValueError):
        flash("Invalid request (bad employee/period).", "danger")
        return redirect(url_for("payroll"))
    emp = db.session.get(Employee, emp_id) or abort(404)

    label = (request.form.get("label") or "").strip()
    if label == "Other":
        label = (request.form.get("label_custom") or "").strip()
    try:
        amount = round(float(request.form.get("amount") or 0), 2)
    except ValueError:
        amount = 0.0
    if not label or amount <= 0:
        flash("Both a label and an amount (greater than 0) are required.", "warning")
        return redirect(url_for("payroll", year=year, month=month))

    adj = PayrollAdjustment(
        employee_id=emp_id, year=year, month=month, label=label, amount=amount,
        taxable=bool(request.form.get("taxable")),
        note=(request.form.get("note") or "").strip())
    db.session.add(adj)
    db.session.flush()

    status, _ = regenerate_payslip(emp, year, month)
    db.session.commit()
    log_action("payroll.adjustment_add", "employee", emp_id, emp.name,
               f"+{label} INR {money(amount)} for {calendar.month_name[month]} {year}")
    if status == "skipped_paid":
        flash(f"'{label}' INR {money(amount)} added, but the payslip is PAID — "
              "to update the amount, click 'Unmark Paid' first.", "warning")
    else:
        flash(f"'{label}' INR {money(amount)} added. Payslip updated.", "success")
    return redirect(url_for("payroll", year=year, month=month))


@app.route("/admin/payroll/adjustment/<int:adj_id>/delete", methods=["POST"])
@login_required
def delete_adjustment(adj_id):
    admin_required()
    adj = db.session.get(PayrollAdjustment, adj_id) or abort(404)
    emp = db.session.get(Employee, adj.employee_id)
    year, month, label = adj.year, adj.month, adj.label
    db.session.delete(adj)
    db.session.flush()

    status = "no_change"
    if emp:
        status, _ = regenerate_payslip(emp, year, month)
    db.session.commit()
    log_action("payroll.adjustment_delete", "employee", adj.employee_id,
               emp.name if emp else "", f"-{label} for {calendar.month_name[month]} {year}")
    if status == "skipped_paid":
        flash(f"'{label}' removed, but the payslip is PAID — to update the amount, "
              "click 'Unmark Paid' first.", "warning")
    else:
        flash(f"'{label}' removed. Payslip updated.", "info")
    return redirect(url_for("payroll", year=year, month=month))


@app.route("/admin/payroll/<int:ps_id>/paid", methods=["POST"])
@login_required
def mark_paid(ps_id):
    admin_required()
    ps = db.session.get(Payslip, ps_id) or abort(404)
    ps.status = "paid"
    # Payment date (admin may provide one, otherwise today)
    pdate = request.form.get("payment_date", "").strip()
    try:
        ps.paid_at = datetime.strptime(pdate, "%Y-%m-%d") if pdate else datetime.utcnow()
    except ValueError:
        ps.paid_at = datetime.utcnow()
    ps.payment_ref = request.form.get("payment_ref", "").strip()
    ps.payment_mode = request.form.get("payment_mode", "").strip()

    # Optional proof screenshot upload
    file = request.files.get("payment_proof")
    if file and file.filename:
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext in {"png", "jpg", "jpeg", "pdf"}:
            fname = f"proof_{ps.id}_{ps.month}_{ps.year}.{ext}"
            file.save(os.path.join(PROOF_DIR, fname))
            ps.payment_proof = fname
        else:
            flash("Proof file must be PNG/JPG/PDF. Skipped.", "warning")

    db.session.commit()
    log_action("payslip.paid", "payslip", ps.id,
               f"{ps.employee.name if ps.employee else ''} {calendar.month_name[ps.month]} {ps.year}",
               f"Net INR {money(ps.net)}"
               + (f", {ps.payment_mode}" if ps.payment_mode else "")
               + (f", Ref {ps.payment_ref}" if ps.payment_ref else "")
               + (f", paid {ps.paid_at.strftime('%d-%b-%Y')}" if ps.paid_at else ""))
    flash("Marked as Paid.", "success")
    # Auto-email if enabled in Settings
    if get_setting("auto_email", "0") == "1":
        ok, msg = send_payslip_email(ps)
        flash(msg, "success" if ok else "warning")
    return redirect(url_for("payroll", year=ps.year, month=ps.month))


@app.route("/admin/payroll/<int:ps_id>/unpaid", methods=["POST"])
@login_required
def unmark_paid(ps_id):
    """Revert the 'Paid' status back to 'Generated' (if it was marked by mistake)."""
    admin_required()
    ps = db.session.get(Payslip, ps_id) or abort(404)
    ps.status = "generated"
    ps.paid_at = None
    ps.payment_ref = ""
    ps.payment_mode = ""
    # also remove the uploaded proof screenshot (if any)
    if ps.payment_proof:
        try:
            os.remove(os.path.join(PROOF_DIR, ps.payment_proof))
        except OSError:
            pass
        ps.payment_proof = ""
    db.session.commit()
    log_action("payslip.unpaid", "payslip", ps.id,
               f"{ps.employee.name if ps.employee else ''} {calendar.month_name[ps.month]} {ps.year}",
               "Reverted Paid -> Generated")
    flash("Payment reverted — status is now Generated.", "info")
    return redirect(url_for("payroll", year=ps.year, month=ps.month))


@app.route("/admin/payroll/<int:ps_id>/proof")
@login_required
def payment_proof(ps_id):
    admin_required()
    ps = db.session.get(Payslip, ps_id) or abort(404)
    if not ps.payment_proof:
        abort(404)
    return send_from_directory(PROOF_DIR, ps.payment_proof)


@app.route("/admin/payroll/<int:ps_id>/email", methods=["POST"])
@login_required
def email_payslip(ps_id):
    admin_required()
    ps = db.session.get(Payslip, ps_id) or abort(404)
    ok, msg = send_payslip_email(ps)
    if ok:
        log_action("payslip.email", "payslip", ps.id,
                   f"{ps.employee.name if ps.employee else ''} {calendar.month_name[ps.month]} {ps.year}",
                   msg)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("payroll", year=ps.year, month=ps.month))


# ---------------------------------------------------------------------------
# Payroll export (Excel / CSV) - monthly register + bank-transfer sheet
# ---------------------------------------------------------------------------
def _payroll_export_rows(year, month, kind):
    """Return (title, headers, rows, money_cols) for the requested export.
    rows: list of lists (cell values). money_cols: indexes formatted as currency."""
    slips = (Payslip.query.filter_by(year=year, month=month)
             .join(Employee, Payslip.employee_id == Employee.id)
             .order_by(Employee.name).all())
    period = f"{calendar.month_name[month]} {year}"
    if kind == "bank":
        headers = ["Emp Code", "Name", "Bank", "Account No", "IFSC", "Net Pay (INR)"]
        money_cols = [5]
        rows = []
        total = 0.0
        for ps in slips:
            e = ps.employee
            rows.append([e.emp_code, e.name, e.bank_name or "", e.bank_account or "",
                         e.ifsc or "", round(ps.net or 0, 2)])
            total += ps.net or 0
        if rows:
            rows.append(["", "", "", "", "TOTAL", round(total, 2)])
        return (f"Bank Transfer Sheet - {period}", headers, rows, money_cols)

    # default: full payroll register
    headers = ["Emp Code", "Name", "Department", "Designation", "PAN",
               "Bank", "Account No", "IFSC", "Gross (INR)", "Per Day",
               "Present", "Paid Leave", "Half Days", "Absent/LOP",
               "Deduction (INR)", "Net Pay (INR)", "Status", "Paid On"]
    money_cols = [8, 9, 14, 15]
    rows = []
    tot_gross = tot_ded = tot_net = 0.0
    for ps in slips:
        e = ps.employee
        rows.append([
            e.emp_code, e.name, e.department or "", e.designation or "", e.pan or "",
            e.bank_name or "", e.bank_account or "", e.ifsc or "",
            round(ps.gross or 0, 2), round(ps.per_day or 0, 2),
            ps.present_days or 0, ps.paid_leave_days or 0, ps.half_days or 0,
            ps.absent_days or 0, round(ps.deduction or 0, 2), round(ps.net or 0, 2),
            "PAID" if ps.status == "paid" else "Generated",
            ps.paid_at.strftime("%d-%b-%Y") if ps.paid_at else "",
        ])
        tot_gross += ps.gross or 0
        tot_ded += ps.deduction or 0
        tot_net += ps.net or 0
    if rows:
        total_row = [""] * len(headers)
        total_row[7] = "TOTAL"
        total_row[8] = round(tot_gross, 2)
        total_row[14] = round(tot_ded, 2)
        total_row[15] = round(tot_net, 2)
        rows.append(total_row)
    return (f"Payroll Register - {period}", headers, rows, money_cols)


def _build_xlsx(title, headers, rows, money_cols):
    """Formatted .xlsx bytes via openpyxl. Raises ImportError if unavailable."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Payroll"
    navy = PatternFill("solid", fgColor="14285A")
    ws.append([COMPANY_NAME])
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14, color="14285A")
    ws["A2"].font = Font(bold=True, size=11, color="555555")
    ws.append([])
    header_row_idx = ws.max_row + 1
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row_idx, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = navy
        cell.alignment = Alignment(horizontal="center")
    money_set = set(money_cols)
    for r in rows:
        ws.append(r)
        excel_row = ws.max_row
        is_total = any(str(v) == "TOTAL" for v in r)
        for ci in range(len(headers)):
            cell = ws.cell(row=excel_row, column=ci + 1)
            if isinstance(r[ci], str):
                cell.data_type = "s"
            if ci in money_set and isinstance(r[ci], (int, float)):
                cell.number_format = '#,##0.00'
            if is_total:
                cell.font = Font(bold=True)
    # column widths
    for c in range(1, len(headers) + 1):
        width = max(len(str(headers[c - 1])) + 2,
                    *(len(str(r[c - 1])) + 2 for r in rows)) if rows else len(str(headers[c - 1])) + 2
        ws.column_dimensions[get_column_letter(c)].width = min(max(width, 10), 40)
    ws.freeze_panes = ws.cell(row=header_row_idx + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_csv(title, headers, rows):
    """CSV bytes (opens directly in Excel). Dependency-free fallback."""
    sio = io.StringIO()
    w = csv.writer(sio)
    w.writerow([COMPANY_NAME])
    w.writerow([title])
    w.writerow([])
    w.writerow(headers)
    for r in rows:
        w.writerow([
            "'" + value
            if isinstance(value, str)
            and (value.startswith(("\t", "\r", "\n"))
                 or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")))
            else value
            for value in r
        ])
    return sio.getvalue().encode("utf-8-sig")   # BOM so Excel detects UTF-8


@app.route("/admin/payroll/export")
@login_required
def payroll_export():
    admin_required()
    today = date.today()
    try:
        year = int(request.args.get("year", today.year))
        month = int(request.args.get("month", today.month))
    except (TypeError, ValueError):
        year, month = today.year, today.month
    kind = request.args.get("kind", "register")
    if kind not in ("register", "bank"):
        kind = "register"
    fmt = request.args.get("fmt", "xlsx").lower()

    title, headers, rows, money_cols = _payroll_export_rows(year, month, kind)
    if not rows:
        flash(f"No payslips for {calendar.month_name[month]} {year} to export. "
              "Generate payroll first.", "warning")
        return redirect(url_for("payroll", year=year, month=month))

    base = f"{'bank_transfer' if kind == 'bank' else 'payroll'}_{year}_{month:02d}"
    if fmt == "csv":
        data = _build_csv(title, headers, rows)
        mimetype, ext = "text/csv", "csv"
    else:
        try:
            data = _build_xlsx(title, headers, rows, money_cols)
            mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = "xlsx"
        except ImportError:
            data = _build_csv(title, headers, rows)
            mimetype, ext = "text/csv", "csv"
            flash("Excel library not available — exported as CSV (opens in Excel).", "info")

    log_action("payroll.export", "payroll",
               target_label=f"{kind} {calendar.month_name[month]} {year}",
               detail=f"{len(rows)} row(s), {ext}")
    return send_file(io.BytesIO(data), mimetype=mimetype, as_attachment=True,
                     download_name=f"{base}.{ext}")


@app.route("/payslip/<int:ps_id>")
@login_required
def view_payslip(ps_id):
    ps = db.session.get(Payslip, ps_id) or abort(404)
    if current_user.role != "admin" and ps.employee_id != current_user.id:
        abort(403)
    snap, company, d = ps_context(ps)
    has_logo = bool(logo_file())
    return render_template("payslip_view.html", ps=ps, d=d, emp=snap, company=company,
                           net_words=rupees_in_words(ps.net), has_logo=has_logo)


@app.route("/payslip/<int:ps_id>/pdf")
@login_required
def payslip_pdf(ps_id):
    ps = db.session.get(Payslip, ps_id) or abort(404)
    if current_user.role != "admin" and ps.employee_id != current_user.id:
        abort(403)
    path = generate_pdf(ps)
    return send_file(path, as_attachment=True,
                     download_name=f"payslip_{ps.employee.emp_code}_{ps.month}_{ps.year}.pdf")


# ---------------------------------------------------------------------------
# Employee routes
# ---------------------------------------------------------------------------
@app.route("/me/attendance", methods=["GET", "POST"])
@login_required
def my_attendance():
    allow_weekend = get_setting("allow_weekend", "0") == "1"
    # which week to show — the week param, or month/year filter, otherwise this week
    ref = request.values.get("week")
    month_p = request.values.get("month")
    year_p = request.values.get("year")
    if ref:
        ref_date = datetime.strptime(ref, "%Y-%m-%d").date()
    elif month_p and year_p:
        try:
            ref_date = date(int(year_p), int(month_p), 1)
        except (ValueError, TypeError):
            ref_date = date.today()
    else:
        ref_date = date.today()
    days = week_dates(ref_date, 7 if allow_weekend else 5)

    # That week's holidays (auto-paid, the employee does not fill them)
    hol = {h.date: h.name
           for h in Holiday.query.filter(Holiday.date.in_(days)).all()}

    if request.method == "POST":
        for d in days:
            iso = d.isoformat()
            # Holiday or (weekend when not allowed) -> skip, auto-handled
            if d in hol:
                continue
            if d.weekday() >= 5 and not allow_weekend:
                continue
            status = request.form.get(f"status_{iso}")
            if not status:
                continue
            # On a weekend only work-statuses are valid (overtime)
            if d.weekday() >= 5 and status not in WEEKEND_STATUSES:
                continue
            rec = Attendance.query.filter_by(employee_id=current_user.id, date=d).first()
            if rec and rec.approved:
                continue  # an approved entry is locked
            if rec is None:
                rec = Attendance(employee_id=current_user.id, date=d)
                db.session.add(rec)
            rec.status = status
            # hours (only for working statuses; leave/absent = 0)
            try:
                hrs = float(request.form.get(f"hours_{iso}") or 0)
            except ValueError:
                hrs = 0.0
            rec.hours = hrs if status in HOURS_STATUSES else 0.0
            rec.note = request.form.get(f"note_{iso}", "").strip()
            rec.approved = False
            rec.filled_at = datetime.utcnow()
        db.session.commit()
        flash("Timesheet saved. The admin will approve it now.", "success")
        return redirect(url_for("my_attendance", week=days[0].isoformat()))

    existing = {
        a.date: a
        for a in Attendance.query.filter(
            Attendance.employee_id == current_user.id,
            Attendance.date.in_(days),
        ).all()
    }
    prev_week = (days[0] - timedelta(days=7)).isoformat()
    next_week = (days[0] + timedelta(days=7)).isoformat()
    full_day = float(get_setting("full_day_hours", "8") or 8)
    return render_template("my_attendance.html", days=days, existing=existing,
                           prev_week=prev_week, next_week=next_week, today=date.today(),
                           full_day=full_day, lv=leave_summary(current_user),
                           holidays=hol, allow_weekend=allow_weekend,
                           sel_month=days[3].month, sel_year=days[3].year)


@app.route("/me/payslips")
@login_required
def my_payslips():
    slips = (
        Payslip.query.filter_by(employee_id=current_user.id)
        .order_by(Payslip.year.desc(), Payslip.month.desc())
        .all()
    )
    return render_template("my_payslips.html", slips=slips)


# ---------------------------------------------------------------------------
# PDF generation (fpdf2)
# ---------------------------------------------------------------------------
def generate_pdf(ps):
    from fpdf import FPDF

    snap, company, d = ps_context(ps)
    NAVY = (20, 40, 90)
    LIGHT = (233, 237, 246)
    GREY = (120, 120, 120)

    # Trainee / intern / probation slips are formatted differently: they show a
    # "Stipend Slip" title, no CL/EL leave table (no paid leave during training),
    # and a clear policy note. Employment type is read from the frozen snapshot
    # (falls back to the live employee for older payslips without it).
    etype = (snap.get("employment_type")
             or (ps.employee.employment_type if ps.employee else "") or "").strip().lower()
    is_trainee = etype in NO_LEAVE_TYPES
    doc_label = "Stipend Slip" if is_trainee else "Payslip"
    pay_label = "NET STIPEND" if is_trainee else "NET PAY"

    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(12, 12, 12)
    W = pdf.w - 24  # usable width

    # ---------------- Header (simple, centered) ----------------
    # Logo centered at the top (if set) - fit width by aspect ratio so it isn't cut off
    logo_path = payslip_logo_file()
    if logo_path:
        try:
            logo_h = 15  # mm
            logo_w = logo_h * 3  # fallback aspect
            try:
                from PIL import Image
                with Image.open(logo_path) as im:
                    iw, ih = im.size
                    if ih:
                        logo_w = logo_h * (iw / ih)
            except Exception:
                pass
            logo_w = min(logo_w, 70)  # zyada bada na ho
            pdf.image(logo_path, x=(pdf.w - logo_w) / 2, y=pdf.get_y(), h=logo_h)
            pdf.ln(logo_h + 2)
        except Exception:
            pass

    # Company name - CENTER
    pdf.set_text_color(*NAVY)
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 9, company.get("name", COMPANY_NAME), ln=1, align="C")

    # Address + PAN/GSTIN - center, grey
    pdf.set_text_color(*GREY)
    pdf.set_font("Helvetica", "", 8)
    addr = (company.get("address", "") or "").strip()
    if addr:
        pdf.cell(0, 4, addr, ln=1, align="C")
    meta = []
    if company.get("pan"):
        meta.append("PAN: " + company["pan"])
    if company.get("gstin"):
        meta.append("GSTIN: " + company["gstin"])
    if meta:
        pdf.cell(0, 4, "   |   ".join(meta), ln=1, align="C")

    # Separator line
    pdf.ln(1)
    pdf.set_draw_color(*NAVY)
    pdf.set_line_width(0.5)
    pdf.line(12, pdf.get_y(), 12 + W, pdf.get_y())
    pdf.ln(3)
    pdf.set_text_color(0, 0, 0)

    # ---------------- Title ----------------
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_fill_color(*LIGHT)
    period = f"{calendar.month_name[ps.month]} {ps.year}"
    pdf.cell(0, 8, f"{doc_label} for the month of {period}", ln=1, align="C", fill=True)
    if is_trainee:
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.set_text_color(*GREY)
        pdf.cell(0, 5, "Trainee / Intern - stipend during training period", ln=1, align="C")
        pdf.set_text_color(0, 0, 0)
    pdf.ln(2)

    # ---------------- Employee details box ----------------
    col = W / 2

    def kv(label, value):
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(28, 6, label + ":")
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(col - 28, 6, str(value or "-"))

    left = [
        ("Name", snap.get("name")),
        ("Emp Code", snap.get("emp_code")),
        ("Designation", snap.get("designation")),
        ("Department", snap.get("department")),
        ("PAN", snap.get("pan")),
        ("UAN", snap.get("uan")),
    ]
    right = [
        ("Date of Joining", snap.get("joining_date")),
        ("Bank", snap.get("bank_name")),
        ("Bank A/C", snap.get("bank_account")),
        ("IFSC", snap.get("ifsc")),
        ("Paid Days", round((d.get("days_in_month", 0) or 0) - (d.get("absent_days", 0) or 0) - 0.5 * (d.get("half_days", 0) or 0), 1)),
        ("Status", "PAID" if ps.status == "paid" else "Generated"),
    ]
    y0 = pdf.get_y()
    for lbl, val in left:
        pdf.set_x(12)
        kv(lbl, val)
        pdf.ln(6)
    y1 = pdf.get_y()
    pdf.set_y(y0)
    for lbl, val in right:
        pdf.set_x(12 + col)
        kv(lbl, val)
        pdf.ln(6)
    pdf.set_y(max(y1, pdf.get_y()))
    if snap.get("address"):
        pdf.set_x(12)
        kv("Address", snap.get("address"))
        pdf.ln(7)
    else:
        pdf.ln(1)

    # ---------------- Attendance summary ----------------
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(*LIGHT)
    pdf.cell(0, 7, "  Attendance Summary", ln=1, fill=True)
    pdf.set_font("Helvetica", "", 9)
    summ = [
        ("Total Days", d.get("days_in_month")),
        ("Present", d.get("present_days")),
        ("Paid Leave", d.get("paid_leave_days")),
        ("Week-off", d.get("weekoff_days")),
        ("Holidays", d.get("holiday_days")),
        ("Half Days", d.get("half_days")),
        ("Absent/LOP", d.get("absent_days")),
        ("Overtime", d.get("overtime_days", 0)),
        ("Total Hours", d.get("total_hours", 0)),
    ]
    cw = W / 4
    for i, (k, v) in enumerate(summ):
        pdf.cell(cw, 6, f"{k}: {v}")
        if i % 4 == 3:
            pdf.ln(6)
    pdf.ln(8)

    # ---------------- Leave balance (opening / closing) ----------------
    lv = d.get("leave")
    if is_trainee:
        # Trainees/interns get no paid leave -> show the policy note instead of a
        # CL/EL table (which would be misleading).
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_fill_color(*LIGHT)
        pdf.cell(0, 7, "  Leave", ln=1, fill=True)
        pdf.set_font("Helvetica", "I", 9)
        pdf.multi_cell(0, 5, "  As per company policy, trainees / interns are not entitled to paid "
                             "leave (CL / EL) during the training period. Any day not worked is "
                             "unpaid (no stipend for that day).")
        pdf.ln(4)
    elif lv:
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_fill_color(*LIGHT)
        pdf.cell(0, 7, f"  Leave Balance  ({lv.get('cycle_label', '')})", ln=1, fill=True)
        pdf.set_font("Helvetica", "B", 9)
        c1, c2, c3, c4 = W * 0.34, W * 0.22, W * 0.22, W * 0.22
        pdf.cell(c1, 6, "  Type", border=1)
        pdf.cell(c2, 6, "Opening", border=1, align="C")
        pdf.cell(c3, 6, "Taken", border=1, align="C")
        pdf.cell(c4, 6, "Closing", border=1, align="C", ln=1)
        pdf.set_font("Helvetica", "", 9)
        for label, o, t, c in [
            ("  Casual Leave (CL)", lv.get("open_cl", 0), lv.get("cl_taken", 0), lv.get("close_cl", 0)),
            ("  Earned Leave (EL)", lv.get("open_el", 0), lv.get("el_taken", 0), lv.get("close_el", 0)),
        ]:
            pdf.cell(c1, 6, label, border=1)
            pdf.cell(c2, 6, str(o), border=1, align="C")
            pdf.cell(c3, 6, str(t), border=1, align="C")
            pdf.cell(c4, 6, str(c), border=1, align="C", ln=1)
        pdf.ln(6)

    # ---------------- Earnings / Deductions ----------------
    half = W / 2
    amt_w = 30
    lab_w = half - amt_w
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(*LIGHT)
    pdf.cell(half, 7, "  Earnings", border=1, fill=True)
    pdf.cell(half, 7, "  Deductions", border=1, fill=True, ln=1)

    pdf.set_font("Helvetica", "", 9)

    def row(l_label, l_amt, r_label, r_amt):
        pdf.cell(lab_w, 6, "  " + l_label, border="L")
        pdf.cell(amt_w, 6, money(l_amt) if l_amt != "" else "", border="R", align="R")
        pdf.cell(lab_w, 6, "  " + r_label, border="L")
        pdf.cell(amt_w, 6, money(r_amt) if r_amt != "" else "", border="R", align="R", ln=1)

    if is_trainee:
        base_stipend = round((snap.get("basic", 0) or 0) + (snap.get("hra", 0) or 0)
                             + (snap.get("allowances", 0) or 0), 2)
        row("Stipend", base_stipend, "Absence (unpaid)", ps.deduction)
        for x in (snap.get("extra_earnings") or []):
            row(x.get("label", "Special Allowance"), x.get("amount", 0), "", "")
    else:
        row("Basic", snap.get("basic", 0), "Absence / LOP", ps.deduction)
        row("HRA", snap.get("hra", 0), "", "")
        row("Allowances", snap.get("allowances", 0), "", "")
        for x in (snap.get("extra_earnings") or []):
            row(x.get("label", "Special Allowance"), x.get("amount", 0), "", "")

    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(lab_w, 7, "  Gross Earnings", border=1)
    pdf.cell(amt_w, 7, money(ps.gross), border=1, align="R")
    pdf.cell(lab_w, 7, "  Total Deductions", border=1)
    pdf.cell(amt_w, 7, money(ps.deduction), border=1, align="R", ln=1)
    pdf.ln(4)

    # ---------------- Net pay ----------------
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_fill_color(*NAVY)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 10, f"  {pay_label} :  INR {money(ps.net)}", ln=1, fill=True)
    pdf.set_text_color(0, 0, 0)
    pdf.set_font("Helvetica", "I", 9)
    pdf.multi_cell(0, 6, "  Amount in words: " + rupees_in_words(ps.net))
    pdf.ln(1)

    # Payment details (if paid)
    if ps.status == "paid":
        bits = []
        if ps.paid_at:
            bits.append("Paid on " + ps.paid_at.strftime("%d-%b-%Y"))
        if ps.payment_mode:
            bits.append("via " + ps.payment_mode)
        if ps.payment_ref:
            bits.append("Ref/UTR: " + ps.payment_ref)
        if bits:
            pdf.set_font("Helvetica", "B", 9)
            pdf.set_text_color(0, 110, 0)
            pdf.cell(0, 6, "  " + "  |  ".join(bits), ln=1)
            pdf.set_text_color(0, 0, 0)
    pdf.ln(2)

    # ---------------- Footer ----------------
    pdf.set_font("Helvetica", "I", 7.5)
    pdf.set_text_color(*GREY)
    # Document date follows the payment date once paid (company may pay early/late),
    # so a paid payslip never shows a "generated" date that is after the paid date.
    doc_date = ps.paid_at if (ps.status == "paid" and ps.paid_at) else ps.generated_at
    pdf.cell(0, 4, f"Per-day rate: INR {money(ps.per_day)} (Gross / {d.get('days_in_month')} days)"
                    f"   |   Generated on {doc_date.strftime('%d-%b-%Y')}", ln=1)
    pdf.cell(0, 4, "This is a computer-generated payslip and does not require a signature.", ln=1)

    out_path = os.path.join(PAYSLIP_DIR,
                            f"payslip_{snap.get('emp_code','EMP')}_{ps.month}_{ps.year}.pdf")
    pdf.output(out_path)
    return out_path


# ---------------------------------------------------------------------------
# HR Letters (offer / appointment / confirmation / experience, etc.)
# ---------------------------------------------------------------------------
LETTER_TYPES = [
    ("trainee_offer", "Trainee Offer Letter"),
    ("offer", "Employment Offer Letter"),
    ("appointment", "Appointment Letter"),
    ("confirmation", "Confirmation Letter"),
    ("experience", "Experience / Relieving Letter"),
]
LETTER_TITLES = dict(LETTER_TYPES)


def letter_signatory():
    return (get_setting("letter_signatory_name", "Santosh Kumar Singh"),
            get_setting("letter_signatory_designation", "Partner"))


def _num(v, d=0.0):
    try:
        return float(str(v).replace(",", "").strip() or d)
    except (TypeError, ValueError):
        return d


def _amt(v):
    try:
        return f"{int(round(_num(v))):,}"
    except Exception:
        return str(v)


def _fmt_date(s):
    s = (s or "").strip()
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return s or "____"


def _lines(s):
    return [ln.strip() for ln in (s or "").splitlines() if ln.strip()]


def _sal(emp):
    return "Ms." if (emp.gender or "").strip().lower().startswith("f") else "Mr."


def _guardian(emp):
    if emp.father_name:
        return f"S/O {emp.father_name}"
    if emp.mother_name:
        return f"D/O {emp.mother_name}"
    return ""


def _isod(d):
    return d.strftime("%Y-%m-%d") if d else ""


def _lf(name, label, kind, value, help=""):
    return {"name": name, "label": label, "kind": kind,
            "value": "" if value is None else str(value), "help": help}


def _position_for(emp, ltype):
    if emp is None:
        return {"trainee_offer": "Trainee", "offer": "Junior Data Engineer"}.get(ltype, "Data Engineer")
    return emp.designation or {"trainee_offer": "Trainee",
                               "offer": "Junior Data Engineer"}.get(ltype, "Data Engineer")


def letter_subject(emp, ltype):
    pos = _position_for(emp, ltype)
    return {
        "trainee_offer": "Sub: Letter of Traineeship",
        "offer": f"Sub: Offer of Employment - {pos}",
        "appointment": f"Sub: Letter of Appointment - {pos}",
        "confirmation": f"Sub: Confirmation of Employment - {pos}",
        "experience": "Sub: Experience & Relieving Certificate",
    }.get(ltype, "")


def default_letter_body(emp, ltype):
    """Build the default, fully-editable letter body (plain text, paragraphs
    separated by a blank line). The admin can freely edit this before sending."""
    cname = company_snapshot().get("name", COMPANY_NAME)
    name = emp.name if emp else "the candidate"
    sal = _sal(emp) if emp else "Mr./Ms."
    pos = _position_for(emp, ltype)
    reporting = (emp.reporting_manager if emp and emp.reporting_manager
                 else "Santosh Kumar Singh, Partner")
    start = _fmt_date(_isod(emp.joining_date)) if emp and emp.joining_date else "____"

    if ltype == "trainee_offer":
        stipend = int(round((emp.basic if emp and emp.basic else 5000)))
        team = f"{(emp.designation if emp and emp.designation else 'Data Engineer')} team"
        return "\n\n".join([
            "This is in reference to your application and the subsequent discussions you had with "
            "us. We are pleased to inform you that it has been decided to engage you as a Trainee "
            f"with effect from {start} in our Company on the following terms and conditions:",
            f"1. Duties: You shall be a part of the {team} of our Company and shall be responsible "
            "for the development of the application software and other tasks assigned to you from "
            "time to time.",
            f"2. Stipend: During the period of training, you will be paid a stipend of "
            f"Rs {stipend:,}/- per month. You will not be paid any stipend for the period you do "
            "not report to office. As per our office norms, the stipend will be paid on the 5th of "
            "every month.",
            "3. Training Period: The training will be for a period of 12 months and will come to an "
            "automatic end on the expiry of the said period. The management may, at its sole "
            "discretion, withdraw the facility and discontinue the training at any time without "
            "assigning any reason and/or notice. The period may also be extended by mutual consent. "
            "On completion of this training the Company shall not be liable to provide you with any "
            "employment, as this training is arranged solely for the purpose of providing training "
            "on mutual benefit.",
            "4. Leave: As a Trainee you are not entitled to any paid leave during the training "
            "period. Any day on which you do not report to office will be treated as leave without "
            "stipend.",
            f"5. Reporting: You shall report to {reporting} for your job functions.",
            "6. Confidentiality: You shall maintain complete confidentiality of your job-related "
            "activities. You shall not divulge any affairs of the Company to any person, firm or "
            "company without the prior written consent of the Company, nor use any information "
            "which may cause injury or loss to the Company. Breach of confidentiality shall result "
            "in termination of the training.",
            "7. Company Property & Software: You shall not bring any external computer programs or "
            "software into the Company, nor copy any software not belonging to the Company onto "
            "Company computers, nor take copies of the Company's software out of the Company, "
            "whether by physical or electronic means.",
            "8. Full-time Attention: During the period of training you are required to give your "
            "full time and attention to your duties with the Company and shall not engage, directly "
            "or indirectly, in any other employment or activity.",
            "This letter constitutes the contract of training and is being offered to you in "
            "duplicate. Please sign the duplicate copy in token of having understood and accepted "
            "the terms and conditions mentioned above.",
        ])
    if ltype == "offer":
        gross_m = int(round((emp.gross if emp and emp.gross else 16000)))
        ann = gross_m * 12
        return "\n\n".join([
            f"We are pleased to offer you the position of {pos} at {cname} with an effective start "
            f"date of {start}. You will receive a total fixed salary of Rs {ann:,}/- per annum "
            f"(Rs {gross_m:,}/- per month). You will be reporting to {reporting}. The detailed "
            "salary structure is provided in Annexure A below.",
            "As part of your employment you will be eligible for paid Government / National "
            "holidays, 12 business days of paid leave per year and 3 sick days per year.",
            "Your employment is contingent upon the accuracy of the information provided in your "
            "application and your agreement to the Company's confidentiality and non-compete "
            "policies.",
            "If at any time you wish to terminate your employment, a minimum of 60 days' written "
            "notice will be required, and you will be expected to complete transition activities "
            "appropriately during this period. Company personnel policies and handbooks do not by "
            "themselves constitute an employment contract, and the Company may amend these "
            "policies from time to time.",
            "If the terms of this letter are acceptable to you, please sign and date this letter "
            "and return a copy to us. We look forward to a mutually rewarding association.",
        ])
    if ltype == "appointment":
        sal_m = int(round((emp.gross if emp and emp.gross else 16000)))
        return "\n\n".join([
            "With reference to your application and subsequent discussions, we are pleased to "
            f"appoint you as {pos} at {cname} with effect from {start} on the following terms and "
            "conditions:",
            f"1. Remuneration: Your consolidated salary will be Rs {sal_m:,}/- per month, subject "
            "to statutory deductions and taxes as applicable under law.",
            "2. Probation: You will be on probation for a period of 6 months from your date of "
            "joining. On satisfactory performance, your services will be confirmed in writing.",
            f"3. Duties & Reporting: You shall diligently perform the duties assigned to you and "
            f"shall report to {reporting}. The Company may assign you to any role, location or "
            "project as per business requirements.",
            "4. Notice Period: After confirmation, either party may terminate this employment by "
            "giving 60 days' written notice or salary in lieu thereof. During probation, a shorter "
            "notice as communicated shall apply.",
            "5. Confidentiality & Intellectual Property: You shall maintain strict confidentiality "
            "of all Company and client information. All work product and intellectual property "
            "developed during your employment shall remain the sole property of the Company.",
            "6. Policies: You shall abide by the Company's policies, code of conduct and working "
            "hours, as amended from time to time.",
            "Please sign and return the duplicate copy of this letter as a token of your acceptance "
            "of the above terms and conditions.",
        ])
    if ltype == "confirmation":
        eff = _fmt_date(_isod(date.today()))
        return "\n\n".join([
            "We are pleased to inform you that, based on your performance and conduct, your "
            f"services as {pos} with {cname} are hereby confirmed with effect from {eff}.",
            f"All other terms and conditions of your employment remain unchanged. You will continue "
            f"to report to {reporting}.",
            "We congratulate you on your confirmation and look forward to your continued "
            "contribution to the Company.",
        ])
    if ltype == "experience":
        frm = _fmt_date(_isod(emp.joining_date)) if emp and emp.joining_date else "____"
        to = _fmt_date(_isod((emp.resignation_date if emp and emp.resignation_date else date.today())))
        return "\n\n".join([
            f"This is to certify that {sal} {name} was employed with {cname} as {pos} from {frm} "
            f"to {to}.",
            "During the tenure with us, their conduct and performance were found to be good and "
            "professional.",
            "We wish them all the very best in their future endeavours.",
        ])
    return ""


def letter_fields(emp, ltype):
    """Ordered list of editable fields (auto-filled from the employee) for a type.

    The narrative is a single, fully-editable ``body`` textarea so the admin can
    reword the letter freely before sending. Structural fields (recipient, email,
    subject, signatory and - for the offer - the salary annexure) stay separate so
    the layout and the salary table remain clean."""
    sign_name, sign_desig = letter_signatory()
    addr = (emp.permanent_address or emp.address or "") if emp else ""
    common = [
        _lf("letter_date", "Letter date", "date", _isod(date.today())),
        _lf("salutation", "Salutation", "text", _sal(emp) if emp else "Mr."),
        _lf("recipient_name", "Recipient name", "text", emp.name if emp else "",
            "Name that appears on the letter."),
        _lf("recipient_email", "Recipient email", "text", (emp.email if emp else ""),
            "The letter will be emailed to this address."),
        _lf("guardian", "S/O or D/O (optional)", "text", _guardian(emp) if emp else ""),
        _lf("address", "Address", "textarea", addr),
        _lf("subject", "Subject line", "text", letter_subject(emp, ltype)),
    ]
    if ltype == "offer":
        spec = [
            _lf("include_annexure", "Include salary annexure (Annexure A)", "checkbox", "1"),
            _lf("basic_m", "Basic (monthly INR)", "number", int(round((emp.basic if emp and emp.basic else 8000)))),
            _lf("hra_m", "HRA (monthly INR)", "number", int(round((emp.hra if emp and emp.hra else 4000)))),
            _lf("other_m", "Other allowance (monthly INR)", "number", int(round((emp.allowances if emp and emp.allowances else 4000)))),
            _lf("variable_target_pct", "Variable @Target (%)", "number", 5),
            _lf("variable_stretch_pct", "Variable @Stretch (%)", "number", 10),
        ]
    else:
        spec = []
    body = [
        _lf("body", "Letter body (fully editable)", "textarea",
            default_letter_body(emp, ltype),
            "This is the exact wording that will appear in the letter. Edit freely; "
            "leave a blank line between paragraphs."),
    ]
    tail = [
        _lf("signatory_name", "Signed by (name)", "text", sign_name),
        _lf("signatory_designation", "Signed by (designation)", "text", sign_desig),
        _lf("include_signature", "Print uploaded signature image", "checkbox", "1"),
    ]
    return common + spec + body + tail


def resolve_letter_data(emp, ltype, form):
    """Merge form input over the auto-filled defaults. When form is None the pure
    defaults are returned (used to pre-fill the edit form)."""
    data = {}
    for fld in letter_fields(emp, ltype):
        if form is None:
            data[fld["name"]] = fld["value"]
        elif fld["kind"] == "checkbox":
            data[fld["name"]] = "1" if form.get(fld["name"]) in ("1", "on", "yes", "true") else "0"
        elif fld["kind"] == "textarea":
            data[fld["name"]] = (form.get(fld["name"]) or "").replace("\r\n", "\n").strip()
        else:
            data[fld["name"]] = (form.get(fld["name"]) or "").strip()
    return data


def render_letter_pdf(ltype, dd, out_path):
    """Render a formatted HR letter PDF from the (editable) letter data ``dd`` to
    out_path. The narrative comes entirely from the editable ``body`` text so the
    admin's edits are honoured verbatim. Returns the path."""
    from fpdf import FPDF

    company = company_snapshot()
    cname = company.get("name", COMPANY_NAME)
    NAVY, GREY, LIGHT = (20, 40, 90), (120, 120, 120), (233, 237, 246)

    # Typography: a clean SANS face for the letterhead/labels/tables, and a formal
    # SERIF face (Times New Roman equivalent) for the letter body — the standard
    # combination used on professional company letters. Both are built-in PDF core
    # fonts, so this works identically on local, server and the packaged .exe
    # (no external font files needed).
    SANS, SERIF = "Helvetica", "Times"

    # ---- Repeating letterhead (header) + statutory footer -------------------
    # A professional letter carries the company letterhead at the TOP of EVERY
    # page and a statutory strip + page number at the BOTTOM of every page.
    # Drawing them in FPDF's header()/footer() hooks (auto-called per page) means
    # page 2, 3, ... also get the logo/company block — not just the first page.
    logo_path = payslip_logo_file()
    _addr = (company.get("address", "") or "").strip()
    _meta = []
    if company.get("pan"):
        _meta.append("PAN: " + company["pan"])
    if company.get("gstin"):
        _meta.append("GSTIN: " + company["gstin"])
    _meta_line = "   |   ".join(_meta)
    _footer_line = "    |    ".join([b for b in ([_addr] + _meta) if b])

    class LetterPDF(FPDF):
        def header(self):
            self.set_y(11)
            if logo_path:
                try:
                    lh = 14
                    lw = lh * 3
                    try:
                        from PIL import Image
                        with Image.open(logo_path) as im:
                            iw, ih = im.size
                            if ih:
                                lw = lh * (iw / ih)
                    except Exception:
                        pass
                    lw = min(lw, 55)
                    self.image(logo_path, x=(self.w - lw) / 2, y=self.get_y(), h=lh)
                    self.set_y(self.get_y() + lh + 2)
                except Exception:
                    pass
            self.set_text_color(*NAVY)
            self.set_font(SANS, "B", 18)
            self.cell(0, 8, cname, align="C", new_x="LMARGIN", new_y="NEXT")
            if _addr:
                self.set_text_color(*GREY)
                self.set_font(SANS, "", 8)
                self.cell(0, 4, _addr, align="C", new_x="LMARGIN", new_y="NEXT")
            if _meta_line:
                self.set_text_color(*GREY)
                self.set_font(SANS, "", 8)
                self.cell(0, 4, _meta_line, align="C", new_x="LMARGIN", new_y="NEXT")
            self.ln(1.6)
            y = self.get_y()
            self.set_draw_color(*NAVY)
            self.set_line_width(0.6)
            self.line(self.l_margin, y, self.w - self.r_margin, y)
            self.set_line_width(0.2)
            self.line(self.l_margin, y + 1.0, self.w - self.r_margin, y + 1.0)
            self.ln(7)
            self.set_text_color(0, 0, 0)

        def footer(self):
            self.set_y(-16)
            self.set_draw_color(*NAVY)
            self.set_line_width(0.3)
            self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
            self.ln(1.6)
            if _footer_line:
                self.set_font(SANS, "", 7)
                self.set_text_color(*GREY)
                self.cell(0, 3.6, _footer_line, align="C",
                          new_x="LMARGIN", new_y="NEXT")
            self.set_font(SANS, "", 7)
            self.set_text_color(160, 160, 160)
            self.cell(0, 3.6, f"Page {self.page_no()}", align="C")

    pdf = LetterPDF(format="A4")
    pdf.set_margins(18, 11, 18)
    pdf.set_auto_page_break(auto=True, margin=22)
    pdf.add_page()
    W = pdf.w - 36

    # ---- helpers ----
    # Body copy is set in the serif face (formal-letter standard) and justified;
    # structural labels / section headers use the sans face.
    def para(txt, sp=2.2, style="", size=11):
        pdf.set_font(SERIF, style, size)
        pdf.multi_cell(0, 5.6, txt, align="J")
        if sp:
            pdf.ln(sp)

    def clause(n, title, body):
        pdf.set_font(SERIF, "B", 11)
        pdf.write(5.6, f"{n}. {title}: ")
        pdf.set_font(SERIF, "", 11)
        pdf.write(5.6, body)
        pdf.ln(7)

    def subhead(txt):
        pdf.ln(1)
        pdf.set_font(SANS, "B", 10)
        pdf.set_text_color(*NAVY)
        pdf.set_fill_color(*LIGHT)
        pdf.cell(0, 7, "  " + txt, ln=1, fill=True)
        pdf.set_text_color(0, 0, 0)
        pdf.ln(1.5)

    def bullet(txt):
        pdf.set_font(SERIF, "", 11)
        pdf.multi_cell(0, 5.6, "   -  " + txt, align="J")
        pdf.ln(0.5)

    # ---- Reference (left) + Date (right) — standard on corporate letters ----
    _ini = "".join(w[0] for w in cname.split() if w)[:4].upper() or "DOC"
    _ld = (dd.get("letter_date") or "").replace("-", "")
    ref_no = f"Ref: {_ini}/{ltype.split('_')[0][:3].upper()}/{_ld}" if _ld else ""
    pdf.set_font(SERIF, "", 10.5)
    pdf.cell(W * 0.5, 5.6, ref_no, ln=0)
    pdf.cell(W * 0.5, 5.6, "Date: " + _fmt_date(dd.get("letter_date")), align="R", ln=1)
    pdf.ln(2)

    subject = (dd.get("subject") or "").strip()

    if ltype == "experience":
        pdf.set_font(SERIF, "B", 12)
        pdf.cell(0, 7, "TO WHOMSOEVER IT MAY CONCERN", ln=1, align="C")
        pdf.ln(3)
        if subject:
            pdf.set_font(SERIF, "B", 11)
            pdf.cell(0, 6, subject, ln=1, align="C")
            pdf.ln(2)
    else:
        pdf.set_font(SERIF, "", 11)
        pdf.cell(0, 5.6, "To,", ln=1)
        pdf.set_font(SERIF, "B", 11)
        pdf.cell(0, 5.6, f"{dd.get('salutation','')} {dd.get('recipient_name','')}".strip(), ln=1)
        pdf.set_font(SERIF, "", 11)
        if dd.get("guardian"):
            pdf.cell(0, 5.6, dd["guardian"], ln=1)
        for line in _lines(dd.get("address", "")):
            pdf.cell(0, 5.6, line, ln=1)
        pdf.ln(3)
        if subject:
            pdf.set_font(SERIF, "B", 11)
            pdf.multi_cell(0, 6, subject)
            pdf.ln(2)
        pdf.set_font(SERIF, "", 11)
        pdf.cell(0, 5.6, f"Dear {dd.get('salutation','')} {dd.get('recipient_name','')},".strip(), ln=1)
        pdf.ln(2)

    # ---- Body (admin-editable, with light text formatting) ----
    # Inline: **bold**, __italic__, --underline--, ~~strike~~ (fpdf2 markdown).
    # Line prefixes: "# " => heading, "- "/"* " => bullet, blank line => gap.
    body_text = (dd.get("body", "") or "").replace("\r\n", "\n")
    for raw in body_text.split("\n"):
        line = raw.strip()
        if not line:
            pdf.ln(2.4)
            continue
        if line.startswith("# "):
            pdf.set_font(SANS, "B", 12)
            pdf.set_text_color(*NAVY)
            pdf.multi_cell(0, 6.2, line[2:].strip(), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)
            pdf.ln(1.2)
        elif line.startswith(("- ", "* ")):
            pdf.set_font(SERIF, "", 11)
            pdf.multi_cell(0, 5.6, "   -  " + line[2:].strip(), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font(SERIF, "", 11)
            pdf.multi_cell(0, 5.6, line, markdown=True, align="J",
                           new_x="LMARGIN", new_y="NEXT")

    # ---- Offer salary annexure (auto table from the salary fields) ----
    if ltype == "offer" and (dd.get("include_annexure", "1") or "1") not in ("0", "no", "off", ""):
        bm, hm, om = _num(dd.get("basic_m")), _num(dd.get("hra_m")), _num(dd.get("other_m"))
        tot_m = bm + hm + om
        ann = tot_m * 12
        tpct, spct = _num(dd.get("variable_target_pct")), _num(dd.get("variable_stretch_pct"))
        target, stretch = round(ann * tpct / 100), round(ann * spct / 100)
        ttc = ann + target
        subhead("Annexure A - Salary")

        def mrow(label, m, a, bold=False):
            pdf.set_font(SANS, "B" if bold else "", 9.5)
            if bold:
                pdf.set_fill_color(*LIGHT)
            pdf.cell(W * 0.5, 6.2, "  " + label, border=1, fill=bold)
            pdf.cell(W * 0.25, 6.2, m, border=1, align="R", fill=bold)
            pdf.cell(W * 0.25, 6.2, a, border=1, align="R", ln=1, fill=bold)

        pdf.set_font(SANS, "B", 9.5)
        pdf.set_fill_color(*NAVY)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(W * 0.5, 7, "  Component", border=1, fill=True)
        pdf.cell(W * 0.25, 7, "Monthly (INR)", border=1, align="R", fill=True)
        pdf.cell(W * 0.25, 7, "Annual (INR)", border=1, align="R", fill=True, ln=1)
        pdf.set_text_color(0, 0, 0)
        mrow("Basic", _amt(bm), _amt(bm * 12))
        mrow("HRA", _amt(hm), _amt(hm * 12))
        mrow("Other Allowance", _amt(om), _amt(om * 12))
        mrow("Total Fixed Salary", _amt(tot_m), _amt(ann), bold=True)
        if target or stretch:
            pdf.ln(1)
            mrow(f"Variable @Target ({_amt(tpct)}%)", "-", _amt(target))
            mrow(f"Variable @Stretch ({_amt(spct)}%)", "-", _amt(stretch))
            mrow("Total Target Compensation", "-", _amt(ttc), bold=True)
        pdf.ln(2)
        para("Note: All payments are subject to applicable taxation as per Indian tax laws. The salary "
             "structure is liable to modification from time to time.", size=8.5, style="I")

    # ---- Sign-off ----
    pdf.ln(4)
    pdf.set_font(SERIF, "", 11)
    pdf.cell(0, 5.6, "Best Regards,", ln=1)
    pdf.cell(0, 5.6, f"For {cname}", ln=1)
    # Signature image (above the name) if uploaded and not disabled for this letter
    sig = signature_file()
    if sig and (dd.get("include_signature", "1") or "1") not in ("0", "no", "off", ""):
        try:
            sig_h = 15
            sig_w = sig_h * 3
            try:
                from PIL import Image
                with Image.open(sig) as im:
                    iw, ih = im.size
                    if ih:
                        sig_w = sig_h * (iw / ih)
            except Exception:
                pass
            sig_w = min(sig_w, 55)
            pdf.ln(2)
            pdf.image(sig, x=pdf.get_x(), y=pdf.get_y(), h=sig_h)
            pdf.ln(sig_h + 1)
        except Exception:
            pdf.ln(10)
    else:
        pdf.ln(10)
    pdf.set_font(SERIF, "B", 11)
    pdf.cell(0, 5.6, dd.get("signatory_name", ""), ln=1)
    pdf.set_font(SERIF, "", 10.5)
    if dd.get("signatory_designation"):
        pdf.cell(0, 5.6, dd["signatory_designation"], ln=1)
    pdf.cell(0, 5.6, cname, ln=1)

    if ltype in ("trainee_offer", "offer", "appointment"):
        pdf.ln(10)
        pdf.set_font(SERIF, "", 10.5)
        pdf.cell(0, 5.6, "I have read, understood and accept the above terms and conditions.", ln=1)
        pdf.ln(9)
        pdf.cell(0, 5.6, "____________________________", ln=1)
        pdf.cell(0, 5.6, "Signature & Date", ln=1)

    pdf.output(out_path)
    return out_path


def send_letter_email(letter):
    """Email a saved letter's PDF to the recipient. The 'To' address is the
    editable recipient email stored on the letter (falls back to the linked
    employee). Returns (ok, message)."""
    emp = db.session.get(Employee, letter.employee_id) if letter.employee_id else None
    dd = json.loads(letter.data_json or "{}")
    to_email = (dd.get("recipient_email") or "").strip() or (emp.email if emp else "")
    to_name = (dd.get("recipient_name") or "").strip() or (emp.name if emp else "there")
    host = get_setting("smtp_host", "smtp.gmail.com")
    port = int(get_setting("smtp_port", "587") or 587)
    sender = get_setting("sender_email", "")
    password = get_setting("sender_password", "")
    sender_name = get_setting("sender_name", COMPANY_NAME)
    if not sender or not password:
        return False, "Email settings incomplete. Go to Settings and add sender email + app password."
    if not to_email:
        return False, "No recipient email. Add one on the letter's Recipient email field."
    path = os.path.join(LETTER_DIR, letter.filename or "")
    if not letter.filename or not os.path.exists(path):
        path = render_letter_pdf(letter.letter_type, dd,
                                 os.path.join(LETTER_DIR, letter.filename or f"letter_{letter.id}.pdf"))
    msg = EmailMessage()
    msg["Subject"] = f"{letter.title} - {COMPANY_NAME}"
    msg["From"] = f"{sender_name} <{sender}>"
    msg["To"] = to_email
    msg.set_content(
        f"Dear {to_name},\n\n"
        f"Please find attached your {letter.title.lower()} from {COMPANY_NAME}.\n\n"
        f"Regards,\n{sender_name}"
    )
    with open(path, "rb") as fh:
        msg.add_attachment(fh.read(), maintype="application", subtype="pdf",
                           filename=os.path.basename(path))
    try:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls()
            server.login(sender, password)
            server.send_message(msg)
    except Exception as e:
        return False, f"Email failed: {e}"
    letter.emailed_at = datetime.utcnow()
    db.session.commit()
    return True, f"Letter emailed to {to_email}."


@app.route("/admin/letters")
@login_required
def letters():
    admin_required()
    q = GeneratedLetter.query.order_by(GeneratedLetter.created_at.desc())
    emp_id = request.args.get("emp_id", type=int)
    if emp_id:
        q = q.filter_by(employee_id=emp_id)
    items = q.limit(300).all()
    emps = Employee.query.filter_by(role="employee").order_by(Employee.name).all()
    return render_template("letters.html", items=items, emps=emps,
                           letter_types=LETTER_TYPES, labels=LETTER_TITLES,
                           sel_emp=emp_id)


@app.route("/admin/letters/new")
@login_required
def letter_new():
    admin_required()
    emp = db.session.get(Employee, request.args.get("emp_id", type=int)) or abort(404)
    ltype = request.args.get("type", "")
    if ltype not in LETTER_TITLES:
        abort(404)
    fields = letter_fields(emp, ltype)
    return render_template("letter_form.html", emp=emp, ltype=ltype,
                           title=LETTER_TITLES[ltype], fields=fields, candidate=False)


@app.route("/admin/letters/new-candidate")
@login_required
def letter_new_candidate():
    """Compose a letter for someone NOT in the employee list (e.g. a new hire who
    hasn't joined yet). All details are entered/edited on the form."""
    admin_required()
    ltype = request.args.get("type", "")
    if ltype not in LETTER_TITLES:
        abort(404)
    fields = letter_fields(None, ltype)
    return render_template("letter_form.html", emp=None, ltype=ltype,
                           title=LETTER_TITLES[ltype], fields=fields, candidate=True)


def _letter_code_slug(emp, dd):
    base = emp.emp_code if emp else (dd.get("recipient_name") or "candidate")
    return re.sub(r"[^A-Za-z0-9]+", "_", base).strip("_") or "candidate"


@app.route("/admin/letters/create", methods=["POST"])
@login_required
def letter_create():
    admin_required()
    emp_id = request.form.get("emp_id", type=int)
    emp = db.session.get(Employee, emp_id) if emp_id else None
    if emp_id and not emp:
        abort(404)
    ltype = request.form.get("type", "")
    if ltype not in LETTER_TITLES:
        abort(404)
    action = request.form.get("action", "save")
    dd = resolve_letter_data(emp, ltype, request.form)
    slug = _letter_code_slug(emp, dd)

    if action == "preview":
        tmp = os.path.join(LETTER_DIR, f"_preview_{slug}.pdf")
        render_letter_pdf(ltype, dd, tmp)
        return send_file(tmp, as_attachment=False,
                         download_name=f"{ltype}_{slug}.pdf")

    letter = GeneratedLetter(employee_id=(emp.id if emp else None), letter_type=ltype,
                             title=LETTER_TITLES[ltype], data_json=json.dumps(dd),
                             recipient_name=dd.get("recipient_name", ""),
                             recipient_email=dd.get("recipient_email", ""),
                             created_by=getattr(current_user, "name", ""))
    db.session.add(letter)
    db.session.flush()
    fn = f"letter_{ltype}_{slug}_{letter.id}.pdf"
    render_letter_pdf(ltype, dd, os.path.join(LETTER_DIR, fn))
    letter.filename = fn
    db.session.commit()
    who = emp.name if emp else (dd.get("recipient_name") or "candidate")
    log_action("letter.create", "employee" if emp else "candidate",
               emp.id if emp else None, who, LETTER_TITLES[ltype])

    base_msg = f"{LETTER_TITLES[ltype]} generated for {who}."
    if action == "save_email":
        ok, em = send_letter_email(letter)
        if ok:
            log_action("letter.email", "employee" if emp else "candidate",
                       emp.id if emp else None, who, LETTER_TITLES[ltype])
        flash(base_msg + " " + em, "success" if ok else "warning")
    else:
        flash(base_msg, "success")
    return redirect(url_for("letters", emp_id=emp.id) if emp else url_for("letters"))


@app.route("/admin/letters/<int:lid>/download")
@login_required
def letter_download(lid):
    admin_required()
    letter = db.session.get(GeneratedLetter, lid) or abort(404)
    path = os.path.join(LETTER_DIR, letter.filename or "")
    if not letter.filename or not os.path.exists(path):
        dd = json.loads(letter.data_json or "{}")
        fn = letter.filename or f"letter_{letter.letter_type}_{lid}.pdf"
        path = render_letter_pdf(letter.letter_type, dd, os.path.join(LETTER_DIR, fn))
        letter.filename = fn
        db.session.commit()
    return send_file(path, as_attachment=True, download_name=letter.filename)


@app.route("/admin/letters/<int:lid>/email", methods=["POST"])
@login_required
def letter_email(lid):
    admin_required()
    letter = db.session.get(GeneratedLetter, lid) or abort(404)
    ok, msg = send_letter_email(letter)
    if ok:
        log_action("letter.email", "employee" if letter.employee_id else "candidate",
                   letter.employee_id, letter.display_name, letter.title)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("letters", emp_id=letter.employee_id) if letter.employee_id
                    else url_for("letters"))


@app.route("/admin/letters/<int:lid>/delete", methods=["POST"])
@login_required
def letter_delete(lid):
    admin_required()
    letter = db.session.get(GeneratedLetter, lid) or abort(404)
    emp_id = letter.employee_id
    if letter.filename:
        p = os.path.join(LETTER_DIR, letter.filename)
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    log_action("letter.delete", "employee" if emp_id else "candidate", emp_id,
               letter.display_name, letter.title)
    db.session.delete(letter)
    db.session.commit()
    flash("Letter deleted.", "info")
    return redirect(url_for("letters", emp_id=emp_id) if emp_id else url_for("letters"))


# ---------------------------------------------------------------------------
# DB init + seed
# ---------------------------------------------------------------------------
def _migrate_add_columns():
    """Add new columns to an old database (if they are missing)."""
    from sqlalchemy import inspect as sqlalchemy_inspect, text
    wanted = {
        "employee": [
            ("photo", "VARCHAR(255) DEFAULT ''"),
            ("pan", "VARCHAR(20) DEFAULT ''"),
            ("address", "VARCHAR(255) DEFAULT ''"),
            ("father_name", "VARCHAR(120) DEFAULT ''"),
            ("mother_name", "VARCHAR(120) DEFAULT ''"),
            ("dob", "DATE"),
            ("gender", "VARCHAR(20) DEFAULT ''"),
            ("marital_status", "VARCHAR(20) DEFAULT ''"),
            ("blood_group", "VARCHAR(10) DEFAULT ''"),
            ("personal_phone", "VARCHAR(20) DEFAULT ''"),
            ("personal_email", "VARCHAR(120) DEFAULT ''"),
            ("permanent_address", "VARCHAR(255) DEFAULT ''"),
            ("emergency_name", "VARCHAR(120) DEFAULT ''"),
            ("emergency_phone", "VARCHAR(20) DEFAULT ''"),
            ("aadhaar", "VARCHAR(20) DEFAULT ''"),
            ("uan", "VARCHAR(30) DEFAULT ''"),
            ("pf_number", "VARCHAR(40) DEFAULT ''"),
            ("esi_number", "VARCHAR(40) DEFAULT ''"),
            ("employment_type", "VARCHAR(30) DEFAULT ''"),
            ("work_location", "VARCHAR(120) DEFAULT ''"),
            ("reporting_manager", "VARCHAR(120) DEFAULT ''"),
            ("bank_name", "VARCHAR(120) DEFAULT ''"),
            ("last_leave_cycle", "INTEGER"),
            ("resignation_date", "DATE"),
            ("must_change_password", "BOOLEAN DEFAULT FALSE"),
            ("opening_cl", "FLOAT DEFAULT 6"),
            ("opening_el", "FLOAT DEFAULT 3"),
            ("leave_start_date", "DATE"),
        ],
        "attendance": [
            ("hours", "FLOAT DEFAULT 0"),
            ("note", "VARCHAR(255) DEFAULT ''"),
        ],
        "payslip": [
            ("emailed_at", "DATETIME"),
            ("payment_ref", "VARCHAR(60) DEFAULT ''"),
            ("payment_mode", "VARCHAR(20) DEFAULT ''"),
            ("payment_proof", "VARCHAR(255) DEFAULT ''"),
        ],
        "education": [
            ("start_year", "VARCHAR(10) DEFAULT ''"),
            ("roll_number", "VARCHAR(60) DEFAULT ''"),
            ("education_type", "VARCHAR(30) DEFAULT ''"),
            ("location", "VARCHAR(120) DEFAULT ''"),
            ("verification_status", "VARCHAR(20) DEFAULT 'Not Verified'"),
            ("document", "VARCHAR(255) DEFAULT ''"),
        ],
    }
    inspector = sqlalchemy_inspect(db.engine)
    for table, cols in wanted.items():
        existing = {column["name"] for column in inspector.get_columns(table)}
        for col, ddl in cols:
            if col not in existing:
                db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
    db.session.commit()


def _ensure_letter_candidate_schema():
    """Make generated_letter.employee_id nullable + add recipient_name/email columns,
    so letters can be created without an employee record (candidate / new-hire).
    In SQLite, removing NOT NULL requires rebuilding the table; on MySQL/Postgres
    a direct ALTER works."""
    from sqlalchemy import text, inspect as _sqla_inspect
    insp = _sqla_inspect(db.engine)
    if not insp.has_table("generated_letter"):
        return
    cols = {c["name"] for c in insp.get_columns("generated_letter")}
    dialect = db.engine.dialect.name
    try:
        if dialect == "sqlite":
            if "recipient_name" not in cols:
                db.session.execute(text("ALTER TABLE generated_letter ADD COLUMN recipient_name VARCHAR(160) DEFAULT ''"))
            if "recipient_email" not in cols:
                db.session.execute(text("ALTER TABLE generated_letter ADD COLUMN recipient_email VARCHAR(160) DEFAULT ''"))
            db.session.commit()
            info = list(db.session.execute(text("PRAGMA table_info(generated_letter)")))
            notnull = {r[1]: r[3] for r in info}
            if notnull.get("employee_id", 0) == 1:
                # Rebuild the table so employee_id can be NULL (candidate letters).
                db.session.execute(text("ALTER TABLE generated_letter RENAME TO _gl_old"))
                db.session.commit()
                db.create_all()
                newc = [r[1] for r in db.session.execute(text("PRAGMA table_info(generated_letter)"))]
                oldc = [r[1] for r in db.session.execute(text("PRAGMA table_info(_gl_old)"))]
                common = ", ".join(c for c in newc if c in oldc)
                db.session.execute(text(f"INSERT INTO generated_letter ({common}) SELECT {common} FROM _gl_old"))
                db.session.execute(text("DROP TABLE _gl_old"))
                db.session.commit()
        else:
            if "recipient_name" not in cols:
                db.session.execute(text("ALTER TABLE generated_letter ADD COLUMN recipient_name VARCHAR(160) DEFAULT ''"))
            if "recipient_email" not in cols:
                db.session.execute(text("ALTER TABLE generated_letter ADD COLUMN recipient_email VARCHAR(160) DEFAULT ''"))
            if dialect == "mysql":
                db.session.execute(text("ALTER TABLE generated_letter MODIFY employee_id INT NULL"))
            elif dialect in ("postgresql", "postgres"):
                db.session.execute(text("ALTER TABLE generated_letter ALTER COLUMN employee_id DROP NOT NULL"))
            db.session.commit()
    except Exception as e:  # migration best-effort; app still runs
        db.session.rollback()
        print("letter candidate schema migration skipped:", e)


def init_db():
    with app.app_context():
        db.create_all()
        _migrate_add_columns()
        _ensure_letter_candidate_schema()
        # Daily safety snapshot of the database on startup.
        auto_daily_backup()
        if not Employee.query.filter_by(role="admin").first():
            initial_admin_password = os.environ.get("INITIAL_ADMIN_PASSWORD", "")
            if APP_ENV == "production" and not initial_admin_password:
                raise RuntimeError(
                    "INITIAL_ADMIN_PASSWORD must be set before the first production startup."
                )
            admin = Employee(
                emp_code="ADMIN",
                name="Administrator",
                email="admin@znxt.com",
                role="admin",
                active=True,
                must_change_password=True,
            )
            admin.set_password(initial_admin_password or "admin123")
            db.session.add(admin)
            db.session.commit()
            print(">> Default admin account created. Log in with Employee Code 'ADMIN' "
                  "and change the password immediately (see ADMIN-GUIDE.md).")
        # default settings (only the first time)
        if db.session.get(Setting, "sender_email") is None:
            set_setting("sender_email", "nirbhaykkr6@gmail.com")
            set_setting("smtp_host", "smtp.gmail.com")
            set_setting("smtp_port", "587")
            set_setting("sender_name", COMPANY_NAME)
            set_setting("company_address", "India")
            set_setting("auto_email", "0")
            set_setting("unmarked_present", "1")
            set_setting("full_day_hours", "8")
            set_setting("allow_weekend", "0")
            set_setting("letter_signatory_name", "Santosh Kumar Singh")
            set_setting("letter_signatory_designation", "Partner")
            db.session.commit()


if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5000)
