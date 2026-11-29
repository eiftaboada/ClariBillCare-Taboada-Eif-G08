from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from billing.models import Bill, BillItem, ChargeCategory, Patient, Payment

User = get_user_model()
PASSWORD = 'Str0ngPass!77'


def make_user(username, role=User.Role.PATIENT):
    return User.objects.create_user(username=username, email=f'{username}@example.com',
                                    password=PASSWORD, role=role)


def make_patient(number='HP-1001', user=None, **extra):
    data = dict(first_name='Ana', last_name='Reyes', birth_date='1985-03-02')
    data.update(extra)
    return Patient.objects.create(hospital_patient_no=number, user=user, **data)


def make_bill(patient, staff, status=Bill.Status.DRAFT, with_item=False):
    today = timezone.localdate()
    bill = Bill.objects.create(
        patient=patient, created_by=staff, admission_date=today - timedelta(days=3),
        billing_date=today, due_date=today + timedelta(days=14),
    )
    if with_item:
        add_item(bill)
    if status != Bill.Status.DRAFT:
        bill.status = status
        bill.issued_at = timezone.now()
        bill.save()
    return bill


def add_item(bill, price='100.00', qty='2', category_name='Medicines', description='Paracetamol'):
    return BillItem.objects.create(
        bill=bill, category=ChargeCategory.objects.get(category_name=category_name),
        description=description, quantity=Decimal(qty), unit_price=Decimal(price))


class BillingTestCase(TestCase):
    def setUp(self):
        self.staff = make_user('staff1', User.Role.BILLING_STAFF)
        self.user_a = make_user('ana')
        self.user_b = make_user('ben')
        self.patient_a = make_patient('HP-1001', self.user_a)
        self.patient_b = make_patient('HP-1002', self.user_b, first_name='Ben', last_name='Cruz')

    def login_staff(self):
        self.client.force_login(self.staff)

    def login_patient(self, user=None):
        self.client.force_login(user or self.user_a)


class ModelTests(BillingTestCase):
    def test_default_categories_are_seeded(self):
        names = list(ChargeCategory.objects.values_list('category_name', flat=True))
        self.assertEqual(names, ['Medicines', 'Laboratory Tests', 'Room Fees', 'Professional Fees', 'Other'])

    def test_bill_gets_unique_number_and_defaults_to_draft(self):
        b1, b2 = make_bill(self.patient_a, self.staff), make_bill(self.patient_a, self.staff)
        self.assertTrue(b1.bill_no.startswith('BILL-'))
        self.assertNotEqual(b1.bill_no, b2.bill_no)
        self.assertEqual(b1.status, Bill.Status.DRAFT)

    def test_line_total_and_bill_total_are_calculated(self):
        bill = make_bill(self.patient_a, self.staff)
        item = add_item(bill, price='125.50', qty='2')
        add_item(bill, price='10.00', qty='3', category_name='Room Fees', description='Bed')
        bill.refresh_from_db()
        self.assertEqual(item.line_total, Decimal('251.00'))
        self.assertEqual(bill.total_amount, Decimal('281.00'))

    def test_total_is_recalculated_when_item_changes_or_is_removed(self):
        bill = make_bill(self.patient_a, self.staff)
        item = add_item(bill, price='100.00', qty='1')
        item.unit_price = Decimal('150.00')
        item.save()
        bill.refresh_from_db()
        self.assertEqual(bill.total_amount, Decimal('150.00'))
        item.delete()
        bill.refresh_from_db()
        self.assertEqual(bill.total_amount, Decimal('0.00'))

    def test_database_rejects_zero_quantity(self):
        bill = make_bill(self.patient_a, self.staff)
        with self.assertRaises(IntegrityError), transaction.atomic():
            add_item(bill, qty='0')

    def test_items_are_grouped_by_category_in_display_order(self):
        bill = make_bill(self.patient_a, self.staff)
        add_item(bill, category_name='Room Fees', description='Bed')
        add_item(bill, category_name='Medicines', description='Aspirin')
        groups = bill.items_by_category()
        self.assertEqual([g['category'].category_name for g in groups], ['Medicines', 'Room Fees'])


class AccessControlTests(BillingTestCase):
    staff_urls = ['staff_patient_list', 'staff_patient_create', 'staff_bill_list', 'staff_bill_create']
    patient_urls = ['my_bill_list', 'my_payment_list']

    def test_anonymous_users_are_sent_to_login(self):
        for name in self.staff_urls + self.patient_urls:
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 302, name)
            self.assertIn(reverse('login'), response.url)

    def test_patients_cannot_open_staff_pages(self):
        self.login_patient()
        for name in self.staff_urls:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        bill = make_bill(self.patient_a, self.staff)
        self.assertEqual(self.client.get(reverse('staff_bill_detail', args=[bill.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('staff_bill_issue', args=[bill.pk])).status_code, 403)

    def test_staff_cannot_open_patient_pages(self):
        self.login_staff()
        for name in self.patient_urls:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)


class PatientRecordTests(BillingTestCase):
    data = {'hospital_patient_no': 'HP-2000', 'first_name': 'Carla', 'last_name': 'Lim',
            'birth_date': '1992-07-01', 'contact_number': '0917 123 4567', 'address': 'Cebu City'}

    def test_staff_can_create_patient_record(self):
        self.login_staff()
        response = self.client.post(reverse('staff_patient_create'), self.data, follow=True)
        self.assertRedirects(response, reverse('staff_patient_list'))
        self.assertContains(response, 'was created')
        self.assertTrue(Patient.objects.filter(hospital_patient_no='HP-2000').exists())

    def test_patient_number_must_be_unique(self):
        self.login_staff()
        response = self.client.post(reverse('staff_patient_create'), {**self.data, 'hospital_patient_no': 'hp-1001'})
        self.assertIn('hospital_patient_no', response.context['form'].errors)

    def test_required_fields_and_future_birth_date(self):
        self.login_staff()
        response = self.client.post(reverse('staff_patient_create'), {})
        for field in ('hospital_patient_no', 'first_name', 'last_name', 'birth_date'):
            self.assertIn(field, response.context['form'].errors)
        future = (timezone.localdate() + timedelta(days=2)).isoformat()
        response = self.client.post(reverse('staff_patient_create'), {**self.data, 'birth_date': future})
        self.assertIn('birth_date', response.context['form'].errors)

    def test_staff_can_update_patient_record(self):
        self.login_staff()
        data = {**self.data, 'hospital_patient_no': 'HP-1001', 'first_name': 'Anna', 'last_name': 'Reyes',
                'user': self.user_a.pk}
        self.client.post(reverse('staff_patient_edit', args=[self.patient_a.pk]), data)
        self.patient_a.refresh_from_db()
        self.assertEqual(self.patient_a.first_name, 'Anna')
        self.assertEqual(self.patient_a.user, self.user_a)

    def test_patient_without_bills_can_be_deleted_but_not_with_bills(self):
        self.login_staff()
        make_bill(self.patient_a, self.staff)
        self.client.post(reverse('staff_patient_delete', args=[self.patient_a.pk]))
        self.assertTrue(Patient.objects.filter(pk=self.patient_a.pk).exists())
        self.client.post(reverse('staff_patient_delete', args=[self.patient_b.pk]))
        self.assertFalse(Patient.objects.filter(pk=self.patient_b.pk).exists())

    def test_search_filters_patients(self):
        self.login_staff()
        response = self.client.get(reverse('staff_patient_list'), {'q': 'Cruz'})
        self.assertContains(response, 'HP-1002')
        self.assertNotContains(response, 'HP-1001')


class StaffBillTests(BillingTestCase):
    def bill_data(self, **extra):
        today = timezone.localdate()
        data = {'patient': self.patient_a.pk, 'admission_date': (today - timedelta(days=2)).isoformat(),
                'discharge_date': today.isoformat(), 'billing_date': today.isoformat(),
                'due_date': (today + timedelta(days=10)).isoformat()}
        data.update(extra)
        return data

    def item_data(self, **extra):
        data = {'category': ChargeCategory.objects.get(category_name='Medicines').pk,
                'description': 'Amoxicillin', 'quantity': '3', 'unit_price': '45.50'}
        data.update(extra)
        return data

    def test_create_bill_links_it_to_the_staff_user(self):
        self.login_staff()
        response = self.client.post(reverse('staff_bill_create'), self.bill_data(), follow=True)
        bill = Bill.objects.get()
        self.assertRedirects(response, reverse('staff_bill_detail', args=[bill.pk]))
        self.assertContains(response, 'was created')
        self.assertEqual(bill.created_by, self.staff)
        self.assertEqual(bill.status, Bill.Status.DRAFT)
        self.assertEqual(bill.patient, self.patient_a)

    def test_bill_date_rules(self):
        self.login_staff()
        today = timezone.localdate()
        response = self.client.post(reverse('staff_bill_create'), self.bill_data(
            discharge_date=(today - timedelta(days=9)).isoformat(),
            due_date=(today - timedelta(days=1)).isoformat()))
        errors = response.context['form'].errors
        self.assertIn('discharge_date', errors)
        self.assertIn('due_date', errors)
        self.assertFalse(Bill.objects.exists())

    def test_required_fields(self):
        self.login_staff()
        response = self.client.post(reverse('staff_bill_create'), {})
        for field in ('patient', 'admission_date', 'due_date'):
            self.assertIn(field, response.context['form'].errors)

    def test_add_edit_and_remove_item_updates_total(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff)
        self.client.post(reverse('staff_item_add', args=[bill.pk]), self.item_data())
        bill.refresh_from_db()
        self.assertEqual(bill.total_amount, Decimal('136.50'))
        item = bill.items.get()
        self.client.post(reverse('staff_item_edit', args=[item.pk]), self.item_data(quantity='1'))
        bill.refresh_from_db()
        self.assertEqual(bill.total_amount, Decimal('45.50'))
        self.client.post(reverse('staff_item_delete', args=[item.pk]))
        bill.refresh_from_db()
        self.assertEqual(bill.total_amount, Decimal('0.00'))
        self.assertFalse(bill.items.exists())

    def test_item_validation(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff)
        url = reverse('staff_item_add', args=[bill.pk])
        self.assertIn('quantity', self.client.post(url, self.item_data(quantity='0')).context['form'].errors)
        self.assertIn('unit_price', self.client.post(url, self.item_data(unit_price='-1')).context['form'].errors)
        self.assertIn('category', self.client.post(url, self.item_data(category='')).context['form'].errors)
        self.assertIn('description', self.client.post(url, self.item_data(description='  ')).context['form'].errors)
        self.assertFalse(bill.items.exists())

    def test_cannot_issue_bill_without_items(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff)
        response = self.client.post(reverse('staff_bill_issue', args=[bill.pk]), follow=True)
        self.assertContains(response, 'at least one item')
        bill.refresh_from_db()
        self.assertEqual(bill.status, Bill.Status.DRAFT)

    def test_issue_bill(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff, with_item=True)
        self.client.post(reverse('staff_bill_issue', args=[bill.pk]))
        bill.refresh_from_db()
        self.assertEqual(bill.status, Bill.Status.ISSUED)
        self.assertIsNotNone(bill.issued_at)

    def test_edit_bill_dates(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff)
        new_due = (timezone.localdate() + timedelta(days=30)).isoformat()
        self.client.post(reverse('staff_bill_edit', args=[bill.pk]), self.bill_data(due_date=new_due))
        bill.refresh_from_db()
        self.assertEqual(bill.due_date.isoformat(), new_due)

    def test_draft_can_be_deleted_but_issued_bill_cannot(self):
        self.login_staff()
        draft = make_bill(self.patient_a, self.staff)
        issued = make_bill(self.patient_a, self.staff, status=Bill.Status.ISSUED, with_item=True)
        self.client.post(reverse('staff_bill_delete', args=[draft.pk]))
        self.assertFalse(Bill.objects.filter(pk=draft.pk).exists())
        response = self.client.post(reverse('staff_bill_delete', args=[issued.pk]), follow=True)
        self.assertContains(response, 'can only be voided')
        self.assertTrue(Bill.objects.filter(pk=issued.pk).exists())

    def test_void_requires_a_reason(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff, status=Bill.Status.ISSUED, with_item=True)
        url = reverse('staff_bill_void', args=[bill.pk])
        response = self.client.post(url, {'reason': ''})
        self.assertIn('reason', response.context['form'].errors)
        bill.refresh_from_db()
        self.assertEqual(bill.status, Bill.Status.ISSUED)
        self.client.post(url, {'reason': 'Duplicate bill entered by mistake'})
        bill.refresh_from_db()
        self.assertEqual(bill.status, Bill.Status.VOIDED)
        self.assertEqual(bill.void_reason, 'Duplicate bill entered by mistake')

    def test_voided_bill_cannot_be_edited_or_receive_items(self):
        self.login_staff()
        bill = make_bill(self.patient_a, self.staff, status=Bill.Status.VOIDED, with_item=True)
        self.assertEqual(self.client.get(reverse('staff_bill_edit', args=[bill.pk])).status_code, 302)
        self.client.post(reverse('staff_item_add', args=[bill.pk]), self.item_data())
        self.assertEqual(bill.items.count(), 1)

    def test_bill_list_search_and_status_filter(self):
        self.login_staff()
        a = make_bill(self.patient_a, self.staff)
        b = make_bill(self.patient_b, self.staff, status=Bill.Status.ISSUED, with_item=True)
        response = self.client.get(reverse('staff_bill_list'), {'q': 'Cruz'})
        self.assertContains(response, b.bill_no)
        self.assertNotContains(response, a.bill_no)
        response = self.client.get(reverse('staff_bill_list'), {'status': 'DRAFT'})
        self.assertContains(response, a.bill_no)
        self.assertNotContains(response, b.bill_no)


class PaymentTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.bill = make_bill(self.patient_a, self.staff, status=Bill.Status.ISSUED, with_item=True)  # total 200.00
        self.url = reverse('staff_payment_add', args=[self.bill.pk])

    def pay(self, amount, **extra):
        data = {'amount': amount, 'payment_date': timezone.localdate().isoformat(),
                'payment_method': 'CASH', 'reference_no': 'OR-1'}
        data.update(extra)
        return self.client.post(self.url, data)

    def test_partial_then_full_payment_updates_status(self):
        self.login_staff()
        self.pay('50.00')
        self.bill.refresh_from_db()
        self.assertEqual(self.bill.status, Bill.Status.PARTIALLY_PAID)
        self.assertEqual(self.bill.balance, Decimal('150.00'))
        payment = Payment.objects.get()
        self.assertEqual(payment.recorded_by, self.staff)
        self.pay('150.00')
        self.bill.refresh_from_db()
        self.assertEqual(self.bill.status, Bill.Status.PAID)
        self.assertEqual(self.bill.balance, Decimal('0.00'))

    def test_payment_cannot_exceed_balance_or_be_zero_or_future(self):
        self.login_staff()
        self.assertIn('amount', self.pay('200.01').context['form'].errors)
        self.assertIn('amount', self.pay('0').context['form'].errors)
        future = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.assertIn('payment_date', self.pay('10', payment_date=future).context['form'].errors)
        self.assertFalse(Payment.objects.exists())

    def test_payment_not_allowed_on_draft_or_paid_bill(self):
        self.login_staff()
        draft = make_bill(self.patient_a, self.staff, with_item=True)
        response = self.client.get(reverse('staff_payment_add', args=[draft.pk]))
        self.assertEqual(response.status_code, 302)
        self.pay('200.00')
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_voiding_a_payment_recomputes_balance_and_status(self):
        self.login_staff()
        self.pay('200.00')
        self.bill.refresh_from_db()
        self.assertEqual(self.bill.status, Bill.Status.PAID)
        payment = Payment.objects.get()
        void_url = reverse('staff_payment_void', args=[payment.pk])
        self.assertIn('reason', self.client.post(void_url, {'reason': ''}).context['form'].errors)
        self.client.post(void_url, {'reason': 'Entered against the wrong bill'})
        payment.refresh_from_db()
        self.bill.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.VOIDED)
        self.assertEqual(self.bill.status, Bill.Status.ISSUED)
        self.assertEqual(self.bill.balance, Decimal('200.00'))

    def test_payments_are_never_deleted(self):
        self.login_staff()
        self.pay('20.00')
        with self.assertRaises(Exception):
            self.bill.delete()  # PROTECT: a bill with payments cannot be removed


class PatientViewTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.draft = make_bill(self.patient_a, self.staff, with_item=True)
        self.issued = make_bill(self.patient_a, self.staff, status=Bill.Status.ISSUED, with_item=True)
        self.other = make_bill(self.patient_b, self.staff, status=Bill.Status.ISSUED, with_item=True)

    def test_patient_sees_only_own_non_draft_bills(self):
        self.login_patient()
        response = self.client.get(reverse('my_bill_list'))
        self.assertContains(response, self.issued.bill_no)
        self.assertNotContains(response, self.draft.bill_no)
        self.assertNotContains(response, self.other.bill_no)

    def test_patient_bill_detail_groups_items_by_category(self):
        self.login_patient()
        add_item(self.issued, category_name='Laboratory Tests', description='Blood count')
        response = self.client.get(reverse('my_bill_detail', args=[self.issued.pk]))
        self.assertContains(response, 'Medicines')
        self.assertContains(response, 'Laboratory Tests')
        self.assertContains(response, 'Blood count')

    def test_patient_cannot_open_draft_or_other_patients_bill(self):
        self.login_patient()
        self.assertEqual(self.client.get(reverse('my_bill_detail', args=[self.draft.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('my_bill_detail', args=[self.other.pk])).status_code, 404)

    def test_patient_cannot_change_billing_data(self):
        self.login_patient()
        for name, args in (('staff_item_add', [self.issued.pk]), ('staff_bill_issue', [self.draft.pk]),
                           ('staff_payment_add', [self.issued.pk]), ('staff_bill_void', [self.issued.pk])):
            self.assertEqual(self.client.post(reverse(name, args=args), {}).status_code, 403, name)

    def test_payment_history_shows_only_own_payments(self):
        Payment.objects.create(bill=self.issued, recorded_by=self.staff, amount=Decimal('30.00'),
                               reference_no='OR-MINE')
        Payment.objects.create(bill=self.other, recorded_by=self.staff, amount=Decimal('40.00'),
                               reference_no='OR-THEIRS')
        self.login_patient()
        response = self.client.get(reverse('my_payment_list'))
        self.assertContains(response, 'OR-MINE')
        self.assertNotContains(response, 'OR-THEIRS')

    def test_unlinked_patient_account_sees_a_notice(self):
        self.client.force_login(make_user('carol'))
        self.assertContains(self.client.get(reverse('my_bill_list')), 'not linked')


class DashboardTests(BillingTestCase):
    def test_staff_dashboard_shows_billing_overview_and_links(self):
        make_bill(self.patient_a, self.staff, status=Bill.Status.ISSUED, with_item=True)
        self.login_staff()
        response = self.client.get(reverse('staff_dashboard'))
        self.assertContains(response, reverse('staff_bill_list'))
        self.assertContains(response, 'Outstanding balance')
        self.assertContains(response, '200.00')

    def test_patient_dashboard_shows_own_balance_only(self):
        make_bill(self.patient_a, self.staff, status=Bill.Status.ISSUED, with_item=True)
        bill_b = make_bill(self.patient_b, self.staff, status=Bill.Status.ISSUED, with_item=True)
        add_item(bill_b, price='999.00', qty='1', description='Surgery')
        self.login_patient()
        response = self.client.get(reverse('patient_dashboard'))
        self.assertContains(response, reverse('my_bill_list'))
        self.assertContains(response, '200.00')
        self.assertNotContains(response, '1,199.00')
