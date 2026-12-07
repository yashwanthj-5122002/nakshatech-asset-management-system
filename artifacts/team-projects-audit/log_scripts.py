import json, runpy, sys
from pathlib import Path
from fastapi.testclient import TestClient

original = TestClient.request
out = Path('/results')
def logged(self, method, url, **kwargs):
    caller = sys._getframe(1)
    result = original(self, method, url, **kwargs)
    if caller.f_code.co_name == 'req':
        expected = caller.f_locals['status']
        row = dict(suite=current, method=method, path=url, actor=kwargs.get('headers',{}).get('X-Test-User'), expected=expected, actual=result.status_code, status='PASS' if expected==result.status_code else 'FAIL', line=caller.f_back.f_lineno)
        with (out/'script-http.jsonl').open('a',encoding='utf-8') as log:
            log.write(json.dumps(row)+'\n')
    return result

TestClient.request = logged
current = sys.argv[1]
runpy.run_path('/testsrc/scripts/'+current+'.py',run_name='__main__')

