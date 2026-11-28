"""NO EDITAR. Lee config.json (el contrato y los parametros de TU proyecto) y deja a mano atajos."""
import json
import os

AQUI = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(AQUI, 'config.json'), encoding='utf-8'))

CAMPO_OP = CFG['campos']['op']                 # nombre del campo que identifica la operacion
CAMPO_REC = CFG['campos']['recursos']          # nombre del campo con la lista de recursos
CAMPO_SOL = CFG['campos']['solicitante']       # nombre del campo con quien hace la solicitud
DATOS = os.path.join(AQUI, 'datos')            # carpeta donde se guardan bitacora y almacenes
os.makedirs(DATOS, exist_ok=True)


def url(i, ruta=''):
    """URL base del servicio i (0, 1 o 2) mas una ruta."""
    return 'http://127.0.0.1:%d%s' % (CFG['servicios'][i]['puerto'], ruta)


def ruta(i, accion):
    """Ruta completa de una accion del servicio i. accion: reservar, liberar, emitir, notificar."""
    s = CFG['servicios'][i]
    return s['base'] + s['ops'][accion]


URL_ORQUESTADOR = 'http://127.0.0.1:%d' % CFG['puertos']['orquestador']
URL_GATEWAY = 'http://127.0.0.1:%d' % CFG['puertos']['gateway']
