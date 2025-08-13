import os
from flask import Flask, g, render_template, request, redirect, url_for, flash
from pymongo import MongoClient
from bson.objectid import ObjectId
from datetime import datetime

app = Flask(__name__)
# If you want flash messages, keep a secret key; else remove it
app.config['SECRET_KEY'] = os.environ.get("SECRET_KEY", "dev-secret-key")
# Your MongoDB URI (replace <username> and <password>)
app.config['MONGO_URI'] = "mongodb+srv://mukesh:mukesh2198@cluster1.fcajjlf.mongodb.net/?retryWrites=true&w=majority&appName=Cluster1"
DB_NAME = "fitness"  # explicitly define your database

# ---------- DB Helpers ----------
def get_db():
    if 'db' not in g:
        client = MongoClient(app.config['MONGO_URI'])
        g.db = client[DB_NAME]  # explicitly select the database
    return g.db

@app.teardown_appcontext
def close_db(_=None):
    db = g.pop('db', None)
    if db is not None:
        db.client.close()

def init_db():
    db = get_db()
    # Seed classes if none exist
    if db.classes.count_documents({}) == 0:
        db.classes.insert_many([
            {"name": "Sunrise HIIT", "capacity": 12, "start_time": datetime(2025,8,14,6,30)},
            {"name": "Power Yoga", "capacity": 18, "start_time": datetime(2025,8,14,7,30)},
            {"name": "Spin Surge", "capacity": 16, "start_time": datetime(2025,8,14,18,0)},
            {"name": "BoxFit", "capacity": 14, "start_time": datetime(2025,8,15,19,0)},
        ])

def promote_waitlist(db, class_id):
    cls = db.classes.find_one({"_id": ObjectId(class_id)})
    if not cls:
        return
    confirmed_count = db.bookings.count_documents({
        "class_id": ObjectId(class_id),
        "status": {"$in": ["confirmed", "attended"]}
    })
    if confirmed_count >= cls["capacity"]:
        return
    candidate = db.bookings.find_one(
        {"class_id": ObjectId(class_id), "status": "waitlist"},
        sort=[("created_at", 1)]
    )
    if candidate:
        db.bookings.update_one({"_id": candidate["_id"]}, {"$set": {"status": "confirmed"}})

# ---------- App lifecycle ----------
@app.before_request
def setup():
    if not hasattr(app, 'db_initialized'):
        init_db()
        app.db_initialized = True

# ---------- Routes ----------
@app.route("/")
def index():
    db = get_db()
    classes = []
    for c in db.classes.find().sort("start_time", 1):
        confirmed_count = db.bookings.count_documents({
            "class_id": c["_id"],
            "status": {"$in": ["confirmed", "attended"]}
        })
        wait_count = db.bookings.count_documents({
            "class_id": c["_id"],
            "status": "waitlist"
        })
        c.update({"confirmed_count": confirmed_count, "wait_count": wait_count})
        classes.append(c)
    return render_template("index.html", classes=classes)

@app.route("/book", methods=["POST"])
def book():
    user_name = request.form.get("user_name", "").strip()
    class_id = request.form.get("class_id")
    if not user_name or not class_id:
        flash("Please provide your name.", "error")
        return redirect(url_for("index"))

    db = get_db()
    exists = db.bookings.find_one({
        "class_id": ObjectId(class_id),
        "user_name": user_name,
        "status": {"$in": ["confirmed","waitlist","attended"]}
    })
    if exists:
        flash("You already have a booking for this class.", "warning")
        return redirect(url_for("index"))

    cls = db.classes.find_one({"_id": ObjectId(class_id)})
    confirmed_count = db.bookings.count_documents({
        "class_id": ObjectId(class_id),
        "status": {"$in": ["confirmed","attended"]}
    })

    status = "confirmed" if confirmed_count < cls["capacity"] else "waitlist"
    booking = {
        "class_id": ObjectId(class_id),
        "user_name": user_name,
        "status": status,
        "created_at": datetime.utcnow()
    }
    db.bookings.insert_one(booking)

    if status == "confirmed":
        flash("Booking confirmed! See you in class. 🎉", "success")
    else:
        waitlist_pos = db.bookings.count_documents({
            "class_id": ObjectId(class_id),
            "status": "waitlist",
            "created_at": {"$lte": booking["created_at"]}
        })
        flash(f"Class is full, you’re on the waitlist (position #{waitlist_pos}).", "info")
    return redirect(url_for("index"))

@app.route("/class/<class_id>")
def class_detail(class_id):
    db = get_db()
    c = db.classes.find_one({"_id": ObjectId(class_id)})
    if not c:
        flash("Class not found.", "error")
        return redirect(url_for("index"))

    confirmed = list(db.bookings.find({
        "class_id": ObjectId(class_id),
        "status": {"$in": ["confirmed","attended"]}
    }).sort("created_at", 1))

    waitlist = list(db.bookings.find({
        "class_id": ObjectId(class_id),
        "status": "waitlist"
    }).sort("created_at", 1))

    return render_template("class_detail.html", c=c, confirmed=confirmed, waitlist=waitlist)

@app.route("/class/<class_id>/cancel/<booking_id>", methods=["POST"])
def cancel_booking(class_id, booking_id):
    db = get_db()
    db.bookings.update_one(
        {"_id": ObjectId(booking_id), "class_id": ObjectId(class_id)},
        {"$set": {"status": "canceled"}}
    )
    promote_waitlist(db, class_id)
    flash("Booking canceled. Next waitlisted member promoted if available.", "success")
    return redirect(url_for("class_detail", class_id=class_id))

@app.route("/class/<class_id>/attendance", methods=["POST"])
def attendance(class_id):
    db = get_db()
    present_ids = set(request.form.getlist("present") or [])
    bookings = db.bookings.find({
        "class_id": ObjectId(class_id),
        "status": {"$in": ["confirmed","attended"]}
    })
    for b in bookings:
        new_status = "attended" if str(b["_id"]) in present_ids else "no_show"
        db.bookings.update_one({"_id": b["_id"]}, {"$set": {"status": new_status}})

    cls = db.classes.find_one({"_id": ObjectId(class_id)})
    while db.bookings.count_documents({
        "class_id": ObjectId(class_id),
        "status": {"$in": ["confirmed","attended"]}
    }) < cls["capacity"]:
        before = db.bookings.count_documents({
            "class_id": ObjectId(class_id),
            "status": {"$in": ["confirmed","attended"]}
        })
        promote_waitlist(db, class_id)
        after = db.bookings.count_documents({
            "class_id": ObjectId(class_id),
            "status": {"$in": ["confirmed","attended"]}
        })
        if before == after:
            break

    flash("Attendance updated and waitlist promoted where possible.", "success")
    return redirect(url_for("class_detail", class_id=class_id))

if __name__ == "__main__":
    app.run(debug=True)
