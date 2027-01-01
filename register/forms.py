import hashlib

from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError


class BaseAccountForm(forms.Form):
    """Fields and validation shared by the member and admin sign-up forms.

    Both forms create accounts with `User.objects.create_user()`, which does not
    apply AUTH_PASSWORD_VALIDATORS — Django only runs those from its own
    UserCreationForm. Password strength is therefore enforced here, otherwise
    the validators configured in settings would have no effect at all.
    """

    username = forms.CharField(max_length=150)
    first_name = forms.CharField(max_length=50)
    last_name = forms.CharField(max_length=50)
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput)
    password_confirm = forms.CharField(
        widget=forms.PasswordInput, label='Confirm password'
    )

    def clean_username(self):
        username = self.cleaned_data['username']
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('Username already taken.')
        # Sign-in accepts a username *or* an email address, so the two share
        # one namespace. Registering the username 'victim@example.com' would
        # otherwise make that address match two accounts, and the backend
        # refuses to guess between them — locking the real owner out of
        # email sign-in entirely. See register.backends.
        if User.objects.filter(email__iexact=username).exists():
            raise forms.ValidationError(
                'That username is already in use as an email address on another '
                'account. Please choose a different one.'
            )
        return username

    def clean_email(self):
        # Compared case-insensitively and enforced on every sign-up path:
        # Django does not make User.email unique, but the payment views look
        # recipients up by email, so a duplicate would make them ambiguous.
        email = self.cleaned_data['email']
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email already exists.')
        # The other half of the shared namespace described in clean_username:
        # an email matching somebody's username is just as ambiguous.
        if User.objects.filter(username__iexact=email).exists():
            raise forms.ValidationError(
                'That email address is already in use as a username on another '
                'account. Please use a different address.'
            )
        return email

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm = cleaned_data.get('password_confirm')

        if password and confirm and password != confirm:
            self.add_error('password_confirm', 'Passwords do not match.')
            return cleaned_data

        if password:
            # Pass an unsaved User so UserAttributeSimilarityValidator can
            # compare the password against the name/email being registered.
            candidate = User(
                username=cleaned_data.get('username') or '',
                first_name=cleaned_data.get('first_name') or '',
                last_name=cleaned_data.get('last_name') or '',
                email=cleaned_data.get('email') or '',
            )
            try:
                validate_password(password, user=candidate)
            except DjangoValidationError as exc:
                self.add_error('password', exc)

        return cleaned_data


class UserRegistrationForm(BaseAccountForm):

    CURRENCY_CHOICES = [
        ('GBP', 'GB Pounds (£)'),
        ('USD', 'US Dollars ($)'),
        ('EUR', 'Euros (€)'),
    ]

    currency = forms.ChoiceField(choices=CURRENCY_CHOICES)


class AdminRegistrationForm(BaseAccountForm):
    """Admin accounts hold no balance, so there is no currency to choose."""


class LoginForm(AuthenticationForm):
    """Sign in with either a username or an email address.

    See register.backends.UsernameOrEmailBackend — the field is relabelled here
    so the form matches what the backend actually accepts.
    """

    MAX_FAILURES = 5
    LOCKOUT_SECONDS = 15 * 60

    username = forms.CharField(label='Username or email')

    error_messages = {
        **AuthenticationForm.error_messages,
        # The previous wording said the username and email were case-sensitive
        # "apart from the username itself", which told people the opposite of
        # what the backend does — it matches both with __iexact, and
        # SignInIdentifierTests asserts exactly that. Only the password is
        # case-sensitive, so that is all this claims.
        'invalid_login': (
            'No account matches that username or email and password. '
            'Your password is case-sensitive; your username and email are not.'
        ),
        'too_many_failures': (
            'Too many failed sign-in attempts. Please try again in 15 minutes.'
        ),
    }

    def clean(self):
        username = self.cleaned_data.get('username')
        if not username or not self.cleaned_data.get('password'):
            return super().clean()

        # Keyed on the address too, so that a stranger cannot lock the real
        # owner out. Hashed because usernames are not safe cache keys.
        meta = self.request.META
        address = meta.get(settings.CLIENT_IP_HEADER) or meta['REMOTE_ADDR']
        identity = f'{address} {username.casefold()}'
        key = 'login-failures-' + hashlib.sha256(identity.encode()).hexdigest()

        # Counted before the password is checked, so parallel guesses cannot
        # all slip in under the limit.
        cache.add(key, 0, self.LOCKOUT_SECONDS)
        if cache.incr(key) > self.MAX_FAILURES:
            raise forms.ValidationError(
                self.error_messages['too_many_failures'], code='too_many_failures'
            )
        cleaned_data = super().clean()
        cache.delete(key)
        return cleaned_data
