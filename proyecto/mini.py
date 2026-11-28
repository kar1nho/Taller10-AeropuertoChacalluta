"""NO EDITAR. Mini servidor web con la biblioteca estandar de Python.

Da lo justo para el proyecto:
  * rutas REST que reciben una Solicitud y devuelven (codigo, cuerpo_json)
  * un WebSocket en una ruta (el servidor solo envia mensajes a las pantallas)
  * llamar_servicio(): para que un servicio le hable a otro por REST
Cada conexion se atiende en su propio hilo, igual que un servidor real con varios usuarios a la vez.
"""
import base64
import hashlib
import json
import os
import re
import socket
import struct
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import error as _er
from urllib import request as _rq
from urllib.parse import parse_qs, urlparse

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'  # constante del protocolo WebSocket (Clase 14)


def error(codigo, nombre, mensaje):
    """Atajo para responder un error:  return error(404, 'turno_no_existe', 'No existe ...')"""
    return codigo, {'error': nombre, 'mensaje': mensaje}


class Solicitud:
    """Lo que llega en una peticion: .parametros (de la ruta), .consulta (?a=b) y .cuerpo (JSON o None)."""

    def __init__(self, metodo, ruta, parametros, consulta, cuerpo, encabezados=None):
        self.metodo, self.ruta = metodo, ruta
        self.parametros, self.consulta, self.cuerpo = parametros, consulta, cuerpo
        self.encabezados = encabezados or {}   # nombres en minuscula: solicitud.encabezados.get('x-clave')


def _marco(opcode, carga):
    """Arma un marco WebSocket del servidor al cliente (sin mascara)."""
    n = len(carga)
    if n < 126:
        cabecera = struct.pack('>BB', 0x80 | opcode, n)
    elif n < 65536:
        cabecera = struct.pack('>BBH', 0x80 | opcode, 126, n)
    else:
        cabecera = struct.pack('>BBQ', 0x80 | opcode, 127, n)
    return cabecera + carga


class Conexion:
    """Una pantalla conectada por WebSocket."""

    def __init__(self, sock, consulta=None):
        self._sock = sock
        self.consulta = consulta or {}   # lo que venga despues del ? en la URL del WebSocket
        self._candado = threading.Lock()
        self.abierta = True

    def cerrar(self):
        """Cierra la conexion desde el servidor."""
        self._enviar_marco(0x8, b'\x03\xe8')
        self.abierta = False
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _enviar_marco(self, opcode, carga):
        with self._candado:
            if not self.abierta:
                return False
            try:
                self._sock.sendall(_marco(opcode, carga))
                return True
            except OSError:
                self.abierta = False
                return False

    def enviar(self, mensaje):
        """Envia un dict como texto JSON. Devuelve False si la conexion ya estaba cerrada."""
        return self._enviar_marco(0x1, json.dumps(mensaje, ensure_ascii=False).encode('utf-8'))


def _leer(rfile, n):
    datos = b''
    while len(datos) < n:
        trozo = rfile.read(n - len(datos))
        if not trozo:
            raise EOFError('conexion cerrada')
        datos += trozo
    return datos


class App:
    def __init__(self, nombre):
        self.nombre = nombre
        self._rutas = []
        self._ws = None
        self._conexiones = []
        self._cerrojo = threading.Lock()
        self._falla = {'congelar_hasta': 0.0, 'fallar': 0, 'ruta': ''}   # ganchos de prueba, ver /_falla

    # ---- registro de rutas: @app.get('/turnos/<numero>')  /  @app.post('/turnos')
    def _registrar(self, metodo, patron):
        regex = re.compile('^' + re.sub(r'<(\w+)>', r'(?P<\1>[^/]+)', patron) + '/?$')

        def decorador(funcion):
            self._rutas.append((metodo, regex, funcion))
            return funcion
        return decorador

    def get(self, patron):
        return self._registrar('GET', patron)

    def post(self, patron):
        return self._registrar('POST', patron)

    def websocket(self, ruta, al_conectar):
        """Habilita un WebSocket en `ruta`. Se llama a al_conectar(conexion) cuando se conecta una pantalla."""
        self._ws = (ruta, al_conectar)

    def conexiones(self):
        """Lista de las pantallas conectadas ahora mismo (objetos Conexion)."""
        with self._cerrojo:
            return [c for c in self._conexiones if c.abierta]

    # ---- atencion de peticiones
    def _responder(self, h, codigo, datos, t0):
        crudo = b'' if (datos is None or codigo == 204) else json.dumps(datos, ensure_ascii=False).encode('utf-8')
        h.send_response(codigo)
        h.send_header('Content-Type', 'application/json; charset=utf-8')
        h.send_header('Content-Length', str(len(crudo)))
        h.end_headers()
        h.wfile.write(crudo)
        print(f'[{self.nombre}] {h.command} {h.path} {codigo} {int((time.time() - t0) * 1000)}ms', flush=True)

    def _atender(self, h):
        t0 = time.time()
        url = urlparse(h.path)
        if (h.command == 'GET' and self._ws and url.path == self._ws[0]
                and h.headers.get('Upgrade', '').lower() == 'websocket'):
            return self._atender_websocket(h, t0)
        largo = int(h.headers.get('Content-Length') or 0)
        crudo = h.rfile.read(largo) if largo else b''
        cuerpo = None
        if crudo:
            try:
                cuerpo = json.loads(crudo.decode('utf-8'))
            except ValueError:
                cuerpo = None
        if url.path.startswith('/_'):
            return self._administrar(h, url.path, cuerpo, t0)
        aplica = self._falla['ruta'] in url.path
        espera = self._falla['congelar_hasta'] - time.time()
        if espera > 0 and aplica:                       # servicio "congelado": no responde hasta que pase el tiempo
            time.sleep(espera)
        if self._falla['fallar'] > 0 and aplica and url.path != '/salud':
            self._falla['fallar'] -= 1       # servicio "enfermo": falla las proximas n peticiones
            return self._responder(h, 503, {'error': 'servicio_con_falla', 'mensaje': 'falla inyectada'}, t0)
        codigo, datos = 404, {'error': 'ruta_no_existe', 'mensaje': f'No existe {h.command} {url.path}'}
        for metodo, regex, funcion in self._rutas:
            m = regex.match(url.path)
            if not m:
                continue
            if metodo != h.command:
                codigo, datos = 405, {'error': 'metodo_no_permitido', 'mensaje': f'{h.command} no vale en {url.path}'}
                continue
            consulta = {k: v[0] for k, v in parse_qs(url.query).items()}
            cabeceras = {k.lower(): v for k, v in h.headers.items()}
            try:
                codigo, datos = funcion(Solicitud(h.command, url.path, m.groupdict(), consulta, cuerpo, cabeceras))
            except Exception as e:  # un error tuyo no debe tumbar el servidor
                traceback.print_exc()
                codigo, datos = 500, {'error': 'error_interno', 'mensaje': f'{type(e).__name__}: {e}'}
            break
        self._responder(h, codigo, datos, t0)

    def _administrar(self, h, ruta, cuerpo, t0):
        """Ganchos para probar fallas (los usa quien evalua el sistema, no el sistema mismo)."""
        cuerpo = cuerpo or {}
        if ruta == '/_falla':
            if cuerpo.get('limpiar'):
                self._falla.update(congelar_hasta=0.0, fallar=0, ruta='')
            if 'ruta' in cuerpo:                 # opcional: la falla solo afecta rutas que contengan este texto
                self._falla['ruta'] = str(cuerpo['ruta'])
            if 'congelar' in cuerpo:
                self._falla['congelar_hasta'] = time.time() + float(cuerpo['congelar'])
            if 'fallar' in cuerpo:
                self._falla['fallar'] = int(cuerpo['fallar'])
            return self._responder(h, 200, {'ok': True}, t0)
        if ruta == '/_cortar_ws':
            for c in self.conexiones():
                c.cerrar()
            return self._responder(h, 200, {'ok': True}, t0)
        if ruta == '/_matar':
            self._responder(h, 200, {'ok': True}, t0)
            h.wfile.flush()
            os._exit(137)
        self._responder(h, 404, {'error': 'ruta_no_existe', 'mensaje': ruta}, t0)

    def _atender_websocket(self, h, t0):
        clave = h.headers.get('Sec-WebSocket-Key')
        if not clave:
            return self._responder(h, 400, {'error': 'falta_clave', 'mensaje': 'Falta Sec-WebSocket-Key'}, t0)
        aceptado = base64.b64encode(hashlib.sha1((clave + GUID).encode()).digest()).decode()
        h.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                       f'Sec-WebSocket-Accept: {aceptado}\r\n\r\n').encode())
        h.wfile.flush()
        print(f'[{self.nombre}] WS {h.path} 101 (conectada)', flush=True)
        con = Conexion(h.connection, {k: v[0] for k, v in parse_qs(urlparse(h.path).query).items()})
        with self._cerrojo:
            self._conexiones.append(con)
        try:
            try:
                self._ws[1](con)
            except Exception:
                traceback.print_exc()
            while True:  # lee lo que mande la pantalla: solo atendemos ping y cierre
                b1, b2 = _leer(h.rfile, 2)
                opcode, largo = b1 & 0x0F, b2 & 0x7F
                if largo == 126:
                    largo = struct.unpack('>H', _leer(h.rfile, 2))[0]
                elif largo == 127:
                    largo = struct.unpack('>Q', _leer(h.rfile, 8))[0]
                mascara = _leer(h.rfile, 4) if b2 & 0x80 else b''
                carga = _leer(h.rfile, largo)
                if mascara:
                    carga = bytes(b ^ mascara[i % 4] for i, b in enumerate(carga))
                if opcode == 0x8:      # cierre
                    con._enviar_marco(0x8, carga[:2])
                    break
                if opcode == 0x9:      # ping -> pong
                    con._enviar_marco(0xA, carga)
        except (EOFError, OSError):
            pass
        finally:
            con.abierta = False
            with self._cerrojo:
                if con in self._conexiones:
                    self._conexiones.remove(con)
            h.close_connection = True
            print(f'[{self.nombre}] WS {h.path} cerrada', flush=True)

    def ejecutar(self, puerto):
        app = self

        class Manejador(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def do_GET(self):
                app._atender(self)

            def do_POST(self):
                app._atender(self)

            def log_message(self, *args):  # el log lo escribimos nosotros, una linea por peticion
                pass

        class Servidor(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 128

        print(f'[{self.nombre}] escuchando en el puerto {puerto}', flush=True)
        try:
            Servidor(('0.0.0.0', puerto), Manejador).serve_forever()
        except KeyboardInterrupt:
            pass


class ServicioNoDisponible(Exception):
    pass


_sin_proxy = _rq.build_opener(_rq.ProxyHandler({}))


def llamar_servicio(url, metodo='GET', cuerpo=None, espera=5, encabezados=None):
    """Llama a otro servicio por REST. Devuelve (codigo, json_o_None).
    Lanza ServicioNoDisponible si no se puede conectar."""
    datos = json.dumps(cuerpo).encode('utf-8') if cuerpo is not None else None
    peticion = _rq.Request(url, data=datos, method=metodo, headers=dict({'Content-Type': 'application/json'}, **(encabezados or {})))
    try:
        with _sin_proxy.open(peticion, timeout=espera) as r:
            crudo, codigo = r.read(), r.status
    except _er.HTTPError as e:
        crudo, codigo = e.read(), e.code
    except (_er.URLError, OSError) as e:
        raise ServicioNoDisponible(str(e))
    try:
        return codigo, (json.loads(crudo.decode('utf-8')) if crudo else None)
    except ValueError:
        return codigo, None
