"""Optional synthetic catalogue and staff for local portfolio screenshots. No patient data."""
import sys,sqlite3,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.db_table import init_db,DB_PATH
from utils.schedule_win import generate_windows_for_schedule

def main():
    init_db()
    tests=[('Complete Blood Count (CBC)','normal',15,650,0),('Lipid Profile','normal',20,1500,0),('Liver Function Test (LFT)','normal',20,1800,0),('Thyroid Profile','normal',30,2200,0),('Ultrasound Abdomen','special',30,3500,1),('ECG','special',20,1200,1)]
    with sqlite3.connect(DB_PATH) as c:
        if c.execute('SELECT COUNT(*) FROM tests').fetchone()[0]:
            print('Catalogue already populated; no demo data added.');return
        doctor=str(uuid.uuid4());c.execute('INSERT INTO doctors(doctor_id,doctor_name,specialization,contact_info) VALUES(?,?,?,?)',(doctor,'Demo Clinician','Diagnostic services',None))
        for name,category,duration,price,requires in tests:
            tid=str(uuid.uuid4());c.execute('INSERT INTO tests(test_id,test_name,category,requires_booking,requires_doctor,price,duration) VALUES(?,?,?,?,?,?,?)',(tid,name,category,1,requires,price,str(duration)))
            if requires:c.execute('INSERT INTO test_doctor_assignments(assignment_id,test_id,test_name,doctor_id,doctor_name) VALUES(?,?,?,?,?)',(str(uuid.uuid4()),tid,name,doctor,'Demo Clinician'))
            for day in range(5):
                sid=str(uuid.uuid4());c.execute('INSERT INTO test_schedule(schedule_id,test_id,day_of_week,opens_at,closes_at,is_closed) VALUES(?,?,?,?,?,?)',(sid,tid,day,'08:00','16:00',0));generate_windows_for_schedule(tid,sid,120,c)
    print('Synthetic catalogue, doctor and weekday schedules created. Prices are illustrative, not real lab prices.')
if __name__=='__main__': main()
