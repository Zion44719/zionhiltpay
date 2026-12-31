from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.config import PlatformConfig


async def get_platform_config(db):
    config = (await db.execute(select(PlatformConfig).where(PlatformConfig.id == 1))).scalar_one_or_none()
    if config is None:
        await db.execute(insert(PlatformConfig).values(id=1).on_conflict_do_nothing(index_elements=["id"]))
        config = (await db.execute(select(PlatformConfig).where(PlatformConfig.id == 1))).scalar_one()
    return config
