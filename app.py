import os, sqlite3, secrets
from functools import wraps
from flask import (Flask, g, render_template, request, redirect, url_for,
                   session, flash, abort, send_file)
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "db.sqlite")
PDF = os.path.join(BASE, "interview_details.pdf")
app = Flask(__name__)
app.secret_key = secrets.token_hex(16)

SCHEMA = """
CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE, password TEXT, role TEXT,
 phone TEXT DEFAULT '', skills TEXT DEFAULT '', education TEXT DEFAULT '', experience TEXT DEFAULT '');
CREATE TABLE jobs(id INTEGER PRIMARY KEY, employer_id INTEGER, title TEXT, company TEXT, location TEXT,
 salary TEXT, description TEXT, status TEXT DEFAULT 'Open');
CREATE TABLE applications(id INTEGER PRIMARY KEY, job_id INTEGER, user_id INTEGER, status TEXT DEFAULT 'Applied',
 interview_date TEXT, interview_time TEXT, venue TEXT, UNIQUE(job_id, user_id));
"""
SELECT = """SELECT a.*, u.name, u.email, u.phone, u.skills, u.education, u.experience,
 j.title, j.company, j.location, j.employer_id FROM applications a
 JOIN users u ON u.id=a.user_id JOIN jobs j ON j.id=a.job_id """

def init_db():
    if os.path.exists(DB):
        return
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    pw = generate_password_hash("pass123")
    con.executemany("INSERT INTO users(name,email,password,role,skills,education,experience) VALUES(?,?,?,?,?,?,?)", [
        ("TechNova HR", "hr@technova.com", pw, "employer", "", "", ""),
        ("CloudNine HR", "hr@cloudnine.com", pw, "employer", "", "", ""),
        ("Asha Kulkarni", "asha@mail.com", pw, "seeker", "Python, Flask, SQL", "BCA", "Fresher"),
        ("Rahul Desai", "rahul@mail.com", pw, "seeker", "HTML, CSS, JavaScript", "BCA", "1 year"),
        ("Neha Patil", "neha@mail.com", pw, "seeker", "Excel, SQL, Power BI", "MCA", "2 years")])
    con.executemany("INSERT INTO jobs(employer_id,title,company,location,salary,description) VALUES(?,?,?,?,?,?)", [
        (1, "Python Developer", "TechNova", "Bengaluru", "₹4-6 LPA", "Build Flask APIs and work with SQL."),
        (1, "Frontend Developer", "TechNova", "Pune", "₹3-5 LPA", "Create responsive Bootstrap interfaces."),
        (2, "Data Analyst", "CloudNine", "Belagavi", "₹4-5 LPA", "Prepare reports and dashboards."),
        (2, "Support Engineer", "CloudNine", "Hubballi", "₹2.5-3.5 LPA", "Help customers solve technical issues.")])
    con.executemany("INSERT INTO applications(job_id,user_id,status,interview_date,interview_time,venue) VALUES(?,?,?,?,?,?)", [
        (1, 3, "Selected", "2027-01-11", "10:30", "TechNova Office, Bengaluru"),
        (2, 4, "Applied", None, None, None), (3, 5, "Applied", None, None, None),
        (1, 4, "Rejected", None, None, None)])
    con.commit()
    con.close()

def q(sql, args=(), one=False):
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    rows = g.db.execute(sql, args).fetchall()
    g.db.commit()
    return (rows[0] if rows else None) if one else rows

@app.teardown_appcontext
def close_db(_):
    if "db" in g:
        g.db.close()

@app.before_request
def csrf():
    session.setdefault("token", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("token") != session["token"]:
        abort(400)

def login_required(role=None):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **k):
            if "uid" not in session:
                flash("Please log in first.", "warning")
                return redirect(url_for("login"))
            if role and session["role"] != role:
                abort(403)
            return f(*a, **k)
        return wrapper
    return deco

@app.route("/")
def index():
    stats = q("""SELECT (SELECT COUNT(*) FROM jobs WHERE status='Open') jobs,
        (SELECT COUNT(*) FROM users WHERE role='seeker') seekers,
        (SELECT COUNT(*) FROM users WHERE role='employer') employers""", one=True)
    return render_template("index.html", stats=stats)

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        name, email = f["name"].strip(), f["email"].strip().lower()
        if not name or not email or len(f["password"]) < 6 or f["role"] not in ("seeker", "employer"):
            flash("Fill all fields. Password needs 6+ characters.", "danger")
        else:
            try:
                q("INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)",
                  (name, email, generate_password_hash(f["password"]), f["role"]))
                flash("Account created. Please log in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That email is already registered.", "danger")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = q("SELECT * FROM users WHERE email=?", (request.form["email"].strip().lower(),), True)
        if u and check_password_hash(u["password"], request.form["password"]):
            session.clear()
            session.update(uid=u["id"], name=u["name"], role=u["role"])
            return redirect(url_for("home"))
        flash("Wrong email or password.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/home")
@login_required()
def home():
    s = request.args.get("q", "").strip()
    loc = request.args.get("location", "").strip()
    sql = "SELECT * FROM jobs WHERE (title LIKE ? OR company LIKE ? OR description LIKE ?) AND location LIKE ?"
    args = [f"%{s}%"] * 3 + [f"%{loc}%"]
    if session["role"] == "employer":
        sql += " AND employer_id=?"
        args.append(session["uid"])
    else:
        sql += " AND status='Open'"
    return render_template("home.html", jobs=q(sql + " ORDER BY id DESC", args))

@app.route("/add", methods=["GET", "POST"])
@app.route("/edit/<int:jid>", methods=["GET", "POST"])
@login_required("employer")
def add(jid=None):
    job = q("SELECT * FROM jobs WHERE id=? AND employer_id=?", (jid, session["uid"]), True) if jid else None
    if jid and not job:
        abort(404)
    if request.method == "POST":
        keys = ("title", "company", "location", "salary", "description", "status")
        vals = [request.form[k].strip() for k in keys]
        if jid:
            q("UPDATE jobs SET title=?,company=?,location=?,salary=?,description=?,status=? WHERE id=?", vals + [jid])
        else:
            q("INSERT INTO jobs(title,company,location,salary,description,status,employer_id) VALUES(?,?,?,?,?,?,?)",
              vals + [session["uid"]])
        flash("Vacancy saved.", "success")
        return redirect(url_for("home"))
    return render_template("add.html", job=job)

@app.route("/job/<int:jid>", methods=["GET", "POST"])
@login_required()
def view(jid):
    job = q("SELECT * FROM jobs WHERE id=?", (jid,), True) or abort(404)
    if request.method == "POST":
        if session["role"] != "seeker" or job["status"] != "Open":
            abort(403)
        q("INSERT OR IGNORE INTO applications(job_id,user_id) VALUES(?,?)", (jid, session["uid"]))
        flash("Application sent.", "success")
        return redirect(url_for("view", jid=jid))
    mine = q("SELECT * FROM applications WHERE job_id=? AND user_id=?", (jid, session["uid"]), True)
    owner = job["employer_id"] == session["uid"]
    applicants = q(SELECT + "WHERE a.job_id=?", (jid,)) if owner else []
    return render_template("view.html", job=job, mine=mine, owner=owner, applicants=applicants)

@app.route("/application/<int:aid>", methods=["POST"])
@login_required("employer")
def decide(aid):
    a = q(SELECT + "WHERE a.id=? AND j.employer_id=?", (aid, session["uid"]), True) or abort(404)
    f = request.form
    status = f["status"]
    if status not in ("Applied", "Selected", "Rejected"):
        abort(400)
    if status == "Selected" and not (f["date"] and f["time"] and f["venue"].strip()):
        flash("Enter the interview date, time and venue.", "danger")
    else:
        q("UPDATE applications SET status=?,interview_date=?,interview_time=?,venue=? WHERE id=?",
          (status, f["date"], f["time"], f["venue"].strip(), aid))
        flash("Status updated.", "success")
    return redirect(url_for("view", jid=a["job_id"]))

@app.route("/letter/<int:aid>")
@login_required("seeker")
def letter(aid):
    a = q(SELECT + "WHERE a.id=? AND a.user_id=? AND a.status='Selected'",
          (aid, session["uid"]), True) or abort(404)
    c = canvas.Canvas(PDF, pagesize=A4)
    w, h = A4
    c.setFillColorRGB(.07, .09, .23)
    c.rect(0, h - 100, w, 100, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 22)
    c.drawString(50, h - 62, "Interview Call Letter")
    c.setFillColorRGB(0, 0, 0)
    y = h - 150
    for line in [f"Dear {a['name']},", "",
                 f"You have been selected for an interview at {a['company']}.", "",
                 f"Position: {a['title']}", f"Date: {a['interview_date']}",
                 f"Time: {a['interview_time']}", f"Venue: {a['venue']}", "",
                 "Please bring your resume, a photo ID and your certificates.", "",
                 "Regards,", f"HR Team, {a['company']}"]:
        c.setFont("Helvetica", 12)
        c.drawString(50, y, line)
        y -= 22
    c.save()
    return send_file(PDF, as_attachment=True)

@app.route("/profile", methods=["GET", "POST"])
@login_required()
def profile():
    if request.method == "POST":
        keys = ("name", "phone", "skills", "education", "experience")
        vals = [request.form.get(k, "").strip() for k in keys]
        q("UPDATE users SET name=?,phone=?,skills=?,education=?,experience=? WHERE id=?", vals + [session["uid"]])
        session["name"] = vals[0]
        flash("Profile saved.", "success")
        return redirect(url_for("profile"))
    return render_template("profile.html", u=q("SELECT * FROM users WHERE id=?", (session["uid"],), True))

@app.route("/dashboard")
@login_required()
def dashboard():
    col = "j.employer_id" if session["role"] == "employer" else "a.user_id"
    rows = q(SELECT + f"WHERE {col}=?", (session["uid"],))
    status = {s: sum(r["status"] == s for r in rows) for s in ("Applied", "Selected", "Rejected")}
    per_job = {}
    for r in rows:
        key = f"{r['title']} ({r['company']})"
        per_job[key] = per_job.get(key, 0) + 1
    return render_template("dashboard.html", rows=rows, status=status, per_job=per_job)

init_db()
if __name__ == "__main__":
    app.run(debug=True)