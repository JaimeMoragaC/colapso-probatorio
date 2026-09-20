# Regresiones locales: sin portal, credenciales ni expedientes reales.
import ast
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import auto_organizar_expedientes as organizer
import motor_ojv_diferencial as motor
import servidor_local_lexcontrol as server
class OrganizerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.dest = self.root / 'archive'
        patcher = patch.object(organizer, 'DISCO_CASOS_RAIZ', self.dest)
        patcher.start()
        self.addCleanup(patcher.stop)

    def document(self, name, content=b'document'):
        path = self.source / name
        path.write_bytes(content)
        return path
    def test_collision_and_idempotence(self):
        source = self.document('moraga.doc', b'new')
        dest = self.document('existing.doc', b'old')
        actual, copied = organizer.copiar_sin_sobrescribir(source, dest)
        self.assertTrue(copied)
        self.assertNotEqual(actual, dest)
        self.assertEqual(dest.read_bytes(), b'old')
        self.assertEqual(actual.read_bytes(), b'new')
        self.assertEqual(organizer.copiar_sin_sobrescribir(source, dest), (actual, False))

    def test_copy_failure_does_not_poison_hashes(self):
        source = self.document('moraga.doc')
        hashes = set()
        with patch.object(organizer.shutil, 'copy2', side_effect=OSError('full')):
            result = organizer.procesar_documento(source, hashes)
        self.assertEqual(result['estado'], 'error')
        self.assertFalse(hashes)
        self.assertEqual(list(self.dest.rglob('*.doc')), [])
        result = organizer.procesar_documento(source, hashes)
        self.assertEqual(result['estado'], 'copiado')
        self.assertTrue(result['sin_causa'])
        self.assertTrue(hashes)
        self.assertEqual(organizer.procesar_documento(source, hashes)['estado'], 'duplicado')

    def test_hash_failure_and_omission(self):
        source = self.document('unrelated.doc')
        hashes = set()
        self.assertEqual(organizer.procesar_documento(source, hashes)['estado'], 'omitido')
        self.assertFalse(hashes)
        with patch.object(organizer, 'calcular_hash_sha256', side_effect=OSError('denied')):
            result = organizer.procesar_documento(source, hashes)
        self.assertEqual(result['estado'], 'error')
        self.assertIn('hash', result['error'])
        self.assertFalse(hashes)

    def test_classification_and_summary(self):
        source = self.document('demanda_medina.doc')
        cliente, causa = organizer.identificar_cliente_y_causa(source.name)
        destino, general = organizer.determinar_destino(source, cliente, causa)
        self.assertEqual(destino.name, '01_Demandas_y_Contestaciones')
        self.assertFalse(general)
        with patch.object(organizer, 'CARPETAS_ASPIRAR', [self.source]):
            with contextlib.redirect_stdout(io.StringIO()):
                summary = organizer.clasificar_y_consolidar()
        self.assertEqual(summary, dict(copiado=1, duplicado=0, omitido=0, error=0))

class MotorTests(unittest.TestCase):
    def setUp(self):
        self.obj = motor.MotorDiferencialOJV()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / 'parte.js'
        for name, value in [('PARTE_DIARIO_OUT', self.output), ('registrar_log', lambda _: None)]:
            patcher = patch.object(motor, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def page(self):
        page = Mock()
        page.url = 'https://oficinajudicialvirtual.pjud.cl/'
        page.locator.return_value.inner_text.return_value = 'Mi Estado Diario Cerrar Sesión'
        page.locator.return_value.count.return_value = 0
        page.get_by_text.return_value.or_.return_value.all.return_value = [Mock(is_visible=lambda: True)]
        return page
    def test_authentication_fail_closed(self):
        page = self.page()
        self.assertTrue(self.obj._portal_autenticado(page))
        page.locator.return_value.count.return_value = 1
        self.assertFalse(self.obj._portal_autenticado(page))
        page.locator.return_value.count.return_value = 0
        page.locator.return_value.inner_text.return_value = 'captcha'
        self.assertFalse(self.obj._portal_autenticado(page))
        page = self.page()
        page.get_by_text.return_value.or_.return_value.all.return_value = []
        self.assertFalse(self.obj._portal_autenticado(page))
        page = self.page()
        page.url = 'https://pjud.cl.evil.example/'
        self.assertFalse(self.obj._portal_autenticado(page))

    def test_reset(self):
        self.obj.sesion_valida = True
        self.obj.causas_online_capturadas = ['old']
        self.obj.consulta_estado_diario_completa = True
        self.obj._reiniciar_intento_online()
        self.assertFalse(self.obj.sesion_valida)
        self.assertFalse(self.obj.causas_online_capturadas)
        self.assertFalse(self.obj.consulta_estado_diario_completa)

    def test_failed_login_never_saves_cookies(self):
        for method in ['validar_sesion_humana_interactiva', 'ejecutar_conexion_live_playwright']:
            with self.subTest(method=method):
                page = self.page()
                page.is_closed.return_value = False
                page.locator.return_value.all.return_value = []
                context = Mock()
                context.pages = [page]
                playwright = Mock()
                playwright.chromium.launch_persistent_context.return_value = context
                manager = Mock()
                manager.__enter__ = Mock(return_value=playwright)
                manager.__exit__ = Mock(return_value=False)
                cookies = Path(self.temp.name) / 'cookies.json'
                cookies.write_text('old cookies')
                with patch.object(motor, 'sync_playwright', return_value=manager, create=True), \
                     patch.object(motor, 'ARCHIVO_COOKIES', cookies), \
                     patch.object(motor.os, 'makedirs'), \
                     patch.object(motor.time, 'sleep'), \
                     patch.object(self.obj, '_portal_autenticado', return_value=False), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.obj.sesion_valida = True
                    self.assertFalse(getattr(self.obj, method)())
                self.assertFalse(self.obj.sesion_valida)
                self.assertEqual(cookies.read_text(), 'old cookies')
                context.cookies.assert_not_called()
                context.close.assert_called_once()

    def report(self):
        text = self.output.read_text()
        return json.loads(text.split('export const PARTE_DIARIO_OJV = ', 1)[1].rstrip(';\n'))

    def test_empty_not_equivalent_to_failed(self):
        self.obj.consulta_intentada = True
        with patch.object(self.obj, '_sesion_online_verificada', return_value=True):
            self.obj.auditar_causas_estudio()
            data = self.report()
            self.assertEqual(data['estadoConsulta'], 'INCOMPLETA')
            self.assertFalse(data['novedades'])
            self.assertFalse(data['consultaCompleta'])
            self.obj.consulta_estado_diario_completa = True
            self.obj.auditar_causas_estudio()
            self.assertEqual(self.report()['estadoConsulta'], 'VACIA_CONFIRMADA')

    def test_local_inventory(self):
        files = [dict(name='sentencia.pdf', path='/b'), dict(name='resolucion.pdf', path='/a')]
        self.obj.datos_reales_estudio = [dict(nombre='Cliente', causas=[dict(rol='C-1', archivos=files)])]
        self.obj.auditar_causas_estudio()
        first = list(self.obj.novedades_detectadas)
        self.assertEqual(len(first), 2)
        self.assertEqual(first[0]['pathFisico'], '/a')
        for doc in first:
            for key in ['fecha', 'plazoHoras', 'urgencia']:
                self.assertIsNone(doc[key])
            self.assertFalse(doc['verificadoOJV'])
        self.obj.auditar_causas_estudio()
        self.assertEqual(first, self.obj.novedades_detectadas)

class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.file = self.root / 'doc.pdf'
        self.file.write_bytes(b'x' * 150000)
        patcher = patch.object(server, 'DOCUMENT_ROOT', self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.handler = object.__new__(server.LexControlFileHandler)
        self.handler.path = '/ver?ruta=' + str(self.file)
        for name in ['send_response', 'send_header', 'end_headers', 'wfile']:
            setattr(self.handler, name, Mock())

    def test_stream_chunks(self):
        self.handler.do_GET()
        self.handler.send_response.assert_called_once_with(200)
        chunks = [c.args[0] for c in self.handler.wfile.write.call_args_list]
        self.assertEqual(b''.join(chunks), self.file.read_bytes())
        self.assertTrue(all(len(c) <= 65536 for c in chunks))

    def test_disconnect_never_sends_second_response(self):
        self.handler.wfile.write.side_effect = BrokenPipeError()
        self.handler.do_GET()
        self.handler.send_response.assert_called_once_with(200)
        self.assertTrue(self.handler.close_connection)

    def test_open_error_is_json(self):
        with patch.object(Path, 'open', side_effect=PermissionError('bad "name"')):
            self.handler.do_GET()
        self.handler.send_response.assert_called_once_with(500)
        body = self.handler.wfile.write.call_args.args[0]
        self.assertIn('bad "name"', json.loads(body)['error'])

    def test_reject_directory_and_escape(self):
        for path in [str(self.root), str(self.root / '..' / 'elsewhere')]:
            self.handler.send_response.reset_mock()
            self.handler.path = '/ver?ruta=' + path
            self.handler.do_GET()
            self.handler.send_response.assert_called_once_with(404)

class CatalogTests(unittest.TestCase):
    def test_general_category(self):
        fake = Mock()
        spec = importlib.util.spec_from_file_location('audit_catalog', ROOT / 'generar_db_disco_real.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'catalogos': fake}):
            spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            causa = root / 'cliente' / 'causa'
            cat = causa / '01_Prueba'
            cat.mkdir(parents=True)
            (cat / 'prueba.pdf').write_bytes(b'x')
            (causa / 'suelto.pdf').write_bytes(b'y')
            module.DISCO_CASOS_RAIZ = root
            module.escanear_disco_a_json()
            data = fake.guardar.call_args.args[1]
            cats = data['clientes'][0]['causas'][0]['categorias']
            self.assertEqual(len(cats[0]['archivos']), 1)
            general = next(c for c in cats if c['nombre'] == '00_General_Expediente')
            self.assertEqual(general['archivos'][0]['name'], 'suelto.pdf')

class SyntaxTests(unittest.TestCase):
    def test_modules_compile_and_python_api(self):
        for name in ['motor_ojv_diferencial', 'servidor_local_lexcontrol', 'extraer_causas_reales_ojv', 'generar_db_disco_real', 'auto_organizar_expedientes']:
            source = (ROOT / (name + '.py')).read_text()
            compile(source, name, 'exec')
        tree = ast.parse((ROOT / 'extraer_causas_reales_ojv.py').read_text())
        attrs = [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
        self.assertNotIn('innerText', attrs)
        self.assertEqual(attrs.count('inner_text'), 2)

if __name__ == '__main__':
    unittest.main()
