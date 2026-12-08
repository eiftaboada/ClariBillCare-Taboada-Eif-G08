from decimal import Decimal

from django import forms
from django.db.models import Q
from django.utils import timezone

from accounts.models import CustomUser
from billing.models import Bill, BillItem, ChargeCategory, Patient, Payment, bills_visible_to_patient


def date_widget():
    return forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')


class PatientForm(forms.ModelForm):
    """Staff create / edit a hospital patient record (BR-10)."""

    user = forms.ModelChoiceField(
        queryset=CustomUser.objects.none(), required=False, label='Linked account',
        help_text='Optional. Patients normally link their own account when they register.',
    )

    class Meta:
        model = Patient
        fields = ('hospital_patient_no', 'first_name', 'middle_name', 'last_name',
                  'birth_date', 'contact_number', 'address', 'user')
        widgets = {'birth_date': date_widget()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        free = Q(patient_record__isnull=True)
        if self.instance.pk:
            free |= Q(patient_record=self.instance)
        self.fields['user'].queryset = CustomUser.objects.filter(role=CustomUser.Role.PATIENT).filter(free)
        self.fields['user'].label_from_instance = lambda u: f'{u.username} ({u.email})'

    def clean_hospital_patient_no(self):
        number = self.cleaned_data['hospital_patient_no'].strip()
        clash = Patient.objects.filter(hospital_patient_no__iexact=number).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError('A patient record with this hospital patient number already exists.')
        return number

    def clean_birth_date(self):
        birth_date = self.cleaned_data['birth_date']
        if birth_date > timezone.localdate():
            raise forms.ValidationError('Birth date cannot be in the future.')
        return birth_date


class BillForm(forms.ModelForm):
    """Create / edit a bill. The patient can only be chosen when the bill is created."""

    class Meta:
        model = Bill
        fields = ('patient', 'admission_date', 'discharge_date', 'billing_date', 'due_date')
        widgets = {
            'admission_date': date_widget(),
            'discharge_date': date_widget(),
            'billing_date': date_widget(),
            'due_date': date_widget(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields['patient']
        else:
            self.fields['patient'].label_from_instance = lambda p: f'{p.hospital_patient_no} - {p.full_name}'
            self.fields['patient'].empty_label = 'Select a patient'

    def clean(self):
        cleaned = super().clean()
        admission, discharge = cleaned.get('admission_date'), cleaned.get('discharge_date')
        billing, due = cleaned.get('billing_date'), cleaned.get('due_date')
        if admission and discharge and discharge < admission:
            self.add_error('discharge_date', 'The discharge date cannot be earlier than the admission date.')
        if billing and due and due < billing:
            self.add_error('due_date', 'The due date cannot be earlier than the billing date.')
        return cleaned


class BillItemForm(forms.ModelForm):
    quantity = forms.DecimalField(max_digits=8, decimal_places=2, min_value=Decimal('0.01'),
                                  error_messages={'min_value': 'Quantity must be greater than 0.'})
    unit_price = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0'),
                                    error_messages={'min_value': 'Unit price cannot be negative.'})

    class Meta:
        model = BillItem
        fields = ('category', 'description', 'service_date', 'quantity', 'unit_price')
        widgets = {'service_date': date_widget()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].queryset = ChargeCategory.objects.filter(is_active=True)
        self.fields['category'].empty_label = 'Select a category'

    def clean_description(self):
        description = self.cleaned_data['description'].strip()
        if not description:
            raise forms.ValidationError('This field is required.')
        return description


class PaymentForm(forms.ModelForm):
    amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
                                error_messages={'min_value': 'The payment amount must be greater than 0.'})

    class Meta:
        model = Payment
        fields = ('amount', 'payment_date', 'payment_method', 'reference_no')
        widgets = {'payment_date': date_widget()}

    def __init__(self, *args, bill, **kwargs):
        self.bill = bill
        super().__init__(*args, **kwargs)

    def clean_payment_date(self):
        payment_date = self.cleaned_data['payment_date']
        if payment_date > timezone.localdate():
            raise forms.ValidationError('The payment date cannot be in the future.')
        return payment_date

    def clean_amount(self):
        amount = self.cleaned_data['amount']
        balance = self.bill.balance
        if amount > balance:
            raise forms.ValidationError(f'The payment cannot exceed the outstanding balance of ₱{balance:,.2f}.')
        return amount

    def clean(self):
        cleaned = super().clean()
        if not self.bill.can_record_payment:
            raise forms.ValidationError('Payments can only be recorded against issued or partially paid bills.')
        return cleaned


class VoidForm(forms.Form):
    """Asks for the reason when a bill or a payment is voided (BR-19, BR-25)."""

    reason = forms.CharField(
        min_length=5, max_length=255, label='Reason for voiding',
        widget=forms.Textarea(attrs={'rows': 3}),
        error_messages={'required': 'A reason is required.'},
    )



class BillingCaseForm(forms.ModelForm):
    class Meta:
        from billing.models import BillingCase
        model = BillingCase
        fields = ("bill", "kind", "subject", "message")
        widgets = {"message": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, patient=None, **kwargs):
        super().__init__(*args, **kwargs)
        if patient:
            self.fields["bill"].queryset = bills_visible_to_patient(patient.user)
            self.fields["bill"].label_from_instance = lambda b: f"{b.bill_no} · ₱{b.total_amount:,.2f}"


class CaseResponseForm(forms.Form):
    staff_response = forms.CharField(label="Response to patient", widget=forms.Textarea(attrs={"rows": 5}))
    status = forms.ChoiceField(choices=[("IN_REVIEW", "In review"), ("RESOLVED", "Resolved"), ("CLOSED", "Closed")])


class BillExplanationForm(forms.ModelForm):
    class Meta:
        from billing.models import BillExplanation
        model = BillExplanation
        fields = ("item", "title", "explanation", "is_published")
        widgets = {"explanation": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, bill=None, **kwargs):
        super().__init__(*args, **kwargs)
        if bill:
            self.fields["item"].queryset = bill.items.all()
            self.fields["item"].required = False
            self.fields["item"].empty_label = "General explanation for this bill"
