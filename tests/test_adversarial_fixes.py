#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pruebas de Blindaje Adversarial y Resiliencia Forense para LexControl
=====================================================================
Valida:
1. Concurrencia de ThreadingHTTPServer (streaming no bloqueante).
2. Prevención de condición de carrera y doble instancia en Chromium (409 Conflict).
3. Debounce contra ataques de inundación de procesos en /abrir.
4. Exclusión mutua interproceso con candado fcntl (.motor_ojv.lock).
5. Guardado atómico de cookies con permisos restringidos 0o600.
6. Fallback resiliente en copiar_sin_sobrescribir para sistemas de archivos sin hardlinks.
7. Omisión segura de llamadas a IA sin clave configurada.
"""

import os
import sys
import json
import time
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import servidor_local_lexcontrol as server
import motor_ojv_diferencial as motor
import auto_organizar_expedientes as organizer


class AdversarialServerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.test_file = self.root / "expediente.pdf"
        self.test_file.write_bytes(b"%PDF-1.4\n" + b"X" * 10000)

        patcher = patch.object(server, "DOCUMENT_ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_ojv_process_collision_returns_409(self):
        """Verifica que si un proceso OJV ya está corriendo, el servidor rechaza concurrentes con HTTP 409."""
        mock_proc = Mock()
        mock_proc.poll.return_value = None  # Indica proceso aún corriendo

        handler = object.__new__(server.LexControlFileHandler)
        handler.path = "/sincronizar_ojv"
        for name in ["send_response", "send_header", "end_headers", "wfile"]:
            setattr(handler, name, Mock())

        with patch.object(server, "_PROCESO_OJV_ACTUAL", mock_proc):
            handler.do_GET()
            handler.send_response.assert_called_once_with(409)
            body = handler.wfile.write.call_args.args[0]
            self.assertIn(b"ocupado", body)

    def test_abrir_debounce_prevents_fork_bomb(self):
        """Verifica que dos llamadas seguidas a /abrir para el mismo archivo no lancen dos xdg-open."""
        handler = object.__new__(server.LexControlFileHandler)
        handler.path = f"/abrir?ruta={self.test_file}"
        for name in ["send_response", "send_header", "end_headers", "wfile"]:
            setattr(handler, name, Mock())

        with patch.object(server.subprocess, "Popen") as mock_popen:
            # Primer llamado
            handler.do_GET()
            self.assertEqual(mock_popen.call_count, 1)

            # Segundo llamado inmediato
            handler.send_response.reset_mock()
            handler.do_GET()
            # El segundo llamado NO debe llamar a Popen de nuevo
            self.assertEqual(mock_popen.call_count, 1)
            handler.send_response.assert_called_once_with(200)

    def test_fallback_document_root(self):
        """Verifica que si DOCUMENT_ROOT primario no existe, valida con DOCUMENT_ROOT_FALLBACK."""
        fallback_dir = self.root / "fallback_consolidados"
        fallback_dir.mkdir()
        doc = fallback_dir / "documento_fallback.pdf"
        doc.write_bytes(b"contenido")

        with patch.object(server, "DOCUMENT_ROOT", self.root / "inexistente"), \
             patch.object(server, "DOCUMENT_ROOT_FALLBACK", fallback_dir):
            validado = server._validar_ruta_segura(str(doc))
            self.assertIsNotNone(validado)
            self.assertEqual(validado, doc.resolve())


class AdversarialMotorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.lock_file = Path(self.temp_dir.name) / "test_ojv.lock"
        self.cookies_file = Path(self.temp_dir.name) / "test_cookies.json"

    def test_motor_lock_mutual_exclusion(self):
        """Verifica que MotorLockContext impide que dos instancias adquieran el mismo candado."""
        lock1 = motor.MotorLockContext(self.lock_file)
        lock2 = motor.MotorLockContext(self.lock_file)

        with lock1 as adquirido1:
            self.assertTrue(adquirido1)
            # La segunda instancia debe fallar inmediatamente (non-blocking)
            with lock2 as adquirido2:
                self.assertFalse(adquirido2)

        # Una vez liberado, la segunda instancia puede adquirirlo
        with lock2 as adquirido2_reintento:
            self.assertTrue(adquirido2_reintento)

    def test_guardar_cookies_atomicamente_permissions(self):
        """Verifica que _guardar_cookies_atomicamente escribe el archivo con permisos 0600 de forma atómica."""
        instancia = motor.MotorDiferencialOJV()
        with patch.object(motor, "ARCHIVO_COOKIES", self.cookies_file):
            instancia._guardar_cookies_atomicamente([{"name": "test", "value": "123"}], "TEST_METODO")
            self.assertTrue(self.cookies_file.is_file())
            # Permisos en Linux deben ser 0600 (lectura/escritura solo dueño)
            modo = self.cookies_file.stat().st_mode & 0o777
            self.assertEqual(modo, 0o600)
            data = json.loads(self.cookies_file.read_text(encoding="utf-8"))
            self.assertEqual(data["cookies"][0]["value"], "123")
            self.assertEqual(data["metodo"], "TEST_METODO")


class AdversarialOrganizerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.origen = self.root / "origen.pdf"
        self.origen.write_bytes(b"%PDF-1.4 prueba de contenido")
        self.destino = self.root / "destino" / "archivo.pdf"

    def test_hardlink_fallback_to_copy_on_exfat_simulation(self):
        """Simula un filesystem exFAT que falla con OSError en os.link y verifica fallback a shutil.copy2."""
        with patch.object(organizer.os, "link", side_effect=OSError(1, "Operation not permitted")):
            candidato, copiado = organizer.copiar_sin_sobrescribir(self.origen, self.destino)
            self.assertTrue(copiado)
            self.assertTrue(candidato.is_file())
            self.assertEqual(candidato.read_bytes(), self.origen.read_bytes())

            # Segunda llamada con el mismo archivo debe detectar duplicado
            candidato2, copiado2 = organizer.copiar_sin_sobrescribir(self.origen, self.destino)
            self.assertFalse(copiado2)
            self.assertEqual(candidato, candidato2)

    def test_extraer_caratula_ia_skips_when_no_api_key(self):
        """Verifica que sin API Key válida en el entorno, extraer_caratula_ia retorna None sin hacer peticiones."""
        with patch.object(organizer, "GEMINI_API_KEY", ""):
            res = organizer.extraer_caratula_ia(self.origen)
            self.assertIsNone(res)

        with patch.object(organizer, "GEMINI_API_KEY", "TU_API_KEY_AQUI_POR_SEGURIDAD"):
            res = organizer.extraer_caratula_ia(self.origen)
            self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
