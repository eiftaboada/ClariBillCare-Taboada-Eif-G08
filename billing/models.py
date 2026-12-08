import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

ZERO = Decimal('0.00')

phone_validator = RegexValidator(
    r'^\+?[0-9\s\-]{7,20}$',
    'Enter a valid contact number (digits, spaces, dashes, optional leading +).',
)


class Patient(models.Model):
    """Hospital patient record. It exists before the patient registers an account
    (BR-03); registering links it to a user (BR-04)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='patient_record',
    )
    hospital_patient_no = models.CharField(max_length=20, unique=True)
    first_name = models.CharField(max_length=50)
    middle_name = models.CharField(max_length=50, blank=True)
    last_name = models.CharField(max_length=50)
    birth_date = models.DateField()
    contact_number = models.CharField(max_length=20, blank=True, validators=[phone_validator])
    address = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['last_name', 'first_name']

    def __str__(self):
        return f'{self.hospital_patient_no} - {self.full_name}'

    @property
    def full_name(self):
        return ' '.join(p for p in (self.first_name, self.middle_name, self.last_name) if p)


class ChargeCategory(models.Model):
    """Groups bill items (BR-15). The five default categories are seeded by a migration."""

    category_name = models.CharField(max_length=50, unique=True)
    description = models.CharField(max_length=255, blank=True)
    display_order = models.PositiveSmallIntegerField(unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['display_order']
        verbose_name_plural = 'charge categories'

    def __str__(self):
        return self.category_name


class Bill(models.Model):
    """One hospital bill for one patient (BR-12)."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'Draft'
        ISSUED = 'ISSUED', 'Issued'
        PARTIALLY_PAID = 'PARTIALLY_PAID', 'Partially paid'
        PAID = 'PAID', 'Paid'
        VOIDED = 'VOIDED', 'Voided'

    bill_no = models.CharField(max_length=20, unique=True, editable=False)
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name='bills')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='bills_created',
    )
    admission_date = models.DateField()
    discharge_date = models.DateField(null=True, blank=True)
    billing_date = models.DateField(default=timezone.localdate)
    due_date = models.DateField()
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.DRAFT)
    issued_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=Q(discharge_date__isnull=True) | Q(discharge_date__gte=F('admission_date')),
                name='bill_discharge_not_before_admission',
            ),
            models.CheckConstraint(
                condition=Q(due_date__gte=F('billing_date')),
                name='bill_due_not_before_billing',
            ),
            models.CheckConstraint(condition=Q(total_amount__gte=0), name='bill_total_not_negative'),
        ]

    def __str__(self):
        return self.bill_no

    def save(self, *args, **kwargs):
        if self.pk is None and not self.bill_no:
            # The number is built from the primary key, so insert with a temporary
            # unique value first and replace it in the same transaction.
            self.bill_no = f'TMP-{uuid.uuid4().hex[:12]}'
            with transaction.atomic():
                super().save(*args, **kwargs)
                self.bill_no = f'BILL-{self.pk:06d}'
                super().save(update_fields=['bill_no'])
        else:
            super().save(*args, **kwargs)

    # --- what can be done with the bill in its current state -------------
    @property
    def can_edit(self):
        return self.status in (self.Status.DRAFT, self.Status.ISSUED)

    @property
    def can_issue(self):
        return self.status == self.Status.DRAFT

    @property
    def can_delete(self):
        """Issued bills can never be deleted, only voided (BR-19)."""
        return self.status == self.Status.DRAFT

    @property
    def can_void(self):
        return self.status in (self.Status.ISSUED, self.Status.PARTIALLY_PAID, self.Status.PAID)

    @property
    def can_record_payment(self):
        return self.status in (self.Status.ISSUED, self.Status.PARTIALLY_PAID)

    # --- money -------------------------------------------------------------
    @property
    def amount_paid(self):
        total = self.payments.filter(status=Payment.Status.RECORDED).aggregate(s=Sum('amount'))['s']
        return total or ZERO

    @property
    def balance(self):
        return self.total_amount - self.amount_paid

    def recalc_total(self):
        """Total = sum of the item line totals (BR-17)."""
        self.total_amount = self.items.aggregate(s=Sum('line_total'))['s'] or ZERO
        self.save(update_fields=['total_amount', 'updated_at'])

    def refresh_status(self):
        """ISSUED / PARTIALLY_PAID / PAID follow the recorded payments (BR-24)."""
        if self.status not in (self.Status.ISSUED, self.Status.PARTIALLY_PAID, self.Status.PAID):
            return
        paid = self.amount_paid
        if paid <= 0:
            new_status = self.Status.ISSUED
        elif paid < self.total_amount:
            new_status = self.Status.PARTIALLY_PAID
        else:
            new_status = self.Status.PAID
        if new_status != self.status:
            self.status = new_status
            self.save(update_fields=['status', 'updated_at'])

    def items_by_category(self):
        """Items grouped by charge category, in display order, with subtotals."""
        groups = {}
        for item in self.items.select_related('category').order_by('category__display_order', 'id'):
            group = groups.setdefault(item.category_id, {'category': item.category, 'items': [], 'subtotal': ZERO})
            group['items'].append(item)
            group['subtotal'] += item.line_total
        return list(groups.values())


class BillItem(models.Model):
    """One charge on a bill (BR-15, BR-16)."""

    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name='items')
    category = models.ForeignKey(ChargeCategory, on_delete=models.PROTECT, related_name='items')
    description = models.CharField(max_length=150)
    service_date = models.DateField(null=True, blank=True)
    quantity = models.DecimalField(max_digits=8, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name='billitem_quantity_positive'),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name='billitem_unit_price_not_negative'),
        ]

    def __str__(self):
        return f'{self.description} ({self.bill.bill_no})'

    def save(self, *args, **kwargs):
        self.line_total = (Decimal(str(self.quantity)) * Decimal(str(self.unit_price))).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)
        self.bill.recalc_total()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        self.bill.recalc_total()
        return result


class Payment(models.Model):
    """A payment received by the hospital, recorded manually by staff (BR-23).
    Never deleted; a mistaken payment is voided with a reason (BR-25)."""

    class Method(models.TextChoices):
        CASH = 'CASH', 'Cash'
        CHECK = 'CHECK', 'Check'
        BANK_TRANSFER = 'BANK_TRANSFER', 'Bank transfer'
        E_WALLET = 'E_WALLET', 'E-wallet'
        OTHER = 'OTHER', 'Other'

    class Status(models.TextChoices):
        RECORDED = 'RECORDED', 'Recorded'
        VOIDED = 'VOIDED', 'Voided'

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name='payments')
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='payments_recorded',
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_date = models.DateField(default=timezone.localdate)
    payment_method = models.CharField(max_length=15, choices=Method.choices, default=Method.CASH)
    reference_no = models.CharField(max_length=50, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RECORDED)
    void_reason = models.CharField(max_length=255, blank=True)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-payment_date', '-id']
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name='payment_amount_positive'),
        ]

    def __str__(self):
        return f'{self.bill.bill_no} - {self.amount}'


def bills_visible_to_patient(user):
    """A patient sees only their own bills, and never drafts (BR-09, BR-13)."""
    return (Bill.objects.filter(patient__user=user)
            .exclude(status=Bill.Status.DRAFT)
            .select_related('patient'))



class BillExplanation(models.Model):
    """Plain-language explanation of a bill charge, published by billing staff."""
    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="explanations")
    item = models.ForeignKey(BillItem, null=True, blank=True, on_delete=models.SET_NULL, related_name="explanations")
    title = models.CharField(max_length=120)
    explanation = models.TextField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bill_explanations_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_published = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]


class BillingCase(models.Model):
    """Patient inquiry or dispute linked to one of the patient's issued bills."""
    class Kind(models.TextChoices):
        INQUIRY = "INQUIRY", "Inquiry"
        DISPUTE = "DISPUTE", "Dispute"
    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_REVIEW = "IN_REVIEW", "In review"
        RESOLVED = "RESOLVED", "Resolved"
        CLOSED = "CLOSED", "Closed"
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="cases")
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="billing_cases")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    subject = models.CharField(max_length=140)
    message = models.TextField()
    staff_response = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    responded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="billing_cases_answered")

    class Meta:
        ordering = ["-updated_at"]


class Notification(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="claribill_notifications")
    title = models.CharField(max_length=140)
    message = models.CharField(max_length=300)
    url = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="claribill_audit_events")
    action = models.CharField(max_length=80)
    target_type = models.CharField(max_length=80)
    target_id = models.CharField(max_length=40, blank=True)
    description = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
