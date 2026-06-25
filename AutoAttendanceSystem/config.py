import os

class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "secret")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "mysql+pymysql://root:70325@localhost/AUTOATTENDANCE")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Email Settings defaults
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() in ["true", "on", "1"]
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "projectautoattendance@gmail.com")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "zrqg pksd gllw vmms")
