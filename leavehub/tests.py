"""Бүртгэл, баталгаажуулалт, нэвтрэлт болон нууц үг сэргээх тест."""

import re
from contextlib import redirect_stdout
from datetime import date, datetime
from io import BytesIO, StringIO
from urllib.parse import urlparse

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import resolve, reverse
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import Workbook, load_workbook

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


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class EmployeeRegistrationTests(TestCase):
    """Ажилтны бүртгэл болон имэйл баталгаажуулах урсгалын тестүүд."""

    def create_employee(self, *, email='employee@example.com', is_active=True):
        return Employee.objects.create(
            employee_id='EMP001',
            full_name='Тест ажилтан',
            email=email,
            department='Санхүү',
            position='Нягтлан бодогч',
            role=Employee.Role.MANAGER,
            hire_date=date(2020, 1, 1),
            roster='5/2',
            is_active=is_active,
        )

    def register_employee(self, email='employee@example.com'):
        return self.client.post(
            '/register/',
            {
                'email': email,
                'password1': 'Test-Only-Strong-Password-2026!',
                'password2': 'Test-Only-Strong-Password-2026!',
                'role': Employee.Role.ADMIN,
            },
        )

    def test_registration_requires_active_hr_email_and_confirmation(self):
        employee = self.create_employee()
        response = self.register_employee()

        self.assertRedirects(response, '/register/pending/')
        user = User.objects.get(email=employee.email)
        employee.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password('Test-Only-Strong-Password-2026!'))
        self.assertNotEqual(user.password, 'Test-Only-Strong-Password-2026!')
        self.assertEqual(employee.user_id, user.pk)
        self.assertEqual(employee.role, Employee.Role.MANAGER)
        self.assertEqual(len(mail.outbox), 1)

        pending_login = self.client.post(
            '/login/',
            {'username': employee.email, 'password': 'Test-Only-Strong-Password-2026!'},
        )
        self.assertEqual(pending_login.status_code, 200)

        confirmation_url = re.search(r'http://testserver\S+', mail.outbox[0].body).group()
        confirmation_path = urlparse(confirmation_url).path
        self.assertEqual(self.client.get(confirmation_path).status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

        confirmed = self.client.post(confirmation_path)
        self.assertEqual(confirmed.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(self.client.post(confirmation_path).status_code, 400)

        login = self.client.post(
            '/login/',
            {'username': employee.email, 'password': 'Test-Only-Strong-Password-2026!'},
        )
        self.assertRedirects(login, '/')

        duplicate_client = self.client_class()
        duplicate = duplicate_client.post(
            '/register/',
            {
                'email': employee.email,
                'password1': 'Test-Only-Strong-Password-2026!',
                'password2': 'Test-Only-Strong-Password-2026!',
            },
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(User.objects.filter(email__iexact=employee.email).count(), 1)

    def test_inactive_employee_cannot_register(self):
        employee = self.create_employee(is_active=False)

        response = self.register_employee()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email=employee.email).exists())
        self.assertIsNone(Employee.objects.get(pk=employee.pk).user_id)
        unknown = self.register_employee('unknown@example.com')
        self.assertEqual(unknown.status_code, 200)
        self.assertFalse(User.objects.filter(email='unknown@example.com').exists())

    def test_console_backend_prints_readable_verification_url_in_debug(self):
        self.create_employee()
        output = StringIO()

        with (
            override_settings(
                EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend',
                DEBUG=True,
            ),
            redirect_stdout(output),
        ):
            response = self.register_employee()

        self.assertRedirects(response, '/register/pending/')
        url_match = re.search(
            r'Имэйл баталгаажуулах холбоос: (http://testserver\S+)',
            output.getvalue(),
        )
        self.assertIsNotNone(url_match)
        verification_url = url_match.group(1)
        self.assertEqual(
            resolve(urlparse(verification_url).path).url_name,
            'verify_email',
        )

    def test_console_backend_does_not_print_url_when_debug_is_disabled(self):
        self.create_employee()
        output = StringIO()

        with (
            override_settings(
                EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend',
                DEBUG=False,
            ),
            redirect_stdout(output),
        ):
            response = self.register_employee()

        self.assertRedirects(response, '/register/pending/')
        self.assertNotIn('Имэйл баталгаажуулах холбоос:', output.getvalue())

    def test_non_console_backend_does_not_print_url_in_debug(self):
        self.create_employee()
        output = StringIO()

        with redirect_stdout(output):
            response = self.register_employee()

        self.assertRedirects(response, '/register/pending/')
        self.assertNotIn('Имэйл баталгаажуулах холбоос:', output.getvalue())

    def test_expired_confirmation_link_cannot_activate_user(self):
        employee = self.create_employee()
        self.register_employee()
        user = User.objects.get(email=employee.email)
        confirmation_url = re.search(r'http://testserver\S+', mail.outbox[0].body).group()

        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            response = self.client.post(urlparse(confirmation_url).path)

        self.assertEqual(response.status_code, 400)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_password_reset_uses_email_backend_and_updates_password(self):
        user = User.objects.create_user(
            'employee@example.com',
            'Old-Strong-Password-2026!',
            is_active=True,
        )

        response = self.client.post('/password-reset/', {'email': user.email})

        self.assertRedirects(response, '/password-reset/done/')
        self.assertEqual(len(mail.outbox), 1)
        reset_url = re.search(r'http://testserver\S+', mail.outbox[0].body).group()
        reset_path = urlparse(reset_url).path
        redirect_response = self.client.get(reset_path)
        self.assertEqual(redirect_response.status_code, 302)
        confirm_path = urlparse(redirect_response.url).path

        confirmation = self.client.get(confirm_path)
        self.assertEqual(confirmation.status_code, 200)
        self.assertContains(confirmation, 'Шинэ нууц үг тохируулах')
        completion = self.client.post(
            confirm_path,
            {
                'new_password1': 'New-Strong-Password-2026!',
                'new_password2': 'New-Strong-Password-2026!',
            },
        )
        self.assertRedirects(completion, '/password-reset/complete/')
        user.refresh_from_db()
        self.assertTrue(user.check_password('New-Strong-Password-2026!'))


class LeaveRequestWorkflowTests(TestCase):
    """Хүсэлт, шаталсан зөвшөөрөл, үлдэгдэл болон харагдах эрхийн тест."""

    def create_user_employee(self, employee_id, email, role, *, manager=None):
        user = User.objects.create_user(email, 'Test-Only-Strong-Password-2026!', is_active=True)
        employee = Employee.objects.create(
            employee_id=employee_id,
            full_name=f'Ажилтан {employee_id}',
            email=email,
            user=user,
            department='Санхүү',
            position='Ажилтан',
            role=role,
            manager=manager,
            hire_date=date(2020, 1, 1),
            roster='5/2',
        )
        return user, employee

    def setUp(self):
        self.manager_user, self.manager = self.create_user_employee(
            'MGR001', 'manager@example.com', Employee.Role.MANAGER
        )
        self.employee_user, self.employee = self.create_user_employee(
            'EMP101',
            'worker@example.com',
            Employee.Role.EMPLOYEE,
            manager=self.manager,
        )
        self.hr_user, self.hr = self.create_user_employee(
            'HR001', 'hr@example.com', Employee.Role.HR
        )
        self.annual_type = LeaveType.objects.create(
            code='ANNUAL',
            name_mn='Ээлжийн амралт',
            payroll_code='ANNUAL',
            deducts_annual_balance=True,
        )
        self.paid_type = LeaveType.objects.create(
            code='PAID',
            name_mn='Цалинтай чөлөө',
            payroll_code='PAID',
            deducts_annual_balance=False,
        )
        self.balance = LeaveBalance.objects.create(
            employee=self.employee,
            as_of_date=date(2026, 1, 1),
            entitlement_days=15,
            used_days=5,
        )
        for day, status in (
            (1, WorkSchedule.DayStatus.WORK),
            (2, WorkSchedule.DayStatus.REST),
            (3, WorkSchedule.DayStatus.WORK),
            (4, WorkSchedule.DayStatus.REST),
            (5, WorkSchedule.DayStatus.WORK),
        ):
            WorkSchedule.objects.create(
                employee=self.employee,
                work_date=date(2026, 1, day),
                day_status=status,
                scheduled_hours=8 if status == WorkSchedule.DayStatus.WORK else 0,
            )

    def submit_request(self, *, leave_type='ANNUAL', start='2026-01-01', end='2026-01-03'):
        self.client.force_login(self.employee_user)
        return self.client.post(
            reverse('accounts:create_leave_request'),
            {
                'leave_type': leave_type,
                'start_date': start,
                'end_date': end,
                'reason': 'Гэр бүлийн шалтгаантай',
            },
        )

    def test_hr_alone_finalizes_days_and_updates_annual_balance(self):
        response = self.submit_request()

        leave_request = LeaveRequest.objects.get()
        self.assertRedirects(
            response,
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
        )
        self.assertEqual(leave_request.calculated_days, 2)
        self.assertEqual(leave_request.approval_stage, ApprovalStage.MANAGER)
        self.assertIsNone(leave_request.approved_days)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.used_days, 5)
        detail_url = reverse('accounts:leave_request_detail', args=(leave_request.pk,))
        self.assertContains(self.client.get(detail_url), 'Хуваариар тооцсон хоног')

        self.client.force_login(self.manager_user)
        manager_decision = self.client.post(
            detail_url,
            {'decision': ApprovalRecord.Decision.APPROVED, 'comments': 'Зөвшөөрөв'},
        )
        self.assertRedirects(
            manager_decision,
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
        )
        leave_request.refresh_from_db()
        self.assertEqual(leave_request.status, LeaveRequest.Status.PENDING)
        self.assertEqual(leave_request.approval_stage, ApprovalStage.HR)
        self.assertIsNone(leave_request.approved_days)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.used_days, 5)

        manager_cannot_approve_hr_stage = self.client.post(
            detail_url,
            {'decision': ApprovalRecord.Decision.APPROVED},
        )
        self.assertEqual(manager_cannot_approve_hr_stage.status_code, 403)

        self.client.force_login(self.hr_user)
        hr_queue = self.client.get(reverse('accounts:hr_leave_requests'))
        self.assertContains(hr_queue, self.employee.full_name)
        self.assertContains(self.client.get(detail_url), 'HR-ийн эцсийн шийдвэр')
        hr_decision = self.client.post(
            detail_url,
            {
                'decision': ApprovalRecord.Decision.APPROVED,
                'approved_days': '1',
                'comments': 'Нэг хоногоор батлав',
            },
        )
        self.assertRedirects(
            hr_decision,
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
        )
        leave_request.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(leave_request.status, LeaveRequest.Status.APPROVED)
        self.assertEqual(leave_request.approval_stage, ApprovalStage.COMPLETE)
        self.assertEqual(leave_request.calculated_days, 2)
        self.assertEqual(leave_request.approved_days, 1)
        self.assertEqual(self.balance.used_days, 6)
        self.assertEqual(self.balance.remaining_days, 9)
        self.assertEqual(leave_request.approval_records.count(), 2)
        self.assertEqual(
            leave_request.approval_records.get(stage=ApprovalRecord.Stage.HR).approved_days,
            1,
        )
        self.assertContains(self.client.get(detail_url), 'HR баталсан хоног')

    def test_dates_overlap_balance_and_schedule_are_checked(self):
        invalid_date = self.submit_request(start='2026-02-30', end='2026-03-01')
        self.assertEqual(invalid_date.status_code, 200)
        self.assertContains(invalid_date, 'Огноог YYYY-MM-DD хэлбэрээр зөв оруулна уу.')
        self.assertFalse(LeaveRequest.objects.exists())

        reversed_dates = self.submit_request(start='2026-01-03', end='2026-01-01')
        self.assertEqual(reversed_dates.status_code, 200)
        self.assertContains(reversed_dates, 'Дуусах огноо эхлэх огнооноос өмнө')
        self.assertFalse(LeaveRequest.objects.exists())

        no_schedule = self.submit_request(start='2026-01-06', end='2026-01-06')
        self.assertEqual(no_schedule.status_code, 200)
        self.assertContains(no_schedule, 'ажлын хуваарь бүрэн байхгүй')
        self.assertFalse(LeaveRequest.objects.exists())

        self.balance.used_days = 14
        self.balance.save(update_fields=('used_days',))
        insufficient = self.submit_request()
        self.assertEqual(insufficient.status_code, 200)
        self.assertContains(insufficient, 'үлдэгдэл хүрэлцэхгүй')
        self.assertFalse(LeaveRequest.objects.exists())

        self.balance.used_days = 5
        self.balance.save(update_fields=('used_days',))
        self.submit_request()
        overlap = self.submit_request(start='2026-01-03', end='2026-01-04')
        self.assertEqual(overlap.status_code, 200)
        self.assertContains(overlap, 'давхцсан хүсэлт')
        self.assertEqual(LeaveRequest.objects.count(), 1)

    def test_request_requires_a_manager_in_the_hr_record(self):
        self.employee.manager = None
        self.employee.save(update_fields=('manager',))

        response = self.submit_request(leave_type='PAID')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Шууд удирдлагын бүртгэл байхгүй')
        self.assertFalse(LeaveRequest.objects.exists())

    def test_hr_rechecks_balance_before_final_approval(self):
        self.submit_request()
        leave_request = LeaveRequest.objects.get()
        self.client.force_login(self.manager_user)
        self.client.post(
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
            {'decision': ApprovalRecord.Decision.APPROVED},
        )

        self.balance.used_days = 14
        self.balance.save(update_fields=('used_days',))
        self.client.force_login(self.hr_user)
        response = self.client.post(
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
            {
                'decision': ApprovalRecord.Decision.APPROVED,
                'approved_days': '2',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'HR-ийн баталсан хоногт амралтын үлдэгдэл хүрэлцэхгүй')
        leave_request.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(leave_request.status, LeaveRequest.Status.PENDING)
        self.assertEqual(leave_request.approval_stage, ApprovalStage.HR)
        self.assertIsNone(leave_request.approved_days)
        self.assertEqual(self.balance.used_days, 14)
        self.assertEqual(leave_request.approval_records.count(), 1)

    def test_hr_rejection_does_not_deduct_balance(self):
        self.submit_request()
        leave_request = LeaveRequest.objects.get()
        self.client.force_login(self.manager_user)
        self.client.post(
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
            {'decision': ApprovalRecord.Decision.APPROVED},
        )

        self.client.force_login(self.hr_user)
        response = self.client.post(
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
            {'decision': ApprovalRecord.Decision.REJECTED, 'comments': 'Батлах боломжгүй'},
        )

        self.assertRedirects(
            response,
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
        )
        leave_request.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(leave_request.status, LeaveRequest.Status.REJECTED)
        self.assertEqual(leave_request.approval_stage, ApprovalStage.COMPLETE)
        self.assertIsNone(leave_request.approved_days)
        self.assertEqual(self.balance.used_days, 5)

    def test_paid_leave_hr_confirmation_does_not_change_annual_balance(self):
        response = self.submit_request(leave_type='PAID')
        leave_request = LeaveRequest.objects.get()
        self.assertRedirects(
            response,
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
        )

        self.client.force_login(self.manager_user)
        self.client.post(
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
            {'decision': ApprovalRecord.Decision.APPROVED},
        )
        self.client.force_login(self.hr_user)
        self.client.post(
            reverse('accounts:leave_request_detail', args=(leave_request.pk,)),
            {
                'decision': ApprovalRecord.Decision.APPROVED,
                'approved_days': '2',
            },
        )

        leave_request.refresh_from_db()
        self.balance.refresh_from_db()
        self.assertEqual(leave_request.status, LeaveRequest.Status.APPROVED)
        self.assertEqual(leave_request.approved_days, 2)
        self.assertEqual(self.balance.used_days, 5)

    def test_manager_hr_and_employee_request_visibility_is_scoped(self):
        own_request = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type=self.paid_type,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 1),
            reason='Өөрийн хүсэлт',
            calculated_days=1,
        )
        other_manager_user, other_manager = self.create_user_employee(
            'MGR002', 'manager2@example.com', Employee.Role.MANAGER
        )
        _, other_employee = self.create_user_employee(
            'EMP102',
            'worker2@example.com',
            Employee.Role.EMPLOYEE,
            manager=other_manager,
        )
        other_request = LeaveRequest.objects.create(
            employee=other_employee,
            leave_type=self.paid_type,
            start_date=date(2026, 1, 2),
            end_date=date(2026, 1, 2),
            reason='Бусдын хүсэлт',
            calculated_days=0,
        )

        self.client.force_login(self.employee_user)
        home = self.client.get(reverse('accounts:home'))
        self.assertContains(home, '10 өдөр')
        balance_page = self.client.get(reverse('accounts:leave_balance'))
        self.assertContains(balance_page, '10')
        own_list = self.client.get(reverse('accounts:my_leave_requests'))
        self.assertEqual(
            list(own_list.context['leave_requests'].values_list('pk', flat=True)),
            [own_request.pk],
        )
        self.assertEqual(
            self.client.get(
                reverse('accounts:leave_request_detail', args=(other_request.pk,))
            ).status_code,
            404,
        )

        self.client.force_login(self.manager_user)
        self.assertEqual(
            self.client.get(reverse('accounts:hr_leave_requests')).status_code,
            403,
        )
        manager_list = self.client.get(reverse('accounts:manager_leave_requests'))
        self.assertContains(manager_list, self.employee.full_name)
        self.assertNotContains(manager_list, other_employee.full_name)
        self.assertEqual(
            self.client.post(
                reverse('accounts:leave_request_detail', args=(other_request.pk,)),
                {'decision': ApprovalRecord.Decision.APPROVED},
            ).status_code,
            404,
        )

        self.client.post(
            reverse('accounts:leave_request_detail', args=(own_request.pk,)),
            {'decision': ApprovalRecord.Decision.APPROVED},
        )
        self.client.force_login(other_manager_user)
        self.assertNotContains(
            self.client.get(reverse('accounts:manager_leave_requests')),
            self.employee.full_name,
        )


class HRDashboardAndPayrollExportTests(TestCase):
    """HR дашбоардын өгөгдөл, шүүлтүүр, Excel экспортын тест."""

    def setUp(self):
        self.hr_user, self.hr_employee = self.create_employee(
            'HR001', 'hr@example.com', Employee.Role.HR, 'Хүний нөөц',
            registered=True,
        )
        self.manager_user, self.manager = self.create_employee(
            'MGR001', 'manager@example.com', Employee.Role.MANAGER, 'Санхүү',
            registered=True,
        )
        self.employee_user, self.employee = self.create_employee(
            'EMP001', 'employee@example.com', Employee.Role.EMPLOYEE, 'Санхүү',
            registered=True,
        )
        self.unregistered_employee = Employee.objects.create(
            employee_id='EMP002',
            full_name='Бүртгүүлээгүй ажилтан',
            email='not-registered@example.com',
            department='Үйл ажиллагаа',
            position='Ажилтан',
            role=Employee.Role.EMPLOYEE,
            hire_date=date(2020, 1, 1),
            roster='5/2',
        )
        self.payroll_user, _ = self.create_employee(
            'PAY001', 'payroll@example.com', Employee.Role.PAYROLL, 'Санхүү',
        )
        self.annual_type = LeaveType.objects.create(
            code='ANNUAL',
            name_mn='Ээлжийн амралт',
            payroll_code='ANNUAL',
        )
        self.paid_type = LeaveType.objects.create(
            code='PAID',
            name_mn='Цалинтай чөлөө',
            payroll_code='PAID',
        )
        self.approved_request = self.create_request(
            'APPROVED',
            self.annual_type,
            date(2026, 1, 10),
            approved_days=2,
        )
        self.rejected_request = self.create_request(
            'REJECTED',
            self.paid_type,
            date(2026, 1, 20),
        )
        self.create_request('PENDING', self.annual_type, date(2026, 1, 15))
        self.create_request('CANCELLED', self.annual_type, date(2026, 1, 18))
        self.create_request(
            'PENDING',
            self.annual_type,
            date(2026, 1, 17),
            employee=self.unregistered_employee,
        )
        self.unverified_approval = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type=self.annual_type,
            start_date=date(2026, 1, 25),
            end_date=date(2026, 1, 25),
            reason='Excel-д орох ёсгүй',
            calculated_days=1,
            approved_days=1,
            status=LeaveRequest.Status.APPROVED,
            approval_stage=ApprovalStage.COMPLETE,
        )

    def create_employee(self, employee_id, email, role, department, *, registered=False):
        user = User.objects.create_user(
            email, 'Test-Only-Strong-Password-2026!', is_active=True
        )
        employee = Employee.objects.create(
            employee_id=employee_id,
            full_name=f'Ажилтан {employee_id}',
            email=email,
            user=user,
            department=department,
            position='Ажилтан',
            role=role,
            hire_date=date(2020, 1, 1),
            roster='5/2',
            registration_status=(
                Employee.RegistrationStatus.REGISTERED
                if registered
                else Employee.RegistrationStatus.NOT_REGISTERED
            ),
        )
        return user, employee

    def create_request(
        self,
        status,
        leave_type,
        start_date,
        *,
        approved_days=None,
        employee=None,
    ):
        employee = employee or self.employee
        leave_request = LeaveRequest.objects.create(
            employee=employee,
            leave_type=leave_type,
            start_date=start_date,
            end_date=start_date + (date(2026, 1, 12) - date(2026, 1, 10))
            if status == 'APPROVED'
            else start_date,
            reason='Туршилтын хүсэлт',
            calculated_days=2 if status == 'APPROVED' else 1,
            approved_days=approved_days,
            status=status,
            approval_stage=(
                ApprovalStage.COMPLETE
                if status in ('APPROVED', 'REJECTED', 'CANCELLED')
                else ApprovalStage.MANAGER
            ),
        )
        submitted_at = timezone.make_aware(datetime(2026, 1, 1, 8))
        LeaveRequest.objects.filter(pk=leave_request.pk).update(
            submitted_at=submitted_at
        )
        if status in ('APPROVED', 'REJECTED'):
            if status == 'APPROVED':
                decisions = (
                    (
                        ApprovalRecord.Stage.MANAGER,
                        ApprovalRecord.Decision.APPROVED,
                        timezone.make_aware(datetime(2026, 1, 1, 20)),
                        None,
                    ),
                    (
                        ApprovalRecord.Stage.HR,
                        ApprovalRecord.Decision.APPROVED,
                        timezone.make_aware(datetime(2026, 1, 2, 8)),
                        approved_days,
                    ),
                )
            else:
                decisions = (
                    (
                        ApprovalRecord.Stage.MANAGER,
                        ApprovalRecord.Decision.REJECTED,
                        timezone.make_aware(datetime(2026, 1, 1, 10)),
                        None,
                    ),
                )
            for stage, decision, decided_at, days in decisions:
                record = ApprovalRecord.objects.create(
                    leave_request=leave_request,
                    approver=self.hr_user,
                    stage=stage,
                    decision=decision,
                    approved_days=days,
                )
                ApprovalRecord.objects.filter(pk=record.pk).update(
                    decided_at=decided_at
                )
        return leave_request

    def test_hr_dashboard_metrics_filters_and_department_breakdown(self):
        self.client.force_login(self.hr_user)
        url = reverse('accounts:hr_dashboard')
        response = self.client.get(
            url,
            {
                'from_date': '2026-01-10',
                'to_date': '2026-01-20',
                'department': 'Санхүү',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['employee_count'], 3)
        self.assertEqual(response.context['registered_employee_count'], 2)
        self.assertAlmostEqual(response.context['registration_coverage'], 66.6667, places=3)
        self.assertEqual(response.context['total_requests'], 4)
        self.assertEqual(response.context['approved_requests'], 1)
        self.assertEqual(response.context['pending_requests'], 1)
        self.assertEqual(response.context['rejected_requests'], 1)
        self.assertEqual(response.context['cancelled_requests'], 1)
        self.assertEqual(response.context['average_resolution_time'], '13.0 цаг')
        self.assertEqual(len(response.context['departments']), 1)
        self.assertEqual(response.context['departments'][0]['total'], 4)
        self.assertContains(response, 'Хэлтэс бүрийн хүсэлтийн график')
        self.assertContains(response, 'Батлагдсан хүсэлт')

        all_departments = self.client.get(
            url,
            {'from_date': '2026-01-10', 'to_date': '2026-01-20'},
        )
        self.assertEqual(
            [department['name'] for department in all_departments.context['departments']],
            ['Санхүү', 'Үйл ажиллагаа'],
        )

        annual_only = self.client.get(
            url,
            {
                'from_date': '2026-01-10',
                'to_date': '2026-01-20',
                'department': 'Санхүү',
                'leave_type': 'ANNUAL',
            },
        )
        self.assertEqual(annual_only.context['total_requests'], 3)
        self.assertEqual(annual_only.context['rejected_requests'], 0)

        overlapping_day = self.client.get(
            url,
            {
                'from_date': '2026-01-12',
                'to_date': '2026-01-12',
                'department': 'Санхүү',
                'leave_type': 'ANNUAL',
            },
        )
        self.assertEqual(overlapping_day.context['total_requests'], 1)
        self.assertEqual(overlapping_day.context['approved_requests'], 1)

        invalid_range = self.client.get(
            url,
            {'from_date': '2026-02-01', 'to_date': '2026-01-01'},
        )
        self.assertFalse(invalid_range.context['dashboard_ready'])
        self.assertNotIn('total_requests', invalid_range.context)

    def test_payroll_export_includes_only_final_hr_approved_requests(self):
        Employee.objects.filter(pk=self.employee.pk).update(full_name='=1+1')
        self.client.force_login(self.payroll_user)
        response = self.client.get(
            reverse('accounts:export_approved_requests'),
            {'from_date': '2026-01-10', 'to_date': '2026-01-31'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            'attachment; filename="leavehub-approved-requests.xlsx"',
            response['Content-Disposition'],
        )
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        worksheet = workbook['Батлагдсан хүсэлт']
        rows = list(worksheet.values)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], 'EMP001')
        self.assertEqual(rows[1][1], "'=1+1")
        self.assertEqual(rows[1][7], 2)
        self.assertNotIn('Шалтгаан', rows[0])

    def test_dashboard_and_export_are_role_restricted(self):
        dashboard_url = reverse('accounts:hr_dashboard')
        export_url = reverse('accounts:export_approved_requests')

        self.client.force_login(self.payroll_user)
        self.assertEqual(self.client.get(dashboard_url).status_code, 403)
        self.assertContains(self.client.get(reverse('accounts:home')), 'Excel')

        self.client.force_login(self.hr_user)
        self.assertEqual(self.client.get(export_url).status_code, 403)
        self.assertContains(self.client.get(reverse('accounts:home')), 'HR дашбоард')

        self.client.force_login(self.employee_user)
        self.assertEqual(self.client.get(dashboard_url).status_code, 403)
        self.assertEqual(self.client.get(export_url).status_code, 403)

        self.client.force_login(self.payroll_user)
        invalid_export = self.client.get(
            export_url,
            {'from_date': '2026-02-01', 'to_date': '2026-01-01'},
        )
        self.assertEqual(invalid_export.status_code, 400)


class EmployeeExcelImportTests(TestCase):
    """Admin-аас ажилтны жагсаалтыг Excel-ээр оруулах тест."""

    HEADER = (
        'Ажилтны код', 'Овог нэр', 'Имэйл хаяг', 'Хэлтэс', 'Албан тушаал',
        'Ажилд орсон огноо', 'Ээлжийн хуваарийн нэр', 'Системийн үүрэг', 'Удирдлагын код',
    )

    def setUp(self):
        self.url = reverse('admin:leavehub_employee_import')
        self.client.force_login(User.objects.create_superuser('admin@example.com', 'x'))

    def row(self, code, *, email=None, hired=datetime(2024, 1, 2), role=None, manager=None):
        return (
            code, f'Ажилтан {code}', email or f'{code}@example.com', 'Санхүү',
            'Нягтлан', hired, '5/2', role, manager,
        )

    def upload(self, *rows, header=HEADER):
        workbook = Workbook()
        for row in (header, *rows):
            workbook.active.append(row)
        output = BytesIO()
        workbook.save(output)
        return self.client.post(
            self.url, {'file': SimpleUploadedFile('list.xlsx', output.getvalue())}
        )

    def test_list_is_imported_with_managers_and_defaults(self):
        boss = Employee.objects.create(
            employee_id='BOSS', full_name='Дарга', email='boss@example.com',
            department='Санхүү', position='Захирал', role=Employee.Role.MANAGER,
            hire_date=date(2020, 1, 1), roster='5/2',
        )
        response = self.upload(
            self.row(1001, manager='M1'),
            (None,) * len(self.HEADER),
            self.row('M1', hired='2023.05.06', role='Менежер', manager='boss'),
        )

        self.assertRedirects(response, reverse('admin:leavehub_employee_changelist'))
        employee = Employee.objects.get(employee_id='1001')
        manager = Employee.objects.get(employee_id='M1')
        self.assertEqual(employee.manager, manager)
        self.assertEqual(employee.role, Employee.Role.EMPLOYEE)
        self.assertEqual(employee.hire_date, date(2024, 1, 2))
        self.assertTrue(employee.is_active)
        self.assertEqual(manager.manager, boss)
        self.assertEqual(manager.role, Employee.Role.MANAGER)
        self.assertEqual(manager.hire_date, date(2023, 5, 6))

    def test_any_bad_row_rejects_the_whole_file(self):
        response = self.upload(
            self.row('E1'),
            self.row('e1', email='other@example.com'),
            self.row('E3', email='E1@example.com'),
            self.row('E4', hired='буруу'),
            self.row('E5', role='BOSS'),
            self.row('E6', manager='NOPE'),
            self.row('E7', manager='E7'),
            self.row('E8', email='not-an-email'),
            self.row('E9', hired=45000),
        )

        self.assertEqual(response.status_code, 200)
        for number in range(3, 11):
            self.assertContains(response, f'{number}-р мөр')
        self.assertNotContains(response, '2-р мөр')
        self.assertFalse(Employee.objects.exists())

    def test_existing_employee_is_not_overwritten(self):
        self.upload(self.row('E1'))
        response = self.upload(self.row('E1', email='new@example.com'), self.row('E2'))

        self.assertContains(response, 'ажилтны код давхардсан')
        self.assertEqual(Employee.objects.get().email, 'E1@example.com')

    def test_invalid_files_show_form_errors(self):
        for name, content in (('a.xlsx', b'not excel'), ('a.csv', b'a,b')):
            response = self.client.post(
                self.url, {'file': SimpleUploadedFile(name, content)}
            )
            self.assertContains(response, '.xlsx файл оруулна уу')
        self.assertContains(self.upload(self.row('E1')[:3], header=self.HEADER[:3]), 'багана алга')
        self.assertContains(self.upload(), 'ажилтны мөр алга')

    def test_downloaded_template_matches_import(self):
        response = self.client.get(reverse('admin:leavehub_employee_import_template'))
        worksheet = load_workbook(BytesIO(response.content)).active
        header = [cell.value for cell in worksheet[1]]

        self.assertRedirects(
            self.upload(self.row('E1')[:7], header=header),
            reverse('admin:leavehub_employee_changelist'),
        )

    def test_add_permission_is_required(self):
        self.client.force_login(
            User.objects.create_user('staff@example.com', 'x', is_staff=True)
        )
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.upload(self.row('E1')).status_code, 403)
        self.assertFalse(Employee.objects.exists())
