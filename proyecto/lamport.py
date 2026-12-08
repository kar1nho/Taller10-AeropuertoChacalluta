"""Reloj logico de Lamport (Clase 9).  Cada proceso tiene UN reloj; todos los eventos lo hacen avanzar.
Reglas:  evento local o envio  -> contador += 1  (y se usa ese valor)
         recepcion de mensaje con valor v -> contador = max(contador, v) + 1"""
import threading


class RelojLamport:
    def __init__(self):
        self._v = 0
        self._m = threading.Lock()

    def tick(self):
        """Evento local o de envio: avanza el reloj en 1 y devuelve el nuevo valor."""
        # Dentro de self._m suma 1 a self._v y devuelve self._v.
        # aplicar candado
        with self._m:
            self._v += 1
            return self._v

    def recibir(self, v):
        """Llego un mensaje con el reloj v del otro proceso: aplica la regla de recepcion y devuelve el valor."""
        # aplicar candado
        with self._m:
            if v > self._v:
                v += 1
                self._v = v
                return v
            else:
                self._v += 1
                return self._v    

    def valor(self):
        """Valor actual SIN avanzar el reloj."""
        # Devuelve self._v (con el candado).
        with self._m:
            return self._v
