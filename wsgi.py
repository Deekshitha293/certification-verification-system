"""WSGI entry point: `gunicorn wsgi:app`."""

from certverify import create_app

app = create_app()

if __name__ == "__main__":  # local development only; use gunicorn in production
    app.run(host="127.0.0.1", port=5000, debug=False)
