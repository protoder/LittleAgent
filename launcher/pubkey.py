"""Публичный ключ Ed25519 для проверки подписи манифеста обновлений (64 hex-символа).

Пока строка пуста, обновления с подписью не принимаются. Ключ создаётся командой
    python tools/make_update.py keygen
и вписывается сюда ДО сборки лаунчера (build.py предупредит, если ключа нет).
Переменная окружения LITTLEAGENT_PUBKEY_HEX переопределяет значение (для тестов/отладки).
"""
import os

PUBLIC_KEY_HEX = "7898b0579fb96d727f04714f3de36ffc352e6b4740248418921b08234468b6a4"


def public_key() -> bytes | None:
    h = (os.environ.get("LITTLEAGENT_PUBKEY_HEX") or PUBLIC_KEY_HEX).strip()
    try:
        k = bytes.fromhex(h)
    except ValueError:
        return None
    return k if len(k) == 32 else None
