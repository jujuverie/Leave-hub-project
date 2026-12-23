"""
Import 50 employee records from the HR Automation Excel workbook into LeaveHub.

Place this script and the Excel workbook in the same folder as manage.py.
Expected workbook: HR_Automation_database_with_leave_entitlements.xlsx

Run:
    python import_employees.py
"""

import os
from datetime import date, datetime
from pathlib import Path

import openpyxl

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

from leavehub.models import Employee, LeaveBalance  # noqa: E402


BASE_DIR = Path(__file__).resolve().parent
EXCEL_FILE = BASE_DIR / "HR_Automation_database_with_leave_entitlements.xlsx"
EMPLOYEE_SHEET_NAME = "Employees"
IMPORT_BALANCES = True


def clean_text(value, default=""):
    if value is None:
        return default
    return str(value).strip()


def as_date(value):
    """Convert an Excel date or YYYY-MM-DD text into a Python date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None or str(value).strip() == "":
        raise ValueError("Joining_Date is empty.")
    return date.fromisoformat(str(value).strip()[:10])


def completed_service_years(hire_date, today):
    years = today.year - hire_date.year
    if (today.month, today.day) < (hire_date.month, hire_date.day):
        years -= 1
    return max(years, 0)


def find_sheet(workbook, wanted_name):
    for name in workbook.sheetnames:
        if name.strip().casefold() == wanted_name.casefold():
            return workbook[name]
    raise ValueError(
        f"Sheet '{wanted_name}' not found. Available sheets: {workbook.sheetnames}"
    )


def main():
    if not EXCEL_FILE.exists():
        raise FileNotFoundError(
            f"Excel file not found: {EXCEL_FILE}\n"
            "Copy the workbook next to manage.py and keep its exact filename."
        )

    workbook = openpyxl.load_workbook(EXCEL_FILE, data_only=True)
    sheet = find_sheet(workbook, EMPLOYEE_SHEET_NAME)

    headers = [clean_text(cell.value) for cell in sheet[1]]
    required = {
        "Employee_ID", "Name", "Email", "Joining_Date", "Department", "Status"
    }
    missing = required - set(headers)
    if missing:
        raise ValueError(f"Missing Excel columns: {sorted(missing)}")

    column = {name: index for index, name in enumerate(headers)}
    rows = []
    for row in sheet.iter_rows(min_row=2, values_only=True):
        employee_id = clean_text(row[column["Employee_ID"]])
        if not employee_id:
            continue
        rows.append({
            "employee_id": employee_id,
            "full_name": clean_text(row[column["Name"]]),
            "original_email": clean_text(row[column["Email"]]).lower(),
            "department": clean_text(row[column["Department"]], "Тодорхойгүй"),
            "hire_date": as_date(row[column["Joining_Date"]]),
            "status": clean_text(row[column["Status"]]).casefold(),
        })

    # The source workbook has repeated email addresses. Give every employee
    # in a duplicated-email group a unique, non-deliverable placeholder.
    email_counts = {}
    for item in rows:
        email = item["original_email"]
        email_counts[email] = email_counts.get(email, 0) + 1

    today = timezone.localdate()
    created_count = 0
    updated_count = 0
    balance_created = 0
    balance_updated = 0
    skipped_balance = 0

    with transaction.atomic():
        for item in rows:
            employee_id = item["employee_id"]
            original_email = item["original_email"]

            if not item["full_name"]:
                raise ValueError(f"{employee_id}: Name is empty.")
            if not original_email:
                email = f"{employee_id.lower()}@placeholder.invalid"
            elif email_counts[original_email] > 1:
                email = f"{employee_id.lower()}@placeholder.invalid"
            else:
                email = original_email

            # The Excel file does not contain Position or Roster columns.
            defaults = {
                "full_name": item["full_name"],
                "email": email,
                "department": item["department"] or "Тодорхойгүй",
                "position": "Тодорхойгүй",
                "hire_date": item["hire_date"],
                "roster": "STANDARD",
                "is_active": item["status"] != "resigned",
            }

            employee, created = Employee.objects.update_or_create(
                employee_id=employee_id,
                defaults=defaults,
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

            # Current LeaveBalance model stores only one balance type:
            # Annual Leave. Study Leave is NOT inserted here because the
            # model has no leave-type field yet.
            if IMPORT_BALANCES and item["status"] != "resigned":
                years = completed_service_years(item["hire_date"], today)
                annual_entitlement = 20 if years > 5 else 15

                _, balance_created_now = LeaveBalance.objects.update_or_create(
                    employee=employee,
                    as_of_date=today,
                    defaults={
                        "entitlement_days": annual_entitlement,
                        "used_days": 0,
                    },
                )
                if balance_created_now:
                    balance_created += 1
                else:
                    balance_updated += 1
            else:
                skipped_balance += 1

    print("\nImport completed successfully.")
    print(f"Employees created: {created_count}")
    print(f"Employees updated: {updated_count}")
    print(f"Annual balances created: {balance_created}")
    print(f"Annual balances updated: {balance_updated}")
    print(f"Balances skipped (resigned employees): {skipped_balance}")
    print(
        "\nIMPORTANT: Duplicate source emails were replaced with unique "
        "addresses such as clo001@placeholder.invalid. These are not real "
        "mailboxes and cannot receive email."
    )
    print(
        "Study Leave entitlement (5 days) was not saved because the current "
        "LeaveBalance model supports only one balance type. Add leave-type "
        "support before importing study balances."
    )


if __name__ == "__main__":
    main()
