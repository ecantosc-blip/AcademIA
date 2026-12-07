"""
core/sync_all.py: el historial del SGA (get_registro_parseado) ya no entrega un "periodo"
estable (ver sga/client.py), asi que se usa la fecha del registro como respaldo. Si el SGA
recalcula la nota de una materia entre dos sincronizaciones, esa fecha cambia y, sin el
arreglo, se creaba una fila nueva en `matricula` en vez de actualizar la existente - la
materia quedaba contada dos veces en "Tu promedio por semestre" (web/panel.py).

Estas pruebas simulan justo ese cambio de fecha/periodo entre dos sincronizaciones.
"""
from db.setup import init_db, get_connection


class MoodleVacio:
    token = "t"

    def get_site_info(self):
        return {"fullname": "Erick Prueba", "userid": 77}

    def get_courses(self):
        return []

    def get_teachers(self, cid):
        return []

    def get_assignments(self, ids):
        return {"courses": []}

    def get_upcoming_events(self):
        return {"events": []}

    def get_all_grades(self):
        return []


class SGAHistorialCambiante:
    """Un registro academico cuya nota (y por lo tanto el "periodo" de respaldo, que es una
    fecha) cambia entre llamadas, como pasa de verdad cuando el SGA recalcula una nota."""
    access_token = "x"

    def __init__(self, respuestas):
        self._respuestas = list(respuestas)
        self._llamada = 0

    def cambiar_a_perfil_regular(self):
        return False

    def get_materias_parseadas(self):
        return []

    def get_horario_parseado(self):
        return []

    def get_malla_parseada(self):
        return []

    def get_registro_parseado(self, alumno_id):
        r = self._respuestas[min(self._llamada, len(self._respuestas) - 1)]
        self._llamada += 1
        return r


def _una_materia(periodo, nota, intentos=1):
    return [{"materia": "Estructura de Datos", "nota": nota, "asistencia": 89.0,
              "aprobada": True, "pendiente": False, "creditos": 4, "periodo": periodo,
              "fecha": periodo, "nivel": "3ER NIVEL", "intentos": intentos}]


def test_nota_recalculada_actualiza_la_fila_en_vez_de_duplicarla(bd_vacia):
    from core.sync_all import sync
    sga = SGAHistorialCambiante([
        _una_materia("2024-01-30", 85.0),   # primera sincronizacion: nota todavia no corregida
        _una_materia("2025-01-13", 78.0),   # el SGA corrigio la nota; el "periodo" (fecha) cambio
    ])
    for _ in range(2):
        sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")

    c = get_connection()
    filas = c.execute("""
        SELECT nota_final, periodo FROM matricula mat
        JOIN materia m ON m.id = mat.materia_id
        WHERE mat.estudiante_id = 77 AND m.nombre = 'Estructura de Datos'
    """).fetchall()
    assert len(filas) == 1, "la materia quedo duplicada en vez de actualizada"
    assert filas[0]["nota_final"] == 78.0
    c.close()


def test_una_materia_con_dos_intentos_reales_si_guarda_dos_filas(bd_vacia):
    """Si el SGA reporta de verdad mas de un intento (la repitio), las dos matriculas se
    conservan por separado: el arreglo solo colapsa el caso de una sola matricula real."""
    from core.sync_all import sync
    sga = SGAHistorialCambiante([
        _una_materia("2023-06-01", 60.0, intentos=2) + [],
        _una_materia("2024-01-30", 60.0, intentos=2),
    ])
    # Segunda sincronizacion: llega el segundo intento, ya aprobado, con un periodo distinto.
    sga._respuestas.append(_una_materia("2025-01-13", 85.0, intentos=2))

    sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")
    sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")

    c = get_connection()
    filas = c.execute("""
        SELECT nota_final FROM matricula mat
        JOIN materia m ON m.id = mat.materia_id
        WHERE mat.estudiante_id = 77 AND m.nombre = 'Estructura de Datos'
    """).fetchall()
    assert len(filas) == 2, "un intento real de mas se perdio al colapsar"
    c.close()
