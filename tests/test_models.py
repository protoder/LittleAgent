import json
import threading
import time
import unittest

from littleagent import models, netio
from littleagent.errors import (ApiError, AuthError, CancelledError, NetworkError, PaymentError, RateLimitError,
                                TimeoutError_)
from littleagent.models.gigachat import GigaChatModel
from littleagent.models.proxyapi import ProxyApiModel
from tests.fakeserver import FakeServer
from tests.helpers import TmpCase

OK = {"choices": [{"message": {"content": "Привет!"}}], "usage": {"total_tokens": 42}}


class RegistryTests(unittest.TestCase):
    def test_autodiscovery(self):
        found = models.discover()
        self.assertIn("gigachat", found)
        self.assertIn("proxyapi", found)
        self.assertTrue(all(issubclass(c, models.BaseModel) for c in found.values()))

    def test_new_model_in_external_dir_needs_no_code_changes(self):
        import tempfile, pathlib, shutil
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "echo_model.py").write_text(
            "from littleagent.models.base import BaseModel, ChatResult\n"
            "class EchoModel(BaseModel):\n"
            "    provider_id='echo'; title='Эхо'\n"
            "    def chat(self, system, user, temperature, max_tokens):\n"
            "        return ChatResult(user, 1)\n", encoding="utf-8")
        found = models.discover([d])
        self.assertIn("echo", found)
        self.assertEqual(found["echo"]("", "m").chat("", "эхо", 0, 1).text, "эхо")


class ProxyApiTests(unittest.TestCase):
    def model(self, srv, name="gpt-4o-mini", **opts):
        return ProxyApiModel("KEY123456", name, options={"base_url": srv.url + "/openai/v1", **opts})

    def test_request_format_and_result(self):
        with FakeServer(lambda m, p, h, b: (200, OK)) as srv:
            r = self.model(srv).chat("Ты помощник", "Привет", 0.3, 100)
        self.assertEqual((r.text, r.tokens), ("Привет!", 42))
        method, path, headers, body = srv.requests[0]
        self.assertEqual((method, path), ("POST", "/openai/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer KEY123456")
        req = json.loads(body)
        self.assertEqual(req["model"], "gpt-4o-mini")
        self.assertEqual(req["temperature"], 0.3)
        self.assertEqual(req["max_tokens"], 100)
        self.assertEqual([m["role"] for m in req["messages"]], ["system", "user"])

    def test_default_is_unified_api_with_vendor_prefixed_models(self):
        from littleagent.models.proxyapi import PATHS
        m = ProxyApiModel("K", "")
        self.assertEqual(m.base_url(), "https://api.proxyapi.ru/v1")
        self.assertEqual(m.model, "openai/gpt-5.4-mini")
        self.assertEqual(ProxyApiModel("K", "m", options={"path": "openai"}).base_url(), PATHS["openai"])
        self.assertTrue(all("/" in x for x in ProxyApiModel.known_models))

    def test_vendor_prefixed_openai_reasoning_model_uses_max_completion_tokens(self):
        with FakeServer(lambda m, p, h, b: (200, OK)) as srv:
            self.model(srv, "openai/gpt-5.4-mini").chat("", "q", 0, 50)
        self.assertIn("max_completion_tokens", json.loads(srv.requests[0][3]))
        with FakeServer(lambda m, p, h, b: (200, OK)) as srv:
            self.model(srv, "anthropic/claude-haiku-5-5").chat("", "q", 0, 50)
        self.assertIn("max_tokens", json.loads(srv.requests[0][3]))

    def test_list_models_from_server(self):
        data = {"object": "list", "data": [{"id": "openai/b"}, {"id": "anthropic/a"}]}
        with FakeServer(lambda m, p, h, b: (200, data)) as srv:
            names = self.model(srv).list_models()
        self.assertEqual(names, ["anthropic/a", "openai/b"])
        self.assertEqual(srv.requests[0][:2], ("GET", "/openai/v1/models"))

    def test_proxyapi_detail_errors_and_budget_hint(self):
        with FakeServer(lambda m, p, h, b: (402, {"detail": "API Key budget exceeded."})) as srv:
            with self.assertRaises(PaymentError) as cm:
                self.model(srv).chat("", "q", 0, 5)
        self.assertIn("budget exceeded", str(cm.exception))
        self.assertIn("max_tokens", str(cm.exception))
        with FakeServer(lambda m, p, h, b: (502, {"detail": "upstream"})) as srv:
            with self.assertRaises(ApiError) as cm:
                self.model(srv).chat("", "q", 0, 5)
        self.assertIn("временно недоступен", str(cm.exception))

    def test_empty_system_not_sent(self):
        with FakeServer(lambda m, p, h, b: (200, OK)) as srv:
            self.model(srv).chat("  ", "Привет", 0, 10)
        self.assertEqual([m["role"] for m in json.loads(srv.requests[0][3])["messages"]], ["user"])

    def test_new_style_models_use_max_completion_tokens_and_temperature_fallback(self):
        def handler(m, p, h, b):
            req = json.loads(b)
            if "temperature" in req:
                return 400, {"error": {"message": "Unsupported value: 'temperature' does not support 0.3 with this model. Only the default (1) value is supported."}}
            return 200, OK
        with FakeServer(handler) as srv:
            r = self.model(srv, "gpt-5-mini").chat("", "q", 0.3, 50)
        self.assertEqual(r.text, "Привет!")
        first = json.loads(srv.requests[0][3])
        self.assertIn("max_completion_tokens", first)
        self.assertNotIn("max_tokens", first)
        self.assertNotIn("temperature", json.loads(srv.requests[-1][3]))

    def test_max_tokens_param_swap(self):
        def handler(m, p, h, b):
            req = json.loads(b)
            if "max_tokens" in req:
                return 400, {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."}}
            return 200, OK
        with FakeServer(handler) as srv:
            self.assertEqual(self.model(srv, "gpt-4o").chat("", "q", 0, 50).text, "Привет!")

    def test_error_messages(self):
        cases = [(401, AuthError, "Неверный"), (403, AuthError, "Неверный"), (402, PaymentError, "средств"),
                 (429, RateLimitError, "лимит"), (500, ApiError, "500")]
        for status, exc, word in cases:
            with self.subTest(status=status), FakeServer(lambda m, p, h, b, s=status: (s, {"error": {"message": "x"}})) as srv:
                with self.assertRaises(exc) as cm:
                    self.model(srv).chat("", "q", 0, 5)
                self.assertIn(word.lower(), str(cm.exception).lower())

    def test_no_network(self):
        m = ProxyApiModel("K", "m", options={"base_url": "http://127.0.0.1:9/v1", "timeout": 3})
        with self.assertRaises(NetworkError):
            m.chat("", "q", 0, 5)

    def test_timeout(self):
        def slow(m, p, h, b):
            time.sleep(1.5)
            return 200, OK
        with FakeServer(slow) as srv:
            with self.assertRaises(TimeoutError_):
                self.model(srv, timeout=0.3).chat("", "q", 0, 5)

    def test_cancel_before_request(self):
        ev = threading.Event()
        ev.set()
        m = ProxyApiModel("K", "m", options={"base_url": "http://127.0.0.1:9/v1"}, cancel=ev)
        with self.assertRaises(CancelledError):
            m.chat("", "q", 0, 5)

    def test_bad_response_shape(self):
        with FakeServer(lambda m, p, h, b: (200, {"oops": 1})) as srv:
            with self.assertRaises(ApiError):
                self.model(srv).chat("", "q", 0, 5)


class GigaChatTests(TmpCase):
    def make(self, srv, **opts):
        o = {"oauth_url": srv.url + "/api/v2/oauth", "base_url": srv.url + "/v1", "legacy_base_url": None,
             "verify": "off"}
        o.update(opts)
        return GigaChatModel("AUTHKEY==", "GigaChat", options=o)

    def handler(self, expires_ms=None, state=None):
        state = state if state is not None else {"tokens": 0}

        def h(method, path, headers, body):
            if path.endswith("/oauth"):
                state["tokens"] += 1
                exp = expires_ms if expires_ms is not None else int((time.time() + 1800) * 1000)
                return 200, {"access_token": f"tok{state['tokens']}", "expires_at": exp}
            if headers.get("Authorization") != f"Bearer tok{state['tokens']}":
                return 401, {"message": "expired"}
            return 200, OK
        return h

    def test_oauth_request_and_chat(self):
        with FakeServer(self.handler()) as srv:
            r = self.make(srv).chat("Система", "Привет", 0, 77)
        self.assertEqual((r.text, r.tokens), ("Привет!", 42))
        oauth = srv.requests[0]
        self.assertEqual(oauth[0], "POST")
        self.assertEqual(oauth[2]["Authorization"], "Basic AUTHKEY==")
        self.assertEqual(oauth[3], b"scope=GIGACHAT_API_PERS")
        hdr = {k.lower(): v for k, v in oauth[2].items()}  # urllib меняет регистр имён заголовков
        self.assertEqual(len(hdr["rquid"]), 36)
        chat = srv.requests[1]
        self.assertEqual(chat[1], "/v1/chat/completions")
        self.assertEqual(json.loads(chat[3])["max_tokens"], 77)

    def test_token_is_cached_and_millisecond_expiry_understood(self):
        state = {"tokens": 0}
        with FakeServer(self.handler(state=state)) as srv:
            m = self.make(srv)
            for _ in range(3):
                m.chat("", "q", 0, 5)
        self.assertEqual(state["tokens"], 1)

    def test_expired_token_refreshed_automatically(self):
        state = {"tokens": 0}
        with FakeServer(self.handler(expires_ms=int((time.time() + 10) * 1000), state=state)) as srv:  # <60 с запаса
            m = self.make(srv)
            m.chat("", "q", 0, 5)
            m.chat("", "q", 0, 5)
        self.assertEqual(state["tokens"], 2)

    def test_401_on_chat_triggers_one_refresh(self):
        state = {"tokens": 0, "reject_first": True}

        def h(method, path, headers, body):
            if path.endswith("/oauth"):
                state["tokens"] += 1
                return 200, {"access_token": f"t{state['tokens']}", "expires_at": int((time.time() + 1800) * 1000)}
            if state["reject_first"]:
                state["reject_first"] = False
                return 401, {"message": "token revoked"}
            return 200, OK
        with FakeServer(h) as srv:
            self.assertEqual(self.make(srv).chat("", "q", 0, 5).text, "Привет!")
        self.assertEqual(state["tokens"], 2)

    def test_bad_auth_key_message(self):
        with FakeServer(lambda m, p, h, b: (401, {"message": "Unauthorized"})) as srv:
            with self.assertRaises(AuthError) as cm:
                self.make(srv).chat("", "q", 0, 5)
        self.assertIn("ключ", str(cm.exception).lower())

    def test_fallback_to_legacy_base_when_primary_unreachable(self):
        with FakeServer(self.handler()) as srv:
            m = self.make(srv, base_url="http://127.0.0.1:9/v1", legacy_base_url=srv.url + "/v1", timeout=3)
            self.assertEqual(m.chat("", "q", 0, 5).text, "Привет!")

    def test_threadsafe_token_fetch(self):
        state = {"tokens": 0}
        with FakeServer(self.handler(state=state)) as srv:
            m = self.make(srv)
            ts = [threading.Thread(target=lambda: m.chat("", "q", 0, 5)) for _ in range(6)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        self.assertEqual(state["tokens"], 1)


class TlsTests(TmpCase):
    def test_der_and_pem_certificates_load(self):
        try:
            import datetime
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.x509.oid import NameOID
        except ImportError:
            self.skipTest("нет cryptography")
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=30))
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .sign(key, hashes.SHA256()))
        pem, der = self.tmp / "ca.pem", self.tmp / "ca.cer"
        pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        der.write_bytes(cert.public_bytes(serialization.Encoding.DER))
        base = len(netio.build_ssl_context(True).get_ca_certs())
        self.assertEqual(len(netio.build_ssl_context(True, [pem]).get_ca_certs()), base + 1)
        self.assertEqual(len(netio.build_ssl_context(True, [der]).get_ca_certs()), base + 1)
        self.assertEqual(netio.find_ca_files(self.tmp), [der, pem])

    def test_verify_off_context(self):
        import ssl
        ctx = netio.build_ssl_context(False)
        self.assertEqual(ctx.verify_mode, ssl.CERT_NONE)


if __name__ == "__main__":
    unittest.main()
