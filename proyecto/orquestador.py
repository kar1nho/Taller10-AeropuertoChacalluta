"""El orquestador de la saga:   python3 orquestador.py
Recibe solicitudes (POST /sagas), ejecuta los pasos de CFG['pasos'] llamando a los servicios,
compensa si algo falla, guarda una bitacora en disco y avisa cada evento por WebSocket (/ws).

Reglas de la saga (iguales para todos los proyectos):
- Cada llamada a un servicio usa el timeout CFG['timeout_paso'].  Resultado de una llamada:
      'OK' (codigo 200) | 'RECHAZO' (el servicio respondio otro codigo) | 'SIN_RESPUESTA' (timeout o caido)
- Pasos 'reservar' (compensables): si fallan, se compensa lo ya hecho en orden inverso.
    Si fallo por SIN_RESPUESTA tambien se compensa ESE paso (no sabemos si alcanzo a ejecutarse).
- Paso pivote ('emitir'): una sola llamada. Si falla, se compensan los pasos anteriores.
- Ultimo paso ('notificar'): se reintenta hasta CFG['reintentos_final'] veces esperando
    CFG['espera_reintento'] segundos. Si no se logra, la saga termina COMPLETADA_SIN_NOTIFICAR.
- Las compensaciones se reintentan (hasta CFG['reintentos_comp'] veces) hasta lograrlas.
- Estado final:  COMPLETADA | COMPENSADA (fallo del paso 1 en adelante) | RECHAZADA (fallo del paso 0)
"""
import json
import os
import threading
import time

from cfg import CAMPO_OP, CAMPO_REC, CAMPO_SOL, CFG, DATOS, ruta, url
from mini import App, ServicioNoDisponible, error, llamar_servicio
from lamport import RelojLamport

app = App('orquestador')
RUTA_BIT = os.path.join(DATOS, 'bitacora.log')
SAGAS = {}            # id de operacion -> saga (diccionario, ver nueva_saga)
EVENTOS = []          # todos los eventos, en orden (cada uno lleva su 'seq')
SEQ = 0               # ultimo numero de secuencia usado
CERROJO = threading.RLock()   # protege SEQ, EVENTOS, la bitacora y los envios por WebSocket
reloj = RelojLamport()


def nueva_saga(op, solicitante, recursos):
    return {'op': op, 'solicitante': solicitante, 'recursos': recursos, 'estado': 'EN_CURSO',
            'fallo': None, 'incierto': False, 'motivo': None,
            'pasos': [{'nombre': p['nombre'], 'estado': 'PENDIENTE'} for p in CFG['pasos']]}


def resumen(s):
    return {'op': s['op'], 'estado': s['estado'], 'motivo': s['motivo'],
            'pasos': [{'nombre': p['nombre'], 'estado': p['estado']} for p in s['pasos']]}


def anotar(entrada):
    """Gancho: agrega datos a cada evento antes de escribirlo (lo usa el modulo extra)."""
    entrada['lamport'] = reloj.tick()


def hablar(i, accion, cuerpo):
    """Hace la llamada HTTP al servicio i. Devuelve (codigo, datos). Lanza ServicioNoDisponible."""
    cuerpo = dict(cuerpo, lamport=reloj.tick())
    codigo, datos = llamar_servicio(url(i, ruta(i, accion)), 'POST', cuerpo, espera=CFG['timeout_paso'])
    if isinstance(datos, dict) and 'lamport' in datos:
        reloj.recibir(datos['lamport'])
    return codigo, datos


# ------------------------------------------------------------------ bitacora y WebSocket
def registrar(evento):
    """Agrega un evento a la bitacora y lo difunde. evento es un dict con al menos 'tipo' y 'op'."""
    global SEQ
    with CERROJO:
        SEQ += 1
        entrada = dict(evento, seq=SEQ, t=time.time())
        anotar(entrada)

        carpeta = os.path.dirname(RUTA_BIT)
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)

        with open(RUTA_BIT, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entrada, ensure_ascii=False) + '\n')
            f.flush()
            os.fsync(f.fileno())

        EVENTOS.append(entrada)
        difundir(entrada)
        return entrada


def difundir(entrada):
    """Manda el evento a todas las pantallas conectadas por WebSocket."""
    for conexion in list(app.conexiones()):
        try:
            conexion.enviar(entrada)
        except Exception:
            pass


def al_conectar(conexion):
    """Se llama cuando una pantalla se conecta a /ws.  conexion.consulta trae lo que vaya despues del ?"""
    with CERROJO:
        estado_inicial = {
            'tipo': 'estado',
            'seq': SEQ,
            'sagas': [resumen(s) for s in SAGAS.values()],
        }
        conexion.enviar(estado_inicial)

        consulta = getattr(conexion, 'consulta', None) or {}
        desde_raw = consulta.get('desde')
        if isinstance(desde_raw, list):
            desde_raw = desde_raw[0] if desde_raw else None

        if desde_raw is not None:
            try:
                desde = int(desde_raw)
            except (TypeError, ValueError):
                desde = None
            if desde is not None:
                for ev in EVENTOS:
                    if ev.get('seq', 0) > desde:
                        conexion.enviar(ev)


# ------------------------------------------------------------------ la saga
def llamar_paso(s, n, accion):
    """Ejecuta la accion ('reservar', 'liberar', 'emitir' o 'notificar') del paso n de la saga s.
    Devuelve 'OK', 'RECHAZO' o 'SIN_RESPUESTA' segun las reglas de arriba."""
    servicio = CFG['pasos'][n]['servicio']
    recurso = s['recursos'][min(n, 2)]
    cuerpo = {CAMPO_OP: s['op'], CAMPO_REC: [recurso]}
    try:
        codigo, _ = hablar(servicio, accion, cuerpo)
    except ServicioNoDisponible:
        return 'SIN_RESPUESTA'
    return 'OK' if codigo == 200 else 'RECHAZO'


def correr_saga(s):
    """Lleva la saga hasta un estado final. Tambien sirve para RETOMAR una saga a medias (ver recuperar):
    no repitas los pasos que ya estan OK, y si ya hay un fallo registrado (s['fallo']) sigue con la compensacion."""
    pasos = CFG['pasos']
    op = s['op']

    # FASE 1 (solo si s['fallo'] es None)
    if s['fallo'] is None:
        for n, p in enumerate(pasos):
            if s['pasos'][n]['estado'] == 'OK':
                continue

            es_ultimo = (n == len(pasos) - 1)
            reintentable = bool(p.get('reintentable')) or (es_ultimo and p.get('accion') == 'notificar')
            max_intentos = CFG.get('reintentos_final', 1) if reintentable else 1
            espera = CFG.get('espera_reintento', 0.3)

            resultado = 'RECHAZO'
            for intento in range(1, max_intentos + 1):
                registrar({
                    'tipo': 'paso_intento',
                    'op': op,
                    'paso': n,
                    'nombre': p['nombre'],
                    'intento': intento,
                })
                resultado = llamar_paso(s, n, p['accion'])
                if resultado == 'OK':
                    with CERROJO:
                        s['pasos'][n]['estado'] = 'OK'
                    registrar({
                        'tipo': 'paso_ok',
                        'op': op,
                        'paso': n,
                        'nombre': p['nombre'],
                    })
                    break

                if reintentable and intento < max_intentos:
                    time.sleep(espera)
            else:
                if reintentable:
                    motivo = f"{p['nombre']}:{resultado}"
                    with CERROJO:
                        s['pasos'][n]['estado'] = 'FALLO'
                        s['motivo'] = motivo
                        s['estado'] = 'COMPLETADA_SIN_NOTIFICAR'
                    registrar({
                        'tipo': 'fin',
                        'op': op,
                        'estado': 'COMPLETADA_SIN_NOTIFICAR',
                        'motivo': motivo,
                    })
                    return

                motivo = f"{p['nombre']}:{resultado}"
                incierto = (resultado == 'SIN_RESPUESTA')
                with CERROJO:
                    s['pasos'][n]['estado'] = 'FALLO'
                    s['fallo'] = n
                    s['incierto'] = incierto
                    s['motivo'] = motivo
                registrar({
                    'tipo': 'paso_fallo',
                    'op': op,
                    'paso': n,
                    'nombre': p['nombre'],
                    'motivo': motivo,
                    'incierto': incierto,
                })
                break
        else:
            with CERROJO:
                s['estado'] = 'COMPLETADA'
            registrar({'tipo': 'fin', 'op': op, 'estado': 'COMPLETADA'})
            return

    # FASE 2 (compensacion)
    with CERROJO:
        fallo = s['fallo']
        incierto = bool(s.get('incierto'))
        motivo = s.get('motivo')

    inicio_comp = fallo if incierto else fallo - 1
    reintentos_comp = CFG.get('reintentos_comp', 30)
    espera_comp = CFG.get('espera_reintento', 0.3)

    for k in range(inicio_comp, -1, -1):
        p = pasos[k]
        accion_comp = p.get('compensa')
        if not accion_comp:
            continue

        with CERROJO:
            estado_actual = s['pasos'][k]['estado']

        if estado_actual == 'COMPENSADO':
            continue
        if estado_actual != 'OK' and not (k == fallo and incierto):
            continue

        for _ in range(reintentos_comp):
            res_comp = llamar_paso(s, k, accion_comp)
            if res_comp == 'OK':
                with CERROJO:
                    s['pasos'][k]['estado'] = 'COMPENSADO'
                registrar({
                    'tipo': 'comp_ok',
                    'op': op,
                    'paso': k,
                    'nombre': p['nombre'],
                })
                break
            time.sleep(espera_comp)

    estado_final = 'RECHAZADA' if fallo == 0 else 'COMPENSADA'
    with CERROJO:
        s['estado'] = estado_final
    registrar({
        'tipo': 'fin',
        'op': op,
        'estado': estado_final,
        'motivo': motivo,
    })


def recuperar():
    """Se llama al arrancar. Lee la bitacora (si existe), reconstruye SAGAS, SEQ y EVENTOS, y vuelve a
    lanzar (en hilos) las sagas que quedaron a medias."""
    global SEQ
    if not os.path.exists(RUTA_BIT):
        return

    sagas_a_retomar = []
    with CERROJO:
        SAGAS.clear()
        EVENTOS.clear()
        SEQ = 0

        with open(RUTA_BIT, 'r', encoding='utf-8') as f:
            for linea in f:
                linea = linea.strip()
                if not linea:
                    continue
                try:
                    ev = json.loads(linea)
                except json.JSONDecodeError:
                    continue

                EVENTOS.append(ev)
                seq_ev = ev.get('seq', 0)
                if isinstance(seq_ev, int) and seq_ev > SEQ:
                    SEQ = seq_ev

                tipo = ev.get('tipo')
                op = ev.get('op')
                if not op:
                    continue

                if tipo == 'inicio':
                    saga = nueva_saga(op, ev.get('solicitante', ''), ev.get('recursos', []))
                    SAGAS[op] = saga
                elif tipo == 'paso_ok':
                    saga = SAGAS.get(op)
                    idx = ev.get('paso')
                    if saga and isinstance(idx, int) and 0 <= idx < len(saga['pasos']):
                        saga['pasos'][idx]['estado'] = 'OK'
                elif tipo == 'paso_fallo':
                    saga = SAGAS.get(op)
                    idx = ev.get('paso')
                    if saga and isinstance(idx, int) and 0 <= idx < len(saga['pasos']):
                        saga['pasos'][idx]['estado'] = 'FALLO'
                        saga['fallo'] = idx
                        saga['incierto'] = bool(ev.get('incierto', False))
                        saga['motivo'] = ev.get('motivo')
                elif tipo == 'comp_ok':
                    saga = SAGAS.get(op)
                    idx = ev.get('paso')
                    if saga and isinstance(idx, int) and 0 <= idx < len(saga['pasos']):
                        saga['pasos'][idx]['estado'] = 'COMPENSADO'
                elif tipo == 'fin':
                    saga = SAGAS.get(op)
                    if saga:
                        saga['estado'] = ev.get('estado', saga['estado'])
                        if ev.get('motivo') is not None:
                            saga['motivo'] = ev.get('motivo')

        for saga in SAGAS.values():
            if saga['estado'] == 'EN_CURSO':
                sagas_a_retomar.append(saga)

    for saga in sagas_a_retomar:
        threading.Thread(target=correr_saga, args=(saga,), daemon=True).start()


# ------------------------------------------------------------------ lo de abajo ya viene resuelto
@app.get('/salud')
def salud(s):
    return 200, {'servicio': 'orquestador', 'ok': True, 'sagas': len(SAGAS)}


@app.post('/sagas')
def crear(s):
    c = s.cuerpo or {}
    op, sol, rec = c.get(CAMPO_OP), c.get(CAMPO_SOL), c.get(CAMPO_REC)
    if not (isinstance(op, str) and op and isinstance(sol, str) and sol and isinstance(rec, list)
            and len(rec) == 3 and all(isinstance(r, str) and r for r in rec)):
        return error(400, 'solicitud_invalida', 'se necesita %s, %s y %s (lista de 3)' % (CAMPO_OP, CAMPO_SOL, CAMPO_REC))
    with CERROJO:
        if op in SAGAS:                                 # mismo id: es la misma solicitud, no se repite
            return 200, resumen(SAGAS[op])
        saga = nueva_saga(op, sol, rec)
        SAGAS[op] = saga
        registrar({'tipo': 'inicio', 'op': op, 'solicitante': sol, 'recursos': rec})
    threading.Thread(target=correr_saga, args=(saga,), daemon=True).start()
    return 202, resumen(saga)


@app.get('/sagas/<op>')
def ver(s):
    saga = SAGAS.get(s.parametros['op'])
    return (200, resumen(saga)) if saga else error(404, 'saga_no_existe', 'no existe esa operacion')


@app.get('/sagas')
def listar(s):
    return 200, [resumen(x) for x in SAGAS.values()]


app.websocket('/ws', al_conectar)


if __name__ == '__main__':
    try:
        recuperar()
    except NotImplementedError:
        print('AVISO: recuperar() todavia no esta implementada; el orquestador arranca sin recuperar la bitacora', flush=True)
    app.ejecutar(CFG['puertos']['orquestador'])