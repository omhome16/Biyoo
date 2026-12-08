from arq import cron
from arq.connections import RedisSettings

from .config import Settings
from .db import Store
from .handoffs import tick_handoffs
from .routines import tick


async def startup(ctx):
    ctx["store"] = Store(Settings())


async def shutdown(ctx):
    await ctx["store"].engine.dispose()


async def check_routines(ctx):
    await tick_handoffs(ctx["store"])
    await tick(ctx["store"])


class WorkerSettings:
    redis_settings = RedisSettings(host="redis")
    cron_jobs = [cron(check_routines, second={0, 10, 20, 30, 40, 50}, run_at_startup=True)]
    on_startup = startup
    on_shutdown = shutdown
    max_jobs = 1
    health_check_interval = 5
