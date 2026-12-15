import asyncio, json, os, secrets, sqlite3, uuid
from contextlib import closing
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from backend.crud_backend import verify_admin_token, VALID_TOKENS, Booking, get_bookings, get_all_tests, get_all_doctors
from backend import rag
from datetime import date

router=APIRouter(prefix='/api')
CHAT_DB='data/conversations.db'
locks={}

def init():
    Path('data').mkdir(exist_ok=True)
    with closing(sqlite3.connect(CHAT_DB)) as c,c:
        c.execute('CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)')
        c.execute('CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, thread TEXT, role TEXT, content TEXT, events TEXT)')

def owner(request):
    return request.cookies.get('labflow_session','')

def owned(thread,request):
    with closing(sqlite3.connect(CHAT_DB)) as c:
        if not owner(request) or not c.execute('SELECT 1 FROM conversations WHERE id=? AND owner=?',(thread,owner(request))).fetchone(): raise HTTPException(404,'Conversation not found')

def session(request,response):
    token=owner(request) or secrets.token_urlsafe(32)
    response.set_cookie('labflow_session',token,httponly=True,samesite='strict',secure=os.getenv('COOKIE_SECURE')=='1',max_age=86400*7)
    return token

@router.get('/health')
def health(): return {'status':'ok','ai_configured':bool(os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY'))}

@router.post('/auth/logout')
def logout(request:Request,response:Response):
    VALID_TOKENS.pop(request.cookies.get('labflow_admin'),None); response.delete_cookie('labflow_admin'); return {'success':True}

@router.get('/dashboard',dependencies=[Depends(verify_admin_token)])
def dashboard():
    rows=get_bookings(); today=date.today().isoformat()
    return {'bookings':len(rows),'today':sum(x['booking_date']==today for x in rows),'tests':len(get_all_tests()),'doctors':len(get_all_doctors()),'recent':rows[-6:][::-1]}

@router.post('/conversations')
def new_conversation(request:Request,response:Response):
    token=session(request,response); thread=str(uuid.uuid4())
    with closing(sqlite3.connect(CHAT_DB)) as c,c: c.execute('INSERT INTO conversations(id,owner,title) VALUES(?,?,?)',(thread,token,'New conversation'))
    return {'id':thread,'title':'New conversation'}

@router.get('/conversations')
def conversations(request:Request):
    with closing(sqlite3.connect(CHAT_DB)) as c:
        return [{'id':i,'title':t} for i,t in c.execute('SELECT id,title FROM conversations WHERE owner=? ORDER BY created DESC',(owner(request),))]

@router.get('/conversations/{thread}')
def history(thread:str,request:Request):
    owned(thread,request)
    with closing(sqlite3.connect(CHAT_DB)) as c:
        return [{'role':r,'content':m,'events':json.loads(e or '[]')} for r,m,e in c.execute('SELECT role,content,events FROM messages WHERE thread=? ORDER BY id',(thread,))]

@router.delete('/conversations/{thread}')
async def delete_conversation(thread:str,request:Request):
    owned(thread,request)
    async with locks.setdefault(thread,asyncio.Lock()):
        # Delete checkpoints even after an API restart, not only when graph was initialized.
        import aiosqlite
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        async with aiosqlite.connect('data/checkpoints.db') as conn:
            saver=AsyncSqliteSaver(conn); await saver.adelete_thread(thread)
        with closing(sqlite3.connect(CHAT_DB)) as c,c:
            c.execute('DELETE FROM messages WHERE thread=?',(thread,)); c.execute('DELETE FROM conversations WHERE id=?',(thread,))
    return {'success':True}

async def get_graph(app):
    async with app.state.graph_lock:
        if not getattr(app.state,'graph',None):
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
            import aiosqlite
            from langgraph_mcp_backend import build_graph
            conn=await aiosqlite.connect('data/checkpoints.db')
            try: app.state.graph=await build_graph(AsyncSqliteSaver(conn)); app.state.checkpoint_conn=conn
            except Exception: await conn.close(); raise
        return app.state.graph

def unpack(value):
    """Normalize MCP content blocks and structured content into JSON."""
    if isinstance(value,str):
        try: return json.loads(value)
        except ValueError: return value
    if isinstance(value,list):
        parts=[unpack(v.get('text',v)) if isinstance(v,dict) else unpack(v) for v in value]
        return parts[0] if len(parts)==1 else parts
    if isinstance(value,dict) and set(value)=={'result'}: return value['result']
    return value

async def mcp_call(name,args):
    from langchain_mcp_adapters.client import MultiServerMCPClient
    client=MultiServerMCPClient({'lab':{'url':os.getenv('MCP_URL','http://127.0.0.1:8005/mcp'),'transport':'streamable_http'}})
    try:
        async with client.session('lab') as sess:
            res=await sess.call_tool(name,args)
            if res.isError: raise HTTPException(502,'Lab operation failed')
            payload=unpack(res.structuredContent or [p.model_dump() for p in res.content])
            if name=='list_lab_tests' and isinstance(payload,dict) and 'test_id' in payload: return [payload]
            return payload
    except HTTPException: raise
    except Exception: raise HTTPException(503,'Lab operations service unavailable')

@router.get('/public/tests')
async def tests(): return await mcp_call('list_lab_tests',{})

@router.get('/public/slots/{test_id}/{day}')
async def slots(test_id:str,day:str): return await mcp_call('check_available_slots',{'test_id':test_id,'booking_date':day})

class Confirmation(BaseModel):
    test_id:str; window_id:str; booking_date:date; patient_name:str=Field(min_length=1,max_length=120); patient_mobile:str=Field(min_length=7,max_length=20); doctor_id:str|None=None; request_id:uuid.UUID; confirmed:bool=False

@router.post('/public/confirm')
async def confirm(data:Confirmation):
    if not data.confirmed: raise HTTPException(400,'Explicit confirmation is required')
    result=await mcp_call('confirm_booking',data.model_dump(mode='json',exclude={'confirmed'}))
    if not isinstance(result,dict) or not result.get('success'): raise HTTPException(409,result.get('error','Booking failed') if isinstance(result,dict) else 'Booking failed')
    return result

class ChatInput(BaseModel):
    thread_id:str; message:str=Field(min_length=1,max_length=4000)

@router.post('/chat/stream')
async def chat(data:ChatInput,request:Request):
    owned(data.thread_id,request)
    try: graph=await get_graph(request.app)
    except Exception: raise HTTPException(503,'AI unavailable. Configure Gemini and start the MCP server.')
    async def stream():
        from langchain_core.messages import HumanMessage, AIMessage, ToolMessage
        def emit(event): return json.dumps(event,ensure_ascii=False)+'\n'
        events=[]; answer=''
        async with locks.setdefault(data.thread_id,asyncio.Lock()):
            owned(data.thread_id,request)
            with closing(sqlite3.connect(CHAT_DB)) as c,c:
                c.execute('INSERT INTO messages(thread,role,content,events) VALUES(?,?,?,?)',(data.thread_id,'user',data.message,'[]'))
                c.execute('UPDATE conversations SET title=? WHERE id=? AND title=?',(data.message[:55],data.thread_id,'New conversation'))
            try:
                # Stream completed graph steps; no private reasoning or raw tool traces.
                async for update in graph.astream({'messages':[HumanMessage(content=data.message)]},config={'configurable':{'thread_id':data.thread_id},'recursion_limit':16},stream_mode='updates'):
                    for node,value in update.items():
                        for m in (value or {}).get('messages',[]):
                            if isinstance(m,ToolMessage):
                                artifact=getattr(m,'artifact',None)
                                payload=unpack(artifact.get('structured_content') or m.content) if isinstance(artifact,dict) else unpack(m.content); event={'type':'tool','name':m.name,'data':{}}
                                if m.name=='search_lab_knowledge' and isinstance(payload,dict): event['data']={'sources':[{'source':s['source'],'page':s['page']} for s in payload.get('sources',[])]}
                                if m.name=='check_available_slots' and isinstance(payload,dict): event['data']=payload
                                events.append(event); yield emit(event)
                            elif isinstance(m,AIMessage) and not m.tool_calls:
                                answer=m.content if isinstance(m.content,str) else ''.join(p.get('text','') for p in m.content if isinstance(p,dict) and p.get('type')=='text')
                                yield emit({'type':'answer','text':answer})
                with closing(sqlite3.connect(CHAT_DB)) as c,c: c.execute('INSERT INTO messages(thread,role,content,events) VALUES(?,?,?,?)',(data.thread_id,'assistant',answer,json.dumps(events)))
                yield emit({'type':'done'})
            except Exception:
                yield emit({'type':'error','message':'The AI request failed. Try again or use direct booking.'})
    return StreamingResponse(stream(),media_type='application/x-ndjson',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

@router.get('/knowledge',dependencies=[Depends(verify_admin_token)])
def knowledge():
    try: return rag.documents()
    except Exception: raise HTTPException(503,'Knowledge base unavailable. Check embedding configuration.')

@router.post('/knowledge',dependencies=[Depends(verify_admin_token)])
async def upload(file:UploadFile=File(...)):
    data=await file.read(10*1024*1024+1)
    try: return await asyncio.to_thread(rag.ingest,file.filename or 'document.pdf',data)
    except HTTPException: raise
    except Exception: raise HTTPException(422,'Indexing failed. Check PDF and Gemini embedding configuration.')

@router.delete('/knowledge/{doc_id}',dependencies=[Depends(verify_admin_token)])
def remove(doc_id:str): rag.delete(doc_id); return {'success':True}
