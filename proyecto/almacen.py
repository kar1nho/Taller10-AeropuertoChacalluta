"""NO EDITAR. El almacen de datos de cada servicio. Es lento a proposito (unos milisegundos por operacion):
entre leer y guardar, otra peticion se puede colar. Tiene dos sabores con la misma interfaz:
  'sql'  -> SQLite (un archivo .db)
  'kv'   -> clave-valor en memoria que se vuelca a un .json (como se usa Redis)
Los datos que guarda: cupos por recurso y el registro de cada operacion."""
import json
import os
import sqlite3
import threading
import time

from cfg import DATOS


class Almacen:
    def __init__(self, tipo, nombre):
        self.tipo = tipo
        self._m = threading.Lock()       # protege la estructura interna (NO evita las carreras de tu logica)
        if tipo == 'sql':
            self._db = sqlite3.connect(os.path.join(DATOS, nombre + '.db'), check_same_thread=False)
            self._db.execute('create table if not exists cupos(recurso text primary key, valor integer)')
            self._db.execute('create table if not exists ops(id text primary key, datos text)')
            self._db.commit()
        else:
            self._ruta = os.path.join(DATOS, nombre + '.json')
            self._kv = {'cupos': {}, 'ops': {}}
            if os.path.exists(self._ruta):
                self._kv = json.load(open(self._ruta, encoding='utf-8'))

    def _volcar(self):
        tmp = self._ruta + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self._kv, f)
        os.replace(tmp, self._ruta)

    def leer_cupo(self, recurso, defecto):
        """Cupos disponibles del recurso (si nunca se uso, devuelve `defecto`)."""
        time.sleep(0.010)
        with self._m:
            if self.tipo == 'sql':
                f = self._db.execute('select valor from cupos where recurso=?', (recurso,)).fetchone()
                return f[0] if f else defecto
            return self._kv['cupos'].get(recurso, defecto)

    def guardar_cupo(self, recurso, valor):
        time.sleep(0.010)
        with self._m:
            if self.tipo == 'sql':
                self._db.execute('insert or replace into cupos values(?,?)', (recurso, valor))
                self._db.commit()
            else:
                self._kv['cupos'][recurso] = valor
                self._volcar()

    def leer_op(self, op):
        """Registro de la operacion: {'estado': ..., 'recursos': [...]} o None si no existe."""
        time.sleep(0.005)
        with self._m:
            if self.tipo == 'sql':
                f = self._db.execute('select datos from ops where id=?', (op,)).fetchone()
                return json.loads(f[0]) if f else None
            d = self._kv['ops'].get(op)
            return dict(d) if d else None

    def guardar_op(self, op, datos):
        time.sleep(0.005)
        with self._m:
            if self.tipo == 'sql':
                self._db.execute('insert or replace into ops values(?,?)', (op, json.dumps(datos)))
                self._db.commit()
            else:
                self._kv['ops'][op] = dict(datos)
                self._volcar()

    def volcado(self):
        """Todo lo guardado (rapido, para /estado)."""
        with self._m:
            if self.tipo == 'sql':
                cupos = dict(self._db.execute('select recurso, valor from cupos').fetchall())
                ops = {i: json.loads(d) for i, d in self._db.execute('select id, datos from ops').fetchall()}
            else:
                cupos, ops = dict(self._kv['cupos']), {k: dict(v) for k, v in self._kv['ops'].items()}
        return {'cupos': cupos, 'ops': ops}
