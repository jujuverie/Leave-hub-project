"""Хэрэглэгч, ажилтан, чөлөө болон ажлын хуваарийн өгөгдлийн загварууд."""

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q


class UserManager(BaseUserManager):
    """Имэйлээр хэрэглэгч үүсгэх менежер."""

    use_in_migrations = True

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('Имэйл хаяг заавал шаардлагатай.')
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)

        if not extra_fields.get('is_staff'):
            raise ValueError('Супер хэрэглэгч staff эрхтэй байх ёстой.')
        if not extra_fields.get('is_superuser'):
            raise ValueError('Супер хэрэглэгч superuser эрхтэй байх ёстой.')
        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Имэйл хаягаар нэвтрэх үндсэн хэрэглэгчийн бүртгэл."""

    username = None
    email = models.EmailField('Имэйл хаяг', unique=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = 'Хэрэглэгч'
        verbose_name_plural = 'Хэрэглэгчид'

    def __str__(self):
        return self.email


class Employee(models.Model):
    """Байгууллагын ажилтны мэдээлэл болон удирдлагын холбоос."""

    class Role(models.TextChoices):
        EMPLOYEE = 'EMPLOYEE', 'Ажилтан'
        MANAGER = 'MANAGER', 'Менежер'
        HR = 'HR', 'Хүний нөөц'
        PAYROLL = 'PAYROLL', 'Цалин хөлс'
        ADMIN = 'ADMIN', 'Администратор'

    class WorkCondition(models.TextChoices):
        NORMAL = 'NORMAL', 'Энгийн'
        REVIEW_REQUIRED = 'REVIEW_REQUIRED', 'Хянах шаардлагатай'

    class RegistrationStatus(models.TextChoices):
        NOT_REGISTERED = 'NOT_REGISTERED', 'Бүртгүүлээгүй'
        REGISTERED = 'REGISTERED', 'Бүртгүүлсэн'

    employee_id = models.CharField('Ажилтны код', max_length=20, unique=True)
    full_name = models.CharField('Овог нэр', max_length=150)
    email = models.EmailField('Имэйл хаяг', unique=True)
    user = models.OneToOneField(
        User,
        verbose_name='Хэрэглэгчийн бүртгэл',
        related_name='employee',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    department = models.CharField('Хэлтэс', max_length=100)
    position = models.CharField('Албан тушаал', max_length=100)
    role = models.CharField(
        'Системийн үүрэг', max_length=20, choices=Role.choices, default=Role.EMPLOYEE
    )
    manager = models.ForeignKey(
        'self',
        verbose_name='Шууд удирдлага',
        related_name='direct_reports',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    hire_date = models.DateField('Ажилд орсон огноо')
    roster = models.CharField('Ээлжийн хуваарийн нэр', max_length=30)
    work_condition = models.CharField(
        'Ажлын нөхцөл',
        max_length=20,
        choices=WorkCondition.choices,
        default=WorkCondition.NORMAL,
    )
    language = models.CharField('Хэл', max_length=10, default='mn')
    registration_status = models.CharField(
        'Бүртгэлийн төлөв',
        max_length=20,
        choices=RegistrationStatus.choices,
        default=RegistrationStatus.NOT_REGISTERED,
    )
    is_active = models.BooleanField('Идэвхтэй', default=True)

    class Meta:
        verbose_name = 'Ажилтан'
        verbose_name_plural = 'Ажилтнууд'
        ordering = ('employee_id',)

    def __str__(self):
        return f'{self.employee_id} — {self.full_name}'


class LeaveType(models.Model):
    """Байгууллагад ашиглах чөлөөний төрлийн тохиргоо."""

    code = models.CharField('Төрлийн код', max_length=20, primary_key=True)
    name_mn = models.CharField('Монгол нэр', max_length=100)
    name_en = models.CharField('Англи нэр', max_length=100, blank=True)
    payroll_code = models.CharField('Цалингийн код', max_length=30)
    deducts_annual_balance = models.BooleanField(
        'Ээлжийн амралтын үлдэгдлээс хасах', default=False
    )
    requires_hr_approval = models.BooleanField('ХН-ийн зөвшөөрөл шаардлагатай', default=True)
    is_active = models.BooleanField('Идэвхтэй', default=True)

    class Meta:
        verbose_name = 'Чөлөөний төрөл'
        verbose_name_plural = 'Чөлөөний төрлүүд'
        ordering = ('code',)

    def __str__(self):
        return f'{self.code} — {self.name_mn}'



class LeaveBalance(models.Model):
    """Ажилтны ээлжийн амралтын эрх, ашиглалтын дүн."""

    employee = models.ForeignKey(
        Employee,
        verbose_name='Ажилтан',
        related_name='leave_balances',
        on_delete=models.PROTECT,
    )

    as_of_date = models.DateField('Тооцсон огноо')
    entitlement_days = models.PositiveSmallIntegerField('Олгосон өдөр')
    used_days = models.PositiveSmallIntegerField(
        'Ашигласан өдөр',
        default=0
    )

    class Meta:
        verbose_name = 'Амралтын үлдэгдэл'
        verbose_name_plural = 'Амралтын үлдэгдлүүд'
        ordering = ('-as_of_date', 'employee__employee_id')
        constraints = [
            models.UniqueConstraint(
                fields=('employee', 'as_of_date'),
                name='unique_employee_balance_date',
            ),
            models.CheckConstraint(
                condition=models.Q(used_days__lte=models.F('entitlement_days')),
                name='leave_balance_used_not_over_entitlement',
            ),
        ]

    def __str__(self):
        return f'{self.employee} - {self.remaining_days} өдөр'

    @property
    def remaining_days(self):
        """Үлдэгдлийг давхар хадгалахгүйгээр олгосон ба ашигласнаас тооцно."""
        if self.entitlement_days is None or self.used_days is None:
            return None
        return self.entitlement_days - self.used_days


class WorkSchedule(models.Model):
    """Ажилтны өдөр тутмын ажиллах/амрах хуваарь."""

    class DayStatus(models.TextChoices):
        WORK = 'WORK', 'Ажиллах'
        REST = 'REST', 'Амрах'

    employee = models.ForeignKey(
        Employee,
        verbose_name='Ажилтан',
        related_name='work_schedules',
        on_delete=models.CASCADE,
    )
    work_date = models.DateField('Огноо')
    day_status = models.CharField(
        'Өдрийн төлөв', max_length=10, choices=DayStatus.choices
    )
    scheduled_hours = models.DecimalField(
        'Төлөвлөсөн цаг',
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        default=0,
    )

    class Meta:
        verbose_name = 'Ажлын хуваарь'
        verbose_name_plural = 'Ажлын хуваарь'
        ordering = ('work_date', 'employee__employee_id')
        constraints = [
            models.UniqueConstraint(
                fields=('employee', 'work_date'),
                name='unique_employee_work_date',
            ),
        ]
    def save(self, *args, **kwargs):
        if self.day_status == self.DayStatus.WORK:
            self.scheduled_hours = 8
        elif self.day_status == self.DayStatus.REST:
            self.scheduled_hours = 0

        super().save(*args, **kwargs)
    def __str__(self):
        return f'{self.employee} — {self.work_date}: {self.get_day_status_display()}'


class ApprovalStage(models.TextChoices):
    """Чөлөөний хүсэлт шийдвэрлэх үе шат."""

    MANAGER = 'MANAGER', 'Шууд удирдлага'
    HR = 'HR', 'Хүний нөөц'
    COMPLETE = 'COMPLETE', 'Эцэслэсэн'


class LeaveRequest(models.Model):
    """Ажилтны чөлөө хүссэн хүсэлт ба шийдвэрлэлтийн төлөв."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Хүлээгдэж буй'
        APPROVED = 'APPROVED', 'Зөвшөөрсөн'
        REJECTED = 'REJECTED', 'Татгалзсан'
        CANCELLED = 'CANCELLED', 'Цуцалсан'

    employee = models.ForeignKey(
        Employee,
        verbose_name='Хүсэлт гаргасан ажилтан',
        related_name='leave_requests',
        on_delete=models.PROTECT,
    )
    leave_type = models.ForeignKey(
        LeaveType,
        verbose_name='Чөлөөний төрөл',
        related_name='leave_requests',
        on_delete=models.PROTECT,
    )
    start_date = models.DateField('Эхлэх огноо')
    end_date = models.DateField('Дуусах огноо')
    reason = models.TextField('Шалтгаан')
    calculated_days = models.PositiveSmallIntegerField(
        'Хуваариар тооцсон хоног', default=0
    )
    approved_days = models.PositiveSmallIntegerField(
        'HR баталсан хоног', null=True, blank=True
    )
    status = models.CharField(
        'Төлөв', max_length=10, choices=Status.choices, default=Status.PENDING
    )
    approval_stage = models.CharField(
        'Зөвшөөрлийн үе шат',
        max_length=10,
        choices=ApprovalStage.choices,
        default=ApprovalStage.MANAGER,
    )
    submitted_at = models.DateTimeField('Илгээсэн огноо', auto_now_add=True)

    class Meta:
        verbose_name = 'Чөлөөний хүсэлт'
        verbose_name_plural = 'Чөлөөний хүсэлтүүд'
        ordering = ('-submitted_at',)
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=F('start_date')),
                name='leave_request_end_not_before_start',
            ),
            models.CheckConstraint(
                condition=~Q(status='APPROVED')
                | (Q(approved_days__isnull=False) & Q(approval_stage='COMPLETE')),
                name='approved_leave_request_has_approved_days',
            ),
            models.CheckConstraint(
                condition=~Q(status='REJECTED') | Q(approval_stage='COMPLETE'),
                name='rejected_leave_request_is_complete',
            ),
            models.CheckConstraint(
                condition=~Q(status='PENDING') | ~Q(approval_stage='COMPLETE'),
                name='pending_leave_request_not_complete',
            ),
        ]

    def __str__(self):
        return f'{self.employee} — {self.start_date}–{self.end_date}'


class ApprovalRecord(models.Model):
    """Чөлөөний хүсэлтэд өгсөн зөвшөөрөл эсвэл татгалзлын түүх."""

    class Decision(models.TextChoices):
        APPROVED = 'APPROVED', 'Зөвшөөрсөн'
        REJECTED = 'REJECTED', 'Татгалзсан'

    class Stage(models.TextChoices):
        MANAGER = ApprovalStage.MANAGER, 'Шууд удирдлага'
        HR = ApprovalStage.HR, 'Хүний нөөц'

    leave_request = models.ForeignKey(
        LeaveRequest,
        verbose_name='Чөлөөний хүсэлт',
        related_name='approval_records',
        on_delete=models.CASCADE,
    )
    approver = models.ForeignKey(
        User,
        verbose_name='Шийдвэр гаргасан хэрэглэгч',
        related_name='approval_records',
        on_delete=models.PROTECT,
    )
    stage = models.CharField(
        'Зөвшөөрлийн үе шат',
        max_length=10,
        choices=Stage.choices,
        default=Stage.MANAGER,
    )
    decision = models.CharField('Шийдвэр', max_length=10, choices=Decision.choices)
    approved_days = models.PositiveSmallIntegerField(
        'HR баталсан хоног', null=True, blank=True
    )
    comments = models.TextField('Тайлбар', blank=True)
    decided_at = models.DateTimeField('Шийдвэрлэсэн огноо', auto_now_add=True)

    class Meta:
        verbose_name = 'Зөвшөөрлийн бүртгэл'
        verbose_name_plural = 'Зөвшөөрлийн бүртгэлүүд'
        ordering = ('-decided_at',)
        constraints = [
            models.CheckConstraint(
                condition=~Q(stage='HR', decision='APPROVED')
                | Q(approved_days__isnull=False),
                name='hr_approval_has_approved_days',
            ),
            models.CheckConstraint(
                condition=Q(stage='HR') | Q(approved_days__isnull=True),
                name='only_hr_approval_records_days',
            ),
        ]

    def __str__(self):
        return f'{self.leave_request} — {self.get_decision_display()}'
