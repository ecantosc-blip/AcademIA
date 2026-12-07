"""
Migracion 8: limpia materias duplicadas en `matricula` causadas por un bug de sincronizacion
(ver core/sync_all.py) - el ERP actual no entrega un "periodo" estable, asi que una materia
que nunca se repitio podia terminar con dos filas (nota vieja + nota nueva) si el SGA
recalculaba la nota entre sincronizaciones, inflando "Tu promedio por semestre".
"""
from db.setup import get_connection, _migracion_8_matricula_sin_duplicados


def _materia(c, nombre="Estructura de Datos"):
    c.execute("insert into materia (nombre, semestre, creditos) values (?, 3, 4)", (nombre,))
    return c.execute("select id from materia where nombre = ?", (nombre,)).fetchone()["id"]


def test_base_nueva_queda_en_version_8(bd_vacia):
    c = get_connection()
    assert 8 in {r["version"] for r in c.execute("select version from schema_version")}
    c.close()


def test_colapsa_la_materia_duplicada_y_deja_la_nota_mas_reciente(bd_vacia):
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid = _materia(c)
    # Dos filas para la misma materia: la vieja (nota incorrecta) y la mas reciente (la buena),
    # como quedaba por el bug cuando el SGA recalculaba la nota entre sincronizaciones.
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 85.0)", (mid,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-01-13', 'aprobada', 78.0)", (mid,))
    c.commit()

    _migracion_8_matricula_sin_duplicados(c)
    c.commit()

    filas = c.execute("select periodo, nota_final from matricula where materia_id = ?", (mid,)).fetchall()
    assert len(filas) == 1
    assert filas[0]["nota_final"] == 78.0
    c.close()


def test_no_toca_materias_sin_duplicar_ni_en_curso_o_pendientes(bd_vacia):
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_ok = _materia(c, "Cálculo")
    mid_curso = _materia(c, "Redes")
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-01-01', 'aprobada', 90.0)", (mid_ok,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado) "
              "values (77, ?, '2026-01-01', 'en_curso')", (mid_curso,))
    c.commit()

    _migracion_8_matricula_sin_duplicados(c)
    c.commit()

    assert c.execute("select count(*) from matricula where materia_id = ?", (mid_ok,)).fetchone()[0] == 1
    assert c.execute("select estado from matricula where materia_id = ?", (mid_curso,)).fetchone()["estado"] == "en_curso"
    c.close()


def test_borra_en_cascada_los_componentes_de_la_fila_que_se_descarta(bd_vacia):
    c = get_connection()
    c.execute("PRAGMA foreign_keys = ON")
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid = _materia(c)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 85.0)", (mid,))
    vieja_id = c.execute("select id from matricula where nota_final = 85.0").fetchone()["id"]
    c.execute("insert into componente_nota (matricula_id, nombre_item, porcentaje) values (?, 'Total N1', 85.0)", (vieja_id,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-01-13', 'aprobada', 78.0)", (mid,))
    c.commit()

    _migracion_8_matricula_sin_duplicados(c)
    c.commit()

    assert c.execute("select count(*) from componente_nota where matricula_id = ?", (vieja_id,)).fetchone()[0] == 0
    c.close()
