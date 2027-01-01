import re
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse

from conversionservice.testutils import LocalRatesMixin
from payapp.models import Notification, PaymentRequest, Transaction
from register.models import UserProfile

STRONG_PASSWORD = 'Zebra-Quilt-Harbour-71'


def make_member(username, *, currency='GBP', balance='500.00', is_admin=False,
                first_name=None, email=None):
    user = User.objects.create_user(
        username=username,
        password=STRONG_PASSWORD,
        email=email or f'{username}@example.com',
        first_name=first_name or username.title(),
        last_name='Tester',
    )
    UserProfile.objects.create(
        user=user,
        currency=currency,
        balance=Decimal(balance),
        is_admin=is_admin,
    )
    return user


class SendPaymentTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.alice = make_member('alice')
        self.bob = make_member('bob')
        self.client.force_login(self.alice)

    def balances(self):
        return (
            UserProfile.objects.get(user=self.alice).balance,
            UserProfile.objects.get(user=self.bob).balance,
        )

    def test_moves_money_and_records_the_transaction(self):
        response = self.client.post(
            reverse('send_payment'), {'receiver_email': 'bob@example.com', 'amount': '100.00'}
        )

        self.assertRedirects(response, reverse('transactions'))
        self.assertEqual(self.balances(), (Decimal('400.00'), Decimal('600.00')))

        record = Transaction.objects.get()
        self.assertEqual(record.sender, self.alice)
        self.assertEqual(record.receiver, self.bob)
        self.assertEqual(record.amount, Decimal('100.00'))
        self.assertEqual(record.converted_amount, Decimal('100.00'))

        # One notification for each side of the transfer.
        self.assertEqual(Notification.objects.filter(user=self.alice).count(), 1)
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)

    def test_converts_when_currencies_differ(self):
        UserProfile.objects.filter(user=self.bob).update(currency='USD')

        self.client.post(
            reverse('send_payment'), {'receiver_email': 'bob@example.com', 'amount': '100.00'}
        )

        # Alice is debited in GBP, Bob credited the USD equivalent at 1.27.
        self.assertEqual(self.balances(), (Decimal('400.00'), Decimal('627.00')))
        self.assertEqual(Transaction.objects.get().converted_amount, Decimal('127.00'))

    def test_rejects_an_amount_that_converts_to_nothing(self):
        UserProfile.objects.filter(user=self.alice).update(currency='USD')

        response = self.client.post(
            reverse('send_payment'), {'receiver_email': 'bob@example.com', 'amount': '0.01'}
        )

        self.assertContains(response, 'too small to convert')
        self.assertEqual(self.balances(), (Decimal('500.00'), Decimal('500.00')))

    def test_rejects_a_transfer_larger_than_the_balance(self):
        response = self.client.post(
            reverse('send_payment'), {'receiver_email': 'bob@example.com', 'amount': '10000.00'}
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Insufficient funds')
        self.assertEqual(self.balances(), (Decimal('500.00'), Decimal('500.00')))
        self.assertFalse(Transaction.objects.exists())

    def test_rejects_sending_to_yourself(self):
        response = self.client.post(
            reverse('send_payment'), {'receiver_email': 'alice@example.com', 'amount': '10.00'}
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'cannot send money to yourself')
        self.assertFalse(Transaction.objects.exists())

    def test_rejects_an_unknown_recipient(self):
        response = self.client.post(
            reverse('send_payment'), {'receiver_email': 'ghost@example.com', 'amount': '10.00'}
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Transaction.objects.exists())

    def test_rejects_recipients_who_could_not_use_the_money(self):
        make_member('boss', is_admin=True)
        User.objects.create_superuser('root', 'root@example.com', STRONG_PASSWORD)  # no profile yet
        User.objects.filter(pk=self.bob.pk).update(is_active=False)

        for name in ('boss', 'root', 'bob'):
            for url, field in (('send_payment', 'receiver_email'),
                               ('request_payment', 'requestee_email')):
                with self.subTest(name=name, url=url):
                    response = self.client.post(
                        reverse(url), {field: f'{name}@example.com', 'amount': '10.00'}
                    )
                    self.assertContains(response, 'No user found with this email.')

        self.assertFalse(Transaction.objects.exists())
        self.assertFalse(PaymentRequest.objects.exists())

    def test_a_user_with_payments_cannot_be_deleted(self):
        self.client.post(
            reverse('send_payment'), {'receiver_email': 'bob@example.com', 'amount': '10.00'}
        )

        for user in (self.alice, self.bob):
            with self.assertRaises(ProtectedError):
                user.delete()
        self.assertEqual(Transaction.objects.count(), 1)

    def test_recipient_email_is_matched_case_insensitively(self):
        response = self.client.post(
            reverse('send_payment'), {'receiver_email': 'BOB@example.com', 'amount': '10.00'}
        )

        self.assertRedirects(response, reverse('transactions'))
        self.assertEqual(self.balances(), (Decimal('490.00'), Decimal('510.00')))

    def test_the_amount_preview_uses_the_senders_own_currency(self):
        """The preview used to be hardcoded to USD for every account.

        It read a `select[name="currency"]` that does not exist on this page,
        so it always fell through to a literal 'USD'.
        """
        for currency in ('GBP', 'EUR'):
            with self.subTest(currency=currency):
                UserProfile.objects.filter(user=self.alice).update(currency=currency)

                page = self.client.get(reverse('send_payment'))

                self.assertContains(page, f'data-currency="{currency}"')
                self.assertContains(page, f'0.00 {currency}')
                # The lookup that produced the bug is gone.
                self.assertNotContains(page, 'currSel')

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse('send_payment'))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_admins_are_redirected_away(self):
        self.client.force_login(make_member('boss', balance='0.00', is_admin=True))
        response = self.client.get(reverse('send_payment'))

        self.assertRedirects(response, reverse('admin_dashboard'))


class TemplateHygieneTests(LocalRatesMixin, TestCase):
    """No page may leak raw template syntax to the browser.

    Django's `{# ... #}` comment only works on a single line. Spread one over
    several lines and it is not a comment at all — it renders as visible text,
    which is how a note about output escaping ended up displayed on the
    notifications page.
    """

    PAGES = ['dashboard', 'send_payment', 'request_payment',
             'transactions', 'notifications']

    def setUp(self):
        super().setUp()
        self.user = make_member('alice')
        Notification.objects.create(user=self.user, message='A test notification')
        self.client.force_login(self.user)

    MARKERS = ('{#', '#}', '{%', '%}', '{{', '}}')

    def assert_clean(self, name, body):
        for marker in self.MARKERS:
            self.assertNotIn(
                marker, body, f'{name} leaked the literal {marker} to the browser'
            )

    def test_no_unrendered_template_syntax(self):
        for name in self.PAGES:
            with self.subTest(page=name):
                self.assert_clean(name, self.client.get(reverse(name)).content.decode())

    def test_cdn_files_are_pinned_by_hash(self):
        """A tampered CDN file must not run on a page that can move money."""
        found = 0
        for template in (settings.BASE_DIR / 'templates').rglob('*.html'):
            for tag in re.findall(r'<(?:script|link)[^>]*https://[^>]*>', template.read_text('utf-8')):
                # Google serves different CSS to each browser, so it has no fixed hash.
                if 'fonts.googleapis.com' in tag:
                    continue
                found += 1
                with self.subTest(tag):
                    self.assertRegex(tag, r'integrity="sha(256|384|512)-')
                    self.assertIn('crossorigin="anonymous"', tag)
        self.assertEqual(found, 6)

    def test_signed_out_pages_are_clean_too(self):
        self.client.logout()
        for name in ('login', 'register'):
            with self.subTest(page=name):
                self.assert_clean(name, self.client.get(reverse(name)).content.decode())

    def test_the_product_name_is_spelled_consistently(self):
        """'Bansking System' was shipped on ten pages, including both titles."""
        pages = [(n, True) for n in self.PAGES] + [('login', False), ('register', False)]

        for name, needs_login in pages:
            with self.subTest(page=name):
                if needs_login:
                    self.client.force_login(self.user)
                else:
                    self.client.logout()

                body = self.client.get(reverse(name)).content.decode()

                self.assertNotIn('Bansking', body)
                self.assertIn('Banking System', body)


class NotificationEscapingTests(LocalRatesMixin, TestCase):

    def test_a_users_name_cannot_inject_script_into_someone_elses_page(self):
        """Regression: notifications were rendered with |safe.

        Names are user-supplied and end up inside notification text, so any
        account could store script in a recipient's notifications page.
        """
        payload = '<script>alert(1)</script>'
        attacker = make_member('mallory', first_name=payload)
        victim = make_member('victim')

        self.client.force_login(attacker)
        self.client.post(
            reverse('send_payment'), {'receiver_email': 'victim@example.com', 'amount': '1.00'}
        )

        self.client.force_login(victim)
        response = self.client.get(reverse('notifications'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, payload)
        self.assertContains(response, '&lt;script&gt;')


class PaymentRequestTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.alice = make_member('alice')   # requester
        self.bob = make_member('bob')       # requestee / payer
        self.request = PaymentRequest.objects.create(
            requester=self.alice,
            requestee=self.bob,
            amount=Decimal('100.00'),
            currency='GBP',
        )
        self.client.force_login(self.bob)

    def url(self):
        return reverse('handle_request', args=[self.request.pk])

    def balances(self):
        return (
            UserProfile.objects.get(user=self.alice).balance,
            UserProfile.objects.get(user=self.bob).balance,
        )

    def test_accepting_settles_the_request(self):
        response = self.client.post(self.url(), {'action': 'accept'})

        self.assertRedirects(response, reverse('transactions'))
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'ACCEPTED')
        self.assertEqual(self.balances(), (Decimal('600.00'), Decimal('400.00')))
        self.assertEqual(Transaction.objects.count(), 1)

    def test_accepting_converts_into_the_payers_currency(self):
        UserProfile.objects.filter(user=self.alice).update(currency='USD')
        PaymentRequest.objects.filter(pk=self.request.pk).update(
            currency='USD', amount=Decimal('127.00')
        )

        self.client.post(self.url(), {'action': 'accept'})

        # Bob pays 100 GBP so that Alice receives the 127 USD she asked for.
        self.assertEqual(self.balances(), (Decimal('627.00'), Decimal('400.00')))

    def test_the_payer_sees_the_cost_in_their_own_currency(self):
        PaymentRequest.objects.filter(pk=self.request.pk).update(currency='USD')

        response = self.client.get(reverse('transactions'))

        self.assertContains(response, '100.00 USD')
        self.assertContains(response, 'You pay about 78.75 GBP')

        self.client.post(self.url(), {'action': 'accept'})
        self.assertEqual(self.balances()[1], Decimal('421.25'))

    def test_cannot_accept_for_a_requester_who_could_not_use_the_money(self):
        for model, pk, change in (
            (User, {'pk': self.alice.pk}, {'is_active': False}),
            (UserProfile, {'user': self.alice}, {'is_admin': True}),
        ):
            with self.subTest(change):
                User.objects.filter(pk=self.alice.pk).update(is_active=True)
                model.objects.filter(**pk).update(**change)

                response = self.client.post(self.url(), {'action': 'accept'}, follow=True)

                self.assertContains(response, 'can no longer receive payments')
                self.assertEqual(self.balances(), (Decimal('500.00'), Decimal('500.00')))

    def test_rejecting_moves_no_money(self):
        response = self.client.post(self.url(), {'action': 'reject'})

        self.assertRedirects(response, reverse('transactions'))
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'REJECTED')
        self.assertEqual(self.balances(), (Decimal('500.00'), Decimal('500.00')))
        self.assertFalse(Transaction.objects.exists())
        self.assertTrue(Notification.objects.filter(user=self.alice).exists())

    def test_a_second_accept_cannot_pay_twice(self):
        self.client.post(self.url(), {'action': 'accept'})
        response = self.client.post(self.url(), {'action': 'accept'})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.balances(), (Decimal('600.00'), Decimal('400.00')))
        self.assertEqual(Transaction.objects.count(), 1)

    def test_accepting_without_the_funds_leaves_it_pending(self):
        UserProfile.objects.filter(user=self.bob).update(balance=Decimal('10.00'))

        response = self.client.post(self.url(), {'action': 'accept'}, follow=True)

        self.assertContains(response, 'Insufficient funds')
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'PENDING')
        self.assertEqual(self.balances(), (Decimal('500.00'), Decimal('10.00')))
        self.assertFalse(Transaction.objects.exists())

    def test_get_is_not_allowed(self):
        """Money must not move on a request that a link could trigger."""
        self.assertEqual(self.client.get(self.url()).status_code, 405)

    def test_another_user_cannot_settle_the_request(self):
        self.client.force_login(make_member('charlie'))

        response = self.client.post(self.url(), {'action': 'accept'})

        self.assertEqual(response.status_code, 404)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'PENDING')

    def test_unknown_action_does_nothing(self):
        response = self.client.post(self.url(), {'action': 'sideways'})

        self.assertRedirects(response, reverse('transactions'))
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'PENDING')
        self.assertEqual(self.balances(), (Decimal('500.00'), Decimal('500.00')))

    def test_cannot_request_money_from_yourself(self):
        self.client.force_login(self.alice)
        response = self.client.post(
            reverse('request_payment'),
            {'requestee_email': 'alice@example.com', 'amount': '5.00'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(PaymentRequest.objects.count(), 1)  # only the one from setUp


class PaginationTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.alice = make_member('alice')
        self.bob = make_member('bob')
        self.boss = make_member('boss', is_admin=True)

    def pay(self, sender, receiver, times):
        Transaction.objects.bulk_create(
            Transaction(sender=sender, receiver=receiver, amount=n + 1, converted_amount=n + 1,
                        sender_currency='GBP', receiver_currency='GBP')
            for n in range(times)
        )

    def test_each_list_on_the_transactions_page_has_its_own_pages(self):
        self.pay(self.alice, self.bob, 30)
        self.pay(self.bob, self.alice, 30)
        self.client.force_login(self.alice)
        url = reverse('transactions')

        first = self.client.get(url)
        self.assertContains(first, '?sent=2#sent')
        self.assertContains(first, '?received=2#received')
        self.assertContains(first, '>30</span>', count=2)  # totals, not page sizes

        second = self.client.get(url, {'sent': 2})
        self.assertEqual(len(second.context['sent']), 5)
        self.assertEqual(len(second.context['received']), 25)
        shown = {t.pk for t in first.context['sent']} | {t.pk for t in second.context['sent']}
        self.assertEqual(len(shown), 30)

    def test_short_lists_have_no_page_links(self):
        self.pay(self.alice, self.bob, 25)
        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get(reverse('transactions')), 'class="pagination')

    def test_a_bad_page_number_still_shows_a_page(self):
        self.pay(self.alice, self.bob, 30)
        self.client.force_login(self.alice)
        for bad in ('abc', '999', '-1'):
            with self.subTest(bad):
                response = self.client.get(reverse('transactions'), {'sent': bad})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['sent'])

    def test_notifications_count_unread_ones_on_other_pages(self):
        Notification.objects.bulk_create(
            Notification(user=self.alice, message=f'Note {n}') for n in range(30)
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse('notifications'))

        self.assertEqual(len(response.context['notifications']), 25)
        self.assertContains(response, 'var unread = 30;')

    def test_admin_lists_are_paged_and_show_the_full_total(self):
        self.pay(self.alice, self.bob, 30)
        users = User.objects.bulk_create(
            User(username=f'u{n}', email=f'u{n}@example.com') for n in range(30)
        )
        UserProfile.objects.bulk_create(UserProfile(user=u) for u in users)
        self.client.force_login(self.boss)

        for url, key, total in (
            ('admin_transactions', 'transactions', '30 transaction(s) total'),
            ('admin_users', 'users', '33 user(s) registered'),
            ('admin_dashboard', 'users', '>32</h4>'),
        ):
            with self.subTest(url):
                response = self.client.get(reverse(url))
                self.assertEqual(len(response.context[key]), 25)
                self.assertContains(response, total)
                self.assertContains(response, f'?{key}=2#{key}')


class NotificationReadStateTests(LocalRatesMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.alice = make_member('alice')
        self.bob = make_member('bob')
        self.note = Notification.objects.create(user=self.bob, message='For Bob only')
        self.client.force_login(self.bob)

    def test_marks_a_notification_as_read(self):
        response = self.client.post(
            reverse('mark_notification_read', args=[self.note.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'success')
        self.note.refresh_from_db()
        self.assertTrue(self.note.is_read)

    def test_cannot_mark_another_users_notification(self):
        self.client.force_login(self.alice)

        response = self.client.post(
            reverse('mark_notification_read', args=[self.note.pk])
        )

        self.assertEqual(response.status_code, 404)
        self.note.refresh_from_db()
        self.assertFalse(self.note.is_read)

    def test_get_is_not_allowed(self):
        response = self.client.get(reverse('mark_notification_read', args=[self.note.pk]))
        self.assertEqual(response.status_code, 405)

    def test_marks_all_as_read_for_the_current_user_only(self):
        alice_note = Notification.objects.create(user=self.alice, message='For Alice')

        response = self.client.post(reverse('mark_all_notifications_read'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['updated_count'], 1)
        self.note.refresh_from_db()
        alice_note.refresh_from_db()
        self.assertTrue(self.note.is_read)
        self.assertFalse(alice_note.is_read)

    def test_marking_all_when_none_are_unread(self):
        Notification.objects.all().update(is_read=True)

        response = self.client.post(reverse('mark_all_notifications_read'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['updated_count'], 0)


class NotificationCountTests(LocalRatesMixin, TestCase):
    """The endpoint base.html polls for the sidebar badge.

    It was referenced only from the template's JavaScript, with no route and
    no test, so every signed-in user generated a 404 every thirty seconds and
    the badge silently never updated.
    """

    def setUp(self):
        super().setUp()
        self.bob = make_member('bob')
        self.alice = make_member('alice')
        self.client.force_login(self.bob)

    def test_the_polled_url_exists_and_returns_the_unread_count(self):
        Notification.objects.create(user=self.bob, message='One')
        Notification.objects.create(user=self.bob, message='Two')

        response = self.client.get(reverse('notification_count'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['unread'], 2)

    def test_counts_only_the_current_user(self):
        Notification.objects.create(user=self.alice, message='Not yours')

        self.assertEqual(self.client.get(reverse('notification_count')).json()['unread'], 0)

    def test_read_notifications_are_excluded(self):
        Notification.objects.create(user=self.bob, message='Seen', is_read=True)

        self.assertEqual(self.client.get(reverse('notification_count')).json()['unread'], 0)

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse('notification_count'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_base_template_polls_the_real_route(self):
        """The bug was a hand-written path that did not match any route.

        Asserting the rendered page contains the URL the URLconf resolves to
        is what makes a future rename fail here rather than in production.
        """
        body = self.client.get(reverse('dashboard')).content.decode()
        self.assertIn(reverse('notification_count'), body)


class AdminAccessTests(LocalRatesMixin, TestCase):

    ADMIN_VIEWS = ['admin_dashboard', 'admin_transactions', 'admin_users']

    def setUp(self):
        super().setUp()
        self.member = make_member('member')
        self.admin = make_member('boss', balance='0.00', is_admin=True)

    def test_members_are_turned_away(self):
        self.client.force_login(self.member)
        for name in self.ADMIN_VIEWS:
            with self.subTest(view=name):
                self.assertRedirects(self.client.get(reverse(name)), reverse('dashboard'))

    def test_anonymous_visitors_are_sent_to_login(self):
        for name in self.ADMIN_VIEWS:
            with self.subTest(view=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse('login'), response['Location'])

    def test_admins_get_through(self):
        self.client.force_login(self.admin)
        for name in self.ADMIN_VIEWS:
            with self.subTest(view=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
