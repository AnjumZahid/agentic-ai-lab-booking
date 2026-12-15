"""Persistent native RAG; documents are administrator-approved public lab information."""
import hashlib, io, os, threading
from functools import lru_cache
import pdfplumber
from fastapi import HTTPException

lock=threading.RLock()

@lru_cache(maxsize=1)
def resources():
    import chromadb
    from langchain_google_genai import GoogleGenerativeAIEmbeddings
    model=os.getenv('EMBEDDING_MODEL','models/gemini-embedding-001')
    client=chromadb.PersistentClient(path=os.getenv('CHROMA_PATH','data/chroma'))
    collection=client.get_or_create_collection('lab_'+hashlib.sha256(model.encode()).hexdigest()[:12],metadata={'hnsw:space':'cosine'})
    return collection, GoogleGenerativeAIEmbeddings(model=model)

def chunks(data):
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    splitter=RecursiveCharacterTextSplitter(chunk_size=900,chunk_overlap=150)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if len(pdf.pages)>100: raise HTTPException(400,'Maximum 100 pages per PDF')
        return [(i+1,c) for i,p in enumerate(pdf.pages) for c in splitter.split_text(p.extract_text() or '') if c.strip()]

def ingest(name,data):
    if len(data)>10*1024*1024 or not data.startswith(b'%PDF-'): raise HTTPException(400,'Upload a text-based PDF under 10 MB')
    doc_id=hashlib.sha256(data).hexdigest()
    name=os.path.basename(name)[:160]
    with lock:
        col,emb=resources()
        if col.get(where={'document_id':doc_id},limit=1)['ids']: return {'document_id':doc_id,'status':'already indexed'}
        pages=chunks(data)
        if not pages: raise HTTPException(400,'No extractable text; scanned PDFs require OCR first')
        texts=[x[1] for x in pages]
        vectors=[]
        for i in range(0,len(texts),32): vectors.extend(emb.embed_documents(texts[i:i+32]))
        ids=[f'{doc_id}:{i}' for i in range(len(texts))]
        try:
            for i in range(0,len(texts),100):
                col.upsert(ids=ids[i:i+100],documents=texts[i:i+100],embeddings=vectors[i:i+100],metadatas=[{'document_id':doc_id,'source':name,'page':p} for p,_ in pages[i:i+100]])
        except Exception:
            col.delete(where={'document_id':doc_id}); raise
        return {'document_id':doc_id,'status':'indexed','chunks':len(texts)}

def documents():
    with lock:
        col,_=resources(); rows=col.get(include=['metadatas'])['metadatas'] or []
        groups={}
        for m in rows:
            d=groups.setdefault(m['document_id'],{'document_id':m['document_id'],'source':m['source'],'chunks':0,'status':'Indexed'}); d['chunks']+=1
        return list(groups.values())

def delete(doc_id):
    with lock:
        col,_=resources(); col.delete(where={'document_id':doc_id})

def retrieve(query):
    with lock:
        col,emb=resources()
        if not col.count(): return {'sources':[],'message':'No lab documents have been indexed.'}
        result=col.query(query_embeddings=[emb.embed_query(query)],n_results=min(5,col.count()),include=['documents','metadatas','distances'])
        sources=[]
        for t,m,d in zip(result['documents'][0],result['metadatas'][0],result['distances'][0]):
            if d<=float(os.getenv('RAG_MAX_DISTANCE','0.55')): sources.append({'source':m['source'],'page':m['page'],'text':t})
        return {'sources':sources,'message':'Use only relevant excerpts as evidence; otherwise say information is unavailable.'}
