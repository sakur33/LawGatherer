# 🌍 World Laws Database — v2

Genera exactamente **1000 leyes mundiales únicas** en una base de datos **SQLite**,
con deduplicación por hash SHA-256 y enlace a la fuente oficial de cada ley.

---

## Esquema SQLite (`world_laws.db`)

```sql
CREATE TABLE leyes (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    hash                TEXT    NOT NULL UNIQUE,  -- SHA-256(titulo+pais+anio)
    titulo              TEXT    NOT NULL,
    pais                TEXT    NOT NULL,
    anio                INTEGER NOT NULL,
    partido_proponente  TEXT    NOT NULL,
    espectro_politico   TEXT    NOT NULL,   -- 7 niveles
    estado              TEXT    NOT NULL,   -- aprobada/rechazada/retirada/derogada/en_tramitacion
    camara_origen       TEXT,
    categoria_tematica  TEXT    NOT NULL,
    descripcion         TEXT    NOT NULL,
    url_fuente          TEXT    NOT NULL,   -- enlace oficial verificable
    region              TEXT    NOT NULL,
    created_at          TEXT    DEFAULT (datetime('now'))
);
```

### Hash de deduplicación
```
SHA-256( titulo.lower() + "|" + pais.lower() + "|" + str(anio) )
```
Cualquier intento de insertar la misma ley (por título+país+año) es ignorado silenciosamente.

### Espectro político (7 niveles)
```
extrema_izquierda → izquierda → centroizquierda → centro → centroderecha → derecha → extrema_derecha
```

### Estado de la ley
`aprobada` | `rechazada` | `retirada` | `en_tramitacion` | `derogada`

### Categorías temáticas
`laboral` | `fiscal` | `social` | `ambiental` | `educacion` | `seguridad` |
`migracion` | `tecnologia` | `sanidad` | `vivienda` | `energia` | `comercio` | `constitucional` | `otro`

---

## Distribución regional (cuotas base = 920 + margen 15%)

| Región | Cuota base |
|---|---|
| Europa Occidental | 150 |
| América del Norte | 120 |
| América Latina | 120 |
| Asia Oriental | 100 |
| Europa Oriental | 90 |
| Asia Meridional | 80 |
| Oriente Medio / África del Norte | 80 |
| África Subsahariana | 80 |
| Organismos Supranacionales (UE, ONU…) | 60 |
| Oceanía | 40 |
| **Total base** | **920** |

Los 80 restantes los cubre la **fase de relleno automático**.

---

## Requisitos

```bash
npm install -g @anthropic-ai/claude-code
claude login
python3 --version   # 3.8+
```

---

## Uso

```bash
python3 orchestrate_laws.py
```

El script es **reanudable**: si lo interrumpes, al volver a ejecutarlo detecta las
leyes ya guardadas en la BD y continúa desde donde lo dejó.

### Archivos generados
```
world_laws_output/
├── world_laws.db           ← SQLite principal (1000 leyes)
├── orchestration.log       ← Log detallado de ejecución
└── batches/
    ├── batch_001.json      ← Backups JSON por lote
    └── ...
```

---

## Consultas útiles

```python
import sqlite3
con = sqlite3.connect("world_laws_output/world_laws.db")

# Todas las leyes de extrema derecha
cur = con.execute("""
    SELECT titulo, pais, anio, partido_proponente, url_fuente
    FROM leyes WHERE espectro_politico = 'extrema_derecha'
    ORDER BY anio DESC
""")

# Distribución por espectro
cur = con.execute("""
    SELECT espectro_politico, COUNT(*) as n
    FROM leyes GROUP BY espectro_politico ORDER BY n DESC
""")

# Leyes ambientales aprobadas con fuente
cur = con.execute("""
    SELECT titulo, pais, anio, url_fuente
    FROM leyes
    WHERE categoria_tematica='ambiental' AND estado='aprobada'
    ORDER BY anio DESC
""")

# Exportar a pandas
import pandas as pd
df = pd.read_sql("SELECT * FROM leyes", con)
```

```bash
# Desde la terminal
sqlite3 world_laws_output/world_laws.db \
  "SELECT espectro_politico, COUNT(*) FROM leyes GROUP BY 1 ORDER BY 2 DESC;"
```
