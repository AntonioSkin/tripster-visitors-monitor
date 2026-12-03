"""Isolated task 8 state on GitHub; no changes to other monitors' files."""
import base64
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class GitHubStore:
    def __init__(self):
        self.base = 'https://api.github.com/repos/' + os.environ['GITHUB_REPOSITORY'] + '/contents/'
        self.headers = {'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'],
                        'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json'}

    def read(self, path):
        self.check(path)
        try:
            with urlopen(Request(self.base + path + '?ref=main', headers=self.headers), timeout=30) as r:
                data = json.load(r)
        except HTTPError as e:
            if e.code == 404:
                return None, None
            raise RuntimeError(f'GitHub read HTTP {e.code}') from None
        return json.loads(base64.b64decode(data['content'])), data['sha']

    def write(self, path, value, sha=None):
        self.check(path)
        body = {'branch': 'main', 'message': 'Save task 8 state: ' + path,
                'content': base64.b64encode(json.dumps(value, ensure_ascii=False, indent=2).encode()).decode()}
        if sha:
            body['sha'] = sha
        req = Request(self.base + path, data=json.dumps(body).encode(), headers=self.headers, method='PUT')
        with urlopen(req, timeout=30) as r:
            return json.load(r)['content']['sha']

    @staticmethod
    def check(path):
        if not path.startswith('data/monthly/') or '..' in path or '?' in path:
            raise ValueError('Outside task 8 state directory')
