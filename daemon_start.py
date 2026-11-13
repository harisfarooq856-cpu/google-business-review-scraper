import subprocess
import time
import os

os.system("pkill -f '8780'")
time.sleep(1)

env = os.environ.copy()
env['LD_LIBRARY_PATH'] = '/home/inceptial/gbr-review-scraper/libs:' + env.get('LD_LIBRARY_PATH', '')
env['PLAYWRIGHT_BROWSERS_PATH'] = '/home/inceptial/.cache/ms-playwright'

with open('/home/inceptial/gbr-review-scraper/service.log', 'w') as log_file:
    p = subprocess.Popen(
        ['/home/inceptial/gbr-review-scraper/venv/bin/python3', '-m', 'uvicorn', 'server:app', '--host', '127.0.0.1', '--port', '8780', '--workers', '1'],
        cwd='/home/inceptial/gbr-review-scraper',
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        start_new_session=True
    )
    print(f'Started PID: {p.pid}')
