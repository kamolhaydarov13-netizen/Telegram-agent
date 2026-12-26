"""Telegram akkauntga bir martalik kirish (sessiya data/user.session ga saqlanadi)."""
import asyncio

from agent.collector import client
from agent.config import TG_API_HASH, TG_API_ID, TG_PHONE


async def main():
    if not TG_API_ID or not TG_API_HASH:
        print("❌ .env da TG_API_ID va TG_API_HASH ni to'ldiring (https://my.telegram.org -> API development tools).")
        return
    await client.start(phone=lambda: TG_PHONE or input("Telefon raqam (+998...): "))
    me = await client.get_me()
    print(f"✅ Kirildi: {me.first_name} (@{me.username}). Endi ./run.sh ni ishga tushiring.")
    await client.disconnect()


asyncio.run(main())
