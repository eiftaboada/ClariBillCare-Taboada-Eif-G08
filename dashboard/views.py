from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.views.generic import TemplateView

from accounts.mixins import PatientRequiredMixin, StaffRequiredMixin
from accounts.models import CustomUser
from billing.models import Bill, Patient, bills_visible_to_patient

OPEN_STATUSES = (Bill.Status.ISSUED, Bill.Status.PARTIALLY_PAID)


def home(request):
    """Root URL: send visitors to their dashboard (guests go to the login page)."""
    return redirect('dashboard')


@login_required
def dashboard_redirect(request):
    """After login, each user goes to the dashboard of their own role."""
    if request.user.role == CustomUser.Role.BILLING_STAFF:
        return redirect('staff_dashboard')
    return redirect('patient_dashboard')


class PatientDashboardView(PatientRequiredMixin, TemplateView):
    template_name = 'dashboard/patient_dashboard.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        bills = bills_visible_to_patient(self.request.user)
        open_bills = [b for b in bills if b.status in OPEN_STATUSES]
        ctx['patient_record'] = Patient.objects.filter(user=self.request.user).first()
        ctx['bill_count'] = bills.count()
        ctx['open_count'] = len(open_bills)
        ctx['outstanding'] = sum((b.balance for b in open_bills), Decimal('0.00'))
        ctx['recent_bills'] = bills[:5]
        return ctx


class StaffDashboardView(StaffRequiredMixin, TemplateView):
    template_name = 'dashboard/staff_dashboard.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        patients = CustomUser.objects.filter(role=CustomUser.Role.PATIENT)
        ctx['patient_count'] = patients.count()
        ctx['staff_count'] = CustomUser.objects.filter(role=CustomUser.Role.BILLING_STAFF).count()
        ctx['recent_patients'] = patients.order_by('-date_joined')[:5]

        bills = Bill.objects.select_related('patient')
        open_bills = [b for b in bills.filter(status__in=OPEN_STATUSES)]
        ctx['patient_record_count'] = Patient.objects.count()
        ctx['draft_count'] = bills.filter(status=Bill.Status.DRAFT).count()
        ctx['open_count'] = len(open_bills)
        ctx['outstanding'] = sum((b.balance for b in open_bills), Decimal('0.00'))
        ctx['recent_bills'] = bills[:5]
        return ctx
