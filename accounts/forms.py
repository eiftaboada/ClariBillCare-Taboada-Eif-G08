from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction

from accounts.models import CustomUser
from billing.models import Patient


class RegistrationForm(UserCreationForm):
    """Patient registration requires a matching patient record. Staff registration
    requires a private invitation code configured by the deployment administrator."""
    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = ('username', 'first_name', 'last_name', 'email')

    ACCOUNT_CHOICES = (
        (CustomUser.Role.PATIENT, 'Patient'),
        (CustomUser.Role.BILLING_STAFF, 'Billing Staff'),
    )
    account_type = forms.ChoiceField(choices=ACCOUNT_CHOICES, initial=CustomUser.Role.PATIENT, required=False)
    staff_registration_code = forms.CharField(
        required=False, widget=forms.PasswordInput(render_value=False),
        label='Billing staff registration code',
        help_text='Required only for authorized billing staff registration.',
    )
    hospital_patient_no = forms.CharField(
        max_length=20, required=False, label='Hospital patient number',
        help_text='Required for patient accounts.',
    )
    birth_date = forms.DateField(
        required=False, label='Birth date',
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)

    field_order = ['account_type', 'staff_registration_code', 'hospital_patient_no',
                   'birth_date', 'username', 'first_name', 'last_name', 'email',
                   'password1', 'password2']

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if CustomUser.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email address already exists.')
        return email

    def clean(self):
        import hmac
        import os
        cleaned = super().clean()
        self._patient = None
        role = cleaned.get('account_type') or CustomUser.Role.PATIENT
        if role == CustomUser.Role.BILLING_STAFF:
            expected = os.environ.get('STAFF_REGISTRATION_CODE', '')
            supplied = cleaned.get('staff_registration_code') or ''
            if not expected or not hmac.compare_digest(supplied, expected):
                self.add_error('staff_registration_code',
                               'A valid billing staff registration code is required.')
        elif role == CustomUser.Role.PATIENT:
            number = (cleaned.get('hospital_patient_no') or '').strip()
            birth_date = cleaned.get('birth_date')
            if not number:
                self.add_error('hospital_patient_no', 'This field is required for patient accounts.')
            if not birth_date:
                self.add_error('birth_date', 'This field is required for patient accounts.')
            if number and birth_date:
                patient = Patient.objects.filter(
                    hospital_patient_no__iexact=number, birth_date=birth_date
                ).first()
                if patient is None:
                    raise forms.ValidationError(
                        'The hospital patient number and birth date do not match any patient record. '
                        'Please check them or ask the billing office.')
                if patient.user_id is not None:
                    raise forms.ValidationError('This patient record already has an account.')
                self._patient = patient
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.role = self.cleaned_data.get('account_type') or CustomUser.Role.PATIENT
        if commit:
            with transaction.atomic():
                user.save()
                if user.role == CustomUser.Role.PATIENT:
                    self._patient.user = user
                    self._patient.save(update_fields=['user'])
        return user


class ProfileForm(forms.ModelForm):
    """Lets a logged-in user update their own profile details."""

    MAX_PHOTO_SIZE = 2 * 1024 * 1024

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)

    class Meta:
        model = CustomUser
        fields = ('first_name', 'last_name', 'email', 'contact_number', 'profile_photo')

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if CustomUser.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('An account with this email address already exists.')
        return email

    def clean_profile_photo(self):
        photo = self.cleaned_data.get('profile_photo')
        if photo and hasattr(photo, 'size') and photo.size > self.MAX_PHOTO_SIZE:
            raise forms.ValidationError('The photo must be 2 MB or smaller.')
        return photo
