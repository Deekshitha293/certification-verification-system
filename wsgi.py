"""WSGI entry point for Linux servers: `gunicorn -c gunicorn.conf.py wsgi:app`.
On a laptop or Windows PC use `python run.py` instead."""

from certverify import create_app
from certverify.config import load_dotenv

load_dotenv()
app = create_app()
