#!/bin/sh
# Brings up the ephemeral production-like stack (see compose.yml). Secrets and certificates are
# generated on the fly into .run/ (ignored by git). Needs the images sos-animales:e2e and
# sos-animales-proxy:e2e (make e2e-prodlike builds them).
set -eu
cd "$(dirname "$0")"
ROOT=$(cd ../.. && pwd)
RUN=.run
rm -rf "$RUN"; mkdir -p "$RUN/certs"

rand() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

# One self-signed certificate for the three public names; it is also the CA the app trusts for Turnstile.
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout "$RUN/certs/key.pem" -out "$RUN/certs/cert.pem" \
  -subj "/CN=sos.e2e.test" \
  -addext "subjectAltName=DNS:sos.e2e.test,DNS:media.sos.e2e.test,DNS:challenges.cloudflare.com" >/dev/null 2>&1
cp "$RUN/certs/cert.pem" "$RUN/certs/ca.pem"
chmod 644 "$RUN"/certs/*

PGPW=$(rand); VKPW=$(rand); S3K=$(rand | cut -c1-20); S3S=$(rand)
ADMIN_HASH=$("$ROOT/.venv/bin/python" -c "import bcrypt;print(bcrypt.hashpw(b'e2e-admin-password', bcrypt.gensalt(4)).decode())")
cat > "$RUN/compose.env" <<EOT
POSTGRES_PASSWORD=$PGPW
VALKEY_PASSWORD=$VKPW
S3_ACCESS_KEY=$S3K
S3_SECRET_KEY=$S3S
EOT
cat > "$RUN/web.env" <<EOT
APP_ENV=production
RUN_MIGRATIONS=false
RUN_SEED=false
DATABASE_URL=postgresql+asyncpg://user:$PGPW@db:5432/sos_animales
VALKEY_URL=redis://:$VKPW@valkey:6379/0
SECRET_KEY=$(rand)
JWT_SECRET=$(rand)
ADMIN_PASSWORD_HASH='$ADMIN_HASH'
ADMIN_EMAIL=admin@sos-e2e.com
BASE_URL=https://sos.e2e.test
FROM_EMAIL=noreply@sos-e2e.com
NOMINATIM_CONTACT=info@sos-e2e.com
COMMUNITY_VOTE_THRESHOLD=3
EMAIL_PROVIDER=smtp
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_USER=e2e
SMTP_PASSWORD=e2e
TURNSTILE_SITE_KEY=0x4AAAAAAAprodlikeSite
TURNSTILE_SECRET_KEY=0x4AAAAAAAprodlikeSecret
R2_ENDPOINT=http://s3:9000
R2_ACCESS_KEY_ID=$S3K
R2_SECRET_ACCESS_KEY=$S3S
R2_BUCKET_NAME=sos-media
R2_PUBLIC_URL=https://media.sos.e2e.test
MEDIA_PUBLIC_ORIGIN=https://media.sos.e2e.test
METRICS_PORT=0
EOT
# What the Playwright helpers need to reach the containers
cat > "$RUN/test.env" <<EOT
E2E_PRODLIKE=1
E2E_VALKEY_PASSWORD=$VKPW
EOT

C="docker compose --env-file $RUN/compose.env -f compose.yml"
$C up -d --wait db valkey s3 mailpit
sleep 4
# public-read bucket, as the R2 public domain is
$C run --rm --no-deps -T --entrypoint python web - <<'EOT'
import json, os, boto3
from botocore.config import Config
c = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], config=Config(signature_version="s3v4"), region_name="us-east-1")
c.create_bucket(Bucket="sos-media")
c.put_bucket_policy(Bucket="sos-media", Policy=json.dumps({"Version": "2012-10-17", "Statement": [
    {"Effect": "Allow", "Principal": "*", "Action": ["s3:GetObject"], "Resource": ["arn:aws:s3:::sos-media/*"]}]}))
print("bucket ready")
EOT
# migrate + seed as their own step, like the production deployment
$C run --rm --no-deps -T --entrypoint sh web -c "alembic upgrade head && python -m seed"
$C up -d --wait turnstile web proxy front
echo "prod-like stack is up: https://sos.e2e.test (resolved to 127.0.0.1 by the browser)"
