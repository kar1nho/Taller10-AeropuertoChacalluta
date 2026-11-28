"""Pantalla en consola:  python3 pantalla.py
Se conecta al WebSocket del orquestador y muestra cada evento. Si se corta, reconecta pidiendo
?desde=<ultimo seq visto> y NO repite eventos ya mostrados."""
import os
import sys
import time

from cfg import CFG
from wscliente import ClienteWS

BASE = os.environ.get('ORQ_WS', 'ws://127.0.0.1:%d/ws' % CFG['puertos']['orquestador'])
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

ultimo = 0                      # mayor seq que ya mostramos
while True:
    cliente = ClienteWS(BASE + ('?desde=%d' % ultimo if ultimo else ''))
    try:
        cliente.conectar()
        print('Pantalla conectada (desde seq %d)' % ultimo, flush=True)
        while True:
            m = cliente.recibir()
            if m.get('tipo') == 'estado':
                print('--- Estado: %d sagas ---' % len(m.get('sagas', [])))
                for s in m.get('sagas', []):
                    print('  %s  %s' % (s['op'], s['estado']))
                print('------------------------', flush=True)
                continue
            seq = m.get('seq', 0)
            if seq <= ultimo:       # ya lo vimos: no repetir
                continue
            ultimo = seq
            extra = ' %s' % m['estado'] if m.get('estado') else ''
            print('[%d] %-12s %s %s%s' % (seq, m['tipo'], m['op'], m.get('nombre', ''), extra), flush=True)
    except KeyboardInterrupt:
        break
    except (ConnectionError, OSError):
        print('Sin conexion. Reintentando en 1 s...', flush=True)
        cliente.cerrar()
        time.sleep(1)
