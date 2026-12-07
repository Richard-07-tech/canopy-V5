"""Build the reviewable source+sample ZIP; never package dependencies or GADM downloads."""
from pathlib import Path
import hashlib,json,zipfile
ROOT=Path(__file__).resolve().parents[1]
EXCLUDE={'node_modules','.venv','.venv-py311-incomplete','__pycache__','.pytest_cache','.git','.DS_Store','boundaries'}
def include(p):
    rel=p.relative_to(ROOT)
    return p.is_file() and not any(s in EXCLUDE or s.startswith('.venv') for s in rel.parts) and p.name not in ('.env','.env.local') and p.suffix not in ('.pyc','.zip')
source=json.loads((ROOT/'docs/INPUT_SHA256.json').read_text())
changed=[name for name,h in source.items() if not (ROOT/name).exists() or hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=h]
added=[str(p.relative_to(ROOT)) for p in ROOT.rglob('*') if include(p) and str(p.relative_to(ROOT)) not in source and not str(p.relative_to(ROOT)).startswith('frontend/dist/')]
(ROOT/'CHANGED_FILES.txt').write_text('Modified from supplied package:\n'+'\n'.join(sorted(changed))+'\n\nAdded (excluding generated build):\n'+'\n'.join(sorted(added))+'\n')
# Science inputs must not change during frontend integration.
for name,h in source.items():
    if name.startswith('data_sample/') or name=='docs/golden_zonal_results.json':
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==h,name
files=sorted(p for p in ROOT.rglob('*') if include(p) and p.name!='MANIFEST.txt')
(ROOT/'MANIFEST.txt').write_text('\n'.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT).as_posix()}' for p in files)+'\n')
files.append(ROOT/'MANIFEST.txt')
out=ROOT.parent/'Canopy-Integrated.zip'
with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
    for p in files:z.write(p,Path('Canopy-Integrated')/p.relative_to(ROOT))
with zipfile.ZipFile(out) as z:
    assert z.testzip() is None
    assert all('\\' not in n for n in z.namelist())
assert out.stat().st_size<100_000_000
print(f'{out.name}: {out.stat().st_size/1e6:.2f} MB, {len(files)} files; archive integrity and original science-input hashes passed.')
