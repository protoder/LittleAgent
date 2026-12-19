"""Доработки от 15.12.2026: цикл по записям, поисковики и ручная проверка, счётчик токенов."""
import tempfile
import unittest
from pathlib import Path

from littleagent.models.base import ChatResult
from littleagent.practicum import biblio, catalog, engine
from littleagent.usage import Usage
from littleagent.web import WebTools, parse_bing_rss, parse_mojeek

LIST = '1. "A", X, 2001, J\n2. "B", Y, 2002, J'


class Revision(unittest.TestCase):
    def test_loop_asks_by_title_and_program_compares_fields(self):
        task = catalog.load_catalog().get("3.1.1")
        asked = []

        def call(system, prompt, t, mt):
            if "Напиши список" in prompt:
                return ChatResult('1. "Deep Nets for Everyone", John Smith, 2001, Journal of AI\n'
                                  '2. "Quiet Learning Machines", Anna Lee, 2002, NeurIPS\n'
                                  '3. "A Paper That Never Was", Bob Ray, 2003, Nature', 1)
            if "Найди публикацию" in prompt:
                asked.append(prompt)
                if "Deep Nets" in prompt:
                    return ChatResult('{"found": true, "title": "Deep nets for everyone", "authors": ["Smith J."], '
                                      '"year": 2001, "venue": "Journal of AI"}', 2)
                if "Quiet" in prompt:
                    return ChatResult('{"found": true, "title": "Quiet Learning Machines", "authors": ["Lee"], '
                                      '"year": 2005, "venue": "Neural Information Processing Systems"}', 2)
                return ChatResult('{"found": false}', 2)
            return ChatResult("ошибки есть", 1)

        run = engine.execute(task, {}, call, web_call=call)
        a = next(x for x in run.answers if x.arm == "p4")
        self.assertEqual((len(asked), a.tokens), (3, 6))
        self.assertFalse(any("Smith" in p or "2002" in p for p in asked))   # модель получает только название
        self.assertIn("✔ проверка пройдена", a.text)
        self.assertIn("✘ ошибки: год: в списке «2002», найдено «2005»", a.text)
        self.assertIn("не найдена", a.text)
        self.assertIn("проверка пройдена: 1; с ошибками: 2", a.text)

    def test_field_comparison(self):
        rec = biblio.parse_record("**«Обучение машин»**, Иванов И. и др., 2010, Труды МФТИ")
        self.assertEqual((rec["title"], rec["year"], rec["venue"]), ("Обучение машин", "2010", "Труды МФТИ"))
        same = {"title": "Обучение машин", "authors": ["Ivanov", "Petrov"], "year": "2010", "venue": "МФТИ"}
        self.assertEqual(biblio.compare(rec, same), ([], []))
        self.assertEqual(len(biblio.compare(rec, dict(same, authors=["Сидоров"]))[0]), 1)
        self.assertEqual(biblio.compare(rec, dict(same, venue=""))[1], ["где опубликовано"])

    def test_captcha_switches_to_another_engine(self):
        def fetch(url):
            if "bing" in url:
                return b"<rss><item><title>T</title><link>https://a.ru</link></item></rss>", "text/xml", url
            return b"<html>captcha</html>", "text/html", url

        web = WebTools(fetcher=fetch)
        self.assertEqual(web.search("запрос")[1], "Bing")
        self.assertEqual(set(web.bad), {"DuckDuckGo", "DuckDuckGo (lite)"})

    def test_new_parsers(self):
        rss = "<rss><item><title>T</title><link>https://a.ru/x</link><description>d</description></item></rss>"
        self.assertEqual(parse_bing_rss(rss)[0].url, "https://a.ru/x")
        page = '<ul class="results-standard"><li><h2><a href="https://b.ru">Заголовок</a></h2><p class="s">Текст</p></li></ul>'
        hit = parse_mojeek(page)[0]
        self.assertEqual((hit.title, hit.url, hit.snippet), ("Заголовок", "https://b.ru", "Текст"))

    def test_usage_survives_restart_and_resets(self):
        path = Path(tempfile.mkdtemp()) / "usage.json"
        u = Usage(path)
        u.add(10)
        u.add(None)
        again = Usage(path)
        self.assertEqual((u.session, again.session, again.total), (10, 0, 10))
        again.reset_total()
        self.assertEqual(Usage(path).total, 0)


if __name__ == "__main__":
    unittest.main()
