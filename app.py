
from flask import Flask, render_template, request, redirect, session, flash, url_for
import sqlite3
from datetime import datetime, timedelta
from math import ceil
from functools import wraps

app = Flask(__name__)
app.secret_key = "parking_secret_key"

# Demo login details
users = {
    "attendant": ["1234", "attendant"],
    "manager": ["1234", "manager"]
}

# Connect to database
def get_db():
    con = sqlite3.connect("parking.db")
    con.row_factory = sqlite3.Row
    return con


# Create database and parking slots
def create_database():
    con = get_db()
    cur = con.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slot_number TEXT UNIQUE,
            vehicle_type TEXT,
            vehicle_number TEXT,
            entry_time TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS login_attempts (
            username TEXT PRIMARY KEY,
            attempts INTEGER DEFAULT 0,
            locked_until TEXT
        )
    """)

    cur.execute("SELECT COUNT(*) FROM slots")
    count = cur.fetchone()[0]

    if count == 0:
        for i in range(1, 6):
            cur.execute(
                "INSERT INTO slots (slot_number, vehicle_type) VALUES (?, ?)",
                (f"C{i}", "Car")
            )

        for i in range(1, 6):
            cur.execute(
                "INSERT INTO slots (slot_number, vehicle_type) VALUES (?, ?)",
                (f"B{i}", "Bike")
            )

    con.commit()
    con.close()


# Check whether a user is logged in
def login_required(role=None):
    def decorator(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            if "username" not in session:
                return redirect(url_for("login"))

            if role and session.get("role") != role:
                flash("You are not authorized to access this page.")
                return redirect(url_for("dashboard"))

            return function(*args, **kwargs)
        return wrapper
    return decorator


# Calculate parking fee
def calculate_charge(entry, exit_time):
    seconds = (exit_time - entry).total_seconds()

    hours = max(1, ceil(max(0, seconds) / 3600))

    charge = 20 + (hours - 1) * 10

    return min(charge, 100)


# Login page
@app.route("/", methods=["GET", "POST"])
def login():

    if "username" in session:
        return redirect(url_for("dashboard"))

    error = None

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        con = get_db()
        cur = con.cursor()

        cur.execute(
            "SELECT attempts, locked_until FROM login_attempts WHERE username=?",
            (username,)
        )
        record = cur.fetchone()

        if record and record["locked_until"]:
            lock_time = datetime.fromisoformat(record["locked_until"])

            if datetime.now() < lock_time:
                remaining = int((lock_time - datetime.now()).total_seconds() / 60) + 1
                con.close()
                error = f"Account locked. Try again in {remaining} minute(s)."
                return render_template("login.html", error=error)

        if username in users and users[username][0] == password:

            cur.execute(
                "DELETE FROM login_attempts WHERE username=?",
                (username,)
            )
            con.commit()
            con.close()

            session["username"] = username
            session["role"] = users[username][1]

            return redirect(url_for("dashboard"))

        else:

            attempts = record["attempts"] if record else 0
            attempts += 1

            if attempts >= 3:
                locked_until = (datetime.now() + timedelta(minutes=15)).isoformat()

                cur.execute("""
                    INSERT OR REPLACE INTO login_attempts
                    (username, attempts, locked_until)
                    VALUES (?, ?, ?)
                """, (username, attempts, locked_until))

                error = "3 incorrect attempts. Login blocked for 15 minutes."

            else:
                cur.execute("""
                    INSERT OR REPLACE INTO login_attempts
                    (username, attempts, locked_until)
                    VALUES (?, ?, NULL)
                """, (username, attempts))

                error = f"Invalid username or password. Attempts left: {3 - attempts}"

            con.commit()
            con.close()

    return render_template("login.html", error=error)


# Send user to the correct dashboard
@app.route("/dashboard")
@login_required()
def dashboard():

    if session["role"] == "attendant":
        return redirect(url_for("attendant"))

    return redirect(url_for("manager"))


# Attendant dashboard
@app.route("/attendant")
@login_required("attendant")
def attendant():

    con = get_db()
    cur = con.cursor()

    cur.execute("SELECT * FROM slots ORDER BY id")
    slots = cur.fetchall()

    cur.execute("SELECT COUNT(*) FROM slots WHERE vehicle_number IS NULL")
    free_slots = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM slots WHERE vehicle_number IS NOT NULL")
    occupied_slots = cur.fetchone()[0]

    con.close()

    return render_template(
        "attendant.html",
        slots=slots,
        free_slots=free_slots,
        occupied_slots=occupied_slots
    )


# Vehicle entry
@app.route("/entry", methods=["POST"])
@login_required("attendant")
def entry():

    number = request.form.get("vehicle_number", "").strip().upper()
    vtype = request.form.get("vehicle_type", "")

    if not number or vtype not in ["Car", "Bike"]:
        flash("Enter a valid vehicle number and type.", "error")
        return redirect(url_for("attendant"))

    con = get_db()
    cur = con.cursor()

    # Check duplicate vehicle
    cur.execute(
        "SELECT id FROM slots WHERE vehicle_number=?",
        (number,)
    )

    if cur.fetchone():
        con.close()
        flash("This vehicle is already parked.", "error")
        return redirect(url_for("attendant"))

    # Find first free slot of the same type
    cur.execute("""
        SELECT id, slot_number FROM slots
        WHERE vehicle_type=? AND vehicle_number IS NULL
        ORDER BY id LIMIT 1
    """, (vtype,))

    slot = cur.fetchone()

    if slot:

        cur.execute("""
            UPDATE slots
            SET vehicle_number=?, entry_time=?
            WHERE id=?
        """, (number, datetime.now().isoformat(timespec="seconds"), slot["id"]))

        con.commit()
        flash(f"Vehicle parked successfully in slot {slot['slot_number']}.", "success")

    else:
        flash(f"No free {vtype} parking slots available.", "error")

    con.close()

    return redirect(url_for("attendant"))


# Vehicle exit
@app.route("/exit", methods=["POST"])
@login_required("attendant")
def vehicle_exit():

    number = request.form.get("vehicle_number", "").strip().upper()
    exit_value = request.form.get("exit_time", "")

    if not number or not exit_value:
        flash("Enter vehicle number and exit time.", "error")
        return redirect(url_for("attendant"))

    try:
        exit_time = datetime.fromisoformat(exit_value)
    except ValueError:
        flash("Invalid exit time.", "error")
        return redirect(url_for("attendant"))

    con = get_db()
    cur = con.cursor()

    cur.execute(
        "SELECT * FROM slots WHERE vehicle_number=?",
        (number,)
    )

    vehicle = cur.fetchone()

    if not vehicle:
        con.close()
        flash("Vehicle not found in the parking area.", "error")
        return redirect(url_for("attendant"))

    entry_time = datetime.fromisoformat(vehicle["entry_time"])

    if exit_time < entry_time:
        con.close()
        flash("Exit time cannot be earlier than entry time.", "error")
        return redirect(url_for("attendant"))

    fee = calculate_charge(entry_time, exit_time)
    slot_number = vehicle["slot_number"]

    cur.execute("""
        UPDATE slots
        SET vehicle_number=NULL, entry_time=NULL
        WHERE id=?
    """, (vehicle["id"],))

    con.commit()
    con.close()

    flash(
        f"Vehicle {number} exited from slot {slot_number}. Parking fee: ₹{fee}.",
        "success"
    )

    return redirect(url_for("attendant"))


# Manager dashboard (view only)
@app.route("/manager")
@login_required("manager")
def manager():

    con = get_db()
    cur = con.cursor()

    cur.execute("""
        SELECT slot_number, vehicle_number, vehicle_type, entry_time
        FROM slots
        WHERE vehicle_number IS NOT NULL
        ORDER BY id
    """)

    vehicles = cur.fetchall()

    con.close()

    return render_template("manager.html", vehicles=vehicles)


# Logout
@app.route("/logout")
@login_required()
def logout():

    session.clear()
    flash("You have logged out successfully.", "success")

    return redirect(url_for("login"))

if __name__ == "__main__":
    create_database()
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True,
        use_reloader=False
    )