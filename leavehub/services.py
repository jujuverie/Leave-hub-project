"""Чөлөөний хүсэлт тооцох, давхардах эсэхийг шалгах, шийдвэрлэх үйлдлүүд."""

from datetime import datetime, timedelta
from zipfile import BadZipFile

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .models import (
    ApprovalRecord,
    ApprovalStage,
    Employee,
    LeaveBalance,
    LeaveRequest,
    LeaveType,
    User,
    WorkSchedule,
)

MANAGER_ROLES = (Employee.Role.MANAGER, Employee.Role.ADMIN)

# Excel импортын багана: (талбарын нэр, Монгол толгой, заавал эсэх).
EMPLOYEE_IMPORT_COLUMNS = (
    ('employee_id', 'Ажилтны код', True),
    ('full_name', 'Овог нэр', True),
    ('email', 'Имэйл хаяг', True),
    ('department', 'Хэлтэс', True),
    ('position', 'Албан тушаал', True),
    ('hire_date', 'Ажилд орсон огноо', True),
    ('roster', 'Ээлжийн хуваарийн нэр', True),
    ('role', 'Системийн үүрэг', False),
    ('manager_id', 'Удирдлагын код', False),
    ('work_condition', 'Ажлын нөхцөл', False),
    ('language', 'Хэл', False),
    ('is_active', 'Идэвхтэй', False),
)
EMPLOYEE_IMPORT_MAX_ROWS = 5000


def latest_balance(employee, *, lock=False):
    """Ажилтны хамгийн сүүлийн бүртгэгдсэн үлдэгдлийг буцаана."""
    balances = LeaveBalance.objects.filter(employee=employee).order_by('-as_of_date', '-pk')
    if lock:
        balances = balances.select_for_update()
    return balances.first()


def calculate_leave_days(employee, leave_type, start_date, end_date):
    """Хуваарийн WORK өдрийг тоолж, хүсэлтийн үндсэн шалгалтуудыг хийнэ."""
    if end_date < start_date:
        raise ValidationError({'end_date': 'Дуусах огноо эхлэх огнооноос өмнө байж болохгүй.'})
    if employee.manager_id is None or employee.manager.role not in MANAGER_ROLES:
        raise ValidationError(
            'Шууд удирдлагын бүртгэл байхгүй эсвэл удирдлагын эрх тохируулагдаагүй байна. '
            'Хүний нөөцтэй холбогдоно уу.'
        )

    overlapping = LeaveRequest.objects.filter(
        employee=employee,
        status__in=(LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED),
        start_date__lte=end_date,
        end_date__gte=start_date,
    )
    if overlapping.exists():
        raise ValidationError('Энэ хугацаатай давхцсан хүсэлт бүртгэлтэй байна.')

    schedule = WorkSchedule.objects.filter(
        employee=employee,
        work_date__range=(start_date, end_date),
    )
    expected_days = (end_date - start_date).days + 1
    if schedule.count() != expected_days:
        raise ValidationError(
            'Сонгосон хугацааны ажлын хуваарь бүрэн байхгүй байна. '
            'Хүний нөөцтэй холбогдоно уу.'
        )

    calculated_days = schedule.filter(day_status=WorkSchedule.DayStatus.WORK).count()
    if calculated_days > 32767:
        raise ValidationError('Тооцсон хоног өгөгдлийн сангийн зөвшөөрөгдөх хэмжээнээс хэтэрлээ.')
    if leave_type.deducts_annual_balance:
        balance = latest_balance(employee)
        if balance is None or balance.remaining_days < calculated_days:
            raise ValidationError('Ээлжийн амралтын үлдэгдэл хүрэлцэхгүй байна.')
    return calculated_days


@transaction.atomic
def create_leave_request(employee, leave_type, start_date, end_date, reason):
    """Хүсэлтийг шалгаад шууд удирдлагад хүлээгдэж буйгаар үүсгэнэ."""
    employee = (
        Employee.objects.select_for_update()
        .select_related('manager')
        .filter(pk=employee.pk, is_active=True)
        .first()
    )
    if employee is None:
        raise ValidationError('Ажилтны идэвхтэй бүртгэл олдсонгүй.')
    leave_type = LeaveType.objects.filter(pk=leave_type.pk, is_active=True).first()
    if leave_type is None:
        raise ValidationError('Сонгосон чөлөөний төрөл идэвхгүй байна.')
    calculated_days = calculate_leave_days(
        employee,
        leave_type,
        start_date,
        end_date,
    )
    return LeaveRequest.objects.create(
        employee=employee,
        leave_type=leave_type,
        start_date=start_date,
        end_date=end_date,
        reason=reason.strip(),
        calculated_days=calculated_days,
        approval_stage=ApprovalStage.MANAGER,
    )


@transaction.atomic
def decide_leave_request(
    request_id,
    actor: User,
    decision,
    *,
    comments='',
    approved_days=None,
):
    """Зөвхөн тухайн шатны эрхтэй удирдлага/HR шийдвэр гаргаж чадна."""
    employee = (
        Employee.objects.select_for_update()
        .filter(user=actor, is_active=True)
        .first()
    )
    if employee is None:
        raise PermissionDenied('Ажилтны идэвхтэй бүртгэл олдсонгүй.')

    leave_request = (
        LeaveRequest.objects.select_for_update()
        .select_related('employee', 'leave_type')
        .filter(pk=request_id)
        .first()
    )
    if leave_request is None:
        raise PermissionDenied('Энэ хүсэлтэд хандах эрхгүй байна.')
    if leave_request.status != LeaveRequest.Status.PENDING:
        raise ValidationError('Энэ хүсэлт аль хэдийн шийдвэрлэгдсэн байна.')
    if decision not in ApprovalRecord.Decision.values:
        raise ValidationError('Шийдвэрийн утга буруу байна.')

    stage = leave_request.approval_stage
    if stage == ApprovalStage.MANAGER:
        if (
            employee.role not in MANAGER_ROLES
            or leave_request.employee.manager_id != employee.pk
            or leave_request.employee_id == employee.pk
        ):
            raise PermissionDenied('Зөвхөн тухайн ажилтны шууд удирдлага шийдвэр гаргана.')
    elif stage == ApprovalStage.HR:
        if (
            employee.role != Employee.Role.HR
            or leave_request.employee_id == employee.pk
        ):
            raise PermissionDenied('Энэ шатанд зөвхөн хүний нөөц шийдвэр гаргана.')
    else:
        raise ValidationError('Хүсэлтийн зөвшөөрлийн үе шат буруу байна.')

    final_days = None
    if stage == ApprovalStage.HR and decision == ApprovalRecord.Decision.APPROVED:
        if (
            isinstance(approved_days, bool)
            or not isinstance(approved_days, int)
            or approved_days < 0
            or approved_days > 32767
        ):
            raise ValidationError(
                'HR-аас батлах хоногийг 0-32767 хоорондох бүхэл тоогоор оруулна уу.'
            )
        final_days = approved_days
        if leave_request.leave_type.deducts_annual_balance:
            balance = latest_balance(leave_request.employee, lock=True)
            if balance is None or balance.remaining_days < final_days:
                raise ValidationError('HR-ийн баталсан хоногт амралтын үлдэгдэл хүрэлцэхгүй байна.')
            balance.used_days += final_days
            balance.save(update_fields=('used_days',))

    if decision == ApprovalRecord.Decision.REJECTED:
        leave_request.status = LeaveRequest.Status.REJECTED
        leave_request.approval_stage = ApprovalStage.COMPLETE
    elif stage == ApprovalStage.MANAGER:
        leave_request.approval_stage = ApprovalStage.HR
    else:
        leave_request.status = LeaveRequest.Status.APPROVED
        leave_request.approval_stage = ApprovalStage.COMPLETE
        leave_request.approved_days = final_days

    ApprovalRecord.objects.create(
        leave_request=leave_request,
        approver=actor,
        stage=stage,
        decision=decision,
        approved_days=final_days,
        comments=comments.strip(),
    )
    leave_request.save(
        update_fields=('status', 'approval_stage', 'approved_days')
    )
    return leave_request


def _cell_text(value):
    """Excel нүдний утгыг текст болгоно (1001.0 гэсэн кодыг 1001 гэж уншина)."""
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _choice_value(text, choices):
    """Сонголтын код эсвэл Монгол нэрийг код руу хөрвүүлнэ."""
    for value, label in choices:
        if text.casefold() in (value.casefold(), label.casefold()):
            return value
    return text


def _read_employee_rows(file):
    """Excel-ийн мөрүүдийг (мөрийн дугаар, талбарын утгууд) хэлбэрээр уншина."""
    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
        worksheet = (
            workbook['Employees']
            if 'Employees' in workbook.sheetnames
            else workbook.worksheets[0]
        )
        rows = worksheet.iter_rows(values_only=True)
        header = [_cell_text(value).casefold() for value in next(rows, ())]
        rows = [
            (number, row)
            for number, row in enumerate(rows, start=2)
            if any(_cell_text(value) for value in row)
        ]
    except (
        BadZipFile, InvalidFileException, SyntaxError, AttributeError,
        IndexError, KeyError, OSError, TypeError, ValueError,
    ) as error:
        raise ValidationError('Файлыг уншиж чадсангүй. Зөв .xlsx файл оруулна уу.') from error

    positions = {}
    missing = []
    for field, label, required in EMPLOYEE_IMPORT_COLUMNS:
        found = [
            index for index, name in enumerate(header)
            if name in (field, label.casefold())
        ]
        if len(found) > 1:
            raise ValidationError(f'"{label}" багана давхардсан байна.')
        if found:
            positions[field] = found[0]
        elif required:
            missing.append(label)
    if missing:
        raise ValidationError(f'Эхний мөрөнд дараах багана алга: {", ".join(missing)}.')
    if not rows:
        raise ValidationError('Файлд ажилтны мөр алга.')
    if len(rows) > EMPLOYEE_IMPORT_MAX_ROWS:
        raise ValidationError(
            f'Нэг удаад {EMPLOYEE_IMPORT_MAX_ROWS} хүртэл ажилтан оруулна уу.'
        )
    return [
        (
            number,
            {
                field: row[index] if index < len(row) else None
                for field, index in positions.items()
            },
        )
        for number, row in rows
    ]


def import_employees(file):
    """Excel жагсаалтаас шинэ ажилтнууд үүсгэнэ; нэг ч алдаа байвал юу ч хадгалахгүй."""
    rows = _read_employee_rows(file)
    existing = {}
    emails = set()
    for employee in Employee.objects.all():
        existing[employee.employee_id.casefold()] = employee
        emails.add(employee.email.casefold())

    errors = []
    created = {}
    manager_codes = []
    for number, row in rows:
        text = {field: _cell_text(value) for field, value in row.items()}
        hire_date = row['hire_date']
        if not isinstance(hire_date, datetime):
            hire_date = text['hire_date'].replace('.', '-').replace('/', '-')
        active = text.get('is_active', '').casefold()
        if active not in ('', 'true', 'false', '1', '0', 'тийм', 'үгүй'):
            errors.append(f'{number}-р мөр: "Идэвхтэй" утга Тийм эсвэл Үгүй байх ёстой.')
        employee = Employee(
            employee_id=text['employee_id'],
            full_name=text['full_name'],
            email=text['email'],
            department=text['department'],
            position=text['position'],
            hire_date=hire_date or None,
            roster=text['roster'],
            role=_choice_value(
                text.get('role') or Employee.Role.EMPLOYEE, Employee.Role.choices
            ),
            work_condition=_choice_value(
                text.get('work_condition') or Employee.WorkCondition.NORMAL,
                Employee.WorkCondition.choices,
            ),
            language=text.get('language') or 'mn',
            is_active=active not in ('false', '0', 'үгүй'),
        )
        try:
            employee.full_clean(validate_unique=False, validate_constraints=False)
        except ValidationError as error:
            for field, field_messages in error.message_dict.items():
                label = Employee._meta.get_field(field).verbose_name
                errors.append(f'{number}-р мөр: "{label}" — {" ".join(field_messages)}')

        code = employee.employee_id.casefold()
        email = employee.email.casefold()
        if code and (code in existing or code in created):
            errors.append(f'{number}-р мөр: ажилтны код давхардсан байна: {employee.employee_id}')
        if email and email in emails:
            errors.append(f'{number}-р мөр: имэйл давхардсан байна: {employee.email}')
        emails.add(email)
        created.setdefault(code, employee)
        if text.get('manager_id'):
            manager_codes.append((number, employee, text['manager_id']))

    managers = {**existing, **created}
    for number, employee, manager_code in manager_codes:
        if manager_code.casefold() == employee.employee_id.casefold():
            errors.append(f'{number}-р мөр: ажилтан өөрөө өөрийнхөө удирдлага байж болохгүй.')
        elif manager_code.casefold() not in managers:
            errors.append(f'{number}-р мөр: удирдлагын код олдсонгүй: {manager_code}')
    if errors:
        raise ValidationError(errors)

    try:
        with transaction.atomic():
            employees = list(created.values())
            for employee in employees:
                employee.save()
            for _, employee, manager_code in manager_codes:
                employee.manager = managers[manager_code.casefold()]
                employee.save(update_fields=('manager',))
    except IntegrityError as error:
        raise ValidationError(
            'Ажилтны код эсвэл имэйл давхардсан тул юу ч хадгалсангүй. Дахин оролдоно уу.'
        ) from error
    return employees
