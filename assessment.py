"""One decision per post, shared by the API and command line."""
import re
from datetime import datetime, timedelta, timezone
from filters import country_of, matched_keywords
from extractor import EMAIL, extract_info

def evaluate(posts, now=None):
    now = now or datetime.now(timezone.utc)
    if not isinstance(posts,list) or len(posts)>100:
        raise ValueError("Supply a list of up to 100 posts.")
    seen=set()
    results=[]
    for p in posts:
        if not isinstance(p,dict) or not all(isinstance(p.get(k),str) and p[k].strip()
                    for k in ('post_text','posted_at','location','author_name')):
            raise ValueError('Each post needs text, timestamp, location and author.')
        stamp=datetime.fromisoformat(p['posted_at'].replace('Z','+00:00'))
        if stamp.tzinfo is None: raise ValueError('Include time zones.')
        text=p['post_text']
        info=extract_info(text)
        title=info['job_title'] or text.strip().splitlines()[0].split('|')[0]
        keywords=matched_keywords(EMAIL.sub('',text))
        blocked=[k for k in keywords if k not in ('Java Developer','C2C')]
        if not timedelta(0)<=now-stamp<timedelta(days=1): reason='Outside 24 hours'
        elif country_of(p['location'])!='US' or re.search(r'\b(India|Canada|Pune|Noida|Toronto|Mexico|UK)\b',text,re.I): reason='Outside US'
        elif blocked: reason='Excluded • '+blocked[0]
        elif not re.search(r'\bjava\s+developer\b',title,re.I) or re.search(r'\b(QA|DevOps|Salesforce|tester)\b',title,re.I): reason='Different role'
        elif 'C2C' not in keywords or re.search(r'\b(no|not accepting|cannot do|without)\s+c2c\b|\bc2c\s+(not|unavailable)|no third parties|available consultants?|candidate available|marketing my consultant|hot list',text,re.I): reason='No C2C opening'
        elif not info['email']: reason='No email'
        elif info['email'] in seen: reason='Duplicate'
        else:
            reason='Selected'
            seen.add(info['email'])
        results.append(dict(id=p.get('id'),title=title,location=p['location'],reason=reason,
                    contact=dict(**info,name=p['author_name'],url=p.get('url','')) if reason=='Selected' else None))
    return dict(total=len(posts),selected=len(seen),results=results)
