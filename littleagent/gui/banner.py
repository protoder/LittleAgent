"""Рекламный баннер в нижней части окна (раздел 11 ТЗ)."""
from __future__ import annotations

import logging
import tkinter as tk
import webbrowser
from tkinter import ttk

from .. import ads, paths
from .common import AppContext
from .dialogs import AdPickDialog

log = logging.getLogger("littleagent.banner")
SYNC_EVERY_MS = 30 * 60 * 1000


class AdBanner(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent)
        self.ctx = ctx
        s = ctx.svc.settings
        self.rotator = ads.AdRotator(ads.load_cached(paths.ads_cache_dir()), interval=float(s.get("ads_interval", 20)))
        self._img = None
        self._shown: str | None = None
        self._box = (0, 0)
        self.canvas = tk.Canvas(self, height=int(s.get("ads_height", 90)), highlightthickness=0, cursor="hand2")
        self.canvas.pack(side="left", fill="x", expand=True)
        self.canvas.bind("<Button-1>", self._clicked)
        self.canvas.bind("<Configure>", lambda e: self._render(force=True))
        self.pick_btn = ttk.Button(self, text="Выбрать рекламу", command=self.pick)
        self.pick_btn.pack(side="right", padx=6)
        self._visible = False
        self._update_visibility()
        self.after(1000, self._tick)
        self.after(1500, self.sync)
        self.after(3000, self.flush_clicks)

    # --- видимость: без интернета и с пустым кэшем область скрыта
    def _update_visibility(self) -> None:
        want = self.rotator.current() is not None
        if want and not self._visible:
            self.pack(side="top", fill="x", padx=6, pady=(0, 4))
            self._visible = True
        elif not want and self._visible:
            self.pack_forget()
            self._visible = False

    def _tick(self) -> None:
        try:
            self.rotator.tick()
            self._render()
            self.after(1000, self._tick)
        except tk.TclError:
            pass

    def _render(self, force: bool = False) -> None:
        ad = self.rotator.current()
        self._update_visibility()
        if ad is None:
            return
        w, h = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        if not force and self._shown == ad.file and self._box == (w, h):
            return
        self._shown, self._box = ad.file, (w, h)
        self.canvas.delete("all")
        try:
            from PIL import Image, ImageTk  # Pillow: JPG/WEBP и масштабирование с сохранением пропорций
            im = Image.open(paths.ads_cache_dir() / ad.file)
            im.thumbnail((w, h), Image.LANCZOS)
            self._img = ImageTk.PhotoImage(im)
        except Exception:  # noqa: BLE001 — без Pillow или с битой картинкой пробуем штатный PhotoImage (PNG/GIF)
            try:
                self._img = tk.PhotoImage(file=str(paths.ads_cache_dir() / ad.file))
            except tk.TclError:
                self._img = None
        if self._img is not None:
            self.canvas.create_image(w // 2, h // 2, image=self._img)
        else:
            self.canvas.create_text(w // 2, h // 2, text=ad.title)

    # --- клик: запоминаем локально, отправляем при наличии интернета, открываем ссылку
    def _clicked(self, _e=None) -> None:
        ad = self.rotator.current()
        if ad is None:
            return
        self.ctx.svc.clicks.add(ad.file)
        self.flush_clicks()
        if ad.url:
            try:
                webbrowser.open(ad.url)
            except Exception:  # noqa: BLE001
                log.exception("Не удалось открыть ссылку")

    def flush_clicks(self) -> None:
        s = self.ctx.svc.settings
        url = s.get("ads_click_url") or (ads.default_click_url(s.get("ads_url")) if s.get("ads_url") else "")
        if not url or not self.ctx.svc.clicks.pending():
            return
        sender = ads.http_sender(url)
        threading_run(lambda: self.ctx.svc.clicks.flush(sender))

    def sync(self) -> None:
        s = self.ctx.svc.settings
        url = s.get("ads_url", "")
        if url:
            def work():
                try:
                    rep = ads.sync_ads(url, paths.ads_cache_dir())
                    self.ctx.ui.post(self._synced, rep.ads)
                except Exception as e:  # noqa: BLE001 — без интернета остаётся кэш
                    log.info("Реклама не обновлена: %s", e)
            threading_run(work)
        try:
            self.after(SYNC_EVERY_MS, self.sync)
        except tk.TclError:
            pass

    def _synced(self, new_ads) -> None:
        self.rotator.set_ads(new_ads)
        self._render(force=True)
        self.flush_clicks()

    def pick(self) -> None:
        if not self.rotator.ads:
            return
        file = AdPickDialog(self, self.rotator.ads).show()
        if file:
            self.rotator.select(file)
            self._render(force=True)


def threading_run(fn) -> None:
    import threading
    threading.Thread(target=fn, daemon=True, name="ads").start()
