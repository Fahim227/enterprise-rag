import io
import logging
from pathlib import Path

from docx import Document

from pypdf import PdfReader

from app.aws import aws_client, embed
from app.config import settings
from app.db import connection, audit
from app.vector import upsert

logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
log=logging.getLogger('atlas.worker')

def parse(blob:bytes,suffix):
    if suffix == '.pdf':
        reader = PdfReader(io.BytesIO(blob))
        return [(i+1,page.extract_text()) for i,page in enumerate(reader.pages)]
    if suffix == '.docx':
        doc=Document(io.BytesIO(blob))
        # noinspection PyUnresolvedReferences
        return [(1,'\n'.join(p.text for p in doc.paragraphs))]
    return [(1, blob.decode('utf-8'))]

"""

yield:

• Pauses and Saves State: When Python hits yield text[pos:pos+size],
    it spits out the current text chunk to the caller and completely freezes the function right there.
    It remembers the current value of pos, text, size, and overlap.
    
• Resumes on Demand: The next time the calling code asks for another chunk (like in a for loop),
    the function wakes up immediately after the yield statement and continues executing the loop using the saved states.
    
• Saves Memory: If you are chunking a 100MB text file,
    creating a single Python list containing all those chunks would consume a large amount of memory. 
    Using yield keeps the memory footprint tiny because only one chunk exists in memory at any given moment.

"""
def chunks(text:str,size=1200,overlap=180):
    text = " ".join(text.split())
    pos = 0
    while pos<len(text):
        yield text[pos:pos+size]
        if pos+size>=len(text): break
        pos+=size-overlap

"""
main ingest works here 
The Main work of ingest is to convert the uploaded documents into embedding and save in to pincone

* First fetch the documents from postgres by s3_key


"""

def process_s3_key(key):
    s = settings()
    with connection() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE s3_key=%s FOR UPDATE", (key,)).fetchone()
        if not doc or doc['status'] == 'ready': return
        if doc['status'] not in ('pending', 'failed'): return
        conn.execute("UPDATE documents SET status='processing' WHERE id=%s",(doc['id'],))
    try:
        obj = aws_client('s3').get_object(Bucket=s.s3_bucket, Key=key)
        if obj['ContentLength']>s.max_upload_bytes: raise ValueError('Upload too large')
        blob=obj['Body'].read(s.max_upload_bytes+1)
        if len(blob)>s.max_upload_bytes: raise ValueError('Upload too large')
        if Path(key).suffix.lower()=='.pdf' and not blob.startswith(b'%PDF'): raise ValueError('Invalid PDF')
        pages = parse(blob, Path(key).suffix.lower())
        parts=[(page,part) for page,text in pages for part in chunks(text)]
        if not parts: raise ValueError('No extractable text; scanned PDFs need Textract OCR')
        vectors = []
        for i, (page, part) in enumerate(parts):
            vector = {'id':f'{doc["id"]}:{doc["current_version"]}:{i}',
                'values':embed(part),'metadata':{'document_id':str(doc['id']),
                'title':doc['title'],'page':page,'text':part,
                'owner_sub':doc['owner_sub'],'allowed_groups':doc['allowed_groups']}}
            vectors.append(vector)
        for i in range(0,len(vectors),50): upsert(doc["tenant_id"],vectors[i:i+50])
        with connection() as conn:
            conn.execute("UPDATE documents SET status='ready' WHERE id=%s", (doc['id'],))
            audit(conn, doc['owner_sub'], doc['tenant_id'], 'ingest_ready',
                  {'document_id': str(doc['id']), 'chunks': len(parts)})
        log.info('Ingested document %s chunks=%d', doc['id'], len(parts))
    except Exception:
        log.exception('Ingestion failed for key %s',key)
        with connection() as conn:
            conn.execute("UPDATE documents SET status='failed' WHERE id=%s", (doc['id'],))
        raise