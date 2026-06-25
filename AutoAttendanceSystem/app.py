import os
import cv2
import pickle
import face_recognition
import csv
import io
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, Response, jsonify
from flask_login import LoginManager, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash

from models import db, User, Student, Attendance, SentEmail, Report
from config import Config
from utils.face_utils import gen_frames, set_camera_stop, global_stats
from utils.email_utils import send_attendance_report, send_custom_email
import base64

app = Flask(__name__)
app.config.from_object(Config)

db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# 🔐 LOGIN
@app.route("/", methods=["GET","POST"])
def login():
    if current_user.is_authenticated:
        if current_user.role == "teacher":
            return redirect(url_for("dashboard"))
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        user = User.query.filter_by(username=username).first()
        
        if user and check_password_hash(user.password, password):
            login_user(user)
            if user.role == "teacher":
                return redirect(url_for("dashboard"))
            elif user.role == "student":
                return redirect(url_for("student_dashboard"))
        else:
            flash("Invalid username or password! Please try again.", "error")
            
    return render_template("login.html")


# 🔐 REGISTER
@app.route("/register", methods=["GET","POST"])
def register():
    if current_user.is_authenticated:
        if current_user.role == "teacher":
            return redirect(url_for("dashboard"))
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        
        if User.query.filter_by(username=username).first():
            flash("Username already exists! Please login.", "error")
        else:
            new_teacher = User(username=username, password=generate_password_hash(password), role="teacher")
            db.session.add(new_teacher)
            db.session.commit()
            flash("Teacher account created successfully! You can now login.", "success")
            return redirect(url_for("login"))

    return render_template("register.html")
# 📊 TEACHER DASHBOARD
@app.route("/dashboard")
@login_required
def dashboard():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    
    students = Student.query.all()
    total_students = len(students)
    
    # Calculate Total Operational Days
    total_days = db.session.query(Attendance.date).distinct().count()
    
    # Calculate Student Stats
    student_stats = []
    total_percentage_sum = 0
    low_attendance_count = 0
    
    for s in students:
        attended = Attendance.query.filter_by(name=s.name).count()
        percentage = (attended / total_days * 100) if total_days > 0 else 0
        percentage = round(percentage, 2)
        
        status = "Good"
        if percentage < 50:
            status = "Low"
            low_attendance_count += 1
        elif percentage < 75:
            status = "Average"
            
        student_stats.append({
            'student': s,
            'attended': attended,
            'percentage': percentage,
            'status': status
        })
        total_percentage_sum += percentage
        
    avg_attendance = round(total_percentage_sum / total_students, 2) if total_students > 0 else 0

    # Weekly Stats (Last 5 Days)
    distinct_dates_query = db.session.query(Attendance.date).distinct().order_by(Attendance.date.desc()).limit(5).all()
    distinct_dates = [d[0] for d in reversed(distinct_dates_query)]
    
    weekly_labels = distinct_dates
    weekly_data = []
    for d in distinct_dates:
        count = Attendance.query.filter_by(date=d).count()
        weekly_data.append(count)

    # Today's Distribution
    today_str = datetime.now().strftime("%Y-%m-%d")
    present_today = Attendance.query.filter_by(date=today_str).count()
    absent_today = max(0, total_students - present_today)
    
    # Recent Activity
    recent_activity = Attendance.query.order_by(Attendance.id.desc()).limit(6).all()
        
    return render_template("dashboard.html", 
                           student_stats=student_stats, 
                           total_days=total_days,
                           total_students=total_students,
                           avg_attendance=avg_attendance,
                           low_attendance_count=low_attendance_count,
                           weekly_labels=weekly_labels,
                           weekly_data=weekly_data,
                           present_today=present_today,
                           absent_today=absent_today,
                           now=datetime.now(),
                           recent_activity=recent_activity)


# 📄 EXPORT CSV
@app.route("/export_csv")
@login_required
def export_csv():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
        
    students = Student.query.all()
    total_days = db.session.query(Attendance.date).distinct().count()
    
    output = io.StringIO()
    writer = csv.writer(output)
    
    # Write Header
    writer.writerow(["Roll Number", "Name", "Section", "Student Email", "Parent Email", "Days Attended", "Total Operational Days", "Attendance Percentage"])
    
    for s in students:
        attended = Attendance.query.filter_by(name=s.name).count()
        percentage = round((attended / total_days * 100) if total_days > 0 else 0, 2)
        writer.writerow([s.roll_no, s.name, s.section, s.student_email, s.parent_email, attended, total_days, f"{percentage}%"])
        
    encoded_csv = output.getvalue().encode('utf-8-sig') # UTF-8 with BOM for Excel compatibility
    
    return Response(
        encoded_csv,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=attendance_report.csv"}
    )

# 🔄 RESET ATTENDANCE
@app.route("/reset_attendance", methods=["POST"])
@login_required
def reset_attendance():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
        
    try:
        # Delete all records in the Attendance table
        db.session.query(Attendance).delete()
        db.session.commit()
        # Clear the internal FaceProcessor cache by resetting the marked tracker on next start
        flash("All attendance records have been permanently cleared.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error resetting attendance: {str(e)}", "danger")
        
    return redirect(url_for("dashboard"))

# 🎓 STUDENT DASHBOARD
@app.route("/student_dashboard")
@login_required
def student_dashboard():
    if current_user.role != "student":
        return redirect(url_for("dashboard"))
    
    # Calculate Total Operational Days
    total_days = db.session.query(Attendance.date).distinct().count()
    
    # Get personal records
    records = Attendance.query.filter_by(name=current_user.username).order_by(Attendance.id.desc()).all()
    attended_count = len(records)
    
    percentage = (attended_count / total_days * 100) if total_days > 0 else 0
    percentage = round(percentage, 2)
    
    return render_template("student_dashboard.html", 
                           records=records, 
                           total_days=total_days, 
                           attended_count=attended_count,
                           percentage=percentage)


# 👨‍🎓 ADD STUDENT
@app.route("/add_student", methods=["GET","POST"])
@login_required
def add_student():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        roll_no = request.form["roll_no"]
        name = request.form["name"]
        section = request.form["section"]
        student_email = request.form.get("student_email", "")
        parent_email = request.form.get("parent_email", "")
        
        # Create student user account automatically
        if not User.query.filter_by(username=name).first():
            # Password defaults to roll_no for student login
            new_user = User(username=name, password=generate_password_hash(roll_no), role="student")
            db.session.add(new_user)
            
        image_file = request.files.get("image")
        cap_front = request.form.get("captured_image_front")
        cap_left = request.form.get("captured_image_left")
        cap_right = request.form.get("captured_image_right")
        
        has_cam = cap_front or cap_left or cap_right
        
        if (not image_file or image_file.filename == "") and not has_cam:
            flash("Please either upload a file or capture at least one photo from the webcam.", "error")
            return redirect(request.url)
        
        if not os.path.exists("dataset"):
            os.makedirs("dataset")

        saved_paths = []
        if image_file and image_file.filename != "":
            filename = f"{roll_no}_{name}.jpg"
            path = os.path.join("dataset", filename)
            image_file.save(path)
            saved_paths.append(path)
        else:
            # Process up to 3 captures (Front, Left, Right)
            for cam_data, suffix in [(cap_front, "front"), (cap_left, "left"), (cap_right, "right")]:
                if cam_data:
                    header, encoded = cam_data.split(",", 1)
                    raw_data = base64.b64decode(encoded)
                    path = os.path.join("dataset", f"{roll_no}_{name}_{suffix}.jpg")
                    with open(path, "wb") as f:
                        f.write(raw_data)
                    saved_paths.append(path)

        # 🔥 FACE ENCODING
        data = {"encodings": [], "names": []}
        if os.path.exists("encodings.pkl"):
            with open("encodings.pkl", "rb") as f:
                data = pickle.load(f)

        valid_faces = 0
        for p in saved_paths:
            try:
                img = face_recognition.load_image_file(p)
                encs = face_recognition.face_encodings(img)
                if len(encs) > 0:
                    data["encodings"].append(encs[0])
                    data["names"].append(name)
                    valid_faces += 1
            except Exception as e:
                print(f"Failed to encode image {p}: {e}")

        if valid_faces == 0:
            flash("No faces detected in the provided images! Please try again in better lighting.", "error")
            return redirect(request.url)

        with open("encodings.pkl", "wb") as f:
            pickle.dump(data, f)

        # Link first image to DB record visually
        main_path = saved_paths[0] if saved_paths else ""

        student = Student(
            roll_no=roll_no,
            name=name,
            section=section,
            student_email=student_email,
            parent_email=parent_email,
            image_path=main_path
        )

        db.session.add(student)
        db.session.commit()

        flash(f"Student {name} registered successfully! They can login using password: {roll_no}", "success")
        return redirect("/dashboard")

    return render_template("add_student.html")

# 👨‍🎓 DELETE STUDENT
@app.route("/delete_student/<int:student_id>", methods=["POST"])
@login_required
def delete_student(student_id):
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    
    student = Student.query.get_or_404(student_id)
    name = student.name
    
    # 1. Delete Student
    db.session.delete(student)
    
    # 2. Delete linked User account
    linked_user = User.query.filter_by(username=name).first()
    if linked_user:
        db.session.delete(linked_user)
        
    # 3. Clean up dataset image
    if student.image_path and os.path.exists(student.image_path):
        try:
            os.remove(student.image_path)
        except OSError:
            pass
        
    # 4. Remove from encodings.pkl
    if os.path.exists("encodings.pkl"):
        with open("encodings.pkl", "rb") as f:
            data = pickle.load(f)
            
        if name in data["names"]:
            indices_to_remove = [i for i, x in enumerate(data["names"]) if x == name]
            for i in sorted(indices_to_remove, reverse=True):
                del data["names"][i]
                del data["encodings"][i]
                
            with open("encodings.pkl", "wb") as f:
                pickle.dump(data, f)
                
    db.session.commit()
    flash(f"Student {name} has been completely removed.", "success")
    return redirect(url_for("dashboard"))


# 👨‍🎓 EDIT STUDENT
@app.route("/edit_student/<int:student_id>", methods=["GET", "POST"])
@login_required
def edit_student(student_id):
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))

    student = Student.query.get_or_404(student_id)
    old_name = student.name
    
    if request.method == "POST":
        roll_no = request.form["roll_no"]
        name = request.form["name"]
        section = request.form["section"]
        student_email = request.form.get("student_email", "")
        parent_email = request.form.get("parent_email", "")
        
        # 1. Update User account if name changed
        if name != old_name:
            user = User.query.filter_by(username=old_name).first()
            if user:
                user.username = name
                # Keep existing password or reset to new roll_no if desired?
                # Usually we just keep it or update if roll_no changed too
                user.password = generate_password_hash(roll_no) 

        # 2. Handle image updates (Optional)
        image_file = request.files.get("image")
        cap_front = request.form.get("captured_image_front")
        cap_left = request.form.get("captured_image_left")
        cap_right = request.form.get("captured_image_right")
        
        new_images = []
        if image_file and image_file.filename != "":
            filename = f"{roll_no}_{name}.jpg"
            path = os.path.join("dataset", filename)
            image_file.save(path)
            new_images.append(path)
        elif cap_front or cap_left or cap_right:
            for cam_data, suffix in [(cap_front, "front"), (cap_left, "left"), (cap_right, "right")]:
                if cam_data:
                    header, encoded = cam_data.split(",", 1)
                    raw_data = base64.b64decode(encoded)
                    path = os.path.join("dataset", f"{roll_no}_{name}_{suffix}.jpg")
                    with open(path, "wb") as f:
                        f.write(raw_data)
                    new_images.append(path)

        # 3. Rename old images if name/roll changed and no new images provided
        if not new_images and (name != old_name or roll_no != student.roll_no):
            base_old = f"{student.roll_no}_{old_name}"
            base_new = f"{roll_no}_{name}"
            import glob
            for fpath in glob.glob(os.path.join("dataset", f"{base_old}*")):
                new_fpath = fpath.replace(base_old, base_new)
                try:
                    os.rename(fpath, new_fpath)
                    if fpath == student.image_path:
                        student.image_path = new_fpath
                except OSError:
                    pass
                
            # Update encodings.pkl names
            if os.path.exists("encodings.pkl"):
                with open("encodings.pkl", "rb") as f:
                    data = pickle.load(f)
                
                data["names"] = [name if x == old_name else x for x in data["names"]]
                
                with open("encodings.pkl", "wb") as f:
                    pickle.dump(data, f)
        
        # 4. If new images PROVIDED, re-encode
        if new_images:
            if os.path.exists("encodings.pkl"):
                with open("encodings.pkl", "rb") as f:
                    data = pickle.load(f)
                
                # Remove OLD encodings for this name
                indices_to_remove = [i for i, x in enumerate(data["names"]) if x == old_name]
                for i in sorted(indices_to_remove, reverse=True):
                    del data["names"][i]
                    del data["encodings"][i]
                
                # Add NEW encodings
                for p in new_images:
                    try:
                        img = face_recognition.load_image_file(p)
                        encs = face_recognition.face_encodings(img)
                        if len(encs) > 0:
                            data["encodings"].append(encs[0])
                            data["names"].append(name)
                    except Exception as e:
                        print(f"Failed to encode: {e}")
                
                with open("encodings.pkl", "wb") as f:
                    pickle.dump(data, f)
            
            # Update image path in DB
            student.image_path = new_images[0]

        # 5. Update DB record
        student.roll_no = roll_no
        student.name = name
        student.section = section
        student.student_email = student_email
        student.parent_email = parent_email
        
        db.session.commit()
        flash(f"Student {name} updated successfully!", "success")
        return redirect(url_for("dashboard"))

    return render_template("edit_student.html", student=student)


@app.route("/stop_camera")
@login_required
def stop_camera():
    set_camera_stop(True)
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    # We delay slightly if needed, but simple redirect is usually fine
    return redirect(url_for("dashboard"))

# 🎥 START ATTENDANCE
@app.route("/start")
@login_required
def start():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    duration = request.args.get("duration", 0)
    return render_template("start_attendance.html", duration=duration)

@app.route("/video_feed")
@login_required
def video_feed():
    if current_user.role != "teacher":
        return "Unauthorized", 401
    duration = request.args.get("duration", type=int, default=0)
    mode = request.args.get("mode", default="performance")
    return Response(gen_frames(app, db, Attendance, duration, mode), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route("/api/stats")
@login_required
def api_stats():
    return jsonify(global_stats)


# 📧 MAIL SYSTEM
@app.route("/mail")
@login_required
def mail_workspace():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    
    history = SentEmail.query.order_by(SentEmail.id.desc()).limit(15).all()
    return render_template("mail.html", history=history)

@app.route("/send-email", methods=["POST"])
@login_required
def api_send_email():
    if current_user.role != "teacher":
        return jsonify({"success": False, "message": "Unauthorized"}), 401
    
    recipient = request.form.get("recipient")
    subject = request.form.get("subject")
    message = request.form.get("message")
    
    if not recipient or not subject or not message:
        return jsonify({"success": False, "message": "Missing required fields"}), 400
    
    success, msg = send_custom_email(recipient, subject, message)
    if success:
        new_mail = SentEmail(recipient=recipient, subject=subject, body=message)
        db.session.add(new_mail)
        db.session.commit()
        return jsonify({"success": True, "message": "Email sent successfully!"})
    else:
        return jsonify({"success": False, "message": msg}), 500


# 📊 REPORTS SYSTEM
@app.route("/reports")
@login_required
def reports_dashboard():
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    
    all_reports = Report.query.order_by(Report.id.desc()).all()
    return render_template("reports.html", reports=all_reports)

@app.route("/generate-report", methods=["POST"])
@login_required
def generate_report():
    if current_user.role != "teacher":
        return jsonify({"success": False, "message": "Unauthorized"}), 401
    
    try:
        today_str = datetime.now().strftime("%Y-%m-%d")
        title = f"Attendance Summary - {today_str}"
        
        # Simple Logic: Summary of today's attendance
        present_count = Attendance.query.filter_by(date=today_str).count()
        total_students = Student.query.count()
        
        new_report = Report(
            title=title,
            status="Generated",
            report_type="Internal Summary"
        )
        db.session.add(new_report)
        db.session.commit()
        
        return jsonify({
            "success": True, 
            "message": "Report generated successfully!",
            "report": {
                "id": new_report.id,
                "title": new_report.title,
                "date": new_report.date_generated.strftime("%Y-%m-%d"),
                "status": new_report.status
            }
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/send_report/<int:student_id>", methods=["POST"])
@login_required
def send_report(student_id):
    if current_user.role != "teacher":
        return redirect(url_for("student_dashboard"))
    
    student = Student.query.get_or_404(student_id)
    total_days = db.session.query(Attendance.date).distinct().count()
    attended = Attendance.query.filter_by(name=student.name).count()
    percentage = (attended / total_days * 100) if total_days > 0 else 0

    recipient = student.student_email or student.parent_email
    if not recipient:
        flash(f"No email configured for {student.name}", "error")
        return redirect(url_for('dashboard'))

    success, msg = send_attendance_report(student.name, percentage, recipient)
    if success:
        flash(f"Report sent for {student.name}", "success")
    else:
        flash(f"Failed to send report for {student.name}: {msg}", "error")
        
    return redirect(url_for('dashboard'))

# 🚪 LOGOUT
@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect("/")

@app.cli.command("init-db")
def init_db():
    db.create_all()
    # Create admin teacher
    if not User.query.filter_by(username="admin").first():
        teacher = User(username="admin", password=generate_password_hash("admin"), role="teacher")
        db.session.add(teacher)
        print("Admin user created: username='admin', password='admin'")
    
    db.session.commit()
    print("Database initialization complete.")

# 🏁 RUN
if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        # Initialize default admin if not exists
        if not User.query.filter_by(username="admin").first():
            teacher = User(username="admin", password=generate_password_hash("admin"), role="teacher")
            db.session.add(teacher)
            db.session.commit()
            print("Default admin created: 'admin'/'admin'")
    app.run(debug=True)