"""Agentni ishga tushirish: web panel + Telegram bot + rejali yangilash bitta jarayonda."""
import asyncio
import logging

import uvicorn

from agent import bot, collector, pipeline
from agent.config import PORT
from agent.web import app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("telethon").setLevel(logging.WARNING)
log = logging.getLogger("agent")


async def main():
    if await collector.is_ready():
        me = await collector.client.get_me()
        log.info("Telegram akkaunt ulandi: %s (@%s)", me.first_name, me.username)
    else:
        log.warning("Telegram akkaunt ulanmagan! Web panelda kiring: http://localhost:%s", PORT)
    try:
        await bot.start()
    except Exception as ex:
        log.error("Bot ishga tushmadi: %s", ex)
    asyncio.create_task(pipeline.scheduler())
    log.info("Web panel: http://localhost:%s", PORT)
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning"))
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
