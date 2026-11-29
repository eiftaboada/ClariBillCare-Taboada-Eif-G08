from django.db import migrations

CATEGORIES = [
    (1, 'Medicines', 'Drugs and medical supplies given to the patient.'),
    (2, 'Laboratory Tests', 'Laboratory and diagnostic tests.'),
    (3, 'Room Fees', 'Room and board charges.'),
    (4, 'Professional Fees', 'Fees of doctors and other health professionals.'),
    (5, 'Other', 'Any other hospital charge.'),
]


def seed_categories(apps, schema_editor):
    ChargeCategory = apps.get_model('billing', 'ChargeCategory')
    for order, name, description in CATEGORIES:
        ChargeCategory.objects.get_or_create(
            category_name=name,
            defaults={'display_order': order, 'description': description, 'is_active': True},
        )


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed_categories, migrations.RunPython.noop),
    ]
