import json
import threading
import time
import unittest

from littleagent import series
from littleagent.errors import (ApiError, AuthError, CancelledError, NetworkError, PaymentError, RateLimitError,
                                TimeoutError_)
from littleagent.models._stream import iter_sse
from littleagent.models.base import BaseModel, ChatResult, is_retryable
from littleagent.models.gigachat import GigaChatModel
from littleagent.models.proxyapi import ProxyApiModel
from tests.fakeserver import FakeServer, StreamBody

OK = {"choices": [{"message": {"content": "Привет!"}}], "usage": {"total_tokens": 42}}
SSE = {"Content-Type": "text/event-stream"}


def ev(text=None, usage=None, **extra):
    d = dict(extra)
    if text is not None:
        d["choices"] = [{"delta": {"content": text}}]
    if usage is not None:
        d["usage"] = {"total_tokens": usage}
    return b"data: " + json.dumps(d, ensure_ascii=False).encode() + b"\n\n"


DONE = b"data: [DONE]\n\n"


def sse_ok(*pieces, usage=12):
    def gen():
        yield b": keep-alive\n\n"
        for p in pieces:
            yield ev(p)
        if usage:
            yield ev(usage=usage)
        yield DONE
    return StreamBody(gen)


class SseParserTests(unittest.TestCase):
    def test_only_data_lines(self):
        lines = [b": comment", b"", b"event: message", b"data: {\"a\":1}", b"data:[DONE]"]
        self.assertEqual(list(iter_sse(lines)), ['{"a":1}', "[DONE]"])


class ProxyStreamTests(unittest.TestCase):
    def model(self, srv, **opts):
        return ProxyApiModel("KEY123456", "openai/gpt-4o", options={"base_url": srv.url + "/v1", "retry_jitter": 0, **opts})

    def test_chunks_in_order_tokens_and_request_format(self):
        with FakeServer(lambda m, p, h, b: (200, sse_ok("При", "вет", "!"), SSE)) as srv:
            got = []
            r = self.model(srv).chat_stream("Система", "Привет", 0.2, 50, got.append)
        self.assertEqual(got, ["При", "вет", "!"])
        self.assertEqual((r.text, r.tokens), ("Привет!", 12))
        req = json.loads(srv.requests[0][3])
        self.assertTrue(req["stream"])
        self.assertEqual(req["stream_options"], {"include_usage": True})
        self.assertEqual({k.lower(): v for k, v in srv.requests[0][2].items()}["accept"], "text/event-stream")

    def test_pieces_really_arrive_before_the_answer_is_finished(self):
        proceed = threading.Event()

        def gen():
            yield ev("первый ")
            proceed.wait(5)  # сервер ждёт, пока клиент ПОКАЖЕТ первый кусок; при буферизации тут было бы зависание
            yield ev("второй")
            yield DONE

        times = []
        with FakeServer(lambda m, p, h, b: (200, StreamBody(gen), SSE)) as srv:
            t0 = time.monotonic()

            def on_chunk(p):
                times.append((p, time.monotonic() - t0))
                proceed.set()
            r = self.model(srv).chat_stream("", "q", 0, 10, on_chunk)
        self.assertEqual(r.text, "первый второй")
        self.assertLess(times[-1][1], 3.0)

    def test_cancel_aborts_blocked_read_quickly(self):
        release = threading.Event()
        cancel = threading.Event()

        def gen():
            yield ev("начало")
            release.wait(15)  # сервер «зависает» посреди ответа
            yield DONE

        try:
            with FakeServer(lambda m, p, h, b: (200, StreamBody(gen), SSE)) as srv:
                m = self.model(srv)
                m.cancel = cancel
                t0 = time.monotonic()
                with self.assertRaises(CancelledError):
                    m.chat_stream("", "q", 0, 10, lambda p: cancel.set())
                self.assertLess(time.monotonic() - t0, 3.0)
        finally:
            release.set()

    def test_stream_options_rejected_then_dropped(self):
        def handler(m, p, h, b):
            if "stream_options" in json.loads(b):
                return 400, {"error": {"message": "Unknown parameter: 'stream_options'."}}
            return 200, sse_ok("ok", usage=None), SSE
        with FakeServer(handler) as srv:
            r = self.model(srv).chat_stream("", "q", 0, 10, lambda p: None)
        self.assertEqual((r.text, r.tokens), ("ok", None))
        self.assertEqual(len(srv.requests), 2)

    def test_server_ignores_stream_and_returns_plain_json(self):
        with FakeServer(lambda m, p, h, b: (200, OK)) as srv:
            got = []
            r = self.model(srv).chat_stream("", "q", 0, 10, got.append)
        self.assertEqual((got, r.text, r.tokens), (["Привет!"], "Привет!", 42))

    def test_error_event_in_the_middle_keeps_partial_text(self):
        def gen():
            yield ev("Hel")
            yield ev(error={"message": "upstream exploded"})
        with FakeServer(lambda m, p, h, b: (200, StreamBody(gen), SSE)) as srv:
            got = []
            with self.assertRaises(ApiError) as cm:
                self.model(srv).chat_stream("", "q", 0, 10, got.append)
        self.assertIn("upstream exploded", str(cm.exception))
        self.assertEqual(got, ["Hel"])

    def test_http_errors_on_open_are_mapped(self):
        for status, exc in ((401, AuthError), (402, PaymentError), (429, RateLimitError)):
            with self.subTest(status=status), FakeServer(lambda m, p, h, b, s=status: (s, {"detail": "x"})) as srv:
                with self.assertRaises(exc):
                    self.model(srv, retries=0).chat_stream("", "q", 0, 10, lambda p: None)

    def test_new_style_params_also_in_stream_mode(self):
        with FakeServer(lambda m, p, h, b: (200, sse_ok("x"), SSE)) as srv:
            ProxyApiModel("K", "openai/gpt-5.4-mini", options={"base_url": srv.url + "/v1"}).chat_stream("", "q", 0, 33, lambda p: None)
        self.assertEqual(json.loads(srv.requests[0][3])["max_completion_tokens"], 33)

    def test_base_default_gives_whole_answer_as_one_chunk(self):
        class Plain(BaseModel):
            provider_id = "plain"

            def chat(self, system, user, temperature, max_tokens):
                return ChatResult("целиком", 3)
        got = []
        r = Plain("", "m").chat_stream("", "q", 0, 1, got.append)
        self.assertEqual((got, r.tokens, Plain.supports_streaming), (["целиком"], 3, False))
        self.assertTrue(ProxyApiModel.supports_streaming and GigaChatModel.supports_streaming)


class GigaStreamTests(unittest.TestCase):
    def test_oauth_then_stream_with_token_refresh_on_401(self):
        state = {"tokens": 0, "reject": True}

        def handler(method, path, headers, body):
            if path.endswith("/oauth"):
                state["tokens"] += 1
                return 200, {"access_token": f"t{state['tokens']}", "expires_at": int((time.time() + 1800) * 1000)}
            if state["reject"]:
                state["reject"] = False
                return 401, {"message": "revoked"}
            assert json.loads(body)["stream"] is True
            return 200, sse_ok("Гига", "Чат", usage=9), SSE
        with FakeServer(handler) as srv:
            m = GigaChatModel("AUTH==", "GigaChat", options={"oauth_url": srv.url + "/api/v2/oauth", "base_url": srv.url + "/v1",
                                                              "legacy_base_url": None, "verify": "off"})
            got = []
            r = m.chat_stream("", "q", 0, 10, got.append)
        self.assertEqual((got, r.text, r.tokens), (["Гига", "Чат"], "ГигаЧат", 9))
        self.assertEqual(state["tokens"], 2)


# ---------------------------------------------------------------------------------------- автоповторы
class RetryTests(unittest.TestCase):
    def model(self, srv, **opts):
        m = ProxyApiModel("KEY123456", "openai/gpt-4o", options={"base_url": srv.url + "/v1", "retry_jitter": 0, **opts})
        m.delays = []
        m._sleep = m.delays.append  # не ждём по-настоящему
        return m

    def seq_server(self, *responses):
        it = iter(responses)

        def h(method, path, headers, body):
            r = next(it, responses[-1])
            return r if len(r) == 3 else (r[0], r[1], None)
        return FakeServer(h)

    def test_429_twice_then_success_with_exponential_pauses(self):
        with self.seq_server((429, {"detail": "slow"}), (429, {"detail": "slow"}), (200, OK)) as srv:
            m = self.model(srv)
            events = []
            r = m.chat_retry("", "q", 0, 10, on_retry=lambda *a: events.append(a))
        self.assertEqual(r.text, "Привет!")
        self.assertEqual(len(srv.requests), 3)
        self.assertEqual(m.delays, [2.0, 4.0])
        self.assertEqual([(a[0], a[1], a[2]) for a in events], [(1, 3, 2.0), (2, 3, 4.0)])
        self.assertIsInstance(events[0][3], RateLimitError)

    def test_retry_after_header_wins_and_is_capped(self):
        with self.seq_server((429, {"detail": "x"}, {"Retry-After": "7"}), (200, OK)) as srv:
            m = self.model(srv)
            m.chat_retry("", "q", 0, 10)
        self.assertEqual(m.delays, [7.0])
        with self.seq_server((503, {"detail": "x"}, {"Retry-After": "99999"}), (200, OK)) as srv:
            m = self.model(srv)
            m.chat_retry("", "q", 0, 10)
        self.assertEqual(m.delays, [60.0])

    def test_gives_up_after_configured_number_and_raises_last_error(self):
        with self.seq_server((429, {"detail": "x"})) as srv:
            m = self.model(srv, retries=2)
            with self.assertRaises(RateLimitError):
                m.chat_retry("", "q", 0, 10)
        self.assertEqual(len(srv.requests), 3)
        self.assertEqual(len(m.delays), 2)

    def test_retries_zero_disables(self):
        with self.seq_server((429, {"detail": "x"}), (200, OK)) as srv:
            with self.assertRaises(RateLimitError):
                self.model(srv, retries=0).chat_retry("", "q", 0, 10)
        self.assertEqual(len(srv.requests), 1)

    def test_permanent_errors_are_not_retried(self):
        for status, exc in ((401, AuthError), (402, PaymentError), (403, AuthError), (400, ApiError), (404, ApiError), (500, ApiError)):
            with self.subTest(status=status), self.seq_server((status, {"error": {"message": "нет"}}), (200, OK)) as srv:
                m = self.model(srv)
                with self.assertRaises(exc):
                    m.chat_retry("", "q", 0, 10)
                self.assertEqual(len(srv.requests), 1)
                self.assertEqual(m.delays, [])

    def test_502_503_504_are_retried(self):
        for status in (502, 503, 504):
            with self.subTest(status=status), self.seq_server((status, {"detail": "upstream"}), (200, OK)) as srv:
                m = self.model(srv)
                self.assertEqual(m.chat_retry("", "q", 0, 10).text, "Привет!")
                self.assertEqual(len(m.delays), 1)

    def test_network_failure_is_retried_then_raised(self):
        m = ProxyApiModel("K", "m", options={"base_url": "http://127.0.0.1:9/v1", "timeout": 2, "retries": 2, "retry_jitter": 0})
        m.delays = []
        m._sleep = m.delays.append
        with self.assertRaises(NetworkError):
            m.chat_retry("", "q", 0, 10)
        self.assertEqual(m.delays, [2.0, 4.0])

    def test_jitter_adds_up_to_25_percent_but_not_to_retry_after(self):
        m = ProxyApiModel("K", "m", options={"retry_delay": 4})
        for _ in range(50):
            self.assertTrue(4.0 <= m._delay_for(1, RateLimitError("x")) <= 5.0)
        e = RateLimitError("x")
        e.retry_after = 3.0
        self.assertEqual(m._delay_for(1, e), 3.0)

    def test_cancel_interrupts_the_pause_between_retries(self):
        cancel = threading.Event()
        with self.seq_server((429, {"detail": "x"})) as srv:
            m = ProxyApiModel("K", "m", options={"base_url": srv.url + "/v1", "retry_delay": 20, "retry_jitter": 0}, cancel=cancel)
            threading.Timer(0.4, cancel.set).start()
            t0 = time.monotonic()
            with self.assertRaises(CancelledError):
                m.chat_retry("", "q", 0, 10)
        self.assertLess(time.monotonic() - t0, 4.0)

    def test_retryable_matrix(self):
        self.assertTrue(all(is_retryable(e) for e in (RateLimitError("x"), NetworkError("x"), TimeoutError_("x"), ApiError("x", status=502))))
        self.assertFalse(any(is_retryable(e) for e in (AuthError("x"), PaymentError("x"), ApiError("x", status=400), ApiError("x"), CancelledError())))


class StreamRetryTests(unittest.TestCase):
    class Flaky(BaseModel):
        provider_id = "flaky"
        supports_streaming = True

        def __init__(self, script, **kw):
            super().__init__("", "m", options={"retry_jitter": 0, "retries": 3}, **kw)
            self.script, self.calls, self.delays = list(script), 0, []
            self._sleep = self.delays.append

        def chat(self, *a):
            return self.chat_stream(*a, lambda p: None)

        def chat_stream(self, system, user, temperature, max_tokens, on_chunk):
            self.calls += 1
            step = self.script.pop(0)
            for item in step:
                if isinstance(item, Exception):
                    raise item
                on_chunk(item)
            return ChatResult("".join(i for i in step if isinstance(i, str)), 1)

    def test_retry_when_failure_happens_before_first_chunk(self):
        m = self.Flaky([[NetworkError("упало")], ["a", "b"]])
        got = []
        r = m.chat_retry("", "q", 0, 1, on_chunk=got.append)
        self.assertEqual((got, r.text, m.calls), (["a", "b"], "ab", 2))

    def test_no_retry_after_text_was_already_shown(self):
        m = self.Flaky([["начало", NetworkError("оборвалось")], ["начало", " и конец"]])
        got = []
        with self.assertRaises(NetworkError):
            m.chat_retry("", "q", 0, 1, on_chunk=got.append)
        self.assertEqual((got, m.calls), (["начало"], 1))  # без дублей начала в окне

    def test_series_survives_temporary_errors_via_chat_retry(self):
        fails = {}

        class M(BaseModel):
            provider_id = "m"

            def chat(self, system, user, temperature, max_tokens):
                n = fails[user] = fails.get(user, 0) + 1
                if n == 1:
                    raise RateLimitError("лимит")
                return ChatResult("ответ на " + user, 2)

        m = M("", "m", options={"retry_jitter": 0})
        m._sleep = lambda s: None
        res = series.run_series({1: "a", 2: "b"}, 3, lambda t: m.chat_retry("", t, 0, 5), workers=3)
        self.assertEqual(len(res), 6)
        self.assertTrue(all(r.ok for r in res), [r.error for r in res])


if __name__ == "__main__":
    unittest.main()
