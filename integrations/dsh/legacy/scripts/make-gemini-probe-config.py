"""Make an isolated DSH overlay using a local, existing credential reference.

Only the selected profile route is copied; keys remain in the DSH credential
service. Do not print the input config, provider URL, or credential metadata.
"""
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

import yaml

source, target = map(Path, sys.argv[1:])
patch = yaml.safe_load(source.read_text(encoding='utf-8-sig'))
item, = [row for row in patch if row.get('id') == 'llm-pi-ai']
provider = item['config']['providers']['custom']
model, = [r for r in provider['models'] if r.get('id') == 'gemini-3.8-flash-high']
url = urlsplit(provider['baseURL'])
if url.scheme not in {'http', 'https'} or not url.hostname or url.username or url.password or url.query or url.fragment:
    raise SystemExit('Existing provider route does not fit the secret-free overlay')
if provider.get('apiKeyEnv') != 'CUSTOM_API_KEY' or provider.get('api') != 'openai-completions':
    raise SystemExit('Unexpected provider route; no changes made')
public = {k: provider[k] for k in ('displayName', 'baseURL', 'api', 'defaultInput', 'apiKeyEnv') if k in provider}
public['models'] = [{k:model[k] for k in ('id','name','input','reasoning','contextWindow','maxTokens') if k in model}]
rows = [{'id':'llm-pi-ai','name':'@deepseek-ai/dsh-llm-pi-ai','config':{'providers':{'custom':public}}}]
with target.open('x', encoding='utf-8') as stream:
    json.dump(rows, stream, ensure_ascii=False)
