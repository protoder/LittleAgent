"""Ed25519 (RFC 8032) на чистом Python — только hashlib. Лаунчеру нельзя тянуть внешние зависимости.
Скорость невысока (десятки мс на операцию), для проверки подписи манифеста этого достаточно."""
import hashlib

_q = 2 ** 255 - 19
_l = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, _q - 2, _q) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _H(m: bytes) -> bytes:
    return hashlib.sha512(m).digest()


def _inv(x: int) -> int:
    return pow(x, _q - 2, _q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _inv(_d * y * y + 1)
    x = pow(xx, (_q + 3) // 8, _q)
    if (x * x - xx) % _q != 0:
        x = x * _I % _q
    if (x * x - xx) % _q != 0:
        raise ValueError("точка не лежит на кривой")
    if x % 2 != 0:
        x = _q - x
    return x


_By = 4 * _inv(5) % _q
_B = (_xrecover(_By) % _q, _By)


def _add(P, Q):
    x1, y1 = P
    x2, y2 = Q
    t = _d * x1 * x2 * y1 * y2 % _q
    return ((x1 * y2 + x2 * y1) * _inv(1 + t) % _q, (y1 * y2 + x1 * x2) * _inv(1 - t) % _q)


def _mul(P, e: int):
    Q = (0, 1)
    while e:
        if e & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        e >>= 1
    return Q


def _enc(P) -> bytes:
    x, y = P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _dec(s: bytes):
    if len(s) != 32:
        raise ValueError("неверная длина точки")
    y = int.from_bytes(s, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    if y >= _q:
        raise ValueError("неверная координата")
    x = _xrecover(y)
    if x == 0 and sign:
        raise ValueError("неверный знак")
    if (x & 1) != sign:
        x = _q - x
    return (x, y)


def _secret_scalar(seed: bytes):
    h = _H(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def publickey(seed: bytes) -> bytes:
    if len(seed) != 32:
        raise ValueError("seed должен быть 32 байта")
    a, _ = _secret_scalar(seed)
    return _enc(_mul(_B, a))


def sign(message: bytes, seed: bytes) -> bytes:
    a, prefix = _secret_scalar(seed)
    pk = _enc(_mul(_B, a))
    r = int.from_bytes(_H(prefix + message), "little") % _l
    R = _enc(_mul(_B, r))
    k = int.from_bytes(_H(R + pk + message), "little") % _l
    return R + ((r + k * a) % _l).to_bytes(32, "little")


def verify(signature: bytes, message: bytes, public_key: bytes) -> bool:
    try:
        if len(signature) != 64 or len(public_key) != 32:
            return False
        A = _dec(public_key)
        R = _dec(signature[:32])
        S = int.from_bytes(signature[32:], "little")
        if S >= _l:
            return False
        k = int.from_bytes(_H(signature[:32] + public_key + message), "little") % _l
        return _mul(_B, S) == _add(R, _mul(A, k))
    except ValueError:
        return False
