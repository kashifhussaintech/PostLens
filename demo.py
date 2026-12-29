"""Generate interactive snapshots using the real pipeline in an isolated folder."""
import json, tempfile, subprocess, sys
from pathlib import Path
base=Path(__file__).resolve().parent
def build(output=None):
    profile=json.loads((base/'profile.json').read_text(encoding='utf8'))
    profile['suppress']=['iris@example.com']
    original=json.loads((base/'data/sample_posts.json').read_text(encoding='utf8'))[0]
    posts=[]
    for i,(name,city) in enumerate([('Maya','Austin, TX'),('Noah','Dallas, TX'),('Zoe','Seattle, WA'),('Iris','Boston, MA'),('Sam','Denver, CO')]):
        posts.append(dict(original,id=i+1,author_name=name+' Reed',location=city+', US',
            post_text='Java Developer | C2C contract for Spring Boot ticketing APIs. Contact '+name.lower()+'@example.com',
            url='https://example.com/post/'+str(i if i==4 else i+1)+'?ref='+name))
    posts[-1]['url']='https://example.com/post/1?ref=repost'
    snapshots=[]
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)
        (folder/'data').mkdir()
        (folder/'profile.json').write_text(json.dumps(profile))
        def capture(title,note,*args):
            (folder/'data/sample_posts.json').write_text(json.dumps(posts))
            subprocess.run([sys.executable,str(base/'main.py'),'--java','--simulate','--days','7',*args],cwd=td,check=True,stdout=subprocess.DEVNULL)
            data=json.loads((folder/'out/simulation-java'/profile['email']/'review.json').read_text(encoding='utf8'))[0]
            snapshots.append(dict(data,title=title,note=note))
        capture('01  ·  First run','Java Developer  /  US C2C   ·   Five fictional contacts, one opt-out and one repeated posting.')
        posts[0]['post_text']=posts[0]['post_text'].replace('maya@example.com','MAYA@example.com')
        capture('02  ·  Repeat run','Same inputs with different email capitalisation. The earlier outreach is still on record.')
        capture('03  ·  Day 7','Maya replied. Noah and Zoe qualify for a single reminder in their original threads.','--follow','--advance','7','--reply','maya@example.com')
        capture('04  ·  Day 14','The reply and both earlier reminders prevent any additional delivery.','--follow','--advance','14')
    page=(base/'review.html').read_text(encoding='utf8').replace('/*DATA*/[]',json.dumps(snapshots).replace('<','\\u003c'))
    (output or base/'PostLens-Outreach.html').write_text(page,encoding='utf8')
    return snapshots
if __name__=='__main__':
    for s in build(): print(s['title'],[r['status'] for r in s['rows']])
