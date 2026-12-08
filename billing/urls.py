from django.urls import path

from billing import views

urlpatterns = [
    # staff: patient records
    path('staff/patients/', views.PatientListView.as_view(), name='staff_patient_list'),
    path('staff/patients/new/', views.PatientCreateView.as_view(), name='staff_patient_create'),
    path('staff/patients/<int:pk>/edit/', views.PatientUpdateView.as_view(), name='staff_patient_edit'),
    path('staff/patients/<int:pk>/delete/', views.PatientDeleteView.as_view(), name='staff_patient_delete'),
    # staff: bills
    path('staff/bills/', views.StaffBillListView.as_view(), name='staff_bill_list'),
    path('staff/bills/new/', views.BillCreateView.as_view(), name='staff_bill_create'),
    path('staff/bills/<int:pk>/', views.StaffBillDetailView.as_view(), name='staff_bill_detail'),
    path('staff/bills/<int:pk>/edit/', views.BillUpdateView.as_view(), name='staff_bill_edit'),
    path('staff/bills/<int:pk>/delete/', views.BillDeleteView.as_view(), name='staff_bill_delete'),
    path('staff/bills/<int:pk>/issue/', views.BillIssueView.as_view(), name='staff_bill_issue'),
    path('staff/bills/<int:pk>/void/', views.BillVoidView.as_view(), name='staff_bill_void'),
    # staff: bill items
    path('staff/bills/<int:pk>/items/add/', views.ItemCreateView.as_view(), name='staff_item_add'),
    path('staff/items/<int:pk>/edit/', views.ItemUpdateView.as_view(), name='staff_item_edit'),
    path('staff/items/<int:pk>/delete/', views.ItemDeleteView.as_view(), name='staff_item_delete'),
    # staff: payments
    path('staff/bills/<int:pk>/payments/add/', views.PaymentCreateView.as_view(), name='staff_payment_add'),
    path('staff/payments/<int:pk>/void/', views.PaymentVoidView.as_view(), name='staff_payment_void'),
    # patient
    path('my/bills/', views.MyBillListView.as_view(), name='my_bill_list'),
    path('my/bills/<int:pk>/', views.MyBillDetailView.as_view(), name='my_bill_detail'),
    path('my/payments/', views.MyPaymentListView.as_view(), name='my_payment_list'),
    path('my/explanations/', views.patient_explanations, name='patient_explanations'),
    path('staff/bills/<int:pk>/explanations/new/', views.staff_explanation_create, name='staff_explanation_create'),
    path('my/billing-cases/', views.patient_cases, name='patient_cases'),
    path('my/billing-cases/new/', views.patient_case_create, name='patient_case_create'),
    path('staff/billing-cases/', views.staff_case_list, name='staff_case_list'),
    path('staff/billing-cases/<int:pk>/', views.staff_case_detail, name='staff_case_detail'),
    path('notifications/', views.notifications_list, name='notifications'),
    path('notifications/<int:pk>/read/', views.notification_mark_read, name='notification_mark_read'),
    path('staff/audit-trail/', views.audit_trail, name='audit_trail'),
]

