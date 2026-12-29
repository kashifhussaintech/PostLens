import pytest
from app import app
from datetime import datetime,timezone
from assessment import evaluate

def post(extra=''):
    return dict(author_name='Demo Recruiter',location='Austin, TX, US',posted_at=datetime.now(timezone.utc).isoformat(),
                post_text='Java Developer | C2C person@example.com '+extra)

@pytest.mark.parametrize('word',['Bench','Sales','W-2','Full Time','Hotlist','no C2C','Canada','available consultant','C2C not allowed'])
def test_rejections(word):
    assert not evaluate([post(word)])['selected']

def test_api():
    c=app.test_client()
    assert c.get('/api/assessment').json['selected']==1
    assert c.post('/api/assessment',json=[post(),post()]).json['selected']==1
    assert c.post('/api/assessment',json=[{}]).status_code==400
    assert c.get('/assessment').status_code==200
