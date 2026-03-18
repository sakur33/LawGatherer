#!/usr/bin/env python3
"""
WORLD LAWS DATABASE ORCHESTRATOR v2
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Genera exactamente 1000 leyes mundiales y las guarda en SQLite.
- Deduplicación por hash SHA-256 (titulo + pais + anio)
- Cada ley incluye url_fuente a la fuente oficial/primaria
- Las cuotas por región suman 920 + 10% de margen anti-duplicados = ~1000
- Si faltan leyes tras los lotes principales, hay fase de relleno automático
- El script es reanudable: si se interrumpe, continúa desde la BD existente

Requisitos: claude CLI + Python 3.8+
  npm install -g @anthropic-ai/claude-code && claude login
"""

import hashlib
import json
import logging
import os
import platform
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import anthropic
from dotenv import load_dotenv
load_dotenv()

CLAUDE_CMD = "claude.cmd" if platform.system() == "Windows" else "claude"

# ── Configuración ──────────────────────────────────────────────────────────────
OUTPUT_DIR    = Path("./world_laws_output")
DB_PATH       = OUTPUT_DIR / "world_laws.db"
BATCH_SIZE    = 20
TOTAL_TARGET  = 1000
MAX_RETRIES   = 3
SLEEP_BETWEEN = 2   # segundos entre lotes

# Cuotas base por región (suman 920; el +15% por región cubre duplicados)
REGIONS: dict[str, int] = {
    "europa_occidental":           150,
    "america_del_norte":           120,
    "america_latina":              120,
    "asia_oriental":               100,
    "europa_oriental":              90,
    "asia_meridional":              80,
    "oriente_medio_africa_norte":   80,
    "africa_subsahariana":          80,
    "organismos_supranacionales":   60,
    "oceania":                      40,
}
# Total base = 920. El margen del 15% y la fase de relleno cubren los 80 restantes.

REGION_CONTEXT: dict[str, str] = {
    "europa_occidental": (
        "Incluye: Alemania (CDU/CSU, SPD, Verdes, AfD, FDP), Francia (LREM/Renaissance, RN, LFI, PS, LR), "
        "España (PP, PSOE, Vox, Podemos/Sumar, Ciudadanos), Italia (FdI, PD, M5S, Lega, FI), "
        "Reino Unido (Conservadores, Labour, LibDem, SNP), Países Bajos (VVD, PVV, D66, GL-PvdA), "
        "Bélgica, Suecia (SD, S, M), Noruega (AP, H, FrP), Suiza (SVP, SP, FDP), "
        "Portugal (PS, PSD, Chega, BE), Irlanda (FF, FG, SF), Austria (OeVP, FPOe, SPOe), "
        "Dinamarca (S, V, DF), Finlandia (SDP, KOK, PS), Grecia (ND, SYRIZA, PASOK), Malta, Chipre."
    ),
    "america_del_norte": (
        "EEUU: leyes federales (Demócratas, Republicanos) — ACA, DACA, Tax Cuts & Jobs Act 2017, "
        "Brady Act, Dodd-Frank, CHIPS Act, Inflation Reduction Act 2022, "
        "leyes estatales de aborto (Texas SB8), cannabis, armas. "
        "Canadá: Liberal (Trudeau), Conservador (Harper/O'Toole), NDP (Singh), Bloc Québécois — "
        "ley C-11 online streaming, C-21 armas, MAID, carbon tax, Truth & Reconciliation. "
        "México: Morena, PAN, PRI — reforma energética, plan B electoral, reforma judicial 2024, "
        "Guardia Nacional, TMEC implementación."
    ),
    "america_latina": (
        "Brasil (PT/Lula, PSDB/Temer, PL/Bolsonaro): reforma pensiones 2019, marco legal Amazonas, "
        "reforma tributaria, ley de armas. "
        "Argentina (PJ/Kirchnerismo, PRO/Macri, UCR, LLA/Milei): ley omnibus, DNU desregulacion, "
        "aborto legal 2020, reforma laboral. "
        "Chile (FA/Boric, PC, PS, UDI, RN): proceso constituyente, reforma pensiones, 40 horas. "
        "Colombia (Pacto Historico/Petro, CD/Uribe): reforma salud, laboral, petrolera. "
        "Venezuela (PSUV, MUD), Bolivia (MAS), Peru, Ecuador, Uruguay (FA, PC, PN), "
        "El Salvador (Nuevas Ideas/Bukele — ley Bitcoin, regimen excepcion)."
    ),
    "asia_oriental": (
        "Japon (PLD/Komeito, PDC/Reiwa): reforma constitucional art.9, ley igualdad genero, "
        "ley secretos de estado. Corea del Sur (PPP, DP): ley antiinfiltracion, jornada laboral. "
        "China (PCCh): ley seguridad nacional HK 2020, PIPL datos personales, ley antimonopolio. "
        "Taiwan (KMT, DPP): matrimonio igualitario 2019. "
        "Indonesia (PDI-P, Golkar, PKB): Omnibus Law laboral 2020. "
        "Filipinas, Singapur (PAP, WP), Tailandia, Vietnam, Malasia."
    ),
    "europa_oriental": (
        "Polonia (PiS, KO/PO, TD, Lewica): reforma judicial 2019-2023, ley medios, ley aborto. "
        "Hungria (Fidesz, MSZP, Jobbik): ley Stop Soros, ley LGBTQ menores, ley soberania. "
        "Republica Checa (ANO, ODS), Rumania (PSD, PNL, USR), Bulgaria (GERB, BSP), "
        "Croacia (HDZ, SDP), Serbia (SNS, SSP), "
        "Ucrania (Servidor del Pueblo, pre-2022): ley tierra, ley oligarcas. "
        "Estonia (RE, EKRE), Letonia, Lituania, Eslovaquia (Smer, PS), Bosnia, Montenegro, Kosovo."
    ),
    "asia_meridional": (
        "India (BJP/Modi, INC, AAP, TMC): CAA/NRC 2019, derogacion Art.370 Cachemira, "
        "leyes agricolas 2020 (retiradas), reforma laboral 4 codigos, Criminal Procedure Code 2023. "
        "Pakistan (PTI/Imran Khan, PML-N/Sharif, PPP): ley blasfemia, 26a enmienda constitucional 2024. "
        "Bangladesh (AL, BNP), Sri Lanka (SLPFA, SJB), Nepal (CPN, NC), "
        "Afganistan (republica 2001-2021), Myanmar (NLD, junta 2021)."
    ),
    "oriente_medio_africa_norte": (
        "Israel (Likud, Labor, Shas, Ra'am, Yesh Atid): reforma judicial 2023, ley de nacion 2018. "
        "Turquia (AKP/Erdogan, CHP, HDP/DEM): presidencialismo 2017, ley desinformacion. "
        "Iran: plan nuclear, ley hijab 2022-2023. Arabia Saudi (Vision 2030): ley conduccion mujeres. "
        "EAU: reforma penal, ley cripto. Egipto (Al-Sisi): constitucion 2014, ley ONG. "
        "Marruecos (RNI, PI, PJD): Moudawwana debate. Tunez: constitucion 2014 y 2022/Saied. "
        "Libano, Irak, Jordania."
    ),
    "africa_subsahariana": (
        "Sudafrica (ANC, DA, EFF): NHI Act 2024, reforma expropiacion suelo, GNU 2024. "
        "Nigeria (APC, PDP): Petroleum Industry Act 2021, ley cripto, Electoral Act 2022. "
        "Kenia (Jubilee, ODM): BBI 2021, Finance Bill 2024. "
        "Ghana (NPP, NDC): Human Sexual Rights Bill 2024. "
        "Etiopia (PP/Abiy): ley partidos, proceso paz Tigray. "
        "Uganda (NRM): Anti-Homosexuality Act 2023. Zimbabwe (ZANU-PF): ley sedicion 2023. "
        "Tanzania (CCM), Mozambique (Frelimo, Renamo), Angola (MPLA, UNITA)."
    ),
    "organismos_supranacionales": (
        "Union Europea (PPE, S&D, Renew, ECR, ID, Verdes-ALE): GDPR 2016, AI Act 2024, "
        "European Green Deal (CBAM, Fit for 55), Digital Services Act 2022, Digital Markets Act 2022, "
        "MiCA cripto 2023, directiva salario minimo 2022, Corporate Due Diligence, "
        "Pacto Migracion y Asilo 2024. "
        "ONU — AGNU: cambio climatico, derechos digitales, descolonizacion. "
        "OIT: C189 trabajo domestico, C190 violencia y acoso. "
        "OMC: acuerdo subvenciones pesca 2022. Consejo de Europa: Convenio Estambul. "
        "MERCOSUR, ASEAN, Union Africana, CELAC."
    ),
    "oceania": (
        "Australia federal (ALP/Albanese, Liberal/Morrison, Verdes): AUKUS, "
        "ley misinformacion 2024, Voice to Parliament referendum 2023, "
        "Online Safety Act 2021, National Anti-Corruption Commission 2022. "
        "Nueva Zelanda (Labour/Ardern, National/Luxon, ACT, Verdes, Te Pati Maori): "
        "Arms Amendment Act 2019, Treaty Principles Bill 2024, Fast-track Approvals Bill. "
        "Fiji (FijiFirst, SODELPA), Papua Nueva Guinea, Islas Salomon."
    ),
}

# Fuentes oficiales por región (para el prompt de ejemplos de URL)
URL_EXAMPLES: dict[str, str] = {
    "europa_occidental":           "https://www.bundestag.de/ | https://www.legifrance.gouv.fr/ | https://www.boe.es/ | https://www.parliament.uk/",
    "america_del_norte":           "https://www.congress.gov/ | https://www.parl.ca/ | https://www.diputados.gob.mx/",
    "america_latina":              "https://www.camara.leg.br/ | https://www.hcdn.gob.ar/ | https://www.bcn.cl/",
    "asia_oriental":               "https://www.shugiin.go.jp/ | https://likms.assembly.go.kr/ | https://www.npc.gov.cn/",
    "europa_oriental":             "https://www.sejm.gov.pl/ | https://www.parlament.hu/ | https://www.psp.cz/",
    "asia_meridional":             "https://www.prsindia.org/ | https://www.na.gov.pk/ | https://sansad.in/",
    "oriente_medio_africa_norte":  "https://www.knesset.gov.il/ | https://www.tbmm.gov.tr/ | https://majles.ir/",
    "africa_subsahariana":         "https://www.parliament.gov.za/ | https://nassnig.org/ | https://www.parliament.go.ke/",
    "organismos_supranacionales":  "https://eur-lex.europa.eu/ | https://digitallibrary.un.org/ | https://normlex.ilo.org/",
    "oceania":                     "https://www.aph.gov.au/ | https://www.parliament.nz/ | https://www.parliament.govt.nz/",
}


# ── Logging ────────────────────────────────────────────────────────────────────
def setup_logging() -> logging.Logger:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "batches").mkdir(exist_ok=True)
    stream_handler = logging.StreamHandler(sys.stdout)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            stream_handler,
            logging.FileHandler(OUTPUT_DIR / "orchestration.log", encoding="utf-8"),
        ],
    )
    return logging.getLogger("laws_db")

logger = setup_logging()


# ── SQLite ─────────────────────────────────────────────────────────────────────
def init_db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS leyes (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            hash                TEXT    NOT NULL UNIQUE,
            titulo              TEXT    NOT NULL,
            pais                TEXT    NOT NULL,
            anio                INTEGER NOT NULL,
            partido_proponente  TEXT    NOT NULL,
            espectro_politico   TEXT    NOT NULL,
            estado              TEXT    NOT NULL,
            camara_origen       TEXT,
            categoria_tematica  TEXT    NOT NULL,
            descripcion         TEXT    NOT NULL,
            url_fuente          TEXT    NOT NULL,
            region              TEXT    NOT NULL,
            created_at          TEXT    DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_pais       ON leyes(pais);
        CREATE INDEX IF NOT EXISTS idx_espectro   ON leyes(espectro_politico);
        CREATE INDEX IF NOT EXISTS idx_estado     ON leyes(estado);
        CREATE INDEX IF NOT EXISTS idx_categoria  ON leyes(categoria_tematica);
        CREATE INDEX IF NOT EXISTS idx_anio       ON leyes(anio);
        CREATE INDEX IF NOT EXISTS idx_region     ON leyes(region);
    """)
    con.commit()
    logger.info(f"Base de datos: {DB_PATH}")
    return con


def compute_hash(titulo: str, pais: str, anio) -> str:
    raw = f"{titulo.strip().lower()}|{pais.strip().lower()}|{str(anio).strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def insert_laws(con: sqlite3.Connection, laws: list[dict], region: str) -> tuple[int, int]:
    inserted = duplicated = 0
    for law in laws:
        titulo = str(law.get("titulo", "")).strip()
        pais   = str(law.get("pais", "")).strip()
        anio   = law.get("anio", 0)
        if not titulo or not pais:
            continue
        h = compute_hash(titulo, pais, anio)
        try:
            con.execute(
                """INSERT INTO leyes
                   (hash, titulo, pais, anio, partido_proponente, espectro_politico,
                    estado, camara_origen, categoria_tematica, descripcion, url_fuente, region)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    h,
                    titulo,
                    pais,
                    int(anio) if str(anio).isdigit() else 0,
                    str(law.get("partido_proponente", "Desconocido")),
                    str(law.get("espectro_politico", "centro")),
                    str(law.get("estado", "desconocido")),
                    str(law.get("camara_origen", "")),
                    str(law.get("categoria_tematica", "otro")),
                    str(law.get("descripcion", "")),
                    str(law.get("url_fuente", "")),
                    region,
                ),
            )
            inserted += 1
        except sqlite3.IntegrityError:
            duplicated += 1
    con.commit()
    return inserted, duplicated


def db_count(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM leyes").fetchone()[0]


# ── Progress bar ───────────────────────────────────────────────────────────────
def pbar(current: int, total: int, width: int = 38) -> str:
    pct    = min(current / total, 1.0)
    filled = int(width * pct)
    return f"[{'█'*filled}{'░'*(width-filled)}] {current}/{total} ({pct*100:.1f}%)"


# ── Prompt ─────────────────────────────────────────────────────────────────────
def build_prompt(region: str, count: int, existing_titles: list[str]) -> str:
    context   = REGION_CONTEXT.get(region, region)
    url_hints = URL_EXAMPLES.get(region, "https://...")
    avoid     = ""
    if existing_titles:
        sample = existing_titles[-12:]
        avoid = "\n\nEVITA estas leyes (ya registradas):\n" + "\n".join(f"  - {t}" for t in sample)

    return f"""Eres un experto en derecho comparado y ciencias políticas. Genera leyes REALES para un dataset de investigación académica.

REGIÓN: {region}
CANTIDAD: {count} leyes distintas{avoid}

REGLAS:
1. Solo leyes REALES y documentadas. Rango 1945-2024.
2. Mezcla de estados: aprobada, rechazada, retirada, derogada, en_tramitacion.
3. Espectro político según el partido real que la propuso.
4. url_fuente: enlace REAL y verificable al texto oficial o a la ficha parlamentaria.
   Ejemplos para esta región: {url_hints}
   Si el enlace exacto es incierto, usa la URL del buscador oficial del parlamento.
   NUNCA dejes url_fuente vacío o con texto plano sin URL.
5. Variedad temática: laboral, fiscal, social, ambiental, educacion, seguridad,
   migracion, tecnologia, sanidad, vivienda, energia, comercio, constitucional, otro.
6. Descripciones neutrales de 2-3 frases con contexto e impacto.

CONTEXTO:
{context}

VALORES EXACTOS:
espectro_politico: "extrema_izquierda"|"izquierda"|"centroizquierda"|"centro"|"centroderecha"|"derecha"|"extrema_derecha"
estado: "aprobada"|"rechazada"|"retirada"|"en_tramitacion"|"derogada"
categoria_tematica: "laboral"|"fiscal"|"social"|"ambiental"|"educacion"|"seguridad"|"migracion"|"tecnologia"|"sanidad"|"vivienda"|"energia"|"comercio"|"constitucional"|"otro"

Responde ÚNICAMENTE con JSON puro (array). Sin markdown, sin bloques de código, sin texto extra.

[
  {{
    "titulo": "...",
    "pais": "...",
    "anio": 2019,
    "partido_proponente": "...",
    "espectro_politico": "centroizquierda",
    "estado": "aprobada",
    "camara_origen": "...",
    "categoria_tematica": "laboral",
    "descripcion": "...",
    "url_fuente": "https://..."
  }}
]"""


# ── Llamada a Claude API ───────────────────────────────────────────────────────
_api_client: anthropic.Anthropic | None = None

def get_client() -> anthropic.Anthropic:
    global _api_client
    if _api_client is None:
        _api_client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env
    return _api_client


def call_claude(prompt: str, batch_id: str) -> list[dict]:
    batch_file = OUTPUT_DIR / "batches" / f"batch_{batch_id}.json"

    for attempt in range(1, MAX_RETRIES + 1):
        logger.info(f"    Intento {attempt}/{MAX_RETRIES}")
        try:
            message = get_client().messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=6000,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = message.content[0].text.strip()

            for fence in ["```json", "```JSON", "```"]:
                raw = raw.replace(fence, "")
            raw = raw.strip()

            start, end = raw.find("["), raw.rfind("]")
            if start == -1 or end == -1:
                logger.warning("    No se encontró array JSON")
                (OUTPUT_DIR / "batches" / f"batch_{batch_id}_debug.txt").write_text(
                    raw[:3000], encoding="utf-8"
                )
                time.sleep(6 * attempt)
                continue

            data = json.loads(raw[start:end + 1])
            if not isinstance(data, list) or len(data) == 0:
                logger.warning("    JSON vacío o no es lista")
                time.sleep(6 * attempt)
                continue

            batch_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.info(f"    OK: {len(data)} leyes recibidas")
            return data

        except anthropic.RateLimitError:
            logger.warning(f"    Rate limit, esperando...")
            time.sleep(30 * attempt)
        except anthropic.APIStatusError as e:
            logger.warning(f"    API error {e.status_code}: {e.message[:200]}")
            time.sleep(6 * attempt)
        except json.JSONDecodeError as e:
            logger.warning(f"    JSON invalido: {e}")
            time.sleep(6 * attempt)
        except Exception as e:
            logger.error(f"    Error: {e}")
            time.sleep(6 * attempt)

    logger.error(f"    Lote {batch_id} fallo definitivamente")
    batch_file.write_text("[]", encoding="utf-8")
    return []


# ── Estadísticas finales ───────────────────────────────────────────────────────
def print_stats(con: sqlite3.Connection) -> None:
    rows = con.execute(
        "SELECT pais,espectro_politico,estado,categoria_tematica,anio,url_fuente FROM leyes"
    ).fetchall()

    print("\n" + "━" * 54)
    print("  WORLD LAWS DATABASE — ESTADÍSTICAS FINALES")
    print("━" * 54)
    print(f"\n📊 Total leyes únicas en BD: {len(rows)}")

    print("\n🌍 Top 15 países:")
    for p, n in Counter(r[0] for r in rows).most_common(15):
        print(f"  {n:4d}  {p}")

    print("\n🎯 Espectro político:")
    orden = ["extrema_izquierda","izquierda","centroizquierda","centro",
             "centroderecha","derecha","extrema_derecha"]
    c = Counter(r[1] for r in rows)
    for esp in orden:
        n = c.get(esp, 0)
        print(f"  {esp:22s}  {n:4d}  {'▓'*(n//5)}")

    print("\n📋 Estado:")
    for est, n in Counter(r[2] for r in rows).most_common():
        print(f"  {n:4d}  {est}")

    print("\n📁 Categoría:")
    for cat, n in Counter(r[3] for r in rows).most_common():
        print(f"  {n:4d}  {cat}")

    anos = [r[4] for r in rows if r[4]]
    if anos:
        print(f"\n📅 Rango: {min(anos)} – {max(anos)}")

    urls_validas = sum(1 for r in rows if r[5] and r[5].startswith("http"))
    print(f"\n🔗 Con URL fuente válida: {urls_validas}/{len(rows)}")
    print("━" * 54)


# ── MAIN ──────────────────────────────────────────────────────────────────────
def main() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ERROR: ANTHROPIC_API_KEY no encontrada en el entorno.")
        print("  Establece la variable: set ANTHROPIC_API_KEY=sk-ant-...")
        sys.exit(1)

    con = init_db()
    start_count = db_count(con)

    logger.info("=" * 54)
    logger.info("WORLD LAWS DATABASE ORCHESTRATOR v2")
    logger.info(f"Target: {TOTAL_TARGET} leyes  |  BD actual: {start_count}  |  {DB_PATH}")
    logger.info("=" * 54)

    batch_counter = 0

    # ── Fase 1: lotes principales por región ──────────────────────────────────
    for region, quota in REGIONS.items():
        current = db_count(con)
        if current >= TOTAL_TARGET:
            logger.info(f"Target alcanzado ({current}). Saltando {region}.")
            break

        # Pedimos quota + 15% para absorber duplicados
        effective = min(quota + int(quota * 0.15), TOTAL_TARGET - current + 20)
        logger.info(f"\n── {region}  |  cuota: {quota}  |  pedimos: {effective} ──")

        remaining = effective
        existing_titles = [
            r[0] for r in con.execute(
                "SELECT titulo FROM leyes WHERE region=? ORDER BY id DESC LIMIT 40",
                (region,)
            ).fetchall()
        ]

        while remaining > 0 and db_count(con) < TOTAL_TARGET:
            this_batch = min(remaining, BATCH_SIZE)
            batch_counter += 1
            bid = f"{batch_counter:03d}"

            logger.info(f"  Lote {bid} | {this_batch} leyes | BD: {db_count(con)}/{TOTAL_TARGET}")
            laws = call_claude(build_prompt(region, this_batch, existing_titles), bid)
            ins, dup = insert_laws(con, laws, region)
            existing_titles += [l.get("titulo", "") for l in laws]

            logger.info(f"  ✓ {ins} nuevas | {dup} duplicadas | {pbar(db_count(con), TOTAL_TARGET)}")
            remaining -= this_batch
            if remaining > 0:
                time.sleep(SLEEP_BETWEEN)

    # ── Fase 2: relleno hasta exactamente 1000 ────────────────────────────────
    fill_round = 0
    while db_count(con) < TOTAL_TARGET and fill_round < 6:
        fill_round += 1
        needed = TOTAL_TARGET - db_count(con)
        logger.info(f"\n── Relleno ronda {fill_round}: faltan {needed} leyes ──")

        region_counts = dict(
            con.execute("SELECT region, COUNT(*) FROM leyes GROUP BY region").fetchall()
        )
        sorted_regions = sorted(REGIONS.keys(), key=lambda r: region_counts.get(r, 0))

        for region in sorted_regions:
            if db_count(con) >= TOTAL_TARGET:
                break
            n = min(needed, BATCH_SIZE, 25)
            batch_counter += 1
            bid = f"fill{fill_round}_{batch_counter:03d}"
            logger.info(f"  Relleno {bid} | {region} | {n} leyes")
            existing_titles = [
                r[0] for r in con.execute(
                    "SELECT titulo FROM leyes WHERE region=? ORDER BY id DESC LIMIT 30",
                    (region,)
                ).fetchall()
            ]
            laws = call_claude(build_prompt(region, n, existing_titles), bid)
            ins, dup = insert_laws(con, laws, region)
            logger.info(f"  {ins} nuevas | {dup} dup | {pbar(db_count(con), TOTAL_TARGET)}")
            needed = TOTAL_TARGET - db_count(con)
            time.sleep(SLEEP_BETWEEN)

    # ── Resultado ─────────────────────────────────────────────────────────────
    final_count = db_count(con)
    print_stats(con)
    con.close()

    print(f"\n✅  Base de datos: {DB_PATH}")
    print(f"    Leyes únicas almacenadas: {final_count}")

    if final_count < TOTAL_TARGET:
        print(f"\n⚠️   No se alcanzó el objetivo ({final_count}/{TOTAL_TARGET}).")
        print("    Vuelve a ejecutar el script; continuará desde donde lo dejó.")
    else:
        print(f"\n🎉  ¡Objetivo cumplido! {final_count} leyes en la BD.")


if __name__ == "__main__":
    main()
