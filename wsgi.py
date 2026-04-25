"""
wsgi.py — Production entry point for Gunicorn
Render.com will use this file to start the server.

Start command on Render:
  gunicorn wsgi:app
"""

from app import app

if __name__ == "__main__":
    app.run()
