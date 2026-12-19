"""Доступ к интернету «от программы», а не от модели: LittleAgent сам ищет и читает страницы, а модель получает только текст.
Поэтому это работает с любой моделью любого провайдера. Поиск — DuckDuckGo, Bing, Mojeek (без ключей), запасной вариант — Википедия."""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from threading import Event
from typing import Callable

from . import netio
from .errors import AgentError, CancelledError

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MAX_DOWNLOAD = 2_000_000
ALLOWED_PORTS = {80, 443, 8080, 8443}
_PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "::1/128", "::/128", "fc00::/7", "fe80::/10")]
# Адреса 198.18.0.0/15 и 100.64.0.0/10 намеренно не блокируются: так отвечают «фейковые» DNS у VPN и прокси-программ.


@dataclass
class Hit:
    title: str
    url: str
    snippet: str = ""


# ---------------------------------------------------------------- безопасность адресов
def _is_internal(ip: ipaddress._BaseAddress) -> bool:
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return any(ip in net for net in _PRIVATE_NETS) or ip.is_multicast


def check_public_url(url: str) -> str:
    """Страницу из интернета открыть можно, а адрес из локальной сети, роутер или localhost — нет: текст страниц
    не должен уметь отправить модель (и программу) во внутреннюю сеть."""
    url = (url or "").strip()
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https"):
        raise AgentError("Открываются только адреса, начинающиеся с http:// или https://.")
    host = (u.hostname or "").strip(".").lower()
    if not host:
        raise AgentError("В адресе нет имени сайта.")
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        raise AgentError("В адресе неверный порт.") from None
    if port not in ALLOWED_PORTS:
        raise AgentError(f"Порт {port} не разрешён (можно 80, 443, 8080, 8443).")
    if host == "localhost" or host.endswith((".local", ".localhost", ".internal", ".lan", ".home")) or "." not in host and ":" not in host:
        raise AgentError("Адрес внутренней сети: такие страницы не открываются.")
    try:
        literal = ipaddress.ip_address(host)
        addrs = [literal]
    except ValueError:
        try:
            addrs = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]
        except socket.gaierror:
            raise AgentError(f"Сайт «{host}» не найден (проверьте адрес и подключение).") from None
        except (ValueError, OSError):
            addrs = []
    if any(_is_internal(a) for a in addrs):
        raise AgentError("Адрес ведёт во внутреннюю сеть: такие страницы не открываются.")
    return url


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_get(url: str, *, context: ssl.SSLContext | None = None, timeout: float = 20, cancel: Event | None = None,
             accept: str = "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5") -> tuple[bytes, str, str]:
    """(тело, Content-Type, итоговый адрес). Не больше ~2 МБ; каждый редирект проверяется так же, как исходный адрес."""
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    check_public_url(url)
    opener = urllib.request.build_opener(_SafeRedirect(), urllib.request.HTTPSHandler(context=context))
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": accept,
                                               "Accept-Language": "ru,en;q=0.8"})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.read(MAX_DOWNLOAD + 1)[:MAX_DOWNLOAD], r.headers.get("Content-Type", ""), r.geturl()
    except urllib.error.HTTPError as e:
        raise AgentError(f"Сайт ответил ошибкой {e.code}.") from e
    except AgentError:
        raise
    except Exception as e:  # noqa: BLE001
        raise netio.translate_net_error(e) from e


# ---------------------------------------------------------------- разбор HTML
def decode_body(data: bytes, content_type: str = "") -> str:
    names: list[str] = []
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if m:
        names.append(m.group(1))
    else:
        m2 = re.search(rb"charset=[\"']?([\w\-]+)", data[:4096], re.I)
        if m2:
            names.append(m2.group(1).decode("ascii", "ignore"))
    for name in names + ["utf-8", "cp1251"]:
        try:
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "iframe", "template", "aside", "button", "select"}
    VOID = {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "ul", "ol",
             "pre", "blockquote", "dd", "dt", "header", "main", "figcaption"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            if tag in self.BLOCK:
                self.parts.append("\n")
            return
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(src: str) -> tuple[str, str]:
    """(заголовок, текст страницы без скриптов, меню и подвалов)."""
    p = _TextExtractor()
    try:
        p.feed(src)
        p.close()
    except Exception:  # noqa: BLE001  — кривая вёрстка не должна ронять чтение
        pass
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in "".join(p.parts).splitlines()]
    out, blank = [], False
    for ln in lines:
        if ln:
            out.append(ln)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return re.sub(r"\s+", " ", p.title).strip(), "\n".join(out).strip()


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip()


# ---------------------------------------------------------------- поисковые системы
class _SerpParser(HTMLParser):
    """Выдача DuckDuckGo (html- и lite-версии): ссылка-заголовок и сниппет. Реклама пропускается."""
    TITLE = ("result__a", "result-link")
    SNIPPET = ("result__snippet", "result-snippet")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hits: list[Hit] = []
        self._mode: str | None = None
        self._tag = ""
        self._depth = 0
        self._buf: list[str] = []
        self._href = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if self._mode is not None:
            if tag == self._tag:
                self._depth += 1
            return
        if any(c in cls.split() for c in self.TITLE) and tag == "a":
            self._mode, self._tag, self._depth, self._buf, self._href = "title", tag, 1, [], a.get("href") or ""
        elif any(c in cls.split() for c in self.SNIPPET):
            self._mode, self._tag, self._depth, self._buf = "snippet", tag, 1, []

    def handle_endtag(self, tag):
        if self._mode is None or tag != self._tag:
            return
        self._depth -= 1
        if self._depth:
            return
        text = _clean("".join(self._buf))
        if self._mode == "title":
            url = real_url(self._href)
            if url and text:
                self.hits.append(Hit(text, url))
        elif self.hits and not self.hits[-1].snippet:
            self.hits[-1].snippet = text
        self._mode = None

    def handle_data(self, data):
        if self._mode is not None:
            self._buf.append(data)


def real_url(href: str) -> str:
    """Ссылка из выдачи DuckDuckGo → настоящий адрес; рекламные и служебные ссылки → пустая строка."""
    href = html.unescape(href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    u = urllib.parse.urlsplit(href)
    if u.hostname and u.hostname.endswith("duckduckgo.com"):
        target = urllib.parse.parse_qs(u.query).get("uddg")
        return target[0] if target and target[0].startswith(("http://", "https://")) else ""
    return href if u.scheme in ("http", "https") else ""


def parse_serp(src: str) -> list[Hit]:
    p = _SerpParser()
    p.feed(src)
    seen, hits = set(), []
    for h in p.hits:
        if h.url not in seen:
            seen.add(h.url)
            hits.append(h)
    return hits


def parse_wikipedia(data: dict, lang: str) -> list[Hit]:
    out = []
    for item in (data.get("query", {}) or {}).get("search", []) or []:
        title = item.get("title", "")
        if title:
            out.append(Hit(title, f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
                           _clean(re.sub(r"<[^>]+>", "", item.get("snippet", "")))))
    return out


class _MojeekParser(HTMLParser):
    """Выдача Mojeek: ul.results-standard > li > h2 > a (заголовок), p.s (описание)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hits: list[Hit] = []
        self._list = self._h2 = False
        self._mode: str | None = None
        self._buf: list[str] = []
        self._href = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "ul" and "results-standard" in cls:
            self._list = True
        elif self._list and tag == "h2":
            self._h2 = True
        elif self._h2 and tag == "a":
            self._mode, self._buf, self._href = "title", [], a.get("href") or ""
        elif self._list and tag == "p" and "s" in cls:
            self._mode, self._buf = "snippet", []

    def handle_endtag(self, tag):
        if tag == "ul":
            self._list = False
        elif tag == "h2":
            self._h2 = False
        if self._mode == "title" and tag == "a":
            if self._href.startswith(("http://", "https://")):
                self.hits.append(Hit(_clean("".join(self._buf)), self._href))
            self._mode = None
        elif self._mode == "snippet" and tag == "p":
            if self.hits and not self.hits[-1].snippet:
                self.hits[-1].snippet = _clean("".join(self._buf))
            self._mode = None

    def handle_data(self, data):
        if self._mode:
            self._buf.append(data)


def parse_mojeek(src: str) -> list[Hit]:
    p = _MojeekParser()
    p.feed(src)
    return p.hits


def parse_bing_rss(src: str) -> list[Hit]:
    out = []
    for item in re.findall(r"<item>(.*?)</item>", src, re.S):
        def tag(name: str) -> str:
            m = re.search(rf"<{name}>(.*?)</{name}>", item, re.S)
            return _clean(m.group(1)) if m else ""
        if tag("title") and tag("link").startswith(("http://", "https://")):
            out.append(Hit(tag("title"), tag("link"), tag("description")))
    return out


BAD_SECONDS = 600  # столько отказавший поисковик спрашивается в последнюю очередь
Fetcher = Callable[[str], "tuple[bytes, str, str]"]


class WebTools:
    """Поиск и чтение страниц. fetcher подменяется в тестах; по умолчанию — настоящие запросы."""

    def __init__(self, *, context: ssl.SSLContext | None = None, timeout: float = 20, cancel: Event | None = None,
                 max_results: int = 5, page_chars: int = 6000, fetcher: Fetcher | None = None,
                 bad: dict[str, float] | None = None):
        self.max_results, self.page_chars, self.cancel = max(1, int(max_results)), max(500, int(page_chars)), cancel
        self.bad = {} if bad is None else bad
        self._fetch = fetcher or (lambda url: http_get(url, context=context, timeout=timeout, cancel=cancel))

    def _get_text(self, url: str) -> str:
        data, ctype, _final = self._fetch(url)
        return decode_body(data, ctype)

    def search(self, query: str) -> tuple[list[Hit], str]:
        """(результаты, название поисковой системы). Если одна система не ответила — пробуется следующая."""
        query = re.sub(r"\s+", " ", query or "").strip()
        if not query:
            raise AgentError("Пустой поисковый запрос.")
        q = urllib.parse.quote_plus(query)
        errors: list[str] = []

        def page(name: str, url: str, parse) -> list[Hit]:
            src = self._get_text(url)
            hits = parse(src)
            if not hits and re.search(r"anomaly|captcha|challenge|robot", src, re.I):
                raise AgentError(f"{name} потребовал проверку «вы не робот»")
            return hits

        def wiki() -> list[Hit]:
            lang = "ru" if re.search("[а-яё]", query, re.I) else "en"
            data = json.loads(self._get_text(f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search&srsearch={q}"
                                             f"&srlimit={self.max_results}&format=json&utf8=1"))
            return parse_wikipedia(data, lang)

        def engine(name: str, url: str, parse):
            return name, lambda: page(name, url, parse)

        engines = [engine("DuckDuckGo", f"https://html.duckduckgo.com/html/?q={q}&kl=ru-ru", parse_serp),
                   engine("DuckDuckGo (lite)", f"https://lite.duckduckgo.com/lite/?q={q}&kl=ru-ru", parse_serp),
                   engine("Bing", f"https://www.bing.com/search?q={q}&format=rss", parse_bing_rss),
                   engine("Mojeek", f"https://www.mojeek.com/search?q={q}", parse_mojeek)]
        # отказавшие недавно — в конец очереди; Википедия всегда последняя: это не поиск по всему интернету
        now = time.monotonic()
        engines.sort(key=lambda e: self.bad.get(e[0], 0) > now)

        def attempt(name: str, run) -> list[Hit]:
            if self.cancel is not None and self.cancel.is_set():
                raise CancelledError()
            try:
                hits = run()
            except CancelledError:
                raise
            except (AgentError, ValueError) as e:
                errors.append(f"{name}: {e}")
                self.bad[name] = time.monotonic() + BAD_SECONDS
                return []
            if not hits:
                errors.append(f"{name}: ничего не найдено")
            else:
                self.bad.pop(name, None)
            return hits[:self.max_results]

        for name, run in engines:
            hits = attempt(name, run)
            if hits:
                return hits, name
        hits = attempt("Википедия", wiki)
        if hits:
            return hits, "Википедия"
        raise AgentError("Поиск не дал результатов. " + "; ".join(errors))

    def open(self, url: str) -> str:
        """Текст страницы (до page_chars знаков). PDF, картинки и прочие не-текстовые файлы не читаются."""
        data, ctype, final = self._fetch(url)
        low = (ctype or "").lower()
        if low and not any(k in low for k in ("text/", "html", "xml", "json")):
            raise AgentError(f"Этот тип файла ({ctype.split(';')[0]}) не читается: нужна обычная веб-страница.")
        src = decode_body(data, ctype)
        title, text = (html_to_text(src) if ("html" in low or "<html" in src[:2000].lower() or "<body" in src[:5000].lower()) else ("", src.strip()))
        if not text:
            raise AgentError("На странице нет читаемого текста (возможно, она строится скриптами).")
        cut = len(text) > self.page_chars
        text = text[:self.page_chars].rstrip()
        return (f"Заголовок: {title}\n" if title else "") + text + ("\n[…текст обрезан]" if cut else "")
