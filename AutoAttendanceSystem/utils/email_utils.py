import smtplib
from email.message import EmailMessage
from config import Config


def _send_via_smtp(recipient_email, subject, body):
    """
    Internal helper: sends an email via SMTP.
    Raises exceptions on failure.
    """
    if not recipient_email:
        raise ValueError("Recipient email is empty.")
    if not Config.MAIL_USERNAME or not Config.MAIL_PASSWORD:
        raise ValueError("SMTP credentials are not configured.")

    msg = EmailMessage()
    msg.set_content(body)
    msg['Subject'] = subject
    msg['From'] = Config.MAIL_USERNAME
    msg['To'] = recipient_email

    server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
    server.ehlo()
    if Config.MAIL_USE_TLS:
        server.starttls()
        server.ehlo()
    server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
    server.send_message(msg)
    server.quit()


def send_attendance_report(student_name, percentage, recipient_email):
    """
    Sends an attendance percentage report to a recipient email.
    """
    subject = f"Attendance Report for {student_name}"
    body = (
        f"Dear Parent/Guardian,\n\n"
        f"This is an automated message from the AutoAttendance System.\n\n"
        f"Student: {student_name}\n"
        f"Current Attendance: {percentage:.2f}%\n\n"
        f"If attendance falls below 75%, the student may face academic consequences.\n"
        f"Please reach out to the school administration for any questions.\n\n"
        f"Regards,\nAutoAttendance System"
    )

    print(f"[EMAIL] Sending attendance report to: {recipient_email}")
    try:
        _send_via_smtp(recipient_email, subject, body)
        print(f"[EMAIL] Successfully sent to {recipient_email}")
        return True, "Email sent successfully."
    except Exception as e:
        print(f"[EMAIL ERROR] Failed to send to {recipient_email}: {e}")
        return False, str(e)


def send_custom_email(recipient_email, subject, body):
    """
    Sends a custom message via SMTP.
    Used by the Mail Center.
    """
    print(f"[EMAIL] Sending custom email to: {recipient_email} | Subject: {subject}")
    try:
        _send_via_smtp(recipient_email, subject, body)
        print(f"[EMAIL] Successfully sent to {recipient_email}")
        return True, "Email sent successfully."
    except Exception as e:
        print(f"[EMAIL ERROR] Failed to send to {recipient_email}: {e}")
        return False, str(e)
