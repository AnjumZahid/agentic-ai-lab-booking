import os, sys, sqlite3, uuid
from pathlib import Path
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ['ADMIN_PASSWORD']='test-only-secret'
from backend.main import app
from backend import crud_backend, chat_api, booking_service

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    with TestClient(app) as c: yield c

def login(c):
    assert c.post('/login',json={'username':'admin','password':'test-only-secret'}).status_code==200

def future(weekday):
    d=date.today()+timedelta(days=1)
    return (d+timedelta(days=(weekday-d.weekday())%7)).isoformat()

def setup(c,weekday=0,requires_doctor=False):
    login(c)
    test=c.post('/lab/tests',json={'test_name':'Demo CBC','requires_doctor':int(requires_doctor),'duration':'60','price':500}).json()['test_id']
    r=c.post('/lab/test-schedule?window_minutes=120',json={'test_id':test,'day_of_week':weekday,'opens_at':'08:00','closes_at':'10:00','is_closed':0})
    assert r.status_code==200,r.text
    return test,future(weekday),r.json()['schedule_id']

def test_auth_and_conversation_isolation(client):
    assert client.get('/lab/bookings').status_code==401
    assert client.post('/lab/tests',json={'test_name':'x'}).status_code==401
    assert client.get('/api/dashboard').status_code==401
    a=client.post('/api/conversations').json()['id']; assert client.get('/api/conversations/'+a).status_code==200
    with TestClient(app) as other:
        assert other.get('/api/conversations/'+a).status_code==404
        assert other.get('/api/conversations').json()==[]
    login(client); assert client.get('/api/dashboard').status_code==200
    assert client.post('/api/auth/logout').status_code==200
    assert client.get('/lab/tests').status_code==401

def test_booking_capacity_and_derived_time(client):
    t,d,s=setup(client)
    slots=client.get(f'/lab/available-slots/{t}/{d}').json(); assert len(slots)==1 and slots[0]['available_slots']==1
    body={'test_id':t,'window_id':slots[0]['window_id'],'booking_date':d,'patient_name':'Synthetic Patient','patient_mobile':'03000000000','booking_time':'14:00'}
    r=client.post('/lab/bookings',json=body); assert r.status_code==200,r.text
    assert client.get('/lab/bookings').json()[0]['booking_time']=='08:00'
    assert client.post('/lab/bookings',json=body).status_code==409
    assert client.get(f'/lab/available-slots/{t}/{d}').json()==[]
    assert client.put(f'/lab/test-schedule/{s}?window_minutes=120',json={'test_id':t,'day_of_week':0,'opens_at':'08:00','closes_at':'10:00','is_closed':0}).status_code==200
    assert client.get(f'/lab/available-slots/{t}/{d}').json()==[]

def test_lab_weekend_closed(client):
    t,d,_=setup(client,5)
    assert client.get(f'/lab/available-slots/{t}/{d}').json()==[]

def test_doctor_required(client):
    t,d,_=setup(client,requires_doctor=True)
    assert client.get(f'/lab/available-slots/{t}/{d}').json()==[]
    doctor=client.post('/lab/doctors',json={'doctor_name':'Demo Doctor','specialization':'Pathology'}).json()['doctor_id']
    assert client.post('/lab/test-doctor-assignments',json={'test_id':t,'doctor_id':doctor}).status_code==200
    slots=client.get(f'/lab/available-slots/{t}/{d}').json(); assert slots[0]['doctor_id']==doctor
    assert client.post('/lab/doctor-holidays',json={'doctor_id':doctor,'doctor_name':'Demo Doctor','date':d,'is_closed':True}).status_code==200
    assert client.get(f'/lab/available-slots/{t}/{d}').json()==[]

def test_public_confirmation_gate(client):
    r=client.post('/api/public/confirm',json={'test_id':'t','window_id':'w','booking_date':future(0),'patient_name':'Demo','patient_mobile':'03000000000','request_id':str(uuid.uuid4()),'confirmed':False})
    assert r.status_code==400

def test_concurrent_booking(client):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import HTTPException
    t,d,_=setup(client); slot=booking_service.availability(t,d)[0]
    def book(i):
        try:
            booking_service.save(crud_backend.Booking(test_id=t,window_id=slot['window_id'],booking_date=d,patient_name=f'Demo {i}',patient_mobile='03000000000'));return True
        except HTTPException:return False
    with ThreadPoolExecutor(max_workers=4) as pool: assert sum(pool.map(book,range(4)))==1

def test_mcp_payload_normalization():
    assert chat_api.unpack([{'type':'text','text':'{"slots":[]}'}])=={'slots':[]}
    assert chat_api.unpack({'result':[{'test_id':'x'}]})==[{'test_id':'x'}]

def test_idempotent_confirmation(client):
    t,d,_=setup(client); slot=booking_service.availability(t,d)[0]
    req=str(uuid.uuid4()); booking=crud_backend.Booking(test_id=t,window_id=slot['window_id'],booking_date=d,patient_name='Synthetic Patient',patient_mobile='03000000000')
    one=booking_service.save(booking,request_id=req); two=booking_service.save(booking,request_id=req)
    assert one['booking_id']==two['booking_id']==req
    assert len(client.get('/lab/bookings').json())==1

def test_schedule_duplicate_and_invalid_duration(client):
    t,d,_=setup(client)
    assert client.post('/lab/tests',json={'test_name':'Invalid','duration':'zero'}).status_code==422
    assert client.post('/lab/test-schedule?window_minutes=120',json={'test_id':t,'day_of_week':0,'opens_at':'08:00','closes_at':'10:00'}).status_code==409
