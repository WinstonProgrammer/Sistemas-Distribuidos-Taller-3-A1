"""Un servicio del proyecto. Se arranca asi:   python3 servicio.py 0     (tambien 1 y 2)
Los tres servicios son el mismo programa: lo que cambia es config.json (nombre, puerto, cupos, tipo de BD).
Cada servicio guarda en SU almacen: cupos por recurso y el registro de cada operacion (por su id).

Estados de una operacion en un servicio:  RESERVADO -> LIBERADO | EMITIDO -> NOTIFICADO | RECHAZADO
Cada funcion devuelve (codigo_http, cuerpo_dict). Usa error(...) para los errores."""
import sys
import time

from almacen import Almacen
from bloqueo import con_bloqueos
from cfg import CAMPO_OP, CAMPO_REC, CFG, ruta
from mini import App, error

I = int(sys.argv[1]) if len(sys.argv) > 1 else 0
S = CFG['servicios'][I]
app = App(S['id'])
almacen = Almacen(S['bd'], S['id'])


def reservar(op, recursos):
    """Reserva 1 cupo de CADA recurso de la lista, todo o nada. recursos: lista de 1 o 2 nombres.
    Respuestas:  200 {'estado': 'RESERVADO'}  |  409 sin_cupo  |  409 op_liberada"""
    # Lee el registro de la operacion (almacen.leer_op). Si ya existe, responde lo mismo que antes
    # (idempotencia): RESERVADO/EMITIDO/NOTIFICADO -> 200 con ese estado; LIBERADO -> 409 op_liberada;
    # RECHAZADO -> 409 sin_cupo.  Una operacion se procesa UNA sola vez aunque llegue repetida.
    # Si no existe: lee el cupo de cada recurso (almacen.leer_cupo(recurso, S['capacidad'])).
    # Si alguno esta en 0 -> guarda la operacion como RECHAZADO y responde 409 sin_cupo.
    # Si todos tienen cupo -> baja 1 a cada uno (guardar_cupo), guarda RESERVADO con la lista
    # de recursos y responde 200.   TODO eso debe ocurrir dentro de con_bloqueos(...) con una clave
    # por recurso y una por operacion, para que dos peticiones no se pisen entre el leer y el guardar.
    def procesar():
        anterior = almacen.leer_op(op)
        if anterior:
            estado = anterior['estado']
            if estado == 'LIBERADO':
                return error(409, 'op_liberada', 'La reserva ya fue liberada')
            if estado == 'RECHAZADO':
                return error(409, 'sin_cupo', 'Reserva rechazada por falta de cupo')
            return 200, {'estado': estado}

        # Verificar todos antes de descontar evita reservas parciales.
        cupos = {r: almacen.leer_cupo(r, S['capacidad']) for r in recursos}
        if min(cupos.values()) <= 0:
            almacen.guardar_op(op, {'estado': 'RECHAZADO', 'recursos': recursos})
            return error(409, 'sin_cupo', 'Falta cupo en al menos un recurso')
        for recurso, disponibles in cupos.items():
            almacen.guardar_cupo(recurso, disponibles - 1)
        almacen.guardar_op(op, {'estado': 'RESERVADO', 'recursos': recursos})
        return 200, {'estado': 'RESERVADO'}

    claves = ['op:' + op] + ['rec:' + r for r in recursos]
    return con_bloqueos(claves, procesar)


def liberar(op, recursos):
    """Compensacion de reservar: devuelve los cupos. Debe poder repetirse sin efecto extra.
    Respuestas:  200 {'estado': 'LIBERADO'}  |  409 no_compensable (si ya se emitio)"""
    # Si la operacion NO existe: guarda LIBERADO (asi un reservar tardio de esa misma operacion
    # se rechaza) y responde 200.  Si esta RESERVADO: suma 1 a cada recurso que reservo, guarda
    # LIBERADO y responde 200.  Si ya esta LIBERADO o RECHAZADO: responde 200 sin hacer nada mas.
    # Si esta EMITIDO o NOTIFICADO: responde 409 no_compensable.
    # Usa con_bloqueos con las mismas claves que reservar (la operacion y sus recursos).
    def procesar():
        anterior = almacen.leer_op(op)
        if anterior is None:
            # Impide que una reserva atrasada consuma cupo tras el timeout.
            almacen.guardar_op(op, {'estado': 'LIBERADO', 'recursos': []})
        elif anterior['estado'] in ('EMITIDO', 'NOTIFICADO'):
            return error(409, 'no_compensable', 'La operación ya está confirmada')
        elif anterior['estado'] == 'RESERVADO':
            # Usar el registro original, aunque el cliente envíe otra lista.
            originales = anterior['recursos']

            def devolver():
                for r in originales:
                    almacen.guardar_cupo(r, almacen.leer_cupo(r, S['capacidad']) + 1)
                almacen.guardar_op(op, {'estado': 'LIBERADO', 'recursos': originales})

            con_bloqueos(['rec:' + r for r in originales], devolver)
        return 200, {'estado': 'LIBERADO'}

    # Igual que en reservar, op: se toma antes que cualquier rec:.
    return con_bloqueos(['op:' + op], procesar)


def emitir(op, recursos):
    """Paso pivote: despues de esto NO hay vuelta atras. Idempotente.
    Respuestas:  200 {'estado': 'EMITIDO'}  |  409 op_liberada (si ya se habia liberado)"""
    # Dentro de con_bloqueos(['op:' + op], ...): si la operacion esta LIBERADA responde 409 op_liberada;
    # si ya esta EMITIDO o NOTIFICADO responde 200 {'estado': 'EMITIDO'} sin tocar nada;
    # en otro caso la guarda como EMITIDO y responde 200.
    def procesar():
        anterior = almacen.leer_op(op)
        if anterior and anterior['estado'] == 'LIBERADO':
            return error(409, 'op_liberada', 'La operación ya fue liberada')
        if not anterior or anterior['estado'] not in ('EMITIDO', 'NOTIFICADO'):
            originales = anterior['recursos'] if anterior else recursos
            almacen.guardar_op(op, {'estado': 'EMITIDO', 'recursos': originales})
        return 200, {'estado': 'EMITIDO'}

    return con_bloqueos(['op:' + op], procesar)


def notificar(op, recursos):
    """Ultimo paso: avisar. Se puede reintentar todas las veces que haga falta (idempotente).
    Respuesta:  200 {'estado': 'NOTIFICADO'}"""
    # Dentro de con_bloqueos(['op:' + op], ...): guarda la operacion como NOTIFICADO (conserva sus
    # recursos) y responde 200 {'estado': 'NOTIFICADO'}. Si ya estaba NOTIFICADO no cambia nada.
    def procesar():
        anterior = almacen.leer_op(op)
        if not anterior or anterior['estado'] != 'NOTIFICADO':
            originales = anterior['recursos'] if anterior else recursos
            almacen.guardar_op(op, {'estado': 'NOTIFICADO', 'recursos': originales})
        return 200, {'estado': 'NOTIFICADO'}

    return con_bloqueos(['op:' + op], procesar)


# ------------------------------------------------------------------ lo de abajo ya viene resuelto
def _registrar(accion, funcion):
    @app.post(ruta(I, accion))
    def manejador(s):
        c = s.cuerpo or {}
        op, recursos = c.get(CAMPO_OP), c.get(CAMPO_REC)
        if not isinstance(op, str) or not op:
            return error(400, 'falta_' + CAMPO_OP, 'falta el campo ' + CAMPO_OP)
        if accion == 'reservar' and (not isinstance(recursos, list) or not 1 <= len(recursos) <= 2
                                     or len(set(recursos)) != len(recursos)
                                     or not all(isinstance(r, str) and r for r in recursos)):
            return error(400, 'recursos_invalidos', CAMPO_REC + ' debe ser una lista de 1 o 2 nombres distintos')
        if not isinstance(recursos, list):
            recursos = []
        codigo, cuerpo = funcion(op, recursos)
        return codigo, cuerpo


for _accion, _funcion in (('reservar', reservar), ('liberar', liberar), ('emitir', emitir), ('notificar', notificar)):
    _registrar(_accion, _funcion)


@app.get('/salud')
def salud(s):
    return 200, {'servicio': S['id'], 'ok': True}


@app.get('/estado')
def estado(s):
    return 200, dict(almacen.volcado(), servicio=S['id'], capacidad=S['capacidad'])


@app.get('/hora')
def hora(s):
    """Hora de ESTE servidor (su reloj va desfasado: asi son los relojes fisicos, Clase 10)."""
    return 200, {'hora': time.time() + CFG['desfase'][I]}


if __name__ == '__main__':
    app.ejecutar(S['puerto'])
