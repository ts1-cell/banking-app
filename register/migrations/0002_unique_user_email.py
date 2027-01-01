from django.db import migrations
from django.db.models import Count
from django.db.models.functions import Lower


def refuse_duplicates(apps, schema_editor):
    """Name the clashing accounts, which the index's own error would not."""
    User = apps.get_model('auth', 'User')
    users = User.objects.exclude(email='').annotate(key=Lower('email'))
    clashes = users.values('key').annotate(n=Count('pk')).filter(n__gt=1).values('key')
    names = users.filter(key__in=clashes).order_by('key', 'pk').values_list('username', flat=True)
    if names:
        raise RuntimeError(
            'These accounts share an email address with another account: '
            f'{", ".join(names)}. Give each its own email, then migrate again.'
        )


class Migration(migrations.Migration):
    """Enforce in the database what the sign-up forms can only check.

    Payments are addressed by email, so two accounts sharing one could send
    money to the wrong person. The User model belongs to Django, so the index
    cannot be declared on it. Blank emails are exempt: createsuperuser allows them.
    """

    dependencies = [
        ('register', '0001_initial'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(refuse_duplicates, migrations.RunPython.noop),
        migrations.RunSQL(
            "CREATE UNIQUE INDEX register_unique_user_email "
            "ON auth_user (LOWER(email)) WHERE email <> ''",
            'DROP INDEX register_unique_user_email',
        ),
    ]
