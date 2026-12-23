"""Ажилтны бүртгэл, имэйл баталгаажуулалт, нэвтрэх болон нүүр хуудас."""

import logging
from io import BytesIO
from smtplib import SMTPException

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery, Sum
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .forms import (
    ApprovalDecisionForm,
    EmailAuthenticationForm,
    EmployeeRegistrationForm,
    HRDashboardFilterForm,
    LeaveRequestForm,
)
from .models import (
    ApprovalRecord,
    ApprovalStage,
    Employee,
    LeaveRequest,
    User,
)
from .services import MANAGER_ROLES, decide_leave_request, latest_balance
from .tokens import email_verification_token


logger = logging.getLogger(__name__)


class RegistrationConflict(Exception):
    """Бүртгэлийн үед ажилтныг өөр хүсэлт аль хэдийн бүртгэсэн."""


class EmailDeliveryError(Exception):
    """Имэйл backend баталгаажуулах захиаг хүргүүлээгүй."""


def register(request):
    """Ямар ч имэйлээр хэрэглэгч бүртгүүлж, баталгаажуулах холбоос илгээнэ."""
    if request.user.is_authenticated:
        return redirect('accounts:home')

    form = EmployeeRegistrationForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                email = form.cleaned_data['email']

                if User.objects.filter(email__iexact=email).exists():
                    raise RegistrationConflict

                user = form.save()

                uid = urlsafe_base64_encode(force_bytes(user.pk))
                token = email_verification_token.make_token(user)

                verify_url = request.build_absolute_uri(
                    reverse(
                        'accounts:verify_email',
                        kwargs={'uidb64': uid, 'token': token},
                    )
                )

                message = (
                    'Сайн байна уу!\n\n'
                    'LeaveHub системд бүртгүүлсэнд баярлалаа.\n'
                    'Доорх холбоосоор орж имэйл хаягаа баталгаажуулна уу:\n\n'
                    f'{verify_url}\n'
                )

                sent = send_mail(
                    subject='LeaveHub — имэйл баталгаажуулах',
                    message=message,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=False,
                )

                if sent != 1:
                    raise EmailDeliveryError

                if (
                    settings.DEBUG
                    and settings.EMAIL_BACKEND
                    == 'django.core.mail.backends.console.EmailBackend'
                ):
                    print(f'\nИмэйл баталгаажуулах холбоос: {verify_url}\n')

        except RegistrationConflict:
            form.add_error(
                'email',
                'Энэ имэйлээр хэрэглэгч аль хэдийн бүртгүүлсэн байна.',
            )
        except IntegrityError:
            form.add_error(
                'email',
                'Энэ имэйлээр хэрэглэгч аль хэдийн бүртгүүлсэн байна.',
            )
        except EmailDeliveryError:
            form.add_error(
                None,
                'Баталгаажуулах захиа илгээгдсэнгүй. Дахин оролдоно уу.',
            )
        except (OSError, SMTPException):
            logger.exception('Баталгаажуулах имэйл илгээхэд алдаа гарлаа.')
            form.add_error(
                None,
                'Баталгаажуулах захиа илгээхэд алдаа гарлаа. Дахин оролдоно уу.',
            )
        else:
            return redirect('accounts:registration_pending')

    return render(request, 'accounts/register.html', {'form': form})
def registration_pending(request):
    """Баталгаажуулах заавар илгээгдсэнийг харуулах хуудас."""
    return render(request, 'accounts/registration_pending.html')


def _pending_user(uidb64):
    try:
        user_id = force_str(urlsafe_base64_decode(uidb64))
    except (TypeError, ValueError, OverflowError):
        return None
    return User.objects.filter(
        pk=user_id,
        is_active=False,
        employee__is_active=True,
    ).first()


def verify_email(request, uidb64, token):
    """Токеныг POST-оор баталгаажуулж хэрэглэгчийг нэг удаа идэвхжүүлнэ."""
    user = _pending_user(uidb64)
    if user is None or not email_verification_token.check_token(user, token):
        return render(
            request,
            'accounts/verification_result.html',
            {'success': False},
            status=400,
        )

    if request.method == 'POST':
        with transaction.atomic():
            user = (
                User.objects.select_for_update()
                .filter(pk=user.pk, is_active=False, employee__is_active=True)
                .first()
            )
            if user is None or not email_verification_token.check_token(user, token):
                return render(
                    request,
                    'accounts/verification_result.html',
                    {'success': False},
                    status=400,
                )
            user.is_active = True
            user.save(update_fields=('is_active',))
        return render(
            request,
            'accounts/verification_result.html',
            {'success': True},
        )

    return render(request, 'accounts/verify_email.html')


class EmployeeLoginView(LoginView):
    """Bootstrap загвартай имэйл нэвтрэх хуудас."""

    authentication_form = EmailAuthenticationForm
    template_name = 'accounts/login.html'
    redirect_authenticated_user = True


@login_required
def home(request):
    """Нэвтэрсэн ажилтны амралтын үлдэгдэл, өөрийн хүсэлтүүдийг харуулна."""
    employee = Employee.objects.filter(user=request.user, is_active=True).first()
    balance = latest_balance(employee) if employee else None
    own_requests = (
        LeaveRequest.objects.filter(employee=employee)
        .select_related('leave_type')
        .order_by('-submitted_at')[:5]
        if employee
        else ()
    )
    return render(
        request,
        'accounts/home.html',
        {
            'employee': employee,
            'balance': balance,
            'own_requests': own_requests,
        },
    )


def _active_employee(user):
    employee = Employee.objects.filter(user=user, is_active=True).first()
    if employee is None:
        raise PermissionDenied('Идэвхтэй ажилтны бүртгэл шаардлагатай.')
    return employee


@login_required
def leave_balance(request):
    """Зөвхөн нэвтэрсэн ажилтны хамгийн сүүлийн үлдэгдлийг харуулна."""
    employee = _active_employee(request.user)
    balance = latest_balance(employee)
    return render(
        request,
        'accounts/leave_balance.html',
        {'employee': employee, 'balance': balance},
    )


@login_required
def my_leave_requests(request):
    """Нэвтэрсэн ажилтны өөрийн хүсэлтүүдийг л харуулна."""
    employee = _active_employee(request.user)
    leave_requests = (
        LeaveRequest.objects.filter(employee=employee)
        .select_related('leave_type')
        .order_by('-submitted_at')
    )
    return render(
        request,
        'accounts/leave_request_list.html',
        {
            'title': 'Миний хүсэлтүүд',
            'leave_requests': leave_requests,
            'empty_message': 'Та одоогоор хүсэлт гаргаагүй байна.',
        },
    )


@login_required
def create_leave_request_view(request):
    """Ажилтнаас хүсэлт авч хуваарь, давхцал, үлдэгдлийг шалгаж хадгална."""
    employee = _active_employee(request.user)
    form = LeaveRequestForm(request.POST or None)
    form.employee = employee
    if request.method == 'POST' and form.is_valid():
        try:
            leave_request = form.save(employee)
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(
                None,
                'Хүсэлт хадгалагдсангүй. Хугацаа давхцсан эсэхийг шалгана уу.',
            )
        else:
            messages.success(request, 'Чөлөөний хүсэлтийг шууд удирдлагад илгээлээ.')
            return redirect('accounts:leave_request_detail', pk=leave_request.pk)
    return render(request, 'accounts/leave_request_form.html', {'form': form})


@login_required
def manager_leave_requests(request):
    """Удирдлагад зөвхөн өөрийн шууд тайлагнагчдын хүсэлтүүдийг харуулна."""
    employee = _active_employee(request.user)
    if employee.role not in MANAGER_ROLES:
        raise PermissionDenied('Энэ хэсэг зөвхөн удирдлагад зориулагдсан.')
    leave_requests = (
        LeaveRequest.objects.filter(employee__manager=employee)
        .select_related('employee', 'leave_type')
        .order_by('-submitted_at')
    )
    return render(
        request,
        'accounts/leave_request_list.html',
        {
            'title': 'Миний багийн хүсэлтүүд',
            'leave_requests': leave_requests,
            'empty_message': 'Таны шууд тайлагнагчдын хүсэлт алга.',
        },
    )


@login_required
def hr_leave_requests(request):
    """HR-д удирдлагаар зөвшөөрөгдсөн, эцсийн шийдвэр хүлээж буй хүсэлтүүд."""
    employee = _active_employee(request.user)
    if employee.role != Employee.Role.HR:
        raise PermissionDenied('Энэ хэсэг зөвхөн хүний нөөцөд зориулагдсан.')
    leave_requests = (
        LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING,
            approval_stage=ApprovalStage.HR,
        )
        .select_related('employee', 'leave_type')
        .order_by('submitted_at')
    )
    return render(
        request,
        'accounts/leave_request_list.html',
        {
            'title': 'HR-ийн эцсийн шийдвэр хүлээж буй хүсэлтүүд',
            'leave_requests': leave_requests,
            'empty_message': 'Эцсийн шийдвэр хүлээж буй хүсэлт алга.',
        },
    )


def _dashboard_requests(form):
    """Хүчинтэй шүүлтүүрүүдийг чөлөөний хүсэлтийн хугацаанд хэрэглэнэ."""
    leave_requests = LeaveRequest.objects.select_related('employee', 'leave_type')
    filters = form.cleaned_data
    if filters['from_date']:
        leave_requests = leave_requests.filter(end_date__gte=filters['from_date'])
    if filters['to_date']:
        leave_requests = leave_requests.filter(start_date__lte=filters['to_date'])
    if filters['department']:
        leave_requests = leave_requests.filter(
            employee__department=filters['department']
        )
    if filters['leave_type']:
        leave_requests = leave_requests.filter(leave_type=filters['leave_type'])
    return leave_requests


def _average_resolution_seconds(leave_requests):
    """Эцсийн шийдвэрийн бүртгэлтэй хүсэлтүүдийн бодит хугацааг дундажлана."""
    final_decision = ApprovalRecord.objects.filter(
        leave_request_id=OuterRef('pk')
    ).order_by('-decided_at')
    completed = (
        leave_requests.filter(
            status__in=(LeaveRequest.Status.APPROVED, LeaveRequest.Status.REJECTED)
        )
        .annotate(final_decided_at=Subquery(final_decision.values('decided_at')[:1]))
        .exclude(final_decided_at__isnull=True)
        .values_list('submitted_at', 'final_decided_at')
    )
    elapsed_seconds = [
        (decided_at - submitted_at).total_seconds()
        for submitted_at, decided_at in completed
    ]
    if not elapsed_seconds:
        return None
    return sum(elapsed_seconds) / len(elapsed_seconds)


def _format_resolution_time(seconds):
    """Дундаж хугацааг уншихад ойлгомжтой нэгжээр харуулна."""
    if seconds is None:
        return None
    total_minutes = round(seconds / 60)
    if total_minutes >= 24 * 60:
        return f'{total_minutes / (24 * 60):.1f} өдөр'
    if total_minutes >= 60:
        return f'{total_minutes / 60:.1f} цаг'
    return f'{total_minutes} минут'


@login_required
def hr_dashboard(request):
    """HR-ийн ажилтан болон хүсэлтийн бодит үзүүлэлт, хэлтсийн график."""
    employee = _active_employee(request.user)
    if employee.role != Employee.Role.HR:
        raise PermissionDenied('Энэ дашбоард зөвхөн хүний нөөцөд зориулагдсан.')

    filter_form = HRDashboardFilterForm(request.GET)
    context = {'filter_form': filter_form, 'dashboard_ready': filter_form.is_valid()}
    if not context['dashboard_ready']:
        return render(request, 'accounts/hr_dashboard.html', context)

    filters = filter_form.cleaned_data
    employees = Employee.objects.filter(is_active=True)
    if filters['department']:
        employees = employees.filter(department=filters['department'])
    registered_employees = employees.filter(
        registration_status=Employee.RegistrationStatus.REGISTERED,
        user__isnull=False,
    ).count()
    employee_count = employees.count()

    leave_requests = _dashboard_requests(filter_form)
    total_requests = leave_requests.count()
    approved_requests = leave_requests.filter(
        status=LeaveRequest.Status.APPROVED
    ).count()
    pending_requests = leave_requests.filter(
        status=LeaveRequest.Status.PENDING
    ).count()
    rejected_requests = leave_requests.filter(
        status=LeaveRequest.Status.REJECTED
    ).count()
    cancelled_requests = leave_requests.filter(
        status=LeaveRequest.Status.CANCELLED
    ).count()

    departments = list(
        leave_requests.values('employee__department')
        .annotate(
            total=Count('pk'),
            approved=Count('pk', filter=Q(status=LeaveRequest.Status.APPROVED)),
            pending=Count('pk', filter=Q(status=LeaveRequest.Status.PENDING)),
            rejected=Count('pk', filter=Q(status=LeaveRequest.Status.REJECTED)),
            cancelled=Count('pk', filter=Q(status=LeaveRequest.Status.CANCELLED)),
            approved_days=Sum(
                'approved_days',
                filter=Q(status=LeaveRequest.Status.APPROVED),
            ),
        )
        .order_by('employee__department')
    )
    largest_department_total = max(
        (department['total'] for department in departments), default=0
    )
    for department in departments:
        department['name'] = (
            department.pop('employee__department') or 'Хэлтэс бүртгэлгүй'
        )
        for status in ('approved', 'pending', 'rejected', 'cancelled'):
            department[f'{status}_bar_width'] = (
                department[status] / largest_department_total * 100
                if largest_department_total
                else 0
            )

    average_seconds = _average_resolution_seconds(leave_requests)
    context.update(
        {
            'employee_count': employee_count,
            'registered_employee_count': registered_employees,
            'registration_coverage': (
                registered_employees / employee_count * 100 if employee_count else 0
            ),
            'total_requests': total_requests,
            'approved_requests': approved_requests,
            'pending_requests': pending_requests,
            'rejected_requests': rejected_requests,
            'cancelled_requests': cancelled_requests,
            'average_resolution_time': _format_resolution_time(average_seconds),
            'departments': departments,
        }
    )
    return render(request, 'accounts/hr_dashboard.html', context)


def _excel_text(value):
    """Хэрэглэгчийн утгыг Excel-ийн томьёо гэж тайлбарлагдахаас хамгаална."""
    text = '' if value is None else str(value)
    if text.startswith(('\t', '\r', '\n')) or text.lstrip().startswith(
        ('=', '+', '-', '@')
    ):
        return f"'{text}"
    return text


@login_required
def export_approved_requests(request):
    """Цалин хөлсний ажилтанд зөвхөн HR-аар эцэслэн батлагдсан хүсэлтийг экспортлоно."""
    employee = _active_employee(request.user)
    if employee.role != Employee.Role.PAYROLL:
        raise PermissionDenied('Excel татах эрх зөвхөн санхүүгийн ажилтанд байна.')

    filter_form = HRDashboardFilterForm(request.GET)
    if not filter_form.is_valid():
        return HttpResponseBadRequest('Шүүлтүүрийн утгыг шалгана уу.')
    leave_requests = _dashboard_requests(filter_form)
    hr_approval = ApprovalRecord.objects.filter(
        leave_request_id=OuterRef('pk'),
        stage=ApprovalRecord.Stage.HR,
        decision=ApprovalRecord.Decision.APPROVED,
    ).order_by('-decided_at')
    approved_requests = (
        leave_requests.filter(
            status=LeaveRequest.Status.APPROVED,
            approval_stage=ApprovalStage.COMPLETE,
            approved_days__isnull=False,
        )
        .annotate(
            hr_approved_at=Subquery(hr_approval.values('decided_at')[:1]),
            has_final_hr_approval=Exists(hr_approval),
        )
        .filter(has_final_hr_approval=True)
        .order_by('start_date', 'employee__employee_id', 'pk')
    )

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Батлагдсан хүсэлт'
    headers = (
        'Ажилтны код',
        'Овог нэр',
        'Хэлтэс',
        'Цалингийн төрөл',
        'Чөлөөний төрөл',
        'Эхлэх огноо',
        'Дуусах огноо',
        'HR баталсан хоног',
        'Хүсэлт илгээсэн',
        'HR шийдвэрлэсэн',
    )
    worksheet.append(headers)
    for cell in worksheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='102747')
        cell.alignment = Alignment(vertical='center')

    for leave_request in approved_requests:
        approved_at = leave_request.hr_approved_at
        if approved_at:
            approved_at = timezone.localtime(approved_at).replace(tzinfo=None)
        worksheet.append(
            (
                _excel_text(leave_request.employee.employee_id),
                _excel_text(leave_request.employee.full_name),
                _excel_text(leave_request.employee.department),
                _excel_text(leave_request.leave_type.payroll_code),
                _excel_text(leave_request.leave_type.name_mn),
                leave_request.start_date,
                leave_request.end_date,
                leave_request.approved_days,
                timezone.localtime(leave_request.submitted_at).replace(tzinfo=None),
                approved_at,
            )
        )

    worksheet.freeze_panes = 'A2'
    worksheet.auto_filter.ref = worksheet.dimensions
    for column, width in {
        'A': 18,
        'B': 26,
        'C': 22,
        'D': 20,
        'E': 24,
        'F': 16,
        'G': 16,
        'H': 20,
        'I': 22,
        'J': 22,
    }.items():
        worksheet.column_dimensions[column].width = width
    for row in worksheet.iter_rows(min_row=2, min_col=6, max_col=7):
        for cell in row:
            cell.number_format = 'yyyy-mm-dd'
    for row in worksheet.iter_rows(min_row=2, min_col=9, max_col=10):
        for cell in row:
            cell.number_format = 'yyyy-mm-dd hh:mm'

    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type=(
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        ),
    )
    response['Content-Disposition'] = (
        'attachment; filename="leavehub-approved-requests.xlsx"'
    )
    return response


@login_required
def leave_request_detail(request, pk):
    """Хүсэлт гаргасан ажилтан, түүний удирдлага эсвэл HR-д дэлгэрэнгүйг харуулна."""
    employee = _active_employee(request.user)
    visible_requests = LeaveRequest.objects.all()
    if employee.role == Employee.Role.HR:
        visibility = Q()
    else:
        visibility = Q(employee=employee)
        if employee.role in MANAGER_ROLES:
            visibility |= Q(employee__manager=employee)
    leave_request = get_object_or_404(
        visible_requests.filter(visibility)
        .select_related('employee', 'leave_type')
        .prefetch_related('approval_records__approver'),
        pk=pk,
    )

    can_decide = (
        leave_request.status == LeaveRequest.Status.PENDING
        and (
            (
                leave_request.approval_stage == ApprovalStage.MANAGER
                and employee.role in MANAGER_ROLES
                and leave_request.employee.manager_id == employee.pk
            )
            or (
                leave_request.approval_stage == ApprovalStage.HR
                and employee.role == Employee.Role.HR
            )
        )
    )
    is_hr_approval = (
        can_decide and leave_request.approval_stage == ApprovalStage.HR
    )
    if leave_request.employee_id == employee.pk:
        back_url = reverse('accounts:my_leave_requests')
    elif (
        employee.role in MANAGER_ROLES
        and leave_request.employee.manager_id == employee.pk
    ):
        back_url = reverse('accounts:manager_leave_requests')
    elif (
        employee.role == Employee.Role.HR
        and leave_request.status == LeaveRequest.Status.PENDING
        and leave_request.approval_stage == ApprovalStage.HR
    ):
        back_url = reverse('accounts:hr_leave_requests')
    else:
        back_url = reverse('accounts:home')
    form = ApprovalDecisionForm(
        request.POST or None,
        is_hr_approval=is_hr_approval,
        initial_days=leave_request.calculated_days,
    )
    if request.method == 'POST':
        if not can_decide:
            raise PermissionDenied('Энэ хүсэлтэд шийдвэр өгөх эрхгүй байна.')
        if form.is_valid():
            try:
                decide_leave_request(
                    request_id=leave_request.pk,
                    actor=request.user,
                    decision=form.cleaned_data['decision'],
                    comments=form.cleaned_data['comments'],
                    approved_days=form.cleaned_data.get('approved_days'),
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, 'Хүсэлтийн шийдвэр бүртгэгдлээ.')
                return redirect(
                    'accounts:leave_request_detail',
                    pk=leave_request.pk,
                )
    return render(
        request,
        'accounts/leave_request_detail.html',
        {
            'leave_request': leave_request,
            'employee': employee,
            'form': form,
            'can_decide': can_decide,
            'is_hr_approval': is_hr_approval,
            'back_url': back_url,
        },
    )


def logout_view(request):
    """CSRF хамгаалалттай POST хүсэлтээр хэрэглэгчийг гаргана."""
    from django.contrib.auth import logout

    if request.method != 'POST':
        return HttpResponse(status=405)
    logout(request)
    messages.success(request, 'Системээс амжилттай гарлаа.')
    return redirect('accounts:login')
