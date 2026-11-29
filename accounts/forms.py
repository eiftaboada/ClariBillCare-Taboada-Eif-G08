from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction

from accounts.models import CustomUser
from billing.models import Patient


class RegistrationForm(UserCreationForm):
    """Public sign-up form. Every field is required, the email must be valid and
    unique, the username must be unique and both passwords must match. The hospital
    patient number and birth date must match an existing patient record that does
    not have an account yet (BR-03, BR-04)."""

    hospital_patient_no = forms.CharField(
        max_length=20, label='Hospital patient number',
        help_text='The number printed on your hospital records. Ask the billing office if you do not have it.',
    )
    birth_date = forms.DateField(
        label='Birth date', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)

    field_order = ['hospital_patient_no', 'birth_date', 'username', 'first_name', 'last_name',
                   'email', 'password1', 'password2']

    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = ('username', 'first_name', 'last_name', 'email')

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if CustomUser.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email address already exists.')
        return email

    def clean(self):
        cleaned = super().clean()
        self._patient = None
        number = (cleaned.get('hospital_patient_no') or '').strip()
        birth_date = cleaned.get('birth_date')
        if number and birth_date:
            patient = Patient.objects.filter(hospital_patient_no__iexact=number, birth_date=birth_date).first()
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
        user.role = CustomUser.Role.PATIENT
        if commit:
            with transaction.atomic():
                user.save()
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
