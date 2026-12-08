from decimal import Decimal
from functools import cached_property

from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, FormView, ListView, UpdateView

from accounts.mixins import PatientRequiredMixin, StaffRequiredMixin
from accounts.models import CustomUser
from billing.forms import BillForm, BillItemForm, PatientForm, PaymentForm, VoidForm
from billing.models import Bill, BillItem, Patient, Payment, bills_visible_to_patient
from django.db import transaction
from django.db.models import Q


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
class FormPageMixin:
    """Renders billing/form.html and shows success / error messages."""
    template_name = 'billing/form.html'
    form_title = ''
    submit_label = 'Save'
    error_message = 'Please fix the errors below.'

    def get_success_message(self):
        return ''

    def get_cancel_url(self):
        raise NotImplementedError

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(form_title=self.form_title, submit_label=self.submit_label,
                   cancel_url=self.get_cancel_url())
        return ctx

    def form_valid(self, form):
        response = super().form_valid(form)
        message = self.get_success_message()
        if message:
            messages.success(self.request, message)
        return response

    def form_invalid(self, form):
        messages.error(self.request, self.error_message)
        return super().form_invalid(form)


class BillGuardMixin:
    """Blocks GET and POST when the bill is not in a state that allows the action
    (for example editing a paid bill). Subclasses implement get_bill()."""
    guard_attr = 'can_edit'
    guard_message = 'Bill {bill_no} is {status}, so this action is not available.'

    def get_bill(self):
        raise NotImplementedError

    def _blocked(self):
        bill = self.get_bill()
        if not getattr(bill, self.guard_attr):
            messages.error(self.request, self.guard_message.format(
                bill_no=bill.bill_no, status=bill.get_status_display().lower()))
            return redirect('staff_bill_detail', pk=bill.pk)
        return None

    def get(self, request, *args, **kwargs):
        blocked = self._blocked()
        return blocked if blocked is not None else super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        blocked = self._blocked()
        return blocked if blocked is not None else super().post(request, *args, **kwargs)


# ---------------------------------------------------------------------------
# Staff: patient records
# ---------------------------------------------------------------------------
class PatientListView(StaffRequiredMixin, ListView):
    template_name = 'billing/staff/patient_list.html'
    context_object_name = 'patients'

    def get_queryset(self):
        qs = Patient.objects.select_related('user')
        q = self.request.GET.get('q', '').strip()
        if q:
            qs = qs.filter(Q(hospital_patient_no__icontains=q) | Q(first_name__icontains=q)
                           | Q(last_name__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['q'] = self.request.GET.get('q', '').strip()
        return ctx


class PatientCreateView(StaffRequiredMixin, FormPageMixin, CreateView):
    model = Patient
    form_class = PatientForm
    form_title = 'New patient record'
    submit_label = 'Create patient record'

    def get_cancel_url(self):
        return reverse('staff_patient_list')

    def get_success_url(self):
        return reverse('staff_patient_list')

    def get_success_message(self):
        return f'Patient record for {self.object.full_name} was created.'


class PatientUpdateView(StaffRequiredMixin, FormPageMixin, UpdateView):
    model = Patient
    form_class = PatientForm
    form_title = 'Edit patient record'
    submit_label = 'Save changes'

    def get_cancel_url(self):
        return reverse('staff_patient_list')

    def get_success_url(self):
        return reverse('staff_patient_list')

    def get_success_message(self):
        return f'Patient record for {self.object.full_name} was updated.'


class PatientDeleteView(StaffRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request, pk):
        patient = get_object_or_404(Patient, pk=pk)
        if patient.bills.exists():
            messages.error(request, f'{patient.full_name} has bills, so the record cannot be deleted.')
        else:
            name = patient.full_name
            patient.delete()
            messages.success(request, f'Patient record for {name} was deleted.')
        return redirect('staff_patient_list')


# ---------------------------------------------------------------------------
# Staff: bills
# ---------------------------------------------------------------------------
class StaffBillListView(StaffRequiredMixin, ListView):
    template_name = 'billing/staff/bill_list.html'
    context_object_name = 'bills'

    def get_queryset(self):
        qs = Bill.objects.select_related('patient')
        status = self.request.GET.get('status', '')
        if status in Bill.Status.values:
            qs = qs.filter(status=status)
        q = self.request.GET.get('q', '').strip()
        if q:
            qs = qs.filter(Q(bill_no__icontains=q) | Q(patient__first_name__icontains=q)
                           | Q(patient__last_name__icontains=q)
                           | Q(patient__hospital_patient_no__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['q'] = self.request.GET.get('q', '').strip()
        ctx['status'] = self.request.GET.get('status', '')
        ctx['statuses'] = Bill.Status.choices
        return ctx


class StaffBillDetailView(StaffRequiredMixin, DetailView):
    model = Bill
    template_name = 'billing/staff/bill_detail.html'
    context_object_name = 'bill'

    def get_queryset(self):
        return Bill.objects.select_related('patient', 'created_by')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        bill = self.object
        ctx['groups'] = bill.items_by_category()
        ctx['payments'] = bill.payments.select_related('recorded_by')
        ctx['amount_paid'] = bill.amount_paid
        ctx['balance'] = bill.balance
        return ctx


class BillCreateView(StaffRequiredMixin, FormPageMixin, CreateView):
    model = Bill
    form_class = BillForm
    form_title = 'New bill'
    submit_label = 'Create draft bill'

    def get_cancel_url(self):
        return reverse('staff_bill_list')

    def get_success_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.object.pk})

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)

    def get_success_message(self):
        return f'Draft bill {self.object.bill_no} was created. Add the charges below, then issue it.'


class BillUpdateView(StaffRequiredMixin, BillGuardMixin, FormPageMixin, UpdateView):
    model = Bill
    form_class = BillForm
    form_title = 'Edit bill'
    submit_label = 'Save changes'

    def get_bill(self):
        return self.get_object()

    def get_cancel_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.kwargs['pk']})

    def get_success_url(self):
        return self.get_cancel_url()

    def get_success_message(self):
        return f'Bill {self.object.bill_no} was updated.'


class BillDeleteView(StaffRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request, pk):
        bill = get_object_or_404(Bill, pk=pk)
        if not bill.can_delete:
            messages.error(request, 'Only draft bills can be deleted. An issued bill can only be voided.')
            return redirect('staff_bill_detail', pk=bill.pk)
        bill_no = bill.bill_no
        bill.delete()
        messages.success(request, f'Draft bill {bill_no} was deleted.')
        return redirect('staff_bill_list')


class BillIssueView(StaffRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request, pk):
        bill = get_object_or_404(Bill, pk=pk)
        if not bill.can_issue:
            messages.error(request, f'Bill {bill.bill_no} has already been issued.')
        elif not bill.items.exists():
            messages.error(request, 'A bill cannot be issued unless it has at least one item.')
        else:
            bill.status = Bill.Status.ISSUED
            bill.issued_at = timezone.now()
            bill.save(update_fields=['status', 'issued_at', 'updated_at'])
            messages.success(request, f'Bill {bill.bill_no} was issued and is now visible to the patient.')
        return redirect('staff_bill_detail', pk=bill.pk)


class BillVoidView(StaffRequiredMixin, BillGuardMixin, FormPageMixin, FormView):
    form_class = VoidForm
    form_title = 'Void bill'
    submit_label = 'Void bill'
    guard_attr = 'can_void'

    @cached_property
    def bill(self):
        return get_object_or_404(Bill, pk=self.kwargs['pk'])

    def get_bill(self):
        return self.bill

    def get_cancel_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.bill.pk})

    def get_success_url(self):
        return self.get_cancel_url()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['form_intro'] = (f'Voiding bill {self.bill.bill_no} cannot be undone. '
                             'The bill stays on record, marked as voided.')
        return ctx

    def form_valid(self, form):
        bill = self.bill
        bill.status = Bill.Status.VOIDED
        bill.void_reason = form.cleaned_data['reason']
        bill.save(update_fields=['status', 'void_reason', 'updated_at'])
        return super().form_valid(form)

    def get_success_message(self):
        return f'Bill {self.bill.bill_no} was voided.'


# ---------------------------------------------------------------------------
# Staff: bill items
# ---------------------------------------------------------------------------
class ItemCreateView(StaffRequiredMixin, BillGuardMixin, FormPageMixin, CreateView):
    model = BillItem
    form_class = BillItemForm
    form_title = 'Add charge'
    submit_label = 'Add charge'

    @cached_property
    def bill(self):
        return get_object_or_404(Bill, pk=self.kwargs['pk'])

    def get_bill(self):
        return self.bill

    def get_cancel_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.bill.pk})

    def get_success_url(self):
        return self.get_cancel_url()

    def form_valid(self, form):
        form.instance.bill = self.bill
        return super().form_valid(form)

    def get_success_message(self):
        return f'"{self.object.description}" was added to bill {self.bill.bill_no}.'


class ItemUpdateView(StaffRequiredMixin, BillGuardMixin, FormPageMixin, UpdateView):
    model = BillItem
    form_class = BillItemForm
    form_title = 'Edit charge'
    submit_label = 'Save changes'

    @cached_property
    def item(self):
        return get_object_or_404(BillItem.objects.select_related('bill', 'category'), pk=self.kwargs['pk'])

    def get_object(self, queryset=None):
        return self.item

    def get_bill(self):
        return self.item.bill

    def get_cancel_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.item.bill_id})

    def get_success_url(self):
        return self.get_cancel_url()

    def get_success_message(self):
        return f'"{self.object.description}" was updated.'


class ItemDeleteView(StaffRequiredMixin, BillGuardMixin, View):
    http_method_names = ['post']

    @cached_property
    def item(self):
        return get_object_or_404(BillItem.objects.select_related('bill'), pk=self.kwargs['pk'])

    def get_bill(self):
        return self.item.bill

    def post(self, request, *args, **kwargs):
        blocked = self._blocked()
        if blocked is not None:
            return blocked
        bill = self.item.bill
        description = self.item.description
        self.item.delete()
        messages.success(request, f'"{description}" was removed from bill {bill.bill_no}.')
        return redirect('staff_bill_detail', pk=bill.pk)


# ---------------------------------------------------------------------------
# Staff: payments
# ---------------------------------------------------------------------------
class PaymentCreateView(StaffRequiredMixin, BillGuardMixin, FormPageMixin, CreateView):
    model = Payment
    form_class = PaymentForm
    form_title = 'Record payment'
    submit_label = 'Record payment'
    guard_attr = 'can_record_payment'

    @cached_property
    def bill(self):
        return get_object_or_404(Bill, pk=self.kwargs['pk'])

    def get_bill(self):
        return self.bill

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['bill'] = self.bill
        return kwargs

    def get_cancel_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.bill.pk})

    def get_success_url(self):
        return self.get_cancel_url()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['form_intro'] = (f'Bill {self.bill.bill_no}: total ₱{self.bill.total_amount:,.2f}, '
                             f'outstanding balance ₱{self.bill.balance:,.2f}.')
        return ctx

    def form_valid(self, form):
        form.instance.bill = self.bill
        form.instance.recorded_by = self.request.user
        with transaction.atomic():
            self.object = form.save()
            self.bill.refresh_status()
        messages.success(
            self.request,
            f'Payment of ₱{self.object.amount:,.2f} was recorded. Bill status: {self.bill.get_status_display()}.')
        return redirect(self.get_success_url())


class PaymentVoidView(StaffRequiredMixin, FormPageMixin, FormView):
    form_class = VoidForm
    form_title = 'Void payment'
    submit_label = 'Void payment'

    @cached_property
    def payment(self):
        return get_object_or_404(Payment.objects.select_related('bill'), pk=self.kwargs['pk'])

    def _blocked(self):
        if self.payment.status == Payment.Status.VOIDED:
            messages.error(self.request, 'This payment has already been voided.')
            return redirect('staff_bill_detail', pk=self.payment.bill_id)
        return None

    def get(self, request, *args, **kwargs):
        blocked = self._blocked()
        return blocked if blocked is not None else super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        blocked = self._blocked()
        return blocked if blocked is not None else super().post(request, *args, **kwargs)

    def get_cancel_url(self):
        return reverse('staff_bill_detail', kwargs={'pk': self.payment.bill_id})

    def get_success_url(self):
        return self.get_cancel_url()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['form_intro'] = (f'Voiding the ₱{self.payment.amount:,.2f} payment on bill '
                             f'{self.payment.bill.bill_no} removes it from the balance.')
        return ctx

    def form_valid(self, form):
        payment = self.payment
        with transaction.atomic():
            payment.status = Payment.Status.VOIDED
            payment.void_reason = form.cleaned_data['reason']
            payment.save(update_fields=['status', 'void_reason'])
            payment.bill.refresh_status()
        return super().form_valid(form)

    def get_success_message(self):
        return 'The payment was voided and the bill balance was recalculated.'


# ---------------------------------------------------------------------------
# Patient: read-only views of their own billing data (BR-09, BR-10)
# ---------------------------------------------------------------------------
class MyBillListView(PatientRequiredMixin, ListView):
    template_name = 'billing/patient/bill_list.html'
    context_object_name = 'bills'

    def get_queryset(self):
        return bills_visible_to_patient(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['linked'] = Patient.objects.filter(user=self.request.user).exists()
        return ctx


class MyBillDetailView(PatientRequiredMixin, DetailView):
    template_name = 'billing/patient/bill_detail.html'
    context_object_name = 'bill'

    def get_queryset(self):
        # Another patient's bill, or a draft, is simply "not found".
        return bills_visible_to_patient(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        bill = self.object
        ctx['groups'] = bill.items_by_category()
        ctx['payments'] = bill.payments.all()
        ctx['amount_paid'] = bill.amount_paid
        ctx['balance'] = bill.balance
        return ctx


class MyPaymentListView(PatientRequiredMixin, ListView):
    template_name = 'billing/patient/payment_list.html'
    context_object_name = 'payments'

    def get_queryset(self):
        return Payment.objects.filter(bill__patient__user=self.request.user).select_related('bill')



# ---------------------------------------------------------------------------
# Patient support, explanations, notifications and audit trail
# ---------------------------------------------------------------------------
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from billing.models import BillingCase, BillExplanation, Notification, AuditLog
from billing.forms import BillingCaseForm, CaseResponseForm, BillExplanationForm


def _staff(user):
    return user.is_authenticated and user.is_billing_staff


def _audit(actor, action, obj, description):
    AuditLog.objects.create(actor=actor, action=action, target_type=obj.__class__.__name__,
                            target_id=str(obj.pk), description=description)


def _notify(user, title, message, url=""):
    if user:
        Notification.objects.create(recipient=user, title=title, message=message, url=url)


@login_required
def patient_explanations(request):
    if request.user.is_billing_staff:
        return redirect("staff_bill_list")
    bills = bills_visible_to_patient(request.user)
    explanations = BillExplanation.objects.filter(bill__in=bills, is_published=True).select_related("bill", "item", "created_by")
    return render(request, "billing/patient/explanations.html", {"explanations": explanations})


@login_required
@user_passes_test(_staff)
def staff_explanation_create(request, pk):
    bill = get_object_or_404(Bill, pk=pk)
    form = BillExplanationForm(request.POST or None, bill=bill)
    if request.method == "POST" and form.is_valid():
        explanation = form.save(commit=False)
        explanation.bill = bill
        explanation.created_by = request.user
        explanation.save()
        _audit(request.user, "PUBLISHED_EXPLANATION", explanation, f"Published an explanation for {bill.bill_no}.")
        _notify(bill.patient.user, "A bill explanation is available", f"New explanation: {explanation.title}", reverse("patient_explanations"))
        messages.success(request, "Bill explanation published.")
        return redirect("staff_bill_detail", pk=bill.pk)
    return render(request, "billing/form.html", {"form": form, "form_title": "Add bill explanation",
        "submit_label": "Publish explanation", "cancel_url": reverse("staff_bill_detail", args=[bill.pk])})


@login_required
def patient_cases(request):
    if request.user.is_billing_staff:
        return redirect("staff_case_list")
    patient = get_object_or_404(Patient, user=request.user)
    cases = BillingCase.objects.filter(patient=patient).select_related("bill")
    return render(request, "billing/patient/cases.html", {"cases": cases})


@login_required
def patient_case_create(request):
    if request.user.is_billing_staff:
        return redirect("staff_case_list")
    patient = get_object_or_404(Patient, user=request.user)
    form = BillingCaseForm(request.POST or None, patient=patient)
    if request.method == "POST" and form.is_valid():
        case = form.save(commit=False)
        case.patient = patient
        case.save()
        _audit(request.user, "SUBMITTED_CASE", case, f"Submitted {case.get_kind_display().lower()} for {case.bill.bill_no}.")
        for staff in CustomUser.objects.filter(role=CustomUser.Role.BILLING_STAFF):
            _notify(staff, "New patient billing case", f"{case.get_kind_display()}: {case.subject}", reverse("staff_case_detail", args=[case.pk]))
        messages.success(request, "Your message was sent to the billing team.")
        return redirect("patient_cases")
    return render(request, "billing/form.html", {"form": form, "form_title": "New inquiry or dispute",
        "submit_label": "Send to billing team", "cancel_url": reverse("patient_cases")})


@login_required
@user_passes_test(_staff)
def staff_case_list(request):
    cases = BillingCase.objects.select_related("patient", "bill").all()
    status = request.GET.get("status", "")
    if status:
        cases = cases.filter(status=status)
    return render(request, "billing/staff/cases.html", {"cases": cases, "statuses": BillingCase.Status.choices, "selected_status": status})


@login_required
@user_passes_test(_staff)
def staff_case_detail(request, pk):
    case = get_object_or_404(BillingCase.objects.select_related("patient__user", "bill"), pk=pk)
    form = CaseResponseForm(request.POST or None, initial={"staff_response": case.staff_response, "status": case.status})
    if request.method == "POST" and form.is_valid():
        case.staff_response = form.cleaned_data["staff_response"]
        case.status = form.cleaned_data["status"]
        case.responded_by = request.user
        case.save()
        _audit(request.user, "RESPONDED_TO_CASE", case, f"Updated case {case.pk} for {case.bill.bill_no}.")
        _notify(case.patient.user, "Your billing case was updated", f"{case.subject}: {case.get_status_display()}", reverse("patient_cases"))
        messages.success(request, "Your response was saved and the patient was notified.")
        return redirect("staff_case_detail", pk=case.pk)
    return render(request, "billing/staff/case_detail.html", {"case": case, "form": form})


@login_required
def notifications_list(request):
    items = Notification.objects.filter(recipient=request.user)
    return render(request, "billing/notifications.html", {"notifications": items})


@login_required
@require_POST
def notification_mark_read(request, pk):
    item = get_object_or_404(Notification, pk=pk, recipient=request.user)
    item.is_read = True
    item.save(update_fields=["is_read"])
    return redirect(item.url or "notifications")


@login_required
@user_passes_test(_staff)
def audit_trail(request):
    logs = AuditLog.objects.select_related("actor")[:250]
    return render(request, "billing/staff/audit_trail.html", {"logs": logs})
