"""Start only this package's backend/frontend; stop both together on Ctrl+C."""
from pathlib import Path
import json,os,shutil,socket,subprocess,sys,time,urllib.request,signal
ROOT=Path(__file__).resolve().parents[1]
backend_port=int(os.environ.get('CANOPY_BACKEND_PORT','8011'))
frontend_port=int(os.environ.get('CANOPY_FRONTEND_PORT','5179'))
python=ROOT/'backend/.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
npm=shutil.which('npm.cmd' if os.name=='nt' else 'npm')
if not python.exists() or not npm or not (ROOT/'frontend/node_modules').is_dir():
    sys.exit('Run the setup steps in README.md first (backend .venv and frontend npm ci).')
for port in (backend_port,frontend_port):
    with socket.socket() as s:
        try:s.bind(('127.0.0.1',port))
        except OSError:sys.exit(f'Port {port} is occupied. Stop that service or set CANOPY_BACKEND_PORT/CANOPY_FRONTEND_PORT. Refusing to connect to another project.')
env=os.environ.copy();env.setdefault('CANOPY_DEV_SAMPLE','0')
env.setdefault('CANOPY_CORS_ORIGINS',f'http://127.0.0.1:{frontend_port},http://localhost:{frontend_port}')
env['VITE_API_BASE_URL']=f'http://127.0.0.1:{backend_port}'
children=[]
try:
    children.append(subprocess.Popen([str(python),'-m','uvicorn','api.main:app','--host','127.0.0.1','--port',str(backend_port)],cwd=ROOT/'backend',env=env,start_new_session=(os.name!='nt')))
    for _ in range(100):
        if children[0].poll() is not None:sys.exit('Backend failed to start. Read the error above; check boundaries and dataset paths.')
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{backend_port}/health',timeout=1) as response:health=json.load(response)
            if health.get('mode')!='india_v6':sys.exit('Unexpected backend mode. Refusing to start the frontend.')
            break
        except (OSError,ValueError):time.sleep(.2)
    else:sys.exit('Backend did not become ready within 20 seconds.')
    children.append(subprocess.Popen([npm,'run','dev','--','--host','127.0.0.1','--port',str(frontend_port),'--strictPort'],cwd=ROOT/'frontend',env=env,start_new_session=(os.name!='nt')))
    print(f'\nCanopy: http://127.0.0.1:{frontend_port}/\nAPI docs: http://127.0.0.1:{backend_port}/docs\nSample mode: {health.get("dev_sample",False)}. Press Ctrl+C to stop both.\n',flush=True)
    while all(p.poll() is None for p in children):time.sleep(.5)
except KeyboardInterrupt:pass
finally:
    for p in children:
        if p.poll() is None:
            if os.name=='nt':subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            else:os.killpg(p.pid,signal.SIGTERM)
    for p in children:
        try:p.wait(timeout=5)
        except subprocess.TimeoutExpired:p.kill()
