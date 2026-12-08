"""
Migracion 9: fusiona materias duplicadas que el SGA reporto con dos nombres para el mismo
curso - el intento actual ("Base de Datos") y el intento viejo con un sufijo como
"Base de Datos (2da vez)" (ver core/sync_all.py). Cada nombre con sufijo quedaba en su
propia fila de `materia` (su propio materia_id), asi que la deduplicacion de la migracion 8
(que trabaja por materia_id) no los detectaba: eran materias "distintas" para la base, no
filas repetidas de la misma materia.
"""
from db.setup import (
    get_connection,
    _migracion_9_materias_duplicadas_por_reintento,
    _migracion_10_recolapsar_tras_fusion_por_reintento,
)


def _materia(c, nombre):
    c.execute("insert into materia (nombre, semestre, creditos) values (?, 3, 4)", (nombre,))
    return c.execute("select id from materia where nombre = ?", (nombre,)).fetchone()["id"]


def test_base_nueva_queda_en_version_9(bd_vacia):
    c = get_connection()
    assert 9 in {r["version"] for r in c.execute("select version from schema_version")}
    c.close()


def test_fusiona_la_duplicada_y_colapsa_a_una_sola_nota(bd_vacia):
    """El caso real que motivo esta migracion (confirmado con la malla oficial del SGA): la
    materia con sufijo no era un segundo intento genuino, sino el mismo curso con una nota
    vieja/desactualizada bajo otro nombre - exactamente el bug de la migracion 8, solo que
    ademas cambiaba el nombre. Por eso, tras fusionar por nombre, se vuelve a colapsar con
    la migracion 8 y debe quedar UNA sola fila (la de la sincronizacion mas reciente), no
    las dos notas sumadas - sumarlas fue lo que en produccion bajo el promedio general de
    82.2 a 77.7 en vez de acercarlo a los 80.03 oficiales."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_actual = _materia(c, "Base de Datos")
    mid_vieja = _materia(c, "Base de Datos (2da vez)")
    # La fila vieja se sincronizo primero (id mas bajo); la correcta, despues (id mas alto).
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 74.0)", (mid_vieja,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-10', 'aprobada', 85.0)", (mid_actual,))
    c.commit()

    _migracion_9_materias_duplicadas_por_reintento(c)
    c.commit()

    # La materia duplicada ya no existe; todo quedo bajo la canonica "Base de Datos".
    assert c.execute("select id from materia where id = ?", (mid_vieja,)).fetchone() is None
    filas = c.execute("select nota_final from matricula where materia_id = ?", (mid_actual,)).fetchall()
    assert len(filas) == 1, "debia colapsar a una sola fila, no contar el curso dos veces"
    assert filas[0]["nota_final"] == 85.0
    c.close()


def test_si_los_periodos_chocan_conserva_solo_la_mas_reciente(bd_vacia):
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_actual = _materia(c, "Programacion Avanzada")
    mid_vieja = _materia(c, "Programacion Avanzada (segunda vez)")
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 60.0)", (mid_vieja,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 88.0)", (mid_actual,))
    c.commit()

    _migracion_9_materias_duplicadas_por_reintento(c)
    c.commit()

    filas = c.execute("select nota_final from matricula where materia_id = ?", (mid_actual,)).fetchall()
    assert len(filas) == 1
    assert filas[0]["nota_final"] == 88.0
    c.close()


def test_no_toca_materias_sin_sufijo_de_reintento(bd_vacia):
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid = _materia(c, "Calculo")
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-01-01', 'aprobada', 90.0)", (mid,))
    c.commit()

    _migracion_9_materias_duplicadas_por_reintento(c)
    c.commit()

    assert c.execute("select count(*) from materia where id = ?", (mid,)).fetchone()[0] == 1
    c.close()


def test_base_nueva_queda_en_version_10(bd_vacia):
    c = get_connection()
    assert 10 in {r["version"] for r in c.execute("select version from schema_version")}
    c.close()


def test_migracion_10_corrige_lo_que_la_version_vieja_de_la_9_dejo_mal(bd_vacia):
    """Simula una base donde la migracion 9 ya corrio (version vieja, sin el recolapso):
    la materia ya esta fusionada en una sola, pero con las dos notas sumadas. La migracion
    10 debe limpiar eso sin que haga falta otra fusion de materias."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid = _materia(c, "Base de Datos")
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 74.0)", (mid,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-10', 'aprobada', 85.0)", (mid,))
    c.commit()

    _migracion_10_recolapsar_tras_fusion_por_reintento(c)
    c.commit()

    filas = c.execute("select nota_final from matricula where materia_id = ?", (mid,)).fetchall()
    assert len(filas) == 1
    assert filas[0]["nota_final"] == 85.0
    c.close()


def test_sin_version_canonica_solo_limpia_el_nombre(bd_vacia):
    c = get_connection()
    mid_vieja = _materia(c, "Quimica General (2da vez)")
    c.commit()

    _migracion_9_materias_duplicadas_por_reintento(c)
    c.commit()

    fila = c.execute("select nombre from materia where id = ?", (mid_vieja,)).fetchone()
    assert fila["nombre"] == "Quimica General"
    c.close()
