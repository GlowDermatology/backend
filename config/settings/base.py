import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from django.core.exceptions import ImproperlyConfigured

from config.env import MISSING, Network, env_bool, env_int, env_json, env_list, env_networks, env_str
from config.settings.ops_admin import UNFOLD as UNFOLD
from glowderma.core.enums import enum_name_overrides
from glowderma.core.throttling import validate_throttle_rates

BASE_DIR = Path(__file__).resolve().parents[2]
INSTALLED_APPS = [
    # Unfold's templates override the admin's, so it comes first; the basic config leaves ``admin.site`` to
    # ``OpsAdminConfig.default_site`` (the ops console, glowderma.core.admin_site).
    "unfold.apps.BasicAppConfig",
    "unfold.contrib.filters",
    "glowderma.core.admin_apps.OpsAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    # TOTP second factor of the ops console (devices only; the login flow lives in glowderma.accounts).
    "django_otp",
    "glowderma.core.otp_apps.OtpTotpConfig",  # django_otp.plugins.otp_totp with an Uzbek name
    # One-time recovery codes (stored as keyed hashes, glowderma.accounts.console.recovery).
    "glowderma.core.otp_apps.OtpStaticConfig",  # django_otp.plugins.otp_static with an Uzbek name
    "rest_framework",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    # Layer order (AGENTS.md "Architecture rules"); migrations depend across apps in this order.
    "glowderma.core",
    "glowderma.integrations",
    "glowderma.accounts",
    "glowderma.site_config",
    "glowderma.catalog",
    "glowderma.professionals",
    "glowderma.loyalty",
    "glowderma.payments",
    "glowderma.delivery",
    "glowderma.commerce",
    "glowderma.appointments",
    "glowderma.assistant",
    "glowderma.notifications",
    "glowderma.customers",
    "glowderma.analytics",
    "glowderma.reporting",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "glowderma.core.middleware.RequestIdMiddleware",
    "glowderma.core.clientip.ClientIPMiddleware",
    "glowderma.core.network.AdminNetworkMiddleware",
    # The ops console's language (English, Russian or Uzbek) for /django-admin/ requests only; everything
    # else keeps LANGUAGE_CODE (glowderma.core.console_i18n).
    "glowderma.core.console_i18n.ConsoleLocaleMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # ``request.user.is_verified()``: the console's second factor (glowderma.core.admin_site).
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # The console session's idle and absolute limits (after messages: it leaves a notice on the login page).
    "glowderma.accounts.console.middleware.ConsoleSessionMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
AUTH_USER_MODEL = "accounts.StaffUser"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
TIME_ZONE = "Asia/Tashkent"
CELERY_TIMEZONE = TIME_ZONE
USE_TZ = True
# The language of everything but the ops console: API messages, exports, audit texts, the OpenAPI schema.
LANGUAGE_CODE = "uz"
# The ops console's languages (glowderma.core.console_i18n); Uzbek is the source language of its texts.
LANGUAGES = [("en", "English"), ("ru", "Русский"), ("uz", "O‘zbekcha")]
# The project's own catalogs come first (compiled with ``manage.py compile_locale``, the .mo is committed):
# ``uz`` and ``ru`` translate the English strings of Unfold and the Django admin, ``en`` and ``ru`` translate
# the console's own Uzbek texts.
LOCALE_PATHS = [BASE_DIR / "locale"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
# Unfold's login template posts no ``next`` field: a direct visit of /django-admin/login/ lands on the console
# index instead of Django's /accounts/profile/ default (the admin is the only session login of the project).
LOGIN_REDIRECT_URL = "/django-admin/"
# The ops console's environment badge (glowderma.core.admin_site); production sets PRODUCTION or STAGING.
OPS_ENVIRONMENT_LABEL = "LOCAL"
# The language the console opens in for a browser that has not chosen one with the switcher (en | ru | uz).
OPS_DEFAULT_LANGUAGE = env_str("OPS_DEFAULT_LANGUAGE", "en").strip().lower()
if OPS_DEFAULT_LANGUAGE not in {code for code, _name in LANGUAGES}:
    raise ImproperlyConfigured("OPS_DEFAULT_LANGUAGE must be one of en, ru, uz")
# --- Ops console access (glowderma.accounts.console, glowderma.core.network; docs/ops/deploy.md) ---
# Every console login needs a TOTP second factor (django-otp; recovery codes from otp_static). Production
# refuses false; tests switch it off only with override_settings.
OPS_REQUIRE_2FA = env_bool("OPS_REQUIRE_2FA", True)
# A console session ends after this long without a request (idle) and this long after its login (absolute).
OPS_SESSION_IDLE_SECONDS = env_int("OPS_SESSION_IDLE_SECONDS", 1800)
OPS_SESSION_ABSOLUTE_SECONDS = env_int("OPS_SESSION_ABSOLUTE_SECONDS", 12 * 60 * 60)
if not 300 <= OPS_SESSION_ABSOLUTE_SECONDS <= 24 * 60 * 60:
    raise ImproperlyConfigured("OPS_SESSION_ABSOLUTE_SECONDS must be between 300 and 86400")
if not 60 <= OPS_SESSION_IDLE_SECONDS <= OPS_SESSION_ABSOLUTE_SECONDS:
    raise ImproperlyConfigured("OPS_SESSION_IDLE_SECONDS must be between 60 and OPS_SESSION_ABSOLUTE_SECONDS")
# A staff member without a TOTP device may enrol one only inside a window a manager or the operator opened
# (``ops_access grant`` / ``reset-2fa``, the console's "2FA ni qayta o‘rnatish"): this many seconds; the first
# successful enrolment closes it (glowderma.accounts.console.access).
OPS_ENROL_WINDOW_SECONDS = env_int("OPS_ENROL_WINDOW_SECONDS", 24 * 60 * 60)
if not 600 <= OPS_ENROL_WINDOW_SECONDS <= 7 * 24 * 60 * 60:
    raise ImproperlyConfigured("OPS_ENROL_WINDOW_SECONDS must be between 600 and 604800")
# Per client address, on top of the per-account lockout ladder: at most this many failed console sign-in
# attempts per window, counted separately for the password step and for the code steps (TOTP, recovery code,
# enrolment); beyond it the address is refused until the window ends
# (glowderma.accounts.security.address_budget).
OPS_IP_FAILURE_LIMIT = env_int("OPS_IP_FAILURE_LIMIT", 20)
OPS_IP_FAILURE_WINDOW_SECONDS = env_int("OPS_IP_FAILURE_WINDOW_SECONDS", 15 * 60)
if not 5 <= OPS_IP_FAILURE_LIMIT <= 1000:
    raise ImproperlyConfigured("OPS_IP_FAILURE_LIMIT must be between 5 and 1000")
if not 60 <= OPS_IP_FAILURE_WINDOW_SECONDS <= 24 * 60 * 60:
    raise ImproperlyConfigured("OPS_IP_FAILURE_WINDOW_SECONDS must be between 60 and 86400")
# Browsers allowed to reach /django-admin/ (their address as the trusted edge forwards it, TRUSTED_PROXIES).
# Local/test settings allow every address; production requires the list when the console is enabled.
OPS_ADMIN_ALLOWED_NETS: tuple[Network, ...] = ()
# The console's own host (production: ALLOWED_HOSTS and the CSRF trusted origin). When set, the console
# answers only on it (glowderma.core.network: any other Host gets an empty 404); unset locally: any host.
OPS_DOMAIN = env_str("OPS_DOMAIN", "").strip().lower()
# django-otp: the issuer shown in authenticator apps; the code steps are rate limited by LoginGuard (scope
# django_admin_otp, the same ladder as the password step), so django-otp's own per-device delay is off.
OTP_TOTP_ISSUER = "Glow Derma Ops"
OTP_TOTP_THROTTLE_FACTOR = 0
OTP_STATIC_THROTTLE_FACTOR = 0
# Sessions exist only for the console (every API authenticates with tokens): host-only cookies (no
# SESSION_COOKIE_DOMAIN), never sent on a cross-site request, at most the absolute lifetime.
SESSION_COOKIE_AGE = OPS_SESSION_ABSOLUTE_SECONDS
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"
# A refused CSRF check (a reloaded form, an expired page) answers 403 with a console-styled Uzbek page instead
# of Django's English one.
CSRF_FAILURE_VIEW = "glowderma.accounts.console.views.csrf_failure"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ["email", "full_name"]},
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
JWT_ISSUER = "glowderma"
STAFF_ACCESS_TTL = 900
STAFF_REFRESH_TTL = 43200
# Staff invite / password links (feat/admin-ux, admin contract §2.1): the admin panel's base URL (the link is
# {ADMIN_PANEL_URL}/set-password?token=…; empty = e-mail links are not offered; production requires https) and
# how long a link stays valid (STAFF_INVITE_TTL_HOURS, below with the e-mail settings).
ADMIN_PANEL_URL = env_str("ADMIN_PANEL_URL", "").strip().rstrip("/")
if ADMIN_PANEL_URL:
    _admin_panel = urlsplit(ADMIN_PANEL_URL)
    if _admin_panel.scheme not in {"http", "https"} or not _admin_panel.netloc or _admin_panel.query:
        raise ImproperlyConfigured("ADMIN_PANEL_URL must be an absolute http(s) URL without a query")
# Storefront cache revalidation (core.storefront, integrations.storefront): the website's POST
# /api/revalidate (e.g. https://glowderma.uz/api/revalidate) and its GLOWDERMA_REVALIDATE_SECRET (32+ chars).
# Both empty = no call: the website then refreshes on its cache lifetimes alone. Set both or neither.
STOREFRONT_REVALIDATE_URL = env_str("STOREFRONT_REVALIDATE_URL", "").strip()
STOREFRONT_REVALIDATE_SECRET = env_str("STOREFRONT_REVALIDATE_SECRET", "").strip()
if bool(STOREFRONT_REVALIDATE_URL) != bool(STOREFRONT_REVALIDATE_SECRET):
    raise ImproperlyConfigured(
        "Set both STOREFRONT_REVALIDATE_URL and STOREFRONT_REVALIDATE_SECRET, or neither"
    )
if STOREFRONT_REVALIDATE_URL:
    _storefront = urlsplit(STOREFRONT_REVALIDATE_URL)
    if _storefront.scheme not in {"http", "https"} or not _storefront.netloc or _storefront.query:
        raise ImproperlyConfigured(
            "STOREFRONT_REVALIDATE_URL must be an absolute http(s) URL without a query"
        )
    if len(STOREFRONT_REVALIDATE_SECRET) < 32:  # noqa: PLR2004 - the website refuses a shorter secret
        raise ImproperlyConfigured("STOREFRONT_REVALIDATE_SECRET must be at least 32 characters")
REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "glowderma.core.api.exceptions.envelope_exception_handler",
    "DEFAULT_PAGINATION_CLASS": "glowderma.core.api.pagination.EnvelopePagination",
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["glowderma.core.permissions.DenyAll"],
    "DEFAULT_THROTTLE_CLASSES": [],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # DRF's defaults with the JSON parser swapped for the one that refuses unpaired surrogates.
    "DEFAULT_PARSER_CLASSES": [
        "glowderma.core.api.parsers.JSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "DATETIME_FORMAT": "%Y-%m-%dT%H:%M:%S%:z",
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Glow Derma API",
    "VERSION": "1.0.0",
    "COMPONENT_SPLIT_REQUEST": True,
    "SERVE_INCLUDE_SCHEMA": False,
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "SERVE_AUTHENTICATION": ["glowderma.accounts.authentication.StaffJWTAuthentication"],
    "SERVE_PERMISSIONS": ["glowderma.accounts.permissions.IsActiveStaff"],
}
GIT_SHA = env_str("GIT_SHA", "dev")
# A pinned clock for demo data and browser e2e checks (glowderma.core.timeutils.now). Local/test settings read
# the FAKE_NOW variable; production refuses it.
FAKE_NOW: datetime | None = None
# ``manage.py e2e_console`` (the ops console's browser suite, e2e_admin/): on only under config.settings.e2e.
E2E_CONSOLE_ENABLED = False
TRUSTED_PROXIES: tuple[Network, ...] = ()
# B-W1 session list (customer contract §2.2.10): path of a local GeoIP City .mmdb (MaxMind GeoLite2-City or
# DB-IP City Lite), mounted read-only; empty = no location ("—"). No online lookup service is ever used.
GEOIP_CITY_DB = env_str("GEOIP_CITY_DB", "")
# Celery: at-least-once delivery (acks late, requeue on worker loss), one task in flight per worker
# process, hard limits so a stuck provider call cannot hold a worker forever.
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Worker processes. A setting, not an entrypoint flag, so a value from the Vault-rendered file applies (the
# entrypoint's shell runs before config/secrets.py loads that file).
CELERY_WORKER_CONCURRENCY = env_int("CELERY_CONCURRENCY", 2)
CELERY_TASK_TIME_LIMIT = 600
CELERY_TASK_SOFT_TIME_LIMIT = 540
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_WORKER_HIJACK_ROOT_LOGGER = False  # keep the LOGGING dictConfig below in workers
# Provider adapters: "fake" (in-process stubs) or "live"; per-provider overrides arrive in later slices.
INTEGRATIONS_MODE = env_str("INTEGRATIONS_MODE", "fake")
if INTEGRATIONS_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("INTEGRATIONS_MODE must be 'fake' or 'live'")
# --- Staff social sign-in (contract 2.1, M0b) ---
# OAUTH_MODE: "fake" (deterministic in-process providers, see integrations.oauth.fake) or "live"; defaults
# to INTEGRATIONS_MODE. Production requires the credentials and each provider's redirect URI when live.
OAUTH_MODE = env_str("OAUTH_MODE", INTEGRATIONS_MODE)
if OAUTH_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("OAUTH_MODE must be 'fake' or 'live'")
GOOGLE_OAUTH_CLIENT_ID = env_str("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = env_str("GOOGLE_OAUTH_CLIENT_SECRET", "")
# Restrict Google sign-in to one Workspace domain (the ID token's ``hd`` claim); empty = any Google account.
GOOGLE_ALLOWED_HD = env_str("GOOGLE_ALLOWED_HD", "")
# First-use auto-link of a Google identity to the active staff user with the same email (Google-only, and
# only when Google is authoritative for the address: @gmail.com or hd == the email's domain). Default off.
STAFF_GOOGLE_AUTOLINK = env_bool("STAFF_GOOGLE_AUTOLINK", False)
FACEBOOK_APP_ID = env_str("FACEBOOK_APP_ID", "")
FACEBOOK_APP_SECRET = env_str("FACEBOOK_APP_SECRET", "")
FACEBOOK_GRAPH_VERSION = env_str("FACEBOOK_GRAPH_VERSION", "v21.0")
# The Next BFF callback URL of each provider (/admin/auth/oauth/{provider}/callback); when set, the body's
# redirect_uri must equal it (400 otherwise). Empty = not checked. OAUTH_REDIRECT_URI is the deprecated single
# value of M0b, kept for one release as the fallback of both.
OAUTH_REDIRECT_URI = env_str("OAUTH_REDIRECT_URI", "")
GOOGLE_OAUTH_REDIRECT_URI = env_str("GOOGLE_OAUTH_REDIRECT_URI", "") or OAUTH_REDIRECT_URI
FACEBOOK_OAUTH_REDIRECT_URI = env_str("FACEBOOK_OAUTH_REDIRECT_URI", "") or OAUTH_REDIRECT_URI
# Throttle overrides (contract §1.9), e.g. THROTTLE_RATES={"login": "10/min"}; validated at startup.
THROTTLE_RATES = validate_throttle_rates(env_json("THROTTLE_RATES", {}))
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LOG_LEVEL = env_str("LOG_LEVEL", "INFO").upper()


def logging_config(app_level: str) -> dict[str, Any]:
    """dictConfig: one console handler, key=value lines, request_id from the request context."""
    if app_level not in LOG_LEVELS:
        raise ImproperlyConfigured(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "request_id": {"()": "glowderma.core.logging.RequestIdFilter"},
            "quiet_celery_tasks": {"()": "glowderma.core.logging.QuietCeleryTaskFilter"},
        },
        "formatters": {
            "keyvalue": {
                "format": (
                    "time=%(asctime)s level=%(levelname)s logger=%(name)s "
                    "request_id=%(request_id)s message=%(message)s"
                ),
                "datefmt": "%Y-%m-%dT%H:%M:%S%z",
            }
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "filters": ["quiet_celery_tasks", "request_id"],
                "formatter": "keyvalue",
            }
        },
        "root": {"handlers": ["console"], "level": "WARNING"},
        "loggers": {
            "django": {"level": "INFO"},
            "django.request": {"level": "WARNING"},
            "django.security": {"level": "WARNING"},
            "glowderma": {"level": app_level},
            "celery": {"level": "INFO"},
            # httpx logs every request URL at INFO; provider query strings can carry a phone number (Billz
            # GET /v1/client?phone_number=…), so its request lines never reach the logs.
            "httpx": {"level": "WARNING"},
            "httpcore": {"level": "WARNING"},
            # google-genai logs each retry at INFO with the provider's error body (it can echo request
            # content); only its warnings and errors reach the logs (AI assistant)
            "google_genai": {"level": "WARNING"},
            "httpx2": {"level": "WARNING"},
            "httpcore2": {"level": "WARNING"},
        },
    }


LOGGING = logging_config(LOG_LEVEL)


def redis_db_url(url: str, db: int) -> str:
    """``url`` with its database path replaced by ``/db`` (cache on DB 0, Celery broker on DB 1)."""
    parsed = urlsplit(url)
    if not parsed.scheme.startswith("redis") or not parsed.netloc or db < 0:
        raise ImproperlyConfigured("REDIS_URL must be a redis:// or rediss:// URL")
    return urlunsplit(parsed._replace(path=f"/{db}"))


def database_config(url: str | None = None, *, pool: bool = False, local: bool = False) -> dict[str, Any]:
    """Prefer separate connection variables; accept legacy URLs when none are set."""
    separate = any(
        (
            env_str("POSTGRES_NAME", ""),
            env_str("POSTGRES_USER", ""),
            env_str("POSTGRES_PASSWORD", ""),
            env_str("POSTGRES_HOST", ""),
            env_str("POSTGRES_PORT", ""),
        )
    )
    if separate or not url:
        name = env_str("POSTGRES_NAME", "glowderma" if local else MISSING)
        user = env_str("POSTGRES_USER", "glowderma" if local else MISSING)
        password = env_str("POSTGRES_PASSWORD", "glowderma" if local else MISSING)
        host = env_str("POSTGRES_HOST", "localhost" if local else MISSING)
        port = env_int("POSTGRES_PORT", 5433 if local else 5432)
        if not 1 <= port <= 65535:
            raise ImproperlyConfigured("POSTGRES_PORT must be between 1 and 65535")
        options: dict[str, Any] = {"connect_timeout": 3}
        if pool:
            options["pool"] = {"min_size": 1, "max_size": 4, "timeout": 10}
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": name,
            "USER": user,
            "PASSWORD": password,
            "HOST": host,
            "PORT": port,
            "CONN_MAX_AGE": 0,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": options,
        }
    try:
        parsed = urlsplit(url)
        name = unquote(parsed.path.lstrip("/"))
        if parsed.scheme not in {"postgres", "postgresql"} or not name:
            raise ValueError("Expected a PostgreSQL URL with a database name")
        options = {"connect_timeout": 3}
        if pool:
            # psycopg_pool.ConnectionPool kwargs; Django forbids persistent connections with the pool.
            options["pool"] = {"min_size": 1, "max_size": 4, "timeout": 10}
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": name,
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname,
            "PORT": parsed.port if parsed.port is not None else 5432,
            "CONN_MAX_AGE": 0,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": options,
        }
    except (ValueError, TypeError, AttributeError) as exc:
        raise ImproperlyConfigured(
            "DATABASE_URL must be a valid PostgreSQL URL with a database name"
        ) from exc


# --- Media and schema (core-api) ---
# Contract 1.4: media URLs are absolute and built from this base, never from the request Host.
PUBLIC_MEDIA_BASE_URL = env_str("PUBLIC_MEDIA_BASE_URL", "http://127.0.0.1:8000/media/")
FILE_UPLOAD_PERMISSIONS = 0o644
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"] = {
    **enum_name_overrides(),
    "HealthStatusEnum": ["ok", "error"],
    "SocialProviderEnum": ["google", "facebook"],
    "BannerImageModeEnum": ["products", "scene"],
}
# --- Billz adapter (contract 2.3, M1a; live client M3, docs/integrations/billz.md) ---
# BILLZ_MODE: "fake" (deterministic in-process catalog, see integrations.billz.fake) or "live"
# (integrations.billz.live, the BILLZ 2.0 public API); defaults to INTEGRATIONS_MODE.
BILLZ_MODE = env_str("BILLZ_MODE", INTEGRATIONS_MODE).strip()
if BILLZ_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("BILLZ_MODE must be 'fake' or 'live'")


def env_positive_float(name: str, default: float, *, maximum: float | None = None) -> float:
    try:
        value = float(env_str(name, default))
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a number") from exc
    if not value > 0 or value == float("inf"):
        raise ImproperlyConfigured(f"{name} must be a positive number")
    if maximum is not None and value > maximum:
        raise ImproperlyConfigured(f"{name} must be at most {maximum:g}")
    return value


def env_bounded_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    value = env_int(name, default)
    if not minimum <= value <= maximum:
        raise ImproperlyConfigured(f"{name} must be between {minimum} and {maximum}")
    return value


def env_billz_value(name: str, default: str = "") -> str:
    """A Billz key or id with surrounding whitespace removed: a ``.env`` saved with CRLF line endings leaves
    a ``\\r`` on every value, and a shop id that never equals Billz's own would zero every stock."""
    return env_str(name, default).strip()


def env_value(name: str, default: str = "") -> str:
    """A provider setting with surrounding whitespace removed (a CRLF ``.env``, a stray space): the adapters
    use exactly the value the production settings validated."""
    return env_str(name, default).strip()


# Live client only; the fake needs none of these (config.settings.production requires the ids and the key when
# BILLZ_MODE=live). The base URL and the platform id are the documented public values of openapi.yaml.
BILLZ_BASE_URL = env_str("BILLZ_BASE_URL", "https://api-admin.billz.ai").strip().rstrip("/")
if urlsplit(BILLZ_BASE_URL).scheme not in {"http", "https"} or not urlsplit(BILLZ_BASE_URL).netloc:
    raise ImproperlyConfigured("BILLZ_BASE_URL must be an absolute http(s) URL")
# The integration key (Settings → Company → Integration keys); the shop whose stock and price the catalog
# shows (GET /v1/shop); the cash box online sales are created on (GET /v1/cash-box); the online payment type
# (GET /v1/company-payment-type).
BILLZ_SECRET_KEY = env_billz_value("BILLZ_SECRET_KEY")
BILLZ_PLATFORM_ID = env_billz_value("BILLZ_PLATFORM_ID", "7d4a4c38-dd84-4902-b744-0488b80a4c01")
BILLZ_SHOP_ID = env_billz_value("BILLZ_SHOP_ID")
BILLZ_CASHBOX_ID = env_billz_value("BILLZ_CASHBOX_ID")
BILLZ_PAYMENT_TYPE_ID = env_billz_value("BILLZ_PAYMENT_TYPE_ID")
# Requests per second shared by every worker (Redis cache). Billz answers 429 above ~2/s per IP, so the
# default stays below that limit and nothing above it is accepted.
BILLZ_RATE_LIMIT_PER_SECOND = env_positive_float("BILLZ_RATE_LIMIT_PER_SECOND", 1.5, maximum=2.0)
# Bounded so that one call can never outlive the sale push deadline (240 s) or the renewal lock (90 s).
BILLZ_CONNECT_TIMEOUT_SECONDS = env_positive_float("BILLZ_CONNECT_TIMEOUT_SECONDS", 5.0, maximum=30.0)
BILLZ_READ_TIMEOUT_SECONDS = env_positive_float("BILLZ_READ_TIMEOUT_SECONDS", 30.0, maximum=60.0)
# GET /v2/products page size (Billz refuses limit > 300).
# A product with 0 < stock <= this many units is "low" (admin products ``stock=low``, ``products/stats/``).
LOW_STOCK_THRESHOLD = env_int("LOW_STOCK_THRESHOLD", 3)
if LOW_STOCK_THRESHOLD < 1:
    raise ImproperlyConfigured("LOW_STOCK_THRESHOLD must be at least 1")
BILLZ_PAGE_SIZE = env_int("BILLZ_PAGE_SIZE", 300)
if not 1 <= BILLZ_PAGE_SIZE <= 300:
    raise ImproperlyConfigured("BILLZ_PAGE_SIZE must be between 1 and 300")
# A full sync hides missing products only when Billz listed at least this share of the previous full count.
BILLZ_FULL_SYNC_MIN_RATIO = env_positive_float("BILLZ_FULL_SYNC_MIN_RATIO", 0.8)
if BILLZ_FULL_SYNC_MIN_RATIO > 1:
    raise ImproperlyConfigured("BILLZ_FULL_SYNC_MIN_RATIO must be in (0, 1]")
# Name of the Billz product attribute or custom field holding the volume ("30 ml"); empty = volume not synced.
BILLZ_VOLUME_FIELD = env_str("BILLZ_VOLUME_FIELD", "").strip()
# A sale Billz refuses because the shift or the cash box is closed (20010, 20082, 20033) is retried this
# often, without spending the outbox attempts, for at most this long after the first refusal; then it is
# dead-lettered with the reason "shift closed" (decision D2, docs/integrations/billz.md §7).
BILLZ_SHIFT_RETRY_MINUTES = env_bounded_int("BILLZ_SHIFT_RETRY_MINUTES", 15, minimum=1, maximum=24 * 60)
BILLZ_SHIFT_RETRY_MAX_HOURS = env_bounded_int("BILLZ_SHIFT_RETRY_MAX_HOURS", 36, minimum=1, maximum=7 * 24)
# Stock freshness (gap X-STOCK-FRESHNESS, decision GC-5; customer contract §2.5, §2.7.1). The beat starts a
# delta import every BILLZ_DELTA_SYNC_SECONDS (single-flight with admin imports; nothing while Billz is
# fake). While Billz is live, a cart write or a checkout first re-reads from Billz (interactive profile, 4 s
# for the whole request) the stock of every line whose ProductStock.synced_at is older than
# BILLZ_STOCK_MAX_AGE_SECONDS; a checkout whose unread lines are older than BILLZ_STOCK_STALE_REFUSE_SECONDS
# answers 503 provider_unavailable (cart writes keep working from the cache).
BILLZ_DELTA_SYNC_SECONDS = env_bounded_int("BILLZ_DELTA_SYNC_SECONDS", 300, minimum=60, maximum=3600)
BILLZ_STOCK_MAX_AGE_SECONDS = env_bounded_int("BILLZ_STOCK_MAX_AGE_SECONDS", 900, minimum=60, maximum=86_400)
BILLZ_STOCK_STALE_REFUSE_SECONDS = env_bounded_int(
    "BILLZ_STOCK_STALE_REFUSE_SECONDS", 3600, minimum=60, maximum=7 * 86_400
)
if BILLZ_STOCK_STALE_REFUSE_SECONDS < BILLZ_STOCK_MAX_AGE_SECONDS:
    raise ImproperlyConfigured(
        "BILLZ_STOCK_STALE_REFUSE_SECONDS must be at least BILLZ_STOCK_MAX_AGE_SECONDS"
    )
# --- Notifications: FCM adapter and campaign batching (contract 2.8, M1d) ---
# FCM_MODE: "fake" (deterministic in-process push adapter, see integrations.fcm.fake; tokens ending in "-bad"
# fail) or "live" (M3); defaults to INTEGRATIONS_MODE. CAMPAIGN_BATCH_SIZE is the number of recipients one
# ``campaign.send_batch`` outbox message hands to the adapter (design 03 §3.4, default 500).
FCM_MODE = env_value("FCM_MODE", INTEGRATIONS_MODE)
if FCM_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("FCM_MODE must be 'fake' or 'live'")
CAMPAIGN_BATCH_SIZE = env_int("CAMPAIGN_BATCH_SIZE", 500)
if CAMPAIGN_BATCH_SIZE < 1:
    raise ImproperlyConfigured("CAMPAIGN_BATCH_SIZE must be a positive integer")
# Campaign approval workflow (admin contract §2.8): an approved campaign is dispatched no earlier than this
# many minutes after the approval (the cancel window). 0 is allowed locally (e2e); production refuses < 5.
CAMPAIGN_APPROVAL_DELAY_MINUTES = env_bounded_int(
    "CAMPAIGN_APPROVAL_DELAY_MINUTES", 5, minimum=0, maximum=1440
)
# --- Orders, payments and delivery adapters (contract 2.2 / 2.12, M1c) ---
# CLICK_MODE / PAYME_MODE / BTS_MODE: "fake" (deterministic in-process providers driven by Order.metadata
# ["fake"], see integrations.{click,payme,bts}.fake) or "live" (M3); each defaults to INTEGRATIONS_MODE.
CLICK_MODE = env_value("CLICK_MODE", INTEGRATIONS_MODE)
PAYME_MODE = env_value("PAYME_MODE", INTEGRATIONS_MODE)
BTS_MODE = env_value("BTS_MODE", INTEGRATIONS_MODE)
if CLICK_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("CLICK_MODE must be 'fake' or 'live'")
if PAYME_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("PAYME_MODE must be 'fake' or 'live'")
if BTS_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("BTS_MODE must be 'fake' or 'live'")
# --- Customer API (M2, customer contract; plan §7) ---
# A settings-module constant, never an environment variable: True only in config.settings.local (and therefore
# test). It gates every development switch (fixed OTP, dev simulate, scenario header, seeded POS keys, the
# OAuth fakes' "*" nonce) and decides what a fake provider may do (core.integration_modes.fake_in_production).
DEV_FEATURES_ALLOWED = False
# Providers whose fake adapter behaves as under local/test although DEV_FEATURES_ALLOWED is false
# (core.integration_modes.fake_in_production). A settings-module constant, never an environment variable:
# set only by config.settings.staging.
STAGING_ACTIVE_FAKES: list[str] = []


def env_positive_int(name: str, default: int) -> int:
    value = env_int(name, default)
    if value < 1:
        raise ImproperlyConfigured(f"{name} must be a positive integer")
    return value


def env_non_negative_int(name: str, default: int) -> int:
    value = env_int(name, default)
    if value < 0:
        raise ImproperlyConfigured(f"{name} must be zero or a positive integer")
    return value


def env_mode(name: str) -> str:
    value = env_str(name, INTEGRATIONS_MODE).strip()
    if value not in {"fake", "live"}:
        raise ImproperlyConfigured(f"{name} must be 'fake' or 'live'")
    return value


APP_VERSION_PATTERN = re.compile(r"^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$")


def env_app_version(name: str) -> str:
    value = env_str(name, "0.0.0")
    if not APP_VERSION_PATTERN.fullmatch(value):
        raise ImproperlyConfigured(f"{name} must look like 1.2.3")
    return value


# Sessions (C§1.9, §2.1.6): access JWT lifetime, sliding refresh window, refresh grace and re-rotation
# windows.
CUSTOMER_ACCESS_TTL = env_positive_int("CUSTOMER_ACCESS_TTL", 900)
CUSTOMER_REFRESH_TTL_DAYS = env_positive_int("CUSTOMER_REFRESH_TTL_DAYS", 60)
CUSTOMER_REFRESH_GRACE_SECONDS = env_positive_int("CUSTOMER_REFRESH_GRACE_SECONDS", 120)
CUSTOMER_REFRESH_UNCONFIRMED_SECONDS = env_positive_int("CUSTOMER_REFRESH_UNCONFIRMED_SECONDS", 600)
# OTP policy (A3, C§2.1.1).
CUSTOMER_OTP_TTL_SECONDS = env_positive_int("CUSTOMER_OTP_TTL_SECONDS", 120)
CUSTOMER_OTP_RESEND_SECONDS = env_positive_int("CUSTOMER_OTP_RESEND_SECONDS", 60)
CUSTOMER_OTP_MAX_ATTEMPTS = env_positive_int("CUSTOMER_OTP_MAX_ATTEMPTS", 5)
CUSTOMER_OTP_LOCKOUT_MINUTES = env_positive_int("CUSTOMER_OTP_LOCKOUT_MINUTES", 15)
CUSTOMER_OTP_DAILY_LIMIT = env_positive_int("CUSTOMER_OTP_DAILY_LIMIT", 10)
CUSTOMER_OTP_DAILY_WRONG_LIMIT = env_positive_int("CUSTOMER_OTP_DAILY_WRONG_LIMIT", 10)
CUSTOMER_OTP_DEVICE_DAILY_LIMIT = env_positive_int("CUSTOMER_OTP_DEVICE_DAILY_LIMIT", 10)
CUSTOMER_OTP_IP_DAILY_LIMIT = env_positive_int("CUSTOMER_OTP_IP_DAILY_LIMIT", 1000)
SMS_GLOBAL_HOURLY_LIMIT = env_positive_int("SMS_GLOBAL_HOURLY_LIMIT", 500)
CUSTOMER_VERIFICATION_TTL_SECONDS = env_positive_int("CUSTOMER_VERIFICATION_TTL_SECONDS", 600)
CUSTOMER_PASSWORD_MIN_LENGTH = env_positive_int("CUSTOMER_PASSWORD_MIN_LENGTH", 8)
CUSTOMER_DORMANT_DAYS = env_positive_int("CUSTOMER_DORMANT_DAYS", 180)
# Keys: config.settings.local ships development defaults, config.settings.production requires real values.
SMS_CODE_HMAC_KEY = ""
SECRETBOX_KEY = ""
LOG_PII_KEY = ""
PAYMENT_REF_KEY = ""
QR_HMAC_KEY = ""
BTS_WEBHOOK_SECRET = ""
CLICK_SECRET_KEY = ""
PAYME_KEY = ""
SOCIAL_TICKET_TTL_SECONDS = env_positive_int("SOCIAL_TICKET_TTL_SECONDS", 600)
SOCIAL_NONCE_TTL_SECONDS = env_positive_int("SOCIAL_NONCE_TTL_SECONDS", 600)
GOOGLE_APP_CLIENT_IDS = env_list("GOOGLE_APP_CLIENT_IDS", [])
GOOGLE_WEB_CLIENT_IDS = env_list("GOOGLE_WEB_CLIENT_IDS", [])
# Sign in with Apple (product-owner decision 2026-10-26): empty = provider "apple" off (live) / fake
# (local/test).
APPLE_BUNDLE_IDS = env_list("APPLE_BUNDLE_IDS", [])
# B-W1 customer website: Sign in with Apple JS Services IDs (comma separated) and the redirect URI its
# authorization uses (the code exchange must repeat it); Google Identity Services web client ids.
APPLE_SERVICES_IDS = env_list("APPLE_SERVICES_IDS", [])
APPLE_WEB_REDIRECT_URI = env_str("APPLE_WEB_REDIRECT_URI", "")
APPLE_TEAM_ID = env_str("APPLE_TEAM_ID", "")
APPLE_KEY_ID = env_str("APPLE_KEY_ID", "")
APPLE_PRIVATE_KEY_FILE = env_str("APPLE_PRIVATE_KEY_FILE", "")
MIN_APP_VERSION_IOS = env_app_version("MIN_APP_VERSION_IOS")
MIN_APP_VERSION_ANDROID = env_app_version("MIN_APP_VERSION_ANDROID")
APP_STORE_URL = env_str("APP_STORE_URL", "https://apps.apple.com/app/id0000000000")
PLAY_STORE_URL = env_str("PLAY_STORE_URL", "https://play.google.com/store/apps/details?id=uz.glowderma.app")
ADDRESS_MAX_PER_CUSTOMER = env_positive_int("ADDRESS_MAX_PER_CUSTOMER", 10)
# The wishlist (customer contract §2.16): a 201 past this many saved products is 409 `wishlist_full`.
WISHLIST_MAX_ITEMS = env_positive_int("WISHLIST_MAX_ITEMS", 200)
# DevSMS SMS (C§2.14.1, docs/integrations/devsms.md): one-time codes through DevSMS's four universal OTP
# templates, from its shared default sender (4546; no Alpha Sender ID). The fixed OTP OTP_FAKE_CODE is read by
# config.settings.local only.
DEVSMS_MODE = env_mode("DEVSMS_MODE")
DEVSMS_BASE_URL = env_value("DEVSMS_BASE_URL", "https://devsms.uz/api/v1")
DEVSMS_API_TOKEN = env_value("DEVSMS_API_TOKEN", "")
# The {service_name} of the templates ("… GlowDerma xizmatiga kirish uchun tasdiqlash kodi: …"), moderated by
# DevSMS: 2–50 letters, digits, spaces, dots and hyphens.
DEVSMS_SERVICE_NAME = env_value("DEVSMS_SERVICE_NAME", "GlowDerma")
if not (
    2 <= len(DEVSMS_SERVICE_NAME) <= 50
    and DEVSMS_SERVICE_NAME == DEVSMS_SERVICE_NAME.strip()
    and all(char.isalnum() or char in " .-" for char in DEVSMS_SERVICE_NAME)
):
    raise ImproperlyConfigured("DEVSMS_SERVICE_NAME must be 2-50 letters, digits, spaces, dots or hyphens")
DEVSMS_TIMEOUT_SECONDS = env_positive_int("DEVSMS_TIMEOUT_SECONDS", 10)
if DEVSMS_TIMEOUT_SECONDS > 60:
    raise ImproperlyConfigured("DEVSMS_TIMEOUT_SECONDS must be at most 60")
OTP_FAKE_CODE = ""
# E-mail OTP (hybrid identity, C§2.1): EMAIL_MODE fake (in-process, nothing delivered; the default, like every
# provider allowed under the production settings with a startup WARNING and the health flag) or smtp (any SMTP
# relay; the provider is chosen through these variables). EMAIL_USE_TLS = STARTTLS, EMAIL_USE_SSL = implicit
# TLS (port 465); at most one. Codes go out through the outbox (``email.send``), never inline. The relay
# values are read from the EMAIL_* variables into SMTP_* settings: Django 6.1 deprecates its own EMAIL_HOST…
# settings (MAILERS), and the adapter talks to the relay with smtplib, not django.core.mail.
EMAIL_MODE = env_value("EMAIL_MODE", "fake")
if EMAIL_MODE not in {"fake", "smtp"}:
    raise ImproperlyConfigured("EMAIL_MODE must be 'fake' or 'smtp'")
SMTP_HOST = env_value("EMAIL_HOST", "")
SMTP_PORT = env_bounded_int("EMAIL_PORT", 587, minimum=1, maximum=65535)
SMTP_USER = env_value("EMAIL_HOST_USER", "")
SMTP_PASSWORD = env_str("EMAIL_HOST_PASSWORD", "")
SMTP_USE_TLS = env_bool("EMAIL_USE_TLS", True)
SMTP_USE_SSL = env_bool("EMAIL_USE_SSL", False)
if SMTP_USE_TLS and SMTP_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS and EMAIL_USE_SSL are mutually exclusive")
SMTP_TIMEOUT = env_bounded_int("EMAIL_TIMEOUT", 10, minimum=1, maximum=60)
EMAIL_FROM = env_value("EMAIL_FROM", "Glow Derma <no-reply@glowderma.uz>")
# The e-mail twin of SMS_GLOBAL_HOURLY_LIMIT: codes per hour before 503 email_unavailable.
EMAIL_GLOBAL_HOURLY_LIMIT = env_positive_int("EMAIL_GLOBAL_HOURLY_LIMIT", 500)
# E-mail codes one client IP may request per hour (sign-up, reset, new device, attach) before 429
# otp_network_limit: no single IP can exhaust EMAIL_GLOBAL_HOURLY_LIMIT.
EMAIL_OTP_IP_HOURLY_LIMIT = env_positive_int("EMAIL_OTP_IP_HOURLY_LIMIT", 20)
# Hours a staff invite / password link (ADMIN_PANEL_URL above) stays valid (1..168).
STAFF_INVITE_TTL_HOURS = env_bounded_int("STAFF_INVITE_TTL_HOURS", 72, minimum=1, maximum=168)
# Re-authentication waiver of a fresh sign-in (C§2.2.10): attaching a phone or an e-mail within this many
# seconds of the session's sign-in needs no password or code of the account.
CUSTOMER_REAUTH_FRESH_SECONDS = env_bounded_int("CUSTOMER_REAUTH_FRESH_SECONDS", 600, minimum=0, maximum=3600)
# Cart and checkout (C§2.5, §2.7).
CART_MAX_LINES = env_positive_int("CART_MAX_LINES", 30)
CART_MAX_QTY_PER_LINE = env_positive_int("CART_MAX_QTY_PER_LINE", 10)
CHECKOUT_MAX_OPEN_ORDERS = env_positive_int("CHECKOUT_MAX_OPEN_ORDERS", 1)
CHECKOUT_MIN_PAYABLE = env_positive_int("CHECKOUT_MIN_PAYABLE", 1000)
PAYMENT_IN_FLIGHT_GRACE_SECONDS = env_positive_int("PAYMENT_IN_FLIGHT_GRACE_SECONDS", 300)
PAYMENT_RETURN_URL = env_str("PAYMENT_RETURN_URL", "https://glowderma.uz/pay/return")
PAYMENT_RETURN_FALLBACK_URL = env_str("PAYMENT_RETURN_FALLBACK_URL", "glowderma://payment/return")
# The website's return page (B-W1; used when the pay request comes from X-GD-Platform: web): a template with
# {order_id} (required), {lang} (uz|ru|en) and {locale_prefix} ("" for uz, "/ru", "/en"); no app link.
PAYMENT_WEB_RETURN_URL = env_str(
    "PAYMENT_WEB_RETURN_URL", "https://glowderma.uz{locale_prefix}/buyurtmalar/{order_id}?paid=1"
)
try:
    _web_return_probe = PAYMENT_WEB_RETURN_URL.format(order_id=1, lang="uz", locale_prefix="")
except (KeyError, IndexError, ValueError) as _exc:
    raise ImproperlyConfigured(
        "PAYMENT_WEB_RETURN_URL may only use the {order_id}, {lang} and {locale_prefix} placeholders"
    ) from _exc
if "{order_id}" not in PAYMENT_WEB_RETURN_URL or not _web_return_probe.startswith(("https://", "http://")):
    raise ImproperlyConfigured("PAYMENT_WEB_RETURN_URL must be an http(s) URL containing {order_id}")
# Click SHOP API (C§2.13.1).
CLICK_SERVICE_ID = env_value("CLICK_SERVICE_ID", "00000")
CLICK_MERCHANT_ID = env_value("CLICK_MERCHANT_ID", "00000")
CLICK_MERCHANT_USER_ID = env_value("CLICK_MERCHANT_USER_ID", "00000")
CLICK_PAY_URL = env_value("CLICK_PAY_URL", "https://my.click.uz/services/pay")
# Click Merchant API (M3 live adapter: payment status and reversal by click_paydoc_id, C§2.13.0), signed with
# CLICK_MERCHANT_USER_ID and CLICK_SECRET_KEY.
CLICK_MERCHANT_API_URL = env_value("CLICK_MERCHANT_API_URL", "https://api.click.uz/v2/merchant")
CLICK_ALLOWED_IPS = env_networks("CLICK_ALLOWED_IPS", [])
CLICK_INFLIGHT_SECONDS = env_positive_int("CLICK_INFLIGHT_SECONDS", 120)
if CLICK_INFLIGHT_SECONDS > PAYMENT_IN_FLIGHT_GRACE_SECONDS:
    raise ImproperlyConfigured("CLICK_INFLIGHT_SECONDS must not exceed PAYMENT_IN_FLIGHT_GRACE_SECONDS")
# Payme Merchant API (C§2.13.2).
PAYME_MERCHANT_ID = env_value("PAYME_MERCHANT_ID", "")
# PAYME_TEST_MODE picks the checkout host of the sandbox (test.paycom.uz) instead of production
# (checkout.paycom.uz); PAYME_CHECKOUT_URL overrides either.
PAYME_TEST_MODE = env_bool("PAYME_TEST_MODE", False)
PAYME_CHECKOUT_URL = env_value(
    "PAYME_CHECKOUT_URL", "https://test.paycom.uz" if PAYME_TEST_MODE else "https://checkout.paycom.uz"
)
PAYME_ACCOUNT_FIELD = env_value("PAYME_ACCOUNT_FIELD", "order_id")
if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", PAYME_ACCOUNT_FIELD):
    raise ImproperlyConfigured("PAYME_ACCOUNT_FIELD must be a lower-case identifier")
PAYME_ALLOWED_IPS = env_networks("PAYME_ALLOWED_IPS", [])
PAYME_FISCAL_DETAIL_ENABLED = env_bool("PAYME_FISCAL_DETAIL_ENABLED", False)
# Uzum Bank Checkout (docs/integrations/uzum.md): the hosted card form, ONE_STEP payments with viewType
# REDIRECT. UZUM_MODE defaults to fake — never to INTEGRATIONS_MODE: a deployment switched to live for the
# other providers must not start sending customers to Uzum before its credentials are loaded.
UZUM_MODE = env_value("UZUM_MODE", "fake")
if UZUM_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("UZUM_MODE must be 'fake' or 'live'")
# Live only (config.settings.production requires them when UZUM_MODE=live): the Checkout API base URL Uzum
# issues per environment (the spec documents no host), the terminal id and the API key.
UZUM_CHECKOUT_BASE_URL = env_value("UZUM_CHECKOUT_BASE_URL", "").rstrip("/")
UZUM_TERMINAL_ID = env_value("UZUM_TERMINAL_ID", "")
UZUM_API_KEY = env_value("UZUM_API_KEY", "")
# The secret path segment of our callback URL (Uzum's callbacks carry no signature): the terminal is
# configured with https://<api>/api/v1/webhooks/uzum/<UZUM_CALLBACK_TOKEN>/.
UZUM_CALLBACK_TOKEN = env_value("UZUM_CALLBACK_TOKEN", "")
UZUM_ALLOWED_IPS = env_networks("UZUM_ALLOWED_IPS", [])
# Hosts the payment page URL Uzum returns may point at (empty = any https host).
UZUM_REDIRECT_HOSTS = [host.strip().lower() for host in env_list("UZUM_REDIRECT_HOSTS", []) if host.strip()]
# The payment form's lifetime (Uzum accepts 600–1800 s). A payment is only started while the reservation
# outlives the form by enough to keep its end inside PAYMENT_IN_FLIGHT_GRACE_SECONDS.
UZUM_SESSION_TIMEOUT_SECS = env_bounded_int("UZUM_SESSION_TIMEOUT_SECS", 600, minimum=600, maximum=1800)
# Our order numbers at Uzum are "<prefix>-<payment id>-<nonce>": one prefix per environment, so a staging
# terminal's callbacks never match production payments.
UZUM_ORDER_PREFIX = env_value("UZUM_ORDER_PREFIX", "gd")
if not re.fullmatch(r"[a-z0-9]{1,8}", UZUM_ORDER_PREFIX):
    raise ImproperlyConfigured("UZUM_ORDER_PREFIX must be 1-8 lower-case letters or digits")
# Alifpay hosted checkout (docs/integrations/alifpay.md): an invoice per payment, a signed webhook.
# ALIFPAY_MODE defaults to fake — never to INTEGRATIONS_MODE (same reason as UZUM_MODE above).
ALIFPAY_MODE = env_value("ALIFPAY_MODE", "fake")
if ALIFPAY_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("ALIFPAY_MODE must be 'fake' or 'live'")
# Live only (config.settings.production requires them when ALIFPAY_MODE=live). The sandbox API host is not
# documented: set both URLs for the environment Alifpay issues the token for.
ALIFPAY_API_BASE_URL = env_value("ALIFPAY_API_BASE_URL", "https://api.alifpay.uz/v2").rstrip("/")
ALIFPAY_CHECKOUT_BASE_URL = env_value("ALIFPAY_CHECKOUT_BASE_URL", "https://checkout.alifpay.uz").rstrip("/")
ALIFPAY_TOKEN = env_value("ALIFPAY_TOKEN", "")
# The key the Signature header of a webhook is computed with (base64 HMAC-SHA256 of the raw body); the docs do
# not say whether it is the token itself or a separate key, so it is configured separately.
ALIFPAY_WEBHOOK_SECRET = env_value("ALIFPAY_WEBHOOK_SECRET", "")
ALIFPAY_ALLOWED_IPS = env_networks("ALIFPAY_ALLOWED_IPS", [])
# An invoice's lifetime (the ``timeout`` we send, in seconds); the flow shortens it to fit the reservation.
ALIFPAY_INVOICE_TIMEOUT_SECS = env_bounded_int("ALIFPAY_INVOICE_TIMEOUT_SECS", 900, minimum=600, maximum=1800)
# The public https base the per-invoice webhook URL is built on (https://<api host>, no path).
ALIFPAY_WEBHOOK_BASE_URL = env_value("ALIFPAY_WEBHOOK_BASE_URL", "").rstrip("/")
# Uzum Nasiya (installment / BNPL) partner API: one contract per order, signed by the customer in Uzum's
# WebView.
# UZUM_NASIYA_MODE defaults to fake — never to INTEGRATIONS_MODE (same reason as UZUM_MODE above).
UZUM_NASIYA_MODE = env_value("UZUM_NASIYA_MODE", "fake")
if UZUM_NASIYA_MODE not in {"fake", "live"}:
    raise ImproperlyConfigured("UZUM_NASIYA_MODE must be 'fake' or 'live'")
# Live only (config.settings.production requires them when UZUM_NASIYA_MODE=live).
UZUM_NASIYA_BASE_URL = env_value("UZUM_NASIYA_BASE_URL", "https://merchants-api.uzumnasiya.uz").rstrip("/")
UZUM_NASIYA_TOKEN = env_value("UZUM_NASIYA_TOKEN", "")
# Nasiya wants a product category and a unit on every cart line; we have neither on a Product yet, so one
# configured pair is applied to every line (0 = not set; required when live).
UZUM_NASIYA_CATEGORY_ID = env_non_negative_int("UZUM_NASIYA_CATEGORY_ID", 0)
UZUM_NASIYA_UNIT_ID = env_non_negative_int("UZUM_NASIYA_UNIT_ID", 0)
# How long we wait for the customer to sign the contract before the flow cancels it.
UZUM_NASIYA_SIGN_TIMEOUT_SECS = env_bounded_int(
    "UZUM_NASIYA_SIGN_TIMEOUT_SECS", 900, minimum=600, maximum=1800
)
# The least time the customer must have left to sign when a contract is created (the sign deadline is clamped
# to the reservation's grace, so a contract started late in the reservation gets a shorter window).
UZUM_NASIYA_MIN_SIGN_SECS = env_bounded_int("UZUM_NASIYA_MIN_SIGN_SECS", 300, minimum=120, maximum=900)
# Our ``ext_order_id`` at Nasiya is <prefix>-<order id>-<nonce>: a different prefix per environment.
UZUM_NASIYA_ORDER_PREFIX = env_value("UZUM_NASIYA_ORDER_PREFIX", "gd")
if not re.fullmatch(r"[a-z0-9]{1,8}", UZUM_NASIYA_ORDER_PREFIX):
    raise ImproperlyConfigured("UZUM_NASIYA_ORDER_PREFIX must be 1-8 lower-case letters or digits")
# Webhooks (C§2.13.0): stored rows per IP per minute for requests that fail provider authentication.
WEBHOOK_REJECTED_PER_IP_PER_MIN = env_positive_int("WEBHOOK_REJECTED_PER_IP_PER_MIN", 10)
# BTS (C§2.13.3, §2.14.3).
BTS_BASE_URL = env_value("BTS_BASE_URL", "https://api.bts.uz")
BTS_LOGIN = env_value("BTS_LOGIN", "")
BTS_PASSWORD = env_value("BTS_PASSWORD", "")
BTS_SENDER_CITY_CODE = env_value("BTS_SENDER_CITY_CODE", "1001")
BTS_DEFAULT_PARCEL_WEIGHT_G = env_positive_int("BTS_DEFAULT_PARCEL_WEIGHT_G", 1000)
# Live adapter (M3, C§2.14.3): our side of every parcel, how BTS collects it (courier = a BTS courier picks it
# up at the sender address, branch = staff bring it to BTS_SENDER_BRANCH_CODE).
BTS_SENDER_NAME = env_value("BTS_SENDER_NAME", "")
BTS_SENDER_PHONE = env_value("BTS_SENDER_PHONE", "")
BTS_SENDER_ADDRESS = env_value("BTS_SENDER_ADDRESS", "")
BTS_SENDER_BRANCH_CODE = env_value("BTS_SENDER_BRANCH_CODE", "")
BTS_PICKUP_TYPE = env_value("BTS_PICKUP_TYPE", "courier")
if BTS_PICKUP_TYPE not in {"courier", "branch"}:
    raise ImproperlyConfigured("BTS_PICKUP_TYPE must be 'courier' or 'branch'")
# clientId = BTS_CLIENT_ID_PREFIX + our order id. Empty (default) = the bare order id, as every parcel created
# so far; set a short tag per environment sharing one BTS account ("stg-") so an order id reused after a
# reset never adopts another environment's parcel. Letters, digits, "_" and "-", at most 16, never ending in a
# digit.
BTS_CLIENT_ID_PREFIX = env_str("BTS_CLIENT_ID_PREFIX", "").strip()
if not re.fullmatch(r"(?:[A-Za-z0-9_-]{0,15}[A-Za-z_-])?", BTS_CLIENT_ID_PREFIX):
    raise ImproperlyConfigured(
        "BTS_CLIENT_ID_PREFIX must be at most 16 letters, digits, '_' or '-' and not end in a digit"
    )
# ready_to_take of every created parcel: true = BTS may collect it at once (we create only after payment).
BTS_READY_TO_TAKE = env_bool("BTS_READY_TO_TAKE", True)
BTS_POLL_STALE_MINUTES = env_positive_int("BTS_POLL_STALE_MINUTES", 30)
BTS_POLL_BATCH = env_positive_int("BTS_POLL_BATCH", 100)
BTS_POLL_MAX_SECONDS = env_positive_int("BTS_POLL_MAX_SECONDS", 300)
BTS_POLL_MAX_CONSECUTIVE_FAILURES = env_positive_int("BTS_POLL_MAX_CONSECUTIVE_FAILURES", 3)
# Yandex Delivery (Express API, integrations.yandex_delivery; docs/integrations/yandex-delivery.md):
# YANDEX_DELIVERY_MODE fake | live (default INTEGRATIONS_MODE). Live sends YANDEX_DELIVERY_TOKEN (the business
# cabinet's OAuth token) as a bearer header and YANDEX_DELIVERY_LANGUAGE as Accept-Language; every price must
# come in YANDEX_DELIVERY_CURRENCY or it is refused as unreadable.
YANDEX_DELIVERY_MODE = env_mode("YANDEX_DELIVERY_MODE")
YANDEX_DELIVERY_BASE_URL = env_value("YANDEX_DELIVERY_BASE_URL", "https://b2b.taxi.yandex.net").rstrip("/")
YANDEX_DELIVERY_TOKEN = env_value("YANDEX_DELIVERY_TOKEN", "")
YANDEX_DELIVERY_CURRENCY = env_value("YANDEX_DELIVERY_CURRENCY", "UZS")
if not re.fullmatch(r"[A-Z]{3}", YANDEX_DELIVERY_CURRENCY):
    raise ImproperlyConfigured("YANDEX_DELIVERY_CURRENCY must be a three-letter ISO 4217 code (UZS)")
YANDEX_DELIVERY_LANGUAGE = env_value("YANDEX_DELIVERY_LANGUAGE", "ru")
if YANDEX_DELIVERY_LANGUAGE not in {"ru", "en"}:
    raise ImproperlyConfigured("YANDEX_DELIVERY_LANGUAGE must be 'ru' or 'en'")
# The status callback's base URL (our webhook, without a query): each claim registers it with its own
# "?ref=<order>-<hmac>&" appended (Yandex adds updated_ts and claim_id by concatenation). Empty = no callback,
# the bulk_info poll alone keeps statuses current.
YANDEX_DELIVERY_CALLBACK_URL = env_value("YANDEX_DELIVERY_CALLBACK_URL", "")
if YANDEX_DELIVERY_CALLBACK_URL:
    _callback = urlsplit(YANDEX_DELIVERY_CALLBACK_URL)
    if (
        _callback.scheme not in {"http", "https"}
        or not _callback.netloc
        or _callback.query
        or _callback.fragment
    ):
        raise ImproperlyConfigured(
            "YANDEX_DELIVERY_CALLBACK_URL must be an absolute http(s) URL without a query"
        )
# skip_confirmation of the warehouse (source) and customer (destination) points: false = the documented
# default, the handover is confirmed with a code sent by SMS.
YANDEX_DELIVERY_SKIP_CONFIRMATION_SOURCE = env_bool("YANDEX_DELIVERY_SKIP_CONFIRMATION_SOURCE", False)
YANDEX_DELIVERY_SKIP_CONFIRMATION_DESTINATION = env_bool(
    "YANDEX_DELIVERY_SKIP_CONFIRMATION_DESTINATION", False
)
# Pilot allow-list: when set, only these customer ids are offered Yandex Delivery (the first real orders).
_pilot_ids = env_list("YANDEX_DELIVERY_PILOT_CUSTOMER_IDS", [])
if not all(re.fullmatch(r"[1-9][0-9]{0,17}", value) for value in _pilot_ids):
    raise ImproperlyConfigured("YANDEX_DELIVERY_PILOT_CUSTOMER_IDS must be comma separated customer ids")
YANDEX_DELIVERY_PILOT_CUSTOMER_IDS: list[int] = [int(value) for value in _pilot_ids]
# AI product content assistant (glowderma.assistant; docs/ops/ai-assistant.md). AI_MODE fake | live selects
# the content-model adapter (integrations.llm; live = Google Gemini through google-genai, the model and its
# parameters live in the ops console). VAULT_MODE fake | live selects the KV v2 store of the provider API
# keys (integrations.vault): live calls a local Vault Agent api_proxy at VAULT_PROXY_URL that adds its own
# token (Django never holds one). Keys live at <VAULT_KV_MOUNT>/data/<VAULT_AI_PREFIX>/<provider>; a worker
# caches the active key version for AI_KEY_CACHE_SECONDS (the version number is the cache key, so a rotation
# is seen by every worker on its next job). Both modes default to fake (not INTEGRATIONS_MODE: a deployment
# without the Vault agents keeps booting); their fakes are refused when used under the production settings
# (ai_not_configured), so the assistant stays unavailable there until both are live.
AI_MODE = env_str("AI_MODE", "fake").strip()
VAULT_MODE = env_str("VAULT_MODE", "fake").strip()
for _name, _value in (("AI_MODE", AI_MODE), ("VAULT_MODE", VAULT_MODE)):
    if _value not in {"fake", "live"}:
        raise ImproperlyConfigured(f"{_name} must be 'fake' or 'live'")
VAULT_PROXY_URL = env_value("VAULT_PROXY_URL", "").rstrip("/")
if VAULT_PROXY_URL:
    _vault = urlsplit(VAULT_PROXY_URL)
    if _vault.scheme not in {"http", "https"} or not _vault.netloc or _vault.query or _vault.fragment:
        raise ImproperlyConfigured("VAULT_PROXY_URL must be an absolute http(s) URL without a query")
VAULT_KV_MOUNT = env_value("VAULT_KV_MOUNT", "secret").strip("/")
VAULT_AI_PREFIX = env_value("VAULT_AI_PREFIX", "local/ai").strip("/")
for _name, _value in (("VAULT_KV_MOUNT", VAULT_KV_MOUNT), ("VAULT_AI_PREFIX", VAULT_AI_PREFIX)):
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", _value):
        raise ImproperlyConfigured(f"{_name} must be a Vault path of letters, digits, '_', '-' and '/'")
AI_KEY_CACHE_SECONDS = env_bounded_int("AI_KEY_CACHE_SECONDS", 300, minimum=0, maximum=3600)
# FCM live adapter (M3): HTTP v1 over httpx with a service-account JWT.
FCM_PROJECT_ID = env_value("FCM_PROJECT_ID", "")
FCM_CREDENTIALS_FILE = env_value("FCM_CREDENTIALS_FILE", "")
# Loyalty QR and POS (C§2.9.3, §2.10); POS_API_KEYS is read by config.settings.local only.
QR_TOKEN_TTL_SECONDS = env_positive_int("QR_TOKEN_TTL_SECONDS", 60)
QR_MAX_LIVE_TOKENS = env_positive_int("QR_MAX_LIVE_TOKENS", 2)
if QR_MAX_LIVE_TOKENS > 2:  # C§6.13: at most two live QR tokens per customer
    raise ImproperlyConfigured("QR_MAX_LIVE_TOKENS must be 1 or 2")
POS_FAILED_AUTH_PER_IP_PER_MIN = env_positive_int("POS_FAILED_AUTH_PER_IP_PER_MIN", 20)
POS_API_KEYS: list[tuple[str, str]] = []
# loyalty.0006 inserts the first cashback policy (L1–L3 defaults) into an empty policy table (gap CB-9.2.4).
# False only under config.settings.test, whose tests build their own policy versions from v1.
LOYALTY_BOOTSTRAP_POLICY = True
# Appointments (C§2.11).
BOOKING_MIN_LEAD_MINUTES = env_non_negative_int("BOOKING_MIN_LEAD_MINUTES", 60)
BOOKING_HORIZON_DAYS = env_positive_int("BOOKING_HORIZON_DAYS", 30)
BOOKING_MAX_OPEN_PER_CUSTOMER = env_positive_int("BOOKING_MAX_OPEN_PER_CUSTOMER", 3)
BOOKING_CANCEL_MIN_LEAD_MINUTES = env_non_negative_int("BOOKING_CANCEL_MIN_LEAD_MINUTES", 0)
# Development switches: honoured only while DEV_FEATURES_ALLOWED (the production settings refuse them
# outright), and only with fake providers, so they can never sign a callback with a real key or reach a live
# provider.
FAKE_PAYMENTS_ENABLED = env_bool("FAKE_PAYMENTS_ENABLED", False)
FAKE_SCENARIO_HEADER_ENABLED = env_bool("FAKE_SCENARIO_HEADER_ENABLED", False)
if (
    FAKE_PAYMENTS_ENABLED
    and not CLICK_MODE == PAYME_MODE == UZUM_MODE == ALIFPAY_MODE == UZUM_NASIYA_MODE == "fake"
):
    raise ImproperlyConfigured(
        "FAKE_PAYMENTS_ENABLED requires CLICK_MODE=fake, PAYME_MODE=fake, UZUM_MODE=fake, "
        "ALIFPAY_MODE=fake and UZUM_NASIYA_MODE=fake"
    )
SCENARIO_PROVIDER_MODES = {
    "DEVSMS_MODE": DEVSMS_MODE,
    "CLICK_MODE": CLICK_MODE,
    "PAYME_MODE": PAYME_MODE,
    "UZUM_MODE": UZUM_MODE,
    "ALIFPAY_MODE": ALIFPAY_MODE,
    "UZUM_NASIYA_MODE": UZUM_NASIYA_MODE,
    "BTS_MODE": BTS_MODE,
    "FCM_MODE": FCM_MODE,
    "YANDEX_DELIVERY_MODE": YANDEX_DELIVERY_MODE,
}
if FAKE_SCENARIO_HEADER_ENABLED and any(mode != "fake" for mode in SCENARIO_PROVIDER_MODES.values()):
    raise ImproperlyConfigured(
        "FAKE_SCENARIO_HEADER_ENABLED requires every provider mode to be fake: "
        + ", ".join(SCENARIO_PROVIDER_MODES)
    )
# --- M3 operations: alerts, retention, the nightly consistency report (docs/ops/monitoring.md) ---
# Optional alert webhook (core.alerts): every alert is a compact JSON POST {event, env, at, fields, host}
# signed with HMAC-SHA256 over the body (header X-GD-Signature: sha256=<hex>). Empty URL = alerts disabled
# (nothing is queued). The destination receives ids and counts only; it must be hosted in Uzbekistan or
# receive no personal data (docs/ops/compliance.md). Production requires https and a secret when it is set.
ALERT_WEBHOOK_URL = env_str("ALERT_WEBHOOK_URL", "").strip()
if ALERT_WEBHOOK_URL:
    _alert_url = urlsplit(ALERT_WEBHOOK_URL)
    if _alert_url.scheme not in {"http", "https"} or not _alert_url.netloc:
        raise ImproperlyConfigured("ALERT_WEBHOOK_URL must be an absolute http(s) URL")
ALERT_WEBHOOK_SECRET = env_str("ALERT_WEBHOOK_SECRET", "")
# One alert per event (and scope, e.g. the outbox topic) per window of this many minutes.
ALERT_DEDUPE_MINUTES = env_bounded_int("ALERT_DEDUPE_MINUTES", 30, minimum=1, maximum=24 * 60)
# The "env" of every alert (e.g. production, staging); defaults to the settings module's name.
ALERT_ENV = env_str("ALERT_ENV", "local").strip()
# Retention (docs/ops/compliance.md): raw provider callbacks hold personal data; done outbox rows are
# delivery bookkeeping (dead ones are kept: they are action items until requeued or resolved by hand).
# Purged nightly in batches (core.purge_outbox, integrations.purge_webhook_inbox).
# 180 days: customer contract §6 item 11 ("180-day retention, C4") and decision T13.
WEBHOOK_INBOX_RETENTION_DAYS = env_bounded_int("WEBHOOK_INBOX_RETENTION_DAYS", 180, minimum=1, maximum=3650)
OUTBOX_RETENTION_DAYS = env_bounded_int("OUTBOX_RETENTION_DAYS", 30, minimum=1, maximum=3650)
# First-party analytics events (analytics.purge_events, nightly): kept this long, then deleted in batches.
ANALYTICS_RETENTION_DAYS = env_bounded_int("ANALYTICS_RETENTION_DAYS", 180, minimum=1, maximum=3650)
RETENTION_BATCH_SIZE = env_bounded_int("RETENTION_BATCH_SIZE", 1000, minimum=100, maximum=10000)
# A deferred outbox message (outbox.RetryLater) of a topic that declares no window of its own counts as stuck
# once it has been deferred for this long (billz.push_sale declares BILLZ_SHIFT_RETRY_MAX_HOURS).
OUTBOX_DEFERRAL_WINDOW_HOURS = env_bounded_int("OUTBOX_DEFERRAL_WINDOW_HOURS", 24, minimum=1, maximum=7 * 24)
# Nightly consistency report (reporting.consistency_report, 03:40 Tashkent): thresholds of the checks K1-K6,
# the sample of ids each check reports and the look-back of the checks that read history (K1, K2).
CONSISTENCY_SAMPLE_SIZE = env_bounded_int("CONSISTENCY_SAMPLE_SIZE", 20, minimum=1, maximum=200)
CONSISTENCY_LOOKBACK_DAYS = env_bounded_int("CONSISTENCY_LOOKBACK_DAYS", 7, minimum=1, maximum=90)
CONSISTENCY_BILLZ_SALE_MINUTES = env_bounded_int(
    "CONSISTENCY_BILLZ_SALE_MINUTES", 120, minimum=1, maximum=10080
)
CONSISTENCY_PAYMENT_PENDING_MINUTES = env_bounded_int(
    "CONSISTENCY_PAYMENT_PENDING_MINUTES", 60, minimum=1, maximum=10080
)
CONSISTENCY_REFUND_OPEN_HOURS = env_bounded_int("CONSISTENCY_REFUND_OPEN_HOURS", 24, minimum=1, maximum=720)
CONSISTENCY_SHIPMENT_MINUTES = env_bounded_int("CONSISTENCY_SHIPMENT_MINUTES", 60, minimum=1, maximum=10080)
CONSISTENCY_PARCEL_UNTRACKED_HOURS = env_bounded_int(
    "CONSISTENCY_PARCEL_UNTRACKED_HOURS", 48, minimum=1, maximum=720
)
CONSISTENCY_LATE_CAPTURE_HOURS = env_bounded_int("CONSISTENCY_LATE_CAPTURE_HOURS", 24, minimum=1, maximum=720)
CONSISTENCY_OUTBOX_DEAD_HOURS = env_bounded_int("CONSISTENCY_OUTBOX_DEAD_HOURS", 24, minimum=1, maximum=720)
CONSISTENCY_OUTBOX_OVERDUE_MINUTES = env_bounded_int(
    "CONSISTENCY_OUTBOX_OVERDUE_MINUTES", 60, minimum=1, maximum=10080
)
