"""Production WSGI entry point for CognitivePath.

Usage examples:
  Linux/macOS:  gunicorn -w 2 -b 127.0.0.1:8000 wsgi:app
  Windows:      waitress-serve --listen=127.0.0.1:8000 wsgi:app
"""

from app import app  # noqa: F401
