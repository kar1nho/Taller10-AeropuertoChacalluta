"""El gateway: la unica puerta de entrada.   python3 gateway.py [puerto]
  POST /solicitudes           (requiere el encabezado X-Clave)  -> reenvia a POST /sagas del orquestador
  GET  /solicitudes/<op>      (requiere X-Clave)                -> reenvia a GET  /sagas/<op>"""
import sys
import uuid

from cfg import CAMPO_OP, CAMPO_REC, CAMPO_SOL, CFG, URL_ORQUESTADOR
from mini import App, ServicioNoDisponible, error, llamar_servicio

PUERTO = int(sys.argv[1]) if len(sys.argv) > 1 else CFG['puertos']['gateway']
app = App('gateway:%d' % PUERTO)



def clave_valida(solicitud):
    """True si la solicitud trae el encabezado X-Clave igual a CFG['clave']."""
    clave = solicitud.encabezados.get('x-clave')
    return clave == CFG['clave']

def cuerpo_valido(cuerpo):
    """True si el cuerpo contiene los campos requeridos y sus valores son válidos."""

    if not isinstance(cuerpo, dict):
        return False

    solicitante = cuerpo.get(CAMPO_SOL)
    recursos = cuerpo.get(CAMPO_REC)

    if not isinstance(solicitante, str) or not solicitante.strip():
        return False

    if not isinstance(recursos, list) or len(recursos) != 3:
        return False

    for recurso in recursos:
        if not isinstance(recurso, str) or not recurso.strip():
            return False

    if CAMPO_OP in cuerpo:
        operacion = cuerpo[CAMPO_OP]

        if not isinstance(operacion, str) or not operacion.strip():
            return False

    return True


def reenviar(metodo, ruta, cuerpo=None):
    """Llama al orquestador y devuelve (codigo, cuerpo). Si el orquestador no responde: 502."""

    try:
        codigo, respuesta = llamar_servicio(
            URL_ORQUESTADOR + ruta,
            metodo,
            cuerpo
        )

    except ServicioNoDisponible:
        return error(
            502,
            'orquestador_no_disponible',
            'El orquestador no responde'
        )

    if isinstance(respuesta, dict):
        respuesta = dict(respuesta)
        respuesta['instancia'] = PUERTO

    return codigo, respuesta

# ------------------------------------------------------------------ lo de abajo ya viene resuelto
@app.get('/salud')
def salud(s):
    return 200, {'servicio': 'gateway', 'instancia': PUERTO, 'ok': True}


@app.post('/solicitudes')
def crear(s):
    if not clave_valida(s):
        return error(401, 'clave_invalida', 'falta o es incorrecto el encabezado X-Clave')
    if not cuerpo_valido(s.cuerpo):
        return error(400, 'solicitud_invalida', 'se necesita %s y %s (lista de 3)' % (CAMPO_SOL, CAMPO_REC))
    cuerpo = dict(s.cuerpo)
    cuerpo.setdefault(CAMPO_OP, 'op-' + uuid.uuid4().hex[:10])
    return reenviar('POST', '/sagas', cuerpo)


@app.get('/solicitudes/<op>')
def ver(s):
    if not clave_valida(s):
        return error(401, 'clave_invalida', 'falta o es incorrecto el encabezado X-Clave')
    return reenviar('GET', '/sagas/' + s.parametros['op'])


if __name__ == '__main__':
    app.ejecutar(PUERTO)
