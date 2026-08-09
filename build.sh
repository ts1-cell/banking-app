#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt

python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Create the first admin, if credentials are supplied. This runs on every deploy,
# so --skip-if-exists keeps a redeploy from failing on the account it made last
# time. Any other failure — a weak password, say — still stops the build rather
# than leaving a deploy that looks healthy but has no admin account.
if [ -n "$DJANGO_ADMIN_USERNAME" ] && [ -n "$DJANGO_ADMIN_EMAIL" ] && [ -n "$DJANGO_ADMIN_PASSWORD" ]; then
    python manage.py create_admin \
        --username "$DJANGO_ADMIN_USERNAME" \
        --email "$DJANGO_ADMIN_EMAIL" \
        --noinput \
        --skip-if-exists
fi
