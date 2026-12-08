"""
core/sync_all.py: el SGA puede reportar el mismo curso bajo dos nombres distintos cuando se
repitio - el intento actual ("Base de Datos") y el intento viejo con un sufijo como
"Base de Datos (2da vez)". Sin normalizar ese sufijo antes de buscar/crear la materia,
cada nombre termina en su propia fila de `materia` (su propio materia_id), y el
promedio_general de web/panel.py (que pondera por creditos, uno por materia_id) cuenta el
curso dos veces con creditos duplicados.
"""
from db.setup import get_connection
from tests.test_sync_matricula_sin_duplicados import MoodleVacio, SGAHistorialCambiante


def _historial_con_reintento():
    return [
        {"materia": "Base de Datos", "nota": 85.0, "asistencia": 90.0, "aprobada": True,
         "pendiente": False, "creditos": 4, "periodo": "2025-01-13", "fecha": "2025-01-13",
         "nivel": "6TO NIVEL", "intentos": 2},
        {"materia": "Base de Datos (2da vez)", "nota": 74.0, "asistencia": 85.0, "aprobada": True,
         "pendiente": False, "creditos": 4, "periodo": "2024-01-30", "fecha": "2024-01-30",
         "nivel": "6TO NIVEL", "intentos": 2},
    ]


def test_el_nombre_con_sufijo_de_reintento_no_crea_una_materia_aparte(bd_vacia):
    """Con dos intentos reales (intentos=2 en ambos registros), se guardan las dos notas,
    pero bajo una sola materia en vez de dos."""
    from core.sync_all import sync
    sga = SGAHistorialCambiante([_historial_con_reintento()])
    sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")

    c = get_connection()
    materias = c.execute("select id, nombre from materia where nombre like 'Base de Datos%'").fetchall()
    assert len(materias) == 1, "el sufijo de reintento creo una materia duplicada"
    assert materias[0]["nombre"] == "Base de Datos"

    filas = c.execute(
        "select nota_final from matricula where materia_id = ?", (materias[0]["id"],)
    ).fetchall()
    assert {f["nota_final"] for f in filas} == {85.0, 74.0}
    c.close()


def test_duplicado_por_nombre_con_una_sola_matricula_real_se_colapsa(bd_vacia):
    """Caso real detectado en produccion: el SGA reporta "Base de Datos" (nota correcta,
    actual) y "Base de Datos (2da vez)" (nota vieja/desactualizada) con intentos<=1 en
    ambos - es decir, NUNCA hubo un segundo intento real, es el mismo dato bajo dos
    nombres. Debe quedar una sola fila (la de periodo mas reciente), no las dos: contar
    ambas fue justo lo que bajo el promedio general de 82.2 a 77.7 en produccion en vez
    de acercarlo a los 80.03 oficiales."""
    from core.sync_all import sync
    historial = [
        {"materia": "Base de Datos", "nota": 85.0, "asistencia": 90.0, "aprobada": True,
         "pendiente": False, "creditos": 4, "periodo": "2025-01-13", "fecha": "2025-01-13",
         "nivel": "6TO NIVEL", "intentos": 1},
        {"materia": "Base de Datos (2da vez)", "nota": 74.0, "asistencia": 85.0, "aprobada": True,
         "pendiente": False, "creditos": 4, "periodo": "2024-01-30", "fecha": "2024-01-30",
         "nivel": "6TO NIVEL", "intentos": 1},
    ]
    sga = SGAHistorialCambiante([historial])
    sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")

    c = get_connection()
    materias = c.execute("select id, nombre from materia where nombre like 'Base de Datos%'").fetchall()
    assert len(materias) == 1
    filas = c.execute(
        "select nota_final from matricula where materia_id = ?", (materias[0]["id"],)
    ).fetchall()
    assert len(filas) == 1, "debia colapsar a una sola fila, no contar el curso dos veces"
    assert filas[0]["nota_final"] == 85.0, "debe quedar la nota del periodo mas reciente (2025-01-13)"
    c.close()
