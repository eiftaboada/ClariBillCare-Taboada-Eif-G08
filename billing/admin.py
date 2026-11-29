from django.contrib import admin

from billing.models import Bill, BillItem, ChargeCategory, Patient, Payment

admin.site.register(Patient)
admin.site.register(ChargeCategory)
admin.site.register(Bill)
admin.site.register(BillItem)
admin.site.register(Payment)
