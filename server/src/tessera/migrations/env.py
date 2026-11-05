from alembic import context
from sqlalchemy import create_engine, pool

from tessera.db.engine import database_url, to_sqlalchemy_url
from tessera.db.guards import refuse_if_typeorm_ahead, refuse_reference_database

config = context.config

if context.is_offline_mode():
    raise RuntimeError("Offline (--sql) mode is not supported: the guards need a live database.")

url = to_sqlalchemy_url(config.attributes["url"]) if "url" in config.attributes else database_url()
refuse_reference_database(url)

engine = create_engine(url, poolclass=pool.NullPool)
with engine.connect() as connection:
    refuse_if_typeorm_ahead(connection)
    connection.commit()  # end the guard's implicit transaction before Alembic opens its own
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()
