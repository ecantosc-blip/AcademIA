"""Base de datos SQLite: conexion, esquema (schema.sql) y migraciones idempotentes."""
import re
import sqlite3
import os
import unicodedata
from datetime import datetime


def _columna_existe(conn, tabla, columna):
    cur = conn.execute(f"PRAGMA table_info({tabla})")
    return any(row["name"] == columna for row in cur.fetchall())


def _tablas(conn):
    return {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _es_esquema_legado(conn) -> bool:
    """
    Detecta una base creada con el esquema ANTERIOR (sin normalizar): tenia
    rubro_financiero / nota, docente_nombre dentro de materia, entregada
    dentro de tarea, o columnas de finanzas/carne en estudiante.
    """
    tablas = _tablas(conn)
    if not tablas:
        return False
    if "rubro_financiero" in tablas or "nota" in tablas:
        return True
    if "materia" in tablas and _columna_existe(conn, "materia", "docente_nombre"):
        return True
    if "tarea" in tablas and _columna_existe(conn, "tarea", "entregada"):
        return True
    if "estudiante" in tablas and _columna_existe(conn, "estudiante", "total_adeudado"):
        return True
    return False


def _reiniciar_esquema_legado(conn):
    """
    Los datos de estas tablas son una COPIA sincronizada desde Moodle/ERP
    (no se capturan a mano), asi que al pasar al esquema 3FN se descartan
    las tablas viejas y se recrean; el estudiante vuelve a llenarlas con el
    boton de sincronizar. Las sesiones web tambien se descartan (hay que
    volver a iniciar sesion).
    """
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    for tabla in sorted(_tablas(conn) - {"schema_version"}):
        conn.execute(f'DROP TABLE IF EXISTS "{tabla}"')
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    print("  Esquema anterior detectado: se recreo con el esquema normalizado (3FN). "
          "Vuelve a sincronizar tus datos.")


def _migracion_1_esquema_3fn(conn):
    """
    Migracion 1: esquema normalizado (3FN). Las tablas ya las crea
    schema.sql; aqui solo queda registrado el punto de partida. Los cambios
    futuros del esquema se agregan como migraciones 2, 3, ...
    """
    return None


# ---------------------------------------------------------------------------
# MIGRACIONES VERSIONADAS
# Para cambiar el esquema (agregar/quitar columnas o tablas, normalizar...):
#   1. Escribe una funcion _migracion_N_...(conn) que haga el cambio.
#   2. Agregala AL FINAL de MIGRACIONES con el siguiente numero.
# init_db() aplica solo las que faltan, en orden, y las anota en la tabla
# schema_version. Nunca edites ni borres una migracion ya aplicada.
# ---------------------------------------------------------------------------
def _migracion_2_practica(conn):
    # La tabla `practica` se crea en schema.sql (CREATE TABLE IF NOT EXISTS), asi
    # que en una base existente ya quedo creada; esta migracion solo deja
    # constancia de la version.
    pass


def _migracion_3_estado_de_entrega(conn):
    """
    Migracion 3: `entrega` pasa de (entregada 0/1 obligatorio) a (estado, verificada_en).
    Con 0/1 obligatorio no se podia expresar "no se sabe", y como la tabla nunca se
    llenaba, todas las tareas parecian pendientes. Ahora la ausencia de fila es
    "sin verificar". Filas antiguas: 1 -> 'entregada', 0 -> 'sin_entregar' (fecha de
    verificacion desconocida). Todo ocurre en una transaccion: si falla, no cambia nada.
    """
    if "entrega" not in _tablas(conn) or not _columna_existe(conn, "entrega", "entregada"):
        return None          # base nueva (schema.sql ya la creo con la forma nueva)
    conn.commit()
    conn.execute("BEGIN")
    try:
        conn.execute("DROP TABLE IF EXISTS entrega_nueva")
        conn.execute("""
            CREATE TABLE entrega_nueva (
                tarea_id INTEGER NOT NULL,
                estudiante_id INTEGER NOT NULL,
                estado TEXT NOT NULL CHECK(estado IN ('entregada', 'borrador', 'sin_entregar')),
                verificada_en TEXT,
                PRIMARY KEY (tarea_id, estudiante_id),
                FOREIGN KEY (tarea_id) REFERENCES tarea(id) ON DELETE CASCADE,
                FOREIGN KEY (estudiante_id) REFERENCES estudiante(id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            INSERT INTO entrega_nueva (tarea_id, estudiante_id, estado, verificada_en)
            SELECT tarea_id, estudiante_id,
                   CASE WHEN entregada = 1 THEN 'entregada' ELSE 'sin_entregar' END, NULL
            FROM entrega
        """)
        conn.execute("DROP TABLE entrega")
        conn.execute("ALTER TABLE entrega_nueva RENAME TO entrega")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_entrega_estudiante ON entrega(estudiante_id)")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _migracion_4_detector_de_cambios(conn):
    # Las tablas `foto_estado` y `cambio` se crean en schema.sql (CREATE TABLE IF NOT EXISTS),
    # asi que una base existente las recibe sin tocar ningun dato. Esta migracion solo deja
    # constancia de la version. Un estudiante que ya tenia datos no recibe cambios falsos:
    # su primera sincronizacion despues de actualizar solo guarda la foto de partida.
    pass


def _migracion_5_plan_y_alertas(conn):
    # Las tablas preferencia, dificultad_materia, plan_excluido y alerta se crean en schema.sql
    # (CREATE TABLE IF NOT EXISTS): una base existente las recibe sin tocar ningun dato.
    pass


def _migracion_6_plan_conversacional(conn):
    # Las tablas franja_libre, actividad, telegram_vinculo y recordatorio_enviado se crean en
    # schema.sql (CREATE TABLE IF NOT EXISTS): una base existente las recibe sin tocar datos.
    pass


def _migracion_7_bloques_fijos(conn):
    # La tabla bloque_fijo se crea en schema.sql (CREATE TABLE IF NOT EXISTS): sin tocar datos.
    pass


def _migracion_8_matricula_sin_duplicados(conn):
    """
    Limpia materias duplicadas en `matricula` causadas por un bug de sincronizacion (ver
    core/sync_all.py): como el ERP actual no entrega un "periodo" estable, una materia que
    nunca se repitio podia terminar con dos filas (una con la nota vieja, otra con la nota
    nueva) si el SGA recalculaba la nota entre sincronizaciones. Eso inflaba "Tu promedio
    por semestre", que promediaba la misma materia dos veces.

    Para cada estudiante+materia con mas de una fila en estado 'aprobada' o 'reprobada', se
    deja solo la mas reciente (el id mas alto = la ultima sincronizacion) y se borran las
    demas. No toca materias 'en_curso' ni 'pendiente', y no afecta a quien de verdad repitio
    una materia con sincronizaciones limpias (esas ya comparten una sola fila por el fix).
    """
    filas = conn.execute("""
        SELECT estudiante_id, materia_id, GROUP_CONCAT(id) AS ids, COUNT(*) AS n
        FROM matricula
        WHERE estado IN ('aprobada', 'reprobada')
        GROUP BY estudiante_id, materia_id
        HAVING COUNT(*) > 1
    """).fetchall()
    borradas = 0
    for f in filas:
        ids = sorted(int(x) for x in f["ids"].split(","))
        conservar = ids[-1]
        for viejo_id in ids[:-1]:
            conn.execute("DELETE FROM matricula WHERE id = ?", (viejo_id,))
            borradas += 1
    if borradas:
        print(f"  Migracion 8: se borraron {borradas} fila(s) duplicada(s) de matricula.")


_PATRON_SUFIJO_REINTENTO = re.compile(
    r"\s*\(\s*(?:\d+\s*(?:ra|da|ta|va)|primera?|segunda?|tercera?|cuarta?|re[- ]?)\s*vez\s*\)\s*$",
    re.IGNORECASE,
)


def _normalizar_nombre(texto: str) -> str:
    if not texto:
        return ""
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower().strip()


def _fusionar_materia_duplicada(conn, canonica_id: int, dup_id: int):
    """
    Mueve a `canonica_id` todo lo que cuelga de la materia duplicada `dup_id`
    (matricula, tarea, materia_docente, prerrequisito) y la borra.

    `matricula` tiene UNIQUE(estudiante_id, materia_id, periodo): si el mismo
    estudiante ya tiene una fila en la canonica para el mismo periodo, se
    conserva la de id mas alto (la sincronizacion mas reciente, mismo criterio
    que la migracion 8) y se descarta la otra, en vez de dejar que falle el
    UPDATE por choque de la restriccion UNIQUE.
    """
    for fila in conn.execute(
        "SELECT id, estudiante_id, periodo FROM matricula WHERE materia_id = ?", (dup_id,)
    ).fetchall():
        existente = conn.execute(
            "SELECT id FROM matricula WHERE materia_id = ? AND estudiante_id = ? AND periodo IS ?",
            (canonica_id, fila["estudiante_id"], fila["periodo"]),
        ).fetchone()
        if not existente:
            conn.execute("UPDATE matricula SET materia_id = ? WHERE id = ?", (canonica_id, fila["id"]))
        elif fila["id"] > existente["id"]:
            conn.execute("DELETE FROM matricula WHERE id = ?", (existente["id"],))
            conn.execute("UPDATE matricula SET materia_id = ? WHERE id = ?", (canonica_id, fila["id"]))
        else:
            conn.execute("DELETE FROM matricula WHERE id = ?", (fila["id"],))

    conn.execute("UPDATE OR IGNORE tarea SET materia_id = ? WHERE materia_id = ?", (canonica_id, dup_id))
    conn.execute("DELETE FROM tarea WHERE materia_id = ?", (dup_id,))
    conn.execute("UPDATE OR IGNORE materia_docente SET materia_id = ? WHERE materia_id = ?", (canonica_id, dup_id))
    conn.execute("DELETE FROM materia_docente WHERE materia_id = ?", (dup_id,))
    conn.execute("UPDATE OR IGNORE prerrequisito SET materia_id = ? WHERE materia_id = ?", (canonica_id, dup_id))
    conn.execute("DELETE FROM prerrequisito WHERE materia_id = ?", (dup_id,))
    conn.execute(
        "UPDATE OR IGNORE prerrequisito SET materia_requisito_id = ? WHERE materia_requisito_id = ?",
        (canonica_id, dup_id),
    )
    conn.execute("DELETE FROM prerrequisito WHERE materia_requisito_id = ?", (dup_id,))

    conn.execute("DELETE FROM materia WHERE id = ?", (dup_id,))


def _migracion_9_materias_duplicadas_por_reintento(conn):
    """
    Fusiona materias que el SGA reporto con dos nombres para el mismo curso: el
    intento actual ("Base de Datos") y el intento viejo con un sufijo como
    "Base de Datos (2da vez)" (ver core/sync_all.py: desde este fix, ese sufijo
    se quita ANTES de buscar/crear la materia, asi que esto no deberia volver
    a pasar - esta migracion limpia lo que ya quedo mal de sincronizaciones
    anteriores). Cada nombre con sufijo termina en su propia fila de `materia`
    (con su propio materia_id), por lo que la deduplicacion de matricula de la
    migracion 8 no las detecta: son materias distintas, no filas repetidas de
    la misma materia.

    El caso real confirmado con la malla oficial del SGA es que el nombre con
    sufijo no era un segundo intento valido, sino una nota vieja/desactualizada
    del mismo curso (el mismo bug de periodo inestable de la migracion 8, pero
    con el nombre tambien inestable). Por eso, despues de fusionar, se vuelve a
    correr la migracion 8 para colapsar a una sola fila por materia - si se
    dejaban las dos notas, el curso se contaba dos veces en el "Promedio
    general" (con el doble de creditos), lo que en produccion lo bajo de 82.2 a
    77.7 en vez de acercarlo a los 80.03 oficiales.
    """
    materias = conn.execute("SELECT id, nombre FROM materia").fetchall()
    nombres_por_id = {m["id"]: m["nombre"] for m in materias}
    fusionadas = 0
    for m in materias:
        if m["id"] not in nombres_por_id:
            continue  # ya se fusiono como duplicada de otra, en esta misma pasada
        nombre = nombres_por_id[m["id"]]
        if not _PATRON_SUFIJO_REINTENTO.search(nombre or ""):
            continue
        base = _PATRON_SUFIJO_REINTENTO.sub("", nombre).strip()
        base_norm = _normalizar_nombre(base)
        canonica_id = next(
            (otro_id for otro_id, otro_nombre in nombres_por_id.items()
             if otro_id != m["id"] and _normalizar_nombre(otro_nombre) == base_norm),
            None,
        )
        if canonica_id is None:
            # Nunca se sincronizo el intento con el nombre "limpio": no hay con que
            # fusionar todavia, pero se le quita el sufijo para que calce a futuro.
            conn.execute("UPDATE materia SET nombre = ? WHERE id = ?", (base, m["id"]))
            nombres_por_id[m["id"]] = base
            continue
        _fusionar_materia_duplicada(conn, canonica_id, m["id"])
        del nombres_por_id[m["id"]]
        fusionadas += 1
    if fusionadas:
        print(f"  Migracion 9: se fusionaron {fusionadas} materia(s) duplicada(s) por sufijo de reintento.")
        # Al fusionar, las dos filas de matricula (una por cada nombre) quedan bajo la
        # misma materia_id. Si tenian periodos distintos, _fusionar_materia_duplicada las
        # conserva a ambas - pero el caso real que motivo este fix es precisamente el mismo
        # de la migracion 8 (una sola matricula real, con un registro viejo/desactualizado
        # bajo el otro nombre), solo que aqui ademas cambiaba el nombre. Se reutiliza la
        # migracion 8 para colapsar a una sola fila (la mas reciente) todo lo que haya
        # quedado duplicado por esta fusion.
        _migracion_8_matricula_sin_duplicados(conn)


def _migracion_10_recolapsar_tras_fusion_por_reintento(conn):
    """
    La migracion 9 ya corrio en produccion ANTES de este fix (fusionaba las materias
    duplicadas por sufijo, pero dejaba las dos filas de matricula en vez de colapsarlas a
    una sola - ver el comentario actualizado en _migracion_9). Como las migraciones son
    idempotentes por version (no se repiten una vez marcadas en schema_version), corregir
    esa funcion no alcanza para arreglar los datos que ya quedaron mal: hace falta una
    migracion nueva que vuelva a aplicar el colapso.

    A esta altura, las materias ya estan fusionadas (mismo materia_id), asi que alcanza con
    volver a correr la migracion 8: agrupa por estudiante_id+materia_id y, donde haya mas de
    una fila 'aprobada'/'reprobada', deja solo la mas reciente.
    """
    _migracion_8_matricula_sin_duplicados(conn)


def _migracion_11_materia_codigo(conn):
    """
    Agrega `materia.codigo`: el codigo de la asignatura en el SGA (ej. "ISO04BD"),
    cuando se conoce. Ver core/sync_all.py y sga/client.py.

    Motivo (bug real detectado comparando contra la malla oficial del SGA): la
    busqueda de materia por nombre (_buscar_materia_id) acepta coincidencia
    parcial, y dos materias DISTINTAS pueden tener un nombre donde una contiene
    a la otra como palabra completa - "Investigacion" esta contenida en
    "Investigacion de Operaciones", y "Base de Datos" esta contenida en
    "Administracion de Base de Datos". Esto hacia que, al sincronizar la malla
    o el historial, el registro de la materia larga terminara mezclado con la
    materia corta ya existente: se le pisaba el semestre/creditos, o incluso la
    nota_final (ej. la nota de "Investigacion" aparecia reemplazada por la de
    "Investigacion de Operaciones"), y la materia larga nunca llegaba a existir
    como su propia fila - lo que la dejaba fuera del "Promedio general".

    Esta migracion solo agrega la columna (no puede recuperar datos que ya se
    sobrescribieron o que nunca se guardaron): hace falta sincronizar de nuevo
    para que, con el codigo ya disponible, cada materia quede en su propia fila.
    """
    if not _columna_existe(conn, "materia", "codigo"):
        conn.execute("ALTER TABLE materia ADD COLUMN codigo TEXT")


def _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado(conn):
    """
    Caso real confirmado con el log de sincronizacion (commit c5a1f89): el
    historial actual del SGA ya NO trae ningun registro llamado "Base de Datos
    (2da vez)" - solo "Base de Datos" (nivel 4, nota 85) y "Administracion de
    Base de Datos" (nivel 5, nota 74), cada una en su propia fila, correctas.
    Sin embargo, en la base de datos seguia existiendo una materia
    "Base de Datos (2da vez)" (nivel 4, nota 74, mismo periodo que la nota real
    de "Administracion de Base de Datos") que ningun sync actual vuelve a
    tocar: es basura huerfana de una sincronizacion vieja (de antes del fix de
    materia.codigo), de cuando el registro de "Administracion de Base de
    Datos" se enruto mal bajo el nombre con sufijo de la materia corta.

    La migracion 9 fusiona por nombre (sin el sufijo) contra la materia
    canonica - pero aqui eso fusionaria "Base de Datos (2da vez)" con
    "Base de Datos", que es un curso DISTINTO (nivel 4 contra nivel 5): le
    pisaria/duplicaria la nota de un curso que no es. La migracion 9 ya corrio
    en produccion antes de que esta materia huerfana existiera (se creo
    despues), por eso no la alcanzo a limpiar.

    Se distingue el caso real (reintento valido del MISMO curso, incluido el
    ejemplo original de "Base de Datos" de la migracion 9) del huerfano
    (registro de OTRO curso mal enrutado) con dos senales, cualquiera basta
    para tratarla como huerfana (eliminar en vez de fusionar):

    1. El `semestre` guardado de ambas materias se conoce y es DISTINTO - no
       pueden ser el mismo curso.
    2. Alguna fila de `matricula` de la materia con sufijo comparte
       exactamente (estudiante_id, periodo, nota_final) con una fila de OTRA
       materia (que no sea la canonica) - es decir, ya existe, bajo otro
       nombre, la misma nota del mismo periodo: es la evidencia directa de
       que esa fila es una copia de un registro que ya esta bien ubicado en
       otro lado, no una nota propia sin hogar.

    Si ninguna de las dos aplica, se asume reintento real y se fusiona con la
    canonica (mismo criterio que la migracion 9).
    """
    materias = conn.execute("SELECT id, nombre, semestre FROM materia").fetchall()
    por_id = {m["id"]: m for m in materias}
    eliminadas = 0
    fusionadas = 0
    for m in materias:
        if m["id"] not in por_id:
            continue  # ya se proceso como duplicada en esta misma pasada
        nombre = m["nombre"]
        if not _PATRON_SUFIJO_REINTENTO.search(nombre or ""):
            continue
        base = _PATRON_SUFIJO_REINTENTO.sub("", nombre).strip()
        base_norm = _normalizar_nombre(base)
        canonica = next(
            (otro for otro_id, otro in por_id.items()
             if otro_id != m["id"] and _normalizar_nombre(otro["nombre"]) == base_norm),
            None,
        )
        if canonica is None:
            continue  # nada con que comparar/fusionar; la migracion 9 ya lo maneja

        semestre_distinto = (m["semestre"] is not None and canonica["semestre"] is not None
                             and m["semestre"] != canonica["semestre"])

        nota_duplicada_en_otro_lado = conn.execute(
            """
            SELECT 1 FROM matricula mat1
            JOIN matricula mat2
              ON mat1.estudiante_id = mat2.estudiante_id
             AND mat1.periodo IS mat2.periodo
             AND mat1.nota_final IS mat2.nota_final
            WHERE mat1.materia_id = ?
              AND mat2.materia_id != ? AND mat2.materia_id != ?
            LIMIT 1
            """,
            (m["id"], m["id"], canonica["id"]),
        ).fetchone() is not None

        if semestre_distinto or nota_duplicada_en_otro_lado:
            cur = conn.cursor()
            cur.execute("DELETE FROM matricula WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM tarea WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM materia_docente WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM prerrequisito WHERE materia_id = ? OR materia_requisito_id = ?",
                        (m["id"], m["id"]))
            cur.execute("DELETE FROM materia WHERE id = ?", (m["id"],))
            del por_id[m["id"]]
            eliminadas += 1
        else:
            _fusionar_materia_duplicada(conn, canonica["id"], m["id"])
            del por_id[m["id"]]
            fusionadas += 1
    if eliminadas or fusionadas:
        print(f"  Migracion 12: {eliminadas} materia(s) huerfana(s) eliminada(s), "
              f"{fusionadas} fusionada(s) por nombre.")
        _migracion_8_matricula_sin_duplicados(conn)


def _migracion_13_eliminar_huerfanas_por_nota_sin_exigir_periodo_igual(conn):
    """
    La migracion 12 ya corrio en produccion y NO elimino la materia huerfana real
    ("Base de Datos (2da vez)", nota 74.0, 2025-07-25): el usuario confirmo con un
    registro academico fresco, posterior al deploy de la migracion 12, que seguia
    apareciendo junto a "Administracion de Base de Datos" (tambien nota 74.0,
    tambien 2025-07-25) - exactamente el mismo par que motivo la migracion 12.

    La migracion 12 exigia que `periodo` coincidiera EXACTO (comparacion de
    texto) ademas de la nota - si el periodo quedo guardado con un formato
    distinto entre las dos filas (por ejemplo por venir de una version mas
    vieja del parser, con otro formato de fecha), la condicion nunca se cumple
    aunque la nota sea identica. Esta migracion repite la limpieza de la 12
    pero con la señal de nota aislada (no exige que el periodo tambien
    coincida): alcanza con que la misma nota_final del mismo estudiante ya
    este registrada bajo OTRA materia (que no sea la canonica) para tratar la
    materia con sufijo de reintento como huerfana y eliminarla, en vez de
    fusionarla con la canonica (que seria un curso distinto, como ya se
    establecio en la migracion 12).

    Ademas imprime el detalle de cada caso (semestre y matricula de ambas
    materias) para poder confirmar en los logs, con datos reales, que paso.
    """
    materias = conn.execute("SELECT id, nombre, semestre FROM materia").fetchall()
    por_id = {m["id"]: m for m in materias}
    eliminadas = 0
    fusionadas = 0
    for m in materias:
        if m["id"] not in por_id:
            continue
        nombre = m["nombre"]
        if not _PATRON_SUFIJO_REINTENTO.search(nombre or ""):
            continue
        base = _PATRON_SUFIJO_REINTENTO.sub("", nombre).strip()
        base_norm = _normalizar_nombre(base)
        canonica = next(
            (otro for otro_id, otro in por_id.items()
             if otro_id != m["id"] and _normalizar_nombre(otro["nombre"]) == base_norm),
            None,
        )
        if canonica is None:
            continue

        matricula_dup = conn.execute(
            "SELECT estudiante_id, periodo, nota_final FROM matricula WHERE materia_id = ?",
            (m["id"],),
        ).fetchall()
        print(f"  Migracion 13: revisando {nombre!r} (semestre={m['semestre']}) vs "
              f"canonica {canonica['nombre']!r} (semestre={canonica['semestre']}); "
              f"matricula de la duplicada: "
              f"{[(f['estudiante_id'], f['periodo'], f['nota_final']) for f in matricula_dup]}")

        semestre_distinto = (m["semestre"] is not None and canonica["semestre"] is not None
                             and m["semestre"] != canonica["semestre"])

        nota_en_otra_materia = False
        for fila in matricula_dup:
            existe = conn.execute(
                """
                SELECT 1 FROM matricula
                WHERE estudiante_id = ? AND nota_final IS ?
                  AND materia_id != ? AND materia_id != ?
                LIMIT 1
                """,
                (fila["estudiante_id"], fila["nota_final"], m["id"], canonica["id"]),
            ).fetchone()
            if existe:
                nota_en_otra_materia = True
                break

        if semestre_distinto or nota_en_otra_materia:
            print(f"  Migracion 13: {nombre!r} se trata como huerfana "
                  f"(semestre_distinto={semestre_distinto}, nota_en_otra_materia={nota_en_otra_materia}) - se elimina.")
            cur = conn.cursor()
            cur.execute("DELETE FROM matricula WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM tarea WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM materia_docente WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM prerrequisito WHERE materia_id = ? OR materia_requisito_id = ?",
                        (m["id"], m["id"]))
            cur.execute("DELETE FROM materia WHERE id = ?", (m["id"],))
            del por_id[m["id"]]
            eliminadas += 1
        else:
            print(f"  Migracion 13: {nombre!r} se trata como reintento real - se fusiona con {canonica['nombre']!r}.")
            _fusionar_materia_duplicada(conn, canonica["id"], m["id"])
            del por_id[m["id"]]
            fusionadas += 1
    print(f"  Migracion 13: {eliminadas} materia(s) huerfana(s) eliminada(s), {fusionadas} fusionada(s).")
    if eliminadas or fusionadas:
        _migracion_8_matricula_sin_duplicados(conn)


def _normalizar_nombre_laxo(texto: str) -> str:
    """Igual que _normalizar_nombre, pero ademas colapsa cualquier corrida de
    espacios (incluido un espacio duro/NBSP u otro espacio no-ascii, que
    _normalizar_nombre no toca) a un solo espacio ascii. Un NBSP entre
    palabras sobrevive sin cambios a encode('ascii','ignore') (no se "ignora":
    unicodedata.normalize('NFKD', ...) no lo descompone en nada ascii, asi que
    encode(..., 'ignore') lo elimina en vez de convertirlo en un espacio
    normal) y deja dos palabras pegadas ("basededatos") en vez de separadas
    ("base de datos") - lo que rompe silenciosamente la comparacion exacta
    que usan las migraciones 9/12/13. Se usa aqui como respaldo cuando la
    comparacion exacta (_normalizar_nombre) no encuentra canonica."""
    if not texto:
        return ""
    plano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", plano).strip()


def _migracion_14_reintentar_con_nombre_laxo_y_diagnostico(conn):
    """
    Las migraciones 12 y 13 ya corrieron en produccion sin encontrar ninguna
    materia con sufijo de reintento que tuviera canonica (0 eliminadas, 0
    fusionadas en ambas, sin ninguna linea de diagnostico "revisando..." de
    la migracion 13) - pese a que el usuario confirmo, con un registro
    academico fresco posterior al deploy de la migracion 12, que "Base de
    Datos (2da vez)" seguia ahi junto a "Base de Datos" (asi que la materia
    canonica, con ese nombre exacto visible, de verdad existe en la base).

    Hipotesis: `_normalizar_nombre` compara nombres NFKD+ascii+lower+strip,
    pero no colapsa espacios internos. Si alguno de los dos nombres tiene un
    espacio no-ascii entre palabras (ej. un NBSP, residuo de como el SGA o un
    scraper anterior entrego el texto), ese caracter se ELIMINA (no se
    convierte en espacio) al pasar por encode('ascii','ignore') - dejando
    "basededatos" en vez de "base de datos", que nunca calza con el nombre
    canonico normal. Esta migracion repite la limpieza de la 12/13 pero
    usando `_normalizar_nombre_laxo` (que colapsa cualquier espacio, no-ascii
    incluido, a uno solo) para encontrar la canonica, y ademas imprime el
    repr() de los nombres involucrados para confirmar o descartar la
    hipotesis con certeza en los logs.
    """
    materias = conn.execute("SELECT id, nombre, semestre FROM materia").fetchall()
    por_id = {m["id"]: m for m in materias}
    eliminadas = 0
    fusionadas = 0
    for m in materias:
        if m["id"] not in por_id:
            continue
        nombre = m["nombre"]
        if not _PATRON_SUFIJO_REINTENTO.search(nombre or ""):
            continue
        base = _PATRON_SUFIJO_REINTENTO.sub("", nombre).strip()
        base_laxo = _normalizar_nombre_laxo(base)
        candidatas = [
            otro for otro_id, otro in por_id.items()
            if otro_id != m["id"] and _normalizar_nombre_laxo(otro["nombre"]) == base_laxo
        ]
        print(f"  Migracion 14: materia con sufijo {nombre!r} (repr={nombre.encode('unicode_escape')!r}, "
              f"semestre={m['semestre']}) -> base {base!r}; candidatas canonica: "
              f"{[(c['id'], c['nombre'], c['nombre'].encode('unicode_escape'), c['semestre']) for c in candidatas]}")
        if not candidatas:
            continue
        canonica = candidatas[0]

        semestre_distinto = (m["semestre"] is not None and canonica["semestre"] is not None
                             and m["semestre"] != canonica["semestre"])

        matricula_dup = conn.execute(
            "SELECT estudiante_id, nota_final FROM matricula WHERE materia_id = ?", (m["id"],)
        ).fetchall()
        nota_en_otra_materia = False
        for fila in matricula_dup:
            existe = conn.execute(
                """
                SELECT 1 FROM matricula
                WHERE estudiante_id = ? AND nota_final IS ?
                  AND materia_id != ? AND materia_id != ?
                LIMIT 1
                """,
                (fila["estudiante_id"], fila["nota_final"], m["id"], canonica["id"]),
            ).fetchone()
            if existe:
                nota_en_otra_materia = True
                break

        if semestre_distinto or nota_en_otra_materia:
            print(f"  Migracion 14: {nombre!r} se elimina (huerfana de otro curso).")
            cur = conn.cursor()
            cur.execute("DELETE FROM matricula WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM tarea WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM materia_docente WHERE materia_id = ?", (m["id"],))
            cur.execute("DELETE FROM prerrequisito WHERE materia_id = ? OR materia_requisito_id = ?",
                        (m["id"], m["id"]))
            cur.execute("DELETE FROM materia WHERE id = ?", (m["id"],))
            del por_id[m["id"]]
            eliminadas += 1
        else:
            print(f"  Migracion 14: {nombre!r} se fusiona con {canonica['nombre']!r} (reintento real).")
            _fusionar_materia_duplicada(conn, canonica["id"], m["id"])
            del por_id[m["id"]]
            fusionadas += 1
    print(f"  Migracion 14: {eliminadas} materia(s) huerfana(s) eliminada(s), {fusionadas} fusionada(s).")
    if eliminadas or fusionadas:
        _migracion_8_matricula_sin_duplicados(conn)


MIGRACIONES = [
    (1, "Esquema normalizado 3FN (sin finanzas ni carne)", _migracion_1_esquema_3fn),
    (2, "Espacio de estudio: tabla practica", _migracion_2_practica),
    (3, "Estado de entrega verificable (ausencia de fila = sin verificar)", _migracion_3_estado_de_entrega),
    (4, "Detector de cambios: tablas foto_estado y cambio", _migracion_4_detector_de_cambios),
    (5, "Plan de estudio y alertas: preferencia, dificultad_materia, plan_excluido, alerta", _migracion_5_plan_y_alertas),
    (6, "Plan conversacional y recordatorios: franja_libre, actividad, telegram_vinculo, recordatorio_enviado", _migracion_6_plan_conversacional),
    (7, "Bloques de estudio fijados por la persona: bloque_fijo", _migracion_7_bloques_fijos),
    (8, "Matricula sin duplicados: una fila por materia aprobada/reprobada", _migracion_8_matricula_sin_duplicados),
    (9, "Materias duplicadas por sufijo de reintento (ej. '(2da vez)') fusionadas",
     _migracion_9_materias_duplicadas_por_reintento),
    (10, "Recolapsar matricula tras la fusion de la migracion 9 (quedaba con 2 notas sumadas)",
     _migracion_10_recolapsar_tras_fusion_por_reintento),
    (11, "materia.codigo: identificar materias por el codigo del SGA, no solo por nombre",
     _migracion_11_materia_codigo),
    (12, "Eliminar materias huerfanas con sufijo de reintento mal enrutadas a otro curso",
     _migracion_12_eliminar_materias_huerfanas_por_reintento_mal_enrutado),
    (13, "Reintenta la limpieza de la 12 sin exigir que el periodo tambien coincida",
     _migracion_13_eliminar_huerfanas_por_nota_sin_exigir_periodo_igual),
    (14, "Reintenta con comparacion de nombre laxa (espacios no-ascii) y diagnostico de repr()",
     _migracion_14_reintentar_con_nombre_laxo_y_diagnostico),
]


def _aplicar_migraciones(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            descripcion TEXT,
            aplicada TEXT NOT NULL
        )
    """)
    aplicadas = {fila["version"] for fila in conn.execute("SELECT version FROM schema_version")}
    for version, descripcion, funcion in sorted(MIGRACIONES, key=lambda m: m[0]):
        if version in aplicadas:
            continue
        funcion(conn)
        conn.execute(
            "INSERT INTO schema_version (version, descripcion, aplicada) VALUES (?, ?, ?)",
            (version, descripcion, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        print(f"  Migracion {version} aplicada: {descripcion}")


def get_connection(db_path: str = None):
    """Abre una conexion SQLite (WAL, claves foraneas activas) a DB_PATH o al archivo por defecto."""
    db_path = db_path or os.getenv("DB_PATH", "./unemi_assistant.db")
    # check_same_thread=False: el servidor web atiende cada peticion en un hilo
    # distinto. timeout: si otra conexion esta escribiendo, se espera hasta 10 s
    # en vez de fallar al instante con "database is locked".
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    # SQLite no hace cumplir las claves foraneas salvo que se active.
    conn.execute("PRAGMA foreign_keys = ON")
    # Modo WAL: las lecturas ya no se bloquean con una escritura (y viceversa),
    # que es lo que permite atender a varios estudiantes a la vez. Es una
    # propiedad del archivo: queda activada para todas las conexiones.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db(db_path: str = None):
    """Crea o migra la base de datos: aplica schema.sql y las migraciones numeradas de forma idempotente."""
    conn = get_connection(db_path)
    if _es_esquema_legado(conn):
        _reiniciar_esquema_legado(conn)
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.commit()
    _aplicar_migraciones(conn)
    conn.close()
    print(f"Base de datos inicializada en: {db_path or os.getenv('DB_PATH')}")


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    init_db()
