"""Админ, ажилтны бүртгэл болон имэйлээр нэвтрэхэд ашиглах форм."""

from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import (
    AuthenticationForm,
    BaseUserCreationForm,
    PasswordResetForm,
    SetPasswordForm,
    UserChangeForm,
)
from django.core.exceptions import ValidationError

from .models import ApprovalRecord, Employee, LeaveType, User
from .services import calculate_leave_days, create_leave_request


PASSWORD_ERROR_MESSAGES = {
    'password_too_similar': 'Нууц үг имэйлтэй хэт төстэй байж болохгүй.',
    'password_too_short': 'Нууц үг хамгийн багадаа 8 тэмдэгттэй байна.',
    'password_too_common': 'Түгээмэл хэрэглэгддэг нууц үг сонгож болохгүй.',
    'password_entirely_numeric': 'Нууц үг зөвхөн тооноос бүрдэх ёсгүй.',
}


def add_password_errors(form, field_name, error):
    for password_error in error.error_list:
        message = PASSWORD_ERROR_MESSAGES.get(
            password_error.code,
            'Нууц үг аюулгүй байдлын шаардлага хангахгүй байна.',
        )
        form.add_error(field_name, message)


class EmailUserCreationForm(BaseUserCreationForm):
    """Нэвтрэх имэйл болон нууц үгээр шинэ хэрэглэгч үүсгэх форм."""

    class Meta(BaseUserCreationForm.Meta):
        model = User
        fields = ('email',)


class EmailUserChangeForm(UserChangeForm):
    """Имэйл ашигладаг хэрэглэгчийн мэдээлэл засах форм."""

    class Meta(UserChangeForm.Meta):
        model = User
        fields = '__all__'


class EmployeeRegistrationForm(forms.Form):
    """Зөвхөн ажилтны үндсэн бүртгэлийн имэйлээр хэрэглэгч үүсгэх форм."""

    email = forms.EmailField(
        label='Ажлын имэйл',
        error_messages={
            'invalid': 'Зөв имэйл хаяг оруулна уу.',
            'required': 'Имэйл хаяг заавал шаардлагатай.',
        },
        widget=forms.EmailInput(
            attrs={'class': 'form-control', 'autocomplete': 'email', 'autofocus': True}
        ),
    )
    password1 = forms.CharField(
        label='Нууц үг',
        strip=False,
        error_messages={'required': 'Нууц үг заавал шаардлагатай.'},
        widget=forms.PasswordInput(
            attrs={'class': 'form-control', 'autocomplete': 'new-password'}
        ),
        help_text=(
            'Хамгийн багадаа 8 тэмдэгттэй, түгээмэл биш бөгөөд зөвхөн тооноос '
            'бүрдээгүй нууц үг сонгоно уу.'
        ),
    )
    password2 = forms.CharField(
        label='Нууц үг давтах',
        strip=False,
        error_messages={'required': 'Нууц үгээ дахин оруулна уу.'},
        widget=forms.PasswordInput(
            attrs={'class': 'form-control', 'autocomplete': 'new-password'}
        ),
    )

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        employees = Employee.objects.filter(email__iexact=email)
        if employees.count() != 1:
            raise ValidationError(
                'Энэ имэйл ажилтны үндсэн бүртгэлд байхгүй эсвэл давхардсан байна.'
            )

        employee = employees.get()
        if not employee.is_active:
            raise ValidationError('Идэвхгүй ажилтан бүртгүүлэх боломжгүй.')
        if employee.user_id or User.objects.filter(email__iexact=employee.email).exists():
            raise ValidationError('Энэ имэйлээр хэрэглэгч аль хэдийн бүртгүүлсэн байна.')

        self.employee = employee
        return employee.email

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get('password1')
        password2 = cleaned_data.get('password2')
        if password1 and password2:
            if password1 != password2:
                self.add_error('password2', 'Нууц үгүүд хоорондоо таарахгүй байна.')
            else:
                try:
                    password_validation.validate_password(
                        password2,
                        user=User(email=cleaned_data.get('email', '')),
                    )
                except ValidationError as error:
                    add_password_errors(self, 'password2', error)
        return cleaned_data

    def save(self):
        user = User.objects.create_user(
            email=self.cleaned_data['email'],
            password=self.cleaned_data['password1'],
            is_active=False,
        )
        return user


class EmailAuthenticationForm(AuthenticationForm):
    """Имэйл болон нууц үгээр нэвтрэх, Монгол алдааны мессежтэй форм."""

    username = forms.EmailField(
        label='Имэйл',
        error_messages={
            'invalid': 'Зөв имэйл хаяг оруулна уу.',
            'required': 'Имэйл хаяг заавал шаардлагатай.',
        },
        widget=forms.EmailInput(
            attrs={'class': 'form-control', 'autocomplete': 'email', 'autofocus': True}
        ),
    )
    password = forms.CharField(
        label='Нууц үг',
        strip=False,
        error_messages={'required': 'Нууц үг заавал шаардлагатай.'},
        widget=forms.PasswordInput(
            attrs={'class': 'form-control', 'autocomplete': 'current-password'}
        ),
    )
    error_messages = {
        **AuthenticationForm.error_messages,
        'invalid_login': 'Имэйл хаяг эсвэл нууц үг буруу байна.',
        'inactive': 'Хэрэглэгч идэвхгүй эсвэл имэйлээ баталгаажуулаагүй байна.',
    }


class EmailPasswordResetForm(PasswordResetForm):
    """Нууц үг сэргээхэд имэйл хүлээн авах Bootstrap форм."""

    email = forms.EmailField(
        label='Бүртгэлтэй имэйл',
        error_messages={
            'invalid': 'Зөв имэйл хаяг оруулна уу.',
            'required': 'Имэйл хаяг заавал шаардлагатай.',
        },
        widget=forms.EmailInput(
            attrs={'class': 'form-control', 'autocomplete': 'email', 'autofocus': True}
        ),
    )


class EmailSetPasswordForm(SetPasswordForm):
    """Нууц үг шинээр тохируулах Bootstrap форм."""

    new_password1 = forms.CharField(
        label='Шинэ нууц үг',
        strip=False,
        error_messages={'required': 'Нууц үг заавал шаардлагатай.'},
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text=(
            'Хамгийн багадаа 8 тэмдэгттэй, түгээмэл биш бөгөөд зөвхөн тооноос '
            'бүрдээгүй нууц үг сонгоно уу.'
        ),
    )
    new_password2 = forms.CharField(
        label='Шинэ нууц үг давтах',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        error_messages={'required': 'Нууц үгээ дахин оруулна уу.'},
    )
    error_messages = {
        **SetPasswordForm.error_messages,
        'password_mismatch': 'Нууц үгүүд хоорондоо таарахгүй байна.',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control'
            field.widget.attrs['autocomplete'] = 'new-password'

    def validate_password_for_user(self, user, password_field_name='new_password2'):
        password = self.cleaned_data.get(password_field_name)
        if not password:
            return
        try:
            password_validation.validate_password(password, user)
        except ValidationError as error:
            add_password_errors(self, password_field_name, error)


class LeaveRequestForm(forms.Form):
    """Ажилтнаас чөлөөний төрөл, хугацаа, шалтгаан авах хүсэлтийн форм."""

    leave_type = forms.ModelChoiceField(
        label='Чөлөөний төрөл',
        queryset=LeaveType.objects.none(),
        empty_label='Төрөл сонгоно уу',
        error_messages={
            'invalid_choice': 'Идэвхтэй чөлөөний төрөл сонгоно уу.',
            'required': 'Чөлөөний төрөл сонгоно уу.',
        },
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    start_date = forms.DateField(
        label='Эхлэх огноо',
        input_formats=('%Y-%m-%d',),
        error_messages={
            'invalid': 'Огноог YYYY-MM-DD хэлбэрээр зөв оруулна уу.',
            'required': 'Эхлэх огноо заавал шаардлагатай.',
        },
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    end_date = forms.DateField(
        label='Дуусах огноо',
        input_formats=('%Y-%m-%d',),
        error_messages={
            'invalid': 'Огноог YYYY-MM-DD хэлбэрээр зөв оруулна уу.',
            'required': 'Дуусах огноо заавал шаардлагатай.',
        },
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    reason = forms.CharField(
        label='Шалтгаан',
        min_length=3,
        error_messages={
            'min_length': 'Шалтгааныг дор хаяж 3 тэмдэгтээр бичнэ үү.',
            'required': 'Шалтгаан заавал шаардлагатай.',
        },
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['leave_type'].queryset = LeaveType.objects.filter(
            is_active=True
        ).order_by('code')

    def clean(self):
        cleaned_data = super().clean()
        leave_type = cleaned_data.get('leave_type')
        start_date = cleaned_data.get('start_date')
        end_date = cleaned_data.get('end_date')
        employee = getattr(self, 'employee', None)
        if employee and leave_type and start_date and end_date:
            try:
                self.calculated_days = calculate_leave_days(
                    employee,
                    leave_type,
                    start_date,
                    end_date,
                )
            except ValidationError as error:
                self.add_error(None, error)
        return cleaned_data

    def save(self, employee):
        return create_leave_request(
            employee=employee,
            leave_type=self.cleaned_data['leave_type'],
            start_date=self.cleaned_data['start_date'],
            end_date=self.cleaned_data['end_date'],
            reason=self.cleaned_data['reason'],
        )


class ApprovalDecisionForm(forms.Form):
    """Удирдлага эсвэл HR-ийн шийдвэр, тайлбар, HR батлах хоногийн форм."""

    decision = forms.ChoiceField(
        label='Шийдвэр',
        choices=ApprovalRecord.Decision.choices,
        error_messages={
            'invalid_choice': 'Зөвшөөрөх эсвэл татгалзах шийдвэр сонгоно уу.',
            'required': 'Шийдвэр сонгоно уу.',
        },
        widget=forms.RadioSelect,
    )
    comments = forms.CharField(
        label='Тайлбар',
        required=False,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
    )

    def __init__(self, *args, is_hr_approval=False, initial_days=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.is_hr_approval = is_hr_approval
        if is_hr_approval:
            self.fields['approved_days'] = forms.IntegerField(
                label='HR-ийн батлах хоног',
                min_value=0,
                max_value=32767,
                required=False,
                initial=initial_days,
                error_messages={
                    'invalid': 'Хоногийг бүхэл тоогоор оруулна уу.',
                    'min_value': 'Хоног сөрөг байж болохгүй.',
                    'max_value': 'Хоног хэт их байна.',
                },
                widget=forms.NumberInput(
                    attrs={'class': 'form-control', 'min': 0, 'step': 1}
                ),
                help_text=(
                    'Энэ утгыг HR эцэслэн батална. Баталсан хоног нь хүсэлтийн '
                    'системээр тооцсон хоногоос өөр байж болно.'
                ),
            )

    def clean(self):
        cleaned_data = super().clean()
        if (
            self.is_hr_approval
            and cleaned_data.get('decision') == ApprovalRecord.Decision.APPROVED
            and cleaned_data.get('approved_days') is None
        ):
            self.add_error('approved_days', 'HR батлах хоногийг оруулна уу.')
        return cleaned_data


class HRDashboardFilterForm(forms.Form):
    """HR дашбоардын огноо, хэлтэс, чөлөөний төрлийн шүүлтүүр."""

    from_date = forms.DateField(
        label='Хүссэн хугацаа эхлэх огнооноос',
        required=False,
        input_formats=('%Y-%m-%d',),
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    to_date = forms.DateField(
        label='Хүссэн хугацаа дуусах огноо хүртэл',
        required=False,
        input_formats=('%Y-%m-%d',),
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    department = forms.ChoiceField(
        label='Хэлтэс',
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    leave_type = forms.ModelChoiceField(
        label='Хүсэлтийн төрөл',
        required=False,
        queryset=LeaveType.objects.none(),
        empty_label='Бүх төрөл',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        departments = (
            Employee.objects.order_by('department')
            .values_list('department', flat=True)
            .distinct()
        )
        self.fields['department'].choices = [
            ('', 'Бүх хэлтэс'),
            *((department, department) for department in departments if department),
        ]
        self.fields['leave_type'].queryset = LeaveType.objects.order_by('name_mn')

    def clean(self):
        cleaned_data = super().clean()
        from_date = cleaned_data.get('from_date')
        to_date = cleaned_data.get('to_date')
        if from_date and to_date and from_date > to_date:
            self.add_error('to_date', 'Дуусах огноо эхлэх огнооноос өмнө байж болохгүй.')
        return cleaned_data


class EmployeeImportForm(forms.Form):
    """Ажилтны жагсаалттай Excel файл авах админы форм."""

    MAX_SIZE = 5 * 1024 * 1024

    file = forms.FileField(
        label='Excel файл (.xlsx)',
        error_messages={'required': 'Excel файл сонгоно уу.'},
        widget=forms.FileInput(attrs={'accept': '.xlsx'}),
    )

    def clean_file(self):
        file = self.cleaned_data['file']
        if not file.name.lower().endswith('.xlsx'):
            raise ValidationError('Зөвхөн .xlsx файл оруулна уу.')
        if file.size > self.MAX_SIZE:
            raise ValidationError('Файл 5 MB-аас ихгүй байх ёстой.')
        return file
