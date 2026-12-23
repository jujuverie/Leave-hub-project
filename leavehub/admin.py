"""LeaveHub загваруудыг Django admin хэсэгт бүртгэж удирдах тохиргоо."""

from io import BytesIO

from django.contrib import admin, messages
from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path
from openpyxl import Workbook

from .forms import EmailUserChangeForm, EmailUserCreationForm, EmployeeImportForm
from .models import (
    ApprovalRecord,
    Employee,
    LeaveBalance,
    LeaveRequest,
    LeaveType,
    User,
    WorkSchedule,
)
from .services import EMPLOYEE_IMPORT_COLUMNS, import_employees


@admin.register(User)
class LeaveHubUserAdmin(UserAdmin):
    """Нэвтрэх нэр болгон имэйл харуулдаг хэрэглэгчийн админ."""

    form = EmailUserChangeForm
    add_form = EmailUserCreationForm
    ordering = ('email',)
    list_display = ('email', 'first_name', 'last_name', 'is_staff', 'is_active')
    search_fields = ('email', 'first_name', 'last_name')
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Хувийн мэдээлэл', {'fields': ('first_name', 'last_name')}),
        (
            'Эрх ба төлөв',
            {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')},
        ),
        ('Огноо', {'fields': ('last_login', 'date_joined')}),
    )
    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': ('email', 'password1', 'password2', 'is_staff', 'is_active'),
            },
        ),
    )
    filter_horizontal = ('groups', 'user_permissions')


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    """Ажилтны мэдээлэл, удирдлага болон хэрэглэгчийн холбоосын админ."""

    list_display = ('employee_id', 'full_name', 'department', 'position', 'role', 'is_active')
    list_filter = ('department', 'role', 'work_condition', 'is_active')
    search_fields = ('employee_id', 'full_name', 'email', 'department', 'position')
    autocomplete_fields = ('manager', 'user')

    def get_urls(self):
        return [
            path(
                'import/',
                self.admin_site.admin_view(self.import_view),
                name='leavehub_employee_import',
            ),
            path(
                'import/template/',
                self.admin_site.admin_view(self.import_template_view),
                name='leavehub_employee_import_template',
            ),
            *super().get_urls(),
        ]

    def import_view(self, request):
        """Excel жагсаалтаас олон ажилтныг нэг дор нэмнэ."""
        if not self.has_add_permission(request):
            raise PermissionDenied
        form = EmployeeImportForm(request.POST or None, request.FILES or None)
        if request.method == 'POST' and form.is_valid():
            try:
                employees = import_employees(form.cleaned_data['file'])
            except ValidationError as error:
                form.add_error(None, error)
            else:
                LogEntry.objects.log_actions(
                    request.user.pk, employees, ADDITION, 'Excel-ээс импортолсон.'
                )
                self.message_user(
                    request, f'{len(employees)} ажилтан нэмэгдлээ.', messages.SUCCESS
                )
                return redirect('admin:leavehub_employee_changelist')
        return TemplateResponse(
            request,
            'admin/leavehub/employee/import.html',
            {
                **self.admin_site.each_context(request),
                'title': 'Ажилтнуудыг Excel-ээс оруулах',
                'opts': self.opts,
                'form': form,
                'columns': EMPLOYEE_IMPORT_COLUMNS,
            },
        )

    def import_template_view(self, request):
        """Зөв толгой мөртэй хоосон Excel загвар татуулна."""
        if not self.has_add_permission(request):
            raise PermissionDenied
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = 'Employees'
        worksheet.append([label for _, label, _ in EMPLOYEE_IMPORT_COLUMNS])
        for column in worksheet.columns:
            worksheet.column_dimensions[column[0].column_letter].width = 24
        output = BytesIO()
        workbook.save(output)
        return HttpResponse(
            output.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={
                'Content-Disposition': 'attachment; filename="employee_import_template.xlsx"'
            },
        )


@admin.register(LeaveType)
class LeaveTypeAdmin(admin.ModelAdmin):
    """Чөлөөний төрлийн тохиргооны админ."""

    list_display = ('code', 'name_mn', 'payroll_code', 'deducts_annual_balance', 'is_active')
    list_filter = ('deducts_annual_balance', 'requires_hr_approval', 'is_active')
    search_fields = ('code', 'name_mn', 'name_en', 'payroll_code')


@admin.register(LeaveBalance)
class LeaveBalanceAdmin(admin.ModelAdmin):
    """Амралтын эрх болон үлдэгдлийг харах админ."""

    list_display = ('employee', 'as_of_date', 'entitlement_days', 'used_days', 'remaining_days')
    list_filter = ('as_of_date',)
    search_fields = ('employee__employee_id', 'employee__full_name')
    autocomplete_fields = ('employee',)
    readonly_fields = ('remaining_days',)


@admin.register(WorkSchedule)
class WorkScheduleAdmin(admin.ModelAdmin):
    """Ажилтны өдөр тутмын ажлын хуваарийн админ."""

    list_display = ('employee', 'work_date', 'day_status', 'scheduled_hours')
    list_filter = ('day_status', 'work_date')
    search_fields = ('employee__employee_id', 'employee__full_name')
    autocomplete_fields = ('employee',)
    date_hierarchy = 'work_date'


class ApprovalRecordInline(admin.TabularInline):
    """Хүсэлтийн хуудсанд зөвшөөрлийн түүхийг харуулах мөр."""

    model = ApprovalRecord
    extra = 0
    can_delete = False
    readonly_fields = (
        'approver',
        'stage',
        'decision',
        'approved_days',
        'comments',
        'decided_at',
    )

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    """Хүсэлтийн мэдээллийг харах; шийдвэрийг зөвхөн workflow-оор бүртгэнэ."""

    list_display = (
        'employee',
        'leave_type',
        'start_date',
        'end_date',
        'calculated_days',
        'approved_days',
        'status',
        'approval_stage',
    )
    list_filter = ('status', 'approval_stage', 'leave_type', 'submitted_at')
    search_fields = ('employee__employee_id', 'employee__full_name', 'reason')
    autocomplete_fields = ('employee', 'leave_type')
    date_hierarchy = 'submitted_at'
    inlines = (ApprovalRecordInline,)
    readonly_fields = (
        'employee',
        'leave_type',
        'start_date',
        'end_date',
        'reason',
        'calculated_days',
        'approved_days',
        'status',
        'approval_stage',
        'submitted_at',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ApprovalRecord)
class ApprovalRecordAdmin(admin.ModelAdmin):
    """Зөвшөөрөл, татгалзлын өөрчлөгдөхгүй түүхийг харах админ."""

    list_display = ('leave_request', 'approver', 'stage', 'decision', 'approved_days', 'decided_at')
    list_filter = ('stage', 'decision', 'decided_at')
    search_fields = ('leave_request__employee__full_name', 'approver__email', 'comments')
    autocomplete_fields = ('leave_request', 'approver')
    date_hierarchy = 'decided_at'
    readonly_fields = (
        'leave_request',
        'approver',
        'stage',
        'decision',
        'approved_days',
        'comments',
        'decided_at',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
