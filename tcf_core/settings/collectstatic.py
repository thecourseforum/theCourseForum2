from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]

SECRET_KEY = "collectstatic"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
]

STATICFILES_DIRS = [BASE_DIR / "tcf_website" / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STATIC_URL = "http://localhost:8081/"
STORAGES = {
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
    },
}
