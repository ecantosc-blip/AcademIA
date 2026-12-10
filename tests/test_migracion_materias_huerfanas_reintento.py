"""
Migracion 12: caso real de produccion confirmado con el log de sincronizacion (ver commit
c5a1f89) - el historial del SGA ya NO trae ningun registro llamado "Base de Datos (2da vez)";
solo trae "Base de Datos" (nivel 4, nota 85) y "Administracion de Base de Datos" (nivel 5,
nota 74) por separado, cada una correcta. Pero la base ya tenia una materia huerfana
"Base de Datos (2da vez)" (nivel 4, nota 74, mismo periodo que la nota real de
"Administracion de Base de Datos") creada por una sincronizacion vieja, de antes del fix de
materia.codigo: el registro de "Administracion de Base de Datos" se habia enrutado mal bajo
el nombre con sufijo de "Base de Datos". La migracion 9 fusiona por nombre sin el sufijo, lo
que aqui mezclaria la huerfana con el curso EQUIVOCADO ("Base de Datos", nivel 4, en vez de
"Administracion de Base de Datos", nivel 5) - se distingue por el semestre guardado.
"""
from db.setup import (
    get_connection,
    _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado,
    _migracion_13_eliminar_huerfanas_por_nota_sin_exigir_periodo_igual,
)


def _materia(c, nombre, semestre, creditos=4):
    c.execute("insert into materia (nombre, semestre, creditos) values (?, ?, ?)", (nombre, semestre, creditos))
    return c.execute("select id from materia where nombre = ?", (nombre,)).fetchone()["id"]


def test_base_nueva_queda_en_version_12(bd_vacia):
    c = get_connection()
    assert 12 in {r["version"] for r in c.execute("select version from schema_version")}
    c.close()


def test_elimina_la_huerfana_de_otro_curso_con_distinto_semestre(bd_vacia):
    """Caso real: "Base de Datos (2da vez)" (semestre 4) es en realidad basura huerfana del
    registro de "Administracion de Base de Datos" (semestre 5) mal enrutado por un bug viejo.
    Fusionarla con "Base de Datos" (semestre 4) mezclaria dos cursos distintos - debe
    eliminarse en vez de fusionarse."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_base = _materia(c, "Base de Datos", semestre=4)
    mid_admin = _materia(c, "Administracion de Base de Datos", semestre=5)
    # El nivel ("5TO NIVEL") se parsea de forma independiente a la resolucion de
    # materia por nombre/codigo - la huerfana quedo con el semestre real del curso
    # al que de verdad pertenecia (5), aunque el nombre con sufijo apunte, una vez
    # sin el sufijo, al nombre de un curso de otro semestre (4).
    mid_huerfana = _materia(c, "Base de Datos (2da vez)", semestre=5)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-07-28', 'aprobada', 85.0)", (mid_base,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_admin,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_huerfana,))
    c.commit()

    _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_huerfana,)).fetchone() is None
    # Las otras dos materias (cursos reales, distintos) quedan intactas.
    filas_base = c.execute("select nota_final from matricula where materia_id = ?", (mid_base,)).fetchall()
    assert [f["nota_final"] for f in filas_base] == [85.0]
    filas_admin = c.execute("select nota_final from matricula where materia_id = ?", (mid_admin,)).fetchall()
    assert [f["nota_final"] for f in filas_admin] == [74.0]
    c.close()


def test_elimina_la_huerfana_por_coincidencia_de_periodo_y_nota_aunque_el_semestre_no_se_conozca(bd_vacia):
    """Segunda senal (independiente del semestre): si la fila de matricula de la materia con
    sufijo comparte exactamente (periodo, nota_final) con la fila de OTRA materia (no la
    canonica), es evidencia directa de que es una copia de un registro que ya esta bien
    ubicado en otro lado - se elimina aunque no se conozca el semestre de ninguna de las dos."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_base = _materia(c, "Base de Datos", semestre=None)
    mid_admin = _materia(c, "Administracion de Base de Datos", semestre=None)
    mid_huerfana = _materia(c, "Base de Datos (2da vez)", semestre=None)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-07-28', 'aprobada', 85.0)", (mid_base,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_admin,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_huerfana,))
    c.commit()

    _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_huerfana,)).fetchone() is None
    filas_base = c.execute("select nota_final from matricula where materia_id = ?", (mid_base,)).fetchall()
    assert [f["nota_final"] for f in filas_base] == [85.0]
    c.close()


def test_mismo_semestre_si_se_fusiona(bd_vacia):
    """Si el semestre coincide (o no se conoce), sigue siendo un reintento real del mismo
    curso y debe fusionarse como antes (comportamiento de la migracion 9)."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_actual = _materia(c, "Calculo II", semestre=3)
    mid_vieja = _materia(c, "Calculo II (2da vez)", semestre=3)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 60.0)", (mid_vieja,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-01-30', 'aprobada', 90.0)", (mid_actual,))
    c.commit()

    _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_vieja,)).fetchone() is None
    filas = c.execute("select nota_final from matricula where materia_id = ?", (mid_actual,)).fetchall()
    assert len(filas) == 1
    assert filas[0]["nota_final"] == 90.0
    c.close()


def test_semestre_desconocido_en_una_de_las_dos_se_fusiona(bd_vacia):
    """Sin semestre en alguna de las dos, no hay evidencia de que sean cursos distintos: se
    sigue fusionando (conservador) en vez de borrar datos por las dudas."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_actual = _materia(c, "Fisica II", semestre=None)
    mid_vieja = _materia(c, "Fisica II (2da vez)", semestre=3)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 65.0)", (mid_vieja,))
    c.commit()

    _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_vieja,)).fetchone() is None
    filas = c.execute("select nota_final from matricula where materia_id = ?", (mid_actual,)).fetchall()
    assert len(filas) == 1
    assert filas[0]["nota_final"] == 65.0
    c.close()


def test_base_nueva_queda_en_version_13(bd_vacia):
    c = get_connection()
    assert 13 in {r["version"] for r in c.execute("select version from schema_version")}
    c.close()


def test_migracion_13_elimina_la_huerfana_aunque_el_periodo_no_coincida_exacto(bd_vacia):
    """Caso real: la migracion 12 ya corrio en produccion y no elimino la huerfana porque el
    `periodo` de las dos filas de matricula no coincidia como texto exacto (venian de
    parsers/syncs de epocas distintas), aunque la nota_final si es identica. La migracion 13
    repite la limpieza sin exigir que el periodo tambien coincida."""
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_base = _materia(c, "Base de Datos", semestre=4)
    mid_admin = _materia(c, "Administracion de Base de Datos", semestre=5)
    mid_huerfana = _materia(c, "Base de Datos (2da vez)", semestre=4)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-07-28', 'aprobada', 85.0)", (mid_base,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_admin,))
    # El periodo de la huerfana quedo en un formato distinto (no exacto), pero la nota es igual.
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25 00:00:00', 'aprobada', 74.0)", (mid_huerfana,))
    c.commit()

    _migracion_13_eliminar_huerfanas_por_nota_sin_exigir_periodo_igual(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_huerfana,)).fetchone() is None
    filas_base = c.execute("select nota_final from matricula where materia_id = ?", (mid_base,)).fetchall()
    assert [f["nota_final"] for f in filas_base] == [85.0]
    filas_admin = c.execute("select nota_final from matricula where materia_id = ?", (mid_admin,)).fetchall()
    assert [f["nota_final"] for f in filas_admin] == [74.0]
    c.close()


def test_migracion_13_sigue_fusionando_el_reintento_real(bd_vacia):
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    mid_actual = _materia(c, "Quimica Organica", semestre=3)
    mid_vieja = _materia(c, "Quimica Organica (2da vez)", semestre=3)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-01-30', 'aprobada', 60.0)", (mid_vieja,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-01-30', 'aprobada', 90.0)", (mid_actual,))
    c.commit()

    _migracion_13_eliminar_huerfanas_por_nota_sin_exigir_periodo_igual(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_vieja,)).fetchone() is None
    filas = c.execute("select nota_final from matricula where materia_id = ?", (mid_actual,)).fetchall()
    assert len(filas) == 1
    assert filas[0]["nota_final"] == 90.0
    c.close()


def test_migracion_14_encuentra_la_canonica_con_nbsp_entre_palabras(bd_vacia):
    """Si el nombre de la materia huerfana (o de la canonica) tiene un espacio no-ascii
    (NBSP) entre palabras, la comparacion exacta de _normalizar_nombre lo elimina en vez de
    tratarlo como espacio, dejando "basededatos" en vez de "base de datos" - nunca calza
    contra el nombre canonico normal. La migracion 14 debe encontrarla igual gracias a
    _normalizar_nombre_laxo (colapsa cualquier espacio a uno solo)."""
    from db.setup import _migracion_14_reintentar_con_nombre_laxo_y_diagnostico
    c = get_connection()
    c.execute("insert into estudiante (id, nombre) values (77, 'Prueba')")
    # NBSP (\xa0) entre "Base" y "de" en el nombre con sufijo.
    nombre_con_nbsp = "Base\xa0de Datos (2da vez)"
    mid_base = _materia(c, "Base de Datos", semestre=4)
    mid_admin = _materia(c, "Administracion de Base de Datos", semestre=5)
    mid_huerfana = _materia(c, nombre_con_nbsp, semestre=5)
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2024-07-28', 'aprobada', 85.0)", (mid_base,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_admin,))
    c.execute("insert into matricula (estudiante_id, materia_id, periodo, estado, nota_final) "
              "values (77, ?, '2025-07-25', 'aprobada', 74.0)", (mid_huerfana,))
    c.commit()

    _migracion_14_reintentar_con_nombre_laxo_y_diagnostico(c)
    c.commit()

    assert c.execute("select id from materia where id = ?", (mid_huerfana,)).fetchone() is None
    filas_base = c.execute("select nota_final from matricula where materia_id = ?", (mid_base,)).fetchall()
    assert [f["nota_final"] for f in filas_base] == [85.0]
    c.close()


def test_base_nueva_queda_en_version_14(bd_vacia):
    c = get_connection()
    assert 14 in {r["version"] for r in c.execute("select version from schema_version")}
    c.close()
