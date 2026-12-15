"""Shared booking rules for REST and MCP. All writes use a reserved SQLite transaction."""
import sqlite3, uuid, re
from datetime import date, datetime
from contextlib import closing
from fastapi import HTTPException
from backend.db_table import DB_PATH


def _fail(message, status=400):
    raise HTTPException(status, message)


def _slots(conn, test_id, day, exclude=None):
    if day < date.today(): return []
    ds = day.isoformat()
    test = conn.execute('SELECT test_name, requires_doctor FROM tests WHERE test_id=?', (test_id,)).fetchone()
    if not test: _fail('Test not found', 404)
    lab = conn.execute('SELECT is_closed, opens_at, closes_at FROM lab_schedule WHERE day_of_week=?', (day.weekday(),)).fetchone()
    if not lab or lab[0]: return []
    exceptions = [lab, *conn.execute('SELECT is_closed, opens_at, closes_at FROM lab_holidays WHERE date=?',(ds,)).fetchall(), *conn.execute('SELECT is_closed, opens_at, closes_at FROM test_holidays WHERE test_id=? AND date=?',(test_id,ds)).fetchall()]
    if any(x[0] for x in exceptions): return []
    doctors = conn.execute('SELECT d.doctor_id,d.doctor_name FROM doctors d JOIN test_doctor_assignments a ON a.doctor_id=d.doctor_id WHERE a.test_id=? ORDER BY d.doctor_id',(test_id,)).fetchall() if test[1] else [(None,None)]
    result=[]
    for wid,start,end,cap in conn.execute('SELECT w.window_id,w.window_start,w.window_end,w.max_tests FROM test_schedule_windows w JOIN test_schedule s ON s.schedule_id=w.schedule_id WHERE w.test_id=? AND s.day_of_week=? AND s.is_closed=0 ORDER BY w.window_start',(test_id,day.weekday())):
        # Conservative: do not offer partially closed windows.
        if any(not a or not b or start<a or end>b for _,a,b in exceptions): continue
        if day==date.today() and start <= datetime.now().strftime('%H:%M'): continue
        used=conn.execute('SELECT COUNT(*) FROM bookings WHERE test_id=? AND booking_date=? AND window_start<? AND window_end>? AND booking_id!=?',(test_id,ds,end,start,exclude or '')).fetchone()[0]
        if used>=cap: continue
        for did,name in doctors:
            if did:
                holidays=conn.execute('SELECT is_closed,opens_at,closes_at FROM doctor_holidays WHERE doctor_id=? AND date=?',(did,ds)).fetchall()
                if any(closed or not a or not b or start<a or end>b for closed,a,b in holidays): continue
                # A doctor may serve multiple patients in a test window, not overlapping different tests.
                busy=conn.execute('SELECT 1 FROM bookings WHERE doctor_id=? AND test_id!=? AND booking_date=? AND window_start<? AND window_end>? AND booking_id!=?',(did,test_id,ds,end,start,exclude or '')).fetchone()
                if busy: continue
            result.append(dict(window_id=wid,window_start=start,window_end=end,available_slots=cap-used,doctor_id=did,doctor_name=name,test_name=test[0]))
    return result


def availability(test_id, booking_date):
    try: day=date.fromisoformat(booking_date)
    except ValueError: _fail('Use YYYY-MM-DD')
    with closing(sqlite3.connect(DB_PATH)) as conn: return _slots(conn,test_id,day)


def save(booking, booking_id=None, request_id=None):
    name=booking.patient_name.strip(); mobile=booking.patient_mobile.strip()
    if not name or len(name)>120 or not re.fullmatch(r'\+?[0-9 ()-]{7,20}',mobile) or len(re.sub(r'\D','',mobile))<7: _fail('Enter a valid patient name and phone number')
    with closing(sqlite3.connect(DB_PATH,timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if request_id:
            existing=conn.execute('SELECT booking_id,test_id,patient_name,patient_mobile,booking_date,window_id,doctor_id FROM bookings WHERE booking_id=?',(request_id,)).fetchone()
            if existing:
                if tuple(existing[1:])!=(booking.test_id,name,mobile,booking.booking_date.isoformat(),booking.window_id,booking.doctor_id): _fail('Request ID already used',409)
                return {'success':True,'booking_id':request_id,'message':'Booking already confirmed'}
        if booking_id and not conn.execute('SELECT 1 FROM bookings WHERE booking_id=?',(booking_id,)).fetchone(): _fail('Booking not found',404)
        slots=_slots(conn,booking.test_id,booking.booking_date,booking_id)
        selected=next((s for s in slots if s['window_id']==booking.window_id and (not booking.doctor_id or s['doctor_id']==booking.doctor_id)),None)
        if not selected: _fail('This appointment is no longer available',409)
        bid=booking_id or request_id or str(uuid.uuid4())
        values=(booking.test_id,booking.window_id,selected['doctor_id'],selected['doctor_name'],name,mobile,booking.booking_date.isoformat(),selected['window_start'],selected['window_start'],selected['window_end'],bid)
        if booking_id:
            conn.execute('UPDATE bookings SET test_id=?,window_id=?,doctor_id=?,doctor_name=?,patient_name=?,patient_mobile=?,booking_date=?,booking_time=?,window_start=?,window_end=? WHERE booking_id=?',values)
        else:
            conn.execute('INSERT INTO bookings(test_id,window_id,doctor_id,doctor_name,patient_name,patient_mobile,booking_date,booking_time,window_start,window_end,booking_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',values)
        return {'success':True,'booking_id':bid,'test_name':selected['test_name'],'doctor_name':selected['doctor_name'],'message':'Booking confirmed'}
