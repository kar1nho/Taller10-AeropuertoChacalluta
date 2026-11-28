"""NO EDITAR. Cliente WebSocket minimo con la biblioteca estandar (lo usan pantalla.py y prueba.py)."""
import base64
import hashlib
import json
import os
import socket
import struct
from urllib.parse import urlparse

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class ClienteWS:
    def __init__(self, url):
        self.url = url
        self._sock = None
        self._rf = None

    def conectar(self, espera=3):
        u = urlparse(self.url)
        self._sock = socket.create_connection((u.hostname, u.port or 80), timeout=espera)
        clave = base64.b64encode(os.urandom(16)).decode()
        ruta = (u.path or '/') + ('?' + u.query if u.query else '')
        self._sock.sendall((f'GET {ruta} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n'
                            'Upgrade: websocket\r\nConnection: Upgrade\r\n'
                            f'Sec-WebSocket-Key: {clave}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        self._rf = self._sock.makefile('rb')
        primera = self._rf.readline().decode('latin-1')
        cabeceras = {}
        while True:
            linea = self._rf.readline().decode('latin-1').strip()
            if not linea:
                break
            k, _, v = linea.partition(':')
            cabeceras[k.strip().lower()] = v.strip()
        esperado = base64.b64encode(hashlib.sha1((clave + GUID).encode()).digest()).decode()
        if ' 101 ' not in primera or cabeceras.get('sec-websocket-accept') != esperado:
            raise ConnectionError(f'el servidor no aceptó el WebSocket: {primera.strip()}')
        self._sock.settimeout(None)

    def _leer(self, n):
        datos = b''
        while len(datos) < n:
            t = self._rf.read(n - len(datos))
            if not t:
                raise ConnectionError('conexión cerrada')
            datos += t
        return datos

    def recibir(self):
        """Espera el siguiente mensaje de texto y lo devuelve ya convertido de JSON.
        Lanza ConnectionError si la conexion se cierra."""
        while True:
            b1, b2 = self._leer(2)
            opcode, largo = b1 & 0x0F, b2 & 0x7F
            if largo == 126:
                largo = struct.unpack('>H', self._leer(2))[0]
            elif largo == 127:
                largo = struct.unpack('>Q', self._leer(8))[0]
            if b2 & 0x80:
                self._leer(4)  # los servidores no enmascaran; lo descartamos por si acaso
            carga = self._leer(largo)
            if opcode == 0x8:
                raise ConnectionError('el servidor cerró la conexión')
            if opcode == 0x9:  # ping -> pong enmascarado
                mascara = os.urandom(4)
                cuerpo = bytes(b ^ mascara[i % 4] for i, b in enumerate(carga))
                self._sock.sendall(struct.pack('>BB', 0x8A, 0x80 | len(carga)) + mascara + cuerpo)
                continue
            if opcode == 0x1:
                return json.loads(carga.decode('utf-8'))

    def cerrar(self):
        try:
            if self._sock:
                self._sock.shutdown(socket.SHUT_RDWR)   # despierta a quien esté esperando un mensaje
        except OSError:
            pass
        try:
            if self._rf:
                self._rf.close()
            if self._sock:
                self._sock.close()
        except OSError:
            pass
