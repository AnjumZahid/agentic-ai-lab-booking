from fastapi import FastAPI, HTTPException, Depends, Header, Query, Request, Response
import os, secrets, time as clock
from dotenv import load_dotenv
load_dotenv()
from pydantic import BaseModel, field_validator, Field
from typing import Optional, List
import sqlite3
import uuid
from datetime import date, time
from contextlib import asynccontextmanager, closing
from utils.schedule_win import generate_windows_for_schedule, duration_minutes

from datetime import datetime, timedelta
from backend.db_table import init_db, DB_PATH

def time_str_to_minutes(t: str):
    """Convert 'HH:MM' string to total minutes"""
    h, m = map(int, t.split(":"))
    return h * 60 + m

def lc(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip().lower()
    return value


# ===========================
# Lifespan
# ===========================
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup code
    init_db()
    from backend.chat_api import init
    import asyncio
    init()
    app.state.graph_lock = asyncio.Lock()
    yield
    if getattr(app.state, "checkpoint_conn", None):
        await app.state.checkpoint_conn.close()
    # Shutdown code (if any)

# ===========================
# FastAPI app
# ===========================
app = FastAPI(title="Lab Management Backend", lifespan=lifespan)

# ------------------------------------------------
# SIMPLE ADMIN AUTH (stored in memory for now)
# ------------------------------------------------
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
VALID_TOKENS = {}

def verify_admin_token(request: Request, authorization: str = Header(None)):
    token = request.cookies.get("labflow_admin")
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:]
    if not token or VALID_TOKENS.get(token, 0) < clock.time():
        raise HTTPException(401, "Admin sign-in required")
    return True


# ------------------------------------------------
# LOGIN ENDPOINT
# ------------------------------------------------
class LoginRequest(BaseModel):
    username: str
    password: str

@app.post("/login")
def login(data: LoginRequest, response: Response):
    global ADMIN_PASSWORD

    if ADMIN_PASSWORD and secrets.compare_digest(data.username.encode(), ADMIN_USERNAME.encode()) and secrets.compare_digest(data.password.encode(), ADMIN_PASSWORD.encode()):
        token = str(uuid.uuid4())
        VALID_TOKENS[token] = clock.time() + 28800
        response.set_cookie("labflow_admin", token, httponly=True, samesite="strict", secure=os.getenv("COOKIE_SECURE")=="1", max_age=28800)
        return {"status": "success"}

    raise HTTPException(status_code=401, detail="Invalid username or password")

# ------------------------------------------------
# RESET PASSWORD
# ------------------------------------------------
class PasswordResetRequest(BaseModel):
    old_password: str
    new_password: str
    confirm_password: str

@app.post("/reset-password")
def reset_password(
    data: PasswordResetRequest,
    is_admin: bool = Depends(verify_admin_token)
):
    global ADMIN_PASSWORD

    raise HTTPException(400, "Change ADMIN_PASSWORD in the environment and restart the server")


# ===========================
# ENDPOINTS
# ===========================

class LabSchedule(BaseModel):
    day_of_week: int
    opens_at: str
    closes_at: str
    is_closed: int


# Fetch all schedules

@app.get("/lab/schedule", dependencies=[Depends(verify_admin_token)])
def get_all_schedules():
    day_map = {
        0: "Monday", 1: "Tuesday", 2: "Wednesday", 3: "Thursday",
        4: "Friday", 5: "Saturday", 6: "Sunday"
    }

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM lab_schedule ORDER BY day_of_week")
    rows = cursor.fetchall()

    schedules = []
    for r in rows:
        day_name = day_map.get(r[1], str(r[1]))  # map 0-6 to day names
        schedules.append({
            "schedule_id": r[0],
            "day_of_week": day_name,
            "opens_at": r[2],
            "closes_at": r[3],
            "is_closed": bool(r[4])
        })

    conn.close()
    return schedules

# Update a single day schedule
@app.put("/lab/schedule/{schedule_id}", dependencies=[Depends(verify_admin_token)])
def update_schedule(schedule_id: str, schedule: LabSchedule):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE lab_schedule
        SET day_of_week=?, opens_at=?, closes_at=?, is_closed=?
        WHERE schedule_id=?
    """, (
        schedule.day_of_week,
        lc(schedule.opens_at),
        lc(schedule.closes_at),
        schedule.is_closed,
        schedule_id
    ))

    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Schedule not found")

    conn.close()
    return {"success": True, "message": "Schedule updated successfully"}



# ===========================
# ENDPOINTS Holidays
# ===========================

class Holiday(BaseModel):
    date: str           # format 'YYYY-MM-DD'
    opens_at: str       # e.g., '09:00'
    closes_at: str      # e.g., '13:00'
    is_closed: bool     # True if full holiday, False if half-day
    remarks: Optional[str] = ""  # <-- add this

@app.post("/lab/holidays", dependencies=[Depends(verify_admin_token)])
def create_holiday(holiday: Holiday):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    holiday_id = str(uuid.uuid4())
    cursor.execute("""
        INSERT INTO lab_holidays (holiday_id, date, opens_at, closes_at, is_closed, remarks)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        holiday_id,
        holiday.date,
        lc(holiday.opens_at),
        lc(holiday.closes_at),
        holiday.is_closed,
        holiday.remarks
    ))

    conn.commit()
    conn.close()
    return {"success": True, "message": "Holiday created successfully", "holiday_id": holiday_id}


@app.get("/lab/holidays", dependencies=[Depends(verify_admin_token)])
def get_all_holidays():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM lab_holidays ORDER BY date")
    rows = cursor.fetchall()

    holidays = [
        {
            "holiday_id": r[0],
            "date": r[1],
            "opens_at": r[2],
            "closes_at": r[3],
            "is_closed": r[4],
            "remarks": r[5] if len(r) > 5 else ""
        } for r in rows
    ]

    conn.close()
    return holidays


@app.put("/lab/holidays/{holiday_id}", dependencies=[Depends(verify_admin_token)])
def update_holiday(holiday_id: str, holiday: Holiday):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE lab_holidays
        SET date=?, opens_at=?, closes_at=?, is_closed=?, remarks=?
        WHERE holiday_id=?
    """, (
        holiday.date,
        lc(holiday.opens_at),
        lc(holiday.closes_at),
        holiday.is_closed,
        holiday.remarks,
        holiday_id
    ))

    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Holiday not found")

    conn.close()
    return {"success": True, "message": "Holiday updated successfully"}


@app.delete("/lab/holidays/{holiday_id}", dependencies=[Depends(verify_admin_token)])
def delete_holiday(holiday_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("DELETE FROM lab_holidays WHERE holiday_id=?", (holiday_id,))
    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Holiday not found")

    conn.close()
    return {"success": True, "message": "Holiday deleted successfully"}

# ================================
# TESTS END POINT
# ================================

class Test(BaseModel):
    test_name: str
    category: str = "normal"  # normal / special
    requires_booking: int = 0
    requires_doctor: int = 0
    price: Optional[float] = None       # New field for test price
    duration: Optional[str] = "30"

    @field_validator("duration")
    @classmethod
    def validate_duration(cls, value):
        return str(duration_minutes(value))

    @field_validator("price")
    @classmethod
    def validate_price(cls, value):
        if value is not None and value < 0: raise ValueError("Price cannot be negative")
        return value




@app.post("/lab/tests", dependencies=[Depends(verify_admin_token)])
def create_test(test: Test):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    test_id = str(uuid.uuid4())
    cursor.execute("""
        INSERT INTO tests (test_id, test_name, category, requires_booking, requires_doctor, price, duration)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        test_id,
        lc(test.test_name),
        lc(test.category),
        test.requires_booking,
        test.requires_doctor,
        test.price,
        test.duration
    ))

    conn.commit()
    conn.close()
    return {"success": True, "message": "Test created successfully", "test_id": test_id}


@app.get("/lab/tests", dependencies=[Depends(verify_admin_token)])
def get_all_tests():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM tests ORDER BY test_name")
    rows = cursor.fetchall()
    conn.close()

    return [
        {
            "test_id": r[0],
            "test_name": r[1],
            "category": r[2],
            "requires_booking": r[3],
            "requires_doctor": r[4],
            "price": r[5],
            "duration": r[6]
        } for r in rows
    ]


@app.put("/lab/tests/{test_id}", dependencies=[Depends(verify_admin_token)])
def update_test(test_id: str, test: Test):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE tests
        SET test_name=?, category=?, requires_booking=?, requires_doctor=?, price=?, duration=?
        WHERE test_id=?
    """, (
        lc(test.test_name),
        lc(test.category),
        test.requires_booking,
        test.requires_doctor,
        test.price,
        test.duration,
        test_id
    ))

    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Test not found")

    conn.close()
    return {"success": True, "message": "Test updated successfully"}


@app.delete("/lab/tests/{test_id}", dependencies=[Depends(verify_admin_token)])
def delete_test(test_id: str):
    with sqlite3.connect(DB_PATH) as guard:
        if guard.execute('SELECT 1 FROM bookings WHERE test_id=?', (test_id,)).fetchone():
            raise HTTPException(409, "Existing appointments depend on this record")
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("DELETE FROM tests WHERE test_id=?", (test_id,))
    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Test not found")

    conn.close()
    return {"success": True, "message": "Test deleted successfully"}


# ================================
# TESTS SCHEDULE END POINT
# ================================

class TestSchedule(BaseModel):
    test_id: str
    day_of_week: int
    opens_at: str | None = None
    closes_at: str | None = None
    is_closed: int = 0


# -----------------------------
# DAY HELPERS
# -----------------------------
DAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]

def validate_day(day: int):
    if day < 0 or day > 6:
        raise HTTPException(status_code=400, detail="day_of_week must be between 0 (Monday) and 6 (Sunday)")

def day_name(day: int) -> str:
    return DAY_NAMES[day]

# ===========================
# CREATE TEST SCHEDULE
# ===========================
@app.post("/lab/test-schedule", dependencies=[Depends(verify_admin_token)])
def create_test_schedule(schedule: TestSchedule, window_minutes: int):
    return _save_schedule(schedule, window_minutes)

@app.put("/lab/test-schedule/{schedule_id}", dependencies=[Depends(verify_admin_token)])
def update_test_schedule(schedule_id: str, schedule: TestSchedule, window_minutes: int):
    return _save_schedule(schedule, window_minutes, schedule_id)


def _save_schedule(schedule, window_minutes, schedule_id=None):
    validate_day(schedule.day_of_week)
    if not 1 <= window_minutes <= 480: raise HTTPException(400,"Window length must be 1–480 minutes")
    if not schedule.is_closed:
        try:
            a=datetime.strptime(schedule.opens_at or '', '%H:%M'); b=datetime.strptime(schedule.closes_at or '', '%H:%M')
            if a>=b: raise ValueError()
        except ValueError: raise HTTPException(400,"Enter valid opening and closing times")
    with closing(sqlite3.connect(DB_PATH,timeout=15)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute('SELECT 1 FROM tests WHERE test_id=?',(schedule.test_id,)).fetchone(): raise HTTPException(404,'Test not found')
        if conn.execute('SELECT 1 FROM test_schedule WHERE test_id=? AND day_of_week=? AND schedule_id!=?',(schedule.test_id,schedule.day_of_week,schedule_id or '')).fetchone(): raise HTTPException(409,'A schedule already exists for this test and day')
        if schedule_id:
            old=conn.execute('SELECT test_id,day_of_week FROM test_schedule WHERE schedule_id=?',(schedule_id,)).fetchone()
            if not old: raise HTTPException(404,'Schedule not found')
            if old!=(schedule.test_id,schedule.day_of_week): raise HTTPException(400,'Create a new schedule to change the test or weekday')
            conn.execute('UPDATE test_schedule SET opens_at=?,closes_at=?,is_closed=? WHERE schedule_id=?',(schedule.opens_at,schedule.closes_at,schedule.is_closed,schedule_id))
        else:
            schedule_id=str(uuid.uuid4())
            conn.execute('INSERT INTO test_schedule(schedule_id,test_id,day_of_week,opens_at,closes_at,is_closed) VALUES(?,?,?,?,?,?)',(schedule_id,schedule.test_id,schedule.day_of_week,schedule.opens_at,schedule.closes_at,schedule.is_closed))
        try: generate_windows_for_schedule(schedule.test_id,schedule_id,window_minutes,conn)
        except ValueError as e: raise HTTPException(400,str(e))
    return {'success':True,'message':'Schedule saved','schedule_id':schedule_id}


# ===========================
# DELETE TEST SCHEDULE
# ===========================
@app.delete("/lab/test-schedule/{schedule_id}", dependencies=[Depends(verify_admin_token)])
def delete_test_schedule(schedule_id: str):
    with sqlite3.connect(DB_PATH) as guard:
        if guard.execute('SELECT 1 FROM bookings b JOIN test_schedule_windows w ON w.window_id=b.window_id WHERE w.schedule_id=?', (schedule_id,)).fetchone():
            raise HTTPException(409, "Existing appointments depend on this record")
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("DELETE FROM test_schedule_windows WHERE schedule_id=?", (schedule_id,))
    cursor.execute("DELETE FROM test_schedule WHERE schedule_id=?", (schedule_id,))
    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Test schedule not found")

    conn.close()
    return {
        "success": True,
        "message": "Test schedule and associated windows deleted successfully"
    }


# ===========================
# GET SCHEDULES BY TEST
# ===========================
@app.get("/lab/test-schedule/{test_id}", dependencies=[Depends(verify_admin_token)])
def get_test_schedule(test_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            schedule_id,
            test_id,
            day_of_week,
            opens_at,
            closes_at,
            is_closed
        FROM test_schedule
        WHERE test_id=?
        ORDER BY day_of_week
    """, (test_id,))

    rows = cursor.fetchall()
    conn.close()

    return [
        {
            "schedule_id": r[0],
            "test_id": r[1],
            "day_of_week": r[2],
            "day_name": day_name(r[2]),
            "opens_at": r[3],
            "closes_at": r[4],
            "is_closed": r[5],
        }
        for r in rows
    ]

# ===========================
# GET ALL TEST SCHEDULES
# ===========================
@app.get("/lab/test-schedule", dependencies=[Depends(verify_admin_token)])
def get_all_test_schedules():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            ts.schedule_id,
            ts.test_id,
            t.test_name,
            ts.day_of_week,
            ts.opens_at,
            ts.closes_at,
            ts.is_closed
        FROM test_schedule ts
        JOIN tests t ON ts.test_id = t.test_id
        ORDER BY t.test_name, ts.day_of_week
    """)

    rows = cursor.fetchall()
    conn.close()

    return [
        {
            "schedule_id": r[0],
            "test_id": r[1],
            "test_name": r[2],
            "day_of_week": r[3],
            "day_name": day_name(r[3]),
            "opens_at": r[4],
            "closes_at": r[5],
            "is_closed": r[6],
        }
        for r in rows
    ]


# ===========================
# GET WINDOWS FOR SPECIFIC TEST
# ===========================
from typing import List

class TestScheduleWindow(BaseModel):
    window_id: str
    schedule_id: str
    test_id: str
    window_index: int
    window_start: str
    window_end: str
    max_tests: int


@app.get("/lab/test-windows/{test_id}", dependencies=[Depends(verify_admin_token)], response_model=List[TestScheduleWindow])
def get_test_windows(test_id: str):
    """
    Fetch all windows for a given test_id from test_schedule_windows table.
    Returns schedule_id, window_index, start/end times, max_tests, and test_name.
    """
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT tw.window_id, tw.schedule_id, tw.test_id, tw.window_index, 
               tw.window_start, tw.window_end, tw.max_tests
        FROM test_schedule_windows AS tw
        WHERE tw.test_id = ?
        ORDER BY tw.schedule_id, tw.window_index
    """, (test_id,))

    rows = cursor.fetchall()
    conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail=f"No windows found for test_id '{test_id}'")

    # Format for front end
    return [
        TestScheduleWindow(
            window_id=r[0],
            schedule_id=r[1],
            test_id=r[2],
            window_index=r[3],
            window_start=r[4],
            window_end=r[5],
            max_tests=r[6]
        )
        for r in rows
    ]



# ================================
# DOCTORS  END POINT
# ================================

# ---------------------------
# GET ALL DOCTORS 
# ---------------------------


@app.get("/lab/doctors", dependencies=[Depends(verify_admin_token)], response_model=List[dict])
def get_all_doctors():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT doctor_id, doctor_name, specialization, contact_info FROM doctors")
    rows = cursor.fetchall()
    conn.close()
    return [
        {"doctor_id": r[0], "doctor_name": r[1], "specialization": r[2], "contact_info": r[3]}
        for r in rows
    ]


# ---------------------------
# CREATE DOCTOR
# ---------------------------

class Doctor(BaseModel):
    doctor_name: str
    specialization: str
    contact_info: str | None = None  # optional field

@app.post("/lab/doctors", dependencies=[Depends(verify_admin_token)])
def create_doctor(data: Doctor):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    doctor_id = str(uuid.uuid4())
    cursor.execute("""
        INSERT INTO doctors (doctor_id, doctor_name, specialization, contact_info)
        VALUES (?, ?, ?, ?)
    """, (
        doctor_id,
        lc(data.doctor_name),
        lc(data.specialization),
        lc(data.contact_info)
    ))
    conn.commit()
    conn.close()
    return {"doctor_id": doctor_id}


# ---------------------------
# UPDATE DOCTOR
# ---------------------------
@app.put("/lab/doctors/{doctor_id}", dependencies=[Depends(verify_admin_token)])
def update_doctor(doctor_id: str, data: Doctor):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE doctors
        SET doctor_name = ?, specialization = ?, contact_info = ?, updated_at = CURRENT_TIMESTAMP
        WHERE doctor_id = ?
    """, (
        lc(data.doctor_name),
        lc(data.specialization),
        lc(data.contact_info),
        doctor_id
    ))
    conn.commit()
    updated = cursor.rowcount
    conn.close()
    if not updated:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {"status": "success"}


# ---------------------------
# DELETE DOCTOR
# ---------------------------
@app.delete("/lab/doctors/{doctor_id}", dependencies=[Depends(verify_admin_token)])
def delete_doctor(doctor_id: str):
    with sqlite3.connect(DB_PATH) as guard:
        if guard.execute('SELECT 1 FROM bookings WHERE doctor_id=?', (doctor_id,)).fetchone():
            raise HTTPException(409, "Existing appointments depend on this record")
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM doctors WHERE doctor_id = ?", (doctor_id,))
    conn.commit()
    deleted = cursor.rowcount
    conn.close()
    if not deleted:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return {"status": "deleted"}


# ================================
# DOCTORS HOLIDAYS END POINT
# ================================

class DoctorHoliday(BaseModel):
    doctor_id: str
    doctor_name: str       # auto-filled from doctors table
    date: str             # format 'YYYY-MM-DD'
    opens_at: str | None = None
    closes_at: str | None = None
    is_closed: bool

# --- 1. Create a new doctor holiday / half-day ---
@app.post("/lab/doctor-holidays", dependencies=[Depends(verify_admin_token)])
def create_doctor_holiday(holiday: DoctorHoliday):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT doctor_name FROM doctors WHERE doctor_id=?", (holiday.doctor_id,))
    result = cursor.fetchone()
    if not result:
        conn.close()
        raise HTTPException(status_code=404, detail="Doctor not found")
    doctor_name = result[0]

    doctor_holiday_id = str(uuid.uuid4())
    cursor.execute("""
        INSERT INTO doctor_holidays (doctor_holiday_id, doctor_id, doctor_name, date, opens_at, closes_at, is_closed)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        doctor_holiday_id,
        holiday.doctor_id,
        lc(doctor_name),
        holiday.date,
        lc(holiday.opens_at),
        lc(holiday.closes_at),
        holiday.is_closed
    ))

    conn.commit()
    conn.close()
    return {"success": True, "message": "Doctor holiday created successfully", "doctor_holiday_id": doctor_holiday_id}


# --- 2. Read / fetch all doctor holidays ---
@app.get("/lab/doctor-holidays", dependencies=[Depends(verify_admin_token)])
def get_all_doctor_holidays():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM doctor_holidays ORDER BY date")
    rows = cursor.fetchall()
    conn.close()

    return [
        {
            "doctor_holiday_id": r[0],
            "doctor_id": r[1],
            "doctor_name": r[2],
            "date": r[3],
            "opens_at": r[4],
            "closes_at": r[5],
            "is_closed": r[6]
        } for r in rows
    ]


# --- 3. Update a doctor holiday / half-day ---
@app.put("/lab/doctor-holidays/{doctor_holiday_id}", dependencies=[Depends(verify_admin_token)])
def update_doctor_holiday(doctor_holiday_id: str, holiday: DoctorHoliday):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT doctor_name FROM doctors WHERE doctor_id=?", (holiday.doctor_id,))
    result = cursor.fetchone()
    if not result:
        conn.close()
        raise HTTPException(status_code=404, detail="Doctor not found")
    doctor_name = result[0]

    cursor.execute("""
        UPDATE doctor_holidays
        SET doctor_id=?, doctor_name=?, date=?, opens_at=?, closes_at=?, is_closed=?
        WHERE doctor_holiday_id=?
    """, (
        holiday.doctor_id,
        lc(doctor_name),
        holiday.date,
        lc(holiday.opens_at),
        lc(holiday.closes_at),
        holiday.is_closed,
        doctor_holiday_id
    ))

    conn.commit()
    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Doctor holiday not found")

    conn.close()
    return {"success": True, "message": "Doctor holiday updated successfully"}


# --- 4. Delete a doctor holiday / half-day ---
@app.delete("/lab/doctor-holidays/{doctor_holiday_id}", dependencies=[Depends(verify_admin_token)])
def delete_doctor_holiday(doctor_holiday_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM doctor_holidays WHERE doctor_holiday_id=?", (doctor_holiday_id,))
    conn.commit()
    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Doctor holiday not found")
    conn.close()
    return {"success": True, "message": "Doctor holiday deleted successfully"}


# ================================
# TESTS HOLIDAYS  END POINT
# ================================


class TestHoliday(BaseModel):
    test_id: str
    test_name: str         # auto-filled from tests table
    date: str              # format 'YYYY-MM-DD'
    opens_at: str | None = None
    closes_at: str | None = None
    is_closed: bool




# --- 1. Create a new test holiday / half-day ---
@app.post("/lab/test-holidays", dependencies=[Depends(verify_admin_token)])
def create_test_holiday(holiday: TestHoliday):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # Auto-fill test_name from tests table
    cursor.execute("SELECT test_name FROM tests WHERE test_id=?", (holiday.test_id,))
    result = cursor.fetchone()
    if not result:
        conn.close()
        raise HTTPException(status_code=404, detail="Test not found")
    test_name = lc(result[0])  # store lowercase

    test_holiday_id = str(uuid.uuid4())
    cursor.execute("""
        INSERT INTO test_holidays (test_holiday_id, test_id, test_name, date, opens_at, closes_at, is_closed)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        test_holiday_id,
        holiday.test_id,
        test_name,
        holiday.date,
        holiday.opens_at,
        holiday.closes_at,
        holiday.is_closed
    ))

    conn.commit()
    conn.close()
    return {"success": True, "message": "Test holiday created successfully", "test_holiday_id": test_holiday_id}


# --- 2. Read / fetch all test holidays ---
@app.get("/lab/test-holidays", dependencies=[Depends(verify_admin_token)])
def get_all_test_holidays():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM test_holidays ORDER BY date")
    rows = cursor.fetchall()

    holidays = [
        {
            "test_holiday_id": r[0],
            "test_id": r[1],
            "test_name": r[2],
            "date": r[3],
            "opens_at": r[4],
            "closes_at": r[5],
            "is_closed": r[6]
        } for r in rows
    ]

    conn.close()
    return holidays


# --- 3. Update a test holiday / half-day ---
@app.put("/lab/test-holidays/{test_holiday_id}", dependencies=[Depends(verify_admin_token)])
def update_test_holiday(test_holiday_id: str, holiday: TestHoliday):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # Auto-fill test_name from tests table
    cursor.execute("SELECT test_name FROM tests WHERE test_id=?", (holiday.test_id,))
    result = cursor.fetchone()
    if not result:
        conn.close()
        raise HTTPException(status_code=404, detail="Test not found")
    test_name = lc(result[0])  # store lowercase

    cursor.execute("""
        UPDATE test_holidays
        SET test_id=?, test_name=?, date=?, opens_at=?, closes_at=?, is_closed=?
        WHERE test_holiday_id=?
    """, (
        holiday.test_id,
        test_name,
        holiday.date,
        holiday.opens_at,
        holiday.closes_at,
        holiday.is_closed,
        test_holiday_id
    ))

    conn.commit()
    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Test holiday not found")

    conn.close()
    return {"success": True, "message": "Test holiday updated successfully"}


# --- 4. Delete a test holiday / half-day ---
@app.delete("/lab/test-holidays/{test_holiday_id}", dependencies=[Depends(verify_admin_token)])
def delete_test_holiday(test_holiday_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("DELETE FROM test_holidays WHERE test_holiday_id=?", (test_holiday_id,))
    conn.commit()

    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Test holiday not found")

    conn.close()
    return {"success": True, "message": "Test holiday deleted successfully"}


# --------------------------
# TEST-DOCTOR ASSIGNMENTS END POINT
# --------------------------


class TestDoctorAssignment(BaseModel):
    test_id: str
    doctor_id: str
    


# --- 1. Create a new test-doctor assignment ---
@app.post("/lab/test-doctor-assignments", dependencies=[Depends(verify_admin_token)])
def create_test_doctor_assignment(assignment: TestDoctorAssignment):
    try:
        with sqlite3.connect(DB_PATH, timeout=5, check_same_thread=False) as conn:
            cursor = conn.cursor()

            # Fetch test_name
            cursor.execute("SELECT test_name FROM tests WHERE test_id=?", (assignment.test_id,))
            t = cursor.fetchone()
            if not t:
                raise HTTPException(404, "Test not found")
            test_name = lc(t[0])  # store lowercase

            # Fetch doctor_name
            cursor.execute("SELECT doctor_name FROM doctors WHERE doctor_id=?", (assignment.doctor_id,))
            d = cursor.fetchone()
            if not d:
                raise HTTPException(404, "Doctor not found")
            doctor_name = lc(d[0])  # store lowercase

            # Generate assignment_id
            assignment_id = str(uuid.uuid4())

            # Insert assignment (will fail if doctor_id + test_id already exists)
            cursor.execute("""
                INSERT INTO test_doctor_assignments
                (assignment_id, test_id, test_name, doctor_id, doctor_name)
                VALUES (?, ?, ?, ?, ?)
            """, (assignment_id, assignment.test_id, test_name, assignment.doctor_id, doctor_name))

            conn.commit()
            return {"success": True, "assignment_id": assignment_id}

    except sqlite3.IntegrityError:
        # Raised if UNIQUE constraint violated
        raise HTTPException(
            status_code=400,
            detail="This test is already assigned to this doctor"
        )
    except sqlite3.OperationalError as e:
        raise HTTPException(
            status_code=500,
            detail=f"Database busy, please try again: {str(e)}"
        )


# --- 2. Read all assignments ---
@app.get("/lab/test-doctor-assignments", dependencies=[Depends(verify_admin_token)])
def get_all_test_doctor_assignments():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM test_doctor_assignments")
    rows = cursor.fetchall()
    assignments = [
        {
            "assignment_id": r[0],
            "test_id": r[1],
            "test_name": r[2],
            "doctor_id": r[3],
            "doctor_name": r[4]
        } for r in rows
    ]
    conn.close()
    return assignments


# --- 3. Delete an assignment ---
@app.delete("/lab/test-doctor-assignments/{assignment_id}", dependencies=[Depends(verify_admin_token)])
def delete_test_doctor_assignment(assignment_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM test_doctor_assignments WHERE assignment_id=?", (assignment_id,))
    conn.commit()
    if cursor.rowcount == 0:
        conn.close()
        raise HTTPException(status_code=404, detail="Assignment not found")
    conn.close()
    return {"success": True, "message": "Assignment deleted"}



# ================================
# BOOKINGS  END POINT
# ================================


def calculate_adjusted_max(window_start, window_end, holiday_start, holiday_end, max_tests):
    """
    Reduce max_tests proportionally when availability overlaps partially
    (lab/test/doctor available only for part of the window).
    """

    w_start = time_str_to_minutes(window_start)
    w_end = time_str_to_minutes(window_end)
    h_start = time_str_to_minutes(holiday_start)
    h_end = time_str_to_minutes(holiday_end)

    window_minutes = w_end - w_start
    if window_minutes <= 0:
        return 0

    # Available time inside the window
    available_start = max(w_start, h_start)
    available_end = min(w_end, h_end)

    if available_start >= available_end:
        return 0  # no availability at all

    available_minutes = available_end - available_start

    # Proportional reduction
    fraction = available_minutes / window_minutes
    adjusted = max_tests * fraction

    # Round down safely (never exceed max_tests)
    adjusted_max = max(0, int(adjusted))

    return adjusted_max


class Booking(BaseModel):
    booking_id: Optional[str] = None

    # --- REQUIRED CORE ---
    test_id: str
    window_id: str

    # --- OPTIONAL DISPLAY ---
    test_name: Optional[str] = None
    doctor_id: Optional[str] = None
    doctor_name: Optional[str] = None

    # --- PATIENT ---
    patient_name: str
    patient_mobile: str

    # --- DATE ---
    booking_date: date

    # --- BACKEND DERIVED (DO NOT TRUST CLIENT) ---
    booking_time: Optional[time] = None
    window_start: Optional[time] = None
    window_end: Optional[time] = None


@app.post("/lab/bookings", dependencies=[Depends(verify_admin_token)])
def create_booking(booking: Booking):
    return create_booking_internal(booking)


def create_booking_internal(booking: Booking) -> dict:
    from backend.booking_service import save
    return save(booking)


@app.get("/lab/available-slots/{test_id}/{booking_date}", dependencies=[Depends(verify_admin_token)])
def get_available_slots(test_id: str, booking_date: str):
    from backend.booking_service import availability
    return availability(test_id, booking_date)


@app.get("/lab/bookings", dependencies=[Depends(verify_admin_token)])
def get_bookings():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            b.booking_id,
            b.window_id,
            b.test_id,
            t.test_name,
            b.patient_name,
            b.patient_mobile,
            b.booking_date,
            b.booking_time,
            b.window_start,
            b.window_end,
            b.doctor_name
        FROM bookings b
        LEFT JOIN tests t ON t.test_id = b.test_id
        ORDER BY b.booking_date, b.booking_time
    """)

    rows = cursor.fetchall()
    conn.close()

    return [
        {
            "booking_id": r[0],
            "window_id": r[1],
            "test_id": r[2],
            "test_name": r[3] or "-",
            "patient_name": r[4] or "",
            "patient_mobile": r[5],
            "booking_date": r[6],
            "booking_time": r[7],
            "window_start": r[8],
            "window_end": r[9],
            "doctor_name": r[10] or "-"
        }
        for r in rows
    ]



# -----------------------------
# UPDATE BOOKING
# -----------------------------
@app.put("/lab/bookings/{booking_id}", dependencies=[Depends(verify_admin_token)])
def update_booking(booking_id: str, booking: Booking):
    from backend.booking_service import save
    return save(booking, booking_id=booking_id)


@app.delete("/lab/bookings/{booking_id}", dependencies=[Depends(verify_admin_token)])
def delete_booking(booking_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("SELECT booking_id FROM bookings WHERE booking_id=?", (booking_id,))
    if not cursor.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="Booking not found")

    cursor.execute("DELETE FROM bookings WHERE booking_id=?", (booking_id,))
    conn.commit()
    conn.close()
    return {"message": "Booking deleted successfully"}


