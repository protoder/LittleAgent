"""Доработки от 14.12.2026: паузы при 429, проверки, статистика, Markdown."""
import unittest

from littleagent.errors import RateLimitError
from littleagent.gui.markdown import parse
from littleagent.models.base import BaseModel, ChatResult
from littleagent.practicum import catalog, engine, report
from littleagent.practicum.checks import run_check


class Limited(BaseModel):
    def __init__(self, fails, **options):
        super().__init__("k", "m", options=options)
        self.fails, self.slept = fails, []

    def chat(self, *a):
        if self.fails:
            self.fails -= 1
            raise RateLimitError("лимит")
        return ChatResult("ok")

    def _sleep(self, seconds):
        self.slept.append(seconds)


class Revision(unittest.TestCase):
    def test_rate_limit_has_own_attempts_and_longer_pause(self):
        m = Limited(6, retries=3, rate_limit_retries=6, rate_limit_delay=10, retry_jitter=0)
        self.assertEqual(m.chat_retry("", "q", 0, 1).text, "ok")
        self.assertEqual(m.slept, [10, 20, 40, 60, 60, 60])

    def test_greeting_moves_first_phrase(self):
        spec = {"type": "contains", "id": "s", "scope": "first_sentence", "pattern": "извин|приносим"}
        for text in ("Здравствуйте! Приносим извинения.", "Добрый день, Иван Петрович.\nПриносим извинения.",
                     "Добрый день!\n\nПриносим извинения."):
            self.assertTrue(run_check(spec, text).passed, text)
        for text in ("Ваш заказ задержан. Приносим извинения.", "Здравствуйте! Заказ задержан. Приносим извинения."):
            self.assertFalse(run_check(spec, text).passed, text)

    def test_statistics_over_all_calls(self):
        task = catalog.load_catalog().get("6.3.1")
        run = engine.execute(task, {}, lambda *a: ChatResult("35"), runs=50)
        self.assertEqual(len(run.answers), 23)  # не более 5 прогонов на вариант
        text = report.render_results(task, run)
        self.assertIn("Статистика по промптам:", text)
        self.assertIn("Ответ должен быть 35: выполнено 5 из 5 (100%)", text)

    def test_markdown_keeps_text_and_drops_marks(self):
        out = "".join(s for s, _ in parse("# Итог\n**важно** и `x_y`\n- пункт\n2*3*4 snake_case\n```\n**код**\n```"))
        self.assertEqual(out, "Итог\nважно и x_y\n  • пункт\n2*3*4 snake_case\n**код**")


if __name__ == "__main__":
    unittest.main()
