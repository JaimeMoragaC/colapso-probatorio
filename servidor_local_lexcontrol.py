#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LexControl - Servidor Lanzador Forense y Gestor de Archivos Locales
===================================================================
Servidor HTTP ligero en Python (Puerto 8888) que permite a la aplicación web
React abrir archivos directamente en el escritorio Linux (mediante xdg-open)
o servirlos para su visualización en pestañas del navegador.
"""

import os
import sys
import json
import urllib.parse
import mimetypes
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

PUERTO = 8888
HOST = "localhost"
DOCUMENT_ROOT = Path("/media/jaime/c11cad3b-6d38-462a-9c2e-49c33f1f6c18/Casos2023").resolve()
DOCUMENT_ROOT_FALLBACK = Path("/home/jaime/Descargas/Casos2023-Consolidados").resolve()

_LOCK_PROCESOS = threading.Lock()
_PROCESO_OJV_ACTUAL = None
_ULTIMAS_APERTURAS = {}

def _validar_ruta_segura(ruta_str):
    try:
        ruta_validada = Path(ruta_str).expanduser().resolve()
        raices = [DOCUMENT_ROOT]
        if DOCUMENT_ROOT_FALLBACK.exists() and DOCUMENT_ROOT_FALLBACK != DOCUMENT_ROOT:
            raices.append(DOCUMENT_ROOT_FALLBACK)
        for r in raices:
            try:
                ruta_validada.relative_to(r)
                return ruta_validada
            except (ValueError, OSError):
                continue
        return None
    except (OSError, ValueError):
        return None

class LexControlFileHandler(BaseHTTPRequestHandler):
    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        query_params = urllib.parse.parse_qs(parsed_url.query)

        # ENDPOINT 1: /abrir?ruta=/path/al/archivo.pdf (Abre en escritorio Linux nativo)
        if parsed_url.path == "/abrir":
            ruta = query_params.get("ruta", [""])[0]
            ruta_validada = _validar_ruta_segura(ruta)
            if ruta_validada is None or not ruta_validada.is_file():
                self.send_response(404)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Archivo no encontrado en disco"}).encode("utf-8"))
                return
            
            ahora = time.time()
            with _LOCK_PROCESOS:
                ultimo = _ULTIMAS_APERTURAS.get(str(ruta_validada), 0)
                if ahora - ultimo < 1.0:
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"status": "ok", "message": "Apertura en curso (debounce activado)"}')
                    return
                _ULTIMAS_APERTURAS[str(ruta_validada)] = ahora

            try:
                # Ejecutar orden nativa de apertura en Linux (xdg-open)
                subprocess.Popen(["xdg-open", str(ruta_validada)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "ok", "message": "Abierto en escritorio Linux"}')
                print(f"🖥️ [DESCRITORIO LINUX] Abierto nativo: {ruta_validada}")
            except Exception as e:
                self.send_response(500)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))

        # ENDPOINT 2: /ver?ruta=/path/al/archivo.pdf (Sirve bytes para ver en pestaña web)
        elif parsed_url.path == "/ver":
            ruta = query_params.get("ruta", [""])[0]
            ruta_validada = _validar_ruta_segura(ruta)
            if ruta_validada is None or not ruta_validada.is_file():
                self.send_response(404)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Archivo judicial no encontrado en disco"}).encode("utf-8"))
                return
            respuesta_iniciada = False
            try:
                import stat
                with ruta_validada.open("rb") as archivo:
                    metadata = os.fstat(archivo.fileno())
                    if not stat.S_ISREG(metadata.st_mode):
                        raise OSError("La ruta no es un archivo regular")
                    mime_type = mimetypes.guess_type(str(ruta_validada))[0] or "application/octet-stream"
                    nombre_codificado = urllib.parse.quote(ruta_validada.name, safe="")
                    respuesta_iniciada = True
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", mime_type)
                    self.send_header("Content-Length", str(metadata.st_size))
                    self.send_header("Content-Disposition", f"inline; filename*=UTF-8''{nombre_codificado}")
                    self.end_headers()
                    restantes = metadata.st_size
                    while restantes:
                        chunk = archivo.read(min(64 * 1024, restantes))
                        if not chunk:
                            raise OSError("Archivo truncado durante la transmisión")
                        self.wfile.write(chunk)
                        restantes -= len(chunk)
                print(f"🌐 [NAVEGADOR WEB] Servido en pestaña: {ruta_validada.name}")
            except Exception as e:
                if respuesta_iniciada:
                    self.close_connection = True
                    print(f"Transmisión interrumpida: {e}")
                    return
                cuerpo = json.dumps({"error": f"Error sirviendo archivo: {e}"}).encode("utf-8")
                self.send_response(500)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)

        # ENDPOINT 3: /sincronizar_ojv (Forzar ejecución del Motor OJV con ventana visible en tu escritorio)
        elif parsed_url.path == "/sincronizar_ojv":
            try:
                with _LOCK_PROCESOS:
                    global _PROCESO_OJV_ACTUAL
                    if _PROCESO_OJV_ACTUAL is not None and _PROCESO_OJV_ACTUAL.poll() is None:
                        self.send_response(409)
                        self._send_cors_headers()
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(b'{"status": "ocupado", "error": "Ya existe una sesion de sincronizacion OJV en ejecucion."}')
                        return
                    print("⚡ [SINCRONIZACIÓN VISIBLE OJV] Abriendo ventana de tu navegador en el escritorio para login y control seguro...")
                    _PROCESO_OJV_ACTUAL = subprocess.Popen(["python3", "/home/jaime/Descargas/colapso-probatorio/motor_ojv_diferencial.py", "--login-humano"])
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "ok", "message": "Ventana judicial abierta en tu escritorio. Ingresa tranquilamente con tu clave."}')
            except Exception as e:
                self.send_response(500)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(f'{{"error": "{str(e)}"}}'.encode('utf-8'))

        # ENDPOINT 4: /login_humano (Abrir ventana visible para Opción A)
        elif parsed_url.path == "/login_humano":
            try:
                with _LOCK_PROCESOS:
                    if _PROCESO_OJV_ACTUAL is not None and _PROCESO_OJV_ACTUAL.poll() is None:
                        self.send_response(409)
                        self._send_cors_headers()
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(b'{"status": "ocupado", "error": "Ya existe una sesion de Chromium en ejecucion."}')
                        return
                    print("🔑 [OPCIÓN A] Abriendo Chromium visible para login y resolución de CAPTCHA...")
                    _PROCESO_OJV_ACTUAL = subprocess.Popen(["python3", "/home/jaime/Descargas/colapso-probatorio/motor_ojv_diferencial.py", "--login-humano"])
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "ok", "message": "Ventana interactiva abierta en el escritorio Linux"}')
            except Exception as e:
                self.send_response(500)
                self._send_cors_headers()
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(f'{{"error": "{str(e)}"}}'.encode('utf-8'))

        # ENDPOINT 5: /status (Verificación de salud del puente)
        elif parsed_url.path == "/status" or parsed_url.path == "/":
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "activo", "motor": "LexControl File Launcher v2.3 (Multihilo Concurrente)", "puerto": 8888}')

        else:
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()

    def log_message(self, format, *args):
        # Silenciar logs ruidosos para no saturar terminal
        pass

def iniciar_servidor():
    print("="*75)
    print(f"⚡ SERVIDOR LANZADOR FORENSE LEXCONTROL INICIADO EN http://{HOST}:{PUERTO}")
    print("👉 Listo para servir expedientes concurrentemente sin bloqueos.")
    print("="*75)
    servidor = ThreadingHTTPServer((HOST, PUERTO), LexControlFileHandler)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\n🛑 Servidor lanzador detenido por el usuario.")
        servidor.server_close()

if __name__ == "__main__":
    iniciar_servidor()
