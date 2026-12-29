from pathlib import Path
from types import SimpleNamespace
import json
from datetime import datetime,timezone
import pytest
import main
from outreach import address,exclusive,decision,source_key,reserve
from demo import build

def test_full_review(tmp_path):
    runs=build(tmp_path/'demo.html')
    assert [[r['status'] for r in run['rows']] for run in runs]==[
        ['Simulated']*3+['Do not contact','Repeated post'],
        ['Already contacted']*3+['Do not contact','Repeated post'],
        ['Replied','Simulated reminder','Simulated reminder'],
        ['Replied','Reminder already sent','Reminder already sent']]

def test_lock(tmp_path):
    with exclusive(tmp_path):
        with pytest.raises(RuntimeError):
            with exclusive(tmp_path): pass
    with exclusive(tmp_path): pass

def test_key():
    assert source_key('https://www.example.org/post/1/?ref=A')==source_key('https://example.org/post/1#b')
    assert address(' MAYA@Example.com ' )=='maya@example.com'

@pytest.mark.parametrize('bad',['../test','a\nb@example.net','a@b','a@foo..com'])
def test_invalid_address(bad):
    with pytest.raises(ValueError): address(bad)

@pytest.fixture
def live(tmp_path,monkeypatch):
    profile=json.loads(Path(main.__file__).with_name('profile.json').read_text(encoding='utf8'))
    profile['email']='demo@sender.test'
    monkeypatch.chdir(tmp_path)
    Path('p.json').write_text(json.dumps(profile))
    posts=[dict(id=i,author_name='Taylor',location='Austin, US',posted_at=datetime.now(timezone.utc).isoformat(),
                post_text='Java Developer | C2C contact user%d@test.invalid'%i,url='https://example.org/post/'+str(i)) for i in range(2)]
    Path('posts.json').write_text(json.dumps(posts))
    monkeypatch.setattr(main,'sync',lambda *_:None)
    sent=[]
    monkeypatch.setattr(main,'deliver',lambda m:sent.append(m))
    monkeypatch.setattr('builtins.input',lambda s:'SEND 2 APPROVED')
    args=SimpleNamespace(input='posts.json',profile='p.json',java=True,linkedin=False,live=True,batch=True,simulate=False,reply=None,follow=False,days=7,advance=0,limit=10,ai=False)
    return args,sent

def statuses():
    return [r['status'] for r in json.loads(Path('out/live/demo@sender.test/review.json').read_text())[0]['rows']]

def test_confirm_batch(live):
    args,sent=live
    main.run(args)
    main.run(args)
    assert len(sent)==2
    assert statuses()==['Already contacted']*2

def test_cancel(live,monkeypatch):
    args,sent=live
    monkeypatch.setattr('builtins.input',lambda s:'NO')
    main.run(args)
    assert not sent
    assert statuses()==['Ready']*2

def test_uncertain_smtp(live,monkeypatch):
    args,sent=live
    def trouble(m):
        sent.append(m)
        raise TimeoutError()
    monkeypatch.setattr(main,'deliver',trouble)
    with pytest.raises(TimeoutError):main.run(args)
    args.limit=1
    main.run(args)
    assert len(sent)==1
    assert statuses()==['Check Sent','Daily limit']

def test_domain_block(live):
    args,sent=live
    p=Path('p.json')
    p.write_text(json.dumps(dict(json.loads(p.read_text()),suppress=['@TEST.INVALID'])))
    main.run(args)
    assert not sent
    assert statuses()==['Do not contact']*2

def test_new_post_same_address(live):
    args,sent=live
    main.run(args)
    p=Path('posts.json')
    posts=json.loads(p.read_text())
    posts[0]['url']='https://example.org/post/new'
    posts[1]['post_text']='Java Developer C2C another@test.invalid'
    posts[1]['url']+='?source=other'
    p.write_text(json.dumps(posts))
    main.run(args)
    assert statuses()==['Already contacted','Repeated post']
    assert len(sent)==2
