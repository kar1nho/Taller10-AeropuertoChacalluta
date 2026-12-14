# Aeropuerto Chacalluta: preparación de un vuelo

Todo el contrato (rutas, campos, puertos, capacidades) vive en `config.json`: **no lo edites**.

## Cómo se corre

    python3 iniciar.py     # levanta todo y lo reinicia si algo se cae
    python3 prueba.py      # verificador automático; escribe salida.txt

## Archivos que debes completar (busca `TODO`)

- `bloqueo.py`, `servicio.py` (los 3 servicios son el mismo programa)
- `orquestador.py`, `gateway.py`
- `lamport.py` (módulo extra: Relojes lógicos de Lamport)

Al terminar, **agrega al final de este README** los integrantes del grupo, el reparto de tareas y la comparación teórica pedida en el enunciado técnico.

Los demás archivos ya vienen resueltos y no se modifican (`mini.py`, `almacen.py`, `cfg.py`, `wscliente.py`, `pantalla.py`, `cliente.py`, `iniciar.py`, `prueba.py`).

## Servicios

| id | puerto | ruta base | BD | capacidad |
|---|---|---|---|---|
| puerta | 4101 | /puertas | kv | 4 |
| meson | 4102 | /mesones | sql | 3 |
| bus | 4103 | /buses | kv | 4 |

## Integrantes (Sección B, Grupo 4)

- Bairon
- Kary Tudela Mamani
- Renato Almeyda Díaz

## Reparto de tareas

- Bairon: `lamport.py`, `bloqueo.py`, `servicio.py` y README.
- Kary Tudela Mamani: `orquestador.py` (saga, bitácora, recuperación y WebSocket) y creación del repositorio.
- Renato Almeyda Díaz: `gateway.py` (validación de clave, validación del cuerpo y reenvío al orquestador).

## Decisiones de implementación

- **Idempotencia en los servicios:** cada servicio guarda el registro de cada operación por su id. Si una operación llega repetida, responde lo mismo que la primera vez sin volver a tocar los cupos.
- **Bloqueos:** `reservar` y `liberar` toman una clave por operación (`op:<id>`) y una por recurso (`rec:<nombre>`). `con_bloqueos` quita las repetidas y las toma siempre ordenadas, así dos reservas cruzadas (`[x, y]` y `[y, x]`) no se traban.
- **Liberar antes de reservar:** si llega `liberar` de una operación que no existe, se anota como LIBERADO; así un `reservar` tardío de esa misma operación se rechaza con 409 y no deja un cupo colgado.
- **Saga en el orquestador:** los pasos se leen de `config.json` (no de sus nombres). Si falla un paso compensable se compensan, en orden inverso, los pasos que quedaron OK. Si el fallo fue por falta de respuesta también se compensa ese paso, porque no se sabe si alcanzó a ejecutarse. El último paso (notificar) se reintenta y, si no se logra, la saga queda COMPLETADA_SIN_NOTIFICAR.
- **Bitácora y recuperación:** cada evento se escribe como una línea JSON con `flush` y `fsync`. Al reiniciar, el orquestador relee la bitácora (ignorando una línea cortada), reconstruye las sagas y retoma las que quedaron EN_CURSO sin repetir los pasos ya hechos.
- **WebSocket:** al conectarse se envía el estado actual y, con `?desde=N`, los eventos con `seq > N`, para que una pantalla que se cayó se ponga al día sin huecos ni repetidos.
- **Lamport (módulo extra):** cada evento de la bitácora y cada respuesta de los servicios lleva el reloj lógico. Al recibir un valor mayor, el reloj salta a ese valor + 1, así nunca retrocede.

Resultado de `prueba.py`: 20 de 20 verificaciones (ver `salida.txt`).

## Comparación teórica: saga vs 2PC y CAP

**¿Por qué una saga y no 2PC?** En 2PC un coordinador pide a todos los participantes que se preparen y, mientras no llega la decisión final, cada uno mantiene bloqueados sus recursos. Si el coordinador se cae entre la preparación y la decisión, los participantes quedan bloqueados esperando, sin poder decidir solos. En este sistema eso significaría dejar una puerta, un mesón y un bus tomados mientras la red o el coordinador se recuperan. Además, 2PC exige que los tres servicios soporten el protocolo de preparación, pero aquí cada uno tiene su propia base de datos (dos clave-valor y una SQL). La saga divide la operación en transacciones locales cortas: cada servicio confirma su paso de inmediato y suelta el candado. Si un paso falla, la consistencia se recupera con compensaciones (liberar) en orden inverso. Se pierde la atomicidad inmediata (por un momento puede haber una puerta reservada sin el resto), a cambio de no bloquear recursos y de seguir funcionando ante fallas. El pivote (confirmar) marca el punto sin retorno: antes se compensa y después solo se avanza con pasos reintentables (notificar).

**¿Qué pasa con CAP si se corta la red entre el orquestador y un servicio?** Hay una partición (P), así que hay que elegir entre consistencia y disponibilidad. Nuestro sistema prioriza la **consistencia**. Cuando un servicio no responde en 2 s, el orquestador no puede saber si el paso se ejecutó: no lo da por hecho, marca la saga como incierta y compensa ese paso y los anteriores (reintentando la compensación hasta lograrla). Esa saga termina COMPENSADA en vez de completarse: el sistema deja de estar disponible para esa operación, pero no deja cupos colgados ni reservas a medias. El resto sigue funcionando, porque cada servicio responde por su cuenta y la idempotencia permite reintentar sin duplicar efectos. Cuando la red vuelve, las compensaciones pendientes se completan y los cupos quedan coherentes: el sistema es consistente en forma eventual entre servicios y la bitácora permite retomar cualquier saga a medias.
