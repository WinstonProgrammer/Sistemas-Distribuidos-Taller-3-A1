# Centro de eventos: organización de un evento

Todo el contrato (rutas, campos, puertos, capacidades) vive en `config.json`: **no lo edites**.

## Cómo se corre

    python3 iniciar.py     # levanta todo y lo reinicia si algo se cae
    python3 prueba.py      # verificador automático; escribe salida.txt

## Archivos que debes completar (busca `TODO`)

- `bloqueo.py`, `servicio.py` (los 3 servicios son el mismo programa)
- `orquestador.py`, `gateway.py`
- `reloj_cristian.py` (módulo extra: Sincronización de relojes (Cristian))

Al terminar, **agrega al final de este README** los integrantes del grupo, el reparto de tareas y la comparación teórica pedida en el enunciado técnico.

Los demás archivos ya vienen resueltos y no se modifican (`mini.py`, `almacen.py`, `cfg.py`, `wscliente.py`, `pantalla.py`, `cliente.py`, `iniciar.py`, `prueba.py`).

## Servicios

| id | puerto | ruta base | BD | capacidad |
|---|---|---|---|---|
| sala | 4101 | /salas | sql | 3 |
| sonido | 4102 | /equipos | kv | 4 |
| catering | 4103 | /servicios | sql | 3 |

## Integrantes y reparto de tareas

Sección A · Grupo A1 · Centro de eventos

| Nombre y apellidos | Trabajo realizado |
|---|---|
| Diego Alejandro Ferrada Véliz | bloqueo.py, servicio.py |
| Ana Belén Gutiérrez Moncada | gateway.py, reloj_cristian.py |
| Manuel Ignacio López Muñoz | orquestador.py |

## Comparación teórica

### ¿Por qué usar una saga en este centro de eventos?

Sala y catering guardan sus datos en SQLite. Sonido utiliza un archivo JSON. Para implementar un commit en dos fases (2PC), cada servicio tendría que poder preparar una transacción, conservar su decisión de forma durable y esperar la orden global de confirmar o abortar. La interfaz de los almacenes de la plantilla solo ofrece lecturas y escrituras locales. Además, si el coordinador queda incomunicado después de la preparación, los participantes podrían mantener recursos bloqueados mientras esperan la decisión.

La saga permite que cada servicio confirme su reserva local y libere sus bloqueos antes de llamar al siguiente. Si catering rechaza el pedido, el orquestador devuelve primero el equipo de sonido y después la sala. Mientras tanto, otro organizador puede observar menos cupos disponibles. Esa visibilidad de estados intermedios es el costo de este diseño. La compensación es una operación nueva que también puede fallar y debe ser idempotente. Una vez emitido el contrato, el compromiso se mantiene aunque falle el aviso a los asistentes.

### ¿Qué implica una partición de red según CAP?

Si se corta la comunicación con sonido, el orquestador puede seguir recibiendo solicitudes y mostrando el estado que conoce. Sin embargo, no puede garantizar que el equipo esté reservado. Aceptar la solicitud con HTTP 202 solo acredita que se inició el trámite. Para proteger la coherencia de los cupos, el sistema sacrifica la posibilidad de confirmar el evento mientras falte esa respuesta.

Tras dos segundos, el orquestador considera incierta la reserva de sonido. Intenta liberarla y devuelve la sala. Si la liberación llega primero, el servicio registra LIBERADO y rechaza la reserva tardía. Si la reserva ya había llegado, devuelve el cupo una sola vez. Una partición prolongada puede dejar compensaciones pendientes. Cada recurso tiene un único servicio propietario, de modo que CAP ayuda a analizar la disponibilidad de la operación durante el corte, pero la saga por sí sola no ofrece una vista global instantánea ni replica los datos.

## Guía del código y de la defensa

### Cómo seguir una operación

Desde la carpeta proyecto, abre tres terminales con Python 3.9 o superior. En Windows puedes usar `python` en lugar de `python3`.

1. Ejecuta `python iniciar.py` y espera que los cinco procesos estén escuchando. Este comando borra los datos previos. Para recuperar una sesión usa `python iniciar.py --conservar`.
2. Ejecuta `python pantalla.py` en la segunda terminal para ver la secuencia de eventos.
3. Ejecuta `python cliente.py "Colegio San Marcos" SALA-A SON-2 CAT-1` en la tercera. Con recursos nuevos, los cupos pasan de 3, 4 y 3 a 2, 3 y 2. Revisa los puertos 4101, 4102 y 4103 en la ruta `/estado`.
4. Ejecuta `python prueba.py` para generar `salida.txt`. En la prueba 16 se detiene el orquestador deliberadamente. El supervisor debe reiniciarlo.

### 1. Entrada y duplicados · gateway.py

`clave_valida` busca el encabezado normalizado `x-clave`. Una clave incorrecta produce 401. `cuerpo_valido` verifica el organizador, tres textos no vacíos y el identificador opcional. Una lista con tres elementos que incluya un número produce 400. Si falta el ID, `crear` genera uno. Para reintentar la misma solicitud hay que conservar y reenviar ese ID.

`reenviar` agrega el puerto en `instancia` y transforma un fallo de comunicación en 502. En el orquestador, `crear` comprueba y registra el ID bajo el mismo cerrojo. El primer POST recibe 202. Un duplicado obtiene 200 con el resumen existente, sin lanzar otro hilo.

### 2. Concurrencia · bloqueo.py

Con un solo cupo, dos hilos podrían leer 1 y ambos guardar 0. Habría dos reservas aceptadas para una unidad. `con_bloqueos` protege toda la operación de lectura, decisión y escritura. El candado de operación evita procesar dos veces el mismo ID. El de recurso impide que IDs distintos gasten el mismo cupo.

`sorted(set(claves))` evita tomar dos veces un mismo candado y obliga a que [A, B] y [B, A] pidan A antes de B. Así se evita la espera circular. `ExitStack` libera los candados incluso ante una excepción. El candado maestro solo protege la creación de candados, por lo que dos reservas independientes pueden avanzar en paralelo.

### 3. Inventario · servicio.py

- `reservar` consulta primero el ID. Si es nuevo, comprueba todos los cupos antes de descontar. Si B está agotado, pedir [A, B] deja A intacto y registra RECHAZADO. Repetir ese ID conserva el rechazo.
- `liberar` usa los recursos guardados en la reserva original. Solo suma cupos al pasar de RESERVADO a LIBERADO. Si el ID aún no existe, deja la marca LIBERADO sin sumar nada.
- `emitir` registra el pivote en sala. Liberar una operación emitida devuelve 409. `notificar` guarda NOTIFICADO en sonido y admite repeticiones. Cada servicio mantiene su propio registro para el mismo ID.

### 4. Coordinación y fallas · orquestador.py

`llamar_paso` selecciona el servicio según la configuración. El índice `min(n, 2)` toma el tercer recurso también para emitir y notificar. `ejecutar_paso` registra cada intento antes de hacer la llamada. `correr_saga` decide si debe avanzar, terminar o llamar a `compensar`.

| Situación | Qué mostrar en la defensa |
|---|---|
| Sala agotada | RECHAZADA. El paso 0 falla y no se contacta a sonido ni a catering. |
| Catering rechaza | COMPENSADA. En la bitácora aparecen dos comp_ok, primero el paso 1 y después el 0. |
| Sonido tarda más de 2 segundos al reservar | SIN_RESPUESTA. Se intenta liberar sonido y después sala porque el pedido pudo llegar. |
| Se rechaza la emisión | Se devuelven catering, sonido y sala, en ese orden. |
| Fallan dos avisos | El tercer intento puede completar la saga. Los tres cupos permanecen reservados. |
| Fallan los cinco avisos | COMPLETADA_SIN_NOTIFICAR. El contrato ya se emitió. |

Cada devolución admite hasta 30 intentos, separados por 0,3 segundos. Si se agotan, la saga queda EN_CURSO. Tras restablecer el servicio, reiniciar con `--conservar` permite retomar las devoluciones pendientes.

### 5. Recuperación y WebSocket · orquestador.py

`registrar` asigna un número global creciente, escribe una línea JSON en `datos/bitacora.log`, vacía el búfer con `flush` y solicita persistencia con `fsync`. Luego `aplicar` actualiza la saga y `difundir` envía el evento. El cerrojo mantiene el mismo orden en disco y en pantalla, y se libera antes de las llamadas HTTP a los servicios.

`recuperar` reconstruye la memoria aplicando esos mismos eventos. Si se interrumpe el proceso después de un paso_ok, lo omite al volver. Si solo existe paso_intento, repite la llamada con el mismo ID. Esto explica por qué la idempotencia de los servicios también es necesaria para recuperarse.

`al_conectar` envía el estado inicial. Con `/ws?desde=14` transmite después los eventos desde el 15 y habilita el envío en vivo bajo el mismo cerrojo. El mensaje inicial es un resumen y no cuenta como un nuevo evento de la bitácora.

### 6. Relojes · reloj_cristian.py

`medir` cronometra la petición a `/hora` con un reloj monotónico y compara la hora remota con la hora local de recepción. Si el viaje de ida y vuelta (RTT) tarda 40 ms, se estiman 20 ms para el regreso. Con hora remota 100,80 s y recepción local 100,02 s, el desfase es 100,80 + 0,02 − 100,02 = +0,80 s. El signo positivo indica que el servicio va adelantado.

`sincronizar` busca cinco muestras por servicio en paralelo. `estimar` conserva el par de menor RTT para reducir el efecto de las colas. Una red asimétrica aún puede introducir error. En `http://127.0.0.1:4001/offsets` comprueba que rtt sea el mínimo de rtts. El sistema informa desfases y ordena los eventos con seq, sin modificar los relojes físicos.

### Límites del modelo

Los bloqueos protegen los hilos de un proceso. El almacén de la plantilla guarda cupos y operaciones en escrituras separadas. Una caída del servicio entre esas escrituras requeriría una transacción local para garantizar atomicidad. La prueba 16 cubre la caída del orquestador. También existe incertidumbre si se emite el contrato y se pierde la respuesta del pivote. El protocolo del taller solicita compensar ante ese fallo, pero sala rechazará la devolución si ya emitió. En producción habría que resolver el estado del contrato antes de liberar los demás recursos.
