"""
WSGI entrypoint for production hosts (PythonAnywhere, gunicorn, uWSGI).
Imports the Flask app and runs schema init once on process start.
"""

import db
from app import app as application  # PythonAnywhere/gunicorn look for `application`

db.init_db()

if __name__ == "__main__":
    application.run()
