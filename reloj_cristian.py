"""Sincronizacion de relojes con el algoritmo de Cristian (Clase 10).
El orquestador le pregunta la hora a cada servicio (GET /hora), mide cuanto demoro la ida y vuelta (RTT) y
estima la diferencia entre el reloj del servicio y el suyo. De varias muestras se queda con la de MENOR RTT.
  offset estimado = hora_servidor + RTT/2 - t_recibido      (positivo = el servicio va adelantado)"""
import threading
import time

from cfg import CFG, url
from mini import ServicioNoDisponible, llamar_servicio

MUESTRAS = 5
_estado = {}                  # id del servicio -> {'offset', 'rtt', 'rtts', 'muestras'}
_m = threading.Lock()


def medir(i):
    """Una muestra: pide GET /hora al servicio i. Devuelve (rtt, offset) de ESA muestra."""
    # t0 = time.time(); llama a llamar_servicio(url(i, '/hora'), 'GET', None, 2); t1 = time.time().
    # rtt = t1 - t0.  El servicio contesta {'hora': ...}.  offset = hora + rtt/2 - t1.  Devuelve (rtt, offset).
    inicio = time.monotonic()
    codigo, datos = llamar_servicio(url(i, '/hora'), 'GET', None, 2)
    recibido = time.time()
    rtt = time.monotonic() - inicio
    if codigo != 200 or not isinstance(datos, dict) or not isinstance(datos.get('hora'), (float, int)):
        raise ServicioNoDisponible('Respuesta de hora inválida')
    # El reloj monotónico mide duración. La hora civil permite comparar relojes.
    return rtt, datos['hora'] + rtt / 2 - recibido


def estimar(muestras):
    """muestras: lista de (rtt, offset). Devuelve la (rtt, offset) de MENOR rtt (la mas confiable)."""
    # Devuelve el elemento con el rtt minimo.
    return min(muestras, key=lambda muestra: muestra[0])


def sincronizar():
    """Mide MUESTRAS veces a cada servicio y guarda en _estado[id] el resultado:
       {'offset': ..., 'rtt': ..., 'rtts': [todos los rtt], 'muestras': cantidad}.
       Los servicios pueden estar todavia arrancando: reintenta hasta tener las muestras."""
    # Para cada servicio i: junta MUESTRAS muestras con medir(i) (si ServicioNoDisponible, espera 0.5 s y reintenta,
    # hasta unos 20 s), usa estimar(...) y guarda con el candado _m el dict descrito arriba bajo CFG['servicios'][i]['id'].
    def medir_servicio(i, servicio):
        limite = time.monotonic() + 20
        muestras = []
        while len(muestras) < MUESTRAS and time.monotonic() < limite:
            try:
                muestras.append(medir(i))
            except ServicioNoDisponible:
                time.sleep(0.5)
        if muestras:
            rtt, offset = estimar(muestras)
            with _m:
                _estado[servicio['id']] = {
                    'offset': offset, 'rtt': rtt, 'rtts': [m[0] for m in muestras],
                    'muestras': len(muestras)
                }

    # Un servicio caído no retrasa las mediciones de los demás.
    hilos = [threading.Thread(target=medir_servicio, args=(i, sv))
             for i, sv in enumerate(CFG['servicios'])]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()


def informe():
    with _m:
        return {'servicios': dict(_estado)}
