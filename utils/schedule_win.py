"""Schedule window generation, using the caller's transaction when supplied."""
import sqlite3, uuid, re
from datetime import datetime, timedelta
from contextlib import closing
from backend.db_table import DB_PATH


def duration_minutes(value):
    raw=str(value or '30').strip()
    if re.fullmatch(r'\d{1,2}:\d{2}',raw):
        h,m=map(int,raw.split(':')); n=h*60+m
        if m>=60: raise ValueError('Invalid duration')
    elif re.fullmatch(r'\d+(?:\s*min(?:utes?)?)?',raw,re.I): n=int(raw.split()[0].removesuffix('min')) if ' ' in raw else int(re.match(r'\d+',raw).group())
    else: raise ValueError('Duration must be minutes or HH:MM')
    if not 1<=n<=480: raise ValueError('Duration must be 1–480 minutes')
    return n


def generate_windows_for_schedule(test_id,schedule_id,window_minutes,conn=None):
    if conn is None:
        with closing(sqlite3.connect(DB_PATH)) as db,db:
            db.execute('BEGIN IMMEDIATE'); return generate_windows_for_schedule(test_id,schedule_id,window_minutes,db)
    row=conn.execute('SELECT opens_at,closes_at,is_closed FROM test_schedule WHERE schedule_id=?',(schedule_id,)).fetchone()
    if not row: raise ValueError('Schedule not found')
    old={(a,b):wid for wid,a,b in conn.execute('SELECT window_id,window_start,window_end FROM test_schedule_windows WHERE schedule_id=?',(schedule_id,))}
    conn.execute('DELETE FROM test_schedule_windows WHERE schedule_id=?',(schedule_id,))
    if row[2]: return
    start,end=map(lambda v:datetime.strptime(v,'%H:%M'),row[:2])
    minutes=int((end-start).total_seconds()/60)
    duration=duration_minutes(conn.execute('SELECT duration FROM tests WHERE test_id=?',(test_id,)).fetchone()[0])
    if minutes<=0 or not 1<=window_minutes<=480: raise ValueError('Invalid schedule or window length')
    windows=[]
    while start<end:
        stop=min(start+timedelta(minutes=window_minutes),end)
        windows.append((start.strftime('%H:%M'),stop.strftime('%H:%M'),int((stop-start).total_seconds()/60)//duration));start=stop
    # Preserve the original 75% capacity policy, without offering windows too short for a test.
    total=sum(n for _,_,n in windows); target=max(int(total*.75),1) if total else 0
    caps=[int(n*.75) for _,_,n in windows]
    for i,(_,_,n) in enumerate(windows):
        if sum(caps)>=target: break
        if caps[i]<n: caps[i]+=1
    for i,(a,b,_) in enumerate(windows):
        conn.execute('INSERT INTO test_schedule_windows(window_id,test_id,schedule_id,window_index,window_start,window_end,max_tests) VALUES(?,?,?,?,?,?,?)',(old.get((a,b),str(uuid.uuid4())),test_id,schedule_id,i,a,b,caps[i]))
