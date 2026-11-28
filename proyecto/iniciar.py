"""Levanta todo con un solo comando:  python3 iniciar.py            (borra datos/ y arranca limpio)
                                      python3 iniciar.py --conservar (no borra datos/)
Si un componente se cae, lo vuelve a levantar.  Ctrl+C detiene todo."""
import os
import shutil
import subprocess
import sys
import time

from cfg import AQUI, CFG, DATOS

if '--conservar' not in sys.argv:
    shutil.rmtree(DATOS, ignore_errors=True)
    os.makedirs(DATOS, exist_ok=True)

COMPONENTES = [('servicio.py', ['0']), ('servicio.py', ['1']), ('servicio.py', ['2']), ('orquestador.py', []),
               ('gateway.py', [])]
if CFG.get('extra') == 'balanceador':
    COMPONENTES += [('gateway.py', [str(CFG['puertos']['gateway2'])]), ('balanceador.py', [])]


def lanzar(c):
    return subprocess.Popen([sys.executable, '-u', os.path.join(AQUI, c[0])] + c[1], cwd=AQUI)


procesos = [lanzar(c) for c in COMPONENTES]
print('Todo arriba. Gateway en http://127.0.0.1:%d' % CFG['puertos']['gateway'], flush=True)
try:
    while True:
        time.sleep(0.5)
        for k, p in enumerate(procesos):
            if p.poll() is not None:
                print('>> %s %s se cayo; se reinicia' % (COMPONENTES[k][0], ' '.join(COMPONENTES[k][1])), flush=True)
                procesos[k] = lanzar(COMPONENTES[k])
except KeyboardInterrupt:
    pass
finally:
    for p in procesos:
        if p.poll() is None:
            p.terminate()
