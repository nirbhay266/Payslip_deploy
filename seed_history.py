"""
One-time seeder: Z-Nxt real employees + historical timesheets + payslips.

- Data timeframe: April 2025 -> July 2026 (current month).
- Uses the SAME website logic (calculate_payroll, leave cycle, snapshot),
  so generated payslips are 100% consistent with the app.
- Rules:
    * SS (Santosh) & NK (Nirbhay): every working day PRESENT.
    * SC (Sumit): 3 leaves per month (CL first, then EL); if CL/EL exhausted
      in the cycle -> those leave days become LOP (absent).
    * MM (Mainak) & DK (Deepak): present till they left (then inactive).
- Salary history handled per-month via the payslip snapshot.

Run:  .venv/Scripts/python.exe seed_history.py
Backup of the DB is taken separately before running.
"""
import calendar
import json
from datetime import date, datetime, timedelta

from app import (app, db, Employee, Payslip, Attendance, Holiday,
                 calculate_payroll, cycle_index, DEFAULT_CL, DEFAULT_EL,
                 get_setting)

CURRENT = (2026, 7)          # current month; from Aug 2026 -> managed via website
TEMP_PASSWORD = "Znxt@123"   # temp password; user forced to change on first login


def split_salary(gross):
    """Gross -> (basic, hra, allowances). Basic 50%, HRA 20% (=40% of basic), rest allowances."""
    basic = round(gross * 0.50)
    hra = round(gross * 0.20)
    allow = round(gross - basic - hra, 2)
    return basic, hra, allow


# ---------------------------------------------------------------------------
# Employee master  (info from the SQL backup + user inputs; rest added later)
# ---------------------------------------------------------------------------
EMPLOYEES = [
    dict(code="SS20230611", name="Santosh Kr Singh",
         email="santosh.k.singh35@hotmail.com", phone="9674756562",
         join=date(2023, 6, 11), resign=None, active=True,
         designation="", start=(2025, 4), end=(2026, 7),
         rule="present"),
    dict(code="NK20250801", name="Nirbhay Kumar",
         email="nirbhaykkr6@gmail.com", phone="",
         join=date(2025, 8, 1), resign=None, active=True,
         designation="Data Engineer", start=(2025, 8), end=(2026, 7),
         rule="present"),
    dict(code="SC20250105", name="Sumit Choudhary",
         email="sumitcgoudhary1049@gmail.com", phone="9304869400",
         join=date(2025, 1, 5), resign=None, active=True,
         designation="SQL Developer", start=(2025, 4), end=(2026, 7),
         rule="leave3"),
    dict(code="MM20240610", name="Mainak Mukherjee",
         email="mmainak4@gmail.com", phone="8906687739",
         join=date(2024, 6, 10), resign=date(2025, 7, 31), active=False,
         designation="", start=(2025, 4), end=(2025, 7),
         rule="present"),
    dict(code="DK20251001", name="Deepak Kumar",
         email="deepak.kumar.dk@znxt.local", phone="",
         join=date(2025, 10, 1), resign=date(2025, 12, 1), active=False,
         designation="", start=(2025, 10), end=(2025, 11),
         rule="present"),
]


def gross_for(code, y, m):
    """Monthly gross salary considering salary history."""
    if code == "SS20230611":
        return 25000
    if code == "SC20250105":
        return 16000                     # SQL Developer since Apr-2025 (16k)
    if code == "NK20250801":
        return 16000 if (y, m) >= (2026, 6) else 5000   # 16k since Jun-2026
    if code == "MM20240610":
        return 15000
    if code == "DK20251001":
        return 5000
    return 0


def extra_earnings_for(code, y, m):
    """That month's special/one-time earning line items (on top of base salary).

    On a company-standard payslip, money for such field/outstation work shows in a
    separate earning head ("Outstation Allowance"); it is not merged into base salary.
    Jul-2026: Nirbhay (NK) and Sumit (SC) worked 3 days outside the office ->
    INR 1000 Outstation Allowance."""
    if (y, m) == (2026, 7) and code in ("NK20250801", "SC20250105"):
        return [{"label": "Outstation Allowance", "amount": 1000}]
    return []


def month_iter(start, end):
    y, m = start
    while (y, m) <= end:
        yield y, m
        m += 1
        if m > 12:
            m = 1
            y += 1


def working_weekdays(y, m):
    """Mon-Fri dates of the month that are NOT holidays."""
    dim = calendar.monthrange(y, m)[1]
    hol = {h.date for h in Holiday.query.filter(
        Holiday.date >= date(y, m, 1), Holiday.date <= date(y, m, dim)).all()}
    return [date(y, m, d) for d in range(1, dim + 1)
            if date(y, m, d).weekday() < 5 and date(y, m, d) not in hol]


def wipe_old_data():
    """Clean slate: remove all payslips, attendance, and non-admin employees.
    Keeps admin, settings, company, holidays."""
    n_ps = Payslip.query.delete()
    n_att = Attendance.query.delete()
    n_emp = Employee.query.filter(Employee.role != "admin").delete(synchronize_session=False)
    db.session.commit()
    print(f"  wiped: {n_emp} employees, {n_att} attendance, {n_ps} payslips")


def seed():
    global FULL_HOURS
    FULL_HOURS = float(get_setting("full_day_hours", "8") or 8)
    wipe_old_data()

    for e in EMPLOYEES:
        emp = Employee(
            emp_code=e["code"], name=e["name"], email=e["email"],
            role="employee", personal_phone=e["phone"],
            joining_date=e["join"], resignation_date=e["resign"],
            active=e["active"], designation=e["designation"],
            work_location="Kolkata", address="Kolkata",
            must_change_password=True,
        )
        emp.set_password(TEMP_PASSWORD)
        # Leave state initialised at the first data month
        emp.cl_balance = DEFAULT_CL
        emp.el_balance = DEFAULT_EL
        emp.last_leave_cycle = cycle_index(date(e["start"][0], e["start"][1], 1))
        db.session.add(emp)
        db.session.flush()   # get emp.id

        last_cycle = emp.last_leave_cycle
        n_days = n_slips = 0

        for (y, m) in month_iter(e["start"], e["end"]):
            # --- leave cycle credit at Apr/Oct boundaries ---
            cur = cycle_index(date(y, m, 1))
            if cur > last_cycle:
                emp.el_balance = (emp.el_balance or 0) + DEFAULT_EL * (cur - last_cycle)
                emp.cl_balance = DEFAULT_CL
                last_cycle = cur

            wds = working_weekdays(y, m)

            # pick leave days for SC (spread across the month)
            leave_set = set()
            if e["rule"] == "leave3" and len(wds) >= 3:
                idxs = [len(wds) // 4, len(wds) // 2, (3 * len(wds)) // 4]
                leave_set = {wds[i] for i in idxs}

            for d in wds:
                if d in leave_set:
                    if (emp.cl_balance or 0) >= 1:
                        status, emp.cl_balance = "cl", emp.cl_balance - 1
                    elif (emp.el_balance or 0) >= 1:
                        status, emp.el_balance = "el", emp.el_balance - 1
                    else:
                        status = "absent"          # CL/EL exhausted -> LOP
                else:
                    status = "present"
                hours = FULL_HOURS if status == "present" else 0.0
                db.session.add(Attendance(
                    employee_id=emp.id, date=d, status=status, hours=hours,
                    note="Imported (historical)", approved=True,
                    filled_at=datetime(y, m, 1)))
                n_days += 1

            # --- set month salary so snapshot freezes correct amount ---
            b, h, a = split_salary(gross_for(e["code"], y, m))
            emp.basic, emp.hra, emp.allowances = b, h, a
            db.session.flush()

            # --- month-specific extra earnings (company-standard separate line item) ---
            # Jul-2026: Nirbhay & Sumit worked 3 days outside the office (outstation)
            # -> INR 1000 Outstation Allowance on top of base salary.
            extra = extra_earnings_for(e["code"], y, m)

            data = calculate_payroll(emp, y, m, extra_earnings=extra)
            dim = calendar.monthrange(y, m)[1]
            ps = Payslip(employee_id=emp.id, month=m, year=y)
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
            ps.generated_at = datetime(y, m, dim, 18, 0)
            if (y, m) < CURRENT:
                ps.status = "paid"
                ny, nm = (y, m + 1) if m < 12 else (y + 1, 1)
                ps.paid_at = datetime(ny, nm, 5, 12, 0)
            else:
                ps.status = "generated"
            db.session.add(ps)
            n_slips += 1

        # current salary = latest month's salary
       # b, h, a = split_salary(gross_for(e["code"], e["end"][0], e["end"][1]))
       # emp.basic, emp.hra, emp.allowances = b, h, a
       # db.session.commit()
       # print(f"  {e['code']:12} {e['name']:20} days={n_days:4d}  payslips={n_slips:3d}  "
             # f"CL_left={emp.cl_balance} EL_left={emp.el_balance}")

       cur = cycle_index(date(y, m, 1))
if cur > last_cycle:
    emp.el_balance = (
        emp.el_balance or 0
    ) + DEFAULT_EL * (cur - last_cycle)

    emp.cl_balance = DEFAULT_CL
    last_cycle = cur


if __name__ == "__main__":
    with app.app_context():
        print("Seeding Z-Nxt historical data (Apr 2025 -> Jul 2026)...")
        seed()
        print("Done.")
