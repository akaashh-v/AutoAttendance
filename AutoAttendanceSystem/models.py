from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin

db = SQLAlchemy()

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True)
    password = db.Column(db.String(200))
    role = db.Column(db.String(20))  # teacher or student

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    roll_no = db.Column(db.String(50))
    name = db.Column(db.String(100))
    section = db.Column(db.String(50))
    student_email = db.Column(db.String(120))
    parent_email = db.Column(db.String(120))
    image_path = db.Column(db.String(200))

class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    date = db.Column(db.String(20))
    time = db.Column(db.String(20))

class SentEmail(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    recipient = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=db.func.now())

class Report(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    date_generated = db.Column(db.DateTime, default=db.func.now())
    status = db.Column(db.String(50), default="Generated") # Generated/Pending
    file_path = db.Column(db.String(255))
    report_type = db.Column(db.String(50)) # e.g. Attendance Summary