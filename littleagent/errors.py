"""Ошибки с понятными пользователю сообщениями (на русском)."""


class AgentError(Exception):
    """Базовая ошибка программы. Текст — готов к показу пользователю."""


class CancelledError(AgentError):
    """Операция отменена пользователем."""

    def __init__(self, message: str = "Операция отменена."):
        super().__init__(message)


class NetworkError(AgentError):
    """Нет сети или сервер недоступен."""


class TimeoutError_(AgentError):
    """Сервер не ответил за отведённое время."""


class AuthError(AgentError):
    """Неверный или просроченный ключ."""


class RateLimitError(AgentError):
    """Превышен лимит запросов."""

    retry_after: float | None = None  # секунды из заголовка Retry-After (если сервер прислал)


class PaymentError(AgentError):
    """Недостаточно средств на счёте провайдера."""


class CertificateError(AgentError):
    """Не удалось проверить сертификат сервера."""


class ApiError(AgentError):
    """Прочие ошибки API (с кодом HTTP)."""

    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body
        self.retry_after: float | None = None
