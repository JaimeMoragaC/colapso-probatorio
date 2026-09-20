#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LexControl - Motor de Inteligencia y Ordenamiento Taxonómico de Expedientes (v2.0 PRO REAL)
============================================================================================
Arquitectura de 5 Niveles COMPLETA Y FUNCIONAL:
1. Consolidación en Raíz Original (/media/jaime/c11cad3b-.../Casos2023).
2. Aspiradora Forense de archivos sueltos desde Descargas y carpetas dispersas.
3. Jerarquía Taxonómica: Cliente -> Causa/Expediente -> Categorías procesales.
4. Bandeja de Contención: /_Documentos_Generales_Sin_Rol/ para archivos de cliente sin causa.
5. Deduplicación inteligente por Hash SHA-256 para eliminar copias repetidas y Cuarentena segura.
"""

import os
import re
import shutil
import hashlib
from pathlib import Path
from datetime import datetime
import json
import urllib.request
try:
    import fitz
except ImportError:
    fitz = None

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

def extraer_caratula_ia(ruta_pdf):
    if not GEMINI_API_KEY or GEMINI_API_KEY == "TU_API_KEY_AQUI_POR_SEGURIDAD":
        return None

    if not fitz:
        print("   ⚠️ [ERROR] PyMuPDF (fitz) no instalado. No se puede hacer Micro-Auditoría.")
        return None

    try:
        doc = fitz.open(ruta_pdf)
        texto = ""
        # Extraer max 2 páginas
        for i in range(min(2, doc.page_count)):
            texto += doc[i].get_text("text") + "\n"
        doc.close()

        texto_limpio = texto.strip()[:1500]
        if len(texto_limpio) < 50:
            return None

        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"

        schema = {
            "type": "object",
            "properties": {
                "rol_rit": {"type": "string", "description": "Ej: C-1234-2023 o O-123-2024"},
                "ruc": {"type": "string"},
                "competencia": {"type": "string", "description": "Civil, Penal, Laboral, Familia o Cobranza"},
                "tribunal": {"type": "string"},
                "demandante_querellante": {"type": "string"},
                "demandado_imputado": {"type": "string"},
                "materia": {"type": "string"}
            },
            "required": ["rol_rit", "tribunal", "demandante_querellante", "demandado_imputado", "competencia"]
        }

        prompt = f"""
Eres un oficinista experto del Poder Judicial. Analiza el siguiente texto de la carátula o primeras páginas de un expediente judicial y extrae los datos estructurales solicitados en JSON estricto.
Si falta un dato, déjalo vacío o nulo, pero asegúrate de extraer el ROL/RIT, las partes y el tribunal.

TEXTO:
{texto_limpio}
"""

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": schema
            }
        }
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})

        with urllib.request.urlopen(req, timeout=10) as response:
            res = json.loads(response.read().decode('utf-8'))
            texto_respuesta = res['candidates'][0]['content']['parts'][0]['text']
            return json.loads(texto_respuesta)

    except Exception as e:
        print(f"   ⚠️ [IA FALLA] Error al procesar Micro-Auditoría: {e}")
        return None


# 1. CONFIGURACIÓN DE RUTAS RAÍZ
DISCO_CASOS_RAIZ = Path("/media/jaime/c11cad3b-6d38-462a-9c2e-49c33f1f6c18/Casos2023")
CARPETAS_ASPIRAR = [
    Path("/home/jaime/Descargas"),
    Path("/home/jaime/Descargas/colapso-probatorio"),
]

# Si el disco externo no está conectado, creamos una raíz consolidada en Descargas para probar
if not DISCO_CASOS_RAIZ.exists():
    DISCO_CASOS_RAIZ = Path("/home/jaime/Descargas/Casos2023-Consolidados")
    print(f"⚠️ Nota: Disco externo /media/... no detectado. Usando raíz consolidada local: {DISCO_CASOS_RAIZ}")

# 2. BASE DE CONOCIMIENTO: CLIENTES Y SUS CAUSAS
CLIENTES_DB = {
    "moraga": {
        "nombre": "Jaime Marcelo Moraga Carrasco (Socio - Autodefensa)",
        "rut": "8.328.581-8",
        "keywords": ["moraga", "saldivia", "medina", "1869-2026", "temuco", "digüeñes", "1869", "389-2024", "quater"],
        "causas": {
            "1869-2026": {"rol": "ROL C-1869-2026", "caratula": "MEDINA con MORAGA (3º Civil Temuco)", "keywords": ["1869", "medina", "saldivia", "temuco"]},
            "389-2024": {"rol": "ROL C-389-2024", "caratula": "Arrendamiento 389-2024", "keywords": ["389-2024", "quater", "recibe causa"]}
        }
    },
    "welt": {
        "nombre": "Ópticas Welt SpA",
        "rut": "77.176.965-K",
        "keywords": ["welt", "optica", "opticas", "1604-2025"],
        "causas": {
            "1604-2025": {"rol": "ROL C-1604-2025", "caratula": "Cobranza Ópticas Welt", "keywords": ["1604", "welt", "cobranza"]}
        }
    },
    "cuevas": {
        "nombre": "Froilán Cuevas",
        "rut": "12.057.371-5",
        "keywords": ["cuevas", "froilan", "25727-2026", "suprema"],
        "causas": {
            "25727-2026": {"rol": "ROL 25727-2026", "caratula": "Corte Suprema Cuevas Froilán", "keywords": ["25727", "suprema", "cuevas"]}
        }
    },
    "inzunza": {
        "nombre": "Juanico - Inzunza",
        "rut": "Sin RUT",
        "keywords": ["inzunza", "juanico", "1000-2023", "absolucion"],
        "causas": {
            "1000-2023": {"rol": "ROL C-1000-2023", "caratula": "JUANICO con INZUNZA", "keywords": ["1000", "inzunza"]}
        }
    },
    "laboral_penal": {
        "nombre": "Litigios Laborales y Penales Diversos",
        "rut": "Múltiples Mandantes",
        "keywords": ["84-2025", "estafa", "casas", "canete", "cañete", "304-2025", "1050-2025", "valparaiso", "125-2025"],
        "causas": {
            "84-2025": {"rol": "RIT 84-2025", "caratula": "Sentencia RIT 84-2025", "keywords": ["84-2025"]},
            "304-2025": {"rol": "ROL C-304-2025", "caratula": "Juzgado Letras Cañete - Absolución", "keywords": ["304-2025", "canete", "cañete"]},
            "4019-2025": {"rol": "RIT P-4019-2025", "caratula": "Querella Estafa Casas", "keywords": ["estafa", "casas", "acoge a tramitacion"]},
            "1050-2025": {"rol": "ROL C-1050-2025", "caratula": "Reposición y Apelación", "keywords": ["1050-22025", "1050-2025", "reposicion y apelacion"]},
            "125-2025": {"rol": "ROL 125-2025", "caratula": "Corte Apelaciones Valparaíso", "keywords": ["125-2025", "valparaiso"]}
        }
    }
}

# Subcarpetas taxonómicas estándar por expediente
CATEGORIAS_PROCESALES = {
    "demanda": "01_Demandas_y_Contestaciones",
    "contestacion": "01_Demandas_y_Contestaciones",
    "reconven": "01_Demandas_y_Contestaciones",
    "resolucion": "02_Resoluciones_OJV",
    "recibe_causa": "02_Resoluciones_OJV",
    "recibe causa": "02_Resoluciones_OJV",
    "sentencia": "02_Resoluciones_OJV",
    "acoge": "02_Resoluciones_OJV",
    "folio": "02_Resoluciones_OJV",
    "transferencia": "03_Prueba_Documental_y_Finanzas",
    "pago": "03_Prueba_Documental_y_Finanzas",
    "comprobante": "03_Prueba_Documental_y_Finanzas",
    "posiciones": "03_Prueba_Documental_y_Finanzas",
    "boleta": "03_Prueba_Documental_y_Finanzas",
    "acompaña": "04_Escritos_y_Mero_Tramite",
    "escrito": "04_Escritos_y_Mero_Tramite",
    "anuncio": "04_Escritos_y_Mero_Tramite",
    "alegato": "04_Escritos_y_Mero_Tramite",
    "reposicion": "04_Escritos_y_Mero_Tramite",
    "audiencia": "05_Audiencias_y_Actas",
    "acta": "05_Audiencias_y_Actas",
    "comparecencia": "05_Audiencias_y_Actas",
    "certificacion": "05_Audiencias_y_Actas",
    "canete": "05_Audiencias_y_Actas"
}

def calcular_hash_sha256(ruta_archivo):
    """Calcula el hash SHA-256 de un archivo para detectar duplicados idénticos."""
    hasher = hashlib.sha256()
    with open(ruta_archivo, 'rb') as f:
        while chunk := f.read(8192):
            hasher.update(chunk)
    return hasher.hexdigest()


def copiar_sin_sobrescribir(origen, destino):
    # Publica una copia completa sin reemplazar destinos existentes.
    from tempfile import TemporaryDirectory
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".copia-", dir=destino.parent) as temporal:
        copia = Path(temporal) / "documento"
        shutil.copy2(origen, copia)
        digest = calcular_hash_sha256(copia)
        candidato = destino
        intento = 0
        while True:
            try:
                # El enlace publica atómicamente y falla si el nombre ya existe.
                try:
                    os.link(copia, candidato)
                except (PermissionError, OSError) as link_err:
                    if isinstance(link_err, FileExistsError):
                        raise
                    # Si el sistema de archivos no soporta enlaces duros (ej. exFAT, FAT32):
                    if candidato.exists():
                        raise FileExistsError()
                    shutil.copy2(copia, candidato)
                return candidato, True
            except FileExistsError:
                if (not candidato.is_symlink() and candidato.is_file()
                        and calcular_hash_sha256(candidato) == digest):
                    return candidato, False
                intento += 1
                sufijo = digest[:12] + (f"-{intento}" if intento > 1 else "")
                candidato = destino.with_name(f"{destino.stem}_{sufijo}{destino.suffix}")


def identificar_cliente_y_causa(nombre):
    nombre = nombre.lower()
    for cliente in CLIENTES_DB.values():
        if any(kw in nombre for kw in cliente["keywords"]):
            causa = next((c for c in cliente["causas"].values()
                          if any(kw in nombre for kw in c["keywords"])), None)
            return cliente, causa
    if any(kw in nombre for kw in ["04-04-2025", "20250727", "medina"]):
        return CLIENTES_DB["moraga"], CLIENTES_DB["moraga"]["causas"]["1869-2026"]
    if "optica" in nombre or "welt" in nombre:
        return CLIENTES_DB["welt"], CLIENTES_DB["welt"]["causas"]["1604-2025"]
    return None, None

def destino_desconocido(ruta_orig):
    nombre = ruta_orig.name.lower()
    if ruta_orig.suffix.lower() == ".pdf":
        datos = extraer_caratula_ia(ruta_orig)
        if isinstance(datos, dict) and datos.get("rol_rit") and datos.get("demandante_querellante"):
            rol = re.sub(r'[^a-zA-Z0-9_-]', '', str(datos["rol_rit"]))
            demandante = re.sub(r'[^a-zA-Z0-9_ -]', '', str(datos["demandante_querellante"]))
            demandado = re.sub(r'[^a-zA-Z0-9_ -]', '', str(datos.get("demandado_imputado") or "Desconocido"))
            if rol and demandante:
                return DISCO_CASOS_RAIZ / f"[NUEVOS] {demandante}" / f"[{rol}] {demandante} con {demandado}" / "01_Expediente"
    if any(kw in nombre for kw in ["sentencia", "resolucion", "corte", "juzgado", "demanda", "querella", "absolucion", "alegato"]):
        return DISCO_CASOS_RAIZ / "_Cuarentena_Para_Revisar_Abogado"
    return None

def determinar_destino(ruta_orig, cliente, causa):
    if cliente is None:
        return destino_desconocido(ruta_orig), False
    base = DISCO_CASOS_RAIZ / f"[{cliente['rut']}] {cliente['nombre']}"
    if causa is None:
        return base / "_Documentos_Generales_Sin_Rol", True
    categoria = next((cat for kw, cat in CATEGORIAS_PROCESALES.items()
                      if kw in ruta_orig.name.lower()), "04_Escritos_y_Mero_Tramite")
    return base / f"[{causa['rol']}] {causa['caratula']}" / categoria, False

def procesar_documento(ruta_orig, hashes_existentes):
    resultado = {"estado": "omitido", "sin_causa": False, "destino": None, "error": None}
    try:
        digest = calcular_hash_sha256(ruta_orig)
    except OSError as e:
        return {**resultado, "estado": "error", "error": f"No se pudo calcular el hash: {e}"}
    if digest in hashes_existentes:
        return {**resultado, "estado": "duplicado"}
    try:
        cliente, causa = identificar_cliente_y_causa(ruta_orig.name)
        destino, sin_causa = determinar_destino(ruta_orig, cliente, causa)
        if destino is None:
            return resultado
        fecha = datetime.fromtimestamp(ruta_orig.stat().st_mtime).strftime('%Y-%m-%d')
        nombre = re.sub(r'[^a-zA-Z0-9_.-]', '_', ruta_orig.name)
        ruta_final, copiado = copiar_sin_sobrescribir(ruta_orig, destino / f"{fecha}_{nombre}")
        hashes_existentes.add(calcular_hash_sha256(ruta_final))
        return {**resultado, "estado": "copiado" if copiado else "duplicado",
                "destino": ruta_final, "sin_causa": sin_causa}
    except Exception as e:
        return {**resultado, "estado": "error", "error": str(e)}


def clasificar_y_consolidar():
    print("="*80)
    print("⚡ [NIVEL 1] Inicializando Consolidación en Raíz:", DISCO_CASOS_RAIZ)
    print("="*80)
    DISCO_CASOS_RAIZ.mkdir(parents=True, exist_ok=True)

    hashes_existentes = set()
    archivos_procesados = 0
    archivos_duplicados = 0
    archivos_sin_causa = 0
    resumen = {"copiado": 0, "duplicado": 0, "omitido": 0, "error": 0}

    # 1. Mapear hashes de los archivos que YA están en Casos2023 para evitar duplicarlos
    for root, _, files in os.walk(DISCO_CASOS_RAIZ):
        for file in files:
            ruta_comp = Path(root) / file
            if ruta_comp.is_file():
                try:
                    hashes_existentes.add(calcular_hash_sha256(ruta_comp))
                except OSError as e:
                    print(f"   ⚠️ No se pudo indexar el hash de {ruta_comp}: {e}")

    # 2. Aspirar archivos de las carpetas dispersas (Descargas, colapso-probatorio, etc.)
    carpetas_a_procesar = [p for p in CARPETAS_ASPIRAR if p.exists()]

    for carpeta_origen in carpetas_a_procesar:
        print(f"\n🌪️ [NIVEL 2] Aspirando y escaneando carpeta: {carpeta_origen}")
        for root, _, files in os.walk(carpeta_origen):
            # No escanear carpetas de nodo, git, compilación o nuestra raíz de destino
            if any(ign in str(root) for ign in ["node_modules", ".git", "Casos2023", "LexControl-", ".cache", ".cargo", "target", ".vscode", "__pycache__", ".venv"]):
                continue

            for file in files:
                # Filtrar archivos temporales o irrelevantes (.js, .html, .css, etc.) para centrarse en documentos legales
                if file.startswith('.') or not file.lower().endswith(('.pdf', '.docx', '.doc', '.xlsx', '.xls', '.png', '.jpg', '.jpeg')):
                    continue

                ruta_orig = Path(root) / file
                if not ruta_orig.is_file():
                    continue

                resultado = procesar_documento(ruta_orig, hashes_existentes)


                estado = resultado["estado"]
                resumen[estado] += 1
                if estado == "copiado":
                    archivos_procesados += 1
                    archivos_sin_causa += int(resultado["sin_causa"])
                    print(f"   ✅ [CLASIFICADO] {file} --> {resultado['destino']}")
                elif estado == "duplicado":
                    archivos_duplicados += 1
                elif estado == "error":
                    print(f"   ❌ Error procesando {file}: {resultado['error']}")

    print("\n" + "="*80)
    print(f"Ordenamiento finalizado: {resumen}")
    print(f"📂 Raíz Consolidada en : {DISCO_CASOS_RAIZ}")
    print(f"✅ Archivos Clasificados y Trasladados a Expedientes: {archivos_procesados - archivos_sin_causa}")
    print(f"🗂️ Archivos en Bandeja General de Cliente (Sin Rol): {archivos_sin_causa}")
    print(f"🗑️ Duplicados Exactos Ignorados/Deduplicados       : {archivos_duplicados}")
    print("="*80)
    return resumen
if __name__ == "__main__":
    clasificar_y_consolidar()
