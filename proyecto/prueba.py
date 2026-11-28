"""Verificador automatico:  python3 prueba.py      (con todo arriba: python3 iniciar.py en otra terminal)
Imprime cada verificacion y escribe salida.txt (adjuntalo en tu entrega).
Las verificaciones usan nombres unicos, asi que puedes repetirlas sin reiniciar."""
import json
import os
import sys
import threading
import time
import uuid

from cfg import AQUI, CAMPO_OP, CAMPO_REC, CAMPO_SOL, CFG, URL_GATEWAY, URL_ORQUESTADOR, ruta, url
from mini import ServicioNoDisponible, llamar_servicio
from wscliente import ClienteWS

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
CLAVE = {'X-Clave': CFG['clave']}
PASOS = CFG['pasos']
CAP = min(s['capacidad'] for s in CFG['servicios'])
RESULTADOS = []


# ------------------------------------------------------------------ utilidades
def unico(prefijo):
    return '%s-%s' % (prefijo, uuid.uuid4().hex[:8])


def gw(metodo, r, cuerpo=None, clave=True):
    return llamar_servicio(URL_GATEWAY + r, metodo, cuerpo, 8, CLAVE if clave else None)


def directo(i, accion, op, recursos):
    return llamar_servicio(url(i, ruta(i, accion)), 'POST', {CAMPO_OP: op, CAMPO_REC: recursos}, 8)


def falla(destino, **kw):
    """destino: 0..2 (servicio) o 'orq'."""
    base = URL_ORQUESTADOR if destino == 'orq' else url(destino)
    try:
        llamar_servicio(base + '/_falla', 'POST', kw, 3)
    except ServicioNoDisponible:
        pass


def cupo(i, recurso):
    c, d = llamar_servicio(url(i, '/estado'), 'GET', None, 8)
    return d['cupos'].get(recurso, CFG['servicios'][i]['capacidad'])


def estado_op(i, op):
    c, d = llamar_servicio(url(i, '/estado'), 'GET', None, 8)
    return (d['ops'].get(op) or {}).get('estado')


def nueva(recursos=None, op=None):
    op = op or unico('op')
    recursos = recursos or [unico('r') for _ in range(3)]
    c, d = gw('POST', '/solicitudes', {CAMPO_OP: op, CAMPO_SOL: 'prueba', CAMPO_REC: recursos})
    return op, recursos, c, d


def esperar(op, tmax=25):
    fin = time.time() + tmax
    d = None
    while time.time() < fin:
        try:
            c, d = gw('GET', '/solicitudes/' + op)
            if c == 200 and d['estado'] != 'EN_CURSO':
                return d
        except ServicioNoDisponible:
            pass
        time.sleep(0.15)
    return d


def agotar(i, recurso):
    """Gasta todo el cupo de un recurso del servicio i (directo, con operaciones de relleno)."""
    for _ in range(CFG['servicios'][i]['capacidad']):
        directo(i, 'reservar', unico('relleno'), [recurso])


def serv(n):
    return PASOS[n]['servicio']


def verificacion(nombre, nucleo=True):
    def deco(f):
        RESULTADOS.append([nombre, f, nucleo, None, ''])
        return f
    return deco


def ok(cond, detalle=''):
    if not cond:
        raise AssertionError(detalle)


# ------------------------------------------------------------------ verificaciones
@verificacion('01 todo responde /salud')
def v01():
    for u in [URL_GATEWAY, URL_ORQUESTADOR] + [url(i) for i in range(3)]:
        c, d = llamar_servicio(u + '/salud', 'GET', None, 3)
        ok(c == 200, '%s /salud dio %s' % (u, c))


@verificacion('02 el gateway rechaza sin clave (401)')
def v02():
    c, _ = gw('POST', '/solicitudes', {CAMPO_SOL: 'x', CAMPO_REC: ['a', 'b', 'c']}, clave=False)
    ok(c == 401, 'se esperaba 401 y fue %s' % c)
    c, _ = llamar_servicio(URL_GATEWAY + '/solicitudes', 'POST', {CAMPO_SOL: 'x', CAMPO_REC: ['a', 'b', 'c']}, 5, {'X-Clave': 'mala'})
    ok(c == 401, 'con clave mala se esperaba 401 y fue %s' % c)


@verificacion('03 el gateway valida el cuerpo (400)')
def v03():
    for cuerpo in ({CAMPO_SOL: 'x', CAMPO_REC: ['a', 'b']}, {CAMPO_REC: ['a', 'b', 'c']},
                   {CAMPO_SOL: 'x', CAMPO_REC: 'abc'}, {CAMPO_SOL: 'x', CAMPO_REC: ['a', '', 'c']}):
        c, _ = gw('POST', '/solicitudes', cuerpo)
        ok(c == 400, 'con %s se esperaba 400 y fue %s' % (cuerpo, c))


@verificacion('04 camino feliz: COMPLETADA y un cupo consumido en cada servicio')
def v04():
    op, rec, c, d = nueva()
    ok(c in (200, 202), 'POST dio %s' % c)
    d = esperar(op)
    ok(d and d['estado'] == 'COMPLETADA', 'estado final %s' % (d and d['estado']))
    for k in range(3):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'] - 1, 'cupo del paso %d no bajo exactamente 1' % k)


@verificacion('05 idempotencia: reservar dos veces la misma operacion consume un solo cupo')
def v05():
    op, r = unico('op'), unico('r')
    c1, _ = directo(0, 'reservar', op, [r])
    c2, _ = directo(0, 'reservar', op, [r])
    ok(c1 == 200 and c2 == 200, 'codigos %s y %s' % (c1, c2))
    ok(cupo(0, r) == CFG['servicios'][0]['capacidad'] - 1, 'el cupo bajo mas de 1')


@verificacion('06 idempotencia: liberar dos veces devuelve el cupo una sola vez')
def v06():
    op, r = unico('op'), unico('r')
    directo(0, 'reservar', op, [r])
    c1, _ = directo(0, 'liberar', op, [r])
    c2, _ = directo(0, 'liberar', op, [r])
    ok(c1 == 200 and c2 == 200, 'codigos %s y %s' % (c1, c2))
    ok(cupo(0, r) == CFG['servicios'][0]['capacidad'], 'el cupo quedo en %s' % cupo(0, r))


@verificacion('07 liberar antes de reservar: el reservar tardio se rechaza (409)')
def v07():
    op, r = unico('op'), unico('r')
    c1, _ = directo(0, 'liberar', op, [r])
    c2, d2 = directo(0, 'reservar', op, [r])
    ok(c1 == 200, 'liberar dio %s' % c1)
    ok(c2 == 409, 'reservar tardio dio %s (se esperaba 409)' % c2)
    ok(cupo(0, r) == CFG['servicios'][0]['capacidad'], 'se consumio un cupo que no debia')


@verificacion('08 concurrencia: %d solicitudes por %d cupos -> exactamente %d completan' % (12, CAP, CAP))
def v08():
    rec = [unico('r') for _ in range(3)]
    ops = [unico('op') for _ in range(12)]
    hilos = [threading.Thread(target=nueva, args=(rec, o)) for o in ops]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    estados = [(esperar(o) or {}).get('estado') for o in ops]
    comp = estados.count('COMPLETADA')
    ok(comp == CAP, 'completaron %d (se esperaban %d): %s' % (comp, CAP, estados))
    for k in range(3):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'] - CAP, 'cupo del paso %d incorrecto' % k)


@verificacion('09 sin interbloqueo: reservas cruzadas [x,y] y [y,x] terminan en menos de 5 s')
def v09():
    x, y = unico('x'), unico('y')
    resp = []
    def lanzar(rec):
        try:
            resp.append(directo(0, 'reservar', unico('op'), rec)[0])
        except ServicioNoDisponible:
            resp.append('timeout')
    t0 = time.time()
    hilos = [threading.Thread(target=lanzar, args=(r,)) for r in ([x, y], [y, x]) * 3]
    [h.start() for h in hilos]
    [h.join(5) for h in hilos]
    ok(len(resp) == 6 and 'timeout' not in resp and time.time() - t0 < 5, 'respuestas %s en %.1f s' % (resp, time.time() - t0))
    for r in (x, y):
        ok(0 <= cupo(0, r) <= CFG['servicios'][0]['capacidad'], 'cupo fuera de rango en %s' % r)
    ok(cupo(0, x) == cupo(0, y), 'x e y deben tener el mismo cupo (siempre se reservan juntos)')


@verificacion('10 RECHAZADA: sin cupo en el paso 0 no se toca nada mas')
def v10():
    rec = [unico('r') for _ in range(3)]
    agotar(serv(0), rec[0])
    op, _, c, d = nueva(rec)
    d = esperar(op)
    ok(d and d['estado'] == 'RECHAZADA', 'estado %s' % (d and d['estado']))
    for k in (1, 2):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'], 'el paso %d consumio cupo' % k)


@verificacion('11 COMPENSADA: falla el paso 2 y se devuelven los cupos de los pasos 0 y 1')
def v11():
    rec = [unico('r') for _ in range(3)]
    agotar(serv(2), rec[2])
    op, _, c, d = nueva(rec)
    d = esperar(op)
    ok(d and d['estado'] == 'COMPENSADA', 'estado %s' % (d and d['estado']))
    for k in (0, 1):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'], 'el cupo del paso %d no se devolvio' % k)


@verificacion('12 COMPENSADA: falla el pivote (emitir) y se devuelven todos los cupos')
def v12():
    rec = [unico('r') for _ in range(3)]
    falla(serv(3), fallar=1, ruta=ruta(serv(3), PASOS[3]['accion']))
    try:
        op, _, c, d = nueva(rec)
        d = esperar(op)
    finally:
        falla(serv(3), limpiar=True)
    ok(d and d['estado'] == 'COMPENSADA', 'estado %s' % (d and d['estado']))
    for k in range(3):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'], 'el cupo del paso %d no se devolvio' % k)


@verificacion('13 el ultimo paso se reintenta: notificar falla 2 veces y la saga igual COMPLETA')
def v13():
    rec = [unico('r') for _ in range(3)]
    falla(serv(4), fallar=2, ruta=ruta(serv(4), PASOS[4]['accion']))
    try:
        op, _, c, d = nueva(rec)
        d = esperar(op)
    finally:
        falla(serv(4), limpiar=True)
    ok(d and d['estado'] == 'COMPLETADA', 'estado %s' % (d and d['estado']))
    ok(estado_op(serv(4), op) == 'NOTIFICADO', 'el servicio no quedo NOTIFICADO')


@verificacion('14 timeout: un servicio que no responde -> COMPENSADA y sin cupos colgados')
def v14():
    rec = [unico('r') for _ in range(3)]
    falla(serv(1), congelar=CFG['timeout_paso'] * 2 + 0.5, ruta=ruta(serv(1), PASOS[1]['accion']))
    try:
        op, _, c, d = nueva(rec)
        d = esperar(op, 40)
    finally:
        time.sleep(CFG['timeout_paso'] * 2 + 1)
        falla(serv(1), limpiar=True)
    ok(d and d['estado'] == 'COMPENSADA', 'estado %s' % (d and d['estado']))
    time.sleep(1)
    for k in range(3):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'], 'cupo colgado en el paso %d' % k)


@verificacion('15 WebSocket: estado inicial, eventos ordenados y reconexion sin huecos (?desde=N)')
def v15():
    ws = ClienteWS(URL_ORQUESTADOR.replace('http', 'ws') + '/ws')
    ws.conectar()
    m = ws.recibir()
    ok(m.get('tipo') == 'estado' and 'seq' in m, 'el primer mensaje debe ser tipo estado con seq: %s' % m)
    op, _, c, d = nueva()
    vistos = []
    while True:
        m = ws.recibir()
        vistos.append(m['seq'])
        if m.get('tipo') == 'fin' and m['op'] == op:
            break
    ok(vistos == sorted(set(vistos)), 'seq no estrictamente creciente: %s' % vistos)
    ws.cerrar()
    op2, _, c, d = nueva()                      # ocurre mientras la pantalla esta desconectada
    esperar(op2)
    ws = ClienteWS(URL_ORQUESTADOR.replace('http', 'ws') + '/ws?desde=%d' % vistos[-1])
    ws.conectar()
    ws.recibir()                                # estado
    nuevos = []
    while True:
        m = ws.recibir()
        nuevos.append(m['seq'])
        if m.get('tipo') == 'fin' and m['op'] == op2:
            break
    ok(nuevos[0] == vistos[-1] + 1 or all(n > vistos[-1] for n in nuevos), 'se repitieron eventos: %s' % nuevos)
    ok(nuevos == list(range(nuevos[0], nuevos[0] + len(nuevos))), 'hay huecos en la reconexion: %s' % nuevos)
    ws.cerrar()


@verificacion('16 recuperacion: el orquestador muere a mitad de la saga y al reiniciar la termina')
def v16():
    rec = [unico('r') for _ in range(3)]
    falla(serv(3), congelar=CFG['timeout_paso'] * 0.75, ruta=ruta(serv(3), PASOS[3]['accion']))
    op, _, c, d = nueva(rec)
    fin = time.time() + 10
    while time.time() < fin:                    # esperar a que lleguen a reservar los 3 y quede en el pivote
        c, d = gw('GET', '/solicitudes/' + op)
        if c == 200 and [p['estado'] for p in d['pasos'][:3]] == ['OK'] * 3:
            break
        time.sleep(0.05)
    try:
        llamar_servicio(URL_ORQUESTADOR + '/_matar', 'POST', {}, 3)
    except ServicioNoDisponible:
        pass
    time.sleep(1)
    d = esperar(op, 30)
    falla(serv(3), limpiar=True)
    ok(d and d['estado'] == 'COMPLETADA', 'estado final %s (iniciar.py debe reiniciar el orquestador)' % (d and d['estado']))
    for k in range(3):
        ok(cupo(serv(k), rec[k]) == CFG['servicios'][serv(k)]['capacidad'] - 1, 'cupo del paso %d no quedo consumido exactamente una vez' % k)


@verificacion('E1 Lamport: cada evento de la bitacora trae su reloj logico', nucleo=False)
def e1():
    ws = ClienteWS(URL_ORQUESTADOR.replace('http', 'ws') + '/ws')
    ws.conectar(); ws.recibir()
    op, _, c, d = nueva()
    eventos = []
    while True:
        m = ws.recibir(); eventos.append(m)
        if m.get('tipo') == 'fin' and m['op'] == op:
            break
    ws.cerrar()
    ok(all(isinstance(e.get('lamport'), int) for e in eventos), 'faltan valores lamport')
    ls = [e['lamport'] for e in eventos]
    ok(all(a < b for a, b in zip(ls, ls[1:])), 'lamport no crece en el orquestador: %s' % ls)


@verificacion('E2 Lamport: los servicios responden con un reloj mayor al recibido', nucleo=False)
def e2():
    c, d = llamar_servicio(url(0, ruta(0, 'reservar')), 'POST', {CAMPO_OP: unico('op'), CAMPO_REC: [unico('r')], 'lamport': 500}, 5)
    ok(isinstance(d, dict) and d.get('lamport', 0) > 500, 'la respuesta debe traer lamport > 500: %s' % d)


@verificacion('E3 Lamport: el reloj nunca retrocede', nucleo=False)
def e3():
    vals = []
    for _ in range(3):
        c, d = llamar_servicio(url(0, ruta(0, 'notificar')), 'POST', {CAMPO_OP: unico('op'), CAMPO_REC: [], 'lamport': 3}, 5)
        vals.append(d['lamport'])
    ok(vals == sorted(set(vals)), 'lamport no estrictamente creciente: %s' % vals)


@verificacion('E4 Lamport: una solicitud con reloj alto sube el reloj del servicio', nucleo=False)
def e4():
    llamar_servicio(url(1, ruta(1, 'notificar')), 'POST', {CAMPO_OP: unico('op'), CAMPO_REC: [], 'lamport': 9000}, 5)
    c, d = llamar_servicio(url(1, ruta(1, 'notificar')), 'POST', {CAMPO_OP: unico('op'), CAMPO_REC: [], 'lamport': 1}, 5)
    ok(d['lamport'] > 9000, 'el reloj debia seguir sobre 9000: %s' % d)





def principal():
    t0 = time.time()
    lineas = ['Verificacion de %s  (%s)' % (CFG['contexto'], time.strftime('%Y-%m-%d %H:%M:%S'))]
    puntos = total = 0
    for r in RESULTADOS:
        nombre, f, nucleo = r[0], r[1], r[2]
        try:
            f()
            ok_, det = True, ''
        except AssertionError as e:
            ok_, det = False, str(e)
        except Exception as e:
            ok_, det = False, '%s: %s' % (type(e).__name__, e)
        total += 1
        puntos += ok_
        lineas.append('%s  %s%s' % ('OK  ' if ok_ else 'FALLA', nombre, '' if ok_ else '\n        -> ' + det))
        print(lineas[-1], flush=True)
    lineas.append('RESULTADO: %d de %d verificaciones  (%.0f s)' % (puntos, total, time.time() - t0))
    print(lineas[-1])
    with open(os.path.join(AQUI, 'salida.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lineas) + '\n')


if __name__ == '__main__':
    principal()
