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
    # Dos intentos reales (periodos distintos): se guardan las dos notas, pero bajo una sola materia.
    assert {f["nota_final"] for f in filas} == {85.0, 74.0}
    c.close()
