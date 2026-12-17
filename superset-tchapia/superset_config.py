import os

from sqlalchemy.engine import URL

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = URL.create(
    "postgresql+psycopg2", username="superset", password=os.environ["SUPERSET_DB_PASSWORD"],
    host="metadados", port=5432, database="superset",
).render_as_string(hide_password=False)
APP_NAME = "Indicadores do TchapIA"
SESSION_COOKIE_HTTPONLY = True
