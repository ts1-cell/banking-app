from datetime import timedelta
from decimal import Decimal
from importlib import import_module
from io import StringIO
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from conversionservice.testutils import LocalRatesMixin
from register.models import UserProfile, get_or_create_profile

# Long enough, not numeric, not a common password, and unlike any username used
# here — so it satisfies every configured AUTH_PASSWORD_VALIDATOR.
STRONG_PASSWORD = 'Zebra-Quilt-Harbour-71'


class RegistrationTests(LocalRatesMixin, TestCase):

    def payload(self, **overrides):
        data = {
            'username': 'alice',
            'first_name': 'Alice',
            'last_name': 'Adams',
            'email': 'alice@example.com',
            'password': STRONG_PASSWORD,
            'password_confirm': STRONG_PASSWORD,
            'currency': 'GBP',
        }
        data.update(overrides)
        return data

    def test_creates_user_and_profile(self):
        response = self.client.post(reverse('register'), self.payload())

        self.assertRedirects(response, reverse('dashboard'))
        profile = UserProfile.objects.get(user__username='alice')
        self.assertEqual(profile.currency, 'GBP')
        self.assertEqual(profile.balance, Decimal('500.00'))
        self.assertFalse(profile.is_admin)

    def test_starting_balance_is_converted_into_chosen_currency(self):
        self.client.post(reverse('register'), self.payload(currency='USD'))

        profile = UserProfile.objects.get(user__username='alice')
        self.assertEqual(profile.currency, 'USD')
        self.assertEqual(profile.balance, Decimal('635.00'))  # 500 GBP at 1.27

    def test_rejects_weak_password(self):
        """AUTH_PASSWORD_VALIDATORS must actually apply to this form.

        create_user() does not run them, so without explicit validation in the
        form the validators configured in settings would have no effect.
        """
        response = self.client.post(
            reverse('register'),
            self.payload(password='password', password_confirm='password'),
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='alice').exists())
        self.assertIn('password', response.context['form'].errors)

    def test_rejects_short_password(self):
        response = self.client.post(
            reverse('register'), self.payload(password='ab1', password_confirm='ab1')
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='alice').exists())

    def test_rejects_mismatched_passwords(self):
        response = self.client.post(
            reverse('register'), self.payload(password_confirm='something-else-97')
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='alice').exists())
        self.assertIn('password_confirm', response.context['form'].errors)

    def test_rejects_duplicate_email_case_insensitively(self):
        User.objects.create_user('existing', 'ALICE@example.com', STRONG_PASSWORD)

        response = self.client.post(reverse('register'), self.payload())

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='alice').exists())
        self.assertIn('email', response.context['form'].errors)

    def test_rejects_duplicate_username_case_insensitively(self):
        User.objects.create_user('Alice', 'other@example.com', STRONG_PASSWORD)

        response = self.client.post(reverse('register'), self.payload())

        self.assertEqual(response.status_code, 200)
        self.assertIn('username', response.context['form'].errors)

    def test_no_profile_is_left_behind_when_registration_fails(self):
        self.client.post(reverse('register'), self.payload(password_confirm='nope-1234'))
        self.assertEqual(UserProfile.objects.count(), 0)


class ProfileHelperTests(TestCase):

    def test_creates_a_missing_profile(self):
        """Accounts made outside the sign-up flow used to 500 on every page."""
        user = User.objects.create_user('nobody', 'nobody@example.com', STRONG_PASSWORD)
        self.assertFalse(UserProfile.objects.filter(user=user).exists())

        profile = get_or_create_profile(user)

        self.assertEqual(profile.balance, Decimal('0.00'))
        self.assertEqual(profile.currency, 'GBP')
        self.assertFalse(profile.is_admin)

    def test_superuser_gets_the_in_app_admin_role(self):
        superuser = User.objects.create_superuser(
            'root', 'root@example.com', STRONG_PASSWORD
        )
        self.assertTrue(get_or_create_profile(superuser).is_admin)

    def test_is_idempotent(self):
        user = User.objects.create_user('nobody', 'nobody@example.com', STRONG_PASSWORD)

        first = get_or_create_profile(user)
        first.balance = Decimal('42.00')
        first.save()

        self.assertEqual(get_or_create_profile(user).pk, first.pk)
        self.assertEqual(UserProfile.objects.count(), 1)
        self.assertEqual(get_or_create_profile(user).balance, Decimal('42.00'))


class LoginTests(LocalRatesMixin, TestCase):

    def test_member_lands_on_the_member_dashboard(self):
        user = User.objects.create_user('member', 'member@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=user, currency='GBP', balance=Decimal('10.00'))

        response = self.client.post(
            reverse('login'), {'username': 'member', 'password': STRONG_PASSWORD}
        )
        self.assertRedirects(response, reverse('dashboard'))

    def test_admin_lands_on_the_admin_dashboard(self):
        user = User.objects.create_user('boss', 'boss@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=user, balance=Decimal('0.00'), is_admin=True)

        response = self.client.post(
            reverse('login'), {'username': 'boss', 'password': STRONG_PASSWORD}
        )
        self.assertRedirects(response, reverse('admin_dashboard'))

    def test_superuser_without_a_profile_can_sign_in(self):
        """Regression: this path used to raise RelatedObjectDoesNotExist."""
        User.objects.create_superuser('root', 'root@example.com', STRONG_PASSWORD)

        response = self.client.post(
            reverse('login'), {'username': 'root', 'password': STRONG_PASSWORD}
        )
        self.assertRedirects(response, reverse('admin_dashboard'))


class UniqueEmailTests(LocalRatesMixin, TestCase):

    def test_the_database_refuses_a_duplicate_email(self):
        User.objects.create_user('alice', 'alice@example.com', STRONG_PASSWORD)
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user('alice2', 'ALICE@example.com', STRONG_PASSWORD)

    def test_accounts_without_an_email_are_still_allowed(self):
        User.objects.create_user('one')
        User.objects.create_user('two')

    def test_losing_a_sign_up_race_shows_a_form_error(self):
        boss = User.objects.create_user('boss', 'boss@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=boss, is_admin=True)
        data = {
            'username': 'alice', 'first_name': 'Alice', 'last_name': 'Adams',
            'email': 'boss@example.com', 'password': STRONG_PASSWORD,
            'password_confirm': STRONG_PASSWORD, 'currency': 'GBP',
        }
        # Skipping the form's check stands in for another sign-up that commits
        # between the check and the insert.
        with patch('register.forms.BaseAccountForm.clean_email',
                   lambda form: form.cleaned_data['email']):
            for url, user in (('register', None), ('admin_register', boss)):
                with self.subTest(url):
                    if user:
                        self.client.force_login(user)
                    response = self.client.post(reverse(url), data)
                    self.assertContains(response, 'has just been taken')
        self.assertEqual(User.objects.count(), 1)

    def test_the_migration_names_existing_duplicates(self):
        migration = import_module('register.migrations.0002_unique_user_email')
        with connection.cursor() as cursor:
            cursor.execute('DROP INDEX register_unique_user_email')
        User.objects.create_user('alice', 'alice@example.com')
        User.objects.create_user('alice2', 'ALICE@example.com')

        with self.assertRaisesMessage(RuntimeError, 'alice, alice2'):
            migration.refuse_duplicates(apps, None)


class SignInThrottleTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        make = User.objects.create_user
        for name in ('alice', 'bob'):
            UserProfile.objects.create(user=make(name, f'{name}@example.com', STRONG_PASSWORD))

    def _login(self, username='alice', password=STRONG_PASSWORD, **extra):
        return self.client.post(
            reverse('login'), {'username': username, 'password': password}, **extra
        )

    def _fail(self, times):
        for _ in range(times):
            self.assertContains(self._login(password='wrong'), 'No account matches')

    def test_the_right_password_is_refused_after_five_failures(self):
        self._fail(5)

        for name in ('alice', 'ALICE'):
            self.assertContains(self._login(name), 'Too many failed sign-in attempts')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_the_block_ends_after_fifteen_minutes(self):
        self._fail(5)
        with patch('django.core.cache.backends.locmem.time.time',
                   return_value=timezone.now().timestamp() + 15 * 60 + 1):
            self.assertRedirects(self._login(), reverse('dashboard'))

    def test_the_block_covers_one_account_from_one_address(self):
        self._fail(5)

        self.assertRedirects(self._login('bob'), reverse('dashboard'))
        self.client.logout()
        self.assertRedirects(self._login(REMOTE_ADDR='10.0.0.9'), reverse('dashboard'))

    @override_settings(CLIENT_IP_HEADER='HTTP_CF_CONNECTING_IP')
    def test_visitors_behind_the_render_proxy_are_told_apart(self):
        for _ in range(5):
            self._login(password='wrong', HTTP_CF_CONNECTING_IP='203.0.113.1')

        blocked = self._login(HTTP_CF_CONNECTING_IP='203.0.113.1')
        self.assertContains(blocked, 'Too many failed sign-in attempts')
        owner = self._login(HTTP_CF_CONNECTING_IP='203.0.113.2')
        self.assertRedirects(owner, reverse('dashboard'))

    def test_the_proxy_header_is_ignored_elsewhere(self):
        for n in range(5):
            self._login(password='wrong', HTTP_CF_CONNECTING_IP=f'203.0.113.{n}')
        self.assertContains(self._login(), 'Too many failed sign-in attempts')

    def test_signing_in_resets_the_count(self):
        self._fail(4)
        self._login()
        self.client.logout()
        self._fail(5)


class IdleTimeoutTests(LocalRatesMixin, TestCase):

    def test_browsing_extends_the_session_but_the_badge_poll_does_not(self):
        user = User.objects.create_user('alice', 'alice@example.com', STRONG_PASSWORD)
        self.client.force_login(user)
        soon = timezone.now() + timedelta(hours=1)
        Session.objects.update(expire_date=soon)

        response = self.client.get(reverse('notification_count'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('sessionid', response.cookies)
        self.assertEqual(Session.objects.get().expire_date, soon)

        response = self.client.get(reverse('dashboard'))
        self.assertIn('sessionid', response.cookies)
        self.assertGreater(Session.objects.get().expire_date, soon)


class SignInIdentifierTests(LocalRatesMixin, TestCase):
    """Payments are addressed by email, so the login screen accepts one too."""

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            'tabish', 'Tabish@Example.com', STRONG_PASSWORD
        )
        UserProfile.objects.create(user=self.user, balance=Decimal('10.00'))

    def _login(self, identifier):
        return self.client.post(
            reverse('login'), {'username': identifier, 'password': STRONG_PASSWORD}
        )

    def test_username_works(self):
        self.assertRedirects(self._login('tabish'), reverse('dashboard'))

    def test_email_works(self):
        self.assertRedirects(self._login('Tabish@Example.com'), reverse('dashboard'))

    def test_email_is_case_insensitive(self):
        self.assertRedirects(self._login('tabish@example.com'), reverse('dashboard'))

    def test_username_is_case_insensitive(self):
        self.assertRedirects(self._login('TABISH'), reverse('dashboard'))

    def test_wrong_password_is_rejected(self):
        response = self.client.post(
            reverse('login'), {'username': 'tabish', 'password': 'not-the-password'}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_unknown_identifier_is_rejected(self):
        response = self._login('nobody@example.com')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_a_username_cannot_squat_on_somebody_elses_email(self):
        """Sign-in accepts either identifier, so they share one namespace.

        Registering the username 'Tabish@Example.com' used to be allowed. That
        address then matched two accounts, the backend refused to guess between
        them, and the real owner could no longer sign in by email at all —
        an account lockout available to anyone who knew the address.
        """
        response = self.client.post(reverse('register'), {
            'username': 'Tabish@Example.com',
            'first_name': 'Squat', 'last_name': 'Ter',
            'email': 'squatter@example.com',
            'password': STRONG_PASSWORD, 'password_confirm': STRONG_PASSWORD,
            'currency': 'GBP',
        })

        self.assertEqual(response.status_code, 200, 'sign-up should be rejected')
        self.assertFalse(User.objects.filter(email='squatter@example.com').exists())
        # The victim is unaffected.
        self.assertRedirects(self._login('Tabish@Example.com'), reverse('dashboard'))

    def test_an_email_cannot_squat_on_somebody_elses_username(self):
        """The other half of the shared namespace.

        Needs a user whose username is itself email-shaped — otherwise the
        duplicate-email rule catches the collision first and this proves
        nothing about the username check.
        """
        holder = User.objects.create_user(
            'holder@example.com', 'someone.else@example.com', STRONG_PASSWORD
        )
        UserProfile.objects.create(user=holder, balance=Decimal('10.00'))

        response = self.client.post(reverse('register'), {
            'username': 'newcomer',
            'first_name': 'New', 'last_name': 'Comer',
            'email': 'HOLDER@example.com',
            'password': STRONG_PASSWORD, 'password_confirm': STRONG_PASSWORD,
            'currency': 'GBP',
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='newcomer').exists())

    def test_the_form_says_it_accepts_either(self):
        page = self.client.get(reverse('login'))
        self.assertContains(page, 'Username or email')


class EntryPointTests(LocalRatesMixin, TestCase):
    """The addresses a newcomer actually types must not 404.

    Every page lives under a sub-path, so the site root and the bare
    /webapps2026/ prefix both used to return 404 — including the URL the
    README tells people to open.
    """

    def test_site_root_reaches_the_login_page(self):
        response = self.client.get('/', follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[-1][0], f'{reverse("login")}?next={reverse("dashboard")}')

    def test_documented_prefix_reaches_the_login_page(self):
        response = self.client.get('/webapps2026/', follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_djangos_own_admin_site_is_not_exposed(self):
        """This project serves its own admin; Django's would be a second,
        unused authentication endpoint."""
        self.assertEqual(self.client.get('/admin/').status_code, 404)

    def test_signed_in_user_lands_on_the_dashboard(self):
        user = User.objects.create_user('member', 'member@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=user, balance=Decimal('10.00'))
        self.client.force_login(user)

        response = self.client.get('/', follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[-1][0], reverse('dashboard'))


class LogoutTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('member', 'member@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=self.user, balance=Decimal('10.00'))
        self.client.force_login(self.user)

    def test_post_signs_the_user_out(self):
        response = self.client.post(reverse('logout'))

        self.assertRedirects(response, reverse('login'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_get_cannot_sign_the_user_out(self):
        """A third-party page must not be able to force a logout via a link."""
        response = self.client.get(reverse('logout'))

        self.assertEqual(response.status_code, 405)
        self.assertIn('_auth_user_id', self.client.session)

    def test_the_sign_out_control_is_a_csrf_protected_form(self):
        page = self.client.get(reverse('dashboard'))

        self.assertContains(page, f'action="{reverse("logout")}"')
        self.assertContains(page, 'csrfmiddlewaretoken')


class AdminRegistrationTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user('boss', 'boss@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=self.admin, balance=Decimal('0.00'), is_admin=True)

        self.member = User.objects.create_user('member', 'member@example.com', STRONG_PASSWORD)
        UserProfile.objects.create(user=self.member, balance=Decimal('50.00'))

    def test_anonymous_visitor_is_sent_to_login(self):
        response = self.client.get(reverse('admin_register'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_member_cannot_reach_it(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('admin_register'))
        self.assertRedirects(response, reverse('dashboard'))

    def test_admin_can_create_another_admin(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse('admin_register'), {
            'username': 'deputy',
            'first_name': 'Dana',
            'last_name': 'Deputy',
            'email': 'deputy@example.com',
            'password': STRONG_PASSWORD,
            'password_confirm': STRONG_PASSWORD,
        })

        self.assertRedirects(response, reverse('admin_dashboard'))
        profile = UserProfile.objects.get(user__username='deputy')
        self.assertTrue(profile.is_admin)
        self.assertEqual(profile.balance, Decimal('0.00'))

    def test_admin_creation_also_rejects_duplicate_emails(self):
        """Without this, two accounts share an email and payment lookups break."""
        self.client.force_login(self.admin)

        response = self.client.post(reverse('admin_register'), {
            'username': 'deputy',
            'first_name': 'Dana',
            'last_name': 'Deputy',
            'email': 'MEMBER@example.com',
            'password': STRONG_PASSWORD,
            'password_confirm': STRONG_PASSWORD,
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='deputy').exists())


class CreateAdminCommandTests(TestCase):
    """`manage.py create_admin` is the only way to get a first admin account.

    It bypasses the sign-up forms, so every rule they enforce has to be
    enforced here separately — including the shared username/email namespace.
    """

    ENV = {'DJANGO_ADMIN_PASSWORD': STRONG_PASSWORD}

    def _run(self, **kwargs):
        options = {'username': 'root', 'email': 'root@example.com', 'noinput': True}
        options.update(kwargs)
        # stdout is swallowed so the command's success line does not interleave
        # with the test runner's own progress output.
        with patch.dict('os.environ', self.ENV):
            call_command('create_admin', stdout=StringIO(), stderr=StringIO(), **options)

    def test_creates_an_admin_with_no_balance(self):
        self._run()

        profile = UserProfile.objects.get(user__username='root')
        self.assertTrue(profile.is_admin)
        self.assertEqual(profile.balance, Decimal('0.00'))
        self.assertTrue(profile.user.check_password(STRONG_PASSWORD))

    def test_rejects_a_weak_password(self):
        with patch.dict('os.environ', {'DJANGO_ADMIN_PASSWORD': '123'}):
            with self.assertRaises(CommandError):
                call_command('create_admin', username='root',
                             email='root@example.com', noinput=True)
        self.assertFalse(User.objects.filter(username='root').exists())

    def test_requires_the_password_env_var_with_noinput(self):
        with patch.dict('os.environ', {}, clear=True):
            with self.assertRaises(CommandError):
                call_command('create_admin', username='root',
                             email='root@example.com', noinput=True)

    def test_rejects_a_duplicate_username(self):
        self._run()
        with self.assertRaises(CommandError):
            self._run(email='other@example.com')

    def test_rejects_a_duplicate_email(self):
        self._run()
        with self.assertRaises(CommandError):
            self._run(username='other')

    def test_rejects_a_username_matching_an_existing_email(self):
        """Sign-in accepts either identifier, so the two share a namespace."""
        self._run()
        with self.assertRaises(CommandError):
            self._run(username='ROOT@example.com', email='second@example.com')

    def test_rejects_an_email_matching_an_existing_username(self):
        self._run(username='holder@example.com', email='someone@example.com')
        with self.assertRaises(CommandError):
            self._run(username='second', email='HOLDER@example.com')

    # --skip-if-exists exists for redeploys: the Render build script runs this
    # command on every deploy, and a duplicate must not fail the build.

    def test_skip_if_exists_tolerates_a_duplicate_username(self):
        self._run()
        self._run(skip_if_exists=True)  # must not raise
        self.assertEqual(User.objects.filter(username='root').count(), 1)

    def test_skip_if_exists_tolerates_a_duplicate_email(self):
        self._run()
        self._run(username='other', skip_if_exists=True)
        self.assertFalse(User.objects.filter(username='other').exists())

    def test_skip_if_exists_tolerates_a_cross_namespace_collision(self):
        self._run()
        self._run(username='ROOT@example.com', email='second@example.com',
                  skip_if_exists=True)
        self._run(username='holder@example.com', email='someone@example.com')
        self._run(username='second', email='HOLDER@example.com', skip_if_exists=True)
        self.assertFalse(User.objects.filter(username='second').exists())

    def test_skip_if_exists_still_creates_a_missing_admin(self):
        self._run(skip_if_exists=True)
        self.assertTrue(UserProfile.objects.get(user__username='root').is_admin)
