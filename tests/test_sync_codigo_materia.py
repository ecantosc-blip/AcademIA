"""
Bug real detectado comparando contra la malla oficial del SGA: _buscar_materia_id acepta
coincidencia parcial de nombre, y dos materias DISTINTAS pueden tener un nombre donde uno
esta contenido en el otro como palabra completa - "Investigacion" esta contenida en
"Investigacion de Operaciones", y "Base de Datos" esta contenida en "Administracion de Base
de Datos". Sin un identificador mas confiable, el historial y la malla terminaban mezclando
esas dos materias en una sola fila: se le pisaba el semestre/creditos (en la malla), o incluso
la nota_final (en el historial) - y la materia larga nunca llegaba a tener su propia fila, lo
que la dejaba fuera del "Promedio general" (web/panel.py).

El SGA si entrega un codigo de asignatura (ISO04BD, FCI05IO...) tanto en el historial como en
la malla; ahora se usa ese codigo para identificar la materia cuando esta disponible, en vez
de depender solo del nombre.
"""
from db.setup import get_connection
from tests.test_sync_matricula_sin_duplicados import MoodleVacio


class SGAConMallaYHistorial:
    access_token = "x"

    def __init__(self, historial, malla=None):
        self._historial = historial
        self._malla = malla or []

    def cambiar_a_perfil_regular(self):
        return False

    def get_materias_parseadas(self):
        return []

    def get_horario_parseado(self):
        return []

    def get_malla_parseada(self):
        return self._malla

    def get_registro_parseado(self, alumno_id):
        return self._historial


def _registro(materia, codigo, nota, periodo, nivel="2DO NIVEL", creditos=3, intentos=1):
    return {"materia": materia, "codigo": codigo, "nota": nota, "asistencia": 90.0,
            "aprobada": True, "pendiente": False, "creditos": creditos, "periodo": periodo,
            "fecha": periodo, "nivel": nivel, "intentos": intentos}


def test_el_codigo_evita_que_el_historial_mezcle_dos_materias_con_nombres_parecidos(bd_vacia):
    """Caso real: "Investigacion" (nota 72, nivel 2) e "Investigacion de Operaciones"
    (nota 84, nivel 5) son materias distintas, pero "Investigacion" calza por coincidencia
    parcial de nombre dentro de "Investigacion de Operaciones". Sin el codigo, la segunda
    pisaba la nota de la primera en vez de quedar en su propia fila."""
    from core.sync_all import sync
    historial = [
        _registro("Investigación", "TCI02IN", 72.0, "2023-08-04", nivel="2DO NIVEL"),
        _registro("Investigación de Operaciones", "FCI05IO", 84.0, "2024-12-13", nivel="5TO NIVEL"),
    ]
    sga = SGAConMallaYHistorial(historial)
    sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")

    c = get_connection()
    filas = {r["nombre"]: r["nota_final"] for r in c.execute("""
        SELECT m.nombre, mat.nota_final FROM matricula mat JOIN materia m ON m.id = mat.materia_id
        WHERE mat.estudiante_id = 77
    """)}
    assert filas.get("Investigación") == 72.0, "la nota de Investigacion no debia pisarse"
    assert filas.get("Investigación de Operaciones") == 84.0, \
        "Investigacion de Operaciones debia quedar en su propia fila, con su propia nota"
    c.close()


def test_el_codigo_evita_que_la_malla_pise_creditos_de_una_materia_distinta(bd_vacia):
    """Caso real: la malla trae "Administracion de Base de Datos" (3 creditos, nivel 5), que
    sin el codigo calzaba por nombre contra la ya existente "Base de Datos" (4 creditos,
    nivel 4) y le pisaba sus creditos/semestre, sin llegar a crear su propia fila."""
    from core.sync_all import sync
    historial = [
        _registro("Base de Datos", "ISO04BD", 85.0, "2024-07-28", nivel="4TO NIVEL", creditos=4),
    ]
    malla = [
        {"materia": "Base de Datos", "codigo": "ISO04BD", "creditos": 4, "nivel": "4TO NIVEL",
         "nivel_orden": 4, "es_nivelacion": False, "prerrequisitos": []},
        {"materia": "Administración de Base de Datos", "codigo": "ISO05AB", "creditos": 3,
         "nivel": "5TO NIVEL", "nivel_orden": 5, "es_nivelacion": False, "prerrequisitos": []},
    ]
    sga = SGAConMallaYHistorial(historial, malla=malla)
    sync(estudiante_id=77, moodle_client=MoodleVacio(), sga_client=sga, sga_alumno_id="1")

    c = get_connection()
    base_de_datos = c.execute(
        "SELECT creditos, semestre FROM materia WHERE codigo = 'ISO04BD'"
    ).fetchone()
    assert base_de_datos["creditos"] == 4, "Base de Datos no debia perder sus propios creditos"
    assert base_de_datos["semestre"] == 4

    admin_bd = c.execute(
        "SELECT creditos, semestre FROM materia WHERE codigo = 'ISO05AB'"
    ).fetchone()
    assert admin_bd is not None, "Administracion de Base de Datos debia quedar en su propia fila"
    assert admin_bd["creditos"] == 3
    assert admin_bd["semestre"] == 5
    c.close()
