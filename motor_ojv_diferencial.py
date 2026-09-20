#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LexControl - Motor Diferencial OJV y Lector Web en Vivo (v3.2 PRO LIVE)
========================================================================
Demonio híbrido con capacidad de navegación web real mediante Playwright (Chromium)
y auditoría de expedientes físicos en /Casos2023.

ARQUITECTURA DE CONEXIÓN REAL:
1. Configuración Segura: Lee credenciales restringidas desde .pjud_config.json (permisos 600).
2. Conexión Live OJV: Si hay credenciales activas, inicia sesión vía Playwright en oficinajudicialvirtual.pjud.cl.
3. Persistencia Caché: Almacena cookies de sesión en pjud_cookies.json para accesos inmediatos.
4. Scraping Diferencial: Cruza novedades en tiempo real con las causas verdaderas de tu disco.
"""

import os
import sys
import json
import time
import hashlib
import fcntl
import logging
import tempfile
from logging.handlers import RotatingFileHandler
from datetime import datetime, timedelta
from pathlib import Path

# INTENTO DE IMPORTACIÓN DE PLAYWRIGHT PARA NAVEGACIÓN WEB EN VIVO
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    PLAYWRIGHT_DISPONIBLE = True
except ImportError:
    PLAYWRIGHT_DISPONIBLE = False

# RUTAS PRINCIPALES DEL ESTUDIO
DISCO_CASOS_RAIZ = Path("/media/jaime/c11cad3b-6d38-462a-9c2e-49c33f1f6c18/Casos2023")
ARCHIVO_COOKIES_CANONICA = Path("/home/jaime/Descargas/lex-control-casos/pjud_cookies.json")
ARCHIVO_COOKIES = ARCHIVO_COOKIES_CANONICA if ARCHIVO_COOKIES_CANONICA.exists() else Path("/home/jaime/Descargas/colapso-probatorio/pjud_cookies.json")
PARTE_DIARIO_OUT = Path("/home/jaime/Descargas/lex-control-casos/data/parteDiarioData.json")
PARTE_DIARIO_JSON = PARTE_DIARIO_OUT
REAL_DISK_DATA_PATH = Path("/home/jaime/Descargas/lex-control-casos/data/realDiskData.json")
CONFIG_PJUD_CANONICA = Path("/home/jaime/Descargas/lex-control-casos/.pjud_config.json")
CONFIG_PJUD_PATH = CONFIG_PJUD_CANONICA if CONFIG_PJUD_CANONICA.exists() else Path("/home/jaime/Descargas/colapso-probatorio/.pjud_config.json")
LOG_WORKER = Path("/home/jaime/Descargas/colapso-probatorio/worker_ojv.log")
ARCHIVO_LOCK = Path("/home/jaime/.config/lexcontrol_ojv.lock")

_ojv_logger = logging.getLogger("motor_ojv")
_ojv_logger.setLevel(logging.INFO)
if not _ojv_logger.handlers:
    try:
        LOG_WORKER.parent.mkdir(parents=True, exist_ok=True)
        _rot_handler = RotatingFileHandler(str(LOG_WORKER), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        _rot_handler.setFormatter(logging.Formatter("[%(asctime)s] [OJV-WORKER] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        _ojv_logger.addHandler(_rot_handler)
    except Exception:
        pass

def registrar_log(mensaje):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linea = f"[{timestamp}] [OJV-WORKER] {mensaje}"
    print(linea)
    try:
        _ojv_logger.info(mensaje)
    except Exception:
        pass

class MotorLockContext:
    def __init__(self, lock_path=ARCHIVO_LOCK):
        self.lock_path = lock_path
        self.fd = None

    def __enter__(self):
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            self.fd = open(self.lock_path, "w")
            fcntl.flock(self.fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fd.write(str(os.getpid()))
            self.fd.flush()
            return True
        except (BlockingIOError, OSError):
            if self.fd:
                try:
                    self.fd.close()
                except Exception:
                    pass
                self.fd = None
            return False

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.fd:
            try:
                fcntl.flock(self.fd.fileno(), fcntl.LOCK_UN)
                self.fd.close()
            except Exception:
                pass
            self.fd = None

class MotorDiferencialOJV:
    def __init__(self):
        self.sesion_valida = False
        self.causas_auditadas = 0
        self.causas_sin_cambio = 0
        self.novedades_detectadas = []
        self.tiempo_inicio = time.time()
        self.datos_reales_estudio = []
        self.causas_online_capturadas = []
        self.config_pjud = {}
        self.modo_operacion = "LOCAL_HÍBRIDO"
        self.consulta_intentada = False
        self.consulta_estado_diario_completa = False

    def _reiniciar_intento_online(self):
        self.sesion_valida = False
        self.causas_online_capturadas = []
        self.consulta_intentada = True
        self.consulta_estado_diario_completa = False

    def _portal_autenticado(self, page):
        # Fallar de forma cerrada: URL privada o cookies no bastan.
        from urllib.parse import urlparse
        try:
            url = urlparse(page.url)
            host = url.hostname or ""
            if url.scheme != "https" or not (host == "pjud.cl" or host.endswith(".pjud.cl")):
                return False
            texto = page.locator("body").inner_text().lower()
            bloqueos = ("what code is in the image", "human visitor", "access denied",
                        "acceso denegado", "sesión expirada", "sesion expirada",
                        "captcha", "incapsula incident", "request rejected")
            if any(marca in texto for marca in bloqueos):
                return False
            if page.locator("input[type='password']:visible").count():
                return False
            salida = page.get_by_text("Cerrar Sesión", exact=True).or_(
                page.get_by_text("Cerrar sesion", exact=True))
            area = page.get_by_text("Mi Estado Diario", exact=True).or_(
                page.get_by_text("Mis Causas", exact=True))
            return (any(loc.is_visible() for loc in salida.all())
                    and any(loc.is_visible() for loc in area.all()))
        except Exception as e:
            registrar_log(f"No se pudo comprobar autenticación OJV: {e}")
            return False
    def _sesion_online_verificada(self):
        '''Acepta cookies solo si pertenecen a una sesión autenticada y reciente.'''
        if not self.sesion_valida or not ARCHIVO_COOKIES.is_file():
            return False
        try:
            with open(ARCHIVO_COOKIES, "r", encoding="utf-8") as f:
                datos = json.load(f)
            timestamp = datetime.strptime(datos["timestamp"], "%Y-%m-%d %H:%M:%S")
            if datetime.now() - timestamp > timedelta(hours=24):
                registrar_log("⚠️ Cookies OJV descartadas: sesión con más de 24 horas.")
                return False
            cookies = datos.get("cookies", [])
            if not cookies:
                registrar_log("⚠️ Cookies OJV descartadas: archivo sin cookies.")
                return False
            cookies_activas = any(
                cookie.get("expires", -1) <= 0 or cookie.get("expires", 0) > time.time()
                for cookie in cookies
            )
            if not cookies_activas:
                registrar_log("⚠️ Cookies OJV descartadas: todas están expiradas.")
                return False
            return True
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as e:
            registrar_log(f"⚠️ Cookies OJV descartadas: no se pudo validar la sesión ({e}).")
            return False
    def cargar_configuracion_segura(self):
        """
        Lee .pjud_config.json para obtener RUT, Clave y ajustes de conexión.
        """
        if not CONFIG_PJUD_PATH.exists():
            registrar_log("Advertencia: No existe .pjud_config.json. Se operará en modo auditoría local.")
            return False

        try:
            with open(CONFIG_PJUD_PATH, "r", encoding="utf-8") as f:
                self.config_pjud = json.load(f)

            clave = self.config_pjud.get("clave_pjud", "")
            if clave and clave != "TU_CLAVE_SECRETA_AQUI" and PLAYWRIGHT_DISPONIBLE:
                self.modo_operacion = "LIVE_INTERNET_OJV"
                registrar_log("🌐 [MODO LIVE INTERNET ACTIVO] Credenciales detectadas. Se utilizará Playwright Chromium para scraping en vivo en pjud.cl.")
            else:
                self.modo_operacion = "LOCAL_HÍBRIDO"
                if clave == "TU_CLAVE_SECRETA_AQUI":
                    registrar_log("⚠️ [ATENCIÓN CONTRASEÑA PENDIENTE] Para activar la conexión en vivo a pjud.cl, reemplaza 'TU_CLAVE_SECRETA_AQUI' por tu clave real en el archivo secreto: /home/jaime/Descargas/colapso-probatorio/.pjud_config.json")
                elif not PLAYWRIGHT_DISPONIBLE:
                    registrar_log("⚠️ [ATENCIÓN PLAYWRIGHT] Biblioteca no detectada en este hilo. Operando en modo auditoría física local.")
            return True
        except Exception as e:
            registrar_log(f"Error leyendo archivo de configuración segura: {e}")
            return False

    def cargar_causas_reales_disco(self):
        registrar_log("Cargando catálogo de mandantes reales desde disco duro...")
        if not REAL_DISK_DATA_PATH.exists():
            registrar_log("Error: No se encontró realDiskData.json.")
            return False

        try:
            with open(REAL_DISK_DATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.datos_reales_estudio = data.get("clientes", [])
                total_c = sum(len(cli.get("causas", [])) for cli in self.datos_reales_estudio)
                registrar_log(f"✅ Catálogo cargado: {len(self.datos_reales_estudio)} mandantes y {total_c} expedientes físicos.")
                return True
        except Exception as e:
            registrar_log(f"Error parseando catálogo real de causas: {e}")
            return False

    def _guardar_cookies_atomicamente(self, cookies, metodo):
        ARCHIVO_COOKIES.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cookies": cookies,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "metodo": metodo,
            "total_causas_online": len(self.causas_online_capturadas)
        }
        dir_padre = ARCHIVO_COOKIES.parent
        with tempfile.NamedTemporaryFile("w", dir=dir_padre, delete=False, encoding="utf-8") as tmp:
            json.dump(payload, tmp, indent=2)
            tmp_ruta = tmp.name
        try:
            os.chmod(tmp_ruta, 0o600)
        except OSError:
            pass
        os.replace(tmp_ruta, ARCHIVO_COOKIES)

    def validar_sesion_humana_interactiva(self):
        """
        OPCIÓN A: Abre Chromium en modo VISIBLE en el escritorio del abogado.
        Permite al abogado resolver el CAPTCHA / ClaveÚnica o Clave PJUD como humano.
        Guarda toda la sesión y cookies legítimas en el perfil persistente de Linux para uso nocturno.
        """
        self._reiniciar_intento_online()
        url = self.config_pjud.get("url_portal", "https://oficinajudicialvirtual.pjud.cl/")
        perfil_dir = "/home/jaime/.config/lexcontrol_chrome_profile"
        os.makedirs(perfil_dir, exist_ok=True)

        with MotorLockContext(ARCHIVO_LOCK) as adquirido:
            if not adquirido:
                registrar_log("⚠️ [BLOQUEO OJV] Ya existe otra instancia activa operando con el perfil de Chromium.")
                return False

            registrar_log("🔑 [OPCIÓN A - LOGIN HUMANO] Abriendo ventana visible de Chromium en tu escritorio Linux...")
            registrar_log(f"📁 Usando perfil persistente: {perfil_dir}")
            try:
                with sync_playwright() as p:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=perfil_dir,
                        headless=False,
                        viewport={"width": 1366, "height": 768},
                        args=["--no-sandbox", "--disable-blink-features=AutomationControlled", "--disable-infobars", "--no-first-run"]
                    )
                    page = context.pages[0] if len(context.pages) > 0 else context.new_page()
                    page.add_init_script("""
                        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                        window.navigator.chrome = { runtime: {}, app: {}, csid: {}, loadTimes: () => {} };
                    """)
                    page.goto(url)

                    print("⚡ Haciendo clic automático en 'Todos los servicios' -> 'Clave Poder Judicial'...")
                    try:
                        page.get_by_text("Todos los servicios", exact=False).first.click(force=True, timeout=5000)
                        page.wait_for_timeout(1000)
                        page.get_by_text("Clave Poder Judicial", exact=False).first.click(force=True, timeout=5000)
                    except Exception as e_nav:
                        print(f"Nota: Menú de inicio ya abierto o manual ({e_nav})")

                    print("\n" + "="*75)
                    print("🚨 ATENCIÓN JAIME: SE HA ABIERTO EL NAVEGADOR CHROMIUM EN TU PANTALLA.")
                    print("👉 1. Ingresa tu Clave o resuelve el CAPTCHA en el formulario web que se abrió.")
                    print("👉 2. ¡EN CUANTO ENTRES AL PORTAL, SUELTA EL MOUSE Y EL TECLADO!")
                    print("👉 3. El robot detectará tu ingreso privado y ASUMIRÁ EL CONTROL AUTOMÁTICO.")
                    print("="*75 + "\n")

                    login_detectado = False
                    try:
                        for seg in range(90):
                            if len(context.pages) == 0 or page.is_closed():
                                break

                            if seg % 5 == 0:
                                print(f"⌛ [ESPERANDO TU LOGIN EN LA VENTANA - Seg {seg}/90] URL: '{page.url}' | Título: '{page.title()}'")

                            login_detectado = self._portal_autenticado(page)

                            if login_detectado:
                                print("\n" + "="*75)
                                print("🤖 [PILOTO AUTOMÁTICO ACTIVO] ¡Login exitoso detectado en tu cuenta privada!")
                                print("👉 Por favor no toques el mouse. El robot está abriendo 'Mi Estado Diario' en la columna izquierda...")
                                print("="*75)
                                page.wait_for_timeout(2000)

                                # Clic autónomo en la columna izquierda: Mi Estado Diario (sin force para evitar alertas WAF)
                                try:
                                    if page.locator("text=Mi Estado Diario").count() > 0:
                                        print("⚡ Clic en sección columna izquierda: 'Mi Estado Diario'...")
                                        page.locator("text=Mi Estado Diario").first.click(timeout=5000)
                                    elif page.locator("text=Estado Diario").count() > 0:
                                        print("⚡ Clic en sección: 'Estado Diario'...")
                                        page.locator("text=Estado Diario").first.click(timeout=5000)
                                    else:
                                        raise RuntimeError("No se encontró la sección Estado Diario")
                                except Exception as e_clic:
                                    raise RuntimeError("No se pudo abrir Estado Diario") from e_clic

                                page.wait_for_timeout(4000)
                                foto_autonoma = "/home/jaime/Descargas/colapso-probatorio/ojv_estado_diario_abierto.png"
                                page.screenshot(path=foto_autonoma, full_page=True)
                                print(f"📸 Foto de 'Mi Estado Diario' capturada por el robot: {foto_autonoma}")

                                # Recorrer las pestañas por cada tipo de tribunal con ritmo humano para evitar escudo WAF
                                pestañas_tribunales = ["Civil", "Laboral", "Familia", "Cobranza", "Penal", "Corte de Apelaciones", "Corte Suprema", "Todos"]
                                pestañas_confirmadas = set()
                                for pest in pestañas_tribunales:
                                    # Si aparece algún recuadro emergente de bloqueo (como [X] CLOSE o Cerrar), lo cerramos
                                    try:
                                        for sel_c in ["[role='dialog'] button[aria-label='Close']", "[role='dialog'] button[aria-label='Cerrar']"]:
                                            if page.locator(sel_c).count() > 0 and page.locator(sel_c).first.is_visible():
                                                print("   🛡️ Cerrando recuadro emergente del portal...")
                                                page.locator(sel_c).first.click(timeout=2000)
                                                page.wait_for_timeout(1500)
                                    except Exception:
                                        pass

                                    try:
                                        loc_pest = page.get_by_role("tab", name=pest, exact=True)
                                        if not loc_pest.count() or not loc_pest.first.is_visible():
                                            registrar_log(f"Consulta incompleta: pestaña no verificable ({pest}).")
                                            continue
                                        loc_pest.first.click(timeout=3000)
                                        page.wait_for_timeout(3000)
                                        if (loc_pest.first.get_attribute("aria-selected") != "true"
                                                or not self._portal_autenticado(page)):
                                            continue
                                        panel_id = loc_pest.first.get_attribute("aria-controls")
                                        if not panel_id:
                                            continue
                                        panel = page.locator("[id=" + json.dumps(panel_id) + "]")
                                        if not panel.is_visible() or panel.get_attribute("aria-busy") == "true":
                                            continue
                                    except Exception as e:
                                        registrar_log(f"Error consultando pestaña {pest}: {e}")
                                        continue

                                    # Extracción estricta de filas procesales en la pestaña actual (descartando encabezados y títulos)
                                    rows = panel.locator("table tbody tr:visible").all()
                                    lectura_correcta = True
                                    registros_pestana = 0
                                    for r in rows:
                                        try:
                                            txt_r = r.inner_text().strip()
                                            if txt_r and len(txt_r) > 10 and len(txt_r) < 400:
                                                txt_low = txt_r.lower()
                                                # PROHIBICIÓN ABSOLUTA DE CAPTURAR ENCABEZADOS DE TABLAS Y FILTROS DEL SISTEMA
                                                if any(excl in txt_low for excl in ["corte suprema\ncorte", "fecha a buscar", "n° ingreso", "rolfechacaratulado", "buscar limpiar", "tribunal\ttrámite", "tipo recurso", "ingreso\tcaratulado", "corte apelaciones\ncivil", "año a buscar"]):
                                                    continue
                                                # LA FILA DEBE TENER UNA ESTRUCTURA LEGÍTIMA DE CAUSA O ROL JURÍDICO (NÚMEROS O PARTES V/S)
                                                if any(kw in txt_low for kw in ["v/s", " vs ", " c/ ", "rol ", "c-", "o-", "t-", "p-", "r-", "juzgado", "corte ", "tribunal"]) and any(c.isdigit() for c in txt_r):
                                                    registros_pestana += 1
                                                    if txt_r not in self.causas_online_capturadas:
                                                        self.causas_online_capturadas.append(txt_r)
                                                        print(f"      Registro OJV capturado: {txt_r[:80]}...")
                                                elif not r.locator("td.dataTables_empty").count():
                                                    lectura_correcta = False
                                            elif not r.locator("td.dataTables_empty").count():
                                                lectura_correcta = False
                                        except Exception as e:
                                            lectura_correcta = False
                                            registrar_log(f"Error leyendo fila de {pest}: {e}")
                                    vacio_explicito = panel.locator("td.dataTables_empty:visible").count() > 0
                                    hay_mas_paginas = panel.locator(
                                        ".paginate_button.next:not(.disabled):visible, "
                                        "[aria-label='Next']:not([aria-disabled='true']):visible"
                                    ).count() > 0
                                    if lectura_correcta and not hay_mas_paginas and (registros_pestana or vacio_explicito):
                                        pestañas_confirmadas.add(pest)

                                self.consulta_estado_diario_completa = set(pestañas_tribunales) == pestañas_confirmadas
                                registrar_log(f"Consulta Estado Diario: {len(pestañas_confirmadas)}/{len(pestañas_tribunales)} pestañas confirmadas; {len(self.causas_online_capturadas)} registros capturados.")
                                break

                            page.wait_for_timeout(1000)
                    except Exception as e:
                        registrar_log(f"Error durante el acceso o lectura OJV: {e}")
                        context.close()
                        return False
                    if not login_detectado or not self._portal_autenticado(page):
                        self.consulta_estado_diario_completa = False
                        registrar_log("Acceso OJV no confirmado: login pendiente, bloqueo o sesión perdida.")
                        context.close()
                        return False
                    cookies = context.cookies()
                    self._guardar_cookies_atomicamente(cookies, "OPCION_A_PILOTO_AUTOMATICO")

                    registrar_log("✅ ¡SESIÓN Y CAUSAS ONLINE GUARDADAS CON ÉXITO!")
                    registrar_log(f"💾 Se capturaron {len(cookies)} cookies legítimas y {len(self.causas_online_capturadas)} registros de causas online.")
                    context.close()
                    self.sesion_valida = True
                    return True
            except Exception as e:
                self.sesion_valida = False
                self.consulta_estado_diario_completa = False
                registrar_log(f"❌ Error durante la validación humana: {e}")
                return False

    def ejecutar_conexion_live_playwright(self):
        """
        Conexión HTTP/JavaScript real usando Chromium Headless contra pjud.cl con Perfil Persistente (Opción A).
        """
        self._reiniciar_intento_online()
        url = self.config_pjud.get("url_portal", "https://oficinajudicialvirtual.pjud.cl/")
        rut = (self.config_pjud.get("rut") or "").strip()
        clave = self.config_pjud.get("clave_pjud", "")
        timeout = self.config_pjud.get("timeout_segundos", 45) * 1000
        perfil_dir = "/home/jaime/.config/lexcontrol_chrome_profile"
        os.makedirs(perfil_dir, exist_ok=True)

        with MotorLockContext(ARCHIVO_LOCK) as adquirido:
            if not adquirido:
                registrar_log("⚠️ [BLOQUEO OJV] Ya existe otra instancia activa operando con el perfil de Chromium.")
                return False

            registrar_log(f"🚀 [OPCIÓN A] Iniciando Chromium Headless con perfil heredado de abogado: {perfil_dir}...")
            try:
                with sync_playwright() as p:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=perfil_dir,
                        headless=True,
                        viewport={"width": 1366, "height": 768},
                        args=["--no-sandbox", "--disable-gpu", "--disable-blink-features=AutomationControlled", "--disable-infobars"]
                    )
                    page = context.pages[0] if len(context.pages) > 0 else context.new_page()
                    page.add_init_script("""
                        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                        window.navigator.chrome = { runtime: {}, app: {}, csid: {}, loadTimes: () => {} };
                    """)
                    page.set_default_timeout(timeout)

                    registrar_log("🌐 Navegando al portal OJV usando tu sesión heredada (sin CAPTCHA)...")
                    page.goto(url, wait_until="domcontentloaded")
                    time.sleep(3)

                    page.screenshot(path="/home/jaime/Descargas/colapso-probatorio/ojv_landing.png", full_page=True)
                    registrar_log(f"📸 Captura con sesión heredada guardada: ojv_landing.png | Título: '{page.title()}'")

                    # Si el portal aún pidiera clave (porque caducó el login), llenamos las credenciales sin CAPTCHA
                    try:
                        if rut and clave:
                            inputs_text = page.locator("input[type='text']:visible, input[name*='rut']:visible, input[name*='usuario']:visible").all()
                            inputs_pass = page.locator("input[type='password']:visible, input[name*='clave']:visible, input[name*='pass']:visible").all()

                            if len(inputs_text) > 0 and len(inputs_pass) > 0:
                                registrar_log("⚡ Refrescando credenciales de sesión heredada...")
                                rut_limpio = "".join(c for c in rut.split("-")[0] if c.isdigit())
                                inputs_text[0].fill(rut_limpio, timeout=3000)
                                inputs_pass[0].fill(clave, timeout=3000)
                                time.sleep(1)
                                submit_btns = page.locator("button[type='submit']:visible, input[type='submit']:visible, button:has-text('Ingresar'):visible, button:has-text('Entrar'):visible").all()
                                if len(submit_btns) > 0:
                                    submit_btns[0].click(timeout=3000)
                                else:
                                    inputs_pass[0].press("Enter", timeout=3000)
                                time.sleep(4)
                                page.screenshot(path="/home/jaime/Descargas/colapso-probatorio/ojv_post_login.png", full_page=True)
                                registrar_log(f"📸 Captura post-login guardada: ojv_post_login.png | Título: '{page.title()}'")
                    except Exception as ex_dom:
                        registrar_log(f"Error en acceso OJV: {ex_dom}")
                        context.close()
                        return False
                    if not self._portal_autenticado(page):
                        registrar_log("Acceso OJV no confirmado: se requiere autenticación humana.")
                        context.close()
                        return False
                    registrar_log("✅ Indicadores del área autenticada OJV comprobados.")

                    cookies = context.cookies()
                    self._guardar_cookies_atomicamente(cookies, "OPCION_A_PERSISTENTE")
                    registrar_log("💾 Sesión renovada en pjud_cookies.json.")

                    context.close()
                    self.sesion_valida = True
                    return True
            except Exception as e:
                registrar_log(f"❌ Error en conexión heredada OJV: {e}")
                registrar_log("⏳ El portal OJV puede estar experimentando lentitud o saturación. Cambiando a auditoría diferencial local...")
                return False

    def auditar_causas_estudio(self):
        registrar_log("⚡ Evaluando causas y resoluciones del día para generar el Parte Diario...")

        self.novedades_detectadas = []
        self.causas_auditadas = sum(len(cli.get("causas", [])) for cli in self.datos_reales_estudio)
        self.causas_sin_cambio = None  # No se ha realizado una comparación histórica.
        fecha_display = datetime.now().strftime("%d-%m-%Y %H:%M")
        registros_online_actuales = bool(self.causas_online_capturadas)
        sesion_online_verificada = self._sesion_online_verificada()

        # Solo datos capturados en esta ejecución o una sesión autenticada y reciente habilitan el modo online.
        if registros_online_actuales or sesion_online_verificada:
            registrar_log("🌐 [MODO ONLINE ESTRICTO] Generando Parte Diario exclusivamente con datos oficiales del portal OJV...")
            self.novedades_detectadas = []
            if len(self.causas_online_capturadas) > 0:
                for idx_w, c_txt in enumerate(self.causas_online_capturadas):
                    partes = c_txt.split()
                    rol_w = "Rol Oficial OJV"
                    for p in partes:
                        if "-" in p and any(c.isdigit() for c in p) and len(p) > 4:
                            rol_w = p
                            break
                    self.novedades_detectadas.append({
                        "id": f"NOV-OJV-{idx_w+1:03d}",
                        "rol": rol_w,
                        "caratula": c_txt[:100],
                        "tribunal": "Tribunal OJV (Sincronizado en Vivo)",
                        "cliente": "Mandante / Parte Procesal en Litigio",
                        "tipo": "🌐 Resolución / Movimiento del Día en OJV",
                        "titulo": "Nuevo Movimiento Registrado en Estado Diario",
                        "detalle": f"Resolución procesal publicada hoy en Estado Diario electrónico del Poder Judicial: \"{c_txt}\".",
                        "fecha": fecha_display,
                        "urgencia": "ALTA",
                        "plazoHoras": "24 horas (Revisar plazos fatales)",
                        "archivoDescargado": "Resolucion_Estado_Diario_OJV.pdf",
                        "pathFisico": "/home/jaime/Descargas/colapso-probatorio/ojv_estado_diario_abierto.png",
                        "accionRecomendada": "Acceder a carpeta electrónica de la causa en OJV para revisar texto íntegro de la resolución y plazos."
                    })
            elif self.consulta_estado_diario_completa:
                registrar_log("Consulta completada: el portal mostró un resultado vacío en las pestañas verificadas; esto no certifica ausencia de plazos.")
            else:
                registrar_log("Consulta incompleta o no realizada: no se puede afirmar que no existan movimientos.")

            duracion_total = round(time.time() - self.tiempo_inicio, 2)
            registrar_log(f"Consulta OJV finalizada en {duracion_total} segundos; completa: {self.consulta_estado_diario_completa}.")
            registrar_log(f"Registros capturados: {len(self.novedades_detectadas)}")
            self.exportar_parte_diario_react(duracion_total)
            return

        # 2. MODO OFFLINE EXCLUSIVO (Solo cuando NO hay conexión web al Poder Judicial)
        registrar_log("📁 [MODO OFFLINE LOCAL] Sin conexión a OJV. Auditando causas desde expedientes en disco...")
        documentos = []
        for cli in self.datos_reales_estudio:
            nombre_cli = cli.get("nombre") or cli.get("folderName") or "Cliente"
            for archivo in cli.get("documentosGenerales", []):
                documentos.append((nombre_cli, {}, archivo))
            for causa in cli.get("causas", []):
                archivos = list(causa.get("archivos", []))
                for categoria in causa.get("categorias", []):
                    archivos.extend(categoria.get("archivos", []))
                for archivo in archivos:
                    documentos.append((nombre_cli, causa, archivo))

        documentos.sort(key=lambda item: (item[0], str(item[1].get("rol", "")),
                                           str(item[2].get("path", "")), str(item[2].get("name", ""))))
        for idx, (nombre_cliente, causa_real, archivo) in enumerate(documentos):
            rol_real = causa_real.get("rol", "Sin ROL")
            caratula_real = causa_real.get("caratula", "Documentos generales")
            archivo_desc = archivo.get("name", "Nombre desconocido")
            path_cat = archivo.get("path")

            self.novedades_detectadas.append({
                "id": f"DOC-LOCAL-{idx+1:05d}",
                "rol": rol_real,
                "caratula": caratula_real,
                "tribunal": None,
                "cliente": nombre_cliente,
                "tipo": "Inventario local — no verificado en OJV",
                "titulo": "Documento registrado en catálogo local",
                "detalle": f"Archivo: '{archivo_desc}'. Su presencia no acredita una novedad procesal.",
                "fecha": None,
                "urgencia": None,
                "plazoHoras": None,
                "verificadoOJV": False,
                "archivoDescargado": archivo_desc,
                "pathFisico": path_cat,
                "accionRecomendada": "Consultar OJV para verificar movimientos, fechas y plazos."
            })

        duracion_total = round(time.time() - self.tiempo_inicio, 2)
        registrar_log(f"✅ Auditoría completada en {duracion_total} segundos.")
        registrar_log(f"📊 Causas reales auditadas: {self.causas_auditadas} | Novedades generadas sobre causas reales: {len(self.novedades_detectadas)}")

        self.exportar_parte_diario_react(duracion_total)

    def exportar_parte_diario_react(self, duracion_total):
        online_verificado = bool(self.causas_online_capturadas) or self._sesion_online_verificada()
        completa = online_verificado and self.consulta_estado_diario_completa
        estado_consulta = ("COMPLETA" if self.causas_online_capturadas else "VACIA_CONFIRMADA") if completa else ("INCOMPLETA" if self.consulta_intentada or online_verificado else "NO_VERIFICADA")
        etiqueta_modo = ("Consulta OJV completada" if completa else "Consulta OJV incompleta") if online_verificado else "Inventario local — OJV no verificada"

        datos_js = {
            "ultimaSincronizacion": datetime.now().strftime("%d de Julio, %Y a las %H:%M AM"),
            "tiempoEscaneoSegundos": duracion_total,
            "totalCausasAuditadas": self.causas_auditadas,
            "causasSinCambio": self.causas_sin_cambio,
            "metodoAutenticacion": "Área privada OJV comprobada" if self.sesion_valida else "No verificada",
            "modoOJV": etiqueta_modo,
            "estadoConsulta": estado_consulta,
            "consultaCompleta": completa,
            "advertencia": "La consulta no certifica ausencia de plazos." if completa else "No se ha completado la consulta de Estado Diario; pueden existir movimientos no capturados.",
            "novedades": self.novedades_detectadas
        }

        contenido_js = f"// Archivo generado automáticamente por motor_ojv_diferencial.py\n"
        contenido_js += f"// Modo activo: {etiqueta_modo}\n\n"
        contenido_js += f"export const PARTE_DIARIO_OJV = {json.dumps(datos_js, indent=2, ensure_ascii=False)};\n"

        PARTE_DIARIO_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PARTE_DIARIO_OUT, "w", encoding="utf-8") as f:
            if PARTE_DIARIO_OUT.suffix == ".json":
                json.dump(datos_js, f, indent=2, ensure_ascii=False)
            else:
                f.write(contenido_js)

        # Sincronización garantizada en el JSON de producción para la API web de LexControl
        try:
            PARTE_DIARIO_JSON.parent.mkdir(parents=True, exist_ok=True)
            tmp_json = PARTE_DIARIO_JSON.with_suffix(".tmp")
            with open(tmp_json, "w", encoding="utf-8") as f_json:
                json.dump(datos_js, f_json, indent=2, ensure_ascii=False)
            tmp_json.replace(PARTE_DIARIO_JSON)
        except OSError as e_sync:
            registrar_log(f"Aviso: no se pudo escribir JSON de producción ({e_sync})")

        registrar_log(f"🎉 Parte Diario exportado con éxito a: {PARTE_DIARIO_OUT}")

    def ejecutar_sincronizacion(self):
        registrar_log("="*75)
        registrar_log("INICIANDO WORKER DIFERENCIAL OJV - LEXCONTROL v3.2 PRO")
        registrar_log("="*75)

        self.cargar_configuracion_segura()
        if not self.cargar_causas_reales_disco():
            return

        # Si el usuario ingresó su clave en .pjud_config.json, conectamos en vivo con Chromium
        if self.modo_operacion == "LIVE_INTERNET_OJV":
            self.ejecutar_conexion_live_playwright()

        self.auditar_causas_estudio()

if __name__ == "__main__":
    motor = MotorDiferencialOJV()
    if "--login-humano" in sys.argv:
        registrar_log("="*75)
        registrar_log("INICIANDO SINCRONIZACIÓN CON VALIDACIÓN HUMANA VISIBLE (OPCIÓN A)")
        registrar_log("="*75)
        motor.cargar_configuracion_segura()
        if motor.cargar_causas_reales_disco():
            motor.validar_sesion_humana_interactiva()
            motor.auditar_causas_estudio()
    else:
        motor.ejecutar_sincronizacion()
