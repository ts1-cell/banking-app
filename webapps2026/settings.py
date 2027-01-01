import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env if one exists. Real environment variables take precedence, so this
# is harmless in production. Copy .env.example to .env for local development —
# it saves prefixing every manage.py command with DJANGO_DEBUG=True, which is
# shell-specific and a common first stumble on Windows.
load_dotenv(BASE_DIR / '.env')


def _env_flag(name, default):
    """Read a boolean from the environment ('1', 'true', 'yes' are all true)."""
    return os.environ.get(name, str(default)).strip().lower() in {'1', 'true', 'yes', 'on'}


# Debug is off unless explicitly enabled, so that an accidental deployment of
# this repository does not serve tracebacks and settings to the internet.
DEBUG = _env_flag('DJANGO_DEBUG', False)

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError(
            'DJANGO_SECRET_KEY must be set when DEBUG is off.\n'
            'For local development, copy .env.example to .env — that sets '
            'DJANGO_DEBUG=True for you.\n'
            'For a real deployment, generate a key with:\n'
            '  python -c "from django.core.management.utils import get_random_secret_key; '
            'print(get_random_secret_key())"'
        )
    # Development only. This value is public, so it must never reach production
    # — the branch above is what stops it.
    SECRET_KEY = 'django-insecure-local-dev-only'

# Comma-separated list, e.g. DJANGO_ALLOWED_HOSTS="example.com,www.example.com".
# Render sets RENDER_EXTERNAL_HOSTNAME automatically, so add that if present.
allowed_hosts_str = os.environ.get('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1,[::1]')
ALLOWED_HOSTS = [host.strip() for host in allowed_hosts_str.split(',') if host.strip()]
if render_host := os.environ.get('RENDER_EXTERNAL_HOSTNAME'):
    ALLOWED_HOSTS.append(render_host)

# django.contrib.admin is deliberately absent. This project ships its own
# administration screens under /webapps2026/admin/, so enabling Django's would
# add a second, unused authentication endpoint and nothing else.
INSTALLED_APPS = [
    'django.contrib.contenttypes',
    'django.contrib.auth',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'crispy_forms',
    'crispy_bootstrap5',
    'django_extensions',
    'register',
    'payapp',
    'conversionservice',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'webapps2026.middleware.sliding_session',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'webapps2026.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'webapps2026.wsgi.application'

DATABASES = {
    'default': dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'webapps.db'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# Accepts a username or an email address. Subclasses ModelBackend, so it
# remains the only backend needed — including for the Django admin site.
AUTHENTICATION_BACKENDS = ['register.backends.UsernameOrEmailBackend']

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/webapps2026/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

# WhiteNoise serves static files in production, so there is no separate web
# server to configure — see MIDDLEWARE above.
#
# The manifest backend additionally renames each file to include a hash of its
# contents, which is what makes a far-future cache header safe. It is opt-in
# because it requires a manifest built by `collectstatic`, and {% static %}
# raises without one — that would fail the test suite and CI, neither of which
# collects static files. The deploy sets this flag and build.sh does collect.
STORAGES = {
    'staticfiles': {
        'BACKEND': (
            'whitenoise.storage.CompressedManifestStaticFilesStorage'
            if _env_flag('DJANGO_HASH_STATIC_FILES', False)
            else 'whitenoise.storage.CompressedStaticFilesStorage'
        ),
    },
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

CRISPY_ALLOWED_TEMPLATE_PACKS = 'bootstrap5'
CRISPY_TEMPLATE_PACK = 'bootstrap5'

LOGIN_URL = '/webapps2026/login/'
LOGIN_REDIRECT_URL = '/webapps2026/dashboard/'
LOGOUT_REDIRECT_URL = '/webapps2026/login/'

# ── Security ─────────────────────────────────────────────────────────────────

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'

# Render terminates TLS upstream, so Django sees plain HTTP requests. Tell Django
# to trust the X-Forwarded-Proto header it sets.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Set to False only if you are deliberately serving over plain HTTP, e.g. with
# `manage.py runserver` instead of run_https.sh. Secure cookies are not sent
# over HTTP, so leaving this True on an HTTP server silently breaks login.
USE_HTTPS = _env_flag('DJANGO_USE_HTTPS', True)

SESSION_COOKIE_SECURE = USE_HTTPS
CSRF_COOKIE_SECURE = USE_HTTPS
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

# Django's default is two weeks, which is a long time for a signed-in session
# that can move money — on a shared or lost machine it is two weeks of access.
# Twelve hours covers a working day without a re-login mid-task.
#
# webapps2026.middleware.sliding_session makes this an idle timeout rather than
# an absolute one: the cookie's expiry is pushed forward on each request, so an
# active session is not cut off at the twelve-hour mark.
SESSION_COOKIE_AGE = 12 * 60 * 60

# Where the sign-in throttle reads the visitor's address. On Render, REMOTE_ADDR
# is the proxy, and Cloudflare sets this header itself, so a visitor cannot forge
# it as they can X-Forwarded-For. Elsewhere anyone could send it, so it is ignored.
CLIENT_IP_HEADER = (
    'HTTP_CF_CONNECTING_IP' if os.environ.get('RENDER_EXTERNAL_HOSTNAME') else 'REMOTE_ADDR'
)

# Holds the failed sign-in counts (see register.forms.LoginForm). The default
# limit of 300 entries would let an attacker evict a count with junk usernames.
# shortcut: counts are per process and lost on restart, use a shared cache such
# as Redis when running more than one worker.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'OPTIONS': {'MAX_ENTRIES': 100_000},
    }
}

# runserver_plus terminates TLS itself, so redirecting would loop in development.
SECURE_SSL_REDIRECT = USE_HTTPS and not DEBUG

# HSTS is only asserted outside development. Sending a one-year preload header
# from localhost pins the developer's browser to HTTPS on localhost for every
# other project too.
if not DEBUG:
    SECURE_HSTS_SECONDS = 31536000  # 1 year
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Self-signed certificate paths (used by run_https.sh / runserver_plus).
SSL_CERTIFICATE = BASE_DIR / 'certs' / 'cert.pem'
SSL_PRIVATE_KEY = BASE_DIR / 'certs' / 'key.pem'

# ── Conversion service ───────────────────────────────────────────────────────

# The conversion service is part of this same project but is consumed over HTTP
# to keep the service boundary explicit. Override the URL if you run the server
# on a different host or port, or split the service out.
#
# On Render, use the external URL so the app can call itself. RENDER_EXTERNAL_URL
# is set automatically and includes https://.
CONVERSION_SERVICE_URL = os.environ.get(
    'DJANGO_CONVERSION_SERVICE_URL',
    os.environ.get('RENDER_EXTERNAL_URL', 'https://localhost:8000') + '/webapps2026/conversion'
)
CONVERSION_SERVICE_TIMEOUT = float(os.environ.get('DJANGO_CONVERSION_TIMEOUT', '3'))

# Off only in development, where the server uses a self-signed certificate. The
# response sets how much money moves, so elsewhere it must come from a verified
# host; if verification fails, the client logs it and uses the local rates.
CONVERSION_SERVICE_VERIFY_TLS = _env_flag('DJANGO_CONVERSION_VERIFY_TLS', not DEBUG)

#: Amount credited to a new member account, converted into their currency.
INITIAL_BALANCE_GBP = os.environ.get('DJANGO_INITIAL_BALANCE_GBP', '500.00')

# ── Logging ──────────────────────────────────────────────────────────────────

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {'format': '{levelname} {name}: {message}', 'style': '{'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'simple'},
    },
    'root': {'handlers': ['console'], 'level': 'INFO'},
    'loggers': {
        # Warns when a payment falls back to local rates because the REST
        # service could not be reached.
        'conversionservice': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'payapp': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
    },
}
