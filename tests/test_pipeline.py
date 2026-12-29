import json, csv, sys, subprocess
from pathlib import Path
from email import policy, message_from_bytes
from main import shortlist, rank
from datetime import datetime
import pytest

root=Path(__file__).resolve().parents[1]
profile=json.loads((root/'profile.json').read_text(encoding='utf8'))
posts=json.loads((root/'data/sample_posts.json').read_text(encoding='utf8'))
now=datetime.fromisoformat('2026-12-18T05:24:00+00:00')

@pytest.mark.parametrize('change',[{'location':'Toronto, Canada'},{'posted_at':'2026-12-16T05:24:00Z'},
    {'posted_at':'2026-12-19T05:24:00Z'},*({'post_text':s+' C2C a@example.com'} for s in
    ['QA Engineer','Java Developer Hotlist','Java Developer W2','Java Developer no C2C','Java Developer Full-Time'])])
def test_exclude(change):
    assert not shortlist([{**posts[0],**change}],profile,now)

def test_unique():
    jobs=shortlist(posts+posts,profile,now)
    assert len(jobs)==4
    assert rank(jobs[0],profile)[0]==profile['evidence'][0]

def test_lifecycle(tmp_path):
    (tmp_path/'data').mkdir()
    (tmp_path/'data/sample_posts.json').write_text(json.dumps(posts))
    def run(*args):
        subprocess.run([sys.executable,str(root/'main.py'),'--profile',str(root/'profile.json'),'--simulate',*args],cwd=tmp_path,check=True)
    run()
    run()
    folder=tmp_path/'out/simulation'/profile['email']
    rows=list(csv.DictReader((folder/'email_sent_history.csv').open()))
    assert len(rows)==4
    original=message_from_bytes((folder/rows[0]['email']/'draft.eml').read_bytes(),policy=policy.default)
    assert next(original.iter_attachments()).get_payload(decode=True).startswith(b'%PDF')
    run('--advance','2','--follow')
    assert not list(folder.glob('*/followup.eml'))
    run('--advance','4','--reply',rows[0]['email'],'--follow')
    assert len(list(folder.glob('*/followup.eml')))==3
    assert not (folder/rows[0]['email']/'followup.eml').exists()
    follow=message_from_bytes((folder/rows[1]['email']/'followup.eml').read_bytes())
    assert follow['In-Reply-To']==rows[1]['mid']
