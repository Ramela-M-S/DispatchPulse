from uuid import UUID
from redis.asyncio import Redis

from Backend.app.config import db_settings


# ✅ Change to:
_token_blacklist = Redis(
    host=db_settings.REDIS_HOST,
    port=db_settings.REDIS_PORT,
    db=0,
    protocol=2,
)
_shipment_verification_codes = Redis(
    host=db_settings.REDIS_HOST,
    port=db_settings.REDIS_PORT,
    db=1,
    decode_responses=True,
    protocol=2,
)
_dispatch_locks = Redis(
    host=db_settings.REDIS_HOST,
    port=db_settings.REDIS_PORT,
    db=2,
    decode_responses=True,
    protocol=2,
)

# Atomic compare-and-delete: only release the lock if the caller still owns it
_RELEASE_LOCK_SCRIPT = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""

DEFAULT_OTP_TTL_SECONDS = 1800  # 30 minutes
DEFAULT_LOCK_TTL_SECONDS = 30


async def add_jti_to_blacklist(jti: str, ttl: int = 7 * 24 * 60 * 60):
    await _token_blacklist.set(jti, "blacklisted", ex=max(1, ttl))


async def is_jti_blacklisted(jti: str) -> bool:
    return bool(await _token_blacklist.exists(jti))


async def add_shipment_verification_code(
    id: UUID,
    code: int,
    ttl: int = DEFAULT_OTP_TTL_SECONDS,
):
    await _shipment_verification_codes.set(str(id), code, ex=max(1, ttl))


async def get_shipment_verification_code(id: UUID) -> str | None:
    code = await _shipment_verification_codes.get(str(id))
    return str(code) if code is not None else None


async def delete_shipment_verification_code(id: UUID) -> None:
    await _shipment_verification_codes.delete(str(id))


async def acquire_dispatch_lock(
    key: str,
    token: str,
    ttl: int = DEFAULT_LOCK_TTL_SECONDS,
) -> bool:
    """Acquire an idempotency lock atomically using Redis SET NX EX."""
    return bool(
        await _dispatch_locks.set(
            f"lock:dispatch:{key}",
            token,
            nx=True,
            ex=max(1, ttl),
        )
    )


async def release_dispatch_lock(key: str, token: str) -> bool:
    """Release an idempotency lock only if owned by token (atomic Lua script)."""
    released = await _dispatch_locks.eval(
        _RELEASE_LOCK_SCRIPT,
        1,
        f"lock:dispatch:{key}",
        token,
    )
    return bool(released)