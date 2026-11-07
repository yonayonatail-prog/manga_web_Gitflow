import json
import os
from pathlib import Path

file = Path('/workspace/manga/config/builder.json')
config = json.loads(file.read_text())
config['comfy_url'] = os.environ.get('COMFY_URL', 'http://127.0.0.1:8188')
if os.environ.get('MANGA_MODE'):
    config['mode'] = os.environ['MANGA_MODE']
if os.environ.get('PLANNER_ENGINE') == 'llama' or os.environ.get('PLANNER_URL'):
    config['planner'] = {
        'enabled': True,
        'api_base': os.environ.get('PLANNER_URL', 'http://127.0.0.1:8080/v1'),
        'model': os.environ.get('PLANNER_MODEL', 'local-qwen'),
    }
    if os.environ.get('PLANNER_KEY_ENV'):
        config['planner']['key_env'] = os.environ['PLANNER_KEY_ENV']
file.write_text(json.dumps(config, ensure_ascii=False, indent=2))
