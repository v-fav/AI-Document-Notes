from __future__ import annotations
import json
from pathlib import Path
from statistics import mean
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app.core.config import settings
from app.ingestion.extract import extract_pages
from app.retrieval.chunking import make_chunks
from app.retrieval.search import hybrid_search

labels=json.loads((ROOT/'eval/retrieval_labels.json').read_text(encoding='utf8'))
results=[]
for row in labels:
 fixture=ROOT/'eval/fixtures'/row['fixture']
 pages,_=extract_pages(fixture,fixture.suffix,settings)
 chunks=make_chunks(pages,settings.chunk_size,settings.chunk_overlap)
 retrieved,_=hybrid_search(row['query'],chunks,top_k=5,enable_embeddings=False,embedding_model=settings.embedding_model)
 retrieved_text='\n'.join(c['text'].lower() for c in retrieved)
 gold=[p for p in row['relevant_phrases'] if p.lower() in '\n'.join(c['text'].lower() for c in chunks)]
 hits=[p for p in gold if p.lower() in retrieved_text]
 results.append({'id':row['id'],'gold_phrases':len(gold),'retrieved_gold':len(hits),'recall_at_5':len(hits)/len(gold) if gold else None,'missing':sorted(set(gold)-set(hits))})
values=[r['recall_at_5'] for r in results if r['recall_at_5'] is not None]
report={'method':'BM25 only; phrase-level relevance proxy; manually inspect labels before treating as benchmark','top_k':5,'examples':results,'macro_recall_at_5':mean(values) if values else None,'target':0.85,'target_met':bool(values) and mean(values)>=0.85,'label_count':len(values)}
out=ROOT/'eval/runs/retrieval-bm25.json';out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(report,ensure_ascii=False,indent=2))
raise SystemExit(0 if report['target_met'] else 1)
