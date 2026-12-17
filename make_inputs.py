"""Pin this checkout and the compiled Ancilla binary for a local build."""
from pathlib import Path
import hashlib,json,sys
here=Path(__file__).resolve().parent
def main():
    if len(sys.argv)!=2:
        raise SystemExit("Supply the path to the compiled deus_ancilla.exe")
    files={n:here/n for n in ['index.html','suite.js','suite.css','portable_ui.js']}
    for f in (here/'portable_backend').glob('*.py'):
        files[f.name]=f
    for n in ('disk_inventory.ps1','ancilla_v1.deus','brainslayer_roar.wav','bs_task_manager.ico','voice_daemon.ps1'):
        files[n if n in ('disk_inventory.ps1','ancilla_v1.deus') else 'ancilla_bin/'+n]=here/'assets'/n
    files['ancilla_bin/deus_ancilla.exe']=Path(sys.argv[1]).resolve()
    pins=[dict(name=n,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),source=str(p)) for n,p in sorted(files.items())]
    (here/'build').mkdir(exist_ok=True)
    (here/'build'/'inputs.json').write_bytes((json.dumps({'files':pins},indent=2)+'\n').encode())
    print('Pinned',len(pins),'source files')
if __name__=='__main__':main()
