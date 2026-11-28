"""Cliente de consola:  python3 cliente.py <solicitante> <recurso1> <recurso2> <recurso3> [id_op]
Envia una solicitud al gateway y espera hasta ver el estado final."""
import sys
import time

from cfg import CAMPO_OP, CAMPO_REC, CAMPO_SOL, CFG, URL_GATEWAY
from mini import llamar_servicio

if len(sys.argv) < 5:
    print(__doc__)
    sys.exit(1)
H = {'X-Clave': CFG['clave']}
cuerpo = {CAMPO_SOL: sys.argv[1], CAMPO_REC: sys.argv[2:5]}
if len(sys.argv) > 5:
    cuerpo[CAMPO_OP] = sys.argv[5]
codigo, datos = llamar_servicio(URL_GATEWAY + '/solicitudes', 'POST', cuerpo, 5, H)
print(codigo, datos)
if codigo in (200, 202):
    op = datos['op']
    for _ in range(60):
        _, d = llamar_servicio(URL_GATEWAY + '/solicitudes/' + op, 'GET', None, 5, H)
        if d and d.get('estado') != 'EN_CURSO':
            print('FINAL:', d['estado'], [(p['nombre'], p['estado']) for p in d['pasos']])
            break
        time.sleep(0.3)
